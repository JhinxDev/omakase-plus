"""Finished movies and shows whose files leave this server a day later.

Only for the server owner, and only after they switched it on. Anime takes the same wait
in ``completion_cleanup``.
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Literal

from omakase.plus import local_library, server_files
from omakase.plus.completion_cleanup import (
    SERVER_WAIT_SECONDS,
    after_wait,
    removes_from_server,
    stamp,
)
from omakase.plus.master_key import paused_accounts
from omakase.plus.providers import playback

Kind = Literal["movie", "tv"]


def note(
    db: sqlite3.Connection, *, user_id: int, kind: Kind, canonical_id: object, finished_at: str
) -> None:
    """Remember a title that was finished just now. The caller commits."""
    if removes_from_server(db, user_id=user_id):
        _remember(db, user_id, kind, canonical_id, finished_at)


def _remember(db, user_id, kind, canonical_id, finished_at) -> None:
    db.execute(
        """INSERT INTO finished_title_removals (user_id, kind, canonical_id, finished_at)
           VALUES (?, ?, ?, ?)
           ON CONFLICT (user_id, kind, canonical_id) DO UPDATE SET finished_at = excluded.finished_at""",
        (user_id, kind, str(canonical_id), finished_at),
    )


def forget(db: sqlite3.Connection, user_id: int, kind: Kind, canonical_id: object) -> None:
    """Keep the files of a finished title. The caller commits."""
    db.execute(
        "DELETE FROM finished_title_removals WHERE user_id = ? AND kind = ? AND canonical_id = ?",
        (user_id, kind, str(canonical_id)),
    )


def leaves_at(db: sqlite3.Connection, user_id: int, kind: Kind, canonical_id: object) -> str | None:
    """When the files of a finished title are deleted, or ``None`` when they stay."""
    row = db.execute(
        """SELECT finished_at FROM finished_title_removals
           WHERE user_id = ? AND kind = ? AND canonical_id = ?""",
        (user_id, kind, str(canonical_id)),
    ).fetchone()
    if (
        row is None
        or not _still_finished(db, user_id, kind, canonical_id)
        or not removes_from_server(db, user_id=user_id)
    ):
        return None
    return after_wait(row["finished_at"])


def shown_date(
    db: sqlite3.Connection, user_id: int, kind: Kind, canonical_id: object
) -> str | None:
    """The date for the title's page: only when there are files here that would go."""
    leaves = leaves_at(db, user_id, kind, canonical_id)
    return leaves if leaves and _files(db, user_id, kind, canonical_id) else None


def _files(db, user_id, kind, canonical_id) -> list:
    if kind == "movie":
        return local_library.local_movie_deletion(db, user_id, str(canonical_id))[0]
    return local_library.local_tv_deletion(db, user_id, int(canonical_id))[0]


def _still_finished(db, user_id, kind, canonical_id) -> bool:
    """Whether the person, or a player of theirs, says so. An imported history does not count."""
    if kind == "movie":
        return bool(
            db.execute(
                """SELECT 1 FROM movie_history
                   WHERE user_id = ? AND imdb_id = ? AND status = 'completed'
                     AND (status_source = 'manual'
                          OR status_source_detail IN ('web_player', 'apple_tv'))""",
                (user_id, str(canonical_id)),
            ).fetchone()
        )
    return bool(
        db.execute(
            """SELECT 1 FROM tv_history WHERE user_id = ? AND tmdb_id = ?
               AND status = 'completed' AND status_source = 'manual'""",
            (user_id, int(canonical_id)),
        ).fetchone()
    )


def _facts(db, user_id, kind, canonical_id) -> tuple[str, int | None]:
    if kind == "movie":
        row = db.execute(
            "SELECT title, year FROM movie_catalog WHERE user_id = ? AND imdb_id = ?",
            (user_id, canonical_id),
        ).fetchone()
        return (row["title"], row["year"]) if row else ("", None)
    row = db.execute(
        "SELECT metadata_json FROM tv_catalog WHERE user_id = ? AND tmdb_id = ?",
        (user_id, int(canonical_id)),
    ).fetchone()
    metadata = json.loads(row["metadata_json"]) if row else {}
    year = metadata.get("year")
    return str(metadata.get("title") or ""), year if type(year) is int else None


async def process(db: sqlite3.Connection, *, now: float | None = None, limit: int = 20) -> int:
    """Delete the files of titles that were finished a day ago. Commits per title.

    Everything is asked again first: the setting, who owns the server, whether the title is
    still finished, and whether anybody is watching it.
    """
    from omakase.plus import for_you
    from omakase.plus.household_media import personal_legacy_visible
    from omakase.plus.notifications import dismiss_title_notifications
    from omakase.plus.web_playback_catalog import personal_scope

    clock = time.time() if now is None else now
    rows = db.execute(
        """SELECT * FROM finished_title_removals
           WHERE finished_at <= ? AND user_id NOT IN (SELECT value FROM json_each(?))
           ORDER BY finished_at, kind, canonical_id LIMIT ?""",
        (stamp(clock - SERVER_WAIT_SECONDS), json.dumps(paused_accounts(db)), limit),
    ).fetchall()
    deleted = 0
    for row in rows:
        user_id, kind = int(row["user_id"]), str(row["kind"])
        key = row["canonical_id"] if kind == "movie" else int(row["canonical_id"])
        leaves = leaves_at(db, user_id, kind, key)
        if leaves is None:
            forget(db, user_id, kind, key)
            db.commit()
        if leaves != after_wait(row["finished_at"]):
            continue  # kept, or finished again, since the list was read
        files = _files(db, user_id, kind, key)
        shared = not personal_legacy_visible(
            db, personal_scope(db, user_id), domain=kind, canonical_id=str(key)
        )
        if shared or not files:
            forget(db, user_id, kind, key)
            db.commit()
            continue
        if server_files.watched_by_another(
            db,
            0,  # nobody's id: the person's own playback counts as well
            files=[(f.relpath, f.version) for f in files],
            domain=kind,
            canonical_id=key,
        ):
            continue
        title, year = _facts(db, user_id, kind, key)
        try:
            done = await for_you.delete_from_server(db, user_id, kind, key, title=title, year=year)
        except for_you.DeletionRefused as refusal:
            if refusal.code in {"silent", "busy"}:  # tried again at the next check
                _remember(db, user_id, kind, key, row["finished_at"])
            else:
                forget(db, user_id, kind, key)
            db.commit()
            if refusal.code == "silent":
                break
            continue
        deleted += done.deleted
        # With playback from Real-Debrid the request is about the copy there.
        if not done.left and not playback.select(db, user_id).cloud_route:
            for_you.end_request(db, user_id, kind, key, now=stamp(clock))
        forget(db, user_id, kind, key)
        dismiss_title_notifications(db, user_id=user_id, media_type=kind, item_id=str(key))
        db.commit()
    return deleted
