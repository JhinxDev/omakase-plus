"""Read-only personal and shared catalogs for the Apple TV app."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from urllib.parse import urlsplit

from omakase.plus import connections, household_views, households, local_library
from omakase.plus.anime_synopsis import cached_synopsis
from omakase.plus.debrid_anime import DebridTitleSource, anime_episodes, load_anime_assets
from omakase.plus.debrid_catalog import catalog_title as debrid_catalog_title
from omakase.plus.debrid_library import account_token
from omakase.plus.history_artwork import (
    EpisodeArtworkUnavailable,
    anime_series_identity,
    tv_identity,
)
from omakase.plus.household_media import binding, matching_item, personal_legacy_visible
from omakase.plus.movies import MovieConnections, MovieError, MovieService
from omakase.plus.product_views import library_titles
from omakase.plus.providers import playback as playback_providers
from omakase.plus.tv_service import episode_runtime, plain
from omakase.plus.web_playback_catalog import catalog_target
from omakase.plus.web_playback_navigation import attach_navigation, exact_next_url
from omakase.plus.web_playback_source import PlaybackSourceError

PAGE_SIZE = 30


def _entry(key, title, *, note="", watch_path=None, **presentation):
    return {
        "id": str(key),
        "title": str(title)[:300],
        "note": str(note)[:300],
        "watch_path": watch_path,
        **presentation,
    }


def _tmdb_image(value):
    if isinstance(value, str) and re.fullmatch(
        r"https://image\.tmdb\.org/t/p/(?:w[0-9]{2,4}|original)/[A-Za-z0-9_-]{1,96}\.(?:jpg|png|webp)",
        value,
    ):
        return value
    return None


def _clean_genres(value) -> list[str] | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return None
    if not isinstance(value, (list, tuple)):
        return None
    out: list[str] = []
    for item in value:
        name = item.get("name") if isinstance(item, dict) else item
        if isinstance(name, str):
            clean = name.strip()
            if clean and clean not in out:
                out.append(clean[:40])
        if len(out) >= 4:
            break
    return out or None


def _anime(db, scope, *, debrid_torrents=None, monitor_id=None):
    cards = library_titles(
        db,
        user_id=scope.viewer_id,
        lifecycle="all",
        library_scope=scope,
        monitor_id=monitor_id,
    )
    selection = (
        playback_providers.select(db, scope.viewer_id)
        if scope.kind == "personal"
        else playback_providers.shared_publication()
    )
    if selection.direct_playback_route:
        has_debrid = selection.cloud_route and bool(account_token(db, scope.viewer_id))
        loaded = (
            load_anime_assets(db, scope, [card["id"] for card in cards]) if has_debrid else None
        )
        for card in cards:
            card.update(play_url=None, play_episode=None, episode_play_urls={})
            if card.get("state") == "archived":
                continue
            monitor_id = card["id"]
            if selection.local_route:
                episodes = set(local_library.local_anime_episodes(db, scope.viewer_id, monitor_id))
            else:
                episodes = (
                    anime_episodes(db, scope, monitor_id, torrents=debrid_torrents, loaded=loaded)
                    if has_debrid
                    else set()
                )
            if episodes:
                paths = card.setdefault("episode_play_urls", {})
                for episode in episodes:
                    paths.setdefault(episode, f"/plus/watch/{monitor_id}/{episode}")
                preferred = 0 if 0 in episodes else card.get("next_episode")
                if (
                    preferred is None
                    and card.get("watch_status") != "completed"
                    and int(card.get("progress_episodes") or 0) == 0
                ):
                    preferred = 1
                if preferred in episodes and not card.get("play_url"):
                    card.update(
                        play_url=paths[preferred], play_episode=preferred or None, play_label="Play"
                    )
    elif selection.provider is not None and not selection.supports("play"):
        # A catalog-only provider must not borrow another provider's play paths.
        for card in cards:
            card.update(play_url=None, play_episode=None, episode_play_urls={})
    return cards


def _anime_monitor_id(db, scope, title_id):
    if scope.kind == "personal":
        return str(title_id)
    media = binding(db, scope, item_id=title_id)
    return str(media.legacy_id) if media.domain == "anime" and media.legacy_id else None


def playback_monitor(db, scope, monitor_id):
    if scope.kind == "personal":
        return db.execute(
            "SELECT * FROM media_monitors WHERE user_id=? AND id=?", (scope.viewer_id, monitor_id)
        ).fetchone()
    return db.execute(
        """SELECT m.* FROM media_monitors m
           JOIN library_resources r ON r.owner_user_id=m.user_id AND r.domain='anime'
             AND r.legacy_id=CAST(m.id AS TEXT) AND r.canonical_id=CAST(m.anilist_id AS TEXT)
             AND r.season_number=COALESCE(m.season_number,0)
           JOIN library_items i ON i.resource_id=r.id AND i.domain=r.domain
             AND i.canonical_id=r.canonical_id AND i.season_number=r.season_number
           WHERE i.library_id=? AND i.state='active' AND m.user_id=? AND m.id=?""",
        (scope.library_id, scope.operational_owner_id, monitor_id),
    ).fetchone()


def _shared_cards(db, scope, kind, offset, query, *, view="collection"):
    page = household_views.collection(
        db, scope, domain=kind, query=query, offset=offset, limit=PAGE_SIZE
    )
    if kind == "anime":
        cards = [household_views.anime_card(card) for card in page["cards"]]
        if view == "watching":
            cards = [card for card in cards if card.get("lifecycle") == "in_progress"]
        elif view == "watched":
            cards = [card for card in cards if card.get("watch_status") == "completed"]
        attach_navigation(db, cards, user_id=scope.viewer_id, library_scope=scope)
        entries = _anime_entries(db, scope, cards)
        response = {
            "items": entries,
            "next_offset": offset + PAGE_SIZE if page["has_more"] else None,
        }
        return _feature(db, scope, response, entries, kind, offset, query, titles=cards)
    entries = []
    for card in page["cards"]:
        key = card["canonical_id"]
        metadata = card["metadata"]
        history_status = (card["history"] or {}).get("status")
        if view == "watching" and history_status != "watching":
            continue
        if view == "watched" and history_status != "completed":
            continue
        has_source = card["facts"]["label"] == "Previously indexed in Plex"
        entries.append(
            _entry(
                key,
                card["title"],
                note=metadata.get("year") or "",
                watch_path=f"/plus/watch/title/movie/{key}"
                if kind == "movie" and has_source
                else None,
                poster_url=_tmdb_image(metadata.get("poster_url")),
                backdrop_url=_tmdb_image(metadata.get("backdrop_url")),
                summary=(metadata.get("overview") or "")[:650],
                watching=history_status == "watching",
                watch_status=history_status or "unwatched",
                rating=(card["history"] or {}).get("rating"),
                year=metadata.get("year"),
                genres=_clean_genres(metadata.get("genres")),
                tmdb_id=metadata.get("tmdb_id"),
            )
        )
    response = {"items": entries, "next_offset": offset + PAGE_SIZE if page["has_more"] else None}
    return _feature(db, scope, response, entries, kind, offset, query)


def _anime_metadata_map(db, owner_id: int) -> tuple[dict[int, float], dict[int, list[str]]]:
    ratings: dict[int, float] = {}
    for row in db.execute(
        """SELECT watch_entry_id, score_ten FROM watch_events
           WHERE user_id=? AND disposition='accepted' AND score_ten IS NOT NULL
           ORDER BY observed_at DESC, id DESC""",
        (owner_id,),
    ):
        entry_id = int(row["watch_entry_id"])
        if entry_id not in ratings:
            ratings[entry_id] = float(row["score_ten"])
    genres: dict[int, list[str]] = {}
    for row in db.execute(
        "SELECT id, genres_json FROM media_monitors WHERE user_id=?",
        (owner_id,),
    ):
        cleaned = _clean_genres(row["genres_json"])
        if cleaned:
            genres[int(row["id"])] = cleaned
    return ratings, genres


def _anime_entries(db, scope, cards, *, ratings=None, genres=None):
    entries = []
    for row in cards:
        monitor = _anime_monitor_id(db, scope, row["id"])
        featured = row.get("play_episode")
        episode = featured if row["lifecycle"] == "in_progress" and featured else None
        path = urlsplit(row["play_url"]).path if row.get("play_url") else None
        season = 0 if path and path.endswith("/0") else row["season_number"] or 1
        monitor_int = int(monitor) if monitor and str(monitor).isdigit() else None
        watch_entry_id = row.get("watch_entry_id")
        rating = ratings.get(int(watch_entry_id)) if (ratings and watch_entry_id) else None
        row_genres = genres.get(monitor_int) if (genres and monitor_int) else None
        entries.append(
            _entry(
                row["id"],
                row["title"],
                note=f"Episode {episode}" if episode else row["lifecycle_label"],
                artwork_id=monitor,
                progress=row["progress_percent"] / 100,
                watching=row["lifecycle"] == "in_progress",
                featured_path=path,
                featured_episode=featured,
                _resume_key=(str(row["anilist_id"]), season),
                episode_artwork=f"episode-artwork/anime/{monitor}/{row['season_number']}/{episode}"
                if monitor and episode and row.get("season_number")
                else None,
                watch_status=(
                    "completed"
                    if row.get("lifecycle") == "completed" and not row.get("resurfaced")
                    else row.get("watch_status")
                ),
                rating=rating,
                genres=row_genres,
                anilist_id=row.get("anilist_id"),
                progress_episodes=row.get("progress_episodes"),
                episode_total=row.get("episode_total"),
            )
        )
    return entries


async def personal_plex_movies(db, scope, *, transport=None):
    """Read current Movies membership without writing catalog or watch history."""
    if scope.kind != "personal" or scope.viewer_id != scope.operational_owner_id:
        return ()
    owner = scope.viewer_id
    saved = connections.movie_connections(db, owner)
    if not (saved.plex_url and saved.plex_token and saved.plex_machine_id):
        return ()
    service = MovieService(
        db,
        MovieConnections(
            plex_url=saved.plex_url,
            plex_token=saved.plex_token,
            plex_machine_id=saved.plex_machine_id,
            plex_movies_section_id=saved.plex_movies_section_id,
        ),
        transport=transport,
    )
    try:
        async with asyncio.timeout(5):
            server = await service._xml("/identity")
            if server.get("machineIdentifier") != saved.plex_machine_id:
                return ()
            section, _ = await service._sections()
            videos = await service._videos(section, require_complete=True)
    except (MovieError, TimeoutError):
        return ()
    households.revalidate_scope(db, scope)
    current = connections.movie_connections(db, owner)
    if (
        current.plex_url,
        current.plex_token,
        current.plex_machine_id,
        current.plex_movies_section_id,
    ) != (
        saved.plex_url,
        saved.plex_token,
        saved.plex_machine_id,
        saved.plex_movies_section_id,
    ):
        return ()
    known = dict(
        db.execute(
            "SELECT imdb_id, tmdb_id FROM movie_catalog WHERE user_id=? AND identity_verified=1",
            (owner,),
        ).fetchall()
    )
    counts = Counter()
    exact = []
    for video in videos:
        imdbs = service._guids(video, "imdb")
        counts.update(imdbs)
        if len(imdbs) != 1:
            continue
        imdb_id = next(iter(imdbs))
        if (
            known.get(imdb_id)
            and service._guids(video, "tmdb") == {str(known[imdb_id])}
            and video.get("type") == "movie"
            and video.get("librarySectionID") == str(section)
            and video.get("librarySectionTitle") == "Movies"
        ):
            exact.append(imdb_id)
    return tuple(imdb_id for imdb_id in exact if counts[imdb_id] == 1)


def _hidden_personal_legacy_ids(db, scope, *, domain: str) -> set[str]:
    """Return canonical IDs promoted out of the personal library into another active library."""
    households.revalidate_scope(db, scope)
    if scope.kind != "personal":
        raise households.HouseholdError("Choose a personal library.", 422)
    rows = db.execute(
        """SELECT r.canonical_id
           FROM library_resources r
           JOIN library_items i ON i.resource_id=r.id
           WHERE r.owner_user_id=? AND r.domain=? AND i.state='active' AND i.library_id!=?
             AND NOT EXISTS (
                 SELECT 1 FROM library_items own
                 WHERE own.library_id=? AND own.state='active' AND own.resource_id=r.id
             )""",
        (scope.operational_owner_id, domain, scope.library_id, scope.library_id),
    ).fetchall()
    return {str(row["canonical_id"]) for row in rows}


def collection(
    db,
    scope,
    kind,
    offset,
    query="",
    *,
    plex_movies=(),
    debrid_movies=(),
    debrid_only=False,
    debrid_torrents=None,
    verified_only=False,
    debrid_tv=(),
    debrid_tv_episodes: dict[int, set[tuple[int, int]]] | None = None,
    local_mode: bool = False,
    view="collection",
):
    owner = scope.viewer_id
    if scope.kind == "household":
        return _shared_cards(db, scope, kind, offset, query, view=view)
    if view == "watchlist":
        from omakase.plus.product_views import saved_media_watchlist, saved_watchlist

        if kind == "anime":
            entries = [
                _entry(
                    str(row["anilist_id"]),
                    row["title"],
                    note="On your watchlist",
                    summary=cached_synopsis(db, int(row["anilist_id"]))["description_preview"],
                    watchlist_artwork=True,
                    watch_status="planned",
                    anilist_id=int(row["anilist_id"]),
                )
                for row in saved_watchlist(db, user_id=owner, query=query)
            ]
        elif kind in {"movie", "tv"}:
            entries = [
                _entry(
                    str(row["canonical_id"]),
                    row["title"],
                    note="On your watchlist",
                    poster_url=_tmdb_image(row.get("poster_url")),
                    watch_status="planned",
                    year=row["year"] if isinstance(row.get("year"), int) else None,
                    tmdb_id=int(row["media_id"]) if isinstance(row.get("media_id"), int) else None,
                )
                for row in saved_media_watchlist(db, user_id=owner, kind=kind, query=query)
            ]
        else:
            entries = []
        reply = _page(entries, offset)
        reply["continue_watching"] = []
        reply["featured"] = None
        return reply
    if kind == "anime":
        cards = _anime(db, scope, debrid_torrents=debrid_torrents)
        if view == "watching":
            cards = [
                card
                for card in cards
                if (
                    card["lifecycle"] == "in_progress"
                    or (card["watch_status"] == "watching" and card["lifecycle"] != "completed")
                )
                and (not verified_only or card["play_url"] or card["episode_play_urls"])
            ]
        elif view == "watched":
            cards = [
                card
                for card in cards
                if card["watch_status"] == "completed" or card["lifecycle"] == "completed"
            ]
        elif verified_only:
            cards = [
                card
                for card in cards
                if (
                    (card["watch_status"] != "completed" and card["lifecycle"] != "completed")
                    or card["resurfaced"]
                )
                and (card["play_url"] or card["episode_play_urls"])
            ]
        ratings, genres = _anime_metadata_map(db, owner)
        entries = _anime_entries(db, scope, cards, ratings=ratings, genres=genres)
    elif kind == "movie":
        rows = db.execute(
            """SELECT c.imdb_id,c.tmdb_id,c.title,c.year,c.poster_url,c.backdrop_url,c.overview,
                      h.status AS watch_status,h.rating AS watch_rating,h.updated_at AS watch_updated_at,
                      CASE WHEN q.code='copy_removed' AND NOT EXISTS (
                        SELECT 1 FROM movie_verifications v
                        WHERE v.user_id=c.user_id AND v.imdb_id=c.imdb_id
                          AND v.state='ready' AND v.plex_key!=''
                          AND julianday(v.expires_at)>julianday('now')
                      ) THEN 1 ELSE 0 END AS copy_removed
               FROM movie_catalog c LEFT JOIN movie_history h USING(user_id,imdb_id)
               LEFT JOIN movie_requests q USING(user_id,imdb_id)
               WHERE c.user_id=? AND (
                 q.code<>'copy_removed'
                 OR (q.imdb_id IS NULL AND c.identity_verified=1
                     AND c.imdb_id IN (SELECT value FROM json_each(?)))
                 OR EXISTS (SELECT 1 FROM movie_history h
                     WHERE h.user_id=c.user_id AND h.imdb_id=c.imdb_id
                       AND (h.status_source<>'none' OR h.rating_source<>'none'))
                 OR EXISTS (SELECT 1 FROM library_items i
                     WHERE i.library_id=? AND i.domain='movie' AND i.canonical_id=c.imdb_id
                       AND i.state='active')
                 OR EXISTS (SELECT 1 FROM library_resources r JOIN movie_file_observations f
                       ON f.resource_id=r.id
                     WHERE r.owner_user_id=c.user_id AND r.domain='movie'
                       AND r.canonical_id=c.imdb_id))
               ORDER BY c.title COLLATE NOCASE,c.imdb_id""",
            (owner, json.dumps(sorted(set(plex_movies) | set(debrid_movies))), scope.library_id),
        )
        movie_genres: dict[str, list[str]] = {}
        for g_row in db.execute(
            "SELECT imdb_id, name FROM movie_genres WHERE user_id=? ORDER BY genre_id",
            (owner,),
        ):
            movie_genres.setdefault(g_row["imdb_id"], []).append(str(g_row["name"])[:40])
        active_set = debrid_movies if debrid_only else plex_movies
        hidden_movies = _hidden_personal_legacy_ids(db, scope, domain="movie")
        movie_resumes: dict[str, tuple[float, float, str]] = {}
        try:
            for res_row in db.execute(
                """SELECT canonical_id, position_seconds, duration_seconds, updated_at
                   FROM web_playback_resumes
                   WHERE user_id=? AND library_id=? AND domain='movie'
                     AND position_seconds>0 AND duration_seconds>0
                   ORDER BY updated_at DESC, revision DESC""",
                (scope.viewer_id, scope.library_id),
            ):
                cid = str(res_row["canonical_id"] or "")
                if cid and cid not in movie_resumes:
                    ts = float(res_row["updated_at"] or 0)
                    iso = (
                        datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                        if 0 < ts < 4102444800
                        else ""
                    )
                    movie_resumes[cid] = (
                        float(res_row["position_seconds"]),
                        float(res_row["duration_seconds"]),
                        iso,
                    )
        except sqlite3.OperationalError:
            pass
        entries = []
        for row in rows:
            imdb_id = str(row["imdb_id"])
            if imdb_id in hidden_movies:
                continue
            res = movie_resumes.get(imdb_id)
            has_resume = res is not None and 0 < res[0] < res[1]
            raw_status = row["watch_status"] or "unwatched"
            movie_watching = raw_status == "watching" or (raw_status != "completed" and has_resume)
            if view == "watched":
                if raw_status != "completed":
                    continue
            elif view == "watching":
                if not movie_watching or (verified_only and imdb_id not in active_set):
                    continue
            elif verified_only and (raw_status == "completed" or imdb_id not in active_set):
                continue
            playable_movie = not row["copy_removed"] and (
                not debrid_only or imdb_id in debrid_movies
            )
            entry = _entry(
                imdb_id,
                row["title"],
                note=row["year"] or "",
                watch_path=f"/plus/watch/title/movie/{imdb_id}" if playable_movie else None,
                poster_url=_tmdb_image(row["poster_url"]),
                backdrop_url=_tmdb_image(row["backdrop_url"]),
                summary=(row["overview"] or "")[:650],
                progress=(res[0] / res[1]) if has_resume else None,
                watching=movie_watching and playable_movie,
                watch_status=raw_status
                if raw_status != "unwatched"
                else ("watching" if movie_watching else "unwatched"),
                rating=row["watch_rating"],
                year=row["year"],
                genres=(movie_genres.get(imdb_id) or [])[:4] or None,
                tmdb_id=row["tmdb_id"],
            )
            entry["_activity"] = max(str(row["watch_updated_at"] or ""), res[2] if res else "")
            entries.append(entry)
    else:
        from omakase.plus.tv_service import TVService

        connection = connections.movie_connections(db, owner) if not debrid_only else None
        plex_scope = (
            TVService(db, connection)._plex_scope() if connection and connection.enabled else ""
        )
        rows = db.execute(
            """SELECT c.tmdb_id,c.metadata_json,h.status AS watch_status,h.rating AS watch_rating,
                      h.updated_at AS watch_updated_at,
                      EXISTS (
                          SELECT 1 FROM tv_plex_snapshots s JOIN tv_episodes e USING(user_id,tmdb_id)
                          WHERE s.user_id=c.user_id AND s.tmdb_id=c.tmdb_id
                            AND s.source_scope=? AND e.plex_present=1
                      ) AS in_plex
               FROM tv_catalog c LEFT JOIN tv_history h USING(user_id,tmdb_id)
               WHERE c.user_id=? AND (
                   json_extract(c.metadata_json,'$.in_collection')=1
                   OR EXISTS (
                       SELECT 1 FROM for_you_requests q WHERE q.user_id=c.user_id
                         AND q.kind='tv' AND q.title_id=c.tmdb_id
                   )
                   OR h.status IN ('watching', 'completed')
               )
               ORDER BY json_extract(c.metadata_json,'$.title') COLLATE NOCASE,c.tmdb_id""",
            (plex_scope, owner),
        )
        hidden_tv = _hidden_personal_legacy_ids(db, scope, domain="tv")
        tv_resumes: dict[int, tuple[int, int, float, float, str]] = {}
        try:
            for res_row in db.execute(
                """SELECT canonical_id, season_number, episode_number,
                          position_seconds, duration_seconds, updated_at
                   FROM web_playback_resumes
                   WHERE user_id=? AND library_id=? AND domain='tv'
                     AND position_seconds>0 AND duration_seconds>0
                   ORDER BY updated_at DESC, revision DESC""",
                (scope.viewer_id, scope.library_id),
            ):
                cid = str(res_row["canonical_id"] or "")
                if cid.isdigit() and int(cid) not in tv_resumes:
                    ts = float(res_row["updated_at"] or 0)
                    iso = (
                        datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                        if 0 < ts < 4102444800
                        else ""
                    )
                    tv_resumes[int(cid)] = (
                        int(res_row["season_number"]),
                        int(res_row["episode_number"]),
                        float(res_row["position_seconds"]),
                        float(res_row["duration_seconds"]),
                        iso,
                    )
        except sqlite3.OperationalError:
            pass
        tv_ep_rows_by_tmdb: dict[int, list[tuple[int, int, int, int, str]]] = {}
        for ep_row in db.execute(
            """SELECT tmdb_id, season_number, episode_number, watched, plex_present, updated_at
               FROM tv_episodes
               WHERE user_id=?
               ORDER BY tmdb_id, season_number, episode_number""",
            (owner,),
        ):
            tv_ep_rows_by_tmdb.setdefault(int(ep_row["tmdb_id"]), []).append(
                (
                    int(ep_row["season_number"]),
                    int(ep_row["episode_number"]),
                    int(ep_row["watched"]),
                    int(ep_row["plex_present"]),
                    str(ep_row["updated_at"] or ""),
                )
            )
        cloud_ep_map: dict[int, set[tuple[int, int]]] = {}
        if debrid_tv_episodes is not None:
            cloud_ep_map = debrid_tv_episodes
        elif debrid_only and not local_mode:
            try:
                for snap_row in db.execute(
                    "SELECT title_id, snapshot_json FROM tv_provider_requests WHERE user_id=?",
                    (owner,),
                ):
                    try:
                        snap = json.loads(snap_row["snapshot_json"] or "{}")
                    except (TypeError, ValueError):
                        continue
                    lib = snap.get("library") if isinstance(snap, dict) else None
                    if isinstance(lib, dict) and lib.get("provider") == "Real-Debrid":
                        cloud_ep_map[int(snap_row["title_id"])] = {
                            (int(ep[0]), int(ep[1]))
                            for ep in lib.get("episodes") or ()
                            if isinstance(ep, (list, tuple)) and len(ep) == 2
                        }
            except sqlite3.OperationalError:
                pass
        rows_list = list(rows)
        entries = []
        for row in rows_list:
            tid = int(row["tmdb_id"])
            if str(tid) in hidden_tv:
                continue
            ep_rows = tv_ep_rows_by_tmdb.get(tid, [])
            if local_mode:
                playable_eps = local_library.local_tv_episode_ids(db, owner, tid)
            elif debrid_only:
                playable_eps = cloud_ep_map.get(tid) or (
                    {(s, e) for s, e, _, plex_p, _ in ep_rows if plex_p}
                    if tid in debrid_tv
                    else set()
                )
            else:
                playable_eps = {(s, e) for s, e, _, plex_p, _ in ep_rows if plex_p}
            watched_eps = {(s, e) for s, e, w, _, _ in ep_rows if w}
            latest_watched_iso = max((u for _, _, w, _, u in ep_rows if w and u), default="")
            res = tv_resumes.get(tid)
            has_resume = res is not None and 0 < res[2] < res[3]
            raw_status = row["watch_status"] or "unwatched"
            tv_present = (
                (tid in debrid_tv or bool(playable_eps)) if debrid_only else bool(row["in_plex"])
            )
            unwatched_playable = sorted(ep for ep in playable_eps if ep not in watched_eps)
            inferred_watching = (
                raw_status != "completed"
                and (has_resume or bool(watched_eps))
                and bool(unwatched_playable or (has_resume and (res[0], res[1]) in playable_eps))
            )
            watching = (raw_status == "watching") or inferred_watching
            if view == "watched":
                if raw_status != "completed":
                    continue
            elif view == "watching":
                if not watching or (verified_only and not tv_present):
                    continue
            elif verified_only and (raw_status == "completed" or not tv_present):
                continue
            metadata = json.loads(row["metadata_json"])
            chosen_ep: tuple[int, int] | None = None
            ep_progress: float | None = None
            if (
                has_resume
                and (res[0], res[1]) in playable_eps
                and (res[0], res[1]) not in watched_eps
            ):
                chosen_ep = (res[0], res[1])
                ep_progress = res[2] / res[3]
            elif unwatched_playable:
                regular = [ep for ep in unwatched_playable if ep[0] > 0]
                chosen_ep = regular[0] if regular else unwatched_playable[0]
            elif playable_eps and raw_status != "completed":
                regular = sorted(ep for ep in playable_eps if ep[0] > 0)
                idx = -1 if watched_eps else 0
                chosen_ep = regular[idx] if regular else sorted(playable_eps)[idx]
            episode_path = (
                f"/plus/watch/title/tv/{tid}/{chosen_ep[0]}/{chosen_ep[1]}"
                if chosen_ep is not None and chosen_ep in playable_eps
                else None
            )
            note = (
                f"S{chosen_ep[0]} E{chosen_ep[1]}"
                if watching and chosen_ep is not None and episode_path
                else (metadata.get("year") or "")
            )
            entry = _entry(
                tid,
                metadata["title"],
                note=note,
                watch_path=episode_path,
                featured_path=episode_path,
                featured_episode=chosen_ep[1]
                if (chosen_ep is not None and watching and episode_path)
                else None,
                poster_url=_tmdb_image(metadata.get("poster_url")),
                backdrop_url=_tmdb_image(metadata.get("backdrop_url")),
                summary=(metadata.get("overview") or "")[:650],
                progress=ep_progress,
                episode_artwork=f"episode-artwork/tv/{tid}/{chosen_ep[0]}/{chosen_ep[1]}"
                if watching and chosen_ep is not None and episode_path
                else None,
                watching=watching,
                watch_status=raw_status
                if raw_status != "unwatched"
                else ("watching" if watching else "unwatched"),
                rating=row["watch_rating"],
                year=metadata.get("year"),
                genres=_clean_genres(metadata.get("genres")),
                tmdb_id=tid,
            )
            entry["_activity"] = max(
                str(row["watch_updated_at"] or ""),
                res[4] if res else "",
                latest_watched_iso,
            )
            entries.append(entry)
    if query:
        entries = [entry for entry in entries if query.casefold() in entry["title"].casefold()]
    titles = cards if kind == "anime" else None
    return _feature(db, scope, _page(entries, offset), entries, kind, offset, query, titles=titles)


def _latest_played_entry(db, scope, kind, entries):
    by_identity = {
        row.get("_resume_key", (row["id"], 0)): row
        for row in entries
        if row.get("watch_path") or row.get("featured_path")
    }
    if not by_identity:
        return None
    resumes = db.execute(
        """SELECT canonical_id,season_number,episode_number,position_seconds,duration_seconds
           FROM web_playback_resumes
           WHERE user_id=? AND library_id=? AND domain IN (?,?) AND position_seconds>0
           ORDER BY updated_at DESC,revision DESC,target_key""",
        (scope.viewer_id, scope.library_id, kind, "anime-film" if kind == "anime" else kind),
    )
    for resume in resumes:
        season = resume["season_number"]
        key = (resume["canonical_id"], season if kind == "anime" else 0)
        entry = by_identity.get(key)
        if entry is None:
            continue
        path = entry.get("featured_path") or entry.get("watch_path")
        episode = resume["episode_number"]
        matches_play = kind == "movie" or (
            path.endswith(f"/{season}/{episode}") if kind == "tv" else path.endswith(f"/{episode}")
        )
        position = resume["position_seconds"]
        duration = resume["duration_seconds"]
        if matches_play and position < duration:
            return {**entry, "progress": position / duration}
        return entry
    return None


def _feature(db, scope, response, entries, kind, offset, query, *, titles=None):
    if not query and offset == 0:
        from omakase.plus.home_shell import removed_continue_keys

        removed = removed_continue_keys(
            db,
            user_id=scope.viewer_id,
            domain=kind,
            library_id=scope.library_id,
            personal=scope.kind == "personal",
            titles=titles,
        )
        shown = [row for row in entries if row["id"] not in removed]
        latest = _latest_played_entry(db, scope, kind, shown)
        continue_watching = [row for row in shown if row.get("watching")]
        continue_watching.sort(key=lambda row: row.get("_activity") or "", reverse=True)
        continue_watching = continue_watching[:8]
        response["continue_watching"] = continue_watching
        featured = (
            latest
            or next(
                (
                    row
                    for row in continue_watching
                    if row.get("featured_path") or row.get("artwork_id")
                ),
                None,
            )
            or next(
                (
                    row
                    for row in entries
                    if kind == "movie" and row.get("watch_path") and row.get("backdrop_url")
                ),
                None,
            )
            or next(
                (row for row in entries if row.get("backdrop_url") or row.get("featured_path")),
                None,
            )
        )
        if featured and kind == "anime":
            anilist = anime_artwork_id(db, scope, featured.get("artwork_id") or "")
            if anilist:
                featured = {
                    **featured,
                    "summary": cached_synopsis(db, anilist)["description_preview"],
                }
        response["featured"] = (
            {key: value for key, value in featured.items() if not key.startswith("_")}
            if featured is not None
            else None
        )
        response["featured_recent"] = latest is not None
    for row in entries:
        row.pop("_activity", None)
        row.pop("_resume_key", None)
    return response


def anime_artwork_id(db, scope, monitor_id):
    if not re.fullmatch(r"[1-9][0-9]{0,17}", monitor_id):
        return None
    if scope.kind == "household":
        row = playback_monitor(db, scope, monitor_id)
        return row["anilist_id"] if row else None
    row = db.execute(
        """SELECT m.anilist_id,COALESCE(m.season_number,0) AS season
           FROM media_monitors m WHERE m.user_id=? AND m.id=?
           AND NOT EXISTS (
             SELECT 1 FROM library_items i WHERE i.library_id=? AND i.domain='anime'
             AND i.canonical_id=CAST(m.anilist_id AS TEXT)
             AND i.season_number=COALESCE(m.season_number,0) AND i.state='removed'
           )""",
        (scope.viewer_id, monitor_id, scope.library_id),
    ).fetchone()
    if row and personal_legacy_visible(
        db, scope, domain="anime", canonical_id=str(row["anilist_id"]), season=row["season"]
    ):
        return row["anilist_id"]
    return None


def episodes(
    db,
    scope,
    kind,
    key,
    offset,
    *,
    debrid_episodes=(),
    debrid_only=False,
    debrid_torrents=None,
    debrid_partial_seasons=(),
    requested_season=None,
):
    pattern = (
        r"[0-9a-f]{32}" if kind == "anime" and scope.kind == "household" else r"[1-9][0-9]{0,17}"
    )
    if not re.fullmatch(pattern, key):
        raise ValueError("Invalid title")
    title_summary = ""
    if kind == "anime":
        if scope.kind == "household":
            item = household_views.detail(db, scope, item_id=key)
            if item["domain"] != "anime":
                raise ValueError("Invalid title")
            row = household_views.anime_card(item)
            attach_navigation(db, [row], user_id=scope.viewer_id, library_scope=scope)
        else:
            # Build only the card that was asked for.
            only = int(key) if key.isascii() and key.isdigit() else 0
            row = next(
                (
                    row
                    for row in _anime(db, scope, debrid_torrents=debrid_torrents, monitor_id=only)
                    if str(row["id"]) == key
                ),
                None,
            )
        if row is None:
            raise ValueError("Invalid title")
        monitor = _anime_monitor_id(db, scope, key)
        paths = row.get("episode_play_urls", {})
        if not paths and row.get("play_url") and urlsplit(row["play_url"]).path.endswith("/0"):
            paths = {0: row["play_url"]}
        entries = [
            _entry(
                episode,
                row["title"] if episode == 0 else f"Episode {episode}",
                note=f"S{row['season_number']} E{episode}" if episode else "Movie",
                watch_path=urlsplit(path).path,
                watched=bool(episode and episode <= row.get("progress_episodes", 0)),
                progress=(row.get("episode_resume") or {}).get("percent", 0) / 100
                if row.get("play_label") == "Resume" and row.get("play_episode") == episode
                else None,
                episode_artwork=f"episode-artwork/anime/{monitor}/{row['season_number']}/{episode}"
                if monitor and episode and row["season_number"]
                else None,
            )
            for episode, path in sorted(paths.items())
        ]
        if anilist := row.get("anilist_id"):
            title_summary = cached_synopsis(db, anilist)["description"]
    else:
        rows = _tv_episode_rows(db, scope, key, offset, requested_season)
        entries = []
        seen_pairs = set()
        for row in rows:
            season, episode = row["season_number"], row["episode_number"]
            seen_pairs.add((season, episode))
            metadata = json.loads(row["metadata_json"])
            try:
                summary = plain(metadata.get("overview"))[:650]
            except ValueError:
                summary = ""
            entries.append(
                _entry(
                    f"{season}-{episode}",
                    metadata.get("title") or metadata.get("name") or f"Episode {episode}",
                    note=f"S{season} E{episode}",
                    watch_path=f"/plus/watch/title/tv/{key}/{season}/{episode}"
                    if (season, episode) in debrid_episodes
                    or (row["plex_present"] and not debrid_only)
                    else None,
                    watched=bool(
                        row["watched"]
                        and row["watch_source"] in {"manual", "plex", "web_player", "apple_tv"}
                    ),
                    **(
                        {"availability": "partial"}
                        if season in debrid_partial_seasons
                        and (season, episode) not in debrid_episodes
                        and (debrid_only or not row["plex_present"])
                        else {}
                    ),
                    summary=summary,
                    duration_seconds=episode_runtime(metadata.get("runtime_seconds")),
                    episode_artwork=f"episode-artwork/tv/{key}/{season}/{episode}",
                )
            )
        # Synthesize local/debrid episodes present on disk even when tv_episodes lacks rows.
        extra_pairs = sorted(
            (s, e)
            for s, e in (debrid_episodes or ())
            if (requested_season is None or s == requested_season) and (s, e) not in seen_pairs
        )
        if extra_pairs and offset == 0 and len(entries) < PAGE_SIZE:
            for season, episode in extra_pairs:
                entries.append(
                    _entry(
                        f"{season}-{episode}",
                        f"Episode {episode}",
                        note=f"S{season} E{episode}",
                        watch_path=f"/plus/watch/title/tv/{key}/{season}/{episode}",
                        watched=False,
                        summary="",
                        duration_seconds=None,
                        episode_artwork=f"episode-artwork/tv/{key}/{season}/{episode}",
                    )
                )
    if kind == "tv":
        seasons_summary, season_count, active_season = _tv_seasons_summary(
            db, scope, key, debrid_episodes=debrid_episodes, debrid_only=debrid_only
        )
        response = {
            "items": entries[:PAGE_SIZE],
            "next_offset": offset + PAGE_SIZE if len(entries) > PAGE_SIZE else None,
            "seasons": seasons_summary,
            "season_count": season_count,
        }
        if active_season is not None:
            response["active_season"] = active_season
        if debrid_partial_seasons:
            response["availability"] = {
                "state": "partial",
                "seasons": list(debrid_partial_seasons),
                "retry_offset": offset,
            }
    else:
        response = _page(entries, offset)
    if title_summary:
        response["title_summary"] = title_summary
    return response


def _tv_episode_rows(db, scope, key, offset, season):
    owner = _tv_catalog_owner(db, scope, key)
    if owner is None:
        return []
    return db.execute(
        """SELECT e.season_number,e.episode_number,e.metadata_json,e.plex_present,v.watched,v.watch_source
           FROM tv_episodes e JOIN tv_catalog c USING(user_id,tmdb_id)
           LEFT JOIN tv_episodes v ON v.user_id=? AND v.tmdb_id=e.tmdb_id
               AND v.season_number=e.season_number AND v.episode_number=e.episode_number
           WHERE e.user_id=? AND e.tmdb_id=?
               AND (? OR json_extract(c.metadata_json,'$.in_collection')=1 OR EXISTS (
                   SELECT 1 FROM for_you_requests q WHERE q.user_id=c.user_id
                     AND q.kind='tv' AND q.title_id=c.tmdb_id
               ))
               AND (? IS NULL OR e.season_number=?)
           ORDER BY e.season_number,e.episode_number
           LIMIT ? OFFSET ?""",
        (
            scope.viewer_id,
            owner,
            key,
            scope.kind == "household",
            season,
            season,
            PAGE_SIZE + 1,
            offset,
        ),
    ).fetchall()


def _tv_seasons_summary(db, scope, key, *, debrid_episodes=(), debrid_only=False):
    """Return full season summaries independent of active filter, offset, or partial scans."""
    owner = _tv_catalog_owner(db, scope, key)
    if owner is None:
        return [], 0, None
    playable_set = set(debrid_episodes or ())
    catalog_row = db.execute(
        "SELECT metadata_json FROM tv_catalog WHERE user_id=? AND tmdb_id=?",
        (owner, key),
    ).fetchone()
    catalog_seasons = {}
    if catalog_row and catalog_row["metadata_json"]:
        try:
            meta = json.loads(catalog_row["metadata_json"])
        except (TypeError, ValueError):
            meta = {}
        for item in meta.get("seasons") or ():
            if not isinstance(item, dict):
                continue
            s_num = item.get("season_number")
            if not isinstance(s_num, int) or isinstance(s_num, bool) or s_num < 0:
                continue
            ep_count = item.get("episode_count")
            catalog_seasons[s_num] = {
                "name": str(item.get("name") or ("Specials" if s_num == 0 else f"Season {s_num}")),
                "episode_count": ep_count if isinstance(ep_count, int) and ep_count >= 0 else 0,
            }

    stats: dict[int, dict[str, int]] = {}
    seen_eps: set[tuple[int, int]] = set()
    rows = db.execute(
        """SELECT e.season_number, e.episode_number, e.plex_present, v.watched, v.watch_source
           FROM tv_episodes e
           LEFT JOIN tv_episodes v ON v.user_id=? AND v.tmdb_id=e.tmdb_id
               AND v.season_number=e.season_number AND v.episode_number=e.episode_number
           WHERE e.user_id=? AND e.tmdb_id=?
           ORDER BY e.season_number, e.episode_number""",
        (scope.viewer_id, owner, key),
    ).fetchall()
    for row in rows:
        s_num, e_num = int(row["season_number"]), int(row["episode_number"])
        seen_eps.add((s_num, e_num))
        bucket = stats.setdefault(s_num, {"total": 0, "watched": 0, "playable": 0})
        bucket["total"] += 1
        is_watched = bool(
            row["watched"] and row["watch_source"] in {"manual", "plex", "web_player", "apple_tv"}
        )
        if is_watched:
            bucket["watched"] += 1
        is_playable = (s_num, e_num) in playable_set or (
            bool(row["plex_present"]) and not debrid_only
        )
        if is_playable:
            bucket["playable"] += 1

    for s_num, e_num in playable_set:
        if (s_num, e_num) in seen_eps:
            continue
        bucket = stats.setdefault(s_num, {"total": 0, "watched": 0, "playable": 0})
        bucket["total"] += 1
        bucket["playable"] += 1

    all_nums = sorted(
        (s for s in set(stats) | set(catalog_seasons) if s > 0),
    )
    if (0 in stats and stats[0]["total"] > 0) or (
        0 in catalog_seasons and catalog_seasons[0]["episode_count"] > 0
    ):
        all_nums.append(0)

    summaries = []
    for s_num in all_nums:
        bucket = stats.get(s_num, {"total": 0, "watched": 0, "playable": 0})
        cat = catalog_seasons.get(s_num)
        ep_total = max(bucket["total"], cat["episode_count"] if cat else 0)
        # Skip announced future seasons with zero known/playable episodes unless present in DB.
        if ep_total == 0 and bucket["playable"] == 0 and s_num not in stats:
            continue
        summaries.append(
            {
                "season_number": s_num,
                "name": cat["name"] if cat else ("Specials" if s_num == 0 else f"Season {s_num}"),
                "episode_count": ep_total,
                "watched_count": bucket["watched"],
                "playable_count": bucket["playable"],
            }
        )

    regular = [s for s in summaries if s["season_number"] > 0]
    active_season = None
    for s in regular:
        if s["playable_count"] > 0 and s["watched_count"] < s["playable_count"]:
            active_season = s["season_number"]
            break
    if active_season is None and regular:
        playable_regular = [s for s in regular if s["playable_count"] > 0]
        active_season = (
            playable_regular[-1]["season_number"]
            if playable_regular
            else regular[0]["season_number"]
        )
    elif active_season is None and summaries:
        active_season = summaries[0]["season_number"]
    return summaries, len(regular), active_season


def tv_episode_page_seasons(db, scope, key, offset, season):
    rows = _tv_episode_rows(db, scope, key, offset, season)
    return tuple(dict.fromkeys(row["season_number"] for row in rows[:PAGE_SIZE]))


def _tv_catalog_owner(db, scope, key):
    if scope.kind == "personal":
        if personal_legacy_visible(db, scope, domain="tv", canonical_id=key):
            return scope.viewer_id
    else:
        item = matching_item(db, scope, domain="tv", canonical_id=key)
        if item:
            media = binding(db, scope, item_id=item)
            return media.operational_owner_id if media.legacy_id else None
    raise ValueError("Invalid title")


def episode_image_identity(db, scope, kind, key, season, episode):
    if kind == "anime":
        if not 1 <= episode <= 5000 or not anime_artwork_id(db, scope, str(key)):
            raise EpisodeArtworkUnavailable()
        identity = anime_series_identity(db, scope.operational_owner_id, key, episode)
        if identity.season != season:
            raise EpisodeArtworkUnavailable()
        return replace(identity, user_id=scope.viewer_id)
    if not 1 <= key <= 2_147_483_647:
        raise EpisodeArtworkUnavailable()
    try:
        owner = _tv_catalog_owner(db, scope, str(key))
    except ValueError:
        raise EpisodeArtworkUnavailable() from None
    if owner is None or (
        scope.kind == "personal"
        and not db.execute(
            "SELECT 1 FROM tv_catalog WHERE user_id=? AND tmdb_id=? "
            "AND json_extract(metadata_json,'$.in_collection')=1",
            (scope.viewer_id, key),
        ).fetchone()
    ):
        raise EpisodeArtworkUnavailable()
    identity = tv_identity(db, owner, key, season, episode, detail=True)
    return replace(identity, user_id=scope.viewer_id)


def next_watch_path(db, source, *, anime_monitor_id):
    """Return the next episode (including Season 1 finale -> Season 2 Ep 1) when available."""
    episode = source.episode_number + 1
    if anime_monitor_id is not None:
        if not 2 <= episode <= 5000:
            return None
        if isinstance(source, DebridTitleSource):
            is_local = getattr(source.cloud, "account", None) == local_library.LOCAL_ACCOUNT
            available = (
                local_library.local_anime_episodes(db, source._scope.viewer_id, anime_monitor_id)
                if is_local
                else anime_episodes(db, source._scope, anime_monitor_id)
            )
            return f"/plus/watch/{anime_monitor_id}/{episode}" if episode in available else None
        url = exact_next_url(db, source=source, monitor_id=anime_monitor_id)
        return urlsplit(url).path if url else None
    if source.domain != "tv" or not 1 <= source.episode_number <= 999:
        return None
    scope = source._scope
    season = source.season_number
    if isinstance(source, DebridTitleSource):
        if getattr(source.cloud, "account", None) == local_library.LOCAL_ACCOUNT:
            if not str(source.canonical_id).isdigit():
                return None
            tv_episodes = local_library.local_tv_episode_ids(
                db, scope.viewer_id, int(source.canonical_id)
            )
            if (season, episode) in tv_episodes:
                return f"/plus/watch/title/tv/{source.canonical_id}/{season}/{episode}"
            # Only roll into the next season from the final episode of the current season.
            has_later_same_season = any(
                s == season and e > source.episode_number for s, e in tv_episodes
            )
            if season >= 1 and not has_later_same_season:
                next_pair = min(
                    ((s, e) for s, e in tv_episodes if s > season and e >= 1),
                    default=None,
                )
                if next_pair:
                    return (
                        f"/plus/watch/title/tv/{source.canonical_id}/{next_pair[0]}/{next_pair[1]}"
                    )
            return None
        if episode <= 1000 and debrid_catalog_title(
            db, scope, "tv", source.canonical_id, season, episode
        ):
            return f"/plus/watch/title/tv/{source.canonical_id}/{season}/{episode}"
        if season >= 1 and str(source.canonical_id).isdigit():
            has_later_same_season = bool(
                db.execute(
                    """SELECT 1 FROM tv_episodes
                       WHERE user_id=? AND tmdb_id=? AND season_number=? AND episode_number > ?
                       LIMIT 1""",
                    (scope.viewer_id, int(source.canonical_id), season, source.episode_number),
                ).fetchone()
            )
            if not has_later_same_season:
                future_rows = db.execute(
                    """SELECT season_number, episode_number FROM tv_episodes
                       WHERE user_id=? AND tmdb_id=? AND season_number > ? AND episode_number >= 1
                       ORDER BY season_number, episode_number LIMIT 5""",
                    (scope.viewer_id, int(source.canonical_id), season),
                ).fetchall()
                for row in future_rows:
                    ns, ne = int(row["season_number"]), int(row["episode_number"])
                    if debrid_catalog_title(db, scope, "tv", source.canonical_id, ns, ne):
                        return f"/plus/watch/title/tv/{source.canonical_id}/{ns}/{ne}"
        return None
    if episode <= 1000:
        try:
            catalog_target(db, scope, "tv", source.canonical_id, season, episode)
            return f"/plus/watch/title/tv/{source.canonical_id}/{season}/{episode}"
        except PlaybackSourceError:
            pass
    if season >= 1 and str(source.canonical_id).isdigit():
        owner = scope.viewer_id if scope.kind == "personal" else scope.operational_owner_id
        has_later_same_season = bool(
            db.execute(
                """SELECT 1 FROM tv_episodes
                   WHERE user_id=? AND tmdb_id=? AND season_number=? AND episode_number > ?
                   LIMIT 1""",
                (owner, int(source.canonical_id), season, source.episode_number),
            ).fetchone()
        )
        if not has_later_same_season:
            future_rows = db.execute(
                """SELECT season_number, episode_number FROM tv_episodes
                   WHERE user_id=? AND tmdb_id=? AND season_number > ? AND episode_number >= 1
                       AND plex_present=1
                   ORDER BY season_number, episode_number LIMIT 5""",
                (owner, int(source.canonical_id), season),
            ).fetchall()
            for row in future_rows:
                ns, ne = int(row["season_number"]), int(row["episode_number"])
                try:
                    catalog_target(db, scope, "tv", source.canonical_id, ns, ne)
                    return f"/plus/watch/title/tv/{source.canonical_id}/{ns}/{ne}"
                except PlaybackSourceError:
                    continue
    return None


def _page(entries, offset):
    end = offset + PAGE_SIZE
    return {"items": entries[offset:end], "next_offset": end if end < len(entries) else None}
