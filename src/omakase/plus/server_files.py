"""Deleting files that live on this server: who may, when, and what is recorded."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from omakase.plus import local_library, package_receipts

NOT_OWNER = "Only the server owner can delete files on this server."
IN_USE = "Someone else is watching this right now. Try again in a few minutes."
SILENT_REMOVAL = "The download service did not answer, so this title was not removed. Try again."
CLOUD_REFUSED = "Real-Debrid did not delete every copy. Try again."
KEPT = "Someone kept this title or asked for it again, so it was not deleted."
KEPT_LATE = (
    "Someone kept this title or asked for it again while it was being deleted. "
    "Some of its files may be gone."
)
UNCLEAR = (
    "Omakase can't tell which files belong to this title, so nothing was deleted. "
    "Add the year to the folder name, then try again."
)
CHANGED = (
    "Some files changed or were in use while they were being deleted, so they are still there. "
    "Try again."
)
_WATCHING_SECONDS = 300
# A movie or show delete records its files, then waits for qBittorrent, Radarr or Sonarr.
# The scheduled cleanup leaves them alone that long and finishes them after a crash.
_STILL_RUNNING_SECONDS = 600


def unclear_anime(anilist_id: object) -> str:
    return (
        "Omakase can't tell which files belong to this title, so nothing was deleted. "
        "Files of another season stay. If the folder holds only this title, add "
        f"{{anilist-{anilist_id}}} to its name, then try again."
    )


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
    files: Iterable[tuple[str, str]] = (),
    domain: str = "",
    canonical_id: object = "",
    episodes: set | None = None,
) -> bool:
    """Is another account playing one of these files, or this title from the server?

    ``files`` holds (relative path, version) pairs. ``episodes`` holds (season, episode)
    pairs, or episode numbers alone, to narrow a title down. For anime, ``canonical_id``
    is the AniList id. Playback of a person's own cloud copy does not count.
    """
    versions = {
        played
        for relpath, version in files
        for played in local_library.player_versions(relpath, version)
    }
    title = str(canonical_id)
    # Anime films play under their own domain.
    domains = {"anime", "anime-film"} if domain == "anime" else {domain}
    now = time.time()
    rows = db.execute(
        """SELECT r.domain, r.canonical_id, r.season_number, r.episode_number, r.media_version,
                  json_extract(s.snapshot_json, '$.source.kind') AS source
           FROM web_playback_sessions s JOIN web_playback_resumes r USING (target_key)
           WHERE r.user_id <> ? AND s.closed = 0 AND s.expires_at > ? AND s.last_seen > ?
           UNION ALL
           SELECT domain, canonical_id, season_number, episode_number, media_version,
                  CASE own_copy WHEN 1 THEN 'debrid-cloud' ELSE '' END
           FROM native_playback_holds
           WHERE user_id <> ? AND expires_at > ? AND last_seen > ?""",
        (user_id, now, now - _WATCHING_SECONDS, user_id, now, now - _WATCHING_SECONDS),
    ).fetchall()
    for row in rows:
        if row["media_version"] in versions:
            return True
        if (
            row["source"] != "debrid-cloud"
            and row["domain"] in domains
            and row["canonical_id"] == title
            and (
                episodes is None
                or row["episode_number"] in episodes
                or (row["season_number"], row["episode_number"]) in episodes
            )
        ):
            return True
    return False


def wanted_by_another(
    db: sqlite3.Connection, user_id: int, domain: str, canonical_id: object
) -> bool:
    """Does another account still want to watch this title?

    It asked for the title, saved it or started it, and has not finished or dropped it since.
    """
    # Each wish and each end has its moment, in seconds. The end only settles older wishes.
    if domain == "anime":
        wants = """SELECT user_id, 0 AS at FROM media_monitors
                   WHERE anilist_id = CAST(:key AS INTEGER)
                   UNION ALL SELECT user_id, strftime('%s', created_at) FROM for_you_requests
                   WHERE kind = 'anime' AND title_id = CAST(:key AS INTEGER)"""
        done = """SELECT m.user_id, strftime('%s', s.stopped_at) AS at FROM media_monitors m
                  JOIN anime_request_stops s ON s.monitor_id = m.id
                  WHERE m.anilist_id = CAST(:key AS INTEGER)
                  UNION ALL SELECT m.user_id, strftime('%s', r.requested_at) FROM media_monitors m
                  JOIN media_title_removals r ON r.monitor_id = m.id
                  WHERE m.anilist_id = CAST(:key AS INTEGER)
                  UNION ALL SELECT user_id, strftime('%s', completed_at) FROM watch_entries
                  WHERE anilist_id = CAST(:key AS INTEGER) AND status = 'completed'"""
    elif domain == "movie":
        wants = """SELECT user_id, strftime('%s', created_at) AS at FROM movie_requests
                   WHERE imdb_id = :key AND code <> 'copy_removed'
                   UNION ALL SELECT user_id, 0 FROM movie_history
                   WHERE imdb_id = :key AND status = 'watching'"""
        done = """SELECT user_id, strftime('%s', COALESCE(status_updated_at, updated_at)) AS at
                  FROM movie_history
                  WHERE imdb_id = :key AND status IN ('completed', 'dropped')"""
    else:
        wants = """SELECT user_id, strftime('%s', created_at) AS at FROM for_you_requests
                   WHERE kind = 'tv' AND title_id = CAST(:key AS INTEGER)
                   UNION ALL SELECT user_id, 0 FROM tv_history
                   WHERE tmdb_id = CAST(:key AS INTEGER) AND status = 'watching'"""
        done = """SELECT user_id, strftime('%s', updated_at) AS at FROM tv_history
                  WHERE tmdb_id = CAST(:key AS INTEGER) AND status IN ('completed', 'dropped')"""
    # Playing on to the end after the title counted as finished is no new start.
    return bool(
        db.execute(
            f"""WITH wants AS (
                    {wants}
                    UNION ALL SELECT user_id, strftime('%s', added_at) FROM media_watchlist
                    WHERE kind = :domain AND canonical_id = :key
                    UNION ALL SELECT user_id,
                           CASE WHEN position_seconds < 0.85 * duration_seconds
                                THEN updated_at ELSE 0 END
                    FROM web_playback_resumes
                    WHERE domain IN (:domain, :film) AND canonical_id = :key
                      AND position_seconds > 0
                ), done AS ({done})
                SELECT 1 FROM wants WHERE user_id <> :me AND NOT EXISTS (
                    SELECT 1 FROM done WHERE done.user_id = wants.user_id
                      AND CAST(done.at AS INTEGER) >= CAST(wants.at AS INTEGER)) LIMIT 1""",
            {
                "me": user_id,
                "key": str(canonical_id),
                "domain": domain,
                "film": "anime-film" if domain == "anime" else domain,
            },
        ).fetchone()
    )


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
        return unclear_anime(canonical_id) if domain == "anime" else UNCLEAR
    if watched_by_another(
        db,
        user_id,
        files=[(f.relpath, f.version) for f in files],
        domain=domain,
        canonical_id=canonical_id,
        episodes=episodes,
    ):
        return IN_USE
    return ""


def still_there(files: Iterable, errors: list[str]) -> int:
    """How many of ``files`` a removal left, also when it had a good reason to."""
    return max(len(errors), sum(f.path.exists() for f in files))


def _folder_id(folder: Path) -> str:
    """Which directory this is. An unmounted disk leaves a different one behind."""
    stat = folder.stat()
    return f"{stat.st_dev}:{stat.st_ino}"


def places(files: Iterable) -> list[tuple[Path, Path, str]]:
    """Where files are now, for ``are_gone``."""
    root = local_library.library_root()
    return [(f.path, root / f.category, _folder_id(root / f.category)) for f in files]


def are_gone(places: list[tuple[Path, Path, str]]) -> bool:
    """Were all these files deleted? Not when their disk is only away."""
    try:
        return bool(places) and all(
            _folder_id(folder) == identity and not path.exists()
            for path, folder, identity in places
        )
    except OSError:
        return False


def record(
    db: sqlite3.Connection,
    *,
    user_id: int,
    domain: str,
    canonical_id: object,
    files: Iterable,
    requested_at: str = "",
    removal_id: int | None = None,
    outcome: str = "pending",
    automatic: bool = False,
) -> None:
    """Write down what is about to be deleted. The caller commits before deleting.

    ``canonical_id`` is the package receipt's: the monitor id for anime, else the IMDb
    or TMDB id. ``outcome="unclear"`` notes a file that stays on the server. ``automatic``
    marks a movie or show that nobody asked to delete by hand.
    """
    requested_at = requested_at or datetime.now(UTC).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )
    root = local_library.library_root()
    db.executemany(
        """INSERT INTO server_file_removals (user_id, receipt_domain, canonical_id, removal_id,
               relative_path, version, folder_id, outcome, requested_at, automatic)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                user_id,
                domain,
                str(canonical_id),
                removal_id,
                f.relpath,
                f.version,
                _folder_id(root / f.category),
                outcome,
                requested_at,
                int(automatic),
            )
            for f in files
        ],
    )


def keep_files(db: sqlite3.Connection, canonical_id: object, *domains: str) -> None:
    """Forget deletions of one title that have not happened: its files stay.

    For whenever someone keeps a title or asks for it again. A finished movie or show that
    waits to be deleted is kept as well, and a show may be fetched again. The caller commits.
    """
    keep_recorded(db, canonical_id, *domains)
    db.executemany(
        "DELETE FROM finished_title_removals WHERE canonical_id = ? AND kind = ?",
        [(str(canonical_id), domain) for domain in domains],
    )
    if "tv" in domains:
        db.execute(
            "DELETE FROM show_request_stops WHERE CAST(tmdb_id AS TEXT) = ?", (str(canonical_id),)
        )


def keep_recorded(db: sqlite3.Connection, canonical_id: object, *domains: str) -> None:
    """Keep the files that a running or unfinished deletion of a title wrote down."""
    db.execute(
        f"""UPDATE server_file_removals SET outcome = 'retained'
            WHERE canonical_id = ? AND receipt_domain IN ({",".join("?" for _ in domains)})
              AND removal_id IS NULL AND outcome IN ('pending', 'failed')""",
        (str(canonical_id), *domains),
    )


def was_kept(db: sqlite3.Connection, user_id: int, domain: str, canonical_id: object) -> bool:
    """Whether somebody kept the title after its files were written down to be deleted."""
    row = db.execute(
        """SELECT outcome FROM server_file_removals
           WHERE user_id = ? AND receipt_domain = ? AND canonical_id = ? AND removal_id IS NULL
           ORDER BY id DESC LIMIT 1""",
        (user_id, domain, str(canonical_id)),
    ).fetchone()
    return row is not None and row["outcome"] == "retained"


def call_off(
    db: sqlite3.Connection, user_id: int, domain: str, canonical_id: object, *, automatic: bool
) -> None:
    """A deletion of a movie or show stopped partway: what it wrote down stays for now.

    Unlike ``keep_files`` this decides nothing about the title. An automatic run leaves alone
    what somebody asked to delete by hand. The caller commits.
    """
    if not automatic:
        keep_recorded(db, canonical_id, domain)
        return
    db.execute(
        """DELETE FROM server_file_removals
           WHERE user_id = ? AND receipt_domain = ? AND canonical_id = ? AND automatic = 1
             AND outcome IN ('pending', 'failed')""",
        (user_id, domain, str(canonical_id)),
    )


def keep_anime(db: sqlite3.Connection, monitor_id: int) -> None:
    """The same for an anime, whose own removal may still be open as well."""
    from omakase.plus.title_removal import keep_what_is_left

    keep_files(db, monitor_id, "anime", "anime_movie")
    keep_what_is_left(db, monitor_id)


def resume_anime(db: sqlite3.Connection, monitor_id: int) -> None:
    """An anime is asked for again: fetch it, and forget deletions that had not happened.

    A finished removal would keep it away for good, so its record goes. What was deleted
    stays on the Package Receipt. A removal that still waits for Plex is left alone.
    """
    # A request that is still on the list is a new wish from now on, not the one that ended.
    db.execute(
        """UPDATE for_you_requests SET created_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
           WHERE kind = 'anime' AND (user_id, title_id) = (
                 SELECT user_id, anilist_id FROM media_monitors WHERE id = :id)
             AND (EXISTS (SELECT 1 FROM anime_request_stops WHERE monitor_id = :id)
                  OR EXISTS (SELECT 1 FROM media_title_removals
                             WHERE monitor_id = :id AND status = 'complete'))""",
        {"id": monitor_id},
    )
    db.execute("DELETE FROM anime_request_stops WHERE monitor_id = ?", (monitor_id,))
    keep_anime(db, monitor_id)
    db.execute(
        "DELETE FROM media_title_removals WHERE monitor_id = ? AND status = 'complete'",
        (monitor_id,),
    )
    # A deleted copy may be fetched again, and says nothing about what is there now.
    db.execute(
        """UPDATE media_assets
           SET usable_coverage_json = '[]', inventory_fingerprint = '',
               inventory_verified_at = NULL, progress = 0, created_at = datetime('now')
           WHERE monitor_id = ? AND status = 'removed'""",
        (monitor_id,),
    )
    # A copy that was kept is checked again at the next look, and used if it is still there.
    db.execute(
        """UPDATE media_assets SET status = 'error', last_error = ''
           WHERE monitor_id = ? AND status = 'quarantined'
             AND last_error = 'USER_REMOVAL_REQUESTED'""",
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
        # An empty folder that is not the one the file was in means its disk is not there.
        if _folder_id(root / category) != row["folder_id"] and not any(
            not child.name.startswith(".") for child in (root / category).iterdir()
        ):
            return "pending", "The library folder is empty, so its disk may not be connected."
        return "deleted", ""
    stat = path.stat()
    version = hashlib.sha256(
        f"{row['relative_path']}:{stat.st_size}:{stat.st_mtime_ns}".encode()
    ).hexdigest()
    if version != row["version"]:
        return "retained", ""  # another file took its place since it was asked for
    domain, title = row["receipt_domain"], row["canonical_id"]
    if domain.startswith("anime"):
        monitor = db.execute(
            "SELECT anilist_id FROM media_monitors WHERE id = ?", (title,)
        ).fetchone()
        domain, title = "anime", monitor[0] if monitor else ""
    if watched_by_another(
        db,
        row["user_id"],
        files=[(row["relative_path"], version)],
        domain=domain,
        canonical_id=title,
    ):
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
    titles: Iterable[tuple[str, object]] | None = None,
) -> tuple[int, list[str]]:
    """Delete what one removal recorded and has not finished. Safe to run again.

    ``removal_id=None`` covers the files recorded for deleted requests, narrowed by
    ``titles`` of (domain, canonical id). Returns how many files were deleted and what
    went wrong. Commits.
    """
    wanted = None if titles is None else {(domain, str(key)) for domain, key in titles}
    rows = db.execute(
        "SELECT * FROM server_file_removals WHERE outcome IN ('pending', 'failed') "
        "AND removal_id IS ? ORDER BY id",
        (removal_id,),
    ).fetchall()
    cutoff = datetime.fromtimestamp(time.time() - _STILL_RUNNING_SECONDS, UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    deleted = 0
    errors: list[str] = []
    for row in rows:
        if wanted is not None:
            if (row["receipt_domain"], row["canonical_id"]) not in wanted:
                continue
        elif row["receipt_domain"] in {"movie", "tv"} and row["requested_at"] > cutoff:
            continue
        elif row["automatic"]:  # cut off by a restart: it starts over and asks everything again
            db.execute("DELETE FROM server_file_removals WHERE id = ?", (row["id"],))
            db.commit()
            continue
        now = db.execute(
            "SELECT outcome FROM server_file_removals WHERE id = ?", (row["id"],)
        ).fetchone()
        if now is None or now[0] not in {"pending", "failed"}:
            continue  # someone kept the title in the meantime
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
               WHERE user_id = ? AND receipt_domain = ? AND canonical_id = ?
                 AND requested_at = ? AND outcome NOT IN ('deleted', 'unclear')""",
            (row["user_id"], row["receipt_domain"], row["canonical_id"], row["requested_at"]),
        ).fetchone():
            package_receipts.mark_deleted(
                db,
                row["user_id"],
                row["receipt_domain"],
                [row["canonical_id"]],
                deleted_at=row["requested_at"],
            )
        db.commit()
    return deleted, errors
