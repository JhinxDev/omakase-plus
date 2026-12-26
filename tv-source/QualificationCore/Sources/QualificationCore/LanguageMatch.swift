import Foundation

/// Compares the language codes media files carry.
///
/// One language turns up as "fr", "fre", "fra" or "fr-CA". Comparing the first letters gets
/// this wrong both ways: "est" is Estonian and not "es", "ger" is German, and "French"
/// contains "en".
public enum LanguageMatch {
    /// One selectable track: its language tag if it has one, and the name shown for it.
    public struct Option: Sendable {
        public let tag: String?
        public let name: String?

        public init(tag: String?, name: String?) {
            self.tag = tag
            self.name = name
        }
    }

    /// The two-letter form of a tag, or its three-letter form when this table has no shorter
    /// one. Nil when the tag names no language.
    public static func code(_ tag: String) -> String? {
        let parts = tag.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            .split(whereSeparator: { $0 == "-" || $0 == "_" })
        guard let primary = parts.first.map(String.init), (2...3).contains(primary.count),
              primary.allSatisfy(\.isLetter), !["und", "mul", "zxx", "mis"].contains(primary)
        else { return nil }
        return shortForms[primary] ?? primary
    }

    /// The best option for a language: a matching tag first, and then, among the options
    /// without a tag, one whose name says so.
    public static func bestIndex(for wanted: String, in options: [Option]) -> Int? {
        guard let target = code(wanted) else { return nil }
        if let tagged = options.firstIndex(where: { $0.tag.flatMap(code) == target }) { return tagged }
        return options.firstIndex { option in
            option.tag.flatMap(code) == nil && option.name.map { mentions($0, code: target) } == true
        }
    }

    /// Whether a track name spells the language out, as a whole word.
    static func mentions(_ name: String, code target: String) -> Bool {
        let words = Set(name.lowercased().split(whereSeparator: { !$0.isLetter }).map(String.init))
        if let spelled = names[target], !words.isDisjoint(with: spelled) { return true }
        return words.contains { $0.count == 3 && code($0) == target }
    }

    private static let names: [String: Set<String>] = [
        "ar": ["arabic"], "da": ["danish", "dansk"], "de": ["german", "deutsch"],
        "en": ["english"], "es": ["spanish", "español", "castellano"],
        "fr": ["french", "français"], "hi": ["hindi"], "it": ["italian", "italiano"],
        "ja": ["japanese"], "ko": ["korean"], "nl": ["dutch", "nederlands"],
        "no": ["norwegian", "norsk"], "pl": ["polish", "polski"],
        "pt": ["portuguese", "português"], "ru": ["russian"], "sv": ["swedish", "svenska"],
        "zh": ["chinese", "mandarin"],
    ]

    /// ISO 639-2, both its bibliographic and terminological codes, and a few retired or
    /// narrower codes, to the two-letter form.
    private static let shortForms: [String: String] = [
        "alb": "sq", "sqi": "sq", "ara": "ar", "arm": "hy", "hye": "hy", "baq": "eu", "eus": "eu",
        "bel": "be", "ben": "bn", "bos": "bs", "bul": "bg", "bur": "my", "mya": "my", "cat": "ca",
        "chi": "zh", "zho": "zh", "cmn": "zh", "cze": "cs", "ces": "cs", "dan": "da",
        "dut": "nl", "nld": "nl", "eng": "en", "est": "et", "fin": "fi", "fre": "fr", "fra": "fr",
        "geo": "ka", "kat": "ka", "ger": "de", "deu": "de", "gre": "el", "ell": "el", "guj": "gu",
        "heb": "he", "iw": "he", "hin": "hi", "hrv": "hr", "scr": "hr", "hun": "hu",
        "ice": "is", "isl": "is", "ind": "id", "in": "id", "ita": "it", "jpn": "ja", "kan": "kn",
        "kaz": "kk", "khm": "km", "kor": "ko", "lao": "lo", "lav": "lv", "lit": "lt",
        "mac": "mk", "mkd": "mk", "may": "ms", "msa": "ms", "mal": "ml", "mar": "mr",
        "mon": "mn", "nep": "ne", "nor": "no", "nob": "no", "nno": "no", "nb": "no", "nn": "no",
        "per": "fa", "fas": "fa", "pol": "pl", "por": "pt", "rum": "ro", "ron": "ro",
        "rus": "ru", "slo": "sk", "slk": "sk", "slv": "sl", "spa": "es", "srp": "sr",
        "scc": "sr", "swa": "sw", "swe": "sv", "tam": "ta", "tel": "te", "tha": "th",
        "tgl": "tl", "fil": "tl", "tur": "tr", "ukr": "uk", "urd": "ur", "vie": "vi",
        "wel": "cy", "cym": "cy",
    ]
}
