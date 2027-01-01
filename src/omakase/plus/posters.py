"""Safe, same-origin AniList poster retrieval with a durable local cache."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

import httpx

from omakase.plus.direct import API_URL, USER_AGENT
from omakase.plus.http_pool import client_scope

_MAX_POSTER_BYTES = 6 * 1024 * 1024
_ALLOWED_HOSTS = frozenset({"s4.anilist.co"})
_FANART_HOSTS = frozenset({"artworks.thetvdb.com", "image.tmdb.org"})
_CONTENT_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
_MISSING_BANNERS: OrderedDict[int, float] = OrderedDict()
_MISSING_FANART: OrderedDict[int, float] = OrderedDict()
_MISSING_BANNER_TTL = 900.0
_MISSING_BANNER_LIMIT = 512
_ARTWORK_HINTS: OrderedDict[tuple[int, str], tuple[float, str]] = OrderedDict()
_ARTWORK_HINT_TTL = 3600.0
_ARTWORK_HINT_LIMIT = 1024
_GRAPHQL_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    WeakKeyDictionary()
)
_POSTER_QUERY = """
query ($id: Int!) {
  Media(id: $id, type: ANIME) {
    coverImage { extraLarge large }
    bannerImage
  }
}
"""


class PosterUnavailable(RuntimeError):
    """The requested artwork could not be safely retrieved."""


def poster_cache_root() -> Path:
    configured = os.getenv("OMAKASE_POSTER_CACHE", "").strip()
    if configured:
        return Path(configured)
    data_root = os.getenv("OMAKASE_DATA_DIR", "").strip()
    return Path(data_root) / "posters" if data_root else Path("data") / "posters"


def _content_type(payload: bytes) -> str:
    if payload.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if payload.startswith(b"RIFF") and payload[8:12] == b"WEBP":
        return "image/webp"
    raise PosterUnavailable("Artwork was not a supported image")


async def poster_bytes(
    anilist_id: int,
    *,
    cache_root: Path | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bytes, str]:
    """Return verified poster bytes, preferring the local on-disk cache."""
    return await _artwork_bytes(anilist_id, kind="poster", cache_root=cache_root, client=client)


async def banner_bytes(
    anilist_id: int,
    *,
    cache_root: Path | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bytes, str]:
    """Return the title's actual wide artwork without substituting a stretched poster."""
    return await _artwork_bytes(anilist_id, kind="banner", cache_root=cache_root, client=client)


async def _bounded_body(response: httpx.Response, limit: int) -> bytes:
    response.raise_for_status()
    size = response.headers.get("content-length", "")
    if size.isdigit() and int(size) > limit:
        raise PosterUnavailable("Artwork response was too large")
    payload = bytearray()
    async for chunk in response.aiter_bytes():
        if len(payload) + len(chunk) > limit:
            raise PosterUnavailable("Artwork response was too large")
        payload.extend(chunk)
    return bytes(payload)


@asynccontextmanager
async def _poster_client(client: httpx.AsyncClient | None):
    if client is not None:
        yield client
        return
    async with client_scope(
        key="anilist-posters",
        timeout=15.0,
        follow_redirects=False,
        client_cls=httpx.AsyncClient,
    ) as pooled:
        yield pooled


def _trusted_artwork_url(url: str) -> bool:
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname in _ALLOWED_HOSTS
        and not parsed.username
        and not parsed.password
        and parsed.port in (None, 443)
        and len(url) <= 2048
    )


def _trusted_fanart_url(url: str) -> bool:
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname in _FANART_HOSTS
        and not parsed.username
        and not parsed.password
        and parsed.port in (None, 443)
        and len(url) <= 2048
    )


async def _anizip_fanart_url(http: httpx.AsyncClient, anilist_id: int) -> str | None:
    expiry = _MISSING_FANART.get(anilist_id)
    if expiry is not None:
        if expiry > time.monotonic():
            _MISSING_FANART.move_to_end(anilist_id)
            return None
        _MISSING_FANART.pop(anilist_id, None)
    try:
        async with asyncio.timeout(4):
            response = await http.get(
                "https://api.ani.zip/mappings",
                params={"anilist_id": anilist_id},
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            )
            response.raise_for_status()
            payload = response.json()
        images = payload.get("images") if isinstance(payload, dict) else None
        if isinstance(images, list):
            for entry in images:
                if not isinstance(entry, dict):
                    continue
                if str(entry.get("coverType") or "").strip().lower() != "fanart":
                    continue
                candidate = str(entry.get("url") or "").strip()
                if candidate and _trusted_fanart_url(candidate):
                    return candidate
    except (httpx.HTTPError, TimeoutError, ValueError, TypeError, AttributeError):
        pass
    _MISSING_FANART[anilist_id] = time.monotonic() + _MISSING_BANNER_TTL
    _MISSING_FANART.move_to_end(anilist_id)
    if len(_MISSING_FANART) > _MISSING_BANNER_LIMIT:
        _MISSING_FANART.popitem(last=False)
    return None


def remember_artwork_url(anilist_id: int, kind: str, url: str | None) -> None:
    """Cache a validated AniList CDN image URL to skip redundant GraphQL poster lookups."""
    if type(anilist_id) is not int or not 0 < anilist_id <= 2_147_483_647:
        return
    if kind not in {"poster", "banner"} or not isinstance(url, str):
        return
    cleaned = url.strip()
    if not cleaned or not _trusted_artwork_url(cleaned):
        return
    key = (anilist_id, kind)
    _ARTWORK_HINTS[key] = (time.monotonic() + _ARTWORK_HINT_TTL, cleaned)
    _ARTWORK_HINTS.move_to_end(key)
    while len(_ARTWORK_HINTS) > _ARTWORK_HINT_LIMIT:
        _ARTWORK_HINTS.popitem(last=False)


def remembered_banner_url(anilist_id: int) -> str | None:
    """The AniList banner already seen for this anime, if any. Asks nobody."""
    return _pop_artwork_hint(anilist_id, "banner")


def _graphql_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _GRAPHQL_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(3)
        _GRAPHQL_SEMAPHORES[loop] = sem
    return sem


def _pop_artwork_hint(anilist_id: int, kind: str) -> str | None:
    key = (anilist_id, kind)
    entry = _ARTWORK_HINTS.get(key)
    if entry is None:
        return None
    expiry, url = entry
    if expiry <= time.monotonic():
        _ARTWORK_HINTS.pop(key, None)
        return None
    _ARTWORK_HINTS.move_to_end(key)
    return url


async def _download_verified_image(http: httpx.AsyncClient, image_url: str) -> tuple[bytes, str]:
    async with http.stream("GET", image_url, headers={"User-Agent": USER_AGENT}) as image:
        declared_type = image.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if declared_type not in _CONTENT_TYPES:
            raise PosterUnavailable("Artwork was not a supported image")
        payload = await _bounded_body(image, _MAX_POSTER_BYTES)
    verified_type = _content_type(payload)
    if verified_type != declared_type:
        raise PosterUnavailable("Artwork type did not match its content")
    return payload, verified_type


def _write_cached_image(cache_path: Path, root: Path, anilist_id: int, payload: bytes) -> None:
    temporary = None
    try:
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=root, prefix=f".{anilist_id}-", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
        temporary.replace(cache_path)
    except OSError:
        pass  # A cache write failure must not hide safely retrieved artwork.
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


async def _artwork_bytes(anilist_id, *, kind, cache_root, client) -> tuple[bytes, str]:
    if type(anilist_id) is not int or not 0 < anilist_id <= 2_147_483_647:
        raise PosterUnavailable("Anime identity is invalid")
    if client is None and kind == "banner":
        expiry = _MISSING_BANNERS.get(anilist_id)
        if expiry is not None:
            if expiry > time.monotonic():
                _MISSING_BANNERS.move_to_end(anilist_id)
                raise PosterUnavailable("Banner artwork unavailable")
            _MISSING_BANNERS.pop(anilist_id, None)
    root = cache_root or poster_cache_root()
    if client is None and kind == "banner":
        backdrop_path = root / f"{anilist_id}.backdrop.image"
        try:
            with backdrop_path.open("rb") as stream:
                cached_backdrop = stream.read(_MAX_POSTER_BYTES + 1)
            if len(cached_backdrop) <= _MAX_POSTER_BYTES:
                return cached_backdrop, _content_type(cached_backdrop)
        except (OSError, PosterUnavailable):
            pass
    cache_path = root / f"{anilist_id}{'.banner' if kind == 'banner' else ''}.image"
    cached_banner: tuple[bytes, str] | None = None
    try:
        with cache_path.open("rb") as stream:
            cached = stream.read(_MAX_POSTER_BYTES + 1)
        if len(cached) > _MAX_POSTER_BYTES:
            raise PosterUnavailable("Cached artwork was too large")
        cached_item = (cached, _content_type(cached))
        if client is not None or kind != "banner":
            return cached_item
        fanart_missing_until = _MISSING_FANART.get(anilist_id)
        if fanart_missing_until is not None and fanart_missing_until > time.monotonic():
            _MISSING_FANART.move_to_end(anilist_id)
            return cached_item
        cached_banner = cached_item
    except (OSError, PosterUnavailable):
        pass

    request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    try:
        async with _poster_client(client) as http:
            if client is None and kind == "banner":
                fanart_url = await _anizip_fanart_url(http, anilist_id)
                if fanart_url:
                    try:
                        backdrop_path = root / f"{anilist_id}.backdrop.image"
                        payload, verified_type = await _download_verified_image(http, fanart_url)
                        _write_cached_image(backdrop_path, root, anilist_id, payload)
                        return payload, verified_type
                    except (httpx.HTTPError, PosterUnavailable):
                        pass
            if cached_banner is not None:
                return cached_banner
            hint_url = _pop_artwork_hint(anilist_id, kind) if client is None else None
            if hint_url:
                try:
                    payload, verified_type = await _download_verified_image(http, hint_url)
                    _write_cached_image(cache_path, root, anilist_id, payload)
                    return payload, verified_type
                except (httpx.HTTPError, PosterUnavailable):
                    _ARTWORK_HINTS.pop((anilist_id, kind), None)

            async with _graphql_semaphore():
                async with http.stream(
                    "POST",
                    API_URL,
                    headers=request_headers,
                    json={"query": _POSTER_QUERY, "variables": {"id": anilist_id}},
                ) as metadata:
                    metadata_payload = await _bounded_body(metadata, 512 * 1024)
            media = (json.loads(metadata_payload).get("data") or {}).get("Media") or {}
            cover = media.get("coverImage") or {}
            cover_url = str(cover.get("extraLarge") or cover.get("large") or "").strip()
            banner_url = str(media.get("bannerImage") or "").strip()
            remember_artwork_url(anilist_id, "poster", cover_url)
            remember_artwork_url(anilist_id, "banner", banner_url)
            poster_url = banner_url if kind == "banner" else cover_url
            if not poster_url or not _trusted_artwork_url(poster_url):
                if client is None and kind == "banner" and not poster_url:
                    _MISSING_BANNERS[anilist_id] = time.monotonic() + _MISSING_BANNER_TTL
                    _MISSING_BANNERS.move_to_end(anilist_id)
                    if len(_MISSING_BANNERS) > _MISSING_BANNER_LIMIT:
                        _MISSING_BANNERS.popitem(last=False)
                raise PosterUnavailable("AniList did not return trusted artwork")
            payload, verified_type = await _download_verified_image(http, poster_url)
        _write_cached_image(cache_path, root, anilist_id, payload)
        return payload, verified_type
    except (httpx.HTTPError, AttributeError, KeyError, TypeError, ValueError) as exc:
        if cached_banner is not None:
            return cached_banner
        raise PosterUnavailable("Artwork is temporarily unavailable") from exc
