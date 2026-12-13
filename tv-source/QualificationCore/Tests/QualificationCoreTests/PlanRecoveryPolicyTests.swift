import XCTest
@testable import QualificationCore

final class PlanRecoveryPolicyTests: XCTestCase {
    func testFirstExpiryReopensAtTheLastReliablePosition() {
        var policy = PlanExpiryRecovery()
        let action = policy.action(mediaID: "d" + String(repeating: "0", count: 31),
                                   lastReliablePosition: 612.5, keepPaused: true)
        XCTAssertEqual(action, .reopen(position: 612.5, keepPaused: true))
        XCTAssertTrue(policy.hasRecovered(mediaID: "d" + String(repeating: "0", count: 31)))
    }

    func testSecondExpiryForTheSamePassIsReportedInsteadOfReopened() {
        var policy = PlanExpiryRecovery()
        let id = String(repeating: "a", count: 32)
        _ = policy.action(mediaID: id, lastReliablePosition: 90, keepPaused: false)
        XCTAssertEqual(policy.action(mediaID: id, lastReliablePosition: 90, keepPaused: false),
                       .report(PlanExpiryRecovery.repeatedMessage))
    }

    func testAReplacementPassGetsItsOwnSingleAttempt() {
        var policy = PlanExpiryRecovery()
        _ = policy.action(mediaID: String(repeating: "a", count: 32),
                          lastReliablePosition: 30, keepPaused: false)
        let next = policy.action(mediaID: String(repeating: "b", count: 32),
                                 lastReliablePosition: 0, keepPaused: false)
        XCTAssertEqual(next, .reopen(position: 0, keepPaused: false))
    }

    func testUnknownPositionRecoversFromTheStartWithoutInventingATimestamp() {
        var policy = PlanExpiryRecovery()
        XCTAssertEqual(policy.action(mediaID: String(repeating: "c", count: 32),
                                     lastReliablePosition: nil, keepPaused: false),
                       .reopen(position: 0, keepPaused: false))
        XCTAssertEqual(policy.action(mediaID: String(repeating: "d", count: 32),
                                     lastReliablePosition: .nan, keepPaused: true),
                       .reopen(position: 0, keepPaused: true))
        XCTAssertEqual(policy.action(mediaID: String(repeating: "e", count: 32),
                                     lastReliablePosition: -12, keepPaused: false),
                       .reopen(position: 0, keepPaused: false))
    }

    func testPauseIntentIsCarriedIntoTheReopen() {
        var policy = PlanExpiryRecovery()
        XCTAssertEqual(policy.action(mediaID: String(repeating: "f", count: 32),
                                     lastReliablePosition: 45, keepPaused: true),
                       .reopen(position: 45, keepPaused: true))
    }

    func testRecoverablePassLossRecognizesMidPlaybackMissingPassCodes() {
        for failure in [
            EngineFailure(kind: .media, code: "avfoundation:-12938"),
            EngineFailure(kind: .media, code: "osstatus:-12938"),
            EngineFailure(kind: .unknown, code: "other:-12938"),
            EngineFailure(kind: .network, code: "network:-1100"),
            EngineFailure(kind: .network, code: "network:-1008"),
            EngineFailure(kind: .network, code: "network:404"),
            EngineFailure(kind: .network, code: "network:410"),
        ] {
            XCTAssertTrue(
                PlanExpiryRecovery.isRecoverablePassLoss(failure),
                "Expected recoverable pass loss for \(failure.code)"
            )
        }

        for failure in [
            EngineFailure(kind: .media, code: "avfoundation:-11800"),
            EngineFailure(kind: .network, code: "network:-1009"),
            EngineFailure(kind: .unknown, code: "none"),
            EngineFailure(kind: .media, code: "osstatus:-12894"),
        ] {
            XCTAssertFalse(
                PlanExpiryRecovery.isRecoverablePassLoss(failure),
                "Expected non-recoverable failure for \(failure.code)"
            )
        }
    }

    func testMidPlaybackPassLossRecoversOnceAtLastReliablePositionThenReports() {
        var policy = PlanExpiryRecovery()
        let firstPass = String(repeating: "1", count: 32)
        let failure = EngineFailure(kind: .media, code: "avfoundation:-12938")
        XCTAssertTrue(PlanExpiryRecovery.isRecoverablePassLoss(failure))
        XCTAssertEqual(
            policy.action(mediaID: firstPass, lastReliablePosition: 249.674, keepPaused: false),
            .reopen(position: 249.674, keepPaused: false)
        )
        XCTAssertEqual(
            policy.action(mediaID: firstPass, lastReliablePosition: 251.0, keepPaused: false),
            .report(PlanExpiryRecovery.repeatedMessage)
        )

        let replacementPass = String(repeating: "2", count: 32)
        XCTAssertEqual(
            policy.action(mediaID: replacementPass, lastReliablePosition: 249.674, keepPaused: false),
            .reopen(position: 249.674, keepPaused: false)
        )
    }

    func testBackgroundReturnPolicyKeepsFreshShortBackgroundPasses() {
        XCTAssertFalse(
            BackgroundReturnPolicy.shouldReturnToMediaPage(
                backgroundDuration: 30,
                passExpiresIn: 1800
            )
        )
    }

    func testBackgroundReturnPolicyReturnsToMediaPageAfterStaleBackgroundOrExpiringPass() {
        XCTAssertTrue(
            BackgroundReturnPolicy.shouldReturnToMediaPage(
                backgroundDuration: BackgroundReturnPolicy.staleBackgroundInterval,
                passExpiresIn: 1800
            )
        )
        XCTAssertTrue(
            BackgroundReturnPolicy.shouldReturnToMediaPage(
                backgroundDuration: 86_400,
                passExpiresIn: 1800
            )
        )
        XCTAssertTrue(
            BackgroundReturnPolicy.shouldReturnToMediaPage(
                backgroundDuration: 10,
                passExpiresIn: BackgroundReturnPolicy.passExpiryBuffer
            )
        )
        XCTAssertTrue(
            BackgroundReturnPolicy.shouldReturnToMediaPage(
                backgroundDuration: 10,
                passExpiresIn: -3600
            )
        )
    }
}
