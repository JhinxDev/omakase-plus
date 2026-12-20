"""WebVTT timestamp parsing, clipping, and atomic file normalisation for HLS windows."""

from __future__ import annotations

import re

_VTT_TIME = re.compile(r"(\d+(?::\d+)?:\d{2}\.\d{3})\s*-->\s*(\d+(?::\d+)?:\d{2}\.\d{3})")


def _vtt_seconds(text: str) -> float | None:
    parts = text.strip().split(":")
    try:
        seconds = float(parts[-1])
        minutes = int(parts[-2]) if len(parts) > 1 else 0
        hours = int(parts[-3]) if len(parts) > 2 else 0
    except (ValueError, IndexError):
        return None
    return hours * 3600 + minutes * 60 + seconds


def _vtt_stamp(seconds: float) -> str:
    millis = int(round(max(0.0, seconds) * 1000))
    return (
        f"{millis // 3_600_000:02d}:{millis // 60_000 % 60:02d}:"
        f"{millis // 1000 % 60:02d}.{millis % 1000:03d}"
    )


def _vtt_header(media_start: float) -> list[str]:
    # LOCAL zero is the rebased VTT clock. MPEGTS is the corresponding media
    # PTS in 90 kHz ticks, represented as a 33-bit timestamp.
    mpegts = round(media_start * 90_000) % (1 << 33)
    return ["WEBVTT", f"X-TIMESTAMP-MAP=LOCAL:00:00:00.000,MPEGTS:{mpegts}", ""]


def _clip_webvtt(path, start: float, end: float, *, media_start: float) -> None:
    """Clip source-clock cues to this window and map them to its media clock."""
    text = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    cues = _vtt_header(media_start)
    for block in text.split("\n\n"):
        lines = [line for line in block.split("\n") if line.strip()]
        if not lines or lines[0].startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue
        for index, line in enumerate(lines):
            match = _VTT_TIME.search(line)
            if match is None:
                continue
            low = _vtt_seconds(match[1])
            high = _vtt_seconds(match[2])
            if low is None or high is None or high <= low:
                break
            low, high = max(low, start), min(high, end)
            if high - low <= 0.001:
                break
            cues.append(f"{_vtt_stamp(low - start)} --> {_vtt_stamp(high - start)}")
            payload = "\n".join(lines[index + 1 :])
            if payload:
                cues.append(payload)
            cues.append("")
            break
    path.write_text("\n".join(cues) + "\n", encoding="utf-8")


def _write_atomic(path, data: bytes) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def _normalise_webvtt(path, media_start: float) -> None:
    """Add the media clock to FFmpeg's already local WebVTT timestamps."""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        text = ""
    if text.startswith("WEBVTT"):
        _, _, text = text.partition("\n")
    header = "\n".join(_vtt_header(media_start)) + "\n"
    body = text.strip()
    path.write_text(header + (body + "\n" if body else ""), encoding="utf-8")
