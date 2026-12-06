import Foundation
import os

public enum APIError: Error, LocalizedError, Equatable {
    case signedOut
    case server(status: Int, message: String)
    case badResponse

    public var errorDescription: String? {
        switch self {
        case .signedOut: "Signed out"
        case let .server(_, message): message
        case .badResponse: "Unexpected response from the server"
        }
    }

    public var status: Int? {
        if case let .server(status, _) = self { return status }
        return nil
    }
}

/// Thread-safe holder for the session token, read by the API client from any task.
public final class TokenBox: Sendable {
    private let lock = OSAllocatedUnfairLock<String?>(initialState: nil)
    public init(_ token: String? = nil) { set(token) }
    public func get() -> String? { lock.withLock { $0 } }
    public func set(_ token: String?) { lock.withLock { $0 = token } }
}

/// Calls the family API the way the web pages' `api()` helper does, plus what a browser would add
/// on its own: the session cookie and an `Origin` header (writes are refused without it).
public final class APIClient: Sendable {
    public let origin: URL
    public let tokens: TokenBox
    let session: URLSession
    let onSignedOut: @Sendable () -> Void

    public init(origin: URL = Site.origin, tokens: TokenBox, session: URLSession = APIClient.makeSession(),
                onSignedOut: @escaping @Sendable () -> Void = {}) {
        self.origin = origin
        self.tokens = tokens
        self.session = session
        self.onSignedOut = onSignedOut
    }

    /// No cookie jar or cache: the session cookie is sent by hand from the Keychain copy.
    public static func makeSession() -> URLSession {
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.urlCache = nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.timeoutIntervalForRequest = 60 // the assistant can take a while on photos
        return URLSession(configuration: config)
    }

    public func makeRequest(_ method: String, _ path: String, body: Data? = nil) -> URLRequest {
        var request = URLRequest(url: URL(string: path, relativeTo: origin)!.absoluteURL)
        request.httpMethod = method
        request.setValue(origin.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")),
                         forHTTPHeaderField: "Origin")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let token = tokens.get() {
            request.setValue("\(Site.sessionCookie)=\(token)", forHTTPHeaderField: "Cookie")
        }
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        return request
    }

    @discardableResult
    func raw(_ method: String, _ path: String, body: Data?) async throws -> Data {
        let request = makeRequest(method, path, body: body)
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw APIError.badResponse }
        if http.statusCode == 401, request.value(forHTTPHeaderField: "Cookie") != nil {
            onSignedOut()
            throw APIError.signedOut
        }
        guard (200..<300).contains(http.statusCode) else {
            throw APIError.server(status: http.statusCode, message: Self.errorMessage(data, status: http.statusCode))
        }
        return data
    }

    static func errorMessage(_ data: Data, status: Int) -> String {
        struct Body: Decodable { var error: String }
        if let body = try? JSONDecoder().decode(Body.self, from: data) { return body.error }
        // CloudFront's HTML 404 page, API Gateway's plain 500s, the WAF's 403.
        return HTTPURLResponse.localizedString(forStatusCode: status).capitalized
    }

    public func get<T: Decodable>(_ path: String) async throws -> T {
        try JSONDecoder().decode(T.self, from: try await raw("GET", path, body: nil))
    }

    public func send<T: Decodable>(_ method: String, _ path: String, _ body: some Encodable) async throws -> T {
        let data = try await raw(method, path, body: try JSONEncoder().encode(body))
        return try JSONDecoder().decode(T.self, from: data)
    }

    public func send(_ method: String, _ path: String, _ body: some Encodable) async throws {
        try await raw(method, path, body: try JSONEncoder().encode(body))
    }

    public func send(_ method: String, _ path: String) async throws {
        try await raw(method, path, body: nil)
    }
}

// MARK: Routes (docs/api.md)

public extension APIClient {
    // Auth
    func redeem(handoff: String, verifier: String) async throws -> SessionToken {
        let result: RedeemResult = try await send("POST", "/api/auth/native/redeem",
                                                  ["handoff": handoff, "verifier": verifier])
        return SessionToken(token: result.session, expiresAt: Date(timeIntervalSince1970: result.expiresAt))
    }

    func me() async throws -> Me { try await get("/api/me") }

    // Kitchen
    func kitchenItems() async throws -> [KitchenItem] { (try await get("/api/kitchen/items") as ItemList).items }

    func createItem(_ draft: ItemDraft) async throws -> KitchenItem {
        try await send("POST", "/api/kitchen/items", draft)
    }

    func updateItem(_ id: String, _ draft: ItemDraft) async throws -> KitchenItem {
        try await send("PUT", "/api/kitchen/items/\(id)", draft)
    }

    func deleteItem(_ id: String) async throws { try await send("DELETE", "/api/kitchen/items/\(id)") }

    // Shopping
    func shoppingEntries() async throws -> [ShoppingEntry] { (try await get("/api/shopping/items") as EntryList).items }
    func needs() async throws -> Needs { try await get("/api/shopping/needs") }

    func addEntry(_ entry: NewEntry) async throws -> ShoppingEntry {
        try await send("POST", "/api/shopping/items", entry)
    }

    func setChecked(_ id: String, checked: Bool, restock: Bool) async throws -> ShoppingEntry {
        try await send("PUT", "/api/shopping/items/\(id)", ["checked": checked, "restock": restock])
    }

    func deleteEntry(_ id: String) async throws { try await send("DELETE", "/api/shopping/items/\(id)") }

    func clearChecked() async throws -> Int {
        struct Removed: Decodable { var removed: Int }
        let data = try await raw("POST", "/api/shopping/clear-checked", body: nil)
        return try JSONDecoder().decode(Removed.self, from: data).removed
    }

    // Assistant
    func warm(chatId: UUID) async throws {
        try await send("POST", "/api/assistant/message", WarmBody(chatId: chatId.uuidString.lowercased()))
    }

    func message(chatId: UUID, text: String, imageKeys: [String]) async throws -> AssistantReply {
        try await send("POST", "/api/assistant/message",
                       MessageBody(chatId: chatId.uuidString.lowercased(), text: text,
                                   imageKeys: imageKeys.isEmpty ? nil : imageKeys))
    }

    func apply(chatId: UUID, proposalId: String, rows: [ApplyRow], dismiss: Bool) async throws -> ApplyResult {
        try await send("POST", "/api/assistant/apply",
                       ApplyBody(chatId: chatId.uuidString.lowercased(), proposalId: proposalId, rows: rows,
                                 dismiss: dismiss ? true : nil))
    }

    func uploadTicket(chatId: UUID) async throws -> UploadTicket {
        try await send("POST", "/api/assistant/upload-url", ["chatId": chatId.uuidString.lowercased()])
    }

    func voiceURL(chatId: UUID) async throws -> URL {
        let result: ConnectResult = try await send("POST", "/api/assistant/connect",
                                                   ["chatId": chatId.uuidString.lowercased()])
        guard let url = URL(string: result.url) else { throw APIError.badResponse }
        return url
    }

    /// Pre-signed POST straight to the uploads bucket (CloudFront's WAF blocks big bodies).
    func upload(jpeg: Data, ticket: UploadTicket) async throws {
        guard jpeg.count <= ticket.maxBytes else {
            throw APIError.server(status: 413, message: "That photo is too large")
        }
        guard let url = URL(string: ticket.url) else { throw APIError.badResponse }
        let form = Multipart.s3Post(fields: ticket.fields, file: jpeg, filename: "photo.jpg", contentType: "image/jpeg")
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue(form.contentType, forHTTPHeaderField: "Content-Type")
        let (_, response) = try await session.upload(for: request, from: form.body)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            throw APIError.server(status: (response as? HTTPURLResponse)?.statusCode ?? 0, message: "Upload failed")
        }
    }
}

private struct WarmBody: Encodable { var chatId: String; var warm = true }
private struct MessageBody: Encodable { var chatId: String; var text: String; var imageKeys: [String]? }
private struct ApplyBody: Encodable {
    var chatId: String; var proposalId: String; var rows: [ApplyRow]; var dismiss: Bool?
}
