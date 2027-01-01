import QualificationCore
import CoreImage.CIFilterBuiltins
import SwiftUI
import UIKit

#if DEBUG
@MainActor
private final class NetworkLibrary: ObservableObject {
    @Published private(set) var account: String?
    @Published private(set) var cards: [FixtureRemoteCard] = []
    @Published private(set) var busy = false
    @Published private(set) var error: String?
    private var client: FixtureClient?
    private var device: FixtureDevice?

    func connect(origin text: String, code: String) async {
        guard !busy, device == nil else { return }
        busy = true
        error = nil
        defer { busy = false }
        #if targetEnvironment(simulator) && DEBUG
        let allowLoopback = true
        #else
        let allowLoopback = false
        #endif
        do {
            let candidate = FixtureClient(origin: try FixtureOrigin(text, allowLoopbackHTTP: allowLoopback))
            let paired = try await candidate.pair(code: code)
            do {
                cards = try await candidate.catalog(device: paired)
            } catch {
                try? await candidate.logout(device: paired)
                throw error
            }
            client = candidate
            device = paired
            account = paired.accountLabel
        } catch FixtureConnectionError.invalidOrigin {
            error = "Enter the test server origin. The physical Apple TV requires HTTPS."
        } catch FixtureConnectionError.invalidCode {
            error = "Enter the 16-character code shown by the test server."
        } catch FixtureConnectionError.unauthorized {
            error = "That code was rejected. Use an unused code from a running test server."
        } catch {
            self.error = "Could not connect to the test library. Check the server and address."
        }
    }

    func start(_ id: LibraryIdentity, resume: Bool, player: PlaybackSession) async -> Bool {
        guard !busy, let client, let device, let selected = cards.first(where: { $0.card.id == id }) else {
            return false
        }
        busy = true
        error = nil
        defer { busy = false }
        do {
            let play = try await client.start(selected, resume: resume, device: device)
            if !Task.isCancelled && player.beginRemote(url: play.url, position: play.position, finished: { [weak self] position in
                self?.finish(play, position: position)
            }) {
                return true
            }
            try? await client.close(play, position: nil, device: device)
            return false
        } catch {
            self.error = "The test library could not open this copy. Check your connection or reconnect."
            return false
        }
    }

    private func finish(_ play: FixtureRemotePlayback, position: Double?) {
        guard let client, let device else { return }
        busy = true
        Task { @MainActor in
            defer { busy = false }
            do {
                try await client.close(play, position: position, device: device)
            } catch {
                // The request is idempotent. A lost response can be recovered with the same position.
                do {
                    try await client.close(play, position: position, device: device)
                } catch {
                    self.error = "Could not confirm resume was saved. The next play uses the server’s last saved point."
                    return
                }
            }
            do {
                cards = try await client.catalog(device: device)
            } catch {
                self.error = "Resume saved, but the shelf could not refresh. Reconnect to read the saved point."
            }
        }
    }

    func disconnect() async {
        guard !busy, let client, let device else { return }
        busy = true
        error = nil
        defer {
            self.device = nil
            self.client = nil
            account = nil
            cards = []
            busy = false
        }
        do {
            try await client.logout(device: device)
        } catch FixtureConnectionError.unauthorized {
            // The server already rejected this device.
        } catch {
            self.error = "Disconnected here. The server could not confirm sign-out."
        }
    }

    func resume(for card: LibraryCard) -> Double? {
        guard let value = cards.first(where: { $0.card.id == card.id })?.position, value > 0, value < 30
        else { return nil }
        return value
    }
}

@MainActor
struct NetworkLibraryScreen: View {
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var model = NetworkLibrary()
    @StateObject private var player = PlaybackSession()
    @State private var selected: LibraryCard?
    @State private var lastCard: LibraryIdentity?
    #if targetEnvironment(simulator) && DEBUG
    @State private var origin = "http://localhost:8765"
    #else
    @State private var origin = ""
    #endif
    @State private var code = ""
    let back: () -> Void

    var body: some View {
        Group {
            if let selected {
                TitleScreen(card: selected, saved: model.resume(for: selected), session: player,
                            isSaving: model.busy, externalError: model.error,
                            startPlayback: { await model.start(selected.id, resume: $0, player: player) },
                            back: { self.selected = nil })
            } else if let account = model.account {
                LibraryShelf(cards: model.cards.map(\.card), returnTo: lastCard, heading: account,
                             description: "Test library · Resume is saved on the synthetic server",
                             actionTitle: "Disconnect test account", action: disconnect, resume: model.resume) { card in
                    guard !model.busy else { return }
                    player.clearFailure()
                    lastCard = card.id
                    selected = card
                }
                .onExitCommand(perform: disconnect)
            } else {
                VStack(alignment: .leading, spacing: 24) {
                    Text("Connect to test library").font(.largeTitle.bold())
                    Text("Start the bundled test server on your Mac and enter one of its codes.")
                        .foregroundStyle(.secondary)
                    TextField("Test server address", text: $origin)
                    SecureField("One-time code", text: $code)
                    if let error = model.error { Text(error).foregroundStyle(Color.tvWarning) }
                    HStack {
                        Button("Connect") {
                            let entered = code
                            code = ""
                            Task { await model.connect(origin: origin, code: entered) }
                        }
                        .disabled(model.busy || origin.isEmpty || code.isEmpty)
                        Button("Back to offline library", action: back).disabled(model.busy)
                    }
                }
                .frame(maxWidth: 950)
                .onExitCommand { if !model.busy { back() } }
            }
        }
        .onChange(of: scenePhase, initial: true) { _, phase in
            player.scenePhaseChanged(AppScenePhase(phase))
        }
    }

    private func disconnect() {
        guard !model.busy else { return }
        lastCard = nil
        Task { await model.disconnect() }
    }
}
#endif

@MainActor
struct LiveTestScreen: View {
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var player = PlaybackSession(resumeKey: "omakase.tv.live.resume",
                                                             openingTimeout: .seconds(90))
    @State private var invitation = ""
    @State private var pass: LiveTestPass?
    @State private var passSeries: LiveLibraryEntry?
    @State private var passEpisode: LiveLibraryEntry?
    @State private var pendingReturnSeries: LiveLibraryEntry?
    @State private var pendingReturnForceDetail = false
    @State private var backgroundedAt: Date?
    @State private var foregroundReturnedAt: Date?
    @State private var topShelfRequest: TVTopShelfLibrary.Request?
    @State private var topShelfDestination: TVTopShelfDestination?
    @State private var topShelfUnavailable = false
    @State private var topShelfNonce = 0
    @State private var playbackRefreshRevision = 0
    @State private var lastDeviceRenewal = Date.distantPast
    @State private var backgroundShelfToken: UUID?
    @State private var backgroundShelfTask: Task<Void, Never>?
    @State private var resumeImmediately = false
    @State private var resumeWriter: LiveResumeWriter?
    @State private var reloadMediaID: String?
    /// One automatic reopen per pass when the server reclaims an idle plan.
    @State private var planRecovery = PlanExpiryRecovery()
    /// A paused viewer's reclaimed plan, held until Play asks for it.
    @State private var pendingPlanRecovery: PendingPlanRecovery?
    @State private var recoveryTask: Task<Void, Never>?
    @State private var recoveryInFlight = false

    /// One deferred reopen: which pass expired and where the viewer actually was.
    private struct PendingPlanRecovery: Equatable {
        let mediaID: String
        let position: Double
    }
    @State private var autoRetriedOpening = false
    @State private var closingPass = false
    @State private var library: LiveLibraryClient?
    @State private var isDemoMode = false
    @State private var libraryVersion = UUID()
    @State private var libraryKind: LiveLibraryKind = .anime
    @State private var roster = LiveProfileRoster()
    @State private var restoring = true
    @State private var restoreFailed = false
    @State private var showingProfiles = false
    @State private var openingProfile = false
    @State private var profileError: String?
    @State private var enteringServer = false
    @State private var serverKeyboardRequest = false
    @State private var linkKeyboardRequest = false
    @State private var challenge: LiveLibraryClient.DeviceChallenge?
    @State private var pairingError: String?
    @AppStorage("omakase.tv.server-origin") private var server =
        Bundle.main.object(forInfoDictionaryKey: "OmakaseServerOrigin") as? String ?? ""
    @State private var connecting = false
    @State private var error: String?
    @State private var showingEditor = false
    @FocusState private var focus: Field?

    private static let demoProfile = LiveSavedProfile(
        profile: LiveLibraryProfile(accountID: "1", name: "Demo Viewer", hasAvatar: false),
        credential: LiveLibraryClient.demo().credential
    )

    private var activeShelfProfile: LiveSavedProfile? {
        isDemoMode ? Self.demoProfile : roster.selected
    }

    private enum Field { case setup, demo, manual, invitation, open, cancel, server, begin, pairBack }

    private var libraryVisible: Bool {
        pass == nil
    }

    private var topShelfReady: Bool {
        scenePhase == .active && !restoring && !openingProfile && !showingProfiles
            && !enteringServer && challenge == nil && pass == nil && !closingPass
            && library != nil && library?.selectedLibrary == nil
    }

    private var topShelfRefreshID: String? {
        topShelfReady && topShelfRequest == nil && topShelfDestination == nil
            ? "\(libraryVersion.uuidString)-\(topShelfNonce)"
            : nil
    }

    private var activePlaybackMediaID: String? {
        guard pass?.supportsAccessCheck == true else { return nil }
        return diagnosticMediaID
    }

    private var diagnosticMediaID: String? {
        guard scenePhase == .active, player.isPresenting, !closingPass else { return nil }
        return pass?.mediaID
    }

    var body: some View {
        ZStack {
            if let library, !showingProfiles && !enteringServer && challenge == nil {
                LiveLibraryScreen(client: library, isPresented: libraryVisible, select: { selection, series, episode, resumeImmediately in
                    passSeries = series
                    passEpisode = episode
                    self.resumeImmediately = resumeImmediately
                    autoRetriedOpening = false
                    resumeWriter = makeResumeWriter(for: selection, client: library)
                    pass = selection
                }, disconnect: disconnect, openProfiles: openProfiles, chooseLibrary: { option in
                    TVTopShelfLibrary.invalidate()
                    topShelfRequest = nil
                    topShelfDestination = nil
                    self.library = library.selecting(option)
                    libraryVersion = UUID()
                }, returnSeries: $pendingReturnSeries,
                   forceReturnDetail: $pendingReturnForceDetail,
                   topShelfDestination: $topShelfDestination,
                   kind: $libraryKind,
                   playbackRefreshRevision: playbackRefreshRevision,
                   onShelfMutated: { refreshTopShelfNow() })
                    .id(libraryVersion)
                    .opacity(libraryVisible ? 1 : 0)
                    .disabled(!libraryVisible)
                    .accessibilityHidden(!libraryVisible)
                    .onChange(of: player.errorMessage) { _, _ in
                        guard player.errorMessage != nil, let mediaID = pass?.mediaID else { return }
                        let diagnostic = (player.lastDiagnostic ?? player.diagnostic(trigger: .error))
                            .attaching(mediaID: mediaID)
                        Task { await library.reportDiagnostic(diagnostic) }
                    }
                    // A stall is not an error, so the state transitions and a
                    // heartbeat are reported too. Both carry the same structured,
                    // allowlisted snapshot: item status, error domain and code,
                    // the control state, why the player waits, the loaded and
                    // seekable ranges, the time, the rate and the numeric log
                    // facts. No URL, request URI, header, token or error
                    // description is in the payload.
                    .onChange(of: player.status) { _, _ in
                        guard let mediaID = diagnosticMediaID else { return }
                        let diagnostic = player.diagnostic(trigger: .state).attaching(mediaID: mediaID)
                        Task { await library.reportDiagnostic(diagnostic) }
                    }
                    .task(id: diagnosticMediaID) { [mediaID = diagnosticMediaID] in
                        guard let mediaID else { return }
                        while !Task.isCancelled, diagnosticMediaID == mediaID {
                            do {
                                try await Task.sleep(for: .seconds(15))
                            } catch {
                                return
                            }
                            guard !Task.isCancelled, diagnosticMediaID == mediaID else { return }
                            await library.reportDiagnostic(
                                player.diagnostic(trigger: .heartbeat).attaching(mediaID: mediaID))
                        }
                    }
            }
            if let pass {
                TitleScreen(card: pass.card, saved: savedPosition(pass), session: player,
                            sampleDescription: pass.supportsResumeSync
                                ? ""
                                : "Resume is saved on this Apple TV.",
                            backTitle: library == nil ? "Use a new link" : "Back to library",
                            isSaving: closingPass,
                            needsReload: reloadMediaID == pass.mediaID,
                            externalError: error,
                            showsTechnicalErrors: false,
                            playNext: openNext,
                            artwork: preplayArtwork,
                            overview: pass.card.episodeTitle == nil ? passSeries?.summary : passEpisode?.summary,
                            episodeName: pass.episodeName ?? passEpisode?.episodeDisplayTitle,
                            runtimeSeconds: Int(pass.duration.rounded(.up)),
                            audioLanguages: pass.audioLanguages,
                            subtitleLanguages: pass.subtitleLanguages,
                            mediaInformation: pass.mediaInformation,
                            resumeImmediately: resumeImmediately,
                            startPlayback: { await startPlayback(pass, resume: $0) },
                            back: { closePass(pass) })
            } else if let challenge {
                pairingScreen(challenge)
                    .task(id: challenge.code) { await waitForApproval(challenge) }
            } else if enteringServer {
                serverScreen
            } else if showingProfiles {
                TVProfiles(roster: roster, active: library == nil ? nil : roster.selected?.id,
                           busy: openingProfile, error: profileError,
                           choose: { entry in Task { await openProfile(entry) } },
                           add: { pairingError = nil; enteringServer = true },
                           done: { showingProfiles = false })
            } else if restoring {
                TVPageLoading(label: "Restoring your profile")
            } else if restoreFailed {
                TVMessage(title: "Couldn’t restore your profile.",
                          text: "Check your connection and try again. Your saved profile is still on this TV.") {
                    Button("Try again") {
                        restoring = true
                        Task { await restoreProfiles() }
                    }
                    .buttonStyle(TVActionStyle(focused: focus == .setup, role: .primary))
                    .focused($focus, equals: .setup)
                }
                .padding(.horizontal, TVLayout.side)
                .defaultFocus($focus, .setup)
            } else if library == nil {
                welcome
                .defaultFocus($focus, .setup)
                .fullScreenCover(isPresented: $showingEditor, onDismiss: {
                    invitation = ""
                    error = nil
                    focus = .setup
                }) {
                    linkEditor
                }
            }
        }
        .foregroundStyle(Color.tvText)
        .task { if restoring { await restoreProfiles() } }
        .onOpenURL(perform: openTopShelf)
        .task(id: topShelfReady ? topShelfRequest?.id : nil) {
            guard topShelfReady, let topShelfRequest, let library, let profile = activeShelfProfile else { return }
            await resolveTopShelf(topShelfRequest, client: library, profile: profile)
        }
        .task(id: topShelfRefreshID) {
            guard let version = topShelfRefreshID, let library, let profile = activeShelfProfile else { return }
            await TVTopShelfLibrary.refresh(client: library, profile: profile) {
                topShelfRefreshID == version
            }
        }
        .alert("Top Shelf item unavailable", isPresented: $topShelfUnavailable) {
            Button("OK", role: .cancel) {}
        } message: {
            Text("Choose the title again from your current library.")
        }
        .task(id: diagnosticMediaID) { [mediaID = diagnosticMediaID] in
            if mediaID != nil {
                player.onMidPlaybackPassLoss = { _ in recoverMidPlaybackPassLoss() }
            }
        }
        .task(id: activePlaybackMediaID) {
            if let pass, let library, activePlaybackMediaID == pass.mediaID {
                // A paused viewer's expired plan is reopened by Play, not by the poll.
                player.onResumeRequested = { takePendingPlanRecovery() }
                await monitorPlaybackAccess(pass, client: library)
            }
        }
        .onChange(of: scenePhase, initial: true) { _, phase in
            player.scenePhaseChanged(AppScenePhase(phase))
            if phase == .background {
                if pass != nil && backgroundedAt == nil {
                    backgroundedAt = Date()
                }
                updateBackgroundShelf()
            } else if phase == .active {
                if let token = backgroundShelfToken {
                    finishBackgroundShelf(token, cancel: true)
                }
                Task { await renewDeviceIfNeeded() }
                if let awaySince = backgroundedAt {
                    backgroundedAt = nil
                    foregroundReturnedAt = Date()
                    if let current = pass, library != nil,
                       BackgroundReturnPolicy.shouldReturnToMediaPage(
                           backgroundDuration: Date().timeIntervalSince(awaySince),
                           passExpiresIn: current.expiresAt.timeIntervalSinceNow
                       ) {
                        closePass(current, returnToMediaDetail: true)
                    }
                }
            }
        }
    }

    private func renewDeviceIfNeeded() async {
        guard !isDemoMode, Date().timeIntervalSince(lastDeviceRenewal) >= 6 * 3600,
              let current = library, let selected = roster.selected else { return }
        let expectedCredential = current.credential
        guard let renewed = try? await current.renewed() else { return }
        guard library?.credential == expectedCredential, roster.selected?.id == selected.id else { return }
        lastDeviceRenewal = Date()
        let entry = LiveSavedProfile(profile: selected.profile, credential: renewed.credential)
        var updated = roster
        guard (try? updated.select(entry)) != nil else { return }
        try? TVLibraryKeychain.save(updated)
        roster = updated
        library = renewed.selecting(current.selectedLibrary)
    }

    private func refreshTopShelfNow() {
        guard scenePhase == .active, library?.selectedLibrary == nil else { return }
        topShelfNonce += 1
    }

    private func updateBackgroundShelf() {
        guard backgroundShelfToken == nil, !openingProfile, !showingProfiles,
              let library, library.selectedLibrary == nil,
              let profile = activeShelfProfile else { return }
        let writer = resumeWriter
        let token = UUID()
        let version = libraryVersion
        backgroundShelfToken = token
        backgroundShelfTask = Task {
            defer { finishBackgroundShelf(token) }
            if let writer { await writer.flush(retryUnsaved: true) }
            guard !Task.isCancelled, libraryVersion == version, scenePhase == .background else { return }
            await TVTopShelfLibrary.refresh(client: library, profile: profile, fetchArtwork: false) {
                libraryVersion == version && scenePhase == .background && backgroundShelfToken == token
            }
        }
    }

    private func finishBackgroundShelf(_ token: UUID, cancel: Bool = false) {
        guard backgroundShelfToken == token else { return }
        if cancel { backgroundShelfTask?.cancel() }
        backgroundShelfTask = nil
        backgroundShelfToken = nil
    }

    private func openTopShelf(_ url: URL) {
        guard let link = TVTopShelfLink(url: url) else { return }
        guard let request = TVTopShelfLibrary.request(for: link),
              restoring || (library != nil && library?.selectedLibrary == nil
                            && !openingProfile && challenge == nil && !enteringServer) else {
            topShelfUnavailable = true
            return
        }
        showingProfiles = false
        topShelfRequest = request
        if let pass { closePass(pass) }
    }

    private func resolveTopShelf(_ request: TVTopShelfLibrary.Request, client: LiveLibraryClient,
                                 profile: LiveSavedProfile) async {
        let version = libraryVersion
        var destination: TVTopShelfDestination?
        do {
            destination = try await TVTopShelfLibrary.resolve(request, client: client, profile: profile)
        } catch FixtureConnectionError.unauthorized {
            if !Task.isCancelled, libraryVersion == version { TVTopShelfLibrary.invalidate() }
        } catch {
            // The normal library remains available if a saved Home Screen item is gone.
        }
        guard !Task.isCancelled, libraryVersion == version, topShelfRequest?.id == request.id else { return }
        pendingReturnSeries = nil
        topShelfDestination = destination
        topShelfRequest = nil
        topShelfUnavailable = destination == nil
    }

    private var welcome: some View {
        HStack(alignment: .center, spacing: 120) {
            VStack(alignment: .leading, spacing: 26) {
                TVBrandMark(size: 84).padding(.bottom, 14)
                Text("Your library on Apple TV")
                    .font(.system(size: 72, weight: .bold))
                    .tracking(-0.8)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                    .accessibilityIdentifier("live.heading")
                Text("Connect to your own Omakase Plus server, or look around first with free films from the Blender studio.")
                    .font(.body)
                    .lineSpacing(6)
                    .foregroundStyle(Color.tvMuted)
                    .frame(maxWidth: 820, alignment: .leading)
                if let profileError {
                    Text(profileError).font(.body.weight(.medium)).foregroundStyle(Color.tvWarning)
                }
                HStack(spacing: 20) {
                    Button("Set up Apple TV") {
                        pairingError = nil
                        enteringServer = true
                    }
                    .buttonStyle(TVActionStyle(focused: focus == .setup, role: .primary))
                    .focused($focus, equals: .setup)
                    .accessibilityIdentifier("live.enter")
                    Button("Try Demo") { startDemo() }
                        .buttonStyle(TVActionStyle(focused: focus == .demo))
                        .focused($focus, equals: .demo)
                        .accessibilityIdentifier("live.demo")
                    Button("Use a one-time link") { showingEditor = true }
                        .buttonStyle(TVActionStyle(focused: focus == .manual))
                        .focused($focus, equals: .manual)
                        .accessibilityIdentifier("live.manual")
                }
                .padding(.top, 18)
                .focusSection()
                Text("Early Public Release · Solo-Developed")
                    .font(.caption)
                    .foregroundStyle(Color.tvDim)
                    .padding(.top, 20)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            VStack(alignment: .leading, spacing: 40) {
                instruction("1", "Enter the address of your server.")
                instruction("2", "Scan the code on this TV with your phone.")
                instruction("3", "Sign in there and approve this TV.")
            }
            .frame(width: 520, alignment: .leading)
        }
        .padding(.horizontal, TVLayout.side)
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height)
        .ignoresSafeArea()
    }

    private var serverScreen: some View {
        VStack(alignment: .leading, spacing: 24) {
            TVBrandMark(size: 64).padding(.bottom, 10)
            Text(showingProfiles ? "Add a profile" : "Where is your server?")
                .font(.title2.bold()).accessibilityAddTraits(.isHeader)
            Text("Enter the HTTPS address you use to open Omakase Plus in your browser.")
                .font(.body)
                .foregroundStyle(Color.tvMuted)
            Button { serverKeyboardRequest.toggle() } label: {
                Label(server.isEmpty ? "Server address" : server, systemImage: "link")
                    .font(.body.weight(.medium))
                    .lineLimit(1)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .tvInputSurface(focused: focus == .server)
            }
                .buttonStyle(TVBareButtonStyle())
                .focused($focus, equals: .server)
                .accessibilityLabel("Omakase server address")
                .accessibilityValue(server)
                .accessibilityHint("Opens the Apple TV keyboard")
                .accessibilityIdentifier("live.server")
                .disabled(connecting)
                .background {
                    TVSystemKeyboard(text: $server, requested: serverKeyboardRequest,
                                     prompt: "Omakase server address", keyboard: .URL) {
                        if !server.isEmpty { focus = .begin }
                    }
                    .frame(width: 1, height: 1)
                    .clipped()
                    .accessibilityHidden(true)
                }
                .padding(.top, 14)
            if let pairingError {
                Text(pairingError).font(.body.weight(.medium)).foregroundStyle(Color.tvWarning)
            }
            HStack(spacing: 20) {
                Button(connecting ? "Connecting…" : "Show sign-in code", action: startPairing)
                    .buttonStyle(TVActionStyle(focused: focus == .begin, role: .primary))
                    .focused($focus, equals: .begin)
                    .accessibilityIdentifier("live.showCode")
                    .disabled(connecting || server.isEmpty)
                Button("Back") {
                    enteringServer = false
                    focus = .setup
                }
                .buttonStyle(TVActionStyle(focused: focus == .pairBack))
                .focused($focus, equals: .pairBack)
                .disabled(connecting)
            }
            .padding(.top, 14)
            .focusSection()
        }
        .frame(width: 1000, alignment: .leading)
        .defaultFocus($focus, server.isEmpty ? .server : .begin)
        .task {
            focus = server.isEmpty ? .server : .begin
        }
        .onExitCommand {
            if !connecting {
                enteringServer = false
                focus = .setup
            }
        }
    }

    private func pairingScreen(_ challenge: LiveLibraryClient.DeviceChallenge) -> some View {
        HStack(alignment: .center, spacing: 140) {
            VStack(alignment: .leading, spacing: 24) {
                TVBrandMark(size: 64).padding(.bottom, 10)
                Text(showingProfiles ? "Link this profile" : "Scan to link this TV")
                    .font(.title2.bold()).accessibilityAddTraits(.isHeader)
                Text(showingProfiles
                     ? "On your phone, sign in as the person you’re adding and approve this code."
                     : "Scan with your phone, sign in, and check that it shows this code.")
                    .font(.body)
                    .foregroundStyle(Color.tvMuted)
                Text(challenge.code)
                    .font(.system(size: 92, weight: .bold)).monospacedDigit()
                    .tracking(6)
                    .lineLimit(1)
                    .minimumScaleFactor(0.6)
                    .padding(.vertical, 10)
                    .accessibilityIdentifier("live.deviceCode")
                Text("Without a phone: open \(challenge.verificationURL.host ?? "your server") and enter the code under Settings → Devices.")
                    .font(.caption)
                    .foregroundStyle(Color.tvDim)
                HStack(spacing: 24) {
                    Button(pairingError == nil ? "Cancel" : "Get a new code") {
                        self.challenge = nil
                        pairingError = nil
                        focus = .begin
                    }
                    .buttonStyle(TVActionStyle(focused: focus == .pairBack))
                    .focused($focus, equals: .pairBack)
                    if pairingError == nil {
                        ProgressView().tint(Color.tvAccent).accessibilityHidden(true)
                        Text("Waiting for your approval").font(.body).foregroundStyle(Color.tvMuted)
                    }
                }
                .padding(.top, 18)
                if let pairingError {
                    Text(pairingError).font(.body.weight(.medium)).foregroundStyle(Color.tvWarning)
                }
            }
            .frame(width: 900, alignment: .leading)
            TVPairingQR(url: challenge.verificationURL)
        }
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height)
        .ignoresSafeArea()
        .defaultFocus($focus, .pairBack)
        .onExitCommand {
            self.challenge = nil
            pairingError = nil
            focus = .begin
        }
    }

    private func startPairing() {
        guard !connecting else { return }
        connecting = true
        pairingError = nil
        Task {
            defer { connecting = false }
            do {
                challenge = try await LiveLibraryClient.startPairing(server: server)
            } catch FixtureConnectionError.invalidOrigin {
                pairingError = "Enter the server’s HTTPS address, without a page path."
            } catch {
                pairingError = "Couldn’t get a code. Check the address and your connection."
            }
        }
    }

    private func waitForApproval(_ challenge: LiveLibraryClient.DeviceChallenge) async {
        do {
            let client = try await challenge.waitForApproval()
            do {
                try Task.checkCancellation()
                try await addProfile(client)
            } catch {
                // If approval raced with cancellation, discard just this new device grant.
                Task { try? await client.unlink() }
                throw error
            }
            self.challenge = nil
            enteringServer = false
        } catch is CancellationError {
            return
        } catch {
            guard !Task.isCancelled else { return }
            switch error {
            case FixtureConnectionError.unauthorized:
                pairingError = "The code expired. Get a new code to continue."
            case is TVLibraryKeychain.Unavailable:
                pairingError = "This TV couldn’t save the profile. Get a new code to try again."
            default:
                pairingError = "Couldn’t finish linking. Get a new code to try again."
            }
        }
    }

    private func restoreProfiles() async {
        defer {
            restoring = false
            if library == nil {
                TVTopShelfLibrary.invalidate()
                if topShelfRequest != nil {
                    topShelfRequest = nil
                    topShelfUnavailable = true
                }
            }
        }
        restoreFailed = false
        do {
            switch try TVLibraryKeychain.read() {
            case .roster(var saved):
                saved.prune()
                roster = saved
                if let selected = saved.selected { await openProfile(selected) }
                else { showingProfiles = !saved.entries.isEmpty }
            case .legacy(let saved):
                do {
                    try await addProfile(LiveLibraryClient.restore(saved))
                } catch FixtureConnectionError.unauthorized {
                    try TVLibraryKeychain.save(LiveProfileRoster())
                }
            }
        } catch is CancellationError {
            return
        } catch {
            restoreFailed = true
        }
    }

    private func openProfiles() {
        let active = roster.selected?.id
        roster.prune()
        if active != nil, roster.selected == nil {
            TVTopShelfLibrary.invalidate()
            library = nil
        }
        profileError = nil
        showingProfiles = true
    }

    private func openProfile(_ entry: LiveSavedProfile) async {
        guard !openingProfile, pass == nil else { return }
        openingProfile = true
        profileError = nil
        defer { openingProfile = false }
        do {
            let client = try LiveLibraryClient.restore(entry.credential)
            let profile = try await client.profile()
            try Task.checkCancellation()
            guard profile.accountID == entry.profile.accountID else {
                throw FixtureConnectionError.unauthorized
            }
            try activate(LiveSavedProfile(profile: profile, credential: client.credential), client)
        } catch FixtureConnectionError.unauthorized {
            if roster.selected?.id == entry.id {
                TVTopShelfLibrary.invalidate()
                library = nil
            }
            roster.remove(entry.id)
            try? TVLibraryKeychain.save(roster)
            profileError = "This profile’s link expired. Add it again to keep watching."
            showingProfiles = !roster.entries.isEmpty || library != nil
        } catch is CancellationError {
            return
        } catch {
            profileError = "Couldn’t open this profile. Check your connection and try again."
            showingProfiles = true
        }
    }

    private func addProfile(_ client: LiveLibraryClient) async throws {
        let profile = try await client.profile()
        try Task.checkCancellation()
        try activate(LiveSavedProfile(profile: profile, credential: client.credential), client)
    }

    private func activate(_ entry: LiveSavedProfile, _ client: LiveLibraryClient) throws {
        var updated = roster
        let replaced = try updated.select(entry)
        try TVLibraryKeychain.save(updated)
        TVTopShelfLibrary.invalidate(unlessMatching: entry)
        isDemoMode = false
        topShelfDestination = nil
        roster = updated
        libraryVersion = UUID()
        library = client
        showingProfiles = false
        profileError = nil
        if let replaced, let previous = try? LiveLibraryClient.restore(replaced) {
            Task { try? await previous.unlink() }
        }
    }

    private func startDemo() {
        challenge = nil
        enteringServer = false
        showingProfiles = false
        profileError = nil
        isDemoMode = true
        TVTopShelfLibrary.invalidate(unlessMatching: Self.demoProfile)
        topShelfRequest = nil
        topShelfDestination = nil
        libraryVersion = UUID()
        library = LiveLibraryClient.demo()
    }

    private func disconnect() {
        TVTopShelfLibrary.invalidate()
        topShelfRequest = nil
        topShelfDestination = nil
        if isDemoMode {
            isDemoMode = false
            library = nil
            showingProfiles = !roster.entries.isEmpty
            focus = .setup
            return
        }
        if let active = roster.selected {
            roster.remove(active.id)
            try? TVLibraryKeychain.save(roster)
        }
        library = nil
        showingProfiles = !roster.entries.isEmpty
        focus = .setup
    }

    private var preplayArtwork: TVBackdropPicture? {
        guard let library, let passSeries else { return nil }
        return .entry(passSeries, client: library)
    }

    private func savedPosition(_ pass: LiveTestPass) -> Double? {
        if let position = resumeWriter?.localPosition {
            return position > 0 && position < pass.duration ? position : nil
        }
        if pass.hasServerResume { return pass.position > 0 ? pass.position : nil }
        if let local = player.resumeRecord(for: pass.card.identity.resumeIdentity) {
            return !local.reachedEnd && local.position > 0 && local.position < pass.duration ? local.position : nil
        }
        return pass.position > 0 ? pass.position : nil
    }

    private func makeResumeWriter(for pass: LiveTestPass, client: LiveLibraryClient) -> LiveResumeWriter? {
        let mediaID = pass.mediaID
        return client.resumeWriter(for: pass, onSaved: { _ in }, onAccessLost: { loss in
            guard self.pass?.mediaID == mediaID, !self.closingPass else { return }
            self.playbackAccessLost(loss)
        }, onTrouble: { troubled in
            guard self.pass?.mediaID == mediaID, !self.closingPass else { return }
            self.player.resumeNotSaving = troubled
        })
    }

    private func monitorPlaybackAccess(_ pass: LiveTestPass, client: LiveLibraryClient) async {
        while !Task.isCancelled, activePlaybackMediaID == pass.mediaID {
            // A transient network error can resolve without interrupting buffered playback.
            if let loss = try? await client.playbackAccessLoss(for: pass) {
                guard !Task.isCancelled, activePlaybackMediaID == pass.mediaID else { return }
                playbackAccessLost(loss)
                return
            }
            do {
                try await Task.sleep(for: .seconds(10))
            } catch {
                return
            }
        }
    }

    private var returnedFromBackgroundRecently: Bool {
        guard let returned = foregroundReturnedAt else { return false }
        return Date().timeIntervalSince(returned) < 15
    }

    private func playbackAccessLost(_ loss: LivePlaybackAccessLoss) {
        switch loss {
        case .planExpired:
            // Read the viewer's pause intent before anything else: the pass is
            // still authorized, so this stream can be reopened without dismissing.
            expiredPlan(keepPaused: player.isPausedByViewer)
        case .profile:
            player.stopForLostAccess()
            pass = nil
            passSeries = nil
            passEpisode = nil
            resumeImmediately = false
            resumeWriter = nil
            reloadMediaID = nil
            error = nil
            disconnect()
            profileError = "This profile is no longer linked. Link it again to keep watching."
        case .media:
            if let current = pass, library != nil {
                closePass(current, returnToMediaDetail: true)
                return
            }
            player.stopForLostAccess()
            error = "This video is no longer available for playback. Try again to check access."
        }
    }

    /// Reopen once when the server reclaimed an idle media plan.
    ///
    /// The decision lives in the portable core so it is covered by `swift test`.
    /// Idle reclamation stays in place. What the client adds is one reopen at the
    /// last position this device actually checkpointed, with the same intent.
    ///
    /// The presentation is deliberately kept: this path never calls
    /// `stopForLostAccess` before replacing, because that stops the engine and can
    /// close the player the replacement is about to use. Only a terminal outcome
    /// ends the presentation.
    private func expiredPlan(keepPaused: Bool) {
        guard let current = pass, let library else { return }
        let livePosition = player.position > 0 && player.position < current.duration ? player.position : nil
        switch planRecovery.action(mediaID: current.mediaID,
                                   lastReliablePosition: livePosition ?? savedPosition(current),
                                   keepPaused: keepPaused) {
        case .report(let message):
            // Second expiry for this pass: do not reopen it again automatically.
            pendingPlanRecovery = nil
            if library != nil {
                closePass(current, returnToMediaDetail: true)
                return
            }
            player.stopForLostAccess()
            error = message
        case .reopen(let position, let pause):
            error = nil
            if pause {
                // The one allowed reopen waits for Play. Until then nothing opens,
                // so a long pause costs no provider work and the viewer stays put.
                pendingPlanRecovery = PendingPlanRecovery(mediaID: current.mediaID,
                                                          position: position)
            } else {
                startPlanRecovery(current, library: library, at: position, keepPaused: false)
            }
        }
    }

    /// Called from the player's Play command before the engine is asked to play.
    ///
    /// Returns true when a pending recovery took the request over, so the dead item
    /// is not resumed.
    private func takePendingPlanRecovery() -> Bool {
        guard let pending = pendingPlanRecovery, let current = pass, let library,
              pending.mediaID == current.mediaID else {
            pendingPlanRecovery = nil
            return false
        }
        pendingPlanRecovery = nil
        startPlanRecovery(current, library: library, at: pending.position, keepPaused: false)
        return true
    }

    private func recoverMidPlaybackPassLoss() -> Bool {
        guard let current = pass, let library, !library.isDemo,
              current.watchPath != nil, !closingPass else { return false }
        let livePosition = player.position > 0 && player.position < current.duration ? player.position : nil
        let keepPaused = player.isPausedByViewer
        switch planRecovery.action(mediaID: current.mediaID,
                                   lastReliablePosition: livePosition ?? savedPosition(current),
                                   keepPaused: keepPaused) {
        case .report(let message):
            pendingPlanRecovery = nil
            if library != nil {
                closePass(current, returnToMediaDetail: true)
                return true
            }
            player.stopForLostAccess()
            error = message
            return true
        case .reopen(let position, let pause):
            error = nil
            pendingPlanRecovery = nil
            startPlanRecovery(current, library: library, at: position,
                              keepPaused: pause, stopOnFailure: true)
            return true
        }
    }

    private func startPlanRecovery(_ current: LiveTestPass, library: LiveLibraryClient,
                                   at position: Double, keepPaused: Bool,
                                   stopOnFailure: Bool = false) {
        guard !recoveryInFlight else { return }
        recoveryInFlight = true
        let version = libraryVersion
        recoveryTask?.cancel()
        recoveryTask = Task { @MainActor in
            await recoverPlan(current, library: library, version: version,
                              at: position, keepPaused: keepPaused,
                              stopOnFailure: stopOnFailure)
            recoveryInFlight = false
        }
    }

    private func recoverPlan(_ current: LiveTestPass, library: LiveLibraryClient,
                             version: UUID, at position: Double, keepPaused: Bool,
                             stopOnFailure: Bool = false) async {
        let mediaID = current.mediaID

        // Every await below is guarded by this. A newer title, a profile switch, a
        // dismissed player or a backgrounded app refuses the late reply.
        func stillCurrent() -> Bool {
            !Task.isCancelled && libraryVersion == version && scenePhase != .background
                && self.library != nil && pass?.mediaID == mediaID
        }

        let replacement: LiveTestPass
        do {
            replacement = try await library.refreshPlayback(current)
        } catch LiveLibraryError.copyChanged {
            guard stillCurrent() else { return }
            // A different copy is its own outcome: the viewer reloads it explicitly.
            if stopOnFailure { player.stopForLostAccess() }
            reloadMediaID = mediaID
            self.error = "A new copy is available. Reload it to continue."
            return
        } catch FixtureConnectionError.unauthorized {
            // True revocation is separate from plan expiry, and only a current
            // playback may tear the profile down.
            guard stillCurrent() else { return }
            playbackAccessLost(.profile)
            return
        } catch {
            guard stillCurrent() else { return }
            // Keep the position so the viewer's next Play is a deterministic retry.
            if self.library != nil {
                closePass(current, returnToMediaDetail: true)
                return
            }
            if stopOnFailure {
                pendingPlanRecovery = nil
                player.stopForLostAccess()
            } else {
                pendingPlanRecovery = PendingPlanRecovery(mediaID: mediaID, position: position)
            }
            self.error = PlanExpiryRecovery.failedMessage
            return
        }

        guard stillCurrent() else {
            // Superseded after acquisition: give the grant back rather than leak it.
            await library.release(replacement)
            return
        }

        let writer = makeResumeWriter(for: replacement, client: library)
        do {
            try await player.replaceLive(with: replacement, resumePosition: position,
                                         keepPaused: keepPaused,
                                         onCheckpoint: writer.map { $0.offer })
        } catch {
            await library.release(replacement)
            if stillCurrent() {
                if self.library != nil {
                    closePass(current, returnToMediaDetail: true)
                    return
                }
                if stopOnFailure {
                    pendingPlanRecovery = nil
                    player.stopForLostAccess()
                } else {
                    pendingPlanRecovery = PendingPlanRecovery(mediaID: mediaID, position: position)
                }
                self.error = PlanExpiryRecovery.failedMessage
            }
            return
        }

        guard stillCurrent() else {
            await library.release(replacement)
            return
        }
        pass = replacement
        resumeWriter = writer
        player.resumeNotSaving = false
        reloadMediaID = nil
        pendingPlanRecovery = nil
        self.error = nil
        player.canPlayNext = replacement.nextWatchPath != nil
        Task { await library.release(current) }
    }

    private func startPlayback(_ current: LiveTestPass, resume: Bool) async -> Bool {
        var playable = current
        let reloading = reloadMediaID == current.mediaID
        let retryingMedia = library != nil && player.requiresFreshMediaPass
        error = nil
        if reloading || retryingMedia || current.expiresAt.timeIntervalSinceNow <= (library == nil ? 0 : 5) {
            guard let library else {
                error = "This link expired. Go back and open a new one-time link."
                return false
            }
            do {
                await resumeWriter?.flush(retryUnsaved: retryingMedia && !reloading)
                try Task.checkCancellation()
                guard pass?.mediaID == current.mediaID else { return false }
                let replacement = try await library.refreshPlayback(current, acceptUpdatedCopy: reloading)
                guard !Task.isCancelled, scenePhase != .background, pass?.mediaID == current.mediaID else {
                    Task { await library.release(replacement) }
                    return false
                }
                playable = replacement
                pass = replacement
                resumeWriter = makeResumeWriter(for: replacement, client: library)
                player.resumeNotSaving = false
                reloadMediaID = nil
                error = nil
                if reloading {
                    player.clearFailure()
                    return false
                }
            } catch LiveLibraryError.copyChanged {
                if !Task.isCancelled {
                    reloadMediaID = current.mediaID
                    error = "A new copy is available. Reload it to continue."
                }
                return false
            } catch FixtureConnectionError.unauthorized {
                if !Task.isCancelled, pass?.mediaID == current.mediaID {
                    playbackAccessLost(.profile)
                }
                return false
            } catch {
                if !Task.isCancelled { self.error = "Couldn’t reopen this video. Check your connection and try again." }
                return false
            }
        }
        guard !Task.isCancelled, scenePhase != .background else { return false }
        let writer = resumeWriter
        guard player.beginLive(playable, resumePosition: resume ? savedPosition(playable) : nil,
                               onCheckpoint: writer.map { $0.offer }) else { return false }
        player.canPlayNext = library != nil && playable.nextWatchPath != nil
        return true
    }

    private func closePass(_ closing: LiveTestPass, returnToMediaDetail: Bool = false) {
        guard !closingPass else { return }
        let returnSeries = returnToMediaDetail ? passSeries : (closing.card.episodeTitle == nil ? nil : passSeries)
        closingPass = true
        player.stop()
        // A recovery still in flight must not install into a closed presentation.
        recoveryTask?.cancel()
        recoveryTask = nil
        recoveryInFlight = false
        pendingPlanRecovery = nil
        backgroundedAt = nil
        foregroundReturnedAt = nil
        player.onResumeRequested = nil
        player.onMidPlaybackPassLoss = nil
        let writer = resumeWriter
        let client = library
        let version = libraryVersion
        // Leave the pre-play page first. The resume flush is a network call and
        // used to hold the player page open for its whole duration.
        pendingReturnForceDetail = returnToMediaDetail
        pendingReturnSeries = returnSeries
        pass = nil
        passSeries = nil
        passEpisode = nil
        resumeImmediately = false
        resumeWriter = nil
        reloadMediaID = nil
        player.clearFailure()
        error = nil
        Task {
            await writer?.flush(retryUnsaved: true)
            await client?.release(closing)
            closingPass = false
            if libraryVersion == version {
                playbackRefreshRevision += 1
                if scenePhase == .active, client?.selectedLibrary == nil, !openingProfile, !showingProfiles {
                    topShelfNonce += 1
                }
            }
        }
    }

    private func openNext() async throws {
        guard let library, let current = pass else { throw CancellationError() }
        let next: LiveTestPass
        do {
            next = try await library.nextEpisode(after: current)
        } catch FixtureConnectionError.unauthorized {
            if !Task.isCancelled, pass?.mediaID == current.mediaID {
                playbackAccessLost(.profile)
            }
            throw CancellationError()
        }
        let nextWriter = makeResumeWriter(for: next, client: library)
        let previousWriter = resumeWriter
        do {
            try await player.replaceLive(with: next, onCheckpoint: nextWriter.map { $0.offer })
        } catch {
            Task { await library.release(next) }
            throw error
        }
        pass = next
        passEpisode = nil
        resumeWriter = nextWriter
        player.resumeNotSaving = false
        player.canPlayNext = next.nextWatchPath != nil
        Task {
            await previousWriter?.flush(retryUnsaved: true)
            await library.release(current)
        }
    }

    private func instruction(_ number: String, _ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 28) {
            Text(number)
                .font(.title3.weight(.bold)).monospacedDigit()
                .foregroundStyle(Color.tvAccent)
                .frame(width: 34, alignment: .leading)
                .accessibilityHidden(true)
            Text(text).font(.body.weight(.medium)).foregroundStyle(Color.tvText)
        }
    }

    private var linkEditor: some View {
        TVFocusPage(start: Field.invitation) { pageFocus in
            VStack(alignment: .leading, spacing: 24) {
                TVBrandMark(size: 64).padding(.bottom, 10)
                Text("Use a one-time link")
                    .font(.title2.bold())
                    .accessibilityAddTraits(.isHeader)
                Text("Select the field to open the Apple TV keyboard, then paste the link you copied.")
                    .font(.body)
                    .foregroundStyle(Color.tvMuted)
                Button { linkKeyboardRequest.toggle() } label: {
                    Label(invitation.isEmpty ? "One-time link" : String(repeating: "•", count: min(invitation.count, 32)),
                          systemImage: "link")
                        .font(.body.weight(.medium))
                        .lineLimit(1)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .tvInputSurface(focused: pageFocus.wrappedValue == .invitation)
                }
                .buttonStyle(TVBareButtonStyle())
                .focused(pageFocus, equals: .invitation)
                .accessibilityLabel("One-time link")
                .accessibilityValue(invitation.isEmpty ? "" : "Entered")
                .accessibilityHint("Opens the Apple TV keyboard")
                .accessibilityIdentifier("live.invitation")
                .disabled(connecting)
                .background {
                    TVSystemKeyboard(text: $invitation, requested: linkKeyboardRequest,
                                     prompt: "One-time link", keyboard: .URL, secure: true) {
                        if !invitation.isEmpty { pageFocus.wrappedValue = .open }
                    }
                    .frame(width: 1, height: 1)
                    .clipped()
                    .accessibilityHidden(true)
                }
                .padding(.top, 14)
                if let error { Text(error).font(.body.weight(.medium)).foregroundStyle(Color.tvWarning) }
                HStack(spacing: 20) {
                    Button(connecting ? "Connecting…" : "Connect", action: connect)
                        .buttonStyle(TVActionStyle(focused: pageFocus.wrappedValue == .open, role: .primary))
                        .focused(pageFocus, equals: .open)
                        .disabled(connecting || invitation.isEmpty)
                    Button("Cancel") { showingEditor = false }
                        .buttonStyle(TVActionStyle(focused: pageFocus.wrappedValue == .cancel))
                        .focused(pageFocus, equals: .cancel)
                        .disabled(connecting)
                }
                .padding(.top, 14)
                .focusSection()
            }
        }
        .frame(width: 1000, alignment: .leading)
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height)
        .background(Color.tvBackground)
        .foregroundStyle(Color.tvText)
        .ignoresSafeArea()
        .onExitCommand { if !connecting { showingEditor = false } }
    }

    private func connect() {
        guard !connecting, !invitation.isEmpty else { return }
        let submitted = invitation
        invitation = ""
        error = nil
        connecting = true
        Task { @MainActor in
            defer { connecting = false }
            do {
                if submitted.contains("#library-") {
                    let client = try await LiveLibraryClient.link(invitation: submitted)
                    do {
                        try await addProfile(client)
                    } catch {
                        Task { try? await client.unlink() }
                        throw error
                    }
                } else {
                    resumeImmediately = false
                    pass = try await LiveTestClient(invitation: submitted).redeem()
                }
                showingEditor = false
            } catch FixtureConnectionError.invalidCode {
                error = "Paste the entire one-time link shown in Omakase."
            } catch FixtureConnectionError.invalidOrigin {
                error = "Use a link from the HTTPS address of your Omakase server."
            } catch {
                self.error = "The link could not be opened. Check the connection and get a fresh link."
            }
        }
    }
}
