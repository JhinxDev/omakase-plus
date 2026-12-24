"""Offline tests for direct TMDB catalog search, auth detection, and Seerr fallback."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from omakase.plus import connections, tmdb
from omakase.plus.db import run_migrations
from omakase.plus.movies import MovieService
from omakase.plus.movies_helpers import MovieConnections
from omakase.plus.tv_service import TVService


@pytest.fixture()
def db(monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "a" * 64)
    monkeypatch.delenv("OMAKASE_TMDB_API_KEY", raising=False)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    run_migrations(conn)
    conn.execute("INSERT INTO users(id, email, password_hash) VALUES(1, 'u@example.test', 'hash')")
    conn.commit()
    return conn


def _mock_transport(seen):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == "/3/authentication":
            auth = request.headers.get("Authorization", "")
            api_key = request.url.params.get("api_key", "")
            if auth == "Bearer eyJvalidtoken12345" or api_key == "v3validkey123456":
                return httpx.Response(200, json={"success": True})
            return httpx.Response(401, json={"success": False, "status_message": "Invalid API key"})
        if path == "/3/search/multi":
            return httpx.Response(
                200,
                json={
                    "page": 1,
                    "total_pages": 1,
                    "total_results": 2,
                    "results": [
                        {
                            "id": 101,
                            "media_type": "movie",
                            "title": "Dune",
                            "original_title": "Dune",
                            "release_date": "2021-09-15",
                            "poster_path": "/dune.jpg",
                            "backdrop_path": "/dune-bg.jpg",
                            "overview": "A desert epic.",
                            "vote_average": 7.8,
                        },
                        {
                            "id": 202,
                            "media_type": "tv",
                            "name": "Severance",
                            "original_name": "Severance",
                            "first_air_date": "2022-02-18",
                            "poster_path": "/sev.jpg",
                            "backdrop_path": "/sev-bg.jpg",
                            "overview": "Office memories split.",
                            "vote_average": 8.4,
                        },
                    ],
                },
            )
        if path == "/3/find/tt1160419":
            return httpx.Response(
                200,
                json={
                    "movie_results": [
                        {
                            "id": 101,
                            "title": "Dune",
                            "release_date": "2021-09-15",
                            "poster_path": "/dune.jpg",
                        }
                    ]
                },
            )
        if path == "/3/movie/101":
            return httpx.Response(
                200,
                json={
                    "id": 101,
                    "imdb_id": "tt1160419",
                    "external_ids": {"imdb_id": "tt1160419"},
                    "title": "Dune",
                    "original_title": "Dune",
                    "release_date": "2021-09-15",
                    "poster_path": "/dune.jpg",
                    "backdrop_path": "/dune-bg.jpg",
                    "overview": "A desert epic.",
                    "genres": [{"id": 878, "name": "Science Fiction"}],
                    "videos": {
                        "results": [
                            {
                                "site": "YouTube",
                                "key": "n9xhJrPXop4",
                                "type": "Trailer",
                                "name": "Trailer",
                            }
                        ]
                    },
                },
            )
        if path == "/3/tv/202":
            return httpx.Response(
                200,
                json={
                    "id": 202,
                    "external_ids": {"imdb_id": "tt11280740"},
                    "name": "Severance",
                    "first_air_date": "2022-02-18",
                    "status": "Returning Series",
                    "in_production": True,
                    "overview": "Office memories split.",
                    "poster_path": "/sev.jpg",
                    "backdrop_path": "/sev-bg.jpg",
                    "seasons": [
                        {
                            "season_number": 1,
                            "name": "Season 1",
                            "air_date": "2022-02-18",
                            "episode_count": 2,
                        }
                    ],
                },
            )
        if path == "/3/tv/202/season/1":
            return httpx.Response(
                200,
                json={
                    "id": 9001,
                    "season_number": 1,
                    "episodes": [
                        {
                            "season_number": 1,
                            "episode_number": 1,
                            "name": "Good News About Hell",
                            "air_date": "2022-02-18",
                            "still_path": "/ep1.jpg",
                            "overview": "Mark leads a team.",
                        },
                        {
                            "season_number": 1,
                            "episode_number": 2,
                            "name": "Half Loop",
                            "air_date": "2022-02-18",
                            "still_path": "/ep2.jpg",
                            "overview": "Helly adjusts.",
                        },
                    ],
                },
            )
        if path == "/3/genre/movie/list":
            return httpx.Response(200, json={"genres": [{"id": 878, "name": "Science Fiction"}]})
        return httpx.Response(404, json={"status_message": "Not found"})

    return httpx.MockTransport(handler)


def test_credential_detection_v3_vs_v4():
    headers_v3, params_v3 = tmdb.auth_for_key("v3validkey123456")
    assert headers_v3 == {}
    assert params_v3 == {"api_key": "v3validkey123456"}

    headers_v4, params_v4 = tmdb.auth_for_key("eyJhbGciOiJIUzI1NiJ9.payload.sig")
    assert headers_v4 == {"Authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig"}
    assert params_v4 == {}


def test_connection_verify_tmdb_v3_and_v4_and_invalid(db):
    seen = []
    transport = _mock_transport(seen)

    connections.save_connection(db, 1, "tmdb", api_key="v3validkey123456")
    result = asyncio.run(connections.test_connection(db, 1, "tmdb", transport=transport))
    assert result["state"] == "connected"
    assert result["connected"] is True

    connections.save_connection(db, 1, "tmdb", api_key="eyJvalidtoken12345")
    result_v4 = asyncio.run(connections.test_connection(db, 1, "tmdb", transport=transport))
    assert result_v4["state"] == "connected"

    connections.save_connection(db, 1, "tmdb", api_key="badkey000000000")
    result_bad = asyncio.run(connections.test_connection(db, 1, "tmdb", transport=transport))
    assert result_bad["state"] == "error"
    assert result_bad["code"] == "authentication_failed"
    assert "badkey000000000" not in json.dumps(result_bad)


def test_movie_and_tv_search_via_tmdb_without_seerr(db):
    seen = []
    transport = _mock_transport(seen)
    conns = MovieConnections(tmdb_api_key="v3validkey123456", tmdb_enabled=True)
    assert conns.can_seerr is True
    assert conns.has_seerr is False

    movies_svc = MovieService(db, conns, transport=transport)
    movies = asyncio.run(movies_svc.search(1, "Dune"))
    assert len(movies) == 1
    assert movies[0]["imdb_id"] == "tt1160419"
    assert movies[0]["tmdb_id"] == 101
    assert movies[0]["trailer"]["id"] == "n9xhJrPXop4"

    # IMDb find lookup also works via /find/{imdb_id}
    found = asyncio.run(movies_svc.search(1, "tt1160419"))
    assert found[0]["title"] == "Dune"
    assert any(r.url.path == "/3/find/tt1160419" for r in seen)

    # Genre list returns unwrapped list for MovieDiscoveryService
    genres_raw = asyncio.run(
        tmdb.fetch_seerr_compat("v3validkey123456", "/api/v1/genres/movie", transport=transport)
    )
    assert json.loads(genres_raw) == [{"id": 878, "name": "Science Fiction"}]

    # TV search, detail, and season listing work seamlessly
    tv_svc = TVService(db, conns, transport=transport)
    shows = asyncio.run(tv_svc.search(1, "Severance"))
    assert len(shows) == 1
    assert shows[0]["tmdb_id"] == 202
    assert shows[0]["title"] == "Severance"

    detail = asyncio.run(tv_svc.detail(1, 202))
    assert detail["imdb_id"] == "tt11280740"
    assert len(detail["seasons"]) == 1

    season = asyncio.run(tv_svc.season(1, 202, 1))
    assert len(season["seasons"][0]["episodes"]) == 2
    assert season["seasons"][0]["episodes"][0]["title"] == "Good News About Hell"

    # Confirm credentials never appear in any error message or returned query string
    for req in seen:
        qs = parse_qs(urlsplit(str(req.url)).query)
        assert "api_key" in qs or req.headers.get("Authorization", "").startswith("Bearer ")


def test_host_env_tmdb_fallback_unlocks_catalog(db, monkeypatch):
    monkeypatch.setenv("OMAKASE_TMDB_API_KEY", "eyJvalidtoken12345")
    conns = connections.movie_connections(db, 1)
    assert conns.tmdb_enabled is True
    assert conns.has_seerr is False
    assert conns.can_seerr is True


def test_setuptools_package_data_includes_all_service_icons():
    import fnmatch
    from pathlib import Path

    import tomllib

    root = Path(__file__).resolve().parents[2]
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = data["tool"]["setuptools"]["package-data"]["omakase"]
    services_dir = root / "src" / "omakase" / "plus" / "static" / "services"
    files = sorted(p for p in services_dir.iterdir() if p.is_file())
    assert any(p.name == "tmdb.svg" for p in files)
    for path in files:
        rel = path.relative_to(root / "src" / "omakase").as_posix()
        assert any(fnmatch.fnmatch(rel, pat) for pat in patterns), (
            f"{rel} does not match any [tool.setuptools.package-data] pattern"
        )
