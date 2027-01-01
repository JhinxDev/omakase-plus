import QualificationCore
import SwiftUI

enum PhoneWatchlistFilter: String, CaseIterable, Identifiable {
    case all
    case anime
    case movie
    case tv

    var id: String { rawValue }

    var label: String {
        switch self {
        case .all: "All"
        case .anime: "Anime"
        case .movie: "Movies"
        case .tv: "TV shows"
        }
    }
}

struct PhoneWatchlistView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var page: LiveRecommendationsPage?
    @State private var filter: PhoneWatchlistFilter = .all
    @State private var loading = false
    @State private var removingKey: String?
    @State private var removedKeys: Set<String> = []
    @State private var feedbackMessage: String?
    @State private var errorMessage: String?
    @State private var removeHapticCount = 0

    private var columns: [GridItem] {
        Array(
            repeating: GridItem(.flexible(), spacing: 12, alignment: .top),
            count: dynamicTypeSize.isAccessibilitySize ? 2 : 3
        )
    }

    private var visibleCards: [LiveRecommendation] {
        let allCards = page?.rows.flatMap(\.cards) ?? []
        var seen: Set<String> = []
        return allCards.filter { card in
            guard !removedKeys.contains(card.key), seen.insert(card.key).inserted else { return false }
            guard filter != .all else { return true }
            return card.kind == filter.rawValue
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 4) {
                        ForEach(PhoneWatchlistFilter.allCases) { item in
                            PhoneChip(title: item.label, isSelected: filter == item) {
                                filter = item
                            }
                        }
                    }
                    .padding(.horizontal, 16)
                }
                .accessibilityIdentifier("phone.watchlist.filter")

                if let feedbackMessage {
                    PhoneNoteLine(text: feedbackMessage, kind: .success)
                        .padding(.horizontal, 16)
                }
                if let errorMessage, visibleCards.isEmpty {
                    PhoneMessage(icon: "wifi.exclamationmark", title: errorMessage, actionTitle: "Retry") {
                        Task { await reload() }
                    }
                    .padding(.top, 48)
                } else if let errorMessage {
                    PhoneNoteLine(text: errorMessage, kind: .warning)
                        .padding(.horizontal, 16)
                }

                if loading && page == nil {
                    PhoneMessage(title: "Loading Watchlist…", loading: true)
                        .padding(.top, 48)
                } else if visibleCards.isEmpty && errorMessage == nil {
                    PhoneMessage(
                        icon: "bookmark",
                        title: filter == .all ? "Nothing saved yet" : "No saved \(filter == .tv ? "TV shows" : filter.label.lowercased())",
                        text: "Save anime, movies, or TV shows in Discover to find them here."
                    )
                    .padding(.top, 48)
                } else if !visibleCards.isEmpty {
                    LazyVGrid(columns: columns, spacing: 20) {
                        ForEach(visibleCards) { card in
                            watchlistTile(card)
                        }
                    }
                    .padding(.horizontal, 16)
                }
            }
            .padding(.top, 4)
            .padding(.bottom, 32)
        }
        .refreshable {
            await reload()
        }
        .phoneSoftTopScrollEdge()
        .background(Color.appBackground.ignoresSafeArea())
        .foregroundStyle(Color.appText)
        .navigationTitle("Watchlist")
        .toolbarTitleDisplayMode(.inline)
        .task(id: client.isDemo) {
            await reload()
        }
        .sensoryFeedback(.selection, trigger: filter)
        .sensoryFeedback(.success, trigger: removeHapticCount)
    }

    private func watchlistTile(_ card: LiveRecommendation) -> some View {
        NavigationLink {
            PhoneCatalogDetailView(
                store: store,
                client: client,
                card: card,
                initiallySaved: true,
                onSavedUpdated: { saved in
                    if saved {
                        removedKeys.remove(card.key)
                    } else {
                        removedKeys.insert(card.key)
                    }
                },
                onDismissed: {
                    removedKeys.insert(card.key)
                }
            )
        } label: {
            PhonePosterTile(
                cacheKey: "watchlist:\(card.key)",
                source: .recommendation(client, card),
                title: card.title,
                facts: subtitle(for: card)
            )
            .opacity(removingKey == card.key ? 0.45 : 1)
        }
        .buttonStyle(PhonePressButtonStyle())
        .accessibilityIdentifier("phone.watchlist.card.\(card.key)")
        .contextMenu {
            Button("Remove from Watchlist", systemImage: "bookmark.slash", role: .destructive) {
                Task { await remove(card) }
            }
        }
    }

    private func subtitle(for card: LiveRecommendation) -> String {
        let kind: String? = switch card.kind {
        case "anime": "Anime"
        case "tv": "TV"
        case "movie": "Movie"
        default: nil
        }
        return phoneFacts([kind, card.year.map { String($0) }])
    }

    private func reload(keepFeedback: Bool = false) async {
        loading = true
        errorMessage = nil
        if !keepFeedback {
            feedbackMessage = nil
            removedKeys = []
        }
        defer { loading = false }
        do {
            page = try await client.watchlistCatalog()
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch is CancellationError {
            return
        } catch {
            errorMessage = "Could not load Watchlist."
        }
    }

    private func remove(_ card: LiveRecommendation) async {
        removingKey = card.key
        errorMessage = nil
        feedbackMessage = nil
        defer { removingKey = nil }
        do {
            try await client.removeFromWatchlist(kind: card.kind, id: card.id)
            removedKeys.insert(card.key)
            removeHapticCount += 1
            feedbackMessage = "Removed \(card.title) from Watchlist."
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            errorMessage = "Could not remove \(card.title) from Watchlist."
        }
    }
}
