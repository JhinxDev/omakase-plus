"""Files on the server: who may delete them, when, and what the app says afterwards."""

from __future__ import annotations

import asyncio
import errno
import os
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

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
    title_removal,
)
from omakase.plus.db import run_migrations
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


def watch(db, user_id, domain, canonical_id, path: Path, *, season=0, episode=0, seconds_ago=0):
    """Say that an account's player has this file open."""
    local_library.invalidate_cache()
    entry = next(e for e in local_library._scan_library() if e.path == path.resolve())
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
            entry.version,
            now - seconds_ago,
            now + 3600,
        ),
    )
    db.commit()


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


@pytest.mark.parametrize(("anilist_id", "watched"), [(5, True), (6, False)])
def test_anime_playback_is_matched_through_the_other_accounts_own_entry(house, anilist_id, watched):
    db, _ = house
    add_anime(db, OWNER, anilist_id=4, title="Something Else")
    theirs = add_anime(db, OTHER, anilist_id=anilist_id)
    now = time.time()
    db.execute(
        """INSERT INTO native_playback_holds (media_id, user_id, library_id, domain, canonical_id,
           season_number, episode_number, media_version, last_seen, expires_at)
           VALUES ('media-other', ?, ?, 'anime', ?, 0, 1, ?, ?, ?)""",
        (OTHER, personal_scope(db, OTHER).library_id, str(theirs), "b" * 64, now, now + 600),
    )

    # Playback records hold the player's own monitor id, never the AniList id.
    assert server_files.watched_by_another(db, OWNER, domain="anime", canonical_id=5) is watched
    assert not server_files.watched_by_another(db, OWNER, domain="anime", canonical_id=theirs + 100)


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
            db, provider_factory=lambda _: None, completed_at=NOW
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
        return local_publisher.publish_local_download(
            db, user_id=OWNER, monitor_id=monitor, source_paths=[download]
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


# -- the pages ---------------------------------------------------------------------


def _sign_up(client: TestClient, email: str) -> tuple[int, str]:
    os.environ["OMAKASE_PLUS_INVITE"] = "test123"  # cleared again after each test
    client.cookies.clear()
    answer = client.post(
        "/plus/signup",
        data={"email": email, "password": "secret123", "confirm_password": "secret123"},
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


def test_a_cloud_cleanup_that_real_debrid_refused_is_not_reported_as_done(web, monkeypatch):
    from omakase.plus import media_cleanup_bulk
    from omakase.plus.providers import playback

    _, csrf = _sign_up(web, "owner@example.com")
    cloud = playback.Selection(playback.PROVIDERS["realdebrid"], saved="realdebrid", source="s")
    monkeypatch.setattr(playback, "select", lambda *_: cloud)

    async def refused(*_, **__):
        return {"removed_titles": 0, "removed_torrents": 0, "failed": 1}

    monkeypatch.setattr(media_cleanup_bulk, "execute_cloud_cleanup", refused)

    answer = web.post(
        "/plus/movies/completed/cleanup/execute",
        data={"csrf_token": csrf, "item_id": HEAT},
        follow_redirects=False,
    )

    assert answer.status_code == 502 and server_files.CLOUD_REFUSED in answer.text
