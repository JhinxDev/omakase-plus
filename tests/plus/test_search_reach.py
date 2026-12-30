"""A search has to find the title: more pages and cards, and one failure loses little."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from omakase.plus import for_you, search_routes
from omakase.plus import movies as movies_module
from omakase.plus.catalog_search import AnimeCatalogSearch, PublicResults
from omakase.plus.deps import get_db
from omakase.plus.library_search import search_local_library
from omakase.plus.movies import MovieConnections, MovieError, MovieService, SearchPages
from omakase.plus.tv_service import TVService
from tests.plus.test_dashboard import _connect_client_db, _signup_and_login, _user_id
from tests.plus.test_dashboard import client as client
from tests.plus.test_movies import db as db
from tests.plus.test_requests_after_deletion import ANIME, TITLE, _anime, _delete_files
from tests.plus.test_search_routes import browser as browser
from tests.plus.test_search_routes import login

NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)

CONNECTIONS = MovieConnections(
    enabled=True,
    riven_url="http://riven.invalid",
    riven_api_key="riven-secret",
    seerr_url="http://seerr.invalid",
    seerr_api_key="seerr-secret",
    plex_url="http://plex.invalid:32400",
    plex_token="plex-secret",
    plex_movies_section_id=6,
    plex_machine_id="fixture-machine",
)


class Templates:
    def TemplateResponse(self, request, name, context, **kwargs):
        return JSONResponse({"cards": context.get("cards")}, **kwargs)


def film(tmdb_id):
    return {"id": tmdb_id, "mediaType": "movie", "title": f"Movie {tmdb_id}"}


def show(tmdb_id):
    return {"id": tmdb_id, "mediaType": "tv", "name": f"Show {tmdb_id}"}


def detail(tmdb_id, released="2001-01-01"):
    imdb = f"tt{tmdb_id:07d}"
    return {
        "id": tmdb_id,
        "title": f"Movie {tmdb_id}",
        "originalTitle": f"Movie {tmdb_id}",
        "releaseDate": released,
        "imdbId": imdb,
        "externalIds": {"imdbId": imdb},
        "posterPath": "/poster.jpg",
        "backdropPath": "/backdrop.jpg",
        "overview": "A synthetic film.",
    }


class Catalog:
    """A synthetic Seerr with numbered result pages."""

    def __init__(self, *pages, total=None):
        self.pages = [list(page) for page in pages]
        self.total = len(self.pages) if total is None else total
        self.searched, self.looked_up = [], []
        self.broken_pages, self.broken_movies, self.delays = set(), {}, {}
        self.released = "2001-01-01"
        self.active = self.peak = 0

    async def __call__(self, request):
        path = request.url.path
        if path == "/api/v1/search":
            page = int(request.url.params["page"])
            self.searched.append(page)
            if page in self.broken_pages:
                return httpx.Response(503)
            body = {"page": page, "totalPages": self.total, "results": self.pages[page - 1]}
            return httpx.Response(200, json=body)
        tmdb_id = int(path.rsplit("/", 1)[1])
        self.looked_up.append(tmdb_id)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(self.delays.get(tmdb_id, 0.01))
        finally:
            self.active -= 1
        status = self.broken_movies.get(tmdb_id)
        if status == "other identity":
            return httpx.Response(200, json=detail(tmdb_id + 1))
        if status:
            return httpx.Response(status)
        return httpx.Response(200, json=detail(tmdb_id, self.released))


def movie_search(db, catalog, connections=CONNECTIONS, **kwargs):
    return MovieService(db, connections, transport=httpx.MockTransport(catalog), **kwargs)


def tv_search(db, catalog, connections=CONNECTIONS, **kwargs):
    return TVService(db, connections, transport=httpx.MockTransport(catalog), **kwargs)


def find(service, query="title", **options):
    return asyncio.run(service.search(1, query, **options))


def ids(cards):
    return [card["tmdb_id"] for card in cards]


# Movies and TV


def test_full_search_reads_three_pages_and_suggestions_read_one(db):
    catalog = Catalog([film(1), show(2)], [film(3)], [film(4)], [film(5)])
    assert ids(find(movie_search(db, catalog))) == [1, 3, 4]
    assert sorted(catalog.searched) == [1, 2, 3]
    catalog.searched.clear()
    assert ids(find(movie_search(db, catalog), suggestions=True)) == [1]
    assert catalog.searched == [1]


def test_a_result_with_one_page_asks_once(db):
    catalog = Catalog([film(1)])
    find(movie_search(db, catalog))
    assert catalog.searched == [1]


def test_a_failing_later_page_loses_only_that_page(db):
    catalog = Catalog([film(1)], [film(2)], [film(3)])
    catalog.broken_pages = {2}
    assert ids(find(movie_search(db, catalog))) == [1, 3]


def test_a_failing_first_page_still_fails_the_search(db):
    catalog = Catalog([film(1)])
    catalog.broken_pages = {1}
    with pytest.raises(MovieError):
        find(movie_search(db, catalog))


def test_one_unreadable_movie_is_left_out_and_the_order_is_kept(db, caplog):
    catalog = Catalog([film(number) for number in (5, 3, 9, 1)])
    catalog.broken_movies = {9: 500}
    with caplog.at_level(logging.DEBUG, logger="omakase.plus.movies"):
        assert ids(find(movie_search(db, catalog))) == [5, 3, 1]
    assert "TMDB 9" in caplog.text


@pytest.mark.parametrize("status", [429, 503])
def test_every_movie_failing_is_an_error_and_not_an_empty_result(db, status):
    catalog = Catalog([film(1), film(2)])
    catalog.broken_movies = {1: status, 2: status}
    with pytest.raises(MovieError):
        find(movie_search(db, catalog))


def test_movies_without_a_matching_identity_are_just_no_results(db):
    catalog = Catalog([film(1)])
    catalog.broken_movies = {1: "other identity"}
    assert find(movie_search(db, catalog)) == []


def test_detail_lookups_are_bounded_and_capped(db):
    catalog = Catalog(*[[film(n) for n in range(start, start + 20)] for start in (1, 21, 41)])
    assert ids(find(movie_search(db, catalog))) == list(range(1, 41))
    assert 1 < catalog.peak <= 6
    assert len(catalog.looked_up) == 40
    catalog.looked_up.clear()
    assert len(find(movie_search(db, catalog), suggestions=True)) == 8
    assert catalog.looked_up == []  # The full search saved them.
    assert len(find(movie_search(db, catalog), suggestions=True, trailers=True)) == 8
    assert len(catalog.looked_up) == 8


def test_slow_lookups_are_left_out_before_the_search_runs_out_of_time(db, monkeypatch):
    monkeypatch.setattr(movies_module, "_DETAIL_SECONDS", 1.0)
    catalog = Catalog([film(1), film(2), film(3)])
    catalog.delays = {2: 30}
    assert ids(find(movie_search(db, catalog))) == [1, 3]
    assert catalog.active == 0


def test_only_slow_lookups_are_a_timeout(db, monkeypatch):
    monkeypatch.setattr(movies_module, "_DETAIL_SECONDS", 0.2)
    catalog = Catalog([film(1)])
    catalog.delays = {1: 30}
    with pytest.raises(MovieError) as error:
        find(movie_search(db, catalog))
    assert error.value.code == "transport_timeout"


def test_an_exact_imdb_lookup_stays_strict(db):
    catalog = Catalog([film(1), film(2)])
    catalog.broken_movies = {2: 503}
    with pytest.raises(MovieError):
        find(movie_search(db, catalog), "tt0000001")


def stored(db, catalog, *, at=NOW, user_id=1, **options):
    """One movie search at a given time, and the ids it had to look up."""
    catalog.looked_up.clear()
    service = movie_search(db, catalog, now=lambda: at)
    cards = asyncio.run(service.search(user_id, "title", **options))
    return ids(cards), sorted(catalog.looked_up), cards


def checked_at(db, tmdb_id=1):
    return db.execute(
        "SELECT metadata_checked_at FROM movie_catalog WHERE user_id=1 AND tmdb_id=?", (tmdb_id,)
    ).fetchone()[0]


def test_a_recently_read_movie_needs_no_lookup_and_keeps_its_age(db):
    catalog = Catalog([film(2), film(1)])
    first = stored(db, catalog)
    assert first[:2] == ([2, 1], [1, 2])
    saved_at = checked_at(db)

    again = stored(db, catalog, at=NOW + timedelta(days=6, hours=23))
    assert again[:2] == ([2, 1], [])
    assert checked_at(db) == saved_at
    for key in ("imdb_id", "title", "year", "poster_url", "backdrop_url", "overview"):
        assert again[2][0][key] == first[2][0][key]

    assert stored(db, catalog, at=NOW + timedelta(days=7))[1] == [1, 2]
    assert checked_at(db) != saved_at


def test_saved_and_new_movies_keep_the_catalog_order(db):
    stored(db, Catalog([film(2), film(4)]))
    catalog = Catalog([film(1), film(2), film(3), film(4)])
    assert stored(db, catalog)[:2] == ([1, 2, 3, 4], [1, 3])


@pytest.mark.parametrize(
    "change",
    [
        "overview=NULL",
        "original_title=NULL",
        "poster_url=NULL",
        "metadata_checked_at=NULL",
        "metadata_error_code='unavailable'",
        "identity_verified=0",
    ],
)
def test_an_incomplete_row_is_looked_up(db, change):
    catalog = Catalog([film(1)])
    stored(db, catalog)
    db.execute(f"UPDATE movie_catalog SET {change} WHERE user_id=1 AND tmdb_id=1")
    db.commit()
    assert stored(db, catalog)[:2] == ([1], [1])


@pytest.mark.parametrize("released", ["2026-05-01", "2027-03-01"])
def test_a_new_or_coming_movie_is_read_again_after_a_day(db, released):
    catalog = Catalog([film(1)])
    catalog.released = released
    stored(db, catalog)
    assert stored(db, catalog, at=NOW + timedelta(hours=23))[1] == []
    assert stored(db, catalog, at=NOW + timedelta(days=1))[1] == [1]


def test_another_viewers_saved_movie_is_not_used(db):
    catalog = Catalog([film(1)])
    stored(db, catalog, user_id=2)
    assert stored(db, catalog, user_id=1)[1] == [1]


def test_asking_for_trailers_looks_every_movie_up(db):
    catalog = Catalog([film(1)])
    stored(db, catalog)
    assert stored(db, catalog, trailers=True)[1] == [1]


def test_an_exact_imdb_lookup_ignores_saved_rows(db):
    catalog = Catalog([film(1)])
    stored(db, catalog)
    catalog.looked_up.clear()
    find(movie_search(db, catalog), "tt0000001")
    assert catalog.looked_up == [1]


def films(first=1, last=20):
    return [film(number) for number in range(first, last + 1)]


def test_a_slow_lookup_after_the_first_twelve_does_not_hold_up_the_page(db, monkeypatch):
    monkeypatch.setattr(movies_module, "_REST_SECONDS", 0.3)
    catalog = Catalog(films())
    catalog.delays = {15: 30}
    started = time.monotonic()
    found = ids(find(movie_search(db, catalog)))
    assert found == [number for number in range(1, 21) if number != 15]
    assert time.monotonic() - started < movies_module._DETAIL_SECONDS
    assert catalog.active == 0


def test_saved_movies_count_as_the_first_twelve(db, monkeypatch):
    monkeypatch.setattr(movies_module, "_REST_SECONDS", 0.3)
    stored(db, Catalog(films(1, 12)))
    catalog = Catalog(films(1, 13))
    catalog.delays = {13: 30}
    started = time.monotonic()
    assert stored(db, catalog)[:2] == (list(range(1, 13)), [13])
    assert time.monotonic() - started < movies_module._DETAIL_SECONDS


def test_a_slow_lookup_among_the_first_twelve_is_waited_for(db, monkeypatch):
    monkeypatch.setattr(movies_module, "_REST_SECONDS", 0.05)
    catalog = Catalog(films())
    catalog.delays = {3: 1.0}
    assert ids(find(movie_search(db, catalog))) == list(range(1, 21))


def test_movie_and_tv_search_read_each_result_page_once(db):
    catalog = Catalog([film(1), show(2)], [show(3)])
    pages = SearchPages()
    movie = movie_search(db, catalog, search_pages=pages)
    television = tv_search(db, catalog, search_pages=pages)

    async def both():
        return await asyncio.gather(movie.search(1, "title"), television.search(1, "title"))

    movie_cards, tv_cards = asyncio.run(both())
    assert ids(movie_cards) == [1] and ids(tv_cards) == [2, 3]
    assert sorted(catalog.searched) == [1, 2]


def test_accounts_with_other_connections_never_share_a_page(db):
    mine, theirs = Catalog([show(1)]), Catalog([show(2)])
    pages = SearchPages()
    other = dataclasses.replace(CONNECTIONS, seerr_api_key="another-secret")
    assert ids(find(tv_search(db, mine, search_pages=pages))) == [1]
    assert ids(find(tv_search(db, theirs, other, search_pages=pages))) == [2]
    assert theirs.searched == [1]


def test_result_pages_expire_and_stay_bounded(db, monkeypatch):
    catalog = Catalog([show(1)])
    television = tv_search(db, catalog)
    find(television)
    find(television)
    assert catalog.searched == [1]
    for number in range(80):
        find(television, f"title {number}")
    assert len(television._search_cache._saved) == 64
    monkeypatch.setattr(movies_module, "_PAGE_FRESH", 0.0)
    find(television, "again")
    find(television, "again")
    assert len(catalog.searched) == 83


def test_tv_search_keeps_forty_shows_and_eight_for_suggestions(db):
    catalog = Catalog(*[[show(n) for n in range(start, start + 20)] for start in (1, 21, 41)])
    assert ids(find(tv_search(db, catalog))) == list(range(1, 41))
    assert ids(find(tv_search(db, catalog), suggestions=True)) == list(range(1, 9))


def test_one_malformed_show_is_left_out_and_only_all_malformed_is_an_error(db):
    bad = {"id": 2, "mediaType": "tv", "name": ""}
    assert ids(find(tv_search(db, Catalog([show(1), bad, show(3)])))) == [1, 3]
    with pytest.raises(MovieError):
        find(tv_search(db, Catalog([bad])))


# The web search page and its suggestions


def test_the_page_keeps_sixty_results_and_suggestions_keep_eight(browser):
    web, database, _ = browser
    login(web, database)
    web.search_controls["batches"] = {
        "anime": [{"id": n, "title": f"Hero anime {n}"} for n in range(1, 51)],
        "movies": [
            {"imdb_id": f"tt{n:07d}", "tmdb_id": n, "title": f"Hero movie {n}"}
            for n in range(1, 41)
        ],
        "tv": [{"tmdb_id": n, "title": f"Hero show {n}"} for n in range(1, 41)],
    }
    page = web.get("/plus/search?q=hero").json()["cards"]
    assert len(page) == 60
    assert {card["media_type"] for card in page} == {"anime", "movie", "tv"}
    assert web.search_controls["options"] == [(kind, {}) for kind in ("anime", "movies", "tv")]

    web.search_controls["options"].clear()
    assert len(web.get("/plus/search/suggestions?q=hero").json()["results"]) == 8
    assert web.search_controls["options"] == [
        (kind, {"suggestions": True}) for kind in ("anime", "movies", "tv")
    ]


def test_the_page_shows_twenty_four_local_matches_and_suggestions_eight(browser):
    web, database, _ = browser
    login(web, database)
    web.search_controls["batches"] = {"anime": [], "movies": [], "tv": []}
    database.executemany(
        "INSERT INTO media_monitors(user_id,anilist_id,title,expected_episodes) VALUES(1,?,?,12)",
        [(number, f"Lantern {number}") for number in range(1, 31)],
    )
    database.commit()
    assert len(web.get("/plus/search?q=lantern&kind=anime").json()["cards"]) == 24
    assert len(web.get("/plus/search/suggestions?q=lantern&kind=anime").json()["results"]) == 8


def test_a_paused_category_still_shows_what_is_cached(browser):
    _, database, _ = browser
    asked = []

    def respond(request):
        asked.append(request)
        if len(asked) > 1:
            return httpx.Response(429, headers={"Retry-After": "90"})
        page = {"media": [{"id": 21, "type": "ANIME", "title": {"english": "One Piece"}}]}
        return httpx.Response(200, json={"data": {"best": page, "popular": page}})

    transport, cache = httpx.MockTransport(respond), PublicResults()
    app = FastAPI()
    app.include_router(
        search_routes.create_search_router(
            Templates(),
            anime_factory=lambda conn, user: AnimeCatalogSearch(
                conn, user.id, transport=transport, cache=cache
            ),
        ),
        prefix="/plus",
    )
    app.dependency_overrides[get_db] = lambda: database
    with TestClient(app, base_url="https://testserver") as web:
        login(web, database)
        path = "/plus/search?kind=anime&q="
        assert [card["id"] for card in web.get(path + "one piece").json()["cards"]] == [21]
        assert web.get(path + "another title").status_code == 429
        # AniList asked for a pause: the saved answer is still served, without asking again.
        response = web.get(path + "one piece")
        assert response.status_code == 200
        assert [card["id"] for card in response.json()["cards"]] == [21]
        assert web.get(path + "never searched").status_code == 429
    assert len(asked) == 2


# Native apps


def test_native_search_keeps_twenty_four_cards_for_each_category(client, monkeypatch):
    _signup_and_login(client)
    user_id = _user_id(client)
    monkeypatch.setattr(for_you, "shared_catalog_search", search_routes.CatalogSearchBudget())

    async def anime(self, query):
        return [{"id": n, "title": f"Hero anime {n}"} for n in range(1, 51)]

    options = []

    async def movie_rows(self, user_id, query, **kwargs):
        options.append(kwargs)
        return [{"imdb_id": f"tt{n:07d}", "title": f"Hero movie {n}"} for n in range(1, 41)]

    async def shows(self, user_id, query):
        return [{"tmdb_id": n, "title": f"Hero show {n}"} for n in range(1, 41)]

    monkeypatch.setattr(for_you.AnimeCatalogSearch, "search", anime)
    monkeypatch.setattr(for_you.MovieService, "search", movie_rows)
    monkeypatch.setattr(for_you.TVService, "search", shows)
    monkeypatch.setattr(for_you, "movie_connections", lambda db, user_id: CONNECTIONS)
    with _connect_client_db(client) as database:
        result = asyncio.run(for_you.search(database, user_id, "hero", "all"))
        # Installed apps reject a row with more than 30 cards.
        assert {row["key"]: len(row["cards"]) for row in result["rows"]} == {
            "anime": 24,
            "movies": 24,
            "tv": 24,
        }
        assert options == [{"trailers": True}]


@pytest.mark.parametrize(
    ("status", "says"), [("complete", "removed"), ("plex_removed", "removing")]
)
@pytest.mark.parametrize("listed", [True, False])
def test_a_deleted_title_is_not_in_the_library(client, monkeypatch, status, says, listed):
    """Whether AniList finds it as well or not."""
    _signup_and_login(client)
    user_id = _user_id(client)
    monkeypatch.setattr(for_you, "shared_catalog_search", search_routes.CatalogSearchBudget())
    with _connect_client_db(client) as database:
        monitor = _anime(database, user_id)
        ((_, kept),) = search_local_library(database, user_id, TITLE, "anime")
        assert kept["library_status"] == "tracking"
        _delete_files(database, user_id, monitor, status=status)

        async def anime(self, query):
            card = {"id": ANIME, "title": TITLE, "library_id": monitor, "library_present": False}
            return [card] if listed else []

        monkeypatch.setattr(for_you.AnimeCatalogSearch, "search", anime)
        ((_, card),) = search_local_library(database, user_id, TITLE, "anime")
        assert card["library_status"] == says
        result = asyncio.run(for_you.search(database, user_id, TITLE, "anime"))
        ((found,),) = [row["cards"] for row in result["rows"]]
        assert not found["owned"]
        assert found["can_request"] is (says == "removed")  # not while files are being deleted


def test_one_odd_answer_does_not_stop_the_anime_search_for_hours():
    results = PublicResults()
    results.pause(2_000_000_000)
    assert 0 < results.paused_for() <= 900


def test_native_search_ranks_an_acronym_by_synonym(client, monkeypatch):
    _signup_and_login(client)
    user_id = _user_id(client)
    monkeypatch.setattr(for_you, "shared_catalog_search", search_routes.CatalogSearchBudget())

    async def anime(self, query):
        return [
            {"id": 1, "title": "Unrelated Story"},
            {"id": 2, "title": "Sorcery Fight", "synonyms": ["JJK"]},
        ]

    monkeypatch.setattr(for_you.AnimeCatalogSearch, "search", anime)
    with _connect_client_db(client) as database:
        result = asyncio.run(for_you.search(database, user_id, "jjk", "anime"))
        assert [card["id"] for card in result["rows"][0]["cards"]] == ["2", "1"]
