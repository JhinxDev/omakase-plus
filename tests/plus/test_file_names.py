"""What a file or folder name says decides whether a deletion may take it."""

from __future__ import annotations

import pytest

from omakase.plus.file_names import read_after_number, read_name, signs
from omakase.plus.title_matching import title_names

SHOW = title_names("Show")
NONE = frozenset()


@pytest.mark.parametrize(
    ("name", "seasons"),
    [
        ("Show", set()),
        ("[Group] Show", set()),
        ("[Show]", set()),
        ("Show [1080p][0123ABCD]", set()),
        ("[Group] Show (BD 1080p HEVC 10bit FLAC)", set()),
        ("Show.2020.2160p.WEB-DL.DDP5.1.H.264-GRP", set()),
        ("Show 1080p BluRay DTS-HD MA 5.1 x264-GRP", set()),
        ("Show (2020) {anilist-1}", set()),
        ("Show S2", {2}),
        ("[Group] Show 2nd Season", {2}),
        ("[Season 2] Show", {2}),
        ("Show (BD S2)", {2}),
        ("Show 1080p Season 03", {3}),
        ("Show S01-S02", {1, 2}),
    ],
)
def test_names_that_say_only_this_title(name, seasons):
    reading = read_name(name, SHOW, frozenset({2020}))
    assert reading.fits and reading.seasons == seasons and not reading.something_else


@pytest.mark.parametrize(
    "name",
    [
        "Show 2",
        "Show II",
        "Show Final Arc",
        "Show (Part 2)",
        "Show (2024)",
        "Show BD 2",
        "Show BD-2",
        "Show BD OVA",
        "Show 1080p Part 2",
        "Show 1080p The Return",
        "Show Web Special",
        "Show Season 1-2",
        "Show Max",
        "[OVA] Show",
        "[Show 2]",
        "[Show 2] BD",
        "[Other Show] 1080p",
        "Another Show",
    ],
)
def test_names_that_may_be_something_else(name):
    assert not read_name(name, SHOW, frozenset({2020})).fits


@pytest.mark.parametrize(
    ("folder", "fits", "seasons", "something_else"),
    [
        ("Season 02", True, {2}, False),
        ("BD Season 2", True, {2}, False),
        ("[Season 2] 1080p", True, {2}, False),
        ("BD", True, set(), False),
        ("Specials", False, set(), True),
        ("[OVA]", False, set(), True),
        ("Season 01 OVA", False, {1}, True),
        ("Disc 2", False, set(), False),
    ],
)
def test_folders_below_the_title(folder, fits, seasons, something_else):
    reading = read_name(folder, SHOW | {()}, NONE)
    assert (reading.fits, reading.seasons, reading.something_else) == (
        fits,
        seasons,
        something_else,
    )


def test_a_name_without_its_season_is_told_apart():
    names, base = title_names("Show Season 2"), SHOW
    assert not read_name("Show Season 2", names, NONE, base).without_season
    assert read_name("Show", names, NONE, base).without_season
    assert read_name("Show S2", names, NONE, base).seasons == {2}


@pytest.mark.parametrize(
    ("after", "fits", "seasons", "through"),
    [
        ("", True, set(), 5),
        (" - The Special Part of Us", True, set(), 5),
        ("v2 [1080p]", True, set(), 5),
        ("-24", True, set(), 24),
        (" ~ 12 [BD]", True, set(), 12),
        ("-S02E12", True, {2}, 12),
        (" [S2]", True, {2}, 5),
        (" (OVA)", False, set(), 5),
        (" OVA", False, set(), 5),
        (" - 01", False, set(), 1),
        (" OVA 1080p x265", False, set(), 5),
        (".OVA.1080p.BluRay.x264-GRP", False, set(), 5),
        (" Special BD 1080p", False, set(), 5),
        (" Special Episode of Summer 1080p", False, set(), 5),
        (" BD Special", False, set(), 5),
        (" 2nd Season 1080p", True, {2}, 5),
        ("-E24 1080p", True, set(), 24),
        ("E06", True, set(), 6),
        ("-E06-E07", True, set(), 7),
        (" - 1080p", True, set(), 5),
    ],
)
def test_what_follows_the_episode_number(after, fits, seasons, through):
    reading, last = read_after_number(after, 5)
    assert (reading.fits, reading.seasons, last) == (fits, seasons, through)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Show!!", "!!"),
        ("Show！", "!"),
        ("Show", ""),
        ("Show’s Way?", "'?"),
        ("Show◎", "◎"),
        ("Show.S01", ""),
    ],
)
def test_signs_tell_seasons_with_the_same_words_apart(name, expected):
    assert signs(name) == expected
