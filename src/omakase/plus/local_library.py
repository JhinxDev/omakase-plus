"""Local NAS/disk media discovery, matching, safe deletion, and bounded byte access."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cache, partial
from pathlib import Path
from typing import NamedTuple

from omakase.plus import file_names, title_matching
from omakase.plus.btih import normalize_btih
from omakase.plus.debrid_library import CloudSource
from omakase.plus.language_source import digest
from omakase.plus.storage import MEDIA_SUFFIXES

_LOCAL_URI_PREFIX = "local://v1/"
LOCAL_ACCOUNT = "local-storage"
_URI_RE = re.compile(r"local://v1/([0-9a-f]{64})\Z")
_IMDB_TAG = re.compile(r"\{imdb-(tt[0-9]{7,10})\}", re.IGNORECASE)
_TMDB_TAG = re.compile(r"\{tmdb-([1-9][0-9]{0,9})\}", re.IGNORECASE)
_ANILIST_TAG = re.compile(r"\{anilist-([1-9][0-9]{0,12})\}", re.IGNORECASE)
_TV_EP_RE = re.compile(r"(?:^|[^a-z0-9])s(\d{1,3})[.\s_-]*e(\d{1,4})(?:[^0-9]|$)", re.IGNORECASE)
_ALT_EP_RE = re.compile(r"(?:^|[^0-9])(\d{1,2})x(\d{2,4})(?:[^0-9]|$)", re.IGNORECASE)
_SEASON_DIR_RE = re.compile(r"season\s*(\d{1,3})\b", re.IGNORECASE)
_ANIME_EP_RE = re.compile(
    r"(?:^|[\s.\[_-])(?:ep(?:isode)?[.\s_-]*|-\s+)0*([1-9][0-9]{0,3})(?:v\d)?(?=[\s.\]_(-]|$)",
    re.IGNORECASE,
)
_TITLE_CLEAN_RE = re.compile(r"\s*(?:\{[^}]+\}|\(\d{4}\)|\[\d{4}\])\s*")


def parse_anime_episode(filename: str) -> int | None:
    """Extract a 1-based anime episode number from a media filename."""
    stem = Path(filename).stem
    if match := _TV_EP_RE.search(stem):
        return int(match[2])
    if match := _ALT_EP_RE.search(stem):
        return int(match[2])
    cleaned = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", stem)
    if match := _ANIME_EP_RE.search(cleaned):
        return int(match[1])
    return None


_SCAN_TTL = 30.0
_PROBE_CACHE_MAX = 2048
_UNKNOWN_DURATION = 43_200.0  # the longest the player accepts
_PROBE_CACHE: OrderedDict[tuple[str, int, int], float] = OrderedDict()
_INDEX_CACHE: dict[str, object] = {"root": "", "expires": 0.0, "entries": (), "by_uri": {}}


@dataclass(frozen=True, slots=True)
class LocalMediaFile:
    uri: str
    path: Path
    relpath: str
    category: str
    size: int
    mtime_ns: int
    version: str
    imdb_id: str | None = None
    tmdb_id: int | None = None
    anilist_id: int | None = None
    title_tokens: tuple[str, ...] = ()
    year: int | None = None
    season: int | None = None
    episode: int | None = None


def library_root() -> Path | None:
    """Return the configured local media library root if present on disk."""
    raw = os.getenv("OMAKASE_LIBRARY_ROOT", "").strip()
    if not raw:
        return None
    root = Path(raw)
    try:
        resolved = root.resolve(strict=True)
    except OSError:
        return None
    return resolved if resolved.is_dir() else None


def library_missing() -> bool:
    """A library folder is set, but it is not there: its disk is most likely not mounted."""
    return bool(os.getenv("OMAKASE_LIBRARY_ROOT", "").strip()) and library_root() is None


def import_root() -> Path | None:
    """Return the configured local download/import root if present on disk."""
    raw = os.getenv("OMAKASE_IMPORT_ROOT", "").strip()
    if not raw:
        return None
    root = Path(raw)
    try:
        resolved = root.resolve(strict=True)
    except OSError:
        return None
    return resolved if resolved.is_dir() else None


def invalidate_cache() -> None:
    _INDEX_CACHE["expires"] = 0.0
    _INDEX_CACHE["entries"] = ()
    _INDEX_CACHE["by_uri"] = {}
    _ANIME_LIBRARY.clear()


def _clean_title_tokens(folder_name: str) -> tuple[tuple[str, ...], int | None]:
    year_match = re.search(r"\((\d{4})\)", folder_name)
    year = int(year_match[1]) if year_match else None
    cleaned = _TITLE_CLEAN_RE.sub(" ", folder_name).strip()
    return title_matching.name_tokens(cleaned), year


def _extract_season_episode(path: Path, category: str) -> tuple[int | None, int | None]:
    name = path.stem
    if match := _TV_EP_RE.search(name):
        return int(match[1]), int(match[2])
    if match := _ALT_EP_RE.search(name):
        return int(match[1]), int(match[2])
    season: int | None = None
    for part in path.parts[:-1]:
        if season_match := _SEASON_DIR_RE.search(part):
            season = int(season_match[1])
    if category in {"anime", "anime-movies"}:
        ep = parse_anime_episode(path.name)
        return (season or 1) if ep is not None else None, ep
    return season, None


def safe_local_media_path(path: str | Path, *, allow_import: bool = False) -> Path | None:
    """Validate that ``path`` resolves to a regular media file inside configured roots."""
    roots = [r for r in (library_root(), import_root() if allow_import else None) if r is not None]
    if not roots:
        return None
    candidate = Path(path)
    try:
        if candidate.is_symlink():
            return None
        resolved = candidate.resolve(strict=True)
    except OSError:
        return None
    if resolved.suffix.lower() not in MEDIA_SUFFIXES or not resolved.is_file():
        return None
    for root in roots:
        if resolved.is_relative_to(root):
            return resolved
    return None


def local_uri_for_relpath(relpath: str) -> str:
    hashed = hashlib.sha256(relpath.encode("utf-8")).hexdigest()
    return f"{_LOCAL_URI_PREFIX}{hashed}"


def _play_identity(relpath: str) -> str:
    return hashlib.sha256(f"local:{relpath}".encode()).hexdigest()


def player_versions(relpath: str, version: str) -> tuple[str, str]:
    """What players record for a file here: the web its version, the apps a digest of it."""
    return version, digest([_play_identity(relpath), version])


def _scan_library() -> tuple[LocalMediaFile, ...]:
    root = library_root()
    if root is None:
        return ()
    now = time.monotonic()
    if (
        _INDEX_CACHE["root"] == str(root)
        and isinstance(_INDEX_CACHE["expires"], float)
        and _INDEX_CACHE["expires"] > now
    ):
        return _INDEX_CACHE["entries"]  # type: ignore[return-value]

    found: list[LocalMediaFile] = []
    for category in ("movies", "tv", "anime", "anime-movies"):
        cat_dir = root / category
        if not cat_dir.is_dir():
            continue
        try:
            for item in cat_dir.rglob("*"):
                if item.is_symlink() or item.suffix.lower() not in MEDIA_SUFFIXES:
                    continue
                try:
                    resolved = item.resolve(strict=True)
                    if not resolved.is_file() or not resolved.is_relative_to(cat_dir):
                        continue
                    stat = resolved.stat()
                except OSError:
                    continue
                if stat.st_size <= 0:
                    continue
                rel = resolved.relative_to(root).as_posix()
                rel_parts = resolved.relative_to(cat_dir).parts
                folder = rel_parts[0] if len(rel_parts) > 1 else resolved.stem
                imdb_match = _IMDB_TAG.search(folder) or _IMDB_TAG.search(resolved.stem)
                tmdb_match = _TMDB_TAG.search(folder) or _TMDB_TAG.search(resolved.stem)
                anilist_match = _ANILIST_TAG.search(folder) or _ANILIST_TAG.search(resolved.stem)
                title_tokens, year = _clean_title_tokens(folder)
                season, episode = _extract_season_episode(resolved.relative_to(cat_dir), category)
                version = hashlib.sha256(
                    f"{rel}:{stat.st_size}:{stat.st_mtime_ns}".encode()
                ).hexdigest()
                found.append(
                    LocalMediaFile(
                        uri=local_uri_for_relpath(rel),
                        path=resolved,
                        relpath=rel,
                        category=category,
                        size=stat.st_size,
                        mtime_ns=stat.st_mtime_ns,
                        version=version,
                        imdb_id=imdb_match[1].lower() if imdb_match else None,
                        tmdb_id=int(tmdb_match[1]) if tmdb_match else None,
                        anilist_id=int(anilist_match[1]) if anilist_match else None,
                        title_tokens=title_tokens,
                        year=year,
                        season=season,
                        episode=episode,
                    )
                )
        except OSError:
            continue

    entries = tuple(sorted(found, key=lambda entry: entry.relpath))
    _INDEX_CACHE["root"] = str(root)
    # Counted from the end, so a slow disk is not read again at once.
    _INDEX_CACHE["expires"] = time.monotonic() + _SCAN_TTL
    _INDEX_CACHE["entries"] = entries
    _INDEX_CACHE["by_uri"] = {entry.uri: entry for entry in entries}
    return entries


def resolve_local_uri(uri: str) -> Path | None:
    """Resolve a ``local://v1/<sha256>`` URI strictly against ``OMAKASE_LIBRARY_ROOT``."""
    if not isinstance(uri, str) or not _URI_RE.fullmatch(uri):
        return None
    if not _scan_library():
        return None
    by_uri = _INDEX_CACHE.get("by_uri")
    entry = by_uri.get(uri) if isinstance(by_uri, dict) else None
    if entry is None:
        return None
    return safe_local_media_path(entry.path)


def is_local_uri(uri: str) -> bool:
    return isinstance(uri, str) and bool(_URI_RE.fullmatch(uri))


def read_local_range(path: Path, start: int, end_inclusive: int) -> bytes:
    if start < 0 or end_inclusive < start:
        return b""
    want = end_inclusive - start + 1
    with path.open("rb") as handle:
        handle.seek(start)
        return handle.read(want)


def probe_local_duration(path: Path, *, default: float = 1440.0) -> float:
    """Return the length ffprobe reports, or ``default``. A failure is tried again."""
    try:
        stat = path.stat()
    except OSError:
        return default
    cache_key = (str(path), stat.st_size, stat.st_mtime_ns)
    if cache_key in _PROBE_CACHE:
        _PROBE_CACHE.move_to_end(cache_key)
        return _PROBE_CACHE[cache_key]
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=6,
            check=False,
        )
        duration = float((proc.stdout or "").strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return default
    if not 1.0 <= duration <= 43_200.0:
        return default
    _PROBE_CACHE[cache_key] = duration
    _PROBE_CACHE.move_to_end(cache_key)
    while len(_PROBE_CACHE) > _PROBE_CACHE_MAX:
        _PROBE_CACHE.popitem(last=False)
    return duration


async def probe_local_duration_async(path: Path, *, default: float = 1440.0) -> float:
    return await asyncio.to_thread(probe_local_duration, path, default=default)


async def resolve_local_title_async(db, scope, domain: str, key: str, season: int, episode: int):
    return await asyncio.to_thread(resolve_local_title, db, scope, domain, key, season, episode)


def _match_movie_entries(
    entries: tuple[LocalMediaFile, ...],
    *,
    imdb_id: str,
    tmdb_id: int | None,
    title: str,
    year: int | None,
    rivals: Callable[[], list],
) -> tuple[list[LocalMediaFile], list[LocalMediaFile]]:
    """Return this movie's files and the same-named ones nobody can tell apart."""
    imdb_clean = imdb_id.casefold()
    movies = [e for e in entries if e.category == "movies"]
    by_tag = [e for e in movies if e.imdb_id and e.imdb_id == imdb_clean]
    if by_tag:
        return by_tag, []
    if tmdb_id is not None:
        by_tmdb = [e for e in movies if e.tmdb_id == tmdb_id]
        if by_tmdb:
            return by_tmdb, []
    names = title_matching.title_names(title)
    return title_matching.split_by_name(
        movies,
        titles=(title,),
        year=title_matching.whole_year(year),
        rival_years=lambda: [y for key, other, y in rivals() if key != imdb_id and other & names],
        ours=lambda e: False,
        theirs=lambda e: (
            (e.imdb_id is not None and e.imdb_id != imdb_clean)
            or (tmdb_id is not None and e.tmdb_id is not None and e.tmdb_id != tmdb_id)
        ),
        tolerance=0,
    )


def _match_tv_entries(
    entries: tuple[LocalMediaFile, ...],
    *,
    tmdb_id: int,
    imdb_id: str | None,
    title: str,
    original_title: str | None = None,
    year: int | None = None,
    rivals: Callable[[], list],
) -> tuple[list[LocalMediaFile], list[LocalMediaFile]]:
    """Return this show's files and the same-named ones nobody can tell apart."""
    shows = [e for e in entries if e.category == "tv"]
    by_tmdb = [e for e in shows if e.tmdb_id == tmdb_id]
    if by_tmdb:
        return by_tmdb, []
    imdb_clean = imdb_id.casefold() if imdb_id else None
    if imdb_clean:
        by_imdb = [e for e in shows if e.imdb_id == imdb_clean]
        if by_imdb:
            return by_imdb, []
    names = title_matching.title_names(title, original_title)
    return title_matching.split_by_name(
        shows,
        titles=(title, original_title),
        year=title_matching.whole_year(year),
        rival_years=lambda: [y for key, other, y in rivals() if key != tmdb_id and other & names],
        ours=lambda e: False,
        theirs=lambda e: (
            (e.tmdb_id is not None and e.tmdb_id != tmdb_id)
            or (imdb_clean is not None and e.imdb_id is not None and e.imdb_id != imdb_clean)
        ),
        tolerance=1,
    )


def _path_key(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _stored_claims(db) -> dict[str, set[int]]:
    """Map every exact local path a monitor recorded to the AniList ids that recorded it."""
    root = library_root()
    rows = db.execute(
        """SELECT m.anilist_id, a.storage_locator, p.file_locator
           FROM media_assets a
           JOIN media_monitors m ON m.id = a.monitor_id
           LEFT JOIN media_file_probes p ON p.asset_id = a.id
           WHERE a.storage_backend = 'local'
             AND (a.storage_locator <> '' OR p.file_locator <> '')"""
    ).fetchall()
    claims: dict[str, set[int]] = {}
    for row in rows:
        for locator in (row["file_locator"], row["storage_locator"]):
            if locator and root is not None:
                claims.setdefault(_path_key(root / locator), set()).add(int(row["anilist_id"]))
    return claims


@dataclass(frozen=True, slots=True)
class _AnimeLibrary:
    """What matching any anime needs, worked out once for one scan and one set of claims."""

    owners: dict[str, set[int]]  # relative path to the AniList ids that recorded it
    claimed: dict[int, list[LocalMediaFile]]
    tagged: dict[int, list[LocalMediaFile]]
    named: dict[tuple[str, ...], list[LocalMediaFile]]
    folders: dict[str, list[LocalMediaFile]]
    folder_owners: dict[str, set[int]]
    rivals: Callable[[], list]


_ANIME_LIBRARY: dict[str, tuple] = {}


def _anime_library(db, entries: tuple[LocalMediaFile, ...]) -> _AnimeLibrary:
    # A library page asks once per show. total_changes covers this connection's writes
    # and data_version everyone else's.
    state = (db.total_changes, db.execute("PRAGMA data_version").fetchone()[0], db.in_transaction)
    last = _ANIME_LIBRARY.get("last")
    if last and last[0] is db and last[1] is entries and last[2] == state:
        return last[3]
    claims = _stored_claims(db)
    library = _AnimeLibrary({}, {}, {}, {}, {}, {}, cache(partial(title_matching.anime_rivals, db)))
    for entry in entries:
        folder = title_matching.top_folder(entry)
        library.folders.setdefault(folder, []).append(entry)
        library.named.setdefault(entry.title_tokens, []).append(entry)
        if entry.anilist_id is not None:
            library.tagged.setdefault(entry.anilist_id, []).append(entry)
        if owners := claims.get(_path_key(entry.path)):
            library.owners[entry.relpath] = owners
            library.folder_owners.setdefault(folder, set()).update(owners)
            for anilist_id in owners:
                library.claimed.setdefault(anilist_id, []).append(entry)
    _ANIME_LIBRARY["last"] = (db, entries, state, library)
    return library


class _FileSays(NamedTuple):
    fits: bool  # its folders and its name say only this title
    season_folder: int | None
    seasons: frozenset[int]  # every season it names anywhere
    other_folder: bool  # it lies in a folder for specials, a part, another title
    without_season: bool  # it is called "Show", the title "Show Season 2"
    last_episode: int
    signs: frozenset[str]  # the "!!" of "Show!!", wherever a name has such signs
    own_signs: bool  # its own name has them, not only its folder


def _what_it_says(
    entry: LocalMediaFile,
    names: frozenset,
    years: frozenset[int],
    *,
    series: bool,
    base: frozenset = frozenset(),
) -> _FileSays:
    """Read a file's own name and the folders between it and the title's folder.

    A movie's "- 02" is another movie, not an episode.
    """
    folders = [
        file_names.read_name(folder, names, years, base)
        for folder in entry.relpath.split("/")[2:-1]
    ]
    stem = entry.path.stem
    readings = list(folders)
    last_episode = entry.episode or 0
    seasons: set[int] = set()
    if series and entry.episode:
        if match := _TV_EP_RE.search(stem) or _ALT_EP_RE.search(stem):
            seasons.add(int(match[1]))
            number_end = match.end(2)
        else:  # found outside the brackets, as parse_anime_episode does
            hidden = re.sub(r"\[[^\]]*\]|\([^)]*\)", lambda m: " " * len(m[0]), stem)
            match = _ANIME_EP_RE.search(hidden)
            number_end = match.end(1) if match else len(stem)
        if match:
            after, last_episode = file_names.read_after_number(stem[number_end:], entry.episode)
            readings.append(after)
            stem = stem[: match.start()]
    own = file_names.read_name(stem, names, years, base)
    readings.append(own)
    in_folders = [season for folder in folders for season in sorted(folder.seasons)]
    return _FileSays(
        fits=all(reading.fits for reading in readings),
        season_folder=in_folders[-1] if in_folders else None,
        seasons=frozenset(seasons).union(*(reading.seasons for reading in readings)),
        other_folder=any(not folder.fits or folder.something_else for folder in folders),
        without_season=own.without_season,
        last_episode=last_episode,
        signs=frozenset(file_names.signs(part) for part in (*entry.relpath.split("/")[1:-1], stem))
        - {""},
        own_signs=bool(file_names.signs(stem)),
    )


def _omakase_put_it_there(db, monitor, entry: LocalMediaFile, season: int | None) -> bool:
    """Is this exact file in the title's own receipt, in the season folder made for it?

    A file of another size took its place, and a receipt of a deleted title is history.
    AniList can count a title's season differently later, and the folder keeps its number.
    """
    return (
        db.execute(
            """SELECT 1 FROM package_receipt_files f
               JOIN package_receipts r ON r.id = f.receipt_id
               WHERE r.user_id = ? AND r.monitor_id = ? AND r.season_number = ?
                 AND f.relative_path = ? AND f.bytes = ? AND r.status <> 'deleted'""",
            (monitor["user_id"], monitor["id"], season, entry.relpath, entry.size),
        ).fetchone()
        is not None
    )


def _surely_this_anime(db, monitor, entry: LocalMediaFile, *, namesakes: frozenset[str]) -> bool:
    """May this file be deleted with this entry, going by its tag or its names alone?

    A tag settles it, unless the file lies in a folder for something else. Without one,
    every name has to say this title and its season and nothing else. It looks at one file
    at a time: if it depended on what else is there, deleting season 1 twice would take
    season 2. ``namesakes`` holds the signs of each other anime with the same words.
    """
    anilist_id = int(monitor["anilist_id"])
    title = str(monitor["title"] or "")
    is_movie = str(monitor["format"] or "").upper() == "MOVIE"
    if tag := _ANILIST_TAG.search(entry.path.stem):
        return int(tag[1]) == anilist_id
    try:
        others = [name for name in json.loads(monitor["search_titles_json"]) if name]
    except (TypeError, ValueError):
        others = []
    release = title_matching.release_year(db, anilist_id, title)
    says = _what_it_says(
        entry,
        title_matching.title_names(title, *others),
        frozenset(year for year in (release, entry.year) if year),
        series=not is_movie,
        base=title_matching.names_without_season(title),
    )
    counted = monitor["season_number"] or 1
    named = title_matching.season_of(title)
    if entry.anilist_id == anilist_id:
        if is_movie:
            return True
        # In Omakase's own season folder, whatever the release calls the file.
        seasons = says.seasons if says.season_folder is None else {says.season_folder}
        return (
            seasons <= {counted, named}
            and not says.other_folder
            and bool(entry.episode or monitor["expected_episodes"] == 1 or says.fits)
        ) or _omakase_put_it_there(db, monitor, entry, says.season_folder)
    # "Tiny! 2nd Season" as another name of "Tiny!!" does not make a plain "Tiny!" fit.
    words = title_matching.name_tokens(title)
    spelled = {file_names.signs(title)} | {
        file_names.signs(name)
        for name in others
        if says.seasons
        or len(tokens := title_matching.name_tokens(name)) <= len(words)
        or tokens[: len(words)] != words
    }
    if not says.fits or says.signs - spelled:
        return False
    if is_movie:
        return entry.category == "anime-movies" and not says.seasons
    told_apart = says.seasons or named
    # "Show!" and its second season "Show!!" are both "Show" once a release drops the signs.
    if counted > 1 and not told_apart and not says.own_signs:
        return False
    if told_apart or says.signs:  # then only an anime with the very same name is in doubt
        namesakes &= {file_names.signs(title)}
    if namesakes and (not release or entry.year != release):
        return False
    last = monitor["expected_episodes"] or monitor["aired_episodes"] or 0
    return (
        bool(entry.episode)
        and (says.seasons or ({1} if says.without_season else set())) <= {named or counted}
        and not (last and says.last_episode > last)
    )


def _match_anime_entries(
    db,
    entries: tuple[LocalMediaFile, ...],
    monitor: dict | object,
    *,
    deleting: bool = False,
) -> tuple[dict[int, LocalMediaFile], list[LocalMediaFile], list[LocalMediaFile]]:
    """Return this entry's episodes, the files nobody can tell apart, and all its files.

    A recorded exact path or an {anilist-N} tag settles it. A folder found only by
    name has to agree on the year too when another entry goes by that name.
    ``deleting`` is stricter: a file that may be another title's or season's is unclear.
    The third list also holds second copies of an episode, which only a removal needs.
    """
    anilist_id = int(monitor["anilist_id"])
    is_movie = str(monitor["format"] or "").upper() == "MOVIE"
    title = str(monitor["title"] or "")
    names = title_matching.title_names(title)
    library = _anime_library(db, entries)

    def owners(entry: LocalMediaFile) -> set[int]:
        return library.owners.get(entry.relpath, set())

    # Only files that go by one of this title's names, or carry its tag, can be matched.
    found = {e.relpath: e for name in names for e in library.named.get(name, ())}
    found.update((e.relpath, e) for e in library.tagged.get(anilist_id, ()))
    categories = ("anime-movies", "anime") if is_movie else ("anime",)
    pool = [found[path] for path in sorted(found) if found[path].category in categories]
    recorded = library.claimed.get(anilist_id, [])
    stored = [e for e in recorded if owners(e) == {anilist_id}]
    # Claimed by two entries, so it is nobody's to delete or to pick.
    disputed = {e.relpath: e for e in recorded if owners(e) - {anilist_id}}
    disputed.update(
        (e.relpath, e) for e in pool if e.anilist_id == anilist_id and owners(e) - {anilist_id}
    )

    def folder_owners(entry: LocalMediaFile) -> set[int]:
        return library.folder_owners.get(title_matching.top_folder(entry), set())

    # A folder with recorded files of one entry only is that entry's folder.
    def settled(entry: LocalMediaFile) -> bool:
        return (
            entry.anilist_id == anilist_id
            or anilist_id in owners(entry)
            or (entry.anilist_id is None and folder_owners(entry) == {anilist_id})
        )

    # A numbered file in the anime folder is a series episode, not this movie.
    def fits(entry: LocalMediaFile) -> bool:
        return not (is_movie and entry.category == "anime" and entry.episode is not None)

    sure = [
        e
        for e in pool
        if not owners(e) - {anilist_id}
        and (e.anilist_id == anilist_id or (fits(e) and settled(e)))
        and (e.anilist_id == anilist_id or e.title_tokens in names)
    ]

    wrong_kind = "TV" if is_movie else "MOVIE"
    named, unclear = title_matching.split_by_name(
        [e for e in pool if fits(e)],
        titles=(title,),
        year=title_matching.release_year(db, anilist_id, title),
        rival_years=lambda: [
            r.year
            for r in library.rivals()
            if r.anilist_id != anilist_id and r.format != wrong_kind and r.names & names
        ],
        ours=settled,
        theirs=lambda e: (
            (e.anilist_id is not None and e.anilist_id != anilist_id)
            or bool(owners(e) and anilist_id not in owners(e))
            or (
                e.anilist_id is None
                and bool(folder_owners(e))
                and anilist_id not in folder_owners(e)
            )
        ),
        tolerance=1,
    )
    season = monitor["season_number"] or 1
    if not is_movie and (named or unclear):
        # "Show Season 2" is its own entry, so that season in the "Show" folder is not ours.
        taken = {
            r.season[1]
            for r in library.rivals()
            if r.anilist_id != anilist_id
            and r.season
            and r.season[0] in names
            and r.season[1] != season
        }
        named = [e for e in named if e.season not in taken]
        unclear = [e for e in unclear if e.season not in taken]

    doubtful: dict[str, LocalMediaFile] = {}
    if deleting:
        namesakes = frozenset(
            file_names.signs(r.title)
            for r in library.rivals()
            if r.anilist_id != anilist_id and r.format != wrong_kind and r.names & names
        )
        doubtful = {
            e.relpath: e
            for e in (*sure, *named)
            if owners(e) != {anilist_id}
            and not _surely_this_anime(db, monitor, e, namesakes=namesakes)
        }

    episodes: dict[int, LocalMediaFile] = {}
    files: dict[str, LocalMediaFile] = {}
    for entry in stored:
        episodes.setdefault(0 if is_movie else (entry.episode or 1), entry)
        files[entry.relpath] = entry
    for entry in (*sure, *named):
        if entry.relpath in doubtful:
            continue
        files.setdefault(entry.relpath, entry)
        if is_movie or entry.episode:
            episodes.setdefault(0 if is_movie else entry.episode, entry)
    left = {e.relpath: e for e in (*unclear, *disputed.values(), *doubtful.values())}
    return episodes, list(left.values()), list(files.values())


def local_movie_ids(db, user_id: int) -> set[str]:
    entries = _scan_library()
    if not entries:
        return set()
    rows = db.execute(
        "SELECT imdb_id, tmdb_id, title, year FROM movie_catalog WHERE user_id=?",
        (user_id,),
    ).fetchall()
    rivals = cache(partial(title_matching.movie_rivals, db))
    ready: set[str] = set()
    for row in rows:
        matched, _ = _match_movie_entries(
            entries,
            imdb_id=row["imdb_id"],
            tmdb_id=row["tmdb_id"],
            title=row["title"],
            year=row["year"],
            rivals=rivals,
        )
        if matched:
            ready.add(str(row["imdb_id"]))
    return ready


def _movie_matches(
    db, user_id: int, imdb_id: str
) -> tuple[list[LocalMediaFile], list[LocalMediaFile]]:
    row = db.execute(
        "SELECT imdb_id, tmdb_id, title, year FROM movie_catalog WHERE user_id=? AND imdb_id=?",
        (user_id, imdb_id),
    ).fetchone()
    if row is None:
        return [], []
    return _match_movie_entries(
        _scan_library(),
        imdb_id=row["imdb_id"],
        tmdb_id=row["tmdb_id"],
        title=row["title"],
        year=row["year"],
        rivals=cache(partial(title_matching.movie_rivals, db)),
    )


def local_movie_files(db, user_id: int, imdb_id: str) -> list[LocalMediaFile]:
    return _movie_matches(db, user_id, imdb_id)[0]


def _hold_back_guesses(
    db, domain: str, titles: tuple[object, ...], files: list, unclear: list, year: object = None
) -> tuple[list[LocalMediaFile], list[LocalMediaFile]]:
    """For deleting, a folder with no year and no id is only a guess between namesakes.

    Such a folder can also hold several movies, so there each file has to name this one.
    """
    names = title_matching.title_names(*titles)
    years = frozenset({known} if (known := title_matching.whole_year(year)) else ())
    shared = cache(partial(title_matching.several_share_a_name, db, domain, names))

    def guess(entry: LocalMediaFile) -> bool:
        if entry.year or entry.imdb_id or entry.tmdb_id:
            return False
        if shared():
            return True
        says = _what_it_says(entry, names, years, series=False)
        return domain == "movie" and (not says.fits or bool(says.seasons))

    held = {f.relpath for f in files if guess(f)}
    return (
        [f for f in files if f.relpath not in held],
        [*unclear, *(f for f in files if f.relpath in held)],
    )


def local_movie_deletion(
    db, user_id: int, imdb_id: str
) -> tuple[list[LocalMediaFile], list[LocalMediaFile]]:
    """The files deleting this movie would remove, and the unclear ones that stay."""
    files, unclear = _movie_matches(db, user_id, imdb_id)
    row = db.execute(
        "SELECT title, original_title, year FROM movie_catalog WHERE user_id=? AND imdb_id=?",
        (user_id, imdb_id),
    ).fetchone()
    if row is None:
        return files, unclear
    return _hold_back_guesses(
        db, "movie", (row["title"], row["original_title"]), files, unclear, row["year"]
    )


def local_movie_unclear(db, user_id: int, imdb_id: str) -> list[LocalMediaFile]:
    """Files that may be this movie or another of the same name."""
    return local_movie_deletion(db, user_id, imdb_id)[1]


def local_tv_ids(db, user_id: int) -> set[int]:
    entries = _scan_library()
    if not entries:
        return set()
    rows = db.execute("SELECT tmdb_id, metadata_json FROM tv_catalog WHERE user_id=?", (user_id,))
    rivals = cache(partial(title_matching.tv_rivals, db))
    ready: set[int] = set()
    for row in rows.fetchall():
        try:
            meta = json.loads(row["metadata_json"])
        except (TypeError, ValueError):
            continue
        matched, _ = _match_tv_entries(
            entries,
            tmdb_id=int(row["tmdb_id"]),
            imdb_id=meta.get("imdb_id"),
            title=str(meta.get("title") or ""),
            original_title=meta.get("original_title"),
            year=meta.get("year"),
            rivals=rivals,
        )
        if matched:
            ready.add(int(row["tmdb_id"]))
    return ready


def _tv_matches(
    db, user_id: int, tmdb_id: int
) -> tuple[list[LocalMediaFile], list[LocalMediaFile]]:
    row = db.execute(
        "SELECT metadata_json FROM tv_catalog WHERE user_id=? AND tmdb_id=?",
        (user_id, tmdb_id),
    ).fetchone()
    if row is None:
        return [], []
    try:
        meta = json.loads(row["metadata_json"])
    except (TypeError, ValueError):
        return [], []
    return _match_tv_entries(
        _scan_library(),
        tmdb_id=tmdb_id,
        imdb_id=meta.get("imdb_id"),
        title=str(meta.get("title") or ""),
        original_title=meta.get("original_title"),
        year=meta.get("year"),
        rivals=cache(partial(title_matching.tv_rivals, db)),
    )


def local_tv_files(db, user_id: int, tmdb_id: int) -> list[LocalMediaFile]:
    return _tv_matches(db, user_id, tmdb_id)[0]


def local_tv_deletion(
    db, user_id: int, tmdb_id: int
) -> tuple[list[LocalMediaFile], list[LocalMediaFile]]:
    """The files deleting this show would remove, and the unclear ones that stay."""
    files, unclear = _tv_matches(db, user_id, tmdb_id)
    row = db.execute(
        """SELECT json_extract(metadata_json, '$.title'),
                  json_extract(metadata_json, '$.original_title')
           FROM tv_catalog WHERE user_id=? AND tmdb_id=? AND json_valid(metadata_json)""",
        (user_id, tmdb_id),
    ).fetchone()
    return _hold_back_guesses(db, "tv", tuple(row) if row else (), files, unclear)


def local_tv_unclear(db, user_id: int, tmdb_id: int) -> list[LocalMediaFile]:
    """Files that may be this show or another of the same name."""
    return local_tv_deletion(db, user_id, tmdb_id)[1]


def local_tv_episode_ids(db, user_id: int, tmdb_id: int) -> set[tuple[int, int]]:
    return {
        (entry.season, entry.episode)
        for entry in local_tv_files(db, user_id, tmdb_id)
        if entry.season is not None and entry.episode is not None
    }


def _anime_matches(
    db, user_id: int, monitor_id: int, *, deleting: bool = False
) -> tuple[dict[int, LocalMediaFile], list[LocalMediaFile], list[LocalMediaFile]]:
    monitor = db.execute(
        "SELECT * FROM media_monitors WHERE user_id=? AND id=?",
        (user_id, monitor_id),
    ).fetchone()
    if monitor is None:
        return {}, [], []
    entries = _scan_library()
    if not entries:
        return {}, [], []
    return _match_anime_entries(db, entries, monitor, deleting=deleting)


def local_anime_episodes(db, user_id: int, monitor_id: int) -> dict[int, LocalMediaFile]:
    return _anime_matches(db, user_id, monitor_id)[0]


def local_anime_deletion(
    db, user_id: int, monitor_id: int
) -> tuple[list[LocalMediaFile], list[LocalMediaFile]]:
    """The files deleting this anime would remove, and the unclear ones that stay."""
    _, unclear, files = _anime_matches(db, user_id, monitor_id, deleting=True)
    return files, unclear


def local_anime_unclear(db, user_id: int, monitor_id: int) -> list[LocalMediaFile]:
    """Files that may be this anime, but not surely enough to delete them."""
    return local_anime_deletion(db, user_id, monitor_id)[1]


def resolve_local_title(
    db, scope, domain: str, key: str, season: int, episode: int
) -> tuple[CloudSource, LocalMediaFile] | None:
    """Resolve an Anime, Movie, or TV episode on local storage into a playable source."""
    user_id = scope.viewer_id
    selected: LocalMediaFile | None = None
    title = ""
    if domain == "anime":
        monitor = db.execute(
            "SELECT * FROM media_monitors WHERE user_id=? AND id=?", (user_id, key)
        ).fetchone()
        if monitor is None:
            return None
        title = str(monitor["title"])
        ep_map = local_anime_episodes(db, user_id, int(key))
        selected = ep_map.get(episode)
    elif domain == "movie":
        row = db.execute(
            "SELECT title FROM movie_catalog WHERE user_id=? AND imdb_id=?", (user_id, key)
        ).fetchone()
        title = str(row["title"]) if row else key
        files = local_movie_files(db, user_id, key)
        selected = files[0] if files else None
    elif domain == "tv":
        row = db.execute(
            "SELECT metadata_json FROM tv_catalog WHERE user_id=? AND tmdb_id=?",
            (user_id, int(key)),
        ).fetchone()
        if row:
            meta = json.loads(row["metadata_json"])
            title = str(meta.get("title") or key)
        files = [
            f
            for f in local_tv_files(db, user_id, int(key))
            if f.season == season and f.episode == episode
        ]
        selected = files[0] if files else None

    if selected is None:
        return None
    # An invented short length would mark a film watched early and refuse later positions.
    duration = probe_local_duration(selected.path, default=_UNKNOWN_DURATION)
    identity = _play_identity(selected.relpath)
    return (
        CloudSource(
            title=title[:120],
            identity=identity,
            media_version=selected.version,
            duration=duration,
            account=LOCAL_ACCOUNT,
            playlist="",
            direct=selected.uri,
            size=selected.size,
        ),
        selected,
    )


def delete_local_title_files(paths: Iterable[Path]) -> tuple[list[str], list[str]]:
    """Unlink local library files strictly inside ``library_root()`` and prune empty folders."""
    root = library_root()
    if root is None:
        return [], ["Local library root is not configured."]
    protected = {root, *(root / sub for sub in ("movies", "tv", "anime", "anime-movies"))}
    deleted: list[str] = []
    errors: list[str] = []
    candidate_dirs: set[Path] = set()
    for raw in paths:
        safe = safe_local_media_path(raw)
        if safe is None:
            continue
        try:
            rel = safe.relative_to(root).as_posix()
            safe.unlink()
            deleted.append(rel)
            parent = safe.parent
            while parent not in protected and parent.is_relative_to(root):
                candidate_dirs.add(parent)
                parent = parent.parent
        except OSError as exc:
            errors.append(f"Failed deleting {raw.name}: {exc}")
    for directory in sorted(candidate_dirs, key=lambda p: len(p.parts), reverse=True):
        if directory in protected:
            continue
        try:
            if directory.exists() and not any(directory.iterdir()):
                directory.rmdir()
        except OSError:
            pass
    if deleted:
        invalidate_cache()
    return deleted, errors


def build_receipt_files(files: Iterable[LocalMediaFile]) -> list[dict[str, object]]:
    return [
        {
            "season_number": f.season,
            "episode_number": f.episode,
            "relative_path": f.relpath,
            "filename": f.path.name,
            "bytes": f.size,
            "sha256": f.version,
        }
        for f in files
    ]


def collect_db_torrent_sources(db, user_id: int, *, domain: str, canonical_id: str) -> list[dict]:
    """Gather any recorded torrent hashes / folders from Omakase SQLite tables."""
    sources: list[dict] = []
    if domain in {"anime", "anime_movie"}:
        rows = db.execute(
            """SELECT a.torrent_hash, a.source_title, a.quality, a.rd_torrent_id,
                      a.provider_asset_id, a.usable_coverage_json, p.kind AS provider_kind
               FROM media_assets a
               JOIN media_monitors m ON m.id = a.monitor_id
               LEFT JOIN media_providers p ON p.id = a.provider_id
               WHERE m.user_id=? AND m.id=?""",
            (user_id, canonical_id),
        ).fetchall()
        for row in rows:
            btih = normalize_btih(row["torrent_hash"]) or ""
            sources.append(
                {
                    "btih": btih,
                    "torrent_name": row["source_title"] or "",
                    "resolution": row["quality"] or "",
                    "provider_kind": row["provider_kind"] or "realdebrid",
                    "provider_item_id": row["provider_asset_id"] or row["rd_torrent_id"] or "",
                    "episodes": json.loads(row["usable_coverage_json"] or "[]"),
                }
            )
    elif domain == "movie":
        rows = db.execute(
            """SELECT release_title, indexer, size_bytes
               FROM request_candidates
               WHERE user_id=? AND kind='movie' AND title_id=? AND accepted=1
               ORDER BY observed_at DESC LIMIT 8""",
            (user_id, canonical_id),
        ).fetchall()
        for row in rows:
            sources.append(
                {
                    "torrent_name": row["release_title"] or "",
                    "indexer": row["indexer"] or "",
                    "bytes": int(row["size_bytes"] or 0),
                }
            )
    elif domain == "tv":
        rows = db.execute(
            """SELECT release_title, indexer, size_bytes
               FROM request_candidates
               WHERE user_id=? AND kind='tv' AND title_id=? AND accepted=1
               ORDER BY observed_at DESC LIMIT 16""",
            (user_id, canonical_id),
        ).fetchall()
        for row in rows:
            sources.append(
                {
                    "torrent_name": row["release_title"] or "",
                    "indexer": row["indexer"] or "",
                    "bytes": int(row["size_bytes"] or 0),
                }
            )
    return sources


def format_bytes(size_bytes: int | float) -> str:
    """Format a byte count using compact binary-friendly units."""
    value = max(0.0, float(size_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}" if unit == "TB" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.2f} TB"


def library_storage_summary() -> dict[str, object]:
    """Return local library path, disk usage stats, and indexed file counts."""
    root = library_root()
    if root is None:
        return {
            "mounted": False,
            "library_path": os.getenv("OMAKASE_LIBRARY_ROOT", "").strip() or None,
            "import_path": os.getenv("OMAKASE_IMPORT_ROOT", "").strip() or None,
            "disk": None,
            "counts": {"anime": 0, "anime_movies": 0, "movies": 0, "tv": 0, "total_files": 0},
        }
    disk: dict[str, object] | None = None
    try:
        usage = shutil.disk_usage(root)
        percent = round((usage.used / usage.total) * 100, 1) if usage.total > 0 else 0.0
        free_percent = round((usage.free / usage.total) * 100, 1) if usage.total > 0 else 0.0
        disk = {
            "total_bytes": usage.total,
            "used_bytes": usage.used,
            "free_bytes": usage.free,
            "total_label": format_bytes(usage.total),
            "used_label": format_bytes(usage.used),
            "free_label": format_bytes(usage.free),
            "percent": percent,
            "free_percent": free_percent,
        }
    except OSError:
        disk = None

    counts = {"anime": 0, "anime_movies": 0, "movies": 0, "tv": 0, "total_files": 0}
    try:
        for entry in _scan_library():
            counts["total_files"] += 1
            if entry.category == "anime":
                counts["anime"] += 1
            elif entry.category == "anime-movies":
                counts["anime_movies"] += 1
            elif entry.category == "movies":
                counts["movies"] += 1
            elif entry.category == "tv":
                counts["tv"] += 1
    except OSError:
        pass
    return {
        "mounted": True,
        "library_path": str(root),
        "import_path": str(import_root())
        if import_root()
        else (os.getenv("OMAKASE_IMPORT_ROOT", "").strip() or None),
        "disk": disk,
        "counts": counts,
    }
