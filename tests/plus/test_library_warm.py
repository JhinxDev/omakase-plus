"""Reading the media folder must not stop the server from answering others."""

from __future__ import annotations

import asyncio
import importlib
import sqlite3
import sys
import time
from contextlib import closing

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from omakase.plus import local_library
from omakase.plus.db import run_migrations
from omakase.plus.library_warm import LocalLibraryWarmMiddleware


def _on_the_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


@pytest.fixture
def disk_reads(monkeypatch, tmp_path):
    """A media folder, and whether each read of it happened on the event loop."""
    movie = tmp_path / "library" / "movies" / "Fixture (2000)" / "Fixture (2000).mkv"
    movie.parent.mkdir(parents=True)
    movie.write_bytes(b"synthetic")
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(tmp_path / "library"))
    local_library.invalidate_cache()
    scan = local_library._scan_library
    reads: list[bool] = []

    def recorded():
        if not local_library._INDEX_CACHE["expires"] > time.monotonic():
            reads.append(_on_the_event_loop())
        return scan()

    monkeypatch.setattr(local_library, "_scan_library", recorded)
    yield reads
    local_library.invalidate_cache()


def _pages():
    app = FastAPI()

    @app.get("/plus/library")
    @app.get("/plus/health")
    @app.get("/plus/static/app.js")
    @app.get("/plus/login")
    @app.get("/plus/signup")
    @app.get("/elsewhere")
    async def page():
        return {"files": len(local_library._scan_library())}

    app.add_middleware(LocalLibraryWarmMiddleware)
    return app


def test_the_folder_is_read_in_a_thread_and_the_page_finds_it_ready(disk_reads):
    client = TestClient(_pages())

    assert client.get("/plus/library").json() == {"files": 1}
    assert client.get("/plus/library").json() == {"files": 1}

    assert disk_reads == [False]


@pytest.mark.parametrize(
    "path", ["/plus/health", "/plus/static/app.js", "/plus/login", "/plus/signup", "/elsewhere"]
)
def test_addresses_without_library_pages_are_left_alone(disk_reads, monkeypatch, path):
    looked = []
    monkeypatch.setattr(local_library, "resolve_local_uri", looked.append)

    assert TestClient(_pages()).get(path).status_code == 200
    assert looked == []


def test_a_folder_that_cannot_be_read_does_not_break_the_page(disk_reads, monkeypatch):
    def fails(uri):
        raise PermissionError("synthetic")

    monkeypatch.setattr(local_library, "resolve_local_uri", fails)

    assert TestClient(_pages()).get("/plus/library").status_code == 200


def test_the_served_app_reads_the_folder_off_the_event_loop(disk_reads, monkeypatch, tmp_path):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OMAKASE_ALLOWED_HOSTS", raising=False)
    with closing(sqlite3.connect(tmp_path / "omakase-plus.db")) as db:
        run_migrations(db)
    previous = sys.modules.pop("omakase.web.server", None)
    try:
        app = importlib.import_module("omakase.web.server").app
        TestClient(app).get("/plus/home", follow_redirects=False)
    finally:
        sys.modules.pop("omakase.web.server", None)
        if previous is not None:
            sys.modules["omakase.web.server"] = previous

    assert disk_reads == [False]
