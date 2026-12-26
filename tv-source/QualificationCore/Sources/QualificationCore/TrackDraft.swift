import Foundation

/// What the "Track & rate" sheet shows, and what it can save.
public struct LiveTrackDraft: Equatable, Sendable {
    public private(set) var status: LiveTrackStatus?
    /// Episodes watched, or nil when neither the server nor the person has said.
    public var progress: Int?
    public var hasRating: Bool
    public var rating: Double

    public init(kind: String, state: LiveWatchState, rating: Double?) {
        status = state.status.flatMap { LiveTrackStatus.options(for: kind).contains($0) ? $0 : nil }
        progress = state.progress.map { max(0, $0) }
        hasRating = rating != nil
        self.rating = rating ?? 8.0
    }

    public var score: Double? { hasRating ? rating : nil }

    /// Choosing Completed also counts every episode.
    public mutating func choose(_ next: LiveTrackStatus?, episodeTotal: Int?) {
        status = next
        guard next == .completed, let episodeTotal, episodeTotal > 0,
              (progress ?? 0) < episodeTotal else { return }
        progress = episodeTotal
    }

    /// Why this cannot be saved yet, or nil when it can.
    public func blocker(kind: String, episodeTotal: Int?) -> String? {
        guard let status else { return "Choose a watch status to save." }
        // The server stores zero episodes for an anime saved without a count.
        guard kind == "anime", progress == nil, status != .planned else { return nil }
        if status == .completed, let episodeTotal, episodeTotal > 0 { return nil }
        return "Set how many episodes you have watched to save."
    }

    /// Takes what the server knows now into the fields that are still as the sheet opened them.
    public mutating func refresh(from current: LiveTrackDraft, opened: LiveTrackDraft) {
        // The anime library cannot say paused or dropped and answers "watching" for both.
        let nothingWatched = current.progress == nil || current.progress == opened.progress
        let keepsPause = current.status == .watching && (status == .paused || status == .dropped)
            && nothingWatched
        if status == opened.status, let next = current.status, !keepsPause { status = next }
        if progress == opened.progress, let next = current.progress { progress = next }
        if hasRating == opened.hasRating, rating == opened.rating, current.hasRating {
            hasRating = true
            rating = current.rating
        }
    }
}
