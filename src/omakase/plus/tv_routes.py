"""Private TV routes: browsing reads metadata; personal/Plex imports are explicit."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from omakase.plus import local_library, server_files, title_reviews
from omakase.plus.artwork_delivery import optimized_artwork, wide_artwork_kind
from omakase.plus.connections import movie_connections
from omakase.plus.debrid_catalog import tv_episode_ids, tv_ids
from omakase.plus.debrid_library import DebridLibrary, DebridLibraryError, catalog_library
from omakase.plus.deps import get_db
from omakase.plus.master_key import (
    REMOVAL_PAUSED,
    background_paused,
    require_readable_connections,
)
from omakase.plus.middleware import require_user
from omakase.plus.movie_artwork import movie_artwork
from omakase.plus.movies import MovieError, _positive
from omakase.plus.movies_routes import _private
from omakase.plus.posters import PosterUnavailable
from omakase.plus.providers import playback as playback_providers
from omakase.plus.request_limits import bounded_form_route
from omakase.plus.tv_service import UNSET, TVError, TVService, number
from omakase.plus.web_playback_catalog import personal_scope
from omakase.plus.web_playback_navigation import catalog_resume_progress
from omakase.plus.web_playback_source import PlaybackSourceError
from omakase.plus.web_security import csrf_token, require_csrf

UNKNOWN_AVAILABILITY = (
    "Your saved settings cannot be read, so Omakase can't check which shows are available."
)


def _episode_navigation(db, user_id, card, *, cloud_episodes=None):
    """Project existing exact catalog/player records without resolving Plex on page load."""
    from omakase.plus.language_source import digest
    from omakase.plus.web_playback_catalog import _snapshot
    from omakase.plus.web_playback_navigation import episode_resume

    if cloud_episodes is None and not card.get("coverage_complete"):
        return None
    media_id = str(card["tmdb_id"])
    episodes = {
        (season["season_number"], episode["episode_number"]): episode
        for season in card.get("seasons", [])
        for episode in season.get("episodes", [])
    }
    try:
        scope = personal_scope(db, user_id)
    except (PlaybackSourceError, ValueError):
        return None

    def bound_source(key):
        try:
            snapshot, _, _ = _snapshot(db, scope, "tv", media_id, *key)
        except (PlaybackSourceError, ValueError):
            return None
        return digest(["tv", media_id, snapshot[3], snapshot[4], *key])

    def link(key, *, resume=False):
        season, episode = key
        return {
            "url": f"/plus/watch/title/tv/{media_id}/{season}/{episode}?play=1",
            "season": season,
            "episode": episode,
            "continue": resume,
        }

    if cloud_episodes is not None:
        from omakase.plus.cloud_progress import positions

        keys = {
            f"named:tv:{media_id}:{season}:{number}": (season, number)
            for season, number in cloud_episodes
            if (season, number) in episodes
        }
        saved = positions(db, user_id, keys)
        featured = None
        for key, record in sorted(
            saved.items(), key=lambda item: item[1]["updated_at"], reverse=True
        ):
            episode = episodes[keys[key]]
            resume = episode_resume(record["position_seconds"], record["duration_seconds"])
            if resume and not episode["watched"]:
                episode["resume"] = resume
                featured = featured or link(keys[key], resume=True)
        if featured or card.get("status") == "completed":
            return featured
        first = next(
            (key for key in sorted(keys.values()) if key[0] > 0 and not episodes[key]["watched"]),
            None,
        )
        return link(first) if first else None

    resumes = db.execute(
        "SELECT season_number,episode_number,position_seconds,duration_seconds,publication_identity "
        "FROM web_playback_resumes WHERE user_id=? AND library_id=? AND domain='tv' "
        "AND canonical_id=? ORDER BY updated_at DESC LIMIT 100",
        (user_id, scope.library_id, media_id),
    )
    featured, examined = None, set()
    for row in resumes:
        key = (row["season_number"], row["episode_number"])
        episode = episodes.get(key)
        if key in examined or not episode or not episode["in_plex"] or episode["watched"]:
            continue
        source = bound_source(key)
        if source is None or row["publication_identity"] != source:
            continue
        examined.add(key)
        progress = episode_resume(row["position_seconds"], row["duration_seconds"])
        if progress:
            episode["resume"] = progress
            featured = featured or link(key, resume=True)
    if featured or card.get("status") == "completed":
        return featured
    regular_keys = sorted(key for key in episodes if key[0] > 0)
    for idx in range(len(regular_keys) - 1, 0, -1):
        key = regular_keys[idx]
        episode = episodes[key]
        previous = episodes[regular_keys[idx - 1]]
        if (
            episode["in_plex"]
            and not episode["watched"]
            and previous["watched"]
            and bound_source(key)
        ):
            return link(key, resume=True)
    first = episodes.get((1, 1))
    if (
        first
        and first["in_plex"]
        and not first["watched"]
        and not card.get("watched_episodes")
        and bound_source((1, 1))
    ):
        return link((1, 1))
    return None


def create_tv_router(
    templates, context_factory=None, service_factory=None, households_enabled=False
):
    from omakase.plus.household_media import read_route_class

    router = APIRouter(
        route_class=read_route_class(
            bounded_form_route(16384, "TV form is too large", guard=_private)
        )
    )
    cloud_library = DebridLibrary()

    def service(db, user):
        return (
            service_factory(db, user)
            if service_factory
            else TVService(db, movie_connections(db, user.id))
        )

    def context(request, user):
        return (
            context_factory(request, user, active_page="tv")
            if context_factory
            else {
                "email": user.email,
                "active_page": "tv",
                "tv_enabled": True,
                "csrf_token": csrf_token(request),
            }
        )

    async def render(request, user, db, q="", view="all", error="", offset=0, notice="", **extra):
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.household_views import collection
            from omakase.plus.households import selected_scope

            selected = selected_scope(db, viewer_id=user.id)
            if selected.kind == "household":
                data = collection(db, selected, domain="tv", query=q, offset=offset)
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
        cards = []
        collection_page = None
        selection = playback_providers.select(db, user.id)
        cloud_playback = selection.cloud_route
        local_playback = selection.local_route
        direct_playback = selection.direct_playback_route
        cloud_ids = set()
        local_ids = set()
        cloud_error = False
        if cloud_playback:
            try:
                async with asyncio.timeout(8):
                    cloud_ids = await tv_ids(db, personal_scope(db, user.id), catalog_library)
            except (DebridLibraryError, PlaybackSourceError, TimeoutError):
                cloud_error = True
        elif local_playback:
            local_ids = local_library.local_tv_ids(db, user.id)
        direct_ids = cloud_ids if cloud_playback else local_ids
        try:
            svc = service(db, user)
            if selection.unreadable and view == "available":
                raise TVError(UNKNOWN_AVAILABILITY)
            if hasattr(svc, "collection_page"):
                filters = {"query": q.strip()} if q else {}
                if direct_playback:
                    filters["cloud_ids"] = direct_ids
                if selection.unreadable:
                    filters["availability_known"] = False
                collection_page = await svc.collection_page(
                    user.id, view=view, offset=offset, verified_only=True, **filters
                )
                cards = collection_page["cards"]
            else:
                cards = (
                    await svc.search(user.id, q)
                    if q and view == "all"
                    else await svc.list(user.id, view=view)
                )
        except (TVError, MovieError) as exc:
            error = exc.detail
        try:
            progress = catalog_resume_progress(
                db, personal_scope(db, user.id), "tv", cloud=direct_playback
            )
        except PlaybackSourceError:
            progress = {}
        for card in cards:
            card["watched_percent"] = 100 if card.get("status") == "completed" else None
            seasons = [
                row
                for row in card.get("seasons", [])
                if row["season_number"] > 0 and row.get("released")
            ]
            if (
                card["watched_percent"] is None
                and seasons
                and all(row.get("episodes_loaded") for row in seasons)
            ):
                released = [
                    episode
                    for row in seasons
                    for episode in row.get("episodes", [])
                    if episode.get("released")
                ]
                watched = sum(bool(episode.get("watched")) for episode in released)
                if watched:
                    card["watched_percent"] = round(100 * watched / len(released))
            if card["watched_percent"] is None:
                card["watched_percent"] = progress.get(str(card["tmdb_id"]))
                card["progress_scope"] = "of the current episode watched"
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.household_media import personal_legacy_visible, removed_titles
            from omakase.plus.households import selected_scope

            personal = selected_scope(db, viewer_id=user.id)
            removed = (
                removed_titles(db, personal, domain="tv")
                if selection.unreadable and view != "completed"
                else ()
            )
            cards = [
                card
                for card in cards
                if str(card["tmdb_id"]) not in removed
                and personal_legacy_visible(db, personal, domain="tv", canonical_id=card["tmdb_id"])
            ]
        if selection.unreadable and not cards and view == "all":
            error = error or UNKNOWN_AVAILABILITY
        from omakase.plus.product_views import saved_media_watchlist

        return templates.TemplateResponse(
            request,
            "tv.html",
            {
                **context(request, user),
                "cards": cards,
                "saved_picks": (
                    saved_media_watchlist(db, user_id=user.id, kind="tv") if view == "all" else []
                ),
                "cloud_playback": cloud_playback,
                "local_playback": local_playback,
                "direct_playback": direct_playback,
                "playback_unreadable": selection.unreadable,
                "cloud_ids": cloud_ids,
                "local_ids": local_ids,
                "cloud_error": cloud_error,
                "collection_page": collection_page,
                "query": q,
                "view": view,
                "tv_error": error,
                "notice": notice,
                **extra,
            },
            headers={"Cache-Control": "private, no-store"},
        )

    @router.get("/tv", response_class=HTMLResponse)
    async def page(
        request: Request,
        q: str = "",
        view: str = "all",
        offset: int = 0,
        notice: str = "",
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        if (
            len(q) > 200
            or view not in {"all", "watching", "completed", "available"}
            or not 0 <= offset <= 10000
        ):
            raise HTTPException(422, "Invalid TV search")
        clean_notice = notice if notice in {"saved", "updated", "synced", "cleaned"} else ""
        return await render(request, user, db, q, view, offset=offset, notice=clean_notice)

    @router.get("/tv/{tmdb_id}/artwork")
    async def artwork(
        tmdb_id: int,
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
                item_id = matching_item(db, selected, domain="tv", canonical_id=tmdb_id)
                if item_id is not None:
                    return RedirectResponse(
                        detail_url(selected, item_id) + "/artwork?variant=" + variant,
                        status_code=307,
                        headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
                    )
        if variant not in {"poster", "backdrop"} or not 0 < tmdb_id <= 2147483647:
            raise HTTPException(422, "Invalid TV artwork")
        metadata = TVService(db, movie_connections(db, user.id))._raw(user.id, tmdb_id)
        url = (metadata or {}).get("backdrop_url" if variant == "backdrop" else "poster_url")
        if not url:
            raise HTTPException(404, "Artwork unavailable")
        kind_name = wide_artwork_kind(size) if variant == "backdrop" else "poster"
        try:
            payload, kind = await movie_artwork(url)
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

    @router.get("/tv/{tmdb_id}", response_class=HTMLResponse)
    async def detail(
        request: Request,
        tmdb_id: int,
        season: int | None = None,
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.household_media import matching_item
            from omakase.plus.household_views import detail_url
            from omakase.plus.households import selected_scope

            selected = selected_scope(db, viewer_id=user.id)
            if selected.kind == "household":
                item_id = matching_item(db, selected, domain="tv", canonical_id=tmdb_id)
                if item_id is None:
                    from omakase.plus.household_catalog import (
                        actor_catalog_metadata,
                        catalog_connections,
                    )
                    from omakase.plus.household_views import library_name

                    cached = db.execute(
                        "SELECT 1 FROM tv_catalog WHERE user_id=? AND tmdb_id=?", (user.id, tmdb_id)
                    ).fetchone()
                    if not cached:
                        catalog_config = catalog_connections(db, selected)
                        reader = (
                            service_factory(db, user)
                            if service_factory
                            else TVService(db, catalog_config)
                        )
                        await reader.detail(user.id, tmdb_id)
                    metadata = actor_catalog_metadata(
                        db, viewer_id=user.id, domain="tv", canonical_id=str(tmdb_id)
                    )
                    return templates.TemplateResponse(
                        request,
                        "household_catalog_preview.html",
                        {
                            **context(request, user),
                            "scope": selected,
                            "library_name": library_name(db, selected),
                            "metadata": metadata,
                            "domain": "tv",
                            "canonical_id": str(tmdb_id),
                            "poster_url": f"/plus/tv/{tmdb_id}/artwork",
                            "csrf_token": csrf_token(request),
                        },
                        headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
                    )
                return RedirectResponse(
                    detail_url(selected, item_id),
                    status_code=307,
                    headers={"Cache-Control": "private, no-store", "Vary": "Cookie"},
                )
        selection = playback_providers.select(db, user.id)
        cloud_playback = selection.cloud_route
        local_playback = selection.local_route
        direct_playback = selection.direct_playback_route
        cloud_episodes = set() if cloud_playback else None
        local_episodes = None
        cloud_error = False
        cloud_partial = False
        try:
            _positive(tmdb_id)
            if season is not None:
                number(season, 200, zero=True)
            card = await service(db, user).detail(user.id, tmdb_id)
            seasons = card.get("seasons", [])
            if seasons and season not in {row["season_number"] for row in seasons}:
                season = next(
                    (
                        row["season_number"]
                        for row in seasons
                        if row["season_number"] > 0 and row.get("released")
                    ),
                    seasons[0]["season_number"],
                )
            if direct_playback and season is not None:
                selected = next(row for row in seasons if row["season_number"] == season)
                if not selected.get("episodes_loaded"):
                    try:
                        async with asyncio.timeout(6):
                            card = await service(db, user).season(user.id, tmdb_id, season)
                    except (TVError, MovieError, TimeoutError):
                        pass
        except (TVError, MovieError) as exc:
            if exc.code == "invalid_input":
                raise HTTPException(422, exc.detail) from None
            return await render(request, user, db, error=exc.detail)
        from omakase.plus.web_playback_navigation import enabled as web_player_enabled

        watch_in_app = web_player_enabled()
        if cloud_playback and watch_in_app and season is not None:
            check_seasons = [season]
            season_nums = sorted(
                row["season_number"] for row in seasons if row["season_number"] > season
            )
            if season_nums:
                check_seasons.append(season_nums[0])
            try:
                availability = await tv_episode_ids(
                    db,
                    personal_scope(db, user.id),
                    str(tmdb_id),
                    cloud_library,
                    seasons=check_seasons,
                    timeout=8,
                )
                cloud_episodes = availability.episodes
                cloud_partial = season in availability.partial_seasons
            except (DebridLibraryError, PlaybackSourceError, TimeoutError):
                cloud_error = True
        elif local_playback and watch_in_app:
            local_episodes = local_library.local_tv_episode_ids(db, user.id, tmdb_id)
        direct_episodes = local_episodes if local_playback else cloud_episodes
        back_from_discover = request.query_params.get("from") == "discover"
        personal_requests = not (
            households_enabled() if callable(households_enabled) else households_enabled
        )
        if not personal_requests:
            from omakase.plus.households import selected_scope as _selected_scope

            personal_requests = _selected_scope(db, viewer_id=user.id).kind == "personal"
        title_request = None
        if personal_requests:
            from omakase.plus import for_you as _for_you

            title_request = _for_you.request_status(db, user.id, "tv", str(tmdb_id))
        return templates.TemplateResponse(
            request,
            "tv_detail.html",
            {
                **context(request, user),
                "card": card,
                "back_href": "/plus/discover?kind=tv" if back_from_discover else "/plus/tv",
                "back_label": "For You" if back_from_discover else "Your TV shows",
                "selected_season": season,
                "completed_seasons": title_reviews.completed_seasons(card),
                "reviews": title_reviews.read(db, user.id, "tv", tmdb_id),
                "watch_in_app": watch_in_app,
                "cloud_playback": cloud_playback,
                "local_playback": local_playback,
                "direct_playback": direct_playback,
                "playback_unreadable": selection.unreadable,
                "cloud_episodes": cloud_episodes,
                "local_episodes": local_episodes,
                "cloud_error": cloud_error,
                "cloud_partial": cloud_partial,
                "personal_requests": personal_requests,
                "title_request": title_request,
                "message": request.query_params.get("message", "")[:240],
                "featured_episode": _episode_navigation(
                    db, user.id, card, cloud_episodes=direct_episodes
                )
                if watch_in_app
                else None,
                "tv_error": "",
                "notice": "",
            },
            headers={"Cache-Control": "private, no-store"},
        )

    async def action(request, user, db, operation, **kwargs):
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.household_media import (
                binding,
                matching_item,
                save_series_or_movie_history,
                save_tv_episode,
            )
            from omakase.plus.household_views import detail_url
            from omakase.plus.households import selected_scope

            selected = selected_scope(db, viewer_id=user.id)
            if selected.kind == "household":
                item_id = (
                    matching_item(db, selected, domain="tv", canonical_id=kwargs.get("tmdb_id", 0))
                    if "tmdb_id" in kwargs
                    else None
                )
                if item_id is None:
                    raise HTTPException(
                        409, "Use the selected library's title and personal tracking controls."
                    )
                bound = binding(db, selected, item_id=item_id)
                if operation == "save_history":
                    fields = {
                        name: value
                        for name, value in kwargs.items()
                        if name in {"status", "rating"} and value is not UNSET
                    }
                    save_series_or_movie_history(db, bound, **fields)
                elif operation == "save_episode":
                    save_tv_episode(
                        db,
                        bound,
                        season=kwargs["season_number"],
                        episode=kwargs["episode_number"],
                        watched=kwargs["watched"],
                    )
                else:
                    raise HTTPException(
                        409,
                        "Shared provider checks require the checked library service flow. No operation was sent.",
                    )
                return RedirectResponse(
                    detail_url(selected, item_id),
                    status_code=303,
                    headers={"Cache-Control": "private, no-store"},
                )
        if operation in {"save_history", "save_episode"}:
            kwargs["record_addition"] = True
        try:
            result = await getattr(service(db, user), operation)(user.id, **kwargs)
        except (TVError, MovieError, ValueError) as exc:
            error = (
                exc.as_dict()
                if isinstance(exc, (TVError, MovieError))
                else {"code": "invalid_input", "detail": "Invalid TV input."}
            )
            if "application/json" in request.headers.get("accept", ""):
                return JSONResponse(
                    error,
                    status_code=422 if error["code"] == "invalid_input" else 409,
                    headers={"Cache-Control": "private, no-store"},
                )
            return await render(request, user, db, error=error["detail"])
        if "application/json" in request.headers.get("accept", ""):
            return JSONResponse(result, headers={"Cache-Control": "private, no-store"})
        if operation == "sync":
            return await render(request, user, db, sync_result=result)
        target = f"/plus/tv/{kwargs['tmdb_id']}"
        if "season_number" in kwargs:
            target += f"?season={kwargs['season_number']}"
        return RedirectResponse(target, status_code=303)

    @router.post("/tv/sync")
    async def sync(
        request: Request,
        offset: int = Form(0),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        return await action(request, user, db, "sync", offset=offset)

    @router.post("/tv/history")
    async def history(
        request: Request,
        tmdb_id: int = Form(...),
        status: str = Form(""),
        rating: str = Form(""),
        comment: str | None = Form(None),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        form = await request.form()
        try:
            parsed_rating = (float(rating) if rating else None) if "rating" in form else UNSET
            review = (
                {"comment": title_reviews.clean_comment(comment)} if comment is not None else {}
            )
        except ValueError:
            raise HTTPException(422, "Invalid TV rating") from None
        return await action(
            request,
            user,
            db,
            "save_history",
            tmdb_id=tmdb_id,
            status=status if status else UNSET,
            rating=parsed_rating,
            **review,
        )

    @router.post("/tv/{tmdb_id}/season-review")
    async def review_season(
        request: Request,
        tmdb_id: int,
        season: int = Form(...),
        rating: str = Form(""),
        comment: str = Form(""),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.households import selected_scope

            if selected_scope(db, viewer_id=user.id).kind != "personal":
                raise HTTPException(404, "Season review unavailable")
        svc = service(db, user)
        try:
            metadata = svc._raw(user.id, tmdb_id)
            if metadata is None or season not in title_reviews.completed_seasons(
                svc.card(user.id, metadata)
            ):
                raise HTTPException(409, "Finish this season before rating it.")
            with db:
                title_reviews.save(
                    db,
                    user.id,
                    "tv",
                    tmdb_id,
                    season=season,
                    comment=comment,
                    rating=float(rating) if rating else None,
                )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return RedirectResponse(
            f"/plus/tv/{tmdb_id}?season={season}#season-review", status_code=303
        )

    @router.post("/tv/episode")
    async def episode(
        request: Request,
        tmdb_id: int = Form(...),
        season_number: int = Form(...),
        episode_number: int = Form(...),
        watched: str = Form(...),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        if watched not in {"true", "false"}:
            raise HTTPException(422, "Invalid watched state")
        return await action(
            request,
            user,
            db,
            "save_episode",
            tmdb_id=tmdb_id,
            season_number=season_number,
            episode_number=episode_number,
            watched=watched == "true",
        )

    @router.post("/tv/{tmdb_id}/season/{season_number}")
    async def season_load(
        request: Request,
        tmdb_id: int,
        season_number: int,
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        return await action(
            request, user, db, "season", tmdb_id=tmdb_id, season_number=season_number
        )

    @router.post("/tv/{tmdb_id}/refresh")
    async def refresh(
        request: Request,
        tmdb_id: int,
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        return await action(request, user, db, "refresh", tmdb_id=tmdb_id)

    @router.post("/tv/{tmdb_id}/check")
    async def check(
        request: Request,
        tmdb_id: int,
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        require_csrf(request, csrf)
        return await action(request, user, db, "check", tmdb_id=tmdb_id)

    @router.post("/tv/completed/cleanup/preview", response_class=HTMLResponse)
    async def completed_cleanup_preview(
        request: Request,
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        from omakase.plus.media_cleanup_bulk import MediaCleanupBulkError, preview_tv_cleanup

        form = await request.form()
        require_csrf(request, str(form.get("csrf_token", "")))
        require_readable_connections(db, user.id)
        selection = playback_providers.select(db, user.id)
        cloud_playback = selection.cloud_route
        storage_label = "local storage" if selection.local_route else "Real-Debrid"
        raw_ids = [str(value) for value in form.getlist("item_id")]
        error_msg = ""
        try:
            cleanup = await preview_tv_cleanup(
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
                "kind": "tv",
                "kind_label": "TV shows",
                "back_href": "/plus/tv?view=completed",
                "back_label": "Back to watched TV shows",
                "execute_action": "/plus/tv/completed/cleanup/execute",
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

    @router.post("/tv/completed/cleanup/execute")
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
                kind="tv",
                raw_ids=raw_ids,
                now=_iso(service(db, user)._clock()),
            )
            db.commit()
        except MediaCleanupBulkError as exc:
            raise HTTPException(422, str(exc)) from None
        if result["failed"]:
            raise HTTPException(502, server_files.CLOUD_REFUSED)
        return RedirectResponse(
            "/plus/tv?view=completed&notice=cleaned",
            status_code=303,
            headers={"Cache-Control": "private, no-store"},
        )

    def _guard_personal_tv_removal(db, user) -> None:
        if households_enabled() if callable(households_enabled) else households_enabled:
            from omakase.plus.households import selected_scope

            if selected_scope(db, viewer_id=user.id).kind == "household":
                raise HTTPException(409, "TV removal is available from your personal library.")

    async def _render_tv_completion_review(
        request: Request,
        user,
        db,
        svc,
        tmdb_id: int,
        card: dict,
        *,
        error: str = "",
        status_code: int = 200,
    ):
        from omakase.plus import package_receipts
        from omakase.plus.media_cleanup_bulk import MediaCleanupBulkError, preview_tv_cleanup

        selection = playback_providers.select(db, user.id)
        cloud_playback = selection.cloud_route
        local_playback = selection.local_route
        files: list[dict] = []
        staying = 0  # files nobody can tell apart, left on the server
        blocked_reason = ""
        can_delete = False
        if background_paused(db, user.id):
            blocked_reason = REMOVAL_PAUSED
        elif cloud_playback:
            try:
                preview = await preview_tv_cleanup(
                    db,
                    personal_scope(db, user.id),
                    [str(tmdb_id)],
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
            local_files, unclear = local_library.local_tv_deletion(db, user.id, tmdb_id)
            staying = len(unclear) if local_files else 0
            files = [
                {
                    "filename": f.relpath,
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
                    else "No matching local episodes were found to remove."
                )
        else:
            blocked_reason = "Copy deletion is available in local storage or cloud playback mode."
        reviews = title_reviews.read(db, user.id, "tv", tmdb_id)
        return templates.TemplateResponse(
            request,
            "media_completion_review.html",
            {
                **context(request, user),
                "review": {
                    "kind_label": "TV show",
                    "eyebrow": "TV Show",
                    "title": card["title"],
                    "year": card.get("year"),
                    "artwork_url": f"/plus/tv/{tmdb_id}/artwork"
                    if card.get("poster_url")
                    else None,
                    "is_completed": card.get("status") == "completed",
                    "rating": card.get("rating"),
                    "comment": reviews.get(0, {}).get("comment", ""),
                    "files": files,
                    "staying_count": staying,
                    "can_delete": can_delete,
                    "may_delete_files": server_files.may_delete(db, user.id),
                    "cloud_playback": cloud_playback,
                    "local_playback": local_playback,
                    "blocked_reason": blocked_reason,
                    "confirmation": "",
                    "post_href": f"/plus/tv/{tmdb_id}/remove",
                    "back_href": f"/plus/tv/{tmdb_id}",
                },
                "error": error,
            },
            status_code=status_code,
            headers={"Cache-Control": "private, no-store"},
        )

    @router.get("/tv/{tmdb_id}/remove", response_class=HTMLResponse)
    async def tv_completion_review_page(
        request: Request,
        tmdb_id: int,
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        _guard_personal_tv_removal(db, user)
        svc = service(db, user)
        metadata = svc._raw(user.id, tmdb_id)
        card = svc.card(user.id, metadata) if metadata else None
        if not card:
            raise HTTPException(404, "TV show not found")
        return await _render_tv_completion_review(request, user, db, svc, tmdb_id, card)

    @router.post("/tv/{tmdb_id}/remove", response_class=HTMLResponse)
    async def tv_completion_review_submit(
        request: Request,
        tmdb_id: int,
        decision: str = Form("delete"),
        rating: str = Form(""),
        comment: str | None = Form(None),
        csrf: str = Form("", alias="csrf_token"),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        import httpx

        from omakase.plus import connections, package_receipts
        from omakase.plus.media_cleanup_bulk import MediaCleanupBulkError, execute_cloud_cleanup
        from omakase.plus.movies import _iso
        from omakase.plus.notifications import dismiss_title_notifications
        from omakase.plus.radarr_sonarr import ArrError

        require_csrf(request, csrf)
        _guard_personal_tv_removal(db, user)
        svc = service(db, user)
        metadata = svc._raw(user.id, tmdb_id)
        card = svc.card(user.id, metadata) if metadata else None
        if not card:
            raise HTTPException(404, "TV show not found")
        if decision not in {"keep", "delete"}:
            return await _render_tv_completion_review(
                request,
                user,
                db,
                svc,
                tmdb_id,
                card,
                error="Choose whether to keep or delete this copy.",
                status_code=422,
            )
        if decision == "delete":  # before the rating is saved, so a refusal changes nothing
            require_readable_connections(db, user.id)
            selected = playback_providers.select(db, user.id)
            if selected.local_route and not selected.cloud_route:
                files, unclear = local_library.local_tv_deletion(db, user.id, tmdb_id)
                reason = server_files.refusal(
                    db,
                    user.id,
                    domain="tv",
                    canonical_id=tmdb_id,
                    files=files,
                    unclear=unclear,
                )
                if reason:
                    return await _render_tv_completion_review(
                        request,
                        user,
                        db,
                        svc,
                        tmdb_id,
                        card,
                        error=reason,
                        status_code=403 if reason == server_files.NOT_OWNER else 409,
                    )
        try:
            parsed_rating = float(rating) if rating.strip() else UNSET
            review_kwargs = (
                {"comment": title_reviews.clean_comment(comment)} if comment is not None else {}
            )
            existing_status = card.get("status")
            if existing_status == "completed" or parsed_rating is not UNSET or review_kwargs:
                await svc.save_history(
                    user.id,
                    tmdb_id=tmdb_id,
                    status=existing_status or "unwatched",
                    rating=parsed_rating,
                    **review_kwargs,
                )
            if decision == "keep":
                server_files.keep_files(db, tmdb_id, "tv")
                db.commit()
            else:
                sel = playback_providers.select(db, user.id)
                local_files = local_library.local_tv_deletion(db, user.id, tmdb_id)[0]
                package_receipts.snapshot_before_delete(
                    db,
                    user_id=user.id,
                    domain="tv",
                    canonical_id=str(tmdb_id),
                    title=card["title"],
                    year=card.get("year"),
                    local_files=local_files,
                )
                removed = False  # the receipt says "deleted" only once something was
                if sel.cloud_route:
                    result = await execute_cloud_cleanup(
                        db,
                        personal_scope(db, user.id),
                        kind="tv",
                        raw_ids=[str(tmdb_id)],
                        now=_iso(svc._clock()),
                        require_completed=False,
                    )
                    db.commit()
                    if result["failed"]:
                        raise MediaCleanupBulkError(server_files.CLOUD_REFUSED)
                    removed = True
                elif sel.local_route:
                    from omakase.plus import for_you

                    sonarr = connections.sonarr_client_for_user(db, user.id)
                    server_files.record(
                        db,
                        user_id=user.id,
                        domain="tv",
                        canonical_id=tmdb_id,
                        files=local_files,
                    )
                    db.commit()
                    try:
                        qb_removed, sonarr_removed = await for_you.remove_through_services(
                            db,
                            user.id,
                            "tv",
                            tmdb_id,
                            title=card["title"],
                            files=local_files,
                            arr=sonarr,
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
                    if not local_files and qb_removed == 0 and not sonarr_removed:
                        raise MediaCleanupBulkError(
                            "No matching local episodes were found to remove."
                        )
                    if local_files:
                        _, errors = server_files.finish(db, titles=[("tv", tmdb_id)])
                        if server_files.still_there(local_files, errors):
                            raise MediaCleanupBulkError(
                                " ".join(dict.fromkeys(errors)) or server_files.CHANGED
                            )
                    removed = not local_files  # finish() marks the receipt for files
                else:
                    raise HTTPException(
                        409, "Copy deletion requires local storage or cloud playback mode."
                    )
                if removed:
                    package_receipts.mark_deleted(db, user.id, "tv", [str(tmdb_id)])
                    db.commit()
            dismiss_title_notifications(db, user_id=user.id, media_type="tv", item_id=str(tmdb_id))
        except (ValueError, TVError, MovieError, MediaCleanupBulkError) as exc:
            detail = exc.detail if isinstance(exc, (TVError, MovieError)) else str(exc)
            return await _render_tv_completion_review(
                request, user, db, svc, tmdb_id, card, error=detail, status_code=422
            )
        notice = "saved" if decision == "keep" else "cleaned"
        return RedirectResponse(
            f"/plus/tv/{tmdb_id}?notice={notice}",
            status_code=303,
            headers={"Cache-Control": "private, no-store"},
        )

    return router
