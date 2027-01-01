"""Offline self-test: every reply has the fields the apps decode and only paths they accept.

The rules mirror `LiveLibraryModels.swift`, `LiveLibraryClient.swift` and `HomeModels.swift`.
"""

from __future__ import annotations

import json
import re

from showcase_art import Web
from showcase_fixture import API, answer_get, answer_post, picture
from showcase_library import ANIME, MOVIES, TV, Library

PLAY_PATH = re.compile(
    r"/plus/watch/(?:[1-9][0-9]{0,17}/[0-9]{1,4}|title/movie/tt[0-9]{7,10}"
    r"|title/tv/[1-9][0-9]{0,9}/[0-9]{1,3}/[1-9][0-9]{0,3})"
)
REMOTE_ART = re.compile(
    r"https://(?:image\.tmdb\.org/t/p/|s4?\.anilist\.co/file/anilistcdn/)[^?#]+"
)


def check(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def fields(value: dict, where: str, **wanted: type | tuple) -> None:
    for name, kind in wanted.items():
        check(isinstance(value.get(name), kind), f"{where}: {name}={value.get(name)!r}")


def get(library: Library, route: str, size: int = 524_288, **query: str) -> dict:
    status, reply = answer_get(library, route, query)
    check(status == 200, f"{route} {query}: {status}")
    check(len(json.dumps(reply)) <= size, f"{route} is too large")
    return reply


def post(library: Library, route: str, body: dict) -> dict:
    status, reply = answer_post(library, route, body)
    check(status == 200, f"{route} {body}: {status}")
    return reply


def art(library: Library, path: str) -> None:
    found = picture(library, path)
    check(found and found[0] and found[1].startswith("image/"), f"no picture for {path}")


def check_card(library: Library, card: dict) -> None:
    where = f"home card {card.get('id')}"
    fields(card, where, id=str, title=str, title_id=str, subtitle=str, detail_label=str,
           play_label=str, artwork=dict, progress=dict)  # fmt: skip
    check(card["domain"] in {"anime", "movie", "tv"}, f"{where}: domain")
    fields(card["progress"], where, remaining_label=str, percent=(int, type(None)))
    remaining = card["progress"]["remaining_label"]
    check(not remaining or remaining not in card["subtitle"], f"{where}: repeated time left")
    if card["play_url"]:
        check(PLAY_PATH.fullmatch(card["play_url"].split("?")[0]), f"{where}: play_url")
    for path in (card["artwork"]["landscape"], card["artwork"]["poster"]):
        if path:
            art(library, path)
    if card.get("episode_artwork"):
        art(library, card["episode_artwork"])


def check_home(library: Library) -> None:
    home = get(library, "home")
    fields(home["banner"], "banner", title=str, media_detail=str, artwork=dict)
    rows = home["rows"]
    check(len({row["id"] for row in rows}) == len(rows), "repeated Home row")
    for row in rows:
        fields(row, "row", id=str, label=str, cards=list)
        check(row["cards"], f"{row['id']} is empty")
        if row["id"].startswith("continue-"):
            check(len(row["cards"]) >= 6, f"{row['id']} needs six cards")
        check(len({c["id"] for c in row["cards"]}) == len(row["cards"]), f"{row['id']}: ids")
        for card in row["cards"]:
            check_card(library, card)
    for row in home["layout"]["rows"]:
        fields(row, "layout", id=str, label=str, hidden=bool, first=bool, last=bool)
    check(home["layout"]["spotlight_domain"] in {"anime", "movie", "tv"}, "spotlight")


def check_entry(library: Library, entry: dict) -> None:
    where = f"entry {entry.get('id')}"
    fields(entry, where, id=str, title=str, note=str)
    if entry.get("artwork_id"):
        art(library, f"artwork/{entry['artwork_id']}/poster")
        art(library, f"artwork/{entry['artwork_id']}/banner")
    if entry.get("watchlist_artwork"):
        art(library, f"watchlist/{entry['id']}/poster")
    if entry.get("episode_artwork"):
        art(library, entry["episode_artwork"])
    for name in ("watch_path", "featured_path"):
        if entry.get(name):
            check(PLAY_PATH.fullmatch(entry[name]), f"{where}: {name}")


def check_catalogs(library: Library) -> None:
    for kind in ("anime", "movie", "tv"):
        for view in ("collection", "watching", "watched", "watchlist"):
            page = get(library, "catalog", kind=kind, view=view)
            check(page["items"], f"{kind} {view} is empty")
            check(len(page["items"]) <= 30, f"{kind} {view}: too many")
            check(len(page.get("continue_watching") or []) <= 8, f"{kind}: continue")
            check(len({e["id"] for e in page["items"]}) == len(page["items"]), f"{kind}: ids")
            for entry in page["items"]:
                check_entry(library, entry)
        check(len(get(library, "catalog", kind=kind)["items"]) >= 12, f"{kind}: too small")


def check_episodes(library: Library) -> None:
    for kind, titles in (("anime", ANIME), ("tv", TV)):
        for title in titles:
            page = get(library, "episodes", kind=kind, title_id=str(title["num"]))
            check(page["items"] and page["title_summary"], f"{title['title']}: no episodes")
            seasons = page.get("seasons", [])
            check(kind == "anime" or 1 <= len(seasons) <= 3, f"{title['title']}: seasons")
            for season in seasons:
                fields(season, "season", season_number=int, name=str, episode_count=int,
                       watched_count=int, playable_count=int)  # fmt: skip
            for entry in page["items"]:
                check_entry(library, entry)
            path = page["items"][0]["watch_path"]
            details = get(library, "details", size=65_536, path=path)
            fields(details, path, title=str, episode_title=str, note=str, summary=str)
            art(library, details["artwork"])
    for title in MOVIES:
        path = f"/plus/watch/title/movie/tt{title['num']:07d}"
        details = get(library, "details", size=65_536, path=path)
        fields(details, path, title=str, episode_title=str, note=str, summary=str)


def check_recommendations(library: Library, page: dict, category: str, kinds: set) -> None:
    check(page["category"] == category, f"{category}: category")
    check(len(page["rows"]) <= 12, f"{category}: rows")
    check(len({r["key"] for r in page["rows"]}) == len(page["rows"]), f"{category}: row keys")
    for row in page["rows"]:
        cards = row["cards"]
        check(len(cards) <= 30, f"{category}: too many cards")
        check(len({c["kind"] + c["id"] for c in cards}) == len(cards), f"{category}: card keys")
        for card in cards:
            fields(card, "recommendation", id=str, kind=str, title=str, can_request=bool,
                   year=int, score=(float, type(None)))  # fmt: skip
            check(card["kind"] in kinds, f"{category}: {card['kind']}")
            poster, backdrop = card["poster_url"], card["backdrop_url"]
            if poster and poster.startswith("watchlist/"):
                art(library, poster)
            else:
                check(poster is None or REMOTE_ART.fullmatch(poster), f"poster {poster}")
            check(backdrop is None or REMOTE_ART.fullmatch(backdrop), f"backdrop {backdrop}")


def check_discovery(library: Library) -> None:
    for category, kind in (("anime", "anime"), ("tv", "tv"), ("movies", "movie")):
        page = get(library, "for-you", category=category)
        check(len(page["rows"]) == 3, f"{category}: three rows")
        check_recommendations(library, page, category, {kind})
    every = {"anime", "movie", "tv"}
    check_recommendations(library, get(library, "catalog-search", q="the"), "all", every)
    saved = get(library, "watchlist/all")
    check(len(saved["rows"]) == 3, "watchlist rows")
    check_recommendations(library, saved, "watchlist", every)
    top = get(library, "watchlist", size=65_536)["items"]
    check(0 < len(top) <= 8, "watchlist size")
    for entry in top:
        check(re.fullmatch(r"[1-9][0-9]{0,9}", entry["id"]), "watchlist id")
        check_entry(library, entry)


def check_account(library: Library) -> None:
    fields(get(library, "profile"), "profile", id=str, name=str, has_avatar=bool)
    items = get(library, "libraries")["items"]
    check([i["kind"] for i in items] == ["personal", "household"], "two libraries")
    check(all(re.fullmatch(r"[0-9a-f]{32}", i["id"]) for i in items), "library ids")
    categories = get(library, "requests")["categories"]
    check([c["key"] for c in categories] == ["active", "attention", "history"], "requests")
    for request in categories[0]["requests"]:
        fields(request, "request", kind=str, title_id=str, title=str, state=str, label=str,
               detail=str, poster=str)  # fmt: skip
        art(library, request["poster"])
    check(get(library, "device")["expires_in"] > 0, "device")
    check(len(post(library, "device", {})["device_token"]) == 43, "pairing token")


def check_buttons(library: Library) -> None:
    saved = get(library, "watchlist/all")["rows"][0]["cards"]
    reply = post(library, "watchlist/remove", {"kind": "anime", "id": saved[0]["id"]})
    check(reply == {"status": "ok", "removed": True}, f"remove: {reply}")
    check(len(get(library, "watchlist/all")["rows"][0]["cards"]) == len(saved) - 1, "removed")

    entry = get(library, "catalog", kind="anime")["items"][0]
    reply = post(library, "track", {"kind": "anime", "media_id": entry["anilist_id"],
                                    "status": "completed", "score": 9.0})  # fmt: skip
    check(reply["status"] == "ok" and reply["detail"], "track")
    again = get(library, "catalog", kind="anime", q=entry["title"])["items"][0]
    check(again["watch_status"] == "completed" and again["rating"] == 9.0, "rate")

    movie = get(library, "for-you", category="movies")["rows"][0]["cards"][0]
    post(library, "track", {"kind": "movie", "imdb_id": movie["id"], "status": "planned"})
    titles = [c["title"] for c in get(library, "watchlist/all")["rows"][1]["cards"]]
    check(movie["title"] in titles, "plan to watch")
    reply = post(library, "for-you/request", {"kind": "movie", "title_id": movie["id"]})
    check(reply["title_id"] == movie["id"] and reply["detail"], "request")

    order = [row["id"] for row in get(library, "home")["layout"]["rows"]]
    post(library, "home/layout", {"action": "move-down", "target": order[0]})
    check(get(library, "home")["layout"]["rows"][1]["id"] == order[0], "move")
    post(library, "home/layout", {"action": "spotlight", "target": "anime"})
    check(get(library, "home")["banner"]["domain"] == "anime", "spotlight")
    post(library, "home/layout", {"action": "reset"})
    for row_id in ("watchlist", "recently-watched"):
        post(library, "home/layout", {"action": "add", "target": row_id})
    check_home(library)
    rows = [{"id": row_id, "hidden": row_id != "continue-tv"} for row_id in order]
    post(library, "home/layout", {"rows": rows, "spotlight_domain": "tv"})
    check([r["id"] for r in get(library, "home")["rows"]] == ["continue-tv"], "save layout")
    post(library, "home/layout", {"action": "reset"})
    card = get(library, "home")["rows"][0]["cards"][0]
    post(library, "home/continue/hide", {"domain": card["domain"], "card_id": card["id"]})
    left = get(library, "home")["rows"][0]["cards"]
    check(card["id"] not in [c["id"] for c in left], "hide from Continue Watching")


def self_test() -> int:
    library = Library(Web(offline=True))
    numbers = [*library.by_num, *(a for a in library.anime_by_id if a not in library.by_num)]
    check(len(numbers) == len(set(numbers)), "two titles share a picture number")
    check_home(library)
    check_catalogs(library)
    check_episodes(library)
    check_discovery(library)
    check_account(library)
    check_buttons(library)
    check(API.endswith("/library/"), "API prefix")
    print(f"SHOWCASE_SELF_TEST_OK titles={len(library.by_num)}")
    return 0
