import CryptoKit
import Foundation

/// The app's own PKCE pair for the native sign-in handoff. The verifier never leaves the device
/// until it's sent to /api/auth/native/redeem, so a handoff caught by another app is useless.
public struct PKCE: Sendable, Equatable {
    public let verifier: String
    public let challenge: String

    public init(verifier: String) {
        self.verifier = verifier
        challenge = Self.base64URL(Data(SHA256.hash(data: Data(verifier.utf8))))
    }

    /// 32 random bytes -> a 43-character verifier.
    public static func random() -> PKCE {
        var rng = SystemRandomNumberGenerator()
        let bytes = (0..<32).map { _ in UInt8.random(in: .min ... .max, using: &rng) }
        return PKCE(verifier: base64URL(Data(bytes)))
    }

    public static func base64URL(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    /// `/api/auth/native/login?challenge=…`, to open in an ASWebAuthenticationSession.
    public func loginURL(origin: URL = Site.origin) -> URL {
        var parts = URLComponents(url: origin.appendingPathComponent("api/auth/native/login"), resolvingAgainstBaseURL: false)!
        parts.queryItems = [URLQueryItem(name: "challenge", value: challenge)]
        return parts.url!
    }

    /// The handoff token from `familyapps://auth?handoff=…`, or nil for anything else.
    public static func handoff(from url: URL) -> String? {
        guard url.scheme == Site.callbackScheme, url.host == "auth",
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
        else { return nil }
        return items.first(where: { $0.name == "handoff" })?.value.flatMap { $0.isEmpty ? nil : $0 }
    }
}
