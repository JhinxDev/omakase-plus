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
    @State private var catalogPresentation: CatalogPresentation?
    @State private var homeOpen = true
    @State private var homeSupported = true
    @State private var homeRefresh = UUID()

    private var showingHome: Bool { homeOpen && homeSupported && client.selectedLibrary == nil }

    @Binding var kind: LiveLibraryKind
    var playbackRefreshRevision: Int = 0
    var onShelfMutated: (() -> Void)? = nil
    @State private var openedFromHome = false
    @State private var homeReturnFocus: String?
    @State private var showSeasonPicker = false
    @State private var libraryView: LiveLibraryViewFilter = .collection
    @State private var title: LiveLibraryEntry?
    @State private var detailTrackFeedback: String?
    @State private var detailRatingPicker = false
    @State private var detailSaving = false
    @State private var catalog: LiveLibraryPage?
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
        let initialSelected: LiveRecommendation?

        init(mode: TVCatalogMode, initialSelected: LiveRecommendation? = nil) {
            self.mode = mode
            self.initialSelected = initialSelected
        }

        var id: String { mode.id + ":" + (initialSelected?.key ?? "") }
    }
    @State private var search = ""
    @State private var searchKeyboardRequest = false
    @State private var query = ""
    @State private var busy = false
    @State private var spin = false
    @State private var openingVideo = false
    @State private var openTask: Task<Void, Never>?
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
    @State private var error: String?
    @State private var lastRefresh = Date.distantPast
    @AppStorage("omakase.tv.subtitles-always") private var subtitlesAlways = true
    @AppStorage("omakase.tv.audio-language") private var audioLanguage = "auto"
    @AppStorage("omakase.tv.subtitle-language") private var subtitleLanguage = "en"
    @FocusState private var focus: String?
    @FocusState private var accountToolFocus: AccountTool?
    @FocusState private var settingsFocus: SettingsAction?
    @FocusState private var libraryFocus: String?
    @FocusState private var searchFieldFocused: Bool

    private enum AccountPage: Equatable {
        case tools, libraries, settings, profiles
    }

    private enum AccountTool: String, Hashable {
        case profiles, libraries, settings, refresh, done
    }

    private enum SettingsAction: Hashable {
        case done, disconnect, cancel, confirmDisconnect, audio, subtitle, subtitleLanguage
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            navigation.disabled(detailsEntry != nil || showSeasonPicker)
            if let error {
                Label(error, systemImage: "exclamationmark.circle")
                    .font(.callout).foregroundStyle(Color.tvWarning)
                    .padding(.horizontal, 88).padding(.vertical, 12)
                    .accessibilityIdentifier("library.error")
            }
            if !expired && showingHome {
                HomeScreen(client: client, focus: $focus, refreshID: homeRefresh,
                           onSelect: openHomeCard, browse: { changeCategory(kind) },
                           unavailable: {
                               homeSupported = false
                               changeCategory(kind)
                           }, expired: linkExpired, onDetails: { card, key in
                               openDetails(card.entry, key: key, namespace: "home")
                           }, onOpenShow: { card, key in
                               openShowFromHome(card, key: key)
                           }, onShelfMutated: onShelfMutated)
                    .disabled(busy || detailsEntry != nil || showSeasonPicker)
            } else if !expired {
                libraryScrollContent
                    .disabled(detailsEntry != nil || showSeasonPicker)
            }
        }
        .background(Color.tvBackground.ignoresSafeArea())
        .overlay {
            if isPresented && openingVideo {
                TVPlaybackLoading()
            }
        }
        .overlay {
            if let entry = detailsEntry {
                episodeDetailsOverlay(for: entry)
            } else if showSeasonPicker, let title, !availableSeasons.isEmpty {
                TVSeasonPickerOverlay(
                    showTitle: title.title,
                    seasons: availableSeasons,
                    selectedSeason: activeSeasonNumber,
                    select: { season in
                        showSeasonPicker = false
                        guard selectedSeason != season, !busy else {
                            focus = "season-picker"
                            return
                        }
                        selectedSeason = season
                        episodeOffset = 0
                        Task { await load(0) }
                    },
                    close: {
                        showSeasonPicker = false
                        focus = "season-picker"
                    }
                )
            }
        }
        .foregroundStyle(Color.tvText)
        .focusScope(libraryFocusScope)
        .defaultFocus($focus, returnFocus ?? (showingHome ? "home-entry" : kind.id))
        .task {
            async let options = try? client.libraries()
            if !showingHome { await load(0) }
            libraryOptions = await options ?? []
        }
        .task(id: playListRevision) { await loadPlayList() }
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
        .onExitCommand {
            if detailsEntry != nil {
                closeEpisodeDetails()
                return
            }
            if showSeasonPicker {
                showSeasonPicker = false
                focus = "season-picker"
                return
            }
            if busy && openTask != nil {
                abandonWork()
                error = nil
                if let origin = returnFocus { focus = origin }
                return
            }
            guard isPresented, !accountToolsOpen, !searchOpen, !synopsisOpen,
                  title != nil else { return }
            leaveTitle()
        }
        .fullScreenCover(isPresented: $accountToolsOpen, onDismiss: dismissAccountTools) {
            switch accountPage {
            case .libraries:
                libraryPicker
            case .settings:
                deviceSettings
            case .tools, .profiles, nil:
                accountTools
            }
        }
        .fullScreenCover(item: $catalogPresentation, onDismiss: {
            focus = showingHome && returnFocus?.hasPrefix("home-card-") == true
                ? returnFocus : lastCatalogFocusKey
            catalogSearchQuery = nil
            if libraryView == .watchlist {
                Task { await load(catalogOffset) }
            }
        }) { presentation in
            TVForYouScreen(
                client: client.selecting(nil),
                mode: presentation.mode,
                initialSelected: presentation.initialSelected
            ) {
                catalogPresentation = nil
            }
        }
        .sheet(isPresented: $searchOpen, onDismiss: {
            if let catalogSearchQuery {
                lastCatalogFocusKey = "search"
                catalogPresentation = CatalogPresentation(mode: .search(catalogSearchQuery))
            } else {
                focus = "search"
            }
        }) { searchEditor }
        .fullScreenCover(isPresented: $synopsisOpen, onDismiss: { focus = "details-secondary" }) {
            if let title, let synopsis = synopsis(for: title) {
                TVSynopsisScreen(title: title.title, synopsis: synopsis) { synopsisOpen = false }
            }
        }
    }

    @ViewBuilder
    private var libraryScrollContent: some View {
        GeometryReader { viewport in
            ScrollViewReader { scroll in
                ScrollView {
                    VStack(alignment: .leading, spacing: 30) {
                        if let title {
                            titleDetail(title)
                                .id("detail-start")
                        } else if let pending = returnSeries {
                            titleDetail(pending)
                                .id("detail-start")
                        } else {
                            shelves(minimumCatalogHeight: max(0, viewport.size.height - 60))
                                .id("catalog-start")
                        }
                        if busy && !openingVideo { ProgressView().frame(maxWidth: .infinity) }
                    }
                    .padding(.bottom, 50)
                }
                // Leave space for the focused artwork at both scrolling edges.
                .safeAreaPadding(.vertical, 36)
                .overlay(alignment: .top) {
                    LinearGradient(colors: [.tvBackground, .clear],
                                   startPoint: .top, endPoint: .bottom)
                        .frame(height: 36)
                        .allowsHitTesting(false)
                        .accessibilityHidden(true)
                }
                .overlay(alignment: .bottom) {
                    LinearGradient(colors: [.clear, .tvBackground],
                                   startPoint: .top, endPoint: .bottom)
                        .frame(height: 36)
                        .allowsHitTesting(false)
                        .accessibilityHidden(true)
                }
                .padding(.bottom, 60)
                .id(title?.id ?? "catalog-\(kind.rawValue)-\(libraryView.rawValue)-\(catalogOffset)-\(query)")
                .onChange(of: focus) { previous, current in
                    guard let current else { return }
                    if title != nil {
                        if previous?.hasPrefix("episode-") == true && isNavigationFocus(current) {
                            scrollToShelf("detail-start", using: scroll)
                        }
                        return
                    }
                    let previousShelf = shelfAnchor(for: previous)
                    if let section = shelfAnchor(for: current), section != previousShelf {
                        scrollToShelf(current == catalogReturnFocus ? current : section, using: scroll)
                    } else if previousShelf != nil && isNavigationFocus(current) {
                        // The toolbar can win focus when the hero is fully above the viewport.
                        scrollToShelf("catalog-start", using: scroll)
                    }
                }
                .onChange(of: episodeOffset) { _, _ in
                    guard title != nil, let episodes else { return }
                    scrollToShelf("episode-grid", using: scroll)
                    focus = episodes.items.first(where: { $0.watchPath != nil })
                        .map { "episode-\($0.id)" } ?? "details-secondary"
                }
                .task(id: title?.id) {
                    guard title == nil, let origin = catalogReturnFocus else { return }
                    await Task.yield()
                    guard !Task.isCancelled, title == nil else { return }
                    scroll.scrollTo(origin, anchor: .top)
                    await Task.yield()
                    guard !Task.isCancelled, title == nil else { return }
                    resetFocus(in: libraryFocusScope)
                    focus = origin
                }
            }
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

    private var navigation: some View {
        HStack(spacing: 12) {
            TVBrandMark(size: 36)
                .fixedSize()
                .padding(.trailing, 14)
            if homeSupported && client.selectedLibrary == nil {
                navigationButton("Home", key: "home", selected: showingHome, action: goHome)
                    .disabled(expired || busy)
            }
            ForEach(LiveLibraryKind.allCases.filter { $0 != .cloud }) { tab in
                let selected = !showingHome && tab == kind
                navigationButton(tab.label, key: tab.id, selected: selected) {
                    changeCategory(tab)
                }
                // A passive refresh must not disable a Top Shelf return target.
                .disabled(expired || (busy && returnFocus != tab.id))
            }
            navigationButton("For You", key: "for-you") {
                catalogSearchQuery = nil
                lastCatalogFocusKey = "for-you"
                catalogPresentation = CatalogPresentation(mode: .forYou)
            }
            .disabled(expired || busy)
            navigationButton("Watchlist", key: "watchlist") {
                catalogSearchQuery = nil
                lastCatalogFocusKey = "watchlist"
                catalogPresentation = CatalogPresentation(mode: .watchlist)
            }
            .accessibilityIdentifier("library.watchlist")
            .disabled(expired || busy)
            Spacer(minLength: 20)
            if client.isDemo {
                navigationButton("Demo · Connect Server", key: "demo-connect",
                                 icon: "link.badge.plus", selected: true) {
                    disconnect()
                }
                .accessibilityIdentifier("library.demo-connect")
            }
            navigationButton("Search", key: "search", icon: "magnifyingglass",
                             selected: !query.isEmpty) {
                search = query
                searchOpen = true
            }
            .accessibilityValue(query.isEmpty ? "" : "Filtering for \(query)")
            .accessibilityIdentifier("library.search")
            .disabled(expired || busy)
            navigationButton("Account & tools", key: "account-tools", icon: "person.crop.circle") {
                accountDefaultTool = client.isDemo ? .settings : .profiles
                accountToolFocus = nil
                accountPage = .tools
                accountToolsOpen = true
            }
            .accessibilityValue(spin ? "Refreshing library" : "")
            .accessibilityIdentifier("library.account-tools")
            .disabled(busy && !spin)
        }
        .padding(.horizontal, 88)
        .padding(.top, 24)
        .padding(.bottom, 18)
        .focusSection()
    }

    private func navigationButton(_ label: String, key: String, icon: String? = nil,
                                  selected: Bool = false, action: @escaping () -> Void) -> some View {
        let focused = focus == key
        return Button(action: action) {
            Group {
                if let icon {
                    Image(systemName: icon)
                        .font(.system(size: 29, weight: .medium))
                } else {
                    Text(label)
                        .font(.callout.weight(.semibold))
                }
            }
            .foregroundStyle(focused ? Color.tvText : selected ? Color.tvAccent : Color.tvText)
            .padding(.horizontal, 16)
            .frame(minWidth: 64, minHeight: 64)
            .background(focused ? Color.tvFocusSurface : .clear, in: .rect(cornerRadius: 10))
            .overlay {
                RoundedRectangle(cornerRadius: 10)
                    .strokeBorder(focused ? Color.tvFocusBorder : .clear, lineWidth: 3)
                    .allowsHitTesting(false)
            }
            .overlay(alignment: .bottom) {
                if selected && !focused {
                    Capsule().fill(Color.tvAccent).frame(height: 3).padding(.horizontal, 16)
                }
            }
            .contentShape(Rectangle())
            .scaleEffect(focused && !reduceMotion ? 1.045 : 1)
            .animation(reduceMotion ? nil : TVMotion.focusSpring, value: focused)
        }
        .buttonStyle(TVBareButtonStyle())
        .fixedSize()
        .focusEffectDisabled()
        .focused($focus, equals: key)
        .accessibilityLabel(label)
        .accessibilityIdentifier("nav-\(key)")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private var accountTools: some View {
        VStack(alignment: .leading, spacing: 22) {
            Text("Account & tools")
                .font(.largeTitle.bold())
                .accessibilityAddTraits(.isHeader)
            if !client.isDemo {
                accountButton("Profiles", icon: "person.crop.circle", key: .profiles) {
                    accountPage = .profiles
                    accountToolsOpen = false
                }
            }
            if !expired && (libraryOptions.count > 1 || client.selectedLibrary != nil) {
                accountButton("Switch library", icon: "rectangle.stack", key: .libraries) {
                    accountDefaultTool = .libraries
                    accountPage = .libraries
                }
                .accessibilityValue(client.selectedLibrary?.name ?? "Personal library")
            }
            accountButton(expired ? "Reconnect" : "Settings",
                          icon: expired ? "link" : "gearshape", key: .settings) {
                if expired {
                    Task { await unlink() }
                } else {
                    accountDefaultTool = .settings
                    accountPage = .settings
                }
            }
            if !expired {
                accountButton("Refresh library", icon: "arrow.clockwise", key: .refresh) {
                    if showingHome {
                        homeRefresh = UUID()
                    } else {
                        Task { await refresh(preservingContents: true) }
                    }
                    accountToolsOpen = false
                }
                .disabled(spin)
            }
            if expired, let error {
                Text(error).foregroundStyle(Color.tvWarning)
            }
            accountButton("Done", icon: "xmark", key: .done) { accountToolsOpen = false }
        }
        .padding(70)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .center)
        .background(Color.tvBackground.ignoresSafeArea())
        .foregroundStyle(Color.tvText)
        .defaultFocus($accountToolFocus, accountDefaultTool)
        .disabled(busy)
        .onExitCommand {
            guard !busy else { return }
            accountToolsOpen = false
        }
    }

    private func accountButton(_ label: String, icon: String, key: AccountTool,
                               action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label(label, systemImage: icon)
                .frame(width: 380, alignment: .leading)
        }
        .buttonStyle(TVActionStyle(focused: accountToolFocus == key, compact: true))
        .focusEffectDisabled()
        .focused($accountToolFocus, equals: key)
        .accessibilityLabel(label)
        .accessibilityIdentifier("account-tools.\(key.rawValue)")
    }

    private func dismissAccountTools() {
        let destination = accountPage
        accountPage = nil
        confirmsDisconnect = false
        guard destination != nil, isPresented else { return }
        if destination == .profiles {
            openProfiles()
        } else {
            focus = "account-tools"
        }
    }

    private var searchTerm: String {
        String(search.trimmingCharacters(in: .whitespacesAndNewlines).prefix(100))
    }

    private var searchEditor: some View {
        VStack(alignment: .leading, spacing: 24) {
            Text("Search titles")
                .font(.largeTitle.bold())
                .accessibilityAddTraits(.isHeader)
                .accessibilityIdentifier("library.search.editor")
            Button { searchKeyboardRequest.toggle() } label: {
                LibrarySearchPrompt(text: search)
            }
            .buttonStyle(TVLibraryTileStyle())
            .focusEffectDisabled()
            .focused($searchFieldFocused)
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
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 20) {
                    searchActionButtons
                }
                VStack(alignment: .leading, spacing: 14) {
                    HStack(spacing: 20) {
                        Button("Search catalog") { searchCatalog() }
                            .buttonStyle(TVActionStyle(tint: .tvAccent))
                            .fixedSize(horizontal: true, vertical: false)
                            .focusEffectDisabled()
                            .disabled(searchTerm.count < 2)
                        Button("Search library") { applySearch(searchTerm) }
                            .buttonStyle(TVActionStyle())
                            .fixedSize(horizontal: true, vertical: false)
                            .focusEffectDisabled()
                            .disabled(searchTerm.isEmpty)
                    }
                    HStack(spacing: 20) {
                        if !query.isEmpty {
                            Button("Clear filter") { applySearch("") }
                                .buttonStyle(TVActionStyle())
                                .fixedSize(horizontal: true, vertical: false)
                                .focusEffectDisabled()
                        }
                        Button("Cancel") { searchOpen = false }
                            .buttonStyle(TVActionStyle())
                            .fixedSize(horizontal: true, vertical: false)
                            .focusEffectDisabled()
                    }
                }
            }
        }
        .padding(70)
        .frame(width: 1080, alignment: .leading)
        .background(Color.tvBackground.ignoresSafeArea())
        .foregroundStyle(Color.tvText)
        .defaultFocus($searchFieldFocused, true)
    }

    @ViewBuilder
    private var searchActionButtons: some View {
        Button("Search catalog") { searchCatalog() }
            .buttonStyle(TVActionStyle(tint: .tvAccent))
            .fixedSize(horizontal: true, vertical: false)
            .focusEffectDisabled()
            .disabled(searchTerm.count < 2)
        Button("Search library") { applySearch(searchTerm) }
            .buttonStyle(TVActionStyle())
            .fixedSize(horizontal: true, vertical: false)
            .focusEffectDisabled()
            .disabled(searchTerm.isEmpty)
        if !query.isEmpty {
            Button("Clear filter") { applySearch("") }
                .buttonStyle(TVActionStyle())
                .fixedSize(horizontal: true, vertical: false)
                .focusEffectDisabled()
        }
        Button("Cancel") { searchOpen = false }
            .buttonStyle(TVActionStyle())
            .fixedSize(horizontal: true, vertical: false)
            .focusEffectDisabled()
    }

    private var libraryPicker: some View {
        VStack(alignment: .leading, spacing: 22) {
            Text("Choose a library")
                .font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
            Text("Your viewing progress follows the current profile.")
                .foregroundStyle(Color.tvMuted)
            ForEach(libraryOptions) { option in
                let current = client.selectedLibrary?.id == option.id ||
                    (client.selectedLibrary == nil && option.kind == .personal)
                Button {
                    if current {
                        accountPage = .tools
                    } else {
                        accountToolsOpen = false
                        chooseLibrary(option)
                    }
                } label: {
                    Label(option.name, systemImage: current ? "checkmark.circle.fill" : "rectangle.stack")
                }
                .buttonStyle(TVActionStyle(focused: libraryFocus == option.id))
                .focusEffectDisabled()
                .focused($libraryFocus, equals: option.id)
                .accessibilityAddTraits(current ? .isSelected : [])
            }
            if client.selectedLibrary != nil && !libraryOptions.contains(where: { $0.kind == .personal }) {
                Button("Personal library") {
                    accountToolsOpen = false
                    chooseLibrary(nil)
                }
                .buttonStyle(TVActionStyle(focused: libraryFocus == "personal"))
                .focusEffectDisabled()
                .focused($libraryFocus, equals: "personal")
            }
            if libraryOptionsFailed {
                Text("Couldn’t refresh available libraries. Try again after checking the connection.")
                    .font(.callout).foregroundStyle(Color.tvWarning)
            }
            Button("Done") { accountPage = .tools }
                .buttonStyle(TVActionStyle(focused: libraryFocus == "done"))
                .focusEffectDisabled()
                .focused($libraryFocus, equals: "done")
        }
        .padding(70)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.tvBackground.ignoresSafeArea())
        .foregroundStyle(Color.tvText)
        .onExitCommand { accountPage = .tools }
        .defaultFocus($libraryFocus,
                      libraryOptions.first { $0.id == client.selectedLibrary?.id }?.id ??
                      libraryOptions.first?.id ?? (client.selectedLibrary == nil ? "done" : "personal"))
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

    private var deviceSettings: some View {
        VStack(alignment: .leading, spacing: 24) {
            HStack(spacing: 16) {
                TVBrandMark(size: 32)
                Text("Omakase Plus").font(.headline).foregroundStyle(Color.tvAccent)
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("Omakase Plus")
            Text(confirmsDisconnect ? "Disconnect this profile?" : "This Apple TV")
                .font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
            Text(client.isDemo
                 ? "You are exploring the built-in Creative Commons Demo Mode (Blender Open Movies)."
                 : (confirmsDisconnect
                    ? "Link this profile again to watch its library on this TV."
                    : "Manage this profile’s connection in Devices on the web."))
                .foregroundStyle(Color.tvMuted)
            if !confirmsDisconnect {
                VStack(alignment: .leading, spacing: 8) {
                    Label(client.isDemo ? "Demo Mode · Sample Catalog" : "Sources are managed on the web",
                          systemImage: client.isDemo ? "film.stack" : "link.badge.plus")
                        .font(.headline)
                        .foregroundStyle(Color.tvAccent)
                    Text(client.isDemo
                         ? "Switch to your own self-hosted Omakase Plus server anytime from Demo · Connect Server."
                         : "Open your Omakase Plus server in a browser, then visit Settings → Connections to review linked media servers and cloud sources.")
                        .foregroundStyle(Color.tvMuted)
                }
                .frame(maxWidth: 980, alignment: .leading)
            }
            if let error { Text(error).foregroundStyle(Color.tvWarning) }
            Text("Playback")
                .font(.headline).foregroundStyle(Color.tvAccent)
                .accessibilityAddTraits(.isHeader)
            Button {
                audioLanguage = nextLanguage(audioLanguage)
            } label: {
                Label("Audio language: \(languageLabel(audioLanguage))", systemImage: "waveform")
            }
            .buttonStyle(TVActionStyle(focused: settingsFocus == .audio, compact: true,
                                       selected: audioLanguage != "auto"))
            .focusEffectDisabled()
            .focused($settingsFocus, equals: .audio)
            .accessibilityIdentifier("device.settings.audio")
            .accessibilityValue(languageLabel(audioLanguage))
            .accessibilityHint("Cycles the preferred audio language when multiple audio tracks exist")
            Button {
                subtitlesAlways.toggle()
            } label: {
                Label(
                    subtitlesAlways ? "Subtitles: Always on" : "Subtitles: Only when chosen",
                    systemImage: subtitlesAlways ? "captions.bubble.fill" : "captions.bubble"
                )
            }
            .buttonStyle(TVActionStyle(focused: settingsFocus == .subtitle, compact: true, selected: subtitlesAlways))
            .focusEffectDisabled()
            .focused($settingsFocus, equals: .subtitle)
            .accessibilityIdentifier("device.settings.subtitles")
            .accessibilityValue(subtitlesAlways ? "On" : "Off")
            .accessibilityHint("Turns subtitles on automatically for every video that includes text subtitles")
            Button {
                subtitleLanguage = nextLanguage(subtitleLanguage)
            } label: {
                Label("Subtitle language: \(languageLabel(subtitleLanguage))", systemImage: "text.bubble")
            }
            .buttonStyle(TVActionStyle(focused: settingsFocus == .subtitleLanguage, compact: true,
                                       selected: subtitleLanguage != "auto"))
            .focusEffectDisabled()
            .focused($settingsFocus, equals: .subtitleLanguage)
            .accessibilityIdentifier("device.settings.subtitle-language")
            .accessibilityValue(languageLabel(subtitleLanguage))
            .accessibilityHint("Cycles the preferred subtitle track language")
            Text("About")
                .font(.headline).foregroundStyle(Color.tvAccent)
                .accessibilityAddTraits(.isHeader)
            VStack(alignment: .leading, spacing: 6) {
                Text(versionLabel)
                    .font(.callout.monospacedDigit())
                    .foregroundStyle(Color.tvMuted)
                    .accessibilityIdentifier("device.settings.version")
                Text("Early Public Release · Solo-Developed")
                    .font(.callout.weight(.semibold))
                    .foregroundStyle(Color.tvText)
                Text("Report bugs or feedback at github.com/JhinxDev/omakase-plus/issues")
                    .font(.caption)
                    .foregroundStyle(Color.tvMuted)
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("device.settings.about-release")
            HStack(spacing: 24) {
                if client.isDemo {
                    settingsButton("Done", key: .done) { accountPage = .tools }
                    settingsButton("Connect Your Server", key: .disconnect) {
                        accountToolsOpen = false
                        disconnect()
                    }
                    .accessibilityIdentifier("device.settings.connect-server")
                } else if confirmsDisconnect {
                    settingsButton("Cancel", key: .cancel) { confirmsDisconnect = false }
                    settingsButton(busy ? "Disconnecting…" : "Disconnect", key: .confirmDisconnect,
                                   role: .destructive) {
                        Task { await unlink() }
                    }
                } else {
                    settingsButton("Done", key: .done) { accountPage = .tools }
                    settingsButton("Disconnect this profile", key: .disconnect, role: .destructive) {
                        confirmsDisconnect = true
                    }
                }
            }
            .focusSection()
            .disabled(busy)
        }
        .padding(70)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.tvBackground.ignoresSafeArea())
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("device.settings.screen")
        .defaultFocus($settingsFocus, confirmsDisconnect ? .cancel : .done)
        .onChange(of: confirmsDisconnect) { _, confirming in
            settingsFocus = confirming ? .cancel : .done
        }
        .onExitCommand {
            guard !busy else { return }
            if confirmsDisconnect {
                confirmsDisconnect = false
            } else {
                accountPage = .tools
            }
        }
    }

    private func settingsButton(_ title: String, key: SettingsAction, role: ButtonRole? = nil,
                                action: @escaping () -> Void) -> some View {
        Button(title, role: role, action: action)
            .buttonStyle(TVActionStyle(focused: settingsFocus == key, tint: role == .destructive ? .red : .tvText))
            .focusEffectDisabled()
            .focused($settingsFocus, equals: key)
    }

    private func shelves(minimumCatalogHeight: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 36) {
            if let featured = catalog?.featured, query.isEmpty, catalogOffset == 0 {
                TVCinemaFeature(entry: featured, client: client,
                                label: catalog?.featuredRecent == true ? "Last played" : "") {
                    HStack(spacing: 18) {
                        if featured.featuredPath != nil || featured.watchPath != nil {
                            control(featuredAction(featured), key: "feature-play", icon: "play.fill", accent: true) {
                                launchOpen(featured, origin: "feature-play", featured: true, resumeImmediately: true)
                            }
                            .disabled(busy)
                        }
                        control("More info", key: "feature-details", icon: "info.circle") {
                            show(featured, origin: "feature-details")
                        }
                        .disabled(busy)
                        .id("feature-details")
                    }
                }
                .padding(.horizontal, 88)
                .id("featured-shelf")
            }
            if libraryView != .watched && libraryView != .watchlist,
               let watching = catalog?.continueWatching, !watching.isEmpty, query.isEmpty, catalogOffset == 0 {
                VStack(alignment: .leading, spacing: 16) {
                    Text("Continue watching").font(.title2.bold()).accessibilityAddTraits(.isHeader)
                        .padding(.horizontal, 88)
                    ScrollView(.horizontal) {
                        LazyHStack(alignment: .top, spacing: 24) {
                            ForEach(watching) { entry in
                                poster(entry, namespace: "continue", wide: true)
                                    .frame(width: 308)
                            }
                        }
                        .padding(.horizontal, 88)
                        .padding(.vertical, 16)
                    }
                    .scrollIndicators(.hidden)
                }
                .focusSection()
                .id("continue-shelf")
            }
            if let catalog {
                VStack(alignment: .leading, spacing: 20) {
                    HStack(spacing: 20) {
                        Text(query.isEmpty ? catalogHeading : "Search results")
                            .font(.title2.bold()).accessibilityAddTraits(.isHeader)
                        Spacer()
                        if kind != .cloud && query.isEmpty {
                            HStack(spacing: 12) {
                                ForEach(LiveLibraryViewFilter.allCases) { filter in
                                    control(
                                        filter.label,
                                        key: "filter-\(filter.rawValue)",
                                        compact: true,
                                        selected: libraryView == filter
                                    ) {
                                        guard libraryView != filter, !busy else { return }
                                        libraryView = filter
                                        self.catalog = nil
                                        catalogOffset = 0
                                        Task { await load(0) }
                                    }
                                    .accessibilityIdentifier("library.filter.\(filter.rawValue)")
                                }
                            }
                        }
                    }
                    if !query.isEmpty {
                        Text(query).foregroundStyle(Color.tvMuted).lineLimit(2)
                    }
                    if catalog.items.isEmpty {
                        Text(
                            !query.isEmpty
                                ? "No titles match your search."
                                : libraryView == .watchlist
                                    ? "No \(kind.label.lowercased()) saved in your watchlist yet."
                                    : "This section is empty."
                        )
                            .foregroundStyle(.secondary)
                            .padding(.vertical, 12)
                    } else if kind == .cloud {
                        LazyVStack(alignment: .leading, spacing: 12) {
                            ForEach(catalog.items) { entry in cloudRow(entry, namespace: "catalog") }
                        }
                        pagination(offset: catalogOffset, next: catalog.nextOffset)
                    } else {
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 205), spacing: 24)],
                                  alignment: .leading, spacing: 28) {
                            ForEach(catalog.items) { entry in
                                poster(entry, namespace: "catalog", wide: false)
                            }
                        }
                        pagination(offset: catalogOffset, next: catalog.nextOffset)
                    }
                }
                // A sparse last shelf still needs enough scroll extent to leave
                // the complete hero above the viewport, just like a long catalog.
                .frame(minHeight: minimumCatalogHeight, alignment: .topLeading)
                .padding(.horizontal, 88)
                .focusSection()
                .id("catalog-shelf")
            }
        }
    }

    @ViewBuilder
    private func titleDetail(_ entry: LiveLibraryEntry) -> some View {
        if kind == .cloud {
            VStack(alignment: .leading, spacing: 20) {
                control("Back to Cloud", key: "details-secondary", icon: "arrow.left", action: leaveTitle)
                Text(entry.title).font(.title.bold()).accessibilityAddTraits(.isHeader)
                if let episodes {
                    if episodes.items.isEmpty { Text("No files available").foregroundStyle(Color.tvMuted) }
                    ForEach(episodes.items) { file in cloudRow(file, namespace: "episode") }
                    pagination(offset: episodeOffset, next: episodes.nextOffset)
                } else if busy {
                    ProgressView("Loading files…")
                }
            }
            .padding(.horizontal, 88)
        } else {
            standardTitleDetail(entry)
        }
    }

    private func cloudRow(_ entry: LiveLibraryEntry, namespace: String) -> some View {
        let key = "\(namespace)-\(entry.id)"
        let focused = focus == key
        return Button {
            if entry.isFolder == true {
                show(entry, origin: key)
            } else {
                launchOpen(entry, origin: key, resumeImmediately: true)
            }
        } label: {
            HStack(spacing: 18) {
                Image(systemName: entry.isFolder == true ? "folder" : "film")
                    .frame(width: 44)
                VStack(alignment: .leading, spacing: 6) {
                    Text(entry.title).font(.callout.weight(.semibold)).lineLimit(2)
                    Text(entry.note).font(.caption)
                }
                Spacer(minLength: 0)
            }
            .padding(16)
            .foregroundStyle(focused ? Color.tvFocus : Color.tvText)
        }
        .buttonStyle(TVLibraryTileStyle(focused: focused))
        .focusEffectDisabled()
        .focused($focus, equals: key)
        .id(key)
        .accessibilityIdentifier(key)
        .disabled(busy || (entry.isFolder != true && entry.watchPath == nil))
    }

    private var catalogHeading: String {
        switch libraryView {
        case .collection: "All \(kind.label)"
        case .watching: "Watching \(kind.label)"
        case .watched: "Watched \(kind.label)"
        case .watchlist: "Watchlist \(kind.label)"
        }
    }

    private func standardTitleDetail(_ entry: LiveLibraryEntry) -> some View {
        VStack(alignment: .leading, spacing: 30) {
            TVCinemaFeature(entry: entry, client: client, label: kind.label) {
                VStack(alignment: .leading, spacing: 16) {
                    let meta = detailMetadataLine(entry)
                    if !meta.isEmpty {
                        Text(meta.joined(separator: " · "))
                            .font(.callout.weight(.semibold))
                            .foregroundStyle(Color.tvAccent)
                    }
                    if let detailTrackFeedback {
                        Text(detailTrackFeedback)
                            .font(.callout)
                            .foregroundStyle(Color.tvAccent)
                    }
                    VStack(alignment: .leading, spacing: 14) {
                        HStack(spacing: 18) {
                            if let primaryTarget = resolvedHeroPlayTarget(for: entry) {
                                control(heroPlayLabel(for: primaryTarget, fallbackEntry: entry),
                                        key: "detail-play", icon: "play.fill", accent: true) {
                                    launchOpen(primaryTarget.entry, origin: "detail-play",
                                               featured: primaryTarget.featured,
                                               resumeImmediately: true)
                                }
                                .disabled(busy || detailSaving)
                            }
                            if synopsis(for: entry) != nil {
                                control(kind == .movie ? "Movie details" : "About this series", key: "details-secondary", icon: "text.alignleft") {
                                    synopsisOpen = true
                                }
                            } else {
                                control("Back to \(kind.label)", key: "details-secondary", icon: "arrow.left", action: leaveTitle)
                            }
                        }
                        if kind != .cloud && client.selectedLibrary == nil && (entry.mediaIdentifier != nil || kind == .movie) {
                            HStack(spacing: 18) {
                                control(detailSaving ? "Saving…" : "Mark Watched", key: "detail-watched", icon: "checkmark.circle") {
                                    Task { await markTitleWatched(entry) }
                                }
                                .disabled(busy || detailSaving)
                                control("Rate", key: "detail-rate", icon: "star", selected: detailRatingPicker) {
                                    detailRatingPicker.toggle()
                                }
                                .disabled(busy || detailSaving)
                            }
                        }
                    }
                    if detailRatingPicker {
                        let firstHalf: [Double] = [6.0, 7.0, 7.5, 8.0]
                        let secondHalf: [Double] = [8.5, 9.0, 9.5, 10.0]
                        ViewThatFits(in: .horizontal) {
                            HStack(spacing: 12) {
                                ForEach(firstHalf + secondHalf, id: \.self) { ratingValue in
                                    let text = ratingValue == floor(ratingValue) ? String(Int(ratingValue)) : String(format: "%.1f", ratingValue)
                                    control("\(text)/10", key: "detail-rate-\(text)", compact: true) {
                                        Task { await rateLibraryEntry(entry, score: ratingValue) }
                                    }
                                    .disabled(detailSaving)
                                }
                            }
                            VStack(alignment: .leading, spacing: 10) {
                                HStack(spacing: 12) {
                                    ForEach(firstHalf, id: \.self) { ratingValue in
                                        let text = ratingValue == floor(ratingValue) ? String(Int(ratingValue)) : String(format: "%.1f", ratingValue)
                                        control("\(text)/10", key: "detail-rate-\(text)", compact: true) {
                                            Task { await rateLibraryEntry(entry, score: ratingValue) }
                                        }
                                        .disabled(detailSaving)
                                    }
                                }
                                HStack(spacing: 12) {
                                    ForEach(secondHalf, id: \.self) { ratingValue in
                                        let text = ratingValue == floor(ratingValue) ? String(Int(ratingValue)) : String(format: "%.1f", ratingValue)
                                        control("\(text)/10", key: "detail-rate-\(text)", compact: true) {
                                            Task { await rateLibraryEntry(entry, score: ratingValue) }
                                        }
                                        .disabled(detailSaving)
                                    }
                                }
                            }
                        }
                    }
                }
            }
            if kind != .movie, episodes != nil { episodeGrid.id("episode-grid") }
        }
        .padding(.horizontal, 88)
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
                parts.append("\(count) Season\(count == 1 ? "" : "s")")
            }
        }
        if let status = entry.watchStatus, !status.isEmpty, status != "unwatched", status != "unknown" {
            parts.append(status.capitalized)
        }
        if let rating = entry.rating {
            parts.append(String(format: "%.1f / 10", rating))
        }
        if let genres = entry.genres, !genres.isEmpty {
            parts.append(genres.prefix(3).joined(separator: ", "))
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
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 20) {
                Text("Episodes").font(.title2.bold()).accessibilityAddTraits(.isHeader)
                Spacer()
                if kind == .tv && !availableSeasons.isEmpty {
                    control(seasonButtonLabel, key: "season-picker", icon: "chevron.down", compact: true) {
                        showSeasonPicker = true
                    }
                    .accessibilityIdentifier("library.season-picker")
                    .disabled(busy)
                }
            }
            if episodes?.hasUncheckedEpisodes == true {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Some episodes have not been checked yet.")
                        .font(.callout).foregroundStyle(Color.tvWarning)
                    control(checkingEpisodes ? "Checking…" : "Check again", key: "episode-recheck", icon: "arrow.clockwise", compact: true) {
                        Task { await recheckEpisodes() }
                    }
                    .accessibilityHint("Check the current episode page for available files")
                    .accessibilityIdentifier("library.episode-recheck")
                }
                .padding(.vertical, 12)
            }
            if let episodes, !episodes.items.isEmpty {
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 26, alignment: .topLeading),
                                            count: 4), alignment: .leading, spacing: 30) {
                    ForEach(episodes.items) { episode in episodeCard(episode) }
                }
                pagination(offset: episodeOffset, next: episodes.nextOffset)
            } else if !busy {
                Text(episodes?.hasUncheckedEpisodes == true ? "Episode availability is still being checked." : "No episodes are ready to play.")
                    .foregroundStyle(Color.tvMuted)
            }
        }
        .focusSection()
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

    private func scrollToShelf(_ id: String, using scroll: ScrollViewProxy) {
        withAnimation(reduceMotion ? nil : TVMotion.shelfScroll) {
            scroll.scrollTo(id, anchor: .top)
        }
    }

    private func isNavigationFocus(_ key: String) -> Bool {
        LiveLibraryKind.allCases.contains { $0.id == key } ||
            ["home", "for-you", "watchlist", "demo-connect", "search", "account-tools"].contains(key)
    }

    private func control(_ label: String, key: String, icon: String? = nil, accent: Bool = false,
                         compact: Bool = false, selected: Bool = false,
                         action: @escaping () -> Void) -> some View {
        Button(action: action) {
            if let icon { Label(label, systemImage: icon) }
            else { Text(label) }
        }
        .buttonStyle(TVActionStyle(focused: focus == key, tint: accent ? .tvAccent : .tvText,
                                   compact: compact, selected: selected))
        .fixedSize(horizontal: true, vertical: false)
        .focusEffectDisabled()
        .focused($focus, equals: key)
        .accessibilityLabel(label)
    }

    private func shelfAnchor(for key: String?) -> String? {
        guard let key else { return nil }
        if key.hasPrefix("feature-") { return "featured-shelf" }
        if key.hasPrefix("continue-") { return "continue-shelf" }
        if key.hasPrefix("catalog-") || key == "previous" || key == "next" { return "catalog-shelf" }
        return nil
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
                lastCatalogFocusKey = key
                catalogPresentation = CatalogPresentation(
                    mode: .watchlist,
                    initialSelected: catalogCard(from: entry)
                )
            } else {
                show(entry, origin: key, initialSeason: namespace == "continue" ? Self.seasonNumber(from: entry.note) : nil)
            }
        } label: {
            VStack(alignment: .leading, spacing: 8) {
                TVLibraryArtwork(entry: entry, client: client, banner: wide)
                    .aspectRatio(wide ? 16.0 / 9 : 2.0 / 3, contentMode: .fit)
                    .clipShape(.rect(cornerRadius: 10))
                    .overlay {
                        RoundedRectangle(cornerRadius: 10)
                            .strokeBorder(focused ? Color.tvFocus : Color.tvKeyline, lineWidth: focused ? 4 : 1)
                    }
                Text(entry.title).font(.callout.weight(.semibold)).lineLimit(2, reservesSpace: true)
                    .foregroundStyle(focused ? Color.tvFocus : Color.tvText)
                Text(entry.note).font(.caption).foregroundStyle(focused ? Color.tvText : Color.tvMuted).lineLimit(1)
                if wide, let progress = entry.progress, (0...1).contains(progress) {
                    ProgressView(value: progress).tint(Color.tvFocus)
                        .accessibilityLabel("Watched")
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .buttonStyle(TVLibraryTileStyle(focused: focused, longPress: {
            guard !busy else { return }
            openDetails(entry, key: key, namespace: namespace)
        }))
        .focusEffectDisabled()
        .focused($focus, equals: key)
        .zIndex(focused ? 1 : 0)
        .accessibilityIdentifier(key)
        .id(key)
        .accessibilityLabel(entry.title)
        .accessibilityHint(entry.note)
        .accessibilityAction(named: "Details") {
            guard !busy else { return }
            openDetails(entry, key: key, namespace: namespace)
        }
        .disabled(busy)
    }

    private func episodeCard(_ entry: LiveLibraryEntry) -> some View {
        let key = "episode-\(entry.id)"
        let focused = focus == key
        let status = entry.watched == true ? "Watched" : entry.progress != nil ? "In progress" : nil
        return Button {
            if suppressEpisodePlay == key {
                suppressEpisodePlay = nil
                return
            }
            launchOpen(entry, origin: key, resumeImmediately: true)
        } label: {
            VStack(alignment: .leading, spacing: 10) {
                TVArtworkPlaceholder(compact: true)
                    .aspectRatio(16.0 / 9, contentMode: .fit)
                    .overlay {
                        TVLibraryArtwork(entry: entry, client: client, banner: true, showsPlaceholder: false)
                    }
                    .overlay(alignment: .bottomTrailing) {
                        if let status {
                            Text(status)
                                .font(.caption2.weight(.semibold))
                                .padding(.horizontal, 12)
                                .padding(.vertical, 6)
                                .background(.black.opacity(0.84), in: .rect(cornerRadius: 6))
                                .padding(10)
                        }
                    }
                    .clipShape(.rect(cornerRadius: 10))
                    .overlay {
                        RoundedRectangle(cornerRadius: 10)
                            .strokeBorder(focused ? Color.tvFocus : Color.tvKeyline,
                                          lineWidth: focused ? 5 : 1)
                    }
                if entry.note != entry.title {
                    Text(entry.note).font(.caption.monospacedDigit()).foregroundStyle(Color.tvMuted)
                }
                Text(entry.episodeDisplayTitle).font(.callout.weight(.semibold)).lineLimit(2, reservesSpace: true)
                    .foregroundStyle(Color.tvText)
                if let runtime = entry.durationLabel {
                    Text(runtime).font(.caption.monospacedDigit()).foregroundStyle(Color.tvMuted)
                }
                if let summary = entry.summary, !summary.isEmpty {
                    Text(summary).font(.caption).foregroundStyle(Color.tvMuted).lineLimit(2, reservesSpace: true)
                }
                if let progress = entry.progress, entry.watched != true, (0...1).contains(progress) {
                    ProgressView(value: progress).tint(Color.tvFocus)
                        .accessibilityLabel("Episode progress")
                }
                if let availability = entry.unavailableLabel {
                    Text(availability).font(.caption)
                        .foregroundStyle(entry.availabilityPending ? Color.tvWarning : Color.tvMuted)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(10)
            .background(focused ? Color.tvFocusSurface : Color.tvSurface, in: .rect(cornerRadius: 14))
            .overlay {
                RoundedRectangle(cornerRadius: 14)
                    .strokeBorder(focused ? Color.tvFocusBorder : Color.tvKeyline, lineWidth: focused ? 3 : 1)
                    .allowsHitTesting(false)
            }
        }
        .buttonStyle(TVLibraryTileStyle(focused: focused, longPress: {
            guard !busy, entry.watchPath != nil else { return }
            openDetails(entry, key: key, namespace: "episode")
        }))
        .focusEffectDisabled()
        .focused($focus, equals: key)
        .zIndex(focused ? 1 : 0)
        .accessibilityIdentifier(key)
        .accessibilityLabel([entry.note, entry.episodeDisplayTitle, entry.durationLabel, status, entry.unavailableLabel, entry.summary]
            .compactMap { $0 }.joined(separator: ", "))
        .accessibilityAction(named: "Episode details") {
            guard !busy, entry.watchPath != nil else { return }
            openDetails(entry, key: key, namespace: "episode")
        }
        .disabled(busy || entry.watchPath == nil)
    }

    private func pagination(offset: Int, next: Int?) -> some View {
        HStack(spacing: 16) {
            if offset > 0 {
                control("Previous page", key: "previous", icon: "chevron.left") {
                    Task { await load(offset - 30) }
                }
            }
            if let next {
                control("Next page", key: "next", icon: "chevron.right") {
                    Task { await load(next) }
                }
            }
        }
        .disabled(busy)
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
        guard !busy else { return }
        searchOpen = false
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
            if !expired { focus = "search" }
        }
    }

    private func goHome() {
        guard !showingHome else { return }
        openedFromHome = false
        homeReturnFocus = nil
        showSeasonPicker = false
        selectedSeason = nil
        returnFocus = nil
        catalogReturnFocus = nil
        title = nil
        episodes = nil
        error = nil
        focus = "home-entry"
        homeOpen = true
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
            kind = card.domain
            launchOpen(card.entry, origin: key, resumeImmediately: true)
        } else if card.id.hasPrefix("watchlist-") {
            catalogSearchQuery = card.title
            lastCatalogFocusKey = key
            catalogPresentation = CatalogPresentation(mode: .search(card.title))
        } else {
            openDetails(card.entry, key: key, namespace: "home")
        }
    }

    private func changeCategory(_ tab: LiveLibraryKind) {
        guard !busy else { return }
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
            await refresh(preservingContents: false)
        } catch FixtureConnectionError.unauthorized {
            closeEpisodeDetails()
            linkExpired()
        } catch {
            closeEpisodeDetails()
            self.error = "Couldn’t mark this title as watched."
        }
    }

    private func hideContinueFromLibrary(_ entry: LiveLibraryEntry) async {
        guard !detailsActionBusy else { return }
        detailsActionBusy = true
        defer { detailsActionBusy = false }
        do {
            try await client.hideContinueWatching(domain: kind.rawValue, cardID: entry.id)
            closeEpisodeDetails()
            onShelfMutated?()
            await refresh(preservingContents: false)
        } catch FixtureConnectionError.unauthorized {
            closeEpisodeDetails()
            linkExpired()
        } catch {
            closeEpisodeDetails()
            self.error = "Couldn’t remove this item from Continue Watching."
        }
    }

    private func show(_ entry: LiveLibraryEntry, origin: String, initialSeason: Int? = nil) {
        returnFocus = nil
        catalogReturnFocus = origin
        title = entry
        detailTrackFeedback = nil
        detailRatingPicker = false
        episodes = nil
        episodeOffset = 0
        selectedSeason = initialSeason
        focus = entry.featuredPath != nil || entry.watchPath != nil ? "detail-play" : "details-secondary"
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
            detailTrackFeedback = result.detail
            onShelfMutated?()
            focus = "details-secondary"
        } catch FixtureConnectionError.unauthorized {
            linkExpired()
        } catch {
            detailTrackFeedback = "Could not save tracking update."
        }
    }

    /// A rating leaves the watch status and progress as they are.
    private func rateLibraryEntry(_ entry: LiveLibraryEntry, score: Double) async {
        guard !detailSaving else { return }
        detailSaving = true
        detailRatingPicker = false
        defer { detailSaving = false }
        do {
            switch try await client.rate(entry, kind: kind, score: score) {
            case .saved(let result):
                detailTrackFeedback = result.detail
                onShelfMutated?()
            case .refused(let reason):
                detailTrackFeedback = reason
            }
            focus = "details-secondary"
        } catch FixtureConnectionError.unauthorized {
            linkExpired()
        } catch {
            detailTrackFeedback = "Could not save your rating."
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
            focus = homeKey ?? "home-entry"
            return
        }
        returnFocus = catalogReturnFocus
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
        work += 1
        busy = false
        openingVideo = false
    }

    /// Back from a title page, also while the server has not answered yet.
    private func leaveTitle() {
        abandonWork()
        back()
    }

    private func followTopShelf() async {
        guard isPresented, !expired, !busy, let destination = topShelfDestination else { return }
        topShelfDestination = nil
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
                if !expired, focus == nil { focus = previousFocus ?? kind.id }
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
                episodes = resolvedPage
                episodeOffset = offset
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
            self.error = "Couldn’t load this section. Select a category or Refresh to try again."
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
        guard !busy else { return nil }
        openTask?.cancel()
        let task = Task {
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
        error = nil
        defer {
            if current == work {
                busy = false
                openingVideo = false
                openTask = nil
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
        guard !busy else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            try await client.unlink()
            disconnect()
        } catch is CancellationError {
            return
        } catch {
            self.error = "Couldn’t disconnect this TV. Try again or remove it from Devices in Omakase Plus."
            if accountPage == .settings { settingsFocus = .cancel }
            else { focus = "account-tools" }
        }
    }

    private func linkExpired() {
        TVTopShelfLibrary.invalidate()
        expired = true
        catalog = nil
        episodes = nil
        error = "This TV’s connection expired. Link it again to continue."
        focus = "account-tools"
    }
}
