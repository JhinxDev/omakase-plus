"""Deleting a title by hand takes every copy: in the library, in qBittorrent, at Real-Debrid."""

from __future__ import annotations

import asyncio
import sqlite3
from types import SimpleNamespace

import pytest

from omakase.plus import (
    connections,
    for_you,
    local_library,
    media_cleanup_bulk,
    media_sync,
    movies_store,
    package_receipts,
    server_files,
    title_removal,
)
from omakase.plus import db as plus_db
from omakase.plus.debrid_library import DebridLibrary, DebridLibraryError, account_binding
from omakase.plus.notifications import notification_feed
from tests.plus.test_finished_titles import (
    HASH,
    SHOW,
    _downloaded,
    _Holder,
    _look_for_shows,
    _sonarr,
    anime,  # noqa: F401
    home,  # noqa: F401
)
from tests.plus.test_server_file_deletion import (
    HEAT,
    NOW,
    OWNER,
    _Arr,
    _clear_login_state,  # noqa: F401
    _Downloads,
    _Radarr,
    _sign_up,
    _web_client,  # noqa: F401
    _with_db,
    add_anime,
    add_movie,
    count,
    finish_watching,
    house,  # noqa: F401
    put,
    use,
    web,  # noqa: F401
)

AT_REAL_DEBRID = {
    "cloud-heat": {
        "id": "cloud-heat",
        "filename": "Heat.1995.1080p.BluRay.mkv",
        "status": "downloaded",
        "bytes": 9_000_000_000,
    },
    "cloud-show": {
        "id": "cloud-show",
        "filename": "Made.Up.Series.S01.1080p.WEB",
        "status": "downloaded",
        "bytes": 5_000_000_000,
    },
    "cloud-other": {
        "id": "cloud-other",
        "filename": "Another.Film.2001.1080p.mkv",
        "status": "downloaded",
        "bytes": 1_000_000_000,
    },
}


class _Cloud:
    """A Real-Debrid account that deletes what it is asked to, unless it refuses."""

    def __init__(self):
        self.deleted: list[str] = []
        self.refuse: set[str] = set()

    def __call__(self, _token):
        return self

    async def delete_torrent(self, torrent_id, *, require_exact_id=False):
        assert require_exact_id
        if torrent_id in self.refuse:
            return False
        self.deleted.append(torrent_id)
        return True


@pytest.fixture
def server(web, tmp_path, monkeypatch):  # noqa: F811
    """A signed-in owner who plays from this server, with a watched movie and show."""
    from omakase.plus.secrets import store_secret

    lib = tmp_path / "shared-library"
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib))
    movie = put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
    show = put(lib, "tv/Made Up Series {tmdb-111}/Season 01/Made Up Series S01E01.mkv")
    owner, csrf = _sign_up(web, "owner@example.com")

    def seed(db):
        import json

        add_movie(db, owner)
        db.execute(
            """INSERT INTO movie_history (user_id, imdb_id, tmdb_id, status, status_source,
                   created_at, updated_at) VALUES (?, ?, 949, 'completed', 'manual', ?, ?)""",
            (owner, HEAT, NOW, NOW),
        )
        db.execute(
            "INSERT INTO tv_catalog VALUES (?, 111, ?, ?)",
            (owner, json.dumps({**SHOW, "in_collection": True}), NOW),
        )
        db.execute(
            """INSERT INTO tv_history (user_id, tmdb_id, status, status_source, updated_at)
               VALUES (?, 111, 'completed', 'manual', ?)""",
            (owner, NOW),
        )
        store_secret(db, owner, "realdebrid_api_key", "made-up")

    _with_db(web, seed)
    arr, qb, cloud = _Arr(), _Downloads({"a": "Heat 1995 1080p"}), _Cloud()
    use(monkeypatch, arr=arr, qb=qb)
    monkeypatch.setattr(media_cleanup_bulk, "RealDebridClient", cloud)
    answers = SimpleNamespace(torrents=dict(AT_REAL_DEBRID))

    async def torrents(_self, _token):
        if answers.torrents is None:
            raise DebridLibraryError("Real-Debrid did not answer.")
        return answers.torrents

    monkeypatch.setattr(DebridLibrary, "fresh_torrents", torrents)

    def post(path, **data):
        return web.post(f"/plus/{path}", data={"csrf_token": csrf, **data}, follow_redirects=False)

    return SimpleNamespace(
        web=web, owner=owner, post=post, movie=movie, show=show, arr=arr, qb=qb, cloud=cloud,
        answers=answers, lib=lib,
    )  # fmt: skip


BOTH = pytest.mark.parametrize(
    "page,item,cloud_id", [("movies", HEAT, "cloud-heat"), ("tv", "111", "cloud-show")]
)


def path_of(server, page):
    return server.movie if page == "movies" else server.show


# -- movies and shows ----------------------------------------------------------------


@BOTH
def test_the_review_lists_every_place_and_deletes_there(server, page, item, cloud_id):
    review = server.post(f"{page}/completed/cleanup/preview", item_id=item)

    assert review.status_code == 200
    assert "This server" in review.text and "Real-Debrid" in review.text
    assert path_of(server, page).name in review.text
    assert AT_REAL_DEBRID[cloud_id]["filename"] in review.text
    assert AT_REAL_DEBRID["cloud-other"]["filename"] not in review.text
    assert path_of(server, page).exists() and not server.cloud.deleted  # a look deletes nothing

    done = server.post(f"{page}/completed/cleanup/execute", item_id=item)

    assert done.status_code == 303 and "notice=cleaned" in done.headers["location"]
    assert not path_of(server, page).exists()
    assert server.cloud.deleted == [cloud_id] and server.arr.deleted == 1
    assert server.qb.removed == (["a" * 40] if page == "movies" else [])
    receipt = _with_db(
        server.web, lambda db: tuple(db.execute("SELECT status FROM package_receipts").fetchone())
    )
    assert receipt == ("deleted",)


@BOTH
def test_one_title_from_its_own_page(server, page, item, cloud_id):
    done = server.post(f"{page}/{item}/remove", decision="delete")

    assert done.status_code == 303
    assert not path_of(server, page).exists() and server.cloud.deleted == [cloud_id]
    assert "This server" not in server.web.get(done.headers["location"]).text


@BOTH
def test_a_silent_real_debrid_does_not_keep_the_files_here(server, page, item, cloud_id):
    server.answers.torrents = None

    review = server.post(f"{page}/completed/cleanup/preview", item_id=item)
    assert review.status_code == 200 and "Real-Debrid did not answer" in review.text
    assert 'name="keep_cloud" value="1"' in review.text
    server.answers.torrents = dict(AT_REAL_DEBRID)  # back before the button is pressed
    done = server.post(f"{page}/completed/cleanup/execute", item_id=item, keep_cloud="1")

    assert "notice=cleaned_server" in done.headers["location"]
    assert not path_of(server, page).exists() and server.cloud.deleted == []


@BOTH
def test_a_refusal_at_real_debrid_is_reported(server, page, item, cloud_id):
    server.cloud.refuse = {cloud_id}

    answer = server.post(f"{page}/completed/cleanup/execute", item_id=item)

    assert answer.status_code == 409 and server_files.CLOUD_REFUSED in answer.text
    assert AT_REAL_DEBRID[cloud_id]["filename"] in answer.text  # still offered


@BOTH
@pytest.mark.parametrize("refused", [False, True])
def test_what_went_from_the_server_is_not_fetched_again(
    server, monkeypatch, page, item, cloud_id, refused
):
    """Also when Real-Debrid refuses its part after that."""

    def asked_for(db):
        movies_store.update_request(
            db, server.owner, HEAT, now=NOW, state="requested", code="requested"
        )
        db.execute(
            "INSERT INTO for_you_requests (user_id, kind, title_id, title) VALUES (?, 'tv', 111, 'x')",
            (server.owner,),
        )

    _with_db(server.web, asked_for)
    server.cloud.refuse = {cloud_id} if refused else set()
    server.post(f"{page}/completed/cleanup/execute", item_id=item)

    assert not path_of(server, page).exists()
    if page == "movies":
        request = _with_db(server.web, lambda db: movies_store.get_request(db, server.owner, HEAT))
        assert request["code"] == "copy_removed"
    else:
        asked = _sonarr(monkeypatch)
        _with_db(server.web, _look_for_shows)
        assert asked == []


@BOTH
def test_a_download_without_a_file_in_the_library_goes_too(server, page, item, cloud_id):
    path_of(server, page).unlink()
    local_library.invalidate_cache()
    server.qb.names = {"a": "Heat 1995 1080p", "b": "Made Up Series 2023 S01 1080p"}
    review = server.web.get(f"/plus/{page}/{item}/remove").text
    assert "If it is in qBittorrent, that download goes too." in review

    server.post(f"{page}/{item}/remove", decision="delete")

    assert server.qb.removed == ["a" * 40 if page == "movies" else "b" * 40]
    assert server.cloud.deleted == [cloud_id]


@BOTH
@pytest.mark.parametrize("why", ["library not there", "folder not recognised", "Radarr is down"])
def test_only_what_the_page_listed_is_deleted(
    server, monkeypatch, tmp_path, page, item, cloud_id, why
):
    """Radarr and Sonarr may hold files that Omakase cannot see."""
    kept = path_of(server, page)
    if why == "library not there":
        monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(tmp_path / "gone"))
    elif why == "folder not recognised":
        folder = kept.parents[len(kept.relative_to(server.lib).parts) - 2] / "Le Titre"
        folder.mkdir()
        kept = kept.rename(folder / "Le Titre S01E01.mkv")
    else:
        kept.unlink()
    local_library.invalidate_cache()
    before = kept.exists()

    def remove():
        assert why != "Radarr is down"
        kept.unlink()

    use(monkeypatch, arr=(arr := _Arr(remove)), qb=server.qb)
    review = server.web.get(f"/plus/{page}/{item}/remove").text
    assert "On this server" not in review and AT_REAL_DEBRID[cloud_id]["filename"] in review

    done = server.post(f"{page}/{item}/remove", decision="delete")

    assert done.status_code == 303 and server.cloud.deleted == [cloud_id]
    assert kept.exists() == before and arr.deleted == 0


@BOTH
def test_when_real_debrid_refuses_everything_the_request_stays(server, page, item, cloud_id):
    path_of(server, page).unlink()
    local_library.invalidate_cache()
    server.qb.names = {}
    server.arr.knows_it = False
    server.cloud.refuse = {cloud_id}

    server.post(f"{page}/completed/cleanup/execute", item_id=item)

    if page == "movies":
        request = _with_db(server.web, lambda db: movies_store.get_request(db, server.owner, HEAT))
        assert request["code"] != "copy_removed"
    else:
        assert _with_db(server.web, lambda db: count(db, "show_request_stops")) == 0


def test_one_title_that_fails_does_not_stop_the_others(server, monkeypatch):
    other = "tt0000002"

    def another(db):
        add_movie(db, server.owner, imdb_id=other, title="Made Up Film", year=2002, tmdb_id=2)
        db.execute(
            """INSERT INTO movie_history (user_id, imdb_id, tmdb_id, status, status_source,
                   created_at, updated_at) VALUES (?, ?, 2, 'completed', 'manual', ?, ?)""",
            (server.owner, other, NOW, NOW),
        )

    _with_db(server.web, another)
    second = put(server.lib, f"movies/Made Up Film (2002) {{imdb-{other}}}/Film.mkv")
    server.cloud.refuse = {"cloud-heat"}

    answer = server.web.post(
        "/plus/movies/completed/cleanup/execute",
        data={"csrf_token": _token(server), "item_id": [HEAT, other]},
        follow_redirects=False,
    )

    assert answer.status_code == 409 and "1 title was deleted." in answer.text
    assert not second.exists()


def _token(server) -> str:
    page = server.web.get("/plus/requests").text
    return page.split('name="csrf_token" value="', 1)[1].split('"', 1)[0]


@BOTH
def test_nothing_is_on_the_way_after_a_deletion(server, page, item, cloud_id):
    """The title went back to "On the way" and was looked for again."""

    def wanted(db):
        movies_store.update_request(
            db, server.owner, HEAT, now=NOW, state="requested", code="requested"
        )
        db.execute(
            "INSERT INTO for_you_requests (user_id, kind, title_id, title) VALUES (?, 'tv', 111, 'x')",
            (server.owner,),
        )

    _with_db(server.web, wanted)
    server.post(f"{page}/completed/cleanup/execute", item_id=item)

    code, shows = _with_db(
        server.web,
        lambda db: (
            movies_store.get_request(db, server.owner, HEAT)["code"],
            count(db, "for_you_requests"),
        ),
    )
    assert (code == "copy_removed") is (page == "movies")
    assert shows == (0 if page == "tv" else 1)


@pytest.mark.parametrize("domain,key", [("movie", HEAT), ("tv", "111")])
def test_a_title_from_its_receipt_is_on_the_way_again(home, domain, key):  # noqa: F811
    db = home.db
    kind = domain
    files = (
        local_library.local_movie_deletion(db, OWNER, HEAT)
        if kind == "movie"
        else local_library.local_tv_deletion(db, OWNER, 111)
    )[0]
    package_receipts.snapshot_before_delete(
        db,
        user_id=OWNER,
        domain=domain,
        canonical_id=key,
        title="Heat",
        year=1995,
        local_files=files,
    )
    for_you.end_request(db, OWNER, kind, HEAT if kind == "movie" else 111, now=NOW)
    receipt = db.execute("SELECT id FROM package_receipts").fetchone()[0]

    class Services(_Radarr):
        async def request_series(self, *_, **__):
            return {}

    asyncio.run(package_receipts.redownload_receipt(db, OWNER, receipt, arr_client=Services()))

    if kind == "movie":
        assert movies_store.get_request(db, OWNER, HEAT)["code"] == "requested"
    else:
        assert count(db, "for_you_requests") == 1 and count(db, "show_request_stops") == 0


# -- what Omakase added at Real-Debrid goes with the request -------------------------


@pytest.mark.parametrize(
    "state,found_there,goes",
    [("downloaded", 0, True), ("existing_copy", 0, False), ("downloaded", 1, False)],
)
def test_deleting_a_movie_request_deletes_what_omakase_added(
    home,  # noqa: F811
    monkeypatch,
    state,
    found_there,
    goes,
):
    from omakase.plus.secrets import store_secret

    db = home.db
    store_secret(db, OWNER, "realdebrid_api_key", "made-up")
    created = movies_store.get_request(db, OWNER, HEAT)["created_at"]
    row = {
        "user_id": OWNER,
        "imdb_id": HEAT,
        "request_created_at": created,
        "account_binding": account_binding("made-up"),
        "torrent_hash": HASH,
        "torrent_id": "rd-1",
        "state": state,
        "found_there": found_there,
        "created_at": NOW,
        "updated_at": NOW,
    }
    known = {c[1]: c for c in db.execute("PRAGMA table_info(movie_fallback_transfers)")}
    row = {name: value for name, value in row.items() if name in known}
    for name, column in known.items():
        if column[3] and column[4] is None and name not in row and not column[5]:
            row[name] = 0 if "INT" in column[2] else "x"
    db.execute(
        f"INSERT INTO movie_fallback_transfers ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
        tuple(row.values()),
    )
    db.commit()
    cloud = _Holder("rd-1")
    monkeypatch.setattr(for_you, "RealDebridClient", cloud)

    asyncio.run(for_you.delete_request(db, OWNER, "movie", HEAT, delete_files=True))

    assert cloud.deleted == (["rd-1"] if goes else [])


def test_deleting_an_anime_request_deletes_its_downloads(anime):  # noqa: F811
    asyncio.run(for_you.delete_request(anime.db, OWNER, "anime", "5", delete_files=True))

    assert not anime.episode.exists()
    assert anime.qb.deleted == [HASH.lower()] and anime.cloud.deleted == ["rd-1"]


def test_keeping_the_files_keeps_the_downloads(anime):  # noqa: F811
    asyncio.run(for_you.delete_request(anime.db, OWNER, "anime", "5", delete_files=False))

    assert anime.episode.exists() and not anime.qb.deleted and not anime.cloud.deleted


@pytest.mark.parametrize("why", ["shared", "adopted", "another account"])
def test_a_download_that_someone_else_needs_stays(anime, why):  # noqa: F811
    db = anime.db
    if why == "shared":
        db.execute("UPDATE media_assets SET shared_reference_count = 1")
    elif why == "adopted":
        db.execute("UPDATE media_assets SET ownership = 'external', provenance = 'adopted'")
    else:
        other = add_anime(db, OWNER, anilist_id=6, title="Another Season")
        _downloaded(db, other)
        media_sync._refresh_shared_references(db, HASH)
    db.commit()

    asyncio.run(for_you.delete_request(db, OWNER, "anime", "5", delete_files=True))

    assert not anime.qb.deleted


# -- anime: what an earlier version left behind --------------------------------------


def test_what_an_earlier_removal_left_can_be_deleted_from_the_page(
    web,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    (tmp_path / "shared-library" / "anime").mkdir(parents=True)
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(tmp_path / "shared-library"))
    owner, csrf = _sign_up(web, "owner@example.com")
    qb = _Holder(HASH.lower())
    monkeypatch.setattr(connections, "removal_provider", lambda *_: qb)

    def leftover(db):
        monitor = add_anime(db, owner)
        finish_watching(db, owner, monitor)
        asset = _downloaded(db, monitor)
        removal = db.execute(
            """INSERT INTO media_title_removals (user_id, monitor_id, anilist_id, season_number,
                   title, requested_at, status, curator_run_id, plex_removed_at, completed_at,
                   detail, scope)
               VALUES (?, ?, 5, 1, 'Made Up Show', ?, 'complete', 'cloud-only', ?, ?, '',
                       'plex_and_provider')""",
            (owner, monitor, NOW, NOW, NOW),
        ).lastrowid
        db.execute(
            """INSERT INTO media_title_removal_assets
                   (removal_id, asset_id, provider_kind, provider_asset_id, outcome)
               VALUES (?, ?, 'qbittorrent', ?, 'retained')""",
            (removal, asset, HASH.lower()),
        )
        return monitor

    monitor = _with_db(web, leftover)
    page = web.get(f"/plus/library/{monitor}/remove").text
    assert "Something is still there" in page and "1 download in qBittorrent" in page

    answer = web.post(
        f"/plus/library/{monitor}/remove",
        data={"csrf_token": csrf, "quick_delete": "1"},
        follow_redirects=False,
    )
    assert qb.deleted == [HASH.lower()], answer.headers["location"]
    assert "Something is still there" not in web.get(f"/plus/library/{monitor}/remove").text


def test_after_a_removal_the_page_still_counts_the_files_that_stayed(
    web,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    lib = tmp_path / "shared-library"
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib))
    owner, csrf = _sign_up(web, "owner@example.com")
    season = "anime/Made Up Show {anilist-5}/Season 01"
    put(lib, f"{season}/Made Up Show - 01.mkv")
    put(lib, f"{season}/Something Else.mkv")

    def seed(db):
        monitor = add_anime(db, owner)
        db.execute("UPDATE media_monitors SET expected_episodes = 2 WHERE id = ?", (monitor,))
        finish_watching(db, owner, monitor)
        return monitor

    monitor = _with_db(web, seed)
    page = f"/plus/library/{monitor}/remove"
    assert "1 more file stays on the server." in web.get(page).text

    web.post(page, data={"csrf_token": csrf, "quick_delete": "1"}, follow_redirects=False)

    assert [path.name for path in lib.rglob("*.mkv")] == ["Something Else.mkv"]
    assert "1 file stays on the server." in web.get(page).text


def _before(monkeypatch, name):
    """The database as it was before one migration."""
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    every = list(plus_db._migrations())
    with monkeypatch.context() as earlier:
        earlier.setattr(plus_db, "_migrations", lambda: [m for m in every if m[1] < name])
        plus_db.run_migrations(db)
    return db


def test_the_update_finds_copies_that_were_never_deleted(monkeypatch):
    db = _before(monkeypatch, "082")
    db.execute("INSERT INTO users (id, email, password_hash) VALUES (1, 'o@example.invalid', 'x')")
    monitor = add_anime(db, OWNER)
    qb = _downloaded(db, monitor)
    cloud = _downloaded(db, monitor, "realdebrid", number=11)
    removal = db.execute(
        """INSERT INTO media_title_removals (user_id, monitor_id, anilist_id, season_number, title,
               requested_at, status, curator_run_id, plex_removed_at, completed_at, detail, scope)
           VALUES (1, ?, 5, 1, 'x', ?, 'complete', 'cloud-only', ?, ?, '', 'plex_and_provider')""",
        (monitor, NOW, NOW, NOW),
    ).lastrowid
    for asset, kind in ((qb, "qbittorrent"), (cloud, "realdebrid")):
        db.execute(
            """INSERT INTO media_title_removal_assets
                   (removal_id, asset_id, provider_kind, provider_asset_id, outcome)
               VALUES (?, ?, ?, 'x', 'absent')""",
            (removal, asset, kind),
        )
    db.execute("UPDATE media_assets SET status = 'removed'")
    db.commit()

    plus_db.run_migrations(db)

    outcome = dict(
        tuple(row)
        for row in db.execute("SELECT provider_kind, outcome FROM media_title_removal_assets")
    )
    status = dict(tuple(row) for row in db.execute("SELECT id, status FROM media_assets"))
    assert outcome == {"qbittorrent": "retained", "realdebrid": "absent"}
    assert status == {qb: "quarantined", cloud: "removed"}
    assert not db.execute("PRAGMA foreign_key_check").fetchall()
    db.close()


# -- being asked after the last episode ----------------------------------------------


@pytest.mark.parametrize("who", ["owner", "someone else"])
def test_the_question_after_the_last_episode_covers_qbittorrent(house, who):  # noqa: F811
    db, lib = house
    user = OWNER if who == "owner" else 2
    monitor = add_anime(db, user)
    asset = _downloaded(db, monitor, user=user)
    db.execute(
        "UPDATE media_assets SET inventory_verified_at = ?, inventory_fingerprint = ? WHERE id = ?",
        (NOW, "f" * 64, asset),
    )
    finish_watching(db, user, monitor)

    kinds = {item["kind"] for item in notification_feed(db, user_id=user)["items"]}

    assert ("removal_reminder" in kinds) is (who == "owner")


def test_the_title_is_away_until_it_is_added_again(anime):  # noqa: F811
    db = anime.db
    finish_watching(db, OWNER, anime.monitor)
    title_removal.request_title_removal(
        db,
        user_id=OWNER,
        monitor_id=anime.monitor,
        confirmation="Made Up Show",
        requested_at=NOW,
    )
    asyncio.run(title_removal.process_provider_removals(db, completed_at=NOW))
    assert media_sync._monitor_withdrawn(db, anime.monitor)

    server_files.resume_anime(db, anime.monitor)
    db.commit()

    assert not media_sync._monitor_withdrawn(db, anime.monitor)
    kept = db.execute(
        "SELECT usable_coverage_json FROM media_assets WHERE status = 'removed'"
    ).fetchall()
    assert kept and all(row[0] == "[]" for row in kept)
