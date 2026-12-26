"""Tests for v0.10.1 Settings NAS telemetry, service logos, unified mastheads, and live Requests transfers."""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from omakase.plus import connections, local_library, transfer_activity
from omakase.plus.db import _db, run_migrations
from omakase.plus.deps import get_db as plus_get_db
from omakase.plus.media_store import upsert_monitor
from omakase.plus.routes import _login_attempts, router
from omakase.plus.secrets import store_secret


@pytest.fixture(autouse=True)
def _clear_login_state():
    _login_attempts.clear()
    local_library.invalidate_cache()
    transfer_activity._MIGRATION_SAMPLE.clear()
    yield
    os.environ.pop("OMAKASE_PLUS_INVITE", None)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    monkeypatch.setenv("OMAKASE_PLUS_HOUSEHOLDS_ENABLED", "true")
    monkeypatch.setenv("OMAKASE_ALLOW_PRIVATE_CATALOG_URLS", "true")
    lib_root = tmp_path / "media-library"
    (lib_root / "movies" / "Caveat (2020) {imdb-tt7917178}").mkdir(parents=True)
    (lib_root / "movies" / "Caveat (2020) {imdb-tt7917178}" / "Caveat.2020.mkv").write_bytes(
        b"0" * 4096
    )
    (lib_root / "tv" / "The Office (2005) {tmdb-2316}" / "Season 01").mkdir(parents=True)
    (
        lib_root / "tv" / "The Office (2005) {tmdb-2316}" / "Season 01" / "The.Office.US.S01E01.mkv"
    ).write_bytes(b"0" * 4096)
    (lib_root / "anime" / "Frieren {anilist-154587}" / "Season 01").mkdir(parents=True)
    (
        lib_root / "anime" / "Frieren {anilist-154587}" / "Season 01" / "Frieren S01E01.mkv"
    ).write_bytes(b"0" * 4096)
    receipts_root = tmp_path / "receipts"
    receipts_root.mkdir()
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib_root))
    monkeypatch.setenv("OMAKASE_RECEIPTS_ROOT", str(receipts_root))

    temp_dir = tempfile.mkdtemp()
    db_path = os.path.join(temp_dir, "omakase-plus.db")

    def database():
        conn = sqlite3.connect(db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        run_migrations(conn)
        return conn

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[plus_get_db] = database
    tc = TestClient(app)
    tc.db_path = db_path
    tc.receipts_root = receipts_root
    yield tc
    for conn in _db.values():
        conn.close()
    _db.clear()
    shutil.rmtree(temp_dir, ignore_errors=True)


def _signup_local(client: TestClient) -> int:
    os.environ["OMAKASE_PLUS_INVITE"] = "test123"
    resp = client.post(
        "/plus/signup",
        data={
            "email": "owner@example.com",
            "password": "secret123",
            "confirm_password": "secret123",
            "invite_code": "test123",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 302
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        user_id = int(
            db.execute("SELECT id FROM users WHERE email='owner@example.com'").fetchone()["id"]
        )
        store_secret(db, user_id, "preferred_playback_provider", "local")
        db.commit()
    return user_id


def test_new_service_logos_are_served_and_provenance_is_blocked(client):
    _signup_local(client)
    for service in ("qbittorrent", "radarr", "sonarr"):
        r = client.get(f"/plus/static/services/{service}.png")
        assert r.status_code == 200
        assert r.headers["content-type"] == "image/png"
        assert r.content.startswith(b"\x89PNG")
    assert client.get("/plus/static/services/provenance.json").status_code == 404


def test_settings_storage_and_connections_work_with_households_and_local_telemetry(client):
    uid = _signup_local(client)
    fixture_key = "test-" + "key-1"
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        connections.save_connection(
            db, uid, "radarr", url="http://192.0.2.10:7878", api_key=fixture_key
        )
        connections.save_connection(
            db, uid, "sonarr", url="http://192.0.2.10:8989", api_key=fixture_key
        )

    overview = client.get("/plus/settings")
    assert overview.status_code == 200
    assert "Local storage or NAS" in overview.text
    assert "/plus/receipts" in overview.text

    storage = client.get("/plus/settings/storage")
    assert storage.status_code == 200
    assert "Local or NAS storage" in storage.text
    assert "Straight from your mounted library" in storage.text
    assert "Mounted and in use" in storage.text

    conns = client.get("/plus/settings/connections")
    assert conns.status_code == 200
    assert "/plus/static/services/qbittorrent.png" in conns.text
    assert "/plus/static/services/radarr.png" in conns.text
    assert "/plus/static/services/sonarr.png" in conns.text
    assert "Local storage" in conns.text


def test_unified_collection_mastheads_and_local_labels_across_libraries(client):
    uid = _signup_local(client)
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        upsert_monitor(
            db,
            user_id=uid,
            anilist_id=154587,
            title="Frieren",
            format="TV",
            expected_episodes=28,
        )
        db.execute(
            "INSERT INTO movie_catalog(user_id,imdb_id,title,year,identity_verified,updated_at) "
            "VALUES(?, 'tt7917178', 'Caveat', 2020, 1, '2026-12-03T00:00:00Z')",
            (uid,),
        )
        db.execute(
            "INSERT INTO tv_catalog(user_id,tmdb_id,metadata_json,updated_at) "
            "VALUES(?, 2316, ?, '2026-12-03T00:00:00Z')",
            (
                uid,
                json.dumps(
                    {"tmdb_id": 2316, "title": "The Office", "year": 2005, "in_collection": True}
                ),
            ),
        )
        db.commit()

    for path, title, more in (
        ("/plus/library", "Anime", "/plus/discover"),
        ("/plus/movies", "Movies", "/plus/discover?kind=movies"),
        ("/plus/tv", "TV Shows", "/plus/discover?kind=tv"),
    ):
        resp = client.get(path)
        assert resp.status_code == 200
        assert '<header class="head' in resp.text
        assert re.search(rf"<h1[^>]*>\s*{title}\b", resp.text)
        assert f'href="{more}"' in resp.text
        # Playing from local storage, no title is said to be in the cloud.
        assert "Real-Debrid" not in resp.text.split('<main id="main-content"', 1)[1]


def test_live_transfers_api_and_requests_page_combine_migration_and_queues(client, tmp_path):
    uid = _signup_local(client)
    (Path(client.receipts_root) / "migration-progress.json").write_text(
        json.dumps(
            {
                "status": "running",
                "started_at": "2026-12-03T01:00:00Z",
                "updated_at": "2026-12-03T02:00:00Z",
                "total_titles_count": 49,
                "completed_titles_count": 28,
                "total_files": 758,
                "completed_files": 412,
                "total_bytes": 2_000_000_000_000,
                "completed_bytes": 500_000_000_000,
                "current_title": "Banshee",
                "current_file": "Banshee.S01E01.mkv",
                "failed_count": 2,
            }
        ),
        encoding="utf-8",
    )

    fixture_key = "test-" + "key-1"
    fixture_qb = "admin:" + "testpass"
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        connections.save_connection(
            db, uid, "qbittorrent", url="http://192.0.2.10:8080", api_key=fixture_qb
        )
        connections.save_connection(
            db, uid, "radarr", url="http://192.0.2.10:7878", api_key=fixture_key
        )
        connections.save_connection(
            db, uid, "sonarr", url="http://192.0.2.10:8989", api_key=fixture_key
        )

        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            port = request.url.port
            if port == 8080 and path == "/api/v2/auth/login":
                return httpx.Response(204, headers={"Set-Cookie": "SID=abc; path=/"})
            if port == 8080 and path == "/api/v2/torrents/info":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "hash": "a" * 40,
                            "name": "Example.Anime.1080p",
                            "state": "downloading",
                            "progress": 0.45,
                            "dlspeed": 15_728_640,
                            "upspeed": 524_288,
                            "completed": 450_000_000,
                            "total_size": 1_000_000_000,
                            "eta": 35,
                            "category": "omakase",
                        }
                    ],
                )
            if port == 8080 and path == "/api/v2/transfer/info":
                return httpx.Response(
                    200, json={"dl_info_speed": 15_728_640, "up_info_speed": 524_288}
                )
            if port == 7878 and path == "/api/v3/queue":
                return httpx.Response(
                    200,
                    json={
                        "records": [
                            {
                                "id": 11,
                                "title": "Example Movie 2024",
                                "size": 2_000_000_000,
                                "sizeleft": 1_000_000_000,
                                "status": "downloading",
                                "trackedDownloadState": "downloading",
                                "timeleft": "00:05:10",
                                "quality": {"quality": {"name": "WEBDL-1080p"}},
                            }
                        ]
                    },
                )
            if port == 8989 and path == "/api/v3/queue":
                return httpx.Response(
                    200,
                    json={
                        "records": [
                            {
                                "id": 22,
                                "title": "Example.Show.S02E03",
                                "series": {"title": "Example Show"},
                                "episode": {"seasonNumber": 2, "episodeNumber": 3},
                                "size": 1_000_000_000,
                                "sizeleft": 250_000_000,
                                "status": "downloading",
                                "trackedDownloadState": "downloading",
                                "timeleft": "00:01:20",
                                "quality": {"quality": {"name": "Bluray-1080p"}},
                            }
                        ]
                    },
                )
            return httpx.Response(404)

        data = asyncio.run(
            transfer_activity.collect_live_transfers(
                db,
                uid,
                transport=httpx.MockTransport(handler),
                receipts_root=Path(client.receipts_root),
            )
        )
        assert data["migration"]["present"] is True
        assert data["migration"]["active"] is True
        assert data["migration"]["percent"] == 25.0
        assert data["summary"]["active_count"] == 4
        assert data["summary"]["download_label"] == "15.0 MB/s"
        assert [i["source"] for i in data["items"]] == ["qbittorrent", "radarr", "sonarr"]
        assert data["items"][2]["title"] == "Example Show · S02E03"

    # Unreachable local services degrade gracefully without raising on the HTTP routes.
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        connections.disconnect_connection(db, uid, "qbittorrent")
        connections.disconnect_connection(db, uid, "radarr")
        connections.disconnect_connection(db, uid, "sonarr")

    live_resp = client.get("/plus/api/transfers/live")
    assert live_resp.status_code == 200
    payload = live_resp.json()
    assert payload["migration"]["present"] is True
    assert payload["storage"]["mounted"] is True

    req_page = client.get("/plus/requests")
    assert req_page.status_code == 200
    assert 'id="tab-requests-titles"' in req_page.text
    assert 'id="tab-requests-torrents"' in req_page.text
    assert 'style="' not in req_page.text
    assert "onerror=" not in req_page.text
    assert "Moving your library from Real-Debrid" in req_page.text
    assert "Banshee.S01E01.mkv" in req_page.text
    assert "Send to Riven" not in req_page.text

    receipts_page = client.get("/plus/receipts")
    assert receipts_page.status_code == 200
    assert "/plus/static/receipts.css" in receipts_page.text
    assert 'style="' not in receipts_page.text
    assert "receipts-page" in receipts_page.text


def test_collect_live_transfers_deduplicates_matching_arr_hash_and_maps_by_title(client):
    uid = _signup_local(client)
    shared_hash = "b" * 40
    fixture_key = "test-" + "key-1"
    fixture_qb = "admin:" + "testpass"

    def handler(request: httpx.Request) -> httpx.Response:
        port = request.url.port
        path = request.url.path
        if port == 8080 and path == "/api/v2/auth/login":
            return httpx.Response(204, headers={"Set-Cookie": "SID=abc; path=/"})
        if port == 8080 and path == "/api/v2/torrents/info":
            return httpx.Response(
                200,
                json=[
                    {
                        "hash": shared_hash.lower(),
                        "name": "Ray.Donovan.S06E03.1080p.WEB-DL",
                        "state": "downloading",
                        "progress": 0.5,
                        "dlspeed": 1_048_576,
                        "upspeed": 0,
                        "completed": 500_000_000,
                        "total_size": 1_000_000_000,
                        "eta": 500,
                        "category": "sonarr",
                    }
                ],
            )
        if port == 8080 and path == "/api/v2/transfer/info":
            return httpx.Response(200, json={"dl_info_speed": 1_048_576, "up_info_speed": 0})
        if port == 8989 and path == "/api/v3/queue":
            return httpx.Response(
                200,
                json={
                    "records": [
                        {
                            "id": 99,
                            "downloadId": shared_hash.upper(),
                            "title": "Ray.Donovan.S06E03.1080p.WEB-DL",
                            "series": {"title": "Ray Donovan"},
                            "episode": {"seasonNumber": 6, "episodeNumber": 3},
                            "size": 1_000_000_000,
                            "sizeleft": 500_000_000,
                            "status": "downloading",
                            "trackedDownloadState": "downloading",
                            "timeleft": "00:08:20",
                            "quality": {"quality": {"name": "WEBDL-1080p"}},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        connections.save_connection(
            db, uid, "qbittorrent", url="http://192.0.2.10:8080", api_key=fixture_qb
        )
        connections.save_connection(
            db, uid, "sonarr", url="http://192.0.2.10:8989", api_key=fixture_key
        )
        data = asyncio.run(
            transfer_activity.collect_live_transfers(
                db, uid, transport=httpx.MockTransport(handler)
            )
        )
    assert len(data["items"]) == 1
    assert data["items"][0]["title"] == "Ray Donovan · S06E03"
    assert data["items"][0]["speed_label"] == "1.0 MB/s"
    assert "Sonarr · WEBDL-1080p" in data["items"][0]["meta"]
    assert data["by_title"]["ray donovan"]["speed_label"] == "1.0 MB/s"
    assert data["by_title"]["ray donovan"]["downloading"] == 1


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (httpx.Response(200, json=[]), ""),
        (httpx.Response(502), "Can't reach qBittorrent and Sonarr right now."),
        (httpx.Response(200, text="<html>Sign in</html>"), "Can't reach qBittorrent right now."),
    ],
)
def test_an_app_that_does_not_answer_is_not_reported_as_idle(client, answer, message):
    uid = _signup_local(client)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/auth/login":
            return httpx.Response(204, headers={"Set-Cookie": "SID=abc; path=/"})
        if request.url.path == "/api/v2/torrents/info":
            return answer
        if request.url.path == "/api/v2/transfer/info":
            return httpx.Response(200, json={})
        if answer.status_code != 200:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(200, json={"records": []})

    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        connections.save_connection(
            db, uid, "qbittorrent", url="http://192.0.2.10:8080", api_key="admin:" + "testpass"
        )
        connections.save_connection(
            db, uid, "sonarr", url="http://192.0.2.10:8989", api_key="test-" + "key-1"
        )
        data = asyncio.run(
            transfer_activity.collect_live_transfers(
                db, uid, transport=httpx.MockTransport(handler)
            )
        )

    assert data["items"] == []
    assert data["unreachable_message"] == message
    assert bool(data["unreachable"]) == bool(message)


@pytest.mark.parametrize("message", ["", "Can't reach qBittorrent right now."])
def test_the_downloads_page_says_when_an_app_cannot_be_reached(client, monkeypatch, message):
    _signup_local(client)

    async def answer(db, user_id, **_):
        return {"items": [], "summary": {}, "unreachable_message": message}

    monkeypatch.setattr(transfer_activity, "collect_live_transfers", answer)
    page = html.unescape(client.get("/plus/requests").text)

    warning = re.search(r"<div [^>]*data-transfers-unreachable( hidden)?>", page)
    idle = re.search(r"<p [^>]*data-transfers-idle( hidden)?>", page)
    assert (warning[1] is None) == bool(message)
    assert (idle[1] is None) == (not message)
    assert message in page


def test_library_titles_hides_user_removed_inactive_monitors_from_home(client):
    from omakase.plus import product_views

    uid = _signup_local(client)
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        removed_id = upsert_monitor(
            db,
            user_id=uid,
            anilist_id=999001,
            title="Removed Movie",
            format="MOVIE",
            expected_episodes=1,
            active=False,
        )
        db.execute(
            "UPDATE media_monitors SET active=0, last_result='USER_REMOVAL_COMPLETE' WHERE id=?",
            (removed_id,),
        )
        upsert_monitor(
            db,
            user_id=uid,
            anilist_id=154587,
            title="Frieren",
            format="TV",
            expected_episodes=28,
            active=True,
        )
        db.commit()

        active_cards = product_views.library_titles(db, user_id=uid)
        assert [c["title"] for c in active_cards] == ["Frieren"]
        all_cards = product_views.library_titles(db, user_id=uid, include_removed=True)
        assert [c["title"] for c in all_cards] == ["Frieren", "Removed Movie"]


def test_local_requests_tv_and_anime_progress_replace_stale_riven_labels(client, monkeypatch):
    from omakase.plus import for_you, tv_provider_requests
    from omakase.plus.connections import movie_connections
    from omakase.plus.tv_service import TVService

    uid = _signup_local(client)
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        # TV show 2316 ("The Office") has S01E01 on local disk from fixture.
        metadata = {
            "tmdb_id": 2316,
            "title": "The Office",
            "year": 2005,
            "in_collection": True,
            "seasons": [
                {"season_number": 1, "episode_count": 2, "released": True},
            ],
        }
        db.execute(
            "INSERT INTO tv_catalog(user_id,tmdb_id,metadata_json,updated_at) VALUES(?, 2316, ?, '2026-12-03T00:00:00Z')",
            (uid, json.dumps(metadata)),
        )
        db.execute(
            "INSERT INTO for_you_requests(user_id,kind,title_id,title,created_at) VALUES(?, 'tv', '2316', 'The Office', '2026-12-03T00:00:00Z')",
            (uid,),
        )
        stale_snapshot = {
            "status": "Riven is checking",
            "expected": 2,
            "library": {"provider": "Plex", "binding": "old-plex", "episodes": []},
            "seasons": [
                {
                    "season": 1,
                    "episodes": [
                        {"episode": 1, "status": "Waiting for Riven"},
                        {"episode": 2, "status": "Received by Riven"},
                    ],
                }
            ],
        }
        db.execute(
            """INSERT INTO tv_provider_requests(user_id,title_id,origin,submission,seasons_json,checked_at,snapshot_json,changed_at)
               VALUES(?, 2316, 'viewer', 'observed', '[1]', '2026-12-03T00:05:00Z', ?, '2026-12-03T00:05:00Z')""",
            (uid, json.dumps(stale_snapshot)),
        )
        # Anime request on local storage (no Real-Debrid key, local_route is True).
        upsert_monitor(
            db,
            user_id=uid,
            anilist_id=999002,
            title="Queued Local Anime",
            format="TV",
            expected_episodes=12,
            active=True,
        )
        db.execute(
            "INSERT INTO for_you_requests(user_id,kind,title_id,title,created_at) VALUES(?, 'anime', '999002', 'Queued Local Anime', '2026-12-03T00:00:00Z')",
            (uid,),
        )
        db.commit()

        service = TVService(db, movie_connections(db, uid))
        assert tv_provider_requests.source_binding(db, uid, service) == ("Local storage", "local")

        raw = tv_provider_requests.read(db, uid, 2316)
        projected = tv_provider_requests.project_library(db, uid, service, raw, 2316)
        snap = projected["snapshot"]
        assert snap["library_name"] == "Local storage"
        assert snap["ready"] == 1
        assert snap["status"] == "Some episodes on local storage"
        ep1, ep2 = snap["seasons"][0]["episodes"]
        assert ep1 == {"episode": 1, "status": "On local storage", "available": True}
        assert ep2 == {"episode": 2, "status": "Checking local storage", "available": False}

        # With Sonarr configured, missing episodes report "Searching in Sonarr".
        store_secret(db, uid, "sonarr_url", "http://192.0.2.10:8989")
        projected_sonarr = tv_provider_requests.project_library(db, uid, service, raw, 2316)
        assert (
            projected_sonarr["snapshot"]["seasons"][0]["episodes"][1]["status"]
            == "Searching in Sonarr"
        )

        # refresh() skips inspect_riven() on local_route and writes a clean Local storage snapshot.
        async def fail_riven(*_args, **_kwargs):
            raise AssertionError("inspect_riven should not be called on local_route")

        monkeypatch.setattr(tv_provider_requests, "inspect_riven", fail_riven)
        assert asyncio.run(tv_provider_requests.refresh(db, uid, 2316, service)) is True
        refreshed_raw = tv_provider_requests.read(db, uid, 2316)
        assert refreshed_raw["snapshot"]["library"]["provider"] == "Local storage"
        assert refreshed_raw["snapshot"]["library"]["episodes"] == [[1, 1]]

        tv_model = for_you.request_status(db, uid, "tv", "2316")
        assert tv_model["can_check"] is True
        assert tv_model["library_source"] == "local_storage"
        assert "Riven" not in tv_model["status_label"]
        assert "Riven" not in tv_model["detail"]

        anime_model = for_you.request_status(db, uid, "anime", "999002")
        assert "Connect Real-Debrid" not in anime_model["detail"]
        assert anime_model["category"] == "active"

    req_page = client.get("/plus/requests")
    assert req_page.status_code == 200
    assert "Riven is checking" not in req_page.text
    assert "See the latest episode progress from Riven." not in req_page.text
    assert "Connect Real-Debrid in Settings" not in req_page.text


def test_receipts_stylesheet_is_served_with_css_mime(client):
    resp = client.get("/plus/static/receipts.css")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/css")
    assert ".receipts-page" in resp.text
    assert ".receipt" in resp.text
