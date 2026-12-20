"""ISO-BMFF box scanning, decode-time patching, edit lists, and fragment timing."""

from __future__ import annotations

import struct


def _boxes(data: bytes, start: int, end: int):
    position = start
    while position + 8 <= end:
        size = struct.unpack(">I", data[position : position + 4])[0]
        kind = data[position + 4 : position + 8]
        if size == 1:
            if position + 16 > end:
                return
            size = struct.unpack(">Q", data[position + 8 : position + 16])[0]
            body = position + 16
        elif size == 0:
            size = end - position
            body = position + 8
        else:
            body = position + 8
        if size < 8 or position + size > end:
            return
        yield kind, position, body, size
        position += size


def _payload_end(data: bytes, body: int, size: int) -> int:
    """Where a box's payload really ends (excluding its 8-byte header)."""
    return min(len(data), body + max(0, size - 8))


def split_init(data: bytes) -> tuple[bytes, bytes]:
    """Return (initialisation segment, first media segment) from a fragment."""
    init = bytearray()
    position = 0
    for kind, start, _body, size in _boxes(data, 0, len(data)):
        if kind in {b"ftyp", b"moov", b"styp"}:
            init.extend(data[start : start + size])
            position = start + size
            continue
        break
    return bytes(init), data[position:]


def media_timescale(init: bytes) -> int | None:
    """The track timescale of an initialisation segment, or None."""
    for kind, _start, body, size in _boxes(init, 0, len(init)):
        if kind != b"moov":
            continue
        for kind2, _start2, body2, size2 in _boxes(init, body, _payload_end(init, body, size)):
            if kind2 != b"trak":
                continue
            for kind3, _start3, body3, size3 in _boxes(
                init, body2, _payload_end(init, body2, size2)
            ):
                if kind3 != b"mdia":
                    continue
                for kind4, _start4, body4, _size4 in _boxes(
                    init, body3, _payload_end(init, body3, size3)
                ):
                    if kind4 != b"mdhd":
                        continue
                    version = init[body4]
                    offset = body4 + 4 + (16 if version == 1 else 8)
                    try:
                        return struct.unpack(">I", init[offset : offset + 4])[0]
                    except struct.error:
                        return None
    return None


def patch_decode_time(data: bytes, base: int) -> bytes:
    """Set every ``tfdt`` decode time in a fragmented segment to ``base``."""
    if base < 0:
        raise ValueError("decode time")
    out = bytearray(data)
    patched = 0
    for kind, _start, body, size in _boxes(data, 0, len(data)):
        if kind != b"moof":
            continue
        for kind2, _start2, body2, size2 in _boxes(data, body, _payload_end(data, body, size)):
            if kind2 != b"traf":
                continue
            for kind3, _start3, body3, _size3 in _boxes(
                data, body2, _payload_end(data, body2, size2)
            ):
                if kind3 != b"tfdt":
                    continue
                if data[body3] == 1:
                    struct.pack_into(">Q", out, body3 + 4, base)
                else:
                    struct.pack_into(">I", out, body3 + 4, min(base, 0xFFFFFFFF))
                patched += 1
    if not patched:
        raise ValueError("no tfdt")
    return bytes(out)


def _mvhd_timescale(init: bytes, body: int) -> int:
    version = init[body]
    at = body + 20 if version == 1 else body + 12
    try:
        return struct.unpack(">I", init[at : at + 4])[0] or 1000
    except struct.error:
        return 1000


def edit_entries(init: bytes):
    """(version, movie timescale, entries) from an initialisation edit list."""
    for kind, _start, body, size in _boxes(init, 0, len(init)):
        if kind != b"moov":
            continue
        movie_ts = 1000
        for kind2, _start2, body2, size2 in _boxes(init, body, _payload_end(init, body, size)):
            if kind2 == b"mvhd":
                movie_ts = _mvhd_timescale(init, body2)
                continue
            if kind2 != b"trak":
                continue
            for kind3, _start3, body3, size3 in _boxes(
                init, body2, _payload_end(init, body2, size2)
            ):
                if kind3 != b"edts":
                    continue
                for kind4, _start4, body4, size4 in _boxes(
                    init, body3, _payload_end(init, body3, size3)
                ):
                    if kind4 != b"elst":
                        continue
                    version = init[body4]
                    width = 8 if version == 1 else 4
                    count = int.from_bytes(init[body4 + 4 : body4 + 8], "big")
                    stride = width * 2 + 4
                    end = _payload_end(init, body4, size4)
                    at = body4 + 8
                    entries = []
                    for _ in range(count):
                        if at + stride > end:
                            return version, movie_ts, entries
                        duration = int.from_bytes(init[at : at + width], "big")
                        media_time = int.from_bytes(
                            init[at + width : at + width * 2], "big", signed=True
                        )
                        rate = int.from_bytes(
                            init[at + width * 2 : at + width * 2 + 2], "big", signed=True
                        )
                        fraction = int.from_bytes(
                            init[at + width * 2 + 2 : at + width * 2 + 4], "big", signed=True
                        )
                        entries.append(
                            {
                                "duration": duration,
                                "media_time": media_time,
                                "media_rate": (rate, fraction),
                            }
                        )
                        at += stride
                    return version, movie_ts, entries
    return 0, 1000, []


def init_edits(init: bytes) -> dict:
    """The edit list an initialisation segment declares, as a plain report."""
    version, movie_ts, entries = edit_entries(init)
    return {"version": version, "movie_timescale": movie_ts, "entries": entries}


def edits_are_identity(init: bytes) -> bool:
    """True when the init maps media time to presentation time unchanged."""
    _version, _movie_ts, entries = edit_entries(init)
    for entry in entries:
        if entry["media_time"] == -1:
            if entry["duration"]:
                return False
            continue
        if entry["media_time"] != 0:
            return False
        if entry["media_rate"] != (1, 0):
            return False
    return True


def fragment_bases(data: bytes) -> list[tuple[int, int, int]]:
    """(payload offset, byte width, decode time) for every tfdt in a fragment."""
    found = []
    for kind, _start, body, size in _boxes(data, 0, len(data)):
        if kind != b"moof":
            continue
        for kind2, _start2, body2, size2 in _boxes(data, body, _payload_end(data, body, size)):
            if kind2 != b"traf":
                continue
            for kind3, _start3, body3, _size3 in _boxes(
                data, body2, _payload_end(data, body2, size2)
            ):
                if kind3 != b"tfdt":
                    continue
                width = 8 if data[body3] == 1 else 4
                at = body3 + 4
                found.append((at, width, int.from_bytes(data[at : at + width], "big")))
    return found


def edit_shift(init: bytes) -> float:
    """Seconds between media time and presentation time, from the edit list."""
    if not init:
        return 0.0
    media_ts = media_timescale(init) or 1000
    _version, movie_ts, entries = edit_entries(init)
    empty = 0
    for entry in entries:
        if entry["media_time"] == -1:
            empty += entry["duration"]
            continue
        return empty / movie_ts - entry["media_time"] / media_ts
    return empty / movie_ts


def _trun_lowest_offset(data: bytes, body: int, size: int) -> int:
    version = data[body]
    flags = int.from_bytes(data[body + 1 : body + 4], "big")
    count = int.from_bytes(data[body + 4 : body + 8], "big")
    at = body + 8
    if flags & 0x000001:
        at += 4
    if flags & 0x000004:
        at += 4
    if not flags & 0x000800:
        return 0
    fixed = 0
    for bit in (0x000100, 0x000200, 0x000400):
        if flags & bit:
            fixed += 4
    limit = _payload_end(data, body, size)
    stride = fixed + 4
    lowest = None
    for index in range(count):
        offset = at + stride * index + fixed
        if offset + 4 > limit:
            break
        value = int.from_bytes(data[offset : offset + 4], "big", signed=version == 1)
        lowest = value if lowest is None else min(lowest, value)
    return lowest if lowest is not None else 0


def minimum_composition_offset(data: bytes) -> int:
    """Smallest composition offset among a fragment's samples, in its timescale."""
    for kind, _start, body, size in _boxes(data, 0, len(data)):
        if kind != b"moof":
            continue
        for kind2, _start2, body2, size2 in _boxes(data, body, _payload_end(data, body, size)):
            if kind2 != b"traf":
                continue
            lowest = None
            for kind3, _start3, body3, size3 in _boxes(
                data, body2, _payload_end(data, body2, size2)
            ):
                if kind3 != b"trun":
                    continue
                value = _trun_lowest_offset(data, body3, size3)
                lowest = value if lowest is None else min(lowest, value)
            if lowest is not None:
                return lowest
    return 0


def first_composition_offset(data: bytes) -> int:
    """Composition offset of the first sample in a fragment, in its timescale."""
    for kind, _start, body, size in _boxes(data, 0, len(data)):
        if kind != b"moof":
            continue
        for kind2, _start2, body2, size2 in _boxes(data, body, _payload_end(data, body, size)):
            if kind2 != b"traf":
                continue
            for kind3, _start3, body3, size3 in _boxes(
                data, body2, _payload_end(data, body2, size2)
            ):
                if kind3 != b"trun":
                    continue
                version = data[body3]
                flags = int.from_bytes(data[body3 + 1 : body3 + 4], "big")
                position = body3 + 4
                if flags & 0x000001:
                    position += 4
                if flags & 0x000004:
                    position += 4
                if flags & 0x000100:
                    position += 4
                if flags & 0x000200:
                    position += 4
                if flags & 0x000400:
                    position += 4
                if not flags & 0x000800:
                    return 0
                if position + 4 > _payload_end(data, body3, size3):
                    return 0
                return int.from_bytes(data[position : position + 4], "big", signed=version == 1)
    return 0


def _trun_samples(data: bytes, body: int, size: int):
    """Per-sample (duration or None, composition offset) for one ``trun``."""
    version = data[body]
    flags = int.from_bytes(data[body + 1 : body + 4], "big")
    count = int.from_bytes(data[body + 4 : body + 8], "big")
    at = body + 8
    if flags & 0x000001:
        at += 4
    if flags & 0x000004:
        at += 4
    fixed = 0
    for bit in (0x000100, 0x000200, 0x000400):
        if flags & bit:
            fixed += 4
    has_offset = bool(flags & 0x000800)
    stride = fixed + (4 if has_offset else 0)
    end = _payload_end(data, body, size)
    samples = []
    for index in range(count):
        position = at + stride * index
        if position + stride > end:
            return None
        duration = None
        if flags & 0x000100:
            duration = int.from_bytes(data[position : position + 4], "big")
            position += 4
        if flags & 0x000200:
            position += 4
        if flags & 0x000400:
            position += 4
        offset = 0
        if has_offset:
            offset = int.from_bytes(data[position : position + 4], "big", signed=version == 1)
        samples.append((duration, offset))
    return samples


def fragment_presentation(data: bytes) -> list[tuple[int, int]]:
    """(decode time, composition offset) for every sample of a fragment."""
    for kind, _start, body, size in _boxes(data, 0, len(data)):
        if kind != b"moof":
            continue
        samples = []
        for kind2, _start2, body2, size2 in _boxes(data, body, _payload_end(data, body, size)):
            if kind2 != b"traf":
                continue
            default = None
            decode_time = None
            truns = []
            for kind3, _start3, body3, size3 in _boxes(
                data, body2, _payload_end(data, body2, size2)
            ):
                if kind3 == b"tfhd":
                    flags = int.from_bytes(data[body3 + 1 : body3 + 4], "big")
                    position = body3 + 8
                    if flags & 0x000001:
                        position += 8
                    if flags & 0x000002:
                        position += 4
                    if flags & 0x000008 and position + 4 <= _payload_end(data, body3, size3):
                        default = int.from_bytes(data[position : position + 4], "big")
                elif kind3 == b"tfdt":
                    width = 8 if data[body3] == 1 else 4
                    decode_time = int.from_bytes(data[body3 + 4 : body3 + 4 + width], "big")
                elif kind3 == b"trun":
                    truns.append(_trun_samples(data, body3, size3))
            if decode_time is None:
                continue
            dts = decode_time
            for trun in truns:
                if trun is None:
                    return samples
                for duration, offset in trun:
                    step = duration if duration is not None else default
                    if step is None:
                        return samples
                    samples.append((dts, offset))
                    dts += step
        return samples
    return []


def earliest_presentation(data: bytes) -> int:
    """min(DTS_i + CTS_i) over a fragment, in its timescale units."""
    pairs = fragment_presentation(data)
    if not pairs:
        return 0
    return min(decode + offset for decode, offset in pairs)


def shift_decode_times(data: bytes, extra: int) -> bytes:
    """Add ``extra`` to every ``tfdt`` of a fragment, keeping its own spacing."""
    bases = fragment_bases(data)
    if not bases:
        raise ValueError("no_tfdt")
    out = bytearray(data)
    for at, width, value in bases:
        moved = value + extra
        if moved < 0 or moved >= 1 << (width * 8):
            raise ValueError("decode_time")
        out[at : at + width] = moved.to_bytes(width, "big")
    return bytes(out)
