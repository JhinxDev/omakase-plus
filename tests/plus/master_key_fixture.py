"""Synthetic accounts whose saved values were encrypted with a different master key.

Everything here is made up. ``OLD_KEY`` encrypts the saved values, then the process
switches to ``NEW_KEY`` the way a restarted server with the wrong key would.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import socket
import sqlite3
from pathlib import Path

from omakase.plus import connections
from omakase.plus import secrets as plus_secrets
from omakase.plus.acquisition_policy import AcquisitionPolicy
from omakase.plus.completion_cleanup import (
    set_completion_cleanup_preference,
    set_realdebrid_cleanup_preference,
)
from omakase.plus.db import run_migrations
from omakase.plus.debrid_library import account_binding
from omakase.plus.mal import TokenBundle
from omakase.plus.media_store import (
    ensure_media_provider,
    record_sync_run,
    upsert_asset,
    upsert_monitor,
)
from omakase.plus.movie_cleanup import set_movie_cleanup_preference
from omakase.plus.movies_store import claim_submission
from omakase.plus.title_removal import request_title_removal
from omakase.plus.tracker_reconciliation import Provider
from omakase.plus.tracker_sync import BridgeService
from omakase.plus.watch.models import WatchEvent
from omakase.plus.watch.service import ingest_watch_event

OLD_KEY = "a" * 64
NEW_KEY = "b" * 64

OWNER, OTHER = 1, 2
MONITOR = {OWNER: 100, OTHER: 200}  # each account's anime title in Omakase's own list

# Every kind of value the app saves for an account, so no reader is left out.
SAVED = {
    "display_name": "Synthetic Owner",
    "anilist_username": "synthetic-viewer",
    "anilist_oauth_token": "syn-anilist-token",
    "llm_backend": "anthropic",
    "llm_api_key": "syn-llm-key",
    "llm_model": "syn-llm-model",
    "acquisition_policy": AcquisitionPolicy(max_release_size_gib=77).to_json(),
    "preferred_playback_provider": "realdebrid",
    "onboarding_intent": "cloud",
    "onboarding_setup_path": "standalone",
    "onboarding_completed": "true",
    "realdebrid_api_key": "syn-realdebrid-key",
    "plex_url": "http://192.0.2.10:32400",
    "plex_token": "syn-plex-token",
    "plex_movies_section_id": "1",
    "plex_machine_id": "syn-plex-machine",
    "riven_url": "http://192.0.2.11:8080",
    "riven_api_key": "syn-riven-key",
    "seerr_url": "http://192.0.2.12:5055",
    "seerr_api_key": "syn-seerr-key",
    "prowlarr_url": "http://192.0.2.13:9696",
    "prowlarr_api_key": "syn-prowlarr-key",
    "prowlarr_indexer_ids": "1,2",
    "prowlarr_categories": "5070",
    "qbittorrent_url": "http://192.0.2.14:8080",
    "qbittorrent_credentials": "synthetic:syn-qbittorrent-password",
    "radarr_url": "http://192.0.2.15:7878",
    "radarr_api_key": "syn-radarr-key",
    "sonarr_url": "http://192.0.2.16:8989",
    "sonarr_api_key": "syn-sonarr-key",
    "tmdb_api_key": "syn-tmdb-key",
}

# What is left when somebody has entered everything again except TMDB and AniList. The other
# services would answer, so only the rule "nothing starts by halves" still holds work back.
STILL_LOCKED = ("tmdb_api_key", "anilist_username", "anilist_oauth_token")

# What no page, log line or report may ever show.
PRIVATE_VALUES = tuple(
    value for value in SAVED.values() if value.startswith("syn-") or "192.0.2." in value
)

ENCRYPTED_COLUMNS = (
    ("user_secrets", "encrypted_value"),
    ("watch_integrations", "encrypted_secret"),
    ("tracker_bridge_connections", "encrypted_bundle"),
    ("tracker_bridge_outbox", "encrypted_patch"),
    ("tracker_bridge_plans", "encrypted_payload"),
    ("tracker_bridge_baselines", "encrypted_payload"),
)


def use_key(monkeypatch, key: str | None, *, production: bool = False) -> None:
    """Behave like a process that was started with ``key`` (``None`` means unset)."""
    if production:
        monkeypatch.setenv("OMAKASE_ENV", "production")
    else:
        monkeypatch.delenv("OMAKASE_ENV", raising=False)
    if key is None:
        monkeypatch.delenv("OMAKASE_PLUS_MASTER_KEY", raising=False)
    else:
        monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", key)
    monkeypatch.setattr(plus_secrets, "_KEY", None)


def open_database(folder: Path) -> sqlite3.Connection:
    db = sqlite3.connect(folder / "omakase-plus.db", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    run_migrations(db)
    return db


def add_accounts(db: sqlite3.Connection) -> None:
    for user_id in (OWNER, OTHER):
        db.execute(
            "INSERT INTO users(id,email,password_hash) VALUES(?,?,'synthetic')",
            (user_id, f"viewer{user_id}@example.invalid"),
        )
    db.commit()


def save(db: sqlite3.Connection, user_id: int, values: dict[str, str]) -> None:
    for name, value in values.items():
        plus_secrets.store_secret(db, user_id, name, value)


def enter_again(db: sqlite3.Connection, user_id: int, *, except_for) -> None:
    """Save everything once more under the current key, apart from some names."""
    for name, value in SAVED.items():
        if name not in except_for:
            plus_secrets.delete_secret(db, user_id, name)
            plus_secrets.store_secret(db, user_id, name, value)
    db.execute("DELETE FROM user_connection_health WHERE user_id=?", (user_id,))
    pass_connection_checks(db, user_id)


def pass_connection_checks(db: sqlite3.Connection, user_id: int) -> None:
    """Record a passed check for each saved service, as its Test button would."""
    checked_at = "2026-12-01T12:00:00Z"
    result = connections._health("connected", "connected", checked_at=checked_at, connected=True)
    for service in connections._INTEGRATIONS:
        url, key = connections._values(db, user_id, service)
        db.execute(
            "INSERT INTO user_connection_health(user_id,integration,fingerprint,health_json,"
            "checked_at) VALUES(?,?,?,?,?)",
            (
                user_id,
                service.id,
                connections._fingerprint(url, key),
                json.dumps(result),
                checked_at,
            ),
        )
    db.commit()


def add_titles(db: sqlite3.Connection, user_id: int) -> None:
    """One anime, one movie and one show, so the detail pages have something to open."""
    now = "2026-12-01T12:00:00Z"
    db.execute(
        "INSERT INTO media_monitors(id,user_id,anilist_id,title,format,release_status,season_number,"
        "expected_episodes,aired_episodes) VALUES(?,?,151807,'Synthetic Anime','TV','FINISHED',1,12,12)",
        (MONITOR[user_id], user_id),
    )
    db.execute(
        "INSERT INTO movie_catalog(user_id,imdb_id,tmdb_id,title,year,identity_verified,updated_at)"
        " VALUES(?,'tt0000001',11,'Synthetic Movie',2020,1,?)",
        (user_id, now),
    )
    db.execute(
        "INSERT INTO movie_requests(user_id,imdb_id,detail,created_at,updated_at)"
        " VALUES(?,'tt0000001','Requested',?,?)",
        (user_id, now, now),
    )
    db.execute(
        "INSERT INTO tv_catalog(user_id,tmdb_id,metadata_json,updated_at) VALUES(?,22,?,?)",
        (user_id, json.dumps({"title": "Synthetic Show", "tmdb_id": 22}), now),
    )
    db.commit()


def queue_background_work(db: sqlite3.Connection, user_id: int = OWNER) -> None:
    """One due item for every scheduled job, saved while the right key was in place."""
    long_ago = "2026-12-01T12:00:00Z"
    provider = ensure_media_provider(
        db,
        user_id=user_id,
        kind="realdebrid",
        label="Real-Debrid",
        capabilities={"deletion": True},
        config={},
    )
    db.execute("UPDATE media_providers SET health_status='healthy' WHERE id=?", (provider,))

    # A title whose Plex copy is gone, so only the Real-Debrid copy is left to delete.
    removed = upsert_monitor(
        db,
        user_id=user_id,
        anilist_id=151808,
        title="Synthetic Removed",
        format="TV",
        release_status="FINISHED",
        season_number=1,
        expected_episodes=12,
        aired_episodes=12,
    )
    run = record_sync_run(
        db, monitor_id=removed, outcome="complete", detail="ready", completed_at=long_ago
    )
    upsert_asset(
        db,
        monitor_id=removed,
        torrent_hash=f"{user_id:040X}",
        source_title="Synthetic Removed S01 1080p",
        source_folder="Synthetic.Removed.S01",
        provider_id=provider,
        provider_asset_id=f"syn-debrid-item-{user_id}",
        storage_backend="zurg",
        storage_locator="Synthetic.Removed.S01",
        quality="1080p",
        ownership="monitor_owned",
        provenance="omakase_created",
        created_by_run_id=run,
        planned_coverage=range(1, 13),
        usable_coverage=range(1, 13),
        inventory_fingerprint="b" * 64,
        inventory_verified_at=long_ago,
        status="downloaded",
        progress=100,
    )
    removal = request_title_removal(
        db,
        user_id=user_id,
        monitor_id=removed,
        confirmation="Synthetic Removed",
        requested_at=long_ago,
    )["id"]
    db.execute(
        "UPDATE media_title_removals SET status='plex_removed',curator_run_id='syn-run',"
        "plex_removed_at=? WHERE id=?",
        (long_ago, removal),
    )
    db.execute(
        "INSERT INTO completion_realdebrid_removals VALUES(?,?)",
        (removal, account_binding(SAVED["realdebrid_api_key"])),
    )

    # A finished title whose clean-up waited for the player to stop.
    set_completion_cleanup_preference(db, user_id=user_id, remove_from_plex=True)
    set_realdebrid_cleanup_preference(db, user_id=user_id, enabled=True)
    watched = upsert_monitor(
        db, user_id=user_id, anilist_id=151809, title="Synthetic Watched", season_number=1
    )
    db.execute(
        "INSERT INTO deferred_completion_cleanup VALUES(?,?,?)", (watched, user_id, long_ago)
    )
    for monitor_id, anilist_id in ((removed, 151808), (watched, 151809)):
        db.execute(
            "INSERT INTO watch_entries(user_id,monitor_id,anilist_id,season_number,status,"
            "completed_at) VALUES(?,?,?,1,'completed',?)",
            (user_id, monitor_id, anilist_id, long_ago),
        )

    # A watched and rated movie whose copy should go.
    scope = hashlib.sha256(SAVED["riven_url"].encode()).hexdigest()
    db.execute(
        "INSERT INTO movie_catalog(user_id,imdb_id,tmdb_id,title,year,identity_verified,updated_at)"
        " VALUES(?,'tt0000002',12,'Synthetic Watched Movie',2020,1,?)",
        (user_id, long_ago),
    )
    db.execute(
        "INSERT INTO movie_history(user_id,imdb_id,tmdb_id,status,status_source,rating,"
        "rating_source,created_at,updated_at)"
        " VALUES(?,'tt0000002',12,'completed','manual',8,'manual',?,?)",
        (user_id, long_ago, long_ago),
    )
    set_movie_cleanup_preference(db, user_id, True)
    tag = f"{user_id:032x}"
    claim_submission(db, scope, "tt0000002", 12, user_id=user_id, cleanup_tag=tag, now=long_ago)
    db.execute(
        "INSERT INTO movie_cleanup_jobs(user_id,imdb_id,cleanup_tag,backend_scope,queued_at)"
        " VALUES(?,'tt0000002',?,?,?)",
        (user_id, tag, scope, long_ago),
    )

    # A movie request Riven gave up on, and a requested show.
    db.execute(
        "UPDATE movie_requests SET state='unavailable',code='no_eligible_results' WHERE user_id=?",
        (user_id,),
    )
    db.execute(
        "INSERT INTO for_you_requests(user_id,kind,title_id,title) VALUES(?,'tv',22,'Synthetic Show')",
        (user_id,),
    )
    db.execute(
        "INSERT INTO tv_provider_requests(user_id,title_id,submission,seasons_json)"
        " VALUES(?,22,'accepted','[1]')",
        (user_id,),
    )

    # An AniList update that already failed once, and an opted-in tracker sync.
    ingest_watch_event(
        db,
        user_id=user_id,
        monitor_id=MONITOR[user_id],
        event=WatchEvent.progress(source="manual", episode=5, event_key="manual:syn-5"),
        observed_at=long_ago,
    )
    db.execute(
        "UPDATE tracker_sync_outbox SET sync_state='failed',attempt_count=1,not_before=?",
        (long_ago,),
    )
    bridge = BridgeService(db, None, None, legacy_writers_ready=True)
    for number, tracker in enumerate(Provider, start=100 * user_id):
        token = SAVED["anilist_oauth_token"] if tracker is Provider.ANILIST else "syn-mal-token"
        bridge.save_connection(
            user_id,
            tracker,
            number,
            "Synthetic member",
            TokenBundle(token, "syn-refresh", 4_102_444_800),
        )
    db.execute("INSERT OR REPLACE INTO tracker_bridge_preferences VALUES(?,1,0)", (user_id,))
    db.commit()


def block_network(monkeypatch) -> None:
    """Nothing may reach the network, whatever the code under test decides to try."""
    real_connect = socket.socket.connect

    def connect(self, address):
        # Windows builds the event loop's own wake-up pair over the loopback address.
        if isinstance(address, tuple) and address[0] in {"127.0.0.1", "::1"}:
            return real_connect(self, address)
        raise OSError("blocked by the test")

    def lookup(*args, **kwargs):
        raise socket.gaierror("blocked by the test")

    async def create_connection(self, *args, **kwargs):  # does not go through socket.connect
        raise OSError("blocked by the test")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(asyncio.BaseEventLoop, "create_connection", create_connection)


# Which run is active and whose turn is next: a run always writes these, whatever it does.
_RUN_BOOKKEEPING = {
    "media_sync_lease",
    "sqlite_sequence",
    "tracker_bridge_leases",
    "tracker_bridge_worker_state",
}


def contents(db: sqlite3.Connection) -> dict[str, list[tuple]]:
    """Every row of every table, to prove that something changed nothing at all."""
    tables = [
        row[0]
        for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
        if row[0] not in _RUN_BOOKKEEPING
    ]
    return {
        table: sorted((tuple(row) for row in db.execute(f"SELECT * FROM {table}")), key=repr)
        for table in tables
    }


def changed_tables(before: dict, after: dict) -> set[str]:
    return {table for table in after if after[table] != before.get(table)}


def ciphertext(db: sqlite3.Connection) -> dict[str, list[tuple]]:
    """Every encrypted value with its row identity, to prove that nothing rewrote one."""
    return {
        table: [tuple(row) for row in db.execute(f"SELECT rowid,{column} FROM {table} ORDER BY 1")]
        for table, column in ENCRYPTED_COLUMNS
    }
