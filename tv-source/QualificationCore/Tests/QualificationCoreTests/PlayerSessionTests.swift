import Foundation
import XCTest
@testable import QualificationCore

final class PlayerSessionTests: XCTestCase {
    func testNextEpisodeStaysInTheSameWindow() throws {
        var session = PlayerSession()
        XCTAssertNil(session.showing)
        let first = try pass(episode: 1, media: "a")
        let second = try pass(episode: 2, media: "b")

        session.show(first)
        XCTAssertTrue(session.isShowing(first.mediaID))
        session.show(second)

        XCTAssertNotNil(session.showing, "the window must not close between two episodes")
        XCTAssertTrue(session.isShowing(second.mediaID))
        XCTAssertFalse(session.isShowing(first.mediaID))
        XCTAssertEqual(session.end()?.mediaID, second.mediaID)
    }

    func testClosingHandsThePassOverExactlyOnce() throws {
        var session = PlayerSession()
        let first = try pass(episode: 1, media: "a")
        session.show(first)

        // The system closes the window, then reports that it is gone.
        session.windowClosed()
        XCTAssertNil(session.showing)

        XCTAssertEqual(session.end()?.mediaID, first.mediaID)
        XCTAssertNil(session.end())
        XCTAssertNil(session.showing)
    }

    func testAClosedPlayerDoesNotTakeALateEpisode() throws {
        var session = PlayerSession()
        let first = try pass(episode: 1, media: "a")
        session.show(first)
        session.windowClosed()
        XCTAssertFalse(session.isShowing(first.mediaID))

        session.show(first)
        _ = session.end()
        XCTAssertFalse(session.isShowing(first.mediaID))
    }

    private func pass(episode: Int, media: String) throws -> LiveTestPass {
        let data = try JSONSerialization.data(withJSONObject: [
            "identity": ["library_id": LibraryFixture.libraryID, "domain": "anime",
                         "canonical_id": "9", "season_number": 1, "episode_number": episode,
                         "media_version": LibraryFixture.mediaVersion],
            "title": "Fixture", "media_id": String(repeating: media, count: 32),
            "media_token": String(repeating: "s", count: 43),
            "duration_seconds": 1800, "position_seconds": 0, "expires_in": 1200,
        ])
        let reply = try JSONDecoder().decode(LiveTestReply.self, from: data)
        return try LiveTestPass(reply: reply, origin: FixtureOrigin("https://fixture.example.invalid"))
    }
}
