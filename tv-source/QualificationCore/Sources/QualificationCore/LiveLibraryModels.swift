import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public enum LiveLibraryKind: String, CaseIterable, Decodable, Identifiable, Sendable {
    case anime, movie, tv, cloud
    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .anime: "Anime"
        case .movie: "Movies"
        case .tv: "TV Shows"
        case .cloud: "Cloud"
        }
    }
}

public enum LiveLibraryViewFilter: String, CaseIterable, Identifiable, Sendable {
    case collection, watching, watched, watchlist
    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .collection: "Collection"
        case .watching: "Watching"
        case .watched: "Watched"
        case .watchlist: "Watchlist"
        }
    }
}

public enum LiveTrackStatus: String, CaseIterable, Identifiable, Sendable {
    case watching
    case completed
    case planned
    case paused
    case dropped
    case notForMe = "not_for_me"

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .watching: "Watching"
        case .completed: "Completed"
        case .planned: "Plan to watch"
        case .paused: "Paused"
        case .dropped: "Dropped"
        case .notForMe: "Not for me"
        }
    }

    public static func options(for kind: String) -> [Self] {
        kind == "anime"
            ? [.watching, .completed, .planned, .paused, .dropped]
            : [.watching, .completed, .planned, .dropped]
    }
}

public struct LiveTrackResult: Decodable, Equatable, Sendable {
    public let status: String
    public let localSaved: Bool?
    public let trackerStatus: String?
    public let watchStatus: String?
    public let progress: Int?
    public let score: Double?
    public let removeFromForYou: Bool?
    public let savedToWatchlist: Bool?
    public let detail: String

    public init(
        status: String,
        localSaved: Bool? = nil,
        trackerStatus: String? = nil,
        watchStatus: String? = nil,
        progress: Int? = nil,
        score: Double? = nil,
        removeFromForYou: Bool? = nil,
        savedToWatchlist: Bool? = nil,
        detail: String
    ) {
        self.status = status
        self.localSaved = localSaved
        self.trackerStatus = trackerStatus
        self.watchStatus = watchStatus
        self.progress = progress
        self.score = score
        self.removeFromForYou = removeFromForYou
        self.savedToWatchlist = savedToWatchlist
        self.detail = detail
    }

    enum CodingKeys: String, CodingKey {
        case status, detail, progress, score
        case localSaved = "local_saved"
        case trackerStatus = "tracker_status"
        case watchStatus = "watch_status"
        case removeFromForYou = "remove_from_for_you"
        case savedToWatchlist = "saved_to_watchlist"
    }
}

public struct LiveLibraryEntry: Decodable, Identifiable, Sendable {
    public let id: String
    public let title: String
    public let note: String
    public let watchPath: String?
    public let artworkID: String?
    public let posterURL: URL?
    public let backdropURL: URL?
    public let summary: String?
    public let progress: Double?
    public let featuredPath: String?
    public let featuredEpisode: Int?
    public let watched: Bool?
    public let episodeArtwork: String?
    public let durationSeconds: Int?
    public let isFolder: Bool?
    public let watchlistArtwork: Bool?
    public let availability: String?
    public let watchStatus: String?
    public let rating: Double?
    public let year: Int?
    public let genres: [String]?
    public let anilistID: Int?
    public let tmdbID: Int?
    public let progressEpisodes: Int?
    public let episodeTotal: Int?

    public init(
        homeTitleID: String, title: String, note: String, watchPath: String?,
        artworkID: String? = nil, posterURL: URL? = nil, backdropURL: URL? = nil,
        episodeArtwork: String? = nil,
        progress: Double? = nil, summary: String? = nil,
        featuredPath: String? = nil, featuredEpisode: Int? = nil,
        watched: Bool? = nil, durationSeconds: Int? = nil, availability: String? = nil,
        watchStatus: String? = nil, rating: Double? = nil, year: Int? = nil,
        genres: [String]? = nil, anilistID: Int? = nil, tmdbID: Int? = nil,
        progressEpisodes: Int? = nil, episodeTotal: Int? = nil
    ) {
        id = homeTitleID
        self.title = title
        self.note = note
        self.watchPath = watchPath
        self.artworkID = artworkID
        self.posterURL = posterURL
        self.backdropURL = backdropURL
        self.progress = progress
        self.summary = summary
        self.featuredPath = featuredPath
        self.featuredEpisode = featuredEpisode
        self.watched = watched
        self.episodeArtwork = episodeArtwork
        self.durationSeconds = durationSeconds
        isFolder = nil
        watchlistArtwork = nil
        self.availability = availability
        self.watchStatus = watchStatus
        self.rating = rating
        self.year = year
        self.genres = genres
        self.anilistID = anilistID
        self.tmdbID = tmdbID
        self.progressEpisodes = progressEpisodes
        self.episodeTotal = episodeTotal
    }

    public var mediaIdentifier: Int? { anilistID ?? tmdbID ?? Int(id) }

    public var episodeDisplayTitle: String {
        let name = title.trimmingCharacters(in: .whitespacesAndNewlines)
        if !name.isEmpty { return name }
        if let range = note.range(of: #"\bE[1-9][0-9]{0,3}\b"#, options: .regularExpression) {
            return "Episode " + note[range].dropFirst()
        }
        return "Episode"
    }

    public var durationLabel: String? {
        guard let durationSeconds, (1...14_400).contains(durationSeconds) else { return nil }
        return durationSeconds < 60 ? "\(durationSeconds) sec" : "\((durationSeconds + 59) / 60) min"
    }

    public var availabilityPending: Bool { watchPath == nil && availability == "partial" }

    public var unavailableLabel: String? {
        guard watchPath == nil else { return nil }
        return availabilityPending ? "Not checked yet" : "Unavailable"
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        title = try c.decode(String.self, forKey: .title)
        note = try c.decode(String.self, forKey: .note)
        watchPath = try c.decodeIfPresent(String.self, forKey: .watchPath)
        artworkID = try c.decodeIfPresent(String.self, forKey: .artworkID)
        posterURL = try c.decodeIfPresent(URL.self, forKey: .posterURL)
        backdropURL = try c.decodeIfPresent(URL.self, forKey: .backdropURL)
        summary = try c.decodeIfPresent(String.self, forKey: .summary)
        progress = try c.decodeIfPresent(Double.self, forKey: .progress)
        featuredPath = try c.decodeIfPresent(String.self, forKey: .featuredPath)
        featuredEpisode = try c.decodeIfPresent(Int.self, forKey: .featuredEpisode)
        isFolder = try c.decodeIfPresent(Bool.self, forKey: .isFolder)
        watchlistArtwork = try c.decodeIfPresent(Bool.self, forKey: .watchlistArtwork)
        watched = try c.decodeIfPresent(Bool.self, forKey: .watched)
        availability = try c.decodeIfPresent(String.self, forKey: .availability)
        episodeArtwork = try c.decodeIfPresent(String.self, forKey: .episodeArtwork)
        durationSeconds = try c.decodeIfPresent(Int.self, forKey: .durationSeconds)
        watchStatus = try c.decodeIfPresent(String.self, forKey: .watchStatus)
        rating = try c.decodeIfPresent(Double.self, forKey: .rating)
        if let intYear = try? c.decodeIfPresent(Int.self, forKey: .year) {
            year = intYear
        } else if let strYear = try? c.decodeIfPresent(String.self, forKey: .year) {
            year = Int(strYear.trimmingCharacters(in: .whitespacesAndNewlines))
        } else {
            year = nil
        }
        genres = try c.decodeIfPresent([String].self, forKey: .genres)
        anilistID = try c.decodeIfPresent(Int.self, forKey: .anilistID)
        tmdbID = try c.decodeIfPresent(Int.self, forKey: .tmdbID)
        progressEpisodes = try c.decodeIfPresent(Int.self, forKey: .progressEpisodes)
        episodeTotal = try c.decodeIfPresent(Int.self, forKey: .episodeTotal)
    }

    enum CodingKeys: String, CodingKey {
        case id, title, note, watchPath = "watch_path"
        case artworkID = "artwork_id", posterURL = "poster_url", backdropURL = "backdrop_url"
        case summary, progress, featuredPath = "featured_path", featuredEpisode = "featured_episode"
        case isFolder = "is_folder", watchlistArtwork = "watchlist_artwork"
        case watched, availability, episodeArtwork = "episode_artwork", durationSeconds = "duration_seconds"
        case watchStatus = "watch_status", rating, year, genres
        case anilistID = "anilist_id", tmdbID = "tmdb_id"
        case progressEpisodes = "progress_episodes", episodeTotal = "episode_total"
    }
}

public struct LiveLibraryDetails: Decodable, Sendable {
    public let title: String
    public let episodeTitle: String
    public let episodeNumber: Int?
    public let note: String
    public let summary: String?
    public let artwork: String?

    public init(
        title: String,
        episodeTitle: String,
        episodeNumber: Int? = nil,
        note: String,
        summary: String? = nil,
        artwork: String? = nil
    ) {
        self.title = title
        self.episodeTitle = episodeTitle
        self.episodeNumber = episodeNumber
        self.note = note
        self.summary = summary
        self.artwork = artwork
    }

    enum CodingKeys: String, CodingKey {
        case title, episodeTitle = "episode_title", episodeNumber = "episode_number"
        case note, summary, artwork
    }
}

public struct LiveSeasonSummary: Decodable, Identifiable, Hashable, Sendable {
    public let seasonNumber: Int
    public let name: String
    public let episodeCount: Int
    public let watchedCount: Int
    public let playableCount: Int

    public var id: Int { seasonNumber }

    public init(
        seasonNumber: Int,
        name: String,
        episodeCount: Int,
        watchedCount: Int = 0,
        playableCount: Int = 0
    ) {
        self.seasonNumber = seasonNumber
        self.name = name
        self.episodeCount = episodeCount
        self.watchedCount = watchedCount
        self.playableCount = playableCount
    }

    public var displayName: String {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty { return trimmed }
        return seasonNumber == 0 ? "Specials" : "Season \(seasonNumber)"
    }

    enum CodingKeys: String, CodingKey {
        case seasonNumber = "season_number"
        case name
        case episodeCount = "episode_count"
        case watchedCount = "watched_count"
        case playableCount = "playable_count"
    }
}

public struct LiveLibraryPage: Decodable, Sendable {
    public let items: [LiveLibraryEntry]
    public let nextOffset: Int?
    public let featured: LiveLibraryEntry?
    public let featuredRecent: Bool?
    public let continueWatching: [LiveLibraryEntry]?
    public let titleSummary: String?
    public let availability: LiveLibraryAvailability?
    public let seasons: [LiveSeasonSummary]?
    public let seasonCount: Int?
    public let activeSeason: Int?

    public init(
        items: [LiveLibraryEntry],
        nextOffset: Int? = nil,
        featured: LiveLibraryEntry? = nil,
        featuredRecent: Bool? = nil,
        continueWatching: [LiveLibraryEntry]? = nil,
        titleSummary: String? = nil,
        availability: LiveLibraryAvailability? = nil,
        seasons: [LiveSeasonSummary]? = nil,
        seasonCount: Int? = nil,
        activeSeason: Int? = nil
    ) {
        self.items = items
        self.nextOffset = nextOffset
        self.featured = featured
        self.featuredRecent = featuredRecent
        self.continueWatching = continueWatching
        self.titleSummary = titleSummary
        self.availability = availability
        self.seasons = seasons
        self.seasonCount = seasonCount
        self.activeSeason = activeSeason
    }

    public var hasUncheckedEpisodes: Bool {
        availability?.state == "partial" || items.contains { $0.availabilityPending }
    }

    enum CodingKeys: String, CodingKey {
        case items, nextOffset = "next_offset", featured, continueWatching = "continue_watching"
        case titleSummary = "title_summary", featuredRecent = "featured_recent", availability
        case seasons, seasonCount = "season_count", activeSeason = "active_season"
    }
}

public struct LiveLibraryAvailability: Decodable, Sendable {
    public let state: String
    public let seasons: [Int]?
    public let retryOffset: Int?

    public init(state: String, seasons: [Int]? = nil, retryOffset: Int? = nil) {
        self.state = state
        self.seasons = seasons
        self.retryOffset = retryOffset
    }

    enum CodingKeys: String, CodingKey {
        case state, seasons, retryOffset = "retry_offset"
    }
}

public enum LiveRecommendationCategory: String, CaseIterable, Identifiable, Sendable {
    case anime, tv, movies

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .anime: "Anime"
        case .tv: "TV Shows"
        case .movies: "Movies"
        }
    }
}

public struct LiveTitleRequest: Decodable, Identifiable, Sendable {
    public let kind: String
    public let titleID: String
    public let title: String
    public let state: String
    public let label: String
    public let detail: String
    public let statusLabel: String?
    public let canCheck: Bool?
    public let lastCheckedAt: String?
    public let nextAction: Action?
    public let releaseYear: Int?
    public let libraryID: String?
    public let episodesReady: Int?
    public let episodesExpected: Int?
    public let releaseStatus: String?
    public let nextAiringAt: Int?

    public struct Action: Decodable, Sendable {
        public let kind: String
        public let label: String
        public let enabled: Bool
        public let reason: String?
    }
    public let reasonText: String?
    public let stages: [Stage]?
    public let fallbackSearch: FallbackSearch?
    public let fallbackTransfer: FallbackTransfer?
    /// A native artwork path or TMDB image URL chosen by the server. Fetch it with
    /// `LiveLibraryClient.requestArtwork(_:)`, never directly.
    public let poster: String?
    public struct FallbackSearch: Decodable, Sendable {
        public let headline: String
        public let outcome: String
        public let checkedAt: String?

        enum CodingKeys: String, CodingKey {
            case headline, outcome, checkedAt = "checked_at"
        }
    }

    public struct FallbackTransfer: Decodable, Sendable {
        public let state: String
        public let headline: String
    }

    public var displayStatus: String {
        if let statusLabel, !statusLabel.isEmpty { return statusLabel }
        return label
    }

    public var isReadyInLibrary: Bool {
        ["ready", "in_library", "partial"].contains(state) && !(libraryID ?? "").isEmpty
    }

    public var episodeProgressRatio: Double? {
        guard let episodesReady, let episodesExpected, episodesExpected > 0 else { return nil }
        return min(1.0, max(0.0, Double(episodesReady) / Double(episodesExpected)))
    }

    public struct Stage: Decodable, Identifiable, Sendable {
        public let id: String
        public let label: String
        public let state: String
        public let occurredAt: String?

        enum CodingKeys: String, CodingKey {
            case id = "stage", label, state, occurredAt = "occurred_at"
        }
    }

    public var id: String { kind + ":" + titleID }

    enum CodingKeys: String, CodingKey {
        case kind, titleID = "title_id", title, state, label, detail, canCheck = "can_check"
        case lastCheckedAt = "last_checked_at", nextAction = "next_action", reasonText = "reason_text"
        case statusLabel = "status_label", stages, poster
        case fallbackSearch = "fallback_search", fallbackTransfer = "fallback_transfer"
        case releaseYear = "release_year", libraryID = "library_id"
        case episodesReady = "episodes_ready", episodesExpected = "episodes_expected"
        case releaseStatus = "release_status", nextAiringAt = "next_airing_at"
    }
}

public struct LiveRequestsPage: Decodable, Sendable {
    public struct Category: Decodable, Identifiable, Sendable {
        public let key: String
        public let title: String
        public let requests: [LiveTitleRequest]

        public var id: String { key }

        public init(key: String, title: String, requests: [LiveTitleRequest]) {
            self.key = key
            self.title = title
            self.requests = requests
        }
    }

    public let categories: [Category]

    public init(categories: [Category] = []) {
        self.categories = categories
    }
}

public struct LiveRecommendation: Decodable, Identifiable, Sendable {
    public let id: String
    public let kind: String
    public let title: String
    public let posterURL: URL?
    /// The wide picture behind a selected title. Nil when there is none or the server
    /// is older. Fetch it with `LiveLibraryClient.recommendationBackdrop(_:)`.
    public let backdropURL: URL?
    public let summary: String?
    public let request: LiveTitleRequest?
    public let canRequest: Bool
    public let year: Int?
    public let format: String?
    public let episodes: Int?
    public let score: Double?
    public let scoreLabel: String?
    public let genres: [String]?
    public let airing: Bool?
    public let trailerID: String?
    public let tmdbID: Int?
    public let owned: Bool?
    public let saved: Bool?
    public let watchStatus: String?

    public init(
        id: String, kind: String, title: String, posterURL: URL? = nil, backdropURL: URL? = nil,
        summary: String? = nil, request: LiveTitleRequest? = nil, canRequest: Bool = false, year: Int? = nil,
        format: String? = nil, episodes: Int? = nil, score: Double? = nil,
        scoreLabel: String? = nil, genres: [String]? = nil, airing: Bool? = nil,
        trailerID: String? = nil, tmdbID: Int? = nil, owned: Bool? = nil,
        saved: Bool? = nil, watchStatus: String? = nil
    ) {
        self.id = id
        self.kind = kind
        self.title = title
        self.posterURL = posterURL
        self.backdropURL = backdropURL
        self.summary = summary
        self.request = request
        self.canRequest = canRequest
        self.year = year
        self.format = format
        self.episodes = episodes
        self.score = score
        self.scoreLabel = scoreLabel
        self.genres = genres
        self.airing = airing
        self.trailerID = trailerID
        self.tmdbID = tmdbID
        self.owned = owned
        self.saved = saved
        self.watchStatus = watchStatus
    }

    public var key: String { kind + ":" + id }

    public var youtubeTrailerURL: URL? {
        guard let trailerID else { return nil }
        let clean = trailerID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard clean.range(of: #"^[A-Za-z0-9_-]{11}\z"#, options: .regularExpression) != nil else {
            return nil
        }
        return URL(string: "https://www.youtube.com/watch?v=\(clean)")
    }

    public var trackMediaID: Int? { tmdbID ?? Int(id) }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        kind = try c.decode(String.self, forKey: .kind)
        title = try c.decode(String.self, forKey: .title)
        posterURL = try c.decodeIfPresent(URL.self, forKey: .posterURL)
        // A wide picture is decoration: a value that cannot be read must not lose the page.
        backdropURL = try? c.decodeIfPresent(URL.self, forKey: .backdropURL)
        summary = try c.decodeIfPresent(String.self, forKey: .summary)
        request = try c.decodeIfPresent(LiveTitleRequest.self, forKey: .request)
        canRequest = try c.decode(Bool.self, forKey: .canRequest)
        year = try c.decodeIfPresent(Int.self, forKey: .year)
        format = try c.decodeIfPresent(String.self, forKey: .format)
        episodes = try c.decodeIfPresent(Int.self, forKey: .episodes)
        score = try c.decodeIfPresent(Double.self, forKey: .score)
        scoreLabel = try c.decodeIfPresent(String.self, forKey: .scoreLabel)
        genres = try c.decodeIfPresent([String].self, forKey: .genres)
        airing = try c.decodeIfPresent(Bool.self, forKey: .airing)
        trailerID = try c.decodeIfPresent(String.self, forKey: .trailerID)
        tmdbID = try c.decodeIfPresent(Int.self, forKey: .tmdbID)
        owned = try c.decodeIfPresent(Bool.self, forKey: .owned)
        saved = try c.decodeIfPresent(Bool.self, forKey: .saved)
        watchStatus = try c.decodeIfPresent(String.self, forKey: .watchStatus)
    }

    enum CodingKeys: String, CodingKey {
        case id, kind, title, posterURL = "poster_url", backdropURL = "backdrop_url"
        case summary, request, canRequest = "can_request"
        case year, format, episodes, score, scoreLabel = "score_label", genres, airing
        case trailerID = "trailer_id", tmdbID = "tmdb_id", owned, saved, watchStatus = "watch_status"
    }
}

public struct LiveRecommendationsPage: Decodable, Sendable {
    public struct Row: Decodable, Identifiable, Sendable {
        public let key: String
        public let title: String
        public let cards: [LiveRecommendation]

        public var id: String { key }

        public init(key: String, title: String, cards: [LiveRecommendation]) {
            self.key = key
            self.title = title
            self.cards = cards
        }
    }

    public struct Warning: Decodable, Identifiable, Sendable {
        public let kind: String
        public let label: String
        public let detail: String

        public var id: String { kind }

        public init(kind: String, label: String, detail: String) {
            self.kind = kind
            self.label = label
            self.detail = detail
        }
    }

    public let category: String
    public let rows: [Row]
    public let requests: [LiveTitleRequest]
    public let warnings: [Warning]?

    public init(
        category: String,
        rows: [Row],
        requests: [LiveTitleRequest] = [],
        warnings: [Warning]? = nil
    ) {
        self.category = category
        self.rows = rows
        self.requests = requests
        self.warnings = warnings
    }
}

public enum LiveLibraryError: Error, Equatable, Sendable {
    case copyUnavailable, copyChanged, unsupportedCopy, resumeSuperseded, plexConnectionRequired
    case rateLimited(retryAfter: Int)
}

public struct LiveLibraryOption: Decodable, Identifiable, Hashable, Sendable {
    public enum Kind: String, Decodable, Sendable { case personal, household }

    public let id: String
    public let name: String
    public let kind: Kind

    public init(id: String, name: String, kind: Kind) {
        self.id = id
        self.name = name
        self.kind = kind
    }

    static func decodeList(_ data: Data) throws -> [Self] {
        struct Reply: Decodable { let items: [LiveLibraryOption] }
        let options = try JSONDecoder().decode(Reply.self, from: data).items
        guard (1...2).contains(options.count), options.filter({ $0.kind == .personal }).count == 1,
              Set(options.map(\.id)).count == options.count,
              options.allSatisfy({ option in
                  option.id.utf8.count == 32 && option.id.utf8.allSatisfy {
                      (48...57).contains($0) || (97...102).contains($0)
                  } && !option.name.isEmpty && option.name.utf8.count <= 320
                    && !option.name.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
              })
        else { throw FixtureConnectionError.invalidResponse }
        return options
    }
}

public enum LivePlaybackAccessLoss: Equatable, Sendable {
    /// The device link or profile was revoked. Playback cannot continue.
    case profile
    /// The copy is gone. A different copy needs an explicit reload.
    case media
    /// The pass is still authorized but the media plan it played was reclaimed
    /// while paused. The stream can be reopened once at the saved position.
    case planExpired
}

/// Serialize writes for one playback pass and coalesce AVPlayer's pending samples.
@MainActor
public final class LiveResumeWriter {
    private struct Checkpoint {
        let sequence: Int
        let position: Double
    }

    /// Saves that have to fail in a row before the viewer is told.
    static let troubleThreshold = 3
    /// What a screen says while saving keeps failing.
    public nonisolated static let troubleNotice = "Your place in this video isn’t being saved right now."

    private let onAccessLost: (LivePlaybackAccessLoss) -> Void
    private let onSaved: (Double) -> Void
    private let onTrouble: (Bool) -> Void
    private let save: (Int, Double) async throws -> Void
    private var failures = 0
    private var task: Task<Void, Never>?
    private var pending: Double?
    private var unsaved: Checkpoint?
    private var sequence = 0
    private var stopped = false
    public private(set) var localPosition: Double?

    init(onAccessLost: @escaping (LivePlaybackAccessLoss) -> Void = { _ in },
         onSaved: @escaping (Double) -> Void = { _ in },
         onTrouble: @escaping (Bool) -> Void = { _ in },
         save: @escaping (Int, Double) async throws -> Void) {
        self.onAccessLost = onAccessLost
        self.onSaved = onSaved
        self.onTrouble = onTrouble
        self.save = save
    }

    public func offer(_ position: Double) {
        guard position.isFinite, position >= 0, localPosition != position else { return }
        localPosition = position
        guard !stopped else { return }
        pending = position
        if task == nil { task = Task { await drain() } }
    }

    public func flush(retryUnsaved: Bool = false) async {
        await task?.value
        guard retryUnsaved, !stopped, task == nil, let unsaved else { return }
        task = Task { await drain(retrying: unsaved) }
        await task?.value
    }

    private func drain(retrying checkpoint: Checkpoint? = nil) async {
        defer { task = nil }
        if let checkpoint { await write(checkpoint) }
        while let position = pending, !stopped {
            pending = nil
            sequence += 1
            await write(Checkpoint(sequence: sequence, position: position))
        }
    }

    private func write(_ checkpoint: Checkpoint) async {
        unsaved = nil
        do {
            try await saveWithRetry(checkpoint.sequence, checkpoint.position)
            if failures >= Self.troubleThreshold { onTrouble(false) }
            failures = 0
            onSaved(checkpoint.position)
        } catch LiveLibraryError.resumeSuperseded {
            // The server will not take this sample, for instance because another device saved
            // since. It is never sent again, so it cannot overwrite that; a later sample from
            // playback that is still moving here may be taken.
            saveFailed()
        } catch LiveLibraryError.copyUnavailable {
            accessLost(.media)
        } catch FixtureConnectionError.unauthorized {
            accessLost(.profile)
        } catch {
            // A lost response may have saved this exact sample. Retry with the same sequence.
            unsaved = checkpoint
            saveFailed()
        }
    }

    private func saveFailed() {
        failures += 1
        if failures == Self.troubleThreshold { onTrouble(true) }
    }

    private func accessLost(_ loss: LivePlaybackAccessLoss) {
        stopped = true
        pending = nil
        onAccessLost(loss)
    }

    private func saveWithRetry(_ seq: Int, _ position: Double) async throws {
        do {
            try await save(seq, position)
        } catch is URLError {
            try await Task.sleep(for: .milliseconds(350))
            try await save(seq, position)
        } catch FixtureConnectionError.requestRejected {
            try await Task.sleep(for: .milliseconds(350))
            try await save(seq, position)
        }
    }
}

