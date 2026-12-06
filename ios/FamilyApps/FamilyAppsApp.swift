import FamilyKit
import SwiftUI

@main
struct FamilyAppsApp: App {
    @State private var app = AppModel()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(app)
        }
    }
}

struct RootView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        Group {
            if app.isSignedIn {
                SignedInView(api: app.api)
            } else {
                SignInView()
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { app.checkExpiry() }
        }
    }
}

struct SignedInView: View {
    @Environment(AppModel.self) private var app
    @State private var kitchen: KitchenModel
    @State private var shopping: ShoppingModel
    @State private var chat: ChatModel

    init(api: APIClient) {
        _kitchen = State(initialValue: KitchenModel(api: api))
        _shopping = State(initialValue: ShoppingModel(api: api))
        _chat = State(initialValue: ChatModel(api: api))
    }

    var body: some View {
        TabView {
            KitchenView(model: kitchen)
                .tabItem { Label("Kitchen", systemImage: "refrigerator") }
            ShoppingView(model: shopping)
                .tabItem { Label("Shopping", systemImage: "cart") }
            AssistantView(chat: chat)
                .tabItem { Label("Assistant", systemImage: "bubble.left.and.bubble.right") }
            AccountView()
                .tabItem { Label("Account", systemImage: "person.crop.circle") }
        }
        .task { await app.refreshMe() }
    }
}
