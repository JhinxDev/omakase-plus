"""Single source of truth for per-user setup readiness and AniList verification.

All returned payloads are strictly secret-free and safe for HTML templates,
authenticated JSON endpoints, local agent CLI output, and MCP tools.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Any

import httpx
from cryptography.exceptions import InvalidTag

from omakase.plus import connections, master_key
from omakase.plus.anilist import API_URL as _ANILIST_ENDPOINT
from omakase.plus.outbound import OutboundError, pin_destination
from omakase.plus.providers import playback as playback_providers
from omakase.plus.secrets import read_secret
from omakase.plus.tmdb import host_tmdb_api_key
from omakase.plus.update_service import checks_enabled as update_checks_enabled
from omakase.plus.web_playback_navigation import enabled as web_player_enabled

_ANILIST_QUERY = """
query ($name: String) {
  User(name: $name) {
    id
    name
    statistics {
      anime {
        count
      }
    }
  }
  MediaListCollection(userName: $name, type: ANIME, perChunk: 1, chunk: 1) {
    hasNextChunk
    lists {
      name
    }
  }
}
""".strip()

_LABELS = {
    "connected": "Connected",
    "needs_attention": "Needs attention",
    "not_connected": "Not connected",
    "disabled_by_host": "Off on this host",
}
_CHIP_CLASSES = {
    "connected": "status-good",
    "needs_attention": "status-warn",
    "not_connected": "status-neutral",
    "disabled_by_host": "status-neutral",
}
# A value is stored, but this process has no key that can decrypt it.
_UNREADABLE_LABEL = "Saved, unreadable"
_UNLOCKS = {
    "realdebrid": "Direct cloud streaming and cached media lookup.",
    "tmdb": "Movie and TV search, metadata, and artwork with no media server.",
    "seerr": "Optional movie/TV requests (Seerr requires Plex, Jellyfin, or Emby).",
    "prowlarr": "Release indexer search across anime, movies, and TV.",
    "qbittorrent": "Local torrent downloads behind your VPN.",
    "radarr": "Automated movie intake onto local storage.",
    "sonarr": "Automated TV episode intake onto local storage.",
    "plex": "Optional Plex library sync and external playback.",
    "riven": "Optional cloud intake orchestrator for movies and TV.",
}


def _iso_now(now: datetime | None = None) -> str:
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return stamp.isoformat(timespec="seconds").replace("+00:00", "Z")


def _fingerprint(username: str) -> str:
    return hashlib.sha256(f"anilist\0{username.strip().casefold()}".encode()).hexdigest()


def _private_catalog_allowed() -> bool:
    return os.getenv("OMAKASE_ALLOW_PRIVATE_CATALOG_URLS", "").strip().casefold() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _save_anilist_receipt(db, user_id: int, username: str, receipt: dict[str, Any]) -> None:
    db.execute(
        "INSERT INTO user_connection_health(user_id,integration,fingerprint,health_json,checked_at) "
        "VALUES (?,?,?,?,?) "
        "ON CONFLICT(user_id,integration) DO UPDATE SET "
        "fingerprint=excluded.fingerprint,health_json=excluded.health_json,checked_at=excluded.checked_at",
        (
            user_id,
            "anilist_username",
            _fingerprint(username),
            json.dumps(receipt, separators=(",", ":")),
            receipt["checked_at"],
        ),
    )
    db.commit()


def _read_anilist_receipt(db, user_id: int, username: str) -> dict[str, Any] | None:
    try:
        row = db.execute(
            "SELECT fingerprint, health_json FROM user_connection_health "
            "WHERE user_id=? AND integration='anilist_username'",
            (user_id,),
        ).fetchone()
    except Exception:
        return None
    if not row or row["fingerprint"] != _fingerprint(username):
        return None
    try:
        parsed = json.loads(row["health_json"])
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


async def verify_anilist_username(
    db,
    user_id: int,
    username: str,
    *,
    transport=None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verify a public AniList username against AniList GraphQL and persist the receipt."""
    cleaned = (username or "").strip()
    checked_at = _iso_now(now)
    if not cleaned:
        return {
            "state": "not_connected",
            "code": "empty",
            "label": _LABELS["not_connected"],
            "chip_class": _CHIP_CLASSES["not_connected"],
            "detail": "Add your AniList username to power For You recommendations and watched filtering.",
            "username": "",
            "canonical_name": "",
            "anime_count": None,
            "checked_at": checked_at,
        }

    def _result(
        state: str, code: str, detail: str, *, canonical: str = "", count: int | None = None
    ):
        payload = {
            "state": state,
            "code": code,
            "label": _LABELS[state],
            "chip_class": _CHIP_CLASSES[state],
            "detail": detail,
            "username": cleaned,
            "canonical_name": canonical or cleaned,
            "anime_count": count,
            "checked_at": checked_at,
        }
        try:
            _save_anilist_receipt(db, user_id, cleaned, payload)
        except Exception:
            pass
        return payload

    try:
        destination = await pin_destination(_ANILIST_ENDPOINT, transport=transport)
    except OutboundError:
        return _result(
            "needs_attention",
            "transport_error",
            "Could not reach AniList right now. Saved your username; test again in a moment.",
        )

    try:
        async with asyncio.timeout(6.0):
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(5.0, connect=3.0),
                follow_redirects=False,
                trust_env=False,
                transport=transport,
            ) as client:
                response = await client.post(
                    destination.base_url,
                    json={"query": _ANILIST_QUERY, "variables": {"name": cleaned}},
                    headers={
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                        "Host": destination.host_header,
                    },
                    extensions={"sni_hostname": destination.sni_hostname},
                )
    except (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException):
        return _result(
            "needs_attention",
            "timeout",
            "AniList took too long to respond. Saved your username; test again shortly.",
        )
    except httpx.HTTPError:
        return _result(
            "needs_attention",
            "transport_error",
            "Could not reach AniList right now. Saved your username; test again in a moment.",
        )

    if response.status_code == 429:
        return _result(
            "needs_attention",
            "rate_limited",
            "AniList temporarily rate-limited verification. Saved your username; test again in a minute.",
        )
    try:
        body = response.json()
    except (ValueError, UnicodeError):
        return _result(
            "needs_attention",
            "invalid_response",
            "AniList returned an unexpected response. Try testing again shortly.",
        )

    errors = body.get("errors") if isinstance(body, dict) else None
    error_messages = " ".join(
        str(item.get("message") or "") for item in (errors or []) if isinstance(item, dict)
    ).casefold()
    error_statuses = {item.get("status") for item in (errors or []) if isinstance(item, dict)}

    if response.status_code == 404 or "not found" in error_messages:
        data = body.get("data") if isinstance(body, dict) else None
        user_obj = data.get("User") if isinstance(data, dict) else None
        if user_obj is None:
            return _result(
                "needs_attention",
                "not_found",
                f"No AniList user named '{cleaned}' was found. Check the spelling and try again.",
            )
    if 429 in error_statuses:
        return _result(
            "needs_attention",
            "rate_limited",
            "AniList temporarily rate-limited verification. Saved your username; test again in a minute.",
        )
    if response.status_code not in {200, 404} and not isinstance(
        (body.get("data") if isinstance(body, dict) else None), dict
    ):
        return _result(
            "needs_attention",
            "unavailable",
            "AniList is temporarily unavailable. Saved your username; test again shortly.",
        )

    data = body.get("data") if isinstance(body, dict) else None
    user_obj = data.get("User") if isinstance(data, dict) else None
    if not isinstance(user_obj, dict) or not user_obj.get("name"):
        return _result(
            "needs_attention",
            "not_found",
            f"No AniList user named '{cleaned}' was found. Check the spelling and try again.",
        )

    canonical_name = str(user_obj["name"])
    count_raw = ((user_obj.get("statistics") or {}).get("anime") or {}).get("count")
    anime_count = int(count_raw) if isinstance(count_raw, int) and count_raw >= 0 else None

    if (
        "private" in error_messages
        or 403 in error_statuses
        or (data.get("MediaListCollection") is None and errors)
    ):
        return _result(
            "needs_attention",
            "private_list",
            f"Found '{canonical_name}' on AniList, but their anime list is private. "
            "Make the list public on AniList or connect AniList OAuth in Watch History.",
            canonical=canonical_name,
            count=anime_count,
        )

    count_text = f" · {anime_count} anime on your list" if anime_count is not None else ""
    return _result(
        "connected",
        "connected",
        f"Connected as {canonical_name}{count_text} (read-only for For You and watched filtering).",
        canonical=canonical_name,
        count=anime_count,
    )


def _read_saved(db, user_id: int, key: str) -> tuple[str, bool]:
    """Return ``(value, unreadable)`` so a saved secret is never reported as missing."""
    try:
        return read_secret(db, user_id, key) or "", False
    except (InvalidTag, ValueError):
        return "", True


def saved_anilist_status(db, user_id: int) -> dict[str, Any]:
    """Read the user's current AniList state without making any network request."""
    oauth, oauth_unreadable = _read_saved(db, user_id, "anilist_oauth_token")
    saved_name, name_unreadable = _read_saved(db, user_id, "anilist_username")
    username = saved_name.strip()
    if oauth_unreadable or (name_unreadable and not oauth):
        item, again = (
            ("sign-in", "sign in again") if oauth_unreadable else ("username", "save it again")
        )
        return {
            "mode": "oauth" if oauth_unreadable else "username",
            "state": "needs_attention",
            "code": "unreadable",
            "label": _UNREADABLE_LABEL,
            "chip_class": _CHIP_CLASSES["needs_attention"],
            "detail": (
                f"Your AniList {item} is saved but cannot be read with the current encryption key. "
                f"Check that OMAKASE_PLUS_MASTER_KEY matches the key used to save it, or {again}."
            ),
            "username": username,
            "canonical_name": username,
            "anime_count": None,
            "checked_at": None,
            "fix_url": "/plus/settings/tracking"
            if oauth_unreadable
            else "/plus/settings/preferences",
        }
    if oauth:
        return {
            "mode": "oauth",
            "state": "connected",
            "code": "oauth_connected",
            "label": "Connected (sign-in)",
            "chip_class": _CHIP_CLASSES["connected"],
            "detail": (
                "AniList sign-in is active. Omakase reads your history for For You "
                "and writes completed watch progress back to AniList."
            ),
            "username": username,
            "canonical_name": username,
            "anime_count": None,
            "checked_at": None,
            "fix_url": "/plus/settings/tracking",
        }
    if not username:
        return {
            "mode": "none",
            "state": "not_connected",
            "code": "not_connected",
            "label": _LABELS["not_connected"],
            "chip_class": _CHIP_CLASSES["not_connected"],
            "detail": (
                "Enter your AniList username for read-only For You recommendations and "
                "watched filtering, or sign in with AniList OAuth under Watch History to sync progress back."
            ),
            "username": "",
            "canonical_name": "",
            "anime_count": None,
            "checked_at": None,
            "fix_url": "/plus/settings/preferences",
        }
    receipt = _read_anilist_receipt(db, user_id, username)
    if receipt is not None:
        state = receipt.get("state") if receipt.get("state") in _LABELS else "needs_attention"
        return {
            "mode": "username",
            "state": state,
            "code": str(receipt.get("code") or state),
            "label": _LABELS[state],
            "chip_class": _CHIP_CLASSES[state],
            "detail": str(receipt.get("detail") or ""),
            "username": username,
            "canonical_name": str(receipt.get("canonical_name") or username),
            "anime_count": receipt.get("anime_count"),
            "checked_at": receipt.get("checked_at"),
            "fix_url": "/plus/settings/preferences",
        }
    return {
        "mode": "username",
        "state": "needs_attention",
        "code": "unverified",
        "label": "Not verified yet",
        "chip_class": _CHIP_CLASSES["needs_attention"],
        "detail": (
            f"Username '{username}' is saved. Click Test connection to confirm AniList can read your list."
        ),
        "username": username,
        "canonical_name": username,
        "anime_count": None,
        "checked_at": None,
        "fix_url": "/plus/settings/preferences",
    }


def saved_ai_status(db, user_id: int) -> dict[str, Any]:
    """Return secret-free AI provider readiness for Recommendations."""
    backend, backend_unreadable = _read_saved(db, user_id, "llm_backend")
    api_key, key_unreadable = _read_saved(db, user_id, "llm_api_key")
    provider = backend or "openai"
    if backend_unreadable or key_unreadable:
        return {
            "provider": "" if backend_unreadable else provider,
            "state": "needs_attention",
            "label": _UNREADABLE_LABEL,
            "chip_class": _CHIP_CLASSES["needs_attention"],
            "detail": (
                "Your AI settings are saved but cannot be read with the current encryption key. "
                "Check that OMAKASE_PLUS_MASTER_KEY matches the key used to save them, "
                "or save them again."
            ),
            "fix_url": "/plus/settings/ai",
        }
    if api_key:
        return {
            "provider": provider,
            "state": "connected",
            "label": "Key saved",
            "chip_class": _CHIP_CLASSES["connected"],
            "detail": (
                f"API key saved for {provider.title()}. Used when you ask Omakase for an AI "
                "personalized menu. Standard For You rows use your AniList history directly."
            ),
            "fix_url": "/plus/settings/ai",
        }
    return {
        "provider": provider,
        "state": "not_connected",
        "label": _LABELS["not_connected"],
        "chip_class": _CHIP_CLASSES["not_connected"],
        "detail": (
            "Optional. Needed only for the AI personalized menu; standard For You shelves "
            "work from your AniList history alone."
        ),
        "fix_url": "/plus/settings/ai",
    }


def _normalize_connection_state(raw_state: str) -> str:
    if raw_state == "connected":
        return "connected"
    if raw_state in {
        "degraded",
        "error",
        "rate_limited",
        "configured",
        "incomplete",
        "unreadable",
    }:
        return "needs_attention"
    return "not_connected"


def _saved_settings_status(db, user_id: int) -> dict[str, Any]:
    """Whether everything this account saved can be read. Names only, never a value."""
    found = master_key.unreadable_settings(db, user_id)
    return {
        "state": "needs_attention" if found else "connected",
        "code": "unreadable" if found else "readable",
        "label": _UNREADABLE_LABEL if found else "Readable",
        "detail": found.explanation if found else "Every saved setting can be read.",
        "unreadable": list(found.items) if found else [],
        "background_work_paused": bool(found and found.pauses_background_work),
        "fix_url": master_key.SETTINGS_URL,
    }


def build_setup_status(db, user_id: int) -> dict[str, Any]:
    """Return a complete, secret-free readiness snapshot for UI, API, CLI, and MCP."""
    selection = playback_providers.select(db, user_id)
    player_on = web_player_enabled()
    private_urls_on = _private_catalog_allowed()
    env_tmdb_set = bool(host_tmdb_api_key())
    anilist = saved_anilist_status(db, user_id)
    ai = saved_ai_status(db, user_id)

    conn_rows: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for card in connections.connection_cards(db, user_id):
        health = card.get("health") or {}
        raw_state = str(health.get("state") or "disconnected")
        norm_state = _normalize_connection_state(raw_state)
        detail = str(health.get("detail") or "")
        if card["id"] == "tmdb" and norm_state == "not_connected" and env_tmdb_set:
            norm_state = "connected"
            detail = "Host TMDB key (OMAKASE_TMDB_API_KEY) is active."
        row = {
            "id": card["id"],
            "name": card["name"],
            "state": norm_state,
            "raw_state": raw_state,
            "label": _UNREADABLE_LABEL if raw_state == "unreadable" else _LABELS[norm_state],
            "chip_class": _CHIP_CLASSES[norm_state],
            "detail": detail,
            "unlocks": _UNLOCKS.get(card["id"], card.get("purpose", "")),
            "checked_at": health.get("checked_at"),
            "fix_url": f"/plus/settings/connections#connection-{card['id']}",
        }
        conn_rows.append(row)
        by_id[card["id"]] = row

    unreadable = {name for name, row in by_id.items() if row["raw_state"] == "unreadable"}
    catalog_ready = (
        by_id.get("tmdb", {}).get("state") == "connected"
        or by_id.get("seerr", {}).get("state") == "connected"
        # The host key answers while the account's own one cannot be read.
        or (env_tmdb_set and "tmdb" in unreadable)
    )
    catalog_state, catalog_label, catalog_detail = (
        "connected",
        _LABELS["connected"],
        "TMDB or Seerr is ready for movie and TV search.",
    )
    if not catalog_ready and unreadable & {"tmdb", "seerr"}:
        catalog_state, catalog_label, catalog_detail = (
            "needs_attention",
            _UNREADABLE_LABEL,
            "Your saved TMDB or Seerr connection cannot be read. Nothing was deleted.",
        )
    elif not catalog_ready:
        catalog_state, catalog_label, catalog_detail = (
            "not_connected",
            _LABELS["not_connected"],
            "Add a free TMDB API key (no media server needed) or connect Seerr.",
        )

    playback_ready = bool(selection.provider is not None and selection.provider.linked(db, user_id))
    playback_state, playback_label, playback_detail = (
        "not_connected",
        _LABELS["not_connected"],
        "Connect Real-Debrid, local storage, or Plex.",
    )
    if playback_ready:
        playback_state, playback_label, playback_detail = (
            "connected",
            selection.label,
            f"Active source: {selection.label}.",
        )
    elif selection.unreadable:
        playback_state, playback_label, playback_detail = (
            "needs_attention",
            _UNREADABLE_LABEL,
            f"{selection.reason} Nothing was deleted.",
        )
    if not player_on:
        web_player_item = {
            "id": "web_player",
            "title": "In-browser player",
            "state": "disabled_by_host",
            "label": _LABELS["disabled_by_host"],
            "chip_class": _CHIP_CLASSES["disabled_by_host"],
            "detail": "Set OMAKASE_PLUS_WEB_PLAYER_ENABLED=true and run docker compose up -d to play in the browser.",
            "href": "/plus/settings/connections",
        }
    else:
        web_player_item = {
            "id": "web_player",
            "title": "In-browser player",
            "state": "connected",
            "label": "Enabled",
            "chip_class": _CHIP_CLASSES["connected"],
            "detail": "Browser playback is enabled on this host.",
            "href": "/plus/settings/connections",
        }

    checklist = [
        {
            "id": "playback",
            "title": "Playback source",
            "state": playback_state,
            "label": playback_label,
            "chip_class": _CHIP_CLASSES[playback_state],
            "detail": playback_detail,
            "href": "/plus/settings/connections#connection-playback-source",
        },
        web_player_item,
        {
            "id": "catalog",
            "title": "Movie & TV search",
            "state": catalog_state,
            "label": catalog_label,
            "chip_class": _CHIP_CLASSES[catalog_state],
            "detail": catalog_detail,
            "href": "/plus/settings/connections#connection-tmdb",
        },
        {
            "id": "anilist",
            "title": "AniList history",
            "state": anilist["state"],
            "label": anilist["label"],
            "chip_class": anilist["chip_class"],
            "detail": anilist["detail"],
            "href": anilist["fix_url"],
        },
        {
            "id": "ai",
            "title": "AI picks (optional)",
            "state": ai["state"],
            "label": ai["label"],
            "chip_class": ai["chip_class"],
            "detail": ai["detail"],
            "href": ai["fix_url"],
        },
    ]

    return {
        "schema_version": "omakase-setup-status-v1",
        "saved_settings": _saved_settings_status(db, user_id),
        "playback": {
            "provider": playback_providers.saved_choice(db, user_id),
            "active_label": selection.label,
            "direct_playback": bool(selection.direct_playback_route),
            "web_player_enabled": player_on,
            "private_catalog_urls_allowed": private_urls_on,
            "update_checks_enabled": update_checks_enabled(),
        },
        "anilist": anilist,
        "ai": ai,
        "connections": conn_rows,
        "checklist": checklist,
    }
