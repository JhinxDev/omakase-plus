"""Wide pictures for recommendation cards, and Home never showing a poster as one.

Every card goes through the real shelf projection; only the catalog reads are replaced.

The `system` fixture is imported from the module that defines it so pytest can
resolve it here; Ruff sees that as an unused redefinition, hence the file-level noqa.
"""

# ruff: noqa: F401, F811

import json
from collections import OrderedDict
from unittest.mock import AsyncMock

import pytest

from omakase.plus import discover_hub, for_you, home_shell, movies_store, posters, search_routes
from omakase.plus.movie_discovery import MovieDiscoveryService
from omakase.plus.movies import MovieService
from tests.plus.test_native_parity import _pair_personal
from tests.plus.test_native_tv_test import LIBRARY_API, system

ANIME_WIDE = "https://s4.anilist.co/file/anilistcdn/media/anime/banner/9101-synthetic.jpg"
TMDB_WIDE = "https://image.tmdb.org/t/p/w1280/synthetic-wide.jpg"
TMDB_POSTER = "https://image.tmdb.org/t/p/w342/synthetic-poster.jpg"
HOSTILE = (
    "http://s4.anilist.co/file/anilistcdn/media/anime/banner/1.jpg",
    "https://s4.anilist.co.example.invalid/file/anilistcdn/media/anime/banner/1.jpg",
    "https://user@s4.anilist.co/file/anilistcdn/media/anime/banner/1.jpg",
    "https://s4.anilist.co:8443/file/anilistcdn/media/anime/banner/1.jpg",
    "https://s4.anilist.co/file/anilistcdn/media/../../1.jpg",
    "https://s4.anilist.co/file/anilistcdn/media/anime/banner/1.jpg?to=https://example.invalid",
    "https://image.tmdb.org/t/p/original/synthetic-wide.jpg",
    "https://image.tmdb.org/t/p/w1280/synthetic-wide.svg",
    "https://example.invalid/t/p/w1280/synthetic-wide.jpg",
    "/plus/tv/1/artwork?variant=backdrop",
    "",
    5,
)


@pytest.fixture(autouse=True)
def _fresh_catalog_memory(monkeypatch):
    # Shelves and remembered picture addresses are process-wide.
    monkeypatch.setattr(discover_hub, "_screen_rows", OrderedDict())
    monkeypatch.setattr(posters, "_ARTWORK_HINTS", OrderedDict())


def _cards(response):
    assert response.status_code == 200, response.text
    return {card["title"]: card for row in response.json()["rows"] for card in row["cards"]}


@pytest.mark.parametrize(
    ("address", "accepted"),
    [
        (ANIME_WIDE, True),
        ("https://s.anilist.co/file/anilistcdn/media/anime/banner/2.png", True),
        (TMDB_WIDE, True),
        *((address, False) for address in HOSTILE if isinstance(address, str)),
    ],
)
def test_only_pictures_the_apps_load_themselves_pass(address, accepted):
    assert bool(for_you._BACKDROP.fullmatch(address)) is accepted


def test_for_you_anime_cards_carry_the_anilist_banner(system, monkeypatch):
    app, _, sessions, _ = system
    device = _pair_personal(app, sessions, monkeypatch=monkeypatch)

    def parsed(media_id, title, **extra):
        return discover_hub._parse_anilist_card(
            {
                "id": media_id,
                "title": {"english": title},
                "format": "TV",
                "status": "FINISHED",
                **extra,
            }
        )

    catalog = (
        parsed(9101, "With banner", bannerImage=ANIME_WIDE),
        parsed(9102, "Without banner"),
        parsed(9103, "Hostile banner", bannerImage=HOSTILE[1]),
        parsed(9104, "Odd banner", bannerImage=5),
    )
    monkeypatch.setattr(discover_hub, "anime_catalog", AsyncMock(return_value=catalog))
    monkeypatch.setattr(discover_hub, "tracker_watched_ids", AsyncMock(return_value=set()))
    monkeypatch.setattr(discover_hub, "tracker_top_seed", AsyncMock(return_value=None))

    cards = _cards(device.get(LIBRARY_API + "/for-you?category=anime"))

    assert cards["With banner"]["backdrop_url"] == ANIME_WIDE
    assert cards["Without banner"]["backdrop_url"] is None
    assert cards["Hostile banner"]["backdrop_url"] is None
    assert cards["Odd banner"]["backdrop_url"] is None


def test_for_you_movie_cards_carry_the_tmdb_backdrop(system, monkeypatch):
    app, _, sessions, _ = system
    device = _pair_personal(app, sessions, monkeypatch=monkeypatch)

    def found(number, title, **extra):
        return {
            "imdb_id": f"tt000000{number}",
            "tmdb_id": number,
            "title": title,
            "year": 2000,
            "poster_url": TMDB_POSTER,
            **extra,
        }

    rows = [
        found(1, "With backdrop", backdrop_url=TMDB_WIDE),
        # A card kept from before this change has no such key at all.
        found(2, "Kept from before"),
        found(3, "Hostile backdrop", backdrop_url="https://example.invalid/wide.jpg"),
    ]
    monkeypatch.setattr(MovieDiscoveryService, "discover", AsyncMock(return_value=rows))

    cards = _cards(device.get(LIBRARY_API + "/for-you?category=movies"))

    assert cards["With backdrop"]["backdrop_url"] == TMDB_WIDE
    assert cards["With backdrop"]["poster_url"] == TMDB_POSTER
    assert cards["Kept from before"]["backdrop_url"] is None
    assert cards["Hostile backdrop"]["backdrop_url"] is None


def test_for_you_tv_cards_carry_the_tmdb_backdrop(system, monkeypatch):
    app, _, sessions, _ = system
    device = _pair_personal(app, sessions, monkeypatch=monkeypatch)
    results = [
        {"id": 1, "name": "With backdrop", "backdropPath": "/synthetic-wide.jpg"},
        {"id": 2, "name": "Without backdrop", "backdropPath": None},
        {"id": 3, "name": "Hostile backdrop", "backdropPath": "//example.invalid/wide.jpg"},
    ]
    monkeypatch.setattr(MovieService, "_json", AsyncMock(return_value={"results": results}))

    cards = _cards(device.get(LIBRARY_API + "/for-you?category=tv"))

    assert cards["With backdrop"]["backdrop_url"] == TMDB_WIDE
    assert cards["Without backdrop"]["backdrop_url"] is None
    assert cards["Hostile backdrop"]["backdrop_url"] is None


def test_search_cards_carry_wide_pictures_for_each_kind(system, monkeypatch):
    app, _, sessions, _ = system
    device = _pair_personal(app, sessions, monkeypatch=monkeypatch)
    monkeypatch.setattr(for_you, "shared_catalog_search", search_routes.CatalogSearchBudget())
    anime = [{"id": 81001, "title": "Synthetic anime", "catalog_backdrop_url": ANIME_WIDE}]
    movie = [
        {
            "imdb_id": "tt0000001",
            "tmdb_id": 1,
            "title": "Synthetic movie",
            "backdrop_url": TMDB_WIDE,
        }
    ]
    show = [{"tmdb_id": 7, "title": "Synthetic show"}]
    monkeypatch.setattr(for_you.AnimeCatalogSearch, "search", AsyncMock(return_value=anime))
    monkeypatch.setattr(for_you.MovieService, "search", AsyncMock(return_value=movie))
    monkeypatch.setattr(for_you.TVService, "search", AsyncMock(return_value=show))
    monkeypatch.setattr(for_you.TVService, "_raw", lambda *_: {"backdrop_url": TMDB_WIDE})

    cards = _cards(device.get(LIBRARY_API + "/catalog-search", params={"q": "synthetic"}))

    assert cards["Synthetic anime"]["backdrop_url"] == ANIME_WIDE
    assert cards["Synthetic movie"]["backdrop_url"] == TMDB_WIDE
    assert cards["Synthetic show"]["backdrop_url"] == TMDB_WIDE


def test_watchlist_cards_use_stored_and_remembered_wide_pictures(system, monkeypatch):
    app, db, sessions, _ = system
    device = _pair_personal(app, sessions, monkeypatch=monkeypatch)
    for number, title, backdrop in (
        (1, "Movie with backdrop", TMDB_WIDE),
        (2, "Movie without backdrop", None),
        (3, "Movie with hostile backdrop", "https://example.invalid/wide.jpg"),
    ):
        movies_store.upsert_movie(
            db,
            1,
            {
                "imdb_id": f"tt000000{number}",
                "tmdb_id": number,
                "title": title,
                "backdrop_url": backdrop,
            },
            now="2027-01-01T00:00:00Z",
        )
        db.execute(
            "INSERT INTO media_watchlist(user_id,kind,canonical_id,media_id,title) "
            "VALUES(1,'movie',?,?,?)",
            (f"tt000000{number}", number, title),
        )
    for number, title, metadata in (
        (11, "Show with backdrop", {"backdrop_url": TMDB_WIDE}),
        (12, "Show without backdrop", {}),
    ):
        db.execute(
            "INSERT INTO tv_catalog VALUES(1,?,?,'2027-01-01T00:00:00Z')",
            (number, json.dumps(metadata)),
        )
        db.execute(
            "INSERT INTO media_watchlist(user_id,kind,canonical_id,media_id,title) "
            "VALUES(1,'tv',?,?,?)",
            (str(number), number, title),
        )
    for anilist_id, title in ((5114, "Anime seen before"), (5115, "Anime never seen")):
        db.execute(
            "INSERT INTO anilist_plannings(user_id,anilist_id,title,status) "
            "VALUES(1,?,?,'PLANNING')",
            (anilist_id, title),
        )
    db.commit()
    posters.remember_artwork_url(5114, "banner", ANIME_WIDE)

    cards = _cards(device.get(LIBRARY_API + "/watchlist/all"))

    assert {title: card["backdrop_url"] for title, card in cards.items()} == {
        "Movie with backdrop": TMDB_WIDE,
        "Movie without backdrop": None,
        "Movie with hostile backdrop": None,
        "Show with backdrop": TMDB_WIDE,
        "Show without backdrop": None,
        "Anime seen before": ANIME_WIDE,
        "Anime never seen": None,
    }


def test_native_home_has_no_wide_picture_rather_than_a_poster(system, monkeypatch):
    app, db, sessions, _ = system
    device = _pair_personal(app, sessions, monkeypatch=monkeypatch)
    moment = "2027-01-01T00:00:00Z"
    for number, title, backdrop in ((1, "Wide movie", TMDB_WIDE), (2, "Narrow movie", None)):
        imdb_id = f"tt000000{number}"
        movies_store.upsert_movie(
            db,
            1,
            {
                "imdb_id": imdb_id,
                "tmdb_id": number,
                "title": title,
                "poster_url": TMDB_POSTER,
                "backdrop_url": backdrop,
            },
            now=moment,
        )
        db.execute(
            "INSERT INTO movie_history(user_id,imdb_id,tmdb_id,status,status_source,"
            "status_updated_at,created_at,updated_at) "
            "VALUES(1,?,?,'completed','manual',?,?,?)",
            (imdb_id, number, moment, moment, moment),
        )
    # A finished show has only its poster route to offer the recently watched row.
    db.execute(
        "INSERT INTO tv_catalog VALUES(1,11,?,?)",
        (json.dumps({"title": "Narrow show", "poster_url": TMDB_POSTER}), moment),
    )
    db.execute(
        "INSERT INTO tv_history(user_id,tmdb_id,status,status_source,updated_at) "
        "VALUES(1,11,'completed','manual',?)",
        (moment,),
    )
    db.execute(
        "INSERT INTO media_watchlist(user_id,kind,canonical_id,media_id,title,poster_url) "
        "VALUES(1,'movie','tt0000003',3,'Saved movie',?)",
        (TMDB_POSTER,),
    )
    db.commit()
    for row_id in ("watchlist", "recently-watched"):
        added = device.post(LIBRARY_API + "/home/layout", json={"action": "add", "target": row_id})
        assert added.status_code == 200, added.text

    home = device.get(LIBRARY_API + "/home")

    assert home.status_code == 200, home.text
    cards = {card["title"]: card for row in home.json()["rows"] for card in row["cards"]}
    assert {title: card["artwork"]["landscape"] for title, card in cards.items()} == {
        "Wide movie": TMDB_WIDE,
        "Narrow movie": None,
        "Narrow show": None,
        "Saved movie": None,
    }
    assert cards["Narrow show"]["artwork"]["poster"] == TMDB_POSTER
    assert cards["Saved movie"]["artwork"]["poster"] == TMDB_POSTER


def _home_card(card_id, domain, title_id, landscape, poster=None):
    return {
        "id": card_id,
        "domain": domain,
        "title": card_id,
        "title_id": title_id,
        "episode": {"season": 1, "episode": 3},
        "artwork": {"landscape": landscape, "poster": poster},
    }


def test_native_home_keeps_the_still_of_the_card_the_banner_was_made_from(system, monkeypatch):
    app, db, sessions, _ = system
    device = _pair_personal(app, sessions, monkeypatch=monkeypatch)
    db.execute(
        "INSERT INTO tv_catalog VALUES(1,11,?,'2027-01-01T00:00:00Z')",
        (json.dumps({"title": "Show", "poster_url": TMDB_POSTER, "backdrop_url": TMDB_WIDE}),),
    )
    db.commit()
    lead = _home_card("continue-1", "tv", "11", "/plus/series/artwork/tv/11/1/3")
    banner = {**_home_card("banner", "tv", "11", None), "artwork": lead["artwork"]}
    row = {"id": "continue-tv", "label": "Continue Watching", "cards": [lead]}
    monkeypatch.setattr(
        home_shell, "projection", lambda *args, **kwargs: {"banner": banner, "rows": [row]}
    )

    home = device.get(LIBRARY_API + "/home").json()

    card = home["rows"][0]["cards"][0]
    assert card["episode_artwork"] == "episode-artwork/tv/11/1/3"
    assert card["artwork"]["landscape"] == TMDB_WIDE
    assert home["banner"]["artwork"]["landscape"] == TMDB_WIDE


def test_native_recently_watched_shows_the_series(system, monkeypatch):
    app, db, sessions, _ = system
    device = _pair_personal(app, sessions, monkeypatch=monkeypatch)
    moment = "2027-01-01T00:00:00Z"
    db.execute(
        "INSERT INTO tv_catalog VALUES(1,11,?,?)",
        (
            json.dumps({"title": "Show", "poster_url": TMDB_POSTER, "backdrop_url": TMDB_WIDE}),
            moment,
        ),
    )
    movies_store.upsert_movie(
        db,
        1,
        {
            "imdb_id": "tt0000001",
            "tmdb_id": 1,
            "title": "Movie",
            "poster_url": TMDB_POSTER,
            "backdrop_url": TMDB_WIDE,
        },
        now=moment,
    )
    db.commit()
    cards = [
        # Monitor 1 of the fixture is AniList title 100.
        _home_card("recent-anime-5", "anime", "anime-5", None, "/plus/media/100/poster"),
        _home_card("recent-anime-6", "anime", "anime-6", None, "/plus/media/999/poster"),
        _home_card(
            "recent-tv-7", "tv", "tv-7", "/plus/history/artwork/tv/11/1/3", "/plus/tv/11/artwork"
        ),
        _home_card("recent-movie", "movie", "movie-tt0000001", "/plus/movies/tt0000001/artwork"),
    ]
    banner = _home_card("banner", "tv", "", None)
    monkeypatch.setattr(
        home_shell,
        "projection",
        lambda *args, **kwargs: {
            "banner": banner,
            "rows": [{"id": "recently-watched", "label": "Recently Watched", "cards": cards}],
        },
    )

    home = device.get(LIBRARY_API + "/home")

    assert home.status_code == 200, home.text
    assert {card["id"]: card["artwork"] for card in home.json()["rows"][0]["cards"]} == {
        "recent-anime-5": {"landscape": "artwork/1/banner", "poster": "artwork/1/poster"},
        "recent-anime-6": {"landscape": None, "poster": None},
        "recent-tv-7": {"landscape": TMDB_WIDE, "poster": TMDB_POSTER},
        "recent-movie": {"landscape": TMDB_WIDE, "poster": TMDB_POSTER},
    }
