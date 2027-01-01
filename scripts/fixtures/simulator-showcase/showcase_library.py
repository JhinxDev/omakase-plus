"""What the showcase server answers, shaped like the replies of the native API.

Field meanings follow `src/omakase/plus/home_shell.py`, `native_tv_library.py` and
`native_tv_test.py`. One difference is deliberate: movies and TV shows carry `artwork_id`,
where the real server sends TMDB addresses that need a key to look up.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from showcase_art import Web, anilist_pictures, content_type, gradient_png, tvmaze_show
from showcase_titles import ANIME, FOUND_ANIME, FOUND_MOVIES, FOUND_TV, MOVIES, TV

PAGE_SIZE = 30
PERSONAL_ID = "a" * 32
HOUSEHOLD_ID = "b" * 32
PROFILE_NAME = "Alex"
ANIME_MINUTES = 24
TV_MINUTES = 52

LIBRARY = [*ANIME, *TV, *MOVIES]
FOUND = [*FOUND_ANIME, *FOUND_TV, *FOUND_MOVIES]
DOMAIN_LABELS = {"anime": "Anime", "movie": "Movies", "tv": "TV Shows"}
STAMP = datetime(2026, 12, 31, 21, 0, tzinfo=timezone.utc)

# Continue Watching, newest first. The first card of each row also feeds the banner.
CONTINUE = {
    "tv": [2001, 2002, 2003, 2004, 2005, 2006, 2007],
    "anime": [1001, 1002, 1003, 1004, 1005, 1006, 1007],
    "movie": [3001, 3002, 3003, 3004, 3005, 3006, 3007],
}
RECENTLY_ADDED = [3010, 1009, 2008, 3009, 1014, 2012, 3011, 1008, 2016]
RECENTLY_WATCHED = [3013, 1011, 2014, 3012, 1012, 2013]
SAVED = [
    ("anime", 1015), ("anime", 99088), ("anime", 1016), ("anime", 9253),
    ("movie", 3014), ("movie", 5001), ("movie", 3015), ("movie", 5002),
    ("tv", 2011), ("tv", 4001), ("tv", 2015), ("tv", 4004),
]  # fmt: skip

ROWS = {
    "continue-tv": ("Continue Watching TV Shows", "continue", "tv",
                    "Resume an episode or play the next one."),
    "continue-anime": ("Continue Watching Anime", "continue", "anime",
                       "Resume anime you are part way through."),
    "continue-movies": ("Continue Watching Movies", "continue", "movie",
                        "Movies with a saved playhead."),
    "ready-to-watch": ("Ready to Watch", "ready", "anime",
                       "Titles verified playable but not started."),
    "recently-added": ("Recently Added", "recent", "all", "The newest titles in your library."),
    "watchlist": ("Watchlist", "watchlist", "anime", "Saved titles waiting to be added."),
    "recently-watched": ("Recently Watched", "recent", "all", "The latest accepted watch activity."),
}  # fmt: skip
DEFAULT_LAYOUT = [
    ("continue-tv", False),
    ("continue-anime", False),
    ("continue-movies", False),
    ("ready-to-watch", False),
    ("recently-added", False),
    ("watchlist", True),
    ("recently-watched", True),
]

FOR_YOU = {
    "anime": [
        ("top", "Top Picks for You",
         [153288, 113717, 99088, 9253, 97986, 5114, 101921, 21234]),
        ("because_you_liked", "Because You Liked Frieren: Beyond Journey's End",
         [457, 113717, 97986, 21366, 21827]),
        ("hidden_gems", "Hidden Gems", [20607, 126403, 99088, 21234, 101921, 457]),
    ],
    "tv": [
        ("top", "Top Picks for You", [4001, 4002, 4003, 4004, 4005, 4006, 4007, 4008]),
        ("acclaimed", "Critically Acclaimed", [4001, 4003, 2014, 4008, 4007, 2013]),
        ("trending", "Trending & On Air", [4010, 4007, 4006, 2007, 2003, 4009]),
    ],
    "movies": [
        ("top", "Top Picks for You", [5001, 5002, 5003, 5004, 5006, 5007, 5008, 5010]),
        ("hidden_gems", "Top Rated & Acclaimed", [3004, 5001, 5002, 3013, 5003, 3003]),
        ("new_releases", "New Releases", [3011, 3010, 3002, 3001]),
    ],
}  # fmt: skip

WATCH_PATH = re.compile(
    r"/plus/watch/(?:(?P<anime>[1-9][0-9]{0,17})/(?P<number>[0-9]{1,4})"
    r"|title/movie/(?P<movie>tt[0-9]{7,10})"
    r"|title/tv/(?P<tv>[1-9][0-9]{0,9})/(?P<season>[0-9]{1,3})/(?P<episode>[1-9][0-9]{0,3}))"
)


class ShowcaseError(ValueError):
    """The request names something the showcase library does not have."""


def imdb_id(title: dict) -> str:
    return f"tt{title['num']:07d}"


def public_id(title: dict) -> str:
    """The identity a recommendation or watchlist card carries."""
    if title["kind"] == "anime":
        return str(title["anilist"])
    return imdb_id(title) if title["kind"] == "movie" else str(title["num"])


def _stamp(hours_ago: int) -> str:
    return (STAMP - timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z")


def _progress(minutes_left: int | None, length: int) -> dict:
    if not minutes_left:
        return {
            "percent": None,
            "position_seconds": None,
            "duration_seconds": None,
            "minutes_left": None,
            "remaining_label": "",
        }
    position = (length - minutes_left) * 60
    return {
        "percent": min(99, max(1, round(100 * position / (length * 60)))),
        "position_seconds": float(position),
        "duration_seconds": float(length * 60),
        "minutes_left": minutes_left,
        "remaining_label": f"{minutes_left} min left",
    }


class Library:
    def __init__(self, web: Web) -> None:
        self.web = web
        self._lock = threading.Lock()
        self._shows: dict[int, dict] = {}
        self._anime_pictures: dict[int, dict] = {}
        self.by_num = {title["num"]: title for title in [*LIBRARY, *FOUND]}
        self.anime_by_id = {t["anilist"]: t for t in [*ANIME, *FOUND_ANIME]}
        self.reset()

    def reset(self) -> None:
        self.layout = [{"id": row_id, "hidden": hidden} for row_id, hidden in DEFAULT_LAYOUT]
        self.spotlight: str | None = "tv"
        self.saved = list(SAVED)
        self.marks: dict[tuple[str, int], dict] = {}
        self.hidden_cards: set[tuple[str, str]] = set()

    # Pictures and episode lists

    def load(self, deadline: float = 40.0) -> None:
        """Read picture addresses and then the pictures, within `deadline` seconds."""
        if self.web.offline:
            return
        started = time.monotonic()

        def left() -> float:
            return deadline - (time.monotonic() - started)

        self._anime_pictures = anilist_pictures(self.web, list(self.anime_by_id))
        shows = [(t["tvmaze"], True) for t in TV] + [(t["tvmaze"], False) for t in FOUND_TV]
        workers = [threading.Thread(target=self.show, args=show, daemon=True) for show in shows]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(max(0.0, left() - 10))
        self.web.warm(
            [
                self.address(title["num"], style, fetch=False)
                for style in ("poster", "banner")
                for title in [*LIBRARY, *FOUND]
            ],
            left(),
        )

    def load_anime_episodes(self) -> None:
        """Run after the server is up, so the first episode list opens at once."""
        for title in ANIME:
            self.show(title["tvmaze"], True)

    def show(self, show_id: int, episodes: bool) -> dict:
        with self._lock:
            known = self._shows.get(show_id)
        if known and (known["episodes"] or not episodes):
            return known
        info = tvmaze_show(self.web, show_id, episodes=episodes)
        if info["poster"] or info["episodes"]:
            with self._lock:
                self._shows[show_id] = info
        return info

    def address(self, number: int, style: str, *, fetch: bool = True) -> str | None:
        """Where the poster or wide picture of one title can be read."""
        title = self.by_num.get(number) or self.anime_by_id.get(number)
        if title is None:
            return None
        key = "poster" if style == "poster" else "wide"
        if title["kind"] == "movie":
            return title.get(key)
        if title["kind"] == "anime":
            return self._anime_pictures.get(title["anilist"], {}).get(key)
        if fetch:
            # A show that was refused at startup gets another try.
            return self.show(title["tvmaze"], False).get(key)
        return self._shows.get(title["tvmaze"], {}).get(key)

    def picture(self, number: int, style: str) -> tuple[bytes, str]:
        if number not in self.by_num and number not in self.anime_by_id:
            raise ShowcaseError("Artwork unavailable")
        data = self.web.get(self.address(number, style)) or self.web.get(self._spare(number, style))
        if data is None:
            size = (200, 300) if style == "poster" else (640, 360)
            data = gradient_png(*size, number)
        return data, content_type(data)

    def _spare(self, number: int, style: str) -> str | None:
        """For a TV show: a smaller poster, or an episode still where there is no wide art."""
        title = self.by_num.get(number)
        if self.web.offline or title is None or title["kind"] != "tv":
            return None
        if style == "poster":
            return self.show(title["tvmaze"], False).get("poster_small")
        if "season" not in title:
            return None
        episodes = self._episodes(title, title["season"])
        return next((e["still"] for e in episodes if e["still"]), None)

    def still(self, kind: str, number: int, season: int, episode: int) -> tuple[bytes, str]:
        title = self.by_num.get(number)
        if title is None or title["kind"] != kind:
            raise ShowcaseError("Artwork unavailable")
        found = next((e for e in self._episodes(title, season) if e["number"] == episode), None)
        data = self.web.get(found and found["still"]) or self.web.get(
            self.address(number, "banner")
        )
        if data is None:
            data = gradient_png(320, 180, number + episode)
        return data, content_type(data)

    def _seasons(self, title: dict) -> dict[int, list[dict]]:
        """Up to three seasons around the one being watched."""
        real: dict[int, list[dict]] = {}
        for item in self.show(title["tvmaze"], True)["episodes"]:
            real.setdefault(item["season"], []).append(item)
        if title["season"] not in real:
            real = {
                season: [
                    {"season": season, "number": n, "name": f"Episode {n}", "summary": "",
                     "runtime": TV_MINUTES, "still": None}
                    for n in range(1, 9)
                ]
                for season in range(1, max(2, title["season"]) + 1)
            }  # fmt: skip
        numbers = sorted(real)
        start = max(0, numbers.index(title["season"]) - 2)
        return {number: real[number] for number in numbers[start : start + 3]}

    def _episodes(self, title: dict, season: int) -> list[dict]:
        if title["kind"] == "tv":
            return self._seasons(title).get(season, [])
        real = {
            item["number"]: item
            for item in self.show(title["tvmaze"], True)["episodes"]
            if item["season"] == 1
        }
        return [
            real.get(n)
            or {"season": 1, "number": n, "name": f"Episode {n}", "summary": "",
                "runtime": ANIME_MINUTES, "still": None}
            for n in range(1, title["episodes"] + 1)
        ]  # fmt: skip

    # What the viewer has done

    def status(self, title: dict) -> str:
        mark = self.marks.get((title["kind"], title["num"]))
        return mark["watch_status"] if mark else title["status"]

    def rating(self, title: dict) -> float | None:
        mark = self.marks.get((title["kind"], title["num"])) or {}
        return mark.get("rating") or title.get("rating")

    def _current(self, title: dict) -> tuple[int, int]:
        """Season and episode that Play would start."""
        if title["kind"] == "anime":
            return 1, min(title["episodes"], title["watched"] + 1)
        return title["season"], title["episode"]

    def _play_path(self, title: dict) -> str:
        if title["kind"] == "movie":
            return f"/plus/watch/title/movie/{imdb_id(title)}"
        season, episode = self._current(title)
        if title["kind"] == "anime":
            return f"/plus/watch/{title['num']}/{episode}"
        return f"/plus/watch/title/tv/{title['num']}/{season}/{episode}"

    def _resume_fraction(self, title: dict) -> float | None:
        if not title["minutes"]:
            return None
        length = {"anime": ANIME_MINUTES, "tv": TV_MINUTES}.get(title["kind"], title.get("length"))
        return round((length - title["minutes"]) / length, 3)

    # Home

    def _card(self, title: dict, *, order: int, **fields) -> dict:
        kind, num = title["kind"], title["num"]
        key = imdb_id(title) if kind == "movie" else str(num)
        season, episode = (None, None) if kind == "movie" else self._current(title)
        card = {
            "id": f"{kind}-{key}",
            "sort_key": f"{kind}:{key}",
            "domain": kind,
            "key": key,
            "title": title["title"],
            "title_id": key,
            "progress": _progress(None, 0),
            "episode": {
                "season": season,
                "episode": episode,
                "next_episode": None,
                "next_playable": False,
            },
            "play_url": f"{self._play_path(title)}?play=1",
            "play_label": "Play",
            "play_action": "play",
            "detail_url": f"/plus/library/{num}",
            "artwork": {
                "landscape": f"artwork/{num}/banner",
                "banner": None,
                "poster": f"artwork/{num}/poster",
            },
            "last_watch_at": _stamp(order),
            "hidden": False,
            "summary": title["summary"],
            "year": title["year"],
            "genres": title["genres"],
            "watch_status": None if self.status(title) == "ready" else self.status(title),
            "rating": self.rating(title),
        }
        if kind == "anime":
            card |= {
                "anilist_id": title["anilist"],
                "progress_episodes": title["watched"],
                "episode_total": title["episodes"],
            }
        else:
            card["tmdb_id"] = num
        return card | fields

    def _continue_card(self, title: dict, order: int) -> dict:
        kind, minutes = title["kind"], title["minutes"]
        if kind == "movie":
            return self._card(
                title,
                order=order,
                subtitle=f"Movie · {title['year']}",
                detail_label=f"{minutes} min left",
                progress=_progress(minutes, title["length"]),
                play_label="Resume",
                play_action="resume",
            )
        season, episode = self._current(title)
        length = ANIME_MINUTES if kind == "anime" else TV_MINUTES
        fields = {"episode_artwork": f"episode-artwork/{kind}/{title['num']}/{season}/{episode}"}
        if minutes:
            fields |= {
                "subtitle": f"S{season} E{episode}",
                "detail_label": f"{minutes} min left",
                "progress": _progress(minutes, length),
                "play_label": f"Resume episode {episode}",
                "play_action": "resume",
            }
        else:
            fields |= {
                "subtitle": f"S{season} E{episode} up next",
                "detail_label": "Up next",
                "play_label": f"Play episode {episode}",
                "play_action": "play-next",
                "episode": {
                    "season": season,
                    "episode": episode,
                    "next_episode": episode,
                    "next_playable": True,
                },
            }
        return self._card(title, order=order, **fields)

    def _row_cards(self, row_id: str) -> list[dict]:
        if row_id.startswith("continue-"):
            domain = ROWS[row_id][2]
            cards = [
                self._continue_card(self.by_num[num], order * 3 + list(CONTINUE).index(domain))
                for order, num in enumerate(CONTINUE[domain])
                if self.status(self.by_num[num]) == "watching"
            ]
            return [
                card
                for card in cards
                if not {(domain, card["id"]), (domain, card["key"])} & self.hidden_cards
            ]
        if row_id == "ready-to-watch":
            return [
                self._card(
                    title,
                    order=40 + order,
                    subtitle="Ready to start",
                    detail_label=f"{title['episodes']} episodes ready",
                )
                for order, title in enumerate(t for t in ANIME if self.status(t) == "ready")
            ]
        if row_id == "recently-added":
            cards = []
            for order, num in enumerate(RECENTLY_ADDED):
                title = self.by_num[num]
                label = {"anime": "Anime", "movie": "Movie", "tv": "TV show"}[title["kind"]]
                cards.append(
                    self._card(
                        title,
                        order=60 + order,
                        id=f"added-{num}",
                        subtitle=f"{label} · {title['year']}",
                        detail_label="Added this week",
                    )
                )
            return cards
        if row_id == "recently-watched":
            return [
                self._card(
                    self.by_num[num],
                    order=80 + order,
                    id=f"recent-{num}",
                    subtitle="Completed",
                    detail_label="Apple TV",
                    play_url=None,
                    play_label="View history",
                    play_action="detail",
                )
                for order, num in enumerate(RECENTLY_WATCHED)
            ]
        cards = []
        for order, (kind, num) in enumerate(self.saved):
            title = self.by_num[num]
            key = public_id(title)
            prefix = {"anime": "", "movie": "Movie · ", "tv": "TV show · "}[kind]
            card = {
                "id": f"watchlist-{kind}-{key}",
                "sort_key": f"watchlist:{kind}:{key}",
                "domain": kind,
                "key": key,
                "title": title["title"],
                "title_id": key,
                "subtitle": f"{prefix}On your watchlist" if prefix else "On your watchlist",
                "detail_label": "Saved for later",
                "progress": _progress(None, 0),
                "episode": {
                    "season": None,
                    "episode": None,
                    "next_episode": None,
                    "next_playable": False,
                },
                "play_url": None,
                "play_label": "Open title",
                "play_action": "detail",
                "detail_url": f"/plus/catalog/{kind}/{key}",
                "artwork": {
                    "landscape": None,
                    "banner": None,
                    "poster": f"watchlist/{title['anilist']}/poster"
                    if kind == "anime"
                    else f"artwork/{num}/poster",
                },
                "last_watch_at": _stamp(100 + order),
                "hidden": False,
                "summary": title["summary"],
                "year": title["year"],
                "genres": title["genres"],
                "watch_status": "planned",
            }
            card["anilist_id" if kind == "anime" else "tmdb_id"] = (
                title["anilist"] if kind == "anime" else num
            )
            cards.append(card)
        return cards

    def _edit_rows(self) -> list[dict]:
        return [
            {
                "id": entry["id"],
                "label": ROWS[entry["id"]][0],
                "description": ROWS[entry["id"]][3],
                "kind": ROWS[entry["id"]][1],
                "hidden": entry["hidden"],
                "position": index + 1,
                "first": index == 0,
                "last": index == len(self.layout) - 1,
            }
            for index, entry in enumerate(self.layout)
        ]

    def home(self) -> dict:
        rows = []
        for entry in self.layout:
            if entry["hidden"]:
                continue
            label, kind, domain, _ = ROWS[entry["id"]]
            cards = self._row_cards(entry["id"])
            rows.append(
                {
                    "id": entry["id"],
                    "label": label,
                    "kind": kind,
                    "domain": domain,
                    "count": len(cards),
                    "cards": cards,
                }
            )
        newest: dict[str, dict] = {}
        for row in rows:
            for card in row["cards"]:
                current = newest.get(card["domain"])
                if card["play_url"] and (
                    current is None or card["last_watch_at"] > current["last_watch_at"]
                ):
                    newest[card["domain"]] = card
        choices = [
            self._banner(card)
            for card in sorted(newest.values(), key=lambda c: c["last_watch_at"], reverse=True)
        ]
        choices.sort(key=lambda banner: banner["domain"] != self.spotlight)
        banner = choices[0] if choices else {
            "domain": "anime", "title": "Welcome back", "title_id": "", "key": "",
            "eyebrow": "Home", "media_detail": "", "progress": _progress(None, 0),
            "play_url": None, "play_label": "Browse", "play_action": "detail",
            "detail_url": "/plus/library", "neutral": True, "series": None,
            "artwork": {"landscape": None, "poster": None}, "last_watch_at": "",
        }  # fmt: skip
        return {
            "profile": {"user_id": 1},
            "banner": banner,
            "banner_choices": choices,
            "rows": rows,
            "layout": {
                "rows": self._edit_rows(),
                "spotlight_domain": self.spotlight,
                "updated_at": "",
            },
            "addable": [
                {"id": e["id"], "label": ROWS[e["id"]][0], "description": ROWS[e["id"]][3]}
                for e in self.layout
                if e["hidden"]
            ],
            "hidden": {"continue-anime": [], "continue-movies": [], "continue-tv": []},
            "empty": not any(row["count"] for row in rows),
            "updated_at": "",
        }

    def _banner(self, card: dict) -> dict:
        eyebrow = DOMAIN_LABELS[card["domain"]]
        if card["episode"]["episode"]:
            eyebrow = f"{eyebrow} · Episode {card['episode']['episode']}"
        return {
            "domain": card["domain"],
            "title": card["title"],
            "title_id": card["title_id"],
            "key": card["key"],
            "eyebrow": eyebrow,
            "media_detail": card["subtitle"],
            "progress": card["progress"],
            "play_url": card["play_url"],
            "play_label": card["play_label"],
            "play_action": card["play_action"],
            "detail_url": card["detail_url"],
            "artwork": card["artwork"],
            "last_watch_at": card["last_watch_at"],
            "neutral": False,
            "series": None,
        }

    def edit_home(self, body: dict) -> dict:
        action = body.get("action")
        target = body.get("target")
        layout = [dict(entry) for entry in self.layout]
        index = next((i for i, e in enumerate(layout) if e["id"] == target), None)
        if action == "spotlight":
            self.spotlight = "movie" if target == "movies" else target
            if self.spotlight not in DOMAIN_LABELS:
                self.spotlight = None
        elif action == "reset":
            layout = [{"id": row_id, "hidden": hidden} for row_id, hidden in DEFAULT_LAYOUT]
        elif action in {"add", "remove"} and index is not None:
            layout[index]["hidden"] = action == "remove"
        elif action in {"move-up", "move-down"} and index is not None:
            other = index + (-1 if action == "move-up" else 1)
            if not 0 <= other < len(layout):
                raise ShowcaseError("That shelf cannot move further")
            layout[index], layout[other] = layout[other], layout[index]
        elif action is None and isinstance(body.get("rows"), list):
            wanted = [
                {"id": row["id"], "hidden": bool(row.get("hidden"))}
                for row in body["rows"]
                if isinstance(row, dict) and row.get("id") in ROWS
            ]
            named = {entry["id"] for entry in wanted}
            layout = wanted + [e | {"hidden": True} for e in layout if e["id"] not in named]
            spotlight = body.get("spotlight_domain")
            if spotlight is not None:
                spotlight = "movie" if spotlight == "movies" else spotlight
                self.spotlight = spotlight if spotlight in DOMAIN_LABELS else None
        else:
            raise ShowcaseError("Choose a Home edit")
        if all(entry["hidden"] for entry in layout):
            raise ShowcaseError("Keep at least one Home shelf visible")
        self.layout = layout
        return {"layout": {"rows": layout, "spotlight_domain": self.spotlight}}

    def hide_continue(self, body: dict) -> dict:
        domain, card_id = body.get("domain"), body.get("card_id")
        if not isinstance(domain, str) or not isinstance(card_id, str):
            raise ShowcaseError("Choose a Continue Watching item")
        self.hidden_cards.add(("movie" if domain == "movies" else domain, card_id))
        return {"ok": True}

    # Library pages

    def _entry(self, title: dict) -> dict:
        kind, num, status = title["kind"], title["num"], self.status(title)
        watching = status == "watching"
        fraction = self._resume_fraction(title) if watching else None
        entry = {
            "id": imdb_id(title) if kind == "movie" else str(num),
            "title": title["title"],
            "watch_path": None if kind == "anime" else self._play_path(title),
            "featured_path": self._play_path(title)
            if watching or (kind == "anime" and status == "ready")
            else None,
            "artwork_id": str(num),
            "summary": title["summary"],
            "progress": fraction,
            "watching": watching,
            "watch_status": "unwatched" if status == "ready" else status,
            "rating": self.rating(title),
            "year": title["year"],
            "genres": title["genres"],
        }
        if kind == "movie":
            return entry | {"note": str(title["year"]), "tmdb_id": num}
        season, episode = self._current(title)
        if watching:
            entry |= {
                "featured_episode": episode,
                "episode_artwork": f"episode-artwork/{kind}/{num}/{season}/{episode}",
            }
        if kind == "tv":
            note = f"S{season} E{episode}" if watching else str(title["year"])
            return entry | {"note": note, "tmdb_id": num}
        mark = self.marks.get((kind, num)) or {}
        watched = mark.get("progress")
        if watched is None:
            watched = title["episodes"] if status == "completed" else title["watched"]
        labels = {"completed": "Completed", "planned": "Planned", "ready": "Ready to start"}
        return entry | {
            "note": f"Episode {episode}" if watching else labels.get(status, status.title()),
            "progress": round(watched / title["episodes"], 3),
            "anilist_id": title["anilist"],
            "progress_episodes": watched,
            "episode_total": title["episodes"],
        }

    def _watchlist_entry(self, title: dict) -> dict:
        entry = {
            "id": public_id(title),
            "title": title["title"],
            "note": "On your watchlist",
            "watch_path": None,
            "summary": title["summary"],
            "watch_status": "planned",
            "year": title["year"],
            "genres": title["genres"],
        }
        if title["kind"] == "anime":
            return entry | {"watchlist_artwork": True, "anilist_id": title["anilist"]}
        return entry | {"artwork_id": str(title["num"]), "tmdb_id": title["num"]}

    def _saved_titles(self, kind: str) -> list[dict]:
        return [self.by_num[num] for saved_kind, num in self.saved if saved_kind == kind]

    def catalog(
        self, kind: str, query: str = "", view: str = "collection", offset: int = 0
    ) -> dict:
        titles = {"anime": ANIME, "movie": MOVIES, "tv": TV}.get(kind)
        if titles is None:
            return {"items": [], "next_offset": None}
        if view == "watchlist":
            entries = [self._watchlist_entry(t) for t in self._saved_titles(kind)]
        else:
            wanted = {"watching": "watching", "watched": "completed"}.get(view)
            entries = [self._entry(t) for t in titles if wanted is None or self.status(t) == wanted]
        if query:
            entries = [e for e in entries if query.casefold() in e["title"].casefold()]
        page = entries[offset : offset + PAGE_SIZE]
        reply = {
            "items": page,
            "next_offset": offset + PAGE_SIZE if offset + PAGE_SIZE < len(entries) else None,
        }
        if view == "watchlist":
            return reply | {"continue_watching": [], "featured": None}
        if not query and offset == 0:
            watching = [self._entry(t) for t in titles if self.status(t) == "watching"]
            reply["continue_watching"] = watching[:8]
            reply["featured"] = (watching or page or [None])[0]
            reply["featured_recent"] = bool(watching)
        return reply

    def _title(self, kind: str, key: str) -> dict:
        title = self.by_num.get(int(key)) if key.isdigit() else None
        if title is None or title["kind"] != kind or title not in LIBRARY:
            raise ShowcaseError("Invalid title")
        return title

    def episodes(self, kind: str, key: str, season: int | None = None, offset: int = 0) -> dict:
        title = self._title(kind, key)
        current_season, current = self._current(title)
        status = self.status(title)
        number = str(title["num"])

        def watched(item_season: int, item: int) -> bool:
            if status == "completed":
                return True
            if kind == "anime":
                return item <= title["watched"]
            return status == "watching" and (item_season, item) < (current_season, current)

        if kind == "anime":
            entries = [
                {
                    "id": str(e["number"]),
                    "title": f"Episode {e['number']}",
                    "note": f"S1 E{e['number']}",
                    "watch_path": f"/plus/watch/{number}/{e['number']}",
                    "watched": watched(1, e["number"]),
                    "progress": self._resume_fraction(title)
                    if status == "watching" and e["number"] == current
                    else None,
                    "episode_artwork": f"episode-artwork/anime/{number}/1/{e['number']}",
                }
                for e in self._episodes(title, 1)
            ]
            extra = {}
        else:
            seasons = self._seasons(title)
            active = season if season in seasons else current_season
            entries = [
                {
                    "id": f"{active}-{e['number']}",
                    "title": e["name"],
                    "note": f"S{active} E{e['number']}",
                    "watch_path": f"/plus/watch/title/tv/{number}/{active}/{e['number']}",
                    "watched": watched(active, e["number"]),
                    "summary": e["summary"],
                    "duration_seconds": e["runtime"] * 60 if e["runtime"] else None,
                    "episode_artwork": f"episode-artwork/tv/{number}/{active}/{e['number']}",
                }
                for e in seasons[active]
            ]
            extra = {
                "seasons": [
                    {
                        "season_number": n,
                        "name": f"Season {n}",
                        "episode_count": len(items),
                        "watched_count": sum(watched(n, e["number"]) for e in items),
                        "playable_count": len(items),
                    }
                    for n, items in seasons.items()
                ],
                "season_count": len(seasons),
                "active_season": active,
            }
        return {
            "items": entries[offset : offset + PAGE_SIZE],
            "next_offset": offset + PAGE_SIZE if offset + PAGE_SIZE < len(entries) else None,
            "title_summary": title["summary"],
        } | extra

    def details(self, path: str) -> dict:
        match = WATCH_PATH.fullmatch(urlsplit(path).path)
        if not match:
            raise ShowcaseError("Details unavailable")
        if match["movie"]:
            title = self._title("movie", str(int(match["movie"][2:])))
            return {
                "title": title["title"],
                "episode_title": "",
                "episode_number": None,
                "note": str(title["year"]),
                "summary": title["summary"],
                "artwork": None,
            }
        kind = "anime" if match["anime"] else "tv"
        title = self._title(kind, match["anime"] or match["tv"])
        season = int(match["season"] or 1)
        number = int(match["number"] or match["episode"])
        episode = next((e for e in self._episodes(title, season) if e["number"] == number), None)
        if episode is None:
            raise ShowcaseError("Details unavailable")
        return {
            "title": title["title"],
            "episode_title": episode["name"],
            "episode_number": number,
            "note": f"Episode {number}" if kind == "anime" else f"S{season} E{number}",
            "summary": episode["summary"] or title["summary"],
            "artwork": f"episode-artwork/{kind}/{title['num']}/{season}/{number}",
        }

    # For You, search and the watchlist

    def recommendation(self, title: dict, *, saved: bool | None = None) -> dict:
        kind = title["kind"]
        owned = title in LIBRARY
        if saved is None:
            saved = title in self._saved_titles(kind)
        poster = backdrop = None
        if kind == "anime":
            poster = self.address(title["num"], "poster")
            backdrop = self.address(title["num"], "banner")
        else:
            poster = f"watchlist/{title['num']}/poster"
        score = title.get("score") or (title.get("rating") and title["rating"] * 10)
        status = self.status(title) if owned else ("planned" if saved else None)
        return {
            "id": public_id(title),
            "kind": kind,
            "title": title["title"],
            "poster_url": poster,
            "backdrop_url": backdrop,
            "summary": title["summary"],
            "request": None,
            "can_request": not owned,
            "year": title["year"],
            "format": {"anime": "Anime series", "movie": "Movie", "tv": "TV show"}[kind],
            "episodes": title.get("episodes"),
            "score": float(score) if score else None,
            "score_label": ("AniList" if kind == "anime" else "TMDB") if score else None,
            "genres": title["genres"],
            "airing": None,
            "trailer_id": None,
            "tmdb_id": None if kind == "anime" else title["num"],
            "owned": owned,
            "saved": saved,
            "watch_status": None if status == "ready" else status,
        }

    def _page(self, category: str, rows: list[tuple[str, str, list[dict]]]) -> dict:
        return {
            "category": category,
            "rows": [
                {"key": key, "title": heading, "cards": cards}
                for key, heading, cards in rows
                if cards
            ],
            "requests": [],
            "warnings": [],
        }

    def for_you(self, category: str) -> dict:
        if category not in FOR_YOU:
            raise ShowcaseError("Choose a For You category")
        lookup = self.anime_by_id if category == "anime" else self.by_num
        return self._page(
            category,
            [
                (key, heading, [self.recommendation(lookup[n]) for n in numbers])
                for key, heading, numbers in FOR_YOU[category]
            ],
        )

    def search(self, query: str) -> dict:
        needle = query.strip().casefold()
        rows = []
        for key, heading, kind in (
            ("anime", "Anime", "anime"),
            ("tv", "TV Shows", "tv"),
            ("movies", "Movies", "movie"),
        ):
            found = [
                self.recommendation(t)
                for t in [*LIBRARY, *FOUND]
                if needle and t["kind"] == kind and needle in t["title"].casefold()
            ]
            rows.append((key, heading, found[:24]))
        return self._page("all", rows)

    def watchlist_all(self) -> dict:
        rows = []
        for key, heading, kind in (
            ("anime", "Anime", "anime"),
            ("movies", "Movies", "movie"),
            ("tv", "TV Shows", "tv"),
        ):
            cards = [
                self.recommendation(t, saved=True)
                | {"owned": False, "can_request": True, "watch_status": "planned"}
                for t in self._saved_titles(kind)
            ]
            rows.append((key, heading, cards))
        return self._page("watchlist", rows)

    def watchlist(self) -> dict:
        return {
            "items": [
                {
                    "id": public_id(t),
                    "title": t["title"],
                    "note": "Saved to Watchlist",
                    "summary": t["summary"],
                    "watchlist_artwork": True,
                }
                for t in self._saved_titles("anime")[:8]
            ],
            "next_offset": None,
        }

    def _find(self, kind: str, key: object) -> dict | None:
        """The title a client names by its card id or media id."""
        for title in [*LIBRARY, *FOUND]:
            if title["kind"] == kind and str(key) in {public_id(title), str(title["num"])}:
                return title
        return None

    def remove_saved(self, body: dict) -> dict:
        kind = "movie" if body.get("kind") == "movies" else body.get("kind")
        title = self._find(kind, body.get("id"))
        before = len(self.saved)
        self._drop_saved(title)
        return {"status": "ok", "removed": len(self.saved) < before}

    def _drop_saved(self, title: dict | None) -> None:
        self.saved = [(kind, num) for kind, num in self.saved if self.by_num[num] != title]

    def track(self, body: dict) -> dict:
        kind, status = body.get("kind"), body.get("status")
        if kind not in DOMAIN_LABELS or not isinstance(status, str):
            raise ShowcaseError("Choose a valid watch status.")
        title = self._find(kind, body.get("imdb_id") or body.get("media_id"))
        if title:
            self._drop_saved(title)
            if status == "planned":
                self.saved.insert(0, (kind, title["num"]))
            if title in LIBRARY:
                self.marks[(kind, title["num"])] = {
                    "watch_status": status,
                    "progress": body.get("progress"),
                    "rating": body.get("score"),
                }
        return {
            "status": "ok",
            "local_saved": True,
            "tracker_status": "local_only",
            "watch_status": status,
            "progress": body.get("progress"),
            "score": body.get("score"),
            "remove_from_for_you": status == "not_for_me",
            "saved_to_watchlist": status == "planned",
            "detail": "Saved to your watch history.",
        }

    # Requests

    def requests(self) -> dict:
        def stages(*labels: str) -> list[dict]:
            return [
                {"stage": stage, "label": label, "state": "done", "occurred_at": _stamp(2)}
                for stage, label in zip(("saved", "checked"), labels)
            ]

        def request(num: int, ready: int, total: int) -> dict:
            title = self.by_num[num]
            return {
                "kind": "tv",
                "title_id": str(num),
                "title": title["title"],
                "state": "partial",
                "label": f"{ready} / {total} episodes ready",
                "status_label": f"{ready} / {total} Ready",
                "detail": f"{ready} of {total} episodes ready to watch",
                "poster": f"artwork/{num}/poster",
                "can_check": True,
                "last_checked_at": _stamp(1),
                "episodes_ready": ready,
                "episodes_expected": total,
                "stages": stages("Request saved", "Sources checked"),
            }

        return {
            "categories": [
                {
                    "key": "active",
                    "title": "Active",
                    "requests": [request(2002, 7, 8), request(2005, 19, 26)],
                },
                {"key": "attention", "title": "Needs attention", "requests": []},
                {"key": "history", "title": "History", "requests": []},
            ]
        }

    def request_title(self, body: dict) -> dict:
        kind, title_id = body.get("kind"), body.get("title_id")
        title = self._find(kind, title_id)
        if title is None:
            raise ShowcaseError("That title cannot be requested")
        return {
            "kind": kind,
            "title_id": title_id,
            "title": title["title"],
            "state": "requested",
            "label": "Requested",
            "detail": "Saved. It will be added to your library.",
            "can_check": True,
            "stages": [
                {"stage": "saved", "label": "Request saved", "state": "done",
                 "occurred_at": _stamp(0)}
            ],
        }  # fmt: skip


def profile() -> dict:
    return {"id": "1", "name": PROFILE_NAME, "has_avatar": False}


def libraries() -> dict:
    return {
        "items": [
            {"id": PERSONAL_ID, "name": "Personal library", "kind": "personal"},
            {"id": HOUSEHOLD_ID, "name": "Family library", "kind": "household"},
        ]
    }
