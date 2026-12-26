"""Files on the server: who may delete them, when, and what the app says afterwards."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from omakase.plus import (
    connections,
    for_you,
    local_library,
    local_publisher,
    media_sync,
    movies_store,
    package_receipts,
    server_files,
    title_matching,
    title_removal,
)
from omakase.plus.db import run_migrations
from omakase.plus.language_source import digest
from omakase.plus.media_store import upsert_monitor
from omakase.plus.providers.qbittorrent import QBittorrentError
from omakase.plus.realdebrid import RealDebridClient
from omakase.plus.web_playback_catalog import personal_scope
from tests.plus.test_local_ui_and_transfers import _clear_login_state  # noqa: F401
from tests.plus.test_local_ui_and_transfers import client as _web_client  # noqa: F401

NOW = "2026-12-03T00:00:00Z"
HEAT = "tt0113277"
OWNER, OTHER = 1, 2


@pytest.fixture
def house(tmp_path, monkeypatch):
    """A server with an owner, a second account and an empty library."""
    lib = tmp_path / "library"
    for category in ("movies", "tv", "anime", "anime-movies"):
        (lib / category).mkdir(parents=True)
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib))
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    local_library.invalidate_cache()
    db = sqlite3.connect(tmp_path / "local.db", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    run_migrations(db)
    db.executemany(
        "INSERT INTO users(id, email, password_hash) VALUES (?, ?, 'x')",
        [(OWNER, "owner@example.invalid"), (OTHER, "other@example.invalid")],
    )
    db.commit()
    yield db, lib
    db.close()
    local_library.invalidate_cache()


def put(lib: Path, relpath: str, data: bytes = b"made up") -> Path:
    path = lib / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    local_library.invalidate_cache()
    return path


def add_movie(db, user_id, imdb_id=HEAT, title="Heat", year=1995, tmdb_id=949):
    movies_store.upsert_movie(
        db,
        user_id,
        {"imdb_id": imdb_id, "tmdb_id": tmdb_id, "title": title, "year": year},
        now=NOW,
    )
    movies_store.ensure_request(db, user_id, imdb_id, now=NOW, edition=None)


def add_anime(db, user_id, anilist_id=5, title="Made Up Show"):
    monitor_id = upsert_monitor(
        db,
        user_id=user_id,
        anilist_id=anilist_id,
        title=title,
        format="TV",
        release_status="FINISHED",
        season_number=1,
        expected_episodes=1,
        aired_episodes=1,
        active=True,
    )
    db.execute(
        "INSERT INTO for_you_requests (user_id, kind, title_id, title) VALUES (?, 'anime', ?, ?)",
        (user_id, anilist_id, title),
    )
    db.commit()
    return monitor_id


def finish_watching(db, user_id, monitor_id, anilist_id=5):
    db.execute(
        """INSERT INTO watch_entries (user_id, monitor_id, anilist_id, season_number, status,
           progress_episodes, episode_total, completed_at, last_source)
           VALUES (?, ?, ?, 1, 'completed', 1, 1, ?, 'manual')""",
        (user_id, monitor_id, anilist_id, NOW),
    )
    db.commit()


def anime_file(lib, anilist_id=5):
    return put(lib, f"anime/Made Up Show {{anilist-{anilist_id}}}/Season 01/Show - 01.mkv")


def hold(db, user_id, domain, canonical_id, version, *, season=0, episode=0, seconds_ago=0):
    """The row an Apple TV or iPhone player keeps while it has a title open."""
    now = time.time()
    db.execute(
        """INSERT INTO native_playback_holds (media_id, user_id, library_id, domain, canonical_id,
           season_number, episode_number, media_version, last_seen, expires_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            f"media-{user_id}",
            user_id,
            personal_scope(db, user_id).library_id,
            domain,
            str(canonical_id),
            season,
            episode,
            version,
            now - seconds_ago,
            now + 3600,
        ),
    )
    db.commit()


def watch(db, user_id, domain, canonical_id, path: Path, **kwargs):
    """Say that an account's app has this file open, as the native players record it.

    ``canonical_id`` is the AniList, IMDb or TMDB id. The version is a digest of the
    file's identity and its version, never the file version alone.
    """
    local_library.invalidate_cache()
    entry = next(e for e in local_library._scan_library() if e.path == path.resolve())
    identity = hashlib.sha256(f"local:{entry.relpath}".encode()).hexdigest()
    hold(db, user_id, domain, canonical_id, digest([identity, entry.version]), **kwargs)


def delete(db, user_id, kind, title_id):
    return asyncio.run(for_you.delete_request(db, user_id, kind, str(title_id), delete_files=True))


def count(db, table):
    return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


class _Recorder:
    """Stands in for Radarr, Sonarr or qBittorrent and records every call."""

    def __init__(self):
        self.calls: list[str] = []

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        async def answer(*_, **__):
            self.calls.append(name)
            return []

        return answer


# -- who may delete ----------------------------------------------------------------


def test_the_owner_is_the_oldest_account(house):
    db, _ = house

    assert server_files.server_owner_id(db) == OWNER
    assert server_files.may_delete(db, OWNER) and not server_files.may_delete(db, OTHER)


def test_another_account_cannot_delete_a_shared_movie_and_only_loses_its_request(
    house, monkeypatch
):
    db, lib = house
    movie = put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
    add_movie(db, OTHER)
    service = _Recorder()
    monkeypatch.setattr(connections, "radarr_client_for_user", lambda *_: service)
    monkeypatch.setattr(connections, "qbittorrent_provider_for_user", lambda *_, **__: service)

    result = delete(db, OTHER, "movie", HEAT)

    assert movie.exists() and service.calls == []
    assert result["files_kept"] and result["deleted_files"] == 0
    assert count(db, "movie_requests") == 0


def test_another_account_cannot_delete_a_shared_anime(house):
    db, lib = house
    episode = anime_file(lib)
    monitor = add_anime(db, OTHER)
    finish_watching(db, OTHER, monitor)

    preview = title_removal.title_removal_preview(db, user_id=OTHER, monitor_id=monitor)
    bulk = title_removal.bulk_title_removal_preview(db, user_id=OTHER, monitor_ids=[monitor])
    with pytest.raises(title_removal.TitleRemovalError, match="Only the server owner"):
        title_removal.request_title_removal(
            db,
            user_id=OTHER,
            monitor_id=monitor,
            confirmation="Made Up Show",
            requested_at=NOW,
        )

    assert not preview["may_delete_files"] and not preview["can_delete_media"]
    assert preview["local_file_count"] == 0 and preview["server_file_count"] == 1
    assert list(bulk["blocked"]) == [{"monitor_id": monitor, "reason": server_files.NOT_OWNER}]
    assert delete(db, OTHER, "anime", 5)["files_kept"]
    assert episode.exists()
    assert count(db, "for_you_requests") == 0
    assert db.execute("SELECT active FROM media_monitors").fetchone()[0] == 0


def test_the_owner_can_delete_local_files_that_have_no_download_record(house):
    db, lib = house
    episode = anime_file(lib)
    monitor = add_anime(db, OWNER)
    finish_watching(db, OWNER, monitor)

    preview = title_removal.title_removal_preview(db, user_id=OWNER, monitor_id=monitor)
    bulk = title_removal.bulk_title_removal_preview(db, user_id=OWNER, monitor_ids=[monitor])
    result = title_removal.request_title_removal(
        db,
        user_id=OWNER,
        monitor_id=monitor,
        confirmation="Made Up Show",
        requested_at=NOW,
    )

    assert preview["can_delete_media"] and not bulk["blocked"]
    assert result["status"] in {"plex_removed", "awaiting_plex"}
    assert not episode.exists()


@pytest.mark.parametrize("kind", ["movie", "anime"])
def test_nothing_is_deleted_while_another_account_is_watching(house, kind):
    db, lib = house
    if kind == "movie":
        path = put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
        add_movie(db, OWNER)
        watch(db, OTHER, "movie", HEAT, path)
        title_id, table = HEAT, "movie_requests"
    else:
        path = anime_file(lib)
        add_anime(db, OWNER)
        watch(db, OTHER, "anime", 5, path, season=1, episode=1)
        title_id, table = 5, "for_you_requests"

    with pytest.raises(for_you.DeletionRefused) as refused:
        delete(db, OWNER, kind, title_id)

    assert str(refused.value) == server_files.IN_USE and refused.value.code == "busy"
    assert path.exists() and count(db, table) == 1
    if kind == "anime":
        monitor = db.execute("SELECT id FROM media_monitors").fetchone()[0]
        with pytest.raises(title_removal.TitleRemovalError, match="Someone else is watching"):
            title_removal.request_title_removal(
                db,
                user_id=OWNER,
                monitor_id=monitor,
                confirmation="Made Up Show",
                requested_at=NOW,
            )
        assert path.exists()


@pytest.mark.parametrize("who,seconds_ago", [(OWNER, 0), (OTHER, 900)], ids=["myself", "stopped"])
def test_my_own_player_or_one_that_stopped_does_not_block(house, who, seconds_ago):
    db, lib = house
    movie = put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
    add_movie(db, OWNER)
    watch(db, who, "movie", HEAT, movie, seconds_ago=seconds_ago)

    assert delete(db, OWNER, "movie", HEAT)["deleted_files"] == 1
    assert not movie.exists()


def test_a_web_player_of_the_same_title_blocks_but_a_cloud_one_does_not(house):
    db, _ = house
    library = personal_scope(db, OTHER).library_id
    now = time.time()
    db.execute(
        """INSERT INTO web_playback_resumes (target_key, user_id, library_id, domain, canonical_id,
           season_number, episode_number, media_version, duration_seconds, updated_at)
           VALUES ('t', ?, ?, 'tv', '42', 1, 2, ?, 100, ?)""",
        (OTHER, library, "a" * 64, now),
    )
    db.execute(
        """INSERT INTO web_playback_sessions (session_id, target_key, user_id, binding_digest,
           snapshot_json, revision, created_at, expires_at, last_seen)
           VALUES ('s', 't', ?, 'b', '{"source":{"kind":"local-storage"}}', 0, ?, ?, ?)""",
        (OTHER, now, now + 600, now),
    )

    def watched():
        return server_files.watched_by_another(db, OWNER, domain="tv", canonical_id=42)

    assert watched()
    db.execute(
        """UPDATE web_playback_sessions SET snapshot_json='{"source":{"kind":"debrid-cloud"}}'"""
    )
    assert not watched()


@pytest.mark.parametrize("domain", ["anime", "anime-film"])
@pytest.mark.parametrize(("playing", "watched"), [(5, True), (6, False)])
def test_anime_playback_is_matched_by_the_anilist_id_the_players_record(
    house, domain, playing, watched
):
    db, _ = house
    hold(db, OTHER, domain, playing, "b" * 64, episode=1)

    assert server_files.watched_by_another(db, OWNER, domain="anime", canonical_id=5) is watched


# -- the record comes before the deletion ------------------------------------------


def test_a_crash_while_deleting_a_requested_anime_is_finished_later(house, monkeypatch):
    db, lib = house
    episode = anime_file(lib)
    add_anime(db, OWNER)
    delete_files = local_library.delete_local_title_files

    def delete_then_die(paths):
        delete_files(paths)
        raise KeyboardInterrupt

    with monkeypatch.context() as crash:
        crash.setattr(local_library, "delete_local_title_files", delete_then_die)
        with pytest.raises(KeyboardInterrupt):
            delete(db, OWNER, "anime", 5)
    db.rollback()

    assert not episode.exists()
    assert db.execute("SELECT outcome FROM server_file_removals").fetchone()[0] == "pending"
    assert count(db, "anime_request_stops") == 1
    assert db.execute("SELECT status FROM package_receipts").fetchone()[0] == "active"

    asyncio.run(
        title_removal.process_provider_removals(
            db, provider_factory=lambda *_: None, completed_at=NOW
        )
    )

    assert db.execute("SELECT outcome FROM server_file_removals").fetchone()[0] == "deleted"
    assert db.execute("SELECT status FROM package_receipts").fetchone()[0] == "deleted"


# -- "delete request & files" lasts ------------------------------------------------


def test_a_deleted_anime_request_stays_deleted_until_it_is_asked_for_again(house, monkeypatch):
    db, lib = house
    episode = anime_file(lib)
    monitor = add_anime(db, OWNER)

    result = delete(db, OWNER, "anime", 5)

    assert not episode.exists() and result["deleted_files"] == 1
    receipt = db.execute("SELECT domain, status FROM package_receipts").fetchone()
    assert tuple(receipt) == ("anime", "deleted")
    assert media_sync._monitor_withdrawn(db, monitor)
    upsert_monitor(db, user_id=OWNER, anilist_id=5, title="Made Up Show", active=True)
    assert media_sync._keep_withdrawn_inactive(db, monitor)
    assert db.execute("SELECT active FROM media_monitors").fetchone()[0] == 0

    async def target(_):
        return SimpleNamespace(
            anilist_id=5,
            title="Made Up Show",
            search_titles=("Made Up Show",),
            genres=(),
            format="TV",
            status="FINISHED",
            season_number=1,
            season_year=2020,
            episodes=1,
            aired_episodes=1,
            next_airing_at=None,
        )

    monkeypatch.setattr(for_you, "_resolve_anime", target)
    asyncio.run(for_you.submit_request(db, OWNER, "anime", "5"))

    assert count(db, "anime_request_stops") == 0
    assert not media_sync._monitor_withdrawn(db, monitor)
    assert db.execute("SELECT active FROM media_monitors").fetchone()[0] == 1


def test_downloading_a_deleted_anime_again_from_its_receipt_lifts_the_stop(house):
    db, lib = house
    anime_file(lib)
    monitor = add_anime(db, OWNER)
    delete(db, OWNER, "anime", 5)
    receipt = db.execute("SELECT id FROM package_receipts").fetchone()[0]
    db.execute(
        """INSERT INTO package_receipt_sources
           (receipt_id, btih, magnet_uri, torrent_name, created_at)
           VALUES (?, ?, ?, 'Made Up Show', ?)""",
        (receipt, "a" * 40, "magnet:?xt=urn:btih:" + "a" * 40, NOW),
    )

    class Downloader:
        async def acquire(self, _magnet):
            return None

    asyncio.run(package_receipts.redownload_receipt(db, OWNER, receipt, qbit=Downloader()))

    assert not media_sync._monitor_withdrawn(db, monitor)
    assert db.execute("SELECT active FROM media_monitors").fetchone()[0] == 1


# -- Radarr as the only movie service ----------------------------------------------


class _Radarr:
    async def request_movie(self, imdb_id, *, tmdb_id=None, search=True):
        return {"title": "Heat", "year": 1995}


def test_a_request_to_radarr_alone_is_stored_and_shown(house, monkeypatch):
    db, _ = house
    movies_store.upsert_movie(
        db, OWNER, {"imdb_id": HEAT, "tmdb_id": 949, "title": "Heat", "year": 1995}, now=NOW
    )
    monkeypatch.setattr(connections, "radarr_client_for_user", lambda *_: _Radarr())

    model = asyncio.run(for_you.submit_request(db, OWNER, "movie", HEAT))

    assert movies_store.get_request(db, OWNER, HEAT)["code"] == "requested"
    shown = for_you.request_status(db, OWNER, "movie", HEAT)
    assert (shown["status_label"], shown["detail"]) == ("Requested", "Radarr has the request.")
    assert model is not None
    assert asyncio.run(for_you.refresh_request(db, OWNER, "movie", HEAT)) is not None


def test_a_radarr_request_for_a_title_not_browsed_before_is_still_stored(house):
    db, _ = house

    for_you.save_radarr_request(
        db, OWNER, HEAT, tmdb_id=949, radarr_movie={"title": "Heat", "year": 1995}
    )

    assert movies_store.get_movie(db, OWNER, HEAT)["title"] == "Heat"
    assert movies_store.get_request(db, OWNER, HEAT)["state"] == "requested"


# -- a silent service or a failed deletion is not a success ------------------------


class _SilentQB:
    category = "omakase"

    async def list_category_rows(self, _):
        raise QBittorrentError("offline")

    async def close(self):
        return None


def test_a_silent_qbittorrent_keeps_the_request_and_every_file(house, monkeypatch):
    db, lib = house
    movie = put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
    add_movie(db, OWNER)
    package_receipts.record_package_receipt(
        db, user_id=OWNER, domain="movie", canonical_id=HEAT, title="Heat", status="active"
    )
    monkeypatch.setattr(connections, "qbittorrent_provider_for_user", lambda *_, **__: _SilentQB())

    with pytest.raises(for_you.DeletionRefused) as refused:
        delete(db, OWNER, "movie", HEAT)

    assert refused.value.code == "silent"
    assert movie.exists() and count(db, "movie_requests") == 1
    assert db.execute("SELECT status FROM package_receipts").fetchone()[0] == "active"


def test_downloads_of_another_film_with_the_same_name_are_left_alone(house, monkeypatch):
    db, _ = house
    add_movie(db, OWNER, "tt1160419", "Dune", 2021, 438631)
    add_movie(db, OTHER, "tt0087182", "Dune", 1984, 841)
    removed: list[str] = []

    class QB:
        category = "radarr"

        async def list_category_rows(self, _):
            names = {"a": "Dune 2021 2160p", "b": "Dune 1984 1080p", "c": "Dune 1080p"}
            return [{"hash": h * 40, "name": n, "category": "radarr"} for h, n in names.items()]

        async def delete_category_items(self, hashes, **_):
            removed.extend(sorted(hashes))
            return len(removed)

        async def close(self):
            return None

    monkeypatch.setattr(connections, "qbittorrent_provider_for_user", lambda *_, **__: QB())

    asyncio.run(
        for_you.delete_arr_and_qb_torrents(
            db, OWNER, kind="movie", title="Dune", imdb_id="tt1160419"
        )
    )

    assert removed == ["a" * 40]


@pytest.mark.parametrize("status,gone", [(404, True), (503, False), (401, False)])
def test_only_not_found_means_real_debrid_no_longer_has_it(monkeypatch, status, gone):
    class Client:
        def __init__(self, **_):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def get(self, url, headers):
            return SimpleNamespace(status_code=status, headers={}, json=lambda: {})

    monkeypatch.setattr("omakase.plus.realdebrid.httpx.AsyncClient", Client)
    monkeypatch.setattr(RealDebridClient, "_check_response", lambda *_: None)
    account = RealDebridClient("made-up")

    if gone:
        assert asyncio.run(account.get_torrent("rd1")) is None
    else:
        with pytest.raises(ValueError):
            asyncio.run(account.get_torrent("rd1"))


def test_a_receipt_reads_deleted_once_a_queued_plex_removal_is_confirmed(house):
    db, _ = house
    add_movie(db, OWNER)
    package_receipts.record_package_receipt(
        db,
        user_id=OWNER,
        domain="movie",
        canonical_id=HEAT,
        title="Heat",
        status="active",
        now=NOW,
    )

    def shown(status="all"):
        return [r["status"] for r in package_receipts.list_receipts(db, OWNER, status=status)]

    assert shown() == ["active"] and shown("deleted") == []
    movies_store.update_request(
        db,
        OWNER,
        HEAT,
        now="2026-12-04T00:00:00.5+00:00",
        state="unavailable",
        code="copy_removed",
        detail=movies_store.COPY_REMOVED_DETAIL,
    )
    assert shown() == ["deleted"] and shown("active") == []


# -- lengths and copies ------------------------------------------------------------


def test_a_failed_probe_is_not_remembered(house, monkeypatch):
    _, lib = house
    movie = put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
    answers = [subprocess.TimeoutExpired("ffprobe", 6), SimpleNamespace(stdout="7200\n")]

    def probe(*_, **__):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(local_library.subprocess, "run", probe)

    assert local_library.probe_local_duration(movie) == 1440.0
    assert local_library.probe_local_duration(movie) == 7200.0
    assert local_library.probe_local_duration(movie) == 7200.0 and answers == []


def test_a_film_of_unknown_length_is_not_given_a_short_one(house, monkeypatch):
    db, lib = house
    put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
    add_movie(db, OWNER)
    monkeypatch.setattr(
        local_library.subprocess, "run", lambda *_, **__: SimpleNamespace(stdout="N/A")
    )

    source, _ = local_library.resolve_local_title(
        db, personal_scope(db, OWNER), "movie", HEAT, 0, 0
    )

    assert source.duration == 43_200.0


def test_a_cut_off_copy_to_another_disk_is_not_a_finished_episode(house, tmp_path, monkeypatch):
    db, lib = house
    monitor = add_anime(db, OWNER)
    download = put(tmp_path / "downloads", "Show - 01.mkv", b"whole episode")
    target = lib / "anime" / "Made Up Show {anilist-5}" / "Season 01"

    def other_disk(*_):
        raise OSError(errno.EXDEV, "cross-device link")

    def full(src, dest):
        Path(dest).write_bytes(b"who")
        raise OSError(errno.ENOSPC, "no space")

    def publish():
        return asyncio.run(
            local_publisher.publish_local_download(
                db, user_id=OWNER, monitor_id=monitor, source_paths=[download]
            )
        )

    monkeypatch.setattr(os, "link", other_disk)
    with monkeypatch.context() as cut:
        cut.setattr(shutil, "copy2", full)
        with pytest.raises(OSError, match="no space"):
            publish()
    assert list(target.iterdir()) == []

    publish()

    assert [p.name for p in target.iterdir()] == ["Show - 01.mkv"]
    assert (target / "Show - 01.mkv").read_bytes() == b"whole episode"


SEASON = "anime/Made Up Show {anilist-2}/Season 01"


@pytest.fixture
def download(house, tmp_path):
    """Put a finished download of these files into the library."""
    db, _ = house
    monitor = follow(db, 2, "Made Up Show", season=1)

    def finish(*names):
        files = [put(tmp_path / "dl", name, name.encode()) for name in names]
        asyncio.run(
            local_publisher.publish_local_download(
                db, user_id=OWNER, monitor_id=monitor, source_paths=files
            )
        )
        local_library.invalidate_cache()

    return finish


@pytest.mark.parametrize("status", ["active", "redownloading"])
def test_the_extras_of_every_download_go_with_the_title(house, download, status):
    db, lib = house
    download("Show - 01.mkv", "Show NCOP.mkv", "Show Bonus.mkv")
    (lib / SEASON / "Show Bonus.mkv").unlink()  # the owner's own doing
    db.execute("UPDATE package_receipts SET status = ?", (status,))
    download("Show - 02.mkv")
    download("Show - 01.mkv", "Show NCOP.mkv")  # checked again, and nothing is new
    put(lib, f"{SEASON}/Mine.mkv")  # and this did not come from Omakase
    local_library.invalidate_cache()

    named = db.execute("SELECT filename FROM package_receipt_files ORDER BY filename")
    assert [row[0] for row in named] == ["Show - 01.mkv", "Show - 02.mkv", "Show NCOP.mkv"]
    assert db.execute("SELECT file_count FROM package_receipts").fetchone()[0] == 3
    assert delete(db, OWNER, "anime", 2)["deleted_files"] == 3
    assert names_left(lib) == ["Mine.mkv"]


@pytest.mark.parametrize(
    "when",
    ["replaced", "replaced last", "there first", "listed by 1.2.0", "after a removal", "and again"],
)
def test_a_file_of_the_owner_under_the_name_of_an_extra_stays(house, download, when):
    db, lib = house
    mine = f"{SEASON}/Show Bonus.mkv"
    if when == "there first":
        put(lib, mine, b"my own file")
    download("Show - 01.mkv", "Show Bonus.mkv")
    if when.startswith("replaced"):
        (lib / mine).unlink()  # it shares its content with the download
        put(lib, mine, b"my own file")
        if when == "replaced":
            download("Show - 02.mkv")
    elif when == "listed by 1.2.0":
        (lib / mine).unlink()
        put(lib, mine, b"my own file")  # that version noted whatever had the name
        db.execute("UPDATE package_receipt_files SET bytes = 11 WHERE filename = 'Show Bonus.mkv'")
        download("Show - 01.mkv", "Show Bonus.mkv")
        assert db.execute("SELECT file_count FROM package_receipts").fetchone()[0] == 1
    elif when != "there first":
        assert delete(db, OWNER, "anime", 2)["deleted_files"] == 2
        put(lib, mine, b"Show Bonus.mkv")  # even one that looks the same
        if when == "and again":
            download("Show - 01.mkv")
        else:
            put(lib, f"{SEASON}/Show - 01.mkv")
    local_library.invalidate_cache()

    assert delete(db, OWNER, "anime", 2)["deleted_files"] == (2 if when == "replaced" else 1)
    assert names_left(lib) == ["Show Bonus.mkv"]


@pytest.mark.parametrize("given_up", [False, True])
def test_others_can_save_while_a_download_is_copied(house, tmp_path, monkeypatch, given_up):
    """And a title that is removed during the copy does not come back through it."""
    db, lib = house
    monitor = add_anime(db, OWNER)
    download = put(tmp_path / "downloads", "Show - 01.mkv", b"whole episode")
    copy, database = shutil.copy2, db.execute("PRAGMA database_list").fetchone()[2]
    db.execute("UPDATE media_monitors SET title = title")  # not committed yet

    def other_disk(*_):
        raise OSError(errno.EXDEV, "cross-device link")

    def slow(src, dest):
        with closing(sqlite3.connect(database, timeout=0)) as other:
            other.execute("UPDATE users SET email = email")
            other.commit()
        copy(src, dest)

    monkeypatch.setattr(os, "link", other_disk)
    monkeypatch.setattr(shutil, "copy2", slow)
    result = asyncio.run(
        local_publisher.publish_local_download(
            db,
            user_id=OWNER,
            monitor_id=monitor,
            source_paths=[download],
            withdrawn=lambda: given_up,
        )
    )

    assert result["published"] == (0 if given_up else 1)
    assert names_left(lib) == ([] if given_up else ["Show - 01.mkv"])
    assert download.exists()


def test_a_full_disk_leaves_nothing_of_a_title_that_was_removed_meanwhile(
    house, tmp_path, monkeypatch
):
    db, lib = house
    monitor = add_anime(db, OWNER)
    downloads = [put(tmp_path / "dl", f"Show - 0{number}.mkv") for number in (1, 2)]
    link, removed = os.link, []

    def second_fails(src, dest):
        if "02" in str(src):
            removed.append(True)
            raise OSError(errno.ENOSPC, "no space")
        link(src, dest)

    monkeypatch.setattr(os, "link", second_fails)
    with pytest.raises(OSError, match="no space"):
        asyncio.run(
            local_publisher.publish_local_download(
                db,
                user_id=OWNER,
                monitor_id=monitor,
                source_paths=downloads,
                withdrawn=lambda: bool(removed),
            )
        )

    assert names_left(lib) == [] and all(path.exists() for path in downloads)


# -- the pages ---------------------------------------------------------------------


def _sign_up(client: TestClient, email: str) -> tuple[int, str]:
    os.environ["OMAKASE_PLUS_INVITE"] = "test123"  # cleared again after each test
    client.cookies.clear()
    answer = client.post(
        "/plus/signup",
        data={
            "email": email,
            "password": "secret123",
            "confirm_password": "secret123",
            "invite_code": "test123",
        },
        follow_redirects=False,
    )
    assert answer.status_code == 302
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        uid = db.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]
        from omakase.plus.secrets import store_secret

        store_secret(db, uid, "preferred_playback_provider", "local")
        db.commit()
    page = client.get("/plus/requests").text
    csrf = page.split('name="csrf_token" value="', 1)[1].split('"', 1)[0]
    return uid, csrf


def _with_db(site, work):
    with sqlite3.connect(site.db_path) as db:
        db.row_factory = sqlite3.Row
        result = work(db)
        db.commit()
    return result


@pytest.fixture
def web(request):
    return request.getfixturevalue("_web_client")


@pytest.fixture
def heat(web, tmp_path, monkeypatch):
    lib = tmp_path / "shared-library"
    movie = put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib))
    local_library.invalidate_cache()
    return movie


def test_the_movie_pages_keep_another_accounts_hands_off_shared_files(web, heat, monkeypatch):
    _sign_up(web, "owner@example.com")
    other, csrf = _sign_up(web, "other@example.com")
    _with_db(web, lambda db: add_movie(db, other))

    review = web.post(
        f"/plus/movies/{HEAT}/remove", data={"csrf_token": csrf, "decision": "delete"}
    )
    asked = web.post(
        f"/plus/requests/movie/{HEAT}/delete", data={"csrf_token": csrf, "delete_files": "1"}
    )

    assert review.status_code == 403 and server_files.NOT_OWNER in review.text
    assert asked.status_code == 200 and server_files.NOT_OWNER in asked.text
    assert "Downloaded files were kept." in asked.text
    assert heat.exists()


def test_the_receipt_stays_until_the_movie_file_is_really_gone(web, heat, monkeypatch):
    owner, csrf = _sign_up(web, "owner@example.com")
    _with_db(web, lambda db: add_movie(db, owner))

    def remove():
        return web.post(
            f"/plus/movies/{HEAT}/remove",
            data={"csrf_token": csrf, "decision": "delete"},
            follow_redirects=False,
        )

    def receipt():
        return _with_db(
            web, lambda db: db.execute("SELECT status FROM package_receipts").fetchone()[0]
        )

    with monkeypatch.context() as locked:
        locked.setattr(local_library, "delete_local_title_files", lambda _: ([], ["in use"]))
        assert remove().status_code == 422
    assert receipt() == "active" and heat.exists()

    assert remove().status_code == 303
    assert receipt() == "deleted" and not heat.exists()


def test_a_radarr_request_from_the_movie_page_is_stored(web, monkeypatch):
    owner, csrf = _sign_up(web, "owner@example.com")
    monkeypatch.setattr(connections, "radarr_client_for_user", lambda *_: _Radarr())

    answer = web.post(
        "/plus/movies/request",
        data={"csrf_token": csrf, "imdb_id": HEAT, "tmdb_id": "949"},
        follow_redirects=False,
    )

    assert answer.status_code == 303
    assert _with_db(web, lambda db: movies_store.get_request(db, owner, HEAT))["code"] == (
        "requested"
    )


def test_a_cleanup_that_was_refused_is_not_reported_as_done(web, monkeypatch):
    from omakase.plus import media_cleanup_bulk
    from omakase.plus.providers import playback

    _, csrf = _sign_up(web, "owner@example.com")
    cloud = playback.Selection(playback.PROVIDERS["realdebrid"], saved="realdebrid", source="s")
    monkeypatch.setattr(playback, "select", lambda *_: cloud)

    async def refused(*_, **__):
        stays = {"id": HEAT, "title": "Heat", "reason": server_files.CLOUD_REFUSED}
        return {"removed": ["tt0000001"], "failures": [stays], "cloud_silent": False}

    monkeypatch.setattr(media_cleanup_bulk, "execute_cleanup", refused)

    answer = web.post(
        "/plus/movies/completed/cleanup/execute",
        data={"csrf_token": csrf, "item_id": HEAT},
        follow_redirects=False,
    )

    assert answer.status_code == 409
    assert f"1 title was deleted. Heat: {server_files.CLOUD_REFUSED}" in answer.text


# -- a page of anime does each file's work once -------------------------------------


def test_a_library_page_does_not_repeat_work_for_every_show(house, monkeypatch):
    db, lib = house
    shows, each = 30, 4
    monitors = []
    for show_number in range(1, shows + 1):
        title = f"Made Up {show_number}"
        monitors.append(add_anime(db, OWNER, anilist_id=show_number, title=title))
        for number in range(1, each + 1):
            path = put(lib, f"anime/{title}/{title} - {number:02d}.mkv")
            db.execute(
                """INSERT INTO media_assets (monitor_id, torrent_hash, source_title,
                   storage_backend, storage_locator) VALUES (?, ?, 'x', 'local', ?)""",
                (monitors[-1], f"{show_number:02d}{number:038d}", path.relative_to(lib).as_posix()),
            )
    db.commit()
    work: Counter = Counter()

    def counted(name, real):
        def run(*args):
            work[name] += 1
            return real(*args)

        return run

    for name in ("_stored_claims", "_path_key"):
        monkeypatch.setattr(local_library, name, counted(name, getattr(local_library, name)))
    media_file = local_library.LocalMediaFile
    monkeypatch.setattr(media_file, "__eq__", counted("compare", media_file.__eq__))

    for monitor in monitors:
        assert len(local_library.local_anime_episodes(db, OWNER, monitor)) == each

    files = shows * each
    assert work["_stored_claims"] == 1
    assert work["_path_key"] <= 2 * files
    assert work["compare"] <= files


# -- another season stays ----------------------------------------------------------


def follow_season_one(db, expected: int | None, title="Show"):
    monitor = add_anime(db, OWNER, anilist_id=1, title=title)
    db.execute(
        "UPDATE media_monitors SET expected_episodes = ?, aired_episodes = ? WHERE id = ?",
        (expected, expected or 0, monitor),
    )
    db.commit()
    return monitor


def names_left(lib) -> list[str]:
    return sorted(path.name for path in lib.rglob("*.mkv"))


@pytest.mark.parametrize("sequel", ["", "Show Final Arc"], ids=["not followed", "other name"])
@pytest.mark.parametrize("how", ["request", "title"])
def test_deleting_the_first_season_leaves_the_second(house, sequel, how):
    db, lib = house
    for number in range(1, 12):
        put(lib, f"anime/Show/Season 01/Show S01E{number:02d}.mkv")
    for number in range(1, 14):
        put(lib, f"anime/Show/Season 02/Show S02E{number:02d}.mkv")
    monitor = follow_season_one(db, 11)
    if sequel:
        add_anime(db, OWNER, anilist_id=2, title=sequel)

    if how == "request":
        result = delete(db, OWNER, "anime", 1)
        assert result["deleted_files"] == 11 and result["unclear_files"] == 13
    else:
        preview = title_removal.title_removal_preview(db, user_id=OWNER, monitor_id=monitor)
        removal = title_removal.request_title_removal(
            db, user_id=OWNER, monitor_id=monitor, confirmation="Show", requested_at=NOW
        )
        outcome = title_removal.removal_outcome(db, removal["id"])
        assert preview["local_file_count"] == 11 and preview["unclear_file_count"] == 13
        assert outcome["local_files"] and "13 local files kept on this server." in (
            title_removal._receipt(outcome)
        )
        assert db.execute("SELECT status FROM package_receipts").fetchone()[0] == "deleted"

    assert names_left(lib) == [f"Show S02E{number:02d}.mkv" for number in range(1, 14)]


@pytest.mark.parametrize("sequel", ["", "Show Final Arc", "Show Season 2"])
@pytest.mark.parametrize("left", ["after season 1", "from the start"])
def test_season_two_stays_when_season_one_is_not_there(house, sequel, left):
    db, lib = house
    for number in range(1, 12 if left == "after season 1" else 1):
        put(lib, f"anime/Show/Season 01/Show S01E{number:02d}.mkv")
    for number in range(1, 14):
        put(lib, f"anime/Show/Season 02/Show S02E{number:02d}.mkv")
    monitor = follow_season_one(db, 11)
    if sequel:
        add_anime(db, OWNER, anilist_id=2, title=sequel)
    if left == "after season 1":
        delete(db, OWNER, "anime", 1)

    preview = title_removal.title_removal_preview(db, user_id=OWNER, monitor_id=monitor)
    with contextlib.suppress(for_you.DeletionRefused):  # nothing here is surely this one's
        assert delete(db, OWNER, "anime", 1)["deleted_files"] == 0
    with pytest.raises(title_removal.TitleRemovalError):
        title_removal.request_title_removal(
            db, user_id=OWNER, monitor_id=monitor, confirmation="Show", requested_at=NOW
        )

    assert preview["local_file_count"] == 0
    assert names_left(lib) == [f"Show S02E{number:02d}.mkv" for number in range(1, 14)]


@pytest.mark.parametrize("name", ["Season 01/Show S01E{0:02d}", "Show - {0:02d}"])
@pytest.mark.parametrize("times", [1, 2])
def test_episodes_past_the_end_of_an_entry_stay(house, name, times):
    """A second part goes by the same season and has its own entry on AniList."""
    db, lib = house
    for number in range(1, 25):
        put(lib, f"anime/Show/{name.format(number)}.mkv")
    follow_season_one(db, 12)

    for _ in range(times):
        with contextlib.suppress(for_you.DeletionRefused):
            delete(db, OWNER, "anime", 1)

    assert len(names_left(lib)) == 12 and names_left(lib)[0].endswith("13.mkv")


@pytest.mark.parametrize("expected", [24, 12, None])
def test_numbers_that_run_on_over_season_folders(house, expected):
    db, lib = house
    for number in range(1, 25):
        put(lib, f"anime/Show/Season {1 + (number > 12):02d}/Show - {number:02d}.mkv")
    monitor = follow_season_one(db, expected)

    assert len(local_library.local_anime_episodes(db, OWNER, monitor)) == 24  # all still play
    result = delete(db, OWNER, "anime", 1)

    assert result["deleted_files"] == 12 and result["unclear_files"] == 12
    assert names_left(lib) == [f"Show - {number:02d}.mkv" for number in range(13, 25)]


def test_a_sequel_deletes_its_own_season(house):
    db, lib = house
    put(lib, "anime/Show/Season 01/Show S01E01.mkv")
    put(lib, "anime/Show Season 2/Season 02/Show Season 2 S02E01.mkv")
    add_anime(db, OWNER, anilist_id=2, title="Show Season 2")
    db.execute("UPDATE media_monitors SET season_number = NULL")
    db.commit()

    assert delete(db, OWNER, "anime", 2)["deleted_files"] == 1
    assert names_left(lib) == ["Show S01E01.mkv"]


def test_every_copy_of_an_episode_goes_and_an_opening_is_mentioned(house):
    db, lib = house
    put(lib, "anime/Show/Show - 01 [720p].mkv")
    put(lib, "anime/Show/Show - 01 [1080p].mkv")
    put(lib, "anime/Show/Show - Opening.mkv")
    follow_season_one(db, 1)

    result = delete(db, OWNER, "anime", 1)

    assert (result["deleted_files"], result["unclear_files"]) == (2, 1)
    assert names_left(lib) == ["Show - Opening.mkv"]


def follow(db, anilist_id, title, *, format="TV", season=1, episodes=12):
    monitor = add_anime(db, OWNER, anilist_id=anilist_id, title=title)
    db.execute(
        """UPDATE media_monitors SET format = ?, season_number = ?, expected_episodes = ?,
               aired_episodes = ? WHERE id = ?""",
        (format, season, episodes, episodes, monitor),
    )
    db.commit()
    return monitor


def delete_twice(db, anilist_id) -> list[int]:
    """What each of two deletions in a row removed. -1 stands for refused."""
    counts = []
    for _ in range(2):
        try:
            counts.append(delete(db, OWNER, "anime", anilist_id)["deleted_files"])
        except for_you.DeletionRefused as refused:
            assert f"{{anilist-{anilist_id}}}" in str(refused)  # what to do about it
            counts.append(-1)
    return counts


def test_deleting_a_film_leaves_the_series_of_the_same_name(house):
    db, lib = house
    put(lib, "anime-movies/Show/Show.mkv")
    series = ["Show OVA.mkv", "Show Opening.mkv", "Show S01E01.mkv", "Show.mkv"]
    for name in series:
        put(lib, f"anime/Show/{name}")
    follow(db, 1, "Show", episodes=1)
    follow(db, 9, "Show", format="MOVIE", season=None, episodes=1)

    assert delete_twice(db, 9) == [1, -1]
    assert names_left(lib) == series and not (lib / "anime-movies/Show/Show.mkv").exists()


@pytest.mark.parametrize(
    "others",
    [
        ["Made Up Film 2", "Made Up Film 3"],
        ["Made Up Film (Part 2)", "Made Up Film The Return 1080p"],
        ["Made Up Film - 02", "Made.Up.Film.II.1080p"],
        ["Made Up Film BD Special", "[Made Up Film 2] BD"],
        ["Made Up Film 1080p Part 2", "[OVA] Made Up Film"],
    ],
)
def test_deleting_one_film_leaves_the_others_in_its_folder(house, others):
    db, lib = house
    own = ["Made Up Film", "[Group] Made Up Film [1080p][0123ABCD]", "Made.Up.Film.2160p.WEB-GRP"]
    for name in (*own, *others):
        put(lib, f"anime-movies/Made Up Film/{name}.mkv")
    follow(db, 1, "Made Up Film", format="MOVIE", season=None, episodes=1)

    assert delete_twice(db, 1) == [3, -1]
    assert names_left(lib) == sorted(f"{name}.mkv" for name in others)


def test_deleting_a_movie_leaves_the_others_in_its_folder(house):
    db, lib = house
    for name in ("Heat", "Heat.1995.1080p.BluRay", "Heat 2", "Heat BD Extras", "Heat Season 2"):
        put(lib, f"movies/Heat/{name}.mkv")
    add_movie(db, OWNER)

    assert delete(db, OWNER, "movie", HEAT)["deleted_files"] == 2
    assert names_left(lib) == ["Heat 2.mkv", "Heat BD Extras.mkv", "Heat Season 2.mkv"]


@pytest.mark.parametrize(
    "other",
    [
        "Show S2 - 01.mkv",
        "[Group] Show 2nd Season - 01 (1080p).mkv",
        "Show Season 2 S01E01.mkv",
        "Show 2 - 01.mkv",
        "Show Final Arc - 01.mkv",
        "Show (Part 2) - 01.mkv",
        "S02/Show - 01.mkv",
        "Final Arc/Show - 01.mkv",
        "Specials/Show - 01.mkv",
        "Season 02/Show S01E01.mkv",
        "BD Season 2/Show - 01.mkv",
        "[Season 2]/Show - 01.mkv",
        "[Group] Show BD S2 - 01.mkv",
        "[Group] Show (BD S2) - 01.mkv",
        "[Group] Show BD Special - 01.mkv",
        "BD Extras/Show - 01.mkv",
        "[OVA] Show - 01.mkv",
        "Show - 01 [S2].mkv",
        "Show - 01 (OVA).mkv",
        "Show - 01-24.mkv",
        "Show S01E12-E24.mkv",
        "Show S01E12-E24 1080p.mkv",
        "Show.S01E01.OVA.1080p.BluRay.x264-GRP.mkv",
        "Show - 01 2nd Season 1080p.mkv",
    ],
)
def test_another_season_is_recognised_by_how_its_files_are_called(house, other):
    db, lib = house
    put(lib, "anime/Show/Season 01/[Group] Show - 01 (1080p) [0123ABCD].mkv")
    put(lib, "anime/Show/Season 01/Show.S01E02.1080p.mkv")
    path = put(lib, f"anime/Show/{other}")
    follow(db, 1, "Show")

    assert delete_twice(db, 1) == [2, -1]
    assert names_left(lib) == [path.name]


def test_the_other_names_of_a_show_are_known(house):
    db, lib = house
    put(lib, "anime/Show/[Group] Bangumi - 01.mkv")
    put(lib, "anime/Show/[Group] Bangumi Yuukaku - 01.mkv")
    monitor = follow(db, 1, "Show")
    db.execute(
        "UPDATE media_monitors SET search_titles_json = ? WHERE id = ?", ('["Bangumi"]', monitor)
    )
    db.commit()

    assert delete_twice(db, 1) == [1, -1]
    assert names_left(lib) == ["[Group] Bangumi Yuukaku - 01.mkv"]


@pytest.mark.parametrize(
    "name", ["[Group] Show - {0}", "Show S01E{1:02d}", "[Group] Bangumi - {0}"]
)
@pytest.mark.parametrize(("title", "season"), [("Show Season 2", 2), ("Show Season 2", None)])
def test_omakase_can_delete_what_it_downloaded_itself(house, tmp_path, name, title, season):
    """The folder it makes carries the id, whatever the release calls its files."""
    db, lib = house
    monitor = follow(db, 2, title, season=season)
    downloads = [
        put(tmp_path / "dl", f"{name.format(number + 12, number)}.mkv", bytes([number]))
        for number in (1, 2, 3)
    ]
    asyncio.run(
        local_publisher.publish_local_download(
            db, user_id=OWNER, monitor_id=monitor, source_paths=downloads
        )
    )
    folder = next((lib / "anime").iterdir()).name
    put(lib, f"anime/{folder}/Season 03/Show - 01.mkv")
    local_library.invalidate_cache()

    assert delete(db, OWNER, "anime", 2)["deleted_files"] == 3
    assert names_left(lib) == ["Show - 01.mkv"]


def test_omakase_can_delete_its_download_after_the_season_was_counted_again(house, tmp_path):
    db, lib = house
    monitor = follow(db, 2, "Show Final Arc", season=1)
    names = ["Show Final Arc - 01.mkv", "Show NCOP.mkv", "S1-02.mkv"]
    downloads = [put(tmp_path / "dl", name, name.encode()) for name in names]
    asyncio.run(
        local_publisher.publish_local_download(
            db, user_id=OWNER, monitor_id=monitor, source_paths=downloads
        )
    )
    db.execute("UPDATE media_monitors SET season_number = 2 WHERE id = ?", (monitor,))
    db.commit()
    folder = next((lib / "anime").iterdir()).name
    put(lib, f"anime/{folder}/Season 01/Show - 01.mkv")  # nobody says whose this is
    local_library.invalidate_cache()

    assert delete(db, OWNER, "anime", 2)["deleted_files"] == 3
    assert names_left(lib) == ["Show - 01.mkv"]


@pytest.mark.parametrize(
    ("files", "followed", "delete_id", "left"),
    [
        (["Show!/Show! - 01"], [2], 2, ["Show! - 01"]),
        (["Show! (2016)/Show! - 01"], [2], 2, ["Show! - 01"]),
        (["Show/Show - 01"], [2], 2, ["Show - 01"]),
        (["Show!/Show! - 01", "Show!!/Show!! - 01"], [2], 2, ["Show! - 01"]),
        (["Show! (2016)/Show! - 01", "Show! (2016)/Show!! - 01"], [1, 2], 1, ["Show!! - 01"]),
        (["Show!! (2017)/Show - 01"], [1], 1, ["Show - 01"]),
    ],
)
def test_seasons_that_differ_only_in_signs(house, files, followed, delete_id, left):
    db, lib = house
    for file in files:
        put(lib, f"anime/{file}.mkv")
    for number in followed:
        follow(db, number, "Show" + "!" * number, season=number)
        title_matching.record_release_year(db, number, 2015 + number)
    db.commit()

    delete_twice(db, delete_id)
    assert names_left(lib) == [f"{name}.mkv" for name in left]


@pytest.mark.parametrize(
    ("name", "other", "stays"),
    [
        ("Show", "Show", "Show◎"),
        ("Show!!", "Show! 2nd Season", "Show!"),
        ("Show!!", "Show! Second Season", "Show!"),
        ("Show!!", "Show! 2", "Show!"),
    ],
)
def test_signs_of_a_season_nobody_follows(house, name, other, stays):
    """Another name such as "Show! 2nd Season" must not make a plain "Show!" fit."""
    db, lib = house
    put(lib, f"anime/{stays}/{stays} - 01.mkv")
    put(lib, f"anime/{name}/{name} - 02.mkv")
    follow(db, 1, name)
    db.execute("UPDATE media_monitors SET search_titles_json=?", (json.dumps([name, other]),))
    db.commit()

    delete_twice(db, 1)
    assert names_left(lib) == [f"{stays} - 01.mkv"]


@pytest.mark.parametrize(
    ("name", "season", "file"),
    [
        ("Show♡", 2, "Show♡/Show - 01"),
        ("Show!!", 2, "Show!!/Show - 01"),
        ("Show!!", 1, "Show!!/Show!!# - 01"),
        ("Show!!", 1, "Show!!/Show!!♯ - 01"),
    ],
)
def test_a_sign_on_the_folder_does_not_vouch_for_the_file(house, name, season, file):
    db, lib = house
    path = put(lib, f"anime/{file}.mkv")
    follow(db, 1, name, season=season)

    delete_twice(db, 1)
    assert names_left(lib) == [path.name]


@pytest.mark.parametrize("title", ["Show", "Show♡", "Show Season 2"])
@pytest.mark.parametrize("episode", ["- 05", "S01E05"])
def test_two_anime_of_one_name_keep_what_may_be_the_others(house, title, episode):
    """A recorded file makes the folder one anime's, but not each file in it."""
    db, lib = house
    episode = episode.replace("S01", "S02") if "2" in title else episode
    own = put(lib, f"anime/{title}/{title.removesuffix(' Season 2')} {episode[:-1]}4.mkv")
    other = put(lib, f"anime/{title}/{title.removesuffix(' Season 2')} {episode}.mkv")
    season = 2 if "2" in title else 1
    monitor = follow(db, 1, title, season=season)
    follow(db, 2, title, season=season)
    title_matching.record_release_year(db, 1, 2003)
    title_matching.record_release_year(db, 2, 2024)
    db.execute(
        """INSERT INTO media_assets (monitor_id, torrent_hash, source_title, storage_backend,
               storage_locator) VALUES (?, ?, 'x', 'local', ?)""",
        (monitor, "a" * 40, own.relative_to(lib).as_posix()),
    )
    db.commit()

    delete_twice(db, 1)
    assert names_left(lib) == [other.name]


@pytest.mark.parametrize(
    "folder",
    [
        "Specials",
        "Part 2",
        "Show OVA",
        "Season 00",
        "BD Season 2",
        "Show Zero",
        "Final Season",
        "Second Season",
    ],
)
def test_a_tagged_folder_keeps_its_folders_for_something_else(house, folder):
    db, lib = house
    put(lib, "anime/Show {anilist-1}/Season 01/Whatever - 01.mkv")
    path = put(lib, f"anime/Show {{anilist-1}}/{folder}/Show - 02.mkv")
    follow(db, 1, "Show")

    assert delete_twice(db, 1) == [1, -1]
    assert names_left(lib) == [path.name]


def test_a_single_episode_without_a_number_is_not_called_deleted(house):
    db, lib = house
    path = put(lib, "anime/Made Up OVA/Made Up OVA.mkv")
    follow(db, 1, "Made Up OVA", format="OVA", episodes=1)

    assert delete_twice(db, 1) == [-1, -1] and path.exists()
    path.parent.rename(path.parent.with_name("Made Up OVA {anilist-1}"))  # as the message says
    local_library.invalidate_cache()
    assert delete(db, OWNER, "anime", 1)["deleted_files"] == 1
    assert names_left(lib) == []


# -- a show never takes another title's download -----------------------------------


def add_show(db, user_id, tmdb_id=111, title="Made Up Series", year=2023):
    db.execute(
        """INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at)
           VALUES (?, ?, json_object('title', ?, 'year', ?), ?)""",
        (user_id, tmdb_id, title, year, NOW),
    )
    db.execute(
        "INSERT INTO for_you_requests (user_id, kind, title_id, title) VALUES (?, 'tv', ?, ?)",
        (user_id, tmdb_id, title),
    )
    db.commit()


class _Downloads:
    """A qBittorrent holding the given downloads in the shared category."""

    category = "omakase"

    def __init__(self, names: dict[str, str], *, on_list=None, on_delete=None):
        self.names = names
        self.removed: list[str] = []
        self.on_list, self.on_delete = on_list, on_delete

    async def list_category_rows(self, _):
        if self.on_list:
            self.on_list()
        return [{"hash": h * 40, "name": n, "category": "omakase"} for h, n in self.names.items()]

    async def delete_category_items(self, hashes, **_):
        self.removed.extend(sorted(hashes))
        if self.on_delete:
            self.on_delete()
        return len(hashes)

    async def close(self):
        return None


def use(monkeypatch, *, qb=None, arr=None):
    monkeypatch.setattr(connections, "qbittorrent_provider_for_user", lambda *_, **__: qb)
    monkeypatch.setattr(connections, "radarr_client_for_user", lambda *_: arr)
    monkeypatch.setattr(connections, "sonarr_client_for_user", lambda *_: arr)


def test_a_show_leaves_the_downloads_of_an_anime_of_the_same_name(house, monkeypatch):
    db, _ = house
    add_show(db, OWNER, title="One Piece")
    monitor = add_anime(db, OTHER, anilist_id=21, title="ONE PIECE")
    db.execute(
        """INSERT INTO media_assets (monitor_id, torrent_hash, source_title)
           VALUES (?, ?, 'x')""",
        (monitor, "A" * 40),
    )
    db.commit()
    qb = _Downloads(
        {
            "a": "One Piece 2023 S02 1080p WEB",  # recorded as the anime's
            "b": "One Piece 2023 S01 1080p WEB",
            "c": "One Piece S21 1080p WEB",  # nobody recorded it, and the name is shared
        }
    )
    use(monkeypatch, qb=qb)

    asyncio.run(
        for_you.delete_arr_and_qb_torrents(db, OWNER, kind="tv", title="One Piece", tmdb_id=111)
    )

    assert qb.removed == ["b" * 40]


# -- movies and shows are written down before they go ------------------------------


class _Arr:
    """Radarr or Sonarr, doing whatever the test says when asked to delete."""

    def __init__(self, on_delete=lambda: None):
        self.on_delete = on_delete
        self.deleted = 0
        self.knows_it = True

    async def delete_movie_by_imdb(self, *_, **__):
        self.on_delete()
        self.deleted += self.knows_it
        return self.knows_it

    delete_series_by_tmdb = delete_movie_by_imdb


def a_title(db, lib, kind):
    """One movie or show of the owner's, with its file: (title id, path)."""
    if kind == "movie":
        path = put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
        add_movie(db, OWNER)
        return HEAT, path
    path = put(lib, "tv/Made Up Series {tmdb-111}/Season 01/Made Up Series S01E01.mkv")
    add_show(db, OWNER)
    return "111", path


def sweep(db):
    asyncio.run(
        title_removal.process_provider_removals(
            db, provider_factory=lambda *_: None, completed_at=NOW
        )
    )


def outcomes(db) -> list[str]:
    return [row[0] for row in db.execute("SELECT outcome FROM server_file_removals")]


def receipt_status(db) -> str:
    return db.execute("SELECT status FROM package_receipts").fetchone()[0]


@pytest.mark.parametrize("kind", ["movie", "tv"])
def test_a_crash_while_deleting_a_movie_or_show_is_finished_later(house, monkeypatch, kind):
    db, lib = house
    title_id, path = a_title(db, lib, kind)

    def die():
        raise KeyboardInterrupt

    use(monkeypatch, arr=_Arr(die))
    with pytest.raises(KeyboardInterrupt):
        delete(db, OWNER, kind, title_id)
    db.rollback()

    assert path.exists() and outcomes(db) == ["pending"] and receipt_status(db) == "active"
    sweep(db)  # too soon: the request may still be waiting for Radarr or Sonarr
    assert path.exists() and outcomes(db) == ["pending"]
    monkeypatch.setattr(server_files, "_STILL_RUNNING_SECONDS", -60)
    sweep(db)
    assert not path.exists() and outcomes(db) == ["deleted"] and receipt_status(db) == "deleted"


@pytest.mark.parametrize("kind", ["movie", "tv"])
def test_a_silent_radarr_or_sonarr_keeps_the_files_for_good(house, monkeypatch, kind):
    db, lib = house
    title_id, path = a_title(db, lib, kind)

    def offline():
        raise httpx.ConnectError("offline")

    use(monkeypatch, arr=_Arr(offline))
    with pytest.raises(for_you.DeletionRefused) as refused:
        delete(db, OWNER, kind, title_id)
    monkeypatch.setattr(server_files, "_STILL_RUNNING_SECONDS", -60)
    sweep(db)

    assert str(refused.value) == for_you.SERVICE_SILENT
    assert path.exists() and outcomes(db) == ["retained"] and receipt_status(db) == "active"


def test_asking_for_a_movie_again_forgets_a_deletion_that_had_not_happened(house, monkeypatch):
    db, lib = house
    path = put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
    add_movie(db, OWNER)
    server_files.record(
        db,
        user_id=OWNER,
        domain="movie",
        canonical_id=HEAT,
        files=local_library.local_movie_files(db, OWNER, HEAT),
    )
    db.execute("DELETE FROM movie_requests")
    db.commit()
    monkeypatch.setattr(connections, "radarr_client_for_user", lambda *_: _Radarr())
    movies_store.upsert_movie(
        db,
        OWNER,
        {"imdb_id": HEAT, "tmdb_id": 949, "title": "Heat", "year": 1995},
        now=NOW,
        identity_verified=True,
    )
    db.commit()

    asyncio.run(for_you.submit_request(db, OWNER, "movie", HEAT))

    assert path.exists() and outcomes(db) == ["retained"]


def _fail_to_delete(web, heat, monkeypatch) -> tuple[int, str]:
    """The owner deletes the movie on its page, but the file is locked at that moment."""
    owner, csrf = _sign_up(web, "owner@example.com")
    _with_db(web, lambda db: add_movie(db, owner))
    use(monkeypatch)
    with monkeypatch.context() as locked:
        locked.setattr(local_library, "delete_local_title_files", lambda _: ([], ["in use"]))
        page = web.post(
            f"/plus/movies/{HEAT}/remove", data={"csrf_token": csrf, "decision": "delete"}
        )
    assert page.status_code == 422 and _with_db(web, outcomes) == ["failed"]
    return owner, csrf


@pytest.mark.parametrize("then", ["keep", "request", "retry", "receipt"])
def test_a_movie_that_is_wanted_after_all_is_not_deleted_later(web, heat, monkeypatch, then):
    owner, csrf = _fail_to_delete(web, heat, monkeypatch)
    monkeypatch.setattr(connections, "radarr_client_for_user", lambda *_: _Radarr())
    if then == "keep":
        web.post(f"/plus/movies/{HEAT}/remove", data={"csrf_token": csrf, "decision": "keep"})
    elif then == "request":
        form = {"csrf_token": csrf, "imdb_id": HEAT, "tmdb_id": "949"}
        web.post("/plus/movies/request", data=form)
    elif then == "retry":
        monkeypatch.setattr(for_you, "_request_status", lambda *_, **__: {"can_retry": True})
        monkeypatch.setattr(for_you.movie_fallback, "attach_summaries", lambda *_: None)
        monkeypatch.setattr(for_you.status_model, "decorate_display", lambda *_, **__: None)
        _with_db(web, lambda db: asyncio.run(for_you.retry_request(db, owner, "movie", HEAT)))
    else:

        def again(db):
            receipt = db.execute("SELECT id FROM package_receipts").fetchone()[0]
            asyncio.run(
                package_receipts.redownload_receipt(db, owner, receipt, arr_client=_Radarr())
            )

        _with_db(web, again)
    monkeypatch.setattr(server_files, "_STILL_RUNNING_SECONDS", -60)
    _with_db(web, sweep)

    assert heat.exists() and _with_db(web, outcomes) == ["retained"]


@pytest.mark.parametrize("kind", ["anime", "tv"])
def test_a_show_that_is_kept_after_all_is_not_deleted_later(web, heat, monkeypatch, kind):
    owner, csrf = _sign_up(web, "owner@example.com")
    lib = heat.parents[2]

    def failed(db):
        if kind == "tv":
            title_id, path = a_title(db, lib, "tv")
            files = local_library.local_tv_files(db, owner, 111)
            db.execute(
                "UPDATE tv_catalog SET metadata_json = json_set(metadata_json, '$.tmdb_id', 111)"
            )
        else:
            path = anime_file(lib)
            title_id = add_anime(db, owner)
            finish_watching(db, owner, title_id)
            files = local_library.local_anime_deletion(db, owner, title_id)[0]
        server_files.record(db, user_id=owner, domain=kind, canonical_id=title_id, files=files)
        db.execute("UPDATE server_file_removals SET outcome = 'failed'")
        return title_id, path

    title_id, path = _with_db(web, failed)
    page = f"/plus/tv/{title_id}/remove" if kind == "tv" else f"/plus/library/{title_id}/remove"
    form = {"csrf_token": csrf, "decision": "keep", "completion_prompt": "1"}

    assert web.post(page, data=form).status_code == 200
    monkeypatch.setattr(server_files, "_STILL_RUNNING_SECONDS", -60)
    _with_db(web, sweep)

    assert path.exists() and _with_db(web, outcomes) == ["retained"]


def _open_removal(db, monkeypatch, monitor) -> int:
    """The library's own delete, while a file is in use. It stays open and tries again."""
    with monkeypatch.context() as locked:
        locked.setattr(local_library, "delete_local_title_files", lambda _: ([], ["in use."]))
        with pytest.raises(title_removal.TitleRemovalError):
            title_removal.request_title_removal(
                db, user_id=OWNER, monitor_id=monitor, confirmation="Made Up Show", requested_at=NOW
            )
    return db.execute("SELECT id FROM media_title_removals WHERE status <> 'complete'").fetchone()[
        0
    ]


def _removal(db, removal_id) -> tuple[str, str] | None:
    row = db.execute(
        "SELECT status, detail FROM media_title_removals WHERE id = ?", (removal_id,)
    ).fetchone()
    return row and tuple(row)


@pytest.mark.parametrize("then", ["added again", "receipt"])
def test_an_anime_that_is_wanted_after_all_closes_its_open_removal(house, monkeypatch, then):
    db, lib = house
    path = anime_file(lib)
    monitor = add_anime(db, OWNER)
    receipt = package_receipts.record_package_receipt(
        db,
        user_id=OWNER,
        domain="anime",
        canonical_id=str(monitor),
        monitor_id=monitor,
        title="Made Up Show",
        sources=[{"btih": "A" * 40, "torrent_name": "Made Up Show"}],
    )["id"]
    removal = _open_removal(db, monkeypatch, monitor)
    if then == "receipt":
        asyncio.run(package_receipts.redownload_receipt(db, OWNER, receipt, qbit=_Recorder()))
    else:
        server_files.resume_anime(db, monitor)
        db.commit()
    sweep(db)

    assert path.exists() and "deleted" not in outcomes(db)
    assert _removal(db, removal) is None  # left there, it would keep the title away for good
    # Deleting it later is a new removal, which does delete.
    title_removal.request_title_removal(
        db, user_id=OWNER, monitor_id=monitor, confirmation="Made Up Show", requested_at=NOW
    )
    assert not path.exists() and outcomes(db) == ["deleted"]


def test_keeping_an_anime_whose_removal_failed_keeps_it(web, heat, monkeypatch):
    owner, csrf = _sign_up(web, "owner@example.com")
    path = anime_file(heat.parents[2])

    def finished(db):
        monitor = add_anime(db, owner)
        finish_watching(db, owner, monitor)
        return monitor

    monitor = _with_db(web, finished)
    page = f"/plus/library/{monitor}/remove"
    form = {"csrf_token": csrf, "completion_prompt": "1"}
    with monkeypatch.context() as locked:
        locked.setattr(local_library, "delete_local_title_files", lambda _: ([], ["in use."]))
        assert "will try again" in web.post(page, data=form | {"decision": "delete"}).text
    assert _with_db(web, outcomes) == ["failed"]

    web.post(page, data=form | {"decision": "keep"})
    _with_db(web, sweep)

    assert path.exists() and _with_db(web, outcomes) == ["retained"]


def test_a_cloud_copy_of_a_kept_anime_is_not_deleted_either(house, monkeypatch):
    db, lib = house
    anime_file(lib)
    monitor = add_anime(db, OWNER)
    removal = _open_removal(db, monkeypatch, monitor)
    asset = db.execute(
        "INSERT INTO media_assets (monitor_id, torrent_hash, source_title) VALUES (?, ?, 'x')",
        (monitor, "a" * 40),
    ).lastrowid
    db.execute(
        """INSERT INTO media_title_removal_assets (removal_id, asset_id, provider_kind,
           provider_asset_id, outcome) VALUES (?, ?, 'realdebrid', 'MADEUP', 'failed')""",
        (removal, asset),
    )
    server_files.keep_anime(db, monitor)
    db.commit()
    cloud = _Recorder()
    asyncio.run(
        title_removal.process_provider_removals(
            db, provider_factory=lambda *_: cloud, completed_at=NOW
        )
    )

    assert cloud.calls == [] and _removal(db, removal)[0] == "complete"


def test_keeping_an_anime_calls_off_a_cleanup_that_waits(house):
    db, _ = house
    monitor = add_anime(db, OWNER)
    finish_watching(db, OWNER, monitor)
    db.execute(
        "INSERT INTO deferred_completion_cleanup VALUES (?, ?, ?)",
        (monitor, OWNER, NOW),
    )
    server_files.keep_anime(db, monitor)
    assert count(db, "deferred_completion_cleanup") == 0


def test_a_title_kept_while_a_cleanup_runs_keeps_its_other_copies(house, monkeypatch):
    """The cleanup already read its list when someone chooses to keep the title."""
    db, lib = house
    anime_file(lib)
    monitor = add_anime(db, OWNER)
    removal = _open_removal(db, monkeypatch, monitor)
    db.execute("UPDATE server_file_removals SET outcome = 'deleted'")
    for number in (1, 2):
        asset = db.execute(
            "INSERT INTO media_assets (monitor_id, torrent_hash, source_title) VALUES (?, ?, 'x')",
            (monitor, f"{number:040x}"),
        ).lastrowid
        db.execute(
            """INSERT INTO media_title_removal_assets (removal_id, asset_id, provider_kind,
               provider_asset_id, outcome) VALUES (?, ?, 'realdebrid', ?, 'pending')""",
            (removal, asset, f"MADEUP{number}"),
        )
    db.commit()

    class Cloud:
        deleted: list[str] = []

        async def get_item(self, item):
            server_files.keep_anime(db, monitor)
            return {"id": item}

        async def delete_item(self, item):
            self.deleted.append(item)
            return True

    asyncio.run(
        title_removal.process_provider_removals(
            db, provider_factory=lambda *_: Cloud(), completed_at=NOW
        )
    )

    assert Cloud.deleted == [] and _removal(db, removal)[0] == "complete"


# -- what the pages claim ----------------------------------------------------------


@pytest.mark.parametrize("kind", ["movie", "tv", "anime"])
def test_a_file_that_changed_in_between_is_not_called_deleted(house, monkeypatch, kind):
    db, lib = house
    if kind == "anime":
        title_id, path = "5", anime_file(lib)
        add_anime(db, OWNER)
    else:
        title_id, path = a_title(db, lib, kind)
    use(monkeypatch)
    local_library._scan_library()
    path.write_bytes(b"a better copy that arrived meanwhile")

    result = delete(db, OWNER, kind, title_id)

    assert path.exists() and (result["deleted_files"], result["failed_files"]) == (0, 1)
    assert receipt_status(db) == "active"


def test_the_movie_page_says_that_a_changed_file_is_still_there(web, heat, monkeypatch):
    owner, csrf = _sign_up(web, "owner@example.com")
    _with_db(web, lambda db: add_movie(db, owner))
    use(monkeypatch)
    local_library._scan_library()
    heat.write_bytes(b"a better copy that arrived meanwhile")

    page = web.post(f"/plus/movies/{HEAT}/remove", data={"csrf_token": csrf, "decision": "delete"})

    assert page.status_code == 422 and server_files.CHANGED in page.text and heat.exists()


def test_a_deletion_another_tab_called_off_is_not_reported_as_done(house, monkeypatch):
    db, lib = house
    title_id, path = a_title(db, lib, "movie")

    def the_other_tab():  # its Radarr did not answer, so it gave the files up
        server_files.keep_files(db, title_id, "movie")
        db.commit()

    use(monkeypatch, arr=_Arr(the_other_tab))

    with pytest.raises(for_you.DeletionRefused, match="asked for it again"):
        delete(db, OWNER, "movie", title_id)

    assert path.exists() and movies_store.get_request(db, OWNER, title_id)


# -- someone starts watching while the services answer -----------------------------


@pytest.mark.parametrize("when", ["qbittorrent", "radarr", "files"])
def test_someone_who_starts_watching_meanwhile_keeps_the_file(house, monkeypatch, when):
    db, lib = house
    title_id, path = a_title(db, lib, "movie")

    def start():
        watch(db, OTHER, "movie", HEAT, path)

    qb = _Downloads(
        {"a": "Heat 1995 1080p"},
        on_list=start if when == "qbittorrent" else None,
        on_delete=start if when == "radarr" else None,
    )
    arr = _Arr(start if when == "files" else lambda: None)
    use(monkeypatch, qb=qb, arr=arr)

    if when == "files":
        assert delete(db, OWNER, "movie", title_id)["failed_files"] == 1
        assert outcomes(db) == ["pending"]
    else:
        with pytest.raises(for_you.DeletionRefused) as refused:
            delete(db, OWNER, "movie", title_id)
        gone = 1 if when == "radarr" else 0
        assert str(refused.value) == server_files.IN_USE + for_you.already_removed(gone)
        assert refused.value.code == "busy" and len(qb.removed) == gone and arr.deleted == 0
        assert outcomes(db) == ["retained"]
    assert path.exists()


def test_the_movie_page_looks_again_before_it_deletes(web, heat, monkeypatch):
    owner, csrf = _sign_up(web, "owner@example.com")
    signed_in = dict(web.cookies)
    other, _ = _sign_up(web, "other@example.com")
    web.cookies.clear()
    web.cookies.update(signed_in)
    _with_db(web, lambda db: add_movie(db, owner))
    qb = _Downloads(
        {"a": "Heat 1995 1080p"},
        on_list=lambda: _with_db(web, lambda db: watch(db, other, "movie", HEAT, heat)),
    )
    use(monkeypatch, qb=qb)

    page = web.post(f"/plus/movies/{HEAT}/remove", data={"csrf_token": csrf, "decision": "delete"})

    assert page.status_code == 422 and server_files.IN_USE in page.text
    assert heat.exists() and qb.removed == []


def test_the_movie_page_counts_the_files_that_stay(web, heat, monkeypatch):
    owner, _ = _sign_up(web, "owner@example.com")
    _with_db(web, lambda db: add_movie(db, owner))
    put(heat.parents[2], "movies/Heat/Heat.mkv")
    ours, plain = sorted(local_library._scan_library(), key=lambda f: f.imdb_id is None)
    review = f"/plus/movies/{HEAT}/remove"
    assert "on the server, because" not in web.get(review).text

    monkeypatch.setattr(local_library, "local_movie_deletion", lambda *_: ([ours], [plain]))

    assert "1 more file stays on the server" in web.get(review).text


# -- a disk that is not there ------------------------------------------------------


def test_a_disk_that_is_not_mounted_does_not_count_as_deleted(house):
    db, lib = house
    movie = put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
    add_movie(db, OWNER)
    package_receipts.record_package_receipt(
        db, user_id=OWNER, domain="movie", canonical_id=HEAT, title="Heat", status="active"
    )
    files = local_library.local_movie_files(db, OWNER, HEAT)
    server_files.record(db, user_id=OWNER, domain="movie", canonical_id=HEAT, files=files)
    db.commit()

    def finish():
        return server_files.finish(db, titles=[("movie", HEAT)])

    (lib / "movies").rename(lib / "unplugged")
    assert finish()[0] == 0 and outcomes(db) == ["pending"]  # no folder at all
    (lib / "movies").mkdir()
    assert finish()[0] == 0 and outcomes(db) == ["pending"]  # the empty mount point
    assert receipt_status(db) == "active"
    (lib / "movies").rmdir()
    (lib / "unplugged").rename(lib / "movies")

    assert finish()[0] == 1 and not movie.exists() and receipt_status(db) == "deleted"


# -- what was already removed is said ----------------------------------------------


def test_a_radarr_that_fails_after_qbittorrent_says_what_is_gone(house, monkeypatch):
    db, lib = house
    title_id, path = a_title(db, lib, "movie")

    def offline():
        raise httpx.ConnectError("offline")

    use(monkeypatch, qb=_Downloads({"a": "Heat 1995 1080p"}), arr=_Arr(offline))
    with pytest.raises(for_you.DeletionRefused) as refused:
        delete(db, OWNER, "movie", title_id)

    assert str(refused.value) == (
        for_you.SERVICE_SILENT + " Already deleted from qBittorrent, with files: 1 download."
    )
    assert refused.value.removed == 1 and path.exists()


@pytest.mark.parametrize("page", ["requests", "movie"])
def test_the_pages_say_that_qbittorrent_had_already_deleted(web, heat, monkeypatch, page):
    owner, csrf = _sign_up(web, "owner@example.com")
    _with_db(web, lambda db: add_movie(db, owner))

    def offline():
        raise httpx.ConnectError("offline")

    use(monkeypatch, qb=_Downloads({"a": "Heat 1995 1080p"}), arr=_Arr(offline))
    if page == "requests":
        answer = web.post(
            f"/plus/requests/movie/{HEAT}/delete", data={"csrf_token": csrf, "delete_files": "1"}
        )
        assert "qBittorrent had already deleted its downloads" in answer.text
    else:
        answer = web.post(
            f"/plus/movies/{HEAT}/remove", data={"csrf_token": csrf, "decision": "delete"}
        )
        assert "Already deleted from qBittorrent, with files: 1 download." in answer.text
    assert heat.exists()


# -- a folder with no year between two namesakes -----------------------------------


@pytest.mark.parametrize("kind", ["movie", "tv"])
def test_a_plain_folder_stays_when_the_catalogue_knows_two_of_that_name(house, kind):
    db, lib = house
    if kind == "movie":
        path = put(lib, "movies/Heat/Heat.mkv")
        add_movie(db, OWNER)
        movies_store.upsert_movie(  # only ever browsed
            db, OWNER, {"imdb_id": "tt0000009", "title": "Heat", "year": 1986}, now=NOW
        )
        title_id, playing = HEAT, local_library.local_movie_files
        ident: object = HEAT
    else:
        path = put(lib, "tv/Made Up Series/Season 01/Made Up Series S01E01.mkv")
        add_show(db, OWNER)
        db.execute(
            """INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at)
               VALUES (?, 222, json_object('title', 'Made Up Series', 'year', 1990), ?)""",
            (OWNER, NOW),
        )
        title_id, playing = "111", local_library.local_tv_files
        ident = 111
    db.commit()

    with pytest.raises(for_you.DeletionRefused) as refused:
        delete(db, OWNER, kind, title_id)

    assert refused.value.code == "unclear" and path.exists()
    assert [f.path for f in playing(db, OWNER, ident)] == [path.resolve()]  # it still plays
