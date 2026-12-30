"""Direct TMDB v3 catalog adapter producing Seerr-compatible metadata payloads.

Supports both TMDB v3 API keys (query parameter) and v4 Read Access Tokens
(Bearer header). Only read-only catalog GET endpoints are exposed. Credentials
never appear in logs, returned payloads, or raised error messages.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

from omakase.plus.http_pool import client_scope
from omakase.plus.outbound import OutboundError, Resolver, pin_destination

API_BASE = "https://api.themoviedb.org/3"
_MAX_BYTES = 2 * 1024 * 1024
_IMDB_RE = re.compile(r"tt[0-9]{7,10}\Z")
_INT_ID_RE = re.compile(r"[1-9][0-9]{0,9}\Z")
_SEASON_RE = re.compile(r"[0-9]{1,3}\Z")
_ALLOWED_SORT = {
    "popularity.desc",
    "popularity.asc",
    "vote_average.desc",
    "vote_average.asc",
    "primary_release_date.desc",
    "primary_release_date.asc",
    "first_air_date.desc",
    "first_air_date.asc",
}


class TmdbError(ValueError):
    """Secret-free error mapped onto MovieError codes by callers."""

    def __init__(self, code: str, *, http_status: int | None = None) -> None:
        self.code = code
        self.http_status = http_status
        super().__init__(code)


def host_tmdb_api_key() -> str:
    """Return optional host-level TMDB key fallback from OMAKASE_TMDB_API_KEY."""
    return os.getenv("OMAKASE_TMDB_API_KEY", "").strip()


def is_bearer_token(key: str) -> bool:
    """Detect TMDB v4 Read Access Token (JWT) vs v3 API key."""
    cleaned = key.strip()
    return cleaned.startswith("eyJ") or len(cleaned) > 64


def auth_for_key(key: str) -> tuple[dict[str, str], dict[str, str]]:
    """Return (headers, query_params) without leaking the credential."""
    cleaned = key.strip()
    if is_bearer_token(cleaned):
        return {"Authorization": f"Bearer {cleaned}"}, {}
    return {}, {"api_key": cleaned}


def _to_related_videos(videos_block: Any) -> list[dict[str, Any]]:
    if not isinstance(videos_block, dict):
        return []
    results = videos_block.get("results")
    if not isinstance(results, list):
        return []
    out: list[dict[str, Any]] = []
    for item in results[:30]:
        if not isinstance(item, dict):
            continue
        site = item.get("site")
        key = item.get("key")
        kind = item.get("type")
        if not isinstance(site, str) or not isinstance(key, str):
            continue
        out.append(
            {
                "site": site,
                "key": key,
                "type": kind if isinstance(kind, str) else "",
                "name": item.get("name") if isinstance(item.get("name"), str) else "",
                "url": f"https://www.youtube.com/watch?v={key}"
                if site.casefold() == "youtube"
                else "",
            }
        )
    return out


def _normalize_search_item(row: Any, forced_type: str | None = None) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    media_type = forced_type or row.get("media_type")
    if media_type not in {"movie", "tv"}:
        return None
    item: dict[str, Any] = {
        "id": row.get("id"),
        "mediaType": media_type,
        "overview": row.get("overview"),
        "posterPath": row.get("poster_path"),
        "backdropPath": row.get("backdrop_path"),
        "voteAverage": row.get("vote_average"),
        "voteCount": row.get("vote_count"),
        "popularity": row.get("popularity"),
        "genreIds": row.get("genre_ids") if isinstance(row.get("genre_ids"), list) else [],
        "originalLanguage": row.get("original_language"),
    }
    if media_type == "movie":
        item["title"] = row.get("title")
        item["originalTitle"] = row.get("original_title")
        item["releaseDate"] = row.get("release_date")
    else:
        item["name"] = row.get("name")
        item["originalName"] = row.get("original_name")
        item["firstAirDate"] = row.get("first_air_date")
    return item


def _normalize_movie_detail(data: dict[str, Any]) -> dict[str, Any]:
    external = data.get("external_ids") if isinstance(data.get("external_ids"), dict) else {}
    imdb_id = data.get("imdb_id") or external.get("imdb_id")
    genres = data.get("genres") if isinstance(data.get("genres"), list) else []
    return {
        "id": data.get("id"),
        "imdbId": imdb_id,
        "externalIds": {"imdbId": imdb_id} if imdb_id else {},
        "title": data.get("title"),
        "originalTitle": data.get("original_title"),
        "releaseDate": data.get("release_date"),
        "posterPath": data.get("poster_path"),
        "backdropPath": data.get("backdrop_path"),
        "overview": data.get("overview"),
        "runtime": data.get("runtime"),
        "status": data.get("status"),
        "genres": genres,
        "relatedVideos": _to_related_videos(data.get("videos")),
    }


def _normalize_tv_detail(data: dict[str, Any]) -> dict[str, Any]:
    external = data.get("external_ids") if isinstance(data.get("external_ids"), dict) else {}
    imdb_id = external.get("imdb_id") or data.get("imdb_id")
    seasons_raw = data.get("seasons") if isinstance(data.get("seasons"), list) else []
    seasons = []
    for row in seasons_raw:
        if not isinstance(row, dict):
            continue
        seasons.append(
            {
                "id": row.get("id"),
                "seasonNumber": row.get("season_number"),
                "name": row.get("name"),
                "airDate": row.get("air_date"),
                "episodeCount": row.get("episode_count", 0),
                "overview": row.get("overview"),
                "posterPath": row.get("poster_path"),
            }
        )
    next_ep_raw = data.get("next_episode_to_air")
    next_ep = None
    if isinstance(next_ep_raw, dict):
        next_ep = {
            "seasonNumber": next_ep_raw.get("season_number"),
            "episodeNumber": next_ep_raw.get("episode_number"),
            "airDate": next_ep_raw.get("air_date"),
        }
    return {
        "id": data.get("id"),
        "externalIds": {"imdbId": imdb_id} if imdb_id else {},
        "imdbId": imdb_id,
        "name": data.get("name"),
        "originalName": data.get("original_name"),
        "originalLanguage": data.get("original_language"),
        "firstAirDate": data.get("first_air_date"),
        "lastAirDate": data.get("last_air_date"),
        "status": data.get("status"),
        "inProduction": bool(data.get("in_production")),
        "nextEpisodeToAir": next_ep,
        "overview": data.get("overview"),
        "posterPath": data.get("poster_path"),
        "backdropPath": data.get("backdrop_path"),
        "genres": data.get("genres") if isinstance(data.get("genres"), list) else [],
        "relatedVideos": _to_related_videos(data.get("videos")),
        "seasons": seasons,
    }


def _normalize_tv_season(data: dict[str, Any]) -> dict[str, Any]:
    episodes_raw = data.get("episodes") if isinstance(data.get("episodes"), list) else []
    episodes = []
    for row in episodes_raw:
        if not isinstance(row, dict):
            continue
        episodes.append(
            {
                "id": row.get("id"),
                "seasonNumber": row.get("season_number"),
                "episodeNumber": row.get("episode_number"),
                "name": row.get("name"),
                "stillPath": row.get("still_path"),
                "airDate": row.get("air_date"),
                "overview": row.get("overview"),
            }
        )
    return {
        "id": data.get("id"),
        "seasonNumber": data.get("season_number"),
        "name": data.get("name"),
        "airDate": data.get("air_date"),
        "episodes": episodes,
    }


def _map_discover_params(params: dict[str, Any] | None, *, media_type: str) -> dict[str, str]:
    raw = params or {}
    out: dict[str, str] = {"include_adult": "false", "language": "en-US"}
    page = str(raw.get("page", "1")).strip()
    out["page"] = page if page.isdigit() and 1 <= int(page) <= 500 else "1"
    sort_by = str(raw.get("sortBy", "")).strip()
    if sort_by in _ALLOWED_SORT:
        out["sort_by"] = sort_by
    if raw.get("genre") not in (None, ""):
        out["with_genres"] = str(raw["genre"]).strip()
    if media_type == "movie":
        if raw.get("primaryReleaseDateGte"):
            out["primary_release_date.gte"] = str(raw["primaryReleaseDateGte"]).strip()
        if raw.get("primaryReleaseDateLte"):
            out["primary_release_date.lte"] = str(raw["primaryReleaseDateLte"]).strip()
        if sort_by == "vote_average.desc":
            out["vote_count.gte"] = "100"
    else:
        if raw.get("firstAirDateGte"):
            out["first_air_date.gte"] = str(raw["firstAirDateGte"]).strip()
        if raw.get("firstAirDateLte"):
            out["first_air_date.lte"] = str(raw["firstAirDateLte"]).strip()
        if sort_by == "vote_average.desc":
            out["vote_count.gte"] = "100"
    return out


def translate_seerr_request(
    path: str, params: dict[str, Any] | None = None
) -> tuple[str, dict[str, str], str]:
    """Map a Seerr-shaped GET request path/params to (tmdb_path, tmdb_params, mode)."""
    raw_params = dict(params or {})
    if path == "/api/v1/search":
        query = str(raw_params.get("query", "")).strip()
        page = str(raw_params.get("page", "1")).strip()
        if query.lower().startswith("imdb:") and _IMDB_RE.fullmatch(query[5:].strip()):
            imdb_id = query[5:].strip()
            return f"/find/{imdb_id}", {"external_source": "imdb_id", "language": "en-US"}, "find"
        return (
            "/search/multi",
            {
                "query": query,
                "page": page if page.isdigit() and 1 <= int(page) <= 500 else "1",
                "include_adult": "false",
                "language": "en-US",
            },
            "search",
        )
    if path == "/api/v1/genres/movie":
        return "/genre/movie/list", {"language": "en"}, "genres_list"
    if path == "/api/v1/discover/movies":
        return "/discover/movie", _map_discover_params(raw_params, media_type="movie"), "list_movie"
    if path == "/api/v1/discover/tv":
        return "/discover/tv", _map_discover_params(raw_params, media_type="tv"), "list_tv"
    if m := re.fullmatch(r"/api/v1/movie/([1-9][0-9]{0,9})", path):
        return (
            f"/movie/{m.group(1)}",
            {"append_to_response": "external_ids,videos", "language": "en-US"},
            "movie_detail",
        )
    if m := re.fullmatch(r"/api/v1/tv/([1-9][0-9]{0,9})", path):
        return (
            f"/tv/{m.group(1)}",
            {"append_to_response": "external_ids,videos", "language": "en-US"},
            "tv_detail",
        )
    if m := re.fullmatch(r"/api/v1/tv/([1-9][0-9]{0,9})/season/([0-9]{1,3})", path):
        if not _INT_ID_RE.fullmatch(m.group(1)) or not _SEASON_RE.fullmatch(m.group(2)):
            raise TmdbError("invalid_input")
        return f"/tv/{m.group(1)}/season/{m.group(2)}", {"language": "en-US"}, "tv_season"
    if m := re.fullmatch(r"/api/v1/(movie|tv)/([1-9][0-9]{0,9})/(recommendations|similar)", path):
        kind, tid, rel = m.groups()
        page = str(raw_params.get("page", "1")).strip()
        return (
            f"/{kind}/{tid}/{rel}",
            {
                "page": page if page.isdigit() and 1 <= int(page) <= 500 else "1",
                "language": "en-US",
            },
            "list_movie" if kind == "movie" else "list_tv",
        )
    raise TmdbError("invalid_input")


def normalize_seerr_response(mode: str, payload: Any) -> Any:
    """Convert a decoded TMDB JSON body into Seerr's camelCase structure."""
    if not isinstance(payload, dict):
        raise TmdbError("invalid_metadata")
    if mode == "find":
        movies = payload.get("movie_results")
        if not isinstance(movies, list):
            raise TmdbError("invalid_metadata")
        results = [
            item for row in movies if (item := _normalize_search_item(row, forced_type="movie"))
        ]
        return {"page": 1, "totalPages": 1, "totalResults": len(results), "results": results}
    if mode == "search":
        rows = payload.get("results")
        if not isinstance(rows, list):
            raise TmdbError("invalid_metadata")
        results = [item for row in rows if (item := _normalize_search_item(row))]
        return {
            "page": payload.get("page", 1),
            "totalPages": payload.get("total_pages", 1),
            "totalResults": payload.get("total_results", len(results)),
            "results": results,
        }
    if mode in {"list_movie", "list_tv"}:
        forced = "movie" if mode == "list_movie" else "tv"
        rows = payload.get("results")
        if not isinstance(rows, list):
            raise TmdbError("invalid_metadata")
        results = [
            item for row in rows if (item := _normalize_search_item(row, forced_type=forced))
        ]
        return {
            "page": payload.get("page", 1),
            "totalPages": payload.get("total_pages", 1),
            "totalResults": payload.get("total_results", len(results)),
            "results": results,
        }
    if mode == "genres_list":
        genres = payload.get("genres")
        if not isinstance(genres, list):
            raise TmdbError("invalid_metadata")
        return genres
    if mode == "movie_detail":
        return _normalize_movie_detail(payload)
    if mode == "tv_detail":
        return _normalize_tv_detail(payload)
    if mode == "tv_season":
        return _normalize_tv_season(payload)
    raise TmdbError("invalid_metadata")


async def _get_json(
    key: str,
    tmdb_path: str,
    params: dict[str, str],
    *,
    transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
    resolver: Resolver | None = None,
    max_bytes: int = _MAX_BYTES,
) -> Any:
    try:
        destination = await pin_destination(API_BASE, transport=transport, resolver=resolver)
    except OutboundError as error:
        raise TmdbError(error.code) from None
    auth_headers, auth_params = auth_for_key(key)
    headers = {
        "Accept": "application/json",
        "Host": destination.host_header,
        **auth_headers,
    }
    query = {**params, **auth_params}
    url = destination.base_url + tmdb_path
    try:
        async with client_scope(
            key="tmdb",
            sni_hostname=destination.sni_hostname,
            timeout=httpx.Timeout(10.0, connect=5.0),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        ) as client:
            async with client.stream(
                "GET",
                url,
                params=query,
                headers=headers,
                extensions={"sni_hostname": destination.sni_hostname},
            ) as response:
                status = response.status_code
                if status == 429:
                    raise TmdbError("rate_limited", http_status=status)
                if status in {401, 403}:
                    raise TmdbError("connection_rejected", http_status=status)
                if 300 <= status < 400:
                    raise TmdbError("redirect_rejected", http_status=status)
                if status == 404:
                    raise TmdbError("backend_item_missing", http_status=status)
                if status != 200:
                    raise TmdbError("backend_unavailable", http_status=status)
                body = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=65536):
                    if len(body) + len(chunk) > max_bytes:
                        raise TmdbError("invalid_metadata", http_status=status)
                    body.extend(chunk)
    except httpx.TimeoutException:
        raise TmdbError("transport_timeout") from None
    except httpx.HTTPError:
        raise TmdbError("transport_error") from None
    try:
        return json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        raise TmdbError("invalid_metadata") from None


async def fetch_seerr_compat(
    key: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    transport: httpx.AsyncBaseTransport | httpx.BaseTransport | None = None,
    resolver: Resolver | None = None,
    max_bytes: int = _MAX_BYTES,
) -> bytes:
    """Execute a Seerr-shaped catalog GET against TMDB and return JSON bytes."""
    if not key or not key.strip():
        raise TmdbError("disabled")
    tmdb_path, tmdb_params, mode = translate_seerr_request(path, params)
    payload = await _get_json(
        key,
        tmdb_path,
        tmdb_params,
        transport=transport,
        resolver=resolver,
        max_bytes=max_bytes,
    )
    normalized = normalize_seerr_response(mode, payload)
    return json.dumps(normalized).encode("utf-8")
