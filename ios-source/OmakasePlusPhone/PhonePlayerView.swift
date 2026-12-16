import AVFoundation
import AVKit
import QualificationCore
import SwiftUI

struct PhonePlayerView: View {
    @Bindable var store: PhoneSessionStore
    let pass: LiveTestPass

    @State private var position: Double = 0
    @State private var duration: Double = 0
    @State private var seekRequest: Double?
    @State private var playbackError: String?
    @State private var reloadToken = 0
    @State private var openingNext = false
    @State private var showMediaInfo = false
    @State private var skipHapticCount = 0
    @State private var foregroundReturnedAt: Date?
    @Environment(\.scenePhase) private var scenePhase

    private var activeIntro: LiveIntro? {
        guard let intro = pass.intro, duration > 0, intro.end < duration, intro.contains(position) else {
            return nil
        }
        return intro
    }

    private var showNextEpisode: Bool {
        pass.nextWatchPath != nil && duration > 0 && position >= max(0, duration - 45)
    }

    var body: some View {
        ZStack(alignment: .bottomTrailing) {
            PhoneAVPlayerController(
                pass: pass,
                audioLanguage: store.audioLanguage,
                subtitlesAlways: store.subtitlesAlways,
                subtitleLanguage: store.subtitleLanguage,
                resumeWriter: store.resumeWriter,
                reloadToken: reloadToken,
                position: $position,
                duration: $duration,
                seekRequest: $seekRequest,
                playbackError: $playbackError,
                onDismiss: {
                    Task { await store.closePlayer() }
                }
            )
            .ignoresSafeArea()

            if let playbackError {
                VStack(spacing: 14) {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .font(.title2)
                        .foregroundStyle(Color.appWarning)
                    Text("Playback Unavailable")
                        .font(.headline)
                    Text(playbackError)
                        .font(.subheadline)
                        .foregroundStyle(Color.appMuted)
                        .multilineTextAlignment(.center)
                    HStack(spacing: 12) {
                        Button("Retry") {
                            self.playbackError = nil
                            Task {
                                _ = await store.refreshActivePass()
                                reloadToken += 1
                            }
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(Color.appAccent)
                        .foregroundStyle(Color.appBackground)

                        Button("Close", role: .cancel) {
                            Task { await store.closePlayer() }
                        }
                        .buttonStyle(.bordered)
                        .tint(Color.appText)
                    }
                }
                .padding(24)
                .frame(maxWidth: 340)
                .phoneGlassControl(in: RoundedRectangle(cornerRadius: 20), interactive: false)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Color.appBackground.opacity(0.72).ignoresSafeArea())
            }

            PhoneGlassGroup(spacing: 12) {
                VStack(alignment: .trailing, spacing: 12) {
                    if let intro = activeIntro {
                        Button {
                            skipHapticCount += 1
                            seekRequest = intro.end
                        } label: {
                            Label("Skip Intro", systemImage: "forward.end.fill")
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(.white)
                                .padding(.horizontal, 16)
                                .padding(.vertical, 10)
                                .phoneGlassControl(
                                    in: Capsule(),
                                    tint: Color.appAccent.opacity(0.35),
                                    interactive: true
                                )
                        }
                        .buttonStyle(PhonePressButtonStyle())
                        .accessibilityIdentifier("phone.player.skipIntro")
                    }
                    if showNextEpisode {
                        Button {
                            skipHapticCount += 1
                            openingNext = true
                            Task {
                                defer { openingNext = false }
                                try? await store.playNext()
                            }
                        } label: {
                            Label(openingNext ? "Opening Next…" : "Next Episode", systemImage: "forward.end.fill")
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(.white)
                                .padding(.horizontal, 16)
                                .padding(.vertical, 10)
                                .phoneGlassControl(
                                    in: Capsule(),
                                    tint: Color.appAccent.opacity(0.35),
                                    interactive: true
                                )
                        }
                        .buttonStyle(PhonePressButtonStyle())
                        .disabled(openingNext)
                        .accessibilityIdentifier("phone.player.nextEpisode")
                    }
                }
            }
            .padding(.trailing, 20)
            .padding(.bottom, 76)
        }
        .overlay(alignment: .topTrailing) {
            if let info = pass.mediaInformation, info.hasDetails {
                Button {
                    showMediaInfo = true
                } label: {
                    Image(systemName: "info.circle")
                        .font(.title3)
                        .frame(width: 44, height: 44)
                        .phoneGlassControl(in: Circle(), interactive: true)
                }
                .buttonStyle(PhonePressButtonStyle())
                .foregroundStyle(.white)
                .padding(.top, 14)
                .padding(.trailing, 18)
                .accessibilityLabel("Media Info")
                .accessibilityIdentifier("phone.player.mediaInfo")
            }
        }
        .sensoryFeedback(.impact(flexibility: .soft), trigger: skipHapticCount)
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                foregroundReturnedAt = Date()
            }
        }
        .onChange(of: playbackError) { _, newValue in
            guard newValue != nil else { return }
            let recentForeground = foregroundReturnedAt.map { Date().timeIntervalSince($0) < 15 } ?? false
            let passExpiring = pass.expiresAt.timeIntervalSinceNow <= BackgroundReturnPolicy.passExpiryBuffer
            guard recentForeground || passExpiring else { return }
            playbackError = nil
            Task { await store.closePlayer() }
        }
        .sheet(isPresented: $showMediaInfo) {
            if let info = pass.mediaInformation {
                NavigationStack {
                    List {
                        if let container = info.container {
                            LabeledContent("Container", value: container)
                        }
                        if let codec = info.videoCodec {
                            LabeledContent("Video", value: codec)
                        }
                        if !info.audioCodecs.isEmpty {
                            LabeledContent("Audio", value: info.audioCodecs.joined(separator: ", "))
                        }
                        if let width = info.width, let height = info.height {
                            LabeledContent("Resolution", value: "\(width) x \(height)")
                        }
                        if let bytes = info.fileBytes {
                            LabeledContent("File size", value: ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file))
                        }
                    }
                    .navigationTitle("Media Info")
                    .toolbarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .confirmationAction) {
                            Button("Done") { showMediaInfo = false }
                        }
                    }
                }
                .presentationDetents([.medium])
                .presentationDragIndicator(.visible)
            }
        }
    }
}

private struct PhoneAVPlayerController: UIViewControllerRepresentable {
    let pass: LiveTestPass
    let audioLanguage: String
    let subtitlesAlways: Bool
    let subtitleLanguage: String
    let resumeWriter: LiveResumeWriter?
    let reloadToken: Int
    @Binding var position: Double
    @Binding var duration: Double
    @Binding var seekRequest: Double?
    @Binding var playbackError: String?
    let onDismiss: () -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(
            position: $position,
            duration: $duration,
            playbackError: $playbackError,
            onDismiss: onDismiss
        )
    }

    func makeUIViewController(context: Context) -> AVPlayerViewController {
        try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .moviePlayback)
        try? AVAudioSession.sharedInstance().setActive(true)
        let controller = AVPlayerViewController()
        controller.allowsPictureInPicturePlayback = true
        controller.canStartPictureInPictureAutomaticallyFromInline = true
        let player = AVPlayer()
        player.automaticallyWaitsToMinimizeStalling = true
        player.allowsExternalPlayback = true
        controller.player = player
        context.coordinator.install(
            pass: pass,
            reloadToken: reloadToken,
            audioLanguage: audioLanguage,
            subtitlesAlways: subtitlesAlways,
            subtitleLanguage: subtitleLanguage,
            resumeWriter: resumeWriter,
            on: player
        )
        return controller
    }

    func updateUIViewController(_ controller: AVPlayerViewController, context: Context) {
        guard let player = controller.player else { return }
        if context.coordinator.installedMediaID != pass.mediaID || context.coordinator.installedReloadToken != reloadToken {
            context.coordinator.install(
                pass: pass,
                reloadToken: reloadToken,
                audioLanguage: audioLanguage,
                subtitlesAlways: subtitlesAlways,
                subtitleLanguage: subtitleLanguage,
                resumeWriter: resumeWriter,
                on: player
            )
        }
        if let target = seekRequest {
            Task { @MainActor in
                seekRequest = nil
                let seekTolerance = CMTime(seconds: 1, preferredTimescale: 600)
                _ = await player.seek(
                    to: CMTime(seconds: target, preferredTimescale: 600),
                    toleranceBefore: seekTolerance,
                    toleranceAfter: seekTolerance
                )
            }
        }
    }

    static func dismantleUIViewController(_ controller: AVPlayerViewController, coordinator: Coordinator) {
        coordinator.teardown(player: controller.player)
        controller.player?.pause()
        controller.player = nil
    }

    @MainActor
    final class Coordinator {
        private var position: Binding<Double>
        private var duration: Binding<Double>
        private var playbackError: Binding<String?>
        private let onDismiss: () -> Void
        private(set) var installedMediaID: String?
        private(set) var installedReloadToken = 0
        private var timeObserver: Any?
        private var statusObserver: NSKeyValueObservation?
        private var endObserver: NSObjectProtocol?
        private var secondaryAudioObserver: NSObjectProtocol?
        private var lastCheckpointAt: Date = .distantPast
        private var didDismiss = false

        init(
            position: Binding<Double>,
            duration: Binding<Double>,
            playbackError: Binding<String?>,
            onDismiss: @escaping () -> Void
        ) {
            self.position = position
            self.duration = duration
            self.playbackError = playbackError
            self.onDismiss = onDismiss
        }

        func install(
            pass: LiveTestPass,
            reloadToken: Int,
            audioLanguage: String,
            subtitlesAlways: Bool,
            subtitleLanguage: String,
            resumeWriter: LiveResumeWriter?,
            on player: AVPlayer
        ) {
            teardown(player: player)
            installedMediaID = pass.mediaID
            installedReloadToken = reloadToken
            didDismiss = false
            for cookie in pass.mediaCookies {
                HTTPCookieStorage.shared.setCookie(cookie)
            }
            let resumeAt = pass.position > 0 && pass.position < pass.duration - 5 ? pass.position : nil
            let mediaURL = pass.mediaURL(forResumeAt: resumeAt)
            let options: [String: Any]? = pass.mediaCookies.isEmpty ? nil : [AVURLAssetHTTPCookiesKey: pass.mediaCookies]
            let item = AVPlayerItem(asset: AVURLAsset(url: mediaURL, options: options))
            item.preferredForwardBufferDuration = 30
            item.externalMetadata = Self.makeExternalMetadata(for: pass)

            if let resumeAt, mediaURL.pathExtension.lowercased() == "m3u8" {
                item.seek(to: CMTime(seconds: resumeAt, preferredTimescale: 600),
                          toleranceBefore: .positiveInfinity, toleranceAfter: .positiveInfinity, completionHandler: nil)
            }

            player.replaceCurrentItem(with: item)
            statusObserver = item.observe(\.status, options: [.new]) { [weak self, weak player, weak item] observed, _ in
                guard let self, let player, let item else { return }
                if observed.status == .failed {
                    Task { @MainActor in
                        self.playbackError.wrappedValue = "Could not load this stream. Check your connection and try again."
                    }
                    return
                }
                guard observed.status == .readyToPlay else { return }
                Task { @MainActor in
                    self.playbackError.wrappedValue = nil
                    await self.applyTrackDefaults(
                        to: item,
                        audioLanguage: audioLanguage,
                        subtitlesAlways: subtitlesAlways,
                        subtitleLanguage: subtitleLanguage
                    )
                    if let resumeAt, mediaURL.pathExtension.lowercased() != "m3u8" {
                        _ = await player.seek(to: CMTime(seconds: resumeAt, preferredTimescale: 600))
                    }
                    player.play()
                }
            }

            timeObserver = player.addPeriodicTimeObserver(
                forInterval: CMTime(seconds: 1, preferredTimescale: 600),
                queue: .main
            ) { [weak self, weak item] time in
                guard let self else { return }
                let sec = time.seconds
                let total = item?.duration.seconds ?? pass.duration
                Task { @MainActor in
                    if sec.isFinite { self.position.wrappedValue = max(0, sec) }
                    if total.isFinite && total > 0 { self.duration.wrappedValue = total }
                    if sec.isFinite && Date().timeIntervalSince(self.lastCheckpointAt) >= 5 {
                        self.lastCheckpointAt = Date()
                        resumeWriter?.offer(max(0, sec))
                    }
                }
            }

            endObserver = NotificationCenter.default.addObserver(
                forName: .AVPlayerItemDidPlayToEndTime,
                object: item,
                queue: .main
            ) { [weak self] _ in
                Task { @MainActor in
                    guard let self, !self.didDismiss else { return }
                    let finishPos = max(pass.duration, self.duration.wrappedValue)
                    resumeWriter?.offer(finishPos)
                    self.didDismiss = true
                    self.onDismiss()
                }
            }

            secondaryAudioObserver = NotificationCenter.default.addObserver(
                forName: AVAudioSession.silenceSecondaryAudioHintNotification,
                object: AVAudioSession.sharedInstance(),
                queue: .main
            ) { [weak player] notification in
                guard let raw = notification.userInfo?[AVAudioSessionSilenceSecondaryAudioHintTypeKey] as? UInt,
                      let hint = AVAudioSession.SilenceSecondaryAudioHintType(rawValue: raw) else { return }
                Task { @MainActor in
                    if hint == .begin {
                        player?.pause()
                    }
                }
            }
        }

        func teardown(player: AVPlayer?) {
            if let timeObserver, let player {
                player.removeTimeObserver(timeObserver)
            }
            timeObserver = nil
            statusObserver?.invalidate()
            statusObserver = nil
            if let endObserver {
                NotificationCenter.default.removeObserver(endObserver)
            }
            endObserver = nil
            if let secondaryAudioObserver {
                NotificationCenter.default.removeObserver(secondaryAudioObserver)
            }
            secondaryAudioObserver = nil
        }

        private static func makeExternalMetadata(for pass: LiveTestPass) -> [AVMetadataItem] {
            var items: [AVMetadataItem] = []
            let titleItem = AVMutableMetadataItem()
            titleItem.identifier = .commonIdentifierTitle
            titleItem.value = pass.card.title as NSString
            titleItem.extendedLanguageTag = "und"
            items.append(titleItem)
            if let subtitle = pass.episodeName ?? pass.card.episodeTitle, !subtitle.isEmpty {
                let subtitleItem = AVMutableMetadataItem()
                subtitleItem.identifier = .commonIdentifierDescription
                subtitleItem.value = subtitle as NSString
                subtitleItem.extendedLanguageTag = "und"
                items.append(subtitleItem)
            }
            return items
        }

        private func applyTrackDefaults(
            to item: AVPlayerItem,
            audioLanguage: String,
            subtitlesAlways: Bool,
            subtitleLanguage: String
        ) async {
            if audioLanguage != "auto",
               let audioGroup = try? await item.asset.loadMediaSelectionGroup(for: .audible),
               let match = audioGroup.options.first(where: {
                   $0.extendedLanguageTag?.lowercased().hasPrefix(audioLanguage) == true
               }) {
                item.select(match, in: audioGroup)
            }
            if let subGroup = try? await item.asset.loadMediaSelectionGroup(for: .legible) {
                if subtitlesAlways {
                    let lang = subtitleLanguage == "auto" ? "en" : subtitleLanguage
                    if let match = subGroup.options.first(where: {
                        $0.extendedLanguageTag?.lowercased().hasPrefix(lang) == true
                    }) ?? subGroup.options.first {
                        item.select(match, in: subGroup)
                    }
                } else if subGroup.allowsEmptySelection {
                    item.select(nil, in: subGroup)
                }
            }
        }
    }
}
