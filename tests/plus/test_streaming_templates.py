"""Security and truthful state contracts for the poster-led viewing surfaces."""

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
        if "ready-count" in attributes.get("class", "").split():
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


@pytest.mark.parametrize(
    "state,code,label",
    [
        ("ready", "ready", "Ready in Plex"),
        ("verifying", "verifying", "Not checked in Plex"),
        ("deferred", "no_eligible_results", "No eligible copy"),
        ("not_requested", "verifying", "Not checked in Plex"),
    ],
)
def test_movie_badge_does_not_confuse_unrequested_with_absent(state, code, label):
    templates = Path(__file__).resolve().parents[2] / "src/omakase/plus/templates"
    environment = Environment(loader=FileSystemLoader(templates), autoescape=True)
    macro = environment.get_template("_movie_components.html").module.movie_poster
    html = str(
        macro(
            present_movie(
                dict(
                    imdb_id="tt0084787", title="The Thing", requested=False, state=state, code=code
                )
            )
        )
    )
    assert label in html
    assert "Not in your library" not in html


@pytest.mark.parametrize("macro_name", ["movie_poster", "movie_card"])
def test_unpresented_movie_has_unknown_availability_without_template_error(macro_name):
    templates = Path(__file__).resolve().parents[2] / "src/omakase/plus/templates"
    environment = Environment(loader=FileSystemLoader(templates), autoescape=True)
    macro = getattr(environment.get_template("_movie_components.html").module, macro_name)
    html = str(macro(dict(imdb_id="tt0084787", title="The Thing", requested=False)))
    assert "Availability not checked" in html
    assert "Ready in Plex" not in html and "Not in your library" not in html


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


def test_saved_watchlist_is_local_planning_with_exact_intake_and_csrf():
    context = library_context()
    context["saved_picks"] = [dict(anilist_id=182205, title="Saved anime")]
    html = render("library.html", **context)
    parsed = Forms()
    parsed.feed(html)
    posts = {form["action"]: form for form in parsed.forms if form["method"] == "post"}
    assert posts["/plus/add/preview"]["inputs"]["query"] == ("https://anilist.co/anime/182205/")
    assert "/plus/watchlist/182205/remove" in posts
    assert all(form["inputs"]["csrf_token"] == "test-csrf" for form in posts.values())
    assert "Check availability" in html
    assert "Watchlist" in html
    assert 'href="/plus/library?lifecycle=in_progress' in html
    assert ">Watching</a>" in html
    assert ">Pending</option>" in html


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
    assert "open" not in parsed.details["watchlist-coverage"]
    assert "Partial <b>19/24</b>" in html
    assert 'aria-label="Example anime: 19 of 24 required episodes available"' in html
    assert 'aria-label="Example anime: 10 of 24 episodes watched"' in html


@pytest.mark.parametrize(
    ("usable", "plex_visible", "state", "ready", "status_class"),
    [
        (24, 24, "ready", 24, "is-ready"),
        (24, 19, "acquiring", 19, "is-partial"),
        (19, 24, "acquiring", 19, "is-partial"),
        (0, 0, "acquiring", 0, "is-waiting"),
    ],
)
def test_readiness_count_requires_both_usable_files_and_plex_visibility(
    usable, plex_visible, state, ready, status_class
):
    context = library_context()
    title = title_context()
    title.update(usable=usable, plex_visible=plex_visible, state=state)
    context["titles"] = [title]
    parsed = MediaSemantics()
    html = render("library.html", **context)
    parsed.feed(html)

    assert len(parsed.badges) == 1
    badge = parsed.badges[0]
    assert badge["text"].strip() == (
        f"Available {ready}/24"
        if state == "ready"
        else f"Partial {ready}/24"
        if ready
        else "Missing 24 episodes"
    )
    assert status_class in badge["attrs"]["class"].split()
    assert badge["attrs"]["aria-label"] == (
        f"Example anime: {ready} of 24 required episodes available"
    )
    assert not badge["hidden"], "availability must remain accessible beside poster artwork"
    row = html.split('<div class="media-progress-meta">', 1)[1].split("</div>", 1)[0]
    assert "watched-count" in row and "ready-count" in row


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

    assert f'<h2 class="catalog-card-title" title="{title["title"]}">{title["title"]}</h2>' in html
    assert "Available <b>24/24</b>" in html
    blocks = html.split('<div class="media-progress">', 1)
    assert len(blocks) == 2, "library.html no longer renders a media-progress block"
    progress = blocks[1].split("</div>", 1)[0]
    assert "Not started" in progress
    assert "<progress" not in progress
    assert "Watched" not in progress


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
    assert "Verified episodes were matched to the available file inventory." in html
    assert "Not yet verified" in html


def test_completed_title_preserves_reopen_and_separate_media_removal():
    title = title_context()
    title["watch_status"] = "completed"
    html = render("title.html", title=title, completed=True)
    parsed = Forms()
    parsed.feed(html)
    posts = {form["action"]: form for form in parsed.forms if form["method"] == "post"}
    assert "/plus/library/7/watch/reopen" in posts
    assert "/plus/library/7/watch/next" not in posts
    assert "Review media removal" in html
    assert "Your watch history is saved" in html
    assert "requires a separate confirmation" in html


@pytest.mark.parametrize("status", ["watching", "completed"])
def test_title_completion_copy_distinguishes_local_save_from_optional_tracker_sync(status):
    title = title_context()
    title["watch_status"] = status
    html = render("title.html", title=title)
    assert "Saved in Omakase" in html
    assert "If you have connected AniList" in html
    assert "sync to AniList automatically" not in html
    assert "Update AniList score" not in html
    if status == "completed":
        assert "Save rating" in html


def test_collection_search_scope_and_form_contract_are_explicit():
    library = render("library.html", **library_context())
    movies = render("movies.html", cards=[], query="test", view="all")
    tv = render("tv.html", cards=[], query="test", view="all")
    for html, kind, action, field, scope in [
        (library, "anime", "/plus/library", "query", "Filter this view"),
        (movies, "movies", "/plus/movies", "q", "Filter this view"),
        (tv, "tv", "/plus/tv", "q", "Filter this view"),
    ]:
        forms = Forms()
        forms.feed(html)
        search = next(
            f for f in forms.forms if f.get("role") == "search" and f.get("action") == action
        )
        assert search["class"] == "collection-search"
        assert field in search["inputs"]
        if kind == "anime":
            assert 'href="/plus/discover"' in html
            assert "Explore anime" in html
            assert "collection-masthead" in html
            assert "Saved for your next watch" not in html
        else:
            assert f'href="/plus/search?kind={kind}"' in html
        assert scope in html
        assert "collection-search-disclosure" in forms.details
    non_empty_library = render("library.html", **{**library_context(), "titles": [title_context()]})
    assert "Your collection" in non_empty_library
    assert "open" not in Forms().details.get("collection-search-disclosure", "")
    assert 'name="lifecycle"' in library
    assert 'name="state"' in library and 'name="provider"' in library


def test_active_anime_type_remains_visible_inside_expanded_filters():
    context = library_context()
    context["content_type_filter"] = "movies"
    html = render("library.html", **context)
    parsed = Forms()
    parsed.feed(html)
    assert "open" in parsed.details["collection-search-disclosure"]
    assert "open" in parsed.details["watchlist-filter-details"]
    assert html.count('name="content_type"') == 1
    assert html.index('class="watchlist-filter-details"') < html.index('name="content_type"')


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
    assert 'class="account-library"' in html and "Personal library" in html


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
    assert 'value="shared-sample" selected' in html


def test_unavailable_library_context_offers_recovery_without_a_switch():
    html = render("base.html", households_enabled=True, household_navigation={"available": False})
    assert 'class="library-context library-context-unavailable"' in html
    assert 'action="/plus/settings/household/select"' not in html
    assert "Library selection is temporarily unavailable" in html
    assert 'href="/plus/settings/household"' in html


def test_missing_anime_is_never_ready_zero():
    context = library_context()
    context["titles"] = [{**title_context(), "required": 27, "usable": 0, "plex_visible": 0}]
    html = render("library.html", **context)
    assert "Missing 27 episodes" in html
    assert "Ready 0/27" not in html
    # Status follows the linked title and progress rather than occupying the poster.
    assert html.index("Missing 27 episodes</span>") > html.index(
        'title="Example anime">Example anime</h2>'
    )


def test_detail_pages_share_series_hero_and_title_shows_exact_fallback_episodes():
    title = title_context()
    title["fallback_episodes"] = []
    anime_clean = render("title.html", title=title, cloud_playback=True)
    assert 'class="detail-back-link"' in anime_clean
    assert "title-section-nav" not in anime_clean
    assert "720p fallback" not in anime_clean

    title["fallback_episodes"] = [4, 7]
    anime_fallback = render("title.html", title=title, cloud_playback=True)
    assert "720p fallback on episodes 4, 7." in anime_fallback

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
    assert 'class="movie-detail-hero series-hero"' in movie
    assert 'class="detail-back-link"' in movie
    assert "series-detail.css" in movie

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
    assert 'class="tv-detail-hero series-hero"' in tv
    assert 'class="detail-back-link"' in tv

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
