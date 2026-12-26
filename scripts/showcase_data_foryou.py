"""Sample suggestions for the For You and AI picks pages of the design preview.

The rows have the same shape ``for_you.recommendations`` returns. Only titles whose
artwork is already in the sample catalog are used, so the same few names repeat and
some of them are in the sample library too.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

FACTS = {
    # id: (year, public score, airing)
    185874: (2026, 91, True),
    182896: (2025, 85, False),
    104276: (2019, 77, False),
    166613: (2026, 81, True),
    11843: (2012, 82, False),
    8888: (2012, 71, False),
    15197: (2013, 72, False),
    180523: (2025, 74, True),
    95396: (2022, 84, False),
    1396: (2008, 89, False),
    100088: (2023, 85, False),
    66732: (2016, 86, False),
    19885: (2010, 85, False),
    "tt15239678": (2024, 82, False),
    "tt0816692": (2014, 85, False),
    "tt9362722": (2023, 84, False),
    "tt0482571": (2006, 82, False),
    "tt1375666": (2010, 84, False),
}
ROWS = {
    "anime": (
        ("top", "Top Picks for You", "", (180523, 185874, 166613, 11843, 182896, 8888, 104276, 15197)),
        ("because_you_liked", "Because You Liked BLEACH", "", (166613, 182896, 180523, 104276)),
        ("airing", "Airing This Season", "", (185874, 180523, 166613)),
        ("hidden_gems", "Hidden Gems", "", (11843, 15197, 8888)),
        ("films", "Anime Films", "", (8888, 15197)),
    ),
    "movies": (
        ("top", "Top Picks for You", "", ("tt0816692", "tt15239678", "tt9362722", "tt0482571", "tt1375666")),
        ("because_you_liked", "Because You Liked Inception", "", ("tt0482571", "tt0816692", "tt15239678")),
        ("new_releases", "New Releases", "", ("tt15239678", "tt9362722")),
        ("hidden_gems", "Top Rated & Acclaimed", "", ("tt0816692", "tt9362722", "tt1375666", "tt0482571")),
    ),
    "tv": (
        ("top", "Top Picks for You", "", (19885, 95396, 1396, 100088, 66732)),
        ("because_you_liked", "Because You Liked Severance", "", (1396, 19885, 100088)),
        ("acclaimed", "Critically Acclaimed", "", (1396, 66732)),
        ("trending", "Trending & On Air", "", (100088, 95396, 19885, 66732)),
    ),
}  # fmt: skip
SAVED = {15197, "tt0482571", 66732}
PICKS = (
    (180523, 8.9, "BLEACH", "You keep finishing stories where the strongest person in the room is "
     "tired of being feared. This one plays that for laughs first and means it later. Twelve "
     "episodes, no filler, and the lead never needs rescuing."),
    (166613, 8.6, "BLEACH", "You rate fast, cruel fights highly but drop shows that only have "
     "fights. The second season spends its time on why these people keep going, and the island "
     "stays strange until the end."),
    (11843, 8.2, "Nichijou", "Something light between the heavy ones. Short sketches, "
     "very dry, easy to stop after any of them. You gave three comedies like this an 8 or more."),
    (8888, 7.7, "Code Geass", "An hour and a half, so it fits tonight. It stands alone, looks far "
     "better than most series, and picks up the one question you liked in Code Geass: who pays "
     "for a clever plan."),
    (182896, 7.4, "My Hero Academia", "You stopped two seasons ago but rated every arc about the "
     "villains higher. The ending is mostly theirs."),
)  # fmt: skip


def _stamp(hours: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def configure(app, routes, catalog, uid: int) -> None:
    from omakase.plus import for_you
    from omakase.plus.db import _connect

    def card(kind: str, key) -> dict:
        row = catalog[kind][key]
        year, score, airing = FACTS[key]
        anime, movie = kind == "anime", kind == "movies"
        film = anime and row.get("episodes") == 1
        return {
            "id": key,
            "kind": {"anime": "anime", "movies": "movie", "tv": "tv"}[kind],
            "tmdb_id": None if anime else row.get("tmdb_id") or key,
            "title": row["title"],
            "href": {"anime": "/plus/catalog/anime/", "movies": "/plus/movies/", "tv": "/plus/tv/"}[
                kind
            ]
            + str(key),
            "poster": f"/plus/media/{key}/poster" if anime else f"/plus/{kind}/{key}/artwork",
            "format": "Anime film"
            if film
            else "Anime series"
            if anime
            else "Movie"
            if movie
            else "TV show",
            "episodes": row.get("episodes") if anime else None,
            "airing": airing,
            "score": score,
            "score_label": "AniList" if anime else "TMDB",
            "year": year,
            "genres": tuple(row.get("genres") or ()) if anime else (),
            "summary": row.get("overview") or "",
            "trailer": None,
            "badge": "Saved" if key in SAVED else "",
            "saved": key in SAVED,
            "request": None,
            "can_request": True,
        }

    async def recommendations(_db, _user_id, category):
        kinds = ("movies", "tv") if category == "screen" else (category,)
        return {
            "category": category,
            "rows": [
                {
                    "key": key,
                    "title": title,
                    "note": note,
                    "kind": kind,
                    "cards": [card(kind, item) for item in items if item in catalog[kind]],
                }
                for kind in kinds
                for key, title, note, items in ROWS[kind]
            ],
            "requests": [],
            "history_unavailable": False,
        }

    for_you.recommendations = recommendations

    db = _connect()
    try:
        picks = [
            {
                "title": catalog["anime"][aid]["title"],
                "media_id": aid,
                "anilist_id": aid,
                "source": "anilist",
                "reasoning": why,
                "best_match_from_history": because,
                "predicted_score": fit,
                "episodes": catalog["anime"][aid].get("episodes"),
                "format": "MOVIE" if catalog["anime"][aid].get("episodes") == 1 else "TV",
                "airing_status": "RELEASING" if FACTS[aid][2] else "FINISHED",
                "genres": catalog["anime"][aid].get("genres") or [],
                "description": catalog["anime"][aid].get("overview") or "",
            }
            for aid, fit, because, why in PICKS
            if aid in catalog["anime"]
        ]
        db.execute(
            "UPDATE run_history SET picks=?, created_at=? WHERE user_id=?",
            (json.dumps(picks), _stamp(5), uid),
        )
        latest = db.execute("SELECT max(id) FROM run_history WHERE user_id=?", (uid,)).fetchone()[0]
        for step, hours in enumerate((170, 520), 1):
            db.execute(
                "INSERT INTO run_history(id,user_id,source,model,picks,created_at)"
                " SELECT ?,user_id,source,model,?,? FROM run_history WHERE id=?",
                (-step, json.dumps(picks[step:]), _stamp(hours), latest),
            )
        db.commit()
    finally:
        db.close()
