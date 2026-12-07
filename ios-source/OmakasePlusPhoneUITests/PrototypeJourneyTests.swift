import XCTest

final class PrototypeJourneyTests: XCTestCase {
    override func setUpWithError() throws { continueAfterFailure = false }

    @MainActor
    func testSyntheticBrowsePlaybackSeekAndScopedSessionResume() throws {
        let app = XCUIApplication()
        app.launchArguments = ["-OmakaseSyntheticPrototype"]
        app.launch()
        XCTAssertTrue(app.staticTexts["prototypeNotice"].waitForExistence(timeout: 10))
        app.buttons["title-movie"].tap()
        app.buttons["playClip"].tap()
        let state = app.staticTexts["playbackState"]
        let advancing = NSPredicate(format: "label == %@", "Playback advancing")
        expectation(for: advancing, evaluatedWith: state)
        waitForExpectations(timeout: 15)
        app.buttons["seekForward"].tap()
        let position = app.staticTexts["playbackPosition"]
        let seeked = NSPredicate { _, _ in
            let value = Int(position.label.components(separatedBy: " ").dropFirst().first ?? "") ?? 0
            return value >= 5
        }
        expectation(for: seeked, evaluatedWith: position)
        waitForExpectations(timeout: 10)
        app.buttons["stopPlayback"].tap()
        XCTAssertTrue(app.buttons["playClip"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.buttons["playClip"].label, "Resume synthetic clip")
        app.buttons["playClip"].tap()
        expectation(for: seeked, evaluatedWith: position)
        waitForExpectations(timeout: 10)
        app.buttons["stopPlayback"].tap()
        app.navigationBars.buttons.element(boundBy: 0).tap()
        app.buttons["title-anime"].tap()
        XCTAssertEqual(app.staticTexts["resumePosition"].label, "Session position: 0 seconds")
        app.navigationBars.buttons.element(boundBy: 0).tap()
        app.buttons["title-movie"].tap()
        XCTAssertEqual(app.buttons["playClip"].label, "Resume synthetic clip")
    }

    @MainActor
    func testSyntheticSearch() throws {
        let app = XCUIApplication()
        app.launchArguments = ["-OmakaseSyntheticPrototype"]
        app.launch()
        let search = app.searchFields.firstMatch
        XCTAssertTrue(search.waitForExistence(timeout: 10))
        search.tap()
        search.typeText("Violet")
        XCTAssertTrue(app.buttons["title-movie"].exists)
        XCTAssertFalse(app.buttons["title-anime"].exists)
    }

    @MainActor
    func testRealOnboardingLaunchAndInviteToggle() throws {
        let app = XCUIApplication()
        app.launch()
        let serverField = app.textFields["phone.onboarding.server"]
        XCTAssertTrue(serverField.waitForExistence(timeout: 10))
        let pairButton = app.buttons["phone.onboarding.pair"]
        XCTAssertTrue(pairButton.exists)
        XCTAssertTrue(app.buttons["phone.onboarding.demo"].exists)
        let inviteToggle = app.buttons["phone.onboarding.invite"]
        XCTAssertTrue(inviteToggle.exists)
        inviteToggle.tap()
        XCTAssertTrue(app.textFields["phone.onboarding.inviteField"].waitForExistence(timeout: 5))
    }

    @MainActor
    func testDemoModeBrowseAndConnectServerExit() throws {
        let app = XCUIApplication()
        app.launch()
        let demoButton = app.buttons["phone.onboarding.demo"]
        XCTAssertTrue(demoButton.waitForExistence(timeout: 10))
        demoButton.tap()

        XCTAssertTrue(app.buttons["phone.demo.connectServer"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["phone.home.heroTitle"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.tabBars.buttons["Home"].exists)
        XCTAssertTrue(app.tabBars.buttons["Library"].exists)
        XCTAssertTrue(app.tabBars.buttons["Discover"].exists)
        XCTAssertTrue(app.tabBars.buttons["Settings"].exists)

        app.tabBars.buttons["Library"].tap()
        app.tabBars.buttons["Discover"].tap()
        app.tabBars.buttons["Settings"].tap()
        XCTAssertTrue(app.buttons["phone.settings.connectServer"].waitForExistence(timeout: 5))
        app.buttons["phone.settings.connectServer"].tap()

        XCTAssertTrue(app.textFields["phone.onboarding.server"].waitForExistence(timeout: 10))
    }
}

final class PhoneShowcaseCaptureTests: XCTestCase {
    @MainActor
    func testCaptureNativeiOSViews() async throws {
        let origin = ProcessInfo.processInfo.environment["OMAKASE_SHOWCASE_ORIGIN"]
        try XCTSkipUnless(origin != nil && !(origin?.isEmpty ?? true), "Showcase capture only")
        continueAfterFailure = false

        let app = XCUIApplication()
        app.launch()

        let serverField = app.textFields["phone.onboarding.server"]
        if serverField.waitForExistence(timeout: 10) {
            serverField.tap()
            let existing = (serverField.value as? String) ?? ""
            let target = origin ?? "https://127.0.0.1:8854"
            if existing == "https://" && target.hasPrefix("https://") {
                serverField.typeText(String(target.dropFirst("https://".count)))
            } else {
                serverField.tap(withNumberOfTaps: 3, numberOfTouches: 1)
                serverField.typeText(target)
            }
            app.buttons["phone.onboarding.pair"].tap()
        }

        let homeTab = app.tabBars.buttons["Home"]
        XCTAssertTrue(homeTab.waitForExistence(timeout: 20), "iPhone Home tab must load after pairing")
        try await Task.sleep(for: .seconds(4))
        let heroTitle = app.staticTexts["phone.home.heroTitle"]
        XCTAssertTrue(heroTitle.waitForExistence(timeout: 10), "Home hero title must appear")
        XCTAssertGreaterThanOrEqual(
            heroTitle.frame.minX,
            0,
            "Home hero title must not clip past the leading viewport edge"
        )
        XCTAssertLessThanOrEqual(
            heroTitle.frame.maxX,
            app.frame.maxX + 1,
            "Home hero title must stay inside the viewport width"
        )
        let heroSubtitle = app.staticTexts["phone.home.heroSubtitle"]
        if heroSubtitle.exists {
            let parts = heroSubtitle.label.components(separatedBy: " · ")
            XCTAssertEqual(
                parts.count,
                Set(parts).count,
                "Home hero subtitle must not repeat remaining time: \(heroSubtitle.label)"
            )
        }
        let firstShelf = app.staticTexts.matching(
            NSPredicate(format: "identifier BEGINSWITH %@", "phone.home.shelf.")
        ).firstMatch
        XCTAssertTrue(firstShelf.waitForExistence(timeout: 5), "Home shelf heading must appear")
        XCTAssertGreaterThanOrEqual(
            firstShelf.frame.minX,
            0,
            "Home shelf heading must not clip past the leading viewport edge"
        )
        attach("01-ios-home", app)

        app.swipeUp(velocity: .slow)
        try await Task.sleep(for: .seconds(1.5))
        attach("02-ios-home-shelves", app)

        app.tabBars.buttons["Library"].tap()
        try await Task.sleep(for: .seconds(2.8))
        attach("03-ios-library", app)

        app.tabBars.buttons["Discover"].tap()
        try await Task.sleep(for: .seconds(2.5))
        attach("04-ios-discover", app)
    }

    @MainActor
    func testCaptureDemoModeiOSViews() async throws {
        let demoFlag = ProcessInfo.processInfo.environment["OMAKASE_SHOWCASE_DEMO"]
        try XCTSkipUnless(demoFlag == "1", "Demo showcase capture only")
        continueAfterFailure = false

        let app = XCUIApplication()
        app.launch()

        let demoButton = app.buttons["phone.onboarding.demo"]
        XCTAssertTrue(demoButton.waitForExistence(timeout: 10))
        attach("00-ios-onboarding", app)
        demoButton.tap()

        XCTAssertTrue(app.staticTexts["phone.home.heroTitle"].waitForExistence(timeout: 10))
        try await Task.sleep(for: .seconds(2.5))
        attach("01-ios-demo-home", app)

        app.tabBars.buttons["Library"].tap()
        try await Task.sleep(for: .seconds(2.0))
        attach("02-ios-demo-library", app)

        app.tabBars.buttons["Discover"].tap()
        try await Task.sleep(for: .seconds(2.0))
        attach("03-ios-demo-discover", app)

        app.tabBars.buttons["Settings"].tap()
        try await Task.sleep(for: .seconds(1.5))
        attach("04-ios-demo-settings", app)
    }

    @MainActor
    private func attach(_ name: String, _ app: XCUIApplication) {
        let att = XCTAttachment(screenshot: app.screenshot())
        att.name = name
        att.lifetime = .keepAlways
        add(att)
    }
}
