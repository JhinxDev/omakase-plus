import QualificationCore
import SwiftUI
import UIKit

enum TVCatalogMode: Equatable {
    case forYou
    case search(String)
    case watchlist

    var id: String {
        switch self {
        case .forYou: "for-you"
        case .search(let query): "search:" + query
        case .watchlist: "watchlist"
        }
    }

    /// The button in the top bar this page belongs to.
    var navigationKey: String {
        switch self {
        case .forYou: "for-you"
        case .search: "search"
        case .watchlist: "watchlist"
        }
    }
}

@MainActor
struct LiveLibraryScreen: View {
    let client: LiveLibraryClient
    let isPresented: Bool
    let select: (LiveTestPass, LiveLibraryEntry, LiveLibraryEntry?, Bool) -> Void
    let disconnect: () -> Void
    let openProfiles: () -> Void
    let chooseLibrary: (LiveLibraryOption?) -> Void
    @Binding var returnSeries: LiveLibraryEntry?
    @Binding var forceReturnDetail: Bool
    @Binding var topShelfDestination: TVTopShelfDestination?
    /// For You, the watchlist or search results, in front of Home or the library.
    @State private var catalogPresentation: CatalogPresentation?
    @State private var homeOpen = true
    @State private var homeSupported = true
    @State private var homeRefresh = UUID()
    @State private var homeEditRequest: UUID?
    /// True while the focus is in a row that the top bar must not take it from.
    @State private var navigationLocked = false
    /// True while a page shows a panel in front of everything, the top bar included.
    @State private var navigationCovered = false

    private var homeAvailable: Bool { homeSupported && client.selectedLibrary == nil }
    private var showingHome: Bool { homeOpen && homeAvailable }

    @Binding var kind: LiveLibraryKind
    var playbackRefreshRevision: Int = 0
    var onShelfMutated: (() -> Void)? = nil
    @State private var openedFromHome = false
    @State private var homeReturnFocus: String?
    @State private var showSeasonPicker = false
    @State private var libraryView: LiveLibraryViewFilter = .collection
    @State private var title: LiveLibraryEntry?
    @State private var detailTrackFeedback: String?
    @State private var detailTrackFailed = false
    @State private var detailRatingPicker = false
    @State private var detailSaving = false
    @State private var catalog: LiveLibraryPage?
    /// The title from Continue watching that the stage of a library page tells about.
    @State private var stagedID: String?
    @State private var episodes: LiveLibraryPage?
    @State private var catalogOffset = 0
    @State private var episodeOffset = 0
    @State private var selectedSeason: Int?
    /// Every episode of the open title and season, for Play. The grid shows one page of them.
    @State private var playList: PlayList?
    @State private var playListRevision = 0
    @State private var checkingEpisodes = false
    @State private var synopsisOpen = false
    @State private var detailsEntry: LiveLibraryEntry?
    @State private var detailsPayload: LiveLibraryDetails?
    @State private var detailsLoading = false
    @State private var detailsReturnKey: String?
    @State private var detailsNamespace: String?
    @State private var detailsActionBusy = false
    @State private var suppressEpisodePlay: String?
    @State private var searchOpen = false
    @State private var catalogSearchQuery: String?
    @State private var lastCatalogFocusKey = "for-you"

    private struct PlayList {
        let titleID: String
        let season: Int?
        let episodes: [LiveLibraryEntry]
    }

    private struct CatalogPresentation: Identifiable {
        let mode: TVCatalogMode
        var initialSelected: LiveRecommendation? = nil
        /// False when the page was chosen in the top bar, where the focus then stays.
        var takesFocus = false
        /// Choosing the page again in the top bar starts it afresh.
        let id = UUID()
    }
    @State private var search = ""
    @State private var searchKeyboardRequest = false
    @State private var query = ""
    @State private var busy = false
    @State private var spin = false
    @State private var openingVideo = false
    @State private var openTask: Task<Void, Never>?
    /// Play was pressed while the page was still loading, and starts as soon as it is there.
    @State private var waitingToPlay = false
    /// The card or button that started the opening, for Back and for a video that does not start.
    @State private var openingFrom: String?
    @State private var disconnecting = false
    @State private var reconnectFailed = false
    @FocusState private var loadingFocus: Bool
    /// Numbers the load or open that owns `busy`. Back moves it on, so a slow answer to
    /// something already left behind is ignored.
    @State private var work = 0
    @State private var playbackRefreshPending = false
    @State private var expired = false
    @State private var accountToolsOpen = false
    @State private var accountPage: AccountPage?
    @State private var accountDefaultTool: AccountTool = .profiles
    @State private var libraryOptions: [LiveLibraryOption] = []
    @State private var libraryOptionsFailed = false
    @State private var confirmsDisconnect = false
    @Namespace private var libraryFocusScope
    @Environment(\.resetFocus) private var resetFocus
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var returnFocus: String?
    @State private var catalogReturnFocus: String?
    /// True from choosing a title until its page is there and has the focus.
    @State private var openingTitle = false
    @State private var error: String?
    @State private var lastRefresh = Date.distantPast
    @AppStorage("omakase.tv.subtitles-always") private var subtitlesAlways = true
    @AppStorage("omakase.tv.audio-language") private var audioLanguage = "auto"
    @AppStorage("omakase.tv.subtitle-language") private var subtitleLanguage = "en"
    @FocusState private var focus: String?

    private enum AccountPage: Equatable {
        case tools, libraries, settings, profiles, editHome
    }

    private enum AccountTool: String, Hashable {
        case profiles, libraries, settings, editHome = "edit-home", refresh, done
    }

    private enum SettingsAction: Hashable {
        case done, disconnect, cancel, confirmDisconnect, audio, subtitle, subtitleLanguage
    }

    private enum SearchAction: Hashable {
        case field, catalog, library, clear, cancel
    }

    private var panelOpen: Bool { detailsEntry != nil || showSeasonPicker || detailRatingPicker }

    var body: some View {
        ZStack(alignment: .topLeading) {
            Color.tvBackground
            if expired {
                reconnect
            } else {
                if homeAvailable {
                    home
                        .shown(showingHome && catalogPresentation == nil)
                        .disabled(openingVideo || panelOpen)
                }
                if !showingHome {
                    libraryPage
                        .shown(catalogPresentation == nil)
                        .disabled(openingVideo || panelOpen)
                }
                if let presentation = catalogPresentation {
                    TVForYouScreen(
                        client: client.selecting(nil),
                        mode: presentation.mode,
                        initialSelected: presentation.initialSelected,
                        takesFocus: presentation.takesFocus,
                        lockNavigation: { navigationLocked = $0 },
                        coverNavigation: { navigationCovered = $0 },
                        leave: leaveCatalog
                    )
                    .id(presentation.id)
                }
            }
            navigation
                .environment(\.tvFocusLocked, navigationLocked)
                .disabled(panelOpen || navigationCovered)
                .opacity(navigationCovered ? 0 : 1)
            if let error, !expired, !showsCatalogFailure {
                Label(error, systemImage: "exclamationmark.circle")
                    .font(.body.weight(.medium))
                    .foregroundStyle(Color.tvWarning)
                    .padding(.horizontal, 30).padding(.vertical, 20)
                    .background(Color.tvRaised, in: .rect(cornerRadius: 16))
                    .shadow(color: .black.opacity(0.5), radius: 30, y: 16)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
                    .padding(.bottom, TVLayout.bottom)
                    .accessibilityIdentifier("library.error")
            }
        }
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height)
        .overlay {
            if isPresented && openingVideo {
                // Everything behind it is out of reach. It holds the focus, so that Back still works.
                TVPlaybackLoading()
                    .focusable()
                    .focusEffectDisabled()
                    .focused($loadingFocus)
                    .task { loadingFocus = true }
            }
        }
        .overlay { panel }
        .ignoresSafeArea()
        .foregroundStyle(Color.tvText)
        .focusScope(libraryFocusScope)
        .defaultFocus($focus, returnFocus ?? (showingHome ? "home-entry" : kind.id))
        .task {
            async let options = try? client.libraries()
            if !showingHome { await load(0) }
            libraryOptions = await options ?? []
        }
        .task(id: playListRevision) { await loadPlayList() }
        .task(id: focus) { await settleStage() }
        .onChange(of: isPresented) { _, visible in
            guard visible, !expired else { return }
            Task {
                if topShelfDestination != nil {
                    await followTopShelf()
                    return
                }
                let origin = returnFocus
                if showingHome {
                    if let origin { focus = origin }
                    homeRefresh = UUID()
                    return
                }
                if let origin, origin == kind.id {
                    // A Top Shelf link has no in-app source card to restore.
                    // Restore its category before background catalog work.
                    await Task.yield()
                    guard !expired, isPresented, returnFocus == origin, topShelfDestination == nil else { return }
                    resetFocus(in: libraryFocusScope)
                    focus = origin
                    await refresh(preservingContents: true)
                    return
                }
                await refresh(preservingContents: true)
                guard !expired, let origin, returnFocus == origin, topShelfDestination == nil else { return }
                focus = nil
                await Task.yield()
                guard returnFocus == origin, topShelfDestination == nil else { return }
                resetFocus(in: libraryFocusScope)
                focus = origin
            }
        }
        .onChange(of: topShelfDestination?.id, initial: true) { _, destination in
            if destination != nil { Task { await followTopShelf() } }
        }
        .onChange(of: busy) { _, loading in
            if !loading && topShelfDestination != nil { Task { await followTopShelf() } }
            if !loading && playbackRefreshPending { handlePlaybackRefresh() }
        }
        .onChange(of: returnSeries?.id) { _, _ in adoptReturnSeries() }
        .onChange(of: playbackRefreshRevision) { _, _ in handlePlaybackRefresh() }
        .task { adoptReturnSeries() }
        .onExitCommand(perform: exitAction)
        .fullScreenCover(isPresented: $accountToolsOpen, onDismiss: dismissAccountTools) {
            switch accountPage {
            case .libraries:
                libraryPicker
            case .settings:
                deviceSettings
            case .tools, .profiles, .editHome, nil:
                accountTools
            }
        }
        .fullScreenCover(isPresented: $searchOpen, onDismiss: {
            if let term = catalogSearchQuery {
                catalogSearchQuery = nil
                openCatalog(.search(term), from: "search", takesFocus: true)
            } else {
                moveFocus(to: "search")
            }
        }) { searchEditor }
        .fullScreenCover(isPresented: $synopsisOpen, onDismiss: { focus = "details-secondary" }) {
            if let title, let synopsis = synopsis(for: title) {
                TVSynopsisScreen(title: title.title, synopsis: synopsis) { synopsisOpen = false }
            }
        }
    }

    // MARK: Going back

    /// Back goes one step up: out of a panel, a title or a page into the top bar, from there to
    /// Home, and from Home it leaves the app.
    private var exitAction: (() -> Void)? {
        guard waitingToPlay else { return stepBack }
        return stepBack.map { step in { forgetPlayRequest(); step() } }
    }

    private var stepBack: (() -> Void)? {
        if detailsEntry != nil { return { closeEpisodeDetails() } }
        if showSeasonPicker { return { closeSeasonPicker() } }
        if detailRatingPicker { return { closeRating() } }
        if busy && openTask != nil && !waitingToPlay {
            return {
                abandonWork()
                error = nil
                if let origin = openingFrom ?? returnFocus { moveFocus(to: origin) }
            }
        }
        guard isPresented, !expired, !accountToolsOpen, !searchOpen, !synopsisOpen else { return nil }
        if catalogPresentation == nil && title != nil { return { leaveTitle() } }
        guard focus.map(isNavigationFocus) == true else {
            return { moveFocus(to: catalogPresentation?.mode.navigationKey ?? (showingHome ? "home" : kind.id)) }
        }
        if catalogPresentation != nil {
            return { closeCatalog(to: showingHome ? "home" : kind.id) }
        }
        return showingHome || !homeAvailable ? nil : { goHome() }
    }

    /// Puts the focus somewhere else on the page, also where a lower row had locked it out.
    private func moveFocus(to key: String) {
        navigationLocked = false
        Task { @MainActor in
            await Task.yield()
            focus = key
        }
    }

    private func openCatalog(_ mode: TVCatalogMode, from key: String, selected: LiveRecommendation? = nil,
                             takesFocus: Bool = false) {
        forgetPlayRequest()
        navigationLocked = false
        navigationCovered = false
        error = nil
        lastCatalogFocusKey = key
        catalogPresentation = CatalogPresentation(mode: mode, initialSelected: selected, takesFocus: takesFocus)
    }

    /// Back inside For You, the watchlist or search results: to the top bar, or to the card that
    /// opened the page.
    private func leaveCatalog() {
        if isNavigationFocus(lastCatalogFocusKey) {
            moveFocus(to: lastCatalogFocusKey)
        } else {
            closeCatalog(to: lastCatalogFocusKey)
        }
    }

    private func closeCatalog(to key: String) {
        catalogPresentation = nil
        moveFocus(to: key)
        // What was saved there may have changed this list.
        if !showingHome, libraryView == .watchlist { Task { await load(catalogOffset) } }
    }

    // MARK: Pages

    private var home: some View {
        HomeScreen(client: client, focus: $focus, refreshID: homeRefresh, editRequest: homeEditRequest,
                   onSelect: openHomeCard, onPlay: playHomeCard, browse: { changeCategory(kind) },
                   unavailable: {
                       homeSupported = false
                       changeCategory(kind)
                   }, expired: linkExpired, onDetails: openHomeInfo,
                   lockNavigation: { navigationLocked = $0 },
                   coverNavigation: { navigationCovered = $0 },
                   onShelfMutated: onShelfMutated)
    }

    private var reconnect: some View {
        TVMessage(title: "This TV has to be linked again.",
                  text: reconnectFailed ? "Your server did not answer. Check the connection and try again."
                      : "Its connection to your server has expired. Your library and your progress are safe.") {
            control(disconnecting ? "Connecting…" : "Reconnect", key: "reconnect", role: .primary) {
                Task { await unlink() }
            }
        }
        .padding(.horizontal, TVLayout.side)
        .padding(.top, 400)
        .focusSection()
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("library.error")
    }

    private var libraryPage: some View {
        ZStack(alignment: .topLeading) {
            TVBackdrop(picture: backdropPicture, dimmed: backdropDimmed,
                       height: title != nil && kind == .movie ? TVLayout.screen.height : 880)
            if catalog == nil && title == nil && busy && !openingVideo {
                TVPageLoading(label: "Loading \(kind.label)")
            } else if showsCatalogFailure {
                TVMessage(title: "Couldn’t load \(kind.label).", text: error) {
                    control("Try again", key: "catalog-retry", role: .primary) { Task { await load(catalogOffset) } }
                }
                .padding(.horizontal, TVLayout.side)
                .padding(.top, 400)
                .focusSection()
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("library.error")
            } else {
                libraryScroll
            }
        }
    }

    private var showsCatalogFailure: Bool {
        !showingHome && catalogPresentation == nil && title == nil && returnSeries == nil
            && catalog == nil && !busy && error != nil
    }

    private var backdropPicture: TVBackdropPicture? {
        (title ?? returnSeries ?? catalogStage).map { .entry($0, client: client) }
    }

    /// The picture steps back while the focus is in the titles or the episodes.
    private var backdropDimmed: Bool {
        guard let section = shelfAnchor(for: focus) else { return false }
        return section == "catalog-shelf" || section == "episode-grid"
    }

    private var libraryScroll: some View {
        ScrollViewReader { scroll in
            ScrollView {
                VStack(alignment: .leading, spacing: 32) {
                    if let title = title ?? returnSeries {
                        titleDetail(title)
                    } else {
                        catalogContent
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .scrollIndicators(.hidden)
            .safeAreaPadding(.top, TVLayout.top)
            .safeAreaPadding(.bottom, TVLayout.bottom)
            .mask {
                // What scrolls up fades out before it reaches the top bar.
                VStack(spacing: 0) {
                    Color.clear.frame(height: TVLayout.top - 30)
                    LinearGradient(colors: [.clear, .black], startPoint: .top, endPoint: .bottom).frame(height: 22)
                    Color.black
                }
            }
            .id(title?.id ?? "catalog-\(kind.rawValue)-\(query)")
            .onChange(of: focus) { previous, current in
                guard let current else { return }
                let section = shelfAnchor(for: current)
                lockNavigation(at: section)
                let before = shelfAnchor(for: previous)
                if let section, section != before {
                    scrollToShelf(section == "catalog-shelf" && current == catalogReturnFocus ? current : section,
                                  using: scroll)
                } else if section == nil, before != nil, isNavigationFocus(current) {
                    scrollToShelf(title == nil ? "catalog-start" : "detail-start", using: scroll)
                }
            }
            .onChange(of: libraryView) { _, _ in scroll.scrollTo("catalog-shelf", anchor: .top) }
            .onChange(of: busy) { _, loading in
                // The list may have taken the row above it away.
                if !loading, focus?.hasPrefix("filter-") == true {
                    lockNavigation(at: "catalog-shelf")
                    scroll.scrollTo("catalog-shelf", anchor: .top)
                }
            }
            .onChange(of: catalogOffset) { _, _ in
                guard title == nil, focus == nil || focus == "next" || focus == "previous",
                      let first = catalog?.items.first else { return }
                scrollToShelf("catalog-shelf", using: scroll)
                focus = "catalog-\(first.id)"
            }
            .onChange(of: episodeOffset) { _, _ in
                guard title != nil, let episodes else { return }
                scrollToShelf("episode-grid", using: scroll)
                focus = episodes.items.first(where: { $0.watchPath != nil })
                    .map { "episode-\($0.id)" } ?? "details-secondary"
            }
            .task(id: title?.id) {
                if let opened = title {
                    guard openingTitle else { return }
                    await Task.yield()
                    guard !Task.isCancelled, title?.id == opened.id else { return }
                    openingTitle = false
                    focus = resolvedHeroPlayTarget(for: opened) == nil ? "details-secondary" : "detail-play"
                    await Task.yield()
                    if !Task.isCancelled { navigationLocked = false }
                    return
                }
                guard let origin = catalogReturnFocus else { return }
                await Task.yield()
                guard !Task.isCancelled, title == nil else { return }
                if origin.hasPrefix("catalog-") { scroll.scrollTo(origin, anchor: .center) }
                await Task.yield()
                guard !Task.isCancelled, title == nil else { return }
                resetFocus(in: libraryFocusScope)
                focus = origin
            }
        }
    }

    // MARK: Panels

    @ViewBuilder
    private var panel: some View {
        if let entry = detailsEntry {
            episodeDetailsOverlay(for: entry)
        } else if showSeasonPicker, let title, !availableSeasons.isEmpty {
            TVSeasonPickerOverlay(
                showTitle: title.title,
                seasons: availableSeasons,
                selectedSeason: activeSeasonNumber,
                select: { season in
                    closeSeasonPicker()
                    let previous = selectedSeason
                    guard previous != season else { return }
                    abandonWork()
                    selectedSeason = season
                    Task {
                        await load(0)
                        if error != nil, selectedSeason == season { selectedSeason = previous }
                    }
                },
                close: closeSeasonPicker
            )
        } else if detailRatingPicker, let title {
            TVRatingPanel(title: title.title, current: title.rating, choose: { score in
                closeRating()
                Task { await rateLibraryEntry(title, score: score) }
            }, close: closeRating)
        }
    }

    private func closeSeasonPicker() {
        showSeasonPicker = false
        Task { @MainActor in
            await Task.yield()
            focus = "season-picker"
        }
    }

    private func closeRating() {
        detailRatingPicker = false
        Task { @MainActor in
            await Task.yield()
            focus = "detail-rate"
        }
    }

    @ViewBuilder
    private func episodeDetailsOverlay(for entry: LiveLibraryEntry) -> some View {
        let isContinue = detailsNamespace == "continue"
        let canOpenSeries = (isContinue || detailsNamespace == "home" || detailsNamespace == "top-shelf") && kind != .cloud
        let showSeriesLabel = canOpenSeries ? (kind == .movie ? "Movie details" : "Show episodes") : nil
        let showSeriesAction: (() -> Void)? = canOpenSeries ? {
            let key = detailsReturnKey ?? "catalog-start"
            let fromHome = detailsNamespace == "home"
            closeEpisodeDetails()
            homeOpen = false
            openedFromHome = fromHome
            homeReturnFocus = fromHome ? key : nil
            show(entry, origin: key, initialSeason: Self.seasonNumber(from: entry.note))
        } : nil
        let canMutate = isContinue && kind != .cloud && client.selectedLibrary == nil
        let canMarkWatched = canMutate && (entry.mediaIdentifier != nil || kind == .movie)
        let markWatchedAction: (() -> Void)? = canMarkWatched ? {
            Task { await markContinueWatched(entry) }
        } : nil
        let removeContinueAction: (() -> Void)? = canMutate ? {
            Task { await hideContinueFromLibrary(entry) }
        } : nil
        EpisodeDetailsOverlay(
            entry: entry,
            details: detailsPayload,
            loading: detailsLoading,
            client: client,
            canPlay: entry.watchPath != nil || entry.featuredPath != nil,
            actionBusy: detailsActionBusy,
            showSeriesLabel: showSeriesLabel,
            showSeries: showSeriesAction,
            markWatched: markWatchedAction,
            removeContinue: removeContinueAction,
            play: { playFromEpisodeDetails(entry) },
            close: closeEpisodeDetails
        )
    }

    // MARK: Top bar

    private var navigation: some View {
        let page = catalogPresentation?.mode.navigationKey
        return HStack(spacing: 6) {
            TVBrandMark(size: 44)
                .padding(.trailing, 20)
            if homeAvailable {
                navigationButton("Home", key: "home", selected: page == nil && showingHome, action: goHome)
                    .disabled(expired || openingVideo)
            }
            ForEach(LiveLibraryKind.allCases.filter { $0 != .cloud }) { tab in
                navigationButton(tab.label, key: tab.id, selected: page == nil && !showingHome && tab == kind) {
                    changeCategory(tab)
                }
                // Opening a video must not disable a Top Shelf return target.
                .disabled(expired || (openingVideo && returnFocus != tab.id))
            }
            navigationButton("For You", key: "for-you", selected: page == "for-you") {
                openCatalog(.forYou, from: "for-you")
            }
            .disabled(expired || openingVideo)
            navigationButton("Watchlist", key: "watchlist", selected: page == "watchlist") {
                openCatalog(.watchlist, from: "watchlist")
            }
            .accessibilityIdentifier("library.watchlist")
            .disabled(expired || openingVideo)
            Spacer(minLength: 20)
            if client.isDemo {
                navigationButton("Connect a server", key: "demo-connect", symbol: "link", showsLabel: true) {
                    disconnect()
                }
                .accessibilityIdentifier("library.demo-connect")
                .disabled(openingVideo)
            }
            navigationButton("Search", key: "search", symbol: "magnifyingglass",
                             selected: page == "search" || (page == nil && !query.isEmpty)) {
                forgetPlayRequest()
                search = query
                searchOpen = true
            }
            .accessibilityValue(query.isEmpty ? "" : "Filtering for \(query)")
            .accessibilityIdentifier("library.search")
            .disabled(expired || openingVideo)
            navigationButton("Account & tools", key: "account-tools", symbol: "person.crop.circle") {
                forgetPlayRequest()
                accountDefaultTool = client.isDemo ? .settings : .profiles
                accountPage = .tools
                accountToolsOpen = true
            }
            .accessibilityValue(spin ? "Refreshing library" : "")
            .accessibilityIdentifier("library.account-tools")
            .disabled(openingVideo)
        }
        .padding(.horizontal, TVLayout.side)
        .frame(width: TVLayout.screen.width, height: TVLayout.barHeight)
        .focusSection()
        .padding(.top, TVLayout.barTop)
    }

    private func navigationButton(_ label: String, key: String, symbol: String? = nil, showsLabel: Bool = false,
                                  selected: Bool = false, action: @escaping () -> Void) -> some View {
        let focused = focus == key
        return Button(action: action) {
            HStack(spacing: 12) {
                if let symbol { Image(systemName: symbol).font(.system(size: 28, weight: .semibold)) }
                if symbol == nil || showsLabel { Text(label).font(.body.weight(.semibold)) }
            }
            .foregroundStyle(focused ? Color.tvOnFocus : selected ? .tvText : .tvMuted)
            .padding(.horizontal, symbol == nil || showsLabel ? 24 : 0)
            .frame(minWidth: TVLayout.barHeight, minHeight: TVLayout.barHeight)
            .background(focused ? Color.tvFocus : selected ? .tvFill : .clear, in: .capsule)
            .scaleEffect(focused && !reduceMotion ? 1.05 : 1)
            .animation(reduceMotion ? nil : TVMotion.focusSpring, value: focused)
        }
        .buttonStyle(TVBareButtonStyle())
        .fixedSize()
        .focused($focus, equals: key)
        .accessibilityLabel(label)
        .accessibilityIdentifier("nav-\(key)")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    // MARK: Account

    private var accountTools: some View {
        TVFocusPage(start: accountDefaultTool) { rowFocus in
            TVRowsPage(title: "Account & tools") {
                if expired, let error {
                    Text(error).foregroundStyle(Color.tvWarning)
                } else {
                    Text(client.isDemo
                         ? "You are looking around in Demo Mode, with free films from the Blender studio."
                         : "Who is watching, which library is open, and how this Apple TV plays.")
                }
            } rows: {
                if !client.isDemo {
                    accountRow("Profiles", symbol: "person.2", key: .profiles, focus: rowFocus) {
                        accountPage = .profiles
                        accountToolsOpen = false
                    }
                }
                if !expired && (libraryOptions.count > 1 || client.selectedLibrary != nil) {
                    accountRow("Switch library", symbol: "rectangle.stack", key: .libraries,
                               value: client.selectedLibrary?.name ?? "Personal library", focus: rowFocus) {
                        accountDefaultTool = .libraries
                        accountPage = .libraries
                    }
                }
                if !expired && homeAvailable {
                    accountRow("Edit Home", symbol: "slider.horizontal.3", key: .editHome, focus: rowFocus) {
                        accountPage = .editHome
                        accountToolsOpen = false
                    }
                }
                accountRow(expired ? "Reconnect" : "Settings",
                           symbol: expired ? "link" : "gearshape", key: .settings, focus: rowFocus) {
                    if expired {
                        Task { await unlink() }
                    } else {
                        accountDefaultTool = .settings
                        accountPage = .settings
                    }
                }
                if !expired {
                    accountRow("Refresh library", symbol: "arrow.clockwise", key: .refresh, focus: rowFocus) {
                        if showingHome {
                            homeRefresh = UUID()
                        } else {
                            Task { await refresh(preservingContents: true) }
                        }
                        accountToolsOpen = false
                    }
                    .disabled(busy)
                }
                accountRow("Done", symbol: "xmark", key: .done, focus: rowFocus) { accountToolsOpen = false }
            }
        }
        .onExitCommand { accountToolsOpen = false }
    }

    private func accountRow(_ label: String, symbol: String, key: AccountTool, value: String? = nil,
                            focus: FocusState<AccountTool?>.Binding,
                            action: @escaping () -> Void) -> some View {
        Button(action: action) { TVRowLabel(title: label, value: value, symbol: symbol) }
            .buttonStyle(TVRowStyle(focused: focus.wrappedValue == key))
            .focused(focus, equals: key)
            .accessibilityLabel(label)
            .accessibilityValue(value ?? "")
            .accessibilityIdentifier("account-tools.\(key.rawValue)")
    }

    private func dismissAccountTools() {
        let destination = accountPage
        accountPage = nil
        confirmsDisconnect = false
        guard let destination, isPresented else { return }
        switch destination {
        case .profiles:
            openProfiles()
        case .editHome:
            catalogPresentation = nil
            goHome()
            homeEditRequest = UUID()
        case .tools, .libraries, .settings:
            moveFocus(to: "account-tools")
        }
    }

    private var libraryPicker: some View {
        TVFocusPage(start: libraryOptions.first { $0.id == client.selectedLibrary?.id }?.id ??
                    libraryOptions.first?.id ?? (client.selectedLibrary == nil ? "done" : "personal")) { rowFocus in
            TVRowsPage(title: "Choose a library") {
                VStack(alignment: .leading, spacing: 20) {
                    Text("Your viewing progress follows the current profile.")
                    if libraryOptionsFailed {
                        Text("Couldn’t refresh available libraries. Try again after checking the connection.")
                            .foregroundStyle(Color.tvWarning)
                    }
                }
            } rows: {
                ForEach(libraryOptions) { option in
                    let current = client.selectedLibrary?.id == option.id ||
                        (client.selectedLibrary == nil && option.kind == .personal)
                    libraryRow(option.name, key: option.id, current: current, focus: rowFocus) {
                        if current {
                            accountPage = .tools
                        } else {
                            accountToolsOpen = false
                            chooseLibrary(option)
                        }
                    }
                }
                if client.selectedLibrary != nil && !libraryOptions.contains(where: { $0.kind == .personal }) {
                    libraryRow("Personal library", key: "personal", current: false, focus: rowFocus) {
                        accountToolsOpen = false
                        chooseLibrary(nil)
                    }
                }
                libraryRow("Done", key: "done", current: false, focus: rowFocus) { accountPage = .tools }
            }
        }
        .onExitCommand { accountPage = .tools }
        .task {
            libraryOptionsFailed = false
            do {
                libraryOptions = try await client.libraries()
            } catch is CancellationError {
                return
            } catch {
                libraryOptionsFailed = true
            }
        }
    }

    private func libraryRow(_ name: String, key: String, current: Bool, focus: FocusState<String?>.Binding,
                            action: @escaping () -> Void) -> some View {
        Button(action: action) { TVRowLabel(title: name, checked: current) }
            .buttonStyle(TVRowStyle(focused: focus.wrappedValue == key))
            .focused(focus, equals: key)
            .accessibilityAddTraits(current ? .isSelected : [])
    }

    private var deviceSettings: some View {
        TVFocusPage(start: confirmsDisconnect ? SettingsAction.cancel : .done) { rowFocus in
            TVRowsPage(title: confirmsDisconnect ? "Disconnect this profile?" : "This Apple TV") {
                VStack(alignment: .leading, spacing: 30) {
                    Text(client.isDemo
                         ? "You are looking around in Demo Mode, with free films from the Blender studio."
                         : (confirmsDisconnect
                            ? "Link this profile again to watch its library on this TV."
                            : "What your library is made of is set on the web, under Settings → Connections. This TV is listed there under Devices."))
                    if let error { Text(error).foregroundStyle(Color.tvWarning) }
                    if !confirmsDisconnect {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(versionLabel).monospacedDigit()
                                .foregroundStyle(Color.tvText)
                                .accessibilityIdentifier("device.settings.version")
                            Text("Early Public Release · Solo-Developed")
                            Text("Report a problem at github.com/JhinxDev/omakase-plus/issues")
                        }
                        .font(.caption)
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("device.settings.about-release")
                    }
                }
            } rows: {
                if confirmsDisconnect {
                    settingsRow("Cancel", key: .cancel, focus: rowFocus) { confirmsDisconnect = false }
                    settingsRow(disconnecting ? "Disconnecting…" : "Disconnect", key: .confirmDisconnect, destructive: true,
                                focus: rowFocus) {
                        Task { await unlink() }
                    }
                } else {
                    settingsRow("Done", key: .done, focus: rowFocus) { accountPage = .tools }
                    TVRowsHeading(text: "Playback")
                    settingsRow("Audio language", key: .audio, value: languageLabel(audioLanguage), focus: rowFocus) {
                        audioLanguage = nextLanguage(audioLanguage)
                    }
                    .accessibilityIdentifier("device.settings.audio")
                    .accessibilityHint("Cycles the preferred audio language when multiple audio tracks exist")
                    settingsRow("Subtitles", key: .subtitle, value: subtitlesAlways ? "Always on" : "Only when chosen",
                                focus: rowFocus) {
                        subtitlesAlways.toggle()
                    }
                    .accessibilityIdentifier("device.settings.subtitles")
                    .accessibilityHint("Turns subtitles on automatically for every video that includes text subtitles")
                    settingsRow("Subtitle language", key: .subtitleLanguage, value: languageLabel(subtitleLanguage),
                                focus: rowFocus) {
                        subtitleLanguage = nextLanguage(subtitleLanguage)
                    }
                    .accessibilityIdentifier("device.settings.subtitle-language")
                    .accessibilityHint("Cycles the preferred subtitle track language")
                    TVRowsHeading(text: "Connection")
                    if client.isDemo {
                        settingsRow("Connect your server", key: .disconnect, focus: rowFocus) {
                            accountToolsOpen = false
                            disconnect()
                        }
                        .accessibilityIdentifier("device.settings.connect-server")
                    } else {
                        settingsRow("Disconnect this profile", key: .disconnect, destructive: true, focus: rowFocus) {
                            confirmsDisconnect = true
                        }
                    }
                }
            }
        }
        .disabled(disconnecting)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("device.settings.screen")
        .onExitCommand {
            guard !disconnecting else { return }
            if confirmsDisconnect {
                confirmsDisconnect = false
            } else {
                accountPage = .tools
            }
        }
    }

    private func settingsRow(_ title: String, key: SettingsAction, value: String? = nil, destructive: Bool = false,
                             focus: FocusState<SettingsAction?>.Binding,
                             action: @escaping () -> Void) -> some View {
        Button(action: action) { TVRowLabel(title: title, value: value) }
            .buttonStyle(TVRowStyle(focused: focus.wrappedValue == key, destructive: destructive))
            .focused(focus, equals: key)
            .accessibilityLabel(title)
            .accessibilityValue(value ?? "")
    }

    // MARK: Search

    private var searchTerm: String {
        String(search.trimmingCharacters(in: .whitespacesAndNewlines).prefix(100))
    }

    private var searchEditor: some View {
        TVFocusPage(start: SearchAction.field) { rowFocus in
            TVRowsPage(title: "Search") {
                Text("Look for a title in the whole catalog, or only among the titles you have.")
            } rows: {
                Button { searchKeyboardRequest.toggle() } label: {
                    HStack(spacing: 20) {
                        Image(systemName: "magnifyingglass").font(.system(size: 28, weight: .semibold))
                        Text(search.isEmpty ? "Movies, TV shows and anime" : search)
                            .opacity(search.isEmpty ? 0.7 : 1)
                            .lineLimit(1)
                        Spacer(minLength: 0)
                    }
                    .font(.body.weight(.medium))
                    .tvInputSurface(focused: rowFocus.wrappedValue == .field)
                }
                .buttonStyle(TVBareButtonStyle())
                .focused(rowFocus, equals: .field)
                .accessibilityLabel("Title")
                .accessibilityValue(search)
                .accessibilityHint("Opens the Apple TV keyboard")
                .accessibilityIdentifier("library.search.field")
                .background {
                    TVSystemKeyboard(text: $search, requested: searchKeyboardRequest, prompt: "Title", returnKey: .search) {
                        searchCatalog()
                    }
                    .frame(width: 1, height: 1)
                    .clipped()
                    .accessibilityHidden(true)
                }
                .padding(.bottom, 20)
                searchRow("Search catalog", symbol: "sparkle.magnifyingglass", key: .catalog, focus: rowFocus,
                          action: searchCatalog)
                    .disabled(searchTerm.count < 2)
                searchRow("Search library", symbol: "rectangle.stack", key: .library, focus: rowFocus) { applySearch(searchTerm) }
                    .disabled(searchTerm.isEmpty)
                if !query.isEmpty {
                    searchRow("Clear filter", symbol: "line.3.horizontal.decrease", key: .clear, focus: rowFocus) { applySearch("") }
                }
                searchRow("Cancel", symbol: "xmark", key: .cancel, focus: rowFocus) { searchOpen = false }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("library.search.editor")
        .onExitCommand { searchOpen = false }
    }

    private func searchRow(_ label: String, symbol: String, key: SearchAction,
                           focus: FocusState<SearchAction?>.Binding,
                           action: @escaping () -> Void) -> some View {
        Button(action: action) { TVRowLabel(title: label, symbol: symbol) }
            .buttonStyle(TVRowStyle(focused: focus.wrappedValue == key))
            .focused(focus, equals: key)
            .accessibilityLabel(label)
    }

    // MARK: Library page

    private var continueWatching: [LiveLibraryEntry] {
        guard libraryView != .watched, libraryView != .watchlist, query.isEmpty, catalogOffset == 0 else { return [] }
        return catalog?.continueWatching ?? []
    }

    /// The title the top of the page tells about: the focused one from Continue watching, else
    /// the one the server puts first.
    private var catalogStage: LiveLibraryEntry? {
        guard query.isEmpty, catalogOffset == 0 else { return nil }
        return continueWatching.first { $0.id == stagedID } ?? catalog?.featured ?? continueWatching.first
    }

    private func settleStage() async {
        guard let key = focus, key.hasPrefix("continue-") else { return }
        do { try await Task.sleep(for: .milliseconds(180)) } catch { return }
        if !Task.isCancelled, focus == key { stagedID = String(key.dropFirst("continue-".count)) }
    }

    private var catalogContent: some View {
        VStack(alignment: .leading, spacing: 40) {
            VStack(alignment: .leading, spacing: TVLayout.rowsTop - TVLayout.stageBottom) {
                if let entry = catalogStage { stage(entry) }
                if !continueWatching.isEmpty { continueShelf }
            }
            .id("catalog-start")
            if let catalog { wall(catalog) }
        }
    }

    private func stage(_ entry: LiveLibraryEntry) -> some View {
        TVStage(
            id: entry.id,
            title: entry.title,
            facts: tvFacts([
                catalog?.featuredRecent == true && entry.id == catalog?.featured?.id ? "Last played" : nil,
                LiveServerWords.note(entry.note), entry.year.map(String.init), entry.genres?.prefix(2).joined(separator: " · "),
            ]),
            progress: Self.stageProgress(entry.progress),
            summary: entry.summary
        ) {
            HStack(spacing: 20) {
                if entry.featuredPath != nil || entry.watchPath != nil {
                    control(featuredAction(entry), key: "feature-play", icon: "play.fill", role: .primary) {
                        launchOpen(entry, origin: "feature-play", featured: entry.featuredPath != nil,
                                   resumeImmediately: true)
                    }
                }
                control("More info", key: "feature-details") { show(entry, origin: "feature-details") }
            }
        }
        .padding(.horizontal, TVLayout.side)
        .frame(height: TVLayout.stageBottom - TVLayout.top, alignment: .bottomLeading)
        .focusSection()
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("library.feature")
    }

    private static func stageProgress(_ value: Double?) -> (value: Double, label: String?)? {
        guard let value, value > 0, value <= 1 else { return nil }
        return (value, nil)
    }

    private var continueShelf: some View {
        TVShelf(title: "Continue Watching") {
            ForEach(continueWatching) { entry in
                poster(entry, namespace: "continue", wide: true).frame(width: TVLayout.cardWidth)
            }
        }
    }

    private func wall(_ catalog: LiveLibraryPage) -> some View {
        VStack(alignment: .leading, spacing: 28) {
            HStack(spacing: 14) {
                TVSectionTitle(text: query.isEmpty ? catalogHeading : "Results for “\(query)”")
                Spacer()
                if kind != .cloud && query.isEmpty {
                    ForEach(LiveLibraryViewFilter.allCases) { filter in
                        control(filter.label, key: "filter-\(filter.rawValue)", compact: true,
                                selected: libraryView == filter) {
                            let previous = libraryView
                            guard previous != filter else { return }
                            abandonWork()
                            libraryView = filter
                            Task {
                                await load(0)
                                if error != nil, libraryView == filter { libraryView = previous }
                            }
                        }
                        .accessibilityAddTraits(libraryView == filter ? .isSelected : [])
                        .accessibilityIdentifier("library.filter.\(filter.rawValue)")
                    }
                }
            }
            .frame(minHeight: 56)
            .focusSection()
            if catalog.items.isEmpty {
                Text(emptyCatalog).font(.body).foregroundStyle(Color.tvMuted)
            } else if kind == .cloud {
                LazyVStack(alignment: .leading, spacing: 4) {
                    ForEach(catalog.items) { entry in cloudRow(entry, namespace: "catalog") }
                }
            } else {
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 32, alignment: .top), count: 7),
                          alignment: .leading, spacing: 30) {
                    ForEach(catalog.items) { entry in poster(entry, namespace: "catalog", wide: false) }
                }
                .modifier(TVTurning(active: turning))
                // Down from the filters on the right reaches a list that fills only the left.
                .focusSection()
            }
            pagination(offset: catalogOffset, next: catalog.nextOffset)
        }
        // A short list still needs the room to move the top of the page out of sight.
        .frame(minHeight: TVLayout.screen.height - TVLayout.top - TVLayout.bottom, alignment: .topLeading)
        .padding(.horizontal, TVLayout.side)
        .focusSection()
        .id("catalog-shelf")
    }

    /// Another list is on its way; the one on screen steps back until it is here.
    private var turning: Bool { busy && !openingVideo && !spin }

    private var emptyCatalog: String {
        if !query.isEmpty { return "No title in your library matches." }
        return switch libraryView {
        case .watchlist: "No \(kind.label.lowercased()) on your watchlist yet."
        case .watching: "You are not in the middle of anything here."
        case .watched: "Nothing here is marked as watched yet."
        case .collection: "There are no \(kind.label.lowercased()) in this library yet."
        }
    }

    private var catalogHeading: String {
        switch libraryView {
        case .collection: "All \(kind.label)"
        case .watching: "Watching"
        case .watched: "Watched"
        case .watchlist: "Watchlist"
        }
    }

    private func poster(_ entry: LiveLibraryEntry, namespace: String, wide: Bool) -> some View {
        let key = "\(namespace)-\(entry.id)"
        let focused = focus == key
        let opensVideo = kind == .movie && namespace == "continue" && (entry.featuredPath != nil || entry.watchPath != nil)
        return Button {
            if suppressEpisodePlay == key {
                suppressEpisodePlay = nil
                return
            }
            if opensVideo {
                launchOpen(entry, origin: key, featured: true, resumeImmediately: true)
            } else if libraryView == .watchlist && entry.watchPath == nil && kind != .cloud {
                openCatalog(.watchlist, from: key, selected: catalogCard(from: entry), takesFocus: true)
            } else {
                show(entry, origin: key, initialSeason: namespace == "continue" ? Self.seasonNumber(from: entry.note) : nil)
            }
        } label: {
            VStack(alignment: .leading, spacing: wide ? 4 : 2) {
                TVLibraryArtwork(entry: entry, client: client, banner: wide)
                    .aspectRatio(wide ? 16.0 / 9 : 2.0 / 3, contentMode: .fit)
                    .overlay(alignment: .bottom) {
                        if wide, let progress = entry.progress, progress > 0, progress <= 1 {
                            TVMeter(value: progress).padding(16).accessibilityLabel("Watched")
                        }
                    }
                    .tvPicture(focused: focused)
                    .padding(.bottom, wide ? 14 : 12)
                Text(entry.title)
                    .font((wide ? Font.body : .caption).weight(.semibold))
                    .lineLimit(wide ? 1 : 2)
                Text(LiveServerWords.note(entry.note) ?? " ")
                    .font(wide ? .caption : .caption2).foregroundStyle(Color.tvMuted).lineLimit(1)
                if !wide { Spacer(minLength: 0) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .buttonStyle(TVLibraryTileStyle(longPress: {
            guard !busy else { return }
            openDetails(entry, key: key, namespace: namespace)
        }))
        .focused($focus, equals: key)
        .zIndex(focused ? 1 : 0)
        .accessibilityIdentifier(key)
        .id(key)
        .accessibilityLabel(entry.title)
        .accessibilityHint(LiveServerWords.note(entry.note) ?? "")
        .accessibilityAction(named: "Details") {
            guard !busy else { return }
            openDetails(entry, key: key, namespace: namespace)
        }
        .disabled(openingVideo)
    }

    private func cloudRow(_ entry: LiveLibraryEntry, namespace: String) -> some View {
        let key = "\(namespace)-\(entry.id)"
        return Button {
            if entry.isFolder == true {
                show(entry, origin: key)
            } else {
                launchOpen(entry, origin: key, resumeImmediately: true)
            }
        } label: {
            TVRowLabel(title: entry.title, detail: entry.note, symbol: entry.isFolder == true ? "folder" : "film")
        }
        .buttonStyle(TVRowStyle(focused: focus == key))
        .focused($focus, equals: key)
        .id(key)
        .accessibilityIdentifier(key)
        .disabled(openingVideo || (entry.isFolder != true && entry.watchPath == nil))
    }

    // MARK: Title page

    @ViewBuilder
    private func titleDetail(_ entry: LiveLibraryEntry) -> some View {
        if kind == .cloud {
            VStack(alignment: .leading, spacing: 24) {
                Text(entry.title).font(.title2.bold()).accessibilityAddTraits(.isHeader)
                control("Back to Cloud", key: "details-secondary", icon: "chevron.left", compact: true, action: leaveTitle)
                if let episodes {
                    if episodes.items.isEmpty {
                        Text("No files available").font(.body).foregroundStyle(Color.tvMuted)
                    }
                    LazyVStack(alignment: .leading, spacing: 4) {
                        ForEach(episodes.items) { file in cloudRow(file, namespace: "episode") }
                    }
                    pagination(offset: episodeOffset, next: episodes.nextOffset)
                } else if busy {
                    ProgressView().frame(maxWidth: .infinity)
                }
            }
            .padding(.horizontal, TVLayout.side)
            .id("detail-start")
        } else {
            titleStage(entry).id("detail-start")
            if kind != .movie {
                if episodes != nil {
                    // Far enough down that the buttons are out of sight once this row is at the top.
                    episodeGrid.id("episode-grid").padding(.top, 16)
                } else if busy && !openingVideo {
                    ProgressView().frame(maxWidth: .infinity).padding(.top, 80)
                }
            }
        }
    }

    private func titleStage(_ entry: LiveLibraryEntry) -> some View {
        let target = resolvedHeroPlayTarget(for: entry)
        let progress = target?.entry.watched == true ? nil : target?.entry.progress
        return TVStage(
            id: entry.id,
            title: entry.title,
            facts: tvFacts([LiveServerWords.note(entry.note)] + detailMetadataLine(entry)),
            progress: Self.stageProgress(progress),
            summary: synopsis(for: entry),
            summaryLines: kind == .movie ? 4 : 3,
            notice: detailTrackFeedback,
            noticeIsWarning: detailTrackFailed
        ) {
            HStack(spacing: 20) {
                if let target {
                    control(heroPlayLabel(for: target, fallbackEntry: entry),
                            key: "detail-play", icon: "play.fill", role: .primary) {
                        launchOpen(target.entry, origin: "detail-play", featured: target.featured,
                                   resumeImmediately: true)
                    }
                }
                if client.selectedLibrary == nil && (entry.mediaIdentifier != nil || kind == .movie) {
                    control(detailSaving ? "Saving…" : "Mark Watched", key: "detail-watched") {
                        Task { await markTitleWatched(entry) }
                    }
                    control("Rate", key: "detail-rate") {
                        forgetPlayRequest()
                        detailRatingPicker = true
                    }
                }
                if synopsis(for: entry) != nil {
                    control("Read more", key: "details-secondary") {
                        forgetPlayRequest()
                        synopsisOpen = true
                    }
                } else {
                    control("Back to \(kind.label)", key: "details-secondary", action: leaveTitle)
                }
            }
        }
        .padding(.horizontal, TVLayout.side)
        .frame(height: kind == .movie ? 830 : 464, alignment: .bottomLeading)
        .focusSection()
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("library.feature")
    }

    private var availableSeasons: [LiveSeasonSummary] {
        guard kind == .tv else { return [] }
        if let summaries = episodes?.seasons, !summaries.isEmpty {
            return summaries
        }
        if let partial = episodes?.availability?.seasons, !partial.isEmpty {
            return partial.map { num in
                LiveSeasonSummary(seasonNumber: num, name: num == 0 ? "Specials" : "Season \(num)", episodeCount: 0)
            }
        }
        if let episodes, !episodes.items.isEmpty {
            let num = selectedSeason ?? 1
            return [LiveSeasonSummary(
                seasonNumber: num,
                name: num == 0 ? "Specials" : "Season \(num)",
                episodeCount: episodes.items.count,
                watchedCount: episodes.items.filter { $0.watched == true }.count,
                playableCount: episodes.items.filter { $0.watchPath != nil }.count
            )]
        }
        return []
    }

    private var activeSeasonNumber: Int {
        selectedSeason ?? episodes?.activeSeason ?? availableSeasons.first?.seasonNumber ?? 1
    }

    private var seasonButtonLabel: String {
        if let match = availableSeasons.first(where: { $0.seasonNumber == activeSeasonNumber }) {
            return match.displayName
        }
        return activeSeasonNumber == 0 ? "Specials" : "Season \(activeSeasonNumber)"
    }

    private func detailMetadataLine(_ entry: LiveLibraryEntry) -> [String] {
        var parts: [String] = []
        if let year = entry.year { parts.append(String(year)) }
        if kind == .tv {
            let count = episodes?.seasonCount ?? availableSeasons.filter { $0.seasonNumber > 0 }.count
            if count > 0 {
                parts.append("\(count) season\(count == 1 ? "" : "s")")
            }
        }
        if let genres = entry.genres, !genres.isEmpty {
            parts.append(genres.prefix(2).joined(separator: " · "))
        }
        if let status = entry.watchStatus, !status.isEmpty, status != "unwatched", status != "unknown" {
            parts.append(status.replacingOccurrences(of: "_", with: " ").localizedCapitalized)
        }
        if let rating = entry.rating, rating > 0 {
            parts.append("You gave it \(TVRatingPanel.label(rating))")
        }
        return parts
    }

    private let languages = ["auto", "en", "fr", "es", "de", "it", "pt", "ja"]
    private let languageNames = [
        "auto": "Automatic", "en": "English", "fr": "Français", "es": "Español",
        "de": "Deutsch", "it": "Italiano", "pt": "Português", "ja": "日本語",
    ]

    private func languageLabel(_ code: String) -> String {
        languageNames[code] ?? code.uppercased()
    }

    private func nextLanguage(_ code: String) -> String {
        let current = languages.firstIndex(of: code) ?? 0
        return languages[(current + 1) % languages.count]
    }

    private var versionLabel: String {
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "unknown"
        let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "unknown"
        return "Version \(version) (\(build))"
    }

    private func synopsis(for entry: LiveLibraryEntry) -> String? {
        guard let text = episodes?.titleSummary ?? entry.summary,
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
        return text
    }

    private var episodeGrid: some View {
        VStack(alignment: .leading, spacing: 26) {
            HStack(spacing: 24) {
                TVSectionTitle(text: "Episodes")
                if kind == .tv && !availableSeasons.isEmpty {
                    control(seasonButtonLabel, key: "season-picker", icon: "chevron.down", compact: true) {
                        showSeasonPicker = true
                    }
                    .accessibilityIdentifier("library.season-picker")
                }
                if episodes?.hasUncheckedEpisodes == true {
                    Spacer()
                    Text("Some episodes have not been checked yet.")
                        .font(.caption).foregroundStyle(Color.tvWarning)
                    control(checkingEpisodes ? "Checking…" : "Check again", key: "episode-recheck", icon: "arrow.clockwise", compact: true) {
                        Task { await recheckEpisodes() }
                    }
                    .accessibilityHint("Check the current episode page for available files")
                    .accessibilityIdentifier("library.episode-recheck")
                }
            }
            .frame(minHeight: 56)
            .frame(maxWidth: .infinity, alignment: .leading)
            .focusSection()
            if let episodes, !episodes.items.isEmpty {
                LazyVGrid(columns: Array(repeating: GridItem(.fixed(TVLayout.cardWidth), spacing: TVLayout.gutter,
                                                             alignment: .topLeading), count: 4),
                          alignment: .leading, spacing: 40) {
                    ForEach(episodes.items) { episode in episodeCard(episode) }
                }
                .modifier(TVTurning(active: turning))
                pagination(offset: episodeOffset, next: episodes.nextOffset)
            } else if !busy {
                Text(episodes?.hasUncheckedEpisodes == true ? "Episode availability is still being checked." : "No episodes are ready to play.")
                    .font(.body).foregroundStyle(Color.tvMuted)
            }
        }
        .frame(minHeight: TVLayout.screen.height - TVLayout.top - TVLayout.bottom, alignment: .topLeading)
        .padding(.horizontal, TVLayout.side)
        .focusSection()
    }

    private func episodeCard(_ entry: LiveLibraryEntry) -> some View {
        let key = "episode-\(entry.id)"
        let focused = focus == key
        let playable = entry.watchPath != nil
        let watched = entry.watched == true
        let status = watched ? "Watched" : entry.progress != nil ? "In progress" : nil
        return Button {
            if suppressEpisodePlay == key {
                suppressEpisodePlay = nil
                return
            }
            launchOpen(entry, origin: key, resumeImmediately: true)
        } label: {
            VStack(alignment: .leading, spacing: 4) {
                TVArtworkPlaceholder(compact: true)
                    .frame(width: TVLayout.cardWidth, height: TVLayout.cardHeight)
                    .overlay {
                        TVLibraryArtwork(entry: entry, client: client, banner: true, showsPlaceholder: false)
                    }
                    .overlay {
                        // Seen or missing episodes step back, so the next one stands out.
                        Color.black.opacity(focused ? 0 : !playable ? 0.6 : watched ? 0.42 : 0)
                    }
                    .overlay(alignment: .topTrailing) {
                        if watched {
                            Image(systemName: "checkmark")
                                .font(.system(size: 20, weight: .bold))
                                .foregroundStyle(Color.tvText)
                                .frame(width: 40, height: 40)
                                .background(.black.opacity(0.7), in: .circle)
                                .padding(12)
                        }
                    }
                    .overlay(alignment: .bottom) {
                        if let progress = entry.progress, !watched, progress > 0, progress <= 1 {
                            TVMeter(value: progress).padding(16).accessibilityLabel("Episode progress")
                        }
                    }
                    .tvPicture(focused: focused)
                    .padding(.bottom, 14)
                Text(entry.episodeDisplayTitle).font(.body.weight(.semibold)).lineLimit(1)
                Text(tvFacts([entry.note == entry.title ? nil : LiveServerWords.note(entry.note), entry.durationLabel, entry.unavailableLabel]))
                    .font(.caption).monospacedDigit().lineLimit(1, reservesSpace: true)
                    .foregroundStyle(entry.availabilityPending ? Color.tvWarning : Color.tvMuted)
                if let summary = entry.summary, !summary.isEmpty {
                    Text(summary).font(.caption2).foregroundStyle(Color.tvDim).lineLimit(2).padding(.top, 2)
                }
            }
            .opacity(playable ? 1 : 0.6)
            .frame(width: TVLayout.cardWidth, alignment: .leading)
        }
        .buttonStyle(TVLibraryTileStyle(longPress: {
            guard !busy, playable else { return }
            openDetails(entry, key: key, namespace: "episode")
        }))
        .focused($focus, equals: key)
        .zIndex(focused ? 1 : 0)
        .accessibilityIdentifier(key)
        .accessibilityLabel([LiveServerWords.note(entry.note), entry.episodeDisplayTitle, entry.durationLabel, status, entry.unavailableLabel, entry.summary]
            .compactMap { $0 }.joined(separator: ", "))
        .accessibilityAction(named: "Episode details") {
            guard !busy, playable else { return }
            openDetails(entry, key: key, namespace: "episode")
        }
        .disabled(openingVideo || !playable)
    }

    private func recheckEpisodes() async {
        guard !busy, !checkingEpisodes, let selectedTitle = title else { return }
        let selectedKind = kind
        checkingEpisodes = true
        defer { checkingEpisodes = false }
        await load(episodeOffset)
        guard !expired, isPresented, title?.id == selectedTitle.id, kind == selectedKind else { return }
        await Task.yield()
        if episodes?.hasUncheckedEpisodes == true {
            focus = "episode-recheck"
        } else if let firstPlayable = episodes?.items.first(where: { $0.watchPath != nil }) {
            focus = "episode-\(firstPlayable.id)"
        } else {
            focus = "details-secondary"
        }
    }

    // MARK: Parts

    private func scrollToShelf(_ id: String, using scroll: ScrollViewProxy) {
        withAnimation(reduceMotion ? nil : TVMotion.shelfScroll) {
            scroll.scrollTo(id, anchor: .top)
        }
    }

    private func isNavigationFocus(_ key: String) -> Bool {
        LiveLibraryKind.allCases.contains { $0.id == key } ||
            ["home", "for-you", "watchlist", "demo-connect", "search", "account-tools"].contains(key)
    }

    private func control(_ label: String, key: String, icon: String? = nil, role: TVActionStyle.Role = .plain,
                         compact: Bool = false, selected: Bool = false,
                         action: @escaping () -> Void) -> some View {
        Button(action: action) {
            if let icon { Label(label, systemImage: icon) }
            else { Text(label) }
        }
        .buttonStyle(TVActionStyle(focused: focus == key, role: role, compact: compact, selected: selected))
        .fixedSize(horizontal: true, vertical: false)
        .focused($focus, equals: key)
        .accessibilityLabel(label)
        .accessibilityIdentifier(key)
    }

    /// The part of the page a focus key belongs to, named after where the page scrolls for it.
    private func shelfAnchor(for key: String?) -> String? {
        guard let key else { return nil }
        if title != nil {
            if key.hasPrefix("detail") { return "detail-start" }
            if key.hasPrefix("episode-") || ["season-picker", "previous", "next"].contains(key) { return "episode-grid" }
            return nil
        }
        if key.hasPrefix("feature-") || key.hasPrefix("continue-") { return "catalog-start" }
        if key.hasPrefix("catalog-") || key.hasPrefix("filter-") || key == "previous" || key == "next" {
            return "catalog-shelf"
        }
        return nil
    }

    @ViewBuilder
    private func pagination(offset: Int, next: Int?) -> some View {
        if offset > 0 || next != nil {
            HStack(spacing: 20) {
                if offset > 0 {
                    control("Previous page", key: "previous", icon: "chevron.left", compact: true) {
                        Task { await load(offset - 30) }
                    }
                }
                if let next {
                    control("Next page", key: "next", icon: "chevron.right", compact: true) {
                        Task { await load(next) }
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .focusSection()
        }
    }

    private func resolvedHeroPlayTarget(for entry: LiveLibraryEntry) -> (entry: LiveLibraryEntry, featured: Bool)? {
        if kind != .movie, let items = episodes?.items, !items.isEmpty {
            let whole: [LiveLibraryEntry]? = playList.flatMap {
                $0.titleID == entry.id && $0.season == selectedSeason ? $0.episodes : nil
            }
            if let next = LiveEpisodeList.unfinished(in: whole ?? items) {
                return (next, false)
            }
            // Only the whole list can say that there is nothing left to watch.
            if whole != nil || (episodeOffset == 0 && episodes?.nextOffset == nil),
               let firstPlayable = (whole ?? items).first(where: { $0.watchPath != nil }) {
                return (firstPlayable, false)
            }
        }
        if entry.featuredPath != nil { return (entry, true) }
        if entry.watchPath != nil { return (entry, false) }
        return nil
    }

    private func heroPlayLabel(for target: (entry: LiveLibraryEntry, featured: Bool), fallbackEntry: LiveLibraryEntry) -> String {
        let targetEntry = target.entry
        if kind != .movie, targetEntry.id != fallbackEntry.id {
            let resume = (targetEntry.progress ?? 0) > 0 && targetEntry.watched != true
            let note = targetEntry.note.trimmingCharacters(in: .whitespacesAndNewlines)
            if !note.isEmpty {
                return "\(resume ? "Resume" : "Play") \(note)"
            }
            return resume ? "Resume" : "Play"
        }
        return featuredAction(fallbackEntry)
    }

    private func featuredAction(_ entry: LiveLibraryEntry) -> String {
        let resume = entry.progress.map { $0 > 0 } ?? false
        if let number = entry.featuredEpisode, number > 0 {
            return "\(resume ? "Resume" : "Play") episode \(number)"
        }
        return resume ? "Resume" : "Play"
    }

    private func searchCatalog() {
        guard searchTerm.count >= 2 else { return }
        catalogSearchQuery = searchTerm
        searchOpen = false
    }

    private func applySearch(_ term: String) {
        abandonWork()
        searchOpen = false
        navigationLocked = false
        catalogPresentation = nil
        openedFromHome = false
        homeReturnFocus = nil
        showSeasonPicker = false
        selectedSeason = nil
        returnFocus = nil
        catalogReturnFocus = nil
        homeOpen = false
        title = nil
        episodes = nil
        query = term
        catalog = nil
        Task {
            await load(0)
            guard !expired else { return }
            focus = term.isEmpty ? "search" : catalog?.items.first.map { "catalog-\($0.id)" } ?? "search"
        }
    }

    private func goHome() {
        navigationLocked = false
        abandonWork()
        if catalogPresentation != nil { catalogPresentation = nil }
        else if showingHome { return }
        openedFromHome = false
        homeReturnFocus = nil
        showSeasonPicker = false
        selectedSeason = nil
        returnFocus = nil
        catalogReturnFocus = nil
        title = nil
        episodes = nil
        error = nil
        if !showingHome {
            homeOpen = true
            homeRefresh = UUID()
        }
        moveFocus(to: "home")
    }

    private func openShowFromHome(_ card: HomeCard, key: String) {
        guard !busy else { return }
        openedFromHome = true
        homeReturnFocus = key
        homeOpen = false
        kind = card.domain
        let season = card.episode?.season ?? Self.seasonNumber(from: card.subtitle)
        show(card.entry, origin: key, initialSeason: season)
    }

    private func catalogCard(from entry: LiveLibraryEntry) -> LiveRecommendation {
        let resolvedID: String = switch kind {
        case .anime: entry.anilistID.map(String.init) ?? entry.id
        case .tv: entry.tmdbID.map(String.init) ?? entry.id
        case .movie, .cloud: entry.id
        }
        return LiveRecommendation(
            id: resolvedID,
            kind: kind.rawValue,
            title: entry.title,
            posterURL: entry.posterURL,
            backdropURL: entry.backdropURL,
            summary: entry.summary,
            canRequest: kind != .cloud,
            year: entry.year,
            episodes: entry.episodeTotal,
            genres: entry.genres,
            tmdbID: entry.tmdbID,
            owned: false,
            saved: true,
            watchStatus: entry.watchStatus ?? "planned"
        )
    }

    private func openHomeCard(_ card: HomeCard, key: String) {
        guard !busy else { return }
        returnFocus = key
        if (card.domain == .tv || card.domain == .anime) && !card.id.hasPrefix("watchlist-") {
            openShowFromHome(card, key: key)
        } else if card.entry.watchPath != nil {
            playHomeCard(card, key: key)
        } else if card.id.hasPrefix("watchlist-") {
            openCatalog(.search(card.title), from: key, takesFocus: true)
        } else {
            openDetails(card.entry, key: key, namespace: "home")
        }
    }

    /// Starts the video a Home card stands for, also when it belongs to a series.
    private func playHomeCard(_ card: HomeCard, key: String) {
        guard !busy, card.entry.watchPath != nil else { return }
        returnFocus = key
        kind = card.domain
        launchOpen(card.entry, origin: key, resumeImmediately: true)
    }

    private func openHomeInfo(_ card: HomeCard, key: String) {
        guard !busy else { return }
        if card.id.hasPrefix("watchlist-") {
            openCatalog(.search(card.title), from: key, takesFocus: true)
        } else if card.domain == .cloud {
            returnFocus = key
            openDetails(card.entry, key: key, namespace: "home")
        } else {
            openShowFromHome(card, key: key)
        }
    }

    private func changeCategory(_ tab: LiveLibraryKind) {
        abandonWork()
        navigationLocked = false
        catalogPresentation = nil
        stagedID = nil
        openedFromHome = false
        homeReturnFocus = nil
        showSeasonPicker = false
        selectedSeason = nil
        homeOpen = false
        returnFocus = nil
        catalogReturnFocus = nil
        title = nil
        detailTrackFeedback = nil
        detailRatingPicker = false
        libraryView = .collection
        kind = tab
        search = ""
        query = ""
        searchOpen = false
        catalog = nil
        Task { await load(0) }
    }

    private func openDetails(_ entry: LiveLibraryEntry, key: String, namespace: String? = nil) {
        suppressEpisodePlay = key
        detailsReturnKey = key
        detailsNamespace = namespace
        detailsEntry = entry
        detailsPayload = nil
        guard let path = entry.watchPath ?? entry.featuredPath else { detailsLoading = false; return }
        detailsLoading = true
        Task {
            let details = try? await client.details(path: path)
            guard !Task.isCancelled, detailsEntry?.id == entry.id else { return }
            detailsPayload = details
            detailsLoading = false
        }
    }

    private func playFromEpisodeDetails(_ entry: LiveLibraryEntry) {
        let key = detailsReturnKey
        closeEpisodeDetails()
        returnFocus = key
        if entry.watchPath != nil {
            launchOpen(entry, origin: key ?? "episode-details", resumeImmediately: true)
        } else if entry.featuredPath != nil {
            launchOpen(entry, origin: key ?? "episode-details", featured: true,
                       resumeImmediately: true)
        }
    }

    private func closeEpisodeDetails() {
        let key = detailsReturnKey
        detailsEntry = nil
        detailsPayload = nil
        detailsLoading = false
        detailsReturnKey = nil
        detailsNamespace = nil
        detailsActionBusy = false
        suppressEpisodePlay = nil
        Task { @MainActor in
            await Task.yield()
            resetFocus(in: libraryFocusScope)
            if let key { focus = key }
        }
    }

    private func markContinueWatched(_ entry: LiveLibraryEntry) async {
        guard !detailsActionBusy else { return }
        detailsActionBusy = true
        defer { detailsActionBusy = false }
        do {
            _ = try await client.trackTitle(
                kind: kind.rawValue,
                mediaID: entry.mediaIdentifier,
                imdbID: kind == .movie ? entry.id : nil,
                title: entry.title,
                status: "completed",
                progress: entry.episodeTotal ?? entry.progressEpisodes,
                episodeTotal: entry.episodeTotal,
                score: nil
            )
            closeEpisodeDetails()
            onShelfMutated?()
            await refreshContinue(without: entry)
        } catch FixtureConnectionError.unauthorized {
            closeEpisodeDetails()
            linkExpired()
        } catch {
            closeEpisodeDetails()
            self.error = "Couldn’t mark this title as watched."
        }
    }

    /// Reads the page again and puts the focus on the card that took the place of one that left.
    private func refreshContinue(without entry: LiveLibraryEntry) async {
        await refresh(preservingContents: true)
        guard !expired, title == nil, !continueWatching.contains(where: { $0.id == entry.id }) else { return }
        moveFocus(to: continueWatching.first.map { "continue-\($0.id)" } ?? kind.id)
    }

    private func hideContinueFromLibrary(_ entry: LiveLibraryEntry) async {
        guard !detailsActionBusy else { return }
        detailsActionBusy = true
        defer { detailsActionBusy = false }
        do {
            try await client.hideContinueWatching(domain: kind.rawValue, cardID: entry.id)
            closeEpisodeDetails()
            onShelfMutated?()
            await refreshContinue(without: entry)
        } catch FixtureConnectionError.unauthorized {
            closeEpisodeDetails()
            linkExpired()
        } catch {
            closeEpisodeDetails()
            self.error = "Couldn’t remove this item from Continue Watching."
        }
    }

    private func show(_ entry: LiveLibraryEntry, origin: String, initialSeason: Int? = nil) {
        // The card that had the focus is gone before the page is there. Without the lock the top
        // bar would catch the focus, and it would never come back to the page.
        openingTitle = title?.id != entry.id
        navigationLocked = openingTitle
        abandonWork()
        returnFocus = nil
        catalogReturnFocus = origin
        title = entry
        detailTrackFeedback = nil
        detailRatingPicker = false
        episodes = nil
        episodeOffset = 0
        selectedSeason = initialSeason
        if !openingTitle { moveFocus(to: resolvedHeroPlayTarget(for: entry) == nil ? "details-secondary" : "detail-play") }
        if kind != .movie && (kind != .cloud || entry.isFolder == true) { Task { await load(0) } }
    }

    private static func seasonNumber(from note: String) -> Int? {
        guard let range = note.range(of: #"\bS([0-9]{1,3})\b"#, options: .regularExpression) else { return nil }
        return Int(note[range].dropFirst())
    }

    private func markTitleWatched(_ entry: LiveLibraryEntry) async {
        guard !detailSaving else { return }
        detailSaving = true
        detailRatingPicker = false
        defer { detailSaving = false }
        do {
            let result = try await client.trackTitle(
                kind: kind.rawValue,
                mediaID: entry.mediaIdentifier,
                imdbID: kind == .movie ? entry.id : nil,
                title: entry.title,
                status: "completed",
                progress: entry.episodeTotal ?? entry.progressEpisodes,
                episodeTotal: entry.episodeTotal
            )
            detailTrackFeedback = LiveServerWords.feedback(result.detail)
            detailTrackFailed = false
            onShelfMutated?()
        } catch FixtureConnectionError.unauthorized {
            linkExpired()
        } catch {
            detailTrackFeedback = "Couldn’t save that. Try again."
            detailTrackFailed = true
        }
    }

    /// A rating leaves the watch status and progress as they are.
    private func rateLibraryEntry(_ entry: LiveLibraryEntry, score: Double) async {
        // Chosen while "Mark Watched" is still on its way: it waits for its turn.
        while detailSaving { try? await Task.sleep(for: .milliseconds(60)) }
        detailSaving = true
        defer { detailSaving = false }
        do {
            switch try await client.rate(entry, kind: kind, score: score) {
            case .saved(let result):
                detailTrackFeedback = LiveServerWords.feedback(result.detail)
                detailTrackFailed = false
                onShelfMutated?()
            case .refused(let reason):
                detailTrackFeedback = reason
                detailTrackFailed = true
            }
        } catch FixtureConnectionError.unauthorized {
            linkExpired()
        } catch {
            detailTrackFeedback = "Couldn’t save your rating. Try again."
            detailTrackFailed = true
        }
    }

    private func back() {
        showSeasonPicker = false
        selectedSeason = nil
        if openedFromHome {
            let homeKey = homeReturnFocus
            openedFromHome = false
            homeReturnFocus = nil
            title = nil
            episodes = nil
            error = nil
            returnFocus = homeKey
            homeOpen = true
            homeRefresh = UUID()
            moveFocus(to: homeKey ?? "home")
            return
        }
        returnFocus = catalogReturnFocus
        if openingTitle {
            openingTitle = false
            navigationLocked = false
        }
        title = nil
        episodes = nil
        error = nil
        focus = catalogReturnFocus ?? kind.id
        if (catalog == nil || Date().timeIntervalSince(lastRefresh) > 45), !expired, !busy {
            Task { await load(0) }
        }
    }

    private func handlePlaybackRefresh() {
        lastRefresh = .distantPast
        if showingHome {
            homeRefresh = UUID()
            return
        }
        // A load that began before the last position was saved could answer after this one.
        guard !busy else {
            playbackRefreshPending = true
            return
        }
        playbackRefreshPending = false
        guard !expired else { return }
        Task { await refreshAfterPlayback() }
    }

    /// Reads again what playback changed, without locking the screen or moving the focus.
    private func refreshAfterPlayback() async {
        let currentKind = kind
        let shown = title
        let offset = catalogOffset
        let view = libraryView
        let term = query
        do {
            if catalog != nil {
                let page = try await client.page(kind: currentKind, title: nil, offset: offset, query: term,
                                                 view: currentKind == .cloud ? nil : view)
                guard kind == currentKind, catalogOffset == offset, libraryView == view,
                      query == term else { return }
                catalog = page
            }
            guard let shown, title?.id == shown.id, kind == currentKind else { return }
            // The title page draws its progress from the entry it was opened with.
            if currentKind != .cloud,
               let fresh = try await client.currentEntry(kind: currentKind, like: shown),
               title?.id == shown.id, kind == currentKind {
                title = fresh
            }
            guard currentKind != .movie, currentKind != .cloud || shown.isFolder == true,
                  title?.id == shown.id, kind == currentKind else { return }
            let season = selectedSeason
            let page = try await client.page(kind: currentKind, title: shown, offset: episodeOffset,
                                             query: query, season: season, view: nil)
            guard title?.id == shown.id, kind == currentKind, selectedSeason == season else { return }
            if currentKind == .tv,
               let season,
               let summary = page.seasons?.first(where: { $0.seasonNumber == season }),
               summary.episodeCount > 0,
               summary.watchedCount >= summary.episodeCount,
               let nextSeason = page.activeSeason,
               nextSeason != season {
                let rolledPage = try await client.page(kind: currentKind, title: shown, offset: 0,
                                                       query: query, season: nextSeason, view: nil)
                guard title?.id == shown.id, kind == currentKind, selectedSeason == season else { return }
                selectedSeason = nextSeason
                episodeOffset = 0
                episodes = rolledPage
            } else {
                episodes = page
            }
            playListRevision += 1
        } catch FixtureConnectionError.unauthorized {
            linkExpired()
        } catch {
            // Keep the page as it is if this background read fails.
        }
    }

    /// Marks the screen busy and returns the number of the work that now owns that mark.
    private func startWork() -> Int {
        work += 1
        busy = true
        return work
    }

    /// Stops waiting for whatever is loading or opening.
    private func abandonWork() {
        openTask?.cancel()
        openTask = nil
        waitingToPlay = false
        work += 1
        busy = false
        openingVideo = false
    }

    /// Something else was chosen before the page was there. The video must not start over it.
    private func forgetPlayRequest() {
        guard waitingToPlay else { return }
        openTask?.cancel()
        openTask = nil
        waitingToPlay = false
    }

    /// A way in from outside finds no open panel, and the top bar where it belongs.
    private func closePanels() {
        forgetPlayRequest()
        suppressEpisodePlay = nil
        detailsEntry = nil
        showSeasonPicker = false
        detailRatingPicker = false
        openingTitle = false
        navigationLocked = false
        navigationCovered = false
    }

    /// The top bar is out of reach from the lists, as long as something above them comes first.
    private func lockNavigation(at section: String?) {
        navigationLocked = section == "episode-grid"
            || (section == "catalog-shelf" && (catalogStage != nil || !continueWatching.isEmpty))
    }

    /// Back from a title page, also while the server has not answered yet.
    private func leaveTitle() {
        abandonWork()
        back()
    }

    private func followTopShelf() async {
        guard isPresented, !expired, !busy, let destination = topShelfDestination else { return }
        topShelfDestination = nil
        closePanels()
        homeOpen = false
        catalogPresentation = nil
        catalogSearchQuery = nil
        searchOpen = false
        synopsisOpen = false
        accountPage = nil
        accountToolsOpen = false
        title = nil
        episodes = nil
        let refreshCatalog = kind != destination.kind || !query.isEmpty || catalogOffset != 0
        if refreshCatalog {
            catalog = nil
            catalogOffset = 0
        }
        query = ""
        kind = destination.kind
        returnFocus = destination.kind.id
        let entry = destination.entry
        if destination.action == .resume, entry.featuredPath != nil || entry.watchPath != nil {
            // Establish the focus anchor before playback takes over the screen.
            focus = destination.kind.id
            await Task.yield()
            guard isPresented, !expired, kind == destination.kind, returnFocus == destination.kind.id else { return }
            await launchOpen(entry, origin: destination.kind.id, featured: entry.featuredPath != nil,
                             resumeImmediately: true)?.value
        } else {
            openDetails(entry, key: destination.kind.id, namespace: "top-shelf")
            if refreshCatalog { await load(0) }
        }
    }

    private func adoptReturnSeries() {
        let force = forceReturnDetail
        forceReturnDetail = false
        guard let entry = returnSeries else { return }
        returnSeries = nil
        guard isPresented, !expired else { return }
        let parsedSeason = Self.seasonNumber(from: entry.note)
        if force {
            homeOpen = false
            if title?.id == entry.id {
                Task { await load(episodeOffset) }
                return
            }
            show(entry, origin: returnFocus ?? focus ?? kind.id, initialSeason: parsedSeason)
            return
        }
        guard !showingHome, title?.id != entry.id else { return }
        show(entry, origin: returnFocus ?? focus ?? kind.id, initialSeason: parsedSeason)
    }

    private func refresh(preservingContents: Bool = false) async {
        guard !busy, !expired else { return }
        spin = true
        defer { spin = false }
        if !preservingContents {
            catalog = nil
            episodes = nil
        }
        let targetOffset = preservingContents ? (title == nil ? catalogOffset : episodeOffset) : 0
        await load(targetOffset)
        if !expired {
            lastRefresh = Date()
            libraryOptions = (try? await client.libraries()) ?? libraryOptions
        }
    }

    private func load(_ offset: Int) async {
        guard !busy else { return }
        let current = startWork()
        error = nil
        let previousFocus = focus
        defer {
            if current == work {
                busy = false
                if !expired, focus == nil, catalogPresentation == nil, !showingHome, !searchOpen,
                   !accountToolsOpen { focus = previousFocus ?? kind.id }
            }
        }
        do {
            let page = try await client.page(
                kind: kind,
                title: title,
                offset: offset,
                query: query,
                season: title == nil ? nil : selectedSeason,
                view: (title == nil && kind != .cloud) ? libraryView : nil
            )
            guard current == work else { return }
            if title == nil {
                catalog = page
                catalogOffset = offset
            } else {
                var resolvedPage = page
                if kind == .tv, selectedSeason == nil, let active = page.activeSeason {
                    selectedSeason = active
                    if (page.seasons?.count ?? 0) > 1 {
                        resolvedPage = try await client.page(
                            kind: kind,
                            title: title,
                            offset: offset,
                            query: query,
                            season: active,
                            view: nil
                        )
                        guard current == work else { return }
                    }
                }
                let first = episodes == nil
                episodes = resolvedPage
                episodeOffset = offset
                // Play appears once the episodes are known. Nobody has moved yet, so start there.
                if first, focus == "details-secondary", let title, resolvedHeroPlayTarget(for: title) != nil {
                    moveFocus(to: "detail-play")
                }
                // Turning to another page of the same list does not change the list.
                if offset == 0 || playList?.titleID != title?.id || playList?.season != selectedSeason {
                    playListRevision += 1
                }
            }
            lastRefresh = Date()
        } catch FixtureConnectionError.unauthorized {
            linkExpired()
        } catch LiveLibraryError.copyUnavailable where client.selectedLibrary != nil {
            guard current == work else { return }
            catalog = nil
            episodes = nil
            error = "This household library is unavailable. Choose another library to continue."
        } catch is CancellationError {
            return
        } catch {
            guard current == work else { return }
            self.error = "Check the connection to your server and try again."
            if showsCatalogFailure || (title == nil && catalog == nil && catalogPresentation == nil && !showingHome) {
                moveFocus(to: "catalog-retry")
            }
        }
    }

    private func loadPlayList() async {
        guard let selected = title, kind == .anime || kind == .tv, let shown = episodes else { return }
        let currentKind = kind
        let season = selectedSeason
        do {
            var first = shown
            if episodeOffset != 0 {
                first = try await client.page(kind: currentKind, title: selected, offset: 0, season: season)
            }
            let all = try await client.allEpisodes(kind: currentKind, title: selected,
                                                   season: season, after: first)
            guard !Task.isCancelled, title?.id == selected.id else { return }
            playList = PlayList(titleID: selected.id, season: season, episodes: all)
        } catch FixtureConnectionError.unauthorized {
            linkExpired()
        } catch {
            // Play then goes by the page on screen and the server's own suggestion.
            if !Task.isCancelled { playList = nil }
        }
    }

    @discardableResult
    private func launchOpen(_ entry: LiveLibraryEntry, origin: String, featured: Bool = false,
                            resumeImmediately: Bool = false) -> Task<Void, Never>? {
        guard !openingVideo else { return nil }
        openTask?.cancel()
        waitingToPlay = busy
        let task = Task {
            while busy, !openingVideo, !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(60))
            }
            guard !Task.isCancelled else { return }
            waitingToPlay = false
            await open(entry, origin: origin, featured: featured, resumeImmediately: resumeImmediately)
        }
        openTask = task
        return task
    }

    private func open(_ entry: LiveLibraryEntry, origin: String, featured: Bool = false,
                      resumeImmediately: Bool = false) async {
        guard !busy else { return }
        let current = startWork()
        let playsDirectly = resumeImmediately || (featured && (entry.progress ?? 0) > 0)
        openingVideo = playsDirectly
        openingFrom = origin
        error = nil
        var opened = false
        defer {
            if current == work {
                busy = false
                openingVideo = false
                openTask = nil
                // It did not start: back to where it was chosen.
                if playsDirectly, !opened, !expired { moveFocus(to: origin) }
            }
        }
        do {
            // One player. A copy the Apple TV system player cannot open is
            // reported, never secretly handed to a second player with its own
            // controls: the owner rejected that interface explicitly.
            let pass = try await client.play(entry, featured: featured, engine: .native)
            guard current == work, !Task.isCancelled else {
                // Back was pressed while the server was opening it.
                Task { await client.release(pass) }
                return
            }
            opened = true
            returnFocus = origin
            let episode = featured ? episodes?.items.first(where: { $0.watchPath == entry.featuredPath }) : entry
            select(pass, title ?? entry, pass.card.episodeTitle == nil ? nil : episode, playsDirectly)
        } catch is CancellationError {
            return
        } catch FixtureConnectionError.unauthorized {
            linkExpired()
        } catch LiveLibraryError.unsupportedCopy {
            guard current == work else { return }
            error = "This copy uses a format the Apple TV player can’t open yet."
        } catch LiveLibraryError.plexConnectionRequired {
            guard current == work else { return }
            error = "Connect your own Plex account in Settings → Connections on the web, then try again."
        } catch {
            guard current == work else { return }
            self.error = "This copy couldn’t be opened. Choose another title or try again."
        }
    }

    private func unlink() async {
        guard !disconnecting else { return }
        abandonWork()
        disconnecting = true
        reconnectFailed = false
        error = nil
        defer { disconnecting = false }
        do {
            try await client.unlink()
            disconnect()
        } catch is CancellationError {
            return
        } catch {
            reconnectFailed = expired
            self.error = "Couldn’t disconnect this TV. Try again or remove it from Devices in Omakase Plus."
            // The settings page finds its own way back to Cancel.
            if accountPage != .settings { focus = expired ? "reconnect" : "account-tools" }
        }
    }

    private func linkExpired() {
        TVTopShelfLibrary.invalidate()
        expired = true
        catalog = nil
        episodes = nil
        catalogPresentation = nil
        reconnectFailed = false
        closePanels()
        error = "This TV’s connection expired. Link it again to continue."
        moveFocus(to: "reconnect")
    }
}
