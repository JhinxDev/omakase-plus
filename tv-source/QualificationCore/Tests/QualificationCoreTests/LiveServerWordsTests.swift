import XCTest
@testable import QualificationCore

final class LiveServerWordsTests: XCTestCase {
    func testNotesNeverSayHowATitleIsFetched() {
        for note in ["Finding episodes", "No source", "Publishing to Plex", "Not in Plex", "Episode found"] {
            XCTAssertEqual(LiveServerWords.note(note), "Not available yet", note)
        }
        XCTAssertEqual(LiveServerWords.note("Availability unconfirmed"), "Not checked yet")
        XCTAssertEqual(LiveServerWords.note("New episode found"), "New episode")
    }

    func testNotesThatSayNothingAreLeftOut() {
        XCTAssertNil(LiveServerWords.note(""))
        XCTAssertNil(LiveServerWords.note("Needs setup"))
        XCTAssertNil(LiveServerWords.note("Ready to start"))
        XCTAssertEqual(LiveServerWords.note("Ready to start · 2024"), "2024")
    }

    func testEverythingElseStaysAsItIs() {
        XCTAssertEqual(LiveServerWords.note("S2 E4 · 12 min left"), "S2 E4 · 12 min left")
        XCTAssertEqual(LiveServerWords.feedback("Saved to your Movies watch history without downloading."),
                       "Saved to your Movies watch history.")
        XCTAssertEqual(LiveServerWords.feedback("Added to your watchlist."), "Added to your watchlist.")
    }
}
