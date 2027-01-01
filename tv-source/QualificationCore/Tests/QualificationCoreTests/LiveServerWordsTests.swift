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

    func testLongerNotesAreCleanedPartByPart() {
        XCTAssertEqual(LiveServerWords.note("Publishing to Plex · 3 of 12 visible"), "Not available yet · 3 of 12 ready")
        XCTAssertEqual(LiveServerWords.note("No media source found · 3 episodes missing"),
                       "Not available yet · 3 episodes missing")
        XCTAssertEqual(LiveServerWords.note("Episode 5 found · Plex availability unconfirmed"),
                       "Episode 5 · Not checked yet")
    }

    func testCatalogsThatDidNotAnswerAreNamedWithoutTheServersReason() {
        typealias Warning = LiveRecommendationsPage.Warning
        XCTAssertNil(LiveServerWords.incomplete([]))
        XCTAssertEqual(LiveServerWords.incomplete([Warning(kind: "tv", label: "TV shows", detail: "Internal words")]),
                       "TV shows may be incomplete right now.")
        XCTAssertEqual(LiveServerWords.incomplete([Warning(kind: "anime", label: "Anime", detail: "a"),
                                                   Warning(kind: "movies", label: "Movies", detail: "b")]),
                       "Anime and Movies may be incomplete right now.")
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
