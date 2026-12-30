"""On a cloud or local route a title has what can play there, whatever Plex lists."""

from __future__ import annotations

import asyncio
import html
import importlib
import re
import shutil
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from omakase.plus import (
    debrid_anime,
    discover_hub,
    for_you,
    library_disk,
    local_library,
    local_list,
    media_sync,
    native_tv_library,
    notifications,
    secrets,
    server_files,
)
from omakase.plus.auth import create_session
from omakase.plus.catalog import AliasCatalogWindow
from omakase.plus.manifest import store_curator_receipt
from omakase.plus.media_store import ensure_media_provider, upsert_asset, upsert_monitor
from omakase.plus.media_types import MediaCandidate, MediaRecheckIntent, MediaSyncResult
from omakase.plus.product_views import home_view, library_titles, title_detail
from omakase.plus.providers.contracts import ProviderCapabilities
from omakase.plus.web_playback_catalog import personal_scope
from tests.plus.master_key_fixture import block_network, open_database, use_key
from tests.plus.test_one_download_per_episode import Provider
from tests.plus.test_product_views import _curator_receipt

KEY = "a" * 64
DELETED = "2026-12-05T07:01:00Z"
ROUTES = ("cloud", "local")
# name: anilist id, title, format, release status, expected, aired, episodes that can play
SHOWS = {
    "finished": (1001, "Complete Show", "TV", "FINISHED", 3, 3, (1, 2, 3)),
    "airing": (1002, "Airing Show", "TV", "RELEASING", 12, 3, (1, 2, 3)),
    "partial": (1003, "Partial Show", "TV", "FINISHED", 3, 3, (1, 2)),
    "film": (1004, "Some Film", "MOVIE", "FINISHED", 1, 1, (1,)),
    "nothing": (1005, "Empty Show", "TV", "FINISHED", 3, 3, ()),
}
COMPLETE = ("finished", "airing", "film")


class Home:
    """One synthetic household: the same five titles on the route asked for."""

    def __init__(self, folder, monkeypatch):
        self.folder, self.monkeypatch = folder, monkeypatch
        self.root = folder / "library"
        self.db = None
        self.ids = {}

    def build(self, route, *, files=True):
        use_key(self.monkeypatch, KEY)
        self.db = db = open_database(self.folder)
        db.execute("INSERT INTO users(id,email,password_hash) VALUES(1,'v@example.invalid','x')")
        if route == "cloud":
            secrets.store_secret(db, 1, "realdebrid_api_key", "synthetic-token")
        elif route == "plex":
            secrets.store_secret(db, 1, "plex_url", "https://plex.fixture.invalid")
            secrets.store_secret(db, 1, "plex_token", "synthetic-plex-token")
        else:
            for category in ("anime", "anime-movies", "movies", "tv"):
                (self.root / category).mkdir(parents=True)
            self.monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(self.root))
        for name, (anilist_id, title, kind, status, expected, aired, episodes) in SHOWS.items():
            self.ids[name] = upsert_monitor(
                db,
                user_id=1,
                anilist_id=anilist_id,
                title=title,
                format=kind,
                release_status=status,
                season_number=1,
                expected_episodes=expected,
                aired_episodes=aired,
            )
            if not files or not episodes:
                continue
            if route == "local":
                self.write(title, anilist_id, kind, episodes)
            else:
                self.copy(name, episodes)
        db.commit()
        local_library.invalidate_cache()
        return db

    def write(self, title, anilist_id, kind, episodes):
        folder = f"{title} {{anilist-{anilist_id}}}"
        if kind == "MOVIE":
            paths = [self.root / "anime-movies" / folder / f"{title}.mkv"]
        else:
            season = self.root / "anime" / folder / "Season 01"
            paths = [season / f"{title} - {episode:02d}.mkv" for episode in episodes]
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")

    def copy(self, name, episodes, status="downloaded", **extra):
        number = self.db.execute("SELECT count(*) FROM media_assets").fetchone()[0] + 1
        ready = status == "downloaded"
        upsert_asset(
            self.db,
            monitor_id=self.ids[name],
            torrent_hash=f"{number:040X}",
            source_title=f"{SHOWS[name][1]} [1080p]",
            quality="1080p",
            status=status,
            planned_coverage=list(episodes),
            usable_coverage=list(episodes) if ready else [],
            inventory_fingerprint="f" * 64 if ready else "",
            inventory_verified_at="2026-01-01T00:00:00Z" if ready else None,
            **({"rd_torrent_id": f"copy{number}"} | extra),
        )

    def cards(self, **options):
        found = library_titles(self.db, user_id=1, **{"lifecycle": "all", **options})
        by_title = {card["title"]: card for card in found}
        return {name: by_title[show[1]] for name, show in SHOWS.items() if show[1] in by_title}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("OMAKASE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "true")
    monkeypatch.delenv("OMAKASE_LIBRARY_ROOT", raising=False)
    local_library.invalidate_cache()
    household = Home(tmp_path, monkeypatch)
    yield household
    if household.db is not None:
        household.db.close()
    local_library.invalidate_cache()


def _words(card):
    return " | ".join(str(value) for value in card.values())


def _local_copy_on_record(home, db):
    """What the app remembers of a local download, which outlives the disk going away."""
    provider = ensure_media_provider(
        db,
        user_id=1,
        kind="local_import",
        label="Local files",
        config={"import_roots": ["/imports"]},
        capabilities={"adoption": True, "local_storage": True},
    )
    home.copy(
        "finished",
        (1, 2, 3),
        provider_id=provider,
        rd_torrent_id="",
        storage_backend="local",
        storage_locator="Complete Show/Season 01",
    )
    db.commit()


@pytest.mark.parametrize("route", ROUTES)
def test_what_can_play_is_ready_without_plex(home, route):
    home.build(route)
    # A copy still waiting in the queue must not turn a complete show into "Finding episodes".
    home.copy("finished", (1, 2, 3), status="queued")

    cards = home.cards()

    for name in COMPLETE:
        card = cards[name]
        assert (card["state"], card["status_label"], card["lifecycle_label"]) == (
            "ready",
            "Ready",
            "Ready to start",
        ), name
        assert card["nothing_missing"] is True
        assert card["publication_pending"] is False
        assert card["play_url"]
        assert "Plex" not in _words(card)
    assert cards["finished"]["usable"] == 3
    assert cards["airing"]["usable"] == cards["airing"]["required"] == 3
    assert cards["film"]["usable"] == 1
    available = home.cards(lifecycle="available")
    assert set(available) == {"finished", "airing", "film", "partial"}


@pytest.mark.parametrize("route", ROUTES)
def test_missing_episodes_stay_honest_without_plex_words(home, route):
    db = home.build(route)

    cards = home.cards()

    partial, nothing = cards["partial"], cards["nothing"]
    assert (partial["state"], partial["status_label"]) == ("attention", "2 of 3 episodes ready")
    assert partial["usable"] == 2 and partial["nothing_missing"] is False
    assert (nothing["state"], nothing["usable"], nothing["lifecycle_label"]) == (
        "attention",
        0,
        "No source",
    )
    assert nothing["status_label"] == "No media source found · 3 episodes missing"
    assert "Plex" not in _words(partial) + _words(nothing)
    attention = home_view(db, user_id=1)["attention"]
    assert {item["title"] for item in attention} == {"Partial Show", "Empty Show"}


@pytest.mark.parametrize("route", ROUTES)
def test_a_title_taken_off_the_list_asks_for_nothing(home, route):
    db = home.build(route)
    local_list.set_local_removed(db, user_id=1, monitor_id=home.ids["finished"], removed=True)
    db.commit()

    title = title_detail(db, user_id=1, monitor_id=home.ids["finished"])

    assert (title["state"], title["status_label"], title["lifecycle_label"]) == (
        "planned",
        "Removed from your list",
        "Removed from your list",
    )


def test_plex_route_still_asks_plex(home):
    db = home.build("plex")
    receipt = _curator_receipt(anilist_id=1001, season=1, episodes=3)
    listed = receipt["title_coverage"][0]
    receipt["title_coverage"] = [
        listed,
        {**listed, "anilist_id": 1002, "plex_visible_count": 0},
        {**listed, "anilist_id": 1003, "usable_count": 2, "plex_visible_count": 1},
    ]
    store_curator_receipt(db, receipt, received_at="2026-07-26T12:00:10Z")
    db.commit()

    cards = home.cards()

    assert (cards["finished"]["state"], cards["finished"]["status_label"]) == ("ready", "Ready")
    assert cards["airing"]["state"] == "acquiring"
    assert cards["airing"]["lifecycle_label"] == "Publishing to Plex"
    assert cards["airing"]["publication_pending"] is True
    assert cards["partial"]["state"] == "attention"
    assert cards["film"]["state"] == "attention"
    assert cards["nothing"]["state"] == "attention"
    assert all(card["playable_episodes"] is None for card in cards.values())
    assert not any(card["nothing_missing"] for card in cards.values())


def test_unreadable_connection_claims_neither_ready_nor_new_missing(home):
    home.build("cloud")
    before = home.cards()["finished"]
    assert before["state"] == "ready"

    use_key(home.monkeypatch, "b" * 64)
    cards = home.cards()

    assert all(card["state"] != "ready" for card in cards.values())
    assert all(card["playable_episodes"] is None for card in cards.values())
    assert not any(card["nothing_missing"] or card.get("play_url") for card in cards.values())


@pytest.mark.parametrize("trouble", ["folder gone", "empty mount point"])
def test_unmounted_disk_is_unconfirmed_not_missing(home, trouble):
    db = home.build("local")
    _local_copy_on_record(home, db)
    shutil.rmtree(home.root)
    if trouble == "empty mount point":
        (home.root / "anime").mkdir(parents=True)
    local_library.invalidate_cache()

    cards = home.cards()

    for name, card in cards.items():
        assert card["availability_unknown"] is True, name
        assert card["state"] != "ready" and card["nothing_missing"] is False, name
        assert card["status_label"] == "Availability unconfirmed", name
        assert card["lifecycle_label"] == "Availability unconfirmed", name
        assert not card.get("play_url"), name
        assert "Plex" not in _words(card), name
    assert home.cards(lifecycle="available") == {}


def test_empty_folder_with_nothing_on_record_is_simply_empty(home):
    home.build("local", files=False)

    cards = home.cards()

    assert not any(card["availability_unknown"] for card in cards.values())
    assert cards["finished"]["status_label"] == "No media source found · 3 episodes missing"


@pytest.mark.parametrize("route", ROUTES)
def test_a_list_reads_the_source_once(home, route):
    db = home.build(route)
    scope = personal_scope(db, 1)
    reads = []

    def counted(module, name):
        real = getattr(module, name)

        def call(*args, **kwargs):
            reads.append(name)
            return real(*args, **kwargs)

        home.monkeypatch.setattr(module, name, call)

    counted(debrid_anime, "load_anime_assets")
    counted(local_library, "local_anime_episodes")
    expected = ["load_anime_assets"] if route == "cloud" else ["local_anime_episodes"] * len(SHOWS)

    home.cards(library_scope=scope)
    assert reads == expected
    reads.clear()
    native = native_tv_library.collection(db, scope, "anime", 0)
    assert reads == expected

    items = {item["title"]: item for item in native["items"]}
    for name in COMPLETE:
        item = items[SHOWS[name][1]]
        assert item["featured_path"] and item["note"] == "Ready to start"
    assert not any("Plex" in str(item["note"]) for item in items.values())


@pytest.fixture
def browser(home, monkeypatch):
    """The real server over the household's database, signed in."""
    block_network(monkeypatch)
    monkeypatch.delenv("OMAKASE_ALLOWED_HOSTS", raising=False)
    server = sys.modules.pop("omakase.web.server", None)
    opened = []

    def open_app():
        app = importlib.import_module("omakase.web.server").app
        client = TestClient(app, base_url="https://testserver", follow_redirects=False)
        client.__enter__()
        opened.append(client)
        client.cookies.set(
            "omakase_session",
            create_session(home.db, 1),
            domain="testserver.local",
            path="/plus",
        )

        def read(path):
            response = client.get(path, headers={"Accept": "text/html"})
            assert response.status_code == 200
            page = html.unescape(response.text)
            return re.search(r"<main\b.*</main>", page, re.S)[0]

        return read

    yield open_app
    for client in opened:
        client.__exit__(None, None, None)
    sys.modules.pop("omakase.web.server", None)
    if server is not None:
        sys.modules["omakase.web.server"] = server


@pytest.mark.parametrize("route", ROUTES)
def test_title_page_offers_no_repair_when_nothing_is_missing(home, browser, route):
    home.build(route)
    read = browser()

    for name, stock in (
        ("finished", "3 of 3 episodes ready"),
        ("airing", "3 of 3 episodes ready"),
        ("film", "Ready"),
    ):
        page = read(f"/plus/library/{home.ids[name]}")
        assert stock in page, name
        assert "needs attention" not in page, name
        assert "Look for missing episodes" not in page, name
        assert "Find missing episodes" not in page, name
        assert "No copy found yet" not in page, name
        assert "Check the match" in page, name
        assert "Plex" not in page, name

    page = read(f"/plus/library/{home.ids['partial']}")
    assert "2 of 3 episodes ready, needs attention" in page
    assert "Look for missing episodes" in page and "Check the match" in page
    assert "Plex" not in page

    library = read("/plus/library")
    marks = library.count("Needs attention</") - library.count("Needs attention</option>")
    assert marks == 2
    assert "Plex" not in library


def test_title_page_without_the_web_player_still_sees_the_files(home, browser):
    home.build("local")
    home.monkeypatch.setenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "false")

    page = browser()(f"/plus/library/{home.ids['finished']}")

    assert "3 of 3 episodes ready" in page
    assert "No copy found yet" not in page and "needs attention" not in page


def test_title_page_with_the_disk_gone_says_unconfirmed(home, browser):
    db = home.build("local")
    _local_copy_on_record(home, db)
    shutil.rmtree(home.root)
    local_library.invalidate_cache()
    read = browser()

    page = read(f"/plus/library/{home.ids['finished']}")

    assert "Unconfirmed while the files on this server can't be reached" in page
    assert "Availability unconfirmed" in page
    assert "needs attention" not in page and "No copy found yet" not in page
    assert "Look for missing episodes" not in page  # they would all seem to be missing
    assert "Plex" not in page


@pytest.mark.parametrize("trouble", ["folder gone", "empty mount point"])
def test_the_library_page_keeps_its_titles_when_the_disk_is_gone(home, browser, trouble):
    db = home.build("local")
    _local_copy_on_record(home, db)
    for category in ("anime", "anime-movies"):
        shutil.rmtree(home.root / category)
        if trouble == "empty mount point":
            (home.root / category).mkdir()
    local_library.invalidate_cache()

    page = browser()("/plus/library")

    assert "Complete Show" in page and "Availability unconfirmed" in page


def _requested(home, name):
    home.db.execute(
        "INSERT INTO for_you_requests(user_id,kind,title_id,title) VALUES(1,'anime',?,?)",
        (str(SHOWS[name][0]), SHOWS[name][1]),
    )
    home.db.commit()


def _request_card(home, name):
    page = asyncio.run(for_you.dashboard(home.db, 1))
    cards = [card for group in page["categories"] for card in group["requests"]]
    return next(card for card in cards if card["title"] == SHOWS[name][1])


def test_a_request_and_the_library_count_the_same_episodes(home):
    """A copy that is only at Real-Debrid cannot play where the files of this server do."""
    home.build("local")
    home.copy("partial", (1, 2, 3))
    _requested(home, "partial")

    assert home.cards()["partial"]["usable"] == 2
    assert _request_card(home, "partial")["progress"]["ready"] == 2


def test_a_request_keeps_its_count_while_the_disk_is_gone(home):
    db = home.build("local", files=False)
    _local_copy_on_record(home, db)
    _requested(home, "finished")

    assert _request_card(home, "finished")["progress"]["ready"] == 3


@pytest.mark.parametrize(("route", "label"), [("local", "In your library"), ("plex", "On Plex")])
def test_a_library_without_plex_is_not_called_plex(home, route, label):
    db = home.build(route, files=False)

    assert discover_hub._present_label(db, 1) == label


def test_no_notice_about_a_show_that_plays(home):
    db = home.build("local")
    for name in ("partial", "nothing"):
        _requested(home, name)
    db.execute("UPDATE media_monitors SET consecutive_failures=5")
    db.commit()

    feed = notifications.notification_feed(db, user_id=1)

    assert [item["title"] for item in feed["items"]] == ["Empty Show"]
    assert (feed["count"], feed["unread_count"]) == (1, 1)


def _downloads():
    return SimpleNamespace(
        capabilities=ProviderCapabilities(
            kind="qbittorrent",
            acquisition=True,
            adoption=True,
            instant_check=False,
            file_selection=False,
            deletion=False,
            local_storage=True,
        )
    )


def test_looking_for_missing_episodes_goes_by_the_files_that_are_here(home):
    db = home.build("local")
    home.copy("partial", (1, 2, 3))
    monitor = db.execute(
        "SELECT * FROM media_monitors WHERE id=?", (home.ids["partial"],)
    ).fetchone()

    assert media_sync._present_episodes(db, monitor, _downloads(), asked=True) == {1, 2}
    # Nothing that is on record anywhere is fetched by itself.
    assert media_sync._present_episodes(db, monitor, _downloads(), asked=False) == {1, 2, 3}
    # Real-Debrid plays its own copy, so there nothing is missing.
    assert media_sync._present_episodes(db, monitor, SimpleNamespace(), asked=True) == {1, 2, 3}


def test_nothing_counts_as_missing_while_the_disk_is_gone(home):
    db = home.build("local", files=False)
    _local_copy_on_record(home, db)
    monitor = db.execute(
        "SELECT * FROM media_monitors WHERE id=?", (home.ids["finished"],)
    ).fetchone()

    assert media_sync._present_episodes(db, monitor, _downloads(), asked=True) == {1, 2, 3}


def test_a_film_that_is_here_is_not_looked_for(home):
    db = home.build("local")
    monitor = db.execute("SELECT * FROM media_monitors WHERE id=?", (home.ids["film"],)).fetchone()

    assert media_sync._present_episodes(db, monitor, _downloads(), asked=True) == {1}


def _identity(*args, **kwargs):
    return SimpleNamespace(
        anilist_id=1003,
        title="Partial Show",
        search_titles=("Partial Show",),
        genres=(),
        format="TV",
        status="FINISHED",
        season_number=1,
        episodes=3,
        aired_episodes=3,
        next_airing_at=None,
        season_year=None,
    )


def _check(home, provider, *, asked=True, now="2026-12-05T07:00:00Z"):
    """One check of "Partial Show", by a click or by the schedule. Return what it says."""
    monitor_id = home.ids["partial"]
    local_library.invalidate_cache()
    receipt = asyncio.run(
        media_sync.run_media_sync(
            home.db,
            entrypoint="product_retry" if asked else "scheduled",
            monitor_ids=(monitor_id,),
            now=now,
            recheck=MediaRecheckIntent(1, monitor_id, upgrade_to_1080=False) if asked else None,
            provider_factory=lambda user_id: provider,
            identity_resolver=_identity,
        )
    )
    return receipt.monitor_results[0]


@pytest.fixture
def releases(monkeypatch):
    """Three releases of "Partial Show", one for each episode, wherever is searched."""
    found = tuple(
        MediaCandidate(
            torrent_hash=f"{episode:040d}",
            source_title=f"[A] Partial Show S01E{episode:02d} [1080p][Multi-Subs]",
            magnet=f"{episode:040d}",
            seeders=50,
            size_bytes=1_400_000_000,
            quality="1080p",
            score=100,
            coverage=frozenset({episode}),
            search_alias="Partial Show",
        )
        for episode in (1, 2, 3)
    )

    async def search(*args, **kwargs):
        return (AliasCatalogWindow("Partial Show", found, True),)

    monkeypatch.setattr(media_sync, "search_alias_windows", search)
    return [item.magnet for item in found]


def test_a_click_and_the_checks_after_it_leave_the_files_that_are_here(home, releases):
    """Files that somebody put there by hand are on no record."""
    home.build("local")
    provider = Provider()

    _check(home, provider)
    assert provider.added == releases[2:]

    _check(home, provider, asked=False, now="2026-12-05T07:15:00Z")
    assert provider.added == releases[2:]


def test_the_schedule_leaves_the_files_that_are_here(home, releases):
    home.build("local")
    provider = Provider()

    _check(home, provider, asked=False)

    assert provider.added == releases[2:]


@pytest.mark.parametrize("chosen", [True, False])
@pytest.mark.parametrize("asked", [True, False])
def test_nothing_is_downloaded_while_the_disk_is_away(home, releases, asked, chosen):
    db = home.build("local")
    if chosen:
        secrets.store_secret(db, 1, "preferred_playback_provider", "local")
        secrets.store_secret(db, 1, "realdebrid_api_key", "synthetic-token")
    shutil.rmtree(home.root)
    provider = Provider()

    result = _check(home, provider, asked=asked)

    assert provider.added == []
    assert result.detail.startswith("The files on this server can't be reached")
    row = db.execute("SELECT active FROM media_monitors WHERE id=?", (home.ids["partial"],))
    assert row.fetchone()[0] == 1  # looked at again when the disk is back


def _emptied(home):
    """The folder that is left when its disk is not mounted: another one, without files."""
    home.root.rename(home.root.with_name("the-disk"))
    for category in ("anime", "anime-movies", "movies", "tv"):
        (home.root / category).mkdir(parents=True)


def _deleted(home):
    """The same folder, whose anime somebody has deleted."""
    shutil.rmtree(home.root / "anime")
    shutil.rmtree(home.root / "anime-movies")


def test_an_empty_folder_is_not_believed_at_once(home, releases):
    home.build("local")
    provider = Provider()
    _check(home, provider, asked=False)  # sees episodes 1 and 2, and fetches 3
    provider.added.clear()
    _emptied(home)

    _check(home, provider, asked=False, now="2026-12-05T07:15:00Z")
    first = _check(home, provider, now="2026-12-05T07:20:00Z")
    assert provider.added == [] and first.detail.startswith("No anime is in the library folder")
    _check(home, provider, asked=False, now="2026-12-05T07:30:00Z")
    _check(home, provider, now="2026-12-05T07:35:00Z")
    assert provider.added == []

    _check(home, provider, now="2026-12-05T07:36:00Z")  # asked twice in a row
    assert sorted(provider.added) == releases[:2]

    provider.added.clear()
    home.root.rename(home.root.with_name("empty"))
    home.root.with_name("the-disk").rename(home.root)
    _check(home, provider, asked=False, now="2026-12-05T07:45:00Z")  # it was the disk after all
    assert provider.added == []


def test_the_button_is_offered_for_an_empty_folder_but_not_without_one(home, browser, releases):
    db = home.build("local")
    secrets.store_secret(db, 1, "preferred_playback_provider", "local")
    _check(home, Provider(), asked=False)
    _emptied(home)
    local_library.invalidate_cache()
    page = f"/plus/library/{home.ids['partial']}"
    assert "Look for missing episodes" in browser()(page)

    shutil.rmtree(home.root)
    local_library.invalidate_cache()
    assert "Look for missing episodes" not in browser()(page)


def test_a_download_is_not_put_into_the_folder_without_its_disk(home, releases, monkeypatch):
    """It would make the folder look like the library, with everything else missing."""
    home.build("local")
    provider = Provider()
    _check(home, provider, asked=False)
    name = "[A] Partial Show S01E03 [1080p].mkv"
    folder = home.folder / "import" / "omakase"
    folder.mkdir(parents=True)
    (folder / name).write_bytes(b"synthetic")
    monkeypatch.setenv("OMAKASE_IMPORT_ROOT", str(folder.parent))
    provider.files[releases[2]] = (name,)
    _emptied(home)

    _check(home, provider, asked=False, now="2026-12-05T07:15:00Z")
    _check(home, provider, now="2026-12-05T07:20:00Z")
    assert provider.added == releases[2:] and not list(home.root.rglob("*.mkv"))

    home.root.rename(home.root.with_name("empty"))
    home.root.with_name("the-disk").rename(home.root)
    _check(home, provider, asked=False, now="2026-12-05T07:30:00Z")  # the disk is back
    assert provider.added == releases[2:]
    assert name in [path.name for path in home.root.rglob("*.mkv")]


@pytest.mark.parametrize("moved", [True, False])
def test_an_emptied_library_gets_the_next_episodes(home, releases, moved):
    """Another show that is closed still has its record. Later the folder may be another one."""
    db = home.build("local")
    home.copy("finished", (1, 2, 3), storage_backend="local")
    _check(home, Provider(), asked=False)
    db.execute(
        "UPDATE media_assets SET status='removed' WHERE monitor_id=?", (home.ids["partial"],)
    )
    _deleted(home)
    provider = Provider()
    if moved:
        _check(home, Provider(), asked=False, now="2026-12-05T07:10:00Z")
        db.execute(
            "UPDATE media_assets SET status='removed' WHERE monitor_id=?", (home.ids["partial"],)
        )
        _emptied(home)

    _check(home, provider, asked=False, now="2026-12-05T07:15:00Z")

    assert sorted(provider.added) == releases


def test_a_folder_that_cannot_be_remembered_is_judged_by_the_records(home, releases, monkeypatch):
    db = home.build("local", files=False)
    monkeypatch.setattr(library_disk, "_memory", lambda database: None)
    library_disk.remember(db)
    assert library_disk.state(db) == library_disk.HERE
    home.copy("finished", (1, 2, 3), storage_backend="local")
    assert library_disk.state(db) == library_disk.UNSURE


def test_a_deleted_title_that_is_asked_for_again_is_fetched(home, releases):
    """Its files were counted before, and it was the only anime in the library."""
    db = home.build("local")
    _check(home, Provider(), asked=False)
    _deleted(home)
    db.execute("UPDATE media_assets SET status='removed'")
    provider = Provider()
    db.execute(
        "INSERT INTO anime_request_stops(monitor_id,stopped_at) VALUES(?,'2026-12-05T07:05:00Z')",
        (home.ids["partial"],),
    )

    server_files.resume_anime(db, home.ids["partial"])
    _check(home, provider, asked=False, now="2026-12-05T07:15:00Z")

    assert sorted(provider.added) == releases


def test_the_first_show_of_an_empty_library_is_fetched(home, releases):
    home.build("local", files=False)
    provider = Provider()

    _check(home, provider, asked=False)

    assert sorted(provider.added) == releases


def test_a_request_says_that_the_disk_is_away(home, releases):
    db = home.build("local")
    secrets.store_secret(db, 1, "preferred_playback_provider", "local")
    _requested(home, "partial")
    shutil.rmtree(home.root)
    _check(home, Provider(), asked=False)

    card = _request_card(home, "partial")
    assert card["category"] == "attention"
    assert card["detail"] == "The files on this server can't be reached right now."


@pytest.mark.parametrize(
    ("found", "removed", "expected"),
    [
        (True, False, (1, "2026-12-05T07:15:00Z")),
        (False, False, (0, None)),
        (True, True, (0, None)),  # taken away while the check ran
    ],
)
def test_a_download_started_by_hand_is_followed_to_the_end(
    home, monkeypatch, found, removed, expected
):
    """A finished show is not checked by itself any more, but its new download has to be."""
    db = home.build("local")
    monitor_id = home.ids["partial"]
    db.execute("UPDATE media_monitors SET active=0,next_check_at=NULL WHERE id=?", (monitor_id,))
    db.commit()

    async def reconcile(db, *, monitor_id, **_):
        if found:
            home.copy("partial", (3,), status="queued", storage_backend="local")
        if removed:
            db.execute("INSERT INTO anime_request_stops VALUES(?,?)", (monitor_id, DELETED))
        return MediaSyncResult(monitor_id, 1, "degraded", {3}, set(), (), "")

    monkeypatch.setattr(media_sync, "reconcile_monitor", reconcile)
    asyncio.run(
        media_sync.run_media_sync(
            db,
            entrypoint="product_retry",
            monitor_ids=(monitor_id,),
            now="2026-12-05T07:00:00Z",
            recheck=MediaRecheckIntent(1, monitor_id, upgrade_to_1080=False),
            provider_factory=lambda user_id: _downloads(),
            identity_resolver=_identity,
        )
    )

    row = db.execute("SELECT active,next_check_at FROM media_monitors WHERE id=?", (monitor_id,))
    assert tuple(row.fetchone()) == expected
