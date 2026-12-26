"""Tell apart titles that share a name before their files are played or deleted."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

_TAGS_AND_YEARS = re.compile(r"\s*(?:\{[^}]+\}|\(\d{4}\)|\[\d{4}\])\s*")
_YEAR = re.compile(r"[(\[](\d{4})[)\]]")
_SEASON_MARK = re.compile(r"(.+) (?:season (\d{1,2})|(\d{1,2})(?:st|nd|rd|th) season)")
_ADDED_SEASON = re.compile(r"(?:s|season )(\d{1,3})(?= |$)|(\d{1,2})(?:st|nd|rd|th) season(?= |$)")
_NOTES = re.compile(r"^\s*\[[^\]]*\]|\{[^}]*\}")
_BRACKETS = re.compile(r"\[([^\]]*)\]|\(([^)]*)\)")
_CHECKSUM = re.compile(r"\s*[0-9a-f]{8}\s*", re.IGNORECASE)
# From one of these words on, a file name describes the release and not the title.
_RELEASE_WORDS = frozenset(
    "480p 576p 720p 1080p 2160p 4k uhd bd bdrip bluray blu brrip dvd dvdrip web webdl webrip "
    "hdtv remux hdr hevc avc x264 x265 h264 h265".split()
)


@lru_cache(maxsize=8192)
def name_tokens(text: str) -> tuple[str, ...]:
    # Imported here: the catalogue module loads the sync code, which loads this file.
    from omakase.plus.debrid_catalog import _tokens

    return _tokens(str(text).replace("×", " x "))


@lru_cache(maxsize=8192)
def base_name(title: str) -> tuple[str, ...]:
    return name_tokens(_TAGS_AND_YEARS.sub(" ", str(title)).strip())


def title_names(*titles: object) -> frozenset[tuple[str, ...]]:
    """Every name a title goes by, with and without its year."""
    return frozenset(
        name
        for title in titles
        if title
        for name in (name_tokens(str(title)), base_name(str(title)))
        if name
    )


def title_year(title: object) -> int | None:
    match = _YEAR.search(str(title or ""))
    return int(match[1]) if match else None


def whole_year(value: object) -> int | None:
    text = str(value or "")[:4]
    return int(text) if text.isdigit() and 1870 <= int(text) <= 2200 else None


def _verdict(
    want: int | None,
    have: int | None,
    rival_years: list[int | None],
    other_folders: bool,
    tolerance: int,
) -> bool | None:
    """Is a folder with the right name this title's? True, False, or None for can't tell."""
    crowded = bool(rival_years) or other_folders
    if have is None:
        return None if crowded else True
    if want != have and have in rival_years:
        return False
    if want is None:
        return None if crowded else True
    if want == have:
        return None if have in rival_years else True
    if abs(want - have) > tolerance:
        return False
    return None if crowded else True


def top_folder(entry) -> str:
    return "/".join(entry.relpath.split("/")[:2])


def split_by_name(
    entries,
    *,
    titles: tuple[object, ...],
    year: int | None,
    rival_years: Callable[[], list[int | None]],
    ours: Callable[[object], bool],
    theirs: Callable[[object], bool],
    tolerance: int,
) -> tuple[list, list]:
    """Sort the files whose folder goes by this title's name.

    Returns the ones that are this title's and the ones nobody can tell apart. A file
    tagged with another title's id is in neither, and one tagged with this title's id
    is matched by that id, not here.
    """
    names = title_names(*titles)
    with_year = names - {base_name(str(title)) for title in titles if title}
    named = [entry for entry in entries if entry.title_tokens in names]
    untagged = [entry for entry in named if not ours(entry) and not theirs(entry)]
    if not untagged:
        return [], []
    folders = {top_folder(entry): (theirs(entry), entry.year) for entry in named if not ours(entry)}
    years = rival_years()
    certain: list = []
    unclear: list = []
    for entry in untagged:
        have = entry.year
        if have is None and entry.title_tokens in with_year:
            have = year
        others = any(
            tagged or other_year != entry.year
            for folder, (tagged, other_year) in folders.items()
            if folder != top_folder(entry)
        )
        verdict = _verdict(year, have, years, others, tolerance)
        if verdict:
            certain.append(entry)
        elif verdict is None:
            unclear.append(entry)
    return certain, unclear


@dataclass(frozen=True, slots=True)
class AnimeRival:
    anilist_id: int
    names: frozenset[tuple[str, ...]]
    year: int | None
    format: str
    season: tuple[tuple[str, ...], int] | None


def _season_of(title: str) -> tuple[tuple[str, ...], int] | None:
    match = _SEASON_MARK.fullmatch(" ".join(base_name(title)))
    if match is None:
        return None
    return tuple(match[1].split()), int(match[2] or match[3])


def season_of(title: str) -> int | None:
    """The season a title names itself, such as 2 for "Show 2nd Season"."""
    found = _season_of(title)
    return found[1] if found else None


def names_without_season(title: str) -> frozenset[tuple[str, ...]]:
    """ "Show" for "Show Season 2", whose files are often called "Show S02E01"."""
    found = _season_of(title)
    return frozenset({found[0]}) if found else frozenset()


def without_notes(text: str, years: frozenset[int]) -> str:
    """A file name without its release group, tags, checksum, quality or own year."""

    def note(match: re.Match) -> str:
        inside = match[1] if match[1] is not None else match[2]
        words = name_tokens(inside)
        release = not words or words[0] in _RELEASE_WORDS or _CHECKSUM.fullmatch(inside)
        return " " if release or words in {(str(year),) for year in years} else match[0]

    return _BRACKETS.sub(note, _NOTES.sub(" ", text))


def read_name(
    text: str, names: frozenset[tuple[str, ...]], years: frozenset[int]
) -> tuple[bool, int | None]:
    """Does a file or folder name say only this title? Also the season it adds, if any.

    "Show S2 1080p" does, with season 2. "Show Final Arc", "Show 2" and "Show OVA" do not:
    they may be another title in the same folder.
    """
    words = name_tokens(without_notes(text, years))
    season = None
    for name in names:
        if words[: len(name)] != name:
            continue
        rest = words[len(name) :]
        added = None
        if mark := _ADDED_SEASON.match(" ".join(rest)):
            season = added = int(mark[1] or mark[2])
            rest = rest[len(mark[0].split()) :]
        if rest and rest[0] in {str(year) for year in years}:
            rest = rest[1:]
        if not rest or rest[0] in _RELEASE_WORDS:
            return True, added
    return False, season


def anime_rivals(db) -> list[AnimeRival]:
    """Every anime any account follows or plans, to compare names against."""
    rows = db.execute(
        """SELECT e.anilist_id, e.title, e.format, y.release_year
           FROM (SELECT anilist_id, title, format FROM media_monitors
                 UNION SELECT anilist_id, title, '' FROM anilist_plannings) e
           LEFT JOIN anime_release_years y ON y.anilist_id = e.anilist_id
           ORDER BY e.anilist_id, e.format DESC"""
    ).fetchall()
    formats: dict[int, str] = {}
    rivals = []
    for row in rows:
        anilist_id, title = int(row["anilist_id"]), str(row["title"] or "")
        kind = formats.setdefault(anilist_id, str(row["format"] or "").upper())
        rivals.append(
            AnimeRival(
                anilist_id,
                title_names(title),
                row["release_year"] or title_year(title),
                kind,
                _season_of(title),
            )
        )
    return rivals


def movie_rivals(db) -> list[tuple[str, frozenset, int | None]]:
    """Movies some account has asked for or watched. Browsed titles do not count."""
    rows = db.execute(
        """SELECT DISTINCT c.imdb_id, c.title, c.year FROM movie_catalog c
           WHERE EXISTS (SELECT 1 FROM movie_requests r WHERE r.user_id = c.user_id
                           AND r.imdb_id = c.imdb_id AND r.code <> 'copy_removed')
              OR EXISTS (SELECT 1 FROM movie_history h WHERE h.user_id = c.user_id
                           AND h.imdb_id = c.imdb_id
                           AND (h.status <> 'unwatched' OR h.rating IS NOT NULL))"""
    ).fetchall()
    return [(str(r["imdb_id"]), title_names(r["title"]), whole_year(r["year"])) for r in rows]


def tv_rivals(db) -> list[tuple[int, frozenset, int | None]]:
    """Shows some account keeps, asked for or watched. Browsed titles do not count."""
    rows = db.execute(
        """SELECT c.tmdb_id, c.metadata_json FROM tv_catalog c
           WHERE json_extract(c.metadata_json, '$.in_collection')
              OR EXISTS (SELECT 1 FROM for_you_requests r WHERE r.user_id = c.user_id
                           AND r.kind = 'tv' AND r.title_id = c.tmdb_id)
              OR EXISTS (SELECT 1 FROM tv_history h WHERE h.user_id = c.user_id
                           AND h.tmdb_id = c.tmdb_id
                           AND (h.status <> 'unwatched' OR h.rating IS NOT NULL))"""
    ).fetchall()
    rivals = []
    for row in rows:
        meta = json.loads(row["metadata_json"])
        names = title_names(meta.get("title"), meta.get("original_title"))
        rivals.append((int(row["tmdb_id"]), names, whole_year(meta.get("year"))))
    return rivals


def several_share_a_name(db, domain: str, names: frozenset) -> bool:
    """Does the catalogue, browsed titles included, know two movies (or shows) of one name?"""
    rows = db.execute(
        "SELECT imdb_id, title, original_title FROM movie_catalog"
        if domain == "movie"
        else """SELECT tmdb_id, json_extract(metadata_json, '$.title'),
                       json_extract(metadata_json, '$.original_title')
                FROM tv_catalog WHERE json_valid(metadata_json)"""
    )
    return len({row[0] for row in rows if title_names(row[1], row[2]) & names}) > 1


def release_year(db, anilist_id: int, title: object) -> int | None:
    row = db.execute(
        "SELECT release_year FROM anime_release_years WHERE anilist_id = ?", (anilist_id,)
    ).fetchone()
    return int(row[0]) if row else title_year(title)


def record_release_year(db, anilist_id: int, year: object) -> None:
    """Keep the year AniList gives a title. It tells same-named shows apart."""
    value = whole_year(year)
    if value is None:
        return
    db.execute(
        """INSERT INTO anime_release_years (anilist_id, release_year) VALUES (?, ?)
           ON CONFLICT (anilist_id) DO UPDATE SET release_year = excluded.release_year""",
        (anilist_id, value),
    )
