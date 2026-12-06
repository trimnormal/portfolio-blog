import FamilyKit
import SwiftUI

/// Built for a phone in the store: tap an entry to check it off.
struct ShoppingView: View {
    @Bindable var model: ShoppingModel
    @AppStorage("shopping.restock") private var restock = true
    @Environment(\.scenePhase) private var scenePhase
    @State private var name = ""
    @State private var quantity = ""
    @State private var unit = ""
    @FocusState private var nameFocused: Bool

    var body: some View {
        NavigationStack {
            List {
                Section {
                    HStack {
                        TextField("Add to the list", text: $name)
                            .focused($nameFocused)
                            .submitLabel(.done)
                            .onSubmit(add)
                        TextField("Qty", text: $quantity)
                            .keyboardType(.decimalPad)
                            .frame(width: 50)
                        TextField("Unit", text: $unit)
                            .frame(width: 60)
                        Button(action: add) { Image(systemName: "plus.circle.fill") }
                            .disabled(name.trimmingCharacters(in: .whitespaces).isEmpty)
                            .accessibilityLabel("Add")
                    }
                    if !model.status.isEmpty {
                        Text(model.status).font(.footnote).foregroundStyle(.secondary)
                    }
                }

                Section("To buy") {
                    if model.open.isEmpty {
                        Text(model.done.isEmpty ? "The list is empty." : "All done.").foregroundStyle(.secondary)
                    }
                    ForEach(model.open) { entry in row(entry) }
                }

                if !model.needs.suggestions.isEmpty {
                    Section("Might need") {
                        ForEach(model.needs.suggestions) { s in
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(s.item.name)
                                    Text(s.detail).font(.caption).foregroundStyle(.secondary)
                                }
                                Spacer()
                                Button { Task { await model.add(suggestion: s) } } label: {
                                    Label("Add", systemImage: "plus")
                                }
                                .buttonStyle(.bordered)
                            }
                        }
                    }
                }

                if !model.done.isEmpty {
                    Section {
                        ForEach(model.done) { entry in row(entry) }
                    } header: {
                        HStack {
                            Text("Checked off (\(model.done.count))")
                            Spacer()
                            Button("Clear checked") { Task { await model.clearChecked() } }
                                .font(.caption)
                        }
                    }
                }

                Section {
                    Toggle("Restock the kitchen when I check things off", isOn: $restock)
                        .font(.footnote)
                }
            }
            .navigationTitle("Shopping")
            .refreshable { await model.load() }
            // Someone else may be shopping or adding at the same time.
            .task {
                while !Task.isCancelled {
                    await model.load()
                    try? await Task.sleep(for: .seconds(30))
                }
            }
            .onChange(of: scenePhase) { _, phase in
                if phase == .active { Task { await model.load() } }
            }
        }
    }

    private func row(_ entry: ShoppingEntry) -> some View {
        Button {
            Task { await model.toggle(entry, restock: restock) }
        } label: {
            HStack {
                Image(systemName: entry.checked ? "checkmark.circle.fill" : "circle")
                    .foregroundStyle(entry.checked ? Color.green : Color.secondary)
                    .font(.title3)
                VStack(alignment: .leading) {
                    Text(entry.name).strikethrough(entry.checked)
                    if !entry.notes.isEmpty {
                        Text(entry.notes).font(.caption).foregroundStyle(.secondary)
                    }
                }
                Spacer()
                let qty = amountText(entry.quantity.value, entry.unit)
                if !qty.isEmpty { Text(qty).foregroundStyle(.secondary) }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(entry.checked ? "Uncheck \(entry.name)" : "Check off \(entry.name)")
        .swipeActions {
            Button("Remove", role: .destructive) { Task { await model.remove(entry) } }
        }
    }

    private func add() {
        let trimmed = name.trimmingCharacters(in: .whitespaces)
        guard !trimmed.isEmpty else { return }
        let qty = Double(quantity.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: ",", with: "."))
        let entry = NewEntry(name: trimmed, quantity: qty, unit: unit.trimmingCharacters(in: .whitespaces))
        name = ""; quantity = ""; unit = ""
        nameFocused = true
        Task { await model.add(entry) }
    }
}
