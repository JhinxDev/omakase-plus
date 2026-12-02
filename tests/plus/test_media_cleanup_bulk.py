"""Tests for unified Watched tab UX and Real-Debrid cleanup across Anime, Movies, and TV."""

from __future__ import annotations

from unittest.mock import AsyncMock

from omakase.plus import media_cleanup_bulk
from omakase.plus.debrid_library import DebridLibrary
from omakase.plus.providers import playback as playback_providers
from omakase.plus.secrets import store_secret
from tests.plus.test_dashboard import (
    _connect_client_db,
    _csrf_token,
    _signup_and_login,
    _user_id,
)
from tests.plus.test_dashboard import client as client


def test_watched_tabs_share_clean_selection_ui_without_poster_overlay(client, monkeypatch):
    _signup_and_login(client)
    user_id = _user_id(client)
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")

    with _connect_client_db(client) as db:
        store_secret(db, user_id, "realdebrid_api_key", "rd-token-test")
        assert playback_providers.select(db, user_id).cloud_route is True
        db.execute(
            "INSERT INTO movie_catalog (user_id, imdb_id, tmdb_id, title, year, poster_url, identity_verified, updated_at) "
            "VALUES (?, 'tt1375666', 27205, 'Inception', 2010, 'https://image.tmdb.org/t/p/w342/in.jpg', 1, '2026-11-26T00:00:00Z')",
            (user_id,),
        )
        db.execute(
            "INSERT INTO movie_history (user_id, imdb_id, tmdb_id, status, rating, status_source, rating_source, created_at, updated_at) "
            "VALUES (?, 'tt1375666', 27205, 'completed', 9.0, 'manual', 'manual', '2026-11-26T00:00:00Z', '2026-11-26T00:00:00Z')",
            (user_id,),
        )
        db.execute(
            "INSERT INTO tv_catalog (user_id, tmdb_id, metadata_json, updated_at) VALUES (?, 1396, ?, '2026-11-26T00:00:00Z')",
            (
                user_id,
                '{"tmdb_id":1396,"title":"Breaking Bad","year":2008,"in_collection":true,"seasons":[{"season_number":1,"name":"Season 1","episodes":[]}]}',
            ),
        )
        db.execute(
            "INSERT INTO tv_history (user_id, tmdb_id, status, rating, status_source, rating_source, updated_at) "
            "VALUES (?, 1396, 'completed', 9.5, 'manual', 'manual', '2026-11-26T00:00:00Z')",
            (user_id,),
        )
        db.commit()

    from omakase.plus import movies_routes, tv_routes
    from omakase.plus.movies import MovieConnections

    monkeypatch.setattr(
        movies_routes,
        "movie_connections",
        lambda _db, _uid: MovieConnections(
            enabled=True,
            riven_url="http://riven.local",
            riven_api_key="riven-key",
            seerr_url="http://seerr.local",
            seerr_api_key="seerr-key",
            plex_url="http://plex.local",
            plex_token="plex-token",
        ),
    )
    monkeypatch.setattr(movies_routes, "movie_ids", AsyncMock(return_value={"tt1375666"}))
    monkeypatch.setattr(tv_routes, "tv_ids", AsyncMock(return_value={1396}))

    movies_html = client.get("/plus/movies?view=completed").text
    assert "Watched movies" in movies_html
    assert "Clean up selected media" in movies_html
    assert 'class="cleanup-select-pill"' in movies_html
    assert "data-cleanup-select-all" in movies_html
    assert "completed-title-selector" not in movies_html

    tv_html = client.get("/plus/tv?view=completed").text
    assert "Watched TV shows" in tv_html
    assert "Explore TV shows" in tv_html
    assert "Clean up selected media" in tv_html
    assert 'class="cleanup-select-pill"' in tv_html
    assert "data-cleanup-select-all" in tv_html


def test_movie_and_tv_completed_cleanup_preview_and_execute_preserve_history(client, monkeypatch):
    _signup_and_login(client)
    user_id = _user_id(client)
    csrf = _csrf_token(client)
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")

    with _connect_client_db(client) as db:
        store_secret(db, user_id, "realdebrid_api_key", "rd-token-test")
        assert playback_providers.select(db, user_id).cloud_route is True
        db.execute(
            "INSERT INTO movie_catalog (user_id, imdb_id, tmdb_id, title, year, identity_verified, updated_at) "
            "VALUES (?, 'tt1375666', 27205, 'Inception', 2010, 1, '2026-11-26T00:00:00Z')",
            (user_id,),
        )
        db.execute(
            "INSERT INTO movie_history (user_id, imdb_id, tmdb_id, status, rating, status_source, rating_source, created_at, updated_at) "
            "VALUES (?, 'tt1375666', 27205, 'completed', 9.0, 'manual', 'manual', '2026-11-26T00:00:00Z', '2026-11-26T00:00:00Z')",
            (user_id,),
        )
        db.execute(
            "INSERT INTO tv_catalog (user_id, tmdb_id, metadata_json, updated_at) VALUES (?, 1396, ?, '2026-11-26T00:00:00Z')",
            (
                user_id,
                '{"tmdb_id":1396,"title":"Breaking Bad","year":2008,"in_collection":true,"seasons":[{"season_number":1,"name":"Season 1","episodes":[]}]}',
            ),
        )
        db.execute(
            "INSERT INTO tv_history (user_id, tmdb_id, status, rating, status_source, rating_source, updated_at) "
            "VALUES (?, 1396, 'completed', 9.5, 'manual', 'manual', '2026-11-26T00:00:00Z')",
            (user_id,),
        )
        db.commit()

    torrents = {
        "MOV123": {
            "id": "MOV123",
            "filename": "Inception.2010.2160p.BluRay.mkv",
            "status": "downloaded",
            "bytes": 12_000_000_000,
        },
        "TV456": {
            "id": "TV456",
            "filename": "Breaking.Bad.S01.1080p.BluRay",
            "status": "downloaded",
            "bytes": 24_000_000_000,
        },
    }
    monkeypatch.setattr(DebridLibrary, "fresh_torrents", AsyncMock(return_value=torrents))
    deleted = []

    class DummyRD:
        def __init__(self, token):
            self.token = token

        async def delete_torrent(self, torrent_id, *, require_exact_id=False):
            deleted.append((torrent_id, require_exact_id))
            return True

    monkeypatch.setattr(media_cleanup_bulk, "RealDebridClient", DummyRD)

    movie_preview = client.post(
        "/plus/movies/completed/cleanup/preview",
        data={"csrf_token": csrf, "item_id": "tt1375666"},
    )
    assert movie_preview.status_code == 200
    assert "Inception.2010.2160p.BluRay.mkv" in movie_preview.text
    assert "Back to watched movies" in movie_preview.text

    movie_exec = client.post(
        "/plus/movies/completed/cleanup/execute",
        data={"csrf_token": csrf, "item_id": "tt1375666"},
        follow_redirects=False,
    )
    assert movie_exec.status_code == 303
    assert "notice=cleaned" in movie_exec.headers["location"]

    tv_preview = client.post(
        "/plus/tv/completed/cleanup/preview",
        data={"csrf_token": csrf, "item_id": "1396"},
    )
    assert tv_preview.status_code == 200
    assert "Breaking.Bad.S01.1080p.BluRay" in tv_preview.text
    assert "Back to watched TV shows" in tv_preview.text

    tv_exec = client.post(
        "/plus/tv/completed/cleanup/execute",
        data={"csrf_token": csrf, "item_id": "1396"},
        follow_redirects=False,
    )
    assert tv_exec.status_code == 303
    assert "notice=cleaned" in tv_exec.headers["location"]

    assert deleted == [("MOV123", True), ("TV456", True)]
    with _connect_client_db(client) as db:
        assert (
            db.execute(
                "SELECT rating FROM movie_history WHERE user_id=? AND imdb_id='tt1375666'",
                (user_id,),
            ).fetchone()["rating"]
            == 9.0
        )
        assert (
            db.execute(
                "SELECT rating FROM tv_history WHERE user_id=? AND tmdb_id=1396",
                (user_id,),
            ).fetchone()["rating"]
            == 9.5
        )


def test_completed_media_two_step_review_rates_and_confirms_delete_or_keep(client, monkeypatch):
    from omakase.plus import notifications, routes, title_reviews
    from omakase.plus.media_store import (
        ensure_media_provider,
        record_sync_run,
        upsert_asset,
        upsert_monitor,
    )
    from omakase.plus.watch.models import WatchEvent
    from omakase.plus.watch.service import ingest_watch_event

    _signup_and_login(client)
    user_id = _user_id(client)
    csrf = _csrf_token(client)
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_HOUSEHOLDS_ENABLED", "true")

    with _connect_client_db(client) as db:
        store_secret(db, user_id, "realdebrid_api_key", "rd-token-test")
        db.execute(
            "INSERT INTO movie_catalog (user_id, imdb_id, tmdb_id, title, year, identity_verified, updated_at) "
            "VALUES (?, 'tt1375666', 27205, 'Inception', 2010, 1, '2026-11-26T00:00:00Z')",
            (user_id,),
        )
        db.execute(
            "INSERT INTO movie_history (user_id, imdb_id, tmdb_id, status, rating, status_source, rating_source, created_at, updated_at) "
            "VALUES (?, 'tt1375666', 27205, 'completed', NULL, 'manual', 'none', '2026-11-26T00:00:00Z', '2026-11-26T00:00:00Z')",
            (user_id,),
        )
        db.execute(
            "INSERT INTO movie_requests(user_id,imdb_id,state,code,detail,created_at,updated_at) "
            "VALUES(?, 'tt1375666', 'requested', 'requested', 'Requested', '2026-11-26T00:00:00Z', '2026-11-26T00:00:00Z')",
            (user_id,),
        )
        db.execute(
            "INSERT INTO tv_catalog (user_id, tmdb_id, metadata_json, updated_at) VALUES (?, 1396, ?, '2026-11-26T00:00:00Z')",
            (
                user_id,
                '{"tmdb_id":1396,"title":"Breaking Bad","year":2008,"in_collection":true,"seasons":[{"season_number":1,"name":"Season 1","episodes":[]}]}',
            ),
        )
        db.execute(
            "INSERT INTO tv_history (user_id, tmdb_id, status, rating, status_source, rating_source, updated_at) "
            "VALUES (?, 1396, 'completed', NULL, 'manual', 'none', '2026-11-26T00:00:00Z')",
            (user_id,),
        )
        db.execute(
            "INSERT INTO for_you_requests(user_id,kind,title_id,title,created_at) VALUES(?, 'tv', 1396, 'Breaking Bad', '2026-11-26T00:00:00Z')",
            (user_id,),
        )
        db.execute(
            "INSERT INTO tv_provider_requests(user_id,kind,title_id,origin,submission) VALUES(?, 'tv', 1396, 'viewer', 'accepted')",
            (user_id,),
        )
        monitor_id = upsert_monitor(
            db,
            user_id=user_id,
            anilist_id=151807,
            title="Solo Leveling",
            format="TV",
            release_status="FINISHED",
            season_number=1,
            expected_episodes=1,
            aired_episodes=1,
        )
        provider_id = ensure_media_provider(
            db,
            user_id=user_id,
            kind="realdebrid",
            label="Real-Debrid",
            capabilities={},
            config={},
        )
        run_id = record_sync_run(db, monitor_id=monitor_id, outcome="complete")
        upsert_asset(
            db,
            monitor_id=monitor_id,
            torrent_hash="A" * 40,
            source_title="Solo Leveling",
            source_folder="Solo.Leveling",
            quality="1080p",
            provider_id=provider_id,
            provider_asset_id="ANIME789",
            storage_backend="zurg",
            storage_locator="Solo Leveling",
            ownership="monitor_owned",
            provenance="omakase_created",
            created_by_run_id=run_id,
            planned_coverage=(1,),
            usable_coverage=(1,),
            inventory_fingerprint="b" * 64,
            inventory_verified_at="2026-11-26T00:00:00Z",
            status="downloaded",
            progress=100,
        )
        ingest_watch_event(
            db,
            user_id=user_id,
            monitor_id=monitor_id,
            event=WatchEvent.complete(source="manual", event_key="done-anime-1"),
            observed_at="2026-11-26T01:00:00Z",
        )
        db.commit()
        feed = notifications.notification_feed(db, user_id=user_id)
        assert {item["media_type"] for item in feed["items"]} == {"anime", "movie", "tv"}

    torrents = {
        "MOV123": {
            "id": "MOV123",
            "filename": "Inception.2010.2160p.BluRay.mkv",
            "status": "downloaded",
            "bytes": 12_000_000_000,
        },
        "TV456": {
            "id": "TV456",
            "filename": "Breaking.Bad.S01.1080p.BluRay",
            "status": "downloaded",
            "bytes": 24_000_000_000,
        },
    }
    monkeypatch.setattr(DebridLibrary, "fresh_torrents", AsyncMock(return_value=torrents))
    deleted = []

    class DummyRD:
        def __init__(self, token):
            self.token = token

        async def delete_torrent(self, torrent_id, *, require_exact_id=False):
            deleted.append(torrent_id)
            return True

    monkeypatch.setattr(media_cleanup_bulk, "RealDebridClient", DummyRD)

    class FakeAnimeProvider:
        async def get_item(self, external_id):
            return object()

        async def delete_item(self, external_id):
            deleted.append(external_id)
            return True

    monkeypatch.setattr(routes, "_removal_provider", lambda _db, _uid: FakeAnimeProvider())

    # Opening review pages never deletes anything on GET.
    assert "OK, delete copy" in client.get("/plus/movies/tt1375666/remove").text
    assert "OK, delete copy" in client.get("/plus/tv/1396/remove").text
    assert "OK, delete media" in client.get(f"/plus/library/{monitor_id}/remove").text
    assert deleted == []

    # Movie: Rate 8.5 and keep copy -> rating saved, nothing deleted, notification cleared.
    resp_movie_keep = client.post(
        "/plus/movies/tt1375666/remove",
        data={
            "csrf_token": csrf,
            "decision": "keep",
            "rating": "8.5",
            "comment": "Great rewatch",
        },
        follow_redirects=False,
    )
    assert resp_movie_keep.status_code == 303
    assert deleted == []

    # TV: Rate 9.5 and click OK, delete copy -> rating saved AND copy deleted.
    resp_tv_delete = client.post(
        "/plus/tv/1396/remove",
        data={"csrf_token": csrf, "decision": "delete", "rating": "9.5", "comment": "Classic"},
        follow_redirects=False,
    )
    assert resp_tv_delete.status_code == 303
    assert deleted == ["TV456"]

    # Anime: Rate 9 and click Save rating & keep media -> rating saved, no removal queued.
    resp_anime_keep = client.post(
        f"/plus/library/{monitor_id}/remove",
        data={
            "csrf_token": csrf,
            "completion_prompt": "1",
            "decision": "keep",
            "score_ten": "9",
            "comment": "Keeper",
        },
        follow_redirects=False,
    )
    assert resp_anime_keep.status_code == 303

    with _connect_client_db(client) as db:
        assert (
            db.execute(
                "SELECT rating FROM movie_history WHERE user_id=? AND imdb_id='tt1375666'",
                (user_id,),
            ).fetchone()["rating"]
            == 8.5
        )
        assert (
            title_reviews.read(db, user_id, "movie", "tt1375666").get(0, {}).get("comment")
            == "Great rewatch"
        )
        assert (
            db.execute(
                "SELECT rating FROM tv_history WHERE user_id=? AND tmdb_id=1396", (user_id,)
            ).fetchone()["rating"]
            == 9.5
        )
        assert title_reviews.read(db, user_id, "anime", 151807)[0]["comment"] == "Keeper"
        assert (
            db.execute(
                "SELECT COUNT(*) FROM media_title_removals WHERE monitor_id=?", (monitor_id,)
            ).fetchone()[0]
            == 0
        )
        assert notifications.notification_feed(db, user_id=user_id)["count"] == 0

    # Unfinished anime cannot use the one-click completion prompt bypass.
    with _connect_client_db(client) as db:
        db.execute(
            "UPDATE watch_entries SET status='watching', completed_at=NULL WHERE monitor_id=?",
            (monitor_id,),
        )
        db.commit()
    assert (
        client.post(
            f"/plus/library/{monitor_id}/remove",
            data={"csrf_token": csrf, "completion_prompt": "1", "decision": "delete"},
        ).status_code
        == 422
    )

    # Re-complete anime and delete via OK, delete media; also delete movie via OK, delete copy.
    with _connect_client_db(client) as db:
        db.execute(
            "UPDATE watch_entries SET status='completed', completed_at='2026-11-26T02:00:00Z' WHERE monitor_id=?",
            (monitor_id,),
        )
        db.commit()
    assert (
        client.post(
            "/plus/movies/tt1375666/remove",
            data={"csrf_token": csrf, "decision": "delete", "rating": "9"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    assert "MOV123" in deleted
    assert (
        client.post(
            f"/plus/library/{monitor_id}/remove",
            data={
                "csrf_token": csrf,
                "completion_prompt": "1",
                "decision": "delete",
                "score_ten": "8",
            },
            follow_redirects=False,
        ).status_code
        == 302
    )
    with _connect_client_db(client) as db:
        assert (
            db.execute(
                "SELECT status FROM media_title_removals WHERE monitor_id=?", (monitor_id,)
            ).fetchone()[0]
            == "complete"
        )
        assert "ANIME789" in deleted
        assert (
            db.execute(
                "SELECT rating FROM movie_history WHERE user_id=? AND imdb_id='tt1375666'",
                (user_id,),
            ).fetchone()["rating"]
            == 9.0
        )
