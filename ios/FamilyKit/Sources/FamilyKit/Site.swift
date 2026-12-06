import Foundation

/// Where the app talks to. Everything goes through CloudFront (it adds X-Origin-Verify), the same
/// way the web pages do.
public enum Site {
    public static let origin = URL(string: "https://zacharycorbishley.com")!
    /// The URL scheme the sign-in callback hands the session to (docs/adr/0016).
    public static let callbackScheme = "familyapps"
    public static let sessionCookie = "__Host-session"
}
