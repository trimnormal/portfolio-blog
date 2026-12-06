import Foundation
import Observation

public struct KitchenSection: Identifiable, Sendable {
    public var location: String
    public var items: [KitchenItem]
    public var id: String { location }
}

@Observable @MainActor
public final class KitchenModel {
    public private(set) var items: [KitchenItem] = []
    public private(set) var loaded = false
    public var filter = ""
    public var status = ""
    let api: APIClient

    public init(api: APIClient) { self.api = api }

    public var sections: [KitchenSection] {
        let q = filter.trimmingCharacters(in: .whitespaces).lowercased()
        let shown = items.filter { q.isEmpty || "\($0.name) \($0.notes) \($0.location)".lowercased().contains(q) }
        return Locations.all.compactMap { loc in
            let group = shown.filter { $0.location == loc }
            return group.isEmpty ? nil : KitchenSection(location: loc, items: group)
        }
    }

    public var summary: String {
        let attention = items.filter { $0.expiry().isAttention }.count
        return "\(items.count) items" + (attention > 0 ? ", \(attention) expired or expiring soon" : "")
    }

    public func load() async {
        do {
            items = try await api.kitchenItems()
            loaded = true
        } catch {
            status = "Couldn't load the kitchen: \(error.localizedDescription)"
        }
    }

    /// Run a change, then reload (someone else may have changed things too).
    private func run(_ action: () async throws -> String?) async {
        do {
            let message = try await action()
            await load()
            status = message ?? ""
        } catch {
            status = "Error: \(error.localizedDescription)"
            await load()
        }
    }

    public func adjust(_ item: KitchenItem, by delta: Double) async {
        var draft = item.draft
        draft.quantity = max(0, item.quantity + delta)
        await run { _ = try await api.updateItem(item.id, draft); return nil }
    }

    public func addToList(_ item: KitchenItem) async {
        await run {
            let entry = try await api.addEntry(.restock(item))
            return entry.alreadyOnList ? "\(item.name) is already on the shopping list."
                : "Added \(item.name) to the shopping list."
        }
    }

    public func delete(_ item: KitchenItem) async {
        await run { try await api.deleteItem(item.id); return "Deleted \(item.name)." }
    }

    public func save(_ draft: ItemDraft, id: String?) async {
        await run {
            if let id { _ = try await api.updateItem(id, draft) } else { _ = try await api.createItem(draft) }
            return "Saved \(draft.name)."
        }
    }
}
