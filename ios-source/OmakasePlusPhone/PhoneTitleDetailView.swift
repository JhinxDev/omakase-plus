import QualificationCore
import SwiftUI

struct PhoneTitleDetailView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient
    let kind: LiveLibraryKind
    let entry: LiveLibraryEntry

    @State private var episodePage: LiveLibraryPage?
    @State private var episodes: [LiveLibraryEntry] = []
    @State private var selectedSeason: Int?
    @State private var loading = false
    @State private var errorMessage: String?
    @State private var showTrackSheet = false
    @State private var trackedStatus: String?
    @State private var trackedRating: Double?
    @State private var trackedProgress: Int?
    @State private var trackFeedback: String?
    @State private var showFullSynopsis = false
    @State private var playHapticCount = 0

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                headerBanner
                summaryBlock
                if kind != .movie {
                    episodesBlock
                }
            }
            .padding(.bottom, 28)
        }
        .phoneSoftTopScrollEdge()
        .background(Color.appBackground.ignoresSafeArea())
        .foregroundStyle(Color.appText)
        .navigationTitle(entry.title)
        .toolbarTitleDisplayMode(.inline)
        .sheet(isPresented: $showTrackSheet) {
            PhoneTrackSheet(
                store: store,
                client: client,
                kind: kind.rawValue,
                mediaID: entry.mediaIdentifier,
                imdbID: kind == .movie ? entry.id : nil,
                title: entry.title,
                initialStatus: trackedStatus ?? entry.watchStatus,
                initialProgress: trackedProgress ?? entry.progressEpisodes,
                episodeTotal: entry.episodeTotal,
                initialRating: trackedRating ?? entry.rating,
                allowDismiss: false
            ) { result in
                trackedStatus = result.watchStatus
                if let prog = result.progress { trackedProgress = prog }
                if let sc = result.score { trackedRating = sc }
                trackFeedback = result.detail
            }
        }
        .task {
            if kind != .movie {
                await loadEpisodes(season: nil)
            }
        }
        .onAppear {
            if kind != .movie, store.consumePlaybackRefresh(for: "detail") {
                Task { await loadEpisodes(season: selectedSeason) }
            }
        }
        .onChange(of: store.playbackRefreshToken) { _, _ in
            if kind != .movie {
                _ = store.consumePlaybackRefresh(for: "detail")
                Task { await loadEpisodes(season: selectedSeason) }
            }
        }
        .sensoryFeedback(.impact(flexibility: .soft), trigger: playHapticCount)
    }

    private var headerBanner: some View {
        ZStack(alignment: .bottomLeading) {
            PhoneArtworkView(
                cacheKey: "detail-banner:\(kind.rawValue):\(entry.id)",
                source: .entry(client, entry, true),
                maxPixelSize: 1200
            )
            .frame(minHeight: 256)
            .frame(maxWidth: .infinity)
            .overlay(
                LinearGradient(
                    stops: [
                        .init(color: Color.appBackground.opacity(0.35), location: 0.0),
                        .init(color: Color.clear, location: 0.3),
                        .init(color: Color.appBackground.opacity(0.7), location: 0.72),
                        .init(color: Color.appBackground, location: 1.0),
                    ],
                    startPoint: .top,
                    endPoint: .bottom
                )
            )

            VStack(alignment: .leading, spacing: 8) {
                Text(entry.title)
                    .font(.title2.bold())
                if !entry.note.isEmpty {
                    Text(entry.note)
                        .font(.subheadline)
                        .foregroundStyle(Color.appMuted)
                }
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 10) {
                        headerActionButtons
                    }
                    VStack(alignment: .leading, spacing: 10) {
                        headerActionButtons
                    }
                }
            }
            .padding(16)
        }
        .frame(maxWidth: .infinity, alignment: .bottomLeading)
        .clipped()
    }

    @ViewBuilder
    private var headerActionButtons: some View {
        if let primaryTarget = playableHeroTarget {
            Button {
                playHapticCount += 1
                Task { await store.play(primaryTarget.entry, featured: primaryTarget.featured) }
            } label: {
                Label(
                    entry.progress ?? 0 > 0 ? "Resume" : "Play",
                    systemImage: "play.fill"
                )
                .font(.subheadline.weight(.semibold))
                .fixedSize(horizontal: true, vertical: false)
                .padding(.horizontal, 14)
                .padding(.vertical, 8)
            }
            .buttonStyle(.borderedProminent)
            .tint(Color.appAccent)
            .foregroundStyle(Color.appBackground)
            .disabled(store.openingPlayback)
        } else if let unavailable = entry.unavailableLabel {
            Text(unavailable)
                .font(.caption.weight(.medium))
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(Color.appSurface, in: Capsule())
                .foregroundStyle(Color.appMuted)
        }

        if kind != .cloud && store.selectedLibrary == nil && (entry.mediaIdentifier != nil || kind == .movie) {
            Button {
                showTrackSheet = true
            } label: {
                Label("Track & rate", systemImage: "checklist")
                    .font(.subheadline.weight(.semibold))
                    .fixedSize(horizontal: true, vertical: false)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
            }
            .buttonStyle(.bordered)
            .tint(Color.appAccent)
            .accessibilityIdentifier("phone.title.track")
        }
    }

    private var playableHeroTarget: (entry: LiveLibraryEntry, featured: Bool)? {
        if entry.featuredPath != nil {
            return (entry, true)
        }
        if entry.watchPath != nil {
            return (entry, false)
        }
        if let featured = episodePage?.featured, featured.watchPath != nil {
            return (featured, false)
        }
        if let first = episodes.first(where: { $0.watchPath != nil }) {
            return (first, false)
        }
        return nil
    }

    @ViewBuilder
    private var summaryBlock: some View {
        let synopsis = episodePage?.titleSummary ?? entry.summary
        let meta = metadataLine
        if let trackFeedback {
            Text(trackFeedback)
                .font(.footnote)
                .foregroundStyle(Color.appAccent)
                .padding(.horizontal, 16)
        }
        if !meta.isEmpty || (entry.genres?.isEmpty == false) || (synopsis?.isEmpty == false) {
            VStack(alignment: .leading, spacing: 10) {
                if !meta.isEmpty {
                    Text(meta.joined(separator: " · "))
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(Color.appAccent)
                }
                if let genres = entry.genres, !genres.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            ForEach(genres, id: \.self) { genre in
                                Text(genre)
                                    .font(.caption2.weight(.semibold))
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 4)
                                    .background(Color.appSurface, in: Capsule())
                                    .overlay(Capsule().strokeBorder(Color.appKeyline, lineWidth: 1))
                                    .foregroundStyle(Color.appMuted)
                            }
                        }
                    }
                }
                if let synopsis, !synopsis.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(synopsis)
                            .font(.subheadline)
                            .foregroundStyle(Color.appMuted)
                            .lineLimit(showFullSynopsis ? nil : 4)
                        if synopsis.count > 160 {
                            Button(showFullSynopsis ? "Show less" : "Read more") {
                                showFullSynopsis.toggle()
                            }
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(Color.appAccent)
                        }
                    }
                }
            }
            .padding(.horizontal, 16)
        }
    }

    private var metadataLine: [String] {
        var items: [String] = []
        if let year = entry.year {
            items.append(String(year))
        }
        let status = trackedStatus ?? entry.watchStatus
        if let status, !status.isEmpty, status != "unwatched", status != "unknown" {
            items.append(status.capitalized)
        }
        if let effectiveRating = trackedRating ?? entry.rating {
            items.append(String(format: "%.1f / 10", effectiveRating))
        }
        if let prog = trackedProgress ?? entry.progressEpisodes,
           let total = entry.episodeTotal, total > 0 {
            items.append("\(prog) / \(total) ep")
        }
        return items
    }

    private var episodesBlock: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Episodes")
                    .font(.headline)
                Spacer()
                if let seasons = episodePage?.availability?.seasons, seasons.count > 1 {
                    Menu {
                        ForEach(seasons, id: \.self) { season in
                            Button("Season \(season)") {
                                selectedSeason = season
                                Task { await loadEpisodes(season: season) }
                            }
                        }
                    } label: {
                        Label("Season \(selectedSeason ?? seasons.first ?? 1)", systemImage: "chevron.down")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(Color.appAccent)
                    }
                }
            }
            .padding(.horizontal, 16)

            if let errorMessage {
                Text(errorMessage)
                    .font(.subheadline)
                    .foregroundStyle(Color.appWarning)
                    .padding(.horizontal, 16)
            }

            if loading && episodes.isEmpty {
                ProgressView("Loading episodes…")
                    .tint(Color.appAccent)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 24)
            } else if episodes.isEmpty {
                ContentUnavailableView(
                    "No Episodes Available",
                    systemImage: "tv",
                    description: Text("Episodes will appear here once added to your library.")
                )
                .frame(maxWidth: .infinity, minHeight: 160)
            } else {
                LazyVStack(spacing: 10) {
                    ForEach(episodes) { episode in
                        episodeRow(episode)
                    }
                }
                .padding(.horizontal, 16)
            }
        }
    }

    private func episodeRow(_ episode: LiveLibraryEntry) -> some View {
        Button {
            guard episode.watchPath != nil else { return }
            playHapticCount += 1
            Task { await store.play(episode) }
        } label: {
            HStack(spacing: 12) {
                PhoneArtworkView(
                    cacheKey: "ep:\(episode.id):\(episode.episodeArtwork ?? "")",
                    source: .entry(client, episode, true),
                    fallbackIcon: "play.rectangle",
                    maxPixelSize: 480
                )
                .frame(width: 112, height: 64)
                .clipShape(RoundedRectangle(cornerRadius: 8))

                VStack(alignment: .leading, spacing: 4) {
                    Text(episode.episodeDisplayTitle)
                        .font(.subheadline.weight(.semibold))
                        .lineLimit(2)
                        .foregroundStyle(Color.appText)
                    HStack(spacing: 8) {
                        if !episode.note.isEmpty {
                            Text(episode.note)
                        }
                        if let duration = episode.durationLabel {
                            Text(duration)
                        }
                    }
                    .font(.caption)
                    .foregroundStyle(Color.appMuted)
                    .lineLimit(1)
                    if let pct = episode.progress, pct > 0 {
                        ProgressView(value: min(1, max(0, pct)))
                            .tint(Color.appAccent)
                    }
                }
                Spacer()
                if episode.watched == true {
                    Image(systemName: "checkmark.circle.fill")
                        .foregroundStyle(Color.appAccent)
                } else if episode.watchPath != nil {
                    Image(systemName: "play.circle.fill")
                        .font(.title3)
                        .foregroundStyle(Color.appAccent)
                } else {
                    Text(episode.unavailableLabel ?? "Unavailable")
                        .font(.caption2)
                        .foregroundStyle(Color.appMuted)
                }
            }
            .padding(10)
            .background(Color.appSurface, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.appKeyline, lineWidth: 1))
        }
        .buttonStyle(PhonePressButtonStyle())
        .accessibilityElement(children: .combine)
        .disabled(episode.watchPath == nil || store.openingPlayback)
    }

    private func loadEpisodes(season: Int?) async {
        loading = true
        errorMessage = nil
        defer { loading = false }
        do {
            let loaded = try await client.page(
                kind: kind,
                title: entry,
                offset: 0,
                season: season
            )
            episodePage = loaded
            episodes = loaded.items
            if selectedSeason == nil, let firstSeason = loaded.availability?.seasons?.first {
                selectedSeason = firstSeason
            }
            let epPrefetch = loaded.items.prefix(12).map { episode in
                (
                    key: "ep:\(episode.id):\(episode.episodeArtwork ?? "")",
                    maxPixelSize: 480,
                    source: PhoneArtworkSource.entry(client, episode, true)
                )
            }
            PhoneArtworkCache.shared.prefetch(epPrefetch)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch is CancellationError {
            return
        } catch {
            errorMessage = "Could not load episodes."
        }
    }
}
