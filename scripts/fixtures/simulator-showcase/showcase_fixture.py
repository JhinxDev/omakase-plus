#!/usr/bin/env python3
"""Synthetic showcase fixture server for the Apple Simulator and Android picture tests.

A loopback HTTPS server with a made-up library: the home projection, catalogs, episodes,
details, For You, search, watchlist, requests and the buttons that change them. Pictures
come from public sources that need no key (AniList, TVMaze, Wikimedia, Blender) and fall back
to gradients. `--self-test` checks the replies offline.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from urllib.parse import parse_qs, urlsplit

from showcase_art import Web
from showcase_library import Library, ShowcaseError, libraries, profile

API = "/plus/api/native-tv-test/v1/library/"
PORT = int(os.environ.get("OMAKASE_FIXTURE_PORT", "8854"))
# A download that has not finished by now carries on in the background.
LOAD_SECONDS = 40
MAX_BODY = 65_536

ARTWORK = re.compile(r"artwork/([1-9][0-9]{0,17})/(banner|poster)")
WATCHLIST_ART = re.compile(r"watchlist/([1-9][0-9]{0,9})/poster")
EPISODE_ART = re.compile(
    r"episode-artwork/(anime|tv)/([1-9][0-9]{0,17})/([0-9]{1,3})/([1-9][0-9]{0,3})"
)


def answer_get(library: Library, route: str, query: dict[str, str]) -> tuple[int, dict]:
    """The JSON reply for one GET below the library API."""
    if route == "device":
        return 200, {"expires_in": 2_592_000}
    if route == "profile":
        return 200, profile()
    if route == "libraries":
        return 200, libraries()
    if route == "home":
        return 200, library.home()
    if route == "requests":
        return 200, library.requests()
    if route == "catalog":
        return 200, library.catalog(
            query.get("kind", "anime"),
            query.get("q", ""),
            query.get("view", "collection"),
            max(0, int(query.get("offset", "0"))),
        )
    if route == "episodes":
        season = query.get("season")
        return 200, library.episodes(
            query.get("kind", "anime"),
            query.get("title_id", ""),
            int(season) if season is not None else None,
            max(0, int(query.get("offset", "0"))),
        )
    if route == "details":
        return 200, library.details(query.get("path", ""))
    if route == "for-you":
        return 200, library.for_you(query.get("category", "anime"))
    if route == "catalog-search":
        return 200, library.search(query.get("q", ""))
    if route == "watchlist":
        return 200, library.watchlist()
    if route == "watchlist/all":
        return 200, library.watchlist_all()
    return 404, {"error": "not_found"}


def answer_post(library: Library, route: str, body: dict) -> tuple[int, dict]:
    """The JSON reply for one POST below the library API."""
    if route == "device":
        return 200, {
            "device_token": secrets.token_urlsafe(32),
            "user_code": "OMKS-2468",
            "expires_in": 300,
        }
    if route == "unlink":
        return 200, {"unlinked": True}
    if route == "track":
        return 200, library.track(body)
    if route == "watchlist/remove":
        return 200, library.remove_saved(body)
    if route == "home/layout":
        return 200, library.edit_home(body)
    if route == "home/continue/hide":
        return 200, library.hide_continue(body)
    if route in ("for-you/request", "for-you/request/check"):
        return 200, library.request_title(body)
    return 200, {"ok": True}


def picture(library: Library, route: str) -> tuple[bytes, str] | None:
    if match := ARTWORK.fullmatch(route):
        return library.picture(int(match[1]), match[2])
    if match := WATCHLIST_ART.fullmatch(route):
        return library.picture(int(match[1]), "poster")
    if match := EPISODE_ART.fullmatch(route):
        return library.still(match[1], int(match[2]), int(match[3]), int(match[4]))
    return None


class ShowcaseHandler(BaseHTTPRequestHandler):
    server_version = "OmakaseShowcaseFixture/1"
    library: Library
    changes = threading.Lock()

    def log_message(self, format: str, *args) -> None:
        print(f"[fixture] {self.command} {self.path.split('?')[0]}", flush=True)

    def reply(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json_reply(self, status: int, data: dict) -> None:
        self.reply(status, json.dumps(data).encode("utf-8"))

    def answer(self, build) -> None:
        try:
            self.json_reply(*build())
        except ShowcaseError as error:
            self.json_reply(422 if self.command == "POST" else 404, {"detail": str(error)})
        except ValueError:
            self.json_reply(422, {"detail": "Invalid request"})

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path == "/qa/health":
            return self.json_reply(200, {"ok": True, "pictures": len(self.library.web)})
        if not url.path.startswith(API):
            return self.json_reply(404, {"error": "not_found"})
        route = url.path.removeprefix(API)
        try:
            image = picture(self.library, route)
        except ShowcaseError:
            return self.json_reply(404, {"error": "not_found"})
        if image:
            return self.reply(200, *image)
        query = {name: values[0] for name, values in parse_qs(url.query).items()}
        self.answer(lambda: answer_get(self.library, route, query))

    def do_POST(self) -> None:
        route = urlsplit(self.path).path.removeprefix(API)
        length = self.headers.get("Content-Length", "0")
        size = int(length) if length.isdigit() else 0
        try:
            body = json.loads(self.rfile.read(size)) if 0 < size <= MAX_BODY else {}
        except ValueError:
            body = {}
        with self.changes:
            self.answer(
                lambda: answer_post(self.library, route, body if isinstance(body, dict) else {})
            )


class ShowcaseServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, context: ssl.SSLContext) -> None:
        self.context = context
        super().__init__(("127.0.0.1", PORT), ShowcaseHandler)

    def server_bind(self) -> None:
        TCPServer.server_bind(self)
        self.server_name = "localhost"
        self.server_port = self.server_address[1]

    def process_request_thread(self, request, client_address) -> None:
        request.settimeout(15)
        try:
            secure = self.context.wrap_socket(request, server_side=True)
        except OSError:
            self.shutdown_request(request)
            return
        super().process_request_thread(secure, client_address)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cert")
    parser.add_argument("--key")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        from showcase_checks import self_test

        return self_test()
    if not args.cert or not args.key:
        raise SystemExit("Provide --cert and --key or --self-test")
    library = Library(Web())
    library.load(LOAD_SECONDS)
    print(f"Showcase downloads ready: {len(library.web)}", flush=True)
    ShowcaseHandler.library = library
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=args.cert, keyfile=args.key)
    server = ShowcaseServer(ctx)
    threading.Thread(target=library.load_anime_episodes, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
