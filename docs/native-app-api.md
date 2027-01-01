# Native app interface

This is the server interface used by the Apple TV and iPhone apps. An Android TV or
Android phone app uses the same one. It was written from the server code and the
working Apple clients. Real answers are in `contracts/native-app/`.

The path says `native-tv-test` for historical reasons. It is the interface in use.

## Turn it on

| Setting | Value | Needed for |
|---|---|---|
| `OMAKASE_PLUS_PRIVATE` | true | Everything. A private server only. |
| `OMAKASE_PLUS_WEB_PLAYER_ENABLED` | true | Everything. |
| `OMAKASE_NATIVE_TV_TEST` | `1` | Everything. |
| `OMAKASE_NATIVE_TV_ORIGIN` | the HTTPS address | Everything. |
| `OMAKASE_NATIVE_TV_LIBRARY` | `1` | Pairing and the library. |
| `OMAKASE_NATIVE_TV_HLS` | `1` | Optional. HLS for some Plex MKV files. |
| `OMAKASE_NATIVE_TV_PLEX_HLS` | `1` | Optional. HLS with Plex files that need conversion. |
| `OMAKASE_NATIVE_TV_INDEXED_CAPTIONS` | `1` | Optional. Text subtitles on that Plex HLS path. |

When a needed setting is off, the answer is 404.

## Server address

- HTTPS only. No user name or password, no path other than `/`, no query, no fragment.
- The app must use the same scheme, host and port as `OMAKASE_NATIVE_TV_ORIGIN`.
  Any other address gets 404. A reverse proxy must pass the scheme and host on.
- Do not follow redirects. The Apple apps refuse them.

Below, paths are relative to `{origin}/plus/api/native-tv-test/v1/library`.
`media/...` playback files and `direct/...` are one level up, under
`{origin}/plus/api/native-tv-test/v1`.

## Headers and tokens

| Token | Where it goes | Lifetime |
|---|---|---|
| Device token (43 characters) | `Authorization: Bearer <token>` on every library call | 30 days, moved forward while in use |
| Media token (43 characters) | Cookie `omakase_tv_test_media=<token>` on HLS and MP4 requests | The playback pass |
| Media token in `media_url` | Already in the path of a direct file | The playback pass |

- POST bodies are JSON and at most 2048 bytes. A larger body gets 413.
- Bearer calls need no CSRF token. Answers are sent with `Cache-Control: no-store`.
- Keep the device token in protected storage. Never log it, the media token or `media_url`.
- Send tokens only to your own server. Never to an artwork host.

## Errors

The body is `{"detail": "..."}` (see `error.json`). For a body that fails validation,
`detail` is a list instead.

| Code | Meaning | What the app does |
|---|---|---|
| 400 | Body or field missing or wrong | Fix the request |
| 401 | The device link ended | See "When the link ends" |
| 403 `viewer_plex_required` | The viewer must connect Plex | Ask them to do it on the web |
| 404 | Off, unknown, or the pass is gone | Go back, or reopen the title once |
| 409 | The saved position or the copy changed | See "Save the position" and "Play" |
| 413 | Body too large | Fix the request |
| 415 | This copy cannot be played this way | See "What fits Android" |
| 422 | A value is not allowed | Fix the request |
| 429 | Too many requests | Wait `Retry-After` seconds when it is sent |
| 502, 503, 504 | Plex, Real-Debrid or the server cannot do it now | Let the viewer try again |

Show your own text. Several server messages say "Apple TV" for every device. The only
`detail` value an app should compare is `viewer_plex_required`.

## Pairing

1. `POST device?kind=android-tv` or `?kind=android-phone` (`device-begin.json`).
   Always send `kind`. Without it the server assumes `apple-tv`. Other values get 422.
2. The answer has `device_token`, `user_code` (`XXXX-XXXX`) and `expires_in` (300).
3. Show the code and the address `{origin}/plus/native-tv-library?code=XXXX-XXXX`.
   A TV shows it as a QR code. A phone opens it in the browser.
4. The person signs in on the web and approves the device.
5. Meanwhile, `GET device` with the Bearer token every 5 seconds.

| Answer to `GET device` | Meaning |
|---|---|
| 202 `{"pending": true}` (`device-pending.json`) | Not approved yet. Keep asking. |
| 200 `{"expires_in": N}` (`device-linked.json`) | Linked. N is seconds, at most 2592000. |
| 401 | The code expired, or the device was removed. Start again. |
| Network error, 502, 503, 504 | Keep asking until the 300 seconds are over. |

Limits:

- A code works once, for 5 minutes.
- 12 new codes a minute per network address, and 32 waiting codes on the server.
  Beyond that: 429 with `Retry-After: 60`.
- 5 linked devices per account. A sixth approval fails on the web page until one is removed.

### When the link ends

- Each use moves the 30 days forward. The iPhone app calls `GET device` every 6 hours to
  learn the new end.
- The link also ends when the browser sign-in that approved it ends, for example on sign
  out, or when the person removes the device on the Devices page.
- After a 401, check `GET profile` and `GET device` once before you delete the token.

### Unlink

`POST unlink` answers `{"unlinked": true}`. It is safe to repeat.

## Profile and libraries

| Call | Answer |
|---|---|
| `GET profile` (`profile.json`) | `id`, `name`, `has_avatar` |
| `GET profile/avatar` | The picture, or 404 |
| `GET libraries` | `items`: `id`, `name`, `kind` |

To use a shared household library, add `?library_id=<id>` to library calls. An unknown
id gets 404. For a shared library, For You, search, requests, tracking, `watchlist/all`
and removing from the watchlist get 404, cloud files get 403, and `GET watchlist` is empty.

## Browse

`GET catalog?kind=anime|movie|tv|cloud` (`catalog-anime.json`, `catalog-movie.json`,
`catalog-tv.json`)

| Query | Values |
|---|---|
| `view` | `collection` (default), `watching`, `watched`, `watchlist` |
| `q` | Search text, at most 100 characters |
| `offset` | Use the `next_offset` of the last answer. `null` means the end. |

Answer: `items`, `next_offset`, `continue_watching` (first page, no search), `featured`
(one item or `null`), `featured_recent`. A cloud answer has only `items` and
`next_offset`. 503 means the library check took too long.

Item fields. A field is missing when it has no meaning for that list.

| Field | Type | Notes |
|---|---|---|
| `id`, `title`, `note` | string | Always present |
| `watch_path` | string or null | What to play. Anime lists send `null`. |
| `featured_path`, `featured_episode` | string, number, or null | Next thing to play. Use it for anime. |
| `artwork_id` | string | Anime. Use with `artwork/...` |
| `poster_url`, `backdrop_url` | string or null | Movies and TV, full HTTPS address |
| `episode_artwork` | string or null | Relative path |
| `watchlist_artwork` | true | Use `watchlist/{id}/poster` |
| `progress` | 0 to 1, or null | |
| `watching`, `watch_status`, `rating` | boolean, string, number or null | |
| `year`, `genres`, `summary` | number, list, string, or null | |
| `anilist_id`, `tmdb_id`, `progress_episodes`, `episode_total` | number or null | |
| `is_folder` | boolean | Cloud files. `watch_path` is `null` for a folder. |

`GET episodes?kind=anime|tv|cloud&title_id=<id>` (`episodes.json`, `episodes-anime.json`).
Optional `offset` and `season` (0 to 999). `title_id` is the item `id`; for cloud, a
folder id.

| Field | Notes |
|---|---|
| `items[].id`, `title`, `note`, `watch_path`, `watched` | `watch_path` is `null` when it cannot play |
| `items[].progress` | Anime |
| `items[].summary`, `duration_seconds`, `episode_artwork` | May be missing or `null` |
| `items[].availability` | `"partial"` on some TV episodes |
| `next_offset` | Next page |
| `title_summary` | Sometimes, for the whole title |
| `seasons`, `season_count`, `active_season` | TV. A season has `season_number`, `name`, `episode_count`, `watched_count`, `playable_count` |
| `availability` | TV, when some seasons could not be checked: `state`, `seasons`, `retry_offset` |

`GET details?path=<watch_path>` (`details.json`): `title`, `episode_title`,
`episode_number`, `note`, `summary`, `artwork` (relative path or null). 404 means no
extra text, not that playback fails. TV episodes get it only when Plex has them.

## Artwork

| Path or value | What it is |
|---|---|
| `artwork/{title_id}/poster` or `banner` | Anime |
| `episode-artwork/{anime or tv}/{title_id}/{season}/{episode}` | Episode still |
| `watchlist/{title_id}/poster` | Saved anime |
| `https://image.tmdb.org/t/p/...` | Load directly, without any token |

Relative paths need the Bearer token. The Apple apps also allow
`s4.anilist.co` and `s.anilist.co` under `/file/anilistcdn/`. 404 means no picture.

## Home and Edit home

`GET home` (`home.json`). 503 means try again.

| Field | Notes |
|---|---|
| `banner`, `banner_choices` | Featured cards |
| `rows[]` | `id`, `label`, `kind`, `domain`, `count`, `cards` |
| `layout` | `rows[]` (`id`, `label`, `description`, `kind`, `hidden`, `position`, `first`, `last`), `spotlight_domain`, `updated_at` |
| `addable` | Rows that can be added: `id`, `label`, `description` |
| `hidden` | Cards hidden per row |
| `empty` | Nothing to show |

A card has `domain` (`anime`, `movie`, `tv`), `title`, `title_id`, `subtitle`,
`progress` (`percent`, `position_seconds`, `duration_seconds`, `minutes_left`,
`remaining_label`), `play_url`, `play_label`, `play_action`, `artwork` and often
`summary`, `genres`, `watch_status`, `rating`, `year`.

- `play_url` is a web address. Drop the query and use the path as `watch_path`.
  Accept only `/plus/watch/{id}/{episode}`, `/plus/watch/title/movie/tt...` and
  `/plus/watch/title/tv/{id}/{season}/{episode}`.
- Use `artwork.landscape`, `artwork.poster` and `episode_artwork`. Do not use
  `artwork.banner` or `detail_url`: they are web addresses.

Edit home: `POST home/layout`.

| Body | Effect |
|---|---|
| `{"action": "move-up", "target": "<row id>"}` | Also `move-down`, `add`, `remove` |
| `{"action": "reset", "target": ""}` | Default layout |
| `{"action": "spotlight", "target": "anime"}` | `anime`, `movie`, `tv` or `auto` |
| `{"rows": [{"id": "...", "hidden": false}], "spotlight_domain": null}` | Save the whole order |

The answer is `{"layout": ...}` in a shorter shape than `home`. Read `home` again after an
edit. A wrong edit gets 400 or 422.

Hide one Continue Watching card: `POST home/continue/hide` with
`{"domain": "anime|movie|tv|cloud", "card_id": "<card id>"}`. Answer `{"ok": true}`.

## Watchlist, tracking and requests

Personal library only.

| Call | Notes |
|---|---|
| `GET watchlist` | Up to 8 saved anime: `id`, `title`, `note`, `summary`, `watchlist_artwork` |
| `GET watchlist/all` | All kinds, in the shape of a For You page |
| `POST watchlist/remove` | `{"kind": "anime|movie|tv", "id": "..."}`. Answer `status`, `removed` |
| `GET for-you?category=anime|tv|movies` | Recommendations |
| `GET catalog-search?q=...` | Search, at most 120 characters |
| `POST for-you/request` | `{"kind": "anime|movie|tv", "title_id": "..."}`, no other fields |
| `POST for-you/request/check` | Same body. Checks again |
| `GET requests` | `categories[]`: `key`, `title`, `requests` |
| `POST track` | Save watch status, progress or rating |

A For You or search page is `category`, `rows[]` (`key`, `title`, `cards`), `requests`,
`warnings[]` (`kind`, `label`, `detail`). A card has `id`, `kind`, `title`,
`poster_url`, `backdrop_url`, `summary`, `request`, `can_request`, `year`, `format`, `episodes`,
`score`, `score_label`, `genres`, `airing`, `trailer_id`, `tmdb_id`, `owned`, `saved`,
`watch_status`. Most can be `null`.

A request status has `stage`, `stage_label`, `state`, `label`, `detail`, `stages[]`
(`stage`, `label`, `state`, `occurred_at`), `can_check`, `poster`, and, when known,
`episodes_ready`, `episodes_expected`, `next_action`, `fallback_search`,
`fallback_transfer`. Treat every other field as optional.

`POST track` body:

| Field | Notes |
|---|---|
| `kind` | `anime`, `movie`, `tv` |
| `title` | Required |
| `status` | `watching`, `completed`, `planned`, `dropped`, `not_for_me`; anime also `paused` |
| `media_id` | Required, except for a planned movie. AniList id or TMDB id |
| `imdb_id` | Required for movies, except `not_for_me` |
| `progress`, `episode_total` | Optional whole numbers |
| `score` | Optional, 1 to 10 in steps of 0.5 |

`planned` adds the title to the watchlist. Success is `{"status": "ok", ...}` with
`local_saved`, `watch_status`, `remove_from_for_you`, `detail` and sometimes
`tracker_status` (`synced`, `not_connected`, `local_only`), `progress`, `score`,
`saved_to_watchlist`. A refusal is 422 `{"status": "error", "detail": "..."}`.

## Play

`POST play` with `{"watch_path": "...", "engine": "direct"}`.
Wait up to 80 seconds: the server may need to ask the provider.

| `engine` | The server returns |
|---|---|
| `"direct"` | The original file (`play-direct.json`), when the source allows it |
| `"native"` | A fixed HLS timeline that the server builds from the file |
| none | HLS (`play-hls.json`). For Real-Debrid, the provider's converted stream when there is one |

Plex sources and shared libraries ignore `engine`. They answer `hls` or `mp4`.
**Always read `media_format`.**

A new play ends this device's earlier pass of a library title. Still call `close`.
One start runs at a time per person, at most 6 a minute. Beyond that: 429.

Answer:

| Field | Notes |
|---|---|
| `title`, `media_id`, `media_token` | Always |
| `media_format` | `direct`, `hls`, `mp4` |
| `media_url`, `direct` (`bytes`, `container`, `etag`) | Direct only. `media_url` is a path on your server |
| `media_playlist` | `"vod"` on fixed HLS, else missing |
| `duration_seconds`, `position_seconds` | Start at the position |
| `expires_in` | Seconds the pass lives, at most 43200 |
| `access_check` | `true`: you may call `access` |
| `identity` | `library_id`, `domain` (`anime`, `movie`, `tv`, `anime-film`, `cloud`), `canonical_id`, `season_number`, `episode_number`, `media_version` |
| `media_info` | Optional: `container`, `video_codec`, `audio_codecs`, `width`, `height`, `file_bytes` |
| `audio_languages`, `subtitle_languages` | Optional, up to 4 |
| `episode_name`, `episode_summary` | Optional |
| `intro` | Optional: `start_seconds`, `end_seconds` |
| `next_watch_path` | Optional: there is a next episode |
| `resume_sync`, `resume_updated_at` | `resume_sync` true: the server saves your place |
| `resume_scope` | Shared library only |

Where the media is:

| `media_format` | Address | Credential |
|---|---|---|
| `direct` | `media_url` | None extra: the token is in the path |
| `hls` | `{origin}/plus/api/native-tv-test/v1/media/{media_id}/index.m3u8` | Media cookie on every request |
| `mp4` | `{origin}/plus/api/native-tv-test/v1/media/{media_id}` | Media cookie on every request |

With fixed HLS you may add `?start_ms=<position>` so the server prepares that place first.

### Direct files and byte ranges

- `GET` and `HEAD`. One range per request. 206 for a range, 200 without one, 416 when the
  range is outside the file. Several ranges in one request are refused.
- `If-Range` and `If-None-Match` work. Use the `ETag` header you received, not
  `direct.etag`: for a local file they differ, and a wrong one returns the whole file.
- 409 means the copy changed at the provider. Play the title again.
- 429 means too many requests at once. Wait and try again.

### Passes, expiry and checks

Passes live in server memory. A server restart drops them all.

While a player is open, `GET media/{media_id}/access` about every 10 seconds
(`access.json`). This also tells the server that the file is in use.

| Answer | Meaning |
|---|---|
| `{"allowed": true}` | Carry on |
| `{"allowed": true, "stream": "expired", "recover": "reopen"}` | A `native` stream was dropped after about 4 minutes without use. Reopen it |
| 404 | The pass is gone |
| 401 | The device link is gone |

### Recovery rules the Apple apps follow

- Reopen by sending `play` again with the same `watch_path` and `engine`.
- Reopen by itself only once per `media_id`, at the last saved position, and stay paused
  if the viewer had paused. A second failure is shown to the viewer.
- Do this when `access` says `reopen`, or when a stream that had started fails with 404
  or 410.
- Check the new answer. It needs a new `media_id` and the same `identity`. The same title
  with another `media_version` means the file changed: tell the viewer.
- Back from the background after 4 minutes or more, or with less than 30 seconds left on
  the pass: go back to the title page instead of the old player.
- When the app goes to the background, pause and save the position once.

## Save the position

Only when `resume_sync` is true. Else keep the position on the device.

`POST media/{media_id}/resume` with `{"seq": 1, "position_seconds": 600.0}`
(`resume.json`). No other fields.

- `seq` is a whole number from 1 to 100000. Raise it for each new save.
- `position_seconds` is a number from 0 to the duration.
- Save about every 5 seconds while playing, one request at a time. Never faster than
  4 a second (429).
- If the answer is lost, send the same `seq` and position again.

| Answer | What to do |
|---|---|
| 200 `{"saved_at": N}` | Saved |
| 409 "Playback position changed" (with `position_seconds`, `saved_at`) | Someone else saved since. Do not send it again. When the next save gets the same answer, play the title again: the watch status was changed and this pass can no longer save |
| 409 "Stale resume checkpoint" | An old `seq`. Do not send it again |
| 404 | The pass or the saving for this copy is gone |
| 401 | The link is gone |
| Three failures in a row | Tell the viewer their place is not being saved |

### Watched

A saved position at 85 percent of the duration or more marks the title watched. Movies
and TV are credited at once. Anime is credited right after, with retries. History shows
these as "Apple TV" for every device today.

## Finish, next episode, skip intro, subtitles

- At the end, save the duration as the position.
- `POST media/{media_id}/next` returns a new play answer for the next episode, with the
  same `engine`. Then `close` the old one. 404 when there is no next episode. Cloud files
  have no next.
- `POST media/{media_id}/close` answers `{"closed": true}`. Save the position first.
- Skip intro: show the button while the position is between `intro.start_seconds` and
  `intro.end_seconds`. It is never sent with a direct file.
- Subtitles in a direct file are inside the file. The player shows them. The server adds
  no subtitle files there.
- HLS subtitles are WebVTT tracks in the playlist, when the server can read them.

## Other calls

- `POST diagnostic` is optional. It takes `{"schema": "playback_diagnostic_v1",
  "engine": "none", "trigger": "error|state|heartbeat", "media_id": "..."}` plus player
  numbers. It only writes to the server log. `engine` accepts `avplayer`, `vlc` or `none`.
- `POST redeem` takes a one-time link code from the Devices page and returns a one-hour
  token. Android apps use pairing by code instead.

## What fits Android

Media3 can play the original file, so `engine: "direct"` is the main route.

| Where the copy is | `direct` today |
|---|---|
| Real-Debrid file (personal library) | Works |
| Local file on the server (personal library) | Works, except AVI and M2TS (see below) |
| Cloud files tab | Works |
| Real-Debrid or local copy with no known size, length or video container | 415 |
| Plex, personal or shared | No direct route. The answer is `hls` or `mp4`, or 415 |
| Shared household library | No direct route. It always uses Plex |

Containers offered as original files: mkv, webm, mp4, m4v, mov, avi, ts, m2ts. A device
may not decode all of them.

Known gap: for a local AVI or M2TS file the answer says `direct`, but `media_url` gets
404. Use the fallback for that file.

Fallback:

1. Ask with `engine: "direct"`. Play whatever `media_format` comes back.
2. On 415, or when the player cannot play the sound or the file, ask with
   `engine: "native"`. It copies the picture as it is, so it does not help when the
   device cannot decode the picture. AAC, AC3, EAC3 and MP3 sound is copied. Other
   sound, such as DTS or TrueHD, becomes stereo AAC.
3. Then ask without `engine`.

Also plan for this:

- With a direct file there is no `intro` and no `media_playlist`.
- Cloud files have no `resume_sync` and no next episode.
- HLS and MP4 need the media cookie on every request, including segments and subtitles.

## Keeping this true

`tests/plus/test_native_app_contract.py` asks a test server for the answers in
`contracts/native-app/` and compares them. Values that change on every run (tokens, codes,
ids, times) are replaced by fixed ones of the same shape.

A failure means the apps would see something different. When the change is meant, rewrite
the files, read the difference and update this page:

```
OMAKASE_UPDATE_NATIVE_CONTRACTS=1 python -m pytest tests/plus/test_native_app_contract.py
```
