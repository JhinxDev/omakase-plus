from __future__ import annotations

import asyncio

import httpx
import pytest

from omakase.plus.posters import PosterUnavailable, poster_bytes


def test_poster_is_verified_cached_and_never_refetched(tmp_path):
    payload = b"\x89PNG\r\n\x1a\n" + b"poster"
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.host == "graphql.anilist.co":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "Media": {
                            "coverImage": {
                                "extraLarge": "https://s4.anilist.co/file/anilistcdn/poster.png"
                            }
                        }
                    }
                },
            )
        return httpx.Response(200, content=payload, headers={"content-type": "image/png"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            first = await poster_bytes(21, cache_root=tmp_path, client=client)
            second = await poster_bytes(21, cache_root=tmp_path, client=client)
        return first, second

    first, second = asyncio.run(run())

    assert first == second == (payload, "image/png")
    assert len(requests) == 2
    assert (tmp_path / "21.image").read_bytes() == payload


def test_poster_rejects_untrusted_metadata_host(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": {
                    "Media": {"coverImage": {"extraLarge": "https://example.invalid/private.png"}}
                }
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await poster_bytes(21, cache_root=tmp_path, client=client)

    with pytest.raises(PosterUnavailable, match="trusted artwork"):
        asyncio.run(run())


def test_banner_uses_wide_artwork_and_separate_cache(tmp_path):
    from omakase.plus.posters import banner_bytes

    poster = b"\x89PNG\r\n\x1a\nposter"
    banner = b"\x89PNG\r\n\x1a\nwide-banner"
    (tmp_path / "21.image").write_bytes(poster)
    requests = []

    def handler(request):
        requests.append(str(request.url))
        if request.url.host == "graphql.anilist.co":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "Media": {"bannerImage": "https://s4.anilist.co/file/anilistcdn/banner.png"}
                    }
                },
            )
        return httpx.Response(200, content=banner, headers={"content-type": "image/png"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            first = await banner_bytes(21, cache_root=tmp_path, client=client)
            second = await banner_bytes(21, cache_root=tmp_path, client=client)
        return first, second

    assert asyncio.run(run()) == ((banner, "image/png"), (banner, "image/png"))
    assert len(requests) == 2
    assert (tmp_path / "21.image").read_bytes() == poster


def test_artwork_stops_reading_oversize_stream(tmp_path, monkeypatch):
    import omakase.plus.posters as posters

    monkeypatch.setattr(posters, "_MAX_POSTER_BYTES", 12)
    consumed = []

    class OversizeImage(httpx.AsyncByteStream):
        async def __aiter__(self):
            for index in range(20):
                consumed.append(index)
                yield b"\x89PNG\r\n\x1a\n" if index == 0 else b"01234567"

    def handler(request):
        if request.url.host == "graphql.anilist.co":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "Media": {
                            "coverImage": {
                                "large": "https://s4.anilist.co/file/anilistcdn/poster.png"
                            }
                        }
                    }
                },
            )
        return httpx.Response(200, stream=OversizeImage(), headers={"content-type": "image/png"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await poster_bytes(21, cache_root=tmp_path, client=client)

    with pytest.raises(PosterUnavailable, match="too large"):
        asyncio.run(run())
    assert len(consumed) <= 2
    assert not (tmp_path / "21.image").exists()


def test_banner_prefers_cached_backdrop_and_validates_fanart_hosts(tmp_path):
    from omakase.plus.posters import _trusted_artwork_url, _trusted_fanart_url, banner_bytes

    backdrop = b"\x89PNG\r\n\x1a\nfanart-16x9"
    (tmp_path / "204389.backdrop.image").write_bytes(backdrop)
    assert asyncio.run(banner_bytes(204389, cache_root=tmp_path)) == (backdrop, "image/png")

    assert _trusted_fanart_url("https://artworks.thetvdb.com/banners/v4/series/1/backgrounds/x.jpg")
    assert _trusted_fanart_url("https://image.tmdb.org/t/p/original/abc.jpg")
    assert not _trusted_fanart_url("https://example.invalid/fanart.jpg")
    assert not _trusted_artwork_url("https://artworks.thetvdb.com/banners/v4/x.jpg")


def test_banner_upgrades_cached_anilist_banner_and_falls_back_when_fanart_missing(
    tmp_path, monkeypatch
):
    from contextlib import asynccontextmanager

    import omakase.plus.posters as posters

    monkeypatch.setattr(posters, "_MISSING_FANART", posters.OrderedDict())
    monkeypatch.setattr(posters, "_MISSING_BANNERS", posters.OrderedDict())
    legacy_banner = b"\x89PNG\r\n\x1a\nlegacy-1900x400"
    fanart_16x9 = b"\xff\xd8\xff\xe0fanart-1920x1080"
    (tmp_path / "204389.banner.image").write_bytes(legacy_banner)
    (tmp_path / "999999.banner.image").write_bytes(legacy_banner)
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.host == "api.ani.zip":
            if request.url.params.get("anilist_id") == "204389":
                return httpx.Response(
                    200,
                    json={
                        "images": [
                            {
                                "coverType": "Fanart",
                                "url": "https://artworks.thetvdb.com/banners/v4/series/453694/backgrounds/67a9e6b804431.jpg",
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"images": []})
        if request.url.host == "artworks.thetvdb.com":
            return httpx.Response(200, content=fanart_16x9, headers={"content-type": "image/jpeg"})
        raise AssertionError(f"Unexpected request: {request.url}")

    @asynccontextmanager
    async def fake_poster_client(_client):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
            yield mock_client

    monkeypatch.setattr(posters, "_poster_client", fake_poster_client)

    assert asyncio.run(posters.banner_bytes(204389, cache_root=tmp_path)) == (
        fanart_16x9,
        "image/jpeg",
    )
    assert (tmp_path / "204389.backdrop.image").read_bytes() == fanart_16x9

    assert asyncio.run(posters.banner_bytes(999999, cache_root=tmp_path)) == (
        legacy_banner,
        "image/png",
    )
    requests_before_cached = len(requests)
    assert asyncio.run(posters.banner_bytes(999999, cache_root=tmp_path)) == (
        legacy_banner,
        "image/png",
    )
    assert len(requests) == requests_before_cached
