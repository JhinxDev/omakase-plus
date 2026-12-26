"""A master key that cannot read the saved values: pages stay up and the cause is said once.

The real app is started, not a router in isolation, because the failure this file
guards against appeared on every signed-in page of an otherwise healthy server.
Reading a page must also never change what is stored: the original key may come back.
"""

from __future__ import annotations

import html
import importlib
import logging
import re
import sys
from collections import OrderedDict

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from omakase.plus import households
from omakase.plus.auth import create_session
from omakase.plus.master_key import PAUSED_REASON
from omakase.plus.media_store import upsert_asset
from omakase.plus.secrets import WRONG_KEY, delete_secret, store_secret
from tests.plus.master_key_fixture import (
    MONITOR,
    NEW_KEY,
    OLD_KEY,
    OTHER,
    OWNER,
    PRIVATE_VALUES,
    SAVED,
    add_accounts,
    add_titles,
    block_network,
    ciphertext,
    open_database,
    pass_connection_checks,
    save,
    use_key,
)

FEATURES = {
    "OMAKASE_PLUS_PRIVATE": "true",
    "OMAKASE_PLUS_HOUSEHOLDS_ENABLED": "true",
    "OMAKASE_PLUS_LANGUAGE_SETTINGS_ENABLED": "true",
    "OMAKASE_PLUS_WEB_PLAYER_ENABLED": "true",
    "OMAKASE_PLUS_MOVIE_CLEANUP_ENABLED": "true",
    "OMAKASE_PLUS_APPLE_TV_WATCH_ENABLED": "true",
    "OMAKASE_NATIVE_TV_TEST": "1",
    "OMAKASE_NATIVE_TV_LIBRARY": "1",
    "OMAKASE_NATIVE_TV_ORIGIN": "https://testserver",
    "OMAKASE_ALLOW_PRIVATE_CATALOG_URLS": "true",
    "OMAKASE_REQUEST_SEARCH": "true",
    "OMAKASE_REQUEST_ACQUIRE": "true",
    "OMAKASE_TV_REQUEST_RIVEN": "true",
    "OMAKASE_LIBRARY_MANIFEST_TOKEN": "synthetic-manifest-token-" + "0" * 32,
    "OMAKASE_UPDATE_CHECKS": "false",
    "ANILIST_CLIENT_ID": "synthetic-client",
    "ANILIST_CLIENT_SECRET": "synthetic-client-secret",
}
NOTICE = "Saved settings can't be read"
MAIN_PAGES = (
    "/plus/home",
    "/plus/library",
    "/plus/watchlist",
    "/plus/discover",
    "/plus/activity",
    "/plus/settings",
    "/plus/settings/connections",
)
DETAIL_PAGES = (
    f"/plus/library/{MONITOR[OWNER]}",
    f"/plus/library/{MONITOR[OWNER]}/remove",
    "/plus/movies/tt0000001",
    "/plus/movies/tt0000001/remove",
    "/plus/movies/tt0000001/request-status",
    "/plus/tv/22",
    "/plus/tv/22/remove",
    "/plus/requests/movie/tt0000001",
    "/plus/catalog/anime/151807",
    "/plus/similar/anime/151807",
    "/plus/similar/movie/tt0000001",
)


@pytest.fixture
def data(tmp_path, monkeypatch):
    """Two accounts: OWNER saved everything with the old key, OTHER with the new one."""
    block_network(monkeypatch)
    for name, value in FEATURES.items():
        monkeypatch.setenv(name, value)
    for name in ("OMAKASE_ALLOWED_HOSTS", "OMAKASE_PLUS_INVITE", "OMAKASE_CSRF_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OMAKASE_DATA_DIR", str(tmp_path))
    db = open_database(tmp_path)
    add_accounts(db)
    use_key(monkeypatch, NEW_KEY)
    save(db, OTHER, {"display_name": "Unaffected Viewer", "tmdb_api_key": "syn-other-key"})
    use_key(monkeypatch, OLD_KEY)
    save(db, OWNER, SAVED)
    pass_connection_checks(db, OWNER)
    add_titles(db, OWNER)
    yield db
    db.close()


class Browser:
    """One signed-in browser against a freshly started server."""

    def __init__(self, client, db):
        self.client, self.db = client, db

    def sign_in(self, user_id):
        self.client.cookies.set(
            "omakase_session",
            create_session(self.db, user_id),
            domain="testserver.local",
            path="/plus",
        )
        return self

    def get(self, path, accept="text/html"):
        return self.client.get(path, headers={"Accept": accept})

    def csrf_token(self):
        page = self.get("/plus/settings").text
        return re.search(r'name="csrf-token" content="(\w+)"', page)[1]

    def post(self, path, data=None):
        form = {"csrf_token": self.csrf_token(), **(data or {})}
        return self.client.post(path, data=form, headers={"Accept": "text/html"})


def forget_recent_reads(app):
    """Empty the per-account limits and caches that live in memory, as a real restart does."""
    for route in iter_route_contexts(app.routes):
        for cell in getattr(getattr(route, "endpoint", None), "__closure__", None) or ():
            if isinstance(cell.cell_contents, OrderedDict):
                cell.cell_contents.clear()


@pytest.fixture
def start(data, monkeypatch):
    """Start the real server with a given master key and sign one account in."""
    running = []
    server = sys.modules.get("omakase.web.server")

    def begin(key, user_id=OWNER, **options):
        use_key(monkeypatch, key, **options)
        sys.modules.pop("omakase.web.server", None)
        app = importlib.import_module("omakase.web.server").app
        forget_recent_reads(app)
        client = TestClient(
            app,
            base_url="https://testserver",
            follow_redirects=False,
            raise_server_exceptions=False,
        )
        client.__enter__()
        running.append(client)
        return Browser(client, data).sign_in(user_id)

    yield begin
    for client in running:
        client.__exit__(None, None, None)
    sys.modules.pop("omakase.web.server", None)
    if server is not None:
        sys.modules["omakase.web.server"] = server


def signed_in_paths(app):
    """Every GET route that needs no parameter, plus the detail pages of the seeded titles."""
    paths = {
        route.path
        for route in iter_route_contexts(app.routes)
        if route.path.startswith("/plus")
        and "{" not in route.path
        and "GET" in (getattr(route, "methods", None) or ())
    }
    assert len(paths) > 60, "the route list looks incomplete"
    return [*sorted(paths), *DETAIL_PAGES]


def problems(browser, paths, *, notices, normal=None):
    """Paths that fail, or that explain the key more or less often than they should.

    ``normal`` holds each path's status with the right key, which must not change either.
    """
    found = {}
    for path in paths:
        response = browser.get(path)
        status, page = response.status_code, html.unescape(response.text)
        whole_page = status == 200 and "<nav" in page
        if status >= 500 or (normal and status != normal[path]):
            found[path] = status
        elif whole_page and page.count(NOTICE) != notices:
            found[path] = f"{page.count(NOTICE)} notices"
    return found


@pytest.mark.parametrize("key", [NEW_KEY, None], ids=["other-key", "no-key"])
def test_every_page_works_and_says_why_once(start, data, key):
    browser = start(OLD_KEY)
    paths = signed_in_paths(browser.client.app)
    normal = {path: browser.get(path).status_code for path in paths}
    before = ciphertext(data)
    browser = start(key, production=key is None)
    assert problems(browser, paths, notices=1, normal=normal) == {}
    assert ciphertext(data) == before


def test_other_accounts_notice_nothing(start):
    browser = start(NEW_KEY, user_id=OTHER)
    paths = [path for path in signed_in_paths(browser.client.app) if path not in DETAIL_PAGES]
    assert problems(browser, paths, notices=0) == {}


def test_the_original_key_brings_everything_back(start, data):
    before = ciphertext(data)
    assert problems(start(NEW_KEY), MAIN_PAGES, notices=1) == {}
    browser = start(OLD_KEY)
    assert problems(browser, MAIN_PAGES, notices=0) == {}
    assert SAVED["display_name"] in browser.get("/plus/home").text
    assert ciphertext(data) == before


@pytest.mark.parametrize(
    ("key", "said"),
    [
        (OLD_KEY, "saved by 1 account"),  # the other account saved its settings with NEW_KEY
        (NEW_KEY, "saved by 1 account"),
        ("c" * 64, "saved by 2 accounts"),
    ],
    ids=["one", "the-other", "both"],
)
def test_the_server_log_warns_once_at_startup(start, caplog, key, said):
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        browser = start(key)
        browser.get("/plus/home")
    warnings = [message for message in caplog.messages if "OMAKASE_PLUS_MASTER_KEY" in message]
    assert len(warnings) == 1 and said in warnings[0]
    assert "@example.invalid" not in warnings[0]


@pytest.mark.parametrize("old_name", ["", "over"], ids=["seerr", "overseerr"])
def test_a_service_page_names_what_is_saved_but_unreadable(start, data, old_name):
    # Seerr was once called Overseerr, and older servers still have it saved that way.
    data.execute(
        "UPDATE user_secrets SET key_name=? || key_name WHERE key_name LIKE 'seerr%'", (old_name,)
    )
    data.commit()
    page = html.unescape(start(NEW_KEY).get("/plus/settings/connections").text)
    listed = re.search(r'<ul class="master-key-items".*?</ul>', page, re.S)[0]
    assert re.findall(r"<li>(.*?)</li>", listed)[:4] == ["Real-Debrid", "Plex", "Riven", "Seerr"]
    assert page.count("Saved, unreadable") == 9  # every service, none shown as "not connected"
    assert "Not connected" not in page
    assert not [value for value in PRIVATE_VALUES if value in page]


UNKNOWN = "Unconfirmed until your saved settings can be read"
NO_REMOVAL = "Copies can't be removed while saved settings can't be read."
# What each page says, and what it said while it took "unreadable" for "not set up".
WORDING = {
    "/plus/cloud": ("Real-Debrid connection is still saved", "Connect Real-Debrid to browse"),
    "/plus/library": ("Availability unconfirmed", "Plex inventory not synced yet"),
    "/plus/library?lifecycle=waiting": ("Synthetic Anime", "Missing 12 episodes"),
    f"/plus/library/{MONITOR[OWNER]}": (UNKNOWN, "Library evidence"),
    f"/plus/library/{MONITOR[OWNER]}/remove": (NO_REMOVAL, None),
    "/plus/movies": ("Settings > Connections explains what to do", "integration is disabled"),
    "/plus/movies/tt0000001": ("Omakase can check for a copy once", "Movie unavailable"),
    "/plus/movies/tt0000001/remove": (NO_REMOVAL, "could not be verified"),
    "/plus/tv": ("can't check which shows are available", "Sync collection from Plex"),
    "/plus/tv/22": (UNKNOWN, "Check in Plex"),
    "/plus/tv/22/remove": (NO_REMOVAL, "is available in local storage"),
    "/plus/tv?view=available": ("can't check which shows are available", "No shows confirmed"),
    "/plus/search?q=synthetic&kind=movies": (
        "Settings > Connections explains what to do",
        "Try again in a moment",
    ),
    "/plus/discover?mode=recommend": ("The saved AI key can't be read", "No AI is set up yet"),
    "/plus/health/overview": (
        "Saved, but this server cannot read it",
        "12 sources answered",
    ),
    "/plus/settings": ("Omakase does not switch to another source", "No media provider"),
    "/plus/settings/preferences": ("Manage the API key", "Add an API key"),
    "/plus/onboarding?step=1": ("Choose a path to replace it, or none to keep it", "checked"),
    "/plus/onboarding?step=3": ("Reconnect AniList", "Tracking optional"),
    "/plus/onboarding?step=4": ("Saved, unreadable", "Not set up:"),
}


def test_no_page_calls_a_saved_setting_missing(start, data):
    data.execute("DELETE FROM movie_requests")  # a request would show its own status instead
    upsert_asset(  # a copy that could be removed
        data, monitor_id=MONITOR[OWNER], torrent_hash="0" * 40, source_title="Synthetic Anime S01"
    )
    data.execute(
        "INSERT INTO media_catalog_health(user_id,catalog_kind,label,health_status,reason_code,"
        "detail,candidate_count,checked_at) VALUES(?,'prowlarr','Prowlarr','healthy','READY',"
        "'12 sources answered',12,'2026-12-01T12:00:00Z')",
        (OWNER,),
    )
    data.commit()
    browser = start(NEW_KEY)
    wrong = {}
    for path, (said, never) in WORDING.items():
        page = " ".join(html.unescape(browser.get(path).text).split())
        if said not in page:
            wrong[path] = f"does not say: {said}"
        elif never and never in page:
            wrong[path] = f"still says: {never}"
    assert wrong == {}


# What people with one source have saved, and which source they chose.
ACCOUNTS = {
    "realdebrid": {"tmdb_api_key", "realdebrid_api_key"},
    "local": {name for name in SAVED if name.startswith(("tmdb_", "qbit", "radarr_", "sonarr_"))},
    "plex": {name for name in SAVED if name.startswith(("plex_", "riven_", "seerr_"))},
}


@pytest.fixture
def account(data, tmp_path, monkeypatch):
    """Turn OWNER into someone who uses one source, with a request and a movie in progress."""

    def become(source):
        for name in SAVED.keys() - ACCOUNTS[source]:
            delete_secret(data, OWNER, name)
        store_secret(data, OWNER, "preferred_playback_provider", source)
        if source == "local":
            for name in ("LIBRARY", "IMPORT"):
                (tmp_path / name).mkdir()
                monkeypatch.setenv(f"OMAKASE_{name}_ROOT", str(tmp_path / name))
        for kind, title_id, title in (("tv", 22, "Show"), ("anime", 151807, "Anime")):
            data.execute(
                "INSERT INTO for_you_requests(user_id,kind,title_id,title) VALUES(?,?,?,?)",
                (OWNER, kind, title_id, f"Synthetic {title}"),
            )
        data.execute(
            "INSERT INTO movie_history(user_id,imdb_id,tmdb_id,status,status_source,created_at,"
            "updated_at) VALUES(?,'tt0000001',11,'watching','manual','2026-12-01','2026-12-01')",
            (OWNER,),
        )
        data.commit()

    return become


def words(browser, path):
    """The text of a page's own content, without the menus around it."""
    page = re.search(r"<main.*?</main>", browser.get(path).text, re.S)[0]
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


@pytest.mark.parametrize("source", ["realdebrid", "plex", "local"])
def test_saved_titles_stay_listed_while_their_copies_cannot_be_checked(
    start, data, account, source
):
    account(source)
    if source == "local":  # with a second source, nobody can say that local storage was chosen
        save(data, OWNER, {name: SAVED[name] for name in ("plex_url", "plex_token")})
    browser = start(NEW_KEY)
    for path, title in (
        ("/plus/library", "Synthetic Anime"),
        ("/plus/movies", "Synthetic Movie"),
        ("/plus/movies?view=watching", "Synthetic Movie"),
        ("/plus/tv", "Synthetic Show"),
    ):
        page = words(browser, path)
        assert title in page and "Availability unconfirmed" in page, path
    title_page = words(browser, f"/plus/library/{MONITOR[OWNER]}")
    assert "Clean-up waits until your saved settings can be read." in title_page
    assert "removed from Plex unless" not in title_page

    # What the person took off the list does not come back meanwhile, and a list with
    # nothing left to show says why instead of inviting them to start one.
    take_off_the_list(data)
    for path, title, said, never in (
        ("/plus/movies", "Synthetic Movie", "explains what to do", "Your next movie starts here"),
        ("/plus/tv", "Synthetic Show", "can't check which shows are", "Make room for a new"),
    ):
        page = words(browser, path)
        assert title not in page and said in page and never not in page, path


def take_off_the_list(db):
    """Remove the movie and the show from OWNER's own list, as their Remove button does."""
    personal = households.ensure_personal_library(db, user_id=OWNER)
    scope = households.resolve_scope(db, viewer_id=OWNER, library_id=personal)
    library = households.LibraryRepository(db, scope)
    for domain, title_id, title in (
        ("movie", "tt0000001", "Synthetic Movie"),
        ("tv", "22", "Synthetic Show"),
    ):
        library.remove_membership(library.add(domain=domain, canonical_id=title_id, title=title))


@pytest.mark.parametrize("key", [OLD_KEY, NEW_KEY], ids=["right-key", "other-key"])
@pytest.mark.parametrize("source", ["realdebrid", "plex"])
def test_watched_titles_stay_in_watched_after_leaving_the_list(start, data, account, source, key):
    account(source)
    data.execute("UPDATE movie_history SET status='completed'")
    data.execute(
        "UPDATE tv_catalog SET metadata_json=json_set(metadata_json,'$.in_collection',json('true'))"
    )
    data.execute(
        "INSERT INTO tv_history(user_id,tmdb_id,status,status_source,updated_at)"
        " VALUES(?,22,'completed','manual','2026-12-01')",
        (OWNER,),
    )
    data.commit()
    take_off_the_list(data)
    browser = start(key)
    assert "Synthetic Movie" in words(browser, "/plus/movies?view=completed")
    assert "Synthetic Show" in words(browser, "/plus/tv?view=completed")


def test_local_storage_keeps_working_because_no_other_source_is_possible(start, account):
    account("local")
    paths = (
        "/plus/home",
        "/plus/library",
        "/plus/movies",
        "/plus/tv",
        f"/plus/library/{MONITOR[OWNER]}",
        "/plus/watch/title/movie/tt0000001",
    )
    browser = start(OLD_KEY)
    normal = {path: browser.get(path) for path in paths}
    browser = start(NEW_KEY)
    for path, expected in normal.items():
        answer = browser.get(path)
        assert answer.status_code == expected.status_code, path
        assert answer.headers.get("location") == expected.headers.get("location"), path
        assert "Unconfirmed until" not in html.unescape(answer.text), path
    assert "Playback Ready" in words(browser, "/plus/onboarding?step=4")


@pytest.mark.parametrize("source", list(ACCOUNTS))
def test_an_open_request_says_it_waits_and_offers_nothing_that_would_fail(
    start, data, account, source
):
    account(source)
    browser = start(NEW_KEY)
    page = html.unescape(browser.get("/plus/requests").text)
    assert page.count(PAUSED_REASON) == 3
    assert "Everything looks healthy" not in page
    downloads = source == "local"  # the one account here that saved download services
    assert ("These figures leave out qBittorrent, Radarr, Sonarr until" in page) == downloads
    services = browser.get("/plus/api/transfers/live").json()["services"]
    assert {row["configured"] for row in services.values()} == {downloads}
    assert not any(row["ok"] for row in services.values())
    assert not re.search(r'action="/plus/requests/[^"]+/(check|retry)"', page)
    for title in ("anime/151807", "movie/tt0000001", "tv/22"):
        page = words(browser, f"/plus/requests/{title}")
        assert f"Waiting {PAUSED_REASON}" in page, title
    assert f"Waiting {PAUSED_REASON}" in words(browser, "/plus/movies/tt0000001")
    answer = browser.get("/plus/movies/tt0000001/request-status").json()
    assert (answer["label"], answer["detail"]) == ("Waiting", PAUSED_REASON)
    assert (answer["display_label"], answer["display_tone"]) == ("Waiting", "attention")
    assert not answer["can_check"] and not answer["can_retry"]


APP = "/plus/api/native-tv-test/v1/library"


def link_app(browser):
    """Turn the signed-in browser into an app that was linked with a code from its page."""
    issued = browser.post("/plus/native-tv-library", {"action": "issue"})
    page = browser.get(issued.headers["location"]).text
    code = re.search(r"https://testserver#library-([A-F0-9]{20})", page)[1]
    token = browser.client.post(f"{APP}/redeem", json={"code": code}).json()["token"]
    browser.client.cookies.clear()
    browser.client.headers["Authorization"] = f"Bearer {token}"
    return browser


def test_a_linked_app_keeps_browsing_and_gets_the_reason_for_a_refused_request(start, data):
    browser = link_app(start(NEW_KEY))
    before = ciphertext(data)
    reads = (
        "/profile",
        "/home",
        "/requests",
        "/libraries",
        "/watchlist",
        "/watchlist/all",
        "/catalog?kind=anime&view=watchlist",
        "/catalog?kind=anime&view=watched",  # nothing watched yet, which needs no source to know
        "/catalog?kind=movie&view=watched",
        "/catalog?kind=tv&view=watched",
        "/catalog-search?q=synthetic&kind=all",
    )
    answers = {path: browser.client.get(APP + path).status_code for path in reads}
    assert set(answers.values()) == {200}, answers
    # An empty list here would look like a lost library.
    for path in (
        "/catalog?kind=anime",
        "/catalog?kind=movie",
        "/catalog?kind=tv",
        "/catalog?kind=cloud",
        f"/episodes?kind=anime&title_id={MONITOR[OWNER]}",
        "/episodes?kind=tv&title_id=22",
        "/episodes?kind=cloud&title_id=synthetic",
    ):
        unknown = browser.client.get(APP + path)
        assert (unknown.status_code, unknown.json()) == (503, {"detail": WRONG_KEY}), path
    for path, title in (
        ("/play", {"watch_path": f"/plus/watch/{MONITOR[OWNER]}/1"}),
        ("/for-you/request", {"kind": "tv", "title_id": "23"}),
        ("/for-you/request/check", {"kind": "movie", "title_id": "tt0000001"}),
    ):
        refused = browser.client.post(APP + path, json=title)
        assert (refused.status_code, refused.json()) == (503, {"detail": WRONG_KEY})
    assert ciphertext(data) == before
