"""Home resumes accepted viewing activity, independently of catalog ordering."""

import re
from datetime import datetime, timedelta, timezone

import pytest

from omakase.plus.product_views import home_view, library_titles
from tests.plus.test_streaming_templates import render
from tests.plus.test_viewing_history import db as db
from tests.plus.test_viewing_history import entry, event


def test_home_sorts_all_in_progress_titles_before_ten_card_limit(db):
    expected = []
    for number in range(12):
        title = f"Alpha {number:02d}" if number < 11 else "Zed most recently watched"
        monitor, watch = entry(db, anilist_id=1000 + number, title=title)
        stamp = (datetime(2026, 10, 1, tzinfo=timezone.utc) + timedelta(days=number)).isoformat()
        event(db, watch, stamp=stamp, key=f"watch:{watch}")
        expected.insert(0, monitor)
    completed, _ = entry(db, anilist_id=2000, title="Already finished")
    db.execute(
        "UPDATE watch_entries SET status='completed',completed_at='2026-10-28T00:00:00Z' WHERE monitor_id=?",
        (completed,),
    )
    entry(db, user_id=2, anilist_id=3000, title="Other account's private series")
    changes = db.total_changes
    cards = home_view(db, user_id=1)["continue_watching"]
    assert [card["id"] for card in cards] == expected[:10]
    assert db.total_changes == changes
    assert library_titles(db, user_id=1)[0]["title"] == "Alpha 00"


def test_home_uses_normalized_watch_time_not_newer_snapshot_import_time(db):
    older, watch = entry(db, anilist_id=21, title="Alpha old viewing imported later")
    event(
        db,
        watch,
        episode=3,
        stamp="2026-11-10T10:00:00Z",
        key="plex:snapshot:701:s1:e3:2026-10-28T23:00:00Z",
    )
    newer, watch = entry(db, anilist_id=22, title="Zed latest actual viewing")
    event(
        db,
        watch,
        source="apple_tv",
        stamp="2026-10-29T05:31:00Z",
        payload={"watched_at": "2026-10-29T01:30:00-04:00"},
        key="apple:newer",
    )
    assert [card["id"] for card in home_view(db, user_id=1)["continue_watching"]] == [newer, older]


@pytest.mark.parametrize(
    "irrelevant",
    [
        {"disposition": "ignored"},
        {"disposition": "confirmation_required"},
        {"source": "manual", "kind": "completed", "reason": "completion_score_updated"},
        {"source": "manual", "key": "manual:bulk:fixture"},
        {"source": "migration"},
        {"source": "manual", "kind": "correction"},
        {"source": "manual", "kind": "reopened"},
        {"stamp": "2026-99-99T99:99:99Z"},
        {"key": "plex:snapshot:701:s1:e3:None", "episode": 3},
        {"key": "plex:snapshot:701:s2:e3:2099-01-01T00:00:00Z", "episode": 3},
        {"key": "plex:snapshot:701:s1:e2:2099-01-01T00:00:00Z", "episode": 3},
        pytest.param(
            {"key": "plex:snapshot:bad-key:s1:e3:2099-01-01T00:00:00Z", "episode": 3},
            id="snapshot-bad-rating-key",
        ),
        pytest.param(
            {"key": "plex:snapshot:0:s1:e3:2099-01-01T00:00:00Z", "episode": 3},
            id="snapshot-zero-rating-key",
        ),
        pytest.param(
            {
                "key": "plex:snapshot:123456789012345678901234567890123:s1:e3:2099-01-01T00:00:00Z",
                "episode": 3,
            },
            id="snapshot-long-rating-key",
        ),
    ],
)
def test_non_viewing_or_unqualified_events_never_raise_resume_priority(db, irrelevant):
    older, old_watch = entry(db, anilist_id=21, title="Alpha older viewing")
    event(db, old_watch, stamp="2026-10-20T00:00:00Z", key="valid:older")
    newer, new_watch = entry(db, anilist_id=22, title="Zed newer viewing")
    event(db, new_watch, stamp="2026-10-29T00:00:00Z", key="valid:newer")
    arguments = {"stamp": "2099-01-01T00:00:00Z", "key": "later:non-viewing", **irrelevant}
    event(db, old_watch, **arguments)
    db.execute(
        "UPDATE watch_entries SET last_observed_at='2099-01-01T00:00:00Z' WHERE id=?", (old_watch,)
    )
    assert [card["id"] for card in home_view(db, user_id=1)["continue_watching"]] == [newer, older]


def test_unknown_dates_follow_dated_titles_with_stable_catalog_ties(db):
    alpha, _ = entry(db, anilist_id=21, title="Alpha unknown date")
    beta, watch = entry(db, anilist_id=22, title="Beta unknown snapshot date")
    event(db, watch, episode=3, stamp="2099-01-01T00:00:00Z", key="plex:snapshot:702:s1:e3:None")
    zed, watch = entry(db, anilist_id=23, title="Zed dated viewing")
    event(db, watch, stamp="2026-10-29T10:00:00+09:00", key="actual:dated")
    assert [card["id"] for card in home_view(db, user_id=1)["continue_watching"]] == [
        zed,
        alpha,
        beta,
    ]
    assert [card["id"] for card in home_view(db, user_id=1)["continue_watching"]] == [
        zed,
        alpha,
        beta,
    ]


def test_equivalent_timezone_dates_have_a_stable_title_identity_tie(db):
    alpha, watch = entry(db, anilist_id=21, title="Alpha same actual time")
    event(db, watch, stamp="2026-10-29T10:00:00Z", key="actual:alpha")
    zed, watch = entry(db, anilist_id=22, title="Zed same actual time")
    event(db, watch, stamp="2026-10-29T06:00:00-04:00", key="actual:zed")
    assert [card["id"] for card in home_view(db, user_id=1)["continue_watching"]] == [alpha, zed]


@pytest.mark.parametrize("watched", [0, 3, 6])
@pytest.mark.parametrize("resume", [None, {"minutes_left": 23, "percent": 8}])
def test_continue_cards_share_series_progress_with_or_without_an_episode_resume(
    db, watched, resume
):
    entry(db, anilist_id=21, title="A consistent series")
    context = home_view(db, user_id=1)
    row = next(row for row in context["home"]["rows"] if row["id"] == "continue-anime")
    card = row["cards"][0]
    card["anime"] = {
        **card["anime"],
        "progress_episodes": watched,
        "progress_percent": watched / 12 * 100,
        "episode_total": 12,
        "play_episode": watched + 1,
        "episode_resume": resume,
        "partial_playback": bool(resume),
    }
    card["episode"] = {**card["episode"], "episode": watched + 1, "next_episode": watched + 1}
    card["detail_label"] = f"{resume['minutes_left']} min left" if resume else "Up next"
    if resume:
        card["progress"] = {
            **card["progress"],
            "percent": resume["percent"],
            "remaining_label": card["detail_label"],
        }
    html = render("home.html", **context)
    shelf = html.split('<section class="queue"', 1)[1].split("</section>", 1)[0]
    text = " ".join(re.sub(r"<[^>]*>", " ", shelf).split())
    assert f"{watched} of 12 watched" in text
    assert f"Episode {watched + 1}" in text and ("23 min left" in text) is bool(resume)
    # The bar is the place inside an episode, so there is none without one.
    assert len(re.findall(r"<progress\b", shelf)) == bool(resume)


def test_continue_card_does_not_invent_a_series_percentage_without_a_total(db):
    entry(db, anilist_id=21, title="An open-ended series")
    context = home_view(db, user_id=1)
    row = next(row for row in context["home"]["rows"] if row["id"] == "continue-anime")
    card = row["cards"][0]
    card["anime"] = {
        **card["anime"],
        "progress_episodes": 0,
        "progress_percent": 0,
        "episode_total": None,
        "partial_playback": True,
        "play_episode": 1,
        "episode_resume": {"minutes_left": 23, "percent": 8},
    }
    card["detail_label"] = "23 min left"
    card["progress"] = {**card["progress"], "percent": 8, "remaining_label": "23 min left"}
    html = render("home.html", **context)
    shelf = html.split('<section class="queue"', 1)[1].split("</section>", 1)[0]
    assert "23 min left" in shelf
    assert " watched" not in shelf.replace("Mark as watched", "") and "of None" not in html


@pytest.mark.parametrize("has_continue", [True, False])
def test_hero_uses_same_first_resume_card_even_when_partial_ready(db, has_continue):
    _, watch = entry(db, anilist_id=21, title="Alpha older ready title")
    event(db, watch, stamp="2026-10-20T00:00:00Z", key="older")
    _, watch = entry(db, anilist_id=22, title="Zed newer partial title")
    event(db, watch, stamp="2026-10-29T00:00:00Z", key="newer")
    context = home_view(db, user_id=1)
    rows = context["home"]["rows"]
    anime = next(row for row in rows if row["id"] == "continue-anime")
    cards = {card["title"]: card for card in anime["cards"]}
    newer = cards["Zed newer partial title"]
    older = cards["Alpha older ready title"]
    anime["cards"] = [newer] if has_continue else []
    anime["count"] = len(anime["cards"])
    ready = next((row for row in rows if row["id"] == "ready-to-watch"), None)
    if ready is None:
        ready = {
            "id": "ready-to-watch",
            "label": "Ready to Watch",
            "kind": "ready",
            "domain": "anime",
            "count": 0,
            "cards": [],
        }
        rows.append(ready)
    ready["cards"] = [] if has_continue else [older]
    from omakase.plus.home_shell import select_banner

    context["home"]["banner"] = select_banner(rows)
    html = render("home.html", **context)
    hero = html.split('<section class="stage"', 1)[1].split("</section>", 1)[0]
    expected = newer if has_continue else older
    assert re.search(r"<h1>([^<]+)</h1>", hero).group(1) == expected["title"]
    assert expected["detail_url"] in hero
    if has_continue:
        hero_text = " ".join(re.sub(r"<[^>]*>", " ", hero).split())
        assert f"Episode {expected['episode']['next_episode']}" in hero_text


def test_shared_home_ranks_only_this_viewers_visible_scoped_titles(db, monkeypatch):
    from omakase.plus import household_media as media
    from omakase.plus import households as hh
    from omakase.plus.watch.models import WatchEvent
    from tests.plus.test_household_media import scopes, shared

    library = shared(db)
    owner, viewer = scopes(db, library)
    for number, title in [(21, "Alpha shared title"), (22, "Zed shared title")]:
        monitor, watch = entry(db, anilist_id=number, title=title)
        event(db, watch, stamp="2099-01-01T00:00:00Z", key=f"owner:{number}")
        item = hh.LibraryRepository(db, owner).add(
            domain="anime", canonical_id=str(number), season=1, title=title, legacy_id=str(monitor)
        )
        stamp = f"2026-10-{20 if number == 21 else 29}T00:00:00Z"
        monkeypatch.setattr(hh, "_stamp", lambda stamp=stamp: stamp)
        media.save_anime_watch(
            db,
            media.binding(db, viewer, item_id=item),
            event=WatchEvent(
                source="manual",
                kind="progress",
                confidence="manual",
                episode=3,
                event_key=f"viewer:{number}",
            ),
        )
    _, watch = entry(db, user_id=2, anilist_id=99, title="Private personal title outside scope")
    event(db, watch, user_id=2, stamp="2099-01-02T00:00:00Z", key="private:personal")
    changes = db.total_changes
    assert [
        card["title"]
        for card in home_view(db, user_id=2, library_scope=viewer)["continue_watching"]
    ] == ["Zed shared title", "Alpha shared title"]
    assert db.total_changes == changes


def test_personal_home_recent_history_filters_before_six_card_limit_without_changing_history(
    db, monkeypatch
):
    import asyncio
    from types import SimpleNamespace

    from starlette.requests import Request

    from omakase.plus import households, routes
    from omakase.plus.local_list import set_local_removed
    from omakase.plus.viewing_history import viewing_history

    monitors = []
    for number in range(9):
        monitor, watch = entry(db, anilist_id=100 + number, title=f"Fixture {number}")
        event(db, watch, stamp=f"2026-11-01T{number:02d}:00:00Z", key=f"fixture:{number}")
        monitors.append(monitor)
    db.commit()
    for monitor in monitors[-3:]:
        set_local_removed(db, user_id=1, monitor_id=monitor, removed=True)
    before = [tuple(row) for row in db.execute("SELECT * FROM watch_events")]
    monkeypatch.setattr(routes, "_product_context", lambda *a, **kw: {})
    monkeypatch.setattr(
        routes.templates, "TemplateResponse", lambda request, name, context, **kw: context
    )
    monkeypatch.setenv("OMAKASE_PLUS_HOUSEHOLDS_ENABLED", "false")
    request = Request({"type": "http", "headers": []})
    user = SimpleNamespace(id=1, email="fixture@example.invalid")
    context = asyncio.run(routes.home_page(request, user=user, db=db))
    assert [card["monitor_id"] for card in context["watch_history"]] == list(reversed(monitors[:6]))
    assert viewing_history(db, 1, limit=6)["items"][0]["monitor_id"] == monitors[-1]
    set_local_removed(db, user_id=1, monitor_id=monitors[-1], removed=False)
    assert (
        asyncio.run(routes.home_page(request, user=user, db=db))["watch_history"][0]["monitor_id"]
        == monitors[-1]
    )
    set_local_removed(db, user_id=1, monitor_id=monitors[-1], removed=True)
    shared = households.create_household(db, user_id=1, name="Separate scope")
    households.select_library(db, households.resolve_scope(db, viewer_id=1, library_id=shared))
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_HOUSEHOLDS_ENABLED", "true")
    assert (
        asyncio.run(routes.home_page(request, user=user, db=db))["watch_history"][0]["monitor_id"]
        == monitors[-1]
    )
    assert [tuple(row) for row in db.execute("SELECT * FROM watch_events")] == before


def test_personal_home_exclusion_applies_to_exact_web_completion_cards_too(db):
    from omakase.plus import households
    from omakase.plus.local_list import set_local_removed
    from omakase.plus.viewing_history import viewing_history

    monitor, _ = entry(db, anilist_id=701, title="Exact web viewing")
    library = households.ensure_personal_library(db, user_id=1)
    db.execute(
        "INSERT INTO web_playback_watch(user_id,library_id,anilist_id,season_number,episode_number,media_version,covered_seconds,duration_seconds,revision,last_played_at,completed_at) VALUES(1,?,701,1,1,?,90,100,1,'2026-11-01T00:00:00Z','2026-11-01T00:00:00Z')",
        (library, "a" * 64),
    )
    db.commit()
    before = [tuple(row) for row in db.execute("SELECT * FROM web_playback_watch")]
    assert len(viewing_history(db, 1, exclude_local_anime=True)["items"]) == 1
    set_local_removed(db, user_id=1, monitor_id=monitor, removed=True)
    assert viewing_history(db, 1, exclude_local_anime=True)["items"] == []
    assert len(viewing_history(db, 1)["items"]) == 1
    assert [tuple(row) for row in db.execute("SELECT * FROM web_playback_watch")] == before
