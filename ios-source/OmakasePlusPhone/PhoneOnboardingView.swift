import QualificationCore
import SwiftUI

struct PhoneOnboardingView: View {
    @Bindable var store: PhoneSessionStore

    @State private var serverURL = ""
    @State private var inviteLink = ""
    @State private var useInvite = false

    var body: some View {
        NavigationStack {
            GeometryReader { screen in
                ScrollView {
                    VStack(alignment: .leading, spacing: 24) {
                        header
                        if let error = store.errorMessage {
                            PhoneNoteLine(text: error, kind: .warning)
                        }
                        if let challenge = store.pairingChallenge {
                            pairingCode(challenge)
                        } else if useInvite {
                            inviteForm
                        } else {
                            serverForm
                        }
                        Spacer(minLength: 16)
                        earlyReleaseFooter
                    }
                    .padding(.horizontal, 24)
                    .padding(.top, 40)
                    .padding(.bottom, 16)
                    .frame(maxWidth: .infinity, minHeight: screen.size.height, alignment: .topLeading)
                }
                .scrollDismissesKeyboard(.interactively)
            }
            .background(
                ZStack(alignment: .top) {
                    Color.appBackground
                    RadialGradient(
                        colors: [Color.appViolet.opacity(0.28), Color.clear],
                        center: .top,
                        startRadius: 10,
                        endRadius: 380
                    )
                }
                .ignoresSafeArea()
            )
            .foregroundStyle(Color.appText)
            .navigationTitle("Omakase Plus")
            .toolbar(.hidden, for: .navigationBar)
            .onAppear {
                if serverURL.isEmpty {
                    serverURL = store.defaultServerOrigin
                }
            }
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 14) {
            PhoneMark(size: 56)
                .padding(.bottom, 6)
            Text("Your library, on your iPhone")
                .font(.largeTitle.bold())
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            Text("Connect to your own Omakase Plus server, or try the demo with open films.")
                .font(.body)
                .foregroundStyle(Color.appMuted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var serverForm: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Server address")
                .font(.footnote)
                .foregroundStyle(Color.appDim)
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
                .modifier(PhoneFieldLook())
                .accessibilityLabel("Server URL")
                .accessibilityIdentifier("phone.onboarding.server")
                .padding(.bottom, 4)

            Button {
                let target = serverURL
                Task { await store.startPairing(server: target) }
            } label: {
                HStack(spacing: 8) {
                    if store.connecting {
                        ProgressView().tint(.white)
                    }
                    Text(store.connecting ? "Starting pairing…" : "Connect with pairing code")
                }
            }
            .buttonStyle(PhonePrimaryButtonStyle())
            .disabled(store.connecting || serverURL.trimmingCharacters(in: .whitespacesAndNewlines).count < 8)
            .accessibilityIdentifier("phone.onboarding.pair")

            demoButton

            Button("Paste an invite link instead") {
                store.errorMessage = nil
                useInvite = true
            }
            .buttonStyle(PhoneQuietButtonStyle())
            .frame(maxWidth: .infinity)
            .accessibilityIdentifier("phone.onboarding.invite")
        }
    }

    private func pairingCode(_ challenge: LiveLibraryClient.DeviceChallenge) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Approve this iPhone")
                .font(.title3.bold())
                .accessibilityAddTraits(.isHeader)
            Text("Open the approval page on your Omakase Plus server and confirm this code:")
                .font(.subheadline)
                .foregroundStyle(Color.appMuted)
                .fixedSize(horizontal: false, vertical: true)
            Text(challenge.code)
                .font(.system(.largeTitle, design: .default, weight: .bold))
                .tracking(6)
                .minimumScaleFactor(0.5)
                .lineLimit(1)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 12)
                .textSelection(.enabled)

            Link(destination: challenge.verificationURL) {
                Label("Open approval page in Safari", systemImage: "safari")
            }
            .buttonStyle(PhonePrimaryButtonStyle())

            HStack(spacing: 10) {
                ProgressView()
                    .tint(Color.appDim)
                Text("Waiting for approval…")
                    .font(.footnote)
                    .foregroundStyle(Color.appDim)
                Spacer()
                Button("Cancel", role: .cancel) {
                    store.cancelPairing()
                }
                .buttonStyle(PhoneQuietButtonStyle())
            }
        }
    }

    private var inviteForm: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Invitation link")
                .font(.footnote)
                .foregroundStyle(Color.appDim)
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
                .modifier(PhoneFieldLook())
                .accessibilityLabel("Invitation link")
                .accessibilityIdentifier("phone.onboarding.inviteField")
                .padding(.bottom, 4)

            Button {
                let trimmed = inviteLink
                Task { await store.linkInvite(trimmed) }
            } label: {
                Text(store.connecting ? "Connecting…" : "Link invite")
            }
            .buttonStyle(PhonePrimaryButtonStyle())
            .disabled(store.connecting || inviteLink.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

            demoButton

            Button("Use server URL and pairing code instead") {
                store.errorMessage = nil
                useInvite = false
            }
            .buttonStyle(PhoneQuietButtonStyle())
            .frame(maxWidth: .infinity)
        }
    }

    @ViewBuilder
    private var demoButton: some View {
        if store.client == nil {
            Button {
                store.enterDemoMode()
            } label: {
                Label("Try Demo", systemImage: "play.fill")
            }
            .buttonStyle(PhoneSecondaryButtonStyle())
            .disabled(store.connecting)
            .accessibilityIdentifier("phone.onboarding.demo")
        }
    }

    private var earlyReleaseFooter: some View {
        Text("Early Public Release · Solo-Developed. Built and tested independently; bug reports and feedback are welcome in Settings.")
            .font(.footnote)
            .foregroundStyle(Color.appDim)
            .fixedSize(horizontal: false, vertical: true)
    }
}

/// A soft grey field without an outline.
private struct PhoneFieldLook: ViewModifier {
    func body(content: Content) -> some View {
        content
            .padding(.horizontal, 14)
            .frame(minHeight: 50)
            .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}
