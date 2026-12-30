"""Bounded notifications derived exclusively from this account's saved domain state.

No provider, metadata, history import, image request or media mutation occurs here.
Completion versions keep a later rewatch distinct from a dismissed old reminder.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone

from omakase.plus.completion_cleanup import get_completion_prompt_preference
from omakase.plus.households import _transaction as _tx
from omakase.plus.households import feature_enabled as households_enabled

_LIMIT = 20
_COUNT_CAP = 100

_ANIME = """
WITH anime AS (
 SELECT e.id AS entry_id,m.id AS monitor_id,m.anilist_id,m.title,e.completed_at AS created_at,
        COALESCE((SELECT v.score_ten FROM watch_events v
                  WHERE v.watch_entry_id=e.id AND v.user_id=e.user_id
                    AND v.disposition='accepted' AND v.score_ten IS NOT NULL
                  ORDER BY v.id DESC LIMIT 1),
                 (SELECT t.score_ten FROM tracker_media_actions t
                  WHERE t.user_id=e.user_id AND t.tracker IN ('anilist','myanimelist')
                    AND t.media_id=e.anilist_id
                    AND t.action='completed' AND t.score_ten IS NOT NULL
                  ORDER BY t.id DESC LIMIT 1)) AS rating
 FROM watch_entries e JOIN media_monitors m
 ON m.id=e.monitor_id AND m.user_id=e.user_id AND m.anilist_id=e.anilist_id
    AND COALESCE(m.season_number,0)=e.season_number
 WHERE e.user_id=:user_id AND e.status='completed' AND e.completed_at IS NOT NULL
)
"""

# Each source is independently indexed/ordered/limited after account UI-state filters.
_MOVIE_MEDIA_ELIGIBILITY = """(
  (
    EXISTS (
      SELECT 1 FROM movie_submissions s
      WHERE s.cleanup_owner_id=:user_id AND s.imdb_id=h.imdb_id AND s.cleanup_tag IS NOT NULL
        AND NOT EXISTS (
          SELECT 1 FROM movie_cleanup_jobs j
          WHERE j.user_id=:user_id AND j.imdb_id=h.imdb_id
            AND j.cleanup_tag=s.cleanup_tag AND j.stage='complete'
        )
    )
    OR EXISTS (
      SELECT 1 FROM movie_fallback_transfers mf
      WHERE mf.user_id=:user_id AND mf.imdb_id=h.imdb_id
        AND mf.state IN ('downloaded','existing_copy')
    )
    OR EXISTS (
      SELECT 1 FROM movie_requests mr
      WHERE mr.user_id=:user_id AND mr.imdb_id=h.imdb_id
        AND mr.code!='copy_removed'
        AND mr.state IN ('requested','searching','acquiring','verifying')
    )
  )
  AND NOT EXISTS (
    SELECT 1 FROM movie_cleanup_jobs j2
    WHERE j2.user_id=:user_id AND j2.imdb_id=h.imdb_id AND j2.stage IN ('awaiting_plex','complete')
  )
  AND NOT EXISTS (
    SELECT 1 FROM movie_requests mr2
    WHERE mr2.user_id=:user_id AND mr2.imdb_id=h.imdb_id AND mr2.code='copy_removed'
  )
)"""

_TV_MEDIA_ELIGIBILITY = """(
  EXISTS (
    SELECT 1 FROM tv_provider_requests tpr
    WHERE tpr.user_id=:user_id AND tpr.title_id=h.tmdb_id AND tpr.submission IN ('accepted','observed')
  )
  OR EXISTS (
    SELECT 1 FROM tv_season_pack_transfers tsp
    WHERE tsp.user_id=:user_id AND tsp.title_id=h.tmdb_id AND tsp.state IN ('downloaded','existing_copy')
  )
  OR EXISTS (
    SELECT 1 FROM tv_fallback_transfers ttf
    WHERE ttf.user_id=:user_id AND ttf.title_id=h.tmdb_id AND ttf.state IN ('downloaded','existing_copy')
  )
)"""

_SOURCES = {
    "anime_rating": """
SELECT 'completed_unrated:anime:'||entry_id||':'||created_at AS id,
        'completed_unrated' AS kind,'anime' AS media_type,title,rating,created_at,
        '/plus/library/'||monitor_id||'#watch-tracking' AS href,anilist_id AS artwork_ref
 FROM anime WHERE rating IS NULL
""",
    "movie_rating": """
SELECT 'completed_unrated:movie:'||h.imdb_id||':'||COALESCE(h.status_updated_at,h.updated_at),
        'completed_unrated','movie',c.title,h.rating,
        COALESCE(h.status_updated_at,h.updated_at),
        '/plus/movies/'||h.imdb_id||'#movie-rating',c.poster_url
 FROM movie_history h JOIN movie_catalog c ON c.user_id=h.user_id AND c.imdb_id=h.imdb_id
 WHERE h.user_id=:user_id AND h.status='completed' AND h.rating IS NULL
       AND h.status_source IN ('manual','plex')
""",
    "tv_rating": """
SELECT 'completed_unrated:tv:'||h.tmdb_id||':'||h.updated_at,
        'completed_unrated','tv',COALESCE(json_extract(c.metadata_json,'$.title'),'TV show'),
        h.rating,h.updated_at,'/plus/tv/'||h.tmdb_id||'#tv-history',
        json_extract(c.metadata_json,'$.poster_url')
 FROM tv_history h JOIN tv_catalog c ON c.user_id=h.user_id AND c.tmdb_id=h.tmdb_id
 WHERE h.user_id=:user_id AND h.status='completed' AND h.rating IS NULL
       AND h.status_source IN ('manual','plex')
""",
    "anime_media": """
SELECT 'removal_reminder:anime:'||n.monitor_id||':'||n.created_at,
        'removal_reminder','anime',n.title,n.rating,n.created_at,
        '/plus/library/'||n.monitor_id||'/remove',n.anilist_id
 FROM anime n
 WHERE NOT EXISTS (SELECT 1 FROM media_title_removals r
                   WHERE r.user_id=:user_id AND r.monitor_id=n.monitor_id
                     AND (r.status!='complete' OR r.completed_at>=n.created_at))
 AND EXISTS (
  SELECT 1 FROM media_assets a JOIN media_providers p ON p.id=a.provider_id
  WHERE a.monitor_id=n.monitor_id AND p.user_id=:user_id
    AND (p.kind='realdebrid'
         OR (p.kind='qbittorrent' AND :user_id=(SELECT MIN(id) FROM users)))
    AND a.provider_asset_id!='' AND a.ownership='monitor_owned'
    AND a.provenance='omakase_created' AND a.created_by_run_id IS NOT NULL
    AND a.shared_reference_count=0 AND a.downloaded_once=1 AND a.status='downloaded'
    AND a.inventory_verified_at IS NOT NULL AND a.usable_coverage_json!='[]'
    AND NOT EXISTS (SELECT 1 FROM media_assets other
                    WHERE other.monitor_id!=a.monitor_id AND other.status!='removed'
                      AND other.torrent_hash=a.torrent_hash)
    AND NOT EXISTS (SELECT 1 FROM media_assets other
                    WHERE other.monitor_id!=a.monitor_id AND other.status!='removed'
                      AND other.provider_asset_id=a.provider_asset_id)
    AND NOT EXISTS (
      SELECT 1 FROM media_monitors own JOIN media_monitors other
      ON other.id!=own.id AND other.anilist_id=own.anilist_id
         AND other.season_number IS own.season_number
      JOIN media_assets shared ON shared.monitor_id=other.id
      WHERE own.id=a.monitor_id AND shared.status='downloaded'
        AND shared.inventory_verified_at IS NOT NULL AND shared.usable_coverage_json!='[]'
        AND NOT EXISTS (SELECT 1 FROM media_title_removals r WHERE r.monitor_id=other.id)
    )
 )
""",
    "movie_media": (
        "SELECT 'removal_reminder:movie:'||h.imdb_id||':'||COALESCE(h.status_updated_at,h.updated_at),"
        " 'removal_reminder','movie',c.title,h.rating,"
        " COALESCE(h.status_updated_at,h.updated_at),"
        " '/plus/movies/'||h.imdb_id||'/remove',c.poster_url"
        " FROM movie_history h JOIN movie_catalog c ON c.user_id=h.user_id AND c.imdb_id=h.imdb_id"
        " WHERE h.user_id=:user_id AND h.status='completed'"
        " AND h.status_source IN ('manual','plex') AND " + _MOVIE_MEDIA_ELIGIBILITY
    ),
    "tv_media": (
        "SELECT 'removal_reminder:tv:'||h.tmdb_id||':'||h.updated_at,"
        " 'removal_reminder','tv',COALESCE(json_extract(c.metadata_json,'$.title'),'TV show'),"
        " h.rating,h.updated_at,'/plus/tv/'||h.tmdb_id||'/remove',"
        " json_extract(c.metadata_json,'$.poster_url')"
        " FROM tv_history h JOIN tv_catalog c ON c.user_id=h.user_id AND c.tmdb_id=h.tmdb_id"
        " WHERE h.user_id=:user_id AND h.status='completed'"
        " AND h.status_source IN ('manual','plex') AND " + _TV_MEDIA_ELIGIBILITY
    ),
    "anime_request_issue": """
SELECT 'request_issue:anime:'||m.id||':'||COALESCE(m.last_checked_at,m.updated_at),
       'request_issue','anime',m.title,NULL,COALESCE(m.last_checked_at,m.updated_at),
       '/plus/requests#requests-attention',m.anilist_id
 FROM for_you_requests r
 JOIN media_monitors m ON m.user_id=r.user_id AND m.anilist_id=r.title_id
 WHERE r.user_id=:user_id AND r.kind='anime'
   AND m.active=1 AND m.consecutive_failures>=2
   AND NOT EXISTS (
     SELECT 1 FROM media_assets a
     WHERE a.monitor_id=m.id AND a.status IN ('downloaded','queued','downloading')
   )
   AND NOT EXISTS (
     SELECT 1 FROM media_title_removals rm
     WHERE rm.user_id=:user_id AND rm.monitor_id=m.id
   )
""",
    "movie_request_issue": """
SELECT 'request_issue:movie:'||mr.imdb_id||':'||mr.updated_at,
       'request_issue','movie',c.title,NULL,mr.updated_at,
       '/plus/requests#requests-attention',c.poster_url
 FROM movie_requests mr
 JOIN movie_catalog c ON c.user_id=mr.user_id AND c.imdb_id=mr.imdb_id
 WHERE mr.user_id=:user_id AND mr.state='unavailable' AND mr.code!='copy_removed'
   AND NOT EXISTS (
     SELECT 1 FROM movie_verifications mv
     WHERE mv.user_id=:user_id AND mv.imdb_id=mr.imdb_id AND mv.state='verified'
   )
   AND NOT EXISTS (
     SELECT 1 FROM movie_cleanup_jobs j
     WHERE j.user_id=:user_id AND j.imdb_id=mr.imdb_id AND j.stage IN ('awaiting_plex','complete')
   )
""",
    "tv_request_issue": """
SELECT 'request_issue:tv:'||r.title_id||':'||COALESCE(tpr.changed_at,tpr.checked_at,r.created_at),
       'request_issue','tv',r.title,NULL,COALESCE(tpr.changed_at,tpr.checked_at,r.created_at),
       '/plus/requests#requests-attention',json_extract(c.metadata_json,'$.poster_url')
 FROM for_you_requests r
 JOIN tv_provider_requests tpr ON tpr.user_id=r.user_id AND tpr.title_id=r.title_id
 LEFT JOIN tv_catalog c ON c.user_id=r.user_id AND c.tmdb_id=r.title_id
 WHERE r.user_id=:user_id AND r.kind='tv' AND tpr.submission='unconfirmed'
   AND NOT EXISTS (
     SELECT 1 FROM tv_season_pack_transfers tsp
     WHERE tsp.user_id=:user_id AND tsp.title_id=r.title_id AND tsp.state IN ('downloaded','existing_copy')
   )
   AND NOT EXISTS (
     SELECT 1 FROM tv_fallback_transfers ttf
     WHERE ttf.user_id=:user_id AND ttf.title_id=r.title_id AND ttf.state IN ('downloaded','existing_copy')
   )
""",
}


# One completed row owns both reasons when completion delete prompts are enabled.
_MEDIA_ELIGIBILITY = _SOURCES["anime_media"].split(" WHERE ", 1)[1].strip()
_ASSET_QUERY = _MEDIA_ELIGIBILITY.split(" AND EXISTS (", 1)[1].rsplit(")", 1)[0]
_MEDIA_REVISION = (
    "("
    + _ASSET_QUERY.replace("SELECT 1 FROM media_assets", "SELECT MAX(a.id) FROM media_assets", 1)
    + ")"
)
_MEDIA_CHANGED = (
    "("
    + _ASSET_QUERY.replace(
        "SELECT 1 FROM media_assets", "SELECT MAX(a.created_at) FROM media_assets", 1
    )
    + ")"
)
_UNPROMPTED_SOURCES = {
    "anime_rating": _SOURCES["anime_rating"],
    "movie_rating": _SOURCES["movie_rating"],
    "tv_rating": _SOURCES["tv_rating"],
}
_SOURCES["anime_rating"] = _SOURCES["anime_rating"].replace(
    "FROM anime WHERE rating IS NULL",
    "FROM anime n WHERE rating IS NULL AND NOT (" + _MEDIA_ELIGIBILITY + ")",
)
_SOURCES["movie_rating"] = _SOURCES["movie_rating"] + " AND NOT " + _MOVIE_MEDIA_ELIGIBILITY
_SOURCES["tv_rating"] = _SOURCES["tv_rating"] + " AND NOT " + _TV_MEDIA_ELIGIBILITY
_SOURCES["anime_media"] = (
    _SOURCES["anime_media"]
    .replace(
        "n.monitor_id||':'||n.created_at",
        "n.monitor_id||':'||n.created_at||':asset:'||" + _MEDIA_REVISION,
    )
    .replace("n.anilist_id\n FROM", "n.anilist_id," + _MEDIA_CHANGED + "\n FROM")
)
_SOURCES["household_request"] = """
SELECT 'household_request:title:'||r.id,'household_request',r.domain,r.title,NULL,
       r.created_at,'/plus/settings/household#request-'||r.id,NULL,NULL,m.display_name
 FROM household_title_requests r JOIN libraries l ON l.id=r.library_id
 JOIN household_memberships m ON m.library_id=r.library_id AND m.user_id=r.actor_user_id
 WHERE l.owner_user_id=:user_id AND l.kind='household' AND l.state='active'
       AND r.state='pending' AND m.state='active' AND m.role='member' AND m.can_request_titles=1
"""


def _window_sql(source: str, *, prompt_enabled: bool = True) -> str:
    candidate = (
        _SOURCES[source] if prompt_enabled else _UNPROMPTED_SOURCES.get(source, _SOURCES[source])
    )
    if source != "household_request":
        extras = "NULL" if source == "anime_media" else "NULL,NULL"
        candidate = f"SELECT d.*,{extras} FROM (" + candidate + ") d"
    # Honor prior-version read/dismiss state only for media that already existed
    # at that acknowledgement. A newly managed asset is a genuinely new signal.
    legacy_read = "CASE WHEN replace(legacy.read_at,' ','T')>=replace(c.signal_at,' ','T') THEN legacy.read_at END"
    legacy_dismiss = "CASE WHEN replace(legacy.dismissed_at,' ','T')>=replace(c.signal_at,' ','T') THEN legacy.dismissed_at END"
    read = "COALESCE(s.read_at," + legacy_read + ")"
    dismissed = "COALESCE(s.dismissed_at," + legacy_dismiss + ")"
    return (
        _ANIME
        + ",candidate(id,kind,media_type,title,rating,created_at,href,artwork_ref,signal_at,requester) AS ("
        + candidate
        + ") SELECT c.*,"
        + read
        + " AS read_at FROM candidate c LEFT JOIN notification_state s"
        + " ON s.user_id=:user_id AND s.notification_id=c.id"
        + " LEFT JOIN notification_state legacy ON legacy.user_id=:user_id"
        + " AND legacy.notification_id=substr(c.id,1,instr(c.id,':asset:')-1)"
        + " AND NOT EXISTS (SELECT 1 FROM notification_state upgraded WHERE upgraded.user_id=:user_id"
        + " AND upgraded.notification_id LIKE legacy.notification_id||':asset:%')"
        + " WHERE (:include_dismissed OR "
        + dismissed
        + " IS NULL)"
        + " AND (NOT :unread_only OR "
        + read
        + " IS NULL)"
        + " AND (:target_id IS NULL OR c.id=:target_id)"
        + " ORDER BY c.created_at DESC LIMIT :cap"
    )


def _params(user_id: int) -> dict:
    if type(user_id) is not int or user_id < 1:
        raise ValueError("Choose a valid account")
    return {"user_id": user_id}


def _artwork_url(row: sqlite3.Row) -> str | None:
    """Emit only existing local routes; the feed never loads artwork or metadata."""
    reference = row["artwork_ref"]
    if row["media_type"] == "anime":
        if type(reference) is int and 0 < reference <= 2_147_483_647:
            return f"/plus/media/{reference}/poster"
        return None
    # Match the same fixed public CDN policy used by movie_artwork. A saved
    # missing/untrusted URL must never become an arbitrary image request.
    if not isinstance(reference, str) or not re.fullmatch(
        r"https://image\.tmdb\.org/t/p/(?:w[0-9]{2,4}|original)/[A-Za-z0-9_-]{1,160}\.(?:jpg|png)",
        reference,
    ):
        return None
    if row["kind"] == "request_issue":
        parts = str(row["id"] or "").split(":")
        item_ref = parts[2] if len(parts) >= 3 else ""
        if row["media_type"] == "movie" and re.fullmatch(r"tt[0-9]{7,10}", item_ref):
            return f"/plus/movies/{item_ref}/artwork"
        if (
            row["media_type"] == "tv"
            and re.fullmatch(r"[1-9][0-9]{0,9}", item_ref)
            and int(item_ref) <= 2_147_483_647
        ):
            return f"/plus/tv/{item_ref}/artwork"
        return None
    if row["media_type"] == "movie":
        identity = re.fullmatch(
            r"/plus/movies/(tt[0-9]{7,10})(?:#movie-rating|/remove)", row["href"]
        )
        return f"/plus/movies/{identity[1]}/artwork" if identity else None
    if row["media_type"] == "tv":
        identity = re.fullmatch(r"/plus/tv/([1-9][0-9]{0,9})(?:#tv-history|/remove)", row["href"])
        if identity and int(identity[1]) <= 2_147_483_647:
            return f"/plus/tv/{identity[1]}/artwork"
    return None


def _item(row: sqlite3.Row) -> dict:
    review = row["kind"] == "removal_reminder"
    title = "".join(c for c in str(row["title"]) if ord(c) >= 32).strip()[:300]
    if row["kind"] == "request_issue":
        return {
            "id": row["id"],
            "kind": "request_issue",
            "media_type": row["media_type"],
            "title": title or "Untitled",
            "message": "Could not grab a playable copy yet. Open Requests to retry or remove it.",
            "actions": [{"kind": "review_issue", "label": "Open in Requests", "href": row["href"]}],
            "href": row["href"],
            "action_label": "Open in Requests",
            "rating": None,
            "created_at": row["created_at"],
            "read": row["read_at"] is not None,
            "artwork_url": _artwork_url(row),
        }
    if row["kind"] == "household_request":
        return {
            "id": row["id"],
            "kind": row["kind"],
            "media_type": row["media_type"],
            "title": title,
            "message": f"{row['requester']} requested this title for your household.",
            "actions": [{"kind": "review_request", "label": "Review request", "href": row["href"]}],
            "href": row["href"],
            "action_label": "Review request",
            "rating": None,
            "created_at": row["created_at"],
            "read": row["read_at"] is not None,
            "artwork_url": None,
        }
    rate_href = row["href"]
    if review:
        if row["media_type"] == "anime":
            rate_href = row["href"].removesuffix("/remove") + "#watch-tracking"
        elif row["media_type"] == "movie":
            rate_href = row["href"].removesuffix("/remove") + "#movie-rating"
        elif row["media_type"] == "tv":
            rate_href = row["href"].removesuffix("/remove") + "#tv-history"
    return {
        "id": row["id"],
        "kind": row["kind"],
        "media_type": row["media_type"],
        "title": title or "Untitled",
        "actions": (
            [
                {
                    "kind": "rate",
                    "label": "Rate title",
                    "href": rate_href,
                }
            ]
            if row["rating"] is None
            else []
        )
        + (
            [{"kind": "review_media", "label": "Review media", "href": row["href"]}]
            if review
            else []
        ),
        "message": (
            (
                "You finished this title. Add your rating and review its saved managed media whenever you are ready."
                if row["media_type"] == "anime"
                else "You finished this title. Rate it and choose whether to remove its saved copy whenever you are ready."
            )
            if review and row["rating"] is None
            else (
                "Saved records show completed, Omakase-managed Real-Debrid media. Keeping or removing it is your choice."
                if row["media_type"] == "anime"
                else "Saved records show a completed media copy. Keeping or removing it is your choice."
            )
            if review
            else "You marked this title watched. Add your rating when you are ready."
        ),
        "href": row["href"],
        "action_label": "Review media" if review else "Rate title",
        "rating": row["rating"],
        "created_at": row["created_at"],
        "read": row["read_at"] is not None,
        "artwork_url": _artwork_url(row),
    }


def _without_playable(db: sqlite3.Connection, user_id: int, rows: list) -> list:
    """Leave out shows that play from files Omakase did not download itself.

    The request page calls them ready, so nothing may say that no copy was found.
    """
    from omakase.plus.web_playback_navigation import library_playable

    playable = library_playable(db, user_id=user_id) if rows else None
    if playable is None:
        return rows
    kept = []
    for row in rows:
        episodes = playable.episodes(int(row["id"].split(":")[2])) or ()
        if not {0, 1}.intersection(episodes):
            kept.append(row)
    return kept


def notification_feed(db: sqlite3.Connection, *, user_id: int) -> dict:
    """Read indexed per-domain windows (at most 101 each); return the newest 20."""
    params = {
        **_params(user_id),
        "cap": _COUNT_CAP + 1,
        "unread_only": False,
        "include_dismissed": False,
        "target_id": None,
    }
    prompt_enabled = get_completion_prompt_preference(db, user_id=user_id)
    rows = []
    unread_total = 0
    for source in _SOURCES:
        if source == "household_request" and not households_enabled():
            continue
        if not prompt_enabled and source.endswith("_media"):
            continue
        sql = _window_sql(source, prompt_enabled=prompt_enabled)
        shown = db.execute(sql, params).fetchall()
        unread = db.execute(sql, {**params, "unread_only": True}).fetchall()
        if source == "anime_request_issue":
            shown = _without_playable(db, user_id, shown)
            unread = _without_playable(db, user_id, unread)
        rows.extend(shown)
        unread_total += len(unread)
    rows.sort(key=lambda row: (row["created_at"].replace(" ", "T"), row["id"]), reverse=True)

    return {
        "items": [_item(row) for row in rows[:_LIMIT]],
        "count": min(len(rows), _COUNT_CAP),
        "unread_count": min(unread_total, _COUNT_CAP),
        "count_capped": len(rows) > _COUNT_CAP,
        "unread_count_capped": unread_total > _COUNT_CAP,
        "limit": _LIMIT,
    }


def set_notification_state(
    db: sqlite3.Connection, *, user_id: int, notification_id: str, action: str
) -> bool:
    """Idempotently read/dismiss a currently eligible signal for this account only."""
    params = _params(user_id)
    if action not in {"read", "dismiss"}:
        raise ValueError("Choose read or dismiss")
    if not isinstance(notification_id, str) or not re.fullmatch(
        r"[A-Za-z0-9_: .+\-]{1,240}", notification_id
    ):
        return False
    parts = notification_id.split(":", 2)
    source = {
        ("completed_unrated", "anime"): "anime_rating",
        ("completed_unrated", "movie"): "movie_rating",
        ("completed_unrated", "tv"): "tv_rating",
        ("removal_reminder", "anime"): "anime_media",
        ("removal_reminder", "movie"): "movie_media",
        ("removal_reminder", "tv"): "tv_media",
        ("household_request", "title"): "household_request",
        ("request_issue", "anime"): "anime_request_issue",
        ("request_issue", "movie"): "movie_request_issue",
        ("request_issue", "tv"): "tv_request_issue",
    }.get(tuple(parts[:2]))
    if source is None or (source == "household_request" and not households_enabled()):
        return False
    prompt_enabled = get_completion_prompt_preference(db, user_id=user_id)
    if not prompt_enabled and source.endswith("_media"):
        return False
    params.update(cap=1, unread_only=False, include_dismissed=True, target_id=notification_id)
    row = db.execute(_window_sql(source, prompt_enabled=prompt_enabled), params).fetchone()
    if row is None:
        return False
    identities = [notification_id]
    if source == "anime_media":
        identities.append(notification_id.split(":asset:", 1)[0])
        if row["rating"] is None:
            monitor_id = int(row["href"].split("/")[-2])
            entry = db.execute(
                "SELECT id,completed_at FROM watch_entries WHERE user_id=? AND monitor_id=? AND status='completed'",
                (user_id, monitor_id),
            ).fetchone()
            if entry:
                identities.append(f"completed_unrated:anime:{entry['id']}:{entry['completed_at']}")
    elif source == "movie_media" and row["rating"] is None:
        identities.append(
            "completed_unrated:movie:" + notification_id.removeprefix("removal_reminder:movie:")
        )
    elif source == "tv_media" and row["rating"] is None:
        identities.append(
            "completed_unrated:tv:" + notification_id.removeprefix("removal_reminder:tv:")
        )
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _tx(db):
        db.executemany(
            """INSERT INTO notification_state(user_id,notification_id,read_at,dismissed_at)
               VALUES(?,?,?,?) ON CONFLICT(user_id,notification_id) DO UPDATE SET
               read_at=COALESCE(notification_state.read_at,excluded.read_at),
               dismissed_at=COALESCE(notification_state.dismissed_at,excluded.dismissed_at)""",
            [
                (user_id, identity, now, now if action == "dismiss" else None)
                for identity in identities
            ],
        )
    return True


def dismiss_title_notifications(
    db: sqlite3.Connection, *, user_id: int, media_type: str, item_id: str
) -> None:
    """Dismiss active removal-review notifications for one reviewed title."""
    source_map = {"anime": "anime_media", "movie": "movie_media", "tv": "tv_media"}
    source = source_map.get(media_type)
    if source is None:
        return
    prefix = f"removal_reminder:{media_type}:{item_id}:"
    params = {
        **_params(user_id),
        "cap": _COUNT_CAP,
        "unread_only": False,
        "include_dismissed": False,
        "target_id": None,
    }
    rows = db.execute(_window_sql(source, prompt_enabled=True), params).fetchall()
    for row in rows:
        if str(row["id"]).startswith(prefix):
            set_notification_state(
                db, user_id=user_id, notification_id=str(row["id"]), action="dismiss"
            )
