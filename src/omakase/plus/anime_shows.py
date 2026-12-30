"""Anime that the TV catalog lists as well, and the AniList titles it is made of.

TMDB keeps anime among the TV shows, one entry for all seasons. AniList has one entry for
each season, and that is what the Anime library works with.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import Collection, Iterable
from datetime import date, timedelta

import httpx
from fastapi.concurrency import run_in_threadpool

from omakase.plus import direct

_ANIMATION = 16  # TMDB genre
_LANGUAGES = frozenset({"ja", "zh", "cn", "ko"})
_SERIES = frozenset({"TV", "TV_SHORT", "ONA"})
_NOT_LETTERS = re.compile(r"[\W_]+")
_YEAR = re.compile(r"\((?:19|20)\d\d\)\s*$")  # "Hunter x Hunter (2011)" on AniList

# Web premieres and preview screenings put the two catalogs some weeks apart.
_PREMIERE = timedelta(days=60)
_TIME_ZONES = timedelta(days=2)
_TIMEOUT = 20
_MOST_TITLES = 30

_SEARCH = f"""query ($search: String!) {{ Page(page: 1, perPage: 25) {{
  media(search: $search, type: ANIME, isAdult: false) {{ {direct.MEDIA_FIELDS} }} }} }}"""
_BY_ID = f"""query ($ids: [Int]) {{ Page(page: 1, perPage: 25) {{
  media(id_in: $ids, type: ANIME) {{ {direct.MEDIA_FIELDS} }} }} }}"""


class AniListUnavailable(ValueError):
    """AniList could not say which titles a show is made of."""


def looks_like_anime(genres: object, language: object) -> bool:
    """Whether a TMDB show is animation from Japan, China or Korea, as on AniList."""
    ids = {
        genre.get("id") if isinstance(genre, dict) else genre
        for genre in (genres if isinstance(genres, list) else ())
    }
    return _ANIMATION in ids and language in _LANGUAGES


def _key(title: object) -> str:
    # NFKD takes accents apart, and the letters stay: Shippūden is Shippuden.
    name = _YEAR.sub("", unicodedata.normalize("NFKD", str(title or "")).replace("×", "x"))
    return _NOT_LETTERS.sub("", name.casefold())


def _keys(titles: Iterable[object]) -> set[str]:
    return {key for title in titles if (key := _key(title))}


def without_twins(shows: list[dict], anime: list[dict], keep: Collection[object]) -> list[dict]:
    """TV results without the anime that is among the anime results already.

    ``keep`` holds the IDs of shows that are in the TV library: those stay findable there.
    """
    names = _keys(
        title
        for card in anime
        for title in (card["title"], *(card.get("aliases") or ()), *(card.get("synonyms") or ()))
    )
    return [
        card
        for card in shows
        if not card.get("anime")
        or card["id"] in keep
        or not names & _keys((card["title"], *(card.get("aliases") or ())))
    ]


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _started(media: dict) -> date | None:
    start = media.get("startDate") or {}
    try:
        return date(start["year"], start.get("month") or 1, start.get("day") or 1)
    except (KeyError, TypeError, ValueError):
        return None


def _rows(query: str, variables: dict) -> list[dict]:
    try:
        data = direct._post(query, variables)
        return [
            row
            for row in data["data"]["Page"]["media"]
            if isinstance(row, dict) and type(row.get("id")) is int
        ]
    except (ValueError, KeyError, TypeError, httpx.HTTPError) as error:
        raise AniListUnavailable("AniList did not answer.") from error


def _apart(show: dict, media: dict) -> timedelta | None:
    """How far apart both catalogs put the start. None when that makes them two shows."""
    first, started = _day(show.get("first_air_date")), _started(media)
    if first is None or started is None:
        # Nothing has aired yet, and often only one catalog knows the day already.
        upcoming = not show.get("last_air_date") and media.get("status") == "NOT_YET_RELEASED"
        return _PREMIERE if upcoming else None
    if not media["startDate"].get("month"):
        return _PREMIERE if started.year == first.year else None
    return gap if (gap := abs(started - first)) <= _PREMIERE else None


def _first_season(show: dict, known: dict[int, dict]) -> dict | None:
    """The AniList title with this show's name that began when the show began."""
    titles = list(dict.fromkeys(filter(None, (show.get("original_name"), show.get("title")))))
    names = _keys(titles)
    for title in titles:
        for media in _rows(_SEARCH, {"search": title}):
            known.setdefault(media["id"], media)
        found = [
            (apart, media["id"])
            for media in known.values()
            if media.get("format") in _SERIES
            and names & _keys(direct._canonical_titles(media))
            and (apart := _apart(show, media)) is not None
        ]
        if found:
            return known[min(found)[1]]
    return None


def _seasons(show: dict) -> tuple[int, ...]:
    last = _day(show.get("last_air_date")) or _day(show.get("first_air_date"))
    known: dict[int, dict] = {}
    root = _first_season(show, known)
    if root is None:
        return ()
    found, waiting, seen = [], [root], {root["id"]}
    while waiting:
        media = waiting.pop(0)
        if media.get("format") in _SERIES:
            found.append(media)
        # The story can go on in a film before the next season, so films are followed too.
        after = [
            node["id"]
            for edge in (media.get("relations") or {}).get("edges") or ()
            if isinstance(edge, dict)
            and edge.get("relationType") == "SEQUEL"
            and isinstance(node := edge.get("node"), dict)
            and type(node.get("id")) is int
            and node["id"] not in seen
        ][: _MOST_TITLES - len(seen)]
        seen.update(after)
        if missing := [media_id for media_id in after if media_id not in known]:
            known.update((row["id"], row) for row in _rows(_BY_ID, {"ids": missing}))
        # What began after the show's last episode is another show, like Shippuden to Naruto.
        waiting += [
            known[media_id]
            for media_id in after
            if media_id in known
            and known[media_id].get("status") != "NOT_YET_RELEASED"
            and last is not None
            and (started := _started(known[media_id])) is not None
            and started <= last + _TIME_ZONES
        ]
    for media in found:
        direct.remember_media(media)
    found.sort(key=lambda media: _started(media) or date.max)
    return tuple(media["id"] for media in found)


async def seasons(show: dict) -> tuple[int, ...]:
    """The AniList IDs of a TV show in order. Empty when AniList does not have the show."""
    try:
        async with asyncio.timeout(_TIMEOUT):
            return await run_in_threadpool(_seasons, show)
    except TimeoutError:
        raise AniListUnavailable("AniList did not answer in time.") from None
