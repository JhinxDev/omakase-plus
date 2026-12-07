import QualificationCore
import SwiftUI

struct PhoneDiscoverView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient

    @State private var category: LiveRecommendationCategory = .anime
    @State private var page: LiveRecommendationsPage?
    @State private var savedKeys: Set<String> = []
    @State private var dismissedKeys: Set<String> = []
    @State private var searchText = ""
    @State private var searching = false
    @State private var loading = false
    @State private var savingKey: String?
    @State private var feedbackMessage: String?
    @State private var loadError: String?
    @State private var watchlistSuccessCount = 0

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                if !searching {
                    Picker("Discover category", selection: $category) {
                        ForEach(LiveRecommendationCategory.allCases) { item in
                            Text(item.label).tag(item)
                        }
                    }
                    .pickerStyle(.segmented)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 10)
                }

                ScrollView {
                    VStack(alignment: .leading, spacing: 20) {
                        if let feedbackMessage {
                            Label(feedbackMessage, systemImage: "checkmark.circle.fill")
                                .font(.footnote.weight(.medium))
                                .foregroundStyle(Color.appAccent)
                                .padding(.horizontal, 16)
                        }
                        if let warnings = page?.warnings, !warnings.isEmpty {
                            ForEach(warnings) { warning in
                                Label(warning.detail, systemImage: "info.circle")
                                    .font(.caption)
                                    .foregroundStyle(Color.appWarning)
                                    .padding(.horizontal, 16)
                            }
                        }
                        if loading && page == nil {
                            ProgressView("Loading recommendations…")
                                .tint(Color.appAccent)
                                .frame(maxWidth: .infinity, minHeight: 240)
                        } else if let loadError, page == nil {
                            VStack(spacing: 14) {
                                Text(loadError)
                                    .font(.subheadline)
                                    .foregroundStyle(Color.appWarning)
                                    .multilineTextAlignment(.center)
                                Button("Retry") {
                                    Task { await retryLastLoad() }
                                }
                                .buttonStyle(.borderedProminent)
                                .tint(Color.appAccent)
                                .foregroundStyle(Color.appBackground)
                            }
                            .padding(24)
                            .frame(maxWidth: .infinity, minHeight: 240)
                        } else if let page {
                            if let loadError {
                                Text(loadError)
                                    .font(.footnote)
                                    .foregroundStyle(Color.appWarning)
                                    .padding(.horizontal, 16)
                            }
                            ForEach(page.rows) { row in
                                rowSection(row)
                            }
                            if page.rows.isEmpty {
                                if searching && !searchText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                                    ContentUnavailableView.search(text: searchText.trimmingCharacters(in: .whitespacesAndNewlines))
                                        .frame(maxWidth: .infinity, minHeight: 220)
                                } else {
                                    ContentUnavailableView(
                                        "No Recommendations Yet",
                                        systemImage: "sparkles",
                                        description: Text("Pull to refresh or switch categories above.")
                                    )
                                    .frame(maxWidth: .infinity, minHeight: 220)
                                }
                            }
                        }
                    }
                    .padding(.vertical, 12)
                }
                .refreshable {
                    await retryLastLoad()
                }
            }
            .phoneSoftTopScrollEdge()
            .background(Color.appBackground.ignoresSafeArea())
            .foregroundStyle(Color.appText)
            .navigationTitle("Discover")
            .toolbarTitleDisplayMode(.inline)
            .phoneDemoToolbar(store: store)
            .searchable(text: $searchText, prompt: "Search anime, movies, or TV")
            .onSubmit(of: .search) {
                let trimmed = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !trimmed.isEmpty else { return }
                searching = true
                Task { await runSearch(trimmed) }
            }
            .onChange(of: searchText) { _, newValue in
                if newValue.isEmpty && searching {
                    searching = false
                    Task { await reload() }
                }
            }
            .task(id: "\(category.rawValue):\(client.isDemo)") {
                if !searching {
                    await reload()
                }
            }
            .sensoryFeedback(.selection, trigger: category)
            .sensoryFeedback(.success, trigger: watchlistSuccessCount)
        }
    }

    private func rowSection(_ row: LiveRecommendationsPage.Row) -> some View {
        let visibleCards = row.cards.filter { !dismissedKeys.contains($0.key) }
        return Group {
            if !visibleCards.isEmpty {
                VStack(alignment: .leading, spacing: 12) {
                    Text(row.title)
                        .font(.title3.bold())
                        .padding(.horizontal, 16)
                    ScrollView(.horizontal, showsIndicators: false) {
                        LazyHStack(alignment: .top, spacing: 14) {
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
        let isSaved = savedKeys.contains(card.key) || card.saved == true
        let isOwned = card.owned == true
        let canTrack = card.trackMediaID != nil || card.kind == "movie"
        return VStack(alignment: .leading, spacing: 8) {
            NavigationLink {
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
                VStack(alignment: .leading, spacing: 8) {
                    ZStack(alignment: .topTrailing) {
                        PhoneArtworkView(
                            cacheKey: "rec:\(card.key)",
                            source: .recommendation(client, card),
                            maxPixelSize: 420
                        )
                        .frame(width: 140, height: 210)
                        .clipShape(.rect(cornerRadius: 12))
                        .overlay(
                            RoundedRectangle(cornerRadius: 12)
                                .strokeBorder(Color.appKeyline, lineWidth: 1)
                        )

                        if isOwned {
                            Text("In Library")
                                .font(.caption2.weight(.semibold))
                                .padding(.horizontal, 7)
                                .padding(.vertical, 3)
                                .background(Color.appBackground.opacity(0.85), in: Capsule())
                                .overlay(Capsule().strokeBorder(Color.appAccent.opacity(0.5), lineWidth: 0.75))
                                .foregroundStyle(Color.appAccent)
                                .padding(6)
                        }
                    }

                    Text(card.title)
                        .font(.caption.weight(.semibold))
                        .lineLimit(2)
                        .foregroundStyle(Color.appText)
                        .multilineTextAlignment(.leading)

                    if let subtitle = cardSubtitle(card) {
                        Text(subtitle)
                            .font(.caption2)
                            .foregroundStyle(Color.appMuted)
                            .lineLimit(1)
                    }
                }
                .frame(width: 140, alignment: .leading)
                .accessibilityElement(children: .combine)
            }
            .buttonStyle(PhonePressButtonStyle())

            if isSaved {
                Label("In Watchlist", systemImage: "bookmark.fill")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(Color.appAccent)
            } else if !isOwned && canTrack {
                Button {
                    Task { await saveToWatchlist(card) }
                } label: {
                    Label(
                        savingKey == card.key ? "Saving…" : "Watchlist",
                        systemImage: "bookmark"
                    )
                    .font(.caption2.weight(.semibold))
                    .frame(maxWidth: .infinity)
                    .frame(minHeight: 28)
                }
                .buttonStyle(.bordered)
                .tint(Color.appAccent)
                .disabled(savingKey != nil)
            }
        }
        .frame(width: 140, alignment: .leading)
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
        let trimmed = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        if searching && !trimmed.isEmpty {
            await runSearch(trimmed)
        } else {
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
            page = try await client.recommendations(category)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch is CancellationError {
            return
        } catch {
            loadError = "Could not load Discover."
        }
    }

    private func runSearch(_ query: String) async {
        loading = true
        loadError = nil
        feedbackMessage = nil
        dismissedKeys = []
        defer { loading = false }
        do {
            page = try await client.searchCatalog(query)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch is CancellationError {
            return
        } catch {
            loadError = "Search failed. Check your connection."
        }
    }

    private func saveToWatchlist(_ card: LiveRecommendation) async {
        savingKey = card.key
        feedbackMessage = nil
        loadError = nil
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
            loadError = "Could not save \(card.title) to your watchlist."
        }
    }
}
