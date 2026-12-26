"""Production scheduler wiring must retry watch sync without replaying history."""

from unittest.mock import AsyncMock, patch

from omakase.plus.media_cli import sync_media_once
from omakase.plus.media_sync import SchedulerReceipt


def test_media_scheduler_retries_only_previously_attempted_tracker_work(monkeypatch):
    monkeypatch.delenv("OMAKASE_PLUS_REVIEW_MODE", raising=False)
    db = object()
    receipt = object()
    with (
        patch("omakase.plus.media_cli.get_db", return_value=db),
        patch("omakase.plus.watch.anilist_sync.process_tracker_outbox") as tracker,
        patch("omakase.plus.media_cli.run_media_sync", new=AsyncMock(return_value=receipt)),
    ):
        assert sync_media_once() is receipt
    tracker.assert_called_once_with(db, attempted_only=True)


def test_review_scheduler_never_sends_tracker_updates(monkeypatch):
    monkeypatch.setenv("OMAKASE_PLUS_REVIEW_MODE", "true")
    with (
        patch("omakase.plus.media_cli.get_db"),
        patch("omakase.plus.watch.anilist_sync.process_tracker_outbox") as tracker,
        patch("omakase.plus.media_cli.run_media_sync", new=AsyncMock()),
    ):
        sync_media_once()
    tracker.assert_not_called()


def test_a_failing_step_before_the_checks_does_not_stop_them(monkeypatch):
    monkeypatch.delenv("OMAKASE_PLUS_REVIEW_MODE", raising=False)
    checks = AsyncMock(return_value=SchedulerReceipt(outcome="complete", monitor_results=()))
    with (
        patch("omakase.plus.media_cli.get_db"),
        patch(
            "omakase.plus.watch.anilist_sync.process_tracker_outbox",
            side_effect=TimeoutError("synthetic-private-detail"),
        ),
        patch(
            "omakase.plus.tracker_bridge_worker.sync_trackers_once",
            side_effect=OSError("synthetic-private-detail"),
        ),
        patch(
            "omakase.plus.household_requests.consume_shared_anime_queue",
            new=AsyncMock(side_effect=KeyError("synthetic-private-detail")),
        ),
        patch("omakase.plus.media_cli.run_media_sync", new=checks),
    ):
        receipt = sync_media_once()

    checks.assert_awaited_once()
    assert receipt.outcome == "degraded"
    assert [failure.split(" in ")[0] for failure in receipt.cleanup_failures] == [
        "watch updates: TimeoutError",
        "trackers: OSError",
        "household requests: KeyError",
    ]
    assert "synthetic-private-detail" not in "".join(receipt.cleanup_failures)
