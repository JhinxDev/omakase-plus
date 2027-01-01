import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
import XCTest
@testable import QualificationCore

private let stubToken = String(repeating: "t", count: 43)

/// The iPhone-facing pieces of the shared client: pairing as an iPhone, renewing a
/// device credential, saving a Home layout and fetching request posters.
final class LiveLibraryPhoneClientTests: XCTestCase {
    private var token: String { stubToken }
    private let base = "/plus/api/native-tv-test/v1/library/"

    @MainActor
    func testPairingAsAnIPhoneSendsItsKindAndAppleTVStaysTheDefault() async throws {
        let session = StubProtocol.session(host: "pair") { _ in
            .init(status: 200, body: #"{"device_token":"\#(stubToken)","user_code":"XMKT-YJPR","expires_in":300}"#)
        }
        _ = try await LiveLibraryClient.startPairing(server: "https://pair.example.invalid",
                                                     kind: "iphone", session: session)
        _ = try await LiveLibraryClient.startPairing(server: "https://pair.example.invalid", session: session)
        let seen = StubProtocol.requests(host: "pair")
        XCTAssertEqual(seen.map(\.method), ["POST", "POST"])
        XCTAssertEqual(seen[0].url.query, "kind=iphone")
        XCTAssertNil(seen[1].url.query)
        do {
            _ = try await LiveLibraryClient.startPairing(server: "https://pair.example.invalid",
                                                         kind: "x&y=1", session: session)
            XCTFail("A hostile device kind must not reach the URL")
        } catch FixtureConnectionError.invalidOrigin {}
    }

    @MainActor
    func testRenewalCarriesTheServerExpiryAndKeepsTheSelectedLibrary() async throws {
        let session = StubProtocol.session(host: "renew") { _ in .init(status: 200, body: #"{"expires_in":2000000}"#) }
        let option = try JSONDecoder().decode(
            LiveLibraryOption.self,
            from: Data(#"{"id":"\#(String(repeating: "a", count: 32))","name":"Home","kind":"household"}"#.utf8)
        )
        let old = try client(host: "renew", session: session, lifetime: -60).selecting(option)
        let renewed = try await old.renewed()
        XCTAssertEqual(renewed.credential.token, token)
        XCTAssertEqual(renewed.selectedLibrary, option)
        XCTAssertEqual(renewed.expiresAt.timeIntervalSinceNow, 2_000_000, accuracy: 30)
        let seen = try XCTUnwrap(StubProtocol.requests(host: "renew").first)
        XCTAssertEqual(seen.method, "GET")
        XCTAssertEqual(seen.authorization, "Bearer " + token)
        XCTAssertEqual(seen.url.path, base + "device")
    }

    @MainActor
    func testRenewalFailuresAreDistinguishable() async throws {
        for (host, status, expected) in [("r401", 401, "unauthorized"), ("r202", 202, "rejected")] {
            let session = StubProtocol.session(host: host) { _ in .init(status: status, body: "{}") }
            do {
                _ = try await client(host: host, session: session, lifetime: 100).renewed()
                XCTFail("Renewal should fail for \(status)")
            } catch FixtureConnectionError.unauthorized {
                XCTAssertEqual(expected, "unauthorized")
            } catch FixtureConnectionError.requestRejected {
                XCTAssertEqual(expected, "rejected")
            }
        }
        let silly = StubProtocol.session(host: "rbad") { _ in .init(status: 200, body: #"{"expires_in":99999999}"#) }
        do {
            _ = try await client(host: "rbad", session: silly, lifetime: 100).renewed()
            XCTFail("An implausible expiry must be refused")
        } catch FixtureConnectionError.invalidResponse {}
    }

    @MainActor
    func testSavingAHomeLayoutPostsOrderedRows() async throws {
        let session = StubProtocol.session(host: "layout") { _ in .init(status: 200, body: #"{"layout":[]}"#) }
        try await client(host: "layout", session: session, lifetime: 1000)
            .saveHomeLayout(rows: [("continue-tv", false), ("continue-anime", true)])
        let seen = try XCTUnwrap(StubProtocol.requests(host: "layout").first)
        XCTAssertEqual(seen.method, "POST")
        XCTAssertEqual(seen.url.path, base + "home/layout")
        XCTAssertEqual(seen.authorization, "Bearer " + token)
        let body = try JSONSerialization.jsonObject(with: try XCTUnwrap(seen.body)) as? [String: [[String: Any]]]
        XCTAssertEqual(body?["rows"]?.map { $0["id"] as? String }, ["continue-tv", "continue-anime"])
        XCTAssertEqual(body?["rows"]?.map { $0["hidden"] as? Bool }, [false, true])
    }

    func testRequestsDecodeWithAndWithoutAPoster() throws {
        func decode(_ extra: String) throws -> LiveTitleRequest {
            let json = #"{"kind":"movie","title_id":"tt1","title":"T","state":"active","label":"L","detail":""\#(extra)}"#
            return try JSONDecoder().decode(LiveTitleRequest.self, from: Data(json.utf8))
        }
        XCTAssertNil(try decode("").poster)
        XCTAssertNil(try decode(#","poster":null"#).poster)
        XCTAssertEqual(try decode(#","poster":"artwork/3/poster""#).poster, "artwork/3/poster")
    }

    @MainActor
    func testRequestPostersAreFetchedOnlyFromTrustedTargets() async throws {
        let session = StubProtocol.session(hosts: ["art", "image"]) { _ in .init(status: 200, body: "IMG") }
        let live = try client(host: "art", session: session, lifetime: 1000)
        func request(_ poster: String?) throws -> LiveTitleRequest {
            let payload: [String: String?] = [
                "kind": "anime", "title_id": "1", "title": "T",
                "state": "active", "label": "L", "detail": "", "poster": poster,
            ]
            return try JSONDecoder().decode(LiveTitleRequest.self, from: JSONEncoder().encode(payload))
        }
        let trusted = try await live.requestArtwork(request("artwork/12/poster"))
        XCTAssertEqual(trusted, Data("IMG".utf8))
        let tmdb = try await live.requestArtwork(request("https://image.tmdb.org/t/p/w342/abc_123.jpg"))
        XCTAssertEqual(tmdb, Data("IMG".utf8))
        for hostile in [nil, "https://evil.example/p.jpg", "artwork/0/poster", "http://image.tmdb.org/t/p/w342/a.jpg",
                        "artwork/12/poster/../x", "artwork/12/poster\n",
                        "https://image.tmdb.org/t/p/w342/../a.jpg", "https://image.tmdb.org/t/p/w342/not-an-image"] {
            let result = try await live.requestArtwork(request(hostile))
            XCTAssertNil(result, "\(hostile ?? "nil") must not be fetched")
        }
        let artRequests = StubProtocol.requests(host: "art")
        let tmdbRequests = StubProtocol.requests(host: "image")
        XCTAssertEqual(artRequests.map(\.url.path), [base + "artwork/12/poster"])
        XCTAssertEqual(tmdbRequests.map(\.url.path), ["/t/p/w342/abc_123.jpg"])
        XCTAssertEqual(artRequests[0].authorization, "Bearer " + token)
        XCTAssertNil(tmdbRequests[0].authorization)
    }

    @MainActor
    func testPersonalRequestsAndRequestArtworkDoNotSendHouseholdScope() async throws {
        let session = StubProtocol.session(host: "personal") { req in
            if req.url?.path.hasSuffix("/requests") == true {
                return .init(
                    status: 200,
                    body: #"{"categories":[{"key":"active","title":"Active","requests":[]},{"key":"attention","title":"Attention","requests":[]},{"key":"history","title":"History","requests":[]}]}"#
                )
            }
            return .init(status: 200, body: "IMG")
        }
        let option = try JSONDecoder().decode(
            LiveLibraryOption.self,
            from: Data(#"{"id":"\#(String(repeating: "b", count: 32))","name":"Home","kind":"household"}"#.utf8)
        )
        let scopedClient = try client(host: "personal", session: session, lifetime: 1000).selecting(option)
        _ = try await scopedClient.requests()
        let req = try JSONDecoder().decode(
            LiveTitleRequest.self,
            from: Data(#"{"kind":"anime","title_id":"1","title":"T","state":"active","label":"L","detail":"","poster":"artwork/9/poster"}"#.utf8)
        )
        _ = try await scopedClient.requestArtwork(req)
        _ = try await scopedClient.homeArtwork("artwork/9/poster")
        let seen = StubProtocol.requests(host: "personal")
        XCTAssertEqual(seen.count, 3)
        XCTAssertNil(seen[0].url.query)
        XCTAssertNil(seen[1].url.query)
        XCTAssertEqual(seen[2].url.query, "library_id=" + option.id)
    }

    @MainActor
    func testSpotlightAndContinueWatchingMutationsSendCanonicalEndpoints() async throws {
        let session = StubProtocol.session(host: "home") { req in
            if req.url?.path.hasSuffix("/home/layout") == true {
                return .init(status: 200, body: #"{"status":"ok","spotlight_domain":"movie"}"#)
            }
            if req.url?.path.hasSuffix("/home/continue/hide") == true {
                return .init(status: 200, body: #"{"ok":true}"#)
            }
            return .init(
                status: 200,
                body: #"{"status":"ok","watch_status":"completed","detail":"Saved","progress":12,"score":null}"#
            )
        }
        let homeClient = try client(host: "home", session: session, lifetime: 1000)
        let saved = try await homeClient.setSpotlightDomain("movie")
        let savedJSON = try JSONSerialization.jsonObject(with: saved) as? [String: String]
        XCTAssertEqual(savedJSON?["spotlight_domain"], "movie")
        try await homeClient.hideContinueWatching(domain: "movie", cardID: "tt1234567")
        let tracked = try await homeClient.trackTitle(
            kind: "anime",
            mediaID: 204389,
            title: "Synthetic Series",
            status: "completed",
            progress: 12,
            episodeTotal: 12
        )
        XCTAssertEqual(tracked.watchStatus, "completed")
        let seen = StubProtocol.requests(host: "home")
        XCTAssertEqual(seen.count, 3)
        XCTAssertEqual(seen[0].url.path, base + "home/layout")
        XCTAssertEqual(seen[1].url.path, base + "home/continue/hide")
        XCTAssertEqual(seen[2].url.path, base + "track")
    }

    @MainActor
    func testEnrichedRecommendationRequestLibraryEntryAndTracking() async throws {
        let recJSON = #"""
        {
            "id": "154587",
            "kind": "anime",
            "title": "Frieren",
            "can_request": true,
            "year": 2023,
            "format": "Anime series",
            "episodes": 28,
            "score": 93.0,
            "score_label": "AniList",
            "genres": ["Adventure", "Fantasy"],
            "airing": false,
            "trailer_id": "ZEf268R5pP0",
            "owned": false,
            "saved": true,
            "watch_status": "planned"
        }
        """#
        let rec = try JSONDecoder().decode(LiveRecommendation.self, from: Data(recJSON.utf8))
        XCTAssertEqual(rec.year, 2023)
        XCTAssertEqual(rec.genres, ["Adventure", "Fantasy"])
        XCTAssertEqual(rec.youtubeTrailerURL?.absoluteString, "https://www.youtube.com/watch?v=ZEf268R5pP0")
        XCTAssertEqual(rec.trackMediaID, 154587)

        let badRec = LiveRecommendation(id: "1", kind: "movie", title: "Bad", trailerID: "bad/../id")
        XCTAssertNil(badRec.youtubeTrailerURL)

        let reqJSON = #"""
        {
            "kind": "tv",
            "title_id": "153312",
            "title": "Tulsa King",
            "state": "partial",
            "label": "4 / 39 Ready",
            "detail": "4 episodes ready",
            "release_year": 2022,
            "library_id": "153312",
            "episodes_ready": 4,
            "episodes_expected": 39
        }
        """#
        let req = try JSONDecoder().decode(LiveTitleRequest.self, from: Data(reqJSON.utf8))
        XCTAssertTrue(req.isReadyInLibrary)
        XCTAssertEqual(req.releaseYear, 2022)
        XCTAssertEqual(req.episodeProgressRatio ?? 0, 4.0 / 39.0, accuracy: 0.001)

        let origin = try FixtureOrigin("https://track.example.invalid")
        let url = try XCTUnwrap(LiveLibraryClient.pageRequestURL(origin: origin, kind: .movie, title: nil, offset: 0, view: .watched))
        XCTAssertEqual(url.query, "kind=movie&offset=0&view=watched")

        let session = StubProtocol.session(host: "track") { _ in
            .init(status: 200, body: #"{"status":"ok","local_saved":true,"tracker_status":"synced","watch_status":"completed","remove_from_for_you":true,"detail":"Saved"}"#)
        }
        let tracked = try await client(host: "track", session: session, lifetime: 1000)
            .trackTitle(kind: "anime", mediaID: 154587, title: "Frieren", status: "completed", progress: 28, episodeTotal: 28, score: 9.5)
        XCTAssertEqual(tracked.trackerStatus, "synced")
        XCTAssertEqual(tracked.removeFromForYou, true)
    }

    func testHomeSpotlightContinueHideTMDBSizingAndEpisodeArtwork() async throws {
        let resized = LiveLibraryClient.sizedTMDBURL("https://image.tmdb.org/t/p/original/abc_123.jpg", width: "w500")
        XCTAssertEqual(resized?.absoluteString, "https://image.tmdb.org/t/p/w500/abc_123.jpg")
        XCTAssertNil(LiveLibraryClient.sizedTMDBURL("https://example.invalid/t/p/original/abc.jpg", width: "w500"))

        let session = StubProtocol.session(host: "homeactions") { request in
            if request.url?.path.hasSuffix("/home/layout") == true {
                return .init(status: 200, body: #"{"layout":{"rows":[],"spotlight_domain":"anime"}}"#)
            }
            if request.url?.path.hasSuffix("/home/continue/hide") == true {
                return .init(status: 200, body: #"{"ok":true}"#)
            }
            return .init(status: 200, body: "webp-bytes")
        }
        let api = try client(host: "homeactions", session: session, lifetime: 1000)
        _ = try await api.setSpotlightDomain("anime")
        try await api.hideContinueWatching(domain: "anime", cardID: "continue-anime-7697")
        let epData = try await api.homeArtwork("episode-artwork/anime/7697/2/5")
        XCTAssertEqual(epData, Data("webp-bytes".utf8))

        let seen = StubProtocol.requests(host: "homeactions")
        XCTAssertTrue(seen.contains { $0.method == "POST" && $0.url.path.hasSuffix("/home/layout") })
        XCTAssertTrue(seen.contains { $0.method == "POST" && $0.url.path.hasSuffix("/home/continue/hide") })
        XCTAssertTrue(seen.contains { $0.url.path.hasSuffix("/episode-artwork/anime/7697/2/5") })

        let reqJSON = #"{"identity":"anime:195571:1","kind":"anime","title_id":"195571","title":"Mask","state":"searching","label":"Requested","detail":"Waiting","release_status":"RELEASING","next_airing_at":1796459400}"#
        let req = try JSONDecoder().decode(LiveTitleRequest.self, from: Data(reqJSON.utf8))
        XCTAssertEqual(req.releaseStatus, "RELEASING")
        XCTAssertEqual(req.nextAiringAt, 1796459400)
    }

    @MainActor
    func testLiveTrackOptionsAndCatalogSearch429RetryAndDemoWatchlist() async throws {
        XCTAssertTrue(LiveTrackStatus.options(for: "movie").contains(.planned))
        XCTAssertTrue(LiveTrackStatus.options(for: "tv").contains(.planned))
        XCTAssertTrue(LiveTrackStatus.options(for: "anime").contains(.planned))

        let attemptLock = NSLock()
        nonisolated(unsafe) var attempts = 0
        let session = StubProtocol.session(host: "searchretry") { _ in
            let current = attemptLock.withLock {
                attempts += 1
                return attempts
            }
            if current == 1 {
                return .init(
                    status: 429,
                    body: #"{"detail":"Search is already running."}"#,
                    headers: ["Retry-After": "1"]
                )
            }
            return .init(
                status: 200,
                body: #"{"category":"all","rows":[{"key":"tv","title":"TV Shows","cards":[{"id":"1396","kind":"tv","title":"Breaking Bad","can_request":true,"saved":false,"owned":false}]}],"requests":[]}"#
            )
        }
        let api = try client(host: "searchretry", session: session, lifetime: 1000)
        let page = try await api.searchCatalog("Breaking Bad")
        XCTAssertEqual(page.rows.first?.cards.first?.title, "Breaking Bad")
        XCTAssertEqual(StubProtocol.requests(host: "searchretry").count, 2)

        let demo = LiveLibraryClient.demo()
        let movieResult = try await demo.trackTitle(
            kind: "movie",
            mediaID: 27205,
            imdbID: "tt1375666",
            title: "Inception",
            status: LiveTrackStatus.planned.rawValue
        )
        XCTAssertEqual(movieResult.status, "ok")
        XCTAssertEqual(movieResult.savedToWatchlist, true)
        XCTAssertEqual(movieResult.removeFromForYou, false)

        let tvResult = try await demo.trackTitle(
            kind: "tv",
            mediaID: 1396,
            title: "Breaking Bad",
            status: LiveTrackStatus.planned.rawValue
        )
        XCTAssertEqual(tvResult.status, "ok")
        XCTAssertEqual(tvResult.savedToWatchlist, true)
        XCTAssertEqual(tvResult.removeFromForYou, false)
    }

    @MainActor
    func testUnifiedWatchlistFilterCatalogRemoveArtworkAndDemo() async throws {
        XCTAssertEqual(LiveLibraryViewFilter.watchlist.label, "Watchlist")
        let origin = try FixtureOrigin("https://wl.example.invalid")
        let catalogURL = try XCTUnwrap(
            LiveLibraryClient.pageRequestURL(origin: origin, kind: .tv, title: nil, offset: 0, view: .watchlist)
        )
        XCTAssertEqual(catalogURL.query, "kind=tv&offset=0&view=watchlist")

        let session = StubProtocol.session(host: "wl") { request in
            let path = request.url?.path ?? ""
            if path.hasSuffix("/watchlist/all") {
                return .init(
                    status: 200,
                    body: #"""
                    {
                        "category": "watchlist",
                        "rows": [
                            {
                                "key": "anime",
                                "title": "Anime",
                                "cards": [
                                    {
                                        "id": "5114",
                                        "kind": "anime",
                                        "title": "Fullmetal Alchemist",
                                        "can_request": true,
                                        "owned": false,
                                        "saved": true,
                                        "watch_status": "planned"
                                    }
                                ]
                            }
                        ],
                        "requests": [],
                        "warnings": []
                    }
                    """#
                )
            }
            if path.hasSuffix("/watchlist/5114/poster") {
                return .init(status: 200, body: "poster-bytes")
            }
            if path.hasSuffix("/watchlist/remove") {
                return .init(status: 200, body: #"{"status":"ok","removed":true}"#)
            }
            return .init(status: 404, body: "{}")
        }

        let api = try client(host: "wl", session: session, lifetime: 1000)
        let page = try await api.watchlistCatalog()
        XCTAssertEqual(page.category, "watchlist")
        XCTAssertEqual(page.rows.first?.cards.first?.title, "Fullmetal Alchemist")

        if let card = page.rows.first?.cards.first {
            let poster = try await api.recommendationArtwork(card)
            XCTAssertEqual(poster, Data("poster-bytes".utf8))
        }

        // Untrusted scheme/host must still be rejected even for numeric anime IDs.
        let hostile = LiveRecommendation(
            id: "5114",
            kind: "anime",
            title: "Evil",
            posterURL: URL(string: "http://evil.example/poster.jpg")
        )
        let rejectedPoster = try await api.recommendationArtwork(hostile)
        XCTAssertNil(rejectedPoster)

        try await api.removeFromWatchlist(kind: "anime", id: "5114")
        let seen = StubProtocol.requests(host: "wl")
        XCTAssertTrue(seen.contains { $0.method == "POST" && $0.url.path.hasSuffix("/watchlist/remove") })

        // Demo Mode unified watchlist + remove + library view filter.
        let demo = LiveLibraryClient.demo()
        let demoWatchlist = try await demo.watchlistCatalog()
        let initialCards = demoWatchlist.rows.flatMap(\.cards)
        XCTAssertFalse(initialCards.isEmpty)
        let demoFilterPage = try await demo.page(kind: .movie, title: nil, offset: 0, view: .watchlist)
        XCTAssertTrue(demoFilterPage.continueWatching?.isEmpty ?? true)

        if let first = initialCards.first {
            try await demo.removeFromWatchlist(kind: first.kind, id: first.id)
            let updatedCards = try await demo.watchlistCatalog().rows.flatMap(\.cards)
            XCTAssertFalse(updatedCards.contains { $0.key == first.key })
        }
    }

    @MainActor
    func testARatingSendsTheStatusAndProgressTheServerHasNow() async throws {
        let session = StubProtocol.session(host: "rate") { request in
            if request.url?.path.hasSuffix("/catalog") == true {
                return .init(status: 200, body: #"{"items":[{"id":"7","title":"Show","note":"","watch_status":"watching","progress_episodes":5,"episode_total":12,"anilist_id":101}]}"#)
            }
            return .init(status: 200, body: #"{"status":"ok","watch_status":"watching","progress":5,"detail":"Saved."}"#)
        }
        let live = try client(host: "rate", session: session, lifetime: 100)
        // The entry on screen is older: it was loaded before the last episodes were watched.
        let shown = LiveLibraryEntry(homeTitleID: "7", title: "Show", note: "", watchPath: nil,
                                     watchStatus: "unwatched", anilistID: 101,
                                     progressEpisodes: 1, episodeTotal: 12)
        let outcome = try await live.rate(shown, kind: .anime, score: 8.5)
        guard case .saved = outcome else { return XCTFail("The rating should be saved") }
        let post = try XCTUnwrap(StubProtocol.requests(host: "rate").last)
        XCTAssertEqual(post.method, "POST")
        XCTAssertEqual(post.url.path, base + "track")
        let body = try XCTUnwrap(
            JSONSerialization.jsonObject(with: XCTUnwrap(post.body)) as? [String: Any]
        )
        XCTAssertEqual(body["status"] as? String, "watching")
        XCTAssertEqual(body["progress"] as? Int, 5)
        XCTAssertEqual(body["score"] as? Double, 8.5)
    }

    @MainActor
    func testARatingForSomethingNotStartedSendsNothing() async throws {
        let session = StubProtocol.session(host: "norate") { _ in
            .init(status: 200, body: #"{"items":[{"id":"7","title":"Show","note":"","watch_status":"unwatched","progress_episodes":0}]}"#)
        }
        let live = try client(host: "norate", session: session, lifetime: 100)
        let shown = LiveLibraryEntry(homeTitleID: "7", title: "Show", note: "", watchPath: nil)
        let outcome = try await live.rate(shown, kind: .anime, score: 8)
        XCTAssertEqual(outcome, .refused(LiveRatingPlan.markFirst))
        XCTAssertEqual(StubProtocol.requests(host: "norate").map(\.method), ["GET"])
    }

    @MainActor
    func testEpisodesAfterTheFirstThirtyAreReadAndPlayFindsTheNextOne() async throws {
        let session = StubProtocol.session(host: "episodes") { request in
            let offset = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)?
                .queryItems?.first { $0.name == "offset" }?.value.flatMap(Int.init) ?? 0
            let numbers = Array((offset + 1)...min(offset + 30, 62))
            let items = numbers.map { number in
                #"{"id":"\#(number)","title":"Episode \#(number)","note":"","watch_path":"/plus/watch/7/\#(number)","watched":\#(number <= 40)}"#
            }.joined(separator: ",")
            let next = offset + 30 < 62 ? String(offset + 30) : "null"
            return .init(status: 200, body: #"{"items":[\#(items)],"next_offset":\#(next)}"#)
        }
        let live = try client(host: "episodes", session: session, lifetime: 100)
        let title = LiveLibraryEntry(homeTitleID: "7", title: "Long Show", note: "", watchPath: nil)
        let first = try await live.page(kind: .anime, title: title, offset: 0)
        XCTAssertNil(LiveEpisodeList.unfinished(in: first.items))
        let all = try await live.allEpisodes(kind: .anime, title: title, season: nil, after: first)
        XCTAssertEqual(all.map(\.id), (1...62).map(String.init))
        XCTAssertEqual(LiveEpisodeList.unfinished(in: all)?.id, "41")
        XCTAssertEqual(StubProtocol.requests(host: "episodes").count, 3)
    }

    func testOpeningATitleOutwaitsTheServer() async throws {
        let session = StubProtocol.session(host: "opening") { _ in .init(status: 503, body: "{}") }
        let entry = LiveLibraryEntry(homeTitleID: "7", title: "Film", note: "", watchPath: "/plus/watch/7")
        do {
            _ = try await client(host: "opening", session: session, lifetime: 3600).play(entry)
            XCTFail("A refused open has no pass")
        } catch FixtureConnectionError.requestRejected {}
        let sent = try XCTUnwrap(StubProtocol.requests(host: "opening").first)
        XCTAssertGreaterThan(sent.timeout, 72, "the server may take 60 seconds and then 12")
    }

    func testADiscoverCardIsMatchedToItsLibraryRecordByMediaID() async throws {
        let session = StubProtocol.session(host: "lookup") { _ in
            .init(status: 200, body: #"{"items":[{"id":"3","title":"Show","note":"","anilist_id":99,"progress_episodes":2},{"id":"7","title":"Show","note":"","anilist_id":101,"progress_episodes":5,"watch_status":"watching"}]}"#)
        }
        let card = LiveRecommendation(id: "101", kind: "anime", title: "Show")
        let found = try await client(host: "lookup", session: session, lifetime: 100).currentEntry(for: card)
        XCTAssertEqual(found?.id, "7")
        XCTAssertEqual(found?.progressEpisodes, 5)
    }

    func testRecommendationCardsReadTheWidePictureAndOldOrOddValuesKeepThePage() throws {
        let page = try JSONDecoder().decode(LiveRecommendationsPage.self, from: Data(#"""
            {"category":"all","requests":[],"rows":[{"key":"top","title":"Top","cards":[
              {"id":"1","kind":"movie","title":"Wide","can_request":false,
               "backdrop_url":"https://image.tmdb.org/t/p/w1280/wide.jpg"},
              {"id":"2","kind":"movie","title":"Older server","can_request":false},
              {"id":"3","kind":"movie","title":"None","can_request":false,"backdrop_url":null},
              {"id":"4","kind":"movie","title":"Empty","can_request":false,"backdrop_url":""},
              {"id":"5","kind":"movie","title":"Number","can_request":true,"backdrop_url":5,"year":2001}
            ]}]}
            """#.utf8))
        let cards = try XCTUnwrap(page.rows.first?.cards)
        XCTAssertEqual(cards.map(\.title), ["Wide", "Older server", "None", "Empty", "Number"])
        XCTAssertEqual(cards[0].backdropURL?.absoluteString, "https://image.tmdb.org/t/p/w1280/wide.jpg")
        XCTAssertEqual(cards.dropFirst().compactMap(\.backdropURL), [])
        XCTAssertEqual(cards[4].year, 2001)
        XCTAssertTrue(cards[4].canRequest)
    }

    func testAPosterIsThePosterAlsoWhileAnEpisodeIsOpen() async throws {
        let session = StubProtocol.session(hosts: ["poster", "image"]) { _ in .init(status: 200, body: "bytes") }
        let api = try client(host: "poster", session: session, lifetime: 100)
        let still = "episode-artwork/anime/7/1/3"
        let anime = LiveLibraryEntry(homeTitleID: "7", title: "Show", note: "", watchPath: nil, artworkID: "7",
                                     episodeArtwork: still)
        let show = LiveLibraryEntry(homeTitleID: "8", title: "Show", note: "", watchPath: nil,
                                    posterURL: URL(string: "https://image.tmdb.org/t/p/w342/cover.jpg"),
                                    episodeArtwork: still)
        let bare = LiveLibraryEntry(homeTitleID: "9", title: "Show", note: "", watchPath: nil, episodeArtwork: still)

        for entry in [anime, show, bare] { _ = try await api.artwork(entry, banner: false) }
        _ = try await api.artwork(anime, banner: true)

        XCTAssertEqual(StubProtocol.requests(host: "image").map(\.url.path), ["/t/p/w342/cover.jpg"])
        XCTAssertEqual(StubProtocol.requests(host: "poster").map { $0.url.path.components(separatedBy: "/library/").last },
                       ["artwork/7/poster", still, still])
    }

    func testAWidePictureIsLoadedOnlyFromTrustedHostsWithoutTheToken() async throws {
        let session = StubProtocol.session(hosts: ["image", "s4"]) { request in
            request.url?.lastPathComponent == "gone.jpg"
                ? .init(status: 404, body: "{}")
                : .init(status: 200, body: "wide-bytes")
        }
        let api = try client(host: "wide", session: session, lifetime: 100)
        func wide(_ address: String?) async throws -> Data? {
            try await api.recommendationBackdrop(LiveRecommendation(
                id: "1", kind: "movie", title: "Card",
                backdropURL: address.flatMap { URL(string: $0) }
            ))
        }

        let tmdb = try await wide("https://image.tmdb.org/t/p/original/wide.jpg")
        XCTAssertEqual(tmdb, Data("wide-bytes".utf8))
        let anilist = try await wide("https://s4.anilist.co/file/anilistcdn/media/anime/banner/1.jpg")
        XCTAssertEqual(anilist, Data("wide-bytes".utf8))
        XCTAssertEqual(StubProtocol.requests(host: "image").map(\.url.path), ["/t/p/w1280/wide.jpg"])
        XCTAssertEqual(StubProtocol.requests(host: "image").map(\.authorization), [nil])
        XCTAssertEqual(StubProtocol.requests(host: "s4").map(\.authorization), [nil])

        for refused in [
            nil,
            "http://image.tmdb.org/t/p/w1280/wide.jpg",
            "https://image.tmdb.org.evil.example/t/p/w1280/wide.jpg",
            "https://user@image.tmdb.org/t/p/w1280/wide.jpg",
            "https://image.tmdb.org:8443/t/p/w1280/wide.jpg",
            "https://image.tmdb.org/t/p/w1280/wide.jpg?next=1",
            "https://image.tmdb.org/other/wide.jpg",
            "https://s4.anilist.co/file/other/wide.jpg",
            "https://s4.anilist.co/file/anilistcdn/../../wide.jpg",
            "https://evil.example/file/anilistcdn/wide.jpg",
            "watchlist/5114/poster",
        ] {
            let data = try await wide(refused)
            XCTAssertNil(data, refused ?? "no address")
        }
        XCTAssertEqual(StubProtocol.requests(host: "image").count, 1)
        XCTAssertEqual(StubProtocol.requests(host: "s4").count, 1)
        let missing = try await wide("https://image.tmdb.org/t/p/w1280/gone.jpg")
        XCTAssertNil(missing)

        let demo = LiveLibraryClient.demo()
        let demoCards = try await demo.recommendations(.movies).rows.flatMap(\.cards)
        XCTAssertFalse(demoCards.isEmpty)
        XCTAssertTrue(demoCards.allSatisfy { $0.backdropURL != nil })
    }

    private func client(host: String, session: URLSession, lifetime: TimeInterval) throws -> LiveLibraryClient {
        LiveLibraryClient(origin: try FixtureOrigin("https://\(host).example.invalid"), token: token,
                          session: session, expiresAt: Date().addingTimeInterval(lifetime))
    }
}

private final class StubProtocol: URLProtocol {
    struct Reply {
        let status: Int
        let body: String
        let headers: [String: String]?

        init(status: Int, body: String, headers: [String: String]? = nil) {
            self.status = status
            self.body = body
            self.headers = headers
        }
    }
    struct Seen {
        let method: String
        let url: URL
        let authorization: String?
        let body: Data?
        let timeout: TimeInterval
    }

    private static let lock = NSLock()
    private nonisolated(unsafe) static var handlers: [String: @Sendable (URLRequest) -> Reply] = [:]
    private nonisolated(unsafe) static var histories: [String: [Seen]] = [:]

    static func session(host: String, handler: @escaping @Sendable (URLRequest) -> Reply) -> URLSession {
        session(hosts: [host], handler: handler)
    }

    static func session(hosts: [String], handler: @escaping @Sendable (URLRequest) -> Reply) -> URLSession {
        lock.withLock {
            for host in hosts {
                handlers[host] = handler
                histories[host] = []
            }
        }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubProtocol.self]
        return URLSession(configuration: config)
    }

    static func requests(host: String) -> [Seen] { lock.withLock { histories[host, default: []] } }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let url = request.url, let host = url.host?.split(separator: ".").first.map(String.init),
              let handler = Self.lock.withLock({ Self.handlers[host] }) else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        Self.lock.withLock {
            Self.histories[host, default: []].append(
                Seen(method: request.httpMethod ?? "GET", url: url,
                     authorization: request.value(forHTTPHeaderField: "Authorization"), body: Self.body(of: request),
                     timeout: request.timeoutInterval)
            )
        }
        let reply = handler(request)
        let response = HTTPURLResponse(
            url: url, statusCode: reply.status, httpVersion: "HTTP/1.1", headerFields: reply.headers
        )!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(reply.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}

    private static func body(of request: URLRequest) -> Data? {
        if let body = request.httpBody { return body }
        guard let stream = request.httpBodyStream else { return nil }
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while stream.hasBytesAvailable {
            let count = stream.read(&buffer, maxLength: buffer.count)
            if count <= 0 { break }
            data.append(buffer, count: count)
        }
        return data
    }
}
