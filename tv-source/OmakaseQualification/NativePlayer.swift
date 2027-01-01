import AVKit
import Combine
import CoreMedia
import QualificationCore
import SwiftUI
import UIKit

@MainActor
struct PlayerScreen: View {
    @ObservedObject var session: PlaybackSession
    var showsDiagnostics = true
    var playNext: (() async throws -> Void)? = nil
    var mediaInformation: LiveMediaInformation? = nil
    let dismiss: () -> Void
    @State private var nextTask: Task<Void, Never>?
    @State private var nextError = false
    @State private var upNextCancelled = false
    @State private var upNextSeconds = 8
    @FocusState private var upNextFocus: UpNextControl?

    private enum UpNextControl: Hashable { case playNext, close }

    private var nextAction: (() -> Void)? {
        guard session.canPlayNext, playNext != nil else { return nil }
        return openNext
    }

    private var showingUpNext: Bool {
        session.reachedEnd && nextAction != nil && !upNextCancelled && nextTask == nil
    }

    var body: some View {
        ZStack(alignment: .topLeading) {
            if let direct = session.directEngine {
                DirectPlayerControls(session: session, engine: direct, next: nextAction,
                                     openingNext: nextTask != nil, mediaInformation: mediaInformation,
                                     covered: showingUpNext, dismiss: dismiss)
                    .disabled(showingUpNext)
            } else {
                NativePlayer(session: session, nextAction: nextAction,
                             openingNext: nextTask != nil, mediaInformation: mediaInformation,
                             dismiss: dismiss).ignoresSafeArea()
                    .disabled(showingUpNext)
            }
            if showsDiagnostics {
                PlayerDiagnosticsOverlay(
                    direct: session.directEngine != nil,
                    status: session.status,
                    clock: session.clock
                )
            }
            if showingUpNext {
                ZStack(alignment: .bottomLeading) {
                    LinearGradient(colors: [.black.opacity(0.25), .black.opacity(0.9)],
                                   startPoint: .top, endPoint: .bottom)
                        .ignoresSafeArea()
                    VStack(alignment: .leading, spacing: 30) {
                        Text("Next episode in \(upNextSeconds)")
                            .font(.title2.bold())
                            .foregroundStyle(.white)
                            .monospacedDigit()
                            .accessibilityLabel("Next episode in \(upNextSeconds) seconds")
                        HStack(spacing: 20) {
                            Button {
                                upNextCancelled = true
                                openNext()
                            } label: {
                                Label("Play now", systemImage: "play.fill")
                                    .font(.body.weight(.semibold))
                                    .padding(.horizontal, 32)
                                    .frame(minHeight: 62)
                            }
                            .buttonStyle(PlayerControlStyle(focused: upNextFocus == .playNext))
                            .focusEffectDisabled()
                            .focused($upNextFocus, equals: .playNext)
                            .accessibilityIdentifier("player.upNext.play")

                            Button {
                                upNextCancelled = true
                                dismiss()
                            } label: {
                                Text("Back to the show")
                                    .font(.body.weight(.semibold))
                                    .padding(.horizontal, 32)
                                    .frame(minHeight: 62)
                            }
                            .buttonStyle(PlayerControlStyle(focused: upNextFocus == .close))
                            .focusEffectDisabled()
                            .focused($upNextFocus, equals: .close)
                            .accessibilityIdentifier("player.upNext.close")
                        }
                        .focusSection()
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .defaultFocus($upNextFocus, .playNext)
                .task(id: showingUpNext) {
                    upNextSeconds = 8
                    await Task.yield()
                    guard !Task.isCancelled else { return }
                    upNextFocus = .playNext
                    while upNextSeconds > 0 {
                        do {
                            try await Task.sleep(for: .seconds(1))
                        } catch {
                            return
                        }
                        guard !Task.isCancelled, showingUpNext else { return }
                        upNextSeconds -= 1
                    }
                    guard !Task.isCancelled, showingUpNext else { return }
                    upNextCancelled = true
                    openNext()
                }
                .onExitCommand {
                    upNextCancelled = true
                    dismiss()
                }
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("player.upNext.overlay")
            }
        }
        .overlay(alignment: .topTrailing) {
            if nextTask != nil || nextError {
                Text(nextError ? "Couldn’t open the next episode" : "Opening next episode…")
                    .font(.body.weight(.medium))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 30)
                    .padding(.vertical, 20)
                    .background(PlayerLook.panel, in: .rect(cornerRadius: 16))
                    .allowsHitTesting(false)
            }
        }
        .overlay(alignment: .top) {
            if session.resumeNotSaving {
                Text(LiveResumeWriter.troubleNotice)
                    .font(.body.weight(.medium))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 30)
                    .padding(.vertical, 20)
                    .background(PlayerLook.panel, in: .rect(cornerRadius: 16))
                    .allowsHitTesting(false)
                    .accessibilityIdentifier("player.resumeNotSaving")
            }
        }
        .onChange(of: session.reachedEnd) { _, ended in
            if !ended {
                upNextCancelled = false
                upNextSeconds = 8
            }
        }
        .task(id: nextError) {
            if nextError {
                try? await Task.sleep(for: .seconds(5))
                if !Task.isCancelled { nextError = false }
            }
        }
        .onDisappear {
            nextTask?.cancel()
            session.stop()
        }
        .onChange(of: session.isPresenting, initial: true) { _, presenting in
            if !presenting {
                nextTask?.cancel()
                dismiss()
            }
        }
    }

    private func openNext() {
        guard let playNext, session.canPlayNext, nextTask == nil else { return }
        nextError = false
        nextTask = Task { @MainActor in
            defer { nextTask = nil }
            do {
                try await playNext()
            } catch {
                if !Task.isCancelled && !(error is CancellationError) { nextError = true }
            }
        }
    }
}

@MainActor
private struct PlayerDiagnosticsOverlay: View {
    let direct: Bool
    let status: String
    @ObservedObject var clock: PlaybackClock

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(direct ? "QUALIFICATION | VLCKit direct" : "QUALIFICATION | AVKit only")
                .font(.caption.bold())
            Text(status).font(.caption)
            Text("\(PlaybackSession.clock(clock.position)) / \(PlaybackSession.clock(clock.duration))")
                .font(.caption.monospacedDigit())
        }
        .padding(16)
        .background(Color.black.opacity(0.7))
        .padding(40)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

@MainActor
private struct DirectTransportProgressView: View {
    @ObservedObject var clock: PlaybackClock

    var body: some View {
        if clock.duration > 0 {
            HStack(spacing: 16) {
                Text(PlaybackSession.clock(clock.position))
                // The rest of a ProgressView is almost black here, and films often are as well.
                Capsule().fill(.white.opacity(0.28))
                    .overlay(alignment: .leading) {
                        GeometryReader { bar in
                            Capsule().fill(PlayerLook.meter)
                                .frame(width: bar.size.width * min(1, max(0, clock.position / clock.duration)))
                        }
                    }
                    .frame(height: 8)
                    .accessibilityElement()
                    .accessibilityLabel("Playback progress")
                    .accessibilityValue("\(Int((min(1, max(0, clock.position / clock.duration)) * 100).rounded())) percent")
                Text(PlaybackSession.clock(clock.duration))
            }
            .font(.system(size: 25, weight: .medium).monospacedDigit())
            .foregroundStyle(.white.opacity(0.86))
        }
    }
}

@MainActor
private struct DirectPlayerControls: View {
    @ObservedObject var session: PlaybackSession
    let engine: VLCPlayerEngine
    let next: (() -> Void)?
    let openingNext: Bool
    let mediaInformation: LiveMediaInformation?
    /// "Next episode" stands over the film and needs the place of the controls.
    let covered: Bool
    let dismiss: () -> Void

    @State private var showingControls = true
    @State private var presses = 0
    @State private var selector: TrackKind?
    @State private var showsMediaInformation = false
    @State private var returnFocus: Control = .play
    @FocusState private var controlFocus: Control?
    @FocusState private var trackFocus: TrackRow?

    private enum Control: String, Hashable {
        case back, play, forward, audio, subtitles, info, infoDone, next, hide, show
    }

    private enum TrackRow: Hashable {
        case done, off, track(String)
    }

    /// Every change here means that someone uses the controls, and they stay a while longer.
    private struct Use: Equatable {
        let focus: Control?
        let playing: Bool
        let presses: Int
    }

    var body: some View {
        ZStack {
            VLCPlayerView(engine: engine)
                .ignoresSafeArea()
                .accessibilityHidden(true)

            if showsMediaInformation {
                VStack(alignment: .leading, spacing: 30) {
                    Text("Media Info").font(.title3.bold())
                    MediaInformationPanel(info: mediaInformation, tracks: engine.mediaTracks)
                    control(.infoDone, "Done", icon: "checkmark", width: 140, caption: true) {
                        closeMediaInformation()
                    }
                }
                .padding(44)
                .foregroundStyle(.white)
                .background(PlayerLook.panel, in: .rect(cornerRadius: 32))
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Color.black.opacity(0.55).ignoresSafeArea())
                .defaultFocus($controlFocus, .infoDone)
            } else if let selector {
                trackSelector(selector)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(Color.black.opacity(0.55).ignoresSafeArea())
            } else if covered {
                EmptyView()
            } else if showingControls {
                transport
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
                    .background {
                        LinearGradient(colors: [.clear, .black.opacity(0.88)],
                                       startPoint: .center, endPoint: .bottom)
                            .ignoresSafeArea()
                    }
                    .defaultFocus($controlFocus, returnFocus)
                    .task {
                        await Task.yield()
                        guard !Task.isCancelled else { return }
                        controlFocus = returnFocus
                    }
                    .task(id: Use(focus: controlFocus, playing: session.isDirectPlaybackRequested, presses: presses)) {
                        // VoiceOver and Switch Control read at their own pace.
                        guard session.isDirectPlaybackRequested, !UIAccessibility.isVoiceOverRunning,
                              !UIAccessibility.isSwitchControlRunning else { return }
                        // A file that is still opening has no picture to make room for.
                        while session.duration <= 0, !Task.isCancelled { try? await Task.sleep(for: .milliseconds(250)) }
                        try? await Task.sleep(for: PlaybackSession.controlsStay)
                        guard !Task.isCancelled else { return }
                        showingControls = false
                    }
            } else {
                // Nothing stands on the film. This takes the focus, so that any press or swipe
                // brings the controls back.
                Button(action: showControls) {
                    Color.clear.contentShape(.rect)
                }
                .buttonStyle(PlayerFilmStyle())
                .focusEffectDisabled()
                .focused($controlFocus, equals: .show)
                .onMoveCommand { _ in showControls() }
                .ignoresSafeArea()
                .defaultFocus($controlFocus, .show)
                .task {
                    await Task.yield()
                    guard !Task.isCancelled else { return }
                    controlFocus = .show
                }
                .accessibilityLabel("Show Controls")
                .accessibilityIdentifier("direct.control.show")
            }
        }
        .onPlayPauseCommand {
            session.togglePlayPause()
            showControls()
        }
        .onChange(of: session.isDirectPlaybackRequested) { _, playing in
            // A film that stops by itself must not leave a still picture without a word.
            if !playing { showControls() }
        }
        .onExitCommand(perform: goBack)
    }

    private func showControls() {
        presses += 1
        guard !showingControls else { return }
        returnFocus = .play
        showingControls = true
    }

    private var transport: some View {
        VStack(alignment: .leading, spacing: 30) {
            DirectTransportProgressView(clock: session.clock)

            HStack(spacing: 14) {
                control(.back, "Back 10 seconds", icon: "gobackward.10", width: 70) {
                    session.skip(by: -10)
                }
                control(.play, session.isDirectPlaybackRequested ? "Pause" : "Play",
                        icon: session.isDirectPlaybackRequested ? "pause.fill" : "play.fill", width: 76) {
                    session.togglePlayPause()
                }
                control(.forward, "Forward 10 seconds", icon: "goforward.10", width: 70) {
                    session.skip(by: 10)
                }
                Spacer().frame(width: 16)
                control(.audio, "Audio", icon: "waveform", width: 132, caption: true) {
                    openSelector(.audio, from: .audio)
                }
                .disabled(!session.directTracks.contains { $0.kind == .audio })
                control(.subtitles, "Subtitles", icon: "captions.bubble", width: 158, caption: true) {
                    openSelector(.subtitle, from: .subtitles)
                }
                control(.info, "Media Info", icon: "info.circle", width: 70) {
                    returnFocus = .info
                    showsMediaInformation = true
                }
                if let next {
                    control(.next, "Next Episode", icon: "forward.end.fill", width: 70, action: next)
                        .disabled(openingNext)
                }
                control(.hide, "Hide Controls", icon: "chevron.down", width: 70) {
                    showingControls = false
                }
            }
        }
    }

    private func control(
        _ item: Control, _ label: String, icon: String, width: CGFloat,
        caption: Bool = false, action: @escaping () -> Void
    ) -> some View {
        Button {
            presses += 1
            action()
        } label: {
            HStack(spacing: 8) {
                Image(systemName: icon).font(.system(size: caption ? 24 : 30, weight: .semibold))
                if caption {
                    Text(label).font(.system(size: 23, weight: .semibold))
                        .lineLimit(1)
                }
            }
            .frame(width: width, height: 66)
        }
        .buttonStyle(PlayerControlStyle(focused: controlFocus == item))
        .focused($controlFocus, equals: item)
        .accessibilityLabel(label)
        .accessibilityIdentifier("direct.control." + item.rawValue)
    }

    private func trackSelector(_ kind: TrackKind) -> some View {
        let tracks = session.directTracks.filter { $0.kind == kind }
        let selected = engine.selectedTrackID(kind: kind)
        // The list begins at the track that plays.
        let initialFocus: TrackRow = tracks.first { $0.id == selected }.map { .track($0.id) }
            ?? (kind == .subtitle ? .off : tracks.first.map { .track($0.id) } ?? .done)

        return VStack(alignment: .leading, spacing: 18) {
            HStack {
                Text(kind == .subtitle ? "Subtitles" : "Audio")
                    .font(.title3.bold())
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                Button(action: closeSelector) {
                    Text("Done").font(.system(size: 25, weight: .semibold)).frame(width: 120, height: 56)
                }
                    .buttonStyle(PlayerControlStyle(focused: trackFocus == .done))
                    .focused($trackFocus, equals: .done)
                    .accessibilityIdentifier("direct.track.done")
            }
            ScrollView {
                VStack(spacing: 4) {
                    if kind == .subtitle {
                        trackRow(.off, title: "Off", active: selected == nil, kind: kind, id: nil)
                    }
                    ForEach(Array(tracks.enumerated()), id: \.element.id) { index, track in
                        let name = track.name?.trimmingCharacters(in: .whitespacesAndNewlines)
                        let title = name.flatMap { $0.isEmpty ? nil : $0 }
                            ?? track.language ?? "Track \(index + 1)"
                        trackRow(.track(track.id), title: title, active: selected == track.id,
                                 kind: kind, id: track.id)
                    }
                }
                .padding(3)
            }
            .frame(height: 440)
        }
        .foregroundStyle(.white)
        .padding(40)
        .frame(width: 820)
        .background(PlayerLook.panel, in: .rect(cornerRadius: 32))
        .accessibilityIdentifier("direct.track.selector")
        .defaultFocus($trackFocus, initialFocus)
        .task(id: kind) {
            await Task.yield()
            guard !Task.isCancelled else { return }
            trackFocus = initialFocus
        }
    }

    private func trackRow(
        _ row: TrackRow, title: String, active: Bool, kind: TrackKind, id: String?
    ) -> some View {
        Button {
            if session.selectTrack(kind: kind, id: id) { closeSelector() }
        } label: {
            HStack(alignment: .firstTextBaseline, spacing: 16) {
                Text(title)
                    .font(.system(size: 29, weight: .medium))
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Image(systemName: "checkmark")
                    .font(.system(size: 26, weight: .bold))
                    .opacity(active ? 1 : 0)
                    .frame(width: 34)
                    .accessibilityHidden(true)
            }
            .padding(.horizontal, 24)
            .padding(.vertical, 16)
            .frame(minHeight: 72)
        }
        .buttonStyle(PlayerControlStyle(focused: trackFocus == row, row: true))
        .focused($trackFocus, equals: row)
        .accessibilityAddTraits(active ? .isSelected : [])
        .accessibilityIdentifier(id.map { "direct.track.\(kind.rawValue).\($0)" } ?? "direct.track.off")
    }

    private func openSelector(_ kind: TrackKind, from button: Control) {
        returnFocus = button
        trackFocus = nil
        selector = kind
    }

    private func closeSelector() {
        trackFocus = nil
        selector = nil
    }

    private func goBack() {
        if showsMediaInformation {
            closeMediaInformation()
        } else if selector != nil {
            closeSelector()
        } else if showingControls {
            showingControls = false
        } else {
            dismiss()
        }
    }

    private func closeMediaInformation() {
        showsMediaInformation = false
        returnFocus = .info
    }
}

private struct MediaInformationPanel: View {
    let info: LiveMediaInformation?
    var tracks = DirectMediaTracks()

    private var rows: [(String, String)] {
        var values: [(String, String)] = []
        if let width = info?.width ?? tracks.width, let height = info?.height ?? tracks.height,
           (1...16384).contains(width), (1...16384).contains(height) {
            values.append(("Resolution", "\(width) × \(height)"))
        }
        if let video = info?.videoCodec ?? tracks.video { values.append(("Video", codecName(video))) }
        let audio = info?.audioCodecs ?? []
        var seen: Set<String> = []
        let unique = (audio.isEmpty ? tracks.audio : audio).map(codecName)
            .filter { !$0.isEmpty && seen.insert($0).inserted }
        if !unique.isEmpty { values.append(("Audio", unique.joined(separator: ", "))) }
        if let container = info?.container {
            values.append(("Container", container.lowercased() == "matroska" ? "MKV" : container.uppercased()))
        }
        if let bytes = info?.fileBytes {
            values.append(("File size", ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)))
        }
        return values
    }

    var body: some View {
        let items = rows
        if items.isEmpty {
            Text("File information is unavailable.").font(.callout)
        } else {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(items, id: \.0) { item in
                    HStack(alignment: .firstTextBaseline, spacing: 24) {
                        Text(item.0).foregroundStyle(.secondary)
                            .frame(width: 176, alignment: .leading)
                        Text(item.1).fontWeight(.medium)
                    }.accessibilityElement(children: .combine)
                }
            }.font(.callout)
        }
    }

    private func codecName(_ value: String) -> String {
        switch value.lowercased().split(separator: ".").first.map(String.init) {
        case "hevc", "h265", "hvc1", "hev1": "HEVC (H.265)"
        case "h264", "avc1", "avc3": "H.264"
        case "av1", "av01": "AV1"
        case "vp9", "vp09": "VP9"
        case "aac", "mp4a": "AAC"
        case "ac3", "ac-3", "a52": "Dolby Digital"
        case "eac3", "ec-3", "eac-3": "Dolby Digital Plus"
        case "dca", "dts", "dtsc", "dtsh": "DTS"
        case "truehd", "mlp": "Dolby TrueHD"
        default: value.uppercased()
        }
    }
}

/// The app's colours, here because this file is also built without the app's own design file.
private enum PlayerLook {
    static let panel = Color(.sRGB, red: 0x1D / 255, green: 0x1C / 255, blue: 0x25 / 255)
    static let focus = Color(.sRGB, red: 0xC6 / 255, green: 0xB6 / 255, blue: 0xFD / 255)
    static let onFocus = Color(.sRGB, red: 0x15 / 255, green: 0x10 / 255, blue: 0x1F / 255)
    static let meter = Color(.sRGB, red: 0xA2 / 255, green: 0x87 / 255, blue: 0xFE / 255)
}

/// The film itself: in focus, without any sign of it.
private struct PlayerFilmStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View { configuration.label }
}

private struct PlayerControlStyle: ButtonStyle {
    @Environment(\.isEnabled) private var isEnabled
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    let focused: Bool
    /// A line in a list stays plain until it has the focus.
    var row = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .foregroundStyle(focused ? PlayerLook.onFocus : .white)
            .padding(3)
            .background(focused ? PlayerLook.focus : .white.opacity(row ? 0 : 0.14), in: .rect(cornerRadius: 14))
            .scaleEffect(focused && !row && !reduceMotion ? 1.05 : 1)
            .animation(reduceMotion ? nil : .spring(duration: 0.26, bounce: 0), value: focused)
            .opacity(isEnabled ? (configuration.isPressed ? 0.8 : 1) : 0.42)
    }
}

@MainActor
struct NativePlayer: UIViewControllerRepresentable {
    @ObservedObject var session: PlaybackSession
    let nextAction: (() -> Void)?
    let openingNext: Bool
    let mediaInformation: LiveMediaInformation?
    let dismiss: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(dismiss: dismiss) }

    func makeUIViewController(context: Context) -> AVPlayerViewController {
        let controller = AVPlayerViewController()
        controller.delegate = context.coordinator
        controller.showsPlaybackControls = true
        controller.allowsPictureInPicturePlayback = false
        controller.appliesPreferredDisplayCriteriaAutomatically = true
        updateUIViewController(controller, context: context)
        return controller
    }

    func updateUIViewController(_ controller: AVPlayerViewController, context: Context) {
        if controller.player !== session.player { controller.player = session.player }
        context.coordinator.observe(clock: session.clock, session: session, on: controller)
        let nearEnd = PlaybackSession.shouldSuggestNext(position: session.position, duration: session.duration)
        context.coordinator.updateNext(on: controller, action: nextAction, opening: openingNext)
        context.coordinator.updateContext(on: controller, session: session, nearEnd: nearEnd)
        context.coordinator.updateSubtitleItem(on: controller)
        context.coordinator.updateMediaInformation(mediaInformation, on: controller)
    }

    static func dismantleUIViewController(_ controller: AVPlayerViewController, coordinator: Coordinator) {
        coordinator.cancelSubtitleDiscovery()
        coordinator.cancelClockObservation()
        controller.player?.pause()
        controller.player = nil
        controller.delegate = nil
    }

    @MainActor
    final class Coordinator: NSObject, AVPlayerViewControllerDelegate {
        let dismiss: () -> Void
        private var nextAction: (() -> Void)?
        private var transportState: NextControl = .hidden
        private var contextState: ContextControl = .hidden
        private weak var contextPlayer: AVPlayer?
        private weak var subtitleItem: AVPlayerItem?
        private var subtitleDiscovery: Task<Void, Never>?
        private var subtitlePositions: [SubtitlePosition: AVTextStyleRule] = [:]
        private var originalTextStyleRules: [AVTextStyleRule]?
        private var subtitlePosition = SubtitlePosition.saved
        private var mediaInformation: LiveMediaInformation?
        private var clockCancellable: AnyCancellable?
        private weak var observedClock: PlaybackClock?
        private weak var observedController: AVPlayerViewController?

        func observe(clock: PlaybackClock, session: PlaybackSession, on controller: AVPlayerViewController) {
            guard observedClock !== clock || observedController !== controller else { return }
            observedClock = clock
            observedController = controller
            clockCancellable = clock.$position
                .receive(on: RunLoop.main)
                .sink { [weak self, weak controller, weak session] pos in
                    guard let self, let controller, let session else { return }
                    let nearEnd = PlaybackSession.shouldSuggestNext(position: pos, duration: clock.duration)
                    self.updateContext(on: controller, session: session, nearEnd: nearEnd)
                }
        }

        func cancelClockObservation() {
            clockCancellable?.cancel()
            clockCancellable = nil
            observedClock = nil
            observedController = nil
        }

        func updateMediaInformation(_ info: LiveMediaInformation?, on controller: AVPlayerViewController) {
            guard info != mediaInformation else { return }
            mediaInformation = info
            guard let info else {
                controller.customInfoViewControllers = []
                return
            }
            let panel = UIHostingController(rootView: MediaInformationPanel(info: info))
            panel.title = "Media Info"
            panel.preferredContentSize = CGSize(width: 840, height: 245)
            controller.customInfoViewControllers = [panel]
        }

        private enum NextControl { case hidden, opening, available }
        private enum ContextControl: Equatable { case hidden, next, intro(LiveIntro) }

        private enum SubtitlePosition: String, CaseIterable {
            case system, top, topLower, bottomHigher, bottom

            static var saved: Self {
                UserDefaults.standard.string(forKey: preferenceKey).flatMap(Self.init(rawValue:)) ?? .system
            }

            private static let preferenceKey = "omakase.tv.subtitle-position"

            var title: String {
                switch self {
                case .system: "System Default"
                case .top: "Top"
                case .topLower: "Top (Lower)"
                case .bottomHigher: "Bottom (Higher)"
                case .bottom: "Bottom"
                }
            }

            var styleRule: AVTextStyleRule? {
                let percentage: Double
                switch self {
                case .system: return nil
                case .top: percentage = 10
                case .topLower: percentage = 16
                case .bottomHigher: percentage = 84
                case .bottom: percentage = 90
                }
                return AVTextStyleRule(textMarkupAttributes: [
                    kCMTextMarkupAttribute_OrthogonalLinePositionPercentageRelativeToWritingDirection as String:
                        NSNumber(value: percentage),
                ])
            }

            func save() { UserDefaults.standard.set(rawValue, forKey: Self.preferenceKey) }
        }

        init(dismiss: @escaping () -> Void) { self.dismiss = dismiss }

        func updateNext(on controller: AVPlayerViewController, action: (() -> Void)?, opening: Bool) {
            nextAction = action
            let transport: NextControl = action == nil ? .hidden : opening ? .opening : .available
            if transport != transportState {
                transportState = transport
                updateTransport(on: controller)
            }
        }

        func updateContext(on controller: AVPlayerViewController, session: PlaybackSession, nearEnd: Bool) {
            let player = controller.player
            let context: ContextControl
            if let marker = session.intro, player != nil, marker.end < session.duration,
               marker.contains(session.position) {
                context = .intro(marker)
            } else {
                context = transportState == .available && nearEnd ? .next : .hidden
            }
            guard context != contextState || player !== contextPlayer else { return }
            contextState = context
            contextPlayer = player
            switch context {
            case .hidden: controller.contextualActions = []
            case .next: controller.contextualActions = [nextButton()]
            case .intro(let marker):
                let skip = UIAction(title: "Skip Intro", image: UIImage(systemName: "forward.end.fill")) {
                    [weak session, weak player] _ in
                    guard let player else { return }
                    session?.skipIntro(marker, on: player)
                }
                controller.contextualActions = [skip]
            }
        }

        func updateSubtitleItem(on controller: AVPlayerViewController) {
            let item = controller.player?.currentItem
            guard item !== subtitleItem else { return }
            cancelSubtitleDiscovery()
            subtitleItem = item
            if !subtitlePositions.isEmpty {
                subtitlePositions = [:]
                originalTextStyleRules = nil
                updateTransport(on: controller)
            }
            guard let item else { return }

            subtitleDiscovery = Task { [weak self, weak controller] in
                guard let group = try? await item.asset.loadMediaSelectionGroup(for: .legible),
                      !Task.isCancelled, let self, let controller, controller.player?.currentItem === item
                else { return }
                let isHLS = (item.asset as? AVURLAsset)?.url.pathExtension.lowercased() == "m3u8"
                let containsWebVTT = group.options.contains { option in
                    option.mediaSubTypes.contains { $0.uint32Value == kCMSubtitleFormatType_WebVTT }
                        || (isHLS && option.mediaType == .subtitle && option.mediaSubTypes.isEmpty)
                }
                guard containsWebVTT else { return }
                self.originalTextStyleRules = item.textStyleRules
                for position in SubtitlePosition.allCases {
                    self.subtitlePositions[position] = position.styleRule
                }
                self.applySubtitlePosition(to: item)
                self.updateTransport(on: controller)
            }
        }

        func cancelSubtitleDiscovery() {
            subtitleDiscovery?.cancel()
            subtitleDiscovery = nil
        }

        private func applySubtitlePosition(to item: AVPlayerItem) {
            if let rule = subtitlePositions[subtitlePosition] {
                item.textStyleRules = (originalTextStyleRules ?? []) + [rule]
            } else {
                item.textStyleRules = originalTextStyleRules
            }
        }

        private func updateTransport(on controller: AVPlayerViewController) {
            var items: [UIMenuElement] = []
            if transportState != .hidden {
                items.append(nextButton(disabled: transportState == .opening))
            }
            if !subtitlePositions.isEmpty {
                let choices = SubtitlePosition.allCases.compactMap { position -> UIAction? in
                    guard position == .system || subtitlePositions[position] != nil else { return nil }
                    return UIAction(title: position.title, state: position == subtitlePosition ? .on : .off) {
                        [weak self, weak controller] _ in
                        guard let self, let controller, let item = self.subtitleItem,
                              controller.player?.currentItem === item else { return }
                        self.subtitlePosition = position
                        position.save()
                        self.applySubtitlePosition(to: item)
                        self.updateTransport(on: controller)
                    }
                }
                items.append(UIMenu(title: "Subtitle Position", image: UIImage(systemName: "arrow.up.and.down"),
                                    options: .singleSelection, children: choices))
            }
            controller.transportBarCustomMenuItems = items
        }

        private func nextButton(disabled: Bool = false) -> UIAction {
            UIAction(title: "Next Episode", image: UIImage(systemName: "forward.end.fill"),
                     attributes: disabled ? .disabled : []) { [weak self] _ in
                self?.nextAction?()
            }
        }

        func playerViewControllerShouldDismiss(_ playerViewController: AVPlayerViewController) -> Bool {
            dismiss()
            return false // SwiftUI owns the presentation; leave transport/track controls to AVKit.
        }
    }
}
