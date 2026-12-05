"""Owned episode stills with bounded, token-safe, lazy metadata/image reads."""

from __future__ import annotations

import asyncio
import hashlib
import io
import ipaddress
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

import httpx
from PIL import Image

from omakase.plus import local_library
from omakase.plus.artwork_delivery import optimized_artwork
from omakase.plus.connections import (
    _read,
    _saved_health,
    _spec,
    _values,
    private_connections_enabled,
)
from omakase.plus.local_list import local_removed
from omakase.plus.outbound import OutboundError, blocked_address, pin_destination
from omakase.plus.posters import PosterUnavailable, poster_cache_root
from omakase.plus.tv_service import episode_runtime, episode_still_url, plain

_METADATA_LIMIT = 512 * 1024
_IMAGE_LIMIT = 6 * 1024 * 1024
_CACHE_BYTES = 64 * 1024 * 1024
_LOCAL_CACHE_TTL = 30 * 86400
_CACHE = OrderedDict()
_INFLIGHT = {}
_SERIES_ROWS = OrderedDict()
_SERIES_INFLIGHT = {}
_ANIZIP_EPISODES: OrderedDict[int, tuple[float, dict[int, dict[str, object]]]] = OrderedDict()
_RESOLVE_GATES = {}
_LOCK = threading.Lock()


class EpisodeArtworkUnavailable(ValueError):
    """Constant public diagnostic; source locators and credentials stay private."""

    def __init__(self):
        super().__init__("Exact episode image unavailable")


def _require(condition):
    if not condition:
        raise EpisodeArtworkUnavailable()


def _json(value):
    try:
        parsed = json.loads(value)
    except (ValueError, TypeError, RecursionError):
        raise EpisodeArtworkUnavailable() from None
    _require(isinstance(parsed, dict))
    return parsed


@dataclass(frozen=True)
class EpisodeIdentity:
    user_id: int
    media_type: str
    media_id: int
    season: int
    episode: int
    event_id: int | None = None
    show_key: str | None = None
    canonical_title: str | None = field(default=None, repr=False)
    saved_still: str | None = field(default=None, repr=False)
    detail: bool = False
    monitor_id: int | None = None
    local_path: str | None = field(default=None, repr=False)
    local_version: str | None = field(default=None, repr=False)


def _local_frame_offset(duration: float, *, seed_key: str) -> float:
    digest = hashlib.sha256(seed_key.encode("utf-8")).digest()
    fraction = int.from_bytes(digest[:4], "big") / 0x100000000
    ratio = 0.22 + fraction * 0.26
    if duration >= 180.0:
        return min(max(60.0, duration * ratio), max(60.0, duration - 30.0))
    return max(2.0, duration * 0.35)


def _extract_local_frame(path_str: str, *, seed_key: str) -> bytes:
    safe = local_library.safe_local_media_path(path_str)
    _require(safe is not None)
    ffmpeg_bin = shutil.which("ffmpeg")
    _require(ffmpeg_bin is not None)
    duration = local_library.probe_local_duration(safe, default=1440.0)
    offset = _local_frame_offset(duration, seed_key=seed_key)
    for seek, vf in (
        (offset, "thumbnail=6,scale=640:-2:flags=fast_bilinear"),
        (max(1.0, duration * 0.30), "scale=640:-2:flags=fast_bilinear"),
    ):
        try:
            proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-threads",
                    "2",
                    "-ss",
                    f"{seek:.2f}",
                    "-i",
                    str(safe),
                    "-vf",
                    vf,
                    "-frames:v",
                    "1",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "mjpeg",
                    "-q:v",
                    "4",
                    "pipe:1",
                ],
                capture_output=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode == 0 and 0 < len(proc.stdout) <= _IMAGE_LIMIT:
            return proc.stdout
    raise EpisodeArtworkUnavailable()


def anime_identity(db, user_id, event_id):
    row = db.execute(
        "SELECT e.*,w.monitor_id,w.anilist_id,w.season_number,m.title FROM watch_events e "
        "JOIN watch_entries w ON w.id=e.watch_entry_id AND w.user_id=e.user_id "
        "JOIN media_monitors m ON m.id=w.monitor_id AND m.user_id=w.user_id "
        "AND m.anilist_id=w.anilist_id AND COALESCE(m.season_number,0)=w.season_number "
        "WHERE e.id=? AND e.user_id=? AND e.disposition='accepted' "
        "AND e.kind IN ('progress','completed') AND e.source IN ('plex','apple_tv','anilist','manual','web_player') "
        "AND e.confidence IN ('exact','manual') AND e.reason!='completion_score_updated' "
        "AND lower(e.event_key) NOT LIKE '%bulk%' AND lower(e.event_key) NOT LIKE '%migration%'",
        (event_id, user_id),
    ).fetchone()
    _require(row is not None)
    season, episode = row["season_number"], row["episode"]
    _require(
        type(season) is int and 1 <= season <= 99 and type(episode) is int and 1 <= episode <= 5000
    )
    local_eps = local_library.local_anime_episodes(db, user_id, int(row["monitor_id"]))
    if episode in local_eps:
        local_file = local_eps[episode]
        return EpisodeIdentity(
            user_id,
            "anime",
            row["anilist_id"],
            season,
            episode,
            event_id,
            None,
            row["title"],
            monitor_id=int(row["monitor_id"]),
            local_path=str(local_file.path),
            local_version=local_file.version,
        )
    return _anime_identity(db, user_id, row, episode, event_id=event_id)


def anime_series_identity(db, user_id, monitor_id, episode=0):
    row = db.execute(
        "SELECT id,anilist_id,season_number,title FROM media_monitors WHERE id=? AND user_id=?",
        (monitor_id, user_id),
    ).fetchone()
    _require(row is not None and type(episode) is int and 0 <= episode <= 5000)
    local_eps = local_library.local_anime_episodes(db, user_id, int(monitor_id))
    season = row["season_number"]
    if local_eps:
        eff_season = int(season or 1)
        _require(1 <= eff_season <= 99)
        _require(
            not local_removed(db, user_id=user_id, anilist_id=row["anilist_id"], season=eff_season)
        )
        if episode == 0:
            try:
                plex_ident = _anime_identity(db, user_id, row, 0, detail=True)
            except EpisodeArtworkUnavailable:
                plex_ident = None
            if plex_ident is not None:
                return replace(plex_ident, season=eff_season, monitor_id=int(monitor_id))
            return EpisodeIdentity(
                user_id,
                "anime",
                row["anilist_id"],
                eff_season,
                0,
                canonical_title=row["title"],
                detail=True,
                monitor_id=int(monitor_id),
            )
        if episode in local_eps:
            local_file = local_eps[episode]
            return EpisodeIdentity(
                user_id,
                "anime",
                row["anilist_id"],
                eff_season,
                episode,
                canonical_title=row["title"],
                detail=True,
                monitor_id=int(monitor_id),
                local_path=str(local_file.path),
                local_version=local_file.version,
            )
    _require(type(season) is int and 1 <= season <= 99)
    _require(not local_removed(db, user_id=user_id, anilist_id=row["anilist_id"], season=season))
    return _anime_identity(db, user_id, row, episode, detail=True)


def _anime_identity(db, user_id, row, episode, *, event_id=None, detail=False):
    season = row["season_number"]
    # No alias/numbering guess. Only an unambiguous canonical path binding from
    # the latest trusted curator snapshot can connect AniList to a Plex show.
    _require(
        not db.execute(
            "SELECT 1 FROM media_monitors WHERE title=? AND season_number=? AND anilist_id!=? LIMIT 1",
            (row["title"], season, row["anilist_id"]),
        ).fetchone()
    )
    candidates = db.execute(
        "SELECT * FROM plex_library_items WHERE snapshot_id=(SELECT id FROM plex_library_snapshots "
        "ORDER BY generated_at DESC,id DESC LIMIT 1) AND media_type='show' "
        "AND canonical_title=? AND season_number=? AND path_identity_complete=1",
        (row["title"], season),
    ).fetchall()
    _require(len(candidates) == 1)
    candidate = candidates[0]
    try:
        refs = json.loads(candidate["managed_paths_json"])
    except (ValueError, TypeError, RecursionError):
        raise EpisodeArtworkUnavailable() from None
    # The snapshot writer normalizes wire dictionaries to tuple pairs before
    # serializing them. Read the stored contract, not the wire representation.
    _require(refs == [[row["title"], season]])
    _require(bool(re.fullmatch(r"[1-9][0-9]{0,31}", candidate["rating_key"])))
    return EpisodeIdentity(
        user_id,
        "anime",
        row["anilist_id"],
        season,
        episode,
        event_id,
        candidate["rating_key"],
        row["title"],
        detail=detail,
    )


def tv_identity(db, user_id, media_id, season, episode, *, detail=False):
    _require(
        type(media_id) is int
        and 0 < media_id <= 2147483647
        and type(season) is int
        and 0 <= season <= 200
        and type(episode) is int
        and 1 <= episode <= 1000
    )
    row = db.execute(
        "SELECT e.metadata_json FROM tv_episodes e JOIN tv_catalog c "
        "ON c.user_id=e.user_id AND c.tmdb_id=e.tmdb_id WHERE e.user_id=? AND e.tmdb_id=? "
        "AND e.season_number=? AND e.episode_number=? "
        "AND (? OR (e.watched=1 AND e.watch_source IN ('manual','plex')))",
        (user_id, media_id, season, episode, detail),
    ).fetchone()
    saved_still = None
    if row is not None:
        metadata = _json(row["metadata_json"])
        _require(
            metadata.get("episode_number", episode) == episode
            and metadata.get("season_number", season) == season
        )
        saved_still = episode_still_url(metadata.get("still_url"))
    else:
        _require(detail)
        catalog = db.execute(
            "SELECT 1 FROM tv_catalog WHERE user_id=? AND tmdb_id=?",
            (user_id, media_id),
        ).fetchone()
        _require(catalog is not None)

    local_path = None
    local_version = None
    if not saved_still:
        local_match = next(
            (
                f
                for f in local_library.local_tv_files(db, user_id, media_id)
                if f.season == season and f.episode == episode
            ),
            None,
        )
        if local_match is not None:
            local_path = str(local_match.path)
            local_version = local_match.version
        elif row is None:
            raise EpisodeArtworkUnavailable()

    return EpisodeIdentity(
        user_id,
        "tv",
        media_id,
        season,
        episode,
        saved_still=saved_still,
        detail=detail,
        local_path=local_path,
        local_version=local_version,
    )


@dataclass(frozen=True)
class _Source:
    origin: str = field(repr=False)
    key: str = field(repr=False)
    service: str
    machine: str = field(default="", repr=False)


def _source(db, identity):
    service = "plex" if identity.media_type == "anime" else "seerr"
    _require(private_connections_enabled())
    if identity.media_type == "tv" and identity.saved_still:
        return _Source("https://image.tmdb.org", "", "tmdb")
    spec = _spec(service)
    url, key = _values(db, identity.user_id, spec)
    _require(
        bool(url and key)
        and _saved_health(db, identity.user_id, spec, url, key)["state"] == "connected"
    )
    machine = _read(db, identity.user_id, "plex_machine_id") if service == "plex" else ""
    if service == "plex":
        _require(bool(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", machine)))
    return _Source(url, key, service, machine)


class _Reader:
    def __init__(self, source, *, transport=None, resolver=None):
        self.source, self.transport, self.resolver = source, transport, resolver
        self.requests = 0

    async def read(self, path, *, image=False, public=False):
        self.requests += 1
        _require(
            self.requests <= 6
            and isinstance(path, str)
            and path.startswith("/")
            and not path.startswith("//")
            and not any(c in path for c in ("?", "#", "\\"))
            and not any(p in {".", ".."} for p in path.split("/"))
        )
        origin = "https://image.tmdb.org" if public else self.source.origin
        destination = await pin_destination(
            origin, transport=self.transport, resolver=self.resolver
        )
        if public and not (
            isinstance(self.transport, httpx.MockTransport) and self.resolver is None
        ):
            address = ipaddress.ip_address(httpx.URL(destination.base_url).host)
            _require(not blocked_address(address, allow_private=False))
        headers = {
            "Host": destination.host_header,
            "Accept": "image/*"
            if image
            else "application/json"
            if self.source.service == "seerr"
            else "application/xml",
        }
        if not public:
            headers["X-Plex-Token" if self.source.service == "plex" else "X-Api-Key"] = (
                self.source.key
            )
        limit = _IMAGE_LIMIT if image else _METADATA_LIMIT
        async with httpx.AsyncClient(
            transport=self.transport,
            timeout=httpx.Timeout(8, connect=3),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with client.stream(
                "GET",
                destination.base_url + path,
                headers=headers,
                extensions={"sni_hostname": destination.sni_hostname},
            ) as response:
                _require(response.status_code == 200)
                declared = response.headers.get("content-length", "")
                _require(not declared.isdigit() or int(declared) <= limit)
                if image:
                    _require(
                        response.headers.get("content-type", "").split(";")[0].strip().lower()
                        in {"image/jpeg", "image/png", "image/webp"}
                    )
                chunks = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    _require(len(chunks) + len(chunk) <= limit)
                    chunks.extend(chunk)
        return bytes(chunks)

    async def xml(self, path):
        data = await self.read(path)
        _require(b"<!DOCTYPE" not in data.upper() and b"<!ENTITY" not in data.upper())
        try:
            return ElementTree.fromstring(data)
        except ElementTree.ParseError:
            raise EpisodeArtworkUnavailable() from None


def _complete(root, rows):
    total = root.get("totalSize", root.get("size", ""))
    _require(
        bool(re.fullmatch(r"[0-9]{1,4}", total))
        and int(total) == len(rows)
        and len(rows) <= 1000
        and root.get("offset", "0") == "0"
    )


def _managed_episode(path, identity):
    if not isinstance(path, str) or "\\" in path:
        return False
    if not PurePosixPath(path).is_absolute():
        return False
    parts = PurePosixPath(path).parts
    if (
        len(parts) < 4
        or ".." in parts
        or parts[-4] != "Anime"
        or parts[-3] != identity.canonical_title
        or parts[-2] != f"Season {identity.season:02d}"
    ):
        return False
    match = re.search(r"\bS([0-9]{2})E([0-9]{2,4})(?:-E([0-9]{2,4}))?\b", parts[-1])
    return bool(
        match
        and int(match[1]) == identity.season
        and int(match[2]) <= identity.episode <= int(match[3] or match[2])
    )


async def _plex_rows(reader, identity):
    machine = await reader.xml("/identity")
    _require(machine.get("machineIdentifier") == reader.source.machine)
    root = await reader.xml(f"/library/metadata/{identity.show_key}/children")
    seasons = root.findall("Directory")
    _complete(root, seasons)
    matched = [
        r
        for r in seasons
        if r.get("type") == "season"
        and r.get("parentRatingKey") == identity.show_key
        and r.get("index") == str(identity.season)
    ]
    _require(len(matched) == 1)
    season_key = matched[0].get("ratingKey", "")
    _require(bool(re.fullmatch(r"[1-9][0-9]{0,31}", season_key)))
    root = await reader.xml(f"/library/metadata/{season_key}/children")
    episodes = root.findall("Video")
    _complete(root, episodes)
    return [
        r
        for r in episodes
        if r.get("type") == "episode"
        and r.get("grandparentRatingKey") == identity.show_key
        and r.get("parentRatingKey") == season_key
        and r.get("parentIndex") == str(identity.season)
    ]


def _plex_episode(rows, identity):
    matched = [row for row in rows if row.get("index") == str(identity.episode)]
    _require(len(matched) == 1)
    row = matched[0]
    parts = row.findall("./Media/Part")
    _require(bool(parts) and all(_managed_episode(part.get("file"), identity) for part in parts))
    return row


def _plex_thumb(row):
    key = row.get("ratingKey", "")
    thumb = row.get("thumb", "")
    _require(
        bool(re.fullmatch(r"[1-9][0-9]{0,31}", key))
        and bool(
            re.fullmatch(r"/library/metadata/" + re.escape(key) + r"/thumb/[0-9]{1,20}", thumb)
        )
    )
    return thumb


async def _plex_still(reader, identity):
    rows = (
        await _detail_rows(reader, identity)
        if identity.detail
        else await _plex_rows(reader, identity)
    )
    return await reader.read(_plex_thumb(_plex_episode(rows, identity)), image=True)


async def _tv_rows(reader, identity):
    show = _json(await reader.read(f"/api/v1/tv/{identity.media_id}"))
    _require(type(show.get("id")) is int and show["id"] == identity.media_id)
    season = _json(await reader.read(f"/api/v1/tv/{identity.media_id}/season/{identity.season}"))
    _require(type(season.get("seasonNumber")) is int and season["seasonNumber"] == identity.season)
    rows = season.get("episodes")
    _require(isinstance(rows, list) and len(rows) <= 1000)
    return rows


async def _tv_still(reader, identity):
    if identity.saved_still:
        return await reader.read(
            identity.saved_still.removeprefix("https://image.tmdb.org"), image=True, public=True
        )
    rows = (
        await _detail_rows(reader, identity)
        if identity.detail
        else await _tv_rows(reader, identity)
    )
    matches = [
        r
        for r in rows
        if isinstance(r, dict)
        and type(r.get("episodeNumber")) is int
        and r["episodeNumber"] == identity.episode
    ]
    _require(len(matches) == 1)
    row = matches[0]
    _require(type(row.get("seasonNumber")) is int and row["seasonNumber"] == identity.season)
    still = episode_still_url(row.get("stillPath"))
    _require(still is not None)
    return await reader.read(still.removeprefix("https://image.tmdb.org"), image=True, public=True)


async def _detail_rows(reader, identity):
    """Coalesce season metadata before lazy cards request distinct image bytes."""
    key = hashlib.sha256(
        repr(
            (
                reader.source.origin,
                reader.source.key,
                reader.source.machine,
                identity.user_id,
                identity.media_type,
                identity.media_id,
                identity.season,
                identity.show_key,
                identity.canonical_title,
            )
        ).encode()
    ).hexdigest()
    inflight_key = (asyncio.get_running_loop(), key)
    with _LOCK:
        cached = _SERIES_ROWS.get(key)
        if cached and cached[0] > time.monotonic():
            _SERIES_ROWS.move_to_end(key)
            _require(cached[1] is not None)
            return cached[1]
        task = _SERIES_INFLIGHT.get(inflight_key)
        if task is None:
            _require(len(_SERIES_INFLIGHT) < 16)
            task = asyncio.create_task(_load_detail_rows(reader, identity, inflight_key, key))
            _SERIES_INFLIGHT[inflight_key] = task
    return await asyncio.shield(task)


async def _load_detail_rows(reader, identity, inflight_key, key):
    rows = None
    try:
        async with asyncio.timeout(8):
            rows = await (
                _plex_rows(reader, identity)
                if identity.media_type == "anime"
                else _tv_rows(reader, identity)
            )
        return rows
    except (EpisodeArtworkUnavailable, OutboundError, httpx.HTTPError, TimeoutError, ValueError):
        raise EpisodeArtworkUnavailable() from None
    finally:
        with _LOCK:
            _SERIES_INFLIGHT.pop(inflight_key, None)
            _SERIES_ROWS[key] = (time.monotonic() + (300 if rows is not None else 30), rows)
            _SERIES_ROWS.move_to_end(key)
            while len(_SERIES_ROWS) > 16:
                _SERIES_ROWS.popitem(last=False)


async def _fetch_anizip_episodes(anilist_id: int) -> dict[int, dict[str, object]]:
    """Fetch bounded public English episode titles/summaries for an AniList ID via api.ani.zip."""
    if type(anilist_id) is not int or not 0 < anilist_id <= 2_147_483_647:
        return {}
    now = time.monotonic()
    with _LOCK:
        cached = _ANIZIP_EPISODES.get(anilist_id)
        if cached and cached[0] > now:
            _ANIZIP_EPISODES.move_to_end(anilist_id)
            return cached[1]
    parsed: dict[int, dict[str, object]] = {}
    try:
        from omakase.plus.http_pool import client_scope

        async with (
            asyncio.timeout(4),
            client_scope(
                key="anizip-episodes", timeout=3.5, client_cls=httpx.AsyncClient
            ) as client,
        ):
            response = await client.get(
                "https://api.ani.zip/mappings",
                params={"anilist_id": anilist_id},
            )
            response.raise_for_status()
            payload = response.json()
        raw_episodes = payload.get("episodes") if isinstance(payload, dict) else None
        if isinstance(raw_episodes, dict):
            for key, entry in raw_episodes.items():
                key_str = str(key).strip()
                if not re.fullmatch(r"[1-9][0-9]{0,3}", key_str):
                    continue
                number = int(key_str)
                if not 1 <= number <= 5000 or not isinstance(entry, dict):
                    continue
                titles = entry.get("title") if isinstance(entry.get("title"), dict) else {}
                raw_title = str(titles.get("en") or titles.get("x-jat") or "").strip()
                try:
                    clean_title = plain(raw_title, 300) if raw_title else ""
                except ValueError:
                    clean_title = ""
                item: dict[str, object] = {}
                if clean_title and not re.fullmatch(r"Episode\s+\d+", clean_title, re.IGNORECASE):
                    item["title"] = clean_title
                raw_summary = str(entry.get("summary") or entry.get("overview") or "").strip()
                try:
                    clean_summary = plain(raw_summary, 650) if raw_summary else ""
                except ValueError:
                    clean_summary = ""
                if clean_summary:
                    item["summary"] = clean_summary
                raw_length = entry.get("length")
                duration = (
                    episode_runtime(int(round(float(raw_length) * 60)), unit="seconds")
                    if isinstance(raw_length, (int, float))
                    else None
                )
                if duration:
                    item["duration_seconds"] = duration
                if item:
                    parsed[number] = item
    except (httpx.HTTPError, TimeoutError, ValueError, TypeError, AttributeError, KeyError):
        parsed = {}
    with _LOCK:
        _ANIZIP_EPISODES[anilist_id] = (now + (21600 if parsed else 300), parsed)
        _ANIZIP_EPISODES.move_to_end(anilist_id)
        while len(_ANIZIP_EPISODES) > 128:
            _ANIZIP_EPISODES.popitem(last=False)
    return parsed


async def anime_series_metadata(db, identity, *, transport=None, resolver=None):
    local_eps = (
        local_library.local_anime_episodes(db, identity.user_id, identity.monitor_id)
        if identity.monitor_id is not None
        else {}
    )
    episodes: dict[int, dict] = {}
    if identity.show_key is not None:
        try:
            rows = await _detail_rows(
                _Reader(_source(db, identity), transport=transport, resolver=resolver), identity
            )
        except EpisodeArtworkUnavailable:
            if not local_eps:
                raise
            rows = []
        by_number = {}
        for row in rows:
            number = row.get("index", "")
            if re.fullmatch(r"[1-9][0-9]{0,3}", number) and int(number) <= 5000:
                by_number.setdefault(int(number), []).append(row)
        for number, matches in by_number.items():
            try:
                row = _plex_episode(matches, replace(identity, episode=number))
            except EpisodeArtworkUnavailable:
                continue
            try:
                _plex_thumb(row)
                artwork = True
            except EpisodeArtworkUnavailable:
                artwork = number in local_eps
            title = " ".join(row.get("title", "").split())[:300]
            try:
                title = plain(title, 300)
            except ValueError:
                title = ""
            episodes[number] = {"title": title, "artwork": artwork}
            try:
                summary = plain(row.get("summary", ""), 650)
            except ValueError:
                summary = ""
            if summary:
                episodes[number]["summary"] = summary
            if duration := episode_runtime(row.get("duration"), unit="milliseconds"):
                episodes[number]["duration_seconds"] = duration
    for number in sorted(local_eps):
        if number not in episodes:
            episodes[number] = {"title": "", "artwork": True}
    if (
        transport is None
        and resolver is None
        and episodes
        and any(not str(info.get("title") or "").strip() for info in episodes.values())
    ):
        anizip = await _fetch_anizip_episodes(identity.media_id)
        for number, info in episodes.items():
            meta = anizip.get(number)
            if not meta:
                continue
            if not str(info.get("title") or "").strip() and meta.get("title"):
                info["title"] = meta["title"]
            if not info.get("summary") and meta.get("summary"):
                info["summary"] = meta["summary"]
            if not info.get("duration_seconds") and meta.get("duration_seconds"):
                info["duration_seconds"] = meta["duration_seconds"]
    return episodes


def _disk_root(user_id):
    root = poster_cache_root() / "history-stills" / str(user_id)
    if root.is_symlink() or any(parent.is_symlink() for parent in root.parents):
        raise OSError("Unsafe artwork cache")
    return root


def _disk_read(user_id, fingerprint, *, max_age_seconds: int = 86400):
    try:
        path = _disk_root(user_id) / (fingerprint + ".webp")
        if not path.is_file() or path.is_symlink():
            return None
        stat = path.stat()
        if (
            stat.st_nlink != 1
            or not 0 < stat.st_size <= _IMAGE_LIMIT
            or time.time() - stat.st_mtime > max_age_seconds
        ):
            return None
        payload = path.read_bytes()
        if not (payload.startswith(b"RIFF") and payload[8:12] == b"WEBP"):
            return None
        with Image.open(io.BytesIO(payload)) as image:
            if image.format != "WEBP" or image.width > 2560 or image.height > 1440:
                return None
            image.verify()
        return payload
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _disk_write(user_id, fingerprint, payload):
    """Only sanitized derivatives, opaque source keys and one bounded private cache."""
    temporary = None
    try:
        root = _disk_root(user_id)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=root, prefix=".history-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
        temporary.chmod(0o600)
        os.replace(temporary, root / (fingerprint + ".webp"))
        temporary = None
        entries = []
        for path in root.iterdir():
            if (
                re.fullmatch(r"[0-9a-f]{64}\.webp", path.name)
                and path.is_file()
                and not path.is_symlink()
                and path.stat().st_nlink == 1
            ):
                stat = path.stat()
                entries.append((stat.st_mtime, path, stat.st_size))
        entries.sort(reverse=True)
        total = 0
        for index, (_, path, size) in enumerate(entries):
            total += size
            if index >= 512 or total > _CACHE_BYTES:
                path.unlink()
    except OSError:
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass


async def episode_artwork(db, identity, *, transport=None, resolver=None):
    """Only call after a fresh owned-row lookup, including before cache hits."""
    if identity.local_path and not identity.saved_still:
        fingerprint = hashlib.sha256(
            repr(
                (
                    "local-frame-v1",
                    identity.user_id,
                    identity.media_type,
                    identity.media_id,
                    identity.season,
                    identity.episode,
                    identity.local_version,
                    identity.detail,
                )
            ).encode()
        ).hexdigest()
        ttl = _LOCAL_CACHE_TTL
        source = None
    else:
        source = _source(db, identity)
        fingerprint = hashlib.sha256(
            repr(
                (
                    source.origin,
                    source.key,
                    source.machine,
                    identity.user_id,
                    identity.media_type,
                    identity.media_id,
                    identity.season,
                    identity.episode,
                    identity.show_key,
                    identity.canonical_title,
                    identity.saved_still,
                    identity.detail,
                )
            ).encode()
        ).hexdigest()
        ttl = 86400
    cache_key = (identity.user_id, fingerprint)
    persisted = await asyncio.to_thread(
        _disk_read, identity.user_id, fingerprint, max_age_seconds=ttl
    )
    if persisted is not None:
        return persisted, "image/webp"
    now = time.monotonic()
    loop = asyncio.get_running_loop()
    inflight_key = (loop, cache_key)
    with _LOCK:
        cached = _CACHE.get(cache_key)
        if cached and cached[0] > now:
            _CACHE.move_to_end(cache_key)
            _require(cached[1] is not None)
            return cached[1], "image/webp"
        task = _INFLIGHT.get(inflight_key)
        if task is None:
            _require(len(_INFLIGHT) < 32)
            for old_loop in list(_RESOLVE_GATES):
                if old_loop.is_closed():
                    _RESOLVE_GATES.pop(old_loop, None)
            gate = _RESOLVE_GATES.setdefault(loop, asyncio.Semaphore(4))
            task = loop.create_task(
                _resolve_local(identity, cache_key, gate)
                if source is None
                else _resolve(source, identity, cache_key, transport, resolver, gate)
            )
            _INFLIGHT[inflight_key] = task
            task.add_done_callback(lambda done: _forget(inflight_key))
    return await asyncio.shield(task)


def _forget(key):
    with _LOCK:
        _INFLIGHT.pop(key, None)


async def _resolve_local(identity, cache_key, gate):
    payload = None
    timed_out = False
    try:
        async with asyncio.timeout(45):
            async with gate:
                async with asyncio.timeout(15):
                    seed_key = (
                        f"{identity.media_type}:{identity.media_id}:{identity.season}:{identity.episode}:"
                        f"{identity.local_version or ''}"
                    )
                    raw = await asyncio.to_thread(
                        _extract_local_frame, identity.local_path, seed_key=seed_key
                    )
                    payload, kind = await asyncio.to_thread(
                        optimized_artwork, raw, kind="episode" if identity.detail else "banner"
                    )
                    await asyncio.to_thread(_disk_write, identity.user_id, cache_key[1], payload)
    except TimeoutError:
        timed_out = True
        raise EpisodeArtworkUnavailable() from None
    except (
        EpisodeArtworkUnavailable,
        PosterUnavailable,
        ValueError,
        TypeError,
        OSError,
    ):
        raise EpisodeArtworkUnavailable() from None
    finally:
        with _LOCK:
            cooldown = 5 if timed_out else 300
            _CACHE[cache_key] = (
                time.monotonic() + (_LOCAL_CACHE_TTL if payload else cooldown),
                payload,
            )
            _CACHE.move_to_end(cache_key)
            while len(_CACHE) > 64 or sum(len(v[1] or b"") for v in _CACHE.values()) > _CACHE_BYTES:
                _CACHE.popitem(last=False)
    return payload, kind


async def _resolve(source, identity, cache_key, transport, resolver, gate):
    payload = None
    try:
        async with asyncio.timeout(10):
            async with gate:
                reader = _Reader(source, transport=transport, resolver=resolver)
                raw = await (
                    _plex_still(reader, identity)
                    if identity.media_type == "anime"
                    else _tv_still(reader, identity)
                )
                payload, kind = await asyncio.to_thread(
                    optimized_artwork, raw, kind="episode" if identity.detail else "banner"
                )
                await asyncio.to_thread(_disk_write, identity.user_id, cache_key[1], payload)
    except (
        EpisodeArtworkUnavailable,
        PosterUnavailable,
        OutboundError,
        httpx.HTTPError,
        TimeoutError,
        ValueError,
        TypeError,
        KeyError,
        OverflowError,
    ):
        raise EpisodeArtworkUnavailable() from None
    finally:
        with _LOCK:
            _CACHE[cache_key] = (time.monotonic() + (86400 if payload else 300), payload)
            _CACHE.move_to_end(cache_key)
            while len(_CACHE) > 64 or sum(len(v[1] or b"") for v in _CACHE.values()) > _CACHE_BYTES:
                _CACHE.popitem(last=False)
    return payload, kind
