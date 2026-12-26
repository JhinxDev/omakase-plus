"""Sample download receipts for the web app preview.

Eight receipts from the sample catalog: two deleted and one being downloaded again. Set
``DESIGN_PREVIEW_RECEIPTS=empty`` to see the page with none.
"""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime, timedelta

GB = 1024**3

# kind, title id, season, status, days ago, quality, release group, indexer, total GB
SAMPLES = (
    ("movie", "tt15239678", 0, "active", 1, "2160p", "Sample", "Sample source", 24.6),
    ("tv", 1396, 1, "active", 2, "1080p", "Sample", "Sample source", 22.4),
    ("anime", 104276, 1, "active", 3, "1080p", "Sample", "Sample source", 34.2),
    ("movie", "tt1375666", 0, "redownloading", 0, "2160p", "Sample", "Sample source", 61.8),
    ("tv", 95396, 1, "deleted", 13, "2160p", "Sample", "Sample source", 58.1),
    ("anime_movie", 8888, 1, "deleted", 20, "1080p", "Sample", "Sample source", 6.4),
    ("anime", 166613, 1, "active", 24, "1080p", "Sample", "Sample source", 16.3),
    ("movie", "tt0482571", 0, "active", 38, "1080p", "Sample", "Sample source", 31.7),
)


def _ago(days: float) -> str:
    stamp = datetime.now(UTC) - timedelta(days=days, hours=2)
    return stamp.isoformat(timespec="seconds").replace("+00:00", "Z")


def _monitors() -> dict[int, int]:
    """The sample account's anime monitors, by AniList number."""
    from omakase.plus.db import _connect

    db = _connect()
    try:
        rows = db.execute("SELECT anilist_id, id FROM media_monitors").fetchall()
    finally:
        db.close()
    return {int(row[0]): int(row[1]) for row in rows}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _receipt(number: int, sample: tuple, catalog, monitors: dict[int, int], uid: int) -> dict:
    from omakase.plus import package_receipts

    kind, title_id, season, status, days, quality, group, indexer, size = sample
    anime = kind.startswith("anime")
    row = catalog["anime" if anime else "tv" if kind == "tv" else "movies"][title_id]
    title, year = row["title"], int(row.get("year") or 0) or None
    monitor = monitors.get(title_id) if anime else None
    plain = "".join(c for c in title if c.isalnum() or c == " ").replace(" ", ".")
    tail = f"{quality}.WEB-DL-{group}" if kind != "movie" else f"{quality}.BluRay-{group}"
    count = 1
    if kind == "tv":
        count = len(row.get("episodes") or []) or 7
    elif kind == "anime":
        count = int(row.get("episodes") or 12)

    total = int(size * GB)
    each = total // count
    files = []
    for episode in range(1, count + 1):
        if count == 1:
            name = f"{plain}.{year}.{tail}.mkv"
            path = f"Movies/{title} ({year})/{name}"
        else:
            name = f"{plain}.S{season:02d}E{episode:02d}.{tail}.mkv"
            path = f"{'Anime' if anime else 'TV'}/{title}/Season {season:02d}/{name}"
        files.append(
            {
                "id": number * 100 + episode,
                "season_number": season or None,
                "episode_number": episode if count > 1 else None,
                "relative_path": path,
                "filename": name,
                "bytes": each,
                "size_label": package_receipts._format_size(each),
                "sha256": _digest(path),
            }
        )

    torrent = f"{plain}.{f'S{season:02d}' if count > 1 else year}.{tail}"
    btih = _digest(torrent)[:40]
    sources = [
        {
            "id": number,
            "btih": btih,
            "magnet_uri": f"magnet:?xt=urn:btih:{btih}",
            "torrent_name": torrent,
            "indexer": indexer,
            "source_url": "",
            "release_group": group,
            "resolution": quality,
            "provider_kind": "qbittorrent",
            "provider_item_id": btih,
            "bytes": total,
            "size_label": package_receipts._format_size(total),
            "episodes": list(range(1, count + 1)) if count > 1 else [],
        }
    ]
    canonical = str(monitor) if anime else str(title_id)
    return {
        "id": number,
        "user_id": uid,
        "domain": kind,
        "domain_label": package_receipts._DOMAIN_LABELS[kind],
        "canonical_id": canonical,
        "monitor_id": monitor,
        "title": title,
        "display_title": package_receipts._display_title(title, year),
        "year": year,
        "season_number": season,
        "library_path": files[0]["relative_path"].rsplit("/", 1)[0],
        "status": status,
        "total_bytes": total,
        "size_label": package_receipts._format_size(total),
        "file_count": count,
        "source_provider": "local_download",
        "resolution_label": quality,
        "release_group_label": group,
        "metadata": {},
        "created_at": _ago(days if status == "active" else days + 40),
        "updated_at": _ago(days),
        "deleted_at": _ago(days) if status == "deleted" else None,
        "redownloaded_at": _ago(days) if status == "redownloading" else None,
        "sources": sources,
        "files": files,
        "has_magnets": True,
    }


def configure(app, routes, catalog, uid: int) -> None:
    """Answer the Receipts page and its export with sample data."""
    from omakase.plus import package_receipts

    def every() -> list[dict]:
        if os.environ.get("DESIGN_PREVIEW_RECEIPTS") == "empty":
            return []
        monitors = _monitors()
        return [
            _receipt(number, sample, catalog, monitors, uid)
            for number, sample in enumerate(SAMPLES, 1)
        ]

    def list_receipts(_db, _user_id, *, domain="all", status="all", query=""):
        needle = query.strip().lower()
        return [
            item
            for item in every()
            if domain in ("all", item["domain"])
            and status in ("all", item["status"])
            and (needle in item["title"].lower() or needle in item["canonical_id"].lower())
        ]

    def get_receipt(_db, _user_id, receipt_id):
        return next((item for item in every() if item["id"] == receipt_id), None)

    package_receipts.list_receipts = list_receipts
    package_receipts.get_receipt = get_receipt
