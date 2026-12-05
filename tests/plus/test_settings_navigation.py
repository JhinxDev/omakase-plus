"""Settings grouping, horizontal subtabs, and navigation affordances remain clear and accessible."""

from html.parser import HTMLParser
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader, select_autoescape


class Navigation(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sections = []
        self.headings = []
        self.links = []
        self.heading = None
        self.link = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "section":
            self.sections.append(attrs)
        elif tag == "h2":
            self.heading = {"attrs": attrs, "text": ""}
            self.headings.append(self.heading)
        elif tag == "a":
            self.link = {"attrs": attrs, "text": "", "icons": []}
            self.links.append(self.link)
        elif tag == "svg" and self.link is not None:
            self.link["icons"].append(attrs)

    def handle_endtag(self, tag):
        if tag == "h2":
            self.heading = None
        elif tag == "a":
            self.link = None

    def handle_data(self, data):
        if self.heading is not None:
            self.heading["text"] += data
        if self.link is not None:
            self.link["text"] += data


def _env():
    root = Path(__file__).resolve().parents[2] / "src/omakase/plus/templates"
    return Environment(loader=FileSystemLoader(root), autoescape=select_autoescape(["html"]))


def navigation(active="preferences", household=False, devices=False):
    markup = str(
        _env().get_template("_settings_nav.html").module.settings_nav(active, household, devices)
    )
    parsed = Navigation()
    parsed.feed(markup)
    return parsed


def subtabs(active="preferences", household=False, devices=False):
    markup = str(
        _env()
        .get_template("_settings_nav.html")
        .module.settings_subtabs(active, household, devices)
    )
    parsed = Navigation()
    parsed.feed(markup)
    return parsed


@pytest.mark.parametrize("household", [False, True])
def test_consolidated_category_headings_name_groups_without_becoming_actions(household):
    nav = navigation(household=household)
    assert [heading["text"].strip() for heading in nav.headings] == ["Workspace", "System"]
    ids = [heading["attrs"].get("id") for heading in nav.headings]
    assert all(ids) and len(set(ids)) == 2
    assert [section.get("aria-labelledby") for section in nav.sections] == ids
    for heading in nav.headings:
        assert not {"href", "tabindex", "onclick", "role"} & heading["attrs"].keys()
    assert len(nav.links) == 6
    assert [link["attrs"]["href"] for link in nav.links] == [
        "/plus/settings",
        "/plus/settings/profile",
        "/plus/settings/downloads",
        "/plus/settings/preferences",
        "/plus/settings/connections",
        "/plus/health/overview",
    ]


@pytest.mark.parametrize(
    "active,category_path,subtab_path",
    [
        ("overview", "/plus/settings", None),
        ("profile", "/plus/settings/profile", "/plus/settings/profile"),
        ("security", "/plus/settings/profile", "/plus/settings/security"),
        ("devices", "/plus/settings/profile", "/plus/settings/devices"),
        ("signin", "/plus/settings/profile", "/plus/auth/google/account"),
        ("household", "/plus/settings/profile", "/plus/settings/household"),
        ("downloads", "/plus/settings/downloads", "/plus/settings/downloads"),
        ("languages", "/plus/settings/downloads", "/plus/settings/languages"),
        ("tracking", "/plus/settings/downloads", "/plus/settings/tracking"),
        ("preferences", "/plus/settings/preferences", "/plus/settings/preferences"),
        ("ai", "/plus/settings/preferences", "/plus/settings/ai"),
        ("connections", "/plus/settings/connections", "/plus/settings/connections"),
        ("storage", "/plus/settings/connections", "/plus/settings/storage"),
        ("sources", "/plus/settings/connections", "/plus/settings/sources"),
        ("health", "/plus/health/overview", "/plus/health/overview"),
        ("setup", "/plus/health/overview", "/plus/setup"),
        ("agents", "/plus/health/overview", "/plus/settings/agents"),
        ("updates", "/plus/health/overview", "/plus/settings/updates"),
    ],
)
def test_current_category_and_subtab_are_unique_and_cues_decorative(
    active, category_path, subtab_path
):
    nav = navigation(active, household=True, devices=True)
    assert [
        link["attrs"]["href"] for link in nav.links if link["attrs"].get("aria-current") == "page"
    ] == [category_path]
    for link in nav.links:
        assert link["text"].strip()
        assert "tabindex" not in link["attrs"]
        assert len(link["icons"]) == 1
        assert link["icons"][0].get("aria-hidden") == "true"
        assert link["icons"][0].get("focusable") == "false"

    tabs = subtabs(active, household=True, devices=True)
    if subtab_path is None:
        assert tabs.links == []
    else:
        assert [
            link["attrs"]["href"]
            for link in tabs.links
            if link["attrs"].get("aria-current") == "page"
        ] == [subtab_path]


def test_household_permission_and_existing_health_setup_destinations_remain_exact():
    absent_tabs = [link["attrs"]["href"] for link in subtabs("profile", household=False).links]
    present_tabs = [link["attrs"]["href"] for link in subtabs("profile", household=True).links]
    assert "/plus/settings/household" not in absent_tabs
    assert set(present_tabs) - set(absent_tabs) == {"/plus/settings/household"}

    system_tabs = [link["attrs"]["href"] for link in subtabs("health", household=False).links]
    assert "/plus/health/overview" in system_tabs and "/plus/setup" in system_tabs
