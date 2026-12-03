"""Radarr v3 and Sonarr v3 HTTP clients with SSRF pinning."""

from __future__ import annotations

from typing import Any

import httpx

from omakase.plus.http_pool import client_scope
from omakase.plus.outbound import OutboundError, pin_destination


class ArrError(ValueError):
    """Safe diagnostic error from Radarr or Sonarr."""


class _ArrClient:
    def __init__(self, base_url: str, api_key: str, *, transport=None) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.transport = transport

    async def _request(
        self, method: str, path: str, *, json_body: dict[str, Any] | None = None
    ) -> Any:
        try:
            dest = await pin_destination(
                self.base_url,
                transport=self.transport,
            )
        except OutboundError as exc:
            raise ArrError(f"Service destination blocked: {exc}") from None
        headers = {
            "X-Api-Key": self.api_key,
            "Host": dest.host_header,
            "Accept": "application/json",
        }
        async with client_scope(
            key="arr-client",
            transport=self.transport,
            timeout=httpx.Timeout(15.0, connect=5.0),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            resp = await client.request(
                method,
                dest.base_url + path,
                headers=headers,
                json=json_body,
                extensions={"sni_hostname": dest.sni_hostname} if dest.sni_hostname else None,
            )
        if resp.status_code in {401, 403}:
            raise ArrError("Authentication rejected by service.")
        if resp.status_code >= 400:
            raise ArrError(f"Service returned HTTP {resp.status_code}.")
        if not resp.content:
            return None
        return resp.json()

    async def queue(
        self, *, page_size: int = 25, include_details: bool = False
    ) -> list[dict[str, Any]]:
        suffix = (
            "&includeSeries=true&includeEpisode=true"
            if include_details
            else "&includeUnknownMovieItems=false"
        )
        payload = await self._request(
            "GET", f"/api/v3/queue?page=1&pageSize={int(page_size)}{suffix}"
        )
        if not isinstance(payload, dict):
            return []
        records = payload.get("records")
        return (
            [item for item in records if isinstance(item, dict)]
            if isinstance(records, list)
            else []
        )


class RadarrClient(_ArrClient):
    async def status(self) -> dict[str, Any]:
        return await self._request("GET", "/api/v3/system/status")

    async def lookup_movie(self, *, imdb_id: str | None = None, tmdb_id: int | None = None) -> dict:
        term = f"imdb:{imdb_id}" if imdb_id else f"tmdb:{tmdb_id}"
        items = await self._request("GET", f"/api/v3/movie/lookup?term={term}")
        if not isinstance(items, list) or not items:
            raise ArrError("Movie not found in Radarr lookup.")
        return items[0]

    async def request_movie(
        self, imdb_id: str, *, tmdb_id: int | None = None, search: bool = True
    ) -> dict[str, Any]:
        existing = await self._request("GET", f"/api/v3/movie?tmdbId={tmdb_id}") if tmdb_id else []
        if isinstance(existing, list) and existing:
            movie = existing[0]
            if search:
                await self._request(
                    "POST",
                    "/api/v3/command",
                    json_body={"name": "MoviesSearch", "movieIds": [movie["id"]]},
                )
            return movie
        roots = await self._request("GET", "/api/v3/rootfolder")
        profiles = await self._request("GET", "/api/v3/qualityprofile")
        if not roots or not profiles:
            raise ArrError("Radarr root folder or quality profile is not configured.")
        looked_up = await self.lookup_movie(imdb_id=imdb_id, tmdb_id=tmdb_id)
        payload = {
            **looked_up,
            "qualityProfileId": profiles[0]["id"],
            "rootFolderPath": roots[0]["path"],
            "monitored": True,
            "addOptions": {"searchForMovie": search},
        }
        return await self._request("POST", "/api/v3/movie", json_body=payload)

    async def delete_movie_by_imdb(self, imdb_id: str, *, delete_files: bool = True) -> bool:
        movies = await self._request("GET", "/api/v3/movie")
        if not isinstance(movies, list):
            return False
        for item in movies:
            if str(item.get("imdbId") or "").casefold() == imdb_id.casefold():
                await self._request(
                    "DELETE",
                    f"/api/v3/movie/{item['id']}?deleteFiles={'true' if delete_files else 'false'}",
                )
                return True
        return False


class SonarrClient(_ArrClient):
    async def status(self) -> dict[str, Any]:
        return await self._request("GET", "/api/v3/system/status")

    async def lookup_series(self, tmdb_id: int) -> dict[str, Any]:
        items = await self._request("GET", f"/api/v3/series/lookup?term=tmdb:{tmdb_id}")
        if not isinstance(items, list) or not items:
            raise ArrError("Series not found in Sonarr lookup.")
        return items[0]

    async def request_series(self, tmdb_id: int, *, search: bool = True) -> dict[str, Any]:
        all_series = await self._request("GET", "/api/v3/series")
        for existing in all_series if isinstance(all_series, list) else ():
            if existing.get("tmdbId") == tmdb_id:
                if search:
                    await self._request(
                        "POST",
                        "/api/v3/command",
                        json_body={"name": "SeriesSearch", "seriesId": existing["id"]},
                    )
                return existing
        roots = await self._request("GET", "/api/v3/rootfolder")
        profiles = await self._request("GET", "/api/v3/qualityprofile")
        if not roots or not profiles:
            raise ArrError("Sonarr root folder or quality profile is not configured.")
        looked_up = await self.lookup_series(tmdb_id)
        payload = {
            **looked_up,
            "qualityProfileId": profiles[0]["id"],
            "rootFolderPath": roots[0]["path"],
            "monitored": True,
            "seasonFolder": True,
            "addOptions": {"searchForMissingEpisodes": search},
        }
        return await self._request("POST", "/api/v3/series", json_body=payload)

    async def delete_series_by_tmdb(self, tmdb_id: int, *, delete_files: bool = True) -> bool:
        all_series = await self._request("GET", "/api/v3/series")
        if not isinstance(all_series, list):
            return False
        for item in all_series:
            if item.get("tmdbId") == tmdb_id:
                await self._request(
                    "DELETE",
                    f"/api/v3/series/{item['id']}?deleteFiles={'true' if delete_files else 'false'}",
                )
                return True
        return False
