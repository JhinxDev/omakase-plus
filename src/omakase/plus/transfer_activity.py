"""Live download and NAS storage transfer telemetry for the Requests surface."""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from omakase.plus import connections, local_library, package_receipts
from omakase.plus.outbound import OutboundError, pin_destination
from omakase.plus.radarr_sonarr import ArrError, RadarrClient, SonarrClient

_MIGRATION_SAMPLE: dict[str, tuple[float, int, float]] = {}

_ACTIVE_QB_STATES = frozenset(
    {
        "downloading",
        "forceddl",
        "metadl",
        "stalleddl",
        "checkingdl",
        "allocating",
        "queueddl",
        "moving",
        "checkingresumedata",
    }
)


def format_speed(bps: int | float | None) -> str:
    """Format bytes-per-second into a compact human-readable rate string."""
    val = max(0.0, float(bps or 0.0))
    if val < 1024.0:
        return f"{int(round(val))} B/s"
    if val < 1024.0 * 1024.0:
        return f"{val / 1024.0:.0f} KB/s"
    if val < 1024.0 * 1024.0 * 1024.0:
        return f"{val / (1024.0 * 1024.0):.1f} MB/s"
    return f"{val / (1024.0 * 1024.0 * 1024.0):.2f} GB/s"


def format_eta(seconds: int | float | None) -> str:
    """Format remaining seconds cleanly for display."""
    if seconds is None:
        return ""
    try:
        secs = int(seconds)
    except (TypeError, ValueError):
        return ""
    if secs < 0 or secs >= 8_640_000:
        return ""
    if secs < 60:
        return f"{secs}s"
    mins, sec = divmod(secs, 60)
    if mins < 60:
        return f"{mins}m {sec:02d}s"
    hours, rem_min = divmod(mins, 60)
    if hours < 48:
        return f"{hours}h {rem_min:02d}m"
    days, rem_hr = divmod(hours, 24)
    return f"{days}d {rem_hr}h"


def _parse_iso_seconds(value: str | None) -> float | None:
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.timestamp()


def _read_migration_progress(receipts_root: Path | None = None) -> dict[str, Any]:
    root = receipts_root if receipts_root is not None else package_receipts.receipts_root()
    if root is None:
        return {"present": False, "active": False}
    progress_path = root / "migration-progress.json"
    try:
        raw = json.loads(progress_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"present": False, "active": False}
    if not isinstance(raw, dict):
        return {"present": False, "active": False}

    status = str(raw.get("status") or "idle")
    active = status == "running"
    raw_completed = raw.get("completed_bytes")
    if raw_completed is None:
        raw_completed = raw.get("transferred_bytes")
    transferred = max(0, int(raw_completed or 0))
    total = max(0, int(raw.get("total_bytes") or 0))
    percent = round(min(100.0, (transferred / total) * 100.0), 1) if total > 0 else 0.0

    key = str(progress_path)
    now_mono = time.monotonic()
    speed_bps = 0.0
    if active and transferred > 0:
        prev = _MIGRATION_SAMPLE.get(key)
        if prev is not None:
            prev_t, prev_b, prev_ema = prev
            dt = now_mono - prev_t
            db_bytes = transferred - prev_b
            if dt >= 0.5 and db_bytes > 0:
                inst = db_bytes / dt
                speed_bps = (0.65 * inst + 0.35 * prev_ema) if prev_ema > 0 else inst
                _MIGRATION_SAMPLE[key] = (now_mono, transferred, speed_bps)
            elif dt < 60.0 and prev_ema > 0:
                speed_bps = prev_ema
        if speed_bps <= 0.0:
            started_ts = _parse_iso_seconds(raw.get("started_at"))
            if started_ts is not None:
                elapsed = max(1.0, datetime.now(UTC).timestamp() - started_ts)
                speed_bps = transferred / elapsed
            _MIGRATION_SAMPLE[key] = (now_mono, transferred, speed_bps)
    else:
        _MIGRATION_SAMPLE.pop(key, None)

    eta_seconds: int | None = None
    if active and speed_bps > 1024 and total > transferred:
        eta_seconds = int((total - transferred) / speed_bps)

    return {
        "present": True,
        "active": active,
        "status": status,
        "completed_titles": int(raw.get("completed_titles_count") or 0),
        "total_titles": int(raw.get("total_titles_count") or 0),
        "completed_files": int(raw.get("completed_files") or 0),
        "total_files": int(raw.get("total_files") or 0),
        "transferred_bytes": transferred,
        "total_bytes": total,
        "transferred_label": local_library.format_bytes(transferred),
        "total_label": local_library.format_bytes(total),
        "percent": percent,
        "speed_bps": int(round(speed_bps)),
        "speed_label": format_speed(speed_bps) if active else "0 B/s",
        "eta_label": format_eta(eta_seconds),
        "current_title": str(raw.get("current_title") or ""),
        "current_file": str(raw.get("current_file") or ""),
        "failed_count": int(raw.get("failed_count") or 0),
        "updated_at": str(raw.get("updated_at") or ""),
    }


def _seeder_health_and_reason(
    state: str,
    *,
    seeders_total: int,
    availability: float | None,
    dlspeed: int,
) -> tuple[str, str]:
    clean = (state or "").lower()
    if dlspeed > 0:
        seeder_health = "healthy"
    elif seeders_total == 0:
        seeder_health = "dead"
    elif seeders_total <= 2:
        seeder_health = "low"
    else:
        seeder_health = "healthy"

    if clean == "metadl" and seeders_total == 0:
        return seeder_health, "Fetching metadata · 0 seeders"
    if clean == "stalleddl" and seeders_total == 0:
        if availability is not None and 0.0 < availability < 0.999:
            return (
                seeder_health,
                f"No seeders in swarm · max {round(availability * 100)}% available",
            )
        return seeder_health, "No seeders in swarm (dead torrent)"
    if clean == "stalleddl" and seeders_total > 0:
        return seeder_health, "Stalled · waiting for seeders to connect"
    if clean in {"error", "missingfiles"}:
        return seeder_health, "Download client error"
    return seeder_health, ""


def _arr_state_label(row: dict[str, Any], problem_reason: str) -> tuple[str, str, str]:
    tracked_state = str(row.get("trackedDownloadState") or "").strip()
    tracked_status = str(row.get("trackedDownloadStatus") or "").strip().lower()
    raw_status = str(row.get("status") or "").strip()
    low = (tracked_state or raw_status or "downloading").lower()
    has_issue = (
        tracked_status in {"warning", "error"}
        or raw_status.lower() in {"warning", "failed"}
        or bool(problem_reason)
    )
    danger_tone = (
        "danger" if tracked_status == "error" or ".exe" in problem_reason.lower() else "attention"
    )
    if low == "importpending":
        if has_issue:
            return "Import blocked", danger_tone, "stalled"
        return "Import pending", "progress", "downloading"
    if low == "importblocked":
        return "Import blocked", "danger", "stalled"
    if low == "importing":
        return "Importing", "progress", "downloading"
    if low == "imported":
        return "Imported", "ready", "downloading"
    if low == "failedpending":
        return "Import failed", "danger", "stalled"
    if low == "downloadclientunavailable":
        return "Client unavailable", "attention", "stalled"
    if low == "downloading":
        if has_issue:
            return "Downloading", danger_tone, "stalled"
        return "Downloading", "progress", "downloading"
    spaced = (
        re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", tracked_state or raw_status or "Downloading")
        .replace("_", " ")
        .replace("-", " ")
    )
    label = " ".join(spaced.split()).lower().capitalize() or "Active"
    state_code = (
        "queued"
        if "queued" in low or "delay" in low
        else ("stalled" if has_issue or "fail" in low or "block" in low else "downloading")
    )
    tone = (
        danger_tone
        if state_code == "stalled"
        else ("muted" if state_code == "queued" else "progress")
    )
    return label, tone, state_code


def _arr_problem_reason(row: dict[str, Any]) -> str:
    err = str(row.get("errorMessage") or "").strip()
    if err:
        return err[:200]
    messages = row.get("statusMessages")
    if isinstance(messages, list):
        for entry in messages:
            if isinstance(entry, dict):
                parts = [str(m).strip() for m in (entry.get("messages") or ()) if str(m).strip()]
                if parts:
                    return "; ".join(parts)[:200]
    return ""


# What Radarr and Sonarr answer when the library already holds the file of a finished download.
_ARR_ALREADY_THERE = re.compile(
    r"(?:episode|movie) file already imported at\b"
    r"|not an? .*?upgrade for existing (?:episode|movie) file",
    re.IGNORECASE,
)


def _arr_finished(row: dict[str, Any]) -> bool:
    """True when a queue row is only waiting to be cleared: its file is in the library.

    Radarr and Sonarr keep listing a download while it seeds, some as "import blocked"
    because they imported it before. Nothing is on its way there, and nothing is stuck.
    """
    state = str(row.get("trackedDownloadState") or "").strip().lower()
    if state == "imported":
        return True
    if state not in {"importpending", "importblocked"} or row.get("errorMessage"):
        return False
    entries = row.get("statusMessages")
    messages = [
        str(message).strip()
        for entry in (entries if isinstance(entries, list) else ())
        if isinstance(entry, dict)
        for message in (entry.get("messages") or ())
        if str(message).strip()
    ]
    return bool(messages) and all(_ARR_ALREADY_THERE.match(message) for message in messages)


def _qb_state_label(state: str) -> tuple[str, str, str]:
    clean = (state or "").lower()
    if clean in {"downloading", "forceddl"}:
        return "Downloading", "progress", "downloading"
    if clean in {"metadl", "allocating", "checkingdl", "checkingresumedata"}:
        return "Preparing", "searching", "downloading"
    if clean in {"queueddl"}:
        return "Queued", "muted", "queued"
    if clean in {"stalleddl"}:
        return "Stalled", "attention", "stalled"
    if clean in {"moving"}:
        return "Moving to NAS", "progress", "downloading"
    if clean in {"error", "missingfiles"}:
        return "Error", "attention", "stalled"
    return clean.replace("dl", "").title() or "Active", "ready", "downloading"


_TITLE_NORM_RE = re.compile(r"[^a-z0-9]+")


def normalize_transfer_title(value: str) -> str:
    """Normalize a media title for cross-matching live downloads to request cards."""
    return _TITLE_NORM_RE.sub(" ", (value or "").casefold()).strip()


async def _fetch_qbittorrent(
    target: dict[str, str], *, transport: httpx.AsyncBaseTransport | None = None
) -> dict[str, Any]:
    base_url = target["url"].rstrip("/")
    try:
        dest = await pin_destination(base_url, transport=transport)
    except OutboundError:
        return {"ok": False, "items": [], "download_bps": 0, "upload_bps": 0}
    headers = {
        "Host": dest.host_header,
        "Referer": base_url + "/",
        "Origin": base_url,
    }
    ext = {"sni_hostname": dest.sni_hostname} if dest.sni_hostname else None
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(2.5, connect=1.5),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        ) as client:
            login_resp = await client.post(
                dest.base_url + "/api/v2/auth/login",
                data={"username": target["username"], "password": target["password"]},
                headers=headers,
                extensions=ext,
            )
            if login_resp.status_code not in {200, 204} or (
                login_resp.status_code == 200 and login_resp.text.strip() not in {"Ok.", ""}
            ):
                return {"ok": False, "items": [], "download_bps": 0, "upload_bps": 0}
            torrents_resp, transfer_resp = await asyncio.gather(
                client.get(
                    dest.base_url + "/api/v2/torrents/info", headers=headers, extensions=ext
                ),
                client.get(
                    dest.base_url + "/api/v2/transfer/info", headers=headers, extensions=ext
                ),
            )
    except (httpx.HTTPError, OSError, TimeoutError):
        return {"ok": False, "items": [], "download_bps": 0, "upload_bps": 0}

    if torrents_resp.status_code != 200:
        return {"ok": False, "items": [], "download_bps": 0, "upload_bps": 0}
    try:
        torrents = torrents_resp.json()
    except ValueError:
        torrents = None
    if not isinstance(torrents, list):
        # A sign-in or error page is not an empty queue.
        return {"ok": False, "items": [], "download_bps": 0, "upload_bps": 0}

    transfer_info: dict[str, Any] = {}
    if transfer_resp.status_code == 200:
        try:
            raw_t = transfer_resp.json()
            if isinstance(raw_t, dict):
                transfer_info = raw_t
        except ValueError:
            transfer_info = {}

    items: list[dict[str, Any]] = []
    for row in torrents:
        if not isinstance(row, dict):
            continue
        state = str(row.get("state") or "")
        progress = float(row.get("progress") or 0.0)
        dlspeed = max(0, int(row.get("dlspeed") or 0))
        upspeed = max(0, int(row.get("upspeed") or 0))
        is_active = state.lower() in _ACTIVE_QB_STATES or dlspeed > 0 or progress < 0.9999
        if not is_active:
            continue
        total_size = max(0, int(row.get("total_size") or row.get("size") or 0))
        completed = max(0, int(row.get("completed") or 0))
        torrent_hash = str(row.get("hash") or "").strip().upper()
        label, tone, state_code = _qb_state_label(state)
        num_seeds = max(0, int(row.get("num_seeds") or 0))
        num_complete = max(0, int(row.get("num_complete") or 0))
        num_leechs = max(0, int(row.get("num_leechs") or 0))
        num_incomplete = max(0, int(row.get("num_incomplete") or 0))
        avail_raw = row.get("availability")
        try:
            avail_val = float(avail_raw) if avail_raw is not None else -1.0
        except (TypeError, ValueError):
            avail_val = -1.0
        availability = round(avail_val, 3) if avail_val >= 0.0 else None
        seeders_total = max(num_seeds, num_complete)
        leechers_total = max(num_leechs, num_incomplete)
        seeder_health, problem_reason = _seeder_health_and_reason(
            state,
            seeders_total=seeders_total,
            availability=availability,
            dlspeed=dlspeed,
        )
        added_on = row.get("added_on")
        if (
            state.lower() == "metadl"
            and dlspeed == 0
            and num_seeds == 0
            and isinstance(added_on, (int, float))
            and added_on > 0
            and (time.time() - float(added_on)) > 300
        ):
            state_code = "stalled"
            tone = "attention"
            if not problem_reason or problem_reason == "Fetching metadata · 0 seeders":
                problem_reason = "Stuck fetching metadata · 0 connected seeders"
        if state.lower() in {"stalleddl", "error", "missingfiles"} and seeders_total == 0:
            tone = "danger"
        items.append(
            {
                "id": f"qb:{torrent_hash[:16] or len(items)}",
                "hash": torrent_hash,
                "source": "qbittorrent",
                "source_label": "qBittorrent",
                "title": str(row.get("name") or "Torrent download"),
                "title_key": "",
                "state": label,
                "state_tone": tone,
                "state_code": state_code,
                "percent": round(min(100.0, progress * 100.0), 1),
                "downloaded_label": local_library.format_bytes(completed),
                "total_label": local_library.format_bytes(total_size),
                "speed_bps": dlspeed,
                "speed_label": format_speed(dlspeed) if dlspeed > 0 else "0 B/s",
                "upspeed_bps": upspeed,
                "upspeed_label": format_speed(upspeed),
                "eta_label": format_eta(row.get("eta")),
                "meta": str(row.get("category") or "").strip() or "Torrent",
                "seeders_connected": num_seeds,
                "seeders_total": seeders_total,
                "leechers_connected": num_leechs,
                "leechers_total": leechers_total,
                "availability": availability,
                "seeder_health": seeder_health,
                "problem_reason": problem_reason,
            }
        )
    items.sort(key=lambda item: (-item["speed_bps"], -item["percent"], item["title"]))
    dl_bps = int(transfer_info.get("dl_info_speed") or sum(i["speed_bps"] for i in items))
    ul_bps = int(transfer_info.get("up_info_speed") or 0)
    return {"ok": True, "items": items, "download_bps": dl_bps, "upload_bps": ul_bps}


def _arr_title(kind: str, row: dict[str, Any]) -> tuple[str, str]:
    if kind == "sonarr":
        series = row.get("series") if isinstance(row.get("series"), dict) else {}
        ep = row.get("episode") if isinstance(row.get("episode"), dict) else {}
        series_title = str(series.get("title") or "").strip()
        if (
            series_title
            and ep.get("seasonNumber") is not None
            and ep.get("episodeNumber") is not None
        ):
            return (
                f"{series_title} · S{int(ep['seasonNumber']):02d}E{int(ep['episodeNumber']):02d}",
                normalize_transfer_title(series_title),
            )
    movie = row.get("movie") if isinstance(row.get("movie"), dict) else {}
    movie_title = str(movie.get("title") or "").strip()
    raw_title = str(row.get("title") or f"{kind.title()} queue item")
    return raw_title, normalize_transfer_title(movie_title or raw_title)


async def _fetch_arr(
    kind: str, target: dict[str, str], *, transport: httpx.AsyncBaseTransport | None = None
) -> dict[str, Any]:
    client = (
        RadarrClient(target["url"], target["api_key"], transport=transport)
        if kind == "radarr"
        else SonarrClient(target["url"], target["api_key"], transport=transport)
    )
    try:
        records = await asyncio.wait_for(
            client.queue(page_size=100, include_details=(kind == "sonarr")), timeout=2.5
        )
    except (ArrError, httpx.HTTPError, OSError, TimeoutError, ValueError):
        return {"ok": False, "items": []}

    items: list[dict[str, Any]] = []
    for row in records:
        if _arr_finished(row):
            continue
        size = max(0, int(float(row.get("size") or 0)))
        sizeleft = max(0, int(float(row.get("sizeleft") or 0)))
        done = max(0, size - sizeleft)
        pct = round(min(100.0, (done / size) * 100.0), 1) if size > 0 else 0.0
        problem_reason = _arr_problem_reason(row)
        state_label, tone, state_code = _arr_state_label(row, problem_reason)
        quality_obj = row.get("quality") if isinstance(row.get("quality"), dict) else {}
        quality_name = str(
            (quality_obj.get("quality") or {}).get("name") or ""
            if isinstance(quality_obj.get("quality"), dict)
            else ""
        )
        display_title, title_key = _arr_title(kind, row)
        download_id = str(row.get("downloadId") or "").strip().upper()
        items.append(
            {
                "id": f"{kind}:{row.get('id') or len(items)}",
                "hash": download_id,
                "source": kind,
                "source_label": "Radarr" if kind == "radarr" else "Sonarr",
                "title": display_title,
                "title_key": title_key,
                "state": state_label,
                "state_tone": tone,
                "state_code": state_code,
                "percent": pct,
                "downloaded_label": local_library.format_bytes(done),
                "total_label": local_library.format_bytes(size),
                "speed_bps": 0,
                "speed_label": "",
                "upspeed_bps": 0,
                "upspeed_label": "",
                "eta_label": str(row.get("timeleft") or "").strip(),
                "meta": quality_name or str(row.get("downloadClient") or kind.title()),
                "seeders_connected": None,
                "seeders_total": None,
                "leechers_connected": None,
                "leechers_total": None,
                "availability": None,
                "seeder_health": None,
                "problem_reason": problem_reason,
            }
        )
    return {"ok": True, "items": items}


def _merge_transfers(
    qb_items: list[dict[str, Any]],
    arr_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    qb_by_hash = {item["hash"]: item for item in qb_items if item.get("hash")}
    merged_hashes: set[str] = set()
    combined: list[dict[str, Any]] = []

    for qb in qb_items:
        arr_matches = [a for a in arr_items if a.get("hash") and a["hash"] == qb.get("hash")]
        if arr_matches:
            merged_hashes.add(qb["hash"])
            primary = arr_matches[0]
            label = (
                primary["title"]
                if len(arr_matches) == 1
                else f"{primary['title']} (+{len(arr_matches) - 1} more)"
            )
            qual = primary.get("meta") or qb.get("meta")
            combined.append(
                {
                    **qb,
                    "title": label,
                    "title_key": primary.get("title_key") or qb.get("title_key") or "",
                    "meta": f"{primary['source_label']} · {qual}"
                    if qual
                    else primary["source_label"],
                    "problem_reason": qb.get("problem_reason")
                    or primary.get("problem_reason")
                    or "",
                }
            )
        else:
            combined.append(qb)

    for arr in arr_items:
        h = arr.get("hash") or ""
        if h and h in qb_by_hash and h in merged_hashes:
            continue
        combined.append(arr)

    rank_map = {"downloading": 0, "stalled": 1, "queued": 2}
    combined.sort(
        key=lambda item: (
            0 if int(item.get("speed_bps") or 0) > 0 else 1,
            rank_map.get(str(item.get("state_code") or "downloading"), 2),
            -int(item.get("speed_bps") or 0),
        )
    )
    return combined[:50]


def _cannot_reach(names: list[str]) -> str:
    if not names:
        return ""
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    return f"Can't reach {listed} right now."


async def collect_live_transfers(
    db,
    user_id: int,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    receipts_root: Path | None = None,
) -> dict[str, Any]:
    """Gather current qBittorrent, Radarr/Sonarr queue, and NAS migration transfer stats."""
    targets = connections.local_transfer_targets(db, user_id)
    storage = local_library.library_storage_summary()
    migration = _read_migration_progress(receipts_root=receipts_root)

    qb_target = targets.get("qbittorrent")
    radarr_target = targets.get("radarr")
    sonarr_target = targets.get("sonarr")
    qb_coro = _fetch_qbittorrent(qb_target, transport=transport) if qb_target else None
    radarr_coro = (
        _fetch_arr("radarr", radarr_target, transport=transport) if radarr_target else None
    )
    sonarr_coro = (
        _fetch_arr("sonarr", sonarr_target, transport=transport) if sonarr_target else None
    )

    async def _noop(default):
        return default

    qb_res, radarr_res, sonarr_res = await asyncio.gather(
        qb_coro or _noop({"ok": False, "items": [], "download_bps": 0, "upload_bps": 0}),
        radarr_coro or _noop({"ok": False, "items": []}),
        sonarr_coro or _noop({"ok": False, "items": []}),
    )

    qb_items = qb_res.get("items") or []
    arr_items = (radarr_res.get("items") or []) + (sonarr_res.get("items") or [])
    items = _merge_transfers(qb_items, arr_items)

    by_title: dict[str, dict[str, Any]] = {}
    downloading_count = 0
    queued_count = 0
    stalled_count = 0
    zero_seeder_count = 0
    for item in items:
        code = item.get("state_code") or "downloading"
        if code == "queued":
            queued_count += 1
        elif code == "stalled":
            stalled_count += 1
        else:
            downloading_count += 1
        is_zero_seeder = item.get("seeder_health") == "dead" and code in {"stalled", "downloading"}
        if is_zero_seeder and item.get("seeders_total") == 0:
            zero_seeder_count += 1
        tkey = item.get("title_key") or normalize_transfer_title(item.get("title") or "")
        if tkey:
            bucket = by_title.setdefault(
                tkey,
                {
                    "count": 0,
                    "downloading": 0,
                    "queued": 0,
                    "stalled": 0,
                    "zero_seeder": 0,
                    "seeders_total": 0,
                    "leechers_total": 0,
                    "problem_reason": "",
                    "speed_bps": 0,
                    "speed_label": "0 B/s",
                },
            )
            bucket["count"] += 1
            if code == "queued":
                bucket["queued"] += 1
            elif code == "stalled":
                bucket["stalled"] += 1
            elif int(item.get("speed_bps") or 0) > 0 or code == "downloading":
                bucket["downloading"] += 1
            if is_zero_seeder:
                bucket["zero_seeder"] += 1
            if item.get("seeders_total") is not None:
                bucket["seeders_total"] += int(item.get("seeders_total") or 0)
            if item.get("leechers_total") is not None:
                bucket["leechers_total"] += int(item.get("leechers_total") or 0)
            if not bucket["problem_reason"] and item.get("problem_reason"):
                bucket["problem_reason"] = str(item["problem_reason"])
            bucket["speed_bps"] += int(item.get("speed_bps") or 0)
            bucket["speed_label"] = format_speed(bucket["speed_bps"])

    def configured(name: str, target: dict[str, str] | None) -> bool:
        return bool(target) or connections.unreadable(db, user_id, name)

    # An empty list means nothing is downloading only when every app answered.
    unreachable = [
        name
        for name, target, result in (
            ("qBittorrent", qb_target, qb_res),
            ("Radarr", radarr_target, radarr_res),
            ("Sonarr", sonarr_target, sonarr_res),
        )
        if target and not result.get("ok")
    ]

    download_bps = int(qb_res.get("download_bps") or 0)
    upload_bps = int(qb_res.get("upload_bps") or 0)
    migration_bps = int(migration.get("speed_bps") or 0) if migration.get("active") else 0
    active_count = len(items) + (1 if migration.get("active") else 0)

    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "storage": storage,
        "summary": {
            "active_count": active_count,
            "downloading_count": downloading_count,
            "queued_count": queued_count,
            "stalled_count": stalled_count,
            "zero_seeder_count": zero_seeder_count,
            "download_bps": download_bps,
            "download_label": format_speed(download_bps),
            "upload_bps": upload_bps,
            "upload_label": format_speed(upload_bps),
            "migration_bps": migration_bps,
            "migration_label": format_speed(migration_bps),
        },
        "migration": migration,
        "items": items,
        "by_title": by_title,
        "unreachable": unreachable,
        "unreachable_message": _cannot_reach(unreachable),
        "services": {
            "qbittorrent": {
                "configured": configured("qbittorrent", qb_target),
                "ok": bool(qb_res.get("ok")),
                "active": len(qb_items),
            },
            "radarr": {
                "configured": configured("radarr", radarr_target),
                "ok": bool(radarr_res.get("ok")),
                "active": len(radarr_res.get("items") or []),
            },
            "sonarr": {
                "configured": configured("sonarr", sonarr_target),
                "ok": bool(sonarr_res.get("ok")),
                "active": len(sonarr_res.get("items") or []),
            },
        },
    }
