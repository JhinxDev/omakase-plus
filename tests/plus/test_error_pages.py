"""A person who makes a mistake sees the error page; a program keeps its JSON."""

from __future__ import annotations

import importlib
import sqlite3
import sys
from contextlib import closing

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from omakase.plus import routes
from omakase.plus.db import run_migrations
from omakase.plus.error_pages import install_error_pages

# What a browser sends when a person follows a link or submits a form.
BROWSER = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
# What fetch() sends when a script does not ask for anything else.
SCRIPT = {"Accept": "*/*"}


@pytest.fixture
def app(monkeypatch, tmp_path):
    with closing(sqlite3.connect(tmp_path / "omakase-plus.db")) as db:
        run_migrations(db)
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OMAKASE_PLUS_INVITE", raising=False)
    monkeypatch.delenv("OMAKASE_ALLOWED_HOSTS", raising=False)
    sys.modules.pop("omakase.web.server", None)
    return importlib.import_module("omakase.web.server").app


@pytest.fixture
def signed_in(app):
    with TestClient(app, follow_redirects=False) as client:
        account = {"email": "owner@example.test", "password": "synthetic-password"}
        account["confirm_password"] = account["password"]
        assert client.post("/plus/signup", data=account).status_code == 302
        yield client


def _is_error_page(response, status: int) -> bool:
    return (
        response.status_code == status
        and response.headers["content-type"].startswith("text/html")
        and 'class="door"' in response.text
    )


def test_a_stale_form_shows_a_page_and_a_script_gets_json(signed_in):
    form = {"csrf_token": "0" * 64}

    page = signed_in.post("/plus/logout", data=form, headers=BROWSER)
    assert _is_error_page(page, 403)
    assert "Go back, reload the page and try again." in page.text
    assert "Invalid CSRF token" not in page.text

    answer = signed_in.post("/plus/logout", data=form, headers=SCRIPT)
    assert answer.status_code == 403
    assert answer.json() == {"detail": "Invalid CSRF token"}


def test_a_form_with_a_missing_field_shows_a_page(app):
    client = TestClient(app)

    page = client.post("/plus/login", data={"email": "someone@example.test"}, headers=BROWSER)
    assert _is_error_page(page, 422)
    assert "Check what you entered" in page.text

    answer = client.post("/plus/login", data={"email": "someone@example.test"}, headers=SCRIPT)
    assert answer.status_code == 422
    assert answer.json()["detail"][0]["loc"] == ["body", "password"]


def test_an_expired_sign_in_offers_to_sign_in_again(app):
    client = TestClient(app)
    client.cookies.set("omakase_session", "f" * 64)

    page = client.post("/plus/logout", headers=BROWSER)

    assert _is_error_page(page, 401)
    assert 'href="/plus/login">Sign in' in page.text


def test_signing_in_is_still_a_redirect(app):
    response = TestClient(app, follow_redirects=False).get("/plus/home", headers=BROWSER)

    assert response.status_code == 302
    assert response.headers["location"] == "/plus/login"


def test_api_addresses_and_native_apps_keep_json(app):
    client = TestClient(app)

    for headers in (BROWSER, SCRIPT, {"Accept": "application/json"}):
        response = client.post("/plus/api/feedback", json={}, headers=headers)
        assert response.status_code == 401
        assert response.json() == {"detail": "Authentication required"}


def test_a_too_large_form_shows_a_page(app):
    client = TestClient(app)

    page = client.post("/plus/login", content=b"x" * (2 * 1024 * 1024), headers=BROWSER)

    assert _is_error_page(page, 413)
    assert "That request is too large." in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]


def test_a_crash_shows_a_page_without_its_reason(app, monkeypatch):
    def broken(db=None):
        raise RuntimeError("synthetic private reason")

    monkeypatch.setattr(routes, "_signup_allowed", broken)
    client = TestClient(app, raise_server_exceptions=False)

    page = client.get("/plus/signup", headers=BROWSER)
    assert _is_error_page(page, 500)
    assert "synthetic private reason" not in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "private, no-store"

    answer = client.get("/plus/signup", headers=SCRIPT)
    assert answer.status_code == 500
    assert answer.text == "Internal Server Error"


def test_a_busy_server_does_not_blame_the_master_key():
    app = FastAPI()
    install_error_pages(app)

    @app.get("/plus/busy")
    async def busy():
        raise HTTPException(503, "Sign-in is busy. Try again shortly", headers={"Retry-After": "5"})

    page = TestClient(app).get("/plus/busy", headers=BROWSER)

    assert _is_error_page(page, 503)
    assert "Sign-in is busy. Try again shortly" in page.text
    assert "They need the key that locked them." not in page.text
    assert page.headers["retry-after"] == "5"
