import XCTest
@testable import QualificationCore

final class TrackDraftTests: XCTestCase {
    private func draft(_ status: String?, _ progress: Int?, kind: String = "anime",
                       rating: Double? = nil) -> LiveTrackDraft {
        LiveTrackDraft(kind: kind, state: LiveWatchState(watchStatus: status, progress: progress), rating: rating)
    }

    func testNothingIsChosenForATitleWithoutAStatus() {
        for word in [nil, "unwatched", "unknown"] {
            let opened = draft(word, nil, kind: "movie")
            XCTAssertNil(opened.status)
            XCTAssertNotNil(opened.blocker(kind: "movie", episodeTotal: nil))
        }
        XCTAssertEqual(draft("watching", 3).status, .watching)
        XCTAssertNil(draft("paused", nil, kind: "tv").status, "television has no paused")
    }

    func testAnAnimeIsNotSavedWithoutAnEpisodeCount() {
        var opened = draft("watching", nil)
        XCTAssertNotNil(opened.blocker(kind: "anime", episodeTotal: 12))
        opened.choose(.planned, episodeTotal: 12)
        XCTAssertNil(opened.blocker(kind: "anime", episodeTotal: 12))
        opened.choose(.completed, episodeTotal: 12)
        XCTAssertEqual(opened.progress, 12)
        XCTAssertNil(opened.blocker(kind: "anime", episodeTotal: 12))
        XCTAssertNotNil(draft("completed", nil).blocker(kind: "anime", episodeTotal: nil))
        XCTAssertNil(draft("watching", nil, kind: "tv").blocker(kind: "tv", episodeTotal: nil))
    }

    func testNewerServerStateFillsOnlyWhatWasNotChanged() {
        let opened = draft("watching", 3)
        var shown = opened
        shown.progress = 4
        shown.refresh(from: draft("completed", 12, rating: 9), opened: opened)
        XCTAssertEqual(shown.status, .completed)
        XCTAssertEqual(shown.progress, 4, "what the person typed stays")
        XCTAssertEqual(shown.score, 9)

        var untouched = opened
        untouched.refresh(from: draft(nil, nil), opened: opened)
        XCTAssertEqual(untouched, opened)
    }

    func testAPauseIsNotUndoneByALibraryThatCannotSayIt() {
        let opened = draft("paused", 3)
        var shown = opened
        shown.refresh(from: draft("watching", 3), opened: opened)
        XCTAssertEqual(shown.status, .paused)
        shown.refresh(from: draft("watching", 5), opened: opened)
        XCTAssertEqual(shown.status, .watching, "more was watched since")
        XCTAssertEqual(shown.progress, 5)
    }
}
