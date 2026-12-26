# Updates

Omakase Plus has one version number: the one in the [changelog](../CHANGELOG.md),
the menu, the GitHub release and the container image. The
[Apple TV guide](apple-tv.md) explains the native build receipts.

Authenticated users of a private Plus deployment can open Settings → Updates
(`/plus/settings/updates`). Opening the page never contacts the internet.
The explicit CSRF-protected Check for updates action makes one bounded HTTPS GET
request to `https://api.github.com/repos/JhinxDev/omakase-plus/releases/latest`,
where every release is published. No user, account, library, credential,
installation ID or installed-version data is sent. GitHub necessarily receives the
host IP and a fixed generic user agent. There is no background polling or
telemetry. Disable all checks with `OMAKASE_UPDATE_CHECKS=false`; viewing the
installed version still works.

This feature only displays release information. It never pulls source, executes
commands, downloads software, changes settings or installs anything. Administrators follow the manually qualified
[current-data update/recovery procedure](current-data-recovery.md) and
[release checklist](release-checklist.md). Legacy automatic upgrade/rollback
helpers are disabled; checking for updates does not authorize restoring an older
database or enabling unrestricted old writers.

## What the check reads

Only `tag_name` (`vX.Y.Z`), `published_at` (a valid UTC time), `draft` and
`prerelease` (both must be `false`). Versions are compared as numbers. The link to
the release is built from the checked version, so an address or text in the answer
is never shown or followed.

Versions up to 1.0.13 read `https://jhinx.dev/updates/omakase-plus.json` instead
and only understand date numbers such as `2026.10.29.5`. That file stays online
for them.

Transport accepts only HTTP 200 application/json, no redirects or compressed
response, with a five-second HTTP timeout, ten-second overall deadline and 256 KiB
streamed response limit. Environment proxies are disabled. Transport, schema and
upstream errors use a fixed safe message without upstream bodies or exceptions.
The process-local shared cache retains the last successful release and labels it
as such after a failure. Every attempt, including failure, starts a minimum
15-minute cooldown; HTTP 429/503 Retry-After can extend it up to 24 hours.
Cooldown POSTs return cached results with HTTP 429 and Retry-After. A restart or
another application worker has its own cache. There are no automatic retries.

## Verification

`uv run --frozen --extra dev python -m pytest tests/plus/test_updates.py`
uses only mocked HTTP transports and verifies release comparison, strict parsing,
redirect/oversize/offline failures, caching and Retry-After, private authentication,
CSRF/body limits, safe rendering, cold GET and disabled-check privacy behavior.
