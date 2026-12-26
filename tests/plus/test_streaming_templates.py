"""Security and truthful state contracts for the poster-led viewing surfaces."""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader, select_autoescape

from omakase.plus.movie_presentation import present_movie


class Forms(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self.current = None
        self.details = {}

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "form":
            assert self.current is None, "nested forms break action boundaries"
            self.current = {**attributes, "inputs": {}}
            self.forms.append(self.current)
        elif tag == "input" and self.current is not None:
            self.current["inputs"][attributes.get("name")] = attributes.get("value")
        elif tag == "details":
            self.details[attributes.get("id", attributes.get("class"))] = attributes

    def handle_endtag(self, tag):
        if tag == "form":
            self.current = None


class MediaSemantics(HTMLParser):
    """Record named availability values and whether assistive tech can reach them."""

    def __init__(self):
        super().__init__()
        self.stack = []
        self.badges = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        hidden = (
            attributes.get("aria-hidden") == "true"
            or "hidden" in attributes
            or any(node["hidden"] for node in self.stack)
        )
        node = {"tag": tag, "attrs": attributes, "hidden": hidden, "text": ""}
        if "mark" in attributes.get("class", "").split():
            self.badges.append(node)
        if tag not in {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }:
            self.stack.append(node)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index]["tag"] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        for node in self.stack:
            node["text"] += data


def render(name, **context):
    templates = Path(__file__).resolve().parents[2] / "src/omakase/plus/templates"
    environment = Environment(
        loader=FileSystemLoader(templates), autoescape=select_autoescape(["html"])
    )
    return environment.get_template(name).render(
        csrf_token="test-csrf",
        email="viewer@example.test",
        active_page="library",
        asset_version="test",
        **context,
    )


def movie_poster(card, **context):
    """The one poster the movie list draws for this card."""
    html = render("movies.html", cards=[card], query="", view="all", **context)
    return html.split("<article", 1)[1].split("</article>", 1)[0]


@pytest.mark.parametrize(
    "state,code,label",
    [
        ("ready", "ready", "Play"),
        ("verifying", "verifying", "Availability unknown"),
        ("deferred", "no_eligible_results", "No eligible copy"),
        ("not_requested", "verifying", "Availability unknown"),
    ],
)
def test_movie_badge_does_not_confuse_unrequested_with_absent(state, code, label):
    card = present_movie(
        dict(imdb_id="tt0084787", title="The Thing", requested=False, state=state, code=code)
    )
    html = movie_poster(card, web_player_enabled=True)
    assert label in html
    assert ("/plus/watch/" in html) is (state == "ready")
    assert "Not in your library" not in html


def test_unpresented_movie_claims_nothing_and_does_not_break_the_list():
    html = movie_poster(
        dict(imdb_id="tt0084787", title="The Thing", requested=False), web_player_enabled=True
    )
    assert "The Thing" in html and "/plus/watch/" not in html
    assert "Not in your library" not in html and 'class="mark"' not in html


def library_context(lifecycle="active"):
    return dict(
        lifecycle_filter=lifecycle,
        query="",
        state_filter="all",
        provider_filter="all",
        content_type_filter="all",
        title_suggestions=[],
        titles=[],
        saved_picks=[],
        plex_library={"connected": False},
    )


def title_context():
    return dict(
        id=7,
        anilist_id=182205,
        title="Example anime",
        season_number=4,
        format="TV",
        release_status_label="Finished airing",
        episode_total=24,
        required=24,
        usable=19,
        plex_visible=19,
        usable_episodes=list(range(1, 16)) + [18, 19, 20, 21],
        state="acquiring",
        lifecycle="in_progress",
        lifecycle_label="Watching",
        watch_status="watching",
        progress_episodes=10,
        progress_percent=42,
        next_episode=11,
        last_source_label="Manual",
        publication_pending=False,
        pending_confirmations=[
            dict(id=9, proposed_episode=11, prompt="Confirm episode 11", source_label="Plex")
        ],
        current_assets=[],
        other_assets=[],
        watch_timeline=[],
        timeline=[],
        genres=["Fantasy", "Adventure"],
        removal=None,
    )


def test_completed_selection_preserves_cleanup_boundary_without_nested_forms():
    context = library_context("completed")
    context["titles"] = [title_context()]
    html = render("library.html", **context)
    parsed = Forms()
    parsed.feed(html)
    cleanup = next(
        form for form in parsed.forms if form["action"] == "/plus/library/completed/cleanup/preview"
    )
    assert cleanup["inputs"]["csrf_token"] == "test-csrf"
    assert cleanup["inputs"]["monitor_id"] == "7"
    assert "19 of 24 ready" in html
    assert 'aria-label="10 of 24 episodes watched"' in html


@pytest.mark.parametrize(
    ("usable", "plex_visible", "state", "words"),
    [
        (24, 24, "ready", None),
        (24, 19, "acquiring", "19 of 24 ready"),
        (19, 24, "acquiring", "19 of 24 ready"),
        (0, 0, "acquiring", "0 of 24 ready"),
    ],
)
def test_readiness_count_requires_both_usable_files_and_plex_visibility(
    usable, plex_visible, state, words
):
    context = library_context()
    title = title_context()
    title.update(usable=usable, plex_visible=plex_visible, state=state)
    context["titles"] = [title]
    parsed = MediaSemantics()
    parsed.feed(render("library.html", **context))

    # Complete titles need no mark. Everything else says what is missing.
    assert {badge["text"].strip() for badge in parsed.badges} == ({words} if words else set())


def test_ready_unstarted_title_keeps_full_title_without_empty_watched_progress():
    context = library_context()
    title = title_context()
    title.update(
        title="BLEACH: Thousand-Year Blood War - The Calamity",
        usable=24,
        plex_visible=24,
        state="ready",
        progress_episodes=0,
        progress_percent=0,
        watch_status="unwatched",
    )
    context["titles"] = [title]
    html = render("library.html", **context)

    card = html.split("<article", 1)[1].split("</article>", 1)[0]
    assert f'<h3 class="poster-title"><a href="/plus/library/7">{title["title"]}</a></h3>' in card
    assert "<progress" not in card
    assert "watched" not in card


def test_title_keeps_watch_and_confirmation_security_and_optional_synopsis_escaped():
    title = title_context()
    title["description"] = "A quiet adventure. <script>unsafe()</script>"
    html = render("title.html", title=title)
    parsed = Forms()
    parsed.feed(html)
    posts = {form["action"]: form for form in parsed.forms if form["method"] == "post"}
    for suffix in (
        "watch/next",
        "watch/episode",
        "watch/complete",
        "watch/confirm/9/accept",
        "watch/confirm/9/dismiss",
        "retry",
        "rescan",
        "rematch-plan",
    ):
        assert posts[f"/plus/library/7/{suffix}"]["inputs"]["csrf_token"] == "test-csrf"
    assert "open" not in parsed.details["watch-tracking"]
    assert "Fantasy" in html and "Adventure" in html
    assert "&lt;script&gt;unsafe()&lt;/script&gt;" in html
    assert "/plus/library/7/remove" in html
    assert "19 of 24 episodes ready" in html
    assert "Not checked yet" in html


def test_completed_title_preserves_reopen_and_separate_media_removal():
    title = title_context()
    title["watch_status"] = "completed"
    html = render("title.html", title=title, completed=True)
    parsed = Forms()
    parsed.feed(html)
    posts = {form["action"]: form for form in parsed.forms if form["method"] == "post"}
    assert "/plus/library/7/watch/reopen" in posts
    assert "/plus/library/7/watch/next" not in posts
    assert "review what can be deleted" in html
    assert "Your history is saved either way" in html
    assert "Nothing is deleted." in html


@pytest.mark.parametrize("status", ["watching", "completed"])
def test_title_completion_copy_distinguishes_local_save_from_optional_tracker_sync(status):
    title = title_context()
    title["watch_status"] = status
    html = render("title.html", title=title)
    assert "If AniList is connected, your score goes there too." in html
    assert "sync to AniList automatically" not in html
    assert "Update AniList score" not in html
    if status == "completed":
        assert "Save rating" in html


def test_collection_search_scope_and_form_contract_are_explicit():
    library = render("library.html", **{**library_context(), "titles": [title_context()]})
    movies = render("movies.html", cards=[], query="test", view="all")
    tv = render("tv.html", cards=[], query="test", view="all")
    for html, kind, action, field, scope in [
        (library, "anime", "/plus/library", "query", "Filter by name"),
        (movies, "movies", "/plus/movies", "q", "Filter this view"),
        (tv, "tv", "/plus/tv", "q", "Filter this view"),
    ]:
        forms = Forms()
        forms.feed(html)
        search = next(
            f for f in forms.forms if f.get("role") == "search" and f.get("action") == action
        )
        assert field in search["inputs"]
        if kind == "anime":
            assert 'href="/plus/discover"' in html
        else:
            assert f'href="/plus/search?kind={kind}&amp;q=test"' in html
        assert scope in html
    assert 'name="lifecycle"' in library
    assert 'name="state"' in library and 'name="provider"' in library


def test_active_anime_type_stays_chosen_in_the_filters():
    context = library_context()
    context["content_type_filter"] = "movies"
    html = render("library.html", **context)
    assert html.count('name="content_type"') == 1
    assert '<option value="movies" selected>Films</option>' in html


def test_personal_library_context_needs_no_global_switch_form():
    from types import SimpleNamespace

    html = render(
        "base.html",
        request=SimpleNamespace(url=SimpleNamespace(path="/plus/home")),
        households_enabled=True,
        household_navigation={
            "available": True,
            "selected_id": "personal-sample",
            "selected_kind": "personal",
            "libraries": [
                {"id": "personal-sample", "name": "Personal library", "kind": "personal"}
            ],
        },
    )
    assert 'action="/plus/settings/household/select"' not in html
    assert 'class="library-context"' not in html
    assert 'href="/plus/settings/household"' in html and "Personal library" in html


def test_multiple_libraries_keep_explicit_selection_and_escaped_shared_identity():
    from types import SimpleNamespace

    html = render(
        "base.html",
        request=SimpleNamespace(url=SimpleNamespace(path="/plus/library")),
        households_enabled=True,
        household_navigation={
            "available": True,
            "selected_id": "shared-sample",
            "selected_kind": "household",
            "libraries": [
                {"id": "personal-sample", "name": "Personal library", "kind": "personal"},
                {"id": "shared-sample", "name": "<Home> & friends", "kind": "household"},
            ],
        },
    )
    assert "data-library-context" in html and "Shared library" in html
    assert "&lt;Home&gt; &amp; friends" in html and "<Home>" not in html
    forms = Forms()
    forms.feed(html)
    switch = next(f for f in forms.forms if f.get("action") == "/plus/settings/household/select")
    assert switch["inputs"]["csrf_token"] == "test-csrf"
    assert switch["inputs"]["next"] == "/plus/library"
    assert re.search(r'value="shared-sample" aria-current="true"', html)
    assert html.count('name="library_id"') == 2 and html.count('aria-current="true"') == 1


def test_unavailable_library_context_offers_recovery_without_a_switch():
    html = render("base.html", households_enabled=True, household_navigation={"available": False})
    assert 'action="/plus/settings/household/select"' not in html
    assert "Your shared libraries can't be read right now" in html
    assert 'href="/plus/settings/household"' in html


def test_missing_anime_is_never_ready_zero():
    context = library_context()
    context["titles"] = [{**title_context(), "required": 27, "usable": 0, "plex_visible": 0}]
    html = render("library.html", **context)
    assert ">0 of 27 ready</span>" in html
    assert "Ready 0" not in html and "Available" not in html


def test_detail_pages_share_series_hero_and_title_shows_exact_fallback_episodes():
    title = title_context()
    title["fallback_episodes"] = []
    anime_clean = render("title.html", title=title, cloud_playback=True)
    assert 'class="stage-back"' in anime_clean
    assert "720p on episode" not in anime_clean

    title["fallback_episodes"] = [4, 7]
    anime_fallback = render("title.html", title=title, cloud_playback=True)
    assert "720p on episode 4, 7" in anime_fallback

    movie = render(
        "movie_detail.html",
        card={
            "imdb_id": "tt0328955",
            "tmdb_id": 56780,
            "title": "Chouchou",
            "year": 2003,
            "genres": ["Comedy"],
            "overview": "Fixture synopsis",
            "backdrop_url": "/plus/movies/tt0328955/artwork?variant=backdrop",
            "history": {"status": "unwatched", "status_source": "manual"},
            "display": {
                "watch_label": "Not watched",
                "status_tone": "neutral",
                "status_label": "Requested",
                "summary": "Waiting",
            },
        },
        cloud_playback=True,
    )
    assert '<section class="stage stage--title"' in movie
    assert 'class="stage-back"' in movie

    tv = render(
        "tv_detail.html",
        card={
            "tmdb_id": 42,
            "title": "Example Show",
            "year": 2024,
            "genres": ["Drama"],
            "overview": "TV synopsis",
            "seasons": [],
        },
        selected_season=1,
    )
    assert '<section class="stage stage--title"' in tv
    assert 'class="stage-back"' in tv

    req_html = render(
        "request_detail.html",
        item={
            "kind": "movie",
            "title": "Chouchou",
            "title_id": "tt0328955",
            "detail_href": "/plus/requests/movie/tt0328955",
            "href": "/plus/movies/tt0328955",
            "stage": "acquired",
            "stage_label": "Searching",
            "category": "active",
            "display_headline": "Searching",
            "display_detail": "2 matching releases found; checking alternatives.",
            "stages": [],
        },
        request_search={
            "enabled": True,
            "total": 1,
            "eligible": 1,
            "headline": "1 release found",
            "detail": "Checking",
            "candidates": [
                {
                    "title": "2003 Chouchou (FRA) [EngSub]",
                    "indexer": "",
                    "seeders": 3,
                    "accepted": True,
                    "reason": "accepted",
                }
            ],
        },
    )
    assert "Source unnamed" not in req_html
    assert "3 seeding" in req_html
