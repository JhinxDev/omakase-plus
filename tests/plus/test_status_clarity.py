"""Status cards keep saved facts separate from provenance and timestamps."""

from pathlib import Path

import pytest
from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader, select_autoescape

ROOT = Path(__file__).resolve().parents[2] / "src" / "omakase" / "plus"


def page_parts():
    """The real templates without the frame around them."""
    return Environment(
        loader=ChoiceLoader(
            [
                DictLoader({"base.html": "{% block content %}{% endblock %}"}),
                FileSystemLoader(ROOT / "templates"),
            ]
        ),
        autoescape=select_autoescape(),
    )


def history_card(**overrides):
    env = page_parts()
    item = {
        "title": "A saved movie",
        "detail_url": "/plus/movies/tt0084787",
        "media_type": "movie",
        "status_label": "Completed",
        "rating": None,
        "source_detail": "Added manually",
        "recorded_at": "2026-10-27T18:00:00Z",
        "watched_at": None,
        "watch_time_known": False,
        **overrides,
    }
    return str(env.get_template("activity.html").module.watched_row(item))


@pytest.mark.parametrize("rating, label", [(None, None), (8.0, "8/10"), (8.5, "8.5/10")])
def test_completed_movie_renders_current_rating_separately(rating, label):
    html = history_card(rating=rating)
    assert (label in html) if label else ("/10" not in html)
    # Added by hand: the day it was marked, never called the moment it was watched.
    assert '<span class="sr-only">Marked </span><time datetime="2026-10-27T18:00:00Z"' in html


def test_only_a_known_watch_timestamp_is_shown_as_one():
    observed = history_card(watched_at="2026-10-20T10:00:00Z", source_detail="From Plex")
    assert "2026-10-20" not in observed and "From Plex, time not confirmed" in observed
    watched = history_card(watched_at="2026-10-20T10:00:00Z", watch_time_known=True)
    assert '<time datetime="2026-10-20T10:00:00Z"' in watched
    assert "Marked" not in watched and "not confirmed" not in watched


def test_health_keeps_technical_receipts_in_disclosures():
    env = page_parts()
    html = env.get_template("health.html").render(
        overall="attention",
        revision="sample-revision",
        monitor_failures=1,
        apple_tv_integration=None,
        apple_tv_watch_enabled=False,
        catalogs=[
            {
                "label": "Source search",
                "status": "degraded",
                "status_label": "Needs attention",
                "reason_label": "Some searches failed",
                "reason_code": "PARTIAL_CATALOG_ERROR",
                "detail": "Technical detail",
                "source": "Saved search",
                "checked_at": None,
            }
        ],
        providers=[],
        plex_targets=[],
        scheduler={"state": "idle"},
    )
    assert "1 followed title needs a look." in html
    before_details, details = html.split('<details class="more"><summary>Check details', 1)
    assert "Source search" in before_details and "Some searches failed" in before_details
    assert "PARTIAL_CATALOG_ERROR" not in before_details
    assert "PARTIAL_CATALOG_ERROR" in details.replace("<wbr>", "") and "No checks yet" in details
    assert "sample-revision" in html.split("<summary>Advanced diagnostics", 1)[1]
