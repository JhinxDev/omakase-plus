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
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from omakase.plus.btih import normalize_btih
from omakase.plus.debrid_catalog import _tokens
from omakase.plus.debrid_library import CloudSource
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


def _clean_title_tokens(folder_name: str) -> tuple[tuple[str, ...], int | None]:
    year_match = re.search(r"\((\d{4})\)", folder_name)
    year = int(year_match[1]) if year_match else None
    cleaned = _TITLE_CLEAN_RE.sub(" ", folder_name).strip()
    return _tokens(cleaned), year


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
    digest = hashlib.sha256(relpath.encode("utf-8")).hexdigest()
    return f"{_LOCAL_URI_PREFIX}{digest}"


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
    _INDEX_CACHE["expires"] = now + _SCAN_TTL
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
    try:
        stat = path.stat()
    except OSError:
        return default
    cache_key = (str(path), stat.st_size, stat.st_mtime_ns)
    if cache_key in _PROBE_CACHE:
        _PROBE_CACHE.move_to_end(cache_key)
        return _PROBE_CACHE[cache_key]
    duration = default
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
        parsed = float((proc.stdout or "").strip())
        if 1.0 <= parsed <= 43_200.0:
            duration = parsed
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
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
) -> list[LocalMediaFile]:
    imdb_clean = imdb_id.casefold()
    by_tag = [
        e for e in entries if e.category == "movies" and e.imdb_id and e.imdb_id == imdb_clean
    ]
    if by_tag:
        return by_tag
    if tmdb_id is not None:
        by_tmdb = [e for e in entries if e.category == "movies" and e.tmdb_id == tmdb_id]
        if by_tmdb:
            return by_tmdb
    wanted = _tokens(title)
    if not wanted:
        return []
    matched = []
    for entry in entries:
        if entry.category != "movies":
            continue
        if entry.title_tokens == wanted and (
            year is None or entry.year is None or entry.year == year
        ):
            matched.append(entry)
    return matched


def _match_tv_entries(
    entries: tuple[LocalMediaFile, ...],
    *,
    tmdb_id: int,
    imdb_id: str | None,
    title: str,
    original_title: str | None = None,
    year: int | None = None,
) -> list[LocalMediaFile]:
    by_tmdb = [e for e in entries if e.category == "tv" and e.tmdb_id == tmdb_id]
    if by_tmdb:
        return by_tmdb
    if imdb_id:
        imdb_clean = imdb_id.casefold()
        by_imdb = [e for e in entries if e.category == "tv" and e.imdb_id == imdb_clean]
        if by_imdb:
            return by_imdb
    targets = {tok for tok in (_tokens(title), _tokens(original_title or "")) if tok}
    if not targets:
        return []
    return [
        entry
        for entry in entries
        if entry.category == "tv"
        and entry.title_tokens in targets
        and (year is None or entry.year is None or abs(entry.year - year) <= 1)
    ]


def _match_anime_entries(
    db,
    user_id: int,
    entries: tuple[LocalMediaFile, ...],
    monitor: dict | object,
) -> dict[int, LocalMediaFile]:
    monitor_id = int(monitor["id"])
    anilist_id = int(monitor["anilist_id"])
    is_movie = str(monitor["format"] or "").upper() == "MOVIE"
    aliases = [str(monitor["title"] or "")]
    try:
        rows = db.execute(
            "SELECT search_alias FROM monitor_aliases WHERE monitor_id=?", (monitor_id,)
        ).fetchall()
        aliases.extend(str(row[0]) for row in rows if row[0])
    except Exception:
        pass
    alias_tokens = {tok for name in aliases if (tok := _tokens(name))}

    # Direct DB local_import locators first.
    episodes: dict[int, LocalMediaFile] = {}
    asset_rows = db.execute(
        """SELECT a.storage_locator, p.file_locator
           FROM media_assets a
           LEFT JOIN media_file_probes p ON p.asset_id = a.id
           WHERE a.monitor_id=? AND a.storage_backend='local'
             AND (a.storage_locator <> '' OR p.file_locator <> '')""",
        (monitor_id,),
    ).fetchall()
    for row in asset_rows:
        for locator in (row["file_locator"], row["storage_locator"]):
            if not locator:
                continue
            safe = safe_local_media_path(locator)
            if safe is None:
                continue
            for entry in entries:
                if entry.path == safe:
                    ep_num = 0 if is_movie else (entry.episode or 1)
                    episodes.setdefault(int(ep_num), entry)

    categories = ("anime-movies", "anime") if is_movie else ("anime",)
    for entry in entries:
        if entry.category not in categories:
            continue
        matched = entry.anilist_id == anilist_id or (
            bool(alias_tokens) and entry.title_tokens in alias_tokens
        )
        if not matched:
            continue
        if is_movie:
            episodes.setdefault(0, entry)
        elif entry.episode is not None and entry.episode > 0:
            episodes.setdefault(entry.episode, entry)
    return episodes


def local_movie_ids(db, user_id: int) -> set[str]:
    entries = _scan_library()
    if not entries:
        return set()
    rows = db.execute(
        "SELECT imdb_id, tmdb_id, title, year FROM movie_catalog WHERE user_id=?",
        (user_id,),
    ).fetchall()
    ready: set[str] = set()
    for row in rows:
        if _match_movie_entries(
            entries,
            imdb_id=row["imdb_id"],
            tmdb_id=row["tmdb_id"],
            title=row["title"],
            year=row["year"],
        ):
            ready.add(str(row["imdb_id"]))
    return ready


def local_movie_files(db, user_id: int, imdb_id: str) -> list[LocalMediaFile]:
    row = db.execute(
        "SELECT imdb_id, tmdb_id, title, year FROM movie_catalog WHERE user_id=? AND imdb_id=?",
        (user_id, imdb_id),
    ).fetchone()
    if row is None:
        return []
    return _match_movie_entries(
        _scan_library(),
        imdb_id=row["imdb_id"],
        tmdb_id=row["tmdb_id"],
        title=row["title"],
        year=row["year"],
    )


def local_tv_ids(db, user_id: int) -> set[int]:
    entries = _scan_library()
    if not entries:
        return set()
    rows = db.execute("SELECT tmdb_id, metadata_json FROM tv_catalog WHERE user_id=?", (user_id,))
    ready: set[int] = set()
    for row in rows:
        try:
            meta = json.loads(row["metadata_json"])
        except (TypeError, ValueError):
            continue
        if _match_tv_entries(
            entries,
            tmdb_id=int(row["tmdb_id"]),
            imdb_id=meta.get("imdb_id"),
            title=str(meta.get("title") or ""),
            original_title=meta.get("original_title"),
            year=meta.get("year"),
        ):
            ready.add(int(row["tmdb_id"]))
    return ready


def local_tv_files(db, user_id: int, tmdb_id: int) -> list[LocalMediaFile]:
    row = db.execute(
        "SELECT metadata_json FROM tv_catalog WHERE user_id=? AND tmdb_id=?",
        (user_id, tmdb_id),
    ).fetchone()
    if row is None:
        return []
    try:
        meta = json.loads(row["metadata_json"])
    except (TypeError, ValueError):
        return []
    return _match_tv_entries(
        _scan_library(),
        tmdb_id=tmdb_id,
        imdb_id=meta.get("imdb_id"),
        title=str(meta.get("title") or ""),
        original_title=meta.get("original_title"),
        year=meta.get("year"),
    )


def local_tv_episode_ids(db, user_id: int, tmdb_id: int) -> set[tuple[int, int]]:
    return {
        (entry.season, entry.episode)
        for entry in local_tv_files(db, user_id, tmdb_id)
        if entry.season is not None and entry.episode is not None
    }


def local_anime_episodes(db, user_id: int, monitor_id: int) -> dict[int, LocalMediaFile]:
    monitor = db.execute(
        "SELECT * FROM media_monitors WHERE user_id=? AND id=?",
        (user_id, monitor_id),
    ).fetchone()
    if monitor is None:
        return {}
    entries = _scan_library()
    if not entries:
        return {}
    return _match_anime_entries(db, user_id, entries, monitor)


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
    duration = probe_local_duration(selected.path)
    identity = hashlib.sha256(f"local:{selected.relpath}".encode()).hexdigest()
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
