import Foundation
import os
import Testing
@testable import FamilyKit

/// Answers requests from a closure, recording them.
final class StubProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var handler: ((URLRequest) -> (Int, Data))?
    nonisolated(unsafe) static var seen: [URLRequest] = []

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        var request = request
        if request.httpBody == nil, let stream = request.httpBodyStream {
            stream.open()
            var data = Data()
            var buf = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable { let n = stream.read(&buf, maxLength: 4096); if n <= 0 { break }; data.append(buf, count: n) }
            request.httpBody = data
        }
        Self.seen.append(request)
        let (status, body) = Self.handler!(request)
        client?.urlProtocol(self, didReceive: HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!,
                            cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

final class MemoryStore: SessionStoring, @unchecked Sendable {
    var token: SessionToken?
    func load() -> SessionToken? { token }
    func save(_ token: SessionToken) { self.token = token }
    func clear() { token = nil }
}

@MainActor @Test func signInRedeemsHandoffWithVerifier() async throws {
    let config = URLSessionConfiguration.ephemeral
    config.protocolClasses = [StubProtocol.self]
    StubProtocol.seen = []
    StubProtocol.handler = { req in
        switch req.url!.path {
        case "/api/auth/native/redeem": (200, Data(#"{"session":"abc.def","expiresAt":4102444800}"#.utf8))
        case "/api/me": req.value(forHTTPHeaderField: "Cookie") == "__Host-session=abc.def"
            ? (200, Data(#"{"sub":"u","email":"e","name":"Zach","passkey":true}"#.utf8)) : (401, Data())
        default: (404, Data())
        }
    }
    let store = MemoryStore()
    let app = AppModel(store: store, urlSession: URLSession(configuration: config))
    #expect(!app.isSignedIn)

    var challenge = ""
    try await app.signIn { url, scheme in
        #expect(scheme == "familyapps")
        challenge = URLComponents(url: url, resolvingAgainstBaseURL: false)!.queryItems!.first!.value!
        return URL(string: "familyapps://auth?handoff=h.t")!
    }
    #expect(app.isSignedIn && app.me?.name == "Zach" && store.token?.token == "abc.def")

    let redeem = StubProtocol.seen.first { $0.url!.path == "/api/auth/native/redeem" }!
    let body = try JSONSerialization.jsonObject(with: redeem.httpBody!) as! [String: String]
    #expect(body["handoff"] == "h.t")
    #expect(PKCE(verifier: body["verifier"]!).challenge == challenge)
    #expect(redeem.value(forHTTPHeaderField: "Origin") == "https://zacharycorbishley.com")

    // A 401 with a session means it's gone: sign out.
    StubProtocol.handler = { _ in (401, Data(#"{"error":"Sign in required"}"#.utf8)) }
    await #expect(throws: APIError.signedOut) { _ = try await app.api.kitchenItems() }
    try await Task.sleep(for: .milliseconds(50))
    #expect(!app.isSignedIn && store.token == nil)
}
