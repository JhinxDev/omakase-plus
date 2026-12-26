"""Half points reach the saved score from every place that offers them."""

from __future__ import annotations

import asyncio
import shutil
import sqlite3

import pytest

from omakase.plus import db as manager
from omakase.plus.discover_tracking import save_discover_track

_EVENT = """INSERT INTO watch_events
    (watch_entry_id, user_id, source, event_key, kind, disposition, observed_at, score_ten)
    VALUES (?, ?, 'manual', ?, 'completed', 'accepted', '2026-12-01T00:00:00Z', ?)"""
_OUTBOX = """INSERT INTO tracker_sync_outbox
    (watch_entry_id, watch_event_id, user_id, action, progress_episodes, score_ten)
    VALUES (?, ?, ?, 'complete', 12, ?)"""


def _connect() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def _entry(db) -> tuple[int, int]:
    user = db.execute(
        "INSERT INTO users(email, password_hash) VALUES ('viewer@example.test', 'synthetic')"
    ).lastrowid
    entry = db.execute(
        """INSERT INTO watch_entries(user_id, anilist_id, season_number, status, completed_at)
           VALUES (?, 151807, 1, 'completed', '2026-12-01T00:00:00Z')""",
        (user,),
    ).lastrowid
    return user, entry


def _rows(db, table) -> list[dict]:
    return [dict(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY id")]


def test_the_migration_keeps_every_saved_row_and_guard(tmp_path, monkeypatch):
    earlier = tmp_path / "earlier"
    earlier.mkdir()
    current = manager._MIGRATIONS_DIR
    for source in current.glob("*.sql"):
        if int(source.name.split("-", 1)[0]) < 80:
            shutil.copy2(source, earlier / source.name)
    db = _connect()
    monkeypatch.setattr(manager, "_MIGRATIONS_DIR", earlier)
    manager.run_migrations(db)
    user, entry = _entry(db)
    for key, score in (("one", 8), ("two", None)):
        event = db.execute(_EVENT, (entry, user, key, score)).lastrowid
        db.execute(_OUTBOX, (entry, event, user, score))
    db.commit()
    tables = ("watch_events", "tracker_sync_outbox", "watch_confirmations")
    before = {table: _rows(db, table) for table in tables}
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(_EVENT, (entry, user, "half", 8.5))
    db.rollback()
    schema = "SELECT type, name FROM sqlite_master WHERE type IN ('index','trigger') ORDER BY name"
    guards = [tuple(row) for row in db.execute(schema)]

    monkeypatch.setattr(manager, "_MIGRATIONS_DIR", current)
    manager.run_migrations(db)

    assert {table: _rows(db, table) for table in tables} == before
    # Later migrations add an index for the sync log and two tables with a key of their own.
    added = [
        ("index", "idx_media_candidate_attempts_release"),
        ("index", "sqlite_autoindex_finished_title_removals_1"),
        ("index", "sqlite_autoindex_show_request_stops_1"),
    ]
    assert [tuple(row) for row in db.execute(schema)] == sorted(
        [*guards, *added], key=lambda g: g[1]
    )
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert [row[0] for row in db.execute("SELECT typeof(score_ten) FROM watch_events")] == [
        "integer",
        "null",
    ]
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("UPDATE watch_events SET score_ten = 1")
    event = db.execute(_EVENT, (entry, user, "half", 8.5)).lastrowid
    db.execute(_OUTBOX, (entry, event, user, 8.5))
    assert (
        db.execute("SELECT score_ten FROM watch_events WHERE id=?", (event,)).fetchone()[0] == 8.5
    )
    for wrong in (8.3, 0.5, 10.5, "eight"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(_EVENT, (entry, user, f"wrong-{wrong}", wrong))


@pytest.mark.parametrize(("sent", "saved"), [(8.5, 8.5), (7.5, 7.5), ("9", 9)])
def test_the_rating_window_keeps_the_half_point(sent, saved):
    db = _connect()
    manager.run_migrations(db)
    user = db.execute(
        "INSERT INTO users(email, password_hash) VALUES ('viewer@example.test', 'synthetic')"
    ).lastrowid
    db.commit()

    status, _payload = asyncio.run(
        save_discover_track(
            db,
            user,
            {
                "kind": "anime",
                "media_id": 151807,
                "title": "Synthetic title",
                "status": "completed",
                "score": sent,
            },
        )
    )

    assert status == 200
    stored = db.execute("SELECT score_ten FROM watch_events").fetchone()[0]
    assert stored == saved
    assert type(stored) is type(saved)
