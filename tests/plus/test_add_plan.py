"""Planning a title on the Add page says where it was really saved."""

from __future__ import annotations

import asyncio
import sqlite3
from types import SimpleNamespace
from urllib.parse import unquote

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from omakase.plus import anilist, direct, routes
from omakase.plus import secrets as plus_secrets
from omakase.plus.db import run_migrations
from omakase.plus.deps import get_db
from omakase.plus.media_types import MediaTarget
from omakase.plus.oauth_flows import create_oauth_flow
from omakase.plus.secrets import store_secret

ANIME = 151807


@pytest.fixture()
def viewer(tmp_path, monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "a" * 64)
    monkeypatch.setenv("OMAKASE_PLUS_INVITE", "test123")
    path = tmp_path / "omakase-plus.db"

    def database():
        connection = sqlite3.connect(path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        run_migrations(connection)
        return connection

    routes._login_attempts.clear()
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[get_db] = database
    with TestClient(app) as client:
        account = {"email": "viewer@example.test", "password": "secret123"}
        client.post(
            "/plus/signup",
            data={**account, "confirm_password": account["password"], "invite_code": "test123"},
        )
        client.db = database()
        yield client
        client.db.close()
    routes._login_attempts.clear()


def _sign_in_to_anilist(viewer, monkeypatch, answer):
    """Save a sign-in and let AniList answer with a list entry, or fail."""
    store_secret(viewer.db, 1, "anilist_oauth_token", "synthetic-token")
    monkeypatch.setattr(anilist, "is_token_valid", lambda token: True)

    def reply(token, anilist_id):
        if isinstance(answer, Exception):
            raise answer
        return {"created": answer == "PLANNING", "entry": {"status": answer}}

    monkeypatch.setattr(routes, "ensure_in_planning", reply)


def _plan(viewer) -> str:
    """Press "Plan for later" and return the notice on the page that follows."""
    page = viewer.get("/plus/library").text
    token = page.split('name="csrf_token" value="', 1)[1].split('"', 1)[0]
    answer = viewer.post(
        "/plus/add/plan",
        data={"anilist_id": ANIME, "title": "Solo Leveling", "csrf_token": token},
        follow_redirects=False,
    )
    return unquote(answer.headers["location"].split("message=", 1)[1])


def _saved(viewer) -> list[str]:
    return [row[0] for row in viewer.db.execute("SELECT status FROM anilist_plannings")]


def test_planning_without_anilist_says_it_is_saved_in_omakase_only(viewer):
    notice = _plan(viewer)

    assert "Saved in Omakase only" in notice and "Connect AniList" in notice
    assert "Added to your AniList plan" not in notice
    assert _saved(viewer) == ["PLANNING"]
    assert _plan(viewer) == notice and _saved(viewer) == ["PLANNING"]


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("offline"),
        httpx.ReadTimeout("slow"),
        anilist.AniListWriteError("AniList refused the planning entry"),
    ],
)
def test_planning_that_anilist_did_not_confirm_says_so(viewer, monkeypatch, failure):
    _sign_in_to_anilist(viewer, monkeypatch, failure)

    notice = _plan(viewer)

    assert "Saved in Omakase" in notice and "AniList did not confirm" in notice
    assert "Added to your AniList plan" not in notice
    assert _saved(viewer) == ["PLANNING"]


@pytest.mark.parametrize("planned_before", [True, False])
def test_planning_with_a_sign_in_that_cannot_be_opened_claims_nothing(
    viewer, monkeypatch, planned_before
):
    _sign_in_to_anilist(viewer, monkeypatch, "PLANNING")
    if planned_before:
        assert _plan(viewer) == "Added to your AniList plan."
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "b" * 64)
    monkeypatch.setattr(plus_secrets, "_KEY", None)

    notice = _plan(viewer)

    assert notice and "your AniList plan" not in notice


def test_planning_that_reached_anilist_says_so(viewer, monkeypatch):
    _sign_in_to_anilist(viewer, monkeypatch, "PLANNING")

    assert _plan(viewer) == "Added to your AniList plan."
    assert _saved(viewer) == ["PLANNING"]


@pytest.mark.parametrize(
    "status,name",
    [("COMPLETED", "Completed"), ("CURRENT", "Watching"), ("REPEATING", "Rewatching")],
)
def test_planning_a_title_with_another_state_on_anilist_names_that_state(
    viewer, monkeypatch, status, name
):
    _sign_in_to_anilist(viewer, monkeypatch, status)

    notice = _plan(viewer)

    assert f"already on your AniList list as {name}" in notice
    assert "Added to your AniList plan" not in notice
    assert _saved(viewer) == [status]
    assert _plan(viewer) == f"Already on your list as {name}."


def _plan_from_for_you(viewer) -> dict:
    """Press the plan button of a suggestion and return the answer that the button shows."""
    return viewer.post(
        "/plus/api/plan", json={"anilist_id": ANIME, "title": "Solo Leveling"}
    ).json()


@pytest.mark.parametrize("press", [_plan, lambda viewer: _plan_from_for_you(viewer)["detail"]])
@pytest.mark.parametrize(
    "status,said",
    [
        ("PLANNING", "This title is in your AniList plan."),
        ("COMPLETED", "already on your AniList list as Completed"),
        (httpx.ConnectError("offline"), "AniList did not confirm"),
    ],
)
def test_planning_again_after_connecting_anilist_catches_up_there(
    viewer, monkeypatch, press, status, said
):
    assert "Saved in Omakase only" in _plan(viewer)
    _sign_in_to_anilist(viewer, monkeypatch, status)

    assert said in press(viewer)

    assert _saved(viewer) == ["COMPLETED" if status == "COMPLETED" else "PLANNING"]


@pytest.mark.parametrize("status,name", [("COMPLETED", "Completed"), ("DROPPED", "Dropped")])
def test_the_plan_button_of_a_suggestion_names_another_state_on_anilist(
    viewer, monkeypatch, status, name
):
    _sign_in_to_anilist(viewer, monkeypatch, status)

    first, second = _plan_from_for_you(viewer), _plan_from_for_you(viewer)

    # The button says "Already saved" for this answer, "Saved to watchlist" for "ok".
    assert first["status"] == second["status"] == "already_planned"
    assert f"already on your AniList list as {name}" in first["detail"]
    assert second["detail"] == f"Already on your list as {name}."
    assert _saved(viewer) == [status]


def test_the_plan_button_of_a_suggestion_still_confirms_a_new_plan(viewer, monkeypatch):
    _sign_in_to_anilist(viewer, monkeypatch, "PLANNING")

    assert _plan_from_for_you(viewer) == {"status": "ok"}
    assert _plan_from_for_you(viewer)["status"] == "already_planned"


def test_requesting_a_title_does_not_need_anilist(viewer, monkeypatch):
    target = MediaTarget(
        anilist_id=ANIME,
        title="Solo Leveling",
        search_titles=("Solo Leveling",),
        format="TV",
        status="FINISHED",
        episodes=12,
        aired_episodes=12,
        season_number=1,
        season="WINTER",
        season_year=2024,
        genres=("Action",),
        next_airing_at=None,
    )

    assert routes._enroll_media_target(viewer.db, SimpleNamespace(id=1), target) > 0
    assert _saved(viewer) == ["PLANNING"]


def _on_the_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def test_no_wait_for_anilist_holds_up_the_server(viewer, monkeypatch):
    """One worker answers everyone, so a slow AniList must be waited for in a thread."""
    _sign_in_to_anilist(viewer, monkeypatch, "PLANNING")
    monkeypatch.setenv("ANILIST_CLIENT_ID", "synthetic-client")
    monkeypatch.setenv("ANILIST_CLIENT_SECRET", "synthetic-secret")
    blocked: dict[str, bool] = {}

    def anilist_answers(name, result):
        def reply(*args, **kwargs):
            blocked[name] = _on_the_event_loop()
            if isinstance(result, Exception):
                raise result
            return result

        return reply

    entry = {"id": 5, "status": "COMPLETED", "entry": {"status": "PLANNING"}, "created": True}
    monkeypatch.setattr(routes, "ensure_in_planning", anilist_answers("plan", entry))
    monkeypatch.setattr(routes, "add_to_planning", anilist_answers("list", entry))
    monkeypatch.setattr(routes, "save_completed_entry", anilist_answers("completed", entry))
    monkeypatch.setattr(routes, "save_media_list_entry", anilist_answers("tracking", entry))
    monkeypatch.setattr(routes, "exchange_code", anilist_answers("sign-in", ValueError("no")))
    monkeypatch.setattr(
        direct, "search_direct_requests", anilist_answers("search", ValueError("no"))
    )
    monkeypatch.setattr(
        direct, "resolve_direct_request", anilist_answers("title", ValueError("no"))
    )
    page = viewer.get("/plus/library").text
    token = page.split('name="csrf_token" value="', 1)[1].split('"', 1)[0]

    viewer.post("/plus/add/preview", data={"query": "Solo", "csrf_token": token})
    viewer.post("/plus/add/acquire", data={"anilist_id": ANIME, "csrf_token": token})
    assert _plan(viewer) == "Added to your AniList plan."
    viewer.post("/plus/api/plan", json={"anilist_id": 1, "title": "Trigun"})
    viewer.post(
        "/plus/api/plan", json={"anilist_id": 5, "title": "Cowboy Bebop", "status": "CURRENT"}
    )
    viewer.post(
        "/plus/api/feedback",
        json={"feedback_type": "already_watched", "title": "Monster", "media_id": 19},
    )
    viewer.post(
        "/plus/api/discover/track",
        json={"kind": "anime", "media_id": 21, "title": "One Piece", "status": "watching"},
    )
    state = create_oauth_flow(viewer.db, user_id=1, provider="anilist", code_verifier="v" * 64)
    viewer.get(f"/plus/integrations/anilist/callback?code=synthetic&state={state}")

    assert blocked == dict.fromkeys(
        ["search", "title", "plan", "list", "completed", "tracking", "sign-in"], False
    )
    assert {row[0] for row in viewer.db.execute("SELECT anilist_id FROM anilist_plannings")} == {
        ANIME,
        1,
        5,
        21,
    }


def test_two_requests_that_waited_together_keep_one_plan(viewer):
    first = routes._save_planning(viewer.db, 1, ANIME, "Solo Leveling", "PLANNING")
    second = routes._save_planning(viewer.db, 1, ANIME, "Solo Leveling", "PLANNING")

    assert first == second and _saved(viewer) == ["PLANNING"]
