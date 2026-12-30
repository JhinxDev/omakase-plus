"""Package Receipts: permanent provenance, snapshot-before-delete, and 1-click re-download."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from omakase.plus import local_library
from omakase.plus.btih import normalize_btih, torrent_hash_from_magnet

_DOMAINS = frozenset({"anime", "anime_movie", "movie", "tv"})
_STATUSES = frozenset({"active", "deleted", "redownloading"})
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_ID_TAG_RE = re.compile(r"\s*\{(?:imdb|tmdb|tvdb)-[a-z0-9]+\}", re.I)
_YEAR_SUFFIX_RE = re.compile(r"\s*\((\d{4})\)\s*$")
_DOMAIN_LABELS = {
    "anime": "Anime",
    "anime_movie": "Anime Movie",
    "movie": "Movie",
    "tv": "TV Show",
}


def _display_title(title: str, year: int | None = None) -> str:
    cleaned = _ID_TAG_RE.sub("", (title or "")).strip()
    if year:
        m = _YEAR_SUFFIX_RE.search(cleaned)
        if m and m.group(1) == str(year):
            cleaned = cleaned[: m.start()].strip()
    return cleaned or (title or "Untitled")


def _now_iso(now: str | None = None) -> str:
    return now or datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def receipts_root() -> Path | None:
    raw = os.getenv("OMAKASE_RECEIPTS_ROOT", "").strip()
    if not raw:
        return None
    return Path(raw)


def _slug(value: str) -> str:
    cleaned = _SLUG_RE.sub("-", value.lower()).strip("-")
    return cleaned[:64] or "title"


def _magnet_for(btih: str, title: str, existing: str = "") -> str:
    if existing and existing.startswith("magnet:?"):
        return existing
    clean = normalize_btih(btih)
    if not clean:
        return existing
    dn = quote((title or clean)[:120], safe="")
    return f"magnet:?xt=urn:btih:{clean}&dn={dn}"


def _write_json_mirror(receipt: dict[str, Any]) -> None:
    root = receipts_root()
    if root is None:
        return
    domain_dir = root / receipt["domain"]
    try:
        domain_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{_slug(receipt['title'])}-{receipt['canonical_id']}.json"
        if receipt.get("season_number"):
            filename = (
                f"{_slug(receipt['title'])}-s{int(receipt['season_number']):02d}"
                f"-{receipt['canonical_id']}.json"
            )
        target = domain_dir / filename
        tmp = domain_dir / f".{filename}.tmp.{os.getpid()}"
        payload = json.dumps(receipt, indent=2, sort_keys=False) + "\n"
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        pass


def record_package_receipt(
    db: sqlite3.Connection,
    *,
    user_id: int,
    domain: str,
    canonical_id: str,
    title: str,
    sources: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    files: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    monitor_id: int | None = None,
    year: int | None = None,
    season_number: int = 0,
    library_path: str = "",
    status: str = "active",
    source_provider: str = "local",
    metadata: dict[str, Any] | None = None,
    now: str | None = None,
    commit: bool = True,
) -> dict[str, Any]:
    """Create or update a permanent package receipt in SQLite and mirror to disk."""
    if domain not in _DOMAINS:
        raise ValueError(f"Unsupported receipt domain: {domain}")
    if status not in _STATUSES:
        raise ValueError(f"Unsupported receipt status: {status}")
    stamp = _now_iso(now)
    canonical = str(canonical_id).strip()
    season = int(season_number or 0)
    total_bytes = sum(max(0, int(f.get("bytes") or 0)) for f in files) or sum(
        max(0, int(s.get("bytes") or 0)) for s in sources
    )
    file_count = len(files)
    meta_json = json.dumps(metadata or {}, sort_keys=True)
    deleted_at = stamp if status == "deleted" else None
    redownloaded_at = stamp if status == "redownloading" else None

    existing = db.execute(
        """SELECT id, created_at, deleted_at, redownloaded_at
           FROM package_receipts
           WHERE user_id=? AND domain=? AND canonical_id=? AND season_number=?""",
        (user_id, domain, canonical, season),
    ).fetchone()

    if existing is None:
        cur = db.execute(
            """INSERT INTO package_receipts (
                   user_id, domain, canonical_id, monitor_id, title, year, season_number,
                   library_path, status, total_bytes, file_count, source_provider,
                   metadata_json, created_at, updated_at, deleted_at, redownloaded_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                user_id,
                domain,
                canonical,
                monitor_id,
                title[:300],
                year,
                season,
                library_path[:1000],
                status,
                total_bytes,
                file_count,
                source_provider[:64],
                meta_json,
                stamp,
                stamp,
                deleted_at,
                redownloaded_at,
            ),
        )
        receipt_id = int(cur.lastrowid)
    else:
        receipt_id = int(existing["id"])
        db.execute(
            """UPDATE package_receipts
               SET monitor_id=COALESCE(?, monitor_id),
                   title=?,
                   year=COALESCE(?, year),
                   library_path=CASE WHEN ? <> '' THEN ? ELSE library_path END,
                   status=?,
                   total_bytes=CASE WHEN ? > 0 THEN ? ELSE total_bytes END,
                   file_count=CASE WHEN ? > 0 THEN ? ELSE file_count END,
                   source_provider=?,
                   metadata_json=?,
                   updated_at=?,
                   deleted_at=COALESCE(?, deleted_at),
                   redownloaded_at=COALESCE(?, redownloaded_at)
               WHERE id=?""",
            (
                monitor_id,
                title[:300],
                year,
                library_path[:1000],
                library_path[:1000],
                status,
                total_bytes,
                total_bytes,
                file_count,
                file_count,
                source_provider[:64],
                meta_json,
                stamp,
                deleted_at,
                redownloaded_at,
                receipt_id,
            ),
        )

    if sources:
        db.execute("DELETE FROM package_receipt_sources WHERE receipt_id=?", (receipt_id,))
        seen_keys: set[tuple[str, str]] = set()
        for src in sources:
            raw_magnet = str(src.get("magnet_uri") or "")
            raw_btih = normalize_btih(src.get("btih")) or torrent_hash_from_magnet(raw_magnet) or ""
            name = str(src.get("torrent_name") or "")[:500]
            dedupe_key = (raw_btih, name)
            if dedupe_key in seen_keys and (raw_btih or name):
                continue
            seen_keys.add(dedupe_key)
            magnet = _magnet_for(raw_btih, name or title, raw_magnet)
            episodes = src.get("episodes") or []
            db.execute(
                """INSERT INTO package_receipt_sources (
                       receipt_id, btih, magnet_uri, torrent_name, indexer, source_url,
                       release_group, resolution, provider_kind, provider_item_id,
                       bytes, episodes_json, created_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    receipt_id,
                    raw_btih,
                    magnet,
                    name,
                    str(src.get("indexer") or "")[:200],
                    str(src.get("source_url") or "")[:500],
                    str(src.get("release_group") or "")[:120],
                    str(src.get("resolution") or "")[:32],
                    str(src.get("provider_kind") or "")[:64],
                    str(src.get("provider_item_id") or "")[:128],
                    max(0, int(src.get("bytes") or 0)),
                    json.dumps(episodes),
                    stamp,
                ),
            )

    if files:
        db.execute("DELETE FROM package_receipt_files WHERE receipt_id=?", (receipt_id,))
        for f in files:
            db.execute(
                """INSERT INTO package_receipt_files (
                       receipt_id, source_id, season_number, episode_number,
                       relative_path, filename, bytes, sha256
                   ) VALUES (?,?,?,?,?,?,?,?)""",
                (
                    receipt_id,
                    None,
                    f.get("season_number"),
                    f.get("episode_number"),
                    str(f.get("relative_path") or "")[:1000],
                    str(f.get("filename") or "")[:300],
                    max(0, int(f.get("bytes") or 0)),
                    str(f.get("sha256") or "")[:64],
                ),
            )

    if commit:
        db.commit()
    receipt = get_receipt(db, user_id, receipt_id)
    assert receipt is not None
    _write_json_mirror(receipt)
    return receipt


def snapshot_before_delete(
    db: sqlite3.Connection,
    *,
    user_id: int,
    domain: str,
    canonical_id: str,
    title: str,
    local_files: list[local_library.LocalMediaFile] | tuple[local_library.LocalMediaFile, ...] = (),
    extra_sources: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    monitor_id: int | None = None,
    year: int | None = None,
    season_number: int = 0,
    now: str | None = None,
    commit: bool = True,
) -> dict[str, Any]:
    """Snapshot sources + local file map before deleting files from disk/providers.

    The receipt stays "active": :func:`mark_deleted` records the deletion once it happened.
    """
    db_sources = local_library.collect_db_torrent_sources(
        db, user_id, domain=domain, canonical_id=str(canonical_id)
    )
    merged_sources = [*extra_sources, *db_sources]
    receipt_files = local_library.build_receipt_files(local_files)
    lib_path = local_files[0].path.parent.as_posix() if local_files else ""
    return record_package_receipt(
        db,
        user_id=user_id,
        domain=domain,
        canonical_id=str(canonical_id),
        monitor_id=monitor_id,
        title=title,
        year=year,
        season_number=season_number,
        library_path=lib_path,
        sources=merged_sources,
        files=receipt_files,
        status="active",
        source_provider="local",
        now=now,
        commit=commit,
    )


def mark_deleted(
    db: sqlite3.Connection,
    user_id: int,
    domain: str,
    canonical_ids: list[str],
    *,
    deleted_at: str | None = None,
) -> None:
    """Say on the receipts that a title is deleted. Call only after it really is."""
    stamp = _now_iso(deleted_at)
    for canonical_id in canonical_ids:
        rows = db.execute(
            "SELECT id FROM package_receipts WHERE user_id=? AND domain=? AND canonical_id=?",
            (user_id, domain, str(canonical_id)),
        ).fetchall()
        for row in rows:
            db.execute(
                "UPDATE package_receipts SET status='deleted', deleted_at=?, updated_at=? "
                "WHERE id=?",
                (stamp, stamp, row[0]),
            )
            _write_json_mirror(get_receipt(db, user_id, row[0]))


def _format_size(size: int) -> str:
    if size <= 0:
        return "0 B"
    units = ("B", "KB", "MB", "GB", "TB")
    val = float(size)
    idx = 0
    while val >= 1024 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    return f"{val:.2f} {units[idx]}" if idx >= 2 else f"{int(val)} {units[idx]}"


def _hydrate_receipt(db: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    rid = int(row["id"])
    sources = [
        {
            "id": int(s["id"]),
            "btih": s["btih"],
            "magnet_uri": s["magnet_uri"],
            "torrent_name": s["torrent_name"],
            "indexer": s["indexer"],
            "source_url": s["source_url"],
            "release_group": s["release_group"],
            "resolution": s["resolution"],
            "provider_kind": s["provider_kind"],
            "provider_item_id": s["provider_item_id"],
            "bytes": int(s["bytes"] or 0),
            "size_label": _format_size(int(s["bytes"] or 0)),
            "episodes": json.loads(s["episodes_json"] or "[]"),
        }
        for s in db.execute(
            "SELECT * FROM package_receipt_sources WHERE receipt_id=? ORDER BY id", (rid,)
        ).fetchall()
    ]
    files = [
        {
            "id": int(f["id"]),
            "season_number": f["season_number"],
            "episode_number": f["episode_number"],
            "relative_path": f["relative_path"],
            "filename": f["filename"],
            "bytes": int(f["bytes"] or 0),
            "size_label": _format_size(int(f["bytes"] or 0)),
            "sha256": f["sha256"],
        }
        for f in db.execute(
            """SELECT * FROM package_receipt_files
               WHERE receipt_id=? ORDER BY season_number, episode_number, filename""",
            (rid,),
        ).fetchall()
    ]
    resolutions = sorted(
        {str(s.get("resolution") or "").strip() for s in sources if s.get("resolution")}
    )
    groups = sorted(
        {str(s.get("release_group") or "").strip() for s in sources if s.get("release_group")}
    )
    return {
        "id": rid,
        "user_id": int(row["user_id"]),
        "domain": row["domain"],
        "domain_label": _DOMAIN_LABELS.get(row["domain"], row["domain"].replace("_", " ").title()),
        "canonical_id": row["canonical_id"],
        "monitor_id": row["monitor_id"],
        "title": row["title"],
        "display_title": _display_title(row["title"], row["year"]),
        "year": row["year"],
        "season_number": int(row["season_number"] or 0),
        "poster_href": _poster_href(db, row),
        "library_path": row["library_path"],
        "status": row["status"],
        "total_bytes": int(row["total_bytes"] or 0),
        "size_label": _format_size(int(row["total_bytes"] or 0)),
        "file_count": int(row["file_count"] or len(files)),
        "source_provider": row["source_provider"],
        "resolution_label": ", ".join(resolutions[:2]),
        "release_group_label": ", ".join(groups[:2]),
        "metadata": json.loads(row["metadata_json"] or "{}"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "deleted_at": row["deleted_at"],
        "redownloaded_at": row["redownloaded_at"],
        "sources": sources,
        "files": files,
        "has_magnets": any(bool(s["magnet_uri"]) for s in sources),
    }


def _poster_href(db: sqlite3.Connection, row: sqlite3.Row) -> str | None:
    """Where the poster of a receipt is served, or None when its title is not known here.

    Receipts keep the number the files were recorded with. A show may carry its IMDb number,
    and an anime the number of its monitor; posters are asked for by TMDB and AniList number.
    """
    key = str(row["canonical_id"] or "")
    if row["domain"] == "movie":
        return f"/plus/movies/{key}/artwork?variant=poster" if key.startswith("tt") else None
    if row["domain"] == "tv":
        if key.startswith("tt"):
            show = db.execute(
                """SELECT tmdb_id FROM tv_catalog
                   WHERE user_id=? AND json_valid(metadata_json)
                     AND json_extract(metadata_json, '$.imdb_id')=? LIMIT 1""",
                (row["user_id"], key),
            ).fetchone()
            key = str(show["tmdb_id"]) if show else ""
        return f"/plus/tv/{key}/artwork?variant=poster" if key.isdecimal() else None
    monitor = db.execute(
        "SELECT anilist_id FROM media_monitors WHERE id=? AND user_id=?",
        (row["monitor_id"], row["user_id"]),
    ).fetchone()
    return f"/plus/media/{monitor['anilist_id']}/poster" if monitor else None


def list_receipts(
    db: sqlite3.Connection,
    user_id: int,
    *,
    domain: str = "all",
    status: str = "all",
    query: str = "",
) -> list[dict[str, Any]]:
    clauses = ["user_id=?"]
    params: list[object] = [user_id]
    if domain in _DOMAINS:
        clauses.append("domain=?")
        params.append(domain)
    elif domain == "movies":
        clauses.append("domain='movie'")
    if query.strip():
        clauses.append("(title LIKE ? OR canonical_id LIKE ?)")
        like = f"%{query.strip()}%"
        params.extend([like, like])
    rows = db.execute(
        f"SELECT * FROM package_receipts WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC, id DESC",
        params,
    ).fetchall()
    receipts = [_plex_removal_confirmed(db, _hydrate_receipt(db, row)) for row in rows]
    if status in _STATUSES:
        return [receipt for receipt in receipts if receipt["status"] == status]
    return receipts


def _plex_removal_confirmed(db: sqlite3.Connection, receipt: dict[str, Any]) -> dict[str, Any]:
    """A removal queued for Plex finishes later: say "deleted" once it is confirmed."""
    if receipt["domain"] != "movie" or receipt["status"] != "active":
        return receipt
    row = db.execute(
        """SELECT updated_at FROM movie_requests
           WHERE user_id=? AND imdb_id=? AND code='copy_removed'
             AND julianday(updated_at) >= julianday(?)""",
        (receipt["user_id"], receipt["canonical_id"], receipt["updated_at"]),
    ).fetchone()
    if row is not None:
        receipt.update(status="deleted", deleted_at=row[0])
    return receipt


def get_receipt(db: sqlite3.Connection, user_id: int, receipt_id: int) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM package_receipts WHERE id=? AND user_id=?",
        (receipt_id, user_id),
    ).fetchone()
    if row is None:
        return None
    return _plex_removal_confirmed(db, _hydrate_receipt(db, row))


async def redownload_receipt(
    db: sqlite3.Connection,
    user_id: int,
    receipt_id: int,
    *,
    qbit=None,
    arr_client=None,
    now: str | None = None,
) -> dict[str, Any]:
    """Re-submit recorded torrents to qBittorrent (or trigger Radarr/Sonarr) cleanly."""
    receipt = get_receipt(db, user_id, receipt_id)
    if receipt is None:
        raise ValueError("Package receipt not found.")
    magnets = [s["magnet_uri"] for s in receipt["sources"] if s.get("magnet_uri")]
    domain = receipt["domain"]
    submitted = 0

    if domain in {"anime", "anime_movie"} or (magnets and arr_client is None):
        if qbit is None:
            from omakase.plus import connections

            qbit = connections.qbittorrent_provider_for_user(db, user_id)
        if qbit is not None and magnets:
            for magnet in magnets:
                await qbit.acquire(magnet)
                submitted += 1
            if receipt["monitor_id"]:
                from omakase.plus.server_files import resume_anime

                resume_anime(db, receipt["monitor_id"])
                db.execute(
                    "UPDATE media_monitors SET active=1 WHERE id=? AND user_id=?",
                    (receipt["monitor_id"], user_id),
                )
    elif domain == "movie" and arr_client is not None:
        await arr_client.request_movie(receipt["canonical_id"])
        submitted = 1
    elif domain == "tv" and arr_client is not None:
        await arr_client.request_series(int(receipt["canonical_id"]))
        submitted = 1

    if submitted == 0:
        raise ValueError(
            "No magnet/BTIH source or connected download client is available to re-download automatically."
        )

    if domain in {"movie", "tv"}:
        from omakase.plus.server_files import keep_files

        keep_files(db, receipt["canonical_id"], domain)
        if arr_client is not None:
            from omakase.plus.for_you import save_arr_request

            save_arr_request(db, user_id, domain, receipt["canonical_id"], title=receipt["title"])
    stamp = _now_iso(now)
    db.execute(
        """UPDATE package_receipts
           SET status='redownloading', redownloaded_at=?, updated_at=?
           WHERE id=? AND user_id=?""",
        (stamp, stamp, receipt_id, user_id),
    )
    db.commit()
    updated = get_receipt(db, user_id, receipt_id)
    assert updated is not None
    _write_json_mirror(updated)
    return updated


def import_migration_receipts(
    db: sqlite3.Connection,
    user_id: int,
    directory: Path,
    *,
    now: str | None = None,
) -> dict[str, int]:
    """Import Wave 1 JSON migration snapshots/deleted receipts idempotently."""
    imported = 0
    if not directory.is_dir():
        return {"imported": 0}
    snapshot = directory / "all-60-titles-snapshot.json"
    entries: list[dict[str, Any]] = []
    if snapshot.is_file():
        data = json.loads(snapshot.read_text(encoding="utf-8"))
        entries.extend(data.get("keep_titles") or [])
        entries.extend(data.get("delete_titles") or [])
    deleted_dir = directory / "deleted-titles"
    if deleted_dir.is_dir() and not entries:
        for file in sorted(deleted_dir.glob("*.json")):
            entries.append(json.loads(file.read_text(encoding="utf-8")))

    domain_map = {
        "anime": "anime",
        "anime_movies": "anime_movie",
        "anime-movies": "anime_movie",
        "movies": "movie",
        "movie": "movie",
        "tv": "tv",
    }
    for entry in entries:
        raw_domain = str(entry.get("domain") or "anime").lower()
        domain = domain_map.get(raw_domain, "anime")
        canonical = str(
            entry.get("imdb_id")
            or entry.get("tmdb_id")
            or entry.get("monitor_id")
            or entry.get("canonical_id")
            or entry.get("title")
        )
        title = str(entry.get("title") or canonical)
        status = "deleted" if entry.get("action") == "delete" else "active"
        sources = []
        for tor in entry.get("torrents") or []:
            sources.append(
                {
                    "btih": tor.get("hash") or tor.get("btih") or "",
                    "magnet_uri": tor.get("magnet") or "",
                    "torrent_name": tor.get("filename") or tor.get("torrent_name") or "",
                    "bytes": int(tor.get("bytes") or 0),
                    "provider_kind": "realdebrid",
                    "provider_item_id": str(tor.get("rd_id") or ""),
                }
            )
        files = [
            {
                "season_number": f.get("season"),
                "episode_number": f.get("episode"),
                "relative_path": f.get("dest_rel") or f.get("path") or "",
                "filename": Path(str(f.get("dest_rel") or f.get("path") or "file")).name,
                "bytes": int(f.get("bytes") or 0),
            }
            for f in (entry.get("files") or [])
        ]
        record_package_receipt(
            db,
            user_id=user_id,
            domain=domain,
            canonical_id=canonical,
            monitor_id=entry.get("monitor_id"),
            title=title,
            year=entry.get("year"),
            sources=sources,
            files=files,
            status=status,
            source_provider="realdebrid-migration",
            metadata={"migration_action": entry.get("action", "keep")},
            now=now,
        )
        imported += 1
    return {"imported": imported}
