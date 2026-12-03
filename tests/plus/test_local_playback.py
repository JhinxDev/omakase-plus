"""Tests for Plex-free local storage discovery, safe URIs, range reads, and playback routing."""

from __future__ import annotations

import asyncio
import sqlite3

import pytest

from omakase.plus import local_library, native_hls
from omakase.plus.db import run_migrations
from omakase.plus.providers import playback as playback_providers
from omakase.plus.web_playback_catalog import personal_scope


@pytest.fixture
def local_env(tmp_path, monkeypatch):
    lib = tmp_path / "library"
    for cat in ("movies", "tv", "anime", "anime-movies"):
        (lib / cat).mkdir(parents=True)
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib))
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    local_library.invalidate_cache()
    conn = sqlite3.connect(tmp_path / "local.db", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    run_migrations(conn)
    conn.execute(
        "INSERT INTO users(id, email, password_hash) VALUES (1, 'local@example.invalid', 'x')"
    )
    conn.commit()
    yield conn, lib
    conn.close()
    local_library.invalidate_cache()


def test_local_library_matches_movies_tv_and_anime_and_rejects_escape(local_env, tmp_path):
    db, lib = local_env
    outside = tmp_path / "secret.mkv"
    outside.write_bytes(b"secret")

    movie_file = lib / "movies" / "Caveat (2021) {imdb-tt7917178}" / "Caveat (2021).mkv"
    movie_file.parent.mkdir(parents=True)
    movie_file.write_bytes(b"M" * 4096)

    tv_file = lib / "tv" / "The Office (2005) {tmdb-2316}" / "Season 01" / "The Office S01E02.mkv"
    tv_file.parent.mkdir(parents=True)
    tv_file.write_bytes(b"T" * 4096)

    anime_file = lib / "anime" / "Frieren {anilist-154587}" / "Season 01" / "Frieren - 01.mkv"
    anime_file.parent.mkdir(parents=True)
    anime_file.write_bytes(b"A" * 4096)

    db.execute(
        "INSERT INTO movie_catalog(user_id, imdb_id, tmdb_id, title, year, updated_at) VALUES (1, 'tt7917178', 759507, 'Caveat', 2021, '2026-12-03T00:00:00Z')"
    )
    db.execute(
        """INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at)
           VALUES (1, 2316, '{"title":"The Office","year":2005,"in_collection":true}', '2026-12-03T00:00:00Z')"""
    )
    db.execute(
        """INSERT INTO media_monitors(id, user_id, anilist_id, title, season_number, format, next_check_at)
           VALUES (10, 1, 154587, 'Frieren', 1, 'TV', '2026-12-03T00:00:00Z')"""
    )
    db.commit()

    assert local_library.safe_local_media_path(outside) is None
    assert local_library.resolve_local_uri("local://v1/" + "0" * 64) is None
    assert local_library.local_movie_ids(db, 1) == {"tt7917178"}
    assert local_library.local_tv_ids(db, 1) == {2316}
    assert local_library.local_tv_episode_ids(db, 1, 2316) == {(1, 2)}
    assert 1 in local_library.local_anime_episodes(db, 1, 10)

    scope = personal_scope(db, 1)
    src, matched = local_library.resolve_local_title(db, scope, "movie", "tt7917178", 0, 0)
    assert src.account == local_library.LOCAL_ACCOUNT
    assert matched.path == movie_file.resolve()
    assert local_library.resolve_local_uri(src.direct) == movie_file.resolve()

    # Range reads over _LocalRangeClient work identically to remote HTTP 206 ranges.
    async def check_range():
        async with native_hls._LocalRangeClient(matched.path) as client:
            head = await client.head(src.direct)
            assert head.status_code == 200
            assert head.headers["content-length"] == "4096"
            chunk = await native_hls._range(client, src.direct, 10, 25)
            assert chunk == b"M" * 16

    asyncio.run(check_range())


def test_local_playback_links_via_library_root_without_plex(local_env):
    db, _ = local_env
    assert playback_providers.local_linked(db, 1) is True
    selection = playback_providers.select(db, 1)
    assert selection.id == "local"
    assert selection.local_route is True
    assert selection.direct_playback_route is True
    assert selection.publication_route is False


def test_open_local_serves_direct_mkv_with_byte_range_and_rejects_text(tmp_path):
    from starlette.requests import Request

    from omakase.plus.web_playback_delivery import DeliveryError, open_local

    mkv = tmp_path / "Episode S01E01.MKV"
    mkv.write_bytes(b"V" * 4096)
    txt = tmp_path / "notes.txt"
    txt.write_text("nope", encoding="utf-8")

    req_mkv = Request({"type": "http", "method": "GET", "headers": [(b"range", b"bytes=0-1023")]})
    resp = asyncio.run(open_local(mkv, req_mkv, authorize=lambda: None, etag_seed="local"))
    assert resp.status_code == 206
    assert resp.headers["content-type"] == "video/x-matroska"
    assert resp.headers["content-range"] == "bytes 0-1023/4096"

    async def collect():
        chunks = []
        async for chunk in resp.body_iterator:
            chunks.append(chunk)
        return b"".join(chunks)

    assert asyncio.run(collect()) == b"V" * 1024

    req_txt = Request({"type": "http", "method": "GET", "headers": []})
    with pytest.raises(DeliveryError):
        asyncio.run(open_local(txt, req_txt, authorize=lambda: None, etag_seed="local"))


def test_local_library_o1_uri_cache_and_ttl(local_env):
    _, lib = local_env
    movie_file = lib / "movies" / "Caveat (2021) {imdb-tt7917178}" / "Caveat (2021).mkv"
    movie_file.parent.mkdir(parents=True)
    movie_file.write_bytes(b"M" * 4096)

    assert local_library._SCAN_TTL == 30.0
    entries = local_library._scan_library()
    assert len(entries) == 1
    uri = entries[0].uri
    by_uri = local_library._INDEX_CACHE["by_uri"]
    assert isinstance(by_uri, dict)
    assert by_uri[uri] == entries[0]
    assert local_library.resolve_local_uri(uri) == movie_file.resolve()


def test_open_local_streams_1mib_chunks_and_rechecks_every_4s(tmp_path, monkeypatch):
    from starlette.requests import Request

    from omakase.plus import web_playback_delivery

    size = 1048576 + 512 * 1024
    mkv = tmp_path / "Large S01E01.mkv"
    mkv.write_bytes(b"Z" * size)

    auth_calls = 0
    times = iter([10.0, 10.5, 14.1])

    def authorize():
        nonlocal auth_calls
        auth_calls += 1

    monkeypatch.setattr(web_playback_delivery.time, "monotonic", lambda: next(times, 14.1))

    req = Request({"type": "http", "method": "GET", "headers": []})
    resp = asyncio.run(
        web_playback_delivery.open_local(mkv, req, authorize=authorize, etag_seed="local")
    )

    async def collect():
        return [chunk async for chunk in resp.body_iterator]

    chunks = asyncio.run(collect())
    assert [len(c) for c in chunks] == [1048576, 512 * 1024]
    # 1 initial authorize before opening + 1 at t=10.0 (>= 4.0 from 0.0); t=10.5 skips recheck.
    assert auth_calls == 2


def test_web_player_js_has_tuned_shaka_buffering_and_auto_preload():
    from pathlib import Path

    js = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "omakase"
        / "plus"
        / "static"
        / "web-player.js"
    ).read_text(encoding="utf-8")
    assert "bufferingGoal: 30" in js
    assert "rebufferingGoal: 0.5" in js
    assert "bufferBehind: 25" in js
    assert "video.preload = 'auto';" in js
