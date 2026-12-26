"""A visitor without an account cannot send huge request bodies.

The size is checked before a route reads anything: first the declared length, then
the bytes as they arrive, because a sender can leave the length out.
"""

from __future__ import annotations

import asyncio
import importlib
import io
import json
import os
import re
import sqlite3
import sys
from contextlib import closing

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.testclient import TestClient
from PIL import Image

from omakase.plus.db import run_migrations
from omakase.web.body_limit import BodyLimitMiddleware

MIB = 1024 * 1024
FORM = "application/x-www-form-urlencoded"


def _load_app(monkeypatch, tmp_path, *, private: bool):
    if private:
        monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    else:
        monkeypatch.delenv("OMAKASE_PLUS_PRIVATE", raising=False)
    monkeypatch.setenv("OMAKASE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OMAKASE_PLUS_INVITE", raising=False)
    monkeypatch.delenv("OMAKASE_ALLOWED_HOSTS", raising=False)
    sys.modules.pop("omakase.web.server", None)
    return importlib.import_module("omakase.web.server").app


@pytest.fixture
def private_app(monkeypatch, tmp_path):
    with closing(sqlite3.connect(tmp_path / "omakase-plus.db")) as db:
        run_migrations(db)
    return _load_app(monkeypatch, tmp_path, private=True)


@pytest.fixture
def public_app(monkeypatch, tmp_path):
    return _load_app(monkeypatch, tmp_path, private=False)


def _send(app, path, chunks, headers=()):
    """Call the app as a server would, one piece at a time, and count what it reads."""
    sent, read = [], 0

    async def receive():
        nonlocal read
        chunk = next(chunks, None)
        if chunk is None:
            return {"type": "http.disconnect"}
        read += len(chunk)
        return {"type": "http.request", "body": chunk, "more_body": True}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"testserver"), *headers],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, body, read


def _endless():
    """Far past every limit here, yet finite: a broken limit fails instead of hanging."""
    for _ in range(4 * MIB // 65536):
        yield b"x" * 65536


@pytest.mark.parametrize(
    "path",
    [
        "/plus/login",
        "/plus/signup",
        "/plus/api/curator-receipts",
        "/plus/api/watch/apple-tv",
        "/plus/api/native-tv-test/v1/pairing",
        "/plus/no-such-page",
        "/no-such-path",
    ],
)
def test_declared_oversize_is_refused_without_reading(private_app, path):
    status, body, read = _send(
        private_app,
        path,
        _endless(),
        headers=[(b"content-length", str(600 * MIB).encode()), (b"content-type", FORM.encode())],
    )

    assert status == 413
    assert json.loads(body) == {"detail": "That request is too large."}
    assert read == 0


@pytest.mark.parametrize(
    "path",
    ["/plus/login", "/plus/signup", "/plus/api/curator-receipts", "/plus/api/watch/apple-tv"],
)
@pytest.mark.parametrize("length", [(), [(b"content-length", b"10")]], ids=["chunked", "lying"])
def test_streamed_bytes_are_counted(private_app, monkeypatch, path, length):
    monkeypatch.setenv("OMAKASE_LIBRARY_MANIFEST_TOKEN", "synthetic-token")
    headers = [
        (b"content-type", FORM.encode()),
        (b"authorization", b"Bearer synthetic-token"),
        *length,
    ]

    status, _, read = _send(private_app, path, _endless(), headers=headers)

    assert status == 413
    assert read <= MIB + 65536


def test_a_bad_declared_length_is_a_bad_request(private_app):
    status, _, read = _send(
        private_app, "/plus/login", _endless(), headers=[(b"content-length", b"-1")]
    )

    assert (status, read) == (400, 0)


def test_profile_picture_larger_than_a_form_still_uploads(private_app):
    with TestClient(private_app) as client:
        owner = {"email": "owner@example.test", "password": "synthetic-password"}
        owner["confirm_password"] = owner["password"]
        assert client.post("/plus/signup", data=owner, follow_redirects=False).status_code == 302
        page = client.get("/plus/settings/profile")
        token = re.search(r'name="csrf_token" value="([0-9a-f]{64})"', page.text).group(1)
        picture = io.BytesIO()
        Image.frombytes("RGB", (700, 700), os.urandom(700 * 700 * 3)).save(picture, "PNG")
        assert len(picture.getvalue()) > MIB

        saved = client.post(
            "/plus/settings/profile",
            data={"csrf_token": token},
            files={"avatar": ("face.png", picture.getvalue(), "image/png")},
            follow_redirects=False,
        )
        assert saved.status_code == 303
        assert "notice=saved" in saved.headers["location"]

        refused = client.post(
            "/plus/settings/profile",
            data={"csrf_token": token},
            files={"avatar": ("face.png", b"x" * (9 * MIB), "image/png")},
        )
        assert refused.status_code == 413
        assert refused.json() == {"detail": "Choose a picture smaller than 8 MiB"}


def test_public_export_upload_keeps_its_larger_limit(public_app):
    client = TestClient(public_app)
    # A nine MiB export is allowed in: the route gets it and asks for the rest.
    accepted = client.post(
        "/api/recommend", json={"source": "myanimelist", "mal_export_b64": "A" * (12 * MIB)}
    )
    assert accepted.status_code != 413

    refused = client.post("/api/recommend", json={"mal_export_b64": "A" * (16 * MIB)})
    assert refused.status_code == 413
    assert "10 MB" in refused.json()["detail"]
    other = client.post("/api/other", content=b"x" * (2 * MIB))
    assert other.status_code == 413


def _small_app(tmp_path) -> FastAPI:
    app = FastAPI()
    app.add_middleware(BodyLimitMiddleware, max_bytes=10)

    @app.post("/echo")
    async def echo(request: Request):
        return {"size": len(await request.body())}

    @app.post("/forgiving")
    async def forgiving(request: Request):
        try:
            await request.json()
        except Exception:
            return {"status": "error"}
        return {"status": "ok"}

    @app.get("/stream")
    async def stream():
        return StreamingResponse(iter([b"one ", b"two ", b"three"]), media_type="text/plain")

    @app.get("/file")
    async def file():
        path = tmp_path / "range.bin"
        path.write_bytes(bytes(range(64)))
        return FileResponse(path)

    return app


def test_exactly_the_limit_passes_and_one_more_byte_does_not(tmp_path):
    client = TestClient(_small_app(tmp_path))

    assert client.post("/echo", content=b"x" * 10).json() == {"size": 10}
    assert client.post("/echo", content=b"x" * 11).status_code == 413


def test_a_route_that_catches_every_error_cannot_hide_the_refusal(tmp_path):
    status, body, _ = _send(_small_app(tmp_path), "/forgiving", _endless())

    assert status == 413
    assert json.loads(body) == {"detail": "That request is too large."}


def test_streaming_and_range_responses_pass_through(tmp_path):
    client = TestClient(_small_app(tmp_path))

    assert client.get("/stream").content == b"one two three"
    partial = client.get("/file", headers={"Range": "bytes=2-5"})
    assert partial.status_code == 206
    assert partial.content == bytes(range(2, 6))
