"""Regression tests for backend security, privacy mode, and batched catalog queries."""

from __future__ import annotations

import asyncio
import json
import sqlite3

from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from starlette.testclient import TestClient

from omakase.plus import avatar, connections, local_library, native_hls, native_tv_library
from omakase.plus.agent_service import AgentService
from omakase.plus.auth import create_session
from omakase.plus.db import run_migrations
from omakase.plus.debrid_anime import DebridTitleSource
from omakase.plus.debrid_routes import create_debrid_router
from omakase.plus.deps import get_db
from omakase.plus.native_tv_test import create_native_tv_test_router
from omakase.plus.plex import PlexClient
from omakase.plus.secrets import store_secret
from omakase.plus.web_playback_catalog import personal_scope


def test_omakase_plus_private_truthy_values_are_consistent(monkeypatch, tmp_path):
    db_path = tmp_path / "omakase-plus.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    run_migrations(conn)
    conn.execute(
        "INSERT INTO users(id, email, password_hash) VALUES (1, 'owner@example.invalid', 'hash')"
    )
    conn.commit()
    conn.close()

    for truthy in ("1", "true", "TRUE", "yes", "on"):
        monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", truthy)
        assert avatar.private_avatar_enabled() is True
        assert connections.private_connections_enabled() is True
        service = AgentService(tmp_path, 1)
        assert service.capabilities()["account_id"] == 1

    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "false")
    assert avatar.private_avatar_enabled() is False
    assert connections.private_connections_enabled() is False


def test_plex_client_disables_redirects_and_env_proxies():
    client = PlexClient("https://plex.example.invalid:32400", "secret-token")
    try:
        assert client._client.follow_redirects is False
        assert client._client.trust_env is False
    finally:
        client.close()


def test_watch_events_rating_index_exists(tmp_path):
    conn = sqlite3.connect(tmp_path / "schema.db")
    conn.row_factory = sqlite3.Row
    run_migrations(conn)
    indexes = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
    }
    conn.close()
    assert "idx_watch_events_user_rating" in indexes


def test_tv_and_movie_collections_batch_episodes_and_household_visibility(tmp_path):
    conn = sqlite3.connect(tmp_path / "catalog.db")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    run_migrations(conn)
    conn.execute(
        "INSERT INTO users(id, email, password_hash) VALUES (1, 'owner@example.invalid', 'hash')"
    )
    scope = personal_scope(conn, 1)

    conn.execute(
        """INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at)
           VALUES (1, 10, ?, '2026-12-01T00:00:00Z'),
                  (1, 20, ?, '2026-12-01T00:00:00Z')""",
        (
            json.dumps({"title": "Show One", "year": 2024, "in_collection": 1}),
            json.dumps({"title": "Show Two", "year": 2023, "in_collection": 1}),
        ),
    )
    conn.execute(
        """INSERT INTO tv_history(user_id, tmdb_id, status, updated_at)
           VALUES (1, 10, 'watching', '2026-12-02T00:00:00Z'),
                  (1, 20, 'watching', '2026-12-01T00:00:00Z')"""
    )
    conn.execute(
        """INSERT INTO tv_episodes(
               user_id, tmdb_id, season_number, episode_number, metadata_json,
               watched, watch_source, plex_present, updated_at
           ) VALUES
           (1, 10, 1, 1, '{"name":"Ep 1"}', 1, 'manual', 1, '2026-12-01T00:00:00Z'),
           (1, 10, 1, 2, '{"name":"Ep 2"}', 0, 'none', 1, '2026-12-01T00:00:00Z'),
           (1, 10, 2, 1, '{"name":"S2E1"}', 0, 'none', 1, '2026-12-01T00:00:00Z'),
           (1, 20, 1, 1, '{"name":"Ep 1"}', 1, 'manual', 1, '2026-12-01T00:00:00Z'),
           (1, 20, 1, 2, '{"name":"Ep 2"}', 1, 'manual', 1, '2026-12-01T00:00:00Z')"""
    )
    conn.commit()

    tv_result = native_tv_library.collection(
        conn, scope, "tv", 0, debrid_only=True, debrid_tv={10, 20}
    )
    by_id = {item["id"]: item for item in tv_result["items"]}
    assert by_id["10"]["note"] == "S1 E2"
    assert by_id["10"]["featured_episode"] == 2
    assert by_id["20"]["note"] == "S1 E2"
    conn.close()


def test_native_tv_pairing_and_redeem_rate_limits_are_per_client_ip(monkeypatch, tmp_path):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    monkeypatch.setenv("OMAKASE_NATIVE_TV_TEST", "1")
    monkeypatch.setenv("OMAKASE_NATIVE_TV_LIBRARY", "1")
    monkeypatch.setenv("OMAKASE_NATIVE_TV_ORIGIN", "https://testserver")

    db_path = tmp_path / "rate.db"
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    run_migrations(conn)
    conn.execute(
        "INSERT INTO users(id, email, password_hash) VALUES (1, 'owner@example.invalid', 'hash')"
    )
    conn.commit()

    app = FastAPI()
    templates = Jinja2Templates(directory="src/omakase/plus/templates")
    router = create_native_tv_test_router(
        templates, lambda *_args, **_kwargs: {}, clock=lambda: 1000.0
    )
    app.include_router(router, prefix="/plus")
    app.dependency_overrides[get_db] = lambda: conn

    attacker = TestClient(app, base_url="https://testserver", client=("198.51.100.10", 1234))
    legit = TestClient(app, base_url="https://testserver", client=("198.51.100.20", 1234))

    for _ in range(12):
        assert attacker.post("/plus/api/native-tv-test/v1/library/device").status_code == 200
    assert attacker.post("/plus/api/native-tv-test/v1/library/device").status_code == 429
    # A separate client IP must not be locked out by the attacker's burst.
    assert legit.post("/plus/api/native-tv-test/v1/library/device").status_code == 200

    for _ in range(12):
        assert (
            attacker.post(
                "/plus/api/native-tv-test/v1/library/redeem", json={"code": "A" * 20}
            ).status_code
            == 404
        )
    assert (
        attacker.post(
            "/plus/api/native-tv-test/v1/library/redeem", json={"code": "A" * 20}
        ).status_code
        == 429
    )
    assert (
        legit.post(
            "/plus/api/native-tv-test/v1/library/redeem", json={"code": "B" * 20}
        ).status_code
        == 404
    )
    conn.close()


def test_local_next_watch_path_and_web_tv_navigation(monkeypatch, tmp_path):
    lib = tmp_path / "library"
    for cat in ("anime", "tv"):
        (lib / cat).mkdir(parents=True)
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib))
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    local_library.invalidate_cache()

    anime_dir = lib / "anime" / "Show A {anilist-154587}" / "Season 02"
    anime_dir.mkdir(parents=True)
    (anime_dir / "Show A - 08.mkv").write_bytes(b"A" * 1024)
    (anime_dir / "Show A - 09.mkv").write_bytes(b"A" * 1024)

    tv_dir = lib / "tv" / "Show B (2024) {tmdb-2316}" / "Season 01"
    tv_dir.mkdir(parents=True)
    (tv_dir / "Show B S01E01.mkv").write_bytes(b"T" * 1024)
    (tv_dir / "Show B S01E02.mkv").write_bytes(b"T" * 1024)
    (tv_dir / "Show B S01E03.mkv").write_bytes(b"T" * 1024)

    db_path = tmp_path / "local_next.db"
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    run_migrations(conn)
    conn.execute(
        "INSERT INTO users(id, email, password_hash) VALUES (1, 'owner@example.invalid', 'hash')"
    )
    conn.execute(
        """INSERT INTO media_monitors(id, user_id, anilist_id, title, season_number, format, next_check_at)
           VALUES (10, 1, 154587, 'Show A', 2, 'TV', '2026-12-03T00:00:00Z')"""
    )
    conn.execute(
        """INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at)
           VALUES (1, 2316, '{"title":"Show B","year":2024,"in_collection":true}', '2026-12-03T00:00:00Z')"""
    )
    conn.execute(
        """INSERT INTO tv_episodes(
               user_id, tmdb_id, season_number, episode_number, metadata_json,
               watched, watch_source, plex_present, updated_at
           ) VALUES
           (1, 2316, 1, 1, '{"title":"Ep 1"}', 0, 'none', 0, '2026-12-03T00:00:00Z'),
           (1, 2316, 1, 2, '{"title":"Ep 2"}', 0, 'none', 0, '2026-12-03T00:00:00Z'),
           (1, 2316, 1, 3, '{"title":"Ep 3"}', 0, 'none', 0, '2026-12-03T00:00:00Z')"""
    )
    store_secret(conn, 1, "preferred_playback_provider", "local")
    session_id = create_session(conn, 1)
    conn.commit()

    scope = personal_scope(conn, 1)
    anime_ep8_cloud, _ = local_library.resolve_local_title(conn, scope, "anime", "10", 2, 8)
    anime_ep8_source = DebridTitleSource(
        scope, "anime", "154587", 2, 8, anime_ep8_cloud, "a" * 64, (10, 8)
    )
    assert (
        native_tv_library.next_watch_path(conn, anime_ep8_source, anime_monitor_id=10)
        == "/plus/watch/10/9"
    )
    anime_ep9_source = DebridTitleSource(
        scope, "anime", "154587", 2, 9, anime_ep8_cloud, "a" * 64, (10, 9)
    )
    assert native_tv_library.next_watch_path(conn, anime_ep9_source, anime_monitor_id=10) is None

    tv_ep2_cloud, _ = local_library.resolve_local_title(conn, scope, "tv", "2316", 1, 2)
    tv_ep2_source = DebridTitleSource(
        scope, "tv", "2316", 1, 2, tv_ep2_cloud, "b" * 64, ("2316", 1, 2)
    )
    assert (
        native_tv_library.next_watch_path(conn, tv_ep2_source, anime_monitor_id=None)
        == "/plus/watch/title/tv/2316/1/3"
    )
    tv_ep3_source = DebridTitleSource(
        scope, "tv", "2316", 1, 3, tv_ep2_cloud, "b" * 64, ("2316", 1, 3)
    )
    assert native_tv_library.next_watch_path(conn, tv_ep3_source, anime_monitor_id=None) is None

    app = FastAPI()
    templates = Jinja2Templates(directory="src/omakase/plus/templates")
    router = create_debrid_router(
        templates,
        lambda _req, user, active_page="cloud": {
            "email": user.email,
            "active_page": active_page,
            "households_enabled": False,
            "language_settings_enabled": False,
            "native_tv_test_enabled": False,
            "native_tv_library_enabled": False,
            "movies_enabled": True,
            "review_mode": False,
        },
    )
    app.include_router(router, prefix="/plus")
    app.dependency_overrides[get_db] = lambda: conn

    client = TestClient(app)
    client.cookies.set("omakase_session", session_id)
    page = client.get("/plus/cloud/title/tv/2316/1/2")
    assert page.status_code == 200
    assert "/plus/watch/title/tv/2316/1/1?play=1" in page.text
    assert "/plus/watch/title/tv/2316/1/3?play=1" in page.text

    local_library.invalidate_cache()
    conn.close()


def test_continuous_retain_evicts_all_windows_before_keep_from_on_jump(tmp_path):
    streams = native_hls.NativeStreams(tmp_path / "spool")
    plan = native_hls.NativePlan("retain", "https://mock.invalid/episode", 12, tmp_path / "plan")
    plan.root.mkdir(parents=True, exist_ok=True)
    audio = native_hls.NativeAudio(0, "aac")
    segments = tuple((idx * 6, (idx + 1) * 6) for idx in range(20))
    plan.timeline = native_hls.NativeTimeline(
        plan.url,
        120,
        0,
        segments,
        tuple(idx * 100 for idx in range(20)),
        2000,
        b"",
        b"",
        b"",
        "hevc",
        audios=(audio,),
    )
    session = native_hls._ContinuousSession(streams, plan, 0)
    for idx in range(18):
        plan.video_segment_path(idx).write_bytes(b"v" * 32)
        plan.audio_segment_path(audio, idx).write_bytes(b"a" * 32)

    # Simulate jumping active window past >2 retention windows (e.g., Skip Intro / seek).
    session.active = 15
    keep_from = session.active - native_hls._KEEP_WINDOWS
    assert keep_from > 3
    session._retain()

    for idx in range(keep_from):
        assert not plan.video_segment_path(idx).exists()
        assert not plan.audio_segment_path(audio, idx).exists()
    for idx in range(keep_from, 18):
        assert plan.video_segment_path(idx).exists()
        assert plan.audio_segment_path(audio, idx).exists()


def test_subtitle_generation_bypasses_global_budget_and_media_evicts_first(tmp_path, monkeypatch):
    monkeypatch.setattr(native_hls, "_SPOOL_TOTAL_LIMIT", 1024)
    monkeypatch.setattr(native_hls, "_ADMISSION_MARGIN", 0)
    monkeypatch.setattr(native_hls, "_RESERVE_BYTES", 0)
    streams = native_hls.NativeStreams(tmp_path / "spool", free_bytes=lambda: 1024 * 1024)

    stale_plan = native_hls.NativePlan(
        "stale", "https://mock.invalid/old", 12, tmp_path / "spool" / "stale"
    )
    stale_plan.root.mkdir(parents=True, exist_ok=True)
    stale_plan.video_segment_path(0).write_bytes(b"x" * 2048)

    plan = native_hls.NativePlan(
        "active", "https://mock.invalid/current", 12, tmp_path / "spool" / "active"
    )
    plan.root.mkdir(parents=True, exist_ok=True)
    plan.timeline = native_hls.NativeTimeline(
        plan.url,
        12,
        0,
        ((0, 6), (6, 12)),
        (100, 200),
        300,
        b"",
        b"",
        b"",
        "hevc",
    )
    plan.video_segment_path(0).write_bytes(b"y" * 256)
    streams.plans = {"stale": stale_plan, "active": plan}

    assert streams.usage() > native_hls._SPOOL_TOTAL_LIMIT

    produced = []

    async def fake_produce(
        target_plan, number, _args, video_part, audio_parts, subtitles, *, subtitles_only=False
    ):
        produced.append((number, subtitles_only))
        if subtitles_only:
            for _, path in subtitles:
                path.write_text("WEBVTT\n\n00:00:06.000 --> 00:00:08.000\nLine\n", encoding="utf-8")
            streams._commit_subtitles(target_plan, number, subtitles)
        else:
            video_part.unlink(missing_ok=True)
            target_plan.video_segment_path(number).write_bytes(b"v" * 64)

    monkeypatch.setattr(streams, "_produce", fake_produce)
    monkeypatch.setattr(streams, "_reserve_estimate", lambda _timeline, _number: 128)

    # Subtitles succeed even while total spool usage exceeds _SPOOL_TOTAL_LIMIT.
    asyncio.run(streams.ensure_subtitles(plan, 1, 1))
    assert (1, True) in produced
    assert plan.subtitle_segment_path(0, 1).exists()
    assert stale_plan.video_segment_path(0).exists()

    # Non-subtitle media generation evicts stale spool files via _trim_global before checking global_budget.
    asyncio.run(streams._generate(plan, 1, subtitles=0, subtitles_only=False))
    assert (1, False) in produced
    assert not stale_plan.video_segment_path(0).exists()
