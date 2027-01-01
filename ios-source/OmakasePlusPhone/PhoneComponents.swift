import QualificationCore
import SwiftUI
import UIKit

// The parts every screen is built from (DESIGN.md, "iPhone and Apple TV").

// MARK: - Words

/// Joins facts with a middle dot. A fact never stands twice and empty ones are left out.
func phoneFacts(_ parts: [String?]) -> String {
    var seen: Set<String> = []
    return parts
        .compactMap { $0 }
        .flatMap { $0.components(separatedBy: " · ") }
        .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
        .filter { !$0.isEmpty && seen.insert($0.lowercased()).inserted }
        .joined(separator: " · ")
}

/// The server's library words include how a title is being fetched. The phone shows none
/// of that; it only says what matters for watching.
func phoneLibraryNote(_ note: String) -> String? {
    LiveServerWords.note(note)
}

/// The server's confirmation, without its words about fetching titles.
func phoneFeedback(_ detail: String) -> String {
    LiveServerWords.feedback(detail)
}

/// 8 stays "8", 8.5 stays "8.5".
func phoneRating(_ value: Double) -> String {
    value == value.rounded() ? String(Int(value)) : String(format: "%.1f", value)
}

/// The plural of a library kind inside a sentence.
func phoneNoun(_ kind: LiveLibraryKind) -> String {
    switch kind {
    case .anime: "anime"
    case .movie: "movies"
    case .tv: "TV shows"
    case .cloud: "cloud files"
    }
}

// MARK: - Buttons

/// The one violet button of a screen: the next step.
struct PhonePrimaryButtonStyle: ButtonStyle {
    var fill = true

    func makeBody(configuration: Configuration) -> some View {
        PhoneButtonBody(configuration: configuration, fill: fill, primary: true)
    }
}

/// Every other button: a soft grey fill without an outline.
struct PhoneSecondaryButtonStyle: ButtonStyle {
    var fill = true

    func makeBody(configuration: Configuration) -> some View {
        PhoneButtonBody(configuration: configuration, fill: fill, primary: false)
    }
}

private struct PhoneButtonBody: View {
    let configuration: ButtonStyleConfiguration
    let fill: Bool
    let primary: Bool

    @Environment(\.isEnabled) private var isEnabled
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 12, style: .continuous)
        configuration.label
            .font(.body.weight(.semibold))
            .multilineTextAlignment(.center)
            .foregroundStyle(textColor)
            .padding(.horizontal, 18)
            .padding(.vertical, 10)
            .frame(maxWidth: fill ? .infinity : nil, minHeight: 50)
            .background(fillColor, in: shape)
            .contentShape(shape)
            .scaleEffect(configuration.isPressed && !reduceMotion ? 0.97 : 1)
            .opacity(isEnabled ? 1 : 0.45)
            .animation(reduceMotion ? nil : .easeOut(duration: 0.15), value: configuration.isPressed)
    }

    private var textColor: Color {
        if primary { return .white }
        return configuration.role == .destructive ? .appBad : .appText
    }

    private var fillColor: Color {
        if primary { return configuration.isPressed ? .appVioletUp : .appViolet }
        return Color.white.opacity(configuration.isPressed ? 0.17 : 0.1)
    }
}

/// A text action that needs no box.
struct PhoneQuietButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        PhoneQuietBody(configuration: configuration)
    }
}

private struct PhoneQuietBody: View {
    let configuration: ButtonStyleConfiguration

    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
        configuration.label
            .font(.subheadline.weight(.semibold))
            .multilineTextAlignment(.center)
            .foregroundStyle(configuration.role == .destructive ? Color.appBad : Color.appAccent)
            .frame(minHeight: 44)
            .contentShape(Rectangle())
            .opacity(!isEnabled ? 0.45 : (configuration.isPressed ? 0.6 : 1))
    }
}

// MARK: - Progress

/// The bar alone, as tall as the frame it is given.
struct PhoneProgressTrack: View {
    let value: Double
    var track: Color = Color.white.opacity(0.2)

    var body: some View {
        GeometryReader { geometry in
            ZStack(alignment: .leading) {
                Capsule().fill(track)
                Capsule()
                    .fill(Color.appMeter)
                    .frame(width: max(geometry.size.height, geometry.size.width * min(1, max(0, value))))
            }
        }
    }
}

/// A thin bar with the time that is left at its end.
struct PhoneProgressLine: View {
    let value: Double
    var label: String?

    var body: some View {
        HStack(spacing: 12) {
            PhoneProgressTrack(value: value)
                .frame(minWidth: 80)
                .frame(height: 4)
            if let label {
                Text(label)
                    .font(.footnote)
                    .monospacedDigit()
                    .foregroundStyle(Color.appMuted)
                    .lineLimit(2)
                    .layoutPriority(1)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Progress")
        .accessibilityValue(["\(Int((value * 100).rounded())) percent", label].compactMap { $0 }.joined(separator: ", "))
    }
}

// MARK: - Pictures

/// The small play mark on a picture.
struct PhonePlayGlyph: View {
    var size: CGFloat = 28

    var body: some View {
        Image(systemName: "play.fill")
            .font(.system(size: size * 0.4, weight: .bold))
            .foregroundStyle(.white)
            .frame(width: size, height: size)
            .background(Color.black.opacity(0.55), in: Circle())
    }
}

/// A 16:9 picture without a frame. A title that only has a poster shows it whole over
/// its own blurred copy.
struct PhoneThumbnail: View {
    let cacheKey: String
    let source: PhoneArtworkSource?
    var isPoster = false
    var progress: Double?
    var playGlyph = false
    var maxPixelSize = 520
    var fallbackIcon = "film"
    var radius: CGFloat = 8

    var body: some View {
        Color.appRaised
            .aspectRatio(16 / 9, contentMode: .fit)
            .overlay {
                if isPoster && source != nil {
                    ZStack {
                        artwork(contentMode: .fill, plate: true)
                            .scaleEffect(1.3)
                            .blur(radius: 14)
                            .overlay(Color.black.opacity(0.45))
                        artwork(contentMode: .fit, plate: false)
                    }
                } else {
                    artwork(contentMode: .fill, plate: true)
                }
            }
            .overlay {
                if playGlyph {
                    PhonePlayGlyph()
                }
            }
            .overlay(alignment: .bottom) {
                if let progress, progress > 0 {
                    PhoneProgressTrack(value: progress, track: Color.black.opacity(0.55))
                        .frame(height: 3)
                        .padding(.horizontal, 6)
                        .padding(.bottom, 5)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: radius, style: .continuous))
            .contentShape(Rectangle())
    }

    private func artwork(contentMode: ContentMode, plate: Bool) -> some View {
        PhoneArtworkView(
            cacheKey: cacheKey,
            source: source,
            fallbackIcon: fallbackIcon,
            maxPixelSize: maxPixelSize,
            contentMode: contentMode,
            plate: plate
        )
    }
}

/// The picture behind the top of a page. It fades into the background and stretches when
/// the page is pulled down. Without a wide picture it shows the title's own poster,
/// blurred and dark.
struct PhoneStagePicture: View {
    struct Art {
        let key: String
        let source: PhoneArtworkSource
    }

    let wide: Art?
    let poster: Art?

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var image: UIImage?
    @State private var blurred = false
    @State private var shownKey: String?

    init(wide: Art?, poster: Art?) {
        self.wide = wide
        self.poster = poster
        let cached = wide.flatMap { PhoneArtworkCache.shared.image(for: $0.key) }
        if let cached {
            _image = State(initialValue: cached)
            _blurred = State(initialValue: cached.size.width < cached.size.height)
        }
    }

    var body: some View {
        Color.appBackground
            .overlay {
                if let image {
                    if blurred {
                        Image(uiImage: image)
                            .resizable()
                            .scaledToFill()
                            .scaleEffect(1.3)
                            .blur(radius: 40)
                            .overlay(Color.black.opacity(0.4))
                            .transition(.opacity)
                    } else {
                        Image(uiImage: image)
                            .resizable()
                            .scaledToFill()
                            .transition(.opacity)
                    }
                }
            }
            .clipped()
            .overlay(fade)
            .animation(reduceMotion ? nil : .easeOut(duration: 0.2), value: image != nil)
            .visualEffect { content, geometry in
                let pull = max(0, geometry.frame(in: .scrollView(axis: .vertical)).minY)
                return content.scaleEffect(1 + pull / max(1, geometry.size.height), anchor: .bottom)
            }
            .allowsHitTesting(false)
            .accessibilityHidden(true)
            .task(id: pictureKey) {
                await load()
            }
    }

    private var pictureKey: String { "\(wide?.key ?? "")|\(poster?.key ?? "")" }

    private var fade: some View {
        LinearGradient(
            stops: [
                .init(color: Color.black.opacity(0.5), location: 0),
                .init(color: Color.black.opacity(0), location: 0.2),
                .init(color: Color.appBackground.opacity(0), location: 0.36),
                .init(color: Color.appBackground.opacity(0.72), location: 0.7),
                .init(color: Color.appBackground, location: 1),
            ],
            startPoint: .top,
            endPoint: .bottom
        )
    }

    private func load() async {
        // Another title: its words are already on screen, so the picture before it leaves at once.
        if shownKey != pictureKey {
            let known = wide.flatMap { PhoneArtworkCache.shared.image(for: $0.key) }
            blurred = known.map { $0.size.width < $0.size.height } ?? false
            image = known
            shownKey = pictureKey
        }
        if let wide {
            let loaded = await PhoneArtworkCache.shared.load(key: wide.key, maxPixelSize: 1800, source: wide.source)
            guard !Task.isCancelled else { return }
            if let loaded {
                // A tall picture stretched over a wide place looks cut, so it is blurred.
                blurred = loaded.size.width < loaded.size.height
                image = loaded
                return
            }
        }
        var fallback: UIImage?
        if let poster {
            fallback = await PhoneArtworkCache.shared.load(key: poster.key, maxPixelSize: 900, source: poster.source)
        }
        guard !Task.isCancelled else { return }
        blurred = true
        image = fallback
    }
}

/// A poster with its title and one line of facts.
struct PhonePosterTile: View {
    let cacheKey: String
    let source: PhoneArtworkSource?
    let title: String
    var facts: String = ""
    var rating: Double?
    var saved = false
    var maxPixelSize = 420

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Color.appRaised
                .aspectRatio(2 / 3, contentMode: .fit)
                .overlay {
                    PhoneArtworkView(cacheKey: cacheKey, source: source, maxPixelSize: maxPixelSize)
                }
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))

            Text(title)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(Color.appText)
                .lineLimit(2)
                .multilineTextAlignment(.leading)

            if saved || rating != nil || !facts.isEmpty {
                HStack(spacing: 4) {
                    if saved {
                        Image(systemName: "bookmark.fill")
                            .accessibilityLabel("In Watchlist")
                    }
                    if rating != nil && !facts.isEmpty {
                        ViewThatFits(in: .horizontal) {
                            factsText(facts).lineLimit(1)
                            factsText("").lineLimit(1)
                        }
                    } else {
                        factsText(facts).lineLimit(1)
                    }
                }
                .font(.footnote)
                .foregroundStyle(Color.appDim)
            }
        }
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private func factsText(_ facts: String) -> Text {
        guard let rating else { return Text(facts) }
        let rest = facts.isEmpty ? "" : " · \(facts)"
        return Text("\(Image(systemName: "star.fill")) \(String(format: "%.1f", rating))\(rest)")
    }
}

// MARK: - Headings, chips, messages

struct PhoneSectionHeader<Trailing: View>: View {
    let title: String
    var identifier: String = ""
    @ViewBuilder var trailing: Trailing

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            Text(title)
                .font(.title3.bold())
                .foregroundStyle(Color.appText)
                .accessibilityAddTraits(.isHeader)
                .accessibilityIdentifier(identifier)
            Spacer(minLength: 0)
            trailing
        }
        .frame(maxWidth: .infinity, minHeight: 32, alignment: .leading)
    }
}

extension PhoneSectionHeader where Trailing == EmptyView {
    init(title: String, identifier: String = "") {
        self.init(title: title, identifier: identifier) { EmptyView() }
    }
}

/// A small muted heading above plain rows.
struct PhoneListHeading: View {
    let title: String

    init(_ title: String) {
        self.title = title
    }

    var body: some View {
        Text(title)
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(Color.appDim)
            .textCase(nil)
    }
}

struct PhoneChip: View {
    let title: String
    let isSelected: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(isSelected ? Color.appText : Color.appMuted)
                .padding(.horizontal, 14)
                .frame(minHeight: 36)
                .background(
                    isSelected ? Color.white.opacity(0.14) : Color.clear,
                    in: RoundedRectangle(cornerRadius: 10, style: .continuous)
                )
                .frame(minHeight: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(PhonePressButtonStyle())
        .accessibilityAddTraits(isSelected ? .isSelected : [])
    }
}

/// Loading, empty and failed: a short title, one sentence, one button.
struct PhoneMessage: View {
    var icon: String?
    let title: String
    var text: String?
    var loading = false
    var actionTitle: String?
    var action: (() -> Void)?

    var body: some View {
        VStack(spacing: 8) {
            if loading {
                ProgressView()
                    .tint(Color.appAccent)
                    .padding(.bottom, 4)
            } else if let icon {
                Image(systemName: icon)
                    .font(.title)
                    .foregroundStyle(Color.appDim)
                    .padding(.bottom, 4)
                    .accessibilityHidden(true)
            }
            Text(title)
                .font(.headline)
                .foregroundStyle(Color.appText)
            if let text {
                Text(text)
                    .font(.subheadline)
                    .foregroundStyle(Color.appMuted)
            }
            if let actionTitle, let action {
                Button(actionTitle, action: action)
                    .buttonStyle(PhonePrimaryButtonStyle(fill: false))
                    .padding(.top, 12)
            }
        }
        .multilineTextAlignment(.center)
        .padding(.horizontal, 32)
        .padding(.vertical, 24)
        .frame(maxWidth: .infinity)
    }
}

/// Feedback and warnings: one line with a small symbol, no box.
struct PhoneNoteLine: View {
    enum Kind {
        case info, success, warning
    }

    let text: String
    var kind: Kind = .info

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: symbol)
                .foregroundStyle(color)
                .accessibilityHidden(true)
            Text(text)
                .foregroundStyle(Color.appMuted)
                .fixedSize(horizontal: false, vertical: true)
        }
        .font(.footnote)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var symbol: String {
        switch kind {
        case .info: "info.circle"
        case .success: "checkmark.circle.fill"
        case .warning: "exclamationmark.triangle.fill"
        }
    }

    private var color: Color {
        switch kind {
        case .info: .appDim
        case .success: .appGood
        case .warning: .appWarning
        }
    }
}

extension View {
    /// A dark fade that starts a little above the words and holds under them, so that a
    /// bright part of a picture never stands behind text, however tall the words are.
    func phoneWordShade() -> some View {
        background(alignment: .top) {
            VStack(spacing: 0) {
                LinearGradient(
                    colors: [Color.appBackground.opacity(0), Color.appBackground.opacity(0.6)],
                    startPoint: .top,
                    endPoint: .bottom
                )
                .frame(height: 96)
                Color.appBackground.opacity(0.6)
            }
            .padding(.top, -96)
            .allowsHitTesting(false)
            .accessibilityHidden(true)
        }
    }
}

/// A soft grey field without an outline.
struct PhoneFieldLook: ViewModifier {
    func body(content: Content) -> some View {
        content
            .padding(.horizontal, 14)
            .frame(minHeight: 50)
            .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}

struct PhoneHairline: View {
    var body: some View {
        Rectangle()
            .fill(Color.appKeyline)
            .frame(height: 1)
            .accessibilityHidden(true)
    }
}

struct PhoneMark: View {
    var size: CGFloat = 28

    var body: some View {
        Image("Omakase Mark")
            .resizable()
            .scaledToFit()
            .frame(width: size, height: size)
            .accessibilityLabel("Omakase Plus")
    }
}
