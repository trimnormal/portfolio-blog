import AuthenticationServices
import FamilyKit
import SwiftUI

/// Sign-in runs in a Safari sheet on auth.<domain> (passkey or email code), then the BFF hands
/// the session back through familyapps:// (docs/adr/0016).
struct SignInView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.webAuthenticationSession) private var webAuth
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        VStack(spacing: 24) {
            Spacer()
            Image(systemName: "house.fill")
                .font(.system(size: 64))
                .foregroundStyle(.tint)
            Text("Family")
                .font(.largeTitle.bold())
            Text("Kitchen, shopping list and the household assistant.")
                .multilineTextAlignment(.center)
                .foregroundStyle(.secondary)
            Spacer()
            if let error {
                Text(error).foregroundStyle(.red).multilineTextAlignment(.center)
            }
            Button {
                Task { await signIn() }
            } label: {
                Text(busy ? "Signing in…" : "Sign in")
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .disabled(busy)
            Text("Use your passkey or an email code. Family members only.")
                .font(.footnote)
                .multilineTextAlignment(.center)
                .foregroundStyle(.secondary)
        }
        .padding(32)
    }

    private func signIn() async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            try await app.signIn { url, scheme in
                try await webAuth.authenticate(using: url, callbackURLScheme: scheme, preferredBrowserSession: .ephemeral)
            }
        } catch let err as ASWebAuthenticationSessionError where err.code == .canceledLogin {
            // Closed the sheet.
        } catch {
            self.error = error.localizedDescription
        }
    }
}
