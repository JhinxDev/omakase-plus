import QualificationCore
import SwiftUI
import UIKit

struct HomeArtwork: Decodable, Hashable {
    let landscape: String?
    let poster: String?
}

struct HomeCard: Decodable, Identifiable {
    struct Progress: Decodable {
        let percent: Int?
        let remainingLabel: String

        enum CodingKeys: String, CodingKey {
            case percent, remainingLabel = "remaining_label"
        }
    }

    struct Episode: Decodable {
        let season: Int?
        let episode: Int?
    }

    let id: String
    let domain: LiveLibraryKind
    let title: String
    let titleID: String
    let subtitle: String
    let detailLabel: String
    let progress: Progress
    let playURL: String?
    let playLabel: String
    let artwork: HomeArtwork
    let summary: String?
    let year: Int?
    let genres: [String]?
    let watchStatus: String?
    let rating: Double?
    let anilistID: Int?
    let tmdbID: Int?
    let progressEpisodes: Int?
    let episodeTotal: Int?
    let episodeArtwork: String?
    let lastWatchAt: String?
    let episode: Episode?

    enum CodingKeys: String, CodingKey {
        case id, domain, title, subtitle, progress, artwork, summary, year, genres, rating, episode
        case titleID = "title_id", detailLabel = "detail_label"
        case playURL = "play_url", playLabel = "play_label"
        case watchStatus = "watch_status"
        case anilistID = "anilist_id"
        case tmdbID = "tmdb_id"
        case progressEpisodes = "progress_episodes"
        case episodeTotal = "episode_total"
        case episodeArtwork = "episode_artwork"
        case lastWatchAt = "last_watch_at"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        domain = try c.decode(LiveLibraryKind.self, forKey: .domain)
        title = try c.decode(String.self, forKey: .title)
        titleID = try c.decode(String.self, forKey: .titleID)
        subtitle = try c.decode(String.self, forKey: .subtitle)
        detailLabel = try c.decode(String.self, forKey: .detailLabel)
        progress = try c.decode(Progress.self, forKey: .progress)
        playURL = try c.decodeIfPresent(String.self, forKey: .playURL)
        playLabel = try c.decode(String.self, forKey: .playLabel)
        artwork = try c.decode(HomeArtwork.self, forKey: .artwork)
        summary = try c.decodeIfPresent(String.self, forKey: .summary)
        if let intYear = try? c.decodeIfPresent(Int.self, forKey: .year) {
            year = intYear
        } else if let strYear = try? c.decodeIfPresent(String.self, forKey: .year) {
            year = Int(strYear.trimmingCharacters(in: .whitespacesAndNewlines))
        } else {
            year = nil
        }
        genres = try c.decodeIfPresent([String].self, forKey: .genres)
        watchStatus = try c.decodeIfPresent(String.self, forKey: .watchStatus)
        rating = try c.decodeIfPresent(Double.self, forKey: .rating)
        anilistID = try c.decodeIfPresent(Int.self, forKey: .anilistID)
        tmdbID = try c.decodeIfPresent(Int.self, forKey: .tmdbID)
        progressEpisodes = try c.decodeIfPresent(Int.self, forKey: .progressEpisodes)
        episodeTotal = try c.decodeIfPresent(Int.self, forKey: .episodeTotal)
        episodeArtwork = try c.decodeIfPresent(String.self, forKey: .episodeArtwork)
        lastWatchAt = try c.decodeIfPresent(String.self, forKey: .lastWatchAt)
        episode = try c.decodeIfPresent(Episode.self, forKey: .episode)
    }

    var trackMediaID: Int? { anilistID ?? tmdbID ?? entry.mediaIdentifier }

    private var validatedWatchPath: String? {
        let components = playURL.flatMap { URLComponents(string: $0) }
        return components.flatMap { target -> String? in
            guard target.scheme == nil, target.host == nil, target.fragment == nil,
                  target.path.range(
                    of: #"^/plus/watch/(?:[1-9][0-9]{0,17}/[0-9]{1,4}|title/movie/tt[0-9]{7,10}|title/tv/[1-9][0-9]{0,9}/[0-9]{1,3}/[1-9][0-9]{0,3})$"#,
                    options: .regularExpression
                  ) != nil else { return nil }
            return target.path
        }
    }

    var entry: LiveLibraryEntry {
        let path = validatedWatchPath
        let artworkID = artwork.landscape.flatMap { value in
            value.hasPrefix("artwork/") ? value.split(separator: "/").dropFirst().first.map(String.init) : nil
        }
        return LiveLibraryEntry(
            homeTitleID: titleID, title: title, note: subtitle, watchPath: path,
            artworkID: artworkID, posterURL: artwork.poster.flatMap(URL.init(string:)),
            backdropURL: artwork.landscape.flatMap(URL.init(string:)),
            episodeArtwork: episodeArtwork ?? animeEpisodeArtworkPath,
            progress: progress.percent.map { Double($0) / 100 },
            summary: summary,
            watchStatus: watchStatus,
            rating: rating,
            year: year,
            genres: genres,
            anilistID: anilistID,
            tmdbID: tmdbID,
            progressEpisodes: progressEpisodes,
            episodeTotal: episodeTotal
        )
    }

    var animeEpisodeArtworkPath: String? {
        if let episodeArtwork, !episodeArtwork.isEmpty { return episodeArtwork }
        guard domain == .anime, let season = episode?.season, (1...99).contains(season),
              let number = episode?.episode, (1...5000).contains(number),
              validatedWatchPath == "/plus/watch/\(titleID)/\(number)" else { return nil }
        return "episode-artwork/anime/\(titleID)/\(season)/\(number)"
    }
}

struct HomeRow: Decodable, Identifiable {
    let id: String
    let label: String
    let cards: [HomeCard]

    func focusKey(for card: HomeCard) -> String { "home-card-\(id)-\(card.id)" }
}

struct HomeProjection: Decodable {
    struct Banner: Decodable {
        let title: String
        let mediaDetail: String
        let artwork: HomeArtwork

        enum CodingKeys: String, CodingKey {
            case title, artwork, mediaDetail = "media_detail"
        }
    }

    struct Layout: Decodable {
        struct Row: Decodable, Identifiable, Equatable {
            let id: String
            let label: String
            let hidden: Bool
            let first: Bool
            let last: Bool
        }

        let rows: [Row]
        let spotlightDomain: String?

        enum CodingKeys: String, CodingKey {
            case rows
            case spotlightDomain = "spotlight_domain"
        }
    }

    let banner: Banner
    var rows: [HomeRow]
    var layout: Layout
}
