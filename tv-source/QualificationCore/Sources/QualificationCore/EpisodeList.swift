import Foundation

/// The episodes of one title: the whole list, and which one Play should start.
public enum LiveEpisodeList {
    /// The episode someone is in the middle of, or else the first one not yet watched.
    /// Nil when nothing playable is left in the list.
    ///
    /// Only the whole list can answer this: the first page of a long series may be all watched.
    public static func unfinished(in episodes: [LiveLibraryEntry]) -> LiveLibraryEntry? {
        let open = episodes.filter { $0.watchPath != nil && $0.watched != true }
        return open.first { ($0.progress ?? 0) > 0 } ?? open.first
    }
}

extension LiveLibraryClient {
    /// The most pages read for one list, at 30 episodes a page.
    static let episodePageLimit = 200

    /// A title's episodes from `first` to the end. The server hands them out 30 at a time,
    /// for a TV show one season's, so `season` has to be the one `first` was asked for.
    public func allEpisodes(kind: LiveLibraryKind, title: LiveLibraryEntry, season: Int?,
                            after first: LiveLibraryPage) async throws -> [LiveLibraryEntry] {
        var episodes = first.items
        var seen = Set(episodes.map(\.id))
        var next = first.nextOffset
        var pages = 1
        while let offset = next, pages < Self.episodePageLimit {
            try Task.checkCancellation()
            let more = try await page(kind: kind, title: title, offset: offset, season: season)
            episodes.append(contentsOf: more.items.filter { seen.insert($0.id).inserted })
            next = more.nextOffset
            pages += 1
        }
        return episodes
    }
}
