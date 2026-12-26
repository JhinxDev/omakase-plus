# Omakase Plus: Agent and Contributor Instructions

Self-hosted anime, movie, and TV library command center (Python/FastAPI/SQLite backend, native SwiftUI `ios-source` and `tv-source` apps, and the start of an Android app in `android-source`). Read `README.md`, `CONTRIBUTING.md`, and `DESIGN.md` before changing the application.

## Stack and Layout

- **Backend / Web:** Python 3.11+, FastAPI, SQLite (WAL), Jinja2 templates, locked via `uv.lock` (`src/omakase/`, `tests/`).
- **Native Apple:** `ios-source/` (iPhone) and `tv-source/` (Apple TV), built via GitHub Actions TestFlight workflows.
- **Android:** `android-source/` (TV and phone in one app). Plan and next step: `docs/android-app.md`.
- **Shared contract:** `docs/native-app-api.md` and `contracts/native-app/`. The server and app tests read the same files.
- **One repository** holds the server and all apps on purpose: most app changes also change the server, and the iPhone and Apple TV apps share `tv-source/QualificationCore`.
- **Ops and Deploy:** `ops/`, `deploy/`, `scripts/`, `compose-plus.yaml`.

## Verify and Run Commands

```powershell
uv sync --frozen --extra dev
uv run python scripts/select_tests.py --base origin/main --head HEAD --json
uv run --frozen --extra dev pytest
uv run --frozen --extra dev ruff check .
```

## Active Skills and Tools

- **Apple / SwiftUI:** `swiftui-expert` (`ios-source` and `tv-source`).
- **Web UI and Quality:** `modern-web-guidance`, `hallmark`, `playwright`.
- **Security and CI:** `security-audit`, `gh-fix-ci`, `gh-address-comments`, `humanizer`.

## Guardrails and Security

- Preserve concurrent work and keep changes scoped.
- **Cross-surface parity:** Whenever fixing a bug, missing control, or state-sync issue on one surface, audit and fix the same pattern across all Omakase+ surfaces: Backend (`src/omakase/plus/`), Web (`templates/` and `static/`), iOS (`ios-source/`), tvOS (`tv-source/OmakasePlusTV/`), and Apple TV Top Shelf (`tv-source/OmakaseTopShelf/`).
- Keep accounts owner-scoped, secrets encrypted, CSRF checks intact, network reads bounded, and source/import directories read-only.
- Watch progress, availability, catalog metadata, and playback proof are separate; protect shared/adopted media and keep exact IDs and numbering contracts.
- Use synthetic fixtures in tests; never commit runtime databases, credentials, account exports, private endpoints, or personal screenshots. Follow `SECURITY.md` and `THIRD-PARTY-NOTICES.md`.
- `OMAKASE_PLUS_PRIVATE` controls authenticated deployment access; never weaken or bypass that boundary.
- UI changes require desktop, phone, keyboard, and reduced-motion verification matching `DESIGN.md`.

## Release and Deploy

- Follow SemVer across `pyproject.toml`, package metadata, `uv.lock`, and `CHANGELOG.md`; merge via green PR CI and push an annotated `vX.Y.Z` tag so automated GitHub Releases and GHCR container images run cleanly.
- **Every merged change to `ios-source/` or `tv-source/` also goes to TestFlight** (owner rule, December 26, 2026). Run `apple-testflight.yml` on `main` with `platform=all`, `mode=upload` and the next free `ios_build_number` and `tvos_build_number`. Run `apple-build-status.yml` first for the next free numbers, and again afterwards with both new numbers and `wait_minutes=30`: only when it is green can the owner install them. This does not touch a version that waits for App Store review.
- Use `docs/getting-started.md` for setup and `docs/release-checklist.md` for release verification; keep host-specific access details outside this repository.
