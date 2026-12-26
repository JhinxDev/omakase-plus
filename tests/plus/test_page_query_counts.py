"""The anime pages ask the database a fixed number of questions, however long the list is."""

from __future__ import annotations

import sqlite3

import pytest

from omakase.plus import db as plus_db
from omakase.plus import debrid_anime, native_tv_library, secrets
from omakase.plus.media_store import upsert_asset, upsert_monitor
from omakase.plus.product_views import home_view, library_titles
from omakase.plus.web_playback_catalog import personal_scope

EPISODES = 3


@pytest.fixture
def library(monkeypatch):
    """Build a Real-Debrid household with a chosen number of shows."""
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "a" * 64)
    opened = []

    def build(shows: int):
        db = sqlite3.connect(":memory:", check_same_thread=False)
        opened.append(db)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        plus_db.run_migrations(db)
        db.execute("INSERT INTO users(id,email,password_hash) VALUES(1,'v@example.test','x')")
        secrets.store_secret(db, 1, "realdebrid_api_key", "synthetic-token")
        for show in range(1, shows + 1):
            monitor = upsert_monitor(
                db,
                user_id=1,
                anilist_id=1000 + show,
                title=f"Show {show:02d}",
                season_number=1,
                expected_episodes=EPISODES,
                aired_episodes=EPISODES,
                release_status="FINISHED",
            )
            for episode in range(1, EPISODES + 1):
                upsert_asset(
                    db,
                    monitor_id=monitor,
                    torrent_hash=f"{show * 100 + episode:040X}",
                    source_title=f"Show {show:02d} - {episode:02d} [1080p]",
                    rd_torrent_id=f"copy{show:02d}{episode:02d}",
                    quality="1080p",
                    status="downloaded",
                    planned_coverage=[episode],
                    usable_coverage=[episode],
                    inventory_fingerprint="f" * 64,
                    inventory_verified_at="2026-01-01T00:00:00Z",
                )
        db.commit()
        return db, personal_scope(db, 1)

    yield build
    for db in opened:
        db.close()


def _count(db, call):
    asked = []
    db.set_trace_callback(asked.append)
    try:
        result = call()
    finally:
        db.set_trace_callback(None)
    return result, len(asked)


PAGES = {
    "library": (
        lambda db, scope: library_titles(db, user_id=1, lifecycle="all", library_scope=scope),
        45,
    ),
    "home": (lambda db, scope: home_view(db, user_id=1, library_scope=scope), 75),
    "anime tab": (lambda db, scope: native_tv_library.collection(db, scope, "anime", 0), 50),
    "one anime": (
        lambda db, scope: native_tv_library.episodes(db, scope, "anime", "2", 0),
        43,
    ),
}


@pytest.mark.parametrize("page", PAGES)
def test_a_longer_list_asks_no_more_questions(library, page):
    call, limit = PAGES[page]
    counts = []
    for shows in (3, 12):
        db, scope = library(shows)
        _result, asked = _count(db, lambda db=db, scope=scope: call(db, scope))
        counts.append(asked)

    assert counts[0] == counts[1]
    assert counts[1] <= limit


def test_the_batched_reads_still_offer_every_episode(library):
    db, scope = library(3)

    cards = library_titles(db, user_id=1, lifecycle="all", library_scope=scope)
    opened = native_tv_library.episodes(db, scope, "anime", "2", 0)

    assert [sorted(card["episode_play_urls"]) for card in cards] == [[1, 2, 3]] * 3
    assert len(opened["items"]) == EPISODES


def test_a_list_keeps_a_removed_show_unplayable(library):
    db, scope = library(3)
    db.execute(
        "INSERT INTO library_items(id,state,library_id,domain,canonical_id,season_number,title,"
        "created_by,created_at) VALUES(?,'removed',?,'anime','1001',1,'x',1,'2026-10-27T00:00:00Z')",
        ("c" * 32, scope.library_id),
    )
    db.execute(
        "INSERT INTO media_title_removals(user_id,monitor_id,anilist_id,season_number,title,"
        "requested_at,status,scope) VALUES(1,2,1002,1,'x','2026-10-27T00:00:00Z',"
        "'awaiting_plex','plex_only')"
    )
    db.commit()

    loaded = debrid_anime.load_anime_assets(db, scope, [1, 2, 3, 99])

    assert [
        sorted(debrid_anime.anime_episodes(db, scope, monitor, loaded=loaded))
        for monitor in (1, 2, 3, 99)
    ] == [[], [], [1, 2, 3], []]


def test_a_key_that_is_not_a_number_names_no_show(library):
    db, scope = library(1)

    assert debrid_anime.anime_episodes(db, scope, "not-a-show") == set()
