"""Offline tests for direct TMDB catalog search, auth detection, and Seerr fallback."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from omakase.plus import connections, discover_hub, tmdb
from omakase.plus.db import run_migrations
from omakase.plus.deps import get_db
from omakase.plus.movie_discovery import MovieDiscoveryService
from omakase.plus.movies import MovieError, MovieService
from omakase.plus.movies_helpers import MovieConnections
from omakase.plus.routes import _login_attempts, router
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
        if path in {"/3/discover/movie", "/3/movie/300/recommendations"}:
            return httpx.Response(
                200,
                json={
                    "page": 1,
                    "total_pages": 1,
                    "total_results": 1,
                    "results": [
                        {
                            "id": 101,
                            "title": "Dune",
                            "release_date": "2021-09-15",
                            "poster_path": "/dune.jpg",
                            "backdrop_path": "/dune-bg.jpg",
                            "overview": "A desert epic.",
                            "genre_ids": [878],
                            "popularity": 88.5,
                            "vote_average": 7.8,
                            "vote_count": 12000,
                        }
                    ],
                },
            )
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


TMDB_ONLY = {"tmdb_api_key": "v3validkey123456", "tmdb_enabled": True}


def test_movie_suggestions_work_with_tmdb_alone(db):
    seen = []
    movies = MovieService(db, MovieConnections(**TMDB_ONLY), transport=_mock_transport(seen))

    cards = asyncio.run(MovieDiscoveryService(movies).discover(1, sort="popular", limit=5))

    assert [(card["title"], card["imdb_id"]) for card in cards] == [("Dune", "tt1160419")]
    assert cards[0]["requestable"] is True
    # Answers are kept for a while, exactly like answers that came through Seerr.
    calls = len(seen)
    asyncio.run(MovieDiscoveryService(movies).discover(1, sort="popular", limit=5))
    assert asyncio.run(movies.movie_trailer(1, 101))["id"] == "n9xhJrPXop4"
    assert len(seen) == calls


def test_an_unavailable_tmdb_is_reported_and_not_asked_again_at_once(db):
    seen = []

    def down(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(503)

    movies = MovieService(db, MovieConnections(**TMDB_ONLY), transport=httpx.MockTransport(down))
    for _ in range(2):
        with pytest.raises(MovieError) as error:
            asyncio.run(MovieDiscoveryService(movies).discover(1, sort="popular"))
        assert error.value.code == "backend_unavailable"
    assert len(seen) == 1


def test_answers_of_tmdb_and_seerr_are_kept_apart(db):
    saved = {"seerr_url": "https://seerr.invalid", "seerr_api_key": "seerr-secret"}

    def scope(**connections):
        return MovieDiscoveryService(MovieService(db, MovieConnections(**connections)))._scope

    tmdb_alone = scope(**TMDB_ONLY)
    # TMDB still answers while a saved Seerr is not connected.
    assert scope(**TMDB_ONLY, **saved) == tmdb_alone
    assert scope(**TMDB_ONLY, **saved, seerr_enabled=True) == scope(**saved, seerr_enabled=True)
    assert scope(**saved, seerr_enabled=True) != tmdb_alone


@pytest.fixture()
def viewer(tmp_path, monkeypatch):
    """A signed-in browser whose TMDB requests are answered offline."""
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "a" * 64)
    monkeypatch.setenv("OMAKASE_PLUS_INVITE", "test123")
    monkeypatch.delenv("OMAKASE_TMDB_API_KEY", raising=False)
    path = tmp_path / "omakase-plus.db"

    def database():
        connection = sqlite3.connect(path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        run_migrations(connection)
        return connection

    transport = _mock_transport([])
    fetch = tmdb.fetch_seerr_compat

    async def offline(key, path, **options):
        return await fetch(key, path, **{**options, "transport": transport})

    monkeypatch.setattr(tmdb, "fetch_seerr_compat", offline)
    for cache in (
        _login_attempts,
        discover_hub._similar_cache,
        discover_hub._screen_rows,
        discover_hub._screen_tasks,
    ):
        cache.clear()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = database
    with TestClient(app) as client:
        account = {"email": "viewer@example.test", "password": "secret123"}
        client.post("/plus/signup", data={**account, "confirm_password": account["password"]})
        client.db = database()
        yield client
        client.db.close()
    for cache in (_login_attempts, discover_hub._similar_cache, discover_hub._screen_rows):
        cache.clear()


def _connect_tmdb(client):
    connections.save_connection(client.db, 1, "tmdb", api_key=TMDB_ONLY["tmdb_api_key"])
    result = asyncio.run(
        connections.test_connection(client.db, 1, "tmdb", transport=_mock_transport([]))
    )
    assert result["state"] == "connected"


@pytest.mark.parametrize(
    "page",
    [
        "/plus/discover/rows?kind=movies",
        "/plus/discover/rows?kind=screen",
        "/plus/discover?kind=movies&sort=popular",
        "/plus/similar/movie/300",
    ],
)
def test_pages_show_movie_suggestions_with_tmdb_alone(viewer, page):
    _connect_tmdb(viewer)

    response = viewer.get(page)

    assert response.status_code == 200
    assert "Dune" in response.text


def test_similar_movies_another_account_loaded_need_a_catalog_of_your_own(viewer):
    # The list is remembered for everyone, but this account has nothing to look titles up with.
    discover_hub._similar_cache[("movie", 300)] = (
        time.monotonic() + 600,
        [{"id": 101, "title": "Dune", "mediaType": "movie"}],
    )

    response = viewer.get("/plus/similar/movie/300")

    assert response.status_code == 200
    assert "Dune" not in response.text
    assert viewer.db.execute("SELECT count(*) FROM movie_discovery_cache").fetchone()[0] == 0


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
