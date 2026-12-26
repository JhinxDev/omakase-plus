# Real-Debrid playback

Omakase Plus can use a personal Real-Debrid account as an optional Bring Your Own Media (BYOM) source. No Plex server or NAS is required, and Plex can stay connected as an optional source for a mixed setup.

> **Software-only notice:** Omakase Plus distributes application software only. It includes no bundled or pre-downloaded media files or accounts. Anime search has one built-in public source, Nyaa. Connect only your own Real-Debrid credentials and access files you own or are authorized to stream.

## Connect

1. Set `OMAKASE_PLUS_WEB_PLAYER_ENABLED=true` in your deployment environment so the browser player is active (`install.sh` and the standalone/local compose files enable this by default).
2. Open **Settings → Connections** in the web app.
3. Paste a Real-Debrid API token created in your Real-Debrid account.
4. Optional for Movie and TV search without a media server: add a free **TMDB** v3 API key or v4 Read Access Token under **Settings → Connections → TMDB** (or set `OMAKASE_TMDB_API_KEY`). Seerr is optional and requires its own Plex, Jellyfin, or Emby server.
5. Set **Playback source** to **Real-Debrid**, **Plex**, or **Automatic**.

Credentials stay encrypted on your server. The token is never sent to the Apple
TV or another browser.

## Catalog matching

The server matches tracked anime, movie and TV titles against the torrents and
downloads already in the Real-Debrid account. A title is offered for direct
playback only when a matching video file exists. Confirmed matches are resolved
to one exact file, so playback does not guess between random copies.

Cloud files that are not matched to a title remain available under
**Settings → Connections → Browse cloud files**. They play in the main web player
with the same progress and resume behavior as the rest of the library.

## TV requests

Current builds can follow an operator-enabled Riven intake. The Real-Debrid-only
fallback can check configured sources for missing aired episodes. Exact title,
season and episode evidence, quality settings and provider access determine
which files can count. Open [TV requests](television.md#requests-and-episode-progress)
for the recorded activity and episode counts.

## Playback behavior

- Warm and preloaded episodes start quickly; a never-opened episode has one
  short provider transcode wait for its first segment.
- Near the end of an episode, the next episode is prepared in the background.
- Embedded text subtitles are extracted and exposed as HLS subtitle tracks with
  an always-on preference.
- Long seeks on H.264 copies use a seekable timeline built from the file's own
  keyframe index.
- HEVC copies use exact six-second H.264 seek segments generated from the direct
  file. Far seeks work instead of erroring, with about eight seconds to prepare a
  far segment and a 720p conversion for that window.
- Titles that only carry image-based PGS subtitles do not have a text subtitle
  track yet.

## Limits

Real-Debrid can block individual files at the provider level. Such titles show
as unavailable instead of retrying forever. Provider transfer limits and
account fair-use rules still apply. Use only media and accounts you are
authorized to access.
