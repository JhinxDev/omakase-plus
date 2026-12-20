"""Allowlisted Apple TV playback diagnostic payload sanitization and formatting."""

from __future__ import annotations

import math
import re

_PLAYBACK_DIAGNOSTIC_SCHEMA = "playback_diagnostic_v1"
_PLAYBACK_DIAGNOSTIC_MAX_TEXT = 64
_PLAYBACK_DIAGNOSTIC_MAX_RANGES = 8
_PLAYBACK_DIAGNOSTIC_MAX_EVENTS = 4
_PLAYBACK_DIAGNOSTIC_MAX_SECONDS = 360_000.0
_PLAYBACK_DIAGNOSTIC_MAX_RATE = 512.0
_PLAYBACK_DIAGNOSTIC_ENGINES = frozenset({"avplayer", "vlc", "none"})
_PLAYBACK_DIAGNOSTIC_TRIGGERS = frozenset({"error", "state", "heartbeat"})
_PLAYBACK_DIAGNOSTIC_ITEM_STATUSES = frozenset({"unknown", "ready", "failed", "other"})
_PLAYBACK_DIAGNOSTIC_TRANSPORTS = frozenset(
    {
        "idle",
        "opening",
        "ready",
        "buffering",
        "waiting",
        "playing",
        "paused",
        "ended",
        "failed",
        "other",
    }
)
_PLAYBACK_DIAGNOSTIC_MEDIA_ID = re.compile(r"[0-9a-f]{32}")
_PLAYBACK_DIAGNOSTIC_URL = re.compile(
    r"(?i)(?:[a-z][a-z0-9+.-]*://)|(?:@)|(?:(?:[a-z0-9-]+\.)+[a-z]{2,})"
)


def _diagnostic_text(value):
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > _PLAYBACK_DIAGNOSTIC_MAX_TEXT:
        return None
    if _PLAYBACK_DIAGNOSTIC_URL.search(text):
        return None
    if any(ord(character) < 32 for character in text):
        return None
    return text


def _diagnostic_number(value, *, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or not low <= number <= high:
        return None
    return number


def _diagnostic_range(value):
    if not isinstance(value, dict):
        return None
    start = _diagnostic_number(value.get("start"), low=0, high=_PLAYBACK_DIAGNOSTIC_MAX_SECONDS)
    duration = _diagnostic_number(
        value.get("duration"), low=0, high=_PLAYBACK_DIAGNOSTIC_MAX_SECONDS
    )
    if start is None or duration is None or duration <= 0:
        return None
    return {"start": start, "duration": duration}


def _diagnostic_event(value):
    if not isinstance(value, dict):
        return None
    event = {}
    for key, low, high in (
        ("status_code", -100_000, 100_000),
        ("bytes_transferred", 0, 10**15),
        ("media_requests", 0, 10_000),
    ):
        raw = value.get(key)
        if raw is None:
            continue
        number = _diagnostic_number(raw, low=low, high=high)
        if number is None or not number.is_integer():
            continue
        event[key] = int(number)
    return event or None


def playback_diagnostic_fields(payload):
    """Return allowlisted diagnostic fields, or None when the shape is wrong."""
    if not isinstance(payload, dict):
        return None
    if payload.get("schema") != _PLAYBACK_DIAGNOSTIC_SCHEMA:
        return None
    engine = payload.get("engine")
    trigger = payload.get("trigger")
    if not isinstance(engine, str) or engine not in _PLAYBACK_DIAGNOSTIC_ENGINES:
        return None
    if not isinstance(trigger, str) or trigger not in _PLAYBACK_DIAGNOSTIC_TRIGGERS:
        return None
    fields = {"schema": _PLAYBACK_DIAGNOSTIC_SCHEMA, "engine": engine, "trigger": trigger}
    media_id = payload.get("media_id")
    if isinstance(media_id, str) and _PLAYBACK_DIAGNOSTIC_MEDIA_ID.fullmatch(media_id):
        fields["media_id"] = media_id
    item_status = payload.get("item_status")
    if isinstance(item_status, str) and item_status in _PLAYBACK_DIAGNOSTIC_ITEM_STATUSES:
        fields["item_status"] = item_status
    item_error = payload.get("item_error")
    if isinstance(item_error, dict):
        domain = _diagnostic_text(item_error.get("domain"))
        code = _diagnostic_number(item_error.get("code"), low=-100_000, high=100_000)
        if domain is not None and code is not None and code.is_integer():
            fields["item_error"] = {"domain": domain, "code": int(code)}
    transport = payload.get("time_control")
    if isinstance(transport, str) and transport in _PLAYBACK_DIAGNOSTIC_TRANSPORTS:
        fields["time_control"] = transport
    waiting_reason = _diagnostic_text(payload.get("waiting_reason"))
    if waiting_reason is not None:
        fields["waiting_reason"] = waiting_reason
    current_time = _diagnostic_number(
        payload.get("current_time"), low=0, high=_PLAYBACK_DIAGNOSTIC_MAX_SECONDS
    )
    if current_time is not None:
        fields["current_time"] = current_time
    rate = _diagnostic_number(
        payload.get("rate"), low=-_PLAYBACK_DIAGNOSTIC_MAX_RATE, high=_PLAYBACK_DIAGNOSTIC_MAX_RATE
    )
    if rate is not None:
        fields["rate"] = rate
    for key in ("loaded_ranges", "seekable_ranges"):
        values = payload.get(key)
        if not isinstance(values, list):
            continue
        ranges = [item for value in values if (item := _diagnostic_range(value)) is not None]
        if ranges:
            fields[key] = ranges[:_PLAYBACK_DIAGNOSTIC_MAX_RANGES]
    values = payload.get("events")
    if isinstance(values, list):
        events = [item for value in values if (item := _diagnostic_event(value)) is not None]
        if events:
            fields["events"] = events[:_PLAYBACK_DIAGNOSTIC_MAX_EVENTS]
    return fields


def _format_playback_diagnostic(fields):
    parts = [
        f"schema={fields['schema']}",
        f"engine={fields['engine']}",
        f"trigger={fields['trigger']}",
    ]
    for key in ("media_id", "item_status", "time_control", "waiting_reason"):
        if key in fields:
            parts.append(f"{key}={fields[key]}")
    error = fields.get("item_error")
    if error is not None:
        parts.append(f"item_error={error['domain']}/{error['code']}")
    for key in ("current_time", "rate"):
        if key in fields:
            parts.append(f"{key}={fields[key]:.3f}")
    for key in ("loaded_ranges", "seekable_ranges"):
        if key in fields:
            spans = ",".join(f"{item['start']:.2f}+{item['duration']:.2f}" for item in fields[key])
            parts.append(f"{key}={spans}")
    if "events" in fields:
        facts = ",".join(
            "/".join(
                str(event[event_key])
                for event_key in ("status_code", "bytes_transferred", "media_requests")
                if event_key in event
            )
            for event in fields["events"]
        )
        parts.append(f"events={facts}")
    return " ".join(parts)
