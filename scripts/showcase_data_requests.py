"""Sample requests and downloads for the web app preview.

One request needs attention, three are on the way (downloading, searching, waiting to air)
and four have arrived. Set ``DESIGN_PREVIEW_REQUESTS`` to ``empty`` to see the page with
nothing, or to ``migrating`` to see a library being moved from Real-Debrid. The rows are built with the app's own request model, so they have its real shape.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

GB = 1024**3


def _ago(hours: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _state() -> str:
    return os.environ.get("DESIGN_PREVIEW_REQUESTS", "")


def _empty() -> bool:
    return _state() == "empty"


def _monitor(number: int, *, checked: float | None, fmt: str, release: str, aired: int,
             expected: int, next_in_days: int | None = None, season: int = 1) -> dict:  # fmt: skip
    stamp = None if checked is None else _ago(checked)
    upcoming = None
    if next_in_days is not None:
        upcoming = int((datetime.now(UTC) + timedelta(days=next_in_days)).timestamp())
    return {
        "id": number,
        "active": True,
        "last_checked_at": stamp,
        "last_success_at": stamp,
        "updated_at": stamp,
        "last_result": "",
        "format": fmt,
        "release_status": release,
        "aired_episodes": aired,
        "expected_episodes": expected,
        "next_airing_at": upcoming,
        "season_number": season,
        "search_titles_json": "[]",
    }


def _models(catalog) -> list[dict]:
    from omakase.plus import request_status as status
    from omakase.plus.request_display import decorate_display

    anime, tv, movies = catalog["anime"], catalog["tv"], catalog["movies"]
    found: list[dict] = []

    def add(model: dict, title_id, row, kind: str) -> None:
        decorate_display(model, local_mode=True)
        model["release_year"] = row.get("year") or None
        model["poster_href"] = (
            f"/plus/movies/{title_id}/artwork?variant=poster"
            if kind == "movie"
            else f"/plus/tv/{title_id}/artwork?variant=poster"
            if kind == "tv"
            else f"/plus/media/{title_id}/poster"
        )
        found.append(model)

    def anime_row(aid: int, monitor: dict, asked: float, **facts) -> None:
        row = anime[aid]
        model = status.build_anime(
            anilist_id=aid,
            title=row["title"],
            created_at=_ago(asked),
            monitor=monitor,
            **facts,
        )
        add(model, aid, row, "anime")

    def movie_row(imdb: str, asked: float, **facts) -> None:
        row = movies[imdb]
        code = facts.pop("code", "acquiring")
        changed = facts.pop("changed", asked)
        model = status.build_movie(
            {
                "imdb_id": imdb,
                "code": code,
                "detail": "Waiting for a matching copy to appear in your library.",
                "created_at": _ago(asked),
                "updated_at": _ago(changed),
            },
            title=row["title"],
            **facts,
        )
        add(model, imdb, row, "movie")

    # Needs attention: the last check found nothing that would play.
    anime_row(
        15197,
        _monitor(7, checked=3, fmt="MOVIE", release="FINISHED", aired=1, expected=1),
        50,
        last_run={"outcome": "degraded", "accepted_count": 0, "covered_count": 0},
    )

    # On the way: one downloading, one being searched for, one waiting for its next episode.
    movie_row("tt0816692", 1.2, changed=0.2)
    add(
        status.build_tv(
            tmdb_id=19885,
            title=tv[19885]["title"],
            created_at=_ago(5),
            library_source="local_storage",
            can_check=True,
            provider={
                "submission": "accepted",
                "snapshot": {},
                "checked_at": _ago(0.6),
                "changed_at": _ago(0.6),
            },
        ),
        19885,
        tv[19885],
        "tv",
    )
    anime_row(
        180523,
        _monitor(
            8, checked=2, fmt="TV", release="RELEASING", aired=5, expected=12, next_in_days=4
        ),  # fmt: skip
        120,
        ready_episodes=[1, 2, 3, 4, 5],
    )

    # Arrived lately.
    movie_row("tt15239678", 40, changed=26, code="available", in_library=True, library_at=_ago(26))
    add(
        status.build_tv(
            tmdb_id=1396,
            title=tv[1396]["title"],
            created_at=_ago(90),
            library_at=_ago(50),
            library_source="local_storage",
        ),
        1396,
        tv[1396],
        "tv",
    )
    anime_row(
        104276,
        _monitor(3, checked=74, fmt="TV", release="FINISHED", aired=25, expected=25),
        130,
        playable=True,
        ready_episodes=list(range(1, 26)),
    )
    movie_row(
        "tt0482571", 230, changed=200, code="available", in_library=True, library_at=_ago(200)
    )
    return found


def _item(title: str, key: str, **facts) -> dict:
    """One live download in the shape the transfer collector returns."""
    item = {
        "id": "",
        "hash": "",
        "source": "qbittorrent",
        "source_label": "qBittorrent",
        "title": title,
        "title_key": key,
        "state": "Downloading",
        "state_tone": "progress",
        "state_code": "downloading",
        "percent": 0.0,
        "downloaded_label": "",
        "total_label": "",
        "speed_bps": 0,
        "speed_label": "0 B/s",
        "upspeed_bps": 0,
        "upspeed_label": "0 B/s",
        "eta_label": "",
        "meta": "",
        "seeders_connected": None,
        "seeders_total": None,
        "leechers_connected": None,
        "leechers_total": None,
        "availability": None,
        "seeder_health": None,
        "problem_reason": "",
    }
    item.update(facts)
    return item


def _migration(catalog) -> dict:
    if _state() != "migrating":
        return {"present": False, "active": False}
    return {
        "present": True,
        "active": True,
        "status": "running",
        "percent": 38.5,
        "speed_label": "54.2 MB/s",
        "completed_titles": 41,
        "total_titles": 112,
        "completed_files": 612,
        "total_files": 1586,
        "transferred_label": "1.12 TB",
        "total_label": "2.91 TB",
        "current_title": catalog["anime"][185874]["title"],
        "current_file": "Season 01/Sample.S01E07.1080p.WEB-DL.mkv",
        "eta_label": "9h 20m",
        "failed_count": 2,
    }


def _transfers(catalog) -> dict:
    from omakase.plus import local_library, transfer_activity

    film = catalog["movies"]["tt0816692"]["title"]
    sequel = catalog["anime"][15197]["title"]
    show = catalog["tv"][95396]["title"]

    items = []
    if not _empty():
        speed, upload = 39_900_000, 1_260_000
        items = [
            _item(
                f"{film} (2014) Bluray-2160p",
                transfer_activity.normalize_transfer_title(film),
                id="qb:5c1d9a7e40b2f613",
                percent=62.0,
                downloaded_label=local_library.format_bytes(int(14.8 * GB)),
                total_label=local_library.format_bytes(int(23.9 * GB)),
                speed_bps=speed,
                speed_label=transfer_activity.format_speed(speed),
                upspeed_bps=upload,
                upspeed_label=transfer_activity.format_speed(upload),
                eta_label=transfer_activity.format_eta(250),
                meta="Radarr · Bluray-2160p",
                seeders_connected=42,
                seeders_total=311,
                leechers_connected=6,
                leechers_total=48,
                availability=8.4,
                seeder_health="healthy",
            ),
            _item(
                sequel,
                transfer_activity.normalize_transfer_title(sequel),
                id="qb:9b07e1c4aa35d208",
                state="Stalled",
                state_tone="danger",
                state_code="stalled",
                percent=4.2,
                downloaded_label=local_library.format_bytes(int(0.09 * GB)),
                total_label=local_library.format_bytes(int(2.1 * GB)),
                meta="anime",
                seeders_connected=0,
                seeders_total=0,
                leechers_connected=1,
                leechers_total=3,
                availability=0.31,
                seeder_health="dead",
                problem_reason="No seeders connected",
            ),
            _item(
                f"{show} · S02E01",
                transfer_activity.normalize_transfer_title(show),
                id="sonarr:2231",
                source="sonarr",
                source_label="Sonarr",
                state="Queued",
                state_tone="muted",
                state_code="queued",
                downloaded_label=local_library.format_bytes(0),
                total_label=local_library.format_bytes(int(5.6 * GB)),
                meta="WEBDL-1080p",
            ),
        ]

    by_title = {}
    for item in items:
        stalled = item["state_code"] == "stalled"
        by_title[item["title_key"]] = {
            "count": 1,
            "downloading": int(item["state_code"] == "downloading"),
            "queued": int(item["state_code"] == "queued"),
            "stalled": int(stalled),
            "zero_seeder": int(stalled and item["seeders_total"] == 0),
            "seeders_total": item["seeders_total"] or 0,
            "leechers_total": item["leechers_total"] or 0,
            "problem_reason": item["problem_reason"],
            "speed_bps": item["speed_bps"],
            "speed_label": transfer_activity.format_speed(item["speed_bps"]),
        }

    total, free = 6 * 1024 * GB, int(1.4 * 1024 * GB)
    used = total - free
    download = sum(item["speed_bps"] for item in items)
    upload = sum(item["upspeed_bps"] for item in items)
    codes = [item["state_code"] for item in items]
    return {
        "generated_at": _ago(0),
        "storage": {
            "mounted": True,
            "library_path": "/media/library",
            "import_path": "/media/downloads",
            "disk": {
                "total_bytes": total,
                "used_bytes": used,
                "free_bytes": free,
                "total_label": local_library.format_bytes(total),
                "used_label": local_library.format_bytes(used),
                "free_label": local_library.format_bytes(free),
                "percent": round(used * 100 / total, 1),
                "free_percent": round(free * 100 / total, 1),
            },
            "counts": {},
        },
        "summary": {
            "active_count": len(items),
            "downloading_count": codes.count("downloading"),
            "queued_count": codes.count("queued"),
            "stalled_count": codes.count("stalled"),
            "zero_seeder_count": codes.count("stalled"),
            "download_bps": download,
            "download_label": transfer_activity.format_speed(download),
            "upload_bps": upload,
            "upload_label": transfer_activity.format_speed(upload),
            "migration_bps": 0,
            "migration_label": "0 B/s",
        },
        "migration": _migration(catalog),
        "items": items,
        "by_title": by_title,
        "services": {
            name: {"configured": True, "ok": True, "active": True}
            for name in ("qbittorrent", "radarr", "sonarr")
        },
    }


def configure(app, routes, catalog, uid: int) -> None:
    """Answer the Requests page and its two live addresses with sample data."""
    from omakase.plus import for_you, request_status, transfer_activity

    async def dashboard(_db, _user_id):
        return request_status.group([] if _empty() else _models(catalog))

    async def collect_live_transfers(_db, _user_id, **_kwargs):
        return _transfers(catalog)

    for_you.dashboard = dashboard
    transfer_activity.collect_live_transfers = collect_live_transfers
