"""Tests for hover-to-delete card controls and anytime deletion preserving history & receipts."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient

from omakase.plus import local_library, package_receipts
from omakase.plus.auth import create_session
from omakase.plus.db import run_migrations
from omakase.plus.deps import get_db
from omakase.plus.movies_routes import create_movies_router
from omakase.plus.tv_routes import create_tv_router
from omakase.plus.web_security import csrf_token


@pytest.fixture
def removal_app(tmp_path, monkeypatch):
    lib = tmp_path / "library"
    receipts_dir = tmp_path / "receipts"
    for sub in ("movies", "tv", "anime", "anime-movies"):
        (lib / sub).mkdir(parents=True)
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib))
    monkeypatch.setenv("OMAKASE_RECEIPTS_ROOT", str(receipts_dir))
    local_library.invalidate_cache()

    conn = sqlite3.connect(tmp_path / "hover_delete.db", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    run_migrations(conn)
    conn.execute("INSERT INTO users(id, email, password_hash) VALUES (1, 'o@e.invalid', 'x')")
    conn.execute(
        "INSERT INTO movie_catalog(user_id, imdb_id, tmdb_id, title, year, updated_at) VALUES (1, 'tt1111111', 111, 'Unwatched Film', 2024, '2026-12-03T00:00:00Z')"
    )
    conn.execute(
        """INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at)
           VALUES (1, 222, '{"title":"Watching Show","tmdb_id":222,"year":2024,"in_collection":true,"seasons":[{"season_number":1,"episode_count":1,"released":true}]}', '2026-12-03T00:00:00Z')"""
    )
    conn.execute(
        "INSERT INTO tv_history(user_id, tmdb_id, status, rating, status_source, rating_source, updated_at) VALUES (1, 222, 'watching', NULL, 'manual', 'none', '2026-12-03T00:00:00Z')"
    )
    conn.commit()

    app = FastAPI()
    templates_dir = Path(package_receipts.__file__).parent / "templates"
    templates = Jinja2Templates(directory=str(templates_dir))
    templates.env.globals["asset_version"] = "test"
    templates.env.globals["native_tv_test_enabled"] = False
    templates.env.globals["native_tv_library_enabled"] = False
    templates.env.globals["movies_enabled"] = True
    app.include_router(create_movies_router(templates), prefix="/plus")
    app.include_router(create_tv_router(templates), prefix="/plus")
    app.dependency_overrides[get_db] = lambda: conn

    session = create_session(conn, 1)
    csrf = csrf_token(
        Request({"type": "http", "headers": [(b"cookie", f"omakase_session={session}".encode())]})
    )
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as client:
        client.cookies.set("omakase_session", session, domain="testserver.local", path="/plus")
        yield client, conn, lib, csrf
    conn.close()
    local_library.invalidate_cache()


def test_hover_delete_available_and_works_for_unwatched_movie_and_watching_tv(removal_app):
    client, db, lib, csrf = removal_app
    movie_file = lib / "movies" / "Unwatched Film (2024) {imdb-tt1111111}" / "film.mkv"
    movie_file.parent.mkdir(parents=True)
    movie_file.write_bytes(b"movie-bytes")

    tv_file = lib / "tv" / "Watching Show (2024) {tmdb-222}" / "Season 01" / "S01E01.mkv"
    tv_file.parent.mkdir(parents=True)
    tv_file.write_bytes(b"tv-bytes")
    local_library.invalidate_cache()

    # Hover quick-delete links render on /plus/movies and /plus/tv cards even before completion.
    movies_html = client.get("/plus/movies").text
    assert "/plus/movies/tt1111111/remove" in movies_html
    assert "card-quick-delete" in movies_html
    # Detail pages place Delete copy in the top utility bar rather than inside hero actions or Watch progress rows.
    movie_detail_html = client.get("/plus/movies/tt1111111").text
    assert "On local storage" in movie_detail_html
    assert 'class="detail-top-bar"' in movie_detail_html
    assert 'class="detail-delete-action" href="/plus/movies/tt1111111/remove"' in movie_detail_html
    movie_actions_chunk = movie_detail_html.split("data-request-play-slot>", 1)[1].split(
        "</div>", 1
    )[0]
    assert "/plus/movies/tt1111111/remove" not in movie_actions_chunk

    tv_html = client.get("/plus/tv").text
    assert "/plus/tv/222/remove" in tv_html
    assert "card-quick-delete" in tv_html
    assert "On local storage" in tv_html
    tv_detail_html = client.get("/plus/tv/222").text
    assert "on storage" in tv_detail_html
    assert 'class="detail-top-bar"' in tv_detail_html
    assert 'class="detail-delete-action" href="/plus/tv/222/remove"' in tv_detail_html
    assert 'class="movie-after-watch"' not in tv_detail_html

    # Delete unwatched movie -> unlinks file, creates deleted Package Receipt.
    resp = client.post(
        "/plus/movies/tt1111111/remove",
        data={"csrf_token": csrf, "decision": "delete"},
    )
    assert resp.status_code == 303
    assert not movie_file.exists()
    movie_receipt = package_receipts.list_receipts(db, 1, domain="movie", status="deleted")
    assert len(movie_receipt) == 1
    assert movie_receipt[0]["file_count"] == 1

    # Delete watching TV show -> unlinks file, preserves 'watching' status, creates deleted Package Receipt.
    resp_tv = client.post(
        "/plus/tv/222/remove",
        data={"csrf_token": csrf, "decision": "delete"},
    )
    assert resp_tv.status_code == 303
    assert not tv_file.exists()
    row = db.execute("SELECT status FROM tv_history WHERE user_id=1 AND tmdb_id=222").fetchone()
    assert row["status"] == "watching"
    tv_receipt = package_receipts.list_receipts(db, 1, domain="tv", status="deleted")
    assert len(tv_receipt) == 1
    assert tv_receipt[0]["file_count"] == 1
