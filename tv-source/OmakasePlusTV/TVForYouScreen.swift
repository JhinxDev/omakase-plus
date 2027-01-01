import QualificationCore
import SwiftUI
import UIKit

/// For You, the watchlist and search results: the stage tells about the focused title, the rows
/// slide under it. Choosing one opens its page.
@MainActor
struct TVForYouScreen: View {
    let client: LiveLibraryClient
    let mode: TVCatalogMode
    let initialSelected: LiveRecommendation?
    /// False when the page was chosen in the top bar, where the focus then stays.
    let takesFocus: Bool
    /// True while the top bar would take the focus from a row that is out of sight.
    let lockNavigation: (Bool) -> Void
    /// True while a panel stands in front of everything.
    let coverNavigation: (Bool) -> Void
    let leave: () -> Void

    @State private var category: LiveRecommendationCategory = .anime
    @State private var page: LiveRecommendationsPage?
    /// The card the stage tells about.
    @State private var staged: LiveRecommendation?
    @State private var selected: LiveRecommendation?
    @State private var selectionFocus: String?
    @State private var currentRow: String?
    @State private var savedWatchlistKeys: Set<String> = []
    @State private var removedWatchlistKeys: Set<String> = []
    @State private var dismissedKeys: Set<String> = []
    @State private var loading = false
    @State private var tracking = false
    @State private var showRatePicker = false
    @State private var synopsisOpen = false
    @State private var trackNotice: String?
    /// What the server answered after a save; newer than the card it belongs to.
    @State private var watchStates: [String: LiveWatchState] = [:]
    @State private var error: String?
    @FocusState private var focus: String?

    init(
        client: LiveLibraryClient,
        mode: TVCatalogMode,
        initialSelected: LiveRecommendation? = nil,
        takesFocus: Bool = false,
        lockNavigation: @escaping (Bool) -> Void,
        coverNavigation: @escaping (Bool) -> Void,
        leave: @escaping () -> Void
    ) {
        self.client = client
        self.mode = mode
        self.initialSelected = initialSelected
        self.takesFocus = takesFocus
        self.lockNavigation = lockNavigation
        self.coverNavigation = coverNavigation
        self.leave = leave
        _selected = State(initialValue: initialSelected)
    }

    private var rows: [LiveRecommendationsPage.Row] {
        (page?.rows ?? []).compactMap { row in
            let cards = row.cards.filter {
                !dismissedKeys.contains($0.key)
                    && (mode != .watchlist || !removedWatchlistKeys.contains($0.key))
            }
            return cards.isEmpty ? nil : .init(key: row.key, title: row.title, cards: cards)
        }
    }

    private var belowFirstRow: Bool { currentRow != nil && currentRow != rows.first?.key }

    var body: some View {
        ZStack(alignment: .topLeading) {
            TVBackdrop(picture: (selected ?? staged).map { .recommendation($0, client: client) },
                       height: selected == nil ? 880 : TVLayout.screen.height)
            list.shown(selected == nil)
            if let selected { titlePage(selected) }
        }
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height, alignment: .topLeading)
        .foregroundStyle(Color.tvText)
        .disabled(showRatePicker)
        .overlay {
            if showRatePicker, let selected {
                TVRatingPanel(title: selected.title, current: nil, choose: { score in
                    closeRating()
                    Task { await rate(selected, score: score) }
                }, close: closeRating)
            }
        }
        .task(id: "\(mode.id):\(category.rawValue)") { await load() }
        .task(id: focus) { await settle() }
        .onChange(of: focus) { _, key in follow(key) }
        .onChange(of: showRatePicker) { _, open in coverNavigation(open) }
        .onExitCommand {
            if showRatePicker { closeRating() }
            else if selected != nil { closeDetails() }
            else { leave() }
        }
        .fullScreenCover(isPresented: $synopsisOpen, onDismiss: { focus = "read-more" }) {
            if let selected, let summary = selected.summary {
                TVSynopsisScreen(title: selected.title, synopsis: summary) { synopsisOpen = false }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier(
            mode == .forYou ? "for-you" : mode == .watchlist ? "watchlist" : "catalog-search"
        )
    }

    // MARK: The rows

    @ViewBuilder
    private var list: some View {
        if let error, page == nil {
            TVMessage(title: error, text: "Check the connection to your server and try again.") {
                action("Try again", key: "retry", role: .primary) { Task { await load() } }
            }
            .padding(.horizontal, TVLayout.side)
            .padding(.top, 400)
            .focusSection()
        } else if page != nil {
            if rows.isEmpty {
                TVMessage(title: emptyTitle, text: emptyText) { EmptyView() }
                    .padding(.horizontal, TVLayout.side)
                    .padding(.top, 400)
            } else {
                stage
                shelves
            }
        } else if loading {
            TVPageLoading(label: loadingLabel)
        }
        header
            .environment(\.tvFocusLocked, belowFirstRow)
            // Built again after a title was open. Otherwise its buttons take the focus without
            // telling VoiceOver.
            .id(selected == nil)
    }

    /// Which part of For You, or what was searched for.
    private var header: some View {
        HStack(spacing: 14) {
            switch mode {
            case .forYou:
                ForEach(LiveRecommendationCategory.allCases) { item in
                    action(item.label, key: item.id, compact: true, selected: item == category) {
                        guard item != category else { return }
                        selectionFocus = nil
                        error = nil
                        category = item
                    }
                    .accessibilityAddTraits(item == category ? .isSelected : [])
                }
            case .search(let query):
                TVSectionTitle(text: "Results for “\(query)”")
            case .watchlist:
                EmptyView()
            }
            Spacer(minLength: 40)
            if let notice = LiveServerWords.incomplete(page?.warnings ?? []) {
                Text(notice)
                    .font(.caption).foregroundStyle(Color.tvWarning).lineLimit(2)
                    .frame(maxWidth: 900, alignment: .trailing)
            }
        }
        .frame(minHeight: 56)
        .padding(.horizontal, TVLayout.side)
        .focusSection()
        .padding(.top, TVLayout.top)
    }

    private var stage: some View {
        TVStage(id: staged?.key ?? "", title: staged?.title ?? "", facts: staged.map(facts) ?? "",
                summary: staged?.summary) { EmptyView() }
            .padding(.horizontal, TVLayout.side)
            .frame(height: TVLayout.stageBottom - TVLayout.top - 72, alignment: .bottomLeading)
            .padding(.top, TVLayout.top + 72)
    }

    private var shelves: some View {
        TVShelfStack(row: currentRow) {
            ForEach(rows) { row in
                TVShelf(title: row.title, spacing: 32) {
                    ForEach(row.cards) { card in poster(card, key: row.key + ":" + card.key) }
                }
                .id(row.key)
            }
        }
    }

    private func poster(_ card: LiveRecommendation, key: String) -> some View {
        let focused = focus == key
        return Button {
            selectionFocus = key
            error = nil
            trackNotice = nil
            selected = card
        } label: {
            VStack(alignment: .leading, spacing: 2) {
                TVRecommendationPoster(card: card, client: client)
                    .frame(width: 208, height: 312)
                    .overlay(alignment: .topTrailing) {
                        if mode != .watchlist, isSaved(card) {
                            Image(systemName: "bookmark.fill")
                                .font(.system(size: 20, weight: .bold))
                                .foregroundStyle(Color.tvAccent)
                                .frame(width: 40, height: 40)
                                .background(.black.opacity(0.7), in: .circle)
                                .padding(10)
                        }
                    }
                    .tvPicture(focused: focused)
                    .padding(.bottom, 12)
                Text(card.title).font(.caption.weight(.semibold)).lineLimit(1)
                Text(tvFacts([card.year.map(String.init), card.format]))
                    .font(.caption2).foregroundStyle(Color.tvMuted).lineLimit(1, reservesSpace: true)
            }
            .frame(width: 208, alignment: .leading)
        }
        .buttonStyle(TVLibraryTileStyle())
        .focused($focus, equals: key)
        .zIndex(focused ? 1 : 0)
        .accessibilityLabel(card.title)
        .accessibilityValue(isSaved(card) ? "In Watchlist" : card.owned == true ? "In your library" : "")
    }

    // MARK: The title page

    private func titlePage(_ card: LiveRecommendation) -> some View {
        let saved = isSaved(card)
        return TVStage(
            id: card.key,
            title: card.title,
            facts: tvFacts([facts(card), card.owned == true ? "In your library" : nil]),
            summary: card.summary,
            summaryLines: 5,
            notice: error ?? trackNotice,
            noticeIsWarning: error != nil
        ) {
            VStack(alignment: .leading, spacing: 26) {
                HStack(spacing: 20) {
                    action(saved ? "Remove from Watchlist" : "Add to Watchlist", key: "watchlist",
                           icon: saved ? "bookmark.slash" : "bookmark", role: saved ? .plain : .primary) {
                        Task {
                            if saved {
                                await removeFromWatchlist(card)
                            } else {
                                await track(card, status: "planned", score: nil)
                            }
                        }
                    }
                    if card.trackMediaID != nil || card.kind == "movie" {
                        action(tracking ? "Saving…" : "Mark Watched", key: "mark-watched") {
                            Task { await track(card, status: "completed", score: nil) }
                        }
                        action("Rate", key: "rate-toggle") { showRatePicker = true }
                        action("Not for me", key: "dismiss") {
                            Task { await track(card, status: "not_for_me", score: nil) }
                        }
                    }
                    if card.summary?.isEmpty == false {
                        action("Read more", key: "read-more") { synopsisOpen = true }
                    }
                }
                .focusSection()
                if card.trailerID != nil {
                    Text("The trailer plays in the iPhone app and on the web.")
                        .font(.caption).foregroundStyle(Color.tvDim)
                }
            }
        }
        .padding(.horizontal, TVLayout.side)
        .frame(height: 830, alignment: .bottomLeading)
        .padding(.top, TVLayout.top)
        .task(id: card.key) {
            await Task.yield()
            guard !Task.isCancelled, selected?.key == card.key else { return }
            focus = firstAction(for: card)
        }
    }

    /// A second press on the poster must not take a saved title off the watchlist.
    private func firstAction(for card: LiveRecommendation) -> String {
        guard isSaved(card) else { return "watchlist" }
        if card.summary?.isEmpty == false { return "read-more" }
        return card.trackMediaID != nil || card.kind == "movie" ? "rate-toggle" : "watchlist"
    }

    // MARK: Words

    private var loadingLabel: String {
        switch mode {
        case .forYou: "Loading recommendations"
        case .watchlist: "Loading Watchlist"
        case .search: "Searching…"
        }
    }

    private var emptyTitle: String {
        switch mode {
        case .forYou: "No recommendations right now."
        case .watchlist: "Nothing in your watchlist yet."
        case .search: "No matching titles."
        }
    }

    private var emptyText: String? {
        switch mode {
        case .forYou: "Watch or rate a few titles, and ideas show up here."
        case .watchlist: "Save anime, movies or TV shows from For You or Search."
        case .search: page?.warnings?.isEmpty == false ? "Not every catalog answered. Try again in a moment." : nil
        }
    }

    private func facts(_ card: LiveRecommendation) -> String {
        var score: String?
        if let value = card.score {
            let number = value == floor(value) ? String(Int(value)) : String(format: "%.1f", value)
            score = card.scoreLabel.map { "\(number)% \($0)" } ?? "\(number)%"
        }
        return tvFacts([
            card.format, card.year.map(String.init),
            card.episodes.flatMap { $0 > 0 ? "\($0) episode\($0 == 1 ? "" : "s")" : nil },
            card.airing == true ? "Airing" : nil,
            card.genres?.prefix(2).joined(separator: " · "), score,
        ])
    }

    private func isSaved(_ card: LiveRecommendation) -> Bool {
        !removedWatchlistKeys.contains(card.key)
            && (savedWatchlistKeys.contains(card.key) || card.saved == true || card.watchStatus == "planned")
    }

    private func action(_ label: String, key: String, icon: String? = nil, role: TVActionStyle.Role = .plain,
                        compact: Bool = false, selected: Bool = false,
                        perform: @escaping () -> Void) -> some View {
        Button(action: perform) {
            if let icon { Label(label, systemImage: icon) }
            else { Text(label) }
        }
        .buttonStyle(TVActionStyle(focused: focus == key, role: role, compact: compact, selected: selected))
        .fixedSize()
        .focused($focus, equals: key)
        .accessibilityLabel(label)
        .accessibilityIdentifier("for-you." + key)
    }

    // MARK: Focus

    private func spot(at key: String?) -> (row: String, card: LiveRecommendation)? {
        guard let key else { return nil }
        for row in rows {
            if let card = row.cards.first(where: { row.key + ":" + $0.key == key }) { return (row.key, card) }
        }
        return nil
    }

    private func follow(_ key: String?) {
        guard let key, selected == nil else { return }
        currentRow = spot(at: key)?.row ?? rows.first?.key
        lockNavigation(belowFirstRow)
    }

    /// The stage follows the focus, but not while someone hurries along a row.
    private func settle() async {
        let key = focus
        guard selected == nil, let card = spot(at: key)?.card, card.key != staged?.key else { return }
        do { try await Task.sleep(for: .milliseconds(180)) } catch { return }
        if !Task.isCancelled, focus == key { staged = card }
    }

    private func closeRating() {
        showRatePicker = false
        Task { @MainActor in
            await Task.yield()
            focus = "rate-toggle"
        }
    }

    private func closeDetails() {
        // Opened for one title only: back means back to where it was chosen.
        if initialSelected != nil && selectionFocus == nil {
            leave()
            return
        }
        let gone = selected
        selected = nil
        error = nil
        trackNotice = nil
        let key = spot(at: selectionFocus) == nil ? neighbour(of: gone) : selectionFocus
        staged = spot(at: key)?.card
        Task { @MainActor in
            await Task.yield()
            if let key { focus = key } else { leave() }
        }
    }

    /// The card that took the place of one that has just left its row.
    private func neighbour(of card: LiveRecommendation?) -> String? {
        let old = page?.rows.first { row in row.cards.contains { row.key + ":" + $0.key == selectionFocus } }
        if let old, let place = old.cards.firstIndex(where: { $0.key == card?.key }),
           let row = rows.first(where: { $0.key == old.key }) {
            let after = old.cards[place...].first { candidate in row.cards.contains { $0.key == candidate.key } }
            return (after ?? row.cards.last).map { row.key + ":" + $0.key }
        }
        return rows.first.flatMap { row in row.cards.first.map { row.key + ":" + $0.key } }
    }

    private func load() async {
        let wanted = category
        let activeMode = mode
        loading = true
        page = nil
        staged = nil
        currentRow = nil
        error = nil
        trackNotice = nil
        showRatePicker = false
        defer { if category == wanted && mode == activeMode { loading = false } }
        do {
            let fetched: LiveRecommendationsPage
            switch activeMode {
            case .forYou:
                fetched = try await client.recommendations(wanted)
            case .search(let searchQuery):
                fetched = try await client.searchCatalog(searchQuery)
            case .watchlist:
                fetched = try await client.watchlistCatalog()
            }
            guard !Task.isCancelled, category == wanted, mode == activeMode else { return }
            page = fetched
            savedWatchlistKeys = []
            removedWatchlistKeys = []
            dismissedKeys = []
            staged = rows.first?.cards.first
            currentRow = rows.first?.key
            guard takesFocus, selected == nil, let row = rows.first, let card = row.cards.first else { return }
            await Task.yield()
            focus = row.key + ":" + card.key
        } catch {
            guard !Task.isCancelled, category == wanted, mode == activeMode else { return }
            self.error = switch activeMode {
            case .forYou: "Couldn’t load For You."
            case .search: "Couldn’t search the catalog."
            case .watchlist: "Couldn’t load your Watchlist."
            }
        }
    }

    private func removeFromWatchlist(_ card: LiveRecommendation) async {
        guard !tracking else { return }
        tracking = true
        error = nil
        trackNotice = nil
        defer { tracking = false }
        do {
            try await client.removeFromWatchlist(kind: card.kind, id: card.id)
            savedWatchlistKeys.remove(card.key)
            removedWatchlistKeys.insert(card.key)
            watchStates[card.key] = LiveWatchState(status: nil)
            guard selected?.key == card.key else { return }
            if mode == .watchlist {
                closeDetails()
                return
            }
            trackNotice = "Removed from watchlist."
        } catch {
            guard selected?.key == card.key else { return }
            self.error = "Couldn’t update your watchlist."
        }
    }

    private func watchState(_ card: LiveRecommendation) -> LiveWatchState {
        watchStates[card.key] ?? LiveWatchState(watchStatus: card.watchStatus)
    }

    /// A rating leaves the watch status and progress as they are.
    private func rate(_ card: LiveRecommendation, score: Double) async {
        // Chosen while another change is still on its way: it waits for its turn.
        while tracking { try? await Task.sleep(for: .milliseconds(60)) }
        switch LiveRatingPlan.keeping(watchState(card), kind: card.kind, episodeTotal: card.episodes) {
        case .refuse(let reason):
            error = nil
            trackNotice = reason
        case .send(let status, let progress):
            await track(card, status: status.rawValue, progress: progress, score: score)
        }
    }

    private func track(_ card: LiveRecommendation, status: String, progress: Int? = nil,
                       score: Double?) async {
        guard !tracking else { return }
        tracking = true
        error = nil
        trackNotice = nil
        defer { tracking = false }
        do {
            let result = try await client.trackTitle(
                kind: card.kind,
                mediaID: card.trackMediaID,
                imdbID: card.kind == "movie" ? card.id : nil,
                title: card.title,
                status: status,
                progress: progress,
                episodeTotal: card.episodes,
                score: score
            )
            watchStates[card.key] = watchState(card).updated(by: result)
            if status == "planned" || result.savedToWatchlist == true {
                removedWatchlistKeys.remove(card.key)
                savedWatchlistKeys.insert(card.key)
            }
            if status == "not_for_me" || result.removeFromForYou == true {
                dismissedKeys.insert(card.key)
            }
            guard selected?.key == card.key else { return }
            if status == "not_for_me" {
                closeDetails()
                return
            }
            trackNotice = LiveServerWords.feedback(result.detail)
        } catch {
            guard selected?.key == card.key else { return }
            self.error = "Couldn’t save your rating or watch status."
        }
    }
}

@MainActor
struct TVRecommendationPoster: View {
    let card: LiveRecommendation
    let client: LiveLibraryClient
    @State private var image: UIImage?

    init(card: LiveRecommendation, client: LiveLibraryClient) {
        self.card = card
        self.client = client
        _image = State(initialValue: TVArtworkCache.shared.cached(for: Self.cacheKey(card)))
    }

    nonisolated static func cacheKey(_ card: LiveRecommendation) -> String {
        "rec:\(card.key):\(card.posterURL?.absoluteString ?? "")"
    }

    var body: some View {
        ZStack {
            if let image { TVCardPicture(image: image) } else { TVArtworkPlaceholder(compact: true) }
        }
        .accessibilityHidden(true)
        .task(id: Self.cacheKey(card)) {
            let key = Self.cacheKey(card)
            if let cached = TVArtworkCache.shared.cached(for: key) {
                if image !== cached { image = cached }
                return
            }
            image = nil
            let card = card, client = client
            let loaded = await TVArtworkCache.shared.load(key: key, maxPixelSize: 640) {
                try await client.recommendationArtwork(card)
            }
            if !Task.isCancelled { image = loaded }
        }
    }
}
