"""A file open in the Apple TV or iPhone app is never deleted.

Every session here is opened the way the apps open one, so the guard is checked
against what the players really write down, not against a row a test made up.
"""

from __future__ import annotations

import time

import pytest

from omakase.plus import for_you, local_library, server_files, title_removal
from tests.plus.test_local_playback_sessions import _seed_local_library
from tests.plus.test_native_tv_test import LIBRARY_API, browser
from tests.plus.test_native_tv_test import system as system  # noqa: F401
from tests.plus.test_provider_isolation import _pair_library_device
from tests.plus.test_provider_isolation import plex_tripwire as plex_tripwire  # noqa: F401
from tests.plus.test_server_file_deletion import NOW, delete, outcomes, sweep

OWNER, VIEWER = 1, 2
MOVIE = "tt0000001"
# What is played, how the owner asks to delete it, and what the record calls it.
CASES = {
    "episode": ("/plus/watch/11/5", ("anime", "100"), ("anime", 1)),
    "anime film": ("/plus/watch/12/0", ("anime", "200"), ("anime_movie", 2)),
    "movie": (f"/plus/watch/title/movie/{MOVIE}", ("movie", MOVIE), ("movie", MOVIE)),
    "tv episode": ("/plus/watch/title/tv/1/1/2", ("tv", "1"), ("tv", 1)),
}


@pytest.fixture
def playing(system, monkeypatch, tmp_path, plex_tripwire):  # noqa: F811
    """The second account, watching from its own lists through a paired Apple device."""
    app, db, sessions, _ = system
    monkeypatch.setenv("OMAKASE_NATIVE_TV_LIBRARY", "1")
    monkeypatch.setenv("OMAKASE_PRIVATE_CONNECTIONS", "1")
    _seed_local_library(tmp_path, db, monkeypatch)
    db.executescript(
        f"""INSERT INTO media_monitors(id,user_id,anilist_id,title,format,season_number,
                expected_episodes)
            VALUES(11,{VIEWER},100,'Fixture Anime','TV',1,12),
                  (12,{VIEWER},200,'Fixture Film','MOVIE',NULL,1);
            INSERT INTO movie_catalog(user_id,imdb_id,tmdb_id,title,year,identity_verified,
                updated_at) VALUES({VIEWER},'{MOVIE}',101,'Fixture Movie',2025,1,'fixture');
            INSERT INTO tv_catalog SELECT {VIEWER},tmdb_id,metadata_json,updated_at
                FROM tv_catalog WHERE user_id={OWNER};
            INSERT INTO tv_episodes(user_id,tmdb_id,season_number,episode_number,metadata_json,
                watched,watch_source,plex_present,updated_at)
            VALUES({VIEWER},1,1,2,'{{}}',0,'none',0,'fixture');"""
    )
    db.commit()
    viewer, csrf = browser(app, sessions[VIEWER])
    device = _pair_library_device(app, viewer, csrf)

    def open_session(case):
        watch_path = CASES[case][0]
        opened = device.post(
            LIBRARY_API + "/play", json={"watch_path": watch_path, "engine": "direct"}
        )
        assert opened.status_code == 200, opened.text
        return opened.json()

    return db, open_session


def files_of(db, domain, key):
    if domain == "movie":
        return local_library.local_movie_deletion(db, OWNER, key)[0]
    if domain == "tv":
        return local_library.local_tv_deletion(db, OWNER, key)[0]
    return local_library.local_anime_deletion(db, OWNER, key)[0]


@pytest.mark.parametrize("case", CASES)
def test_deleting_is_refused_while_the_app_plays_the_file(playing, case):
    db, open_session = playing
    _, (kind, title_id), recorded = CASES[case]
    paths = [f.path for f in files_of(db, *recorded)]
    open_session(case)

    with pytest.raises(for_you.DeletionRefused) as refused:
        delete(db, OWNER, kind, title_id)

    assert paths and all(path.exists() for path in paths)
    assert refused.value.code == "busy"


def test_removing_an_anime_from_the_list_is_refused_while_the_app_plays_it(playing):
    db, open_session = playing
    open_session("episode")

    with pytest.raises(title_removal.TitleRemovalError, match="watching"):
        title_removal.request_title_removal(
            db, user_id=OWNER, monitor_id=1, confirmation="Fixture Anime", requested_at=NOW
        )

    assert all(f.path.exists() for f in files_of(db, "anime", 1))


@pytest.mark.parametrize("by", ["retry", "scheduled cleanup"])
@pytest.mark.parametrize("case", CASES)
def test_a_pending_file_waits_until_the_app_is_done(playing, monkeypatch, case, by):
    """Also for a player that opens the file after the record was written."""
    db, open_session = playing
    domain, key = CASES[case][2]
    files = files_of(db, domain, key)
    server_files.record(db, user_id=OWNER, domain=domain, canonical_id=key, files=files)
    db.commit()
    open_session(case)
    monkeypatch.setattr(server_files, "_STILL_RUNNING_SECONDS", -60)

    def again():
        if by == "retry":
            server_files.finish(db, titles=[(domain, key)])
        else:
            sweep(db)

    again()
    assert files and all(f.path.exists() for f in files)
    assert set(outcomes(db)) == {"pending"}

    db.execute("UPDATE native_playback_holds SET last_seen = ?", (time.time() - 600,))
    db.commit()
    again()
    assert not any(f.path.exists() for f in files)
    assert set(outcomes(db)) == {"deleted"}
