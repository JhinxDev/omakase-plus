import QualificationCore
import SwiftUI

struct PhoneDiscoverView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient

    @State private var category: LiveRecommendationCategory = .anime
    @State private var recommendationsPage: LiveRecommendationsPage?
    @State private var searchPage: LiveRecommendationsPage?
    @State private var activeSearchQuery = ""
    @State private var savedKeys: Set<String> = []
    @State private var dismissedKeys: Set<String> = []
    @State private var searchText = ""
    @State private var searchSubmitToken = 0
    @State private var lastSubmittedToken = 0
    @State private var loading = false
    @State private var searchLoading = false
    @State private var savingKey: String?
    @State private var feedbackMessage: String?
    @State private var loadError: String?
    @State private var searchError: String?
    @State private var watchlistSuccessCount = 0

    private var trimmedSearch: String {
        searchText.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var isSearchMode: Bool {
        !trimmedSearch.isEmpty
    }

    private var displayedPage: LiveRecommendationsPage? {
        isSearchMode ? searchPage : recommendationsPage
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    if !isSearchMode {
                        Picker("Discover category", selection: $category) {
                            ForEach(LiveRecommendationCategory.allCases) { item in
                                Text(item.label).tag(item)
                            }
                        }
                        .pickerStyle(.segmented)
                        .padding(.horizontal, 16)
                    }
                    if let feedbackMessage {
                        PhoneNoteLine(text: phoneFeedback(feedbackMessage), kind: .success)
                            .padding(.horizontal, 16)
                    }
                    if let warnings = displayedPage?.warnings, !warnings.isEmpty {
                        ForEach(warnings) { warning in
                            PhoneNoteLine(text: warning.detail, kind: .warning)
                                .padding(.horizontal, 16)
                        }
                    }
                    if isSearchMode {
                        searchContent
                    } else {
                        recommendationsContent
                    }
                }
                .padding(.top, 8)
                .padding(.bottom, 32)
            }
            .refreshable {
                await retryLastLoad()
            }
            .phoneSoftTopScrollEdge()
            .background(Color.appBackground.ignoresSafeArea())
            .foregroundStyle(Color.appText)
            .navigationTitle("Discover")
            .toolbarTitleDisplayMode(.large)
            .phoneDemoToolbar(store: store)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    NavigationLink {
                        PhoneWatchlistView(store: store, client: client)
                    } label: {
                        Label("Watchlist", systemImage: "bookmark")
                            .labelStyle(.iconOnly)
                    }
                    .tint(Color.appText)
                    .accessibilityIdentifier("phone.discover.watchlist")
                    .accessibilityLabel("Open Watchlist")
                }
            }
            .searchable(
                text: $searchText,
                placement: .navigationBarDrawer(displayMode: .always),
                prompt: "Search anime, movies, or TV"
            )
            .autocorrectionDisabled(true)
            .onSubmit(of: .search) {
                guard !trimmedSearch.isEmpty else { return }
                searchSubmitToken += 1
            }
            .task(id: "\(trimmedSearch)|\(searchSubmitToken)|\(client.isDemo)") {
                let query = trimmedSearch
                let isImmediateSubmit = searchSubmitToken != lastSubmittedToken
                lastSubmittedToken = searchSubmitToken
                if query.isEmpty {
                    searchPage = nil
                    activeSearchQuery = ""
                    searchError = nil
                    searchLoading = false
                    return
                }
                if query.count < 2 {
                    searchPage = nil
                    activeSearchQuery = ""
                    searchError = nil
                    searchLoading = false
                    return
                }
                searchLoading = true
                searchError = nil
                if !isImmediateSubmit {
                    do {
                        try await Task.sleep(for: .milliseconds(320))
                    } catch {
                        return
                    }
                }
                guard !Task.isCancelled, trimmedSearch == query else { return }
                await runSearch(query)
            }
            .task(id: "\(category.rawValue):\(client.isDemo)") {
                await reload()
            }
            .sensoryFeedback(.selection, trigger: category)
            .sensoryFeedback(.success, trigger: watchlistSuccessCount)
        }
    }

    @ViewBuilder
    private var searchContent: some View {
        if trimmedSearch.count < 2 {
            PhoneMessage(
                icon: "magnifyingglass",
                title: "Keep typing to search",
                text: "Type at least 2 characters to search anime, movies, or TV shows."
            )
            .padding(.top, 32)
        } else if searchLoading && searchPage == nil {
            PhoneMessage(title: "Searching for “\(trimmedSearch)”…", loading: true)
                .padding(.top, 48)
        } else if let searchError, searchPage == nil {
            PhoneMessage(icon: "wifi.exclamationmark", title: searchError, actionTitle: "Retry") {
                Task { await runSearch(trimmedSearch) }
            }
            .padding(.top, 32)
        } else {
            if searchLoading {
                HStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.small)
                        .tint(Color.appAccent)
                    Text("Searching for “\(trimmedSearch)”…")
                        .font(.footnote)
                        .foregroundStyle(Color.appMuted)
                }
                .padding(.horizontal, 16)
            }
            if let searchError {
                PhoneNoteLine(text: searchError, kind: .warning)
                    .padding(.horizontal, 16)
            }
            if let searchPage {
                let visibleRows = searchPage.rows.filter { row in
                    row.cards.contains { !dismissedKeys.contains($0.key) }
                }
                ForEach(visibleRows) { row in
                    rowSection(row)
                }
                if visibleRows.isEmpty && !searchLoading {
                    PhoneMessage(
                        icon: "magnifyingglass",
                        title: "No results for “\(activeSearchQuery.isEmpty ? trimmedSearch : activeSearchQuery)”",
                        text: "Check the spelling or try another name."
                    )
                    .padding(.top, 32)
                }
            }
        }
    }

    @ViewBuilder
    private var recommendationsContent: some View {
        if loading && recommendationsPage == nil {
            PhoneMessage(title: "Loading recommendations…", loading: true)
                .padding(.top, 48)
        } else if let loadError, recommendationsPage == nil {
            PhoneMessage(icon: "wifi.exclamationmark", title: loadError, actionTitle: "Retry") {
                Task { await reload() }
            }
            .padding(.top, 32)
        } else if let recommendationsPage {
            if let loadError {
                PhoneNoteLine(text: loadError, kind: .warning)
                    .padding(.horizontal, 16)
            }
            let visibleRows = recommendationsPage.rows.filter { row in
                row.cards.contains { !dismissedKeys.contains($0.key) }
            }
            ForEach(visibleRows) { row in
                rowSection(row)
            }
            if visibleRows.isEmpty {
                PhoneMessage(
                    icon: "sparkles",
                    title: "No recommendations yet",
                    text: "Pull to refresh or switch categories above."
                )
                .padding(.top, 32)
            }
        }
    }

    private func rowSection(_ row: LiveRecommendationsPage.Row) -> some View {
        let visibleCards = row.cards.filter { !dismissedKeys.contains($0.key) }
        return Group {
            if !visibleCards.isEmpty {
                VStack(alignment: .leading, spacing: 10) {
                    PhoneSectionHeader(title: row.title)
                        .padding(.horizontal, 16)
                    ScrollView(.horizontal, showsIndicators: false) {
                        LazyHStack(alignment: .top, spacing: 12) {
                            ForEach(visibleCards) { card in
                                discoverCard(card)
                            }
                        }
                        .scrollTargetLayout()
                        .padding(.horizontal, 16)
                    }
                    .scrollTargetBehavior(.viewAligned)
                }
            }
        }
    }

    private func discoverCard(_ card: LiveRecommendation) -> some View {
        let isSaved = savedKeys.contains(card.key) || card.saved == true || card.watchStatus == "planned"
        let isOwned = card.owned == true
        let canTrack = card.trackMediaID != nil || card.kind == "movie"
        return NavigationLink {
            PhoneCatalogDetailView(
                store: store,
                client: client,
                card: card,
                initiallySaved: isSaved,
                onSavedUpdated: { saved in
                    if saved {
                        savedKeys.insert(card.key)
                    } else {
                        savedKeys.remove(card.key)
                    }
                },
                onDismissed: { dismissedKeys.insert(card.key) }
            )
        } label: {
            PhonePosterTile(
                cacheKey: "rec:\(card.key)",
                source: .recommendation(client, card),
                title: card.title,
                facts: cardSubtitle(card) ?? "",
                saved: isSaved
            )
            .frame(width: 130)
            .opacity(savingKey == card.key ? 0.5 : 1)
        }
        .buttonStyle(PhonePressButtonStyle())
        .accessibilityIdentifier("phone.discover.card.\(card.key)")
        .contextMenu {
            if !isSaved && !isOwned && canTrack {
                Button(savingKey == card.key ? "Saving…" : "Add to Watchlist", systemImage: "bookmark") {
                    Task { await saveToWatchlist(card) }
                }
                .disabled(savingKey != nil)
            }
        }
    }

    private func cardSubtitle(_ card: LiveRecommendation) -> String? {
        var parts: [String] = []
        if let year = card.year {
            parts.append(String(year))
        }
        if let score = card.score {
            let formatted = score == floor(score) ? "\(Int(score))%" : String(format: "%.1f%%", score)
            parts.append(formatted)
        }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    private func retryLastLoad() async {
        let trimmed = trimmedSearch
        if trimmed.count >= 2 {
            await runSearch(trimmed)
        } else if trimmed.isEmpty {
            await reload()
        }
    }

    private func reload(keepFeedback: Bool = false) async {
        loading = true
        loadError = nil
        if !keepFeedback {
            feedbackMessage = nil
            dismissedKeys = []
        }
        defer { loading = false }
        do {
            recommendationsPage = try await client.recommendations(category)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch is CancellationError {
            return
        } catch {
            loadError = "Could not load Discover."
        }
    }

    private func runSearch(_ query: String) async {
        searchLoading = true
        searchError = nil
        feedbackMessage = nil
        dismissedKeys = []
        defer {
            if trimmedSearch == query {
                searchLoading = false
            }
        }
        do {
            let fetched = try await client.searchCatalog(query)
            guard !Task.isCancelled, trimmedSearch == query else { return }
            searchPage = fetched
            activeSearchQuery = query
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch is CancellationError {
            return
        } catch {
            guard !Task.isCancelled, trimmedSearch == query else { return }
            searchError = "Search failed. Check your connection."
        }
    }

    private func saveToWatchlist(_ card: LiveRecommendation) async {
        savingKey = card.key
        feedbackMessage = nil
        loadError = nil
        searchError = nil
        defer { savingKey = nil }
        do {
            let result = try await client.trackTitle(
                kind: card.kind,
                mediaID: card.trackMediaID,
                imdbID: card.kind == "movie" ? card.id : nil,
                title: card.title,
                status: LiveTrackStatus.planned.rawValue
            )
            savedKeys.insert(card.key)
            watchlistSuccessCount += 1
            feedbackMessage = result.detail.isEmpty ? "Added \(card.title) to your watchlist." : result.detail
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            let message = "Could not save \(card.title) to your watchlist."
            if isSearchMode {
                searchError = message
            } else {
                loadError = message
            }
        }
    }
}
