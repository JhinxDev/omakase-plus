import QualificationCore
import SwiftUI

struct PhoneOnboardingView: View {
    @Bindable var store: PhoneSessionStore

    @State private var serverURL = ""
    @State private var inviteLink = ""
    @State private var useInvite = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    headerCard
                    if let error = store.errorMessage {
                        Label(error, systemImage: "exclamationmark.triangle.fill")
                            .font(.subheadline)
                            .foregroundStyle(Color.appWarning)
                            .padding(14)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(Color.appSurface, in: RoundedRectangle(cornerRadius: 12))
                            .overlay(
                                RoundedRectangle(cornerRadius: 12)
                                    .strokeBorder(Color.appWarning.opacity(0.4), lineWidth: 1)
                            )
                    }
                    if let challenge = store.pairingChallenge {
                        pairingCodeCard(challenge)
                    } else if useInvite {
                        inviteCard
                    } else {
                        serverCard
                    }
                    if store.pairingChallenge == nil && store.client == nil {
                        demoCard
                    }
                    earlyReleaseFooter
                }
                .padding(20)
            }
            .background(
                ZStack(alignment: .top) {
                    Color.appBackground.ignoresSafeArea()
                    RadialGradient(
                        colors: [Color.appAccent.opacity(0.14), Color.clear],
                        center: .top,
                        startRadius: 20,
                        endRadius: 340
                    )
                    .ignoresSafeArea()
                }
            )
            .foregroundStyle(Color.appText)
            .navigationTitle("Omakase Plus")
            .toolbarTitleDisplayMode(.inline)
            .onAppear {
                if serverURL.isEmpty {
                    serverURL = store.defaultServerOrigin
                }
            }
        }
    }

    private var headerCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Image(systemName: "play.rectangle.on.rectangle.fill")
                    .font(.title2)
                    .foregroundStyle(Color.appAccent)
                Text("Personal Media Companion")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(Color.appAccent)
                    .textCase(.uppercase)
            }
            Text("Connect to your server")
                .font(.title.bold())
            Text("Sign in with a one-time pairing code from your self-hosted Omakase Plus server, paste an invitation link, or explore the built-in demo library.")
                .font(.subheadline)
                .foregroundStyle(Color.appMuted)
        }
    }

    private var serverCard: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Server URL")
                .font(.footnote.weight(.semibold))
                .foregroundStyle(Color.appMuted)
            TextField("https://your-server.example", text: $serverURL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .keyboardType(.URL)
                .submitLabel(.go)
                .onSubmit {
                    guard !store.connecting,
                          serverURL.trimmingCharacters(in: .whitespacesAndNewlines).count >= 8 else { return }
                    let target = serverURL
                    Task { await store.startPairing(server: target) }
                }
                .padding(14)
                .background(Color.appRaised, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.appKeyline, lineWidth: 1))
                .accessibilityIdentifier("phone.onboarding.server")

            Button {
                let target = serverURL
                Task { await store.startPairing(server: target) }
            } label: {
                HStack {
                    if store.connecting {
                        ProgressView().tint(.black)
                    }
                    Text(store.connecting ? "Starting pairing…" : "Connect with pairing code")
                        .font(.headline)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 14)
            }
            .buttonStyle(.borderedProminent)
            .tint(Color.appAccent)
            .foregroundStyle(Color.appBackground)
            .disabled(store.connecting || serverURL.trimmingCharacters(in: .whitespacesAndNewlines).count < 8)
            .accessibilityIdentifier("phone.onboarding.pair")

            Button("Paste an invite link instead") {
                store.errorMessage = nil
                useInvite = true
            }
            .font(.subheadline.weight(.medium))
            .foregroundStyle(Color.appAccent)
            .accessibilityIdentifier("phone.onboarding.invite")
        }
        .padding(18)
        .background(Color.appSurface, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Color.appKeyline, lineWidth: 1))
    }

    private func pairingCodeCard(_ challenge: LiveLibraryClient.DeviceChallenge) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Approve this iPhone")
                .font(.headline)
            Text("Open the approval page on your Omakase Plus server and confirm this code:")
                .font(.subheadline)
                .foregroundStyle(Color.appMuted)
            Text(challenge.code)
                .font(.largeTitle.weight(.bold).monospaced())
                .minimumScaleFactor(0.7)
                .lineLimit(1)
                .foregroundStyle(Color.appAccent)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 14)
                .background(Color.appRaised, in: RoundedRectangle(cornerRadius: 12))
                .textSelection(.enabled)

            Link(destination: challenge.verificationURL) {
                Label("Open approval page in Safari", systemImage: "safari")
                    .font(.headline)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 12)
            }
            .buttonStyle(.borderedProminent)
            .tint(Color.appAccent)
            .foregroundStyle(Color.appBackground)

            HStack(spacing: 12) {
                ProgressView()
                    .tint(Color.appAccent)
                Text("Waiting for approval…")
                    .font(.footnote)
                    .foregroundStyle(Color.appMuted)
                Spacer()
                Button("Cancel", role: .cancel) {
                    store.cancelPairing()
                }
                .font(.footnote.weight(.semibold))
            }
        }
        .padding(18)
        .background(Color.appSurface, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Color.appKeyline, lineWidth: 1))
    }

    private var inviteCard: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Invitation link")
                .font(.footnote.weight(.semibold))
                .foregroundStyle(Color.appMuted)
            TextField("https://your-server#library-...", text: $inviteLink)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .keyboardType(.URL)
                .submitLabel(.go)
                .onSubmit {
                    let trimmed = inviteLink.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !store.connecting, !trimmed.isEmpty else { return }
                    Task { await store.linkInvite(trimmed) }
                }
                .padding(14)
                .background(Color.appRaised, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.appKeyline, lineWidth: 1))
                .accessibilityIdentifier("phone.onboarding.inviteField")

            Button {
                let trimmed = inviteLink
                Task { await store.linkInvite(trimmed) }
            } label: {
                Text(store.connecting ? "Connecting…" : "Link invite")
                    .font(.headline)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 14)
            }
            .buttonStyle(.borderedProminent)
            .tint(Color.appAccent)
            .foregroundStyle(Color.appBackground)
            .disabled(store.connecting || inviteLink.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

            Button("Use server URL and pairing code instead") {
                store.errorMessage = nil
                useInvite = false
            }
            .font(.subheadline.weight(.medium))
            .foregroundStyle(Color.appAccent)
        }
        .padding(18)
        .background(Color.appSurface, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Color.appKeyline, lineWidth: 1))
    }

    private var demoCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                Image(systemName: "sparkles.tv")
                    .foregroundStyle(Color.appAccent)
                Text("Explore without a server")
                    .font(.headline)
            }
            Text("Preview Home, Library, Watchlist, and native playback right away using sample Creative Commons Open Movies.")
                .font(.subheadline)
                .foregroundStyle(Color.appMuted)
            Button {
                store.enterDemoMode()
            } label: {
                Label("Try Demo", systemImage: "play.fill")
                    .font(.headline)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 12)
            }
            .buttonStyle(.bordered)
            .tint(Color.appAccent)
            .disabled(store.connecting)
            .accessibilityIdentifier("phone.onboarding.demo")
        }
        .padding(18)
        .background(Color.appSurface, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Color.appKeyline, lineWidth: 1))
    }

    private var earlyReleaseFooter: some View {
        Text("Early Public Release · Solo-Developed. Built and tested independently; bug reports and feedback are welcome in Settings.")
            .font(.caption)
            .foregroundStyle(Color.appMuted)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 4)
    }
}
