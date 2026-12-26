import Foundation

/// How far the server says someone is with one title.
public struct LiveWatchState: Equatable, Sendable {
    public var status: LiveTrackStatus?
    public var progress: Int?

    public init(status: LiveTrackStatus?, progress: Int? = nil) {
        self.status = status
        self.progress = progress
    }

    /// From the words the server uses. "unwatched", "unknown" and anything newer than this
    /// app are no status at all.
    public init(watchStatus: String?, progress: Int? = nil) {
        self.init(status: watchStatus.flatMap(LiveTrackStatus.init(rawValue:)), progress: progress)
    }

    public init(_ entry: LiveLibraryEntry) {
        self.init(watchStatus: entry.watchStatus, progress: entry.progressEpisodes)
    }

    /// The state after a save the server accepted. Fields it did not answer stay as they were.
    public func updated(by result: LiveTrackResult) -> LiveWatchState {
        var next = self
        if let word = result.watchStatus { next.status = LiveTrackStatus(rawValue: word) }
        if let answered = result.progress { next.progress = answered }
        return next
    }
}

/// How to send a rating without changing anything else.
///
/// The server has no request for a rating alone: the status is required, and for anime a
/// missing progress is stored as zero. So both current values go along unchanged, and when
/// they are not known the rating is not sent.
public enum LiveRatingPlan: Equatable, Sendable {
    case send(status: LiveTrackStatus, progress: Int?)
    case refuse(String)

    public static let markFirst = "Rating not saved. Mark this as watched first, then rate it."
    public static let progressUnknown =
        "Rating not saved: your episode count isn’t known here. Rate this show from your library."

    public static func keeping(_ state: LiveWatchState, kind: String, episodeTotal: Int?) -> LiveRatingPlan {
        // A planned title has nothing watched to rate: the server drops the score for movies
        // and TV shows, and resets the progress for anime.
        guard let status = state.status, status != .planned, status != .notForMe,
              LiveTrackStatus.options(for: kind).contains(status) else { return .refuse(markFirst) }
        guard kind == "anime" else { return .send(status: status, progress: nil) }
        if let progress = state.progress { return .send(status: status, progress: progress) }
        // For a completed show the server fills in the total itself.
        if status == .completed, let episodeTotal, episodeTotal > 0 {
            return .send(status: status, progress: nil)
        }
        return .refuse(progressUnknown)
    }
}

public enum LiveRatingOutcome: Equatable, Sendable {
    case saved(LiveTrackResult)
    case refused(String)
}

extension LiveLibraryClient {
    /// The title as the server has it now, or nil when neither the collection nor the watched
    /// list shows it. Screens keep entries for a long time, and what was watched since then
    /// is only known to the server.
    public func currentEntry(kind: LiveLibraryKind, like entry: LiveLibraryEntry) async throws -> LiveLibraryEntry? {
        try await currentEntry(kind: kind, titled: entry.title) { $0.id == entry.id }
    }

    /// The library's record of a title found in Discover or For You, when it has one.
    public func currentEntry(for card: LiveRecommendation) async throws -> LiveLibraryEntry? {
        guard let kind = LiveLibraryKind(rawValue: card.kind), let mediaID = card.trackMediaID else { return nil }
        return try await currentEntry(kind: kind, titled: card.title) {
            (kind == .anime ? $0.anilistID : $0.tmdbID) == mediaID
        }
    }

    private func currentEntry(kind: LiveLibraryKind, titled title: String,
                              matching: (LiveLibraryEntry) -> Bool) async throws -> LiveLibraryEntry? {
        // The server takes up to 100 characters of search text.
        let search = String(title.unicodeScalars.prefix(100))
        for view in [LiveLibraryViewFilter.collection, .watched] {
            let found = try await page(kind: kind, title: nil, offset: 0, query: search, view: view)
            if let match = found.items.first(where: matching) { return match }
        }
        return nil
    }

    /// Rate a title and leave its watch status and progress as they are.
    public func rate(_ entry: LiveLibraryEntry, kind: LiveLibraryKind, score: Double) async throws -> LiveRatingOutcome {
        let current = try await currentEntry(kind: kind, like: entry) ?? entry
        switch LiveRatingPlan.keeping(LiveWatchState(current), kind: kind.rawValue,
                                      episodeTotal: current.episodeTotal) {
        case .refuse(let reason):
            return .refused(reason)
        case .send(let status, let progress):
            let result = try await trackTitle(
                kind: kind.rawValue,
                mediaID: current.mediaIdentifier,
                imdbID: kind == .movie ? current.id : nil,
                title: current.title,
                status: status.rawValue,
                progress: progress,
                episodeTotal: current.episodeTotal,
                score: score
            )
            return .saved(result)
        }
    }
}
