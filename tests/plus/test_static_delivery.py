"""Only fixed public assets are compressed; authenticated HTML is untouched."""

import gzip
from pathlib import Path

import pytest
from starlette.requests import Request
from starlette.responses import FileResponse


def response(tmp_path, accept, *, range_header=None):
    from omakase.plus.static_delivery import static_response

    path = tmp_path / "style.css"
    original = b".card{display:grid;color:rebeccapurple}\n" * 1000
    path.write_bytes(original)
    headers = [(b"accept-encoding", accept.encode())]
    if range_header:
        headers.append((b"range", range_header.encode()))
    request = Request({"type": "http", "headers": headers})
    return static_response(path, "text/css", request), original


def test_stylesheet_transfer_is_compressed_without_changing_decoded_bytes(tmp_path):
    result, original = response(tmp_path, "br, gzip, deflate")
    assert result.headers["content-encoding"] == "gzip"
    assert result.headers["vary"] == "Accept-Encoding"
    assert gzip.decompress(result.body) == original
    assert len(result.body) < len(original) / 10


@pytest.mark.parametrize("accept", ["", "identity", "gzip;q=0", "br, *;q=0", "gzip;q=0, *;q=1"])
def test_identity_or_explicit_gzip_rejection_keeps_file_response(tmp_path, accept):
    result, _ = response(tmp_path, accept)
    assert isinstance(result, FileResponse)
    assert "content-encoding" not in result.headers
    assert result.headers["vary"] == "Accept-Encoding"


def test_range_requests_keep_the_original_file_contract(tmp_path):
    result, _ = response(tmp_path, "gzip", range_header="bytes=0-20")
    assert isinstance(result, FileResponse)


def test_binary_font_is_not_gzipped(tmp_path):
    from omakase.plus.static_delivery import static_response

    path = tmp_path / "font.woff2"
    path.write_bytes(b"font-fixture")
    request = Request({"type": "http", "headers": [(b"accept-encoding", b"gzip")]})
    assert isinstance(static_response(path, "font/woff2", request), FileResponse)


def test_packaged_stylesheet_has_a_meaningful_wire_size_reduction():
    from omakase.plus.static_delivery import static_response

    path = Path(__file__).resolve().parents[2] / "src/omakase/plus/static/dashboard.css"
    request = Request({"type": "http", "headers": [(b"accept-encoding", b"gzip")]})
    result = static_response(path, "text/css", request)
    assert gzip.decompress(result.body) == path.read_bytes()
    assert len(result.body) < path.stat().st_size / 3


@pytest.mark.parametrize("accept", ["gzip", "identity"])
def test_a_copy_the_browser_already_holds_is_not_sent_again(tmp_path, accept):
    from omakase.plus.static_delivery import static_response

    path = tmp_path / "style.css"
    path.write_bytes(b".card{display:grid}\n" * 1000)

    def ask(held="", query=b"", version="7"):
        headers = [(b"accept-encoding", accept.encode())]
        if held:
            headers.append((b"if-none-match", held.encode()))
        request = Request({"type": "http", "headers": headers, "query_string": query})
        return static_response(path, "text/css", request, version=version)

    first = ask()
    held = first.headers["etag"]
    again = ask(held=f'"other", W/{held}')

    assert first.status_code == 200
    assert first.headers["cache-control"] == "public, max-age=3600"
    assert again.status_code == 304
    assert again.body == b""
    assert again.headers["etag"] == held
    assert ask(held='"other"').status_code == 200
    # Only a link that names this version is kept for long.
    assert "immutable" in ask(query=b"v=7").headers["cache-control"]
    assert ask(query=b"v=6").headers["cache-control"] == "public, max-age=3600"

    path.write_bytes(b".card{display:flex}\n" * 1000)
    assert ask(held=held).status_code == 200


def test_static_routes_answer_304_and_keep_versioned_links():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from omakase.plus import routes

    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    version = routes.templates.env.globals["asset_version"]

    for url in (f"/plus/static/dashboard.css?v={version}", "/plus/static/services/plex.png"):
        first = client.get(url)
        again = client.get(url, headers={"If-None-Match": first.headers["etag"]})
        assert (first.status_code, again.status_code) == (200, 304)
        assert ("immutable" in first.headers["cache-control"]) == ("?v=" in url)
