"""Sample data for the movie, TV and related title pages of the web app.

It adds what the cached catalog does not have, so every case can be looked at: a show with
specials, a season that is not loaded and a season that has not aired; a saved place in an
episode; genres and a trailer; "More like this"; one anime that is not in the library; the
cleanup review, which normally opens only after a form post; and request details.
"""

import json
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi import Request

# TMDB and IMDb ids of the sample titles.
SEVERANCE, BREAKING_BAD, SHERLOCK, DUNE_TWO = 95396, 1396, 19885, "tt15239678"
# An anime that is deliberately not in the sample library. It borrows the artwork of
# another season of the same series.
CATALOG_ANIME, CATALOG_ART = 21459, 104276
TRAILER = {"id": "aqz-KE-bpKQ"}
OLD = "2026-01-01T00:00:00Z"

TV_GENRES = {
    95396: ["Drama", "Mystery", "Sci-Fi"],
    1396: ["Crime", "Drama"],
    100088: ["Action", "Adventure", "Drama"],
    66732: ["Drama", "Mystery", "Sci-Fi"],
    19885: ["Crime", "Mystery"],
}
MOVIE_GENRES = {
    "tt15239678": ["Science Fiction", "Adventure"],
    "tt0816692": ["Adventure", "Drama", "Science Fiction"],
    "tt1375666": ["Action", "Science Fiction", "Adventure"],
    "tt9362722": ["Animation", "Action", "Adventure"],
    "tt0482571": ["Drama", "Mystery"],
}

SEVERANCE_TWO = [
    "Hello, Ms. Cobel",
    "Goodbye, Mrs. Selvig",
    "Who Is Alive?",
    "Woe's Hollow",
    "Trojan's Horse",
    "Attila",
    "Chikhai Bardo",
    "Sweet Vitriol",
    "The After Hours",
    "Cold Harbor",
]
BREAKING_BAD_TWO = [
    "Seven Thirty-Seven",
    "Grilled",
    "Bit by a Dead Bee",
    "Down",
    "Breakage",
    "Peekaboo",
    "Negro y Azul",
    "Better Call Saul",
    "4 Days Out",
    "Over",
    "Mandala",
    "Phoenix",
    "ABQ",
]


def _weekly(first: str, count: int) -> list[str]:
    from datetime import date, timedelta

    start = date.fromisoformat(first)
    return [(start + timedelta(weeks=step)).isoformat() for step in range(count)]


def _season(number: int, episodes: int, air_date: str, *, loaded: bool = True) -> dict:
    return {
        "season_number": number,
        "name": "Specials" if number == 0 else f"Season {number}",
        "episode_count": episodes,
        "air_date": air_date,
        "episodes_loaded": loaded,
    }


def _add_episodes(db, uid: int, tmdb: int, season: int, titles, dates) -> None:
    for number, (title, aired) in enumerate(zip(titles, dates, strict=True), 1):
        entry = {"episode_number": number, "title": title, "air_date": aired, "overview": ""}
        db.execute(
            "INSERT OR IGNORE INTO tv_episodes(user_id,tmdb_id,season_number,episode_number,"
            "metadata_json,watched,watch_source,plex_present,updated_at)"
            " VALUES(?,?,?,?,?,0,'manual',0,?)",
            (uid, tmdb, season, number, json.dumps(entry), OLD),
        )


def _shows(db, uid: int) -> None:
    extra = {
        SEVERANCE: [_season(2, 10, "2025-01-17"), _season(3, 2, "2027-03-12")],
        BREAKING_BAD: [
            _season(0, 2, "2009-02-17"),
            _season(2, 13, "2009-03-08"),
            _season(3, 13, "2010-03-21", loaded=False),
        ],
        SHERLOCK: [_season(5, 0, "2027-07-04", loaded=False)],
    }
    rows = db.execute(
        "SELECT tmdb_id, metadata_json FROM tv_catalog WHERE user_id=?", (uid,)
    ).fetchall()
    for tmdb, raw in rows:
        metadata = json.loads(raw)
        metadata["genres"] = TV_GENRES.get(tmdb, [])
        if tmdb == SEVERANCE:
            metadata["trailer"] = TRAILER
        more = extra.get(tmdb, [])
        have = {season["season_number"] for season in metadata.get("seasons", [])}
        metadata["seasons"] = sorted(
            metadata.get("seasons", []) + [s for s in more if s["season_number"] not in have],
            key=lambda season: season["season_number"],
        )
        db.execute(
            "UPDATE tv_catalog SET metadata_json=? WHERE user_id=? AND tmdb_id=?",
            (json.dumps(metadata), uid, tmdb),
        )
    _add_episodes(db, uid, SEVERANCE, 2, SEVERANCE_TWO, _weekly("2025-01-17", 10))
    _add_episodes(db, uid, SEVERANCE, 3, ["Episode 1", "Episode 2"], _weekly("2027-03-12", 2))
    _add_episodes(db, uid, BREAKING_BAD, 0, ["Good Cop Bad Cop", "Wedding Day"], ["2009-02-17"] * 2)
    _add_episodes(db, uid, BREAKING_BAD, 2, BREAKING_BAD_TWO, _weekly("2009-03-08", 13))


def _saved_place(db, uid: int) -> None:
    """The player also records a local file's position under the episode's own name."""
    db.execute(
        "INSERT OR IGNORE INTO cloud_playback_resumes(user_id,file_key,title,position_seconds,"
        "duration_seconds,updated_at) VALUES(?,?,'',?,?,?)",
        (uid, f"named:tv:{SEVERANCE}:1:2", 1980, 3180, time.time() - 20 * 3600),
    )


def _similar(catalog, kind: str, identifier: str) -> list[dict]:
    """The other titles of the same kind, in the shape the recommender returns."""
    found = []  # id, row, address, format, episode count, poster address
    if kind == "movie":
        for imdb, row in catalog["movies"].items():
            if identifier not in {imdb, str(row.get("tmdb_id"))}:
                poster = f"/plus/movies/{imdb}/artwork?variant=poster"
                found.append((imdb, row, f"/plus/movies/{imdb}", "Movie", None, poster))
    elif kind == "tv":
        for tmdb, row in catalog["tv"].items():
            if identifier != str(tmdb):
                poster = f"/plus/tv/{tmdb}/artwork?variant=poster"
                found.append((tmdb, row, f"/plus/tv/{tmdb}", "TV", None, poster))
    else:
        for aid, row in catalog["anime"].items():
            if identifier != str(aid):
                href, poster = f"/plus/catalog/anime/{aid}", f"/plus/media/{aid}/poster"
                found.append((aid, row, href, "TV", row.get("episodes"), poster))
    return [
        {
            "id": key,
            "kind": kind,
            "href": href,
            "title": row["title"],
            "year": row.get("year"),
            "format": fmt,
            "episodes": episodes if isinstance(episodes, int) else None,
            "poster": poster,
            "airing": False,
            "score": 94 - index * 3,
        }
        for index, (key, row, href, fmt, episodes, poster) in enumerate(found)
    ]


def _cleanup(catalog) -> dict:
    anime = catalog["anime"]
    eligible = [
        {
            "monitor_id": number,
            "title": anime[aid]["title"],
            "season_number": season,
            "eligible_provider_count": eligible,
            "retained_asset_count": kept,
            "local_file_count": files,
            "source": "Real-Debrid",
            "existing_removal_id": existing,
            "existing_removal_status": "queued" if existing else None,
        }
        for number, aid, season, eligible, kept, files, existing in (
            (5, 11843, 1, 0, 0, 12, None),
            (6, 8888, 1, 1, 0, 1, None),
            (3, 104276, 4, 0, 2, 25, 4),
        )
    ]
    return {
        "eligible": eligible,
        "eligible_ids": [item["monitor_id"] for item in eligible],
        "blocked": [{"monitor_id": 1, "reason": "Another library uses this title"}],
        "confirmation": "REMOVE 3 COMPLETED TITLES",
        "requested_count": 4,
        "source": "Real-Debrid",
        "local_only": True,
        "cloud_only": True,
    }


def _catalog_card() -> dict:
    return {
        "id": CATALOG_ANIME,
        "anilist_id": CATALOG_ANIME,
        "title": "My Hero Academia",
        "year": 2016,
        "format": "TV",
        "status": "FINISHED",
        "episode_total": 13,
        "description": (
            "Izuku Midoriya was born without a quirk in a world where almost everyone has one. "
            "After the greatest hero sees what he does in the one moment it counts, Izuku gets "
            "the chance to earn a power and a place at the school that trains heroes."
        ),
        "genres": ["Action", "Comedy", "School"],
        "studio": "Bones",
        "trailer": TRAILER,
        "poster_url": f"/plus/media/{CATALOG_ART}/poster",
        "url": f"/plus/catalog/anime/{CATALOG_ANIME}",
        "media_type": "anime",
        "watch_status": "unknown",
        "progress": None,
        "rating": None,
    }


SEARCH = {
    "enabled": True,
    "headline": "1 release passed the checks and 2 did not.",
    "candidates": [
        {
            "title": "Interstellar.2014.2160p.BluRay.HDR.DTS-HD.MA.5.1-SAMPLE",
            "indexer": "Sample indexer",
            "seeders": 311,
            "accepted": True,
            "text": "no reason was recorded",
        },
        {
            "title": "Interstellar.2014.1080p.WEB-DL.FRENCH-SAMPLE",
            "indexer": "Sample indexer",
            "seeders": 58,
            "accepted": False,
            "text": "the audio is not in English",
        },
        {
            "title": "Interstellar.2014.CAM-SAMPLE",
            "indexer": "Second sample indexer",
            "seeders": 4,
            "accepted": False,
            "text": "the picture was recorded in a cinema",
        },
    ],
}


def _files(folder: str, names: list[str], size: int) -> list:
    """Sample file records for the delete review, in the shape the local library returns."""
    return [
        SimpleNamespace(
            relpath=f"{folder}/{name}", path=Path(folder) / name, size=size + index * 41_000_000
        )
        for index, name in enumerate(names)
    ]


SAMPLE_FILES = {
    SEVERANCE: _files(
        "TV/Severance (2022)/Season 01",
        [f"Severance - S01E{n:02d} - 2160p WEB-DL DV HDR10 Atmos.mkv" for n in range(1, 10)],
        2_400_000_000,
    ),
    DUNE_TWO: _files(
        "Movies/Dune Part Two (2024)",
        ["Dune.Part.Two.2024.2160p.UHD.BluRay.REMUX.HDR.TrueHD.Atmos-SAMPLE.mkv"],
        23_900_000_000,
    ),
}


def configure(app, routes, catalog, uid: int) -> None:
    from fastapi.responses import HTMLResponse
    from fastapi.routing import APIRoute

    from omakase.plus import for_you, local_library, movies_store, request_candidates
    from omakase.plus.catalog_search import AnimeCatalogSearch
    from omakase.plus.db import _connect
    from omakase.plus.movies import MovieService

    db = _connect()
    try:
        _shows(db, uid)
        _saved_place(db, uid)
        for imdb, names in MOVIE_GENRES.items():
            if imdb in catalog["movies"]:
                movies_store.save_movie_genres(
                    db, uid, imdb, [{"id": n, "name": name} for n, name in enumerate(names, 1)]
                )
        db.commit()
    finally:
        db.close()

    for name in ("local_tv_files", "local_movie_files"):
        real = getattr(local_library, name)

        def listed(db, user_id, title_id, _real=real):
            return SAMPLE_FILES.get(title_id) or _real(db, user_id, title_id)

        setattr(local_library, name, listed)

    movie_detail = MovieService.detail

    async def detail(self, user_id, imdb_id):
        card = await movie_detail(self, user_id, imdb_id)
        if card and imdb_id == DUNE_TWO:
            card["trailer"] = TRAILER
        return card

    MovieService.detail = detail

    anime_detail = AnimeCatalogSearch.detail

    async def catalog_detail(self, media_id):
        if media_id == CATALOG_ANIME:
            return _catalog_card()
        return await anime_detail(self, media_id)

    AnimeCatalogSearch.detail = catalog_detail

    real_request = for_you.request_detail

    async def request_detail(db, user_id, kind, title_id):
        from showcase_data_requests import _models

        for model in _models(catalog):
            if model["kind"] == kind and str(model["title_id"]) == str(title_id):
                return model
        return await real_request(db, user_id, kind, title_id)

    for_you.request_detail = request_detail
    page_block = request_candidates.page_block

    def search(db, user_id, kind, title_id):
        if (kind, str(title_id)) != ("movie", "tt0816692"):
            return page_block(db, user_id, kind, title_id)
        checked = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 1800))
        return {**SEARCH, "checked_at": checked}

    request_candidates.page_block = search

    def render(request, name, **context):
        user = SimpleNamespace(id=uid, email="alex.morgan@example.com")
        shared = routes._product_context(request, user, active_page="library")
        return routes.templates.TemplateResponse(request, name, {**shared, **context})

    async def similar(request: Request, kind: str, identifier: str):
        items = _similar(catalog, kind, identifier)
        if not items:
            return HTMLResponse("", 204)
        discover = "movies" if kind == "movie" else kind
        return render(request, "_similar_rail.html", items=items, discover_kind=discover)

    async def cleanup(request: Request, empty: int = 0):
        sample = _cleanup(catalog)
        if empty:
            sample.update(eligible=[], eligible_ids=[], blocked=[])
        return render(request, "bulk_cleanup.html", cleanup=sample, csrf_token="preview")

    for path, endpoint in (
        ("/plus/similar/{kind}/{identifier}", similar),
        ("/plus/demo/titles/bulk-cleanup", cleanup),
    ):
        app.router.routes.insert(0, APIRoute(path, endpoint, methods=["GET"]))
