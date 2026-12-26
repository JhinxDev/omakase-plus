import QualificationCore
import SwiftUI
import UIKit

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
                              client: client, maxPixelSize: 1920, tmdbWidth: "w1280")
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
