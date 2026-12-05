"""Regression tests for v0.10.8: search spelling recovery, airing auto-sync, Continue Watching lifecycle, and local episode frame thumbnails."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image

from omakase.plus import (
    direct,
    for_you,
    history_artwork,
    history_artwork_routes,
    home_shell,
    local_library,
    media_sync,
    tv_provider_requests,
)
from omakase.plus.auth import create_session
from omakase.plus.catalog_search import AnimeCatalogSearch, CatalogSearchError
from omakase.plus.db import run_migrations
from omakase.plus.deps import get_db
from omakase.plus.media_store import ensure_media_provider, upsert_asset, upsert_monitor
from omakase.plus.media_types import MediaSyncResult
from omakase.plus.movies import MovieConnections
from omakase.plus.native_tv_library import episode_image_identity
from omakase.plus.providers.contracts import ProviderCapabilities, ProviderFile, ProviderItem
from omakase.plus.tv_service import TVService
from omakase.plus.web_playback_catalog import personal_scope


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    monkeypatch.setattr(history_artwork, "poster_cache_root", lambda: tmp_path / "posters")
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    run_migrations(conn)
    conn.execute(
        "INSERT INTO users(id, email, password_hash) VALUES (1, 'owner@example.test', 'hash')"
    )
    conn.commit()
    personal_scope(conn, 1)
    history_artwork._CACHE.clear()
    history_artwork._SERIES_ROWS.clear()
    local_library.invalidate_cache()
    yield conn
    history_artwork._CACHE.clear()
    history_artwork._SERIES_ROWS.clear()
    local_library.invalidate_cache()
    conn.close()


def _jpeg_bytes(color="teal") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (128, 72), color).save(buf, format="JPEG")
    return buf.getvalue()


def _vermilion_media() -> dict:
    return {
        "id": 195571,
        "type": "ANIME",
        "title": {
            "english": "The Vermilion Mask",
            "romaji": "Shuiro no Kamen",
            "native": "朱色の仮面",
        },
        "seasonYear": 2026,
        "startDate": {"year": 2026},
        "format": "TV",
        "episodes": None,
        "status": "RELEASING",
        "description": "Masks of power.",
        "genres": ["Action"],
        "coverImage": {
            "large": "https://s4.anilist.co/file/anilistcdn/media/anime/cover/medium/bx195571-fvj7u5GI7BRT.jpg"
        },
        "studios": {"nodes": [{"name": "100studio"}]},
    }


# ---------------------------------------------------------------------------
# 1. Search spelling-variant recovery
# ---------------------------------------------------------------------------


def test_catalog_search_recovers_double_letter_variants_and_preserves_exact_and_429(db):
    queries: list[str] = []

    def handler(request):
        payload = json.loads(request.content)
        term = payload["variables"]["search"]
        queries.append(term)
        if term == "The vermillion mask":
            return httpx.Response(200, json={"data": {"Page": {"media": []}}})
        if term == "Vermillion":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "Page": {
                            "media": [
                                {
                                    "id": 104330,
                                    "type": "ANIME",
                                    "title": {
                                        "english": "Aragne: Sign of Vermillion",
                                        "romaji": "Aragne no Mushikago",
                                    },
                                    "format": "MOVIE",
                                    "status": "FINISHED",
                                    "episodes": 1,
                                },
                                {
                                    "id": 101384,
                                    "type": "ANIME",
                                    "title": {
                                        "english": "Lord of Vermilion: The Crimson King",
                                        "romaji": "Lord of Vermillion",
                                    },
                                    "format": "TV",
                                    "status": "FINISHED",
                                    "episodes": 12,
                                },
                            ]
                        }
                    }
                },
            )
        if term in {"The vermilion mask", "Vermilion", "The Vermilion Mask"}:
            return httpx.Response(200, json={"data": {"Page": {"media": [_vermilion_media()]}}})
        return httpx.Response(200, json={"data": {"Page": {"media": []}}})

    transport = httpx.MockTransport(handler)

    # 1a: "The vermillion mask" -> 0 rows -> falls back to "The vermilion mask" -> finds 195571
    cards = asyncio.run(
        AnimeCatalogSearch(db, 1, transport=transport).search("The vermillion mask")
    )
    assert [c["id"] for c in cards] == [195571]
    assert queries == ["The vermillion mask", "The vermilion mask"]

    # 1b: "Vermillion" -> weak partial matches -> falls back to "Vermilion" -> includes 195571
    queries.clear()
    cards = asyncio.run(AnimeCatalogSearch(db, 1, transport=transport).search("Vermillion"))
    assert 195571 in [c["id"] for c in cards]
    assert queries == ["Vermillion", "Vermilion"]

    # 1c: Exact query makes only 1 HTTP call
    queries.clear()
    cards = asyncio.run(AnimeCatalogSearch(db, 1, transport=transport).search("The Vermilion Mask"))
    assert [c["id"] for c in cards] == [195571]
    assert queries == ["The Vermilion Mask"]

    # 1d: 429 rate-limit propagates immediately without fallback
    rate_calls: list[str] = []

    def rate_handler(request):
        rate_calls.append("hit")
        return httpx.Response(429, headers={"Retry-After": "42"})

    with pytest.raises(CatalogSearchError) as exc:
        asyncio.run(
            AnimeCatalogSearch(db, 1, transport=httpx.MockTransport(rate_handler)).search(
                "The vermillion mask"
            )
        )
    assert exc.value.code == "rate_limited"
    assert len(rate_calls) == 1


def test_direct_search_falls_back_on_double_letters_and_aired_count_uses_schedule(monkeypatch):
    seen: list[str] = []

    def fake_post(query, variables):
        seen.append(variables["search"])
        if variables["search"] == "The vermillion mask":
            return {"data": {"Page": {"media": []}}}
        return {
            "data": {
                "Page": {
                    "media": [
                        {
                            "id": 195571,
                            "title": {"english": "The Vermilion Mask", "romaji": "Shuiro no Kamen"},
                            "synonyms": [],
                            "format": "TV",
                            "status": "RELEASING",
                            "episodes": None,
                            "season": "FALL",
                            "seasonYear": 2026,
                            "genres": ["Action"],
                            "nextAiringEpisode": None,
                            "airingSchedule": {"nodes": [{"episode": 1}, {"episode": 8}]},
                            "relations": {"edges": []},
                        }
                    ]
                }
            }
        }

    monkeypatch.setattr(direct, "_post", fake_post)
    results = direct.search_direct_requests("The vermillion mask")
    assert seen == ["The vermillion mask", "The vermilion mask"]
    assert len(results) == 1
    assert results[0].anilist_id == 195571
    assert results[0].aired_episodes == 8


# ---------------------------------------------------------------------------
# 2. Airing auto-check, local download publication & TV/Sonarr refresh
# ---------------------------------------------------------------------------


class _FakeLocalProvider:
    def __init__(self, items_by_id: dict[str, ProviderItem]):
        self.items_by_id = items_by_id
        self.capabilities = ProviderCapabilities(
            kind="qbittorrent",
            acquisition=True,
            adoption=True,
            instant_check=False,
            file_selection=False,
            deletion=False,
            local_storage=True,
        )

    async def health(self, *, checked_at: str):
        return SimpleNamespace(
            status="healthy", reason_code="READY", detail="ok", checked_at=checked_at
        )

    async def list_items(self):
        return list(self.items_by_id.values())

    async def get_item(self, external_id: str):
        return self.items_by_id.get(external_id)


def test_media_sync_publishes_single_and_folder_local_downloads_and_15m_schedule(
    db, monkeypatch, tmp_path
):
    imp_root = tmp_path / "imports"
    lib_root = tmp_path / "library"
    imp_root.mkdir()
    lib_root.mkdir()
    monkeypatch.setenv("OMAKASE_IMPORT_ROOT", str(imp_root))
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib_root))

    single_file = imp_root / "[VARYG] The Vermilion Mask S01E01 (1080p).mkv"
    single_file.write_bytes(b"ep1-video-bytes")
    pack_dir = imp_root / "The Vermilion Mask Pack"
    pack_dir.mkdir()
    ep2 = pack_dir / "[VARYG] The Vermilion Mask S01E02 (1080p).mkv"
    ep3 = pack_dir / "[VARYG] The Vermilion Mask S01E03 (1080p).mkv"
    ep2.write_bytes(b"ep2-video-bytes")
    ep3.write_bytes(b"ep3-video-bytes")

    monitor_id = upsert_monitor(
        db,
        user_id=1,
        anilist_id=195571,
        title="The Vermilion Mask",
        search_titles=("The Vermilion Mask",),
        release_status="RELEASING",
        season_number=1,
        expected_episodes=12,
        aired_episodes=4,
    )
    h1 = "a" * 40
    h2 = "b" * 40
    h3 = "c" * 40
    qb_provider_id = ensure_media_provider(
        db,
        user_id=1,
        kind="qbittorrent",
        label="Qbittorrent",
        config={},
        capabilities={},
    )
    upsert_asset(
        db,
        monitor_id=monitor_id,
        torrent_hash=h1,
        source_title="The.Vermilion.Mask.S01E01.1080p",
        provider_id=qb_provider_id,
        provider_asset_id=h1,
        storage_backend="local",
        planned_coverage=(1,),
        status="downloading",
    )
    upsert_asset(
        db,
        monitor_id=monitor_id,
        torrent_hash=h2,
        source_title="The Vermilion Mask S01E02-E03",
        provider_id=qb_provider_id,
        provider_asset_id=h2,
        storage_backend="local",
        planned_coverage=(2, 3),
        status="downloading",
    )
    # Also an active downloading Ep 4
    upsert_asset(
        db,
        monitor_id=monitor_id,
        torrent_hash=h3,
        source_title="The.Vermilion.Mask.S01E04.1080p",
        provider_id=qb_provider_id,
        provider_asset_id=h3,
        storage_backend="local",
        planned_coverage=(4,),
        status="downloading",
    )
    db.commit()

    provider = _FakeLocalProvider(
        {
            h1: ProviderItem(
                external_id=h1,
                name="[VARYG] The Vermilion Mask S01E01 (1080p).mkv",
                status="downloaded",
                progress=100.0,
                bytes_total=15,
                bytes_done=15,
                files=(
                    ProviderFile(
                        id=1,
                        path="[VARYG] The Vermilion Mask S01E01 (1080p).mkv",
                        bytes=15,
                        selected=True,
                    ),
                ),
                content_hash=h1,
                storage_locator="[VARYG] The Vermilion Mask S01E01 (1080p).mkv",
            ),
            h2: ProviderItem(
                external_id=h2,
                name="The Vermilion Mask Pack",
                status="downloaded",
                progress=100.0,
                bytes_total=30,
                bytes_done=30,
                files=(
                    ProviderFile(
                        id=1,
                        path="[VARYG] The Vermilion Mask S01E02 (1080p).mkv",
                        bytes=15,
                        selected=True,
                    ),
                    ProviderFile(
                        id=2,
                        path="[VARYG] The Vermilion Mask S01E03 (1080p).mkv",
                        bytes=15,
                        selected=True,
                    ),
                ),
                content_hash=h2,
                storage_locator="The Vermilion Mask Pack",
            ),
            h3: ProviderItem(
                external_id=h3,
                name="[VARYG] The Vermilion Mask S01E04 (1080p).mkv",
                status="downloading",
                progress=50.0,
                bytes_total=20,
                bytes_done=10,
                files=(),
                content_hash=h3,
                storage_locator="",
            ),
        }
    )

    monitor = db.execute("SELECT * FROM media_monitors WHERE id=?", (monitor_id,)).fetchone()
    now = "2026-12-04T12:00:00Z"
    asyncio.run(media_sync._refresh_existing_assets(db, monitor, rd=provider, now=now))
    # Idempotent repeat call
    asyncio.run(media_sync._refresh_existing_assets(db, monitor, rd=provider, now=now))

    local_eps = local_library.local_anime_episodes(db, 1, monitor_id)
    assert sorted(local_eps) == [1, 2, 3]
    receipts = db.execute(
        "SELECT * FROM package_receipts WHERE user_id=1 AND monitor_id=?", (monitor_id,)
    ).fetchall()
    assert len(receipts) == 1

    # In-flight download schedules 15-minute recheck
    media_sync.schedule_monitor(
        db,
        monitor_id=monitor_id,
        now=now,
        sync_result=MediaSyncResult(
            monitor_id=monitor_id,
            run_id=1,
            outcome="partial",
            required=frozenset({1, 2, 3, 4}),
            covered=frozenset({1, 2, 3}),
            accepted_assets=(),
            detail="partial",
        ),
    )
    updated = db.execute(
        "SELECT active, next_check_at FROM media_monitors WHERE id=?", (monitor_id,)
    ).fetchone()
    assert updated["active"] == 1
    assert updated["next_check_at"] == "2026-12-04T12:15:00Z"


def test_local_tv_request_submits_sonarr_refreshes_without_riven_flag_and_preserves_watch_updated_at(
    db, monkeypatch, tmp_path
):
    monkeypatch.delenv("OMAKASE_TV_REQUEST_RIVEN", raising=False)
    lib_root = tmp_path / "library"
    (lib_root / "tv" / "Show (2026) {tmdb-42}" / "Season 01").mkdir(parents=True)
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib_root))

    sonarr_calls: list[tuple[int, bool]] = []

    class FakeSonarr:
        async def request_series(self, tmdb_id: int, *, search: bool = True):
            sonarr_calls.append((tmdb_id, search))
            return {"id": 99, "tmdbId": tmdb_id}

    monkeypatch.setattr(
        "omakase.plus.connections.sonarr_client_for_user",
        lambda _db, _uid: FakeSonarr(),
    )

    def seerr_handler(request):
        if request.url.path == "/api/v1/tv/42":
            return httpx.Response(
                200,
                json={
                    "id": 42,
                    "name": "Ongoing Show",
                    "status": "Returning Series",
                    "inProduction": True,
                    "firstAirDate": "2026-10-01",
                    "externalIds": {"imdbId": "tt4242424"},
                    "seasons": [
                        {
                            "seasonNumber": 1,
                            "name": "Season 1",
                            "airDate": "2026-10-01",
                            "episodeCount": 2,
                        }
                    ],
                },
            )
        if request.url.path == "/api/v1/tv/42/season/1":
            return httpx.Response(
                200,
                json={
                    "seasonNumber": 1,
                    "episodes": [
                        {
                            "seasonNumber": 1,
                            "episodeNumber": 1,
                            "name": "Ep 1",
                            "airDate": "2026-10-01",
                        },
                        {
                            "seasonNumber": 1,
                            "episodeNumber": 2,
                            "name": "Ep 2",
                            "airDate": "2026-10-08",
                        },
                    ],
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(seerr_handler)
    conn = MovieConnections(
        enabled=False,
        seerr_url="https://seerr.example.test",
        seerr_api_key="seerr-key",
        seerr_enabled=True,
    )
    monkeypatch.setattr(for_you, "movie_connections", lambda _db, _uid: conn)
    monkeypatch.setattr("omakase.plus.connections.movie_connections", lambda _db, _uid: conn)
    monkeypatch.setattr(
        for_you,
        "TVService",
        lambda conn_db, c, **kw: TVService(conn_db, c, transport=transport, **kw),
    )
    monkeypatch.setattr(
        "omakase.plus.tv_service.TVService",
        lambda conn_db, c, **kw: TVService(conn_db, c, transport=transport, **kw),
    )

    # Initial submit_request calls Sonarr and creates tv_provider_requests
    asyncio.run(for_you.submit_request(db, 1, "tv", "42"))
    assert (42, True) in sonarr_calls
    req = tv_provider_requests.read(db, 1, 42)
    assert req is not None
    assert req["snapshot"]["library"]["provider"] == "Local storage"

    # Watch S01E01 with an explicit watch timestamp, then force season metadata refresh
    watch_ts = "2026-11-01T10:00:00Z"
    svc = TVService(db, conn, transport=transport)
    asyncio.run(svc.season(1, 42, 1))
    db.execute(
        "UPDATE tv_episodes SET watched=1, watch_source='manual', updated_at=? WHERE user_id=1 AND tmdb_id=42 AND season_number=1 AND episode_number=1",
        (watch_ts,),
    )
    db.commit()

    # Simulate stale attempt (5h ago) and missing released Ep 2 -> refresh_pending nudges Sonarr again
    stale_time = (datetime.now(UTC) - timedelta(hours=5)).isoformat().replace("+00:00", "Z")
    db.execute(
        "UPDATE tv_provider_requests SET attempted_at=?, snapshot_json=json_set(snapshot_json, '$.sonarr_checked_at', ?) WHERE user_id=1 AND title_id=42",
        (stale_time, stale_time),
    )
    db.commit()

    sonarr_calls.clear()
    asyncio.run(tv_provider_requests.refresh_pending(db, heartbeat=lambda: None))
    assert sonarr_calls == [(42, True)]
    ep1_row = db.execute(
        "SELECT updated_at FROM tv_episodes WHERE user_id=1 AND tmdb_id=42 AND season_number=1 AND episode_number=1"
    ).fetchone()
    assert ep1_row["updated_at"] == watch_ts


# ---------------------------------------------------------------------------
# 3. Continue Watching catch-up & resurface in last-watched order
# ---------------------------------------------------------------------------


def test_continue_watching_airing_hides_when_caught_up_and_resurfaces_by_last_watch_at(
    db, monkeypatch, tmp_path
):
    lib_root = tmp_path / "library"
    anime_dir = lib_root / "anime" / "Show A {anilist-101}" / "Season 01"
    anime_b_dir = lib_root / "anime" / "Show B {anilist-102}" / "Season 01"
    tv_dir = lib_root / "tv" / "Show TV (2026) {tmdb-55}" / "Season 01"
    anime_dir.mkdir(parents=True)
    anime_b_dir.mkdir(parents=True)
    tv_dir.mkdir(parents=True)
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib_root))

    for ep in range(1, 5):
        (anime_dir / f"Show A - S01E{ep:02d}.mkv").write_bytes(b"x")
        (tv_dir / f"Show TV - S01E{ep:02d}.mkv").write_bytes(b"x")
    (anime_b_dir / "Show B - S01E01.mkv").write_bytes(b"x")
    (anime_b_dir / "Show B - S01E02.mkv").write_bytes(b"x")

    # Anime A: 4 watched at T1 (older); Anime B: 1 watched at T2 (newer)
    m_a = upsert_monitor(
        db,
        user_id=1,
        anilist_id=101,
        title="Show A",
        search_titles=("Show A",),
        release_status="RELEASING",
        season_number=1,
        expected_episodes=12,
        aired_episodes=4,
    )
    m_b = upsert_monitor(
        db,
        user_id=1,
        anilist_id=102,
        title="Show B",
        search_titles=("Show B",),
        release_status="RELEASING",
        season_number=1,
        expected_episodes=12,
        aired_episodes=4,
    )
    upsert_asset(
        db,
        monitor_id=m_a,
        torrent_hash="1" * 40,
        source_title="Show A S01",
        storage_backend="local",
        usable_coverage=(1, 2, 3, 4),
        inventory_verified_at="2026-12-01T00:00:00Z",
        status="downloaded",
    )
    upsert_asset(
        db,
        monitor_id=m_b,
        torrent_hash="2" * 40,
        source_title="Show B S01",
        storage_backend="local",
        usable_coverage=(1, 2),
        inventory_verified_at="2026-12-01T00:00:00Z",
        status="downloaded",
    )
    we_a = db.execute(
        "INSERT INTO watch_entries(user_id, monitor_id, anilist_id, season_number, status, progress_episodes, episode_total, last_source, revision) VALUES (1, ?, 101, 1, 'watching', 4, 12, 'web_player', 1)",
        (m_a,),
    ).lastrowid
    we_b = db.execute(
        "INSERT INTO watch_entries(user_id, monitor_id, anilist_id, season_number, status, progress_episodes, episode_total, last_source, revision) VALUES (1, ?, 102, 1, 'watching', 1, 12, 'web_player', 1)",
        (m_b,),
    ).lastrowid
    db.execute(
        "INSERT INTO watch_events(watch_entry_id, user_id, source, event_key, kind, episode, confidence, disposition, observed_at, payload_json) VALUES (?, 1, 'web_player', 'w:a:4', 'progress', 4, 'exact', 'accepted', '2026-12-02T10:00:00Z', ?)",
        (we_a, json.dumps({"watched_at": "2026-12-02T10:00:00Z"})),
    )
    db.execute(
        "INSERT INTO watch_events(watch_entry_id, user_id, source, event_key, kind, episode, confidence, disposition, observed_at, payload_json) VALUES (?, 1, 'web_player', 'w:b:1', 'progress', 1, 'exact', 'accepted', '2026-12-03T10:00:00Z', ?)",
        (we_b, json.dumps({"watched_at": "2026-12-03T10:00:00Z"})),
    )

    # TV show: watched S01E04 at T1; TV B: watched S01E01 at T2
    db.execute(
        "INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at) VALUES (1, 55, ?, '2026-12-01T00:00:00Z')",
        (json.dumps({"tmdb_id": 55, "title": "Show TV", "in_collection": 1}),),
    )
    db.execute(
        "INSERT INTO tv_episodes(user_id, tmdb_id, season_number, episode_number, metadata_json, watched, watch_source, plex_present, updated_at) VALUES (1, 55, 1, 4, ?, 1, 'manual', 0, '2026-12-02T09:00:00Z')",
        (json.dumps({"season_number": 1, "episode_number": 4, "air_date": "2026-11-20"}),),
    )
    db.execute(
        "INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at) VALUES (1, 56, ?, '2026-12-01T00:00:00Z')",
        (json.dumps({"tmdb_id": 56, "title": "Show TV B", "in_collection": 1}),),
    )
    db.execute(
        "INSERT INTO tv_episodes(user_id, tmdb_id, season_number, episode_number, metadata_json, watched, watch_source, plex_present, updated_at) VALUES (1, 56, 1, 1, ?, 1, 'manual', 0, '2026-12-03T09:00:00Z')",
        (json.dumps({"season_number": 1, "episode_number": 1, "air_date": "2026-11-20"}),),
    )
    (tmp_path / "library" / "tv" / "Show TV B (2026) {tmdb-56}" / "Season 01").mkdir(parents=True)
    (
        tmp_path
        / "library"
        / "tv"
        / "Show TV B (2026) {tmdb-56}"
        / "Season 01"
        / "Show TV B - S01E01.mkv"
    ).write_bytes(b"x")
    (
        tmp_path
        / "library"
        / "tv"
        / "Show TV B (2026) {tmdb-56}"
        / "Season 01"
        / "Show TV B - S01E02.mkv"
    ).write_bytes(b"x")
    db.commit()

    # Step 1: Both Show A and Show TV are caught up -> hidden from Continue Watching
    proj1 = home_shell.projection(db, user_id=1)
    rows1 = {r["id"]: [c["title"] for c in r["cards"]] for r in proj1["rows"]}
    assert rows1["continue-anime"] == ["Show B"]
    assert rows1["continue-tv"] == ["Show TV B"]

    # Step 2: Ep 5 airs on AniList BEFORE download finishes -> Show A stays hidden!
    db.execute("UPDATE media_monitors SET aired_episodes=5 WHERE id=?", (m_a,))
    db.commit()
    proj2 = home_shell.projection(db, user_id=1)
    rows2 = {r["id"]: [c["title"] for c in r["cards"]] for r in proj2["rows"]}
    assert rows2["continue-anime"] == ["Show B"]

    # Step 3: Ep 5 arrives on local storage -> both Show A and Show TV reappear AFTER Show B / Show TV B
    # because Show B / Show TV B were watched more recently (2026-12-03 vs 2026-12-02)
    (anime_dir / "Show A - S01E05.mkv").write_bytes(b"ep5")
    (tv_dir / "Show TV - S01E05.mkv").write_bytes(b"ep5")
    local_library.invalidate_cache()
    proj3 = home_shell.projection(db, user_id=1)
    rows3 = {r["id"]: [c["title"] for c in r["cards"]] for r in proj3["rows"]}
    assert rows3["continue-anime"] == ["Show B", "Show A"]
    assert rows3["continue-tv"] == ["Show TV B", "Show TV"]


# ---------------------------------------------------------------------------
# 4. Episode frame thumbnails (local anime & TV fallback)
# ---------------------------------------------------------------------------


def test_local_episode_frame_thumbnails_for_anime_tv_and_native(db, monkeypatch, tmp_path):
    lib_root = tmp_path / "library"
    anime_dir = lib_root / "anime" / "Local Anime {anilist-300}" / "Season 01"
    tv_dir = lib_root / "tv" / "Local TV (2026) {tmdb-88}" / "Season 01"
    anime_dir.mkdir(parents=True)
    tv_dir.mkdir(parents=True)
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib_root))

    (anime_dir / "Local Anime - S01E01.mkv").write_bytes(b"a1")
    (anime_dir / "Local Anime - S01E02.mkv").write_bytes(b"a2")
    (tv_dir / "Local TV - S01E01.mkv").write_bytes(b"t1")

    m_id = upsert_monitor(
        db,
        user_id=1,
        anilist_id=300,
        title="Local Anime",
        search_titles=("Local Anime",),
        release_status="RELEASING",
        season_number=1,
        expected_episodes=12,
        aired_episodes=2,
    )
    db.execute(
        "INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at) VALUES (1, 88, ?, '2026-12-01T00:00:00Z')",
        (json.dumps({"tmdb_id": 88, "title": "Local TV", "in_collection": 1}),),
    )
    db.execute(
        "INSERT INTO tv_episodes(user_id, tmdb_id, season_number, episode_number, metadata_json, watched, watch_source, plex_present, updated_at) VALUES (1, 88, 1, 1, ?, 0, 'none', 0, '2026-12-01T00:00:00Z')",
        (json.dumps({"season_number": 1, "episode_number": 1, "still_url": None}),),
    )
    db.commit()

    offsets: list[str] = []
    monkeypatch.setattr(
        history_artwork.shutil,
        "which",
        lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None,
    )
    monkeypatch.setattr(local_library, "probe_local_duration", lambda _path, default=1440.0: 1440.0)

    def fake_run(cmd, **_kwargs):
        ss_idx = cmd.index("-ss") + 1
        offsets.append(cmd[ss_idx])
        color = "crimson" if "S01E01" in str(cmd[cmd.index("-i") + 1]) else "royalblue"
        return SimpleNamespace(returncode=0, stdout=_jpeg_bytes(color), stderr=b"")

    monkeypatch.setattr(history_artwork.subprocess, "run", fake_run)
    monkeypatch.setattr(
        history_artwork,
        "_fetch_anizip_episodes",
        lambda _aid: asyncio.sleep(0, result={}),
    )

    app = FastAPI()
    app.include_router(history_artwork_routes.create_history_artwork_router(), prefix="/plus")
    app.dependency_overrides[get_db] = lambda: db

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            client.cookies.set("omakase_session", create_session(db, 1))
            meta_resp = await client.get(f"/plus/series/episodes/anime/{m_id}")
            assert meta_resp.status_code == 200
            assert meta_resp.json() == {
                "1": {"title": "", "artwork": True},
                "2": {"title": "", "artwork": True},
            }

            ep1 = await client.get(f"/plus/series/artwork/anime/{m_id}/1")
            ep2 = await client.get(f"/plus/series/artwork/anime/{m_id}/2")
            assert ep1.status_code == ep2.status_code == 200
            assert ep1.headers["content-type"].startswith("image/webp")
            assert hashlib.sha256(ep1.content).digest() != hashlib.sha256(ep2.content).digest()
            assert len(offsets) == 2 and offsets[0] != offsets[1]

            # Cached on second fetch (no extra ffmpeg call)
            ep1_cached = await client.get(f"/plus/series/artwork/anime/{m_id}/1")
            assert ep1_cached.content == ep1.content
            assert len(offsets) == 2

            # TV without TMDB still falls back to local frame extraction
            tv1 = await client.get("/plus/series/artwork/tv/88/1/1")
            assert tv1.status_code == 200
            assert tv1.headers["content-type"].startswith("image/webp")

    asyncio.run(exercise())

    # Native episode_image_identity resolves local anime frame identically
    scope = personal_scope(db, 1)
    native_id = episode_image_identity(db, scope, "anime", m_id, 1, 1)
    assert native_id == episode_image_identity(db, scope, "anime", m_id, 1, 1)
    native_bytes, media_type = asyncio.run(history_artwork.episode_artwork(db, native_id))
    assert media_type == "image/webp" and len(native_bytes) > 0


def test_local_pending_refreshes_unrequested_tv_catalog_without_fk_failure(db, monkeypatch):
    from omakase.plus import connections

    db.execute(
        "INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at) VALUES (1, 999, ?, '2026-12-01T00:00:00Z')",
        (
            json.dumps(
                {
                    "tmdb_id": 999,
                    "title": "Ongoing Series",
                    "in_collection": True,
                    "status": "Returning Series",
                    "seasons": [{"season_number": 1, "episode_count": 2, "released": True}],
                }
            ),
        ),
    )
    db.execute(
        "INSERT INTO tv_episodes(user_id, tmdb_id, season_number, episode_number, metadata_json, watched, watch_source, plex_present, updated_at) VALUES (1, 999, 1, 2, ?, 0, 'none', 0, '2026-12-01T00:00:00Z')",
        (json.dumps({"season_number": 1, "episode_number": 2, "air_date": "2026-12-01"}),),
    )
    db.commit()

    monkeypatch.setattr(
        tv_provider_requests.playback,
        "select",
        lambda _db, _uid: SimpleNamespace(local_route=True, cloud_route=False),
    )
    monkeypatch.setattr(
        connections,
        "movie_connections",
        lambda _db, _uid: MovieConnections(
            enabled=False,
            seerr_enabled=True,
            seerr_url="http://seerr.test",
            seerr_api_key="k",
        ),
    )
    sonarr_calls: list[tuple[int, bool]] = []

    class FakeSonarr:
        async def request_series(self, tmdb_id: int, *, search: bool = False):
            sonarr_calls.append((tmdb_id, search))

    monkeypatch.setattr(connections, "sonarr_client_for_user", lambda _db, _uid: FakeSonarr())
    monkeypatch.setattr(
        tv_provider_requests.local_library,
        "local_tv_episode_ids",
        lambda _db, _uid, _tid: {(1, 1)},
    )
    meta_refreshes: list[int] = []
    season_refreshes: list[tuple[int, int]] = []

    async def fake_meta_tv(_self, tid: int):
        meta_refreshes.append(tid)
        return {
            "tmdb_id": tid,
            "title": "Ongoing Series",
            "in_collection": True,
            "status": "Returning Series",
            "seasons": [{"season_number": 1, "episode_count": 2, "released": True}],
        }

    async def fake_season(_self, _uid: int, tid: int, season_num: int):
        season_refreshes.append((tid, season_num))

    monkeypatch.setattr(TVService, "_metadata_tv", fake_meta_tv)
    monkeypatch.setattr(TVService, "season", fake_season)

    asyncio.run(tv_provider_requests._refresh_local_pending(db, heartbeat=lambda: None))

    assert meta_refreshes == [999]
    assert season_refreshes == [(999, 1)]
    assert sonarr_calls == [(999, True)]
    assert db.execute("SELECT COUNT(*) FROM for_you_requests").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM tv_provider_requests").fetchone()[0] == 0
    updated_at = db.execute(
        "SELECT updated_at FROM tv_catalog WHERE user_id=1 AND tmdb_id=999"
    ).fetchone()[0]
    assert updated_at > "2026-12-01T00:00:00Z"


def test_direct_post_handles_429_retry_and_raises_friendly_message(monkeypatch):
    direct._MEDIA_CACHE.clear()
    attempts = 0
    slept: list[float] = []

    class FakeResp:
        def __init__(
            self, status_code: int, payload: dict | None = None, headers: dict | None = None
        ):
            self.status_code = status_code
            self._payload = payload or {}
            self.headers = headers or {}
            self.request = httpx.Request("POST", direct.API_URL)

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("rate limited", request=self.request, response=self)

        def json(self):
            return self._payload

    class FakeHttpClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *_args, **_kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return FakeResp(429, headers={"retry-after": "1"})
            return FakeResp(200, {"data": {"Media": {"id": 42}}})

    monkeypatch.setattr(direct.httpx, "Client", FakeHttpClient)
    monkeypatch.setattr(direct.time, "sleep", lambda sec: slept.append(sec))

    assert direct._post("query{}", {}) == {"data": {"Media": {"id": 42}}}
    assert slept == [1.0]

    # Persistent 429 raises clean ValueError instead of leaking httpx URL exception.
    class Always429Client(FakeHttpClient):
        def post(self, *_args, **_kwargs):
            return FakeResp(429, headers={"retry-after": "1"})

    monkeypatch.setattr(direct.httpx, "Client", Always429Client)
    with pytest.raises(ValueError, match="rate-limiting"):
        direct._post("query{}", {})


def test_delete_arr_and_qb_torrents_sweeps_orphaned_sonarr_category_safely(db, monkeypatch):
    from omakase.plus import connections

    hashes_deleted: list[tuple[list[str], set[str], bool]] = []
    fake_rows = [
        {"hash": "a" * 40, "name": "Ray Donovan S06E08 1080p WEB", "category": "sonarr"},
        {"hash": "b" * 40, "name": "Ray Donovan S06E09 1080p AMZN", "category": "sonarr"},
        {"hash": "c" * 40, "name": "Raymond Travels S01E01 1080p", "category": "sonarr"},
        {"hash": "d" * 40, "name": "Ray Donovan S06E01 Backup", "category": "personal-other"},
    ]

    class FakeQB:
        category = "omakase-plus"

        async def list_category_rows(self, categories):
            allowed = {c.lower() for c in categories}
            return [r for r in fake_rows if r["category"].lower() in allowed]

        async def delete_category_items(self, hashes, *, allowed_categories, delete_files=True):
            allowed = {c.lower() for c in allowed_categories}
            kept = [
                h
                for h in hashes
                if any(r["hash"] == h and r["category"].lower() in allowed for r in fake_rows)
            ]
            hashes_deleted.append((sorted(kept), allowed, delete_files))
            return len(kept)

        async def close(self):
            return None

    monkeypatch.setattr(
        connections,
        "qbittorrent_provider_for_user",
        lambda _db, _uid, **_kwargs: FakeQB(),
    )
    removed = asyncio.run(
        for_you.delete_arr_and_qb_torrents(
            db, 1, kind="tv", title="Ray Donovan", tmdb_id=456, sonarr=None
        )
    )
    assert removed == 2
    assert len(hashes_deleted) == 1
    assert hashes_deleted[0][0] == ["a" * 40, "b" * 40]
    assert hashes_deleted[0][2] is True


def test_personal_anime_enrollment_registers_legacy_language_monitor(db, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from omakase.plus import media_sync as sync
    from omakase.plus import routes
    from omakase.plus.acquisition_policy import AcquisitionPolicy
    from omakase.plus.language_policy import DomainLanguagePolicies
    from omakase.plus.media_types import MediaSyncResult

    target_one = SimpleNamespace(
        anilist_id=195571,
        title="The Vermilion Mask",
        search_titles=("The Vermilion Mask", "Shuiro no Kamen"),
        genres=("Action",),
        format="TV",
        status="RELEASING",
        season_number=1,
        episodes=12,
        aired_episodes=8,
        next_airing_at=None,
    )
    target_two = SimpleNamespace(
        anilist_id=204999,
        title="Black Clover Season 2",
        search_titles=("Black Clover Season 2",),
        genres=("Fantasy",),
        format="TV",
        status="NOT_YET_RELEASED",
        season_number=2,
        episodes=None,
        aired_episodes=0,
        next_airing_at=None,
    )

    user = SimpleNamespace(id=1)
    mid_one = routes._enroll_media_target(db, user, target_one)
    for_you._enroll_anime(db, 1, target_two)
    mid_two = db.execute(
        "SELECT id FROM media_monitors WHERE user_id = 1 AND anilist_id = ?",
        (target_two.anilist_id,),
    ).fetchone()["id"]

    rows = {
        r[0]
        for r in db.execute(
            "SELECT monitor_id FROM legacy_language_monitors WHERE monitor_id IN (?, ?)",
            (mid_one, mid_two),
        ).fetchall()
    }
    assert rows == {mid_one, mid_two}

    policy = AcquisitionPolicy(languages=DomainLanguagePolicies.new_defaults())
    monkeypatch.setattr(sync, "load_user_acquisition_policy", lambda *_args: policy)
    monkeypatch.setattr(sync, "_refresh_existing_assets", AsyncMock())
    monkeypatch.setattr(sync, "configured_catalogs", lambda *_args: SimpleNamespace(sources=()))
    monkeypatch.setattr(sync, "capabilities", lambda *_args: SimpleNamespace(kind="realdebrid"))
    monkeypatch.setattr(sync, "search_alias_windows", AsyncMock(return_value=()))
    monkeypatch.setattr(sync, "list_items", AsyncMock(return_value=()))
    worker = AsyncMock(
        return_value=MediaSyncResult(
            mid_one, 0, "waiting_for_airing", frozenset(), frozenset(), (), "queued"
        )
    )
    monkeypatch.setattr(sync, "_reconcile_candidates_active", worker)

    result = asyncio.run(
        sync.reconcile_monitor(
            db, monitor_id=mid_one, rd=SimpleNamespace(), now="2026-12-05T06:00:00Z"
        )
    )
    assert result.outcome != "language_request_required"


def test_qbittorrent_delete_category_items_matches_lowercase_hashes_and_aliases():
    import json

    import httpx

    from omakase.plus import request_status
    from omakase.plus.providers.qbittorrent import QBittorrentProvider

    deleted_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/auth/login":
            return httpx.Response(200, text="Ok.")
        if request.url.path == "/api/v2/torrents/info":
            return httpx.Response(
                200,
                json=[
                    {
                        "hash": "a" * 40,
                        "name": "Ray Donovan S06E08 1080p WEB",
                        "category": "sonarr",
                        "save_path": "/downloads/tv",
                        "state": "stalledDL",
                    },
                    {
                        "hash": "b" * 40,
                        "name": "Other Category Item",
                        "category": "personal",
                        "save_path": "/downloads/other",
                        "state": "stalledDL",
                    },
                ],
            )
        if request.url.path == "/api/v2/torrents/delete":
            deleted_calls.append(request.content.decode("utf-8"))
            return httpx.Response(200, text="")
        raise AssertionError(f"Unexpected path: {request.url.path}")

    async def exercise():
        qb = QBittorrentProvider(
            "http://127.0.0.1:8080",
            "admin",
            "secret",
            allow_delete=True,
            transport=httpx.MockTransport(handler),
        )
        try:
            return await qb.delete_category_items(
                {"a" * 40, "b" * 40}, allowed_categories={"sonarr"}, delete_files=True
            )
        finally:
            await qb.close()

    removed = asyncio.run(exercise())
    assert removed == 1
    assert len(deleted_calls) == 1
    assert ("a" * 40) in deleted_calls[0]
    assert ("b" * 40) not in deleted_calls[0]

    model = request_status.build_anime(
        anilist_id=195571,
        title="The Vermilion Mask",
        created_at="2026-12-05T05:00:00Z",
        monitor={
            "id": 7737,
            "season_number": 1,
            "format": "TV",
            "release_status": "RELEASING",
            "aired_episodes": 8,
            "expected_episodes": 12,
            "next_airing_at": None,
            "last_checked_at": "2026-12-05T06:00:00Z",
            "last_success_at": "2026-12-05T06:00:00Z",
            "updated_at": "2026-12-05T06:00:00Z",
            "active": 1,
            "last_result": "Searching",
            "search_titles_json": json.dumps(["The Vermilion Mask", "Shuiro no Kamen"]),
        },
        playable=False,
    )
    assert model["search_titles"] == ["The Vermilion Mask", "Shuiro no Kamen"]
