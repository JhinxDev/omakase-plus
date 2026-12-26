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
    @State private var ended = false
    @State private var upNextSeconds = 8
    @State private var upNextCancelled = false
    @State private var autoRetriedForeground = false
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
                onEnded: {
                    if pass.nextWatchPath != nil {
                        upNextCancelled = false
                        upNextSeconds = 8
                        ended = true
                    } else {
                        Task { await store.closePlayer() }
                    }
                },
                onDismiss: {
                    Task { await store.closePlayer() }
                }
            )
            .ignoresSafeArea()

            if ended && !upNextCancelled && pass.nextWatchPath != nil {
                VStack(spacing: 14) {
                    Text("UP NEXT")
                        .font(.caption.weight(.semibold))
                        .tracking(2)
                        .foregroundStyle(Color.appAccent)
                    Text("Starting next episode in \(upNextSeconds)s")
                        .font(.headline)
                        .monospacedDigit()
                    HStack(spacing: 12) {
                        Button(openingNext ? "Opening…" : "Play Next Episode") {
                            upNextCancelled = true
                            ended = false
                            startNextEpisode()
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(Color.appAccent)
                        .foregroundStyle(Color.appBackground)
                        .disabled(openingNext)

                        Button("Close", role: .cancel) {
                            upNextCancelled = true
                            Task { await store.closePlayer() }
                        }
                        .buttonStyle(.bordered)
                        .tint(Color.appText)
                    }
                }
                .padding(24)
                .frame(maxWidth: 360)
                .phoneGlassControl(in: RoundedRectangle(cornerRadius: 20), interactive: false)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Color.appBackground.opacity(0.72).ignoresSafeArea())
                .task(id: ended && !upNextCancelled) {
                    while upNextSeconds > 0 {
                        do {
                            try await Task.sleep(for: .seconds(1))
                        } catch {
                            return
                        }
                        guard !Task.isCancelled, ended, !upNextCancelled else { return }
                        upNextSeconds -= 1
                    }
                    guard !Task.isCancelled, ended, !upNextCancelled else { return }
                    upNextCancelled = true
                    ended = false
                    startNextEpisode()
                }
            }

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
                    if showNextEpisode && !ended {
                        Button {
                            skipHapticCount += 1
                            startNextEpisode()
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
        .overlay(alignment: .top) {
            if store.resumeNotSaving {
                Text(LiveResumeWriter.troubleNotice)
                    .font(.footnote.weight(.semibold))
                    .multilineTextAlignment(.center)
                    .foregroundStyle(.white)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(Color.black.opacity(0.75), in: Capsule())
                    .padding(.horizontal, 18)
                    .padding(.top, 70)
                    .allowsHitTesting(false)
                    .accessibilityIdentifier("phone.player.resumeNotSaving")
            }
        }
        .sensoryFeedback(.impact(flexibility: .soft), trigger: skipHapticCount)
        .onChange(of: pass.mediaID) { _, _ in
            // The same view now plays another episode: nothing of the last one may carry over.
            position = 0
            duration = 0
            seekRequest = nil
            playbackError = nil
            ended = false
            upNextCancelled = false
            upNextSeconds = 8
            autoRetriedForeground = false
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .background {
                if position > 0 {
                    store.resumeWriter?.offer(position)
                }
                Task { await store.flushResumeForBackground() }
            } else if phase == .active {
                foregroundReturnedAt = Date()
            }
        }
        .onChange(of: playbackError) { _, newValue in
            guard newValue != nil else { return }
            let recentForeground = foregroundReturnedAt.map { Date().timeIntervalSince($0) < 15 } ?? false
            let passExpiring = pass.expiresAt.timeIntervalSinceNow <= BackgroundReturnPolicy.passExpiryBuffer
            guard (recentForeground || passExpiring), !autoRetriedForeground else { return }
            autoRetriedForeground = true
            playbackError = nil
            Task {
                if await store.refreshActivePass() {
                    reloadToken += 1
                } else {
                    await store.closePlayer()
                }
            }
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

    private func startNextEpisode() {
        guard !openingNext else { return }
        openingNext = true
        Task {
            defer { openingNext = false }
            try? await store.playNext()
        }
    }
}
