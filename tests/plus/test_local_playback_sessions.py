"""Regressions for local-storage web playback session events, close, and active holds."""

from __future__ import annotations

import hashlib
import time

from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from starlette.requests import Request

from omakase.plus import (
    cloud_progress,
    completion_cleanup,
    households,
    local_library,
)
from omakase.plus import web_playback_store as store
from omakase.plus.auth import create_session
from omakase.plus.deps import get_db
from omakase.plus.providers import playback as playback_providers
from omakase.plus.secrets import store_secret
from omakase.plus.web_playback_routes import _cloud_snapshot, create_player_router
from omakase.plus.web_security import csrf_token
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
