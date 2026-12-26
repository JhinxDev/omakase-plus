"""Regression tests for multi-surface completion, Continue Watching parity, and local/debrid TV updates."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from starlette.testclient import TestClient

from omakase.plus import (
    catalog_completion,
    connections,
    discover_tracking,
    home_shell,
    local_library,
    native_tv_library,
    product_views,
    web_playback_navigation,
)
from omakase.plus.auth import create_session
from omakase.plus.db import run_migrations
from omakase.plus.deps import get_db
from omakase.plus.routes import router as plus_router
from omakase.plus.tv_service import TVService
from omakase.plus.watch.repository import ensure_watch_entry
from omakase.plus.web_playback_catalog import personal_scope
from omakase.plus.web_security import csrf_token


@pytest.fixture
def db():
    connection = sqlite3.connect(":memory:", check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    run_migrations(connection)
    connection.execute(
        "INSERT INTO users(id, email, password_hash) VALUES(2, 'viewer@example.invalid', 'hash')"
    )
    yield connection
    connection.close()


def _seed_finished_anime(db: sqlite3.Connection, *, episode_total=None) -> int:
    db.execute(
        """INSERT INTO media_monitors
           (id, user_id, anilist_id, title, season_number, expected_episodes, release_status)
           VALUES(7697, 2, 204389, 'Synthetic Fantasy Season 2', 2, 12, 'FINISHED')"""
    )
    db.execute(
        """INSERT INTO watch_entries
           (id, user_id, monitor_id, anilist_id, season_number, status,
            progress_episodes, episode_total, created_at, updated_at)
           VALUES(31, 2, 7697, 204389, 2, 'watching',
                  12, ?, '2026-10-01T00:00:00Z', '2026-12-14T05:22:14Z')""",
        (episode_total,),
    )
    db.execute(
        """INSERT INTO media_assets
           (id, monitor_id, torrent_hash, source_title, status, downloaded_once, usable_coverage_json,
            storage_backend, storage_locator)
           VALUES(901, 7697, ?, 'Synthetic Fantasy S02', 'downloaded', 1, ?, 'local', '/library/synthetic')""",
        ("a" * 40, json.dumps(list(range(1, 13)))),
    )
    return 7697


def test_completed_anime_backfills_total_and_never_loops_to_episode_one(db):
    _seed_finished_anime(db, episode_total=None)
    entry = ensure_watch_entry(db, user_id=2, monitor_id=7697, created_at="2026-12-15T00:00:00Z")
    assert entry.episode_total == 12

    titles = product_views.library_titles(db, user_id=2, lifecycle="all")
    assert len(titles) == 1
    assert titles[0]["lifecycle"] == "completed"
    assert titles[0]["next_episode"] is None

    scope = personal_scope(db, 2)
    web_playback_navigation.attach_navigation(db, titles, user_id=2, library_scope=scope)
    assert titles[0]["next_episode"] is None
    assert titles[0].get("play_url") is None

    collection = native_tv_library.collection(db, scope, kind="anime", offset=0)
    assert all(item["id"] != "7697" for item in collection["continue_watching"])
    assert len(collection["items"]) == 1
    assert collection["items"][0]["featured_path"] is None
    assert collection["items"][0]["watch_status"] == "completed"

    verified = native_tv_library.collection(db, scope, kind="anime", offset=0, verified_only=True)
    assert all(item["id"] != "7697" for item in verified["items"])

    signals = home_shell.anime_signals(db, user_id=2, titles=titles)
    assert all(sig.key != "7697" for sig in signals)


def test_local_tv_playback_updates_tv_history_hero_and_continue_watching(db, monkeypatch):
    monkeypatch.setattr(
        local_library,
        "local_tv_episode_ids",
        lambda _db, _user_id, tmdb_id: (
            {(1, ep) for ep in range(1, 5)} if tmdb_id == 236235 else set()
        ),
    )
    db.execute(
        """INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at)
           VALUES(2, 236235, ?, '2026-12-15T08:00:00Z')""",
        (
            json.dumps(
                {
                    "title": "Synthetic Drama",
                    "year": "2024",
                    "overview": "Synthetic overview.",
                    "poster_url": "/t/p/w500/poster.jpg",
                    "backdrop_url": "/t/p/w1280/backdrop.jpg",
                    "genres": ["Drama"],
                    "in_collection": 1,
                    "seasons": [{"season_number": 1, "episode_count": 8}],
                    "episodes": [
                        {"season_number": 1, "episode_number": ep, "name": f"Ep {ep}"}
                        for ep in range(1, 5)
                    ],
                }
            ),
        ),
    )
    db.execute(
        """INSERT INTO tv_history(user_id, tmdb_id, status, status_source, updated_at)
           VALUES(2, 236235, 'unwatched', 'manual', '2026-11-20T14:41:03Z')"""
    )
    for ep in (1, 2):
        db.execute(
            """INSERT INTO tv_episodes
               (user_id, tmdb_id, season_number, episode_number, metadata_json,
                watched, watch_source, plex_present, updated_at)
               VALUES(2, 236235, 1, ?, '{}', 1, 'plex', 0, '2026-12-15T06:00:00Z')""",
            (ep,),
        )

    scope = personal_scope(db, 2)
    state = {
        "user_id": 2,
        "library_id": scope.library_id,
        "domain": "tv",
        "canonical_id": "236235",
        "season_number": 1,
        "episode_number": 3,
        "position_seconds": 1420.0,
        "duration_seconds": 3000.0,
        "accepted_at": 1797319000.0,
    }
    catalog_completion.note_web_playback_started(db, state)
    history = db.execute(
        "SELECT status, status_source FROM tv_history WHERE user_id=2 AND tmdb_id=236235"
    ).fetchone()
    assert history["status"] == "watching"
    assert history["status_source"] == "plex"

    # Also prove credit_tv_completion promotes a manual 'unwatched' show to 'watching'.
    db.execute(
        "UPDATE tv_history SET status='unwatched', status_source='manual' WHERE user_id=2 AND tmdb_id=236235"
    )
    catalog_completion.credit_tv_completion(
        db,
        SimpleNamespace(user_id=2, canonical_id="236235", season_number=1, episode_number=2),
        "2026-12-15T08:00:00Z",
        source="apple_tv",
    )
    assert (
        db.execute("SELECT status FROM tv_history WHERE user_id=2 AND tmdb_id=236235").fetchone()[
            "status"
        ]
        == "watching"
    )

    db.execute(
        """INSERT INTO web_playback_resumes
           (user_id, library_id, domain, target_key, canonical_id, season_number,
            episode_number, media_version, position_seconds, duration_seconds, updated_at, revision)
           VALUES(2, ?, 'tv', 'tv-236235-1-3', '236235', 1, 3,
                  ?, 2829.0, 3011.0, 1797322245.0, 1)""",
        (scope.library_id, "0" * 64),
    )
    tv_col = native_tv_library.collection(db, scope, kind="tv", offset=0, local_mode=True)
    assert tv_col["featured"] is not None
    assert tv_col["featured"]["id"] == "236235"
    assert tv_col["featured_recent"] is True
    assert tv_col["featured"]["watch_path"] == "/plus/watch/title/tv/236235/1/3"
    assert tv_col["featured"]["episode_artwork"] == "episode-artwork/tv/236235/1/3"
    assert tv_col["continue_watching"][0]["id"] == "236235"
    assert tv_col["continue_watching"][0]["note"] == "S1 E3"

    home = home_shell.projection(db, user_id=2, library_scope=scope)
    tv_row = next(row for row in home["rows"] if row["id"] == "continue-tv")
    assert [card["title_id"] for card in tv_row["cards"]] == ["236235"]


def test_movies_domain_normalization_and_mark_watched_route(db, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    monkeypatch.setattr(connections, "read_secret", lambda *args, **kwargs: "")

    scope = personal_scope(db, 2)
    _seed_finished_anime(db, episode_total=12)
    db.execute("UPDATE watch_entries SET status='watching', progress_episodes=5 WHERE id=31")
    db.execute(
        """INSERT INTO web_playback_resumes
           (user_id, library_id, domain, target_key, canonical_id, season_number,
            episode_number, media_version, position_seconds, duration_seconds, updated_at, revision)
           VALUES(2, ?, 'anime', 'anime-7697-5', '204389', 2, 5,
                  ?, 320.0, 1440.0, 1797322000.0, 1)""",
        (scope.library_id, "0" * 64),
    )
    db.commit()

    saved = home_shell.save_spotlight_domain(db, 2, "movies")
    assert saved == "movie"

    app = FastAPI()
    app.state.templates = Jinja2Templates(directory="src/omakase/plus/templates")
    app.include_router(plus_router)

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    session_id = create_session(db, 2)
    db.commit()

    client = TestClient(app, base_url="https://testserver")
    client.cookies.set("omakase_session", session_id)
    token = csrf_token(SimpleNamespace(cookies={"omakase_session": session_id}))

    resp = client.post(
        "/plus/home/continue/mark-watched",
        json={"domain": "anime", "card_id": "7697", "csrf_token": token},
        headers={"Accept": "application/json"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"ok": True}

    row = db.execute("SELECT status, progress_episodes FROM watch_entries WHERE id=31").fetchone()
    assert row["status"] == "completed"
    assert row["progress_episodes"] == 12
    assert (
        db.execute(
            "SELECT COUNT(*) FROM web_playback_resumes WHERE user_id=2 AND canonical_id='204389'"
        ).fetchone()[0]
        == 0
    )


def test_mark_watched_on_a_watchlist_card_completes_only_that_title(db, monkeypatch):
    """A watchlist anime has no library number, so its AniList number must not be read as one."""
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")

    async def looked_up(self, user_id, tmdb_id):
        saved = json.dumps({"tmdb_id": tmdb_id, "title": "Saved series"})
        db.execute("INSERT INTO tv_catalog VALUES(?,?,?,'fixture')", (user_id, tmdb_id, saved))

    # The series is not in the collection yet, and looking it up would need TMDB.
    monkeypatch.setattr(TVService, "detail", looked_up)
    monkeypatch.setattr(connections, "read_secret", lambda *args, **kwargs: "")
    # Another show whose library number happens to equal the watchlist title's AniList number.
    db.execute(
        "INSERT INTO media_monitors(id, user_id, anilist_id, title, season_number, "
        "expected_episodes, release_status) VALUES(5081, 2, 111, 'Unrelated show', 1, 12, 'FINISHED')"
    )
    db.execute(
        "INSERT INTO anilist_plannings(user_id, anilist_id, title, status) "
        "VALUES(2, 5081, 'Saved show', 'PLANNING')"
    )
    db.execute(
        "INSERT INTO media_watchlist(user_id, kind, canonical_id, media_id, title, added_at) "
        "VALUES(2, 'tv', '900', 900, 'Saved series', '2026-12-01T00:00:00Z')"
    )
    db.commit()
    cards = {card["domain"]: card for card in home_shell._watchlist_cards(db, user_id=2)}
    assert cards["anime"]["anilist_id"] == 5081

    app = FastAPI()
    app.include_router(plus_router)
    app.dependency_overrides[get_db] = lambda: db
    session_id = create_session(db, 2)
    db.commit()
    client = TestClient(app, base_url="https://testserver")
    client.cookies.set("omakase_session", session_id)
    token = csrf_token(SimpleNamespace(cookies={"omakase_session": session_id}))

    def mark(domain, key):
        return client.post(
            "/plus/home/continue/mark-watched",
            data={"domain": domain, "card_id": key, "csrf_token": token},
            headers={"Accept": "application/json"},
        )

    assert mark("anime", cards["anime"]["key"]).status_code == 200
    assert mark("tv", cards["tv"]["key"]).status_code == 200
    # Neither a number nothing was saved under, nor another person's, is accepted.
    assert mark("anime", "anilist:424242").status_code == 422
    assert mark("anime", "anilist:x").status_code == 422

    watched = db.execute("SELECT anilist_id, status FROM watch_entries WHERE user_id=2")
    assert [tuple(row) for row in watched] == [(5081, "completed")]
    series = db.execute("SELECT status FROM tv_history WHERE user_id=2 AND tmdb_id=900")
    assert series.fetchone()[0] == "completed"
    assert home_shell._watchlist_cards(db, user_id=2) == []


def test_discover_track_normalizes_movies_and_uses_expected_episodes(db):
    db.execute(
        """INSERT INTO media_monitors
           (id, user_id, anilist_id, title, season_number, expected_episodes, release_status)
           VALUES(88, 2, 333444, 'Synthetic Series', 1, 24, 'FINISHED')"""
    )
    status_code, payload = asyncio.run(
        discover_tracking.save_discover_track(
            db,
            2,
            {
                "kind": "anime",
                "media_id": 333444,
                "title": "Synthetic Series",
                "status": "completed",
            },
        )
    )
    assert status_code == 200
    assert payload["progress"] == 24
    entry = db.execute(
        "SELECT status, progress_episodes FROM watch_entries WHERE monitor_id=88"
    ).fetchone()
    assert entry["status"] == "completed"
    assert entry["progress_episodes"] == 24

    scope = personal_scope(db, 2)
    db.execute(
        """INSERT INTO movie_catalog(user_id, imdb_id, tmdb_id, title, year, identity_verified, updated_at)
           VALUES(2, 'tt1234567', 555, 'Synthetic Film', 2024, 1, '2026-12-15T08:00:00Z')"""
    )
    db.execute(
        """INSERT INTO web_playback_resumes
           (user_id, library_id, domain, target_key, canonical_id, season_number,
            episode_number, media_version, position_seconds, duration_seconds, updated_at, revision)
           VALUES(2, ?, 'movie', 'movie-tt1234567', 'tt1234567', 0, 0,
                  ?, 900.0, 5400.0, 1797322000.0, 1)""",
        (scope.library_id, "0" * 64),
    )
    status_code, movie_payload = asyncio.run(
        discover_tracking.save_discover_track(
            db,
            2,
            {
                "kind": "movies",
                "media_id": 555,
                "imdb_id": "tt1234567",
                "title": "Synthetic Film",
                "status": "completed",
            },
        )
    )
    assert status_code == 200
    assert movie_payload["watch_status"] == "completed"
    assert (
        db.execute(
            "SELECT COUNT(*) FROM web_playback_resumes WHERE user_id=2 AND canonical_id='tt1234567'"
        ).fetchone()[0]
        == 0
    )
