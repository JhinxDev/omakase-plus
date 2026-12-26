"""Finished titles leave this server by themselves, for whoever switched that on."""

from __future__ import annotations

import asyncio
import json
import shutil
import time
from types import SimpleNamespace

import pytest

from omakase.plus import (
    completion_cleanup,
    connections,
    finished_titles,
    for_you,
    local_library,
    movies_store,
    realdebrid,
    server_files,
    title_removal,
    tv_provider_requests,
)
from omakase.plus.media_store import ensure_media_provider, record_sync_run, upsert_asset
from omakase.plus.movies import MovieConnections, MovieService
from omakase.plus.product_views import title_detail
from omakase.plus.radarr_sonarr import ArrError
from omakase.plus.tv_service import TVService
from tests.plus.test_server_file_deletion import (
    HEAT,
    OTHER,
    OWNER,
    _Arr,
    _clear_login_state,  # noqa: F401
    _Downloads,
    _sign_up,
    _web_client,  # noqa: F401
    _with_db,
    add_anime,
    add_movie,
    anime_file,
    count,
    house,  # noqa: F401
    put,
    use,
    watch,
    web,  # noqa: F401
)

DAY = completion_cleanup.SERVER_WAIT_SECONDS
FINISHED = "2026-12-03T12:00:00Z"
CLOCK = 1796299200.0  # the same moment
BEFORE, SINCE = "2026-12-01T12:00:00Z", "2026-12-03T18:00:00Z"
HASH = "A" * 40


def switch_on(db, *, server=True, cloud=False, after=0.0):
    completion_cleanup.set_server_cleanup_preference(
        db, user_id=OWNER, enabled=server, now=CLOCK + after
    )
    completion_cleanup.set_realdebrid_cleanup_preference(db, user_id=OWNER, enabled=cloud)
    db.commit()


def play_from(db, provider="local"):
    from omakase.plus.secrets import store_secret

    store_secret(db, OWNER, "preferred_playback_provider", provider)
    db.commit()


@pytest.fixture
def home(house, monkeypatch):  # noqa: F811
    """The owner's server with a movie and a show in the library, and every service answering."""
    db, lib = house
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "a" * 64)
    play_from(db)
    put(lib, f"movies/Heat (1995) {{imdb-{HEAT}}}/Heat.mkv")
    add_movie(db, OWNER)
    put(lib, "tv/Made Up Series {tmdb-111}/Season 01/Made Up Series S01E01.mkv")
    db.execute(
        "INSERT INTO tv_catalog (user_id, tmdb_id, metadata_json, updated_at) VALUES (?, 111, ?, ?)",
        (OWNER, json.dumps(SHOW), FINISHED),
    )
    db.execute(
        "INSERT INTO for_you_requests (user_id, kind, title_id, title) VALUES (?, 'tv', 111, ?)",
        (OWNER, SHOW["title"]),
    )
    db.commit()
    arr, qb = _Arr(), _Downloads({})
    use(monkeypatch, arr=arr, qb=qb)
    return SimpleNamespace(db=db, lib=lib, arr=arr, qb=qb)


SHOW = {
    "tmdb_id": 111,
    "imdb_id": "tt1110000",
    "title": "Made Up Series",
    "year": 2023,
    "status": "Returning Series",
    "seasons": [
        {"season_number": 1, "name": "Season 1", "episode_count": 2, "released": True},
    ],
}


def at(seconds: float):
    from datetime import UTC, datetime

    return lambda: datetime.fromtimestamp(CLOCK + seconds, UTC)


def finish(db, kind, *, status="completed", after=0.0):
    """Mark the movie or show the way its page does."""
    from omakase.plus.movie_history import MovieHistoryService

    off = MovieConnections(enabled=False)
    if kind == "movie":
        movies = MovieService(db, off)
        movies._clock = at(after)
        history = MovieHistoryService(movies)
        history._guard = lambda _: None
        asyncio.run(history.save(OWNER, imdb_id=HEAT, tmdb_id=949, status=status))
    else:
        shows = TVService(db, off)
        shows._clock = at(after)
        asyncio.run(shows.save_history(OWNER, 111, status=status))


def check(db, after: float) -> int:
    return asyncio.run(finished_titles.process(db, now=CLOCK + after))


def files(lib) -> int:
    return len(list(lib.rglob("*.mkv")))


def waiting(db) -> int:
    return count(db, "finished_title_removals")


KINDS = pytest.mark.parametrize("kind", ["movie", "tv"])


# -- the choice ----------------------------------------------------------------------


@KINDS
def test_nothing_leaves_unless_it_is_switched_on(home, kind):
    finish(home.db, kind)

    assert waiting(home.db) == 0
    assert check(home.db, 10 * DAY) == 0 and files(home.lib) == 2


def test_only_the_owner_can_switch_it_on(house):  # noqa: F811
    db, _ = house

    with pytest.raises(ValueError, match="server owner"):
        completion_cleanup.set_server_cleanup_preference(db, user_id=OTHER, enabled=True)
    db.execute("INSERT INTO completion_server_preferences VALUES (?, 1, ?)", (OTHER, FINISHED))

    assert not completion_cleanup.removes_from_server(db, user_id=OTHER)
    assert not completion_cleanup.removes_from_server(db, user_id=OWNER)


def test_the_settings_page_offers_and_saves_the_choice(web):  # noqa: F811
    owner, csrf = _sign_up(web, "owner@example.com")

    def save(choice, token=csrf):
        return web.post(
            "/plus/settings",
            data={
                "csrf_token": token,
                "settings_section": "tracking",
                "server_cleanup_present": "1",
                "remove_completed_from_server": choice,
            },
            follow_redirects=False,
        )

    def on(user):
        return _with_db(web, lambda db: completion_cleanup.removes_from_server(db, user_id=user))

    assert "Finished titles on this server" in web.get("/plus/settings/tracking").text
    assert not on(owner)
    assert save("1").status_code < 400 and on(owner)
    assert save("yes").status_code == 422 and on(owner)
    assert save("0").status_code < 400 and not on(owner)

    other, token = _sign_up(web, "other@example.com")
    assert "Finished titles on this server" not in web.get("/plus/settings/tracking").text
    assert save("1", token).status_code == 422 and not on(other)


# -- movies and shows ----------------------------------------------------------------


@KINDS
def test_a_finished_title_leaves_after_one_day(home, kind):
    switch_on(home.db)
    finish(home.db, kind)

    assert finished_titles.leaves_at(home.db, OWNER, kind, HEAT if kind == "movie" else 111) == (
        "2026-12-04T12:00:00Z"
    )
    assert check(home.db, DAY - 60) == 0 and files(home.lib) == 2 and home.arr.deleted == 0

    assert check(home.db, DAY) == 1

    assert files(home.lib) == 1 and home.arr.deleted == 1 and waiting(home.db) == 0
    folder = "movies" if kind == "movie" else "tv"
    assert not list((home.lib / folder).rglob("*.mkv"))
    receipt = home.db.execute("SELECT domain, status FROM package_receipts").fetchone()
    assert tuple(receipt) == (kind, "deleted")


@KINDS
def test_a_finished_title_leaves_qbittorrent_too(home, monkeypatch, kind):
    name = "Heat 1995 1080p" if kind == "movie" else "Made Up Series 2023 S01 1080p"
    home.qb.names = {"a": name, "b": "Another Film 2001 1080p"}
    switch_on(home.db)
    finish(home.db, kind)

    check(home.db, DAY)

    assert home.qb.removed == ["a" * 40]


@KINDS
def test_deleting_by_hand_settles_what_was_waiting(home, kind):
    """The page went on to say that the files are deleted tomorrow."""
    key = HEAT if kind == "movie" else 111
    switch_on(home.db)
    finish(home.db, kind)
    assert finished_titles.shown_date(home.db, OWNER, kind, key)

    asyncio.run(for_you.delete_from_server(home.db, OWNER, kind, key, title="Made Up", year=None))

    assert waiting(home.db) == 0
    assert finished_titles.shown_date(home.db, OWNER, kind, key) is None


@KINDS
def test_no_date_is_shown_for_a_title_without_files_here(home, kind):
    key = HEAT if kind == "movie" else 111
    switch_on(home.db)
    finish(home.db, kind)
    shutil.rmtree(home.lib)
    home.lib.mkdir()
    local_library.invalidate_cache()

    assert finished_titles.leaves_at(home.db, OWNER, kind, key)
    assert finished_titles.shown_date(home.db, OWNER, kind, key) is None


@KINDS
def test_keeping_the_files_calls_it_off(home, kind):
    switch_on(home.db)
    finish(home.db, kind)

    server_files.keep_files(home.db, HEAT if kind == "movie" else 111, kind)
    home.db.commit()

    assert check(home.db, 10 * DAY) == 0 and files(home.lib) == 2


@KINDS
@pytest.mark.parametrize("status", ["watching", "dropped"])
def test_a_title_that_is_no_longer_finished_stays(home, kind, status):
    switch_on(home.db)
    finish(home.db, kind)
    finish(home.db, kind, status=status, after=60)

    assert check(home.db, 10 * DAY) == 0 and files(home.lib) == 2 and waiting(home.db) == 0


@KINDS
def test_finishing_it_again_starts_the_day_again(home, kind):
    switch_on(home.db)
    finish(home.db, kind)
    finish(home.db, kind, status="watching", after=DAY / 4)
    finish(home.db, kind, after=DAY / 2)

    assert check(home.db, DAY + 60) == 0 and files(home.lib) == 2
    assert check(home.db, DAY * 1.5) == 1


@KINDS
def test_saving_a_finished_title_again_changes_nothing(home, kind):
    """A rating a week later is not a reason to delete a title that was finished before."""
    finish(home.db, kind)
    switch_on(home.db)
    finish(home.db, kind, after=60)

    assert waiting(home.db) == 0


@KINDS
def test_switching_it_off_keeps_what_was_waiting(home, kind):
    switch_on(home.db)
    finish(home.db, kind)
    switch_on(home.db, server=False)
    switch_on(home.db)  # and on again: only what is finished from now on

    assert check(home.db, 10 * DAY) == 0 and files(home.lib) == 2


@pytest.mark.parametrize("source", ["plex", "simkl"])
def test_an_imported_history_deletes_nothing(home, source):
    switch_on(home.db)
    home.db.execute(
        """INSERT INTO movie_history (user_id, imdb_id, tmdb_id, status, status_source,
               status_source_detail, created_at, updated_at)
           VALUES (?, ?, 949, 'completed', 'plex', ?, ?, ?)""",
        (OWNER, HEAT, source, FINISHED, FINISHED),
    )
    # Even when something noted it by mistake.
    home.db.execute(
        "INSERT INTO finished_title_removals VALUES (?, 'movie', ?, ?)", (OWNER, HEAT, FINISHED)
    )
    home.db.commit()

    assert check(home.db, 10 * DAY) == 0 and files(home.lib) == 2 and waiting(home.db) == 0


@KINDS
@pytest.mark.parametrize("viewer", [OWNER, OTHER], ids=["myself", "someone else"])
def test_a_title_that_is_playing_waits(home, monkeypatch, kind, viewer):
    path = next((home.lib / ("movies" if kind == "movie" else "tv")).rglob("*.mkv"))
    where = {} if kind == "movie" else {"season": 1, "episode": 1}
    switch_on(home.db)
    finish(home.db, kind)
    watch(home.db, viewer, kind, HEAT if kind == "movie" else 111, path, **where)

    assert check(home.db, DAY) == 0 and path.exists() and waiting(home.db) == 1

    home.db.execute("DELETE FROM native_playback_holds")
    home.db.commit()
    assert check(home.db, DAY + 600) == 1 and not path.exists()


@KINDS
def test_a_service_that_does_not_answer_is_asked_again(home, monkeypatch, kind):
    def silent():
        raise ArrError("no answer")

    switch_on(home.db)
    finish(home.db, kind)
    with monkeypatch.context() as down:
        use(down, arr=_Arr(silent), qb=home.qb)
        assert check(home.db, DAY) == 0
    assert files(home.lib) == 2 and waiting(home.db) == 1

    assert check(home.db, DAY + 600) == 1 and waiting(home.db) == 0


# -- the person or the situation changes while it runs ----------------------------------


def key_of(kind):
    return HEAT if kind == "movie" else 111


def unfinish(db, kind):
    table = "movie_history" if kind == "movie" else "tv_history"
    db.execute(f"UPDATE {table} SET status = 'watching' WHERE user_id = ?", (OWNER,))


CHANGES = {
    "kept": lambda db, kind: finished_titles.keep(db, OWNER, kind, key_of(kind)),
    "asked for again": lambda db, kind: server_files.keep_files(db, key_of(kind), kind),
    "watching again": unfinish,
    "switched off": lambda db, _: switch_on(db, server=False),
}


@KINDS
@pytest.mark.parametrize("change", CHANGES)
@pytest.mark.parametrize("answers", [True, False], ids=["answers", "silent"])
def test_a_change_while_a_service_is_asked_counts(home, monkeypatch, kind, change, answers):
    db = home.db
    switch_on(db)
    finish(db, kind)

    def meanwhile():
        CHANGES[change](db, kind)
        db.commit()
        if not answers:
            raise ArrError("down")

    use(monkeypatch, arr=(arr := _Arr()), qb=_Downloads({}, on_list=meanwhile))
    if not answers:
        use(monkeypatch, arr=_Arr(meanwhile), qb=_Downloads({}))
    check(db, DAY)
    use(monkeypatch, arr=(later := _Arr()), qb=_Downloads({}))
    for days in (1.1, 3):
        check(db, days * DAY)
    monkeypatch.setattr(server_files, "_STILL_RUNNING_SECONDS", -5)
    server_files.finish(db)

    assert files(home.lib) == 2 and arr.deleted == later.deleted == 0
    assert waiting(db) == 0


@KINDS
@pytest.mark.parametrize("change", CHANGES)
def test_a_restart_in_the_middle_starts_over(home, monkeypatch, kind, change):
    db = home.db
    switch_on(db)
    finish(db, kind)

    def die():
        raise KeyboardInterrupt

    use(monkeypatch, arr=_Arr(die), qb=_Downloads({}))
    with pytest.raises(KeyboardInterrupt):
        check(db, DAY)
    db.rollback()
    assert finished_titles.shown_date(db, OWNER, kind, key_of(kind))  # the page can still keep it
    CHANGES[change](db, kind)
    db.commit()
    use(monkeypatch, arr=_Arr(), qb=_Downloads({}))
    monkeypatch.setattr(server_files, "_STILL_RUNNING_SECONDS", -5)
    server_files.finish(db)
    check(db, 2 * DAY)

    assert files(home.lib) == 2


@KINDS
def test_after_a_restart_the_removal_is_still_done(home, monkeypatch, kind):
    db = home.db
    switch_on(db)
    finish(db, kind)

    def die():
        raise KeyboardInterrupt

    use(monkeypatch, arr=_Arr(die), qb=_Downloads({}))
    with pytest.raises(KeyboardInterrupt):
        check(db, DAY)
    db.rollback()
    use(monkeypatch, arr=_Arr(), qb=_Downloads({}))
    assert check(db, DAY + 300) == 1

    assert files(home.lib) == 1 and waiting(db) == 0
    assert db.execute("SELECT status FROM package_receipts").fetchone()[0] == "deleted"


@KINDS
def test_a_file_that_could_not_be_deleted_waits_another_day(home, monkeypatch, kind):
    db = home.db
    switch_on(db)
    finish(db, kind)
    with monkeypatch.context() as locked:
        locked.setattr(local_library, "delete_local_title_files", lambda _: (0, ["in use"]))
        assert check(db, DAY) == 0

    assert finished_titles.shown_date(db, OWNER, kind, key_of(kind)) == "2026-12-05T12:00:00Z"
    monkeypatch.setattr(server_files, "_STILL_RUNNING_SECONDS", -5)
    server_files.finish(db)
    assert check(db, DAY + 600) == 0 and files(home.lib) == 2  # not before that date
    assert check(db, 2 * DAY) == 1 and waiting(db) == 0


@KINDS
def test_only_the_service_that_is_silent_holds_up_its_titles(home, monkeypatch, kind):
    db = home.db
    switch_on(db)
    finish(db, kind)
    finish(db, "tv" if kind == "movie" else "movie", after=60)

    def down():
        raise ArrError("down")

    silent = "radarr_client_for_user" if kind == "movie" else "sonarr_client_for_user"
    monkeypatch.setattr(connections, silent, lambda *_: _Arr(down))
    check(db, DAY + 60)

    assert files(home.lib) == 1 and waiting(db) == 1


# -- other accounts --------------------------------------------------------------------


def _other_requested(db, kind, when=BEFORE):
    if kind == "movie":
        add_movie(db, OTHER)
        db.execute("UPDATE movie_requests SET created_at = ? WHERE user_id = ?", (when, OTHER))
    else:
        db.execute(
            """INSERT INTO for_you_requests (user_id, kind, title_id, title, created_at)
               VALUES (?, 'tv', 111, 'x', ?)""",
            (OTHER, when),
        )


def _other_saved(db, kind, when=BEFORE):
    if kind == "movie":  # in the catalog, without a request
        add_movie(db, OTHER)
        db.execute("DELETE FROM movie_requests WHERE user_id = ?", (OTHER,))
    db.execute(
        """INSERT INTO media_watchlist (user_id, kind, canonical_id, title, added_at)
           VALUES (?, ?, ?, 'x', datetime(?))""",
        (OTHER, kind, str(key_of(kind)), when),
    )


def _other_plays(db, kind, *, part, at=SINCE):
    """The other account's player saved this part of the title as its place."""
    from omakase.plus.web_playback_catalog import personal_scope

    number = 0 if kind == "movie" else 1
    db.execute(
        """INSERT INTO web_playback_resumes (target_key, user_id, library_id, domain, canonical_id,
               season_number, episode_number, media_version, duration_seconds, position_seconds,
               updated_at) VALUES ('k', ?, ?, ?, ?, ?, ?, ?, 6000, ?, strftime('%s', ?) + 0.5)""",
        (OTHER, personal_scope(db, OTHER).library_id, kind, str(key_of(kind)), number, number,
         "a" * 64, part * 6000, at),
    )  # fmt: skip


def _other_history(db, kind, status):
    if kind == "movie":
        if not db.execute("SELECT 1 FROM movie_catalog WHERE user_id = ?", (OTHER,)).fetchone():
            add_movie(db, OTHER)
            db.execute("DELETE FROM movie_requests WHERE user_id = ?", (OTHER,))
        db.execute(
            """INSERT INTO movie_history (user_id, imdb_id, tmdb_id, status, created_at, updated_at)
               VALUES (?, ?, 949, ?, ?, ?)""",
            (OTHER, HEAT, status, FINISHED, FINISHED),
        )
    else:
        db.execute(
            "INSERT OR IGNORE INTO tv_catalog VALUES (?, 111, ?, ?)",
            (OTHER, json.dumps(SHOW), FINISHED),
        )
        db.execute(
            "INSERT INTO tv_history (user_id, tmdb_id, status, updated_at) VALUES (?, 111, ?, ?)",
            (OTHER, status, FINISHED),
        )


@KINDS
@pytest.mark.parametrize("why", ["requested", "saved", "started"])
@pytest.mark.parametrize("status", ["completed", "dropped"])
def test_a_title_another_account_wants_waits_until_it_is_done(home, kind, why, status):
    db = home.db
    if why == "requested":
        _other_requested(db, kind)
    elif why == "saved":
        _other_saved(db, kind)
    else:
        _other_history(db, kind, "watching")
    db.commit()
    switch_on(db)
    finish(db, kind)
    assert finished_titles.shown_date(db, OWNER, kind, key_of(kind)) is None  # no false promise
    check(db, DAY)
    assert files(home.lib) == 2

    if why == "started":
        table = "movie_history" if kind == "movie" else "tv_history"
        db.execute(f"UPDATE {table} SET status = ? WHERE user_id = ?", (status, OTHER))
    else:
        _other_history(db, kind, status)
    db.commit()
    assert finished_titles.shown_date(db, OWNER, kind, key_of(kind)) == "2026-12-05T12:00:00Z"
    check(db, DAY + 3600)
    assert files(home.lib) == 2  # its page shows a date first
    check(db, 2 * DAY)
    assert files(home.lib) == 1


@KINDS
def test_the_day_begins_when_the_other_account_is_done(home, kind):
    db = home.db
    _other_history(db, kind, "watching")
    db.commit()
    switch_on(db)
    finish(db, kind)
    check(db, DAY - 300)

    db.execute(
        f"UPDATE {'movie' if kind == 'movie' else 'tv'}_history SET status = 'completed' "
        "WHERE user_id = ?",
        (OTHER,),
    )
    db.commit()

    assert finished_titles.shown_date(db, OWNER, kind, key_of(kind)) == "2026-12-05T11:55:00Z"
    assert check(db, DAY) == 0 and files(home.lib) == 2


@KINDS
@pytest.mark.parametrize("how", ["requested", "saved", "started", "played to the end"])
def test_another_account_can_want_a_title_it_had_finished(home, kind, how):
    db = home.db
    if how == "requested":
        _other_requested(db, kind, SINCE)
    elif how == "saved":
        _other_saved(db, kind, SINCE)
    _other_history(db, kind, "completed")
    if how == "started":
        _other_plays(db, kind, part=0.5)
    elif how == "played to the end":  # it counts as finished a little before the end
        _other_plays(db, kind, part=0.97)
    db.commit()
    switch_on(db)
    finish(db, kind)

    gone = how == "played to the end"
    assert check(db, DAY) == int(gone) and files(home.lib) == 2 - gone


def test_a_deleted_movie_that_is_asked_for_again_is_a_new_request(home):
    db = home.db
    _other_requested(db, "movie")
    _other_history(db, "movie", "completed")
    db.execute(  # Real-Debrid had refused to delete it
        """INSERT INTO movie_fallback_transfers (user_id, imdb_id, request_created_at,
               account_binding, torrent_hash, torrent_id, state)
           VALUES (?, ?, ?, ?, ?, 't1', 'submitted')""",
        (OTHER, HEAT, BEFORE, "c" * 64, HASH),
    )
    for_you.fetch_no_more(db, OTHER, "movie", HEAT, now=FINISHED)
    assert not server_files.wanted_by_another(db, OWNER, "movie", HEAT)

    movies_store.ensure_request(db, OTHER, HEAT, now=SINCE, edition=None)
    movies_store.update_request(db, OTHER, HEAT, now=SINCE, code="requested")

    assert server_files.wanted_by_another(db, OWNER, "movie", HEAT)
    stamps = "SELECT request_created_at FROM movie_fallback_transfers"
    assert [row[0] for row in db.execute(stamps)] == [SINCE]


@KINDS
def test_a_title_that_always_fails_does_not_hold_up_the_others(home, monkeypatch, kind):
    db = home.db
    if kind == "movie":
        add_movie(db, OWNER, imdb_id="tt0000002", title="Made Up Film", year=2002, tmdb_id=2)
        second = put(home.lib, "movies/Made Up Film (2002) {imdb-tt0000002}/Film.mkv")
        db.execute(
            """INSERT INTO movie_history (user_id, imdb_id, tmdb_id, status, status_source,
                   created_at, updated_at) VALUES (?, 'tt0000002', 2, 'completed', 'manual', ?, ?)""",
            (OWNER, FINISHED, FINISHED),
        )
    else:
        second = put(home.lib, "tv/Second Series {tmdb-222}/Season 01/Second Series S01E01.mkv")
        show = {**SHOW, "tmdb_id": 222, "title": "Second Series"}
        db.execute(
            "INSERT INTO tv_catalog VALUES (?, 222, ?, ?)", (OWNER, json.dumps(show), BEFORE)
        )
        db.execute(
            """INSERT INTO tv_history (user_id, tmdb_id, status, status_source, updated_at)
               VALUES (?, 222, 'completed', 'manual', ?)""",
            (OWNER, FINISHED),
        )
    switch_on(db)
    finish(db, kind)
    other = "tt0000002" if kind == "movie" else 222
    finished_titles.note(db, user_id=OWNER, kind=kind, canonical_id=other, finished_at=SINCE)
    db.commit()

    class Failing(_Arr):
        async def delete_movie_by_imdb(self, key, **_):
            if key == key_of(kind):
                raise ArrError("500 for this one")
            return True

        delete_series_by_tmdb = delete_movie_by_imdb

    use(monkeypatch, arr=Failing(), qb=_Downloads({}))
    check(db, 2 * DAY)
    check(db, 2 * DAY + 300)

    assert not second.exists() and waiting(db) == 1


@KINDS
def test_a_run_that_stops_leaves_a_deletion_by_hand_alone(home, monkeypatch, kind):
    db = home.db
    switch_on(db)
    finish(db, kind)
    with monkeypatch.context() as locked:
        locked.setattr(local_library, "delete_local_title_files", lambda _: (0, ["in use"]))
        asyncio.run(for_you.delete_from_server(db, OWNER, kind, key_of(kind), title="x", year=None))

    def down():
        raise ArrError("down")

    use(monkeypatch, arr=_Arr(down), qb=_Downloads({}))
    check(db, DAY)

    rows = db.execute("SELECT outcome, automatic FROM server_file_removals").fetchall()
    assert [tuple(row) for row in rows] == [("failed", 0)]


@pytest.mark.parametrize("by_hand", [False, True])
def test_a_show_asked_for_while_sonarr_deletes_it_is_fetched_again(home, monkeypatch, by_hand):
    db = home.db
    switch_on(db)
    finish(db, "tv")

    def meanwhile():
        server_files.keep_files(db, 111, "tv")
        db.commit()
        next((home.lib / "tv").rglob("*.mkv")).unlink()

    use(monkeypatch, arr=_Arr(meanwhile), qb=_Downloads({}))
    if by_hand:
        with pytest.raises(for_you.DeletionRefused, match="while it was being deleted"):
            asyncio.run(for_you.delete_request(db, OWNER, "tv", 111))
    else:
        check(db, DAY)

    assert count(db, "for_you_requests") == 1 and count(db, "show_request_stops") == 0


def test_a_show_that_sonarr_deleted_without_saying_so_stays_away(home, monkeypatch):
    db = home.db
    switch_on(db)
    finish(db, "tv")

    def late():
        next((home.lib / "tv").rglob("*.mkv")).unlink()
        local_library.invalidate_cache()
        raise ArrError("timeout")

    use(monkeypatch, arr=_Arr(late), qb=_Downloads({}))
    check(db, DAY)
    assert count(db, "show_request_stops") == 0  # nobody knows yet
    check(db, DAY + 300)

    assert count(db, "show_request_stops") == 1 and waiting(db) == 0
    assert db.execute("SELECT status FROM package_receipts").fetchone()[0] == "deleted"


@KINDS
@pytest.mark.parametrize("why", ["disk away", "disk empty", "two alike", "finished again"])
def test_files_that_cannot_be_seen_are_not_deleted_files(home, monkeypatch, kind, why):
    db = home.db
    switch_on(db)
    finish(db, kind)

    def down():
        raise ArrError("down")

    use(monkeypatch, arr=_Arr(down), qb=_Downloads({}))
    check(db, DAY)  # its files are still there, and it is asked again later
    folder = home.lib / ("movies" if kind == "movie" else "tv")
    if why == "disk away":
        home.lib.rename(home.lib.with_name("away"))
    elif why == "disk empty":
        folder.rename(home.lib.with_name("away"))
        folder.mkdir()
    elif why == "two alike":
        monkeypatch.setattr(finished_titles, "_found", lambda *_: ([], ["Heat.mkv"]))
    else:
        finished_titles.keep(db, OWNER, kind, key_of(kind))
        shutil.rmtree(next(folder.iterdir()))
        finish(db, kind, status="watching", after=60)
        finish(db, kind, after=120)
    local_library.invalidate_cache()
    check(db, 3 * DAY)

    assert count(db, "show_request_stops") == 0
    if kind == "movie":
        assert movies_store.get_request(db, OWNER, HEAT)["code"] != "copy_removed"


def test_a_title_of_another_account_is_left_alone(home):
    """The switch belongs to the owner. What someone else finished stays."""
    switch_on(home.db)
    home.db.execute(
        "INSERT INTO finished_title_removals VALUES (?, 'movie', ?, ?)", (OTHER, HEAT, FINISHED)
    )
    home.db.commit()

    assert check(home.db, 10 * DAY) == 0 and files(home.lib) == 2 and waiting(home.db) == 0


# -- nothing comes back by itself ----------------------------------------------------


def _sonarr(monkeypatch) -> list[int]:
    asked: list[int] = []

    class Sonarr(_Arr):
        async def request_series(self, tmdb_id, *, search=True):
            asked.append(tmdb_id)
            return {"id": 1, "tmdbId": tmdb_id}

    monkeypatch.setattr(connections, "sonarr_client_for_user", lambda *_: Sonarr())

    async def same_show(self, tmdb_id):
        return dict(SHOW)

    async def no_season(self, *_):
        return None

    monkeypatch.setattr(TVService, "_metadata_tv", same_show)
    monkeypatch.setattr(TVService, "season", no_season)
    return asked


def _look_for_shows(db):
    db.execute("UPDATE tv_provider_requests SET attempted_at = NULL")
    db.execute("UPDATE tv_catalog SET updated_at = '2026-01-01T00:00:00Z'")
    db.commit()
    asyncio.run(tv_provider_requests.refresh_pending(db, heartbeat=lambda: None))


@pytest.mark.parametrize("how", ["finished", "request deleted", "request deleted, files kept"])
def test_a_show_that_was_deleted_is_not_fetched_again(home, monkeypatch, how):
    """Sonarr was asked for it again within minutes, and all of it came back."""
    asked = _sonarr(monkeypatch)
    switch_on(home.db)
    finish(home.db, "tv")
    _look_for_shows(home.db)
    assert asked == [111]  # wanted, and an episode is missing
    asked.clear()

    if how == "finished":
        assert check(home.db, DAY) == 1
    else:
        asyncio.run(
            for_you.delete_request(home.db, OWNER, "tv", "111", delete_files="kept" not in how)
        )
    for _ in range(2):
        _look_for_shows(home.db)
    assert asked == []
    assert count(home.db, "for_you_requests") == count(home.db, "tv_provider_requests") == 0

    asyncio.run(for_you.submit_request(home.db, OWNER, "tv", "111"))
    assert asked and count(home.db, "show_request_stops") == 0


@KINDS
def test_asking_for_a_listed_title_again_keeps_it(home, kind):
    switch_on(home.db)
    finish(home.db, kind)

    asyncio.run(for_you.submit_request(home.db, OWNER, kind, str(key_of(kind))))
    check(home.db, DAY)

    assert files(home.lib) == 2


def test_a_show_that_was_only_rated_is_never_fetched(home, monkeypatch):
    asked = _sonarr(monkeypatch)
    home.db.execute("DELETE FROM for_you_requests")
    home.db.commit()
    next((home.lib / "tv").rglob("*.mkv")).unlink()
    local_library.invalidate_cache()
    finish(home.db, "tv", status="watching")

    _look_for_shows(home.db)

    assert asked == []


def test_a_show_on_this_server_still_gets_its_new_episodes(home, monkeypatch):
    asked = _sonarr(monkeypatch)
    home.db.execute("DELETE FROM for_you_requests")
    home.db.commit()
    finish(home.db, "tv", status="watching")

    _look_for_shows(home.db)

    assert asked == [111]


def test_a_movie_that_left_is_not_on_the_way_any_more(home, monkeypatch):
    movies_store.update_request(
        home.db, OWNER, HEAT, now=FINISHED, state="requested", code="requested"
    )
    switch_on(home.db)
    finish(home.db, "movie")

    check(home.db, DAY)

    assert movies_store.get_request(home.db, OWNER, HEAT)["code"] == "copy_removed"
    status = for_you.request_status(home.db, OWNER, "movie", HEAT)
    assert status is None or status["category"] == "history"


# -- anime ---------------------------------------------------------------------------


def _downloaded(db, monitor, kind="qbittorrent", number=0, user=OWNER):
    provider = ensure_media_provider(
        db, user_id=user, kind=kind, label=kind, capabilities={"deletion": True}, config={}
    )
    digest = f"{number:x}" * 40 if number else HASH
    run = record_sync_run(db, monitor_id=monitor, outcome="downloaded", detail="made up")
    return upsert_asset(
        db,
        monitor_id=monitor,
        torrent_hash=digest,
        source_title="Made Up Show 01",
        provider_id=provider,
        provider_asset_id=digest.lower() if kind == "qbittorrent" else "rd-1",
        ownership="monitor_owned",
        provenance="omakase_created",
        created_by_run_id=run,
        status="downloaded",
        downloaded_once=True,
        planned_coverage=(1,),
        usable_coverage=(1,),
    )


class _Holder:
    """qBittorrent or Real-Debrid with the anime's download in it."""

    def __init__(self, external_id, digest=HASH):
        self.there = {external_id: digest}
        self.deleted: list[str] = []

    def __call__(self, _token):
        return self

    async def get_item(self, external_id, **_):
        digest = self.there.get(external_id)
        return digest and SimpleNamespace(
            id=external_id, external_id=external_id, torrent_hash=digest, content_hash=digest
        )

    async def delete_item(self, external_id, **_):
        self.deleted.append(external_id)
        return bool(self.there.pop(external_id, None))

    get_torrent, delete_torrent = get_item, delete_item

    async def close(self):
        return None


@pytest.fixture
def anime(house, monkeypatch):  # noqa: F811
    """A finished anime with a file here, a copy in qBittorrent and one at Real-Debrid."""
    from omakase.plus.secrets import store_secret

    db, lib = house
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "a" * 64)
    play_from(db)
    store_secret(db, OWNER, "realdebrid_api_key", "made-up")
    episode = anime_file(lib)
    monitor = add_anime(db, OWNER)
    db.execute("UPDATE media_monitors SET keep_completed_in_plex = 0")
    _downloaded(db, monitor)
    _downloaded(db, monitor, "realdebrid", number=11)
    db.commit()
    qb, cloud = _Holder(HASH.lower()), _Holder("rd-1", "B" * 40)
    monkeypatch.setattr(
        connections,
        "removal_provider",
        lambda _db, _user, kind: {"qbittorrent": qb, "realdebrid": cloud}[kind],
    )
    monkeypatch.setattr(realdebrid, "RealDebridClient", cloud)
    return SimpleNamespace(db=db, episode=episode, monitor=monitor, qb=qb, cloud=cloud)


def finish_anime(home, *, source="manual"):
    db = home.db
    db.execute(
        """INSERT INTO watch_entries (user_id, monitor_id, anilist_id, season_number, status,
               progress_episodes, episode_total, completed_at, last_source)
           VALUES (?, ?, 5, 1, 'completed', 1, 1, ?, ?)
           ON CONFLICT DO UPDATE SET status = 'completed'""",
        (OWNER, home.monitor, FINISHED, source),
    )
    result = completion_cleanup.queue_completion_cleanup(
        db, user_id=OWNER, monitor_id=home.monitor, requested_at=FINISHED, now=CLOCK
    )
    db.commit()
    return result


def check_anime(home, after: float) -> None:
    completion_cleanup.process_deferred_completion_cleanup(home.db, now=CLOCK + after)
    home.db.commit()
    asyncio.run(title_removal.process_provider_removals(home.db, completed_at=FINISHED))


def left(home) -> tuple[bool, bool, bool]:
    return home.episode.exists(), not home.qb.deleted, not home.cloud.deleted


@pytest.mark.parametrize(
    "server,cloud,stays",
    [
        (False, False, (True, True, True)),
        (True, False, (False, False, True)),
        (False, True, (True, True, False)),
        (True, True, (False, False, False)),
    ],
    ids=["neither", "this server", "Real-Debrid", "both"],
)
def test_each_switch_covers_its_own_copies(anime, server, cloud, stays):
    switch_on(anime.db, server=server, cloud=cloud)
    finish_anime(anime)

    check_anime(anime, DAY)

    assert left(anime) == stays


def test_a_finished_anime_waits_one_day(anime):
    switch_on(anime.db)

    assert finish_anime(anime)["status"] == "deferred"
    check_anime(anime, DAY - 60)
    assert left(anime) == (True, True, True)
    title = title_detail(anime.db, user_id=OWNER, monitor_id=anime.monitor)
    assert title["files_leave_at"] == "2026-12-04T12:00:00Z"

    check_anime(anime, DAY)
    assert left(anime) == (False, False, True)


@pytest.mark.parametrize("why", ["kept", "watching again", "switched off", "imported"])
def test_a_finished_anime_that_stays(anime, why):
    switch_on(anime.db)
    finish_anime(anime, source="plex" if why == "imported" else "manual")
    if why == "kept":
        server_files.keep_anime(anime.db, anime.monitor)
    elif why == "watching again":
        anime.db.execute("UPDATE watch_entries SET status = 'watching', completed_at = NULL")
    elif why == "switched off":
        switch_on(anime.db, server=False)
    anime.db.commit()

    for days in (1, 2, 10):
        check_anime(anime, days * DAY)

    assert left(anime) == (True, True, True)


@pytest.mark.parametrize("change", ["off", "off and on", "wanted"])
def test_the_choice_is_checked_again_right_before_the_deletion(anime, change):
    switch_on(anime.db)
    finish_anime(anime)
    completion_cleanup.process_deferred_completion_cleanup(anime.db, now=CLOCK + DAY)
    assert count(anime.db, "completion_server_removals") == 1
    if change == "wanted":  # between the request and the deletion
        add_anime(anime.db, OTHER, anilist_id=5)
    else:
        switch_on(anime.db, server=False)
        if change == "off and on":
            switch_on(anime.db, after=time.time() - CLOCK)

    asyncio.run(title_removal.process_provider_removals(anime.db, completed_at=FINISHED))

    assert not anime.qb.deleted and anime.episode.exists()


@pytest.mark.parametrize("cloud", [False, True])
def test_switching_it_off_and_on_again_keeps_what_was_finished_before(anime, cloud):
    switch_on(anime.db, cloud=cloud)
    finish_anime(anime)
    switch_on(anime.db, server=False, cloud=cloud, after=60)
    switch_on(anime.db, cloud=cloud, after=120)
    switch_on(anime.db, cloud=cloud, after=2 * DAY)  # saved again: still switched on since then
    assert title_detail(anime.db, user_id=OWNER, monitor_id=anime.monitor)["files_leave_at"] is None

    check_anime(anime, 60)  # Real-Debrid does not wait a day
    assert left(anime) == (True, True, not cloud)
    check_anime(anime, 3 * DAY)
    assert left(anime) == (True, True, not cloud)


@pytest.mark.parametrize("finished_after", [False, True])
def test_trying_an_old_cleanup_again_respects_the_day_it_was_switched_on(anime, finished_after):
    db = anime.db
    if finished_after:
        switch_on(db, cloud=True, after=-60)
    finish_anime(anime)
    if not finished_after:
        switch_on(db, cloud=True, after=60)
    db.execute("DELETE FROM deferred_completion_cleanup")
    db.execute(
        "INSERT INTO completion_plex_cleanup_blocks VALUES (?, ?, ?, 'did not answer')",
        (anime.monitor, OWNER, FINISHED),
    )
    completion_cleanup.retry_completion_cleanup(
        db, user_id=OWNER, monitor_id=anime.monitor, requested_at="2026-12-20T00:00:00Z"
    )
    db.commit()
    asyncio.run(title_removal.process_provider_removals(db, completed_at="2026-12-20T00:01:00Z"))

    here = not finished_after
    assert left(anime) == (here, here, False)


@pytest.mark.parametrize("cloud", [False, True])
def test_an_anime_another_account_wants_waits_until_it_is_done(anime, cloud):
    db = anime.db
    monitor = add_anime(db, OTHER, anilist_id=5)
    db.execute("UPDATE for_you_requests SET created_at = ?", (BEFORE,))
    db.commit()
    switch_on(db, cloud=cloud)
    finish_anime(anime)

    def date():
        return title_detail(db, user_id=OWNER, monitor_id=anime.monitor)["files_leave_at"]

    assert date() is None
    check_anime(anime, DAY)
    assert left(anime) == (True, True, True)

    db.execute(
        """INSERT INTO watch_entries
               (user_id, monitor_id, anilist_id, season_number, status, completed_at)
           VALUES (?, ?, 5, 1, 'completed', ?)""",
        (OTHER, monitor, FINISHED),
    )
    db.commit()
    assert date() == "2026-12-05T12:00:00Z"
    check_anime(anime, DAY + 3600)
    assert left(anime) == (True, True, True)
    check_anime(anime, 2 * DAY)
    assert left(anime) == (False, False, not cloud)


def _other_finished(db, monitor):
    db.execute(
        """INSERT INTO watch_entries
               (user_id, monitor_id, anilist_id, season_number, status, completed_at)
           VALUES (?, ?, 5, 1, 'completed', ?)""",
        (OTHER, monitor, FINISHED),
    )
    db.commit()


def test_the_day_of_an_anime_begins_when_the_other_account_is_done(anime):
    db = anime.db
    monitor = add_anime(db, OTHER, anilist_id=5)
    db.execute("UPDATE for_you_requests SET created_at = ?", (BEFORE,))
    switch_on(db)
    finish_anime(anime)
    check_anime(anime, DAY - 300)
    _other_finished(db, monitor)

    title = title_detail(db, user_id=OWNER, monitor_id=anime.monitor)
    assert title["files_leave_at"] == "2026-12-05T11:55:00Z"
    check_anime(anime, DAY)
    assert left(anime) == (True, True, True)


def test_another_account_can_ask_for_an_anime_it_had_finished(anime):
    db = anime.db
    monitor = add_anime(db, OTHER, anilist_id=5)
    _other_finished(db, monitor)
    db.execute("UPDATE for_you_requests SET created_at = ? WHERE user_id = ?", (SINCE, OTHER))
    switch_on(db)
    finish_anime(anime)

    check_anime(anime, DAY)

    assert left(anime) == (True, True, True)


def test_a_download_with_other_contents_is_not_deleted_by_itself(anime):
    anime.qb.there = {HASH.lower(): "C" * 40}
    switch_on(anime.db)
    finish_anime(anime)

    check_anime(anime, DAY)

    assert not anime.qb.deleted
    outcome = anime.db.execute(
        "SELECT outcome FROM media_title_removal_assets WHERE provider_kind = 'qbittorrent'"
    ).fetchone()[0]
    assert outcome == "retained"


def test_titles_that_wait_do_not_hold_up_the_others(anime):
    """Only twenty are looked at in one go, and the oldest come first."""
    switch_on(anime.db)
    for number in range(30):
        monitor = add_anime(anime.db, OTHER, anilist_id=100 + number, title=f"Title {number}")
        anime.db.execute(
            "INSERT INTO deferred_completion_cleanup VALUES (?, ?, ?)",
            (monitor, OTHER, "2026-12-01T00:00:00Z"),
        )
    anime.db.execute(
        "INSERT INTO completion_server_preferences VALUES (?, 1, ?)", (OTHER, FINISHED)
    )
    finish_anime(anime)

    for _ in range(3):
        check_anime(anime, DAY)

    assert left(anime) == (False, False, True)


def test_the_page_of_a_finished_anime_can_keep_its_files(web, tmp_path, monkeypatch):  # noqa: F811
    lib = tmp_path / "shared-library"
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(lib))
    episode = anime_file(lib)
    owner, csrf = _sign_up(web, "owner@example.com")

    def seed(db):
        completion_cleanup.set_server_cleanup_preference(db, user_id=owner, enabled=True)
        monitor = add_anime(db, owner)
        db.execute("UPDATE media_monitors SET keep_completed_in_plex = 0")
        db.execute(
            """INSERT INTO watch_entries (user_id, monitor_id, anilist_id, season_number, status,
                   progress_episodes, episode_total, completed_at, last_source)
               VALUES (?, ?, 5, 1, 'completed', 1, 1, ?, 'manual')""",
            (owner, monitor, FINISHED),
        )
        completion_cleanup.queue_completion_cleanup(
            db,
            user_id=owner,
            monitor_id=monitor,
            requested_at=completion_cleanup.stamp(time.time()),
        )
        return monitor

    monitor = _with_db(web, seed)
    action = f'action="/plus/library/{monitor}/keep-files"'
    assert action in web.get(f"/plus/library/{monitor}").text

    answer = web.post(f"/plus/library/{monitor}/keep-files", data={"csrf_token": csrf})

    assert answer.status_code == 200 and action not in answer.text
    assert _with_db(web, lambda db: count(db, "deferred_completion_cleanup")) == 0
    assert episode.exists()
