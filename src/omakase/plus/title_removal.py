"""Proof-ordered user removal from Plex publication and media providers."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any

from omakase.plus import server_files
from omakase.plus.manifest import validate_curator_receipt
from omakase.plus.master_key import paused_accounts, require_readable_connections
from omakase.plus.media_store import record_sync_run
from omakase.plus.providers import playback as playback_providers


class TitleRemovalError(ValueError):
    """A title cannot safely enter the user-requested removal workflow."""


def _timestamp(value: str, field: str) -> str:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError) as exc:
        raise TitleRemovalError(f"{field} must be a canonical UTC timestamp") from exc
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise TitleRemovalError(f"{field} must be a canonical UTC timestamp")
    return value


def _removal_context(
    db: sqlite3.Connection,
    *,
    user_id: int,
    monitor_id: int,
) -> tuple[sqlite3.Row, list[sqlite3.Row], bool]:
    monitor = db.execute(
        """SELECT id, user_id, anilist_id, season_number, title, format
           FROM media_monitors WHERE id = ? AND user_id = ?""",
        (monitor_id, user_id),
    ).fetchone()
    if monitor is None:
        raise TitleRemovalError("Media title not found")
    shared = (
        db.execute(
            """SELECT 1
               FROM media_monitors AS other
               JOIN media_assets AS asset ON asset.monitor_id = other.id
               WHERE other.id <> ?
                 AND other.anilist_id = ?
                 AND other.season_number IS ?
                 AND NOT EXISTS (SELECT 1 FROM media_title_removals r
                     WHERE r.monitor_id = other.id)
                 AND asset.status = 'downloaded'
                 AND asset.inventory_verified_at IS NOT NULL
                 AND asset.usable_coverage_json <> '[]'
               LIMIT 1""",
            (monitor_id, monitor["anilist_id"], monitor["season_number"]),
        ).fetchone()
        is not None
    )
    assets = db.execute(
        """SELECT asset.id, asset.provider_asset_id, asset.storage_locator, asset.ownership,
                  asset.provenance, asset.shared_reference_count,
                  COALESCE(provider.kind, 'realdebrid') AS provider_kind
           FROM media_assets AS asset
           LEFT JOIN media_providers AS provider ON provider.id = asset.provider_id
           WHERE asset.monitor_id = ?
           ORDER BY asset.id""",
        (monitor_id,),
    ).fetchall()
    return monitor, list(assets), shared


def _household_removal_guard(db, monitor):
    from omakase.plus import households

    if not households.feature_enabled():
        return {"has_shared_references": False, "blocked": False}
    from omakase.plus.household_media import managed_removal_guard

    return managed_removal_guard(
        db,
        operational_owner_id=int(monitor["user_id"]),
        domain="anime",
        canonical_id=str(monitor["anilist_id"]),
        season=int(monitor["season_number"] or 0),
    )


def _household_removal_denied(db, monitor):
    guard = _household_removal_guard(db, monitor)
    return guard["has_shared_references"] or guard["blocked"]


_SERVER_PROVIDERS = {"qbittorrent", "local_import"}  # their files are on this server


_APP_NAMES = {"realdebrid": "Real-Debrid", "qbittorrent": "qBittorrent"}


def _held_by_another_app(provider: Any, asset: sqlite3.Row) -> bool:
    """Say whether this copy is in a different download app than the one that is asked."""
    asked = getattr(getattr(provider, "capabilities", None), "kind", None)
    return {asked, asset["provider_kind"]} == set(_APP_NAMES)


def _provider_deletion_eligible(asset: sqlite3.Row, *, owner: bool) -> bool:
    return (
        asset["provider_kind"] in ({"realdebrid"} | (_SERVER_PROVIDERS if owner else set()))
        and bool(asset["provider_asset_id"] or asset["storage_locator"])
        and asset["ownership"] == "monitor_owned"
        and asset["provenance"] == "omakase_created"
        and int(asset["shared_reference_count"]) == 0
    )


def _cloud_only_removal(db: sqlite3.Connection, user_id: int) -> bool:
    """Return True when playback uses Real-Debrid directly and Plex is not linked."""
    selection = playback_providers.select(db, user_id)
    return selection.cloud_route and not playback_providers.plex_linked(db, user_id)


def _local_only_removal(db: sqlite3.Connection, user_id: int) -> bool:
    """Return True when playback uses local storage directly without Plex."""
    selection = playback_providers.select(db, user_id)
    return bool(getattr(selection, "local_route", False)) and not playback_providers.plex_linked(
        db, user_id
    )


_NO_PLEX = "cloud-only"  # stands where a removal from Plex keeps the run that proved it
_LOCAL_RECEIPT = "Local files removed with Package Receipt saved"
# Earlier versions stored these without checking whether there were local files or copies.
_UNPROVEN_RECEIPTS = {
    _LOCAL_RECEIPT,
    "Removed from Plex and eligible Real-Debrid media deleted",
    "Plex removal is complete; Real-Debrid deletion will retry",
}


def _source_name(kinds: set[str]) -> str:
    """Name where copies come from, as far as one name fits all of them."""
    return "Real-Debrid" if kinds <= {"realdebrid"} else "source"


def _deleted_local_files(db: sqlite3.Connection, removal: sqlite3.Row) -> set[str]:
    """Return the local files that the Package Receipt of one removal names."""
    rows = db.execute(
        """SELECT file.relative_path FROM package_receipts AS receipt
           JOIN package_receipt_files AS file ON file.receipt_id = receipt.id
           WHERE receipt.user_id = ? AND receipt.domain IN ('anime', 'anime_movie')
             AND receipt.canonical_id = ? AND receipt.deleted_at = ?""",
        (removal["user_id"], str(removal["monitor_id"]), removal["requested_at"]),
    )
    return {str(row[0]) for row in rows}


def _recorded_outcome(db: sqlite3.Connection, removal: sqlite3.Row) -> dict[str, Any]:
    """Collect what one removal really did, from what was recorded for each copy and file."""
    rows = db.execute(
        """SELECT outcome, provider_kind, provider_asset_id FROM media_title_removal_assets
           WHERE removal_id = ?""",
        (removal["id"],),
    ).fetchall()
    without_plex = removal["curator_run_id"] == _NO_PLEX
    recorded = db.execute(
        "SELECT relative_path, outcome FROM server_file_removals WHERE removal_id = ?",
        (removal["id"],),
    ).fetchall()
    local = dict.fromkeys(("deleted", "failed", "pending", "retained"), 0)
    for row in recorded:  # an unclear file is one that stays
        local["retained" if row["outcome"] == "unclear" else row["outcome"]] += 1
    waiting = local["failed"] + local["pending"]
    if recorded:
        files = {str(r["relative_path"]) for r in recorded if r["outcome"] == "deleted"}
    else:
        files = _deleted_local_files(db, removal) if without_plex else set()
    if recorded:
        local_files = bool(local["deleted"]) and not waiting
    elif not without_plex:
        local_files = False
    elif not rows:  # only a removal from local storage can be requested without a copy
        local_files = True
    elif removal["detail"] in _UNPROVEN_RECEIPTS:
        local_files = bool(files)
    else:
        local_files = str(removal["detail"]).startswith(_LOCAL_RECEIPT)
    copies = dict.fromkeys(("deleted", "failed", "pending", "retained"), 0)
    kept_by, handled_by = set(), set()
    for row in rows:
        outcome = "deleted" if row["outcome"] == "absent" else row["outcome"]
        if (
            (local_files or recorded)
            and row["provider_kind"] == "local_import"
            and row["provider_asset_id"] in files
        ):
            continue  # an imported copy that is one of the deleted files
        copies[outcome] += 1
        (kept_by if outcome == "retained" else handled_by).add(row["provider_kind"])
    return {
        **copies,
        "without_plex": without_plex,
        "local_files": local_files,
        "local_deleted": local["deleted"],
        "local_waiting": waiting,
        "local_kept": local["retained"],
        "kept_at": " at Real-Debrid" if kept_by == {"realdebrid"} else "",
        "source": _source_name(handled_by),
    }


def _receipt(done: dict[str, Any]) -> str:
    """Say what a removal did, never what it was meant to do."""
    lines = [] if done["without_plex"] else ["Removed from Plex."]
    if done["local_files"]:
        lines.append(f"{_LOCAL_RECEIPT}.")
    for total, what in (
        (0 if done["local_files"] else done["local_deleted"], "deleted"),
        (done["local_waiting"], "still to delete"),
        (done["local_kept"], "kept on this server"),
    ):
        if total:
            lines.append(f"{total} local file{'s' if total != 1 else ''} {what}.")
    for total, what in (
        (done["deleted"], "deleted"),
        (done["retained"], "kept" + done["kept_at"]),
        (done["failed"] + done["pending"], "still to delete"),
    ):
        if total:
            lines.append(f"{total} source item{'s' if total != 1 else ''} {what}.")
    return " ".join(lines)


def removal_outcome(db: sqlite3.Connection, removal_id: int) -> dict[str, Any]:
    """Describe a removal by what is really gone, whatever text was stored with it."""
    removal = db.execute(
        "SELECT * FROM media_title_removals WHERE id = ?", (removal_id,)
    ).fetchone()
    done = _recorded_outcome(db, removal)
    gone = done["deleted"] or done["local_files"] or done["local_deleted"]
    nothing_deleted = (done["retained"] or done["local_kept"]) and not gone
    if done["local_waiting"] and not gone:
        label = "Removal not finished"
    elif removal["scope"] != "plex_only" and not nothing_deleted:
        label = "Media removed"
    else:
        label = "Copy kept" if done["without_plex"] else "Removed from Plex"
    # Receipts written by earlier versions claimed a deletion in every case.
    ran = removal["scope"] == "plex_and_provider" and removal["status"] in {
        "complete",
        "provider_failed",
    }
    return {**done, "label": label, "detail": _receipt(done) if ran else str(removal["detail"])}


def title_removal_preview(
    db: sqlite3.Connection,
    *,
    user_id: int,
    monitor_id: int,
) -> dict[str, Any]:
    """Describe exactly what one title removal may delete and retain."""
    monitor, assets, shared = _removal_context(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
    )
    household_guard = _household_removal_guard(db, monitor)
    owner = server_files.may_delete(db, user_id)
    eligible = [asset for asset in assets if _provider_deletion_eligible(asset, owner=owner)]
    server_count = unclear_count = 0
    if _local_only_removal(db, user_id):
        from omakase.plus import local_library

        files, unclear = local_library.local_anime_deletion(db, user_id, monitor_id)
        server_count, unclear_count = len(files), len(unclear)
    local_count = server_count if owner else 0
    existing = db.execute(
        """SELECT id, status, scope FROM media_title_removals
           WHERE monitor_id = ? AND user_id = ? ORDER BY id DESC LIMIT 1""",
        (monitor_id, user_id),
    ).fetchone()
    progress = None
    if existing is not None:
        done = removal_outcome(db, existing["id"])
        progress = {
            "status": str(existing["status"]),
            "scope": str(existing["scope"]),
            "detail": done["detail"],
            "without_plex": done["without_plex"],
            "local_files": done["local_files"],
            "deleted_count": done["deleted"],
            "failed_count": done["failed"],
            "pending_count": done["pending"] + done["local_waiting"],
            "retained_count": done["retained"],
            "kept_at": done["kept_at"],
            "source": done["source"],
        }
    blocked = shared or household_guard["has_shared_references"] or household_guard["blocked"]
    # Without Plex nothing is unpublished, so there has to be a file or a copy to delete.
    without_plex = _cloud_only_removal(db, user_id) or _local_only_removal(db, user_id)
    return {
        "may_delete_files": owner,
        "server_file_count": server_count,
        "unclear_file_count": unclear_count,
        "can_delete_media": not blocked
        and bool(local_count or eligible or (assets and not without_plex)),
        "monitor_id": int(monitor["id"]),
        "title": str(monitor["title"]),
        "anilist_id": int(monitor["anilist_id"]),
        "season_number": monitor["season_number"],
        "asset_count": max(len(assets), local_count),
        "local_file_count": local_count,
        "eligible_provider_count": len(eligible),
        "retained_asset_count": len(assets) - len(eligible),
        "source": _source_name({asset["provider_kind"] for asset in eligible}),
        "shared_plex_title": shared,
        "household_blocked": household_guard["has_shared_references"] or household_guard["blocked"],
        "local_only": _local_only_removal(db, user_id),
        "cloud_only": _cloud_only_removal(db, user_id) or _local_only_removal(db, user_id),
        "progress": progress,
    }


def _bulk_monitor_ids(monitor_ids: object) -> tuple[int, ...]:
    if isinstance(monitor_ids, (str, bytes)):
        raise TitleRemovalError("monitor_ids must be a collection of title ids")
    try:
        submitted = list(monitor_ids)
    except TypeError as exc:
        raise TitleRemovalError("monitor_ids must be a collection of title ids") from exc
    if len(submitted) > 100:
        raise TitleRemovalError("Select no more than 100 completed titles")
    normalized: list[int] = []
    seen: set[int] = set()
    for value in submitted:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise TitleRemovalError("Every selected title id must be a positive integer")
        if value not in seen:
            seen.add(value)
            normalized.append(value)
    return tuple(normalized)


def bulk_title_removal_preview(
    db: sqlite3.Connection,
    *,
    user_id: int,
    monitor_ids: object,
) -> dict[str, Any]:
    """Classify completed owner titles through the existing removal preview."""
    normalized_ids = _bulk_monitor_ids(monitor_ids)
    eligible: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for monitor_id in normalized_ids:
        identity = db.execute(
            """SELECT monitor.title, entry.status AS watch_status
               FROM media_monitors AS monitor
               LEFT JOIN watch_entries AS entry
                 ON entry.monitor_id = monitor.id AND entry.user_id = monitor.user_id
               WHERE monitor.id = ? AND monitor.user_id = ?""",
            (monitor_id, user_id),
        ).fetchone()
        if identity is None:
            blocked.append({"monitor_id": monitor_id, "reason": "Media title not found"})
            continue
        if identity["watch_status"] != "completed":
            blocked.append({"monitor_id": monitor_id, "reason": "Title is not completed"})
            continue
        preview = title_removal_preview(
            db,
            user_id=user_id,
            monitor_id=monitor_id,
        )
        if preview["shared_plex_title"]:
            blocked.append({"monitor_id": monitor_id, "reason": "Shared Plex title"})
            continue
        unclear = preview["unclear_file_count"] and not preview["server_file_count"]
        if unclear and preview["may_delete_files"]:
            reason = server_files.unclear_anime(preview["anilist_id"])
            blocked.append({"monitor_id": monitor_id, "reason": reason})
            continue
        if preview["eligible_provider_count"] <= 0 and not preview["local_file_count"]:
            reason = (
                server_files.NOT_OWNER
                if preview["server_file_count"]
                else "No eligible Real-Debrid media"
            )
            blocked.append({"monitor_id": monitor_id, "reason": reason})
            continue
        existing = db.execute(
            """SELECT id, status FROM media_title_removals
               WHERE monitor_id = ? AND status <> 'complete'
               ORDER BY id DESC LIMIT 1""",
            (monitor_id,),
        ).fetchone()
        eligible.append(
            {
                **preview,
                "existing_removal_id": int(existing["id"]) if existing is not None else None,
                "existing_removal_status": (
                    str(existing["status"]) if existing is not None else ""
                ),
            }
        )
    eligible_ids = tuple(int(item["monitor_id"]) for item in eligible)
    return {
        "requested_count": len(normalized_ids),
        "requested_ids": normalized_ids,
        "eligible_ids": eligible_ids,
        "eligible": tuple(eligible),
        "blocked": tuple(blocked),
        "source": "source"
        if any(item["source"] == "source" for item in eligible)
        else "Real-Debrid",
        "local_only": _local_only_removal(db, user_id),
        "cloud_only": _cloud_only_removal(db, user_id) or _local_only_removal(db, user_id),
        "confirmation": f"REMOVE {len(eligible_ids)} COMPLETED TITLES",
    }


def request_bulk_title_removal(
    db: sqlite3.Connection,
    *,
    user_id: int,
    monitor_ids: object,
    confirmation: str,
    requested_at: str,
) -> dict[str, Any]:
    """Open independent Plex-first removals and preserve per-title results."""
    requested_at = _timestamp(requested_at, "requested_at")
    preview = bulk_title_removal_preview(
        db,
        user_id=user_id,
        monitor_ids=monitor_ids,
    )
    if not preview["eligible_ids"]:
        raise TitleRemovalError("No eligible completed titles were selected")
    if confirmation.strip() != preview["confirmation"]:
        raise TitleRemovalError(f"Type the exact batch confirmation: {preview['confirmation']}")
    results: list[dict[str, Any]] = []
    requested_count = 0
    failed_count = 0
    for item in preview["eligible"]:
        try:
            receipt = request_title_removal(
                db,
                user_id=user_id,
                monitor_id=int(item["monitor_id"]),
                confirmation=str(item["title"]),
                requested_at=requested_at,
            )
        except TitleRemovalError as exc:
            failed_count += 1
            results.append(
                {
                    "monitor_id": int(item["monitor_id"]),
                    "title": str(item["title"]),
                    "status": "failed",
                    "detail": str(exc)[:240],
                    "idempotent": False,
                }
            )
            continue
        requested_count += 1
        results.append(
            {
                "monitor_id": int(item["monitor_id"]),
                "title": str(item["title"]),
                "removal_id": int(receipt["id"]),
                "status": str(receipt["status"]),
                "detail": "Removal already open" if receipt["idempotent"] else "Removal requested",
                "idempotent": bool(receipt["idempotent"]),
            }
        )
    return {
        "requested": requested_count,
        "failed": failed_count,
        "blocked": preview["blocked"],
        "results": tuple(results),
    }


def request_title_removal(
    db, *, user_id, monitor_id, confirmation, requested_at, scope="plex_and_provider", commit=True
):
    """Existing removal pipeline with a serialized, default-gated shared-resource fence."""
    from omakase.plus import households

    if not households.feature_enabled():
        return _request_title_removal_impl(
            db,
            user_id=user_id,
            monitor_id=monitor_id,
            confirmation=confirmation,
            requested_at=requested_at,
            scope=scope,
            commit=commit,
        )
    started = not db.in_transaction
    if started:
        db.execute("BEGIN IMMEDIATE")
    else:
        # Acquire the SQLite writer fence before checking references in an outer batch.
        db.execute(
            "UPDATE media_monitors SET id=id WHERE id=? AND user_id=?", (monitor_id, user_id)
        )
    try:
        monitor, _, _ = _removal_context(db, user_id=user_id, monitor_id=monitor_id)
        if _household_removal_denied(db, monitor):
            raise TitleRemovalError(
                "Shared media must stay available. Remove its library membership instead; physical files and personal history are retained."
            )
        return _request_title_removal_impl(
            db,
            user_id=user_id,
            monitor_id=monitor_id,
            confirmation=confirmation,
            requested_at=requested_at,
            scope=scope,
            commit=commit,
        )
    except Exception:
        if started:
            db.rollback()
        raise


def _request_title_removal_impl(
    db: sqlite3.Connection,
    *,
    user_id: int,
    monitor_id: int,
    confirmation: str,
    requested_at: str,
    scope: str = "plex_and_provider",
    commit: bool = True,
) -> dict[str, Any]:
    """Unpublish one owner-scoped title and stage provider deletion after Plex proof."""
    requested_at = _timestamp(requested_at, "requested_at")
    monitor, assets, shared = _removal_context(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
    )
    if scope not in {"plex_only", "plex_and_provider"}:
        raise TitleRemovalError("Invalid removal scope")
    title = str(monitor["title"])
    if confirmation.strip() != title:
        raise TitleRemovalError("Type the exact title to confirm removal")
    if shared and scope != "plex_only":
        raise TitleRemovalError("This is a shared Plex title and cannot be removed here")
    # What is deleted, and where, follows from the saved playback source. An open removal waits too.
    require_readable_connections(db, user_id)
    existing = db.execute(
        """SELECT id, status, scope FROM media_title_removals
           WHERE monitor_id = ? AND status <> 'complete'""",
        (monitor_id,),
    ).fetchone()
    if existing is not None:
        if existing["scope"] != scope:
            raise TitleRemovalError("A removal with a different scope is already open")
        status = existing["status"]
        if commit:  # asking again retries the files that are still there
            db.commit()
            status = _finish_local_files(db, int(existing["id"]), status)
        return {"id": int(existing["id"]), "status": status, "idempotent": True}

    from omakase.plus import local_library, package_receipts

    owner = server_files.may_delete(db, user_id)
    local_only = _local_only_removal(db, user_id) and scope == "plex_and_provider"
    found: list = []
    unclear: list = []
    if local_only:
        found, unclear = local_library.local_anime_deletion(db, user_id, monitor_id)
    local_eps = found if owner else []
    if owner and unclear and not found and commit:
        raise TitleRemovalError(server_files.unclear_anime(monitor["anilist_id"]))
    if not assets and not local_eps and scope != "plex_only":
        if found:
            raise TitleRemovalError(
                f"{server_files.NOT_OWNER} You can still remove this title from your list."
            )
        raise TitleRemovalError("This title has no media to remove")
    on_server = local_eps or any(
        asset["provider_kind"] in _SERVER_PROVIDERS
        and _provider_deletion_eligible(asset, owner=owner)
        for asset in assets
    )
    # An automatic cleanup is not refused: its files wait until nobody is watching.
    if commit and on_server and scope == "plex_and_provider":
        if server_files.watched_by_another(
            db,
            user_id,
            files=[(f.relpath, f.version) for f in local_eps],
            domain="anime",
            canonical_id=monitor["anilist_id"],
        ):
            raise TitleRemovalError(server_files.IN_USE)

    # Always preserve a Package Receipt snapshot before unlinking or removing provider items.
    domain = "anime_movie" if str(monitor["format"] or "").upper() == "MOVIE" else "anime"
    package_receipts.snapshot_before_delete(
        db,
        user_id=user_id,
        domain=domain,
        canonical_id=str(monitor_id),
        monitor_id=monitor_id,
        title=title,
        season_number=int(monitor["season_number"] or 0),
        local_files=tuple(local_eps),
        now=requested_at,
        commit=commit,
    )

    try:
        cloud_only = (
            _cloud_only_removal(db, user_id) or local_only
        ) and scope == "plex_and_provider"
        if cloud_only:
            detail_msg = (
                "Local files are waiting to be deleted"
                if local_eps
                else "Real-Debrid media cleanup queued"
            )
            cursor = db.execute(
                """INSERT INTO media_title_removals
                   (user_id, monitor_id, anilist_id, season_number, title, requested_at,
                    status, curator_run_id, plex_removed_at, detail, scope)
                   VALUES (?, ?, ?, ?, ?, ?, 'plex_removed', ?, ?, ?, ?)""",
                (
                    user_id,
                    monitor_id,
                    monitor["anilist_id"],
                    monitor["season_number"],
                    title,
                    requested_at,
                    _NO_PLEX,
                    requested_at,
                    detail_msg,
                    scope,
                ),
            )
        else:
            cursor = db.execute(
                """INSERT INTO media_title_removals
                   (user_id, monitor_id, anilist_id, season_number, title, requested_at,
                    status, detail, scope)
                   VALUES (?, ?, ?, ?, ?, ?, 'awaiting_plex', ?, ?)""",
                (
                    user_id,
                    monitor_id,
                    monitor["anilist_id"],
                    monitor["season_number"],
                    title,
                    requested_at,
                    (
                        "Owner publication withdrawn; shared Plex title remains until other owners withdraw"
                        if shared
                        else "Waiting for a converged Plex curator receipt"
                    ),
                    scope,
                ),
            )
        removal_id = int(cursor.lastrowid)
        # Written with the removal and committed with it, before any file is touched.
        for files, outcome in ((local_eps, "pending"), (unclear if owner else [], "unclear")):
            server_files.record(
                db,
                user_id=user_id,
                domain=domain,
                canonical_id=monitor_id,
                removal_id=removal_id,
                files=files,
                requested_at=requested_at,
                outcome=outcome,
            )
        # An automatic cleanup that was blocked or still waits is settled now. Left in the queue,
        # it would delete a copy that is downloaded again later.
        db.execute("DELETE FROM completion_plex_cleanup_blocks WHERE monitor_id = ?", (monitor_id,))
        db.execute("DELETE FROM deferred_completion_cleanup WHERE monitor_id = ?", (monitor_id,))
        for asset in assets:
            eligible = scope == "plex_and_provider" and _provider_deletion_eligible(
                asset, owner=owner
            )
            db.execute(
                """INSERT INTO media_title_removal_assets
                   (removal_id, asset_id, provider_kind, provider_asset_id, outcome, detail)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    removal_id,
                    asset["id"],
                    asset["provider_kind"],
                    asset["provider_asset_id"],
                    "pending" if eligible else "retained",
                    (
                        "Eligible Omakase-owned Real-Debrid media"
                        if eligible
                        else (
                            "Provider/source media retained by Plex-only scope"
                            if scope == "plex_only"
                            else "Retained because the asset is not an unshared Omakase-owned RD item"
                        )
                    ),
                ),
            )
        db.execute(
            """UPDATE media_monitors
               SET active = 0, next_check_at = NULL,
                   last_result = ?,
                   updated_at = datetime('now')
               WHERE id = ? AND user_id = ?""",
            (
                "USER_REMOVAL_PROVIDER_QUEUED" if cloud_only else "USER_REMOVAL_AWAITING_PLEX",
                monitor_id,
                user_id,
            ),
        )
        if scope == "plex_and_provider":
            db.execute(
                """UPDATE media_assets
               SET status = 'quarantined', last_error = 'USER_REMOVAL_REQUESTED',
                   updated_at = datetime('now')
               WHERE monitor_id = ?""",
                (monitor_id,),
            )
        record_sync_run(
            db,
            monitor_id=monitor_id,
            outcome="removal_requested",
            detail=(
                "User requested Real-Debrid provider deletion"
                if cloud_only
                else (
                    "Plex-only unpublish; provider/source media retained"
                    if scope == "plex_only"
                    else "User requested Plex unpublish before provider deletion"
                )
            ),
            completed_at=requested_at,
        )
        if commit:
            db.commit()
    except Exception:
        if commit:
            db.rollback()
        raise
    status = "plex_removed" if cloud_only else "awaiting_plex"
    if commit:
        status = _finish_local_files(db, removal_id, status)
    return {"id": removal_id, "status": status, "idempotent": False}


def _finish_local_files(db: sqlite3.Connection, removal_id: int, status: str) -> str:
    """Delete the files a removal recorded. A failure stays open and is retried."""
    if not db.execute(
        "SELECT 1 FROM server_file_removals WHERE removal_id = ?", (removal_id,)
    ).fetchone():
        return status
    _, errors = server_files.finish(db, removal_id=removal_id)
    detail = _outcome_text(db, removal_id)
    if errors:
        status = "provider_failed"
    db.execute(
        "UPDATE media_title_removals SET status = ?, detail = ? WHERE id = ?",
        (status, detail, removal_id),
    )
    db.commit()
    if errors:
        raise TitleRemovalError(f"{'; '.join(errors)} Omakase will try again.")
    return status


def keep_what_is_left(db: sqlite3.Connection, monitor_id: int) -> None:
    """Close an open removal: what it has not deleted yet stays. The caller commits.

    One that still waits for Plex stays open for that step, with nothing left to delete.
    An automatic cleanup that waits is called off as well.
    """
    db.execute("DELETE FROM completion_plex_cleanup_blocks WHERE monitor_id = ?", (monitor_id,))
    db.execute("DELETE FROM deferred_completion_cleanup WHERE monitor_id = ?", (monitor_id,))
    for removal in db.execute(
        "SELECT id, status FROM media_title_removals WHERE monitor_id = ? AND status <> 'complete'",
        (monitor_id,),
    ).fetchall():
        db.execute(
            """UPDATE server_file_removals SET outcome = 'retained'
               WHERE removal_id = ? AND outcome IN ('pending', 'failed')""",
            (removal["id"],),
        )
        db.execute(
            """UPDATE media_title_removal_assets
               SET outcome = 'retained', detail = 'Kept: the title was wanted after all'
               WHERE removal_id = ? AND outcome IN ('pending', 'failed')""",
            (removal["id"],),
        )
        if removal["status"] != "awaiting_plex":
            db.execute(
                """UPDATE media_title_removals SET status = 'complete', detail = ?,
                       completed_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                   WHERE id = ?""",
                (_outcome_text(db, removal["id"]), removal["id"]),
            )


def _still_to_delete(db: sqlite3.Connection, asset_id: int) -> bool:
    """Someone can keep the title while a cleanup is already going through its copies."""
    row = db.execute(
        "SELECT outcome FROM media_title_removal_assets WHERE id = ?", (asset_id,)
    ).fetchone()
    return row is not None and row[0] in {"pending", "failed"}


def _outcome_text(db: sqlite3.Connection, removal_id: int) -> str:
    removal = db.execute(
        "SELECT * FROM media_title_removals WHERE id = ?", (removal_id,)
    ).fetchone()
    return _receipt(_recorded_outcome(db, removal))


def _native_plex_absence_proved(
    db: sqlite3.Connection, removal: sqlite3.Row, receipt: Any
) -> str | None:
    # Import locally: plex_sync ingests watch events, which can request removals.
    from omakase.plus.watch.plex_sync import PlexSnapshotItem, _monitor_matches

    monitor = db.execute(
        "SELECT * FROM media_monitors WHERE id = ?", (removal["monitor_id"],)
    ).fetchone()
    if monitor is None or monitor["format"] not in {
        "TV",
        "TV_SHORT",
        "ONA",
        "OVA",
        "MOVIE",
        "SPECIAL",
    }:
        return None
    season = int(monitor["season_number"] or 0)
    if (monitor["format"] == "MOVIE") != (season == 0):
        return None
    snapshot = db.execute(
        """SELECT * FROM plex_library_snapshots ORDER BY generated_at DESC, id DESC LIMIT 1"""
    ).fetchone()
    if snapshot is None or (
        snapshot["generated_at"] < max(removal["requested_at"], receipt["completed_at"])
        or snapshot["received_at"] < snapshot["generated_at"]
    ):
        return None
    items = db.execute(
        "SELECT * FROM plex_library_items WHERE snapshot_id = ?", (snapshot["id"],)
    ).fetchall()
    if len(items) != snapshot["item_count"]:
        return None
    for item in items:
        candidate = PlexSnapshotItem(
            rating_key=item["rating_key"],
            section=item["section"],
            media_type=item["media_type"],
            title=item["title"],
            season_number=item["season_number"],
            episode_total=item["episode_total"],
            watched_through=item["watched_through"],
            last_viewed_at=item["last_viewed_at"],
            canonical_title=item["canonical_title"],
            managed_paths=tuple(tuple(ref) for ref in json.loads(item["managed_paths_json"]))
            if item["managed_paths_json"] is not None
            else None,
            path_identity_complete=bool(item["path_identity_complete"])
            if item["path_identity_complete"] is not None
            else None,
        )
        if candidate.managed_paths and (monitor["title"], season) in candidate.managed_paths:
            return None
        # Any exact-season native match blocks proof, including section/type ambiguity.
        if _monitor_matches(candidate, monitor):
            return None

        if _monitor_matches(
            replace(
                candidate, canonical_title=None, managed_paths=None, path_identity_complete=None
            ),
            monitor,
        ):
            return None
        expected_type = "movie" if monitor["format"] == "MOVIE" else "show"
        if candidate.media_type == expected_type and candidate.path_identity_complete is not True:
            return None
    return str(snapshot["generated_at"])


def confirm_plex_removals(db: sqlite3.Connection, receipt: Any) -> tuple[int, ...]:
    """Unlock provider deletion only after a later converged receipt omits the title."""
    receipt = validate_curator_receipt(receipt)
    if receipt["mode"] != "live" or not receipt["topology_converged"]:
        return ()
    if any(error["anilist_id"] is None for error in receipt["errors"]):
        return ()
    covered = {
        (int(item["anilist_id"]), item["season_number"]) for item in receipt["title_coverage"]
    }
    errored_ids = {
        int(item["anilist_id"]) for item in receipt["errors"] if item["anilist_id"] is not None
    }
    confirmed: list[int] = []
    rows = db.execute(
        """SELECT * FROM media_title_removals
           WHERE status = 'awaiting_plex' ORDER BY id"""
    ).fetchall()
    for row in rows:
        monitor = db.execute(
            "SELECT id,user_id,anilist_id,season_number FROM media_monitors WHERE id=? AND user_id=?",
            (row["monitor_id"], row["user_id"]),
        ).fetchone()
        if monitor is None or _household_removal_denied(db, monitor):
            continue
        key = (int(row["anilist_id"]), row["season_number"])
        if (
            receipt["manifest_generated_at"] <= row["requested_at"]
            or receipt["completed_at"] < row["requested_at"]
            or key in covered
            or int(row["anilist_id"]) in errored_ids
        ):
            continue
        if row["scope"] == "plex_only":
            native_proved_at = _native_plex_absence_proved(db, row, receipt)
            if native_proved_at is None:
                db.execute(
                    """UPDATE media_title_removals SET detail =
                       'Waiting for a fresh native Plex snapshot proving the exact season/movie absent'
                       WHERE id = ?""",
                    (row["id"],),
                )
                continue
            db.execute(
                """UPDATE media_title_removals
                   SET status = 'complete', curator_run_id = ?, plex_removed_at = ?,
                       completed_at = ?, detail = 'Plex absence proved; provider/source media retained'
                   WHERE id = ? AND status = 'awaiting_plex'""",
                (receipt["run_id"], native_proved_at, native_proved_at, row["id"]),
            )
            db.execute(
                """UPDATE media_monitors SET last_result = 'USER_REMOVAL_COMPLETE'
                   WHERE id = ?""",
                (row["monitor_id"],),
            )
            confirmed.append(int(row["id"]))
            continue
        cursor = db.execute(
            """UPDATE media_title_removals
               SET status = 'plex_removed', curator_run_id = ?, plex_removed_at = ?,
                   detail = 'Plex curator proved the title absent'
               WHERE id = ? AND status = 'awaiting_plex'""",
            (receipt["run_id"], receipt["completed_at"], row["id"]),
        )
        if cursor.rowcount == 1:
            confirmed.append(int(row["id"]))
    db.commit()
    return tuple(confirmed)


async def process_provider_removals(
    db: sqlite3.Connection,
    *,
    provider_factory: Callable[[int], object],
    completed_at: str,
) -> int:
    """Idempotently delete confirmed, eligible RD items and retain all other assets.

    Accounts whose connections cannot be read wait: without the token a removal would be
    recorded as finished while its files are still there.
    """
    from omakase.plus import package_receipts

    completed_at = _timestamp(completed_at, "completed_at")
    server_files.finish(db)  # files of deleted requests that a restart or an error left
    removals = db.execute(
        """SELECT * FROM media_title_removals
           WHERE status IN ('plex_removed', 'provider_failed') AND scope = 'plex_and_provider'
             AND user_id NOT IN (SELECT value FROM json_each(?))
           ORDER BY id""",
        (json.dumps(paused_accounts(db)),),
    ).fetchall()
    processed = 0
    providers: dict[int, object] = {}
    for removal in removals:
        monitor = db.execute(
            "SELECT id,user_id,anilist_id,season_number,format FROM media_monitors "
            "WHERE id=? AND user_id=?",
            (removal["monitor_id"], removal["user_id"]),
        ).fetchone()
        if monitor is None or _household_removal_denied(db, monitor):
            continue
        effective_completed_at = max(completed_at, str(removal["plex_removed_at"]))
        user_id = int(removal["user_id"])
        owner = server_files.may_delete(db, user_id)
        server_files.finish(db, removal_id=int(removal["id"]))
        automatic = db.execute(
            "SELECT account_binding FROM completion_realdebrid_removals WHERE removal_id=?",
            (removal["id"],),
        ).fetchone()
        pending = db.execute(
            """SELECT * FROM media_title_removal_assets
               WHERE removal_id = ? AND outcome IN ('pending', 'failed')
               ORDER BY id""",
            (removal["id"],),
        ).fetchall()
        failed = False
        if pending:
            try:
                provider = providers.get(user_id)
                if provider is None and not automatic:
                    provider = provider_factory(user_id)
                    providers[user_id] = provider
            except Exception:
                provider = None
            for asset in pending:
                if not _still_to_delete(db, asset["id"]):
                    continue
                if (
                    asset["provider_kind"] not in {"realdebrid", "qbittorrent", "local_import"}
                    or not asset["provider_asset_id"]
                    or (asset["provider_kind"] in _SERVER_PROVIDERS and not owner)
                ):
                    db.execute(
                        """UPDATE media_title_removal_assets
                           SET outcome = 'retained', detail = 'Provider deletion is unsupported'
                           WHERE id = ?""",
                        (asset["id"],),
                    )
                    continue
                if asset["provider_kind"] in _SERVER_PROVIDERS and server_files.watched_by_another(
                    db, user_id, domain="anime", canonical_id=monitor["anilist_id"]
                ):
                    failed = True  # tried again once nobody is watching
                    continue
                if provider is None and not automatic:
                    failed = True
                    db.execute(
                        """UPDATE media_title_removal_assets
                           SET outcome = 'failed', detail = 'Download provider connection unavailable'
                           WHERE id = ?""",
                        (asset["id"],),
                    )
                    continue
                try:
                    if automatic:
                        outcome = await _remove_completed_realdebrid_asset(
                            db, removal, asset, automatic[0]
                        )
                        if outcome == "hold":
                            failed = True
                            continue
                        db.execute(
                            "UPDATE media_title_removal_assets SET outcome=?,detail=? WHERE id=?",
                            (outcome, _AUTOMATIC_DETAIL[outcome], asset["id"]),
                        )
                        failed = failed or outcome == "failed"
                        continue
                    if _held_by_another_app(provider, asset):
                        # The other app does not know this copy. Its "not found" is no deletion.
                        db.execute(
                            """UPDATE media_title_removal_assets
                               SET outcome = 'retained', detail = ? WHERE id = ?""",
                            (
                                f"Kept in {_APP_NAMES[asset['provider_kind']]}: "
                                "another download app is in use",
                                asset["id"],
                            ),
                        )
                        continue
                    item = await provider.get_item(str(asset["provider_asset_id"]))
                    if (
                        item is not None
                        and asset["provider_kind"] in _SERVER_PROVIDERS
                        and server_files.watched_by_another(
                            db, user_id, domain="anime", canonical_id=monitor["anilist_id"]
                        )
                    ):
                        failed = True
                        continue
                    if not _still_to_delete(db, asset["id"]):
                        continue
                    options = (
                        {"delete_files": True} if asset["provider_kind"] == "qbittorrent" else {}
                    )
                    deleted = item is None or await provider.delete_item(
                        str(asset["provider_asset_id"]), **options
                    )
                except Exception:
                    deleted = False
                    item = object()
                outcome = "absent" if item is None else ("deleted" if deleted else "failed")
                failed = failed or outcome == "failed"
                db.execute(
                    """UPDATE media_title_removal_assets
                       SET outcome = ?, detail = ?
                       WHERE id = ?""",
                    (
                        outcome,
                        (
                            "Provider item absent or deleted"
                            if outcome in {"absent", "deleted"}
                            else "Real-Debrid deletion failed"
                        ),
                        asset["id"],
                    ),
                )
                if outcome in {"absent", "deleted"}:
                    db.execute(
                        """UPDATE media_assets
                           SET status = 'removed', last_error = '', updated_at = datetime('now')
                           WHERE id = ?""",
                        (asset["asset_id"],),
                    )
        remaining = db.execute(
            """SELECT (SELECT COUNT(*) FROM media_title_removal_assets
                       WHERE removal_id = :id AND outcome IN ('pending', 'failed'))
                    + (SELECT COUNT(*) FROM server_file_removals
                       WHERE removal_id = :id AND outcome IN ('pending', 'failed'))""",
            {"id": removal["id"]},
        ).fetchone()[0]
        done = _recorded_outcome(db, removal)
        receipt = _receipt(done)
        if failed or remaining:
            db.execute(
                """UPDATE media_title_removals SET status = 'provider_failed', detail = ?
                   WHERE id = ?""",
                (receipt, removal["id"]),
            )
        else:
            db.execute(
                """UPDATE media_title_removals
                   SET status = 'complete', completed_at = ?, detail = ?
                   WHERE id = ?""",
                (effective_completed_at, receipt, removal["id"]),
            )
            if done["deleted"] or done["local_files"]:
                package_receipts.mark_deleted(
                    db,
                    user_id,
                    "anime_movie" if str(monitor["format"] or "").upper() == "MOVIE" else "anime",
                    [str(removal["monitor_id"])],
                    deleted_at=str(removal["requested_at"]),
                )
            db.execute(
                """UPDATE media_monitors
                   SET last_result = 'USER_REMOVAL_COMPLETE', updated_at = datetime('now')
                   WHERE id = ?""",
                (removal["monitor_id"],),
            )
            record_sync_run(
                db,
                monitor_id=int(removal["monitor_id"]),
                outcome="removal_complete",
                detail=receipt,
                completed_at=effective_completed_at,
            )
        db.commit()
        processed += 1
    return processed


_AUTOMATIC_DETAIL = {
    "deleted": "Verified automatic completion cleanup",
    "absent": "Verified automatic completion cleanup",
    "retained": "Kept: the automatic cleanup could not confirm that it may delete this copy",
    "failed": "Real-Debrid deletion failed",
}


async def _remove_completed_realdebrid_asset(db, removal, asset, binding):
    """Recheck the title, ownership, watch state, account, and media identity before deletion."""
    from omakase.plus.btih import normalize_btih
    from omakase.plus.completion_cleanup import has_active_playback_hold, remove_from_realdebrid
    from omakase.plus.debrid_library import account_binding, account_token
    from omakase.plus.realdebrid import RealDebridClient

    user_id, monitor_id = removal["user_id"], removal["monitor_id"]
    torrent_id = str(asset["provider_asset_id"])
    stored = db.execute(
        """SELECT a.torrent_hash FROM media_assets a JOIN media_monitors m ON m.id=a.monitor_id
           WHERE a.id=? AND m.id=? AND m.user_id=? AND a.provider_asset_id=?
             AND a.ownership='monitor_owned' AND a.provenance='omakase_created'
             AND a.shared_reference_count=0
             AND NOT EXISTS (
                 SELECT 1 FROM media_assets other WHERE other.monitor_id<>a.monitor_id
                   AND (other.provider_asset_id=a.provider_asset_id OR other.torrent_hash=a.torrent_hash)
                   AND other.status NOT IN ('removed','failed')
             )""",
        (asset["asset_id"], monitor_id, user_id, torrent_id),
    ).fetchone()
    if not stored or not (digest := normalize_btih(stored[0])):
        return "retained"

    def authorized():
        token = account_token(db, user_id)
        completed = db.execute(
            """SELECT 1 FROM watch_entries w JOIN media_monitors m ON m.id=w.monitor_id
               WHERE w.user_id=? AND w.monitor_id=? AND w.status='completed'
                 AND w.last_source IN ('manual','web_player','apple_tv')
                 AND m.keep_completed_in_plex=0""",
            (user_id, monitor_id),
        ).fetchone()
        return (
            token
            if completed
            and _still_to_delete(db, asset["id"])
            and remove_from_realdebrid(db, user_id=user_id)
            and account_binding(token) == binding
            else None
        )

    if not (token := authorized()):
        return "retained"
    if has_active_playback_hold(db, user_id=user_id, monitor_id=monitor_id):
        return "hold"
    client = RealDebridClient(token)
    item = await client.get_torrent(torrent_id, require_definite_absence=True)
    if item is None:
        return "absent"
    if item.id != torrent_id or normalize_btih(item.torrent_hash) != digest or not authorized():
        return "retained"
    if has_active_playback_hold(db, user_id=user_id, monitor_id=monitor_id):
        return "hold"
    return "deleted" if await client.delete_torrent(torrent_id, require_exact_id=True) else "failed"
