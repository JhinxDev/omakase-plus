<div align="center">

<img src="src/omakase/plus/static/omakase-icon.svg" width="96" height="96" alt="Omakase Plus icon" />

# Omakase Plus

**Your anime, movies, and TV, organized in one private media hub.**

[![MIT License](https://img.shields.io/badge/license-MIT-FF3B5C?style=flat-square)](LICENSE)
![Release: v1.0.0](https://img.shields.io/badge/release-v1.0.0-7C5CFF?style=flat-square)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square)](https://www.python.org/)
![Apple TV & iOS](https://img.shields.io/badge/Apple%20TV%20%26%20iOS-SwiftUI-7C5CFF?style=flat-square)
[![CI](https://github.com/JhinxDev/omakase-plus/actions/workflows/ci.yml/badge.svg)](https://github.com/JhinxDev/omakase-plus/actions/workflows/ci.yml)
[![Container Image](https://github.com/JhinxDev/omakase-plus/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/JhinxDev/omakase-plus/actions/workflows/docker-publish.yml)

[Video Walkthrough](https://youtu.be/_6rfTJXNMVs) · [Documentation](https://omakase-plus.jhinx.dev/docs) · [Quickstart](https://omakase-plus.jhinx.dev/docs/quickstart) · [Apple TV App](docs/apple-tv.md) · [Changelog](CHANGELOG.md) · [Security](SECURITY.md)

</div>

---

Omakase Plus is self-hosted personal media management, discovery, tracking, and playback software for the browser, Apple TV, and iPhone. Like Plex, it operates strictly on a **Bring Your Own Media (BYOM)** model: Omakase Plus provides the software alone, includes zero bundled or pre-downloaded media, and connects only to libraries, storage, and accounts that you own or are authorized to access.

**v1.0.0 · Early Public Release · Solo-Developed · Self-hosted · MIT software.**

*Omakase Plus v1.0.0 is an early public release built and tested by a solo developer. If you encounter an edge case, layout issue, or bug, please open an issue on [GitHub Issues](https://github.com/JhinxDev/omakase-plus/issues) so fixes can land quickly.*

![Omakase Plus Home showing sidebar navigation, featured banner, and Continue Watching row](docs/images/omakase-plus-home-v6.webp)

*Single-viewport captures from a live Omakase Plus server with private account and connection details redacted. Artwork and vendor branding belong to their respective owners; see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).*

## Video walkthrough

[![Tired of Streaming Subscriptions? I Built a Free All-in-One Media Hub](https://i.ytimg.com/vi/_6rfTJXNMVs/maxresdefault.jpg)](https://youtu.be/_6rfTJXNMVs)

Watch the full 8-minute dev update and setup walkthrough on YouTube: [Tired of Streaming Subscriptions? I Built a Free All-in-One Media Hub](https://youtu.be/_6rfTJXNMVs) (covering standalone setup, AniList & MyAnimeList tracking, Plex/Real-Debrid/local connections, HLS playback, native Apple TV & iPhone TestFlight pairing, and the 2-minute Docker quickstart).

## Releases

Prebuilt multi-arch container images are published at `ghcr.io/jhinxdev/omakase-plus:latest` alongside tagged releases on [GitHub Releases](https://github.com/JhinxDev/omakase-plus/releases/latest). Omakase Plus `v1.0.0` is an early public release built and maintained by a solo developer. See the [changelog](CHANGELOG.md) for release history, back up your app data and encryption key before upgrading, and report issues on [GitHub Issues](https://github.com/JhinxDev/omakase-plus/issues).

## Interface tour

| Anime Collection | Movies |
| --- | --- |
| ![Anime library view](docs/images/omakase-plus-library-v6.webp) | ![Movies library view](docs/images/omakase-plus-movies-v6.webp) |
| **TV Shows** | **Requests** |
| ![TV Shows library view](docs/images/omakase-plus-tv-v6.webp) | ![Requests pipeline view](docs/images/omakase-plus-requests-v6.webp) |
| **Package Receipts** | **Settings & Connections** |
| ![Package Receipts view](docs/images/omakase-plus-receipts-v6.webp) | ![Settings connections view](docs/images/omakase-plus-settings-v6.webp) |

## What works

- **Unified discovery & watchlists:** Organize anime, movies, and TV in one personal hub with optional two-way AniList and MyAnimeList tracking, Seerr/TMDB catalog search, **For You** shelves, private review notes, and customizable Home rows (**Edit Home**).
- **Modern web player:** Stream eligible libraries in the browser via Shaka Player with HLS and DASH playback, non-reloading unbuffered VOD seeking, styled ASS/SSA (JASSUB WebAssembly) and WebVTT subtitle switching, playback speed controls, 85% completion tracking, and cross-device resume. See [Web player](docs/web-player.md).
- **Native Apple TV app (`tvOS`):** Native AVPlayer client (`tv-source/`) with one-time PIN pairing, built-in **Demo Mode** (Creative Commons Blender Open Movies for instant zero-server evaluation), Home Screen Top Shelf Continue Watching, **Skip Intro** on verified opening markers, 10-second **Up Next** auto-play countdown, **Media Info** inspector, Audio/Subtitle language pickers, and App Store Connect release automation. See [Apple TV](docs/apple-tv.md) and [App Store release docs](docs/app-store/README.md).
- **Native iPhone app (`iOS`):** Native SwiftUI client (`ios-source/`) sharing `QualificationCore` with Apple TV for strict Bring Your Own Media (BYOM) library browsing, built-in **Demo Mode**, pairing codes, invitation links, household profile switching, Home shelves, catalog discovery & watchlists, native `AVPlayerViewController` (PiP, AirPlay, Skip Intro, Next Episode, Media Info), and App Store Connect release automation.
- **Households & language rules:** Share library visibility safely while keeping each member's progress, ratings, tracker accounts, and stream choices separate. Enforce personal audio and subtitle preferences across eligible releases. See [Households](docs/households.md) and [Audio & subtitles](docs/language-settings.md).
- **Scoped operator automation:** Account-scoped JSON CLI and optional stdio MCP access with explicit write grants and an audit log, plus [notifications](docs/notification-center.md) for rating finished titles or reviewing managed copies. See [Agent tools](docs/agent-tools.md).

## How it works

![Omakase Plus workflow: discover via AniList, MyAnimeList, Seerr, and AI; organize collections, Package Receipts, households, and language rules; stream on Web, Apple TV, and iPhone from local NAS storage or optional connectors](docs/images/omakase-plus-setup-v4.png)

Start with personal planning on one container, then connect only the storage and services you use:

| Setup path | Start here | What you bring |
| --- | --- | --- |
| App only | `compose.standalone.yaml` | Your own server, personal watchlists, and optional AniList sync |
| Local NAS storage & downloaders | [Local Storage & Downloads](docs/local-storage-plex-setup.md) | Host media folders alongside qBittorrent (behind VPN), Radarr, Sonarr, Prowlarr, Package Receipts, and live download speeds |
| Authorized cloud storage or Plex (optional) | [Media connections](docs/media-library-and-connections.md) · [Real-Debrid guide](docs/real-debrid.md) | Optional Real-Debrid cloud playback or Plex library integration |
| Apple TV & iPhone companion | [Apple TV guide](docs/apple-tv.md) | Your Xcode/App Store Connect team for TestFlight or local builds |

## Start with the app

The fastest way to try Omakase Plus on any Linux host or homelab server with Docker Engine is the interactive quick installer, which pulls the prebuilt `ghcr.io/jhinxdev/omakase-plus:latest` image, generates your private encryption key automatically, and writes a clean `compose.yaml`:

```sh
curl -fsSL https://omakase-plus.jhinx.dev/install.sh | bash
```

Want Claude Code or Codex to inspect an existing host instead? [Copy the setup prompt](docs/setup-with-an-agent.md). It inspects existing containers first, starts cleanly with app-only mode, and keeps all credentials on your machine.

Prefer manual source setup? Clone the repository and configure your local environment:

```sh
git clone https://github.com/JhinxDev/omakase-plus.git
cd omakase-plus
cp .env.local.example .env.local
cp .env.local.secrets.example .env.local.secrets
chmod 0600 .env.local.secrets
```

On a Linux host with Git, Python 3, and Docker Compose: set `OMAKASE_DATA_PATH` and your UID/GID in `.env.local`, generate `OMAKASE_PLUS_MASTER_KEY` per the [getting-started guide](docs/getting-started.md), keep secrets in `.env.local.secrets`, and start the app:

```sh
docker compose --env-file .env.local -f compose.standalone.yaml config --quiet
docker compose --env-file .env.local -f compose.standalone.yaml build omakase-plus
docker compose --env-file .env.local -f compose.standalone.yaml up -d
docker inspect omakase-local-app --format '{{.State.Health.Status}}'
```

Open [http://127.0.0.1:8766/plus](http://127.0.0.1:8766/plus) on that host, create your administrator account, and follow **Choose → Connect → Review → Enjoy**. For remote access, place it behind your own authenticated HTTPS reverse proxy or private tunnel.

`OMAKASE_PLUS_PRIVATE=true` activates the authenticated hub: `/` redirects into `/plus`, public BYOK `/api/*` endpoints stay off, and `/docs` redirects to the documentation site. Registration locks automatically after the first account until an administrator issues `OMAKASE_PLUS_INVITE`.

## Optional shared libraries, languages & tracker sync

New installations ship with optional shared libraries (`households`), automated language enforcement, and ongoing MyAnimeList tracker reconciliation disabled by default. Operators should review database migrations, backups, and configured adapters before enabling them per instance. See [Households](docs/households.md), [Audio & subtitles](docs/language-settings.md), and [MyAnimeList bridge](docs/myanimelist-bridge.md).

## Bring Your Own Media & legal notice

Omakase Plus distributes **software only**.

- The repository and container images contain **zero media files, indexers, trackers, scrapers, or pre-downloaded content**.
- Optional self-hosted connectors (including Plex, local mounts, Seerr, AniList, MyAnimeList, and BYO cloud storage) remain unconfigured and inactive unless you explicitly connect your own accounts or infrastructure.
- You are solely responsible for supplying your own legally owned or authorized media, respecting provider terms of service, and complying with applicable laws in your jurisdiction.

## Development & licensing

Python 3.11+ and `uv` are used for local development and verification:

```sh
uv sync --frozen --extra dev
uv run --frozen --extra dev python -m pytest
uv run --frozen --extra dev python -m ruff check .
uv run --frozen --extra dev python -m ruff format --check .
uv run --frozen omakase --help
```

- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Release checks](docs/release-checklist.md) · [Updates](docs/updates.md) · [Browser QA](docs/browser-qa.md)
- Source code: [MIT License](LICENSE)
- Bundled Geist typography: [SIL Open Font License](src/omakase/plus/static/GEIST-OFL.txt)
- Third-party libraries and notices: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) and [JASSUB notices](THIRD-PARTY/jassub-2.5.23/README.md)
- Apple TV (`tv-source/`) and iPhone (`ios-source/`) apps target public App Store distribution (`1.0.0`) using strict BYOM client builds and built-in Demo Mode; see [App Store release docs](docs/app-store/README.md). Automated tests do not substitute for physical-device or subjective media playback verification.
