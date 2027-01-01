"""Saved anime, movie, TV, and unified Watchlist view models."""

from __future__ import annotations

import sqlite3
from typing import Any


def saved_media_watchlist(
    db,
    *,
    user_id: int,
    kind: str | None = None,
    query: str = "",
) -> list[dict[str, Any]]:
    """Locally saved movie and TV watchlist picks awaiting later viewing or request."""
    if kind is not None and kind not in {"movie", "tv"}:
        raise ValueError("Unsupported media watchlist kind.")
    where = "w.user_id = ?"
    params: list[Any] = [user_id]
    if kind is not None:
        where += " AND w.kind = ?"
        params.append(kind)
    try:
        rows = db.execute(
            f"""SELECT w.kind,
                       w.canonical_id,
                       w.media_id,
                       w.title,
                       COALESCE(
                           w.poster_url,
                           mc.poster_url,
                           json_extract(tc.metadata_json, '$.poster_url')
                       ) AS poster_url,
                       COALESCE(
                           mc.backdrop_url,
                           json_extract(tc.metadata_json, '$.backdrop_url')
                       ) AS backdrop_url,
                       COALESCE(
                           w.year,
                           mc.year,
                           json_extract(tc.metadata_json, '$.year')
                       ) AS year,
                       w.added_at
                  FROM media_watchlist AS w
                  LEFT JOIN movie_catalog AS mc
                    ON w.kind = 'movie' AND mc.user_id = w.user_id AND mc.imdb_id = w.canonical_id
                  LEFT JOIN movie_history AS mh
                    ON w.kind = 'movie' AND mh.user_id = w.user_id AND mh.imdb_id = w.canonical_id
                  LEFT JOIN tv_catalog AS tc
                    ON w.kind = 'tv' AND tc.user_id = w.user_id AND tc.tmdb_id = w.media_id
                  LEFT JOIN tv_history AS th
                    ON w.kind = 'tv' AND th.user_id = w.user_id AND th.tmdb_id = w.media_id
                 WHERE {where}
                   AND (w.kind != 'movie' OR COALESCE(mh.status, 'unwatched') NOT IN ('watching', 'completed', 'dropped'))
                   AND (w.kind != 'tv' OR COALESCE(th.status, 'unwatched') NOT IN ('watching', 'completed', 'dropped'))
                   AND NOT EXISTS (
                       SELECT 1 FROM recommendation_feedback AS rf
                        WHERE rf.user_id = w.user_id
                          AND rf.source = w.kind
                          AND w.media_id IS NOT NULL
                          AND rf.media_id = w.media_id
                          AND rf.feedback_type IN ('not_for_me', 'already_watched')
                   )
                 ORDER BY w.added_at DESC, w.id DESC
                 LIMIT 100""",
            tuple(params),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    text = query.strip().casefold()
    items = []
    for row in rows:
        item = dict(row)
        if text and text not in str(item["title"]).casefold():
            continue
        items.append(item)
    return items


def remove_media_watchlist(db, *, user_id: int, kind: str, canonical_id: str) -> bool:
    """Remove a saved movie or TV title from the local watchlist."""
    if kind not in {"movie", "tv"} or not canonical_id:
        return False
    try:
        cursor = db.execute(
            "DELETE FROM media_watchlist WHERE user_id = ? AND kind = ? AND canonical_id = ?",
            (user_id, kind, canonical_id),
        )
        db.commit()
        return cursor.rowcount > 0
    except sqlite3.OperationalError:
        return False


def unified_watchlist(
    db,
    *,
    user_id: int,
    kind: str = "all",
    query: str = "",
    saved_watchlist_fn=None,
    cached_synopsis_fn=None,
) -> list[dict[str, Any]]:
    """Merged Anime, Movie, and TV Watchlist items sorted newest first."""
    from omakase.plus import for_you, product_views

    fetch_anime = saved_watchlist_fn or product_views.saved_watchlist
    fetch_synopsis = cached_synopsis_fn or product_views.cached_synopsis

    clean_kind = str(kind or "all").strip().lower()
    if clean_kind == "movies":
        clean_kind = "movie"
    if clean_kind not in {"all", "anime", "movie", "tv"}:
        clean_kind = "all"

    items: list[dict[str, Any]] = []
    if clean_kind in {"all", "anime"}:
        for row in fetch_anime(db, user_id=user_id, query=query):
            anilist_id = int(row["anilist_id"])
            syn = fetch_synopsis(db, anilist_id)
            req = None
            try:
                req = for_you.request_status(db, user_id, "anime", anilist_id)
            except Exception:
                req = None
            items.append(
                {
                    "kind": "anime",
                    "kind_label": "Anime",
                    "canonical_id": str(anilist_id),
                    "media_id": anilist_id,
                    "title": str(row["title"]),
                    "year": None,
                    "summary": syn.get("description_preview") or "",
                    "poster_url": f"/plus/media/{anilist_id}/poster",
                    "detail_url": f"/plus/catalog/anime/{anilist_id}",
                    "remove_url": f"/plus/watchlist/{anilist_id}/remove",
                    "request": req,
                    "can_request": req is None,
                    "added_at": str(row.get("added_at") or ""),
                }
            )
    if clean_kind in {"all", "movie", "tv"}:
        media_kind = None if clean_kind == "all" else clean_kind
        for row in saved_media_watchlist(db, user_id=user_id, kind=media_kind, query=query):
            item_kind = str(row["kind"])
            canonical_id = str(row["canonical_id"])
            req = None
            try:
                req = for_you.request_status(db, user_id, item_kind, canonical_id)
            except Exception:
                req = None
            detail_url = (
                f"/plus/movies/{canonical_id}"
                if item_kind == "movie"
                else f"/plus/tv/{canonical_id}"
            )
            fallback_poster = (
                f"/plus/movies/{canonical_id}/artwork"
                if item_kind == "movie"
                else f"/plus/tv/{canonical_id}/artwork"
            )
            items.append(
                {
                    "kind": item_kind,
                    "kind_label": "Movie" if item_kind == "movie" else "TV Show",
                    "canonical_id": canonical_id,
                    "media_id": row.get("media_id"),
                    "title": str(row["title"]),
                    "year": row.get("year") if isinstance(row.get("year"), int) else None,
                    "summary": "",
                    "poster_url": row.get("poster_url") or fallback_poster,
                    "detail_url": detail_url,
                    "remove_url": f"/plus/watchlist/media/{item_kind}/{canonical_id}/remove",
                    "request": req,
                    "can_request": req is None,
                    "added_at": str(row.get("added_at") or ""),
                }
            )
    items.sort(key=lambda item: (item["added_at"], item["canonical_id"]), reverse=True)
    return items
