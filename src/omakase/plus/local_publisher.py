"""Publish completed local/qBittorrent anime downloads into the library via hardlinks."""

from __future__ import annotations

import asyncio
import errno
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from omakase.plus import local_library, package_receipts
from omakase.plus.storage import MEDIA_SUFFIXES

_CLEAN_SEGMENT = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _safe_folder_name(title: str) -> str:
    return _CLEAN_SEGMENT.sub(" ", title).strip(" .")[:120] or "Untitled"


def _size_of(path: Path) -> int | None:
    try:
        return path.stat().st_size if path.is_file() else None
    except OSError:
        return None


def _link_or_copy(src: Path, dest: Path, lib_root: Path) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    resolved_dest = dest.resolve(strict=False)
    if not resolved_dest.is_relative_to(lib_root):
        raise ValueError("Destination escapes library root.")
    if resolved_dest.exists():
        return "existing"
    try:
        os.link(src, resolved_dest)
        return "hardlink"
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        _copy_whole(src, resolved_dest)
        return "copy"


def _copy_whole(src: Path, dest: Path) -> None:
    """Copy under a name the library ignores, then rename: a cut-off copy never counts."""
    handle, name = tempfile.mkstemp(dir=dest.parent, prefix=".", suffix=".part")
    os.close(handle)
    part = Path(name)
    try:
        shutil.copy2(src, part)
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)


async def publish_local_download(
    db,
    *,
    user_id: int,
    monitor_id: int,
    source_paths: list[Path] | tuple[Path, ...],
    torrent_sources: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    now: str | None = None,
    withdrawn: Callable[[], bool] = lambda: False,
    heartbeat: Callable[[], None] = lambda: None,
) -> dict[str, Any]:
    """Hardlink downloaded anime files into ``OMAKASE_LIBRARY_ROOT`` and save Package Receipt.

    A copy to another disk can take minutes. It runs beside the web server, and nothing is
    left uncommitted meanwhile, or nobody else could save anything. If the title was
    ``withdrawn`` in between, what was put into the library goes again.
    """
    monitor = db.execute(
        "SELECT id, anilist_id, title, season_number, format FROM media_monitors WHERE id=? AND user_id=?",
        (monitor_id, user_id),
    ).fetchone()
    if monitor is None:
        raise ValueError("Media monitor not found.")
    lib_root = local_library.library_root()
    if lib_root is None:
        raise ValueError("OMAKASE_LIBRARY_ROOT is not configured.")
    is_movie = str(monitor["format"] or "").upper() == "MOVIE"
    category = "anime-movies" if is_movie else "anime"
    title = str(monitor["title"])
    season = int(monitor["season_number"] or 1)
    folder = f"{_safe_folder_name(title)} {{anilist-{monitor['anilist_id']}}}"
    target_dir = lib_root / category / folder
    if not is_movie:
        target_dir = target_dir / f"Season {season:02d}"

    db.commit()
    published: list[Path] = []
    receipt_files: list[dict[str, Any]] = []
    not_ours: set[str] = set()
    for src in source_paths:
        if (
            src.is_symlink()
            or not src.exists()
            or not src.is_file()
            or src.suffix.lower() not in MEDIA_SUFFIXES
        ):
            continue
        dest = target_dir / src.name
        try:
            outcome = await asyncio.to_thread(_link_or_copy, src, dest, lib_root)
            if outcome in {"hardlink", "copy"}:
                published.append(dest)
        finally:
            given_up = withdrawn()
            if given_up:
                for path in published:
                    path.unlink(missing_ok=True)
                local_library.invalidate_cache()
        if given_up:
            return {"published": 0, "receipt": None}
        heartbeat()
        size = dest.stat().st_size
        relative_path = dest.resolve(strict=False).relative_to(lib_root).as_posix()
        if outcome == "existing" and size != src.stat().st_size:
            not_ours.add(relative_path)  # another file has that name
            continue
        ep = 0 if is_movie else local_library.parse_anime_episode(src.name)
        receipt_files.append(
            {
                "season_number": None if is_movie else season,
                "episode_number": ep,
                "relative_path": relative_path,
                "filename": dest.name,
                "bytes": size,
            }
        )
    domain = "anime_movie" if is_movie else "anime"
    if not_ours:  # version 1.2.0 and older listed these as well
        db.executemany(
            """DELETE FROM package_receipt_files WHERE relative_path = ? AND receipt_id IN (
                   SELECT id FROM package_receipts
                   WHERE user_id = ? AND domain = ? AND canonical_id = ?)""",
            [(path, user_id, domain, str(monitor["id"])) for path in sorted(not_ours)],
        )
        db.commit()
    if not receipt_files:
        return {"published": 0, "receipt": None}

    local_library.invalidate_cache()
    # A title can come in several downloads. Its receipt names the files of all of them, or
    # nobody would know later that the extras of the first one came from Omakase as well.
    new = {file["relative_path"] for file in receipt_files}
    earlier = db.execute(
        """SELECT f.season_number, f.episode_number, f.relative_path, f.filename, f.bytes, f.sha256
           FROM package_receipt_files f JOIN package_receipts r ON r.id = f.receipt_id
           WHERE r.user_id = ? AND r.domain = ? AND r.canonical_id = ? AND r.season_number = ?
             AND r.status <> 'deleted'
           ORDER BY f.id""",
        (user_id, domain, str(monitor["id"]), 0 if is_movie else season),
    ).fetchall()
    receipt_files = [
        dict(row)
        for row in earlier
        if row["relative_path"] not in new
        and _size_of(lib_root / row["relative_path"]) == row["bytes"]
    ] + receipt_files
    facts = ("season_number", "episode_number", "relative_path", "bytes")
    if not not_ours and {tuple(row[fact] for fact in facts) for row in earlier} == {
        tuple(file[fact] for fact in facts) for file in receipt_files
    }:
        receipt_files = []  # the list is right already, and long shows have hundreds of files
    receipt = package_receipts.record_package_receipt(
        db,
        user_id=user_id,
        domain=domain,
        canonical_id=str(monitor["id"]),
        monitor_id=int(monitor["id"]),
        title=title,
        season_number=0 if is_movie else season,
        library_path=target_dir.as_posix(),
        sources=torrent_sources,
        files=receipt_files,
        status="active",
        source_provider=os.getenv("OMAKASE_ACQUISITION_MODE", "qbittorrent"),
        now=now,
    )
    return {"published": len(published), "receipt": receipt}
