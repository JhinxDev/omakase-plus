# Changelog

All notable public changes to Omakase Plus. Public releases use the same
version in `pyproject.toml`, the package `__version__`, the Git tag and the
GitHub Release.

## 1.4.0 - 2027-01-01

The iPhone and Apple TV apps have a new design, the same one as the website.

### Changed

- **The Apple TV app is rebuilt.** The title in focus fills the top of the screen with its picture, its story, how far you are and what you can do. The rows slide under it. One bar at the top leads to Home, Anime, Movies, TV, For You, Watchlist, Search and your account. Title pages, episodes, seasons, settings, search, profiles, pairing and the player follow the same design.
- **Resume on the Apple TV Home plays at once.** It used to open the page of the series first.
- **Back goes one step up** on Apple TV: from a panel to the page, from a title to its list, from a page to the top bar, and from Home out of the app.
- **The iPhone app is rebuilt** with the colors, type and cards of the website.
- **Wide pictures in For You, Watchlist and Search.** The server now sends them to the apps along with the posters.

### Fixed

- Apple TV no longer shows the picture of another title when a title has no wide picture of its own.
- Apple TV says when marking a title as watched or removing it from **Continue watching** did not work.
- Long stories can be read to the end on Apple TV.
- On Apple TV the row in focus lights up on **Search**, **Account & tools** and **Settings**, and going back returns to the row you came from.
- Home on Apple TV always shows the newest progress after a video. A refresh that was still running could keep the old one.
- When a catalog does not answer, the apps say which list may be incomplete instead of quoting the server.
- In the apps, the first card under **Continue watching** shows its episode like the other cards, and every card under **Recently Watched** has a picture.
- The iPhone library shows the poster of a title you are in the middle of. It used to show a slice of the episode picture.

## 1.3.1 - 2026-12-30

Anime goes to **Anime**, also when you find it among the TV shows.

### Changed

- **An anime you request from a TV card is added to Anime.** The catalog of TV shows lists anime as well, and those requests ended up under **TV Shows**. Omakase now recognizes them, on the website and in the apps, and adds every season that has aired as its own title, with your anime language settings. When AniList does not answer, it asks you to try again and downloads nothing.
- **Discover** and **More like this** show no anime among the TV shows. A search over everything shows an anime once.

### Fixed

- **Corrected releases count.** Groups name a second, corrected version of an episode "Show - 05v2". Omakase did not see an episode in that. Such releases were left out of the search, and a finished pack of them was thrown away and downloaded again from someone else.

Two cases stay as they were. An anime that AniList does not have is requested as a TV show. So is every anime when Sonarr or Riven is connected, but neither qBittorrent nor Real-Debrid, because nothing else could download it. Anime that is already under **TV Shows** on your server stays there, with its files and your progress.

## 1.3.0 - 2026-12-30

Search finds far more, and requests and titles say what is really there.

### Added

- **Request again.** A title whose files were deleted has its own place on the **Requests** page, **Removed**, with a button that brings it back.
- **Complete seasons.** Packs named like "Show S01" or "Show 1-13" are recognized as a complete season, also without the word "batch". Shows that only exist as a full season are found now. A name that leaves a doubt, such as a part, a film or a sequel with a name of its own, still does not count.

### Changed

- **Search shows up to 60 titles** instead of 8, with the closest names first. The iPhone and Apple TV apps show up to 24 of each kind. The list below the search field stays at 8.
- **Ready means that you can play it.** With local storage or Real-Debrid, a title counts the episodes you can play there, on the website and in the apps. Plex only counts when you watch from Plex. When the disk cannot be reached, titles say that their availability is unconfirmed.
- **Look for missing episodes** goes by the files that are here. On a server with local files it no longer skips an episode because an old copy of it is noted at Real-Debrid.

### Fixed

- **Deleted titles asked for attention.** After you deleted the files of a title, its request said "Acquisition stopped for this title." for good.
- **"Stalled in queue" on a complete title.** Downloads that are no longer needed do not show on a title that has every episode, and files that Radarr or Sonarr already imported do not count as stalled.
- **Titles missing from search.** One title that could not be read hid all the others. After a few searches AniList asked for a pause, and all anime disappeared from the results. Omakase now needs one question for each search instead of several, and shows the last results during a pause.
- **"Needs attention" on complete titles** that are played from local storage or Real-Debrid and are not in Plex.
- **The same episode several times.** With qBittorrent, each check added more releases of an episode that was still on its way, up to ten. Omakase now takes one release for each episode. It tries another only when a download stands still for an hour, or waits in the queue for six.
- **File names with dots.** In names like `Show.S02E13.1080p.WEB-DL.mkv`, Omakase read "13.1080" as half an episode, such as 13.5. It left such releases out, or threw the finished download away and fetched another one. With Real-Debrid, those files could not be played. They count as their episode now.
- **Fake releases.** An archive with the name of an episode counted as that episode, and the show was marked complete. Only a video counts now, and a release that is far too small for its episodes is not downloaded. Shows that were marked complete that way are checked again by themselves.
- A finished show stays under watch until its last download has arrived in the library.
- When the disk was not mounted, the Anime page looked empty. It keeps its titles now. Nothing is downloaded while the disk is away, because every episode would seem to be missing. An empty folder that a disconnected share leaves behind does not count as your library either.
- Files that you put into the library yourself count as episodes in every check, so they are not downloaded again.

Copies that were downloaded more than once before this version stay where they are.

## 1.2.1 - 2026-12-26

Omakase no longer downloads a different show that has the same name, and extras go together with the anime they belong to.

### Fixed

- **The right show, not its namesake.** Omakase could download a live-action series or a remake for an anime of the same name, and even show an episode of it as an episode of the anime. It now compares the year in the name of a download with the year of the title. A later season that goes by the year its show began is still found.
- **No leftover extras.** When an anime came in several downloads, Omakase only remembered the files of the last one. Openings, endings and bonus clips of the others stayed on the server when the title was deleted. It now remembers the files of every download, and still leaves alone a file of your own that took the place of one of them.
- After an anime was removed, its removal page still says when files of an unclear name stayed on the server.

For titles that are already in your library, extras of earlier downloads can still stay. The removal page tells you when that happens.

## 1.2.0 - 2026-12-26

Deleting a title now deletes every copy of it, and finished titles can leave your server by themselves without Real-Debrid.

### Before you update

- **Back up your app data and your encryption key first.** Migration 082 adds tables, and older versions refuse the database afterwards.
- **Did you use automatic removal at Real-Debrid to clear your own server as well?** That setting now covers only the copies in your Real-Debrid account. Switch on the new **Finished titles on this server** under **Settings / Watch history** to keep removing files here too.

### Added

- **Automatic removal for your own server**, with or without Real-Debrid. **Settings / Watch history / Finished titles on this server** deletes the files of a finished anime, movie or show and its download in qBittorrent, one day after you finish it. Until then the title's page shows the date and a **Keep the files** button. It is off until the server owner switches it on, it leaves alone what you finished before that, and it waits while someone is watching or while another account still wants to watch the title.
- **Delete what is left.** When a copy was kept or came back after a removal, the removal page of an anime lists it and can delete it. Earlier versions wrote down some downloads in qBittorrent as deleted that were never deleted. The update finds them, and this is the button for them. Nothing is deleted by the update itself.

### Changed

- The pages for deleting name every place a copy goes from, with the number of files and their size: this server, qBittorrent and Real-Debrid. That includes the pages for several titles at once.
- Deleting movies and shows covers the files on the server and the copies at Real-Debrid in one step. If Real-Debrid does not answer, you can still delete what is on the server.
- The question after the last episode of an anime also appears when its copy is in qBittorrent.

### Fixed

- **The download in qBittorrent stayed** when an anime was deleted while Real-Debrid was connected, and Omakase wrote it down as deleted. Each copy is now deleted at the app that holds it, and an app that does not answer is asked again later.
- **A deleted show came back.** Minutes after its files were deleted, Sonarr was asked for all of it again. A deleted show now stays away, new episodes included, until you ask for it again.
- **A deleted movie or show stayed "On the way"** in the list of requests for good.
- **Rating a show or marking it as watched started a download** on servers that keep their files locally. Only a request does that now.
- **Keep** or asking for a title again now also stops a deletion that is already running.
- After a movie was deleted at Real-Debrid, asking for it again downloads it again.
- Deleting a request together with its files also deletes the downloads that Omakase added for it, in qBittorrent and at Real-Debrid. A download you had started at Real-Debrid yourself stays.
- After a removal, asking for the same anime again works, and it can be deleted again later.
- **Download again** on a receipt shows the title under **Requests** while it is on the way.

## 1.1.1 - 2026-12-26

A small release that prepares the server for the Android app.

### Before you update

- **Back up your app data and your encryption key first.** Migration 081 rebuilds the table of linked devices, and older versions refuse the database afterwards. Linked Apple TVs and iPhones stay linked.

### Added

- **Android, first step (not ready to use):** The server can link Android TVs and phones and shows them under **Settings / Devices**. The repository holds the start of one app for both. It links to a server with a code and shows who is signed in, and has no library and no player yet. [The plan](docs/android-app.md) and the [app interface](docs/native-app-api.md) are written down.

### Changed

- **Web app:** Build numbers, paths and setting names inside a sentence use the normal font. Only commands keep the code font.

### Fixed

- **iPhone and Apple TV:** A code that is approved in its last seconds, or while the app is in the background, now links the device. This reaches people with the next app update.

## 1.1.0 - 2026-12-25

The web app has a new design, deleting files is safer, and a long list of faults in the server, the website and the iPhone and Apple TV apps is repaired.

### Before you update

- **Back up your app data and your encryption key first.** This version changes the database when it starts (migrations 078 to 080), and older versions do not open it afterwards. To go back to 1.0.13 you need that backup.
- **Only the server owner can delete files from the server's own storage now.** The owner is the oldest account on the server. Everyone else can still remove titles from their own list and delete their own requests.
- **An invitation code is really asked for now.** If you set `OMAKASE_PLUS_INVITE`, new people need that code to create an account. They can type it on the sign-up page or open `/plus/signup?invite=THE-CODE`. Before, setting it opened registration for everyone who could reach the server.

### Added

- **A new design for every page of the web app**, made for wide screens, tablets and phones: a calmer dark look with one purple accent, bigger artwork, more titles in view, and the same buttons and menus everywhere. Home opens with what you can watch next, title pages keep their episodes and actions together, and settings are grouped by what they do.
- The side menu groups its pages with clear lines and always shows the version you are running.
- The player has a new layout with larger controls, chapters and track choices in one place, and the same keyboard keys as before.
- Browsers now get a readable error page instead of raw JSON, for example after a form expired. Scripts and the apps still get JSON.
- Ratings accept half points everywhere the page offers them, such as 8.5.

### Changed

- **About & updates** reads the latest release from GitHub and compares it with the version you run. Before, it compared two old date numbers, so nobody was told about a new version.
- Requests that are too large are refused before the server reads them. The limit is 1 MB, and 8 MB for a profile picture.
- Home, Library and the anime pages of the apps ask the database a fixed number of questions instead of several for each title, and browsers keep pictures, styles and scripts until the next version. The server also stays responsive while it waits for AniList or reads a large media folder.
- On phones, buttons and links are easier to hit, and small text has more contrast.
- Repeating the same "passed over" note for a release no longer fills the database.

### Fixed

- **Deleting files.** A file is never deleted while another account is playing it, in the browser or in an app, and Omakase writes down what it is about to delete before it deletes it, so an interrupted removal can be finished or explained. If qBittorrent had already deleted something before a removal stopped, the page says so.
- **Deleting one season** of an anime leaves the other seasons in the same folder alone, also when you delete it a second time, and deleting a show leaves the downloads of other titles with that name alone. The page says how many files stay because nobody can tell whose they are. An anime file is only deleted when a tag such as `{anilist-123}` or its own name says that it belongs to the title. The same goes for several films in one folder.
- When a deletion failed and you then keep the title or ask for it again, the old deletion is dropped. A file that changed in the meantime is reported as still there.
- A disk that is not connected no longer counts as deleted files.
- **Titles with the same name.** Two shows or films with one name, such as a remake, no longer share files. If Omakase cannot tell which one a folder belongs to, it deletes nothing and says how to name the folder.
- **Requests.** A deleted request stays deleted, the message says what really happened to its files, and a request is kept when Radarr or Sonarr does not answer.
- An episode file that was cut off is no longer counted as finished, and Omakase only treats a Real-Debrid copy as gone when Real-Debrid says so. One failed question to a download app no longer gives up a finished copy.
- One failing clean-up step no longer stops every episode check. The reason is written to the log, and `omakase plus sync-media` ends with an error so a timer notices it.
- The health check inside the container image asks the right address, so a private server started from `compose-plus.yaml` is no longer shown as unhealthy.
- When Real-Debrid and qBittorrent are both connected and a title is removed, a download in the app that was not asked is reported as kept. Before, the page said it was deleted.
- The settings say what **Remove after finishing** really does with files on your own server.
- Subtitles that were cut off half way are no longer kept.
- Updating a title without a progress keeps the progress that was saved. An anime you mark as dropped or paused leaves Continue Watching until you watch it again.
- Titles you removed no longer come back to the list after a later removal, and **Mark as watched** on a watchlist card marks the right title.
- When qBittorrent, Radarr or Sonarr cannot be reached, the Downloads page says so instead of claiming that nothing is downloading.
- The commands that `install.sh` prints at the end include `sudo` when your setup needs it, and it says how to remove the old updater after you turn automatic updates off.
- "Remove from Continue Watching" also counts in the apps, and playback saves its position again after another device was ahead.
- **iPhone:** the player stays open when the next episode starts, and **Track and rate** opens on the real status and keeps what you typed.
- **Apple TV:** rating a title no longer marks the whole show as watched, Back works while a page is loading, Home and title pages refresh after watching, the Top Shelf no longer empties after six hours, and large pictures are sharp.
- **iPhone and Apple TV:** series with more than 30 episodes can be played past episode 30, audio and subtitle languages match by their real codes, the apps wait long enough for a slow title, and they say so when your position cannot be saved. These app changes reach you with the next app update.
- Anime that the bundled qBittorrent finished downloading now reaches the library. Omakase looked one folder too high for it.
- A TMDB key in `.env.local.secrets` works for movie and TV search. The example file named the wrong place for it.
- The sign-in page offers **Create an account** only when a new account can be made.
- System health says what the last check found instead of "Ready" twice, and a title page tells you how to start the player when it is off.

## 1.0.13 - 2026-12-25

### Changed

- Planning a title on the Add page now says where it was really saved: on your AniList plan, in Omakase only (with a hint to connect AniList), or already on your AniList list with another state. If you connect AniList later, planning the title again also adds it there. The plan button on **For You** no longer says "Saved to watchlist" for a title that AniList already lists with another state.
- Notices appear only once on **For You** and on TV show pages.
- When Real-Debrid was disconnected before an automatic cleanup finished, the removal receipt and the title pages now say that the copy was kept there. Before, they claimed that it was deleted. Older receipts are corrected too. Nothing more is deleted than before.
- Removal pages name Real-Debrid only for copies from there. Downloads in qBittorrent are called source items. If you play from local storage, the page now also names the Real-Debrid downloads that are deleted together with the local files.
- If you rate a title and remove it in one step, the message afterwards says that your rating was saved. Before, it said that ratings and AniList were not changed.
- Removing anime without Plex no longer mentions Plex, also when you remove several titles at once. That page now lists the local files it deletes, and says how many titles could not be removed.
- If a local anime file cannot be deleted, Omakase says so and keeps the title, as it already did for movies and shows. Before, the page claimed that the media was removed. After an automatic cleanup, the title page says it and offers to try again, until the title is removed.
- After **Request only** on the Requests page, Omakase now says that the downloaded files were kept. Before, it claimed that they were removed. It also says when some files may still be there, for example because Radarr or Sonarr did not answer.
- The empty TV page no longer points to the **Library tools** menu when that menu is hidden because you play from local storage.
- Choice menus no longer push the tracking settings past the edge of a phone screen, and long choices wrap instead of being cut.

### Fixed

- Starting Omakase with a master key that does not match its saved settings no longer breaks most signed-in pages. Pages keep working, an affected account sees one notice that explains the cause, and Settings > Connections lists what cannot be read with the two ways to fix it: put the original key back, or clear the unreadable settings after confirming that the key is lost. Nothing is changed or deleted automatically, saved services are no longer shown as not connected, and saving an untouched form keeps the unreadable value.
- While saved settings cannot be read, downloads and clean-up wait for that account, and so does tracker sync if a tracker sign-in is affected, instead of failing, dropping queued work or acting on incomplete settings. They carry on once the original key is back. Lists still show the saved titles with their availability unconfirmed, and open requests say that they wait and why. Playing a title, or any other action that needs an affected connection, is refused with the reason on the web and in the API, while an account that uses only local storage keeps playing. The iPhone, iPad and Apple TV apps say that a list could not be loaded instead of showing an empty library.
- The server log warns once at startup, `omakase plus doctor` has a new `saved-settings` check, `setup-status` (CLI, API and MCP) reports `saved_settings`, and `sync-media` and `sync-trackers` say why an account waits. See [If saved settings can't be read](docs/plus-secrets-checklist.md#if-saved-settings-cant-be-read).
- Removing a title by hand now also cancels an automatic cleanup that was still waiting, for example because a player was open. Before, that cleanup could later delete a copy you had downloaded again.
- Message boxes on the Movies page and on a title that can't be opened have the same inner spacing as on the TV page.
- Updated the optional MCP protocol test to expect the read-only `omakase_setup_status` tool added in 1.0.11, so CI on `main` passes again, and moved the README header to the shared public repository layout.
- Movie suggestions work for accounts that use TMDB without Seerr. The movie part of For You and the movie filters failed every time, and "More like this" on a movie page never appeared. Answers from TMDB and from Seerr are now remembered separately, so they never mix.
- "More like this" on movie and show pages no longer depends on who opened the page first. The list was remembered for all accounts together, so an account without a working catalog could empty it for everyone for a minute.
- `setup-status` (CLI and the `omakase_setup_status` MCP tool) no longer fails when `OMAKASE_PLUS_MASTER_KEY` is missing or wrong. Saved AniList and AI settings are reported as saved but unreadable, and `plan-existing-movies` and `plan-existing-series` now say why they cannot read the saved Real-Debrid key.
- Running `install.sh` again no longer replaces the master key of an existing installation. If the key is missing, the installer stops before it changes anything and says how to put the key back, also when the database cannot be found because its drive is not connected. If the old container still has the key, the new `--restore-master-key` option takes it from there. If the key is lost for good, the new `--new-master-key` option creates another one.
- `install.sh` keeps the last copy of a master key. If the container it replaces uses another key than the key file, that key is first saved there as a comment. This also covers the container of a source installation. The installer checks that Docker answers before it changes anything. With `--no-start`, which writes only files, it warns instead.
- A second run of `install.sh` keeps your earlier answers: port, address, allowed hosts, secure cookies, media folder, image, Plex and automatic updates. Before, everything you did not repeat went back to the default. Your other lines in `.env.local` and `.env.local.secrets` stay as well, and run as root it keeps the user your data belongs to. If the hidden `.env.local` is missing, the installer says that everything starts from its default.
- The documented copy steps for `.env.local` and `.env.local.secrets` no longer overwrite files you already use.

## 1.0.12 - 2026-12-24

### Fixed

- Included `plus/static/services/*.svg` in setuptools package data (`pyproject.toml`) so `tmdb.svg` is bundled in built wheels and container images.

## 1.0.11 - 2026-12-24

### Added

- Direct TMDB catalog search (`Settings -> Connections -> TMDB`, or `OMAKASE_TMDB_API_KEY`) supporting both v3 API keys and v4 Read Access Tokens for movie and TV search, metadata, seasons, episodes, trailers, genres, and discovery without Seerr or a media server (#127).
- Optional nightly automatic container updates in `install.sh` via the maintained `nickfedor/watchtower:latest` fork (label-scoped, cleanup enabled, enabled by default with `--no-auto-update` opt-out), plus a passive in-app **Update available** banner and one-line manual update command in **About & updates**.
- Single inline download confirmation dialog (`#download-confirm-modal`) across Anime, Movies, TV Shows, For You, and Watchlist, eliminating the double-page bounce from `/plus/add/preview` to `add.html`. Added a **Download show** button and request timeline status card on TV show detail pages.
- Horizontal 1 to 10 rating dropdown picker (with optional `+0.5` toggle, `Clear`, and keyboard arrow/Escape support) and 44px episode stepper controls across Anime, Movie, TV Show (show + season), Track modal, Completion Review, and Watch feedback forms.
- Single source of truth `setup_status` module with live AniList username verification (reporting canonical username and anime count, or specific not-found, private-list, rate-limit, and network errors), AI provider key status clarity on **Recommendations**, a **Setup checklist** on **Settings**, a **Real-Debrid only (no media server)** onboarding path, and standardized agent surfaces (`GET /plus/api/setup/status`, `POST /plus/api/setup/test/{integration}`, `omakase plus agent setup-status`, and MCP `omakase_setup_status`).

### Fixed

- Preserved per-fragment `tfdt` decode-time spacing inside multi-keyframe native HLS segments so browser playback no longer freezes around 30 seconds on HEVC MKV files (#130).
- Fixed `install.sh` when run as `root` (common inside Proxmox LXCs) by defaulting container UID/GID to `1000:1000`, setting ownership on created data directories, and exiting non-zero without printing success if the container health check fails (#128).
- Enabled `OMAKASE_PLUS_WEB_PLAYER_ENABLED=true` by default in `install.sh`, `compose.standalone.yaml`, `compose.local.yaml`, `compose-plus.yaml`, and `.env.local.example`, and added clear inline notices on Anime, Movie, and TV detail pages when the host disables browser playback (#129).
- Widened `user_connection_health` SQLite constraint (`077-tmdb-and-anilist-health.sql`) to persist `tmdb` and `anilist_username` verification receipts.
- Replaced hardcoded `v1.0.2` release badge and intro version in `README.md` with GitHub's live latest-release badge.
- Fixed mobile horizontal overflow on `About & updates`, aligned `Add API key` touch targets on `Recommendations`, balanced odd-count Onboarding and Setup checklist grids, and removed narrow `max-width` caps on `.settings-content` and `.catalog-search-form`.

## 1.0.10 - 2026-12-21

### Fixed

- Unified TV show and anime navigation on Apple TV so selecting a show from Home, Continue Watching, or catalog tabs always opens the same Show Detail page (with Play focused), and pressing Back returns cleanly to the origin while keeping one-click resume for Movies.
- Added cross-season continuation across Backend, Web, Apple TV, and iOS so finishing the finale of one season (including episodes parked near 90% in trailing credits) advances smoothly to the next season's Episode 1 instead of getting stuck, with finale guards that prevent skipping over missing same-season episodes.
- Added an 8-second Up Next countdown prompt with a focused Play Next Episode action at the end of episodes on Apple TV and iOS, and automatically switched open Show Detail pages to the next active season after returning from a completed season finale.
- Always returned full TV season summaries (`seasons`, `season_count`, and `active_season`) from the native TV episodes API independent of active filter or offset, displayed total season counts in Show Detail headers, and added an always-visible Season Picker popup on Apple TV (`TVSeasonPickerOverlay`) and iOS (`Seasons` sheet) plus watched episode counts in the Web season picker.
- Restored Apple TV Top Shelf reliability by decoding numeric string years resiliently across `HomeCard`, `PhoneHomeCard`, and `LiveLibraryEntry`, fixing nested anime Season 2+ episode still artwork resolution, adding `CodeSignOnCopy` to the Top Shelf app extension embed phase, removing overlapping foreground refresh races via a single coordinator nonce, wrapping foreground artwork fetches in a background task, falling back to `ready-to-watch` and `recently-watched` shelves when `continue-*` has fewer than 4 items, and logging failures instead of swallowing errors silently.
- Improved backgrounding and return-to-foreground stability across Web, Apple TV, and iOS: tracked `backgroundedAt` strictly on `.background` rather than `.inactive`, added silent 6-hour device link renewal on Apple TV, eliminated duplicate `scenePhaseChanged` and `closePlayer()` calls, recovered reclaimed `.planExpired` passes on iOS instead of abruptly dismissing, offered live `AVPlayer` position before background resume flushes, attempted one automatic pass refresh on foreground playback errors before showing Retry, fixed cancelled direct-play launch stranding on `TitleScreen`, flushed and re-bound web player/shelves/notifications/requests/menus cleanly across `visibilitychange`, `pagehide`, and `pageshow` (bfcache) transitions, and surfaced retryable status handling after brief poll errors.

## 1.0.9 - 2026-12-20

### Performance

- Eliminated the 8.5s to 16s Apple TV HLS master playlist caption stall for MKV files with many embedded `subrip` tracks by using already parsed `timeline.text_subtitles` immediately and slicing cached WebVTT cues in memory instead of spawning per-segment `ffmpeg` processes.
- Replaced subtitle wait sleep polling with `asyncio.Event` signaling, lowered embedded subtitle extraction priority with `nice -n 10`, skipped `_probe_rates` for `local://` URIs, bounded `_PROBE_CACHE` as an LRU cache, and offloaded outbound tracker HTTP delivery off the play route.
- Added SQLite schema check caching and migration `076-performance-indexes.sql` with 5 composite query indexes, batched N+1 detail probes, offloaded Argon2 verification/hashing off the event loop, capped `_jobs`, and added per-account `DebridLibrary` concurrency locks.
- Unblocked web player startup by running subtitle preparation in parallel instead of waiting 2.5s before `playReady()`, gated background request polling when tabs are hidden or terminal, deduplicated `data-mobile-browse` listeners, cleaned up shelf `ResizeObserver`s, batched search edge layout reads/writes, and rAF-throttled popup/stage/menu resize handlers.
- Improved Apple TV and iOS responsiveness with cancelable open tasks, synchronous memory-cache artwork init, cached QR `CIContext`, keyframe seed seeks without double-seek polls from 0s, and scoped per-tab playback refresh on iOS.

### Fixed

- Fixed Apple TV detail-screen button truncation (including `Play`, `About`, `Mark Watched`, and `Rate`) with a wider hero action container and clean 2-row layouts across tvOS and iOS, and fixed Back exit behavior on `TitleScreen` to return directly without stranding on the pre-play screen.
- Removed UI monospace declarations in `dashboard.css` in favor of clean sans-serif with `tabular-nums`, removed narrow 1560px desktop workspace caps, lifted sub-12px font sizes to at least `0.75rem`, and raised 36px touch targets to 44px.

### Refactored

- Modularized backend monoliths behind monkeypatch-safe facades (`hls/isobmff.py`, `hls/subtitles_vtt.py`, `home_layout.py`, `movies_helpers.py`, `request_display.py`, `native_tv/diagnostics.py`, `views/watchlist_views.py`, `_common.py`).
- Extracted `_auth_base.html`, `theme-boot.js`, `web-player-protocol.js`, `web-player-timeline.js`, and `web-player-menus.js`, scoped page-specific CSS/JS out of `base.html`, and moved body-injected template assets into `extra_head`.
- Modularized `QualificationCore` (`LiveLibraryModels.swift`, `DemoCatalogSession.swift`), `OmakasePlusTV` (`TVLibraryComponents.swift`, `TVForYouScreen.swift`, `HomeModels.swift`, `HomeScreenOverlays.swift`, `TVPairingQR.swift`), and `OmakasePlusPhone` (`PhoneHomeModels.swift`, `PhoneAVPlayerController.swift`).

## 1.0.8 - 2026-12-16

### Added

- Unified `/plus/watchlist` Web view with category tabs (`All`, `Anime`, `Movies`, `TV Shows`), title filter, 1-click Request (`next=/plus/watchlist`), safe Watchlist removal redirects, and desktop sidebar / mobile Browse drawer navigation.
- Unified native Watchlist endpoints (`GET /watchlist/all`, `POST /watchlist/remove`, and `GET /catalog?view=watchlist`) plus uncapped `/watchlist/{title_id}/poster` artwork and `QualificationCore` (`watchlistCatalog`, `removeFromWatchlist`, `LiveLibraryViewFilter.watchlist`, and Demo Mode parity).
- Dedicated iPhone Watchlist screen (`PhoneWatchlistView`) accessible from Discover, alongside **Remove from Watchlist** in `PhoneCatalogDetailView` and `Library -> Watchlist` filtering.
- Dedicated Apple TV **Watchlist** top navigation item opening the Watchlist catalog overlay, `Library -> Watchlist` filter support, and `Remove from Watchlist` actions inside `TVForYouScreen`.

### Fixed

- Fixed `TVRecommendationPoster` task identity to key on `card.key` alongside `posterURL` so anime watchlist cards without a CDN URL reliably fetch native poster artwork.

## 1.0.7 - 2026-12-16

### Added

- Persistent `media_watchlist` storage (migration `075-media-watchlist.sql`) and Web Watchlist sections on `/plus/movies`, `/plus/tv`, and Home Watchlist so Movies and TV Shows watchlisted on iOS, Apple TV, or Web appear immediately on Web for requesting or removal.
- Live debounced type-ahead search on iOS Discover (`PhoneDiscoverView`) and iOS Library (`PhoneLibraryView`) as you write, keeping browse recommendations cached when returning from search and showing a short-query prompt under 2 characters.

### Fixed

- Fixed Movie and TV Watchlist (`status = "planned"`) returning HTTP 422 in `save_discover_track`, and unified `LiveTrackStatus.options(for:)`, Web Discover `Track & rate` status options, and Web `Save to watchlist` actions across Anime, Movies, and TV Shows.
- Updated `for_you._project_shelves` so saved Movie, TV Show, and Anime watchlist entries consistently project `saved = true` and `watch_status = "planned"` across recommendations and catalog search.
- Added automatic single retry on transient HTTP 429 (`Retry-After <= 2`) in `LiveLibraryClient.searchCatalog` and raised `CatalogSearchBudget` owner concurrency slightly for smooth live typing.

## 1.0.6 - 2026-12-16

### Changed

- Unified title detail deletion controls (`title.html`, `movie_detail.html`, `tv_detail.html`, `_title_detail.html`) into one right-aligned `.detail-top-bar` ghost action beside the back link, keeping **Watch progress & rating** and **Watch on Apple TV** aligned cleanly inside the hero without awkward middle buttons.
- Redesigned `/plus/library/<id>/remove` (`title_remove.html`) and `/remove` completion reviews (`media_completion_review.html`, `removal.css`) into crisp Obsidian Cinema surfaces with a single primary delete confirmation flow (removing the duplicate **Quick delete copy & save receipt** form and redundant type-title confirmation on one-click local storage deletions).
- Removed the redundant cover trash icon overlay (`.om-card-quick-delete`) from Home Continue Watching cards while keeping card menu actions intact.

## 1.0.5 - 2026-12-15

### Added

- Per-category Apple TV Top Shelf shelves (`Continue Watching Anime`, `Continue Watching Movies`, `Continue Watching TV Shows`, and `Watchlist`) showing up to 5 Continue Watching items per section with real episode stills and landscape artwork.
- Cross-surface **Mark as Watched** actions (`POST /plus/home/continue/mark-watched` on Web Home, long-press / Options menu on Apple TV Home and Show details, and swipe/context menus on iOS Home and Library) across Anime, Movies, and TV Shows.

### Fixed

- Dismissed expired or stale backgrounded playback sessions straight back to the title or episode list on Apple TV and iOS (in addition to Web), eliminating the middleman "Playback Unavailable / Retry playback" trap when returning to a paused episode later.
- Backfilled missing `episode_total` from monitor metadata on existing anime watch entries, classified full-progress finished anime as `completed`, removed the unconditional Episode 1 fallback after finishing the last episode, and cleared stale playback resumes on completion so completed shows no longer loop back to Episode 1 in Continue Watching.
- Fixed local and Real-Debrid TV playback leaving `tv_history` stuck on `unwatched`, so active shows now promote to `watching`, update the TV Shows spotlight banner and Continue Watching shelf immediately, and surface in Home Continue Watching.
- Normalized legacy `"movies"` Home spotlight keys to `"movie"` across Backend, Apple TV, and iOS, and refreshed iOS Home, Library, and Title Detail screens automatically when closing playback.

## 1.0.4 - 2026-12-12

### Fixed

- Attached Shaka's video container (`player.setVideoContainer(container)`) before `player.attach(video)` so Shaka 5.3.3 initializes `UITextDisplayer` (`.shaka-text-container`) instead of falling back to native `<video><track>` captions underneath the transport bar.
- Timed `.shaka-bottom-controls`, `.web-player-timeline`, skip, and back controls with a delayed visibility transition (`opacity 180ms ease, visibility 0s linear 180ms`) and selector specificity so the bottom bar fades smoothly to `opacity: 0` on idle.
- Closed stale background playback sessions quietly across Web, Apple TV, and iOS (`BackgroundReturnPolicy`), returning directly to the last-seen media's detail and episodes page instead of showing a retry error screen.

## 1.0.3 - 2026-12-12

### Fixed

- Served embedded MKV text subtitles immediately inside the browser HLS master playlist (`index.m3u8` via `subtitlesN.m3u8` and `sN-MMMMM.vtt`), pre-warmed opening subtitle segments alongside opening video/audio windows, enabled Shaka `preferredTextLanguage`, preserved `subtitle_key` on direct passes, and prefetched PGS bitmap subtitle windows immediately on seeks so subtitles load with the video and stay ready after seeking or buffering.
- Positioned `.shaka-text-container` dynamically above `.shaka-bottom-controls` (and above the mobile controls band) even when Shaka writes inline `bottom: 0px`, lowering cues smoothly to `24px` when controls hide.
- Fixed the web player bottom bar never auto-hiding after mouse clicks on Play or the timeline, including preventing `visibility: hidden` blur `focusout` events from immediately re-waking controls and allowing playing fullscreen to auto-hide after 3 seconds of idle time while keeping paused fullscreen and keyboard `Tab` focus accessible.

## 1.0.2 - 2026-12-07

### Fixed

- Reclaimed horizontal padding in the sidebar footer and prevented the `Made by Jhinx Dev` link from shrinking into the `v1.0.2` version pill.
- Fixed CSS cascade override in `/plus/onboarding` Step 2 so the `NAS` glyph is optically centered (`inline-flex` inside `.onboarding-service-id .onboarding-nas-glyph`) and equalized all 8 closed service cards to matching height and `0.75rem` grid spacing.

## 1.0.1 - 2026-12-07

### Added

- Sidebar version pill (`v1.0.1`) beside `Made by Jhinx Dev` linking directly to `Settings -> About & updates`.
- Inline real connection setup and testing (`Save & test`), playback source selection, and AniList username/OAuth watch-tracking configuration directly inside the `/plus/onboarding` wizard so first-run setup ends ready to watch and track.
- Prominent `Setup guide` shortcuts on Settings Overview and directory navigation, plus a guided **Local NAS & media stack** path and iPhone/Apple TV device pairing steps in `/plus/onboarding`.
- Explicit **AI provider & model** configuration controls (`Provider` selector, optional model override input, and properly capitalized `Save AI provider` action) on `Settings -> AI provider`.

### Changed

- Redesigned **System & Health** (`/plus/health/overview`) with balanced Obsidian Cinema 2x2 health cards (`Finding releases`, `Downloads & imports`, `Automatic media checks`, and quiet `Optional Plex`), crisp status indicators, and a de-emphasized Home Assistant bridge card.
- Completely redesigned the 4-step **Setup guide** (`/plus/onboarding`) around modern local NAS, Arr/qBittorrent, and streaming setups, live connection badges, Apple TV/iPhone pairing steps, and a compact Step 1 layout.
- Replaced the `Add anime` shortcut on **Your anime** with `Explore anime` -> `/plus/discover`, and removed the redundant `Find anime` tab from Discover.
- Made search inputs and dropdown filters across **Your anime**, **Your movies**, **Your TV shows**, and **Package Receipts** filter live as you type or switch options (without requiring a Filter/Search button click or triggering browser `<datalist>` popups).
- Reworked **History -> Library updates** into a full-width two-column Obsidian Cinema layout (`Automatic checks` beside `List updates` and fused `Collection changes`), removing wasted horizontal space and redundant top-level tab clutter.
- Cleaned up **AI recommendations** (`/plus/discover?view=agent`) to hide offline worker badges when unused and balance its setup controls, plus simplified **Requests** cards to remove noisy verification copy and fix anime action labels (`Open anime` instead of `Watch movie`).

### Fixed

- Fixed `For You -> Movies` showing only one shelf (`Because You Liked ...`) by allowing `MovieDiscoveryService` to run discovery shelves against Seerr without requiring legacy Plex/Riven links.
- Fixed stuck `Running` rows and stale `Needs action` entries in **History -> Library updates**: abandoned incomplete sync runs are marked `interrupted` when the singleton lease restarts, `Running` requires a live worker lease, and `Needs action` reflects each title's latest check outcome rather than already-resolved historical failures.
- Filtered out stale `animetosho` catalog health receipts in `health_view()` when `OMAKASE_ANIMETOSHO_ENABLED` is disabled, preventing false `Needs attention` alerts once the broken upstream feed is turned off.

## 1.0.0 - 2026-12-07

First public release (`v1.0.0`). Built and tested by a solo developer; bug reports and pull requests are welcome at [GitHub Issues](https://github.com/JhinxDev/omakase-plus/issues) to help prioritize fixes rapidly.

### Added

- Built-in **Demo Mode** (`DemoCatalogProvider` and `LiveLibraryClient.demo()`) in `QualificationCore`, `OmakasePlusPhone` (`ios-source/`), and `OmakasePlusTV` (`tv-source/`) with Creative Commons Blender Open Movies streams and artwork so anyone (including App Store reviewers) can browse, switch tracks, test Next Episode and Skip Intro, and stream instantly without a self-hosted server.
- App Store privacy manifests (`PrivacyInfo.xcprivacy`) for `OmakasePlusPhone`, `OmakasePlusTV`, and `OmakaseTopShelf`, automated public App Store Connect CI workflows (`.github/workflows/apple-appstore.yml`, `scripts/deploy-appstore-ios.sh`, `scripts/deploy-appstore-tvos.sh`), and submission documentation under `docs/app-store/`.
- In-app **Early Public Release · Solo-Developed** notices and direct bug-report links across iOS, Apple TV, and Web Settings.
- SQLite partial rating index (`074-watch-events-rating-index.sql`) and batched `native_tv_library.py` collection queries eliminating N+1 SQLite reads.

### Changed

- Applied strict Bring Your Own Media (BYOM) client compliance across the public iOS (`OmakasePlusPhone`) and Apple TV (`OmakasePlusTV`) apps: replaced `Requests` and downloader/provider UI with library browsing, discovery, watchlists (`PhoneDiscoverView`), and playback while keeping full self-hosted server management in the Web UI.
- Polished Web UI (`Obsidian Cinema` surfaces, 44px minimum touch targets, reduced-motion GPU transitions, strict CSP without inline handlers or styles, `DESIGN.md`), iOS (iOS 26 `GlassEffectContainer`, soft top scroll edges, `AVPlayerItem.externalMetadata`, KeyPath bindings), and tvOS (Focus Engine polish, RGB alpha-free `.brandassets` icons, `#if DEBUG` fixture isolation).
- Graduated `pyproject.toml`, `uv.lock`, `OmakasePlusPhone`, `OmakasePlusTV`, and `README.md` to `1.0.0`.

### Fixed

- Unified `OMAKASE_PLUS_PRIVATE` truthy flag parsing across `avatar.py`, `connections.py`, `agent_service.py`, and `routes.py` (`private_plus_enabled()`).
- Hardened `web/outbound.py` (blocking cloud metadata, link-local, multicast, and transition IPv6 ranges even when `allow_private=True`) and `plus/plex.py` (`trust_env=False`, `follow_redirects=False`).
- Enforced fail-closed startup in `plus/secrets.py` when `OMAKASE_ENV=production` lacks `OMAKASE_PLUS_MASTER_KEY`, guarded malformed JSON payloads in `routes.py` (`plan_api` and `plan_and_download`), standardized login rate-limit timestamps on `time.monotonic()`, partitioned device pairing/code-redemption rate limits per client IP in `native_tv_test.py`, and removed dead `OMAKASE_ZURG_ROOT` / unused `.env.example` variables.
- Resolved duplicate `.scrollTransition` opacity compounding on iOS Home cards, dismissed Settings server-add sheets cleanly, prevented duplicate Top Shelf watchlist target collisions in Demo Mode, and added `TEST_RUNNER_OMAKASE_SHOWCASE_DEMO=1` to simulator showcase captures.
- Fixed local-storage Next Episode (`next_watch_path`) resolution in `native_tv_library.py` and web TV Next/Previous navigation in `debrid_routes.py` so anime and TV series stored on local NAS storage expose adjacent episodes cleanly instead of returning empty Real-Debrid lookups.
- Hardened Apple TV playback recovery (`PlanExpiryRecovery.isRecoverablePassLoss`, `PlaybackSession`, `LiveTestScreen`) to automatically reopen a single fresh playback pass at the last reliable position if an active stream loses its server-side pass (`-12938` / HTTP `404`/`410`).
- Fixed intermittent subtitle dropouts during long continuous Apple TV playback (`native_hls.py`) by evicting all passed spool segments across multi-window jumps in `_ContinuousSession._retain()`, exempting lightweight `subtitles_only` slices from `_SPOOL_TOTAL_LIMIT`, and trimming passed windows before raising `global_budget`.

## 0.10.14 - 2026-12-05

### Fixed

- Formatted Radarr/Sonarr queue states with clean spacing and accurate status classification in `transfer_activity.py` (`Import blocked` when `.exe`/warnings block import instead of `Importpending`, `Import pending` when awaiting normal import, spaced `Client unavailable`), and marked long-stuck `metaDL` magnets with 0 connected seeders as stalled.

### Changed

- Added `scripts/select_tests.py` and tiered change detection (`changes` + `CI Gate`) in `.github/workflows/ci.yml` so scoped PRs run only affected gates and targeted pytest suites while `main` pushes and core-infra PRs run the full matrix and coverage check.

## 0.10.13 - 2026-12-05

### Fixed

- Upgraded anime detail banner lookups (`posters.banner_bytes`) to check `api.ani.zip` for 16:9 Fanart backdrops and persist `.backdrop.image` even when a cropped `{anilist_id}.banner.image` is already cached on disk, falling back cleanly to the cached banner when no Fanart is available.

## 0.10.12 - 2026-12-05

### Added

- Upgraded the iPhone (`OmakasePlusPhone`) and Apple TV (`OmakasePlusTV`) apps and `QualificationCore` with persistent CryptoKit SHA-256 disk artwork caching, in-flight request coalescing, foreground shelf/grid/episode prefetching, compact `w500`/`w1280` TMDB sizing, Obsidian Cinema palette alignment, persistent Home Spotlight category selection (`Auto`, `Anime`, `Movies`, `TV Shows`), Continue Watching removal (`POST /home/continue/hide`), and Request release/airing details.
- Backfilled anime episode titles, summaries, and runtimes from `api.ani.zip` alongside local/Plex storage lookups, and sourced crisp 16:9 Fanart backdrops for anime detail banners (`posters.py`).

### Fixed

- Separated concurrent native artwork downloads (`Semaphore(16)`) from FFmpeg local frame extraction (`Semaphore(4)`), converted large native `/artwork/` and `/watchlist/` responses to compact WebP (`optimized_artwork`), and translated Continue Watching `episode_artwork` paths in `native_tv_test.py`.
- Prevented queued local FFmpeg frame extractions from expiring behind active workers by scoping per-slot timeouts inside the semaphore, adding `-threads 2` and faster `thumbnail=6` scaling, and lowering timeout negative cooldowns to 5 seconds so every episode in a season loads reliably.
- Enriched `More Like This` anime recommendations (`discover_hub.py`) with prequel and shared-genre catalog fallbacks so sequel and seasonal detail views stay populated after watched/library exclusions.
- Compacted the anime detail hero and Viewing Progress / Watch on Apple TV action controls (`title.html`, `series-detail.css`), added a crisp poster thumbnail in the hero header, and styled restored episode titles cleanly.

## 0.10.11 - 2026-12-05

### Fixed

- Preserved intraword apostrophes across release-title normalization (`identity.py`) so targets with possessive punctuation such as `Kuroko's Basketball: Last Game` match releases spelling `Kurokos`, and exempted `MOVIE` monitors with `season > 1` from `AMBIGUOUS_TARGET_IDENTITY`.
- Passed `media_format` into `candidate_from_torrent` during catalog search (`catalog.py`) so single feature-film releases without episode numbers receive `frozenset({1})` coverage when non-batch and free of season markers.

## 0.10.10 - 2026-12-05

### Fixed

- Fixed case-sensitive hash filtering inside `QBittorrentProvider.delete_category_items` so lowercase hashes returned by the qBittorrent API match normalized uppercase hashes during TV/movie deletion cleanup.
- Fixed live active-transfer matching and readout fields on Request Detail (`request_status.py`, `request_detail.html`, `request-timeline.js`) to match all anime `search_titles` aliases and display `/plus/api/transfers/live` progress, size, speed, ETA, and seeder health cleanly.

## 0.10.9 - 2026-12-05

### Fixed

- Guarded `tv_provider_requests.refresh()` and `_refresh_local_pending()` against `tv_provider_requests` foreign-key failures on ongoing `tv_catalog` shows that have no parent `for_you_requests` row, keeping scheduled local TV episode checks and Sonarr search triggers healthy without creating phantom request rows.
- Eliminated redundant AniList GraphQL poster lookups causing `429 Too Many Requests` errors and missing `More Like This` artwork by caching validated CDN image URLs (`posters.remember_artwork_url`), bounding concurrent GraphQL poster fetches, retrying `429` once in `direct._post`, and showing a clean rate-limit message instead of raw HTTP exceptions.
- Updated `delete_arr_and_qb_torrents` (`for_you.py`, `qbittorrent.py`, `tv_routes.py`, `movies_routes.py`) to sweep both active Arr queue hashes and orphaned `sonarr`/`radarr`-category torrents matching the deleted title so stalled or queued downloads are completely removed when deleting TV shows or movies.
- Fixed clipped `List status` dropdown menus and cramped form spacing inside detail-page Track panels (`series-detail.css`).
- Restored crisp `object-fit: contain` poster fallback framing on `om-card-art--poster` and tried episode stills with series banner and poster fallbacks across Home Continue Watching cards and the Home Spotlight banner.
- Registered personal anime monitor enrollments (`_enroll_media_target` and `for_you._enroll_anime`) in `legacy_language_monitors` so personal anime requests run cleanly even when saved language preferences exist.

### Added

- Added persistent default Home Spotlight category selection (`Auto`, `Anime`, `TV Shows`, `Movies`) saved per viewer in `viewer_home_layout` via `POST /plus/home/spotlight`, Home pill clicks, and the Edit Home dialog.
- Added `Remove from Continue Watching` to Home card 3-dot menus (`POST /plus/home/continue/hide`) without deleting library files or watch history.
- Removed the Home `Waiting on a few things` and `Recent changes` strips in favor of high-signal `Request issue` alerts in the top-right Notification Center for persistently failing requests.
- Enhanced Request Detail pages (`request_detail.html`, `request-timeline.js`, `request_status.py`) with live active-download progress bars, speeds, ETAs, airing metadata, and per-episode status checklists for anime requests.

## 0.10.8 - 2026-12-05

### Fixed

- Added spelling and double-letter query recovery across global search, library search, and AniList search (`library_search.py`, `catalog_search.py`, `direct.py`, `search_routes.py`) so queries such as `The Vermilion Mask` reliably locate matching titles (`The Vermillion Mask`).
- Wired airing anime episode checks, periodic releasing checks, and `local_publisher.publish_local_download()` inside `media_sync.py` (alongside TV and Sonarr checks in `tv_service.py` and `tv_provider_requests.py`) so ongoing series fetch and publish new episodes to local storage cleanly.
- Fixed Continue Watching lifecycle on caught-up airing series so titles clear once the viewer catches up and resurface in exact `last_watch_at` order as soon as a newly aired episode is playable (`web_playback_navigation.py`, `product_views.py`, `home_shell.py`).
- Fixed `discover_hub.similar_titles(kind="movie")` exclusion SQL to query `movie_requests`, `movie_verifications`, and `movie_plex_history` cleanly.
- Reordered local NAS storage capacity labels in `local_library.py`, `requests.html`, `requests.js`, and settings panels to show space used first followed by percentage free.

### Added

- Added local FFmpeg episode frame thumbnail extraction (`history_artwork.py`) sampling 22% to 48% frames across Anime, TV, History, and native clients.
- Added the personalized `More Like This` rail (`/plus/similar/{kind}/{media_id}`, `_similar_rail.html`, `more-like-this.js`) on Anime, TV, and Movie detail pages while excluding already watched, owned, and dismissed titles.
- Added horizontal sub-tabs (`settings_subtabs`) and `sessionStorage` sidebar scroll position retention across Settings (`_settings_nav.html`, `product-shell.js`).

### Changed

- Rolled out the Obsidian Cinema dark visual system (`#090b10` canvas, `#12151e` card surfaces, 1px hairline borders, `#c3b1ff` primary actions, flat backdrop) across the web app (`product-shell.css`, `atmosphere.css`, `overview.css`).
- Replaced the rotating Home hero controls with a static Up Next Spotlight banner and manual domain switcher pills (`Anime`, `Movies`, `TV Shows`).
- Redesigned Anime, TV, and Movie detail pages with a borderless dissolving hero banner, two-column synopsis and facts row, and an integrated inline TV season picker toolbar (`series-detail.css`, `_season_picker.html`).
- Refined Package Receipts to use calm neutral slate styling on recoverable items (`data-status-tone="recoverable"`, compact two-zone cards), collapsed zero-count Request categories (`.requests-category.is-empty`), removed redundant 100% progress bars on Request history cards, and consolidated Settings into 6 categories (`Workspace` and `System`).

## 0.10.7 - 2026-12-04

### Fixed

- Handled AniList GraphQL HTTP `404` (`Not Found.`) `MediaList` responses cleanly as missing list entries (`None`) in `anilist.get_authenticated_media_entry` and `anilist.add_to_planning` so newly watched anime seasons create their initial AniList progress entry via `SaveMediaListEntry`.
- Replaced stale cloud-transfer wording (`Cloud transfer active` / `Downloaded to cloud storage`) on local-storage requests in `request_status.decorate_display` and wired `for_you.retry_request` on `local_route` to search via Radarr/Sonarr.

### Added

- Pulled live qBittorrent `num_seeds`, `num_complete`, `num_leechs`, `num_incomplete`, and swarm `availability` into `transfer_activity` with explicit `seeder_health`, `problem_reason`, and Arr `errorMessage` diagnostics on `/plus/requests` (`By title` and `By torrent & file`).
- Added `for_you.delete_request` and `POST /plus/requests/{kind}/{title_id}/delete` with an inline CSP-clean delete menu on request cards and detail pages so incomplete or partial requests (and their downloaded files) can be removed cleanly across Sonarr, Radarr, qBittorrent, NAS, and local state.
- Added semantic color coding across `/plus/receipts` (`receipts.css` + `receipts.html`) and `/plus/requests` (`requests.css` + `requests.html` + `requests.js`) for active, deleted, re-downloading, media domain, seeder health, and stall diagnostics.

## 0.10.6 - 2026-12-03

### Fixed

- Recognized `"local-storage"` player session snapshots in `web_playback_routes._cloud_snapshot` so `/plus/api/playback/sessions/{sid}/events` and `/close` persist local-storage playback progress instead of returning `404 Not Found`.
- Recognized active `"local-storage"` playback holds in `completion_cleanup.has_active_playback_hold` using `local_library.LOCAL_ACCOUNT`.
- Fixed Apple TV and iPhone local-storage playback in `native_tv_test.py` and `direct_stream.py`: resolved local anime identity via `anilist_id` and `season_number`, prevented missing local files from falling through to Plex errors, added `local://v1/` container resolution and byte-range forwarding in `direct_stream.open_direct`, passed saved resume offsets to warm native HLS streams, and mirrored resume checkpoints with `cloud_progress`.
- Updated `PhonePlayerView.swift` on iOS to set `preferredForwardBufferDuration = 30`, enable stall minimization, and use keyframe tolerance on HLS resume and skip-intro seeks.

## 0.10.5 - 2026-12-03

### Fixed

- Added `"receipts.css": "text/css"` to the explicit static-asset allowlist in `routes.py` so `/plus/static/receipts.css` serves with `200 text/css` instead of `404 application/json` under strict MIME checking.

## 0.10.4 - 2026-12-03

### Added

- Rebuilt `/plus/requests` around an accessible `By title` and `By torrent & file` segmented tablist with 2-column poster cards on desktop, inline per-title live transfer speed pills (`by_title`), torrent status filter chips (`All`, `Downloading`, `Queued`, `Stalled`), and a dedicated `receipts.css` stylesheet driving a responsive 2-column `/plus/receipts` card grid with clean display titles and summary KPIs.

### Fixed

- Deduplicated matching qBittorrent and Radarr/Sonarr queue entries by torrent hash in `transfer_activity.collect_live_transfers` so merged rows retain clean episode titles alongside live download speeds and ETAs.
- Eliminated inline `style=` and `onerror=` attributes across `/plus/requests`, `/plus/requests/*`, and `/plus/receipts` using native `<progress>` elements and CSP-safe event listeners.
- Updated `QBittorrentProvider` (`providers/qbittorrent.py`) for qBittorrent `v5.3.0` (`WebAPI 2.16.2`) so `acquire()` accepts the JSON `added_torrent_ids` response from `/api/v2/torrents/add` and `_require_scoped()` permits an empty `content_path` while torrents are `queuedDL` or `metaDL`.
- Updated `README.md` with Beta status, evergreen release links, and local NAS storage documentation.

## 0.10.3 - 2026-12-03

### Changed

- Unified Settings and Connections card surfaces (`#171f30` panels on `#0f141e` slate canvas), fixed Playback source custom listbox stacking above neighboring panels, standardized 2-column desktop Connection grids and row-1 header/status pill alignment, promoted `Save playback source` to primary styling, and clarified `% used` labels on `/plus/requests` and `/plus/settings/storage`.
- Optimized local NAS media delivery and seek latency: 1 MiB ZFS-aligned streaming reads (`open_local`), 4s periodic re-authorization cadence, O(1) `by_uri` lookup with 30s scan TTL in `local_library.py`, `video.preload = 'auto'`, and faster Shaka streaming buffer targets (`rebufferingGoal: 0.5`, `bufferingGoal: 30`).

### Fixed

- Excluded `USER_REMOVAL_COMPLETE` inactive monitors from Home `Waiting on a few things` (`product_views.py`) so deleted titles never resurface on the home screen.
- Added `"Local storage"` source binding, live disk episode overlay (`project_library`), and direct local refresh (`refresh`) in `tv_provider_requests.py`, `for_you.py`, and `request_status.py` so `/plus/requests` displays accurate local NAS episode progress and never falls back to stale `"Riven is checking"` status when local playback is active.

## 0.10.2 - 2026-12-03

### Fixed

- Serve direct `.mkv`, `.m4v`, `.mov`, `.webm`, and `.ts` local media files in `web_playback_delivery.open_local` (normalizing `path.suffix.lower()`), fixing 404 errors when TV or anime direct local playback is selected.
- Read `completed_bytes` (with `transferred_bytes` fallback) in `transfer_activity._read_migration_progress` so `/plus/api/transfers/live` and `/plus/requests` report live NAS migration percentages and `MB/s` transfer speeds.

## 0.10.1 - 2026-12-03

### Added

- Added live download and NAS storage transfer telemetry (`/plus/api/transfers/live`, `transfer_activity.py`) displaying live qBittorrent download/upload speeds (`MB/s`), Radarr/Sonarr active queue items, NAS migration progress/transfer speed, and free/used capacity on `/plus/requests`.
- Added official unmodified service logos (`qbittorrent.png`, `radarr.png`, `sonarr.png`) and visual NAS disk/pipeline cards on `/plus/settings` and `/plus/settings/storage`.

### Changed

- Unified `.product-masthead.collection-masthead` alignment, height, spacing, and primary CTA buttons across Anime (`/plus/library`), Movies (`/plus/movies`), TV Shows (`/plus/tv`), Requests (`/plus/requests`), and Package Receipts (`/plus/receipts`), removing the divergent TV masthead wrapper.
- Redesigned Settings overview (`_settings_overview.html`) and Storage & downloads (`_settings_storage.html`) with live NAS disk stats and service status, reordered `/plus/settings/connections` to lead with local automation (`qBittorrent`, `Radarr`, `Sonarr`), and replaced remaining hardcoded `"Real-Debrid"` labels with local storage copy when local playback is active.

### Fixed

- Allow `qbittorrent`, `radarr`, and `sonarr` connections to save, inspect scopes, and persist tested health states in `user_connection_health` (`073-local-connection-health.sql`, `households.py`) when `OMAKASE_PLUS_HOUSEHOLDS_ENABLED=true`.

## 0.10.0 - 2026-12-03

### Added

- Added Package Receipts (`072-package-receipts.sql`, `package_receipts.py`, `receipts_routes.py`, `receipts.html`, and `/plus/receipts`) recording BTIH hashes, magnet links, release groups, indexers, and per-episode/file mappings (including multi-torrent seasons), mirrored as JSON files under `OMAKASE_RECEIPTS_ROOT`, with 1-click Re-download and migration snapshot import.
- Added full Plex-free local storage playback (`local_library.py`, `providers/playback.py`, `native_hls.py`, `debrid_subs.py`, `debrid_stream.py`, `debrid_routes.py`, `web_playback_routes.py`, `native_tv_library.py`, `native_tv_test.py`) so Anime, Movies, and TV Shows stored under `OMAKASE_LIBRARY_ROOT` stream via fragmented HLS or byte-range direct delivery with WebVTT subtitles while preserving Plex as an optional provider.
- Added qBittorrent 5.3.0 WebAPI authentication compatibility (HTTP `204`), opt-in file deletion (`delete_files`), hardlink local publisher (`local_publisher.py`), Radarr/Sonarr v3 clients (`radarr_sonarr.py`), and `qbittorrent`/`radarr`/`sonarr` integrations in Settings -> Connections.
- Added hover/focus quick-delete controls and menu actions on Home, Anime, Movies, and TV cards (`_home_components.html`, `library.html`, `_movie_components.html`, `tv.html`), unlocked `/remove` routes across all watch statuses (preserving history & ratings), and snapshotted Package Receipts automatically prior to deletion.

## 0.9.5 - 2026-12-02

### Added

- Added `completion_prompt_preferences` (`071-completion-prompt-preferences.sql`, `completion_cleanup.py`) with notifications to rate and confirm media deletion enabled by default (`Notify me to rate and confirm deletion (Default)` in Tracking settings), leaving auto-delete disabled until the owner confirms.
- Expanded `notifications.py` and `notifications.js` to emit combined completion prompts across Anime, Movies, and TV Shows (plus stale refresh on tab return / bell open) linking directly to `/plus/library/{id}/remove`, `/plus/movies/{imdb_id}/remove`, and `/plus/tv/{tmdb_id}/remove`.
- Added guided two-step completion review pages (`media_completion_review.html`, `title_remove.html`) so owners first record an optional score/review and then explicitly click `OK, delete` or `Save rating & keep`, automatically dismissing handled notifications.

## 0.9.4 - 2026-11-30

### Fixed

- Added durable cross-process `native_playback_holds` (`070-native-playback-holds.sql`, `web_playback_store.py`, `native_tv_test.py`) so reaching 85% completion on Apple TV or iPhone defers completion cleanup (`completion_cleanup.py`) and blocks movie cleanup (`movie_cleanup_worker.py`) until playback closes, is replaced, or expires, instead of revoking `/access` (`404`) and queueing deletion mid-episode.
- Added `membership.revision`, `policy.revision`, and Real-Debrid `credential_generation` to web cloud playback sessions (`debrid_routes.py`) and updated `completion_cleanup.has_active_playback_hold()` to recognize both `debrid-cloud` web sessions and paired native devices cleanly without writing to the database.

## 0.9.3 - 2026-11-30

### Fixed

- Cleaned up Omakase+-created Real-Debrid fallback transfers in `tv_fallback.py` and `movie_fallback.py` when they enter `provider_failed`, `file_mismatch`, `stalled`, or `provider_restricted` states (only when the provider torrent ID and infohash match our own submission), and deleted superseded Omakase+-owned single-episode fallback transfers once a season pack finishes downloading.
- Prevented duplicate season-pack or single-episode submissions in `tv_fallback.py` when live Real-Debrid inventory already holds a matching complete/active season pack or multi-season pack.
- Recorded personal anime enrollments (`_enroll_media_target` in `routes.py`) in `for_you_requests` so Season 2 / direct anime additions appear in the Requests dashboard and history alongside For You requests.

## 0.9.2 - 2026-11-29

### Fixed

- Added bounded compact `S02`/`S03` catalog search aliases (`_search_aliases`) in `media_sync.py` so multi-season anime monitors discover standard `S02E01` style release groups (such as `[Judas]`, `[DKB]`, `[ToonsHub]`, and `[Ironclad]`) when `"Season N"` / `"Nth Season"` releases are unavailable or blocked on Real-Debrid.
- Refreshed active `NativeStreams` plan activity (`NativeStreams.touch`) on advancing Apple TV `/resume` checkpoints and `time_control == "playing"` diagnostic heartbeats in `native_tv_test.py` so local LAN streams that buffer more than 4 minutes ahead no longer get reaped as idle (`abandoned`), preventing mid-episode rollbacks and kick-outs while keeping paused-stream idle reclamation intact.

### Changed

- Reduced local and CI pytest runtimes by closing truncated HTTP fixtures immediately in `test_native_hls.py`, eliminating unnecessary 4.5s wall-clock stall sleeps in mocked stall unit tests, collecting `COVERAGE_CORE=sysmon` coverage on Python 3.12 only in `.github/workflows/ci.yml`, and parallelizing the 8 Windows Browser QA scripts.

## 0.9.1 - 2026-11-29

### Changed

- **iPhone (`OmakasePlusPhone`):** Added `PhonePressButtonStyle` press-down response across Home, Library, Discover, and Episode cards; added `#available(iOS 26, *)` Liquid Glass (`Glass.regular.tint().interactive()`) with `.ultraThinMaterial` fallback on floating quick-play and video player overlay controls; moved artwork decoding and thumbnail downsampling off the main actor via `ImageIO` (`CGImageSourceCreateThumbnailAtIndex`) with smooth opacity reveal; added native `.scrollTargetBehavior(.viewAligned)` shelf snapping, `.sensoryFeedback` haptics on tabs, playback, filters, and tracking saves, `.contentTransition(.numericText())` + `.presentationDragIndicator(.visible)` on sheets, `ContentUnavailableView` empty states, and scalable Dynamic Type pairing code typography.
- **Apple TV (`OmakasePlusTV`):** Added shared critically damped focus springs (`TVMotion.focusSpring` / `TVMotion.shelfScroll`), immediate press compression and 10-foot focus depth shadows on `TVActionStyle` and `TVLibraryTileStyle`, `#available(tvOS 26, *)` interactive Liquid Glass highlights on focused action chrome and `EpisodeDetailsOverlay` (with `.ultraThinMaterial` dimming backdrop), smooth backdrop opacity cross-fade on Home hero settling plus a hero `More info` action (`home-hero-info`), focused border parity on Library posters, `@ScaledMetric` / semantic display typography for Larger Text support, and `accessibilityReduceMotion` gating on `TVPlaybackLoading`.

## 0.9.0 - 2026-11-29

### Added

- Added shared library-aware, typo-tolerant fuzzy catalog search (`library_search.py`) across Anime, Movies, and TV Shows so local library titles (including aliases and 1-character typos such as `wild lost boss` -> `A Wild Last Boss Appeared!`) always surface with watch progress and trigger clean-title remote lookups for sequels across every web page and native `/catalog-search`.
- Enriched `/plus/api/native-tv-test/v1/library/home` (`enrich_home_metadata`) with `summary`, `year`, `genres`, `rating`, `watch_status`, `tmdb_id`, `anilist_id`, `progress_episodes`, and `episode_total` so Home cards open full Title Info without an extra round-trip.

### Changed

- Updated Web Home cards (`_home_components.html`) and iPhone Home (`PhoneHomeView.swift`) so tapping/clicking a Home card opens Title Info, with a dedicated quick-play button on playable artwork (and a `More info` button on the iPhone Home hero).
- Simplified the iPhone Library screen (`PhoneLibraryView.swift`) to a single segmented control (`Anime | Movies | TV Shows`) and moved `Collection / Watching / Watched` into a compact top-right filter menu (`phone.library.viewFilter`), plus updated Library Continue Watching cards to open Title Info on tap with a quick-play badge.
- Consolidated TestFlight shell helpers into `scripts/lib/testflight_common.sh`, added `scripts/asc_cleanup_ephemeral_dev_certs.py` so ephemeral CI runs automatically revoke any `Created via API` Development certificates they mint, and added the sequential `.github/workflows/apple-testflight.yml` dispatch workflow (`platform=all|ios|tvos`, optional `prune_stale_certs`).

### Fixed

- Fixed `AniList #...` title fallbacks in Recently Watched, Activity, and Personal History (`viewing_history.py`, `product_views.py`, `household_routes.py`, `discover_tracking.py`) by storing titles in `watch_events.payload_json` and falling back through `media_monitors`, `watch_library_links`, `anilist_plannings`, and `recommendation_feedback`.
- Fixed stuck movie requests (`movie_fallback.py`, `request_status.py`) by verifying `existing_copy` transfers against live downloaded Real-Debrid inventory, adopting in-progress cloud transfers instead of freezing, and moving exhausted candidate sets to `Needs attention`.

## 0.8.0 - 2026-11-27

### Added

- Added shared Discover and native tracking endpoint `POST /plus/api/native-tv-test/v1/library/track` backed by `omakase.plus.discover_tracking`, enabling iOS and Apple TV to save Anime, Movie, and TV watch status, episode progress, `/ 10` ratings, AniList OAuth sync, and `Not for me` dismissals without queuing downloads.
- Added iPhone (`OmakasePlusPhone` 0.8.0) `PhoneRequestDetailView` (tappable from Requests with stage-by-stage timeline, timestamps, reason, fallback search/transfer details, TV episode progress, `Check status`, and `Open in Library`), `PhoneCatalogDetailView` (tappable from Discover & Search with full metadata, synopsis, Request actions, `Watch Trailer` in `SFSafariViewController`, `Track & rate` sheet, and `Not for me`), and `PhoneTrackSheet`.
- Added Apple TV (`OmakasePlusTV` 0.8.0) visual stage timelines, posters, TV episode progress, and `Open in Library` in `TVRequestsScreen`, plus rich metadata badges and Siri-Remote-friendly `Mark Watched`, `Rate / 10`, and `Not for me` actions in `TVForYouScreen` and title details.
- Added unified `Collection`, `Watching`, and `Watched` library filter views across native `/catalog?view=...` and both iPhone and Apple TV apps, preserving watched titles even after cloud copies are cleaned up.

### Changed

- Enriched `/plus/api/native-tv-test/v1/library/for-you`, `/catalog-search`, `/requests`, and `/catalog` payloads with backward-compatible optional metadata (`year`, `format`, `episodes`, `score`, `score_label`, `genres`, `airing`, validated `trailer_id`, `tmdb_id`, `anilist_id`, `watch_status`, `rating`, `library_id`, and `episodes_ready`/`episodes_expected`) and extended `QualificationCore` models and `LiveLibraryClient`.

## 0.7.0 - 2026-11-26

### Added

- Added direct For You status, episode progress, rating, and dismissal tracking (`#track-modal`, `catalog_anime.html`, and `POST /plus/api/discover/track`) with AniList OAuth writeback (`SaveMediaListEntry`) plus local Anime, Movie, and TV tracking without queuing downloads.
- Added proof-backed Real-Debrid Watched bulk cleanup (`media_cleanup_bulk.py`, `media_bulk_cleanup.html`, `/plus/movies/completed/cleanup/{preview,execute}`, and `/plus/tv/completed/cleanup/{preview,execute}`) along with single-title cloud copy removal links on `movie_detail.html` and `tv_detail.html` while keeping watch history and ratings intact.
- Added a connected AI provider strip with brand SVG logos (`DeepSeek`, `OpenAI`, `Anthropic`, `Google Gemini`, `Ollama`, and `Codex`) and connection status on AI Recommendations (`/plus/discover?mode=recommend`).

### Changed

- Unified Collection, Watching, and Watched tab headings, empty states, and clean in-card `.cleanup-select-pill` plus `Select all` cleanup controls across Anime, Movies, and TV Shows, replacing the poster-corner circle overlay.
- Upgraded every `<select>` menu across Omakase Plus to the unified dark `.app-listbox` menu (`listbox.js`) and disabled browser autofill history popups (`autocomplete="off"`) on Find Anime and non-authentication search inputs.
- Eager-loaded the top 6 For You cards per tab and added shared HTTP client pooling plus bounded missing-banner negative caching in `posters.py`.

### Fixed

- Fixed the TV Shows For You `500` failure by reading `title` and `name` from `tv_catalog.metadata_json` in `_seed_tv`.
- Fixed missing posters on Movie `Because You Liked ...` shelves by persisting fetched Seerr/TMDB metadata into `movie_catalog` and parallelizing detail lookups.
- Fixed missing wide hero banners on catalog anime detail pages (`isolation: isolate` on `.series-hero`) and eliminated stuck purple focus contours on For You cards after mouse click and Back navigation.
- Fixed the vertical whitespace gap on AI Recommendations when expanding `Your taste notes` and aligned remaining accent styling with Omakase lavender.

## 0.6.0 - 2026-11-26

### Added

- Upgraded **For You** with multi-shelf personalized rails across Anime, Movies, and TV Shows (`Top Picks for You`, `Because You Liked ...` collaborative recommendations, `Hidden Gems` / `Critically Acclaimed`, `Airing This Season` / `New Releases`, and `AI Tasting Menu`) plus multi-signal affinity scoring across genres, studios, non-spoiler tags, ratings, and collaborative picks.
- Added per-category **Edit For You** shelf customization (`viewer_discover_layout`, `POST /plus/discover/layout`) mirroring **Edit Home**, allowing every profile to reorder or hide shelves independently on Anime, Movies, and TV Shows.
- Added optional automatic AI recommendation refresh scheduling (`discover_refresh_settings`, `POST /plus/discover/refresh-settings`) supporting `Manual only`, `When new watches or ratings arrive`, and `Weekly background check`, with signal-change tracking across all media domains.
- Integrated official YouTube trailers (`trailers.py`) across Anime (AniList), Movies, and TV Shows (Seerr/TMDB) with an inline dark `youtube-nocookie.com` **Watch trailer** modal (`#trailer-modal`), strict YouTube ID validation, `frame-src` CSP scoping, and direct **Open on YouTube** fallback.
- Database migration `069-for-you-layout-and-refresh.sql`.

### Changed

- Unified the **For You** page header actions (`Edit For You` and context-aware `AI Picks`), removed the Anime-only `Find anime` header override and Movies-only inline filter link, and standardized card metadata (`format`, `year`, `episodes`, `score%`), card **Options** (`Watch trailer`, `Already watched`, `Not for me`), and live card removal across all three media tabs.
- Rebuilt `catalog_anime.html` onto the shared compact backdrop title detail hero (`_title_detail.html` and `series-detail.css`) and wired `?from=discover` back navigation across Anime, Movies, and TV detail views.

### Fixed

- Fixed `/plus/api/feedback` so marking a For You movie or TV card as `Already watched` records cleanly locally without triggering AniList/MAL tracker queue errors.
- Guarded `ops/release/build_image.py` to preserve an extra tag (`omakase-plus:prior-<id>`) on any running container's image before rebuilding over an identical revision tag.

## 0.5.0 - 2026-11-26

### Added

- Native iPhone app (`ios-source/`, iOS V1) sharing `QualificationCore` with Apple TV, supporting one-time pairing codes, Keychain credential persistence, household profile switching, Home shelves, synced Edit Home, library browsing, Requests posters, native `AVPlayerViewController`, and GitHub Actions TestFlight Cloud Signing (`.github/workflows/ios-testflight.yml`).
- Public GHCR container image publishing (`ghcr.io/jhinxdev/omakase-plus` via `.github/workflows/docker-publish.yml`), interactive Docker quick installer (`install.sh`), and automated tag-triggered GitHub Releases (`.github/workflows/release.yml` and `ops/release/github_release_notes.py`).
- Live authenticated benchmark suite (`ops/benchmark_live.py`) and requests hit-rate overhaul: tiered release fallback, multi-attempt movie fallback with a 60-second cooldown, TV season-pack acquisition, international and original title search, automatic stale Riven escalation, and Prowlarr search metadata.
- Apple TV (`OmakasePlusTV`) native `AVPlayer` playback (dropping `TVVLCKit`), verified Skip Intro during opening markers, 10-second Up Next auto-play countdown, Audio and Subtitle language pickers in Settings, TV season selector, Media Info inspector, and Internal TestFlight Cloud Signing (`.github/workflows/tvos-testflight.yml`).
- Database migrations `057` through `068` covering native watch-credit intent, For You requests, synced Home layout, request candidates, TV collection additions, movie and TV fallback transfers, title reviews, Real-Debrid completion cleanup, season packs, and multi-attempt movie fallback.

### Changed

- Unified Anime, Movies, and TV Shows browse search/filter pop-ups and compact backdrop title detail heroes (`_title_detail.html` and `series-detail.css`), removing Anime's legacy `Overview | Episodes` bar and raw browse-card quality badges while listing exact 720p fallback episode numbers on detail pages when present.
- Redesigned Requests with plain-English status pills, TV episode progress bars, submitter and activity records, verified Real-Debrid episode visibility during Riven outages, and collapsible diagnostics; separated History into viewing, library activity, and collection changes.
- Tuned SQLite WAL and cache PRAGMAs, batched library queries, added a shared loop-scoped HTTP/2 connection pool and 20-second Real-Debrid downloads cache, pre-warmed playback startup, raised PGS caption extraction timeout to 20 seconds, and retired legacy HLS/dashboard paths (`prepared_hls.py`, `debrid_seek.py`, `debrid-player.js`, `/cloud/player`, and `dashboard.html`).
- Refreshed the public README, `v6` redacted showcase captures, Bring Your Own Media documentation, Compose chain collapse (`ops/release/collapse.py` and `promote.py --collapse-chain`), CI pip/Buildx caching, and the embedded YouTube walkthrough.

### Fixed

- Fixed the `Dim artwork` toggle in the user account menu so clicking persists and updates the page immediately instead of navigating away.
- Fixed Real-Debrid completion review cleanup so removing media queues provider cleanup reliably, dismisses the completed notification immediately, and replaces the ambiguous `Cancel` button with a clear `Back` action.
- Fixed web player unbuffered VOD HLS seeking without reloading `index.m3u8`, parallel cloud subtitle state synchronization, Shaka `playbackRate == 0` telemetry filtering, `data:` URI `media-src` CSP support in `omakase.plus.web_security`, and Settings validation and reset alignment.
- Fixed Apple TV focus rendering, Top Shelf artwork framing, duplicate Up Next overlays, and `UIRequiredDeviceCapabilities` (`arm64`) plus `ITSAppUsesNonExemptEncryption = false` for App Store Connect TestFlight uploads.
- Fixed CI reliability by skipping `ffmpeg`-dependent media tests when `ffmpeg` is absent, guarding cancelled warm tasks, and running performance budgets sequentially after parallel `pytest-xdist`.

## 0.4.12 - 2026-11-12

### Added

- Apple TV playback now credits movie and TV completions at the same 85 percent
  threshold as anime. Movie History, TV episode History and Continue Watching
  ordering update on the server without a native rebuild.
- Migration 056 records the Apple TV source detail on movie and TV history rows
  while preserving existing Plex and manual values.
- HEVC Real-Debrid copies now get a seekable timeline of exact six-second H.264
  segments generated from the direct file. Far-forward seeks work instead of
  erroring; a far segment takes about eight seconds to prepare at 720p.

### Fixed

- Large HEVC TV files can use the native Apple TV HLS path and avoid the Plex
  CPU transcode path.

## 0.4.11 - 2026-11-12

### Fixed

- HEVC HLS master playlists now include deterministic video and audio
  `CODECS` hints even when the local ffmpeg omits them, covering HDR, SDR,
  muxed and alternate-audio variants.
- Apple TV playback now credits anime progress at the same 85 percent
  threshold as the web player. It updates the local watch entry, History and
  Continue Watching order, and queues the AniList progress outbox.
- Ruff formatting and the native TV environment reference are now clean in CI.

### Changed

- The README setup visual is rebuilt with the current Plex-optional,
  Real-Debrid and Apple TV source choices, using the projects' real logos.

## 0.4.10 - 2026-11-12

### Added

- Native Apple TV library with one-time device pairing, Anime, Movies and TV
  shelves, title details, resume sync, a next-episode control and automatic
  refresh after playback.
- Standalone Real-Debrid playback on the web and Apple TV. Matched anime,
  movie and TV entries resolve to one exact Real-Debrid file, with Plex-only,
  Real-Debrid-only and Auto source modes. Plex and a NAS stay optional.
- Embedded text subtitle extraction from Real-Debrid files, exposed as HLS
  subtitle tracks with a player picker, English auto-selection and an
  always-on subtitle setting.
- Quiet next-episode preloading near the end of an episode, plus catalog and
  series-page warming so the likely next item is ready.
- Seekable H.264 playback built from the Real-Debrid file's own keyframe index,
  with on-demand ffmpeg segments and look-ahead caching. A 33-minute seek
  returned a playable H.264/E-AC3 segment in about 9.6 seconds.
- A looping loading animation after roughly ten seconds of waiting, an
  icon-only spinning Refresh control, and Back returning to the series page
  before the shelf.
- Apple TV playback now credits anime progress at the same 85 percent
  completion threshold as the web player, updates History and Continue
  Watching order, and queues the AniList progress sync.

### Changed

- Play replies return before the cold first segment is ready and warm it in the
  background. Measured warm or preloaded starts dropped from about 12.5 seconds
  to 1.2 to 2.0 seconds, with cached first segments in milliseconds.
- The Cloud tab is removed from the Apple TV app; source information lives in
  Settings, with Cloud files still available from the web app.
- The public README and new Apple TV and Real-Debrid pages describe the current
  source modes, subtitles, fast starts, seeking and remaining limits.

### Known limitations

- HEVC titles currently keep the provider transcode path while HEVC fragment
  timestamps are corrected, so long forward seeks on those titles remain
  limited.
- Movies whose only subtitles are image-based PGS tracks have no text subtitle
  track until an OCR or burn-in fallback is added.

## 0.4.9 - 2026-11-09

### Added

- Home shows Play or Resume on the artwork with the episode number, and episode
  lists use a consistent play control.
- For You allocates unique anime across personalized, genre, airing and film
  shelves. Already watched titles offer an optional score before saving.
- Settings opens on a directory, with picture quality and fallback choices
  first and advanced download rules separate.

### Changed

- The player shows the full episode length while the stream prepares, and the
  Windows Chromium player composites styled subtitles with the picture.
- After marking a movie watched, Omakase offers a read-only review of its exact
  Plex copy while keeping watch history and rating.

## 0.4.8 - 2026-11-09

### Added

- For You poster shelves for continuing titles, recommendations, favourite
  genres, airing anime and films, plus a catalogue-backed movie and TV shelf.
- Ask opens a menu for the separate AI recommendation flow.

### Fixed

- The optional HLS player retries a transient startup timeout once and
  distinguishes it from an unsupported codec.
- FFmpeg publishes complete HLS segments, and styled subtitles prepare
  independently so video can play while subtitles load or are unavailable.
- A transient publication conflict retries safely while account and media
  access checks still apply.

## 0.4.7 - 2026-11-06


### Fixed

- Seeking beyond the currently buffered HLS segments now briefly reloads the same media at the requested timeline position through Shaka. A seek to 10 minutes lands at 10 minutes even when the MSE buffer only reached 4 minutes, instead of clamping to the buffer edge. The progress session and styled subtitle overlay remain attached.
## 0.4.6 - 2026-11-06

### Fixed

- The player timeline now uses the larger of the media element duration and Shaka's reported seek range, and seeks through the native media element path used by Shaka's own controls. It no longer calls a nonexistent player.seek API.
- Keyboard Home and End use the same server timeline duration.
## 0.4.5 - 2026-11-06

### Fixed

- The Plus Content-Security-Policy now includes `'wasm-unsafe-eval'` in `script-src`, which the styled ASS subtitle renderer needs to compile its WebAssembly worker. Without it, attached subtitles failed with "Styled subtitles cannot display in this playback mode".
## 0.4.4 - 2026-11-06

### Fixed

- The streaming subtitle endpoint now returns 404 until the background ASS extraction has written non-empty output. Previously the empty placeholder could be attached by the player and produce a styled-subtitle error at playback start.
- The Plus Content-Security-Policy now allows same-origin `blob:` URLs for media and workers, which Shaka MediaSource requires. Without it, playback stalled before requesting the HLS playlist.
## 0.4.3 - 2026-11-06

### Added

- Direct-stream HLS playback for MKV sources in supported browsers. Playback starts
  after the first few segments instead of preparing a complete copy, so large anime
  episodes and movies are no longer limited by the prepared-remux size cap. Seeking
  works as segments become available and becomes fully available when the stream
  completes.
- Background ASS subtitle extraction for streaming sessions, attached through the
  existing styled-subtitle renderer when ready.
- `OMAKASE_PLAYBACK_STREAMING`, `OMAKASE_PLAYBACK_STREAM_CACHE_ROOT` and
  `OMAKASE_PLAYBACK_STREAM_CACHE_MAX_BYTES` configuration for the stream cache.

### Changed

- Prepared copy-remux remains available for browsers or sources where streaming is
  unavailable. Plex remains the explicit fallback for unsupported codecs.

## 0.4.2 - 2026-11-06

### Added

- A branded browser 404 page inside the Plus product. Machine clients still
  receive the JSON `{"detail": "Not Found"}` response.
- A signed-out notice on the sign-in page.

### Changed

- Logout now returns to `/plus/login` instead of the legacy unauthenticated
  root.
- The package `__version__` and `pyproject.toml` version are synchronized at
  0.4.2.

### Security

- Signup applies the same minimum password policy as password changes
  (8 to 1024 characters).
- Sessions now have an absolute lifetime in addition to the sliding idle
  lifetime. `OMAKASE_SESSION_ABSOLUTE_DAYS` defaults to 365 and is bounded to
  7 through 730 days.
- Login throttling prunes stale entries and caps tracked source addresses at
  4096 to bound memory use.

## 0.4.1 - 2026-11-06

### Added

- Settings, Security page with password change and sign out other sessions.
- Password changes revoke every other session.
- Operator recovery commands: `python -m omakase.plus.admin set-password` and
  `revoke-sessions`.

### Documentation

- Public changelog and security guide updated with account security and
  recovery limits.

## 0.4.0 - 2026-11-06

### Added

- Optional authenticated in-browser anime web player.
- Documentation site refresh, public trust pages and release identity.
- Docker build CI gate, hardened repository defaults and dependency security
  settings.

### Fixed

- Public CI reliability, packaging hygiene and the documented release
  surface.






