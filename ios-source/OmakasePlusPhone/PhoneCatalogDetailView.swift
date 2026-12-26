import QualificationCore
import SwiftUI

struct PhoneCatalogDetailView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient
    let card: LiveRecommendation
    var onSavedUpdated: ((Bool) -> Void)?
    var onDismissed: (() -> Void)?

    @Environment(\.dismiss) private var dismiss
    @State private var isSaved: Bool
    @State private var savingWatchlist = false
    @State private var removingWatchlist = false
    @State private var dismissing = false
    @State private var showTrackSheet = false
    /// What was saved from this screen; the card itself stays as it was loaded.
    @State private var tracked: LiveWatchState?
    @State private var trackedRating: Double?
    @State private var showTrailer = false
    @State private var feedbackMessage: String?
    @State private var errorMessage: String?
    @State private var saveHapticCount = 0

    init(
        store: PhoneSessionStore,
        client: LiveLibraryClient,
        card: LiveRecommendation,
        initiallySaved: Bool = false,
        onSavedUpdated: ((Bool) -> Void)? = nil,
        onDismissed: (() -> Void)? = nil
    ) {
        self.store = store
        self.client = client
        self.card = card
        self.onSavedUpdated = onSavedUpdated
        self.onDismissed = onDismissed
        _isSaved = State(initialValue: initiallySaved || card.saved == true || card.watchStatus == "planned")
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                heroSection
                actionSection
                if let feedbackMessage {
                    Label(feedbackMessage, systemImage: "checkmark.circle.fill")
                        .font(.subheadline)
                        .foregroundStyle(Color.appAccent)
                }
                if let errorMessage {
                    Label(errorMessage, systemImage: "exclamationmark.triangle.fill")
                        .font(.subheadline)
                        .foregroundStyle(Color.appWarning)
                }
                if let summary = card.summary, !summary.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("Overview")
                            .font(.headline)
                        Text(summary)
                            .font(.subheadline)
                            .foregroundStyle(Color.appMuted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(16)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.appSurface, in: RoundedRectangle(cornerRadius: 16))
                    .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Color.appKeyline, lineWidth: 1))
                }
            }
            .padding(16)
        }
        .background(Color.appBackground.ignoresSafeArea())
        .foregroundStyle(Color.appText)
        .navigationTitle(card.title)
        .toolbarTitleDisplayMode(.inline)
        .sensoryFeedback(.success, trigger: saveHapticCount)
        .sheet(isPresented: $showTrackSheet) {
            PhoneTrackSheet(
                store: store,
                client: client,
                kind: card.kind,
                mediaID: card.trackMediaID,
                imdbID: card.kind == "movie" ? card.id : nil,
                title: card.title,
                initialStatus: tracked?.status?.rawValue ?? card.watchStatus,
                initialProgress: tracked?.progress,
                episodeTotal: card.episodes,
                initialRating: trackedRating,
                lookUp: { [client, card] in try await client.currentEntry(for: card) },
                allowDismiss: true
            ) { result in
                tracked = (tracked ?? LiveWatchState(watchStatus: card.watchStatus)).updated(by: result)
                if let score = result.score { trackedRating = score }
                feedbackMessage = result.detail
                if result.savedToWatchlist == true || result.watchStatus == LiveTrackStatus.planned.rawValue {
                    isSaved = true
                    onSavedUpdated?(true)
                }
                if result.removeFromForYou == true {
                    onDismissed?()
                }
            }
        }
        .sheet(isPresented: $showTrailer) {
            if let trailerURL = card.youtubeTrailerURL {
                PhoneSafariView(url: trailerURL)
                    .ignoresSafeArea()
            }
        }
    }

    private var heroSection: some View {
        ZStack(alignment: .topLeading) {
            RadialGradient(
                colors: [Color.appAccent.opacity(0.14), Color.clear],
                center: .topLeading,
                startRadius: 10,
                endRadius: 240
            )
            .allowsHitTesting(false)

            HStack(alignment: .top, spacing: 14) {
                PhoneArtworkView(
                    cacheKey: "catalog-detail:\(card.key)",
                    source: .recommendation(client, card),
                    fallbackIcon: "film",
                    maxPixelSize: 520
                )
                .frame(width: 112, height: 168)
                .clipShape(.rect(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.appKeyline, lineWidth: 1))
                .shadow(color: .black.opacity(0.45), radius: 12, y: 6)

                VStack(alignment: .leading, spacing: 8) {
                    Text(card.title)
                        .font(.title3.bold())

                    let facts = metadataChips
                    if !facts.isEmpty {
                        Text(facts.joined(separator: " · "))
                            .font(.caption.weight(.medium))
                            .foregroundStyle(Color.appMuted)
                    }

                    if let genres = card.genres, !genres.isEmpty {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 6) {
                                ForEach(genres, id: \.self) { genre in
                                    Text(genre)
                                        .font(.caption2.weight(.semibold))
                                        .padding(.horizontal, 8)
                                        .padding(.vertical, 4)
                                        .background(Color.appRaised, in: Capsule())
                                        .foregroundStyle(Color.appMuted)
                                }
                            }
                        }
                    }

                    if let scoreText = formattedScore {
                        Label(scoreText, systemImage: "star.fill")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(Color.appAccent)
                    }

                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 6) {
                            statusBadges
                        }
                        VStack(alignment: .leading, spacing: 6) {
                            statusBadges
                        }
                    }
                }
            }
            .padding(14)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.appSurface, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Color.appKeyline, lineWidth: 1))
    }

    @ViewBuilder
    private var statusBadges: some View {
        if card.owned == true {
            Text("In your library")
                .font(.caption.weight(.semibold))
                .fixedSize(horizontal: true, vertical: false)
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
                .background(Color.appAccent.opacity(0.18), in: Capsule())
                .foregroundStyle(Color.appAccent)
        }
        if isSaved {
            Label("In Watchlist", systemImage: "bookmark.fill")
                .font(.caption.weight(.semibold))
                .fixedSize(horizontal: true, vertical: false)
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
                .background(Color.appRaised, in: Capsule())
                .overlay(Capsule().strokeBorder(Color.appAccent.opacity(0.45), lineWidth: 1))
                .foregroundStyle(Color.appAccent)
        }
    }

    @ViewBuilder
    private var actionSection: some View {
        let canTrack = card.trackMediaID != nil || card.kind == "movie"
        VStack(spacing: 10) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 10) {
                    primaryActionButtons(canTrack: canTrack)
                }
                VStack(spacing: 10) {
                    primaryActionButtons(canTrack: canTrack)
                }
            }

            ViewThatFits(in: .horizontal) {
                HStack(spacing: 10) {
                    secondaryActionButtons(canTrack: canTrack)
                }
                VStack(spacing: 10) {
                    secondaryActionButtons(canTrack: canTrack)
                }
            }
        }
    }

    @ViewBuilder
    private func primaryActionButtons(canTrack: Bool) -> some View {
        if !isSaved && card.owned != true && canTrack {
            Button {
                Task { await addToWatchlist() }
            } label: {
                Label(savingWatchlist ? "Saving…" : "Add to Watchlist", systemImage: "bookmark.fill")
                    .font(.subheadline.weight(.semibold))
                    .lineLimit(1)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 8)
            }
            .buttonStyle(.borderedProminent)
            .tint(Color.appAccent)
            .foregroundStyle(Color.appBackground)
            .disabled(savingWatchlist || removingWatchlist || dismissing)
            .accessibilityIdentifier("phone.catalog.watchlist")
        } else if isSaved && card.owned != true {
            Button {
                Task { await removeFromWatchlist() }
            } label: {
                Label(
                    removingWatchlist ? "Removing…" : "Remove from Watchlist",
                    systemImage: "bookmark.slash"
                )
                .font(.subheadline.weight(.semibold))
                .lineLimit(1)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 8)
            }
            .buttonStyle(.bordered)
            .tint(Color.appMuted)
            .disabled(savingWatchlist || removingWatchlist || dismissing)
            .accessibilityIdentifier("phone.catalog.removeWatchlist")
        }

        if canTrack {
            Button {
                showTrackSheet = true
            } label: {
                Label("Track & rate", systemImage: "checklist")
                    .font(.subheadline.weight(.semibold))
                    .lineLimit(1)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 8)
            }
            .buttonStyle(.bordered)
            .tint(Color.appAccent)
            .disabled(savingWatchlist || removingWatchlist || dismissing)
            .accessibilityIdentifier("phone.catalog.track")
        }
    }

    @ViewBuilder
    private func secondaryActionButtons(canTrack: Bool) -> some View {
        if card.youtubeTrailerURL != nil {
            Button {
                showTrailer = true
            } label: {
                Label("Watch Trailer", systemImage: "play.rectangle")
                    .font(.subheadline.weight(.medium))
                    .lineLimit(1)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 8)
            }
            .buttonStyle(.bordered)
            .tint(Color.appText)
            .accessibilityIdentifier("phone.catalog.trailer")
        }

        if canTrack {
            Button(role: .destructive) {
                Task { await dismissRecommendation() }
            } label: {
                Label(dismissing ? "Hiding…" : "Not for me", systemImage: "eye.slash")
                    .font(.subheadline.weight(.medium))
                    .lineLimit(1)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 8)
            }
            .buttonStyle(.bordered)
            .tint(Color.appWarning)
            .disabled(savingWatchlist || removingWatchlist || dismissing)
            .accessibilityIdentifier("phone.catalog.dismiss")
        }
    }

    private var metadataChips: [String] {
        var chips: [String] = []
        if let format = card.format, !format.isEmpty {
            chips.append(format)
        } else {
            chips.append(card.kind == "anime" ? "Anime" : card.kind == "tv" ? "TV Show" : "Movie")
        }
        if let year = card.year {
            chips.append(String(year))
        }
        if let episodes = card.episodes, episodes > 0 {
            chips.append(episodes == 1 ? "1 episode" : "\(episodes) episodes")
        }
        if card.airing == true {
            chips.append("Airing")
        }
        return chips
    }

    private var formattedScore: String? {
        guard let score = card.score else { return nil }
        let value = score == floor(score) ? String(Int(score)) : String(format: "%.1f", score)
        if let label = card.scoreLabel, !label.isEmpty {
            return "\(value)% · \(label)"
        }
        return "\(value)%"
    }

    private func addToWatchlist() async {
        savingWatchlist = true
        errorMessage = nil
        feedbackMessage = nil
        defer { savingWatchlist = false }
        do {
            let result = try await client.trackTitle(
                kind: card.kind,
                mediaID: card.trackMediaID,
                imdbID: card.kind == "movie" ? card.id : nil,
                title: card.title,
                status: LiveTrackStatus.planned.rawValue
            )
            isSaved = true
            saveHapticCount += 1
            feedbackMessage = result.detail.isEmpty ? "Added to your watchlist." : result.detail
            onSavedUpdated?(true)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            errorMessage = "Could not save to watchlist."
        }
    }

    private func removeFromWatchlist() async {
        removingWatchlist = true
        errorMessage = nil
        feedbackMessage = nil
        defer { removingWatchlist = false }
        do {
            try await client.removeFromWatchlist(kind: card.kind, id: card.id)
            isSaved = false
            saveHapticCount += 1
            feedbackMessage = "Removed from watchlist."
            onSavedUpdated?(false)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            errorMessage = "Could not remove from watchlist."
        }
    }

    private func dismissRecommendation() async {
        guard card.trackMediaID != nil || card.kind == "movie" else { return }
        dismissing = true
        errorMessage = nil
        defer { dismissing = false }
        do {
            _ = try await client.trackTitle(
                kind: card.kind,
                mediaID: card.trackMediaID,
                imdbID: card.kind == "movie" ? card.id : nil,
                title: card.title,
                status: LiveTrackStatus.notForMe.rawValue
            )
            onDismissed?()
            dismiss()
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            errorMessage = "Could not hide this title."
        }
    }
}
