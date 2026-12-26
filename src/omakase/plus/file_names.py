"""Read what a file or folder name says, before a file is deleted because of its name.

Everything here errs on one side: a name with a word nobody expects does not "fit", and a
file whose name does not fit stays on the server.
"""

from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

from omakase.plus.title_matching import name_tokens

Names = frozenset[tuple[str, ...]]

_TAG = re.compile(r"\{[^}]*\}")
_BRACKETS = re.compile(r"\[([^\]]*)\]|\(([^)]*)\)")
_FIRST_BRACKET = re.compile(r"\s*\[([^\]]*)\]")
_SCENE_GROUP = re.compile(r"[\w)\]]-([^\W_]+)\s*$")
_CHECKSUM = re.compile(r"\s*[0-9a-f]{8}\s*", re.IGNORECASE)
_SEASON = re.compile(
    r"(?<!\S)(?:(?:s|season )(\d{1,3})|(\d{1,2})(?:st|nd|rd|th) season)(?!\S)", re.IGNORECASE
)
# The signs that tell "Show!" from "Show!!". name_tokens() leaves them out.
_SIGNS = frozenset("!?'†#")
# Something else than the episodes of a season.
_ELSE = frozenset(
    "special specials sp ova ovas oad oads ona extra extras movie movies film films part cour pv "
    "ncop nced opening ending trailer menu bonus recap ii iii iv".split()
)
_QUALITY = (
    r"(?:480|540|576|720|1080|1440|2160)p|4k|uhd|bd|bdrip|bdremux|bluray|blu ray|brrip|dvd|dvdrip"
    r"|web|web ?dl|web ?rip|hdtv|remux"
)
_DETAIL = (
    rf"{_QUALITY}|hd|hdr|hdr10|sdr|dv|dovi|hevc|avc|av1|[xh] ?26[45]|(?:8|10|12) ?bit|hi10p?|atmos"
    r"|(?:aac|e?ac3|ddp?|dts|flac|opus|truehd|mp3|ma)(?: ?[1-7] [01])?"
    r"|dual|multi|audio|dub(?:s|bed)?|sub(?:s|bed)?|multisubs?|english|eng|japanese|jpn|proper"
    r"|repack|remastered|uncensored|uncut|amzn|nf|dsnp|cr|hulu|atvp|batch|complete|v[2-9]"
)
_THROUGH = re.compile(
    r"(?:\s?[-~&+]\s?(?:s(\d{1,3})\s?)?(?:ep?)?|ep?)(\d{1,4})"
    rf"(?=\s*(?:$|[\[(._~&+-]|ep?\d)|\s+(?:{_QUALITY})(?!\w))",
    re.IGNORECASE,
)
_FIRST_QUALITY = re.compile(rf"(?<!\S)(?:{_QUALITY})(?!\S)")
_DETAILS = re.compile(rf"(?:{_DETAIL})(?: (?:{_DETAIL}))*")
_RELEASE = re.compile(rf"(?:{_QUALITY})(?: (?:{_DETAIL}))*")


class Reading(NamedTuple):
    fits: bool  # it says this title, or no title at all, and nothing unexpected
    seasons: frozenset[int] = frozenset()  # the seasons it names besides the title
    something_else: bool = False  # it speaks of a special, a movie, a part and the like
    without_season: bool = False  # "Show" for a title that is called "Show Season 2"


def signs(text: str) -> str:
    """The "!!" of "Show!!", which is another season than "Show!"."""
    letters = unicodedata.normalize("NFKC", text).replace("’", "'").replace("♯", "#")
    # "So" holds the drawn ones: "°", "★", "♪", "◎", "♭".
    return "".join(c for c in letters if c in _SIGNS or unicodedata.category(c) == "So")


def _take_seasons(words: tuple[str, ...]) -> tuple[str, set[int]]:
    text = " ".join(words)
    seasons = {int(match[1] or match[2]) for match in _SEASON.finditer(text)}
    return " ".join(_SEASON.sub(" ", text).split()), seasons


def _without_years(text: str, years: frozenset[int]) -> str:
    own = {str(year) for year in years}
    return " ".join(word for word in text.split() if word not in own)


def read_name(text: str, names: Names, years: frozenset[int], base: Names = frozenset()) -> Reading:
    """Does ``text`` say only this title, apart from a season and release details?

    "Show S2 [1080p]" does, with season 2. "Show Final Arc", "Show 2" and "Show BD OVA" do
    not. ``base`` holds the title's names without its season.
    """
    text = _TAG.sub(" ", text)
    seasons: set[int] = set()
    something_else = False

    def note(match: re.Match) -> str:
        nonlocal something_else
        inside = match[1] if match[1] is not None else match[2]
        words = name_tokens(inside)
        left, found = _take_seasons(words)
        left = _without_years(left, years)
        if left and not _DETAILS.fullmatch(left) and not _CHECKSUM.fullmatch(inside):
            something_else |= bool(_ELSE & set(words))
            return match[0]  # it may be part of the name, so it is read with it
        seasons.update(found)
        return " "

    def read(rest: str, *, any_title: bool) -> Reading | None:
        nonlocal something_else
        words = name_tokens(rest)
        group = _SCENE_GROUP.search(rest)
        for name in sorted(names | base, key=lambda name: (-len(name), name)):
            if name and words[: len(name)] == name:
                break
        else:
            if any_title:
                return None
            name = ()
        left, found = _take_seasons(words[len(name) :])
        left = _without_years(left, years)
        last = name_tokens(group[1]) if group else ()
        if len(last) == 1 and not last[0].isdigit() and last[0] not in _ELSE:
            shorter = left.removesuffix(f" {last[0]}")
            left = shorter if _RELEASE.fullmatch(shorter) else left
        something_else |= bool(_ELSE & set(left.split()))
        return Reading(
            not left or bool(_RELEASE.fullmatch(left)),
            frozenset(seasons | found),
            something_else,
            name in base and name not in names,
        )

    first = _FIRST_BRACKET.match(text)
    if first:  # a release group, when the title follows it
        words = name_tokens(first[1])
        left, found = _take_seasons(words)
        after = read(_BRACKETS.sub(note, text[first.end() :]), any_title=True)
        if after:
            unexpected = something_else or bool(_ELSE & set(words))
            return after._replace(
                fits=after.fits and not _ELSE & set(words),
                seasons=after.seasons | found,
                something_else=unexpected,
            )
        seasons.clear()
        something_else = False
    result = read(_BRACKETS.sub(note, text), any_title=False)
    assert result is not None
    return result


def read_after_number(text: str, episode: int) -> tuple[Reading, int]:
    """Read what follows an episode number, and the last episode the file holds.

    An episode's own title is free text. Notes in brackets are not, and neither are one or
    two words such as in "Show - 01 OVA 1080p", or a first word that names a special.
    """
    seasons: set[int] = set()
    something_else = False
    through, end = episode, 0
    while match := _THROUGH.match(text, end):
        seasons |= {int(match[1])} if match[1] else set()
        something_else |= int(match[2]) <= through  # "Show - 2 - 01" is not a range
        through, end = int(match[2]), match.end()
    for one, two in _BRACKETS.findall(text):
        words = name_tokens(one or two)
        seasons |= _take_seasons(words)[1]
        something_else |= bool(_ELSE & set(words))
    plain = " ".join(name_tokens(_BRACKETS.sub(" ", text[end:])))
    seasons |= _take_seasons(tuple(plain.split()))[1]
    said, _, details = _FIRST_QUALITY.sub("\n", plain, count=1).partition("\n")
    words = said.split()
    something_else |= bool(_ELSE & {*words[: 2 if len(words) <= 2 else 1], *details.split()})
    return Reading(not something_else, frozenset(seasons), something_else), through
