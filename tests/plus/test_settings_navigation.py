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


def navigation(active="preferences", household=False, devices=False):
    """The list of settings sections the way every settings page draws it."""
    root = Path(__file__).resolve().parents[2] / "src/omakase/plus/templates"
    env = Environment(loader=FileSystemLoader(root), autoescape=select_autoescape(["html"]))
    page = env.get_template("_settings_frame.html").render(
        set_section=active,
        households_enabled=household,
        native_tv_library_enabled=devices,
        csrf_token="f",
        email="fixture@example.test",
        active_page="settings",
    )
    parsed = Navigation()
    parsed.feed(page.split('aria-label="Settings sections"', 1)[1].split("</nav>", 1)[0])
    return parsed


SECTIONS = {
    "overview": "/plus/settings",
    "profile": "/plus/settings/profile",
    "security": "/plus/settings/security",
    "signin": "/plus/auth/google/account",
    "household": "/plus/settings/household",
    "devices": "/plus/settings/devices",
    "downloads": "/plus/settings/downloads",
    "languages": "/plus/settings/languages",
    "tracking": "/plus/settings/tracking",
    "preferences": "/plus/settings/preferences",
    "ai": "/plus/settings/ai",
    "connections": "/plus/settings/connections",
    "storage": "/plus/settings/storage",
    "sources": "/plus/settings/sources",
    "health": "/plus/health/overview",
    "setup": "/plus/setup",
    "agents": "/plus/settings/agents",
    "updates": "/plus/settings/updates",
}


@pytest.mark.parametrize("active", SECTIONS)
def test_every_section_is_listed_and_only_the_open_one_is_marked(active):
    nav = navigation(active, household=True, devices=True)
    listed = [link["attrs"]["href"] for link in nav.links]
    assert len(listed) == len(set(listed))
    assert set(SECTIONS.values()) - {SECTIONS["languages"]} <= set(listed)
    assert [
        link["attrs"]["href"] for link in nav.links if link["attrs"].get("aria-current") == "page"
    ] == [SECTIONS[active]]
    for link in nav.links:
        assert link["text"].strip()
        assert "tabindex" not in link["attrs"]


@pytest.mark.parametrize(
    "option,href",
    [("household", "/plus/settings/household"), ("devices", "/plus/settings/devices")],
)
def test_an_option_that_is_off_is_not_listed(option, href):
    absent = {link["attrs"]["href"] for link in navigation(**{option: False}).links}
    present = {link["attrs"]["href"] for link in navigation(**{option: True}).links}
    assert present - absent == {href}
    assert {"/plus/health/overview", "/plus/setup"} <= absent
