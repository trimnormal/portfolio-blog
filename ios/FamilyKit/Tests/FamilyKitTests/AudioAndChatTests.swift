import CoreGraphics
import Foundation
import ImageIO
import Testing
import UniformTypeIdentifiers
@testable import FamilyKit

// MARK: PCM

@Test func resamples48kTo16kInWholeFrames() {
    var r = PCMResampler(sourceRate: 48_000)
    var frames: [Data] = []
    // 1 s of a 440 Hz tone in uneven buffers, like a real tap.
    let tone = (0..<48_000).map { Float(sin(2 * Double.pi * 440 * Double($0) / 48_000) * 0.5) }
    var i = 0
    for size in [1024, 997, 4800, 333].cycled() {
        guard i < tone.count else { break }
        frames += r.push(Array(tone[i..<min(i + size, tone.count)]))
        i += size
    }
    #expect(frames.allSatisfy { $0.count == 1280 })
    #expect(frames.count == 25) // 16 000 samples = 25 frames of 640
    let first = PCM16.floats(frames[0])
    #expect(abs(first[3] - Float(sin(2 * Double.pi * 440 * 9 / 48_000) * 0.5)) < 0.001)
}

@Test func resamplerClampsAndRoundTrips() {
    var r = PCMResampler(sourceRate: 16_000)
    let frames = r.push([Float](repeating: 2, count: 641) + [Float](repeating: -2, count: 700))
    let samples = frames.flatMap { PCM16.floats($0) }
    #expect(samples.first == Float(32767) / 32768)
    #expect(samples.last == -1)
}

extension Array {
    func cycled() -> AnySequence<Element> {
        AnySequence { () -> AnyIterator<Element> in
            var i = 0
            return AnyIterator { defer { i += 1 }; return self[i % self.count] }
        }
    }
}

// MARK: Voice protocol

@Test func voiceFrames() {
    #expect(VoiceOutgoing.audio(Data([1, 2])).encoded() == #"{"data":"AQI=","type":"audio"}"#)
    #expect(VoiceOutgoing.stop.encoded() == #"{"type":"stop"}"#)
    #expect(VoiceIncoming.decode(#"{"type":"audio","data":"AQI=","rate":24000}"#) == .audio(Data([1, 2]), rate: 24_000))
    #expect(VoiceIncoming.decode(#"{"type":"transcript","role":"assistant","id":"c1","text":"Hi","final":false}"#)
        == .transcript(id: "c1", role: "assistant", text: "Hi", final: false))
    #expect(VoiceIncoming.decode(#"{"type":"tool","names":["household_manager"]}"#) == .tool(names: ["household_manager"]))
    #expect(VoiceIncoming.decode(#"{"type":"interrupted"}"#) == .interrupted)
    #expect(VoiceIncoming.decode(#"{"type":"status","text":"reconnecting voice"}"#) == .status("reconnecting voice"))
    #expect(VoiceIncoming.decode("not json") == .unknown)
}

@Test func micGate() {
    let gate = MicGate()
    #expect(!gate.isGated(now: 10))
    gate.set(bargeIn: false)
    gate.set(speaking: true, now: 10)
    #expect(gate.isGated(now: 10))
    gate.set(speaking: false, now: 11)
    #expect(gate.isGated(now: 11.3))
    #expect(!gate.isGated(now: 11.5))
    gate.set(bargeIn: true)
    gate.set(speaking: true, now: 12)
    #expect(!gate.isGated(now: 12))
    gate.set(muted: true)
    #expect(gate.isGated(now: 12))
}

// MARK: Chat

@MainActor @Test func voiceTranscriptDeltasAndFinals() {
    let chat = ChatModel(api: APIClient(tokens: TokenBox()))
    chat.voiceTranscript(id: "u1", role: "user", text: "What's in ", final: false)
    chat.voiceTranscript(id: "u1", role: "user", text: "the fridge", final: false)
    chat.voiceTranscript(id: "a1", role: "assistant", text: "Milk", final: false)
    #expect(chat.lines.map(\.text) == ["What's in the fridge", "Milk"])
    chat.voiceTranscript(id: "u1", role: "user", text: "What's in the fridge?", final: true)
    #expect(chat.lines.map(\.text) == ["What's in the fridge?", "Milk"])
    #expect(chat.lines.allSatisfy { $0.voice })
    #expect(chat.lines[0].role == .user && chat.lines[1].role == .assistant)
}

@MainActor @Test func proposalValidation() throws {
    let proposal = try JSONDecoder().decode(Proposal.self, from: Data(#"""
    {"id":"p","status":"pending","rows":[
     {"index":0,"action":"add","name":"Oat milk","quantity":2,"unit":"carton","location":"fridge"},
     {"index":1,"action":"decrease","name":"Eggs","quantity":3,"location":"fridge","current":12,"itemId":"e"},
     {"index":2,"action":"remove","name":"Pickles","quantity":1,"location":"fridge","current":1}]}
    """#.utf8))
    let draft = ProposalDraft(proposal)
    #expect(draft.pickedCount == 3)
    draft.rows[0].quantity = "1,5"
    draft.rows[2].picked = false
    #expect(try draft.applyRows().get() == [
        ApplyRow(index: 0, quantity: 1.5, name: "Oat milk", unit: "carton", location: "fridge"),
        ApplyRow(index: 1, quantity: 3),
    ])
    draft.rows[1].quantity = "-1"
    #expect(throws: ProposalDraft.ValidationError(message: "Check the amount for Eggs.")) { try draft.applyRows().get() }
    draft.rows[1].quantity = "3"
    draft.rows[0].name = " "
    #expect(throws: ProposalDraft.ValidationError(message: "Every new item needs a name.")) { try draft.applyRows().get() }
}

@Test func warmPolicy() {
    let start = Date(timeIntervalSince1970: 0)
    var p = WarmPolicy(now: start)
    #expect(p.shouldWarm(now: start, active: true))
    #expect(!p.shouldWarm(now: start, active: false))
    p.lastWarm = start
    #expect(!p.shouldWarm(now: start.addingTimeInterval(10), active: true))
    #expect(p.shouldWarm(now: start.addingTimeInterval(240), active: true))
    #expect(!p.shouldWarm(now: start.addingTimeInterval(21 * 60), active: true))
}

// MARK: Photos

func makeJPEG(width: Int, height: Int, gps: Bool) -> Data {
    let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                        space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
    ctx.setFillColor(red: 0.2, green: 0.6, blue: 0.3, alpha: 1)
    ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
    let out = NSMutableData()
    let dest = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil)!
    var props: [CFString: Any] = [:]
    if gps {
        props[kCGImagePropertyGPSDictionary] = [kCGImagePropertyGPSLatitude: 51.5, kCGImagePropertyGPSLatitudeRef: "N"]
        props[kCGImagePropertyExifDictionary] = [kCGImagePropertyExifUserComment: "secret"]
    }
    CGImageDestinationAddImage(dest, ctx.makeImage()!, props as CFDictionary)
    CGImageDestinationFinalize(dest)
    return out as Data
}

@Test func photoEncoderDownscalesAndStripsLocation() throws {
    let original = makeJPEG(width: 4000, height: 3000, gps: true)
    let originalProps = CGImageSourceCopyPropertiesAtIndex(CGImageSourceCreateWithData(original as CFData, nil)!, 0, nil) as! [CFString: Any]
    #expect(originalProps[kCGImagePropertyGPSDictionary] != nil)

    let out = try PhotoEncoder.jpeg(from: original)
    let props = CGImageSourceCopyPropertiesAtIndex(CGImageSourceCreateWithData(out as CFData, nil)!, 0, nil) as! [CFString: Any]
    #expect(props[kCGImagePropertyGPSDictionary] == nil)
    #expect((props[kCGImagePropertyExifDictionary] as? [CFString: Any])?[kCGImagePropertyExifUserComment] == nil)
    #expect(props[kCGImagePropertyPixelWidth] as? Int == 1600)
    #expect(props[kCGImagePropertyPixelHeight] as? Int == 1200)
    #expect(out.starts(with: [0xFF, 0xD8]))
}

@Test func photoEncoderNeverUpscales() throws {
    let out = try PhotoEncoder.jpeg(from: makeJPEG(width: 300, height: 200, gps: false))
    let props = CGImageSourceCopyPropertiesAtIndex(CGImageSourceCreateWithData(out as CFData, nil)!, 0, nil) as! [CFString: Any]
    #expect(props[kCGImagePropertyPixelWidth] as? Int == 300)
    #expect(throws: PhotoEncoder.Failure.self) { try PhotoEncoder.jpeg(from: Data("nope".utf8)) }
}
