"""Pictures and episode lists from public sources that need no key, with gradients as fallback.

Nothing here may fail the fixture: a download that does not work leaves a gradient or a plain
episode list.
"""

from __future__ import annotations

import html
import json
import re
import struct
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import nullcontext
from urllib.parse import urlsplit

AGENT = "ShowcaseFixture/1.0"
# The apps refuse a poster over 4 MiB.
MAX_BYTES = 4_000_000
TIMEOUT = 8


def gradient_png(width: int, height: int, seed: int) -> bytes:
    """A dark vertical gradient whose hue follows the seed, so neighbours differ."""
    top = (30 + seed * 47 % 80, 24 + seed * 29 % 60, 50 + seed * 61 % 110)
    rows = bytearray()
    for y in range(height):
        share = y / max(1, height - 1)
        pixel = bytes(int(channel * (1 - share) + 10 * share) for channel in top)
        rows.extend(b"\x00" + pixel * width)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(rows), 6))
        + chunk(b"IEND", b"")
    )


def content_type(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


class Web:
    """HTTPS reads with a cache. `offline` answers nothing, for the self-test."""

    def __init__(self, *, offline: bool = False) -> None:
        self.offline = offline
        self._cache: dict[str, bytes] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        # These two turn away a burst of parallel requests.
        self._slots = {name: threading.Semaphore(4) for name in ("wikimedia.org", "tvmaze.com")}

    def _open(self, url: str, body: bytes | None) -> bytes | None:
        headers = {"User-Agent": AGENT}
        if body is not None:
            headers |= {"Content-Type": "application/json", "Accept": "application/json"}
        request = urllib.request.Request(url, data=body, headers=headers)
        for attempt in range(5):
            try:
                with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                    data = response.read(MAX_BYTES + 1)
                return data if len(data) <= MAX_BYTES else None
            except urllib.error.HTTPError as error:
                if error.code not in {429, 503} or attempt == 4:
                    break
                time.sleep(2 * (attempt + 1))
            except (OSError, ValueError):
                break
        print(f"[fixture] no answer from {urlsplit(url).hostname}{urlsplit(url).path}", flush=True)
        return None

    def get(self, url: str | None) -> bytes | None:
        if self.offline or not url or not url.startswith("https://"):
            return None
        with self._guard:
            lock = self._locks.setdefault(url, threading.Lock())
        with lock:
            if url not in self._cache:
                site = ".".join((urlsplit(url).hostname or "").split(".")[-2:])
                with self._slots.get(site) or nullcontext():
                    data = self._open(url, None)
                if data is None:
                    return None
                self._cache[url] = data
            return self._cache[url]

    def json(self, url: str, body: dict | None = None) -> dict:
        if body is None:
            data = self.get(url)
        else:
            data = None if self.offline else self._open(url, json.dumps(body).encode())
        try:
            value = json.loads(data) if data else {}
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}

    def warm(self, urls: Iterable[str | None], deadline: float) -> None:
        """Download in parallel and stop waiting after `deadline` seconds."""
        wanted = [url for url in dict.fromkeys(urls) if url]
        if self.offline or not wanted:
            return
        pool = ThreadPoolExecutor(max_workers=12)
        try:
            wait([pool.submit(self.get, url) for url in wanted], timeout=max(1.0, deadline))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def __len__(self) -> int:
        return len(self._cache)


def anilist_pictures(web: Web, ids: list[int]) -> dict[int, dict[str, str | None]]:
    """Cover and banner addresses for many anime in one request."""
    query = (
        "query($ids:[Int]){Page(perPage:50){media(id_in:$ids,type:ANIME)"
        "{id bannerImage coverImage{extraLarge large}}}}"
    )
    reply = web.json("https://graphql.anilist.co", {"query": query, "variables": {"ids": ids}})
    media = ((reply.get("data") or {}).get("Page") or {}).get("media") or []
    pictures = {}
    for item in media:
        cover = item.get("coverImage") or {}
        pictures[item["id"]] = {
            "poster": cover.get("extraLarge") or cover.get("large"),
            "wide": item.get("bannerImage"),
        }
    return pictures


def _text(value: object) -> str:
    return html.unescape(re.sub(r"<[^>]*>", "", str(value or ""))).strip()[:650]


def tvmaze_show(web: Web, show_id: int, *, episodes: bool = False) -> dict:
    """Poster, wide picture and, when asked, the regular episodes of one show."""
    url = f"https://api.tvmaze.com/shows/{show_id}?embed[]=images"
    if episodes:
        url += "&embed[]=episodes"
    reply = web.json(url)
    embedded = reply.get("_embedded") or {}
    backgrounds = [
        image for image in embedded.get("images") or [] if image.get("type") == "background"
    ]
    backgrounds.sort(key=lambda image: not image.get("main"))
    wide = None
    if backgrounds:
        wide = ((backgrounds[0].get("resolutions") or {}).get("original") or {}).get("url")
    return {
        "poster": (reply.get("image") or {}).get("original"),
        "poster_small": (reply.get("image") or {}).get("medium"),
        "wide": wide,
        "episodes": [
            {
                "season": item["season"],
                "number": item["number"],
                "name": str(item.get("name") or f"Episode {item['number']}")[:300],
                "summary": _text(item.get("summary")),
                "runtime": item.get("runtime"),
                "still": (item.get("image") or {}).get("original"),
            }
            for item in embedded.get("episodes") or []
            if isinstance(item.get("season"), int) and isinstance(item.get("number"), int)
        ],
    }
