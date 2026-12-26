# Quality gates

One page for every check that protects this repository: what runs automatically,
what a contributor runs by hand, and what still needs a live server or the
physical Apple TV. Use it before a release, and update it whenever a gate is added,
wired into CI or retired.

The rule behind the page is simple. A check that nobody runs is not a gate. A check
that is excluded from CI must have a written reason, and the reason must name what
the check needs, not that it was inconvenient.

## Enforced in CI

`.github/workflows/ci.yml` uses `scripts/select_tests.py` (in the `changes` job) so small scoped pull requests run only the relevant gates and targeted pytest files while pushes to `main` (and PRs touching core infra, workflows, dependencies, or labeled `full-ci` / `full-matrix`) run the complete suite across Python `3.11`, `3.12`, and `3.13`. `CI Gate` (`ci-gate`) is the required branch-protection check summarizing every job.

| Job | Gate | Command |
| --- | --- | --- |
| `changes` | Classify changed paths and select pytest targets | `python scripts/select_tests.py --base ... --head ...` |
| `lint` | Ruff lint and formatting (when Python files change) | `ruff check .` and `ruff format --check .` |
| `docker-build` | Production image build (on Docker/dependency/`main` changes) | `docker build -t omakase-plus:ci .` |
| `test-targeted` | Targeted PR pytest suite (Python 3.12) | `pytest -ra -n auto --dist loadscope <selected tests>` |
| `test` | Full suite on `main` (3.11, 3.12, 3.13) or core-infra PRs (3.12) with 80 percent coverage | `pytest -ra --cov=omakase --cov-fail-under=80` |
| `agent-protocol` | Real MCP subprocess and local boundaries (when MCP files change) | `pytest -q tests/plus/test_agent_tools.py` |
| `quality-gates` | Offline budgets, genericity rules and infrastructure contracts | `pytest -q tests/infra tests/plus/test_performance_budgets.py tests/plus/test_genericity.py` |
| `node-unit` | Web player, ASS reader and QA helper unit tests (when static/JS/test files change) | `node --test scripts/qa-environment.test.cjs tests/browser/web_*.test.cjs` |
| `browser-qa` | Every page at four widths and the main controls, in headless Edge (when web UI or demo files change) | `node scripts/check_pages.cjs` and `node scripts/check_behaviour.cjs` |
| `ci-gate` | Required merge gate requiring all triggered jobs to pass | Checks `needs.*.result` in `{success, skipped}` |

The `quality-gates` files also run inside `test`. The separate job exists for a
fast, isolated failure: a broken budget or a hardcoded title fails in about a
minute instead of waiting for the coverage run.

## Performance budgets

`tests/plus/test_performance_budgets.py` gates only work that happens in this
process. Each test builds its own fixture, makes no network call, reads no
database and spawns no process. Every measurement is the best of several timed
runs with `time.perf_counter`, so scheduler noise affects the discarded runs.

| Target | Measured local | Budget | Ratio |
| --- | --- | --- | --- |
| Provider playlist parse, 712 segments | 9.1 ms | 70 ms | 7.7x |
| Master playlist, 16 subtitle renditions (2000 calls) | 8.5 ms | 60 ms | 7.1x |
| Subtitle media playlist, 700 segments (500 calls) | 91 ms | 600 ms | 6.6x |
| WebVTT serialization, 700 cues | 1.3 ms | 10 ms | 7.7x |
| Subtitle readiness, pending job | 404 ms | 1500 ms | 3.7x |
| Subtitle readiness, ready job | 1.1 ms | 250 ms | 227x |

A budget sits above the measured local value so a loaded CI runner does not fail,
and below ten times that value so an order of magnitude regression does fail. A
budget of exactly ten times the baseline would be blind to the regression it is
supposed to catch.

To change a budget, measure first, then update the table in the module docstring
and the constant in the same commit, and say why in the commit message. Never
raise a budget to make a red build green: that is the failure mode these tests
exist to prevent.

These costs are provider or device bound and are deliberately not gated. They are
recorded so nobody mistakes an architectural cost for a code regression:

| Provider or device cost | Measured live |
| --- | --- |
| Cold Real-Debrid first segment | about 9.8 s |
| OCR of one 60 minute episode | about 272.5 s |
| ASR of one minute of audio | about 4.1 s |
| Warm Apple TV play reply | 1.2 s to 2.0 s |
| Cached first segment | milliseconds |

The warm play reply is the number the in process budgets protect. The reply has to
stay in the low seconds while the cold first segment is warmed in the background,
so the cheap in process work on that path is what CI can defend.

## Genericity gates

`tests/plus/test_genericity.py` keeps one household's data out of the shipped
source. It scans `src` only, and it skips third party assets.

1. Title specific strings. The gate fails when a banned title phrase or a known
   title specific AniList id appears more often than the count recorded in
   `TITLE_DEBT_CEILING` and `TITLE_ID_DEBT_CEILING`. Today the source carries
   numbering contracts for three titles (in `coverage.py`,
   `publication_episodes.py`, `identity.py`, `catalog.py`, `manifest.py`,
   `media_store.py`, `media_sync.py`) and one template placeholder
   (`templates/discover.html`). Those are recorded as
   measured ceilings. A count may fall, never rise, and one new mention anywhere
   fails, including inside a file that is already listed. When the debt is
   removed, delete the entry.
2. Provider hostnames. Every provider domain in `src` must appear only in the
   modules registered in `DECLARED_PROVIDER_DOMAINS`, each with a written reason.
   Domains of providers the app does not declare, such as TorBox or AllDebrid, are
   detected too, so naming one fails even though no constant exists for it.
3. Provider ids. Branching on a provider id is allowed only in the modules listed
   in `PROVIDER_ID_MODULES`, and only for ids the app declares in
   `media_store._PROVIDER_KINDS` or `debrid_library.PLAYBACK_PROVIDERS`. A
   comparison against an undeclared provider fails.

The module also holds positive control tests that inject a synthetic title,
hostname and provider id and assert that each rule fires. If someone breaks a
detector, that test fails before the detector can pass the tree by accident.

To allow a new exception, add the narrowest entry that works, with a reason, in the
same commit as the code that needs it. Do not widen a rule to make the tree pass.

## Browser QA inventory

Two checks run the real app. Each starts the demo server
(`scripts/showcase_preview.py`) on a free loopback port with pictures drawn by
`scripts/showcase_art.py`, so neither needs artwork, an account or the network.
They share that start and stop in `scripts/qa-showcase.cjs`.

| Script | What it proves |
| --- | --- |
| `check_pages.cjs` | Every page at 390, 768, 1440 and 2560 wide: no script, console or request errors, no sideways scrolling, no cut off button or link text, 44px press targets on a phone, text of at least 12px, no monospace outside code, exactly one main heading, pictures with alt text and WCAG AA text contrast |
| `check_behaviour.cjs` | Skip link, remembered side menu, search by keyboard, card, title, notification and phone menus, filters, season picker, library switch, forms with scripts off, reduced motion and the Continue Watching percentages |

Both run in the `browser-qa` job on `windows-latest`. A failure names the page,
the width, the element and a screenshot, and the job uploads the screenshots. Add
a word to run part of one, such as `node scripts/check_pages.cjs settings`.

Not in CI:

| Check | Why |
| --- | --- |
| `scripts/check_google_redirect.cjs` | Needs `@axe-core/playwright`, which the job does not install. Runs the real Google sign-in routes with all network blocked |
| `tests/browser/web_ass_client.test.cjs` | Needs a private qualification MP4 and a browser |
| `tests/browser/web_player_startup_browser.test.cjs` | Needs Playwright and a synthetic loopback clip |
| `tests/js/language_settings_qa.cjs` | Needs Python, Playwright and the template renderer |
| `tests/browser/*_browser.cjs` | Run per feature. The player ones are described in `docs/web-player-controls-qa.md` |

Some feature checks read pages that a test module writes first:

| Check | Write its pages with |
| --- | --- |
| `credentials_browser.cjs` | `python -m tests.plus.test_credential_fields --render-to DIR` |
| `health_guidance_browser.cjs` | `python -m tests.plus.test_health_guidance --render-to FILE.html` |
| `household_browser.cjs` | `python -m tests.plus.test_household_routes --render-to DIR` |
| `household_media_browser.cjs` | `python -m tests.plus.test_household_media_routes --render-to DIR`, and `tests.plus.test_household_integration` for the `main-home`, `main-library`, `retired` and `personal-history` states |
| `notifications_browser.cjs` | Any rendered signed in page, such as `connections-saved.html` from the credential pages. Needs `@axe-core/playwright` |

`history_presentation_browser.cjs` writes its own pages.

`scripts/qa-environment.test.cjs` runs in `node-unit`. Every `check_*.cjs` must
find its modules through `qaRuntime()` and its browser through `qaBrowser()`, and
none may pin Microsoft Edge. It also checks that `browser-qa` runs the two checks.

## Gates that need a live server, a provider or the physical TV

No CI job can prove these. They remain part of release verification.

| Gate | Needs | Where |
| --- | --- | --- |
| Real Plex, Real-Debrid, Seerr, Riven, Prowlarr connections | Live accounts and endpoints | `docs/media-library-and-connections.md` |
| Cold start and warm play reply | A live Real-Debrid account | `docs/real-debrid.md` |
| Subtitle extraction, OCR and ASR on a real file | `ffmpeg`, `mkvmerge`, `pgsrip`, `faster-whisper` | `docs/apple-tv.md` |
| Apple TV pairing, HLS playback, subtitle picker, resume sync, next episode, 85 percent completion | The physical Apple TV and the tvOS build | `docs/apple-tv.md` |
| Far forward seek and HEVC segment preparation | The physical device and a live provider | `docs/apple-tv.md` |
| Plex watch flags and TV inventory checks | A live Plex library | `docs/television.md` |
| Installation, upgrade, rollback and data recovery | The operator environment | `docs/release-checklist.md` |
| Interface acceptance by eye | A human | `DESIGN.md` |

Navigation performance is a judged measurement rather than a test: five paired
runs, separate warm and cold catalog runs, and the budgets recorded in
`docs/browser-qa.md`.

## Running the gates locally

The repository standard is the frozen uv environment. A hash pinned virtual
environment reproduces what CI installs.

```sh
uv sync --frozen --extra dev
uv run --frozen pytest -q tests/infra tests/plus/test_performance_budgets.py tests/plus/test_genericity.py
uv run --frozen ruff check .
uv run --frozen ruff format --check .
```

Equivalent CI style environment:

```sh
python -m venv .venv
.venv/Scripts/python.exe -m pip install --require-hashes -r requirements-dev.txt -r requirements-build.txt
.venv/Scripts/python.exe -m pip install --no-build-isolation --no-deps -e .
.venv/Scripts/python.exe -m pytest -q tests/infra
```

Node checks need no install:

```sh
node --test tests/browser/web_ass_reader.test.cjs tests/browser/web_player_client.test.cjs tests/browser/web_player_menus.test.cjs
```

Browser checks need Playwright and its Chromium once:

```sh
npm install --no-save playwright
npx playwright install chromium
node scripts/check_pages.cjs
node scripts/check_behaviour.cjs
```

Use that bundled Chromium on your own machine. Only CI sets
`OMAKASE_QA_BROWSER_CHANNEL=msedge`, because Edge started with a temporary profile
can overwrite the Windows taskbar list of the installed browser.
`OMAKASE_QA_BROWSER_EXECUTABLE` names another Chromium.

## What these gates cannot prove

They cannot prove provider transcode quality, OCR accuracy, a real login, a
physical device, installation safety or human creative acceptance. A green build
means the enforced contracts still hold. It is not a release approval; use
`docs/release-checklist.md` for that.
