"""Regression tests for v0.10.8 Obsidian Cinema UI rework and personalized More Like This."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from omakase.plus import discover_hub
from omakase.plus.db import _db, run_migrations
from omakase.plus.deps import get_db as plus_get_db
from omakase.plus.media_store import upsert_monitor
from omakase.plus.routes import _login_attempts, router


@pytest.fixture(autouse=True)
def _clean_state():
    _login_attempts.clear()
    discover_hub._similar_cache.clear()
    discover_hub._tv_art_cache.clear()
    yield
    os.environ.pop("OMAKASE_PLUS_INVITE", None)
    discover_hub._similar_cache.clear()
    discover_hub._tv_art_cache.clear()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    temp_dir = tempfile.mkdtemp()
    db_path = os.path.join(temp_dir, "omakase-plus.db")

    def database():
        connection = sqlite3.connect(db_path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        run_migrations(connection)
        return connection

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[plus_get_db] = database
    test_client = TestClient(app)
    test_client.db_path = db_path
    yield test_client
    for connection in _db.values():
        connection.close()
    _db.clear()
    import shutil

    shutil.rmtree(temp_dir, ignore_errors=True)


def _signup(client: TestClient) -> int:
    os.environ["OMAKASE_PLUS_INVITE"] = "test123"
    response = client.post(
        "/plus/signup",
        data={
            "email": "viewer@example.com",
            "password": "secret123",
            "confirm_password": "secret123",
            "invite_code": "test123",
        },
        follow_redirects=False,
    )
    assert response.status_code in {302, 303}
    conn = sqlite3.connect(client.db_path)
    user_id = int(conn.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()[0])
    conn.close()
    return user_id


def test_similar_titles_anime_excludes_watched_owned_and_feedback(client):
    user_id = _signup(client)
    conn = sqlite3.connect(client.db_path)
    conn.row_factory = sqlite3.Row
    upsert_monitor(conn, user_id=user_id, anilist_id=101, title="Seed Anime", expected_episodes=12)
    upsert_monitor(
        conn, user_id=user_id, anilist_id=201, title="Owned Monitor", expected_episodes=12
    )
    conn.execute(
        """INSERT INTO watch_entries
           (user_id, anilist_id, status, progress_episodes, completed_at, updated_at)
           VALUES (?, 202, 'completed', 12, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')""",
        (user_id,),
    )
    conn.execute(
        """INSERT INTO web_playback_watch
           (user_id, library_id, anilist_id, season_number, episode_number, media_version, covered_seconds, duration_seconds, revision, last_played_at)
           VALUES (?, ?, 203, 1, 1, ?, 420, 1440, 1, '2026-12-01T00:00:00Z')""",
        (user_id, f"personal:{user_id}", "a" * 64),
    )
    conn.execute(
        """INSERT INTO anilist_plannings
           (user_id, anilist_id, title, added_at, status)
           VALUES (?, 204, 'Dropped Entry', '2026-12-01T00:00:00Z', 'DROPPED')""",
        (user_id,),
    )
    conn.execute(
        """INSERT INTO recommendation_feedback
           (user_id, source, media_id, title, feedback_type, created_at)
           VALUES (?, 'anime', 205, 'Rejected Show', 'not_for_me', '2026-12-01T00:00:00Z')""",
        (user_id,),
    )
    conn.commit()

    candidates = [
        {"id": 101, "title": "Seed Anime", "poster": "/plus/media/101/poster", "score": 82},
        {"id": 201, "title": "Owned Monitor", "poster": "/plus/media/201/poster", "score": 81},
        {"id": 202, "title": "Watched Entry", "poster": "/plus/media/202/poster", "score": 84},
        {"id": 203, "title": "Web Watched", "poster": "/plus/media/203/poster", "score": 78},
        {"id": 204, "title": "Dropped Entry", "poster": "/plus/media/204/poster", "score": 75},
        {"id": 205, "title": "Rejected Show", "poster": "/plus/media/205/poster", "score": 70},
        {
            "id": 301,
            "title": "Fresh Pick",
            "poster": "/plus/media/301/poster",
            "year": 2026,
            "episodes": 24,
            "airing": True,
            "score": 88,
        },
    ]

    with (
        patch.object(
            discover_hub, "anime_seed_recommendations", AsyncMock(return_value=candidates)
        ),
        patch.object(discover_hub, "tracker_watched_ids", AsyncMock(return_value={206})),
    ):
        result = asyncio.run(discover_hub.similar_titles(conn, user_id, "anime", "101"))
    conn.close()

    assert [item["id"] for item in result] == [301]
    assert result[0]["href"] == "/plus/catalog/anime/301?from=detail"
    assert result[0]["poster"] == "/plus/media/301/poster"
    assert result[0]["airing"] is True


def test_similar_titles_tv_and_movie_exclude_history_and_use_same_origin_art(client):
    user_id = _signup(client)
    conn = sqlite3.connect(client.db_path)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """INSERT INTO tv_history (user_id, tmdb_id, status, updated_at)
           VALUES (?, 5001, 'completed', '2026-12-01T00:00:00Z')""",
        (user_id,),
    )
    conn.execute(
        """INSERT INTO tv_catalog (user_id, tmdb_id, metadata_json, updated_at)
           VALUES (?, 5002, ?, '2026-12-01T00:00:00Z')""",
        (user_id, json.dumps({"tmdb_id": 5002, "title": "Owned Show", "in_collection": True})),
    )
    conn.execute(
        """INSERT INTO movie_catalog (user_id, imdb_id, tmdb_id, title, year, updated_at)
           VALUES (?, 'tt0007001', 1007001, 'Watched Film', 2024, '2026-12-01T00:00:00Z')""",
        (user_id,),
    )
    conn.execute(
        """INSERT INTO movie_history (user_id, imdb_id, tmdb_id, status, created_at, updated_at)
           VALUES (?, 'tt0007001', 1007001, 'watching', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')""",
        (user_id,),
    )
    conn.execute(
        """INSERT INTO movie_catalog (user_id, imdb_id, tmdb_id, title, year, updated_at)
           VALUES (?, 'tt0007002', 1007002, 'Owned Film', 2025, '2026-12-01T00:00:00Z')""",
        (user_id,),
    )
    conn.execute(
        """INSERT INTO movie_requests (user_id, imdb_id, requested_edition, state, detail, created_at, updated_at)
           VALUES (?, 'tt0007002', 'default', 'requested', 'Requested', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')""",
        (user_id,),
    )
    conn.commit()

    async def fake_seerr(_self, _service, endpoint, params=None):
        if "/tv/" in endpoint:
            return {
                "results": [
                    {"id": 5001, "name": "Watched TV", "posterPath": "/w.jpg"},
                    {"id": 5002, "name": "Owned Show", "posterPath": "/o.jpg"},
                    {
                        "id": 5003,
                        "name": "Fresh Detective",
                        "posterPath": "/fresh.jpg",
                        "firstAirDate": "2026-01-10",
                        "voteAverage": 8.4,
                    },
                ]
            }
        if "/movie/" in endpoint:
            return {
                "results": [
                    {"id": 1007001, "title": "Watched Film", "posterPath": "/mw.jpg"},
                    {"id": 1007002, "title": "Owned Film", "posterPath": "/mo.jpg"},
                    {
                        "id": 1007003,
                        "title": "Fresh Cinema",
                        "posterPath": "/mfresh.jpg",
                        "voteAverage": 7.9,
                    },
                ]
            }
        return {"results": []}

    async def fake_meta(_self, tid: int):
        return {
            "imdb_id": f"tt{tid}",
            "tmdb_id": tid,
            "title": "Fresh Cinema",
            "year": 2026,
            "poster_url": "https://image.tmdb.org/t/p/w342/mfresh.jpg",
        }

    async def fake_cache(_self, _kind, _tid, loader):
        return await loader(), False

    with (
        patch.object(discover_hub.MovieService, "_json", fake_seerr),
        patch.object(discover_hub.MovieService, "_metadata", fake_meta),
        patch.object(discover_hub.MovieDiscoveryService, "_cache", fake_cache),
    ):
        tv_rows = asyncio.run(discover_hub.similar_titles(conn, user_id, "tv", "4999"))
        movie_rows = asyncio.run(discover_hub.similar_titles(conn, user_id, "movie", "6999"))
    conn.close()

    assert [row["id"] for row in tv_rows] == [5003]
    assert tv_rows[0]["poster"] == "/plus/discover/tv-art/5003"
    assert [row["id"] for row in movie_rows] == ["tt1007003"]
    assert movie_rows[0]["poster"] == "/plus/movies/tt1007003/artwork"


def test_similar_route_and_static_script_serve_cleanly(client):
    _signup(client)
    js_response = client.get("/plus/static/more-like-this.js")
    assert js_response.status_code == 200
    assert "IntersectionObserver" in js_response.text

    sample = [
        {
            "id": 444,
            "kind": "anime",
            "title": "Recommended Classic",
            "href": "/plus/catalog/anime/444?from=detail",
            "poster": "/plus/media/444/poster",
            "year": 2025,
            "format": "TV",
            "episodes": 12,
            "airing": False,
            "score": 86,
            "score_label": "AniList",
        }
    ]
    with patch.object(discover_hub, "similar_titles", AsyncMock(return_value=sample)):
        rail = client.get("/plus/similar/anime/101")
    assert rail.status_code == 200
    assert "More Like This" in rail.text
    assert "Recommended Classic" in rail.text
    assert "/plus/media/444/poster" in rail.text


def test_requests_nas_metric_receipts_tones_and_home_switcher(client, tmp_path):
    _signup(client)
    sample_home = {
        "banner": {
            "domain": "anime",
            "title": "Solo Leveling",
            "eyebrow": "CONTINUE ANIME · EP 4",
            "media_detail": "Episode 4 of 12",
            "progress": {"percent": 45, "remaining_label": "12m left"},
            "play_url": "/plus/watch/151807/4",
            "play_label": "Resume · Ep 4",
            "detail_url": "/plus/library/1",
            "artwork": {
                "landscape": "/plus/media/151807/poster",
                "poster": "/plus/media/151807/poster",
            },
        },
        "banner_choices": [
            {
                "domain": "anime",
                "title": "Solo Leveling",
                "eyebrow": "CONTINUE ANIME · EP 4",
                "media_detail": "Episode 4 of 12",
                "progress": {"percent": 45, "remaining_label": "12m left"},
                "play_url": "/plus/watch/151807/4",
                "play_label": "Resume · Ep 4",
                "detail_url": "/plus/library/1",
                "artwork": {
                    "landscape": "/plus/media/151807/poster",
                    "poster": "/plus/media/151807/poster",
                },
            },
            {
                "domain": "movie",
                "title": "Night Drive",
                "eyebrow": "CONTINUE MOVIE",
                "media_detail": "2025",
                "progress": {"percent": 20, "remaining_label": "1h 12m left"},
                "play_url": "/plus/movies/tt0009001",
                "play_label": "Resume movie",
                "detail_url": "/plus/movies/tt0009001",
                "artwork": {
                    "landscape": "/plus/movies/tt0009001/artwork",
                    "poster": "/plus/movies/tt0009001/artwork",
                },
            },
        ],
        "rows": [],
        "layout": {"rows": [], "updated_at": None},
        "empty": False,
    }
    with patch("omakase.plus.routes.home_view", return_value={"home": sample_home}):
        home = client.get("/plus/home")
    assert home.status_code == 200
    assert "data-feature-select" in home.text
    assert 'aria-label="Spotlight category"' in home.text
    assert 'class="home-feature-controls"' not in home.text
    assert "data-feature-next" not in home.text

    summary_mock = {
        "backend": "local",
        "mounted": True,
        "ready": True,
        "root": str(tmp_path),
        "disk": {
            "free_label": "3.25 TB",
            "used_label": "1.75 TB",
            "total_label": "5 TB",
            "percent": 35,
            "free_percent": 65,
        },
    }
    with patch("omakase.plus.local_library.library_storage_summary", return_value=summary_mock):
        reqs = client.get("/plus/requests")
    assert reqs.status_code == 200
    assert "1.75 TB used" in reqs.text
    assert "65% free" in reqs.text
    assert "requests-category is-empty" in reqs.text

    receipts = client.get("/plus/receipts")
    assert receipts.status_code == 200
    assert 'data-kpi-tone="neutral"' in receipts.text


def test_detail_templates_wire_more_like_this_and_templates_stay_csp_clean():
    templates_dir = Path(__file__).resolve().parents[2] / "src/omakase/plus/templates"
    receipts_tpl = (templates_dir / "receipts.html").read_text(encoding="utf-8")
    assert "data-status-tone=" in receipts_tpl
    assert "'recoverable'" in receipts_tpl
    assert 'data-kpi-tone="neutral"' in receipts_tpl
    for name in ("title.html", "tv_detail.html", "movie_detail.html", "catalog_anime.html"):
        text = (templates_dir / name).read_text(encoding="utf-8")
        assert "data-similar-url" in text, f"{name} missing data-similar-url"
        assert "more-like-this.js" in text, f"{name} missing more-like-this.js"

    checked_templates = [
        "_settings_nav.html",
        "_settings_overview.html",
        "_settings_storage.html",
        "_similar_rail.html",
        "_discover_rows.html",
        "_season_picker.html",
        "requests.html",
        "receipts.html",
        "home.html",
        "tv_detail.html",
        "title.html",
        "movie_detail.html",
        "catalog_anime.html",
        "settings.html",
        "health.html",
        "setup.html",
    ]
    for name in checked_templates:
        text = (templates_dir / name).read_text(encoding="utf-8")
        assert not re.search(r"\sstyle\s*=", text), f"Inline style= found in {name}"
        assert not re.search(r"\sonerror\s*=", text), f"Inline onerror= found in {name}"


def test_posters_artwork_hints_skip_graphql_and_reject_untrusted_hosts(tmp_path, monkeypatch):
    from omakase.plus import posters

    posters._ARTWORK_HINTS.clear()
    monkeypatch.setattr(posters, "poster_cache_root", lambda: tmp_path)

    # Untrusted host is ignored.
    posters.remember_artwork_url(12345, "poster", "https://evil.example.com/p.jpg")
    assert (12345, "poster") not in posters._ARTWORK_HINTS

    # Trusted s4.anilist.co URL is fetched directly without GraphQL POST.
    trusted = "https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/bx12345-test.jpg"
    posters.remember_artwork_url(12345, "poster", trusted)
    jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
    requests_seen: list[tuple[str, str]] = []

    class FakeResp:
        def __init__(self, payload: bytes):
            self.headers = {"content-type": "image/jpeg", "content-length": str(len(payload))}
            self._payload = payload

        def raise_for_status(self):
            return None

        async def aiter_bytes(self):
            yield self._payload

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class FakeClient:
        def stream(self, method: str, url: str, **_kwargs):
            requests_seen.append((method, url))
            assert method == "GET" and url == trusted
            return FakeResp(jpeg)

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def fake_pool(_client):
        yield FakeClient()

    monkeypatch.setattr(posters, "_poster_client", fake_pool)
    payload, content_type = asyncio.run(posters.poster_bytes(12345, cache_root=tmp_path))
    assert content_type == "image/jpeg" and payload == jpeg
    assert requests_seen == [("GET", trusted)]


def test_home_spotlight_preference_ordering_and_detail_overflow(client):
    from omakase.plus import home_shell

    user_id = _signup(client)
    csrf_html = client.get("/plus/home").text
    token = re.search(r'name="csrf_token" value="([^"]+)"', csrf_html).group(1)

    res = client.post(
        "/plus/home/spotlight",
        data={"domain": "anime", "csrf_token": token},
    )
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "spotlight_domain": "anime"}

    conn = sqlite3.connect(client.db_path)
    conn.row_factory = sqlite3.Row
    assert home_shell.load_layout(conn, user_id)["spotlight_domain"] == "anime"

    rows = [
        {
            "id": "continue-movies",
            "cards": [
                {
                    "domain": "movie",
                    "key": "tt1",
                    "title": "Newer Movie",
                    "title_id": "tt1",
                    "subtitle": "Movie",
                    "detail_label": "Resume",
                    "progress": {"percent": 15, "remaining_label": "80 min left"},
                    "episode": {
                        "season": None,
                        "episode": None,
                        "next_episode": None,
                        "next_playable": False,
                    },
                    "play_url": "/plus/watch/title/movie/tt1?play=1",
                    "play_label": "Resume",
                    "play_action": "resume",
                    "detail_url": "/plus/movies/tt1",
                    "artwork": {"landscape": "/m.jpg", "banner": None, "poster": "/mp.jpg"},
                    "last_watch_at": "2026-12-05T05:00:00Z",
                    "sort_key": "movie:tt1",
                    "anime": None,
                }
            ],
        },
        {
            "id": "continue-anime",
            "cards": [
                {
                    "domain": "anime",
                    "key": "1",
                    "title": "Preferred Anime",
                    "title_id": "1",
                    "subtitle": "Ep 4",
                    "detail_label": "Up next",
                    "progress": {"percent": None, "remaining_label": ""},
                    "episode": {
                        "season": 1,
                        "episode": 4,
                        "next_episode": 4,
                        "next_playable": True,
                    },
                    "play_url": "/plus/watch/1/4",
                    "play_label": "Play Ep 4",
                    "play_action": "play-next",
                    "detail_url": "/plus/library/1",
                    "artwork": {
                        "landscape": "/plus/series/artwork/anime/1/4",
                        "banner": "/plus/media/99/banner?display=hero-v3",
                        "poster": "/plus/media/99/poster",
                    },
                    "last_watch_at": "2026-12-04T12:00:00Z",
                    "sort_key": "anime:1",
                    "anime": {"episode_total": 12, "progress_episodes": 3},
                }
            ],
        },
    ]
    choices = home_shell.select_banner_choices(
        rows, preferred_domain=home_shell.load_layout(conn, user_id)["spotlight_domain"]
    )
    conn.close()
    assert [c["domain"] for c in choices] == ["anime", "movie"]
    assert choices[0]["artwork"]["landscape"] == "/plus/series/artwork/anime/1/4"

    series_css = (
        Path(__file__).resolve().parents[2] / "src/omakase/plus/static/series-detail.css"
    ).read_text(encoding="utf-8")
    assert "overflow: visible" in series_css
    assert '.series-hero-facts:has(.app-listbox [aria-expanded="true"])' not in series_css
    assert ':has(.app-listbox [aria-expanded="true"])' in series_css


def test_home_hides_attention_and_recent_changes_and_supports_hide_continue(client):
    from omakase.plus import home_shell

    user_id = _signup(client)
    home_html = client.get("/plus/home").text
    assert "Waiting on a few things" not in home_html
    assert "Recent changes" not in home_html
    assert "attention-strip" not in home_html
    assert "recent-section" not in home_html

    csrf_html = client.get("/plus/home").text
    token = re.search(r'name="csrf_token" value="([^"]+)"', csrf_html).group(1)

    hide_res = client.post(
        "/plus/home/continue/hide",
        data={"domain": "anime", "card_id": "42", "csrf_token": token},
        headers={"Accept": "application/json"},
    )
    assert hide_res.status_code == 200
    assert hide_res.json() == {"ok": True}

    conn = sqlite3.connect(client.db_path)
    conn.row_factory = sqlite3.Row
    hidden_map = home_shell.load_layout(conn, user_id)["hidden_continue"]
    conn.close()
    assert "anime:42" in hidden_map

    stale_signal = home_shell.ContinueSignal(
        domain="anime",
        key="42",
        title="Paused Show",
        last_watch_at="2020-01-01T00:00:00Z",
    )
    assert home_shell._filter_hidden_signals([stale_signal], hidden_map) == []
    newer_signal = home_shell.ContinueSignal(
        domain="anime",
        key="42",
        title="Resumed Later",
        last_watch_at="2099-01-01T00:00:00Z",
    )
    assert home_shell._filter_hidden_signals([newer_signal], hidden_map) == [newer_signal]


def test_notifications_emit_high_signal_request_issues_only(client):
    from omakase.plus import notifications

    user_id = _signup(client)
    conn = sqlite3.connect(client.db_path)
    conn.row_factory = sqlite3.Row
    # Single-failure anime must NOT notify; 2+ consecutive failures with no active/downloaded assets MUST notify.
    conn.execute(
        "INSERT INTO media_monitors(id, user_id, anilist_id, title, active, consecutive_failures, last_checked_at) "
        "VALUES(10, ?, 1001, 'One Retry Show', 1, 1, '2026-12-05T01:00:00Z'), "
        "(11, ?, 1002, 'Failing Show', 1, 2, '2026-12-05T02:00:00Z')",
        (user_id, user_id),
    )
    conn.execute(
        "INSERT INTO for_you_requests(user_id, kind, title_id, title) VALUES "
        "(?, 'anime', 1001, 'One Retry Show'), (?, 'anime', 1002, 'Failing Show'), "
        "(?, 'tv', 505, 'Unconfirmed TV')",
        (user_id, user_id, user_id),
    )
    conn.execute(
        "INSERT INTO tv_provider_requests(user_id, kind, title_id, origin, submission, changed_at) "
        "VALUES(?, 'tv', 505, 'viewer', 'unconfirmed', '2026-12-05T03:00:00Z')",
        (user_id,),
    )
    conn.execute(
        "INSERT INTO movie_catalog(user_id, imdb_id, tmdb_id, title, poster_url, updated_at) "
        "VALUES(?, 'tt1234567', 999, 'Missing Film', 'https://image.tmdb.org/t/p/w500/abc.jpg', '2026-12-05T04:00:00Z')",
        (user_id,),
    )
    conn.execute(
        "INSERT INTO movie_requests(user_id, imdb_id, state, code, detail, created_at, updated_at) "
        "VALUES(?, 'tt1234567', 'unavailable', 'no_release', 'No release', '2026-12-05T04:00:00Z', '2026-12-05T04:00:00Z')",
        (user_id,),
    )
    conn.commit()

    feed = notifications.notification_feed(conn, user_id=user_id)
    issue_items = [item for item in feed["items"] if item["kind"] == "request_issue"]
    assert {item["title"] for item in issue_items} == {
        "Failing Show",
        "Unconfirmed TV",
        "Missing Film",
    }
    movie_issue = next(i for i in issue_items if i["title"] == "Missing Film")
    assert movie_issue["artwork_url"] == "/plus/movies/tt1234567/artwork"
    assert movie_issue["actions"][0]["kind"] == "review_issue"
    assert notifications.set_notification_state(
        conn, user_id=user_id, notification_id=movie_issue["id"], action="dismiss"
    )
    conn.commit()
    after = notifications.notification_feed(conn, user_id=user_id)
    assert all(item["title"] != "Missing Film" for item in after["items"])
    conn.close()


def test_anime_request_detail_builds_episode_progress_and_live_transfers_hook(client):
    from omakase.plus import request_status

    _signup(client)
    monitor = {
        "id": 7737,
        "season_number": 1,
        "format": "TV",
        "release_status": "RELEASING",
        "aired_episodes": 8,
        "expected_episodes": 12,
        "next_airing_at": 1796459400,
        "last_checked_at": "2026-12-05T05:00:00Z",
        "last_success_at": "2026-12-05T05:00:00Z",
        "updated_at": "2026-12-05T05:00:00Z",
        "active": 1,
        "last_result": "Searching",
    }
    model = request_status.build_anime(
        anilist_id=195571,
        title="The Vermilion Mask",
        created_at="2026-12-05T04:00:00Z",
        monitor=monitor,
        playable=True,
        ready_episodes={1, 2, 3, 4},
    )
    assert model["progress"] == {
        "ready": 4,
        "expected": 12,
        "aired": 8,
        "percent": 33,
        "is_movie": False,
    }
    assert model["anime_progress_meta"]["release_status"] == "Releasing weekly"
    assert len(model["anime_episodes"]) == 12
    assert model["anime_episodes"][0]["status"] == "Ready to watch"
    assert model["anime_episodes"][6]["status"] == "Aired · searching"
    assert model["anime_episodes"][10]["status"] == "Not aired yet"

    detail_tpl = (
        Path(__file__).resolve().parents[2] / "src/omakase/plus/templates/request_detail.html"
    ).read_text(encoding="utf-8")
    assert "data-request-live-transfers" in detail_tpl
    assert "item.anime_episodes" in detail_tpl


def test_anime_seed_recommendations_backfills_prequel_and_genre_catalog(monkeypatch):
    from omakase.plus import discover_hub

    discover_hub._seed_recs.clear()

    async def fake_query(_client, _query, variables):
        if variables["id"] == 204389:
            return {
                "Media": {
                    "id": 204389,
                    "genres": ["Action", "Fantasy"],
                    "relations": {
                        "edges": [
                            {"relationType": "PREQUEL", "node": {"id": 180523, "type": "ANIME"}}
                        ]
                    },
                    "recommendations": {
                        "nodes": [
                            {
                                "rating": 5,
                                "mediaRecommendation": {
                                    "id": 5001,
                                    "title": {"english": "Direct Pick"},
                                    "genres": ["Action", "Fantasy"],
                                    "averageScore": 82,
                                },
                            }
                        ]
                    },
                }
            }
        return {
            "Media": {
                "id": 180523,
                "genres": ["Action", "Fantasy"],
                "relations": {"edges": []},
                "recommendations": {
                    "nodes": [
                        {
                            "rating": 9,
                            "mediaRecommendation": {
                                "id": 5002,
                                "title": {"english": "Prequel Pick"},
                                "genres": ["Action", "Fantasy"],
                                "averageScore": 84,
                            },
                        }
                    ]
                },
            }
        }

    catalog_stub = (
        {"id": 5003, "title": "Catalog Match", "genres": ("Action", "Fantasy"), "score": 88},
        {"id": 5004, "title": "Off Genre", "genres": ("Sports",), "score": 90},
    )
    monkeypatch.setattr(discover_hub, "_anilist_query", fake_query)
    monkeypatch.setattr(discover_hub, "anime_catalog", AsyncMock(return_value=catalog_stub))

    cards = asyncio.run(discover_hub.anime_seed_recommendations(204389))
    assert [c["id"] for c in cards] == [5001, 5002, 5003]
    discover_hub._seed_recs.clear()
