"""Regressions for local-storage web, Apple TV, and iPhone playback, seeking, and resume."""

from __future__ import annotations

import hashlib
import json
import time

from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from starlette.requests import Request

from omakase.plus import (
    cloud_progress,
    completion_cleanup,
    debrid_routes,
    households,
    local_library,
)
from omakase.plus import web_playback_store as store
from omakase.plus.auth import create_session
from omakase.plus.debrid_stream import DebridStreams
from omakase.plus.deps import get_db
from omakase.plus.native_tv_test import COOKIE
from omakase.plus.providers import playback as playback_providers
from omakase.plus.secrets import store_secret
from omakase.plus.web_playback_routes import _cloud_snapshot, create_player_router
from omakase.plus.web_security import csrf_token
from tests.plus.test_native_tv_test import API, LIBRARY_API, browser
from tests.plus.test_native_tv_test import system as system  # noqa: F401
from tests.plus.test_provider_isolation import (
    _pair_library_device,
)
from tests.plus.test_provider_isolation import (
    plex_tripwire as plex_tripwire,  # noqa: F401
)
from tests.plus.test_web_playback_routes import setup as setup  # noqa: F401


def _personal_scope(db, user_id: int = 1):
    library_id = db.execute(
        "SELECT library_id FROM personal_libraries WHERE user_id=?", (user_id,)
    ).fetchone()[0]
    return households.resolve_scope(db, viewer_id=user_id, library_id=library_id)


def _local_snapshot(scope, file_key: str, media_version: str) -> dict:
    return {
        "membership": {
            "library_id": scope.library_id,
            "viewer_id": 1,
            "revision": scope.membership_revision,
        },
        "policy": {"kind": "local-storage", "revision": scope.policy_revision},
        "source": {
            "kind": "local-storage",
            "identity": "a" * 64,
            "media_version": media_version,
            "file_key": file_key,
            "title": "Synthetic Episode",
            "media_pass": "pass-1",
            "credential_generation": local_library.LOCAL_ACCOUNT,
        },
    }


def _seed_local_library(root, db, monkeypatch):
    payload_size = 160 * 1024
    anime_bytes = bytes((i * 13 + 3) % 251 for i in range(payload_size))
    film_bytes = bytes((i * 17 + 7) % 251 for i in range(payload_size))
    movie_bytes = bytes((i * 19 + 11) % 251 for i in range(payload_size))
    tv_bytes = bytes((i * 23 + 5) % 251 for i in range(payload_size))

    (root / "anime" / "Fixture Anime").mkdir(parents=True)
    (root / "anime" / "Fixture Anime" / "Fixture Anime - 05.mkv").write_bytes(anime_bytes)
    (root / "anime-movies" / "Fixture Film").mkdir(parents=True)
    (root / "anime-movies" / "Fixture Film" / "Fixture Film.mkv").write_bytes(film_bytes)
    (root / "movies" / "Fixture Movie (2025) {imdb-tt0000001}").mkdir(parents=True)
    (
        root / "movies" / "Fixture Movie (2025) {imdb-tt0000001}" / "Fixture Movie (2025).mkv"
    ).write_bytes(movie_bytes)
    (root / "tv" / "Fixture Series (2025) {tmdb-1}" / "Season 01").mkdir(parents=True)
    (
        root / "tv" / "Fixture Series (2025) {tmdb-1}" / "Season 01" / "Fixture Series S01E02.mkv"
    ).write_bytes(tv_bytes)

    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(root))
    local_library.invalidate_cache()
    monkeypatch.setattr(local_library, "probe_local_duration", lambda _path, default=1440.0: 1420.0)

    db.execute(
        "UPDATE media_monitors SET expected_episodes=12, season_number=1, format='TV', "
        "title='Fixture Anime' WHERE id=1"
    )
    db.execute(
        "INSERT INTO media_monitors(id,user_id,anilist_id,title,format,season_number,"
        "expected_episodes) VALUES(2,1,200,'Fixture Film','MOVIE',NULL,1)"
    )
    db.execute(
        "INSERT INTO movie_catalog(user_id,imdb_id,tmdb_id,title,year,identity_verified,updated_at) "
        "VALUES(1,'tt0000001',101,'Fixture Movie',2025,1,'fixture')"
    )
    db.execute(
        "INSERT INTO tv_catalog VALUES(1,1,?,'fixture')",
        (json.dumps({"title": "Fixture Series", "in_collection": True}),),
    )
    db.execute(
        "INSERT INTO tv_episodes(user_id,tmdb_id,season_number,episode_number,metadata_json,"
        "watched,watch_source,plex_present,updated_at) VALUES(1,1,1,2,'{}',0,'none',0,'fixture')"
    )
    db.commit()
    return {
        "anime": anime_bytes,
        "anime-film": film_bytes,
        "movie": movie_bytes,
        "tv": tv_bytes,
    }


def test_cloud_snapshot_accepts_local_storage_and_debrid_cloud(setup):  # noqa: F811
    _, db, *_ = setup
    scope = _personal_scope(db, 1)
    media_version = "b" * 64
    target = store.ResolvedTarget(
        user_id=1,
        library_id=scope.library_id,
        canonical_id="100",
        season_number=1,
        episode_number=5,
        media_version=media_version,
        duration_seconds=1420.0,
        domain="anime",
    )
    binding = hashlib.sha256(b"cookie-1").hexdigest()

    local_state = store.create_session(
        db,
        target=target,
        binding_digest=binding,
        snapshot=_local_snapshot(scope, "named:anime:1:0:5", media_version),
    )
    assert _cloud_snapshot(db, local_state["session_id"], 1)["source"]["kind"] == "local-storage"

    debrid_snapshot = _local_snapshot(scope, "named:anime:1:0:5", media_version)
    debrid_snapshot["source"]["kind"] = "debrid-cloud"
    debrid_state = store.create_session(
        db,
        target=target,
        binding_digest=binding,
        snapshot=debrid_snapshot,
    )
    assert _cloud_snapshot(db, local_state["session_id"], 1) is None
    assert _cloud_snapshot(db, debrid_state["session_id"], 1)["source"]["kind"] == "debrid-cloud"

    plex_snapshot = _local_snapshot(scope, "named:anime:1:0:5", media_version)
    plex_snapshot["source"]["kind"] = "plex"
    plex_state = store.create_session(
        db,
        target=target,
        binding_digest=binding,
        snapshot=plex_snapshot,
    )
    assert _cloud_snapshot(db, plex_state["session_id"], 1) is None


def test_local_storage_session_events_and_close_persist_progress(setup):  # noqa: F811
    _, db, *_ = setup
    app = FastAPI()
    app.dependency_overrides[get_db] = lambda: db
    templates = Jinja2Templates(directory="src/omakase/plus/templates")
    closed_passes: list[str] = []
    app.include_router(
        create_player_router(
            templates,
            lambda req, user, **kw: {"request": req, "user": user, **kw},
            close_cloud_pass=closed_passes.append,
        ),
        prefix="/plus",
    )

    cookie = create_session(db, user_id=1)
    db.commit()
    client = TestClient(app, base_url="https://testserver")
    client.cookies.set("omakase_session", cookie)

    req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/plus",
            "headers": [(b"cookie", f"omakase_session={cookie}".encode())],
            "state": {},
        }
    )
    headers = {"X-CSRF-Token": csrf_token(req)}
    scope = _personal_scope(db, 1)
    media_version = "c" * 64
    file_key = "named:anime:1:0:5"
    target = store.ResolvedTarget(
        user_id=1,
        library_id=scope.library_id,
        canonical_id="100",
        season_number=0,
        episode_number=0,
        media_version=media_version,
        duration_seconds=1420.0,
        domain="anime-film",
    )
    binding = hashlib.sha256(cookie.encode()).hexdigest()
    opened = store.create_session(
        db,
        target=target,
        binding_digest=binding,
        snapshot=_local_snapshot(scope, file_key, media_version),
    )
    sid = opened["session_id"]

    ev = client.post(
        f"/plus/api/playback/sessions/{sid}/events",
        json={
            "seq": 1,
            "position_seconds": 125.5,
            "playing": True,
            "event": "progress",
            "playback_rate": 1.0,
        },
        headers=headers,
    )
    assert ev.status_code == 200, ev.text
    assert ev.json()["position_seconds"] == 125.5
    mirrored = cloud_progress.get_position(db, 1, file_key)
    assert mirrored is not None and mirrored["position_seconds"] == 125.5

    time.sleep(0.28)
    closed = client.post(
        f"/plus/api/playback/sessions/{sid}/close",
        json={
            "final_event": {
                "seq": 2,
                "position_seconds": 125.7,
                "playing": False,
                "event": "pause",
                "playback_rate": 1.0,
            }
        },
        headers=headers,
    )
    assert closed.status_code == 204, closed.text
    row = db.execute(
        "SELECT closed FROM web_playback_sessions WHERE session_id=?", (sid,)
    ).fetchone()
    assert row is not None and row["closed"] == 1
    assert closed_passes == ["pass-1"]
    assert cloud_progress.get_position(db, 1, file_key)["position_seconds"] == 125.7


def test_local_only_household_apple_tv_and_iphone_direct_seek_and_resume(
    system, monkeypatch, tmp_path, plex_tripwire
):  # noqa: F811
    """Local-only household (no Plex, no Real-Debrid) plays, seeks, and resumes on Apple TV & iOS."""
    app, db, sessions, _ = system
    monkeypatch.setenv("OMAKASE_NATIVE_TV_LIBRARY", "1")
    monkeypatch.setenv("OMAKASE_PRIVATE_CONNECTIONS", "1")
    payloads = _seed_local_library(tmp_path, db, monkeypatch)

    selection = playback_providers.select(db, 1)
    assert selection.local_route and selection.id == "local"

    owner, csrf = browser(app, sessions[1])
    device = _pair_library_device(app, owner, csrf)

    for kind in ("anime", "movie", "tv"):
        catalog = device.get(LIBRARY_API + f"/catalog?kind={kind}")
        assert catalog.status_code == 200, catalog.text
        assert catalog.json()["items"], f"expected {kind} items on local storage"

    paths = {
        "anime": ("/plus/watch/1/5", payloads["anime"]),
        "anime-film": ("/plus/watch/2/0", payloads["anime-film"]),
        "movie": ("/plus/watch/title/movie/tt0000001", payloads["movie"]),
    }

    for domain, (watch_path, expected_bytes) in paths.items():
        played = device.post(
            LIBRARY_API + "/play",
            json={"watch_path": watch_path, "engine": "direct"},
        )
        assert played.status_code == 200, f"{domain} failed: {played.text}"
        media = played.json()
        assert media["media_format"] == "direct"
        assert media["identity"]["domain"] == domain
        assert media["direct"]["bytes"] == len(expected_bytes)
        media_url = media["media_url"]

        # HEAD, start range, mid-file seek, tail range, and ETag conditional revalidation.
        head = device.head(media_url)
        assert head.status_code == 200
        assert head.headers["accept-ranges"] == "bytes"
        etag = head.headers["etag"]

        start = device.get(media_url, headers={"Range": "bytes=0-1023"})
        assert start.status_code == 206
        assert start.content == expected_bytes[:1024]

        mid = device.get(media_url, headers={"Range": "bytes=65536-131071"})
        assert mid.status_code == 206
        assert mid.content == expected_bytes[65536:131072]

        tail_start = len(expected_bytes) - 512
        tail = device.get(media_url, headers={"Range": f"bytes={tail_start}-"})
        assert tail.status_code == 206
        assert tail.content == expected_bytes[tail_start:]

        not_modified = device.get(media_url, headers={"If-None-Match": etag})
        assert not_modified.status_code == 304

        # Native client saves resume progress; verify both native and Web Player sync.
        saved = device.post(
            LIBRARY_API + f"/media/{media['media_id']}/resume",
            json={"seq": 1, "position_seconds": 321.5},
        )
        assert saved.status_code == 200, saved.text

        reopened = device.post(
            LIBRARY_API + "/play",
            json={"watch_path": watch_path, "engine": "direct"},
        )
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["position_seconds"] == 321.5

    # Cross-device verify: anime E05 saved on Apple TV/iPhone is mirrored to cloud_playback_resumes.
    mirrored = cloud_progress.get_position(db, 1, "named:anime:1:0:5")
    assert mirrored is not None and mirrored["position_seconds"] == 321.5
    assert plex_tripwire == []


def test_local_only_tv_episode_direct_seek_resume_and_missing_404(
    system, monkeypatch, tmp_path, plex_tripwire
):  # noqa: F811
    """TV series local playback, seeking, resume, and missing-title 404 isolation."""
    app, db, sessions, _ = system
    monkeypatch.setenv("OMAKASE_NATIVE_TV_LIBRARY", "1")
    monkeypatch.setenv("OMAKASE_PRIVATE_CONNECTIONS", "1")
    payloads = _seed_local_library(tmp_path, db, monkeypatch)

    owner, csrf = browser(app, sessions[1])
    device = _pair_library_device(app, owner, csrf)

    played = device.post(
        LIBRARY_API + "/play",
        json={"watch_path": "/plus/watch/title/tv/1/1/2", "engine": "direct"},
    )
    assert played.status_code == 200, played.text
    media = played.json()
    assert media["media_format"] == "direct"
    assert media["identity"]["domain"] == "tv"

    mid = device.get(media["media_url"], headers={"Range": "bytes=65536-131071"})
    assert mid.status_code == 206
    assert mid.content == payloads["tv"][65536:131072]

    saved = device.post(
        LIBRARY_API + f"/media/{media['media_id']}/resume",
        json={"seq": 1, "position_seconds": 412.0},
    )
    assert saved.status_code == 200, saved.text

    reopened = device.post(
        LIBRARY_API + "/play",
        json={"watch_path": "/plus/watch/title/tv/1/1/2", "engine": "direct"},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["position_seconds"] == 412.0

    missing = device.post(
        LIBRARY_API + "/play",
        json={"watch_path": "/plus/watch/1/99", "engine": "direct"},
    )
    assert missing.status_code == 404
    assert "local storage" in missing.text.lower()
    assert plex_tripwire == []


def test_local_storage_web_cloud_session_direct_range_seek_and_resume(setup, monkeypatch, tmp_path):  # noqa: F811
    """Web Player cloud-sessions + direct byte-range seek + /events + /close + reopen resume."""
    _, db, *_ = setup
    monkeypatch.setenv("OMAKASE_PRIVATE_CONNECTIONS", "1")
    payloads = _seed_local_library(tmp_path, db, monkeypatch)

    app = FastAPI()
    app.dependency_overrides[get_db] = lambda: db
    templates = Jinja2Templates(directory="src/omakase/plus/templates")
    streams = DebridStreams(subtitle_embedded_only=True)
    ctx = lambda req, user, **kw: {"request": req, "user": user, **kw}  # noqa: E731
    app.include_router(
        debrid_routes.create_debrid_router(templates, ctx, streams=streams), prefix="/plus"
    )
    app.include_router(
        create_player_router(templates, ctx, close_cloud_pass=streams.drop_pass), prefix="/plus"
    )

    cookie = create_session(db, user_id=1)
    db.commit()
    client = TestClient(app, base_url="https://testserver")
    client.cookies.set("omakase_session", cookie)
    req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/plus",
            "headers": [(b"cookie", f"omakase_session={cookie}".encode())],
            "state": {},
        }
    )
    headers = {"X-CSRF-Token": csrf_token(req)}

    opened = client.post(
        "/plus/api/playback/cloud-sessions",
        json={"file_key": "named:anime:1:0:5", "prefer_on_demand": False},
        headers=headers,
    )
    assert opened.status_code == 201, opened.text
    state = opened.json()
    assert state["source"]["mode"] == "local-storage"
    assert state["media_url"].endswith("/direct.mkv")

    media_url = state["media_url"]
    head = client.head(media_url)
    assert head.status_code == 200
    assert head.headers["accept-ranges"] == "bytes"
    seek = client.get(media_url, headers={"Range": "bytes=32768-65535"})
    assert seek.status_code == 206
    assert seek.content == payloads["anime"][32768:65536]

    ev = client.post(
        f"/plus/api/playback/sessions/{state['session_id']}/events",
        json={
            "seq": 1,
            "position_seconds": 215.25,
            "playing": True,
            "event": "seek",
            "playback_rate": 1.0,
        },
        headers=headers,
    )
    assert ev.status_code == 200, ev.text

    time.sleep(0.28)
    closed = client.post(
        f"/plus/api/playback/sessions/{state['session_id']}/close",
        json={
            "final_event": {
                "seq": 2,
                "position_seconds": 216.0,
                "playing": False,
                "event": "pause",
                "playback_rate": 1.0,
            }
        },
        headers=headers,
    )
    assert closed.status_code == 204, closed.text

    reopened = client.post(
        "/plus/api/playback/cloud-sessions",
        json={"file_key": "named:anime:1:0:5", "prefer_on_demand": False},
        headers=headers,
    )
    assert reopened.status_code == 201, reopened.text
    assert reopened.json()["position_seconds"] == 216.0


def test_local_only_household_native_cookie_media_delivery_works(
    system, monkeypatch, tmp_path, plex_tripwire
):  # noqa: F811
    """Cookie-backed /media/{id} direct endpoint also serves local range seeks."""
    app, db, sessions, _ = system
    monkeypatch.setenv("OMAKASE_NATIVE_TV_LIBRARY", "1")
    monkeypatch.setenv("OMAKASE_PRIVATE_CONNECTIONS", "1")
    payloads = _seed_local_library(tmp_path, db, monkeypatch)

    owner, csrf = browser(app, sessions[1])
    device = _pair_library_device(app, owner, csrf)

    played = device.post(
        LIBRARY_API + "/play",
        json={"watch_path": "/plus/watch/title/tv/1/1/2", "engine": "direct"},
    )
    assert played.status_code == 200, played.text
    media = played.json()
    device.cookies.set(COOKIE, media["media_token"])
    cookie_media = f"{API}/media/{media['media_id']}"

    chunk = device.get(cookie_media, headers={"Range": "bytes=4096-8191"})
    assert chunk.status_code == 206
    assert chunk.content == payloads["tv"][4096:8192]
    assert plex_tripwire == []


def test_completion_cleanup_recognizes_local_storage_playback_hold(setup, monkeypatch, tmp_path):  # noqa: F811
    _, db, *_ = setup
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(tmp_path))
    store_secret(db, 1, playback_providers.PROVIDER_KEY, "local")
    cookie = create_session(db, user_id=1)
    db.commit()

    scope = _personal_scope(db, 1)
    media_version = "d" * 64
    now = time.time()
    target = store.ResolvedTarget(
        user_id=1,
        library_id=scope.library_id,
        canonical_id="100",
        season_number=1,
        episode_number=5,
        media_version=media_version,
        duration_seconds=1420.0,
        domain="anime",
    )
    binding = hashlib.sha256(cookie.encode()).hexdigest()
    store.create_session(
        db,
        target=target,
        binding_digest=binding,
        snapshot=_local_snapshot(scope, "named:anime:1:0:5", media_version),
        now=now,
    )
    assert completion_cleanup.has_active_playback_hold(db, user_id=1, monitor_id=1, now=now)
