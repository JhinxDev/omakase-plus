"""Viewer-owned For You recommendations and explicit request intake."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

import httpx
from starlette.concurrency import run_in_threadpool

from omakase.plus import (
    anime_shows,
    connections,
    households,
    library_disk,
    local_library,
    movie_fallback,
    movies_store,
    package_receipts,
    request_candidates,
    server_files,
    title_matching,
    tv_provider_requests,
)
from omakase.plus import (
    discover_hub as hub,
)
from omakase.plus import request_status as status_model
from omakase.plus.btih import normalize_btih
from omakase.plus.catalog_search import AnimeCatalogSearch, CatalogSearchError, _plain
from omakase.plus.connections import movie_connections
from omakase.plus.debrid_anime import anime_episodes
from omakase.plus.debrid_catalog import movie_ids as debrid_movie_ids
from omakase.plus.debrid_library import (
    DebridLibrary,
    DebridLibraryError,
    account_binding,
    account_token,
    catalog_library,
)
from omakase.plus.direct import resolve_direct_request
from omakase.plus.household_media import personal_legacy_visible
from omakase.plus.library_search import (
    collapse_repeated_letters,
    normalize_text,
    score_title_match,
    search_local_library,
)
from omakase.plus.local_list import monitoring_excluded
from omakase.plus.master_key import (
    PAUSED_REASON,
    background_paused,
    require_readable_connections,
)
from omakase.plus.media_store import upsert_monitor
from omakase.plus.media_sync import _monitor_withdrawn
from omakase.plus.movies import MovieError, MovieService
from omakase.plus.providers import playback as playback_providers
from omakase.plus.providers.qbittorrent import QBittorrentError
from omakase.plus.radarr_sonarr import ArrError
from omakase.plus.realdebrid import RealDebridClient
from omakase.plus.search_routes import _input, _SearchLimit, shared_catalog_search
from omakase.plus.title_removal import removal_outcome
from omakase.plus.tv_service import TVError, TVService
from omakase.plus.web_playback_catalog import personal_scope
from omakase.plus.web_playback_navigation import _candidates
from omakase.plus.web_playback_source import PlaybackSourceError, qualified_publication

_CATEGORIES = {"anime": "anime", "tv": "tv", "movies": "movie"}
_GONE_FROM_LIBRARY = frozenset({"removed", "removing"})
_SEARCH_HEADINGS = {"anime": "Anime", "tv": "TV Shows", "movies": "Movies"}
_LABELS = status_model.LABELS
_MOVIE_PROGRESS_LABELS = status_model.MOVIE_PROGRESS_LABELS
_CLOUD_LIBRARY = DebridLibrary()
_FALLBACK_AFTER_RIVEN = frozenset(
    {
        "backend_failed",
        "backend_item_missing",
        "backend_unavailable",
        "investigation_exhausted",
        "no_eligible_results",
        "search_complete",
        "transport_error",
        "transport_timeout",
    }
)
_POSTER = re.compile(
    r"https://(?:image\.tmdb\.org/t/p/(?:w[0-9]{2,4}|original)/[A-Za-z0-9_-]{1,96}"
    r"|s4\.anilist\.co/file/anilistcdn/media/anime/cover/(?:medium|large)/[A-Za-z0-9_-]{1,128})"
    r"\.(?:jpg|jpeg|png|webp)"
)
# The wide picture behind a selected title. The apps load it themselves, so only a w1280
# TMDB backdrop or a picture on the AniList CDN is passed on.
_BACKDROP = re.compile(
    r"https://(?:image\.tmdb\.org/t/p/w1280/[A-Za-z0-9_-]{1,96}"
    r"|s4?\.anilist\.co/file/anilistcdn/(?:[A-Za-z0-9_-]{1,64}/){1,4}[A-Za-z0-9_-]{1,128})"
    r"\.(?:jpg|jpeg|png|webp)"
)


RADARR_SENT = "Sent to Radarr."
SERVICE_SILENT = "Your request was kept because the download service did not answer. Try again."


class ForYouError(ValueError):
    def __init__(self, detail: str, status: int = 409, *, retry_after: int | None = None):
        super().__init__(detail)
        self.detail = detail
        self.status = status
        self.retry_after = retry_after


class DeletionRefused(ForYouError):
    """Nothing is claimed as deleted and the request stays, so it can be tried again."""

    def __init__(self, detail: str, code: str, status: int = 409, *, removed: int = 0):
        super().__init__(detail, status)
        self.code = code
        self.removed = removed  # downloads qBittorrent had already deleted


def _identity(kind, title_id):
    if type(title_id) is int:
        title_id = str(title_id)
    if isinstance(title_id, str):
        if kind == "movie" and re.fullmatch(r"tt[0-9]{7,10}", title_id):
            return title_id
        if (
            kind in {"anime", "tv"}
            and re.fullmatch(r"[1-9][0-9]{0,9}", title_id)
            and int(title_id) <= 2**31 - 1
        ):
            return title_id
    raise ForYouError("Choose a valid catalog title.", 422)


def _require_visible(db, scope, kind, title_id, *, season=0):
    removed = db.execute(
        """SELECT 1 FROM library_items WHERE library_id=? AND domain=?
           AND canonical_id=? AND season_number=? AND state='removed'""",
        (scope.library_id, kind, title_id, season),
    ).fetchone()
    if removed or not personal_legacy_visible(
        db, scope, domain=kind, canonical_id=title_id, season=season
    ):
        raise ForYouError("This title is unavailable in your personal library.")


def _scope(db, user_id):
    try:
        return personal_scope(db, user_id)
    except (households.HouseholdError, PlaybackSourceError):
        raise ForYouError("Your personal library is unavailable.", 404) from None


def _movie_status(
    db, user_id, title_id, library=None, movie_card=None, observations=(), *, include_removed=False
):
    """Project one movie request through the shared status model."""
    removed_filter = "" if include_removed else "AND r.code!='copy_removed'"
    row = db.execute(
        f"""SELECT c.title,c.year,c.poster_url,r.imdb_id,r.code,r.detail,r.created_at,r.updated_at,
                   r.backend_id IS NOT NULL AS provider_record_confirmed
            FROM movie_requests r JOIN movie_catalog c USING(user_id,imdb_id)
            WHERE r.user_id=? AND r.imdb_id=? {removed_filter}""",
        (user_id, title_id),
    ).fetchone()
    if row is None:
        return None
    card_matches = movie_card and movie_card.get("imdb_id") == title_id
    if card_matches and "cloud_match" in movie_card:
        library = ("", None) if movie_card["cloud_match"] else None
        ready = None
    else:
        if card_matches and movie_card.get("plex_present"):
            library = ("", movie_card.get("plex_indexed_at"))
        if card_matches and movie_card.get("state") == "ready" and movie_card.get("verified_at"):
            ready = {"verified_at": movie_card["verified_at"]}
        else:
            fingerprint = library[0] if library else None
            ready = db.execute(
                """SELECT verified_at FROM movie_verifications
                   WHERE user_id=? AND imdb_id=? AND proof_schema=1 AND state='ready' AND plex_key!=''
                     AND (? IS NULL OR fingerprint=?) AND julianday(expires_at)>julianday('now')
                   ORDER BY verified_at DESC LIMIT 1""",
                (user_id, title_id, fingerprint, fingerprint),
            ).fetchone()
    milestones = list(observations or ())
    known = {entry[0] for entry in milestones if entry[0] != "candidate_rejected"}
    lifecycle = row["created_at"]
    for observed in status_model.observations(user_id, "movie", str(title_id), lifecycle=lifecycle):
        # Repeated verified candidate rejections are distinct events.
        if observed[0] == "candidate_rejected" or observed[0] not in known:
            milestones.append(observed)
            known.add(observed[0])
    model = status_model.build_movie(
        row,
        title=row["title"],
        library_at=library[1] if library else None,
        in_library=bool(library),
        ready_at=ready["verified_at"] if ready else None,
        observations_list=milestones,
        provider_record_confirmed=bool(row["provider_record_confirmed"]),
    )
    model["release_year"] = row["year"]
    model["can_request_again"] = model["removed"]
    if (
        row["code"] == "requested"
        and row["detail"] == RADARR_SENT
        and model["state"] == "requested"
    ):
        model["status_label"] = "Requested"
        model["detail"] = "Radarr has the request."
    if row["poster_url"]:
        model["poster_href"] = f"/plus/movies/{title_id}/artwork?variant=poster"
    return model


async def _movie_library(
    db, scope, *, candidates=None
) -> dict[str, tuple[str, str | None]] | set[str]:
    """Return Plex index evidence or the selected Real-Debrid/local inventory matches."""
    selection = playback_providers.select(db, scope.viewer_id)
    cloud_playback = selection.cloud_route
    local_playback = selection.local_route
    direct_playback = cloud_playback or local_playback
    if candidates is None:
        imdb_ids = [
            row[0]
            for row in db.execute(
                """SELECT imdb_id FROM movie_requests WHERE user_id=? AND code!='copy_removed'
                   ORDER BY updated_at DESC,imdb_id LIMIT 30""",
                (scope.viewer_id,),
            )
        ]
    else:
        imdb_ids = [
            imdb_id
            for imdb_id in candidates
            if (request := movies_store.get_request(db, scope.viewer_id, imdb_id))
            and request["code"] != "copy_removed"
        ]
    if not imdb_ids:
        return set() if direct_playback else {}
    try:
        async with asyncio.timeout(5):
            if cloud_playback:
                return (await debrid_movie_ids(db, scope, catalog_library)).intersection(imdb_ids)
            if local_playback:
                return local_library.local_movie_ids(db, scope.viewer_id).intersection(imdb_ids)
            service = MovieService(db, movie_connections(db, scope.viewer_id))
            return await service.indexed_requests(scope.viewer_id, imdb_ids)
    except (MovieError, DebridLibraryError, PlaybackSourceError, TimeoutError):
        return set() if direct_playback else {}


def _anime_ready_episodes(db, scope, monitor, publication) -> set[int]:
    import json

    selection = playback_providers.select(db, scope.viewer_id)
    ready: set[int] = set()
    looked = False  # at everything the person's own route can play, as the library page does
    if selection.cloud_route and account_token(db, scope.viewer_id):
        ready |= set(anime_episodes(db, scope, monitor["id"]))
        looked = True
    if selection.local_route:
        ready |= set(local_library.local_anime_episodes(db, scope.viewer_id, monitor["id"]).keys())
        looked = bool(ready) or library_disk.state(db) == library_disk.HERE
    if selection.publication_route:
        ready |= set(_candidates(db, scope, monitor, publication))
    stored = (
        ()
        if looked
        else db.execute(
            "SELECT usable_coverage_json FROM media_assets WHERE monitor_id=? AND status='downloaded'",
            (monitor["id"],),
        ).fetchall()
    )
    for asset in stored:
        try:
            cov = json.loads(asset[0] or "[]")
            if isinstance(cov, list):
                ready.update(int(ep) for ep in cov if isinstance(ep, int) and ep >= 0)
        except (ValueError, TypeError):
            pass
    min_ep = 0 if monitor["format"] == "MOVIE" else 1
    return {ep for ep in ready if ep >= min_ep}


def _anime_playable(db, scope, monitor, publication):
    selection = playback_providers.select(db, scope.viewer_id)
    first = 0 if monitor["format"] == "MOVIE" else 1
    if selection.cloud_route and account_token(db, scope.viewer_id):
        return first in anime_episodes(db, scope, monitor["id"])
    if selection.local_route:
        return first in local_library.local_anime_episodes(db, scope.viewer_id, monitor["id"])
    if selection.publication_route:
        return first in _candidates(db, scope, monitor, publication)
    return False


def _anime_withdrawal(db, monitor_id):
    """Say why an anime is no longer fetched, when somebody took it away. None otherwise.

    ``again`` is True when asking for the title once more is enough to bring it back.
    """
    if not _monitor_withdrawn(db, monitor_id):
        return None
    off_the_list = monitoring_excluded(db, monitor_id)
    removal = db.execute(
        """SELECT id, status, requested_at, completed_at FROM media_title_removals
           WHERE monitor_id=? ORDER BY id DESC LIMIT 1""",
        (monitor_id,),
    ).fetchone()
    if removal is not None and removal["status"] == "provider_failed":
        return {
            "state": "failed",
            "detail": "Some of its files could not be deleted yet. Omakase tries again by itself.",
            "at": removal["requested_at"],
            "again": False,
        }
    if removal is not None and removal["status"] != "complete":
        return {
            "state": "removing",
            "detail": "Its files are being deleted.",
            "at": removal["requested_at"],
            "again": False,
        }
    finished = db.execute(
        "SELECT requested_at FROM completion_plex_cleanup_blocks WHERE monitor_id=?", (monitor_id,)
    ).fetchone()
    stop = db.execute(
        "SELECT stopped_at FROM anime_request_stops WHERE monitor_id=?", (monitor_id,)
    ).fetchone()
    if removal is not None:
        kept = removal_outcome(db, removal["id"])["label"] in {"Copy kept", "Removed from Plex"}
        detail = "Removed. A copy of the files was kept." if kept else "The files were deleted."
        at = removal["completed_at"] or removal["requested_at"]
    elif finished is not None:
        detail, at = "You finished this title, so nothing more is downloaded.", finished[0]
    elif off_the_list:
        detail, at = "You took this title off your list.", None
    else:
        detail, at = "Stopped. Nothing is downloaded for this title.", stop[0] if stop else None
    return {
        "state": "removed",
        "detail": detail,
        "at": at,
        "again": not off_the_list and finished is None,
    }


def _anime_model(db, scope, row, monitor, *, publication=None):
    if monitor is not None:
        try:
            _require_visible(
                db, scope, "anime", str(monitor["anilist_id"]), season=monitor["season_number"] or 0
            )
        except ForYouError:
            return None
    last_run = (
        db.execute(
            """SELECT outcome,accepted_count,covered_count FROM media_sync_runs
               WHERE monitor_id=? ORDER BY id DESC LIMIT 1""",
            (monitor["id"],),
        ).fetchone()
        if monitor is not None
        else None
    )
    ready_eps = (
        _anime_ready_episodes(db, scope, monitor, publication) if monitor is not None else set()
    )
    playable = (
        bool((0 if monitor["format"] == "MOVIE" else 1) in ready_eps)
        or _anime_playable(db, scope, monitor, publication)
        if monitor is not None
        else False
    )
    withdrawal = _anime_withdrawal(db, monitor["id"]) if monitor is not None else None
    model = status_model.build_anime(
        anilist_id=row["title_id"],
        title=row["title"],
        created_at=row["created_at"],
        monitor=monitor,
        last_run=last_run,
        playable=playable,
        ready_episodes=ready_eps,
        withdrawal=withdrawal,
        provider_connected=bool(
            connections._saved(db, scope.viewer_id, "realdebrid_api_key")
            or connections._saved(db, scope.viewer_id, "qbittorrent_url")
            or getattr(playback_providers.select(db, scope.viewer_id), "local_route", False)
        ),
    )
    model["can_request_again"] = bool(model["removed"] and withdrawal and withdrawal["again"])
    if monitor is not None:
        model["poster_href"] = f"/plus/media/{monitor['anilist_id']}/poster"
    return model


def _tv_model(db, scope, row):
    local_route = bool(
        getattr(playback_providers.select(db, scope.viewer_id), "local_route", False)
    )
    progress = tv_provider_requests.read(db, scope.viewer_id, row["title_id"])
    if progress and progress["snapshot"]:
        service = TVService(db, movie_connections(db, scope.viewer_id))
        progress = tv_provider_requests.project_library(
            db, scope.viewer_id, service, progress, row["title_id"]
        )
    if local_route:
        tmdb_id = int(row["title_id"])
        local_eps = local_library.local_tv_episode_ids(db, scope.viewer_id, tmdb_id)
        service = TVService(db, movie_connections(db, scope.viewer_id))
        metadata = service._raw(scope.viewer_id, tmdb_id)
        expected_count = 0
        if progress and progress.get("snapshot"):
            expected_count = int(progress["snapshot"].get("expected") or 0)
        elif metadata:
            seasons = tv_provider_requests.exact_seasons(metadata)
            expected_count = len(tv_provider_requests.expected_episodes(metadata, seasons))
        complete = bool(local_eps) and (expected_count == 0 or len(local_eps) >= expected_count)
        library_at = None
        if complete:
            local_files = local_library.local_tv_files(db, scope.viewer_id, tmdb_id)
            latest_ns = max((entry.mtime_ns for entry in local_files), default=0)
            library_at = (
                datetime.fromtimestamp(latest_ns / 1_000_000_000, tz=UTC)
                .isoformat(timespec="seconds")
                .replace("+00:00", "Z")
                if latest_ns > 0
                else row["created_at"]
            )
        elif progress is None and local_eps and expected_count > 0:
            seasons_list = (
                tv_provider_requests.exact_seasons(metadata)
                if metadata
                else sorted({season for season, _ in local_eps})
            )
            expected_set = (
                tv_provider_requests.expected_episodes(metadata, seasons_list)
                if metadata
                else set()
            )
            by_season: dict[int, list[dict[str, object]]] = {}
            for season_num, ep_num in sorted(expected_set or local_eps):
                by_season.setdefault(season_num, []).append(
                    {"episode": ep_num, "status": "Checking local storage"}
                )
            progress = tv_provider_requests.project_library(
                db,
                scope.viewer_id,
                service,
                {
                    "origin": "viewer",
                    "submission": "observed",
                    "seasons": seasons_list,
                    "checked_at": None,
                    "changed_at": row["created_at"],
                    "snapshot": {
                        "status": "Some episodes on local storage",
                        "expected": expected_count,
                        "seasons": [
                            {"season": season_num, "episodes": eps}
                            for season_num, eps in sorted(by_season.items())
                        ],
                    },
                },
                row["title_id"],
            )
        model = status_model.build_tv(
            tmdb_id=row["title_id"],
            title=row["title"],
            created_at=row["created_at"],
            library_at=library_at,
            library_source="local_storage",
            provider=progress,
            can_check=True,
        )
        model["poster_href"] = f"/plus/tv/{row['title_id']}/artwork?variant=poster"
        return model
    snapshot = db.execute(
        """SELECT complete,observed_at FROM tv_plex_snapshots
           WHERE user_id=? AND tmdb_id=? AND complete=1""",
        (scope.viewer_id, int(row["title_id"])),
    ).fetchone()
    library_at = snapshot["observed_at"] if snapshot is not None else None
    if library_at is None:
        episode = db.execute(
            """SELECT max(updated_at) FROM tv_episodes
               WHERE user_id=? AND tmdb_id=? AND plex_present=1""",
            (scope.viewer_id, int(row["title_id"])),
        ).fetchone()
        library_at = episode[0] if episode is not None else None
    model = status_model.build_tv(
        tmdb_id=row["title_id"],
        title=row["title"],
        created_at=row["created_at"],
        library_at=library_at,
        library_source="plex_snapshot" if snapshot is not None else "plex_episode",
        provider=progress,
        can_check=tv_provider_requests.enabled(),
    )
    model["poster_href"] = f"/plus/tv/{row['title_id']}/artwork?variant=poster"
    return model


def _request_status(
    db,
    scope,
    kind,
    title_id,
    *,
    publication=None,
    movie_library=None,
    movie_card=None,
    include_removed=False,
):
    if kind == "movie":
        if not personal_legacy_visible(db, scope, domain=kind, canonical_id=title_id):
            return None
        if isinstance(movie_library, set):
            movie_card = {"imdb_id": title_id, "cloud_match": title_id in movie_library}
        elif movie_library is None and movie_card is None:
            selection = playback_providers.select(db, scope.viewer_id)
            if getattr(selection, "cloud_route", False):
                movie_card = {"imdb_id": title_id, "cloud_match": False}
            elif getattr(selection, "local_route", False):
                movie_card = {
                    "imdb_id": title_id,
                    "cloud_match": title_id in local_library.local_movie_ids(db, scope.viewer_id),
                }
        return _movie_status(
            db,
            scope.viewer_id,
            title_id,
            movie_library.get(title_id) if isinstance(movie_library, dict) else None,
            movie_card,
            include_removed=include_removed,
        )
    row = db.execute(
        """SELECT title_id,title,created_at FROM for_you_requests
           WHERE user_id=? AND kind=? AND title_id=?""",
        (scope.viewer_id, kind, title_id),
    ).fetchone()
    if row is None:
        return None
    if kind == "tv":
        return _tv_model(db, scope, row)
    monitor = db.execute(
        "SELECT * FROM media_monitors WHERE user_id=? AND anilist_id=?",
        (scope.viewer_id, title_id),
    ).fetchone()
    model = _anime_model(db, scope, row, monitor, publication=publication)
    if model is not None and model["can_request_again"] and not include_removed:
        return None  # gone, and free to be asked for again: as for a removed movie
    return model


def _decorate(db, user_id, models):
    """Add the display wording, and say so while nothing can happen to a request."""
    local_mode = bool(getattr(playback_providers.select(db, user_id), "local_route", False))
    waiting = PAUSED_REASON if background_paused(db, user_id) else ""
    for model in models:
        status_model.decorate_display(model, local_mode=local_mode, waiting=waiting)


def request_status(db, user_id, kind, title_id, *, movie_card=None):
    scope = _scope(db, user_id)
    model = _request_status(db, scope, kind, _identity(kind, title_id), movie_card=movie_card)
    if model is not None:
        movie_fallback.attach_summaries(db, user_id, [model])
        _decorate(db, user_id, [model])
    return model


def _active_request(status):
    return status["category"] != "history"


def _requests(db, scope, kind, *, publication=None, movie_library=None):
    if kind == "movie":
        rows = db.execute(
            """SELECT imdb_id FROM movie_requests WHERE user_id=? AND code!='copy_removed'
               ORDER BY updated_at DESC,imdb_id LIMIT 30""",
            (scope.viewer_id,),
        )
    else:
        rows = db.execute(
            """SELECT title_id FROM for_you_requests WHERE user_id=? AND kind=?
               ORDER BY created_at DESC,title_id DESC LIMIT 30""",
            (scope.viewer_id, kind),
        )
    return [
        status
        for row in rows
        if (
            status := _request_status(
                db, scope, kind, str(row[0]), publication=publication, movie_library=movie_library
            )
        )
    ]


async def dashboard(db, user_id):
    """Read-only owner-scoped dashboard model for the web Requests screen."""
    scope = _scope(db, user_id)
    movie_ids = [
        row[0]
        for row in db.execute(
            """SELECT imdb_id FROM movie_requests WHERE user_id=?
               ORDER BY updated_at DESC,imdb_id LIMIT 30""",
            (scope.viewer_id,),
        )
    ]
    movie_library = await _movie_library(db, scope) if movie_ids else {}
    models = []
    for imdb_id in movie_ids:
        model = _request_status(
            db,
            scope,
            "movie",
            str(imdb_id),
            movie_library=movie_library,
            include_removed=True,
        )
        if model is not None:
            models.append(model)
    publication = _publication_reader(db)
    for kind in ("anime", "tv"):
        rows = db.execute(
            """SELECT title_id FROM for_you_requests WHERE user_id=? AND kind=?
               ORDER BY created_at DESC,title_id DESC LIMIT 60""",
            (scope.viewer_id, kind),
        )
        for row in rows:
            model = _request_status(
                db, scope, kind, str(row[0]), publication=publication, include_removed=True
            )
            if model is not None:
                models.append(model)
    request_candidates.attach_search_summaries(db, user_id, models)
    movie_fallback.attach_summaries(db, user_id, models)
    _decorate(db, user_id, models)
    return status_model.group(models)


async def request_detail(db, user_id, kind, title_id):
    """Read-only detail model for one owner-scoped request."""
    title_id = _identity(kind, title_id)
    scope = _scope(db, user_id)
    if kind == "movie":
        library = await _movie_library(db, scope, candidates=[title_id])
        model = _request_status(
            db, scope, "movie", title_id, movie_library=library, include_removed=True
        )
    else:
        model = _request_status(
            db,
            scope,
            kind,
            title_id,
            publication=_publication_reader(db),
            include_removed=True,
        )
    if model is None:
        raise ForYouError("Request not found.", 404)
    request_candidates.attach_search_summaries(db, user_id, [model])
    movie_fallback.attach_summaries(db, user_id, [model])
    _decorate(db, user_id, [model])
    return model


def _record_movie_observation(user_id, title_id, row, code, occurred_at):
    """Record one verified provider milestone for the request lifecycle."""
    if code not in status_model.OBSERVATION_CODES or occurred_at is None:
        return
    if row is None:
        return
    try:
        status_model.record_observation(
            user_id,
            "movie",
            str(title_id),
            lifecycle=row["created_at"],
            code=code,
            occurred_at=occurred_at,
        )
    except status_model.RequestStatusError:
        return


def _publication_reader(db):
    @lru_cache(maxsize=1)
    def publication():
        try:
            return qualified_publication(db)
        except (ValueError, KeyError, TypeError, RecursionError):
            return None

    return publication


def _saved_watchlist_keys(db, user_id: int) -> set[tuple[str, str]]:
    from omakase.plus.product_views import saved_media_watchlist

    keys: set[tuple[str, str]] = set()
    try:
        rows = db.execute(
            "SELECT anilist_id FROM anilist_plannings WHERE user_id = ? AND status = 'PLANNING'",
            (user_id,),
        ).fetchall()
        for row in rows:
            keys.add(("anime", str(row["anilist_id"])))
    except Exception:
        pass
    for item in saved_media_watchlist(db, user_id=user_id):
        keys.add((str(item["kind"]), str(item["canonical_id"])))
    return keys


def _project_shelves(db, scope, rows, *, publication, requests=(), movie_library=None):
    known = {(status["kind"], status["title_id"]): status for status in requests}
    watchlist_keys = _saved_watchlist_keys(db, scope.viewer_id)
    shelves = []
    for row in rows:
        cards = []
        kind = row.get("kind") or _CATEGORIES.get(row["key"], "anime")
        for source in row["cards"]:
            if "id" not in source:
                cards.append(source)
                continue
            try:
                title_id = _identity(kind, source["id"])
            except ForYouError:
                continue
            status = known.get((kind, title_id)) or _request_status(
                db, scope, kind, title_id, publication=publication, movie_library=movie_library
            )
            poster = source.get("poster_url")
            backdrop = source.get("backdrop_url")
            is_saved = bool(source.get("saved")) or (kind, title_id) in watchlist_keys
            watch_status = source.get("watch_status") or ("planned" if is_saved else None)
            cards.append(
                {
                    **source,
                    "id": title_id,
                    "kind": kind,
                    "poster_url": poster
                    if isinstance(poster, str) and _POSTER.fullmatch(poster)
                    else None,
                    "backdrop_url": backdrop
                    if isinstance(backdrop, str) and _BACKDROP.fullmatch(backdrop)
                    else None,
                    "summary": (source.get("summary") or "")[:650],
                    "request": status,
                    "saved": is_saved,
                    "watch_status": watch_status,
                    "can_request": not status
                    and not source.get("owned")
                    and not source.get("available")
                    and source.get("requestable", True),
                }
            )
        shelves.append({**row, "kind": kind, "cards": cards})
    return shelves


async def recommendations(db, user_id, category):
    if category != "screen" and category not in _CATEGORIES:
        raise ForYouError("Choose a For You category.", 422)
    scope = _scope(db, user_id)
    history_unavailable = False
    movie_library = None
    if category == "anime":
        from omakase.plus.product_views import discover_view

        catalog, watched, seed = await asyncio.gather(
            hub.anime_catalog(),
            hub.tracker_watched_ids(db, user_id),
            hub.tracker_top_seed(db, user_id),
        )
        history_unavailable = watched is None
        if history_unavailable:
            rows = []
        else:
            seed_cards = await hub.anime_seed_recommendations(seed["id"]) if seed else []
            latest_ai = (discover_view(db, user_id=user_id).get("latest") or {}).get("picks", ())
            rows = hub.anime_shelves(
                db,
                user_id,
                catalog,
                hub.viewer_monitors(db, user_id),
                watched,
                seed=seed,
                seed_cards=seed_cards,
                ai_picks=latest_ai,
            )
    else:
        if category in {"movies", "screen"}:
            rows, movie_library = await asyncio.gather(
                hub.screen_shelves(db, user_id, kind=category), _movie_library(db, scope)
            )
        else:
            rows = await hub.screen_shelves(db, user_id, kind=category)
        if category != "screen":
            target_kind = _CATEGORIES[category]
            rows = [
                row
                for row in rows
                if row.get("kind") == target_kind
                or (row.get("kind") is None and row["key"] == category)
            ]

    publication = _publication_reader(db)

    kinds = ("movie", "tv") if category == "screen" else (_CATEGORIES[category],)
    requests = [
        status
        for kind in kinds
        for status in _requests(
            db, scope, kind, publication=publication, movie_library=movie_library
        )
    ]
    request_candidates.attach_search_summaries(db, user_id, requests)
    movie_fallback.attach_summaries(db, user_id, requests)
    _decorate(db, user_id, requests)
    return {
        "category": category,
        "rows": _project_shelves(
            db, scope, rows, publication=publication, requests=requests, movie_library=movie_library
        ),
        "requests": [status for status in requests if _active_request(status)],
        "history_unavailable": history_unavailable,
    }


def _in_library(card) -> bool:
    return bool(card.get("library_id")) and card.get("library_status") not in _GONE_FROM_LIBRARY


async def _search_cards(db, scope, query, category, *, cached_only=False):
    """One category's matches. ``search`` ranks them and keeps the best for each shelf."""
    user_id = scope.viewer_id
    if category == "anime":
        catalog = AnimeCatalogSearch(db, user_id)
        records = await (catalog.cached(query) if cached_only else catalog.search(query))
        format_labels = {"MOVIE": "Anime film", "TV": "Anime series", "TV_SHORT": "Short series"}
        return [
            {
                "id": record["id"],
                "title": record["title"],
                "aliases": record.get("aliases") or [],
                "synonyms": record.get("synonyms") or [],
                "poster_url": record.get("catalog_poster_url"),
                "backdrop_url": record.get("catalog_backdrop_url"),
                "summary": record.get("description"),
                "owned": bool(record.get("library_present")),
                "year": record.get("year"),
                "format": format_labels.get(record.get("format"), record.get("format") or "Anime"),
                "episodes": record.get("episode_total"),
                "genres": record.get("genres") or [],
                "airing": record.get("status") == "RELEASING",
                "trailer": record.get("trailer"),
                "watch_status": record.get("watch_status"),
            }
            for record in records
        ]

    if cached_only:  # Only AniList keeps results that can be shown during a pause.
        return []
    connections = movie_connections(db, user_id)
    if category == "movies":
        # Search cards carry a trailer, which saved rows do not keep.
        records = await MovieService(db, connections).search(user_id, query, trailers=True)
        return [
            {
                "id": record["imdb_id"],
                "tmdb_id": record.get("tmdb_id"),
                "title": record["title"],
                "poster_url": record.get("poster_url"),
                "backdrop_url": record.get("backdrop_url"),
                "summary": _plain(record.get("overview")),
                "year": record.get("year"),
                "format": "Movie",
                "genres": record.get("genres") or [],
                "trailer": record.get("trailer"),
                "owned": bool(record.get("plex_key") or record.get("state") == "ready"),
            }
            for record in records
        ]

    service = TVService(db, connections)
    records = await service.search(user_id, query)
    cards = []
    for record in records:
        raw = service._raw(user_id, record["tmdb_id"]) or {}
        cards.append(
            {
                "id": record["tmdb_id"],
                "tmdb_id": record["tmdb_id"],
                "title": record["title"],
                "aliases": [record["original_name"]] if record.get("original_name") else [],
                "anime": bool(record.get("anime")),
                "poster_url": raw.get("poster_url"),
                "backdrop_url": raw.get("backdrop_url"),
                "summary": record.get("overview"),
                "available": bool(record.get("in_plex_episodes")),
                "year": record.get("year") or raw.get("year"),
                "format": "Anime series" if record.get("anime") else "TV show",
                "genres": record.get("genres") or raw.get("genres") or [],
                "trailer": record.get("trailer") or raw.get("trailer"),
                "watch_status": record.get("status")
                if record.get("status") not in {None, "unwatched"}
                else None,
            }
        )
    return cards


async def search(db, user_id, query, category="all"):
    """Search the same personal catalog as the web with one shared search budget."""
    try:
        query = _input(query, category)
    except CatalogSearchError as error:
        raise ForYouError(error.detail, error.status_code) from None
    scope = _scope(db, user_id)
    if len(query) < 2:
        return {
            "category": category,
            "rows": [],
            "requests": [],
            "history_unavailable": False,
            "warnings": [],
        }

    from omakase.plus.library_search import STARTS_WITH_MATCH, match_rank

    # Installed apps accept at most 30 cards in one row (LiveLibraryClient.catalogPage).
    per_category = 24
    local_matches = search_local_library(db, user_id, query, category, limit=per_category)
    domain_to_category = {"anime": "anime", "movie": "movies", "tv": "tv"}
    local_by_category: dict[str, list[tuple[float, dict]]] = {}
    for score, card in local_matches:
        cat = domain_to_category.get(card.get("media_type"))
        if cat:
            local_by_category.setdefault(cat, []).append((score, card))

    async def cards_for(kind):
        return await _search_cards(db, scope, query, kind)

    async def cached_cards(kind):
        return await _search_cards(db, scope, query, kind, cached_only=True)

    try:
        categories, outcomes = await shared_catalog_search.run(
            user_id, category, cards_for, cached_cards
        )
    except _SearchLimit as error:
        raise ForYouError(error.detail, error.status_code, retry_after=error.retry_after) from None

    q_norm = normalize_text(query)
    collapsed = collapse_repeated_letters(query)
    recovered_outcomes = []
    for key, (records, warning) in zip(categories, outcomes, strict=True):
        if not records and warning is None:
            if local_by_category.get(key):
                best_title = local_by_category[key][0][1]["title"]
                if normalize_text(best_title) != q_norm:
                    try:
                        records = await asyncio.wait_for(
                            _search_cards(db, scope, best_title, key), 6.0
                        )
                    except Exception:
                        records = []
            elif key in {"movies", "tv"} and collapsed.casefold() != query.casefold():
                try:
                    records = await asyncio.wait_for(_search_cards(db, scope, collapsed, key), 6.0)
                except Exception:
                    records = []
        recovered_outcomes.append((records, warning))

    found_anime = next(
        (cards for key, (cards, _) in zip(categories, recovered_outcomes) if key == "anime"), []
    )
    in_library = {card["id"] for _, card in local_by_category.get("tv", ())}
    rows = []
    warnings = []
    for key, (records, warning) in zip(categories, recovered_outcomes, strict=True):
        if key == "tv":
            records = anime_shows.without_twins(records, found_anime, in_library)
        if warning:
            warnings.append(warning)
        kind = _CATEGORIES[key]
        cards = {}
        local_scores: dict[str, float] = {}
        for record in records:
            try:
                title_id = _identity(kind, record["id"])
            except ForYouError:
                continue
            if kind != "anime":
                try:
                    _require_visible(db, scope, kind, title_id)
                except ForYouError:
                    continue
            cards.setdefault(title_id, record)
        for score, local_card in local_by_category.get(key, ()):
            try:
                title_id = _identity(kind, local_card["id"])
            except ForYouError:
                continue
            if kind != "anime":
                try:
                    _require_visible(db, scope, kind, title_id)
                except ForYouError:
                    continue
            local_scores[title_id] = max(local_scores.get(title_id, 0.0), score)
            if title_id not in cards:
                format_labels = {
                    "MOVIE": "Anime film",
                    "TV": "Anime series",
                    "TV_SHORT": "Short series",
                }
                cards[title_id] = {
                    "id": local_card["id"],
                    "tmdb_id": local_card.get("tmdb_id"),
                    "title": local_card["title"],
                    "poster_url": None,
                    "summary": local_card.get("description") or "",
                    "owned": _in_library(local_card),
                    "year": local_card.get("year"),
                    "format": (
                        format_labels.get(
                            local_card.get("format"), local_card.get("format") or "Anime"
                        )
                        if kind == "anime"
                        else ("Movie" if kind == "movie" else "TV show")
                    ),
                    "episodes": local_card.get("episode_total"),
                    "genres": local_card.get("genres") or [],
                    "watch_status": (
                        local_card.get("watch_status")
                        if local_card.get("watch_status") not in {None, "unknown", "unwatched"}
                        else None
                    ),
                }
            elif _in_library(local_card):
                cards[title_id]["owned"] = True
        if cards:
            ranked = sorted(
                cards.items(),
                key=lambda item: (
                    -match_rank(
                        max(
                            local_scores.get(item[0], 0.0),
                            score_title_match(
                                query, [item[1]["title"], *item[1].get("aliases", ())]
                            ),
                            # A synonym never counts as the exact title, as on the web.
                            min(
                                score_title_match(query, item[1].get("synonyms", ())),
                                STARTS_WITH_MATCH,
                            ),
                        )
                    ),
                    0 if item[1].get("owned") else 1,
                ),
            )
            found = [item[1] for item in ranked]
            rows.append(hub._shelf(key, _SEARCH_HEADINGS[key], found, limit=per_category))
    movie_candidates = {
        str(card["id"]) for row in rows if row["key"] == "movies" for card in row["cards"]
    }
    movie_library = (
        await _movie_library(db, scope, candidates=movie_candidates) if movie_candidates else {}
    )
    rows = _project_shelves(
        db, scope, rows, publication=_publication_reader(db), movie_library=movie_library
    )
    return {
        "category": category,
        "rows": rows,
        "requests": [
            card["request"]
            for row in rows
            for card in row["cards"]
            if card["request"] and _active_request(card["request"])
        ],
        "history_unavailable": False,
        "warnings": warnings,
    }


def save_radarr_request(db, user_id, imdb_id, *, tmdb_id=None, radarr_movie=None) -> None:
    """Keep the request Radarr accepted. Movies keep theirs in movie_requests."""
    now = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    if movies_store.get_movie(db, user_id, imdb_id) is None:
        found = radarr_movie if isinstance(radarr_movie, dict) else {}
        year = found.get("year")
        movies_store.upsert_movie(
            db,
            user_id,
            {
                "imdb_id": imdb_id,
                "tmdb_id": tmdb_id,
                "title": str(found.get("title") or imdb_id)[:300],
                "year": year if isinstance(year, int) and 1870 <= year <= 2200 else None,
            },
            now=now,
            identity_verified=False,
        )
    movies_store.ensure_request(db, user_id, imdb_id, now=now, edition=None)
    movies_store.update_request(
        db,
        user_id,
        imdb_id,
        now=now,
        state="requested",
        code="requested",
        detail=RADARR_SENT,
        retry_after=None,
        retry_at=None,
    )


def save_arr_request(db, user_id, kind, key, *, title) -> None:
    """Keep the request that Radarr or Sonarr accepted for a title from its Package Receipt."""
    if kind == "movie":
        save_radarr_request(db, user_id, key, radarr_movie={"title": title})
        return
    db.execute(
        """INSERT INTO for_you_requests (user_id,kind,title_id,title) VALUES (?,'tv',?,?)
           ON CONFLICT(user_id,kind,title_id) DO NOTHING""",
        (user_id, int(key), title.strip()[:300]),
    )
    db.commit()


async def _submit_movie(db, scope, title_id):
    _require_visible(db, scope, "movie", title_id)
    movie = movies_store.get_movie(db, scope.viewer_id, title_id)
    if movie is None or not movie["identity_verified"]:
        raise ForYouError(
            "Find this movie in Search or Movies for You to verify its identity.", 404
        )
    conns = movie_connections(db, scope.viewer_id)
    if not conns.enabled:
        if radarr := connections.radarr_client_for_user(db, scope.viewer_id):
            try:
                await radarr.request_movie(title_id, tmdb_id=movie["tmdb_id"])
            except (ArrError, httpx.HTTPError, OSError, TimeoutError) as exc:
                raise ForYouError(f"Radarr request failed: {exc}") from None
            save_radarr_request(db, scope.viewer_id, title_id, tmdb_id=movie["tmdb_id"])
            return
        if conns.tmdb_enabled:
            raise ForYouError(
                "Movie search is working, but no movie download service is connected yet. "
                "Connect Radarr (local storage) or Riven + Seerr + Plex in Settings > Connections."
            )
    service = MovieService(db, conns)
    await service.request(
        scope.viewer_id,
        imdb_id=title_id,
        tmdb_id=movie["tmdb_id"],
        _authorize_submission=lambda: _require_visible(db, scope, "movie", title_id),
    )


async def _resolve_anime(title_id):
    try:
        async with asyncio.timeout(8):
            target = await run_in_threadpool(resolve_direct_request, title_id, season="")
    except (ValueError, KeyError, TypeError, httpx.HTTPError, TimeoutError):
        raise ForYouError("AniList could not verify this title. Try again shortly.", 503) from None
    if str(target.anilist_id) != title_id or not target.title.strip():
        raise ForYouError("AniList returned a different title identity.")
    return target


def _enroll_anime(db, user_id, target):
    planning = db.execute(
        "SELECT id FROM anilist_plannings WHERE user_id=? AND anilist_id=? ORDER BY id LIMIT 1",
        (user_id, target.anilist_id),
    ).fetchone()
    planning_id = (
        planning["id"]
        if planning
        else db.execute(
            "INSERT INTO anilist_plannings (user_id,anilist_id,title,status) VALUES(?,?,?,'PLANNING')",
            (user_id, target.anilist_id, target.title),
        ).lastrowid
    )
    monitor_id = upsert_monitor(
        db,
        user_id=user_id,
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
    db.execute(
        "INSERT OR IGNORE INTO legacy_language_monitors (monitor_id) VALUES (?)",
        (monitor_id,),
    )


def _stop_anime(db, monitor_id: int, now: str) -> None:
    """Keep an anime from being fetched again until somebody asks for it."""
    db.execute(
        """INSERT INTO anime_request_stops (monitor_id, stopped_at) VALUES (?, ?)
           ON CONFLICT (monitor_id) DO UPDATE SET stopped_at = excluded.stopped_at""",
        (monitor_id, now),
    )
    db.execute(
        """UPDATE media_monitors SET active = 0, next_check_at = NULL,
           last_result = 'USER_REQUEST_REMOVED' WHERE id = ?""",
        (monitor_id,),
    )


_NOT_AGAIN = {
    "removing": "The files of this title are still being deleted. Try again in a few minutes.",
    "failed": "Some files of this title are still being deleted. Try again in a few minutes.",
}


async def _submit_as_anime(db, scope, metadata):
    """Request a show of the TV catalog as anime, every season. None: AniList has no such show."""
    try:
        seasons = await anime_shows.seasons(metadata)
    except anime_shows.AniListUnavailable:
        raise ForYouError(
            "This show is an anime, and AniList did not answer. Try again shortly.", 503
        ) from None
    added, refusal = [], None
    for anilist_id in seasons:
        try:
            added.append(await submit_request(db, scope.viewer_id, "anime", anilist_id))
        except ForYouError as error:
            refusal = refusal or error
    if refusal is not None:
        if not added:
            raise refusal
        raise ForYouError(
            f"This show is an anime. {len(added)} of its {len(seasons)} seasons were added to "
            f"Anime. {refusal.detail}",
            refusal.status,
        )
    return added[0] if added else None


async def _submit_local(db, scope, kind, title_id, metadata=None):
    user_id = scope.viewer_id
    if kind == "anime":
        target = await _resolve_anime(title_id)
        title, season = target.title, target.season_number or 0
    else:
        service = TVService(db, movie_connections(db, user_id))
        title, season = metadata["title"], 0
    again = False  # asked for once more after it was taken away
    with households._transaction(db):
        _require_visible(db, scope, kind, title_id, season=season)
        if kind == "anime":
            monitor = db.execute(
                "SELECT id FROM media_monitors WHERE user_id=? AND anilist_id=?",
                (user_id, title_id),
            ).fetchone()
            if monitor:
                again = _monitor_withdrawn(db, monitor["id"])
                server_files.resume_anime(db, monitor["id"])
                if (left := _anime_withdrawal(db, monitor["id"])) is not None:
                    raise ForYouError(_NOT_AGAIN.get(left["state"], left["detail"]))
        inserted = db.execute(
            """INSERT INTO for_you_requests (user_id,kind,title_id,title) VALUES (?,?,?,?)
               ON CONFLICT(user_id,kind,title_id) DO NOTHING""",
            (user_id, kind, title_id, title.strip()[:300]),
        )
        local_route = bool(getattr(playback_providers.select(db, user_id), "local_route", False))
        if inserted.rowcount and kind == "tv" and (local_route or tv_provider_requests.enabled()):
            service._save(user_id, metadata, commit=False)
        if (inserted.rowcount or again) and kind == "anime":
            try:
                _enroll_anime(db, user_id, target)
            except ValueError:
                raise ForYouError("AniList returned unsupported title metadata.", 422) from None


async def submit_request(db, user_id, kind, title_id):
    """Explicit intake. One open request per owner-scoped identity; a repeat returns it.

    An anime that was found among the TV shows is requested as anime, so the answer can be
    about another kind than ``kind``.
    """
    title_id = _identity(kind, title_id)
    scope = _scope(db, user_id)
    metadata = None
    previous = _request_status(db, scope, kind, title_id)
    if kind != "anime":  # an added anime waits in Omakase's own queue
        if not previous:
            require_readable_connections(db, user_id)
        if kind == "tv" and (not previous or previous["removed"]):
            _require_visible(db, scope, kind, title_id)
            service = TVService(db, movie_connections(db, user_id))
            try:
                metadata = await service._metadata_tv(int(title_id))
            except (MovieError, TVError) as error:
                raise ForYouError(error.detail) from None
            if metadata.get("anime") and not connections.only_shows_are_fetched(db, user_id):
                if anime := await _submit_as_anime(db, scope, metadata):
                    return anime
        server_files.keep_files(db, title_id, kind)  # asked for again: nothing left to delete
        db.commit()
    if previous and not previous["removed"]:
        return previous
    try:
        if kind == "movie":
            await _submit_movie(db, scope, title_id)
        else:
            await _submit_local(db, scope, kind, title_id, metadata)
        local_route = bool(getattr(playback_providers.select(db, user_id), "local_route", False))
        if kind == "tv" and (local_route or tv_provider_requests.enabled()):
            if local_route and (sonarr := connections.sonarr_client_for_user(db, user_id)):
                try:
                    await sonarr.request_series(int(title_id), search=True)
                except (ArrError, httpx.HTTPError, OSError, TimeoutError):
                    pass
            service = TVService(db, movie_connections(db, user_id))
            try:
                await tv_provider_requests.refresh(
                    db,
                    user_id,
                    int(title_id),
                    service,
                    submit=True,
                    cloud_library=_CLOUD_LIBRARY,
                )
            except MovieError:
                # The local request was committed, so review or send it from Requests.
                pass
    except households.HouseholdError as error:
        raise ForYouError(str(error), error.status) from None
    except (MovieError, TVError) as error:
        raise ForYouError(error.detail) from None
    return _request_status(db, scope, kind, title_id)


async def _fallback_movie_search(
    db, user_id, title_id, status, provider_code, *, cloud, request_row=None, service=None
):
    if status is None:
        return
    effective_row = (
        {**dict(request_row), "code": provider_code}
        if request_row is not None and provider_code
        else request_row
    )
    stale_eligible = effective_row is not None and movie_fallback.is_fallback_eligible(
        effective_row
    )
    if not status["resolved"] and (provider_code in _FALLBACK_AFTER_RIVEN or stale_eligible):
        from omakase.plus.acquisition_policy import load_user_acquisition_policy

        metadata = movies_store.get_movie(db, user_id, title_id) or {}
        original_title = metadata.get("original_title")
        if (
            original_title is None
            and metadata.get("tmdb_id")
            and service is not None
            and callable(getattr(service, "_metadata", None))
        ):
            try:
                fresh = await service._metadata(int(metadata["tmdb_id"]), imdb_id=title_id)
                movies_store.upsert_movie(
                    db, user_id, fresh, now=status["last_confirmed_at"] or request_row["created_at"]
                )
                original_title = fresh.get("original_title")
            except (MovieError, httpx.HTTPError, TimeoutError, ValueError):
                pass
        alternate = (
            (original_title,)
            if isinstance(original_title, str)
            and original_title.strip()
            and request_candidates.normalize(original_title)
            != request_candidates.normalize(status["title"])
            else ()
        )
        policy = load_user_acquisition_policy(db, user_id)
        on_matches = None
        if (
            cloud
            and (
                provider_code in movie_fallback.TERMINAL_RIVEN_CODES
                or (
                    effective_row is not None and movie_fallback.is_fallback_eligible(effective_row)
                )
            )
            and request_candidates.acquire_enabled()
            and await movie_fallback.advance(db, user_id, title_id) is None
        ):

            async def on_matches(eligible):
                await movie_fallback.advance(db, user_id, title_id, eligible)

        await request_candidates.refresh(
            db,
            user_id,
            "movie",
            title_id,
            request_candidates.JudgeRequest(
                title=status["title"],
                year=status.get("release_year"),
                alternate_titles=alternate,
                allowed_resolutions=policy.allowed_resolutions,
                minimum_seeders=policy.minimum_seeders,
                maximum_bytes=policy.max_release_size_bytes,
                tiered_fallback=True,
            ),
            on_matches=on_matches,
        )
    local_mode = bool(getattr(playback_providers.select(db, user_id), "local_route", False))
    request_candidates.attach_search_summaries(db, user_id, [status])
    movie_fallback.attach_summaries(db, user_id, [status])
    status_model.decorate_display(status, local_mode=local_mode)


async def refresh_request(db, user_id, kind, title_id):
    """Check provider and library state, then record fallback search evidence when needed."""
    title_id = _identity(kind, title_id)
    if kind != "anime":
        require_readable_connections(db, user_id)
    scope = _scope(db, user_id)
    selection = playback_providers.select(db, user_id)
    local_route = bool(getattr(selection, "local_route", False))
    cloud = kind == "movie" and bool(getattr(selection, "cloud_route", False))
    library = (
        await _movie_library(db, scope, candidates=[title_id])
        if (cloud or (kind == "movie" and local_route))
        else None
    )
    status = _request_status(db, scope, kind, title_id, movie_library=library)
    if status is None:
        raise ForYouError("Request not found.", 404)
    if kind == "tv" and status["can_check"]:
        _require_visible(db, scope, kind, title_id)
        service = TVService(db, movie_connections(db, user_id))
        try:
            refreshed = await tv_provider_requests.refresh(
                db, user_id, int(title_id), service, cloud_library=_CLOUD_LIBRARY
            )
            provider = tv_provider_requests.read(db, user_id, int(title_id))
            if refreshed and provider and not local_route:
                await tv_provider_requests.search_missing_episode(
                    db,
                    user_id,
                    int(title_id),
                    service,
                    provider["snapshot"],
                )
        except (MovieError, TVError) as error:
            message = (
                "Local storage could not be checked. Try again shortly."
                if local_route
                else "Riven could not be checked. Try again shortly."
            )
            raise ForYouError(message, 503) from error
        refreshed_model = _request_status(db, scope, kind, title_id)
        if refreshed_model is not None:
            status_model.decorate_display(refreshed_model, local_mode=local_route)
        return refreshed_model
    if kind == "movie" and status["can_check"]:
        _require_visible(db, scope, kind, title_id)
        if local_route:
            local_library.invalidate_cache()
            library = await _movie_library(db, scope, candidates=[title_id])
            refreshed_model = _request_status(db, scope, kind, title_id, movie_library=library)
            if refreshed_model is not None:
                movie_fallback.attach_summaries(db, user_id, [refreshed_model])
                status_model.decorate_display(refreshed_model, local_mode=True)
            return refreshed_model
        row = movies_store.get_request(db, scope.viewer_id, title_id)
        service = MovieService(db, movie_connections(db, user_id))
        try:
            card = await service.refresh(user_id, title_id)
            if card["code"] == "verifying" and not cloud:
                await service.verify(user_id, title_id)
        except MovieError as error:
            raise ForYouError(error.detail) from None
        check = card.get("request_check") or {}
        if check.get("performed") and check.get("attempted_at"):
            _record_movie_observation(
                user_id, title_id, row, card.get("code"), check.get("attempted_at")
            )
        status = _request_status(db, scope, kind, title_id, movie_library=library)
        updated_row = movies_store.get_request(db, scope.viewer_id, title_id) or row
        await _fallback_movie_search(
            db,
            user_id,
            title_id,
            status,
            card.get("code"),
            cloud=cloud,
            request_row=updated_row,
            service=service,
        )
        return status
    return status


async def retry_request(db, user_id, kind, title_id):
    """Explicit retry that cannot create a second request for one identity.

    The request row is unique per owner-scoped identity and a retry only rechecks
    the existing request (``MovieService.refresh`` reads provider state and never
    submits). A repeated retry therefore returns the same existing request.
    """
    title_id = _identity(kind, title_id)
    if kind != "anime":
        require_readable_connections(db, user_id)
    scope = _scope(db, user_id)
    selection = playback_providers.select(db, user_id)
    local_route = bool(getattr(selection, "local_route", False))
    cloud = kind == "movie" and bool(getattr(selection, "cloud_route", False))
    library = (
        await _movie_library(db, scope, candidates=[title_id])
        if (cloud or (kind == "movie" and local_route))
        else None
    )
    status = _request_status(db, scope, kind, title_id, movie_library=library)
    if status is None:
        raise ForYouError("Request not found.", 404)
    if not status["can_retry"]:
        return status
    if kind != "anime":
        server_files.keep_files(db, title_id, kind)  # it is wanted, so nothing is left to delete
        db.commit()
    if kind == "tv":
        _require_visible(db, scope, kind, title_id)
        if local_route and (sonarr := connections.sonarr_client_for_user(db, user_id)):
            try:
                await sonarr.request_series(int(title_id), search=True)
            except (ArrError, httpx.HTTPError, OSError, TimeoutError):
                pass
        service = TVService(db, movie_connections(db, user_id))
        try:
            await tv_provider_requests.refresh(
                db, user_id, int(title_id), service, submit=True, cloud_library=_CLOUD_LIBRARY
            )
        except (MovieError, TVError):
            message = (
                "Local storage could not be checked. Try again shortly."
                if local_route
                else "Riven could not be reached. Try again shortly."
            )
            raise ForYouError(message, 503) from None
        refreshed = _request_status(db, scope, kind, title_id)
        if refreshed is not None:
            status_model.decorate_display(refreshed, local_mode=local_route)
        return refreshed
    if kind != "movie":
        return status
    if local_route:
        if radarr := connections.radarr_client_for_user(db, user_id):
            movie_row = movies_store.get_movie(db, scope.viewer_id, title_id) or {}
            tmdb_id = movie_row.get("tmdb_id")
            try:
                await radarr.request_movie(
                    title_id,
                    tmdb_id=int(tmdb_id) if tmdb_id else None,
                    search=True,
                )
            except (ArrError, httpx.HTTPError, OSError, TimeoutError) as error:
                raise ForYouError(str(error) or "Radarr search failed.", 503) from None
            db.execute(
                "DELETE FROM movie_fallback_transfers WHERE user_id=? AND imdb_id=?",
                (scope.viewer_id, title_id),
            )
            db.commit()
        local_library.invalidate_cache()
        library = await _movie_library(db, scope, candidates=[title_id])
        refreshed = _request_status(db, scope, kind, title_id, movie_library=library)
        if refreshed is not None:
            movie_fallback.attach_summaries(db, user_id, [refreshed])
            status_model.decorate_display(refreshed, local_mode=True)
        return refreshed
    row = movies_store.get_request(db, scope.viewer_id, title_id)
    service = MovieService(db, movie_connections(db, user_id))
    try:
        card = await service.refresh(user_id, title_id)
        if card["code"] == "verifying" and not cloud:
            await service.verify(user_id, title_id)
    except MovieError:
        return _request_status(db, scope, kind, title_id, movie_library=library)
    check = card.get("request_check") or {}
    if check.get("performed") and check.get("attempted_at"):
        _record_movie_observation(
            user_id, title_id, row, card.get("code"), check.get("attempted_at")
        )
    status = _request_status(db, scope, kind, title_id, movie_library=library)
    await _fallback_movie_search(db, user_id, title_id, status, card.get("code"), cloud=cloud)
    return status


def _title_year_and_twin(db, user_id, kind, key, title) -> tuple[int | None, bool]:
    """This title's year, and whether another title somebody keeps has the same name.

    Every kind counts, because one download folder can hold all of them.
    """
    if kind == "movie":
        row = db.execute(
            "SELECT year FROM movie_catalog WHERE user_id=? AND imdb_id=?", (user_id, key)
        ).fetchone()
    else:
        row = db.execute(
            "SELECT json_extract(metadata_json, '$.year') FROM tv_catalog "
            "WHERE user_id=? AND tmdb_id=?",
            (user_id, key),
        ).fetchone()
    names = title_matching.title_names(title)
    others = [
        theirs
        for theirs_kind, rivals in (
            ("movie", title_matching.movie_rivals(db)),
            ("tv", title_matching.tv_rivals(db)),
        )
        for other, theirs, _ in rivals
        if (theirs_kind, other) != (kind, key)
    ]
    for anime in title_matching.anime_rivals(db):
        # "Show Season 2" downloads under the name "Show" too.
        others.append(anime.names | ({anime.season[0]} if anime.season else set()))
    return (
        title_matching.whole_year(row[0]) if row else None,
        any(theirs & names for theirs in others),
    )


def _other_titles_downloads(db, kind, key) -> set[str]:
    """Hashes recorded as the download of anything but this movie or show."""
    rows = db.execute(
        """SELECT torrent_hash FROM media_assets
           UNION SELECT torrent_hash FROM download_attempts
           UNION SELECT torrent_hash FROM movie_fallback_transfers WHERE imdb_id IS NOT ?
           UNION SELECT torrent_hash FROM tv_fallback_transfers WHERE title_id IS NOT ?
           UNION SELECT torrent_hash FROM tv_season_pack_transfers WHERE title_id IS NOT ?
           UNION SELECT s.btih FROM package_receipt_sources s
                 JOIN package_receipts p ON p.id = s.receipt_id
                 WHERE NOT (p.domain = ? AND p.canonical_id = ?)""",
        (
            key if kind == "movie" else "",
            key if kind == "tv" else 0,
            key if kind == "tv" else 0,
            kind,
            str(key),
        ),
    )
    return {found.lower() for row in rows if (found := normalize_btih(row[0]))}


def _torrent_matches_title(
    torrent_name: str,
    title: str,
    kind: str,
    *,
    year: int | None = None,
    shared_name: bool = False,
) -> bool:
    """Is this download the title's? ``shared_name`` asks for a matching year in the name."""
    clean_name = re.sub(r"[^\w]+", " ", str(torrent_name or "")).strip().casefold()
    clean_title = re.sub(r"[^\w]+", " ", str(title or "")).strip().casefold()
    if not clean_name or not clean_title:
        return False
    if clean_name == clean_title:
        return not shared_name
    dated = re.match(rf"^{re.escape(clean_title)}\s+(\d{{4}})(?:\s|$)", clean_name)
    found = int(dated[1]) if dated else None
    if found and year and abs(found - year) > (1 if kind == "tv" else 0):
        return False
    if shared_name and (found is None or found != year):
        return False
    if kind == "tv":
        pattern = (
            rf"^{re.escape(clean_title)}"
            rf"(?:\s+(?:s\d{{1,2}}(?:e\d{{1,3}}(?:e\d{{1,3}})?)?|\d{{1,2}}x\d+|season|complete|series|\d{{4}}))(?:\s|$)"
        )
    else:
        pattern = (
            rf"^{re.escape(clean_title)}"
            rf"(?:\s+(?:\d{{4}}|1080p|2160p|720p|480p|web|bluray|remux|bdrip|dvdrip))(?:\s|$)"
        )
    return bool(re.match(pattern, clean_name))


def already_removed(count: int) -> str:
    """What to add to a refusal when qBittorrent had deleted downloads before it."""
    if not count:
        return ""
    plural = "" if count == 1 else "s"
    return f" Already deleted from qBittorrent, with files: {count} download{plural}."


def _silent(removed: int = 0) -> DeletionRefused:
    return DeletionRefused(
        SERVICE_SILENT + already_removed(removed), "silent", 503, removed=removed
    )


def _refuse_unless_deletable(
    db, user_id, domain, canonical_id, files, unclear, removed: int = 0
) -> None:
    reason = server_files.refusal(
        db, user_id, domain=domain, canonical_id=canonical_id, files=files, unclear=unclear
    )
    if reason:
        raise DeletionRefused(
            reason + already_removed(removed),
            "busy" if reason == server_files.IN_USE else "unclear",
            removed=removed,
        )


async def delete_arr_and_qb_torrents(
    db,
    user_id: int,
    *,
    kind: str,
    title: str = "",
    tmdb_id: int | None = None,
    imdb_id: str | None = None,
    sonarr=None,
    radarr=None,
    still_free: Callable[[int], None] = lambda _: None,
) -> int:
    """Remove matching active queue torrents and orphaned Arr-category torrents in qBittorrent.

    ``still_free`` is called with the number removed so far, right before each removal.
    """
    hashes: set[str] = set()
    resolved_title = str(title or "").strip()

    if (
        kind == "tv"
        and sonarr is not None
        and tmdb_id is not None
        and callable(getattr(sonarr, "_request", None))
    ):
        try:
            series_list = await sonarr._request("GET", "/api/v3/series")
        except (ArrError, httpx.HTTPError, OSError, TimeoutError):
            raise _silent() from None
        series_ids: set[int] = set()
        for item in series_list if isinstance(series_list, list) else ():
            if isinstance(item, dict) and item.get("tmdbId") == tmdb_id:
                if item.get("id") is not None:
                    series_ids.add(int(item["id"]))
                if not resolved_title and isinstance(item.get("title"), str):
                    resolved_title = item["title"].strip()
        if series_ids and callable(getattr(sonarr, "queue", None)):
            try:
                queue_rows = await sonarr.queue(page_size=100, include_details=True)
            except (ArrError, httpx.HTTPError, OSError, TimeoutError):
                raise _silent() from None
            for row in queue_rows:
                if (
                    isinstance(row, dict)
                    and (row.get("series") or {}).get("id") in series_ids
                    and str(row.get("downloadId") or "").strip()
                ):
                    hashes.add(str(row["downloadId"]).strip().lower())
    elif (
        kind == "movie"
        and radarr is not None
        and imdb_id
        and callable(getattr(radarr, "_request", None))
    ):
        try:
            movies_list = await radarr._request("GET", "/api/v3/movie")
        except (ArrError, httpx.HTTPError, OSError, TimeoutError):
            raise _silent() from None
        movie_ids: set[int] = set()
        for item in movies_list if isinstance(movies_list, list) else ():
            if isinstance(item, dict) and str(item.get("imdbId") or "").strip() == imdb_id:
                if item.get("id") is not None:
                    movie_ids.add(int(item["id"]))
                if not resolved_title and isinstance(item.get("title"), str):
                    resolved_title = item["title"].strip()
        if movie_ids and callable(getattr(radarr, "queue", None)):
            try:
                queue_rows = await radarr.queue(page_size=100, include_details=True)
            except (ArrError, httpx.HTTPError, OSError, TimeoutError):
                raise _silent() from None
            for row in queue_rows:
                if (
                    isinstance(row, dict)
                    and (row.get("movie") or {}).get("id") in movie_ids
                    and str(row.get("downloadId") or "").strip()
                ):
                    hashes.add(str(row["downloadId"]).strip().lower())

    qb = connections.qbittorrent_provider_for_user(
        db, user_id, allow_delete=True, delete_files=True
    )
    if qb is None:
        return 0
    try:
        base_cats = {"sonarr", "tv-sonarr"} if kind == "tv" else {"radarr", "movies-radarr"}
        if getattr(qb, "category", None):
            base_cats.add(str(qb.category).strip().lower())
        if resolved_title and callable(getattr(qb, "list_category_rows", None)):
            try:
                cat_rows = await qb.list_category_rows(base_cats)
            except (QBittorrentError, httpx.HTTPError, OSError, TimeoutError):
                raise _silent() from None
            year, shared_name = _title_year_and_twin(
                db, user_id, kind, imdb_id if kind == "movie" else tmdb_id, resolved_title
            )
            for row in cat_rows:
                row_hash = str(row.get("hash") or "").strip().lower()
                row_name = str(row.get("name") or "")
                if row_hash and _torrent_matches_title(
                    row_name, resolved_title, kind, year=year, shared_name=shared_name
                ):
                    hashes.add(row_hash)
        hashes -= _other_titles_downloads(db, kind, imdb_id if kind == "movie" else tmdb_id)
        if not hashes:
            return 0
        if callable(getattr(qb, "delete_category_items", None)):
            still_free(0)
            try:
                return await qb.delete_category_items(
                    hashes, allowed_categories=base_cats, delete_files=True
                )
            except (QBittorrentError, httpx.HTTPError, OSError, TimeoutError):
                raise _silent() from None
        removed = 0
        for torrent_hash in hashes:
            still_free(removed)
            try:
                if await qb.delete_item(torrent_hash, delete_files=True):
                    removed += 1
            except (QBittorrentError, httpx.HTTPError, OSError, TimeoutError):
                raise _silent(removed) from None
        return removed
    finally:
        await qb.close()


def _refuse_if_kept(
    db, user_id, kind, key, files, still_due, removed: int, message: str = server_files.KEPT
) -> None:
    """Stop when the title was kept or asked for again since this deletion started."""
    if (files and server_files.was_kept(db, user_id, kind, key)) or not still_due():
        raise DeletionRefused(message + already_removed(removed), "kept", removed=removed)


async def remove_through_services(
    db, user_id, kind, key, *, title, files, arr, still_due: Callable[[], bool] | None = None
) -> tuple[int, bool]:
    """Have qBittorrent and Radarr or Sonarr delete their copies of a movie or show.

    The caller has recorded ``files`` first. If this stops partway they stay, and the
    refusal says what was already removed. Returns the number of downloads removed and
    whether Radarr or Sonarr removed the title.
    """
    due = still_due or (lambda: True)

    def still_free(removed: int) -> None:
        _refuse_if_kept(db, user_id, kind, key, files, due, removed)
        _refuse_unless_deletable(db, user_id, kind, key, files, (), removed)

    ids = {"imdb_id": key, "radarr": arr} if kind == "movie" else {"tmdb_id": key, "sonarr": arr}
    try:
        downloads = await delete_arr_and_qb_torrents(
            db, user_id, kind=kind, title=title, still_free=still_free, **ids
        )
        if arr is None:
            return downloads, False
        still_free(downloads)
        remove = arr.delete_movie_by_imdb if kind == "movie" else arr.delete_series_by_tmdb
        try:
            gone = bool(await remove(key, delete_files=True))
        except (ArrError, httpx.HTTPError, OSError, TimeoutError):
            raise _silent(downloads) from None
        # A request made in the meantime is a new one, and ends nowhere below.
        late = server_files.KEPT_LATE if gone else server_files.KEPT
        _refuse_if_kept(db, user_id, kind, key, files, due, downloads, late)
        return downloads, gone
    except Exception:
        server_files.call_off(db, user_id, kind, key, automatic=still_due is not None)
        db.commit()
        raise


async def _delete_anime_copies(db, user_id, monitors, anilist_id, *, files, now) -> dict[int, int]:
    """Stop an anime, then have qBittorrent and Real-Debrid delete its downloads.

    Returns how many went, by monitor. If a service does not answer before the first one
    went, the anime goes on as before.
    """
    from omakase.plus.title_removal import CopiesRemain, delete_copies

    ids = [int(mon["id"]) for mon in monitors]
    marks = ",".join("?" for _ in ids)
    before = db.execute(
        f"""SELECT id, active, next_check_at, last_result,
                   EXISTS (SELECT 1 FROM anime_request_stops s WHERE s.monitor_id = m.id) AS stopped
            FROM media_monitors m WHERE id IN ({marks})""",
        ids,
    ).fetchall()
    for monitor_id in ids:
        _stop_anime(db, monitor_id, now)
    db.commit()  # nothing is fetched again while its copies go

    def still_free(removed: int) -> None:
        if server_files.may_delete(db, user_id):
            _refuse_unless_deletable(db, user_id, "anime", anilist_id, files, (), removed)

    try:
        return await delete_copies(db, user_id, ids, still_free=still_free)
    except (CopiesRemain, DeletionRefused) as error:
        removed = error.removed
        if not removed:  # nothing happened: go on as before
            for row in before:
                if row["stopped"]:
                    continue
                db.execute("DELETE FROM anime_request_stops WHERE monitor_id = ?", (row["id"],))
                db.execute(
                    """UPDATE media_monitors SET active = ?, next_check_at = ?, last_result = ?
                       WHERE id = ?""",
                    (row["active"], row["next_check_at"], row["last_result"], row["id"]),
                )
            db.commit()
        if isinstance(error, DeletionRefused):
            raise
        raise _silent(removed) from None


def _record_before_delete(db, user_id, domain, key, *, title, year, files, automatic) -> None:
    """Commit a movie's or show's receipt and file list before anything is deleted."""
    if files or local_library.collect_db_torrent_sources(
        db, user_id, domain=domain, canonical_id=str(key)
    ):
        package_receipts.snapshot_before_delete(
            db,
            user_id=user_id,
            domain=domain,
            canonical_id=str(key),
            title=title,
            year=year,
            local_files=files,
            commit=False,
        )
    server_files.record(
        db, user_id=user_id, domain=domain, canonical_id=key, files=files, automatic=automatic
    )
    db.commit()


@dataclass(frozen=True)
class ServerDeletion:
    """What deleting a movie or show from this server did."""

    deleted: int = 0  # library files
    left: int = 0  # library files that are still there
    downloads: int = 0  # in qBittorrent
    arr: bool = False  # Radarr or Sonarr removed the title
    errors: tuple[str, ...] = ()
    unclear: int = 0  # files that stay because nobody can tell whose they are

    @property
    def anything(self) -> bool:
        return bool(self.deleted or self.downloads or self.arr)


async def delete_from_server(
    db,
    user_id,
    kind,
    key,
    *,
    title,
    year,
    still_due: Callable[[], bool] | None = None,
    ask_arr: bool = True,
) -> ServerDeletion:
    """Delete a movie or show from this server: qBittorrent, Radarr or Sonarr, and the library.

    Raises ``DeletionRefused`` before anything is touched when these files may not go now.
    ``still_due`` is given when nobody asked for it by hand, and is asked again right before
    each step. Without ``ask_arr`` Radarr and Sonarr keep what they have.
    """
    from omakase.plus import finished_titles

    find = (
        local_library.local_movie_deletion if kind == "movie" else local_library.local_tv_deletion
    )
    files, unclear = find(db, user_id, key)
    _refuse_unless_deletable(db, user_id, kind, key, files, unclear)
    _record_before_delete(
        db,
        user_id,
        kind,
        key,
        title=title or str(key),
        year=year,
        files=files,
        automatic=still_due is not None,
    )
    connect = (
        connections.radarr_client_for_user
        if kind == "movie"
        else connections.sonarr_client_for_user
    )
    downloads, arr = await remove_through_services(
        db,
        user_id,
        kind,
        key,
        title=title,
        files=files,
        arr=connect(db, user_id) if ask_arr else None,
        still_due=still_due,
    )
    errors: list[str] = []
    left = 0
    if files:
        if still_due is None or still_due():
            _, errors = server_files.finish(db, titles=[(kind, key)])
        left = server_files.still_there(files, errors)
        if left and still_due is not None:  # its next run starts over
            server_files.call_off(db, user_id, kind, key, automatic=True)
            db.commit()
    local_library.invalidate_cache()
    if not left:  # an automatic removal that still waited has nothing left to do
        finished_titles.forget(db, user_id, kind, key)
        db.commit()
    return ServerDeletion(
        deleted=max(0, len(files) - left),
        left=left,
        downloads=downloads,
        arr=arr,
        errors=tuple(dict.fromkeys(errors)),
        unclear=len(unclear),
    )


def end_request(db, user_id, kind, key, *, now: str) -> None:
    """The copies of a movie or show were deleted, so nothing is on the way any more.

    Without this it went back to "On the way", and a show was fetched from Sonarr again.
    """
    if kind == "tv":
        tv_provider_requests.stop(db, user_id, key)
    else:  # so that it is downloaded when somebody asks for it again
        db.execute(
            "DELETE FROM movie_fallback_transfers WHERE user_id = ? AND imdb_id = ?",
            (user_id, key),
        )
    fetch_no_more(db, user_id, kind, key, now=now)


def fetch_no_more(db, user_id, kind, key, *, now: str) -> None:
    """The files on this server were deleted: do not fetch them again. The request stays."""
    if kind == "tv":
        tv_provider_requests.pause(db, user_id, key)
        db.commit()
    elif movies_store.get_request(db, user_id, key):
        movies_store.update_request(
            db,
            user_id,
            key,
            now=now,
            state="unavailable",
            code="copy_removed",
            detail=movies_store.COPY_REMOVED_DETAIL,
        )


async def _transfers_of(db, user_id, kind, key) -> tuple[object | None, list[str]]:
    """The downloads Omakase itself added at Real-Debrid for one movie or show.

    Copies the person already had are not among them. Raises when Real-Debrid is silent,
    so that nothing has been deleted yet.
    """
    tables = (
        (("movie_fallback_transfers", "imdb_id"),)
        if kind == "movie"
        else (("tv_fallback_transfers", "title_id"), ("tv_season_pack_transfers", "title_id"))
    )
    token = account_token(db, user_id)
    if not token:
        return None, []
    binding = account_binding(token)
    ours = "AND found_there = 0" if kind == "movie" else ""
    wanted = {
        row["torrent_id"]: normalize_btih(row["torrent_hash"])
        for table, column in tables
        for row in db.execute(
            f"""SELECT torrent_id, torrent_hash FROM {table}
                WHERE user_id=? AND {column}=? AND account_binding=?
                  AND COALESCE(torrent_id, '') <> '' AND state <> 'existing_copy' {ours}""",
            (user_id, key, binding),
        )
    }
    others = {normalize_btih(value) for value in _other_titles_downloads(db, kind, key)}
    client = RealDebridClient(token)
    found = []
    for torrent_id, digest in wanted.items():
        if not digest or digest in others:
            continue
        try:
            item = await client.get_torrent(torrent_id, require_definite_absence=True)
        except Exception:
            raise _silent() from None
        if (
            item is not None
            and item.id == torrent_id
            and normalize_btih(item.torrent_hash) == digest
        ):
            found.append(torrent_id)
    return client, found


async def _delete_transfers(client, torrent_ids) -> None:
    for torrent_id in torrent_ids:
        try:
            gone = await client.delete_torrent(torrent_id, require_exact_id=True)
        except Exception:
            gone = False
        if not gone:
            raise DeletionRefused(server_files.CLOUD_REFUSED, "silent", 503)


async def delete_request(db, user_id, kind, title_id, *, delete_files: bool = True):
    """Delete an active, partial, or completed request and optionally remove downloaded files.

    Files on this server are only deleted for the server owner. Another account loses
    the request from their own list and is told the files were kept.
    """
    import json

    title_id = _identity(kind, title_id)
    if delete_files:  # all or nothing: no local delete while the download client keeps its copy
        require_readable_connections(db, user_id)
    wants_gone = delete_files
    delete_files = delete_files and server_files.may_delete(db, user_id)
    scope = _scope(db, user_id)
    now_iso = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    removed_files = failed_files = unclear_files = 0
    stopped: list[int] = []

    if kind == "tv":
        tmdb_id = int(title_id)
        imdb_id: str | None = None
        tv_title = ""
        tv_year: int | None = None
        cat_row = db.execute(
            "SELECT metadata_json FROM tv_catalog WHERE user_id=? AND tmdb_id=?",
            (scope.viewer_id, tmdb_id),
        ).fetchone()
        if cat_row and cat_row["metadata_json"]:
            try:
                parsed_meta = json.loads(cat_row["metadata_json"])
                raw_imdb = parsed_meta.get("imdb_id")
                if isinstance(raw_imdb, str) and raw_imdb.strip():
                    imdb_id = raw_imdb.strip()
                raw_title = parsed_meta.get("title")
                if isinstance(raw_title, str) and raw_title.strip():
                    tv_title = raw_title.strip()
                tv_year = title_matching.whole_year(parsed_meta.get("year"))
            except ValueError:
                pass
        if not tv_title:
            req_row = db.execute(
                "SELECT title FROM for_you_requests WHERE user_id=? AND kind='tv' AND title_id=?",
                (scope.viewer_id, str(tmdb_id)),
            ).fetchone()
            if req_row and req_row["title"]:
                tv_title = str(req_row["title"]).strip()
        if wants_gone:
            client, transfers = await _transfers_of(db, user_id, "tv", tmdb_id)
        if delete_files:
            done = await delete_from_server(
                db, user_id, "tv", tmdb_id, title=tv_title, year=tv_year
            )
            removed_files, failed_files, unclear_files = done.deleted, done.left, done.unclear
            canonical_candidates = [str(tmdb_id)] + ([imdb_id] if imdb_id else [])
            placeholders = ",".join("?" for _ in canonical_candidates)
            if not failed_files:
                db.execute(
                    f"UPDATE package_receipts SET status='deleted', "
                    f"deleted_at=COALESCE(deleted_at, ?), updated_at=? "
                    f"WHERE user_id=? AND domain='tv' AND canonical_id IN ({placeholders})",
                    (now_iso, now_iso, scope.viewer_id, *canonical_candidates),
                )
            if done.anything:  # also when Real-Debrid refuses its part below
                fetch_no_more(db, scope.viewer_id, "tv", tmdb_id, now=now_iso)
        if wants_gone:
            await _delete_transfers(client, transfers)
        tv_provider_requests.stop(db, scope.viewer_id, tmdb_id)
        db.execute(
            "DELETE FROM tv_collection_additions WHERE user_id=? AND tmdb_id=?",
            (scope.viewer_id, tmdb_id),
        )
    elif kind == "movie":
        imdb_id = str(title_id)
        movie_row = db.execute(
            "SELECT title, year FROM movie_catalog WHERE user_id=? AND imdb_id=?",
            (scope.viewer_id, imdb_id),
        ).fetchone()
        movie_title = str(movie_row["title"]).strip() if movie_row and movie_row["title"] else ""
        if wants_gone:
            client, transfers = await _transfers_of(db, user_id, "movie", imdb_id)
        if delete_files:
            done = await delete_from_server(
                db,
                user_id,
                "movie",
                imdb_id,
                title=movie_title,
                year=movie_row["year"] if movie_row else None,
            )
            removed_files, failed_files, unclear_files = done.deleted, done.left, done.unclear
            if not failed_files:
                db.execute(
                    "UPDATE package_receipts SET status='deleted', "
                    "deleted_at=COALESCE(deleted_at, ?), updated_at=? "
                    "WHERE user_id=? AND domain='movie' AND canonical_id=?",
                    (now_iso, now_iso, scope.viewer_id, imdb_id),
                )
            if done.anything:  # also when Real-Debrid refuses its part below
                fetch_no_more(db, scope.viewer_id, "movie", imdb_id, now=now_iso)
        if wants_gone:
            await _delete_transfers(client, transfers)
        db.execute(
            "DELETE FROM movie_requests WHERE user_id=? AND imdb_id=?",
            (scope.viewer_id, imdb_id),
        )
        db.execute(
            "DELETE FROM movie_fallback_transfers WHERE user_id=? AND imdb_id=?",
            (scope.viewer_id, imdb_id),
        )
        db.execute(
            "DELETE FROM for_you_requests WHERE user_id=? AND kind='movie' AND title_id=?",
            (scope.viewer_id, imdb_id),
        )
        db.execute(
            "DELETE FROM request_candidates WHERE user_id=? AND kind='movie' AND title_id=?",
            (scope.viewer_id, imdb_id),
        )
    elif kind == "anime":
        anilist_id = int(title_id)
        if wants_gone:
            monitors = db.execute(
                "SELECT id, title, season_number, format FROM media_monitors "
                "WHERE user_id=? AND anilist_id=?",
                (scope.viewer_id, anilist_id),
            ).fetchall()
            found: dict[int, tuple] = {}
            if delete_files:
                unclear: list = []
                for mon in monitors:
                    files, doubtful = local_library.local_anime_deletion(
                        db, scope.viewer_id, mon["id"]
                    )
                    found[mon["id"]] = tuple(files)
                    unclear += doubtful
                _refuse_unless_deletable(
                    db,
                    user_id,
                    "anime",
                    anilist_id,
                    [f for files in found.values() for f in files],
                    unclear,
                )
                unclear_files = len({f.relpath for f in unclear})
            domains = {
                mon["id"]: "anime_movie" if str(mon["format"] or "").upper() == "MOVIE" else "anime"
                for mon in monitors
            }
            for mon in monitors:  # the receipt says how to get everything back
                files = found.get(mon["id"], ())
                if files or local_library.collect_db_torrent_sources(
                    db, scope.viewer_id, domain="anime", canonical_id=str(mon["id"])
                ):
                    package_receipts.snapshot_before_delete(
                        db,
                        user_id=scope.viewer_id,
                        domain=domains[mon["id"]],
                        canonical_id=str(mon["id"]),
                        monitor_id=mon["id"],
                        title=mon["title"],
                        season_number=int(mon["season_number"] or 0),
                        local_files=files,
                        now=now_iso,
                        commit=False,
                    )
            copies = await _delete_anime_copies(
                db,
                user_id,
                monitors,
                anilist_id,
                files=[f for files in found.values() for f in files],
                now=now_iso,
            )
            for mon in monitors:
                domain = domains[mon["id"]]
                if files := found.get(mon["id"]):
                    server_files.record(
                        db,
                        user_id=scope.viewer_id,
                        domain=domain,
                        canonical_id=mon["id"],
                        files=files,
                        requested_at=now_iso,
                    )
                elif copies.get(mon["id"]):
                    package_receipts.mark_deleted(
                        db, scope.viewer_id, domain, [str(mon["id"])], deleted_at=now_iso
                    )
                stopped.append(mon["id"])
        db.execute(
            "DELETE FROM for_you_requests WHERE user_id=? AND kind='anime' AND title_id=?",
            (scope.viewer_id, str(anilist_id)),
        )
        db.execute(
            "DELETE FROM request_candidates WHERE user_id=? AND kind='anime' AND title_id=?",
            (scope.viewer_id, str(anilist_id)),
        )
    else:
        raise ForYouError("Unsupported request kind.", 422)

    db.commit()  # the stop and the list of files are on disk before the first one goes
    if stopped:
        _, errors = server_files.finish(
            db,
            titles=[(domain, key) for key in stopped for domain in ("anime", "anime_movie")],
        )
        asked = [f for files in found.values() for f in files]
        failed_files = server_files.still_there(asked, errors)
        removed_files = max(0, len(asked) - failed_files)
    local_library.invalidate_cache()
    return {
        "deleted": True,
        "kind": kind,
        "title_id": title_id,
        "deleted_files": removed_files,
        "failed_files": failed_files,
        "files_kept": wants_gone and not delete_files,
        "unclear_files": unclear_files,
    }
