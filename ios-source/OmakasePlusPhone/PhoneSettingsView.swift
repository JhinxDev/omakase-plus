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
                            Text("Browsing sample Creative Commons Open Movies by the Blender Foundation (CC BY). Connect your own self-hosted Omakase Plus server to stream your personal library.")
                                .font(.footnote)
                                .foregroundStyle(Color.appMuted)
                        }
                        .padding(.vertical, 6)
                        .alignmentGuide(.listRowSeparatorLeading) { _ in 0 }

                        Button("Connect Your Server") {
                            Task { await store.exitDemoMode(toOnboarding: true) }
                        }
                        .foregroundStyle(Color.appAccent)
                        .fontWeight(.semibold)
                        .accessibilityIdentifier("phone.settings.connectServer")
                    } header: {
                        PhoneListHeading("Demo session")
                    }
                    .listRowBackground(Color.clear)
                    .listRowSeparatorTint(Color.appKeyline)
                .listSectionSeparator(.hidden)
                } else if let profile = store.activeProfile {
                    Section {
                        LabeledContent("Profile", value: profile.profile.name)
                        LabeledContent("Server", value: profile.serverAddress)
                    } header: {
                        PhoneListHeading("Connected server")
                    }
                    .listRowBackground(Color.clear)
                    .listRowSeparatorTint(Color.appKeyline)
                .listSectionSeparator(.hidden)
                }

                if !store.isDemoMode && store.libraries.count > 1 {
                    Section {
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
                            .contentShape(Rectangle())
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
                                .contentShape(Rectangle())
                            }
                        }
                    } header: {
                        PhoneListHeading("Active library")
                    }
                    .listRowBackground(Color.clear)
                    .listRowSeparatorTint(Color.appKeyline)
                .listSectionSeparator(.hidden)
                }

                if !store.isDemoMode && store.roster.entries.count > 1 {
                    Section {
                        ForEach(store.roster.entries) { saved in
                            Button {
                                store.switchProfile(saved)
                            } label: {
                                HStack {
                                    VStack(alignment: .leading) {
                                        Text(saved.profile.name)
                                        Text(saved.serverAddress)
                                            .font(.footnote)
                                            .foregroundStyle(Color.appDim)
                                    }
                                    Spacer()
                                    if saved.id == store.activeProfile?.id {
                                        Image(systemName: "checkmark").foregroundStyle(Color.appAccent)
                                    }
                                }
                                .contentShape(Rectangle())
                            }
                        }
                    } header: {
                        PhoneListHeading("Switch profile")
                    }
                    .listRowBackground(Color.clear)
                    .listRowSeparatorTint(Color.appKeyline)
                .listSectionSeparator(.hidden)
                }

                Section {
                    Picker("Audio language", selection: $store.audioLanguage) {
                        ForEach(languages, id: \.code) { item in
                            Text(item.label).tag(item.code)
                        }
                    }
                    Toggle("Subtitles always on", isOn: $store.subtitlesAlways)
                        .tint(Color.appViolet)
                    Picker("Subtitle language", selection: $store.subtitleLanguage) {
                        ForEach(languages, id: \.code) { item in
                            Text(item.label).tag(item.code)
                        }
                    }
                } header: {
                    PhoneListHeading("Playback defaults")
                }
                .listRowBackground(Color.clear)
                .listRowSeparatorTint(Color.appKeyline)
                .listSectionSeparator(.hidden)

                Section {
                    Button(cacheClearedNotice ? "Artwork cache cleared" : "Clear artwork cache") {
                        PhoneArtworkCache.shared.clear()
                        cacheClearedNotice = true
                    }
                    .foregroundStyle(Color.appAccent)
                } header: {
                    PhoneListHeading("Storage")
                }
                .listRowBackground(Color.clear)
                .listRowSeparatorTint(Color.appKeyline)
                .listSectionSeparator(.hidden)

                if !store.isDemoMode {
                    Section {
                        Button("Add another server or profile") {
                            showAddProfile = true
                        }
                        .foregroundStyle(Color.appAccent)

                        Button(role: .destructive) {
                            confirmDisconnect = true
                        } label: {
                            Text("Disconnect this profile")
                                .foregroundStyle(Color.appBad)
                        }
                    } header: {
                        PhoneListHeading("Account")
                    }
                    .listRowBackground(Color.clear)
                    .listRowSeparatorTint(Color.appKeyline)
                .listSectionSeparator(.hidden)
                }

                Section {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Early Public Release · Solo-Developed")
                            .font(.subheadline.weight(.semibold))
                        Text("v1.0.0 is an early public release, built and tested by a solo developer. Community bug reports and feedback directly shape fast updates.")
                            .font(.footnote)
                            .foregroundStyle(Color.appMuted)
                    }
                    .padding(.vertical, 6)

                    Link(destination: Self.issuesURL) {
                        Label("Report a Bug / Feedback", systemImage: "ladybug")
                    }
                    .foregroundStyle(Color.appAccent)
                    .alignmentGuide(.listRowSeparatorLeading) { _ in 0 }

                    Link(destination: Self.supportURL) {
                        Label("Support & Documentation", systemImage: "questionmark.circle")
                    }
                    .foregroundStyle(Color.appAccent)
                    .alignmentGuide(.listRowSeparatorLeading) { _ in 0 }

                    Link(destination: Self.privacyURL) {
                        Label("Privacy Policy", systemImage: "hand.raised")
                    }
                    .foregroundStyle(Color.appAccent)
                    .alignmentGuide(.listRowSeparatorLeading) { _ in 0 }

                    LabeledContent("Version", value: appVersionLabel)
                } header: {
                    PhoneListHeading("About")
                }
                .listRowBackground(Color.clear)
                .listRowSeparatorTint(Color.appKeyline)
                .listSectionSeparator(.hidden)
            }
            .listStyle(.grouped)
            .scrollContentBackground(.hidden)
            .phoneListBar()
            .background(Color.appBackground.ignoresSafeArea())
            .foregroundStyle(Color.appText)
            .navigationTitle("Settings")
            .toolbarTitleDisplayMode(.large)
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
