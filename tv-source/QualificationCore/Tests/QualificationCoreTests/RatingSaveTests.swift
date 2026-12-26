import XCTest
@testable import QualificationCore

final class RatingSaveTests: XCTestCase {
    func testARatingCarriesTheCurrentStatusAndNeverMarksCompleted() {
        for status in [LiveTrackStatus.watching, .paused, .dropped, .completed] {
            let state = LiveWatchState(status: status, progress: 5)
            XCTAssertEqual(LiveRatingPlan.keeping(state, kind: "anime", episodeTotal: 12),
                           .send(status: status, progress: 5))
        }
        for kind in ["movie", "tv"] {
            XCTAssertEqual(LiveRatingPlan.keeping(LiveWatchState(status: .watching, progress: 3),
                                                  kind: kind, episodeTotal: nil),
                           .send(status: .watching, progress: nil))
        }
    }

    func testARatingThatWouldChangeSomethingElseIsNotSent() {
        for state in [LiveWatchState(watchStatus: "unwatched"), LiveWatchState(watchStatus: nil),
                      LiveWatchState(watchStatus: "unknown"), LiveWatchState(watchStatus: "planned", progress: 0),
                      LiveWatchState(watchStatus: "not_for_me")] {
            XCTAssertEqual(LiveRatingPlan.keeping(state, kind: "anime", episodeTotal: 12),
                           .refuse(LiveRatingPlan.markFirst))
        }
        // Without the episode count the server would store zero.
        XCTAssertEqual(LiveRatingPlan.keeping(LiveWatchState(status: .watching), kind: "anime", episodeTotal: 12),
                       .refuse(LiveRatingPlan.progressUnknown))
        XCTAssertEqual(LiveRatingPlan.keeping(LiveWatchState(status: .completed), kind: "anime", episodeTotal: nil),
                       .refuse(LiveRatingPlan.progressUnknown))
        XCTAssertEqual(LiveRatingPlan.keeping(LiveWatchState(status: .completed), kind: "anime", episodeTotal: 12),
                       .send(status: .completed, progress: nil))
    }

    func testASaveUpdatesTheKnownState() {
        let before = LiveWatchState(status: nil, progress: 4)
        let marked = before.updated(by: LiveTrackResult(status: "ok", watchStatus: "completed", progress: 12,
                                                        detail: "Saved."))
        XCTAssertEqual(marked, LiveWatchState(status: .completed, progress: 12))
        // A reply without these fields leaves them alone.
        XCTAssertEqual(marked.updated(by: LiveTrackResult(status: "ok", detail: "Saved.")), marked)
    }
}
