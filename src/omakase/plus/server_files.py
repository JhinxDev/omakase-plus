"""Deleting files that live on this server: who may, when, and what is recorded."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Iterable

from omakase.plus import local_library, package_receipts

NOT_OWNER = "Only the server owner can delete files on this server."
IN_USE = "Someone else is watching this right now. Try again in a few minutes."
SILENT_REMOVAL = "The download service did not answer, so this title was not removed. Try again."
CLOUD_REFUSED = "Real-Debrid did not delete every copy. Try again."
UNCLEAR = (
    "Omakase can't tell which files belong to this title, so nothing was deleted. "
    "Add the year to the folder name, then try again."
)
_WATCHING_SECONDS = 300


def server_owner_id(db: sqlite3.Connection) -> int | None:
    """The oldest account owns the server and the files on it."""
    row = db.execute("SELECT MIN(id) FROM users").fetchone()
    return None if row is None or row[0] is None else int(row[0])


def may_delete(db: sqlite3.Connection, user_id: int) -> bool:
    return server_owner_id(db) == int(user_id)


def watched_by_another(
    db: sqlite3.Connection,
    user_id: int,
    *,
    versions: Iterable[str] = (),
    domain: str = "",
    canonical_id: object = "",
    episodes: set | None = None,
) -> bool:
    """Is another account playing one of these files, or this title from the server?

    ``episodes`` holds (season, episode) pairs, or episode numbers alone, to narrow a
    title down. For anime, ``canonical_id`` is the AniList id. Playback of a person's
    own cloud copy does not count.
    """
    versions = set(versions)
    titles = {str(canonical_id)}
    if domain == "anime":  # playback is recorded under each account's own monitor id
        titles = {
            str(row[0])
            for row in db.execute(
                "SELECT id FROM media_monitors WHERE anilist_id = ?", (canonical_id,)
            )
        }
    now = time.time()
    rows = db.execute(
        """SELECT r.domain, r.canonical_id, r.season_number, r.episode_number, r.media_version,
                  json_extract(s.snapshot_json, '$.source.kind') AS source
           FROM web_playback_sessions s JOIN web_playback_resumes r USING (target_key)
           WHERE r.user_id <> ? AND s.closed = 0 AND s.expires_at > ? AND s.last_seen > ?
           UNION ALL
           SELECT domain, canonical_id, season_number, episode_number, media_version, ''
           FROM native_playback_holds
           WHERE user_id <> ? AND expires_at > ? AND last_seen > ?""",
        (user_id, now, now - _WATCHING_SECONDS, user_id, now, now - _WATCHING_SECONDS),
    ).fetchall()
    for row in rows:
        if row["media_version"] in versions:
            return True
        if (
            row["source"] != "debrid-cloud"
            and row["domain"] == domain
            and row["canonical_id"] in titles
            and (
                episodes is None
                or row["episode_number"] in episodes
                or (row["season_number"], row["episode_number"]) in episodes
            )
        ):
            return True
    return False


def refusal(
    db: sqlite3.Connection,
    user_id: int,
    *,
    domain: str,
    canonical_id: object,
    files: Iterable,
    unclear: Iterable = (),
    episodes: set | None = None,
) -> str:
    """Why these local files may not be deleted now, or an empty string."""
    files = list(files)
    if not may_delete(db, user_id):
        return NOT_OWNER
    if not files and list(unclear):
        return UNCLEAR
    if watched_by_another(
        db,
        user_id,
        versions=[f.version for f in files],
        domain=domain,
        canonical_id=canonical_id,
        episodes=episodes,
    ):
        return IN_USE
    return ""


def record(
    db: sqlite3.Connection,
    *,
    user_id: int,
    monitor_id: int,
    removal_id: int | None,
    domain: str,
    files: Iterable,
    requested_at: str,
) -> None:
    """Write down what is about to be deleted. The caller commits before deleting."""
    db.executemany(
        """INSERT INTO server_file_removals
           (user_id, monitor_id, removal_id, receipt_domain, relative_path, version, requested_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        [
            (user_id, monitor_id, removal_id, domain, f.relpath, f.version, requested_at)
            for f in files
        ],
    )


def resume_anime(db: sqlite3.Connection, monitor_id: int) -> None:
    """An anime is asked for again: fetch it, and forget deletions that had not happened."""
    db.execute("DELETE FROM anime_request_stops WHERE monitor_id = ?", (monitor_id,))
    db.execute(
        """UPDATE server_file_removals SET outcome = 'retained'
           WHERE monitor_id = ? AND removal_id IS NULL AND outcome IN ('pending', 'failed')""",
        (monitor_id,),
    )


def _delete_one(db: sqlite3.Connection, row: sqlite3.Row) -> tuple[str, str]:
    """Delete one recorded file if it may still be deleted. Return its outcome and error."""
    root = local_library.library_root()
    category = row["relative_path"].split("/")[0]
    if root is None or not (root / category).is_dir():
        return "pending", "The library folder is not available."
    if not may_delete(db, row["user_id"]):
        return "retained", ""
    path = root / row["relative_path"]
    if not path.exists():
        return "deleted", ""
    stat = path.stat()
    version = hashlib.sha256(
        f"{row['relative_path']}:{stat.st_size}:{stat.st_mtime_ns}".encode()
    ).hexdigest()
    if version != row["version"]:
        return "retained", ""  # another file took its place since it was asked for
    if watched_by_another(db, row["user_id"], versions=[version]):
        return "pending", IN_USE
    deleted, errors = local_library.delete_local_title_files([path])
    if errors:
        return "failed", "; ".join(errors)
    if not deleted:
        return "failed", f"{path.name} is outside the library and was not deleted."
    return "deleted", ""


def finish(
    db: sqlite3.Connection,
    *,
    removal_id: int | None = None,
    monitor_ids: Iterable[int] | None = None,
) -> tuple[int, list[str]]:
    """Delete what one removal recorded and has not finished. Safe to run again.

    ``removal_id=None`` covers the files recorded for deleted requests. Returns how
    many files were deleted and what went wrong. Commits.
    """
    wanted = None if monitor_ids is None else set(monitor_ids)
    rows = db.execute(
        "SELECT * FROM server_file_removals WHERE outcome IN ('pending', 'failed') "
        "AND removal_id IS ? ORDER BY id",
        (removal_id,),
    ).fetchall()
    deleted = 0
    errors: list[str] = []
    for row in rows:
        if wanted is not None and row["monitor_id"] not in wanted:
            continue
        try:
            outcome, error = _delete_one(db, row)
        except OSError as exc:
            outcome, error = "failed", f"Failed deleting {row['relative_path']}: {exc}"
        if error:
            errors.append(error)
        deleted += outcome == "deleted"
        db.execute("UPDATE server_file_removals SET outcome = ? WHERE id = ?", (outcome, row["id"]))
        # The receipt says "deleted" only once every file it was asked about is gone.
        if not db.execute(
            """SELECT 1 FROM server_file_removals
               WHERE user_id = ? AND monitor_id = ? AND requested_at = ? AND outcome <> 'deleted'""",
            (row["user_id"], row["monitor_id"], row["requested_at"]),
        ).fetchone():
            package_receipts.mark_deleted(
                db,
                row["user_id"],
                row["receipt_domain"],
                [str(row["monitor_id"])],
                deleted_at=row["requested_at"],
            )
        db.commit()
    return deleted, errors
