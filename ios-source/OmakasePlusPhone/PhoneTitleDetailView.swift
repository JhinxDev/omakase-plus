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
    @State private var scrolledPast = false
    @State private var synopsisShownHeight: CGFloat = 0
    @State private var synopsisFullHeight: CGFloat = 0

    var body: some View {
        GeometryReader { screen in
            let fullHeight = screen.size.height + screen.safeAreaInsets.top + screen.safeAreaInsets.bottom
            ScrollView {
                VStack(alignment: .leading, spacing: 28) {
                    stage(height: fullHeight, barHeight: screen.safeAreaInsets.top)
                    if kind != .movie {
                        episodesBlock
                    }
                }
                .padding(.bottom, 32)
            }
            .phonePictureBar(solid: scrolledPast, height: screen.safeAreaInsets.top)
            .ignoresSafeArea(edges: .top)
        }
        .background(Color.appBackground.ignoresSafeArea())
        .foregroundStyle(Color.appText)
        .navigationTitle(entry.title)
        .toolbarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .principal) {
                Text(entry.title)
                    .font(.headline)
                    .lineLimit(1)
                    .opacity(scrolledPast ? 1 : 0)
                    .accessibilityHidden(!scrolledPast)
            }
        }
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
            seasonSheet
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

    private var seasonSheet: some View {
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
                                if !seasonSummaryText(season).isEmpty {
                                    Text(seasonSummaryText(season))
                                        .font(.footnote)
                                        .foregroundStyle(Color.appDim)
                                }
                            }
                            Spacer()
                            if isCurrent {
                                Image(systemName: "checkmark")
                                    .font(.body.weight(.semibold))
                                    .foregroundStyle(Color.appAccent)
                            }
                        }
                        .frame(minHeight: 44)
                        .contentShape(Rectangle())
                    }
                    .accessibilityAddTraits(isCurrent ? .isSelected : [])
                    .listRowBackground(Color.clear)
                    .listRowSeparatorTint(Color.appKeyline)
                }
            }
            .listStyle(.plain)
            .scrollContentBackground(.hidden)
            .background(Color.appBackground.ignoresSafeArea())
            .navigationTitle("Seasons")
            .toolbarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { showSeasonPicker = false }
                        .phoneConfirmTint()
                        .accessibilityIdentifier("phone.title.seasons.done")
                }
            }
        }
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .presentationBackground(Color.appBackground)
    }

    /// The picture with the title, its facts and story, and what to do next.
    private func stage(height: CGFloat, barHeight: CGFloat) -> some View {
        let synopsis = episodePage?.titleSummary ?? entry.summary
        let facts = factsLine

        return ZStack(alignment: .top) {
            PhoneStagePicture(
                wide: PhoneStagePicture.Art(
                    key: "detail-banner:\(kind.rawValue):\(entry.id):\(entry.episodeArtwork ?? "")",
                    source: .entry(client, entry, true)
                ),
                poster: PhoneStagePicture.Art(
                    key: "detail-poster:\(kind.rawValue):\(entry.id)",
                    source: .entry(client, entry, false)
                )
            )
            .frame(height: height * 0.5)

            VStack(alignment: .leading, spacing: 12) {
                VStack(alignment: .leading, spacing: 6) {
                    Text(entry.title)
                        .font(.largeTitle.bold())
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityAddTraits(.isHeader)
                        .accessibilityIdentifier("phone.title.name")
                        .onGeometryChange(for: Bool.self) { proxy in
                            proxy.frame(in: .scrollView(axis: .vertical)).maxY < barHeight
                        } action: { passed in
                            scrolledPast = passed
                        }
                    if !facts.isEmpty {
                        Text(facts)
                            .font(.subheadline)
                            .foregroundStyle(Color.appMuted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }

                if let synopsis, !synopsis.isEmpty {
                    synopsisBlock(synopsis)
                }

                if let progress = heroProgress {
                    PhoneProgressLine(value: progress.value, label: progress.label)
                }

                if let trackFeedback {
                    PhoneNoteLine(text: phoneFeedback(trackFeedback), kind: .success)
                }

                actions
            }
            .padding(.horizontal, 16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .phoneWordShade()
            .padding(.top, height * 0.26)
        }
    }

    private func synopsisBlock(_ synopsis: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(synopsis)
                .font(.subheadline)
                .foregroundStyle(Color.appMuted)
                .lineLimit(showFullSynopsis ? nil : 3)
                .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { synopsisShownHeight = $0 }
                .background(alignment: .topLeading) {
                    // The whole text, unseen, says whether three lines cut it.
                    Text(synopsis)
                        .font(.subheadline)
                        .fixedSize(horizontal: false, vertical: true)
                        .hidden()
                        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { synopsisFullHeight = $0 }
                }
            if showFullSynopsis || synopsisFullHeight > synopsisShownHeight + 1 {
                Button(showFullSynopsis ? "Less" : "More") {
                    showFullSynopsis.toggle()
                }
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(Color.appAccent)
                .frame(minHeight: 28)
                .contentShape(Rectangle().inset(by: -8))
            }
        }
    }

    private var showsTrackButton: Bool {
        kind != .cloud && store.selectedLibrary == nil && (entry.mediaIdentifier != nil || kind == .movie)
    }

    @ViewBuilder
    private var actions: some View {
        VStack(spacing: 10) {
            if let primaryTarget = playableHeroTarget {
                Button {
                    playHapticCount += 1
                    Task { await store.play(primaryTarget.entry, featured: primaryTarget.featured) }
                } label: {
                    Label(heroPlayLabel(for: primaryTarget), systemImage: "play.fill")
                }
                .buttonStyle(PhonePrimaryButtonStyle())
                .disabled(store.openingPlayback)
            } else if let unavailable = entry.unavailableLabel {
                PhoneNoteLine(text: unavailable)
            }

            if showsTrackButton {
                let rating = trackedRating ?? entry.rating
                Button {
                    showTrackSheet = true
                } label: {
                    if let rating {
                        Label("\(phoneRating(rating)) / 10", systemImage: "star.fill")
                    } else {
                        Label("Track & rate", systemImage: "star")
                    }
                }
                .buttonStyle(PhoneSecondaryButtonStyle())
                .accessibilityLabel("Track & rate")
                .accessibilityValue(rating.map { "Rated \(phoneRating($0)) out of 10" } ?? "")
                .accessibilityIdentifier("phone.title.track")
            }
        }
    }

    /// The part of the next episode or film that has been watched already.
    private var heroProgress: (value: Double, label: String?)? {
        let target = playableHeroTarget?.entry
        // A series' own number counts episodes, not the place inside one.
        guard let source = kind == .movie ? (target ?? entry) : target,
              kind == .movie || source.id != entry.id,
              source.watched != true,
              let progress = source.progress, progress > 0.01, progress < 0.99 else { return nil }
        var label: String?
        if let duration = source.durationSeconds, duration > 60 {
            label = "\(Int((Double(duration) * (1 - progress) / 60).rounded(.up))) min left"
        }
        return (progress, label)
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
            let verb = resume ? "Resume" : "Play"
            if let mark = episodeMark(target.entry) {
                return "\(verb) \(mark)"
            }
            return verb
        }
        return (entry.progress ?? 0) > 0 ? "Resume" : "Play"
    }

    /// "S1 E2" or "episode 3". A note can also carry the length, which is not a name.
    private func episodeMark(_ episode: LiveLibraryEntry) -> String? {
        let first = episode.note.components(separatedBy: " · ").first?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if first.range(of: #"^(S\d+ ?)?E\d+$"#, options: .regularExpression) != nil { return first }
        for text in [first, episode.episodeDisplayTitle]
        where text.range(of: #"^Episode \d+$"#, options: .regularExpression) != nil {
            return text.lowercased()
        }
        return nil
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
        // Empty when the server has not counted this season yet.
        return parts.joined(separator: " · ")
    }

    private var factsLine: String {
        var parts: [String?] = []
        if let year = entry.year {
            parts.append(String(year))
        }
        if kind == .tv {
            let count = episodePage?.seasonCount ?? availableSeasons.filter { $0.seasonNumber > 0 }.count
            if count > 0 {
                parts.append("\(count) season\(count == 1 ? "" : "s")")
            }
        }
        let status = trackedStatus ?? entry.watchStatus
        if let status, !status.isEmpty, status != "unwatched", status != "unknown" {
            parts.append(LiveTrackStatus(rawValue: status)?.label ?? status.capitalized)
        }
        // The rating stands on the Track & rate button, so it is only named here without one.
        if !showsTrackButton, let rating = trackedRating ?? entry.rating {
            parts.append("\(phoneRating(rating)) / 10")
        }
        if let done = trackedProgress ?? entry.progressEpisodes,
           let total = entry.episodeTotal, total > 0 {
            parts.append("\(done) of \(total) watched")
        }
        parts.append(titleNote)
        if let genres = entry.genres, !genres.isEmpty {
            parts.append(genres.prefix(3).joined(separator: ", "))
        }
        return phoneFacts(parts)
    }

    /// What the library says about this title and the other facts do not.
    private var titleNote: String? {
        guard let note = phoneLibraryNote(entry.note) else { return nil }
        // Seasons, episodes, the year and the status already stand elsewhere on this page.
        var known = #"Season \d+|\d+ Episodes?|Episode \d+|S\d+( ?E\d+)?|\d{4}|In progress|Completed|.+ left|Up next"#
        if (trackedProgress ?? entry.progressEpisodes) != nil, (entry.episodeTotal ?? 0) > 0 {
            known += #"|Watched \d+/\d+"#
        }
        let rest = note.components(separatedBy: " · ").filter {
            $0.range(of: "^(\(known))$", options: [.regularExpression, .caseInsensitive]) == nil
        }
        return rest.isEmpty ? nil : rest.joined(separator: " · ")
    }

    private var episodesBlock: some View {
        VStack(alignment: .leading, spacing: 4) {
            PhoneSectionHeader(title: "Episodes", identifier: "phone.title.episodes") {
                if kind == .tv && !availableSeasons.isEmpty {
                    seasonButton
                }
            }
            .padding(.horizontal, 16)

            if let errorMessage {
                PhoneNoteLine(text: errorMessage, kind: .warning)
                    .padding(.horizontal, 16)
            }

            if loading && episodes.isEmpty {
                PhoneMessage(title: "Loading episodes…", loading: true)
            } else if episodes.isEmpty {
                PhoneMessage(
                    icon: "tv",
                    title: "No episodes yet",
                    text: "Episodes will appear here once added to your library."
                )
            } else {
                LazyVStack(spacing: 0) {
                    ForEach(episodes) { episode in
                        episodeRow(episode)
                        if episode.id != episodes.last?.id {
                            PhoneHairline()
                                .padding(.horizontal, 16)
                        }
                    }
                }
            }
        }
    }

    private var seasonButton: some View {
        Button {
            showSeasonPicker = true
        } label: {
            HStack(spacing: 6) {
                Text(seasonButtonLabel)
                Image(systemName: "chevron.down")
                    .font(.caption2.weight(.bold))
            }
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(Color.appText)
            .padding(.horizontal, 12)
            .frame(minHeight: 36)
            .background(Color.white.opacity(0.1), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(PhonePressButtonStyle())
        .accessibilityIdentifier("phone.title.seasonPicker")
    }

    private func episodeRow(_ episode: LiveLibraryEntry) -> some View {
        let title = episode.episodeDisplayTitle
        // A bare season ("S1") says nothing next to the season button.
        let mark = (phoneLibraryNote(episode.note) ?? "")
            .components(separatedBy: " · ")
            .filter { $0.range(of: #"^S\d+$"#, options: .regularExpression) == nil }
            .joined(separator: " · ")
        let facts = phoneFacts([
            mark.caseInsensitiveCompare(title) == .orderedSame ? nil : mark,
            episode.durationLabel,
            episode.watched == true ? "Watched" : nil,
            episode.unavailableLabel,
        ])
        let playable = episode.watchPath != nil

        return Button {
            guard episode.watchPath != nil else { return }
            playHapticCount += 1
            Task { await store.play(episode) }
        } label: {
            HStack(alignment: .top, spacing: 12) {
                PhoneThumbnail(
                    cacheKey: "ep:\(episode.id):\(episode.episodeArtwork ?? "")",
                    source: .entry(client, episode, true),
                    progress: episode.watched == true ? nil : episode.progress,
                    playGlyph: playable,
                    maxPixelSize: 480,
                    fallbackIcon: "play.rectangle"
                )
                .frame(width: 132, height: 74)

                VStack(alignment: .leading, spacing: 3) {
                    Text(title)
                        .font(.subheadline.weight(.semibold))
                        .lineLimit(2)
                        .foregroundStyle(Color.appText)
                    if !facts.isEmpty {
                        Text(facts)
                            .font(.footnote)
                            .foregroundStyle(Color.appMuted)
                            .lineLimit(2)
                    }
                    if let summary = episode.summary, !summary.isEmpty {
                        Text(summary)
                            .font(.footnote)
                            .foregroundStyle(Color.appDim)
                            .lineLimit(2)
                    }
                }
                .multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
            .contentShape(Rectangle())
            .opacity(episode.watched == true ? 0.62 : 1)
        }
        .buttonStyle(PhonePressButtonStyle())
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("phone.title.episode.\(episode.id)")
        .disabled(!playable || store.openingPlayback)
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
