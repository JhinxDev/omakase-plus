import QualificationCore
import SwiftUI

struct PhoneLibraryView: View {
    @Bindable var store: PhoneSessionStore
    let client: LiveLibraryClient

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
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
    /// A page that could not be added waits for a tap instead of loading by itself.
    @State private var appendFailed = false
    /// Counts the loads, so that a slow one cannot overwrite a newer one.
    @State private var loadGeneration = 0
    @State private var pageSerial = 0
    @State private var searchOpen = false
    @FocusState private var searchFocused: Bool

    private var columns: [GridItem] {
        Array(
            repeating: GridItem(.flexible(), spacing: 12, alignment: .top),
            count: dynamicTypeSize.isAccessibilitySize ? 2 : 3
        )
    }

    var body: some View {
        NavigationStack {
            ScrollViewReader { scroll in
                ScrollView {
                    // The field is outside the lazy part: it must exist before it can take the keyboard,
                    // also when the page is scrolled down.
                    VStack(alignment: .leading, spacing: 20) {
                        if searchOpen {
                            searchField
                        }

                        sections
                    }
                    .id(Self.pageTop)
                    .padding(.top, 8)
                    .padding(.bottom, 32)
                }
                .refreshable {
                    await loadPage(offset: 0, append: false)
                }
                .scrollDismissesKeyboard(.interactively)
                .phoneListBar()
                .background(Color.appBackground.ignoresSafeArea())
                .foregroundStyle(Color.appText)
                .navigationTitle("Library")
                .toolbarTitleDisplayMode(.large)
                .phoneDemoToolbar(store: store)
                .toolbar {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button {
                            searchOpen = true
                            scroll.scrollTo(Self.pageTop, anchor: .top)
                            searchFocused = true
                        } label: {
                            Image(systemName: "magnifyingglass")
                        }
                        .tint(Color.appText)
                        .accessibilityLabel("Filter \(phoneNoun(selectedKind))")
                        .accessibilityIdentifier("phone.library.searchButton")
                    }
                    ToolbarItem(placement: .topBarTrailing) {
                        viewMenu
                    }
                }
                .onChange(of: selectedKind) { _, _ in clear() }
                .onChange(of: store.selectedLibrary?.id) { _, _ in clear() }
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
    }

    private static let pageTop = "library.top"

    private var sections: some View {
        LazyVStack(alignment: .leading, spacing: 20) {
            Picker("Library section", selection: $selectedKind) {
                ForEach([LiveLibraryKind.anime, .movie, .tv]) { kind in
                    Text(kind.label).tag(kind)
                }
            }
            .pickerStyle(.segmented)
            .padding(.horizontal, 16)

            if let continueList = shownContinueList {
                continueSection(continueList)
                if !items.isEmpty {
                    PhoneSectionHeader(
                        title: selectedView == .collection ? "All \(phoneNoun(selectedKind))" : selectedView.label,
                        identifier: "phone.library.all"
                    )
                    .padding(.horizontal, 16)
                    .padding(.top, 8)
                    .padding(.bottom, -8)
                }
            }

            results
        }
    }

    /// "Continue watching" stands above the grid, except while filtering and in the views of
    /// finished and saved titles.
    private var shownContinueList: [LiveLibraryEntry]? {
        guard selectedView != .watched, selectedView != .watchlist, activeQuery.isEmpty,
              let list = page?.continueWatching, !list.isEmpty else { return nil }
        return list
    }

    /// Opens from the bar, so that the page does not start with a row of its own for it.
    private var searchField: some View {
        HStack(spacing: 12) {
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass")
                    .foregroundStyle(Color.appDim)
                    .accessibilityHidden(true)
                TextField("Filter \(phoneNoun(selectedKind))", text: $searchText)
                    .focused($searchFocused)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.search)
                    .onSubmit { searchSubmitToken += 1 }
                    .accessibilityIdentifier("phone.library.search")
                if !searchText.isEmpty {
                    Button {
                        searchText = ""
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .foregroundStyle(Color.appDim)
                            .frame(width: 44, height: 44)
                    }
                    .accessibilityLabel("Clear text")
                }
            }
            .modifier(PhoneFieldLook())

            Button("Cancel") {
                searchText = ""
                searchOpen = false
            }
            .buttonStyle(PhoneQuietButtonStyle())
        }
        .padding(.horizontal, 16)
        .onAppear { searchFocused = true }
    }

    private var viewMenu: some View {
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

    @ViewBuilder
    private var results: some View {
        if let errorMessage, items.isEmpty {
            PhoneMessage(icon: "wifi.exclamationmark", title: errorMessage, actionTitle: "Retry") {
                Task { await loadPage(offset: 0, append: false) }
            }
            .padding(.top, 32)
        } else if let errorMessage {
            PhoneNoteLine(text: errorMessage, kind: .warning)
                .padding(.horizontal, 16)
        }
        if items.isEmpty && loading {
            PhoneMessage(title: "Loading \(selectedKind.label)…", loading: true)
                .padding(.top, 48)
        } else if items.isEmpty && errorMessage == nil {
            emptyMessage
                .padding(.top, 32)
        } else if !items.isEmpty {
            LazyVGrid(columns: columns, spacing: 20) {
                ForEach(items) { entry in
                    NavigationLink {
                        destination(for: entry)
                    } label: {
                        posterTile(entry)
                    }
                    .buttonStyle(PhonePressButtonStyle())
                    .accessibilityIdentifier("phone.library.card.\(entry.id)")
                }
            }
            .padding(.horizontal, 16)

            if let nextOffset {
                if appendFailed {
                    Button("Load more") {
                        Task { await loadPage(offset: nextOffset, append: true) }
                    }
                    .buttonStyle(PhoneSecondaryButtonStyle())
                    .padding(.horizontal, 16)
                } else {
                    ProgressView()
                        .tint(Color.appAccent)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .onAppear {
                            guard !loading else { return }
                            Task { await loadPage(offset: nextOffset, append: true) }
                        }
                        // A new one for every page, so that a short page loads the next.
                        .id(pageSerial)
                }
            }
        }
    }

    private var emptyMessage: PhoneMessage {
        let noun = phoneNoun(selectedKind)
        if !activeQuery.isEmpty {
            return PhoneMessage(
                icon: "magnifyingglass",
                title: "No results for “\(activeQuery)”",
                text: "Check the spelling or try another name."
            )
        }
        if selectedView == .watchlist {
            return PhoneMessage(
                icon: "bookmark",
                title: "No saved \(noun)",
                text: "Save \(noun) in Discover to find them here."
            )
        }
        return PhoneMessage(
            icon: "film.stack",
            title: "No \(noun) yet",
            text: "Add titles to your watchlist in Discover or connect your server library."
        )
    }

    @ViewBuilder
    private func destination(for entry: LiveLibraryEntry) -> some View {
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
    }

    private func continueSection(_ list: [LiveLibraryEntry]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            PhoneSectionHeader(title: "Continue watching", identifier: "phone.library.continue")
                .padding(.horizontal, 16)
            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(alignment: .top, spacing: 12) {
                    ForEach(list) { entry in
                        continueCard(entry)
                    }
                }
                .scrollTargetLayout()
                .padding(.horizontal, 16)
            }
            .scrollTargetBehavior(.viewAligned)
        }
    }

    private func continueCard(_ entry: LiveLibraryEntry) -> some View {
        let playable = entry.featuredPath != nil || entry.watchPath != nil
        return VStack(alignment: .leading, spacing: 6) {
            ZStack {
                NavigationLink {
                    PhoneTitleDetailView(store: store, client: client, kind: selectedKind, entry: entry)
                } label: {
                    PhoneThumbnail(
                        cacheKey: "lib-cw:\(selectedKind.rawValue):\(entry.id):\(entry.episodeArtwork ?? "")",
                        source: .entry(client, entry, true),
                        progress: entry.progress,
                        radius: 10
                    )
                    .frame(width: 208, height: 117)
                }
                .buttonStyle(PhonePressButtonStyle())

                if playable {
                    Button {
                        playHapticCount += 1
                        Task { await store.play(entry, featured: entry.featuredPath != nil) }
                    } label: {
                        PhonePlayGlyph(size: 36)
                            .frame(width: 48, height: 48)
                            .contentShape(Circle())
                    }
                    .buttonStyle(PhonePressButtonStyle())
                    .disabled(store.openingPlayback)
                    .accessibilityLabel("Play \(entry.title)")
                }
            }
            NavigationLink {
                PhoneTitleDetailView(store: store, client: client, kind: selectedKind, entry: entry)
            } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(entry.title)
                        .font(.subheadline.weight(.semibold))
                        .lineLimit(dynamicTypeSize.isAccessibilitySize ? 2 : 1)
                        .foregroundStyle(Color.appText)
                    if let note = phoneLibraryNote(entry.note) {
                        Text(note)
                            .font(.footnote)
                            .foregroundStyle(Color.appDim)
                            .lineLimit(dynamicTypeSize.isAccessibilitySize ? 2 : 1)
                    }
                }
                .frame(width: 208, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(PhonePressButtonStyle())
        }
        .frame(width: 208, alignment: .leading)
        .contextMenu {
            if playable {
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
            backdropURL: entry.backdropURL,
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
        // A tile has room for one short fact; the kind is already chosen above.
        let fact = phoneLibraryNote(entry.note)?
            .components(separatedBy: " · ")
            .first { !["TV series", "TV show", "Movie", "Anime"].contains($0) }
        return PhonePosterTile(
            cacheKey: "lib-poster:\(selectedKind.rawValue):\(entry.id)",
            source: .entry(client, entry, false),
            title: entry.title,
            facts: fact ?? "",
            rating: entry.rating
        )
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

    /// Nothing of another section or library stays on the page: its menus would act on the wrong title.
    private func clear() {
        page = nil
        items = []
        nextOffset = nil
    }

    private func loadPage(offset: Int, append: Bool) async {
        loadGeneration += 1
        let generation = loadGeneration
        loading = true
        errorMessage = nil
        appendFailed = false
        defer { if generation == loadGeneration { loading = false } }
        do {
            let loaded = try await client.page(
                kind: selectedKind,
                title: nil,
                offset: offset,
                query: activeQuery,
                view: selectedView
            )
            guard generation == loadGeneration else { return }
            page = loaded
            nextOffset = loaded.nextOffset
            if append {
                let existingIDs = Set(items.map(\.id))
                items.append(contentsOf: loaded.items.filter { !existingIDs.contains($0.id) })
            } else {
                items = loaded.items
            }
            pageSerial += 1
            let prefetchTargets = loaded.items.prefix(18).map { entry in
                (
                    key: "lib-poster:\(selectedKind.rawValue):\(entry.id)",
                    maxPixelSize: 630,
                    source: PhoneArtworkSource.entry(client, entry, false)
                )
            }
            PhoneArtworkCache.shared.prefetch(prefetchTargets)
        } catch FixtureConnectionError.unauthorized {
            store.handleUnauthorized()
        } catch is CancellationError {
            return
        } catch {
            guard generation == loadGeneration else { return }
            appendFailed = append
            errorMessage = "Could not load \(selectedKind.label)."
        }
    }
}
