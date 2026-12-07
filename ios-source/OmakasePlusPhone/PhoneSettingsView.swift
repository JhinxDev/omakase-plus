import QualificationCore
import SwiftUI

struct PhoneSettingsView: View {
    @Bindable var store: PhoneSessionStore

    @State private var confirmDisconnect = false
    @State private var showAddProfile = false
    @State private var cacheClearedNotice = false

    private let languages: [(code: String, label: String)] = [
        ("auto", "Automatic"),
        ("en", "English"),
        ("ja", "Japanese"),
        ("fr", "French"),
        ("es", "Spanish"),
    ]

    private static let issuesURL = URL(string: "https://github.com/JhinxDev/omakase-plus/issues")!
    private static let supportURL = URL(string: "https://omakase-plus.jhinx.dev/support")!
    private static let privacyURL = URL(string: "https://omakase-plus.jhinx.dev/privacy")!

    var body: some View {
        NavigationStack {
            List {
                if store.isDemoMode {
                    Section {
                        VStack(alignment: .leading, spacing: 6) {
                            Label("Demo Mode Active", systemImage: "play.tv")
                                .font(.headline)
                                .foregroundStyle(Color.appAccent)
                            Text("Browsing sample Creative Commons Open Movies. Connect your own self-hosted Omakase Plus server to stream your personal library.")
                                .font(.caption)
                                .foregroundStyle(Color.appMuted)
                        }
                        .padding(.vertical, 4)

                        Button("Connect Your Server") {
                            Task { await store.exitDemoMode(toOnboarding: true) }
                        }
                        .foregroundStyle(Color.appAccent)
                        .fontWeight(.semibold)
                        .accessibilityIdentifier("phone.settings.connectServer")
                    } header: {
                        Text("Demo Session")
                    }
                    .listRowBackground(Color.appSurface)
                } else if let profile = store.activeProfile {
                    Section("Connected Server") {
                        LabeledContent("Profile", value: profile.profile.name)
                        LabeledContent("Server", value: profile.serverAddress)
                    }
                    .listRowBackground(Color.appSurface)
                }

                if !store.isDemoMode && store.libraries.count > 1 {
                    Section("Active Library") {
                        Button {
                            store.selectLibrary(nil)
                        } label: {
                            HStack {
                                Text("Personal Library")
                                Spacer()
                                if store.selectedLibrary == nil {
                                    Image(systemName: "checkmark").foregroundStyle(Color.appAccent)
                                }
                            }
                        }
                        ForEach(store.libraries.filter { $0.kind == .household }) { option in
                            Button {
                                store.selectLibrary(option)
                            } label: {
                                HStack {
                                    Text(option.name)
                                    Spacer()
                                    if store.selectedLibrary?.id == option.id {
                                        Image(systemName: "checkmark").foregroundStyle(Color.appAccent)
                                    }
                                }
                            }
                        }
                    }
                    .listRowBackground(Color.appSurface)
                }

                if !store.isDemoMode && store.roster.entries.count > 1 {
                    Section("Switch Profile") {
                        ForEach(store.roster.entries) { saved in
                            Button {
                                store.switchProfile(saved)
                            } label: {
                                HStack {
                                    VStack(alignment: .leading) {
                                        Text(saved.profile.name)
                                        Text(saved.serverAddress)
                                            .font(.caption)
                                            .foregroundStyle(Color.appMuted)
                                    }
                                    Spacer()
                                    if saved.id == store.activeProfile?.id {
                                        Image(systemName: "checkmark").foregroundStyle(Color.appAccent)
                                    }
                                }
                            }
                        }
                    }
                    .listRowBackground(Color.appSurface)
                }

                Section("Playback Defaults") {
                    Picker("Audio language", selection: $store.audioLanguage) {
                        ForEach(languages, id: \.code) { item in
                            Text(item.label).tag(item.code)
                        }
                    }
                    Toggle("Subtitles always on", isOn: $store.subtitlesAlways)
                    Picker("Subtitle language", selection: $store.subtitleLanguage) {
                        ForEach(languages, id: \.code) { item in
                            Text(item.label).tag(item.code)
                        }
                    }
                }
                .listRowBackground(Color.appSurface)

                Section("Storage") {
                    Button(cacheClearedNotice ? "Artwork cache cleared" : "Clear artwork cache") {
                        PhoneArtworkCache.shared.clear()
                        cacheClearedNotice = true
                    }
                    .foregroundStyle(Color.appAccent)
                }
                .listRowBackground(Color.appSurface)

                if !store.isDemoMode {
                    Section("Account") {
                        Button("Add another server or profile") {
                            showAddProfile = true
                        }
                        .foregroundStyle(Color.appAccent)

                        Button("Disconnect this profile", role: .destructive) {
                            confirmDisconnect = true
                        }
                    }
                    .listRowBackground(Color.appSurface)
                }

                Section {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Early Public Release · Solo-Developed")
                            .font(.subheadline.weight(.semibold))
                        Text("v1.0.0 is an early public release, built and tested by a solo developer. Community bug reports and feedback directly shape fast updates.")
                            .font(.caption)
                            .foregroundStyle(Color.appMuted)
                    }
                    .padding(.vertical, 4)

                    Link(destination: Self.issuesURL) {
                        Label("Report a Bug / Feedback", systemImage: "ladybug")
                    }
                    .foregroundStyle(Color.appAccent)

                    Link(destination: Self.supportURL) {
                        Label("Support & Documentation", systemImage: "questionmark.circle")
                    }
                    .foregroundStyle(Color.appAccent)

                    Link(destination: Self.privacyURL) {
                        Label("Privacy Policy", systemImage: "hand.raised")
                    }
                    .foregroundStyle(Color.appAccent)

                    LabeledContent("Version", value: appVersionLabel)
                } header: {
                    Text("About")
                }
                .listRowBackground(Color.appSurface)
            }
            .listStyle(.insetGrouped)
            .scrollContentBackground(.hidden)
            .background(Color.appBackground.ignoresSafeArea())
            .foregroundStyle(Color.appText)
            .navigationTitle("Settings")
            .toolbarTitleDisplayMode(.inline)
            .phoneDemoToolbar(store: store)
            .confirmationDialog(
                "Disconnect this profile from this iPhone?",
                isPresented: $confirmDisconnect,
                titleVisibility: .visible
            ) {
                Button("Disconnect", role: .destructive) {
                    Task { await store.disconnectCurrent() }
                }
                Button("Cancel", role: .cancel) {}
            }
            .sheet(isPresented: $showAddProfile) {
                PhoneOnboardingView(store: store)
                    .onChange(of: store.activeProfile?.credential) { _, _ in
                        showAddProfile = false
                    }
                    .onChange(of: store.isDemoMode) { _, isDemo in
                        if isDemo { showAddProfile = false }
                    }
                    .onDisappear {
                        store.cancelPairing()
                    }
            }
        }
    }

    private var appVersionLabel: String {
        let info = Bundle.main.infoDictionary
        let short = info?["CFBundleShortVersionString"] as? String ?? "1.0.0"
        let build = info?["CFBundleVersion"] as? String ?? "1"
        return "\(short) (\(build))"
    }
}
