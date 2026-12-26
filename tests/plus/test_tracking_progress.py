"""A tracking request without an episode number keeps the number already saved."""

from __future__ import annotations

import asyncio
import sqlite3

import pytest

from omakase.plus import db as manager
from omakase.plus.discover_tracking import save_discover_track
from omakase.plus.home_layout import load_layout

ANIME = 151807


@pytest.fixture()
def viewer():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    manager.run_migrations(db)
    user = db.execute(
        "INSERT INTO users(email, password_hash) VALUES ('viewer@example.test', 'synthetic')"
    ).lastrowid
    db.commit()
    yield db, user
    db.close()


def _track(db, user, **fields) -> None:
    body = {"kind": "anime", "media_id": ANIME, "title": "Synthetic title", **fields}
    status, payload = asyncio.run(save_discover_track(db, user, body))
    assert status == 200, payload


def _entry(db) -> tuple:
    row = db.execute(
        "SELECT status, progress_episodes, episode_total FROM watch_entries"
    ).fetchone()
    return tuple(row)


@pytest.mark.parametrize("missing", [{}, {"progress": None}, {"progress": ""}])
@pytest.mark.parametrize("status", ["watching", "paused", "dropped", "planned"])
def test_a_missing_episode_number_keeps_the_saved_one(viewer, status, missing):
    db, user = viewer
    _track(db, user, status="watching", progress=5, episode_total=12)

    _track(db, user, status=status, score=8, **missing)

    assert _entry(db)[1:] == (5, 12)
    # Nothing was watched, so no new episode is recorded.
    assert db.execute("SELECT count(*) FROM watch_events").fetchone()[0] == 1


def test_completing_without_an_episode_number_uses_the_known_total(viewer):
    db, user = viewer
    _track(db, user, status="watching", progress=5, episode_total=12)

    _track(db, user, status="completed")

    assert _entry(db) == ("completed", 12, 12)


def test_completing_a_series_of_unknown_length_keeps_the_saved_number(viewer):
    db, user = viewer
    _track(db, user, status="watching", progress=5)

    _track(db, user, status="completed")

    assert _entry(db) == ("completed", 5, None)


def test_a_sent_episode_number_still_replaces_the_saved_one(viewer):
    db, user = viewer
    _track(db, user, status="watching", progress=5, episode_total=12)

    _track(db, user, status="watching", progress=0)

    assert _entry(db)[1] == 0


@pytest.mark.parametrize("status", ["paused", "dropped"])
def test_a_paused_or_dropped_anime_leaves_continue_watching_until_it_is_watched_again(
    viewer, status
):
    db, user = viewer
    monitor = db.execute(
        "INSERT INTO media_monitors(user_id, anilist_id, title) VALUES (?, ?, 'Synthetic title')",
        (user, ANIME),
    ).lastrowid
    db.commit()
    card = f"anime:{monitor}"
    _track(db, user, status="watching", progress=5, episode_total=12)
    assert card not in load_layout(db, user)["hidden_continue"]

    _track(db, user, status=status)

    assert _entry(db) == ("unwatched", 5, 12)
    assert card in load_layout(db, user)["hidden_continue"]

    _track(db, user, status="watching")

    assert _entry(db) == ("watching", 5, 12)
    assert card not in load_layout(db, user)["hidden_continue"]
