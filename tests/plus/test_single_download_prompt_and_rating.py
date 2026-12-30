"""Tests for the single download confirm dialog, TV download button, and 1-10 rating picker."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader

from omakase.plus import db as db_mod
from omakase.plus import for_you
from omakase.plus.auth import create_session

TEMPLATES = Path(__file__).resolve().parents[2] / "src" / "omakase" / "plus" / "templates"


def _jinja_env():
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=True)
    env.globals.update(
        {
            "asset_version": "test",
            "csrf_token": "tok",
            "active_page": "discover",
            "email": "u@example.test",
            "display_name": "Tester",
            "avatar_available": False,
            "avatar_revision": "1",
            "movies_enabled": True,
            "households_enabled": False,
            "household_navigation": None,
            "household_request_key": "",
            "native_tv_test_enabled": False,
            "native_tv_library_enabled": False,
            "web_player_enabled": True,
            "update_available": None,
            "review_mode": False,
            "synthetic_review": False,
            "app_version": "1.0.11",
            "message": "",
            "notice": "",
            "google_enabled": False,
            "search_query": "",
            "language_settings_enabled": False,
        }
    )
    return env


def test_rating_picker_renders_horizontal_1_to_10_pills():
    env = _jinja_env()
    macro = env.get_template("_rating_picker.html").module.rating_picker
    html = macro("rating", "8.5", "test-rating")
    assert "data-rating-picker" in html
    assert 'name="rating"' in html
    assert 'value="8.5"' in html
    for n in range(1, 11):
        assert f'data-rating-option="{n}"' in html
    assert "data-rating-half" in html
    assert "data-rating-clear" in html


def test_catalog_anime_uses_direct_acquire_single_dialog():
    env = _jinja_env()
    html = env.get_template("catalog_anime.html").render(
        card={
            "anilist_id": 12345,
            "title": "Sample Anime",
            "year": 2026,
            "format": "TV",
            "episode_total": 12,
            "status": "RELEASING",
            "genres": ["Action"],
            "description": "Synopsis.",
            "poster_url": "/plus/media/12345/poster",
            "library_id": None,
            "watch_status": "unknown",
            "progress": 0,
            "rating": None,
            "trailer": None,
        },
        back_href="/plus/discover",
        back_label="For You",
    )
    assert 'action="/plus/add/acquire"' in html
    assert 'action="/plus/add/preview"' not in html
    assert "data-download-confirm" in html
    assert "Download anime" in html
    assert "data-rating-picker" in html
    assert "data-episode-stepper" in html
    assert "download-confirm-modal" in html


@pytest.mark.parametrize("anime", [False, True])
def test_tv_detail_renders_download_show_and_web_player_disabled_notice(anime):
    env = _jinja_env()
    html = env.get_template("tv_detail.html").render(
        card={
            "anime": anime,
            "tmdb_id": 555,
            "title": "Sample Show",
            "year": 2025,
            "genres": ["Drama"],
            "overview": "Plot.",
            "poster_url": "/plus/tv/555/artwork",
            "backdrop_url": "/plus/tv/555/artwork?variant=backdrop",
            "seasons": [
                {
                    "season_number": 1,
                    "name": "Season 1",
                    "episodes": [],
                    "episodes_loaded": True,
                    "released": True,
                }
            ],
            "watched_episodes": 0,
            "in_plex_episodes": 3,
            "plex_snapshot_current": False,
            "status": "unwatched",
            "status_source": "none",
            "rating": None,
            "trailer": None,
        },
        personal_requests=True,
        title_request=None,
        watch_in_app=False,
        cloud_playback=True,
        local_playback=False,
        direct_playback=True,
        cloud_episodes=set(),
        local_episodes=None,
        cloud_error=False,
        cloud_partial=False,
        featured_episode=None,
        selected_season=1,
        reviews={},
        completed_seasons=[],
        tv_error="",
    )
    assert 'action="/plus/discover/requests/submit"' in html
    assert 'name="next" value="/plus/tv/555"' in html
    assert "data-download-confirm" in html
    assert "Download show" in html
    assert f'data-confirm-kind="{"Anime" if anime else "TV Show"}"' in html
    assert ("Downloading it adds it to Anime" in html) is anime
    assert "OMAKASE_PLUS_WEB_PLAYER_ENABLED=true" in html
    assert "data-rating-picker" in html


def test_movie_detail_and_completion_review_use_dialog_and_rating_picker():
    env = _jinja_env()
    movie_html = env.get_template("movie_detail.html").render(
        card={
            "imdb_id": "tt1160419",
            "tmdb_id": 101,
            "title": "Dune",
            "year": 2021,
            "genres": [],
            "overview": "Desert.",
            "poster_url": "/plus/movies/tt1160419/artwork",
            "backdrop_url": "",
            "history": {"status": "unwatched", "status_source": "none", "rating": None},
            "display": {
                "watch_label": "Not watched",
                "status_tone": "neutral",
                "status_label": "Not in library",
                "summary": "Available to download.",
            },
            "cloud_match": False,
            "local_match": False,
            "plex_present": False,
            "state": "verifying",
            "code": "verifying",
            "requested": False,
            "requestable": True,
            "trailer": None,
        },
        watch_in_app=False,
        cloud_playback=False,
        local_playback=False,
        direct_playback=False,
        title_request=None,
        cleanup_status="",
        cleanup_enabled=False,
    )
    assert "data-download-confirm" in movie_html
    assert "Download movie" in movie_html
    assert "data-rating-picker" in movie_html

    review_html = env.get_template("media_completion_review.html").render(
        review={
            "kind_label": "movie",
            "title": "Dune",
            "year": 2021,
            "eyebrow": "Movie",
            "back_href": "/plus/movies/tt1160419",
            "post_href": "/plus/movies/completed/cleanup/execute",
            "artwork_url": "",
            "files": [],
            "can_delete": False,
            "rating": 9,
            "comment": "",
        },
        error="",
    )
    assert "data-rating-picker" in review_html
    assert 'value="9"' in review_html


def test_discover_request_next_tv_allowlist_and_open_redirect_guard(tmp_path, monkeypatch):
    import sqlite3

    from fastapi import FastAPI

    from omakase.plus.deps import get_db as deps_get_db
    from omakase.plus.routes import router as plus_router

    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "e" * 64)

    db_path = tmp_path / "omakase-plus.db"
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    db_mod.run_migrations(conn)
    conn.execute("INSERT INTO users(id, email, password_hash) VALUES(1, 'tv@example.test', 'hash')")
    conn.commit()
    sid = create_session(conn, 1)

    async def fake_submit(db, user_id, kind, title_id):
        return {"label": "Queued", "title": "Sample Show", "title_id": title_id}

    monkeypatch.setattr(for_you, "submit_request", fake_submit)

    app = FastAPI()
    app.include_router(plus_router)
    app.dependency_overrides[deps_get_db] = lambda: conn
    try:
        client = TestClient(app)
        client.cookies.set("omakase_session", sid)
        home = client.get("/plus/settings")
        assert home.status_code == 200
        # Extract CSRF token from meta tag.
        marker = 'name="csrf-token" content="'
        token = home.text.split(marker, 1)[1].split('"', 1)[0]

        ok = client.post(
            "/plus/discover/requests/submit",
            data={"kind": "tv", "title_id": "555", "next": "/plus/tv/555", "csrf_token": token},
            follow_redirects=False,
        )
        assert ok.status_code == 303
        assert ok.headers["location"].startswith("/plus/tv/555?")

        evil = client.post(
            "/plus/discover/requests/submit",
            data={
                "kind": "tv",
                "title_id": "555",
                "next": "https://evil.example/x",
                "csrf_token": token,
            },
            follow_redirects=False,
        )
        assert evil.status_code == 303
        assert evil.headers["location"].startswith("/plus/discover?")
    finally:
        conn.close()
