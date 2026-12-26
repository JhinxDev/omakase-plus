"""Tests for AniList missing-entry sync, seeder diagnostics, delete incomplete requests, and color coding."""

from __future__ import annotations

import asyncio
import json
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from omakase.plus import (
    anilist,
    connections,
    for_you,
    local_library,
    movie_fallback,
    package_receipts,
    request_status,
    transfer_activity,
)
from omakase.plus.media_store import upsert_monitor
from omakase.plus.secrets import store_secret
from omakase.plus.watch.anilist_sync import process_tracker_outbox
from omakase.plus.watch.models import WatchEvent
from omakase.plus.watch.service import ingest_watch_event
from tests.plus.test_local_ui_and_transfers import (
    _clear_login_state as _clear_login_state,  # noqa: F401
)
from tests.plus.test_local_ui_and_transfers import (
    _signup_local,
)
from tests.plus.test_local_ui_and_transfers import (
    client as client,  # noqa: F401
)


def _csrf_from_html(html: str) -> str:
    marker = 'name="csrf_token" value="'
    start = html.find(marker)
    assert start != -1
    start += len(marker)
    end = html.find('"', start)
    return html[start:end]


def test_anilist_404_not_found_on_unlisted_media_syncs_new_entry(client: TestClient, monkeypatch):
    uid = _signup_local(client)
    monkeypatch.setenv("OMAKASE_TRACKER_SYNC_WRITE_ENABLED", "true")

    queries: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        q = payload.get("query", "")
        v = payload.get("variables") or {}
        queries.append((q, v))
        if "Viewer { id }" in q:
            return httpx.Response(200, json={"data": {"Viewer": {"id": 999}}})
        if "MediaList(" in q:
            return httpx.Response(
                404,
                json={
                    "data": {"MediaList": None},
                    "errors": [{"message": "Not Found.", "status": 404}],
                },
            )
        if "SaveMediaListEntry" in q:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "SaveMediaListEntry": {
                            "id": 777123,
                            "mediaId": v["mediaId"],
                            "status": v.get("status", "CURRENT"),
                            "progress": v.get("progress", 0),
                        }
                    }
                },
            )
        return httpx.Response(500)

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr(anilist.httpx, "Client", lambda *a, **kw: real_client(transport=transport))

    # Direct ensure_in_planning also handles 404 Not Found gracefully.
    planned = anilist.ensure_in_planning("oauth-token", 204389)
    assert planned["created"] is True
    assert planned["entry"]["id"] == 777123

    # Full outbox flow for an anime not yet on the user's AniList list.
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        store_secret(db, uid, "anilist_oauth_token", "oauth-token")
        monitor_id = upsert_monitor(
            db,
            user_id=uid,
            anilist_id=204389,
            title="A Wild Last Boss Appeared! Season 2",
            format="TV",
            expected_episodes=10,
            active=True,
        )
        db.commit()
        res = ingest_watch_event(
            db,
            user_id=uid,
            monitor_id=monitor_id,
            event=WatchEvent.progress(episode=4, source="apple_tv", event_key="ep-4"),
        )
        assert res.outbox_id is not None
        out = process_tracker_outbox(db, outbox_id=res.outbox_id, now="2026-12-04T05:30:00Z")
        assert out["synced"] == 1
        row = db.execute(
            "SELECT sync_state, remote_entry_id, last_error FROM tracker_sync_outbox WHERE id=?",
            (res.outbox_id,),
        ).fetchone()
        assert row["sync_state"] == "synced"
        assert row["remote_entry_id"] == 777123
        assert not row["last_error"]

    # Non-missing 500 or malformed 404 must still fail loudly.
    def bad_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={"data": None, "errors": [{"message": "Rate limited", "status": 429}]},
        )

    bad_transport = httpx.MockTransport(bad_handler)
    monkeypatch.setattr(
        anilist.httpx, "Client", lambda *a, **kw: real_client(transport=bad_transport)
    )
    try:
        anilist.get_authenticated_media_entry("oauth-token", 204389)
        raise AssertionError("expected httpx.HTTPStatusError for non-404 GraphQL error payload")
    except httpx.HTTPStatusError:
        pass


def test_transfer_activity_extracts_seeders_leechers_availability_and_stall_reasons(
    client: TestClient,
):
    uid = _signup_local(client)
    fixture_qb = "test-" + "qb-creds"
    fixture_key = "test-" + "sonarr-key"

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v2/auth/login":
            return httpx.Response(200, text="Ok.")
        if path == "/api/v2/transfer/info":
            return httpx.Response(200, json={"dl_info_speed": 2_000_000, "up_info_speed": 100_000})
        if path == "/api/v2/torrents/info":
            return httpx.Response(
                200,
                json=[
                    {
                        "hash": "deaddeaddeaddeaddeaddeaddeaddeaddeaddead",
                        "name": "Ray.Donovan.S06E08.Who.Once.Was.Dead.1080p",
                        "category": "sonarr",
                        "state": "stalledDL",
                        "progress": 0.731,
                        "total_size": 1_000_000_000,
                        "completed": 731_000_000,
                        "dlspeed": 0,
                        "upspeed": 0,
                        "eta": 8640000,
                        "num_seeds": 0,
                        "num_complete": 0,
                        "num_leechs": 4,
                        "num_incomplete": 6,
                        "availability": 0.734,
                    },
                    {
                        "hash": "alivealivealivealivealivealivealivealive",
                        "name": "Mr.Inbetween.S03.1080p.HULU.WEBRip",
                        "category": "sonarr",
                        "state": "downloading",
                        "progress": 0.5,
                        "total_size": 4_000_000_000,
                        "completed": 2_000_000_000,
                        "dlspeed": 2_000_000,
                        "upspeed": 0,
                        "eta": 1000,
                        "num_seeds": 45,
                        "num_complete": 172,
                        "num_leechs": 3,
                        "num_incomplete": 22,
                        "availability": 1.0,
                    },
                ],
            )
        if path == "/api/v3/queue":
            return httpx.Response(
                200,
                json={
                    "records": [
                        {
                            "id": 991,
                            "downloadId": "DEADDEADDEADDEADDEADDEADDEADDEADDEADDEAD",
                            "series": {"title": "Ray Donovan"},
                            "episode": {"seasonNumber": 6, "episodeNumber": 8},
                            "size": 1_000_000_000,
                            "sizeleft": 269_000_000,
                            "status": "warning",
                            "trackedDownloadState": "downloading",
                            "errorMessage": "The download is stalled with no connections",
                            "quality": {"quality": {"name": "WEBDL-1080p"}},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        connections.save_connection(
            db, uid, "qbittorrent", url="http://192.0.2.10:8080", api_key=fixture_qb
        )
        connections.save_connection(
            db, uid, "sonarr", url="http://192.0.2.10:8989", api_key=fixture_key
        )
        data = asyncio.run(
            transfer_activity.collect_live_transfers(
                db, uid, transport=httpx.MockTransport(handler)
            )
        )

    assert data["summary"]["stalled_count"] == 1
    assert data["summary"]["zero_seeder_count"] == 1
    by_hash = {item["hash"]: item for item in data["items"]}

    dead = by_hash["DEADDEADDEADDEADDEADDEADDEADDEADDEADDEAD"]
    assert dead["seeders_connected"] == 0
    assert dead["seeders_total"] == 0
    assert dead["leechers_connected"] == 4
    assert dead["leechers_total"] == 6
    assert dead["seeder_health"] == "dead"
    assert dead["state_tone"] == "danger"
    assert "No seeders in swarm" in dead["problem_reason"]
    assert "73%" in dead["problem_reason"]

    alive = by_hash["ALIVEALIVEALIVEALIVEALIVEALIVEALIVEALIVE"]
    assert alive["seeders_connected"] == 45
    assert alive["seeders_total"] == 172
    assert alive["leechers_total"] == 22
    assert alive["seeder_health"] == "healthy"
    assert alive["problem_reason"] == ""

    assert data["by_title"]["ray donovan"]["zero_seeder"] == 1
    assert "No seeders in swarm" in data["by_title"]["ray donovan"]["problem_reason"]


def test_local_mode_replaces_stale_cloud_copy_and_deletes_incomplete_requests(
    client: TestClient, monkeypatch
):
    uid = _signup_local(client)

    sonarr_deletes: list[str] = []
    qb_deletes: list[str] = []
    radarr_deletes: list[str] = []

    class FakeSonarr:
        async def _request(self, method: str, path: str, *, json_body=None):
            if method == "GET" and path == "/api/v3/series":
                return [{"id": 77, "tmdbId": 2316}]
            if method == "DELETE":
                sonarr_deletes.append(path)
                return None
            return None

        async def queue(self, *, page_size: int = 25, include_details: bool = False):
            return [{"series": {"id": 77}, "downloadId": "abcd1234" * 5}]

        async def delete_series_by_tmdb(self, tmdb_id: int, *, delete_files: bool = True):
            sonarr_deletes.append(f"tmdb:{tmdb_id}:files={delete_files}")
            return True

    class FakeQB:
        async def delete_item(self, external_id: str, *, delete_files: bool = True):
            qb_deletes.append(f"{external_id}:files={delete_files}")
            return True

        async def close(self):
            return None

    class FakeRadarr:
        async def delete_movie_by_imdb(self, imdb_id: str, *, delete_files: bool = True):
            radarr_deletes.append(f"{imdb_id}:files={delete_files}")
            return True

    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        # Incomplete TV show request (1 of 2 ready in fixture library).
        db.execute(
            "INSERT INTO tv_catalog(user_id,tmdb_id,metadata_json,updated_at) VALUES(?, 2316, ?, '2026-12-04T00:00:00Z')",
            (
                uid,
                json.dumps(
                    {
                        "tmdb_id": 2316,
                        "imdb_id": "tt0386676",
                        "title": "The Office",
                        "year": 2005,
                        "seasons": [{"season_number": 1, "episode_count": 2, "released": True}],
                    }
                ),
            ),
        )
        db.execute(
            "INSERT INTO for_you_requests(user_id,kind,title_id,title,created_at) VALUES(?, 'tv', '2316', 'The Office', '2026-12-04T00:00:00Z')",
            (uid,),
        )
        db.execute(
            "INSERT INTO tv_provider_requests(user_id,title_id,origin,submission,seasons_json,checked_at,snapshot_json,changed_at) VALUES(?, 2316, 'viewer', 'accepted', '[1]', '2026-12-04T00:00:00Z', ?, '2026-12-04T00:00:00Z')",
            (
                uid,
                json.dumps(
                    {
                        "expected": 2,
                        "ready": 1,
                        "library": {"provider": "Local storage", "episodes": [[1, 1]]},
                        "seasons": [
                            {
                                "season": 1,
                                "episodes": [
                                    {"episode": 1, "available": True, "status": "Ready"},
                                    {"episode": 2, "available": False, "status": "Searching"},
                                ],
                            }
                        ],
                    }
                ),
            ),
        )
        # Missing movie with stale legacy 'downloaded' fallback row (like Dinner Game / Speed Racer).
        db.execute(
            "INSERT INTO movie_catalog(user_id,imdb_id,tmdb_id,title,year,updated_at) VALUES(?, 'tt0119038', 9421, 'The Dinner Game', 1998, '2026-12-04T00:00:00Z')",
            (uid,),
        )
        db.execute(
            "INSERT INTO movie_requests(user_id,imdb_id,backend_id,state,code,detail,investigations,created_at,updated_at) VALUES(?, 'tt0119038', 'm1', 'requested', 'requested', 'Requested.', 0, '2026-12-04T00:00:00Z', '2026-12-04T00:00:00Z')",
            (uid,),
        )
        db.execute(
            "INSERT INTO movie_fallback_transfers(user_id,imdb_id,request_created_at,account_binding,torrent_hash,torrent_id,state,created_at) VALUES(?, 'tt0119038', '2026-12-04T00:00:00Z', ?, ?, 'TID', 'downloaded', '2026-12-04T00:00:00Z')",
            (uid, movie_fallback.account_binding(movie_fallback.account_token(db, uid)), "AB" * 20),
        )
        package_receipts.record_package_receipt(
            db,
            user_id=uid,
            domain="tv",
            canonical_id="tt0386676",
            title="The Office",
            year=2005,
            status="active",
            commit=False,
        )
        package_receipts.record_package_receipt(
            db,
            user_id=uid,
            domain="movie",
            canonical_id="tt0482571",
            title="The Prestige",
            year=2006,
            status="deleted",
            commit=False,
        )
        db.commit()

        dg_model = for_you.request_status(db, uid, "movie", "tt0119038")
        assert dg_model["display_label"] == "Needs Radarr search"
        assert "Downloaded to cloud storage" not in dg_model["display_detail"]
        assert "Cloud transfer active" not in dg_model["display_subline"]

    # Render /plus/requests and verify color badges, delete menu, and zero inline style=/onclick=.
    req_resp = client.get("/plus/requests")
    assert req_resp.status_code == 200
    assert "Downloaded to cloud storage" not in req_resp.text
    assert "Cloud transfer active" not in req_resp.text
    assert 'class="requests-type-pill"' in req_resp.text
    assert "Delete request &amp; files" in req_resp.text
    assert "onclick=" not in req_resp.text

    # Render /plus/receipts and verify color coding for active/deleted and domains.
    rec_resp = client.get("/plus/receipts")
    assert rec_resp.status_code == 200
    assert 'receipt-status-pill" data-status-tone="recoverable"' in rec_resp.text
    assert 'receipt-status-pill" data-status-tone="ready"' in rec_resp.text
    assert 'data-domain="movie"' in rec_resp.text
    assert 'data-domain="tv"' in rec_resp.text

    # Reject delete without CSRF.
    no_csrf = client.post(
        "/plus/requests/tv/2316/delete", data={"delete_files": "1"}, follow_redirects=False
    )
    assert no_csrf.status_code == 403

    csrf = _csrf_from_html(req_resp.text)
    monkeypatch.setattr(connections, "sonarr_client_for_user", lambda *_a, **_kw: FakeSonarr())
    monkeypatch.setattr(connections, "qbittorrent_provider_for_user", lambda *_a, **_kw: FakeQB())
    monkeypatch.setattr(connections, "radarr_client_for_user", lambda *_a, **_kw: FakeRadarr())

    # Delete incomplete TV request AND its local files.
    del_tv = client.post(
        "/plus/requests/tv/2316/delete",
        data={"csrf_token": csrf, "delete_files": "1"},
        headers={"Accept": "application/json"},
    )
    assert del_tv.status_code == 200
    body_tv = del_tv.json()
    assert body_tv["deleted"] is True
    assert body_tv["deleted_files"] == 1
    assert sonarr_deletes == ["tmdb:2316:files=True"]
    assert qb_deletes == [("abcd1234" * 5) + ":files=True"]

    # Delete movie request with redirect flow.
    del_mv = client.post(
        "/plus/requests/movie/tt0119038/delete",
        data={"csrf_token": csrf, "delete_files": "1"},
        follow_redirects=False,
    )
    assert del_mv.status_code == 303
    assert del_mv.headers["location"] == "/plus/requests?notice=deleted"
    assert radarr_deletes == ["tt0119038:files=True"]

    local_library.invalidate_cache()
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        assert (
            db.execute(
                "SELECT 1 FROM for_you_requests WHERE user_id=? AND title_id='2316'", (uid,)
            ).fetchone()
            is None
        )
        assert (
            db.execute(
                "SELECT 1 FROM movie_requests WHERE user_id=? AND imdb_id='tt0119038'", (uid,)
            ).fetchone()
            is None
        )
        office_receipt = db.execute(
            "SELECT status FROM package_receipts WHERE user_id=? AND canonical_id='tt0386676'",
            (uid,),
        ).fetchone()
        assert office_receipt["status"] == "deleted"
        assert local_library.local_tv_files(db, uid, 2316) == []

    # Check request_status unit helper with local_mode=False keeps existing behavior untouched.
    sample = {
        "kind": "movie",
        "state": "requested",
        "category": "active",
        "status_label": "Requested",
        "detail": "Requested.",
        "resolved": False,
        "removed": False,
        "fallback_transfer": {"state": "downloaded"},
    }
    cloud_model = request_status.decorate_display(dict(sample), local_mode=False)
    assert cloud_model["display_subline"] == "Cloud transfer active"


FILES_KEPT = "Request removed. Downloaded files were kept."
FILES_GONE = "Request and local files removed."
FILES_LEFT = (
    "Request removed, but some of its files may still be there. "
    "Check your storage, and Radarr or Sonarr if you use them."
)


class _OfflineArr:
    """Radarr or Sonarr while it does not answer."""

    def __getattr__(self, name):
        async def no_answer(*_, **__):
            raise httpx.ConnectError("offline")

        return no_answer


@pytest.mark.parametrize(
    "kind,title_id,arr",
    [
        ("movie", "tt0119038", None),
        ("tv", "2316", None),
        ("anime", "21", None),
        ("movie", "tt0119038", _OfflineArr()),
        ("tv", "2316", _OfflineArr()),
    ],
    ids=["movie", "show", "anime", "Radarr offline", "Sonarr offline"],
)
@pytest.mark.parametrize(
    "delete_files,seen,errors", [("0", 1, []), ("1", 1, []), ("1", 1, ["in use"]), ("1", 0, [])]
)
def test_the_notice_after_deleting_a_request_says_what_happened_to_its_files(
    client: TestClient, monkeypatch, tmp_path, kind, title_id, arr, delete_files, seen, errors
):
    notice, receipt = FILES_GONE, "deleted"
    if delete_files == "0":
        notice, receipt = FILES_KEPT, "active"
    elif arr:  # a silent service: nothing is claimed and the request is kept
        notice, receipt = None, "active"
    elif errors:
        notice, receipt = FILES_LEFT, "active"
    uid = _signup_local(client)
    csrf = _csrf_from_html(client.get("/plus/requests").text)
    monkeypatch.setattr(connections, "radarr_client_for_user", lambda *_: arr)
    monkeypatch.setattr(connections, "sonarr_client_for_user", lambda *_: arr)
    # Files are written down before they go, so these need to be real.
    for relpath in (
        "anime/One Piece/One Piece - 01.mkv",
        "movies/Made Up/Made Up.mkv",
        "tv/Made Up Show/Season 01/Made Up Show S01E01.mkv",
    ):
        path = tmp_path / "library" / relpath
        path.parent.mkdir(parents=True)
        if seen:
            path.write_bytes(b"made up")
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(tmp_path / "library"))
    local_library.invalidate_cache()

    def found(category):
        return [f for f in local_library._scan_library() if f.category == category], []

    monkeypatch.setattr(local_library, "local_movie_deletion", lambda *_: found("movies"))
    monkeypatch.setattr(local_library, "local_tv_deletion", lambda *_: found("tv"))
    monkeypatch.setattr(
        local_library, "delete_local_title_files", lambda _: ([] if errors else ["1.mkv"], errors)
    )
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        upsert_monitor(
            db,
            user_id=uid,
            anilist_id=21,
            anilist_planning_id=None,
            title="One Piece",
            format="TV",
            release_status="FINISHED",
            season_number=1,
            expected_episodes=1,
            aired_episodes=1,
        )
        if kind != "anime":
            package_receipts.record_package_receipt(
                db,
                user_id=uid,
                domain=kind,
                canonical_id=title_id,
                title="Made up",
                status="active",
            )
        db.commit()

    page = client.post(
        f"/plus/requests/{kind}/{title_id}/delete",
        data={"csrf_token": csrf, "delete_files": delete_files},
    )

    assert page.status_code == 200
    shown = [f'  <p class="product-notice requests-notice" role="status">{notice}</p>']
    assert [line for line in page.text.splitlines() if "requests-notice" in line] == (
        shown if notice else []
    )
    assert ("did not answer" in page.text) is (notice is None)
    with sqlite3.connect(client.db_path) as db:
        states = [row[0] for row in db.execute("SELECT status FROM package_receipts")]
    if kind == "anime":  # a receipt only for files that were asked to be deleted
        assert states == ([receipt] if seen and delete_files == "1" else [])
    else:
        assert states == [receipt]


def test_transfer_activity_formats_arr_states_with_spacing_and_flags_blocked_imports(
    client: TestClient,
):
    import time

    uid = _signup_local(client)
    now = int(time.time())

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v2/auth/login":
            return httpx.Response(200, text="Ok.")
        if path == "/api/v2/transfer/info":
            return httpx.Response(200, json={"dl_info_speed": 0, "up_info_speed": 0})
        if path == "/api/v2/torrents/info":
            return httpx.Response(
                200,
                json=[
                    {
                        "hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                        "name": "33a9b43db2c30c2fb396df6b43f4505f0bc9af3b",
                        "category": "omakase",
                        "state": "metaDL",
                        "progress": 0.0,
                        "total_size": 0,
                        "completed": 0,
                        "dlspeed": 0,
                        "upspeed": 0,
                        "eta": 8640000,
                        "num_seeds": 0,
                        "num_complete": 2,
                        "num_leechs": 12,
                        "num_incomplete": 207,
                        "added_on": now - 720,
                    },
                    {
                        "hash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                        "name": "MobLand.S02E10.1080p",
                        "category": "sonarr",
                        "state": "queuedUP",
                        "progress": 1.0,
                        "total_size": 1_100_000_000,
                        "completed": 1_100_000_000,
                        "dlspeed": 0,
                        "upspeed": 0,
                        "eta": 0,
                    },
                ],
            )
        if path == "/api/v3/queue":
            return httpx.Response(
                200,
                json={
                    "records": [
                        {
                            "id": 301,
                            "downloadId": "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
                            "series": {"title": "MobLand"},
                            "episode": {"seasonNumber": 2, "episodeNumber": 10},
                            "size": 1_100_000_000,
                            "sizeleft": 0,
                            "timeleft": "00:00:00",
                            "status": "completed",
                            "trackedDownloadStatus": "warning",
                            "trackedDownloadState": "importPending",
                            "statusMessages": [
                                {
                                    "messages": [
                                        "Caution: Found executable file with extension: '.exe'"
                                    ]
                                }
                            ],
                            "quality": {"quality": {"name": "WEBDL-1080p"}},
                        },
                        {
                            "id": 302,
                            "downloadId": "CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC",
                            "series": {"title": "Banshee"},
                            "episode": {"seasonNumber": 1, "episodeNumber": 2},
                            "size": 1_000_000_000,
                            "sizeleft": 0,
                            "timeleft": "00:00:00",
                            "status": "completed",
                            "trackedDownloadStatus": "ok",
                            "trackedDownloadState": "importPending",
                            "statusMessages": [],
                            "quality": {"quality": {"name": "WEBDL-1080p"}},
                        },
                        {
                            "id": 303,
                            "downloadId": "DDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDD",
                            "series": {"title": "Mr Inbetween"},
                            "episode": {"seasonNumber": 1, "episodeNumber": 1},
                            "size": 1_000_000_000,
                            "sizeleft": 500_000_000,
                            "timeleft": "00:05:00",
                            "status": "warning",
                            "trackedDownloadStatus": "warning",
                            "trackedDownloadState": "downloadClientUnavailable",
                            "statusMessages": [],
                            "quality": {"quality": {"name": "WEBDL-1080p"}},
                        },
                    ]
                },
            )
        return httpx.Response(404)

    fixture_qb = "test-" + "qb-creds"
    fixture_key = "test-" + "sonarr-key"
    with sqlite3.connect(client.db_path) as db:
        db.row_factory = sqlite3.Row
        connections.save_connection(
            db, uid, "qbittorrent", url="http://192.0.2.10:8080", api_key=fixture_qb
        )
        connections.save_connection(
            db, uid, "sonarr", url="http://192.0.2.10:8989", api_key=fixture_key
        )
        data = asyncio.run(
            transfer_activity.collect_live_transfers(
                db, uid, transport=httpx.MockTransport(handler)
            )
        )

    by_hash = {item["hash"]: item for item in data["items"]}
    blocked = by_hash["BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"]
    assert blocked["state"] == "Import blocked"
    assert blocked["state_tone"] == "danger"
    assert blocked["state_code"] == "stalled"
    assert ".exe" in blocked["problem_reason"]

    pending = by_hash["CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC"]
    assert pending["state"] == "Import pending"
    assert pending["state_tone"] == "progress"
    assert pending["state_code"] == "downloading"

    client_issue = by_hash["DDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDD"]
    assert client_issue["state"] == "Client unavailable"
    assert client_issue["state_tone"] == "attention"
    assert client_issue["state_code"] == "stalled"

    stuck_meta = by_hash["AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"]
    assert stuck_meta["state_code"] == "stalled"
    assert stuck_meta["state_tone"] == "attention"
    assert "Stuck fetching metadata" in stuck_meta["problem_reason"]

    # Blocked import + stuck metaDL + client unavailable -> 3 stalled, 1 downloading, 0 Importpending
    assert data["summary"]["stalled_count"] == 3
    assert data["summary"]["downloading_count"] == 1
    assert "Importpending" not in str(data)
