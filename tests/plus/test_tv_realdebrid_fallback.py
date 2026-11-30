import json
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from omakase.plus import debrid_catalog, request_candidates, tv_fallback, tv_provider_requests
from omakase.plus.db import run_migrations
from omakase.plus.debrid_catalog import CatalogTitle, PublishedEpisode
from omakase.plus.debrid_library import CloudSource, DebridLibraryError, account_binding
from omakase.plus.movies import MovieError
from omakase.plus.realdebrid import RDFile, RDTorrent
from tests.plus.test_request_candidates import Candidate

FIXTURE_ACCOUNT = "synthetic-fixture-account"
HASH = "A" * 40
TITLE = "Fixture Show"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def request_db(monkeypatch):
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        run_migrations(db)
        db.execute("INSERT INTO users(id,email,password_hash) VALUES(1,'viewer@fixture.test','x')")
        db.execute(
            "INSERT INTO for_you_requests(user_id,kind,title_id,title) VALUES(1,'tv',77,?)",
            (TITLE,),
        )
        tv_provider_requests.remember(db, 1, 77, [3])
        monkeypatch.setenv("OMAKASE_REQUEST_ACQUIRE", "1")
        monkeypatch.setenv("OMAKASE_REQUEST_SEARCH", "1")
        monkeypatch.setattr(tv_fallback, "account_token", lambda *_: FIXTURE_ACCOUNT)
        monkeypatch.setattr(
            tv_fallback.playback, "select", lambda *_: SimpleNamespace(cloud_route=True)
        )
        monkeypatch.setattr(tv_fallback, "personal_scope", lambda *_: None)
        monkeypatch.setattr(
            tv_fallback,
            "catalog_title",
            lambda *args: CatalogTitle("tv", "77", TITLE, 2025, *args[-2:]),
        )
        yield db


def _snapshot(*episodes):
    return {
        "library": {
            "provider": "Real-Debrid",
            "binding": account_binding(FIXTURE_ACCOUNT),
            "episodes": [],
        },
        "seasons": [
            {
                "season": 3,
                "episodes": [
                    {"episode": item, "fallback_eligible": True, "status": "Looking for episodes"}
                    for item in episodes
                ],
            }
        ],
    }


class FixtureInventory:
    async def fresh_torrents(self, token):
        assert token == FIXTURE_ACCOUNT
        return {}


class FixtureProvider:
    def __init__(self, filename, *, uncertain=False):
        self.filename = filename
        self.uncertain = uncertain
        self.added = 0
        self.selected = []

    async def add_magnet(self, magnet):
        assert magnet == f"magnet:?xt=urn:btih:{HASH}"
        self.added += 1
        if self.uncertain:
            raise TimeoutError
        return "fixture-received".replace("-", "")

    async def get_torrent(self, item_id, *, require_definite_absence):
        assert item_id == "fixturereceived" and require_definite_absence
        ready = bool(self.selected)
        return RDTorrent(
            item_id,
            "Fixture Show S03E01 1080p",
            "downloaded" if ready else "waiting_files_selection",
            100 if ready else 0,
            1234,
            0,
            ("fixture",) if ready else (),
            (RDFile(4, self.filename, 1234, ready),),
            HASH,
        )

    async def select_files(self, item_id, files):
        self.selected.append((item_id, files))
        return True


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("filename", "uncertain", "expected", "may_select"),
    [
        ("/Fixture Show S03E01 1080p.mkv", False, "downloaded", True),
        ("/Fixture Show S03E02 1080p.mkv", False, "file_mismatch", False),
        ("/Fixture Show S03E01 1080p.mkv", True, "submission_unknown", False),
    ],
)
async def test_enqueue_once_and_select_only_exact_episode(
    request_db, filename, uncertain, expected, may_select
):
    db = request_db
    tv_provider_requests._write_snapshot(db, 1, 77, _snapshot(1))
    provider = FixtureProvider(filename, uncertain=uncertain)
    candidate = Candidate(
        f"{TITLE} S03E01 1080p", magnet=f"magnet:?xt=urn:btih:{HASH}", size_bytes=1234
    )
    for _ in range(3):
        await tv_fallback.submit(
            db, 1, 77, 3, 1, [candidate], library=FixtureInventory(), provider=provider
        )
        await tv_fallback.advance_pending(db, 1, 77, provider=provider)
    assert tv_fallback.receipts(db, 1, 77, account_binding(FIXTURE_ACCOUNT)) == {(3, 1): expected}
    assert not tv_fallback.receipts(db, 1, 77, account_binding("another-account"))
    assert provider.added == 1
    assert provider.selected == ([("fixturereceived", "4")] if may_select else [])


@pytest.mark.anyio
async def test_search_rotates_past_expired_early_episodes(request_db, monkeypatch):
    db = request_db
    snapshot = _snapshot(1, 2, 3)
    tv_provider_requests._write_snapshot(db, 1, 77, snapshot)
    first = []

    async def search(_db, _user_id, kind, _key, request, **kwargs):
        assert kind == "tv" and kwargs["force"]
        first.append((request.season, request.episode))
        return {"outcome": "complete"}

    monkeypatch.setattr(request_candidates, "search_enabled", lambda: True)
    monkeypatch.setattr(request_candidates, "refresh", search)
    service = SimpleNamespace(_raw=lambda *_: {"title": TITLE})

    async def run():
        current = tv_provider_requests.read(db, 1, 77)["snapshot"]
        await tv_provider_requests.search_missing_episode(db, 1, 77, service, current)

    await run()
    await run()
    expired = (datetime.now(UTC) - timedelta(hours=13)).isoformat()
    for cycle in range(3):
        checks = tv_provider_requests.read(db, 1, 77)["snapshot"]["fallback_checks"]
        checks["latest"] = expired
        if cycle == 0:
            checks["episodes"]["3:1"] = expired
        db.execute(
            """UPDATE tv_provider_requests SET snapshot_json=json_set(
                snapshot_json,'$.fallback_checks',json(?)) WHERE user_id=1 AND title_id=77""",
            (json.dumps(checks),),
        )
        tv_provider_requests._write_snapshot(db, 1, 77, snapshot)
        await run()
    assert first == [(3, 1), (3, 2), (3, 3), (3, 1)]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error", "token", "newer_snapshot", "ready_episodes"),
    [
        ("transport_error", FIXTURE_ACCOUNT, False, {1, 2}),
        ("invalid_metadata", FIXTURE_ACCOUNT, False, {1}),
        ("transport_error", "different-account", False, set()),
        ("transport_error", FIXTURE_ACCOUNT, True, {3}),
    ],
)
async def test_riven_outage_can_show_new_verified_cloud_episodes(
    request_db, monkeypatch, error, token, newer_snapshot, ready_episodes
):
    db = request_db
    snapshot = _snapshot(1, 2, 3)
    snapshot["library"]["episodes"] = [[3, 1]]
    monkeypatch.setattr(tv_provider_requests, "_stamp", lambda: "2026-11-21T16:00:00Z")
    tv_provider_requests._write_snapshot(db, 1, 77, snapshot)
    old = tv_provider_requests.read(db, 1, 77)
    monkeypatch.setattr(tv_provider_requests, "_stamp", lambda: "2026-11-21T16:01:00Z")
    library = object()
    metadata = {"seasons": [{"season_number": 3, "episode_count": 3}]}

    async def unavailable(*_args, **_kwargs):
        raise MovieError(error)

    async def scan(_db, _scope, title, supplied, *, seasons, **_kwargs):
        assert (title, supplied, seasons) == ("77", library, [3])
        if newer_snapshot:
            db.execute(
                """UPDATE tv_provider_requests SET
                      snapshot_json=json_set(snapshot_json, '$.library.episodes', json('[[3,3]]'))
                   WHERE user_id=1 AND title_id=77"""
            )
            db.commit()
        return debrid_catalog.EpisodeAvailability(frozenset({(3, 2), (3, 4)}), (3,))

    service = SimpleNamespace(_raw=lambda *_: metadata, _json=unavailable)
    monkeypatch.setattr(tv_provider_requests, "account_token", lambda *_: token)
    monkeypatch.setattr(tv_provider_requests, "tv_episode_ids", scan)
    with pytest.raises(MovieError, match=MovieError(error).detail):
        await tv_provider_requests.refresh(db, 1, 77, service, cloud_library=library)

    current = tv_provider_requests.read(db, 1, 77)
    assert current["checked_at"] == old["checked_at"]
    assert current["snapshot"]["seasons"] == old["snapshot"]["seasons"]
    projected = tv_provider_requests.project_library(db, 1, service, current, 77)
    assert projected["snapshot"].get("ready", 0) == len(ready_episodes)
    assert {
        episode["episode"]
        for season in projected["snapshot"]["seasons"]
        for episode in season["episodes"]
        if episode.get("available")
    } == ready_episodes
    assert db.execute("SELECT count(*) FROM tv_fallback_transfers").fetchone()[0] == 0


def test_only_stale_attempted_aired_episodes_are_eligible():
    now = datetime(2026, 10, 10, 12, tzinfo=UTC)
    old = {"aired_at": "2026-10-01", "scraped_at": "2026-10-10T09:00:00Z", "scraped_times": 2}
    assert tv_provider_requests._fallback_eligible(old, "Looking for episodes", now)
    assert not tv_provider_requests._fallback_eligible(old, "Transferring", now)
    assert not tv_provider_requests._fallback_eligible(
        {**old, "scraped_times": 1}, "Looking for episodes", now
    )
    assert not tv_provider_requests._fallback_eligible(
        {**old, "aired_at": "2026-10-11"}, "No release found", now
    )


class PublishedLibrary:
    def __init__(self, *, hash_value=HASH, selected=True):
        self.hash_value = hash_value
        self.selected = selected

    async def inventory(self, token):
        assert token == FIXTURE_ACCOUNT
        return {"abc": {"status": "downloaded", "hash": self.hash_value, "filename": "opaque"}}, {}

    async def _torrent(self, token, record):
        assert token == FIXTURE_ACCOUNT and record == "abc"
        files = {4: {"path": "/opaque/unknown.mkv", "bytes": 1234}}
        return files, {4: "synthetic"} if self.selected else {}, self.hash_value

    async def torrent_source(self, token, record, file_id, *, inventory):
        assert (token, record, file_id) == (FIXTURE_ACCOUNT, "abc", 4) and self.selected
        return CloudSource(
            "unknown.mkv",
            "synthetic-identity",
            "synthetic-version",
            20,
            account_binding(FIXTURE_ACCOUNT),
            "",
        )


@pytest.mark.anyio
async def test_fallback_does_not_reacquire_a_watched_episode(request_db):
    db = request_db
    tv_provider_requests._write_snapshot(db, 1, 77, _snapshot(1))
    db.execute("INSERT INTO tv_catalog VALUES(1,77,'{}','2026-01-01T00:00:00Z')")
    db.execute(
        """INSERT INTO tv_episodes(user_id,tmdb_id,season_number,episode_number,
               metadata_json,watched,updated_at) VALUES(1,77,3,1,'{}',1,'2026-01-01T00:00:00Z')"""
    )
    provider = FixtureProvider("/Fixture Show S03E01 1080p.mkv")
    candidate = Candidate(
        f"{TITLE} S03E01 1080p", magnet=f"magnet:?xt=urn:btih:{HASH}", size_bytes=1234
    )
    await tv_fallback.submit(
        db, 1, 77, 3, 1, [candidate], library=FixtureInventory(), provider=provider
    )
    assert provider.added == 0


def test_tv_search_evidence_explains_the_resolution_filter():
    request = request_candidates.JudgeRequest(
        title=TITLE, kind="tv", season=3, episode=1, allowed_resolutions=("1080p",)
    )
    release = Candidate(
        f"{TITLE} S03E01 720p", magnet=f"magnet:?xt=urn:btih:{HASH}", size_bytes=1234
    )
    assert request_candidates.judge(release, request).code == "quality_excluded"


@pytest.mark.anyio
async def test_published_match_requires_saved_account_bound_hash_and_exact_selected_file(
    request_db, monkeypatch
):
    db = request_db
    scope = SimpleNamespace(kind="personal", viewer_id=1, operational_owner_id=1)
    monkeypatch.setattr(debrid_catalog, "account_token", lambda *_: FIXTURE_ACCOUNT)
    monkeypatch.setattr(
        debrid_catalog,
        "catalog_title",
        lambda _db, _scope, domain, key, season, episode=0: CatalogTitle(
            domain, key, TITLE, 2025, season, episode
        ),
    )
    snapshot = {
        **_snapshot(1),
        "published_files": {
            "binding": account_binding(FIXTURE_ACCOUNT),
            "episodes": [[3, 1, HASH, "opaque", "unknown.mkv"]],
        },
    }
    tv_provider_requests._write_snapshot(db, 1, 77, snapshot)
    library = PublishedLibrary()
    availability = await debrid_catalog.tv_episode_ids(db, scope, "77", library, seasons=(3,))
    assert availability.episodes == {(3, 1)}
    source, _ = await debrid_catalog.resolve_catalog(db, scope, "tv", "77", 3, 1, library)
    assert source.locator[1] == PublishedEpisode(HASH, "opaque", "unknown.mkv")
    for invalid in [PublishedLibrary(hash_value="B" * 40), PublishedLibrary(selected=False)]:
        assert not (
            await debrid_catalog.tv_episode_ids(db, scope, "77", invalid, seasons=(3,))
        ).episodes
        assert await debrid_catalog.resolve_catalog(db, scope, "tv", "77", 3, 1, invalid) is None
    snapshot["published_files"]["binding"] = account_binding("different-account")
    db.execute("UPDATE tv_provider_requests SET snapshot_json=?", (json.dumps(snapshot),))
    with pytest.raises(DebridLibraryError, match="no longer available"):
        debrid_catalog.revalidate_catalog(db, source)


@pytest.mark.anyio
async def test_submit_season_pack_selects_all_missing_episodes_and_tracks_receipts(request_db):
    db = request_db
    tv_provider_requests._write_snapshot(db, 1, 77, _snapshot(1, 2, 3))
    pack_hash = "B" * 40

    class PackSource:
        async def search(self, query):
            assert query == f"{TITLE} S03"
            return [
                Candidate(
                    f"{TITLE} S03 1080p BluRay",
                    magnet=f"magnet:?xt=urn:btih:{pack_hash}",
                    seeders=14,
                    size_bytes=8 * 1024**3,
                ),
                Candidate(
                    f"{TITLE} S03E01 1080p WEB-DL",
                    magnet="magnet:?xt=urn:btih:" + "C" * 40,
                    seeders=30,
                ),
            ]

    class PackProvider:
        def __init__(self):
            self.added = []
            self.selected = []
            self.done = False

        async def add_magnet(self, magnet):
            self.added.append(magnet)
            return "pack123"

        async def get_torrent(self, item_id, *, require_definite_absence):
            assert item_id == "pack123" and require_definite_absence
            return RDTorrent(
                item_id,
                f"{TITLE} S03 1080p BluRay",
                "downloaded" if self.done else "waiting_files_selection",
                100 if self.done else 0,
                8 * 1024**3,
                0,
                ("l1", "l2", "l3") if self.done else (),
                (
                    RDFile(11, f"/{TITLE}.S03E01.mkv", 1000, self.done),
                    RDFile(12, f"/{TITLE}.S03E02.mkv", 1000, self.done),
                    RDFile(13, f"/{TITLE}.S03E03.mkv", 1000, self.done),
                    RDFile(14, "/Featurette.Sample.mkv", 200, False),
                ),
                pack_hash,
            )

        async def select_files(self, item_id, files):
            self.selected.append((item_id, files))
            self.done = True
            return True

    provider = PackProvider()
    searched, submitted = await tv_fallback.submit_season_pack(
        db,
        1,
        77,
        3,
        [1, 2, 3],
        catalogs=[PackSource()],
        library=FixtureInventory(),
        provider=provider,
    )
    assert (searched, submitted) == (True, True)
    assert provider.added == [f"magnet:?xt=urn:btih:{pack_hash}"]
    assert provider.selected == [("pack123", "11,12,13")]
    assert await tv_fallback.advance_pending(db, 1, 77, provider=provider) is False
    binding = account_binding(FIXTURE_ACCOUNT)
    assert tv_fallback.receipts(db, 1, 77, binding) == {
        (3, 1): "downloaded",
        (3, 2): "downloaded",
        (3, 3): "downloaded",
    }


@pytest.mark.anyio
async def test_tv_fallback_cleans_up_failed_and_mismatched_torrents(request_db):
    db = request_db
    tv_provider_requests._write_snapshot(db, 1, 77, _snapshot(1))

    class MismatchCleanupProvider:
        def __init__(self):
            self.added = 0
            self.deleted = []

        async def add_magnet(self, _magnet):
            self.added += 1
            return "badtorrent1"

        async def get_torrent(self, item_id, *, require_definite_absence):
            assert item_id == "badtorrent1" and require_definite_absence
            return RDTorrent(
                item_id,
                "Fixture Show S03E02 1080p",
                "waiting_files_selection",
                0,
                1234,
                0,
                (),
                (RDFile(9, "/Fixture Show S03E02 1080p.mkv", 1234, False),),
                HASH,
            )

        async def delete_torrent(self, item_id, *, require_exact_id=False):
            assert require_exact_id is True
            self.deleted.append(item_id)
            return True

    provider = MismatchCleanupProvider()
    candidate = Candidate(
        f"{TITLE} S03E01 1080p", magnet=f"magnet:?xt=urn:btih:{HASH}", size_bytes=1234
    )
    await tv_fallback.submit(
        db, 1, 77, 3, 1, [candidate], library=FixtureInventory(), provider=provider
    )
    assert await tv_fallback.advance_pending(db, 1, 77, provider=provider) is False
    assert tv_fallback.receipts(db, 1, 77, account_binding(FIXTURE_ACCOUNT)) == {
        (3, 1): "file_mismatch"
    }
    assert provider.deleted == ["badtorrent1"]


@pytest.mark.anyio
async def test_submit_season_pack_skips_when_multiseason_pack_already_in_rd(request_db):
    db = request_db
    tv_provider_requests._write_snapshot(db, 1, 77, _snapshot(1, 2, 3))
    pack_hash = "B" * 40

    class PackSource:
        async def search(self, _query):
            return [
                Candidate(
                    f"{TITLE} S03 1080p BluRay",
                    magnet=f"magnet:?xt=urn:btih:{pack_hash}",
                    seeders=14,
                    size_bytes=8 * 1024**3,
                )
            ]

    class ExistingCompleteInventory:
        async def fresh_torrents(self, token):
            assert token == FIXTURE_ACCOUNT
            return {
                "complete_pack": {
                    "id": "complete_pack",
                    "filename": f"{TITLE}.S01-S05.COMPLETE.1080p.x265",
                    "status": "downloaded",
                    "hash": "d" * 40,
                }
            }

    class ForbiddenAddProvider:
        async def add_magnet(self, _magnet):
            raise AssertionError("should not add duplicate season pack")

    searched, submitted = await tv_fallback.submit_season_pack(
        db,
        1,
        77,
        3,
        [1, 2, 3],
        catalogs=[PackSource()],
        library=ExistingCompleteInventory(),
        provider=ForbiddenAddProvider(),
    )
    assert (searched, submitted) == (True, False)


@pytest.mark.anyio
async def test_completed_season_pack_deletes_superseded_episode_torrents(request_db):
    db = request_db
    tv_provider_requests._write_snapshot(db, 1, 77, _snapshot(1, 2, 3))
    binding = account_binding(FIXTURE_ACCOUNT)
    db.execute(
        """INSERT INTO tv_fallback_transfers(
           user_id,title_id,season,episode,account_binding,torrent_hash,torrent_id,state)
           VALUES(1,77,3,1,?,?,?,'downloaded')""",
        (binding, "e" * 40, "oldep1tid"),
    )
    db.execute(
        """INSERT INTO tv_fallback_transfers(
           user_id,title_id,season,episode,account_binding,torrent_hash,torrent_id,state)
           VALUES(1,77,3,2,?,?,?,'downloaded')""",
        (binding, "f" * 40, "oldep2tid"),
    )
    db.commit()
    pack_hash = "B" * 40

    class PackSource:
        async def search(self, _query):
            return [
                Candidate(
                    f"{TITLE} S03 1080p BluRay",
                    magnet=f"magnet:?xt=urn:btih:{pack_hash}",
                    seeders=14,
                    size_bytes=8 * 1024**3,
                )
            ]

    class PackCleanupProvider:
        def __init__(self):
            self.added = []
            self.selected = []
            self.deleted = []
            self.done = False

        async def add_magnet(self, magnet):
            self.added.append(magnet)
            return "pack123"

        async def get_torrent(self, item_id, *, require_definite_absence):
            assert item_id == "pack123" and require_definite_absence
            return RDTorrent(
                item_id,
                f"{TITLE} S03 1080p BluRay",
                "downloaded" if self.done else "waiting_files_selection",
                100 if self.done else 0,
                8 * 1024**3,
                0,
                ("l1", "l2", "l3") if self.done else (),
                (
                    RDFile(11, f"/{TITLE}.S03E01.mkv", 1000, self.done),
                    RDFile(12, f"/{TITLE}.S03E02.mkv", 1000, self.done),
                    RDFile(13, f"/{TITLE}.S03E03.mkv", 1000, self.done),
                ),
                pack_hash,
            )

        async def select_files(self, item_id, files):
            self.selected.append((item_id, files))
            self.done = True
            return True

        async def delete_torrent(self, item_id, *, require_exact_id=False):
            assert require_exact_id is True
            self.deleted.append(item_id)
            return True

    provider = PackCleanupProvider()
    searched, submitted = await tv_fallback.submit_season_pack(
        db,
        1,
        77,
        3,
        [1, 2, 3],
        catalogs=[PackSource()],
        library=FixtureInventory(),
        provider=provider,
    )
    assert (searched, submitted) == (True, True)
    assert await tv_fallback.advance_pending(db, 1, 77, provider=provider) is False
    assert sorted(provider.deleted) == ["oldep1tid", "oldep2tid"]
    states = [
        r["state"]
        for r in db.execute(
            "SELECT state FROM tv_fallback_transfers WHERE user_id=1 AND title_id=77 ORDER BY episode"
        ).fetchall()
    ]
    assert states == ["superseded", "superseded"]
    assert tv_fallback.receipts(db, 1, 77, binding) == {
        (3, 1): "downloaded",
        (3, 2): "downloaded",
        (3, 3): "downloaded",
    }
