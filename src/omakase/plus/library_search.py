"""Shared library-aware, typo-tolerant catalog search across Anime, Movies, and TV."""

from __future__ import annotations

import difflib
import html
import json
import re
import unicodedata
from typing import Any

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_REPEAT_ASCII_RE = re.compile(r"([a-zA-Z])\1+")

# Scores of score_title_match that callers rank by.
EXACT_MATCH = 1.0
STARTS_WITH_MATCH = 0.95
CONTAINS_MATCH = 0.92
STRONG_MATCH = 0.87  # The query starts or is in the title, or every word of it is there.


def collapse_repeated_letters(value: str) -> str:
    """Collapse consecutive duplicate ASCII letters to recover common spelling variants."""
    return _REPEAT_ASCII_RE.sub(r"\1", value)


def normalize_text(value: object) -> str:
    """Fold Unicode accents, HTML entities, and punctuation into lowercase tokens."""
    if not isinstance(value, str):
        return ""
    raw = html.unescape(value)
    folded = "".join(
        ch for ch in unicodedata.normalize("NFKD", raw) if not unicodedata.combining(ch)
    )
    return _NON_ALNUM.sub(" ", folded.casefold()).strip()


def _drops_words(value: str) -> bool:
    """True when folding a title dropped another script or a symbol, not just punctuation."""
    return any(
        unicodedata.category(ch)[0] in "LNS" and not (ch.isascii() and ch.isalnum())
        for ch in unicodedata.normalize("NFKD", html.unescape(value))
    )


def score_title_match(query: str, candidates: list[str] | tuple[str, ...]) -> float:
    """Return a deterministic relevance score in [0.0, 1.0] for one title's aliases."""
    q_norm = normalize_text(query)
    if len(q_norm) < 2:
        return 0.0
    q_tokens = q_norm.split()
    q_compact = "".join(q_tokens)
    sig_tokens = [tok for tok in q_tokens if len(tok) >= 2] or q_tokens

    best = 0.0
    for raw in candidates:
        c_norm = normalize_text(raw)
        if not c_norm:
            continue
        if c_norm == q_norm:
            # "∀ Gundam" is not the exact title somebody asked for with "gundam".
            if not _drops_words(raw):
                return EXACT_MATCH
            best = max(best, CONTAINS_MATCH)
            continue
        if c_norm.startswith(q_norm):
            best = max(best, STARTS_WITH_MATCH)
            continue
        if q_norm in c_norm:
            best = max(best, CONTAINS_MATCH)
            continue

        c_tokens = c_norm.split()
        if not c_tokens:
            continue
        token_scores: list[float] = []
        sig_scores: list[float] = []
        for qt in q_tokens:
            top = 0.0
            for ct in c_tokens:
                if qt == ct:
                    top = 1.0
                    break
                if len(qt) >= 3 and ct.startswith(qt):
                    top = max(top, 0.9)
                else:
                    ratio = difflib.SequenceMatcher(None, qt, ct).ratio()
                    if ratio > top:
                        top = ratio
            token_scores.append(top)
            if qt in sig_tokens:
                sig_scores.append(top)

        if len(q_tokens) == 1:
            if token_scores[0] >= 0.78:
                best = max(best, round(token_scores[0] * 0.88, 4))
        else:
            min_sig = min(sig_scores) if sig_scores else 0.0
            avg_all = sum(token_scores) / len(token_scores)
            if min_sig >= 0.65 and avg_all >= 0.78:
                best = max(best, round(0.76 + 0.14 * avg_all, 4))

        if len(q_compact) >= 5:
            c_compact = "".join(c_tokens)
            compact_ratio = difflib.SequenceMatcher(None, q_compact, c_compact).ratio()
            if compact_ratio >= 0.86:
                best = max(best, round(compact_ratio * 0.9, 4))

    return best


def score_card_match(query: str, card: dict[str, Any]) -> float:
    """Score a result card by its title, aliases and synonyms.

    Catalogs tag spin-offs with the main show's short name, so a synonym never counts as
    the exact title: popularity then puts the main show first.
    """
    titles = score_title_match(query, [card["title"], *card.get("aliases", ())])
    synonyms = score_title_match(query, card.get("synonyms", ()))
    return max(titles, min(synonyms, STARTS_WITH_MATCH))


def match_rank(score: float) -> float:
    """Sort key for merged results: exact first, then every strong match alike.

    A title that merely starts with the query must not outrank a well-known one that holds
    it further in ("titan"), so strong matches keep the order their catalog gave them.
    """
    if score >= EXACT_MATCH:
        return EXACT_MATCH
    if score >= STRONG_MATCH:
        return STARTS_WITH_MATCH
    return round(score, 3)


def _parse_json_list(raw: object) -> list[str]:
    if not isinstance(raw, str) or not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, str) and item.strip()]


def search_local_library(
    db, user_id: int, query: str, kind: str = "all", *, limit: int = 8
) -> list[tuple[float, dict[str, Any]]]:
    """Search the owner's local Anime, Movie, and TV library with typo tolerance."""
    if len(normalize_text(query)) < 2 or kind not in {"all", "anime", "movies", "tv"}:
        return []

    matches: list[tuple[float, dict[str, Any]]] = []

    if kind in {"all", "anime"}:
        watch_by_monitor: dict[int, dict[str, Any]] = {}
        watch_by_anilist: dict[int, dict[str, Any]] = {}
        for wrow in db.execute(
            """SELECT w.id, w.monitor_id, w.anilist_id, w.status, w.progress_episodes, w.episode_total,
                      (SELECT e.score_ten FROM watch_events e
                       WHERE e.user_id = w.user_id AND e.watch_entry_id = w.id
                         AND e.disposition = 'accepted' AND e.score_ten IS NOT NULL
                       ORDER BY e.id DESC LIMIT 1) AS rating
               FROM watch_entries w
               WHERE w.user_id = ?
               ORDER BY w.updated_at DESC, w.id DESC""",
            (user_id,),
        ).fetchall():
            wdict = dict(wrow)
            if wdict["monitor_id"] is not None and int(wdict["monitor_id"]) not in watch_by_monitor:
                watch_by_monitor[int(wdict["monitor_id"])] = wdict
            if wdict["anilist_id"] is not None and int(wdict["anilist_id"]) not in watch_by_anilist:
                watch_by_anilist[int(wdict["anilist_id"])] = wdict

        rows = db.execute(
            """SELECT m.id, m.anilist_id, m.title, m.search_titles_json, m.genres_json,
                      m.format, m.expected_episodes, m.active,
                      (SELECT CASE r.status WHEN 'complete' THEN 'removed' ELSE 'removing' END
                       FROM media_title_removals r
                       WHERE r.monitor_id = m.id AND r.user_id = m.user_id
                       ORDER BY r.id DESC LIMIT 1) AS removal
               FROM media_monitors m
               WHERE m.user_id = ?""",
            (user_id,),
        ).fetchall()
        for row in rows:
            aliases = [row["title"], *_parse_json_list(row["search_titles_json"])]
            score = score_title_match(query, aliases)
            if score <= 0.0:
                continue
            monitor_id = int(row["id"])
            anilist_id = int(row["anilist_id"])
            watch = watch_by_monitor.get(monitor_id) or watch_by_anilist.get(anilist_id) or {}
            rating = float(watch["rating"]) if watch.get("rating") is not None else None
            matches.append(
                (
                    score,
                    {
                        "id": anilist_id,
                        "anilist_id": anilist_id,
                        "media_type": "anime",
                        "title": row["title"],
                        "year": None,
                        "format": row["format"] or "TV",
                        "poster_url": f"/plus/media/{anilist_id}/poster",
                        "url": f"/plus/library/{monitor_id}",
                        "watch_status": watch.get("status") or "unknown",
                        "progress": watch.get("progress_episodes"),
                        "episode_total": watch.get("episode_total") or row["expected_episodes"],
                        "rating": rating,
                        "library_id": monitor_id,
                        "library_status": row["removal"]
                        or ("tracking" if row["active"] else "paused"),
                        "genres": _parse_json_list(row["genres_json"]),
                        "description": "",
                    },
                )
            )

    if kind in {"all", "movies"}:
        rows = db.execute(
            """SELECT c.imdb_id, c.tmdb_id, c.title, c.original_title, c.year,
                      c.poster_url, c.overview,
                      h.status AS watch_status, h.rating, h.status_source, h.rating_source,
                      r.state AS request_state, r.code AS request_code
               FROM movie_catalog c
               LEFT JOIN movie_history h ON h.user_id = c.user_id AND h.imdb_id = c.imdb_id
               LEFT JOIN movie_requests r ON r.user_id = c.user_id AND r.imdb_id = c.imdb_id
               WHERE c.user_id = ?
                 AND (
                     (r.imdb_id IS NOT NULL AND COALESCE(r.code, '') <> 'copy_removed')
                     OR (h.imdb_id IS NOT NULL AND (h.status_source != 'none' OR h.rating_source != 'none'))
                     OR EXISTS (
                         SELECT 1 FROM for_you_requests q
                         WHERE q.user_id = c.user_id AND q.kind = 'movie' AND q.title_id = c.imdb_id
                     )
                 )""",
            (user_id,),
        ).fetchall()
        for row in rows:
            aliases = [row["title"]]
            if row["original_title"]:
                aliases.append(row["original_title"])
            score = score_title_match(query, aliases)
            if score <= 0.0:
                continue
            imdb = row["imdb_id"]
            matches.append(
                (
                    score,
                    {
                        "id": imdb,
                        "imdb_id": imdb,
                        "tmdb_id": row["tmdb_id"],
                        "media_type": "movie",
                        "title": row["title"],
                        "year": row["year"],
                        "format": "MOVIE",
                        "poster_url": f"/plus/movies/{imdb}/artwork" if row["poster_url"] else None,
                        "backdrop_url": None,
                        "url": f"/plus/movies/{imdb}",
                        "watch_status": row["watch_status"] or "unknown",
                        "progress": None,
                        "episode_total": None,
                        "rating": float(row["rating"]) if row["rating"] is not None else None,
                        "library_id": imdb,
                        "library_status": row["request_state"]
                        if row["request_state"] and row["request_code"] != "copy_removed"
                        else None,
                        "description": row["overview"] or "",
                        "genres": [],
                    },
                )
            )

    if kind in {"all", "tv"}:
        rows = db.execute(
            """SELECT c.tmdb_id, c.metadata_json,
                      h.status AS watch_status, h.status_source, h.rating,
                      (SELECT COUNT(*) FROM tv_episodes e
                       WHERE e.user_id = c.user_id AND e.tmdb_id = c.tmdb_id AND e.watched = 1) AS watched_episodes
               FROM tv_catalog c
               LEFT JOIN tv_history h ON h.user_id = c.user_id AND h.tmdb_id = c.tmdb_id
               WHERE c.user_id = ?
                 AND (
                     json_extract(c.metadata_json, '$.in_collection') = 1
                     OR EXISTS (
                         SELECT 1 FROM for_you_requests q
                         WHERE q.user_id = c.user_id AND q.kind = 'tv' AND q.title_id = CAST(c.tmdb_id AS TEXT)
                     )
                 )""",
            (user_id,),
        ).fetchall()
        for row in rows:
            try:
                meta = json.loads(row["metadata_json"])
            except (TypeError, ValueError):
                continue
            if not isinstance(meta, dict):
                continue
            title = meta.get("title")
            if not isinstance(title, str) or not title.strip():
                continue
            aliases = [title]
            if isinstance(meta.get("original_title"), str):
                aliases.append(meta["original_title"])
            score = score_title_match(query, aliases)
            if score <= 0.0:
                continue
            tmdb_id = int(row["tmdb_id"])
            matches.append(
                (
                    score,
                    {
                        "id": tmdb_id,
                        "tmdb_id": tmdb_id,
                        "media_type": "tv",
                        "title": title,
                        "year": meta.get("year"),
                        "format": "TV series",
                        "poster_url": f"/plus/tv/{tmdb_id}/artwork"
                        if meta.get("poster_url")
                        else None,
                        "url": f"/plus/tv/{tmdb_id}",
                        "watch_status": row["watch_status"]
                        if row["watch_status"] and row["status_source"] != "none"
                        else "unknown",
                        "progress": int(row["watched_episodes"] or 0) or None,
                        "episode_total": None,
                        "rating": float(row["rating"]) if row["rating"] is not None else None,
                        "library_id": tmdb_id,
                        "description": meta.get("overview") or "",
                        "genres": meta.get("genres") or [],
                    },
                )
            )

    matches.sort(key=lambda entry: (-entry[0], entry[1]["title"].casefold()))
    return matches[:limit]
