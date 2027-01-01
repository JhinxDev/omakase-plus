import QualificationCore
import SwiftUI

struct PhoneHomeView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient
    var onOpenSearch: () -> Void = {}

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    /// A card of the merged "Continue watching" list with the row it came from.
    private struct ContinueItem: Identifiable {
        let card: PhoneHomeCard
        let row: PhoneHomeRow

        var id: String { "\(row.id)/\(card.id)" }
    }

    @State private var projection: PhoneHomeProjection?
    @State private var loading = false
    @State private var loadError: String?
    @State private var selectedEntry: PhoneDetailSelection?
    @State private var showEditor = false
    @State private var isTabVisible = false
    @State private var playHapticCount = 0
    @State private var continueFilter: LiveLibraryKind?
    @State private var showAllContinue = false
    @State private var scrolledPast = false

    private let continueLimit = 5

    var body: some View {
        NavigationStack {
            GeometryReader { screen in
                let fullHeight = screen.size.height + screen.safeAreaInsets.top + screen.safeAreaInsets.bottom
                ScrollView {
                    VStack(alignment: .leading, spacing: 28) {
                        if let projection {
                            stage(projection, height: fullHeight * 0.55, barHeight: screen.safeAreaInsets.top)
                            rows(projection)
                        } else if loading {
                            PhoneMessage(title: "Loading Home…", loading: true)
                                .padding(.top, fullHeight * 0.34)
                        } else if let loadError {
                            PhoneMessage(icon: "wifi.exclamationmark", title: loadError, actionTitle: "Retry") {
                                Task { await loadHome() }
                            }
                            .padding(.top, fullHeight * 0.28)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.bottom, 32)
                }
                .refreshable {
                    await loadHome()
                }
                .phonePictureBar(solid: scrolledPast, height: screen.safeAreaInsets.top)
                .ignoresSafeArea(edges: .top)
            }
            .background(Color.appBackground.ignoresSafeArea())
            .foregroundStyle(Color.appText)
            .navigationTitle("Home")
            .toolbarTitleDisplayMode(.inline)
            .phoneHomeLeadingToolbar(store: store)
            .toolbar {
                ToolbarItem(placement: .principal) {
                    Text("Home")
                        .font(.headline)
                        .opacity(scrolledPast ? 1 : 0)
                        .accessibilityHidden(!scrolledPast)
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showEditor = true
                    } label: {
                        Image(systemName: "slider.horizontal.3")
                    }
                    .tint(Color.appText)
                    .accessibilityLabel("Edit Home")
                    .accessibilityIdentifier("phone.home.edit")
                    .disabled(projection?.layout == nil)
                }
            }
            .sheet(isPresented: $showEditor) {
                if let layout = projection?.layout {
                    PhoneHomeEditor(
                        store: store,
                        client: client,
                        rows: layout.rows,
                        spotlightDomain: layout.spotlightDomain
                    ) {
                        await loadHome()
                    }
                }
            }
            .task(id: "\(store.selectedLibrary?.id ?? "personal"):\(client.isDemo)") {
                await loadHome()
            }
            .onAppear {
                isTabVisible = true
                if store.consumePlaybackRefresh(for: "home") {
                    Task { await loadHome() }
                }
            }
            .onDisappear { isTabVisible = false }
            .onChange(of: store.playbackRefreshToken) { _, _ in
                guard isTabVisible else { return }
                _ = store.consumePlaybackRefresh(for: "home")
                Task { await loadHome() }
            }
            .navigationDestination(item: $selectedEntry) { item in
                PhoneTitleDetailView(store: store, client: client, kind: item.kind, entry: item.entry)
            }
            .sensoryFeedback(.impact(flexibility: .soft), trigger: playHapticCount)
            .sensoryFeedback(.selection, trigger: continueFilter)
        }
    }

    // MARK: - Spotlight

    private func spotlightCard(for key: String, in projection: PhoneHomeProjection?) -> PhoneHomeCard? {
        guard let projection else { return nil }
        return projection.rows.lazy.compactMap { row in
            row.cards.first { $0.entry.watchPath != nil && $0.domain.rawValue == key }
        }.first
    }

    private func heroCard(in projection: PhoneHomeProjection) -> PhoneHomeCard? {
        let domain = projection.layout?.spotlightDomain.map { $0 == "movies" ? "movie" : $0 }
        if let domain, let match = spotlightCard(for: domain, in: projection) {
            return match
        }
        return projection.rows.lazy.compactMap { $0.cards.first(where: { $0.entry.watchPath != nil }) }.first
    }

    /// The wide picture and the poster of the title on the stage, never another title's.
    private func stageArt(in projection: PhoneHomeProjection) -> (wide: String?, poster: String?) {
        let banner = projection.banner
        guard let card = heroCard(in: projection) else {
            return (banner.artwork.landscape, banner.artwork.poster)
        }
        let sameTitle = banner.title == card.title
        return (
            card.artwork.landscape ?? card.episodeArtwork ?? (sameTitle ? banner.artwork.landscape : nil),
            card.artwork.poster ?? (sameTitle ? banner.artwork.poster : nil)
        )
    }

    private func stage(_ projection: PhoneHomeProjection, height: CGFloat, barHeight: CGFloat) -> some View {
        let featured = heroCard(in: projection)
        let art = stageArt(in: projection)
        let title = featured?.title ?? projection.banner.title
        let facts = featured.map { stageFacts($0) } ?? phoneFacts([projection.banner.mediaDetail])
        let percent = featured?.progress.percent ?? 0

        return VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 6) {
                Text(title)
                    .font(.largeTitle.bold())
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                    .accessibilityIdentifier("phone.home.heroTitle")
                    .onGeometryChange(for: Bool.self) { proxy in
                        proxy.frame(in: .scrollView(axis: .vertical)).maxY < barHeight
                    } action: { passed in
                        scrolledPast = passed
                    }
                if !facts.isEmpty {
                    Text(facts)
                        .font(.subheadline)
                        .foregroundStyle(Color.appMuted)
                        .lineLimit(2)
                        .accessibilityIdentifier("phone.home.heroSubtitle")
                }
            }
            if percent > 0 {
                PhoneProgressLine(value: Double(percent) / 100, label: featured.flatMap { timeLeft($0) })
            }
            if let featured {
                stageButtons(featured)
            }
        }
        .padding(.horizontal, 16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .phoneWordShade()
        // With large text the words are taller than the stage and must start below the bar.
        .padding(.top, barHeight)
        .frame(maxWidth: .infinity, minHeight: height, alignment: .bottomLeading)
        .background {
            PhoneStagePicture(
                wide: art.wide.map { PhoneStagePicture.Art(key: "home:\($0)", source: .home(client, $0)) },
                poster: art.poster.map { PhoneStagePicture.Art(key: "home-poster:\($0)", source: .home(client, $0)) }
            )
        }
    }

    private func stageButtons(_ card: PhoneHomeCard) -> some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 10) {
                playButton(card)
                detailsButton(card, fill: card.entry.watchPath == nil)
            }
            VStack(spacing: 10) {
                playButton(card)
                detailsButton(card, fill: true)
            }
        }
        .padding(.top, 2)
    }

    @ViewBuilder
    private func playButton(_ card: PhoneHomeCard) -> some View {
        if card.entry.watchPath != nil {
            Button {
                play(card)
            } label: {
                Label(card.playLabel, systemImage: "play.fill")
            }
            .buttonStyle(PhonePrimaryButtonStyle())
            .disabled(store.openingPlayback)
        }
    }

    private func detailsButton(_ card: PhoneHomeCard, fill: Bool) -> some View {
        Button("Details") {
            open(card)
        }
        .buttonStyle(PhoneSecondaryButtonStyle(fill: fill))
        .accessibilityIdentifier("phone.home.heroInfo")
    }

    // MARK: - Facts

    private func remainingLabel(_ card: PhoneHomeCard) -> String {
        card.progress.remainingLabel.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func timeLeft(_ card: PhoneHomeCard) -> String? {
        let remaining = remainingLabel(card)
        return remaining.lowercased().hasSuffix(" left") ? remaining : nil
    }

    /// Where the card stands ("Episode 3", "S1 E2", a year), without the time left.
    private func place(_ card: PhoneHomeCard) -> [String?] {
        let remaining = remainingLabel(card)
        return card.subtitle
            .components(separatedBy: " · ")
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { part in
                !part.isEmpty
                    && !part.lowercased().hasSuffix(" left")
                    && (remaining.isEmpty || !part.localizedCaseInsensitiveContains(remaining))
            }
            .map { phoneLibraryNote($0) }
    }

    /// How far the series is, such as "2 of 10 watched".
    private func watchedCount(_ card: PhoneHomeCard) -> String? {
        if let done = card.progressEpisodes, let total = card.episodeTotal, total > 0 {
            return "\(done) of \(total) watched"
        }
        let remaining = remainingLabel(card)
        guard timeLeft(card) == nil, remaining.contains(where: \.isNumber) else { return nil }
        return remaining
    }

    private func stageFacts(_ card: PhoneHomeCard) -> String {
        var parts = place(card) + [watchedCount(card)]
        // Without a bar the time left stands with the other facts.
        if (card.progress.percent ?? 0) <= 0 {
            parts.append(timeLeft(card))
        }
        return phoneFacts(parts)
    }

    private func listFacts(_ card: PhoneHomeCard) -> String {
        let upNext = ["Up next", "Next episode ready"].contains(card.detailLabel) ? "Up next" : nil
        return phoneFacts(place(card) + [timeLeft(card) ?? upNext])
    }

    // MARK: - Rows

    @ViewBuilder
    private func rows(_ projection: PhoneHomeProjection) -> some View {
        let visibleRows = projection.rows.filter { !$0.cards.isEmpty }
        let continueRows = visibleRows.filter { $0.id.hasPrefix("continue-") }
        if visibleRows.isEmpty {
            PhoneMessage(
                icon: "play.rectangle",
                title: "Nothing in progress yet",
                text: "Explore Anime, Movies, or TV Shows in your Library or Discover to start watching.",
                actionTitle: "Search & Discover",
                action: onOpenSearch
            )
        } else {
            ForEach(visibleRows) { row in
                if row.id == continueRows.first?.id {
                    continueSection(continueRows)
                } else if !row.id.hasPrefix("continue-") {
                    shelfSection(row)
                }
            }
        }
    }

    private func continueSection(_ continueRows: [PhoneHomeRow]) -> some View {
        let items = continueRows.flatMap { row in row.cards.map { ContinueItem(card: $0, row: row) } }
        let order: [LiveLibraryKind] = [.anime, .tv, .movie, .cloud]
        let kinds = order.filter { kind in items.contains { $0.card.domain == kind } }
        let selected = continueFilter.flatMap { kinds.contains($0) ? $0 : nil }
        let matching = selected.map { kind in items.filter { $0.card.domain == kind } } ?? items
        let shown = showAllContinue ? matching : Array(matching.prefix(continueLimit))

        return VStack(alignment: .leading, spacing: 6) {
            PhoneSectionHeader(
                title: "Continue watching",
                identifier: "phone.home.shelf.\(continueRows.first?.id ?? "continue")"
            )
            .padding(.horizontal, 16)
            .contentShape(Rectangle())
            .contextMenu {
                ForEach(continueRows) { row in
                    Button(
                        continueRows.count == 1 ? "Hide this shelf" : "Hide \(row.label)",
                        systemImage: "eye.slash"
                    ) {
                        Task { await hideShelf(row) }
                    }
                }
            }

            if kinds.count > 1 {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 4) {
                        PhoneChip(title: "All", isSelected: selected == nil) {
                            continueFilter = nil
                        }
                        ForEach(kinds) { kind in
                            PhoneChip(title: kind == .tv ? "TV shows" : kind.label, isSelected: selected == kind) {
                                continueFilter = kind
                            }
                        }
                    }
                    .padding(.horizontal, 16)
                }
            }

            VStack(spacing: 0) {
                ForEach(shown) { item in
                    continueRow(item)
                }
            }

            if matching.count > continueLimit {
                Button(showAllContinue ? "Show less" : "Show all") {
                    showAllContinue.toggle()
                }
                .buttonStyle(PhoneQuietButtonStyle())
                .frame(maxWidth: .infinity)
                .accessibilityIdentifier("phone.home.showAll")
            }
        }
    }

    private func continueRow(_ item: ContinueItem) -> some View {
        let card = item.card
        let entry = card.entry
        let art = card.episodeArtwork ?? card.artwork.landscape ?? card.artwork.poster
        let isPoster = card.episodeArtwork == nil && card.artwork.landscape == nil
        let percent = card.progress.percent ?? 0
        let facts = listFacts(card)
        let watched = watchedCount(card)

        return HStack(alignment: .center, spacing: 12) {
            Button {
                if entry.watchPath != nil {
                    play(card)
                } else {
                    open(card)
                }
            } label: {
                PhoneThumbnail(
                    cacheKey: "home-card:\(card.id):\(art ?? "")",
                    source: art.map { .home(client, $0) },
                    isPoster: isPoster,
                    progress: Double(percent) / 100,
                    playGlyph: entry.watchPath != nil
                )
                .frame(width: 132, height: 74)
            }
            .buttonStyle(PhonePressButtonStyle())
            .disabled(entry.watchPath != nil && store.openingPlayback)
            .accessibilityLabel(entry.watchPath != nil ? "\(card.playLabel) \(card.title)" : "View details for \(card.title)")

            Button {
                open(card)
            } label: {
                VStack(alignment: .leading, spacing: 3) {
                    Text(card.title)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(Color.appText)
                        .lineLimit(dynamicTypeSize.isAccessibilitySize ? 4 : 2)
                    if !facts.isEmpty {
                        Text(facts)
                            .font(.footnote)
                            .foregroundStyle(Color.appMuted)
                            .lineLimit(dynamicTypeSize.isAccessibilitySize ? 4 : 2)
                    }
                    if let watched {
                        Text(watched)
                            .font(.footnote)
                            .foregroundStyle(Color.appDim)
                            .lineLimit(1)
                    }
                }
                .multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(PhonePressButtonStyle())

            Menu {
                cardActions(card, row: item.row)
            } label: {
                Image(systemName: "ellipsis")
                    .rotationEffect(.degrees(90))
                    .foregroundStyle(Color.appDim)
                    .frame(width: 44, height: 44)
                    .contentShape(Rectangle())
            }
            .accessibilityLabel("Options for \(card.title)")
        }
        .padding(.leading, 16)
        .padding(.trailing, 4)
        .padding(.vertical, 8)
        .contextMenu {
            viewActions(card)
            cardActions(card, row: item.row)
        }
    }

    @ViewBuilder
    private func viewActions(_ card: PhoneHomeCard) -> some View {
        Button("View details", systemImage: "info.circle") {
            open(card)
        }
        if card.entry.watchPath != nil {
            Button(card.playLabel, systemImage: "play.fill") {
                play(card)
            }
        }
    }

    /// What only a card in "Continue watching" offers.
    @ViewBuilder
    private func cardActions(_ card: PhoneHomeCard, row: PhoneHomeRow) -> some View {
        if card.domain != .cloud && (card.anilistID != nil || card.tmdbID != nil || card.domain == .movie || card.entry.mediaIdentifier != nil) {
            Button("Mark as Watched", systemImage: "checkmark.circle") {
                Task { await markWatched(card, row: row) }
            }
        }
        Button("Remove from Continue Watching", systemImage: "eye.slash", role: .destructive) {
            Task { await hideContinueCard(card, row: row) }
        }
    }

    private func shelfSection(_ row: PhoneHomeRow) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            PhoneSectionHeader(title: row.label, identifier: "phone.home.shelf.\(row.id)")
                .padding(.horizontal, 16)
                .contentShape(Rectangle())
                .contextMenu {
                    Button("Hide this shelf", systemImage: "eye.slash") {
                        Task { await hideShelf(row) }
                    }
                }
            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(alignment: .top, spacing: 12) {
                    ForEach(row.cards) { card in
                        shelfCard(card)
                    }
                }
                .scrollTargetLayout()
                .padding(.horizontal, 16)
            }
            .scrollTargetBehavior(.viewAligned)
        }
    }

    private func shelfCard(_ card: PhoneHomeCard) -> some View {
        let art = card.artwork.landscape ?? card.artwork.poster
        let facts = phoneFacts(card.subtitle.components(separatedBy: " · ").map { phoneLibraryNote($0) })
        return Button {
            open(card)
        } label: {
            VStack(alignment: .leading, spacing: 6) {
                PhoneThumbnail(
                    cacheKey: "home-card:\(card.id):\(art ?? "")",
                    source: art.map { .home(client, $0) },
                    isPoster: card.artwork.landscape == nil,
                    radius: 10
                )
                .frame(width: 220, height: 124)
                VStack(alignment: .leading, spacing: 2) {
                    Text(card.title)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(Color.appText)
                        .lineLimit(1)
                    if !facts.isEmpty {
                        Text(facts)
                            .font(.footnote)
                            .foregroundStyle(Color.appDim)
                            .lineLimit(1)
                    }
                }
            }
            .frame(width: 220, alignment: .leading)
            .accessibilityElement(children: .combine)
        }
        .buttonStyle(PhonePressButtonStyle())
        .contextMenu {
            viewActions(card)
        }
    }

    // MARK: - Actions

    private func open(_ card: PhoneHomeCard) {
        selectedEntry = PhoneDetailSelection(kind: card.domain, entry: card.entry)
    }

    private func play(_ card: PhoneHomeCard) {
        playHapticCount += 1
        Task { await store.play(card.entry) }
    }

    private func hideContinueCard(_ card: PhoneHomeCard, row: PhoneHomeRow) async {
        do {
            try await client.hideContinueWatching(domain: card.domain.rawValue, cardID: card.titleID)
            removeFromProjection(card, row: row)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            store.errorMessage = "Couldn't remove this item from Continue Watching."
        }
    }

    private func markWatched(_ card: PhoneHomeCard, row: PhoneHomeRow) async {
        do {
            _ = try await client.trackTitle(
                kind: card.domain.rawValue,
                mediaID: card.anilistID ?? card.tmdbID ?? card.entry.mediaIdentifier,
                imdbID: card.domain == .movie ? card.titleID : nil,
                title: card.title,
                status: "completed",
                progress: card.episodeTotal ?? card.progressEpisodes,
                episodeTotal: card.episodeTotal
            )
            removeFromProjection(card, row: row)
            await loadHome()
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            store.errorMessage = "Couldn't mark this title as watched."
        }
    }

    private func removeFromProjection(_ card: PhoneHomeCard, row: PhoneHomeRow) {
        guard var updated = projection else { return }
        updated.rows = updated.rows.map { existing in
            guard existing.id == row.id else { return existing }
            return PhoneHomeRow(
                id: existing.id,
                label: existing.label,
                cards: existing.cards.filter { $0.id != card.id }
            )
        }
        projection = updated
    }

    private func hideShelf(_ row: PhoneHomeRow) async {
        do {
            try await client.editHome(action: "remove", target: row.id)
            await loadHome()
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            store.errorMessage = "Couldn't hide this shelf. Home needs at least one visible shelf."
        }
    }

    private func loadHome() async {
        loading = true
        loadError = nil
        defer { loading = false }
        do {
            let loaded = try await client.homeProjection(as: PhoneHomeProjection.self)
            projection = loaded
            var prefetchItems: [(key: String, maxPixelSize: Int, source: PhoneArtworkSource)] = []
            if let stageArt = stageArt(in: loaded).wide {
                prefetchItems.append((
                    key: "home:\(stageArt)",
                    maxPixelSize: 1800,
                    source: .home(client, stageArt)
                ))
            }
            for row in loaded.rows {
                let isContinueRow = row.id.hasPrefix("continue-")
                for card in row.cards {
                    let artPath = isContinueRow
                        ? (card.episodeArtwork ?? card.artwork.landscape ?? card.artwork.poster)
                        : (card.artwork.landscape ?? card.artwork.poster)
                    guard let artPath else { continue }
                    prefetchItems.append((
                        key: "home-card:\(card.id):\(artPath)",
                        maxPixelSize: 520,
                        source: .home(client, artPath)
                    ))
                    if prefetchItems.count >= 14 { break }
                }
                if prefetchItems.count >= 14 { break }
            }
            PhoneArtworkCache.shared.prefetch(prefetchItems)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch is CancellationError {
            return
        } catch {
            loadError = "Could not load Home."
        }
    }
}
