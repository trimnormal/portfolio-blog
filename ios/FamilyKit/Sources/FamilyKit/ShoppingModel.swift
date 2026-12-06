import Foundation
import Observation

@Observable @MainActor
public final class ShoppingModel {
    public private(set) var entries: [ShoppingEntry] = []
    public private(set) var needs = Needs()
    public private(set) var loaded = false
    public var status = ""
    let api: APIClient

    public init(api: APIClient) { self.api = api }

    public var open: [ShoppingEntry] { entries.filter { !$0.checked } }
    public var done: [ShoppingEntry] { entries.filter(\.checked) }

    public func load() async {
        do {
            async let entries = api.shoppingEntries()
            async let needs = api.needs()
            (self.entries, self.needs) = try await (entries, needs)
            loaded = true
        } catch {
            if !loaded { status = "Couldn't load the list: \(error.localizedDescription)" }
        }
    }

    private func run(_ action: () async throws -> String) async {
        do {
            let message = try await action()
            await load()
            status = message
        } catch {
            status = "Error: \(error.localizedDescription)"
        }
    }

    public func toggle(_ entry: ShoppingEntry, restock: Bool) async {
        await run {
            let updated = try await api.setChecked(entry.id, checked: !entry.checked, restock: !entry.checked && restock)
            return entry.checked ? "\(entry.name) is back on the list." : Self.restockMessage(updated)
        }
    }

    nonisolated static func restockMessage(_ entry: ShoppingEntry) -> String {
        guard let restocked = entry.restocked else { return "\(entry.name) checked off." }
        guard let item = restocked else {
            return "\(entry.name) checked off (not in the kitchen inventory, so nothing to restock)."
        }
        if entry.restockedNew {
            return "\(entry.name) checked off and added to the kitchen: "
                + "\(amountText(item.quantity, item.unit)) \(item.name) in the \(item.location)."
        }
        return "\(entry.name) checked off; kitchen now has \(amountText(item.quantity, item.unit)) \(item.name)."
    }

    public func remove(_ entry: ShoppingEntry) async {
        await run { try await api.deleteEntry(entry.id); return "Removed \(entry.name)." }
    }

    public func add(_ entry: NewEntry) async {
        await run {
            let added = try await api.addEntry(entry)
            return added.alreadyOnList ? "\(added.name) is already on the list." : "Added \(added.name)."
        }
    }

    public func add(suggestion: Needs.Suggestion) async {
        await run { _ = try await api.addEntry(.restock(suggestion.item)); return "Added \(suggestion.item.name)." }
    }

    public func clearChecked() async {
        await run { "Cleared \(try await api.clearChecked())." }
    }
}
