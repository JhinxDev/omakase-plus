"""Owner-scoped, default-off completion cleanup policy without transaction commits."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from omakase.plus import server_files
from omakase.plus.master_key import PAUSED, background_paused, paused_accounts
from omakase.plus.title_removal import TitleRemovalError, request_title_removal

# Files on this server cannot be fetched back quickly, so a mistake can be undone for a day.
SERVER_WAIT_SECONDS = 24 * 60 * 60


def after_wait(finished_at: str) -> str:
    """When the files of a title finished at ``finished_at`` are deleted."""
    finished = datetime.fromisoformat(finished_at)
    return (finished + timedelta(seconds=SERVER_WAIT_SECONDS)).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp(clock: float) -> str:
    moment = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=clock)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def get_completion_cleanup_preference(db: sqlite3.Connection, *, user_id: int) -> bool:
    row = db.execute(
        "SELECT remove_from_plex FROM user_completion_cleanup_preferences WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return bool(row[0]) if row else False


def set_completion_cleanup_preference(
    db: sqlite3.Connection, *, user_id: int, remove_from_plex: bool
) -> None:
    if not isinstance(remove_from_plex, bool):
        raise ValueError("remove_from_plex must be a boolean")
    db.execute(
        """INSERT INTO user_completion_cleanup_preferences (user_id, remove_from_plex)
           VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE
           SET remove_from_plex = excluded.remove_from_plex""",
        (user_id, int(remove_from_plex)),
    )


def remove_from_realdebrid(db, *, user_id):
    row = db.execute(
        "SELECT enabled FROM completion_realdebrid_preferences WHERE user_id=?",
        (user_id,),
    ).fetchone()
    return bool(row and row[0])


def set_realdebrid_cleanup_preference(db, *, user_id, enabled):
    db.execute(
        """INSERT INTO completion_realdebrid_preferences(user_id,enabled)
           VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled""",
        (user_id, int(enabled)),
    )


def removes_from_server(
    db: sqlite3.Connection, *, user_id: int, finished_at: str | None = None
) -> bool:
    """Whether finished titles leave this server by themselves. Only its owner can choose it.

    With ``finished_at``, whether one title does: not when it was finished before that.
    """
    row = db.execute(
        "SELECT enabled, enabled_at FROM completion_server_preferences WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    if not row or not row["enabled"] or not server_files.may_delete(db, user_id):
        return False
    # UTC times, compared to the second.
    return finished_at is None or finished_at[:19] >= row["enabled_at"][:19]


def set_server_cleanup_preference(
    db: sqlite3.Connection, *, user_id: int, enabled: bool, now: float | None = None
) -> None:
    """Save the choice. Switched off, everything that still waits is kept."""
    if enabled and not server_files.may_delete(db, user_id):
        raise ValueError(server_files.NOT_OWNER)
    db.execute(
        """INSERT INTO completion_server_preferences AS old (user_id, enabled, enabled_at)
           VALUES (?, ?, ?)
           ON CONFLICT (user_id) DO UPDATE SET
               enabled_at = CASE WHEN old.enabled = 1 AND excluded.enabled = 1
                                 THEN old.enabled_at ELSE excluded.enabled_at END,
               enabled = excluded.enabled""",
        (user_id, int(enabled), stamp(time.time() if now is None else now)),
    )
    if not enabled:
        db.execute("DELETE FROM finished_title_removals WHERE user_id = ?", (user_id,))


def _on_this_server(db: sqlite3.Connection, user_id: int, monitor_id: int) -> bool:
    """Whether an anime has a file in the library or a download in qBittorrent."""
    from omakase.plus import local_library

    downloaded = db.execute(
        """SELECT 1 FROM media_assets a JOIN media_providers p ON p.id = a.provider_id
           WHERE a.monitor_id = ? AND p.kind = 'qbittorrent' AND a.status <> 'removed'""",
        (monitor_id,),
    ).fetchone()
    return bool(downloaded or local_library.local_anime_deletion(db, user_id, monitor_id)[0])


def leaves_server_at(db: sqlite3.Connection, *, user_id: int, monitor_id: int) -> str | None:
    """When the files of a finished anime are deleted, or ``None`` when there are none to go."""
    row = db.execute(
        """SELECT d.requested_at, m.anilist_id FROM deferred_completion_cleanup d
           JOIN media_monitors m ON m.id = d.monitor_id AND m.user_id = d.user_id
           JOIN watch_entries w ON w.monitor_id = d.monitor_id AND w.user_id = d.user_id
           WHERE d.monitor_id = ? AND d.user_id = ? AND w.status = 'completed'
             AND m.keep_completed_in_plex = 0""",
        (monitor_id, user_id),
    ).fetchone()
    if (
        row is None
        or not removes_from_server(db, user_id=user_id, finished_at=row["requested_at"])
        or server_files.wanted_by_another(db, user_id, "anime", row["anilist_id"])
        or not _on_this_server(db, user_id, monitor_id)
    ):
        return None
    return after_wait(row["requested_at"])


def get_completion_prompt_preference(db: sqlite3.Connection, *, user_id: int) -> bool:
    """Default-ON prompt preference asking the owner to rate and confirm deletion."""
    row = db.execute(
        "SELECT enabled FROM completion_prompt_preferences WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return bool(row[0]) if row else True


def set_completion_prompt_preference(
    db: sqlite3.Connection, *, user_id: int, enabled: bool
) -> None:
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    db.execute(
        """INSERT INTO completion_prompt_preferences(user_id, enabled)
           VALUES(?, ?) ON CONFLICT(user_id) DO UPDATE SET enabled = excluded.enabled""",
        (user_id, int(enabled)),
    )


def set_keep_completed_in_plex(
    db: sqlite3.Connection, *, user_id: int, monitor_id: int, keep: bool
) -> None:
    if not isinstance(keep, bool):
        raise ValueError("keep must be a boolean")
    cursor = db.execute(
        """UPDATE media_monitors SET keep_completed_in_plex = ?
           WHERE id = ? AND user_id = ?""",
        (int(keep), monitor_id, user_id),
    )
    if cursor.rowcount != 1:
        raise TitleRemovalError("Media title not found")


def queue_completion_cleanup(
    db: sqlite3.Connection,
    *,
    user_id: int,
    monitor_id: int,
    requested_at: str,
    now: float | None = None,
    finished_at: str | None = None,
) -> dict[str, Any]:
    """Called for a newly accepted completion, inside the watch transaction.

    What has to wait is noted in ``deferred_completion_cleanup`` with ``finished_at`` and
    comes back here through ``process_deferred_completion_cleanup``.
    """
    monitor = db.execute(
        """SELECT title, anilist_id, keep_completed_in_plex FROM media_monitors
           WHERE id = ? AND user_id = ?""",
        (monitor_id, user_id),
    ).fetchone()
    if monitor is None:
        raise TitleRemovalError("Media title not found")
    from omakase.plus.debrid_library import account_binding, account_token
    from omakase.plus.title_removal import title_removal_preview

    finished_at = finished_at or requested_at
    plex = get_completion_cleanup_preference(db, user_id=user_id)
    trusted_completion = db.execute(
        """SELECT 1 FROM watch_entries WHERE user_id=? AND monitor_id=? AND status='completed'
           AND last_source IN ('manual','web_player','apple_tv')""",
        (user_id, monitor_id),
    ).fetchone()
    provider_cleanup = bool(trusted_completion and remove_from_realdebrid(db, user_id=user_id))
    server_cleanup = bool(
        trusted_completion and removes_from_server(db, user_id=user_id, finished_at=finished_at)
    )
    waiting = background_paused(db, user_id)
    token = account_token(db, user_id) if provider_cleanup and not waiting else None
    if not plex and not token and not server_cleanup and not (provider_cleanup and waiting):
        return {"status": "disabled"}
    if monitor["keep_completed_in_plex"]:
        return {"status": "kept", "detail": "Kept for this title"}
    clock = time.time() if now is None else now
    too_soon = server_cleanup and after_wait(finished_at) > stamp(clock)
    wanted = (
        server_cleanup
        and not too_soon
        and server_files.wanted_by_another(db, user_id, "anime", monitor["anilist_id"])
        and _on_this_server(db, user_id, monitor_id)
    )
    if (
        waiting
        or too_soon
        or wanted
        or has_active_playback_hold(db, user_id=user_id, monitor_id=monitor_id, now=now)
    ):
        db.execute(
            """INSERT INTO deferred_completion_cleanup (monitor_id, user_id, requested_at)
               VALUES (?, ?, ?)
               ON CONFLICT (monitor_id) DO UPDATE SET requested_at = excluded.requested_at""",
            # Looked at again in a day, with that date on its page once nobody else wants it.
            (monitor_id, user_id, stamp(clock) if wanted else finished_at),
        )
        return {
            "status": "deferred",
            "detail": PAUSED
            if waiting
            else "Waiting one day before the files on this server are deleted"
            if too_soon
            else "Waiting until no other account on this server wants to watch it"
            if wanted
            else "Waiting for active playback to finish",
        }
    try:
        automatic: set[str] = set()
        if token or server_cleanup:
            preview = title_removal_preview(db, user_id=user_id, monitor_id=monitor_id)
            if token and "Real-Debrid" in preview["copies"]:
                automatic.add("realdebrid")
            if server_cleanup and (
                preview["local_file_count"] or "qBittorrent" in preview["copies"]
            ):
                automatic |= {"qbittorrent", "local_import"}
        if not automatic and not plex:
            return {"status": "kept", "detail": "No copy that Omakase may delete by itself"}
        result = request_title_removal(
            db,
            user_id=user_id,
            monitor_id=monitor_id,
            confirmation=str(monitor["title"]),
            requested_at=requested_at,
            scope="plex_and_provider" if automatic else "plex_only",
            automatic=automatic,
            commit=False,
        )
        if automatic and not result["idempotent"]:
            if "realdebrid" in automatic:
                db.execute(
                    "INSERT INTO completion_realdebrid_removals VALUES(?,?)",
                    (result["id"], account_binding(token)),
                )
            if "local_import" in automatic:
                db.execute(
                    "INSERT INTO completion_server_removals (removal_id) VALUES (?)",
                    (result["id"],),
                )
    except TitleRemovalError as exc:
        detail = str(exc)[:500]
        db.execute(
            """INSERT INTO completion_plex_cleanup_blocks
               (monitor_id, user_id, requested_at, detail) VALUES (?, ?, ?, ?)
               ON CONFLICT(monitor_id) DO UPDATE
               SET requested_at = excluded.requested_at, detail = excluded.detail""",
            (monitor_id, user_id, finished_at, detail),
        )
        db.execute(
            """UPDATE media_monitors SET active = 0, next_check_at = NULL,
               last_result = 'COMPLETION_CLEANUP_BLOCKED' WHERE id = ? AND user_id = ?""",
            (monitor_id, user_id),
        )
        return {"status": "blocked", "detail": detail}
    db.execute("DELETE FROM completion_plex_cleanup_blocks WHERE monitor_id = ?", (monitor_id,))
    return {
        **result,
        "detail": "Waiting for the next check before the copies are deleted"
        if automatic
        else "Waiting for native Plex absence proof; source media retained",
    }


def retry_completion_cleanup(
    db: sqlite3.Connection, *, user_id: int, monitor_id: int, requested_at: str
) -> dict[str, Any]:
    """Retry only an existing blocked, still-completed owner title; never sweep history.

    It counts from the day the title was finished: files on this server only go when it was
    finished after that setting was switched on.
    """
    row = db.execute(
        """SELECT block.requested_at FROM completion_plex_cleanup_blocks block
           JOIN watch_entries entry ON entry.monitor_id = block.monitor_id
             AND entry.user_id = block.user_id
           WHERE block.monitor_id = ? AND block.user_id = ? AND entry.status = 'completed'""",
        (monitor_id, user_id),
    ).fetchone()
    if row is None:
        raise TitleRemovalError("No blocked completed cleanup exists for this title")
    return queue_completion_cleanup(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        requested_at=requested_at,
        finished_at=row["requested_at"],
    )


def _valid_session_bindings(db, user_id: int, utc_now) -> set[str]:
    import hashlib
    from datetime import datetime

    bindings = set()
    for auth in db.execute(
        "SELECT id,expires_at FROM sessions WHERE user_id=? ORDER BY rowid DESC LIMIT 4096",
        (user_id,),
    ):
        try:
            expires = datetime.fromisoformat(auth["expires_at"])
            if expires.tzinfo is not None and expires > utc_now:
                bindings.add(hashlib.sha256(auth["id"].encode()).hexdigest())
        except (TypeError, ValueError, OverflowError):
            continue
    return bindings


def has_active_playback_hold(db, *, user_id, monitor_id, now=None):
    """Conservative media hold, never a playback authorization grant."""
    import hashlib
    import time
    from datetime import datetime, timezone

    from omakase.plus import connections, households, local_library
    from omakase.plus.debrid_library import account_binding
    from omakase.plus.providers import playback as playback_providers
    from omakase.plus.web_playback_store import active_media_holds, active_native_holds

    monitor = db.execute(
        "SELECT anilist_id,season_number FROM media_monitors WHERE id=? AND user_id=?",
        (monitor_id, user_id),
    ).fetchone()
    if monitor is None:
        return False
    domain = "anime-film" if monitor["season_number"] is None else "anime"
    season = monitor["season_number"] or 0
    # A worker may still read the original while its browser disconnects. The
    # durable RUNNING lease survives until process absence is actually proved.
    # This holds deletion only; it never authorizes a media request.
    if db.execute(
        "SELECT 1 FROM web_playback_remux j JOIN web_playback_resumes r "
        "ON r.media_version=j.media_version AND r.user_id=j.actor_user_id "
        "JOIN libraries l ON l.id=r.library_id WHERE j.state='RUNNING' "
        "AND l.owner_user_id=? AND r.domain=? AND r.canonical_id=? AND r.season_number=? LIMIT 1",
        (user_id, domain, str(monitor["anilist_id"]), season),
    ).fetchone():
        return True
    clock = time.time() if now is None else now
    utc_now = datetime.fromtimestamp(clock, timezone.utc)
    for hold in active_media_holds(db, now=now):
        try:
            scope = households.resolve_scope(
                db, viewer_id=hold["user_id"], library_id=hold["library_id"]
            )
        except households.HouseholdError:
            # A revoked viewer has no valid session capable of holding media.
            continue
        token = connections._read(db, hold["user_id"], "plex_token")
        plex_cred = hashlib.sha256(token.encode()).hexdigest() if token else None
        rd_token = connections._read(db, hold["user_id"], "realdebrid_api_key")
        rd_cred = account_binding(rd_token) if rd_token else None
        local_cred = (
            local_library.LOCAL_ACCOUNT
            if playback_providers.select(db, hold["user_id"]).local_route
            else None
        )
        # A viewer whose credentials cannot be read may still be watching.
        unverifiable = background_paused(db, hold["user_id"])
        if plex_cred is None and rd_cred is None and local_cred is None and not unverifiable:
            continue
        # Auth IDs remain local opaque values. Inspect only a bounded newest set,
        # without invoking authentication (which may renew or delete sessions).
        bindings = _valid_session_bindings(db, hold["user_id"], utc_now)
        if not bindings:
            continue
        valid = db.execute(
            "SELECT s.binding_digest,"
            " json_extract(s.snapshot_json,'$.source.kind') AS source_kind,"
            " json_extract(s.snapshot_json,'$.source.credential_generation') AS cred_gen "
            "FROM web_playback_sessions s JOIN web_playback_resumes r USING(target_key) "
            "WHERE r.user_id=? AND r.library_id=? AND r.media_version=? "
            "AND r.canonical_id=? AND r.season_number=? AND r.episode_number=? "
            "AND s.closed=0 AND s.expires_at>? AND s.last_seen>? AND s.revision=r.revision "
            "AND json_extract(s.snapshot_json,'$.membership.library_id')=? "
            "AND json_extract(s.snapshot_json,'$.membership.viewer_id')=? "
            "AND json_extract(s.snapshot_json,'$.membership.revision')=? "
            "AND json_extract(s.snapshot_json,'$.policy.revision')=? LIMIT 4096",
            (
                hold["user_id"],
                hold["library_id"],
                hold["media_version"],
                hold["canonical_id"],
                hold["season_number"],
                hold["episode_number"],
                clock,
                clock - 1200,
                scope.library_id,
                scope.viewer_id,
                scope.membership_revision,
                scope.policy_revision,
            ),
        ).fetchall()
        matched = False
        expected_creds = {"debrid-cloud": rd_cred, "local-storage": local_cred}
        for row in valid:
            if row[0] not in bindings:
                continue
            expected_cred = expected_creds.get(row[1], plex_cred)
            if unverifiable or (expected_cred is not None and row[2] == expected_cred):
                matched = True
                break
        if not matched:
            continue
        owner = db.execute(
            "SELECT owner_user_id FROM libraries WHERE id=?", (hold["library_id"],)
        ).fetchone()
        if (
            owner
            and owner[0] == user_id
            and hold["domain"] == domain
            and hold["canonical_id"] == str(monitor["anilist_id"])
            and hold["season_number"] == season
        ):
            return True
    for hold in active_native_holds(
        db, domain=domain, canonical_id=str(monitor["anilist_id"]), season_number=season, now=clock
    ):
        owner = db.execute(
            "SELECT owner_user_id FROM libraries WHERE id=?", (hold["library_id"],)
        ).fetchone()
        if not owner or owner[0] != user_id:
            continue
        try:
            households.resolve_scope(db, viewer_id=hold["user_id"], library_id=hold["library_id"])
        except households.HouseholdError:
            continue
        device_ok = db.execute(
            "SELECT 1 FROM native_tv_devices WHERE user_id=? AND expires_at>? LIMIT 1",
            (hold["user_id"], clock),
        ).fetchone()
        if device_ok or _valid_session_bindings(db, hold["user_id"], utc_now):
            return True
    return False


def _start_again_while_wanted(db: sqlite3.Connection, clock: float) -> None:
    """The day of an anime begins once no other account wants to watch it any more."""
    for row in db.execute(
        """SELECT d.*, m.anilist_id FROM deferred_completion_cleanup d
           JOIN media_monitors m ON m.id = d.monitor_id
           WHERE d.user_id NOT IN (SELECT value FROM json_each(?))""",
        (json.dumps(paused_accounts(db)),),
    ).fetchall():
        user_id, monitor_id = row["user_id"], row["monitor_id"]
        if (
            removes_from_server(db, user_id=user_id, finished_at=row["requested_at"])
            and server_files.wanted_by_another(db, user_id, "anime", row["anilist_id"])
            and _on_this_server(db, user_id, monitor_id)
        ):
            db.execute(
                "UPDATE deferred_completion_cleanup SET requested_at = ? WHERE monitor_id = ?",
                (stamp(clock), monitor_id),
            )


def process_deferred_completion_cleanup(db, *, now=None, limit=20):
    """Retry bounded deferred completions after the final writer closes/expires.

    Accounts with unreadable connections keep their place in the queue.
    """
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Choose a cleanup limit from 1 to 20")
    handled = []
    clock = time.time() if now is None else now
    _start_again_while_wanted(db, clock)
    # Titles that wait their day are left out, so they never fill up the list.
    rows = db.execute(
        """SELECT * FROM deferred_completion_cleanup AS waiting
           WHERE user_id NOT IN (SELECT value FROM json_each(?))
             AND (requested_at <= ? OR NOT EXISTS (
                 SELECT 1 FROM completion_server_preferences AS choice
                 WHERE choice.user_id = waiting.user_id AND choice.enabled = 1
                   AND substr(choice.enabled_at, 1, 19) <= substr(waiting.requested_at, 1, 19)))
           ORDER BY requested_at, monitor_id LIMIT ?""",
        (json.dumps(paused_accounts(db)), stamp(clock - SERVER_WAIT_SECONDS), limit),
    ).fetchall()
    for row in rows:
        if has_active_playback_hold(
            db, user_id=row["user_id"], monitor_id=row["monitor_id"], now=now
        ):
            continue
        completed = db.execute(
            "SELECT 1 FROM watch_entries WHERE user_id=? AND monitor_id=? AND status='completed'",
            (row["user_id"], row["monitor_id"]),
        ).fetchone()
        if completed:
            result = queue_completion_cleanup(
                db,
                user_id=row["user_id"],
                monitor_id=row["monitor_id"],
                requested_at=max(row["requested_at"], stamp(clock)),
                now=now,
                finished_at=row["requested_at"],
            )
            if result["status"] == "deferred":
                continue
        db.execute(
            "DELETE FROM deferred_completion_cleanup WHERE monitor_id=? AND user_id=?",
            (row["monitor_id"], row["user_id"]),
        )
        handled.append(row["monitor_id"])
    return handled
