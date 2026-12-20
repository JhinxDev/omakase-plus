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

@MainActor
struct HomeScreen: View {
    let client: LiveLibraryClient
    let focus: FocusState<String?>.Binding
    let refreshID: UUID
    let onSelect: (HomeCard, String) -> Void
    let browse: () -> Void
    let unavailable: () -> Void
    let expired: () -> Void
    var onDetails: ((HomeCard, String) -> Void)? = nil
    var onOpenShow: ((HomeCard, String) -> Void)? = nil
    var onShelfMutated: (() -> Void)? = nil

    @State private var projection: HomeProjection?
    @State private var settled: HomeCard?
    @State private var failed = false
    @State private var loading = false
    @State private var editing = false
    @State private var saving = false
    @State private var editError = false
    @State private var actionCard: (card: HomeCard, row: HomeRow, focusKey: String)?
    @State private var actionSaving = false
    @State private var suppressCardTapKey: String?
    @ScaledMetric(relativeTo: .largeTitle) private var heroTitleSize: CGFloat = 66
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.resetFocus) private var resetFocus
    @Namespace private var homeScope

    var body: some View {
        GeometryReader { viewport in
            if let projection {
                let heroHeight = min(540, max(260, viewport.size.height * 0.62))
                ScrollView {
                    VStack(alignment: .leading, spacing: 30) {
                        backdrop(projection, height: heroHeight)
                        if projection.rows.allSatisfy({ $0.cards.isEmpty }) {
                            VStack(alignment: .leading, spacing: 16) {
                                Text("Nothing in progress yet.").font(.title3.bold())
                                action("Browse library", key: "home-browse", run: browse)
                            }
                            .padding(.horizontal, 88)
                        }
                        ForEach(projection.rows.filter { !$0.cards.isEmpty }) { row in
                            shelf(row)
                        }
                    }
                    .padding(.bottom, 40)
                }
            } else {
                VStack(spacing: 22) {
                    if failed {
                        Text("Couldn’t load Home.").font(.title3.bold())
                        HStack {
                            action("Try again", key: "home-retry") { Task { await load() } }
                            action("Browse library", key: "home-browse", run: browse)
                        }
                    } else {
                        ProgressView("Loading Home").tint(Color.tvAccent)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .task(id: refreshID) { await load() }
        .task(id: focus.wrappedValue) { await settleArtwork() }
        .disabled(actionCard != nil)
        .overlay {
            if let active = actionCard {
                HomeCardActionsOverlay(
                    card: active.card,
                    row: active.row,
                    saving: actionSaving,
                    canOpenShow: onOpenShow != nil && active.card.domain != .cloud && !active.card.id.hasPrefix("watchlist-"),
                    canMarkWatched: active.card.domain != .cloud
                        && (active.card.trackMediaID != nil || active.card.domain == .movie)
                        && (active.row.id.hasPrefix("continue-") || active.row.id == "ready-to-watch"),
                    canRemoveContinue: active.row.id.hasPrefix("continue-"),
                    play: {
                        let card = active.card
                        let key = active.focusKey
                        closeActionsOverlay()
                        onSelect(card, key)
                    },
                    openShow: {
                        let card = active.card
                        let key = active.focusKey
                        closeActionsOverlay()
                        onOpenShow?(card, key)
                    },
                    markWatched: {
                        Task { await markWatched(active.card, row: active.row) }
                    },
                    removeContinue: {
                        closeActionsOverlay()
                        hideContinue(active.card, row: active.row)
                    },
                    close: closeActionsOverlay
                )
            }
        }
        .onExitCommand {
            if actionCard != nil {
                closeActionsOverlay()
            }
        }
        .fullScreenCover(isPresented: $editing, onDismiss: { focus.wrappedValue = "home-edit" }) {
            HomeLayoutEditor(
                rows: projection?.layout.rows ?? [],
                spotlightDomain: projection?.layout.spotlightDomain ?? "auto",
                saving: saving,
                editError: editError,
                onAction: { action, row in save(action, row) },
                onDismiss: { editing = false }
            )
        }
        .accessibilityIdentifier("native-home")
    }

    private func action(_ label: String, key: String, run: @escaping () -> Void) -> some View {
        Button(label, action: run)
            .buttonStyle(TVActionStyle(focused: focus.wrappedValue == key, compact: true))
            .focusEffectDisabled()
            .focused(focus, equals: key)
            .accessibilityIdentifier(key)
    }

    private func backdrop(_ projection: HomeProjection, height: CGFloat) -> some View {
        let selected = settled
        return ZStack(alignment: .bottomLeading) {
            LinearGradient(colors: [.tvRaised, .tvBackground], startPoint: .topTrailing, endPoint: .bottomLeading)
            NativeHomeArtwork(paths: [selected?.artwork.landscape ?? projection.banner.artwork.landscape],
                              client: client)
                .id("backdrop-\(selected?.id ?? projection.banner.title)")
                .transition(.opacity)
            LinearGradient(colors: [Color.tvBackground.opacity(0.92), Color.tvBackground.opacity(0.45), .clear],
                           startPoint: .leading, endPoint: .trailing)
            LinearGradient(colors: [.clear, Color.tvBackground.opacity(0.45), .tvBackground],
                           startPoint: .top, endPoint: .bottom)
            VStack(alignment: .leading, spacing: 14) {
                Text(selected?.title ?? projection.banner.title)
                    .font(.system(size: heroTitleSize, weight: .bold))
                    .lineLimit(2)
                    .shadow(color: .black.opacity(0.45), radius: 12, y: 4)
                    .accessibilityAddTraits(.isHeader)
                let metadata = selected.map {
                    Self.combinedMetadata($0.subtitle, $0.progress.remainingLabel)
                } ?? projection.banner.mediaDetail
                if !metadata.isEmpty {
                    Text(metadata)
                        .font(.title3.weight(.medium))
                        .foregroundStyle(Color.tvMuted)
                        .lineLimit(1)
                }
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 18) {
                        if let selected, selected.entry.watchPath != nil {
                            Button {
                                onSelect(selected, "home-hero-play")
                            } label: {
                                Label(selected.playLabel, systemImage: "play.fill")
                            }
                            .buttonStyle(TVActionStyle(focused: focus.wrappedValue == "home-hero-play", tint: .tvFocus, compact: true))
                            .fixedSize(horizontal: true, vertical: false)
                            .focusEffectDisabled()
                            .focused(focus, equals: "home-hero-play")
                            .accessibilityIdentifier("home-hero-play")
                        }
                        if let selected, let onDetails {
                            action("More info", key: "home-hero-info") {
                                onDetails(selected, focus.wrappedValue ?? "home-hero-info")
                            }
                        }
                        if let selected, let row = continueRow(for: selected, in: projection) {
                            if selected.trackMediaID != nil || selected.domain == .movie {
                                action("Mark Watched", key: "home-hero-watched") {
                                    Task { await markWatched(selected, row: row) }
                                }
                                .disabled(actionSaving)
                            }
                            action("Remove", key: "home-hero-remove") {
                                hideContinue(selected, row: row)
                            }
                        }
                        action("Edit Home", key: "home-edit") {
                            editError = false
                            editing = true
                        }
                    }
                    VStack(alignment: .leading, spacing: 12) {
                        HStack(spacing: 18) {
                            if let selected, selected.entry.watchPath != nil {
                                Button {
                                    onSelect(selected, "home-hero-play")
                                } label: {
                                    Label(selected.playLabel, systemImage: "play.fill")
                                }
                                .buttonStyle(TVActionStyle(focused: focus.wrappedValue == "home-hero-play", tint: .tvFocus, compact: true))
                                .fixedSize(horizontal: true, vertical: false)
                                .focusEffectDisabled()
                                .focused(focus, equals: "home-hero-play")
                                .accessibilityIdentifier("home-hero-play")
                            }
                            if let selected, let onDetails {
                                action("More info", key: "home-hero-info") {
                                    onDetails(selected, focus.wrappedValue ?? "home-hero-info")
                                }
                            }
                        }
                        HStack(spacing: 18) {
                            if let selected, let row = continueRow(for: selected, in: projection) {
                                if selected.trackMediaID != nil || selected.domain == .movie {
                                    action("Mark Watched", key: "home-hero-watched") {
                                        Task { await markWatched(selected, row: row) }
                                    }
                                    .disabled(actionSaving)
                                }
                                action("Remove", key: "home-hero-remove") {
                                    hideContinue(selected, row: row)
                                }
                            }
                            action("Edit Home", key: "home-edit") {
                                editError = false
                                editing = true
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, 88)
            .padding(.bottom, 20)
        }
        .frame(maxWidth: .infinity)
        .frame(height: height)
        .clipped()
        .animation(reduceMotion ? nil : TVMotion.backdropTransition, value: selected?.id)
        .focusSection()
    }

    private func shelf(_ row: HomeRow) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(row.label).font(.title3.bold())
                .padding(.horizontal, 88)
                .accessibilityAddTraits(.isHeader)
            ScrollView(.horizontal) {
                LazyHStack(alignment: .top, spacing: 26) {
                    ForEach(row.cards) { card in
                        let key = row.focusKey(for: card)
                        let focused = focus.wrappedValue == key
                        let isContinueRow = row.id.hasPrefix("continue-")
                        let animeResume = row.id == "continue-anime" && card.domain == .anime
                        let seriesStillPath = card.episodeArtwork ?? (animeResume ? card.animeEpisodeArtworkPath : nil)
                        let framing: NativeHomeArtwork.Framing = if animeResume || (isContinueRow && seriesStillPath != nil) {
                            .episode(seriesStillPath)
                        } else if isContinueRow {
                            .fit
                        } else {
                            .fill
                        }
                        Button {
                            if suppressCardTapKey == key {
                                suppressCardTapKey = nil
                                return
                            }
                            onSelect(card, key)
                        } label: {
                            VStack(alignment: .leading, spacing: 10) {
                                ZStack(alignment: .bottomLeading) {
                                    RoundedRectangle(cornerRadius: 14).fill(Color.tvSurface)
                                    NativeHomeArtwork(
                                        paths: animeResume ? [card.artwork.poster] : [card.artwork.landscape, card.artwork.poster],
                                        client: client, framing: framing
                                    )
                                    if let percent = card.progress.percent, percent > 0 {
                                        ProgressView(value: Double(min(percent, 100)), total: 100)
                                            .progressViewStyle(.linear).tint(Color.tvAccent)
                                            .padding(14)
                                            .accessibilityHidden(true)
                                    }
                                }
                                .frame(width: 380, height: 214)
                                .clipShape(RoundedRectangle(cornerRadius: 14))
                                .overlay {
                                    RoundedRectangle(cornerRadius: 14)
                                        .strokeBorder(focused ? Color.tvFocus : Color.tvKeyline, lineWidth: focused ? 4 : 1)
                                }
                                .shadow(color: focused ? .black.opacity(0.55) : .clear, radius: 18, y: 10)
                                Text(card.title).font(.callout.weight(.semibold)).lineLimit(1)
                                    .foregroundStyle(focused ? Color.tvFocus : Color.tvText)
                                let detail = Self.combinedMetadata(card.subtitle, card.detailLabel)
                                if !detail.isEmpty {
                                    Text(detail).font(.caption).foregroundStyle(Color.tvMuted).lineLimit(1)
                                }
                            }
                            .frame(width: 380, alignment: .leading)
                        }
                        .buttonStyle(TVBareButtonStyle(longPress: {
                            suppressCardTapKey = key
                            actionCard = (card, row, key)
                        }))
                        .focusEffectDisabled()
                        .focused(focus, equals: key)
                        .zIndex(focused ? 1 : 0)
                        .scaleEffect(focused && !reduceMotion ? 1.04 : 1)
                        .animation(reduceMotion ? nil : TVMotion.focusSpring, value: focused)
                        .accessibilityIdentifier(key)
                        .accessibilityAction(named: "Options") {
                            actionCard = (card, row, key)
                        }
                    }
                }
                .padding(.horizontal, 88)
                .padding(.vertical, 9)
            }
        }
        .focusSection()
    }

    private func domainKey(_ domain: LiveLibraryKind) -> String {
        domain.rawValue
    }

    private func closeActionsOverlay() {
        let key = actionCard?.focusKey
        actionCard = nil
        suppressCardTapKey = nil
        Task { @MainActor in
            await Task.yield()
            if let key { focus.wrappedValue = key }
        }
    }

    private func markWatched(_ card: HomeCard, row: HomeRow) async {
        guard !actionSaving else { return }
        actionSaving = true
        defer { actionSaving = false }
        do {
            _ = try await client.trackTitle(
                kind: card.domain.rawValue,
                mediaID: card.trackMediaID,
                imdbID: card.domain == .movie ? card.titleID : nil,
                title: card.title,
                status: "completed",
                progress: card.episodeTotal ?? card.progressEpisodes,
                episodeTotal: card.episodeTotal,
                score: nil
            )
            closeActionsOverlay()
            if var updated = projection {
                updated.rows = updated.rows.map { existing in
                    guard existing.id == row.id else { return existing }
                    return HomeRow(
                        id: existing.id,
                        label: existing.label,
                        cards: existing.cards.filter { $0.id != card.id }
                    )
                }
                projection = updated
            }
            onShelfMutated?()
            await load()
        } catch FixtureConnectionError.unauthorized {
            closeActionsOverlay()
            expired()
        } catch {
            closeActionsOverlay()
            editError = true
        }
    }

    private func continueRow(for card: HomeCard, in projection: HomeProjection) -> HomeRow? {
        projection.rows.first { $0.id.hasPrefix("continue-") && $0.cards.contains(where: { $0.id == card.id }) }
    }

    private func hideContinue(_ card: HomeCard, row: HomeRow) {
        Task {
            do {
                try await client.hideContinueWatching(domain: domainKey(card.domain), cardID: card.titleID)
                if var updated = projection {
                    updated.rows = updated.rows.map { existing in
                        guard existing.id == row.id else { return existing }
                        return HomeRow(
                            id: existing.id,
                            label: existing.label,
                            cards: existing.cards.filter { $0.id != card.id }
                        )
                    }
                    projection = updated
                }
                onShelfMutated?()
            } catch FixtureConnectionError.unauthorized {
                expired()
            } catch {
                editError = true
            }
        }
    }

    private func save(_ action: String, _ row: String = "") {
        Task {
            guard !saving else { return }
            saving = true
            editError = false
            defer { saving = false }
            do {
                if action == "spotlight" {
                    _ = try await client.setSpotlightDomain(row)
                } else {
                    try await client.editHome(action: action, target: row)
                }
                projection = try await client.homeProjection(as: HomeProjection.self)
                if let selected = settled, findCard(focus.wrappedValue)?.id != selected.id {
                    settled = nil
                }
            } catch FixtureConnectionError.unauthorized {
                editing = false
                expired()
            } catch {
                editError = true
            }
        }
    }

    private func load() async {
        guard !loading else { return }
        loading = true
        failed = false
        defer { loading = false }
        do {
            let loaded = try await client.homeProjection(as: HomeProjection.self)
            guard !Task.isCancelled else { return }
            projection = loaded
            if let card = findCard(focus.wrappedValue) {
                settled = card
                return
            }
            let preferred = loaded.layout.spotlightDomain.flatMap { target -> (card: HomeCard, key: String)? in
                let normalized = target == "movies" ? "movie" : target
                guard ["anime", "movie", "tv"].contains(normalized) else { return nil }
                return loaded.rows.lazy.compactMap { row in
                    row.cards.first(where: { $0.entry.watchPath != nil && domainKey($0.domain) == normalized }).map {
                        (card: $0, key: row.focusKey(for: $0))
                    }
                }.first
            }
            let first = preferred ?? loaded.rows.lazy.compactMap { row in
                row.cards.first(where: { $0.entry.watchPath != nil }).map {
                    (card: $0, key: row.focusKey(for: $0))
                }
            }.first
            settled = first?.card

            var prefetchItems: [(key: String, maxPixelSize: Int, fetch: @Sendable () async throws -> Data?)] = []
            for row in loaded.rows {
                let isContinueRow = row.id.hasPrefix("continue-")
                for card in row.cards {
                    if isContinueRow, let stillPath = card.episodeArtwork ?? card.animeEpisodeArtworkPath {
                        prefetchItems.append((
                            key: "details:\(stillPath)",
                            maxPixelSize: 960,
                            fetch: { try await client.detailsArtwork(path: stillPath) }
                        ))
                    } else if let path = card.artwork.landscape ?? card.artwork.poster {
                        prefetchItems.append((
                            key: "home:\(path)",
                            maxPixelSize: 640,
                            fetch: { try await client.homeArtwork(path) }
                        ))
                    }
                    if prefetchItems.count >= 10 { break }
                }
                if prefetchItems.count >= 10 { break }
            }
            TVArtworkCache.shared.prefetch(prefetchItems)

            if focus.wrappedValue == nil || focus.wrappedValue == "home-entry"
                || (focus.wrappedValue == "home-hero-play" && first == nil) {
                await Task.yield()
                guard !Task.isCancelled else { return }
                focus.wrappedValue = first?.key ?? "home-edit"
            }
        } catch LiveLibraryError.copyUnavailable {
            if !Task.isCancelled { unavailable() }
        } catch FixtureConnectionError.unauthorized {
            if !Task.isCancelled { expired() }
        } catch is CancellationError {
            return
        } catch {
            failed = true
        }
    }

    private func findCard(_ key: String?) -> HomeCard? {
        guard let key else { return nil }
        for row in projection?.rows ?? [] {
            if let card = row.cards.first(where: { row.focusKey(for: $0) == key }) {
                return card
            }
        }
        return nil
    }

    private func settleArtwork() async {
        let key = focus.wrappedValue
        guard let card = findCard(key) else { return }
        do { try await Task.sleep(for: .milliseconds(220)) }
        catch { return }
        if !Task.isCancelled, focus.wrappedValue == key { settled = card }
    }

    private static func combinedMetadata(_ primary: String, _ secondary: String) -> String {
        let base = primary.trimmingCharacters(in: .whitespacesAndNewlines)
        let extra = secondary.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !extra.isEmpty, !base.localizedCaseInsensitiveContains(extra) else { return base }
        return [base, extra].filter { !$0.isEmpty }.joined(separator: " · ")
    }
}

@MainActor
private struct HomeLayoutEditor: View {
    let rows: [HomeProjection.Layout.Row]
    let spotlightDomain: String
    let saving: Bool
    let editError: Bool
    let onAction: (String, String) -> Void
    let onDismiss: () -> Void
    @FocusState private var editFocus: String?

    private static let spotlightOptions: [(key: String, label: String)] = [
        ("auto", "Auto"),
        ("anime", "Anime"),
        ("movie", "Movies"),
        ("tv", "TV Shows"),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 22) {
            HStack(spacing: 18) {
                Text("Edit Home").font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
                if saving { ProgressView().tint(Color.tvAccent) }
                Spacer()
                editAction("Reset", key: "reset") { onAction("reset", "") }
                editAction("Done", key: "done", run: onDismiss)
            }
            .focusSection()
            HStack(spacing: 14) {
                Text("Default spotlight").font(.callout.weight(.semibold)).foregroundStyle(Color.tvMuted)
                ForEach(Self.spotlightOptions, id: \.key) { option in
                    let isSelected = spotlightDomain == option.key
                    Button(option.label) {
                        onAction("spotlight", option.key)
                    }
                    .buttonStyle(TVActionStyle(focused: editFocus == "spotlight-\(option.key)", compact: true, selected: isSelected))
                    .focusEffectDisabled()
                    .focused($editFocus, equals: "spotlight-\(option.key)")
                    .accessibilityIdentifier("home-edit-spotlight-\(option.key)")
                }
            }
            .focusSection()
            if editError { Text("Couldn’t save this Home layout.").foregroundStyle(Color.tvWarning) }
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    ForEach(rows) { row in
                        HStack(spacing: 18) {
                            Text(row.label).font(.callout.weight(.semibold))
                            Spacer()
                            editAction("Move up", key: "up-\(row.id)", disabled: row.first) {
                                onAction("move-up", row.id)
                            }
                            editAction("Move down", key: "down-\(row.id)", disabled: row.last) {
                                onAction("move-down", row.id)
                            }
                            editAction(row.hidden ? "Show" : "Hide", key: "toggle-\(row.id)") {
                                onAction(row.hidden ? "add" : "remove", row.id)
                            }
                        }
                        .padding(18)
                        .background(Color.tvSurface, in: RoundedRectangle(cornerRadius: 14))
                        .focusSection()
                    }
                }
            }
        }
        .padding(.horizontal, 88).padding(.vertical, 54)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .foregroundStyle(Color.tvText)
        .background(Color.tvBackground.ignoresSafeArea())
        .accessibilityIdentifier("native-home-editor")
        .defaultFocus($editFocus, "done")
        .task {
            await Task.yield()
            if editFocus == nil { editFocus = "done" }
        }
        .onChange(of: rows) { _, updated in
            guard let current = editFocus else { return }
            if current.hasPrefix("up-"), let row = updated.first(where: { "up-\($0.id)" == current }), row.first {
                editFocus = row.last ? "toggle-\(row.id)" : "down-\(row.id)"
            } else if current.hasPrefix("down-"), let row = updated.first(where: { "down-\($0.id)" == current }), row.last {
                editFocus = row.first ? "toggle-\(row.id)" : "up-\(row.id)"
            }
        }
        .onExitCommand(perform: onDismiss)
    }

    private func editAction(_ label: String, key: String, disabled: Bool = false,
                            run: @escaping () -> Void) -> some View {
        Button(label, action: run)
            .buttonStyle(TVActionStyle(focused: editFocus == key, compact: true))
            .focusEffectDisabled()
            .focused($editFocus, equals: key)
            .disabled(disabled)
            .accessibilityIdentifier("home-edit-\(key)")
    }
}

@MainActor
private struct NativeHomeArtwork: View {
    enum Framing {
        case fill, fit, episode(String?)
    }

    let paths: [String?]
    let client: LiveLibraryClient
    var framing = Framing.fill
    @State private var image: UIImage?
    @State private var episodeImage: (path: String, image: UIImage)?

    private var episodePath: String? {
        if case let .episode(path) = framing { return path }
        return nil
    }

    var body: some View {
        GeometryReader { geometry in
            if let episodeImage, episodeImage.path == episodePath {
                picture(episodeImage.image, size: geometry.size, contentMode: .fill)
            } else if let image {
                switch framing {
                case .fill:
                    picture(image, size: geometry.size, contentMode: .fill)
                case .fit:
                    picture(image, size: geometry.size, contentMode: .fit)
                case .episode:
                    ZStack {
                        LinearGradient(colors: [.tvRaised, .tvBackground],
                                       startPoint: .topLeading, endPoint: .bottomTrailing)
                        Image(uiImage: image).resizable().scaledToFit().padding(.vertical, 10)
                    }
                }
            }
        }
        .accessibilityHidden(true)
        .task(id: paths) {
            image = nil
            for path in paths.compactMap({ $0 }) {
                guard !Task.isCancelled else { return }
                let key = "home:\(path)"
                if let loaded = await TVArtworkCache.shared.load(key: key, maxPixelSize: 640, fetch: {
                    try await client.homeArtwork(path)
                }) {
                    if !Task.isCancelled { image = loaded }
                    return
                }
            }
        }
        .task(id: episodePath) {
            episodeImage = nil
            guard let path = episodePath else { return }
            let key = "details:\(path)"
            guard let still = await TVArtworkCache.shared.load(key: key, maxPixelSize: 960, fetch: {
                try await client.detailsArtwork(path: path)
            }), !Task.isCancelled else { return }
            episodeImage = (path, still)
        }
    }

    private func picture(_ image: UIImage, size: CGSize, contentMode: ContentMode) -> some View {
        Image(uiImage: image).resizable().aspectRatio(contentMode: contentMode)
            .frame(width: size.width, height: size.height)
            .clipped()
    }
}

@MainActor
private struct HomeCardActionsOverlay: View {
    let card: HomeCard
    let row: HomeRow
    let saving: Bool
    let canOpenShow: Bool
    let canMarkWatched: Bool
    let canRemoveContinue: Bool
    let play: () -> Void
    let openShow: () -> Void
    let markWatched: () -> Void
    let removeContinue: () -> Void
    let close: () -> Void

    @FocusState private var focus: Action?
    @Namespace private var actionsScope
    @Environment(\.resetFocus) private var resetFocus

    private enum Action: Hashable { case play, show, watched, remove, close }

    var body: some View {
        ZStack {
            Rectangle()
                .fill(.ultraThinMaterial)
                .overlay(Color.black.opacity(0.6))
                .ignoresSafeArea()
            VStack(alignment: .leading, spacing: 18) {
                Text(row.label.uppercased())
                    .font(.caption.weight(.semibold)).tracking(2)
                    .foregroundStyle(Color.tvMuted)
                Text(card.title)
                    .font(.title.bold())
                    .lineLimit(2)
                if !card.subtitle.isEmpty {
                    Text(card.subtitle)
                        .font(.title3.weight(.semibold))
                        .foregroundStyle(Color.tvFocus)
                }
                VStack(alignment: .leading, spacing: 14) {
                    if card.entry.watchPath != nil {
                        Button(card.playLabel, action: play)
                            .buttonStyle(TVActionStyle(focused: focus == .play, tint: .tvFocus))
                            .focusEffectDisabled()
                            .focused($focus, equals: .play)
                    }
                    if canOpenShow {
                        Button(card.domain == .movie ? "Movie details" : "Show episodes", action: openShow)
                            .buttonStyle(TVActionStyle(focused: focus == .show))
                            .focusEffectDisabled()
                            .focused($focus, equals: .show)
                    }
                    if canMarkWatched {
                        Button(saving ? "Saving…" : "Mark as Watched", action: markWatched)
                            .buttonStyle(TVActionStyle(focused: focus == .watched, tint: .tvAccent))
                            .focusEffectDisabled()
                            .focused($focus, equals: .watched)
                            .disabled(saving)
                    }
                    if canRemoveContinue {
                        Button("Remove from Continue Watching", role: .destructive, action: removeContinue)
                            .buttonStyle(TVActionStyle(focused: focus == .remove, tint: .red))
                            .focusEffectDisabled()
                            .focused($focus, equals: .remove)
                            .disabled(saving)
                    }
                    Button("Cancel", action: close)
                        .buttonStyle(TVActionStyle(focused: focus == .close))
                        .focusEffectDisabled()
                        .focused($focus, equals: .close)
                }
                .focusSection()
                .padding(.top, 6)
            }
            .padding(34)
            .frame(width: 760, alignment: .leading)
            .background(Color.tvSurface)
            .clipShape(.rect(cornerRadius: 22))
            .overlay {
                RoundedRectangle(cornerRadius: 22).strokeBorder(Color.tvKeyline, lineWidth: 1)
            }
            .shadow(color: .black.opacity(0.55), radius: 40, y: 24)
        }
        .focusScope(actionsScope)
        .defaultFocus($focus, card.entry.watchPath != nil ? .play : (canMarkWatched ? .watched : .close))
        .task {
            await Task.yield()
            resetFocus(in: actionsScope)
            focus = card.entry.watchPath != nil ? .play : (canMarkWatched ? .watched : .close)
        }
        .onExitCommand(perform: close)
        .accessibilityAddTraits(.isModal)
    }
}
