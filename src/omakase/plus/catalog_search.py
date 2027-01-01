"""Direct read-only AniList search with owner-scoped watch enrichment."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
import unicodedata
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any

import httpx
from cryptography.exceptions import InvalidTag

from omakase.plus import posters
from omakase.plus.library_search import (
    EXACT_MATCH,
    STARTS_WITH_MATCH,
    STRONG_MATCH,
    collapse_repeated_letters,
    score_card_match,
)
from omakase.plus.movies_store import require_user
from omakase.plus.outbound import OutboundError, pin_destination
from omakase.plus.secrets import read_secret
from omakase.plus.title_removal import removal_outcome
from omakase.plus.trailers import extract_anilist_trailer

_ENDPOINT = "https://graphql.anilist.co"
_ANIME_POSTER = re.compile(
    r"https://s4\.anilist\.co/file/anilistcdn/media/anime/cover/(?:medium|large)/"
    r"[A-Za-z0-9_-]{1,128}\.(?:jpg|jpeg|png|webp)"
)
_ANIME_BANNER = re.compile(
    r"https://s4\.anilist\.co/file/anilistcdn/media/anime/banner/"
    r"[A-Za-z0-9_-]{1,128}\.(?:jpg|jpeg|png|webp)"
)
_MAX_BYTES = 524288
_TIMEOUT = 12.0
_PAGE_SIZE = 25
_RESULTS = 2 * _PAGE_SIZE
_SUGGESTIONS = 8
_SEARCH_PAGES = {"best": "SEARCH_MATCH", "popular": "POPULARITY_DESC"}
_SEARCH_FRESH = 600.0
_SEARCH_STALE = 3600.0  # Only shown when AniList cannot be asked.
_DETAIL_FRESH = 60.0
_CACHE_ENTRIES = 128
_LONGEST_PAUSE = 900
_OUTAGES = frozenset({"rate_limited", "timeout", "transport_error", "unavailable"})
_LOG = logging.getLogger(__name__)
_MESSAGES = {
    "invalid_query": "Search with 2 to 120 characters.",
    "invalid_identity": "Choose a valid AniList anime identity.",
    "not_found": "This anime could not be found in AniList.",
    "invalid_response": "AniList returned an incompatible response.",
    "rate_limited": "AniList requested a pause. Try again after the displayed delay.",
    "unavailable": "AniList is temporarily unavailable.",
    "transport_error": "AniList could not be reached.",
    "timeout": "The AniList search timed out.",
    "authentication_failed": "AniList could not verify this connection. Reconnect it in Settings.",
}
_FIELDS = """id type title { english romaji native } seasonYear startDate { year }
format episodes status(version:2) description(asHtml:false) genres coverImage { large } bannerImage
trailer { id site } studios(isMain:true) { nodes { name } }"""
_PRIVATE = "mediaListEntry { mediaId userId status progress score(format:POINT_10_DECIMAL) }"


class PublicResults:
    """Public AniList answers that every viewer may share. Private fields never enter it."""

    def __init__(self, clock=time.monotonic) -> None:
        self._entries: OrderedDict = OrderedDict()
        self._clock = clock
        self._paused_until = 0.0

    def get(self, key, max_age: float) -> list[dict] | None:
        entry = self._entries.get(key)
        if entry is None or self._clock() - entry[0] >= max_age:
            return None
        self._entries.move_to_end(key)
        return entry[1]

    def put(self, key, rows: list[dict]) -> None:
        self._entries[key] = (self._clock(), deepcopy(rows))
        self._entries.move_to_end(key)
        while len(self._entries) > _CACHE_ENTRIES:
            self._entries.popitem(last=False)

    def pause(self, seconds: int | None) -> None:
        # Every account waits for this, so one odd answer must not stop search for hours.
        wait = min(seconds or 0, _LONGEST_PAUSE)
        self._paused_until = max(self._paused_until, self._clock() + wait)

    def paused_for(self) -> int:
        return max(0, math.ceil(self._paused_until - self._clock()))


_PUBLIC_CACHE = PublicResults()


def _cache_key(query: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", query).split()).casefold()


def _search_document(private: bool) -> str:
    """One request for both orders: the closest matches and the most popular ones."""
    pages = " ".join(
        f"{alias}: Page(page:1,perPage:{_PAGE_SIZE}){{"
        f"media(search:$search,type:ANIME,isAdult:false,sort:{sort}){{...result}}}}"
        for alias, sort in _SEARCH_PAGES.items()
    )
    viewer = "Viewer { id } " if private else ""
    return (
        f"query($search:String!){{ {viewer}{pages} }} "
        f"fragment result on Media {{ {_FIELDS} popularity synonyms {_PRIVATE if private else ''} }}"
    )


class CatalogSearchError(ValueError):
    def __init__(self, code: str, *, retry_after: int | None = None) -> None:
        self.code = code if code in _MESSAGES else "unavailable"
        self.detail, self.retry_after = _MESSAGES[self.code], retry_after
        self.status_code = {
            "invalid_query": 422,
            "invalid_identity": 422,
            "not_found": 404,
            "rate_limited": 429,
        }.get(self.code, 503)
        super().__init__(self.detail)


class _Plaintext(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts, self.suppressed = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "iframe", "object", "template"}:
            self.suppressed += 1
        elif tag in {"br", "p", "div", "li"} and not self.suppressed:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "iframe", "object", "template"} and self.suppressed:
            self.suppressed -= 1
        elif tag in {"p", "div", "li"} and not self.suppressed:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.suppressed:
            self.parts.append(data)


def _plain(value: Any, maximum: int = 20000) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > maximum:
        raise CatalogSearchError("invalid_response")
    parser = _Plaintext()
    parser.feed(value)
    parser.close()
    result = re.sub(r"<[^>]*>", "", "".join(parser.parts)).replace("<", "").replace(">", "")
    result = "\n".join(" ".join(line.split()) for line in result.splitlines()).strip()
    return re.sub(r"https?://\S+", "[link omitted]", result, flags=re.I)


def _id(value: Any) -> int:
    if type(value) is not int or not 0 < value <= 2147483647:
        raise CatalogSearchError("invalid_identity")
    return value


def _retry(value: str | None) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value) and int(value) <= 2147483647:
        return int(value)
    try:
        parsed = parsedate_to_datetime(value or "")
        if parsed.tzinfo is not None:
            return max(0, math.ceil((parsed - datetime.now(timezone.utc)).total_seconds()))
    except (ValueError, TypeError, OverflowError):
        pass
    return 60


_ARTICLE_PREFIX_RE = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)
_PUNCT_SPACE_RE = re.compile(r"[:'\u2019-]+")
_STOPWORDS = frozenset({"the", "and", "for", "with", "from", "season", "part"})


def _query_fallbacks(query: str) -> list[str]:
    """Build at most two bounded spelling/punctuation recovery queries."""
    cleaned = " ".join(query.split()).strip()
    if len(cleaned) < 2:
        return []
    candidates: list[str] = []
    seen = {cleaned.casefold()}

    def _add(candidate: str) -> None:
        normalized = " ".join(candidate.split()).strip()
        key = normalized.casefold()
        if len(normalized) >= 2 and key not in seen:
            seen.add(key)
            candidates.append(normalized)

    collapsed = collapse_repeated_letters(cleaned)
    _add(collapsed)
    punct_free = " ".join(_PUNCT_SPACE_RE.sub(" ", cleaned).split())
    stripped = _ARTICLE_PREFIX_RE.sub("", punct_free).strip()
    _add(stripped)
    _add(collapse_repeated_letters(stripped))

    words = [
        word
        for word in re.findall(r"[A-Za-z0-9]{4,}", punct_free)
        if word.casefold() not in _STOPWORDS
    ]
    if len(cleaned.split()) > 1 and words:
        longest = max(words, key=len)
        _add(collapse_repeated_letters(longest))

    return candidates[:2]


def _ranked(query: str, cards: list[dict]) -> list[dict]:
    """How well the title, an alias or a synonym matches, then how popular the show is."""

    def key(item):
        position, card = item
        score = score_card_match(query, card)
        tier = 3 if score >= EXACT_MATCH else 2 if score >= STRONG_MATCH else 1 if score else 0
        # Starting with the query counts for more, but not against a far better known show.
        weight = 3 if tier == 2 and score >= STARTS_WITH_MATCH else 1
        return -tier, -card.get("popularity", 0) * weight, position

    return [card for _, card in sorted(enumerate(cards), key=key)]


def _ranking_fields(raw: dict) -> dict:
    """Optional search-only fields. A bad value here never costs the row."""
    popularity, synonyms = raw.get("popularity"), raw.get("synonyms")
    cleaned = [
        _plain(value, 200)
        for value in (synonyms[:30] if isinstance(synonyms, list) else ())
        if isinstance(value, str) and len(value) <= 200
    ]
    return {
        "popularity": popularity if type(popularity) is int and popularity > 0 else 0,
        "synonyms": [value for value in cleaned if value],
    }


class AnimeCatalogSearch:
    def __init__(
        self, db, user_id: int, transport=None, cache: PublicResults | None = None
    ) -> None:
        require_user(db, user_id)
        self.db, self.user_id, self._transport = db, user_id, transport
        # Production shares one set of public results between all viewers. Injected
        # fixtures get their own, unless a cache is handed in.
        if cache is None:
            cache = _PUBLIC_CACHE if transport is None else PublicResults()
        self._public = cache

    def _token(self) -> str | None:
        try:
            token = read_secret(self.db, self.user_id, "anilist_oauth_token")
        except (InvalidTag, ValueError):
            return None
        if (
            token
            and isinstance(token, str)
            and len(token) <= 4096
            and all(33 <= ord(char) <= 126 for char in token)
        ):
            return token
        return None

    async def _request(self, query: str, variables: dict, token: str | None) -> dict:
        async def fetch():
            try:
                destination = await pin_destination(_ENDPOINT, transport=self._transport)
            except OutboundError:
                raise CatalogSearchError("transport_error") from None
            headers = {"Accept": "application/json", "Host": destination.host_header}
            if token:
                headers["Authorization"] = "Bearer " + token
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(8, connect=3),
                    trust_env=False,
                    follow_redirects=False,
                    transport=self._transport,
                ) as client:
                    async with client.stream(
                        "POST",
                        destination.base_url,
                        headers=headers,
                        json={"query": query, "variables": variables},
                        extensions={"sni_hostname": destination.sni_hostname},
                    ) as response:
                        if response.status_code == 429:
                            raise CatalogSearchError(
                                "rate_limited",
                                retry_after=_retry(response.headers.get("Retry-After")),
                            )
                        if response.status_code in {401, 403}:
                            raise CatalogSearchError(
                                "authentication_failed" if token else "unavailable"
                            )
                        if response.status_code != 200:
                            raise CatalogSearchError("unavailable")
                        body = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=16384):
                            if len(body) + len(chunk) > _MAX_BYTES:
                                raise CatalogSearchError("invalid_response")
                            body.extend(chunk)
                try:
                    payload = json.loads(body)
                except (ValueError, UnicodeError, RecursionError):
                    raise CatalogSearchError("invalid_response") from None
                if not isinstance(payload, dict):
                    raise CatalogSearchError("invalid_response")
                errors = payload.get("errors") or []
                if not isinstance(errors, list) or len(errors) > 20:
                    raise CatalogSearchError("invalid_response")
                codes = {
                    item.get("status")
                    for item in errors
                    if isinstance(item, dict) and type(item.get("status")) is int
                }
                if 429 in codes:
                    raise CatalogSearchError(
                        "rate_limited", retry_after=_retry(response.headers.get("Retry-After"))
                    )
                if not isinstance(payload.get("data"), dict):
                    if token and codes & {401, 403}:
                        raise CatalogSearchError("authentication_failed")
                    raise CatalogSearchError("invalid_response")
                data = dict(payload["data"])
                if errors:
                    # Partial metadata is useful, but failed private fields must
                    # never be promoted to authenticated viewing evidence.
                    data["Viewer"] = None
                return data
            except httpx.TimeoutException:
                raise CatalogSearchError("timeout") from None
            except httpx.HTTPError:
                raise CatalogSearchError("transport_error") from None

        try:
            return await asyncio.wait_for(fetch(), timeout=_TIMEOUT)
        except asyncio.TimeoutError:
            raise CatalogSearchError("timeout") from None

    def _metadata(self, raw: Any, expected: int | None = None) -> dict:
        if not isinstance(raw, dict):
            raise CatalogSearchError("not_found" if raw is None else "invalid_response")
        media_id = _id(raw.get("id"))
        if (expected is not None and media_id != expected) or raw.get("type", "ANIME") != "ANIME":
            raise CatalogSearchError("invalid_response")
        title = raw.get("title")
        if not isinstance(title, dict):
            raise CatalogSearchError("invalid_response")
        name = next(
            (
                _plain(title.get(key), 300)
                for key in ("english", "romaji", "native")
                if title.get(key)
            ),
            "",
        )
        if not name:
            raise CatalogSearchError("invalid_response")
        aliases: list[str] = []
        for key in ("english", "romaji", "native"):
            val = title.get(key)
            if val:
                cleaned = _plain(val, 300)
                if cleaned and cleaned not in aliases:
                    aliases.append(cleaned)
        start_date = raw.get("startDate")
        if start_date is not None and not isinstance(start_date, dict):
            raise CatalogSearchError("invalid_response")
        year = raw.get("seasonYear") or (start_date or {}).get("year")
        if year is not None and (type(year) is not int or not 1870 <= year <= 2200):
            raise CatalogSearchError("invalid_response")
        episodes = raw.get("episodes")
        if episodes is not None and (type(episodes) is not int or not 0 < episodes <= 100000):
            raise CatalogSearchError("invalid_response")
        genres = raw.get("genres") or []
        if not isinstance(genres, list) or len(genres) > 40:
            raise CatalogSearchError("invalid_response")
        genres = [_plain(value, 100) for value in genres]
        studio = None
        studios = raw.get("studios") or {}
        if (
            not isinstance(studios, dict)
            or not isinstance(studios.get("nodes", []), list)
            or len(studios.get("nodes", [])) > 20
        ):
            raise CatalogSearchError("invalid_response")
        for row in studios.get("nodes", []):
            if isinstance(row, dict) and row.get("name"):
                studio = _plain(row["name"], 200)
                break
        cover = raw.get("coverImage")
        poster = cover.get("large") if isinstance(cover, dict) else None
        posters.remember_artwork_url(media_id, "poster", poster)
        banner = raw.get("bannerImage")
        posters.remember_artwork_url(media_id, "banner", banner)
        return {
            "id": media_id,
            "anilist_id": media_id,
            "title": name,
            "aliases": aliases,
            "year": year,
            "format": _plain(raw.get("format"), 30) or None,
            "episode_total": episodes,
            "description": _plain(raw.get("description")),
            "genres": genres,
            "status": _plain(raw.get("status"), 40) or None,
            "studio": studio,
            "trailer": extract_anilist_trailer(raw.get("trailer")),
            "poster_url": f"/plus/media/{media_id}/poster",
            "catalog_poster_url": poster
            if isinstance(poster, str) and _ANIME_POSTER.fullmatch(poster)
            else None,
            "catalog_backdrop_url": banner
            if isinstance(banner, str) and _ANIME_BANNER.fullmatch(banner)
            else None,
            "url": f"/plus/catalog/anime/{media_id}",
        }

    def _enrich(self, metadata: dict, entry: Any = None, viewer: Any = None) -> dict:
        card = deepcopy(metadata)
        card.update(
            watch_status="unknown",
            progress=None,
            rating=None,
            history_source=None,
            rating_source=None,
        )
        if (
            isinstance(entry, dict)
            and isinstance(viewer, dict)
            and type(viewer.get("id")) is int
            and type(entry.get("userId")) is int
            and type(entry.get("mediaId")) is int
            and entry.get("userId") == viewer["id"]
            and entry.get("mediaId") == card["id"]
        ):
            status = {
                "CURRENT": "watching",
                "COMPLETED": "completed",
                "PLANNING": "planned",
                "DROPPED": "dropped",
                "PAUSED": "paused",
                "REPEATING": "rewatching",
            }.get(entry.get("status"))
            if status:
                card.update(watch_status=status, history_source="anilist")
            progress = entry.get("progress")
            if type(progress) is int and 0 <= progress <= 100000:
                card["progress"] = progress
            score = entry.get("score")
            if type(score) in {int, float} and math.isfinite(score) and 0 < score <= 10:
                card.update(rating=float(score), rating_source="anilist")
        monitor = self.db.execute(
            "SELECT id,active FROM media_monitors WHERE user_id=? AND anilist_id=?",
            (self.user_id, card["id"]),
        ).fetchone()
        removal = (
            self.db.execute(
                "SELECT id,status FROM media_title_removals WHERE monitor_id=? AND user_id=? ORDER BY id DESC LIMIT 1",
                (monitor["id"], self.user_id),
            ).fetchone()
            if monitor
            else None
        )
        library_status = ("tracking" if monitor["active"] else "paused") if monitor else None
        if removal:
            library_status = "removing"
            if removal["status"] == "complete":
                library_status = "removed"
                card["removal_label"] = removal_outcome(self.db, removal["id"])["label"]
        card.update(
            library_id=monitor["id"] if monitor else None,
            library_status=library_status,
            library_present=bool(monitor and not removal),
        )
        local = self.db.execute(
            "SELECT * FROM watch_entries WHERE user_id=? AND anilist_id=? ORDER BY updated_at DESC,id DESC LIMIT 1",
            (self.user_id, card["id"]),
        ).fetchone()
        if local and (
            local["last_source"] != "migration"
            or local["progress_episodes"] > 0
            or local["status"] == "completed"
        ):
            card.update(
                watch_status=local["status"],
                progress=local["progress_episodes"],
                history_source=local["last_source"],
            )
            if local["episode_total"]:
                card["episode_total"] = local["episode_total"]
        score = self.db.execute(
            "SELECT event.score_ten FROM watch_events event JOIN watch_entries entry ON entry.id=event.watch_entry_id "
            "WHERE event.user_id=? AND entry.user_id=? AND entry.anilist_id=? AND event.disposition='accepted' "
            "AND event.score_ten IS NOT NULL ORDER BY event.observed_at DESC,event.id DESC LIMIT 1",
            (self.user_id, self.user_id, card["id"]),
        ).fetchone()
        if score:
            card.update(rating=score["score_ten"], rating_source="manual")
        planned = self.db.execute(
            "SELECT status FROM anilist_plannings WHERE user_id=? AND anilist_id=? ORDER BY id DESC LIMIT 1",
            (self.user_id, card["id"]),
        ).fetchone()
        if planned:
            mapped = {
                "CURRENT": "watching",
                "COMPLETED": "completed",
                "PLANNING": "planned",
                "DROPPED": "dropped",
                "PAUSED": "paused",
                "REPEATING": "rewatching",
            }.get(str(planned["status"] or "").upper())
            if mapped and (
                card["watch_status"] == "unknown" or mapped in {"planned", "paused", "dropped"}
            ):
                card["watch_status"] = mapped
                if card["history_source"] is None:
                    card["history_source"] = "local"
        return card

    def _from_cache(self, rows: list[dict]) -> list[dict]:
        """Cached public rows with this viewer's own library and watch state."""
        for row in rows:
            posters.remember_artwork_url(row["id"], "poster", row.get("catalog_poster_url"))
            posters.remember_artwork_url(row["id"], "banner", row.get("catalog_backdrop_url"))
        return [self._enrich(row) for row in rows]

    async def _ask(self, query: str, token: str | None) -> dict:
        wait = self._public.paused_for()
        if wait:
            raise CatalogSearchError("rate_limited", retry_after=wait)
        try:
            return await self._request(
                _search_document(token is not None), {"search": query}, token
            )
        except CatalogSearchError as error:
            if error.code == "rate_limited":
                self._public.pause(error.retry_after)
            raise

    async def _page(self, query: str, *, suggestions: bool, cached_only: bool) -> list[dict]:
        """One query's matches, from AniList or from the shared public results."""
        key = ("search", _cache_key(query))
        # Suggestions never use the token, so typing is answered from the cache.
        token = None if suggestions or cached_only else self._token()
        if cached_only or token is None:
            rows = self._public.get(key, _SEARCH_STALE if cached_only else _SEARCH_FRESH)
            if rows is not None:
                return self._from_cache(rows)
            if cached_only:
                raise CatalogSearchError("not_found")
        try:
            data = await self._ask(query, token)
        except CatalogSearchError as error:
            rows = self._public.get(key, _SEARCH_STALE) if error.code in _OUTAGES else None
            if rows is None:
                raise
            return self._from_cache(rows)
        found, answered = [], 0
        for alias in _SEARCH_PAGES:
            page = data.get(alias)
            if page is None:
                continue
            media = page.get("media") if isinstance(page, dict) else None
            if not isinstance(media, list) or len(media) > _PAGE_SIZE:
                raise CatalogSearchError("invalid_response")
            answered += 1
            found.extend(media)
        if not answered:
            raise CatalogSearchError("invalid_response")
        public, cards, seen, malformed = [], [], set(), False
        for raw in found:
            try:
                metadata = self._metadata(raw)
                metadata.update(_ranking_fields(raw))
            except (CatalogSearchError, TypeError, ValueError):
                malformed = True
                _LOG.debug("Anime search left out one malformed AniList row")
                continue
            if metadata["id"] in seen:
                continue
            seen.add(metadata["id"])
            public.append(metadata)
            cards.append(self._keep(metadata, raw, data, token))
        if malformed and not public:
            raise CatalogSearchError("invalid_response")
        if answered == len(_SEARCH_PAGES):
            self._public.put(key, public)
        return cards

    def _keep(self, metadata: dict, raw: dict, data: dict, token: str | None) -> dict:
        from omakase.plus.anime_synopsis import store_synopsis

        store_synopsis(self.db, metadata["id"], metadata["description"])
        return self._enrich(
            metadata,
            raw.get("mediaListEntry") if token else None,
            data.get("Viewer") if token else None,
        )

    async def search(self, q: str, *, suggestions: bool = False) -> list[dict]:
        """Up to 50 matches, best first. ``suggestions`` is the short, tokenless form."""
        return await self._search(q, suggestions=suggestions, cached_only=False)

    async def cached(self, q: str, *, suggestions: bool = False) -> list[dict]:
        """The same from public results only, for while AniList asks for a pause."""
        return await self._search(q, suggestions=suggestions, cached_only=True)

    async def _search(self, q: str, *, suggestions: bool, cached_only: bool) -> list[dict]:
        if (
            not isinstance(q, str)
            or not 2 <= len(q.strip()) <= 120
            or any(ord(char) < 32 for char in q)
        ):
            raise CatalogSearchError("invalid_query")
        query_text = q.strip()
        options = {"suggestions": suggestions, "cached_only": cached_only}
        cards = await self._page(query_text, **options)
        limit = _SUGGESTIONS if suggestions else _RESULTS

        def _best(rows: list[dict]) -> float:
            return max((score_card_match(query_text, card) for card in rows), default=0.0)

        max_score = _best(cards)
        collapsed = collapse_repeated_letters(query_text)
        needs_fallback = (
            not cards
            or max_score < 0.72
            or (
                collapsed.casefold() != query_text.casefold() and max_score < 1.0 and len(cards) < 8
            )
        )
        merged: dict[int, dict] = {card["id"]: card for card in cards}
        if needs_fallback:
            # Suggestions try one other spelling, so that typing stays cheap.
            for variant in _query_fallbacks(query_text)[: 1 if suggestions else 2]:
                try:
                    variant_cards = await self._page(variant, **options)
                except CatalogSearchError:
                    break
                for card in variant_cards:
                    merged.setdefault(card["id"], card)
                if variant_cards and _best(variant_cards) >= 0.72:
                    if collapsed.casefold() == variant.casefold() or len(merged) >= 8:
                        break
        return _ranked(query_text, list(merged.values()))[:limit]

    async def detail(self, media_id: int) -> dict:
        media_id = _id(media_id)
        token = self._token()
        key = ("detail", media_id)
        if token is None:
            rows = self._public.get(key, _DETAIL_FRESH)
            if rows is not None:
                return self._enrich(rows[0])
        document = (
            "query($id:Int!){ "
            + ("Viewer { id }" if token else "")
            + " Media(id:$id,type:ANIME){"
            + _FIELDS
            + (_PRIVATE if token else "")
            + "}}"
        )
        data = await self._request(document, {"id": media_id}, token)
        raw = data.get("Media")
        metadata = self._metadata(raw, media_id)
        card = self._keep(metadata, raw, data, token)
        if token is None:
            self._public.put(key, [metadata])
        return card
