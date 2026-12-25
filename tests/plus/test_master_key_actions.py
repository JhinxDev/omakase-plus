"""Buttons and forms when saved settings cannot be read: refused plainly, or harmless.

An action that would treat an unreadable connection as "not connected" could download with
other rules, delete the wrong copy or drop a request. Those are refused before anything is
written. Saving a form that nobody filled in must never replace what is still stored.
"""

from __future__ import annotations

import hashlib
import html
import re
from html.parser import HTMLParser
from urllib.parse import unquote

import httpx
import pytest

from omakase.plus import households, mal_routes, movies_store, routes
from omakase.plus.master_key import OWNER_UNREADABLE
from omakase.plus.movies import MovieService
from omakase.plus.secrets import NO_KEY, WRONG_KEY, delete_secret, read_secret, store_secret
from tests.plus.master_key_fixture import (
    MONITOR,
    NEW_KEY,
    OLD_KEY,
    OTHER,
    OWNER,
    SAVED,
    changed_tables,
    ciphertext,
    contents,
    pass_connection_checks,
    queue_background_work,
)
from tests.plus.test_households import shared
from tests.plus.test_master_key_mismatch import data as data
from tests.plus.test_master_key_mismatch import start as start

ANIME, WATCHED_ANIME = MONITOR[OWNER], MONITOR[OWNER] + 2
RATED_REMOVAL = {"decision": "delete", "rating": "9"}

# Every action that asks, fetches or deletes something with a saved connection.
REFUSED = {
    "/plus/movies/request": {"imdb_id": "tt0000001", "tmdb_id": "11"},
    "/plus/movies/tt0000002/removal": {"confirmation": "0" * 64},
    "/plus/movies/tt0000002/remove": RATED_REMOVAL,
    "/plus/movies/tt0000001/refresh": {},
    "/plus/movies/completed/cleanup/preview": {"item_id": "tt0000002"},
    "/plus/movies/completed/cleanup/execute": {"item_id": "tt0000002"},
    "/plus/requests/movie/tt0000001/check": {},
    "/plus/requests/movie/tt0000001/retry": {},
    "/plus/requests/movie/tt0000001/delete": {"delete_files": "1"},
    "/plus/requests/tv/22/check": {},
    "/plus/requests/tv/22/retry": {},
    "/plus/requests/tv/22/delete": {"delete_files": "1"},
    "/plus/tv/22/remove": RATED_REMOVAL,
    "/plus/tv/completed/cleanup/preview": {"item_id": "22"},
    "/plus/tv/completed/cleanup/execute": {"item_id": "22"},
    "/plus/library/completed/cleanup/preview": {"monitor_id": str(WATCHED_ANIME)},
    "/plus/receipts/1/redownload": {},
    f"/plus/library/{ANIME}/remove": {"confirmation": "Synthetic Anime"},
    f"/plus/library/{WATCHED_ANIME}/remove": {
        "completion_prompt": "1",
        "decision": "delete",
        "score_ten": "9",
    },
    "/plus/settings/anilist/test": {},
    "/plus/tracker-bridge/verify-anilist": {},
}


SETTINGS_PAGES = (
    "/plus/settings/preferences",
    "/plus/settings/ai",
    "/plus/settings/downloads",
    "/plus/settings/sources",
    "/plus/settings/tracking",
    "/plus/settings/storage",
    "/plus/settings/profile",
    "/plus/settings/connections",
    "/plus/onboarding?step=1",
    "/plus/onboarding?step=2",
    "/plus/onboarding?step=3",
)
# Signing out, and buttons whose whole point is to remove or replace something.
ASKS_FOR_CHANGE = re.compile(r"logout|disconnect|remove|revoke|disable|rotate|clear-unreadable")
CLEAR = "/plus/settings/connections/clear-unreadable"


class Forms(HTMLParser):
    """The forms of a page with the values a browser sends when nobody touches them."""

    def __init__(self, text):
        super().__init__()
        self.forms, self._select = [], None
        self.feed(text)

    def handle_starttag(self, tag, pairs):
        attributes = dict(pairs)
        if tag == "form":
            self.forms.append({"action": attributes.get("action"), "fields": [], **attributes})
        if not self.forms or "disabled" in attributes:
            return
        fields = self.forms[-1]["fields"]
        name, value = attributes.get("name"), attributes.get("value")
        if tag == "input" and name:
            ticked = attributes.get("type") in {"checkbox", "radio"}
            if ticked and "checked" not in attributes:
                return
            fields.append((name, ("on" if ticked else "") if value is None else value))
        elif tag == "select" and name:
            self._select = [name, None]
        elif (
            tag == "option"
            and self._select
            and (self._select[1] is None or "selected" in attributes)
        ):
            self._select[1] = value or ""  # as in a browser, the last selected option wins

    def handle_endtag(self, tag):
        if tag == "select" and self._select:
            self.forms[-1]["fields"].append(tuple(self._select))
            self._select = None


@pytest.fixture
def busy(data):
    """The same accounts with queued work and finished titles to act on."""
    queue_background_work(data, OWNER)
    return data


def saved_rows(db, user_id=OWNER):
    return dict(
        db.execute(
            "SELECT key_name,encrypted_value FROM user_secrets WHERE user_id=?", (user_id,)
        ).fetchall()
    )


def changed_names(before, after):
    return {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}


def grouped(fields):
    form = {}
    for name, value in fields:
        form.setdefault(name, []).append(value)
    return form


def visible(response):
    return html.unescape(response.text)


@pytest.mark.parametrize(
    ("key", "explanation"), [(NEW_KEY, WRONG_KEY), (None, NO_KEY)], ids=["other-key", "no-key"]
)
def test_actions_that_need_a_connection_are_refused_and_change_nothing(
    start, busy, key, explanation
):
    browser = start(key, production=key is None)
    before = contents(busy)
    answers = {}
    for path, form in REFUSED.items():
        response = browser.post(path, form)
        changed = changed_tables(before, contents(busy))
        if response.status_code != 503 or explanation not in visible(response) or changed:
            answers[path] = (response.status_code, sorted(changed))
    assert answers == {}


def test_the_same_actions_run_with_the_original_key(start, busy):
    browser = start(OLD_KEY)
    refused = [path for path, form in REFUSED.items() if WRONG_KEY in browser.post(path, form).text]
    assert refused == []


def test_playing_is_refused_with_the_reason_and_starts_nothing(start, busy):
    browser = start(NEW_KEY)
    headers = {"x-csrf-token": browser.csrf_token()}
    before = contents(busy)
    for path, body in (
        ("sessions", {"monitor_id": ANIME, "episode_number": 1}),
        ("catalog-sessions", {"target": {"domain": "movie", "imdb_id": "tt0000001"}}),
        ("cloud-sessions", {"file_key": "named:movie:tt0000001:0:0"}),
        ("cloud-sessions", {"file_key": "t-ABCDEF-1"}),
    ):
        answer = browser.client.post(f"/plus/api/playback/{path}", json=body, headers=headers)
        assert (answer.status_code, answer.json()) == (503, {"detail": WRONG_KEY}), body
    for path in (f"{ANIME}/1", "title/movie/tt0000001", "title/tv/22/1/1"):
        page = browser.get(f"/plus/watch/{path}")
        assert page.status_code == 503 and WRONG_KEY in visible(page), path
        assert "/plus/settings/connections#master-key" in page.text
    assert changed_tables(before, contents(busy)) == set()


def test_a_program_gets_the_reason_as_json(start, busy):
    browser = start(NEW_KEY)
    token = browser.csrf_token()
    response = browser.client.post(
        "/plus/requests/movie/tt0000001/retry",
        data={"csrf_token": token},
        headers={"Accept": "application/json"},
    )
    assert (response.status_code, response.json()) == (503, {"detail": WRONG_KEY})
    response = browser.client.post(
        "/plus/api/plan-and-download", json={"anilist_id": 151807, "title": "Synthetic Anime"}
    )
    assert (response.status_code, response.json()) == (503, {"detail": WRONG_KEY})
    response = browser.client.post("/plus/api/run", json={"username": "", "count": 5})
    assert (response.status_code, response.json()) == (503, {"detail": WRONG_KEY})


def test_watch_progress_is_still_saved(start, busy):
    browser = start(NEW_KEY)
    before = ciphertext(busy)
    assert browser.post(f"/plus/library/{ANIME}/watch/next").status_code == 302
    assert browser.post(f"/plus/library/{ANIME}/watch/complete").status_code == 302
    status, episodes = busy.execute(
        "SELECT status,progress_episodes FROM watch_entries WHERE monitor_id=?", (ANIME,)
    ).fetchone()
    assert (status, episodes) == ("completed", 12)
    # The clean-up that follows a finished title waits instead of being skipped.
    waiting = busy.execute("SELECT monitor_id FROM deferred_completion_cleanup").fetchall()
    assert (ANIME,) in [tuple(row) for row in waiting]
    assert ciphertext(busy) == before


def test_saving_an_untouched_form_keeps_every_saved_value(start, data):
    browser = start(NEW_KEY)
    sent, lost = [], {}
    for page in SETTINGS_PAGES:
        for form in Forms(browser.get(page).text).forms:
            action = form["action"] or page
            if form.get("method", "").lower() != "post" or ASKS_FOR_CHANGE.search(action):
                continue
            before = saved_rows(data)
            response = browser.client.post(
                action, data=grouped(form["fields"]), headers={"Accept": "text/html"}
            )
            assert response.status_code < 500 or WRONG_KEY in visible(response), action
            sent.append((page, action, response.status_code))
            changed = changed_names(before, saved_rows(data))
            if changed:
                lost[page, action] = changed
    assert len(sent) > 15 and lost == {}


@pytest.mark.parametrize("page", ["/plus/settings/connections", "/plus/onboarding?step=2"])
def test_a_source_has_to_be_chosen_before_it_is_saved(start, data, page):
    browser = start(NEW_KEY)
    forms = Forms(browser.get(page).text).forms
    form = next(form for form in forms if ("provider", "") in form["fields"])
    before = saved_rows(data)
    answer = browser.client.post(form["action"], data=grouped(form["fields"]))
    assert answer.status_code == 422
    assert "Choose a playback source before you save. Nothing was changed." in visible(answer)
    assert saved_rows(data) == before


def test_a_movie_rated_meanwhile_is_still_cleaned_up_later(start, busy):
    scope = hashlib.sha256(SAVED["riven_url"].encode()).hexdigest()
    movies_store.claim_submission(  # Omakase asked for this copy, so it may also remove it
        busy, scope, "tt0000001", 11, user_id=OWNER, cleanup_tag="0123456789abcdef" * 2, now="2026"
    )
    busy.commit()
    saved = start(NEW_KEY).post(
        "/plus/movies/history",
        {"imdb_id": "tt0000001", "tmdb_id": "11", "status": "completed", "rating": "9"},
    )
    assert saved.status_code == 303
    jobs = busy.execute("SELECT imdb_id FROM movie_cleanup_jobs WHERE user_id=?", (OWNER,))
    assert ("tt0000001",) in [tuple(row) for row in jobs]


def test_a_tracker_sign_in_that_fails_keeps_the_one_that_is_saved(start, busy, monkeypatch):
    for name in ("MAL_CLIENT_ID", "MAL_CLIENT_SECRET"):
        monkeypatch.setenv(name, "synthetic")
    monkeypatch.setenv("OMAKASE_PLUS_URL", "https://testserver")
    browser = start(NEW_KEY)
    client = httpx.Client
    refuse = httpx.MockTransport(lambda request: httpx.Response(401, json={}))
    monkeypatch.setattr(mal_routes.httpx, "Client", lambda **options: client(transport=refuse))
    away = browser.post("/plus/integrations/myanimelist/connect").headers["location"]
    state = httpx.URL(away).params["state"]
    before = contents(busy)
    browser.get(f"/plus/integrations/myanimelist/callback?code=synthetic&state={state}")
    assert not {name for name in changed_tables(before, contents(busy)) if "bridge" in name}


def test_an_anilist_sign_in_without_a_key_changes_nothing(start, busy, monkeypatch):
    monkeypatch.setattr(routes, "exchange_code", lambda *_: "syn-new-anilist-token")
    browser = start(None, production=True)
    away = browser.get("/plus/integrations/anilist/connect").headers["location"]
    state = httpx.URL(away).params["state"]
    before = contents(busy)
    page = browser.get(f"/plus/integrations/anilist/callback?code=synthetic&state={state}")
    assert page.status_code == 503 and "Nothing was saved. Start the server" in visible(page)
    # Nothing is locked here, so the page must not say so or point to a list of settings.
    assert "First, <i>a key.</i>" in page.text and "#master-key" not in page.text
    assert not {name for name in changed_tables(before, contents(busy)) if "bridge" in name}


@pytest.fixture
def shared_library(data):
    """OTHER may ask for titles in a library that uses OWNER's services."""
    library = shared(data, requests=True)

    def seen_by(user_id):
        return households.resolve_scope(data, viewer_id=user_id, library_id=library)

    for service in ("plex", "riven", "seerr"):
        households.bind_connector(data, seen_by(OWNER), integration=service)
    households.select_library(data, seen_by(OTHER))
    data.commit()
    return seen_by(OWNER)


def test_a_shared_library_says_who_can_fix_it(start, shared_library):
    page = visible(start(NEW_KEY).get("/plus/settings/household"))
    assert "Riven · Saved, unreadable" in page and "Plex · Saved, unreadable" in page
    page = visible(start(NEW_KEY, user_id=OTHER).get("/plus/search?q=synthetic&kind=movies"))
    assert OWNER_UNREADABLE in page and "Try again in a moment" not in page


@pytest.mark.parametrize(
    ("viewer", "reason"),
    [(OWNER, WRONG_KEY), (OTHER, OWNER_UNREADABLE)],
    ids=["owner", "member"],
)
def test_nothing_is_sent_for_a_shared_library_while_one_value_is_unreadable(
    start, data, shared_library, monkeypatch, viewer, reason
):
    item = households.LibraryRepository(data, shared_library).add(
        domain="movie", canonical_id="tt0000001", title="Synthetic Movie"
    )
    data.execute(
        "INSERT INTO library_resources(id,owner_user_id,domain,canonical_id,season_number,legacy_id)"
        " VALUES(?,?,'movie','tt0000001',0,'tt0000001')",
        ("f" * 32, OWNER),
    )
    data.execute("UPDATE library_items SET resource_id=? WHERE id=?", ("f" * 32, item))
    data.commit()
    sent = []

    async def known_movie(self, tmdb_id, *, imdb_id=None):
        return movies_store.get_movie(self.db, OWNER, "tt0000001")

    async def not_there_yet(self, imdb_id, tmdb_id):
        return None

    async def record(self, service, method, path, **options):
        sent.append((service, method, path))
        return b"{}"

    monkeypatch.setattr(MovieService, "_metadata", known_movie)
    monkeypatch.setattr(MovieService, "_backend", not_there_yet)
    monkeypatch.setattr(MovieService, "_bytes", record)
    browser = start(NEW_KEY, user_id=viewer)
    for name, value in SAVED.items():
        if name != "realdebrid_api_key":  # everything else was entered again
            delete_secret(data, OWNER, name)
            store_secret(data, OWNER, name, value)
    data.execute("DELETE FROM user_connection_health")
    pass_connection_checks(data, OWNER)

    before = contents(data)
    answer = browser.post(
        f"/plus/libraries/{shared_library.library_id}/items/{item}/request-movie",
        {"request_key": "c" * 32},
    )
    assert answer.status_code == 503 and reason in visible(answer)
    assert sent == [] and changed_tables(before, contents(data)) == set()


def test_download_rules_are_replaced_only_after_ticking_the_box(start, data):
    browser = start(NEW_KEY)
    page = browser.get("/plus/settings/downloads").text
    form = next(
        form for form in Forms(page).forms if "acquisition_policy_present" in dict(form["fields"])
    )
    assert re.search(r'<input[^>]+name="replace_unreadable"[^>]+required', page)
    before = saved_rows(data)
    fields = grouped(form["fields"])

    kept = browser.client.post(form["action"], data=fields)
    assert "Your saved download settings were kept." in unquote(kept.headers["location"])
    assert saved_rows(data) == before

    browser.client.post(form["action"], data={**fields, "replace_unreadable": "1"})
    assert changed_names(before, saved_rows(data)) == {"acquisition_policy"}
    assert "replace_unreadable" not in browser.get("/plus/settings/downloads").text


def test_entering_one_service_again_replaces_only_that_service(start, data):
    browser = start(NEW_KEY)
    before = saved_rows(data)
    # The saved address cannot be read either, so a key alone is not enough to go on.
    refused = browser.post("/plus/settings/connections/radarr/save", {"api_key": "syn-new-key"})
    assert refused.status_code == 422 and saved_rows(data) == before

    saved = browser.post(
        "/plus/settings/connections/radarr/save",
        {"url": "http://192.0.2.20:7878", "api_key": "syn-new-key"},
    )
    assert saved.status_code == 303
    assert changed_names(before, saved_rows(data)) == {"radarr_url", "radarr_api_key"}
    assert read_secret(data, OWNER, "radarr_api_key") == "syn-new-key"


def test_clearing_asks_the_account_owner_first(start, busy):
    browser = start(NEW_KEY)
    before = contents(busy)
    forged = browser.client.post(CLEAR, data={"confirm": "1"}, headers={"Accept": "text/html"})
    assert forged.status_code == 403
    unticked = browser.post(CLEAR)
    assert unticked.status_code == 422 and "Nothing was cleared." in visible(unticked)
    assert changed_tables(before, contents(busy)) == set()


def test_clearing_is_not_possible_while_the_server_has_no_key(start, busy):
    browser = start(None, production=True)
    before = contents(busy)
    assert CLEAR not in browser.get("/plus/settings/connections").text
    refused = browser.post(CLEAR, {"confirm": "1"})
    assert refused.status_code == 422 and NO_KEY in visible(refused)
    assert changed_tables(before, contents(busy)) == set()


def test_clearing_removes_one_accounts_unreadable_values_and_nothing_else(start, busy):
    browser = start(NEW_KEY)
    browser.post("/plus/settings/connections/tmdb/save", {"api_key": "syn-new-tmdb-key"})
    other = saved_rows(busy, OTHER)
    page = browser.get("/plus/settings/connections").text
    assert CLEAR in page and "Real-Debrid" in page

    cleared = browser.post(CLEAR, {"confirm": "1"})
    assert cleared.status_code == 303
    page = visible(browser.get(cleared.headers["location"]))
    assert "Unreadable settings cleared." in page and CLEAR not in page
    assert saved_rows(busy).keys() == {"tmdb_api_key"}
    assert read_secret(busy, OWNER, "tmdb_api_key") == "syn-new-tmdb-key"
    assert saved_rows(busy, OTHER) == other
    trackers = busy.execute(
        "SELECT state,encrypted_bundle FROM tracker_bridge_connections WHERE user_id=?", (OWNER,)
    ).fetchall()
    assert [tuple(row) for row in trackers] == [("disconnected", None)] * 2
    assert "read with this server" not in visible(browser.get("/plus/home"))
