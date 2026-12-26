"""Profile-scoped Home shelf layout persistence and validation helpers."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

MAX_ROWS = 12

HOME_ROW_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "continue-anime",
        "label": "Continue Watching Anime",
        "kind": "continue",
        "domain": "anime",
        "default": True,
        "description": "Resume anime you are part way through.",
    },
    {
        "id": "continue-movies",
        "label": "Continue Watching Movies",
        "kind": "continue",
        "domain": "movie",
        "default": True,
        "description": "Movies with a saved playhead.",
    },
    {
        "id": "continue-tv",
        "label": "Continue Watching TV Shows",
        "kind": "continue",
        "domain": "tv",
        "default": True,
        "description": "Resume an episode or play the next one.",
    },
    {
        "id": "watchlist",
        "label": "Watchlist",
        "kind": "watchlist",
        "domain": "anime",
        "default": False,
        "description": "Saved titles waiting to be added.",
    },
    {
        "id": "ready-to-watch",
        "label": "Ready to Watch",
        "kind": "ready",
        "domain": "anime",
        "default": False,
        "description": "Titles verified playable but not started.",
    },
    {
        "id": "recently-watched",
        "label": "Recently Watched",
        "kind": "recent",
        "domain": "all",
        "default": False,
        "description": "The latest accepted watch activity.",
    },
)

ROWS_BY_ID = {row["id"]: row for row in HOME_ROW_CATALOG}
DEFAULT_LAYOUT_IDS: tuple[str, ...] = tuple(row["id"] for row in HOME_ROW_CATALOG if row["default"])
_REMOVED_ROW_IDS = frozenset({"new-episodes", "continue-watching", "for-you"})
_RESUME_FIELD_LIMIT = 4096
_LAYOUT_ROW_FIELDS = ("rows", "spotlight_domain", "hidden_continue")
_SPOTLIGHT_DOMAINS = frozenset({"anime", "movie", "tv"})
# The phone app also offers "Remove from Continue Watching" on its cloud tab.
_CONTINUE_DOMAINS = _SPOTLIGHT_DOMAINS | {"cloud"}
_CARD_KEY_RE = re.compile(r"^[A-Za-z0-9:._-]{1,120}$")
_MAX_HIDDEN_CONTINUE = 48
_ISO_HINT = re.compile(r"^\d{4}-\d{2}-\d{2}")


class HomeLayoutError(ValueError):
    """A layout submission named an unknown shelf or an impossible order."""


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not _ISO_HINT.match(text):
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return _iso_utc(parsed)


def default_layout() -> list[dict[str, Any]]:
    return [{"id": row_id, "hidden": False} for row_id in DEFAULT_LAYOUT_IDS]


def _normalize_spotlight_domain(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    if cleaned == "movies":
        cleaned = "movie"
    return cleaned if cleaned in _SPOTLIGHT_DOMAINS else None


def _normalize_hidden_continue(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    cleaned: list[tuple[str, str]] = []
    for raw_key, raw_stamp in raw.items():
        if not isinstance(raw_key, str) or ":" not in raw_key:
            continue
        domain, _, card_key = raw_key.partition(":")
        if domain not in _CONTINUE_DOMAINS or not _CARD_KEY_RE.fullmatch(card_key):
            continue
        stamp = _stamp_text(raw_stamp)
        if stamp:
            cleaned.append((f"{domain}:{card_key}", stamp))
    cleaned.sort(key=lambda item: item[1], reverse=True)
    return dict(cleaned[:_MAX_HIDDEN_CONTINUE])


def _unpack_layout(raw: Any) -> tuple[Any, str | None, dict[str, str]]:
    if isinstance(raw, str):
        if len(raw) > _RESUME_FIELD_LIMIT:
            return [], None, {}
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return [], None, {}
    if isinstance(raw, dict):
        return (
            raw.get("rows"),
            _normalize_spotlight_domain(raw.get("spotlight_domain")),
            _normalize_hidden_continue(raw.get("hidden_continue")),
        )
    if isinstance(raw, list):
        return raw, None, {}
    return [], None, {}


def _layout_entries(raw: Any) -> list[dict[str, Any]]:
    rows_raw, _, _ = _unpack_layout(raw)
    if not isinstance(rows_raw, list):
        return []
    return [entry for entry in rows_raw if isinstance(entry, dict)]


def normalize_layout(raw: Any) -> list[dict[str, Any]]:
    """Return a complete, deduplicated layout in submission order."""
    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in _layout_entries(raw):
        row_id = entry.get("id")
        if not isinstance(row_id, str) or row_id in seen or row_id not in ROWS_BY_ID:
            continue
        seen.add(row_id)
        ordered.append({"id": row_id, "hidden": bool(entry.get("hidden"))})
    for row_id in DEFAULT_LAYOUT_IDS:
        if row_id not in seen:
            seen.add(row_id)
            ordered.append({"id": row_id, "hidden": False})
    for row in HOME_ROW_CATALOG:
        if row["id"] not in seen:
            ordered.append({"id": row["id"], "hidden": True})
    return ordered[:MAX_ROWS]


def load_spotlight_domain(raw: Any) -> str | None:
    _, domain, _ = _unpack_layout(raw)
    return domain


def load_layout(db, user_id: int) -> dict[str, Any]:
    """Read the stored layout, or the shipped default when none is saved."""
    row = db.execute(
        "SELECT rows_json, revision, updated_at FROM viewer_home_layout WHERE user_id=?",
        (user_id,),
    ).fetchone()
    if row is None:
        return {
            "rows": default_layout(),
            "spotlight_domain": None,
            "hidden_continue": {},
            "revision": 0,
            "updated_at": "",
            "stored": False,
        }
    return {
        "rows": normalize_layout(row["rows_json"]),
        "spotlight_domain": load_spotlight_domain(row["rows_json"]),
        "hidden_continue": _unpack_layout(row["rows_json"])[2],
        "revision": int(row["revision"]),
        "updated_at": str(row["updated_at"] or ""),
        "stored": True,
    }


def _serialize_layout(
    normalized: list[dict[str, Any]],
    spotlight_domain: str | None,
    hidden_continue: dict[str, str] | None = None,
) -> str:
    trimmed_hidden = _normalize_hidden_continue(hidden_continue or {})
    if spotlight_domain is None and not trimmed_hidden:
        return json.dumps(normalized, separators=(",", ":"))
    payload: dict[str, Any] = {"rows": normalized}
    if spotlight_domain is not None:
        payload["spotlight_domain"] = spotlight_domain
    if trimmed_hidden:
        payload["hidden_continue"] = trimmed_hidden
    return json.dumps(payload, separators=(",", ":"))


def save_layout(
    db,
    user_id: int,
    rows: Any,
    *,
    spotlight_domain: str | None = None,
    preserve_spotlight: bool = True,
    hidden_continue: dict[str, str] | None = None,
    preserve_hidden: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Persist one profile's shelf order. Only this profile's row is touched."""
    normalized = normalize_layout(rows)
    if not normalized:
        raise HomeLayoutError("Choose at least one Home shelf")
    if all(entry["hidden"] for entry in normalized):
        raise HomeLayoutError("Keep at least one Home shelf visible")
    existing_layout = (
        load_layout(db, user_id)
        if (
            (spotlight_domain is None and preserve_spotlight)
            or (hidden_continue is None and preserve_hidden)
        )
        else None
    )
    chosen_domain = _normalize_spotlight_domain(spotlight_domain)
    if spotlight_domain is None and preserve_spotlight and existing_layout is not None:
        chosen_domain = existing_layout.get("spotlight_domain")
    chosen_hidden = (
        _normalize_hidden_continue(hidden_continue)
        if hidden_continue is not None
        else (
            existing_layout.get("hidden_continue", {})
            if preserve_hidden and existing_layout
            else {}
        )
    )
    stamp = _iso_utc(now or datetime.now(UTC))
    db.execute(
        """INSERT INTO viewer_home_layout(user_id, rows_json, revision, updated_at)
           VALUES(?,?,1,?)
           ON CONFLICT(user_id) DO UPDATE SET
             rows_json=excluded.rows_json,
             revision=viewer_home_layout.revision+1,
             updated_at=excluded.updated_at""",
        (user_id, _serialize_layout(normalized, chosen_domain, chosen_hidden), stamp),
    )
    db.commit()
    return load_layout(db, user_id)


def save_spotlight_domain(
    db, user_id: int, domain: str | None, *, now: datetime | None = None
) -> str | None:
    """Persist one profile's default Home Spotlight domain without altering shelf order."""
    cleaned = str(domain or "").strip().lower()
    if cleaned == "movies":
        cleaned = "movie"
    if cleaned in {"", "auto"}:
        target: str | None = None
    elif cleaned in _SPOTLIGHT_DOMAINS:
        target = cleaned
    else:
        raise HomeLayoutError("Unsupported Home spotlight domain")
    current = load_layout(db, user_id)
    save_layout(
        db,
        user_id,
        current["rows"],
        spotlight_domain=target,
        preserve_spotlight=False,
        hidden_continue=current.get("hidden_continue"),
        preserve_hidden=False,
        now=now,
    )
    return target


def hide_continue_card(
    db, user_id: int, *, domain: str, card_id: str, now: datetime | None = None
) -> dict[str, Any]:
    """Hide one Continue Watching card without deleting its files or history."""
    cleaned_domain = str(domain or "").strip().lower()
    if cleaned_domain == "movies":
        cleaned_domain = "movie"
    cleaned_key = str(card_id or "").strip()
    if cleaned_domain not in _CONTINUE_DOMAINS or not _CARD_KEY_RE.fullmatch(cleaned_key):
        raise HomeLayoutError("Choose a valid Continue Watching item")
    current = load_layout(db, user_id)
    hidden = dict(current.get("hidden_continue") or {})
    stamp = _iso_utc(now or datetime.now(UTC))
    hidden[f"{cleaned_domain}:{cleaned_key}"] = stamp
    return save_layout(
        db,
        user_id,
        current["rows"],
        spotlight_domain=current.get("spotlight_domain"),
        preserve_spotlight=False,
        hidden_continue=hidden,
        preserve_hidden=False,
        now=now,
    )


def show_continue_card(db, user_id: int, *, domain: str, card_id: str) -> None:
    """Undo ``hide_continue_card`` for a title its viewer is watching again."""
    current = load_layout(db, user_id)
    hidden = dict(current.get("hidden_continue") or {})
    if hidden.pop(f"{domain}:{card_id}", None) is None:
        return
    save_layout(
        db,
        user_id,
        current["rows"],
        spotlight_domain=current.get("spotlight_domain"),
        preserve_spotlight=False,
        hidden_continue=hidden,
        preserve_hidden=False,
    )


def apply_layout_action(
    current: list[dict[str, Any]], action: str, target: str
) -> list[dict[str, Any]]:
    """Apply one Edit Home control. Used when JavaScript is unavailable."""
    rows = normalize_layout(current)
    if action == "reset":
        return default_layout()
    index = next((number for number, row in enumerate(rows) if row["id"] == target), None)
    if action == "add":
        if target in ROWS_BY_ID and index is not None:
            rows[index]["hidden"] = False
        return rows
    if index is None:
        raise HomeLayoutError("That Home shelf is not on this profile")
    if action == "remove":
        rows[index]["hidden"] = True
    elif action == "move-up":
        if index == 0:
            raise HomeLayoutError("That shelf is already first")
        rows[index - 1], rows[index] = rows[index], rows[index - 1]
    elif action == "move-down":
        if index == len(rows) - 1:
            raise HomeLayoutError("That shelf is already last")
        rows[index + 1], rows[index] = rows[index], rows[index + 1]
    else:
        raise HomeLayoutError("That Home edit is not supported")
    return rows


def edit_rows(layout: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Describe the layout for the Edit Home dialog, catalogue order preserved."""
    view = []
    for index, entry in enumerate(layout):
        spec = ROWS_BY_ID[entry["id"]]
        view.append(
            {
                "id": entry["id"],
                "label": spec["label"],
                "description": spec["description"],
                "kind": spec["kind"],
                "hidden": entry["hidden"],
                "position": index + 1,
                "first": index == 0,
                "last": index == len(layout) - 1,
            }
        )
    return view


def missing_rows(layout: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shelves hidden from this profile, offered as Add back."""
    present = {entry["id"] for entry in layout if not entry["hidden"]}
    return [
        {"id": row["id"], "label": row["label"], "description": row["description"]}
        for row in HOME_ROW_CATALOG
        if row["id"] not in present
    ]
