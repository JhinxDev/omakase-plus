"""Saved settings this server's master key cannot open: explained once, left intact.

``OMAKASE_PLUS_MASTER_KEY`` encrypts everything an account saves. When a server comes
back with another key the rows are still there and still good, and putting the original
key back restores them. This module says so to people, and it changes nothing by itself:

* ``unreadable_settings`` is what a signed-in page tells its own account;
* ``paused_accounts`` is whose background work has to wait, because "cannot read the
  connection" must never be handled like "disconnected";
* ``clear_unreadable`` runs only when the account's owner confirms starting over.

Only names of settings leave here, never a saved value.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from omakase.plus.secrets import (
    NO_KEY,
    WRONG_KEY,
    SecretUnreadable,
    decrypt,
    delete_secret,
    master_key_configured,
    unreadable_secrets,
)

SETTINGS_URL = "/plus/settings/connections#master-key"
PAUSED = "Waiting: this account's saved settings cannot be read with this server's master key."
PAUSED_REASON = "This account's saved settings cannot be read with this server's master key."
REMOVAL_PAUSED = "Copies can't be removed while saved settings can't be read."
OWNER_UNREADABLE = (
    "Some saved settings of this library's owner cannot be read right now. Nothing was changed. "
    "The owner can see what to do in Settings > Connections."
)

# Saved values that only change how pages look or what they suggest. Losing sight of one
# is no reason to hold back downloads or clean-up. Anything not listed here is.
_COSMETIC = frozenset(
    {
        "anilist_oauth_token",
        "anilist_username",
        "display_name",
        "llm_api_key",
        "llm_backend",
        "llm_model",
        "onboarding_completed",
        "onboarding_intent",
        "onboarding_setup_path",
    }
)
# In the order people are likely to care about them.
_LABELS = (
    ("realdebrid_", "Real-Debrid"),
    ("plex_", "Plex"),
    ("riven_", "Riven"),
    ("seerr_", "Seerr"),
    ("overseerr_", "Seerr"),
    ("prowlarr_", "Prowlarr"),
    ("qbittorrent_", "qBittorrent"),
    ("radarr_", "Radarr"),
    ("sonarr_", "Sonarr"),
    ("tmdb_", "TMDB"),
    ("preferred_playback_provider", "Playback source"),
    ("acquisition_policy", "Video quality & downloads"),
    ("anilist_", "AniList"),
    ("llm_", "AI provider"),
    ("display_name", "Display name"),
    ("onboarding_", "Setup progress"),
)
_TRACKERS = {"anilist": "AniList sync", "myanimelist": "MyAnimeList sync"}
_HOW_TO_START = (
    "Start the server with the original key. With Docker Compose, repeat the full 'up -d' command "
    "it was started with, because 'restart' keeps the old key."
)


@dataclass(frozen=True, slots=True)
class UnreadableSettings:
    """What one account has saved that cannot be opened right now."""

    names: tuple[str, ...]
    trackers: tuple[str, ...]
    watch_link: bool
    key_configured: bool
    some_readable: bool

    @property
    def items(self) -> tuple[str, ...]:
        """Names a person recognises, without repeats."""
        found = [
            label
            for prefix, label in _LABELS
            if any(name.startswith(prefix) for name in self.names)
        ]
        known = tuple(prefix for prefix, _ in _LABELS)
        if any(not name.startswith(known) for name in self.names):
            found.append("Other saved settings")
        found.extend(_TRACKERS.get(provider, "Tracker sync") for provider in self.trackers)
        if self.watch_link:
            found.append("Apple TV watch link")
        return tuple(dict.fromkeys(found))

    @property
    def pauses_background_work(self) -> bool:
        return any(name not in _COSMETIC for name in self.names)

    @property
    def waiting(self) -> str:
        """What stands still for this account meanwhile, as the start of a sentence."""
        tracker_sync = self.trackers or "anilist_oauth_token" in self.names
        if self.pauses_background_work and tracker_sync:
            return "automatic downloads, clean-up and tracker sync wait"
        if self.pauses_background_work:
            return "automatic downloads and clean-up wait"
        return "tracker sync waits" if tracker_sync else ""

    @property
    def explanation(self) -> str:
        """The cause and the way out in plain words, for people and agents alike."""
        return WRONG_KEY if self.key_configured else NO_KEY


def _opens(blob: str) -> bool:
    try:
        decrypt(blob)
    except SecretUnreadable:
        return False
    except (TypeError, ValueError):
        return True  # damaged text, not a question of keys
    return True


def _unreadable_trackers(db, user_id: int) -> tuple[str, ...]:
    return tuple(
        row[0]
        for row in db.execute(
            "SELECT provider, encrypted_bundle FROM tracker_bridge_connections "
            "WHERE user_id = ? AND encrypted_bundle IS NOT NULL ORDER BY provider",
            (user_id,),
        ).fetchall()
        if not _opens(row[1])
    )


def _unreadable_watch_link(db, user_id: int) -> bool:
    return any(
        not _opens(row[0])
        for row in db.execute(
            "SELECT encrypted_secret FROM watch_integrations WHERE user_id = ? AND enabled = 1",
            (user_id,),
        ).fetchall()
    )


def unreadable_settings(db, user_id: int) -> UnreadableSettings | None:
    """This account's unreadable settings, or ``None`` when everything opens."""
    names = unreadable_secrets(db, user_id)
    trackers = _unreadable_trackers(db, user_id)
    watch_link = _unreadable_watch_link(db, user_id)
    if not (names or trackers or watch_link):
        return None
    saved = db.execute(
        "SELECT count(*) FROM user_secrets WHERE user_id = ?", (user_id,)
    ).fetchone()[0]
    return UnreadableSettings(
        names=names,
        trackers=trackers,
        watch_link=watch_link,
        key_configured=master_key_configured(),
        some_readable=saved > len(names),
    )


def paused_accounts(db) -> tuple[int, ...]:
    """Accounts whose background work must wait for the right key.

    Their schedules, queues and failure counts are left alone, so the work carries on
    from where it stopped once the settings can be read again.
    """
    paused: set[int] = set()
    for user_id, name, blob in db.execute(
        "SELECT user_id, key_name, encrypted_value FROM user_secrets"
    ).fetchall():
        if user_id not in paused and name not in _COSMETIC and not _opens(blob):
            paused.add(user_id)
    return tuple(sorted(paused))


def accounts_unable_to_read(db, name: str) -> tuple[int, ...]:
    """Accounts that saved this one value but whose key does not open it."""
    return tuple(
        row[0]
        for row in db.execute(
            "SELECT user_id, encrypted_value FROM user_secrets WHERE key_name = ? ORDER BY user_id",
            (name,),
        ).fetchall()
        if not _opens(row[1])
    )


def background_paused(db, user_id: int) -> bool:
    """``paused_accounts`` for one account."""
    return any(name not in _COSMETIC for name in unreadable_secrets(db, user_id))


def require_readable_connections(db, user_id: int) -> None:
    """Stop an action that would mistake an unreadable connection for a missing one."""
    if background_paused(db, user_id):
        raise SecretUnreadable()


def clear_unreadable(db, user_id: int) -> tuple[str, ...]:
    """Delete one account's unreadable values because its owner confirmed it.

    Readable values and other accounts stay. A service in use is disconnected as a whole,
    the same way as its own Disconnect button, so shared libraries and playback links
    learn that it is gone.
    """
    from omakase.plus import connections
    from omakase.plus.tracker_reconciliation import Provider
    from omakase.plus.tracker_sync import configured_service
    from omakase.plus.watch.apple_tv import disable_integration

    current = unreadable_settings(db, user_id)
    if current is None:
        return ()
    for integration in connections.unreadable_integrations(db, user_id):
        connections.disconnect_connection(db, user_id, integration)
    for name in unreadable_secrets(db, user_id):
        delete_secret(db, user_id, name)
    trackers = set(current.trackers)
    if "anilist_oauth_token" in current.names:
        trackers.add(Provider.ANILIST.value)
    for provider in sorted(trackers):
        configured_service(db).disconnect(user_id, Provider(provider))
    if current.watch_link:
        disable_integration(db, user_id=user_id)
    return current.items


def operator_warning(db) -> str:
    """One line for the server log and the doctor check, or an empty string.

    Counts only: no account, address or setting is named.
    """
    accounts = {
        row[0]
        for query in (
            "SELECT user_id, encrypted_value FROM user_secrets",
            "SELECT user_id, encrypted_bundle FROM tracker_bridge_connections "
            "WHERE encrypted_bundle IS NOT NULL",
            "SELECT user_id, encrypted_secret FROM watch_integrations WHERE enabled = 1",
        )
        for row in db.execute(query).fetchall()
        if not _opens(row[1])
    }
    if not accounts:
        return ""
    who = "1 account" if len(accounts) == 1 else f"{len(accounts)} accounts"
    if not master_key_configured():
        return (
            f"OMAKASE_PLUS_MASTER_KEY is not set, so settings saved by {who} cannot be read. "
            f"Nothing was changed or deleted. {_HOW_TO_START}"
        )
    return (
        f"OMAKASE_PLUS_MASTER_KEY does not match the key that encrypted settings saved by {who}. "
        f"Nothing was changed or deleted. {_HOW_TO_START} If it is lost, each affected account can "
        "clear its unreadable settings in Settings > Connections."
    )


def operator_warning_for(database: Path) -> str:
    """``operator_warning`` for a database file, opened read-only."""
    uri = f"file:{quote(database.resolve().as_posix(), safe='/:')}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only = ON")
        return operator_warning(db)
