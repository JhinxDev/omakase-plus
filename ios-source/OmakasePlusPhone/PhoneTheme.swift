import CryptoKit
import ImageIO
import QualificationCore
import SwiftUI
import UIKit

// The web tokens as sRGB (DESIGN.md, "iPhone and Apple TV").
extension Color {
    static let appBackground = Color(omakaseHex: 0x0B0A0F)
    static let appSurface = Color(omakaseHex: 0x14131A)
    static let appRaised = Color(omakaseHex: 0x1D1C25)
    static let appHigh = Color(omakaseHex: 0x292732)
    static let appKeyline = Color.white.opacity(0.085)
    static let appText = Color(omakaseHex: 0xF4F4F8)
    static let appMuted = Color(omakaseHex: 0xC2C1CB)
    static let appDim = Color(omakaseHex: 0x9B99A7)
    /// The one button for the next step.
    static let appViolet = Color(omakaseHex: 0x6D44D1)
    static let appVioletUp = Color(omakaseHex: 0x7C53E5)
    /// Lilac marks what can be pressed or is chosen.
    static let appAccent = Color(omakaseHex: 0xC6B6FD)
    static let appMeter = Color(omakaseHex: 0xA287FE)
    static let appGood = Color(omakaseHex: 0x6CD79D)
    static let appWarning = Color(omakaseHex: 0xF3C264)
    static let appBad = Color(omakaseHex: 0xFC7E78)

    private init(omakaseHex value: UInt32) {
        self.init(
            .sRGB,
            red: Double((value >> 16) & 0xFF) / 255,
            green: Double((value >> 8) & 0xFF) / 255,
            blue: Double(value & 0xFF) / 255
        )
    }
}

@MainActor
final class PhoneArtworkCache {
    static let shared = PhoneArtworkCache()

    nonisolated private static let diskLimitBytes = 150 * 1024 * 1024

    private let cache: NSCache<NSString, UIImage> = {
        let store = NSCache<NSString, UIImage>()
        store.countLimit = 220
        store.totalCostLimit = 72 * 1024 * 1024
        return store
    }()

    private var inFlight: [String: Task<UIImage?, Never>] = [:]
    private var writesSincePrune = 0

    private static var diskDirectory: URL? {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?
            .appendingPathComponent("OmakaseArtwork", isDirectory: true)
    }

    private nonisolated static func diskURL(for key: String, directory: URL) -> URL {
        // "2": pictures kept by versions before 1.4.0 can be a slice of an episode picture where
        // the poster belongs. They are fetched again, and the old files go first when space is short.
        let digest = SHA256.hash(data: Data("2|\(key)".utf8))
        let name = digest.map { String(format: "%02x", $0) }.joined()
        return directory.appendingPathComponent("\(name).img", isDirectory: false)
    }

    func image(for key: String) -> UIImage? {
        cache.object(forKey: key as NSString)
    }

    func store(_ image: UIImage, for key: String) {
        let bytes = Int(image.size.width * image.size.height * image.scale * image.scale * 4)
        cache.setObject(image, forKey: key as NSString, cost: max(1, bytes))
    }

    func load(key: String, maxPixelSize: Int = 640, source: PhoneArtworkSource) async -> UIImage? {
        if let memoryHit = image(for: key) {
            return memoryHit
        }
        if let existing = inFlight[key] {
            return await existing.value
        }
        let directory = Self.diskDirectory
        let shouldPrune = writesSincePrune >= 24
        if shouldPrune { writesSincePrune = 0 }
        let task = Task<UIImage?, Never> {
            let decoded: UIImage? = await Task.detached(priority: .userInitiated) {
                if let directory {
                    let fileURL = Self.diskURL(for: key, directory: directory)
                    if let cachedData = try? Data(contentsOf: fileURL),
                       let diskImage = Self.decodeImage(from: cachedData, maxPixelSize: maxPixelSize) {
                        return diskImage
                    }
                }
                return nil
            }.value
            if let decoded {
                store(decoded, for: key)
                return decoded
            }
            guard let data = try? await source.fetch(), !Task.isCancelled else { return nil }
            let rendered = await Task.detached(priority: .userInitiated) {
                if let directory {
                    Self.writeDisk(data: data, key: key, directory: directory, prune: shouldPrune)
                }
                return Self.decodeImage(from: data, maxPixelSize: maxPixelSize)
            }.value
            if let rendered {
                writesSincePrune += 1
                store(rendered, for: key)
            }
            return rendered
        }
        inFlight[key] = task
        let result = await task.value
        inFlight.removeValue(forKey: key)
        return result
    }

    func prefetch(_ items: [(key: String, maxPixelSize: Int, source: PhoneArtworkSource)]) {
        let pending = items.filter { image(for: $0.key) == nil }
        guard !pending.isEmpty else { return }
        Task(priority: .utility) {
            await withTaskGroup(of: Void.self) { group in
                var iterator = pending.makeIterator()
                for _ in 0..<6 {
                    guard let next = iterator.next() else { break }
                    group.addTask { [weak self] in
                        _ = await self?.load(key: next.key, maxPixelSize: next.maxPixelSize, source: next.source)
                    }
                }
                while await group.next() != nil {
                    guard let next = iterator.next() else { continue }
                    group.addTask { [weak self] in
                        _ = await self?.load(key: next.key, maxPixelSize: next.maxPixelSize, source: next.source)
                    }
                }
            }
        }
    }

    func clear() {
        for task in inFlight.values {
            task.cancel()
        }
        inFlight.removeAll()
        cache.removeAllObjects()
        if let directory = Self.diskDirectory {
            Task.detached(priority: .utility) {
                try? FileManager.default.removeItem(at: directory)
            }
        }
    }

    private nonisolated static func writeDisk(data: Data, key: String, directory: URL, prune: Bool) {
        let fm = FileManager.default
        try? fm.createDirectory(at: directory, withIntermediateDirectories: true)
        let target = diskURL(for: key, directory: directory)
        try? data.write(to: target, options: .atomic)
        guard prune,
              let files = try? fm.contentsOfDirectory(
                  at: directory,
                  includingPropertiesForKeys: [.fileSizeKey, .contentModificationDateKey],
                  options: .skipsHiddenFiles
              ) else { return }
        var entries: [(url: URL, size: Int, date: Date)] = []
        var total = 0
        for file in files {
            guard let values = try? file.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey]),
                  let size = values.fileSize else { continue }
            total += size
            entries.append((file, size, values.contentModificationDate ?? .distantPast))
        }
        guard total > diskLimitBytes else { return }
        entries.sort { $0.date < $1.date }
        for entry in entries where total > diskLimitBytes {
            try? fm.removeItem(at: entry.url)
            total -= entry.size
        }
    }

    nonisolated static func decodeImage(from data: Data, maxPixelSize: Int) -> UIImage? {
        let sourceOptions: [CFString: Any] = [kCGImageSourceShouldCache: false]
        guard let source = CGImageSourceCreateWithData(data as CFData, sourceOptions as CFDictionary) else {
            return UIImage(data: data)
        }
        let thumbOptions: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: max(64, maxPixelSize),
        ]
        if let cgImage = CGImageSourceCreateThumbnailAtIndex(source, 0, thumbOptions as CFDictionary) {
            return UIImage(cgImage: cgImage)
        }
        return UIImage(data: data)
    }
}

enum PhoneArtworkSource: Sendable {
    case home(LiveLibraryClient, String)
    case entry(LiveLibraryClient, LiveLibraryEntry, Bool)
    case details(LiveLibraryClient, String)
    case recommendation(LiveLibraryClient, LiveRecommendation)

    func fetch() async throws -> Data? {
        switch self {
        case .home(let client, let path):
            return try await client.homeArtwork(path)
        case .entry(let client, let entry, let banner):
            return try await client.artwork(entry, banner: banner)
        case .details(let client, let path):
            return try await client.detailsArtwork(path: path)
        case .recommendation(let client, let card):
            return try await client.recommendationArtwork(card)
        }
    }
}

struct PhonePressButtonStyle: ButtonStyle {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed && !reduceMotion ? 0.96 : 1)
            .opacity(configuration.isPressed ? 0.92 : 1)
            .animation(reduceMotion ? nil : .spring(duration: 0.22, bounce: 0.0), value: configuration.isPressed)
    }
}

struct PhoneGlassGroup<Content: View>: View {
    let spacing: CGFloat
    @ViewBuilder let content: () -> Content

    init(spacing: CGFloat = 8, @ViewBuilder content: @escaping () -> Content) {
        self.spacing = spacing
        self.content = content
    }

    var body: some View {
        if #available(iOS 26, *) {
            GlassEffectContainer(spacing: spacing) {
                content()
            }
        } else {
            content()
        }
    }
}

extension View {
    @ViewBuilder
    func phoneGlassControl<S: InsettableShape>(
        in shape: S,
        tint: Color? = nil,
        interactive: Bool = true
    ) -> some View {
        if #available(iOS 26, *) {
            let base = tint.map { Glass.regular.tint($0) } ?? Glass.regular
            let style = interactive ? base.interactive() : base
            glassEffect(style, in: shape)
        } else {
            background(.ultraThinMaterial, in: shape)
                .overlay(shape.strokeBorder(Color.white.opacity(0.18), lineWidth: 0.75))
        }
    }

    /// List pages keep a solid bar, so rows never show through its words.
    @ViewBuilder
    func phoneListBar() -> some View {
        if #available(iOS 26, *) {
            scrollEdgeEffectStyle(.hard, for: .top)
                .toolbarBackground(Color.appBackground, for: .navigationBar)
        } else {
            toolbarBackground(Color.appBackground, for: .navigationBar)
        }
    }

    /// Pages that open with a picture keep the bar clear until the picture has scrolled away.
    /// Apply it before the page ignores the top safe area; `height` is that area's height.
    func phonePictureBar(solid: Bool, height: CGFloat) -> some View {
        modifier(PhonePictureBarModifier(solid: solid, height: height))
    }

    /// The tint of a sheet's Save or Done. Lilac reads on the bar's button on every system.
    func phoneConfirmTint() -> some View {
        tint(Color.appAccent)
    }

    /// Home carries the Omakase mark at the left, before the demo button.
    @ViewBuilder
    func phoneHomeLeadingToolbar(store: PhoneSessionStore) -> some View {
        if #available(iOS 26, *) {
            toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    PhoneMark()
                }
                .sharedBackgroundVisibility(.hidden)
                if store.isDemoMode {
                    ToolbarItem(placement: .topBarLeading) {
                        PhoneDemoButton(store: store)
                    }
                }
            }
        } else {
            toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    PhoneMark()
                }
                if store.isDemoMode {
                    ToolbarItem(placement: .topBarLeading) {
                        PhoneDemoButton(store: store)
                    }
                }
            }
        }
    }

    func phoneDemoToolbar(store: PhoneSessionStore) -> some View {
        modifier(PhoneDemoToolbarModifier(store: store))
    }
}

private struct PhonePictureBarModifier: ViewModifier {
    let solid: Bool
    let height: CGFloat

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func body(content: Content) -> some View {
        clear(content)
            .overlay(alignment: .top) {
                LinearGradient(
                    stops: [
                        .init(color: Color.appBackground, location: 0),
                        .init(color: Color.appBackground, location: 0.86),
                        .init(color: Color.appBackground.opacity(0), location: 1),
                    ],
                    startPoint: .top,
                    endPoint: .bottom
                )
                .frame(height: height + 16)
                .opacity(solid ? 1 : 0)
                .animation(reduceMotion ? nil : .easeOut(duration: 0.2), value: solid)
                .allowsHitTesting(false)
                .accessibilityHidden(true)
            }
    }

    /// The system's own bar background would show the page through; the shade replaces it.
    @ViewBuilder
    private func clear(_ content: Content) -> some View {
        if #available(iOS 26, *) {
            content.scrollEdgeEffectHidden(true, for: .top)
        } else {
            content.toolbarBackground(.hidden, for: .navigationBar)
        }
    }
}

private struct PhoneDemoButton: View {
    let store: PhoneSessionStore

    var body: some View {
        Button {
            Task { await store.exitDemoMode(toOnboarding: true) }
        } label: {
            Label("Demo", systemImage: "play.tv")
                .font(.caption.weight(.semibold))
                .lineLimit(1)
                .fixedSize()
        }
        .tint(Color.appAccent)
        .accessibilityLabel("Demo Mode, Connect Server")
        .accessibilityIdentifier("phone.demo.connectServer")
    }
}

private struct PhoneDemoToolbarModifier: ViewModifier {
    let store: PhoneSessionStore

    func body(content: Content) -> some View {
        content.toolbar {
            if store.isDemoMode {
                ToolbarItem(placement: .topBarLeading) {
                    PhoneDemoButton(store: store)
                }
            }
        }
    }
}

struct PhoneArtworkView: View {
    let cacheKey: String
    let source: PhoneArtworkSource?
    let fallbackIcon: String
    let maxPixelSize: Int
    let contentMode: ContentMode
    let plate: Bool

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.displayScale) private var displayScale
    @State private var image: UIImage?

    init(
        cacheKey: String,
        source: PhoneArtworkSource?,
        fallbackIcon: String = "film",
        maxPixelSize: Int = 640,
        contentMode: ContentMode = .fill,
        plate: Bool = true
    ) {
        self.cacheKey = cacheKey
        self.source = source
        self.fallbackIcon = fallbackIcon
        self.maxPixelSize = maxPixelSize
        self.contentMode = contentMode
        self.plate = plate
        _image = State(initialValue: PhoneArtworkCache.shared.image(for: cacheKey))
    }

    var body: some View {
        Rectangle()
            .fill(plate ? Color.appRaised : Color.clear)
            .overlay {
                if let image {
                    if contentMode == .fit {
                        Image(uiImage: image)
                            .resizable()
                            .scaledToFit()
                            .transition(.opacity)
                    } else {
                        Image(uiImage: image)
                            .resizable()
                            .scaledToFill()
                            .transition(.opacity)
                    }
                } else {
                    Image(systemName: fallbackIcon)
                        .font(.title3)
                        .foregroundStyle(Color.appDim.opacity(0.5))
                        .accessibilityHidden(true)
                }
            }
            .clipped()
            .animation(reduceMotion ? nil : .easeOut(duration: 0.16), value: image != nil)
            .task(id: "\(cacheKey):\(Int(displayScale.rounded()))") {
                if let cached = PhoneArtworkCache.shared.image(for: cacheKey) {
                    image = cached
                    return
                }
                image = nil
                guard let source else { return }
                let scaleFactor = min(3, max(1, Int(displayScale.rounded())))
                let targetPixels = min(1920, maxPixelSize * scaleFactor / 2)
                let loaded = await PhoneArtworkCache.shared.load(
                    key: cacheKey,
                    maxPixelSize: targetPixels,
                    source: source
                )
                guard !Task.isCancelled, let loaded else { return }
                image = loaded
            }
    }
}
