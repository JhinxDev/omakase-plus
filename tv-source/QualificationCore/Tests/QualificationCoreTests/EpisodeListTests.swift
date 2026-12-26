import XCTest
@testable import QualificationCore

final class EpisodeListTests: XCTestCase {
    func testPlayPicksTheEpisodeBeingWatchedThenTheFirstUnwatched() {
        let list = [episode(1, watched: true), episode(2, watched: false),
                    episode(3, watched: false, progress: 0.4), episode(4, watched: false)]
        XCTAssertEqual(LiveEpisodeList.unfinished(in: list)?.id, "3")
        XCTAssertEqual(LiveEpisodeList.unfinished(in: Array(list.prefix(2)))?.id, "2")
    }

    func testNothingIsLeftWhenEveryPlayableEpisodeIsWatched() {
        let list = [episode(1, watched: true), episode(2, watched: false, playable: false)]
        XCTAssertNil(LiveEpisodeList.unfinished(in: list))
        XCTAssertNil(LiveEpisodeList.unfinished(in: []))
    }

    private func episode(_ number: Int, watched: Bool, progress: Double? = nil,
                         playable: Bool = true) -> LiveLibraryEntry {
        LiveLibraryEntry(homeTitleID: String(number), title: "Episode \(number)", note: "S1 E\(number)",
                         watchPath: playable ? "/plus/watch/7/\(number)" : nil,
                         progress: progress, watched: watched)
    }
}
