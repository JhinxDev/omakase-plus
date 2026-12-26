<p align="center">
  <img src="src/omakase/plus/static/omakase-icon.svg" width="88" height="88" alt="Omakase Plus icon" />
</p>

<h1 align="center">Omakase Plus</h1>

<p align="center">
  <strong>Your anime, movies, and TV, organized in one private media hub.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-FF3B5C?style=flat-square" alt="MIT License" /></a>
  <a href="https://github.com/JhinxDev/omakase-plus/releases/latest"><img src="https://img.shields.io/github/v/release/JhinxDev/omakase-plus?label=release&color=7C5CFF&style=flat-square" alt="Latest Release" /></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square" alt="Python 3.11+" /></a>
  <img src="https://img.shields.io/badge/Apple%20TV%20%26%20iOS-SwiftUI-7C5CFF?style=flat-square" alt="Apple TV &amp; iOS" />
  <a href="https://github.com/JhinxDev/omakase-plus/actions/workflows/ci.yml"><img src="https://github.com/JhinxDev/omakase-plus/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/JhinxDev/omakase-plus/actions/workflows/docker-publish.yml"><img src="https://github.com/JhinxDev/omakase-plus/actions/workflows/docker-publish.yml/badge.svg" alt="Container Image" /></a>
</p>

<p align="center">
  <a href="#quick-start">Quick Start</a> ·
  <a href="#how-it-works">How It Works</a> ·
  <a href="#interface-tour">Interface Tour</a> ·
  <a href="#video-overview">Video Overview</a> ·
  <a href="https://omakase-plus.jhinx.dev/docs">Documentation</a> ·
  <a href="docs/apple-tv.md">Apple TV &amp; iOS</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

**Omakase Plus (Early Public Release)** is self-hosted personal media management, discovery, watch tracking, and playback software for the browser, Apple TV, and iPhone. Like Plex, it follows a strict **Bring Your Own Media (BYOM)** model: it ships zero bundled or pre-downloaded media and connects only to folders, libraries, and accounts you own. Built by a solo developer; report edge cases or bugs on [GitHub Issues](https://github.com/JhinxDev/omakase-plus/issues).

![Omakase Plus Home: the title you are watching with a Resume button, and everything else you are in the middle of below it](docs/images/omakase-plus-home-v7.webp)

*The pictures show the app with a sample account. Its history, ratings, and downloads are examples. Artwork and vendor branding belong to their respective owners; see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).*

## Quick start

Launch Omakase Plus in two minutes on any Linux host or homelab server with Docker Engine. The interactive installer pulls `ghcr.io/jhinxdev/omakase-plus:latest`, generates your encryption key, and writes a clean `compose.yaml`:

```sh
curl -fsSL https://omakase-plus.jhinx.dev/install.sh | bash
```

Prefer letting an agent inspect an existing stack first? [Copy the agent setup prompt](docs/setup-with-an-agent.md) to deploy app-only mode cleanly while keeping every secret local.

| Setup path | Start here | What you connect |
| --- | --- | --- |
| App only | `compose.standalone.yaml` | Your own server, watchlists, and optional AniList sync |
| Local NAS storage & downloaders | [Local Storage & Downloads](docs/local-storage-plex-setup.md) | Host media folders with qBittorrent (behind VPN), Radarr, Sonarr, Prowlarr, and Receipts |
| Authorized cloud storage or Plex | [Media connections](docs/media-library-and-connections.md) · [Real-Debrid guide](docs/real-debrid.md) | Optional Real-Debrid playback or an existing Plex library |
| Apple TV & iPhone apps | [Apple TV](docs/apple-tv.md) · [App Store release docs](docs/app-store/README.md) | Xcode / App Store Connect builds (official apps currently in Apple App Review) or instant **Demo Mode** |

<details>
<summary>Manual Docker Compose build &amp; environment setup from source</summary>

Clone the repository and configure your local environment files:

```sh
git clone https://github.com/JhinxDev/omakase-plus.git
cd omakase-plus
[ -e .env.local ] || cp .env.local.example .env.local
[ -e .env.local.secrets ] || cp .env.local.secrets.example .env.local.secrets
chmod 0600 .env.local.secrets
```

Set `OMAKASE_DATA_PATH` and your UID/GID in `.env.local`, generate `OMAKASE_PLUS_MASTER_KEY` per the [getting-started guide](docs/getting-started.md), store secrets in `.env.local.secrets`, and start the container:

```sh
docker compose --env-file .env.local -f compose.standalone.yaml config --quiet
docker compose --env-file .env.local -f compose.standalone.yaml build omakase-plus
docker compose --env-file .env.local -f compose.standalone.yaml up -d
docker inspect omakase-local-app --format '{{.State.Health.Status}}'
```

Open [http://127.0.0.1:8766/plus](http://127.0.0.1:8766/plus), create your administrator account, and follow the 4-step guided onboarding wizard (**Choose a path → Connect → Track and pair → Finish**). Put remote access behind your own authenticated HTTPS reverse proxy or private tunnel. With `OMAKASE_PLUS_PRIVATE=true`, `/` redirects into `/plus`, public BYOK routes stay disabled, and sign-up closes after the first account. To let someone else in, set an invitation code in `OMAKASE_PLUS_INVITE`; they enter it on the sign-up page.

</details>

## How it works

![How Omakase Plus fits together: you connect your own folders, downloaders, Plex or cloud storage, catalogs and trackers; Omakase Plus runs on your server with your library, requests, receipts and households; you open it in the browser, on Apple TV, on iPhone or from your own agents](docs/images/omakase-plus-how-it-works-v7.webp)

## Interface tour

| Anime | Movies |
| --- | --- |
| ![Anime page with posters, progress and filters](docs/images/omakase-plus-library-v7.webp) | ![Movies page with posters and filters](docs/images/omakase-plus-movies-v7.webp) |
| **TV Shows** | **A title page** |
| ![TV Shows page with posters and watched episodes](docs/images/omakase-plus-tv-v7.webp) | ![A show with its artwork, a Resume button, your progress and the episode list](docs/images/omakase-plus-title-v7.webp) |
| **Web player** | **For You** |
| ![Web player with seeking, audio, subtitle and full screen controls](docs/images/omakase-plus-player-v7.webp) | ![For You page with a featured pick and a shelf of suggestions](docs/images/omakase-plus-discover-v7.webp) |
| **Requests** | **Receipts** |
| ![Requests page with titles that need attention, are on the way, or have arrived](docs/images/omakase-plus-requests-v7.webp) | ![Receipts page with every download, its size and a Download again button](docs/images/omakase-plus-receipts-v7.webp) |
| **Connections** | **System health** |
| ![Connections settings with the state of each service](docs/images/omakase-plus-settings-v7.webp) | ![System health page with search, storage and automatic checks](docs/images/omakase-plus-health-v7.webp) |

Setup is a short guide, and the same pages fit a phone:

<p align="center">
  <img src="docs/images/omakase-plus-onboarding-v7.webp" width="60%" alt="Setup guide asking how you will run Omakase Plus" />
  <img src="docs/images/omakase-plus-phone-home-v7.webp" width="17.7%" alt="Home on a phone" />
  <img src="docs/images/omakase-plus-phone-title-v7.webp" width="17.7%" alt="A title page on a phone" />
</p>

## Key capabilities

- **Unified discovery & watchlists:** Organize anime, movies, and TV with live instant filtering, optional two-way AniList and MyAnimeList sync, Seerr/TMDB search, customizable **For You** shelves, private notes, and **Edit Home**.
- **Modern web player:** Stream eligible local or connected libraries in the browser via Shaka Player with HLS/DASH, non-reloading VOD seeking, styled ASS/SSA (JASSUB WebAssembly) and WebVTT subtitles, 85% completion tracking, and cross-device resume. See [Web player](docs/web-player.md).
- **Native Apple TV & iPhone apps:** Native SwiftUI and AVPlayer apps (`tv-source/`, `ios-source/`) sharing `QualificationCore` with one-time PIN pairing, Household profile switching, Top Shelf Continue Watching, **Skip Intro**, 10s **Up Next**, PiP/AirPlay, **Media Info** track inspector, and built-in **Demo Mode** (Blender Open Movies) for instant zero-server evaluation.
- **Households, receipts & language rules:** Share library access while keeping watch state, ratings, tracker accounts, and audio/subtitle preferences separate per viewer ([Households](docs/households.md), [Audio & subtitles](docs/language-settings.md)), alongside full **Receipts** recovery and completion notifications.
- **Clean up after watching:** Delete a title from your library, qBittorrent and Real-Debrid in one step, with a receipt to download it again. Or let finished titles leave your server by themselves after one day; that is off until you switch it on ([Automatic removal](docs/completion-plex-cleanup.md)).
- **Scoped CLI & MCP automation:** Account-scoped JSON CLI and optional stdio MCP tools with explicit write grants and audit logs ([Agent tools](docs/agent-tools.md)).

## Video overview

[![Quit Paying for 6 Streaming Apps | Omakase Plus Full Overview](https://i.ytimg.com/vi/xuZ9pCZfEJs/maxresdefault.jpg)](https://youtu.be/xuZ9pCZfEJs)

Watch the [Omakase Plus Full Overview (2:50) on YouTube](https://youtu.be/xuZ9pCZfEJs) covering live Home browsing, the Shaka HLS/ASS web player, For You recommendations with AniList/MyAnimeList sync, optional qBittorrent/Radarr/Sonarr/Prowlarr/Seerr/Plex connectors, Requests and Receipts, native Apple TV and iPhone apps (currently in Apple App Review), Multi-User Households, zero-server Demo Mode, and the 2-minute Docker setup. Prefer a quick look? Watch the [52-second showcase](https://youtu.be/WEDeuNd5NPM) or [vertical Short](https://youtube.com/shorts/E1JHqQjZyEI).

## Releases & updates

Multi-arch container images are published at `ghcr.io/jhinxdev/omakase-plus:latest` alongside tagged releases on [GitHub Releases](https://github.com/JhinxDev/omakase-plus/releases/latest). Review the [changelog](CHANGELOG.md) and back up your app data directory and encryption key before upgrading. Optional modules (`households`, automated language rules, and continuous MyAnimeList reconciliation) ship disabled by default; see [Households](docs/households.md), [Audio & subtitles](docs/language-settings.md), and [MyAnimeList bridge](docs/myanimelist-bridge.md).

## Bring Your Own Media & legal notice

Omakase Plus distributes **software only**:

- Repository code and container images contain **no media files and no pre-downloaded content**. Anime search reads public catalogs such as Nyaa; nothing is downloaded until you ask for it or set a title to download new episodes.
- Optional self-hosted connectors (local NAS mounts, qBittorrent/Radarr/Sonarr/Prowlarr, Seerr, AniList, MyAnimeList, Real-Debrid, and Plex) stay unconfigured and inactive unless explicitly connected by you.
- You are solely responsible for supplying legally owned or authorized media, honoring provider terms of service, and complying with applicable laws.

## Development & licensing

The server and all apps live in this one repository, so a change that needs both arrives together:

| Folder | What it holds |
| --- | --- |
| `src/omakase/` | The server and the web app |
| `ios-source/` | The iPhone app |
| `tv-source/` | The Apple TV app and the code it shares with the iPhone app |
| `android-source/` | The start of an Android TV and phone app, not ready to use ([plan](docs/android-app.md)) |
| `contracts/native-app/` | Sample answers that the server tests and the app tests both check ([interface](docs/native-app-api.md)) |
| `docs/` | Guides |

Python 3.11+ and `uv` power local development and verification:

```sh
uv sync --frozen --extra dev
uv run --frozen --extra dev python -m pytest
uv run --frozen --extra dev python -m ruff check .
uv run --frozen --extra dev python -m ruff format --check .
uv run --frozen omakase --help
```

- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Release checks](docs/release-checklist.md) · [Updates](docs/updates.md) · [Browser QA](docs/browser-qa.md)
- Source code: [MIT License](LICENSE) · Bundled Archivo font: [SIL OFL](src/omakase/plus/static/ARCHIVO-OFL.txt)
- Third-party notices: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) and [JASSUB notices](THIRD-PARTY/jassub-2.5.23/README.md)
- Apple TV (`tv-source/`) and iPhone (`ios-source/`) official App Store apps (`1.0.0`) are currently in Apple App Review with strict BYOM enforcement and built-in Demo Mode ([App Store release docs](docs/app-store/README.md)). Automated checks do not substitute for physical-device playback verification.
