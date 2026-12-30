"""Is the library on this server really there?

A disk or share that is not mounted often leaves an empty folder behind. Read as an empty
library, every episode would seem to be missing and would be downloaded again. So the folder
is remembered while it is there, in a small file beside the database: an empty folder that
is another one is not believed until somebody says that it is right.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from omakase.plus import local_library

HERE = "here"
MISSING = "missing"  # there is no such folder
UNSURE = "unsure"  # there is one without anime, which may not be the library
_ANIME = ("anime", "anime-movies")
_MEMORY = "library-folder.json"


def _memory(db) -> Path | None:
    path = next((row[2] for row in db.execute("PRAGMA database_list") if row[1] == "main"), "")
    return Path(path).with_name(_MEMORY) if path else None


def _which(root: Path) -> dict:
    """What tells this folder from the one that is left without its disk.

    The number of a device changes when the server starts again, the one of a folder does
    not. A folder inside the library may be a disk of its own.
    """
    about = root.stat()
    return {
        "folder": str(about.st_ino),
        "disks": [
            name
            for name in _ANIME
            if (root / name).is_dir() and (root / name).stat().st_dev != about.st_dev
        ],
    }


def _has_anime() -> bool:
    counts = local_library.library_storage_summary()["counts"]
    return bool(counts["anime"] or counts["anime_movies"])


def _remembered(db) -> dict | None:
    try:
        path = _memory(db)
        found = json.loads(path.read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def state(db) -> str:
    root = local_library.library_root()
    if root is None:
        return MISSING
    if _has_anime():
        return HERE
    known = _remembered(db)
    if known is not None:
        if not known.get("anime"):
            return HERE  # it was empty before as well
        try:
            now = _which(root)
        except OSError:
            return MISSING
        same = all(known.get(key) == value for key, value in now.items())
        return HERE if same else UNSURE
    if local_library.library_storage_summary()["counts"]["total_files"]:
        return HERE
    recorded = db.execute(
        "SELECT 1 FROM media_assets WHERE storage_backend = 'local' AND status = 'downloaded'"
        " LIMIT 1"
    ).fetchone()
    return UNSURE if recorded else HERE


def remember(db) -> None:
    """This is the library, empty or not."""
    root, path = local_library.library_root(), _memory(db)
    if root is None or path is None:
        return
    try:
        found = {**_which(root), "anime": _has_anime()}
        if found != _remembered(db):
            draft = path.with_suffix(".tmp")
            draft.write_text(json.dumps(found), encoding="utf-8")
            draft.replace(path)
    except OSError:
        logging.getLogger(__name__).warning("The library folder could not be remembered")
