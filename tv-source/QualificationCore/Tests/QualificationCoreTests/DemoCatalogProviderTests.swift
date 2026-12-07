import Foundation
import XCTest
@testable import QualificationCore

final class DemoCatalogProviderTests: XCTestCase {
    private struct TestHomeProjection: Decodable {
        struct Banner: Decodable {
            struct Artwork: Decodable {
                let landscape: String?
                let poster: String?
            }
            let title: String
            let mediaDetail: String?
            let artwork: Artwork?

            enum CodingKeys: String, CodingKey {
                case title
                case mediaDetail = "media_detail"
                case artwork
            }
        }

        struct Row: Decodable {
            struct Card: Decodable {
                let id: String
                let domain: String
                let title: String
                let playURL: String?

                enum CodingKeys: String, CodingKey {
                    case id, domain, title
                    case playURL = "play_url"
                }
            }
            let id: String
            let label: String
            let cards: [Card]
        }

        struct Layout: Decodable {
            struct RowState: Decodable {
                let id: String
                let label: String
                let hidden: Bool
                let first: Bool
                let last: Bool
            }
            let rows: [RowState]
            let spotlightDomain: String

            enum CodingKeys: String, CodingKey {
                case rows
                case spotlightDomain = "spotlight_domain"
            }
        }

        let banner: Banner
        let rows: [Row]
        let layout: Layout
    }

    func testCatalogCoversAllKindsWithSafeHTTPSAssets() {
        let provider = DemoCatalogProvider.shared
        let kinds = Set(provider.titles.map(\.kind))
        XCTAssertTrue(kinds.contains(.movie))
        XCTAssertTrue(kinds.contains(.tv))
        XCTAssertTrue(kinds.contains(.anime))

        let forbidden = ["debrid", "real-debrid", "torrent", "riven", "seerr", "radarr", "sonarr", "anime.jhinx.dev"]
        for title in provider.titles {
            let corpus = "\(title.title) \(title.subtitle) \(title.summary) \(title.streamURL.absoluteString)".lowercased()
            for term in forbidden {
                XCTAssertFalse(corpus.contains(term), "Unexpected term \(term) in \(title.title)")
            }
            XCTAssertEqual(title.streamURL.scheme, "https")
            XCTAssertEqual(title.posterURL.scheme, "https")
            XCTAssertEqual(title.backdropURL.scheme, "https")
            XCTAssertTrue(DemoCatalogProvider.isAllowedArtworkURL(title.posterURL))
            XCTAssertTrue(DemoCatalogProvider.isAllowedArtworkURL(title.backdropURL))
        }

        XCTAssertFalse(DemoCatalogProvider.isAllowedArtworkURL(URL(string: "http://peach.blender.org/a.png")!))
        XCTAssertFalse(DemoCatalogProvider.isAllowedArtworkURL(URL(string: "https://example.invalid/a.png")!))
    }

    func testFallbackPNGHeadersAreValidRGB() {
        let pngMagic: [UInt8] = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]
        let poster = Array(DemoCatalogProvider.fallbackPosterPNG)
        let backdrop = Array(DemoCatalogProvider.fallbackBackdropPNG)
        XCTAssertTrue(poster.starts(with: pngMagic))
        XCTAssertTrue(backdrop.starts(with: pngMagic))
        XCTAssertEqual(poster[19], 20) // width 20
        XCTAssertEqual(poster[23], 30) // height 30
        XCTAssertEqual(poster[25], 2)  // RGB color type 2
        XCTAssertEqual(backdrop[19], 32) // width 32
        XCTAssertEqual(backdrop[23], 18) // height 18
        XCTAssertEqual(backdrop[25], 2)  // RGB color type 2
    }

    func testDemoClientProfileLibrariesAndHomeMutations() async throws {
        let client = LiveLibraryClient.demo()
        XCTAssertTrue(client.isDemo)
        XCTAssertEqual(client.expiresAt, .distantFuture)

        let profile = try await client.profile()
        XCTAssertEqual(profile.name, "Demo Viewer")
        XCTAssertFalse(profile.hasAvatar)

        let libraries = try await client.libraries()
        XCTAssertEqual(libraries.count, 1)
        XCTAssertEqual(libraries[0].id, DemoCatalogProvider.libraryID)
        XCTAssertEqual(libraries[0].kind, .personal)
        let household = LiveLibraryOption(id: DemoCatalogProvider.libraryID, name: "Shared", kind: .household)
        XCTAssertNil(client.selecting(household).selectedLibrary)

        let initialHome = try await client.homeProjection(as: TestHomeProjection.self)
        XCTAssertEqual(initialHome.layout.spotlightDomain, "auto")
        XCTAssertFalse(initialHome.rows.isEmpty)

        _ = try await client.setSpotlightDomain("anime")
        try await client.editHome(action: "remove", target: "recently-added")
        let mutatedHome = try await client.homeProjection(as: TestHomeProjection.self)
        XCTAssertEqual(mutatedHome.layout.spotlightDomain, "anime")
        XCTAssertFalse(mutatedHome.rows.contains { $0.id == "recently-added" })

        try await client.saveHomeLayout(
            rows: [
                (id: "recently-added", hidden: false),
                (id: "continue-tv", hidden: false),
            ],
            spotlightDomain: "tv"
        )
        let savedHome = try await client.homeProjection(as: TestHomeProjection.self)
        XCTAssertEqual(savedHome.layout.spotlightDomain, "tv")
        XCTAssertEqual(savedHome.rows.first?.id, "recently-added")

        try await client.editHome(action: "reset")
        let resetHome = try await client.homeProjection(as: TestHomeProjection.self)
        XCTAssertEqual(resetHome.layout.spotlightDomain, "auto")
    }

    func testDemoClientSeriesPlaybackNextEpisodeAndDetails() async throws {
        let client = LiveLibraryClient.demo()
        let tvPage = try await client.page(kind: .tv, title: nil, offset: 0)
        let series = try XCTUnwrap(tvPage.items.first)
        let episodes = try await client.page(kind: .tv, title: series, offset: 0)
        XCTAssertGreaterThanOrEqual(episodes.items.count, 2)

        let ep1 = episodes.items[0]
        let pass1 = try await client.play(ep1)
        XCTAssertFalse(pass1.supportsResumeSync)
        XCTAssertFalse(pass1.supportsAccessCheck)
        XCTAssertEqual(pass1.format, .hls)
        XCTAssertNotNil(pass1.nextWatchPath)
        XCTAssertEqual(pass1.intro?.contains(10), true)

        let refreshed = try await client.refreshPlayback(pass1)
        XCTAssertEqual(refreshed.mediaURL, pass1.mediaURL)

        let pass2 = try await client.nextEpisode(after: pass1)
        XCTAssertNotEqual(pass2.mediaID, pass1.mediaID)
        XCTAssertTrue(pass1.card.identity.target.isImmediatelyBefore(pass2.card.identity.target))

        let details = try await client.details(path: try XCTUnwrap(ep1.watchPath))
        XCTAssertFalse(details.title.isEmpty)
        XCTAssertEqual(details.episodeNumber, 1)

        let accessLoss = try await client.playbackAccessLoss(for: pass1)
        XCTAssertNil(accessLoss)
        let renewed = try await client.renewed()
        XCTAssertTrue(renewed.isDemo)
        try await client.unlink()
        await client.release(pass1)
    }

    func testDemoClientDiscoveryTrackingWatchlistAndTopShelf() async throws {
        let client = LiveLibraryClient.demo()
        let discovery = try await client.recommendations(.movies)
        XCTAssertEqual(discovery.category, "movies")
        XCTAssertFalse(discovery.rows.isEmpty)

        let search = try await client.searchCatalog("Bunny")
        XCTAssertTrue(search.rows.flatMap(\.cards).contains { $0.title.contains("Bunny") })

        let tracked = try await client.trackTitle(
            kind: "movie",
            mediaID: 910003,
            title: "Sintel",
            status: "planned"
        )
        XCTAssertEqual(tracked.status, "ok")
        XCTAssertEqual(tracked.trackerStatus, "demo")
        XCTAssertEqual(tracked.savedToWatchlist, true)

        let watchlist = try await client.watchlist()
        XCTAssertEqual(watchlist.count, 4)
        XCTAssertEqual(Set(watchlist.map(\.id)).count, watchlist.count)
        XCTAssertFalse(DemoCatalogProvider.shared.topShelfEntries().isEmpty)

        let avatarErrorExpectation: Error?
        do {
            _ = try await client.profileAvatar()
            avatarErrorExpectation = nil
        } catch {
            avatarErrorExpectation = error
        }
        XCTAssertNotNil(avatarErrorExpectation)
    }
}
