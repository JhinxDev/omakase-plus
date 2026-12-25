"""What agents, commands and the setup check report when saved settings cannot be read."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from omakase.cli import cli
from omakase.plus.doctor import _saved_settings_check
from omakase.plus.master_key import unreadable_settings
from omakase.plus.providers import playback
from omakase.plus.secrets import NO_KEY, WRONG_KEY, encrypt, store_secret
from omakase.plus.setup_status import build_setup_status
from omakase.plus.tracker_reconciliation import Provider
from omakase.plus.tracker_sync import BridgeError, configured_service
from tests.plus.master_key_fixture import (
    NEW_KEY,
    OLD_KEY,
    OTHER,
    OWNER,
    PRIVATE_VALUES,
    SAVED,
    add_accounts,
    add_titles,
    block_network,
    changed_tables,
    contents,
    open_database,
    pass_connection_checks,
    queue_background_work,
    save,
    use_key,
)


@pytest.fixture
def db(tmp_path, monkeypatch):
    block_network(monkeypatch)
    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_ALLOW_PRIVATE_CATALOG_URLS", "true")
    monkeypatch.setenv("OMAKASE_TRACKER_BRIDGE_WRITERS_READY", "true")
    monkeypatch.setenv("OMAKASE_DATA_DIR", str(tmp_path))
    use_key(monkeypatch, OLD_KEY)
    db = open_database(tmp_path)
    add_accounts(db)
    save(db, OWNER, SAVED)
    pass_connection_checks(db, OWNER)
    add_titles(db, OWNER)
    queue_background_work(db, OWNER)
    yield db
    db.close()


def agent_status(folder):
    result = CliRunner().invoke(
        cli, ["plus", "agent", "--data-dir", str(folder), "--user-id", "1", "setup-status"]
    )
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["result"]


@pytest.mark.parametrize(
    ("key", "explanation"), [(NEW_KEY, WRONG_KEY), (None, NO_KEY)], ids=["other-key", "no-key"]
)
def test_setup_status_names_the_cause_and_the_fix(db, tmp_path, monkeypatch, key, explanation):
    assert agent_status(tmp_path)["saved_settings"]["code"] == "readable"
    use_key(monkeypatch, key, production=key is None)
    status = agent_status(tmp_path)
    report = status["saved_settings"]
    assert (report["state"], report["code"]) == ("needs_attention", "unreadable")
    assert report["detail"] == explanation
    assert report["background_work_paused"] is True
    assert report["fix_url"] == "/plus/settings/connections#master-key"
    assert {"Real-Debrid", "Plex", "AniList sync", "Display name"} <= set(report["unreadable"])
    steps = {step["id"]: (step["state"], step["label"]) for step in status["checklist"]}
    assert steps["playback"] == steps["catalog"] == ("needs_attention", "Saved, unreadable")
    assert not [value for value in PRIVATE_VALUES if value in json.dumps(status)]


def test_the_doctor_finds_a_wrong_key(db, tmp_path, monkeypatch):
    path = tmp_path / "omakase-plus.db"

    def check():
        result = _saved_settings_check(path)
        return result.status, result.reason_code

    assert check() == ("pass", "SAVED_SETTINGS_READABLE")
    use_key(monkeypatch, NEW_KEY)
    assert check() == ("fail", "MASTER_KEY_MISMATCH")
    use_key(monkeypatch, None, production=True)
    assert check() == ("fail", "MASTER_KEY_MISSING")
    # Run outside the server, the command simply has no key to check with.
    use_key(monkeypatch, None)
    assert check() == ("warn", "MASTER_KEY_NOT_CHECKED")
    assert _saved_settings_check(tmp_path / "missing.db").status == "skip"


@pytest.mark.parametrize(
    "command",
    [["request", "--imdb-id", "tt0000001", "--tmdb-id", "11"], ["refresh", "tt0000001"]],
    ids=["request", "refresh"],
)
def test_the_movie_commands_refuse_with_the_reason(db, tmp_path, monkeypatch, command):
    before = contents(db)
    use_key(monkeypatch, NEW_KEY)
    account = ["plus", "movies", "--data-dir", str(tmp_path), "--user-id", "1"]
    result = CliRunner().invoke(cli, account + command)
    assert result.exit_code == 2, result.output
    assert json.loads(result.output) == {
        "ok": False,
        "error": {"code": "connections_unreadable", "detail": WRONG_KEY},
    }
    assert changed_tables(before, contents(db)) == set()


def test_playback_never_moves_to_another_source_by_itself(db, monkeypatch):
    assert playback.select(db, OWNER).provider.id == "realdebrid"
    use_key(monkeypatch, NEW_KEY)
    chosen = playback.select(db, OWNER)
    assert (chosen.provider, chosen.source) == (None, "unreadable")
    # The same when only the link behind a readable choice is unreadable.
    store_secret(db, OWNER, "preferred_playback_provider", "plex")
    chosen = playback.select(db, OWNER)
    assert (chosen.provider, chosen.saved, chosen.source) == (None, "plex", "unreadable")


def test_only_settings_that_steer_downloads_pause_background_work(db, monkeypatch):
    use_key(monkeypatch, NEW_KEY)
    save(db, OTHER, {"tmdb_api_key": "syn-other-key"})
    assert unreadable_settings(db, OTHER) is None
    use_key(monkeypatch, OLD_KEY)
    store_secret(db, OTHER, "display_name", "Synthetic Other")
    use_key(monkeypatch, NEW_KEY)
    found = unreadable_settings(db, OTHER)
    assert found.items == ("Display name",) and not found.pauses_background_work
    assert unreadable_settings(db, OWNER).pauses_background_work


def test_a_damaged_value_is_explained_like_any_unreadable_one(db):
    blob = encrypt("syn-value")
    db.execute(
        "UPDATE user_secrets SET encrypted_value=? WHERE user_id=1 AND key_name='tmdb_api_key'",
        (blob[:-8] + ("AAAAAAA=" if not blob.endswith("AAAAAAA=") else "BBBBBBA="),),
    )
    assert unreadable_settings(db, OWNER).items == ("TMDB",)


def test_tracker_sync_keeps_its_sign_ins_and_refuses_to_guess(db, monkeypatch):
    before = contents(db)
    use_key(monkeypatch, NEW_KEY)
    service = configured_service(db)
    status = service.status(OWNER)
    assert status["enabled"] is False and status["opted_in"] is True
    for action in (lambda: service.preview(OWNER), lambda: service.set_enabled(OWNER, True)):
        with pytest.raises(BridgeError, match="saved_connection_unreadable"):
            action()
    assert changed_tables(before, contents(db)) == set()
    # Signing in again is how a lost key is replaced, and touches only that tracker.
    service.disconnect(OWNER, Provider.MAL)
    assert unreadable_settings(db, OWNER).trackers == ("anilist",)


def test_an_account_that_saved_nothing_is_reported_as_fine(db, monkeypatch):
    use_key(monkeypatch, NEW_KEY)
    assert build_setup_status(db, OTHER)["saved_settings"] == {
        "state": "connected",
        "code": "readable",
        "label": "Readable",
        "detail": "Every saved setting can be read.",
        "unreadable": [],
        "background_work_paused": False,
        "fix_url": "/plus/settings/connections#master-key",
    }
