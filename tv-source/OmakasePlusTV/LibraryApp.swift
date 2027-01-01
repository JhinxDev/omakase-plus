import QualificationCore
import SwiftUI

struct TVPlaybackLoading: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var showsIndicator = false
    @State private var showsSlowAnimation = false
    var message = "Starting playback…"

    var body: some View {
        ZStack {
            Color.tvBackground.opacity(0.94).ignoresSafeArea()
            if showsIndicator {
                VStack(spacing: 22) {
                    if showsSlowAnimation {
                        TVLoadingOrbit()
                            .frame(width: 132, height: 132)
                            .accessibilityHidden(true)
                        Text("Still preparing…")
                            .font(.body.weight(.medium))
                            .foregroundStyle(Color.tvText)
                            .accessibilityIdentifier("playback.loading")
                    } else {
                        ProgressView()
                            .progressViewStyle(.circular)
                            .controlSize(.large)
                            .tint(Color.tvAccent)
                            .accessibilityHidden(true)
                        Text(message)
                            .font(.body.weight(.medium))
                            .foregroundStyle(Color.tvText)
                            .accessibilityIdentifier("playback.loading")
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .allowsHitTesting(false)
        .task {
            // Avoid a flash of text when the player is ready almost immediately.
            try? await Task.sleep(for: .milliseconds(200))
            guard !Task.isCancelled else { return }
            showsIndicator = true
            try? await Task.sleep(for: .seconds(10))
            guard !Task.isCancelled else { return }
            withAnimation(reduceMotion ? nil : .easeInOut(duration: 0.35)) { showsSlowAnimation = true }
        }
    }
}

struct TVLoadingOrbit: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var spinning = false

    var body: some View {
        ZStack {
            ForEach(0..<3, id: \.self) { index in
                Circle()
                    .trim(from: 0.06, to: 0.34)
                    .stroke(
                        AngularGradient(
                            colors: [Color.tvAccent.opacity(0.05), Color.tvAccent],
                            center: .center
                        ),
                        style: StrokeStyle(lineWidth: 6, lineCap: .round)
                    )
                    .rotationEffect(Angle(degrees: Double(index) * 120))
                    .rotationEffect(Angle(degrees: spinning ? 360 : 0))
                    .animation(
                        reduceMotion ? nil : .linear(duration: 3.6).repeatForever(autoreverses: false),
                        value: spinning
                    )
            }
            Circle()
                .fill(Color.tvAccent.opacity(0.18))
                .frame(width: 22, height: 22)
                .scaleEffect(spinning ? 1.35 : 0.75)
                .animation(
                    reduceMotion ? nil : .easeInOut(duration: 1.6).repeatForever(autoreverses: true),
                    value: spinning
                )
        }
        .onAppear { spinning = true }
        .accessibilityHidden(true)
    }
}

/// The whole story of a title, large enough to read from the sofa.
struct TVSynopsisScreen: View {
    let title: String
    let synopsis: String
    let close: () -> Void
    @FocusState private var doneFocused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 34) {
            Text(title).font(.title2.bold()).lineLimit(2).accessibilityAddTraits(.isHeader)
            ViewThatFits(in: .vertical) {
                story(.title3)
                story(.body)
                story(.caption)
            }
            Button("Done", action: close)
                .buttonStyle(TVActionStyle(focused: doneFocused))
                .focused($doneFocused)
        }
        .frame(width: 1240, alignment: .leading)
        .padding(.vertical, TVLayout.bottom)
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height)
        .background(Color.tvBackground)
        .foregroundStyle(Color.tvText)
        .ignoresSafeArea()
        .defaultFocus($doneFocused, true)
        .onExitCommand(perform: close)
    }

    private func story(_ font: Font) -> some View {
        Text(synopsis)
            .font(font)
            .lineSpacing(10)
            .foregroundStyle(Color.tvMuted)
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityIdentifier("library.synopsis")
    }
}

@main
struct OmakasePlusTVApp: App {
    var body: some Scene {
        WindowGroup {
            TVLaunchScreen().preferredColorScheme(.dark)
        }
    }
}

@MainActor
private struct TVLaunchScreen: View {
    var body: some View {
        ZStack {
            Color.tvBackground
                .ignoresSafeArea()
            #if DEBUG
            if ProcessInfo.processInfo.arguments.contains("--qualification-fixtures") {
                FixtureLibrary()
            } else {
                LiveTestScreen()
            }
            #else
            LiveTestScreen()
            #endif
        }
    }
}

@MainActor
private struct FixtureLibrary: View {
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var session = PlaybackSession(resumeKey: "omakase.tv.fixture.resume.v1")
    @State private var selected: LibraryCard?
    @State private var lastCard: LibraryIdentity?
    @State private var showingTestLibrary = false
    private let fixture: LibraryFixture? = {
        guard let baseline = Bundle.main.url(forResource: "baseline", withExtension: "mp4"),
              let tracks = Bundle.main.url(forResource: "track-check", withExtension: "mp4")
        else { return nil }
        return LibraryFixture(baselineURL: baseline, tracksURL: tracks)
    }()

    var body: some View {
        Group {
            if showingTestLibrary {
                #if DEBUG
                NetworkLibraryScreen { showingTestLibrary = false }
                #endif
            } else if let fixture {
                if let selected {
                    let next = fixture.adjacentEpisode(to: selected, step: 1)
                    TitleScreen(
                        card: selected, saved: resumePosition(for: selected, in: session), session: session,
                        previous: fixture.adjacentEpisode(to: selected, step: -1),
                        next: next,
                        selectEpisode: {
                            self.selected = $0
                            session.clearFailure()
                        },
                        sampleDescription: selected.id.mediaVersion == LibraryFixture.tracksVersion
                            ? "Track check · 30 seconds · Test tones and selectable captions"
                            : "Sample video · 30 seconds · Silent",
                        playNext: {
                            guard let current = self.selected,
                                  let card = fixture.adjacentEpisode(to: current, step: 1),
                                  let media = fixture.media(for: card.id) else { throw CancellationError() }
                            try await session.replace(with: media, card: card)
                            session.canPlayNext = fixture.adjacentEpisode(to: card, step: 1) != nil
                            self.selected = card
                        },
                        startPlayback: { resume in
                            guard let media = fixture.media(for: selected.id),
                                  session.begin(media: media, resume: resume, card: selected) else { return false }
                            session.canPlayNext = next != nil
                            return true
                        },
                        back: { self.selected = nil }
                    )
                    .id(lastCard)
                } else {
                    LibraryShelf(
                        cards: fixture.cards, returnTo: lastCard, heading: "Your library",
                        description: "Offline preview · Synthetic playback and track checks",
                        actionTitle: "Connect to test library", action: { showingTestLibrary = true },
                        resume: { resumePosition(for: $0, in: session) }
                    ) { card in
                        lastCard = card.id
                        session.clearFailure()
                        selected = card
                    }
                }
            } else {
                Text("Sample video is missing. Rebuild OmakasePlusTV from the complete source package.")
                    .font(.title3)
            }
        }
        .onChange(of: scenePhase, initial: true) { _, phase in
            session.scenePhaseChanged(AppScenePhase(phase))
        }
    }
}

@MainActor
struct LibraryShelf: View {
    let cards: [LibraryCard]
    let returnTo: LibraryIdentity?
    let heading: String
    let description: String
    let actionTitle: String
    let action: () -> Void
    let resume: (LibraryCard) -> Double?
    let select: (LibraryCard) -> Void
    @FocusState private var focus: LibraryIdentity?

    var body: some View {
        VStack(alignment: .leading, spacing: 40) {
            TVBrandMark(size: 56)
            VStack(alignment: .leading, spacing: 12) {
                Text(heading).font(.title2.bold())
                    .accessibilityAddTraits(.isHeader)
                Text(description).font(.body).foregroundStyle(Color.tvMuted)
            }
            HStack(alignment: .top, spacing: TVLayout.gutter) {
                ForEach(cards) { card in
                    Button { select(card) } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            TVArtworkPlaceholder()
                                .frame(width: TVLayout.cardWidth, height: TVLayout.cardHeight)
                                .tvPicture(focused: focus == card.id)
                                .padding(.bottom, 10)
                            Text(card.title).font(.body.weight(.semibold)).lineLimit(1)
                            Text(tvFacts([card.kind.label, resumeLabel(for: card)]))
                                .font(.caption).foregroundStyle(Color.tvMuted).lineLimit(1)
                        }
                        .frame(width: TVLayout.cardWidth, alignment: .leading)
                    }
                    .buttonStyle(TVLibraryTileStyle(focused: focus == card.id))
                    .focused($focus, equals: card.id)
                    .accessibilityLabel("\(card.title), \(card.kind.label)")
                    .accessibilityValue(resumeLabel(for: card))
                    .accessibilityIdentifier("fixture.card.\(card.kind.rawValue)")
                }
            }
            .focusSection()
            Button(actionTitle, action: action)
                .buttonStyle(TVActionStyle(compact: true))
        }
        .padding(.horizontal, TVLayout.side)
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height, alignment: .leading)
        .foregroundStyle(Color.tvText)
        .ignoresSafeArea()
        .defaultFocus($focus, returnTo ?? cards.first?.id)
    }

    private func resumeLabel(for card: LibraryCard) -> String {
        if let saved = resume(card) {
            return "Resume at \(PlaybackSession.clock(saved))"
        }
        return card.episodeTitle ?? "Movie"
    }
}

@MainActor
struct TitleScreen: View {
    @Environment(\.scenePhase) private var scenePhase
    let card: LibraryCard
    let saved: Double?
    @ObservedObject var session: PlaybackSession
    var previous: LibraryCard? = nil
    var next: LibraryCard? = nil
    var selectEpisode: ((LibraryCard) -> Void)? = nil
    var sampleDescription = "Sample video · 30 seconds · Silent"
    var backTitle = "Back to library"
    var isSaving = false
    var needsReload = false
    var externalError: String? = nil
    var showsTechnicalErrors = true
    var playNext: (() async throws -> Void)? = nil
    var artwork: TVBackdropPicture? = nil
    var overview: String? = nil
    var episodeName: String? = nil
    var runtimeSeconds: Int? = nil
    var audioLanguages: [String] = []
    var subtitleLanguages: [String] = []
    var mediaInformation: LiveMediaInformation? = nil
    var resumeImmediately = false
    let startPlayback: (Bool) async -> Bool
    let back: () -> Void
    @State private var showingPlayer = false
    @State private var showingSynopsis = false
    @State private var attemptedDirectPlayback = false
    @State private var passClosed = false
    @State private var dismissedByPlayer = false
    @State private var launch: Task<Void, Never>?
    @FocusState private var focus: Action?

    private enum Action: Hashable { case play, restart, synopsis, library }

    private var summary: String { overview ?? card.synopsis }

    private var episodeHeading: String? {
        card.episodeTitle.map { episode in
            episodeName.map { "\(episode) · \($0)" } ?? episode
        }
    }

    private var preparingDirectPlayback: Bool {
        resumeImmediately && (!attemptedDirectPlayback || launch != nil || showingPlayer)
    }

    var body: some View {
        ZStack(alignment: .topLeading) {
            TVBackdrop(picture: artwork, height: TVLayout.screen.height)
            if !preparingDirectPlayback {
                titleInformation
                    .padding(.horizontal, TVLayout.side)
                    .frame(height: TVLayout.screen.height - TVLayout.top - 100, alignment: .bottomLeading)
                    .padding(.top, TVLayout.top)
            }
        }
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height)
        .foregroundStyle(Color.tvText)
        .ignoresSafeArea()
        .overlay {
            if !showingPlayer && (preparingDirectPlayback || launch != nil) {
                TVPlaybackLoading(message: needsReload ? "Loading updated video…" : "Starting playback…")
            }
        }
        .defaultFocus($focus, .play)
        .onAppear {
            guard resumeImmediately, !attemptedDirectPlayback else { return }
            attemptedDirectPlayback = true
            start(resume: true)
        }
        .onExitCommand {
            if showingPlayer || showingSynopsis || isSaving { return }
            if launch != nil {
                launch?.cancel()
                launch = nil
                session.stop()
                if resumeImmediately && !passClosed {
                    passClosed = true
                    back()
                    return
                }
                focus = .play
                return
            }
            back()
        }
        .onChange(of: scenePhase, initial: true) { _, phase in
            if phase == .background { launch?.cancel() }
        }
        .onChange(of: isSaving) { _, saving in
            if !saving && launch == nil && !showingPlayer { focus = .play }
        }
        .onChange(of: card.id) { _, _ in
            passClosed = false
            if !showingPlayer { focus = .play }
        }
        .onDisappear { launch?.cancel() }
        .fullScreenCover(isPresented: $showingSynopsis, onDismiss: { focus = .synopsis }) {
            TVSynopsisScreen(title: episodeHeading ?? card.title, synopsis: summary) {
                showingSynopsis = false
            }
        }
        .fullScreenCover(isPresented: $showingPlayer, onDismiss: {
            session.stop()
            let hasFailure = session.errorMessage != nil || externalError != nil || needsReload
            let leave = resumeImmediately || (!hasFailure && (dismissedByPlayer || !isSaving))
            dismissedByPlayer = false
            guard !passClosed else { return }
            if leave {
                passClosed = true
                back()
            } else {
                focus = .play
            }
        }) {
            PlayerScreen(session: session, showsDiagnostics: false, playNext: playNext,
                         mediaInformation: mediaInformation) {
                if session.errorMessage == nil && externalError == nil && !needsReload {
                    dismissedByPlayer = true
                }
                showingPlayer = false
            }
        }
    }

    private var titleInformation: some View {
        TVStage(
            id: "\(card.id)",
            title: card.title,
            facts: tvFacts([episodeHeading, runtime, sampleDescription]),
            progress: saved.flatMap { position in
                guard let runtimeSeconds, runtimeSeconds > 0, !needsReload else { return nil }
                return (position / Double(runtimeSeconds), "Resume from \(PlaybackSession.clock(position))")
            },
            summary: summary,
            summaryLines: 4
        ) {
            VStack(alignment: .leading, spacing: 26) {
                if let error = externalError ?? session.errorMessage {
                    let message = externalError ?? (showsTechnicalErrors ? error :
                        "Couldn’t play this video. Retry playback or go back and choose another title.")
                    Label(message, systemImage: "exclamationmark.circle")
                        .font(.body.weight(.medium)).foregroundStyle(Color.tvWarning)
                        .accessibilityElement(children: .ignore)
                        .accessibilityLabel(message)
                        .accessibilityIdentifier("fixture.playback-error")
                }
                HStack(spacing: 20) {
                    Button {
                        start(resume: !needsReload && (resumeImmediately || saved != nil))
                    } label: {
                        Label(primaryLabel, systemImage: needsReload ? "arrow.clockwise" : "play.fill")
                    }
                    .buttonStyle(TVActionStyle(focused: focus == .play, role: .primary))
                    .focused($focus, equals: .play)
                    .accessibilityIdentifier("fixture.play")
                    if saved != nil && !needsReload && !resumeImmediately {
                        Button("Play from start") { start(resume: false) }
                            .buttonStyle(TVActionStyle(focused: focus == .restart))
                            .focused($focus, equals: .restart)
                            .accessibilityIdentifier("fixture.restart")
                    }
                    if episodeHeading != nil && !summary.isEmpty {
                        Button("Read more") { showingSynopsis = true }
                            .buttonStyle(TVActionStyle(focused: focus == .synopsis))
                            .focused($focus, equals: .synopsis)
                    }
                    if let selectEpisode, let previous {
                        Button("Previous episode") { selectEpisode(previous) }
                            .buttonStyle(TVActionStyle())
                            .accessibilityIdentifier("fixture.previous")
                    }
                    if let selectEpisode, let next {
                        Button("Next episode") { selectEpisode(next) }
                            .buttonStyle(TVActionStyle())
                            .accessibilityIdentifier("fixture.next")
                    }
                    Button(action: back) { Image(systemName: "chevron.left") }
                        .buttonStyle(TVActionStyle(focused: focus == .library))
                        .focused($focus, equals: .library)
                        .accessibilityLabel(backTitle)
                        .accessibilityIdentifier("fixture.back")
                    if isSaving && launch == nil {
                        ProgressView().tint(Color.tvAccent).accessibilityLabel("Saving resume")
                    }
                }
                .disabled(launch != nil || isSaving)
                .focusSection()
                let tracks = tvFacts([
                    audioLanguages.isEmpty ? nil : "Audio: " + audioLanguages.joined(separator: ", "),
                    subtitleLanguages.isEmpty ? nil : "Subtitles: " + subtitleLanguages.joined(separator: ", "),
                ])
                if !tracks.isEmpty {
                    Text(tracks).font(.caption).foregroundStyle(Color.tvDim).lineLimit(1)
                }
            }
        }
    }

    private var runtime: String? {
        runtimeSeconds.map { $0 < 60 ? "\($0) sec" : "\(($0 + 59) / 60) min" }
    }

    private var primaryLabel: String {
        if needsReload { return "Reload video" }
        if session.errorMessage != nil && !showsTechnicalErrors { return "Retry playback" }
        return saved.map { artwork == nil ? "Resume at \(PlaybackSession.clock($0))" : "Continue Watching" } ?? "Play"
    }

    private func start(resume: Bool) {
        guard launch == nil, !isSaving else { return }
        launch = Task { @MainActor in
            let started = await startPlayback(resume)
            if started && !Task.isCancelled && scenePhase != .background {
                showingPlayer = true
            } else {
                if started { session.stop() }
                launch = nil
                if resumeImmediately && !passClosed {
                    passClosed = true
                    back()
                    return
                }
                if !showingPlayer { focus = .play }
                return
            }
            launch = nil
            if !showingPlayer { focus = .play }
        }
    }
}

@MainActor
private func resumePosition(for card: LibraryCard, in session: PlaybackSession) -> Double? {
    guard let record = session.resumeRecord(for: card.identity.resumeIdentity),
          !record.reachedEnd, record.position > 0, record.position < record.duration else { return nil }
    return record.position
}

private extension LibraryKind {
    var label: String {
        switch self {
        case .anime: return "Anime"
        case .movie: return "Movie"
        case .cloud: return "Cloud"
        case .tv: return "TV"
        }
    }
}
