import Foundation
import Observation

/// AgentCore reclaims a session after 5 idle minutes. Re-warm every 4 minutes, but only within
/// 20 minutes of the last activity (same rules as assistant.js).
public struct WarmPolicy: Sendable {
    public static let every: TimeInterval = 4 * 60
    public static let stayWarmFor: TimeInterval = 20 * 60
    public static let minGap: TimeInterval = 30

    public var lastActivity: Date
    public var lastWarm: Date = .distantPast

    public init(now: Date = Date()) { lastActivity = now }

    public func shouldWarm(now: Date = Date(), active: Bool) -> Bool {
        active && now.timeIntervalSince(lastActivity) <= Self.stayWarmFor && now.timeIntervalSince(lastWarm) >= Self.minGap
    }
}

public struct ChatLine: Identifiable {
    public enum Role: Sendable { case user, assistant }
    public let id = UUID()
    public var role: Role
    public var text: String
    public var voice = false
    public var pending = false
    public var photos: [Data] = [] // JPEGs, for thumbnails
    public var proposal: ProposalDraft?
}

public struct PendingPhoto: Identifiable, Sendable {
    public let id = UUID()
    public let jpeg: Data
}

/// A photo proposal being reviewed: tick rows, fix amounts, then apply or dismiss.
@Observable @MainActor
public final class ProposalDraft {
    public struct Row: Identifiable {
        public var row: ProposalRow
        public var picked = true
        public var quantity: String
        public var name: String
        public var unit: String
        public var location: String
        public var id: Int { row.index }
        public var editable: Bool { row.action != "remove" }
        public var isNew: Bool { row.action == "add" }
    }

    public enum State: Equatable { case editing, saving, done(String) }

    public let proposal: Proposal
    public var rows: [Row]
    public var state: State = .editing
    public var message = ""

    public init(_ proposal: Proposal) {
        self.proposal = proposal
        rows = proposal.rows.map {
            Row(row: $0, quantity: formatAmount($0.quantity), name: $0.name, unit: $0.unit ?? "", location: $0.location)
        }
    }

    public var pickedCount: Int { rows.filter(\.picked).count }

    /// The ticked rows as the API wants them, or a message saying what to fix.
    public func applyRows() -> Result<[ApplyRow], ValidationError> {
        var out: [ApplyRow] = []
        for r in rows where r.picked {
            var edit = ApplyRow(index: r.row.index)
            if r.editable {
                let text = r.quantity.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: ",", with: ".")
                guard let n = Double(text), n.isFinite, n >= 0 else {
                    return .failure(.init(message: "Check the amount for \(r.row.name)."))
                }
                edit.quantity = n
            }
            if r.isNew {
                let name = r.name.trimmingCharacters(in: .whitespaces)
                guard !name.isEmpty else { return .failure(.init(message: "Every new item needs a name.")) }
                edit.name = name
                edit.unit = r.unit.trimmingCharacters(in: .whitespaces)
                edit.location = r.location
            }
            out.append(edit)
        }
        return .success(out)
    }

    public struct ValidationError: Error, Equatable { public var message: String }
}

@Observable @MainActor
public final class ChatModel {
    public private(set) var chatId = UUID()
    public private(set) var lines: [ChatLine] = []
    public private(set) var pendingPhotos: [PendingPhoto] = []
    public private(set) var isSending = false
    public var photoNote = ""
    public let voice: VoiceSession
    let api: APIClient
    private var warmPolicy = WarmPolicy()
    private var voiceLines: [String: UUID] = [:]

    public init(api: APIClient) {
        self.api = api
        voice = VoiceSession()
        voice.onTranscript = { [weak self] id, role, text, final in
            self?.voiceTranscript(id: id, role: role, text: text, final: final)
        }
    }

    // MARK: Warm-up

    public func touch() { warmPolicy.lastActivity = Date() }

    public func warmIfNeeded(active: Bool) {
        guard warmPolicy.shouldWarm(active: active) else { return }
        warmPolicy.lastWarm = Date()
        let api = api, chatId = chatId
        Task { try? await api.warm(chatId: chatId) } // best effort
    }

    /// Run while the Assistant tab is on screen.
    public func keepWarm(isActive: @escaping @MainActor () -> Bool) async {
        warmIfNeeded(active: isActive())
        while !Task.isCancelled {
            try? await Task.sleep(for: .seconds(WarmPolicy.every))
            warmIfNeeded(active: isActive())
        }
    }

    public func newChat() {
        voice.stop(note: nil)
        chatId = UUID()
        lines = []
        voiceLines = [:]
        pendingPhotos = []
        photoNote = ""
        warmPolicy = WarmPolicy()
        warmIfNeeded(active: true)
    }

    // MARK: Photos

    public var canAddPhotos: Bool { pendingPhotos.count < PhotoEncoder.maxPhotos }

    /// Raw image data (from the picker or camera) -> downscaled, metadata-free JPEGs.
    public func addPhotos(_ raw: [Data]) async {
        touch()
        let room = PhotoEncoder.maxPhotos - pendingPhotos.count
        var notes: [String] = []
        if raw.count > room {
            notes.append("Only \(PhotoEncoder.maxPhotos) photos fit in one message, so I kept the first \(room).")
        }
        let encoded = await Task.detached(priority: .userInitiated) {
            raw.prefix(max(0, room)).map { try? PhotoEncoder.jpeg(from: $0) }
        }.value
        pendingPhotos += encoded.compactMap { $0 }.map(PendingPhoto.init(jpeg:))
        let failed = encoded.filter { $0 == nil }.count
        if failed > 0 { notes.append(failed == 1 ? "One photo couldn't be read." : "\(failed) photos couldn't be read.") }
        photoNote = notes.joined(separator: " ")
    }

    public func removePhoto(_ id: UUID) {
        pendingPhotos.removeAll { $0.id == id }
        photoNote = ""
    }

    // MARK: Typed messages

    @discardableResult
    private func append(_ line: ChatLine) -> UUID {
        lines.append(line)
        return line.id
    }

    private func update(_ id: UUID, _ change: (inout ChatLine) -> Void) {
        if let i = lines.firstIndex(where: { $0.id == id }) { change(&lines[i]) }
    }

    public func send(_ rawText: String) async {
        let text = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !isSending, !text.isEmpty || !pendingPhotos.isEmpty else { return }
        touch()
        let photos = pendingPhotos
        pendingPhotos = []
        photoNote = ""
        append(ChatLine(role: .user, text: text, photos: photos.map(\.jpeg)))
        let many = photos.count > 1
        let reply = append(ChatLine(role: .assistant,
                                    text: photos.isEmpty ? "thinking…" : "uploading \(many ? "\(photos.count) photos" : "photo")…",
                                    pending: true))
        isSending = true
        defer { isSending = false }
        do {
            var keys: [String] = []
            if !photos.isEmpty {
                keys = try await upload(photos)
                update(reply) { $0.text = "looking at your photo\(many ? "s" : "")…" }
            }
            let res = try await api.message(chatId: chatId, text: text, imageKeys: keys)
            update(reply) { $0.text = res.reply ?? ""; $0.pending = false }
            if let proposal = res.proposal {
                append(ChatLine(role: .assistant, text: "", proposal: ProposalDraft(proposal)))
            }
        } catch {
            update(reply) {
                $0.text = "Sorry, something went wrong (\(error.localizedDescription)). Try again."
                $0.pending = false
            }
        }
    }

    private func upload(_ photos: [PendingPhoto]) async throws -> [String] {
        let api = api, chatId = chatId
        return try await withThrowingTaskGroup(of: (Int, String).self) { group in
            for (i, photo) in photos.enumerated() {
                group.addTask {
                    let ticket = try await api.uploadTicket(chatId: chatId)
                    try await api.upload(jpeg: photo.jpeg, ticket: ticket)
                    return (i, ticket.key)
                }
            }
            var keys = [String](repeating: "", count: photos.count)
            for try await (i, key) in group { keys[i] = key }
            return keys
        }
    }

    // MARK: Proposals

    public func submit(_ draft: ProposalDraft, dismiss: Bool) async {
        touch()
        var rows: [ApplyRow] = []
        if !dismiss {
            switch draft.applyRows() {
            case let .success(r): rows = r
            case let .failure(err): draft.message = err.message; return
            }
        }
        draft.state = .saving
        draft.message = dismiss ? "Dismissing…" : "Saving…"
        do {
            let res = try await api.apply(chatId: chatId, proposalId: draft.proposal.id, rows: rows, dismiss: dismiss)
            draft.state = .done(res.status == "dismissed" ? "Dismissed. Nothing changed." : res.summary ?? "Done.")
            draft.message = ""
        } catch let APIError.server(status, message) where status == 409 {
            draft.state = .done(message.isEmpty ? "That proposal expired; send the photos again." : message)
            draft.message = ""
        } catch {
            draft.state = .editing
            draft.message = "Couldn't save (\(error.localizedDescription)). Try again."
        }
    }

    // MARK: Voice

    public func startVoice() async {
        touch()
        let api = api, chatId = chatId
        await voice.start { try await api.voiceURL(chatId: chatId) }
    }

    /// Non-final transcript frames are deltas to append; a final one replaces the line's text.
    func voiceTranscript(id: String, role: String, text: String, final: Bool) {
        if let lineId = voiceLines[id] {
            update(lineId) { $0.text = final ? text : $0.text + text }
        } else {
            voiceLines[id] = append(ChatLine(role: role == "user" ? .user : .assistant, text: text, voice: true))
        }
    }
}
