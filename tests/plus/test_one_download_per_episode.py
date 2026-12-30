"""A download to this server takes a while. Until it is here, or stuck, no other release is added."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from types import SimpleNamespace

import pytest

from omakase.plus import db as plus_db
from omakase.plus import media_sync
from omakase.plus.media_store import covered_episodes, record_asset_observation, upsert_monitor
from omakase.plus.media_store import record_sync_run as start_run
from omakase.plus.media_types import MediaCandidate
from omakase.plus.providers.contracts import ProviderCapabilities, ProviderFile, ProviderItem

START = "2026-12-05T07:00:00Z"


class Provider:
    """Holds what was added. A release is still downloading unless it was finished."""

    def __init__(self, *, local: bool = True) -> None:
        self.capabilities = ProviderCapabilities(
            kind="qbittorrent" if local else "realdebrid",
            acquisition=True,
            adoption=True,
            instant_check=not local,
            file_selection=False,
            deletion=False,
            local_storage=local,
        )
        self.added: list[str] = []
        self.files: dict[str, tuple[str, ...]] = {}
        self.queued: set[str] = set()

    async def acquire(self, magnet: str) -> str:
        self.added.append(magnet)
        return magnet

    async def select_files(self, external_id: str, files: str = "all") -> bool:
        return True

    async def get_item(self, external_id: str) -> ProviderItem:
        files = self.files.get(external_id)
        done = files is not None
        return ProviderItem(
            external_id=external_id,
            name=external_id,
            status="downloaded"
            if done
            else "queued"
            if external_id in self.queued
            else "downloading",
            progress=100 if done else 0,
            bytes_total=1_000,
            bytes_done=1_000 if done else 0,
            files=tuple(ProviderFile(name, name, 1_000, True) for name in files or ()),
            content_hash=external_id,
            storage_locator=(files or (external_id,))[0],
        )

    async def list_items(self) -> list[ProviderItem]:
        return [await self.get_item(key) for key in self.added]


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    plus_db.run_migrations(conn)
    yield conn
    conn.close()


@pytest.fixture
def show(db):
    user = db.execute("INSERT INTO users(email,password_hash) VALUES('a@example.com','x')")
    return upsert_monitor(
        db,
        user_id=user.lastrowid,
        anilist_id=999,
        title="Show",
        search_titles=("Show",),
        release_status="FINISHED",
        season_number=1,
        expected_episodes=2,
        aired_episodes=2,
    )


def _release(group: str, episode: int, *, size: int = 1_400_000_000) -> MediaCandidate:
    key = f"{group}{episode:02d}".ljust(40, "0")
    return MediaCandidate(
        torrent_hash=key,
        source_title=f"[{group}] Show S01E{episode:02d} [1080p][Multi-Subs]",
        magnet=key,
        seeders=50,
        size_bytes=size,
        quality="1080p",
        score=100,
        coverage=frozenset({episode}),
        search_alias="Show",
    )


RELEASES = tuple(_release(group, episode) for episode in (1, 2) for group in ("A", "B", "C"))


def _sync(db, show, provider, *, releases=RELEASES, now=START):
    monitor = db.execute("SELECT * FROM media_monitors WHERE id=?", (show,)).fetchone()
    held = {row[0] for row in db.execute("SELECT torrent_hash FROM media_assets")}
    return asyncio.run(
        media_sync.reconcile_candidates(
            db,
            monitor,
            tuple(item for item in releases if item.torrent_hash not in held),
            rd=provider,
            searched_aliases=("Show",),
            now=now,
        )
    )


def _seen(db, show, *moments, done=0, status=None):
    """What the check every 15 minutes writes down about each download."""
    for moment in moments:
        run = start_run(db, monitor_id=show, outcome="refreshed", completed_at=moment)
        for asset in db.execute("SELECT id,status FROM media_assets").fetchall():
            record_asset_observation(
                db,
                asset_id=asset["id"],
                sync_run_id=run,
                observed_at=moment,
                rd_status=status or asset["status"],
                provider_status=status or asset["status"],
                bytes_done=done,
                progress=0,
            )


def test_each_missing_episode_is_downloaded_once(db, show):
    qbittorrent = Provider()

    result = _sync(db, show, qbittorrent)

    assert len(qbittorrent.added) == 2
    assert {key[1:3] for key in qbittorrent.added} == {"01", "02"}
    assert "downloading 2 episode(s)" in result.detail
    reasons = {row[0] for row in db.execute("SELECT reason FROM media_candidate_attempts")}
    assert "ALREADY_COVERED" not in reasons


def test_the_next_check_waits_for_a_download_that_moves(db, show):
    qbittorrent = Provider()
    _sync(db, show, qbittorrent)
    _seen(db, show, "2026-12-05T07:15:00Z")
    _seen(db, show, "2026-12-05T08:30:00Z", done=500)

    _sync(db, show, qbittorrent, now="2026-12-05T08:45:00Z")

    assert len(qbittorrent.added) == 2


def test_a_stuck_download_gets_one_replacement(db, show):
    qbittorrent = Provider()
    _sync(db, show, qbittorrent)
    _seen(db, show, "2026-12-05T07:15:00Z", "2026-12-05T08:15:00Z")

    _sync(db, show, qbittorrent, now="2026-12-05T08:15:00Z")
    assert len(qbittorrent.added) == 4

    _sync(db, show, qbittorrent, now="2026-12-05T08:30:00Z")
    assert len(qbittorrent.added) == 4


def test_a_server_that_looks_rarely_counts_from_when_it_was_added(db, show):
    qbittorrent = Provider()
    _sync(db, show, qbittorrent)
    db.execute("UPDATE media_assets SET created_at='2026-12-05 07:00:00'")
    _seen(db, show, "2026-12-05T12:00:00Z")

    _sync(db, show, qbittorrent, now="2026-12-05T12:00:00Z")
    assert len(qbittorrent.added) == 2  # it may have waited for its turn until now

    _sync(db, show, qbittorrent, now="2026-12-05T13:00:00Z")
    assert len(qbittorrent.added) == 4


def test_a_download_that_moved_since_the_last_look_is_not_stuck(db, show):
    qbittorrent = Provider()
    _sync(db, show, qbittorrent)
    db.execute("UPDATE media_assets SET created_at='2026-12-05 07:00:00'")
    _seen(db, show, "2026-12-05T14:00:00Z", done=500)

    _sync(db, show, qbittorrent, now="2026-12-05T14:00:00Z")
    assert len(qbittorrent.added) == 2


def test_one_failed_look_does_not_make_a_download_stuck(db, show):
    qbittorrent = Provider()
    _sync(db, show, qbittorrent)
    _seen(db, show, "2026-12-05T07:15:00Z")
    _seen(db, show, "2026-12-05T08:15:00Z", done=500)
    _seen(db, show, "2026-12-05T08:30:00Z", status="error")

    _sync(db, show, qbittorrent, now="2026-12-05T08:30:00Z")
    assert len(qbittorrent.added) == 2


def test_the_hour_begins_when_the_download_leaves_the_queue(db, show):
    qbittorrent = Provider()
    _sync(db, show, qbittorrent)
    _seen(db, show, "2026-12-05T07:15:00Z", "2026-12-05T08:45:00Z", status="queued")
    _seen(db, show, "2026-12-05T09:00:00Z")

    _sync(db, show, qbittorrent, now="2026-12-05T09:30:00Z")
    assert len(qbittorrent.added) == 2

    _sync(db, show, qbittorrent, now="2026-12-05T10:00:00Z")
    assert len(qbittorrent.added) == 4


@pytest.mark.parametrize(
    ("added", "expected"),
    [("2026-12-04 07:00:00", (1, "2026-12-05T19:00:00Z")), ("2026-11-20 07:00:00", (0, None))],
)
def test_a_complete_show_waits_a_while_for_a_late_download(db, show, added, expected):
    """A better copy that stood still gets to the library when it does arrive."""
    _sync(db, show, Provider())
    db.execute("UPDATE media_assets SET created_at=?", (added,))
    assert not media_sync._arriving_episodes(db, show, START)

    everything = media_sync.MediaSyncResult(show, 1, "complete", {1, 2}, {1, 2}, (), "")
    media_sync.schedule_monitor(db, monitor_id=show, now=START, sync_result=everything)

    row = db.execute("SELECT active,next_check_at FROM media_monitors WHERE id=?", (show,))
    assert tuple(row.fetchone()) == expected


def test_a_download_waiting_for_its_turn_gets_more_time(db, show):
    qbittorrent = Provider()
    qbittorrent.queued = {item.torrent_hash for item in RELEASES}
    _sync(db, show, qbittorrent)
    _seen(db, show, "2026-12-05T07:15:00Z", "2026-12-05T12:15:00Z")

    _sync(db, show, qbittorrent, now="2026-12-05T12:15:00Z")
    assert len(qbittorrent.added) == 2

    _sync(db, show, qbittorrent, now="2026-12-05T13:15:00Z")
    assert len(qbittorrent.added) == 4


def test_a_finished_file_with_dots_in_its_name_counts_as_its_episode(db, show):
    """It was read as episode 1.1080, thrown out, and another release was added."""
    cloud = Provider(local=False)
    for episode in (1, 2):
        for ready in (item for item in RELEASES if item.coverage == {episode}):
            cloud.files[ready.torrent_hash] = (f"Show.S01E{episode:02d}.1080p.WEB-DL.H.264.mkv",)

    _sync(db, show, cloud)

    assert covered_episodes(db, show) == {1, 2}
    assert len(cloud.added) == 2


def test_real_debrid_still_tries_the_next_release(db, show):
    cloud = Provider(local=False)
    ready = next(item for item in RELEASES if item.torrent_hash.startswith("B01"))
    cloud.files[ready.torrent_hash] = ("Show S01E01.mkv",)

    result = _sync(db, show, cloud, releases=(*RELEASES[:3], _release("D", 1)))

    # Two are not ready and are left behind. Nothing after the ready one is tried.
    assert [key[0] for key in cloud.added] == ["D", "A", "B"]
    assert result.covered == {1}


@pytest.mark.parametrize("name", ["Show S01E02 1080p.zip", "Show S01E02.exe", "Show S01E02.txt"])
def test_only_a_video_counts_as_an_episode(db, show, name):
    qbittorrent = Provider()
    fake = _release("C", 2)
    qbittorrent.files[fake.torrent_hash] = (name,)

    result = _sync(db, show, qbittorrent, releases=(fake, _release("B", 2)))

    assert result.covered == frozenset()
    assert len(qbittorrent.added) == 2


def test_a_release_far_too_small_for_its_episodes_is_not_downloaded(db, show):
    qbittorrent = Provider()

    _sync(db, show, qbittorrent, releases=(_release("A", 1, size=1_629_593),))

    assert qbittorrent.added == []
    assert db.execute("SELECT reason FROM media_candidate_attempts").fetchone()[0] == (
        "IMPLAUSIBLE_SIZE"
    )


def test_an_unknown_size_is_not_held_against_a_release(db, show):
    qbittorrent = Provider()

    _sync(db, show, qbittorrent, releases=(_release("A", 1, size=0),))

    assert len(qbittorrent.added) == 1


def _finished_with(db, show, provider, name):
    release = _release("A", 1)
    provider.files[release.torrent_hash] = ("Show S01E01.mkv", "Show S01E02.mkv")
    _sync(db, show, provider, releases=(release,))
    db.execute("UPDATE media_assets SET storage_locator=?", (name,))
    db.execute("UPDATE media_monitors SET active=0,next_check_at=NULL")
    db.commit()


def _reopened(db, show):
    media_sync._reopen_without_video(db, START)
    row = db.execute("SELECT active,next_check_at FROM media_monitors WHERE id=?", (show,))
    return tuple(row.fetchone()), covered_episodes(db, show)


def test_a_show_finished_by_an_archive_is_checked_again(db, show):
    _finished_with(db, show, Provider(), "Show S01E02 1080p.ZIP")

    assert _reopened(db, show) == ((1, START), set())
    asset = db.execute("SELECT status,last_error FROM media_assets").fetchone()
    assert tuple(asset) == ("downloaded", "inventory_mismatch")


def test_a_folder_that_only_sounds_like_an_archive_is_checked_once(db, show):
    _finished_with(db, show, Provider(), "Show S01 1080p.zip")
    assert _reopened(db, show) == ((1, START), set())
    # The check finds the videos in it, and the show is complete again.
    db.execute(
        """UPDATE media_assets SET usable_coverage_json='[1,2]',inventory_verified_at=?,
               inventory_fingerprint='f'""",
        (START,),
    )
    db.execute("UPDATE media_monitors SET active=0,next_check_at=NULL")
    db.commit()

    assert _reopened(db, show) == ((0, None), {1, 2})


@pytest.mark.parametrize("name", ["Show S01E02 1080p.mkv", "Show S01 1080p x265-ZIP", "Show.S01"])
def test_a_show_with_videos_stays_finished(db, show, name):
    _finished_with(db, show, Provider(), name)

    assert _reopened(db, show) == ((0, None), {1, 2})


def test_a_removed_show_is_not_opened_again(db, show, monkeypatch):
    _finished_with(db, show, Provider(), "Show S01E02 1080p.zip")
    monkeypatch.setattr(media_sync, "_monitor_withdrawn", lambda db, monitor_id: True)

    assert _reopened(db, show) == ((0, None), set())


def test_the_scheduled_check_opens_it(db, show, monkeypatch):
    _finished_with(db, show, Provider(), "Show S01E02 1080p.zip")
    checked = []

    async def reconcile(db, *, monitor_id, **_):
        checked.append(monitor_id)
        raise RuntimeError("enough")

    monkeypatch.setattr(media_sync, "reconcile_monitor", reconcile)
    asyncio.run(
        media_sync.run_media_sync(
            db,
            entrypoint="scheduled",
            now=START,
            provider_factory=lambda user_id: Provider(),
            identity_resolver=lambda *args, **kwargs: SimpleNamespace(
                anilist_id=999,
                title="Show",
                search_titles=("Show",),
                genres=(),
                format="TV",
                status="FINISHED",
                season_number=1,
                episodes=2,
                aired_episodes=2,
                next_airing_at=None,
                season_year=None,
            ),
        )
    )

    assert checked == [show]


def test_planned_episodes_are_read_as_numbers(db, show):
    _sync(db, show, Provider())

    planned = [
        json.loads(row[0]) for row in db.execute("SELECT planned_coverage_json FROM media_assets")
    ]
    assert sorted(planned) == [[1], [2]]
    assert media_sync._arriving_episodes(db, show, START) == {1, 2}
