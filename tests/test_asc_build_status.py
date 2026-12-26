"""The TestFlight status check: what counts as ready, and what never reaches a public log."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "asc_build_status.py"
SPEC = importlib.util.spec_from_file_location("asc_build_status", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
status = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(status)


def apple(processing="VALID", testing="IN_BETA_TESTING", expired=False, asked=None):
    """App Store Connect with builds 9 and 10 of both apps."""

    def fetch(path):
        if asked is not None:
            asked.append(path)
        url = urlsplit(path)
        if url.path == "/apps":
            bundle = parse_qs(url.query)["filter[bundleId]"][0]
            # The filter also finds longer ids that start the same.
            return {
                "data": [
                    {"id": f"app-{name}", "attributes": {"bundleId": name}}
                    for name in (bundle, f"{bundle}.other")
                ]
            }
        if url.path == "/builds":
            return {
                "data": [
                    {
                        "id": number,
                        "attributes": {
                            "version": number,
                            "uploadedDate": "2026-12-26T02:06:00-05:00",
                            "processingState": processing if number == "10" else "VALID",
                            "expired": expired,
                        },
                        "relationships": {
                            "buildBetaDetail": {
                                "data": {"type": "buildBetaDetails", "id": f"detail-{number}"}
                            }
                        },
                    }
                    for number in ("10", "9")
                ],
                "included": [
                    {
                        "type": "buildBetaDetails",
                        "id": f"detail-{number}",
                        "attributes": {"internalBuildState": testing},
                    }
                    for number in ("10", "9")
                ],
            }
        assert url.path.endswith("/betaGroups")
        return {
            "data": [
                {
                    "attributes": {
                        "name": "Sample Person",
                        "isInternalGroup": inside,
                        "hasAccessToAllBuilds": inside,
                    }
                }
                for inside in (True, False)
            ]
        }

    return fetch


def test_a_processed_build_is_ready_and_no_name_is_printed(capsys):
    assert status.main(["--ios", "10", "--tvos", "10"], fetch_for=apple) == 0
    shown = capsys.readouterr().out
    assert "Sample Person" not in shown
    phone = json.loads(shown)["ios"]
    assert phone["next_build_number"] == 11
    assert phone["builds"][0]["testing"] == "IN_BETA_TESTING"
    assert (phone["internal_groups"], phone["internal_groups_that_get_every_build"]) == (1, 1)


@pytest.mark.parametrize(
    "answer",
    [
        {"processing": "PROCESSING"},
        {"processing": "INVALID"},
        {"testing": "MISSING_EXPORT_COMPLIANCE"},
        {"testing": None},
        {"expired": True},
    ],
)
def test_a_build_testers_cannot_install_is_not_ready(answer, capsys):
    assert status.main(["--tvos", "10"], fetch_for=lambda: apple(**answer)) == 1
    assert "tvos" in capsys.readouterr().err


def test_a_key_that_may_not_see_the_groups_still_reports_the_builds(capsys):
    def fetch(path):
        if "/betaGroups" in path:
            raise HTTPError(path, 403, "Forbidden", None, None)
        return apple()(path)

    assert status.main(["--ios", "10"], fetch_for=lambda: fetch) == 0
    assert json.loads(capsys.readouterr().out)["ios"]["internal_groups"] is None


def test_an_unknown_build_is_not_ready():
    assert status.main(["--ios", "11"], fetch_for=apple) == 1


def test_it_waits_with_a_new_pass_until_apple_is_done():
    answers = [apple("PROCESSING"), apple("PROCESSING"), apple()]
    slept = []
    code = status.main(
        ["--ios", "10", "--wait-minutes", "5"],
        fetch_for=lambda: answers.pop(0),
        sleep=slept.append,
    )
    assert (code, slept, answers) == (0, [60, 60], [])


def test_it_only_reads():
    sent = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return b"{}"

    status.fetcher("pass", lambda request, timeout: sent.append(request) or Answer())("/apps")
    assert sent[0].get_method() == "GET"
    assert sent[0].full_url.startswith("https://api.appstoreconnect.apple.com/v1/")
