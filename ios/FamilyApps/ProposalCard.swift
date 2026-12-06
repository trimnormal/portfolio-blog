import FamilyKit
import SwiftUI

/// For photos, the assistant proposes changes instead of making them. Untick anything wrong, fix
/// amounts, then apply; each proposal applies once.
struct ProposalCard: View {
    @Bindable var draft: ProposalDraft
    let submit: (_ dismiss: Bool) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Proposed changes. Untick anything wrong and fix the amounts, then apply.")
                .font(.subheadline)
            ForEach($draft.rows) { $row in
                ProposalRowView(row: $row, enabled: draft.state == .editing)
                Divider()
            }
            switch draft.state {
            case let .done(text):
                Label(text, systemImage: "checkmark.circle").font(.callout)
            case .editing, .saving:
                HStack {
                    let n = draft.pickedCount
                    Button("Apply \(n) change\(n == 1 ? "" : "s")") { submit(false) }
                        .buttonStyle(.borderedProminent)
                        .disabled(n == 0 || draft.state == .saving)
                    Button("Dismiss") { submit(true) }
                        .buttonStyle(.bordered)
                        .disabled(draft.state == .saving)
                }
            }
            if !draft.message.isEmpty {
                Text(draft.message).font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding()
        .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 14))
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Proposed inventory changes")
    }
}

struct ProposalRowView: View {
    @Binding var row: ProposalDraft.Row
    let enabled: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Toggle(isOn: $row.picked) {
                HStack {
                    Text(row.row.actionLabel).bold()
                    if !row.isNew { Text(row.row.name) }
                }
            }
            .toggleStyle(CheckboxStyle())
            .disabled(!enabled)

            if row.picked {
                if row.isNew {
                    TextField("Item name", text: $row.name).textFieldStyle(.roundedBorder)
                    HStack {
                        TextField("Amount", text: $row.quantity).keyboardType(.decimalPad).frame(width: 80)
                        TextField("unit", text: $row.unit)
                        Picker("Location", selection: $row.location) {
                            ForEach(Locations.all, id: \.self) { Text($0).tag($0) }
                        }
                        .labelsHidden()
                    }
                    .textFieldStyle(.roundedBorder)
                } else if row.editable {
                    HStack {
                        TextField("Amount", text: $row.quantity).keyboardType(.decimalPad).frame(width: 80)
                            .textFieldStyle(.roundedBorder)
                        Text(row.row.unit ?? "")
                    }
                }
            }
            if !row.isNew {
                Text("\(row.row.location), have \(amountText(row.row.current ?? 0, row.row.unit ?? ""))")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if let note = row.row.note, !note.isEmpty {
                Text(note).font(.caption).foregroundStyle(.secondary)
            }
        }
        .disabled(!enabled)
        .opacity(row.picked ? 1 : 0.5)
    }
}

struct CheckboxStyle: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button { configuration.isOn.toggle() } label: {
            HStack {
                Image(systemName: configuration.isOn ? "checkmark.square.fill" : "square")
                configuration.label
            }
        }
        .buttonStyle(.plain)
    }
}
