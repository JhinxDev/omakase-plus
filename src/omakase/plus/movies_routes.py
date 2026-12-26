"""Private movie pages and bounded explicit actions, separate from anime."""

from __future__ import annotations

import asyncio
import os
from collections import OrderedDict
from math import ceil
from time import monotonic
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from omakase.plus import local_library, server_files, title_reviews
from omakase.plus.artwork_delivery import optimized_artwork, wide_artwork_kind
from omakase.plus.connections import movie_connections
from omakase.plus.debrid_catalog import movie_ids
from omakase.plus.debrid_library import DebridLibraryError, catalog_library
from omakase.plus.deps import get_db
from omakase.plus.master_key import (
    PAUSED_REASON,
    REMOVAL_PAUSED,
    background_paused,
    require_readable_connections,
)
from omakase.plus.middleware import require_user
from omakase.plus.movie_artwork import movie_artwork
from omakase.plus.movie_cleanup import MovieCleanupUnavailable, movie_cleanup_enabled
from omakase.plus.movie_cleanup_confirmation import cleanup_status
from omakase.plus.movie_presentation import present_movie
from omakase.plus.movies import MovieError, MovieService
from omakase.plus.movies_store import get_movie
from omakase.plus.posters import PosterUnavailable
from omakase.plus.providers import playback as playback_providers
from omakase.plus.request_limits import bounded_form_route
from omakase.plus.web_playback_catalog import personal_scope
from omakase.plus.web_playback_navigation import catalog_resume_progress
from omakase.plus.web_playback_source import PlaybackSourceError
from omakase.plus.web_security import csrf_token, require_csrf

# What the Requests page says after a delete that did not remove files.
_REQUEST_MESSAGES = {
    "owner": server_files.NOT_OWNER,
    "busy": server_files.IN_USE,
    "unclear": server_files.UNCLEAR,
    "silent": "Your request was kept because the download service did not answer. Try again.",
    "downloads": (
        "Your request was kept, but qBittorrent had already deleted its downloads for this "
        "title, files included. Try again."
    ),
    "partial": (
        "Request removed. Some files stay on the server because Omakase can't tell that "
        "they belong to this title."
    ),
}


def _private():
    if os.getenv("OMAKASE_PLUS_PRIVATE", "").lower() not in {"1", "true", "yes", "on"}:
        raise HTTPException(404, "Not found")


def create_movies_router(
    templates, context_factory=None, *, service_factory=None, households_enabled=False
):
    from omakase.plus.household_media import read_route_class

    router = APIRouter(
        route_class=read_route_class(
            bounded_form_route(16_384, "Movie form is too large", guard=_private)
        )
    )

    async def cloud_availability(db, user, *, timeout=8):
        if not playback_providers.select(db, user.id).cloud_route:
            return None, False
        try:
            async with asyncio.timeout(timeout):
                return await movie_ids(db, personal_scope(db, user.id), catalog_library), False
        except (DebridLibraryError, PlaybackSourceError, TimeoutError):
            return set(), True

    def local_availability(db, user):
        if not playback_providers.select(db, user.id).local_route:
            return None
        return local_library.local_movie_ids(db, user.id)

    def sources_unreadable(db, user):
        """Whether the services that know this account's copies are saved but unreadable."""
        movies = movie_connections(db, user.id)
        return playback_providers.select(db, user.id).unreadable or (
            movies.unreadable and not movies.enabled
        )

    def service(db, user):
        return (
            service_factory(db, user)
            if service_factory
            else MovieService(db, movie_connections(db, user.id))
        )

    def context(request, user):
        return (
            context_factory(request, user, active_page="movies")
            if context_factory
            else {
                "email": user.email,
                "active_page": "movies",
                "movies_enabled": True,
                "csrf_token": csrf_token(request),
            }
        )

    async def render(
        request,
        user,
        db,
        *,
        q="",
        view="all",
        notice="",
        action_card=None,
        sync_result=None,
        offset=0,
    ):
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.household_views import collection
            from omakase.plus.households import selected_scope

            selected = selected_scope(db, viewer_id=user.id)
            if selected.kind == "household":
                data = collection(db, selected, domain="movie", query=q, offset=offset)
                return templates.TemplateResponse(
                    request,
                    "household_media.html",
                    {
                        **context(request, user),
                        **data,
                        "item": None,
                        "csrf_token": csrf_token(request),
                    },
                    headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
                )
        svc = service(db, user)
        cloud_ids, cloud_error = await cloud_availability(db, user)
        local_ids = local_availability(db, user) if cloud_ids is None else None
        direct_ids = cloud_ids if cloud_ids is not None else local_ids
        unreadable = direct_ids is None and sources_unreadable(db, user)
        if unreadable:  # nobody to ask, so show what is saved instead of an empty library
            direct_ids = set()
        cards, error = [], ""
        collection_view = view in {"all", "watching", "available"}
        try:
            if q and view == "discover":
                cards = await svc.search(user.id, q)
            else:
                source_view = "available" if collection_view and not unreadable else view
                cards = (
                    await svc.list(user.id, view=source_view)
                    if direct_ids is None
                    else await svc.list(user.id, view=source_view, cloud_ids=direct_ids)
                )
                if q:
                    needle = q.strip().casefold()
                    cards = [
                        card
                        for card in cards
                        if needle
                        in f"{card['title']} {card.get('year') or ''} {card['imdb_id']}".casefold()
                    ]
        except MovieError as exc:
            error = exc.detail
        from omakase.plus.movie_history import MovieHistoryService

        history = MovieHistoryService(svc)
        try:
            progress = catalog_resume_progress(
                db, personal_scope(db, user.id), "movie", cloud=direct_ids is not None
            )
        except PlaybackSourceError:
            progress = {}
        for card in cards:
            card["history"] = history.get(user.id, card["imdb_id"]) if card.get("imdb_id") else None
            card["watched_percent"] = (
                100
                if (card["history"] or {}).get("status") == "completed"
                else progress.get(card.get("imdb_id"))
            )
        if collection_view:
            cards = [
                card
                for card in cards
                if (card["history"] or {}).get("status") != "completed"
                and (view != "watching" or (card["history"] or {}).get("status") == "watching")
            ]
        if view == "requests":
            cards = [
                card
                for card in cards
                if (
                    card["imdb_id"] not in direct_ids
                    if direct_ids is not None
                    else not card.get("plex_present")
                )
                and (card["history"] or {}).get("status") != "completed"
            ]
        cards = [
            present_movie(card, cloud_ids=cloud_ids, local_ids=local_ids, unreadable=unreadable)
            for card in cards
        ]
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.household_media import personal_legacy_visible, removed_titles
            from omakase.plus.households import selected_scope

            personal = selected_scope(db, viewer_id=user.id)
            removed = (
                removed_titles(db, personal, domain="movie")
                if unreadable and view not in {"requests", "completed"}
                else ()
            )
            cards = [
                card
                for card in cards
                if card["imdb_id"] not in removed
                and personal_legacy_visible(
                    db, personal, domain="movie", canonical_id=card["imdb_id"]
                )
            ]
        if unreadable and not cards and view in {"all", "available"}:
            error = error or MovieError("connections_unreadable").detail
        from omakase.plus.product_views import saved_media_watchlist

        return templates.TemplateResponse(
            request,
            "movies.html",
            {
                **context(request, user),
                "cards": cards,
                "saved_picks": (
                    saved_media_watchlist(db, user_id=user.id, kind="movie")
                    if view == "all"
                    else []
                ),
                "query": q,
                "view": view,
                "movies_error": error,
                "notice": notice,
                "action_card": action_card,
                "sync_result": sync_result,
                "cloud_playback": cloud_ids is not None,
                "local_playback": local_ids is not None,
                "direct_playback": direct_ids is not None,
                "cloud_error": cloud_error,
                "history_sync": history.sync_status(user.id) if direct_ids is None else None,
            },
            headers={"Cache-Control": "private, no-store"},
        )

    @router.get("/movies", response_class=HTMLResponse)
    async def page(
        request: Request,
        q: str = "",
        offset: int = 0,
        view: str = "all",
        notice: str = "",
        remaining: int | None = None,
        imported: int | None = None,
        skipped: int | None = None,
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        if (
            view
            not in {"all", "requests", "ready", "discover", "available", "watching", "completed"}
            or len(q) > 200
        ):
            raise HTTPException(422, "Invalid movie search")
        if not 0 <= offset <= 10000:
            raise HTTPException(422, "Invalid library page")
        counts = (remaining, imported, skipped)
        if any(value is not None and not 0 <= value <= 1000 for value in counts):
            raise HTTPException(422, "Invalid sync summary")
        sync_result = (
            {"remaining": remaining, "imported": imported, "skipped": skipped}
            if notice == "synced" and all(value is not None for value in counts)
            else None
        )
        return await render(
            request,
            user,
            db,
            q=q,
            offset=offset,
            view="available" if view == "ready" else view,
            notice=notice if notice in {"saved", "synced", "updated", "cleaned"} else "",
            sync_result=sync_result,
        )

    @router.get("/movies/{imdb_id}/artwork")
    async def artwork(
        imdb_id: str,
        variant: str = "poster",
        size: str = "",
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.household_media import matching_item
            from omakase.plus.household_views import detail_url
            from omakase.plus.households import selected_scope

            selected = selected_scope(db, viewer_id=user.id)
            if selected.kind == "household":
                if variant not in {"poster", "backdrop"}:
                    raise HTTPException(422, "Invalid artwork variant")
                item_id = matching_item(db, selected, domain="movie", canonical_id=imdb_id)
                if item_id is not None:
                    return RedirectResponse(
                        detail_url(selected, item_id) + "/artwork?variant=" + variant,
                        status_code=307,
                        headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
                    )
        if variant not in {"poster", "backdrop"}:
            raise HTTPException(422, "Invalid artwork variant")
        movie = get_movie(db, user.id, imdb_id)
        field = "backdrop_url" if variant == "backdrop" else "poster_url"
        if not movie or not movie.get(field):
            raise HTTPException(404, "Artwork unavailable")
        kind_name = wide_artwork_kind(size) if variant == "backdrop" else "poster"
        try:
            payload, kind = await movie_artwork(movie[field])
            payload, kind = await run_in_threadpool(optimized_artwork, payload, kind=kind_name)
        except PosterUnavailable:
            raise HTTPException(404, "Artwork unavailable") from None
        return Response(
            payload,
            media_type=kind,
            headers={
                "Cache-Control": "private, max-age=86400",
                "X-Content-Type-Options": "nosniff",
            },
        )

    def reply(request, result):
        if "application/json" in request.headers.get("accept", ""):
            return JSONResponse(result, headers={"Cache-Control": "private, no-store"})
        imdb_id = result.get("imdb_id") if isinstance(result, dict) else None
        outcome = (
            (result.get("request_check") or {}).get("outcome") if isinstance(result, dict) else None
        )
        notice = (
            f"request_{outcome}"
            if outcome in {"updated", "unchanged", "saved", "failed"}
            else "updated"
        )
        target = (
            f"/plus/movies/{imdb_id}?notice={notice}" if imdb_id else "/plus/movies?notice=updated"
        )
        return RedirectResponse(target, status_code=303)

    @router.get("/movies/{imdb_id}", response_class=HTMLResponse)
    async def detail(
        request: Request,
        imdb_id: str,
        notice: str = "",
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.household_media import matching_item
            from omakase.plus.household_views import detail_url
            from omakase.plus.households import selected_scope

            selected = selected_scope(db, viewer_id=user.id)
            if selected.kind == "household":
                item_id = matching_item(db, selected, domain="movie", canonical_id=imdb_id)
                if item_id is None:
                    from omakase.plus.household_catalog import (
                        actor_catalog_metadata,
                        catalog_connections,
                    )
                    from omakase.plus.household_views import library_name

                    cached = get_movie(db, user.id, imdb_id)
                    if not cached or not cached.get("identity_verified"):
                        catalog_config = catalog_connections(db, selected)
                        reader = (
                            service_factory(db, user)
                            if service_factory
                            else MovieService(db, catalog_config)
                        )
                        await reader.detail(user.id, imdb_id)
                    metadata = actor_catalog_metadata(
                        db, viewer_id=user.id, domain="movie", canonical_id=imdb_id
                    )
                    return templates.TemplateResponse(
                        request,
                        "household_catalog_preview.html",
                        {
                            **context(request, user),
                            "scope": selected,
                            "library_name": library_name(db, selected),
                            "metadata": metadata,
                            "domain": "movie",
                            "canonical_id": imdb_id,
                            "poster_url": f"/plus/movies/{imdb_id}/artwork",
                            "csrf_token": csrf_token(request),
                        },
                        headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
                    )
                return RedirectResponse(
                    detail_url(selected, item_id),
                    status_code=307,
                    headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
                )
        from omakase.plus.for_you import request_status
        from omakase.plus.movie_history import MovieHistoryService
        from omakase.plus.movies import _imdb
        from omakase.plus.web_playback_navigation import enabled as web_player_enabled

        try:
            _imdb(imdb_id)
            svc = service(db, user)
            cloud_ids, cloud_error = await cloud_availability(db, user)
            local_ids = local_availability(db, user) if cloud_ids is None else None
            direct_ids = cloud_ids if cloud_ids is not None else local_ids
            unreadable = direct_ids is None and sources_unreadable(db, user)
            # With nobody to ask, the saved title still opens.
            cards = await svc.list(user.id) if direct_ids is None and not unreadable else []
            card = next((item for item in cards if item["imdb_id"] == imdb_id), None)
            if card is None:
                card = await svc.detail(user.id, imdb_id)
            if card is None:
                raise HTTPException(404, "Movie not found")
            card["history"] = MovieHistoryService(svc).get(user.id, imdb_id)
            if not card.get("trailer") and card.get("tmdb_id") and hasattr(svc, "movie_trailer"):
                trailer = await svc.movie_trailer(user.id, int(card["tmdb_id"]))
                if trailer:
                    card["trailer"] = trailer
            card = present_movie(
                card, cloud_ids=cloud_ids, local_ids=local_ids, unreadable=unreadable
            )
            title_request = request_status(db, user.id, "movie", imdb_id, movie_card=card)
            removal = cleanup_status(db, user.id, imdb_id)
            if removal == "removed" and (
                card.get("plex_present") or card.get("requested") or card.get("request_observation")
            ):
                removal = None
        except MovieError as exc:
            if exc.code == "invalid_input":
                raise HTTPException(422, "Invalid movie identity") from None
            return await render(
                request, user, db, action_card={"title": "Movie unavailable", "detail": exc.detail}
            )
        back_from_discover = request.query_params.get("from") == "discover"
        return templates.TemplateResponse(
            request,
            "movie_detail.html",
            {
                **context(request, user),
                "card": card,
                "back_href": "/plus/discover?kind=movies" if back_from_discover else "/plus/movies",
                "back_label": "For You" if back_from_discover else "Your movies",
                "cloud_playback": cloud_ids is not None,
                "local_playback": local_ids is not None,
                "direct_playback": direct_ids is not None,
                "playback_unreadable": unreadable,
                "cloud_error": cloud_error,
                "title_request": title_request,
                "notice": notice
                if notice
                in {
                    "saved",
                    "updated",
                    "request_updated",
                    "request_unchanged",
                    "request_saved",
                    "request_failed",
                }
                else "",
                "movies_error": "",
                "cleanup_enabled": movie_cleanup_enabled(),
                "cleanup_status": removal,
                "removal_refresh": request.query_params.get("removal_refresh") != "1",
                "watch_in_app": web_player_enabled(),
                "review_comment": title_reviews.read(db, user.id, "movie", imdb_id)
                .get(0, {})
                .get("comment", ""),
            },
            headers={"Cache-Control": "private, no-store"},
        )

    request_reads: OrderedDict[
        tuple[int, str, str, bool],
        tuple[float, object, tuple[tuple[str, str], ...], tuple[bool, bool] | None],
    ] = OrderedDict()
    polling: set[int] = set()
    request_read_after: OrderedDict[int, float] = OrderedDict()

    @router.get("/movies/{imdb_id}/request-status")
    async def request_timeline_status(imdb_id: str, user=Depends(require_user), db=Depends(get_db)):
        from omakase.plus import movie_fallback, request_candidates
        from omakase.plus.for_you import (
            _MOVIE_PROGRESS_LABELS,
            ForYouError,
            _movie_status,
            request_status,
        )

        headers = {"Cache-Control": "private, no-store", "Vary": "Cookie"}
        try:
            if households_enabled() if callable(households_enabled) else households_enabled:
                from omakase.plus.households import selected_scope

                if selected_scope(db, viewer_id=user.id).kind != "personal":
                    raise HTTPException(404, "Request unavailable", headers=headers)
            cloud_playback = playback_providers.select(db, user.id).cloud_route
            movie_card = {"imdb_id": imdb_id, "cloud_match": False} if cloud_playback else None
            status = request_status(db, user.id, "movie", imdb_id, movie_card=movie_card)
        except ForYouError:
            raise HTTPException(404, "Request unavailable", headers=headers) from None
        if status is None:
            raise HTTPException(404, "Request unavailable", headers=headers)

        async def read(operation, *args):
            try:
                async with asyncio.timeout(5):
                    return await operation(*args)
            except (MovieError, TimeoutError):
                return None

        key = (user.id, imdb_id, status["timeline"][0]["occurred_at"], cloud_playback)
        cached = request_reads.get(key)
        now = monotonic()
        if status["can_check"] and (cached is None or cached[0] <= now):
            earliest = request_read_after.get(user.id, 0)
            if user.id in polling or len(polling) >= 4 or earliest > now:
                retry_after = max(5, ceil(earliest - now))
                raise HTTPException(
                    429,
                    "Status check in progress",
                    headers={**headers, "Retry-After": str(retry_after)},
                )
            polling.add(user.id)
            request_read_after[user.id] = now + 15
            request_read_after.move_to_end(user.id)
            if len(request_read_after) > 128:
                request_read_after.popitem(last=False)
            try:
                svc = service(db, user)
                inventory, observation = await asyncio.gather(
                    cloud_availability(db, user, timeout=5)
                    if cloud_playback
                    else read(svc.indexed_requests, user.id, [imdb_id]),
                    read(svc.observe_request, user.id, imdb_id),
                )
            finally:
                polling.discard(user.id)
            observations = dict(cached[2]) if cached else {}
            if observation and observation[0] in _MOVIE_PROGRESS_LABELS:
                observations.setdefault(*observation)
            if cloud_playback:
                cloud_ids, cloud_error = inventory
                library, cloud_match = None, (imdb_id in (cloud_ids or ()), cloud_error)
            else:
                library, cloud_match = (inventory or {}).get(imdb_id), None
            cached = (monotonic() + 50, library, tuple(observations.items()), cloud_match)
            request_reads[key] = cached
            request_reads.move_to_end(key)
            if len(request_reads) > 128:
                request_reads.popitem(last=False)
        availability = None
        if cached and status["can_check"]:
            if movie_card is not None:
                matched, failed = cached[3]
                movie_card["cloud_match"] = matched
                display = present_movie(movie_card, cloud_ids={imdb_id} if matched else set())[
                    "display"
                ]
                availability = {
                    "label": display["status_label"],
                    "detail": (
                        "Could not check the Real-Debrid library right now."
                        if failed
                        else display["summary"]
                    ),
                    "tone": display["status_tone"],
                }
            status = _movie_status(
                db, user.id, imdb_id, cached[1], movie_card=movie_card, observations=cached[2]
            )
        if status is None:
            raise HTTPException(404, "Request unavailable", headers=headers)
        from omakase.plus.web_playback_navigation import enabled as web_player_enabled

        can_play = status["state"] in {"in_library", "ready"} and web_player_enabled()
        request_candidates.attach_search_summaries(db, user.id, [status])
        movie_fallback.attach_summaries(db, user.id, [status])
        from omakase.plus.request_status import decorate_display

        decorate_display(status, waiting=PAUSED_REASON if background_paused(db, user.id) else "")
        return JSONResponse(
            {
                **request_payload(status),
                "label": status["status_label"],
                "availability": availability,
                "play_url": f"/plus/watch/title/movie/{imdb_id}?play=1" if can_play else None,
            },
            headers=headers,
        )

    # The Requests dashboard reads the same shared status model as the movie
    # timeline and the native client. Reads are bounded per viewer; explicit
    # actions stay separate and CSRF-checked.
    request_status_reads: OrderedDict[int, tuple[float, bool, dict]] = OrderedDict()
    request_status_polling: set[int] = set()
    request_status_read_after: OrderedDict[int, float] = OrderedDict()

    def _no_store():
        return {"Cache-Control": "private, no-store", "Vary": "Cookie"}

    def requests_scope(db, user):
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.households import selected_scope

            if selected_scope(db, viewer_id=user.id).kind != "personal":
                raise HTTPException(404, "Requests unavailable", headers=_no_store())

    def request_payload(model):
        payload = {
            key: model[key]
            for key in (
                "identity",
                "kind",
                "media_kind",
                "title_id",
                "title",
                "season",
                "stage",
                "stage_label",
                "stages",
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
                "can_check",
                "can_retry",
                "resolved",
                "removed",
                "candidates_rejected",
                "candidates_considered",
                "detail_href",
                "timeline",
            )
        }
        for field in (
            "fallback_search",
            "fallback_transfer",
            "display_label",
            "display_tone",
            "display_detail",
            "display_subline",
            "progress",
        ):
            if field in model:
                payload[field] = model[field]
        return payload

    def requests_context(request, user):
        base = context(request, user)
        base["active_page"] = "requests"
        return base

    def wants_json(request):
        return "application/json" in request.headers.get("accept", "")

    live_transfer_reads: OrderedDict[int, tuple[float, dict]] = OrderedDict()

    @router.get("/api/transfers/live")
    async def transfers_live(user=Depends(require_user), db=Depends(get_db)):
        """Read-only live download and NAS transfer telemetry."""
        from omakase.plus import transfer_activity

        headers = _no_store()
        requests_scope(db, user)
        now = monotonic()
        cached = live_transfer_reads.get(user.id)
        if cached is not None and cached[0] > now:
            return JSONResponse(cached[1], headers=headers)
        payload = await transfer_activity.collect_live_transfers(db, user.id)
        live_transfer_reads[user.id] = (monotonic() + 3.0, payload)
        live_transfer_reads.move_to_end(user.id)
        if len(live_transfer_reads) > 128:
            live_transfer_reads.popitem(last=False)
        return JSONResponse(payload, headers=headers)

    @router.get("/requests", response_class=HTMLResponse)
    async def requests_page(
        request: Request,
        notice: str = "",
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        from omakase.plus import for_you, transfer_activity

        requests_scope(db, user)
        try:
            page = await for_you.dashboard(db, user.id)
        except for_you.ForYouError:
            raise HTTPException(404, "Requests unavailable", headers=_no_store()) from None
        live_transfers = await transfer_activity.collect_live_transfers(db, user.id)
        selection = playback_providers.select(db, user.id)
        return templates.TemplateResponse(
            request,
            "requests.html",
            {
                **requests_context(request, user),
                "categories": page["categories"],
                "counts": page["counts"],
                "live_transfers": live_transfers,
                "title_norm": transfer_activity.normalize_transfer_title,
                "local_playback": selection.local_route,
                "notice": "kept"
                if notice == "owner"
                else notice
                if notice in {"deleted", "kept", "failed", "checked", "retried"}
                else "",
                "message": _REQUEST_MESSAGES.get(notice, ""),
                "message_tone": "warn",
                "may_delete_files": server_files.may_delete(db, user.id),
                "csrf_token": csrf_token(request),
            },
            headers=_no_store(),
        )

    @router.get("/requests/status")
    async def requests_status(user=Depends(require_user), db=Depends(get_db)):
        """Read-only dashboard projection with the movie timeline backoff."""
        from omakase.plus import for_you

        headers = _no_store()
        requests_scope(db, user)
        now = monotonic()
        cloud_playback = playback_providers.select(db, user.id).cloud_route
        cached = request_status_reads.get(user.id)
        if cached is not None and cached[0] > now and cached[1] == cloud_playback:
            return JSONResponse(cached[2], headers=headers)
        earliest = request_status_read_after.get(user.id, 0.0)
        if user.id in request_status_polling or len(request_status_polling) >= 4 or earliest > now:
            raise HTTPException(
                429,
                "Status check in progress",
                headers={**headers, "Retry-After": str(max(5, ceil(earliest - now)))},
            )
        request_status_polling.add(user.id)
        request_status_read_after[user.id] = now + 15
        request_status_read_after.move_to_end(user.id)
        if len(request_status_read_after) > 128:
            request_status_read_after.popitem(last=False)
        try:
            page = await for_you.dashboard(db, user.id)
        except for_you.ForYouError:
            raise HTTPException(404, "Requests unavailable", headers=headers) from None
        finally:
            request_status_polling.discard(user.id)
        payload = {
            "categories": [
                {
                    "key": category["key"],
                    "title": category["title"],
                    "requests": [request_payload(model) for model in category["requests"]],
                }
                for category in page["categories"]
            ],
            "counts": page["counts"],
        }
        request_status_reads[user.id] = (monotonic() + 50, cloud_playback, payload)
        request_status_reads.move_to_end(user.id)
        if len(request_status_reads) > 128:
            request_status_reads.popitem(last=False)
        return JSONResponse(payload, headers=headers)

    @router.get("/requests/{kind}/{title_id}", response_class=HTMLResponse)
    async def requests_detail(
        request: Request,
        kind: Literal["movie", "anime", "tv"],
        title_id: str,
        checked: int = 0,
        retried: int = 0,
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        from omakase.plus import for_you, request_candidates

        requests_scope(db, user)
        try:
            model = await for_you.request_detail(db, user.id, kind, title_id)
        except for_you.ForYouError as error:
            raise HTTPException(error.status or 404, error.detail, headers=_no_store()) from None
        selection = playback_providers.select(db, user.id)
        return templates.TemplateResponse(
            request,
            "request_detail.html",
            {
                **requests_context(request, user),
                "item": model,
                "request_search": request_candidates.page_block(db, user.id, kind, title_id),
                "local_playback": selection.local_route,
                "may_delete_files": server_files.may_delete(db, user.id),
                "notice": "checked" if checked else ("retried" if retried else ""),
                "csrf_token": csrf_token(request),
            },
            headers=_no_store(),
        )

    @router.post("/requests/{kind}/{title_id}/check")
    async def requests_check(
        request: Request,
        kind: Literal["movie", "anime", "tv"],
        title_id: str,
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        """Check provider and library state and advance authorized fallback for this request."""
        from omakase.plus import for_you

        require_csrf(request, csrf)
        requests_scope(db, user)
        try:
            model = await for_you.refresh_request(db, user.id, kind, title_id)
        except for_you.ForYouError as error:
            if wants_json(request):
                return JSONResponse(
                    {"detail": error.detail}, status_code=error.status, headers=_no_store()
                )
            raise HTTPException(error.status, error.detail, headers=_no_store()) from None
        request_status_reads.pop(user.id, None)
        if wants_json(request):
            return JSONResponse(request_payload(model), headers=_no_store())
        return RedirectResponse(
            f"/plus/requests/{kind}/{title_id}?checked=1", status_code=303, headers=_no_store()
        )

    @router.post("/requests/{kind}/{title_id}/retry")
    async def requests_retry(
        request: Request,
        kind: Literal["movie", "anime", "tv"],
        title_id: str,
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        """Explicit idempotent retry; returns the existing request, never a second one."""
        from omakase.plus import for_you

        require_csrf(request, csrf)
        requests_scope(db, user)
        try:
            model = await for_you.retry_request(db, user.id, kind, title_id)
        except for_you.ForYouError as error:
            if wants_json(request):
                return JSONResponse(
                    {"detail": error.detail}, status_code=error.status, headers=_no_store()
                )
            raise HTTPException(error.status, error.detail, headers=_no_store()) from None
        request_status_reads.pop(user.id, None)
        if wants_json(request):
            return JSONResponse(request_payload(model), headers=_no_store())
        return RedirectResponse(
            f"/plus/requests/{kind}/{title_id}?retried=1", status_code=303, headers=_no_store()
        )

    @router.post("/requests/{kind}/{title_id}/delete")
    async def requests_delete(
        request: Request,
        kind: Literal["movie", "anime", "tv"],
        title_id: str,
        delete_files: str = Form("1"),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        """Delete an incomplete or completed request and optionally remove local files."""
        from omakase.plus import for_you

        require_csrf(request, csrf)
        requests_scope(db, user)
        try:
            result = await for_you.delete_request(
                db, user.id, kind, title_id, delete_files=(delete_files != "0")
            )
        except for_you.ForYouError as error:
            if wants_json(request):
                return JSONResponse(
                    {"detail": error.detail}, status_code=error.status, headers=_no_store()
                )
            if isinstance(error, for_you.DeletionRefused):
                return RedirectResponse(
                    f"/plus/requests?notice={'downloads' if error.removed else error.code}",
                    status_code=303,
                    headers=_no_store(),
                )
            raise HTTPException(error.status, error.detail, headers=_no_store()) from None
        request_status_reads.pop(user.id, None)
        live_transfer_reads.pop(user.id, None)
        if wants_json(request):
            return JSONResponse(result, headers=_no_store())
        if result["files_kept"]:
            notice = "owner"
        elif delete_files == "0":
            notice = "kept"
        elif result["failed_files"]:
            notice = "failed"
        else:
            notice = "partial" if result["unclear_files"] else "deleted"
        return RedirectResponse(
            f"/plus/requests?notice={notice}", status_code=303, headers=_no_store()
        )

    async def action(request, user, db, operation, **kwargs):
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.households import selected_scope

            if selected_scope(db, viewer_id=user.id).kind == "household":
                raise HTTPException(
                    409,
                    "Use the checked shared-library request flow. No operational action was sent.",
                    headers={"Cache-Control": "private, no-store"},
                )
        try:
            return reply(request, await getattr(service(db, user), operation)(user.id, **kwargs))
        except MovieError as exc:
            if "application/json" in request.headers.get("accept", ""):
                return JSONResponse(
                    exc.as_dict(), status_code=409, headers={"Cache-Control": "private, no-store"}
                )
            return await render(
                request, user, db, action_card={"title": "Movie check", "detail": exc.detail}
            )

    @router.post("/movies/request")
    async def request_movie(
        request: Request,
        imdb_id: str = Form(..., max_length=12),
        tmdb_id: int = Form(...),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        from omakase.plus import connections
        from omakase.plus.radarr_sonarr import ArrError

        require_readable_connections(db, user.id)
        if radarr := connections.radarr_client_for_user(db, user.id):
            try:
                accepted = await radarr.request_movie(imdb_id, tmdb_id=tmdb_id)
                from omakase.plus import for_you

                for_you.save_radarr_request(
                    db, user.id, imdb_id, tmdb_id=tmdb_id, radarr_movie=accepted
                )
                return RedirectResponse(
                    f"/plus/movies/{imdb_id}?notice=request_saved", status_code=303
                )
            except (ArrError, ValueError) as exc:
                return await render(
                    request, user, db, action_card={"title": "Radarr request", "detail": str(exc)}
                )
        if not connections.movie_connections(db, user.id).enabled:
            return await render(
                request,
                user,
                db,
                action_card={
                    "title": "Download service not connected",
                    "detail": (
                        "Movie search is working, but no movie download service is connected yet. "
                        "Connect Radarr (local storage) or Riven + Seerr + Plex in Settings > Connections."
                    ),
                },
            )
        return await action(request, user, db, "request", imdb_id=imdb_id, tmdb_id=tmdb_id)

    @router.post("/movies/{imdb_id}/verify")
    async def verify(
        request: Request,
        imdb_id: str,
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        return await action(request, user, db, "verify", imdb_id=imdb_id)

    @router.post("/movies/{imdb_id}/refresh")
    async def refresh(
        request: Request,
        imdb_id: str,
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        require_readable_connections(db, user.id)
        return await action(request, user, db, "refresh", imdb_id=imdb_id)

    def guard_personal_removal(db, user):
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.households import selected_scope

            if selected_scope(db, viewer_id=user.id).kind == "household":
                raise HTTPException(409, "Movie removal is available from your personal library.")

    @router.post("/movies/{imdb_id}/plex-review", response_class=HTMLResponse)
    async def plex_review(
        request: Request,
        imdb_id: str,
        mode: str = Form("lookup"),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        from omakase.plus.movie_cleanup import verify_movie_cleanup_copy
        from omakase.plus.movie_cleanup_confirmation import issue_movie_confirmation
        from omakase.plus.movie_cleanup_worker import verify_manual_cleanup_selection
        from omakase.plus.movie_history import MovieHistoryService
        from omakase.plus.provider_limits import ProviderRateLimit

        removal = mode == "removal"
        if removal:
            guard_personal_removal(db, user)
        svc = service(db, user)
        movie = get_movie(db, user.id, imdb_id)
        history = MovieHistoryService(svc).get(user.id, imdb_id) if movie else None
        if not history or history["status"] != "completed":
            raise HTTPException(404, "Watched movie not found")
        link, result = None, "matched"
        try:
            link = await svc.plex_review(user.id, imdb_id)
        except MovieError as exc:
            result = "absent" if exc.code == "plex_not_found" else "unknown"
        cleanup = confirmation = None
        if link and movie_cleanup_enabled():
            try:
                async with asyncio.timeout(10):
                    proof = await verify_movie_cleanup_copy(svc, user.id, imdb_id)
                    cleanup = "verified" if proof.owned else "protected"
                    if removal and proof.owned:
                        tag, selection = await verify_manual_cleanup_selection(
                            svc, user.id, imdb_id, proof
                        )
                        confirmation = issue_movie_confirmation(
                            db,
                            user_id=user.id,
                            imdb_id=imdb_id,
                            scope=svc._scope,
                            tag=tag,
                            selection_digest=selection,
                        )
            except MovieCleanupUnavailable as exc:
                cleanup = "protected" if str(exc) == "movie_in_shared_library" else "unverified"
            except (MovieError, ProviderRateLimit, TimeoutError):
                cleanup = "unverified"
        payload = {"result": result, "plex_url": link}
        if cleanup:
            payload["cleanup"] = cleanup
        if confirmation:
            payload["confirmation"] = confirmation
        if request.headers.get("accept") == "application/json":
            return JSONResponse(
                payload,
                headers={"Cache-Control": "private, no-store"},
            )
        return templates.TemplateResponse(
            request,
            "movie_plex_review.html",
            {**context(request, user), "movie": movie, "reviewing_removal": removal, **payload},
            headers={"Cache-Control": "private, no-store"},
        )

    @router.get("/movies/{imdb_id}/removal")
    async def removal_status(imdb_id: str, user=Depends(require_user), db=Depends(get_db)):
        guard_personal_removal(db, user)
        if not get_movie(db, user.id, imdb_id):
            raise HTTPException(404, "Movie not found")
        return JSONResponse(
            {"status": cleanup_status(db, user.id, imdb_id) or "idle"},
            headers={"Cache-Control": "private, no-store"},
        )

    @router.post("/movies/{imdb_id}/removal", response_class=HTMLResponse)
    async def remove_copy(
        request: Request,
        imdb_id: str,
        confirmation: str = Form("", max_length=64),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        from omakase.plus.movie_cleanup_confirmation import confirm_movie_cleanup

        require_csrf(request, csrf)
        guard_personal_removal(db, user)
        movie = get_movie(db, user.id, imdb_id)
        if not movie:
            raise HTTPException(404, "Movie not found")
        headers = {"Cache-Control": "private, no-store"}
        json_reply = request.headers.get("accept") == "application/json"
        require_readable_connections(db, user.id)
        try:
            confirm_movie_cleanup(service(db, user), user.id, imdb_id, confirmation)
        except (MovieCleanupUnavailable, MovieError):
            if json_reply:
                return JSONResponse({"result": "review_required"}, status_code=409, headers=headers)
            return templates.TemplateResponse(
                request,
                "movie_plex_review.html",
                {
                    **context(request, user),
                    "movie": movie,
                    "reviewing_removal": True,
                    "result": "review_required",
                },
                status_code=409,
                headers=headers,
            )
        if json_reply:
            return JSONResponse({"result": "queued"}, status_code=202, headers=headers)
        return RedirectResponse(
            f"/plus/movies/{imdb_id}#movie-after-watch", status_code=303, headers=headers
        )

    async def _render_movie_completion_review(
        request: Request,
        user,
        db,
        svc,
        imdb_id: str,
        movie: dict,
        *,
        error: str = "",
        status_code: int = 200,
    ):
        from omakase.plus import package_receipts
        from omakase.plus.media_cleanup_bulk import MediaCleanupBulkError, preview_movie_cleanup
        from omakase.plus.movie_cleanup import verify_movie_cleanup_copy
        from omakase.plus.movie_cleanup_confirmation import issue_movie_confirmation
        from omakase.plus.movie_cleanup_worker import verify_manual_cleanup_selection
        from omakase.plus.movie_history import MovieHistoryService
        from omakase.plus.provider_limits import ProviderRateLimit

        history = MovieHistoryService(svc).get(user.id, imdb_id)
        selection = playback_providers.select(db, user.id)
        cloud_playback = selection.cloud_route
        local_playback = selection.local_route
        files: list[dict] = []
        confirmation = ""
        staying = 0  # files nobody can tell apart, left on the server
        blocked_reason = ""
        can_delete = False
        if background_paused(db, user.id):
            blocked_reason = REMOVAL_PAUSED
        elif cloud_playback:
            try:
                preview = await preview_movie_cleanup(
                    db,
                    personal_scope(db, user.id),
                    [imdb_id],
                    cloud_playback=True,
                    require_completed=False,
                )
                if preview["eligible"]:
                    files = preview["eligible"][0]["files"]
                    can_delete = True
                elif preview["blocked"]:
                    blocked_reason = preview["blocked"][0]["reason"]
            except MediaCleanupBulkError as exc:
                blocked_reason = str(exc)
        elif local_playback:
            local_files, unclear = local_library.local_movie_deletion(db, user.id, imdb_id)
            staying = len(unclear) if local_files else 0
            files = [
                {
                    "filename": f.path.name,
                    "bytes": f.size,
                    "size_label": package_receipts._format_size(f.size),
                }
                for f in local_files
            ]
            owner = server_files.may_delete(db, user.id)
            can_delete = bool(files) and owner
            if not owner:
                blocked_reason = server_files.NOT_OWNER
            elif not files:
                blocked_reason = (
                    server_files.UNCLEAR
                    if unclear
                    else "No matching local movie file was found to remove."
                )
        elif movie_cleanup_enabled():
            try:
                async with asyncio.timeout(10):
                    proof = await verify_movie_cleanup_copy(svc, user.id, imdb_id)
                    if proof.owned:
                        tag, selection = await verify_manual_cleanup_selection(
                            svc, user.id, imdb_id, proof
                        )
                        confirmation = issue_movie_confirmation(
                            db,
                            user_id=user.id,
                            imdb_id=imdb_id,
                            scope=svc._scope,
                            tag=tag,
                            selection_digest=selection,
                        )
                        can_delete = True
                    else:
                        blocked_reason = (
                            "This copy belongs to an existing or shared library and is protected."
                        )
            except MovieCleanupUnavailable as exc:
                blocked_reason = (
                    "This copy belongs to a shared library and is protected."
                    if str(exc) == "movie_in_shared_library"
                    else "The exact copy could not be verified for removal right now."
                )
            except (MovieError, ProviderRateLimit, TimeoutError):
                blocked_reason = "The exact copy could not be verified for removal right now."
        comment = title_reviews.read(db, user.id, "movie", imdb_id).get(0, {}).get("comment", "")
        return templates.TemplateResponse(
            request,
            "media_completion_review.html",
            {
                **context(request, user),
                "review": {
                    "kind_label": "movie",
                    "eyebrow": "Movie",
                    "title": movie["title"],
                    "year": movie.get("year"),
                    "artwork_url": f"/plus/movies/{imdb_id}/artwork"
                    if movie.get("poster_url")
                    else None,
                    "is_completed": bool(history and history.get("status") == "completed"),
                    "rating": history.get("rating") if history else None,
                    "comment": comment,
                    "files": files,
                    "staying_count": staying,
                    "can_delete": can_delete,
                    "may_delete_files": server_files.may_delete(db, user.id),
                    "cloud_playback": cloud_playback,
                    "local_playback": local_playback,
                    "blocked_reason": blocked_reason,
                    "confirmation": confirmation,
                    "post_href": f"/plus/movies/{imdb_id}/remove",
                    "back_href": f"/plus/movies/{imdb_id}",
                },
                "error": error,
            },
            status_code=status_code,
            headers={"Cache-Control": "private, no-store"},
        )

    @router.get("/movies/{imdb_id}/remove", response_class=HTMLResponse)
    async def movie_completion_review_page(
        request: Request,
        imdb_id: str,
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        guard_personal_removal(db, user)
        svc = service(db, user)
        movie = get_movie(db, user.id, imdb_id)
        if not movie:
            raise HTTPException(404, "Movie not found")
        return await _render_movie_completion_review(request, user, db, svc, imdb_id, movie)

    @router.post("/movies/{imdb_id}/remove", response_class=HTMLResponse)
    async def movie_completion_review_submit(
        request: Request,
        imdb_id: str,
        decision: str = Form("delete"),
        rating: str = Form(""),
        comment: str | None = Form(None),
        confirmation: str = Form("", max_length=64),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        import httpx

        from omakase.plus import connections, package_receipts
        from omakase.plus.media_cleanup_bulk import MediaCleanupBulkError, execute_cloud_cleanup
        from omakase.plus.movie_cleanup_confirmation import confirm_movie_cleanup
        from omakase.plus.movie_history import UNSET, MovieHistoryService
        from omakase.plus.movies import _iso
        from omakase.plus.notifications import dismiss_title_notifications
        from omakase.plus.radarr_sonarr import ArrError

        require_csrf(request, csrf)
        guard_personal_removal(db, user)
        svc = service(db, user)
        movie = get_movie(db, user.id, imdb_id)
        if not movie:
            raise HTTPException(404, "Movie not found")
        history = MovieHistoryService(svc).get(user.id, imdb_id)
        if decision not in {"keep", "delete"}:
            return await _render_movie_completion_review(
                request,
                user,
                db,
                svc,
                imdb_id,
                movie,
                error="Choose whether to keep or delete this copy.",
                status_code=422,
            )
        if decision == "delete":  # before the rating is saved, so a refusal changes nothing
            require_readable_connections(db, user.id)
            selected = playback_providers.select(db, user.id)
            if selected.local_route and not selected.cloud_route:
                files, unclear = local_library.local_movie_deletion(db, user.id, imdb_id)
                reason = server_files.refusal(
                    db,
                    user.id,
                    domain="movie",
                    canonical_id=imdb_id,
                    files=files,
                    unclear=unclear,
                )
                if reason:
                    return await _render_movie_completion_review(
                        request,
                        user,
                        db,
                        svc,
                        imdb_id,
                        movie,
                        error=reason,
                        status_code=403 if reason == server_files.NOT_OWNER else 409,
                    )
        try:
            parsed_rating = float(rating) if rating.strip() else UNSET
            review_kwargs = (
                {"comment": title_reviews.clean_comment(comment)} if comment is not None else {}
            )
            existing_status = (history or {}).get("status")
            if existing_status == "completed" or parsed_rating is not UNSET or review_kwargs:
                await MovieHistoryService(svc).save(
                    user.id,
                    imdb_id=imdb_id,
                    tmdb_id=movie["tmdb_id"],
                    status=existing_status or "unwatched",
                    rating=parsed_rating,
                    **review_kwargs,
                )
            if decision == "keep":
                server_files.keep_files(db, imdb_id, "movie")
                db.commit()
            else:
                sel = playback_providers.select(db, user.id)
                local_files = local_library.local_movie_deletion(db, user.id, imdb_id)[0]
                package_receipts.snapshot_before_delete(
                    db,
                    user_id=user.id,
                    domain="movie",
                    canonical_id=imdb_id,
                    title=movie["title"],
                    year=movie.get("year"),
                    local_files=local_files,
                )
                removed = False  # the receipt says "deleted" only once something was
                if sel.cloud_route:
                    result = await execute_cloud_cleanup(
                        db,
                        personal_scope(db, user.id),
                        kind="movie",
                        raw_ids=[imdb_id],
                        now=_iso(svc._clock()),
                        require_completed=False,
                    )
                    db.commit()
                    if result["failed"]:
                        raise MediaCleanupBulkError(server_files.CLOUD_REFUSED)
                    removed = True
                elif sel.local_route:
                    from omakase.plus import for_you

                    radarr = connections.radarr_client_for_user(db, user.id)
                    server_files.record(
                        db,
                        user_id=user.id,
                        domain="movie",
                        canonical_id=imdb_id,
                        files=local_files,
                    )
                    db.commit()
                    try:
                        qb_removed, radarr_removed = await for_you.remove_through_services(
                            db,
                            user.id,
                            "movie",
                            imdb_id,
                            title=movie["title"],
                            files=local_files,
                            arr=radarr,
                        )
                    except for_you.DeletionRefused as exc:
                        reason = (
                            server_files.SILENT_REMOVAL + for_you.already_removed(exc.removed)
                            if exc.code == "silent"
                            else str(exc)
                        )
                        raise MediaCleanupBulkError(reason) from None
                    except (ArrError, httpx.HTTPError, OSError):
                        raise MediaCleanupBulkError(server_files.SILENT_REMOVAL) from None
                    if not local_files and qb_removed == 0 and not radarr_removed:
                        raise MediaCleanupBulkError(
                            "No matching local movie file was found to remove."
                        )
                    if local_files:
                        _, errors = server_files.finish(db, titles=[("movie", imdb_id)])
                        if server_files.still_there(local_files, errors):
                            raise MediaCleanupBulkError(
                                " ".join(dict.fromkeys(errors)) or server_files.CHANGED
                            )
                    removed = not local_files  # finish() marks the receipt for files
                else:
                    confirm_movie_cleanup(svc, user.id, imdb_id, confirmation)
                if removed:
                    package_receipts.mark_deleted(db, user.id, "movie", [imdb_id])
                    db.commit()
            dismiss_title_notifications(db, user_id=user.id, media_type="movie", item_id=imdb_id)
        except (ValueError, MovieError, MediaCleanupBulkError, MovieCleanupUnavailable) as exc:
            detail = exc.detail if isinstance(exc, MovieError) else str(exc)
            return await _render_movie_completion_review(
                request, user, db, svc, imdb_id, movie, error=detail, status_code=422
            )
        target = (
            f"/plus/movies/{imdb_id}?notice=saved#movie-after-watch"
            if decision == "keep"
            else f"/plus/movies/{imdb_id}#movie-after-watch"
        )
        return RedirectResponse(
            target, status_code=303, headers={"Cache-Control": "private, no-store"}
        )

    @router.post("/movies/history")
    async def save_history(
        request: Request,
        imdb_id: str = Form(...),
        tmdb_id: int = Form(...),
        status: str = Form(""),
        rating: str = Form(""),
        comment: str | None = Form(None),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        from omakase.plus.movie_history import UNSET, MovieHistoryService

        try:
            form = await request.form()
            history = await MovieHistoryService(service(db, user)).save(
                user.id,
                imdb_id=imdb_id,
                tmdb_id=tmdb_id,
                status=status if status else UNSET,
                rating=(float(rating) if rating else None) if "rating" in form else UNSET,
                **(
                    {"comment": title_reviews.clean_comment(comment)} if comment is not None else {}
                ),
            )
        except (MovieError, ValueError) as exc:
            detail = (
                exc.detail
                if isinstance(exc, MovieError)
                else "Choose a valid watched status and rating."
            )
            return await render(
                request, user, db, action_card={"title": "Rating not saved", "detail": detail}
            )
        fragment = "#movie-after-watch" if history.get("status") == "completed" else "#movie-rating"
        return RedirectResponse(f"/plus/movies/{imdb_id}?notice=saved{fragment}", status_code=303)

    @router.post("/movies/sync")
    async def sync(
        request: Request,
        offset: int | None = Form(None),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        from omakase.plus.movie_history import MovieHistoryService

        try:
            result = await MovieHistoryService(service(db, user)).sync_plex(user.id, offset=offset)
        except MovieError as exc:
            return await render(
                request, user, db, action_card={"title": "Sync unavailable", "detail": exc.detail}
            )
        if "application/json" not in request.headers.get("accept", ""):
            return RedirectResponse(
                f"/plus/movies?notice=synced&remaining={result['remaining']}&imported={result['imported']}&skipped={result['skipped']}",
                status_code=303,
            )
        return reply(request, result)

    @router.get("/movies/history/export")
    async def export(user=Depends(require_user), db=Depends(get_db)):
        from omakase.plus.movie_history import MovieHistoryService

        return JSONResponse(
            MovieHistoryService(service(db, user)).export_history(user.id),
            headers={
                "Cache-Control": "private, no-store",
                "Content-Disposition": 'attachment; filename="omakase-movies.json"',
            },
        )

    @router.post("/movies/completed/cleanup/preview", response_class=HTMLResponse)
    async def completed_cleanup_preview(
        request: Request,
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        from omakase.plus.media_cleanup_bulk import MediaCleanupBulkError, preview_movie_cleanup

        form = await request.form()
        require_csrf(request, str(form.get("csrf_token", "")))
        require_readable_connections(db, user.id)
        selection = playback_providers.select(db, user.id)
        cloud_playback = selection.cloud_route
        storage_label = "local storage" if selection.local_route else "Real-Debrid"
        raw_ids = [str(value) for value in form.getlist("item_id")]
        error_msg = ""
        try:
            cleanup = await preview_movie_cleanup(
                db,
                personal_scope(db, user.id),
                raw_ids,
                cloud_playback=cloud_playback,
            )
            cleanup["storage_label"] = storage_label
            status_code = 200
        except MediaCleanupBulkError as exc:
            error_msg = str(exc)
            cleanup = {
                "kind": "movie",
                "kind_label": "movies",
                "back_href": "/plus/movies?view=completed",
                "back_label": "Back to watched movies",
                "execute_action": "/plus/movies/completed/cleanup/execute",
                "cloud_playback": cloud_playback,
                "storage_label": storage_label,
                "eligible": [],
                "eligible_ids": [],
                "blocked": [],
            }
            status_code = 422
        return templates.TemplateResponse(
            request,
            "media_bulk_cleanup.html",
            {**context(request, user), "cleanup": cleanup, "error": error_msg},
            status_code=status_code,
            headers={"Cache-Control": "private, no-store"},
        )

    @router.post("/movies/completed/cleanup/execute")
    async def completed_cleanup_execute(
        request: Request,
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        from omakase.plus.media_cleanup_bulk import MediaCleanupBulkError, execute_cloud_cleanup
        from omakase.plus.movies import _iso

        form = await request.form()
        require_csrf(request, str(form.get("csrf_token", "")))
        require_readable_connections(db, user.id)
        if not playback_providers.select(db, user.id).cloud_route:
            raise HTTPException(409, "Real-Debrid cleanup requires cloud playback mode.")
        raw_ids = [str(value) for value in form.getlist("item_id")]
        try:
            result = await execute_cloud_cleanup(
                db,
                personal_scope(db, user.id),
                kind="movie",
                raw_ids=raw_ids,
                now=_iso(service(db, user)._clock()),
            )
            db.commit()
        except MediaCleanupBulkError as exc:
            raise HTTPException(422, str(exc)) from None
        if result["failed"]:
            raise HTTPException(502, server_files.CLOUD_REFUSED)
        return RedirectResponse(
            "/plus/movies?view=completed&notice=cleaned",
            status_code=303,
            headers={"Cache-Control": "private, no-store"},
        )

    @router.get("/discover/movies", response_class=RedirectResponse)
    async def discover_movies_redirect(request: Request, user=Depends(require_user)):
        params = {"kind": "movies"}
        for field in ("genre_id", "sort", "include_completed"):
            if field in request.query_params:
                params[field] = request.query_params[field]
        return RedirectResponse("/plus/discover?" + urlencode(params), status_code=307)

    return router
