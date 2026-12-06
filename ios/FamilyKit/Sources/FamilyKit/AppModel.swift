import Foundation
import Observation
import os
import Security

public protocol SessionStoring: Sendable {
    func load() -> SessionToken?
    func save(_ token: SessionToken)
    func clear()
}

/// The session token lives in the Keychain, on this device only.
public struct KeychainStore: SessionStoring {
    let service: String
    public init(service: String = "family-apps.session") { self.service = service }

    private var query: [CFString: Any] {
        [kSecClass: kSecClassGenericPassword, kSecAttrService: service, kSecAttrAccount: "session"]
    }

    public func load() -> SessionToken? {
        var q = query
        q[kSecReturnData] = true
        q[kSecMatchLimit] = kSecMatchLimitOne
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let data = out as? Data else { return nil }
        return try? JSONDecoder().decode(SessionToken.self, from: data)
    }

    public func save(_ token: SessionToken) {
        clear()
        var q = query
        q[kSecValueData] = try? JSONEncoder().encode(token)
        q[kSecAttrAccessible] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(q as CFDictionary, nil)
    }

    public func clear() { SecItemDelete(query as CFDictionary) }
}

/// Lets the API client report a 401 back to the app model it was created for.
final class SignOutRelay: Sendable {
    private let handler = OSAllocatedUnfairLock<(@Sendable () -> Void)?>(initialState: nil)
    func set(_ fn: @escaping @Sendable () -> Void) { handler.withLock { $0 = fn } }
    func fire() { handler.withLock { $0 }?() }
}

public enum SignInError: Error, LocalizedError {
    case noHandoff
    public var errorDescription: String? { "Sign-in didn't finish. Please try again." }
}

/// Signed-in state, shared by every tab.
@Observable @MainActor
public final class AppModel {
    public private(set) var session: SessionToken?
    public private(set) var me: Me?
    public let api: APIClient
    private let tokens: TokenBox
    private let store: SessionStoring

    public var isSignedIn: Bool { session != nil }

    public init(store: SessionStoring = KeychainStore(), origin: URL = Site.origin, urlSession: URLSession = APIClient.makeSession()) {
        let saved = store.load().flatMap { $0.isValid() ? $0 : nil }
        let tokens = TokenBox(saved?.token)
        let relay = SignOutRelay()
        self.store = store
        self.tokens = tokens
        session = saved
        api = APIClient(origin: origin, tokens: tokens, session: urlSession, onSignedOut: { relay.fire() })
        relay.set { [weak self] in Task { @MainActor in self?.signOut() } }
    }

    /// `authenticate(url, callbackScheme)` shows the sign-in sheet (ASWebAuthenticationSession)
    /// and returns the callback URL.
    public func signIn(authenticate: (URL, String) async throws -> URL) async throws {
        let pkce = PKCE.random()
        let callback = try await authenticate(pkce.loginURL(origin: api.origin), Site.callbackScheme)
        guard let handoff = PKCE.handoff(from: callback) else { throw SignInError.noHandoff }
        let token = try await api.redeem(handoff: handoff, verifier: pkce.verifier)
        store.save(token)
        tokens.set(token.token)
        session = token
        await refreshMe()
    }

    public func refreshMe() async {
        me = try? await api.me()
    }

    /// Forget the session on this device. (Sessions are stateless: a copied token stays valid
    /// until it expires, same as a copied browser cookie.)
    public func signOut() {
        store.clear()
        tokens.set(nil)
        session = nil
        me = nil
    }

    /// Called when the app comes to the foreground: drop an expired session.
    public func checkExpiry(now: Date = Date()) {
        if let session, !session.isValid(now: now) { signOut() }
    }
}
