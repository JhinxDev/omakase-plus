import asyncio
import json
import sqlite3

import httpx
import pytest

from omakase.plus.catalog_search import AnimeCatalogSearch, CatalogSearchError, PublicResults
from omakase.plus.db import run_migrations
from omakase.plus.secrets import store_secret


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    run_migrations(conn)
    conn.execute("INSERT INTO users (id,email,password_hash) VALUES (1,'one@example.test','hash')")
    conn.execute("INSERT INTO users (id,email,password_hash) VALUES (2,'two@example.test','hash')")
    yield conn
    conn.close()


def _pages(best, popular=(), **extra):
    """AniList's answer to the two aliased result pages of one search."""
    return {"data": {**extra, "best": {"media": list(best)}, "popular": {"media": list(popular)}}}


def test_search_fixed_origin_and_no_side_effect(db):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json=_pages(
                [
                    {
                        "id": 21,
                        "title": {"english": "One Piece"},
                        "episodes": 1100,
                        "mediaListEntry": {"status": "COMPLETED", "progress": 100, "score": 9},
                    }
                ]
            ),
        )

    cards = asyncio.run(
        AnimeCatalogSearch(db, 1, transport=httpx.MockTransport(handler)).search("One")
    )
    assert cards[0]["title"] == "One Piece"
    assert cards[0]["url"] == "/plus/catalog/anime/21"
    assert calls[0].url == httpx.URL("https://graphql.anilist.co")
    assert db.execute("SELECT count(*) FROM media_monitors").fetchone()[0] == 0


@pytest.mark.parametrize("q", ["", "a", "a" * 121])
def test_invalid_queries_never_call_network(db, q):
    def handler(request):
        raise AssertionError("invalid query reached network")

    with pytest.raises(CatalogSearchError):
        asyncio.run(AnimeCatalogSearch(db, 1, transport=httpx.MockTransport(handler)).search(q))


def test_safe_plaintext_details_and_exact_id(db):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "data": {
                    "Media": {
                        "id": 21,
                        "title": {"english": "One Piece"},
                        "description": "<b>Adventure</b><script>bad</script>",
                        "genres": ["Adventure"],
                        "episodes": 1100,
                    }
                }
            },
        )

    card = asyncio.run(AnimeCatalogSearch(db, 1, transport=httpx.MockTransport(handler)).detail(21))
    assert "<" not in card["description"]
    assert card["watch_status"] == "unknown"


def test_mismatched_detail_identity_rejected(db):
    transport = httpx.MockTransport(
        lambda r: httpx.Response(
            200, json={"data": {"Media": {"id": 99, "title": {"english": "Wrong"}}}}
        )
    )
    with pytest.raises(CatalogSearchError):
        asyncio.run(AnimeCatalogSearch(db, 1, transport=transport).detail(21))


def test_rate_limit_preserved_without_retry(db):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "123"})

    with pytest.raises(CatalogSearchError) as error:
        asyncio.run(AnimeCatalogSearch(db, 1, transport=httpx.MockTransport(handler)).search("one"))
    assert error.value.retry_after == 123
    assert len(calls) == 1


def _media(media_id=21, **extra):
    return {
        "id": media_id,
        "type": "ANIME",
        "title": {"english": "One Piece"},
        "episodes": 1100,
        "seasonYear": 1999,
        "format": "TV",
        **extra,
    }


def test_anonymous_remote_list_fields_are_ignored_and_query_is_read_only(db):
    calls = []

    def native(request):
        calls.append(request)
        payload = json.loads(request.content)
        assert payload["variables"]["search"] == "One Piece"
        assert "mutation" not in payload["query"]
        assert "mediaListEntry" not in payload["query"]
        assert "authorization" not in request.headers
        entry = {"status": "COMPLETED", "score": 9, "progress": 1100}
        return httpx.Response(200, json=_pages([_media(mediaListEntry=entry)]))

    card = asyncio.run(
        AnimeCatalogSearch(db, 1, transport=httpx.MockTransport(native)).search("One Piece")
    )[0]
    assert card["watch_status"] == "unknown" and card["rating"] is None and card["progress"] is None
    assert card["poster_url"] == "/plus/media/21/poster"
    assert len(calls) == 1


def test_oauth_watch_fields_require_exact_media_and_authenticated_viewer_binding(db):
    store_secret(db, 1, "anilist_oauth_token", "owner-oauth-secret")
    calls = []

    def native(request):
        calls.append(request)
        payload = json.loads(request.content)
        assert request.headers["Authorization"] == "Bearer owner-oauth-secret"
        assert "POINT_10_DECIMAL" in payload["query"]
        return httpx.Response(
            200,
            json={
                "data": {
                    "Viewer": {"id": 900},
                    "Media": _media(
                        mediaListEntry={
                            "mediaId": 21,
                            "userId": 900,
                            "status": "CURRENT",
                            "progress": 100,
                            "score": 8.5,
                        }
                    ),
                }
            },
        )

    card = asyncio.run(AnimeCatalogSearch(db, 1, transport=httpx.MockTransport(native)).detail(21))
    assert card["watch_status"] == "watching" and card["progress"] == 100 and card["rating"] == 8.5
    assert "owner-oauth-secret" not in str(card)


@pytest.mark.parametrize("entry", [{"mediaId": 99, "userId": 900}, {"mediaId": 21, "userId": 901}])
def test_private_identity_mismatch_is_not_presented_as_watch_history(db, entry):
    store_secret(db, 1, "anilist_oauth_token", "owner-oauth-secret")
    entry.update(status="COMPLETED", progress=1100, score=10)
    native = httpx.MockTransport(
        lambda request: httpx.Response(
            200, json={"data": {"Viewer": {"id": 900}, "Media": _media(mediaListEntry=entry)}}
        )
    )
    card = asyncio.run(AnimeCatalogSearch(db, 1, transport=native).detail(21))
    assert card["watch_status"] == "unknown" and card["rating"] is None


def test_remote_private_state_is_not_cached_across_users(db):
    store_secret(db, 1, "anilist_oauth_token", "first-user-secret")

    def native(request):
        entry = {"mediaId": 21, "userId": 900, "status": "COMPLETED", "progress": 1100, "score": 10}
        return httpx.Response(200, json=_pages([_media(mediaListEntry=entry)], Viewer={"id": 900}))

    transport = httpx.MockTransport(native)
    first = asyncio.run(AnimeCatalogSearch(db, 1, transport=transport).search("one"))[0]
    other = asyncio.run(AnimeCatalogSearch(db, 2, transport=transport).search("one"))[0]
    assert first["watch_status"] == "completed"
    assert other["watch_status"] == "unknown" and other["rating"] is None


def test_local_watch_projection_and_latest_score_override_remote_unknown(db):
    monitor = db.execute(
        "INSERT INTO media_monitors(user_id,anilist_id,title,expected_episodes) VALUES (1,21,'One Piece',1100)"
    ).lastrowid
    entry = db.execute(
        "INSERT INTO watch_entries(user_id,monitor_id,anilist_id,status,progress_episodes,episode_total,last_source,revision) VALUES (1,?,21,'watching',10,1100,'manual',1)",
        (monitor,),
    ).lastrowid
    db.execute(
        "INSERT INTO watch_events(watch_entry_id,user_id,source,event_key,kind,episode,confidence,disposition,observed_at,score_ten) VALUES (?,1,'manual','manual:scored','completed',10,'manual','accepted','2026-10-27T18:00:00Z',8)",
        (entry,),
    )
    native = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": {"Media": _media()}})
    )
    card = asyncio.run(AnimeCatalogSearch(db, 1, transport=native).detail(21))
    assert card["watch_status"] == "watching" and card["progress"] == 10 and card["rating"] == 8
    assert card["library_id"] == monitor and card["library_status"] == "tracking"


def test_delivery_only_monitor_does_not_infer_any_watch_state(db):
    db.execute(
        "INSERT INTO media_monitors(user_id,anilist_id,title,last_result) VALUES (1,21,'One Piece','completed')"
    )
    native = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": {"Media": _media()}})
    )
    card = asyncio.run(AnimeCatalogSearch(db, 1, transport=native).detail(21))
    assert card["library_id"] is not None
    assert card["watch_status"] == "unknown"


@pytest.mark.parametrize("body", [b"x" * 524289, b"not-json"], ids=["oversized", "malformed-json"])
def test_response_boundedness_and_malformed_json_are_safe(db, body):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body))
    with pytest.raises(CatalogSearchError) as error:
        asyncio.run(AnimeCatalogSearch(db, 1, transport=transport).search("one"))
    assert "not-json" not in str(error.value)


def test_suggestions_are_bounded_and_duplicate_identities_are_not_repeated(db):
    rows = [_media(), _media()]
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json=_pages(rows, popular=rows))
    )
    assert len(asyncio.run(AnimeCatalogSearch(db, 1, transport=transport).search("one"))) == 1
    rows[:] = [_media(index) for index in range(1, 27)]
    with pytest.raises(CatalogSearchError):
        asyncio.run(AnimeCatalogSearch(db, 1, transport=transport).search("one"))


def test_description_drops_executable_tags_and_keeps_plain_text(db):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "data": {
                    "Media": _media(
                        description="<p>Good <b>story</b>.</p><script>private()</script><style>bad</style>"
                    )
                }
            },
        )
    )
    card = asyncio.run(AnimeCatalogSearch(db, 1, transport=transport).detail(21))
    assert "Good story." in card["description"]
    assert not any(value in card["description"] for value in ("<", ">", "private()", "bad"))


@pytest.mark.parametrize("start_date", ["not-a-date", [], 7])
def test_malformed_nested_metadata_returns_a_safe_error(db, start_date):
    row = _media(startDate=start_date)
    row.pop("seasonYear", None)
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": {"Media": row}})
    )
    with pytest.raises(CatalogSearchError):
        asyncio.run(AnimeCatalogSearch(db, 1, transport=transport).detail(21))


def test_partial_private_history_failure_keeps_public_metadata_with_unknown_history(db):
    store_secret(db, 1, "anilist_oauth_token", "private-user-secret")
    calls = []

    def native(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "data": {"Media": _media(), "Viewer": None},
                "errors": [
                    {
                        "message": "private-user-secret must not be returned",
                        "status": 401,
                        "path": ["Viewer"],
                    }
                ],
            },
        )

    card = asyncio.run(AnimeCatalogSearch(db, 1, transport=httpx.MockTransport(native)).detail(21))
    assert card["title"] == "One Piece" and card["watch_status"] == "unknown"
    assert len(calls) == 1 and "private-user-secret" not in str(card)


def test_graphql_rate_limit_preserves_retry_after_without_loop(db):
    calls = []

    def native(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"data": None, "errors": [{"status": 429, "message": "private details"}]},
            headers={"Retry-After": "150"},
        )

    with pytest.raises(CatalogSearchError) as error:
        asyncio.run(AnimeCatalogSearch(db, 1, transport=httpx.MockTransport(native)).search("one"))
    assert error.value.code == "rate_limited" and error.value.retry_after == 150
    assert len(calls) == 1


def _show(media_id, title, popularity=0, synonyms=(), **extra):
    return {
        "id": media_id,
        "type": "ANIME",
        "title": {"english": title},
        "popularity": popularity,
        "synonyms": list(synonyms),
        **extra,
    }


class _AniList:
    """A synthetic AniList that counts requests and can be told to fail."""

    def __init__(self, best=(), popular=(), viewer=None):
        self.best, self.popular, self.viewer = list(best), list(popular), viewer
        self.calls: list = []
        self.fail: str | None = None
        self.transport = httpx.MockTransport(self)

    def __call__(self, request):
        self.calls.append(request)
        if self.fail == "timeout":
            raise httpx.ReadTimeout("synthetic", request=request)
        if self.fail == "transport_error":
            raise httpx.ConnectError("synthetic", request=request)
        if self.fail == "unavailable":
            return httpx.Response(503)
        if self.fail == "rate_limited":
            return httpx.Response(429, headers={"Retry-After": "90"})
        extra = {"Viewer": self.viewer} if self.viewer else {}
        return httpx.Response(200, json=_pages(self.best, self.popular, **extra))


def _search(db, native, query, user_id=1, cache=None, **options):
    catalog = AnimeCatalogSearch(db, user_id, transport=native.transport, cache=cache)
    return asyncio.run(catalog.search(query, **options))


def _clocked_cache():
    now = [1000.0]
    return PublicResults(clock=lambda: now[0]), now


def test_the_wide_banner_comes_with_the_same_request(db):
    banner = "https://s4.anilist.co/file/anilistcdn/media/anime/banner/21-synthetic.jpg"
    sent = []

    def handler(request):
        sent.append(json.loads(request.content)["query"])
        return httpx.Response(
            200,
            json=_pages(
                [
                    _media(21, bannerImage=banner),
                    _media(22, bannerImage="https://example.invalid/banner.jpg"),
                    _media(23),
                ]
            ),
        )

    cards = asyncio.run(
        AnimeCatalogSearch(db, 1, transport=httpx.MockTransport(handler)).search("piece")
    )
    assert {card["id"]: card["catalog_backdrop_url"] for card in cards} == {
        21: banner,
        22: None,
        23: None,
    }
    assert len(sent) == 1 and "bannerImage" in sent[0]


def test_one_request_asks_for_both_orders_and_merges_without_duplicates(db):
    native = _AniList(
        best=[_show(1, "Gundam Alpha", 10), _show(2, "Gundam Beta", 20)],
        popular=[_show(2, "Gundam Beta", 20), _show(3, "Gundam Gamma", 30)],
    )
    cards = _search(db, native, "gundam")
    assert [card["id"] for card in cards] == [3, 2, 1]
    assert len(native.calls) == 1
    document = json.loads(native.calls[0].content)["query"]
    for alias, sort in (("best", "SEARCH_MATCH"), ("popular", "POPULARITY_DESC")):
        assert (
            f"{alias}: Page(page:1,perPage:25){{media(search:$search,type:ANIME,"
            f"isAdult:false,sort:{sort})"
        ) in document
    assert "popularity synonyms" in document and "mutation" not in document


def test_full_search_keeps_fifty_and_suggestions_keep_eight(db):
    native = _AniList(
        best=[_show(n, f"Hero {n}", n) for n in range(1, 26)],
        popular=[_show(n, f"Hero {n}", n) for n in range(26, 51)],
    )
    assert len(_search(db, native, "hero")) == 50
    short = _search(db, native, "hero", suggestions=True)
    assert [card["id"] for card in short] == list(range(50, 42, -1))


def test_a_popular_show_comes_before_obscure_ones_and_an_exact_title_first(db):
    native = _AniList(
        best=[
            _show(1, "Titan Maximum", 900),
            _show(2, "Attack on Titan", 1_000_000),
            _show(3, "Little Titans Club", 50),
            _show(4, "Titan", 5),
        ]
    )
    assert [card["id"] for card in _search(db, native, "titan")] == [4, 2, 1, 3]


def test_a_well_known_title_that_starts_with_the_query_leads(db):
    native = _AniList(
        best=[_show(1, "The Great Piece Caper", 400_000), _show(2, "Piece of Cake", 200_000)]
    )
    assert [card["id"] for card in _search(db, native, "piece")] == [2, 1]


@pytest.mark.parametrize("query", ["aot", "AoT"])
def test_an_acronym_puts_the_main_show_first_not_its_tagged_spin_off(db, query):
    native = _AniList(
        best=[
            _show(1, "Giant Parody", 7_000, ["AoT"]),
            _show(2, "Chaotic Days", 80_000),
            _show(3, "Attack on Titan Season 2", 700_000, ["AoT 2"]),
            _show(4, "Attack on Titan", 1_000_000, ["SnK", "AoT"]),
        ]
    )
    ids = [card["id"] for card in _search(db, native, query)]
    assert ids[:2] == [4, 3] and sorted(ids) == [1, 2, 3, 4]
    assert len(native.calls) == 1


def test_symbols_and_other_scripts_do_not_make_a_title_the_exact_one(db):
    native = _AniList(
        best=[
            _show(1, "Turn A Gundam", 20_000, ["∀ Gundam"]),
            _show(2, "機動戦士Gundam", 100),
            _show(3, "Mobile Suit Gundam", 50_000),
        ]
    )
    assert [card["id"] for card in _search(db, native, "gundam")] == [3, 1, 2]


def test_one_malformed_row_is_left_out_and_only_all_malformed_is_an_error(db):
    bad = [_show(5, "Bad Year", seasonYear="soon"), {"id": 0}, None, "row"]
    native = _AniList(best=[*bad, _show(6, "Good Row", synonyms=[7, "x" * 201])])
    assert [card["id"] for card in _search(db, native, "row")] == [6]
    with pytest.raises(CatalogSearchError) as error:
        _search(db, _AniList(best=bad), "row")
    assert error.value.code == "invalid_response"


def test_public_results_are_shared_and_never_carry_private_state(db):
    store_secret(db, 1, "anilist_oauth_token", "first-user-secret")
    store_secret(db, 2, "anilist_oauth_token", "second-user-secret")
    entry = {"mediaId": 21, "userId": 900, "status": "COMPLETED", "progress": 1100, "score": 10}
    native = _AniList(best=[_show(21, "One Piece", mediaListEntry=entry)], viewer={"id": 900})
    cache = PublicResults()

    first = _search(db, native, "One Piece", user_id=1, cache=cache)[0]
    assert first["watch_status"] == "completed" and first["rating"] == 10
    assert native.calls[0].headers["Authorization"] == "Bearer first-user-secret"

    # A second signed-in viewer's dropdown is answered from the cache, without any token.
    other = _search(db, native, "  one   PIECE ", user_id=2, cache=cache, suggestions=True)[0]
    assert other["watch_status"] == "unknown"
    assert other["rating"] is None and other["progress"] is None
    assert len(native.calls) == 1
    stored = repr(list(cache._entries.values()))
    for private in ("mediaListEntry", "watch_status", "rating", "progress", "userId", "Viewer"):
        assert private not in stored


def test_suggestions_never_send_the_token(db):
    store_secret(db, 1, "anilist_oauth_token", "first-user-secret")
    native = _AniList(best=[_show(21, "One Piece")])
    _search(db, native, "one piece", suggestions=True)
    assert "authorization" not in native.calls[0].headers
    assert "mediaListEntry" not in json.loads(native.calls[0].content)["query"]


def test_public_results_stay_fresh_for_ten_minutes(db):
    native = _AniList(best=[_show(21, "One Piece")])
    cache, now = _clocked_cache()
    _search(db, native, "one piece", cache=cache)
    now[0] += 599
    _search(db, native, "one piece", cache=cache)
    assert len(native.calls) == 1
    now[0] += 2
    _search(db, native, "one piece", cache=cache)
    assert len(native.calls) == 2


def test_public_results_are_bounded(db):
    cache = PublicResults()
    for number in range(140):
        cache.put(("search", str(number)), [])
    assert len(cache._entries) == 128
    assert cache.get(("search", "0"), 600) is None
    assert cache.get(("search", "139"), 600) == []


@pytest.mark.parametrize("failure", ["rate_limited", "timeout", "transport_error", "unavailable"])
def test_signed_in_search_falls_back_to_public_results_for_an_hour(db, failure):
    store_secret(db, 1, "anilist_oauth_token", "first-user-secret")
    db.execute(
        "INSERT INTO media_monitors(user_id,anilist_id,title,expected_episodes) VALUES (1,21,'One Piece',1100)"
    )
    native = _AniList(best=[_show(21, "One Piece")])
    cache, now = _clocked_cache()
    _search(db, native, "one piece", cache=cache)

    now[0] += 3599
    native.fail = failure
    card = _search(db, native, "one piece", cache=cache)[0]
    assert card["id"] == 21 and card["library_status"] == "tracking"
    assert len(native.calls) == 2

    now[0] += 3600
    with pytest.raises(CatalogSearchError) as error:
        _search(db, native, "one piece", cache=cache)
    assert error.value.code == failure


def test_a_pause_stops_requests_until_it_ends(db):
    native = _AniList(best=[_show(21, "One Piece")])
    cache, now = _clocked_cache()
    _search(db, native, "one piece", cache=cache)
    native.fail = "rate_limited"
    with pytest.raises(CatalogSearchError):
        _search(db, native, "naruto", cache=cache)
    assert len(native.calls) == 2

    native.fail = None
    now[0] += 30
    with pytest.raises(CatalogSearchError) as error:
        _search(db, native, "bleach", cache=cache)
    assert error.value.code == "rate_limited" and error.value.retry_after == 60
    catalog = AnimeCatalogSearch(db, 1, transport=native.transport, cache=cache)
    assert [card["id"] for card in asyncio.run(catalog.cached("one piece"))] == [21]
    with pytest.raises(CatalogSearchError):
        asyncio.run(catalog.cached("bleach"))
    assert len(native.calls) == 2

    now[0] += 60
    _search(db, native, "bleach", cache=cache)
    assert len(native.calls) == 3
