import XCTest
import UIKit

// Runs the actual authenticated Home and navigation, using the existing loopback
// companion fixture. No duplicate button renderer or app-only test view.
final class RemoteFocusRenderingTests: XCTestCase {
    private struct Stop: Error {}

    private struct FixturePlayback: Decodable {
        let freshPassesOpened: Int
        let checkpointSeq: Int

        enum CodingKeys: String, CodingKey {
            case freshPassesOpened = "fresh_passes_opened"
            case checkpointSeq = "checkpoint_seq"
        }
    }

    @MainActor
    private func launchHome() throws -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-omakase.tv.server-origin", "https://127.0.0.1:8854"]
        app.launch()
        if app.buttons["live.enter"].waitForExistence(timeout: 10) {
            try reach(app.buttons["live.enter"], in: app)
            XCUIRemote.shared.press(.select)
            try reach(app.buttons["live.showCode"], in: app)
            XCUIRemote.shared.press(.select)
        }
        XCTAssertFalse(app.staticTexts["Couldn’t restore your profile"].exists,
                       "The simulator must enable Keychain access before the app can pair.\n\(app.debugDescription)")
        let home = app.buttons.matching(NSPredicate(
            format: "identifier == %@ OR label == %@", "nav-home", "Home")).firstMatch
        try reach(home, in: app)
        return app
    }

    @MainActor
    func testHomeNavigationHasNoWhiteBackplate() async throws {
        let app = try launchHome()
        let home = app.buttons.matching(NSPredicate(
            format: "identifier == %@ OR label == %@", "nav-home", "Home")).firstMatch
        try await checkBackplate(home, in: app, name: "01-home-tab", card: false)
    }

    @MainActor
    func testContinueWatchingSelectReturnHasNoWhiteBackplate() async throws {
        let app = try launchHome()
        XCUIRemote.shared.press(.select)

        let card = app.buttons["home-card-continue-movies-qa-movie"]
        try reach(card, in: app)
        try await checkBackplate(card, in: app, name: "02-continue-watching", card: true)
        let before = try await fixturePlayback().freshPassesOpened
        XCUIRemote.shared.press(.select)
        try await waitForPlayback(after: before)
        try await returnFromPlayer(to: card, in: app)
        try await checkBackplate(card, in: app, name: "03-returned-card", card: true)
    }

    @MainActor
    func testAnimeContinueWatchingUsesEpisodeStillAndFullPoster() async throws {
        let app = try launchHome()
        XCUIRemote.shared.press(.select)

        let episode = app.buttons["home-card-continue-anime-qa-anime-7101"]
        try reach(episode, in: app)
        try await checkAnimeArtwork(episode, in: app, expectEpisode: true)

        let fallback = app.buttons["home-card-continue-anime-qa-anime-7102"]
        try reach(fallback, in: app)
        try await checkAnimeArtwork(fallback, in: app, expectEpisode: false)
    }

    @MainActor
    private func checkAnimeArtwork(_ card: XCUIElement, in app: XCUIApplication,
                                   expectEpisode: Bool) async throws {
        let viewport = app.windows.firstMatch.frame
        let frame = try await visibleFocusFrame(card, in: viewport)
        let artworkHeight = frame.width * 214 / 380
        let y = frame.minY + artworkHeight * 0.21
        let name = expectEpisode ? "05-anime-episode-still" : "06-anime-poster-fallback"
        for attempt in 0..<16 {
            try await Task.sleep(for: .milliseconds(350))
            let screenshot = app.screenshot()
            let (pixels, width, height) = try renderedPixels(screenshot)

            func pixel(at fraction: CGFloat) -> (r: Int, g: Int, b: Int) {
                let x = frame.minX + frame.width * fraction
                let column = Int((x - viewport.minX) * CGFloat(width) / viewport.width)
                let row = Int((y - viewport.minY) * CGFloat(height) / viewport.height)
                guard (0..<width).contains(column), (0..<height).contains(row) else { return (255, 255, 255) }
                let offset = (row * width + column) * 4
                return (Int(pixels[offset]), Int(pixels[offset + 1]), Int(pixels[offset + 2]))
            }

            let side = pixel(at: 0.18), center = pixel(at: 0.5)
            let matches = expectEpisode
                ? side.b > side.g + 50 && side.b > side.r + 120 && center.b > center.g + 50
                : center.g > center.r + 95 && center.g > center.b + 95 && max(side.r, side.g, side.b) < 95
            if matches || attempt == 15 {
                let attachment = XCTAttachment(screenshot: screenshot)
                attachment.name = name; attachment.lifetime = .keepAlways; add(attachment)
                XCTAssertTrue(matches, "\(name) rendered unexpected artwork. Side: \(side), center: \(center).")
                return
            }
        }
    }

    private func fixturePlayback() async throws -> FixturePlayback {
        let url = try XCTUnwrap(URL(string: "https://127.0.0.1:8854/qa/state"))
        var request = URLRequest(url: url)
        request.timeoutInterval = 8
        let (data, response) = try await URLSession.shared.data(for: request)
        XCTAssertEqual((response as? HTTPURLResponse)?.statusCode, 200)
        return try JSONDecoder().decode(FixturePlayback.self, from: data)
    }

    @MainActor
    private func waitForPlayback(after previousPasses: Int) async throws {
        // Creating the pass precedes presenting AVKit. The fixture resets the
        // checkpoint sequence when it opens a new pass.
        for _ in 0..<20 {
            let proof = try await fixturePlayback()
            if proof.freshPassesOpened == previousPasses + 1 && proof.checkpointSeq > 0 { return }
            try await Task.sleep(for: .seconds(1))
        }
        XCTFail("Select must open one authenticated playback pass and reach its first checkpoint")
        throw Stop()
    }

    @MainActor
    private func returnFromPlayer(to card: XCUIElement, in app: XCUIApplication) async throws {
        let ready = NSPredicate(format: "exists == true AND enabled == true")
        // AVKit may consume one Menu press to hide its transport. Give each
        // transition time to finish before deciding whether to press again.
        for _ in 0..<2 {
            if card.exists && card.isEnabled { break }
            XCUIRemote.shared.press(.menu)
            let redisplayed = XCTNSPredicateExpectation(predicate: ready, object: card)
            if await XCTWaiter.fulfillment(of: [redisplayed], timeout: 2.5) == .completed { break }
        }
        let focused = NSPredicate(format: "exists == true AND enabled == true AND hasFocus == true")
        let restored = XCTNSPredicateExpectation(predicate: focused, object: card)
        let result = await XCTWaiter.fulfillment(of: [restored], timeout: 10)
        XCTAssertEqual(result, .completed,
                       "Menu must restore the enabled card that opened playback.\n\(app.debugDescription)")
    }

    @MainActor
    func testLibraryLongSelectOpensDetailsWithoutAlsoPlaying() async throws {
        let app = try launchHome()
        let movies = app.buttons.matching(NSPredicate(
            format: "identifier == %@ OR label == %@", "nav-movie", "Movies")).firstMatch
        try reach(movies, in: app)
        XCUIRemote.shared.press(.select)
        let card = app.buttons["continue-tt0000002"]
        try reach(card, in: app)
        let before = try await fixturePlayback().freshPassesOpened
        XCUIRemote.shared.press(.select, forDuration: 0.9)
        let close = app.buttons.matching(NSPredicate(format: "label == %@", "Close")).firstMatch
        XCTAssertTrue(close.waitForExistence(timeout: 10), "Long select must open library details")
        try await Task.sleep(for: .seconds(1))
        let afterLongSelect = try await fixturePlayback().freshPassesOpened
        XCTAssertEqual(afterLongSelect, before, "Long select must never also invoke short-select playback")
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = "04-library-long-select-details"; shot.lifetime = .keepAlways; add(shot)
        XCUIRemote.shared.press(.menu)
        let returned = XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "exists == true AND hasFocus == true"), object: card)
        XCTAssertEqual(XCTWaiter.wait(for: [returned], timeout: 8), .completed)
        XCUIRemote.shared.press(.select)
        try await waitForPlayback(after: before)
        try await returnFromPlayer(to: card, in: app)
    }

    @MainActor
    private func reach(_ target: XCUIElement, in app: XCUIApplication) throws {
        guard target.waitForExistence(timeout: 20) else {
            XCTFail("Missing production focus target: \(target)\n\(app.debugDescription)"); throw Stop()
        }
        for _ in 0..<24 {
            if target.hasFocus { return }
            let current = app.descendants(matching: .any)
                .matching(NSPredicate(format: "hasFocus == true")).firstMatch
            guard current.exists else {
                XCUIRemote.shared.press(.down)
                continue
            }
            let from = current.frame, to = target.frame
            let direction: XCUIRemote.Button
            if to.minY >= from.maxY - 8 { direction = .down }
            else if to.maxY <= from.minY + 8 { direction = .up }
            else { direction = to.midX > from.midX ? .right : .left }
            XCUIRemote.shared.press(direction)
        }
        XCTFail("Siri Remote cannot focus \(target.identifier)"); throw Stop()
    }

    @MainActor
    private func visibleFocusFrame(_ target: XCUIElement, in viewport: CGRect) async throws -> CGRect {
        // The focus engine can report the destination before accessibility has
        // published its final frame after the enclosing scroll view moves.
        var previous: CGRect?
        for _ in 0..<20 {
            try await Task.sleep(for: .milliseconds(250))
            let frame = target.frame
            guard target.hasFocus, !frame.isEmpty, viewport.contains(frame) else {
                previous = nil
                continue
            }
            if frame == previous { return frame }
            previous = frame
        }
        XCTFail("\(target.identifier) must settle on screen. Frame: \(target.frame), viewport: \(viewport)")
        throw Stop()
    }

    @MainActor
    private func checkBackplate(_ target: XCUIElement, in app: XCUIApplication,
                                name: String, card: Bool) async throws {
        let viewport = app.windows.firstMatch.frame
        let bounds: CGRect
        if card {
            try await Task.sleep(for: .milliseconds(500))
            XCTAssertTrue(target.hasFocus, "The movie card must have focus before capture")
            bounds = target.frame
        } else {
            bounds = try await visibleFocusFrame(target, in: viewport)
        }
        let shot = app.screenshot()
        let attachment = XCTAttachment(screenshot: shot)
        attachment.name = name; attachment.lifetime = .keepAlways; add(attachment)
        let (pixels, width, height) = try renderedPixels(shot)
        let sx = CGFloat(width) / viewport.width, sy = CGFloat(height) / viewport.height
        let regions: [CGRect]
        if card {
            // Vertical scrolling can leave the movie button at its unscrolled
            // accessibility offset. Locate the visible artwork outline using
            // the unaffected horizontal bounds and the known artwork ratio.
            let columns = Array(stride(from: Int((bounds.minX - viewport.minX + bounds.width * 0.24) * sx),
                                       to: Int((bounds.minX - viewport.minX + bounds.width * 0.76) * sx), by: 4))
            guard columns.count > 20, columns.allSatisfy({ (0..<width).contains($0) }) else {
                XCTFail("Movie focus outline sample falls outside the card's horizontal bounds")
                throw Stop()
            }
            let strokeRows = (0..<height).filter { row in
                let count = columns.reduce(into: 0) { count, column in
                    let offset = (row * width + column) * 4
                    let r = Int(pixels[offset]), g = Int(pixels[offset + 1]), b = Int(pixels[offset + 2])
                    if r >= 155, r - g >= 8, b >= 175, b - g >= 24 { count += 1 }
                }
                return count * 4 >= columns.count * 3
            }
            // With the focus the picture of a card is 1.05 times 410 by 231.
            let artworkHeight = Int((231 * 1.05 * sy).rounded())
            let tolerance = max(5, Int((8 * sy).rounded()))
            guard let top = strokeRows.first(where: { top in
                strokeRows.contains { abs($0 - top - artworkHeight) <= tolerance }
            }) else {
                XCTFail("Could not locate the focused movie artwork outline in the screenshot")
                throw Stop()
            }
            let frame = CGRect(x: bounds.minX, y: viewport.minY + CGFloat(top) / sy,
                               width: bounds.width, height: bounds.height)
            XCTAssertTrue(viewport.contains(frame), "The rendered movie card must be fully visible")
            print("FOCUS_STROKE \(name) screenY=\(top) accessibilityY=\(bounds.minY)")
            // The fixture has no artwork. Only sample the blank right side of the
            // subtitle panel, below the artwork and away from title/subtitle ink.
            regions = [CGRect(x: frame.maxX - frame.width * 0.22,
                              y: frame.maxY - 22, width: frame.width * 0.15, height: 14)]
        } else {
            let frame = bounds
            // Outside the app's purple outline and away from centered white text.
            regions = [CGRect(x: frame.minX + 14, y: frame.minY - 9,
                              width: frame.width - 28, height: 6),
                       CGRect(x: frame.minX + 14, y: frame.maxY + 3,
                              width: frame.width - 28, height: 6),
                       CGRect(x: frame.minX + 8, y: frame.minY + 10,
                              width: 6, height: frame.height - 20)]
        }
        for (index, region) in regions.enumerated() {
            XCTAssertTrue(viewport.contains(region), "Sample must not be clipped")
            var white = 0, count = 0
            for y in Int((region.minY - viewport.minY) * sy)..<Int((region.maxY - viewport.minY) * sy) {
                for x in Int((region.minX - viewport.minX) * sx)..<Int((region.maxX - viewport.minX) * sx) {
                    guard x >= 0, x < width, y >= 0, y < height else { continue }
                    let offset = (y * width + x) * 4
                    let rgb = [Int(pixels[offset]), Int(pixels[offset + 1]), Int(pixels[offset + 2])]
                    if rgb.min()! >= 200 && rgb.max()! - rgb.min()! <= 28 { white += 1 }
                    count += 1
                }
            }
            XCTAssertGreaterThan(count, 50, "Empty pixel sample must fail")
            let fraction = Double(white) / Double(max(count, 1))
            print("FOCUS_PIXELS \(name) region=\(index) rect=\(region) white=\(white)/\(count)")
            XCTAssertLessThan(fraction, 0.08,
                              "\(name): near-white backplate occupies \(fraction) of blank region \(index)")
        }
    }

    private func renderedPixels(_ screenshot: XCUIScreenshot) throws -> ([UInt8], Int, Int) {
        let image = try XCTUnwrap(screenshot.image.cgImage)
        let width = image.width, height = image.height
        var pixels = [UInt8](repeating: 0, count: width * height * 4)
        let rendered = pixels.withUnsafeMutableBytes { bytes -> Bool in
            guard let context = CGContext(data: bytes.baseAddress, width: width, height: height,
                bitsPerComponent: 8, bytesPerRow: width * 4,
                space: CGColorSpaceCreateDeviceRGB(),
                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
            context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
            return true
        }
        XCTAssertTrue(rendered, "Screenshot must decode for pixel assertions")
        guard rendered else { throw Stop() }
        return (pixels, width, height)
    }
}

final class RemoteFocusTests: XCTestCase {
    @MainActor
    func testBackRestoresFocusToTheSelectedShelfCard() {
        let app = XCUIApplication()
        app.launchArguments = ["--qualification-fixtures"]
        app.launch()
        let remote = XCUIRemote.shared
        let anime = app.buttons["fixture.card.anime"]
        let movie = app.buttons["fixture.card.movie"]

        assertFocused(anime)
        remote.press(.right)
        assertFocused(movie)
        remote.press(.select)
        assertFocused(app.buttons["fixture.play"])
        remote.press(.menu)
        assertFocused(movie)
    }

    @MainActor
    private func assertFocused(_ element: XCUIElement, file: StaticString = #filePath, line: UInt = #line) {
        let focused = XCTNSPredicateExpectation(predicate: NSPredicate(format: "hasFocus == true"), object: element)
        XCTAssertEqual(XCTWaiter.wait(for: [focused], timeout: 6), .completed, file: file, line: line)
    }
}

final class DirectControlsLayoutTests: XCTestCase {
    @MainActor
    func testTransportAndSubtitleMenuStayReadableAndFocusable() {
        let app = XCUIApplication()
        app.launchArguments = ["--direct-controls-fixture"]
        app.launch()

        let play = control("play", in: app)
        XCTAssertTrue(play.waitForExistence(timeout: 20), "Direct fixture must open")
        capture("01-transport", app)
        let subtitles = control("subtitles", in: app)
        let selector = element("direct.track.selector", in: app)
        let off = app.buttons["direct.track.off"]
        XCTAssertFalse(selector.exists, "Track selector must stay hidden until opened")
        XCTAssertFalse(off.exists, "Subtitle options must stay hidden until opened")
        XCTAssertEqual(app.buttons.matching(
            NSPredicate(format: "identifier BEGINSWITH %@ OR identifier BEGINSWITH %@ OR label CONTAINS %@ OR label CONTAINS %@",
                        "direct.track.audio.", "direct.track.subtitle.", "Fixture 01", "Alternate Stereo")
        ).count, 0, "Track options must stay out of the transport")

        let viewport = app.windows.firstMatch.frame
        XCTAssertGreaterThan(viewport.width, 1000)
        let safeFrame = viewport.insetBy(dx: 48, dy: 28)
        var frames: [CGRect] = []
        for id in ["back", "play", "forward", "audio", "subtitles", "next", "hide"] {
            let control = control(id, in: app)
            XCTAssertTrue(control.exists, "Missing transport control: \(id)")
            guard control.exists else { continue }
            let frame = control.frame
            XCTAssertGreaterThanOrEqual(frame.width, 56, "Undersized focus target: \(id)")
            XCTAssertTrue(safeFrame.contains(frame), "Unsafe \(id): \(frame), viewport \(viewport)")
            for previous in frames {
                XCTAssertFalse(previous.intersects(frame), "Overlapping \(id): \(previous) and \(frame)")
            }
            frames.append(frame)
        }

        moveFocus(to: subtitles)
        guard focused(subtitles) else {
            XCTFail("Subtitles cannot be focused using the Siri Remote")
            return
        }
        XCUIRemote.shared.press(.select)
        XCTAssertTrue(off.waitForExistence(timeout: 8), "Subtitles must expose Off")
        capture("02-subtitles", app)
        XCTAssertFalse(play.exists, "Transport must leave the focus tree when the track selector opens")
        let tracks = app.buttons.matching(
            NSPredicate(format: "identifier BEGINSWITH %@", "direct.track.subtitle."))
        XCTAssertGreaterThanOrEqual(tracks.count, 12, "Synthetic subtitle selection lost tracks")
        let last = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "Fixture 12")).firstMatch
        for _ in 0..<20 where !focused(last) { XCUIRemote.shared.press(.down) }
        XCTAssertTrue(focused(last), "Last subtitle must be reachable while scrolling")
        if focused(last) {
            XCTAssertTrue(viewport.contains(last.frame), "Last subtitle must scroll into the viewport")
        }
        capture("03-scrolled", app)
        for _ in 0..<20 where !focused(off) { XCUIRemote.shared.press(.up) }
        XCTAssertTrue(focused(off), "Off must be reachable by remote")
        if focused(off) { XCUIRemote.shared.press(.select) }
        assertFocusReturns(to: subtitles)

        moveFocus(to: subtitles)
        if focused(subtitles) { XCUIRemote.shared.press(.select) }
        XCTAssertTrue(off.waitForExistence(timeout: 8), "Subtitles must reopen after Off")
        XCTAssertTrue(off.isSelected || (off.value as? String) == "Selected",
                      "Off must remain selected when the panel reopens")
        XCUIRemote.shared.press(.menu)
        assertFocusReturns(to: subtitles)

        let audio = control("audio", in: app)
        moveFocus(to: audio)
        XCTAssertTrue(focused(audio), "Audio picker must be reachable by remote")
        if focused(audio) { XCUIRemote.shared.press(.select) }
        let audioTracks = app.buttons.matching(
            NSPredicate(format: "identifier BEGINSWITH %@", "direct.track.audio."))
        XCTAssertTrue(audioTracks.firstMatch.waitForExistence(timeout: 8))
        XCTAssertEqual(audioTracks.count, 2)
        let alternate = audioTracks.element(boundBy: 1)
        moveFocus(to: alternate)
        XCTAssertTrue(focused(alternate), "Alternate audio must be reachable")
        if focused(alternate) { XCUIRemote.shared.press(.select) }
        assertFocusReturns(to: audio)
        if focused(audio) { XCUIRemote.shared.press(.select) }
        XCTAssertTrue(alternate.waitForExistence(timeout: 8))
        XCTAssertTrue(alternate.isSelected, "Alternate audio selection must persist")
        XCUIRemote.shared.press(.menu)
        assertFocusReturns(to: audio)

        let info = control("info", in: app)
        moveFocus(to: info)
        XCTAssertTrue(focused(info), "Media Info must be reachable")
        if focused(info) { XCUIRemote.shared.press(.select) }
        XCTAssertTrue(control("infoDone", in: app).waitForExistence(timeout: 8), "Media Info must open")
        capture("04-media-info", app)
        XCUIRemote.shared.press(.menu)
        assertFocusReturns(to: info)

        let hide = control("hide", in: app)
        moveFocus(to: hide)
        XCTAssertTrue(focused(hide), "Hide must be reachable")
        if focused(hide) { XCUIRemote.shared.press(.select) }
        let show = control("show", in: app)
        assertFocusReturns(to: show)
        XCTAssertFalse(play.exists, "Transport must be absent when hidden")
        capture("05-hidden", app)
        if focused(show) { XCUIRemote.shared.press(.select) }
        assertFocusReturns(to: play)

        let forward = control("forward", in: app)
        moveFocus(to: forward)
        for _ in 0..<12 where focused(forward) { XCUIRemote.shared.press(.select) }
        let playNext = app.buttons["player.upNext.play"]
        XCTAssertTrue(playNext.waitForExistence(timeout: 8), "The end must offer the next episode")
        assertFocusReturns(to: playNext)
        XCTAssertFalse(play.exists, "The controls must make room for the next episode")
        capture("06-up-next", app)
    }

    @MainActor
    func testControlsLeaveThePlayingFilmAlone() {
        let app = XCUIApplication()
        app.launchArguments = ["--direct-controls-fixture"]
        app.launchEnvironment["CONTROLS_STAY"] = "3"
        app.launch()

        let play = control("play", in: app)
        let film = control("show", in: app)
        XCTAssertTrue(play.waitForExistence(timeout: 20), "Direct fixture must open")
        XCTAssertTrue(film.waitForExistence(timeout: 15), "The controls must hide by themselves")
        assertFocusReturns(to: film)
        XCTAssertFalse(play.exists)
        capture("07-film", app)

        XCUIRemote.shared.press(.down)
        XCTAssertTrue(play.waitForExistence(timeout: 5), "A swipe must bring the controls back")
        assertFocusReturns(to: play)

        // Paused, they stay.
        XCUIRemote.shared.press(.playPause)
        XCTAssertTrue(app.buttons["Play"].waitForExistence(timeout: 5))
        XCTAssertFalse(film.waitForExistence(timeout: 6), "The controls must stay while paused")
        XCUIRemote.shared.press(.playPause)
        XCTAssertTrue(film.waitForExistence(timeout: 15), "They must hide again once it plays")
    }

    @MainActor
    private func control(_ id: String, in app: XCUIApplication) -> XCUIElement {
        app.buttons["direct.control." + id]
    }

    @MainActor
    private func element(_ identifier: String, in app: XCUIApplication) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "identifier == %@", identifier)).firstMatch
    }

    @MainActor
    private func assertFocusReturns(to control: XCUIElement) {
        let selected = XCTNSPredicateExpectation(predicate: NSPredicate(format: "hasFocus == true"),
                                                  object: control)
        XCTAssertEqual(XCTWaiter.wait(for: [selected], timeout: 8), .completed,
                       "Closing subtitle selection must restore focus to Subtitles")
    }

    @MainActor
    private func moveFocus(to control: XCUIElement) {
        let remote = XCUIRemote.shared
        let directions: [XCUIRemote.Button] = [.right, .down, .right, .up, .left]
        for direction in directions {
            for _ in 0..<7 where !focused(control) { remote.press(direction) }
            if focused(control) { break }
        }
    }

    @MainActor
    private func focused(_ control: XCUIElement) -> Bool {
        control.exists && NSPredicate(format: "hasFocus == true").evaluate(with: control)
    }

    @MainActor
    private func capture(_ name: String, _ app: XCUIApplication) {
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}

/// Takes a picture of every screen, the way someone with the remote would reach it. A step that
/// cannot be reached fails the test, but the pictures after it are still taken.
final class ShowcaseCaptureTests: XCTestCase {
    private var origin: String {
        ProcessInfo.processInfo.environment["OMAKASE_SHOWCASE_ORIGIN"] ?? "https://127.0.0.1:8854"
    }

    @MainActor
    func testCaptureNativeTvOSViews() async throws {
        let app = try await launchLinked()
        try await Task.sleep(for: .seconds(3))
        attach("01-tvos-home", app)

        // A card in the second row stands at the same height as one in the first.
        let firstRow = try await focusedCard(below: 0, in: app)
        attach("02-tvos-home-row", app)
        let secondRow = try await focusedCard(below: 1, in: app)
        attach("02-tvos-shelves", app)
        XCTAssertEqual(firstRow.minY, secondRow.minY, accuracy: 6,
                       "The focused row must stay at the same height under the stage")

        XCUIRemote.shared.press(.select, forDuration: 1)
        XCTAssertTrue(app.buttons["Close"].waitForExistence(timeout: 5), "A long press opens the options")
        try await Task.sleep(for: .seconds(1))
        attach("09-tvos-home-options", app)
        XCUIRemote.shared.press(.menu)
        try await Task.sleep(for: .seconds(1))
        let returned = focusedElement(in: app).frame
        XCTAssertEqual(returned.minY, secondRow.minY, accuracy: 6, "Menu returns to the card")

        for (key, name) in [("nav-anime", "03-tvos-anime"), ("nav-tv", "04-tvos-tv"),
                            ("nav-for-you", "05-tvos-for-you")] {
            await openTab(key, in: app)
            attach(name, app)
        }
        // The first row of For You, with the stage telling about the focused title.
        XCUIRemote.shared.press(.down)
        try await Task.sleep(for: .milliseconds(600))
        if !focusedElement(in: app).identifier.hasPrefix("for-you.") { attachStructure("97-chips-before", app) }
        XCUIRemote.shared.press(.down)
        try await Task.sleep(for: .seconds(2))
        attach("10-tvos-for-you-row", app)
        XCUIRemote.shared.press(.select)
        XCTAssertTrue(app.buttons["for-you.watchlist"].waitForExistence(timeout: 6))
        try await Task.sleep(for: .seconds(2))
        attach("11-tvos-for-you-title", app)
        if await go(to: app.buttons["for-you.rate-toggle"], in: app) {
            XCUIRemote.shared.press(.select)
            try await Task.sleep(for: .seconds(1))
            attach("12-tvos-rating", app)
            XCUIRemote.shared.press(.menu)
            try await Task.sleep(for: .seconds(1))
        }
        XCUIRemote.shared.press(.menu)
        try await Task.sleep(for: .seconds(1))
        XCTAssertTrue(focusedElement(in: app).exists, "Back from a title, VoiceOver knows the card in focus")
        XCUIRemote.shared.press(.up)
        try await Task.sleep(for: .milliseconds(600))
        let kindInFocus = NSPredicate(format: "identifier BEGINSWITH 'for-you.' AND hasFocus == true")
        XCTAssertTrue(app.buttons.matching(kindInFocus).firstMatch.exists,
                      "Up from the first row reaches the kinds, and VoiceOver knows it")
        await openTab("library.watchlist", in: app)
        attach("13-tvos-watchlist", app)

        // The press that opens a saved title, repeated, must not take it off the list.
        XCUIRemote.shared.press(.down)
        try await Task.sleep(for: .seconds(1))
        XCUIRemote.shared.press(.select)
        let remove = app.buttons["for-you.watchlist"]
        XCTAssertTrue(remove.waitForExistence(timeout: 6))
        try await Task.sleep(for: .seconds(2))
        XCTAssertEqual(remove.label, "Remove from Watchlist")
        XCTAssertFalse(remove.hasFocus, "A saved title must not open on Remove from Watchlist")
        XCTAssertTrue(focusedElement(in: app).exists)
        attach("30-tvos-watchlist-title", app)
    }

    @MainActor
    func testCaptureTitlePages() async throws {
        let app = try await launchLinked()
        await openTab("nav-tv", in: app)
        let poster = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'catalog-'")).firstMatch
        if await go(to: poster, in: app) {
            try await Task.sleep(for: .seconds(1.5))
            attach("14-tvos-tv-titles", app)
            XCUIRemote.shared.press(.select)
            XCTAssertTrue(app.buttons["details-secondary"].waitForExistence(timeout: 8), "The title page must open")
            try await Task.sleep(for: .seconds(2.5))
            XCTAssertTrue(app.buttons["detail-play"].hasFocus, "A title opens with the focus on Play")
            attach("15-tvos-show", app)
            let episode = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'episode-'")).firstMatch
            if await go(to: episode, in: app) {
                try await Task.sleep(for: .seconds(1.5))
                attach("16-tvos-episodes", app)
                XCUIRemote.shared.press(.select, forDuration: 1)
                try await Task.sleep(for: .seconds(1.5))
                attach("17-tvos-episode-details", app)
                XCUIRemote.shared.press(.menu)
                try await Task.sleep(for: .seconds(1))
            }
            if await go(to: app.buttons["library.season-picker"], in: app) {
                XCUIRemote.shared.press(.select)
                try await Task.sleep(for: .seconds(1))
                attach("18-tvos-seasons", app)
                XCUIRemote.shared.press(.menu)
                try await Task.sleep(for: .seconds(1))
            }
            XCUIRemote.shared.press(.menu)
            try await Task.sleep(for: .seconds(1.5))
            XCTAssertTrue(poster.hasFocus, "Menu returns to the title that was opened")
        }
        await openTab("nav-movie", in: app)
        attach("19-tvos-movies", app)
        if await go(to: poster, in: app) {
            XCUIRemote.shared.press(.select)
            XCTAssertTrue(app.buttons["details-secondary"].waitForExistence(timeout: 8), "The movie page must open")
            try await Task.sleep(for: .seconds(2.5))
            XCTAssertTrue(app.buttons["detail-play"].hasFocus, "A movie opens with the focus on Play")
            attach("20-tvos-movie", app)
            if await go(to: app.buttons["details-secondary"], in: app) {
                XCUIRemote.shared.press(.select)
                try await Task.sleep(for: .seconds(1.5))
                attach("21-tvos-story", app)
                XCUIRemote.shared.press(.menu)
                try await Task.sleep(for: .seconds(1))
            }
        }
    }

    @MainActor
    func testCaptureTools() async throws {
        let app = try await launchLinked()
        if await go(to: app.buttons["library.search"], in: app) {
            XCUIRemote.shared.press(.select)
            XCTAssertTrue(app.buttons["library.search.field"].waitForExistence(timeout: 6))
            try await Task.sleep(for: .seconds(1.5))
            XCTAssertTrue(app.buttons["library.search.field"].hasFocus, "Search begins in the field")
            attach("22-tvos-search", app)
            XCUIRemote.shared.press(.menu)
            try await Task.sleep(for: .seconds(1.5))
        }
        let account = app.buttons["library.account-tools"]
        guard await go(to: account, in: app) else { return }
        XCUIRemote.shared.press(.select)
        XCTAssertTrue(app.buttons["account-tools.settings"].waitForExistence(timeout: 6))
        try await Task.sleep(for: .seconds(1.5))
        XCTAssertTrue(app.buttons["account-tools.profiles"].hasFocus, "Account & tools begins with the first row")
        attach("23-tvos-account", app)
        if await go(to: app.buttons["account-tools.settings"], in: app) {
            XCUIRemote.shared.press(.select)
            XCTAssertTrue(app.buttons["device.settings.audio"].waitForExistence(timeout: 6))
            try await Task.sleep(for: .seconds(1.5))
            attach("24-tvos-settings", app)
            XCUIRemote.shared.press(.menu)
            try await Task.sleep(for: .seconds(1.5))
            XCTAssertTrue(app.buttons["account-tools.settings"].hasFocus, "Back from Settings returns to its row")
        }
        if await go(to: app.buttons["account-tools.edit-home"], in: app) {
            XCUIRemote.shared.press(.select)
            XCTAssertTrue(app.buttons["home-edit-done"].waitForExistence(timeout: 8))
            try await Task.sleep(for: .seconds(1.5))
            attach("25-tvos-edit-home", app)
            XCUIRemote.shared.press(.menu)
            try await Task.sleep(for: .seconds(1.5))
        }
        if await go(to: account, in: app) {
            XCUIRemote.shared.press(.select)
            try await Task.sleep(for: .seconds(1))
            if await go(to: app.buttons["account-tools.profiles"], in: app) {
                XCUIRemote.shared.press(.select)
                XCTAssertTrue(app.staticTexts["profiles.heading"].waitForExistence(timeout: 6))
                try await Task.sleep(for: .seconds(1.5))
                attach("26-tvos-profiles", app)
            }
        }
    }

    @MainActor
    func testCaptureDemoModeTvOSViews() async throws {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-omakase.tv.server-origin", ""]
        app.launch()

        let demoButton = app.buttons["live.demo"]
        // A profile that an earlier test linked opens the library instead.
        if !demoButton.waitForExistence(timeout: 12) {
            try await unlink(app)
        }
        XCTAssertTrue(demoButton.waitForExistence(timeout: 12), "Try Demo CTA must appear on onboarding")
        try await Task.sleep(for: .seconds(1))
        attach("06-tvos-onboarding", app)
        _ = await go(to: app.buttons["live.enter"], in: app)
        XCUIRemote.shared.press(.select)
        try await Task.sleep(for: .seconds(1.5))
        attach("27-tvos-server", app)
        XCUIRemote.shared.press(.menu)
        try await Task.sleep(for: .seconds(1))
        _ = await go(to: demoButton, in: app)
        XCUIRemote.shared.press(.select)

        XCTAssertTrue(app.buttons["nav-home"].waitForExistence(timeout: 15),
                      "Demo Mode Home must load without a server")
        try await Task.sleep(for: .seconds(3))
        attach("07-tvos-demo-home", app)
        await openTab("nav-movie", in: app)
        attach("08-tvos-demo-movies", app)
        let film = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'catalog-'")).firstMatch
        if await go(to: film, in: app) {
            XCUIRemote.shared.press(.select)
            XCTAssertTrue(app.buttons["details-secondary"].waitForExistence(timeout: 8), "A demo film must open")
            try await Task.sleep(for: .seconds(3))
            attach("28-tvos-demo-title", app)
            XCUIRemote.shared.press(.menu)
            try await Task.sleep(for: .seconds(1.5))
        }

        let exitDemo = app.buttons["library.demo-connect"]
        if await go(to: exitDemo, in: app) {
            XCUIRemote.shared.press(.select)
            XCTAssertTrue(app.buttons["live.enter"].waitForExistence(timeout: 8))
            if await go(to: app.buttons["live.manual"], in: app) {
                XCUIRemote.shared.press(.select)
                let field = app.buttons["live.invitation"]
                XCTAssertTrue(field.waitForExistence(timeout: 6))
                try await Task.sleep(for: .seconds(1.5))
                attach("29-tvos-link", app)
                XCTAssertTrue(field.hasFocus, "The one-time link page begins in its field")
            }
        }
    }

    // MARK: Getting around

    @MainActor
    private func launchLinked() async throws -> XCUIApplication {
        continueAfterFailure = true
        let app = XCUIApplication()
        app.launchArguments = ["-omakase.tv.server-origin", origin]
        app.launch()
        if app.buttons["live.enter"].waitForExistence(timeout: 10) {
            _ = await go(to: app.buttons["live.enter"], in: app)
            XCUIRemote.shared.press(.select)
            if app.buttons["live.showCode"].waitForExistence(timeout: 8) {
                _ = await go(to: app.buttons["live.showCode"], in: app)
                XCUIRemote.shared.press(.select)
            }
        }
        guard app.buttons["nav-home"].waitForExistence(timeout: 20) else {
            attach("99-no-home", app)
            XCTFail("The Home tab must load after pairing")
            throw CancellationError()
        }
        return app
    }

    @MainActor
    private func unlink(_ app: XCUIApplication) async throws {
        for (button, screen) in [("library.account-tools", "account-tools.settings"),
                                 ("account-tools.settings", "device.settings.audio")] {
            _ = await go(to: app.buttons[button], in: app)
            XCUIRemote.shared.press(.select)
            _ = app.buttons[screen].waitForExistence(timeout: 6)
        }
        _ = await go(to: app.buttons["Disconnect this profile"], in: app)
        XCUIRemote.shared.press(.select)
        try await Task.sleep(for: .seconds(1))
        _ = await go(to: app.buttons["Disconnect"], in: app)
        XCUIRemote.shared.press(.select)
    }

    @MainActor
    private func openTab(_ key: String, in app: XCUIApplication) async {
        if await go(to: app.buttons[key], in: app) {
            XCUIRemote.shared.press(.select)
            try? await Task.sleep(for: .seconds(3))
        }
    }

    /// The frame of the focused card in a row of Home, counted from the top.
    @MainActor
    private func focusedCard(below row: Int, in app: XCUIApplication) async throws -> CGRect {
        for _ in 0..<5 {
            let current = focusedElement(in: app)
            if current.exists, current.identifier.hasPrefix("home-card-") { break }
            XCUIRemote.shared.press(.down)
            try await Task.sleep(for: .milliseconds(400))
        }
        if row > 0 { XCUIRemote.shared.press(.down) }
        try await Task.sleep(for: .seconds(1.5))
        let card = focusedElement(in: app)
        XCTAssertTrue(card.identifier.hasPrefix("home-card-"), "Down must reach the cards, not \(card.identifier)")
        return card.frame
    }

    @MainActor
    private func focusedElement(in app: XCUIApplication) -> XCUIElement {
        app.descendants(matching: .any).matching(NSPredicate(format: "hasFocus == true")).firstMatch
    }

    @MainActor
    private func go(to target: XCUIElement, in app: XCUIApplication, line: UInt = #line) async -> Bool {
        // Rows further down are only built when the focus comes near them.
        for _ in 0..<8 where !target.waitForExistence(timeout: 2) {
            XCUIRemote.shared.press(.down)
            try? await Task.sleep(for: .milliseconds(400))
        }
        guard target.exists else {
            attachStructure("97-missing", app)
            XCTFail("Missing: \(target)", line: line)
            return false
        }
        var direction = XCUIRemote.Button.down
        var noted = false
        for _ in 0..<28 {
            if target.hasFocus { return true }
            let current = focusedElement(in: app)
            guard current.exists else {
                if !noted { attachStructure("97-no-focus", app) }
                noted = true
                XCUIRemote.shared.press(direction)
                try? await Task.sleep(for: .milliseconds(250))
                continue
            }
            let from = current.frame, to = target.frame
            if to.minY >= from.maxY - 8 { direction = .down }
            else if to.maxY <= from.minY + 8 { direction = .up }
            else { direction = to.midX > from.midX ? .right : .left }
            XCUIRemote.shared.press(direction)
            try? await Task.sleep(for: .milliseconds(250))
        }
        attach("98-unreachable-\(target.identifier)", app)
        XCTFail("The remote cannot reach \(target.identifier)", line: line)
        return false
    }

    /// What VoiceOver and the tests can see of the page, for finding out why a step failed.
    @MainActor
    private func attachStructure(_ name: String, _ app: XCUIApplication) {
        let att = XCTAttachment(string: app.debugDescription)
        att.name = name
        att.lifetime = .keepAlways
        add(att)
        attach(name + "-picture", app)
    }

    @MainActor
    private func attach(_ name: String, _ app: XCUIApplication) {
        let att = XCTAttachment(screenshot: app.screenshot())
        att.name = name
        att.lifetime = .keepAlways
        add(att)
    }
}
