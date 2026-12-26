"""Tests for qBittorrent 5.3.0 HTTP 204 auth, hardlink publisher, and Radarr/Sonarr clients."""

from __future__ import annotations

import asyncio
import sqlite3

import httpx
import pytest

from omakase.plus import connections, local_publisher
from omakase.plus.db import run_migrations
from omakase.plus.providers.qbittorrent import QBittorrentProvider
from omakase.plus.radarr_sonarr import RadarrClient, SonarrClient


def test_qbittorrent_530_login_204_and_delete_files():
    seen_delete: list[str] = []
    h = "A" * 40

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/auth/login":
            return httpx.Response(204, headers={"Set-Cookie": "SID=530; path=/"})
        if request.url.path == "/api/v2/torrents/info":
            return httpx.Response(
                200,
                json=[
                    {
                        "hash": h,
                        "name": "Show",
                        "category": "omakase",
                        "save_path": "/downloads/omakase",
                        "content_path": "/downloads/omakase/Show",
                        "state": "uploading",
                        "progress": 1.0,
                        "size": 1234,
                    }
                ],
            )
        if request.url.path == "/api/v2/torrents/delete":
            seen_delete.append(request.content.decode())
            return httpx.Response(200)
        return httpx.Response(404)

    async def run():
        provider = QBittorrentProvider(
            "http://qbit.local:8080",
            "admin",
            "pass",
            allow_delete=True,
            delete_files=True,
            transport=httpx.MockTransport(handler),
        )
        try:
            assert await provider.delete_item(h) is True
        finally:
            await provider.close()

    asyncio.run(run())
    assert len(seen_delete) == 1
    assert "deleteFiles=true" in seen_delete[0]


def test_radarr_and_sonarr_clients_request_and_delete(monkeypatch):
    monkeypatch.setenv("OMAKASE_ALLOW_PRIVATE_CATALOG_URLS", "true")
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        assert request.headers["X-Api-Key"] == "arr-secret"
        p = request.url.path
        if p == "/api/v3/system/status":
            return httpx.Response(200, json={"version": "5.0.0"})
        if p == "/api/v3/rootfolder":
            return httpx.Response(200, json=[{"path": "/data/library/movies"}])
        if p == "/api/v3/qualityprofile":
            return httpx.Response(200, json=[{"id": 1, "name": "HD-1080p"}])
        if p == "/api/v3/movie/lookup":
            return httpx.Response(
                200, json=[{"title": "Caveat", "tmdbId": 759507, "imdbId": "tt7917178"}]
            )
        if p == "/api/v3/movie" and request.method == "GET":
            return httpx.Response(200, json=[{"id": 7, "imdbId": "tt7917178", "tmdbId": 759507}])
        if p == "/api/v3/movie/7" and request.method == "DELETE":
            return httpx.Response(200)
        if p == "/api/v3/command":
            return httpx.Response(201, json={"id": 1})
        if p == "/api/v3/series/lookup":
            return httpx.Response(200, json=[{"title": "The Office", "tmdbId": 2316}])
        if p == "/api/v3/series" and request.method == "GET":
            return httpx.Response(200, json=[])
        if p == "/api/v3/series" and request.method == "POST":
            return httpx.Response(201, json={"id": 11, "tmdbId": 2316})
        return httpx.Response(404)

    async def run():
        transport = httpx.MockTransport(handler)
        radarr = RadarrClient("http://192.168.1.40:7878", "arr-secret", transport=transport)
        sonarr = SonarrClient("http://192.168.1.40:8989", "arr-secret", transport=transport)
        assert (await radarr.status())["version"] == "5.0.0"
        await radarr.request_movie("tt7917178", tmdb_id=759507)
        assert await radarr.delete_movie_by_imdb("tt7917178") is True
        await sonarr.request_series(2316)

    asyncio.run(run())
    assert ("DELETE", "/api/v3/movie/7") in calls
    assert ("POST", "/api/v3/series") in calls


def test_local_publisher_hardlinks_and_writes_receipt(tmp_path, monkeypatch):
    dl_dir = tmp_path / "downloads" / "omakase"
    lib_dir = tmp_path / "library"
    receipts_dir = tmp_path / "receipts"
    dl_dir.mkdir(parents=True)
    lib_dir.mkdir(parents=True)
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib_dir))
    monkeypatch.setenv("OMAKASE_RECEIPTS_ROOT", str(receipts_dir))

    ep1 = dl_dir / "Frieren - 01.mkv"
    ep1.write_bytes(b"video-data")

    conn = sqlite3.connect(tmp_path / "pub.db")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    run_migrations(conn)
    conn.execute("INSERT INTO users(id, email, password_hash) VALUES (1, 'a@b.invalid', 'x')")
    conn.execute(
        "INSERT INTO media_monitors(id, user_id, anilist_id, title, season_number, format, next_check_at) VALUES (5, 1, 154587, 'Frieren', 1, 'TV', '2026-12-03T00:00:00Z')"
    )
    conn.commit()
    try:
        res = asyncio.run(
            local_publisher.publish_local_download(
                conn,
                user_id=1,
                monitor_id=5,
                source_paths=[ep1],
                torrent_sources=[{"btih": "f" * 40, "torrent_name": "[SubsPlease] Frieren - 01"}],
            )
        )
        assert res["published"] == 1
        assert res["receipt"]["status"] == "active"
        published = next((lib_dir / "anime").rglob("*.mkv"))
        assert published.stat().st_ino == ep1.stat().st_ino
    finally:
        conn.close()
    assert len(connections._INTEGRATIONS) == 9


@pytest.mark.parametrize("folder", ["omakase/Show", "Show"])
def test_a_finished_download_is_found_in_the_category_folder(tmp_path, monkeypatch, folder):
    """The Compose file mounts "<import>" as "/downloads", and Omakase saves in "/downloads/omakase"."""
    from omakase.plus import media_sync

    imports, library = tmp_path / "import", tmp_path / "library"
    episode = imports / folder / "Show - 01.mkv"
    episode.parent.mkdir(parents=True)
    library.mkdir()
    episode.write_bytes(b"video")
    monkeypatch.setenv("OMAKASE_IMPORT_ROOT", str(imports))
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(library))
    monkeypatch.setenv("OMAKASE_QBITTORRENT_SAVE_ROOT", "/downloads/omakase")
    published = []

    async def publish(db, **said):
        published.append(said)

    monkeypatch.setattr(local_publisher, "publish_local_download", publish)
    monkeypatch.setattr(media_sync, "_monitor_withdrawn", lambda *_: False)

    asyncio.run(
        media_sync._publish_local_downloaded_asset(
            None,
            {"id": 5, "user_id": 1},
            storage_locator="Show",
            torrent_hash="f" * 40,
            source_title="Show - 01",
            quality="1080p",
            provider_kind="qbittorrent",
            provider_asset_id="f" * 40,
            usable={1},
            now="2026-12-25T00:00:00Z",
        )
    )

    assert [said["source_paths"] for said in published] == [[episode.resolve()]]


def test_local_connections_save_and_test_with_households_enabled(tmp_path, monkeypatch):
    from omakase.plus import households

    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_HOUSEHOLDS_ENABLED", "true")
    monkeypatch.setenv("OMAKASE_ALLOW_PRIVATE_CATALOG_URLS", "true")

    conn = sqlite3.connect(tmp_path / "conn_hh.db")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    run_migrations(conn)
    conn.execute("INSERT INTO users(id, email, password_hash) VALUES (1, 'o@e.invalid', 'x')")
    conn.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/auth/login":
            return httpx.Response(204, headers={"set-cookie": "SID=hh; Path=/"})
        if request.url.path == "/api/v2/app/version":
            return httpx.Response(200, text="v5.3.0")
        if request.url.path == "/api/v3/system/status":
            return httpx.Response(200, json={"version": "7.0.3"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    try:
        for integration, url, key in (
            ("qbittorrent", "http://192.168.1.40:8080", "admin:pw"),
            ("radarr", "http://192.168.1.40:7878", "radarr-key"),
            ("sonarr", "http://192.168.1.40:8989", "sonarr-key"),
        ):
            connections.save_connection(conn, 1, integration, url=url, api_key=key)
            res = asyncio.run(
                connections.test_connection(conn, 1, integration, transport=transport)
            )
            assert res["state"] == "connected"
            scopes = households.owner_connection_scopes(
                conn, owner_user_id=1, integration=integration
            )
            assert any(scope["kind"] == "personal" for scope in scopes)
        rows = conn.execute(
            "SELECT integration FROM user_connection_health WHERE user_id=1"
        ).fetchall()
        assert {row["integration"] for row in rows} == {"qbittorrent", "radarr", "sonarr"}
    finally:
        conn.close()


def test_qbittorrent_530_json_add_and_empty_content_path_queued():
    h = "D" * 40
    added = {"ok": False}

    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p == "/api/v2/auth/login":
            return httpx.Response(204, headers={"Set-Cookie": "SID=530; path=/"})
        if p == "/api/v2/torrents/categories":
            return httpx.Response(
                200, json={"omakase": {"name": "omakase", "savePath": "/downloads/omakase"}}
            )
        if p == "/api/v2/torrents/add":
            added["ok"] = True
            return httpx.Response(
                200,
                json={
                    "added_torrent_ids": [h.lower()],
                    "failure_count": 0,
                    "pending_count": 0,
                    "success_count": 1,
                },
            )
        if p == "/api/v2/torrents/info":
            rows = (
                [
                    {
                        "hash": h,
                        "name": "Queued Magnet",
                        "category": "omakase",
                        "save_path": "/downloads/omakase",
                        "content_path": "",
                        "state": "queuedDL",
                        "progress": 0.0,
                        "size": 0,
                    }
                ]
                if added["ok"]
                else []
            )
            return httpx.Response(200, json=rows)
        return httpx.Response(404)

    async def run():
        provider = QBittorrentProvider(
            "http://qbit.local:8080",
            "admin",
            "pass",
            transport=httpx.MockTransport(handler),
        )
        try:
            got_hash = await provider.acquire(f"magnet:?xt=urn:btih:{h}")
            assert got_hash == h
            listed = await provider.list_items()
            assert len(listed) == 1
            assert listed[0].external_id == h
            assert listed[0].storage_locator == ""
        finally:
            await provider.close()

    asyncio.run(run())
