import QualificationCore
import SwiftUI

struct PhoneLibraryView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient

    @State private var selectedKind: LiveLibraryKind = .anime
    @State private var selectedView: LiveLibraryViewFilter = .collection
    @State private var searchText = ""
    @State private var activeQuery = ""
    @State private var searchSubmitToken = 0
    @State private var lastSubmittedToken = 0
    @State private var lastFilterContext = ""
    @State private var page: LiveLibraryPage?
    @State private var items: [LiveLibraryEntry] = []
    @State private var nextOffset: Int?
    @State private var loading = false
    @State private var errorMessage: String?
    @State private var isTabVisible = false
    @State private var playHapticCount = 0

    private let columns = [GridItem(.adaptive(minimum: 148), spacing: 14, alignment: .top)]

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                Picker("Library section", selection: $selectedKind) {
                    ForEach([LiveLibraryKind.anime, .movie, .tv]) { kind in
                        Text(kind.label).tag(kind)
                    }
                }
                .pickerStyle(.segmented)
                .padding(.horizontal, 16)
                .padding(.vertical, 10)

                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        if selectedView != .watched && selectedView != .watchlist,
                           let continueList = page?.continueWatching,
                           !continueList.isEmpty,
                           activeQuery.isEmpty {
                            continueSection(continueList)
                        }
                        if let errorMessage, items.isEmpty {
                            VStack(spacing: 12) {
                                Text(errorMessage)
                                    .font(.subheadline)
                                    .foregroundStyle(Color.appWarning)
                                Button("Retry") {
                                    Task { await loadPage(offset: 0, append: false) }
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
                        if items.isEmpty && loading {
                            ProgressView("Loading \(selectedKind.label)…")
                                .tint(Color.appAccent)
                                .frame(maxWidth: .infinity, minHeight: 240)
                        } else if items.isEmpty && errorMessage == nil {
                            if !activeQuery.isEmpty {
                                ContentUnavailableView.search(text: activeQuery)
                                    .frame(maxWidth: .infinity, minHeight: 220)
                            } else {
                                ContentUnavailableView(
                                    selectedView == .watchlist ? "No Watchlist \(selectedKind.label)" : "No \(selectedKind.label) Yet",
                                    systemImage: selectedView == .watchlist ? "bookmark" : "film.stack",
                                    description: Text(
                                        selectedView == .watchlist
                                            ? "Save \(selectedKind.label.lowercased()) in Discover to track or request them here."
                                            : "Add titles to your watchlist in Discover or connect your server library."
                                    )
                                )
                                .frame(maxWidth: .infinity, minHeight: 220)
                            }
                        } else if !items.isEmpty {
                            LazyVGrid(columns: columns, spacing: 16) {
                                ForEach(items) { entry in
                                    NavigationLink {
                                        if selectedView == .watchlist && entry.watchPath == nil && selectedKind != .cloud {
                                            PhoneCatalogDetailView(
                                                store: store,
                                                client: client,
                                                card: catalogCard(from: entry),
                                                initiallySaved: true,
                                                onSavedUpdated: { saved in
                                                    if !saved {
                                                        Task { await loadPage(offset: 0, append: false) }
                                                    }
                                                }
                                            )
                                        } else {
                                            PhoneTitleDetailView(store: store, client: client, kind: selectedKind, entry: entry)
                                        }
                                    } label: {
                                        posterTile(entry)
                                    }
                                    .buttonStyle(PhonePressButtonStyle())
                                }
                            }
                            .padding(.horizontal, 16)

                            if let nextOffset {
                                Button {
                                    Task { await loadPage(offset: nextOffset, append: true) }
                                } label: {
                                    if loading {
                                        ProgressView().tint(Color.appAccent)
                                    } else {
                                        Text("Load more")
                                    }
                                }
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 12)
                                .buttonStyle(.bordered)
                                .tint(Color.appAccent)
                                .padding(.horizontal, 16)
                            }
                        }
                    }
                    .padding(.vertical, 12)
                }
                .refreshable {
                    await loadPage(offset: 0, append: false)
                }
            }
            .phoneSoftTopScrollEdge()
            .background(Color.appBackground.ignoresSafeArea())
            .foregroundStyle(Color.appText)
            .navigationTitle("Library")
            .toolbarTitleDisplayMode(.inline)
            .phoneDemoToolbar(store: store)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Picker("View", selection: $selectedView) {
                            ForEach(LiveLibraryViewFilter.allCases) { view in
                                Text(view.label).tag(view)
                            }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Image(
                                systemName: selectedView == .collection
                                    ? "line.3.horizontal.decrease.circle"
                                    : "line.3.horizontal.decrease.circle.fill"
                            )
                            Text(selectedView.label)
                                .font(.subheadline.weight(.medium))
                        }
                        .foregroundStyle(selectedView == .collection ? Color.appText : Color.appAccent)
                    }
                    .accessibilityIdentifier("phone.library.viewFilter")
                    .accessibilityLabel("Filter library view, currently \(selectedView.label)")
                }
            }
            .searchable(text: $searchText, prompt: "Filter \(selectedKind.label.lowercased())")
            .autocorrectionDisabled(true)
            .onChange(of: selectedKind) { _, _ in
                items = []
                nextOffset = nil
            }
            .onSubmit(of: .search) {
                searchSubmitToken += 1
            }
            .task(id: "\(selectedKind.rawValue):\(selectedView.rawValue):\(store.selectedLibrary?.id ?? "personal"):\(client.isDemo):\(searchText.trimmingCharacters(in: .whitespacesAndNewlines)):\(searchSubmitToken)") {
                let context = "\(selectedKind.rawValue):\(selectedView.rawValue):\(store.selectedLibrary?.id ?? "personal"):\(client.isDemo)"
                let query = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
                let contextChanged = context != lastFilterContext
                let isImmediateSubmit = searchSubmitToken != lastSubmittedToken
                lastFilterContext = context
                lastSubmittedToken = searchSubmitToken
                if !contextChanged && !isImmediateSubmit && !query.isEmpty {
                    do {
                        try await Task.sleep(for: .milliseconds(250))
                    } catch {
                        return
                    }
                }
                guard !Task.isCancelled else { return }
                activeQuery = query
                await loadPage(offset: 0, append: false)
            }
            .onAppear {
                isTabVisible = true
                if store.consumePlaybackRefresh(for: "library") {
                    Task { await loadPage(offset: 0, append: false) }
                }
            }
            .onDisappear { isTabVisible = false }
            .onChange(of: store.playbackRefreshToken) { _, _ in
                guard isTabVisible else { return }
                _ = store.consumePlaybackRefresh(for: "library")
                Task { await loadPage(offset: 0, append: false) }
            }
            .sensoryFeedback(.selection, trigger: selectedKind)
            .sensoryFeedback(.selection, trigger: selectedView)
            .sensoryFeedback(.impact(flexibility: .soft), trigger: playHapticCount)
        }
    }

    private func continueSection(_ list: [LiveLibraryEntry]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Continue Watching")
                .font(.headline)
                .padding(.horizontal, 16)
            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(spacing: 12) {
                    ForEach(list) { entry in
                        VStack(alignment: .leading, spacing: 6) {
                            ZStack(alignment: .bottomTrailing) {
                                NavigationLink {
                                    PhoneTitleDetailView(store: store, client: client, kind: selectedKind, entry: entry)
                                } label: {
                                    PhoneArtworkView(
                                        cacheKey: "lib-cw:\(selectedKind.rawValue):\(entry.id)",
                                        source: .entry(client, entry, true)
                                    )
                                    .frame(width: 190, height: 107)
                                    .clipShape(RoundedRectangle(cornerRadius: 10))
                                    .overlay(
                                        RoundedRectangle(cornerRadius: 10)
                                            .strokeBorder(Color.white.opacity(0.1), lineWidth: 0.5)
                                    )
                                }
                                .buttonStyle(PhonePressButtonStyle())

                                if entry.featuredPath != nil || entry.watchPath != nil {
                                    Button {
                                        playHapticCount += 1
                                        Task { await store.play(entry, featured: entry.featuredPath != nil) }
                                    } label: {
                                        Image(systemName: "play.fill")
                                            .font(.caption2.bold())
                                            .foregroundStyle(.white)
                                            .frame(width: 30, height: 30)
                                            .phoneOverlayControl(in: Circle())
                                            .shadow(color: .black.opacity(0.45), radius: 4, y: 2)
                                            .frame(minWidth: 44, minHeight: 44)
                                            .contentShape(Rectangle())
                                    }
                                    .buttonStyle(PhonePressButtonStyle())
                                    .disabled(store.openingPlayback)
                                    .accessibilityLabel("Play \(entry.title)")
                                    .padding(2)
                                }

                                if let pct = entry.progress, pct > 0 {
                                    ProgressView(value: min(1, max(0, pct)))
                                        .tint(Color.appAccent)
                                        .padding(.horizontal, 8)
                                        .padding(.bottom, 6)
                                        .allowsHitTesting(false)
                                }
                            }
                            NavigationLink {
                                PhoneTitleDetailView(store: store, client: client, kind: selectedKind, entry: entry)
                            } label: {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(entry.title)
                                        .font(.caption.weight(.semibold))
                                        .lineLimit(1)
                                        .foregroundStyle(Color.appText)
                                    if !entry.note.isEmpty {
                                        Text(entry.note)
                                            .font(.caption2)
                                            .foregroundStyle(Color.appMuted)
                                            .lineLimit(1)
                                    }
                                }
                                .frame(width: 190, alignment: .leading)
                        .contextMenu {
                            if entry.featuredPath != nil || entry.watchPath != nil {
                                Button("Play", systemImage: "play.fill") {
                                    playHapticCount += 1
                                    Task { await store.play(entry, featured: entry.featuredPath != nil) }
                                }
                            }
                            if selectedKind != .cloud, store.selectedLibrary == nil,
                               entry.mediaIdentifier != nil || selectedKind == .movie {
                                Button("Mark as Watched", systemImage: "checkmark.circle") {
                                    Task { await markContinueWatched(entry) }
                                }
                            }
                            if store.selectedLibrary == nil {
                                Button("Remove from Continue Watching", systemImage: "eye.slash", role: .destructive) {
                                    Task { await hideContinueEntry(entry) }
                                }
                            }
                        }
                            }
                            .buttonStyle(PhonePressButtonStyle())
                        }
                        .frame(width: 190, alignment: .leading)
                        .contextMenu {
                            if entry.featuredPath != nil || entry.watchPath != nil {
                                Button("Play", systemImage: "play.fill") {
                                    playHapticCount += 1
                                    Task { await store.play(entry, featured: entry.featuredPath != nil) }
                                }
                            }
                            if selectedKind != .cloud, store.selectedLibrary == nil,
                               entry.mediaIdentifier != nil || selectedKind == .movie {
                                Button("Mark as Watched", systemImage: "checkmark.circle") {
                                    Task { await markContinueWatched(entry) }
                                }
                            }
                            if store.selectedLibrary == nil {
                                Button("Remove from Continue Watching", systemImage: "eye.slash", role: .destructive) {
                                    Task { await hideContinueEntry(entry) }
                                }
                            }
                        }
                    }
                }
                .scrollTargetLayout()
                .padding(.horizontal, 16)
            }
            .scrollTargetBehavior(.viewAligned)
        }
    }

    private func catalogCard(from entry: LiveLibraryEntry) -> LiveRecommendation {
        let resolvedID: String = switch selectedKind {
        case .anime: entry.anilistID.map(String.init) ?? entry.id
        case .tv: entry.tmdbID.map(String.init) ?? entry.id
        case .movie, .cloud: entry.id
        }
        return LiveRecommendation(
            id: resolvedID,
            kind: selectedKind.rawValue,
            title: entry.title,
            posterURL: entry.posterURL,
            summary: entry.summary,
            canRequest: selectedKind != .cloud,
            year: entry.year,
            episodes: entry.episodeTotal,
            genres: entry.genres,
            tmdbID: entry.tmdbID,
            owned: entry.watchPath != nil,
            saved: true,
            watchStatus: entry.watchStatus ?? "planned"
        )
    }

    private func posterTile(_ entry: LiveLibraryEntry) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            PhoneArtworkView(
                cacheKey: "lib-poster:\(selectedKind.rawValue):\(entry.id)",
                source: .entry(client, entry, false)
            )
            .aspectRatio(2 / 3, contentMode: .fit)
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.appKeyline, lineWidth: 1))

            Text(entry.title)
                .font(.subheadline.weight(.semibold))
                .lineLimit(2)
                .foregroundStyle(Color.appText)
            HStack(spacing: 6) {
                if !entry.note.isEmpty {
                    Text(entry.note)
                        .lineLimit(1)
                }
                if let rating = entry.rating {
                    Label(String(format: "%.1f", rating), systemImage: "star.fill")
                        .foregroundStyle(Color.appAccent)
                        .fixedSize(horizontal: true, vertical: false)
                        .layoutPriority(1)
                }
            }
            .font(.caption)
            .foregroundStyle(Color.appMuted)
        }
        .accessibilityElement(children: .combine)
    }

    private func markContinueWatched(_ entry: LiveLibraryEntry) async {
        do {
            _ = try await client.trackTitle(
                kind: selectedKind.rawValue,
                mediaID: entry.mediaIdentifier,
                imdbID: selectedKind == .movie ? entry.id : nil,
                title: entry.title,
                status: "completed",
                progress: entry.episodeTotal ?? entry.progressEpisodes,
                episodeTotal: entry.episodeTotal
            )
            await loadPage(offset: 0, append: false)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            store.errorMessage = "Couldn't mark this title as watched."
        }
    }

    private func hideContinueEntry(_ entry: LiveLibraryEntry) async {
        do {
            try await client.hideContinueWatching(domain: selectedKind.rawValue, cardID: entry.id)
            await loadPage(offset: 0, append: false)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch {
            store.errorMessage = "Couldn't remove this item from Continue Watching."
        }
    }

    private func loadPage(offset: Int, append: Bool) async {
        loading = true
        errorMessage = nil
        defer { loading = false }
        do {
            let loaded = try await client.page(
                kind: selectedKind,
                title: nil,
                offset: offset,
                query: activeQuery,
                view: selectedView
            )
            page = loaded
            nextOffset = loaded.nextOffset
            if append {
                let existingIDs = Set(items.map(\.id))
                items.append(contentsOf: loaded.items.filter { !existingIDs.contains($0.id) })
            } else {
                items = loaded.items
            }
            let prefetchTargets = loaded.items.prefix(18).map { entry in
                (
                    key: "grid:\(selectedKind.rawValue):\(entry.id)",
                    maxPixelSize: 420,
                    source: PhoneArtworkSource.entry(client, entry, false)
                )
            }
            PhoneArtworkCache.shared.prefetch(prefetchTargets)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch is CancellationError {
            return
        } catch {
            errorMessage = "Could not load \(selectedKind.label)."
        }
    }
}
