import CryptoKit
import Foundation
import ImageIO
import UIKit

@MainActor
final class TVArtworkCache {
    static let shared = TVArtworkCache()

    nonisolated private static let diskLimitBytes = 80 * 1024 * 1024

    private let cache: NSCache<NSString, UIImage> = {
        let cache = NSCache<NSString, UIImage>()
        cache.countLimit = 120
        // A full-screen picture takes about 8 MB once decoded.
        cache.totalCostLimit = 96 * 1024 * 1024
        return cache
    }()

    private var inFlight: [String: Task<UIImage?, Never>] = [:]
    private var writesSincePrune = 0

    private static var diskDirectory: URL? {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?
            .appendingPathComponent("OmakaseTVArtwork", isDirectory: true)
    }

    private nonisolated static func diskURL(for key: String, directory: URL) -> URL {
        // "2": pictures kept by versions before 1.4.0 can be a slice of an episode picture where
        // the poster belongs. They are fetched again, and the old files go first when space is short.
        let digest = SHA256.hash(data: Data("2|\(key)".utf8))
        let name = digest.map { String(format: "%02x", $0) }.joined()
        return directory.appendingPathComponent("\(name).img", isDirectory: false)
    }

    func cached(for key: String) -> UIImage? {
        cache.object(forKey: key as NSString)
    }

    func decodeAndStore(_ data: Data, key: String, maxPixelSize: Int) async -> UIImage? {
        if let existing = cache.object(forKey: key as NSString) {
            return existing
        }
        let directory = Self.diskDirectory
        let shouldPrune = writesSincePrune >= 20
        if shouldPrune { writesSincePrune = 0 }
        let image: UIImage? = await Task.detached(priority: .utility) {
            if let directory {
                Self.writeDisk(data: data, key: key, directory: directory, prune: shouldPrune)
            }
            if let cgImage = Self.downsample(data: data, maxPixelSize: maxPixelSize) {
                return UIImage(cgImage: cgImage)
            }
            return UIImage(data: data)
        }.value
        guard let image else { return nil }
        writesSincePrune += 1
        let cost = Int(image.size.width * image.scale * image.size.height * image.scale * 4)
        cache.setObject(image, forKey: key as NSString, cost: max(cost, 1))
        return image
    }

    func load(
        key: String,
        maxPixelSize: Int = 640,
        fetch: @escaping @Sendable () async throws -> Data?
    ) async -> UIImage? {
        if let memoryHit = cached(for: key) {
            return memoryHit
        }
        if let existing = inFlight[key] {
            return await existing.value
        }
        let directory = Self.diskDirectory
        let task = Task<UIImage?, Never> {
            let diskHit: UIImage? = await Task.detached(priority: .userInitiated) {
                if let directory {
                    let url = Self.diskURL(for: key, directory: directory)
                    if let raw = try? Data(contentsOf: url) {
                        if let cg = Self.downsample(data: raw, maxPixelSize: maxPixelSize) {
                            return UIImage(cgImage: cg)
                        }
                        return UIImage(data: raw)
                    }
                }
                return nil
            }.value
            if let diskHit {
                let cost = Int(diskHit.size.width * diskHit.scale * diskHit.size.height * diskHit.scale * 4)
                cache.setObject(diskHit, forKey: key as NSString, cost: max(cost, 1))
                return diskHit
            }
            guard let data = try? await fetch(), !Task.isCancelled else { return nil }
            return await decodeAndStore(data, key: key, maxPixelSize: maxPixelSize)
        }
        inFlight[key] = task
        let result = await task.value
        inFlight.removeValue(forKey: key)
        return result
    }

    func prefetch(_ items: [(key: String, maxPixelSize: Int, fetch: @Sendable () async throws -> Data?)]) {
        let pending = items.filter { cached(for: $0.key) == nil }
        guard !pending.isEmpty else { return }
        Task(priority: .utility) {
            await withTaskGroup(of: Void.self) { group in
                var iterator = pending.makeIterator()
                for _ in 0..<4 {
                    guard let next = iterator.next() else { break }
                    group.addTask { [weak self] in
                        _ = await self?.load(key: next.key, maxPixelSize: next.maxPixelSize, fetch: next.fetch)
                    }
                }
                while await group.next() != nil {
                    guard let next = iterator.next() else { continue }
                    group.addTask { [weak self] in
                        _ = await self?.load(key: next.key, maxPixelSize: next.maxPixelSize, fetch: next.fetch)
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

    nonisolated private static func writeDisk(data: Data, key: String, directory: URL, prune: Bool) {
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

    nonisolated private static func downsample(data: Data, maxPixelSize: Int) -> CGImage? {
        guard let source = CGImageSourceCreateWithData(
            data as CFData,
            [kCGImageSourceShouldCache: false] as CFDictionary
        ) else { return nil }
        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: max(64, maxPixelSize),
        ]
        return CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
    }
}
