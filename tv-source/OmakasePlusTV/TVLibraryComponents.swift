import QualificationCore
import SwiftUI
import UIKit

struct TVSystemKeyboard: UIViewRepresentable {
    @Binding var text: String
    let requested: Bool
    let prompt: String
    var keyboard: UIKeyboardType = .default
    var returnKey: UIReturnKeyType = .done
    var secure = false
    let submit: () -> Void

    func makeUIView(context: Context) -> Field {
        let field = Field()
        field.clipsToBounds = true
        field.placeholder = prompt
        field.keyboardType = keyboard
        field.returnKeyType = returnKey
        field.isSecureTextEntry = secure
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
struct TVLibraryArtwork: View {
    let entry: LiveLibraryEntry
    let client: LiveLibraryClient
    var banner = false
    var showsPlaceholder = true
    @State private var image: UIImage?

    init(entry: LiveLibraryEntry, client: LiveLibraryClient, banner: Bool = false, showsPlaceholder: Bool = true) {
        self.entry = entry
        self.client = client
        self.banner = banner
        self.showsPlaceholder = showsPlaceholder
        self._image = State(initialValue: TVArtworkCache.shared.cached(for: Self.cacheKey(entry, banner: banner)))
    }

    private static func cacheKey(_ entry: LiveLibraryEntry, banner: Bool) -> String {
        "lib:\(entry.id):\(entry.episodeArtwork ?? ""):\(entry.artworkID ?? ""):\(banner ? "banner" : "poster")"
    }

    var body: some View {
        ZStack {
            if showsPlaceholder && image == nil { TVArtworkPlaceholder(compact: true) }
            if let image { TVCardPicture(image: image) }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .accessibilityHidden(true)
        .task(id: [entry.id, entry.episodeArtwork, entry.artworkID, entry.posterURL?.absoluteString,
                   entry.backdropURL?.absoluteString, banner ? "banner" : "poster"]) {
            let key = Self.cacheKey(entry, banner: banner)
            if let cached = TVArtworkCache.shared.cached(for: key) {
                if image !== cached { image = cached }
                return
            }
            image = nil
            let entry = entry, client = client, banner = banner
            if let loaded = await TVArtworkCache.shared.load(key: key, maxPixelSize: banner ? 960 : 640, fetch: {
                try await client.artwork(entry, banner: banner)
            }) {
                if !Task.isCancelled { image = loaded }
                return
            }
            // An episode without its own still keeps the quiet placeholder.
            guard banner, entry.episodeArtwork == nil, !Task.isCancelled else { return }
            let fallback = await TVArtworkCache.shared.load(
                key: "lib:\(entry.id)::\(entry.artworkID ?? ""):poster", maxPixelSize: 640, fetch: {
                    try await client.artwork(entry, banner: false)
                })
            if !Task.isCancelled { image = fallback }
        }
    }
}

/// What a long press on a title or an episode shows: what it is, and what can be done with it.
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
    private var facts: String {
        tvFacts([LiveServerWords.note(details?.note.isEmpty == false ? details?.note ?? "" : entry.note), details?.episodeTitle])
    }
    private var summary: String? {
        for value in [details?.summary, entry.summary] {
            if let value, !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return value }
        }
        return nil
    }
    private var first: Action { canPlay ? .play : showSeries != nil ? .series : .close }

    var body: some View {
        TVPanel(width: 920) {
            HStack(alignment: .center, spacing: 32) {
                Group {
                    if let path = details?.artwork {
                        DetailsArtwork(path: path, client: client, entry: entry)
                    } else {
                        TVLibraryArtwork(entry: entry, client: client, banner: true)
                    }
                }
                .frame(width: 340, height: 191)
                .clipShape(.rect(cornerRadius: 14))
                VStack(alignment: .leading, spacing: 10) {
                    Text(title).font(.title3.bold()).lineLimit(2)
                        .accessibilityAddTraits(.isHeader)
                    if !facts.isEmpty {
                        Text(facts).font(.body).foregroundStyle(Color.tvMuted).lineLimit(2)
                    }
                }
            }
            if let summary {
                Text(summary).font(.body).foregroundStyle(Color.tvMuted).lineSpacing(4).lineLimit(5)
                    .frame(maxWidth: .infinity, alignment: .leading)
            } else if loading {
                ProgressView().frame(maxWidth: .infinity)
            }
            if !canPlay {
                Text("This one can’t be played right now.").font(.body).foregroundStyle(Color.tvWarning)
            }
            VStack(spacing: 4) {
                if canPlay {
                    row("Play now", symbol: "play.fill", key: .play, run: play).disabled(actionBusy)
                }
                if let showSeries, let showSeriesLabel {
                    row(showSeriesLabel, symbol: "list.bullet", key: .series, run: showSeries).disabled(actionBusy)
                }
                if let markWatched {
                    row(actionBusy ? "Saving…" : "Mark as Watched", symbol: "checkmark.circle", key: .watched,
                        run: markWatched).disabled(actionBusy)
                }
                if let removeContinue {
                    row("Remove from Continue Watching", symbol: "minus.circle", key: .remove, destructive: true,
                        run: removeContinue).disabled(actionBusy)
                }
                row("Close", symbol: "xmark", key: .close, run: close)
            }
            .focusSection()
        }
        .focusScope(detailsScope)
        .defaultFocus($focus, first)
        .task {
            await Task.yield()
            resetFocus(in: detailsScope)
            focus = first
        }
        .accessibilityAddTraits(.isModal)
    }

    private func row(_ label: String, symbol: String, key: Action, destructive: Bool = false,
                     run: @escaping () -> Void) -> some View {
        Button(action: run) { TVRowLabel(title: label, symbol: symbol) }
            .buttonStyle(TVRowStyle(focused: focus == key, destructive: destructive, last: key == .close))
            .focused($focus, equals: key)
            .accessibilityLabel(label)
    }
}

struct DetailsArtwork: View {
    let path: String
    let client: LiveLibraryClient
    let entry: LiveLibraryEntry
    @State private var image: UIImage?
    @State private var failed = false

    var body: some View {
        ZStack {
            if let image {
                TVCardPicture(image: image)
            } else if failed {
                TVLibraryArtwork(entry: entry, client: client, banner: true)
            } else {
                TVArtworkPlaceholder(compact: true)
            }
        }
        .task(id: path) {
            failed = false
            let path = path, client = client
            image = await TVArtworkCache.shared.load(key: "details:\(path)", maxPixelSize: 960) {
                try await client.detailsArtwork(path: path)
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
        TVPanel {
            Text(showTitle).font(.title3.bold()).lineLimit(1)
                .accessibilityAddTraits(.isHeader)
                .padding(.horizontal, 28)
            ScrollView {
                VStack(spacing: 4) {
                    ForEach(seasons) { season in
                        let current = season.seasonNumber == selectedSeason
                        Button { select(season.seasonNumber) } label: {
                            TVRowLabel(title: season.displayName, value: seasonSummaryText(season), checked: current)
                        }
                        .buttonStyle(TVRowStyle(focused: focus == .season(season.seasonNumber),
                                                last: season.id == seasons.last?.id))
                        .focused($focus, equals: .season(season.seasonNumber))
                        .accessibilityIdentifier("season-picker.season-\(season.seasonNumber)")
                        .accessibilityAddTraits(current ? .isSelected : [])
                    }
                }
                .padding(.vertical, 8)
            }
            .scrollIndicators(.hidden)
            .frame(maxHeight: min(560, CGFloat(seasons.count) * 86 + 16))
            .focusSection()
            Button(action: close) { TVRowLabel(title: "Close", symbol: "xmark") }
                .buttonStyle(TVRowStyle(focused: focus == .close, last: true))
                .focused($focus, equals: .close)
                .accessibilityLabel("Close")
                .accessibilityIdentifier("season-picker.close")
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
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("library.season-picker.overlay")
    }

    private func seasonSummaryText(_ season: LiveSeasonSummary) -> String {
        guard season.episodeCount > 0 else { return season.playableCount > 0 ? "" : "No episodes" }
        if season.playableCount == 0 { return "Unavailable" }
        if season.watchedCount > 0 { return "\(season.watchedCount) of \(season.episodeCount) watched" }
        return "\(season.episodeCount) episode\(season.episodeCount == 1 ? "" : "s")"
    }
}

/// Your own rating, in half steps from 10 down to 1.
@MainActor
struct TVRatingPanel: View {
    let title: String
    let current: Double?
    let choose: (Double) -> Void
    let close: () -> Void

    @FocusState private var focus: Double?
    @Namespace private var ratingScope
    @Environment(\.resetFocus) private var resetFocus

    private static let values = stride(from: 10.0, through: 1.0, by: -0.5).map { $0 }

    static func label(_ value: Double) -> String {
        value == value.rounded() ? String(Int(value)) : String(format: "%.1f", value)
    }

    private var first: Double {
        guard let current, Self.values.contains(current) else { return 8 }
        return current
    }

    var body: some View {
        TVPanel(width: 920) {
            VStack(alignment: .leading, spacing: 8) {
                Text("How good is it?").font(.title3.bold()).accessibilityAddTraits(.isHeader)
                Text(title).font(.body).foregroundStyle(Color.tvMuted).lineLimit(1)
            }
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 18), count: 7), spacing: 18) {
                ForEach(Self.values, id: \.self) { value in
                    Button { choose(value) } label: {
                        Text(Self.label(value)).monospacedDigit().frame(maxWidth: .infinity)
                    }
                    .buttonStyle(TVActionStyle(focused: focus == value, compact: true, selected: current == value))
                    .focused($focus, equals: value)
                    .accessibilityLabel("\(Self.label(value)) out of 10")
                    .accessibilityIdentifier("rating.\(Self.label(value))")
                }
            }
            .focusSection()
        }
        .focusScope(ratingScope)
        .defaultFocus($focus, first)
        .task {
            await Task.yield()
            resetFocus(in: ratingScope)
            focus = first
        }
        .onExitCommand(perform: close)
        .accessibilityAddTraits(.isModal)
    }
}
