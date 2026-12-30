"""Read-only playback navigation candidates; only the Play POST grants playback."""

from __future__ import annotations

import json
import math
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from urllib.parse import urlencode

from omakase.plus import households, quality_publication
from omakase.plus.providers import playback as playback_providers
from omakase.plus.web_playback_source import publication_identity, qualified_publication
from omakase.plus.web_playback_store import watch_barriers


def enabled():
    truthy = {"true", "1", "yes", "on"}
    return (
        os.getenv("OMAKASE_PLUS_PRIVATE", "").strip().lower() in truthy
        and os.getenv("OMAKASE_PLUS_WEB_PLAYER_ENABLED", "").strip().lower() in truthy
    )


def _url(scope, monitor_id, episode):
    return f"/plus/watch/{int(monitor_id)}/{int(episode)}?" + urlencode(
        {"library_id": scope.library_id, "play": "1"}
    )


def _monitor(db, scope, card, owned):
    if scope.kind == "personal":
        row = owned().get(card["id"])
        same = (
            row is not None
            and row["anilist_id"] == card["anilist_id"]
            and (row["season_number"] or 0) == (card["season_number"] or 0)
        )
        return row if same else None
    households.revalidate_scope(db, scope)
    if scope.kind == "household":
        from omakase.plus.household_media import binding

        media = binding(db, scope, item_id=card["id"])
        if media.domain != "anime" or not media.legacy_id:
            return None
        monitor_id = media.legacy_id
    else:
        monitor_id = card["id"]
    return db.execute(
        "SELECT * FROM media_monitors WHERE id=? AND user_id=? AND anilist_id=? AND COALESCE(season_number,0)=?",
        (monitor_id, scope.operational_owner_id, card["anilist_id"], card["season_number"] or 0),
    ).fetchone()


def _candidates(db, scope, monitor, publication=None):
    """Strict current single-file selection, including unbound personal legacy rows.

    Legacy candidates do not create resources or bypass the full source resolver.
    Bound media additionally uses the gateway's publication identity unchanged.
    """
    season = monitor["season_number"] or 0
    film = "format" in monitor.keys() and monitor["format"] == "MOVIE"
    if film != (season == 0):
        return {}
    try:
        receipt, manifest = publication() if publication is not None else qualified_publication(db)
    except (ValueError, KeyError, TypeError, RecursionError):
        return {}
    titles = [t for t in manifest["titles"] if t["anilist_id"] == monitor["anilist_id"]]
    if len(titles) != 1 or ((titles[0].get("format") == "MOVIE") != film):
        return {}
    title = titles[0]["canonical_title"]
    if (
        not isinstance(title, str)
        or title in {"", ".", ".."}
        or any(c in "/\\" or ord(c) < 32 for c in title)
    ):
        return {}
    bindings = db.execute(
        "SELECT i.id,i.resource_id,r.legacy_id FROM library_items i JOIN library_resources r ON r.id=i.resource_id WHERE i.library_id=? AND i.state='active' AND i.domain='anime' AND r.owner_user_id=? AND r.legacy_id=? AND i.canonical_id=? AND i.season_number=? AND r.domain=i.domain AND r.canonical_id=i.canonical_id AND r.season_number=i.season_number",
        (
            scope.library_id,
            scope.operational_owner_id,
            str(monitor["id"]),
            str(monitor["anilist_id"]),
            season,
        ),
    ).fetchall()
    if len(bindings) > 1 or (scope.kind == "household" and len(bindings) != 1):
        return {}
    # A promoted resource is never implicitly rebound into the personal catalog.
    if (
        not bindings
        and db.execute(
            "SELECT 1 FROM library_resources WHERE owner_user_id=? AND domain='anime' AND legacy_id=?",
            (scope.operational_owner_id, str(monitor["id"])),
        ).fetchone()
    ):
        return {}
    files = [
        f
        for f in receipt["publication_files"]
        if f["selected"]
        and f["anilist_id"] == monitor["anilist_id"]
        and f["season_number"] == (1 if film else season)
    ]
    if film and (len(files) != 1 or files[0]["episodes"] != [1]):
        return {}
    verified: dict[str, list] = {}
    for row in db.execute(
        "SELECT * FROM media_assets WHERE monitor_id=? AND status='downloaded' AND inventory_verified_at IS NOT NULL",
        (monitor["id"],),
    ):
        verified.setdefault(str(row["torrent_hash"]).upper(), []).append(row)
    candidates = {}
    for file in files:
        episodes = file["episodes"]
        if len(episodes) != 1 or type(episodes[0]) is not int or episodes[0] < 1:
            continue
        episode = episodes[0]
        if sum(episode in f["episodes"] for f in files) != 1:
            continue
        assets = verified.get(file["torrent_hash"], [])
        published = [a for a in titles[0]["assets"] if a["torrent_hash"] == file["torrent_hash"]]
        if len(assets) != 1 or len(published) != 1:
            continue
        asset = assets[0]
        if (
            asset["inventory_fingerprint"] != file["inventory_generation"]
            or quality_publication.source_generation(db, asset["id"]) != file["source_generation"]
        ):
            continue
        if PurePosixPath(file["source"]).suffix.lower() not in {
            ".mkv",
            ".mp4",
            ".avi",
            ".m4v",
            ".mov",
            ".webm",
            ".ts",
        }:
            continue
        identity = (
            publication_identity(
                bindings[0], asset["id"], file, published[0].get("language_contract")
            )
            if bindings
            else None
        )
        candidates[0 if film else episode] = identity
    return candidates


@dataclass
class Playable:
    """What a personal library can play on its own cloud or local route.

    Readiness and the play links share one of these, so a list reads its source once.
    """

    scope: households.LibraryScope
    selection: playback_providers.Selection
    read: Callable[[list], dict] | None  # None when the files cannot be looked at
    found: dict = field(default_factory=dict)

    @property
    def seen(self):
        return self.read is not None

    def load(self, monitor_ids):
        """Read the shows not read yet, together."""
        wanted = [key for key in monitor_ids if key not in self.found]
        if wanted and self.read is not None:
            self.found.update(self.read(wanted))

    def episodes(self, monitor_id):
        """Episodes that can play (0 is a film), or None when this show was not judged."""
        self.load([monitor_id])
        return self.found.get(monitor_id)


def library_playable(db, *, user_id, library_scope=None, selection=None, torrents=None):
    """The viewer's own cloud or local route, or None where the Plex rules apply.

    Shared libraries, Plex, no source and a saved source that cannot be read all keep
    the Plex rules. A route whose files cannot be looked at now is returned unseen:
    nothing on it counts as ready, and nothing as missing.
    """
    from omakase.plus import library_disk, local_library
    from omakase.plus.debrid_anime import anime_episodes, load_anime_assets
    from omakase.plus.debrid_library import account_token

    scope = library_scope or _own_library(db, user_id)
    if scope is None or scope.kind != "personal" or scope.viewer_id != user_id:
        return None
    selection = selection or playback_providers.select(db, user_id)
    if selection.cloud_route:

        def read_cloud(monitor_ids):
            loaded = load_anime_assets(db, scope, monitor_ids)
            return {
                key: anime_episodes(db, scope, key, torrents=torrents, loaded=loaded)
                if loaded.get(key, (None, ()))[0] is not None
                else None
                for key in monitor_ids
            }

        return Playable(scope, selection, read_cloud if account_token(db, user_id) else None)
    # Without a library folder there is nothing on this server to look at.
    if selection.local_route and os.getenv("OMAKASE_LIBRARY_ROOT", "").strip():

        def read_local(monitor_ids):
            return {
                key: set(local_library.local_anime_episodes(db, user_id, key))
                for key in monitor_ids
            }

        here = library_disk.state(db) == library_disk.HERE
        return Playable(scope, selection, read_local if here else None)
    return None


def _own_library(db, user_id):
    row = db.execute(
        "SELECT library_id FROM personal_libraries WHERE user_id=?", (user_id,)
    ).fetchone()
    if row is None:
        return None
    try:
        return households.resolve_scope(db, viewer_id=user_id, library_id=row[0])
    except households.HouseholdError:
        return None


def attach_navigation(db, cards, *, user_id, library_scope=None, playable=None):
    """Attach actor-owned partial activity even when the player flag is off.

    Pass the ``playable`` that readiness was worked out from, so it is not read twice.
    """
    try:
        scope = library_scope or households.selected_scope(db, viewer_id=user_id)
        if scope.viewer_id != user_id:
            return cards
        households.revalidate_scope(db, scope)
    except households.HouseholdError:
        return cards
    # Share the qualified publication only within one SQLite read snapshot.
    # Actual playback still resolves and revalidates independently on each request.
    own_snapshot = not db.in_transaction
    if own_snapshot:
        db.execute("BEGIN")
    try:
        return _attach_navigation(db, cards, user_id, scope, playable)
    finally:
        if own_snapshot:
            db.rollback()


def _attach_navigation(db, cards, user_id, scope, playable):
    from functools import lru_cache

    @lru_cache(maxsize=1)
    def publication():
        try:
            return qualified_publication(db)
        except (ValueError, KeyError, TypeError, RecursionError):
            return None

    player_enabled = enabled()
    if scope.kind != "personal":
        selection, playable = playback_providers.shared_publication(), None
    elif playable is not None and playable.scope == scope:
        selection = playable.selection
    else:
        selection = playback_providers.select(db, user_id)
        playable = library_playable(db, user_id=user_id, library_scope=scope, selection=selection)
    # Cloud and local routes play their own files, never the Plex publication.
    own_route = scope.kind == "personal" and selection.direct_playback_route
    unseen = playable is not None and not playable.seen
    catalog_only = selection.provider is not None and not selection.supports("play")

    # Each of these is read once for the whole list, and only when a card needs it.
    @lru_cache(maxsize=1)
    def owned():
        households.revalidate_scope(db, scope)
        rows = db.execute(
            "SELECT * FROM media_monitors WHERE user_id=?", (scope.operational_owner_id,)
        )
        return {row["id"]: row for row in rows}

    @lru_cache(maxsize=1)
    def activity_by_show():
        shows: dict = {}
        for row in db.execute(
            "SELECT * FROM web_playback_watch WHERE user_id=? AND library_id=? AND covered_seconds>0 ORDER BY last_played_at DESC,id DESC",
            (user_id, scope.library_id),
        ):
            shows.setdefault((row["anilist_id"], row["season_number"]), []).append(row)
        return shows

    @lru_cache(maxsize=1)
    def barriers():
        return watch_barriers(db, user_id=user_id)

    @lru_cache(maxsize=1)
    def completions():
        shows: dict = {}
        for row in db.execute(
            "SELECT anilist_id,season_number,barrier,episode_number FROM web_playback_completions WHERE user_id=?",
            (user_id,),
        ):
            shows.setdefault((row[0], row[1], row[2]), set()).add(row[3])
        return shows

    @lru_cache(maxsize=1)
    def native_resumes_by_show():
        shows: dict = {}
        for row in db.execute(
            """SELECT canonical_id,season_number,n.watch_barrier,episode_number,publication_identity,
                      position_seconds,duration_seconds,updated_at
               FROM web_playback_resumes r JOIN web_playback_native_resumes n USING(target_key)
               WHERE user_id=? AND library_id=? AND domain='anime'
                 AND position_seconds>0 AND position_seconds<duration_seconds
               ORDER BY updated_at DESC""",
            (user_id, scope.library_id),
        ):
            shows.setdefault(tuple(row)[:3], []).append(tuple(row)[3:])
        return shows

    if playable is not None and selection.cloud_route and player_enabled:
        playable.load([card["id"] for card in cards])
    for card in cards:
        show = (card["anilist_id"], card["season_number"])
        activity = activity_by_show().get(show, ())
        barrier = barriers().get(show, 0)
        completed = completions().get((*show, barrier), set())
        partial = []
        for watch in activity:
            if watch["episode_number"] in completed:
                continue
            cycle = db.execute(
                "SELECT c.intervals_json FROM web_playback_cycle_coverage c JOIN web_playback_resumes r USING(target_key) WHERE r.user_id=? AND r.library_id=? AND r.domain='anime' AND r.canonical_id=? AND r.season_number=? AND r.episode_number=? AND r.media_version=? AND c.barrier=?",
                (
                    user_id,
                    scope.library_id,
                    str(card["anilist_id"]),
                    card["season_number"],
                    watch["episode_number"],
                    watch["media_version"],
                    barrier,
                ),
            ).fetchone()
            fresh = bool(cycle and any(end > start for start, end in json.loads(cycle[0])))
            if fresh or (barrier == 0 and watch["completed_at"] is None):
                partial.append(watch)
        card["partial_playback"] = bool(partial) and card.get("watch_status") != "completed"
        if card["partial_playback"]:
            card["lifecycle"] = "in_progress"
        if not player_enabled:
            card["web_player_disabled"] = True
            card["playback_navigation_state"] = (
                "Web player is disabled on this host (set OMAKASE_PLUS_WEB_PLAYER_ENABLED=true)"
            )
            continue
        card.update(
            play_url=None,
            episode_play_urls={},
            playback_navigation_state="Current published episode unavailable",
        )
        if catalog_only:
            card["playback_navigation_state"] = f"{selection.label} playback is not available yet"
            continue
        try:
            monitor = _monitor(db, scope, card, owned)
            if monitor is None or card.get("state") == "archived":
                continue
            if own_route:
                episodes = playable.episodes(monitor["id"]) if playable is not None else None
                candidates = dict.fromkeys(sorted(episodes or ()))
            else:
                candidates = _candidates(db, scope, monitor, publication)
            if 0 in candidates:
                card.update(
                    play_url=_url(scope, monitor["id"], 0),
                    play_label="Play",
                    play_episode=None,
                    playback_navigation_state="",
                )
                continue
            card["episode_play_urls"] = {ep: _url(scope, monitor["id"], ep) for ep in candidates}
            episode = card.get("next_episode")
            if (
                episode is None
                and card.get("watch_status") != "completed"
                and int(card.get("progress_episodes") or 0) == 0
            ):
                episode = 1
            resumed = False
            resume_updated = 0
            for watch in partial:
                ep = watch["episode_number"]
                if ep not in candidates:
                    continue
                # Resume provenance outlives seven-day session cleanup. Missing
                # legacy/unbound proof stays ordinary Play, never guessed Resume.
                proof = db.execute(
                    "SELECT publication_identity,duration_seconds,position_seconds,updated_at,n.watch_barrier "
                    "FROM web_playback_resumes r LEFT JOIN web_playback_native_resumes n USING(target_key) "
                    "WHERE user_id=? AND library_id=? AND domain='anime' AND canonical_id=? AND season_number=? AND episode_number=? AND media_version=?",
                    (
                        user_id,
                        scope.library_id,
                        str(card["anilist_id"]),
                        card["season_number"],
                        ep,
                        watch["media_version"],
                    ),
                ).fetchone()
                if (
                    candidates[ep] is None
                    or not proof
                    or proof[0] != candidates[ep]
                    or proof[4] not in (None, barrier)
                ):
                    continue
                episode, resumed = ep, True
                card["episode_resume"] = episode_resume(proof[2], proof[1])
                resume_updated = proof[3]
                break
            if card.get("watch_status") != "completed" and candidates:
                watched_to = card.get("progress_episodes") or 0
                key = (str(card["anilist_id"]), card["season_number"], barrier)
                native_resumes = [
                    row
                    for row in native_resumes_by_show().get(key, ())
                    if row[0] > watched_to and row[4] >= resume_updated
                ][:100]
                for ep, identity, position, duration, updated_at in native_resumes:
                    if ep in completed or not identity or candidates.get(ep) != identity:
                        continue
                    episode, resumed = ep, True
                    card.update(
                        episode_resume=episode_resume(position, duration),
                        native_resume_at=datetime.fromtimestamp(updated_at, UTC).isoformat(),
                        lifecycle="in_progress",
                        lifecycle_label="In progress",
                        partial_playback=True,
                    )
                    break
            if episode is not None and episode in candidates:
                card.update(
                    play_url=_url(scope, monitor["id"], episode),
                    play_label="Resume" if resumed else "Play",
                    play_episode=episode,
                    playback_navigation_state="",
                )
            next_ep = card.get("next_episode")
            is_movie = str(card.get("format") or "").upper() == "MOVIE"
            has_resume = bool(card.get("episode_resume") or card.get("partial_playback"))
            playable_next = bool(next_ep and next_ep in candidates)
            if playable_next and not card.get("removal_status"):
                card["new_episode_available"] = True
                card["caught_up"] = False
                if card.get("watch_status") == "completed" and not is_movie:
                    card["resurfaced"] = True
                    card["lifecycle"] = "in_progress"
                    card["lifecycle_label"] = "New episode found"
            elif (
                str(card.get("release_status") or "") == "RELEASING"
                and int(card.get("progress_episodes") or 0) > 0
                and not has_resume
                and card.get("watch_status") != "completed"
                and not is_movie
                and not unseen
            ):
                card["caught_up"] = True
                card["new_episode_available"] = False
                card["lifecycle"] = "waiting"
                card["lifecycle_label"] = "Caught up"
                card["status_label"] = "Caught up · Waiting for the next episode"
                card["play_url"] = None
        except (ValueError, KeyError, TypeError, RecursionError):
            # Corrupt or stale publication remains an overview, never a capability.
            continue
    return cards


def episode_resume(position, duration):
    """A saved playhead can describe resume, never completion or coverage."""
    if not 0 < position < duration:
        return None
    return {
        "percent": min(99, max(1, round(100 * position / duration))),
        "minutes_left": math.ceil((duration - position) / 60),
    }


def catalog_resume_progress(db, scope, domain, *, cloud=False):
    """Read personal playback progress by canonical title for collection cards."""
    from omakase.plus.cloud_progress import valid_key

    if cloud:
        rows = db.execute(
            "SELECT file_key AS identity,position_seconds,duration_seconds "
            "FROM cloud_playback_resumes WHERE user_id=? AND file_key GLOB ? "
            "ORDER BY updated_at DESC LIMIT 200",
            (scope.viewer_id, f"named:{domain}:*"),
        )
    else:
        rows = db.execute(
            "SELECT canonical_id AS identity,position_seconds,duration_seconds "
            "FROM web_playback_resumes WHERE user_id=? AND library_id=? AND domain=? "
            "ORDER BY updated_at DESC LIMIT 200",
            (scope.viewer_id, scope.library_id, domain),
        )
    progress = {}
    for row in rows:
        identity = row["identity"]
        if cloud:
            if not valid_key(identity):
                continue
            identity = identity.split(":")[2]
        if identity not in progress:
            projected = episode_resume(row["position_seconds"], row["duration_seconds"])
            if projected:
                progress[identity] = projected["percent"]
    return progress


def exact_next_url(db, *, source, monitor_id):
    """Explicit next click only; no acquisition, cross-season or alternate title."""
    if not enabled():
        return None
    try:
        scope = source._scope
        households.revalidate_scope(db, scope)
        if source.actor_user_id != scope.viewer_id or source.library_id != scope.library_id:
            return None
        monitor = db.execute(
            "SELECT * FROM media_monitors WHERE id=? AND user_id=? AND anilist_id=? AND season_number=?",
            (monitor_id, scope.operational_owner_id, source.anilist_id, source.season_number),
        ).fetchone()
        if monitor is None:
            return None
        episode = source.episode_number + 1
        candidates = _candidates(db, scope, monitor)
        return _url(scope, monitor_id, episode) if episode in candidates else None
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
