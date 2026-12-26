"""A subtitle file that was cut off must never be kept or served as complete."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from omakase.plus.debrid_subs import SubtitleCache, SubtitleJob, SubtitleTrack

VTT = b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhi\n"
CUT_OFF = b"[http @ 0x1] Stream ends prematurely at 316251, should be 527085\n"


class Child:
    def __init__(self, returncode=0, errors=b"", *, hang=False):
        self.returncode = returncode
        self.errors = errors
        self.hang = hang

    async def communicate(self):
        if self.hang:
            raise TimeoutError
        return b"", self.errors

    async def wait(self):
        return self.returncode

    def kill(self):
        pass


def _convert(monkeypatch, tmp_path, child, *, embedded_only=False, data=VTT):
    """Run one conversion where ffmpeg writes ``data`` and ends as ``child`` says."""

    async def spawn(*args, **_kwargs):
        for argument in args:
            if str(argument).startswith(str(tmp_path)):
                Path(argument).write_bytes(data)
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    cache = SubtitleCache(tmp_path, embedded_only=embedded_only)
    workdir = tmp_path / "title"
    workdir.mkdir(exist_ok=True)
    job = SubtitleJob("title")
    job.tracks = [SubtitleTrack(2, "en", "English")]
    asyncio.run(cache._convert(job, "https://download.invalid/movie.mkv", workdir))
    return job, workdir


def test_a_finished_conversion_is_kept(monkeypatch, tmp_path):
    job, workdir = _convert(monkeypatch, tmp_path, Child())

    assert job.tracks[0].data == VTT
    assert [path.name for path in workdir.iterdir()] == ["0.vtt"]


@pytest.mark.parametrize(
    ("child", "error"),
    [
        (Child(errors=CUT_OFF), "source_incomplete"),
        (Child(errors=b"[matroska,webm @ 0x1] File ended prematurely\n"), "source_incomplete"),
        (Child(returncode=1), "ffmpeg_failed"),
        (Child(hang=True), "timeout"),
    ],
    ids=["cut-download", "cut-file", "failed", "too-slow"],
)
def test_a_partial_conversion_is_thrown_away(monkeypatch, tmp_path, child, error):
    job, workdir = _convert(monkeypatch, tmp_path, child)

    assert job.error == error
    assert job.tracks[0].data == b""
    assert list(workdir.iterdir()) == []
    assert SubtitleCache._load_cached(job, workdir) is False


def test_a_file_stopped_at_the_size_limit_is_thrown_away(monkeypatch, tmp_path):
    data = b"W" * (8 * 1024 * 1024)

    job, workdir = _convert(monkeypatch, tmp_path, Child(), embedded_only=True, data=data)

    assert job.tracks[0].data == b""
    assert list(workdir.iterdir()) == []


@pytest.mark.parametrize(("errors", "accepted"), [(b"", True), (CUT_OFF, False)])
def test_a_cut_extraction_is_not_read(monkeypatch, tmp_path, errors, accepted):
    # The first step of reading picture or speech subtitles.
    async def spawn(*_args, **_kwargs):
        return Child(errors=errors)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)

    assert asyncio.run(SubtitleCache(tmp_path)._run_ocr(["ffmpeg"], 5)) is accepted


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is unavailable")
@pytest.mark.parametrize("fraction", [0.5, 1.0])
def test_real_ffmpeg_on_a_download_that_stops_early(tmp_path, fraction):
    lines = "".join(
        f"{n + 1}\n00:00:{n:02d},000 --> 00:00:{n:02d},900\nline {n} {'x' * 400}\n\n"
        for n in range(30)
    )
    (tmp_path / "in.srt").write_text(lines, encoding="utf-8")
    movie = tmp_path / "movie.mkv"
    subprocess.run(
        [
            *("ffmpeg", "-hide_banner", "-loglevel", "error", "-y"),
            *("-f", "lavfi", "-i", "color=c=black:s=320x180:r=10:d=30"),
            *("-i", str(tmp_path / "in.srt")),
            *("-c:v", "mpeg4", "-q:v", "2", "-c:s", "srt", str(movie)),
        ],
        check=True,
        timeout=60,
    )
    data = movie.read_bytes()

    class Handler(BaseHTTPRequestHandler):
        """Promises the whole file, then stops after ``fraction`` of it."""

        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def do_GET(self):
            wanted = self.headers.get("Range", "bytes=0-").split("=")[1]
            start = int(wanted.split("-")[0])
            self.send_response(206)
            self.send_header("Content-Length", str(len(data) - start))
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data[start : int(len(data) * fraction)])
            self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    workdir = tmp_path / "title"
    workdir.mkdir()
    job = SubtitleJob("title")
    job.tracks = [SubtitleTrack(1, "en", "English")]
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/movie.mkv"
        asyncio.run(SubtitleCache(tmp_path)._convert(job, url, workdir))
    finally:
        server.shutdown()
        server.server_close()

    if fraction == 1.0:
        assert job.tracks[0].data.count(b"-->") == 30
        assert job.error is None
    else:
        assert job.tracks[0].data == b""
        assert job.error == "source_incomplete"
        assert not (workdir / "0.vtt").exists()
