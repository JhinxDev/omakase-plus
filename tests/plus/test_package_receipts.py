"""Tests for Package Receipts storage, JSON mirroring, snapshot-before-delete, and re-download."""

from __future__ import annotations

import asyncio
import json
import sqlite3

import httpx
import pytest

from omakase.plus import package_receipts
from omakase.plus.db import run_migrations
from omakase.plus.media_store import upsert_monitor
from omakase.plus.providers.qbittorrent import QBittorrentProvider


@pytest.fixture
def receipt_db(tmp_path, monkeypatch):
    monkeypatch.setenv("OMAKASE_RECEIPTS_ROOT", str(tmp_path / "receipts"))
    conn = sqlite3.connect(tmp_path / "receipts.db", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    run_migrations(conn)
    conn.execute(
        "INSERT INTO users(id, email, password_hash) VALUES (1, 'owner@example.invalid', 'x')"
    )
    conn.commit()
    yield conn, tmp_path / "receipts"
    conn.close()


def test_record_multi_torrent_season_receipt_and_json_mirror(receipt_db):
    db, root = receipt_db
    receipt = package_receipts.record_package_receipt(
        db,
        user_id=1,
        domain="anime",
        canonical_id="42",
        monitor_id=42,
        title="Frieren",
        year=2023,
        season_number=1,
        library_path="/tank/media/library/anime/Frieren/Season 01",
        sources=[
            {
                "btih": "a" * 40,
                "torrent_name": "[SubGroup] Frieren S01E01-E12 [1080p]",
                "indexer": "Nyaa",
                "release_group": "SubGroup",
                "resolution": "1080p",
                "bytes": 6_000_000_000,
                "episodes": list(range(1, 13)),
            },
            {
                "btih": "b" * 40,
                "torrent_name": "[AltGroup] Frieren S01E13 [1080p]",
                "indexer": "AnimeTosho",
                "release_group": "AltGroup",
                "resolution": "1080p",
                "bytes": 600_000_000,
                "episodes": [13],
            },
        ],
        files=[
            {
                "season_number": 1,
                "episode_number": ep,
                "relative_path": f"anime/Frieren/Season 01/Frieren - E{ep:02d}.mkv",
                "filename": f"Frieren - E{ep:02d}.mkv",
                "bytes": 500_000_000,
            }
            for ep in range(1, 14)
        ],
    )
    assert receipt["file_count"] == 13
    assert len(receipt["sources"]) == 2
    assert receipt["sources"][0]["btih"] == "A" * 40
    assert receipt["sources"][0]["magnet_uri"].startswith("magnet:?xt=urn:btih:" + "A" * 40)

    mirrors = list((root / "anime").glob("*.json"))
    assert len(mirrors) == 1
    mirrored = json.loads(mirrors[0].read_text(encoding="utf-8"))
    assert mirrored["title"] == "Frieren"
    assert len(mirrored["sources"]) == 2
    assert len(mirrored["files"]) == 13


def test_redownload_submits_all_recorded_magnets_to_qbittorrent(receipt_db):
    db, _ = receipt_db
    receipt = package_receipts.record_package_receipt(
        db,
        user_id=1,
        domain="anime",
        canonical_id="99",
        title="Dandadan",
        sources=[
            {"btih": "1" * 40, "torrent_name": "Dandadan Part 1"},
            {"btih": "2" * 40, "torrent_name": "Dandadan Part 2"},
        ],
    )

    added: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v2/auth/login":
            return httpx.Response(204, headers={"Set-Cookie": "SID=abc; path=/"})
        if path == "/api/v2/torrents/categories":
            return httpx.Response(
                200, json={"omakase": {"name": "omakase", "savePath": "/downloads/omakase"}}
            )
        if path == "/api/v2/torrents/info":
            h = request.url.params.get("hashes", "")
            if h and h in added:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "hash": h,
                            "name": "Dandadan",
                            "category": "omakase",
                            "save_path": "/downloads/omakase",
                            "content_path": "/downloads/omakase/Dandadan",
                            "state": "downloading",
                            "progress": 0.1,
                            "size": 1000,
                        }
                    ],
                )
            return httpx.Response(200, json=[])
        if path == "/api/v2/torrents/add":
            body = request.content.decode()
            added.append("1" * 40 if ("1" * 40) in body else "2" * 40)
            return httpx.Response(200, text="Ok.")
        return httpx.Response(404)

    async def run():
        qbit = QBittorrentProvider(
            "http://qbittorrent.local:8080",
            "omakase",
            "secret",
            transport=httpx.MockTransport(handler),
        )
        try:
            updated = await package_receipts.redownload_receipt(db, 1, receipt["id"], qbit=qbit)
            assert updated["status"] == "redownloading"
        finally:
            await qbit.close()

    asyncio.run(run())
    assert len(added) == 2


def test_import_migration_receipts(receipt_db, tmp_path):
    db, _ = receipt_db
    mig_dir = tmp_path / "mig"
    mig_dir.mkdir()
    (mig_dir / "all-60-titles-snapshot.json").write_text(
        json.dumps(
            {
                "keep_titles": [
                    {
                        "domain": "movies",
                        "imdb_id": "tt7917178",
                        "title": "Caveat",
                        "year": 2021,
                        "action": "keep",
                        "torrents": [
                            {"hash": "c" * 40, "filename": "Caveat.2021.mkv", "bytes": 1500}
                        ],
                        "files": [
                            {"dest_rel": "Caveat (2021) {imdb-tt7917178}/Caveat.mkv", "bytes": 1500}
                        ],
                    }
                ],
                "delete_titles": [
                    {
                        "domain": "tv",
                        "tmdb_id": 95396,
                        "title": "Severance",
                        "year": 2022,
                        "action": "delete",
                        "torrents": [
                            {"hash": "d" * 40, "filename": "Severance.S01.mkv", "bytes": 5000}
                        ],
                        "files": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    summary = package_receipts.import_migration_receipts(db, 1, mig_dir)
    assert summary["imported"] == 2
    deleted = package_receipts.list_receipts(db, 1, status="deleted")
    assert len(deleted) == 1
    assert deleted[0]["title"] == "Severance"


def test_a_receipt_points_at_a_poster_that_exists(receipt_db):
    db, _root = receipt_db
    db.execute(
        """INSERT INTO tv_catalog (user_id, tmdb_id, metadata_json, updated_at)
           VALUES (1, 1399, '{"imdb_id": "tt0944947"}', '2026-12-01T00:00:00Z')"""
    )
    monitor = upsert_monitor(db, user_id=1, anilist_id=154587, title="Frieren", format="TV")
    db.commit()

    def poster(domain, key, monitor_id=None):
        return package_receipts.record_package_receipt(
            db,
            user_id=1,
            domain=domain,
            canonical_id=key,
            monitor_id=monitor_id,
            title=f"{domain} {key}",
            library_path=f"/library/{domain}/{key}",
            sources=[],
            files=[],
        )["poster_href"]

    assert poster("movie", "tt0113277") == "/plus/movies/tt0113277/artwork?variant=poster"
    assert poster("tv", "1399") == "/plus/tv/1399/artwork?variant=poster"
    assert poster("tv", "tt0944947") == "/plus/tv/1399/artwork?variant=poster"
    assert poster("tv", "tt0000001") is None  # not in the catalog: no picture instead of an error
    assert poster("anime", str(monitor), monitor) == "/plus/media/154587/poster"
    assert poster("anime", "9999", None) is None
