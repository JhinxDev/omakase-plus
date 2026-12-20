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
        case .tv: "TV Shows"
        }
    }
}

struct PhoneWatchlistView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient

    @State private var page: LiveRecommendationsPage?
    @State private var filter: PhoneWatchlistFilter = .all
    @State private var loading = false
    @State private var removingKey: String?
    @State private var removedKeys: Set<String> = []
    @State private var feedbackMessage: String?
    @State private var errorMessage: String?
    @State private var removeHapticCount = 0

    private let columns = [GridItem(.adaptive(minimum: 148, maximum: 220), spacing: 14, alignment: .top)]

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
        VStack(spacing: 0) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(PhoneWatchlistFilter.allCases) { item in
                        let isSelected = filter == item
                        Button {
                            filter = item
                        } label: {
                            Text(item.label)
                                .font(.subheadline.weight(.semibold))
                                .fixedSize(horizontal: true, vertical: false)
                                .padding(.horizontal, 14)
                                .padding(.vertical, 8)
                                .foregroundStyle(isSelected ? Color.appBackground : Color.appText)
                                .background(
                                    isSelected ? Color.appAccent : Color.appSurface,
                                    in: Capsule()
                                )
                                .overlay(
                                    Capsule().strokeBorder(
                                        isSelected ? Color.appAccent : Color.appKeyline,
                                        lineWidth: 1
                                    )
                                )
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
            }
            .accessibilityIdentifier("phone.watchlist.filter")

            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let feedbackMessage {
                        Label(feedbackMessage, systemImage: "checkmark.circle.fill")
                            .font(.footnote.weight(.medium))
                            .foregroundStyle(Color.appAccent)
                            .padding(.horizontal, 16)
                    }
                    if let errorMessage, visibleCards.isEmpty {
                        VStack(spacing: 12) {
                            Text(errorMessage)
                                .font(.subheadline)
                                .foregroundStyle(Color.appWarning)
                            Button("Retry") {
                                Task { await reload() }
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(Color.appAccent)
                            .foregroundStyle(Color.appBackground)
                        }
                        .frame(maxWidth: .infinity, minHeight: 220)
                    } else if let errorMessage {
                        Text(errorMessage)
                            .font(.subheadline)
                            .foregroundStyle(Color.appWarning)
                            .padding(.horizontal, 16)
                    }

                    if loading && page == nil {
                        ProgressView("Loading Watchlist…")
                            .tint(Color.appAccent)
                            .frame(maxWidth: .infinity, minHeight: 240)
                    } else if visibleCards.isEmpty && errorMessage == nil {
                        ContentUnavailableView(
                            filter == .all ? "No Watchlist Titles" : "No \(filter.label) in Watchlist",
                            systemImage: "bookmark",
                            description: Text("Save anime, movies, or TV shows in Discover to track or request them later.")
                        )
                        .frame(maxWidth: .infinity, minHeight: 240)
                    } else if !visibleCards.isEmpty {
                        LazyVGrid(columns: columns, spacing: 16) {
                            ForEach(visibleCards) { card in
                                watchlistTile(card)
                            }
                        }
                        .padding(.horizontal, 16)
                    }
                }
                .padding(.vertical, 12)
            }
            .refreshable {
                await reload()
            }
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
        let isOwned = card.owned == true
        return NavigationLink {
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
            VStack(alignment: .leading, spacing: 8) {
                ZStack(alignment: .topTrailing) {
                    PhoneArtworkView(
                        cacheKey: "watchlist:\(card.key)",
                        source: .recommendation(client, card),
                        maxPixelSize: 420
                    )
                    .aspectRatio(2 / 3, contentMode: .fit)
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

                if let subtitle = subtitle(for: card) {
                    Text(subtitle)
                        .font(.caption2)
                        .foregroundStyle(Color.appMuted)
                        .lineLimit(1)
                }
            }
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

    private func subtitle(for card: LiveRecommendation) -> String? {
        var parts: [String] = []
        switch card.kind {
        case "anime": parts.append("Anime")
        case "tv": parts.append("TV")
        case "movie": parts.append("Movie")
        default: break
        }
        if let year = card.year {
            parts.append(String(year))
        }
        if let state = card.request?.displayStatus, !state.isEmpty {
            parts.append(state)
        }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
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
