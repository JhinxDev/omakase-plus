import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public struct LiveLibraryClient: Sendable {
    public struct Credential: Codable, Equatable, Sendable {
        let origin: String
        let token: String
        let expiresAt: Date
    }

    public struct DeviceChallenge: Sendable {
        public let code: String
        public let verificationURL: URL
        public let expiresAt: Date
        fileprivate let origin: FixtureOrigin
        fileprivate let token: String
        fileprivate let session: URLSession

        public func waitForApproval() async throws -> LiveLibraryClient {
            try await waitForApproval(pollInterval: .seconds(5))
        }

        func waitForApproval(pollInterval: Duration) async throws -> LiveLibraryClient {
            while true {
                try Task.checkCancellation()
                // After the end the server is asked once more: the approval may have come in the
                // last seconds, or while the app was in the background.
                let isLastCheck = expiresAt.timeIntervalSinceNow <= 0
                if let client = try await check() { return client }
                guard !isLastCheck else { throw FixtureConnectionError.unauthorized }
                let remaining = max(expiresAt.timeIntervalSinceNow, 0)
                try await Task.sleep(for: min(pollInterval, .seconds(remaining)))
            }
        }

        private func check() async throws -> LiveLibraryClient? {
            let remaining = expiresAt.timeIntervalSinceNow
            var request = URLRequest(url: LiveLibraryClient.endpoint(origin, "device"),
                                     timeoutInterval: remaining > 0 ? min(remaining, 8) : 8)
            request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
            let data: Data
            let response: URLResponse
            do {
                (data, response) = try await session.data(for: request)
            } catch let error as URLError where [
                .timedOut, .networkConnectionLost, .notConnectedToInternet, .cannotConnectToHost,
            ].contains(error.code) {
                return nil
            }
            switch (response as? HTTPURLResponse)?.statusCode {
            case 202, 502, 503, 504: return nil
            case 200 where data.count <= 4096:
                let approval = try JSONDecoder().decode(DeviceApproval.self, from: data)
                guard (1...2_592_000).contains(approval.expiresIn) else {
                    throw FixtureConnectionError.invalidResponse
                }
                return LiveLibraryClient(origin: origin, token: token, session: session,
                                         expiresAt: Date().addingTimeInterval(TimeInterval(approval.expiresIn)))
            case 401: throw FixtureConnectionError.unauthorized
            default: throw FixtureConnectionError.requestRejected
            }
        }
    }

    private struct DeviceApproval: Decodable {
        let expiresIn: Int
        enum CodingKeys: String, CodingKey { case expiresIn = "expires_in" }
    }

    private struct DeviceReply: Decodable {
        let deviceToken: String
        let userCode: String
        let expiresIn: Int
        enum CodingKeys: String, CodingKey {
            case deviceToken = "device_token", userCode = "user_code", expiresIn = "expires_in"
        }
    }

    private struct Redeem: Encodable { let code: String }
    private struct Pairing: Decodable {
        let token: String
        let expiresIn: Int

        enum CodingKeys: String, CodingKey {
            case token, expiresIn = "expires_in"
        }
    }
    private struct Play: Encodable {
        let watch_path: String
        let engine: String?
    }
    private let origin: FixtureOrigin
    private let token: String
    private let session: URLSession
    public let expiresAt: Date
    public private(set) var selectedLibrary: LiveLibraryOption?
    private let demoSession: DemoCatalogSession?

    public var isDemo: Bool { demoSession != nil }

    init(origin: FixtureOrigin, token: String, session: URLSession, expiresAt: Date,
         demoSession: DemoCatalogSession? = nil) {
        self.origin = origin
        self.token = token
        self.session = session
        self.expiresAt = expiresAt
        self.demoSession = demoSession
    }

    /// Creates a self-contained Demo Mode client backed by Creative Commons Blender Open Movies.
    public static func demo(provider: DemoCatalogProvider = .shared) -> Self {
        let origin = try! FixtureOrigin(DemoCatalogProvider.demoOriginString)
        let session = makeSession()
        return Self(
            origin: origin,
            token: String(repeating: "0", count: 64),
            session: session,
            expiresAt: .distantFuture,
            demoSession: DemoCatalogSession(provider: provider, session: session)
        )
    }

    public var credential: Credential {
        Credential(origin: origin.url.absoluteString, token: token, expiresAt: expiresAt)
    }

    public static func restore(_ credential: Credential) throws -> Self {
        guard FixtureClient.tokenIsValid(credential.token),
              (0...2_592_000).contains(credential.expiresAt.timeIntervalSinceNow)
        else { throw FixtureConnectionError.unauthorized }
        return Self(origin: try FixtureOrigin(credential.origin), token: credential.token,
                    session: makeSession(), expiresAt: credential.expiresAt)
    }

    public static func startPairing(server: String, kind: String = "apple-tv") async throws -> DeviceChallenge {
        try await startPairing(server: server, kind: kind, session: makeSession())
    }

    static func startPairing(server: String, kind: String = "apple-tv",
                             session: URLSession) async throws -> DeviceChallenge {
        let origin = try FixtureOrigin(server.trimmingCharacters(in: .whitespacesAndNewlines))
        var pairingURL = endpoint(origin, "device")
        if kind != "apple-tv" {
            guard kind.range(of: "^[a-z-]{1,16}$", options: .regularExpression) != nil,
                  var parts = URLComponents(url: pairingURL, resolvingAgainstBaseURL: false)
            else { throw FixtureConnectionError.invalidOrigin }
            parts.queryItems = [URLQueryItem(name: "kind", value: kind)]
            guard let url = parts.url else { throw FixtureConnectionError.invalidOrigin }
            pairingURL = url
        }
        var request = URLRequest(url: pairingURL)
        request.httpMethod = "POST"
        let data = try await load(request, session: session, maxBytes: 4096)
        let device = try JSONDecoder().decode(DeviceReply.self, from: data)
        guard FixtureClient.tokenIsValid(device.deviceToken), (1...300).contains(device.expiresIn),
              device.userCode.range(of: "^[A-Z2-9]{4}-[A-Z2-9]{4}$", options: .regularExpression) != nil
        else { throw FixtureConnectionError.invalidResponse }
        var verification = URLComponents(url: origin.url.appendingPathComponent("plus/native-tv-library"),
                                         resolvingAgainstBaseURL: false)
        verification?.queryItems = [URLQueryItem(name: "code", value: device.userCode)]
        guard let url = verification?.url else { throw FixtureConnectionError.invalidOrigin }
        return DeviceChallenge(code: device.userCode, verificationURL: url,
                               expiresAt: Date().addingTimeInterval(TimeInterval(device.expiresIn)),
                               origin: origin, token: device.deviceToken, session: session)
    }

    public static func link(invitation: String) async throws -> Self {
        let parts = invitation.trimmingCharacters(in: .whitespacesAndNewlines)
            .split(separator: "#", omittingEmptySubsequences: false)
        guard parts.count == 2, parts[1].hasPrefix("library-") else {
            throw FixtureConnectionError.invalidCode
        }
        let code = parts[1].dropFirst("library-".count).uppercased()
        guard code.utf8.count == 20, code.utf8.allSatisfy({
            (48...57).contains($0) || (65...70).contains($0)
        }) else { throw FixtureConnectionError.invalidCode }
        let origin = try FixtureOrigin(String(parts[0]))
        let session = makeSession()
        var request = URLRequest(url: endpoint(origin, "redeem"))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(Redeem(code: code))
        let data = try await load(request, session: session, maxBytes: 4096)
        let pairing = try JSONDecoder().decode(Pairing.self, from: data)
        guard FixtureClient.tokenIsValid(pairing.token), (1...3600).contains(pairing.expiresIn)
        else { throw FixtureConnectionError.invalidResponse }
        return Self(origin: origin, token: pairing.token, session: session,
                    expiresAt: Date().addingTimeInterval(TimeInterval(pairing.expiresIn)))
    }

    public func profile() async throws -> LiveLibraryProfile {
        if let demoSession { return await demoSession.profile() }
        let data = try await send(Self.endpoint(origin, "profile"), timeout: 8)
        return try LiveLibraryProfile.decode(data)
    }

    /// Ask the server for this device's current expiry and return a client that carries it.
    ///
    /// A paired device in use slides its server-side expiry forward, so a client that
    /// stores this value keeps working. Invitation links are not device credentials and
    /// answer 401 here; callers must treat a failure as "keep what you have", not as
    /// proof the link is dead.
    public func renewed() async throws -> Self {
        if demoSession != nil { return self }
        let data = try await send(Self.endpoint(origin, "device"), allowExpired: true, timeout: 8)
        let approval = try JSONDecoder().decode(DeviceApproval.self, from: data)
        guard (1...2_592_000).contains(approval.expiresIn) else {
            throw FixtureConnectionError.invalidResponse
        }
        var client = Self(origin: origin, token: token, session: session,
                          expiresAt: Date().addingTimeInterval(TimeInterval(approval.expiresIn)))
        client.selectedLibrary = selectedLibrary
        return client
    }

    public func profileAvatar() async throws -> Data {
        if demoSession != nil { throw LiveLibraryError.copyUnavailable }
        return try await send(Self.endpoint(origin, "profile/avatar"), maxBytes: 256 * 1024, timeout: 8)
    }

    public func recommendations(_ category: LiveRecommendationCategory) async throws -> LiveRecommendationsPage {
        if let demoSession { return await demoSession.recommendations(category) }
        let expected = category == .movies ? "movie" : category.rawValue
        return try await catalogPage("for-you", query: .init(name: "category", value: category.rawValue),
                                     category: category.rawValue, kinds: [expected])
    }

    public func searchCatalog(_ query: String) async throws -> LiveRecommendationsPage {
        if let demoSession { return await demoSession.searchCatalog(query) }
        do {
            return try await catalogPage("catalog-search", query: .init(name: "q", value: query),
                                         category: "all", kinds: ["anime", "movie", "tv"])
        } catch LiveLibraryError.rateLimited(let retryAfter) where retryAfter <= 2 {
            try await Task.sleep(for: .milliseconds(1050))
            try Task.checkCancellation()
            return try await catalogPage("catalog-search", query: .init(name: "q", value: query),
                                         category: "all", kinds: ["anime", "movie", "tv"])
        }
    }

    public func watchlistCatalog() async throws -> LiveRecommendationsPage {
        if let demoSession { return await demoSession.watchlistCatalog() }
        return try await catalogPage("watchlist/all", query: nil, category: "watchlist",
                                     kinds: ["anime", "movie", "tv"])
    }

    public func removeFromWatchlist(kind: String, id: String) async throws {
        if let demoSession {
            await demoSession.removeFromWatchlist(kind: kind, id: id)
            return
        }
        struct RemoveRequest: Encodable {
            let kind: String
            let id: String
        }
        struct RemoveReply: Decodable { let status: String }
        let body = try JSONEncoder().encode(RemoveRequest(kind: kind, id: id))
        let data = try await send(
            Self.endpoint(origin, "watchlist/remove"), method: "POST", body: body, maxBytes: 16_384, timeout: 15
        )
        let reply = try JSONDecoder().decode(RemoveReply.self, from: data)
        guard reply.status == "ok" else { throw FixtureConnectionError.requestRejected }
    }

    private func catalogPage(_ path: String, query: URLQueryItem?, category: String,
                             kinds: Set<String>) async throws -> LiveRecommendationsPage {
        var components = URLComponents(url: Self.endpoint(origin, path), resolvingAgainstBaseURL: false)
        if let query { components?.queryItems = [query] }
        guard let url = components?.url else { throw FixtureConnectionError.invalidOrigin }
        let data = try await send(url, maxBytes: 524_288, timeout: 35)
        let page = try JSONDecoder().decode(LiveRecommendationsPage.self, from: data)
        guard page.category == category, page.rows.count <= 12, page.requests.count <= 100,
              (page.warnings?.count ?? 0) <= 3,
              Set(page.rows.map(\.id)).count == page.rows.count,
              page.rows.allSatisfy({ row in
                  row.cards.count <= 30 && Set(row.cards.map(\.key)).count == row.cards.count
                      && row.cards.allSatisfy { kinds.contains($0.kind) }
              }) else { throw FixtureConnectionError.invalidResponse }
        return page
    }

    public func trackTitle(
        kind: String,
        mediaID: Int?,
        imdbID: String? = nil,
        title: String,
        status: String,
        progress: Int? = nil,
        episodeTotal: Int? = nil,
        score: Double? = nil
    ) async throws -> LiveTrackResult {
        if let demoSession {
            return await demoSession.trackTitle(
                kind: kind,
                mediaID: mediaID,
                imdbID: imdbID,
                title: title,
                status: status,
                progress: progress,
                episodeTotal: episodeTotal,
                score: score
            )
        }
        struct TrackRequest: Encodable {
            let kind: String
            let media_id: Int?
            let imdb_id: String?
            let title: String
            let status: String
            let progress: Int?
            let episode_total: Int?
            let score: Double?
        }
        let body = try JSONEncoder().encode(
            TrackRequest(
                kind: kind,
                media_id: mediaID,
                imdb_id: imdbID,
                title: title,
                status: status,
                progress: progress,
                episode_total: episodeTotal,
                score: score
            )
        )
        let data = try await send(
            Self.endpoint(origin, "track"), method: "POST", body: body, maxBytes: 16_384, timeout: 20
        )
        let result = try JSONDecoder().decode(LiveTrackResult.self, from: data)
        guard result.status == "ok" else { throw FixtureConnectionError.requestRejected }
        return result
    }

    public func requestTitle(_ card: LiveRecommendation, check: Bool = false) async throws -> LiveTitleRequest {
        guard check || card.canRequest else { throw FixtureConnectionError.requestRejected }
        return try await requestTitle(kind: card.kind, titleID: card.id, check: check)
    }

    public func checkRequest(_ request: LiveTitleRequest) async throws -> LiveTitleRequest {
        guard request.canCheck == true else { throw FixtureConnectionError.requestRejected }
        return try await requestTitle(kind: request.kind, titleID: request.titleID, check: true)
    }

    private func requestTitle(kind: String, titleID: String, check: Bool) async throws -> LiveTitleRequest {
        let body = try JSONEncoder().encode(["kind": kind, "title_id": titleID])
        let path = check ? "for-you/request/check" : "for-you/request"
        let data = try await send(Self.endpoint(origin, path), method: "POST", body: body, maxBytes: 16_384,
                                  timeout: 45)
        let result = try JSONDecoder().decode(LiveTitleRequest.self, from: data)
        guard result.id == kind + ":" + titleID else { throw FixtureConnectionError.invalidResponse }
        return result
    }

    public func requests() async throws -> LiveRequestsPage {
        if demoSession != nil { return LiveRequestsPage(categories: []) }
        let data = try await send(Self.endpoint(origin, "requests"), maxBytes: 1_048_576,
                                  timeout: 35)
        let page = try JSONDecoder().decode(LiveRequestsPage.self, from: data)
        guard page.categories.map(\.id) == ["active", "attention", "history"],
              page.categories.flatMap(\.requests).count <= 150
        else { throw FixtureConnectionError.invalidResponse }
        return page
    }

    public func homeProjection<Projection: Decodable>(as type: Projection.Type) async throws -> Projection {
        if let demoSession {
            let data = await demoSession.homeProjectionData()
            return try JSONDecoder().decode(type, from: data)
        }
        let data = try await send(scoped(Self.endpoint(origin, "home")), maxBytes: 524_288, timeout: 20)
        return try JSONDecoder().decode(type, from: data)
    }

    public func editHome(action: String, target: String = "") async throws {
        if let demoSession {
            await demoSession.editHome(action: action, target: target)
            return
        }
        let body = try JSONEncoder().encode(["action": action, "target": target])
        _ = try await send(scoped(Self.endpoint(origin, "home/layout")), method: "POST", body: body,
                           maxBytes: 16_384, timeout: 12)
    }

    /// Save a complete Home layout: order is the array order, `hidden` hides a shelf.
    public func saveHomeLayout(rows: [(id: String, hidden: Bool)], spotlightDomain: String? = nil) async throws {
        if let demoSession {
            await demoSession.saveHomeLayout(rows: rows, spotlightDomain: spotlightDomain)
            return
        }
        struct Row: Encodable { let id: String; let hidden: Bool }
        struct Layout: Encodable {
            let rows: [Row]
            let spotlight_domain: String?
        }
        let body = try JSONEncoder().encode(
            Layout(rows: rows.map { Row(id: $0.id, hidden: $0.hidden) }, spotlight_domain: spotlightDomain)
        )
        _ = try await send(scoped(Self.endpoint(origin, "home/layout")), method: "POST", body: body,
                           maxBytes: 16_384, timeout: 12)
    }

    /// Persist the viewer's default Home spotlight category (`auto`, `anime`, `movies`, or `tv`).
    @discardableResult
    public func setSpotlightDomain(_ domain: String) async throws -> Data {
        if let demoSession { return await demoSession.setSpotlightDomain(domain) }
        let body = try JSONSerialization.data(withJSONObject: ["action": "spotlight", "target": domain])
        return try await send(scoped(Self.endpoint(origin, "home/layout")), method: "POST", body: body,
                              maxBytes: 16_384, timeout: 12)
    }

    /// Hide one Continue Watching card on Home without deleting media files or watch history.
    public func hideContinueWatching(domain: String, cardID: String) async throws {
        if let demoSession {
            await demoSession.hideContinueWatching(domain: domain, cardID: cardID)
            return
        }
        let body = try JSONSerialization.data(withJSONObject: ["domain": domain, "card_id": cardID])
        _ = try await send(scoped(Self.endpoint(origin, "home/continue/hide")), method: "POST", body: body,
                           maxBytes: 4096, timeout: 12)
    }

    /// Rewrite full-resolution TMDB `/t/p/original/` URLs to bounded thumbnails (`w500` or `w1280`).
    public static func sizedTMDBURL(_ raw: String, width: String) -> URL? {
        guard let url = URL(string: raw), url.scheme == "https", url.host == "image.tmdb.org",
              url.port == nil, url.user == nil, url.password == nil, url.query == nil,
              url.fragment == nil, !url.pathComponents.contains(".."),
              url.path.range(
                  of: #"^/t/p/(?:w[0-9]{2,4}|original)/[A-Za-z0-9_-]{1,96}\.(?:jpg|png|webp)\z"#,
                  options: .regularExpression
              ) != nil else { return nil }
        return sizedTMDBURL(url, width: width)
    }

    public static func sizedTMDBURL(_ url: URL, width: String) -> URL {
        guard url.host == "image.tmdb.org",
              url.path.hasPrefix("/t/p/original/"),
              var components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return url }
        components.path = "/t/p/\(width)/" + url.path.dropFirst("/t/p/original/".count)
        return components.url ?? url
    }

    /// The poster for a request, fetched only from targets the server and this client both trust.
    public func requestArtwork(_ request: LiveTitleRequest) async throws -> Data? {
        if demoSession != nil { return nil }
        guard let poster = request.poster else { return nil }
        return try await homeArtwork(poster, scoped: false, tmdbWidth: "w500")
    }

    public func homeArtwork(_ path: String, tmdbWidth: String = "w780") async throws -> Data? {
        try await homeArtwork(path, scoped: true, tmdbWidth: tmdbWidth)
    }

    private func homeArtwork(_ path: String, scoped useScope: Bool, tmdbWidth: String = "w780") async throws -> Data? {
        if let demoSession {
            return await demoSession.artworkData(forPath: path)
        }
        if path.range(of: #"^artwork/[1-9][0-9]{0,17}/(banner|poster)\z"#,
                      options: .regularExpression) != nil {
            let target = Self.endpoint(origin, path)
            return try await send(useScope ? try scoped(target) : target,
                                  maxBytes: 6 * 1024 * 1024, timeout: 12)
        }
        if path.range(of: #"^watchlist/[1-9][0-9]{0,9}/poster\z"#, options: .regularExpression) != nil {
            let target = Self.endpoint(origin, path)
            return try await send(useScope ? try scoped(target) : target,
                                  maxBytes: 4 * 1024 * 1024, timeout: 12)
        }
        if path.range(of: #"^episode-artwork/(anime|tv)/[1-9][0-9]{0,9}/[0-9]{1,3}/[1-9][0-9]{0,4}\z"#,
                      options: .regularExpression) != nil {
            let target = Self.endpoint(origin, path)
            return try await send(useScope ? try scoped(target) : target,
                                  maxBytes: 6 * 1024 * 1024, timeout: 14)
        }
        guard let url = Self.sizedTMDBURL(path, width: tmdbWidth) else { return nil }
        return try await Self.load(URLRequest(url: url, timeoutInterval: 12),
                                   session: session, maxBytes: 6 * 1024 * 1024)
    }

    public func recommendationArtwork(_ card: LiveRecommendation) async throws -> Data? {
        if let demoSession {
            return await demoSession.artworkData(forURL: card.posterURL, banner: false)
        }
        if let raw = card.posterURL {
            if raw.scheme == nil,
               raw.path.range(of: #"^watchlist/[1-9][0-9]{0,9}/poster\z"#, options: .regularExpression) != nil {
                return try await homeArtwork(raw.path, scoped: false)
            }
            guard let url = Self.catalogArtworkURL(raw, tmdbWidth: "w500") else { return nil }
            if let data = try? await Self.load(URLRequest(url: url, timeoutInterval: 12),
                                               session: session, maxBytes: 4 * 1024 * 1024),
               !data.isEmpty {
                return data
            }
        }
        if card.kind == "anime",
           card.id.range(of: #"^[1-9][0-9]{0,9}\z"#, options: .regularExpression) != nil {
            return try? await homeArtwork("watchlist/\(card.id)/poster", scoped: false)
        }
        return nil
    }

    /// The wide picture for a card, or nil when there is none to show.
    public func recommendationBackdrop(_ card: LiveRecommendation) async throws -> Data? {
        guard let raw = card.backdropURL else { return nil }
        if let demoSession {
            return await demoSession.artworkData(forURL: raw, banner: true)
        }
        guard let url = Self.catalogArtworkURL(raw, tmdbWidth: "w1280") else { return nil }
        let data = try? await Self.load(URLRequest(url: url, timeoutInterval: 12),
                                        session: session, maxBytes: 6 * 1024 * 1024)
        return data?.isEmpty == false ? data : nil
    }

    /// A catalog picture the app may load itself, without its token: TMDB or the AniList CDN
    /// over plain HTTPS. A full-size TMDB address is cut down to `tmdbWidth`.
    private static func catalogArtworkURL(_ raw: URL, tmdbWidth: String) -> URL? {
        guard raw.scheme == "https", raw.port == nil, raw.user == nil, raw.password == nil,
              raw.query == nil, raw.fragment == nil, !raw.pathComponents.contains("..") else { return nil }
        let url = sizedTMDBURL(raw, width: tmdbWidth)
        switch url.host {
        case "image.tmdb.org" where url.path.hasPrefix("/t/p/"): return url
        case "s4.anilist.co", "s.anilist.co":
            return url.path.hasPrefix("/file/anilistcdn/") ? url : nil
        default: return nil
        }
    }

    public func watchlist() async throws -> [LiveLibraryEntry] {
        if let demoSession { return await demoSession.watchlist() }
        let data = try await send(scoped(Self.endpoint(origin, "watchlist")), maxBytes: 64 * 1024, timeout: 8)
        let page = try JSONDecoder().decode(LiveLibraryPage.self, from: data)
        guard page.items.count <= 8, Set(page.items.map(\.id)).count == page.items.count,
              page.items.allSatisfy({
                  $0.id.range(of: #"^[1-9][0-9]{0,9}$"#, options: .regularExpression) != nil
                      && $0.watchPath == nil && $0.featuredPath == nil
              }) else { throw FixtureConnectionError.invalidResponse }
        return page.items
    }

    public func libraries() async throws -> [LiveLibraryOption] {
        if let demoSession { return await demoSession.libraries() }
        let data = try await send(Self.endpoint(origin, "libraries"), timeout: 8)
        return try LiveLibraryOption.decodeList(data)
    }

    public func selecting(_ option: LiveLibraryOption?) -> Self {
        var client = self
        client.selectedLibrary = (!isDemo && option?.kind == .household) ? option : nil
        return client
    }

    public static func pageRequestURL(origin: FixtureOrigin, kind: LiveLibraryKind,
                                      title: LiveLibraryEntry?, offset: Int,
                                      query search: String = "", season: Int? = nil,
                                      view: LiveLibraryViewFilter? = nil) -> URL? {
        var components = URLComponents(url: endpoint(origin, title == nil ? "catalog" : "episodes"),
                                       resolvingAgainstBaseURL: false)
        var query = [URLQueryItem(name: "kind", value: kind.rawValue),
                     URLQueryItem(name: "offset", value: String(offset))]
        if let title { query.append(URLQueryItem(name: "title_id", value: title.id)) }
        if title == nil && !search.isEmpty { query.append(URLQueryItem(name: "q", value: search)) }
        if title == nil, let view, view != .collection {
            query.append(URLQueryItem(name: "view", value: view.rawValue))
        }
        if title != nil, let season { query.append(URLQueryItem(name: "season", value: String(season))) }
        components?.queryItems = query
        return components?.url
    }

    public func page(kind: LiveLibraryKind, title: LiveLibraryEntry?, offset: Int,
                     query search: String = "", season: Int? = nil,
                     view: LiveLibraryViewFilter? = nil) async throws -> LiveLibraryPage {
        if let demoSession {
            return await demoSession.page(
                kind: kind,
                title: title,
                offset: offset,
                query: search,
                season: season,
                view: view
            )
        }
        guard let url = Self.pageRequestURL(origin: origin, kind: kind, title: title,
                                            offset: offset, query: search, season: season,
                                            view: view)
        else { throw FixtureConnectionError.invalidOrigin }
        let data = try await send(scoped(url), maxBytes: 524_288)
        let page = try JSONDecoder().decode(LiveLibraryPage.self, from: data)
        guard page.items.count <= 30, (page.continueWatching?.count ?? 0) <= 8,
              Set(page.items.map(\.id)).count == page.items.count,
              page.nextOffset.map({ $0 == offset + 30 }) ?? true
        else { throw FixtureConnectionError.invalidResponse }
        return page
    }

    /// Which transport the server should reserve for this item.
    ///
    /// `native` asks for the bounded VOD timeline that AVPlayer plays with
    /// Apple's own controls. `direct` asks for the provider original itself,
    /// which only the VLC engine can decode; it is the explicit fallback for a
    /// copy the system player cannot remux.
    public enum PlaybackEngine: String, Sendable {
        case native
        case direct
    }

    public func play(_ entry: LiveLibraryEntry, featured: Bool = false,
                     engine: PlaybackEngine = .native) async throws -> LiveTestPass {
        if let demoSession {
            return try await demoSession.play(entry, featured: featured)
        }
        guard let path = featured ? entry.featuredPath ?? entry.watchPath : entry.watchPath
        else { throw LiveLibraryError.copyUnavailable }
        return try await play(path: path, engine: engine)
    }

    public func refreshPlayback(_ current: LiveTestPass, acceptUpdatedCopy: Bool = false) async throws -> LiveTestPass {
        if let demoSession {
            return try await demoSession.refreshPlayback(current)
        }
        guard let path = current.watchPath, current.mediaURL.host == origin.url.host,
              current.mediaURL.port == origin.url.port else { throw LiveLibraryError.copyUnavailable }
        let replacement = try await play(path: path, engine: current.isDirect ? .direct : .native)
        guard replacement.mediaID != current.mediaID else { throw FixtureConnectionError.invalidResponse }
        let previousIdentity = current.card.identity
        let replacementIdentity = replacement.card.identity
        guard replacementIdentity.libraryID == previousIdentity.libraryID,
              replacementIdentity.target == previousIdentity.target,
              replacement.resumeScope == current.resumeScope else {
            await release(replacement)
            throw FixtureConnectionError.invalidResponse
        }
        guard acceptUpdatedCopy || replacementIdentity == previousIdentity else {
            await release(replacement)
            throw LiveLibraryError.copyChanged
        }
        return replacement
    }

    /// Opening a copy is the one slow request: the server spends up to 60 seconds finding
    /// it and then up to 12 more on the other source, so the client has to outwait both.
    static let openTimeout: TimeInterval = 80

    private func play(path: String, engine: PlaybackEngine) async throws -> LiveTestPass {
        let body = try JSONEncoder().encode(Play(watch_path: path, engine: engine.rawValue))
        let data = try await send(
            scoped(Self.endpoint(origin, "play")), method: "POST", body: body, timeout: Self.openTimeout
        )
        let pass = try LiveTestPass(reply: JSONDecoder().decode(LiveTestReply.self, from: data),
                                    origin: origin, watchPath: path)
        if let selectedLibrary, (pass.card.identity.libraryID != selectedLibrary.id || pass.resumeScope == nil) {
            await release(pass)
            throw FixtureConnectionError.invalidResponse
        }
        return pass
    }

    public func nextEpisode(after current: LiveTestPass) async throws -> LiveTestPass {
        if let demoSession {
            return try await demoSession.nextEpisode(after: current)
        }
        guard let path = current.nextWatchPath else { throw LiveLibraryError.copyUnavailable }
        let data = try await send(Self.endpoint(origin, "media/\(current.mediaID)/next"), method: "POST")
        let next = try LiveTestPass(reply: JSONDecoder().decode(LiveTestReply.self, from: data),
                                    origin: origin, watchPath: path)
        guard next.mediaID != current.mediaID else { throw FixtureConnectionError.invalidResponse }
        guard current.card.identity.libraryID == next.card.identity.libraryID,
              current.resumeScope == next.resumeScope,
              current.card.identity.target.isImmediatelyBefore(next.card.identity.target)
        else {
            await release(next)
            throw FixtureConnectionError.invalidResponse
        }
        return next
    }

    public func unlink() async throws {
        if demoSession != nil { return }
        let data = try await send(Self.endpoint(origin, "unlink"), method: "POST", allowExpired: true)
        try Self.confirmUnlink(data)
    }

    static func confirmUnlink(_ data: Data) throws {
        struct Reply: Decodable { let unlinked: Bool }
        guard (try? JSONDecoder().decode(Reply.self, from: data))?.unlinked == true else {
            throw FixtureConnectionError.invalidResponse
        }
    }

    public func playbackAccessLoss(for pass: LiveTestPass) async throws -> LivePlaybackAccessLoss? {
        if demoSession != nil { return nil }
        guard pass.supportsAccessCheck, pass.mediaURL.host == origin.url.host,
              pass.mediaURL.port == origin.url.port else {
            throw FixtureConnectionError.invalidResponse
        }
        let url = Self.endpoint(origin, "media/\(pass.mediaID)/access")
        do {
            struct Receipt: Decodable {
                let allowed: Bool
                let stream: String?
                let recover: String?
            }
            let data = try await send(url, timeout: 5)
            let receipt = try JSONDecoder().decode(Receipt.self, from: data)
            guard receipt.allowed else {
                throw FixtureConnectionError.invalidResponse
            }
            // The pass is still authorized, but the bounded media plan it was
            // opened on was reclaimed while the viewer was paused. That is a
            // different outcome from revocation or a replaced copy.
            if receipt.recover == "reopen" || receipt.stream == "expired" {
                return .planExpired
            }
            return nil
        } catch FixtureConnectionError.unauthorized {
            return .profile
        } catch LiveLibraryError.copyUnavailable {
            return .media
        }
    }

    @MainActor
    public func resumeWriter(
        for pass: LiveTestPass,
        onSaved: @escaping (Double) -> Void = { _ in },
        onAccessLost: @escaping (LivePlaybackAccessLoss) -> Void = { _ in },
        onTrouble: @escaping (Bool) -> Void = { _ in }
    ) -> LiveResumeWriter? {
        if demoSession != nil { return nil }
        guard pass.supportsResumeSync else { return nil }
        return LiveResumeWriter(onAccessLost: onAccessLost, onSaved: onSaved, onTrouble: onTrouble) { seq, position in
            struct Sample: Encodable { let seq: Int; let position_seconds: Double }
            struct Receipt: Decodable { let saved_at: Double }
            let body = try JSONEncoder().encode(Sample(seq: seq, position_seconds: min(position, pass.duration)))
            let url = Self.endpoint(origin, "media/\(pass.mediaID)/resume")
            let data = try await send(url, method: "POST", body: body, timeout: 5)
            let receipt = try JSONDecoder().decode(Receipt.self, from: data)
            guard (0...1e12).contains(receipt.saved_at) else { throw FixtureConnectionError.invalidResponse }
        }
    }

    public func release(_ pass: LiveTestPass) async {
        if demoSession != nil { return }
        _ = try? await send(Self.endpoint(origin, "media/\(pass.mediaID)/close"), method: "POST")
    }

    /// Posts one structured playback diagnostic.
    ///
    /// The payload type has no field for a URL, request URI, header, cookie,
    /// token or localized error description, and its remaining text fields are
    /// already redacted, so no free-form message reaches this route. A payload
    /// over the route's bound is dropped rather than truncated into invalid JSON.
    public func reportDiagnostic(_ diagnostic: PlaybackDiagnostic) async {
        if demoSession != nil { return }
        guard var components = URLComponents(url: Self.endpoint(origin, "diagnostic"),
                                             resolvingAgainstBaseURL: false)
        else { return }
        components.queryItems = nil
        guard let url = components.url,
              let body = try? diagnostic.encoded(), body.count <= 4096
        else { return }
        _ = try? await send(url, method: "POST", body: body, maxBytes: 4096, timeout: 10)
    }

    public func details(path: String) async throws -> LiveLibraryDetails {
        if let demoSession {
            return try await demoSession.details(path: path)
        }
        guard path.hasPrefix("/plus/watch/"), path.utf8.count <= 512,
              var components = URLComponents(url: Self.endpoint(origin, "details"),
                                             resolvingAgainstBaseURL: false)
        else { throw FixtureConnectionError.invalidResponse }
        components.queryItems = [URLQueryItem(name: "path", value: path)]
        guard let url = components.url else { throw FixtureConnectionError.invalidResponse }
        let data = try await send(scoped(url), maxBytes: 64 * 1024)
        return try JSONDecoder().decode(LiveLibraryDetails.self, from: data)
    }

    public func detailsArtwork(path: String) async throws -> Data? {
        if let demoSession {
            return await demoSession.artworkData(forPath: path)
        }
        guard path.range(of: #"^episode-artwork/(anime|tv)/[1-9][0-9]{0,17}/[0-9]{1,3}/[1-9][0-9]{0,3}$"#,
                          options: .regularExpression) != nil else { return nil }
        return try await send(scoped(Self.endpoint(origin, path)), maxBytes: 6 * 1024 * 1024)
    }

    public func artwork(_ entry: LiveLibraryEntry, banner: Bool) async throws -> Data? {
        if let demoSession {
            return await demoSession.artworkData(forEntry: entry, banner: banner)
        }
        // Who asks for the poster gets the poster. The still of an episode only stands in for a missing one.
        let hasPoster = entry.artworkID != nil || entry.watchlistArtwork == true
            || entry.posterURL?.host == "image.tmdb.org"
        if banner || !hasPoster, let path = entry.episodeArtwork,
           path.range(of: #"^episode-artwork/(anime|tv)/[1-9][0-9]{0,17}/[0-9]{1,3}/[1-9][0-9]{0,3}$"#,
                      options: .regularExpression) != nil {
            return try await send(scoped(Self.endpoint(origin, path)), maxBytes: 6 * 1024 * 1024)
        }
        if let id = entry.artworkID, id.range(of: "^[1-9][0-9]{0,17}$", options: .regularExpression) != nil {
            let path = "artwork/\(id)/\(banner ? "banner" : "poster")"
            return try await send(scoped(Self.endpoint(origin, path)), maxBytes: 6 * 1024 * 1024)
        }
        if entry.watchlistArtwork == true,
           entry.id.range(of: #"^[1-9][0-9]{0,9}$"#, options: .regularExpression) != nil {
            return try await send(scoped(Self.endpoint(origin, "watchlist/\(entry.id)/poster")),
                                  maxBytes: 4 * 1024 * 1024, timeout: 12)
        }
        let candidate = banner ? entry.backdropURL : entry.posterURL
        guard let raw = candidate, raw.scheme == "https", raw.host == "image.tmdb.org",
              raw.port == nil, raw.user == nil, raw.password == nil, raw.query == nil,
              raw.fragment == nil, raw.path.hasPrefix("/t/p/") else { return nil }
        let url = Self.sizedTMDBURL(raw, width: banner ? "w1280" : "w500")
        return try await Self.load(URLRequest(url: url), session: session, maxBytes: 6 * 1024 * 1024)
    }

    private static func makeSession() -> URLSession {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        configuration.urlCache = nil
        configuration.httpMaximumConnectionsPerHost = 10
        configuration.timeoutIntervalForResource = 120
        return URLSession(configuration: configuration, delegate: RefuseRedirects(), delegateQueue: nil)
    }

    private static func endpoint(_ origin: FixtureOrigin, _ path: String) -> URL {
        origin.url.appendingPathComponent("plus/api/native-tv-test/v1/library").appendingPathComponent(path)
    }

    private func scoped(_ url: URL) throws -> URL {
        guard let selectedLibrary else { return url }
        guard var components = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
            throw FixtureConnectionError.invalidOrigin
        }
        components.queryItems = (components.queryItems ?? []) + [
            URLQueryItem(name: "library_id", value: selectedLibrary.id),
        ]
        guard let result = components.url else { throw FixtureConnectionError.invalidOrigin }
        return result
    }

    private func send(_ url: URL, method: String = "GET", body: Data? = nil,
                      maxBytes: Int = 4096, allowExpired: Bool = false,
                      timeout: TimeInterval = 120) async throws -> Data {
        guard allowExpired || Date() < expiresAt else { throw FixtureConnectionError.unauthorized }
        var request = URLRequest(url: url, timeoutInterval: timeout)
        request.httpMethod = method
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        return try await Self.load(request, session: session, maxBytes: maxBytes)
    }

    private static func load(_ request: URLRequest, session: URLSession, maxBytes: Int) async throws -> Data {
        let (data, response) = try await session.data(for: request)
        switch (response as? HTTPURLResponse)?.statusCode {
        case 200 where data.count <= maxBytes: return data
        case 401: throw FixtureConnectionError.unauthorized
        case 403 where data.count <= 4096:
            struct Detail: Decodable { let detail: String }
            if (try? JSONDecoder().decode(Detail.self, from: data))?.detail == "viewer_plex_required" {
                throw LiveLibraryError.plexConnectionRequired
            }
            throw FixtureConnectionError.requestRejected
        case 404: throw LiveLibraryError.copyUnavailable
        case 409: throw LiveLibraryError.resumeSuperseded
        case 415: throw LiveLibraryError.unsupportedCopy
        case 429:
            let header = (response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Retry-After")?
                .trimmingCharacters(in: .whitespacesAndNewlines)
            let retryAfter = header.flatMap(Int.init).map { max(1, $0) } ?? 1
            throw LiveLibraryError.rateLimited(retryAfter: retryAfter)
        default: throw FixtureConnectionError.requestRejected
        }
    }
}
