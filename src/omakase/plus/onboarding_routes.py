"""Private first-run guidance and real connection setup; viewing never probes services."""

from __future__ import annotations

import os
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from omakase import __version__
from omakase.plus import connections
from omakase.plus.connections import connection_cards, private_connections_enabled
from omakase.plus.deps import get_db
from omakase.plus.middleware import require_user
from omakase.plus.native_tv_test import native_tv_library_enabled
from omakase.plus.providers import playback as playback_providers
from omakase.plus.request_limits import bounded_form_route
from omakase.plus.secrets import (
    delete_blanked_secret,
    read_secret,
    read_secret_for_display,
    secret_is_unreadable,
    store_secret,
)
from omakase.plus.web_security import csrf_token, require_csrf

_HEADERS = {"Cache-Control": "private, no-store"}
_SETUP_PATHS = {
    "local_nas": "Local NAS & media stack",
    "realdebrid_only": "Real-Debrid only (no media server)",
    "existing": "Connect an existing stack",
    "standalone": "Explore with Omakase only",
    "fresh_plex": "Set up optional Plex",
}
_INTENTS = {"cloud": "Cloud downloads", "local": "Local or NAS library", "explore": "Explore first"}
_NOTICES = {
    "playback-saved": "Playback source saved.",
    "saved": "Connection saved. Run a test to verify access.",
    "tested": "Connection check finished. Review the status badge below.",
    "tracking-saved": "Watch tracking preferences updated.",
    "unchanged": "No changes made.",
}


async def _form(request: Request, *fields: str):
    if not request.headers.get("content-type", "").startswith("application/x-www-form-urlencoded"):
        raise HTTPException(415, "Use the onboarding form")
    form = await request.form()
    for key in ("csrf_token", *fields):
        if len(form.getlist(key)) > 1 or not isinstance(form.get(key, ""), str):
            raise HTTPException(422, "Invalid onboarding form")
    require_csrf(request, form.get("csrf_token", ""))
    return form


def _valid_anilist_username(raw: str) -> str:
    cleaned = raw.strip()
    if len(cleaned) > 80 or any(ord(char) < 32 for char in cleaned):
        raise ValueError("Enter a valid AniList username without control characters.")
    return cleaned


def create_onboarding_router(templates, context_factory=None) -> APIRouter:
    """Return authenticated routes relative to /plus, using the shared shell."""

    def private_guard():
        if not private_connections_enabled():
            raise HTTPException(404, "Not found")

    router = APIRouter(
        route_class=bounded_form_route(4096, "Onboarding form is too large", guard=private_guard)
    )

    def _render_step(
        request: Request,
        user,
        db,
        *,
        step: int,
        notice: str = "",
        open_id: str = "",
        error: str = "",
        status_code: int = 200,
    ):
        # An unreadable answer selects nothing: a default would replace it on the next save.
        intent = setup_path = ""
        if not secret_is_unreadable(db, user.id, "onboarding_intent"):
            intent = read_secret(db, user.id, "onboarding_intent")
            if intent not in _INTENTS:
                intent = "explore"
        if not secret_is_unreadable(db, user.id, "onboarding_setup_path"):
            setup_path = read_secret(db, user.id, "onboarding_setup_path")
            if setup_path not in _SETUP_PATHS:
                setup_path = "standalone"
        context = (
            context_factory(request, user, active_page="setup")
            if context_factory
            else {"email": user.email, "active_page": "setup", "app_version": __version__}
        )
        # Saved, credential-free receipts only. No live health_view/setup_view:
        # those may contact configured services or inspect host state.
        cards = connection_cards(db, user.id)
        connections_by_id = {card["id"]: card for card in cards}
        connected_count = sum(
            1
            for card in cards
            if card.get("key_saved") or (card.get("health") or {}).get("state") == "connected"
        )
        playback_choice = playback_providers.saved_choice(db, user.id)
        playback_selection = playback_providers.select(db, user.id)
        import_configured = bool(os.getenv("OMAKASE_IMPORT_ROOT", "").strip())
        library_configured = bool(os.getenv("OMAKASE_LIBRARY_ROOT", "").strip())
        anilist_username = read_secret_for_display(db, user.id, "anilist_username") or ""
        anilist_oauth = bool(read_secret_for_display(db, user.id, "anilist_oauth_token"))
        from omakase.plus import setup_status as setup_status_mod
        from omakase.plus.web_playback_navigation import enabled as web_player_enabled

        anilist_status = setup_status_mod.saved_anilist_status(db, user.id)
        private_catalog_allowed = os.getenv(
            "OMAKASE_ALLOW_PRIVATE_CATALOG_URLS", ""
        ).strip().casefold() in {
            "1",
            "true",
            "yes",
            "on",
        }
        ready_to_watch = bool(
            (playback_choice == "local" and library_configured)
            or (
                playback_selection.provider is not None
                and playback_selection.provider.linked(db, user.id)
            )
        )
        ready_to_track = bool(anilist_username or anilist_oauth)

        parsed_base = urlsplit(str(request.base_url))
        server_origin = (
            f"{parsed_base.scheme}://{parsed_base.netloc}"
            if parsed_base.scheme in {"http", "https"} and parsed_base.netloc
            else ""
        )
        open_clean = open_id if open_id in connections_by_id else ""
        return templates.TemplateResponse(
            request,
            "onboarding.html",
            {
                **context,
                "csrf_token": csrf_token(request),
                "onboarding_step": step,
                "onboarding_intent": intent,
                "onboarding_setup_path": setup_path,
                "onboarding_setup_path_label": _SETUP_PATHS.get(
                    setup_path, "Connect your services"
                ),
                "onboarding_intent_label": _INTENTS.get(intent, "Saved, unreadable"),
                "onboarding_connections": cards,
                "onboarding_connections_by_id": connections_by_id,
                "onboarding_connected_count": connected_count,
                "onboarding_unreadable_count": len(
                    connections.unreadable_integrations(db, user.id)
                ),
                "onboarding_completed": read_secret_for_display(db, user.id, "onboarding_completed")
                == "true",
                "onboarding_import_configured": import_configured,
                "onboarding_library_configured": library_configured,
                "onboarding_devices_enabled": bool(native_tv_library_enabled()),
                "onboarding_server_origin": server_origin,
                "onboarding_playback_provider": playback_choice,
                "onboarding_playback_unreadable": playback_selection.unreadable,
                "playback_choice_unreadable": playback_providers.choice_unreadable(db, user.id),
                "onboarding_playback_options": playback_providers.provider_options(),
                "onboarding_anilist_username": anilist_username,
                "onboarding_anilist_oauth": anilist_oauth,
                "onboarding_anilist_status": anilist_status,
                "onboarding_web_player_enabled": web_player_enabled(),
                "onboarding_private_catalog_allowed": private_catalog_allowed,
                "onboarding_ready_to_watch": ready_to_watch,
                "onboarding_ready_to_track": ready_to_track,
                "onboarding_notice": _NOTICES.get(notice, ""),
                "onboarding_open": open_clean,
                "onboarding_error": error,
            },
            status_code=status_code,
            headers=_HEADERS,
        )

    def _require_integration(integration: str) -> None:
        try:
            connections._spec(integration)
        except connections.ConnectionInputError:
            raise HTTPException(status_code=404, detail="Unknown connection") from None

    @router.get("/onboarding", response_class=HTMLResponse)
    async def page(
        request: Request,
        step: int = Query(1, ge=1, le=4),
        notice: str = Query(""),
        open: str = Query(""),
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        return _render_step(request, user, db, step=step, notice=notice, open_id=open)

    @router.post("/onboarding/intent")
    async def intent(request: Request, user=Depends(require_user), db=Depends(get_db)):
        form = await _form(request, "intent", "setup_path")
        selected = form.get("intent")
        # The form selects nothing while the saved answer is unreadable, so none means "keep it".
        if selected is None and secret_is_unreadable(db, user.id, "onboarding_intent"):
            pass
        elif selected not in _INTENTS:
            raise HTTPException(422, "Choose how you want to start")
        # Older forms and saved accounts have only a storage intent.
        setup_path = form.get("setup_path")
        if setup_path is not None and setup_path not in _SETUP_PATHS:
            raise HTTPException(422, "Choose a setup path")
        if selected is not None:
            store_secret(db, user.id, "onboarding_intent", selected)
        if setup_path is not None:
            store_secret(db, user.id, "onboarding_setup_path", setup_path)
        return RedirectResponse("/plus/onboarding?step=2", status_code=303, headers=_HEADERS)

    @router.post("/onboarding/playback")
    async def save_playback(request: Request, user=Depends(require_user), db=Depends(get_db)):
        form = await _form(request, "provider")
        provider = form.get("provider", "")
        if provider == "":  # "Choose a source", offered while the saved choice is unreadable
            return _render_step(
                request,
                user,
                db,
                step=2,
                error="Choose a playback source before you save. Nothing was changed.",
                status_code=422,
            )
        if provider not in playback_providers.PLAYBACK_PROVIDERS:
            raise HTTPException(422, "Choose a playback source")
        store_secret(db, user.id, playback_providers.PROVIDER_KEY, provider)
        return RedirectResponse(
            "/plus/onboarding?step=2&notice=playback-saved", status_code=303, headers=_HEADERS
        )

    @router.post("/onboarding/connections/{integration}/save")
    async def save_connection(
        integration: str,
        request: Request,
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        _require_integration(integration)
        form = await _form(request, "url", "api_key", "and_test")
        try:
            connections.save_connection(
                db, user.id, integration, url=form.get("url", ""), api_key=form.get("api_key", "")
            )
        except connections.ConnectionInputError as error:
            return _render_step(
                request,
                user,
                db,
                step=2,
                open_id=integration,
                error=str(error),
                status_code=422,
            )
        notice = "saved"
        if form.get("and_test") == "1":
            try:
                await connections.test_connection(db, user.id, integration)
                notice = "tested"
            except connections.ConnectionInputError as error:
                return _render_step(
                    request,
                    user,
                    db,
                    step=2,
                    open_id=integration,
                    error=str(error),
                    status_code=422,
                )
        return RedirectResponse(
            f"/plus/onboarding?step=2&open={quote(integration, safe='')}&notice={notice}",
            status_code=303,
            headers=_HEADERS,
        )

    @router.post("/onboarding/connections/{integration}/test")
    async def test_connection(
        integration: str,
        request: Request,
        user=Depends(require_user),
        db=Depends(get_db),
    ):
        _require_integration(integration)
        await _form(request)
        try:
            await connections.test_connection(db, user.id, integration)
        except connections.ConnectionInputError as error:
            return _render_step(
                request,
                user,
                db,
                step=2,
                open_id=integration,
                error=str(error),
                status_code=422,
            )
        return RedirectResponse(
            f"/plus/onboarding?step=2&open={quote(integration, safe='')}&notice=tested",
            status_code=303,
            headers=_HEADERS,
        )

    @router.post("/onboarding/tracking")
    async def save_tracking(request: Request, user=Depends(require_user), db=Depends(get_db)):
        form = await _form(request, "anilist_username")
        try:
            username = _valid_anilist_username(form.get("anilist_username", ""))
        except ValueError as error:
            return _render_step(request, user, db, step=3, error=str(error), status_code=422)
        notice = "tracking-saved"
        if username:
            from omakase.plus import discover_hub
            from omakase.plus import setup_status as setup_status_mod

            store_secret(db, user.id, "anilist_username", username)
            discover_hub._history.clear()
            await setup_status_mod.verify_anilist_username(db, user.id, username)
        elif not delete_blanked_secret(db, user.id, "anilist_username"):
            notice = "unchanged"
        return RedirectResponse(
            f"/plus/onboarding?step=3&notice={notice}", status_code=303, headers=_HEADERS
        )

    @router.post("/onboarding/finish")
    async def finish(request: Request, user=Depends(require_user), db=Depends(get_db)):
        await _form(request)
        store_secret(db, user.id, "onboarding_completed", "true")
        return RedirectResponse("/plus/home", status_code=303, headers=_HEADERS)

    return router
