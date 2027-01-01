import QualificationCore
import SwiftUI
import UIKit

/// Home: the stage on top tells about the focused card, the rows slide under it.
@MainActor
struct HomeScreen: View {
    let client: LiveLibraryClient
    let focus: FocusState<String?>.Binding
    let refreshID: UUID
    /// Changes when Edit Home was chosen somewhere else.
    let editRequest: UUID?
    let onSelect: (HomeCard, String) -> Void
    /// Starts the video at once, also for a series.
    let onPlay: (HomeCard, String) -> Void
    let browse: () -> Void
    let unavailable: () -> Void
    let expired: () -> Void
    let onDetails: (HomeCard, String) -> Void
    /// True while the top bar would take the focus from a row that is out of sight.
    let lockNavigation: (Bool) -> Void
    /// True while a panel stands in front of everything.
    let coverNavigation: (Bool) -> Void
    var onShelfMutated: (() -> Void)? = nil

    /// One card, and where it stands.
    private struct Spot {
        let card: HomeCard
        let row: HomeRow
        var key: String { row.focusKey(for: card) }
    }

    @State private var projection: HomeProjection?
    @State private var settled: Spot?
    @State private var failed = false
    /// Counts the loads: after playback a newer one must not wait for an older one, nor lose to it.
    @State private var loads = 0
    @Environment(\.isEnabled) private var isEnabled
    @State private var editing = false
    @State private var saving = false
    @State private var editError = false
    @State private var notice: String?
    @State private var options: Spot?
    @State private var optionsReturnKey: String?
    @State private var actionSaving = false
    @State private var suppressCardTapKey: String?
    @State private var currentRow: String?
    @State private var belowFirstRow = false

    private var rows: [HomeRow] { projection?.rows.filter { !$0.cards.isEmpty } ?? [] }

    var body: some View {
        ZStack(alignment: .topLeading) {
            TVBackdrop(picture: settled.map { .home($0.card, client: client) })
            if projection == nil {
                if failed { failure } else { TVPageLoading(label: "Loading Home") }
            } else if rows.isEmpty {
                empty
            } else {
                stage
                    .environment(\.tvFocusLocked, belowFirstRow)
                shelves
            }
        }
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height, alignment: .topLeading)
        .task(id: refreshID) { await load() }
        .task(id: focus.wrappedValue) { await settle() }
        .disabled(options != nil)
        .overlay {
            if let options { optionsPanel(options) }
        }
        .onExitCommand(perform: options == nil ? nil : { closeOptions() })
        .onChange(of: options != nil) { _, open in coverNavigation(open) }
        .onChange(of: isEnabled) { _, enabled in
            // Another page took over, for example from the Top Shelf.
            guard !enabled else { return }
            suppressCardTapKey = nil
            options = nil
            editing = false
        }
        .onChange(of: editRequest) { _, request in
            if request != nil { openEditor() }
        }
        .fullScreenCover(isPresented: $editing, onDismiss: {
            focus.wrappedValue = rows.isEmpty ? "home-browse" : "home-edit"
        }) {
            HomeLayoutEditor(
                rows: projection?.layout.rows ?? [],
                spotlightDomain: projection?.layout.spotlightDomain ?? "auto",
                saving: saving,
                editError: editError,
                onAction: { action, row in save(action, row) },
                onDismiss: { editing = false }
            )
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("native-home")
    }

    // MARK: Parts

    private func action(_ label: String, key: String, icon: String? = nil,
                        role: TVActionStyle.Role = .plain, compact: Bool = false,
                        run: @escaping () -> Void) -> some View {
        Button(action: run) {
            if let icon { Label(label, systemImage: icon) } else { Text(label) }
        }
        .buttonStyle(TVActionStyle(focused: focus.wrappedValue == key, role: role, compact: compact))
        .fixedSize()
        .focused(focus, equals: key)
        .accessibilityLabel(label)
        .accessibilityIdentifier(key)
    }

    private var failure: some View {
        TVMessage(title: "Couldn’t load Home.", text: "Check the connection to your server and try again.") {
            action("Try again", key: "home-retry", role: .primary) { Task { await load() } }
            action("Browse library", key: "home-browse", run: browse)
        }
        .padding(.horizontal, TVLayout.side)
        .padding(.top, 400)
        .focusSection()
    }

    private var empty: some View {
        TVMessage(title: "Nothing in progress yet.",
                  text: "What you start to watch shows up here, ready to carry on.") {
            action("Browse library", key: "home-browse", role: .primary, run: browse)
            action("Edit Home", key: "home-edit", run: openEditor)
        }
        .padding(.horizontal, TVLayout.side)
        .padding(.top, 400)
        .focusSection()
    }

    private var stage: some View {
        let card = settled?.card
        return TVStage(
            id: settled?.key ?? "home",
            title: card?.title ?? projection?.banner.title ?? "",
            facts: card.map(Self.stageFacts) ?? "",
            progress: card.flatMap(Self.stageProgress),
            summary: card?.summary,
            notice: notice,
            noticeIsWarning: true
        ) {
            HStack(spacing: 20) {
                if let settled {
                    if settled.card.entry.watchPath != nil {
                        action(settled.card.playLabel, key: "home-hero-play", icon: "play.fill", role: .primary) {
                            onPlay(settled.card, "home-hero-play")
                        }
                    }
                    action("More info", key: "home-hero-info") { onDetails(settled.card, settled.key) }
                    if canMarkWatched(settled) || canRemove(settled) {
                        Button { openOptions(settled, from: "home-hero-options") } label: {
                            Image(systemName: "ellipsis")
                        }
                        .buttonStyle(TVActionStyle(focused: focus.wrappedValue == "home-hero-options"))
                        .fixedSize()
                        .focused(focus, equals: "home-hero-options")
                        .accessibilityLabel("Options")
                        .accessibilityIdentifier("home-hero-options")
                    }
                }
            }
            .frame(minHeight: 68)
        }
        .padding(.horizontal, TVLayout.side)
        .frame(height: TVLayout.stageBottom - TVLayout.top, alignment: .bottomLeading)
        .padding(.top, TVLayout.top)
        .focusSection()
    }

    private var shelves: some View {
        TVShelfStack(row: currentRow) {
            ForEach(rows) { row in
                TVShelf(title: row.label) {
                    ForEach(row.cards) { card in tile(Spot(card: card, row: row)) }
                }
                .id(row.id)
            }
            action("Edit Home", key: "home-edit", icon: "slider.horizontal.3", compact: true, run: openEditor)
                .padding(.horizontal, TVLayout.side)
                .frame(maxWidth: .infinity, alignment: .leading)
                .focusSection()
        }
        .onChange(of: focus.wrappedValue) { _, key in follow(key) }
    }

    /// Keeps the row with the focus in place, and the top of the page locked while it is out of sight.
    private func follow(_ key: String?) {
        guard let key, options == nil else { return }
        notice = nil
        if key == "home-edit" {
            belowFirstRow = rows.count > 1
        } else {
            let row = spot(at: key)?.row.id
            if row == nil, belowFirstRow { settled = opening(in: projection) }
            currentRow = row ?? rows.first?.id
            belowFirstRow = currentRow != rows.first?.id
        }
        lockNavigation(belowFirstRow)
    }

    private func tile(_ spot: Spot) -> some View {
        let card = spot.card
        let key = spot.key
        let focused = focus.wrappedValue == key
        let animeResume = spot.row.id == "continue-anime" && card.domain == .anime
        let still = card.episodeArtwork ?? (animeResume ? card.animeEpisodeArtworkPath : nil)
        let inProgress = spot.row.id.hasPrefix("continue-")
        return Button {
            if suppressCardTapKey == key {
                suppressCardTapKey = nil
                return
            }
            onSelect(card, key)
        } label: {
            VStack(alignment: .leading, spacing: 4) {
                NativeHomeArtwork(
                    paths: animeResume ? [card.artwork.poster] : [card.artwork.landscape, card.artwork.poster],
                    still: inProgress ? still : nil, client: client
                )
                .frame(width: TVLayout.cardWidth, height: TVLayout.cardHeight)
                .overlay(alignment: .bottom) {
                    if let percent = card.progress.percent, percent > 0 {
                        TVMeter(value: Double(min(percent, 100)) / 100).padding(16)
                            .accessibilityHidden(true)
                    }
                }
                .tvPicture(focused: focused)
                .padding(.bottom, 14)
                Text(card.title).font(.body.weight(.semibold)).lineLimit(1)
                    .foregroundStyle(Color.tvText)
                Text(tvFacts([LiveServerWords.note(card.subtitle), LiveServerWords.note(card.detailLabel)])).font(.caption).lineLimit(1, reservesSpace: true)
                    .foregroundStyle(Color.tvMuted)
            }
            .frame(width: TVLayout.cardWidth, alignment: .leading)
        }
        .buttonStyle(TVLibraryTileStyle(longPress: {
            suppressCardTapKey = key
            openOptions(spot, from: key)
        }))
        .focused(focus, equals: key)
        .zIndex(focused ? 1 : 0)
        .accessibilityIdentifier(key)
        .accessibilityAction(named: "Options") { openOptions(spot, from: key) }
    }

    // MARK: Words

    private static func stageFacts(_ card: HomeCard) -> String {
        tvFacts([
            LiveServerWords.note(card.subtitle),
            card.progress.percent == nil ? LiveServerWords.note(card.detailLabel) : nil,
            card.year.map(String.init),
            card.genres?.prefix(2).joined(separator: " · "),
        ])
    }

    private static func stageProgress(_ card: HomeCard) -> (value: Double, label: String?)? {
        guard let percent = card.progress.percent, percent > 0 else { return nil }
        return (Double(min(percent, 100)) / 100, card.progress.remainingLabel)
    }

    // MARK: Options

    private func canMarkWatched(_ spot: Spot) -> Bool {
        spot.card.domain != .cloud && (spot.card.trackMediaID != nil || spot.card.domain == .movie)
            && (spot.row.id.hasPrefix("continue-") || spot.row.id == "ready-to-watch")
    }

    private func canRemove(_ spot: Spot) -> Bool { spot.row.id.hasPrefix("continue-") }

    private func openOptions(_ spot: Spot, from key: String) {
        optionsReturnKey = key
        options = spot
    }

    private func optionsPanel(_ spot: Spot) -> some View {
        HomeCardActionsOverlay(
            card: spot.card,
            saving: actionSaving,
            canOpenShow: spot.card.domain != .cloud && !spot.card.id.hasPrefix("watchlist-"),
            canMarkWatched: canMarkWatched(spot),
            canRemoveContinue: canRemove(spot),
            play: {
                closeOptions()
                onPlay(spot.card, spot.key)
            },
            openShow: {
                closeOptions()
                onDetails(spot.card, spot.key)
            },
            markWatched: { Task { await markWatched(spot) } },
            removeContinue: { Task { await hideContinue(spot) } },
            close: { closeOptions() }
        )
    }

    private func closeOptions(to key: String? = nil) {
        let target = key ?? optionsReturnKey
        options = nil
        optionsReturnKey = nil
        suppressCardTapKey = nil
        Task { @MainActor in
            await Task.yield()
            if let target { focus.wrappedValue = target }
        }
    }

    private func openEditor() {
        editError = false
        editing = true
    }

    // MARK: Changes

    /// Takes a card out of its row and says which card stands in its place.
    private func drop(_ spot: Spot) -> String? {
        guard var updated = projection,
              let row = updated.rows.firstIndex(where: { $0.id == spot.row.id }),
              let place = updated.rows[row].cards.firstIndex(where: { $0.id == spot.card.id }) else { return nil }
        let old = updated.rows[row]
        let cards = old.cards.filter { $0.id != spot.card.id }
        updated.rows[row] = HomeRow(id: old.id, label: old.label, cards: cards)
        projection = updated
        if !cards.isEmpty {
            return updated.rows[row].focusKey(for: cards[min(place, cards.count - 1)])
        }
        return rows.first.flatMap { row in row.cards.first.map { row.focusKey(for: $0) } } ?? "home-browse"
    }

    private func markWatched(_ spot: Spot) async {
        guard !actionSaving else { return }
        actionSaving = true
        defer { actionSaving = false }
        let card = spot.card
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
            closeOptions(to: drop(spot))
            onShelfMutated?()
            await load()
        } catch FixtureConnectionError.unauthorized {
            closeOptions()
            expired()
        } catch {
            closeOptions()
            await say("Couldn’t mark \(card.title) as watched.")
        }
    }

    private func hideContinue(_ spot: Spot) async {
        guard !actionSaving else { return }
        actionSaving = true
        defer { actionSaving = false }
        do {
            try await client.hideContinueWatching(domain: spot.card.domain.rawValue, cardID: spot.card.titleID)
            closeOptions(to: drop(spot))
            onShelfMutated?()
        } catch FixtureConnectionError.unauthorized {
            closeOptions()
            expired()
        } catch {
            closeOptions()
            await say("Couldn’t remove \(spot.card.title) from Continue Watching.")
        }
    }

    /// Shows a problem on the stage, after the focus has returned to the page.
    private func say(_ text: String) async {
        try? await Task.sleep(for: .milliseconds(250))
        notice = text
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
                loads += 1
                projection = try await client.homeProjection(as: HomeProjection.self)
                settled = settled.flatMap { spot(at: $0.key) } ?? opening(in: projection)
            } catch FixtureConnectionError.unauthorized {
                editing = false
                expired()
            } catch {
                editError = true
            }
        }
    }

    // MARK: Loading

    private func load() async {
        loads += 1
        let current = loads
        failed = false
        do {
            let loaded = try await client.homeProjection(as: HomeProjection.self)
            guard !Task.isCancelled, current == loads else { return }
            projection = loaded
            settled = spot(at: focus.wrappedValue) ?? settled.flatMap { spot(at: $0.key) } ?? opening(in: loaded)
            prefetch(loaded)
            guard focus.wrappedValue == nil || focus.wrappedValue == "home-entry"
                    || focus.wrappedValue == "home-retry" else { return }
            await Task.yield()
            guard !Task.isCancelled else { return }
            // A title from further down opens on the stage, so the first row stays in sight.
            if let settled, settled.row.id != rows.first?.id, settled.card.entry.watchPath != nil {
                focus.wrappedValue = "home-hero-play"
            } else {
                focus.wrappedValue = settled?.key ?? "home-browse"
            }
        } catch LiveLibraryError.copyUnavailable {
            if !Task.isCancelled { unavailable() }
        } catch FixtureConnectionError.unauthorized {
            if !Task.isCancelled { expired() }
        } catch is CancellationError {
            return
        } catch {
            guard !Task.isCancelled, current == loads else { return }
            failed = true
            guard projection == nil else { return }
            await Task.yield()
            if focus.wrappedValue == nil || focus.wrappedValue == "home-entry" { focus.wrappedValue = "home-retry" }
        }
    }

    /// The card Home opens with: the chosen kind first, then whatever can be played.
    private func opening(in loaded: HomeProjection?) -> Spot? {
        guard let loaded else { return nil }
        let spots = loaded.rows.lazy.flatMap { row in row.cards.lazy.map { Spot(card: $0, row: row) } }
        let wanted = loaded.layout.spotlightDomain.map { $0 == "movies" ? "movie" : $0 }
        return spots.first { $0.card.entry.watchPath != nil && $0.card.domain.rawValue == wanted }
            ?? spots.first { $0.card.entry.watchPath != nil }
            ?? spots.first { _ in true }
    }

    private func prefetch(_ loaded: HomeProjection) {
        var items: [(key: String, maxPixelSize: Int, fetch: @Sendable () async throws -> Data?)] = []
        for row in loaded.rows {
            for card in row.cards.prefix(5) where items.count < 12 {
                if row.id.hasPrefix("continue-"), let still = card.episodeArtwork ?? card.animeEpisodeArtworkPath {
                    items.append((key: "details:\(still)", maxPixelSize: 960,
                                  fetch: { try await client.detailsArtwork(path: still) }))
                } else if let path = card.artwork.landscape ?? card.artwork.poster {
                    items.append((key: "home:\(path)", maxPixelSize: 640,
                                  fetch: { try await client.homeArtwork(path) }))
                }
            }
        }
        TVArtworkCache.shared.prefetch(items)
    }

    private func spot(at key: String?) -> Spot? {
        guard let key else { return nil }
        for row in projection?.rows ?? [] {
            if let card = row.cards.first(where: { row.focusKey(for: $0) == key }) {
                return Spot(card: card, row: row)
            }
        }
        return nil
    }

    /// The stage follows the focus, but not while someone hurries along a row.
    private func settle() async {
        let key = focus.wrappedValue
        guard let spot = spot(at: key), key != settled?.key else { return }
        do { try await Task.sleep(for: .milliseconds(180)) } catch { return }
        if !Task.isCancelled, focus.wrappedValue == key { settled = spot }
    }
}
