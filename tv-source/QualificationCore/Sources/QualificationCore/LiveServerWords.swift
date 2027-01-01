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

    private static func plain(_ word: String) -> String? {
        switch word.trimmingCharacters(in: .whitespacesAndNewlines) {
        case "", "Needs setup", "Ready to start":
            nil
        case "Finding episodes", "No source", "Publishing to Plex", "Not in Plex", "Episode found":
            "Not available yet"
        case "Availability unconfirmed":
            "Not checked yet"
        case "New episode found":
            "New episode"
        case let other:
            other
        }
    }
}
