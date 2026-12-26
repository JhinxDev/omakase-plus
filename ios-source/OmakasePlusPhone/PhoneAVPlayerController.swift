import AVFoundation
import AVKit
import QualificationCore
import SwiftUI

struct PhoneAVPlayerController: UIViewControllerRepresentable {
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
    let onEnded: () -> Void
    let onDismiss: () -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(
            position: $position,
            duration: $duration,
            playbackError: $playbackError,
            onEnded: onEnded,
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
        // The controller outlives an episode, so these must follow the one now on show.
        context.coordinator.onEnded = onEnded
        context.coordinator.onDismiss = onDismiss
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
        var onEnded: () -> Void
        var onDismiss: () -> Void
        private(set) var installedMediaID: String?
        private(set) var installedReloadToken = 0
        private var timeObserver: Any?
        private var statusObserver: NSKeyValueObservation?
        private var endObserver: NSObjectProtocol?
        private var secondaryAudioObserver: NSObjectProtocol?
        private var lastCheckpointAt: Date = .distantPast
        private var didFinish = false

        init(
            position: Binding<Double>,
            duration: Binding<Double>,
            playbackError: Binding<String?>,
            onEnded: @escaping () -> Void,
            onDismiss: @escaping () -> Void
        ) {
            self.position = position
            self.duration = duration
            self.playbackError = playbackError
            self.onEnded = onEnded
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
            didFinish = false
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
                    guard let self, !self.didFinish else { return }
                    let finishPos = max(pass.duration, self.duration.wrappedValue)
                    resumeWriter?.offer(finishPos)
                    self.didFinish = true
                    self.onEnded()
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

        private static func option(for language: String,
                                   in group: AVMediaSelectionGroup) -> AVMediaSelectionOption? {
            let options = group.options
            let match = LanguageMatch.bestIndex(for: language, in: options.map {
                LanguageMatch.Option(tag: $0.extendedLanguageTag ?? $0.locale?.identifier,
                                     name: $0.displayName)
            })
            return match.map { options[$0] }
        }

        private func applyTrackDefaults(
            to item: AVPlayerItem,
            audioLanguage: String,
            subtitlesAlways: Bool,
            subtitleLanguage: String
        ) async {
            if audioLanguage != "auto",
               let audioGroup = try? await item.asset.loadMediaSelectionGroup(for: .audible),
               let match = Self.option(for: audioLanguage, in: audioGroup) {
                item.select(match, in: audioGroup)
            }
            if let subGroup = try? await item.asset.loadMediaSelectionGroup(for: .legible) {
                if subtitlesAlways {
                    let lang = subtitleLanguage == "auto" ? "en" : subtitleLanguage
                    if let match = Self.option(for: lang, in: subGroup) ?? subGroup.options.first {
                        item.select(match, in: subGroup)
                    }
                } else if subGroup.allowsEmptySelection {
                    item.select(nil, in: subGroup)
                }
            }
        }
    }
}
