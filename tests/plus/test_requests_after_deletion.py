"""Requests of titles whose files were deleted, and downloads that are really finished."""

from __future__ import annotations

import asyncio
import re
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from omakase.plus import connections, for_you, movies_store, transfer_activity
from omakase.plus.local_list import set_local_removed
from omakase.plus.media_store import upsert_monitor
from tests.plus.test_local_ui_and_transfers import (
    _clear_login_state as _clear_login_state,  # noqa: F401
)
from tests.plus.test_local_ui_and_transfers import _signup_local
from tests.plus.test_local_ui_and_transfers import client as client  # noqa: F401

DELETED = "2026-12-20T10:00:00Z"
ANIME = 81001
TITLE = "Made Up Show"


def _db(client):
    db = sqlite3.connect(client.db_path)
    db.row_factory = sqlite3.Row
    return db


def _anime(db, user_id, *, anilist_id=ANIME, title=TITLE):
    db.execute(
        """INSERT INTO for_you_requests (user_id, kind, title_id, title, created_at)
           VALUES (?, 'anime', ?, ?, '2026-12-01T10:00:00Z')""",
        (user_id, anilist_id, title),
    )
    monitor = upsert_monitor(
        db,
        user_id=user_id,
        anilist_id=anilist_id,
        title=title,
        search_titles=(title,),
        format="TV",
        release_status="FINISHED",
        season_number=1,
        expected_episodes=12,
        aired_episodes=12,
        active=True,
    )
    db.commit()
    return monitor


def _delete_files(db, user_id, monitor, *, status="complete", anilist_id=ANIME, title=TITLE):
    db.execute(
        """INSERT INTO media_title_removals
               (user_id, monitor_id, anilist_id, season_number, title, requested_at, status,
                curator_run_id, plex_removed_at, completed_at, detail)
           VALUES (?, ?, ?, 1, ?, ?, ?, 'cloud-only', ?, ?, '')""",
        (
            user_id,
            monitor,
            anilist_id,
            title,
            DELETED,
            status,
            None if status == "awaiting_plex" else DELETED,
            DELETED if status == "complete" else None,
        ),
    )
    db.execute(
        "UPDATE media_monitors SET active = 0, last_result = 'USER_REMOVAL_COMPLETE' WHERE id = ?",
        (monitor,),
    )
    db.commit()


def _group(page, key):
    return next(entry["requests"] for entry in page["categories"] if entry["key"] == key)


def _csrf(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def _row(html, identity):
    return re.search(
        rf'<li[^>]*data-request-row="{re.escape(identity)}".*?</li>', html, re.S
    ).group(0)


def test_a_deleted_anime_is_removed_and_never_needs_attention(client):  # noqa: F811
    user = _signup_local(client)
    with _db(client) as db:
        _delete_files(db, user, _anime(db, user))
        page = asyncio.run(for_you.dashboard(db, user))
        assert _group(page, "attention") == [] and _group(page, "active") == []
        (model,) = _group(page, "history")
        # Elsewhere the title is free to be asked for, as if it had never been requested.
        assert for_you.request_status(db, user, "anime", ANIME) is None

    assert model["state"] == "removed" and model["display_label"] == "Removed"
    assert model["detail"] == "The files were deleted."
    assert model["last_confirmed_at"] == DELETED
    assert model["can_request_again"] is True
    assert model["can_check"] is False and model["next_action"] is None
    assert model["progress"] is None and not model.get("anime_episodes")

    html = client.get("/plus/requests").text
    assert "Acquisition stopped" not in html and "Nothing here has arrived." in html
    gone = html.split('class="req-gone"', 1)[1].split("</section>", 1)[0]
    assert "Request again" in _row(gone, f"anime:{ANIME}")
    detail = client.get(f"/plus/requests/anime/{ANIME}")
    assert detail.status_code == 200 and "Request again" in detail.text


@pytest.mark.parametrize(
    ("status", "category", "label"),
    [("plex_removed", "history", "Removing"), ("provider_failed", "attention", None)],
)
def test_a_deletion_that_is_not_done_says_so(client, status, category, label):  # noqa: F811
    user = _signup_local(client)
    with _db(client) as db:
        _delete_files(db, user, _anime(db, user), status=status)
        (model,) = _group(asyncio.run(for_you.dashboard(db, user)), category)
    assert model["can_request_again"] is False and model["can_check"] is False
    if label:
        assert model["display_label"] == label
    else:
        assert "could not be deleted yet" in model["detail"]


def test_a_title_taken_off_the_list_is_not_among_the_requests(client):  # noqa: F811
    user = _signup_local(client)
    with _db(client) as db:
        monitor = _anime(db, user)
        set_local_removed(db, user_id=user, monitor_id=monitor, removed=True)
        db.commit()
        page = asyncio.run(for_you.dashboard(db, user))
    assert [entry["requests"] for entry in page["categories"]] == [[], [], []]


def test_a_title_cleaned_up_after_the_last_episode_is_not_offered_again(client):  # noqa: F811
    user = _signup_local(client)
    with _db(client) as db:
        monitor = _anime(db, user)
        db.execute(
            """INSERT INTO completion_plex_cleanup_blocks
                   (monitor_id, user_id, requested_at, detail) VALUES (?, ?, ?, 'x')""",
            (monitor, user, DELETED),
        )
        db.commit()
        page = asyncio.run(for_you.dashboard(db, user))
        assert _group(page, "attention") == []
        (model,) = _group(page, "history")
    assert model["can_request_again"] is False
    assert model["detail"] == "You finished this title, so nothing more is downloaded."
    assert "Request again" not in _row(client.get("/plus/requests").text, f"anime:{ANIME}")


def _catalog(monkeypatch):
    target = SimpleNamespace(
        anilist_id=ANIME,
        title=TITLE,
        search_titles=(TITLE,),
        format="TV",
        status="FINISHED",
        episodes=12,
        aired_episodes=12,
        season_number=1,
        season="FALL",
        season_year=2020,
        genres=("Drama",),
        next_airing_at=None,
    )
    monkeypatch.setattr(for_you, "resolve_direct_request", lambda *_a, **_k: target)
    monkeypatch.setattr(for_you.connections, "_saved", lambda *_: True)


def test_asking_again_for_a_deleted_anime_starts_it_again(client, monkeypatch):  # noqa: F811
    user = _signup_local(client)
    with _db(client) as db:
        monitor = _anime(db, user)
        _delete_files(db, user, monitor)
    _catalog(monkeypatch)
    csrf = _csrf(client.get("/plus/requests").text)

    answer = client.post(
        "/plus/discover/requests/submit",
        data={"csrf_token": csrf, "kind": "anime", "title_id": ANIME, "next": "/plus/requests"},
        follow_redirects=False,
    )

    assert answer.headers["location"] == "/plus/requests?notice=requested"
    with _db(client) as db:
        row = db.execute("SELECT active FROM media_monitors WHERE id = ?", (monitor,)).fetchone()
        assert row["active"] == 1
        created = db.execute("SELECT created_at FROM for_you_requests").fetchall()
        assert len(created) == 1 and created[0][0] > DELETED  # a new wish, one row
        page = asyncio.run(for_you.dashboard(db, user))
        assert _group(page, "history") == [] and len(_group(page, "active")) == 1
    assert "Requested again." in client.get(answer.headers["location"]).text


def test_asking_again_while_files_are_still_being_deleted_says_why_not(  # noqa: F811
    client, monkeypatch
):
    user = _signup_local(client)
    with _db(client) as db:
        monitor = _anime(db, user)
        _delete_files(db, user, monitor, status="provider_failed")
        _catalog(monkeypatch)
        monkeypatch.setattr(for_you.server_files, "resume_anime", lambda *_: None)
        with pytest.raises(for_you.ForYouError, match="still being deleted"):
            asyncio.run(for_you._submit_local(db, for_you._scope(db, user), "anime", str(ANIME)))
        assert not db.execute(
            "SELECT active FROM media_monitors WHERE id = ?", (monitor,)
        ).fetchone()["active"]


def test_a_removed_movie_sits_with_the_removed_titles(client):  # noqa: F811
    user = _signup_local(client)
    with _db(client) as db:
        film = {"imdb_id": "tt0000101", "tmdb_id": 101, "title": "A Film", "year": 2001}
        movies_store.upsert_movie(db, user, film, now=DELETED)
        movies_store.ensure_request(db, user, film["imdb_id"], now=DELETED, edition=None)
        movies_store.update_request(
            db,
            user,
            film["imdb_id"],
            now=DELETED,
            code="copy_removed",
            state="unavailable",
            detail=movies_store.COPY_REMOVED_DETAIL,
        )
        db.commit()
    html = client.get("/plus/requests").text
    gone = html.split('class="req-gone"', 1)[1].split("</section>", 1)[0]
    row = _row(gone, "movie:tt0000101")
    assert "Request again" in row and "removed <time" in row and "arrived" not in row


# -- finished downloads -----------------------------------------------------------------

IMPORTED = "Episode file already imported at 12/26/2026 06:28:04"
NOT_BETTER = "Not a quality revision upgrade for existing episode file(s)"


def _queue_row(number, state, *messages, **extra):
    return {
        "id": number,
        "downloadId": f"{number:040X}",
        "series": {"title": TITLE},
        "episode": {"seasonNumber": 1, "episodeNumber": number},
        "size": 1_000_000_000,
        "sizeleft": 0,
        "status": "completed",
        "trackedDownloadStatus": "warning" if messages else "ok",
        "trackedDownloadState": state,
        "statusMessages": [{"title": "file.mkv", "messages": list(messages)}],
        "quality": {"quality": {"name": "WEBDL-1080p"}},
        **extra,
    }


def _transfers(client, user, rows):
    def answer(request):
        if request.url.path == "/api/v3/queue":
            return httpx.Response(200, json={"records": rows})
        return httpx.Response(404)

    with _db(client) as db:
        connections.save_connection(
            db, user, "sonarr", url="http://192.0.2.10:8989", api_key="test-" + "key"
        )
        return asyncio.run(
            transfer_activity.collect_live_transfers(
                db, user, transport=httpx.MockTransport(answer)
            )
        )


def test_downloads_sonarr_already_imported_are_not_in_the_queue(client):  # noqa: F811
    data = _transfers(
        client,
        _signup_local(client),
        [
            _queue_row(1, "importBlocked", IMPORTED),
            _queue_row(2, "importBlocked", IMPORTED, NOT_BETTER),
            _queue_row(3, "importPending", "Not an upgrade for existing movie file"),
            _queue_row(4, "imported"),
        ],
    )
    assert data["items"] == []


@pytest.mark.parametrize(
    "row",
    [
        _queue_row(1, "importBlocked", IMPORTED, "Caution: Found executable file"),
        _queue_row(1, "importBlocked", "Series title mismatch, automatic import is not possible"),
        _queue_row(1, "importBlocked", IMPORTED, errorMessage="The disk is full"),
        _queue_row(1, "importBlocked"),
        _queue_row(1, "downloading", IMPORTED),
    ],
)
def test_a_download_that_is_really_stuck_stays_in_the_queue(client, row):  # noqa: F811
    assert len(_transfers(client, _signup_local(client), [row])["items"]) == 1


@pytest.mark.parametrize(("speed", "shown"), [(0, False), (5_000_000, True)])
def test_a_complete_title_never_says_that_it_is_stalled(  # noqa: F811
    client, monkeypatch, speed, shown
):
    user = _signup_local(client)
    with _db(client) as db:
        _anime(db, user)
    monkeypatch.setattr(for_you, "_anime_ready_episodes", lambda *_a, **_k: set(range(1, 13)))
    live = {
        "items": [],
        "by_title": {
            "made up show": {
                "count": 12,
                "stalled": 12,
                "speed_bps": speed,
                "speed_label": "5 MB/s",
                "percent": 40,
            }
        },
    }
    monkeypatch.setattr(transfer_activity, "collect_live_transfers", AsyncMock(return_value=live))
    row = _row(client.get("/plus/requests").text, f"anime:{ANIME}")
    assert "data-complete" in row
    badge = re.search(r"<[^>]*data-request-live-speed[^>]*>", row)
    assert (badge is not None and " hidden" not in badge.group(0)) is shown, row
