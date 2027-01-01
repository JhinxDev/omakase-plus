"""Opt-in Apple TV qualification with read-only catalog and playback access."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import time
from collections import OrderedDict, deque
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from omakase.plus import (
    avatar,
    cloud_progress,
    connections,
    households,
    local_library,
    native_watch_credit,
)
from omakase.plus import native_tv_devices as devices
from omakase.plus import web_playback_store as store
from omakase.plus.anime_synopsis import cached_synopsis
from omakase.plus.artwork_delivery import optimized_artwork
from omakase.plus.auth import authenticate_session
from omakase.plus.catalog_completion import (
    credit_movie_completion,
    credit_tv_completion,
    note_playback_started,
)
from omakase.plus.connections import private_connections_enabled
from omakase.plus.db import _connect_runtime
from omakase.plus.debrid_anime import (
    DebridTitleSource,
    revalidate_anime,
)
from omakase.plus.debrid_anime import (
    resolve_anime as resolve_debrid_anime,
)
from omakase.plus.debrid_catalog import (
    movie_ids as debrid_movie_ids,
)
from omakase.plus.debrid_catalog import (
    resolve_catalog as resolve_debrid_catalog,
)
from omakase.plus.debrid_catalog import (
    revalidate_catalog as revalidate_debrid_catalog,
)
from omakase.plus.debrid_catalog import (
    tv_episode_ids as debrid_tv_episode_ids,
)
from omakase.plus.debrid_catalog import (
    tv_ids as debrid_tv_ids,
)
from omakase.plus.debrid_library import (
    DebridLibrary,
    DebridLibraryError,
    account_binding,
    account_token,
    playback_provider,
)
from omakase.plus.debrid_stream import DebridMedia, DebridStreams, subtitle_cache_key
from omakase.plus.deps import get_db
from omakase.plus.direct_stream import (
    DirectError,
    DirectStream,
    RefreshedOrigin,
    container_of,
    open_direct,
)
from omakase.plus.direct_stream import source_for as direct_source_for
from omakase.plus.history_artwork import (
    EpisodeArtworkUnavailable,
    anime_series_metadata,
    episode_artwork,
)
from omakase.plus.language_policy import LANGUAGES, normalize_language
from omakase.plus.middleware import get_current_user, require_user
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_ENGINES as _PLAYBACK_DIAGNOSTIC_ENGINES,
)
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_ITEM_STATUSES as _PLAYBACK_DIAGNOSTIC_ITEM_STATUSES,
)
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_MAX_EVENTS as _PLAYBACK_DIAGNOSTIC_MAX_EVENTS,
)
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_MAX_RANGES as _PLAYBACK_DIAGNOSTIC_MAX_RANGES,
)
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_MAX_RATE as _PLAYBACK_DIAGNOSTIC_MAX_RATE,
)
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_MAX_SECONDS as _PLAYBACK_DIAGNOSTIC_MAX_SECONDS,
)
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_MAX_TEXT as _PLAYBACK_DIAGNOSTIC_MAX_TEXT,
)
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_MEDIA_ID as _PLAYBACK_DIAGNOSTIC_MEDIA_ID,
)
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_SCHEMA as _PLAYBACK_DIAGNOSTIC_SCHEMA,
)
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_TRANSPORTS as _PLAYBACK_DIAGNOSTIC_TRANSPORTS,
)
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_TRIGGERS as _PLAYBACK_DIAGNOSTIC_TRIGGERS,
)
from omakase.plus.native_tv.diagnostics import (
    _PLAYBACK_DIAGNOSTIC_URL as _PLAYBACK_DIAGNOSTIC_URL,
)
from omakase.plus.native_tv.diagnostics import (
    _diagnostic_event as _diagnostic_event,
)
from omakase.plus.native_tv.diagnostics import (
    _diagnostic_number as _diagnostic_number,
)
from omakase.plus.native_tv.diagnostics import (
    _diagnostic_range as _diagnostic_range,
)
from omakase.plus.native_tv.diagnostics import (
    _diagnostic_text as _diagnostic_text,
)
from omakase.plus.native_tv.diagnostics import (
    _format_playback_diagnostic as _format_playback_diagnostic,
)
from omakase.plus.native_tv.diagnostics import (
    playback_diagnostic_fields as playback_diagnostic_fields,
)
from omakase.plus.native_tv_compatible import NativeCompatibleStream
from omakase.plus.native_tv_compatible import eligible as native_compatible_eligible
from omakase.plus.native_tv_hls import NativeHLS
from omakase.plus.native_tv_hls import eligible as native_hls_eligible
from omakase.plus.native_tv_library import (
    anime_artwork_id,
    collection,
    episode_image_identity,
    episodes,
    next_watch_path,
    personal_plex_movies,
    playback_monitor,
    tv_episode_page_seasons,
)
from omakase.plus.posters import PosterUnavailable, banner_bytes, poster_bytes
from omakase.plus.product_views import saved_watchlist
from omakase.plus.providers import playback as playback_providers
from omakase.plus.request_limits import bounded_form_route
from omakase.plus.tv_service import plain
from omakase.plus.web_playback_admission import Admission, Busy
from omakase.plus.web_playback_catalog import (
    catalog_target,
    personal_scope,
    resolve_catalog_source,
    revalidate_catalog_source,
    revalidate_remote_catalog_source,
)
from omakase.plus.web_playback_context import normalize_skip_segments
from omakase.plus.web_playback_delivery import DeliveryError, open_local, open_part
from omakase.plus.web_playback_navigation import enabled as playback_enabled
from omakase.plus.web_playback_source import (
    PlaybackSourceError,
    fresh_source_transaction,
    resolve_anime_source,
    revalidate_remote_source,
    revalidate_source,
)
from omakase.plus.web_security import require_csrf

PAGE = "/native-tv-test"
API = "/api/native-tv-test/v1"
LIBRARY_PAGE = "/native-tv-library"
DEVICES_PAGE = "/settings/devices"
DEVICE_PATH = "/plus" + DEVICES_PAGE
PAIRING_COOKIE = "omakase_device_pairing"
RESULT_COOKIE = "omakase_device_result"
LIBRARY_API = API + "/library"
COOKIE = "omakase_tv_test_media"
CODE_TTL = 300
PASS_TTL = 1200
LIBRARY_TTL = 3600
LIBRARY_MEDIA_TTL = 43200
NO_STORE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}


class NativeTitleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["anime", "movie", "tv"]
    title_id: str = Field(pattern=r"^(?:tt[0-9]{7,10}|[1-9][0-9]{0,9})$")


ANIME = re.compile(r"/plus/watch/([1-9][0-9]{0,17})/([0-9]{1,4})")
_LOG = logging.getLogger(__name__)
MOVIE = re.compile(r"/plus/watch/title/movie/(tt[0-9]{7,10})")
TV = re.compile(r"/plus/watch/title/tv/([1-9][0-9]{0,9})/([0-9]{1,3})/([1-9][0-9]{0,3})")
CLOUD = "/plus/watch/cloud/"


def _origin():
    try:
        value = urlsplit(os.getenv("OMAKASE_NATIVE_TV_ORIGIN", ""))
        if (
            value.scheme == "https"
            and value.hostname
            and value.username is None
            and value.password is None
            and value.path in {"", "/"}
            and not value.query
            and not value.fragment
            and (value.port is None or 1 <= value.port <= 65535)
        ):
            return f"https://{value.netloc.lower()}"
    except ValueError:
        pass
    return None


def native_tv_test_enabled():
    return (
        private_connections_enabled()
        and playback_enabled()
        and os.getenv("OMAKASE_NATIVE_TV_TEST", "") == "1"
        and _origin() is not None
    )


def _guard():
    if not native_tv_test_enabled():
        raise HTTPException(404, "Apple TV test unavailable", headers=NO_STORE)


def native_tv_library_enabled():
    return native_tv_test_enabled() and os.getenv("OMAKASE_NATIVE_TV_LIBRARY") == "1"


def _library_guard(request):
    _https(request)
    if not native_tv_library_enabled():
        raise HTTPException(404, "Apple TV library unavailable", headers=NO_STORE)


def _https(request):
    # The ASGI server must trust its configured ingress, rather than
    # accepting an arbitrary client-supplied X-Forwarded-Proto header.
    if f"{request.url.scheme}://{request.url.netloc.lower()}" != _origin():
        raise HTTPException(404, "Apple TV test unavailable", headers=NO_STORE)


def _digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _own_cloud_copy(source) -> bool:
    """Is the viewer playing from their own Real-Debrid account, not a file on this server?"""
    return (
        isinstance(source, DebridTitleSource)
        and source.cloud.account != local_library.LOCAL_ACCOUNT
    )


def _hls_database():
    return closing(_connect_runtime())


def resume_device_pairing(request):
    code = devices.normalized_code(request.cookies.get(PAIRING_COOKIE, ""))
    if code and native_tv_library_enabled():
        response = RedirectResponse(f"{DEVICE_PATH}?code={code}", status_code=303, headers=NO_STORE)
        response.delete_cookie(PAIRING_COOKIE, path="/plus", secure=True, httponly=True)
        return response
    return None


@dataclass(repr=False)
class TestPass:
    source: object
    browser_session: str
    target: store.ResolvedTarget
    title: str
    expires: float
    token_digest: str = field(default="")
    library_key: str | None = None
    hls: NativeHLS | NativeCompatibleStream | DebridMedia | None = None
    last_source_check: float = 0
    anime_monitor_id: int | None = None
    resume_cursor: tuple[int, float] | None = None
    resume_receipt: tuple[int, float, float] | None = None
    resume_last_save: float | None = None
    resume_barrier: int = 0
    # The last checkpoint that lost to a newer position. It and older ones stay refused.
    resume_refused_seq: int = 0
    watch_credited: bool = False
    # Set when the client asked for the original file itself. The pass then has no
    # generated timeline at all: the client plays provider ranges directly.
    direct: DirectStream | None = None
    engine: str = ""
    # Set when this library pass is served by the bounded native HLS timeline
    # that AVPlayer plays with Apple's own controls.
    native_key: str = ""
    native_subtitle_key: str = ""

    def native_entry(self):
        return DebridMedia(
            b"", (), subtitle_key=self.native_subtitle_key, native_key=self.native_key
        )


@dataclass(frozen=True)
class _WatchCredit:
    """The result of projecting one completion into durable history.

    Movie and television completions are plain SQL and carry no tracker intent.
    An anime completion goes through the typed watch ingest and may carry an
    outbox row. Both shapes answer ``outbox_id`` so the caller never has to know
    which kind it credited; before this type the caller read ``outbox_id`` from a
    bool and raised AttributeError at the 85 percent checkpoint.
    """

    outbox_id: int | None = None


def _credit_movie_completion(db, target, stamp):
    if credit_movie_completion(db, target, stamp, source="apple_tv"):
        return _WatchCredit()
    return None


def _credit_tv_completion(db, target, stamp):
    if credit_tv_completion(db, target, stamp, source="apple_tv"):
        return _WatchCredit()
    return None


def _completion_fraction(grant, position):
    duration = grant.target.duration_seconds
    if duration <= 0:
        return None
    fraction = min(1.0, max(0.0, position / duration))
    return fraction if fraction >= 0.85 else None


def _credit_native_projection(db, grant, *, position, observed_at):
    """Project a movie or television completion inside the caller's transaction.

    These are plain SQL writes, so they must join the source transaction that
    already saved the resume checkpoint. When they ran after that block, a request
    teardown could roll the history back while the credited flag stayed set, which
    is how a completion was lost for good.
    """
    fraction = _completion_fraction(grant, position)
    if fraction is None:
        return None
    stamp = datetime.fromtimestamp(observed_at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if grant.target.domain == "movie":
        return _credit_movie_completion(db, grant.target, stamp)
    if grant.target.domain == "tv":
        return _credit_tv_completion(db, grant.target, stamp)
    return None


def _credit_recorded(db, intent):
    """Credit one durable intent through the typed watch ingest.

    The event key is recorded with the intent, so the ingest deduplicates a replay
    and this stays idempotent no matter how often it is retried.
    """
    from omakase.plus.watch.models import WatchEvent
    from omakase.plus.watch.service import WatchServiceError, ingest_watch_event

    event = WatchEvent.progress(
        source="apple_tv",
        episode=intent.episode_number,
        event_key=intent.event_key,
        playback_fraction=intent.playback_fraction,
        confidence="exact",
    )
    try:
        result = ingest_watch_event(
            db,
            user_id=intent.user_id,
            monitor_id=intent.monitor_id,
            event=event,
            observed_at=intent.observed_at,
        )
    except WatchServiceError:
        attempts = native_watch_credit.note_failure(
            db, intent.id, detail="watch ingest rejected", now=int(time.time())
        )
        _LOG.warning(
            "native credit stage=ingest code=rejected intent=%s attempt=%s", intent.id, attempts
        )
        return None
    except Exception:
        attempts = native_watch_credit.note_failure(
            db, intent.id, detail="watch ingest failed", now=int(time.time())
        )
        _LOG.warning(
            "native credit stage=ingest code=failed intent=%s attempt=%s", intent.id, attempts
        )
        return None
    outbox_id = getattr(result, "outbox_id", None)
    native_watch_credit.settle(db, intent.id, outbox_id=outbox_id, now=int(time.time()))
    return _WatchCredit(outbox_id=outbox_id)


def _credit_native_anime(db, grant, *, position, observed_at):
    """Record and credit an anime completion that is not already recorded."""
    fraction = native_watch_credit.completion_fraction(grant.target.duration_seconds, position)
    if fraction is None:
        return None
    stamp = datetime.fromtimestamp(observed_at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    intent_id = native_watch_credit.record(
        db, grant, fraction=fraction, observed_at=stamp, now=int(time.time())
    )
    db.commit()
    if intent_id is None:
        return None
    intent = native_watch_credit.load(db, intent_id)
    if intent is not None and native_watch_credit.retry_due(intent, now=int(time.time())):
        return _credit_recorded(db, intent)
    return None


def _credit_native_watch(db, grant, *, position, observed_at):
    """Project a completion of any kind. Used where no source transaction is held."""
    credited = _credit_native_projection(db, grant, position=position, observed_at=observed_at)
    if credited is not None:
        return credited
    return _credit_native_anime(db, grant, position=position, observed_at=observed_at)


async def _replay_credit(db, grant, *, intent=None):
    """Retry an outstanding anime credit at a natural boundary.

    The audit's loss path was a retry that returned success without retrying. Any
    checkpoint, close or next-episode transition now gives a failed credit another
    bounded attempt.
    """
    if getattr(grant, "watch_credited", False):
        return None
    recorded = intent or native_watch_credit.for_target(db, grant.target)
    if recorded is not None and recorded.status == native_watch_credit.STATUS_CREDITED:
        grant.watch_credited = True
        return
    if recorded is not None and native_watch_credit.retry_due(recorded, now=int(time.time())):
        credited = _credit_recorded(db, recorded)
        if credited is not None:
            grant.watch_credited = True
            await _deliver_tracker_outbox(db, credited)


def _schedule_account_credits_replay(db, credited_list):
    """Deliver outbound tracker outbox entries in the background after playback opens."""
    if not credited_list or os.getenv("OMAKASE_PLUS_REVIEW_MODE", "").lower() == "true":
        return None

    async def _runner():
        for credited in credited_list:
            await _deliver_tracker_outbox(db, credited)

    try:
        return asyncio.create_task(_runner())
    except RuntimeError:
        return None


async def _replay_account_credits(db, actor, *, current=None, background=False):
    """Drain a bounded batch for the authenticated account at playback boundaries."""
    pending = []
    try:
        for intent in native_watch_credit.outstanding(db, actor, now=int(time.time())):
            if current and intent.id == current.id:
                continue
            credited = _credit_recorded(db, intent)
            if background:
                if credited is not None:
                    pending.append(credited)
            else:
                await _deliver_tracker_outbox(db, credited)
    except (sqlite3.Error, ValueError):
        _LOG.warning("native credit stage=account_replay code=failed")
    if background and pending:
        _schedule_account_credits_replay(db, pending)


async def _deliver_tracker_outbox(db, credited):
    if credited is None or credited.outbox_id is None:
        return
    if os.getenv("OMAKASE_PLUS_REVIEW_MODE", "").lower() == "true":
        return
    from omakase.plus.db import worker_connection
    from omakase.plus.watch.anilist_sync import process_tracker_outbox

    def _run():
        with worker_connection(db) as connection:
            process_tracker_outbox(connection, outbox_id=credited.outbox_id)

    try:
        await asyncio.to_thread(_run)
    except Exception:
        _LOG.warning("native credit stage=tracker_sync code=failed")


def _playback_languages(grant, streams=None):
    if isinstance(grant.hls, DebridMedia):
        job = streams.subtitles.get(grant.hls.subtitle_key) if streams is not None else None
        audio, subtitles = (), (job.tracks if job is not None else ())
    elif isinstance(grant.hls, NativeHLS):
        audio, subtitles = grant.hls.audio, grant.hls.subtitles
    elif isinstance(grant.hls, NativeCompatibleStream):
        # Plex's compatible stream chooses the audio; only indexed text tracks are enumerated.
        audio, subtitles = (), (track.stream for track in grant.hls.tracks)
    else:
        indexed = [
            track
            for track in getattr(grant.source, "streams", ())
            if track.container_index is not None
        ]
        audio = [
            track
            for track in indexed
            if track.kind == "audio" and track.codec in {"aac", "ac3", "eac3"}
        ]
        subtitles = [
            track
            for track in indexed
            if track.kind == "subtitle" and track.codec in {"mov_text", "tx3g"}
        ]

    def labels(tracks):
        return list(
            dict.fromkeys(
                LANGUAGES[language]
                for track in tracks
                if (language := normalize_language(track.language, observation=True))
            )
        )[:4]

    return {
        name: names
        for name, tracks in (("audio_languages", audio), ("subtitle_languages", subtitles))
        if (names := labels(tracks))
    }


def _media_information(source, *, direct=None, timeline=None):
    """Use playback's existing file and stream evidence without issuing a new probe."""
    original = getattr(source, "cloud", source)
    if direct is not None:
        container = direct.source.container
        size = direct.source.size
    else:
        container = getattr(original, "container", "") or container_of(
            getattr(original, "title", "")
        )
        size = getattr(original, "size", None) or getattr(original, "part_size", None)
    video = getattr(timeline, "video_codec", None) or getattr(original, "video_codec", None)
    audio = [track.codec for track in getattr(timeline, "audios", ())]
    if not audio:
        audio = [getattr(original, "audio_codec", None)]

    def codec(value):
        return (
            value
            if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,39}", value)
            else None
        )

    info = {}
    for key, value in (("container", container), ("video_codec", video)):
        if safe := codec(value):
            info[key] = safe
    if tracks := list(dict.fromkeys(safe for value in audio if (safe := codec(value))))[:4]:
        info["audio_codecs"] = tracks
    dims = tuple(
        getattr(timeline, key, None) or getattr(original, key, None) for key in ("width", "height")
    )
    if all(type(value) is int and 0 < value <= 16384 for value in dims):
        info["width"], info["height"] = dims
    if type(size) is int and 0 < size <= 10**13:
        info["file_bytes"] = size
    return info


# --- Apple TV playback diagnostic shape -------------------------------------
#
# The qualification build posts structured fields instead of a free-form
# message. The route used to log a 1000-character message string, and its
# redaction only recognized the direct-stream request path, so a provider URL
# with a credential in its path could survive. Validate the shape here and log
# only values rebuilt from the allowlist, never the submitted dictionary.


class ResumeCheckpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seq: int = Field(strict=True, ge=1, le=100_000)
    position_seconds: float = Field(strict=True, ge=0, le=43_200)


@dataclass(repr=False)
class LibraryGrant:
    actor: int
    browser_session: str
    library_id: str
    expires: float
    last_seen_at: int | None = None
    network_hint: str | None = None


# The shared request model, reduced to the native contract. Browser links and
# provider metadata stay out; only what the TV can render is carried.
_NATIVE_REQUEST_FIELDS = (
    "identity",
    "kind",
    "media_kind",
    "title_id",
    "title",
    "release_year",
    "library_id",
    "season",
    "supported_stages",
    "stage",
    "stage_label",
    "state",
    "label",
    "status_label",
    "detail",
    "category",
    "manual",
    "manual_note",
    "stopped_at",
    "reason",
    "unknown_reason",
    "reason_text",
    "last_checked_at",
    "last_confirmed_at",
    "next_action",
    "can_retry",
    "resolved",
    "removed",
    "candidates_rejected",
    "release_status",
    "next_airing_at",
)

_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def _valid_trailer_id(card):
    if not isinstance(card, dict):
        return None
    raw = card.get("trailer_id")
    if isinstance(raw, str) and _YOUTUBE_ID.fullmatch(raw.strip()):
        return raw.strip()
    trailer = card.get("trailer")
    if isinstance(trailer, dict):
        site = trailer.get("site")
        if site is None or (isinstance(site, str) and site.strip().lower() == "youtube"):
            tid = trailer.get("id")
            if isinstance(tid, str) and _YOUTUBE_ID.fullmatch(tid.strip()):
                return tid.strip()
    return None


def _native_genres(value):
    if not isinstance(value, (list, tuple)):
        return None
    out = []
    for entry in value:
        name = entry.get("name") if isinstance(entry, dict) else entry
        if isinstance(name, str):
            clean = name.strip()
            if clean and clean not in out:
                out.append(clean[:40])
        if len(out) >= 4:
            break
    return out or None


# A request poster is either a native artwork path the paired client already knows
# how to fetch with its bearer token, or a TMDB image URL. Nothing else is emitted.
_NATIVE_POSTER = re.compile(
    r"artwork/[1-9][0-9]{0,17}/poster"
    r"|https://image\.tmdb\.org/t/p/(?:w[0-9]{2,4}|original)/[A-Za-z0-9_-]{1,96}\.(?:jpg|png|webp)"
)


def native_request_status(status):
    """Project one shared request model onto the Apple TV contract.

    Both clients read the same model, so the TV keeps the same stage timeline and
    the same honest unknown reason. Stage entries are reduced to their own bounded
    shape, and a missing or malformed entry is dropped rather than guessed.
    """
    if not isinstance(status, dict):
        return None
    payload = {key: status.get(key) for key in _NATIVE_REQUEST_FIELDS if key in status}
    payload["can_check"] = bool(status.get("can_check"))
    progress = status.get("progress")
    if isinstance(progress, dict):
        ready = progress.get("ready")
        expected = progress.get("expected")
        if type(ready) is int and type(expected) is int and expected > 0:
            payload["episodes_ready"] = max(0, ready)
            payload["episodes_expected"] = expected
    stages = []
    for entry in status.get("stages") or ():
        if not isinstance(entry, dict) or not entry.get("stage"):
            continue
        stages.append(
            {
                "stage": entry["stage"],
                "label": entry.get("label") or "",
                "state": entry.get("state") or "unknown",
                "occurred_at": entry.get("occurred_at"),
            }
        )
    payload["stages"] = stages
    poster = status.get("poster")
    payload["poster"] = (
        poster if isinstance(poster, str) and _NATIVE_POSTER.fullmatch(poster) else None
    )
    fallback = status.get("fallback_search")
    if isinstance(fallback, dict):
        payload["fallback_search"] = {
            key: fallback[key]
            for key in ("headline", "outcome", "checked_at", "found", "eligible")
            if key in fallback
        }
    transfer = status.get("fallback_transfer")
    if isinstance(transfer, dict):
        payload["fallback_transfer"] = {
            key: transfer[key] for key in ("state", "headline") if key in transfer
        }
    return payload


def _anime_episode_artwork_target(card):
    """Map a Home anime episode card's web artwork URL to its native target path."""
    if not isinstance(card, dict) or card.get("episode_artwork"):
        return None
    artwork = card.get("artwork")
    raw_landscape = artwork.get("landscape") if isinstance(artwork, dict) else None
    if not isinstance(raw_landscape, str):
        return None
    anime_ep = re.fullmatch(
        r"/plus/series/artwork/anime/([1-9][0-9]{0,9})/([1-9][0-9]{0,4})",
        urlsplit(raw_landscape).path,
    )
    if not anime_ep:
        return None
    ep_info = card.get("episode") if isinstance(card.get("episode"), dict) else {}
    ep_season = ep_info.get("season")
    if not isinstance(ep_season, int) or isinstance(ep_season, bool):
        ep_season = card.get("season")
    season_num = ep_season if isinstance(ep_season, int) and not isinstance(ep_season, bool) else 1
    return f"episode-artwork/anime/{anime_ep.group(1)}/{max(1, season_num)}/{anime_ep.group(2)}"


def create_native_tv_test_router(
    templates,
    context_factory,
    *,
    resolve_anime=resolve_anime_source,
    local_anime=revalidate_source,
    remote_anime=revalidate_remote_source,
    transport=None,
    clock=time.monotonic,
    hls_database=_hls_database,
    subtitle_root=None,
    native_root=None,
):
    router = APIRouter(
        route_class=bounded_form_route(2048, "Apple TV test request too large", guard=_guard)
    )
    codes: dict[str, TestPass] = {}
    passes: dict[str, TestPass] = {}
    pairing_codes: dict[str, LibraryGrant] = {}
    pairing_links: dict[int, str] = {}
    libraries: dict[str, LibraryGrant] = {}
    rejected_codes: dict[str, deque[float]] = {}
    pairing_attempts: dict[str, deque[float]] = {}

    def _rate_bucket(
        buckets: dict[str, deque[float]], request: Request, now: float
    ) -> deque[float]:
        key = request.client.host if request.client else "unknown"
        for client_key in list(buckets):
            bucket = buckets[client_key]
            while bucket and bucket[0] <= now - 60:
                bucket.popleft()
            if not bucket:
                del buckets[client_key]
        if key not in buckets and len(buckets) >= 4096:
            oldest = min(buckets, key=lambda k: buckets[k][-1])
            del buckets[oldest]
        return buckets.setdefault(key, deque())

    # Native HLS reads video, separate audio, and captions in parallel and
    # can fetch multiple windows within one minute of repeated seeks.
    admission = Admission(clock, read_rate_limit=360)
    artwork_slots = asyncio.Semaphore(16)
    episode_extract_slots = asyncio.Semaphore(4)
    hls_slots = asyncio.Semaphore(2)
    cloud_library = DebridLibrary(transport, clock)
    cloud_streams = DebridStreams(
        transport,
        clock,
        subtitle_root=subtitle_root,
        native_root=native_root,
    )
    resolved_cache = OrderedDict()
    preload_tasks = {}
    subtitle_prewarm_tasks = {}
    warm_paths = set()
    background_tasks: set[asyncio.Task] = set()

    def track_background(task):
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)
        return task

    # Open stamp and native key per served media id, for the first-media phase.
    media_open = {}

    def phase_clock(opened):
        """Milliseconds since one open began, as whole integers.

        Contract for ``NativePlan.phases``: every value is milliseconds measured
        from the same ``opened`` stamp, taken before the pass is opened, so a whole
        open and each phase's share are readable from one line. ``open`` is the
        anchor and is always 0. ``grant`` is when the pass was issued.
        ``first_media`` is written only after a media GET returned bytes: a HEAD,
        an empty body or a failed request is never first playable media. The
        client's own time to first playing frame is measured on the client
        (PlaybackSession.clientPlayingMilliseconds), not inferred here.
        """

        def stamp():
            return round((time.monotonic() - opened) * 1000)

        return stamp

    def pass_is_served(entry):
        """True when something can actually be playing on this pass.

        A pass with no native timeline (direct, legacy HLS, part) serves while it
        is unexpired. A native pass serves only while its media plan exists: an
        unexpired grant whose plan was already reclaimed has nothing to play, so it
        must not keep expensive subtitle work parked until pass expiry.
        """
        native_key = getattr(entry, "native_key", "") if entry is not None else ""
        if not native_key:
            return True
        return cloud_streams.native.peek(native_key) is not None

    def any_pass_served():
        # The subtitle gate follows the passes that are actually being served.
        # A late close, an idle sweep or a failed start for one media id cannot
        # therefore unpark expensive subtitle work for another live pass.
        now = clock()
        for grant in tuple(passes.values()):
            if grant.expires > now and pass_is_served(grant):
                return True
        for entry in tuple(cloud_streams.passes.values()):
            if entry.expires > now and pass_is_served(entry):
                return True
        return False

    cloud_streams.subtitles.bind_playback_probe(any_pass_served)

    def plan_state(entry):
        """Report whether this pass still owns a live native media plan.

        Idle reclamation is kept: the plan is still swept after its abandon
        window. What changes is that a valid viewer is told the stream needs
        reopening, instead of learning it from a failed segment. This is kept
        distinct from a revoked pass (401/404) and from a replaced copy (the
        reopen answers with a different media identity).
        """
        native_key = getattr(entry, "native_key", "") if entry is not None else ""
        if not native_key:
            return "live"
        # peek, never get: a status check must not refresh the abandon stamp and
        # keep an idle plan alive forever.
        return "live" if cloud_streams.native.peek(native_key) is not None else "expired"

    async def close_hls(job):
        if isinstance(job, DebridMedia):
            return
        try:
            await job.close()
        finally:
            hls_slots.release()

    def drop_pass(media_id):
        grant = passes.pop(media_id, None)
        if grant is not None:
            if grant.native_key:
                cloud_streams.native.close(grant.native_key)
            if grant.hls:
                return track_background(asyncio.create_task(close_hls(grant.hls)))
        return None

    def drop_device_passes(device_key):
        """End every pass this device holds, cloud and library alike.

        A revoked credential used to leave its cloud passes registered until
        their own TTL, which kept a spool and a subtitle hold alive for a device
        that could no longer check them. Both registries are owned here.
        """
        for media_id, grant in tuple(passes.items()):
            if grant.library_key == device_key:
                drop_pass(media_id)
        for media_id, entry in tuple(cloud_streams.passes.items()):
            if entry.binding == device_key:
                cloud_streams.drop_pass(media_id)

    def prune():
        for registry in (codes, pairing_codes, libraries):
            for key, grant in tuple(registry.items()):
                if grant.expires <= clock():
                    del registry[key]
        for actor, code in tuple(pairing_links.items()):
            if _digest(code) not in pairing_codes:
                del pairing_links[actor]
        for key, grant in tuple(passes.items()):
            if grant.expires <= clock():
                drop_pass(key)

    def revoke(actor):
        for key, grant in tuple(codes.items()):
            if grant.target.user_id == actor:
                del codes[key]
        for key, grant in tuple(passes.items()):
            if grant.target.user_id == actor and grant.library_key is None:
                drop_pass(key)

    def revoke_library(actor, *, all_devices=False):
        active_keys = {key for key, grant in libraries.items() if grant.actor == actor}
        for registry in (pairing_codes, libraries):
            for key, grant in tuple(registry.items()):
                if grant.actor == actor:
                    del registry[key]
        for key in active_keys:
            drop_device_passes(key)
        if all_devices:
            for key, grant in tuple(passes.items()):
                if grant.target.user_id == actor and grant.library_key is not None:
                    drop_pass(key)
            for media_id, entry in tuple(cloud_streams.passes.items()):
                if entry.user_id == actor:
                    cloud_streams.drop_pass(media_id)

    def device_rows(db, actor, *, shared=False):
        rows = []
        entries = (
            devices.for_household_owner(db, actor) if shared else devices.for_account(db, actor)
        )
        for row in entries:
            grant = LibraryGrant(
                row["user_id"], row["browser_session"], row["library_id"], clock() + 1
            )
            try:
                library_scope(db, grant, renew=False)
            except HTTPException:
                continue
            rows.append(
                {
                    "reference": None if shared else devices.device_reference(row["token_digest"]),
                    "name": row["display_name"],
                    "kind": row["device_kind"],
                    "label": devices.DEVICE_LABELS[row["device_kind"]],
                    "member": row["member_name"] if shared else None,
                    "member_id": row["user_id"] if shared else None,
                    "shared": shared or row["shared_household_id"] is not None,
                    "expiry": datetime.fromtimestamp(row["expires_at"], timezone.utc),
                    "last_seen": (
                        datetime.fromtimestamp(row["last_seen_at"], timezone.utc)
                        if row["last_seen_at"] is not None
                        else None
                    ),
                    "network": row["network_hint"],
                    "temporary": False,
                }
            )
        if shared:
            return rows
        for key, grant in libraries.items():
            if grant.actor != actor:
                continue
            try:
                library_scope(db, grant, renew=False)
            except HTTPException:
                continue
            rows.append(
                {
                    "reference": devices.device_reference(key),
                    "name": "Apple TV",
                    "kind": "apple-tv",
                    "label": devices.DEVICE_LABELS["apple-tv"],
                    "expiry": datetime.fromtimestamp(
                        time.time() + grant.expires - clock(), timezone.utc
                    ),
                    "last_seen": (
                        datetime.fromtimestamp(grant.last_seen_at, timezone.utc)
                        if grant.last_seen_at is not None
                        else None
                    ),
                    "network": grant.network_hint,
                    "temporary": True,
                }
            )
        return rows

    def account_device_key(db, actor, reference):
        return next(
            (
                row["token_digest"]
                for row in devices.for_account(db, actor)
                if devices.device_reference(row["token_digest"]) == reference
            ),
            None,
        )

    def disconnect_device(db, actor, reference):
        key = account_device_key(db, actor, reference)
        if key is not None:
            devices.revoke(db, actor, key=key)
        else:
            key = next(
                (
                    key
                    for key, grant in libraries.items()
                    if grant.actor == actor and devices.device_reference(key) == reference
                ),
                None,
            )
            if key is None:
                return False
            del libraries[key]
        drop_device_passes(key)
        return True

    def library_scope(db, grant, *, renew: bool = True):
        # A paired device in use keeps its approving browser session alive; the
        # session's own absolute lifetime still bounds it.
        authenticated, _ = authenticate_session(db, grant.browser_session, renew=renew)
        if authenticated != grant.actor or grant.expires <= clock():
            raise HTTPException(401, "Apple TV library link expired", headers=NO_STORE)
        try:
            scope = personal_scope(db, grant.actor)
        except (ValueError, households.HouseholdError):
            raise HTTPException(401, "Apple TV library link expired", headers=NO_STORE) from None
        if scope.library_id != grant.library_id:
            raise HTTPException(401, "Apple TV library link expired", headers=NO_STORE)
        return scope

    def library_for_key(db, key):
        grant = libraries.get(key)
        if grant is not None and grant.expires > clock():
            return grant
        row = devices.lookup(db, key)
        if row and row["user_id"] is not None:
            return LibraryGrant(
                row["user_id"],
                row["browser_session"],
                row["library_id"],
                clock() + row["remaining"],
                last_seen_at=row["last_seen_at"],
            )
        return None

    def library_key(request):
        _library_guard(request)
        header = request.headers.get("Authorization", "")
        match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", header)
        if not match:
            raise HTTPException(401, "Apple TV library link expired", headers=NO_STORE)
        return _digest(match[1])

    def observe_device(request, db, key, grant):
        seen_at = int(time.time())
        if (
            grant.last_seen_at is not None
            and seen_at - grant.last_seen_at < devices.ACTIVITY_INTERVAL
        ):
            return
        # Honor only the ASGI server's configured proxy boundary.
        network = devices.network_hint(request.client.host) if request.client else None
        if key in libraries:
            grant.last_seen_at = seen_at
            grant.network_hint = network
        else:
            devices.record_activity(db, key, seen_at=seen_at, network=network)

    def active_library(request, db):
        key = library_key(request)
        prune()
        grant = library_for_key(db, key)
        if grant is None:
            raise HTTPException(401, "Apple TV library link expired", headers=NO_STORE)
        scope = library_scope(db, grant)
        observe_device(request, db, key, grant)
        return key, grant, scope

    def requested_scope(request, db):
        key, grant, personal = active_library(request, db)
        library_id = request.query_params.get("library_id")
        if library_id in (None, personal.library_id):
            return key, grant, personal
        try:
            if households.feature_enabled() and re.fullmatch(r"[0-9a-f]{32}", library_id):
                scope = households.resolve_scope(db, viewer_id=grant.actor, library_id=library_id)
                if scope.kind == "household":
                    return key, grant, scope
        except households.HouseholdError:
            pass
        raise HTTPException(404, "Apple TV library unavailable", headers=NO_STORE)

    def cloud_token(db, scope):
        if scope.kind != "personal" or scope.viewer_id != scope.operational_owner_id:
            raise HTTPException(403, "Cloud files use your personal library", headers=NO_STORE)
        token = account_token(db, scope.viewer_id)
        if not token:
            connections.require_readable(db, scope.viewer_id, "realdebrid")
        return token

    def require_readable_source(db, scope):
        """Answer like an unreachable provider: an empty list looks like a lost library.

        Lists of a shared library come from Omakase alone, so an empty one really is empty.
        """
        if scope.kind == "personal":
            playback_providers.select_to_play(db, scope.viewer_id)

    def check_cloud(db, entry):
        if entry is None or not native_tv_library_enabled():
            raise HTTPException(404, "Cloud playback expired", headers=NO_STORE)
        grant = library_for_key(db, entry.binding)
        if (
            grant is None
            or grant.actor != entry.user_id
            or account_binding(account_token(db, grant.actor)) != entry.source.account
        ):
            raise HTTPException(404, "Cloud playback expired", headers=NO_STORE)
        library_scope(db, grant)

    async def cloud_catalog(request, db, scope, offset, *, q="", folder=None):
        token = cloud_token(db, scope)
        if not token:
            return {"items": [], "next_offset": None}
        try:
            rows = (
                await cloud_library.files(token, folder)
                if folder is not None
                else await cloud_library.entries(token, query=q)
            )
        except DebridLibraryError as error:
            raise HTTPException(error.status, str(error), headers=NO_STORE) from None
        _, _, current = requested_scope(request, db)
        if not secrets.compare_digest(token, cloud_token(db, current)):
            raise HTTPException(403, "Real-Debrid connection changed", headers=NO_STORE)
        return {
            "items": [row.payload() for row in rows[offset : offset + 30]],
            "next_offset": offset + 30 if offset + 30 < len(rows) else None,
        }

    def checked(db, grant):
        source, actor = grant.source, grant.target.user_id
        authenticated, _ = authenticate_session(db, grant.browser_session, renew=False)
        if authenticated != actor or grant.expires <= clock():
            raise HTTPException(404, "Apple TV pass expired", headers=NO_STORE)
        if grant.hls and not isinstance(grant.hls, DebridMedia):
            eligible = (
                native_compatible_eligible
                if isinstance(grant.hls, NativeCompatibleStream)
                else native_hls_eligible
            )
            if not eligible(source):
                raise HTTPException(404, "Apple TV stream unavailable", headers=NO_STORE)
        if grant.library_key is not None:
            library = (
                library_for_key(db, grant.library_key) if native_tv_library_enabled() else None
            )
            if library is None or (library.actor, library.browser_session) != (
                actor,
                grant.browser_session,
            ):
                raise HTTPException(404, "Apple TV pass expired", headers=NO_STORE)
        try:
            if source._scope.kind == "household" and not households.feature_enabled():
                raise ValueError("Household playback is disabled")
            households.revalidate_scope(db, source._scope)
            if isinstance(source, DebridTitleSource):
                if playback_provider(db, actor) == "plex":
                    raise ValueError("Playback source changed")
                if source.cloud.account == local_library.LOCAL_ACCOUNT:
                    if local_library.resolve_local_uri(source.cloud.direct) is None:
                        raise ValueError("Local media file unavailable")
                elif source.domain in {"movie", "tv"}:
                    revalidate_debrid_catalog(db, source)
                else:
                    revalidate_anime(db, source)
            elif (
                grant.library_key
                and source._scope.kind == "personal"
                and playback_provider(db, actor) in {"realdebrid", "local"}
            ):
                raise ValueError("Playback source changed")
            elif grant.target.domain in {"movie", "tv"}:
                revalidate_catalog_source(db, source)
            else:
                local_anime(db, source)
        except (ValueError, households.HouseholdError):
            raise HTTPException(
                404, "Apple TV copy no longer available", headers=NO_STORE
            ) from None

    def admission_rejected(error):
        return HTTPException(
            429, str(error), headers=NO_STORE | {"Retry-After": str(error.retry_after)}
        )

    def acquire(kind, actor, media=None):
        try:
            return admission.acquire(kind, actor, media)
        except Busy as error:
            raise admission_rejected(error) from None

    def page(request, user, **context):
        return templates.TemplateResponse(
            request,
            "native_tv_test.html",
            {**context_factory(request, user, active_page="library"), **context},
            headers=NO_STORE,
        )

    async def exact_source(db, scope, path):
        actor = scope.viewer_id
        if match := ANIME.fullmatch(path):
            episode = int(match[2])
            monitor = playback_monitor(db, scope, match[1])
            if not monitor or episode > 5000 or (episode == 0) != (monitor["format"] == "MOVIE"):
                raise ValueError("Episode unavailable")
            source = await resolve_anime(
                db,
                actor_user_id=actor,
                library_id=scope.library_id,
                anilist_id=monitor["anilist_id"],
                season_number=monitor["season_number"] or 0,
                episode_number=episode,
                media_version=None,
                transport=transport,
            )
            return source, monitor["title"]
        if match := MOVIE.fullmatch(path):
            domain, canonical, season, episode = "movie", match[1], 0, 0
        elif match := TV.fullmatch(path):
            domain, canonical, season, episode = "tv", match[1], int(match[2]), int(match[3])
            if int(canonical) > 2_147_483_647 or season > 200 or episode > 1000:
                raise ValueError("Episode unavailable")
        else:
            raise ValueError("Unsupported watch page")
        catalog, _ = catalog_target(db, scope, domain, canonical, season, episode)
        source = await resolve_catalog_source(
            db,
            scope=scope,
            domain=domain,
            canonical_id=canonical,
            season=season,
            episode=episode,
            media_version=None,
            transport=transport,
        )
        return source, catalog["title"]

    async def details_for_path(db, scope, path):
        if match := ANIME.fullmatch(path):
            episode = int(match[2])
            monitor = playback_monitor(db, scope, match[1])
            if not monitor or episode > 5000 or (episode == 0) != (monitor["format"] == "MOVIE"):
                raise ValueError("Episode unavailable")
            episode_title = f"Episode {episode}"
            summary = ""
            try:
                source = await resolve_anime(
                    db,
                    actor_user_id=scope.viewer_id,
                    library_id=scope.library_id,
                    anilist_id=monitor["anilist_id"],
                    season_number=monitor["season_number"] or 0,
                    episode_number=episode,
                    media_version=None,
                    transport=transport,
                )
            except Exception:
                # A Real-Debrid-only episode may not have a Plex copy. Keep the
                # details panel useful with the series synopsis instead of 404.
                source = None
            if source is not None:
                episode_title = getattr(source, "episode_name", "") or episode_title
                summary = getattr(source, "episode_summary", "") or ""
            if not summary and monitor["anilist_id"]:
                try:
                    summary = cached_synopsis(db, monitor["anilist_id"])["description"]
                except Exception:
                    summary = ""
            artwork = (
                f"episode-artwork/anime/{match[1]}/{monitor['season_number']}/{episode}"
                if monitor["season_number"] and episode
                else None
            )
            return {
                "title": monitor["title"],
                "episode_title": episode_title,
                "episode_number": episode or None,
                "note": f"Episode {episode}" if episode else "",
                "summary": summary,
                "artwork": artwork,
            }
        if match := MOVIE.fullmatch(path):
            catalog, _ = catalog_target(db, scope, "movie", match[1], 0, 0)
            return {
                "title": catalog["title"],
                "episode_title": "",
                "episode_number": None,
                "note": str(catalog.get("year") or ""),
                "summary": catalog.get("overview") or "",
                "artwork": None,
            }
        if match := TV.fullmatch(path):
            canonical, season, episode = match[1], int(match[2]), int(match[3])
            if int(canonical) > 2_147_483_647 or season > 200 or episode > 1000:
                raise ValueError("Episode unavailable")
            catalog, episode_row = catalog_target(db, scope, "tv", canonical, season, episode)
            metadata = json.loads(episode_row["episode_json"])
            return {
                "title": catalog["title"],
                "episode_title": metadata.get("title")
                or metadata.get("name")
                or f"Episode {episode}",
                "episode_number": episode,
                "note": f"S{season} E{episode}",
                "summary": plain(metadata.get("overview"))[:650]
                if metadata.get("overview")
                else "",
                "artwork": f"episode-artwork/tv/{canonical}/{season}/{episode}",
            }
        raise ValueError("Unsupported watch page")

    async def _call_source(fn, *args, need_transcode: bool = True):
        params = inspect.signature(fn).parameters.values()
        supports = any(
            param.kind is inspect.Parameter.VAR_KEYWORD
            or (
                param.name == "need_transcode"
                and param.kind
                in (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            )
            for param in params
        )
        if supports:
            return await fn(*args, need_transcode=need_transcode)
        return await fn(*args)

    async def resolve_debrid_path(db, scope, path, *, need_transcode: bool = True):
        mode = playback_provider(db, scope.viewer_id) if scope.kind == "personal" else "plex"
        if mode == "local":
            resolved = None
            if match := ANIME.fullmatch(path):
                monitor = db.execute(
                    "SELECT * FROM media_monitors WHERE user_id=? AND id=?",
                    (scope.viewer_id, int(match[1])),
                ).fetchone()
                if monitor is None:
                    return None
                ep = int(match[2])
                resolved = local_library.resolve_local_title(db, scope, "anime", match[1], 0, ep)
                is_film = (
                    ep == 0 or monitor["format"] == "MOVIE" or monitor["season_number"] is None
                )
                domain = "anime-film" if is_film else "anime"
                key = str(monitor["anilist_id"])
                s = 0 if is_film else int(monitor["season_number"] or 1)
                e = 0 if is_film else ep
                locator = (int(match[1]), resolved[1].path) if resolved else None
            elif match := MOVIE.fullmatch(path):
                resolved = local_library.resolve_local_title(db, scope, "movie", match[1], 0, 0)
                domain, key, s, e = "movie", match[1], 0, 0
                locator = resolved[1].path if resolved else None
            elif match := TV.fullmatch(path):
                season, episode = int(match[2]), int(match[3])
                if int(match[1]) <= 2_147_483_647 and season <= 200 and episode <= 1000:
                    resolved = local_library.resolve_local_title(
                        db, scope, "tv", match[1], season, episode
                    )
                    domain, key, s, e = "tv", match[1], season, episode
                    locator = resolved[1].path if resolved else None
            if resolved is None:
                return None
            cloud_src, _local_file = resolved
            return (
                DebridTitleSource(scope, domain, key, s, e, cloud_src, cloud_src.identity, locator),
                cloud_src.title,
            )
        if match := ANIME.fullmatch(path):
            return await _call_source(
                resolve_debrid_anime,
                db,
                scope,
                int(match[1]),
                int(match[2]),
                cloud_library,
                need_transcode=need_transcode,
            )
        if match := MOVIE.fullmatch(path):
            return await _call_source(
                resolve_debrid_catalog,
                db,
                scope,
                "movie",
                match[1],
                0,
                0,
                cloud_library,
                need_transcode=need_transcode,
            )
        if match := TV.fullmatch(path):
            season, episode = int(match[2]), int(match[3])
            if int(match[1]) <= 2_147_483_647 and season <= 200 and episode <= 1000:
                return await _call_source(
                    resolve_debrid_catalog,
                    db,
                    scope,
                    "tv",
                    match[1],
                    season,
                    episode,
                    cloud_library,
                    need_transcode=need_transcode,
                )
        return None

    async def debrid_source(db, scope, path, *, use_cache=False, need_transcode: bool = True):
        cache_key = (scope.viewer_id, path)
        if use_cache:
            cached = resolved_cache.get(cache_key)
            if cached is not None and cached[0] > clock():
                resolved_cache.move_to_end(cache_key)
                return cached[1]
        result = await resolve_debrid_path(db, scope, path, need_transcode=need_transcode)
        if use_cache and result is not None and need_transcode:
            resolved_cache[cache_key] = (clock() + 150, result)
            while len(resolved_cache) > 16:
                resolved_cache.popitem(last=False)
        return result

    def schedule_path_warm(scope, path):
        if not isinstance(path, str) or not path or path in warm_paths:
            return
        if not (ANIME.fullmatch(path) or MOVIE.fullmatch(path) or TV.fullmatch(path)):
            return
        warm_paths.add(path)

        async def warm():
            try:
                with hls_database() as connection:
                    candidate = await debrid_source(connection, scope, path, use_cache=True)
                    if candidate:
                        await cloud_streams.prepare(candidate[0].cloud, wait_first=False)
            except (
                DebridLibraryError,
                TimeoutError,
                households.HouseholdError,
                sqlite3.Error,
                OSError,
            ):
                return
            finally:
                warm_paths.discard(path)

        track_background(asyncio.create_task(warm()))

    def schedule_preload(key, grant):
        if grant.engine == "direct" or key in preload_tasks:
            return
        scope = grant.source._scope
        source = grant.source
        monitor = grant.anime_monitor_id

        async def warm():
            try:
                with hls_database() as connection:
                    path = next_watch_path(connection, source, anime_monitor_id=monitor)
                    if path is None:
                        return
                    candidate = await debrid_source(connection, scope, path, use_cache=True)
                    if candidate:
                        await cloud_streams.prepare(candidate[0].cloud, wait_first=False)
            except (
                DebridLibraryError,
                TimeoutError,
                households.HouseholdError,
                sqlite3.Error,
                OSError,
            ):
                return
            finally:
                preload_tasks.pop(key, None)

        preload_tasks[key] = asyncio.create_task(warm())

    def test_pass(source, title, actor, session, ttl, library_key=None, *, hls=False):
        if library_key:
            supported = hls or (
                source.container == "mp4"
                and source.video_codec in {"h264", "hevc"}
                and source.audio_codec in {"aac", "ac3", "eac3"}
            )
        else:
            supported = (source.container, source.video_codec, source.audio_codec) == (
                "mp4",
                "h264",
                "aac",
            )
        if not supported:
            raise ValueError("For this test choose a title with an H.264/AAC MP4 copy.")
        target = store.ResolvedTarget(
            actor,
            source._scope.library_id,
            source.canonical_id if hasattr(source, "canonical_id") else str(source.anilist_id),
            source.season_number,
            source.episode_number,
            source.media_version,
            source.duration_ms / 1000,
            domain=getattr(source, "domain", "anime"),
        )
        return TestPass(
            source, session, target, str(title)[:120], clock() + ttl, library_key=library_key
        )

    @router.post(PAGE)
    async def issue(request: Request, user=Depends(require_user), db=Depends(get_db)):
        _https(request)
        form = await request.form()
        require_csrf(request, str(form.get("csrf_token", "")))
        path, library = str(form.get("watch_path", "")), str(form.get("library_id", ""))
        release = acquire("start", user.id)
        try:
            async with asyncio.timeout(12):
                scope = personal_scope(db, user.id)
                if library and library != scope.library_id:
                    raise ValueError("Personal titles only")
                source, title = await exact_source(db, scope, path)
            try:
                grant = test_pass(
                    source, title, user.id, request.cookies["omakase_session"], CODE_TTL
                )
            except ValueError as error:
                return page(request, user, error=str(error))
            checked(db, grant)
        except (ValueError, TimeoutError, households.HouseholdError):
            return page(
                request,
                user,
                error="That exact copy could not be opened from your personal library.",
            )
        finally:
            release()
        prune()
        revoke(user.id)
        if len(codes) + len(passes) >= 32:
            raise HTTPException(429, "Try again when another test pass expires", headers=NO_STORE)
        code = secrets.token_hex(10).upper()
        codes[_digest(code)] = grant
        return page(request, user, code=code, test_title=grant.title, server=_origin())

    @router.post(PAGE + "/revoke")
    async def revoke_browser(request: Request, user=Depends(require_user)):
        _https(request)
        form = await request.form()
        require_csrf(request, str(form.get("csrf_token", "")))
        revoke(user.id)
        return page(request, user, revoked=True)

    async def take_code(request, registry):
        now = clock()
        bucket = _rate_bucket(rejected_codes, request, now)
        if len(bucket) >= 12:
            raise HTTPException(429, "Try again shortly", headers=NO_STORE | {"Retry-After": "60"})
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            body = None
        code = body.get("code") if isinstance(body, dict) and set(body) == {"code"} else None
        prune()
        grant = (
            registry.pop(_digest(code), None)
            if isinstance(code, str) and re.fullmatch(r"[0-9A-F]{20}", code)
            else None
        )
        if grant is None:
            bucket.append(now)
            raise HTTPException(404, "Apple TV code unavailable", headers=NO_STORE)
        return grant

    def _debrid_file_key(source, target, *, anime_monitor_id: int | None = None) -> str | None:
        if not isinstance(source, DebridTitleSource):
            return None
        if target.domain in {"movie", "tv"}:
            return (
                f"named:{target.domain}:{target.canonical_id}"
                f":{target.season_number}:{target.episode_number}"
            )
        monitor_id = anime_monitor_id or (
            source.locator[0] if isinstance(source.locator, tuple) and source.locator else None
        )
        if monitor_id is None:
            return None
        ep = target.episode_number if target.domain == "anime" else 0
        return f"named:anime:{monitor_id}:0:{ep}"

    def media_reply(db, grant, ttl, *, next_path=None):
        token, media_id = secrets.token_urlsafe(32), secrets.token_hex(16)
        target = grant.target
        previous = store.get_resume(db, target=target)
        grant.resume_barrier = store.resume_watch_barrier(db, target)
        position = 0
        barrier_cleared = False
        if previous is not None:
            grant.resume_cursor = (previous["revision"], previous["updated_at"])
            if store.native_resume_barrier(db, target) in (None, grant.resume_barrier):
                position = previous["position_seconds"]
            else:
                barrier_cleared = True
        if (
            position == 0
            and not barrier_cleared
            and (
                file_key := _debrid_file_key(
                    grant.source, target, anime_monitor_id=grant.anime_monitor_id
                )
            )
        ):
            if saved := cloud_progress.get_position(db, target.user_id, file_key):
                position = saved["position_seconds"]
        if isinstance(grant.hls, DebridMedia) and position > 0:
            cloud_streams.warm_position(grant.hls, position)
        resume_sync = grant.library_key is not None and bool(
            re.fullmatch(r"[a-f0-9]{64}", getattr(grant.source, "source_identity", "") or "")
        )
        episode_metadata = {
            key: value
            for key in ("episode_name", "episode_summary")
            if target.episode_number and (value := getattr(grant.source, key, ""))
        }
        native_plan = cloud_streams.native.peek(grant.native_key) if grant.native_key else None
        timeline = getattr(native_plan, "timeline", None)
        media_info = _media_information(grant.source, direct=grant.direct, timeline=timeline)
        intro = None
        if target.episode_number and grant.direct is None:
            chapters = getattr(timeline, "intro", None)
            if chapters is not None and 0 <= chapters[0] < chapters[1] < target.duration_seconds:
                intro = {"start_seconds": chapters[0], "end_seconds": chapters[1]}
            elif getattr(grant.source, "_skip_evidence", None):
                intro = next(
                    (
                        {"start_seconds": row["start_seconds"], "end_seconds": row["end_seconds"]}
                        for row in normalize_skip_segments(grant.source)["segments"]
                        if row["kind"] == "intro" and row["end_seconds"] < target.duration_seconds
                    ),
                    None,
                )
        response = JSONResponse(
            {
                "title": grant.title,
                "media_id": media_id,
                "media_token": token,
                "media_format": "direct"
                if grant.direct is not None
                else ("hls" if grant.hls or grant.native_key else "mp4"),
                **(
                    {
                        "media_url": f"/plus{API}/direct/{media_id}/{token}",
                        "direct": {
                            "bytes": grant.direct.source.size,
                            "container": grant.direct.source.container,
                            "etag": grant.direct.source.version,
                        },
                    }
                    if grant.direct is not None
                    else {}
                ),
                **(
                    {"media_playlist": "vod"}
                    if grant.native_key
                    or isinstance(grant.hls, (NativeCompatibleStream, DebridMedia))
                    else {}
                ),
                "expires_in": ttl,
                "duration_seconds": target.duration_seconds,
                "position_seconds": position if 0 < position < target.duration_seconds else 0,
                **({"access_check": True} if grant.library_key is not None else {}),
                **episode_metadata,
                **_playback_languages(grant, cloud_streams),
                **({"media_info": media_info} if media_info else {}),
                **({"intro": intro} if intro else {}),
                **(
                    {
                        "resume_sync": True,
                        "resume_updated_at": previous["updated_at"] if previous else None,
                    }
                    if resume_sync
                    else {}
                ),
                **({"next_watch_path": next_path} if next_path else {}),
                **(
                    {
                        "resume_scope": hashlib.sha256(
                            f"household:{_origin()}:{target.library_id}:{target.user_id}".encode()
                        ).hexdigest()
                    }
                    if grant.source._scope.kind == "household"
                    else {}
                ),
                "identity": {
                    "library_id": target.library_id,
                    "domain": target.domain,
                    "canonical_id": target.canonical_id,
                    "season_number": target.season_number,
                    "episode_number": target.episode_number,
                    "media_version": target.media_version,
                },
            },
            headers=NO_STORE,
        )
        grant.expires, grant.token_digest = clock() + ttl, _digest(token)
        passes[media_id] = grant
        store.upsert_native_hold(
            db,
            media_id=media_id,
            target=target,
            expires_at=time.time() + ttl,
            own_copy=_own_cloud_copy(grant.source),
        )
        db.commit()
        if grant.hls or grant.direct or grant.native_key:
            asyncio.get_running_loop().call_later(ttl, drop_pass, media_id)
        return response

    @router.post(API + "/redeem")
    async def redeem(request: Request, db=Depends(get_db)):
        _https(request)
        grant = await take_code(request, codes)
        checked(db, grant)
        return media_reply(db, grant, PASS_TTL)

    @router.get(LIBRARY_PAGE)
    @router.get(DEVICES_PAGE)
    async def paired_devices(request: Request, user=Depends(get_current_user), db=Depends(get_db)):
        _library_guard(request)
        code = devices.normalized_code(request.query_params.get("code", ""))
        if user is None:
            if "text/html" not in request.headers.get("accept", "").lower():
                raise HTTPException(401, "Authentication required", headers=NO_STORE)
            response = RedirectResponse("/plus/login", status_code=303, headers=NO_STORE)
            if code:
                response.set_cookie(
                    PAIRING_COOKIE,
                    code,
                    max_age=devices.PAIRING_TTL,
                    path="/plus",
                    secure=True,
                    httponly=True,
                    samesite="lax",
                )
            return response
        if request.url.path == "/plus" + LIBRARY_PAGE:
            target = f"{DEVICE_PATH}?code={code}" if code else DEVICE_PATH
            return RedirectResponse(target, status_code=303, headers=NO_STORE)
        prune()
        context = context_factory(request, user, active_page="settings")
        manual_code = pairing_links.get(user.id)
        pending = pairing_codes.get(_digest(manual_code)) if manual_code else None
        if pending and pending.browser_session == request.cookies["omakase_session"]:
            context["invitation"] = f"{_origin()}#library-{manual_code}"
        result = request.cookies.get(RESULT_COOKIE, "")
        rows = device_rows(db, user.id)
        membership = (
            db.execute(
                """SELECT member.display_name, member.role, library.name
               FROM household_memberships AS member JOIN libraries AS library ON library.id=member.library_id
               WHERE member.user_id=? AND member.state='active' AND library.state='active'""",
                (user.id,),
            ).fetchone()
            if context.get("households_enabled")
            else None
        )
        is_household_owner = membership is not None and membership["role"] == "owner"
        shared_rows = device_rows(db, user.id, shared=True) if is_household_owner else []
        shared_by_member = {}
        for device in shared_rows:
            shared_by_member.setdefault(device["member_id"], []).append(device)
        context.update(
            device_code=f"{code[:4]}-{code[4:]}" if code else "",
            devices=rows,
            device_owner=(context.get("display_name") or "").strip(),
            device_household=membership,
            household_device_groups=list(shared_by_member.values()),
            household_device_count=len(shared_rows),
            is_household_owner=is_household_owner,
            device_result=result,
        )
        response = templates.TemplateResponse(
            request, "native_tv_library.html", context, headers=NO_STORE
        )
        if result:
            response.delete_cookie(RESULT_COOKIE, path=DEVICE_PATH, secure=True, httponly=True)
        return response

    @router.post(LIBRARY_PAGE)
    @router.post(DEVICES_PAGE)
    async def pair_browser(request: Request, user=Depends(require_user), db=Depends(get_db)):
        _library_guard(request)
        form = await request.form()
        require_csrf(request, str(form.get("csrf_token", "")))
        action = form.get("action")
        prune()
        browser_session = request.cookies["omakase_session"]
        if action == "issue":
            previous = pairing_links.pop(user.id, None)
            if previous:
                pairing_codes.pop(_digest(previous), None)
            if len(pairing_codes) + len(libraries) >= 32:
                raise HTTPException(429, "Try again when another TV link expires", headers=NO_STORE)
            scope = personal_scope(db, user.id)
            code = secrets.token_hex(10).upper()
            pairing_codes[_digest(code)] = LibraryGrant(
                user.id,
                browser_session,
                scope.library_id,
                clock() + CODE_TTL,
            )
            pairing_links[user.id] = code
            result = "issued"
        elif action == "approve":
            scope = personal_scope(db, user.id)
            device_kind = devices.approve(
                db,
                code=str(form.get("device_code", "")),
                actor=user.id,
                browser_session=browser_session,
                library_id=scope.library_id,
                display_name=str(form.get("device_name", "")),
            )
            if not device_kind:
                result = "invalid"
            elif device_kind == "apple-tv":
                result = "linked"
            else:
                result = device_kind.replace("-", "_") + "_linked"
        elif action == "disconnect":
            reference = str(form.get("device_reference", ""))
            disconnected = disconnect_device(db, user.id, reference)
            result = "disconnected" if disconnected else "missing"
        elif action == "rename":
            reference = str(form.get("device_reference", ""))
            key = account_device_key(db, user.id, reference)
            renamed = key is not None and devices.rename(
                db, user.id, key, str(form.get("device_name", ""))
            )
            result = "renamed" if renamed else "missing"
        elif action in {"share", "unshare"} and households.feature_enabled():
            reference = str(form.get("device_reference", ""))
            key = account_device_key(db, user.id, reference)
            share = action == "share"
            changed = key is not None and devices.set_household_sharing(
                db, user.id, key, share=share
            )
            result = ("shared" if share else "unshared") if changed else "share_unavailable"
        elif action == "revoke":
            revoke_library(user.id, all_devices=True)
            devices.revoke(db, user.id)
            result = "revoked"
        else:
            raise HTTPException(400, "Choose a device action", headers=NO_STORE)
        response = RedirectResponse(DEVICE_PATH, status_code=303, headers=NO_STORE)
        response.set_cookie(
            RESULT_COOKIE,
            result,
            max_age=30,
            path=DEVICE_PATH,
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    @router.post(LIBRARY_API + "/redeem")
    async def redeem_library(request: Request, db=Depends(get_db)):
        _library_guard(request)
        grant = await take_code(request, pairing_codes)
        library_scope(db, grant)
        token = secrets.token_urlsafe(32)
        grant.expires = clock() + LIBRARY_TTL
        key = _digest(token)
        libraries[key] = grant
        observe_device(request, db, key, grant)
        return JSONResponse({"token": token, "expires_in": LIBRARY_TTL}, headers=NO_STORE)

    @router.post(LIBRARY_API + "/device")
    async def begin_device(request: Request, db=Depends(get_db)):
        _library_guard(request)
        kind = request.query_params.get("kind", "apple-tv")
        if kind not in devices.DEVICE_LABELS:
            raise HTTPException(422, "Unsupported device kind", headers=NO_STORE)
        now = clock()
        bucket = _rate_bucket(pairing_attempts, request, now)
        if len(bucket) >= 12 or (pairing := devices.begin(db, kind=kind)) is None:
            raise HTTPException(429, "Try again shortly", headers=NO_STORE | {"Retry-After": "60"})
        bucket.append(now)
        token, code = pairing
        return JSONResponse(
            {"device_token": token, "user_code": code, "expires_in": devices.PAIRING_TTL},
            headers=NO_STORE,
        )

    @router.get(LIBRARY_API + "/device")
    async def device_status(request: Request, db=Depends(get_db)):
        _library_guard(request)
        header = request.headers.get("Authorization", "")
        secret = header.removeprefix("Bearer ")
        key = (
            devices.digest(secret)
            if header != secret and devices.DEVICE_SECRET.fullmatch(secret)
            else None
        )
        row = devices.lookup(db, key) if key else None
        if row is None:
            raise HTTPException(401, "Apple TV pairing expired", headers=NO_STORE)
        if row["user_id"] is None:
            return JSONResponse({"pending": True}, status_code=202, headers=NO_STORE)
        grant = LibraryGrant(
            row["user_id"],
            row["browser_session"],
            row["library_id"],
            clock() + row["remaining"],
            last_seen_at=row["last_seen_at"],
        )
        library_scope(db, grant)
        observe_device(request, db, key, grant)
        return JSONResponse({"expires_in": row["remaining"]}, headers=NO_STORE)

    @router.get(LIBRARY_API + "/profile")
    async def linked_profile(request: Request, db=Depends(get_db)):
        _, grant, _ = active_library(request, db)
        identity = avatar.avatar_context(db, grant.actor)
        return JSONResponse(
            {
                "id": str(grant.actor),
                "name": identity["display_name"].strip()[:64] or "Profile",
                "has_avatar": identity["avatar_available"],
            },
            headers=NO_STORE,
        )

    @router.get(LIBRARY_API + "/profile/avatar")
    async def linked_profile_avatar(request: Request, db=Depends(get_db)):
        _, grant, _ = active_library(request, db)
        picture = avatar.get_avatar(db, grant.actor)
        if picture is None:
            raise HTTPException(404, "Profile picture unavailable", headers=NO_STORE)
        return Response(
            picture.image_bytes,
            media_type=picture.content_type,
            headers=NO_STORE | {"X-Content-Type-Options": "nosniff"},
        )

    @router.get(LIBRARY_API + "/catalog")
    async def library_catalog(
        request: Request,
        kind: Literal["anime", "movie", "tv", "cloud"],
        offset: int = 0,
        q: str = Query("", max_length=100),
        view: Literal["collection", "watching", "watched", "watchlist"] = "collection",
        db=Depends(get_db),
    ):
        key, _, scope = requested_scope(request, db)
        if kind == "cloud":
            reply = await cloud_catalog(request, db, scope, max(0, offset), q=q.strip())
            return JSONResponse(reply, headers=NO_STORE)
        try:
            plex_movies = ()
            debrid_movies = ()
            debrid_tv = ()
            debrid_torrents = None
            mode = playback_provider(db, scope.viewer_id) if scope.kind == "personal" else "plex"
            if kind == "anime" and mode == "realdebrid":
                token = account_token(db, scope.viewer_id)
                debrid_torrents, _ = await cloud_library.inventory(token) if token else ({}, {})
                _, _, scope = requested_scope(request, db)
            if kind == "movie" and scope.kind == "personal":
                if mode == "local":
                    debrid_movies = local_library.local_movie_ids(db, scope.viewer_id)
                else:
                    if mode != "realdebrid":
                        plex_movies = await personal_plex_movies(db, scope, transport=transport)
                    if mode != "plex":
                        try:
                            debrid_movies = await debrid_movie_ids(db, scope, cloud_library)
                        except DebridLibraryError:
                            if mode == "realdebrid":
                                raise
                if library_for_key(db, key) is None:
                    raise HTTPException(401, "Apple TV library link expired", headers=NO_STORE)
            if kind == "tv":
                if mode == "local":
                    debrid_tv = local_library.local_tv_ids(db, scope.viewer_id)
                elif mode == "realdebrid":
                    async with asyncio.timeout(8):
                        debrid_tv = await debrid_tv_ids(db, scope, cloud_library)
                    _, _, scope = requested_scope(request, db)
            reply = collection(
                db,
                scope,
                kind,
                max(0, offset),
                q.strip(),
                plex_movies=plex_movies,
                debrid_movies=debrid_movies,
                debrid_only=mode in {"realdebrid", "local"},
                debrid_torrents=debrid_torrents,
                verified_only=True,
                debrid_tv=debrid_tv,
                local_mode=mode == "local",
                view=view,
            )
            if mode == "realdebrid":
                featured = reply.get("featured") or {}
                path = featured.get("featured_path") or featured.get("watch_path")
                schedule_path_warm(scope, path)
        except DebridLibraryError as error:
            raise HTTPException(error.status, str(error), headers=NO_STORE) from None
        except TimeoutError:
            raise HTTPException(503, "Library check timed out", headers=NO_STORE) from None
        except households.HouseholdError:
            raise HTTPException(404, "Apple TV library unavailable", headers=NO_STORE) from None
        if not reply["items"] and view not in {"watched", "watchlist"}:
            require_readable_source(db, scope)
        return JSONResponse(reply, headers=NO_STORE)

    def _native_card_payload(card):
        raw_score = card.get("score")
        score = (
            round(float(raw_score), 1)
            if type(raw_score) in {int, float} and math.isfinite(float(raw_score))
            else None
        )
        episodes = card.get("episodes")
        if type(episodes) is not int:
            episodes = card.get("episode_total") if type(card.get("episode_total")) is int else None
        tmdb_id = card.get("tmdb_id") if type(card.get("tmdb_id")) is int else None
        if tmdb_id is None and card["kind"] == "tv" and str(card["id"]).isdigit():
            tmdb_id = int(card["id"])
        watch_status = card.get("watch_status")
        return {
            "id": str(card["id"]),
            "kind": card["kind"],
            "title": card["title"],
            "poster_url": card.get("poster_url"),
            "backdrop_url": card.get("backdrop_url"),
            "summary": card.get("summary"),
            "request": native_request_status(card.get("request")),
            "can_request": card["can_request"],
            "year": card.get("year") if type(card.get("year")) is int else None,
            "format": card.get("format") if isinstance(card.get("format"), str) else None,
            "episodes": episodes,
            "score": score,
            "score_label": card.get("score_label")
            if isinstance(card.get("score_label"), str)
            else None,
            "genres": _native_genres(card.get("genres")),
            "airing": bool(card["airing"]) if card.get("airing") is not None else None,
            "trailer_id": _valid_trailer_id(card),
            "tmdb_id": tmdb_id,
            "owned": bool(card.get("owned") or card.get("available")),
            "saved": bool(card.get("saved")),
            "watch_status": watch_status
            if isinstance(watch_status, str) and watch_status != "unknown"
            else None,
        }

    def native_catalog_page(page, category):
        # Return only the fields the paired client needs. Browser links and
        # provider-side request metadata are not part of the native contract.
        return JSONResponse(
            {
                "category": category,
                "rows": [
                    {
                        "key": row["key"],
                        "title": row["title"],
                        "cards": [
                            _native_card_payload(card)
                            for card in row["cards"]
                            if "id" in card and "kind" in card
                        ],
                    }
                    for row in page["rows"]
                ],
                "requests": [native_request_status(status) for status in page["requests"]],
                "warnings": [
                    {key: warning[key] for key in ("kind", "label", "detail")}
                    for warning in page.get("warnings", [])
                ],
            },
            headers=NO_STORE,
        )

    @router.get(LIBRARY_API + "/requests")
    async def library_requests(request: Request, db=Depends(get_db)):
        from omakase.plus.for_you import ForYouError, dashboard

        _, _, scope = requested_scope(request, db)
        if scope.kind != "personal":
            raise HTTPException(404, "Personal requests unavailable", headers=NO_STORE)
        try:
            page = await dashboard(db, scope.viewer_id)
        except ForYouError as error:
            raise HTTPException(error.status, error.detail, headers=NO_STORE) from None
        translate = artwork_translator(db, scope)

        def enrich_item(item):
            if not isinstance(item, dict):
                return item
            library_id = request_library_id(db, scope, item)
            return {
                **item,
                "poster": request_poster(db, scope, translate, item),
                "library_id": library_id,
            }

        return JSONResponse(
            {
                "categories": [
                    {
                        "key": category["key"],
                        "title": category["title"],
                        "requests": [
                            native_request_status(enrich_item(item))
                            for item in category["requests"]
                        ],
                    }
                    for category in page["categories"]
                ],
            },
            headers=NO_STORE,
        )

    def request_library_id(db, scope, item):
        if item.get("removed"):
            return None
        ready_enough = bool(item.get("resolved")) or item.get("state") in {
            "ready",
            "in_library",
            "partial",
        }
        if not ready_enough:
            return None
        title_id = str(item.get("title_id") or "")
        kind = item.get("kind")
        if kind == "anime":
            if not re.fullmatch(r"[1-9][0-9]{0,9}", title_id):
                return None
            monitor = db.execute(
                "SELECT id FROM media_monitors WHERE user_id=? AND anilist_id=? ORDER BY id LIMIT 1",
                (scope.viewer_id, int(title_id)),
            ).fetchone()
            return str(monitor[0]) if monitor else None
        if kind == "movie" and re.fullmatch(r"tt[0-9]{7,10}", title_id):
            return title_id
        if kind == "tv" and re.fullmatch(r"[1-9][0-9]{0,9}", title_id):
            return title_id
        return None

    def request_poster(db, scope, translate, item):
        """Map a request's web poster link onto an artwork the paired client can fetch."""
        title_id = str(item.get("title_id") or "")
        if item.get("kind") == "anime":
            return translate(f"/plus/media/{title_id}/poster", "poster")
        return translate(item.get("poster_href"), "poster")

    @router.get(LIBRARY_API + "/home")
    async def library_home(request: Request, db=Depends(get_db)):
        """The same Home read model the web uses, for the paired television.

        One projection for both clients: banner choice, folded Continue Watching
        rows, per-profile layout and artwork all arrive from home_shell.
        """
        from omakase.plus import home_shell

        _, library, scope = requested_scope(request, db)
        try:
            payload = home_shell.projection(db, user_id=library.actor, library_scope=scope)
        except Exception:
            _LOG.warning("native home projection failed actor=%s", library.actor, exc_info=True)
            raise HTTPException(503, "Home is unavailable right now.", headers=NO_STORE) from None
        project_home_artwork(db, scope, payload)
        enrich_home_metadata(db, scope, payload)
        return JSONResponse(payload, headers=NO_STORE)

    def enrich_home_metadata(db, scope, payload):
        """Attach bounded title metadata so tapping any Home card opens rich Title Info."""
        from omakase.plus.native_tv_library import _clean_genres

        owner_id = scope.operational_owner_id if scope.kind == "household" else scope.viewer_id
        viewer_id = scope.viewer_id
        cards = [
            card
            for row in payload.get("rows", ())
            for card in row.get("cards", ())
            if isinstance(card, dict)
        ]
        if not cards:
            return
        anime_raw_ids = sorted(
            {
                int(str(c["title_id"]))
                for c in cards
                if c.get("domain") == "anime" and str(c.get("title_id") or "").isdigit()
            }
        )
        movie_ids = sorted(
            {
                str(c["title_id"])
                for c in cards
                if c.get("domain") == "movie"
                and re.fullmatch(r"tt[0-9]{7,10}", str(c.get("title_id") or ""))
            }
        )
        tv_ids = sorted(
            {
                int(str(c["title_id"]))
                for c in cards
                if c.get("domain") == "tv" and str(c.get("title_id") or "").isdigit()
            }
        )

        anime_meta: dict[int, dict] = {}
        if anime_raw_ids:
            ph = ",".join("?" for _ in anime_raw_ids)
            monitor_by_id: dict[int, dict] = {}
            monitor_by_anilist: dict[int, dict] = {}
            for r in db.execute(
                f"""SELECT id, anilist_id, genres_json, expected_episodes
                    FROM media_monitors
                    WHERE user_id=? AND (id IN ({ph}) OR anilist_id IN ({ph}))
                    ORDER BY id DESC""",
                (owner_id, *anime_raw_ids, *anime_raw_ids),
            ):
                row_dict = dict(r)
                monitor_by_id[int(r["id"])] = row_dict
                monitor_by_anilist.setdefault(int(r["anilist_id"]), row_dict)
            resolved_anilist_ids = sorted(
                set(anime_raw_ids) | {int(m["anilist_id"]) for m in monitor_by_id.values()}
            )
            aid_ph = ",".join("?" for _ in resolved_anilist_ids)
            synopses = {
                int(r["anilist_id"]): str(r["description"] or "")[:650]
                for r in db.execute(
                    f"SELECT anilist_id, description FROM anime_synopses WHERE anilist_id IN ({aid_ph})",
                    resolved_anilist_ids,
                )
            }
            watches_by_monitor: dict[int, dict] = {}
            watches_by_anilist: dict[int, dict] = {}
            for r in db.execute(
                f"""SELECT w.monitor_id, w.anilist_id, w.status, w.progress_episodes, w.episode_total,
                           (SELECT e.score_ten FROM watch_events e
                            WHERE e.user_id=w.user_id AND e.watch_entry_id=w.id
                              AND e.disposition='accepted' AND e.score_ten IS NOT NULL
                            ORDER BY e.id DESC LIMIT 1) AS rating
                    FROM watch_entries w WHERE w.user_id=? AND w.anilist_id IN ({aid_ph})
                    ORDER BY w.updated_at DESC, w.id DESC""",
                (viewer_id, *resolved_anilist_ids),
            ):
                row_dict = dict(r)
                if r["monitor_id"] is not None:
                    watches_by_monitor.setdefault(int(r["monitor_id"]), row_dict)
                watches_by_anilist.setdefault(int(r["anilist_id"]), row_dict)
            for raw_id in anime_raw_ids:
                mon = monitor_by_id.get(raw_id) or monitor_by_anilist.get(raw_id) or {}
                aid = int(mon["anilist_id"]) if mon.get("anilist_id") else raw_id
                w = (
                    (watches_by_monitor.get(raw_id) if raw_id in monitor_by_id else None)
                    or watches_by_anilist.get(aid)
                    or {}
                )
                anime_meta[raw_id] = {
                    "anilist_id": aid,
                    "summary": synopses.get(aid) or None,
                    "genres": _clean_genres(mon.get("genres_json")),
                    "watch_status": w.get("status"),
                    "rating": float(w["rating"]) if w.get("rating") is not None else None,
                    "progress_episodes": w.get("progress_episodes"),
                    "episode_total": w.get("episode_total") or mon.get("expected_episodes"),
                }

        movie_meta: dict[str, dict] = {}
        if movie_ids:
            ph = ",".join("?" for _ in movie_ids)
            genres_by_imdb: dict[str, list[str]] = {}
            for r in db.execute(
                f"SELECT imdb_id, name FROM movie_genres WHERE user_id=? AND imdb_id IN ({ph})",
                (owner_id, *movie_ids),
            ):
                genres_by_imdb.setdefault(str(r["imdb_id"]), []).append(str(r["name"]))
            hist_by_imdb = {
                str(r["imdb_id"]): dict(r)
                for r in db.execute(
                    f"SELECT imdb_id, status, rating FROM movie_history WHERE user_id=? AND imdb_id IN ({ph})",
                    (viewer_id, *movie_ids),
                )
            }
            for r in db.execute(
                f"SELECT imdb_id, tmdb_id, year, overview FROM movie_catalog WHERE user_id=? AND imdb_id IN ({ph})",
                (owner_id, *movie_ids),
            ):
                imdb = str(r["imdb_id"])
                h = hist_by_imdb.get(imdb, {})
                movie_meta[imdb] = {
                    "tmdb_id": r["tmdb_id"],
                    "year": r["year"],
                    "summary": str(r["overview"] or "")[:650] or None,
                    "genres": genres_by_imdb.get(imdb)[:4] or None
                    if genres_by_imdb.get(imdb)
                    else None,
                    "watch_status": h.get("status"),
                    "rating": float(h["rating"]) if h.get("rating") is not None else None,
                }

        tv_meta: dict[int, dict] = {}
        if tv_ids:
            ph = ",".join("?" for _ in tv_ids)
            hist_by_tv = {
                int(r["tmdb_id"]): dict(r)
                for r in db.execute(
                    f"SELECT tmdb_id, status, rating FROM tv_history WHERE user_id=? AND tmdb_id IN ({ph})",
                    (viewer_id, *tv_ids),
                )
            }
            for r in db.execute(
                f"SELECT tmdb_id, metadata_json FROM tv_catalog WHERE user_id=? AND tmdb_id IN ({ph})",
                (owner_id, *tv_ids),
            ):
                tid = int(r["tmdb_id"])
                try:
                    data = json.loads(r["metadata_json"])
                except (TypeError, ValueError):
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                h = hist_by_tv.get(tid, {})
                raw_year = data.get("year")
                year_val = None
                if isinstance(raw_year, int) and not isinstance(raw_year, bool):
                    year_val = raw_year
                elif isinstance(raw_year, str) and raw_year.strip().isdigit():
                    year_val = int(raw_year.strip())
                tv_meta[tid] = {
                    "tmdb_id": tid,
                    "year": year_val,
                    "summary": str(data.get("overview") or "")[:650] or None,
                    "genres": _clean_genres(data.get("genres")),
                    "watch_status": h.get("status"),
                    "rating": float(h["rating"]) if h.get("rating") is not None else None,
                }

        for card in cards:
            domain = card.get("domain")
            key = str(card.get("title_id") or "")
            extra = None
            if domain == "anime" and key.isdigit():
                extra = anime_meta.get(int(key))
            elif domain == "movie":
                extra = movie_meta.get(key)
            elif domain == "tv" and key.isdigit():
                extra = tv_meta.get(int(key))
            if extra:
                for field, value in extra.items():
                    if value is not None:
                        card.setdefault(field, value)

    def artwork_translator(db, scope):
        """Return translate(raw, style): web artwork routes become native artwork targets."""
        from omakase.plus.native_tv_library import _tmdb_image

        memo = {}

        def anime_picture(anilist_id, style):
            if ("anime", anilist_id) not in memo:
                monitor = db.execute(
                    "SELECT id FROM media_monitors WHERE user_id=? AND anilist_id=? ORDER BY id LIMIT 1",
                    (scope.viewer_id, int(anilist_id)),
                ).fetchone()
                key = str(monitor[0]) if monitor else ""
                memo["anime", anilist_id] = key if anime_artwork_id(db, scope, key) else ""
            key = memo["anime", anilist_id]
            return (
                f"artwork/{key}/{'banner' if style == 'landscape' else 'poster'}" if key else None
            )

        def translate(raw, style):
            if not isinstance(raw, str):
                return None
            url = urlsplit(raw)
            if url.scheme or url.netloc:
                return _tmdb_image(raw)
            anime = re.fullmatch(r"/plus/media/([1-9][0-9]{0,9})/(?:banner|poster)", url.path)
            if anime:
                return anime_picture(anime.group(1), style)
            match = re.fullmatch(r"/plus/(movies|tv)/([A-Za-z0-9]+)/artwork", url.path)
            if not match:
                return None
            category, key = match.groups()
            if (category, key) not in memo:
                if category == "movies":
                    row = db.execute(
                        """SELECT poster_url, backdrop_url FROM movie_catalog
                           WHERE user_id=? AND imdb_id=?""",
                        (scope.viewer_id, key),
                    ).fetchone()
                    memo[category, key] = dict(row) if row else {}
                elif key.isascii() and key.isdigit() and len(key) <= 10:
                    row = db.execute(
                        "SELECT metadata_json FROM tv_catalog WHERE user_id=? AND tmdb_id=?",
                        (scope.viewer_id, int(key)),
                    ).fetchone()
                    try:
                        data = json.loads(row[0]) if row else {}
                    except (TypeError, ValueError):
                        data = {}
                    memo[category, key] = data if isinstance(data, dict) else {}
                else:
                    return None
            column = "backdrop_url" if style == "landscape" else "poster_url"
            return _tmdb_image(memo[category, key].get(column))

        return translate

    def project_home_artwork(db, scope, payload):
        """Translate cookie-authenticated web routes into native artwork targets."""
        # The banner shares its pictures with the card it was made from. Each is translated once.
        payload["banner"]["artwork"] = dict(payload["banner"]["artwork"])
        cards = [payload["banner"]]
        cards.extend(card for row in payload["rows"] for card in row["cards"])
        translate = artwork_translator(db, scope)

        for card in cards:
            artwork = card["artwork"]
            key = str(card.get("title_id") or "")
            raw_landscape = artwork.get("landscape")
            if isinstance(raw_landscape, str):
                anime_target = _anime_episode_artwork_target(card)
                if anime_target:
                    card["episode_artwork"] = anime_target
                tv_ep = re.fullmatch(
                    r"/plus/series/artwork/tv/([1-9][0-9]{0,9})/([0-9]{1,3})/([1-9][0-9]{0,4})",
                    urlsplit(raw_landscape).path,
                )
                if tv_ep and not card.get("episode_artwork"):
                    card["episode_artwork"] = (
                        f"episode-artwork/tv/{tv_ep.group(1)}/{tv_ep.group(2)}/{tv_ep.group(3)}"
                    )
            if str(card.get("id") or "").startswith("recent-"):
                # History shows stills that only the web can load. The apps get the series instead.
                series = artwork["poster"] or artwork["landscape"]
                artwork.update(landscape=series, poster=series)
            if card.get("domain") == "anime":
                if card.get("id", "").startswith("watchlist-") and re.fullmatch(
                    r"[1-9][0-9]{0,9}", key
                ):
                    artwork.update(landscape=None, poster=f"watchlist/{key}/poster")
                    continue
                if re.fullmatch(r"[1-9][0-9]{0,17}", key) and anime_artwork_id(db, scope, key):
                    artwork.update(
                        landscape=f"artwork/{key}/banner", poster=f"artwork/{key}/poster"
                    )
                    continue
            for style in ("landscape", "poster"):
                source_art = artwork[style]
                if (
                    style == "landscape"
                    and isinstance(source_art, str)
                    and urlsplit(source_art).path.startswith("/plus/series/artwork/tv/")
                ):
                    source_art = (
                        f"/plus/tv/{key}/artwork?variant=backdrop"
                        if re.fullmatch(r"[1-9][0-9]{0,9}", key)
                        else source_art
                    )
                artwork[style] = translate(source_art, style)

    @router.post(LIBRARY_API + "/home/layout")
    async def library_home_layout(request: Request, db=Depends(get_db)):
        """Edit Home from the remote: move, hide, restore, spotlight or reset one profile."""
        from omakase.plus.home_shell import (
            HomeLayoutError,
            apply_layout_action,
            load_layout,
            save_layout,
            save_spotlight_domain,
        )

        _, library, _ = requested_scope(request, db)
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Choose a Home edit", headers=NO_STORE)
        action = body.get("action") if isinstance(body.get("action"), str) else ""
        target = body.get("target") if isinstance(body.get("target"), str) else ""
        try:
            if action == "spotlight":
                save_spotlight_domain(db, library.actor, target)
                layout = load_layout(db, user_id=library.actor)
            elif action in {"reset", "move-up", "move-down", "add", "remove"}:
                current = load_layout(db, user_id=library.actor)["rows"]
                layout = save_layout(
                    db, library.actor, apply_layout_action(current, action, target)
                )
            elif isinstance(body.get("rows"), list):
                layout = save_layout(db, library.actor, body["rows"])
                if "spotlight_domain" in body:
                    save_spotlight_domain(db, library.actor, body.get("spotlight_domain"))
                    layout = load_layout(db, user_id=library.actor)
            else:
                raise HTTPException(400, "Choose a Home edit", headers=NO_STORE)
        except HomeLayoutError as error:
            raise HTTPException(422, str(error), headers=NO_STORE) from None
        return JSONResponse({"layout": layout}, headers=NO_STORE)

    @router.post(LIBRARY_API + "/home/continue/hide")
    async def library_home_continue_hide(request: Request, db=Depends(get_db)):
        """Hide one Continue Watching card from Home without deleting media or history."""
        from omakase.plus.home_shell import HomeLayoutError, hide_continue_card

        _, library, _ = requested_scope(request, db)
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Choose a Continue Watching item", headers=NO_STORE)
        domain = body.get("domain") if isinstance(body.get("domain"), str) else ""
        card_id = body.get("card_id") if isinstance(body.get("card_id"), str) else ""
        try:
            hide_continue_card(db, library.actor, domain=domain, card_id=card_id)
        except HomeLayoutError as error:
            raise HTTPException(422, str(error), headers=NO_STORE) from None
        return JSONResponse({"ok": True}, headers=NO_STORE)

    @router.get(LIBRARY_API + "/for-you")
    async def native_for_you(
        request: Request, category: Literal["anime", "tv", "movies"], db=Depends(get_db)
    ):
        from omakase.plus.for_you import ForYouError, recommendations

        _, _, scope = requested_scope(request, db)
        if scope.kind != "personal":
            raise HTTPException(404, "Personal recommendations unavailable", headers=NO_STORE)
        try:
            page = await recommendations(db, scope.viewer_id, category)
        except ForYouError as error:
            raise HTTPException(error.status, error.detail, headers=NO_STORE) from None
        return native_catalog_page(page, category)

    @router.get(LIBRARY_API + "/catalog-search")
    async def native_catalog_search(
        request: Request,
        q: str = Query("", max_length=120),
        db=Depends(get_db),
    ):
        from omakase.plus.for_you import ForYouError, search

        _, _, scope = requested_scope(request, db)
        if scope.kind != "personal":
            raise HTTPException(404, "Personal catalog search unavailable", headers=NO_STORE)
        try:
            page = await search(db, scope.viewer_id, q, "all")
        except ForYouError as error:
            headers = dict(NO_STORE)
            if error.retry_after is not None:
                headers["Retry-After"] = str(error.retry_after)
            raise HTTPException(error.status, error.detail, headers=headers) from None
        return native_catalog_page(page, "all")

    @router.post(LIBRARY_API + "/for-you/request")
    async def native_for_you_request(
        request: Request, body: NativeTitleRequest, db=Depends(get_db)
    ):
        from omakase.plus.for_you import ForYouError, submit_request

        _, _, scope = requested_scope(request, db)
        if scope.kind != "personal":
            raise HTTPException(404, "Personal requests unavailable", headers=NO_STORE)
        try:
            result = await submit_request(db, scope.viewer_id, body.kind, body.title_id)
        except ForYouError as error:
            raise HTTPException(error.status, error.detail, headers=NO_STORE) from None
        if result["kind"] != body.kind:
            # An anime found among the TV shows was added to Anime. The apps only accept an
            # answer about the title they asked for, and there is no TV request to check.
            asked = {"kind": body.kind, "title_id": body.title_id, "can_check": False}
            result = {**result, **asked, "identity": f"{body.kind}:{body.title_id}"}
        return JSONResponse(native_request_status(result), headers=NO_STORE)

    @router.post(LIBRARY_API + "/for-you/request/check")
    async def native_for_you_check(request: Request, body: NativeTitleRequest, db=Depends(get_db)):
        from omakase.plus.for_you import ForYouError, refresh_request

        _, _, scope = requested_scope(request, db)
        if scope.kind != "personal":
            raise HTTPException(404, "Personal requests unavailable", headers=NO_STORE)
        try:
            result = await refresh_request(db, scope.viewer_id, body.kind, body.title_id)
        except ForYouError as error:
            raise HTTPException(error.status, error.detail, headers=NO_STORE) from None
        return JSONResponse(native_request_status(result), headers=NO_STORE)

    @router.post(LIBRARY_API + "/track")
    async def native_library_track(request: Request, db=Depends(get_db)):
        from omakase.plus.discover_tracking import save_discover_track

        _, _, scope = requested_scope(request, db)
        if scope.kind != "personal":
            raise HTTPException(404, "Personal tracking unavailable", headers=NO_STORE)
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(400, "Invalid JSON body", headers=NO_STORE) from None
        if not isinstance(body, dict):
            raise HTTPException(400, "Invalid JSON body", headers=NO_STORE)
        status_code, payload = await save_discover_track(db, scope.viewer_id, body)
        return JSONResponse(payload, status_code=status_code, headers=NO_STORE)

    @router.get(LIBRARY_API + "/watchlist")
    async def library_watchlist(request: Request, db=Depends(get_db)):
        _, _, scope = requested_scope(request, db)
        items = []
        if scope.kind == "personal":
            for row in saved_watchlist(db, user_id=scope.viewer_id)[:8]:
                title_id = row["anilist_id"]
                items.append(
                    {
                        "id": str(title_id),
                        "title": row["title"],
                        "note": "Saved to Watchlist",
                        "summary": cached_synopsis(db, title_id)["description_preview"],
                        "watchlist_artwork": True,
                    }
                )
        return JSONResponse({"items": items, "next_offset": None}, headers=NO_STORE)

    @router.get(LIBRARY_API + "/watchlist/all")
    async def library_watchlist_all(request: Request, db=Depends(get_db)):
        from omakase.plus import discover_hub, for_you, posters
        from omakase.plus.product_views import saved_media_watchlist

        _, _, scope = requested_scope(request, db)
        if scope.kind != "personal":
            raise HTTPException(404, "Personal watchlist unavailable", headers=NO_STORE)
        fy_scope = for_you._scope(db, scope.viewer_id)
        rows = []
        anime_cards = []
        for row in saved_watchlist(db, user_id=scope.viewer_id)[:30]:
            aid = int(row["anilist_id"])
            syn = cached_synopsis(db, aid)
            anime_cards.append(
                {
                    "id": aid,
                    "title": row["title"],
                    "backdrop_url": posters.remembered_banner_url(aid),
                    "summary": syn.get("description_preview") or "",
                    "format": "Anime",
                    "owned": False,
                    "saved": True,
                    "watch_status": "planned",
                }
            )
        if anime_cards:
            rows.append(discover_hub._shelf("anime", "Anime", anime_cards))

        movie_cards = []
        movie_ids: set[str] = set()
        for row in saved_media_watchlist(db, user_id=scope.viewer_id, kind="movie")[:30]:
            cid = str(row["canonical_id"])
            movie_ids.add(cid)
            movie_cards.append(
                {
                    "id": cid,
                    "tmdb_id": row.get("media_id"),
                    "title": row["title"],
                    "poster_url": row.get("poster_url"),
                    "backdrop_url": row.get("backdrop_url"),
                    "year": row.get("year"),
                    "format": "Movie",
                    "owned": False,
                    "saved": True,
                    "watch_status": "planned",
                }
            )
        if movie_cards:
            rows.append(discover_hub._shelf("movies", "Movies", movie_cards))

        tv_cards = []
        for row in saved_media_watchlist(db, user_id=scope.viewer_id, kind="tv")[:30]:
            cid = str(row["canonical_id"])
            media_id = row.get("media_id")
            if isinstance(media_id, int):
                tv_cards.append(
                    {
                        "id": media_id,
                        "tmdb_id": media_id,
                        "title": row["title"],
                        "poster_url": row.get("poster_url"),
                        "backdrop_url": row.get("backdrop_url"),
                        "year": row.get("year"),
                        "format": "TV show",
                        "owned": False,
                        "saved": True,
                        "watch_status": "planned",
                    }
                )
        if tv_cards:
            rows.append(discover_hub._shelf("tv", "TV Shows", tv_cards))

        movie_library = (
            await for_you._movie_library(db, fy_scope, candidates=movie_ids) if movie_ids else {}
        )
        projected_rows = for_you._project_shelves(
            db,
            fy_scope,
            rows,
            publication=for_you._publication_reader(db),
            movie_library=movie_library,
        )
        page = {
            "category": "watchlist",
            "rows": projected_rows,
            "requests": [
                card["request"]
                for r in projected_rows
                for card in r["cards"]
                if card["request"] and for_you._active_request(card["request"])
            ],
            "warnings": [],
        }
        return native_catalog_page(page, "watchlist")

    @router.post(LIBRARY_API + "/watchlist/remove")
    async def library_watchlist_remove(request: Request, db=Depends(get_db)):
        from omakase.plus import discover_hub
        from omakase.plus.product_views import remove_media_watchlist

        _, _, scope = requested_scope(request, db)
        if scope.kind != "personal":
            raise HTTPException(404, "Personal watchlist unavailable", headers=NO_STORE)
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(400, "Invalid JSON body", headers=NO_STORE) from None
        if not isinstance(body, dict):
            raise HTTPException(400, "Invalid JSON body", headers=NO_STORE)
        kind = str(body.get("kind") or "").strip().lower()
        if kind == "movies":
            kind = "movie"
        canonical_id = str(body.get("id") or "").strip()
        if kind == "anime":
            if not re.fullmatch(r"[1-9][0-9]{0,9}", canonical_id):
                raise HTTPException(422, "Invalid anime identity", headers=NO_STORE)
            anilist_id = int(canonical_id)
            cursor = db.execute(
                "DELETE FROM anilist_plannings WHERE user_id = ? AND anilist_id = ? "
                "AND NOT EXISTS (SELECT 1 FROM media_monitors "
                "WHERE user_id = ? AND anilist_id = ?)",
                (scope.viewer_id, anilist_id, scope.viewer_id, anilist_id),
            )
            db.commit()
            discover_hub.invalidate_tracker_cache(scope.viewer_id)
            return JSONResponse(
                {"status": "ok", "removed": cursor.rowcount > 0},
                headers=NO_STORE,
            )
        if kind == "movie":
            if not re.fullmatch(r"tt[0-9]{7,10}", canonical_id):
                raise HTTPException(422, "Invalid movie identity", headers=NO_STORE)
            removed = remove_media_watchlist(
                db, user_id=scope.viewer_id, kind="movie", canonical_id=canonical_id
            )
            discover_hub.invalidate_screen_cache(scope.viewer_id, "movies")
            return JSONResponse({"status": "ok", "removed": removed}, headers=NO_STORE)
        if kind == "tv":
            if not re.fullmatch(r"[1-9][0-9]{0,9}", canonical_id):
                raise HTTPException(422, "Invalid TV identity", headers=NO_STORE)
            removed = remove_media_watchlist(
                db, user_id=scope.viewer_id, kind="tv", canonical_id=canonical_id
            )
            discover_hub.invalidate_screen_cache(scope.viewer_id, "tv")
            return JSONResponse({"status": "ok", "removed": removed}, headers=NO_STORE)
        raise HTTPException(422, "Unsupported watchlist category", headers=NO_STORE)

    @router.get(LIBRARY_API + "/watchlist/{title_id}/poster")
    async def library_watchlist_artwork(
        request: Request,
        title_id: int = Path(ge=1, le=2_147_483_647),
        db=Depends(get_db),
    ):
        def authorize():
            _, _, scope = requested_scope(request, db)
            if scope.kind != "personal" or not any(
                row["anilist_id"] == title_id
                for row in saved_watchlist(db, user_id=scope.viewer_id)
            ):
                raise HTTPException(404, "Artwork unavailable", headers=NO_STORE)

        authorize()
        try:
            async with asyncio.timeout(10), artwork_slots:
                data, media_type = await poster_bytes(title_id)
        except (PosterUnavailable, TimeoutError):
            raise HTTPException(404, "Artwork unavailable", headers=NO_STORE) from None
        if len(data) > 4096 and media_type in {"image/jpeg", "image/png", "image/webp"}:
            try:
                data, media_type = await asyncio.to_thread(optimized_artwork, data, kind="poster")
            except PosterUnavailable:
                pass
        authorize()
        return Response(data, media_type=media_type, headers=NO_STORE)

    @router.get(LIBRARY_API + "/libraries")
    async def library_choices(request: Request, db=Depends(get_db)):
        _, grant, personal = active_library(request, db)
        items = [{"id": personal.library_id, "name": "Personal library", "kind": "personal"}]
        if households.feature_enabled():
            items = households.navigation_context(db, viewer_id=grant.actor)["libraries"]
        return JSONResponse({"items": items}, headers=NO_STORE)

    @router.get(LIBRARY_API + "/artwork/{title_id}/{style}")
    async def library_artwork(
        request: Request, title_id: str, style: Literal["poster", "banner"], db=Depends(get_db)
    ):
        _, _, scope = requested_scope(request, db)
        anilist_id = anime_artwork_id(db, scope, title_id)
        if anilist_id is None:
            raise HTTPException(404, "Artwork unavailable", headers=NO_STORE)
        fetch = banner_bytes if style == "banner" else poster_bytes
        try:
            async with asyncio.timeout(10), artwork_slots:
                data, media_type = await fetch(anilist_id)
        except (PosterUnavailable, TimeoutError):
            raise HTTPException(404, "Artwork unavailable", headers=NO_STORE) from None
        if len(data) > 4096 and media_type in {"image/jpeg", "image/png", "image/webp"}:
            try:
                data, media_type = await asyncio.to_thread(
                    optimized_artwork, data, kind="banner" if style == "banner" else "poster"
                )
            except PosterUnavailable:
                pass
        _, _, current = requested_scope(request, db)
        if anime_artwork_id(db, current, title_id) != anilist_id:
            raise HTTPException(404, "Artwork unavailable", headers=NO_STORE)
        return Response(data, media_type=media_type, headers=NO_STORE)

    @router.get(LIBRARY_API + "/episodes")
    async def library_episodes(
        request: Request,
        kind: Literal["anime", "tv", "cloud"],
        title_id: str,
        offset: int = 0,
        season: int | None = None,
        db=Depends(get_db),
    ):
        _, _, scope = requested_scope(request, db)
        offset = max(0, offset)
        if season is not None and not 0 <= season <= 999:
            raise HTTPException(422, "Invalid season", headers=NO_STORE)
        if kind == "cloud":
            reply = await cloud_catalog(request, db, scope, max(0, offset), folder=title_id)
            return JSONResponse(reply, headers=NO_STORE)
        try:
            mode = playback_provider(db, scope.viewer_id) if scope.kind == "personal" else "plex"
            debrid_episodes = ()
            debrid_partial_seasons = ()
            debrid_torrents = None
            if kind == "anime" and mode == "realdebrid":
                token = account_token(db, scope.viewer_id)
                debrid_torrents, _ = await cloud_library.inventory(token) if token else ({}, {})
                _, _, scope = requested_scope(request, db)
            if kind == "tv" and mode == "local" and re.fullmatch(r"[1-9][0-9]{0,9}", title_id):
                debrid_episodes = local_library.local_tv_episode_ids(
                    db, scope.viewer_id, int(title_id)
                )
            elif kind == "tv" and mode != "plex" and re.fullmatch(r"[1-9][0-9]{0,9}", title_id):
                seasons = tv_episode_page_seasons(db, scope, title_id, offset, season)
                owner_token = account_token(db, scope.viewer_id)
                try:
                    async with asyncio.timeout(25):
                        availability = await debrid_tv_episode_ids(
                            db, scope, title_id, cloud_library, seasons=seasons
                        )
                    _, _, current_scope = requested_scope(request, db)
                    if current_scope == scope and owner_token == account_token(db, scope.viewer_id):
                        debrid_episodes = availability.episodes
                        debrid_partial_seasons = availability.partial_seasons
                    else:
                        debrid_partial_seasons = seasons
                        scope = current_scope
                except (DebridLibraryError, TimeoutError):
                    if mode == "realdebrid":
                        raise HTTPException(
                            502, "Real-Debrid episode inventory unavailable", headers=NO_STORE
                        ) from None
                    _, _, scope = requested_scope(request, db)
                    debrid_partial_seasons = seasons
            episode_options = {}
            if kind == "tv":
                episode_options = {
                    "debrid_episodes": debrid_episodes,
                    "debrid_only": mode in {"realdebrid", "local"},
                    "debrid_partial_seasons": debrid_partial_seasons,
                    "requested_season": season,
                }
            elif mode in {"realdebrid", "local"}:
                episode_options = {"debrid_only": True, "debrid_torrents": debrid_torrents}
            reply = episodes(db, scope, kind, title_id, offset, **episode_options)
        except DebridLibraryError as error:
            raise HTTPException(error.status, str(error), headers=NO_STORE) from None
        except (ValueError, households.HouseholdError):
            raise HTTPException(404, "Apple TV title unavailable", headers=NO_STORE) from None
        if not reply["items"]:
            require_readable_source(db, scope)
        if mode == "realdebrid":
            candidates = [item for item in reply["items"] if item.get("watch_path")]
            next_episode = next(
                (item for item in candidates if item.get("watched") is not True),
                candidates[0] if candidates else None,
            )
            if next_episode:
                schedule_path_warm(scope, next_episode["watch_path"])
        if kind == "anime" and any(item.get("episode_artwork") for item in reply["items"]):
            try:
                first_path = next(
                    item["episode_artwork"]
                    for item in reply["items"]
                    if item.get("episode_artwork")
                )
                _, _, monitor, season, episode = first_path.split("/")
                identity = episode_image_identity(
                    db, scope, "anime", int(monitor), int(season), int(episode)
                )
                async with asyncio.timeout(2.5), artwork_slots:
                    metadata = await anime_series_metadata(db, identity)
            except (EpisodeArtworkUnavailable, TimeoutError):
                metadata = {}
            _, _, scope = requested_scope(request, db)
            if anime_artwork_id(db, scope, monitor) is None:
                raise HTTPException(404, "Apple TV title unavailable", headers=NO_STORE)
            for item in reply["items"]:
                details = metadata.get(int(item["id"]), {})
                title = details.get("title")
                if title:
                    item["title"] = title
                if details.get("summary"):
                    item["summary"] = details["summary"]
                if details.get("duration_seconds"):
                    item["duration_seconds"] = details["duration_seconds"]
        return JSONResponse(reply, headers=NO_STORE)

    @router.get(LIBRARY_API + "/episode-artwork/{kind}/{title_id}/{season}/{episode}")
    async def library_episode_artwork(
        request: Request,
        kind: Literal["anime", "tv"],
        title_id: int,
        season: int,
        episode: int,
        db=Depends(get_db),
    ):
        _, _, scope = requested_scope(request, db)
        try:
            identity = episode_image_identity(db, scope, kind, title_id, season, episode)
            async with asyncio.timeout(10), episode_extract_slots:
                data, media_type = await episode_artwork(db, identity)
        except (EpisodeArtworkUnavailable, households.HouseholdError, TimeoutError):
            raise HTTPException(404, "Artwork unavailable", headers=NO_STORE) from None
        _, _, scope = requested_scope(request, db)
        try:
            if episode_image_identity(db, scope, kind, title_id, season, episode) != identity:
                raise EpisodeArtworkUnavailable()
        except (EpisodeArtworkUnavailable, households.HouseholdError):
            raise HTTPException(404, "Artwork unavailable", headers=NO_STORE) from None
        return Response(data, media_type=media_type, headers=NO_STORE)

    @router.post(LIBRARY_API + "/diagnostic")
    async def library_diagnostic(request: Request, db=Depends(get_db)):
        key, _, scope = requested_scope(request, db)
        try:
            payload = await request.json()
        except ValueError:
            payload = {}
        # Older builds posted a free-form message. It is not logged at all now:
        # its redaction could keep a provider path, which may itself be a
        # credential. Only the allowlisted structured shape reaches the log.
        diagnostic = playback_diagnostic_fields(payload)
        if diagnostic is None:
            _LOG.warning(
                "Apple TV playback diagnostic actor=%s: rejected payload shape",
                scope.viewer_id,
            )
            return JSONResponse({"ok": False}, status_code=400, headers=NO_STORE)
        _LOG.warning(
            "Apple TV playback diagnostic actor=%s: %s",
            scope.viewer_id,
            _format_playback_diagnostic(diagnostic),
        )
        # The app cannot read AVPlayer's internal error log, so pair its report
        # with what the server actually served for that pass. The id is the
        # server's own handle and is validated as 32 lowercase hex characters.
        media_id = diagnostic.get("media_id")
        if media_id is not None and media_id in media_trace:
            _LOG.warning(
                "Apple TV media trace %s: %s",
                media_id,
                " | ".join(media_trace[media_id][-24:]),
            )
        if (
            media_id is not None
            and diagnostic.get("time_control") == "playing"
            and (diagnostic.get("rate") or 0) > 0
        ):
            active_pass = cloud_streams.for_client(media_id, key)
            if active_pass is None:
                candidate = passes.get(media_id)
                if candidate is not None and candidate.library_key == key:
                    active_pass = candidate
            native_key = getattr(active_pass, "native_key", "") if active_pass is not None else ""
            if native_key:
                cloud_streams.native.touch(native_key)
            if media_id in passes and passes[media_id].library_key == key:
                store.touch_native_hold(db, media_id)
                db.commit()
        return JSONResponse({"ok": True}, headers=NO_STORE)

    @router.get(LIBRARY_API + "/details")
    async def library_details(
        request: Request, path: str = Query("", max_length=512), db=Depends(get_db)
    ):
        _, _, scope = requested_scope(request, db)
        try:
            payload = await details_for_path(db, scope, path)
        except (ValueError, KeyError, TypeError):
            raise HTTPException(404, "Details unavailable", headers=NO_STORE) from None
        except PlaybackSourceError:
            raise HTTPException(404, "Details unavailable", headers=NO_STORE) from None

        async def prewarm_subtitles():
            try:
                # This task outlives the request that started it, so it must not
                # use the request's database handle: dependency teardown closes it
                # and the warm then fails with "Cannot operate on a closed
                # database". The established pattern is a connection of its own,
                # as schedule_path_warm does.
                with hls_database() as connection:
                    if playback_provider(connection, scope.viewer_id) == "plex":
                        return
                    async with asyncio.timeout(60):
                        candidate = await debrid_source(connection, scope, path)
                        if candidate and candidate[0].cloud.playlist:
                            await cloud_streams.prepare(candidate[0].cloud, wait_first=False)
            except (
                DebridLibraryError,
                TimeoutError,
                households.HouseholdError,
                PlaybackSourceError,
                sqlite3.Error,
            ):
                _LOG.warning("Apple TV subtitle prewarm failed for %s", path, exc_info=True)

        if not path.startswith(CLOUD):
            for warm_path, existing in tuple(subtitle_prewarm_tasks.items()):
                if existing.done():
                    subtitle_prewarm_tasks.pop(warm_path, None)
            task = subtitle_prewarm_tasks.get(path)
            if task is None or task.done():
                subtitle_prewarm_tasks[path] = asyncio.create_task(prewarm_subtitles())
        return JSONResponse(payload, headers=NO_STORE)

    async def open_pass(opener, *args, engine, opened, **kwargs):
        # A playback pass owns its writer and spool even if another device (or
        # the next playback on this device) reads the same provider file.
        native_key = secrets.token_hex(16) if engine == "native" else ""
        try:
            return await opener(
                *args, engine=engine, native_key=native_key, opened=opened, **kwargs
            )
        except BaseException:
            if native_key:
                cloud_streams.native.close(native_key)
            raise

    @router.post(LIBRARY_API + "/play")
    async def play_library(request: Request, db=Depends(get_db)):
        key, library, scope = requested_scope(request, db)
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            body = None
        path = body.get("watch_path") if isinstance(body, dict) else None
        # Capability negotiation, not a server-side default. A client that can play
        # the original file asks for it; every existing client keeps the HLS reply
        # it already understands.
        engine = body.get("engine") if isinstance(body, dict) else None
        engine = engine if engine in {"direct", "native"} else ""
        if not isinstance(path, str):
            raise HTTPException(400, "Choose a title", headers=NO_STORE)
        # The whole-open clock starts here, before admission and before any provider
        # read, so a later phase share is a share of this same duration.
        opened = time.monotonic()
        release = acquire("start", library.actor)
        attempt = secrets.token_hex(8)
        try:
            # Inside the try: taking a hold also kills running children, and a
            # refused signal must not strand the hold or the admission permit.
            cloud_streams.subtitles.begin_start(attempt)
            await _replay_account_credits(db, library.actor, background=True)
            if path.startswith(CLOUD):
                return await open_pass(
                    open_cloud_pass,
                    request,
                    db,
                    key,
                    library,
                    scope,
                    path.removeprefix(CLOUD),
                    engine=engine,
                    opened=opened,
                )
            return await open_pass(
                open_library_pass,
                request,
                db,
                key,
                library,
                scope,
                path,
                engine=engine,
                opened=opened,
            )
        finally:
            # Only this attempt's hold ends here. A failed start must not release
            # the gate for a playback that is already running elsewhere.
            cloud_streams.subtitles.end_start(attempt)
            release()

    def direct_pass(cloud, refresh=None):
        """Build a direct pass for one resolved cloud file, or fail explicitly.

        There is deliberately no fallback to a generated timeline here. A client
        that asked for the original file and silently received a different
        delivery mode would be exactly the substitution this work removes.
        """
        source = direct_source_for(cloud, size=getattr(cloud, "size", 0))
        if source is None or not getattr(cloud, "direct", ""):
            raise HTTPException(
                415,
                "This copy cannot be streamed as an original file yet.",
                headers=NO_STORE,
            )
        return DirectStream(source, cloud.direct, refresh=refresh)

    def refreshed_origin(cloud):
        return RefreshedOrigin(cloud.direct, cloud.identity, cloud.media_version, cloud.size)

    def cloud_refresh(key, scope, file_id, account):
        async def refresh():
            with hls_database() as connection:

                def current_token():
                    library = (
                        library_for_key(connection, key) if native_tv_library_enabled() else None
                    )
                    if library is None or library_scope(connection, library) != scope:
                        raise DirectError("Apple TV pass revoked.", 404)
                    token = cloud_token(connection, scope)
                    if account_binding(token) != account:
                        raise DirectError("Real-Debrid connection changed.", 403)
                    return token

                fresh = await _call_source(
                    cloud_library.source, current_token(), file_id, need_transcode=False
                )
                current_token()
                return refreshed_origin(fresh)

        return refresh

    def path_refresh(grant, path):
        async def refresh():
            with hls_database() as connection:
                checked(connection, grant)
                candidate = await debrid_source(
                    connection, grant.source._scope, path, need_transcode=False
                )
                checked(connection, grant)
                if candidate is None:
                    return None
                return refreshed_origin(candidate[0].cloud)

        return refresh

    async def open_cloud_pass(
        request, db, key, library, scope, file_id, *, engine, native_key, opened
    ):
        token = cloud_token(db, scope)
        # Startup phases are collected before the plan exists, then attached to it.
        # Every value is milliseconds since `opened`, so one line carries a whole
        # open and each phase's share of it. Provider reads happen inside `resolve`,
        # `index` and `opening`.
        stamp = phase_clock(opened)
        phases = {"open": 0}
        try:
            async with asyncio.timeout(60):
                need_transcode = engine not in {"native", "direct"}
                source = await _call_source(
                    cloud_library.source, token, file_id, need_transcode=need_transcode
                )
                phases["resolve"] = stamp()
                direct = (
                    direct_pass(
                        source,
                        cloud_refresh(key, scope, file_id, source.account),
                    )
                    if engine == "direct"
                    else None
                )
                # The native route serves a bounded VOD timeline that AVPlayer
                # plays with Apple's own controls. It never borrows the direct
                # range pass or the provider transcode playlist.
                native = None
                subtitle_key = ""
                if engine == "native":
                    job = cloud_streams.subtitles.start(
                        subtitle_cache_key(source), source.direct, source.duration
                    )
                    subtitle_key = job.key if job is not None else ""
                    native = cloud_streams.native.start(
                        native_key,
                        source.direct,
                        source.duration,
                        subtitle_key=subtitle_key,
                    )
                    phases["plan"] = stamp()
                    if native is None:
                        # Transport capacity, not the copy: retryable, and never a
                        # reason to hand the viewer a different player.
                        raise HTTPException(
                            503,
                            "Playback is momentarily unavailable. Try again.",
                            headers=NO_STORE,
                        )
                    timeline = await cloud_streams.native.ready(native, 25)
                    phases["index"] = stamp()
                    if timeline is None:
                        _LOG.warning(
                            "native plan refused title=%s reason=%s container=%s codec=%s/%s",
                            source.title,
                            getattr(native, "error", "timeout"),
                            getattr(source, "container", "?"),
                            getattr(source, "video_codec", "?"),
                            getattr(source, "audio_codec", "?"),
                        )
                        # Until the app build drops its automatic fallback, a
                        # refusal must not hand the viewer the direct VLC player:
                        # answer a retryable error with an honest message.
                        raise HTTPException(
                            503,
                            "This copy cannot use the Apple TV player yet. Choose another title.",
                            headers=NO_STORE,
                        )
                ttl = min(
                    int(library.expires - clock()),
                    LIBRARY_MEDIA_TTL,
                    max(PASS_TTL, int(source.duration) + 600),
                )
                if ttl < 1:
                    raise HTTPException(401, "Apple TV library link expired", headers=NO_STORE)
                media_id, cookie = await cloud_streams.issue(
                    source,
                    library.actor,
                    key,
                    ttl,
                    direct=direct,
                    native=native,
                    subtitle_key=subtitle_key,
                )
                phases["grant"] = stamp()
                if native is not None:
                    native.phases.update(phases)
                media_open[media_id] = (opened, native_key if native is not None else "")
                while len(media_open) > 64:
                    media_open.pop(next(iter(media_open)))
        except DebridLibraryError as error:
            raise HTTPException(error.status, str(error), headers=NO_STORE) from None
        except DirectError as error:
            raise HTTPException(error.status, str(error), headers=NO_STORE) from None
        except TimeoutError:
            raise HTTPException(
                504, "Real-Debrid took too long to open this file", headers=NO_STORE
            ) from None
        try:
            active_library(request, db)
            check_cloud(db, cloud_streams.for_client(media_id, key))
        except HTTPException:
            cloud_streams.drop_pass(media_id)
            raise
        if native is not None:
            for previous_id, grant in tuple(passes.items()):
                if grant.library_key == key and grant.native_key:
                    drop_pass(previous_id)
        media_info = _media_information(
            source, direct=direct, timeline=getattr(native, "timeline", None)
        )
        return JSONResponse(
            {
                "title": source.title,
                "media_id": media_id,
                "media_token": cookie,
                "media_format": "direct" if direct is not None else "hls",
                **(
                    {
                        "media_url": f"/plus{API}/direct/{media_id}/{cookie}",
                        "direct": {
                            "bytes": direct.source.size,
                            "container": direct.source.container,
                            "etag": direct.source.version,
                        },
                    }
                    if direct is not None
                    else {"media_playlist": "vod"}
                ),
                "expires_in": ttl,
                "duration_seconds": source.duration,
                "position_seconds": 0,
                "access_check": True,
                **({"media_info": media_info} if media_info else {}),
                "identity": {
                    "library_id": scope.library_id,
                    "domain": "cloud",
                    "canonical_id": source.identity,
                    "season_number": 0,
                    "episode_number": 0,
                    "media_version": source.media_version,
                },
            },
            headers=NO_STORE,
        )

    @router.post(LIBRARY_API + "/media/{media_id}/next")
    async def play_next(request: Request, media_id: str, db=Depends(get_db)):
        key, library, _ = active_library(request, db)
        # Next episode is an open too: its receipt is measured from here.
        opened = time.monotonic()
        current = passes.get(media_id)
        if current is None or current.library_key != key:
            raise HTTPException(404, "Apple TV media unavailable", headers=NO_STORE)
        release = acquire("start", library.actor)
        attempt = secrets.token_hex(8)
        try:
            # Same ordering as /play: a refused kill must not strand the hold.
            cloud_streams.subtitles.begin_start(attempt)
            checked(db, current)
            # An episode transition is another natural retry boundary for a
            # completion whose tracker-side credit failed.
            try:
                intent = native_watch_credit.for_target(db, current.target)
                await _replay_credit(db, current, intent=intent)
                await _replay_account_credits(db, library.actor, current=intent)
            except Exception:
                _LOG.warning("native credit stage=next_replay code=failed")
            path = next_watch_path(db, current.source, anime_monitor_id=current.anime_monitor_id)
            if path is None:
                raise HTTPException(404, "Next episode unavailable", headers=NO_STORE)
            # A retry may replace an abandoned successor. Keep the current pass until
            # the client has opened the new item and explicitly closes the old one.
            for sibling_id, sibling in tuple(passes.items()):
                if sibling.library_key == key and sibling_id != media_id:
                    cleanup = drop_pass(sibling_id)
                    store.release_native_hold(db, sibling_id)
                    db.commit()
                    if cleanup is not None:
                        await asyncio.shield(cleanup)
            return await open_pass(
                open_library_pass,
                request,
                db,
                key,
                library,
                current.source._scope,
                path,
                previous=(media_id, current),
                engine=current.engine,
                opened=opened,
            )
        finally:
            cloud_streams.subtitles.end_start(attempt)
            release()

    async def open_library_pass(
        request, db, key, library, scope, path, *, previous=None, engine, native_key, opened
    ):
        opened_stamp = phase_clock(opened)
        open_phases = {"open": 0}
        prepared = None
        direct = None
        native = None
        native_subtitle_key = ""
        cloud_error = None
        resolved = None
        if scope.kind == "personal":
            playback_providers.select_to_play(db, scope.viewer_id)
        else:
            playback_providers.shared_to_play(db, scope)
        mode = playback_provider(db, scope.viewer_id) if scope.kind == "personal" else "plex"
        if mode != "plex":
            try:
                async with asyncio.timeout(60):
                    candidate = await debrid_source(
                        db,
                        scope,
                        path,
                        need_transcode=engine not in {"native", "direct"},
                    )
                    open_phases["resolve"] = opened_stamp()
                    if candidate:
                        if engine == "direct":
                            direct = direct_pass(candidate[0].cloud)
                        elif engine == "native" or not candidate[0].cloud.playlist:
                            src = candidate[0]
                            cloud = src.cloud
                            warm_pos = None
                            if cloud.duration > 0:
                                warm_target = store.ResolvedTarget(
                                    library.actor,
                                    src._scope.library_id,
                                    src.canonical_id,
                                    src.season_number,
                                    src.episode_number,
                                    src.media_version,
                                    src.duration_ms / 1000,
                                    domain=src.domain,
                                )
                                saved_warm = store.get_resume(db, target=warm_target)
                                if (
                                    saved_warm
                                    and 0
                                    < saved_warm["position_seconds"]
                                    < warm_target.duration_seconds
                                ):
                                    warm_pos = saved_warm["position_seconds"]
                                elif fk := _debrid_file_key(src, warm_target):
                                    saved_cloud = cloud_progress.get_position(db, library.actor, fk)
                                    if (
                                        saved_cloud
                                        and 0
                                        < saved_cloud["position_seconds"]
                                        < warm_target.duration_seconds
                                    ):
                                        warm_pos = saved_cloud["position_seconds"]
                            job = cloud_streams.subtitles.start(
                                subtitle_cache_key(cloud), cloud.direct, cloud.duration
                            )
                            subtitle_key = job.key if job is not None else ""
                            native_subtitle_key = subtitle_key
                            native = cloud_streams.native.start(
                                native_key,
                                cloud.direct,
                                cloud.duration,
                                subtitle_key=subtitle_key,
                                warm=warm_pos,
                                index_identity=(scope.viewer_id, src.media_version),
                            )
                            open_phases["plan"] = opened_stamp()
                            if native is None:
                                raise DirectError(
                                    "Playback is momentarily unavailable. Try again.", 503
                                )
                            timeline = await cloud_streams.native.ready(native, 25)
                            open_phases["index"] = opened_stamp()
                            if timeline is None:
                                _LOG.warning(
                                    "native plan refused title=%s reason=%s container=%s",
                                    getattr(cloud, "title", "?"),
                                    getattr(native, "error", "timeout"),
                                    getattr(cloud, "container", "?"),
                                )
                                raise DirectError(
                                    "This copy cannot use the Apple TV player yet. "
                                    "Choose another title.",
                                    503,
                                )
                        else:
                            prepared = await cloud_streams.prepare(
                                candidate[0].cloud, wait_first=False
                            )
                        resolved = candidate
            except (
                DebridLibraryError,
                DirectError,
                TimeoutError,
                households.HouseholdError,
            ) as error:
                cloud_error = error
                if native is not None:
                    cloud_streams.native.close(native.key)
                    native = None
        if resolved is None and (
            mode in {"realdebrid", "local"} or (previous and previous[1].direct is not None)
        ):
            if isinstance(cloud_error, (DebridLibraryError, DirectError)):
                raise HTTPException(
                    cloud_error.status, str(cloud_error), headers=NO_STORE
                ) from None
            if isinstance(cloud_error, TimeoutError):
                raise HTTPException(
                    504, "Real-Debrid took too long to open this file", headers=NO_STORE
                )
            missing_detail = (
                "No matching local storage file for this title"
                if mode == "local"
                else "No matching Real-Debrid file for this title"
            )
            raise HTTPException(404, missing_detail, headers=NO_STORE)
        try:
            if resolved:
                source, title = resolved
            else:
                async with asyncio.timeout(12):
                    source, title = await exact_source(db, scope, path)
        except (ValueError, TimeoutError, households.HouseholdError) as error:
            if isinstance(cloud_error, (DebridLibraryError, DirectError)):
                raise HTTPException(
                    cloud_error.status, str(cloud_error), headers=NO_STORE
                ) from None
            if isinstance(error, PlaybackSourceError) and error.code == "viewer_plex_required":
                raise HTTPException(403, "viewer_plex_required", headers=NO_STORE) from None
            raise HTTPException(404, "That exact copy is unavailable", headers=NO_STORE) from None
        active_library(request, db)
        media_ttl = min(LIBRARY_MEDIA_TTL, max(PASS_TTL, int(source.duration_ms / 1000) + 600))
        ttl = min(media_ttl, int(library.expires - clock()))
        if ttl < 1:
            raise HTTPException(401, "Apple TV library link expired", headers=NO_STORE)
        hls = direct is None and prepared is None and native is None and native_hls_eligible(source)
        compatible = (
            direct is None
            and prepared is None
            and native is None
            and not hls
            and native_compatible_eligible(source)
        )
        try:
            grant = test_pass(
                source,
                title,
                library.actor,
                library.browser_session,
                ttl,
                key,
                hls=bool(prepared) or bool(direct) or bool(native) or hls or compatible,
            )
        except ValueError as error:
            raise HTTPException(415, str(error), headers=NO_STORE) from None
        grant.hls = prepared
        grant.direct = direct
        grant.engine = engine
        # The library route records the same open-anchored receipt as the cloud one.
        grant.opened_at = opened
        open_phases["grant"] = opened_stamp()
        if native is not None:
            grant.native_key = native.key
            grant.native_subtitle_key = native_subtitle_key
            native.phases.update(open_phases)
        if direct is not None:
            direct.refresh = path_refresh(grant, path)
        _LOG.warning(
            "library play title=%s handler=%s direct=%s prepared=%s hls=%s compatible=%s source=%s/%s",
            title,
            type(prepared).__name__ if prepared is not None else "native",
            direct is not None,
            prepared is not None,
            hls,
            compatible,
            getattr(source, "video_codec", "?"),
            getattr(source, "audio_codec", "?"),
        )
        checked(db, grant)
        if match := ANIME.fullmatch(path):
            grant.anime_monitor_id = int(match[1])
        if previous is None:
            dropped = []
            for media_id, old in tuple(passes.items()):
                if old.library_key == key:
                    dropped.append(media_id)
                    if cleanup := drop_pass(media_id):
                        await asyncio.shield(cleanup)
            if dropped:
                for old_id in dropped:
                    store.release_native_hold(db, old_id)
                db.commit()
                try:
                    with households._transaction(db):
                        from omakase.plus.completion_cleanup import (
                            process_deferred_completion_cleanup,
                        )

                        process_deferred_completion_cleanup(db)
                except sqlite3.Error:
                    _LOG.warning("native credit stage=replace_cleanup code=failed")
        try:
            if hls or compatible:
                await prepare_hls(db, grant, compatible=compatible)
            _, refreshed, _ = active_library(request, db)
            checked(db, grant)
            ttl = min(media_ttl, int(refreshed.expires - clock()))
            if ttl < 1:
                raise HTTPException(401, "Apple TV library link expired", headers=NO_STORE)
            if previous is not None:
                media_id, current = previous
                if passes.get(media_id) is not current:
                    raise HTTPException(404, "Apple TV media unavailable", headers=NO_STORE)
                checked(db, current)
            next_path = next_watch_path(db, source, anime_monitor_id=grant.anime_monitor_id)
            response = media_reply(db, grant, ttl, next_path=next_path)
            if previous is None and grant.native_key:
                for cloud_id, old in tuple(cloud_streams.passes.items()):
                    if old.binding == key and old.native_key:
                        cloud_streams.drop_pass(cloud_id)
            return response
        except BaseException:
            if grant.hls is not None:
                await close_hls(grant.hls)
            raise

    async def prepare_hls(db, grant, *, compatible=False):
        if hls_slots.locked():
            raise HTTPException(
                429, "Apple TV streaming is busy. Try again shortly.", headers=NO_STORE
            )
        await hls_slots.acquire()

        def authorize_feed():
            try:
                _guard()
                with hls_database() as connection:
                    checked(connection, grant)
            except HTTPException as error:
                raise DeliveryError("Apple TV pass revoked", error.status_code) from None
            except sqlite3.Error:
                raise DeliveryError("Apple TV stream unavailable", 503) from None

        job = None
        try:
            if compatible:
                job = NativeCompatibleStream(grant.source, transport)

                async def authorize_compatible():
                    authorize_feed()

                await job.ready(authorize_compatible)
            else:
                job = NativeHLS(grant.source, authorize=authorize_feed, transport=transport)
                await job.ready()
            checked(db, grant)
            grant.hls = job
            grant.last_source_check = clock()
        except BaseException as error:
            if job is None:
                hls_slots.release()
            else:
                await close_hls(job)
            if isinstance(error, (DeliveryError, OSError)):
                status = error.status if isinstance(error, DeliveryError) else 503
                raise HTTPException(
                    status, "Couldn’t prepare this copy.", headers=NO_STORE
                ) from None
            raise

    @router.post(LIBRARY_API + "/unlink")
    async def unlink_library(request: Request, db=Depends(get_db)):
        # A device can surrender only the credential it presents. A retry must
        # also succeed if the first reply was lost or the web account revoked it.
        key = library_key(request)
        prune()
        dropped = [mid for mid, grant in tuple(passes.items()) if grant.library_key == key]
        devices.revoke_credential(db, key)
        libraries.pop(key, None)
        drop_device_passes(key)
        for mid in dropped:
            store.release_native_hold(db, mid)
        db.commit()
        try:
            with households._transaction(db):
                from omakase.plus.completion_cleanup import process_deferred_completion_cleanup

                process_deferred_completion_cleanup(db)
        except sqlite3.Error:
            _LOG.warning("native credit stage=unlink_cleanup code=failed")
        return JSONResponse({"unlinked": True}, headers=NO_STORE)

    @router.post(LIBRARY_API + "/media/{media_id}/close")
    async def close_library_media(request: Request, media_id: str, db=Depends(get_db)):
        key, library, _ = active_library(request, db)
        intent = None
        if cloud_streams.for_client(media_id, key) is not None:
            cloud_streams.drop_pass(media_id)
        grant = passes.get(media_id)
        if grant is not None and grant.library_key == key:
            # The final checkpoint boundary. An outstanding anime completion gets
            # its bounded retry here, so a failed ingest at 85 percent does not
            # wait for the viewer to reopen the episode.
            try:
                intent = native_watch_credit.for_target(db, grant.target)
                await _replay_credit(db, grant, intent=intent)
            except Exception:
                _LOG.warning("native credit stage=close_replay code=failed")
            finally:
                drop_pass(media_id)
                store.release_native_hold(db, media_id)
                db.commit()
        await _replay_account_credits(db, library.actor, current=intent)
        try:
            with households._transaction(db):
                from omakase.plus.completion_cleanup import process_deferred_completion_cleanup

                process_deferred_completion_cleanup(db)
        except sqlite3.Error:
            _LOG.warning("native credit stage=close_cleanup code=failed")
        # The gate is no longer cleared here. It follows the passes still being
        # served, so closing a replaced media id leaves a live pass protected.
        return JSONResponse({"closed": True}, headers=NO_STORE)

    def checked_library_media(db, key, media_id):
        grant = passes.get(media_id)
        if grant is None or grant.library_key != key:
            raise HTTPException(404, "Apple TV media unavailable", headers=NO_STORE)
        checked(db, grant)
        return grant

    @router.get(LIBRARY_API + "/media/{media_id}/access")
    async def check_library_media(request: Request, media_id: str, db=Depends(get_db)):
        key, _, _ = active_library(request, db)
        if entry := cloud_streams.for_client(media_id, key):
            check_cloud(db, entry)
            state = plan_state(entry)
        else:
            state = plan_state(checked_library_media(db, key, media_id))
        if state == "expired":
            # A valid viewer whose idle plan was reclaimed is told the stream
            # needs reopening. Revocation answers 401/404 instead, and a
            # replaced copy answers with a different media identity, so the
            # client can keep those outcomes separate. A healthy stream keeps
            # the original receipt exactly, so existing clients are unchanged.
            return JSONResponse(
                {"allowed": True, "stream": "expired", "recover": "reopen"}, headers=NO_STORE
            )
        if media_id in passes:
            store.touch_native_hold(db, media_id)
            db.commit()
        return JSONResponse({"allowed": True}, headers=NO_STORE)

    def _resume_conflict(db, grant, seq):
        """Say what is saved now, and let this pass save again after it.

        Without the new marker every later checkpoint of the pass would lose too.
        The refused checkpoint is older than what is saved, so it is never written.
        A changed watch status keeps refusing the pass: its barrier stays as it was.
        """
        grant.resume_refused_seq = seq
        detail = {"detail": "Playback position changed"}
        if saved := store.get_resume(db, target=grant.target):
            grant.resume_cursor = (saved["revision"], saved["updated_at"])
            detail |= {
                "position_seconds": saved["position_seconds"],
                "saved_at": saved["updated_at"],
            }
        return JSONResponse(detail, status_code=409, headers=NO_STORE)

    @router.post(LIBRARY_API + "/media/{media_id}/resume")
    async def save_resume(
        request: Request, media_id: str, body: ResumeCheckpoint, db=Depends(get_db)
    ):
        key, library, _ = active_library(request, db)
        grant = checked_library_media(db, key, media_id)
        publication = getattr(grant.source, "source_identity", "") or ""
        if not re.fullmatch(r"[a-f0-9]{64}", publication):
            raise HTTPException(404, "Resume unavailable for this copy", headers=NO_STORE)
        if body.position_seconds > grant.target.duration_seconds:
            raise HTTPException(422, "Position is outside this copy", headers=NO_STORE)
        receipt = grant.resume_receipt
        previous_position = receipt[1] if receipt is not None else None
        if receipt is not None and body.seq <= receipt[0]:
            if (body.seq, body.position_seconds) != receipt[:2]:
                raise HTTPException(409, "Stale resume checkpoint", headers=NO_STORE)
            # An exact retry used to answer 200 without retrying the watch credit,
            # which is how a failed anime ingest became a permanent loss. Retrying
            # here is safe: the stored intent is idempotent by event key.
            if not grant.watch_credited:
                await _replay_credit(db, grant)
            return JSONResponse({"saved_at": receipt[2]}, headers=NO_STORE)
        if body.seq <= grant.resume_refused_seq:
            raise HTTPException(409, "Stale resume checkpoint", headers=NO_STORE)
        now = clock()
        if grant.resume_last_save is not None and now - grant.resume_last_save < 0.25:
            raise HTTPException(429, "Try again shortly", headers=NO_STORE)
        credited = None
        intent_id = None
        try:
            with fresh_source_transaction(db):
                library_scope(db, library, renew=False)
                checked(db, grant)
                saved = store.save_native_resume(
                    db,
                    target=grant.target,
                    position=body.position_seconds,
                    publication=publication,
                    expected=grant.resume_cursor,
                    barrier=grant.resume_barrier,
                )
                if not store.touch_native_hold(db, media_id, expires_at=time.time() + PASS_TTL):
                    store.upsert_native_hold(
                        db,
                        media_id=media_id,
                        target=grant.target,
                        expires_at=time.time() + PASS_TTL,
                        own_copy=_own_cloud_copy(grant.source),
                    )
                if not grant.watch_credited:
                    # Movie and television history is plain SQL, so it joins this
                    # transaction and can never be rolled back after the flag is
                    # set. Anime uses the typed ingest below, which owns its own
                    # transaction, so what joins this transaction is the durable
                    # intent: a completion can never be committed without a
                    # retryable record that it owes a watch credit.
                    credited = _credit_native_projection(
                        db,
                        grant,
                        position=body.position_seconds,
                        observed_at=saved["updated_at"],
                    )
                    if (
                        credited is None
                        and body.position_seconds > 0
                        and grant.target.domain in {"movie", "tv"}
                        and db.execute(
                            "SELECT 1 FROM personal_libraries WHERE user_id=? AND library_id=?",
                            (grant.target.user_id, grant.target.library_id),
                        ).fetchone()
                        is not None
                    ):
                        note_playback_started(
                            db,
                            grant.target,
                            datetime.fromtimestamp(saved["updated_at"], timezone.utc).strftime(
                                "%Y-%m-%dT%H:%M:%SZ"
                            ),
                            source="apple_tv",
                        )
                    if credited is None:
                        fraction = native_watch_credit.completion_fraction(
                            grant.target.duration_seconds, body.position_seconds
                        )
                        if fraction is not None:
                            intent_id = native_watch_credit.record(
                                db,
                                grant,
                                fraction=fraction,
                                observed_at=datetime.fromtimestamp(
                                    saved["updated_at"], timezone.utc
                                ).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                now=int(time.time()),
                            )
        except store.PlaybackStoreError:
            return _resume_conflict(db, grant, body.seq)
        grant.resume_cursor = (saved["revision"], saved["updated_at"])
        grant.resume_receipt = (body.seq, body.position_seconds, saved["updated_at"])
        grant.resume_last_save = now
        if file_key := _debrid_file_key(
            grant.source, grant.target, anime_monitor_id=grant.anime_monitor_id
        ):
            try:
                cloud_progress.save_position(
                    db,
                    user_id=library.actor,
                    file_key=file_key,
                    title="",
                    position=body.position_seconds,
                    duration=grant.target.duration_seconds,
                )
            except (TypeError, ValueError):
                pass
        if grant.native_key and (
            previous_position is None or abs(body.position_seconds - previous_position) >= 0.5
        ):
            cloud_streams.native.touch(grant.native_key)
        if credited is None and not grant.watch_credited:
            recorded = native_watch_credit.load(db, intent_id) if intent_id else None
            await _replay_credit(db, grant, intent=recorded)
        if credited is not None:
            grant.watch_credited = True
            await _deliver_tracker_outbox(db, credited)
        duration = grant.target.duration_seconds
        if duration and body.position_seconds >= max(duration - 300, duration * 0.9):
            schedule_preload(key, grant)
        return JSONResponse({"saved_at": saved["updated_at"]}, headers=NO_STORE)

    @router.api_route(API + "/media/{media_id}", methods=["GET", "HEAD"])
    async def media(request: Request, media_id: str, db=Depends(get_db)):
        return await deliver_media(request, media_id, None, db)

    @router.api_route(API + "/direct/{media_id}/{token}", methods=["GET", "HEAD"])
    async def direct_media(request: Request, media_id: str, token: str, db=Depends(get_db)):
        """Range endpoint for a player that cannot send a cookie or a header.

        TVVLCKit's confirmed surface can set a referrer and a user agent, not an
        Authorization header, so the pass token travels in the path exactly as a
        signed URL would. The token is the same secret the cookie route uses, it is
        per pass and short lived, and the response is never cached. The path token
        is deliberately kept out of the diagnostic trace, which records only the
        media id.
        """
        started = time.monotonic()
        try:
            response = await direct_delivery(request, media_id, token, db)
        except HTTPException as error:
            _record_trace(
                media_id,
                f"direct {error.status_code} in {round((time.monotonic() - started) * 1000)}ms",
            )
            raise
        _record_trace(
            media_id,
            f"direct {getattr(response, 'status_code', 200)} in "
            f"{round((time.monotonic() - started) * 1000)}ms",
        )
        return response

    async def direct_delivery(request, media_id, token, db):
        _https(request)
        prune()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise HTTPException(404, "Apple TV media unavailable", headers=NO_STORE)
        grant = passes.get(media_id)
        if (
            grant is None
            or grant.direct is None
            or not secrets.compare_digest(grant.token_digest, _digest(token))
        ):
            # A cloud pass keeps its own registry but the same token shape.
            entry = cloud_streams.for_cookie(media_id, token)
            if entry is None or getattr(entry, "direct", None) is None:
                raise HTTPException(404, "Apple TV media unavailable", headers=NO_STORE)

            def authorize_cloud_direct():
                with hls_database() as connection:
                    check_cloud(connection, cloud_streams.for_client(media_id, entry.binding))

            try:
                return await open_direct(
                    entry.direct,
                    request,
                    authorize=authorize_cloud_direct,
                    transport=transport,
                )
            except DeliveryError as error:
                raise HTTPException(error.status, str(error), headers=NO_STORE) from None
        _guard()
        checked(db, grant)
        try:
            release = await admission.acquire_buffered_read(grant.target.user_id, media_id)
        except Busy as error:
            raise admission_rejected(error) from None

        def authorize_direct():
            _guard()
            if passes.get(media_id) is not grant:
                raise DeliveryError("Apple TV pass revoked", 404)
            with hls_database() as connection:
                checked(connection, grant)

        try:
            return await open_direct(
                grant.direct,
                request,
                authorize=authorize_direct,
                transport=transport,
                on_close=release,
            )
        except DeliveryError as error:
            release()
            raise HTTPException(error.status, str(error), headers=NO_STORE) from None
        except BaseException:
            release()
            raise

    media_trace = {}
    _MEDIA_TRACE_LIMIT = 40

    def _record_trace(media_id, entry):
        """Keep the last few requests of a media pass for failure diagnosis."""
        items = media_trace.setdefault(media_id, [])
        items.append(entry)
        del items[:-_MEDIA_TRACE_LIMIT]

    @router.api_route(API + "/media/{media_id}/{asset}", methods=["GET", "HEAD"])
    async def media_asset(request: Request, media_id: str, asset: str, db=Depends(get_db)):
        return await deliver_media(request, media_id, asset, db)

    async def deliver_media(request, media_id, asset, db):
        started = time.monotonic()
        try:
            response = await _deliver_media(request, media_id, asset, db)
        except HTTPException as error:
            _record_trace(
                media_id,
                f"{request.method} {asset} -> {error.status_code} in "
                f"{round((time.monotonic() - started) * 1000)}ms",
            )
            raise
        _record_trace(
            media_id,
            f"{request.method} {asset} -> {getattr(response, 'status_code', 200)} "
            f"{len(getattr(response, 'body', b'') or b'')}B in "
            f"{round((time.monotonic() - started) * 1000)}ms",
        )
        # First playable media completes the startup receipt for this pass: it is
        # the moment the player can actually begin, not the moment the pass opened.
        # A HEAD, an empty body or a failed request is not first media.
        open_stamp, native_key = media_open.get(media_id, (0.0, ""))
        if not native_key:
            opened_grant = passes.get(media_id)
            if opened_grant is not None:
                native_key = getattr(opened_grant, "native_key", "") or ""
                open_stamp = getattr(opened_grant, "opened_at", 0.0) or 0.0
        served = getattr(response, "body", b"") or b""
        if (
            native_key
            and open_stamp
            and request.method == "GET"
            and served
            and asset.startswith("v")
            and asset.endswith(".m4s")
        ):
            plan = cloud_streams.native.peek(native_key)
            if plan is not None and "first_media" not in plan.phases:
                plan.phases["first_media"] = round((time.monotonic() - open_stamp) * 1000)
                rendered = " ".join(f"{name}={value}ms" for name, value in plan.phases.items())
                _LOG.warning("native phases media=%s %s", media_id, rendered)
                _record_trace(media_id, "phases " + rendered)
        return response

    async def _deliver_media(request, media_id, asset, db):
        _https(request)
        prune()
        grant = passes.get(media_id)
        token = request.cookies.get(COOKIE, "")
        if entry := cloud_streams.for_cookie(media_id, token):
            if getattr(entry, "direct", None) is not None:
                if asset:
                    raise HTTPException(404, "Cloud stream unavailable", headers=NO_STORE)

                def authorize_cloud_direct():
                    with hls_database() as connection:
                        check_cloud(connection, cloud_streams.for_client(media_id, entry.binding))

                try:
                    return await open_direct(
                        entry.direct,
                        request,
                        authorize=authorize_cloud_direct,
                        transport=transport,
                    )
                except DeliveryError as error:
                    raise HTTPException(error.status, str(error), headers=NO_STORE) from None
            if not asset:
                raise HTTPException(404, "Cloud stream unavailable", headers=NO_STORE)

            def authorize_cloud():
                check_cloud(db, cloud_streams.for_client(media_id, entry.binding))

            try:
                return await cloud_streams.deliver(entry, asset, request, authorize_cloud)
            except DebridLibraryError as error:
                raise HTTPException(error.status, str(error), headers=NO_STORE) from None
        if (
            grant is None
            # A native pass has no legacy HLS object: its timeline is the asset
            # registry keyed by native_key, so an asset request is exactly right.
            or bool(asset) != bool(grant.hls or grant.native_key)
            or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
            or not secrets.compare_digest(grant.token_digest, _digest(token))
        ):
            raise HTTPException(404, "Apple TV media unavailable", headers=NO_STORE)
        checked(db, grant)
        if grant.direct is not None:
            return await direct_delivery(request, media_id, token, db)
        # Both paths queue for a read slot. The direct-file path used to reject
        # immediately, so a seek (which asks for several segments at once)
        # answered 429 and AVPlayer failed the item with -16845.
        try:
            release = await admission.acquire_buffered_read(grant.target.user_id, media_id)
        except Busy as error:
            raise admission_rejected(error) from None

        async def authorize():
            _guard()
            if passes.get(media_id) is not grant:
                raise DeliveryError("Apple TV pass revoked", 404)
            checked(db, grant)
            if grant.hls and clock() - grant.last_source_check < 15:
                return
            try:
                if grant.target.domain in {"movie", "tv"}:
                    await revalidate_remote_catalog_source(db, grant.source, transport)
                else:
                    await remote_anime(db, grant.source, transport=transport)
            except ValueError:
                raise DeliveryError("Apple TV copy no longer available", 404) from None
            _guard()
            if passes.get(media_id) is not grant:
                raise DeliveryError("Apple TV pass revoked", 404)
            checked(db, grant)
            grant.last_source_check = clock()

        try:
            if passes.get(media_id) is not grant:
                raise DeliveryError("Apple TV pass revoked", 404)
            _LOG.warning(
                "library media asset=%s handler=%s",
                asset,
                "direct"
                if grant.direct is not None
                else type(grant.hls).__name__
                if grant.hls is not None
                else "source",
            )
            if grant.native_key:

                def authorize_native():
                    _guard()
                    if passes.get(media_id) is not grant:
                        raise DeliveryError("Apple TV pass revoked", 404)
                    checked(db, grant)

                try:
                    return await cloud_streams.deliver(
                        grant.native_entry(), asset, request, authorize_native
                    )
                except DebridLibraryError as error:
                    raise DeliveryError(str(error), error.status) from None
                finally:
                    release()
            if isinstance(grant.hls, DebridMedia):

                def authorize_debrid():
                    _guard()
                    if passes.get(media_id) is not grant:
                        raise DeliveryError("Apple TV pass revoked", 404)
                    checked(db, grant)

                try:
                    return await cloud_streams.deliver(grant.hls, asset, request, authorize_debrid)
                except DebridLibraryError as error:
                    raise DeliveryError(str(error), error.status) from None
                finally:
                    release()
            if isinstance(grant.hls, NativeCompatibleStream):
                if playlist_asset := await grant.hls.playlist_asset(asset, authorize):
                    await authorize()
                    release()
                    body, media_type = playlist_asset
                    return Response(body, media_type=media_type, headers=NO_STORE)
                return await grant.hls.segment(
                    asset,
                    authorize,
                    release,
                    lambda: acquire("seek", grant.target.user_id, media_id),
                )
            if grant.hls:
                if playlist_asset := grant.hls.playlist_asset(asset):
                    await authorize()
                    release()
                    body, media_type = playlist_asset
                    return Response(body, media_type=media_type, headers=NO_STORE)
                return await open_local(
                    grant.hls.path(asset),
                    request,
                    authorize=authorize,
                    etag_seed=grant.target.media_version,
                    on_close=release,
                )
            return await open_part(
                grant.source, request, authorize=authorize, transport=transport, on_close=release
            )
        except DeliveryError as error:
            release()
            raise HTTPException(error.status, str(error), headers=NO_STORE) from None
        except FileNotFoundError:
            release()
            raise HTTPException(404, "Apple TV media unavailable", headers=NO_STORE) from None
        except BaseException:
            release()
            raise

    return router
