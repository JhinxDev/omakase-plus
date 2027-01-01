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

/// Photographs every important screen of the app, first against the showcase server and
/// then in demo mode. The pictures are exported by their names, so each one is numbered.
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
            try await capture("01-ios-onboarding", app)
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
        try await capture("02-ios-home", app)

        app.swipeUp(velocity: .slow)
        try await capture("03-ios-home-scrolled", app, after: 1.5)

        openTab("Library", app)
        try await capture("04-ios-library", app, after: 3)

        app.swipeUp(velocity: .slow)
        try await capture("05-ios-library-scrolled", app, after: 1.5)

        // The filter opens from further down too: its field comes into view and takes the keyboard.
        app.buttons["phone.library.searchButton"].tap()
        let filter = app.textFields["phone.library.search"]
        XCTAssertTrue(filter.waitForExistence(timeout: 5))
        let typing = expectation(for: NSPredicate(format: "hasKeyboardFocus == true"), evaluatedWith: filter)
        await fulfillment(of: [typing], timeout: 5)
        try await capture("05b-ios-library-filter", app, after: 1)
        XCTAssertTrue(filter.isHittable)
        app.buttons["Cancel"].tap()
        try await Task.sleep(for: .seconds(1))

        // TV shows have seasons, so their page shows every part of the title screen.
        app.segmentedControls.buttons["TV Shows"].tap()
        try await captureTitle(
            page: "06-ios-title",
            episodes: "07-ios-title-episodes",
            seasons: "08-ios-seasons",
            track: "09-ios-track",
            app
        )

        openTab("Discover", app)
        try await captureDiscover(
            page: "10-ios-discover",
            title: "11-ios-discover-title",
            watchlist: "12-ios-watchlist",
            app
        )

        openTab("Settings", app)
        try await capture("13-ios-settings", app, after: 1.5)
    }

    @MainActor
    func testCaptureDemoModeiOSViews() async throws {
        let demoFlag = ProcessInfo.processInfo.environment["OMAKASE_SHOWCASE_DEMO"]
        try XCTSkipUnless(demoFlag == "1", "Demo showcase capture only")
        continueAfterFailure = false

        let app = XCUIApplication()
        app.launch()
        try enterDemo(app)
        XCTAssertTrue(app.staticTexts["phone.home.heroTitle"].waitForExistence(timeout: 10))
        try await capture("21-ios-demo-home", app, after: 2.5)

        app.swipeUp(velocity: .slow)
        try await capture("22-ios-demo-home-scrolled", app, after: 1.5)
        app.swipeDown(velocity: .fast)
        try await Task.sleep(for: .seconds(1))

        app.buttons["phone.home.heroInfo"].tap()
        XCTAssertTrue(app.staticTexts["phone.title.name"].waitForExistence(timeout: 10))
        try await capture("23-ios-demo-movie-title", app, after: 2)
        goBack(app)

        let edit = app.buttons["phone.home.edit"]
        XCTAssertTrue(edit.waitForExistence(timeout: 5))
        edit.tap()
        XCTAssertTrue(app.buttons["phone.home.editor.done"].waitForExistence(timeout: 5))
        try await capture("24-ios-demo-edit-home", app, after: 1.5)
        app.navigationBars.buttons["Cancel"].tap()

        openTab("Library", app)
        try await capture("25-ios-demo-library", app, after: 2)

        let searchButton = app.buttons["phone.library.searchButton"]
        XCTAssertTrue(searchButton.waitForExistence(timeout: 5))
        searchButton.tap()
        XCTAssertTrue(app.textFields["phone.library.search"].waitForExistence(timeout: 5))
        try await capture("35-ios-demo-library-search", app, after: 1.5)
        app.buttons["Cancel"].tap()
        try await Task.sleep(for: .seconds(1))

        app.segmentedControls.buttons["TV Shows"].tap()
        try await captureTitle(
            page: "26-ios-demo-title",
            episodes: "27-ios-demo-title-episodes",
            seasons: "28-ios-demo-seasons",
            track: "29-ios-demo-track",
            app
        )

        openTab("Discover", app)
        try await captureDiscover(
            page: "30-ios-demo-discover",
            title: "31-ios-demo-discover-title",
            watchlist: "32-ios-demo-watchlist",
            app
        )

        openTab("Settings", app)
        try await capture("33-ios-demo-settings", app, after: 1.5)
        app.swipeUp(velocity: .slow)
        try await capture("34-ios-demo-settings-scrolled", app, after: 1.5)
    }

    /// The same first screens with the largest text most people use, to see that no
    /// button cuts its words.
    @MainActor
    func testCaptureLargeTextiOSViews() async throws {
        let demoFlag = ProcessInfo.processInfo.environment["OMAKASE_SHOWCASE_DEMO"]
        try XCTSkipUnless(demoFlag == "1", "Demo showcase capture only")
        continueAfterFailure = false

        let app = XCUIApplication()
        app.launchArguments = ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityL"]
        app.launch()
        try await capture("41-ios-large-onboarding", app, after: 1.5)
        try enterDemo(app)
        XCTAssertTrue(app.staticTexts["phone.home.heroTitle"].waitForExistence(timeout: 10))
        try await capture("42-ios-large-home", app, after: 2.5)

        let details = app.buttons["phone.home.heroInfo"]
        XCTAssertTrue(details.waitForExistence(timeout: 5))
        details.tap()
        XCTAssertTrue(app.staticTexts["phone.title.name"].waitForExistence(timeout: 10))
        try await capture("43-ios-large-title", app, after: 2)
        goBack(app)

        openTab("Library", app)
        try await capture("44-ios-large-library", app, after: 2)
    }

    @MainActor
    private func enterDemo(_ app: XCUIApplication) throws {
        let demoButton = app.buttons["phone.onboarding.demo"]
        // The app may open on a saved connection from the run before.
        if !demoButton.waitForExistence(timeout: 10) {
            openTab("Settings", app)
            let connect = app.buttons["phone.settings.connectServer"]
            if connect.waitForExistence(timeout: 3) { connect.tap() }
        }
        XCTAssertTrue(demoButton.waitForExistence(timeout: 10))
        if !demoButton.isHittable { app.swipeUp() }
        demoButton.tap()
    }

    @MainActor
    private func captureTitle(
        page: String,
        episodes: String,
        seasons: String,
        track: String,
        _ app: XCUIApplication
    ) async throws {
        let card = app.buttons.matching(
            NSPredicate(format: "identifier BEGINSWITH %@", "phone.library.card.")
        ).firstMatch
        XCTAssertTrue(card.waitForExistence(timeout: 10), "The library must list a title")
        card.tap()
        XCTAssertTrue(app.staticTexts["phone.title.name"].waitForExistence(timeout: 10))
        try await capture(page, app, after: 3)

        app.swipeUp(velocity: .slow)
        try await capture(episodes, app, after: 2)

        let season = app.buttons["phone.title.seasonPicker"]
        if season.exists && season.isHittable {
            season.tap()
            let done = app.buttons["phone.title.seasons.done"]
            XCTAssertTrue(done.waitForExistence(timeout: 5))
            try await capture(seasons, app, after: 1.2)
            done.tap()
            try await Task.sleep(for: .seconds(0.8))
        }

        app.swipeDown(velocity: .fast)
        try await Task.sleep(for: .seconds(1))
        let trackButton = app.buttons["phone.title.track"]
        if trackButton.waitForExistence(timeout: 5) {
            trackButton.tap()
            let cancel = app.buttons["phone.track.cancel"]
            XCTAssertTrue(cancel.waitForExistence(timeout: 5))
            try await capture(track, app, after: 1.5)
            cancel.tap()
            try await Task.sleep(for: .seconds(0.8))
        }
        goBack(app)
    }

    @MainActor
    private func captureDiscover(
        page: String,
        title: String,
        watchlist: String,
        _ app: XCUIApplication
    ) async throws {
        let card = app.buttons.matching(
            NSPredicate(format: "identifier BEGINSWITH %@", "phone.discover.card.")
        ).firstMatch
        XCTAssertTrue(card.waitForExistence(timeout: 10), "Discover must list a title")
        try await capture(page, app, after: 3)

        card.tap()
        XCTAssertTrue(app.staticTexts["phone.catalog.title"].waitForExistence(timeout: 10))
        try await capture(title, app, after: 2.5)
        goBack(app)

        let bookmark = app.buttons["phone.discover.watchlist"]
        XCTAssertTrue(bookmark.waitForExistence(timeout: 5))
        bookmark.tap()
        try await capture(watchlist, app, after: 3)
        goBack(app)
    }

    /// Scrolling down hides the tab bar, so it is brought back before a tab is chosen.
    @MainActor
    private func openTab(_ name: String, _ app: XCUIApplication) {
        let tab = app.tabBars.buttons[name]
        if !tab.exists || !tab.isHittable {
            app.swipeDown(velocity: .fast)
        }
        XCTAssertTrue(tab.waitForExistence(timeout: 5), "The \(name) tab must be there")
        tab.tap()
    }

    @MainActor
    private func goBack(_ app: XCUIApplication) {
        let back = app.navigationBars.buttons.element(boundBy: 0)
        XCTAssertTrue(back.waitForExistence(timeout: 5))
        back.tap()
    }

    @MainActor
    private func capture(_ name: String, _ app: XCUIApplication, after seconds: Double = 0.8) async throws {
        try await Task.sleep(for: .seconds(seconds))
        let att = XCTAttachment(screenshot: app.screenshot())
        att.name = name
        att.lifetime = .keepAlways
        add(att)
    }
}
