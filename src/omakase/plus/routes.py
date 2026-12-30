"""Omakase Plus web routes.

Mounted at ``/plus`` via an ``APIRouter``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
import uuid
from collections import defaultdict, deque
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlencode

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from omakase import __version__
from omakase.adapters.anilist import AniListCatalogError
from omakase.engine import LLMOutputParseError
from omakase.engine import run as run_pipeline
from omakase.llm.codex import request_context
from omakase.plus import discover_hub, households, server_files, title_matching
from omakase.plus.acquisition_policy import (
    ACQUISITION_POLICY_STORAGE_KEY,
    SUPPORTED_RESOLUTIONS,
    AcquisitionPolicy,
    load_user_acquisition_policy,
    policy_from_form,
)
from omakase.plus.agent_routes import create_agent_router
from omakase.plus.anilist import (
    AniListWriteError,
    add_to_planning,
    build_authorize_url,
    ensure_in_planning,
    exchange_code,
    generate_pkce,
    save_completed_entry,
    save_media_list_entry,
    with_valid_token,
)
from omakase.plus.anime_synopsis import ensure_anime_synopsis
from omakase.plus.artwork_delivery import optimized_artwork, wide_artwork_kind
from omakase.plus.auth import (
    change_password,
    create_session,
    hash_password,
    revoke_user_sessions,
    session_count,
    session_max_age,
    validate_new_password,
    verify_password,
)
from omakase.plus.auth import (
    delete_session as _delete_session,
)
from omakase.plus.avatar_routes import create_avatar_router
from omakase.plus.catalog_config import configured_catalogs
from omakase.plus.codex_jobs import CodexJobError, get_worker_status
from omakase.plus.completion_cleanup import (
    get_completion_cleanup_preference,
    get_completion_prompt_preference,
    remove_from_realdebrid,
    removes_from_server,
    retry_completion_cleanup,
    set_completion_cleanup_preference,
    set_completion_prompt_preference,
    set_keep_completed_in_plex,
    set_realdebrid_cleanup_preference,
    set_server_cleanup_preference,
)
from omakase.plus.connections_routes import create_connections_router
from omakase.plus.db import in_worker_thread
from omakase.plus.debrid_routes import create_debrid_router
from omakase.plus.debrid_stream import DebridStreams
from omakase.plus.deps import get_db, get_db_or_none
from omakase.plus.discover_tracking import (
    coerce_optional_int as _coerce_optional_int,
)
from omakase.plus.discover_tracking import (
    coerce_optional_score as _coerce_optional_score,
)
from omakase.plus.discover_tracking import (
    save_discover_track,
)
from omakase.plus.discovery import DiscoveryRequest, save_preferences, saved_preferences
from omakase.plus.feedback import feedback_for_prompt, save_feedback
from omakase.plus.google_auth import create_google_router, google_enabled
from omakase.plus.health import affected_health_titles, health_guidance
from omakase.plus.history_artwork_routes import create_history_artwork_router
from omakase.plus.household_routes import create_household_router
from omakase.plus.language_routes import create_language_router
from omakase.plus.language_routes import feature_enabled as language_settings_enabled
from omakase.plus.mal_routes import create_mal_router
from omakase.plus.manifest import (
    MANIFEST_SCHEMA,
    MAX_RECEIPT_BYTES,
    ManifestContractError,
    ReceiptConflictError,
    build_library_manifest,
    store_curator_receipt,
)
from omakase.plus.master_key import (
    OWNER_UNREADABLE,
    REMOVAL_PAUSED,
    background_paused,
    require_readable_connections,
)
from omakase.plus.media_store import upsert_monitor
from omakase.plus.media_sync import reconcile_curator_blocked_assets, run_media_sync
from omakase.plus.media_types import MediaRecheckIntent
from omakase.plus.middleware import require_user
from omakase.plus.movies_routes import create_movies_router
from omakase.plus.native_tv_test import (
    create_native_tv_test_router,
    native_tv_library_enabled,
    native_tv_test_enabled,
    resume_device_pairing,
)
from omakase.plus.notifications_routes import create_notifications_router
from omakase.plus.oauth_flows import consume_oauth_flow, create_oauth_flow
from omakase.plus.onboarding_routes import create_onboarding_router
from omakase.plus.organization import build_plex_organization
from omakase.plus.posters import PosterUnavailable, banner_bytes, poster_bytes
from omakase.plus.product_views import (
    ProductViewError,
    activity_view,
    cached_title_languages,
    discover_view,
    health_view,
    home_view,
    library_titles,
    release_status_label,
    saved_watchlist,
    setup_view,
    title_detail,
)
from omakase.plus.product_views import (
    clean_detail as _clean_download_detail,
)
from omakase.plus.product_views import (
    normalize_lane as _normalize_lane,
)
from omakase.plus.prowlarr import ProwlarrConfigurationError, parse_positive_ids
from omakase.plus.receipts_routes import create_receipts_router
from omakase.plus.repairs import (
    RepairError,
    quarantine_asset,
    rematch_plan,
    reprobe_asset,
    rescan_title,
)
from omakase.plus.request_limits import bounded_form_route
from omakase.plus.search_routes import create_search_router
from omakase.plus.secrets import (
    MasterKeyMissing,
    SecretUnreadable,
    delete_blanked_secret,
    delete_secret,
    read_secret,
    read_secret_for_display,
    secret_is_unreadable,
    store_secret,
)
from omakase.plus.title_removal import (
    TitleRemovalError,
    bulk_title_removal_preview,
    confirm_plex_removals,
    process_provider_removals,
    request_bulk_title_removal,
    request_title_removal,
    title_removal_preview,
)
from omakase.plus.tracker import (
    TrackerAction,
    TrackerActionError,
    enqueue_completed,
    get_action_by_id,
    mark_attempt,
    mark_failed,
    mark_synced,
)
from omakase.plus.tracker_reconciliation import Provider
from omakase.plus.tracker_sync import (
    UNREADABLE,
    BridgeError,
    BridgeService,
    anilist_credential_fingerprint,
    require_anilist_credential,
    require_writer_lease,
    writer_lease,
)
from omakase.plus.tv_routes import create_tv_router
from omakase.plus.update_routes import create_updates_router
from omakase.plus.viewing_history import viewing_history
from omakase.plus.watch.apple_tv import (
    MAX_APPLE_TV_EVENT_BYTES,
    AppleTVWatchError,
    classify_observation,
    create_or_rotate_integration,
    disable_integration,
    integration_status,
    parse_observation,
    verify_signed_request,
)
from omakase.plus.watch.models import WatchEvent
from omakase.plus.watch.plex_sync import (
    MAX_PLEX_SNAPSHOT_BYTES,
    PlexSnapshotError,
    latest_plex_library_summary,
    store_plex_library_snapshot,
)
from omakase.plus.watch.repository import get_watch_entry
from omakase.plus.watch.service import (
    WatchServiceError,
    continue_new_episode,
    ingest_watch_event,
    resolve_watch_confirmation,
)
from omakase.plus.web_playback_routes import create_player_router
from omakase.plus.web_security import csrf_token as _csrf_token
from omakase.plus.web_security import private_plus_enabled as _private_plus_enabled
from omakase.plus.web_security import require_csrf as _require_csrf
from omakase.types import OmakaseConfig, resolve_model_preset

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
_STATIC_DIR = Path(__file__).resolve().parent / "static"
templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
templates.context_processors.append(lambda request: {"google_enabled": google_enabled()})
# Set for the signed-in account by the session lookup, so every page can carry the notice.
templates.context_processors.append(
    lambda request: {"unreadable_settings": getattr(request.state, "unreadable_settings", None)}
)

router = APIRouter(prefix="/plus")
_STATIC_ASSETS = {
    "archivo.woff2": "font/woff2",
    "boot.js": "application/javascript",
    "check.svg": "image/svg+xml",
    "core.css": "text/css",
    "credentials.js": "application/javascript",
    "dashboard.js": "application/javascript",
    "devices.js": "application/javascript",
    "discover-hub.js": "application/javascript",
    "door.css": "text/css",
    "foryou.css": "text/css",
    "history-artwork.js": "application/javascript",
    "history.css": "text/css",
    "home.css": "text/css",
    "household.js": "application/javascript",
    "listbox.js": "application/javascript",
    "lists.css": "text/css",
    "more-like-this.js": "application/javascript",
    "movie-plex-review.js": "application/javascript",
    "navigation-restore.js": "application/javascript",
    "notifications.js": "application/javascript",
    "omakase-icon.svg": "image/svg+xml",
    "omakase-seal.svg": "image/svg+xml",
    "product-shell.js": "application/javascript",
    "profile.js": "application/javascript",
    "receipts.css": "text/css",
    "receipts.js": "application/javascript",
    "request-timeline.js": "application/javascript",
    "requests.css": "text/css",
    "requests.js": "application/javascript",
    "search.js": "application/javascript",
    "settings.css": "text/css",
    "shaka-controls-5.3.3.css": "text/css",
    "shaka-player-5.3.3-LICENSE.txt": "text/plain",
    "shaka-player-5.3.3.js": "application/javascript",
    "shelves.js": "application/javascript",
    "show.css": "text/css",
    "stage.css": "text/css",
    "title.css": "text/css",
    "ui.js": "application/javascript",
    "web-ass.js": "application/javascript",
    "web-bitmap.js": "application/javascript",
    "web-player-menus.js": "application/javascript",
    "web-player-protocol.js": "application/javascript",
    "web-player-timeline.js": "application/javascript",
    "web-player.css": "text/css",
    "web-player.js": "application/javascript",
}
_TRANSPARENT_POSTER_PLACEHOLDER = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2 3" '
    b'width="2" height="3" aria-hidden="true"></svg>'
)


def _static_asset_version() -> str:
    revision = os.getenv("OMAKASE_REVISION", "dev")
    try:
        newest = max((_STATIC_DIR / asset_name).stat().st_mtime_ns for asset_name in _STATIC_ASSETS)
    except OSError:
        return revision
    # Container layers can preserve or normalize timestamps across releases.
    return f"{newest}-{hashlib.sha256(revision.encode()).hexdigest()[:12]}"


templates.env.globals["asset_version"] = _static_asset_version()
templates.env.globals["release_status_label"] = release_status_label
templates.env.globals["linked_devices_enabled"] = native_tv_library_enabled
templates.env.globals["download_language_settings_enabled"] = language_settings_enabled

# ── Rate limiting ───────────────────────────────────────────
# Simple in-memory: {ip: [timestamp, ...]}
_login_attempts: dict[str, list[float]] = defaultdict(list)
_signup_attempts: dict[str, list[float]] = defaultdict(list)
_RATE_LIMIT = 5
_RATE_WINDOW = 60  # seconds
_LOGIN_TRACKED_MAX_IPS = 4096


def _prune_login_attempts(
    now: float | None = None, attempts: dict[str, list[float]] | None = None
) -> None:
    """Drop stale and excess sign-in or sign-up buckets to bound memory."""
    attempts = _login_attempts if attempts is None else attempts
    current = time.monotonic() if now is None else now
    stale = [
        ip
        for ip, timestamps in attempts.items()
        if not any(current - stamp < _RATE_WINDOW for stamp in timestamps)
    ]
    for ip in stale:
        attempts.pop(ip, None)
    excess = len(attempts) - _LOGIN_TRACKED_MAX_IPS
    if excess > 0:
        oldest_first = sorted(
            attempts.items(),
            key=lambda item: max(item[1]) if item[1] else float("-inf"),
        )
        for ip, _timestamps in oldest_first[:excess]:
            attempts.pop(ip, None)


_MACHINE_CACHE_HEADERS = {"Cache-Control": "private, no-store"}


class _RollingRateLimiter:
    def __init__(self, *, limit: int, window_seconds: int = 60):
        self.limit = limit
        self.window_seconds = window_seconds
        self._events: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, source: str, fingerprint: str, *, now: float | None = None) -> int | None:
        current = time.monotonic() if now is None else now
        key = (source, fingerprint)
        with self._lock:
            events = self._events[key]
            cutoff = current - self.window_seconds
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= self.limit:
                return max(1, math.ceil(self.window_seconds - (current - events[0])))
            events.append(current)
        return None

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


_manifest_rate_limiter = _RollingRateLimiter(limit=30)
_receipt_rate_limiter = _RollingRateLimiter(limit=12)
_snapshot_rate_limiter = _RollingRateLimiter(limit=12)


def _machine_response(payload: dict, status_code: int, **headers: str) -> JSONResponse:
    return JSONResponse(
        payload,
        status_code=status_code,
        headers={**_MACHINE_CACHE_HEADERS, **headers},
    )


def _canonical_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.get("/health")
async def private_plus_health():
    """Expose a secret-free exact-source receipt only when the private router exists."""
    return _machine_response(
        {
            "status": "ok",
            "revision": os.getenv("OMAKASE_REVISION", "unknown"),
            "manifest_schema": MANIFEST_SCHEMA,
        },
        200,
    )


@router.post("/api/watch/apple-tv")
async def ingest_apple_tv_watch(request: Request, db=Depends(get_db)):
    """Accept a bounded HMAC-signed Home Assistant Apple TV observation."""
    raw_body = await request.body()
    if len(raw_body) > MAX_APPLE_TV_EVENT_BYTES:
        return _machine_response({"detail": "Request body is too large"}, 413)
    if os.getenv("OMAKASE_PLUS_APPLE_TV_WATCH_ENABLED", "false").lower() not in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return _machine_response({"detail": "Apple TV watch integration is disabled"}, 503)
    try:
        integration = verify_signed_request(
            db,
            raw_body=raw_body,
            key_id=request.headers.get("x-omakase-key-id", ""),
            timestamp_header=request.headers.get("x-omakase-timestamp", ""),
            signature_header=request.headers.get("x-omakase-signature", ""),
        )
    except AppleTVWatchError:
        return _machine_response({"detail": "Invalid integration authorization"}, 401)
    try:
        observation = parse_observation(raw_body, reference_epoch=integration.signed_at)
        classification = classify_observation(
            db,
            user_id=integration.user_id,
            observation=observation,
        )
    except AppleTVWatchError as exc:
        return _machine_response({"detail": str(exc)}, 400)
    if classification.event is None or classification.monitor_id is None:
        return _machine_response(
            {
                "disposition": classification.disposition,
                "reason": classification.reason,
                "progress_episodes": 0,
                "confirmation_id": None,
            },
            202,
        )
    try:
        result = ingest_watch_event(
            db,
            user_id=integration.user_id,
            monitor_id=classification.monitor_id,
            event=classification.event,
            observed_at=observation.observed_at,
        )
    except (WatchServiceError, ValueError):
        return _machine_response({"detail": "Watch event could not be applied"}, 400)
    return _machine_response(
        {
            "disposition": result.disposition,
            "reason": result.reason,
            "progress_episodes": result.entry.progress_episodes,
            "confirmation_id": result.confirmation_id,
        },
        202,
    )


def _machine_auth(request: Request) -> tuple[str, str] | JSONResponse:
    expected = os.getenv("OMAKASE_LIBRARY_MANIFEST_TOKEN", "")
    if not expected:
        return _machine_response({"detail": "Machine endpoint unavailable"}, 503)
    authorization = request.headers.get("authorization", "")
    match = re.fullmatch(r"Bearer ([^\s]+)", authorization)
    if match is None:
        return _machine_response({"detail": "Invalid machine authorization"}, 401)
    candidate = match.group(1)
    fingerprint = hashlib.sha256(candidate.encode("utf-8")).hexdigest()
    if not secrets.compare_digest(candidate, expected):
        return _machine_response({"detail": "Invalid machine authorization"}, 401)
    source = request.client.host if request.client else "unknown"
    return source, fingerprint


def _machine_rate_limit(
    limiter: _RollingRateLimiter,
    source: str,
    fingerprint: str,
) -> JSONResponse | None:
    retry_after = limiter.check(source, fingerprint)
    if retry_after is None:
        return None
    return _machine_response(
        {"detail": "Rate limit exceeded"},
        429,
        **{"Retry-After": str(retry_after)},
    )


@router.get("/api/library-manifest")
async def library_manifest(request: Request, db=Depends(get_db)):
    """Return the strict redacted manifest consumed only by the private curator."""
    auth = _machine_auth(request)
    if isinstance(auth, JSONResponse):
        return auth
    limited = _machine_rate_limit(_manifest_rate_limiter, *auth)
    if limited is not None:
        return limited
    from omakase.plus.language_publication import CAPABILITY
    from omakase.plus.quality_publication import CAPABILITY as QUALITY_CAPABILITY

    raw_capabilities = request.headers.get("X-Omakase-Curator-Capabilities", "")
    capabilities = (
        tuple(part.strip() for part in raw_capabilities.split(","))
        if raw_capabilities.strip()
        else ()
    )
    if (
        len(raw_capabilities) > 256
        or len(capabilities) > 8
        or len(set(capabilities)) != len(capabilities)
        or any(value not in {CAPABILITY, QUALITY_CAPABILITY} for value in capabilities)
    ):
        return _machine_response({"detail": "Unsupported curator capabilities"}, 400)
    try:
        manifest = build_library_manifest(db, peer_capabilities=capabilities)
    except (ManifestContractError, sqlite3.Error):
        return _machine_response({"detail": "Manifest contract unavailable"}, 500)
    return _machine_response(manifest, 200)


@router.get("/api/plex-organization")
async def plex_organization(request: Request, db=Depends(get_db)):
    """Return private, verified viewing shelves to the existing Plex curator."""
    auth = _machine_auth(request)
    if isinstance(auth, JSONResponse):
        return auth
    limited = _machine_rate_limit(_manifest_rate_limiter, *auth)
    if limited is not None:
        return limited
    try:
        payload = build_plex_organization(db)
    except (ValueError, sqlite3.Error):
        return _machine_response({"detail": "Plex organization unavailable"}, 500)
    return _machine_response(payload, 200)


@router.post("/api/curator-receipts")
async def curator_receipts(request: Request, db=Depends(get_db)):
    """Validate curator evidence and retain only the latest converged live receipt."""
    auth = _machine_auth(request)
    if isinstance(auth, JSONResponse):
        return auth
    limited = _machine_rate_limit(_receipt_rate_limiter, *auth)
    if limited is not None:
        return limited
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > MAX_RECEIPT_BYTES:
                return _machine_response({"detail": "Receipt body too large"}, 413)
        except ValueError:
            return _machine_response({"detail": "Invalid receipt body"}, 422)
    body = await request.body()
    if len(body) > MAX_RECEIPT_BYTES:
        return _machine_response({"detail": "Receipt body too large"}, 413)
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return _machine_response({"detail": "Invalid curator receipt"}, 422)
    try:
        result = store_curator_receipt(db, payload)
    except ReceiptConflictError:
        return _machine_response({"detail": "Curator receipt conflicts with stored evidence"}, 409)
    except ManifestContractError:
        return _machine_response({"detail": "Invalid curator receipt"}, 422)
    except sqlite3.Error:
        return _machine_response({"detail": "Curator receipt storage unavailable"}, 500)
    if result["stored"]:
        confirm_plex_removals(db, payload)
        reconcile_curator_blocked_assets(db, payload)
        await process_provider_removals(db, completed_at=_canonical_now())
    return _machine_response(result, 200)


@router.post("/api/plex-library-snapshot")
async def plex_library_snapshot(request: Request, db=Depends(get_db)):
    """Store CT111's bounded anime inventory and apply exact Plex progress."""
    auth = _machine_auth(request)
    if isinstance(auth, JSONResponse):
        return auth
    limited = _machine_rate_limit(_snapshot_rate_limiter, *auth)
    if limited is not None:
        return limited
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > MAX_PLEX_SNAPSHOT_BYTES:
                return _machine_response({"detail": "Snapshot body too large"}, 413)
        except ValueError:
            return _machine_response({"detail": "Invalid snapshot body"}, 422)
    body = await request.body()
    if len(body) > MAX_PLEX_SNAPSHOT_BYTES:
        return _machine_response({"detail": "Snapshot body too large"}, 413)
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return _machine_response({"detail": "Invalid Plex library snapshot"}, 422)
    try:
        result = store_plex_library_snapshot(
            db,
            payload,
            received_at=_canonical_now(),
        )
    except PlexSnapshotError:
        return _machine_response({"detail": "Invalid Plex library snapshot"}, 422)
    except sqlite3.Error:
        return _machine_response({"detail": "Plex library snapshot unavailable"}, 500)
    if result["stored"]:
        # The native curator posts its converged receipt before the actual Plex
        # inventory. A withdrawal completes only when both pieces prove absence.
        receipt = db.execute(
            "SELECT receipt_json FROM media_curator_receipt_latest WHERE id = 1"
        ).fetchone()
        if receipt is not None:
            try:
                parsed_receipt = json.loads(receipt["receipt_json"])
            except (ValueError, TypeError):
                parsed_receipt = None
            if isinstance(parsed_receipt, dict):
                confirm_plex_removals(db, parsed_receipt)
    return _machine_response(result, 200)


# ── Background recommendation jobs ──────────────────────────
# A run can take 1-2 minutes (Pro mode / reasoning models). Calling the
# synchronous run_pipeline inline both exceeds the reverse-proxy read timeout
# (504s) and blocks uvicorn's single event loop for the whole run. So
# POST /api/run starts the run in a daemon thread and returns a job_id at once;
# the client polls /api/run/status/{job_id}. The container runs a single
# uvicorn worker, so an in-memory registry needs no cross-process coordination.
# Each background run saves its result through its own SQLite connection, so
# closing a browser tab cannot discard a completed tasting menu.
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()
_MAX_JOBS_RETAINED = 64


def _set_job(job_id: str, **fields: object) -> None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is not None:
            job.update(fields)


def _run_job(job_id: str, cfg: OmakaseConfig, profile_path: str) -> None:
    """Run the pipeline off the event loop; publish recs or error to the registry.

    Writes the payload before flipping ``status`` to its terminal value so a
    reader that sees a terminal status always sees a complete result.
    """
    try:
        with _jobs_lock:
            context = dict(_jobs[job_id])
        if cfg.llm_type == "codex":
            with request_context(context["user_id"], data_dir=context["data_dir"]):
                recs = run_pipeline(cfg)
        else:
            recs = run_pipeline(cfg)
        from omakase.plus.db import _configure_connection

        with sqlite3.connect(Path(context["data_dir"]) / "omakase-plus.db") as result_db:
            _configure_connection(result_db)
            cursor = result_db.execute(
                "INSERT INTO run_history (user_id, source, model, picks, lane) VALUES (?, ?, ?, ?, ?)",
                (
                    context["user_id"],
                    context["source"],
                    context["model"],
                    json.dumps([asdict(rec) for rec in recs]),
                    context["lane"],
                ),
            )
            run_id = cursor.lastrowid
            from omakase.plus.for_you_layout import mark_ai_refreshed

            mark_ai_refreshed(result_db, context["user_id"])
    except Exception as error:
        # Provider HTTP errors may embed keys in query strings. The browser
        # receives a safe explanation, never a provider URL or raw exception.
        if isinstance(error, AniListCatalogError):
            if error.category == "rate_limit":
                detail = "AniList reached a catalog rate limit. Wait a minute and try again."
            elif error.category == "transport":
                detail = "AniList could not respond to the catalog search. Try again later."
            else:
                detail = "AniList could not complete the catalog search. Try again later."
        elif isinstance(error, CodexJobError):
            detail = _clean_download_detail(error)
        elif isinstance(error, httpx.HTTPStatusError) and error.response.status_code in {401, 403}:
            detail = "Your AI provider refused authentication. Check its connection in Settings."
        elif isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 429:
            detail = "Your AI provider reached a rate limit. Wait a little and try again."
        elif isinstance(error, (TimeoutError, httpx.TimeoutException)):
            detail = "Your AI provider took too long to respond. Try this run again."
        elif isinstance(error, (ValueError, LLMOutputParseError)):
            detail = (
                "The AI returned an incomplete or invalid shortlist. Try another mood or model."
            )
        else:
            detail = "Discovery could not complete. Check your AI connection or try again."
        _set_job(job_id, detail=detail, status="error")
    else:
        _set_job(job_id, recs=recs, run_id=run_id, status="completed")
    finally:
        if profile_path:
            try:
                os.unlink(profile_path)
            except OSError:
                pass


_TRUTHY = {"1", "true", "yes", "on"}


def _signup_allowed(db=None) -> bool:
    """Return whether account creation is available for this deployment.

    Public (BYOK/Lite) deployments keep the historical contract: signup is
    closed unless the operator sets ``OMAKASE_PLUS_INVITE``. Private Plus
    deployments additionally allow the documented first-run bootstrap while the
    database has no accounts yet; once an account exists, registration is closed
    again unless the operator sets ``OMAKASE_PLUS_INVITE``, and then only for
    people who present that code (``_invite_required``).
    """
    if _invite_code():
        return True
    return _first_account(db)


def _invite_code() -> str:
    return os.getenv("OMAKASE_PLUS_INVITE", "").strip()


def _first_account(db) -> bool:
    """Return whether this is the first account of a new private install."""
    if not _private_plus_enabled() or db is None:
        return False
    return db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None


def _invite_required(db) -> bool:
    """Return whether the next account must present the invitation code."""
    return bool(_invite_code()) and not _first_account(db)


def _invite_accepted(db, supplied: str) -> bool:
    if not _invite_required(db):
        return True
    return secrets.compare_digest(
        supplied.strip().encode("utf-8", "replace"),
        _invite_code().encode("utf-8", "surrogateescape"),
    )


# ── Session cookie helpers ──────────────────────────────────

_SESSION_COOKIE = "omakase_session"


def _secure_session_cookie() -> bool:
    configured = os.getenv("OMAKASE_SESSION_COOKIE_SECURE", "").strip().lower()
    if configured:
        return configured in {"1", "true", "yes", "on"}
    return os.getenv("OMAKASE_PLUS_URL", "").lower().startswith("https://")


def _set_session_cookie(response: Response, session_id: str) -> None:
    response.set_cookie(
        key=_SESSION_COOKIE,
        value=session_id,
        httponly=True,
        max_age=session_max_age(),
        path="/plus",
        samesite="lax",
        secure=_secure_session_cookie(),
    )


def _delete_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=_SESSION_COOKIE,
        httponly=True,
        path="/plus",
        samesite="lax",
        secure=_secure_session_cookie(),
    )


# ── Login ───────────────────────────────────────────────────


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    request: Request, error: str = "", signed_out: str = "", db=Depends(get_db_or_none)
):
    return _login_form(request, db, error=error, signed_out=bool(signed_out))


def _login_form(
    request: Request, db, *, error: str, signed_out: bool = False, status_code: int = 200
):
    signup_open = _signup_allowed(db) or (db is None and _private_plus_enabled())
    return templates.TemplateResponse(
        request,
        "login.html",
        {"error": error, "signed_out": signed_out, "signup_open": signup_open},
        status_code=status_code,
    )


@router.post("/login", response_class=HTMLResponse)
async def login_post(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db=Depends(get_db),
):
    ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    _prune_login_attempts(now)
    _login_attempts[ip] = [t for t in _login_attempts[ip] if now - t < _RATE_WINDOW]

    # Check rate limit before verifying credentials
    if len(_login_attempts[ip]) >= _RATE_LIMIT:
        return _login_form(
            request, db, error="Too many login attempts. Try again later.", status_code=429
        )

    _login_attempts[ip].append(now)

    row = db.execute(
        "SELECT id, password_hash FROM users WHERE email = ?",
        (email,),
    ).fetchone()

    if row is None or not await asyncio.to_thread(verify_password, password, row["password_hash"]):
        return _login_form(request, db, error="Invalid email or password.")

    session_id = create_session(db, row["id"])
    response = RedirectResponse(url="/plus/home", status_code=302)
    _set_session_cookie(response, session_id)
    return response


# ── Signup ──────────────────────────────────────────────────


def _signup_form(request: Request, db, *, error: str, invite_code: str, status_code: int = 200):
    return templates.TemplateResponse(
        request,
        "signup.html",
        {
            "error": error,
            "invite_required": _invite_required(db),
            "invite_code": invite_code[:512],
        },
        status_code=status_code,
    )


@router.get("/signup", response_class=HTMLResponse)
async def signup_page(request: Request, error: str = "", invite: str = "", db=Depends(get_db)):
    if not _signup_allowed(db):
        return RedirectResponse(url="/plus/login", status_code=302)
    return _signup_form(request, db, error=error, invite_code=invite)


@router.post("/signup", response_class=HTMLResponse)
async def signup_post(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    invite_code: str = Form(""),
    db=Depends(get_db),
):
    if not _signup_allowed(db):
        return RedirectResponse(url="/plus/login", status_code=302)

    def fail(message: str, status_code: int = 200):
        return _signup_form(
            request, db, error=message, invite_code=invite_code, status_code=status_code
        )

    ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    _prune_login_attempts(now, _signup_attempts)
    _signup_attempts[ip] = [t for t in _signup_attempts[ip] if now - t < _RATE_WINDOW]
    if len(_signup_attempts[ip]) >= _RATE_LIMIT:
        return fail("Too many sign-up attempts. Try again in a minute.", 429)
    _signup_attempts[ip].append(now)

    # Checked before anything that looks at existing accounts.
    if not _invite_accepted(db, invite_code):
        if not invite_code.strip():
            return fail("Enter your invitation code.")
        return fail("That invitation code is not right.")

    if not email or not password:
        return fail("Email and password are required.")

    if password != confirm_password:
        return fail("Passwords do not match.")

    password_problem = validate_new_password(password)
    if password_problem is not None:
        return fail(password_problem)

    existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    if existing:
        return fail("Email already registered.")

    password_hash = await asyncio.to_thread(hash_password, password)
    # Another request may have created the first account while the password was hashed.
    # Nothing below waits, so this answer still holds when the row is written.
    if not _signup_allowed(db):
        return RedirectResponse(url="/plus/login", status_code=302)
    if not _invite_accepted(db, invite_code):
        return fail("Enter your invitation code.")
    cursor = db.execute(
        "INSERT INTO users (email, password_hash) VALUES (?, ?)",
        (email, password_hash),
    )
    user_id = cursor.lastrowid
    # Create an empty taste profile row
    db.execute(
        "INSERT INTO taste_profiles (user_id, content) VALUES (?, ?)",
        (user_id, ""),
    )
    db.commit()

    session_id = create_session(db, user_id)
    response = RedirectResponse(
        url="/plus/onboarding" if _private_plus_enabled() else "/plus/home",
        status_code=302,
    )
    _set_session_cookie(response, session_id)
    return response


# ── Logout ──────────────────────────────────────────────────


@router.post("/logout")
async def logout(request: Request, db=Depends(get_db), user=Depends(require_user)):
    del user
    session_id = request.cookies.get(_SESSION_COOKIE)
    if session_id:
        _delete_session(db, session_id)
    response = RedirectResponse(url="/plus/login?signed_out=1", status_code=302)
    _delete_session_cookie(response)
    return response


# ── Dashboard ───────────────────────────────────────────────


@router.get("/static/{asset_name}")
async def plus_static_asset(asset_name: str, request: Request):
    media_type = _STATIC_ASSETS.get(asset_name)
    if media_type is None:
        raise HTTPException(status_code=404)
    asset_path = _STATIC_DIR / asset_name
    if not asset_path.is_file():
        raise HTTPException(status_code=404)
    from omakase.plus.static_delivery import static_response

    return await run_in_threadpool(
        static_response,
        asset_path,
        media_type,
        request,
        version=templates.env.globals["asset_version"],
    )


@router.get("/static/ass/{asset_name}")
async def ass_runtime_asset(asset_name: str, request: Request):
    types = {
        "jassub.js": "application/javascript",
        "worker.js": "application/javascript",
        "jassub-worker.wasm": "application/wasm",
        "jassub-worker-modern.wasm": "application/wasm",
        "default.woff2": "font/woff2",
        "LICENSES.txt": "text/plain",
        "SOURCE.json": "application/json",
        "corresponding-source.tar.gz": "application/gzip",
    }
    if asset_name not in types:
        raise HTTPException(404)
    path = _STATIC_DIR / "ass" / asset_name
    if not path.is_file():
        raise HTTPException(404)
    from omakase.plus.static_delivery import static_response

    response = await run_in_threadpool(
        static_response,
        path,
        types[asset_name],
        request,
        version=templates.env.globals["asset_version"],
    )
    if asset_name == "worker.js":
        response.headers["Cross-Origin-Embedder-Policy"] = "require-corp"
    return response


@router.get("/static/services/{asset_name}")
async def service_identity_asset(asset_name: str, request: Request):
    if asset_name not in {
        "realdebrid.png",
        "plex.png",
        "riven.png",
        "seerr.png",
        "prowlarr.png",
        "anilist.png",
        "qbittorrent.png",
        "radarr.png",
        "sonarr.png",
        "tmdb.svg",
    }:
        raise HTTPException(404)
    path = _STATIC_DIR / "services" / asset_name
    if not path.is_file():
        raise HTTPException(404)
    from omakase.plus.static_delivery import static_response

    media_type = "image/svg+xml" if asset_name.endswith(".svg") else "image/png"
    return await run_in_threadpool(
        static_response,
        path,
        media_type,
        request,
        version=templates.env.globals["asset_version"],
    )


__all_tracking_helpers = (_coerce_optional_int, _coerce_optional_score, save_media_list_entry)


@router.get("/dashboard", include_in_schema=False)
async def dashboard(user=Depends(require_user)):
    del user
    return RedirectResponse(url="/plus/home", status_code=307)


def _product_context(request: Request, user, *, active_page: str) -> dict[str, object]:
    from omakase.plus import update_service
    from omakase.plus.web_playback_navigation import enabled as web_player_enabled

    cached_release = update_service.checker.status.release
    update_available = (
        cached_release if cached_release is not None and cached_release.newer else None
    )
    return {
        "email": user.email,
        "households_enabled": households.feature_enabled(),
        "household_request_key": uuid.uuid4().hex if households.feature_enabled() else "",
        "language_settings_enabled": language_settings_enabled(),
        "household_navigation": getattr(request.state, "household_navigation", None),
        **getattr(request.state, "account_avatar", {}),
        "active_page": active_page,
        "app_version": __version__,
        "csrf_token": _csrf_token(request),
        "native_tv_test_enabled": native_tv_test_enabled(),
        "native_tv_library_enabled": native_tv_library_enabled(),
        "web_player_enabled": web_player_enabled(),
        "update_available": update_available,
        "movies_enabled": _private_plus_enabled(),
        "review_mode": os.getenv("OMAKASE_PLUS_REVIEW_MODE", "").strip().casefold()
        in {"1", "true", "yes", "on"},
    }


router.include_router(create_google_router(templates, _set_session_cookie, _product_context))
router.include_router(create_connections_router(templates, _product_context))
router.include_router(create_receipts_router(templates, _product_context))
_cloud_web_streams = DebridStreams(
    subtitle_root=os.path.join(os.getenv("OMAKASE_DATA_DIR", "data"), "subtitles-web"),
    native_root=os.path.join(os.getenv("OMAKASE_DATA_DIR", "data"), "native-hls-web")
    if _private_plus_enabled()
    else None,
    subtitle_embedded_only=True,
)
router.include_router(
    create_debrid_router(
        templates,
        _product_context,
        streams=_cloud_web_streams,
    )
)
router.include_router(create_updates_router(templates, _product_context))
router.include_router(create_agent_router(templates, _product_context))
router.include_router(create_avatar_router(templates, _product_context))
router.include_router(
    create_movies_router(templates, _product_context, households_enabled=households.feature_enabled)
)
router.include_router(
    create_tv_router(templates, _product_context, households_enabled=households.feature_enabled)
)
router.include_router(
    create_search_router(templates, _product_context, households_enabled=households.feature_enabled)
)
router.include_router(
    create_household_router(templates, _product_context, enabled=households.feature_enabled)
)
router.include_router(create_notifications_router())
router.include_router(create_mal_router(templates, _product_context))
router.include_router(create_language_router(templates, _product_context))
router.include_router(create_history_artwork_router())
router.include_router(create_onboarding_router(templates, _product_context))
router.include_router(
    create_player_router(templates, _product_context, close_cloud_pass=_cloud_web_streams.drop_pass)
)
router.include_router(
    create_native_tv_test_router(
        templates,
        _product_context,
        subtitle_root=os.path.join(os.getenv("OMAKASE_DATA_DIR", "data"), "subtitles"),
        native_root=os.path.join(os.getenv("OMAKASE_DATA_DIR", "data"), "native-hls"),
    )
)


@router.get("/", include_in_schema=False)
async def plus_index(user=Depends(require_user)):
    del user
    return RedirectResponse(url="/plus/home", status_code=302)


@router.get("/home", response_class=HTMLResponse)
async def home_page(
    request: Request,
    message: str = "",
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.plus.providers import playback as playback_providers

    if pairing := resume_device_pairing(request):
        return pairing
    selected = (
        households.selected_scope(db, viewer_id=user.id) if households.feature_enabled() else None
    )
    personal_sel = (
        playback_providers.select(db, user.id)
        if (selected is None or selected.kind == "personal")
        else None
    )
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            **_product_context(request, user, active_page="home"),
            "cloud_playback": bool(personal_sel and personal_sel.cloud_route),
            "local_playback": bool(personal_sel and personal_sel.local_route),
            **home_view(
                db,
                user_id=user.id,
                library_scope=selected,
            ),
            "watch_history": viewing_history(
                db,
                user_id=user.id,
                limit=6,
                exclude_local_anime=selected is None or selected.kind == "personal",
            )["items"],
            "message": message,
        },
        headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
    )


@router.post("/home/layout")
async def save_home_layout(
    request: Request,
    action: str = "",
    target: str = "",
    rows: str = Form(""),
    hidden: list[str] = Form([]),
    spotlight_domain: str = Form(""),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    """Persist one profile's Home row order and optional default spotlight domain."""
    _require_csrf(request, csrf_token)
    from omakase.plus.home_shell import (
        HomeLayoutError,
        apply_layout_action,
        load_layout,
        save_layout,
    )

    try:
        preserve_spotlight = not spotlight_domain.strip()
        chosen_spotlight = (
            None
            if action == "reset" or spotlight_domain.strip() == "auto"
            else (spotlight_domain.strip() or None)
        )
        if action == "reset":
            preserve_spotlight = False
        if action in {"move-up", "move-down", "add", "remove"}:
            current = load_layout(db, user_id=user.id)["rows"]
            payload = apply_layout_action(current, action, target)
        elif action == "reset":
            payload = apply_layout_action([], "reset", "")
        else:
            if len(rows) > 256 or len(hidden) > 16:
                raise HomeLayoutError("That Home layout is too large")
            names = [name for name in rows.split(",") if name.strip()]
            out = {name for name in hidden if isinstance(name, str) and len(name) <= 40}
            payload = [{"id": name.strip(), "hidden": name.strip() in out} for name in names]
        save_layout(
            db,
            user_id=user.id,
            rows=payload,
            spotlight_domain=chosen_spotlight,
            preserve_spotlight=preserve_spotlight,
        )
    except HomeLayoutError as exc:
        return RedirectResponse(f"/plus/home?message={quote(str(exc))}", status_code=303)
    return RedirectResponse(
        "/plus/home?message=" + quote("Home rows saved for this profile."), status_code=303
    )


@router.post("/home/spotlight")
async def save_home_spotlight(
    request: Request,
    domain: str = Form(""),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    """Persist one profile's preferred Home Spotlight domain."""
    from omakase.plus.home_shell import HomeLayoutError, save_spotlight_domain

    if not domain and request.headers.get("content-type", "").startswith("application/json"):
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "Invalid JSON payload") from exc
        if isinstance(body, dict):
            domain = str(body.get("domain") or "")
            csrf_token = csrf_token or str(body.get("csrf_token") or "")
    _require_csrf(request, csrf_token or request.headers.get("X-CSRF-Token", ""))
    try:
        saved = save_spotlight_domain(db, user.id, domain)
    except HomeLayoutError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"status": "ok", "spotlight_domain": saved}


@router.post("/home/continue/hide")
async def hide_home_continue_item(
    request: Request,
    domain: str = Form(""),
    card_id: str = Form(""),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    """Hide one card from Home Continue Watching without deleting library files or history."""
    from omakase.plus.home_shell import HomeLayoutError, hide_continue_card

    if not domain and request.headers.get("content-type", "").startswith("application/json"):
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "Invalid JSON payload") from exc
        if isinstance(body, dict):
            domain = str(body.get("domain") or "")
            card_id = str(body.get("card_id") or "")
            csrf_token = csrf_token or str(body.get("csrf_token") or "")
    _require_csrf(request, csrf_token or request.headers.get("X-CSRF-Token", ""))
    try:
        hide_continue_card(db, user.id, domain=domain, card_id=card_id)
    except HomeLayoutError as exc:
        raise HTTPException(422, str(exc)) from exc
    if "application/json" in request.headers.get("accept", ""):
        return {"ok": True}
    return RedirectResponse("/plus/home", status_code=303)


@router.post("/home/continue/mark-watched")
async def mark_home_continue_watched(
    request: Request,
    domain: str = Form(""),
    card_id: str = Form(""),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    """Mark one Home Continue Watching item as watched and remove it from Continue Watching."""
    from omakase.plus.discover_tracking import save_discover_track
    from omakase.plus.home_shell import watchlist_item

    if not domain and request.headers.get("content-type", "").startswith("application/json"):
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(400, "Invalid JSON payload") from exc
        if isinstance(body, dict):
            domain = str(body.get("domain") or "")
            card_id = str(body.get("card_id") or "")
            csrf_token = csrf_token or str(body.get("csrf_token") or "")
    _require_csrf(request, csrf_token or request.headers.get("X-CSRF-Token", ""))
    cleaned_domain = domain.strip().lower()
    if cleaned_domain == "movies":
        cleaned_domain = "movie"
    cleaned_key = card_id.strip()
    track_body: dict[str, object] | None = None
    if cleaned_domain == "anime" and cleaned_key.isdigit():
        mon = db.execute(
            "SELECT anilist_id, title, expected_episodes FROM media_monitors WHERE user_id=? AND id=?",
            (user.id, int(cleaned_key)),
        ).fetchone()
        if mon is not None:
            expected = (
                int(mon["expected_episodes"])
                if mon["expected_episodes"] and int(mon["expected_episodes"]) > 0
                else None
            )
            track_body = {
                "kind": "anime",
                "media_id": int(mon["anilist_id"]),
                "title": mon["title"],
                "status": "completed",
                "progress": expected,
                "episode_total": expected,
            }
    elif cleaned_domain == "movie" and cleaned_key.startswith("tt") and cleaned_key[2:].isdigit():
        row = db.execute(
            "SELECT tmdb_id, title FROM movie_catalog WHERE user_id=? AND imdb_id=?",
            (user.id, cleaned_key),
        ).fetchone()
        if row is not None:
            track_body = {
                "kind": "movie",
                "media_id": row["tmdb_id"],
                "imdb_id": cleaned_key,
                "title": row["title"],
                "status": "completed",
            }
    elif cleaned_domain == "tv" and cleaned_key.isdigit():
        row = db.execute(
            "SELECT metadata_json FROM tv_catalog WHERE user_id=? AND tmdb_id=?",
            (user.id, int(cleaned_key)),
        ).fetchone()
        if row is not None:
            try:
                meta = json.loads(row["metadata_json"] or "{}")
            except (TypeError, ValueError):
                meta = {}
            track_body = {
                "kind": "tv",
                "media_id": int(cleaned_key),
                "title": str(meta.get("title") or f"TV {cleaned_key}"),
                "status": "completed",
            }
    if track_body is None and cleaned_domain in {"anime", "movie", "tv"}:
        track_body = watchlist_item(db, user_id=user.id, domain=cleaned_domain, key=cleaned_key)
    if track_body is None:
        raise HTTPException(422, "Choose a valid Continue Watching item")
    status_code, payload = await save_discover_track(db, user.id, track_body)
    if status_code != 200:
        raise HTTPException(status_code, str(payload.get("detail") or "Could not mark watched"))
    if "application/json" in request.headers.get("accept", ""):
        return {"ok": True}
    return RedirectResponse("/plus/home", status_code=303)


@router.get("/media/{anilist_id}/poster")
async def anime_poster(
    anilist_id: int,
    user=Depends(require_user),
):
    """Serve cached AniList artwork through the authenticated Omakase origin."""
    del user
    try:
        payload, content_type = await poster_bytes(anilist_id)
        payload, content_type = await run_in_threadpool(optimized_artwork, payload, kind="poster")
    except PosterUnavailable:
        return Response(
            content=_TRANSPARENT_POSTER_PLACEHOLDER,
            media_type="image/svg+xml",
            headers={
                "Cache-Control": "private, max-age=300",
                "X-Omakase-Poster": "unavailable",
            },
        )
    return Response(
        content=payload,
        media_type=content_type,
        headers={"Cache-Control": "private, max-age=86400, stale-while-revalidate=604800"},
    )


@router.get("/media/{anilist_id}/banner")
async def anime_banner(anilist_id: int, size: str = "", user=Depends(require_user)):
    """Serve bounded wide AniList artwork through the authenticated origin."""
    del user
    try:
        payload, content_type = await banner_bytes(anilist_id)
        payload, content_type = await run_in_threadpool(
            optimized_artwork, payload, kind=wide_artwork_kind(size)
        )
    except PosterUnavailable:
        return Response(
            content=_TRANSPARENT_POSTER_PLACEHOLDER,
            media_type="image/svg+xml",
            headers={"Cache-Control": "private, max-age=300"},
        )
    return Response(
        content=payload,
        media_type=content_type,
        headers={"Cache-Control": "private, max-age=86400, stale-while-revalidate=604800"},
    )


@router.get("/library", response_class=HTMLResponse)
async def library_page(
    request: Request,
    lifecycle: str = "all",
    state: str = "all",
    provider: str = "all",
    content_type: str = "all",
    query: str = "",
    message: str = "",
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.plus.providers import playback as playback_providers

    selection = playback_providers.select(db, user.id)
    cloud_playback = selection.cloud_route
    local_playback = selection.local_route
    selected = None
    if households.feature_enabled():
        selected = households.selected_scope(db, viewer_id=user.id)
        if selected.kind == "household":
            from omakase.plus.household_views import collection

            data = collection(db, selected, domain="anime", query=query)
            return templates.TemplateResponse(
                request,
                "household_media.html",
                {
                    **_product_context(request, user, active_page="library"),
                    **data,
                    "item": None,
                    "csrf_token": _csrf_token(request),
                },
                headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
            )
    try:
        titles = library_titles(
            db,
            user_id=user.id,
            library_scope=selected,
            lifecycle=lifecycle,
            state=state,
            provider=provider,
            content_type=content_type,
            query=query,
        )
    except ProductViewError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if lifecycle in {"all", "available", "in_progress"}:
        titles = [
            item
            for item in titles
            if (item["watch_status"] != "completed" or item["resurfaced"])
            and (
                item.get("play_url")
                or item.get("episode_play_urls")
                or (
                    not cloud_playback
                    and not local_playback
                    and min(item["usable"], item["plex_visible"]) > 0
                )
                # Nobody can say what is available, and hiding titles would look like losing them.
                or (
                    (selection.unreadable or item.get("availability_unknown"))
                    and lifecycle != "available"
                )
            )
        ]
    title_suggestions = [
        row["title"]
        for row in db.execute(
            """SELECT m.title FROM media_monitors m
               WHERE m.user_id=? AND NOT EXISTS (
                   SELECT 1 FROM library_items i JOIN personal_libraries p
                   ON p.library_id=i.library_id WHERE p.user_id=m.user_id
                   AND i.domain='anime' AND i.state='removed'
                   AND i.canonical_id=CAST(m.anilist_id AS TEXT)
                   AND i.season_number=COALESCE(m.season_number,0))
               ORDER BY m.active DESC, m.title COLLATE NOCASE, m.id LIMIT 150""",
            (user.id,),
        )
    ]
    return templates.TemplateResponse(
        request,
        "library.html",
        {
            **_product_context(request, user, active_page="library"),
            "titles": titles,
            "saved_picks": saved_watchlist(db, user_id=user.id) if lifecycle == "all" else [],
            "lifecycle_filter": lifecycle,
            "state_filter": state,
            "provider_filter": provider,
            "content_type_filter": content_type,
            "cloud_playback": cloud_playback,
            "local_playback": local_playback,
            "direct_playback": cloud_playback or local_playback,
            "playback_unreadable": selection.unreadable,
            "plex_library": latest_plex_library_summary(db),
            "query": query,
            "title_suggestions": title_suggestions,
            "message": message,
        },
    )


@router.get("/watchlist", response_class=HTMLResponse)
async def watchlist_page(
    request: Request,
    kind: str = "all",
    q: str = "",
    message: str = "",
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.plus.product_views import unified_watchlist

    clean_kind = str(kind or "all").strip().lower()
    if clean_kind == "movies":
        clean_kind = "movie"
    if clean_kind not in {"all", "anime", "movie", "tv"}:
        clean_kind = "all"
    all_items = unified_watchlist(db, user_id=user.id, kind="all", query="")
    counts = {
        "all": len(all_items),
        "anime": sum(1 for item in all_items if item["kind"] == "anime"),
        "movie": sum(1 for item in all_items if item["kind"] == "movie"),
        "tv": sum(1 for item in all_items if item["kind"] == "tv"),
    }
    clean_query = q.strip()[:100]
    filtered_items = unified_watchlist(db, user_id=user.id, kind=clean_kind, query=clean_query)
    return templates.TemplateResponse(
        request,
        "watchlist.html",
        {
            **_product_context(request, user, active_page="watchlist"),
            "items": filtered_items,
            "counts": counts,
            "active_kind": clean_kind,
            "query": clean_query,
            "message": message.strip()[:240],
            "personal_requests": _personal_for_you(db, user.id),
        },
        headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
    )


@router.post("/watchlist/{anilist_id}/remove")
async def remove_saved_pick(
    request: Request,
    anilist_id: int,
    csrf_token: str = Form(""),
    next: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    # This action removes a local saved pick only. The media pipeline and AniList
    # history remain separate.
    _require_csrf(request, csrf_token)
    db.execute(
        "DELETE FROM anilist_plannings WHERE user_id = ? AND anilist_id = ? "
        "AND NOT EXISTS (SELECT 1 FROM media_monitors "
        "WHERE user_id = ? AND anilist_id = ?)",
        (user.id, anilist_id, user.id, anilist_id),
    )
    db.commit()
    target = "/plus/watchlist" if next == "/plus/watchlist" else "/plus/library"
    return RedirectResponse(target, status_code=303)


@router.post("/watchlist/media/{kind}/{canonical_id}/remove")
async def remove_saved_media_pick(
    request: Request,
    kind: str,
    canonical_id: str,
    csrf_token: str = Form(""),
    next: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.plus.product_views import remove_media_watchlist

    _require_csrf(request, csrf_token)
    if kind not in {"movie", "tv"}:
        raise HTTPException(404, "Not found")
    clean_id = canonical_id.strip()
    if kind == "movie" and not re.fullmatch(r"tt[0-9]{7,10}", clean_id):
        raise HTTPException(422, "Invalid movie identity")
    if kind == "tv" and not re.fullmatch(r"[1-9][0-9]{0,9}", clean_id):
        raise HTTPException(422, "Invalid TV identity")
    remove_media_watchlist(db, user_id=user.id, kind=kind, canonical_id=clean_id)
    discover_hub.invalidate_screen_cache(user.id, "movies" if kind == "movie" else "tv")
    if next == "/plus/watchlist":
        target = "/plus/watchlist"
    else:
        target = "/plus/movies" if kind == "movie" else "/plus/tv"
    return RedirectResponse(target, status_code=303)


def _render_add_page(
    request: Request,
    user,
    *,
    options=(),
    query: str = "",
    season: str = "",
    message: str = "",
    status_code: int = 200,
):
    return templates.TemplateResponse(
        request,
        "add.html",
        {
            **_product_context(request, user, active_page="add"),
            "options": tuple(options),
            "query": query,
            "season": season,
            "message": message,
        },
        status_code=status_code,
    )


@router.get("/add", response_class=HTMLResponse)
async def add_page(
    request: Request,
    message: str = "",
    user=Depends(require_user),
):
    del request, user
    location = "/plus/discover"
    if message:
        location += f"?message={quote(message, safe='')}"
    return RedirectResponse(url=location, status_code=302)


@router.post("/add/preview", response_class=HTMLResponse)
async def add_preview(
    request: Request,
    query: str = Form(""),
    season: str = Form(""),
    csrf_token: str = Form(""),
    user=Depends(require_user),
):
    _require_csrf(request, csrf_token)
    from omakase.plus.direct import search_direct_requests

    try:
        options = await run_in_threadpool(search_direct_requests, query, season=season)
    except (ValueError, httpx.HTTPError) as exc:
        return _render_add_page(
            request,
            user,
            query=query,
            season=season,
            message="AniList is temporarily rate-limiting requests. Wait a few seconds and try again."
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429
            else _clean_download_detail(exc),
            status_code=422,
        )
    if not options:
        return _render_add_page(
            request,
            user,
            query=query,
            season=season,
            message="No matching anime was found on AniList.",
            status_code=404,
        )
    return _render_add_page(
        request,
        user,
        options=options,
        query=query,
        season=season,
    )


@router.post("/add/acquire")
async def add_acquire(
    request: Request,
    anilist_id: int = Form(...),
    season: str = Form(""),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    from omakase.plus.direct import resolve_direct_request

    form = await request.form()
    shared_submission = "shared_intent" in form or "household_library_id" in form
    if shared_submission and (
        not households.feature_enabled()
        or households.selected_scope(db, viewer_id=user.id).kind != "household"
    ):
        raise HTTPException(409, "Select the shared library before submitting this title.")
    try:
        target = await run_in_threadpool(resolve_direct_request, str(anilist_id), season=season)
    except (ValueError, httpx.HTTPError) as exc:
        friendly = (
            "AniList is temporarily rate-limiting requests. Wait a few seconds and try again."
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429
            else _clean_download_detail(exc)
        )
        return RedirectResponse(
            url=f"/plus/add?message={quote(friendly, safe='')}",
            status_code=302,
        )
    shared = _shared_anime_response(request, user, db, (target,), form)
    if shared is None and shared_submission:
        raise HTTPException(409, "Select the shared library before submitting this title.")
    if shared is not None:
        return shared
    monitor_id = await in_worker_thread(db, _enroll_media_target, user, target)
    receipt = await run_media_sync(
        db,
        entrypoint="product_add",
        monitor_ids=(monitor_id,),
    )
    message = (
        "Added. Omakase will keep looking while the current media sync finishes."
        if receipt.outcome == "already_running"
        else f"Added. {receipt.monitor_results[0].detail}"
        if any(result.outcome == "waiting" for result in receipt.monitor_results)
        else "Added. The first media check has completed."
    )
    return RedirectResponse(
        url=f"/plus/library/{monitor_id}?message={quote(message, safe='')}",
        status_code=302,
    )


_LIST_NAMES = {
    "CURRENT": "Watching",
    "COMPLETED": "Completed",
    "PAUSED": "Paused",
    "DROPPED": "Dropped",
    "REPEATING": "Rewatching",
}


def _plan_notice(db, user_id: int, anilist_status: str) -> str:
    """Say where a title that was just planned is really saved."""
    if anilist_status == "PLANNING":
        return "Added to your AniList plan."
    if name := _LIST_NAMES.get(anilist_status):
        return f"This title is already on your AniList list as {name}. Nothing was changed there."
    signed_in = db.execute(
        "SELECT 1 FROM user_secrets WHERE user_id = ? AND key_name = 'anilist_oauth_token'",
        (user_id,),
    ).fetchone()
    if signed_in:
        return "Saved in Omakase. AniList did not confirm it, so check your list there."
    return "Saved in Omakase only. Connect AniList in Settings to plan titles there too."


def _plan_again(db, user_id: int, anilist_id: int, saved_status: str) -> str:
    """Answer for a title that is saved already, and catch up on AniList if it is not there."""
    if name := _LIST_NAMES.get(saved_status):
        return f"Already on your list as {name}."
    anilist_status = _plan_on_anilist(db, user_id, anilist_id)
    if anilist_status == "PLANNING":
        return "This title is in your AniList plan."
    if anilist_status:
        db.execute(
            "UPDATE anilist_plannings SET status = ? WHERE user_id = ? AND anilist_id = ?",
            (anilist_status, user_id, anilist_id),
        )
        db.commit()
    return _plan_notice(db, user_id, anilist_status)


def _save_planning(db, user_id: int, anilist_id: int, title: str, status: str) -> int:
    """Keep one plan per title, also when two requests waited for AniList together."""
    db.execute(
        """INSERT INTO anilist_plannings (user_id, anilist_id, title, status)
           SELECT ?, ?, ?, ? WHERE NOT EXISTS
             (SELECT 1 FROM anilist_plannings WHERE user_id = ? AND anilist_id = ?)""",
        (user_id, anilist_id, title, status, user_id, anilist_id),
    )
    row = db.execute(
        "SELECT id FROM anilist_plannings WHERE user_id = ? AND anilist_id = ? ORDER BY id DESC",
        (user_id, anilist_id),
    ).fetchone()
    return int(row["id"])


def _plan_title(db, user_id: int, anilist_id: int, title: str) -> str:
    existing = db.execute(
        "SELECT status FROM anilist_plannings WHERE user_id = ? AND anilist_id = ?",
        (user_id, anilist_id),
    ).fetchone()
    if existing is not None:
        return _plan_again(db, user_id, anilist_id, existing["status"])
    anilist_status = _plan_on_anilist(db, user_id, anilist_id)
    _save_planning(db, user_id, anilist_id, title, anilist_status or "PLANNING")
    db.commit()
    return _plan_notice(db, user_id, anilist_status)


@router.post("/add/plan")
async def add_plan(
    request: Request,
    anilist_id: int = Form(...),
    title: str = Form(""),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    try:
        message = await in_worker_thread(db, _plan_title, user.id, anilist_id, title)
    except SecretUnreadable:
        message = f"{_ANILIST_UNREADABLE} Your list was not changed."
    return RedirectResponse(
        url=f"/plus/add?message={quote(message, safe='')}",
        status_code=302,
    )


@router.get("/library/{monitor_id}", response_class=HTMLResponse)
async def title_page(
    request: Request,
    monitor_id: int,
    message: str = "",
    completed: bool = False,
    library_id: str | None = None,
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.plus import title_reviews
    from omakase.plus.providers import playback as playback_providers

    if library_id is not None or households.feature_enabled():
        selected = (
            households.resolve_scope(db, viewer_id=user.id, library_id=library_id)
            if library_id is not None
            else households.selected_scope(db, viewer_id=user.id)
        )
        if selected.kind == "household":
            # A monitor URL is never itself an access grant to another account.
            match = db.execute(
                "SELECT i.id FROM library_items i JOIN library_resources r ON r.id=i.resource_id WHERE i.library_id=? AND i.state='active' AND r.domain='anime' AND r.owner_user_id=? AND r.legacy_id=?",
                (selected.library_id, selected.operational_owner_id, str(monitor_id)),
            ).fetchone()
            if match is None:
                raise HTTPException(404, "Title is not in the selected library")
            return RedirectResponse(
                f"/plus/libraries/{selected.library_id}/items/{match['id']}",
                status_code=307,
                headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
            )
    title = title_detail(db, user_id=user.id, monitor_id=monitor_id)
    if title is None:
        raise HTTPException(status_code=404, detail="Media title not found")
    from omakase.plus.discover_hub import cached_anime_trailer
    from omakase.plus.local_list import local_removed

    title["local_list_removed"] = local_removed(
        db, user_id=user.id, anilist_id=title["anilist_id"], season=title["season_number"]
    )
    if not title.get("trailer"):
        trailer = cached_anime_trailer(title["anilist_id"])
        if trailer:
            title["trailer"] = trailer
    title.update(cached_title_languages(title))
    if title["local_list_removed"]:
        title["active"] = False
        title["can_recheck"] = False
        title["play_url"] = None
    title.update(await ensure_anime_synopsis(db, user_id=user.id, anilist_id=title["anilist_id"]))
    tracker = db.execute(
        """SELECT o.sync_state FROM tracker_sync_outbox o
           JOIN watch_entries w ON w.id=o.watch_entry_id
           WHERE w.monitor_id=? AND o.user_id=? ORDER BY o.id DESC LIMIT 1""",
        (monitor_id, user.id),
    ).fetchone()
    back_from_discover = request.query_params.get("from") == "discover"
    return templates.TemplateResponse(
        request,
        "title.html",
        {
            **_product_context(request, user, active_page="library"),
            "title": title,
            "back_href": "/plus/discover" if back_from_discover else "/plus/library",
            "back_label": "For You" if back_from_discover else "Your anime",
            "playback_unreadable": playback_providers.select(db, user.id).unreadable,
            "cloud_playback": playback_providers.select(db, user.id).cloud_route,
            "local_playback": playback_providers.select(db, user.id).local_route,
            "direct_playback": playback_providers.select(db, user.id).direct_playback_route,
            "message": message,
            "completed": completed,
            "tracker_state": tracker["sync_state"] if tracker else None,
            "review_comment": title_reviews.read(db, user.id, "anime", title["anilist_id"])
            .get(0, {})
            .get("comment", ""),
            "remove_completed_from_plex": get_completion_cleanup_preference(db, user_id=user.id),
        },
    )


def _watch_action_redirect(
    monitor_id: int, message: str, *, completed: bool = False
) -> RedirectResponse:
    return RedirectResponse(
        url=f"/plus/library/{monitor_id}?message={quote(message, safe='')}{'&completed=1' if completed else ''}",
        status_code=302,
    )


def _watch_action_error(monitor_id: int, error: Exception) -> RedirectResponse:
    detail = " ".join(str(error).split()).strip()[:180] or "Watch progress was not changed."
    return _watch_action_redirect(monitor_id, detail)


def _completion_message(result) -> str:
    message = "Marked complete and moved to Completed."
    cleanup = result.cleanup or {}
    if cleanup.get("status") == "awaiting_plex":
        message += f" {cleanup['detail']}. Your history and rating are saved."
    elif cleanup.get("status") == "blocked":
        message += " Automatic cleanup needs attention; your history and rating are saved."
    elif cleanup.get("status") in {"kept", "deferred"}:
        message += f" {cleanup['detail']}."
    return message


async def _sync_manual_watch(db, result) -> None:
    if result.outbox_id is None or os.getenv("OMAKASE_PLUS_REVIEW_MODE", "").lower() == "true":
        return
    from omakase.plus.db import worker_connection
    from omakase.plus.watch.anilist_sync import process_tracker_outbox

    def _run():
        with worker_connection(db) as connection:
            process_tracker_outbox(connection, outbox_id=result.outbox_id)

    await run_in_threadpool(_run)


@router.post("/library/{monitor_id}/watch/next")
async def watch_next_episode(
    request: Request,
    monitor_id: int,
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    entry = get_watch_entry(db, user_id=user.id, monitor_id=monitor_id)
    episode = (entry.progress_episodes if entry is not None else 0) + 1
    try:
        result = ingest_watch_event(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
            event=WatchEvent.progress(
                source="manual",
                episode=episode,
                confidence="manual",
                event_key=f"manual:{uuid.uuid4().hex}",
            ),
            observed_at=_canonical_now(),
        )
    except (ValueError, WatchServiceError) as exc:
        return _watch_action_error(monitor_id, exc)
    message = (
        _completion_message(result)
        if result.entry.status == "completed"
        else f"Progress updated through episode {result.entry.progress_episodes}."
    )
    await _sync_manual_watch(db, result)
    return _watch_action_redirect(monitor_id, message, completed=result.entry.status == "completed")


@router.post("/library/{monitor_id}/watch/continue")
async def watch_continue_episode(
    request: Request,
    monitor_id: int,
    episode: int = Form(...),
    watch_revision: int = Form(...),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    try:
        result = continue_new_episode(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
            episode=episode,
            expected_revision=watch_revision,
            observed_at=_canonical_now(),
        )
    except (ValueError, WatchServiceError) as exc:
        return _watch_action_error(monitor_id, exc)
    await _sync_manual_watch(db, result)
    return _watch_action_redirect(
        monitor_id,
        f"Progress updated through episode {result.entry.progress_episodes}.",
        completed=result.entry.status == "completed",
    )


@router.post("/library/{monitor_id}/watch/episode")
async def watch_exact_episode(
    request: Request,
    monitor_id: int,
    episode: int = Form(...),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    try:
        result = ingest_watch_event(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
            event=WatchEvent.progress(
                source="manual",
                episode=episode,
                confidence="manual",
                event_key=f"manual:{uuid.uuid4().hex}",
            ),
            observed_at=_canonical_now(),
        )
    except (ValueError, WatchServiceError) as exc:
        return _watch_action_error(monitor_id, exc)
    message = (
        _completion_message(result)
        if result.entry.status == "completed"
        else f"Progress updated through episode {result.entry.progress_episodes}."
    )
    await _sync_manual_watch(db, result)
    return _watch_action_redirect(monitor_id, message, completed=result.entry.status == "completed")


def _watch_score(text: str) -> float | None:
    """A score from a form: blank, or 1 to 10 in half steps. A whole score stays an int."""
    if not text.strip():
        return None
    try:
        score = float(text)
    except ValueError:
        score = 0.0
    if not 1 <= score <= 10 or score * 2 != int(score * 2):
        raise ValueError("Score must be from 1 to 10 in half steps")
    return int(score) if score.is_integer() else score


@router.post("/library/{monitor_id}/watch/complete")
async def watch_mark_complete(
    request: Request,
    monitor_id: int,
    csrf_token: str = Form(""),
    score_ten: str = Form(""),
    comment: str | None = Form(None),
    completion_policy_present: str = Form(""),
    keep_completed_in_plex: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.plus import title_reviews

    _require_csrf(request, csrf_token)
    try:
        note = title_reviews.clean_comment(comment) if comment is not None else None
        score = _watch_score(score_ten)
        if completion_policy_present == "1":
            set_keep_completed_in_plex(
                db, user_id=user.id, monitor_id=monitor_id, keep=keep_completed_in_plex == "1"
            )
        result = ingest_watch_event(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
            event=WatchEvent.complete(
                source="manual",
                event_key=f"manual:{uuid.uuid4().hex}",
            ),
            observed_at=_canonical_now(),
            score_ten=score,
        )
        if note is not None:
            title_reviews.save(db, user.id, "anime", result.entry.anilist_id, comment=note)
        db.commit()
    except (ValueError, WatchServiceError) as exc:
        db.rollback()
        return _watch_action_error(monitor_id, exc)
    await _sync_manual_watch(db, result)
    return _watch_action_redirect(monitor_id, _completion_message(result), completed=True)


@router.post("/library/{monitor_id}/completion-cleanup/retry")
async def retry_completed_plex_cleanup(
    request: Request,
    monitor_id: int,
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    try:
        result = retry_completion_cleanup(
            db, user_id=user.id, monitor_id=monitor_id, requested_at=_canonical_now()
        )
        db.commit()
    except TitleRemovalError as exc:
        db.rollback()
        return _watch_action_error(monitor_id, exc)
    answers = {
        "awaiting_plex": "Removal from Plex is queued.",
        "plex_removed": "Removal started.",
        "disabled": "Nothing was removed. Automatic cleanup is off or no longer applies here.",
    }
    message = answers.get(result["status"]) or result["detail"]
    return _watch_action_redirect(monitor_id, message, completed=True)


@router.post("/library/{monitor_id}/keep-files")
async def keep_finished_files(
    monitor_id: int,
    request: Request,
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    """Call off the automatic deletion of a finished anime."""
    _require_csrf(request, csrf_token)
    if not db.execute(
        "SELECT 1 FROM media_monitors WHERE id = ? AND user_id = ?", (monitor_id, user.id)
    ).fetchone():
        raise HTTPException(404, "Media title not found")
    server_files.keep_anime(db, monitor_id)
    db.commit()
    return _watch_action_redirect(monitor_id, "The files stay on this server.", completed=True)


@router.post("/library/{monitor_id}/watch/reopen")
@router.post("/library/{monitor_id}/watch/correct")
async def watch_reopen_or_correct(
    request: Request,
    monitor_id: int,
    episode: int = Form(...),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    try:
        result = ingest_watch_event(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
            event=WatchEvent.reopen(
                episode=episode,
                event_key=f"manual:{uuid.uuid4().hex}",
                force=True,
            ),
            observed_at=_canonical_now(),
        )
    except (ValueError, WatchServiceError) as exc:
        return _watch_action_error(monitor_id, exc)
    return _watch_action_redirect(
        monitor_id,
        f"Progress corrected to episode {result.entry.progress_episodes}.",
    )


@router.post("/library/{monitor_id}/watch/confirm/{confirmation_id}/accept")
async def watch_confirmation_accept(
    request: Request,
    monitor_id: int,
    confirmation_id: int,
    episode: int = Form(0),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    try:
        resolved = resolve_watch_confirmation(
            db,
            user_id=user.id,
            confirmation_id=confirmation_id,
            accepted=True,
            episode=episode if episode > 0 else None,
            observed_at=_canonical_now(),
        )
    except (ValueError, WatchServiceError) as exc:
        return _watch_action_error(monitor_id, exc)
    progress = resolved.ingest_result.entry.progress_episodes if resolved.ingest_result else 0
    return _watch_action_redirect(monitor_id, f"Confirmed through episode {progress}.")


@router.post("/library/{monitor_id}/watch/confirm/{confirmation_id}/dismiss")
async def watch_confirmation_dismiss(
    request: Request,
    monitor_id: int,
    confirmation_id: int,
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    try:
        resolve_watch_confirmation(
            db,
            user_id=user.id,
            confirmation_id=confirmation_id,
            accepted=False,
            observed_at=_canonical_now(),
        )
    except (ValueError, WatchServiceError) as exc:
        return _watch_action_error(monitor_id, exc)
    return _watch_action_redirect(monitor_id, "Watch suggestion dismissed.")


def _anime_completion_review(db, *, user_id: int, monitor_id: int, anilist_id: int) -> dict:
    from omakase.plus import title_reviews

    entry = db.execute(
        "SELECT id, status FROM watch_entries WHERE user_id = ? AND monitor_id = ?",
        (user_id, monitor_id),
    ).fetchone()
    is_completed = bool(entry and entry["status"] == "completed")
    score_ten = None
    if entry is not None:
        ev = db.execute(
            """SELECT score_ten FROM watch_events
               WHERE watch_entry_id = ? AND user_id = ?
                 AND disposition = 'accepted' AND score_ten IS NOT NULL
               ORDER BY id DESC LIMIT 1""",
            (entry["id"], user_id),
        ).fetchone()
        if ev is not None:
            score_ten = ev["score_ten"]
    if score_ten is None:
        legacy = db.execute(
            """SELECT score_ten FROM tracker_media_actions
               WHERE user_id = ? AND tracker IN ('anilist', 'myanimelist')
                 AND media_id = ? AND action = 'completed' AND score_ten IS NOT NULL
               ORDER BY id DESC LIMIT 1""",
            (user_id, anilist_id),
        ).fetchone()
        if legacy is not None:
            score_ten = legacy["score_ten"]
    comment = title_reviews.read(db, user_id, "anime", anilist_id).get(0, {}).get("comment", "")
    return {"is_completed": is_completed, "score_ten": score_ten, "comment": comment}


def _render_title_removal(
    request: Request,
    user,
    preview: dict,
    db,
    *,
    error: str = "",
    status_code: int = 200,
):
    from omakase.plus.providers import playback as playback_providers

    if not error and (preview["asset_count"] or preview["progress"]):
        error = REMOVAL_PAUSED if background_paused(db, user.id) else ""
    return templates.TemplateResponse(
        request,
        "title_remove.html",
        {
            **_product_context(request, user, active_page="library"),
            "removal": preview,
            "cloud_playback": playback_providers.select(db, user.id).cloud_route,
            "local_playback": playback_providers.select(db, user.id).local_route,
            "direct_playback": playback_providers.select(db, user.id).direct_playback_route,
            "completion_review": _anime_completion_review(
                db,
                user_id=user.id,
                monitor_id=int(preview["monitor_id"]),
                anilist_id=int(preview["anilist_id"]),
            ),
            "error": error,
        },
        status_code=status_code,
    )


def _selected_monitor_ids(values: list[object]) -> tuple[int, ...]:
    try:
        monitor_ids = tuple(int(str(value)) for value in values)
    except (TypeError, ValueError) as exc:
        raise TitleRemovalError("Every selected title id must be a positive integer") from exc
    if any(monitor_id <= 0 for monitor_id in monitor_ids):
        raise TitleRemovalError("Every selected title id must be a positive integer")
    return monitor_ids


def _render_bulk_title_removal(
    request: Request,
    user,
    preview: dict,
    *,
    error: str = "",
    status_code: int = 200,
):
    return templates.TemplateResponse(
        request,
        "bulk_cleanup.html",
        {
            **_product_context(request, user, active_page="library"),
            "cleanup": preview,
            "error": error,
        },
        status_code=status_code,
    )


@router.post("/library/completed/cleanup/preview", response_class=HTMLResponse)
async def completed_library_cleanup_preview(
    request: Request,
    user=Depends(require_user),
    db=Depends(get_db),
):
    form = await request.form()
    _require_csrf(request, str(form.get("csrf_token", "")))
    require_readable_connections(db, user.id)
    try:
        monitor_ids = _selected_monitor_ids(list(form.getlist("monitor_id")))
        preview = bulk_title_removal_preview(
            db,
            user_id=user.id,
            monitor_ids=monitor_ids,
        )
    except TitleRemovalError as exc:
        preview = bulk_title_removal_preview(db, user_id=user.id, monitor_ids=())
        return _render_bulk_title_removal(
            request,
            user,
            preview,
            error=str(exc),
            status_code=422,
        )
    return _render_bulk_title_removal(request, user, preview)


@router.post("/library/completed/cleanup/request")
async def request_completed_library_cleanup(
    request: Request,
    user=Depends(require_user),
    db=Depends(get_db),
):
    form = await request.form()
    _require_csrf(request, str(form.get("csrf_token", "")))
    raw_monitor_ids = list(form.getlist("monitor_id"))
    try:
        monitor_ids = _selected_monitor_ids(raw_monitor_ids)
        preview = bulk_title_removal_preview(
            db,
            user_id=user.id,
            monitor_ids=monitor_ids,
        )
        receipt = request_bulk_title_removal(
            db,
            user_id=user.id,
            monitor_ids=monitor_ids,
            confirmation=str(form.get("confirmation", "")),
            requested_at=_canonical_now(),
        )
    except TitleRemovalError as exc:
        try:
            preview = bulk_title_removal_preview(
                db,
                user_id=user.id,
                monitor_ids=_selected_monitor_ids(raw_monitor_ids),
            )
        except TitleRemovalError:
            preview = bulk_title_removal_preview(db, user_id=user.id, monitor_ids=())
        return _render_bulk_title_removal(
            request,
            user,
            preview,
            error=str(exc),
            status_code=422,
        )
    order = (
        "Open a title to see what was deleted"
        if preview["cloud_only"]
        else f"Plex proof is required before eligible {preview['source']} media is deleted"
    )
    message = (
        f"Cleanup started for {receipt['requested']} completed title"
        f"{'s' if receipt['requested'] != 1 else ''}. {order}; AniList was not changed."
    )
    if receipt["failed"]:
        message += (
            f" {receipt['failed']} could not be removed. Try again from the title page to see why."
        )
    return RedirectResponse(
        url=f"/plus/library?lifecycle=completed&message={quote(message, safe='')}",
        status_code=302,
    )


@router.get("/library/{monitor_id}/remove", response_class=HTMLResponse)
async def title_removal_page(
    request: Request,
    monitor_id: int,
    user=Depends(require_user),
    db=Depends(get_db),
):
    try:
        preview = title_removal_preview(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
        )
    except TitleRemovalError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    from omakase.plus.local_list import local_removed

    preview["local_list_removed"] = local_removed(
        db, user_id=user.id, anilist_id=preview["anilist_id"], season=preview["season_number"]
    )
    return _render_title_removal(request, user, preview, db)


@router.post("/library/{monitor_id}/local-list/{action}")
async def update_local_list(
    request: Request,
    monitor_id: int,
    action: str,
    csrf_token: str = Form(""),
    library_id: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    if action not in {"remove", "restore"}:
        raise HTTPException(404, "Local list action unavailable")
    from omakase.plus.local_list import set_local_removed

    try:
        selected = set_local_removed(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
            library_id=library_id or None,
            removed=action == "remove",
        )
    except households.HouseholdError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    message = (
        "Removed from your Omakase list. AniList and media files are unchanged."
        if action == "remove"
        else "Restored to your Omakase list."
    )
    return RedirectResponse(
        f"/plus/library/{monitor_id}?library_id={selected}&message={quote(message, safe='')}",
        status_code=303,
    )


@router.post("/library/{monitor_id}/remove")
async def remove_title_media(
    request: Request,
    monitor_id: int,
    confirmation: str = Form(""),
    quick_delete: str = Form(""),
    completion_prompt: str = Form(""),
    decision: str = Form("delete"),
    score_ten: str = Form(""),
    comment: str | None = Form(None),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.plus import title_reviews
    from omakase.plus.notifications import dismiss_title_notifications

    _require_csrf(request, csrf_token)
    try:
        preview = title_removal_preview(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
        )
        effective_confirmation = str(preview["title"]) if quick_delete == "1" else confirmation
        kept = "Watch history, ratings, and AniList were not changed."
        if completion_prompt == "1":
            if decision not in {"keep", "delete"}:
                raise TitleRemovalError("Choose whether to keep or delete media")
            review_state = _anime_completion_review(
                db,
                user_id=user.id,
                monitor_id=monitor_id,
                anilist_id=int(preview["anilist_id"]),
            )
            if not review_state["is_completed"]:
                raise TitleRemovalError("Type the exact title to confirm removal")
            if decision == "delete":  # before the rating is saved, so a refusal changes nothing
                require_readable_connections(db, user.id)
            note = title_reviews.clean_comment(comment) if comment is not None else None
            try:
                score = _watch_score(score_ten)
            except ValueError as exc:
                raise TitleRemovalError(str(exc)) from None
            comment_changed = note is not None and (note != "" or bool(review_state["comment"]))
            if score is not None:
                result = ingest_watch_event(
                    db,
                    user_id=user.id,
                    monitor_id=monitor_id,
                    event=WatchEvent.complete(
                        source="manual",
                        event_key=f"manual:{uuid.uuid4().hex}",
                    ),
                    observed_at=_canonical_now(),
                    score_ten=score,
                )
                if comment_changed:
                    title_reviews.save(db, user.id, "anime", result.entry.anilist_id, comment=note)
                db.commit()
                await _sync_manual_watch(db, result)
            elif comment_changed:
                title_reviews.save(db, user.id, "anime", int(preview["anilist_id"]), comment=note)
                db.commit()
            saved_rating = bool(
                score is not None or (note is not None and note != review_state["comment"])
            )
            if saved_rating:
                kept = f"Your {'comment' if score is None else 'rating'} was saved."
            if decision == "keep":
                server_files.keep_anime(db, monitor_id)
                db.commit()
                dismiss_title_notifications(
                    db, user_id=user.id, media_type="anime", item_id=str(monitor_id)
                )
                keep_msg = (
                    "Rating saved. Media kept in your library."
                    if saved_rating
                    else "Media kept in your library."
                )
                return RedirectResponse(
                    url=f"/plus/library/{monitor_id}?message={quote(keep_msg, safe='')}",
                    status_code=303,
                )
            effective_confirmation = str(preview["title"])
        receipt = request_title_removal(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
            confirmation=effective_confirmation,
            requested_at=_canonical_now(),
        )
        if receipt.get("status") == "plex_removed":
            await process_provider_removals(db, completed_at=_canonical_now())
        dismiss_title_notifications(
            db, user_id=user.id, media_type="anime", item_id=str(monitor_id)
        )
    except ValueError as exc:
        if isinstance(exc, TitleRemovalError) and str(exc) == "Media title not found":
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _render_title_removal(
            request,
            user,
            preview,
            db,
            error=str(exc),
            status_code=422,
        )
    done = title_removal_preview(db, user_id=user.id, monitor_id=monitor_id)["progress"]
    if done["status"] == "awaiting_plex":
        message = (
            "Removal started. Plex will unpublish this title first; eligible "
            f"{preview['source']} media will be deleted only after that proof. {kept}"
        )
    else:
        so_far = "Removal started." if done["status"] == "plex_removed" else done["detail"]
        message = f"{so_far} {kept}"
    return RedirectResponse(
        url=f"/plus/library/{monitor_id}?message={quote(message, safe='')}",
        status_code=302,
    )


@router.get("/discover", response_class=HTMLResponse)
async def discover_page(
    request: Request,
    mode: str = "browse",
    kind: Literal["anime", "movies", "tv"] = "anime",
    run: int | None = None,
    message: str = "",
    genre_id: str | None = None,
    sort: str | None = None,
    include_completed: bool | None = None,
    user=Depends(require_user),
    db=Depends(get_db),
):
    if mode not in {"browse", "recommend", "add"}:
        raise HTTPException(status_code=422, detail="Discover mode is unsupported")
    if mode == "add":
        return RedirectResponse(url="/plus/discover", status_code=302)
    from omakase.plus import for_you_layout

    if mode == "browse" and run is None:
        filtered_movies = None
        if kind == "movies" and any(
            value is not None for value in (genre_id, sort, include_completed)
        ):
            from omakase.plus.movie_discovery import movie_filter_results

            filtered_movies = await movie_filter_results(
                db,
                user.id,
                genre_id=genre_id,
                sort="personalized" if sort is None else sort,
                include_completed=bool(include_completed),
            )
        layout_state = for_you_layout.load_layout(db, user.id, kind)
        return templates.TemplateResponse(
            request,
            "discover_hub.html",
            {
                **_product_context(request, user, active_page="discover"),
                "discover_kind": kind,
                "discover_layout_rows": for_you_layout.edit_rows(kind, layout_state["rows"]),
                "discover_refresh_settings": for_you_layout.load_refresh_settings(db, user.id),
                "discover_refresh_due": for_you_layout.is_ai_refresh_due(db, user.id),
                "filtered_movies": filtered_movies,
                "message": message,
            },
            headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
        )
    if mode == "browse":
        mode = "recommend"
    try:
        recommendations = discover_view(db, user_id=user.id, run_id=run)
    except ProductViewError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    profile = db.execute(
        "SELECT content, updated_at FROM taste_profiles WHERE user_id = ?", (user.id,)
    ).fetchone()
    with _jobs_lock:
        active_job_id = next(
            (
                key
                for key, job in _jobs.items()
                if job["user_id"] == user.id and time.monotonic() - job.get("started_at", 0) <= 1200
            ),
            "",
        )
    configured_backend = read_secret_for_display(db, user.id, "llm_backend") or (
        "openai" if read_secret_for_display(db, user.id, "llm_api_key") else "ollama"
    )
    ai_unreadable = any(
        secret_is_unreadable(db, user.id, name) for name in ("llm_backend", "llm_api_key")
    )
    return templates.TemplateResponse(
        request,
        "discover.html",
        {
            **_product_context(request, user, active_page="discover"),
            **recommendations,
            "discover_kind": kind,
            "discover_refresh_settings": for_you_layout.load_refresh_settings(db, user.id),
            "discover_refresh_due": for_you_layout.is_ai_refresh_due(db, user.id),
            "discovery_preferences": saved_preferences(db, user.id),
            "active_job_id": active_job_id,
            "codex_worker": get_worker_status(db),
            "configured_backend": configured_backend,
            "configured_model": read_secret_for_display(db, user.id, "llm_model") or "",
            "ai_api_configured": not ai_unreadable
            and (
                bool(read_secret_for_display(db, user.id, "llm_api_key"))
                or configured_backend == "ollama"
            ),
            "ai_unreadable": ai_unreadable,
            "taste_profile": profile["content"] if profile else "",
            "taste_profile_updated": profile["updated_at"] if profile else "",
            "anilist_username": read_secret_for_display(db, user.id, "anilist_username") or "",
            "discover_mode": mode,
            "message": message,
        },
    )


@router.post("/discover/layout")
async def save_discover_layout(
    request: Request,
    kind: Literal["anime", "movies", "tv"] = Form("anime"),
    action: str = "",
    target: str = "",
    rows: str = Form(""),
    hidden: list[str] = Form([]),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    """Persist one profile's For You shelf ordering per category tab."""
    _require_csrf(request, csrf_token)
    from omakase.plus.for_you_layout import (
        ForYouLayoutError,
        apply_layout_action,
        load_layout,
        save_layout,
    )

    try:
        if action in {"move-up", "move-down", "add", "remove"}:
            current = load_layout(db, user.id, kind)["rows"]
            payload = apply_layout_action(kind, current, action, target)
        elif action == "reset":
            payload = apply_layout_action(kind, [], "reset", "")
        else:
            if len(rows) > 256 or len(hidden) > 16:
                raise ForYouLayoutError("That For You layout is too large")
            names = [name for name in rows.split(",") if name.strip()]
            out = {name for name in hidden if isinstance(name, str) and len(name) <= 40}
            payload = [{"id": name.strip(), "hidden": name.strip() in out} for name in names]
        save_layout(db, user.id, kind, payload)
    except ForYouLayoutError as exc:
        return RedirectResponse(
            f"/plus/discover?kind={kind}&message={quote(str(exc))}", status_code=303
        )
    return RedirectResponse(
        f"/plus/discover?kind={kind}&message=" + quote("For You shelves saved for this profile."),
        status_code=303,
    )


@router.post("/discover/refresh-settings")
async def save_discover_refresh_settings(
    request: Request,
    kind: Literal["anime", "movies", "tv"] = Form("anime"),
    cadence: str = Form("weekly"),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    """Save the viewer's automatic AI recommendation refresh schedule."""
    _require_csrf(request, csrf_token)
    from omakase.plus.for_you_layout import ForYouLayoutError, save_refresh_settings

    try:
        save_refresh_settings(
            db,
            user.id,
            auto_ai_refresh=cadence != "manual",
            cadence=cadence,
        )
    except ForYouLayoutError as exc:
        return RedirectResponse(
            f"/plus/discover?mode=recommend&kind={kind}&message={quote(str(exc))}", status_code=303
        )
    return RedirectResponse(
        f"/plus/discover?mode=recommend&kind={kind}&message="
        + quote("Recommendation refresh schedule saved."),
        status_code=303,
    )


@router.get("/discover/rows", response_class=HTMLResponse)
async def discover_rows(
    request: Request,
    kind: Literal["anime", "movies", "tv", "screen"] = "anime",
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.plus import for_you, setup_status

    payload = await for_you.recommendations(db, user.id, kind)
    personal = _personal_for_you(db, user.id)
    return templates.TemplateResponse(
        request,
        "_discover_rows.html",
        {
            **payload,
            "kind": kind,
            "csrf_token": _csrf_token(request),
            "personal_requests": personal,
            "anilist_status": setup_status.saved_anilist_status(db, user.id),
        },
        headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
    )


def _personal_for_you(db, user_id):
    return not households.feature_enabled() or (
        households.selected_scope(db, viewer_id=user_id).kind == "personal"
    )


_for_you_form_router = APIRouter(
    route_class=bounded_form_route(4096, "Title request form is too large.")
)


@_for_you_form_router.post("/discover/requests/{operation}")
async def discover_title_request(
    request: Request,
    operation: Literal["submit", "check"],
    kind: Literal["anime", "movie", "tv"] = Form(...),
    title_id: str = Form(..., max_length=12),
    csrf_token: str = Form(""),
    next: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.plus import for_you

    _require_csrf(request, csrf_token)
    if not _personal_for_you(db, user.id):
        raise HTTPException(409, "Switch to your personal library to request a For You title.")
    action = for_you.submit_request if operation == "submit" else for_you.refresh_request
    category = "movies" if kind == "movie" else kind
    params = {"kind": category}
    notice = "requested"
    try:
        result = await action(db, user.id, kind, title_id)
        params["message"] = f"{result['label']} · {result['title']}"
        params["request"] = f"{kind}:{result['title_id']}"
        if kind == "tv" and result.get("kind") == "anime":
            next, notice = "/plus/requests", "anime"  # each season has its own title there
    except for_you.ForYouError as error:
        params["message"] = error.detail
        notice = "again"
    if next == "/plus/requests":
        redirect_target = f"/plus/requests?notice={notice}"
    elif next == "/plus/watchlist":
        redirect_target = "/plus/watchlist?" + urlencode({"message": params["message"]})
    elif re.fullmatch(r"/plus/tv/[1-9][0-9]{0,9}", next):
        redirect_target = f"{next}?" + urlencode({"message": params["message"]})
    else:
        redirect_target = "/plus/discover?" + urlencode(params)
    return RedirectResponse(
        redirect_target,
        status_code=303,
        headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
    )


router.include_router(_for_you_form_router)


@router.get("/discover/tv-art/{tmdb_id}")
async def discover_tv_artwork(tmdb_id: int, user=Depends(require_user)):
    from omakase.plus.discover_hub import television_artwork
    from omakase.plus.movie_artwork import movie_artwork

    url = television_artwork(user.id, tmdb_id)
    if url is None:
        raise HTTPException(404, "Artwork unavailable")
    try:
        payload, kind = await movie_artwork(url)
        payload, kind = await run_in_threadpool(optimized_artwork, payload, kind="poster")
    except PosterUnavailable:
        raise HTTPException(404, "Artwork unavailable") from None
    return Response(
        payload,
        media_type=kind,
        headers={"Cache-Control": "private, max-age=3600", "Vary": "Cookie"},
    )


@router.get("/similar/{kind}/{media_id}", response_class=HTMLResponse)
async def similar_titles_rail(
    request: Request,
    kind: Literal["anime", "tv", "movie"],
    media_id: str,
    user=Depends(require_user),
    db=Depends(get_db),
):
    if not re.fullmatch(r"(?:tt\d{1,12}|\d{1,12})", media_id):
        raise HTTPException(400, "Invalid media identifier")
    items = await discover_hub.similar_titles(db, user.id, kind, media_id)
    discover_kind = "movies" if kind == "movie" else kind
    return templates.TemplateResponse(
        request,
        "_similar_rail.html",
        {"items": items, "discover_kind": discover_kind},
        headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
    )


@router.get("/discover/title/{media_id}", response_class=HTMLResponse)
async def recommendation_page(
    request: Request,
    media_id: int,
    run: int,
    user=Depends(require_user),
    db=Depends(get_db),
):
    try:
        view = discover_view(db, user_id=user.id, run_id=run)
    except ProductViewError as exc:
        raise HTTPException(status_code=404, detail="Recommendation not found") from exc
    selected = view["latest"]
    pick = next(
        (item for item in selected["picks"] if item.get("media_id") == media_id),
        None,
    )
    if pick is None:
        raise HTTPException(status_code=404, detail="Recommendation not found")
    return templates.TemplateResponse(
        request,
        "recommendation.html",
        {
            **_product_context(request, user, active_page="discover"),
            "pick": pick,
            "run": selected,
            "media_id": media_id,
        },
    )


@router.get("/activity", response_class=HTMLResponse)
async def activity_page(
    request: Request,
    view: str = "watch",
    outcome: str = "all",
    page: int = 1,
    message: str = "",
    user=Depends(require_user),
    db=Depends(get_db),
):
    if view not in {"watch", "system", "collection"}:
        raise HTTPException(422, "Invalid history view")
    from omakase.plus.providers import playback as playback_providers

    personal_collection = not households.feature_enabled()
    if not personal_collection:
        try:
            personal_collection = (
                households.selected_scope(db, viewer_id=user.id).kind == "personal"
            )
        except households.HouseholdError:
            # A missing or revoked selection must never expose personal receipts.
            personal_collection = False
    if view == "collection":
        from omakase.plus.tv_collection_activity import inventory_history

        headers = {"Cache-Control": "private, no-store", "Vary": "Cookie"}
        if not personal_collection:
            raise HTTPException(404, "Personal collection history unavailable", headers=headers)
        return templates.TemplateResponse(
            request,
            "activity.html",
            {
                **_product_context(request, user, active_page="activity"),
                "inventory_events": inventory_history(db, user_id=user.id),
                "activity_view": view,
                "personal_collection_history": True,
            },
            headers=headers,
        )
    inventory_events: list[dict] = []
    if view == "system" and personal_collection:
        from omakase.plus.tv_collection_activity import inventory_history

        inventory_events = inventory_history(db, user_id=user.id)
    try:
        activity_data = (
            activity_view(db, user_id=user.id, outcome=outcome, page=page)
            if view == "system"
            else {}
        )
        history = (
            viewing_history(db, user_id=user.id, limit=24, page=page)
            if view != "system"
            else {"items": [], "page": 1, "has_more": False}
        )
    except ProductViewError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return templates.TemplateResponse(
        request,
        "activity.html",
        {
            **_product_context(request, user, active_page="activity"),
            **activity_data,
            "activity_view": view,
            "personal_collection_history": personal_collection,
            "inventory_events": inventory_events,
            "cloud_playback": playback_providers.select(db, user.id).cloud_route,
            "local_playback": playback_providers.select(db, user.id).local_route,
            "direct_playback": playback_providers.select(db, user.id).direct_playback_route,
            "watch_history": history["items"],
            "history_page": history["page"],
            "history_has_more": history["has_more"],
            "message": message,
        },
    )


@router.get("/health/overview", response_class=HTMLResponse)
async def health_page(
    request: Request,
    user=Depends(require_user),
    db=Depends(get_db),
):
    apple_tv_watch_enabled = os.getenv("OMAKASE_PLUS_APPLE_TV_WATCH_ENABLED", "false").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    return templates.TemplateResponse(
        request,
        "health.html",
        {
            **_product_context(request, user, active_page="health"),
            **health_view(db, user_id=user.id),
            "health_guidance": health_guidance,
            "affected_titles": affected_health_titles(db, user_id=user.id),
            "revision": os.getenv("OMAKASE_REVISION", "unknown"),
            "apple_tv_integration": integration_status(db, user_id=user.id),
            "apple_tv_watch_enabled": apple_tv_watch_enabled,
            "remove_completed_from_plex": get_completion_cleanup_preference(db, user_id=user.id),
        },
    )


@router.get("/setup", response_class=HTMLResponse)
async def setup_page(
    request: Request,
    user=Depends(require_user),
    db=Depends(get_db),
):
    if _private_plus_enabled():
        return RedirectResponse("/plus/onboarding", status_code=303)
    live = setup_view(db, user_id=user.id)
    return templates.TemplateResponse(
        request,
        "setup.html",
        {
            **_product_context(request, user, active_page="setup"),
            "setup_state": live,
            "setup_progress": live["progress"],
        },
    )


@router.post("/library/{monitor_id}/retry")
async def retry_title(
    request: Request,
    monitor_id: int,
    csrf_token: str = Form(""),
    intent: str = Form("missing"),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    if intent not in {"missing", "episodes_quality"}:
        raise HTTPException(status_code=422, detail="Unsupported episode check")
    owned = db.execute(
        "SELECT 1 FROM media_monitors WHERE id = ? AND user_id = ?",
        (monitor_id, user.id),
    ).fetchone()
    if owned is None:
        raise HTTPException(status_code=404, detail="Media title not found")
    receipt = await run_media_sync(
        db,
        entrypoint="product_retry",
        monitor_ids=(monitor_id,),
        recheck=MediaRecheckIntent(
            user.id, monitor_id, upgrade_to_1080=intent == "episodes_quality"
        ),
    )
    if receipt.outcome == "already_running":
        message = "An episode check is already running. No additional check was started."
    elif receipt.outcome == "not_eligible":
        message = "This title is not eligible for an episode check. Review its library status."
    elif receipt.outcome == "not_qualified":
        message = "Episode quality upgrades are not enabled on this installation yet. Your current copies are kept."
    elif receipt.monitor_results:
        result = receipt.monitor_results[0]
        message = (
            "The episode check could not finish. Your existing episodes were kept."
            if result.detail == "SYNC_FAILED"
            else result.detail
        )
    else:
        message = "No episode check was performed. Your existing episodes were kept."
    return RedirectResponse(
        url=f"/plus/library/{monitor_id}?message={quote(message, safe='')}",
        status_code=302,
    )


@router.post("/library/{monitor_id}/reprobe")
async def reprobe_title_asset(
    request: Request,
    monitor_id: int,
    asset_id: int = Form(...),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    roots = {}
    import_root = os.getenv("OMAKASE_IMPORT_ROOT", "")
    if import_root:
        roots["local"] = Path(import_root)
    try:
        receipt = reprobe_asset(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
            asset_id=asset_id,
            storage_roots=roots,
            verified_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        message = f"Media probe {receipt['outcome']}"
    except RepairError as exc:
        message = str(exc)
    return RedirectResponse(
        url=f"/plus/library/{monitor_id}?message={quote(message, safe='')}",
        status_code=302,
    )


@router.post("/library/{monitor_id}/rescan")
async def rescan_title_in_plex(
    request: Request,
    monitor_id: int,
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    try:
        rescan_title(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
            token_reader=read_secret,
        )
        message = "Scoped Plex scan requested"
    except RepairError as exc:
        message = str(exc)
    return RedirectResponse(
        url=f"/plus/library/{monitor_id}?message={quote(message, safe='')}",
        status_code=302,
    )


@router.post("/library/{monitor_id}/rematch-plan", response_class=HTMLResponse)
async def rematch_title_plan(
    request: Request,
    monitor_id: int,
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    try:
        plan = rematch_plan(db, user_id=user.id, monitor_id=monitor_id)
    except RepairError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return templates.TemplateResponse(
        request,
        "rematch.html",
        {
            **_product_context(request, user, active_page="library"),
            "plan": plan,
        },
    )


@router.post("/library/{monitor_id}/quarantine")
async def quarantine_title_asset(
    request: Request,
    monitor_id: int,
    asset_id: int = Form(...),
    reason: str = Form("Operator quarantined this release"),
    csrf_token: str = Form(""),
    user=Depends(require_user),
    db=Depends(get_db),
):
    _require_csrf(request, csrf_token)
    try:
        quarantine_asset(
            db,
            user_id=user.id,
            monitor_id=monitor_id,
            asset_id=asset_id,
            reason=reason,
        )
        message = "Release quarantined; no provider or local files were deleted"
    except RepairError as exc:
        message = str(exc)
    return RedirectResponse(
        url=f"/plus/library/{monitor_id}?message={quote(message, safe='')}",
        status_code=302,
    )


@router.post("/dashboard/profile")
async def dashboard_profile(
    request: Request,
    db=Depends(get_db),
    user=Depends(require_user),
    profile: str = Form(""),
    csrf_token: str = Form(""),
    return_to: str = Form("/plus/dashboard"),
):
    _require_csrf(request, csrf_token)
    if len(profile) > 12000:
        raise HTTPException(
            status_code=422, detail="Taste notes must be 12,000 characters or fewer."
        )
    existing = db.execute("SELECT id FROM taste_profiles WHERE user_id = ?", (user.id,)).fetchone()
    if existing:
        db.execute(
            "UPDATE taste_profiles SET content = ?, updated_at = datetime('now') WHERE id = ?",
            (profile, existing["id"]),
        )
    else:
        db.execute(
            "INSERT INTO taste_profiles (user_id, content, updated_at) VALUES (?, ?, datetime('now'))",
            (user.id, profile),
        )
    db.commit()
    destination = (
        return_to
        if return_to in {"/plus/discover", "/plus/discover?mode=recommend"}
        else "/plus/dashboard"
    )
    return RedirectResponse(url=destination, status_code=302)


@router.post("/api/run")
async def api_run(
    request: Request,
    db=Depends(get_db),
    user=Depends(require_user),
):
    """Start a recommendation run in the background and return a job id.

    The run executes in a daemon thread so this request returns in
    milliseconds; the client polls ``/plus/api/run/status/{job_id}``. This
    decouples the multi-minute LLM run from any single request's lifetime —
    which previously tripped the reverse-proxy read timeout — and keeps the
    event loop free to serve health checks and polls.
    """
    try:
        if len(await request.body()) > 8000:
            return JSONResponse(
                {"status": "error", "detail": "Discovery request is too large."}, status_code=413
            )
        options = DiscoveryRequest.model_validate(await request.json())
    except (ValidationError, ValueError, TypeError):
        return JSONResponse(
            {
                "status": "error",
                "detail": "Check the source, count (3 to 15), model and viewing preferences.",
            },
            status_code=422,
        )
    body = options.model_dump()
    source = body.get("source", "anilist")
    username = body.get("username", "")
    mode = body.get("mode", "fast")
    count = body.get("count", 8)
    temperature = body.get("temperature", 0.4)
    model = body.get("model", "")
    use_planning = body.get("use_planning", False)
    skip_profile = body.get("skip_profile", False)
    lane = _normalize_lane(body.get("lane"))
    if lane == "plan_list":
        use_planning = True

    if options.provider == "codex":
        if not get_worker_status(db)["online"]:
            return JSONResponse(
                {
                    "status": "error",
                    "detail": "Your Codex worker is offline. Start it on your PC or choose your configured AI.",
                },
                status_code=503,
            )
        if model and model not in {"gpt-6-astra", "gpt-6.1-sol"}:
            return JSONResponse(
                {"status": "error", "detail": "Choose Astra or Sol for Codex discovery."},
                status_code=422,
            )
    with _jobs_lock:
        expired = [
            key
            for key, job in _jobs.items()
            if time.monotonic() - job.get("started_at", time.monotonic()) > 1200
        ]
        for key in expired:
            _jobs.pop(key, None)
        for key, job in _jobs.items():
            if job["user_id"] == user.id and job["status"] == "running":
                return {"status": "running", "job_id": key, "resumed": True}

    tp = db.execute("SELECT content FROM taste_profiles WHERE user_id = ?", (user.id,)).fetchone()
    taste_profile_content = tp["content"] if tp else ""

    # Unreadable settings stop the run here: guessing another provider or another person's
    # AniList list would be worse than saying so.
    if options.provider == "codex":
        llm_type = "codex"
        api_key = None
        model = model or "gpt-6-astra"
    else:
        api_key = read_secret(db, user.id, "llm_api_key")
        llm_type = read_secret(db, user.id, "llm_backend") or ("openai" if api_key else "ollama")
    default_username = (
        "" if username.strip() else read_secret(db, user.id, "anilist_username") or ""
    )

    default_model = "qwen2.5:7b" if mode == "fast" else "qwen2.5:14b"
    llm_url, llm_type_resolved, model_resolved, supports_json = resolve_model_preset(
        "http://localhost:11434",
        llm_type,
        model if model else default_model,
        mode,
    )

    profile_path = ""
    if taste_profile_content and not skip_profile:
        tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False)
        tmp.write(taste_profile_content)
        tmp.close()
        profile_path = tmp.name

    feedback = feedback_for_prompt(db, user.id)
    cfg = OmakaseConfig(
        source=source,
        username=username.strip() or default_username or user.email.split("@")[0],
        llm_url=llm_url,
        model=model_resolved,
        profile_path=profile_path,
        # Over-fetch: the genre-targeted pool is dominated by sequels of shows
        # already in the user's history, which the franchise filter then drops.
        # Fetching only `count` would leave ~1 survivor. Fetch a generous pool
        # so enough non-franchise candidates remain for `count` picks.
        candidate_pool_size=min(300, max(count * 12, 120)),
        num_recommendations=count,
        temperature=temperature,
        llm_type=llm_type_resolved,
        mode=mode,
        supports_json_mode=supports_json,
        use_planning=use_planning,
        recommendation_lane=lane,
        feedback=feedback,
        api_key=api_key,
        max_episodes=options.max_episodes,
        completed_only=options.completed_only,
        mood=options.mood,
    )

    try:
        save_preferences(db, user.id, options)
        db.commit()
    except BaseException:
        if profile_path:
            Path(profile_path).unlink(missing_ok=True)
        raise

    job_id = uuid.uuid4().hex
    with _jobs_lock:
        _jobs[job_id] = {
            "status": "running",
            "user_id": user.id,
            "source": source,
            "model": model_resolved,
            "lane": lane,
            "recs": None,
            "detail": "",
            "run_id": None,
            "started_at": time.monotonic(),
            "data_dir": str(Path(db.execute("PRAGMA database_list").fetchone()["file"]).parent),
        }
        if len(_jobs) > _MAX_JOBS_RETAINED:
            finished = [
                jid
                for jid, item in _jobs.items()
                if jid != job_id and item.get("status") != "running"
            ]
            for jid in sorted(finished, key=lambda key: _jobs[key].get("started_at", 0.0))[
                : max(0, len(_jobs) - _MAX_JOBS_RETAINED)
            ]:
                _jobs.pop(jid, None)
    threading.Thread(target=_run_job, args=(job_id, cfg, profile_path), daemon=True).start()

    return {"status": "running", "job_id": job_id}


@router.get("/api/run/status/{job_id}")
async def api_run_status(
    job_id: str,
    db=Depends(get_db),
    user=Depends(require_user),
):
    """Poll a background recommendation job.

    Returns ``running`` while in flight or ``ok`` with an already-saved run.
    Failed or unknown/expired jobs return ``error``. No poll writes a second run.
    """
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None or job["user_id"] != user.id:
            return {"status": "error", "detail": "Unknown or expired job."}
        status = job["status"]
        if status == "running":
            return {"status": "running"}
        if status == "error":
            detail = job["detail"]
            _jobs.pop(job_id, None)
            return {"status": "error", "detail": detail}
        # status == "completed": persist once, then report ok.
        recs = job["recs"]
        source = job["source"]
        model = job["model"]
        lane = job["lane"]
        run_id = job["run_id"]

    with _jobs_lock:
        _jobs.pop(job_id, None)

    return {
        "status": "ok",
        "run_id": run_id,
        "source": source,
        "model": model,
        "lane": lane,
        "recommendations": [asdict(r) for r in recs],
    }


def _ensure_anilist_planning_best_effort(db, user_id: int, anilist_id: int) -> str:
    """Return the state to record for a title. Requesting one never depends on AniList.

    A sign-in that is saved but unreadable raises instead: a plan recorded now would
    count as sent, and nothing would send it once the sign-in can be read again.
    """
    return _plan_on_anilist(db, user_id, anilist_id) or "PLANNING"


def _plan_on_anilist(db, user_id: int, anilist_id: int) -> str:
    """Plan a title on AniList. Return its state there, or "" if AniList confirmed nothing."""
    client_id = os.getenv("ANILIST_CLIENT_ID", "")
    client_secret = os.getenv("ANILIST_CLIENT_SECRET", "")
    base_url = os.getenv("OMAKASE_PLUS_URL", "http://localhost:8765")
    redirect_uri = f"{base_url}/plus/integrations/anilist/callback"
    try:
        with writer_lease(db, user_id) as lease:
            credential = anilist_credential_fingerprint(db, user_id)
            require_anilist_credential(db, user_id, credential)
            require_writer_lease(db, user_id, lease)
            with with_valid_token(db, user_id, client_id, client_secret, redirect_uri) as token:
                require_writer_lease(db, user_id, lease)
                require_anilist_credential(db, user_id, credential)
                receipt = ensure_in_planning(token, anilist_id)
                require_writer_lease(db, user_id, lease)
                require_anilist_credential(db, user_id, credential)
                return str(receipt["entry"].get("status") or "").strip().upper()
    except (AniListWriteError, KeyError, TypeError, ValueError, httpx.HTTPError) as error:
        if str(error) == UNREADABLE:
            raise SecretUnreadable() from None
    return ""


def _shared_anime_response(request, user, db, targets, form):
    if not households.feature_enabled():
        return None
    selected = households.selected_scope(db, viewer_id=user.id)
    if selected.kind != "household":
        return None
    from omakase.plus.household_requests import prepare_shared_anime
    from omakase.plus.household_suggestions import SETTINGS, request_title

    if form.get("household_library_id") not in (None, selected.library_id):
        raise HTTPException(409, "Reload the form after switching libraries.")
    base_key = str(form.get("household_request_key", ""))
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", base_key):
        raise HTTPException(422, "Reload the shared-library form before submitting.")
    intent = str(form.get("shared_intent", "catalog"))
    if intent not in {"catalog", "request", "suggest"}:
        raise HTTPException(422, "Choose whether to add a shared title or request media.")
    try:
        with households._transaction(db):
            if intent == "suggest":
                households._require(len(targets) == 1, "Request one title at a time.", 422)
                target = targets[0]
                request_id = request_title(
                    db,
                    selected,
                    domain="anime",
                    canonical_id=str(target.anilist_id),
                    season=target.season_number or 0,
                    metadata={"title": target.title},
                )
                return RedirectResponse(
                    SETTINGS + f"#request-{request_id}",
                    status_code=303,
                    headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
                )
            receipts = [
                prepare_shared_anime(
                    db,
                    selected,
                    target=target,
                    idempotency_key=f"{base_key}-{target.anilist_id}-{target.season_number or 0}",
                    request_media=intent == "request",
                )
                for target in targets
            ]
    except households.HouseholdError as error:
        return _render_add_page(
            request, user, options=targets, message=str(error), status_code=error.status
        )
    except ValueError:
        return _render_add_page(
            request,
            user,
            options=targets,
            message="Saved shared request criteria need review before submission. No provider request was sent.",
            status_code=422,
        )
    if len(receipts) == 1:
        location = f"/plus/libraries/{selected.library_id}/items/{receipts[0].item_id}"
    else:
        location = f"/plus/libraries/{selected.library_id}"
    return RedirectResponse(
        location, status_code=303, headers={"Cache-Control": "private, no-store", "Vary": "Cookie"}
    )


def _enroll_media_target(db, user, target) -> int:
    if (
        households.feature_enabled()
        and households.selected_scope(db, viewer_id=user.id).kind == "household"
    ):
        raise HTTPException(
            409,
            "Shared acquisition requires the checked library request flow. No personal tracker or provider change was made.",
        )
    existing = db.execute(
        "SELECT id FROM anilist_plannings WHERE user_id = ? AND anilist_id = ?",
        (user.id, target.anilist_id),
    ).fetchone()
    planning_id = existing["id"] if existing else None
    if not existing:
        try:
            tracker_status = _ensure_anilist_planning_best_effort(db, user.id, target.anilist_id)
        except SecretUnreadable:
            pass  # The request does not need AniList. Planning the title later still sends it.
        else:
            planning_id = _save_planning(
                db, user.id, target.anilist_id, target.title, tracker_status
            )
    monitor_id = upsert_monitor(
        db,
        user_id=user.id,
        anilist_id=target.anilist_id,
        title=target.title,
        search_titles=target.search_titles,
        genres=target.genres,
        anilist_planning_id=planning_id,
        format=target.format,
        release_status=target.status,
        season_number=target.season_number,
        expected_episodes=target.episodes,
        aired_episodes=target.aired_episodes,
        next_airing_at=target.next_airing_at,
        active=True,
    )
    title_matching.record_release_year(db, target.anilist_id, getattr(target, "season_year", None))
    from omakase.plus.server_files import resume_anime

    resume_anime(db, monitor_id)
    db.execute(
        "INSERT OR IGNORE INTO legacy_language_monitors (monitor_id) VALUES (?)",
        (monitor_id,),
    )
    db.execute(
        """INSERT INTO for_you_requests (user_id, kind, title_id, title)
           VALUES (?, 'anime', ?, ?)
           ON CONFLICT(user_id, kind, title_id) DO NOTHING""",
        (user.id, int(target.anilist_id), str(target.title or "").strip()[:300]),
    )
    db.commit()
    return monitor_id


# ── Settings (secrets management) ───────────────────────────

_SECRET_KEYS = {
    "llm_api_key": "LLM API Key — your OpenAI / Anthropic / Gemini / DeepSeek key",
    "llm_backend": "LLM Backend — openai, anthropic, gemini, deepseek, openrouter, groq, together",
    "realdebrid_api_key": "Real-Debrid API key (from https://real-debrid.com/apitoken)",
}
_CATALOG_SECRET_KEYS = {
    "prowlarr_url": "Prowlarr server address",
    "prowlarr_api_key": "Prowlarr API key",
    "prowlarr_indexer_ids": "Enabled source IDs",
    "prowlarr_categories": "Search categories",
}


def _build_storage_summary(db, user_id: int) -> tuple[dict, dict]:
    from omakase.plus import connections, local_library, package_receipts
    from omakase.plus.providers import playback as playback_providers

    selection = playback_providers.select(db, user_id)
    local_info = local_library.library_storage_summary()
    try:
        all_receipts = package_receipts.list_receipts(db, user_id)
    except sqlite3.Error:
        all_receipts = []
    receipt_summary = {
        "total": len(all_receipts),
        "active": sum(1 for item in all_receipts if item.get("status") == "active"),
        "deleted": sum(1 for item in all_receipts if item.get("status") == "deleted"),
        "redownloading": sum(1 for item in all_receipts if item.get("status") == "redownloading"),
    }
    summary = {
        **local_info,
        "active_label": selection.label
        or ("Local storage or NAS" if selection.local_route else "Real-Debrid"),
        "unreadable": selection.reason if selection.unreadable else "",
        "is_local": bool(selection.local_route),
        "is_cloud": bool(selection.cloud_route),
        "is_direct": bool(selection.direct_playback_route),
        "services": connections.storage_pipeline_cards(db, user_id),
        "receipts": receipt_summary,
    }
    flags = {
        "storage_local_configured": bool(
            local_info["mounted"]
            or os.getenv("OMAKASE_LIBRARY_ROOT")
            or os.getenv("OMAKASE_IMPORT_ROOT")
        ),
        "storage_download_configured": bool(
            os.getenv("OMAKASE_QBITTORRENT_URL")
            or connections.local_transfer_targets(db, user_id).get("qbittorrent")
        ),
        "storage_cloud_configured": bool(
            read_secret_for_display(db, user_id, "realdebrid_api_key")
        ),
    }
    return summary, flags


@router.get("/settings/security", response_class=HTMLResponse)
@router.get("/settings/storage", response_class=HTMLResponse)
@router.get("/settings/downloads", response_class=HTMLResponse)
@router.get("/settings/ai", response_class=HTMLResponse)
@router.get("/settings/tracking", response_class=HTMLResponse)
@router.get("/settings/preferences", response_class=HTMLResponse)
@router.get("/settings/sources", response_class=HTMLResponse)
@router.get("/settings", response_class=HTMLResponse)
async def settings_page(
    request: Request,
    saved: str = "",
    error: str = "",
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.llm import list_backends

    section = request.url.path.rsplit("/", 1)[-1]
    if section == "settings":
        from omakase.plus import setup_status as setup_status_mod

        storage_summary, storage_flags = _build_storage_summary(db, user.id)
        return templates.TemplateResponse(
            request,
            "settings.html",
            {
                **_product_context(request, user, active_page="settings"),
                "settings_section": "overview",
                **storage_flags,
                "storage_summary": storage_summary,
                "setup_status": setup_status_mod.build_setup_status(db, user.id),
                "saved": saved,
                "settings_error": error,
            },
        )
    stored = {}
    for key_name in _SECRET_KEYS:
        val = read_secret_for_display(db, user.id, key_name)
        stored[key_name] = "••••••••" if val else ""

    # Exclude the backend selector from the API key list — it's rendered separately
    api_keys = {k: v for k, v in _SECRET_KEYS.items() if k != "llm_backend"}
    api_stored = {k: v for k, v in stored.items() if k != "llm_backend"}

    # Blank when unreadable: the form then asks for a choice, and saving it untouched
    # does not replace the saved one with a default.
    stored_backend = (
        ""
        if secret_is_unreadable(db, user.id, "llm_backend")
        else read_secret(db, user.id, "llm_backend") or "openai"
    )
    backends = sorted(backend for backend in list_backends() if backend != "codex")

    anilist_username = read_secret_for_display(db, user.id, "anilist_username") or ""
    anilist_connected = bool(read_secret_for_display(db, user.id, "anilist_oauth_token"))
    anilist_oauth_ready = bool(
        os.getenv("ANILIST_CLIENT_ID", "") and os.getenv("ANILIST_CLIENT_SECRET", "")
    )
    catalog_configuration = configured_catalogs(db, user.id)
    catalog_stored = {
        key_name: bool(read_secret_for_display(db, user.id, key_name))
        for key_name in _CATALOG_SECRET_KEYS
    }
    current_session = request.cookies.get(_SESSION_COOKIE, "")
    other_session_count = session_count(db, user.id, except_session_id=current_session)
    account_row = db.execute("SELECT email FROM users WHERE id = ?", (user.id,)).fetchone()
    account_email = (
        account_row["email"] if account_row is not None else str(getattr(user, "email", "") or "")
    )
    policy_warning = ""
    try:
        acquisition_policy = load_user_acquisition_policy(db, user.id)
    except SecretUnreadable:
        acquisition_policy = AcquisitionPolicy()
        policy_warning = (
            "Your saved download settings can't be read with this server's master key. "
            "The form shows the defaults instead."
        )
    except ValueError:
        acquisition_policy = AcquisitionPolicy()
        policy_warning = "Saved download criteria were invalid. Safe defaults are active."
    apple_tv_integration = integration_status(db, user_id=user.id)
    apple_tv_watch_enabled = os.getenv("OMAKASE_PLUS_APPLE_TV_WATCH_ENABLED", "false").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    from omakase.plus import setup_status as setup_status_mod
    from omakase.plus.movie_cleanup import movie_cleanup_enabled, movie_cleanup_preference

    storage_summary, storage_flags = _build_storage_summary(db, user.id)
    anilist_status = setup_status_mod.saved_anilist_status(db, user.id)
    ai_status = setup_status_mod.saved_ai_status(db, user.id)
    overview_setup = (
        setup_status_mod.build_setup_status(db, user.id) if section in {"", "overview"} else None
    )

    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            **_product_context(request, user, active_page="settings"),
            "settings_section": section,
            **storage_flags,
            "storage_summary": storage_summary,
            "setup_status": overview_setup,
            "anilist_status": anilist_status,
            "ai_status": ai_status,
            "keys": api_keys,
            "stored": api_stored,
            "saved": saved,
            "settings_error": error,
            "account_email": account_email,
            "other_session_count": other_session_count,
            "backends": backends,
            "stored_backend": stored_backend,
            "stored_model": read_secret_for_display(db, user.id, "llm_model") or "",
            "codex_worker": get_worker_status(db),
            "anilist_username": anilist_username,
            "anilist_connected": anilist_connected,
            "anilist_oauth_ready": anilist_oauth_ready,
            "catalog_configuration": catalog_configuration,
            "catalog_keys": _CATALOG_SECRET_KEYS,
            "catalog_stored": catalog_stored,
            "acquisition_policy": acquisition_policy,
            "acquisition_policy_view": acquisition_policy.settings_view(),
            "acquisition_policy_warning": policy_warning,
            "supported_resolutions": SUPPORTED_RESOLUTIONS,
            "apple_tv_integration": apple_tv_integration,
            "apple_tv_watch_enabled": apple_tv_watch_enabled,
            "remove_completed_from_plex": get_completion_cleanup_preference(db, user_id=user.id),
            "movie_cleanup_enabled": movie_cleanup_enabled(),
            "remove_completed_from_realdebrid": remove_from_realdebrid(db, user_id=user.id),
            "remove_completed_from_server": removes_from_server(db, user_id=user.id),
            "may_delete_server_files": server_files.may_delete(db, user.id),
            "remove_completed_movies": movie_cleanup_preference(db, user.id),
            "prompt_delete_on_completion": get_completion_prompt_preference(db, user_id=user.id),
        },
    )


@router.post("/settings", response_class=HTMLResponse)
async def settings_post(
    request: Request,
    db=Depends(get_db),
    user=Depends(require_user),
):
    form = await request.form()
    _require_csrf(request, str(form.get("csrf_token") or ""))
    section = str(form.get("settings_section") or "")
    if section not in {"", "preferences", "tracking", "downloads", "sources", "ai"}:
        raise HTTPException(422, "Unknown settings section")
    return_path = "/plus/settings" + ("/" + section if section else "")
    moved_keys = {"realdebrid_api_key", "prowlarr_url", "prowlarr_api_key"}
    if any(form.get(key) or form.get(f"delete_{key}") for key in moved_keys):
        raise HTTPException(422, "Use Settings > Connections to change media credentials")
    user_id = user.id
    saved_keys: list[str] = []

    if form.get("prompt_delete_present") == "1":
        choice = form.get("prompt_delete_on_completion")
        if section != "tracking" or choice not in {"0", "1"}:
            raise HTTPException(422, "Invalid completion delete prompt preference")
        with db:
            set_completion_prompt_preference(db, user_id=user_id, enabled=choice == "1")
        saved_keys.append("completion delete prompt preference")

    if form.get("server_cleanup_present") == "1":
        choice = form.get("remove_completed_from_server")
        if (
            section != "tracking"
            or choice not in {"0", "1"}
            or not server_files.may_delete(db, user_id)
        ):
            raise HTTPException(422, "Choose what happens to finished titles on this server")
        with db:
            set_server_cleanup_preference(db, user_id=user_id, enabled=choice == "1")
        saved_keys.append("finished titles on this server")

    if form.get("realdebrid_cleanup_present") == "1":
        choice = form.get("remove_completed_from_realdebrid")
        if section != "tracking" or choice not in {"0", "1"}:
            raise HTTPException(422, "Invalid Real-Debrid cleanup preference")
        with db:
            set_realdebrid_cleanup_preference(db, user_id=user_id, enabled=choice == "1")
        saved_keys.append("Real-Debrid cleanup preference")

    if form.get("movie_cleanup_present") == "1":
        from omakase.plus.movie_cleanup import movie_cleanup_enabled, set_movie_cleanup_preference

        choice = form.get("remove_completed_movies")
        if section != "tracking" or not movie_cleanup_enabled() or choice not in {"0", "1"}:
            raise HTTPException(422, "Movie cleanup is unavailable in this settings section")
        with db:
            set_movie_cleanup_preference(db, user_id, enabled=choice == "1")
        saved_keys.append("completed movie preference")

    if form.get("completion_cleanup_present") == "1":
        set_completion_cleanup_preference(
            db, user_id=user_id, remove_from_plex=form.get("remove_completed_from_plex") == "1"
        )
        db.commit()
        saved_keys.append("completed anime preference")

    for key_name in (*_SECRET_KEYS, *_CATALOG_SECRET_KEYS):
        if key_name in moved_keys:
            continue
        value = form.get(key_name, "").strip()
        if form.get(f"delete_{key_name}", ""):
            # The explicit removal button wins even if a replacement is being typed.
            delete_secret(db, user_id, key_name)
            saved_keys.append(f"{key_name} removed")
        elif value and value != "••••••••":
            if key_name in {"prowlarr_indexer_ids", "prowlarr_categories"}:
                try:
                    normalized_ids = parse_positive_ids(value)
                except ProwlarrConfigurationError as exc:
                    return RedirectResponse(
                        url=f"{return_path}?error={quote(str(exc), safe='')}",
                        status_code=302,
                    )
                value = ",".join(str(item) for item in normalized_ids)
            store_secret(db, user_id, key_name, value)
            saved_keys.append(key_name)

    if form.get("acquisition_policy_present", ""):
        if form.get("reset_acquisition_policy", ""):
            delete_secret(db, user_id, ACQUISITION_POLICY_STORAGE_KEY)
            saved_keys.append("default download criteria restored")
        elif form.get("replace_unreadable") != "1" and secret_is_unreadable(
            db, user_id, ACQUISITION_POLICY_STORAGE_KEY
        ):
            message = "Your saved download settings were kept. Tick the box to replace them."
            return RedirectResponse(
                url=f"{return_path}?error={quote(message, safe='')}",
                status_code=302,
            )
        else:
            try:
                acquisition_policy = policy_from_form(form)
            except ValueError as exc:
                message = quote(str(exc), safe="")
                return RedirectResponse(
                    url=f"{return_path}?error={message}",
                    status_code=302,
                )
            store_secret(
                db,
                user_id,
                ACQUISITION_POLICY_STORAGE_KEY,
                acquisition_policy.to_json(),
            )
            saved_keys.append("download criteria")

    # Model override is a plain non-secret preference: save when supplied or clear when blanked.
    if form.get("llm_model_present") == "1":
        raw_model = str(form.get("llm_model") or "").strip()
        if any(ord(ch) < 32 for ch in raw_model) or len(raw_model) > 120:
            return RedirectResponse(
                url=f"{return_path}?error={quote('Enter a valid model identifier up to 120 characters.', safe='')}",
                status_code=302,
            )
        if raw_model:
            store_secret(db, user_id, "llm_model", raw_model)
            saved_keys.append("llm_model")
        elif delete_blanked_secret(db, user_id, "llm_model"):
            saved_keys.append("llm_model removed")

    # AniList username is a plain (non-masked) preference, not a secret key:
    # store the submitted value directly, verify it immediately, or clear it when blanked.
    anilist_username = form.get("anilist_username", "").strip()
    anilist_note = ""
    if anilist_username:
        from omakase.plus import setup_status as setup_status_mod

        store_secret(db, user_id, "anilist_username", anilist_username)
        discover_hub._history.clear()
        verified = await setup_status_mod.verify_anilist_username(db, user_id, anilist_username)
        anilist_note = verified["detail"]
        saved_keys.append("AniList username")
    elif "anilist_username" in form:
        if delete_blanked_secret(db, user_id, "anilist_username"):
            saved_keys.append("anilist_username removed")
        discover_hub._history.clear()

    label_map = {
        "llm_backend": "AI provider",
        "llm_model": "Model override",
        "llm_model removed": "Model override removed",
    }
    display_saved = [label_map.get(item, item) for item in saved_keys]
    if anilist_note and len(display_saved) == 1 and display_saved[0] == "AniList username":
        msg = anilist_note
    elif anilist_note:
        msg = f"Saved: {', '.join(display_saved)}. {anilist_note}"
    else:
        msg = f"Saved: {', '.join(display_saved)}" if display_saved else "No changes made."
    return RedirectResponse(
        url=f"{return_path}?saved={quote(msg, safe='')}",
        status_code=302,
    )


@router.post("/settings/anilist/test")
async def settings_test_anilist(
    request: Request,
    db=Depends(get_db),
    user=Depends(require_user),
):
    from omakase.plus import setup_status as setup_status_mod

    form = await request.form()
    _require_csrf(request, str(form.get("csrf_token") or ""))
    submitted = str(form.get("anilist_username") or "").strip()
    username = submitted or (read_secret(db, user.id, "anilist_username") or "").strip()
    if submitted:
        store_secret(db, user.id, "anilist_username", submitted)
    discover_hub._history.clear()
    result = await setup_status_mod.verify_anilist_username(db, user.id, username)
    param = "saved" if result["state"] == "connected" else "error"
    return RedirectResponse(
        url=f"/plus/settings/preferences?{param}={quote(result['detail'], safe='')}",
        status_code=303,
    )


@router.get("/api/setup/status")
async def api_setup_status(
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.plus import setup_status as setup_status_mod

    return JSONResponse(
        setup_status_mod.build_setup_status(db, user.id),
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/api/setup/test/{integration}")
async def api_setup_test(
    integration: str,
    request: Request,
    user=Depends(require_user),
    db=Depends(get_db),
):
    from omakase.plus import connections as connections_mod
    from omakase.plus import setup_status as setup_status_mod

    csrf_header = request.headers.get("X-CSRF-Token", "")
    _require_csrf(request, csrf_header)
    if integration == "anilist":
        username = (read_secret(db, user.id, "anilist_username") or "").strip()
        discover_hub._history.clear()
        result = await setup_status_mod.verify_anilist_username(db, user.id, username)
        return JSONResponse(result, headers={"Cache-Control": "private, no-store"})
    try:
        result = await connections_mod.test_connection(db, user.id, integration)
    except connections_mod.ConnectionInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.post("/settings/security/password", response_class=HTMLResponse)
async def settings_security_password(
    request: Request,
    db=Depends(get_db),
    user=Depends(require_user),
):
    """Change the signed-in user's password after verifying the current one."""
    form = await request.form()
    _require_csrf(request, str(form.get("csrf_token") or ""))
    current_password = str(form.get("current_password") or "")
    new_password = str(form.get("new_password") or "")
    confirm_password = str(form.get("confirm_password") or "")

    def fail(message: str) -> RedirectResponse:
        return RedirectResponse(
            url="/plus/settings/security?error=" + quote(message, safe=""),
            status_code=302,
        )

    if new_password != confirm_password:
        return fail("New passwords do not match.")
    problem = validate_new_password(new_password)
    if problem:
        return fail(problem)
    try:
        changed = change_password(
            db,
            user.id,
            current_password,
            new_password,
            keep_session_id=request.cookies.get(_SESSION_COOKIE),
        )
    except ValueError as exc:
        return fail(str(exc))
    if not changed:
        return fail("Current password is incorrect.")
    return RedirectResponse(
        url="/plus/settings/security?saved="
        + quote("Password updated. Other sessions were signed out.", safe=""),
        status_code=302,
    )


@router.post("/settings/security/sessions", response_class=HTMLResponse)
async def settings_security_revoke_sessions(
    request: Request,
    db=Depends(get_db),
    user=Depends(require_user),
):
    """Sign out every other browser session for this account."""
    form = await request.form()
    _require_csrf(request, str(form.get("csrf_token") or ""))
    removed = revoke_user_sessions(
        db, user.id, except_session_id=request.cookies.get(_SESSION_COOKIE)
    )
    message = (
        f"Signed out {removed} other session(s)."
        if removed
        else "No other sessions were signed in."
    )
    return RedirectResponse(
        url="/plus/settings/security?saved=" + quote(message, safe=""),
        status_code=302,
    )


@router.post("/settings/watch-integrations/apple-tv/create", response_class=HTMLResponse)
@router.post("/settings/watch-integrations/apple-tv/rotate", response_class=HTMLResponse)
async def apple_tv_integration_create_or_rotate(
    request: Request,
    csrf_token: str = Form(""),
    db=Depends(get_db),
    user=Depends(require_user),
):
    """Create fresh bridge material and reveal the shared secret once."""
    _require_csrf(request, csrf_token)
    created = create_or_rotate_integration(db, user_id=user.id)
    return templates.TemplateResponse(
        request,
        "apple_tv_secret.html",
        {
            **_product_context(request, user, active_page="settings"),
            "key_id": created.key_id,
            "shared_secret": created.secret,
        },
        headers={"Cache-Control": "private, no-store"},
    )


@router.post("/settings/watch-integrations/apple-tv/disable")
async def apple_tv_integration_disable(
    request: Request,
    csrf_token: str = Form(""),
    db=Depends(get_db),
    user=Depends(require_user),
):
    """Disable signed Apple TV observation ingestion for the owner."""
    _require_csrf(request, csrf_token)
    disable_integration(db, user_id=user.id)
    return RedirectResponse(
        url="/plus/settings/tracking?saved=Apple+TV+watch+bridge+disabled",
        status_code=302,
    )


# ── AniList OAuth integration ──────────────────────────────


@router.get("/integrations/anilist/connect")
async def anilist_connect(db=Depends(get_db), user=Depends(require_user)):
    """Initiate AniList OAuth flow (Authorization Code with PKCE)."""
    client_id = os.getenv("ANILIST_CLIENT_ID", "")
    client_secret = os.getenv("ANILIST_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        return HTMLResponse("AniList OAuth is not configured.", status_code=500)

    code_verifier, code_challenge = generate_pkce()
    state = create_oauth_flow(
        db,
        user_id=user.id,
        provider="anilist",
        code_verifier=code_verifier,
    )

    base_url = os.getenv("OMAKASE_PLUS_URL", "http://localhost:8765")
    redirect_uri = f"{base_url}/plus/integrations/anilist/callback"

    authorize_url = build_authorize_url(client_id, redirect_uri, code_challenge, state)
    return RedirectResponse(url=authorize_url, status_code=302)


@router.get("/integrations/anilist/callback")
async def anilist_callback(
    request: Request,
    db=Depends(get_db),
    user=Depends(require_user),
):
    """Handle the AniList OAuth redirect and store the access token."""
    code = request.query_params.get("code")
    state = request.query_params.get("state", "")
    if not code or not state:
        return HTMLResponse("Missing OAuth callback parameters.", status_code=400)

    code_verifier = consume_oauth_flow(
        db,
        user_id=user.id,
        provider="anilist",
        state=state,
    )
    if code_verifier is None:
        return HTMLResponse(
            "OAuth state is invalid or expired. Please start the connect flow again.",
            status_code=400,
        )

    client_id = os.getenv("ANILIST_CLIENT_ID", "")
    client_secret = os.getenv("ANILIST_CLIENT_SECRET", "")
    base_url = os.getenv("OMAKASE_PLUS_URL", "http://localhost:8765")
    redirect_uri = f"{base_url}/plus/integrations/anilist/callback"

    if not client_id or not client_secret:
        return HTMLResponse("AniList credentials not configured.", status_code=500)

    try:
        token = await run_in_threadpool(
            exchange_code, client_id, client_secret, redirect_uri, code, code_verifier
        )
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return HTMLResponse(
            "AniList did not complete the connection. Return to Settings and try again.",
            status_code=502,
        )

    store_secret(db, user.id, "anilist_oauth_token", token)
    # Only now: a server without its master key stops above, and the old connection stays.
    BridgeService(db, None, None).disconnect(user.id, Provider.ANILIST)
    return RedirectResponse(url="/plus/settings/tracking", status_code=302)


@router.post("/integrations/anilist/disconnect")
async def anilist_disconnect(
    request: Request,
    csrf_token: str = Form(""),
    db=Depends(get_db),
    user=Depends(require_user),
):
    """Remove the stored AniList OAuth token."""
    _require_csrf(request, csrf_token)
    BridgeService(db, None, None).disconnect(user.id, Provider.ANILIST)
    delete_secret(db, user.id, "anilist_oauth_token")
    return RedirectResponse(
        url="/plus/settings/tracking?saved=AniList+disconnected", status_code=302
    )


_ANILIST_UNREADABLE = "The saved AniList sign-in cannot be read with this server's master key."


def _sync_completed_tracker_action(
    db,
    *,
    user_id: int,
    action: TrackerAction,
) -> dict[str, object]:
    if action.sync_state == "synced":
        return {"tracker_status": "synced", "idempotent": True}
    if action.tracker != "anilist":
        mark_failed(
            db,
            user_id=user_id,
            action_id=action.id,
            detail="Tracker writes are not implemented for this source",
            unsupported=True,
        )
        return {
            "tracker_status": "unsupported",
            "detail": "Tracker write support is not configured for this source.",
        }

    client_id = os.getenv("ANILIST_CLIENT_ID", "")
    client_secret = os.getenv("ANILIST_CLIENT_SECRET", "")
    base_url = os.getenv("OMAKASE_PLUS_URL", "http://localhost:8765")
    redirect_uri = f"{base_url}/plus/integrations/anilist/callback"
    mark_attempt(db, user_id=user_id, action_id=action.id)
    dispatched = False
    try:
        with writer_lease(db, user_id) as lease:
            credential = anilist_credential_fingerprint(db, user_id)
            require_anilist_credential(db, user_id, credential)
            require_writer_lease(db, user_id, lease)
            with with_valid_token(db, user_id, client_id, client_secret, redirect_uri) as token:
                require_writer_lease(db, user_id, lease)
                require_anilist_credential(db, user_id, credential)
                dispatched = True
                remote = save_completed_entry(
                    token,
                    action.media_id,
                    score_ten=action.score_ten,
                )
            require_writer_lease(db, user_id, lease)
            require_anilist_credential(db, user_id, credential)
            mark_synced(
                db,
                user_id=user_id,
                action_id=action.id,
                remote_entry_id=int(remote["id"]),
            )
    except BridgeError as exc:
        if str(exc) == UNREADABLE:
            detail = "Saved AniList sign-in cannot be read; local history preserved"
            mark_failed(db, user_id=user_id, action_id=action.id, detail=detail)
            return {
                "tracker_status": "deferred",
                "detail": f"{_ANILIST_UNREADABLE} Local history was kept; "
                "retry once the original key is back.",
            }
        mark_failed(
            db,
            user_id=user_id,
            action_id=action.id,
            detail="AniList outcome needs review; local history preserved"
            if dispatched
            else "Tracker writer busy or connection changed; remote action deferred",
        )
        return {
            "tracker_status": "review_required" if dispatched else "deferred",
            "detail": "Check AniList before retrying; local history was kept."
            if dispatched
            else "Another tracker action is active or the connection changed. Local history was kept; retry later.",
        }
    except (AniListWriteError, httpx.HTTPError):
        mark_failed(
            db,
            user_id=user_id,
            action_id=action.id,
            detail="AniList list update failed and can be retried",
        )
        return {
            "tracker_status": "retryable",
            "detail": "AniList did not confirm the update. Open History, then Library & services to retry.",
        }
    except ValueError:
        mark_failed(
            db,
            user_id=user_id,
            action_id=action.id,
            detail="AniList connection is missing or expired",
        )
        return {
            "tracker_status": "connection_required",
            "detail": "Connect AniList in Settings to sync the watched entry.",
        }

    return {
        "tracker_status": "synced",
        "remote_status": remote["status"],
        "score": action.score_ten,
    }


@router.post("/activity/tracker/{action_id}/retry")
async def retry_tracker_action(
    request: Request,
    action_id: int,
    csrf_token: str = Form(""),
    db=Depends(get_db),
    user=Depends(require_user),
):
    _require_csrf(request, csrf_token)
    action = get_action_by_id(db, user_id=user.id, action_id=action_id)
    if action is None:
        raise HTTPException(status_code=404, detail="Tracker action not found")
    result = await in_worker_thread(
        db, _sync_completed_tracker_action, user_id=user.id, action=action
    )
    state = str(result["tracker_status"]).replace("_", " ")
    message = f"{action.tracker.title()} watched sync: {state}"
    return RedirectResponse(
        url=f"/plus/activity?view=system&message={quote(message, safe='')}",
        status_code=302,
    )


@router.post("/api/feedback")
async def feedback_api(
    request: Request,
    db=Depends(get_db),
    user=Depends(require_user),
):
    try:
        body = await request.json()
    except Exception:
        return {"status": "error", "detail": "Invalid JSON body"}
    if not isinstance(body, dict):
        return {"status": "error", "detail": "Invalid JSON body"}

    feedback_type = body.get("feedback_type", "")
    title = body.get("title", "")
    source = body.get("source")

    if not isinstance(feedback_type, str):
        return {"status": "error", "detail": "feedback_type must be a string"}
    if not isinstance(title, str):
        return {"status": "error", "detail": "title must be a string"}
    if source is None:
        source = "anilist"
    elif not isinstance(source, str):
        return {"status": "error", "detail": "source must be a string"}
    if not title:
        return {"status": "error", "detail": "title is required"}

    try:
        media_id = _coerce_optional_int(body.get("media_id"), "media_id")
        run_id = _coerce_optional_int(body.get("run_id"), "run_id")
        score = _coerce_optional_score(body.get("score"))
    except ValueError as e:
        return {"status": "error", "detail": str(e)}
    if score is not None and feedback_type != "already_watched":
        return {"status": "error", "detail": "score is only valid for already watched"}

    if run_id is not None:
        run_row = db.execute(
            "SELECT id FROM run_history WHERE id = ? AND user_id = ?",
            (run_id, user.id),
        ).fetchone()
        if run_row is None:
            return {"status": "error", "detail": "run_id is invalid"}

    try:
        save_feedback(db, user.id, source, media_id, title, feedback_type, run_id)
    except ValueError as e:
        return {"status": "error", "detail": str(e)}
    if source == "anilist":
        discover_hub.invalidate_tracker_cache(user.id)
    elif source in {"movie", "tv"}:
        discover_hub.invalidate_screen_cache(user.id)
    if feedback_type != "already_watched":
        return {"status": "ok", "local_saved": True}
    if source in {"movie", "tv"}:
        imdb_id = body.get("imdb_id")
        if (
            source == "movie"
            and isinstance(imdb_id, str)
            and re.fullmatch(r"tt[0-9]{7,10}", imdb_id)
            and media_id
        ):
            from omakase.plus.connections import movie_connections
            from omakase.plus.movie_history import UNSET as MOVIE_UNSET
            from omakase.plus.movie_history import MovieHistoryService
            from omakase.plus.movies import MovieError, MovieService

            try:
                await MovieHistoryService(MovieService(db, movie_connections(db, user.id))).save(
                    user.id,
                    imdb_id=imdb_id,
                    tmdb_id=media_id,
                    status="completed",
                    rating=score if score is not None else MOVIE_UNSET,
                )
            except (MovieError, ValueError):
                pass
        elif source == "tv" and media_id:
            from omakase.plus.connections import movie_connections
            from omakase.plus.tv_service import UNSET as TV_UNSET
            from omakase.plus.tv_service import TVError, TVService

            try:
                await TVService(db, movie_connections(db, user.id)).save_history(
                    user.id,
                    media_id,
                    status="completed",
                    rating=score if score is not None else TV_UNSET,
                )
            except (TVError, ValueError):
                pass
        return {
            "status": "ok",
            "local_saved": True,
            "tracker_status": "local_only",
            "detail": "Marked watched in your library. Future picks will exclude it.",
        }
    if media_id is None:
        return {
            "status": "ok",
            "local_saved": True,
            "tracker_status": "unavailable",
            "detail": "Saved locally; this recommendation has no tracker media ID.",
        }
    try:
        action = enqueue_completed(
            db,
            user_id=user.id,
            tracker=source,
            media_id=media_id,
            title=title,
            score_ten=score,
        )
    except TrackerActionError as exc:
        return {
            "status": "ok",
            "local_saved": True,
            "tracker_status": "unsupported",
            "detail": str(exc),
        }
    if action.sync_state == "synced":
        return {
            "status": "ok",
            "local_saved": True,
            "tracker_status": "synced",
            "idempotent": True,
        }
    return {
        "status": "ok",
        "local_saved": True,
        **await in_worker_thread(
            db, _sync_completed_tracker_action, user_id=user.id, action=action
        ),
    }


@router.post("/api/discover/track")
async def discover_track_api(
    request: Request,
    db=Depends(get_db),
    user=Depends(require_user),
):
    """Save watch status, episode progress, rating, or dismissal from For You without downloading."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"status": "error", "detail": "Invalid JSON body"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"status": "error", "detail": "Invalid JSON body"}, status_code=400)

    status_code, payload = await save_discover_track(db, user.id, body)
    if status_code != 200:
        return JSONResponse(payload, status_code=status_code)
    return payload


def _write_anilist_list(db, user_id: int, anilist_id: int, status: str) -> str:
    """Put a title on the viewer's AniList list and return the state to record."""
    client_id = os.getenv("ANILIST_CLIENT_ID", "")
    client_secret = os.getenv("ANILIST_CLIENT_SECRET", "")
    base_url = os.getenv("OMAKASE_PLUS_URL", "http://localhost:8765")
    redirect_uri = f"{base_url}/plus/integrations/anilist/callback"
    with writer_lease(db, user_id) as lease:
        credential = anilist_credential_fingerprint(db, user_id)
        require_anilist_credential(db, user_id, credential)
        require_writer_lease(db, user_id, lease)
        with with_valid_token(db, user_id, client_id, client_secret, redirect_uri) as token:
            require_writer_lease(db, user_id, lease)
            require_anilist_credential(db, user_id, credential)
            if status == "PLANNING":
                receipt = ensure_in_planning(token, anilist_id)
                status = str(receipt["entry"].get("status") or status).upper()
            else:
                add_to_planning(token, anilist_id, status)
            require_writer_lease(db, user_id, lease)
            require_anilist_credential(db, user_id, credential)
    return status


@router.post("/api/plan")
async def plan_api(
    request: Request,
    db=Depends(get_db),
    user=Depends(require_user),
):
    """Add an anime to the user's AniList Planning list (JSON endpoint).

    Accepts ``{"anilist_id": 123, "title": "...", "status": "PLANNING"}``.
    Deduplicates against the local ``anilist_plannings`` table.
    """
    try:
        body = await request.json()
    except (ValueError, UnicodeError):
        return {"status": "error", "detail": "Invalid JSON body"}
    if not isinstance(body, dict):
        return {"status": "error", "detail": "Invalid JSON body"}

    anilist_id = body.get("anilist_id")
    title = body.get("title", "")
    status_val = body.get("status", "PLANNING")

    if (
        type(anilist_id) is not int
        or anilist_id <= 0
        or not isinstance(title, str)
        or not title.strip()
        or not isinstance(status_val, str)
        or not status_val.strip()
    ):
        return {"status": "error", "detail": "anilist_id and title are required"}

    # Local dedupe
    existing = db.execute(
        "SELECT status FROM anilist_plannings WHERE user_id = ? AND anilist_id = ?",
        (user.id, anilist_id),
    ).fetchone()
    if existing:
        if status_val != "PLANNING":
            return {"status": "already_planned"}
        try:
            detail = await in_worker_thread(
                db, _plan_again, user.id, anilist_id, existing["status"]
            )
        except SecretUnreadable:
            return {
                "status": "deferred",
                "detail": f"{_ANILIST_UNREADABLE} Your list was not changed.",
            }
        return {"status": "already_planned", "detail": detail}

    try:
        tracker_status = await in_worker_thread(
            db, _write_anilist_list, user.id, anilist_id, status_val
        )
    except BridgeError as exc:
        return {
            "status": "deferred",
            "detail": f"{_ANILIST_UNREADABLE} Your list was not changed."
            if str(exc) == UNREADABLE
            else "Tracker writer busy or connection changed. No confirmed list update; retry after review.",
        }
    except ValueError as e:
        return {"status": "error", "detail": str(e)}
    except httpx.HTTPError as e:
        return {"status": "error", "detail": f"AniList API error: {e}"}

    _save_planning(db, user.id, anilist_id, title, tracker_status)
    db.commit()

    if tracker_status != status_val:
        return {
            "status": "already_planned",
            "detail": _plan_notice(db, user.id, tracker_status),
        }
    return {"status": "ok"}


# ── Plan & Download (Nyaa + Real-Debrid) ─────────────────────


@router.post("/api/plan-and-download")
async def plan_and_download(
    request: Request,
    user=Depends(require_user),
    db=Depends(get_db),
):
    """Plan an anime on AniList, then search nyaa.si and add to Real-Debrid.

    Body: {"anilist_id": 123, "title": "Anime Title"}
    """
    try:
        body = await request.json()
    except (ValueError, UnicodeError):
        return {"status": "error", "detail": "Invalid JSON body"}
    if not isinstance(body, dict):
        return {"status": "error", "detail": "Invalid JSON body"}
    anilist_id = body.get("anilist_id")
    title = body.get("title", "")

    if (
        type(anilist_id) is not int
        or anilist_id <= 0
        or not isinstance(title, str)
        or not title.strip()
    ):
        return {"status": "error", "detail": "anilist_id and title are required"}
    require_readable_connections(db, user.id)

    # 1. Add to AniList Planning if not already planned
    existing = db.execute(
        "SELECT id FROM anilist_plannings WHERE user_id = ? AND anilist_id = ?",
        (user.id, anilist_id),
    ).fetchone()

    if not existing:
        tracker_status = await in_worker_thread(
            db, _ensure_anilist_planning_best_effort, user.id, anilist_id
        )
        planning_id = _save_planning(db, user.id, anilist_id, title, tracker_status)
        db.commit()
    else:
        planning_id = existing["id"]

    # 2. Search nyaa.si for the best torrent
    from omakase.plus.automation import search_and_download

    released = title_matching.release_year(db, anilist_id, title)
    result = await search_and_download(
        db, user.id, title, planning_id=planning_id, released=released
    )
    return result


# ── Friendly browser errors ─────────────────────────────────


async def saved_settings_unavailable(
    request: Request, error: SecretUnreadable | MasterKeyMissing
) -> Response:
    """Answer an action that needs a saved setting this server's master key cannot open.

    Pages that only show something keep working without it. The app registers this for the
    rest, so nobody meets a blank server error or a wrong "not connected".
    """
    if "text/html" not in request.headers.get("accept", ""):
        return _machine_response({"detail": str(error)}, 503)
    locked = isinstance(error, SecretUnreadable)
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            "status_code": 503,
            "locked": locked,
            "someone_elses": str(error) == OWNER_UNREADABLE,
            "error_code": "Settings locked" if locked else "Master key missing",
            "title": "Saved settings can't be read" if locked else "Settings can't be saved",
            "message": str(error),
            "signed_in": bool(request.cookies.get(_SESSION_COOKIE)),
        },
        status_code=503,
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/{path:path}", response_class=HTMLResponse)
async def plus_browser_not_found(request: Request, path: str):
    """Return a branded page for browser navigation and JSON for API clients."""
    del path
    if "text/html" not in request.headers.get("accept", ""):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            "status_code": 404,
            "error_code": "404",
            "title": "Page not found",
            "message": "That page is not part of this Omakase server.",
            "signed_in": bool(request.cookies.get(_SESSION_COOKIE)),
        },
        status_code=404,
        headers={"Cache-Control": "private, no-store"},
    )
