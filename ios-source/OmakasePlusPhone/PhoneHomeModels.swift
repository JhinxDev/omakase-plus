import QualificationCore
import SwiftUI

struct PhoneHomeArtwork: Decodable, Hashable {
    let landscape: String?
    let poster: String?
}

struct PhoneHomeCard: Decodable, Identifiable {
    struct Progress: Decodable {
        let percent: Int?
        let remainingLabel: String

        enum CodingKeys: String, CodingKey {
            case percent
            case remainingLabel = "remaining_label"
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
    let artwork: PhoneHomeArtwork
    let summary: String?
    let year: Int?
    let genres: [String]?
    let watchStatus: String?
    let rating: Double?
    let anilistID: Int?
    let tmdbID: Int?
    let episode: Episode?
    let episodeArtwork: String?
    let progressEpisodes: Int?
    let episodeTotal: Int?

    enum CodingKeys: String, CodingKey {
        case id, domain, title, subtitle, progress, artwork, summary, year, genres, rating, episode
        case titleID = "title_id"
        case detailLabel = "detail_label"
        case playURL = "play_url"
        case playLabel = "play_label"
        case watchStatus = "watch_status"
        case anilistID = "anilist_id"
        case tmdbID = "tmdb_id"
        case episodeArtwork = "episode_artwork"
        case progressEpisodes = "progress_episodes"
        case episodeTotal = "episode_total"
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
        artwork = try c.decode(PhoneHomeArtwork.self, forKey: .artwork)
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
        episode = try c.decodeIfPresent(Episode.self, forKey: .episode)
        episodeArtwork = try c.decodeIfPresent(String.self, forKey: .episodeArtwork)
        progressEpisodes = try c.decodeIfPresent(Int.self, forKey: .progressEpisodes)
        episodeTotal = try c.decodeIfPresent(Int.self, forKey: .episodeTotal)
    }

    var entry: LiveLibraryEntry {
        let components = playURL.flatMap { URLComponents(string: $0) }
        let path = components.flatMap { target -> String? in
            guard target.scheme == nil, target.host == nil, target.fragment == nil,
                  target.path.range(
                      of: #"^/plus/watch/(?:[1-9][0-9]{0,17}/[0-9]{1,4}|title/movie/tt[0-9]{7,10}|title/tv/[1-9][0-9]{0,9}/[0-9]{1,3}/[1-9][0-9]{0,3})$"#,
                      options: .regularExpression
                  ) != nil else { return nil }
            return target.path
        }
        let artworkID = artwork.landscape.flatMap { value in
            value.hasPrefix("artwork/") ? value.split(separator: "/").dropFirst().first.map(String.init) : nil
        }
        return LiveLibraryEntry(
            homeTitleID: titleID,
            title: title,
            note: subtitle,
            watchPath: path,
            artworkID: artworkID,
            posterURL: artwork.poster.flatMap(URL.init(string:)),
            backdropURL: artwork.landscape.flatMap(URL.init(string:)),
            episodeArtwork: episodeArtwork,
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
}

struct PhoneHomeRow: Decodable, Identifiable {
    let id: String
    let label: String
    let cards: [PhoneHomeCard]
}

struct PhoneHomeProjection: Decodable {
    struct Banner: Decodable {
        let title: String
        let mediaDetail: String
        let artwork: PhoneHomeArtwork

        enum CodingKeys: String, CodingKey {
            case title, artwork
            case mediaDetail = "media_detail"
        }
    }

    struct Layout: Decodable {
        struct Row: Decodable, Identifiable, Equatable {
            let id: String
            let label: String
            let hidden: Bool
        }

        let rows: [Row]
        let spotlightDomain: String?

        enum CodingKeys: String, CodingKey {
            case rows
            case spotlightDomain = "spotlight_domain"
        }
    }

    let banner: Banner
    var rows: [PhoneHomeRow]
    var layout: Layout?
}

struct PhoneDetailSelection: Hashable {
    let kind: LiveLibraryKind
    let entry: LiveLibraryEntry

    func hash(into hasher: inout Hasher) {
        hasher.combine(kind.rawValue)
        hasher.combine(entry.id)
    }

    static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.kind == rhs.kind && lhs.entry.id == rhs.entry.id
    }
}
