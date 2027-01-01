import QualificationCore
import SwiftUI

struct PhoneCatalogDetailView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient
    let card: LiveRecommendation
    var onSavedUpdated: ((Bool) -> Void)?
    var onDismissed: (() -> Void)?

    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var scrolledPast = false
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
        GeometryReader { screen in
            let fullHeight = screen.size.height + screen.safeAreaInsets.top + screen.safeAreaInsets.bottom
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    header(height: fullHeight, barHeight: screen.safeAreaInsets.top)
                    actionSection
                        .padding(.horizontal, 16)
                    if let feedbackMessage {
                        PhoneNoteLine(text: phoneFeedback(feedbackMessage), kind: .success)
                            .padding(.horizontal, 16)
                    }
                    if let errorMessage {
                        PhoneNoteLine(text: errorMessage, kind: .warning)
                            .padding(.horizontal, 16)
                    }
                    if let summary = card.summary, !summary.isEmpty {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("Overview")
                                .font(.title3.bold())
                                .accessibilityAddTraits(.isHeader)
                            Text(summary)
                                .font(.subheadline)
                                .foregroundStyle(Color.appMuted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(.horizontal, 16)
                        .padding(.top, 10)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.bottom, 32)
            }
            .phonePictureBar(solid: scrolledPast, height: screen.safeAreaInsets.top)
            .ignoresSafeArea(edges: .top)
        }
        .background(Color.appBackground.ignoresSafeArea())
        .foregroundStyle(Color.appText)
        .navigationTitle(card.title)
        .toolbarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .principal) {
                Text(card.title)
                    .font(.headline)
                    .lineLimit(1)
                    .opacity(scrolledPast ? 1 : 0)
                    .accessibilityHidden(!scrolledPast)
            }
        }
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

    /// The poster, blurred, behind the sharp poster with its title and facts.
    private func header(height: CGFloat, barHeight: CGFloat) -> some View {
        let layout = dynamicTypeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 14))
            : AnyLayout(HStackLayout(alignment: .bottom, spacing: 14))
        let facts = phoneFacts(metadataChips)
        var extra: [String?] = (card.genres ?? []).prefix(2).map { Optional($0) }
        extra.append(formattedScore)
        let taste = phoneFacts(extra)

        return layout {
            Color.appRaised
                .frame(width: 120, height: 180)
                .overlay {
                    PhoneArtworkView(
                        cacheKey: "catalog-detail:\(card.key)",
                        source: .recommendation(client, card),
                        maxPixelSize: 520
                    )
                }
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .accessibilityHidden(true)

            VStack(alignment: .leading, spacing: 8) {
                Text(card.title)
                    .font(.title.bold())
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                    .accessibilityIdentifier("phone.catalog.title")
                    .onGeometryChange(for: Bool.self) { proxy in
                        proxy.frame(in: .scrollView(axis: .vertical)).maxY < barHeight
                    } action: { passed in
                        scrolledPast = passed
                    }
                VStack(alignment: .leading, spacing: 2) {
                    if !facts.isEmpty {
                        Text(facts)
                    }
                    if !taste.isEmpty {
                        Text(taste)
                    }
                }
                .font(.subheadline)
                .foregroundStyle(Color.appMuted)
                .fixedSize(horizontal: false, vertical: true)
                if isSaved {
                    Label("In Watchlist", systemImage: "bookmark.fill")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(Color.appMuted)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, 16)
        .padding(.top, barHeight)
        .padding(.bottom, 4)
        .frame(maxWidth: .infinity, minHeight: height * 0.4, alignment: .bottomLeading)
        .background {
            PhoneStagePicture(
                wide: nil,
                poster: PhoneStagePicture.Art(
                    key: "catalog-backdrop:\(card.key)",
                    source: .recommendation(client, card)
                )
            )
        }
    }

    @ViewBuilder
    private var actionSection: some View {
        let canTrack = card.trackMediaID != nil || card.kind == "movie"
        let busy = savingWatchlist || removingWatchlist || dismissing
        VStack(spacing: 10) {
            if !isSaved && card.owned != true && canTrack {
                Button {
                    Task { await addToWatchlist() }
                } label: {
                    Label(savingWatchlist ? "Saving…" : "Add to Watchlist", systemImage: "bookmark.fill")
                }
                .buttonStyle(PhonePrimaryButtonStyle())
                .disabled(busy)
                .accessibilityIdentifier("phone.catalog.watchlist")
            }

            ViewThatFits(in: .horizontal) {
                HStack(spacing: 10) {
                    greyButtons(canTrack: canTrack)
                }
                VStack(spacing: 10) {
                    greyButtons(canTrack: canTrack)
                }
            }

            ViewThatFits(in: .horizontal) {
                HStack(spacing: 28) {
                    quietButtons(canTrack: canTrack)
                }
                VStack(spacing: 2) {
                    quietButtons(canTrack: canTrack)
                }
            }
            .disabled(busy)
        }
    }

    @ViewBuilder
    private func greyButtons(canTrack: Bool) -> some View {
        if canTrack {
            Button {
                showTrackSheet = true
            } label: {
                Label("Track & rate", systemImage: "star")
            }
            .buttonStyle(PhoneSecondaryButtonStyle())
            .disabled(savingWatchlist || removingWatchlist || dismissing)
            .accessibilityIdentifier("phone.catalog.track")
        }

        if card.youtubeTrailerURL != nil {
            Button {
                showTrailer = true
            } label: {
                Label("Watch Trailer", systemImage: "play.rectangle")
            }
            .buttonStyle(PhoneSecondaryButtonStyle())
            .accessibilityIdentifier("phone.catalog.trailer")
        }
    }

    @ViewBuilder
    private func quietButtons(canTrack: Bool) -> some View {
        if isSaved && card.owned != true {
            Button(role: .destructive) {
                Task { await removeFromWatchlist() }
            } label: {
                Label(removingWatchlist ? "Removing…" : "Remove from Watchlist", systemImage: "bookmark.slash")
            }
            .buttonStyle(PhoneQuietButtonStyle())
            .accessibilityIdentifier("phone.catalog.removeWatchlist")
        }

        if canTrack {
            Button {
                Task { await dismissRecommendation() }
            } label: {
                Label(dismissing ? "Hiding…" : "Not for me", systemImage: "eye.slash")
            }
            .buttonStyle(PhoneQuietButtonStyle())
            .accessibilityIdentifier("phone.catalog.dismiss")
        }
    }

    private var metadataChips: [String] {
        var chips: [String] = []
        if let format = card.format, !format.isEmpty {
            chips.append(format)
        } else {
            chips.append(card.kind == "anime" ? "Anime" : card.kind == "tv" ? "TV show" : "Movie")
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
            return "\(value)%\u{00A0}·\u{00A0}\(label)"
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
