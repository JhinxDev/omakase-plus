#!/usr/bin/env python3
"""Say which iPhone and Apple TV builds Apple has, and whether TestFlight offers them.

Only reads. The output holds build numbers, dates and states, because workflow logs in this
repository are public. It never prints names of testers or groups.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from asc_cleanup_ephemeral_dev_certs import sign_es256_jwt  # noqa: E402

API = "https://api.appstoreconnect.apple.com/v1"
BUNDLES = {"ios": "dev.omakase.plus.ios", "tvos": "dev.omakase.plus.tv"}
READY = {"READY_FOR_BETA_TESTING", "IN_BETA_TESTING"}

Fetch = Callable[[str], dict[str, Any]]


def fetcher(token: str, opener: Callable[..., Any] = urllib.request.urlopen) -> Fetch:
    def fetch(path: str) -> dict[str, Any]:
        request = urllib.request.Request(
            f"{API}{path}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        with opener(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    return fetch


def app_status(fetch: Fetch, bundle: str, *, limit: int = 5) -> dict[str, Any]:
    """The newest builds of one app, the next free number and who can get them."""
    query = urllib.parse.urlencode({"filter[bundleId]": bundle, "fields[apps]": "bundleId"})
    apps = [
        app for app in fetch(f"/apps?{query}")["data"] if app["attributes"]["bundleId"] == bundle
    ]
    if len(apps) != 1:
        raise LookupError(f"App Store Connect has {len(apps)} apps with the id {bundle}")
    app_id = apps[0]["id"]
    query = urllib.parse.urlencode(
        {
            "filter[app]": app_id,
            "sort": "-uploadedDate",
            "limit": limit,
            "include": "buildBetaDetail",
            "fields[builds]": "version,uploadedDate,processingState,expired,buildBetaDetail",
            "fields[buildBetaDetails]": "internalBuildState",
        }
    )
    page = fetch(f"/builds?{query}")
    testing = {
        item["id"]: item["attributes"].get("internalBuildState")
        for item in page.get("included", [])
        if item["type"] == "buildBetaDetails"
    }
    builds = []
    for item in page["data"]:
        detail = (item.get("relationships", {}).get("buildBetaDetail", {}).get("data")) or {}
        facts = item["attributes"]
        builds.append(
            {
                "build": facts["version"],
                "uploaded": facts["uploadedDate"],
                "processing": facts["processingState"],
                "testing": testing.get(detail.get("id")),
                "expired": facts["expired"],
            }
        )
    numbers = [int(build["build"]) for build in builds if build["build"].isdecimal()]
    return {
        "builds": builds,
        "next_build_number": max(numbers, default=0) + 1,
        **_groups(fetch, app_id),
    }


def _groups(fetch: Fetch, app_id: str) -> dict[str, int | None]:
    """How many groups of our own testers there are. The key may not be allowed to ask."""
    try:
        found = fetch(f"/apps/{app_id}/betaGroups?limit=50")["data"]
    except urllib.error.HTTPError as error:
        if error.code != 403:
            raise
        return {"internal_groups": None, "internal_groups_that_get_every_build": None}
    inside = [g["attributes"] for g in found if g["attributes"].get("isInternalGroup")]
    return {
        "internal_groups": len(inside),
        "internal_groups_that_get_every_build": sum(
            bool(group.get("hasAccessToAllBuilds")) for group in inside
        ),
    }


def is_ready(status: dict[str, Any], build: str) -> bool:
    return any(
        item["build"] == build
        and item["processing"] == "VALID"
        and item["testing"] in READY
        and not item["expired"]
        for item in status["builds"]
    )


def main(
    argv: list[str] | None = None,
    *,
    fetch_for: Callable[[], Fetch] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ios", default="", help="iPhone build that has to be ready")
    parser.add_argument("--tvos", default="", help="Apple TV build that has to be ready")
    parser.add_argument("--wait-minutes", type=int, default=0, choices=range(31), metavar="0..30")
    args = parser.parse_args(argv)
    wanted = {name: build for name, build in (("ios", args.ios), ("tvos", args.tvos)) if build}

    for attempt in range(args.wait_minutes + 1):
        if attempt:
            sleep(60)
        # A new pass for every round, because one is only good for five minutes.
        fetch = (fetch_for or _fetch_from_environment)()
        status = {name: app_status(fetch, bundle) for name, bundle in BUNDLES.items()}
        missing = [name for name, build in wanted.items() if not is_ready(status[name], build)]
        if not missing:
            break
    print(json.dumps(status, indent=2))
    if missing:
        print(f"Not ready in TestFlight yet: {', '.join(missing)}", file=sys.stderr)
        return 1
    return 0


def _fetch_from_environment() -> Fetch:
    with tempfile.TemporaryDirectory() as folder:
        key = Path(folder) / "key.p8"
        key.touch(mode=0o600)
        key.write_bytes(base64.b64decode(os.environ["ASC_KEY_P8_BASE64"]))
        token = sign_es256_jwt(
            key_id=os.environ["ASC_KEY_ID"], issuer_id=os.environ["ASC_ISSUER_ID"], key_path=key
        )
    return fetcher(token)


if __name__ == "__main__":
    raise SystemExit(main())
