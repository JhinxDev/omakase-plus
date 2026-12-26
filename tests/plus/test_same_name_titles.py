"""Titles that share a name must never be handed each other's files."""

from __future__ import annotations

import asyncio
import sqlite3

import pytest

from omakase.plus import for_you, local_library, title_matching, title_removal
from omakase.plus.db import run_migrations
from omakase.plus.web_playback_catalog import personal_scope

NOW = "2026-12-03T00:00:00Z"


@pytest.fixture
def shelf(tmp_path, monkeypatch):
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
    db.execute(
        "INSERT INTO users(id, email, password_hash) VALUES (1, 'local@example.invalid', 'x')"
    )
    db.commit()
    yield db, lib
    db.close()
    local_library.invalidate_cache()


def put(lib, relpath: str) -> str:
    path = lib / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"V" * 64)
    local_library.invalidate_cache()
    return relpath


def follow(db, monitor_id, anilist_id, title, *, year=None, season=1, kind="TV"):
    db.execute(
        """INSERT INTO media_monitors(id, user_id, anilist_id, title, season_number, format,
           next_check_at) VALUES (?, 1, ?, ?, ?, ?, ?)""",
        (monitor_id, anilist_id, title, season, kind, NOW),
    )
    title_matching.record_release_year(db, anilist_id, year)
    db.commit()


def episodes(db, monitor_id):
    found = local_library.local_anime_episodes(db, 1, monitor_id)
    return {number: entry.relpath for number, entry in found.items()}


def unclear(db, monitor_id):
    return sorted(f.relpath for f in local_library.local_anime_unclear(db, 1, monitor_id))


def both_hunters(db, *, first_year=1999, second_year=2011):
    follow(db, 10, 136, "Hunter x Hunter", year=first_year)
    follow(db, 11, 11061, "Hunter x Hunter (2011)", year=second_year)


def test_two_shows_of_one_name_each_get_the_folder_of_their_year(shelf):
    db, lib = shelf
    old = put(lib, "anime/Hunter x Hunter (1999)/Hunter x Hunter - 01.mkv")
    new = put(lib, "anime/Hunter x Hunter (2011)/Hunter x Hunter - 01.mkv")
    both_hunters(db)

    assert episodes(db, 10) == {1: old}
    assert episodes(db, 11) == {1: new}
    assert unclear(db, 10) == unclear(db, 11) == []


def test_a_tag_wins_over_a_folder_that_only_shares_the_name(shelf):
    db, lib = shelf
    new = put(lib, "anime/Hunter x Hunter (2011)/Hunter x Hunter - 01.mkv")
    old = put(lib, "anime/Hunter x Hunter {anilist-136}/Season 01/Hunter x Hunter - 01.mkv")
    both_hunters(db, first_year=None, second_year=None)

    assert episodes(db, 10) == {1: old}
    assert episodes(db, 11) == {1: new}


def test_a_folder_nobody_can_place_is_given_to_neither_show(shelf):
    db, lib = shelf
    plain = put(lib, "anime/Hunter x Hunter/Hunter x Hunter - 01.mkv")
    both_hunters(db)

    assert episodes(db, 10) == {}
    assert episodes(db, 11) == {}
    assert unclear(db, 10) == unclear(db, 11) == [plain]
    scope = personal_scope(db, 1)
    assert local_library.resolve_local_title(db, scope, "anime", "10", 1, 1) is None


def test_a_year_nobody_recorded_is_not_guessed(shelf):
    db, lib = shelf
    old = put(lib, "anime/Hunter x Hunter (1999)/Hunter x Hunter - 01.mkv")
    put(lib, "anime/Hunter x Hunter (2011)/Hunter x Hunter - 01.mkv")
    both_hunters(db, first_year=None)

    assert episodes(db, 10) == {}
    assert unclear(db, 10) == [old]


def test_a_show_is_not_given_the_only_folder_of_another_year(shelf):
    db, lib = shelf
    put(lib, "anime/Hunter x Hunter (2011)/Hunter x Hunter - 01.mkv")
    follow(db, 10, 136, "Hunter x Hunter", year=1999)

    assert episodes(db, 10) == {}
    assert unclear(db, 10) == []


def test_the_recorded_path_places_a_folder_with_no_year(shelf):
    db, lib = shelf
    recorded = put(lib, "anime/Hunter x Hunter/Hunter x Hunter - 01.mkv")
    later = put(lib, "anime/Hunter x Hunter/Hunter x Hunter - 02.mkv")
    both_hunters(db)
    db.execute(
        """INSERT INTO media_assets(monitor_id, torrent_hash, source_title, storage_backend,
           storage_locator) VALUES (10, ?, 'Hunter x Hunter', 'local', ?)""",
        ("a" * 40, recorded),
    )
    db.commit()

    assert episodes(db, 10) == {1: recorded, 2: later}
    assert episodes(db, 11) == {}
    assert unclear(db, 11) == []


def test_a_single_show_with_a_plain_folder_is_still_found(shelf):
    db, lib = shelf
    plain = put(lib, "anime/Frieren/Season 01/Frieren - 01.mkv")
    follow(db, 10, 154587, "Frieren")

    assert episodes(db, 10) == {1: plain}


def test_a_season_that_is_its_own_entry_is_left_to_it(shelf):
    db, lib = shelf
    first = put(lib, "anime/Show/Season 01/Show S01E01.mkv")
    put(lib, "anime/Show/Season 02/Show S02E02.mkv")
    follow(db, 10, 1, "Show")
    follow(db, 11, 2, "Show Season 2", season=2)

    assert episodes(db, 10) == {1: first}


def movie(db, imdb_id, tmdb_id, title, year, *, asked=True):
    db.execute(
        """INSERT INTO movie_catalog(user_id, imdb_id, tmdb_id, title, year, updated_at)
           VALUES (1, ?, ?, ?, ?, ?)""",
        (imdb_id, tmdb_id, title, year, NOW),
    )
    if asked:
        db.execute(
            """INSERT INTO movie_requests(user_id, imdb_id, state, code, detail, created_at,
               updated_at) VALUES (1, ?, 'requested', 'requested', 'x', ?, ?)""",
            (imdb_id, NOW, NOW),
        )
    db.commit()


def movie_files(db, imdb_id):
    return [f.relpath for f in local_library.local_movie_files(db, 1, imdb_id)]


def test_two_movies_of_one_name_keep_their_own_files(shelf):
    db, lib = shelf
    old = put(lib, "movies/Dune (1984)/Dune (1984).mkv")
    plain = put(lib, "movies/Dune/Dune.mkv")
    movie(db, "tt0087182", 841, "Dune", 1984)
    movie(db, "tt1160419", 438631, "Dune", 2021)

    assert movie_files(db, "tt0087182") == [old]
    assert movie_files(db, "tt1160419") == []
    assert [f.relpath for f in local_library.local_movie_unclear(db, 1, "tt1160419")] == [plain]


def test_a_movie_tagged_with_another_id_is_never_matched_by_name(shelf):
    db, lib = shelf
    put(lib, "movies/Dune {imdb-tt0087182}/Dune.mkv")
    movie(db, "tt1160419", 438631, "Dune", 2021)

    assert movie_files(db, "tt1160419") == []
    assert local_library.local_movie_ids(db, 1) == set()


def test_a_browsed_namesake_still_plays_a_plain_folder_but_never_deletes_it(shelf):
    db, lib = shelf
    plain = put(lib, "movies/Dune/Dune.mkv")
    movie(db, "tt1160419", 438631, "Dune", 2021)
    assert local_library.local_movie_deletion(db, 1, "tt1160419")[1] == []  # the only Dune known
    movie(db, "tt0087182", 841, "Dune", 1984, asked=False)

    assert movie_files(db, "tt1160419") == [plain]
    files, unclear = local_library.local_movie_deletion(db, 1, "tt1160419")
    assert files == [] and [f.relpath for f in unclear] == [plain]


def show(db, tmdb_id, title, year):
    db.execute(
        """INSERT INTO tv_catalog(user_id, tmdb_id, metadata_json, updated_at)
           VALUES (1, ?, json_object('title', ?, 'year', ?, 'in_collection', json('true')), ?)""",
        (tmdb_id, title, year, NOW),
    )
    db.commit()


def test_two_shows_of_one_name_on_tv_keep_their_own_files(shelf):
    db, lib = shelf
    old = put(lib, "tv/Doctor Who (1963)/Season 01/Doctor Who S01E01.mkv")
    put(lib, "tv/Doctor Who {tmdb-121}/Season 01/Doctor Who S01E02.mkv")
    plain = put(lib, "tv/Doctor Who/Season 01/Doctor Who S01E03.mkv")
    show(db, 1001, "Doctor Who", 1963)
    show(db, 57243, "Doctor Who", 2005)

    assert [f.relpath for f in local_library.local_tv_files(db, 1, 1001)] == [old]
    assert local_library.local_tv_files(db, 1, 57243) == []
    assert [f.relpath for f in local_library.local_tv_unclear(db, 1, 57243)] == [plain]


# -- deletion refuses what it cannot decide -----------------------------------------


def test_removing_a_show_whose_files_cannot_be_told_apart_deletes_nothing(shelf):
    db, lib = shelf
    plain = lib / put(lib, "anime/Hunter x Hunter/Hunter x Hunter - 01.mkv")
    both_hunters(db)

    preview = title_removal.title_removal_preview(db, user_id=1, monitor_id=10)
    with pytest.raises(title_removal.TitleRemovalError, match="can't tell which files"):
        title_removal.request_title_removal(
            db, user_id=1, monitor_id=10, confirmation="Hunter x Hunter", requested_at=NOW
        )
    with pytest.raises(for_you.DeletionRefused) as refused:
        asyncio.run(for_you.delete_request(db, 1, "anime", "136", delete_files=True))

    assert preview["unclear_file_count"] == 1 and preview["local_file_count"] == 0
    assert refused.value.code == "unclear"
    assert plain.exists()
    assert db.execute("SELECT COUNT(*) FROM media_title_removals").fetchone()[0] == 0
    assert db.execute("SELECT active FROM media_monitors WHERE id=10").fetchone()[0] == 1


def test_removing_one_of_two_same_named_shows_leaves_the_other_one(shelf):
    db, lib = shelf
    old = lib / put(lib, "anime/Hunter x Hunter (1999)/Hunter x Hunter - 01.mkv")
    new = lib / put(lib, "anime/Hunter x Hunter (2011)/Hunter x Hunter - 01.mkv")
    both_hunters(db)

    title_removal.request_title_removal(
        db, user_id=1, monitor_id=10, confirmation="Hunter x Hunter", requested_at=NOW
    )

    assert not old.exists() and new.exists()


@pytest.mark.parametrize("kind", ["movie", "tv"])
def test_deleting_a_request_refuses_a_movie_or_show_it_cannot_tell_apart(shelf, kind):
    db, lib = shelf
    if kind == "movie":
        plain = lib / put(lib, "movies/Dune/Dune.mkv")
        movie(db, "tt1160419", 438631, "Dune", 2021)
        movie(db, "tt0087182", 841, "Dune", 1984)
        title_id = "tt1160419"
    else:
        plain = lib / put(lib, "tv/Doctor Who/Season 01/Doctor Who S01E01.mkv")
        show(db, 57243, "Doctor Who", 2005)
        show(db, 121, "Doctor Who", 1963)
        title_id = "57243"

    with pytest.raises(for_you.DeletionRefused) as refused:
        asyncio.run(for_you.delete_request(db, 1, kind, title_id, delete_files=True))

    assert refused.value.code == "unclear" and plain.exists()
