"""Sample data and page set-up for the next web design, used by showcase_preview.py.

``python scripts/showcase_preview.py --design next ...`` runs the real app with the
templates in ``templates_next`` and the styles in ``static/next``. Pages that have no
next template yet keep the current one. Everything here is sample data in a temporary
folder: local storage playback, a mixed Continue Watching list, a watchlist, requests
and receipts, so each screen can be judged with something on it.
"""

from __future__ import annotations

import io
import json
import mimetypes
import time
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from importlib import import_module
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src" / "omakase" / "plus" / "templates_next"
STATIC = ROOT / "src" / "omakase" / "plus" / "static" / "next"

PATHS = {
    "/plus/watchlist",
    "/plus/requests",
    "/plus/requests/status",
    "/plus/api/transfers/live",
    "/plus/receipts",
    "/plus/connections",
    "/plus/agents",
}
PREFIXES = (
    "/plus/series/",
    "/plus/history/",
    "/plus/similar/",
    "/plus/watch/",
    "/plus/requests/",
    "/plus/receipts/",
)

# Written for this preview. The cached catalog has no synopsis for these titles.
ANIME = {
    185874: (
        "The war with the Quincy reaches the Royal Palace. Ichigo has to accept where his power "
        "really comes from before he can stand against the king who has already seen the ending.",
        ["Action", "Adventure", "Supernatural"],
    ),
    182896: (
        "Heroes and villains commit everything to one last stand. Deku carries the hopes of "
        "everyone who came before him into the fight he has been training for since the first day.",
        ["Action", "Drama"],
    ),
    104276: (
        "Deku starts an internship with a hero who sees the future, and meets a frightened girl "
        "he could not save the first time. The class then prepares for a very different stage.",
        ["Action", "Comedy", "School"],
    ),
    166613: (
        "Gabimaru and the other convicts go deeper into the island in search of the elixir, and "
        "find that its immortal keepers have plans of their own.",
        ["Action", "Historical", "Supernatural"],
    ),
    11843: (
        "Three friends at an all-boys school turn boredom into an art form. Short, dry and very "
        "silly sketches about doing almost nothing after class.",
        ["Comedy", "Slice of Life"],
    ),
    8888: (
        "In Europe a young officer leads a unit of Elevens on missions nobody expects them to "
        "survive, and one pilot fights as if he has already died once.",
        ["Mecha", "Military", "Film"],
    ),
    15197: (
        "Akito and Leila return from the front with new pilots, and learn how far their own "
        "command is prepared to go.",
        ["Mecha", "Military", "Film"],
    ),
    180523: (
        "A player wakes up inside the game as her own character, two hundred years after she lost. "
        "Everyone remembers her as the villain, so she decides to look the part.",
        ["Action", "Fantasy"],
    ),
}
RESUMES = {
    # kind, id, season, episode, position, duration, hours ago
    ("tv", 95396, 1, 2, 1980, 3180, 20),
    ("movie", "tt15239678", 0, 0, 6900, 9960, 47),
    ("movie", "tt0482571", 0, 0, 1500, 7800, 190),
}
ANIME_RESUME = {185874: (3, 58, 10), 104276: (5, 22, 19)}
FINISHED = {11843: 9, 8888: 8}
HOURS_AGO = {185874: 2, 182896: 26, 104276: 72, 166613: 120}
TV_HOURS_AGO = {95396: 20, 1396: 49, 100088: 98, 66732: 170, 19885: 400}
NOT_ADDED = {"tt0816692", 19885}


def area_modules() -> list:
    return [
        import_module(path.stem)
        for path in sorted(Path(__file__).parent.glob("design_preview_*.py"))
    ]


def reachable() -> tuple[set[str], tuple[str, ...]]:
    """The addresses the preview may open, including the ones each area adds."""
    areas = area_modules()
    paths = PATHS.union(*(getattr(area, "PATHS", set()) for area in areas))
    prefixes = PREFIXES + tuple(p for area in areas for p in getattr(area, "PREFIXES", ()))
    return paths, prefixes


def _iso(hours_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def prepare_catalog(catalog) -> None:
    """Add synopses, genres and recent watch times before the account is filled."""
    for aid, row in catalog["anime"].items():
        overview, genres = ANIME.get(aid, ("", []))
        row["overview"], row["genres"] = row.get("overview") or overview, genres
        if aid in HOURS_AGO:
            row["sample_last_viewed_at"] = _iso(HOURS_AGO[aid])


def seed(db, uid: int, catalog) -> None:
    """Turn the finished sample account into one with things in progress."""
    row = db.execute("SELECT library_id FROM personal_libraries WHERE user_id=?", (uid,)).fetchone()
    library_id = str(row[0])
    for kind, title_id, season, episode, position, duration, hours in RESUMES:
        key = f"preview:{kind}:{title_id}:{season}:{episode}"
        db.execute(
            """INSERT INTO web_playback_resumes(target_key,user_id,library_id,domain,canonical_id,
               season_number,episode_number,media_version,duration_seconds,position_seconds,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (key, uid, library_id, kind, str(title_id), season, episode, "0" * 64, duration,
             position, time.time() - hours * 3600),
        )  # fmt: skip
    for tmdb, hours in TV_HOURS_AGO.items():
        db.execute(
            "UPDATE tv_episodes SET updated_at=? WHERE user_id=? AND tmdb_id=?",
            (_iso(hours), uid, tmdb),
        )
        db.execute(
            "UPDATE tv_history SET updated_at=? WHERE user_id=? AND tmdb_id=?",
            (_iso(hours), uid, tmdb),
        )
    db.execute(
        "UPDATE tv_episodes SET watched=0 WHERE user_id=? AND tmdb_id=95396 AND episode_number>1",
        (uid,),
    )
    db.execute(
        "UPDATE tv_history SET status='completed', rating=9.5 WHERE user_id=? AND tmdb_id=66732",
        (uid,),
    )
    db.execute("UPDATE tv_episodes SET watched=1 WHERE user_id=? AND tmdb_id=66732", (uid,))
    for tmdb, metadata in db.execute(
        "SELECT tmdb_id, metadata_json FROM tv_catalog WHERE user_id=?", (uid,)
    ).fetchall():
        details = json.loads(metadata)
        for season in details.get("seasons", []):
            season["name"] = f"Season {season['season_number']}"
        details["in_collection"] = tmdb not in NOT_ADDED
        db.execute(
            "UPDATE tv_catalog SET metadata_json=? WHERE user_id=? AND tmdb_id=?",
            (json.dumps(details), uid, tmdb),
        )
    db.execute("DELETE FROM tv_history WHERE user_id=? AND tmdb_id=19885", (uid,))
    db.execute("UPDATE tv_episodes SET watched=0 WHERE user_id=? AND tmdb_id=19885", (uid,))
    for imdb in ("tt15239678", "tt0482571"):
        db.execute(
            "UPDATE movie_history SET status='watching', rating=NULL, rating_source='none',"
            " updated_at=? WHERE user_id=? AND imdb_id=?",
            (_iso(47), uid, imdb),
        )
    db.execute("DELETE FROM movie_history WHERE user_id=? AND imdb_id='tt0816692'", (uid,))
    for index, imdb in enumerate(("tt9362722", "tt1375666")):
        db.execute(
            "UPDATE movie_history SET rating=?, status_updated_at=?, updated_at=?"
            " WHERE user_id=? AND imdb_id=?",
            (9.5 - index, _iso(210 + 300 * index), _iso(210 + 300 * index), uid, imdb),
        )
    _seed_watchlist(db, uid, catalog)
    layout = ["continue-anime", "continue-movies", "continue-tv", "ready-to-watch", "watchlist"]
    from omakase.plus import home_layout

    home_layout.save_layout(db, uid, [{"id": row, "hidden": False} for row in layout])


def _seed_watchlist(db, uid: int, catalog) -> None:
    from omakase.plus import product_views

    columns = {row[1] for row in db.execute("PRAGMA table_info(media_watchlist)")}
    if not columns or not hasattr(product_views, "saved_media_watchlist"):
        return
    movie = catalog["movies"].get("tt0816692")
    show = catalog["tv"].get(19885)
    entries = []
    if movie:
        entries.append(("movie", "tt0816692", movie))
    if show:
        entries.append(("tv", "19885", show))
    for index, (kind, canonical, row) in enumerate(entries):
        values = {
            "user_id": uid,
            "kind": kind,
            "canonical_id": canonical,
            "media_id": row.get("tmdb_id"),
            "title": row["title"],
            "year": int(row["year"]) if str(row.get("year") or "").isdigit() else None,
            "poster_url": (
                f"/plus/movies/{canonical}/artwork?variant=poster"
                if kind == "movie"
                else f"/plus/tv/{canonical}/artwork?variant=poster"
            ),
            "added_at": _iso(30 + index * 40),
            "created_at": _iso(30 + index * 40),
        }
        used = {key: value for key, value in values.items() if key in columns}
        db.execute(
            f"INSERT INTO media_watchlist({','.join(used)}) VALUES({','.join('?' * len(used))})",
            tuple(used.values()),
        )


def configure(app, routes, catalog, uid: int, *, templates: bool = True) -> None:
    """Point the running demo at the next templates and at local storage playback."""
    from fastapi import HTTPException
    from fastapi.responses import FileResponse, HTMLResponse, Response
    from fastapi.routing import APIRoute
    from jinja2 import ChoiceLoader, FileSystemLoader

    from omakase.plus import home_shell, local_library, product_views, web_playback_navigation
    from omakase.plus.providers import playback

    environment = routes.templates.env
    if templates:
        environment.loader = ChoiceLoader([FileSystemLoader(str(TEMPLATES)), environment.loader])
    environment.auto_reload = True

    playback.select = lambda _db, _user_id: playback.Selection(
        playback.PROVIDERS["local"], "local", "saved"
    )
    web_playback_navigation.enabled = lambda: True
    local_library.local_movie_ids = lambda _db, _user_id: {
        imdb for imdb in catalog["movies"] if imdb not in NOT_ADDED
    }
    local_library.local_tv_ids = lambda _db, _user_id: {
        tmdb for tmdb in catalog["tv"] if tmdb not in NOT_ADDED
    }
    local_library.local_tv_episode_ids = lambda _db, _user_id, tmdb_id: (
        set()
        if tmdb_id in NOT_ADDED
        else {
            (1, number)
            for number, _ in enumerate(catalog["tv"].get(tmdb_id, {}).get("episodes") or [], 1)
        }
    )

    def ready(aid: int, count: int) -> list[int]:
        return list(range(1, (5 if aid == 180523 else count) + 1))

    def anime_episodes(db, user_id, monitor_id):
        row = db.execute(
            "SELECT anilist_id, expected_episodes FROM media_monitors WHERE user_id=? AND id=?",
            (user_id, monitor_id),
        ).fetchone()
        return dict.fromkeys(ready(int(row[0]), int(row[1] or 1))) if row else {}

    local_library.local_anime_episodes = anime_episodes
    demo_titles = product_views.library_titles

    def titles(db, *, user_id, lifecycle="active", state="all", **filters):
        cards = demo_titles(db, user_id=user_id, lifecycle="all", state="all", **filters)
        for card in cards:
            aid = int(card["anilist_id"])
            have = ready(aid, card["required"])
            card.update(
                usable=len(have),
                plex_visible=0,
                usable_episodes=have,
                plex_visible_episodes=[],
                status_label="Ready",
                last_source_label="Omakase",
                provider_summary="Local storage",
                new_episode_available=bool(card.get("next_episode")),
            )
            if aid in FINISHED:
                card.update(
                    lifecycle="completed",
                    lifecycle_label="Finished",
                    watch_status="completed",
                    progress_episodes=card["episode_total"],
                    progress_percent=100,
                    next_episode=None,
                    new_episode_available=False,
                    score_ten=FINISHED[aid],
                )
            if len(have) < card["required"]:
                card.update(state="acquiring", status_label="Downloading")
            if aid in ANIME_RESUME:
                episode, percent, minutes = ANIME_RESUME[aid]
                card.update(
                    partial_playback=True,
                    play_episode=episode,
                    play_label="Resume",
                    play_url=(card.get("episode_play_urls") or {}).get(
                        episode, card.get("play_url")
                    ),
                    episode_resume={"percent": percent, "minutes_left": minutes},
                )
        return [
            card
            for card in cards
            if (lifecycle in {"all", "active"} or card["lifecycle"] == lifecycle)
            and (state == "all" or card["state"] == state)
        ]

    product_views.library_titles = routes.library_titles = titles
    demo_detail = product_views.title_detail

    def detail(db, *, user_id, monitor_id):
        title = demo_detail(db, user_id=user_id, monitor_id=monitor_id)
        if title:
            title["genres"] = ANIME.get(int(title["anilist_id"]), ("", []))[1]
            title["audio_languages"] = ["Japanese", "English"]
            title["subtitle_languages"] = ["English", "French"]
        return title

    product_views.title_detail = routes.title_detail = detail
    if hasattr(home_shell, "library_titles"):
        home_shell.library_titles = titles

    def show(kind: str, identifier: int):
        if kind == "tv":
            return catalog["tv"].get(identifier)
        from omakase.plus.db import _connect

        db = _connect()
        try:
            row = db.execute(
                "SELECT anilist_id FROM media_monitors WHERE id=?", (identifier,)
            ).fetchone()
        finally:
            db.close()
        return catalog["anime"].get(int(row[0])) if row else None

    @lru_cache(maxsize=256)
    def still(path: str, number: int) -> bytes:
        """Cut a different 16:9 window out of the title's own artwork for each episode."""
        from PIL import Image

        with Image.open(path) as image:
            image = image.convert("RGB")
            width, height = image.size
            wide = width / height >= 1.3
            zoom = (1.0, 1.7, 1.45, 2.0, 1.6, 1.85)[number % 6] if wide else 1.0
            box_w = min(width, height * 16 / 9) / zoom
            box_h = box_w * 9 / 16
            across = (0.5, 0.12, 0.86, 0.42, 0.7, 0.28)[number % 6]
            down = (0.3, 0.2, 0.55, 0.1, 0.42, 0.7)[number % 6]
            left, top = (width - box_w) * across, (height - box_h) * down
            image = image.crop((int(left), int(top), int(left + box_w), int(top + box_h)))
            image = image.resize((640, 360), Image.LANCZOS)
            out = io.BytesIO()
            image.save(out, "WEBP", quality=82)
            return out.getvalue()

    async def episode_still(kind: str, identifier: int, season: int, episode: int = 0):
        row = show(kind, identifier)
        if row is None:
            raise HTTPException(404)
        body = still(str(row["banner"]), episode or season)
        return Response(body, media_type="image/webp", headers={"Cache-Control": "max-age=3600"})

    async def anime_still(identifier: int, episode: int):
        return await episode_still("anime", identifier, episode)

    async def event_still(event: int):
        from omakase.plus.db import _connect

        db = _connect()
        try:
            row = db.execute(
                "SELECT w.monitor_id, e.episode FROM watch_events e"
                " JOIN watch_entries w ON w.id=e.watch_entry_id WHERE e.id=?",
                (event,),
            ).fetchone()
        finally:
            db.close()
        if row is None:
            raise HTTPException(404)
        return await episode_still("anime", int(row[0]), int(row[1] or 1))

    async def tv_still(identifier: int, season: int, episode: int):
        return await episode_still("tv", identifier, season, episode)

    async def episode_list(kind: str, identifier: int):
        row = show(kind, identifier)
        count = row.get("episodes", 0) if row else 0
        count = len(count) if isinstance(count, list) else int(count or 0)
        return {str(number): {"title": "", "artwork": True} for number in range(1, count + 1)}

    async def similar(kind: str, identifier: str):
        return HTMLResponse("", 204)

    async def next_asset(asset_name: str):
        target = (STATIC / asset_name).resolve()
        if target.parent != STATIC.resolve() or not target.is_file():
            raise HTTPException(404)
        kind = "font/woff2" if target.suffix == ".woff2" else mimetypes.guess_type(target.name)[0]
        return FileResponse(target, media_type=kind, headers={"Cache-Control": "no-store"})

    for path, endpoint in (
        ("/plus/static/next/{asset_name}", next_asset),
        ("/plus/series/artwork/anime/{identifier}/{episode}", anime_still),
        ("/plus/series/artwork/tv/{identifier}/{season}/{episode}", tv_still),
        ("/plus/history/artwork/anime/{event}", event_still),
        ("/plus/history/artwork/tv/{identifier}/{season}/{episode}", tv_still),
        ("/plus/series/episodes/{kind}/{identifier}", episode_list),
        ("/plus/similar/{kind}/{identifier}", similar),
    ):
        app.router.routes.insert(0, APIRoute(path, endpoint, methods=["GET"]))

    # Each area keeps its own sample data in scripts/design_preview_<area>.py.
    for module in area_modules():
        module.configure(app, routes, catalog, uid)


def closed_page(templates, request, heading: str, detail: str, status: int):
    """A normal page for anything the preview cannot do, instead of raw JSON."""
    return templates.TemplateResponse(
        request,
        "preview_closed.html",
        {"heading": heading, "detail": detail, "active_page": "", "synthetic_review": True},
        status_code=status,
    )
