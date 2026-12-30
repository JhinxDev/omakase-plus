"""Episode parsing and deterministic coverage selection for anime releases."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

from omakase.plus.media_types import EpisodeCoverage, MediaCandidate

BLEACH_COUR4_ANILIST_ID = 185874
BLEACH_COUR4_NUMBERING_OVERRIDE = "bleach-tybw-cour4-absolute-v1"
SLIME_S4_ANILIST_ID = 182205
SLIME_S4_NUMBERING_OVERRIDE = "slime-s4-absolute-v1"
_CONTRACT_IDS = frozenset({BLEACH_COUR4_ANILIST_ID, SLIME_S4_ANILIST_ID})

MHA_S4_ANILIST_ID = 104276
MHA_S4_NUMBERING_OVERRIDE = "mha-s4-absolute-v1"

_EXTRA_RE = re.compile(
    r"\b(?:n[\s._-]?c[\s._-]?(?:op|ed)|pv|trailer|preview|sample|creditless)\b",
    re.IGNORECASE,
)
# ".5" after its number makes an episode a recap between two others. In "Show.S02E13.1080p"
# the dot only parts the words, and so it does before "4K", "10bit" and "2nd".
_HALF = r"\.\d{1,2}(?!\d|(?:k|fps|st|nd|rd|th|[\s._-]?bits?)\b)"
# A corrected release of episode 5 is called "05v2". In "05v2-08" the number begins a range.
_END = r"(?=(?:v\d{1,2}(?!\s*[-~]\s*\d))?\b)"
_FRACTIONAL_EPISODE_RE = re.compile(
    r"(?:\bS\d{1,2}E|\bEP(?:ISODE)?[\s._-]*|(?:^|\s)-\s*)"
    rf"\d{{1,4}}{_HALF}",
    re.IGNORECASE,
)
_SEASON_EPISODE_RE = re.compile(
    r"\bS(?P<season>\d{1,2})E(?P<start>\d{1,4})"
    r"(?:\s*[-~]\s*(?:(?:S(?P<end_season>\d{1,2}))?E)?(?P<end>\d{1,4}))?",
    re.IGNORECASE,
)
_LOCAL_SEASON_EPISODE_RE = re.compile(
    rf"\bS(?:EASON)?[\s._-]*(?P<season>\d{{1,2}})\s*[-:]\s*(?P<episode>\d{{1,4}}){_END}",
    re.IGNORECASE,
)
_SEASON_BATCH_RE = re.compile(
    r"\bSEASON[\s._-]*(?P<season>\d{1,2}).*?"
    r"[\[(]\s*(?P<start>\d{1,4})\s*[-~]\s*(?P<end>\d{1,4})\s*[\])]",
    re.IGNORECASE,
)
_SPECIAL_RE = re.compile(rf"\b(?:SP|SPECIAL)[\s._-]?(?P<episode>\d{{1,4}}){_END}", re.I)
_NAMED_EPISODE_RE = re.compile(
    rf"\bEP(?:ISODE)?[\s._-]*(?P<episode>\d{{1,4}}){_END}", re.IGNORECASE
)
_BATCH_RE = re.compile(r"\b(?:BATCH|COMPLETE|ALL[\s._-]?EPISODES?)\b", re.I)
_SEASON_MARKER_RE = re.compile(r"\b(?:SEASON[\s._-]*|S)(?P<season>\d{1,2})\b", re.IGNORECASE)
_NUMERIC_RANGE_RE = re.compile(r"\b(?P<start>\d{1,3})\s*[-~]\s*(?P<end>\d{1,3})\b")
_DASH_EPISODE_RE = re.compile(
    rf"(?:^|\s)-\s*(?P<episode>\d{{1,4}})(?!\s*[-~]){_END}", re.IGNORECASE
)
_MHA_ABSOLUTE_RE = re.compile(
    rf"(?:^|\s)-\s*(?P<start>\d{{2,3}})(?:\s*[-~]\s*(?P<end>\d{{2,3}}))?{_END}", re.IGNORECASE
)


def _bounded_episodes(start: int, end: int, expected: int | None) -> frozenset[int]:
    if end < start:
        start, end = end, start
    upper_bound = min(10000, expected) if expected is not None and expected >= 0 else 10000
    lower = max(1, start)
    upper = min(end, upper_bound)
    if upper < lower:
        return frozenset()
    return frozenset(range(lower, upper + 1))


def _mha_s4_override(title: str, season: int, anilist_id: int | None) -> EpisodeCoverage | None:
    if anilist_id != MHA_S4_ANILIST_ID or season != 4:
        return None
    match = _MHA_ABSOLUTE_RE.search(title)
    if not match:
        return None
    start = int(match.group("start"))
    end = int(match.group("end") or start)
    absolute = range(max(64, min(start, end)), min(88, max(start, end)) + 1)
    episodes = frozenset(value - 63 for value in absolute)
    if not episodes:
        return None
    return EpisodeCoverage(
        episodes=episodes,
        numbering_override=MHA_S4_NUMBERING_OVERRIDE,
    )


_COUR_MARKER_RE = re.compile(r"\b(?:cour|part)[\s._-]*(\d{1,2})\b", re.I)
_ORDINAL_SEASON_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)[\s._-]+season\b", re.I)
_BRACKET_EPISODE_RE = re.compile(r"\[\s*(\d{1,2})(?:v\d+)?\s*\]", re.I)
_TYBW_EPISODE_RE = re.compile(rf"\bTYBW[\s._-]*(\d{{1,3}})(?:\s*[-~]\s*(\d{{1,3}}))?{_END}", re.I)
_CANONICAL_DASH_RANGE_RE = re.compile(
    rf"(?:^|\s)-\s*(?P<start>\d{{1,3}})(?:\s*[-~]\s*(?P<end>\d{{1,3}}))?{_END}", re.I
)
_CANONICAL_NAMED_RE = re.compile(
    r"\b(?:EP(?:ISODE)?|E)[\s._-]*(?P<start>\d{1,3})"
    rf"(?:\s*[-~]\s*(?P<end>\d{{1,3}}))?(?:v\d+)?(?!\d)(?!{_HALF})\b",
    re.I,
)
_CANONICAL_PAREN_RANGE_RE = re.compile(r"\(\s*(?P<start>\d{1,3})\s*[-~]\s*(?P<end>\d{1,3})\s*\)")
_CANONICAL_BRACKET_RE = re.compile(
    r"\[\s*(?P<start>\d{1,2})(?:\s*[-~]\s*(?P<end>\d{1,2}))?(?:v\d+)?\s*\]", re.I
)


def _unconsumed_episode_suffix(text: str, match: re.Match[str]) -> bool:
    suffix = text[match.end() :]
    revision = re.match(r"v\d+", suffix, re.I)
    if revision:
        suffix = suffix[revision.end() :]
    more = rf"(?:[a-z0-9]|{_HALF}|[\s._]*E\d|\s*[-~]\s*(?:S\d{{1,2}})?E?\d)"
    return bool(re.match(more, suffix, re.I))


def _canonical_numbering(
    text: str, season: int, expected: int | None, anilist_id: int | None
) -> EpisodeCoverage | None:
    """Exact-title contracts; None delegates only unrelated titles to legacy parsing.

    Local and absolute claims must agree. Out-of-contract ranges are rejected,
    never clipped into the target cour. A future episode can be parsed, but the
    acquisition layer still intersects it with aired required coverage.
    """
    if anilist_id not in _CONTRACT_IDS:
        return None
    empty = EpisodeCoverage()
    if re.search(rf"\bE[\s._-]*\d+(?:v\d+)?{_HALF}", text, re.I):
        return empty
    if re.search(r"\b(?:OVA|OAD|SPECIAL|DIARIES|SPIN[\s._-]*OFF)\b", text, re.I):
        return empty
    if re.search(rf"\bTYBW[\s._-]*\d+{_HALF}", text, re.I):
        return empty
    normalized = " ".join(re.findall(r"[a-z0-9]+", text.casefold()))
    ordinal_seasons = list(_ORDINAL_SEASON_RE.finditer(text))
    # "4th Season - 05" names season 4 and episode 5. The overlapping
    # "Season - 05" substring must not invent a second season claim.
    season_markers = {
        int(match.group("season"))
        for match in _SEASON_MARKER_RE.finditer(text)
        if not any(ordinal.start() <= match.start() < ordinal.end() for ordinal in ordinal_seasons)
    }
    season_markers.update(int(match.group(1)) for match in ordinal_seasons)
    explicit = list(_SEASON_EPISODE_RE.finditer(text))
    season_markers.update(int(match.group("season")) for match in explicit)
    season_markers.update(
        int(match.group("end_season")) for match in explicit if match.group("end_season")
    )
    if anilist_id == BLEACH_COUR4_ANILIST_ID:
        if season not in {2, 4}:
            return empty
        if "bleach" not in normalized.split() or not (
            re.search(r"\btybw(?=[\s._\d-])", text, re.I)
            or "thousand year blood war" in normalized
            or "sennen kessen" in normalized
        ):
            return empty
        cours = {int(match.group(1)) for match in _COUR_MARKER_RE.finditer(text)}
        if cours - {4}:
            return empty
        explicit_seasons = {int(match.group("season")) for match in explicit}
        if season_markers - {1, 4, 17} or (season_markers & {1, 17}) - explicit_seasons:
            return empty
        if "soukoku tan" in normalized or "ketsubetsu tan" in normalized:
            return empty
        local_identity = bool(
            cours == {4} or "calamity" in normalized or "kashin tan" in normalized
        )
        offset, total, tag = 40, 10, BLEACH_COUR4_NUMBERING_OVERRIDE
    else:
        if season_markers - {4}:
            return empty
        if season != 4 or not (
            "tensei shitara slime datta ken" in normalized
            or "that time i got reincarnated as a slime" in normalized
        ):
            return empty
        # Main-series absolute numbers establish S4; local numbers need a
        # source-title S4 claim as well as the canonical monitor identity.
        local_identity = season_markers == {4}
        offset, total, tag = 72, 24, SLIME_S4_NUMBERING_OVERRIDE

    claims: list[tuple[int, int, bool]] = []
    for match in explicit:
        if _unconsumed_episode_suffix(text, match):
            return empty
        start, end = int(match.group("start")), int(match.group("end") or match.group("start"))
        global_claim = anilist_id == BLEACH_COUR4_ANILIST_ID and int(match.group("season")) in {
            1,
            17,
        }
        if global_claim and not offset < start <= end <= offset + total:
            return empty
        claims.append((start, end, not global_claim))
    absolute_dash_matches = list(_CANONICAL_DASH_RANGE_RE.finditer(text))
    for match in _LOCAL_SEASON_EPISODE_RE.finditer(text):
        if int(match.group("season")) != 4:
            return empty
        if any(
            item.group("end") and item.start() <= match.start("episode") < item.end()
            for item in absolute_dash_matches
        ):
            continue
        claims.append((int(match.group("episode")), int(match.group("episode")), False))
    for match in _TYBW_EPISODE_RE.finditer(text):
        claims.append((int(match.group(1)), int(match.group(2) or match.group(1)), False))
    # Absolute dash ranges are recognized without the generic batch clamping.
    for match in absolute_dash_matches:
        if _unconsumed_episode_suffix(text, match):
            return empty
        claims.append(
            (int(match.group("start")), int(match.group("end") or match.group("start")), False)
        )
    for pattern in (_CANONICAL_NAMED_RE, _CANONICAL_BRACKET_RE, _CANONICAL_PAREN_RANGE_RE):
        for match in pattern.finditer(text):
            if any(item.start() <= match.start() < item.end() for item in explicit):
                continue
            if _unconsumed_episode_suffix(text, match):
                return empty
            start = int(match.group("start"))
            claims.append((start, int(match.group("end") or start), False))
    if not claims:
        return empty
    resolved: list[frozenset[int]] = []
    for start, end, explicit_local in claims:
        if end < start:
            return empty
        if not explicit_local and offset < start <= end <= offset + total:
            values = frozenset(range(start - offset, end - offset + 1))
        elif local_identity and 1 <= start <= end <= total:
            values = frozenset(range(start, end + 1))
        else:
            return empty
        if expected is not None and any(value > expected for value in values):
            return empty
        resolved.append(values)
    # Duplicate annotations are allowed, contradictory local/global claims are not.
    if any(values != resolved[0] for values in resolved[1:]):
        return empty
    return EpisodeCoverage(episodes=resolved[0], numbering_override=tag)


def parse_episode_coverage(
    title: str,
    season: int,
    *,
    expected: int | None,
    anilist_id: int | None = None,
) -> EpisodeCoverage:
    """Parse safe target-season episode claims from a release title or filename."""
    text = title or ""
    if _EXTRA_RE.search(text) or _FRACTIONAL_EPISODE_RE.search(text):
        return EpisodeCoverage()

    canonical = _canonical_numbering(text, season, expected, anilist_id)
    if canonical is not None:
        return canonical

    override = _mha_s4_override(text, season, anilist_id)
    if override is not None:
        return override

    explicit_matches = list(_SEASON_EPISODE_RE.finditer(text))
    if explicit_matches:
        explicit_seasons = {int(match.group("season")) for match in explicit_matches}
        explicit_seasons.update(
            int(match.group("end_season"))
            for match in explicit_matches
            if match.group("end_season") is not None
        )
        if explicit_seasons == {0}:
            specials: set[int] = set()
            for match in explicit_matches:
                start = int(match.group("start"))
                end = int(match.group("end") or start)
                specials.update(_bounded_episodes(start, end, 10000))
            return EpisodeCoverage(specials=frozenset(specials))
        if explicit_seasons != {season}:
            return EpisodeCoverage()
        episodes: set[int] = set()
        for match in explicit_matches:
            start = int(match.group("start"))
            end = int(match.group("end") or start)
            episodes.update(_bounded_episodes(start, end, expected))
        return EpisodeCoverage(episodes=frozenset(episodes))

    batch_match = _SEASON_BATCH_RE.search(text)
    if batch_match:
        if int(batch_match.group("season")) != season:
            return EpisodeCoverage()
        return EpisodeCoverage(
            episodes=_bounded_episodes(
                int(batch_match.group("start")),
                int(batch_match.group("end")),
                expected,
            )
        )

    local_match = _LOCAL_SEASON_EPISODE_RE.search(text)
    if local_match:
        if int(local_match.group("season")) != season:
            return EpisodeCoverage()
        episode = int(local_match.group("episode"))
        return EpisodeCoverage(episodes=_bounded_episodes(episode, episode, expected))

    special_match = _SPECIAL_RE.search(text)
    if special_match:
        return EpisodeCoverage(specials=frozenset({int(special_match.group("episode"))}))

    if _BATCH_RE.search(text):
        for range_match in _NUMERIC_RANGE_RE.finditer(text):
            episodes = _bounded_episodes(
                int(range_match.group("start")),
                int(range_match.group("end")),
                expected,
            )
            if episodes:
                return EpisodeCoverage(episodes=episodes)
        season_match = _SEASON_MARKER_RE.search(text)
        if season_match:
            if int(season_match.group("season")) != season:
                return EpisodeCoverage()
            if expected is not None:
                return EpisodeCoverage(episodes=_bounded_episodes(1, expected, expected))

    dash_match = _DASH_EPISODE_RE.search(text)
    if dash_match:
        episode = int(dash_match.group("episode"))
        return EpisodeCoverage(episodes=_bounded_episodes(episode, episode, expected))

    named_match = _NAMED_EPISODE_RE.search(text)
    if named_match:
        episode = int(named_match.group("episode"))
        return EpisodeCoverage(episodes=_bounded_episodes(episode, episode, expected))

    return EpisodeCoverage()


# Numbers in a release name that describe the video, not its episodes.
_NOT_AN_EPISODE_RE = re.compile(
    r"\b(?:\d{3,4}\s*[xX×]\s*\d{3,4}|\d{3,4}[pi]|[248]k|[hx][\s._]?26[456]|av1|vp9|hi10p?"
    r"|\d{1,2}[\s._-]?bits?|(?:aac|ac-?3|e-?ac-?3|ddp?a?|dd\+|dts(?:-?hd)?|flac|opus|truehd|ma|lpcm)"
    r"[\s._-]?\d?(?:[\s._]\d)?|\d\.\d(?:ch)?|(?:19|20)\d{2}|v\d|\d{2}(?:\.\d+)?\s?fps"
    r"|mp4|cp932|utf-?8|[a-f0-9]{8})\b",
    re.IGNORECASE,
)
_SEASON_NAME_RE = re.compile(
    r"\b(?:SEASON[\s._-]*|S)0*(?P<number>\d{1,2})\b"
    r"|\b0*(?P<ordinal>\d{1,2})(?:st|nd|rd|th)[\s._-]+season\b",
    re.IGNORECASE,
)
_PACK_RANGE_RE = re.compile(
    r"(?<![\w.~+–～-])(?:EP?\.?\s?)?(?P<start>\d{1,3})\s*[-~–～]\s*(?:EP?\.?\s?)?(?P<end>\d{1,3})"
    r"(?=(?:v\d|\s?(?:FIN|END))?(?:[\s\])+,|]|$))",
    re.IGNORECASE,
)
# A number after one of these words counts something else than episodes.
_OTHER_COUNT_RE = re.compile(
    r"\b(?:seasons?|s|vol(?:ume)?s?|parts?|cours?|arcs?|movies?|films?|dis[ck]s?|cd|bd|dvd|ova|oad"
    r"|sp|specials?|extras?|ch(?:apter)?s?|phase|stage|ver(?:sion)?|no)[\s._-]*$",
    re.IGNORECASE,
)
# "Show 2 [01-12]" is another season, whatever the name of the wanted one says.
_NUMBERED_TITLE_RE = re.compile(r"\b(?:[2-9]|II|III|IV|V|VI|VII)[\s\[(_.-]*$")
_PART_OF_A_SHOW_RE = re.compile(
    r"\b(?:ova|oad|ona|sp|specials?|extras?|movies?|films?|part|cour|vol(?:ume)?|arc|dis[ck]"
    r"|ost|soundtrack|manga|novel|recap|compilation|digest|op|ed|opening|ending|creditless"
    r"|nc(?:op|ed)?|menu|pv|cm|trailer|preview|promo|bonus|sampler|half)s?\b",
    re.IGNORECASE,
)
_HALF_A_SEASON_RE = re.compile(r"\b(?:part|cour|half)s?\b", re.IGNORECASE)
_FIRST_BRACKET_RE = re.compile(r"^\s*(?:\[[^\]]*\]|\([^)]*\)|【[^】]*】)")
# Words in front of the episodes that do not say which show it is.
_PLAIN_WORDS = frozenset(
    "the and tv anime series show season seasons s complete full whole all episode episodes "
    "eps ep batch pack bd bdrip bdremux bdmv blu ray bluray dvd dvdrip web webrip webdl dl rip "
    "remux hdtv hd fhd uhd hdr sdr hevc avc x264 x265 h264 h265 dual multi audio audios sub subs "
    "subbed subtitle subtitles dub dubbed eng english jp jpn jap japanese ita raw raws uncensored "
    "uncut remastered remaster cr nf amzn dsnp hidive aac flac opus ac3 eac3 bit".split()
)


def _title_words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.findall(r"[^\W_]+", re.sub(r"(?<=\w)['’`](?=\w)", "", text))


def _names_this_show(before: str, titles: Sequence[str]) -> bool:
    """Is there nothing but the wanted title in front of the season or the episodes?

    A sequel is often named "<this show> <one more word> 01-12", and the numbers in its
    files fit this show as well.
    """
    known = {word for title in titles for word in _title_words(title)}
    before = _SEASON_NAME_RE.sub(" ", _NOT_AN_EPISODE_RE.sub(" ", before))
    names = [
        set(_title_words(name)) - (_PLAIN_WORDS - known)
        for name in re.split(r"[/|]", _FIRST_BRACKET_RE.sub(" ", before))
    ]
    # "Its Chinese name / its Japanese name / Title": one that is known is enough there.
    return any(name and name <= known for name in names) and not any(
        word.isascii() for name in names for word in name - known
    )


def parse_release_coverage(
    title: str,
    season: int,
    *,
    titles: Sequence[str],
    expected: int | None,
    anilist_id: int | None = None,
    season_name_is_enough: bool = True,
) -> EpisodeCoverage:
    """Read a release name as ``parse_episode_coverage`` does, and know complete packs as well.

    Many packs are named "Show 1-13 1080p" or "Show S01 [1080p]", without "batch". They count
    only when nothing in the name speaks against a complete season: the range starts at the
    first episode, the season is the wanted one, and no other number is left over. The files
    are read again once the release is opened, so this only decides what is worth opening.
    ``titles`` are all the names of the wanted show: with any other word it may be a sequel.
    ``season_name_is_enough`` is False where the list of files can be asked for instead.
    """
    parsed = parse_episode_coverage(title, season, expected=expected, anilist_id=anilist_id)
    text = title or ""
    if (
        expected is None
        or expected < 2
        or parsed.specials
        or parsed.numbering_override
        or anilist_id in _CONTRACT_IDS
        or _EXTRA_RE.search(text)
        or _FRACTIONAL_EPISODE_RE.search(text)
        or _SEASON_EPISODE_RE.search(text)
        or _LOCAL_SEASON_EPISODE_RE.search(text)
    ):
        return parsed
    seasons = {
        int(match.group("number") or match.group("ordinal"))
        for match in _SEASON_NAME_RE.finditer(text)
    }
    if seasons - {season} or (season != 1 and not seasons):
        return parsed

    ranges = {
        (int(match.group("start")), int(match.group("end"))): match
        for match in reversed(list(_PACK_RANGE_RE.finditer(text)))
        if not _OTHER_COUNT_RE.search(text[: match.start()])
        and not (not seasons and _NUMBERED_TITLE_RE.search(text[: match.start()]))
    }
    if len(ranges) == 1:
        (((start, end), found),) = ranges.items()
        if (
            start in {0, 1}
            and 2 <= end <= expected
            and not _HALF_A_SEASON_RE.search(text[found.end() :])
            and _names_this_show(text[: found.start()], titles)
        ):
            return EpisodeCoverage(episodes=_bounded_episodes(start, end, expected))
    if parsed.episodes or ranges or not seasons or not season_name_is_enough:
        return parsed
    if not _names_this_show(text[: _SEASON_NAME_RE.search(text).start()], titles):
        return parsed
    rest = _SEASON_NAME_RE.sub(" ", _NOT_AN_EPISODE_RE.sub(" ", text))
    if re.search(r"\d", rest) or _PART_OF_A_SHOW_RE.search(rest):
        return parsed
    return EpisodeCoverage(episodes=_bounded_episodes(1, expected, expected))


def parse_single_file_coverage(
    title: str,
    season: int,
    *,
    expected: int | None,
    anilist_id: int | None = None,
) -> EpisodeCoverage:
    """Require one unclipped, consistent episode claim for strict file evidence."""
    empty = EpisodeCoverage()
    if re.search(r"\bS\d{1,2}E\d{1,4}(?:[._\s]*E\d{1,4})+", title, re.I):
        return empty
    for pattern in (
        _SEASON_EPISODE_RE,
        _CANONICAL_DASH_RANGE_RE,
        _CANONICAL_NAMED_RE,
        _CANONICAL_BRACKET_RE,
    ):
        if any(match.group("end") is not None for match in pattern.finditer(title)):
            return empty
    if any(
        match.group(2) is not None for match in _TYBW_EPISODE_RE.finditer(title)
    ) or _NUMERIC_RANGE_RE.search(title):
        return empty
    parsed = parse_episode_coverage(title, season, expected=None, anilist_id=anilist_id)
    if len(parsed.episodes) != 1 or parsed.specials:
        return empty
    if expected is not None and max(parsed.episodes) > expected:
        return empty
    # Exact canonical contracts already reconcile every local/global annotation.
    if anilist_id in _CONTRACT_IDS:
        return parsed
    claims = [int(match.group("start")) for match in _SEASON_EPISODE_RE.finditer(title)]
    for pattern in (_LOCAL_SEASON_EPISODE_RE, _NAMED_EPISODE_RE, _DASH_EPISODE_RE):
        claims.extend(int(match.group("episode")) for match in pattern.finditer(title))
    claims.extend(int(match.group(1)) for match in _BRACKET_EPISODE_RE.finditer(title))
    if anilist_id == MHA_S4_ANILIST_ID and season == 4:
        claims = [value - 63 if 64 <= value <= 88 else value for value in claims]
    if not claims or any(value not in parsed.episodes for value in claims):
        return empty
    return parsed


def select_episode_cover(
    required: set[int] | frozenset[int], candidates: Sequence[MediaCandidate]
) -> tuple[MediaCandidate, ...]:
    """Choose a deterministic greedy set of candidates without mutating inputs."""
    missing = set(required)
    pool = list(candidates)
    chosen: list[MediaCandidate] = []

    while missing:
        ranked = sorted(
            (
                (
                    len(item.coverage & missing),
                    item.score,
                    item.seeders,
                    -item.size_bytes,
                    item.torrent_hash,
                    item,
                )
                for item in pool
            ),
            key=lambda row: row[:-1],
            reverse=True,
        )
        if not ranked or ranked[0][0] == 0:
            break
        item = ranked[0][-1]
        chosen.append(item)
        missing -= item.coverage
        pool.remove(item)

    return tuple(chosen)
