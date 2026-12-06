@preconcurrency import AVFoundation
import Foundation
import Observation
import os

/// Whether mic audio should be held back. Read on the audio thread, set on the main actor.
/// Unless barge-in is on, the assistant mustn't hear itself through the speaker, so the mic is
/// gated while it speaks and for a short tail after (room echo).
public final class MicGate: Sendable {
    public static let speakingTail: TimeInterval = 0.4
    struct State { var muted = false, bargeIn = true, speaking = false, until: TimeInterval = 0 }
    private let state = OSAllocatedUnfairLock(initialState: State())

    public init() {}

    public func set(muted: Bool) { state.withLock { $0.muted = muted } }
    public func set(bargeIn: Bool) { state.withLock { $0.bargeIn = bargeIn } }

    public func set(speaking: Bool, now: TimeInterval = ProcessInfo.processInfo.systemUptime) {
        state.withLock {
            if $0.speaking, !speaking { $0.until = now + Self.speakingTail }
            $0.speaking = speaking
        }
    }

    public func isGated(now: TimeInterval = ProcessInfo.processInfo.systemUptime) -> Bool {
        state.withLock { $0.muted || (!$0.bargeIn && ($0.speaking || now < $0.until)) }
    }
}

/// URLSessionWebSocketTask with open/close callbacks. Every callback fires off the main actor.
final class VoiceSocket: NSObject, URLSessionWebSocketDelegate, @unchecked Sendable {
    private var task: URLSessionWebSocketTask?
    private var session: URLSession?
    private let onOpen: @Sendable () -> Void
    private let onMessage: @Sendable (String) -> Void
    private let onClose: @Sendable (Int) -> Void
    private let closed = OSAllocatedUnfairLock(initialState: false)

    init(url: URL, onOpen: @escaping @Sendable () -> Void, onMessage: @escaping @Sendable (String) -> Void,
         onClose: @escaping @Sendable (Int) -> Void) {
        self.onOpen = onOpen
        self.onMessage = onMessage
        self.onClose = onClose
        super.init()
        let session = URLSession(configuration: .ephemeral, delegate: self, delegateQueue: nil)
        self.session = session
        task = session.webSocketTask(with: url)
        task?.maximumMessageSize = 4 * 1024 * 1024
        task?.resume()
        receive()
    }

    private func receive() {
        task?.receive { [weak self] result in
            guard let self else { return }
            switch result {
            case let .success(.string(text)):
                onMessage(text)
                receive()
            case let .success(.data(data)):
                onMessage(String(decoding: data, as: UTF8.self))
                receive()
            case .success:
                receive()
            case .failure:
                finish(code: Int(task?.closeCode.rawValue ?? 0))
            }
        }
    }

    func send(_ text: String) { task?.send(.string(text)) { _ in } }

    func close() {
        task?.cancel(with: .normalClosure, reason: nil)
        finish(code: 1000)
    }

    private func finish(code: Int) {
        let first = closed.withLock { done in defer { done = true }; return !done }
        guard first else { return }
        session?.invalidateAndCancel()
        onClose(code)
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didOpenWithProtocol protocol: String?) {
        onOpen()
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) {
        finish(code: closeCode.rawValue)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        finish(code: error == nil ? 1000 : -1)
    }
}

/// Feeds mic audio to the socket from the audio thread.
final class MicPipeline: @unchecked Sendable {
    private var resampler: PCMResampler // only touched by the (serial) tap callback
    let gate: MicGate
    let socket: VoiceSocket

    init(sourceRate: Double, gate: MicGate, socket: VoiceSocket) {
        resampler = PCMResampler(sourceRate: sourceRate)
        self.gate = gate
        self.socket = socket
    }

    func process(_ buffer: AVAudioPCMBuffer) {
        guard let channel = buffer.floatChannelData?[0] else { return }
        let frames = resampler.push(UnsafeBufferPointer(start: channel, count: Int(buffer.frameLength)))
        // While gated nothing is sent; the agent feeds the voice model silence instead.
        guard !gate.isGated() else { return }
        for frame in frames { socket.send(VoiceOutgoing.audio(frame).encoded()) }
    }
}

/// Live voice chat: mic -> 16 kHz PCM16 over a WebSocket straight to AgentCore, 24 kHz speech
/// back. Mirrors the voice half of site/public/js/app/assistant.js.
@Observable @MainActor
public final class VoiceSession {
    public enum Phase: Equatable { case idle, connecting, live }

    public private(set) var phase: Phase = .idle
    public private(set) var speaking = false
    public private(set) var toolBusy = false
    public var note = ""
    public var muted = false { didSet { gate.set(muted: muted) } }
    /// Interrupt the assistant by talking. On by default: the phone's voice processing cancels
    /// the speaker's echo. Turn it off if the assistant keeps hearing itself.
    public var bargeIn = true { didSet { gate.set(bargeIn: bargeIn) } }

    /// (id, role, text, final) for each transcript frame.
    var onTranscript: ((String, String, String, Bool) -> Void)?

    public var stateText: String {
        switch phase {
        case .idle: ""
        case .connecting: "Connecting…"
        case .live:
            if speaking { "Speaking…" }
            else if toolBusy { "Checking the household records…" }
            else if muted { "Mic muted" }
            else { "Listening…" }
        }
    }

    private let gate = MicGate()
    private var engine: AVAudioEngine?
    private var player: AVAudioPlayerNode?
    private var socket: VoiceSocket?
    private var pendingBuffers = 0
    private var generation = 0
    private let playbackFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 24_000, channels: 1,
                                               interleaved: false)!

    public init() {}

    public func start(url makeURL: () async throws -> URL) async {
        guard phase == .idle else { return }
        note = ""
        phase = .connecting
        guard await Self.microphoneAllowed() else {
            stop(note: "Voice chat needs microphone access (Settings › Family Apps). You can still type.")
            return
        }
        do {
            let url = try await makeURL()
            guard phase == .connecting else { return } // ended while we waited
            try await connect(url)
            guard phase == .connecting else { return }
            try startAudio()
            phase = .live
        } catch {
            stop(note: "Couldn't start voice chat: \(error.localizedDescription)")
        }
    }

    private func connect(_ url: URL) async throws {
        try await withCheckedThrowingContinuation { (cont: CheckedContinuation<Void, Error>) in
            let once = OSAllocatedUnfairLock(initialState: false)
            let resume: @Sendable (Error?) -> Void = { error in
                guard once.withLock({ done in defer { done = true }; return !done }) else { return }
                if let error { cont.resume(throwing: error) } else { cont.resume() }
            }
            socket = VoiceSocket(
                url: url,
                onOpen: { resume(nil) },
                onMessage: { [weak self] text in
                    let message = VoiceIncoming.decode(text)
                    Task { @MainActor in self?.handle(message) }
                },
                onClose: { [weak self] code in
                    resume(URLError(.cannotConnectToHost))
                    Task { @MainActor in self?.socketClosed(code: code) }
                }
            )
        }
    }

    private func startAudio() throws {
        #if os(iOS)
        let audio = AVAudioSession.sharedInstance()
        try audio.setCategory(.playAndRecord, mode: .voiceChat, options: [.defaultToSpeaker, .allowBluetoothHFP])
        try audio.setActive(true)
        #endif
        let engine = AVAudioEngine()
        let input = engine.inputNode
        try input.setVoiceProcessingEnabled(true) // echo cancellation, noise suppression, AGC
        let player = AVAudioPlayerNode()
        engine.attach(player)
        engine.connect(player, to: engine.mainMixerNode, format: playbackFormat)

        let format = input.outputFormat(forBus: 0)
        guard let socket, format.sampleRate > 0 else { throw URLError(.cannotConnectToHost) }
        Self.installTap(on: input, format: format, pipeline: MicPipeline(sourceRate: format.sampleRate, gate: gate, socket: socket))
        engine.prepare()
        try engine.start()
        player.play()
        self.engine = engine
        self.player = player
    }

    // Static so the closure isn't main-actor isolated: it runs on the audio thread.
    private nonisolated static func installTap(on input: AVAudioInputNode, format: AVAudioFormat, pipeline: MicPipeline) {
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in pipeline.process(buffer) }
    }

    private nonisolated static func schedule(_ buffer: AVAudioPCMBuffer, on player: AVAudioPlayerNode,
                                             done: @escaping @Sendable () -> Void) {
        player.scheduleBuffer(buffer, completionCallbackType: .dataPlayedBack) { _ in done() }
    }

    private static func microphoneAllowed() async -> Bool {
        #if os(iOS)
        await AVAudioApplication.requestRecordPermission()
        #else
        await AVCaptureDevice.requestAccess(for: .audio)
        #endif
    }

    func handle(_ message: VoiceIncoming) {
        switch message {
        case let .audio(pcm, _):
            play(pcm)
        case let .transcript(id, role, text, final):
            onTranscript?(id, role, text, final)
        case .tool:
            toolBusy = true
        case .interrupted:
            flushPlayback()
        case let .status(text):
            note = text
        case let .error(text):
            note = "Problem: \(text)"
        case .unknown:
            break
        }
    }

    private func play(_ pcm: Data) {
        guard let player else { return }
        let samples = PCM16.floats(pcm)
        guard !samples.isEmpty,
              let buffer = AVAudioPCMBuffer(pcmFormat: playbackFormat, frameCapacity: AVAudioFrameCount(samples.count))
        else { return }
        buffer.frameLength = AVAudioFrameCount(samples.count)
        samples.withUnsafeBufferPointer { buffer.floatChannelData![0].update(from: $0.baseAddress!, count: samples.count) }
        pendingBuffers += 1
        setSpeaking(true)
        let generation = generation
        Self.schedule(buffer, on: player) { [weak self] in
            Task { @MainActor in self?.bufferPlayed(generation: generation) }
        }
    }

    private func bufferPlayed(generation: Int) {
        guard generation == self.generation else { return }
        pendingBuffers -= 1
        if pendingBuffers <= 0 { pendingBuffers = 0; setSpeaking(false) }
    }

    /// The family member talked over the assistant: drop what's queued.
    private func flushPlayback() {
        generation += 1
        pendingBuffers = 0
        player?.stop()
        player?.play()
        setSpeaking(false)
    }

    private func setSpeaking(_ value: Bool) {
        if value { toolBusy = false }
        speaking = value
        gate.set(speaking: value)
    }

    private func socketClosed(code: Int) {
        guard phase != .idle else { return }
        stop(note: note.isEmpty ? "Voice chat ended." : note)
    }

    public func stop(note: String?) {
        let socket = socket
        self.socket = nil
        if phase == .live { socket?.send(VoiceOutgoing.stop.encoded()) }
        socket?.close()
        engine?.inputNode.removeTap(onBus: 0)
        player?.stop()
        engine?.stop()
        engine = nil
        player = nil
        #if os(iOS)
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        #endif
        generation += 1
        pendingBuffers = 0
        speaking = false
        toolBusy = false
        muted = false
        gate.set(speaking: false)
        phase = .idle
        if let note { self.note = note }
    }
}
