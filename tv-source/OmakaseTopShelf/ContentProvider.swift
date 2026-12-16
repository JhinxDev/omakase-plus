import Foundation
import TVServices

final class ContentProvider: TVTopShelfContentProvider {
    override func loadTopShelfContent(completionHandler: @escaping (TVTopShelfContent?) -> Void) {
        guard let store = TVTopShelfStore.shared(), let snapshot = store.snapshot() else {
            completionHandler(nil)
            return
        }

        var sectionOrder: [String] = []
        var grouped: [String: [TVTopShelfSectionedItem]] = [:]
        for card in snapshot.cards {
            let artwork = store.artworkURL(for: card)
            guard let url = card.link.url, FileManager.default.fileExists(atPath: artwork.path) else {
                continue
            }
            let item = TVTopShelfSectionedItem(identifier: card.id.uuidString)
            if card.action == .resume, let subtitle = card.subtitle, !subtitle.isEmpty {
                item.title = "\(card.title) · \(subtitle)"
            } else {
                item.title = card.title
            }
            item.imageShape = card.action == .resume ? .hdtv : .poster
            item.setImageURL(artwork, for: [.screenScale1x, .screenScale2x])
            item.expirationDate = snapshot.expiresAt
            let destination = TVTopShelfAction(url: url)
            item.displayAction = destination
            if card.action == .resume {
                item.playAction = destination
                if let progress = card.progress, (0...1).contains(progress) {
                    item.playbackProgress = progress
                }
            }
            let sectionTitle = card.sectionTitle ?? card.action.sectionTitle
            if grouped[sectionTitle] == nil {
                sectionOrder.append(sectionTitle)
            }
            grouped[sectionTitle, default: []].append(item)
        }
        let sections: [TVTopShelfItemCollection<TVTopShelfSectionedItem>] = sectionOrder.compactMap { title in
            guard let items = grouped[title], !items.isEmpty else { return nil }
            let section = TVTopShelfItemCollection(items: items)
            section.title = title
            return section
        }
        completionHandler(sections.isEmpty ? nil : TVTopShelfSectionedContent(sections: sections))
    }
}
