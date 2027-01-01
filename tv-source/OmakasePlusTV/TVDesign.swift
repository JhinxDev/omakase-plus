import QualificationCore
import SwiftUI
import UIKit

// The look of the Apple TV app: colours, measures, focus and the parts every page shares.
// The rules behind it are in DESIGN.md, "iPhone and Apple TV".

enum TVMotion {
    static let focusSpring = Animation.spring(duration: 0.26, bounce: 0)
    static let backdropTransition = Animation.easeInOut(duration: 0.45)
    static let stageTransition = Animation.easeOut(duration: 0.22)
    static let shelfScroll = Animation.spring(duration: 0.4, bounce: 0)
}

enum TVLayout {
    /// The screen in points, the same on every Apple TV.
    static let screen = CGSize(width: 1920, height: 1080)
    static let side: CGFloat = 80
    static let bottom: CGFloat = 60
    static let barTop: CGFloat = 44
    static let barHeight: CGFloat = 64
    /// Where a page starts its own content, under the top bar.
    static let top: CGFloat = 150
    /// Where the stage ends, and where the first row below it begins.
    static let stageBottom: CGFloat = 548
    static let rowsTop: CGFloat = 588
    static let readingWidth: CGFloat = 900
    static let cardWidth: CGFloat = 410
    static let cardHeight: CGFloat = 231
    static let gutter: CGFloat = 40
}

extension Color {
    // The web tokens as sRGB.
    static let tvBackground = Color(omakaseHex: 0x0B0A0F)
    static let tvSurface = Color(omakaseHex: 0x14131A)
    static let tvRaised = Color(omakaseHex: 0x1D1C25)
    static let tvHigh = Color(omakaseHex: 0x292732)
    static let tvKeyline = Color.white.opacity(0.085)
    static let tvFill = Color.white.opacity(0.105)
    static let tvFillStrong = Color.white.opacity(0.18)
    static let tvText = Color(omakaseHex: 0xF4F4F8)
    static let tvMuted = Color(omakaseHex: 0xC2C1CB)
    static let tvDim = Color(omakaseHex: 0x9B99A7)
    static let tvViolet = Color(omakaseHex: 0x6D44D1)
    static let tvAccent = Color(omakaseHex: 0xC6B6FD)
    static let tvMeter = Color(omakaseHex: 0xA287FE)
    static let tvFocus = Color(omakaseHex: 0xC6B6FD)
    static let tvOnFocus = Color(omakaseHex: 0x15101F)
    static let tvGood = Color(omakaseHex: 0x6CD79D)
    static let tvWarning = Color(omakaseHex: 0xF3C264)
    static let tvBad = Color(omakaseHex: 0xFC7E78)
    static let tvBadSolid = Color(omakaseHex: 0xC02A32)

    private init(omakaseHex value: UInt32) {
        self.init(.sRGB,
                  red: Double((value >> 16) & 0xff) / 255,
                  green: Double((value >> 8) & 0xff) / 255,
                  blue: Double(value & 0xff) / 255)
    }
}

extension Gradient {
    /// A soft ramp into the background. A plain two-colour gradient leaves a visible edge on a TV.
    static func tvFade(from start: CGFloat, to end: CGFloat, strength: Double = 1) -> Gradient {
        let steps = 12
        return Gradient(stops: (0...steps).map { step in
            let t = CGFloat(step) / CGFloat(steps)
            let eased = t * t * (3 - 2 * t)
            return .init(color: .tvBackground.opacity(Double(eased) * strength),
                         location: start + (end - start) * t)
        })
    }
}

/// Joins facts into one line and drops what an earlier part already says.
func tvFacts(_ parts: [String?]) -> String {
    var kept: [String] = []
    for part in parts {
        for piece in (part ?? "").components(separatedBy: " · ") {
            let fact = piece.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !fact.isEmpty,
                  !kept.contains(where: { $0.localizedCaseInsensitiveContains(fact) }) else { continue }
            kept.append(fact)
        }
    }
    return kept.joined(separator: " · ")
}

private struct TVFocusLockedKey: EnvironmentKey {
    static let defaultValue = false
}

extension EnvironmentValues {
    /// Keeps the focus out of a part of the page without changing how it looks. Without it, a
    /// press up from a lower row would jump past the row that has scrolled out of sight.
    var tvFocusLocked: Bool {
        get { self[TVFocusLockedKey.self] }
        set { self[TVFocusLockedKey.self] = newValue }
    }
}

// MARK: - Buttons

// A plain Button may still draw platform focus chrome on tvOS. Render the
// primitive label itself as the focus target, with no nested system Button.
struct TVBareButtonStyle: PrimitiveButtonStyle {
    var longPress: (() -> Void)? = nil

    func makeBody(configuration: Configuration) -> some View {
        TVButtonSurface(action: configuration.trigger, longPress: longPress) { _ in configuration.label }
    }
}

struct TVButtonSurface<Label: View>: View {
    @Environment(\.isEnabled) private var isEnabled
    @Environment(\.tvFocusLocked) private var locked
    @GestureState private var pressed = false
    let action: () -> Void
    var longPress: (() -> Void)? = nil
    @ViewBuilder let label: (Bool) -> Label

    private var target: some View {
        label(pressed)
            .contentShape(Rectangle())
            .focusable(isEnabled && !locked)
            .focusEffectDisabled()
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
            .accessibilityAction { if isEnabled { action() } }
    }

    @ViewBuilder var body: some View {
        if let longPress {
            target.gesture(
                LongPressGesture(minimumDuration: 0.55)
                    .updating($pressed) { down, state, _ in state = down }
                    .exclusively(before: TapGesture())
                    .onEnded { result in
                        guard isEnabled else { return }
                        switch result {
                        case .first(true): longPress()
                        case .second: action()
                        default: break
                        }
                    }
            )
        } else {
            target.onTapGesture { if isEnabled { action() } }
        }
    }
}

/// Every button with words. One `.primary` per screen; the rest stay quiet.
struct TVActionStyle: PrimitiveButtonStyle {
    enum Role { case plain, primary, destructive }

    var focused: Bool? = nil
    var role = Role.plain
    var compact = false
    var selected = false

    func makeBody(configuration: Configuration) -> some View {
        TVButtonSurface(action: configuration.trigger) { pressed in
            Chrome(label: configuration.label, focusOverride: focused, role: role,
                   compact: compact, selected: selected, isPressed: pressed)
        }
    }

    private struct Chrome<Label: View>: View {
        @Environment(\.isFocused) private var isFocused
        @Environment(\.isEnabled) private var isEnabled
        @Environment(\.accessibilityReduceMotion) private var reduceMotion
        let label: Label
        let focusOverride: Bool?
        let role: Role
        let compact: Bool
        let selected: Bool
        let isPressed: Bool

        private var focused: Bool { (focusOverride ?? false) || isFocused }

        private var fill: Color {
            switch role {
            case .destructive where focused: .tvBadSolid
            case _ where focused: .tvFocus
            case .primary: .tvViolet
            default: selected ? .tvFillStrong : .tvFill
            }
        }

        private var ink: Color {
            switch role {
            case .destructive: focused ? .white : .tvBad
            case _ where focused: .tvOnFocus
            case .primary: .white
            default: .tvText
            }
        }

        var body: some View {
            label
                .font((compact ? Font.caption : .body).weight(.semibold))
                .foregroundStyle(ink)
                .lineLimit(1)
                .minimumScaleFactor(0.85)
                .padding(.horizontal, compact ? 24 : 34)
                .frame(minHeight: compact ? 56 : 68)
                .background(fill, in: .rect(cornerRadius: 14))
                .shadow(color: focused ? .black.opacity(0.45) : .clear, radius: 18, y: 10)
                .scaleEffect(reduceMotion ? 1 : (isPressed ? 0.97 : (focused ? 1.05 : 1)))
                .animation(reduceMotion ? nil : TVMotion.focusSpring, value: focused)
                .animation(reduceMotion ? nil : TVMotion.focusSpring, value: isPressed)
                // A page that is busy for a moment must not blink its buttons.
                .opacity(isEnabled ? 1 : 0.4)
                .animation(.easeOut(duration: 0.15).delay(isEnabled ? 0 : 0.5), value: isEnabled)
        }
    }
}

/// A picture with its words: grows a little when it has the focus.
struct TVLibraryTileStyle: PrimitiveButtonStyle {
    var longPress: (() -> Void)? = nil

    func makeBody(configuration: Configuration) -> some View {
        TVButtonSurface(action: configuration.trigger, longPress: longPress) { pressed in
            Chrome(pressed: pressed, label: configuration.label)
        }
    }

    private struct Chrome<Label: View>: View {
        @Environment(\.accessibilityReduceMotion) private var reduceMotion
        let pressed: Bool
        let label: Label

        var body: some View {
            label
                .opacity(pressed ? 0.82 : 1)
                .scaleEffect(reduceMotion || !pressed ? 1 : 0.97)
                .animation(reduceMotion ? nil : TVMotion.focusSpring, value: pressed)
        }
    }
}

/// One line in a list of choices or settings.
struct TVRowStyle: PrimitiveButtonStyle {
    var focused = false
    var destructive = false
    /// The last line of a list needs no line under it.
    var last = false

    func makeBody(configuration: Configuration) -> some View {
        TVButtonSurface(action: configuration.trigger) { pressed in
            Chrome(focused: focused, destructive: destructive, last: last, pressed: pressed,
                   label: configuration.label)
        }
    }

    private struct Chrome<Label: View>: View {
        @Environment(\.isEnabled) private var isEnabled
        @Environment(\.accessibilityReduceMotion) private var reduceMotion
        let focused: Bool
        let destructive: Bool
        let last: Bool
        let pressed: Bool
        let label: Label

        var body: some View {
            label
                .environment(\.tvRowFocused, focused)
                .font(.body.weight(.medium))
                .foregroundStyle(focused ? (destructive ? Color.white : .tvOnFocus)
                                 : (destructive ? Color.tvBad : .tvText))
                .padding(.horizontal, 28)
                .padding(.vertical, 18)
                .frame(maxWidth: .infinity, minHeight: 82, alignment: .leading)
                .background(focused ? (destructive ? Color.tvBadSolid : .tvFocus) : .clear,
                            in: .rect(cornerRadius: 16))
                .overlay(alignment: .bottom) {
                    if !focused && !last {
                        Rectangle().fill(Color.tvKeyline).frame(height: 1).padding(.horizontal, 28)
                    }
                }
                .scaleEffect(reduceMotion ? 1 : (pressed ? 0.99 : (focused ? 1.015 : 1)))
                .animation(reduceMotion ? nil : TVMotion.focusSpring, value: focused)
                .opacity(isEnabled ? 1 : 0.4)
        }
    }
}

private struct TVRowFocusedKey: EnvironmentKey {
    static let defaultValue = false
}

extension EnvironmentValues {
    var tvRowFocused: Bool {
        get { self[TVRowFocusedKey.self] }
        set { self[TVRowFocusedKey.self] = newValue }
    }
}

/// The words of a row: what it is on the left, how it is set on the right.
struct TVRowLabel: View {
    @Environment(\.tvRowFocused) private var focused
    let title: String
    var detail: String? = nil
    var value: String? = nil
    var symbol: String? = nil
    var checked: Bool? = nil

    var body: some View {
        HStack(spacing: 22) {
            if let symbol {
                Image(systemName: symbol)
                    .font(.system(size: 28, weight: .medium))
                    .foregroundStyle(focused ? Color.tvOnFocus : .tvMuted)
                    .frame(width: 40)
                    .accessibilityHidden(true)
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(title).lineLimit(2)
                if let detail, !detail.isEmpty {
                    Text(detail).font(.caption).lineLimit(2)
                        .foregroundStyle(focused ? Color.tvOnFocus.opacity(0.75) : .tvDim)
                }
            }
            Spacer(minLength: 24)
            if let value {
                Text(value).lineLimit(1)
                    .foregroundStyle(focused ? Color.tvOnFocus.opacity(0.8) : .tvMuted)
            }
            if let checked {
                Image(systemName: "checkmark")
                    .font(.system(size: 26, weight: .bold))
                    .foregroundStyle(focused ? Color.tvOnFocus : .tvAccent)
                    .opacity(checked ? 1 : 0)
                    .accessibilityHidden(true)
            }
        }
    }
}

extension View {
    /// Keeps a page alive behind another one, out of sight and out of reach. Without
    /// `accessibilityHidden`: after that had been on and off again, buttons of the page no longer
    /// told VoiceOver that they had the focus.
    func shown(_ visible: Bool) -> some View {
        opacity(visible ? 1 : 0).disabled(!visible)
    }

    /// A text field that looks like the other controls.
    func tvInputSurface(focused: Bool) -> some View {
        self
            .foregroundStyle(focused ? Color.tvOnFocus : Color.tvText)
            .focusEffectDisabled()
            .padding(.horizontal, 28)
            .frame(minHeight: 72)
            .background(focused ? Color.tvFocus : Color.tvFill, in: .rect(cornerRadius: 14))
    }

    /// A picture at rest has no frame. With the focus it grows a little and gets the lilac line.
    /// Its words stay where they are, in line with the heading.
    func tvPicture(focused: Bool, radius: CGFloat = 14) -> some View {
        modifier(TVPictureFocus(focused: focused, radius: radius))
    }
}

private struct TVPictureFocus: ViewModifier {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    let focused: Bool
    let radius: CGFloat

    func body(content: Content) -> some View {
        content
            .clipShape(.rect(cornerRadius: radius))
            .overlay {
                RoundedRectangle(cornerRadius: radius)
                    .strokeBorder(focused ? Color.tvFocus : .clear, lineWidth: 4)
            }
            .shadow(color: focused ? .black.opacity(0.6) : .clear, radius: 24, y: 14)
            .scaleEffect(focused && !reduceMotion ? 1.05 : 1)
            .animation(reduceMotion ? nil : TVMotion.focusSpring, value: focused)
    }
}

/// A list that is about to change steps back a little, but only when that takes a moment.
struct TVTurning: ViewModifier {
    let active: Bool

    func body(content: Content) -> some View {
        content
            .opacity(active ? 0.4 : 1)
            .animation(.easeOut(duration: 0.2).delay(active ? 0.25 : 0), value: active)
    }
}

// MARK: - Progress

/// How far something is watched, with the time that is left beside it.
struct TVProgressLine: View {
    let value: Double
    var label: String? = nil
    var width: CGFloat = 420

    var body: some View {
        HStack(spacing: 20) {
            TVMeter(value: value).frame(width: width)
            if let label, !label.isEmpty {
                Text(label).font(.caption.weight(.medium)).monospacedDigit().foregroundStyle(Color.tvMuted)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Watched")
        .accessibilityValue(label ?? "\(Int((value * 100).rounded())) percent")
    }
}

struct TVMeter: View {
    let value: Double

    var body: some View {
        GeometryReader { space in
            Capsule().fill(Color.white.opacity(0.28))
                .overlay(alignment: .leading) {
                    Capsule().fill(Color.tvMeter)
                        .frame(width: max(space.size.height, space.size.width * min(1, max(0, value))))
                }
        }
        .frame(height: 6)
    }
}

// MARK: - Backdrop

/// The picture of one title, widest first. Without a wide one, the poster stands at the right edge
/// in front of its own blurred light.
struct TVBackdropPicture: Equatable {
    struct Source {
        let key: String
        let portrait: Bool
        let fetch: @Sendable () async throws -> Data?

        var maxPixelSize: Int { portrait ? 640 : 1920 }
    }

    let id: String
    let sources: [Source]

    static func == (left: TVBackdropPicture, right: TVBackdropPicture) -> Bool { left.id == right.id }

    static func home(_ card: HomeCard, client: LiveLibraryClient) -> TVBackdropPicture {
        var sources: [Source] = []
        if let path = card.artwork.landscape { sources.append(wide(path, client: client)) }
        if let path = card.artwork.poster { sources.append(blurred(path, client: client)) }
        return TVBackdropPicture(id: "\(card.domain.rawValue):\(card.titleID)", sources: sources)
    }

    static func entry(_ entry: LiveLibraryEntry, client: LiveLibraryClient) -> TVBackdropPicture {
        var sources: [Source] = []
        // The title's own wide picture comes before the still of a single episode.
        if let id = entry.artworkID { sources.append(wide("artwork/\(id)/banner", client: client)) }
        if let url = entry.backdropURL { sources.append(wide(url.absoluteString, client: client)) }
        if entry.episodeArtwork != nil || sources.isEmpty {
            sources.append(Source(key: "lib-wide:\(entry.id):\(entry.episodeArtwork ?? "")", portrait: false) {
                try await client.artwork(entry, banner: true)
            })
        }
        if let id = entry.artworkID { sources.append(blurred("artwork/\(id)/poster", client: client)) }
        if let url = entry.posterURL { sources.append(blurred(url.absoluteString, client: client)) }
        return TVBackdropPicture(id: "entry:\(entry.id)", sources: sources)
    }

    static func recommendation(_ card: LiveRecommendation, client: LiveLibraryClient) -> TVBackdropPicture {
        TVBackdropPicture(id: "rec:\(card.key)", sources: [
            Source(key: "rec-wide:\(card.key)", portrait: false) { try await client.recommendationBackdrop(card) },
            Source(key: TVRecommendationPoster.cacheKey(card), portrait: true) {
                try await client.recommendationArtwork(card)
            },
        ])
    }

    private static func wide(_ path: String, client: LiveLibraryClient) -> Source {
        Source(key: "home-1920:\(path)", portrait: false) {
            try await client.homeArtwork(path, tmdbWidth: "w1280")
        }
    }

    private static func blurred(_ path: String, client: LiveLibraryClient) -> Source {
        Source(key: "home:\(path)", portrait: true) { try await client.homeArtwork(path) }
    }

    @MainActor
    fileprivate func load() async -> TVBackdropImage? {
        for source in sources {
            guard !Task.isCancelled else { return nil }
            if let image = await TVArtworkCache.shared.load(
                key: source.key, maxPixelSize: source.maxPixelSize, fetch: source.fetch) {
                return TVBackdropImage(id: id, image: image, portrait: source.portrait)
            }
        }
        return nil
    }

    @MainActor
    fileprivate var ready: TVBackdropImage? {
        guard let first = sources.first, let image = TVArtworkCache.shared.cached(for: first.key) else { return nil }
        return TVBackdropImage(id: id, image: image, portrait: first.portrait)
    }
}

private struct TVBackdropImage: Identifiable {
    let id: String
    let image: UIImage
    let portrait: Bool
}

/// The picture behind a page: edge to edge at the top, fading into the background on the left,
/// at the bottom and under the top bar. `dimmed` turns it down while the page is being read.
struct TVBackdrop: View {
    let picture: TVBackdropPicture?
    var dimmed = false
    /// How much of the screen the picture takes, from the top.
    var height: CGFloat = 880
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var shown: TVBackdropImage?
    @State private var opened = false

    var body: some View {
        ZStack(alignment: .top) {
            Color.tvBackground
            ZStack {
                if let shown {
                    art(shown)
                        .frame(width: TVLayout.screen.width, height: height)
                        .clipped()
                        .id(shown.id)
                        .transition(.opacity)
                }
            }
            .frame(width: TVLayout.screen.width, height: height)
            .overlay {
                LinearGradient(gradient: .tvFade(from: 0.24, to: 0.86, strength: 0.93),
                               startPoint: .trailing, endPoint: .leading)
            }
            .overlay {
                LinearGradient(gradient: .tvFade(from: 0.3, to: 1), startPoint: .top, endPoint: .bottom)
            }
            .overlay {
                LinearGradient(gradient: .tvFade(from: 0.78, to: 1, strength: 0.72),
                               startPoint: .bottom, endPoint: .top)
            }
            if let shown, shown.portrait {
                Image(uiImage: shown.image).resizable().interpolation(.high).scaledToFit()
                    .frame(maxWidth: 300, maxHeight: 390)
                    .clipShape(.rect(cornerRadius: 14))
                    .shadow(color: .black.opacity(0.5), radius: 40, y: 20)
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    .padding(.trailing, TVLayout.side)
                    .padding(.top, TVLayout.top + 10)
                    .id("poster-\(shown.id)")
                    .transition(.opacity)
            }
            Color.tvBackground.opacity(dimmed ? 0.86 : 0)
                .animation(reduceMotion ? nil : TVMotion.backdropTransition, value: dimmed)
        }
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height, alignment: .top)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
        .task(id: picture?.id) { await change() }
    }

    @ViewBuilder
    private func art(_ shown: TVBackdropImage) -> some View {
        if shown.portrait {
            Image(uiImage: shown.image).resizable().scaledToFill()
                .frame(width: TVLayout.screen.width, height: height)
                .blur(radius: 70)
                .saturation(1.15)
                .opacity(0.5)
        } else {
            Image(uiImage: shown.image).resizable().interpolation(.high).scaledToFill()
                .frame(width: TVLayout.screen.width, height: height, alignment: .top)
        }
    }

    private func change() async {
        // A page that opens with its picture at hand shows it at once.
        let fade = reduceMotion || !opened ? nil : TVMotion.backdropTransition
        guard let picture else {
            withAnimation(fade) { shown = nil }
            return
        }
        opened = true
        if shown?.id == picture.id { return }
        if let ready = picture.ready {
            withAnimation(fade) { shown = ready }
            return
        }
        // The picture of another title must not stand behind this one while it loads.
        let previous = shown?.id
        let clearing = Task { @MainActor in
            try? await Task.sleep(for: .milliseconds(400))
            guard !Task.isCancelled, previous != nil, shown?.id == previous else { return }
            withAnimation(fade) { shown = nil }
        }
        let loaded = await picture.load()
        clearing.cancel()
        guard !Task.isCancelled else { return }
        withAnimation(reduceMotion ? nil : TVMotion.backdropTransition) { shown = loaded }
    }
}

// MARK: - Stage

/// What the page is about: title, facts, how far it is watched, the story, and what you can do.
/// The words change with the focus; the buttons stay where they are. Give it a height: it fills it
/// from the bottom, and leaves the story out when a long title needs the room.
struct TVStage<Actions: View>: View {
    let id: String
    let title: String
    var facts = ""
    var progress: (value: Double, label: String?)? = nil
    var summary: String? = nil
    var summaryLines = 2
    var notice: String? = nil
    var noticeIsWarning = false
    @ViewBuilder let actions: () -> Actions
    @ScaledMetric(relativeTo: .largeTitle) private var titleSize: CGFloat = 72
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        VStack(alignment: .leading, spacing: 30) {
            ZStack(alignment: .bottomLeading) {
                // Both versions fill the height they are offered. One that took only the height it
                // needs would be offered exactly that in the second pass, and no longer "fit".
                ViewThatFits(in: .vertical) {
                    words(lines: summaryLines).frame(maxHeight: .infinity, alignment: .bottomLeading)
                    words(lines: 1).frame(maxHeight: .infinity, alignment: .bottomLeading)
                    words(lines: 0).frame(maxHeight: .infinity, alignment: .bottomLeading)
                }
                .id(id)
                .transition(.opacity)
            }
            actions()
        }
        .animation(reduceMotion ? nil : TVMotion.stageTransition, value: id)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func words(lines: Int) -> some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(title)
                .font(.system(size: titleSize, weight: .bold))
                .tracking(-0.8)
                .lineLimit(2)
                .minimumScaleFactor(0.75)
                .frame(maxWidth: 1080, alignment: .leading)
                .accessibilityAddTraits(.isHeader)
            if !facts.isEmpty {
                Text(facts)
                    .font(.body.weight(.medium)).monospacedDigit()
                    .foregroundStyle(Color.tvMuted)
                    .lineLimit(1)
            }
            if let progress {
                TVProgressLine(value: progress.value, label: progress.label)
                    .padding(.vertical, 2)
            }
            if lines > 0, let summary, !summary.isEmpty {
                Text(summary)
                    .font(.body)
                    .lineSpacing(4)
                    .foregroundStyle(Color.tvMuted)
                    .lineLimit(lines)
                    .frame(maxWidth: TVLayout.readingWidth, alignment: .leading)
            }
            if let notice, !notice.isEmpty {
                Label(notice, systemImage: noticeIsWarning ? "exclamationmark.circle" : "checkmark.circle")
                    .font(.body.weight(.medium))
                    .foregroundStyle(noticeIsWarning ? Color.tvWarning : .tvAccent)
                    .lineLimit(2)
            }
        }
    }
}

/// A heading above a row. Several rows are called "Continue Watching", followed by the kind; the
/// kind is set a little quieter, so the rows are told apart without shouting.
struct TVSectionTitle: View {
    let text: String

    private var words: Text {
        let name = "Continue Watching"
        let kind = text.hasPrefix(name)
            ? text.dropFirst(name.count).trimmingCharacters(in: CharacterSet(charactersIn: " —–-·:")) : ""
        guard !kind.isEmpty else { return Text(text) }
        return Text(name + " ") + Text(kind).foregroundStyle(Color.tvDim)
    }

    var body: some View {
        words
            .font(.headline.weight(.bold))
            .lineLimit(1)
            .accessibilityAddTraits(.isHeader)
    }
}

/// A heading and a row of pictures that slides from edge to edge.
struct TVShelf<Cards: View>: View {
    let title: String
    var spacing: CGFloat = TVLayout.gutter
    @ViewBuilder let cards: () -> Cards

    var body: some View {
        VStack(alignment: .leading, spacing: 22) {
            TVSectionTitle(text: title).padding(.horizontal, TVLayout.side)
            ScrollView(.horizontal) {
                LazyHStack(alignment: .top, spacing: spacing, content: cards).scrollTargetLayout()
            }
            .contentMargins(.horizontal, TVLayout.side, for: .scrollContent)
            .scrollTargetBehavior(.viewAligned)
            .scrollIndicators(.hidden)
            .scrollClipDisabled()
        }
        .focusSection()
    }
}

/// Rows that slide under a stage that stays. The row with the focus always stands at the same
/// height; a row that moves up fades out before it reaches the stage.
struct TVShelfStack<Rows: View>: View {
    /// The id of the row to put first.
    let row: String?
    @ViewBuilder let rows: () -> Rows
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        ScrollViewReader { scroll in
            ScrollView {
                VStack(alignment: .leading, spacing: 30, content: rows)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .scrollTargetLayout()
            }
            .scrollTargetBehavior(.viewAligned)
            .scrollIndicators(.hidden)
            .safeAreaPadding(.top, TVLayout.rowsTop)
            .safeAreaPadding(.bottom, 24)
            .mask {
                VStack(spacing: 0) {
                    Color.clear.frame(height: TVLayout.rowsTop - 28)
                    LinearGradient(colors: [.clear, .black], startPoint: .top, endPoint: .bottom).frame(height: 24)
                    Color.black
                }
            }
            .onChange(of: row) { _, row in
                guard let row else { return }
                withAnimation(reduceMotion ? nil : TVMotion.shelfScroll) {
                    scroll.scrollTo(row, anchor: .top)
                }
            }
        }
    }
}

// MARK: - Messages, panels and pages

/// One sentence when there is nothing to show, and what to do about it.
struct TVMessage<Actions: View>: View {
    let title: String
    var text: String? = nil
    @ViewBuilder let actions: () -> Actions

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text(title).font(.title3.bold()).accessibilityAddTraits(.isHeader)
            if let text {
                Text(text).font(.body).foregroundStyle(Color.tvMuted)
                    .frame(maxWidth: TVLayout.readingWidth, alignment: .leading)
            }
            HStack(spacing: 20, content: actions).padding(.top, 14)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Says that a page is loading, but only when it takes long enough to notice.
struct TVPageLoading: View {
    let label: String
    @State private var visible = false

    var body: some View {
        ProgressView()
            .progressViewStyle(.circular)
            .controlSize(.large)
            .tint(Color.tvAccent)
            .accessibilityLabel(label)
            .opacity(visible ? 1 : 0)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .task {
                try? await Task.sleep(for: .milliseconds(350))
                withAnimation(.easeOut(duration: 0.2)) { visible = true }
            }
    }
}

/// A short list of choices in front of the page.
struct TVPanel<Content: View>: View {
    var width: CGFloat = 760
    @ViewBuilder let content: () -> Content

    var body: some View {
        ZStack {
            Rectangle()
                .fill(.ultraThinMaterial)
                .overlay(Color.tvBackground.opacity(0.66))
                .ignoresSafeArea()
            VStack(alignment: .leading, spacing: 26, content: content)
                .padding(44)
                .frame(width: width, alignment: .leading)
                .background(Color.tvRaised, in: .rect(cornerRadius: 32))
                .shadow(color: .black.opacity(0.5), radius: 60, y: 30)
        }
    }
}

/// A page of plain rows: what it is on the left, the rows on the right.
struct TVRowsPage<Aside: View, Rows: View>: View {
    let title: String
    @ViewBuilder let aside: () -> Aside
    @ViewBuilder let rows: () -> Rows

    var body: some View {
        HStack(alignment: .top, spacing: 100) {
            VStack(alignment: .leading, spacing: 22) {
                TVBrandMark(size: 56).padding(.bottom, 10)
                Text(title).font(.title2.bold()).accessibilityAddTraits(.isHeader)
                aside()
                    .font(.body)
                    .foregroundStyle(Color.tvMuted)
                    .lineSpacing(4)
            }
            .frame(width: 560, alignment: .topLeading)
            .padding(.top, 16)
            ScrollView {
                VStack(alignment: .leading, spacing: 4, content: rows)
                    .padding(.horizontal, 20)
                    .padding(.vertical, 16)
            }
            .scrollIndicators(.hidden)
            .scrollClipDisabled()
            .frame(maxWidth: .infinity)
        }
        .padding(.horizontal, TVLayout.side)
        .padding(.top, 110)
        .frame(width: TVLayout.screen.width, height: TVLayout.screen.height, alignment: .topLeading)
        .background(Color.tvBackground)
        .foregroundStyle(Color.tvText)
        .ignoresSafeArea()
    }
}

/// A page that covers the screen and has a focus of its own. The focus of the screen behind it
/// does not reach into the page: nothing would light up, and the page would always begin at the top.
struct TVFocusPage<Key: Hashable, Content: View>: View {
    /// Where the page begins, also after it was locked, and again when this changes.
    let start: Key
    @ViewBuilder let content: (FocusState<Key?>.Binding) -> Content

    @FocusState private var focus: Key?
    @Namespace private var scope
    @Environment(\.resetFocus) private var resetFocus
    @Environment(\.isEnabled) private var isEnabled

    private struct Beginning: Equatable {
        let start: Key
        let isEnabled: Bool
    }

    var body: some View {
        // Read here, so that the rows are drawn again when the focus moves.
        let _ = focus
        content($focus)
            .focusScope(scope)
            .defaultFocus($focus, start)
            .task(id: Beginning(start: start, isEnabled: isEnabled)) {
                guard isEnabled else { return }
                await Task.yield()
                guard !Task.isCancelled else { return }
                resetFocus(in: scope)
                focus = start
            }
    }
}

/// A small heading between groups of rows.
struct TVRowsHeading: View {
    let text: String

    var body: some View {
        Text(text)
            .font(.caption.weight(.semibold))
            .foregroundStyle(Color.tvDim)
            .padding(.horizontal, 28)
            .padding(.top, 34)
            .padding(.bottom, 8)
            .accessibilityAddTraits(.isHeader)
    }
}

struct TVBrandMark: View {
    var size: CGFloat = 46

    var body: some View {
        Image("Omakase Mark")
            .resizable()
            .scaledToFit()
            .frame(width: size, height: size)
            .accessibilityLabel("Omakase Plus")
    }
}

/// Stands where a picture is missing.
struct TVArtworkPlaceholder: View {
    var compact = false

    var body: some View {
        LinearGradient(colors: [.tvHigh, .tvRaised], startPoint: .topLeading, endPoint: .bottomTrailing)
            .overlay {
                TVBrandMark(size: compact ? 44 : 88).opacity(0.35)
            }
            .accessibilityHidden(true)
    }
}
