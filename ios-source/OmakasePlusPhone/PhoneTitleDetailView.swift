import QualificationCore
import SwiftUI

struct PhoneTitleDetailView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient
    let kind: LiveLibraryKind
    let entry: LiveLibraryEntry

    @State private var episodePage: LiveLibraryPage?
    @State private var episodes: [LiveLibraryEntry] = []
    /// False while further pages are still to be read, or could not be read.
    @State private var hasAllEpisodes = false
    @State private var episodeLoad = 0
    @State private var selectedSeason: Int?
    @State private var loading = false
    @State private var errorMessage: String?
    @State private var showTrackSheet = false
    @State private var trackedStatus: String?
    @State private var trackedRating: Double?
    @State private var trackedProgress: Int?
    @State private var trackFeedback: String?
    @State private var showFullSynopsis = false
    @State private var showSeasonPicker = false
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
                lookUp: { [client, kind, entry] in try await client.currentEntry(kind: kind, like: entry) },
                allowDismiss: false
            ) { result in
                trackedStatus = result.watchStatus
                if let prog = result.progress { trackedProgress = prog }
                if let sc = result.score { trackedRating = sc }
                trackFeedback = result.detail
            }
        }
        .sheet(isPresented: $showSeasonPicker) {
            NavigationStack {
                List {
                    ForEach(availableSeasons) { season in
                        let isCurrent = season.seasonNumber == activeSeasonNumber
                        Button {
                            showSeasonPicker = false
                            guard selectedSeason != season.seasonNumber else { return }
                            selectedSeason = season.seasonNumber
                            Task { await loadEpisodes(season: season.seasonNumber) }
                        } label: {
                            HStack(spacing: 12) {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(season.displayName)
                                        .font(.body.weight(.semibold))
                                        .foregroundStyle(Color.appText)
                                    Text(seasonSummaryText(season))
                                        .font(.caption)
                                        .foregroundStyle(Color.appMuted)
                                }
                                Spacer()
                                if isCurrent {
                                    Image(systemName: "checkmark")
                                        .font(.body.weight(.semibold))
                                        .foregroundStyle(Color.appAccent)
                                }
                            }
                        }
                        .listRowBackground(Color.appSurface)
                    }
                }
                .scrollContentBackground(.hidden)
                .background(Color.appBackground.ignoresSafeArea())
                .navigationTitle("Seasons")
                .toolbarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Done") { showSeasonPicker = false }
                    }
                }
            }
            .presentationDetents([.medium, .large])
            .presentationDragIndicator(.visible)
        }
        .task {
            if kind != .movie {
                await loadEpisodes(season: nil)
            }
        }
        .onAppear {
            if kind != .movie, store.consumePlaybackRefresh(for: "detail") {
                Task { await loadEpisodes(season: selectedSeason, checkRollover: true) }
            }
        }
        .onChange(of: store.playbackRefreshToken) { _, _ in
            if kind != .movie {
                _ = store.consumePlaybackRefresh(for: "detail")
                Task { await loadEpisodes(season: selectedSeason, checkRollover: true) }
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
                    heroPlayLabel(for: primaryTarget),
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
        if kind != .movie, !episodes.isEmpty {
            if let next = LiveEpisodeList.unfinished(in: episodes) {
                return (next, false)
            }
            // Only the whole list can say that there is nothing left to watch.
            if hasAllEpisodes {
                if let featured = episodePage?.featured, featured.watchPath != nil {
                    return (featured, false)
                }
                if let first = episodes.first(where: { $0.watchPath != nil }) {
                    return (first, false)
                }
            }
        }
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

    private func heroPlayLabel(for target: (entry: LiveLibraryEntry, featured: Bool)) -> String {
        if kind != .movie, target.entry.id != entry.id {
            let resume = (target.entry.progress ?? 0) > 0 && target.entry.watched != true
            let note = target.entry.note.trimmingCharacters(in: .whitespacesAndNewlines)
            if !note.isEmpty {
                return "\(resume ? "Resume" : "Play") \(note)"
            }
            return resume ? "Resume" : "Play"
        }
        return (entry.progress ?? 0) > 0 ? "Resume" : "Play"
    }

    private var availableSeasons: [LiveSeasonSummary] {
        guard kind == .tv else { return [] }
        if let summaries = episodePage?.seasons, !summaries.isEmpty {
            return summaries
        }
        if let partial = episodePage?.availability?.seasons, !partial.isEmpty {
            return partial.map { num in
                LiveSeasonSummary(seasonNumber: num, name: num == 0 ? "Specials" : "Season \(num)", episodeCount: 0)
            }
        }
        if !episodes.isEmpty {
            let num = selectedSeason ?? 1
            return [LiveSeasonSummary(
                seasonNumber: num,
                name: num == 0 ? "Specials" : "Season \(num)",
                episodeCount: episodes.count,
                watchedCount: episodes.filter { $0.watched == true }.count,
                playableCount: episodes.filter { $0.watchPath != nil }.count
            )]
        }
        return []
    }

    private var activeSeasonNumber: Int {
        selectedSeason ?? episodePage?.activeSeason ?? availableSeasons.first?.seasonNumber ?? 1
    }

    private var seasonButtonLabel: String {
        if let match = availableSeasons.first(where: { $0.seasonNumber == activeSeasonNumber }) {
            return match.displayName
        }
        return activeSeasonNumber == 0 ? "Specials" : "Season \(activeSeasonNumber)"
    }

    private func seasonSummaryText(_ season: LiveSeasonSummary) -> String {
        var parts: [String] = []
        if season.episodeCount > 0 {
            if season.watchedCount > 0 {
                parts.append("\(season.watchedCount) / \(season.episodeCount) watched")
            } else {
                parts.append("\(season.episodeCount) episode\(season.episodeCount == 1 ? "" : "s")")
            }
        }
        if season.playableCount == 0 && season.episodeCount > 0 {
            parts.append("Unavailable")
        } else if season.playableCount > 0 && season.playableCount < season.episodeCount {
            parts.append("\(season.playableCount) ready")
        }
        return parts.isEmpty ? "No episodes" : parts.joined(separator: " · ")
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
        if kind == .tv {
            let count = episodePage?.seasonCount ?? availableSeasons.filter { $0.seasonNumber > 0 }.count
            if count > 0 {
                items.append("\(count) Season\(count == 1 ? "" : "s")")
            }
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
                if kind == .tv && !availableSeasons.isEmpty {
                    Button {
                        showSeasonPicker = true
                    } label: {
                        Label(seasonButtonLabel, systemImage: "chevron.down")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(Color.appAccent)
                    }
                    .accessibilityIdentifier("phone.title.seasonPicker")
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

    private func loadEpisodes(season: Int?, checkRollover: Bool = false) async {
        // A later load (another season, or the refresh after watching) replaces this one.
        episodeLoad += 1
        let current = episodeLoad
        var shownSeason = season
        loading = true
        errorMessage = nil
        defer { if current == episodeLoad { loading = false } }
        do {
            var loaded = try await client.page(
                kind: kind,
                title: entry,
                offset: 0,
                season: season
            )
            if kind == .tv, season == nil {
                if let active = loaded.activeSeason ?? loaded.seasons?.first?.seasonNumber ?? loaded.availability?.seasons?.first {
                    selectedSeason = active
                    if (loaded.seasons?.count ?? 0) > 1 {
                        shownSeason = active
                        loaded = try await client.page(
                            kind: kind,
                            title: entry,
                            offset: 0,
                            season: active
                        )
                    }
                }
            } else if kind == .tv, checkRollover,
                      let curSeason = season,
                      let summary = loaded.seasons?.first(where: { $0.seasonNumber == curSeason }),
                      summary.episodeCount > 0,
                      summary.watchedCount >= summary.episodeCount,
                      let nextSeason = loaded.activeSeason,
                      nextSeason != curSeason {
                selectedSeason = nextSeason
                shownSeason = nextSeason
                loaded = try await client.page(
                    kind: kind,
                    title: entry,
                    offset: 0,
                    season: nextSeason
                )
            }
            guard current == episodeLoad else { return }
            episodePage = loaded
            episodes = loaded.items
            hasAllEpisodes = loaded.nextOffset == nil
            let epPrefetch = loaded.items.prefix(12).map { episode in
                (
                    key: "ep:\(episode.id):\(episode.episodeArtwork ?? "")",
                    maxPixelSize: 480,
                    source: PhoneArtworkSource.entry(client, episode, true)
                )
            }
            PhoneArtworkCache.shared.prefetch(epPrefetch)
            guard loaded.nextOffset != nil else { return }
            let all = try await client.allEpisodes(kind: kind, title: entry, season: shownSeason, after: loaded)
            guard current == episodeLoad else { return }
            episodes = all
            hasAllEpisodes = true
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch is CancellationError {
            return
        } catch {
            guard current == episodeLoad else { return }
            errorMessage = "Could not load episodes."
        }
    }
}
