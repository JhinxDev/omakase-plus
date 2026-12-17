import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Built-in Creative Commons demonstration catalog for Apple App Review and
/// first-launch evaluation without requiring a self-hosted server.
///
/// Every media URL and artwork URL points to verified HTTPS Creative Commons
/// Blender Open Movies assets, paired with deterministic PNG fallbacks so the
/// app remains responsive and visual even in offline sandboxes.
public struct DemoCatalogProvider: Sendable {
    public struct DemoEpisode: Hashable, Sendable {
        public let id: String
        public let season: Int
        public let episode: Int
        public let title: String
        public let episodeTitle: String
        public let note: String
        public let summary: String
        public let watchPath: String
        public let nextWatchPath: String?
        public let streamURL: URL
        public let mediaFormat: LiveMediaFormat
        public let durationSeconds: Int
        public let progress: Double?
        public let watched: Bool
        public let posterURL: URL
        public let backdropURL: URL
        public let artworkPath: String
        public let mediaID: String
        public let mediaInformation: LiveMediaInformation
        public let intro: LiveIntro?
        public let audioLanguages: [String]
        public let subtitleLanguages: [String]
    }

    public struct DemoTitle: Identifiable, Hashable, Sendable {
        public let id: String
        public let kind: LiveLibraryKind
        public let title: String
        public let subtitle: String
        public let detailLabel: String
        public let summary: String
        public let year: Int
        public let genres: [String]
        public let rating: Double
        public let watchStatus: String
        public let durationSeconds: Int
        public let progress: Double?
        public let watched: Bool
        public let watchPath: String
        public let featuredPath: String?
        public let featuredEpisode: Int?
        public let streamURL: URL
        public let mediaFormat: LiveMediaFormat
        public let posterURL: URL
        public let backdropURL: URL
        public let mediaID: String
        public let mediaInformation: LiveMediaInformation
        public let intro: LiveIntro?
        public let audioLanguages: [String]
        public let subtitleLanguages: [String]
        public let anilistID: Int?
        public let tmdbID: Int?
        public let episodes: [DemoEpisode]

        public var libraryEntry: LiveLibraryEntry {
            LiveLibraryEntry(
                homeTitleID: id,
                title: title,
                note: subtitle,
                watchPath: episodes.isEmpty ? watchPath : nil,
                artworkID: nil,
                posterURL: posterURL,
                backdropURL: backdropURL,
                episodeArtwork: nil,
                progress: progress,
                summary: summary,
                featuredPath: featuredPath,
                featuredEpisode: featuredEpisode,
                watched: watched,
                durationSeconds: durationSeconds,
                availability: "ready",
                watchStatus: watchStatus,
                rating: rating,
                year: year,
                genres: genres,
                anilistID: anilistID,
                tmdbID: tmdbID,
                progressEpisodes: episodes.isEmpty ? nil : (watched ? episodes.count : 1),
                episodeTotal: episodes.isEmpty ? nil : episodes.count
            )
        }
    }

    public static let shared = DemoCatalogProvider()
    public static let libraryID = "0000000000000000000000000000de30"
    public static let demoOriginString = "https://demo.omakase.invalid"

    /// Hosts permitted for demo artwork fetches.
    public static let allowedArtworkHosts: Set<String> = [
        "peach.blender.org",
        "mango.blender.org",
        "durian.blender.org",
        "download.blender.org",
    ]

    /// Deterministic 20x30 Obsidian Cinema PNG poster fallback (87 bytes).
    public static let fallbackPosterPNG = Data([
        0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D,
        0x49, 0x48, 0x44, 0x52, 0x00, 0x00, 0x00, 0x14, 0x00, 0x00, 0x00, 0x1E,
        0x08, 0x02, 0x00, 0x00, 0x00, 0xA3, 0x70, 0xA9, 0x3C, 0x00, 0x00, 0x00,
        0x1E, 0x49, 0x44, 0x41, 0x54, 0x78, 0xDA, 0x63, 0x90, 0x90, 0xD3, 0x25,
        0x1B, 0x31, 0x8C, 0x6A, 0x1E, 0xD5, 0x3C, 0xAA, 0x79, 0x54, 0xF3, 0xA8,
        0xE6, 0x51, 0xCD, 0xC3, 0x59, 0x33, 0x00, 0x5B, 0x19, 0xE8, 0x09, 0x81,
        0xAD, 0x22, 0x21, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4E, 0x44, 0xAE,
        0x42, 0x60, 0x82,
    ])

    /// Deterministic 32x18 Obsidian Cinema PNG backdrop fallback (88 bytes).
    public static let fallbackBackdropPNG = Data([
        0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D,
        0x49, 0x48, 0x44, 0x52, 0x00, 0x00, 0x00, 0x20, 0x00, 0x00, 0x00, 0x12,
        0x08, 0x02, 0x00, 0x00, 0x00, 0xB5, 0xAA, 0x4B, 0x05, 0x00, 0x00, 0x00,
        0x1F, 0x49, 0x44, 0x41, 0x54, 0x78, 0xDA, 0x63, 0x10, 0x91, 0x50, 0xA3,
        0x29, 0x62, 0x18, 0xB5, 0x60, 0xD4, 0x82, 0x51, 0x0B, 0x46, 0x2D, 0x18,
        0xB5, 0x60, 0xD4, 0x02, 0x7A, 0x58, 0x00, 0x00, 0x2F, 0xAD, 0xB8, 0x81,
        0x6C, 0xDE, 0xF7, 0x68, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4E, 0x44,
        0xAE, 0x42, 0x60, 0x82,
    ])

    public let titles: [DemoTitle]

    public init() {
        let bbbStream = URL(string: "https://test-streams.mux.dev/x36xhzz/x36xhzz.m3u8")!
        let bbbPoster = URL(string: "https://peach.blender.org/wp-content/uploads/poster_bunny_small.jpg")!
        let bbbBackdrop = URL(string: "https://peach.blender.org/wp-content/uploads/bbb-splash.png")!

        let tosStream = URL(string: "https://demo.unified-streaming.com/k8s/features/stable/video/tears-of-steel/tears-of-steel.ism/.m3u8")!
        let tosPoster = URL(string: "https://mango.blender.org/wp-content/uploads/2013/05/01_thom_celia_bridge.jpg")!
        let tosBackdrop = URL(string: "https://mango.blender.org/wp-content/uploads/2013/05/01_thom_celia_bridge.jpg")!

        let sintelStream = URL(string: "https://download.blender.org/durian/trailer/sintel_trailer-1080p.mp4")!
        let sintelPoster = URL(string: "https://durian.blender.org/wp-content/uploads/2010/09/sintel_poster.jpg")!
        let sintelBackdrop = URL(string: "https://durian.blender.org/wp-content/uploads/2010/06/05.8b_comp_000272.jpg")!

        let edStream = URL(string: "https://download.blender.org/ED/elephantsdream-720-h264-st-aac.mov")!
        let edPoster = URL(string: "https://download.blender.org/ED/cover.jpg")!
        let edBackdrop = URL(string: "https://download.blender.org/ED/cover.jpg")!

        let bbbInfo = LiveMediaInformation(
            container: "hls", videoCodec: "h264", audioCodecs: ["aac"],
            width: 1280, height: 720, fileBytes: nil
        )
        let tosInfo = LiveMediaInformation(
            container: "hls", videoCodec: "h264", audioCodecs: ["aac"],
            width: 1280, height: 720, fileBytes: nil
        )
        let sintelInfo = LiveMediaInformation(
            container: "mp4", videoCodec: "h264", audioCodecs: ["aac"],
            width: 1920, height: 818, fileBytes: 14_621_544
        )
        let edInfo = LiveMediaInformation(
            container: "mov", videoCodec: "h264", audioCodecs: ["aac"],
            width: 1280, height: 720, fileBytes: 152_496_338
        )

        let seriesEpisodes: [DemoEpisode] = [
            DemoEpisode(
                id: "demo-tv-910001-1-1",
                season: 1,
                episode: 1,
                title: "Big Buck Bunny",
                episodeTitle: "Chapter 1: Big Buck Bunny",
                note: "S1 E1",
                summary: "A giant, kind-hearted rabbit stands up to three mischievous forest rodents in Blender Foundation's classic Creative Commons animated short.",
                watchPath: "/plus/watch/title/tv/910001/1/1",
                nextWatchPath: "/plus/watch/title/tv/910001/1/2",
                streamURL: bbbStream,
                mediaFormat: .hls,
                durationSeconds: 596,
                progress: 0.32,
                watched: false,
                posterURL: bbbBackdrop,
                backdropURL: bbbBackdrop,
                artworkPath: "episode-artwork/tv/910001/1/1",
                mediaID: "de300000000000000000000000000101",
                mediaInformation: bbbInfo,
                intro: LiveIntro(start: 6, end: 24),
                audioLanguages: ["English"],
                subtitleLanguages: []
            ),
            DemoEpisode(
                id: "demo-tv-910001-1-2",
                season: 1,
                episode: 2,
                title: "Tears of Steel",
                episodeTitle: "Chapter 2: Tears of Steel",
                note: "S1 E2",
                summary: "In a near-future Amsterdam, a group of warriors and scientists gather at Oude Kerk to revisit a fateful decision and save the city from robots.",
                watchPath: "/plus/watch/title/tv/910001/1/2",
                nextWatchPath: "/plus/watch/title/tv/910001/1/3",
                streamURL: tosStream,
                mediaFormat: .hls,
                durationSeconds: 734,
                progress: nil,
                watched: false,
                posterURL: tosBackdrop,
                backdropURL: tosBackdrop,
                artworkPath: "episode-artwork/tv/910001/1/2",
                mediaID: "de300000000000000000000000000102",
                mediaInformation: tosInfo,
                intro: LiveIntro(start: 8, end: 26),
                audioLanguages: ["English"],
                subtitleLanguages: []
            ),
            DemoEpisode(
                id: "demo-tv-910001-1-3",
                season: 1,
                episode: 3,
                title: "Sintel Showcase",
                episodeTitle: "Chapter 3: Sintel Showcase",
                note: "S1 E3",
                summary: "A young wanderer journeys across desolate landscapes searching for a dragon companion she befriended in this Blender Open Movie.",
                watchPath: "/plus/watch/title/tv/910001/1/3",
                nextWatchPath: nil,
                streamURL: sintelStream,
                mediaFormat: .mp4,
                durationSeconds: 52,
                progress: nil,
                watched: false,
                posterURL: sintelBackdrop,
                backdropURL: sintelBackdrop,
                artworkPath: "episode-artwork/tv/910001/1/3",
                mediaID: "de300000000000000000000000000103",
                mediaInformation: sintelInfo,
                intro: nil,
                audioLanguages: ["English"],
                subtitleLanguages: []
            ),
        ]

        let animeEpisodes: [DemoEpisode] = [
            DemoEpisode(
                id: "demo-anime-910002-1-1",
                season: 1,
                episode: 1,
                title: "Elephants Dream",
                episodeTitle: "Episode 1: Machine Hall",
                note: "S1 E1",
                summary: "Two travelers, Proog and Emo, navigate an ever-shifting mechanical world powered by surreal surrealist animation.",
                watchPath: "/plus/watch/910002/1",
                nextWatchPath: "/plus/watch/910002/2",
                streamURL: edStream,
                mediaFormat: .mp4,
                durationSeconds: 654,
                progress: 0.45,
                watched: false,
                posterURL: edBackdrop,
                backdropURL: edBackdrop,
                artworkPath: "episode-artwork/anime/910002/1/1",
                mediaID: "de300000000000000000000000000201",
                mediaInformation: edInfo,
                intro: LiveIntro(start: 5, end: 20),
                audioLanguages: ["English"],
                subtitleLanguages: []
            ),
            DemoEpisode(
                id: "demo-anime-910002-1-2",
                season: 1,
                episode: 2,
                title: "Sintel",
                episodeTitle: "Episode 2: The Dragon's Trail",
                note: "S1 E2",
                summary: "A companion open animation reel demonstrating high-bitrate 1080p playback and seamless Up Next transitions.",
                watchPath: "/plus/watch/910002/2",
                nextWatchPath: nil,
                streamURL: sintelStream,
                mediaFormat: .mp4,
                durationSeconds: 52,
                progress: nil,
                watched: false,
                posterURL: sintelBackdrop,
                backdropURL: sintelBackdrop,
                artworkPath: "episode-artwork/anime/910002/1/2",
                mediaID: "de300000000000000000000000000202",
                mediaInformation: sintelInfo,
                intro: nil,
                audioLanguages: ["English"],
                subtitleLanguages: []
            ),
        ]

        self.titles = [
            DemoTitle(
                id: "tt9100001",
                kind: .movie,
                title: "Big Buck Bunny",
                subtitle: "2008 · Creative Commons · 10 min",
                detailLabel: "CC BY 3.0 · Blender Foundation",
                summary: "A gentle giant rabbit teaches a trio of forest bullies a memorable lesson. Streamed from verified open-source Creative Commons media.",
                year: 2008,
                genres: ["Animation", "Comedy", "Open Movie"],
                rating: 8.6,
                watchStatus: "watching",
                durationSeconds: 596,
                progress: 0.25,
                watched: false,
                watchPath: "/plus/watch/title/movie/tt9100001",
                featuredPath: "/plus/watch/title/movie/tt9100001",
                featuredEpisode: nil,
                streamURL: bbbStream,
                mediaFormat: .hls,
                posterURL: bbbPoster,
                backdropURL: bbbBackdrop,
                mediaID: "de300000000000000000000000000001",
                mediaInformation: bbbInfo,
                intro: LiveIntro(start: 6, end: 24),
                audioLanguages: ["English"],
                subtitleLanguages: [],
                anilistID: nil,
                tmdbID: nil,
                episodes: []
            ),
            DemoTitle(
                id: "tt9100002",
                kind: .movie,
                title: "Tears of Steel",
                subtitle: "2012 · Sci-Fi · 12 min",
                detailLabel: "CC BY 3.0 · Blender Foundation",
                summary: "Set in futuristic Amsterdam, a small team races to reset a global catastrophe in Blender Foundation's live-action VFX open film.",
                year: 2012,
                genres: ["Sci-Fi", "Action", "Open Movie"],
                rating: 8.4,
                watchStatus: "watching",
                durationSeconds: 734,
                progress: 0.15,
                watched: false,
                watchPath: "/plus/watch/title/movie/tt9100002",
                featuredPath: "/plus/watch/title/movie/tt9100002",
                featuredEpisode: nil,
                streamURL: tosStream,
                mediaFormat: .hls,
                posterURL: tosPoster,
                backdropURL: tosBackdrop,
                mediaID: "de300000000000000000000000000002",
                mediaInformation: tosInfo,
                intro: LiveIntro(start: 8, end: 26),
                audioLanguages: ["English"],
                subtitleLanguages: [],
                anilistID: nil,
                tmdbID: nil,
                episodes: []
            ),
            DemoTitle(
                id: "tt9100003",
                kind: .movie,
                title: "Sintel",
                subtitle: "2010 · Fantasy · 1080p",
                detailLabel: "CC BY 3.0 · Blender Foundation",
                summary: "A lone wanderer crosses rugged peaks and desert ruins on a quest to reunite with her dragon companion Scales.",
                year: 2010,
                genres: ["Fantasy", "Adventure", "Open Movie"],
                rating: 9.0,
                watchStatus: "completed",
                durationSeconds: 52,
                progress: 1.0,
                watched: true,
                watchPath: "/plus/watch/title/movie/tt9100003",
                featuredPath: "/plus/watch/title/movie/tt9100003",
                featuredEpisode: nil,
                streamURL: sintelStream,
                mediaFormat: .mp4,
                posterURL: sintelPoster,
                backdropURL: sintelBackdrop,
                mediaID: "de300000000000000000000000000003",
                mediaInformation: sintelInfo,
                intro: nil,
                audioLanguages: ["English"],
                subtitleLanguages: [],
                anilistID: nil,
                tmdbID: nil,
                episodes: []
            ),
            DemoTitle(
                id: "tt9100004",
                kind: .movie,
                title: "Elephants Dream",
                subtitle: "2006 · Surreal · 11 min",
                detailLabel: "CC BY 2.5 · Orange Open Movie",
                summary: "Proog guides young Emo through a vast, unpredictable machine-city in the very first Blender Foundation Open Movie.",
                year: 2006,
                genres: ["Animation", "Sci-Fi", "Open Movie"],
                rating: 7.9,
                watchStatus: "planned",
                durationSeconds: 654,
                progress: nil,
                watched: false,
                watchPath: "/plus/watch/title/movie/tt9100004",
                featuredPath: "/plus/watch/title/movie/tt9100004",
                featuredEpisode: nil,
                streamURL: edStream,
                mediaFormat: .mp4,
                posterURL: edPoster,
                backdropURL: edBackdrop,
                mediaID: "de300000000000000000000000000004",
                mediaInformation: edInfo,
                intro: nil,
                audioLanguages: ["English"],
                subtitleLanguages: [],
                anilistID: nil,
                tmdbID: nil,
                episodes: []
            ),
            DemoTitle(
                id: "910001",
                kind: .tv,
                title: "Blender Open Anthology",
                subtitle: "Season 1 · 3 Episodes",
                detailLabel: "CC BY · Multi-Episode Series",
                summary: "A curated multi-episode Creative Commons collection showcasing adaptive HLS playback, Skip Intro, and Up Next auto-play.",
                year: 2012,
                genres: ["Anthology", "Sci-Fi", "Animation"],
                rating: 8.8,
                watchStatus: "watching",
                durationSeconds: 596,
                progress: 0.32,
                watched: false,
                watchPath: "/plus/watch/title/tv/910001/1/1",
                featuredPath: "/plus/watch/title/tv/910001/1/1",
                featuredEpisode: 1,
                streamURL: bbbStream,
                mediaFormat: .hls,
                posterURL: tosPoster,
                backdropURL: tosBackdrop,
                mediaID: "de300000000000000000000000000101",
                mediaInformation: bbbInfo,
                intro: LiveIntro(start: 6, end: 24),
                audioLanguages: ["English"],
                subtitleLanguages: [],
                anilistID: nil,
                tmdbID: 910001,
                episodes: seriesEpisodes
            ),
            DemoTitle(
                id: "910002",
                kind: .anime,
                title: "Open Animation Reel",
                subtitle: "2 Episodes · Creative Commons",
                detailLabel: "CC BY · Animated Collection",
                summary: "Independent animated shorts bundled for instant Demo Mode browsing, episode switching, and progress tracking.",
                year: 2010,
                genres: ["Animation", "Fantasy", "Open Movie"],
                rating: 8.7,
                watchStatus: "watching",
                durationSeconds: 654,
                progress: 0.45,
                watched: false,
                watchPath: "/plus/watch/910002/1",
                featuredPath: "/plus/watch/910002/1",
                featuredEpisode: 1,
                streamURL: edStream,
                mediaFormat: .mp4,
                posterURL: sintelPoster,
                backdropURL: edBackdrop,
                mediaID: "de300000000000000000000000000201",
                mediaInformation: edInfo,
                intro: LiveIntro(start: 5, end: 20),
                audioLanguages: ["English"],
                subtitleLanguages: [],
                anilistID: 910002,
                tmdbID: nil,
                episodes: animeEpisodes
            ),
        ]
    }

    public func topShelfEntries() -> [LiveLibraryEntry] {
        titles.filter { !$0.watched }.map(\.libraryEntry)
    }

    public func watchlistEntries() -> [LiveLibraryEntry] {
        titles.prefix(4).enumerated().map { index, item in
            LiveLibraryEntry(
                homeTitleID: String(item.anilistID ?? item.tmdbID ?? (910001 + index)),
                title: item.title,
                note: item.subtitle,
                watchPath: nil,
                posterURL: item.posterURL,
                backdropURL: item.backdropURL,
                summary: item.summary,
                year: item.year,
                genres: item.genres
            )
        }
    }

    public func pass(forWatchPath path: String) -> LiveTestPass? {
        for title in titles {
            if title.episodes.isEmpty, title.watchPath == path {
                let target: LibraryTarget = switch title.kind {
                case .movie: .movie(imdbID: title.id)
                case .tv: .tv(tmdbID: title.tmdbID ?? 910001, season: 1, episode: 1)
                case .anime: .anime(anilistID: title.anilistID ?? 910002, season: 1, episode: 1)
                case .cloud: .movie(imdbID: title.id)
                }
                guard let identity = LibraryIdentity(
                    libraryID: Self.libraryID, target: target, mediaVersion: title.mediaID + title.mediaID
                ) else { continue }
                return LiveTestPass.demo(
                    identity: identity,
                    title: title.title,
                    mediaID: title.mediaID,
                    mediaURL: title.streamURL,
                    format: title.mediaFormat,
                    duration: Double(title.durationSeconds),
                    position: 0,
                    episodeTitle: nil,
                    episodeName: nil,
                    episodeSummary: title.summary,
                    nextWatchPath: nil,
                    audioLanguages: title.audioLanguages,
                    subtitleLanguages: title.subtitleLanguages,
                    mediaInformation: title.mediaInformation,
                    intro: title.intro,
                    watchPath: path
                )
            }
            if let ep = title.episodes.first(where: { $0.watchPath == path }) {
                let target: LibraryTarget = title.kind == .tv
                    ? .tv(tmdbID: title.tmdbID ?? 910001, season: ep.season, episode: ep.episode)
                    : .anime(anilistID: title.anilistID ?? 910002, season: ep.season, episode: ep.episode)
                guard let identity = LibraryIdentity(
                    libraryID: Self.libraryID, target: target, mediaVersion: ep.mediaID + ep.mediaID
                ) else { continue }
                return LiveTestPass.demo(
                    identity: identity,
                    title: title.title,
                    mediaID: ep.mediaID,
                    mediaURL: ep.streamURL,
                    format: ep.mediaFormat,
                    duration: Double(ep.durationSeconds),
                    position: 0,
                    episodeTitle: ep.note,
                    episodeName: ep.episodeTitle,
                    episodeSummary: ep.summary,
                    nextWatchPath: ep.nextWatchPath,
                    audioLanguages: ep.audioLanguages,
                    subtitleLanguages: ep.subtitleLanguages,
                    mediaInformation: ep.mediaInformation,
                    intro: ep.intro,
                    watchPath: path
                )
            }
        }
        return nil
    }

    public func details(forPath path: String) -> LiveLibraryDetails? {
        for title in titles {
            if title.episodes.isEmpty, title.watchPath == path {
                return LiveLibraryDetails(
                    title: title.title,
                    episodeTitle: "",
                    episodeNumber: nil,
                    note: title.subtitle,
                    summary: title.summary,
                    artwork: title.backdropURL.absoluteString
                )
            }
            if let ep = title.episodes.first(where: { $0.watchPath == path }) {
                return LiveLibraryDetails(
                    title: title.title,
                    episodeTitle: ep.episodeTitle,
                    episodeNumber: ep.episode,
                    note: ep.note,
                    summary: ep.summary,
                    artwork: ep.artworkPath
                )
            }
        }
        return nil
    }

    public func episodeArtworkURL(forPath path: String) -> URL? {
        for title in titles {
            if let ep = title.episodes.first(where: { $0.artworkPath == path }) {
                return ep.backdropURL
            }
        }
        return nil
    }

    public static func isAllowedArtworkURL(_ url: URL) -> Bool {
        guard url.scheme?.lowercased() == "https",
              let host = url.host?.lowercased(),
              allowedArtworkHosts.contains(host)
        else { return false }
        return true
    }
}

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
        LayoutRowState(id: "continue-movies", label: "Continue Watching · Movies", hidden: false),
        LayoutRowState(id: "continue-tv", label: "Continue Watching · Series", hidden: false),
        LayoutRowState(id: "continue-anime", label: "Continue Watching · Animation", hidden: false),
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
        provider.titles.enumerated().compactMap { index, item in
            let status = trackedStatuses[item.id] ?? item.watchStatus
            guard status == "planned" else { return nil }
            return LiveLibraryEntry(
                homeTitleID: String(item.anilistID ?? item.tmdbID ?? (910001 + index)),
                title: item.title,
                note: item.subtitle,
                watchPath: nil,
                posterURL: item.posterURL,
                backdropURL: item.backdropURL,
                summary: item.summary,
                year: item.year,
                genres: item.genres
            )
        }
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
                LayoutRowState(id: "continue-movies", label: "Continue Watching · Movies", hidden: false),
                LayoutRowState(id: "continue-tv", label: "Continue Watching · Series", hidden: false),
                LayoutRowState(id: "continue-anime", label: "Continue Watching · Animation", hidden: false),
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
        if let epPath = entry.episodeArtwork, let epURL = provider.episodeArtworkURL(forPath: epPath) {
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

    private func homeCardDictionary(for title: DemoCatalogProvider.DemoTitle) -> [String: Any] {
        var dict: [String: Any] = [
            "id": title.id,
            "domain": title.kind.rawValue,
            "title": title.title,
            "title_id": title.id,
            "subtitle": title.subtitle,
            "detail_label": title.detailLabel,
            "progress": [
                "percent": title.progress.map { Int(($0 * 100).rounded()) } as Any,
                "remaining_label": title.watched ? "Completed" : (title.progress != nil ? "In progress" : "Ready to watch"),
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
