"""Scheduled work when the saved connections cannot be read: it waits, and loses nothing.

Most jobs treat "no connection" as a final answer: they mark a clean-up as finished, block
it, or count a failure. None of that may happen to an account whose connections are saved
but cannot be opened, so these tests compare the whole database before and after a run.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from click.testing import CliRunner

from omakase.cli import cli
from omakase.plus import households, request_candidates
from omakase.plus.completion_cleanup import process_deferred_completion_cleanup
from omakase.plus.db import get_db
from omakase.plus.household_requests import consume_shared_anime_queue, prepare_shared_anime
from omakase.plus.master_key import OWNER_UNREADABLE, PAUSED
from omakase.plus.media_sync import run_media_sync
from omakase.plus.media_types import MediaTarget
from omakase.plus.secrets import SecretUnreadable, delete_secret, store_secret
from tests.plus.master_key_fixture import (
    MONITOR,
    NEW_KEY,
    OLD_KEY,
    OTHER,
    OWNER,
    PRIVATE_VALUES,
    SAVED,
    STILL_LOCKED,
    add_accounts,
    add_titles,
    block_network,
    changed_tables,
    contents,
    enter_again,
    open_database,
    pass_connection_checks,
    queue_background_work,
    save,
    use_key,
)
from tests.plus.test_households import shared

FEATURES = {
    "OMAKASE_PLUS_PRIVATE": "true",
    "OMAKASE_PLUS_HOUSEHOLDS_ENABLED": "true",
    "OMAKASE_PLUS_MOVIE_CLEANUP_ENABLED": "true",
    "OMAKASE_ALLOW_PRIVATE_CATALOG_URLS": "true",
    "OMAKASE_REQUEST_SEARCH": "true",
    "OMAKASE_REQUEST_ACQUIRE": "true",
    "OMAKASE_TV_REQUEST_RIVEN": "true",
    "OMAKASE_TRACKER_BRIDGE_WORKER_ENABLED": "true",
    "OMAKASE_TRACKER_BRIDGE_WRITERS_READY": "true",
}
# One table per scheduled job, so the control run proves that every job had work to do.
QUEUES = {
    "deferred_completion_cleanup",
    "media_monitors",
    "media_title_removal_assets",
    "movie_cleanup_jobs",
    "request_candidates",
    "tracker_sync_outbox",
    "tv_provider_requests",
}


@pytest.fixture
def db(tmp_path, monkeypatch):
    """OWNER's settings and queued work, saved while the original key was in place."""
    block_network(monkeypatch)
    for name, value in FEATURES.items():
        monkeypatch.setenv(name, value)
    for name in ("OMAKASE_PLUS_REVIEW_MODE", "OMAKASE_ACQUISITION_MODE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OMAKASE_DATA_DIR", str(tmp_path))
    use_key(monkeypatch, OLD_KEY)
    db = open_database(tmp_path)
    add_accounts(db)
    add_everything(db, OWNER)
    yield db
    db.close()
    get_db(tmp_path).close()


def add_everything(db, user_id):
    save(db, user_id, SAVED)
    pass_connection_checks(db, user_id)
    add_titles(db, user_id)
    queue_background_work(db, user_id)


def run(command):
    """What a timer runs, with standard output and the log kept apart."""
    result = CliRunner().invoke(cli, ["plus", command])
    assert result.exit_code == 0, result.output
    return result


def queued(db, user_id):
    """The queue rows of one account."""
    removal = "SELECT id FROM media_title_removals WHERE user_id=?"
    owner = {"media_title_removal_assets": f"removal_id IN ({removal})"}
    return {
        table: [
            tuple(row)
            for row in db.execute(
                f"SELECT * FROM {table} WHERE {owner.get(table, 'user_id=?')}", (user_id,)
            )
        ]
        for table in QUEUES
    }


@pytest.mark.parametrize("key", [NEW_KEY, None], ids=["other-key", "no-key"])
def test_scheduled_work_waits_and_carries_on_with_the_original_key(db, monkeypatch, key):
    before = contents(db)
    use_key(monkeypatch, key, production=key is None)
    for command in ("sync-media", "sync-trackers"):
        run(command)
        assert changed_tables(before, contents(db)) == set(), command

    use_key(monkeypatch, OLD_KEY)
    run("sync-media")
    assert changed_tables(before, contents(db)) >= QUEUES


def test_scheduled_work_waits_until_everything_has_been_entered_again(db, monkeypatch):
    use_key(monkeypatch, NEW_KEY)
    enter_again(db, OWNER, except_for=STILL_LOCKED)
    before = contents(db)
    run("sync-media")
    assert changed_tables(before, contents(db)) == set()

    enter_again(db, OWNER, except_for=())
    run("sync-media")
    assert changed_tables(before, contents(db)) >= QUEUES


def test_shows_on_local_storage_wait_as_well(db, tmp_path, monkeypatch):
    (tmp_path / "library").mkdir()
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(tmp_path / "library"))
    db.execute("UPDATE tv_catalog SET metadata_json=json_set(metadata_json,'$.seasons',json('[]'))")
    use_key(monkeypatch, NEW_KEY)
    for locked in (STILL_LOCKED, ()):
        enter_again(db, OWNER, except_for=locked)
        store_secret(db, OWNER, "preferred_playback_provider", "local")
        before = contents(db)
        run("sync-media")
        assert ("tv_provider_requests" in changed_tables(before, contents(db))) == (not locked)


@pytest.mark.parametrize(
    ("key", "cause"),
    [(NEW_KEY, "does not match the key"), (None, "is not set")],
    ids=["other-key", "no-key"],
)
@pytest.mark.parametrize("command", ["sync-media", "sync-trackers"])
def test_the_scheduler_log_says_why_an_account_waits(db, monkeypatch, command, key, cause):
    assert run(command).stderr == ""
    use_key(monkeypatch, key, production=key is None)
    warning = run(command).stderr
    assert warning.startswith("Warning: OMAKASE_PLUS_MASTER_KEY ") and cause in warning
    assert "1 account cannot be read" in warning or "saved by 1 account" in warning
    assert "Nothing was changed or deleted." in warning
    assert not [value for value in PRIVATE_VALUES if value in warning]
    assert "@example.invalid" not in warning


def test_a_waiting_account_does_not_hold_up_the_others(db, monkeypatch):
    use_key(monkeypatch, NEW_KEY)
    add_everything(db, OTHER)
    waiting, ready = queued(db, OWNER), queued(db, OTHER)
    # First in line, it does not even use up a run that has room for a single title.
    finished = [row[0] for row in ready["deferred_completion_cleanup"]]
    assert process_deferred_completion_cleanup(db, limit=1) == finished
    db.commit()
    run("sync-media")
    assert queued(db, OWNER) == waiting
    assert changed_tables(ready, queued(db, OTHER)) == QUEUES


def test_check_now_answers_waiting_without_counting_a_failure(db, monkeypatch):
    before = contents(db)
    use_key(monkeypatch, NEW_KEY)
    receipt = asyncio.run(run_media_sync(db, entrypoint="web", monitor_ids=(MONITOR[OWNER],)))
    assert [(item.outcome, item.detail) for item in receipt.monitor_results] == [
        ("waiting", PAUSED)
    ]
    assert changed_tables(before, contents(db)) == set()


def test_a_release_search_never_replaces_the_last_result_with_no_sources(db, monkeypatch):
    wanted = request_candidates.JudgeRequest(title="Synthetic Movie", year=2020)
    use_key(monkeypatch, NEW_KEY)
    before = contents(db)
    with pytest.raises(SecretUnreadable):
        asyncio.run(request_candidates.refresh(db, OWNER, "movie", "tt0000001", wanted, force=True))
    assert changed_tables(before, contents(db)) == set()


@pytest.fixture
def library(db):
    """A library in which OTHER may ask for anime through OWNER's Real-Debrid."""
    library = shared(db, requests=True)
    owner = households.resolve_scope(db, viewer_id=OWNER, library_id=library)
    households.bind_connector(db, owner, integration="realdebrid")
    return library


def ask_for_anime(db, library, viewer):
    return prepare_shared_anime(
        db,
        households.resolve_scope(db, viewer_id=viewer, library_id=library),
        target=MediaTarget(
            anilist_id=200,
            title="Synthetic Shared",
            search_titles=("Synthetic Shared",),
            format="TV",
            status="FINISHED",
            episodes=12,
            aired_episodes=12,
            season_number=1,
            season="WINTER",
            season_year=2026,
            genres=(),
            next_airing_at=None,
        ),
        idempotency_key="synthetic-shared",
        request_media=True,
    )


@pytest.mark.parametrize("rules", ["saved", "never-saved"])
def test_a_shared_request_is_refused_before_it_is_stored(db, library, monkeypatch, rules):
    if rules == "never-saved":  # then no unreadable download rule would stop the request
        delete_secret(db, OWNER, "acquisition_policy")
    use_key(monkeypatch, NEW_KEY)
    before = contents(db)
    with pytest.raises(households.HouseholdError) as told:
        ask_for_anime(db, library, OTHER)
    assert (str(told.value), told.value.status) == (OWNER_UNREADABLE, 503)
    with pytest.raises(SecretUnreadable):  # the owner can act, and gets the full explanation
        ask_for_anime(db, library, OWNER)
    assert changed_tables(before, contents(db)) == set()


def test_shared_requests_stay_queued_for_an_owner_who_must_wait(db, library, monkeypatch):
    ask_for_anime(db, library, OTHER)
    asked = []

    async def driver(db, *, context, heartbeat):
        asked.append(context.actor_user_id)
        raise RuntimeError("stop here")

    def consume():
        return asyncio.run(
            consume_shared_anime_queue(db, qualifier=lambda: "language-policy-v1", driver=driver)
        )

    before = contents(db)
    use_key(monkeypatch, NEW_KEY)
    assert consume() == () and asked == []
    assert changed_tables(before, contents(db)) == set()

    use_key(monkeypatch, OLD_KEY)
    consume()
    assert asked == [OTHER]


def test_tracker_sync_reports_the_account_as_paused(db, monkeypatch):
    use_key(monkeypatch, NEW_KEY)
    receipt = json.loads(run("sync-trackers").stdout)
    assert receipt["attempted"] == 1 and receipt["outcomes"] == {"paused": 1}
