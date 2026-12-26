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
        VStack(alignment: .leading, spacing: 22) {
            HStack(spacing: 18) {
                Text("Edit Home").font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
                if saving { ProgressView().tint(Color.tvAccent) }
                Spacer()
                editAction("Reset", key: "reset") { onAction("reset", "") }
                editAction("Done", key: "done", run: onDismiss)
            }
            .focusSection()
            HStack(spacing: 14) {
                Text("Default spotlight").font(.callout.weight(.semibold)).foregroundStyle(Color.tvMuted)
                ForEach(Self.spotlightOptions, id: \.key) { option in
                    let isSelected = spotlightDomain == option.key
                    Button(option.label) {
                        onAction("spotlight", option.key)
                    }
                    .buttonStyle(TVActionStyle(focused: editFocus == "spotlight-\(option.key)", compact: true, selected: isSelected))
                    .focusEffectDisabled()
                    .focused($editFocus, equals: "spotlight-\(option.key)")
                    .accessibilityIdentifier("home-edit-spotlight-\(option.key)")
                }
            }
            .focusSection()
            if editError { Text("Couldn’t save this Home layout.").foregroundStyle(Color.tvWarning) }
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    ForEach(rows) { row in
                        HStack(spacing: 18) {
                            Text(row.label).font(.callout.weight(.semibold))
                            Spacer()
                            editAction("Move up", key: "up-\(row.id)", disabled: row.first) {
                                onAction("move-up", row.id)
                            }
                            editAction("Move down", key: "down-\(row.id)", disabled: row.last) {
                                onAction("move-down", row.id)
                            }
                            editAction(row.hidden ? "Show" : "Hide", key: "toggle-\(row.id)") {
                                onAction(row.hidden ? "add" : "remove", row.id)
                            }
                        }
                        .padding(18)
                        .background(Color.tvSurface, in: RoundedRectangle(cornerRadius: 14))
                        .focusSection()
                    }
                }
            }
        }
        .padding(.horizontal, 88).padding(.vertical, 54)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .foregroundStyle(Color.tvText)
        .background(Color.tvBackground.ignoresSafeArea())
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

    private func editAction(_ label: String, key: String, disabled: Bool = false,
                            run: @escaping () -> Void) -> some View {
        Button(label, action: run)
            .buttonStyle(TVActionStyle(focused: editFocus == key, compact: true))
            .focusEffectDisabled()
            .focused($editFocus, equals: key)
            .disabled(disabled)
            .accessibilityIdentifier("home-edit-\(key)")
    }
}

@MainActor
struct NativeHomeArtwork: View {
    enum Framing {
        case fill, fit, episode(String?)
    }

    let paths: [String?]
    let client: LiveLibraryClient
    var framing = Framing.fill
    /// The longest side to decode, and the width to ask TMDB for. A card needs far less
    /// than the picture behind the whole screen.
    var maxPixelSize = 640
    var tmdbWidth = "w780"
    @State private var image: UIImage?
    @State private var episodeImage: (path: String, image: UIImage)?

    private var episodePath: String? {
        if case let .episode(path) = framing { return path }
        return nil
    }

    var body: some View {
        GeometryReader { geometry in
            if let episodeImage, episodeImage.path == episodePath {
                picture(episodeImage.image, size: geometry.size, contentMode: .fill)
            } else if let image {
                switch framing {
                case .fill:
                    picture(image, size: geometry.size, contentMode: .fill)
                case .fit:
                    picture(image, size: geometry.size, contentMode: .fit)
                case .episode:
                    ZStack {
                        LinearGradient(colors: [.tvRaised, .tvBackground],
                                       startPoint: .topLeading, endPoint: .bottomTrailing)
                        Image(uiImage: image).resizable().scaledToFit().padding(.vertical, 10)
                    }
                }
            }
        }
        .accessibilityHidden(true)
        .task(id: paths) {
            image = nil
            let size = maxPixelSize
            let width = tmdbWidth
            for path in paths.compactMap({ $0 }) {
                guard !Task.isCancelled else { return }
                // The card size keeps the key the Home prefetch fills.
                let key = size == 640 ? "home:\(path)" : "home-\(size):\(path)"
                if let loaded = await TVArtworkCache.shared.load(key: key, maxPixelSize: size, fetch: {
                    try await client.homeArtwork(path, tmdbWidth: width)
                }) {
                    if !Task.isCancelled { image = loaded }
                    return
                }
            }
        }
        .task(id: episodePath) {
            episodeImage = nil
            guard let path = episodePath else { return }
            let key = "details:\(path)"
            guard let still = await TVArtworkCache.shared.load(key: key, maxPixelSize: 960, fetch: {
                try await client.detailsArtwork(path: path)
            }), !Task.isCancelled else { return }
            episodeImage = (path, still)
        }
    }

    private func picture(_ image: UIImage, size: CGSize, contentMode: ContentMode) -> some View {
        Image(uiImage: image).resizable().aspectRatio(contentMode: contentMode)
            .frame(width: size.width, height: size.height)
            .clipped()
    }
}

@MainActor
struct HomeCardActionsOverlay: View {
    let card: HomeCard
    let row: HomeRow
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

    var body: some View {
        ZStack {
            Rectangle()
                .fill(.ultraThinMaterial)
                .overlay(Color.black.opacity(0.6))
                .ignoresSafeArea()
            VStack(alignment: .leading, spacing: 18) {
                Text(row.label.uppercased())
                    .font(.caption.weight(.semibold)).tracking(2)
                    .foregroundStyle(Color.tvMuted)
                Text(card.title)
                    .font(.title.bold())
                    .lineLimit(2)
                if !card.subtitle.isEmpty {
                    Text(card.subtitle)
                        .font(.title3.weight(.semibold))
                        .foregroundStyle(Color.tvFocus)
                }
                VStack(alignment: .leading, spacing: 14) {
                    if card.entry.watchPath != nil {
                        Button(card.playLabel, action: play)
                            .buttonStyle(TVActionStyle(focused: focus == .play, tint: .tvFocus))
                            .focusEffectDisabled()
                            .focused($focus, equals: .play)
                    }
                    if canOpenShow {
                        Button(card.domain == .movie ? "Movie details" : "Show episodes", action: openShow)
                            .buttonStyle(TVActionStyle(focused: focus == .show))
                            .focusEffectDisabled()
                            .focused($focus, equals: .show)
                    }
                    if canMarkWatched {
                        Button(saving ? "Saving…" : "Mark as Watched", action: markWatched)
                            .buttonStyle(TVActionStyle(focused: focus == .watched, tint: .tvAccent))
                            .focusEffectDisabled()
                            .focused($focus, equals: .watched)
                            .disabled(saving)
                    }
                    if canRemoveContinue {
                        Button("Remove from Continue Watching", role: .destructive, action: removeContinue)
                            .buttonStyle(TVActionStyle(focused: focus == .remove, tint: .red))
                            .focusEffectDisabled()
                            .focused($focus, equals: .remove)
                            .disabled(saving)
                    }
                    Button("Cancel", action: close)
                        .buttonStyle(TVActionStyle(focused: focus == .close))
                        .focusEffectDisabled()
                        .focused($focus, equals: .close)
                }
                .focusSection()
                .padding(.top, 6)
            }
            .padding(34)
            .frame(width: 760, alignment: .leading)
            .background(Color.tvSurface)
            .clipShape(.rect(cornerRadius: 22))
            .overlay {
                RoundedRectangle(cornerRadius: 22).strokeBorder(Color.tvKeyline, lineWidth: 1)
            }
            .shadow(color: .black.opacity(0.55), radius: 40, y: 24)
        }
        .focusScope(actionsScope)
        .defaultFocus($focus, card.entry.watchPath != nil ? .play : (canMarkWatched ? .watched : .close))
        .task {
            await Task.yield()
            resetFocus(in: actionsScope)
            focus = card.entry.watchPath != nil ? .play : (canMarkWatched ? .watched : .close)
        }
        .onExitCommand(perform: close)
        .accessibilityAddTraits(.isModal)
    }
}
