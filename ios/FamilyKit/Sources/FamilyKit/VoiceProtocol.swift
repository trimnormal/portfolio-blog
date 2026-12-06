import Foundation

/// JSON text frames between the app and the household agent (agent/src/household_agent/protocol.py).
public enum VoiceOutgoing: Sendable, Equatable {
    case audio(Data) // 16 kHz PCM16 LE mono
    case stop

    public func encoded() -> String {
        let object: [String: String] = switch self {
        case let .audio(pcm): ["type": "audio", "data": pcm.base64EncodedString()]
        case .stop: ["type": "stop"]
        }
        let data = try! JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
        return String(decoding: data, as: UTF8.self)
    }
}

public enum VoiceIncoming: Sendable, Equatable {
    case audio(Data, rate: Double) // PCM16 LE mono, 24 kHz
    case transcript(id: String, role: String, text: String, final: Bool)
    case tool(names: [String])
    case interrupted
    case status(String)
    case error(String)
    case unknown

    public static func decode(_ text: String) -> VoiceIncoming {
        guard let object = try? JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any],
              let type = object["type"] as? String
        else { return .unknown }
        let string = { (key: String) in object[key] as? String ?? "" }
        switch type {
        case "audio":
            guard let pcm = Data(base64Encoded: string("data")) else { return .unknown }
            return .audio(pcm, rate: (object["rate"] as? NSNumber)?.doubleValue ?? 24_000)
        case "transcript":
            let id = object["id"].map { "\($0)" } ?? ""
            return .transcript(id: id, role: string("role"), text: string("text"), final: object["final"] as? Bool ?? false)
        case "tool": return .tool(names: object["names"] as? [String] ?? [])
        case "interrupted": return .interrupted
        case "status": return .status(string("text"))
        case "error": return .error(string("text"))
        default: return .unknown
        }
    }
}
