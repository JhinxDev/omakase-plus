"""Shared validation, identity, state mapping, and connection models for movies."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import httpx

from omakase.plus import movies_store as store

_IMDB = re.compile(r"tt[0-9]{7,10}\Z")
_BACKEND_ID = re.compile(r"[A-Za-z0-9_-]{1,100}\Z")
_DETAILS = {
    "disabled": "Movies integration is disabled.",
    "connections_unreadable": "The saved connections cannot be read with this server's master key. Nothing was changed or deleted. Settings > Connections explains what to do.",
    "unsafe_destination": "This service destination is blocked by the deployment network policy.",
    "invalid_input": "Movie input is invalid.",
    "identity_mismatch": "IMDb and TMDB movie identities do not agree.",
    "invalid_metadata": "The metadata service returned an incompatible response.",
    "invalid_riven_metadata": "Riven returned an incompatible movie response; no submission was sent.",
    "inventory_incomplete": "Riven inventory exceeds the bounded check; no submission was sent.",
    "rate_limited": "The service asked for a later check; Retry-After has been preserved.",
    "provider_restricted": "The service reports a restriction. This file or request will not be retried automatically.",
    "connection_rejected": "The service rejected the configured connection.",
    "backend_unavailable": "The service is temporarily unavailable.",
    "transport_timeout": "The service timed out; the result is unknown and no duplicate submission was sent.",
    "transport_error": "The service could not be reached; the result is unknown.",
    "redirect_rejected": "The service returned a redirect; it was not followed.",
    "acknowledgement_unconfirmed": "Riven acknowledged the request, but persistence was not observed. No duplicate was sent.",
    "copy_removed": store.COPY_REMOVED_DETAIL,
    "request_ownership_conflict": "The previous copy was managed by another account. Ask the library owner to request it again.",
    "backend_item_missing": "The requested movie is not present in the bounded Riven inventory.",
    "submission_pending": "A submission is already being checked; no duplicate was sent.",
    "investigation_exhausted": "The bounded request checks are exhausted. A new eligible release or operator review is needed.",
    "unknown_backend_state": "Riven has not supplied a confirmed request state.",
    "backend_state_unknown": "Riven reported an unknown request state; activity is unconfirmed.",
    "requested": "Requested; delivery has not been verified.",
    "searching": "Riven last reported a search in progress; delivery is unverified.",
    "search_complete": "Riven reported a completed search; a usable copy and Plex delivery are unconfirmed.",
    "backend_failed": "Riven reported that this request failed. No automatic resubmission was sent.",
    "acquiring": "Riven last reported a file transfer; Plex delivery is unverified.",
    "verifying": "The movie needs current Plex identity, English audio and byte verification.",
    "no_eligible_results": "The backend has no eligible result. No automatic resubmission was sent.",
    "unreleased": "The movie is not released; a later eligible release may be checked.",
    "paused": "The backend has paused this movie.",
    "plex_not_found": "An exact IMDb match is not present in the Movies library.",
    "plex_identity_mismatch": "Plex did not return the exact requested movie identity.",
    "plex_library_mismatch": "Plex returned the movie from a different library.",
    "anime_movie": "This identity belongs to Anime Movies and is managed separately.",
    "invalid_plex_metadata": "Plex file metadata is incomplete or unsafe; no media bytes were requested.",
    "english_audio_not_selected": "An English audio track is not selected in Plex.",
    "edition_mismatch": "The Plex edition does not match the requested cut.",
    "resolution_unknown": "The actual movie resolution is unknown or below the supported HD fallback.",
    "video_codec_unknown": "The movie video codec has not been identified as compatible.",
    "range_not_supported": "Plex did not return partial content for the bounded byte request.",
    "file_unavailable": "Plex reports that the current movie file is unavailable.",
    "incomplete_range": "Plex did not return exactly 65,536 requested bytes.",
    "invalid_content_range": "Plex returned a different byte range than requested.",
    "ready": "Exact movie identity, selected English audio and 65,536 accessible bytes were verified.",
    "verification_expired": "The previous playback check has expired; verify this file again.",
    "file_changed": "The Plex file or selected streams changed; verify the current file.",
}


class MovieError(ValueError):
    """Credential-free diagnostics for authenticated clients."""

    def __init__(
        self,
        code: str,
        *,
        http_status: int | None = None,
        retry_after: str | None = None,
        retry_at: str | None = None,
    ) -> None:
        self.code = code if code in _DETAILS else "invalid_input"
        self.detail = _DETAILS[self.code]
        self.http_status, self.retry_after, self.retry_at = http_status, retry_after, retry_at
        super().__init__(self.detail)

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "detail": self.detail,
            "http_status": self.http_status,
            "retry_after": self.retry_after,
            "retry_at": self.retry_at,
        }


def _imdb(value: Any) -> str:
    if not isinstance(value, str) or not _IMDB.fullmatch(value):
        raise MovieError("invalid_input")
    return value


def _positive(value: Any, *, native_string: bool = False) -> int:
    if native_string and isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,9}", value):
        value = int(value)
    if type(value) is not int or not 0 < value <= 2_147_483_647:
        raise MovieError("invalid_input")
    return value


def _base(value: str) -> str:
    if not isinstance(value, str) or len(value) > 1000 or any(ord(c) < 33 for c in value):
        raise MovieError("invalid_input")
    try:
        parsed = urlsplit(value)
        valid_port = parsed.port is None or 0 < parsed.port <= 65535
    except ValueError:
        raise MovieError("invalid_input") from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or not valid_port
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or "\\" in value
        or "%" in parsed.path
        or "//" in parsed.path
        or any(p in {".", ".."} for p in parsed.path.split("/"))
    ):
        raise MovieError("invalid_input")
    return str(httpx.URL(value.rstrip("/").removesuffix("/api/v1")))


def _secret(value: str) -> None:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 512
        or any(ord(c) < 33 or ord(c) > 126 for c in value)
    ):
        raise MovieError("invalid_input")


@dataclass(frozen=True, slots=True)
class MovieConnections:
    enabled: bool = False
    riven_url: str = field(default="", repr=False)
    riven_api_key: str = field(default="", repr=False)
    seerr_url: str = field(default="", repr=False)
    seerr_api_key: str = field(default="", repr=False)
    plex_url: str = field(default="", repr=False)
    plex_token: str = field(default="", repr=False)
    plex_movies_section_id: int | None = None
    plex_machine_id: str = ""
    seerr_enabled: bool = False
    tmdb_api_key: str = field(default="", repr=False)
    tmdb_enabled: bool = False
    # Saved, but this server's master key cannot open them: not the same as "not set up".
    unreadable: bool = False

    @property
    def refusal(self) -> str:
        """Why these connections cannot be used, as a ``MovieError`` code."""
        return "connections_unreadable" if self.unreadable else "disabled"

    @property
    def has_seerr(self) -> bool:
        return self.enabled or self.seerr_enabled

    @property
    def can_seerr(self) -> bool:
        return self.enabled or self.seerr_enabled or self.tmdb_enabled

    def __post_init__(self) -> None:
        if (
            type(self.enabled) is not bool
            or type(self.seerr_enabled) is not bool
            or type(self.tmdb_enabled) is not bool
        ):
            raise MovieError("invalid_input")
        if self.enabled:
            for value in (self.riven_url, self.seerr_url, self.plex_url):
                _base(value)
            for value in (self.riven_api_key, self.seerr_api_key, self.plex_token):
                _secret(value)
            if self.plex_movies_section_id is not None:
                _positive(self.plex_movies_section_id)
            if self.plex_machine_id and not re.fullmatch(
                r"[A-Za-z0-9_-]{1,128}", self.plex_machine_id
            ):
                raise MovieError("invalid_input")
        elif self.seerr_enabled:
            _base(self.seerr_url)
            _secret(self.seerr_api_key)
        if self.tmdb_enabled:
            _secret(self.tmdb_api_key)


def _text(value: Any, maximum: int, *, required: bool = False) -> str | None:
    if value is None and not required:
        return None
    if (
        not isinstance(value, str)
        or len(value) > maximum
        or any(ord(c) < 32 and c not in "\n\t\r" for c in value)
    ):
        raise MovieError("invalid_metadata")
    value = re.sub(r"https?://\S+", "[link omitted]", value).strip()
    if not value:
        if required:
            raise MovieError("invalid_metadata")
        return None
    return value


def _art(value: Any, size: str) -> str | None:
    if (
        not isinstance(value, str)
        or len(value) > 200
        or not re.fullmatch(r"/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)", value)
    ):
        return None
    return f"https://image.tmdb.org/t/p/{size}{value}"


def _genre_rows(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) > 50:
        raise MovieError("invalid_metadata")
    result, seen = [], set()
    for row in value:
        if not isinstance(row, dict):
            raise MovieError("invalid_metadata")
        genre_id = _positive(row.get("id"))
        if genre_id in seen:
            raise MovieError("invalid_metadata")
        seen.add(genre_id)
        result.append({"id": genre_id, "name": _text(row.get("name"), 80, required=True)})
    return result


def _year(value: Any) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            value = datetime.strptime(value, "%Y-%m-%d").year
        except ValueError:
            raise MovieError("invalid_metadata") from None
    if type(value) is not int or not 1870 <= value <= 2200:
        raise MovieError("invalid_metadata")
    return value


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _time(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else None
    except (ValueError, AttributeError):
        return None


def _outcome(code: str) -> str:
    if code in {
        "provider_restricted",
        "no_eligible_results",
        "investigation_exhausted",
        "anime_movie",
        "backend_failed",
        "copy_removed",
    }:
        return "unavailable"
    if code == "search_complete":
        return "requested"
    if code in {"requested", "searching", "acquiring", "verifying", "ready"}:
        return code
    if code in {
        "plex_not_found",
        "plex_identity_mismatch",
        "plex_library_mismatch",
        "invalid_plex_metadata",
        "english_audio_not_selected",
        "edition_mismatch",
        "resolution_unknown",
        "video_codec_unknown",
        "verification_expired",
        "file_changed",
    }:
        return "verifying"
    return "deferred"


def _riven_state(value: Any) -> tuple[str, str]:
    name = re.sub(r"[ _.-]", "", value).lower() if isinstance(value, str) else ""
    code = {
        "requested": "requested",
        "indexed": "requested",
        "unknown": "backend_state_unknown",
        "scraping": "searching",
        "scraped": "search_complete",
        "searching": "searching",
        "downloading": "acquiring",
        "downloaded": "acquiring",
        "acquiring": "acquiring",
        "symlinked": "verifying",
        "completed": "verifying",
        "partiallycompleted": "verifying",
        "failed": "backend_failed",
        "unavailable": "no_eligible_results",
        "notfound": "no_eligible_results",
        "restricted": "provider_restricted",
        "blacklisted": "provider_restricted",
        "unreleased": "unreleased",
        "paused": "paused",
    }.get(name, "unknown_backend_state")
    return _outcome(code), code


@dataclass(frozen=True, slots=True)
class _PlexFile:
    fingerprint: str
    plex_key: str
    part_key: str = field(repr=False)
    resolution: str | None = None
    selected_audio: str | None = None
    edition: str | None = None
    eligibility_code: str | None = None
