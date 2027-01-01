import Foundation

/// The server's library words include how a title is being fetched. The apps show none of that;
/// they only say what matters for watching.
public enum LiveServerWords {
    /// What the apps show for a note. Nil when the note says nothing about watching.
    public static func note(_ text: String) -> String? {
        let parts = text.components(separatedBy: " · ").compactMap(plain)
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    /// The server's confirmation, without its words about fetching titles.
    public static func feedback(_ text: String) -> String {
        text.replacingOccurrences(of: " without downloading", with: "")
    }

    /// One sentence for catalogs that did not answer. The server explains it in the words of its
    /// own connections, and those can only be changed on the web.
    public static func incomplete(_ warnings: [LiveRecommendationsPage.Warning]) -> String? {
        let labels = warnings.map(\.label).filter { !$0.isEmpty }
        guard !warnings.isEmpty else { return nil }
        let names = labels.isEmpty ? "This list" : labels.formatted(.list(type: .and).locale(Locale(identifier: "en_US")))
        return "\(names) may be incomplete right now."
    }

    private static func plain(_ word: String) -> String? {
        let text = word.trimmingCharacters(in: .whitespacesAndNewlines)
        if let found = text.wholeMatch(of: /(Episode \d+) found/) { return String(found.1) }
        if let visible = text.wholeMatch(of: /(\d+ of \d+) visible/) { return "\(visible.1) ready" }
        return switch text {
        case "", "Needs setup", "Ready to start":
            nil
        case "Finding episodes", "No source", "No media source found", "Publishing to Plex", "Not in Plex",
             "Episode found":
            "Not available yet"
        case "Availability unconfirmed", "Plex availability unconfirmed":
            "Not checked yet"
        case "New episode found":
            "New episode"
        case let other:
            other
        }
    }
}
