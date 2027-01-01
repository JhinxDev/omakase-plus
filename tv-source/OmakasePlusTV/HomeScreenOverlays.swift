import QualificationCore
import SwiftUI
import UIKit

@MainActor
struct HomeLayoutEditor: View {
    let rows: [HomeProjection.Layout.Row]
    let spotlightDomain: String
    let saving: Bool
    let editError: Bool
    let onAction: (String, String) -> Void
    let onDismiss: () -> Void
    @FocusState private var editFocus: String?

    private static let spotlightOptions: [(key: String, label: String)] = [
        ("auto", "Auto"),
        ("anime", "Anime"),
        ("movie", "Movies"),
        ("tv", "TV Shows"),
    ]

    var body: some View {
        TVRowsPage(title: "Edit Home") {
            VStack(alignment: .leading, spacing: 30) {
                Text("Choose what Home opens with, and the order of its rows. The change shows up on all your devices.")
                if editError {
                    Text("Couldn’t save this Home layout.").foregroundStyle(Color.tvWarning)
                }
                HStack(spacing: 20) {
                    editAction("Done", key: "done", run: onDismiss)
                    editAction("Reset", key: "reset") { onAction("reset", "") }
                    ProgressView().tint(Color.tvAccent).opacity(saving ? 1 : 0)
                }
                .padding(.top, 10)
            }
            .focusSection()
        } rows: {
            TVRowsHeading(text: "Opens with")
            HStack(spacing: 16) {
                ForEach(Self.spotlightOptions, id: \.key) { option in
                    let key = "spotlight-\(option.key)"
                    let selected = spotlightDomain == option.key
                    Button(option.label) { onAction("spotlight", option.key) }
                        .buttonStyle(TVActionStyle(focused: editFocus == key, compact: true, selected: selected))
                        .focused($editFocus, equals: key)
                        .accessibilityAddTraits(selected ? .isSelected : [])
                        .accessibilityIdentifier("home-edit-\(key)")
                }
            }
            .padding(.horizontal, 28)
            .frame(maxWidth: .infinity, alignment: .leading)
            .focusSection()
            TVRowsHeading(text: "Rows")
            ForEach(rows) { row in
                HStack(spacing: 14) {
                    Text(row.label)
                        .font(.body.weight(.medium))
                        .foregroundStyle(row.hidden ? Color.tvDim : .tvText)
                        .lineLimit(1)
                    Spacer(minLength: 20)
                    editAction("Move up", key: "up-\(row.id)", icon: "chevron.up", disabled: row.first) {
                        onAction("move-up", row.id)
                    }
                    editAction("Move down", key: "down-\(row.id)", icon: "chevron.down", disabled: row.last) {
                        onAction("move-down", row.id)
                    }
                    editAction(row.hidden ? "Show" : "Hide", key: "toggle-\(row.id)", width: 120) {
                        onAction(row.hidden ? "add" : "remove", row.id)
                    }
                }
                .padding(.horizontal, 28)
                .frame(minHeight: 88)
                .overlay(alignment: .bottom) {
                    Rectangle().fill(Color.tvKeyline).frame(height: 1).padding(.horizontal, 28)
                }
                .focusSection()
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("native-home-editor")
        .defaultFocus($editFocus, "done")
        .task {
            await Task.yield()
            if editFocus == nil { editFocus = "done" }
        }
        .onChange(of: rows) { _, updated in
            guard let current = editFocus else { return }
            if current.hasPrefix("up-"), let row = updated.first(where: { "up-\($0.id)" == current }), row.first {
                editFocus = row.last ? "toggle-\(row.id)" : "down-\(row.id)"
            } else if current.hasPrefix("down-"), let row = updated.first(where: { "down-\($0.id)" == current }), row.last {
                editFocus = row.first ? "toggle-\(row.id)" : "up-\(row.id)"
            }
        }
        .onExitCommand(perform: onDismiss)
    }

    private func editAction(_ label: String, key: String, icon: String? = nil, width: CGFloat? = nil,
                            disabled: Bool = false, run: @escaping () -> Void) -> some View {
        Button(action: run) {
            Group {
                if let icon { Image(systemName: icon) } else { Text(label) }
            }
            .frame(minWidth: width.map { $0 - 48 })
        }
        .buttonStyle(TVActionStyle(focused: editFocus == key, compact: true))
        .fixedSize()
        .focused($editFocus, equals: key)
        .disabled(disabled)
        .accessibilityLabel(label)
        .accessibilityIdentifier("home-edit-\(key)")
    }
}

/// The picture of a card. A portrait one is never cropped to a strip: it stands in the middle,
/// in front of its own soft light.
struct TVCardPicture: View {
    let image: UIImage

    var body: some View {
        GeometryReader { space in
            let narrow = image.size.width / max(image.size.height, 1) < 0.8 * space.size.width / max(space.size.height, 1)
            ZStack {
                if narrow {
                    Color.tvSurface
                    Image(uiImage: image).resizable().scaledToFill()
                        .frame(width: space.size.width, height: space.size.height)
                        .blur(radius: 26)
                        .opacity(0.28)
                }
                Image(uiImage: image).resizable().interpolation(.high)
                    .aspectRatio(contentMode: narrow ? .fit : .fill)
                    .frame(width: space.size.width, height: space.size.height)
            }
            .frame(width: space.size.width, height: space.size.height)
            .clipped()
        }
    }
}

@MainActor
struct NativeHomeArtwork: View {
    /// The pictures of the title, best first.
    let paths: [String?]
    /// The picture of the episode that comes next. It wins over the title's own.
    var still: String? = nil
    let client: LiveLibraryClient
    @State private var image: UIImage?
    @State private var stillImage: (path: String, image: UIImage)?

    var body: some View {
        ZStack {
            if let stillImage, stillImage.path == still {
                TVCardPicture(image: stillImage.image)
            } else if let image {
                TVCardPicture(image: image)
            } else {
                TVArtworkPlaceholder(compact: true)
            }
        }
        .accessibilityHidden(true)
        .task(id: paths) {
            image = nil
            for path in paths.compactMap({ $0 }) {
                guard !Task.isCancelled else { return }
                if let loaded = await TVArtworkCache.shared.load(key: "home:\(path)", maxPixelSize: 640, fetch: {
                    try await client.homeArtwork(path)
                }) {
                    if !Task.isCancelled { image = loaded }
                    return
                }
            }
        }
        .task(id: still) {
            stillImage = nil
            guard let path = still else { return }
            guard let loaded = await TVArtworkCache.shared.load(key: "details:\(path)", maxPixelSize: 960, fetch: {
                try await client.detailsArtwork(path: path)
            }), !Task.isCancelled else { return }
            stillImage = (path, loaded)
        }
    }
}

@MainActor
struct HomeCardActionsOverlay: View {
    let card: HomeCard
    let saving: Bool
    let canOpenShow: Bool
    let canMarkWatched: Bool
    let canRemoveContinue: Bool
    let play: () -> Void
    let openShow: () -> Void
    let markWatched: () -> Void
    let removeContinue: () -> Void
    let close: () -> Void

    @FocusState private var focus: Action?
    @Namespace private var actionsScope
    @Environment(\.resetFocus) private var resetFocus

    private enum Action: Hashable { case play, show, watched, remove, close }

    private var first: Action {
        card.entry.watchPath != nil ? .play : canOpenShow ? .show : canMarkWatched ? .watched : .close
    }

    var body: some View {
        TVPanel {
            VStack(alignment: .leading, spacing: 8) {
                Text(card.title).font(.title3.bold()).lineLimit(2)
                    .accessibilityAddTraits(.isHeader)
                let facts = tvFacts([LiveServerWords.note(card.subtitle), LiveServerWords.note(card.detailLabel)])
                if !facts.isEmpty {
                    Text(facts).font(.body).foregroundStyle(Color.tvMuted).lineLimit(1)
                }
            }
            .padding(.horizontal, 28)
            VStack(spacing: 4) {
                if card.entry.watchPath != nil {
                    row(card.playLabel, symbol: "play.fill", key: .play, run: play)
                }
                if canOpenShow {
                    row(card.domain == .movie ? "Movie details" : "Show episodes",
                        symbol: card.domain == .movie ? "info.circle" : "list.bullet", key: .show, run: openShow)
                }
                if canMarkWatched {
                    row(saving ? "Saving…" : "Mark as Watched", symbol: "checkmark.circle", key: .watched, run: markWatched)
                        .disabled(saving)
                }
                if canRemoveContinue {
                    row("Remove from Continue Watching", symbol: "minus.circle", key: .remove,
                        destructive: true, run: removeContinue)
                        .disabled(saving)
                }
                row("Close", symbol: "xmark", key: .close, run: close)
            }
            .focusSection()
        }
        .focusScope(actionsScope)
        .defaultFocus($focus, first)
        .task {
            await Task.yield()
            resetFocus(in: actionsScope)
            focus = first
        }
        .onExitCommand(perform: close)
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
