import FamilyKit
import SwiftUI

struct AccountView: View {
    @Environment(AppModel.self) private var app
    @State private var confirmSignOut = false

    var body: some View {
        NavigationStack {
            List {
                Section("Signed in as") {
                    if let me = app.me {
                        LabeledContent("Name", value: me.name.isEmpty ? "—" : me.name)
                        LabeledContent("Email", value: me.email)
                        LabeledContent("Passkey") {
                            switch me.passkey {
                            case true?: Label("Used", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
                            case false?: Label("Email code", systemImage: "envelope")
                            case nil: Text("Unknown")
                            }
                        }
                    } else {
                        ProgressView()
                    }
                    if let session = app.session {
                        LabeledContent("Session ends", value: session.expiresAt.formatted(date: .abbreviated, time: .shortened))
                    }
                }
                Section {
                    Text("Sign-in uses the passkey in your iCloud Keychain. To add one, sign in on the website in Safari on this phone and choose \"add a passkey\"; the app uses it from then on.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                Section {
                    Button("Sign out", role: .destructive) { confirmSignOut = true }
                }
            }
            .navigationTitle("Account")
            .refreshable { await app.refreshMe() }
            .confirmationDialog("Sign out of this phone?", isPresented: $confirmSignOut, titleVisibility: .visible) {
                Button("Sign out", role: .destructive) { app.signOut() }
            }
        }
    }
}
