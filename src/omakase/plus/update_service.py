"""Explicit notification-only public release metadata checks for Plus hosts."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

from omakase import __version__

FEED_URL = "https://api.github.com/repos/JhinxDev/omakase-plus/releases/latest"
NOTES_URL = "https://github.com/JhinxDev/omakase-plus/releases/tag/v"
# The answer carries the release notes, which this page does not show.
MAX_BYTES = 256 * 1024
MIN_INTERVAL = 15 * 60
MAX_RETRY_AFTER = 24 * 60 * 60


def checks_enabled() -> bool:
    return os.getenv("OMAKASE_UPDATE_CHECKS", "true").strip().lower() != "false"


def version_key(value: str) -> tuple[int, int, int]:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,5}(\.[0-9]{1,5}){2}", value):
        raise ValueError("Invalid release version")
    major, minor, patch = map(int, value.split("."))
    return major, minor, patch


@dataclass(frozen=True)
class Release:
    version: str
    released_at: str
    notes_url: str

    @property
    def newer(self) -> bool:
        return version_key(self.version) > version_key(__version__)


def parse_release(body: bytes) -> Release:
    """The few fields this page needs from GitHub's answer; everything else is left alone."""
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict) or data.get("draft") is not False:
        raise ValueError("Invalid release metadata")
    if data.get("prerelease") is not False:
        raise ValueError("Not a stable release")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise ValueError("Invalid release version")
    version = tag[1:]
    version_key(version)
    stamp = data.get("published_at")
    if not isinstance(stamp, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", stamp
    ):
        raise ValueError("Invalid release timestamp")
    datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    # Built here, so an address in the answer is never shown or followed.
    return Release(version, stamp, NOTES_URL + version)


def retry_seconds(value: str) -> int:
    try:
        seconds = (
            int(value)
            if value.isascii() and value.isdigit()
            else math.ceil((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
        )
    except (ValueError, TypeError, OverflowError):
        return MIN_INTERVAL
    return min(MAX_RETRY_AFTER, max(MIN_INTERVAL, seconds))


@dataclass(frozen=True)
class UpdateStatus:
    release: Release | None = None
    checked_at: str = ""
    error: str = ""


class UpdateChecker:
    """Process-local cache shared by host accounts; never receives user data."""

    def __init__(self):
        self.status = UpdateStatus()
        self.next_check = 0.0
        self._lock = asyncio.Lock()

    def retry_after(self) -> int:
        return max(0, math.ceil(self.next_check - time.monotonic()))

    async def check(self) -> tuple[UpdateStatus, int]:
        if not checks_enabled():
            return self.status, 0
        async with self._lock:
            if remaining := self.retry_after():
                return self.status, remaining
            delay = MIN_INTERVAL
            release = self.status.release
            error = ""
            try:
                # Fixed URL, no proxy, auth, cookies, account or installed version.
                async with asyncio.timeout(10):
                    async with httpx.AsyncClient(
                        timeout=5.0,
                        follow_redirects=False,
                        trust_env=False,
                        headers={
                            "Accept": "application/vnd.github+json",
                            "Accept-Encoding": "identity",
                            "User-Agent": "Omakase-Plus-Update-Check",
                        },
                    ) as client:
                        async with client.stream("GET", FEED_URL) as response:
                            if response.status_code in {429, 503}:
                                delay = retry_seconds(response.headers.get("retry-after", ""))
                            if response.status_code != 200:
                                raise ValueError("Release endpoint unavailable")
                            if (
                                response.headers.get("content-encoding", "identity").lower()
                                != "identity"
                            ):
                                raise ValueError("Unsupported release encoding")
                            if (
                                response.headers.get("content-type", "")
                                .split(";", 1)[0]
                                .strip()
                                .lower()
                                != "application/json"
                            ):
                                raise ValueError("Invalid release response")
                            body = bytearray()
                            async for chunk in response.aiter_bytes(chunk_size=4096):
                                if len(body) + len(chunk) > MAX_BYTES:
                                    raise ValueError("Release response too large")
                                body.extend(chunk)
                            release = parse_release(bytes(body))
            except (httpx.HTTPError, ValueError, TypeError, RecursionError, TimeoutError):
                error = "Update check unavailable. Your installed version is unchanged. Try again later."
            self.status = UpdateStatus(
                release, datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), error
            )
            self.next_check = time.monotonic() + delay
            return self.status, 0


checker = UpdateChecker()
