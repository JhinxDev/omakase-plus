"""Tests for setup_status, AniList live verification, agent CLI parity, and onboarding."""

from __future__ import annotations

import asyncio
import json
import sqlite3

import httpx
import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from omakase.plus import setup_status
from omakase.plus.agent_cli import agent_cli
from omakase.plus.agent_service import AgentService
from omakase.plus.auth import create_session
from omakase.plus.db import run_migrations
from omakase.plus.secrets import store_secret


@pytest.fixture()
def db(monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "b" * 64)
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    monkeypatch.delenv("OMAKASE_TMDB_API_KEY", raising=False)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    run_migrations(conn)
    conn.execute(
        "INSERT INTO users(id, email, password_hash) VALUES(1, 'setup@example.test', 'hash')"
    )
    conn.commit()
    return conn


def _anilist_transport(mode: str):
    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "ok":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "User": {
                            "id": 42,
                            "name": "SenpaiTest",
                            "statistics": {"anime": {"count": 142}},
                        },
                        "MediaListCollection": {
                            "hasNextChunk": False,
                            "lists": [{"name": "Watching"}],
                        },
                    }
                },
            )
        if mode == "not_found":
            return httpx.Response(
                404,
                json={
                    "errors": [{"message": "Not Found.", "status": 404}],
                    "data": {"User": None, "MediaListCollection": None},
                },
            )
        if mode == "private":
            return httpx.Response(
                200,
                json={
                    "errors": [{"message": "Private", "status": 403}],
                    "data": {
                        "User": {
                            "id": 42,
                            "name": "PrivateUser",
                            "statistics": {"anime": {"count": 20}},
                        },
                        "MediaListCollection": None,
                    },
                },
            )
        if mode == "429":
            return httpx.Response(429, json={"errors": [{"message": "Too Many Requests."}]})
        raise httpx.ConnectError("network down")

    return httpx.MockTransport(handler)


@pytest.mark.parametrize(
    "mode,expected_state,expected_code,expected_substr",
    [
        ("ok", "connected", "connected", "142 anime"),
        ("not_found", "needs_attention", "not_found", "No AniList user"),
        ("private", "needs_attention", "private_list", "private"),
        ("429", "needs_attention", "rate_limited", "rate-limited"),
        ("error", "needs_attention", "transport_error", "Could not reach AniList"),
    ],
)
def test_verify_anilist_username_states(db, mode, expected_state, expected_code, expected_substr):
    result = asyncio.run(
        setup_status.verify_anilist_username(
            db, 1, "SenpaiTest", transport=_anilist_transport(mode)
        )
    )
    assert result["state"] == expected_state
    assert result["code"] == expected_code
    assert expected_substr in result["detail"]

    store_secret(db, 1, "anilist_username", "SenpaiTest")
    saved = setup_status.saved_anilist_status(db, 1)
    assert saved["state"] == expected_state
    assert saved["code"] == expected_code


def test_build_setup_status_omits_secrets_and_reports_host_flags(db, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "false")
    monkeypatch.setenv("OMAKASE_ALLOW_PRIVATE_CATALOG_URLS", "true")
    monkeypatch.setenv("OMAKASE_TMDB_API_KEY", "supersecret-tmdb-token-value")
    store_secret(db, 1, "llm_api_key", "supersecret-llm-key-value")
    store_secret(db, 1, "realdebrid_api_key", "supersecret-rd-token-value")

    payload = setup_status.build_setup_status(db, 1)
    raw = json.dumps(payload)
    assert "supersecret-tmdb-token-value" not in raw
    assert "supersecret-llm-key-value" not in raw
    assert "supersecret-rd-token-value" not in raw
    assert payload["playback"]["web_player_enabled"] is False
    assert payload["playback"]["private_catalog_urls_allowed"] is True
    assert payload["ai"]["state"] == "connected"
    by_check = {item["id"]: item for item in payload["checklist"]}
    assert by_check["web_player"]["state"] == "disabled_by_host"
    assert by_check["catalog"]["state"] == "connected"


def test_agent_service_and_cli_setup_status(tmp_path, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "c" * 64)
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    db_path = tmp_path / "omakase-plus.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    run_migrations(conn)
    conn.execute(
        "INSERT INTO users(id, email, password_hash) VALUES(1, 'agent@example.test', 'hash')"
    )
    conn.commit()
    conn.close()

    svc = AgentService(tmp_path, 1)
    data = svc.setup_status()
    assert data["schema_version"] == "omakase-setup-status-v1"
    assert data["playback"]["web_player_enabled"] is True

    runner = CliRunner()
    res = runner.invoke(agent_cli, ["--data-dir", str(tmp_path), "--user-id", "1", "setup-status"])
    assert res.exit_code == 0, res.output
    parsed = json.loads(res.output)
    assert parsed["ok"] is True
    assert parsed["result"]["schema_version"] == "omakase-setup-status-v1"


def test_setup_status_api_and_onboarding_realdebrid_only(tmp_path, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "d" * 64)
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "false")
    from fastapi import FastAPI

    from omakase.plus.deps import get_db as deps_get_db
    from omakase.plus.routes import router as plus_router

    db_path = tmp_path / "omakase-plus.db"
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    run_migrations(conn)
    conn.execute(
        "INSERT INTO users(id, email, password_hash) VALUES(1, 'owner@example.test', 'hash')"
    )
    conn.commit()
    sid = create_session(conn, 1)

    app = FastAPI()
    app.include_router(plus_router)
    app.dependency_overrides[deps_get_db] = lambda: conn
    try:
        client = TestClient(app)
        assert client.get("/plus/api/setup/status").status_code in {302, 303, 401}

        client.cookies.set("omakase_session", sid)
        resp = client.get("/plus/api/setup/status")
        assert resp.status_code == 200
        body = resp.json()
        assert body["schema_version"] == "omakase-setup-status-v1"
        assert body["playback"]["web_player_enabled"] is False
        assert "no-store" in resp.headers.get("cache-control", "")

        prefs = client.get("/plus/settings/preferences")
        assert prefs.status_code == 200
        assert "Test connection" in prefs.text
        assert "/plus/settings/anilist/test" in prefs.text
        assert "For You shelves work from your AniList history alone" in prefs.text

        onboard = client.get("/plus/onboarding?step=1")
        assert onboard.status_code == 200
        assert 'value="realdebrid_only"' in onboard.text
        assert "Real-Debrid only" in onboard.text

        onboard2 = client.get("/plus/onboarding?step=2")
        assert onboard2.status_code == 200
        assert "OMAKASE_PLUS_WEB_PLAYER_ENABLED=true" in onboard2.text
        assert "Plex, Jellyfin, or Emby" in onboard2.text
        assert "tmdb.svg" in onboard2.text

        overview = client.get("/plus/settings")
        assert overview.status_code == 200
        assert "Setup checklist" in overview.text
        assert "Off on this host" in overview.text
    finally:
        conn.close()
