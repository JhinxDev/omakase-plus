"""The answers native apps are built against, kept in ``contracts/native-app/``.

An Android app that pairs with a synthetic library asks this server, and every
answer must match its file. A failure here means a change that the apps will see:
check ``docs/native-app-api.md`` and the Apple, Android and future clients first.

To rewrite the files after a change that is meant, run this file once with
``OMAKASE_UPDATE_NATIVE_CONTRACTS=1`` and read the diff.

Values that differ on every run (codes, tokens, ids and times) are checked for
their shape and replaced by fixed synthetic ones.

The `system` fixture is imported from the module that defines it so pytest can
resolve it here; Ruff sees that as an unused redefinition, hence the file-level noqa.
"""

# ruff: noqa: F401, F811

import json
import os
import re
from pathlib import Path

import httpx
from starlette.testclient import TestClient

from omakase.plus import connections, native_tv_test
from omakase.plus.media_store import upsert_asset
from omakase.plus.media_sync import _inventory_fingerprint
from omakase.plus.providers.contracts import ProviderFile, ProviderItem
from tests.plus.test_direct_playback_routes import Stream, manifest
from tests.plus.test_native_tv_test import (
    DEVICES_PAGE,
    LIBRARY_API,
    ORIGIN,
    browser,
    system,
)

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "native-app"
UPDATE = "OMAKASE_UPDATE_NATIVE_CONTRACTS"

# Every file name starts with its key; the movie has no original file on purpose.
FILES = {
    "anime01": "Fixture Episode S01E01.mkv",
    "movie01": "Fixture Movie 2025.mkv",
    "series01": "Fixture Series S01E01.mkv",
    "series02": "Fixture Series S01E02.mkv",
}
HASHES = {key: letter * 40 for key, letter in zip(FILES, "abcd", strict=True)}
ART = "https://image.tmdb.org/t/p/w780/"

MEDIA_ID = "0123456789abcdef0123456789abcdef"
MEDIA_TOKEN = "m" * 43
_TIME = (r"[0-9]{10}(\.[0-9]+)?", 1_800_000_000.0)
_DATE = (r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", "2027-01-15T08:00:00Z")
CHANGING = {
    "device_token": (r"[A-Za-z0-9_-]{43}", "d" * 43),
    "user_code": (r"[2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4}", "ABCD-2345"),
    "media_id": (r"[0-9a-f]{32}", MEDIA_ID),
    "media_token": (r"[A-Za-z0-9_-]{43}", MEDIA_TOKEN),
    "media_url": (
        r"/plus/api/native-tv-test/v1/direct/[0-9a-f]{32}/[A-Za-z0-9_-]{43}",
        f"/plus/api/native-tv-test/v1/direct/{MEDIA_ID}/{MEDIA_TOKEN}",
    ),
    "library_id": (r"[0-9a-f]{32}", "fedcba9876543210fedcba9876543210"),
    "saved_at": _TIME,
    "resume_updated_at": _TIME,
    "last_watch_at": _DATE,
}


def fixed(value, key=""):
    """Replace what changes from run to run, after checking that its shape did not."""
    if isinstance(value, dict):
        return {name: fixed(item, name) for name, item in value.items()}
    if isinstance(value, list):
        return [fixed(item, key) for item in value]
    if key not in CHANGING or value is None:
        return value
    shape, synthetic = CHANGING[key]
    assert re.fullmatch(shape, str(value)), f"{key} changed its shape"
    return synthetic


def real_debrid():
    """A synthetic Real-Debrid account that holds the four files above."""
    downloads = []

    def answer(request):
        if request.url.host == "3.stream.real-debrid.com":
            playlist = request.url.path.endswith(".m3u8")
            return httpx.Response(200, stream=Stream(manifest().encode() if playlist else b"ts"))
        path = request.url.path.removeprefix("/rest/1.0/")
        if path == "torrents":
            return httpx.Response(
                200,
                json=[
                    {"id": key, "filename": name, "hash": HASHES[key], "status": "downloaded"}
                    for key, name in FILES.items()
                ],
            )
        if path == "downloads":
            return httpx.Response(
                200, json=downloads, headers={"X-Total-Count": str(len(downloads))}
            )
        if path.startswith("torrents/info/"):
            key = path.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json={
                    "id": key,
                    "hash": HASHES[key],
                    "status": "downloaded",
                    "files": [{"id": 1, "path": "/" + FILES[key], "bytes": 60, "selected": 1}],
                    "links": ["https://real-debrid.com/d/" + key],
                },
            )
        if path == "unrestrict/link":
            key = next(key for key in FILES if key.encode() in request.content)
            row = {"filename": FILES[key], "filesize": 60, "streamable": 1}
            original = {"download": "https://download.real-debrid.com/synthetic/" + key}
            downloads.append(
                row
                | {"id": "download" + key, "link": "https://real-debrid.com/d/" + key}
                | ({} if key == "movie01" else original)
            )
            return httpx.Response(200, json=row | {"id": "generated" + key})
        if path.startswith("streaming/mediaInfos/"):
            return httpx.Response(200, json={"duration": 1440, "size": 60})
        if path.startswith("streaming/transcode/"):
            return httpx.Response(
                200, json={"apple": {"high": "https://3.stream.real-debrid.com/v.m3u8"}}
            )
        raise AssertionError(path)

    return answer


def seed(db):
    db.execute("UPDATE media_monitors SET expected_episodes=1,release_status='FINISHED' WHERE id=1")
    db.execute(
        "INSERT INTO anime_synopses VALUES (100,'A keeper follows the light across the bay.',0)"
    )
    upsert_asset(
        db,
        monitor_id=1,
        torrent_hash=HASHES["anime01"],
        source_title="Fixture Episode",
        rd_torrent_id="anime01",
        status="downloaded",
        usable_coverage=[1],
        inventory_fingerprint=_inventory_fingerprint(
            ProviderItem(
                "anime01",
                "Fixture Episode",
                "downloaded",
                100,
                0,
                0,
                (ProviderFile("1", "/" + FILES["anime01"], 60, True),),
                HASHES["anime01"],
            )
        ),
        inventory_verified_at="2026-01-01T00:00:00Z",
    )
    db.execute(
        """INSERT INTO movie_catalog(
               user_id,imdb_id,tmdb_id,title,year,overview,poster_url,backdrop_url,
               identity_verified,updated_at
           ) VALUES(1,'tt0000001',7,'Fixture Movie',2025,'A lighthouse film.',?,?,1,'fixture')""",
        (ART + "movie-poster.jpg", ART + "movie-backdrop.jpg"),
    )
    series = {
        "title": "Fixture Series",
        "in_collection": True,
        "year": 2024,
        "overview": "A harbour crew keeps the lamps lit.",
        "genres": ["Drama", "Mystery"],
        "poster_url": ART + "series-poster.jpg",
        "backdrop_url": ART + "series-backdrop.jpg",
        "seasons": [{"season_number": 1, "name": "Season 1", "episode_count": 2}],
    }
    db.execute("INSERT INTO tv_catalog VALUES(1,1,?,'fixture')", (json.dumps(series),))
    db.execute(
        "INSERT INTO for_you_requests(user_id,kind,title_id,title) VALUES(1,'tv',1,'Fixture Series')"
    )
    held = {"library": {"provider": "Real-Debrid", "episodes": [[1, 1], [1, 2]]}}
    db.execute(
        "INSERT INTO tv_provider_requests(user_id,title_id,submission,snapshot_json) "
        "VALUES(1,1,'observed',?)",
        (json.dumps(held),),
    )
    for number, name in ((1, "Low Tide"), (2, "High Tide")):
        episode = {"title": name, "overview": f"{name} reaches the harbour."}
        episode["air_date"] = f"2024-01-0{number}"
        db.execute(
            """INSERT INTO tv_episodes(
                   user_id,tmdb_id,season_number,episode_number,metadata_json,watched,
                   watch_source,plex_present,updated_at
               ) VALUES(1,1,1,?,?,0,'none',0,'fixture')""",
            (number, json.dumps(episode)),
        )
    db.commit()


def answers(system, monkeypatch):
    app, db, sessions, options = system
    monkeypatch.setenv("OMAKASE_NATIVE_TV_LIBRARY", "1")
    monkeypatch.setenv("OMAKASE_PLUS_REVIEW_MODE", "true")
    preferences = {"realdebrid_api_key": "owner-token", "preferred_playback_provider": "realdebrid"}
    monkeypatch.setattr(
        connections, "_read", lambda _, actor, key: preferences.get(key, "") if actor == 1 else ""
    )

    async def episode_names(_db, _identity):
        return {1: {"title": "Arrival", "summary": "The keeper arrives.", "duration_seconds": 1440}}

    monkeypatch.setattr(native_tv_test, "anime_series_metadata", episode_names)
    options.debrid = real_debrid()
    seed(db)
    owner, csrf = browser(app, sessions[1])
    device = TestClient(app, base_url=ORIGIN)
    replies = {}

    def keep(name, response, status=200):
        assert response.status_code == status, f"{name}: {response.status_code} {response.text}"
        replies[name] = response.json()
        return replies[name]

    pairing = keep("device-begin", device.post(LIBRARY_API + "/device?kind=android-tv"))
    device.headers["Authorization"] = "Bearer " + pairing["device_token"]
    keep("device-pending", device.get(LIBRARY_API + "/device"), 202)
    owner.post(
        DEVICES_PAGE,
        data={"csrf_token": csrf, "action": "approve", "device_code": pairing["user_code"]},
    )
    linked = keep("device-linked", device.get(LIBRARY_API + "/device"))
    assert 2_591_900 <= linked["expires_in"] <= 2_592_000
    linked["expires_in"] = 2_592_000
    keep("profile", device.get(LIBRARY_API + "/profile"))

    def play(path, **body):
        return device.post(LIBRARY_API + "/play", json={"watch_path": path} | body)

    episode = "/plus/watch/title/tv/1/1/1"
    direct = keep("play-direct", play(episode, engine="direct"))
    assert direct["media_url"].endswith(f"/{direct['media_id']}/{direct['media_token']}")
    media = f"{LIBRARY_API}/media/{direct['media_id']}"
    checkpoint = {"seq": 1, "position_seconds": 600.0}
    keep("resume", device.post(media + "/resume", json=checkpoint))
    keep("access", device.get(media + "/access"))
    keep("play-hls", play(episode))
    keep("error", play("/plus/watch/title/movie/tt0000001", engine="direct"), 415)

    keep("home", device.get(LIBRARY_API + "/home"))
    for kind in ("anime", "movie", "tv"):
        keep(f"catalog-{kind}", device.get(LIBRARY_API + "/catalog", params={"kind": kind}))
    keep("details", device.get(LIBRARY_API + "/details", params={"path": "/plus/watch/1/1"}))
    seasons = {"kind": "tv", "title_id": "1"}
    keep("episodes", device.get(LIBRARY_API + "/episodes", params=seasons))
    anime = {"kind": "anime", "title_id": "1"}
    keep("episodes-anime", device.get(LIBRARY_API + "/episodes", params=anime))
    return {name: fixed(reply) for name, reply in replies.items()}


def test_native_app_answers_match_the_contract_files(system, monkeypatch):
    produced = answers(system, monkeypatch)
    if os.getenv(UPDATE) == "1":
        CONTRACTS.mkdir(parents=True, exist_ok=True)
        for name, reply in produced.items():
            text = json.dumps(reply, indent=2) + "\n"
            (CONTRACTS / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")
    assert sorted(path.stem for path in CONTRACTS.glob("*.json")) == sorted(produced)
    for name, reply in produced.items():
        saved = json.loads((CONTRACTS / f"{name}.json").read_text(encoding="utf-8"))
        assert reply == saved, f"{name}.json no longer matches the server"
