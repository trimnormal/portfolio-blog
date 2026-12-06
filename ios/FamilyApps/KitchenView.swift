import FamilyKit
import SwiftUI

struct KitchenView: View {
    @Bindable var model: KitchenModel
    @State private var editing: EditTarget?
    @State private var deleting: KitchenItem?

    struct EditTarget: Identifiable {
        var item: KitchenItem?
        var id: String { item?.id ?? "new" }
    }

    var body: some View {
        NavigationStack {
            List {
                if !model.status.isEmpty {
                    Text(model.status).font(.footnote).foregroundStyle(.secondary)
                }
                ForEach(model.sections) { section in
                    Section("\(section.location.capitalized) (\(section.items.count))") {
                        ForEach(section.items) { item in
                            KitchenRow(item: item, model: model)
                                .contentShape(Rectangle())
                                .onTapGesture { editing = EditTarget(item: item) }
                                .swipeActions(edge: .trailing) {
                                    Button("Delete", role: .destructive) { deleting = item }
                                    Button("List") { Task { await model.addToList(item) } }.tint(.blue)
                                }
                        }
                    }
                }
            }
            .overlay {
                if model.loaded && model.sections.isEmpty {
                    ContentUnavailableView(model.items.isEmpty ? "Nothing here yet" : "No matches",
                                           systemImage: "refrigerator",
                                           description: Text(model.items.isEmpty ? "Add the first item with +." : "Nothing matches that search."))
                }
            }
            .searchable(text: $model.filter, prompt: "Filter")
            .refreshable { await model.load() }
            .navigationTitle("Kitchen")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Text(model.summary).font(.caption).foregroundStyle(.secondary)
                }
                ToolbarItem(placement: .primaryAction) {
                    Button { editing = EditTarget(item: nil) } label: { Image(systemName: "plus") }
                        .accessibilityLabel("Add an item")
                }
            }
            .sheet(item: $editing) { target in
                ItemEditor(item: target.item) { draft in
                    Task { await model.save(draft, id: target.item?.id) }
                }
            }
            .confirmationDialog("Delete \(deleting?.name ?? "")?", isPresented: Binding(
                get: { deleting != nil }, set: { if !$0 { deleting = nil } }
            ), titleVisibility: .visible) {
                Button("Delete", role: .destructive) {
                    if let item = deleting { Task { await model.delete(item) } }
                }
            }
            .task { await model.load() }
        }
    }
}

struct KitchenRow: View {
    let item: KitchenItem
    let model: KitchenModel

    var body: some View {
        let expiry = item.expiry()
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(item.name).font(.body)
                HStack(spacing: 6) {
                    Text(quantityText)
                        .foregroundStyle(item.isLow ? Color.orange : Color.secondary)
                    if !item.expires.isEmpty {
                        Text(expiryText(expiry))
                            .foregroundStyle(expiry == .expired ? Color.red : expiry.isAttention ? Color.orange : Color.secondary)
                    }
                }
                .font(.caption)
                if !item.notes.isEmpty {
                    Text(item.notes).font(.caption2).foregroundStyle(.secondary)
                }
            }
            Spacer()
            Button { Task { await model.adjust(item, by: -1) } } label: { Image(systemName: "minus.circle") }
                .accessibilityLabel("Use one \(item.name)")
                .disabled(item.quantity <= 0)
            Button { Task { await model.adjust(item, by: 1) } } label: { Image(systemName: "plus.circle") }
                .accessibilityLabel("Add one \(item.name)")
        }
        .buttonStyle(.borderless)
        .font(.title3)
    }

    private func expiryText(_ expiry: Expiry) -> String {
        guard let label = expiry.label else { return "· \(item.expires)" }
        return "· \(item.expires) (\(label))"
    }

    private var quantityText: String {
        var text = amountText(item.quantity, item.unit)
        if let left = item.remaining.value { text += " · \(formatAmount(left))% left" }
        if let keep = item.keepAtLeast.value { text += " (keep \(formatAmount(keep)))" }
        return text
    }
}

struct ItemEditor: View {
    let item: KitchenItem?
    let onSave: (ItemDraft) -> Void
    @Environment(\.dismiss) private var dismiss

    @State private var name = ""
    @State private var quantity = "1"
    @State private var unit = ""
    @State private var location = "pantry"
    @State private var hasExpiry = false
    @State private var expires = Date()
    @State private var keepAtLeast = ""
    @State private var remaining = ""
    @State private var notes = ""

    var body: some View {
        NavigationStack {
            Form {
                TextField("Name", text: $name)
                HStack {
                    TextField("Quantity", text: $quantity).keyboardType(.decimalPad)
                    TextField("Unit", text: $unit)
                }
                Picker("Location", selection: $location) {
                    ForEach(Locations.all, id: \.self) { Text($0.capitalized).tag($0) }
                }
                Toggle("Expires", isOn: $hasExpiry)
                if hasExpiry {
                    DatePicker("Expiry date", selection: $expires, displayedComponents: .date)
                }
                TextField("% left in the open one (optional)", text: $remaining).keyboardType(.decimalPad)
                TextField("Keep at least (optional)", text: $keepAtLeast).keyboardType(.decimalPad)
                TextField("Notes", text: $notes, axis: .vertical)
            }
            .navigationTitle(item == nil ? "Add an item" : "Edit \(item!.name)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        onSave(draft)
                        dismiss()
                    }
                    .disabled(name.trimmingCharacters(in: .whitespaces).isEmpty || number(quantity) == nil
                        || !(number(remaining).map { (0...100).contains($0) } ?? true))
                }
            }
            .onAppear(perform: fill)
        }
    }

    private func number(_ text: String) -> Double? {
        let t = text.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: ",", with: ".")
        return t.isEmpty ? nil : Double(t)
    }

    private var draft: ItemDraft {
        ItemDraft(name: name.trimmingCharacters(in: .whitespaces), quantity: number(quantity) ?? 1,
                  unit: unit.trimmingCharacters(in: .whitespaces), location: location,
                  expires: hasExpiry ? Self.day.string(from: expires) : "",
                  notes: notes, keepAtLeast: number(keepAtLeast), remaining: number(remaining))
    }

    private func fill() {
        guard let item else { return }
        name = item.name
        quantity = formatAmount(item.quantity)
        unit = item.unit
        location = Locations.all.contains(item.location) ? item.location : "other"
        if let date = Self.day.date(from: item.expires) {
            hasExpiry = true
            expires = date
        }
        keepAtLeast = item.keepAtLeast.value.map(formatAmount) ?? ""
        remaining = item.remaining.value.map(formatAmount) ?? ""
        notes = item.notes
    }

    static let day: DateFormatter = {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        return f
    }()
}
