import QualificationCore
import SwiftUI

struct PhoneRootView: View {
    @State private var store = PhoneSessionStore()
    @State private var selectedTab = 0
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        Group {
            if let client = store.client {
                mainTabs(client: client)
                    .id(store.isDemoMode ? "demo" : "\(store.activeProfile?.serverAddress ?? ""):\(store.activeProfile?.profile.accountID ?? "live")")
                    .sensoryFeedback(.selection, trigger: selectedTab)
                    .safeAreaInset(edge: .top, spacing: 0) {
                        if store.isDemoMode {
                            demoModeBanner
                        }
                    }
                    .fullScreenCover(
                        item: $store.activePass,
                        onDismiss: {
                            Task { await store.closePlayer() }
                        }
                    ) { pass in
                        PhonePlayerView(store: store, pass: pass)
                    }
            } else if store.restoreState == .needsRetry {
                reconnecting
            } else {
                PhoneOnboardingView(store: store)
            }
        }
        // Retry a locked-phone restore and refresh the device link each time the app
        // becomes active, including the first launch.
        .task(id: scenePhase) {
            guard scenePhase == .active else { return }
            store.resumeIfNeeded()
            await store.renewIfNeeded()
        }
        .alert("Omakase Plus", isPresented: $store.isShowingError) {
            Button("OK", role: .cancel) { store.errorMessage = nil }
        } message: {
            Text(store.errorMessage ?? "")
        }
    }

    @ViewBuilder
    private func mainTabs(client: LiveLibraryClient) -> some View {
        if #available(iOS 26, *) {
            modernTabView(client: client)
                .tabBarMinimizeBehavior(.onScrollDown)
        } else if #available(iOS 18, *) {
            modernTabView(client: client)
        } else {
            TabView(selection: $selectedTab) {
                PhoneHomeView(store: store, client: client) {
                    selectedTab = 2
                }
                .tabItem { Label("Home", systemImage: "house.fill") }
                .tag(0)

                PhoneLibraryView(store: store, client: client)
                    .tabItem { Label("Library", systemImage: "square.grid.2x2.fill") }
                    .tag(1)

                PhoneDiscoverView(store: store, client: client)
                    .tabItem { Label("Discover", systemImage: "magnifyingglass") }
                    .tag(2)

                PhoneSettingsView(store: store)
                    .tabItem { Label("Settings", systemImage: "gearshape.fill") }
                    .tag(3)
            }
        }
    }

    @available(iOS 18, *)
    private func modernTabView(client: LiveLibraryClient) -> some View {
        TabView(selection: $selectedTab) {
            Tab("Home", systemImage: "house.fill", value: 0) {
                PhoneHomeView(store: store, client: client) {
                    selectedTab = 2
                }
            }
            Tab("Library", systemImage: "square.grid.2x2.fill", value: 1) {
                PhoneLibraryView(store: store, client: client)
            }
            Tab("Discover", systemImage: "magnifyingglass", value: 2) {
                PhoneDiscoverView(store: store, client: client)
            }
            Tab("Settings", systemImage: "gearshape.fill", value: 3) {
                PhoneSettingsView(store: store)
            }
        }
    }

    private var demoModeBanner: some View {
        HStack(spacing: 10) {
            Label("Demo Mode", systemImage: "play.tv")
                .font(.caption.weight(.semibold))
                .foregroundStyle(Color.appAccent)
            Text("Sample Open Movies")
                .font(.caption)
                .foregroundStyle(Color.appMuted)
                .lineLimit(1)
            Spacer(minLength: 8)
            Button("Connect Server") {
                Task { await store.exitDemoMode(toOnboarding: true) }
            }
            .font(.caption.weight(.semibold))
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
            .background(Color.appAccent, in: Capsule())
            .foregroundStyle(Color.appBackground)
            .accessibilityIdentifier("phone.demo.connectServer")
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
        .background(Color.appSurface.opacity(0.95))
        .overlay(alignment: .bottom) {
            Divider().overlay(Color.appKeyline)
        }
        .accessibilityIdentifier("phone.demo.banner")
    }

    private var reconnecting: some View {
        VStack(spacing: 18) {
            ProgressView()
                .tint(Color.appAccent)
            Text("Reconnecting…")
                .font(.headline)
            Text("Unlock your iPhone to open your saved connection.")
                .font(.subheadline)
                .foregroundStyle(Color.appMuted)
                .multilineTextAlignment(.center)
            Button("Try again") { store.resumeIfNeeded() }
                .buttonStyle(.borderedProminent)
                .tint(Color.appAccent)
                .foregroundStyle(Color.appBackground)
            Button("Connect a different server") { store.abandonRestore() }
                .font(.subheadline)
                .foregroundStyle(Color.appAccent)
        }
        .padding(32)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.appBackground.ignoresSafeArea())
        .foregroundStyle(Color.appText)
    }
}

extension LiveTestPass: @retroactive Identifiable {
    public var id: String { mediaID }
}
