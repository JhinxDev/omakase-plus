"""Shared lightweight helpers used across Omakase+ backend modules."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

NO_STORE_HEADERS = {"Cache-Control": "no-store"}


def utc_now_iso() -> str:
    """Return current UTC timestamp in canonical ``YYYY-MM-DDTHH:MM:SSZ`` format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_hex(value: str | bytes) -> str:
    """Return lowercase SHA-256 hex digest for text or bytes."""
    data = value if isinstance(value, bytes) else value.encode("utf-8")
    return hashlib.sha256(data).hexdigest()
