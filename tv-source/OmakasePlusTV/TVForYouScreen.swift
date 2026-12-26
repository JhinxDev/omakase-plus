import QualificationCore
import SwiftUI
import UIKit

@MainActor
struct TVForYouScreen: View {
    let client: LiveLibraryClient
    let mode: TVCatalogMode
    let initialSelected: LiveRecommendation?
    let dismiss: () -> Void

    @State private var category: LiveRecommendationCategory = .anime
    @State private var page: LiveRecommendationsPage?
    @State private var selected: LiveRecommendation?
    @State private var selectionFocus: String?
    @State private var savedWatchlistKeys: Set<String> = []
    @State private var removedWatchlistKeys: Set<String> = []
    @State private var dismissedKeys: Set<String> = []
    @State private var loading = false
    @State private var tracking = false
    @State private var showRatePicker = false
    @State private var trackNotice: String?
    /// What the server answered after a save; newer than the card it belongs to.
    @State private var watchStates: [String: LiveWatchState] = [:]
    @State private var error: String?
    @FocusState private var focus: String?

    init(
        client: LiveLibraryClient,
        mode: TVCatalogMode,
        initialSelected: LiveRecommendation? = nil,
        dismiss: @escaping () -> Void
    ) {
        self.client = client
        self.mode = mode
        self.initialSelected = initialSelected
        self.dismiss = dismiss
        _selected = State(initialValue: initialSelected)
    }

    private var headerTitle: String {
        switch mode {
        case .forYou: "For You"
        case .watchlist: "Watchlist"
        case .search: "Search results"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 24) {
            HStack(spacing: 18) {
                VStack(alignment: .leading, spacing: 6) {
                    Text(headerTitle)
                        .font(.title2.bold()).accessibilityAddTraits(.isHeader)
                    if case .search(let query) = mode {
                        Text(query).font(.callout).foregroundStyle(Color.tvMuted).lineLimit(1)
                    } else if mode == .watchlist {
                        Text("Anime, Movies & TV Shows").font(.callout).foregroundStyle(Color.tvMuted).lineLimit(1)
                    }
                }
                Spacer()
                if mode == .forYou && selected == nil {
                    ForEach(LiveRecommendationCategory.allCases) { item in
                        action(item.label, key: item.id, selected: item == category) {
                            selectionFocus = nil
                            error = nil
                            category = item
                        }
                        .accessibilityAddTraits(item == category ? .isSelected : [])
                    }
                }
                action("Close", key: "close", icon: "xmark") { dismiss() }
            }
            if let selected {
                titleDetails(selected)
            } else if loading {
                ProgressView(
                    mode == .forYou
                        ? "Loading recommendations"
                        : mode == .watchlist ? "Loading Watchlist" : "Searching…"
                )
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let page {
                ScrollView {
                    VStack(alignment: .leading, spacing: 36) {
                        ForEach(page.warnings ?? []) { warning in
                            VStack(alignment: .leading, spacing: 5) {
                                Text(warning.label).font(.callout.bold())
                                Text(warning.detail).font(.caption).foregroundStyle(Color.tvMuted)
                            }
                        }
                        let hasVisible = page.rows.contains { row in
                            row.cards.contains {
                                !dismissedKeys.contains($0.key)
                                    && (mode != .watchlist || !removedWatchlistKeys.contains($0.key))
                            }
                        }
                        if !hasVisible {
                            Text(emptyMessage(page))
                                .foregroundStyle(Color.tvMuted).font(.body)
                        }
                        ForEach(page.rows.filter { !$0.cards.isEmpty }) { row in
                            shelf(row)
                        }
                    }
                    .padding(.horizontal, 12).padding(.vertical, 20)
                }
            } else if let error {
                VStack(alignment: .leading, spacing: 20) {
                    Text(error).foregroundStyle(Color.tvWarning)
                    action("Try again", key: "retry") { Task { await load() } }
                }
            }
        }
        .padding(.horizontal, 88).padding(.vertical, 54)
        .foregroundStyle(Color.tvText)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(Color.tvBackground.ignoresSafeArea())
        .defaultFocus($focus, defaultFocusKey)
        .task(id: "\(mode.id):\(category.rawValue)") { await load() }
        .onExitCommand {
            if selected != nil { closeDetails() }
            else { dismiss() }
        }
        .accessibilityIdentifier(
            mode == .forYou ? "for-you" : mode == .watchlist ? "watchlist" : "catalog-search"
        )
    }

    private var defaultFocusKey: String {
        if selected != nil { return "title-back" }
        return selectionFocus ?? (mode == .forYou ? category.id : "close")
    }

    private func emptyMessage(_ page: LiveRecommendationsPage) -> String {
        switch mode {
        case .forYou:
            return "No recommendations are available right now."
        case .watchlist:
            return "Nothing in your watchlist yet. Save anime, movies, or TV shows from For You or Search."
        case .search:
            if page.warnings?.isEmpty == false { return "No matches in the catalogs that responded." }
            return "No matching titles."
        }
    }

    private func action(_ label: String, key: String, icon: String? = nil, selected: Bool = false,
                        perform: @escaping () -> Void) -> some View {
        Button(action: perform) {
            if let icon { Label(label, systemImage: icon) }
            else { Text(label) }
        }
        .buttonStyle(TVActionStyle(focused: focus == key, compact: true, selected: selected))
        .focusEffectDisabled()
        .focused($focus, equals: key)
        .accessibilityIdentifier("for-you." + key)
    }

    private func shelf(_ row: LiveRecommendationsPage.Row) -> some View {
        let cards = row.cards.filter {
            !dismissedKeys.contains($0.key)
                && (mode != .watchlist || !removedWatchlistKeys.contains($0.key))
        }
        return Group {
            if !cards.isEmpty {
                VStack(alignment: .leading, spacing: 12) {
                    Text(row.title).font(.title3.bold()).accessibilityAddTraits(.isHeader)
                    ScrollView(.horizontal) {
                        LazyHStack(alignment: .top, spacing: 26) {
                            ForEach(cards) { card in
                                let key = row.key + ":" + card.key
                                let isSaved = !removedWatchlistKeys.contains(card.key)
                                    && (savedWatchlistKeys.contains(card.key) || card.saved == true || card.watchStatus == "planned")
                                Button {
                                    selectionFocus = key
                                    error = nil
                                    trackNotice = nil
                                    showRatePicker = false
                                    selected = card
                                } label: {
                                    VStack(alignment: .leading, spacing: 10) {
                                        TVRecommendationPoster(card: card, client: client)
                                            .frame(width: 196, height: 268)
                                        Text(card.title).font(.callout.weight(.semibold))
                                            .lineLimit(2, reservesSpace: true)
                                        if isSaved {
                                            Text("In Watchlist").font(.caption).foregroundStyle(Color.tvAccent)
                                        } else if card.owned == true {
                                            Text("In Library").font(.caption).foregroundStyle(Color.tvAccent)
                                        }
                                    }
                                    .frame(width: 196, alignment: .topLeading)
                                    .padding(10)
                                    .background(focus == key ? Color.tvRaised : Color.clear,
                                                in: RoundedRectangle(cornerRadius: 12))
                                    .overlay {
                                        if focus == key {
                                            RoundedRectangle(cornerRadius: 12).strokeBorder(Color.tvFocus, lineWidth: 3)
                                        }
                                    }
                                }
                                .buttonStyle(TVBareButtonStyle())
                                .focusEffectDisabled()
                                .focused($focus, equals: key)
                            }
                        }
                        .padding(4)
                    }
                    .focusSection()
                }
            }
        }
    }

    private func titleDetails(_ card: LiveRecommendation) -> some View {
        HStack(alignment: .top, spacing: 36) {
            TVRecommendationPoster(card: card, client: client).frame(width: 288, height: 414)
            VStack(alignment: .leading, spacing: 18) {
                Text(card.title).font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
                let meta = recommendationMeta(card)
                if !meta.isEmpty {
                    Text(meta.joined(separator: " · "))
                        .font(.callout.weight(.semibold))
                        .foregroundStyle(Color.tvAccent)
                }
                if let genres = card.genres, !genres.isEmpty {
                    Text(genres.joined(separator: " · "))
                        .font(.caption)
                        .foregroundStyle(Color.tvMuted)
                }
                if card.trailerID != nil {
                    Label("Trailer available on iPhone & Web", systemImage: "play.rectangle")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(Color.tvMuted)
                }
                if let summary = card.summary, !summary.isEmpty {
                    Text(summary).font(.body).foregroundStyle(Color.tvMuted).lineLimit(5)
                }
                let savedToWatchlist = !removedWatchlistKeys.contains(card.key)
                    && (savedWatchlistKeys.contains(card.key)
                        || card.saved == true
                        || card.watchStatus == "planned")
                if let trackNotice {
                    Text(trackNotice).font(.callout.weight(.semibold)).foregroundStyle(Color.tvAccent)
                }
                if let error { Text(error).font(.callout).foregroundStyle(Color.tvWarning) }
                VStack(alignment: .leading, spacing: 14) {
                    HStack(spacing: 16) {
                        action("Back", key: "title-back", icon: "chevron.left", perform: closeDetails)
                        action(savedToWatchlist ? "Remove from Watchlist" : "Add to Watchlist",
                               key: "watchlist",
                               icon: savedToWatchlist ? "bookmark.slash" : "bookmark",
                               selected: savedToWatchlist) {
                            Task {
                                if savedToWatchlist {
                                    await removeFromWatchlist(card)
                                } else {
                                    await track(card, status: "planned", score: nil)
                                }
                            }
                        }
                        .disabled(tracking)
                    }
                    if card.trackMediaID != nil || card.kind == "movie" {
                        HStack(spacing: 16) {
                            action(tracking ? "Saving…" : "Mark Watched", key: "mark-watched", icon: "checkmark.circle") {
                                Task { await track(card, status: "completed", score: nil) }
                            }
                            .disabled(tracking)
                            action("Rate", key: "rate-toggle", icon: "star", selected: showRatePicker) {
                                showRatePicker.toggle()
                            }
                            .disabled(tracking)
                            action("Not for me", key: "dismiss", icon: "eye.slash") {
                                Task { await track(card, status: "not_for_me", score: nil) }
                            }
                            .disabled(tracking)
                        }
                    }
                }
                if showRatePicker {
                    let firstHalf: [Double] = [6.0, 7.0, 7.5, 8.0]
                    let secondHalf: [Double] = [8.5, 9.0, 9.5, 10.0]
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 12) {
                            ForEach(firstHalf + secondHalf, id: \.self) { value in
                                let text = value == floor(value) ? String(Int(value)) : String(format: "%.1f", value)
                                action("\(text)/10", key: "rate-\(text)") {
                                    Task { await rate(card, score: value) }
                                }
                                .disabled(tracking)
                            }
                        }
                        VStack(alignment: .leading, spacing: 10) {
                            HStack(spacing: 12) {
                                ForEach(firstHalf, id: \.self) { value in
                                    let text = value == floor(value) ? String(Int(value)) : String(format: "%.1f", value)
                                    action("\(text)/10", key: "rate-\(text)") {
                                        Task { await rate(card, score: value) }
                                    }
                                    .disabled(tracking)
                                }
                            }
                            HStack(spacing: 12) {
                                ForEach(secondHalf, id: \.self) { value in
                                    let text = value == floor(value) ? String(Int(value)) : String(format: "%.1f", value)
                                    action("\(text)/10", key: "rate-\(text)") {
                                        Task { await rate(card, score: value) }
                                    }
                                    .disabled(tracking)
                                }
                            }
                        }
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 20)
        .focusSection()
        .task(id: card.key) {
            await Task.yield()
            guard !Task.isCancelled, selected?.key == card.key else { return }
            focus = "title-back"
        }
    }

    private func recommendationMeta(_ card: LiveRecommendation) -> [String] {
        var parts: [String] = []
        if let format = card.format, !format.isEmpty { parts.append(format) }
        if let year = card.year { parts.append(String(year)) }
        if let episodes = card.episodes, episodes > 0 { parts.append("\(episodes) ep") }
        if let score = card.score {
            let num = score == floor(score) ? String(Int(score)) : String(format: "%.1f", score)
            parts.append(card.scoreLabel.map { "\(num)% \($0)" } ?? "\(num)%")
        }
        if card.airing == true { parts.append("Airing") }
        return parts
    }

    private func closeDetails() {
        selected = nil
        error = nil
        trackNotice = nil
        showRatePicker = false
        let key = selectionFocus
        Task { @MainActor in
            await Task.yield()
            focus = key
        }
    }

    private func load() async {
        let wanted = category
        let activeMode = mode
        loading = true
        page = nil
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
        showRatePicker = false
        defer { tracking = false }
        do {
            try await client.removeFromWatchlist(kind: card.kind, id: card.id)
            savedWatchlistKeys.remove(card.key)
            removedWatchlistKeys.insert(card.key)
            watchStates[card.key] = LiveWatchState(status: nil)
            if mode == .watchlist {
                closeDetails()
                return
            }
            trackNotice = "Removed from watchlist."
            if selected?.key == card.key { focus = "title-back" }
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
        switch LiveRatingPlan.keeping(watchState(card), kind: card.kind, episodeTotal: card.episodes) {
        case .refuse(let reason):
            showRatePicker = false
            error = nil
            trackNotice = reason
            focus = "title-back"
        case .send(let status, let progress):
            await track(card, status: status.rawValue, progress: progress, score: score)
        }
    }

    private func track(_ card: LiveRecommendation, status: String, progress: Int? = nil,
                       score: Double?) async {
        guard !tracking else { return }
        tracking = true
        error = nil
        showRatePicker = false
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
                if status == "not_for_me" {
                    closeDetails()
                    return
                }
            }
            trackNotice = result.detail
            if selected?.key == card.key { focus = "title-back" }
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

    var body: some View {
        GeometryReader { geometry in
            ZStack {
                Color.tvSurface
                if let image {
                    Image(uiImage: image).resizable().scaledToFill()
                } else {
                    Image(systemName: "film.stack").font(.largeTitle).foregroundStyle(Color.tvMuted)
                }
            }
            .frame(width: geometry.size.width, height: geometry.size.height)
            .clipShape(RoundedRectangle(cornerRadius: geometry.size.width / 22))
        }
        .accessibilityHidden(true)
        .task(id: "\(card.key):\(card.posterURL?.absoluteString ?? "")") {
            let key = "rec:\(card.key):\(card.posterURL?.absoluteString ?? "")"
            if let cached = TVArtworkCache.shared.cached(for: key) {
                image = cached
                return
            }
            image = nil
            let loaded = await TVArtworkCache.shared.load(key: key, maxPixelSize: 640) {
                try await client.recommendationArtwork(card)
            }
            if !Task.isCancelled {
                image = loaded
            }
        }
    }
}
