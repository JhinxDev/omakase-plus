"""An anime found among the TV shows belongs to Anime, from the website and from the apps."""

from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest

from omakase.plus import (
    anime_shows,
    connections,
    direct,
    discover_hub,
    for_you,
    search_routes,
    tmdb,
)
from omakase.plus.movies import MovieConnections
from tests.plus.test_dashboard import (
    _connect_client_db,
    _csrf_token,
    _signup_and_login,
    _user_id,
)
from tests.plus.test_dashboard import client as client
from tests.plus.test_movies import run
from tests.plus.test_native_tv_test import LIBRARY_API, _anime_pass
from tests.plus.test_native_tv_test import system as system

SHOW = {
    "tmdb_id": 700,
    "title": "Example Mage",
    "original_name": "見本の魔術師",
    "anime": True,
    "first_air_date": "2023-01-06",
    "last_air_date": "2026-12-25",
}


def media(anilist_id, title, start, *, format="TV", sequels=(), native=None, **more):
    year, month, day = (int(part) for part in start.split("-")) if start else (None,) * 3
    return {
        "id": anilist_id,
        "title": {"romaji": title, "english": title, "native": native},
        "synonyms": [],
        "format": format,
        "status": "FINISHED",
        "episodes": 12,
        "season": "WINTER",
        "seasonYear": year,
        "startDate": {"year": year, "month": month, "day": day},
        "genres": ["Fantasy"],
        "nextAiringEpisode": None,
        "airingSchedule": {"nodes": []},
        "relations": {
            "edges": [
                {"relationType": "SEQUEL", "node": {"id": other, "format": "TV", "title": {}}}
                for other in sequels
            ]
        },
        **more,
    }


FIRST = media(9001, "Example Mage", "2023-01-06", sequels=(9002,), native="見本の魔術師")
SECOND = media(9002, "Example Mage II", "2026-10-02", sequels=(9003,))
THIRD = media(9003, "Example Mage III", "2027-10-01", status="NOT_YET_RELEASED")


@pytest.fixture
def anilist(monkeypatch):
    """AniList with the given titles. Returns the questions it was asked."""
    direct._MEDIA_CACHE.clear()
    asked = []

    def serve(*titles, search=None):
        by_id = {row["id"]: row for row in titles}

        def post(_query, variables):
            asked.append(variables)
            if "ids" in variables:
                rows = [by_id[one] for one in variables["ids"] if one in by_id]
            elif "search" in variables:
                rows = list(titles if search is None else search)
            else:
                return {"data": {"Media": by_id.get(variables.get("id"))}}
            return {"data": {"Page": {"media": rows}}}

        monkeypatch.setattr(direct, "_post", post)
        return asked

    yield serve
    direct._MEDIA_CACHE.clear()


@pytest.mark.parametrize(
    ("genres", "language", "expected"),
    [
        ([{"id": 16, "name": "Animation"}, {"id": 10759}], "ja", True),
        ([10759, 16], "ko", True),
        ([16], "zh", True),
        ([16], "en", False),  # an American cartoon
        ([18], "ja", False),  # a Japanese drama
        ([], "ja", False),
        (None, None, False),
    ],
)
def test_anime_is_animation_from_japan_china_or_korea(genres, language, expected):
    assert anime_shows.looks_like_anime(genres, language) is expected


def test_every_aired_season_is_found_and_the_next_one_is_not(anilist):
    asked = anilist(FIRST, SECOND, THIRD, search=[SECOND, FIRST])
    assert run(anime_shows.seasons(SHOW)) == (9001, 9002)
    assert asked == [{"search": "見本の魔術師"}, {"ids": [9003]}]
    # What was read is kept: requesting the seasons asks AniList nothing new.
    assert direct.resolve_direct_request("9002").title == "Example Mage II"
    assert len(asked) == 2


def test_a_film_between_two_seasons_is_followed_and_not_added(anilist):
    first = media(9001, "Example Mage", "2023-01-06", sequels=(9005,))
    film = media(9005, "Example Mage the Movie", "2024-04-01", format="MOVIE", sequels=(9002,))
    anilist(first, film, SECOND, THIRD, search=[first])
    assert run(anime_shows.seasons(SHOW)) == (9001, 9002)


def test_a_sequel_after_the_show_ended_is_another_show(anilist):
    anilist(FIRST, SECOND)
    assert run(anime_shows.seasons({**SHOW, "last_air_date": "2023-03-24"})) == (9001,)


@pytest.mark.parametrize(
    "other",
    [
        media(9001, "Example Mage", "2011-01-06"),  # an older show of the same name
        media(9001, "Another Mage", "2023-01-06"),
        media(9001, "Example Mage", "2023-01-06", format="OVA"),
        media(9001, "Example Mage", None),
    ],
)
def test_another_title_is_never_taken_for_the_show(anilist, other):
    anilist(other)
    assert run(anime_shows.seasons(SHOW)) == ()


@pytest.mark.parametrize(
    ("ours", "theirs"),
    [
        ("Hunter x Hunter", "HUNTER×HUNTER (2011)"),
        ("Naruto Shippūden", "Naruto: Shippuden"),
        ("Re:ZERO -Starting Life-", "Re: Zero ～Starting Life～"),
    ],
)
def test_names_are_the_same_whatever_their_signs(anilist, ours, theirs):
    anilist(media(9001, theirs, "2023-02-20"))
    assert run(anime_shows.seasons({**SHOW, "title": ours, "original_name": None})) == (9001,)


@pytest.mark.parametrize(
    ("first", "start", "expected"),
    [
        ("2027-07-03", "2027", (9001,)),  # only the year is known so far
        ("2027-07-03", None, (9001,)),
        (None, "2027-07-03", (9001,)),
        (None, None, (9001,)),
        ("2026-07-03", "2027", ()),
    ],
)
def test_an_anime_that_has_not_begun_is_found(anilist, first, start, expected):
    title = media(9001, "Example Mage", None, status="NOT_YET_RELEASED")
    if start:
        parts = [int(part) for part in start.split("-")] + [None, None]
        title["startDate"] = dict(zip(("year", "month", "day"), parts, strict=False))
    anilist(title)
    show = {**SHOW, "first_air_date": first, "last_air_date": None}
    assert run(anime_shows.seasons(show)) == expected


def test_a_season_that_is_only_announced_is_not_added(anilist):
    third = media(9003, "Example Mage III", "2026-01-01", status="NOT_YET_RELEASED")
    third["startDate"] = {"year": 2026, "month": None, "day": None}
    anilist(FIRST, SECOND, third)
    assert run(anime_shows.seasons(SHOW)) == (9001, 9002)


def test_seasons_that_point_at_each_other_end(anilist):
    anilist(FIRST, media(9002, "Example Mage II", "2026-10-02", sequels=(9001, 9002)))
    assert run(anime_shows.seasons(SHOW)) == (9001, 9002)


@pytest.mark.parametrize(
    "answer",
    [
        ValueError("paused"),
        {"data": None},
        {"errors": []},
        {"data": {"Page": {"media": None}}},
    ],
)
def test_no_answer_is_never_no_anime(monkeypatch, answer):
    monkeypatch.setattr(
        direct,
        "_post",
        Mock(side_effect=answer) if isinstance(answer, Exception) else Mock(return_value=answer),
    )
    with pytest.raises(anime_shows.AniListUnavailable):
        run(anime_shows.seasons(SHOW))


@pytest.fixture
def requesting(client, monkeypatch, anilist):
    """A signed-in user with local storage and Sonarr, where the TV catalog has the show."""
    _signup_and_login(client)
    sonarr = Mock(request_series=AsyncMock())
    monkeypatch.setattr(for_you.connections, "sonarr_client_for_user", lambda *_: sonarr)
    monkeypatch.setattr(for_you.playback_providers, "select", lambda *_: Mock(local_route=True))
    monkeypatch.setattr(for_you.tv_provider_requests, "refresh", AsyncMock())
    monkeypatch.setattr(for_you.connections, "only_shows_are_fetched", lambda *_: False)
    monkeypatch.setattr(for_you.TVService, "_metadata_tv", AsyncMock(return_value=dict(SHOW)))
    return sonarr


def _rows(client, sql):
    with _connect_client_db(client) as db:
        return [tuple(row) for row in db.execute(sql)]


_REQUESTS = "SELECT kind,title_id FROM for_you_requests ORDER BY title_id"


def test_requesting_an_anime_as_a_tv_show_adds_its_seasons_to_anime(
    client, requesting, anilist, monkeypatch
):
    anilist(FIRST, SECOND, THIRD)
    form = {"kind": "tv", "title_id": "700", "next": "/plus/tv/700"}
    for _ in range(2):  # a second click changes nothing
        response = client.post(
            "/plus/discover/requests/submit",
            data={**form, "csrf_token": _csrf_token(client)},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers["location"] == "/plus/requests?notice=anime"
    assert _rows(client, _REQUESTS) == [("anime", 9001), ("anime", 9002)]
    assert _rows(client, "SELECT anilist_id,active FROM media_monitors ORDER BY 1") == [
        (9001, 1),
        (9002, 1),
    ]
    assert _rows(client, "SELECT count(*) FROM tv_catalog") == [(0,)]
    requesting.request_series.assert_not_awaited()
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    page = client.get("/plus/requests?notice=anime").text
    assert "This show is an anime, so it was added to Anime." in page


def test_when_anilist_is_silent_nothing_goes_to_tv(client, requesting, monkeypatch):
    monkeypatch.setattr(direct, "_post", Mock(side_effect=ValueError("paused")))
    with _connect_client_db(client) as db:
        with pytest.raises(for_you.ForYouError, match="This show is an anime") as error:
            run(for_you.submit_request(db, _user_id(client), "tv", "700"))
    assert error.value.status == 503
    assert _rows(client, _REQUESTS) == []
    requesting.request_series.assert_not_awaited()


def test_a_show_that_anilist_does_not_have_stays_a_tv_show(client, requesting, anilist):
    anilist()
    with _connect_client_db(client) as db:
        status = run(for_you.submit_request(db, _user_id(client), "tv", "700"))
    assert status["kind"] == "tv"
    assert _rows(client, _REQUESTS) == [("tv", 700)]
    requesting.request_series.assert_awaited_once_with(700, search=True)


def test_without_a_download_service_for_anime_it_stays_a_tv_show(
    client, requesting, anilist, monkeypatch
):
    asked = anilist(FIRST, SECOND)
    monkeypatch.setattr(for_you.connections, "only_shows_are_fetched", lambda *_: True)
    with _connect_client_db(client) as db:
        assert run(for_you.submit_request(db, _user_id(client), "tv", "700"))["kind"] == "tv"
    assert asked == []
    requesting.request_series.assert_awaited_once_with(700, search=True)


@pytest.mark.parametrize(
    ("connected", "expected"),
    [
        ((), False),
        (("sonarr",), True),
        (("riven",), True),
        (("sonarr", "qbittorrent"), False),
        (("sonarr", "realdebrid"), False),
        (("riven", "realdebrid"), False),
        (("qbittorrent",), False),
    ],
)
def test_who_downloads_only_shows(monkeypatch, connected, expected):
    targets = {name: {} for name in connected if name in {"sonarr", "qbittorrent"}}
    monkeypatch.setattr(connections, "local_transfer_targets", lambda *_: targets)
    monkeypatch.setattr(
        connections,
        "_saved",
        lambda _db, _user, key: key == "realdebrid_api_key" and "realdebrid" in connected,
    )
    monkeypatch.setenv("OMAKASE_TV_REQUEST_RIVEN", "1" if "riven" in connected else "")
    assert connections.only_shows_are_fetched(None, 1) is expected


def test_an_anime_that_is_a_tv_request_already_is_left_there(client, requesting, anilist):
    asked = anilist(FIRST, SECOND)
    user_id = _user_id(client)
    with _connect_client_db(client) as db:
        db.execute(
            "INSERT INTO for_you_requests (user_id,kind,title_id,title) VALUES (?,'tv','700','x')",
            (user_id,),
        )
        db.commit()
        assert run(for_you.submit_request(db, user_id, "tv", "700"))["kind"] == "tv"
    assert asked == [] and _rows(client, _REQUESTS) == [("tv", 700)]


def test_a_season_that_could_not_be_added_is_named(client, requesting, anilist, monkeypatch):
    anilist(FIRST, SECOND)
    enroll = for_you._enroll_anime

    def only_the_first(db, user_id, target):
        if target.anilist_id == 9002:
            raise ValueError
        enroll(db, user_id, target)

    monkeypatch.setattr(for_you, "_enroll_anime", only_the_first)
    with _connect_client_db(client) as db:
        with pytest.raises(for_you.ForYouError, match="1 of its 2 seasons were added to Anime"):
            run(for_you.submit_request(db, _user_id(client), "tv", "700"))
    assert _rows(client, _REQUESTS) == [("anime", 9001)]


def test_the_apps_get_an_answer_about_the_title_they_asked_for(system, monkeypatch):
    native = _anime_pass(system, monkeypatch)[0]
    # They drop an answer whose identity is not the kind and ID that they sent.
    saved = {
        "identity": "anime:9001",
        "kind": "anime",
        "title_id": "9001",
        "title": "Example Mage",
        "state": "requested",
        "label": "Requested",
        "detail": "Queued for the next scheduled anime media check.",
        "can_check": True,
    }
    monkeypatch.setattr(for_you, "submit_request", AsyncMock(return_value=saved))
    answer = native.post(
        LIBRARY_API + "/for-you/request", json={"kind": "tv", "title_id": "700"}
    ).json()
    assert (answer["identity"], answer["kind"], answer["title_id"]) == ("tv:700", "tv", "700")
    assert answer["title"] == "Example Mage" and answer["can_check"] is False


def _tv_card(tmdb_id, title, **more):
    return {"tmdb_id": tmdb_id, "title": title, "year": 2023, "anime": False, **more}


def test_an_anime_is_found_once_when_searching_everything(client, monkeypatch):
    _signup_and_login(client)
    monkeypatch.setattr(for_you, "shared_catalog_search", search_routes.CatalogSearchBudget())
    anime = [{"id": 9001, "title": "Example Mage", "aliases": ["Mihon no Majutsushi"]}]
    shows = [
        _tv_card(700, "Example mage!", anime=True),
        _tv_card(701, "Example Mage"),  # a live action show of the same name
        _tv_card(702, "Example Mage Academy", anime=True),  # not among the anime results
    ]
    monkeypatch.setattr(for_you.AnimeCatalogSearch, "search", AsyncMock(return_value=anime))
    monkeypatch.setattr(for_you.TVService, "search", AsyncMock(return_value=shows))
    monkeypatch.setattr(for_you.MovieService, "search", AsyncMock(return_value=[]))
    with _connect_client_db(client) as db:
        found = run(for_you.search(db, _user_id(client), "Example Mage", "all"))
        rows = {row["key"]: [card["id"] for card in row["cards"]] for row in found["rows"]}
        assert rows["anime"] == ["9001"] and sorted(rows["tv"]) == ["701", "702"]
        only_tv = run(for_you.search(db, _user_id(client), "Example Mage", "tv"))
    formats = {card["id"]: card["format"] for card in only_tv["rows"][0]["cards"]}
    assert formats == {"700": "Anime series", "701": "TV show", "702": "Anime series"}


def test_the_search_page_shows_it_once_also_after_a_typo(client, monkeypatch):
    _signup_and_login(client)
    anime = [{"id": 9001, "title": "Example Shippuden", "url": "/plus/catalog/anime/9001"}]
    shows = [_tv_card(700, "Example Shippuden", anime=True)]
    monkeypatch.setattr(search_routes.AnimeCatalogSearch, "search", AsyncMock(return_value=anime))
    monkeypatch.setattr(search_routes.TVService, "search", AsyncMock(return_value=shows))
    monkeypatch.setattr(search_routes.MovieService, "search", AsyncMock(return_value=[]))
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    # The double letter makes an empty list search once more without it.
    page = client.get("/plus/search?q=Example+Shippuden").text
    assert "/plus/catalog/anime/9001" in page and "/plus/tv/700" not in page


def test_a_show_in_the_tv_library_stays_findable():
    anime = [{"title": "Example Mage", "synonyms": ["見本の魔術師"]}]
    shows = [
        {"id": "700", "title": "Example Mage", "anime": True},
        {"id": "703", "title": "Beispiel", "aliases": ["見本の魔術師"], "anime": True},
    ]
    assert anime_shows.without_twins(shows, anime, {"700"}) == shows[:1]
    assert anime_shows.without_twins(shows, [], ()) == shows


def test_discover_shows_no_anime_among_the_tv_shows(client, monkeypatch):
    _signup_and_login(client)
    user_id = _user_id(client)
    discover_hub._screen_rows.clear()
    discover_hub._similar_cache.clear()
    kinds = [([16, 10759], "ja"), ([16], "en"), ([18], "ja"), ([16], "ko")]

    async def rows(_self, _service, _path, *, params=None):
        return {
            "results": [
                {
                    "id": 7100 + index,
                    "name": f"Sample Show {index}",
                    "posterPath": f"/show{index}.jpg",
                    "firstAirDate": "2024-01-01",
                    "voteAverage": 8.2,
                    "genreIds": genres,
                    "originalLanguage": language,
                    "overview": "A sample.",
                }
                for index, (genres, language) in enumerate(kinds)
            ]
        }

    monkeypatch.setattr(discover_hub.MovieService, "_json", rows)
    monkeypatch.setattr(
        discover_hub,
        "movie_connections",
        lambda *_: MovieConnections(
            enabled=True,
            riven_url="http://riven.invalid",
            riven_api_key="fixture",
            seerr_url="http://seerr.invalid",
            seerr_api_key="fixture",
            plex_url="http://plex.invalid",
            plex_token="fixture",
        ),
    )
    page = client.get("/plus/discover/rows?kind=tv").text
    with _connect_client_db(client) as db:
        similar = run(discover_hub.similar_titles(db, user_id, "tv", "7000"))
    assert [index for index in range(4) if f"Sample Show {index}" in page] == [1, 2]
    assert [card["id"] for card in similar] == [7101, 7102]


def test_tmdb_says_where_a_show_is_from_and_when_it_ran():
    detail = tmdb._normalize_tv_detail(
        {
            "id": 700,
            "name": "Example Mage",
            "original_name": "見本の魔術師",
            "original_language": "ja",
            "first_air_date": "2023-01-06",
            "last_air_date": "2026-12-25",
            "genres": [{"id": 16, "name": "Animation"}],
        }
    )
    assert detail["originalLanguage"] == "ja" and detail["lastAirDate"] == "2026-12-25"
