import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

actor DemoCatalogSession {
    private struct LayoutRowState: Sendable {
        let id: String
        let label: String
        var hidden: Bool
    }

    private let provider: DemoCatalogProvider
    private let session: URLSession
    private var spotlightDomain = "auto"
    private var hiddenContinueIDs: Set<String> = []
    private var trackedStatuses: [String: String] = [:]
    private var trackedScores: [String: Double] = [:]
    private var layoutRows: [LayoutRowState] = [
        LayoutRowState(id: "continue-movies", label: "Continue Watching Movies", hidden: false),
        LayoutRowState(id: "continue-tv", label: "Continue Watching TV Shows", hidden: false),
        LayoutRowState(id: "continue-anime", label: "Continue Watching Animation", hidden: false),
        LayoutRowState(id: "recently-added", label: "Demo Open Movies", hidden: false),
    ]

    init(provider: DemoCatalogProvider, session: URLSession) {
        self.provider = provider
        self.session = session
    }

    func profile() -> LiveLibraryProfile {
        LiveLibraryProfile(accountID: "1", name: "Demo Viewer", hasAvatar: false)
    }

    func libraries() -> [LiveLibraryOption] {
        [LiveLibraryOption(id: DemoCatalogProvider.libraryID, name: "Demo Library", kind: .personal)]
    }

    func watchlist() -> [LiveLibraryEntry] {
        provider.watchlistEntries()
    }

    func watchlistCatalog() -> LiveRecommendationsPage {
        let planned = provider.titles.filter {
            (trackedStatuses[$0.id] ?? $0.watchStatus) == "planned"
        }
        let rows: [LiveRecommendationsPage.Row] = [
            ("anime", "Anime Watchlist"),
            ("movie", "Movie Watchlist"),
            ("tv", "TV Watchlist"),
        ].compactMap { kind, title in
            let cards = planned.filter { $0.kind.rawValue == kind }.map { recommendation(from: $0) }
            guard !cards.isEmpty else { return nil }
            return LiveRecommendationsPage.Row(key: "watchlist-\(kind)", title: title, cards: cards)
        }
        return LiveRecommendationsPage(category: "watchlist", rows: rows)
    }

    func removeFromWatchlist(kind: String, id: String) {
        _ = kind
        if let match = provider.titles.first(where: {
            $0.id == id || $0.anilistID.map(String.init) == id || $0.tmdbID.map(String.init) == id
        }) {
            trackedStatuses[match.id] = "untracked"
        }
        trackedStatuses[id] = "untracked"
    }

    func homeProjectionData() -> Data {
        let bannerTitle = spotlightTitle()
        let rowsPayload: [[String: Any]] = layoutRows.filter { !$0.hidden }.map { row in
            let cards: [[String: Any]]
            switch row.id {
            case "continue-movies":
                cards = provider.titles.filter {
                    $0.kind == .movie && $0.progress != nil && !$0.watched && !hiddenContinueIDs.contains($0.id)
                }.map { homeCardDictionary(for: $0) }
            case "continue-tv":
                cards = provider.titles.filter {
                    $0.kind == .tv && !hiddenContinueIDs.contains($0.id)
                }.map { homeCardDictionary(for: $0) }
            case "continue-anime":
                cards = provider.titles.filter {
                    $0.kind == .anime && !hiddenContinueIDs.contains($0.id)
                }.map { homeCardDictionary(for: $0) }
            default:
                cards = provider.titles.map { homeCardDictionary(for: $0) }
            }
            return [
                "id": row.id,
                "label": row.label,
                "cards": cards,
            ]
        }

        let visibleLayout: [[String: Any]] = layoutRows.enumerated().map { idx, row in
            [
                "id": row.id,
                "label": row.label,
                "hidden": row.hidden,
                "first": idx == 0,
                "last": idx == layoutRows.count - 1,
            ]
        }

        let payload: [String: Any] = [
            "banner": [
                "title": bannerTitle.title,
                "media_detail": bannerTitle.subtitle,
                "artwork": [
                    "landscape": bannerTitle.backdropURL.absoluteString,
                    "poster": bannerTitle.posterURL.absoluteString,
                ],
            ],
            "rows": rowsPayload,
            "layout": [
                "rows": visibleLayout,
                "spotlight_domain": spotlightDomain,
            ],
        ]
        return (try? JSONSerialization.data(withJSONObject: payload)) ?? Data("{}".utf8)
    }

    func editHome(action: String, target: String) {
        switch action {
        case "reset":
            spotlightDomain = "auto"
            hiddenContinueIDs.removeAll()
            layoutRows = [
                LayoutRowState(id: "continue-movies", label: "Continue Watching Movies", hidden: false),
                LayoutRowState(id: "continue-tv", label: "Continue Watching TV Shows", hidden: false),
                LayoutRowState(id: "continue-anime", label: "Continue Watching Animation", hidden: false),
                LayoutRowState(id: "recently-added", label: "Demo Open Movies", hidden: false),
            ]
        case "spotlight":
            spotlightDomain = target
        case "add", "remove":
            if let idx = layoutRows.firstIndex(where: { $0.id == target }) {
                layoutRows[idx].hidden = (action == "remove")
            }
        case "move-up":
            if let idx = layoutRows.firstIndex(where: { $0.id == target }), idx > 0 {
                layoutRows.swapAt(idx, idx - 1)
            }
        case "move-down":
            if let idx = layoutRows.firstIndex(where: { $0.id == target }), idx + 1 < layoutRows.count {
                layoutRows.swapAt(idx, idx + 1)
            }
        default:
            break
        }
    }

    func saveHomeLayout(rows: [(id: String, hidden: Bool)], spotlightDomain: String?) {
        var reordered: [LayoutRowState] = []
        for row in rows {
            if let existing = layoutRows.first(where: { $0.id == row.id }) {
                reordered.append(LayoutRowState(id: existing.id, label: existing.label, hidden: row.hidden))
            }
        }
        for existing in layoutRows where !reordered.contains(where: { $0.id == existing.id }) {
            reordered.append(existing)
        }
        layoutRows = reordered
        if let spotlightDomain {
            self.spotlightDomain = spotlightDomain
        }
    }

    func setSpotlightDomain(_ domain: String) -> Data {
        spotlightDomain = domain
        return Data(#"{"status":"ok"}"#.utf8)
    }

    func hideContinueWatching(domain: String, cardID: String) {
        _ = domain
        hiddenContinueIDs.insert(cardID)
    }

    func page(
        kind: LiveLibraryKind,
        title: LiveLibraryEntry?,
        offset: Int,
        query search: String,
        season: Int?,
        view: LiveLibraryViewFilter?
    ) -> LiveLibraryPage {
        if let title {
            let matched = provider.titles.first(where: { $0.id == title.id })
            let eps = (matched?.episodes ?? []).filter { ep in
                season == nil || ep.season == season
            }.map { ep in
                LiveLibraryEntry(
                    homeTitleID: ep.id,
                    title: ep.episodeTitle,
                    note: ep.note,
                    watchPath: ep.watchPath,
                    posterURL: ep.posterURL,
                    backdropURL: ep.backdropURL,
                    episodeArtwork: ep.artworkPath,
                    progress: ep.progress,
                    summary: ep.summary,
                    watched: ep.watched,
                    durationSeconds: ep.durationSeconds,
                    availability: "ready"
                )
            }
            let slice = Array(eps.dropFirst(max(0, offset)).prefix(30))
            return LiveLibraryPage(
                items: slice,
                nextOffset: eps.count > offset + 30 ? offset + 30 : nil,
                titleSummary: matched?.summary,
                availability: LiveLibraryAvailability(state: "ready", seasons: [1])
            )
        }

        let cleanQuery = search.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let matchingTitles = provider.titles.filter { item in
            guard item.kind == kind else { return false }
            let effectiveStatus = trackedStatuses[item.id] ?? item.watchStatus
            switch view ?? .collection {
            case .collection: break
            case .watching:
                if effectiveStatus != "watching" && item.progress == nil { return false }
            case .watched:
                if effectiveStatus != "completed" && !item.watched { return false }
            case .watchlist:
                if effectiveStatus != "planned" { return false }
            }
            if !cleanQuery.isEmpty {
                let haystack = "\(item.title) \(item.summary) \(item.genres.joined(separator: " "))".lowercased()
                if !haystack.contains(cleanQuery) { return false }
            }
            return true
        }

        let entries = matchingTitles.map { item -> LiveLibraryEntry in
            let status = trackedStatuses[item.id] ?? item.watchStatus
            let score = trackedScores[item.id] ?? item.rating
            return LiveLibraryEntry(
                homeTitleID: item.id,
                title: item.title,
                note: item.subtitle,
                watchPath: item.episodes.isEmpty ? item.watchPath : nil,
                posterURL: item.posterURL,
                backdropURL: item.backdropURL,
                progress: item.progress,
                summary: item.summary,
                featuredPath: item.featuredPath,
                featuredEpisode: item.featuredEpisode,
                watched: status == "completed" || item.watched,
                durationSeconds: item.durationSeconds,
                availability: "ready",
                watchStatus: status,
                rating: score,
                year: item.year,
                genres: item.genres,
                anilistID: item.anilistID,
                tmdbID: item.tmdbID,
                progressEpisodes: item.episodes.isEmpty ? nil : 1,
                episodeTotal: item.episodes.isEmpty ? nil : item.episodes.count
            )
        }
        let continueList = view == .watchlist ? [] : entries.filter { ($0.progress ?? 0) > 0 && $0.watched != true }
        return LiveLibraryPage(
            items: entries,
            nextOffset: nil,
            featured: view == .watchlist ? nil : entries.first,
            featuredRecent: view == .watchlist ? false : continueList.first != nil,
            continueWatching: continueList
        )
    }

    func recommendations(_ category: LiveRecommendationCategory) -> LiveRecommendationsPage {
        let targetKind: String = switch category {
        case .anime: "anime"
        case .tv: "tv"
        case .movies: "movie"
        }
        let cards = provider.titles.filter { $0.kind.rawValue == targetKind }.map { recommendation(from: $0) }
        return LiveRecommendationsPage(
            category: category.rawValue,
            rows: [
                LiveRecommendationsPage.Row(
                    key: "demo-\(category.rawValue)",
                    title: "Creative Commons \(category.label)",
                    cards: cards
                ),
            ]
        )
    }

    func searchCatalog(_ query: String) -> LiveRecommendationsPage {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let cards = provider.titles.filter { item in
            q.isEmpty || item.title.lowercased().contains(q)
                || item.summary.lowercased().contains(q)
                || item.genres.contains { $0.lowercased().contains(q) }
        }.map { recommendation(from: $0) }
        return LiveRecommendationsPage(
            category: "all",
            rows: cards.isEmpty ? [] : [
                LiveRecommendationsPage.Row(
                    key: "demo-search",
                    title: "Demo Catalog Matches",
                    cards: cards
                ),
            ]
        )
    }

    func trackTitle(
        kind: String,
        mediaID: Int?,
        imdbID: String?,
        title: String,
        status: String,
        progress: Int?,
        episodeTotal: Int?,
        score: Double?
    ) -> LiveTrackResult {
        _ = kind
        let key = imdbID ?? mediaID.map(String.init) ?? provider.titles.first(where: { $0.title == title })?.id ?? title
        let resolvedKey = provider.titles.first(where: {
            $0.id == key || $0.anilistID == mediaID || $0.tmdbID == mediaID || $0.title == title
        })?.id ?? key
        trackedStatuses[resolvedKey] = status
        if let score { trackedScores[resolvedKey] = score }
        let label = LiveTrackStatus(rawValue: status)?.label ?? status.capitalized
        return LiveTrackResult(
            status: "ok",
            localSaved: true,
            trackerStatus: "demo",
            watchStatus: status,
            progress: progress,
            score: score,
            removeFromForYou: status == "not_for_me",
            savedToWatchlist: status == "planned",
            detail: "Saved locally in Demo Mode (\(label))."
        )
    }

    func play(_ entry: LiveLibraryEntry, featured: Bool) throws -> LiveTestPass {
        guard let path = featured ? entry.featuredPath ?? entry.watchPath : entry.watchPath,
              let pass = provider.pass(forWatchPath: path)
        else { throw LiveLibraryError.copyUnavailable }
        return pass
    }

    func refreshPlayback(_ current: LiveTestPass) throws -> LiveTestPass {
        guard let path = current.watchPath, let pass = provider.pass(forWatchPath: path)
        else { throw LiveLibraryError.copyUnavailable }
        return pass
    }

    func nextEpisode(after current: LiveTestPass) throws -> LiveTestPass {
        guard let nextPath = current.nextWatchPath, let pass = provider.pass(forWatchPath: nextPath)
        else { throw LiveLibraryError.copyUnavailable }
        return pass
    }

    func details(path: String) throws -> LiveLibraryDetails {
        guard let details = provider.details(forPath: path) else {
            throw LiveLibraryError.copyUnavailable
        }
        return details
    }

    func artworkData(forPath path: String) async -> Data? {
        if let episodeURL = provider.episodeArtworkURL(forPath: path) {
            return await artworkData(forURL: episodeURL, banner: true)
        }
        if let directURL = URL(string: path), DemoCatalogProvider.isAllowedArtworkURL(directURL) {
            return await artworkData(forURL: directURL, banner: true)
        }
        return DemoCatalogProvider.fallbackBackdropPNG
    }

    func artworkData(forEntry entry: LiveLibraryEntry, banner: Bool) async -> Data? {
        if banner || entry.posterURL == nil, let epPath = entry.episodeArtwork, let epURL = provider.episodeArtworkURL(forPath: epPath) {
            return await artworkData(forURL: epURL, banner: true)
        }
        let candidate = banner ? (entry.backdropURL ?? entry.posterURL) : (entry.posterURL ?? entry.backdropURL)
        return await artworkData(forURL: candidate, banner: banner)
    }

    func artworkData(forURL url: URL?, banner: Bool) async -> Data? {
        if let url, DemoCatalogProvider.isAllowedArtworkURL(url) {
            let request = URLRequest(url: url, timeoutInterval: 8)
            if let (data, response) = try? await session.data(for: request),
               let http = response as? HTTPURLResponse,
               (200...299).contains(http.statusCode),
               !data.isEmpty,
               data.count <= 6 * 1024 * 1024 {
                return data
            }
        }
        return banner ? DemoCatalogProvider.fallbackBackdropPNG : DemoCatalogProvider.fallbackPosterPNG
    }

    private func spotlightTitle() -> DemoCatalogProvider.DemoTitle {
        let preferredKind: LiveLibraryKind? = switch spotlightDomain {
        case "anime": .anime
        case "tv": .tv
        case "movies": .movie
        default: nil
        }
        if let preferredKind, let match = provider.titles.first(where: { $0.kind == preferredKind }) {
            return match
        }
        return provider.titles.first!
    }

    private func remainingLabel(for title: DemoCatalogProvider.DemoTitle) -> String {
        if title.watched { return "Completed" }
        guard let progress = title.progress else { return "Ready to watch" }
        let minutes = Int((Double(title.durationSeconds) * (1 - progress) / 60).rounded(.up))
        return "\(max(1, minutes)) min left"
    }

    private func homeCardDictionary(for title: DemoCatalogProvider.DemoTitle) -> [String: Any] {
        var dict: [String: Any] = [
            "id": title.id,
            "domain": title.kind.rawValue,
            "title": title.title,
            "title_id": title.id,
            "subtitle": title.subtitle,
            "detail_label": "",
            "progress": [
                "percent": title.progress.map { Int(($0 * 100).rounded()) } as Any,
                "remaining_label": remainingLabel(for: title),
            ],
            "play_url": title.featuredPath ?? title.watchPath,
            "play_label": title.progress != nil && !title.watched ? "Resume" : "Play",
            "artwork": [
                "landscape": title.backdropURL.absoluteString,
                "poster": title.posterURL.absoluteString,
            ],
            "summary": title.summary,
            "year": title.year,
            "genres": title.genres,
            "watch_status": trackedStatuses[title.id] ?? title.watchStatus,
            "rating": trackedScores[title.id] ?? title.rating,
        ]
        if let ep = title.episodes.first {
            dict["episode_artwork"] = ep.artworkPath
            dict["episode"] = ["season": ep.season, "episode": ep.episode]
            dict["progress_episodes"] = 1
            dict["episode_total"] = title.episodes.count
        }
        if let anilistID = title.anilistID { dict["anilist_id"] = anilistID }
        if let tmdbID = title.tmdbID { dict["tmdb_id"] = tmdbID }
        return dict
    }

    private func recommendation(from title: DemoCatalogProvider.DemoTitle) -> LiveRecommendation {
        let status = trackedStatuses[title.id] ?? title.watchStatus
        let score = trackedScores[title.id] ?? title.rating
        return LiveRecommendation(
            id: title.id,
            kind: title.kind.rawValue,
            title: title.title,
            posterURL: title.posterURL,
            backdropURL: title.backdropURL,
            summary: title.summary,
            request: nil,
            canRequest: false,
            year: title.year,
            format: title.kind == .movie ? "Open Movie" : "Open Series",
            episodes: title.episodes.isEmpty ? nil : title.episodes.count,
            score: score * 10,
            scoreLabel: "Demo",
            genres: title.genres,
            airing: false,
            trailerID: nil,
            tmdbID: title.tmdbID,
            owned: true,
            saved: status == "planned",
            watchStatus: status
        )
    }
}
