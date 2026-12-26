import XCTest
@testable import QualificationCore

final class LanguageMatchTests: XCTestCase {
    func testTwoAndThreeLetterFormsAndRegionsAreOneLanguage() {
        for (tags, code) in [(["fr", "fre", "fra", "fr-CA", "FR_fr"], "fr"), (["de", "ger", "deu"], "de"),
                             (["es", "spa", "es-419"], "es"), (["en", "eng", "en_US"], "en"),
                             (["ja", "jpn"], "ja"), (["pt", "por", "pt-BR"], "pt")] {
            for tag in tags { XCTAssertEqual(LanguageMatch.code(tag), code, tag) }
        }
        for tag in ["", "und", "mul", "zxx", "auto", "english"] { XCTAssertNil(LanguageMatch.code(tag), tag) }
    }

    func testFirstTwoLettersNoLongerDecide() {
        let estonian = [LanguageMatch.Option(tag: "est", name: "Estonian")]
        XCTAssertNil(LanguageMatch.bestIndex(for: "es", in: estonian))
        let options = [LanguageMatch.Option(tag: nil, name: "French"),
                       LanguageMatch.Option(tag: "ger", name: "Deutsch"),
                       LanguageMatch.Option(tag: "eng", name: "Stereo")]
        XCTAssertEqual(LanguageMatch.bestIndex(for: "en", in: options), 2)
        XCTAssertEqual(LanguageMatch.bestIndex(for: "de", in: options), 1)
        XCTAssertEqual(LanguageMatch.bestIndex(for: "fr", in: options), 0)
    }

    func testANameOnlyCountsForATrackWithoutALanguage() {
        let options = [LanguageMatch.Option(tag: "jpn", name: "Signs for the English dub"),
                       LanguageMatch.Option(tag: "und", name: "Track 2 [English]")]
        XCTAssertEqual(LanguageMatch.bestIndex(for: "en", in: options), 1)
        XCTAssertNil(LanguageMatch.bestIndex(for: "en", in: Array(options.prefix(1))))
    }

    func testTheSelectorReadsTheCodesVideoFilesUse() {
        let tracks = [
            EngineTrack(id: "1", kind: .audio, language: "fre", name: "French"),
            EngineTrack(id: "2", kind: .audio, language: "eng", name: "Stereo"),
        ]
        XCTAssertEqual(TrackSelector().select(from: tracks, kind: .audio, preference: .language("en")),
                       .selected(tracks[1]))
        XCTAssertEqual(TrackSelector().select(from: tracks, kind: .audio, preference: .language("fr")),
                       .selected(tracks[0]))
        XCTAssertEqual(TrackSelector().select(from: tracks, kind: .audio, preference: .language("es")), .none)
    }
}
