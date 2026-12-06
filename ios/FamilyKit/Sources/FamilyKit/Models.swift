import Foundation

/// The API's "number or empty string" fields (`keepAtLeast`, `remaining`, shopping `quantity`).
public struct Blankable: Codable, Hashable, Sendable {
    public var value: Double?
    public init(_ value: Double?) { self.value = value }

    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { value = nil }
        else if let n = try? c.decode(Double.self) { value = n }
        else if let s = try? c.decode(String.self) { value = Double(s) }
        else { value = nil }
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        if let value { try c.encode(value) } else { try c.encode("") }
    }
}

public enum Locations {
    public static let all = ["pantry", "fridge", "freezer", "spices", "other"]
}

/// Formats an amount like the web pages: whole numbers without ".0", up to 3 decimals.
public func formatAmount(_ n: Double) -> String {
    let rounded = (n * 1000).rounded() / 1000
    if rounded == rounded.rounded() { return String(Int(rounded)) }
    return String(rounded)
}

public func amountText(_ quantity: Double?, _ unit: String) -> String {
    guard let quantity else { return unit }
    return unit.isEmpty ? formatAmount(quantity) : "\(formatAmount(quantity)) \(unit)"
}

// MARK: Kitchen

public struct KitchenItem: Codable, Identifiable, Hashable, Sendable {
    public var id: String
    public var name: String
    public var quantity: Double
    public var unit: String
    public var location: String
    public var expires: String
    public var notes: String
    public var keepAtLeast: Blankable
    /// Percent (0-100) left in the open container, e.g. a half-used jar of cumin.
    public var remaining: Blankable
    public var updatedAt: String?
    public var updatedBy: String?
    /// Only in /api/shopping/needs: whether it's already on the list.
    public var onList: Bool?

    enum CodingKeys: String, CodingKey {
        case id, name, quantity, unit, location, expires, notes, keepAtLeast, remaining, updatedAt, updatedBy, onList
    }

    public init(id: String, name: String, quantity: Double = 1, unit: String = "", location: String = "pantry",
                expires: String = "", notes: String = "", keepAtLeast: Double? = nil, remaining: Double? = nil) {
        self.id = id; self.name = name; self.quantity = quantity; self.unit = unit; self.location = location
        self.expires = expires; self.notes = notes; self.keepAtLeast = Blankable(keepAtLeast)
        self.remaining = Blankable(remaining)
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        quantity = try c.decodeIfPresent(Double.self, forKey: .quantity) ?? 0
        unit = try c.decodeIfPresent(String.self, forKey: .unit) ?? ""
        location = try c.decodeIfPresent(String.self, forKey: .location) ?? "pantry"
        expires = try c.decodeIfPresent(String.self, forKey: .expires) ?? ""
        notes = try c.decodeIfPresent(String.self, forKey: .notes) ?? ""
        keepAtLeast = try c.decodeIfPresent(Blankable.self, forKey: .keepAtLeast) ?? Blankable(nil)
        remaining = try c.decodeIfPresent(Blankable.self, forKey: .remaining) ?? Blankable(nil)
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt)
        updatedBy = try c.decodeIfPresent(String.self, forKey: .updatedBy)
        onList = try c.decodeIfPresent(Bool.self, forKey: .onList)
    }

    public var draft: ItemDraft {
        ItemDraft(name: name, quantity: quantity, unit: unit, location: location, expires: expires,
                  notes: notes, keepAtLeast: keepAtLeast.value, remaining: remaining.value)
    }

    /// The last container at or below this percent counts as low (same as the API's LOW_REMAINING).
    public static let lowRemaining = 25.0

    /// Run out, below the keep-at-least level, or the last container nearly used up.
    public var isLow: Bool {
        if quantity == 0 { return true }
        if let keep = keepAtLeast.value, quantity < keep { return true }
        if let left = remaining.value, quantity <= 1, left <= Self.lowRemaining { return true }
        return false
    }

    /// How many to buy to get back to keep-at-least, if that's set and we're short.
    public var shortfall: Double? {
        guard let keep = keepAtLeast.value, keep > quantity else { return nil }
        return keep - quantity
    }

    public func expiry(today: Date = Date(), calendar: Calendar = .current) -> Expiry {
        guard let days = daysUntil(expires, today: today, calendar: calendar) else { return .none }
        if days < 0 { return .expired }
        if days <= Expiry.soonDays { return .soon(days: days) }
        return .fine
    }
}

public enum Expiry: Equatable, Sendable {
    case none, fine, expired, soon(days: Int)
    public static let soonDays = 3

    public var label: String? {
        switch self {
        case .expired: "expired"
        case .soon(0): "today"
        case let .soon(days): "\(days)d"
        default: nil
        }
    }

    public var isAttention: Bool {
        switch self { case .expired, .soon: true; default: false }
    }
}

/// Days from today to a `YYYY-MM-DD` date, in the device's calendar (like the web page).
public func daysUntil(_ date: String, today: Date = Date(), calendar: Calendar = .current) -> Int? {
    let parts = date.split(separator: "-").compactMap { Int($0) }
    guard parts.count == 3,
          let target = calendar.date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2]))
    else { return nil }
    return calendar.dateComponents([.day], from: calendar.startOfDay(for: today), to: target).day
}

/// Body for POST and PUT /api/kitchen/items (PUT replaces the whole item).
public struct ItemDraft: Codable, Hashable, Sendable {
    public var name: String
    public var quantity: Double
    public var unit: String
    public var location: String
    public var expires: String
    public var notes: String
    public var keepAtLeast: Blankable
    public var remaining: Blankable

    public init(name: String = "", quantity: Double = 1, unit: String = "", location: String = "pantry",
                expires: String = "", notes: String = "", keepAtLeast: Double? = nil, remaining: Double? = nil) {
        self.name = name; self.quantity = quantity; self.unit = unit; self.location = location
        self.expires = expires; self.notes = notes; self.keepAtLeast = Blankable(keepAtLeast)
        self.remaining = Blankable(remaining)
    }
}

struct ItemList: Decodable { var items: [KitchenItem] }

// MARK: Shopping

public struct ShoppingEntry: Decodable, Identifiable, Hashable, Sendable {
    public var id: String
    public var name: String
    public var quantity: Blankable
    public var unit: String
    public var notes: String
    public var itemId: String?
    public var checked: Bool
    public var alreadyOnList: Bool
    /// After checking off with restock: the kitchen item it updated or created. `.some(nil)` is what
    /// older APIs sent when it wasn't in the kitchen inventory.
    public var restocked: KitchenItem??
    /// True when the kitchen didn't have it, so restock created it (in the pantry).
    public var restockedNew: Bool

    enum CodingKeys: String, CodingKey {
        case id, name, quantity, unit, notes, itemId, checked, alreadyOnList, restocked, restockedNew
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        quantity = try c.decodeIfPresent(Blankable.self, forKey: .quantity) ?? Blankable(nil)
        unit = try c.decodeIfPresent(String.self, forKey: .unit) ?? ""
        notes = try c.decodeIfPresent(String.self, forKey: .notes) ?? ""
        itemId = try c.decodeIfPresent(String.self, forKey: .itemId)
        checked = try c.decodeIfPresent(Bool.self, forKey: .checked) ?? false
        alreadyOnList = try c.decodeIfPresent(Bool.self, forKey: .alreadyOnList) ?? false
        restockedNew = try c.decodeIfPresent(Bool.self, forKey: .restockedNew) ?? false
        if c.contains(.restocked) {
            restocked = .some(try c.decodeIfPresent(KitchenItem.self, forKey: .restocked))
        } else {
            restocked = nil
        }
    }
}

public struct NewEntry: Encodable, Sendable {
    public var name: String
    public var quantity: Double?
    public var unit: String
    public var notes: String
    public var itemId: String?

    public init(name: String, quantity: Double? = nil, unit: String = "", notes: String = "", itemId: String? = nil) {
        self.name = name; self.quantity = quantity; self.unit = unit; self.notes = notes; self.itemId = itemId
    }

    /// What the "add to list" buttons send for a kitchen item: the shortfall, if any.
    public static func restock(_ item: KitchenItem) -> NewEntry {
        NewEntry(name: item.name, quantity: item.shortfall, unit: item.unit, itemId: item.id)
    }
}

struct EntryList: Decodable { var items: [ShoppingEntry] }

public struct Needs: Decodable, Sendable {
    public var out: [KitchenItem] = []
    public var low: [KitchenItem] = []
    public var expired: [KitchenItem] = []
    public var expiringSoon: [KitchenItem] = []

    public init() {}

    enum CodingKeys: String, CodingKey { case out, low, expired, expiringSoon }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        out = try c.decodeIfPresent([KitchenItem].self, forKey: .out) ?? []
        low = try c.decodeIfPresent([KitchenItem].self, forKey: .low) ?? []
        expired = try c.decodeIfPresent([KitchenItem].self, forKey: .expired) ?? []
        expiringSoon = try c.decodeIfPresent([KitchenItem].self, forKey: .expiringSoon) ?? []
    }

    public struct Suggestion: Identifiable, Hashable, Sendable {
        public var item: KitchenItem
        public var detail: String
        public var id: String { item.id + detail }
    }

    /// "Might need" rows, in the web page's order, leaving out what's already on the list.
    public var suggestions: [Suggestion] {
        var rows: [Suggestion] = []
        for item in out where item.onList != true { rows.append(.init(item: item, detail: "out")) }
        for item in low where item.onList != true {
            let left = item.remaining.value.map { ", \(formatAmount($0))% left" } ?? ""
            let keep = item.keepAtLeast.value.map { ", keep \(amountText($0, item.unit))" } ?? ""
            rows.append(.init(item: item, detail: "low: \(amountText(item.quantity, item.unit))\(left)\(keep)"))
        }
        for item in expired where item.onList != true { rows.append(.init(item: item, detail: "expired (\(item.expires))")) }
        for item in expiringSoon where item.onList != true {
            rows.append(.init(item: item, detail: "expiring soon (\(item.expires))"))
        }
        return rows
    }
}

// MARK: Account

public struct Me: Decodable, Sendable, Equatable {
    public var sub: String
    public var email: String
    public var name: String
    public var passkey: Bool?
}

public struct SessionToken: Codable, Sendable, Equatable {
    public var token: String
    public var expiresAt: Date

    public init(token: String, expiresAt: Date) { self.token = token; self.expiresAt = expiresAt }
    public func isValid(now: Date = Date()) -> Bool { expiresAt > now.addingTimeInterval(60) }
}

struct RedeemResult: Decodable { var session: String; var expiresAt: Double }

// MARK: Assistant

public struct AssistantReply: Decodable, Sendable {
    public var reply: String?
    public var proposal: Proposal?
}

public struct Proposal: Decodable, Identifiable, Hashable, Sendable {
    public var id: String
    public var status: String?
    public var rows: [ProposalRow]
}

public struct ProposalRow: Decodable, Hashable, Sendable {
    public var index: Int
    public var action: String // add | increase | decrease | remove
    public var name: String
    public var quantity: Double
    public var unit: String?
    public var location: String
    public var expires: String?
    public var itemId: String?
    public var current: Double?
    public var note: String?

    public var actionLabel: String {
        switch action {
        case "add": "Add"
        case "increase": "Add to"
        case "decrease": "Use from"
        case "remove": "Remove"
        default: action.capitalized
        }
    }
}

public struct ApplyRow: Encodable, Equatable, Sendable {
    public var index: Int
    public var quantity: Double?
    public var name: String?
    public var unit: String?
    public var location: String?
}

public struct ApplyResult: Decodable, Sendable {
    public var applied: [String]?
    public var failed: [String]?
    public var skipped: [String]?
    public var summary: String?
    public var status: String?
}

public struct UploadTicket: Decodable, Sendable {
    public var url: String
    public var fields: [String: String]
    public var key: String
    public var maxBytes: Int
}

struct ConnectResult: Decodable { var url: String }
