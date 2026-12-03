"""Live download and NAS storage transfer telemetry for the Requests surface."""

from __future__ import annotations

import asyncio
import json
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


def _qb_state_label(state: str) -> tuple[str, str]:
    clean = (state or "").lower()
    if clean in {"downloading", "forceddl"}:
        return "Downloading", "progress"
    if clean in {"metadl", "allocating", "checkingdl", "checkingresumedata"}:
        return "Preparing", "searching"
    if clean in {"queueddl"}:
        return "Queued", "muted"
    if clean in {"stalleddl"}:
        return "Stalled", "attention"
    if clean in {"moving"}:
        return "Moving to NAS", "progress"
    if clean in {"error", "missingfiles"}:
        return "Error", "attention"
    return clean.replace("dl", "").title() or "Active", "ready"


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
        torrents = []
    if not isinstance(torrents, list):
        torrents = []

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
        label, tone = _qb_state_label(state)
        items.append(
            {
                "id": f"qb:{str(row.get('hash') or '')[:16]}",
                "source": "qbittorrent",
                "source_label": "qBittorrent",
                "title": str(row.get("name") or "Torrent download"),
                "state": label,
                "state_tone": tone,
                "percent": round(min(100.0, progress * 100.0), 1),
                "downloaded_label": local_library.format_bytes(completed),
                "total_label": local_library.format_bytes(total_size),
                "speed_bps": dlspeed,
                "speed_label": format_speed(dlspeed),
                "upspeed_label": format_speed(upspeed),
                "eta_label": format_eta(row.get("eta")),
                "meta": str(row.get("category") or "").strip() or "Torrent",
            }
        )
    items.sort(key=lambda item: (-item["speed_bps"], -item["percent"], item["title"]))
    dl_bps = int(transfer_info.get("dl_info_speed") or sum(i["speed_bps"] for i in items))
    ul_bps = int(transfer_info.get("up_info_speed") or 0)
    return {"ok": True, "items": items[:25], "download_bps": dl_bps, "upload_bps": ul_bps}


def _arr_title(kind: str, row: dict[str, Any]) -> str:
    if kind == "sonarr":
        series = row.get("series") if isinstance(row.get("series"), dict) else {}
        ep = row.get("episode") if isinstance(row.get("episode"), dict) else {}
        series_title = str(series.get("title") or "").strip()
        if (
            series_title
            and ep.get("seasonNumber") is not None
            and ep.get("episodeNumber") is not None
        ):
            return f"{series_title} · S{int(ep['seasonNumber']):02d}E{int(ep['episodeNumber']):02d}"
    return str(row.get("title") or f"{kind.title()} queue item")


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
            client.queue(page_size=25, include_details=(kind == "sonarr")), timeout=2.5
        )
    except (ArrError, httpx.HTTPError, OSError, TimeoutError, ValueError):
        return {"ok": False, "items": []}

    items: list[dict[str, Any]] = []
    for row in records:
        size = max(0, int(float(row.get("size") or 0)))
        sizeleft = max(0, int(float(row.get("sizeleft") or 0)))
        done = max(0, size - sizeleft)
        pct = round(min(100.0, (done / size) * 100.0), 1) if size > 0 else 0.0
        status = str(row.get("trackedDownloadState") or row.get("status") or "downloading")
        tone = (
            "attention" if "warning" in status.lower() or "error" in status.lower() else "progress"
        )
        quality_obj = row.get("quality") if isinstance(row.get("quality"), dict) else {}
        quality_name = str(
            (quality_obj.get("quality") or {}).get("name") or ""
            if isinstance(quality_obj.get("quality"), dict)
            else ""
        )
        items.append(
            {
                "id": f"{kind}:{row.get('id') or len(items)}",
                "source": kind,
                "source_label": "Radarr" if kind == "radarr" else "Sonarr",
                "title": _arr_title(kind, row),
                "state": status.replace("_", " ").title(),
                "state_tone": tone,
                "percent": pct,
                "downloaded_label": local_library.format_bytes(done),
                "total_label": local_library.format_bytes(size),
                "speed_bps": 0,
                "speed_label": "",
                "upspeed_label": "",
                "eta_label": str(row.get("timeleft") or "").strip(),
                "meta": quality_name or str(row.get("downloadClient") or kind.title()),
            }
        )
    return {"ok": True, "items": items}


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
    items = [*qb_items, *arr_items]

    download_bps = int(qb_res.get("download_bps") or 0)
    upload_bps = int(qb_res.get("upload_bps") or 0)
    migration_bps = int(migration.get("speed_bps") or 0) if migration.get("active") else 0
    active_count = len(items) + (1 if migration.get("active") else 0)

    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "storage": storage,
        "summary": {
            "active_count": active_count,
            "download_bps": download_bps,
            "download_label": format_speed(download_bps),
            "upload_bps": upload_bps,
            "upload_label": format_speed(upload_bps),
            "migration_bps": migration_bps,
            "migration_label": format_speed(migration_bps),
        },
        "migration": migration,
        "items": items,
        "services": {
            "qbittorrent": {
                "configured": bool(qb_target),
                "ok": bool(qb_res.get("ok")),
                "active": len(qb_items),
            },
            "radarr": {
                "configured": bool(radarr_target),
                "ok": bool(radarr_res.get("ok")),
                "active": len(radarr_res.get("items") or []),
            },
            "sonarr": {
                "configured": bool(sonarr_target),
                "ok": bool(sonarr_res.get("ok")),
                "active": len(sonarr_res.get("items") or []),
            },
        },
    }
