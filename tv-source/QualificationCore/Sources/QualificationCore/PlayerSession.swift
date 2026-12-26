import Foundation

/// One viewing session in a full-screen player.
///
/// The player's window has to stay the same window when the episode changes. A window tied
/// to the episode closes when the next episode replaces it, and closing ends whatever is
/// playing, which is then the new episode. So the window asks only whether anything is on
/// show, and the episode is swapped inside it.
public struct PlayerSession: Sendable {
    /// The episode in the window, or nil when no window should be on screen.
    public private(set) var showing: LiveTestPass?
    /// The server pass this session still has to give back.
    private var held: LiveTestPass?

    public init() {}

    /// Start watching, or put another episode into the window that is already open.
    public mutating func show(_ pass: LiveTestPass) {
        showing = pass
        held = pass
    }

    /// True while the window still shows this episode. Check it before swapping in a
    /// replacement that had to be fetched first, and before acting on a late report from an
    /// episode that may already be gone.
    public func isShowing(_ mediaID: String) -> Bool { showing?.mediaID == mediaID }

    /// The system closed the window. The pass is still held until `end()` hands it over.
    public mutating func windowClosed() { showing = nil }

    /// End the session. Returns the pass to stop on the server, and returns it only once.
    public mutating func end() -> LiveTestPass? {
        defer {
            showing = nil
            held = nil
        }
        return held
    }
}
