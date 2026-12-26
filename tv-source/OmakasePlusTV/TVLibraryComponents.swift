import QualificationCore
import SwiftUI
import UIKit

struct LibrarySearchPrompt: View {
    @Environment(\.isFocused) private var isFocused
    let text: String

    var body: some View {
        Text(text.isEmpty ? "Search movies, TV shows and anime" : text)
            .font(.callout)
            .foregroundStyle(text.isEmpty && !isFocused ? Color.tvMuted : Color.tvText)
            .lineLimit(1)
            .padding(.horizontal, 24)
            .frame(maxWidth: .infinity, minHeight: 70, alignment: .leading)
            .background(Color.tvSurface, in: .rect(cornerRadius: 10))
            .overlay {
                RoundedRectangle(cornerRadius: 10)
                    .strokeBorder(isFocused ? Color.tvFocus : Color.tvKeyline,
                                  lineWidth: isFocused ? 3 : 2)
            }
    }
}

struct TVSystemKeyboard: UIViewRepresentable {
    @Binding var text: String
    let requested: Bool
    let prompt: String
    var keyboard: UIKeyboardType = .default
    var returnKey: UIReturnKeyType = .done
    let submit: () -> Void

    func makeUIView(context: Context) -> Field {
        let field = Field()
        field.clipsToBounds = true
        field.placeholder = prompt
        field.keyboardType = keyboard
        field.returnKeyType = returnKey
        if keyboard == .URL {
            field.autocapitalizationType = .none
            field.autocorrectionType = .no
        }
        field.delegate = context.coordinator
        field.addTarget(context.coordinator, action: #selector(Coordinator.editingChanged), for: .editingChanged)
        return field
    }

    func updateUIView(_ field: Field, context: Context) {
        let shouldOpen = context.coordinator.input.requested != requested
        context.coordinator.input = self
        if field.text != text, field.markedTextRange == nil { field.text = text }
        if shouldOpen {
            Task { @MainActor [weak field] in _ = field?.becomeFirstResponder() }
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator(input: self) }

    final class Field: UITextField {
        // The SwiftUI button owns remote focus. The field presents the system keyboard.
        override var canBecomeFocused: Bool { false }
    }

    @MainActor
    final class Coordinator: NSObject, UITextFieldDelegate {
        var input: TVSystemKeyboard

        init(input: TVSystemKeyboard) { self.input = input }

        @objc func editingChanged(_ field: UITextField) { input.text = field.text ?? "" }

        func textFieldShouldReturn(_ textField: UITextField) -> Bool {
            editingChanged(textField)
            textField.resignFirstResponder()
            input.submit()
            return false
        }
    }
}

@MainActor
struct TVCinemaFeature<Actions: View>: View {
    let entry: LiveLibraryEntry
    let client: LiveLibraryClient
    var label: String = ""
    @ViewBuilder let actions: () -> Actions
    @ScaledMetric(relativeTo: .largeTitle) private var artworkTitleSize: CGFloat = 56
    @ScaledMetric(relativeTo: .largeTitle) private var compactTitleSize: CGFloat = 44

    private var hasArtworkReference: Bool {
        entry.artworkID != nil || entry.episodeArtwork != nil ||
        entry.posterURL != nil || entry.backdropURL != nil
    }

    var body: some View {
        ZStack(alignment: .leading) {
            Color.tvSurface
            if hasArtworkReference {
                GeometryReader { geometry in
                    TVArtworkPlaceholder(compact: true)
                        .overlay {
                            TVLibraryArtwork(entry: entry, client: client, banner: true, showsPlaceholder: false,
                                             large: true)
                        }
                        .frame(width: geometry.size.width * 0.76, height: geometry.size.height)
                        .frame(maxWidth: .infinity, alignment: .trailing)
                }
                LinearGradient(stops: [
                    .init(color: .tvBackground, location: 0.22),
                    .init(color: .tvBackground.opacity(0.74), location: 0.49),
                    .init(color: .clear, location: 0.87),
                ], startPoint: .leading, endPoint: .trailing)
                LinearGradient(colors: [.clear, .black.opacity(0.46)], startPoint: .center, endPoint: .bottom)
            } else {
                TVArtworkPlaceholder(showsGlow: false)
                    .frame(width: 300)
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    .padding(.trailing, 44)
            }
            VStack(alignment: .leading, spacing: hasArtworkReference ? 16 : 12) {
                VStack(alignment: .leading, spacing: hasArtworkReference ? 16 : 12) {
                    Text(label.isEmpty ? "FROM YOUR LIBRARY" : label.uppercased())
                        .font(.headline.weight(.semibold)).tracking(4).foregroundStyle(Color.tvFocus)
                    Text(entry.title).font(.system(size: hasArtworkReference ? artworkTitleSize : compactTitleSize, weight: .bold)).lineLimit(2)
                        .accessibilityAddTraits(.isHeader)
                    if !entry.note.isEmpty {
                        Text(entry.note).font(.callout).foregroundStyle(Color.tvMuted)
                    }
                    if let summary = entry.summary, !summary.isEmpty {
                        Text(summary).font(.callout).foregroundStyle(Color.tvMuted).lineLimit(3)
                    }
                }
                .frame(maxWidth: 780, alignment: .leading)
                actions()
                    .padding(.top, 4)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(hasArtworkReference ? 44 : 28)
        }
        .frame(minHeight: hasArtworkReference ? 390 : 280)
        .clipShape(.rect(cornerRadius: 16))
        .focusSection()
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("library.feature")
    }
}

@MainActor
struct TVLibraryArtwork: View {
    let entry: LiveLibraryEntry
    let client: LiveLibraryClient
    var banner: Bool = false
    var showsPlaceholder = true
    /// True for a banner drawn across most of the screen.
    var large = false
    @State private var image: UIImage?
    @State private var portraitFallback = false

    init(entry: LiveLibraryEntry, client: LiveLibraryClient, banner: Bool = false, showsPlaceholder: Bool = true,
         large: Bool = false) {
        self.entry = entry
        self.client = client
        self.banner = banner
        self.showsPlaceholder = showsPlaceholder
        self.large = large
        self._image = State(initialValue: TVArtworkCache.shared.cached(
            for: Self.cacheKey(entry, banner: banner, large: large)))
    }

    private static func cacheKey(_ entry: LiveLibraryEntry, banner: Bool, large: Bool) -> String {
        let shape = banner ? (large ? "banner-large" : "banner") : "poster"
        return "lib:\(entry.id):\(entry.episodeArtwork ?? ""):\(entry.artworkID ?? ""):\(shape)"
    }

    var body: some View {
        (showsPlaceholder || image != nil ? Color.tvSurface : Color.clear)
            .overlay {
                GeometryReader { geometry in
                    if let image {
                        Image(uiImage: image).resizable().interpolation(.high)
                            .aspectRatio(contentMode: portraitFallback ? .fit : .fill)
                            .frame(width: geometry.size.width, height: geometry.size.height)
                            .clipped()
                    } else if showsPlaceholder && (!banner || entry.episodeArtwork != nil) {
                        VStack(spacing: 10) {
                            Image(systemName: "film.stack").font(.system(size: 45, weight: .light))
                            Text(entry.episodeArtwork == nil ? entry.title : "Image unavailable")
                                .font(.caption).lineLimit(2)
                        }
                        .multilineTextAlignment(.center)
                        .foregroundStyle(Color.tvMuted)
                        .padding(20)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                }
            }
            .accessibilityHidden(true)
            .task(id: [entry.id, entry.episodeArtwork, entry.artworkID, entry.posterURL?.absoluteString,
                       entry.backdropURL?.absoluteString, banner ? "banner" : "poster"]) {
                let primaryKey = Self.cacheKey(entry, banner: banner, large: large)
                if let cached = TVArtworkCache.shared.cached(for: primaryKey) {
                    portraitFallback = false
                    if image !== cached { image = cached }
                    return
                }
                image = nil
                portraitFallback = false
                if let data = try? await client.artwork(entry, banner: banner),
                   !Task.isCancelled,
                   let decoded = await TVArtworkCache.shared.decodeAndStore(
                    data, key: primaryKey, maxPixelSize: banner ? (large ? 1920 : 960) : 640
                   ),
                   !Task.isCancelled {
                    image = decoded
                    return
                }
                if banner, entry.episodeArtwork == nil, image == nil, !Task.isCancelled {
                    let fallbackKey = "lib:\(entry.id)::\(entry.artworkID ?? ""):poster"
                    if let cachedFallback = TVArtworkCache.shared.cached(for: fallbackKey) {
                        portraitFallback = true
                        image = cachedFallback
                        return
                    }
                    if let data = try? await client.artwork(entry, banner: false),
                       !Task.isCancelled,
                       let decoded = await TVArtworkCache.shared.decodeAndStore(
                        data, key: fallbackKey, maxPixelSize: 640
                       ),
                       !Task.isCancelled {
                        portraitFallback = true
                        image = decoded
                    }
                }
            }
    }
}

struct EpisodeDetailsOverlay: View {
    let entry: LiveLibraryEntry
    let details: LiveLibraryDetails?
    let loading: Bool
    let client: LiveLibraryClient
    let canPlay: Bool
    var actionBusy: Bool = false
    var showSeriesLabel: String? = nil
    var showSeries: (() -> Void)? = nil
    var markWatched: (() -> Void)? = nil
    var removeContinue: (() -> Void)? = nil
    let play: () -> Void
    let close: () -> Void
    @FocusState private var focus: Action?
    @Namespace private var detailsScope
    @Environment(\.resetFocus) private var resetFocus

    private enum Action: Hashable { case play, series, watched, remove, close }
    private var title: String { details?.title ?? entry.title }
    private var subtitle: String {
        if let episodeTitle = details?.episodeTitle, !episodeTitle.isEmpty {
            return details?.note.isEmpty == false ? "\(details?.note ?? "")  \(episodeTitle)" : episodeTitle
        }
        return details?.note.isEmpty == false ? (details?.note ?? "") : entry.note
    }
    private var summary: String? {
        for value in [details?.summary, entry.summary] {
            if let value, !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return value }
        }
        return nil
    }
    private var isEpisode: Bool { details?.episodeNumber != nil || entry.note.contains("Episode") }
    private var summaryHeight: CGFloat {
        let count = summary?.count ?? 0
        if count > 380 { return 180 }
        if count > 180 { return 120 }
        return 62
    }

    var body: some View {
        ZStack {
            Rectangle()
                .fill(.ultraThinMaterial)
                .overlay(Color.black.opacity(0.55))
                .ignoresSafeArea()
            VStack(alignment: .leading, spacing: 0) {
                ZStack {
                    if let path = details?.artwork {
                        DetailsArtwork(path: path, client: client, entry: entry)
                    } else {
                        TVLibraryArtwork(entry: entry, client: client, banner: true)
                    }
                    if loading {
                        ProgressView().tint(.white)
                    }
                }
                .frame(height: 180)
                .clipped()
                .overlay(alignment: .bottomLeading) {
                    LinearGradient(colors: [.clear, .black.opacity(0.75)],
                                   startPoint: .center, endPoint: .bottom)
                }
                VStack(alignment: .leading, spacing: 14) {
                    Text(isEpisode ? "Episode details" : "Details")
                        .font(.caption.weight(.semibold)).tracking(2)
                        .foregroundStyle(Color.tvMuted)
                    Text(title).font(.title.bold()).lineLimit(2)
                    if !subtitle.isEmpty {
                        Text(subtitle)
                            .font(.title3.weight(.semibold)).foregroundStyle(Color.tvFocus)
                            .lineLimit(2)
                    }
                    if let summary {
                        ScrollView {
                            Text(summary)
                                .font(.callout)
                                .foregroundStyle(Color.tvText)
                                .fixedSize(horizontal: false, vertical: true)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.trailing, 16)
                        }
                        .frame(maxHeight: summaryHeight)
                    } else if loading {
                        ProgressView("Loading episode details…").tint(.white)
                    }
                    HStack(spacing: 18) {
                        if canPlay {
                            Button("Play now", action: play)
                                .buttonStyle(TVActionStyle(focused: focus == .play, tint: .tvFocus))
                                .focusEffectDisabled()
                                .prefersDefaultFocus(in: detailsScope)
                                .focused($focus, equals: .play)
                                .disabled(actionBusy)
                        } else {
                            Text("Playback unavailable")
                                .font(.callout).foregroundStyle(Color.tvMuted)
                        }
                        if let showSeries, let showSeriesLabel {
                            Button(showSeriesLabel, action: showSeries)
                                .buttonStyle(TVActionStyle(focused: focus == .series))
                                .focusEffectDisabled()
                                .focused($focus, equals: .series)
                                .disabled(actionBusy)
                        }
                        Button("Close", action: close)
                            .buttonStyle(TVActionStyle(focused: focus == .close))
                            .focusEffectDisabled()
                            .focused($focus, equals: .close)
                    }
                    .focusSection()
                    .padding(.top, 6)
                    if markWatched != nil || removeContinue != nil {
                        HStack(spacing: 18) {
                            if let markWatched {
                                Button(actionBusy ? "Saving…" : "Mark as Watched", action: markWatched)
                                    .buttonStyle(TVActionStyle(focused: focus == .watched, tint: .tvAccent, compact: true))
                                    .focusEffectDisabled()
                                    .focused($focus, equals: .watched)
                                    .disabled(actionBusy)
                            }
                            if let removeContinue {
                                Button("Remove from Continue Watching", role: .destructive, action: removeContinue)
                                    .buttonStyle(TVActionStyle(focused: focus == .remove, tint: .red, compact: true))
                                    .focusEffectDisabled()
                                    .focused($focus, equals: .remove)
                                    .disabled(actionBusy)
                            }
                        }
                        .focusSection()
                    }
                }
                .padding(26)
            }
            .frame(width: 920, alignment: .leading)
            .background(Color.tvSurface)
            .clipShape(.rect(cornerRadius: 22))
            .overlay {
                RoundedRectangle(cornerRadius: 22).strokeBorder(Color.tvKeyline, lineWidth: 1)
            }
            .shadow(color: .black.opacity(0.55), radius: 40, y: 24)
        }
        .focusScope(detailsScope)
        .defaultFocus($focus, .play)
        .task {
            await Task.yield()
            resetFocus(in: detailsScope)
            focus = .play
        }
        .accessibilityAddTraits(.isModal)
    }
}

struct DetailsArtwork: View {
    let path: String
    let client: LiveLibraryClient
    let entry: LiveLibraryEntry
    @State private var image: UIImage?
    @State private var failed = false

    var body: some View {
        Group {
            if let image {
                Color.tvSurface.overlay {
                    Image(uiImage: image).resizable().interpolation(.high)
                        .aspectRatio(contentMode: .fill)
                }
            } else if failed {
                TVLibraryArtwork(entry: entry, client: client, banner: true)
            } else {
                Color.tvSurface.overlay { ProgressView().tint(.white) }
            }
        }
        .task(id: path) {
            failed = false
            let key = "details:\(path)"
            if let cached = TVArtworkCache.shared.cached(for: key) {
                image = cached
                return
            }
            if let data = try? await client.detailsArtwork(path: path), !Task.isCancelled {
                image = await TVArtworkCache.shared.decodeAndStore(data, key: key, maxPixelSize: 960)
            }
            failed = image == nil
        }
    }
}

@MainActor
struct TVSeasonPickerOverlay: View {
    let showTitle: String
    let seasons: [LiveSeasonSummary]
    let selectedSeason: Int
    let select: (Int) -> Void
    let close: () -> Void

    @FocusState private var focus: Target?
    @Namespace private var pickerScope
    @Environment(\.resetFocus) private var resetFocus

    private enum Target: Hashable {
        case season(Int)
        case close
    }

    var body: some View {
        ZStack {
            Rectangle()
                .fill(.ultraThinMaterial)
                .overlay(Color.black.opacity(0.62))
                .ignoresSafeArea()
            VStack(alignment: .leading, spacing: 20) {
                HStack {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("SEASONS")
                            .font(.caption.weight(.semibold)).tracking(2)
                            .foregroundStyle(Color.tvAccent)
                        Text(showTitle)
                            .font(.title2.bold())
                            .lineLimit(1)
                    }
                    Spacer()
                    Button("Close", action: close)
                        .buttonStyle(TVActionStyle(focused: focus == .close, compact: true))
                        .focusEffectDisabled()
                        .focused($focus, equals: .close)
                        .accessibilityIdentifier("season-picker.close")
                }
                ScrollView {
                    VStack(spacing: 12) {
                        ForEach(seasons) { season in
                            let isCurrent = season.seasonNumber == selectedSeason
                            let isFocused = focus == .season(season.seasonNumber)
                            Button {
                                select(season.seasonNumber)
                            } label: {
                                HStack(spacing: 16) {
                                    Image(systemName: "checkmark.circle.fill")
                                        .font(.title3)
                                        .foregroundStyle(Color.tvAccent)
                                        .opacity(isCurrent ? 1 : 0)
                                        .accessibilityHidden(true)
                                    VStack(alignment: .leading, spacing: 4) {
                                        Text(season.displayName)
                                            .font(.callout.weight(.semibold))
                                            .foregroundStyle(isFocused ? Color.tvFocus : Color.tvText)
                                        Text(seasonSummaryText(season))
                                            .font(.caption)
                                            .foregroundStyle(season.playableCount == 0 ? Color.tvMuted : Color.tvMuted)
                                    }
                                    Spacer(minLength: 12)
                                }
                                .padding(.horizontal, 20)
                                .padding(.vertical, 16)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            }
                            .buttonStyle(TVLibraryTileStyle(focused: isFocused))
                            .focusEffectDisabled()
                            .focused($focus, equals: .season(season.seasonNumber))
                            .accessibilityIdentifier("season-picker.season-\(season.seasonNumber)")
                            .accessibilityAddTraits(isCurrent ? .isSelected : [])
                        }
                    }
                    .padding(4)
                }
                .frame(maxHeight: 540)
            }
            .padding(34)
            .frame(width: 720, alignment: .leading)
            .background(Color.tvSurface, in: .rect(cornerRadius: 22))
            .overlay {
                RoundedRectangle(cornerRadius: 22).strokeBorder(Color.tvKeyline, lineWidth: 1)
            }
            .shadow(color: .black.opacity(0.55), radius: 40, y: 24)
        }
        .focusScope(pickerScope)
        .defaultFocus($focus, .season(selectedSeason))
        .task {
            await Task.yield()
            resetFocus(in: pickerScope)
            focus = .season(selectedSeason)
        }
        .onExitCommand(perform: close)
        .accessibilityAddTraits(.isModal)
        .accessibilityIdentifier("library.season-picker.overlay")
    }

    private func seasonSummaryText(_ season: LiveSeasonSummary) -> String {
        var parts: [String] = []
        if season.episodeCount > 0 {
            if season.watchedCount > 0 {
                parts.append("\(season.watchedCount) / \(season.episodeCount) watched")
            } else {
                parts.append("\(season.episodeCount) episode\(season.episodeCount == 1 ? "" : "s")")
            }
        }
        if season.playableCount == 0 && season.episodeCount > 0 {
            parts.append("Unavailable")
        } else if season.playableCount > 0 && season.playableCount < season.episodeCount {
            parts.append("\(season.playableCount) ready")
        }
        return parts.isEmpty ? "No episodes" : parts.joined(separator: " · ")
    }
}
