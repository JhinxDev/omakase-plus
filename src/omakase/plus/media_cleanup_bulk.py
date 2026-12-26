"""Deleting the copies of personal movies and TV shows, one title or many.

A title can have files on this server and copies at Real-Debrid. The review lists both, each
with its place, and the deletion takes both.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from omakase.plus import connections, local_library, package_receipts, server_files
from omakase.plus.debrid_catalog import (
    CatalogTitle,
    _alternates,
    _matches,
    _movie_matches_parts,
    _title_prefixes,
    _tokens,
)
from omakase.plus.debrid_library import (
    DebridLibraryError,
    account_binding,
    account_token,
    catalog_library,
)
from omakase.plus.household_media import personal_legacy_visible
from omakase.plus.radarr_sonarr import ArrError
from omakase.plus.realdebrid import RealDebridClient

Kind = Literal["movie", "tv"]
_IMDB = re.compile(r"tt[0-9]{7,10}\Z")
REAL_DEBRID = "Real-Debrid"
SERVER = "This server"
NOTHING_FOUND = "No copy was found that Omakase can delete."
_CONNECT = "Connect Real-Debrid in Settings to review removable copies."
_WATCHED_FIRST = {
    "movie": "Mark this movie as Watched before cleaning up its copy.",
    "tv": "Mark this TV show as Watched before cleaning up its copy.",
}
_PAGES = {
    "movie": {
        "kind_label": "movies",
        "back_href": "/plus/movies?view=completed",
        "back_label": "Back to watched movies",
        "execute_action": "/plus/movies/completed/cleanup/execute",
    },
    "tv": {
        "kind_label": "TV shows",
        "back_href": "/plus/tv?view=completed",
        "back_label": "Back to watched TV shows",
        "execute_action": "/plus/tv/completed/cleanup/execute",
    },
}


class MediaCleanupBulkError(ValueError):
    """Safe validation or ownership failure during bulk cleanup."""


def _personal_guard(db, scope, *, domain: Kind, canonical_id: str) -> None:
    if scope.kind != "personal" or scope.viewer_id != scope.operational_owner_id:
        raise MediaCleanupBulkError("Cleanup is only available from your personal library.")
    if not personal_legacy_visible(db, scope, domain=domain, canonical_id=canonical_id):
        raise MediaCleanupBulkError("Shared library titles cannot be removed from here.")


def _normalize_ids(kind: Kind, raw_ids: list[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in raw_ids:
        value = str(raw or "").strip()
        if not value or value in seen:
            continue
        if kind == "movie":
            if not _IMDB.fullmatch(value):
                raise MediaCleanupBulkError("Choose valid movies to clean up.")
        else:
            if not re.fullmatch(r"[1-9][0-9]{0,9}", value) or int(value) > 2**31 - 1:
                raise MediaCleanupBulkError("Choose valid TV shows to clean up.")
        seen.add(value)
        cleaned.append(value)
    if not cleaned:
        raise MediaCleanupBulkError("Select at least one watched title to clean up.")
    if len(cleaned) > 50:
        raise MediaCleanupBulkError("Select at most 50 titles at once.")
    return cleaned


def _size(size: int) -> str:
    return local_library.format_bytes(size) if size > 0 else ""


def _match_movie_torrents(torrents: dict, title: CatalogTitle) -> list[dict]:
    prefixes = _title_prefixes(title)
    matches = []
    for torrent_id, data in torrents.items():
        if not isinstance(data, dict) or data.get("status") != "downloaded":
            continue
        filename = str(data.get("filename") or "")
        parts = _tokens(filename)
        if not parts or not prefixes:
            continue
        first_matches = any(parts[: len(p)] == p for p in prefixes) or (
            title.year
            and len(parts) > 1
            and parts[0] == str(title.year)
            and any(parts[1 : 1 + len(p)] == p for p in prefixes)
        )
        if first_matches and _movie_matches_parts(parts, title):
            size = int(data.get("bytes") or 0)
            matches.append(
                {
                    "id": str(torrent_id),
                    "filename": filename,
                    "bytes": size,
                    "size_label": _size(size),
                    "place": REAL_DEBRID,
                }
            )
    return matches


def _match_tv_torrents(
    torrents: dict, title_str: str, tmdb_id: str, year: int | None, seasons: list
) -> list[dict]:
    season_nums = [
        int(row["season_number"])
        for row in seasons
        if isinstance(row, dict)
        and type(row.get("season_number")) is int
        and row["season_number"] >= 0
    ]
    if not season_nums:
        season_nums = list(range(1, 10))
    targets = [CatalogTitle("tv", tmdb_id, title_str, year, s) for s in season_nums]
    matches = []
    seen_ids: set[str] = set()
    for torrent_id, data in torrents.items():
        tid = str(torrent_id)
        if tid in seen_ids or not isinstance(data, dict) or data.get("status") != "downloaded":
            continue
        filename = str(data.get("filename") or "")
        if any(_matches(filename, target) for target in targets):
            seen_ids.add(tid)
            size = int(data.get("bytes") or 0)
            matches.append(
                {
                    "id": tid,
                    "filename": filename,
                    "bytes": size,
                    "size_label": _size(size),
                    "place": REAL_DEBRID,
                }
            )
    return matches


@dataclass(frozen=True)
class _Title:
    id: str
    name: str
    year: int | None
    original: str = ""
    seasons: tuple = ()

    def key(self, kind: Kind) -> str | int:
        return self.id if kind == "movie" else int(self.id)

    def copies(self, kind: Kind, torrents: dict) -> list[dict]:
        """The copies of this title at Real-Debrid, by name."""
        if kind == "tv":
            return _match_tv_torrents(torrents, self.name, self.id, self.year, list(self.seasons))
        if not self.year:
            return []
        wanted = CatalogTitle(
            "movie",
            self.id,
            self.name,
            self.year,
            alternate_titles=_alternates(self.name, self.original),
        )
        return _match_movie_torrents(torrents, wanted)


def _find_title(db, scope, kind: Kind, item_id: str, *, require_completed: bool) -> _Title | None:
    """The title in this person's catalog, or ``None`` when it may not be cleaned up."""
    if kind == "movie":
        row = db.execute(
            """SELECT c.title, c.original_title, c.year, h.status FROM movie_catalog c
               LEFT JOIN movie_history h ON h.user_id=c.user_id AND h.imdb_id=c.imdb_id
               WHERE c.user_id=? AND c.imdb_id=?""",
            (scope.viewer_id, item_id),
        ).fetchone()
    else:
        row = db.execute(
            """SELECT c.metadata_json, h.status FROM tv_catalog c
               LEFT JOIN tv_history h ON h.user_id=c.user_id AND h.tmdb_id=c.tmdb_id
               WHERE c.user_id=? AND c.tmdb_id=?""",
            (scope.viewer_id, int(item_id)),
        ).fetchone()
    if row is None or (require_completed and row["status"] != "completed"):
        return None
    if kind == "movie":
        return _Title(item_id, row["title"], row["year"], row["original_title"] or "")
    try:
        meta = json.loads(row["metadata_json"])
    except (ValueError, TypeError):
        meta = {}
    seasons = meta.get("seasons")
    return _Title(
        item_id,
        str(meta.get("title") or meta.get("name") or item_id),
        meta["year"] if type(meta.get("year")) is int else None,
        seasons=tuple(seasons) if isinstance(seasons, list) else (),
    )


def _on_this_server(db, user_id: int, kind: Kind, key) -> tuple[list, list]:
    """Library files of a title, and files nobody can tell apart. Empty for everyone else."""
    if not server_files.may_delete(db, user_id):
        return [], []
    find = (
        local_library.local_movie_deletion if kind == "movie" else local_library.local_tv_deletion
    )
    files, unclear = find(db, user_id, key)
    return list(files), list(unclear)


async def _asks_qbittorrent(db, user_id: int, *, unclear: Sequence) -> bool:
    """Whether deleting a title without library files also looks for it in qBittorrent."""
    if unclear or not server_files.may_delete(db, user_id):
        return False
    provider = connections.qbittorrent_provider_for_user(db, user_id)
    if provider is None:
        return False
    await provider.close()
    return True


async def _at_real_debrid(db, scope, selection, library) -> tuple[dict, bool]:
    """Everything in this person's Real-Debrid account, and whether it did not answer.

    With Plex playback a copy there is managed by the Plex setup, so none is looked up. With
    files on this server, a silent Real-Debrid does not stop those from being deleted.
    """
    if not selection.direct_playback_route:
        return {}, False
    token = account_token(db, scope.viewer_id)
    if not token:
        if selection.cloud_route:
            raise MediaCleanupBulkError(_CONNECT)
        return {}, False
    try:
        return await library.fresh_torrents(token), False
    except DebridLibraryError as exc:
        if selection.cloud_route:
            raise MediaCleanupBulkError(str(exc)) from exc
        return {}, True


def _why_not(db, scope, kind: Kind, selection, *, unclear: Sequence) -> str:
    """Why a title without any copy to delete is skipped."""
    if unclear:
        return server_files.UNCLEAR
    if selection.local_route and not server_files.may_delete(db, scope.viewer_id):
        return server_files.NOT_OWNER
    if selection.direct_playback_route:
        return NOTHING_FOUND
    return f"This {'movie' if kind == 'movie' else 'show'} is only in Plex. Delete it there."


async def preview_cleanup(
    db,
    scope,
    kind: Kind,
    raw_ids: list[str],
    *,
    selection,
    require_completed: bool = True,
    library=None,
) -> dict[str, Any]:
    """What deleting these titles would take away, title by title. Changes nothing."""
    from omakase.plus.movie_cleanup import movie_cleanup_enabled

    ids = _normalize_ids(kind, raw_ids)
    torrents, silent = await _at_real_debrid(
        db, scope, selection, catalog_library if library is None else library
    )
    eligible: list[dict] = []
    blocked: list[dict] = []
    for item_id in ids:
        try:
            _personal_guard(db, scope, domain=kind, canonical_id=item_id)
        except MediaCleanupBulkError as exc:
            blocked.append({"id": item_id, "title": item_id, "reason": str(exc)})
            continue
        title = _find_title(db, scope, kind, item_id, require_completed=require_completed)
        if title is None:
            blocked.append({"id": item_id, "title": item_id, "reason": _WATCHED_FIRST[kind]})
            continue
        entry = {
            "id": item_id,
            "title": title.name,
            "year": title.year,
            "detail_href": f"/plus/{'movies' if kind == 'movie' else 'tv'}/{item_id}",
        }
        # The Plex cleanup proves the exact copy itself, on the movie's own page.
        if kind == "movie" and not selection.direct_playback_route and movie_cleanup_enabled():
            entry["detail_href"] += "/remove"
            eligible.append({**entry, "files": [], "staying": 0})
            continue
        local, unclear = _on_this_server(db, scope.viewer_id, kind, title.key(kind))
        files = [
            {
                "filename": f.path.name if kind == "movie" else f.relpath,
                "bytes": f.size,
                "size_label": _size(f.size),
                "place": SERVER,
            }
            for f in local
        ] + title.copies(kind, torrents)
        if files:
            downloads = bool(local) or await _asks_qbittorrent(db, scope.viewer_id, unclear=unclear)
            eligible.append(
                {**entry, "files": files, "staying": len(unclear), "downloads": downloads}
            )
        else:
            reason = _why_not(db, scope, kind, selection, unclear=unclear)
            blocked.append({**entry, "reason": reason})
    return {
        "kind": kind,
        **_PAGES[kind],
        "eligible": eligible,
        "eligible_ids": [item["id"] for item in eligible if item["files"]],
        "blocked": blocked,
        "cloud_silent": silent,
    }


def no_preview(kind: Kind) -> dict[str, Any]:
    """An empty review page, for when the check itself was refused."""
    return {
        "kind": kind,
        **_PAGES[kind],
        "eligible": [],
        "eligible_ids": [],
        "blocked": [],
        "cloud_silent": False,
    }


async def execute_cleanup(
    db,
    scope,
    kind: Kind,
    raw_ids: list[str],
    *,
    selection,
    now: str,
    require_completed: bool = True,
    keep_cloud: bool = False,
    preview: dict | None = None,
    library=None,
) -> dict[str, Any]:
    """Delete every copy of these titles and commit after each one.

    Files on this server go first: they are the part that can be refused. ``keep_cloud``
    leaves Real-Debrid alone, for a review that could not list what is there. ``preview`` is
    a check made just now. Returns the titles that are gone and, for the others, why not.
    """
    from omakase.plus.notifications import dismiss_title_notifications

    preview = preview or await preview_cleanup(
        db,
        scope,
        kind,
        raw_ids,
        selection=selection,
        require_completed=require_completed,
        library=library,
    )
    titles = [item for item in preview["eligible"] if item["files"]]
    if not titles:
        reasons = {item["reason"] for item in preview["blocked"]}
        raise MediaCleanupBulkError(reasons.pop() if len(reasons) == 1 else NOTHING_FOUND)
    removed: list[str] = []
    failures: list[dict] = []
    for item in titles:
        try:
            await _delete_copies(db, scope.viewer_id, kind, item, now=now, keep_cloud=keep_cloud)
        except MediaCleanupBulkError as exc:
            failures.append({"id": item["id"], "title": item["title"], "reason": str(exc)})
            continue
        dismiss_title_notifications(
            db, user_id=scope.viewer_id, media_type=kind, item_id=item["id"]
        )
        db.commit()
        removed.append(item["id"])
    return {
        "removed": removed,
        "failures": failures,
        "cloud_silent": keep_cloud or preview["cloud_silent"],
    }


async def check_deletable(db, scope, kind: Kind, item_id: str, *, selection) -> dict[str, Any]:
    """The preview of one title. Raises when nothing of it may be deleted now.

    Asked before a rating from the same form is saved, so a refusal changes nothing.
    """
    preview = await preview_cleanup(
        db, scope, kind, [item_id], selection=selection, require_completed=False
    )
    if preview["blocked"]:
        raise MediaCleanupBulkError(preview["blocked"][0]["reason"])
    if any(f["place"] == SERVER for f in preview["eligible"][0]["files"]):
        key = item_id if kind == "movie" else int(item_id)
        files, unclear = _on_this_server(db, scope.viewer_id, kind, key)
        reason = server_files.refusal(
            db, scope.viewer_id, domain=kind, canonical_id=key, files=files, unclear=unclear
        )
        if reason:
            raise MediaCleanupBulkError(reason)
    return preview


def what_stayed(result: dict) -> str:
    """One sentence for what went, and why each of the other titles did not."""
    gone = len(result["removed"])
    lead = [f"{gone} {'title was' if gone == 1 else 'titles were'} deleted."] if gone else []
    return " ".join([*lead, *(f"{f['title']}: {f['reason']}" for f in result["failures"])])


async def _delete_copies(db, user_id: int, kind: Kind, item: dict, *, now: str, keep_cloud) -> None:
    from omakase.plus import for_you

    key = item["id"] if kind == "movie" else int(item["id"])
    cloud = [f["id"] for f in item["files"] if f["place"] == REAL_DEBRID and not keep_cloud]
    local, unclear = _on_this_server(db, user_id, kind, key)
    if cloud and not local:
        package_receipts.snapshot_before_delete(
            db,
            user_id=user_id,
            domain=kind,
            canonical_id=item["id"],
            title=item["title"],
            year=item["year"],
        )
    # Without a file in the library there can still be a download in qBittorrent. Radarr and
    # Sonarr are left out then: they may hold a file that the review could not list.
    listed = any(f["place"] == SERVER for f in item["files"])
    if listed or (server_files.may_delete(db, user_id) and not local and not unclear):
        try:
            done = await for_you.delete_from_server(
                db, user_id, kind, key, title=item["title"], year=item["year"], ask_arr=listed
            )
        except for_you.DeletionRefused as exc:
            raise MediaCleanupBulkError(
                server_files.SILENT_REMOVAL + for_you.already_removed(exc.removed)
                if exc.code == "silent"
                else str(exc)
            ) from None
        except (ArrError, httpx.HTTPError, OSError):
            raise MediaCleanupBulkError(server_files.SILENT_REMOVAL) from None
        if done.left:
            raise MediaCleanupBulkError(" ".join(done.errors) or server_files.CHANGED)
        if done.anything or not cloud:  # also when Real-Debrid refuses its part below
            for_you.end_request(db, user_id, kind, key, now=now)
    if not cloud:
        return
    token = account_token(db, user_id)
    if not token:
        raise MediaCleanupBulkError(_CONNECT)
    client = RealDebridClient(token)
    gone = 0
    for torrent_id in cloud:
        try:
            gone += bool(await client.delete_torrent(torrent_id, require_exact_id=True))
        except Exception:  # the others can still go; what is left is reported
            continue
    binding = account_binding(token)
    catalog_library.cache.pop(binding, None)
    catalog_library.last_good.pop(binding, None)
    if gone:
        for_you.end_request(db, user_id, kind, key, now=now)
    if gone < len(cloud):
        db.commit()
        raise MediaCleanupBulkError(server_files.CLOUD_REFUSED)
    package_receipts.mark_deleted(db, user_id, kind, [item["id"]])
