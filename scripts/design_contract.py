"""Compare one page in the current and the next design, on the same sample data.

    python scripts/design_contract.py library movies "library?lifecycle=completed" ...

Prints every form action, form field, link and data hook that the current page has and
the next one does not. An empty report means nothing a person can press went missing.
Start both previews first: the current look with ``--design sample --port 4416`` and the
next one with ``--design next --port 4417`` (change with --current and --next).
"""

from __future__ import annotations

import argparse
import re
import urllib.request
from collections import defaultdict
from html.parser import HTMLParser
from http.cookiejar import CookieJar

# Hooks that only position or decorate the old markup, or belong to the old shell.
IGNORE = {
    "data-poster", "data-fallback-title", "data-status-tone", "data-fact-tone", "data-genre",
    "data-1p-ignore", "data-lpignore", "data-bwignore", "data-series-backdrop",
    "data-history-fallback", "data-history-artwork-label", "data-poster-fallback",
}  # fmt: skip


class Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.forms: dict[str, set[str]] = defaultdict(set)
        self.links: set[str] = set()
        self.hooks: set[str] = set()
        self.stack: list[str] = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        self.hooks |= {name for name in values if name.startswith("data-")} - IGNORE
        if tag == "form":
            action = shape(values.get("action") or "(this page)")
            self.stack.append(f"{(values.get('method') or 'get').upper()} {action}")
            self.forms[self.stack[-1]]  # noqa: B018 - records a form without fields
        elif tag in {"input", "select", "textarea", "button"} and values.get("name"):
            if self.stack:
                self.forms[self.stack[-1]].add(values["name"])
        elif tag == "a" and (values.get("href") or "").startswith("/plus/"):
            self.links.add(shape(values["href"]))
        if values.get("formaction") and self.stack:
            self.forms[self.stack[-1]].add("formaction " + shape(values["formaction"]))

    def handle_endtag(self, tag):
        if tag == "form" and self.stack:
            self.stack.pop()


def shape(url: str) -> str:
    """Drop ids and query values, keep which address and which parameters."""
    path, _, query = url.split("#")[0].partition("?")
    path = re.sub(r"/(tt)?\d+(?=/|$)", "/N", path)
    names = sorted({part.split("=")[0] for part in query.split("&") if part})
    return path + ("?" + "&".join(names) if names else "")


def load(base: str, path: str) -> Page:
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
    opener.open(base + "/plus/home", timeout=30).read()
    page = Page()
    page.feed(opener.open(base + path, timeout=30).read().decode("utf-8"))
    return page


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+")
    parser.add_argument("--current", default="http://127.0.0.1:4416")
    parser.add_argument("--next", default="http://127.0.0.1:4417")
    args = parser.parse_args()
    for name in args.paths:
        path = "/plus/" + name.removeprefix("/plus/").lstrip("/")
        old, new = load(args.current, path), load(args.next, path)
        print(f"\n== {path}")
        found = False
        for form, fields in sorted(old.forms.items()):
            missing = fields - new.forms.get(form, set())
            if form not in new.forms or missing:
                found = True
                print("  form ", form, "MISSING" if form not in new.forms else sorted(missing))
        for label, a, b in (("link ", old.links, new.links), ("hook ", old.hooks, new.hooks)):
            for item in sorted(a - b):
                found = True
                print(" ", label, item)
        if not found:
            print("  nothing missing")


if __name__ == "__main__":
    main()
