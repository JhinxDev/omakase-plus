"""Profile-scoped Home projection shared by web Home and the Apple TV client.

One server-side read model answers three questions for a signed-in profile:

* which single title leads the banner (most recently watched, playable),
* which shelves render, in what order, and which are hidden,
* which cards belong in each Continue Watching shelf.

Nothing here writes watch history. Watch timestamps come only from playback and
watch evidence: accepted watch events, saved playheads and explicit history
rows. Release dates, airing schedules and library sync receipts never enter the
sort key, so a sync cannot promote or demote a shelf card.

Row layout is stored per profile so web and Apple TV read one ordering. The
projection is JSON-serialisable on purpose: the native client consumes the same
dict the web template renders.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from omakase.plus.home_layout import (
    _CARD_KEY_RE as _CARD_KEY_RE,
)
from omakase.plus.home_layout import (
    _LAYOUT_ROW_FIELDS as _LAYOUT_ROW_FIELDS,
)
from omakase.plus.home_layout import (
    _MAX_HIDDEN_CONTINUE as _MAX_HIDDEN_CONTINUE,
)
from omakase.plus.home_layout import (
    _REMOVED_ROW_IDS as _REMOVED_ROW_IDS,
)
from omakase.plus.home_layout import (
    _RESUME_FIELD_LIMIT as _RESUME_FIELD_LIMIT,
)
from omakase.plus.home_layout import (
    _SPOTLIGHT_DOMAINS as _SPOTLIGHT_DOMAINS,
)
from omakase.plus.home_layout import (
    DEFAULT_LAYOUT_IDS as DEFAULT_LAYOUT_IDS,
)
from omakase.plus.home_layout import (
    HOME_ROW_CATALOG as HOME_ROW_CATALOG,
)
from omakase.plus.home_layout import (
    MAX_ROWS as MAX_ROWS,
)
from omakase.plus.home_layout import (
    ROWS_BY_ID as ROWS_BY_ID,
)
from omakase.plus.home_layout import (
    HomeLayoutError as HomeLayoutError,
)
from omakase.plus.home_layout import (
    _layout_entries as _layout_entries,
)
from omakase.plus.home_layout import (
    _normalize_hidden_continue as _normalize_hidden_continue,
)
from omakase.plus.home_layout import (
    _normalize_spotlight_domain as _normalize_spotlight_domain,
)
from omakase.plus.home_layout import (
    _serialize_layout as _serialize_layout,
)
from omakase.plus.home_layout import (
    _unpack_layout as _unpack_layout,
)
from omakase.plus.home_layout import (
    apply_layout_action as apply_layout_action,
)
from omakase.plus.home_layout import (
    default_layout as default_layout,
)
from omakase.plus.home_layout import (
    edit_rows as edit_rows,
)
from omakase.plus.home_layout import (
    hide_continue_card as hide_continue_card,
)
from omakase.plus.home_layout import (
    load_layout as load_layout,
)
from omakase.plus.home_layout import (
    load_spotlight_domain as load_spotlight_domain,
)
from omakase.plus.home_layout import (
    missing_rows as missing_rows,
)
from omakase.plus.home_layout import (
    normalize_layout as normalize_layout,
)
from omakase.plus.home_layout import (
    save_layout as save_layout,
)
from omakase.plus.home_layout import (
    save_spotlight_domain as save_spotlight_domain,
)

MAX_CARD_TITLE = 200

_ISO_HINT = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _filter_hidden_signals(
    signals: list[ContinueSignal], hidden_continue: dict[str, str]
) -> list[ContinueSignal]:
    if not hidden_continue:
        return signals
    kept: list[ContinueSignal] = []
    for signal in signals:
        hidden_at = hidden_continue.get(f"{signal.domain}:{signal.key}")
        if hidden_at is None:
            kept.append(signal)
            continue
        watch_stamp = _stamp(signal.last_watch_at) or ""
        if watch_stamp and watch_stamp > hidden_at:
            kept.append(signal)
    return kept


def removed_continue_keys(
    db,
    *,
    user_id: int,
    domain: str,
    library_id: str,
    personal: bool = True,
    titles: list[dict[str, Any]] | None = None,
) -> set[str]:
    """Card keys this viewer removed from Continue Watching and has not watched since.

    The native library tabs build their own rows, so they ask here for what Home leaves out.
    """
    hidden = load_layout(db, user_id).get("hidden_continue") or {}
    prefix = f"{domain}:"
    removed = {key for key in hidden if key.startswith(prefix)}
    if not removed:
        return set()
    if domain == "anime":
        signals = anime_signals(db, user_id=user_id, titles=titles or [])
    elif domain == "movie":
        signals = movie_signals(db, user_id=user_id, library_id=library_id)
    else:
        signals = tv_signals(db, user_id=user_id, library_id=library_id, personal=personal)
    watched_since = {f"{s.domain}:{s.key}" for s in _filter_hidden_signals(signals, hidden)}
    return {key.removeprefix(prefix) for key in removed - watched_since}


# ---------------------------------------------------------------------------
# Continue Watching fold
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ContinueSignal:
    """One watch or resume observation, already scoped to the viewer.

    ``last_watch_at`` may only be set from watch evidence. Callers must not pass
    an air date, a library sync stamp or a catalogue update time.
    """

    domain: str
    key: str
    title: str
    last_watch_at: str | None = None
    title_id: str = ""
    season: int | None = None
    episode: int | None = None
    next_episode: int | None = None
    next_playable: bool = False
    caught_up: bool = False
    completed: bool = False
    finished_title: bool = False
    position_seconds: float | None = None
    duration_seconds: float | None = None
    resume_percent: int | None = None
    resume_minutes_left: int | None = None
    play_url: str | None = None
    detail_url: str = ""
    landscape: str | None = None
    banner: str | None = None
    poster: str | None = None
    subtitle: str = ""
    meta: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass
class _Fold:
    """Accumulates every observation about one show before one card is built."""

    domain: str
    key: str
    signals: list[ContinueSignal] = field(default_factory=list)

    def absorb(self, signal: ContinueSignal) -> None:
        self.signals.append(signal)


def fold_continue_watching(
    signals: list[ContinueSignal], *, limit: int = 20
) -> dict[str, list[dict[str, Any]]]:
    """Fold many observations into one card per show, newest watch first.

    A catch-up hides the show until the next unwatched episode is playable. When
    the episode arrives the show returns ranked by its own last watch time, so a
    release date or a sync changes nothing about its order.
    """
    folds: dict[tuple[str, str], _Fold] = {}
    for signal in signals:
        if not isinstance(signal, ContinueSignal):
            continue
        if signal.domain not in {"anime", "movie", "tv"}:
            continue
        folds.setdefault((signal.domain, signal.key), _Fold(signal.domain, signal.key)).absorb(
            signal
        )
    cards: list[dict[str, Any]] = []
    hidden: list[dict[str, Any]] = []
    for folded in folds.values():
        card = _card_from_fold(folded)
        if card is None:
            continue
        if card["hidden"]:
            hidden.append(card)
        else:
            cards.append(card)
    cards.sort(key=lambda card: (card["last_watch_at"] or "", card["sort_key"]), reverse=True)
    hidden.sort(key=lambda card: (card["last_watch_at"] or "", card["sort_key"]), reverse=True)
    return {"cards": cards[:limit], "hidden": hidden[:limit]}


def _card_from_fold(folded: _Fold) -> dict[str, Any] | None:
    domain = folded.domain
    usable = [signal for signal in folded.signals if _signal_allowed(signal)]
    if not usable:
        return None
    # Keep the target, metadata, URL and progress bound to one observation.
    lead = max(
        usable,
        key=lambda signal: (
            signal.last_watch_at or "",
            bool(signal.play_url),
            bool(_resume_block(signal)),
        ),
    )
    episode = lead.episode
    season = lead.season
    next_episode = lead.next_episode
    playable_next = lead.next_playable and bool(lead.play_url)
    completed = lead.completed
    resume = _resume_block(lead)
    last_watch = lead.last_watch_at or ""

    if domain == "movie" and lead.finished_title:
        return None
    if lead.caught_up and not playable_next and resume is None:
        return _hidden_card(folded, lead, last_watch, reason="awaiting-next-episode")
    play_url = lead.play_url
    label, action = _play_label(
        domain=domain,
        episode=episode,
        next_episode=next_episode,
        playable_next=playable_next,
        completed=completed,
        resume=resume,
    )
    if play_url is None:
        # Availability without a bound play source stays visible as an overview
        # entry. It never pretends a play control exists.
        label, action = "View episodes", "detail"
    subtitle = _subtitle(
        domain=domain,
        season=season,
        episode=episode,
        next_episode=next_episode,
        playable_next=playable_next,
        lead=lead,
    )
    return {
        "id": f"{domain}-{folded.key}",
        "sort_key": f"{domain}:{folded.key}",
        "domain": domain,
        "key": folded.key,
        "title": _clean_title(lead.title),
        "title_id": lead.title_id or folded.key,
        "subtitle": subtitle,
        "detail_label": _detail_label(resume, completed, playable_next, domain),
        "progress": _progress_block(resume),
        "episode": {
            "season": season,
            "episode": episode,
            "next_episode": next_episode,
            "next_playable": playable_next,
        },
        "play_url": play_url,
        "play_label": label,
        "play_action": action,
        "detail_url": lead.detail_url,
        "artwork": {"landscape": lead.landscape, "banner": lead.banner, "poster": lead.poster},
        "last_watch_at": last_watch,
        "hidden": False,
        # Anime keeps the readiness fields the shared card needs for its
        # series progress label; no other domain duplicates them.
        "anime": lead.meta.get("item") if domain == "anime" else None,
    }


def _hidden_card(
    folded: _Fold, lead: ContinueSignal, last_watch: str, *, reason: str
) -> dict[str, Any]:
    return {
        "id": f"{folded.domain}-{folded.key}",
        "sort_key": f"{folded.domain}:{folded.key}",
        "domain": folded.domain,
        "key": folded.key,
        "title": _clean_title(lead.title),
        "last_watch_at": last_watch,
        "hidden": True,
        "hidden_reason": reason,
    }


def _signal_allowed(signal: ContinueSignal) -> bool:
    """Keep a signal that says anything about watch state.

    A missing watch time is not a reason to drop a title: it simply ranks after
    dated activity. Only a signal with no watch evidence at all is ignored.
    """
    if signal.last_watch_at and not _ISO_HINT.match(signal.last_watch_at):
        return False
    return bool(
        signal.last_watch_at
        or signal.play_url
        or signal.episode
        or signal.position_seconds
        or signal.caught_up
        or signal.completed
    )


def _resume_block(signal: ContinueSignal) -> dict[str, Any] | None:
    position = signal.position_seconds
    duration = signal.duration_seconds
    if position is not None and duration and 0 < position < duration:
        percent = min(99, max(1, round(100 * position / duration)))
        minutes_left = max(0, math.ceil((duration - position) / 60))
        return {
            "position_seconds": round(float(position), 3),
            "duration_seconds": round(float(duration), 3),
            "percent": percent,
            "minutes_left": minutes_left,
            "remaining_label": f"{minutes_left} min left",
            "updated_sort": signal.last_watch_at or "",
        }
    if signal.resume_percent and signal.resume_minutes_left is not None:
        # Library readiness reports a playhead as percent plus time left; that
        # is still saved playback evidence, so it can label the resume.
        return {
            "position_seconds": None,
            "duration_seconds": None,
            "percent": int(signal.resume_percent),
            "minutes_left": int(signal.resume_minutes_left),
            "remaining_label": f"{int(signal.resume_minutes_left)} min left",
            "updated_sort": signal.last_watch_at or "",
        }
    return None


def _progress_block(resume: dict[str, Any] | None) -> dict[str, Any]:
    if resume is None:
        return {
            "percent": None,
            "position_seconds": None,
            "duration_seconds": None,
            "minutes_left": None,
            "remaining_label": "",
        }
    return {
        "percent": resume["percent"],
        "position_seconds": resume["position_seconds"],
        "duration_seconds": resume["duration_seconds"],
        "minutes_left": resume["minutes_left"],
        "remaining_label": resume["remaining_label"],
    }


def _play_label(
    *,
    domain: str,
    episode: int | None,
    next_episode: int | None,
    playable_next: bool,
    completed: bool,
    resume: dict[str, Any] | None,
) -> tuple[str, str]:
    """Return (button label, machine action)."""
    if domain == "movie":
        return ("Resume" if resume else "Play"), ("resume" if resume else "play")
    if resume:
        return f"Resume episode {episode}", "resume"
    if completed and playable_next and next_episode:
        return f"Play episode {next_episode}", "play-next"
    if playable_next and next_episode and not completed:
        return f"Play episode {next_episode}", "play-next"
    if episode:
        return f"Play episode {episode}", "play"
    return "Play", "play"


def _subtitle(
    *,
    domain: str,
    season: int | None,
    episode: int | None,
    next_episode: int | None,
    playable_next: bool,
    lead: ContinueSignal,
) -> str:
    if lead.subtitle:
        return lead.subtitle
    if domain == "movie":
        return "Movie"
    if episode and season:
        return f"S{season} E{episode}"
    if playable_next and next_episode and season:
        return f"S{season} E{next_episode} up next"
    if episode:
        return f"Episode {episode}"
    return ""


def _detail_label(
    resume: dict[str, Any] | None, completed: bool, playable_next: bool, domain: str
) -> str:
    if resume:
        return resume["remaining_label"]
    if domain == "movie":
        return ""
    if completed and playable_next:
        return "Next episode ready"
    return "Up next"


def _clean_title(value: Any) -> str:
    text = re.sub(r"<[^>]*>", "", str(value or "")).strip()
    text = re.sub(r"\s+", " ", text)
    return text[:MAX_CARD_TITLE] or "Untitled"


# ---------------------------------------------------------------------------
# Banner
# ---------------------------------------------------------------------------


def _banner_rank(card: dict[str, Any]) -> tuple[str, str]:
    return card["last_watch_at"], card.get("sort_key", "")


def select_banner_choices(
    rows: list[dict[str, Any]], *, preferred_domain: str | None = None
) -> list[dict[str, Any]]:
    """One newest playable title for each available media type, honoring user domain preference."""
    newest: dict[str, dict[str, Any]] = {}
    for row in rows:
        for card in row.get("cards") or []:
            domain = card.get("domain")
            if domain not in {"anime", "movie", "tv"}:
                continue
            if not card.get("play_url") or not card.get("last_watch_at"):
                continue
            current = newest.get(domain)
            if current is None or _banner_rank(card) > _banner_rank(current):
                newest[domain] = card
    choices = [
        _banner_from_card(card) for card in sorted(newest.values(), key=_banner_rank, reverse=True)
    ]
    preferred = _normalize_spotlight_domain(preferred_domain)
    if preferred:
        idx = next((i for i, item in enumerate(choices) if item.get("domain") == preferred), None)
        if idx is not None and idx > 0:
            choices.insert(0, choices.pop(idx))
    return choices


def select_banner(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Use the newest playable title, then fall back to a title detail."""
    playable = select_banner_choices(rows)
    if playable:
        return playable[0]
    fallback = max(
        (
            card
            for row in rows
            for card in row.get("cards") or []
            if card.get("detail_url") and card.get("last_watch_at") and card.get("episode")
        ),
        key=_banner_rank,
        default=None,
    )
    return _banner_from_card(fallback) if fallback else None


def _banner_from_card(lead: dict[str, Any]) -> dict[str, Any]:
    playable = bool(lead["play_url"])
    view_episodes = lead["detail_url"]
    anime = lead.get("anime") or {}
    if not playable and anime.get("resurfaced") and anime.get("next_episode"):
        view_episodes = f"{view_episodes.split('#', 1)[0]}#episode-{int(anime['next_episode'])}"
    return {
        "domain": lead["domain"],
        "title": lead["title"],
        "title_id": lead["title_id"],
        "key": lead["key"],
        "eyebrow": _banner_eyebrow(lead),
        "media_detail": lead["subtitle"],
        "progress": lead["progress"],
        "play_url": lead["play_url"] if playable else view_episodes,
        "play_label": lead["play_label"] if playable else "View episodes",
        "play_action": lead["play_action"] if playable else "detail",
        "detail_url": lead["detail_url"],
        "artwork": lead["artwork"],
        "last_watch_at": lead["last_watch_at"],
        "neutral": False,
        "series": _series_progress(lead),
    }


def _series_progress(card: dict[str, Any]) -> dict[str, Any] | None:
    """Episode counts for the banner, from the same readiness card as the rail."""
    anime = card.get("anime")
    if not isinstance(anime, dict):
        return None
    total = anime.get("episode_total")
    watched = anime.get("progress_episodes")
    if watched is None or total is None:
        return None
    return {"watched": int(watched), "total": int(total)}


def neutral_banner() -> dict[str, Any]:
    """No active title: a neutral frame that still offers a way forward."""
    return {
        "domain": None,
        "title": "A good story starts here.",
        "title_id": "",
        "key": "",
        "eyebrow": "MADE FOR YOUR NEXT WATCH",
        "media_detail": "",
        "progress": _progress_block(None),
        "play_url": None,
        "play_label": "Browse your library",
        "play_action": "browse",
        "detail_url": "/plus/library",
        "artwork": {"landscape": None, "poster": None},
        "last_watch_at": "",
        "neutral": True,
        "series": None,
    }


def _banner_eyebrow(card: dict[str, Any]) -> str:
    domain = {"anime": "Anime", "movie": "Movies", "tv": "TV Shows"}[card["domain"]]
    episode = card["episode"]
    if card["domain"] == "movie":
        return domain
    if (
        card["play_action"] == "play-next"
        and episode.get("next_playable")
        and episode.get("next_episode")
    ):
        return f"{domain} · Episode {episode['next_episode']} up next"
    if episode.get("episode"):
        return f"{domain} · Episode {episode['episode']}"
    return domain


# ---------------------------------------------------------------------------
# Signals from existing records
# ---------------------------------------------------------------------------


def anime_signals(
    db, *, user_id: int, titles: list[dict[str, Any]], recency=None
) -> list[ContinueSignal]:
    """Build anime signals from library readiness plus accepted watch recency."""
    from omakase.plus.viewing_history import anime_viewing_recency

    recency = (
        recency
        if recency is not None
        else anime_viewing_recency(db, user_id, include_completed=True)
    )
    signals: list[ContinueSignal] = []
    for item in titles:
        progress = int(item.get("progress_episodes") or 0)
        resurfaced = bool(item.get("resurfaced"))
        available = bool(item.get("new_episode_available"))
        caught_up = bool(item.get("caught_up"))
        partial = bool(item.get("partial_playback") or item.get("native_resume_at"))
        episode_total = item.get("episode_total")
        finished_episodes = bool(
            episode_total and int(episode_total) > 0 and progress >= int(episode_total)
        )
        if str(item.get("watch_status") or "") == "completed" and not resurfaced and not partial:
            continue
        if finished_episodes and not resurfaced and not (partial and item.get("episode_resume")):
            continue
        if not (progress > 0 or resurfaced or partial or (caught_up and available)):
            continue
        identity = (int(item["anilist_id"]), int(item.get("season_number") or 0))
        last_watch = max(
            recency.get(identity, "") or "",
            str(item.get("native_resume_at") or ""),
        )
        resume = item.get("episode_resume") or {}
        play_episode = item.get("play_episode") or item.get("next_episode")
        play_url = item.get("play_url")
        starting_next = bool(
            available and play_url and not resume and play_episode == item.get("next_episode")
        )
        title_id = str(item["id"])
        signals.append(
            ContinueSignal(
                domain="anime",
                key=title_id,
                title=str(item.get("title") or ""),
                title_id=title_id,
                last_watch_at=last_watch or None,
                season=int(item.get("season_number") or 0) or None,
                episode=int(play_episode) if play_episode else None,
                next_episode=int(item["next_episode"]) if item.get("next_episode") else None,
                next_playable=starting_next,
                caught_up=caught_up,
                completed=str(item.get("watch_status") or "") == "completed",
                position_seconds=_float_or_none(resume.get("position_seconds")),
                duration_seconds=_float_or_none(resume.get("duration_seconds")),
                resume_percent=resume.get("percent"),
                resume_minutes_left=resume.get("minutes_left"),
                play_url=play_url,
                detail_url=str(item.get("detail_url") or f"/plus/library/{title_id}#overview"),
                landscape=(
                    f"/plus/series/artwork/anime/{title_id}/{int(play_episode)}"
                    if play_episode and title_id.isdigit()
                    else f"/plus/media/{int(item['anilist_id'])}/banner?display=hero-v3"
                ),
                banner=f"/plus/media/{int(item['anilist_id'])}/banner?display=hero-v3",
                poster=f"/plus/media/{int(item['anilist_id'])}/poster",
                meta={"lifecycle": item.get("lifecycle"), "resurface": resurfaced, "item": item},
            )
        )
    return signals


def movie_signals(db, *, user_id: int, library_id: str | None = None) -> list[ContinueSignal]:
    """Movies with a saved playhead, plus the viewer's own last watch time."""
    rows = db.execute(
        """SELECT r.canonical_id, r.position_seconds, r.duration_seconds, r.updated_at,
                  c.title, c.year, c.poster_url, c.backdrop_url,
                  h.status, h.last_viewed_at
           FROM web_playback_resumes AS r
           LEFT JOIN movie_catalog AS c
             ON c.user_id = r.user_id AND c.imdb_id = r.canonical_id
           LEFT JOIN movie_history AS h
             ON h.user_id = r.user_id AND h.imdb_id = r.canonical_id
           WHERE r.user_id = ? AND (? IS NULL OR r.library_id = ?) AND r.domain = 'movie'
             AND c.title IS NOT NULL
           ORDER BY r.updated_at DESC
           LIMIT 200""",
        (user_id, library_id, library_id),
    ).fetchall()
    signals: list[ContinueSignal] = []
    for row in rows:
        imdb_id = str(row["canonical_id"] or "")
        title = str(row["title"] or "").strip()
        if not imdb_id.startswith("tt") or not imdb_id[2:].isdigit() or not title:
            continue
        completed = str(row["status"] or "") == "completed"
        resume_stamp = _stamp_number(row["updated_at"]) or ""
        viewed_stamp = _stamp(row["last_viewed_at"]) or ""
        finished = bool(
            completed
            and (
                not _resumable(row["position_seconds"], row["duration_seconds"])
                or (viewed_stamp and resume_stamp and viewed_stamp >= resume_stamp)
            )
        )
        last_watch = max(viewed_stamp, resume_stamp) or None
        signals.append(
            ContinueSignal(
                domain="movie",
                key=imdb_id,
                title=title,
                title_id=imdb_id,
                last_watch_at=last_watch,
                finished_title=finished,
                completed=completed,
                position_seconds=row["position_seconds"],
                duration_seconds=row["duration_seconds"],
                play_url=None if finished else f"/plus/watch/title/movie/{imdb_id}?play=1",
                detail_url=f"/plus/movies/{imdb_id}",
                landscape=f"/plus/movies/{imdb_id}/artwork?variant=backdrop"
                if row["backdrop_url"]
                else None,
                poster=f"/plus/movies/{imdb_id}/artwork?variant=poster"
                if row["poster_url"]
                else None,
                subtitle=f"Movie · {int(row['year'])}" if row["year"] else "Movie",
                meta={"year": row["year"]},
            )
        )
    return signals


def tv_signals(
    db,
    *,
    user_id: int,
    now: datetime | None = None,
    library_id: str | None = None,
    personal: bool = True,
) -> list[ContinueSignal]:
    """TV signals from saved playheads and explicit watched episodes."""
    moment = (now or datetime.now(UTC)).date().isoformat()
    rows = db.execute(
        """SELECT r.canonical_id, r.season_number, r.episode_number,
                  r.position_seconds, r.duration_seconds, r.updated_at,
                  c.metadata_json, h.status, h.updated_at AS history_updated_at
           FROM web_playback_resumes AS r
           LEFT JOIN tv_catalog AS c
             ON c.user_id = r.user_id AND c.tmdb_id = CAST(r.canonical_id AS INTEGER)
           LEFT JOIN tv_history AS h
             ON h.user_id = r.user_id AND h.tmdb_id = CAST(r.canonical_id AS INTEGER)
           WHERE r.user_id = ? AND (? IS NULL OR r.library_id = ?) AND r.domain = 'tv'
           ORDER BY r.updated_at DESC
           LIMIT 200""",
        (user_id, library_id, library_id),
    ).fetchall()
    tmdb_ids = [
        int(str(row["canonical_id"])) for row in rows if str(row["canonical_id"] or "").isdigit()
    ]
    states = _tv_episode_states(db, user_id=user_id, tmdb_ids=tmdb_ids)
    signals: list[ContinueSignal] = []
    for row in rows:
        tmdb_id = str(row["canonical_id"] or "")
        if not tmdb_id.isdigit():
            continue
        metadata = _json_dict(row["metadata_json"])
        watched, lineup = states.get(int(tmdb_id), ({}, []))
        season, episode = int(row["season_number"]), int(row["episode_number"])
        resume = _resumable(row["position_seconds"], row["duration_seconds"])
        resume_stamp = _stamp_number(row["updated_at"]) or ""
        history_stamp = _stamp(row["history_updated_at"]) or ""
        if str(row["status"] or "") == "completed" and (
            not resume or not resume_stamp or (history_stamp and history_stamp >= resume_stamp)
        ):
            continue
        is_watched = bool(watched.get((season, episode)))
        completed = is_watched
        next_episode = _next_episode(lineup, season, episode, moment=moment) if completed else None
        # Once an episode crosses the completion threshold and a successor exists,
        # advance Continue Watching instead of pinning the trailing credits resume.
        show_resume = resume and not (completed and next_episode is not None)
        play_season, play_episode = next_episode or (season, episode)
        signals.append(
            ContinueSignal(
                domain="tv",
                key=tmdb_id,
                title=str(metadata.get("title") or f"TV {tmdb_id}"),
                title_id=tmdb_id,
                last_watch_at=_stamp_number(row["updated_at"]),
                season=play_season,
                episode=episode,
                next_episode=next_episode[1] if next_episode else None,
                next_playable=next_episode is not None,
                caught_up=completed and next_episode is None and not resume,
                completed=completed and not show_resume,
                position_seconds=row["position_seconds"] if show_resume else None,
                duration_seconds=row["duration_seconds"] if show_resume else None,
                play_url=f"/plus/watch/title/tv/{tmdb_id}/{play_season}/{play_episode}?play=1"
                if not completed or next_episode
                else None,
                detail_url=f"/plus/tv/{tmdb_id}?season={play_season}",
                landscape=f"/plus/series/artwork/tv/{tmdb_id}/{play_season}/{play_episode}",
                banner=f"/plus/tv/{tmdb_id}/artwork?variant=backdrop"
                if metadata.get("backdrop_url")
                else None,
                poster=f"/plus/tv/{tmdb_id}/artwork?variant=poster"
                if metadata.get("poster_url")
                else None,
                subtitle=f"S{play_season} E{play_episode}" + (" up next" if next_episode else ""),
                meta={"status": row["status"]},
            )
        )
    if personal:
        signals.extend(_tv_watched_signals(db, user_id=user_id, moment=moment))
    return signals


def _tv_watched_signals(db, *, user_id: int, moment: str) -> list[ContinueSignal]:
    """Explicitly watched episodes that still have a playable next episode."""
    rows = db.execute(
        """SELECT e.tmdb_id, MAX(e.season_number * 10000 + e.episode_number) AS high_water,
                  MAX(e.updated_at) AS last_change, c.metadata_json, h.status
           FROM tv_episodes AS e
           LEFT JOIN tv_catalog AS c ON c.user_id = e.user_id AND c.tmdb_id = e.tmdb_id
           LEFT JOIN tv_history AS h ON h.user_id = e.user_id AND h.tmdb_id = e.tmdb_id
           WHERE e.user_id = ? AND e.watched = 1 AND e.watch_source IN ('manual','plex')
             AND COALESCE(h.status, 'unwatched') <> 'completed'
           GROUP BY e.tmdb_id
           ORDER BY last_change DESC
           LIMIT 100""",
        (user_id,),
    ).fetchall()
    tmdb_ids = [int(row["tmdb_id"]) for row in rows]
    states = _tv_episode_states(db, user_id=user_id, tmdb_ids=tmdb_ids)
    signals: list[ContinueSignal] = []
    for row in rows:
        tmdb_id = int(row["tmdb_id"])
        high = int(row["high_water"] or 0)
        season, episode = divmod(high, 10000)
        if episode < 1 or season < 1:
            continue
        watched, lineup = states.get(tmdb_id, ({}, []))
        next_episode = _next_episode(lineup, season, episode, moment=moment)
        if next_episode is None:
            # Caught up: the show is hidden until the next episode is playable.
            signals.append(
                ContinueSignal(
                    domain="tv",
                    key=str(tmdb_id),
                    title=str(_json_dict(row["metadata_json"]).get("title") or f"TV {tmdb_id}"),
                    title_id=str(tmdb_id),
                    last_watch_at=_stamp(row["last_change"]),
                    season=season,
                    episode=episode,
                    caught_up=True,
                    completed=True,
                )
            )
            continue
        next_season, next_number = next_episode
        metadata = _json_dict(row["metadata_json"])
        signals.append(
            ContinueSignal(
                domain="tv",
                key=str(tmdb_id),
                title=str(metadata.get("title") or f"TV {tmdb_id}"),
                title_id=str(tmdb_id),
                last_watch_at=_stamp(row["last_change"]),
                season=next_season,
                episode=episode,
                next_episode=next_number,
                next_playable=True,
                completed=True,
                play_url=f"/plus/watch/title/tv/{tmdb_id}/{next_season}/{next_number}?play=1",
                detail_url=f"/plus/tv/{tmdb_id}?season={next_season}",
                landscape=f"/plus/series/artwork/tv/{tmdb_id}/{next_season}/{next_number}",
                banner=f"/plus/tv/{tmdb_id}/artwork?variant=backdrop"
                if metadata.get("backdrop_url")
                else None,
                poster=f"/plus/tv/{tmdb_id}/artwork?variant=poster"
                if metadata.get("poster_url")
                else None,
                subtitle=f"S{next_season} E{next_number} up next",
                meta={"watched": watched.get((season, episode), False)},
            )
        )
    return signals


def _tv_episode_states(db, *, user_id: int, tmdb_ids: list[int]) -> dict[int, tuple[dict, list]]:
    """Batch-load watched flags and playable lineups for many TV shows."""
    from omakase.plus import local_library
    from omakase.plus.providers import playback

    unique_ids = sorted(set(tmdb_ids))
    if not unique_ids:
        return {}
    selection = playback.select(db, user_id)
    local_route = bool(getattr(selection, "local_route", False))
    cloud_route = bool(getattr(selection, "cloud_route", False))

    local_by_show: dict[int, set[tuple[int, int]]] = {}
    if local_route:
        for show_id in unique_ids:
            local_by_show[show_id] = local_library.local_tv_episode_ids(db, user_id, show_id)

    cloud_by_show: dict[int, set[tuple[int, int]]] = {}
    if cloud_route:
        for offset in range(0, len(unique_ids), 200):
            chunk = unique_ids[offset : offset + 200]
            placeholders = ",".join("?" for _ in chunk)
            for row in db.execute(
                f"SELECT title_id, snapshot_json FROM tv_provider_requests "
                f"WHERE user_id = ? AND title_id IN ({placeholders})",
                (user_id, *chunk),
            ).fetchall():
                snap = _json_dict(row["snapshot_json"])
                lib = snap.get("library")
                if isinstance(lib, dict) and lib.get("provider") == "Real-Debrid":
                    cloud_by_show[int(row["title_id"])] = {
                        (int(ep[0]), int(ep[1]))
                        for ep in lib.get("episodes") or ()
                        if isinstance(ep, (list, tuple)) and len(ep) == 2
                    }

    db_rows_by_show: dict[int, dict[tuple[int, int], tuple[bool, bool, str]]] = {}
    for offset in range(0, len(unique_ids), 200):
        chunk = unique_ids[offset : offset + 200]
        placeholders = ",".join("?" for _ in chunk)
        rows = db.execute(
            f"""SELECT tmdb_id, season_number, episode_number, watched, plex_present, metadata_json
               FROM tv_episodes WHERE user_id = ? AND tmdb_id IN ({placeholders})
               ORDER BY tmdb_id, season_number, episode_number""",
            (user_id, *chunk),
        ).fetchall()
        for row in rows:
            show_id = int(row["tmdb_id"])
            key = (int(row["season_number"]), int(row["episode_number"]))
            metadata = _json_dict(row["metadata_json"])
            air_date = str(metadata.get("air_date") or "")
            db_rows_by_show.setdefault(show_id, {})[key] = (
                bool(row["watched"]),
                bool(row["plex_present"]),
                air_date,
            )

    result: dict[int, tuple[dict[tuple[int, int], bool], list[tuple[int, int, str]]]] = {}
    for show_id in unique_ids:
        watched: dict[tuple[int, int], bool] = {}
        lineup: list[tuple[int, int, str]] = []
        ep_map = db_rows_by_show.get(show_id, {})
        local_eps = local_by_show.get(show_id, set())
        cloud_eps = cloud_by_show.get(show_id, set())
        for key in sorted(set(ep_map) | local_eps | cloud_eps):
            is_watched, plex_present, air_date = ep_map.get(key, (False, False, ""))
            watched[key] = is_watched
            in_source = key in local_eps or key in cloud_eps
            present = plex_present or in_source
            if present and not is_watched:
                effective_air_date = air_date or ("0001-01-01" if in_source else "")
            else:
                effective_air_date = ""
            lineup.append((key[0], key[1], effective_air_date))
        result[show_id] = (watched, lineup)
    return result


def _tv_episode_state(db, *, user_id: int, tmdb_id: int):
    """Watched flags plus the playable lineup, ordered by season and episode."""
    return _tv_episode_states(db, user_id=user_id, tmdb_ids=[tmdb_id]).get(tmdb_id, ({}, []))


def _next_episode(
    lineup: list[tuple[int, int, str]], season: int, episode: int, *, moment: str
) -> tuple[int, int] | None:
    """First unwatched, released, present episode after the current position."""
    for number_season, number_episode, air_date in lineup:
        if (number_season, number_episode) <= (season, episode):
            continue
        if not air_date:
            continue
        if air_date > moment:
            continue
        return number_season, number_episode
    return None


# ---------------------------------------------------------------------------
# Projection
# ---------------------------------------------------------------------------


def projection(
    db,
    *,
    user_id: int,
    library_scope=None,
    anime_titles: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build the complete Home read model for one profile."""
    layout_record = load_layout(db, user_id)
    layout = layout_record["rows"]
    hidden_continue = layout_record.get("hidden_continue") or {}
    if anime_titles is None:
        from omakase.plus.product_views import library_titles

        anime_titles = library_titles(db, user_id=user_id, library_scope=library_scope)
    anime = fold_continue_watching(
        _filter_hidden_signals(
            anime_signals(db, user_id=user_id, titles=anime_titles), hidden_continue
        )
    )
    scope_id = library_scope.library_id if library_scope is not None else None
    if scope_id is None:
        personal = db.execute(
            "SELECT library_id FROM personal_libraries WHERE user_id=?", (user_id,)
        ).fetchone()
        scope_id = str(personal[0]) if personal else None
    movies = fold_continue_watching(
        _filter_hidden_signals(
            movie_signals(db, user_id=user_id, library_id=scope_id), hidden_continue
        )
    )
    tv = fold_continue_watching(
        _filter_hidden_signals(
            tv_signals(
                db,
                user_id=user_id,
                now=now,
                library_id=scope_id,
                personal=library_scope is None or library_scope.kind == "personal",
            ),
            hidden_continue,
        )
    )
    by_row = {
        "continue-anime": anime["cards"],
        "continue-movies": movies["cards"],
        "continue-tv": tv["cards"],
        "watchlist": _watchlist_cards(db, user_id=user_id),
        "ready-to-watch": _ready_cards(anime_titles),
        "recently-watched": _recent_cards(db, user_id=user_id),
    }
    rows = []
    for entry in layout:
        if entry["hidden"]:
            continue
        spec = ROWS_BY_ID[entry["id"]]
        items = by_row.get(entry["id"], [])
        rows.append(
            {
                "id": entry["id"],
                "label": spec["label"],
                "kind": spec["kind"],
                "domain": spec["domain"],
                "count": len(items),
                "cards": items,
            }
        )
    banner_choices = select_banner_choices(
        rows, preferred_domain=layout_record.get("spotlight_domain")
    )
    banner = banner_choices[0] if banner_choices else select_banner(rows) or neutral_banner()
    return {
        "profile": {"user_id": user_id},
        "banner": banner,
        "banner_choices": banner_choices,
        "rows": rows,
        "layout": {
            "rows": edit_rows(layout),
            "spotlight_domain": layout_record.get("spotlight_domain"),
            "updated_at": layout_record["updated_at"],
        },
        "addable": missing_rows(layout),
        "hidden": {
            "continue-anime": anime["hidden"],
            "continue-movies": movies["hidden"],
            "continue-tv": tv["hidden"],
        },
        "empty": not any(row["count"] for row in rows),
        "updated_at": layout_record["updated_at"],
    }


# A watchlist anime has no library number, so its card key says which number it carries.
# A bare number is a library number, and would complete whatever show has that one.
_ANILIST_KEY = "anilist:"


def watchlist_item(db, *, user_id: int, domain: str, key: str) -> dict[str, Any] | None:
    """What "Mark as watched" saves for a title that is only on the watchlist."""
    if domain == "anime":
        number = key.removeprefix(_ANILIST_KEY)
        if number == key or not (number.isascii() and number.isdigit() and len(number) <= 10):
            return None
        row = db.execute(
            "SELECT title FROM anilist_plannings WHERE user_id=? AND anilist_id=? "
            "ORDER BY id DESC LIMIT 1",
            (user_id, int(number)),
        ).fetchone()
        if row is None:
            return None
        return {
            "kind": "anime",
            "media_id": int(number),
            "title": row["title"],
            "status": "completed",
        }
    row = db.execute(
        "SELECT media_id, title FROM media_watchlist WHERE user_id=? AND kind=? AND canonical_id=?",
        (user_id, domain, key),
    ).fetchone()
    if row is None:
        return None
    item = {"kind": domain, "media_id": row["media_id"], "title": row["title"]}
    if domain == "movie":
        item["imdb_id"] = key
    return {**item, "status": "completed"}


def _watchlist_cards(db, *, user_id: int) -> list[dict[str, Any]]:
    from omakase.plus.product_views import saved_media_watchlist, saved_watchlist

    entries: list[tuple[str, dict[str, Any]]] = []
    for item in saved_watchlist(db, user_id=user_id)[:20]:
        anilist_id = int(item["anilist_id"])
        entries.append(
            (
                str(item.get("added_at") or ""),
                {
                    "id": f"watchlist-{anilist_id}",
                    "sort_key": f"watchlist:{anilist_id}",
                    "domain": "anime",
                    "key": f"{_ANILIST_KEY}{anilist_id}",
                    "anilist_id": anilist_id,
                    "title": _clean_title(item["title"]),
                    "title_id": str(anilist_id),
                    "subtitle": "On your watchlist",
                    "detail_label": "Not added yet",
                    "watch_status": "planned",
                    "progress": _progress_block(None),
                    "episode": {
                        "season": None,
                        "episode": None,
                        "next_episode": None,
                        "next_playable": False,
                    },
                    "play_url": None,
                    "play_label": "Add to library",
                    "play_action": "detail",
                    "detail_url": f"/plus/catalog/anime/{anilist_id}",
                    "artwork": {
                        "landscape": f"/plus/media/{anilist_id}/banner?display=hero-v3",
                        "poster": f"/plus/media/{anilist_id}/poster",
                    },
                    "last_watch_at": "",
                    "hidden": False,
                },
            )
        )
    for item in saved_media_watchlist(db, user_id=user_id)[:20]:
        kind = str(item["kind"])
        canonical_id = str(item["canonical_id"])
        media_id = item.get("media_id")
        detail_url = (
            f"/plus/movies/{canonical_id}" if kind == "movie" else f"/plus/tv/{canonical_id}"
        )
        fallback_poster = (
            f"/plus/movies/{canonical_id}/artwork"
            if kind == "movie"
            else f"/plus/tv/{canonical_id}/artwork"
        )
        entries.append(
            (
                str(item.get("added_at") or ""),
                {
                    "id": f"watchlist-{kind}-{canonical_id}",
                    "sort_key": f"watchlist:{kind}:{canonical_id}",
                    "domain": kind,
                    "key": canonical_id,
                    "title": _clean_title(item["title"]),
                    "title_id": canonical_id,
                    "tmdb_id": int(media_id) if isinstance(media_id, int) else None,
                    "year": item.get("year") if isinstance(item.get("year"), int) else None,
                    "subtitle": (
                        "Movie · On your watchlist"
                        if kind == "movie"
                        else "TV show · On your watchlist"
                    ),
                    "detail_label": "Saved for later",
                    "watch_status": "planned",
                    "progress": _progress_block(None),
                    "episode": {
                        "season": None,
                        "episode": None,
                        "next_episode": None,
                        "next_playable": False,
                    },
                    "play_url": None,
                    "play_label": "Open movie" if kind == "movie" else "Open TV show",
                    "play_action": "detail",
                    "detail_url": detail_url,
                    "artwork": {
                        "landscape": None,
                        "poster": item.get("poster_url") or fallback_poster,
                    },
                    "last_watch_at": "",
                    "hidden": False,
                },
            )
        )
    entries.sort(key=lambda pair: pair[0], reverse=True)
    return [card for _, card in entries[:20]]


def _ready_cards(titles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cards = []
    for item in titles:
        if item.get("lifecycle") != "ready_to_start":
            continue
        anilist_id = int(item["anilist_id"])
        cards.append(
            {
                "id": f"ready-{item['id']}",
                "sort_key": f"ready:{item['id']}",
                "domain": "anime",
                "key": str(item["id"]),
                "title": _clean_title(item.get("title")),
                "title_id": str(item["id"]),
                "subtitle": str(item.get("lifecycle_label") or "Ready to start"),
                "detail_label": str(item.get("status_label") or ""),
                "progress": _progress_block(None),
                "episode": {
                    "season": int(item.get("season_number") or 0) or None,
                    "episode": item.get("next_episode"),
                    "next_episode": item.get("next_episode"),
                    "next_playable": bool(item.get("play_url")),
                },
                "play_url": item.get("play_url"),
                "play_label": "Play" if item.get("play_url") else "View title",
                "play_action": "play" if item.get("play_url") else "detail",
                "detail_url": f"/plus/library/{int(item['id'])}#overview",
                "artwork": {
                    "landscape": f"/plus/media/{anilist_id}/banner?display=hero-v3",
                    "poster": f"/plus/media/{anilist_id}/poster",
                },
                "last_watch_at": "",
                "hidden": False,
            }
        )
        if len(cards) >= 20:
            break
    return cards


def _recent_cards(db, *, user_id: int) -> list[dict[str, Any]]:
    from omakase.plus.viewing_history import viewing_history

    cards = []
    for item in viewing_history(db, user_id=user_id, limit=12)["items"]:
        artwork = item.get("artwork_url") or item.get("series_artwork_url")
        cards.append(
            {
                "id": f"recent-{item['id']}",
                "sort_key": f"recent:{item['id']}",
                "domain": "anime"
                if item.get("media_type") == "anime"
                else ("movie" if item.get("media_type") == "movie" else "tv"),
                "key": str(item["id"]),
                "title": _clean_title(item.get("title")),
                "title_id": str(item.get("id")),
                "subtitle": str(item.get("status_label") or ""),
                "detail_label": str(item.get("source_label") or ""),
                "progress": _progress_block(None),
                "episode": {
                    "season": item.get("season_number"),
                    "episode": item.get("episode"),
                    "next_episode": None,
                    "next_playable": False,
                },
                "play_url": None,
                "play_label": "View history",
                "play_action": "detail",
                "detail_url": str(item.get("detail_url") or "/plus/activity?view=watch"),
                "artwork": {"landscape": artwork, "poster": item.get("series_artwork_url")},
                "last_watch_at": str(item.get("watched_at") or item.get("recorded_at") or ""),
                "hidden": False,
            }
        )
    return cards


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def _resumable(position: Any, duration: Any) -> bool:
    try:
        start = float(position)
        total = float(duration)
    except (TypeError, ValueError):
        return False
    return 0 < start < total


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _stamp(value: Any) -> str | None:
    if not isinstance(value, str) or not value or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return _iso(parsed)


def _stamp_number(value: Any) -> str | None:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if not 0 < seconds < 4102444800:
        return None
    return _iso(datetime.fromtimestamp(seconds, UTC))


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or len(value) > 2_000_000:
        return {}
    try:
        parsed = json.loads(value)
    except (ValueError, TypeError, RecursionError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
