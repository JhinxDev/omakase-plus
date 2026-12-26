"""Who may create an account.

Public BYOK/Lite deployments keep the historical contract (signup only when
``OMAKASE_PLUS_INVITE`` is set). Private Plus deployments keep the documented
first-run bootstrap, then require the operator to set ``OMAKASE_PLUS_INVITE``
instead of accepting registrations from anyone who can reach the origin.
Whenever an account needs that invitation, the person has to type the code.
"""

from __future__ import annotations

import pytest

from omakase.plus import routes
from omakase.plus.auth import hash_password
from omakase.plus.deps import get_db
from tests.plus.test_auth import client as client


def _signup(http_client, email: str, code: str | None = None, **extra):
    data = {"email": email, "password": "secret123", "confirm_password": "secret123", **extra}
    if code is not None:
        data["invite_code"] = code
    return http_client.post("/plus/signup", data=data, follow_redirects=False)


def _emails(http_client) -> list[str]:
    db = http_client.app.dependency_overrides[get_db]()
    try:
        return [row[0] for row in db.execute("SELECT email FROM users ORDER BY id")]
    finally:
        db.close()


def test_private_mode_allows_first_run_bootstrap(client, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.delenv("OMAKASE_PLUS_INVITE", raising=False)

    page = client.get("/plus/signup", follow_redirects=False)
    assert page.status_code == 200
    assert 'name="invite_code"' not in page.text

    created = _signup(client, "first-owner@example.com")
    assert created.status_code == 302
    assert created.headers["location"] == "/plus/onboarding"


def test_private_mode_closes_self_registration_after_first_account(client, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.delenv("OMAKASE_PLUS_INVITE", raising=False)
    assert _signup(client, "owner@example.com").status_code == 302

    page = client.get("/plus/signup", follow_redirects=False)
    assert page.status_code == 302
    assert page.headers["location"] == "/plus/login"

    stranger = _signup(client, "stranger@example.com")
    assert stranger.status_code == 302
    assert stranger.headers["location"] == "/plus/login"


def test_first_account_of_a_private_install_needs_no_code(client, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_INVITE", "launch-invite")

    page = client.get("/plus/signup")
    assert 'name="invite_code"' not in page.text

    first = _signup(client, "owner@example.com")
    assert first.status_code == 302
    assert first.headers["location"] == "/plus/onboarding"


@pytest.mark.parametrize(
    "code,message",
    [
        (None, "Enter your invitation code."),
        ("", "Enter your invitation code."),
        ("launch-invit", "That invitation code is not right."),
        ("LAUNCH-INVITE", "That invitation code is not right."),
        ("launch-invite-2", "That invitation code is not right."),
        ("läunch-invite", "That invitation code is not right."),
    ],
)
def test_later_account_needs_the_exact_code(client, monkeypatch, code, message):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_INVITE", "launch-invite")
    assert _signup(client, "owner@example.com").status_code == 302
    client.cookies.clear()

    refused = _signup(client, "stranger@example.com", code)

    assert refused.status_code == 200
    assert message in refused.text
    assert "omakase_session" not in refused.cookies
    assert _emails(client) == ["owner@example.com"]


def test_the_right_code_creates_the_account(client, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_INVITE", "launch-invite")
    assert _signup(client, "owner@example.com").status_code == 302

    invited = _signup(client, "invited@example.com", "launch-invite")

    assert invited.status_code == 302
    assert invited.headers["location"] == "/plus/onboarding"
    assert _emails(client) == ["owner@example.com", "invited@example.com"]


def test_public_mode_needs_the_code_even_for_its_first_account(client, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "false")
    monkeypatch.setenv("OMAKASE_PLUS_INVITE", "launch-invite")

    assert 'name="invite_code"' in client.get("/plus/signup").text
    assert _signup(client, "stranger@example.com").status_code == 200
    assert _emails(client) == []
    assert _signup(client, "invited@example.com", "launch-invite").status_code == 302


def test_link_fills_the_code_in_but_never_replaces_checking_it(client, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "false")
    monkeypatch.setenv("OMAKASE_PLUS_INVITE", "launch-invite")

    page = client.get("/plus/signup?invite=launch-invite")
    assert 'name="invite_code" value="launch-invite"' in page.text

    # Only the submitted field counts: the address of the form post is ignored.
    refused = client.post(
        "/plus/signup?invite=launch-invite",
        data={
            "email": "stranger@example.com",
            "password": "secret123",
            "confirm_password": "secret123",
        },
        follow_redirects=False,
    )
    assert refused.status_code == 200
    assert _emails(client) == []


def test_without_the_code_an_existing_email_is_not_revealed(client, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_INVITE", "launch-invite")
    assert _signup(client, "owner@example.com").status_code == 302

    refused = _signup(client, "owner@example.com", "guess")

    assert "That invitation code is not right." in refused.text
    assert "already registered" not in refused.text


def test_guessing_the_code_is_rate_limited(client, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "false")
    monkeypatch.setenv("OMAKASE_PLUS_INVITE", "launch-invite")
    for attempt in range(5):
        assert _signup(client, "guess@example.com", f"guess-{attempt}").status_code == 200

    limited = _signup(client, "guess@example.com", "launch-invite")

    assert limited.status_code == 429
    assert "Too many sign-up attempts" in limited.text
    assert _emails(client) == []


def test_two_first_sign_ups_at_once_leave_one_account_without_a_code(client, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_INVITE", "launch-invite")

    def hash_while_the_owner_signs_up(plain):
        db = client.app.dependency_overrides[get_db]()
        db.execute("INSERT INTO users(email,password_hash) VALUES('owner@example.com','x')")
        db.commit()
        db.close()
        return hash_password(plain)

    monkeypatch.setattr(routes, "hash_password", hash_while_the_owner_signs_up)

    assert _signup(client, "stranger@example.com").status_code == 200
    assert _emails(client) == ["owner@example.com"]


def test_public_mode_registration_gate_is_unchanged(client, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "false")
    monkeypatch.delenv("OMAKASE_PLUS_INVITE", raising=False)

    page = client.get("/plus/signup", follow_redirects=False)
    assert page.status_code == 302
    assert page.headers["location"] == "/plus/login"
    rejected = _signup(client, "nobody@example.com")
    assert rejected.status_code == 302
    assert rejected.headers["location"] == "/plus/login"
