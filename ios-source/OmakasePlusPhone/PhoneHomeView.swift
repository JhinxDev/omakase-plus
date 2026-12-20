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

struct PhoneHomeView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient
    var onOpenSearch: () -> Void = {}

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var projection: PhoneHomeProjection?
    @State private var loading = false
    @State private var loadError: String?
    @State private var selectedEntry: PhoneDetailSelection?
    @State private var showEditor = false
    @State private var isTabVisible = false
    @State private var playHapticCount = 0

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    if let projection {
                        heroSection(projection)
                        let visibleRows = projection.rows.filter { !$0.cards.isEmpty }
                        if visibleRows.isEmpty {
                            emptyHomeCard
                        } else {
                            ForEach(visibleRows) { row in
                                shelfSection(row)
                            }
                        }
                    } else if loading {
                        ProgressView("Loading Home…")
                            .tint(Color.appAccent)
                            .frame(maxWidth: .infinity, minHeight: 280)
                    } else if let loadError {
                        VStack(spacing: 14) {
                            Text(loadError)
                                .foregroundStyle(Color.appWarning)
                            Button("Retry") {
                                Task { await loadHome() }
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(Color.appAccent)
                            .foregroundStyle(Color.appBackground)
                        }
                        .frame(maxWidth: .infinity, minHeight: 260)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.bottom, 28)
            }
            .phoneSoftTopScrollEdge()
            .background(Color.appBackground.ignoresSafeArea())
            .foregroundStyle(Color.appText)
            .navigationTitle("Home")
            .toolbarTitleDisplayMode(.inline)
            .phoneDemoToolbar(store: store)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showEditor = true
                    } label: {
                        Image(systemName: "slider.horizontal.3")
                    }
                    .accessibilityLabel("Edit Home")
                    .accessibilityIdentifier("phone.home.edit")
                    .disabled(projection?.layout == nil)
                }
            }
            .sheet(isPresented: $showEditor) {
                if let layout = projection?.layout {
                    PhoneHomeEditor(
                        store: store,
                        client: client,
                        rows: layout.rows,
                        spotlightDomain: layout.spotlightDomain
                    ) {
                        await loadHome()
                    }
                }
            }
            .refreshable {
                await loadHome()
            }
            .task(id: "\(store.selectedLibrary?.id ?? "personal"):\(client.isDemo)") {
                await loadHome()
            }
            .onAppear {
                isTabVisible = true
                if store.consumePlaybackRefresh(for: "home") {
                    Task { await loadHome() }
                }
            }
            .onDisappear { isTabVisible = false }
            .onChange(of: store.playbackRefreshToken) { _, _ in
                guard isTabVisible else { return }
                _ = store.consumePlaybackRefresh(for: "home")
                Task { await loadHome() }
            }
            .navigationDestination(item: $selectedEntry) { item in
                PhoneTitleDetailView(store: store, client: client, kind: item.kind, entry: item.entry)
            }
            .sensoryFeedback(.impact(flexibility: .soft), trigger: playHapticCount)
        }
    }

    private func domainKey(_ domain: LiveLibraryKind) -> String {
        domain.rawValue
    }

    private func spotlightCard(for key: String, in projection: PhoneHomeProjection?) -> PhoneHomeCard? {
        guard let projection else { return nil }
        return projection.rows.lazy.compactMap { row in
            row.cards.first { $0.entry.watchPath != nil && domainKey($0.domain) == key }
        }.first
    }

    private var activeSpotlightDomain: String? {
        projection?.layout?.spotlightDomain.map { $0 == "movies" ? "movie" : $0 }
    }

    private var heroCard: PhoneHomeCard? {
        if let selected = activeSpotlightDomain, let match = spotlightCard(for: selected, in: projection) {
            return match
        }
        return projection?.rows.lazy.compactMap { $0.cards.first(where: { $0.entry.watchPath != nil }) }.first
    }

    private func heroSection(_ projection: PhoneHomeProjection) -> some View {
        let featured = heroCard
        let artPath = featured?.artwork.landscape ?? projection.banner.artwork.landscape
        let spotlightOptions: [(key: String, label: String)] = [
            ("anime", "Anime"),
            ("movie", "Movies"),
            ("tv", "TV Shows"),
        ].filter { spotlightCard(for: $0.key, in: projection) != nil }
        return ZStack(alignment: .bottomLeading) {
            PhoneArtworkView(
                cacheKey: "home:\(artPath ?? projection.banner.title)",
                source: artPath.map { .home(client, $0) },
                maxPixelSize: 1200
            )
            .frame(minHeight: 340)
            .frame(maxWidth: .infinity)
            .overlay(
                LinearGradient(
                    stops: [
                        .init(color: Color.appBackground.opacity(0.42), location: 0.0),
                        .init(color: Color.clear, location: 0.28),
                        .init(color: Color.appBackground.opacity(0.72), location: 0.72),
                        .init(color: Color.appBackground, location: 1.0),
                    ],
                    startPoint: .top,
                    endPoint: .bottom
                )
            )

            VStack(alignment: .leading, spacing: 8) {
                if spotlightOptions.count > 1 {
                    PhoneGlassGroup(spacing: 6) {
                        HStack(spacing: 6) {
                            ForEach(spotlightOptions, id: \.key) { option in
                                let selected = (activeSpotlightDomain ?? featured.map { domainKey($0.domain) }) == option.key
                                Button {
                                    Task { await updateSpotlight(option.key) }
                                } label: {
                                    Text(option.label)
                                        .font(.caption2.weight(.semibold))
                                        .padding(.horizontal, 11)
                                        .padding(.vertical, 6)
                                        .foregroundStyle(selected ? Color.appBackground : Color.appText)
                                        .phoneGlassControl(
                                            in: Capsule(),
                                            tint: selected ? Color.appAccent.opacity(0.85) : nil,
                                            interactive: true
                                        )
                                }
                                .buttonStyle(PhonePressButtonStyle())
                            }
                        }
                    }
                }
                Text(featured?.title ?? projection.banner.title)
                    .font(.title2.bold())
                    .lineLimit(2)
                    .accessibilityIdentifier("phone.home.heroTitle")
                let subtitle = featured.map { card in
                    let rawSubtitle = card.subtitle.trimmingCharacters(in: .whitespacesAndNewlines)
                    let remaining = card.progress.remainingLabel.trimmingCharacters(in: .whitespacesAndNewlines)
                    if !remaining.isEmpty && !rawSubtitle.localizedCaseInsensitiveContains(remaining) {
                        return [rawSubtitle, remaining].filter { !$0.isEmpty }.joined(separator: " · ")
                    }
                    return rawSubtitle
                } ?? projection.banner.mediaDetail
                if !subtitle.isEmpty {
                    Text(subtitle)
                        .font(.subheadline)
                        .foregroundStyle(Color.appMuted)
                        .lineLimit(1)
                        .accessibilityIdentifier("phone.home.heroSubtitle")
                }
                if let featured {
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 10) {
                            heroActionButtons(featured)
                        }
                        VStack(alignment: .leading, spacing: 10) {
                            heroActionButtons(featured)
                        }
                    }
                }
            }
            .padding(16)
        }
        .frame(maxWidth: .infinity, alignment: .bottomLeading)
        .clipped()
    }

    @ViewBuilder
    private func heroActionButtons(_ featured: PhoneHomeCard) -> some View {
        if featured.entry.watchPath != nil {
            Button {
                playHapticCount += 1
                Task { await store.play(featured.entry) }
            } label: {
                Label(featured.playLabel, systemImage: "play.fill")
                    .font(.subheadline.weight(.semibold))
                    .fixedSize(horizontal: true, vertical: false)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
            }
            .buttonStyle(.borderedProminent)
            .tint(Color.appAccent)
            .foregroundStyle(Color.appBackground)
            .disabled(store.openingPlayback)
        }
        Button {
            selectedEntry = PhoneDetailSelection(kind: featured.domain, entry: featured.entry)
        } label: {
            Label("More info", systemImage: "info.circle")
                .font(.subheadline.weight(.semibold))
                .fixedSize(horizontal: true, vertical: false)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
        }
        .buttonStyle(.bordered)
        .tint(Color.appAccent)
        .accessibilityIdentifier("phone.home.heroInfo")
    }

    private var emptyHomeCard: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Nothing in progress yet")
                .font(.headline)
            Text("Explore Anime, Movies, or TV Shows in your Library or Discover to start watching.")
                .font(.subheadline)
                .foregroundStyle(Color.appMuted)
            Button("Search & Discover", action: onOpenSearch)
                .buttonStyle(.borderedProminent)
                .tint(Color.appAccent)
                .foregroundStyle(Color.appBackground)
        }
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.appSurface, in: RoundedRectangle(cornerRadius: 16))
        .padding(.horizontal, 16)
    }

    private func shelfSection(_ row: PhoneHomeRow) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(row.label)
                .font(.title3.bold())
                .padding(.horizontal, 16)
                .accessibilityIdentifier("phone.home.shelf.\(row.id)")
                .contextMenu {
                    Button("Hide this shelf", systemImage: "eye.slash") {
                        Task { await hideShelf(row) }
                    }
                }
            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(alignment: .top, spacing: 14) {
                    ForEach(row.cards) { card in
                        let entry = card.entry
                        let isContinueRow = row.id.hasPrefix("continue-")
                        let cardArt = isContinueRow
                            ? (card.episodeArtwork ?? card.artwork.landscape ?? card.artwork.poster)
                            : (card.artwork.landscape ?? card.artwork.poster)
                        let usesPosterFallback = (card.episodeArtwork == nil && card.artwork.landscape == nil && card.artwork.poster != nil)
                        VStack(alignment: .leading, spacing: 6) {
                            ZStack(alignment: .bottom) {
                                Button {
                                    selectedEntry = PhoneDetailSelection(kind: card.domain, entry: entry)
                                } label: {
                                    PhoneArtworkView(
                                        cacheKey: "home-card:\(card.id):\(cardArt ?? "")",
                                        source: cardArt.map { .home(client, $0) },
                                        maxPixelSize: 520,
                                        contentMode: usesPosterFallback ? .fit : .fill
                                    )
                                    .frame(width: 210, height: 118)
                                    .clipShape(RoundedRectangle(cornerRadius: 12))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 12)
                                            .strokeBorder(Color.white.opacity(0.1), lineWidth: 0.5)
                                    )
                                }
                                .buttonStyle(PhonePressButtonStyle())

                                if isContinueRow {
                                    VStack {
                                        HStack {
                                            Spacer()
                                            Menu {
                                                if card.domain != .cloud && (card.anilistID != nil || card.tmdbID != nil || card.domain == .movie || card.entry.mediaIdentifier != nil) {
                                                    Button("Mark as Watched", systemImage: "checkmark.circle") {
                                                        Task { await markWatched(card, row: row) }
                                                    }
                                                }
                                                Button("Remove from Continue Watching", systemImage: "eye.slash", role: .destructive) {
                                                    Task { await hideContinueCard(card, row: row) }
                                                }
                                            } label: {
                                                Image(systemName: "ellipsis")
                                                    .font(.caption.bold())
                                                    .foregroundStyle(.white)
                                                    .frame(width: 28, height: 28)
                                                    .background(Color.black.opacity(0.62), in: Circle())
                                                    .frame(minWidth: 44, minHeight: 44)
                                                    .contentShape(Rectangle())
                                            }
                                            .accessibilityLabel("Options for \(card.title)")
                                        }
                                        Spacer()
                                    }
                                    .frame(width: 210, height: 118)
                                }

                                if entry.watchPath != nil {
                                    HStack {
                                        Spacer()
                                        Button {
                                            playHapticCount += 1
                                            Task { await store.play(entry) }
                                        } label: {
                                            Image(systemName: "play.fill")
                                                .font(.caption.bold())
                                                .foregroundStyle(.white)
                                                .frame(width: 32, height: 32)
                                                .phoneOverlayControl(in: Circle())
                                                .shadow(color: .black.opacity(0.45), radius: 4, y: 2)
                                                .frame(minWidth: 44, minHeight: 44)
                                                .contentShape(Rectangle())
                                        }
                                        .buttonStyle(PhonePressButtonStyle())
                                        .disabled(store.openingPlayback)
                                        .accessibilityLabel("\(card.playLabel) \(card.title)")
                                        .padding(.trailing, 2)
                                        .padding(.bottom, (card.progress.percent ?? 0) > 0 ? 10 : 2)
                                    }
                                }

                                if let pct = card.progress.percent, pct > 0 {
                                    ProgressView(value: Double(min(pct, 100)), total: 100)
                                        .tint(Color.appAccent)
                                        .padding(.horizontal, 8)
                                        .padding(.bottom, 6)
                                        .allowsHitTesting(false)
                                }
                            }
                            Button {
                                selectedEntry = PhoneDetailSelection(kind: card.domain, entry: entry)
                            } label: {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(card.title)
                                        .font(.subheadline.weight(.semibold))
                                        .lineLimit(1)
                                        .foregroundStyle(Color.appText)
                                    let caption = (card.detailLabel.isEmpty || card.subtitle.localizedCaseInsensitiveContains(card.detailLabel))
                                        ? card.subtitle
                                        : [card.subtitle, card.detailLabel].filter { !$0.isEmpty }.joined(separator: " · ")
                                    if !caption.isEmpty {
                                        Text(caption)
                                            .font(.caption)
                                            .foregroundStyle(Color.appMuted)
                                            .lineLimit(1)
                                    }
                                }
                                .frame(width: 210, alignment: .leading)
                            }
                            .buttonStyle(PhonePressButtonStyle())
                        }
                        .frame(width: 210, alignment: .leading)
                        .scrollTransition(.interactive, axis: .horizontal) { [reduceMotion] content, phase in
                            content
                                .scaleEffect(reduceMotion || phase.isIdentity ? 1.0 : 0.97)
                                .opacity(phase.isIdentity ? 1.0 : 0.88)
                        }
                        .contextMenu {
                            Button("View details", systemImage: "info.circle") {
                                selectedEntry = PhoneDetailSelection(kind: card.domain, entry: entry)
                            }
                            if entry.watchPath != nil {
                                Button(card.playLabel, systemImage: "play.fill") {
                                    playHapticCount += 1
                                    Task { await store.play(entry) }
                                }
                            }
                            if row.id.hasPrefix("continue-") {
                                if card.domain != .cloud && (card.anilistID != nil || card.tmdbID != nil || card.domain == .movie || card.entry.mediaIdentifier != nil) {
                                    Button("Mark as Watched", systemImage: "checkmark.circle") {
                                        Task { await markWatched(card, row: row) }
                                    }
                                }
                                Button("Remove from Continue Watching", systemImage: "eye.slash", role: .destructive) {
                                    Task { await hideContinueCard(card, row: row) }
                                }
                            }
                        }
                    }
                }
                .scrollTargetLayout()
                .padding(.horizontal, 16)
            }
            .scrollTargetBehavior(.viewAligned)
        }
    }

    private func updateSpotlight(_ target: String) async {
        do {
            _ = try await client.setSpotlightDomain(target)
            await loadHome()
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            store.errorMessage = "Couldn't update Home spotlight."
        }
    }

    private func hideContinueCard(_ card: PhoneHomeCard, row: PhoneHomeRow) async {
        do {
            try await client.hideContinueWatching(domain: domainKey(card.domain), cardID: card.titleID)
            if var updated = projection {
                updated.rows = updated.rows.map { existing in
                    guard existing.id == row.id else { return existing }
                    return PhoneHomeRow(
                        id: existing.id,
                        label: existing.label,
                        cards: existing.cards.filter { $0.id != card.id }
                    )
                }
                projection = updated
            }
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            store.errorMessage = "Couldn't remove this item from Continue Watching."
        }
    }

    private func markWatched(_ card: PhoneHomeCard, row: PhoneHomeRow) async {
        do {
            _ = try await client.trackTitle(
                kind: card.domain.rawValue,
                mediaID: card.anilistID ?? card.tmdbID ?? card.entry.mediaIdentifier,
                imdbID: card.domain == .movie ? card.titleID : nil,
                title: card.title,
                status: "completed",
                progress: card.episodeTotal ?? card.progressEpisodes,
                episodeTotal: card.episodeTotal
            )
            if var updated = projection {
                updated.rows = updated.rows.map { existing in
                    guard existing.id == row.id else { return existing }
                    return PhoneHomeRow(
                        id: existing.id,
                        label: existing.label,
                        cards: existing.cards.filter { $0.id != card.id }
                    )
                }
                projection = updated
            }
            await loadHome()
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            store.errorMessage = "Couldn't mark this title as watched."
        }
    }

    private func hideShelf(_ row: PhoneHomeRow) async {
        do {
            try await client.editHome(action: "remove", target: row.id)
            await loadHome()
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            store.errorMessage = "Couldn't hide this shelf. Home needs at least one visible shelf."
        }
    }

    private func loadHome() async {
        loading = true
        loadError = nil
        defer { loading = false }
        do {
            let loaded = try await client.homeProjection(as: PhoneHomeProjection.self)
            projection = loaded
            var prefetchItems: [(key: String, maxPixelSize: Int, source: PhoneArtworkSource)] = []
            if let bannerArt = loaded.banner.artwork.landscape {
                prefetchItems.append((
                    key: "home:\(bannerArt)",
                    maxPixelSize: 1200,
                    source: .home(client, bannerArt)
                ))
            }
            for row in loaded.rows {
                let isContinueRow = row.id.hasPrefix("continue-")
                for card in row.cards {
                    let artPath = isContinueRow
                        ? (card.episodeArtwork ?? card.artwork.landscape ?? card.artwork.poster)
                        : (card.artwork.landscape ?? card.artwork.poster)
                    guard let artPath else { continue }
                    prefetchItems.append((
                        key: "home-card:\(card.id):\(artPath)",
                        maxPixelSize: 520,
                        source: .home(client, artPath)
                    ))
                    if prefetchItems.count >= 14 { break }
                }
                if prefetchItems.count >= 14 { break }
            }
            PhoneArtworkCache.shared.prefetch(prefetchItems)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch is CancellationError {
            return
        } catch {
            loadError = "Could not load Home."
        }
    }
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
