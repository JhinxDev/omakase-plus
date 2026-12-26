"""User-requested Plex and provider removal workflow tests."""

from __future__ import annotations

import asyncio
import sqlite3
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader

from omakase.plus import connections
from omakase.plus import db as plus_db
from omakase.plus.manifest import build_library_manifest
from omakase.plus.media_store import (
    ensure_media_provider,
    record_sync_run,
    upsert_asset,
    upsert_monitor,
)
from omakase.plus.product_views import library_titles, title_detail
from omakase.plus.providers import playback
from omakase.plus.title_removal import (
    TitleRemovalError,
    confirm_plex_removals,
    process_provider_removals,
    request_title_removal,
    title_removal_preview,
)


@pytest.fixture
def db():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    plus_db.run_migrations(connection)
    yield connection
    connection.close()


def _seed_title(db, *, provenance: str = "omakase_created") -> tuple[int, int, int]:
    user_id = int(
        db.execute(
            "INSERT INTO users (email, password_hash) VALUES ('owner@example.com', 'hash')"
        ).lastrowid
    )
    planning_id = int(
        db.execute(
            """INSERT INTO anilist_plannings
               (user_id, anilist_id, title, status)
               VALUES (?, 151807, 'Solo Leveling', 'COMPLETED')""",
            (user_id,),
        ).lastrowid
    )
    monitor_id = upsert_monitor(
        db,
        user_id=user_id,
        anilist_id=151807,
        anilist_planning_id=planning_id,
        title="Solo Leveling",
        search_titles=("Ore dake Level Up na Ken",),
        format="TV",
        release_status="FINISHED",
        season_number=1,
        expected_episodes=12,
        aired_episodes=12,
    )
    provider_id = ensure_media_provider(
        db,
        user_id=user_id,
        kind="realdebrid",
        label="Real-Debrid",
        capabilities={"deletion": True},
        config={},
    )
    run_id = record_sync_run(
        db,
        monitor_id=monitor_id,
        outcome="complete",
        required_count=12,
        covered_count=12,
        accepted_count=1,
        detail="ready",
        completed_at="2026-07-28T08:00:00Z",
    )
    asset_id = upsert_asset(
        db,
        monitor_id=monitor_id,
        torrent_hash="A" * 40,
        source_title="Solo Leveling S01 1080p",
        source_folder="Solo.Leveling.S01",
        provider_id=provider_id,
        provider_asset_id="rd-solo-leveling",
        storage_backend="zurg",
        storage_locator="Solo.Leveling.S01",
        quality="1080p",
        ownership="monitor_owned" if provenance == "omakase_created" else "external",
        provenance=provenance,
        created_by_run_id=run_id if provenance == "omakase_created" else None,
        planned_coverage=range(1, 13),
        usable_coverage=range(1, 13),
        inventory_fingerprint="b" * 64,
        inventory_verified_at="2026-07-28T08:00:00Z",
        status="downloaded",
        progress=100,
    )
    db.commit()
    return user_id, monitor_id, asset_id


def _curator_receipt(*, include_title: bool) -> dict:
    coverage = (
        [
            {
                "anilist_id": 151807,
                "section": "Anime",
                "season_number": 1,
                "usable_count": 12,
                "plex_visible_count": 12,
            }
        ]
        if include_title
        else []
    )
    counts = {
        "Anime": 1 if include_title else 0,
        "Anime Movies": 0,
        "TV Shows": 0,
        "Movies": 0,
    }
    return {
        "schema_version": "curator-receipt-v2",
        "run_id": "remove-solo-20260728",
        "started_at": "2026-07-28T08:06:00Z",
        "completed_at": "2026-07-28T08:06:08Z",
        "outcome": "success",
        "mode": "live",
        "topology_converged": True,
        "manifest_generated_at": "2026-07-28T08:05:30Z",
        "observed_sections": [
            {"key": index, "title": title, "count": count}
            for index, (title, count) in enumerate(counts.items(), start=1)
        ],
        "converged_section_counts": counts,
        "title_coverage": coverage,
        "blocked_assets": [],
        "errors": [],
    }


def _render(page, **context):
    templates = Path(__file__).resolve().parents[2] / "src/omakase/plus/templates"
    env = Environment(
        loader=ChoiceLoader(
            [
                DictLoader(
                    {
                        "base.html": "{% block page_actions %}{% endblock %}{% block content %}{% endblock %}"
                    }
                ),
                FileSystemLoader(templates),
            ]
        ),
        autoescape=True,
    )
    return env.get_template(page).render(csrf_token="fixture", **context)


def _render_removal(preview, **more):
    return _render("title_remove.html", removal=preview, **more)


@pytest.mark.parametrize("staying,says", [(1, "1 more file stays"), (13, "13 more files stay")])
def test_the_removal_page_names_the_files_it_leaves(db, staying, says):
    owner, monitor, _ = _seed_title(db, provenance="pre_existing")
    preview = title_removal_preview(db, user_id=owner, monitor_id=monitor)
    preview |= {"asset_count": 11, "local_file_count": 11, "server_file_count": 11}

    assert "on the server.</strong>" not in _render_removal(preview)
    assert says in _render_removal(preview | {"unclear_file_count": staying})


@pytest.mark.parametrize("mine, says", [(True, True), (False, False)])
def test_a_finished_removal_still_names_the_files_it_left(db, mine, says):
    owner, monitor, _ = _seed_title(db, provenance="omakase_created")
    request_title_removal(
        db,
        user_id=owner,
        monitor_id=monitor,
        confirmation="Solo Leveling",
        requested_at="2026-12-26T08:00:00Z",
    )
    preview = title_removal_preview(db, user_id=owner, monitor_id=monitor)
    preview["progress"]["status"] = "complete"
    preview |= {"unclear_file_count": 4, "may_delete_files": mine}

    assert ("4 files stay on the server." in _render_removal(preview)) is says
    assert "on the server." not in _render_removal(preview | {"unclear_file_count": 0})


def test_removal_review_names_only_eligible_deletion_destination_and_protects_history(db):
    owner, monitor, _ = _seed_title(db, provenance="pre_existing")
    preview = title_removal_preview(db, user_id=owner, monitor_id=monitor)
    html = _render_removal(preview)
    assert preview["progress"] is None
    assert preview["eligible_provider_count"] == 0
    assert preview["retained_asset_count"] == 1
    assert ">Remove from Plex</button>" in html
    assert "Remove from Plex and Real-Debrid" not in html
    assert "Watch history and ratings are kept" in html
    assert 'name="confirmation"' in html and 'name="csrf_token"' in html
    assert "autofocus" in html and ">Back to title</a>" in html
    assert "proof-ordered" not in html and "curator" not in html
    preview["shared_plex_title"] = True
    blocked = _render_removal(preview)
    assert "Removal is blocked." in blocked and "disabled" in blocked


@pytest.mark.parametrize(
    "status,deleted,expected",
    [
        ("awaiting_plex", 0, "Queued · waiting for Plex"),
        ("plex_removed", 0, "In progress · removed from Plex"),
        ("provider_failed", 0, "Cleanup failed"),
        ("provider_failed", 1, "Partially completed"),
        ("complete", 1, "Completed"),
    ],
)
def test_removal_result_states_do_not_offer_duplicate_destructive_form(
    db, status, deleted, expected
):
    owner, monitor, _ = _seed_title(db)
    preview = title_removal_preview(db, user_id=owner, monitor_id=monitor)
    preview["progress"] = dict(
        status=status,
        scope="plex_and_provider",
        deleted_count=deleted,
        failed_count=1,
        pending_count=0,
        retained_count=1,
        detail="Synthetic state <script>alert(1)</script>",
    )
    html = _render_removal(preview)
    assert expected in html
    assert f'action="/plus/library/{monitor}/remove"' not in html
    assert "1 source item kept" in html
    assert "Removing media never changes AniList" in html
    assert "&lt;script&gt;" in html and "<script>" not in html


def test_preview_and_retry_preserve_completed_provider_operations(db):
    owner, monitor, original_asset = _seed_title(db)
    provider_id = db.execute("SELECT id FROM media_providers").fetchone()[0]
    upsert_asset(
        db,
        monitor_id=monitor,
        torrent_hash="F" * 40,
        source_title="Second owned item",
        provider_id=provider_id,
        provider_asset_id="rd-second",
        ownership="monitor_owned",
        provenance="omakase_created",
        status="downloaded",
        created_by_run_id=db.execute(
            "SELECT created_by_run_id FROM media_assets WHERE id = ?", (original_asset,)
        ).fetchone()[0],
    )
    request_title_removal(
        db,
        user_id=owner,
        monitor_id=monitor,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
    )
    confirm_plex_removals(db, _curator_receipt(include_title=False))

    class FakeProvider:
        def __init__(self):
            self.deleted = []
            self.fail_second = True

        async def get_item(self, external_id):
            return object()

        async def delete_item(self, external_id):
            self.deleted.append(external_id)
            return not (self.fail_second and external_id == "rd-second")

    provider = FakeProvider()
    for failed in (True, False):
        provider.fail_second = failed
        asyncio.run(
            process_provider_removals(
                db, provider_factory=lambda *_: provider, completed_at="2026-07-28T08:07:00Z"
            )
        )
        progress = title_removal_preview(db, user_id=owner, monitor_id=monitor)["progress"]
        assert progress["status"] == ("provider_failed" if failed else "complete")
        assert progress["deleted_count"] == (1 if failed else 2)
        assert progress["failed_count"] == (1 if failed else 0)
    assert provider.deleted == ["rd-solo-leveling", "rd-second", "rd-second"]


def test_request_unpublishes_media_without_touching_completed_anilist_state(db):
    """Changing the local planning row would recreate the reported AniList regression."""
    user_id, monitor_id, asset_id = _seed_title(db)

    result = request_title_removal(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
    )

    monitor = db.execute(
        "SELECT active, next_check_at FROM media_monitors WHERE id = ?", (monitor_id,)
    ).fetchone()
    asset = db.execute(
        "SELECT status, last_error FROM media_assets WHERE id = ?", (asset_id,)
    ).fetchone()
    planning = db.execute(
        "SELECT status FROM anilist_plannings WHERE user_id = ? AND anilist_id = 151807",
        (user_id,),
    ).fetchone()
    removal_asset = db.execute(
        """SELECT outcome FROM media_title_removal_assets
           WHERE removal_id = ? AND asset_id = ?""",
        (result["id"], asset_id),
    ).fetchone()

    assert tuple(monitor) == (0, None)
    assert tuple(asset) == ("quarantined", "USER_REMOVAL_REQUESTED")
    assert planning["status"] == "COMPLETED"
    assert removal_asset["outcome"] == "pending"
    assert build_library_manifest(db)["titles"] == []
    card = library_titles(db, user_id=user_id)[0]
    detail = title_detail(db, user_id=user_id, monitor_id=monitor_id)
    assert (card["state"], card["status_label"]) == ("acquiring", "Removing from Plex")
    assert card["last_result"] == "Waiting for a converged Plex curator receipt"
    assert detail["removal"]["status_label"] == "Removing from Plex"


def test_visible_curator_receipt_cannot_unlock_provider_deletion(db):
    """Deleting before Plex proves absence would reintroduce broken library links."""
    user_id, monitor_id, _asset_id = _seed_title(db)
    request_title_removal(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
    )

    assert confirm_plex_removals(db, _curator_receipt(include_title=True)) == ()


def test_curator_receipt_completed_before_request_cannot_unlock_deletion(db):
    """Distributed clock anomalies cannot bypass the proof ordering constraint."""
    user_id, monitor_id, _asset_id = _seed_title(db)
    request_title_removal(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
    )
    receipt = _curator_receipt(include_title=False)
    receipt["started_at"] = "2026-07-28T08:04:00Z"
    receipt["completed_at"] = "2026-07-28T08:04:08Z"

    assert confirm_plex_removals(db, receipt) == ()


def test_global_curator_error_cannot_prove_plex_absence(db):
    """A section-wide scan failure makes every missing title ambiguous."""
    user_id, monitor_id, _ = _seed_title(db)
    removal = request_title_removal(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
    )
    receipt = _curator_receipt(include_title=False)
    receipt["outcome"] = "degraded"
    receipt["errors"] = [
        {
            "code": "PLEX_SCAN_FAILED",
            "anilist_id": None,
            "detail": "Anime section scan did not complete",
        }
    ]

    assert confirm_plex_removals(db, receipt) == ()
    assert (
        db.execute(
            "SELECT status FROM media_title_removals WHERE id = ?",
            (removal["id"],),
        ).fetchone()[0]
        == "awaiting_plex"
    )
    assert (
        db.execute("SELECT status FROM media_title_removals").fetchone()["status"]
        == "awaiting_plex"
    )


def test_absent_curator_receipt_deletes_only_owned_realdebrid_media(db):
    """Weakening eligibility would delete adopted or shared provider content."""
    user_id, monitor_id, owned_asset_id = _seed_title(db)
    provider_id = db.execute(
        "SELECT provider_id FROM media_assets WHERE id = ?", (owned_asset_id,)
    ).fetchone()["provider_id"]
    adopted_asset_id = upsert_asset(
        db,
        monitor_id=monitor_id,
        torrent_hash="C" * 40,
        source_title="Solo Leveling adopted backup",
        source_folder="Solo.Leveling.Adopted",
        provider_id=provider_id,
        provider_asset_id="rd-adopted",
        storage_backend="zurg",
        storage_locator="Solo.Leveling.Adopted",
        ownership="external",
        provenance="adopted",
        planned_coverage=(1,),
        usable_coverage=(1,),
        inventory_fingerprint="d" * 64,
        inventory_verified_at="2026-07-28T08:00:00Z",
        status="downloaded",
        progress=100,
    )
    db.commit()
    removal = request_title_removal(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
    )

    assert confirm_plex_removals(db, _curator_receipt(include_title=False)) == (removal["id"],)

    class FakeProvider:
        def __init__(self):
            self.deleted: list[str] = []

        async def get_item(self, external_id: str):
            return object()

        async def delete_item(self, external_id: str) -> bool:
            self.deleted.append(external_id)
            return True

    provider = FakeProvider()
    processed = asyncio.run(
        process_provider_removals(
            db,
            provider_factory=lambda *_: provider,
            completed_at="2026-07-28T08:06:09Z",
        )
    )

    rows = {
        row["asset_id"]: row["outcome"]
        for row in db.execute(
            """SELECT asset_id, outcome FROM media_title_removal_assets
               WHERE removal_id = ?""",
            (removal["id"],),
        ).fetchall()
    }
    assert processed == 1
    assert provider.deleted == ["rd-solo-leveling"]
    assert rows == {owned_asset_id: "deleted", adopted_asset_id: "retained"}
    assert tuple(
        db.execute(
            "SELECT status, completed_at FROM media_title_removals WHERE id = ?",
            (removal["id"],),
        ).fetchone()
    ) == ("complete", "2026-07-28T08:06:09Z")


@pytest.mark.parametrize("kind", ["qbittorrent", "realdebrid"])
def test_each_copy_is_deleted_at_the_app_that_holds_it(db, kind):
    """Asked at the other app, a copy looked deleted while it stayed where it was."""
    user_id, monitor_id, asset_id = _seed_title(db)
    db.execute("UPDATE media_providers SET kind = ?", (kind,))
    removal = request_title_removal(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
    )
    confirm_plex_removals(db, _curator_receipt(include_title=False))
    apps = {"qbittorrent": _RealDebrid(), "realdebrid": _RealDebrid()}

    asyncio.run(
        process_provider_removals(
            db,
            provider_factory=lambda user, app: apps[app] if user == user_id else None,
            completed_at="2026-07-28T08:07:00Z",
        )
    )

    assert {app: account.deleted for app, account in apps.items() if account.asked} == {
        kind: ["rd-solo-leveling"]
    }
    assert tuple(
        db.execute(
            "SELECT outcome FROM media_title_removal_assets WHERE removal_id = ?", (removal["id"],)
        ).fetchone()
    ) == ("deleted",)
    status = db.execute("SELECT status FROM media_assets WHERE id = ?", (asset_id,)).fetchone()[0]
    assert status == "removed"


def test_a_copy_stays_open_while_its_app_is_not_connected(db):
    user_id, monitor_id, asset_id = _seed_title(db)
    db.execute("UPDATE media_providers SET kind = 'qbittorrent'")
    request_title_removal(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
    )
    confirm_plex_removals(db, _curator_receipt(include_title=False))

    asyncio.run(
        process_provider_removals(
            db, provider_factory=lambda *_: None, completed_at="2026-07-28T08:07:00Z"
        )
    )

    row = db.execute("SELECT outcome, detail FROM media_title_removal_assets").fetchone()
    assert tuple(row) == ("failed", "qBittorrent is not connected")
    assert db.execute("SELECT status FROM media_title_removals").fetchone()[0] == "provider_failed"
    status = db.execute("SELECT status FROM media_assets WHERE id = ?", (asset_id,)).fetchone()[0]
    assert status != "removed"


def test_provider_completion_timestamp_never_precedes_plex_proof(db):
    """A slower host clock cannot violate the durable removal chronology."""
    user_id, monitor_id, _asset_id = _seed_title(db)
    removal = request_title_removal(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
    )
    assert confirm_plex_removals(db, _curator_receipt(include_title=False)) == (removal["id"],)

    class MissingProviderItem:
        async def get_item(self, external_id: str):
            return None

        async def delete_item(self, external_id: str) -> bool:
            raise AssertionError("An absent provider item must not be deleted")

    asyncio.run(
        process_provider_removals(
            db,
            provider_factory=lambda *_: MissingProviderItem(),
            completed_at="2026-07-28T08:05:59Z",
        )
    )

    row = db.execute(
        """SELECT plex_removed_at, completed_at
           FROM media_title_removals WHERE id = ?""",
        (removal["id"],),
    ).fetchone()
    assert tuple(row) == ("2026-07-28T08:06:08Z", "2026-07-28T08:06:08Z")


def test_confirmation_and_shared_plex_title_are_checked_before_mutation(db):
    """Removing a shared title would make another user's Plex entry disappear."""
    user_id, monitor_id, _asset_id = _seed_title(db)
    other_user = int(
        db.execute(
            "INSERT INTO users (email, password_hash) VALUES ('friend@example.com', 'hash')"
        ).lastrowid
    )
    other_monitor = upsert_monitor(
        db,
        user_id=other_user,
        anilist_id=151807,
        title="Solo Leveling",
        format="TV",
        release_status="FINISHED",
        season_number=1,
        expected_episodes=12,
        aired_episodes=12,
    )
    provider_id = ensure_media_provider(
        db,
        user_id=other_user,
        kind="local_import",
        label="Friend library",
        capabilities={"local_storage": True},
        config={},
    )
    upsert_asset(
        db,
        monitor_id=other_monitor,
        torrent_hash="E" * 40,
        source_title="Solo Leveling friend copy",
        provider_id=provider_id,
        provider_asset_id="friend-copy",
        storage_backend="local",
        storage_locator="Solo Leveling/Episode 01.mkv",
        ownership="external",
        provenance="adopted",
        planned_coverage=(1,),
        usable_coverage=(1,),
        inventory_fingerprint="f" * 64,
        inventory_verified_at="2026-07-28T08:00:00Z",
        status="downloaded",
        progress=100,
    )
    db.commit()

    with pytest.raises(TitleRemovalError, match="shared Plex title"):
        request_title_removal(
            db,
            user_id=user_id,
            monitor_id=monitor_id,
            confirmation="Solo Leveling",
            requested_at="2026-07-28T08:05:00Z",
        )

    assert db.execute("SELECT COUNT(*) FROM media_title_removals").fetchone()[0] == 0
    assert (
        db.execute("SELECT active FROM media_monitors WHERE id = ?", (monitor_id,)).fetchone()[0]
        == 1
    )


@pytest.mark.parametrize("provenance", ["omakase_created", "pre_existing"])
def test_plex_only_retains_assets_and_never_opens_provider(db, provenance):
    user_id, monitor_id, asset_id = _seed_title(db, provenance=provenance)
    before = dict(db.execute("SELECT * FROM media_assets WHERE id = ?", (asset_id,)).fetchone())
    result = request_title_removal(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
        scope="plex_only",
    )
    assert (
        dict(db.execute("SELECT * FROM media_assets WHERE id = ?", (asset_id,)).fetchone())
        == before
    )
    assert db.execute("SELECT outcome FROM media_title_removal_assets").fetchone()[0] == "retained"
    assert confirm_plex_removals(db, _curator_receipt(include_title=True)) == ()
    stale = _curator_receipt(include_title=False)
    stale["manifest_generated_at"] = "2026-07-28T08:05:00Z"
    assert confirm_plex_removals(db, stale) == ()
    assert confirm_plex_removals(db, _curator_receipt(include_title=False)) == ()
    _native_snapshot(db)
    assert confirm_plex_removals(db, _curator_receipt(include_title=False)) == (result["id"],)

    def forbidden_provider(user_id):
        raise AssertionError("Plex-only cleanup must never instantiate a provider")

    assert (
        asyncio.run(
            process_provider_removals(
                db,
                provider_factory=forbidden_provider,
                completed_at="2026-07-28T08:07:00Z",
            )
        )
        == 0
    )
    removal = db.execute("SELECT * FROM media_title_removals").fetchone()
    assert removal["scope"] == "plex_only" and removal["status"] == "complete"
    assert "retained" in removal["detail"]
    assert (
        dict(db.execute("SELECT * FROM media_assets WHERE id = ?", (asset_id,)).fetchone())
        == before
    )


def test_existing_manual_removal_default_scope_is_preserved(db):
    user_id, monitor_id, _ = _seed_title(db)
    request_title_removal(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
    )
    assert db.execute("SELECT scope FROM media_title_removals").fetchone()[0] == "plex_and_provider"


def _native_snapshot(
    db,
    *,
    generated_at="2026-07-28T08:06:10Z",
    season=None,
    section="Anime",
    media_type="show",
    path_evidence=False,
):
    from omakase.plus.watch.plex_sync import store_plex_library_snapshot

    items = (
        []
        if season is None
        else [
            {
                "rating_key": "123",
                "section": section,
                "media_type": media_type,
                "title": "Solo Leveling",
                "season_number": season,
                "episode_total": 12,
                "watched_through": 0,
                "last_viewed_at": None,
            }
        ]
    )
    if path_evidence and items:
        items[0].update(
            managed_paths=[{"canonical_title": "Solo Leveling", "season_number": season}],
            path_identity_complete=True,
        )
    store_plex_library_snapshot(
        db,
        {
            "schema_version": "plex-library-snapshot-v1",
            "generated_at": generated_at,
            "items": items,
        },
        received_at=generated_at,
    )


@pytest.mark.parametrize("mode", ["missing", "stale", "present", "ambiguous_section"])
def test_plex_only_native_snapshot_required_before_complete(db, mode):
    owner, monitor, _ = _seed_title(db)
    request_title_removal(
        db,
        user_id=owner,
        monitor_id=monitor,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
        scope="plex_only",
    )
    if mode == "stale":
        _native_snapshot(db, generated_at="2026-07-28T08:06:00Z")
    elif mode != "missing":
        _native_snapshot(db, season=1, section="Movies" if mode == "ambiguous_section" else "Anime")
    assert confirm_plex_removals(db, _curator_receipt(include_title=False)) == ()
    assert db.execute("SELECT status FROM media_title_removals").fetchone()[0] == "awaiting_plex"


def test_plex_only_native_snapshot_other_season_does_not_block_exact_removal(db):
    owner, monitor, _ = _seed_title(db)
    result = request_title_removal(
        db,
        user_id=owner,
        monitor_id=monitor,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
        scope="plex_only",
    )
    _native_snapshot(db, season=2, path_evidence=True)
    assert confirm_plex_removals(db, _curator_receipt(include_title=False)) == (result["id"],)
    assert db.execute("SELECT season_number FROM plex_library_items").fetchone()[0] == 2


@pytest.mark.parametrize(
    "refs,complete,native_season,allowed",
    [
        ([{"canonical_title": "Solo Leveling", "season_number": 1}], True, 1, False),
        ([{"canonical_title": "Solo Leveling", "season_number": 1}], True, 2, False),
        ([], False, 2, False),
        (None, None, 2, False),
        ([{"canonical_title": "Unrelated", "season_number": 1}], True, 1, True),
        ([], True, 1, True),
    ],
)
def test_plex_withdrawal_keeps_path_presence_and_uncertainty_even_after_native_rename(
    db, refs, complete, native_season, allowed
):
    from omakase.plus.watch.plex_sync import store_plex_library_snapshot

    owner, monitor, _ = _seed_title(db)
    removal = request_title_removal(
        db,
        user_id=owner,
        monitor_id=monitor,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
        scope="plex_only",
    )
    item = {
        "rating_key": "123",
        "section": "Anime",
        "media_type": "show",
        "title": "Renamed display title",
        "season_number": native_season,
        "episode_total": 12,
        "watched_through": 0,
        "last_viewed_at": None,
    }
    if refs is not None:
        item.update(managed_paths=refs, path_identity_complete=complete)
    store_plex_library_snapshot(
        db,
        {
            "schema_version": "plex-library-snapshot-v1",
            "generated_at": "2026-07-28T08:06:10Z",
            "items": [item],
        },
        received_at="2026-07-28T08:06:10Z",
    )
    assert confirm_plex_removals(db, _curator_receipt(include_title=False)) == (
        (removal["id"],) if allowed else ()
    )


def test_plex_only_shared_owner_withdrawals_preserve_native_shared_title(db):
    user_id, monitor_id, _asset_id = _seed_title(db)
    other_user = int(
        db.execute(
            "INSERT INTO users (email, password_hash) VALUES ('friend@example.com', 'hash')"
        ).lastrowid
    )
    other_monitor = upsert_monitor(
        db,
        user_id=other_user,
        anilist_id=151807,
        title="Solo Leveling",
        format="TV",
        release_status="FINISHED",
        season_number=1,
        expected_episodes=12,
        aired_episodes=12,
    )
    provider_id = ensure_media_provider(
        db,
        user_id=other_user,
        kind="local_import",
        label="Friend library",
        capabilities={"local_storage": True},
        config={},
    )
    upsert_asset(
        db,
        monitor_id=other_monitor,
        torrent_hash="E" * 40,
        source_title="Solo Leveling S01 1080p",
        source_folder="Solo.Leveling.S01",
        quality="1080p",
        provider_id=provider_id,
        provider_asset_id="friend-copy",
        storage_backend="local",
        storage_locator="Solo Leveling/Episode 01.mkv",
        ownership="external",
        provenance="adopted",
        planned_coverage=(1,),
        usable_coverage=(1,),
        inventory_fingerprint="f" * 64,
        inventory_verified_at="2026-07-28T08:00:00Z",
        status="downloaded",
        progress=100,
    )
    db.commit()

    original_friend = dict(
        db.execute("SELECT * FROM media_monitors WHERE id=?", (other_monitor,)).fetchone()
    )
    first = request_title_removal(
        db,
        user_id=user_id,
        monitor_id=monitor_id,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
        scope="plex_only",
    )
    assert (
        dict(db.execute("SELECT * FROM media_monitors WHERE id=?", (other_monitor,)).fetchone())
        == original_friend
    )
    assert len(build_library_manifest(db)["titles"]) == 1
    _native_snapshot(db, season=1)
    assert confirm_plex_removals(db, _curator_receipt(include_title=False)) == ()
    second = request_title_removal(
        db,
        user_id=other_user,
        monitor_id=other_monitor,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:06:20Z",
        scope="plex_only",
    )
    assert build_library_manifest(db)["titles"] == []
    _native_snapshot(db, generated_at="2026-07-28T08:07:00Z")
    receipt = _curator_receipt(include_title=False)
    receipt["manifest_generated_at"] = "2026-07-28T08:06:30Z"
    receipt["completed_at"] = "2026-07-28T08:06:50Z"
    assert confirm_plex_removals(db, receipt) == (first["id"], second["id"])
    assert [row[0] for row in db.execute("SELECT status FROM media_assets")] == [
        "downloaded",
        "downloaded",
    ]


def test_plex_only_movie_native_absence_requires_exact_movie_identity(db):
    owner, monitor, _ = _seed_title(db)
    db.execute(
        "UPDATE media_monitors SET format='MOVIE', season_number=NULL WHERE id=?", (monitor,)
    )
    db.commit()
    removal = request_title_removal(
        db,
        user_id=owner,
        monitor_id=monitor,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
        scope="plex_only",
    )
    _native_snapshot(db, season=0, section="Anime Movies", media_type="movie")
    assert confirm_plex_removals(db, _curator_receipt(include_title=False)) == ()
    _native_snapshot(db, generated_at="2026-07-28T08:06:20Z")
    assert confirm_plex_removals(db, _curator_receipt(include_title=False)) == (removal["id"],)
    assert (
        db.execute("SELECT completed_at FROM media_title_removals").fetchone()[0]
        == "2026-07-28T08:06:20Z"
    )


def test_cloud_only_title_removal_queues_provider_cleanup_and_template_exposes_rd_form(
    db, monkeypatch
):

    from omakase.plus import local_list, title_removal

    owner, monitor, _ = _seed_title(db)
    monkeypatch.setattr(
        title_removal.playback_providers, "select", lambda *_: SimpleNamespace(cloud_route=True)
    )
    monkeypatch.setattr(title_removal.playback_providers, "plex_linked", lambda *_: False)
    local_list.set_local_removed(db, user_id=owner, monitor_id=monitor, removed=True)

    preview = title_removal_preview(db, user_id=owner, monitor_id=monitor)
    assert preview["cloud_only"] is True
    html = _render_removal({**preview, "local_list_removed": True})
    assert ">Back to title</a>" in html
    assert ">Cancel</a>" not in html
    assert ">Delete these copies</button>" in html and "1 copy at Real-Debrid" in html
    assert 'name="confirmation"' in html

    receipt = request_title_removal(
        db,
        user_id=owner,
        monitor_id=monitor,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:05:00Z",
    )
    assert receipt["status"] == "plex_removed"

    class FakeRD:
        def __init__(self):
            self.deleted = []

        async def get_item(self, external_id):
            return object()

        async def delete_item(self, external_id):
            self.deleted.append(external_id)
            return True

    rd = FakeRD()
    processed = asyncio.run(
        process_provider_removals(
            db,
            provider_factory=lambda *_: rd,
            completed_at="2026-07-28T08:05:05Z",
        )
    )
    assert processed == 1
    assert rd.deleted == ["rd-solo-leveling"]
    row = db.execute("SELECT status, curator_run_id FROM media_title_removals").fetchone()
    assert tuple(row) == ("complete", "cloud-only")
    assert "Quick delete copy" not in html


class _RealDebrid:
    """Stands in for the account and records what would be deleted there."""

    def __init__(self):
        self.asked, self.deleted = [], []

    def __call__(self, token):
        return self

    async def get_torrent(self, torrent_id, *, require_definite_absence=False):
        from types import SimpleNamespace

        self.asked.append(torrent_id)
        return SimpleNamespace(id=torrent_id, torrent_hash="A" * 40)

    async def delete_torrent(self, torrent_id, *, require_exact_id=False):
        self.deleted.append(torrent_id)
        return True

    # A removal by hand uses these names, and so does qBittorrent.
    get_item = get_torrent

    async def delete_item(self, external_id, *, delete_files=True):
        assert delete_files, "the downloaded files have to go as well"
        return await self.delete_torrent(external_id)


def _automatic_cleanup(db, monkeypatch, *, plex: bool, server: bool = False, expected: str = ""):
    """Finish a title long ago with the clean-ups on, up to the step that deletes copies."""
    from omakase.plus import completion_cleanup, realdebrid
    from omakase.plus.secrets import store_secret

    monkeypatch.setenv("OMAKASE_PLUS_PRIVATE", "true")
    monkeypatch.setenv("OMAKASE_PLUS_MASTER_KEY", "a" * 64)
    account = _RealDebrid()
    monkeypatch.setattr(realdebrid, "RealDebridClient", account)
    owner, monitor, _ = _seed_title(db)
    db.execute("UPDATE media_monitors SET keep_completed_in_plex=0 WHERE id=?", (monitor,))
    db.execute(
        """INSERT INTO watch_entries (user_id, monitor_id, anilist_id, season_number,
               status, progress_episodes, episode_total, completed_at, last_source)
           VALUES (?, ?, 151807, 1, 'completed', 12, 12, '2026-07-28T08:04:00Z', 'manual')""",
        (owner, monitor),
    )
    store_secret(db, owner, "realdebrid_api_key", "synthetic-token")
    if plex:
        store_secret(db, owner, "plex_url", "http://plex.invalid:32400")
        store_secret(db, owner, "plex_token", "synthetic-plex-token")
    completion_cleanup.set_completion_cleanup_preference(db, user_id=owner, remove_from_plex=plex)
    completion_cleanup.set_realdebrid_cleanup_preference(db, user_id=owner, enabled=True)
    completion_cleanup.set_server_cleanup_preference(db, user_id=owner, enabled=server, now=0.0)
    queued = completion_cleanup.queue_completion_cleanup(
        db, user_id=owner, monitor_id=monitor, requested_at="2026-07-28T08:05:00Z"
    )
    db.commit()
    assert queued["status"] == (expected or ("awaiting_plex" if plex else "plex_removed")), queued
    if plex:
        assert confirm_plex_removals(db, _curator_receipt(include_title=False))
    return owner, monitor, account


def test_a_removal_by_hand_cancels_the_automatic_cleanup_that_still_waits(db, monkeypatch):
    from omakase.plus import completion_cleanup

    with monkeypatch.context() as playing:
        playing.setattr(completion_cleanup, "has_active_playback_hold", lambda *_, **__: True)
        owner, monitor, account = _automatic_cleanup(
            db, monkeypatch, plex=False, expected="deferred"
        )
    request_title_removal(
        db,
        user_id=owner,
        monitor_id=monitor,
        confirmation="Solo Leveling",
        requested_at="2026-07-28T08:06:00Z",
    )
    db.execute(
        "UPDATE media_title_removals SET status='complete', completed_at='2026-07-28T08:06:30Z'"
    )
    # The same title is downloaded again before the next check for waiting clean-ups.
    db.execute("UPDATE media_assets SET status='downloaded', provider_asset_id='downloaded-again'")
    db.commit()

    assert completion_cleanup.process_deferred_completion_cleanup(db) == []

    _finish(db)
    assert account.asked == account.deleted == []
    assert db.execute("SELECT count(*) FROM media_title_removals").fetchone()[0] == 1
    assert db.execute("SELECT status FROM media_assets").fetchone()[0] == "downloaded"


def _finish(db):
    def no_provider(*_):
        raise AssertionError("An automatic clean-up checks the account itself")

    asyncio.run(
        process_provider_removals(
            db, provider_factory=no_provider, completed_at="2026-07-28T08:07:00Z"
        )
    )


@pytest.mark.parametrize("plex", [True, False])
def test_automatic_cleanup_after_realdebrid_was_disconnected_says_the_copy_was_kept(
    db, monkeypatch, plex
):
    owner, monitor, account = _automatic_cleanup(db, monkeypatch, plex=plex)
    connections.disconnect_connection(db, owner, "realdebrid")

    _finish(db)

    assert account.asked == account.deleted == []
    receipt = db.execute("SELECT status, detail FROM media_title_removals").fetchone()
    assert receipt["status"] == "complete"
    assert "1 source item kept at Real-Debrid." in receipt["detail"]
    assert "deleted" not in receipt["detail"] and ("Plex" in receipt["detail"]) is plex
    copy = db.execute("SELECT outcome, detail FROM media_title_removal_assets").fetchone()
    assert copy["outcome"] == "retained" and "Kept" in copy["detail"]
    run = db.execute("SELECT detail FROM media_sync_runs WHERE outcome='removal_complete'")
    assert run.fetchone()["detail"] == receipt["detail"]
    title = title_detail(db, user_id=owner, monitor_id=monitor)
    label = "Removed from Plex" if plex else "Copy kept"
    assert title["status_label"] == title["removal"]["status_label"] == label

    html = _render_removal(title_removal_preview(db, user_id=owner, monitor_id=monitor))
    assert "The source media was not deleted." in html
    assert "<p>1 source item kept at Real-Debrid. Omakase only deletes copies" in html
    assert "Removed from Real-Debrid" not in html and ("Removed from Plex" in html) is plex
    assert "Shared, adopted" not in html


@pytest.mark.parametrize("plex", [True, False])
def test_automatic_cleanup_that_deleted_the_copy_says_so(db, monkeypatch, plex):
    owner, monitor, account = _automatic_cleanup(db, monkeypatch, plex=plex)

    _finish(db)

    assert account.deleted == ["rd-solo-leveling"]
    detail = db.execute("SELECT detail FROM media_title_removals").fetchone()[0]
    assert detail == ("Removed from Plex. " if plex else "") + "1 Real-Debrid item deleted."
    title = title_detail(db, user_id=owner, monitor_id=monitor)
    assert title["status_label"] == title["removal"]["status_label"] == "Media removed"
    html = _render_removal(title_removal_preview(db, user_id=owner, monitor_id=monitor))
    assert "Real-Debrid item removed." in html
    assert "was not deleted" not in html and "kept at" not in html


def test_an_older_receipt_is_shown_as_what_was_recorded_for_its_copies(db, monkeypatch):
    owner, monitor, _ = _automatic_cleanup(db, monkeypatch, plex=True)
    connections.disconnect_connection(db, owner, "realdebrid")
    _finish(db)
    db.execute(
        "UPDATE media_title_removals SET detail='Removed from Plex and eligible Real-Debrid media deleted'"
    )

    said = "Removed from Plex. 1 source item kept at Real-Debrid."
    progress = title_removal_preview(db, user_id=owner, monitor_id=monitor)["progress"]
    assert progress["detail"] == said
    title = title_detail(db, user_id=owner, monitor_id=monitor)
    assert title["last_result"] == title["removal"]["detail"] == said


def test_a_removal_without_plex_never_mentions_plex(db, monkeypatch):
    from omakase.plus.tv_collection_activity import inventory_history

    owner, monitor, _ = _automatic_cleanup(db, monkeypatch, plex=False)
    db.execute("DELETE FROM completion_realdebrid_removals")  # as if a person had asked for it

    def disconnected(_user_id):
        raise RuntimeError("no account")

    asyncio.run(
        process_provider_removals(
            db, provider_factory=disconnected, completed_at="2026-07-28T08:07:00Z"
        )
    )

    receipt = db.execute("SELECT status, detail FROM media_title_removals").fetchone()
    assert tuple(receipt) == ("provider_failed", "1 Real-Debrid item still to delete.")
    html = _render_removal(title_removal_preview(db, user_id=owner, monitor_id=monitor))
    assert "Removed from Plex" not in html
    assert [row["detail"] for row in inventory_history(db, user_id=owner)] == [
        "Removed from your library"
    ]


REQUESTED = "2026-07-28T08:05:00Z"


def _stored_removal(
    db, *, written, status="complete", files=(), copies=(), files_deleted_at=REQUESTED
):
    """Store a removal without Plex, with the text that was written at the time."""
    from omakase.plus import package_receipts

    owner, monitor, first = _seed_title(db)
    package_receipts.record_package_receipt(
        db,
        user_id=owner,
        domain="anime",
        canonical_id=str(monitor),
        monitor_id=monitor,
        title="Solo Leveling",
        season_number=1,
        files=[{"relative_path": path, "filename": path} for path in files],
        status="deleted",
        now=files_deleted_at,
    )
    removal = db.execute(
        """INSERT INTO media_title_removals (user_id, monitor_id, anilist_id, season_number, title,
               requested_at, status, curator_run_id, plex_removed_at, completed_at, detail, scope)
           VALUES (?, ?, 151807, 1, 'Solo Leveling', ?, ?, ?, ?, ?, ?, 'plex_and_provider')""",
        (
            owner,
            monitor,
            REQUESTED,
            status,
            "" if status == "awaiting_plex" else "cloud-only",
            None if status == "awaiting_plex" else REQUESTED,
            REQUESTED if status == "complete" else None,
            written,
        ),
    ).lastrowid
    for number, (kind, name, outcome) in enumerate(copies):
        asset = first
        if number:
            asset = db.execute(
                "INSERT INTO media_assets (monitor_id, torrent_hash, source_title) VALUES (?, ?, ?)",
                (monitor, f"{number:040x}", name),
            ).lastrowid
        db.execute(
            """INSERT INTO media_title_removal_assets
                   (removal_id, asset_id, provider_kind, provider_asset_id, outcome)
               VALUES (?, ?, ?, ?, ?)""",
            (removal, asset, kind, name, outcome),
        )
    db.commit()
    return owner, monitor


EARLIER_DONE = "Removed from Plex and eligible Real-Debrid media deleted"
EARLIER_RETRY = "Plex removal is complete; Real-Debrid deletion will retry"
LOCAL_DONE = "Local files removed with Package Receipt saved."


@pytest.mark.parametrize("files", [("anime/1.mkv",), ()])
@pytest.mark.parametrize(
    "outcome,status,written,said,label",
    [
        ("retained", "complete", EARLIER_DONE, "1 source item kept at Real-Debrid.", "Copy kept"),
        ("deleted", "complete", EARLIER_DONE, "1 Real-Debrid item deleted.", "Media removed"),
        ("failed", "provider_failed", EARLIER_RETRY, "1 Real-Debrid item still to delete.", None),
    ],
)
def test_an_older_receipt_without_plex_names_local_files_only_when_some_were_deleted(
    db, files, outcome, status, written, said, label
):
    owner, monitor = _stored_removal(
        db,
        written=written,
        status=status,
        files=files,
        copies=[("realdebrid", "rd-solo-leveling", outcome)],
    )
    if files:
        said, label = f"{LOCAL_DONE} {said}", label and "Media removed"

    preview = title_removal_preview(db, user_id=owner, monitor_id=monitor)
    assert preview["progress"]["detail"] == said
    assert ("Removed from local storage." in _render_removal(preview)) is bool(files)
    title = title_detail(db, user_id=owner, monitor_id=monitor)
    assert title["last_result"] == title["removal"]["detail"] == said
    assert label is None or title["status_label"] == title["removal"]["status_label"] == label


@pytest.mark.parametrize("written", [EARLIER_DONE, "1 source item kept at Real-Debrid."])
def test_a_later_removal_does_not_repeat_the_local_files_of_an_earlier_one(db, written):
    owner, monitor = _stored_removal(
        db,
        written=written,
        files=("anime/1.mkv",),
        files_deleted_at="2026-06-01T08:05:00Z",
        copies=[("realdebrid", "rd-solo-leveling", "retained")],
    )

    title = title_detail(db, user_id=owner, monitor_id=monitor)

    assert title["status_label"] == "Copy kept"
    assert title["last_result"] == "1 source item kept at Real-Debrid."


@pytest.mark.parametrize("written", [EARLIER_DONE, LOCAL_DONE])
def test_a_deleted_local_file_is_not_also_counted_as_kept(db, written):
    owner, monitor = _stored_removal(
        db,
        written=written,
        files=("anime/1.mkv", "anime/2.mkv"),
        copies=[
            ("local_import", "anime/1.mkv", "retained"),
            ("local_import", "anime/2.mkv", "retained"),
            ("local_import", "somewhere-else/3.mkv", "retained"),
        ],
    )

    preview = title_removal_preview(db, user_id=owner, monitor_id=monitor)

    assert preview["progress"]["detail"] == f"{LOCAL_DONE} 1 source item kept."
    assert "<p>1 source item kept." in _render_removal(preview)


@pytest.mark.parametrize("plex", [True, False])
@pytest.mark.parametrize(
    "outcome,status",
    [("deleted", "complete"), ("failed", "provider_failed"), ("pending", "plex_removed")],
)
@pytest.mark.parametrize("kind", ["realdebrid", "qbittorrent"])
def test_a_receipt_names_real_debrid_only_for_copies_from_there(db, kind, outcome, status, plex):
    owner, monitor = _stored_removal(
        db, written="", status=status, copies=[(kind, "x", outcome), (kind, "y", "retained")]
    )
    if plex:
        db.execute("UPDATE media_title_removals SET curator_run_id='run-1'")

    html = _render_removal(title_removal_preview(db, user_id=owner, monitor_id=monitor))

    receipt = html.split("removal-status", 1)[1].split("</details>", 1)[0]
    assert ("Real-Debrid" in receipt) is (kind == "realdebrid")
    assert ("Plex" in receipt) is plex
    if outcome == "deleted":
        name = "Real-Debrid" if kind == "realdebrid" else "qBittorrent"
        assert f"1 {name} item removed." in receipt


@pytest.mark.parametrize("kind", ["realdebrid", "qbittorrent"])
@pytest.mark.parametrize("source", ["plex", "realdebrid"])
def test_the_review_names_real_debrid_only_for_copies_from_there(db, monkeypatch, kind, source):
    owner, monitor, _ = _seed_title(db)
    db.execute("UPDATE media_providers SET kind=?", (kind,))
    _watch_from(monkeypatch, source)
    monkeypatch.setattr(playback, "plex_linked", lambda *_: source == "plex")

    preview = title_removal_preview(db, user_id=owner, monitor_id=monitor)
    html = _render_removal(preview)

    name = "Real-Debrid" if kind == "realdebrid" else "qBittorrent"
    assert preview["source"] == name and preview["eligible_provider_count"] == 1
    assert ("Real-Debrid" in html) is (kind == "realdebrid")
    assert ("1 copy at Real-Debrid" in html) is (kind == "realdebrid")
    assert ("1 download in qBittorrent" in html) is (kind == "qbittorrent")


@pytest.mark.parametrize("owned", [True, False], ids=["added by Omakase", "adopted"])
def test_the_review_of_a_local_title_names_every_copy_that_is_deleted(
    db, monkeypatch, tmp_path, owned
):
    owner, monitor, _ = _seed_title(db, provenance="omakase_created" if owned else "adopted")
    _watch_from(monkeypatch, "local")
    _one_local_file(monkeypatch, tmp_path)

    preview = title_removal_preview(db, user_id=owner, monitor_id=monitor)
    html = _render_removal(preview, completion_review={"is_completed": True})

    assert "1 file on this server" in html
    assert ("1 copy at Real-Debrid" in html) is owned
    assert ("1 other copy stays, because Omakase did not add it" in html) is not owned
    assert "the receipt lets you download it again" in html
    assert ("Real-Debrid" in html) is owned


def _one_local_file(monkeypatch, tmp_path):
    """Put one made-up episode into a temporary local library."""
    from omakase.plus import local_library

    episode = tmp_path / "library" / "anime" / "Solo Leveling" / "Solo Leveling - 01.mkv"
    episode.parent.mkdir(parents=True)
    episode.write_bytes(b"made up")
    monkeypatch.setenv("OMAKASE_LIBRARY_ROOT", str(tmp_path / "library"))
    local_library.invalidate_cache()
    return episode


def _watch_from(monkeypatch, source: str):
    """Play from one source, without a linked Plex."""
    selection = playback.Selection(playback.PROVIDERS[source], saved=source, source="setting")
    monkeypatch.setattr(playback, "select", lambda *_: selection)
    monkeypatch.setattr(playback, "plex_linked", lambda *_: False)


def _receipt_pages(db, monkeypatch, owner, monitor):
    """Show a receipt as it looks with each source: a later choice must not rewrite it."""
    for source in ("realdebrid", "local"):
        _watch_from(monkeypatch, source)
        yield _render_removal(title_removal_preview(db, user_id=owner, monitor_id=monitor))


@pytest.mark.parametrize(
    "copy,status,said,heading",
    [
        (None, "complete", "", "Completed"),
        ("retained", "complete", " 1 source item kept in qBittorrent.", "Completed"),
        (
            "failed",
            "provider_failed",
            " 1 qBittorrent item still to delete.",
            "Partially completed",
        ),
    ],
)
def test_a_local_removal_keeps_its_own_receipt(db, monkeypatch, copy, status, said, heading):
    owner, monitor = _stored_removal(
        db,
        written="Local files removed with Package Receipt saved",
        status="plex_removed",
        files=("anime/1.mkv",),
        copies=[("qbittorrent", "x", copy)] if copy else [],
    )

    _finish(db)

    receipt = db.execute("SELECT status, detail FROM media_title_removals").fetchone()
    assert tuple(receipt) == (status, "Local files removed with Package Receipt saved." + said)
    if status == "complete":
        title = title_detail(db, user_id=owner, monitor_id=monitor)
        assert title["status_label"] == "Media removed"
    for html in _receipt_pages(db, monkeypatch, owner, monitor):
        assert f"<h2>{heading}</h2><p>Removed from local storage." in html
        assert "local storage item" not in html


def _press_remove(db, monkeypatch, owner, monitor, **answers) -> str:
    """Press the button on the removal page and return the message on the page that follows."""
    from types import SimpleNamespace
    from urllib.parse import unquote

    from omakase.plus import routes

    async def not_now(*_):
        return None

    monkeypatch.setattr(routes, "_require_csrf", lambda *_: None)
    monkeypatch.setattr(routes, "_sync_manual_watch", not_now)
    form = {
        "confirmation": "Solo Leveling",
        "quick_delete": "",
        "completion_prompt": "",
        "decision": "delete",
        "score_ten": "",
        "comment": None,
        "csrf_token": "",
    }
    user = SimpleNamespace(id=owner)
    answer = asyncio.run(
        routes.remove_title_media(None, monitor, **form | answers, user=user, db=db)
    )
    return unquote(answer.headers["location"].split("message=", 1)[1])


@pytest.mark.parametrize("source,files", [("realdebrid", 0), ("local", 0), ("local", 1)])
@pytest.mark.parametrize(
    "reachable,said",
    [(True, "1 Real-Debrid item deleted."), (False, "1 Real-Debrid item still to delete.")],
)
def test_the_message_after_a_removal_repeats_what_was_recorded(
    db, monkeypatch, tmp_path, source, files, reachable, said
):

    class Account:
        async def get_item(self, external_id):
            return object()

        async def delete_item(self, external_id):
            return reachable

    owner, monitor, _ = _seed_title(db)
    _watch_from(monkeypatch, source)
    if files:
        _one_local_file(monkeypatch, tmp_path)
        said = f"{LOCAL_DONE} {said}"
    monkeypatch.setattr(connections, "removal_provider", lambda *_: Account())

    message = _press_remove(db, monkeypatch, owner, monitor)

    assert message == said + " Watch history, ratings, and AniList were not changed."
    for html in _receipt_pages(db, monkeypatch, owner, monitor):
        assert f"{int(reachable)} Real-Debrid item" in html
        assert ("local storage" in html) is bool(files)


@pytest.mark.parametrize("plex", [True, False])
@pytest.mark.parametrize(
    "answers,said",
    [
        ({"score_ten": "9"}, "Your rating was saved."),
        ({"score_ten": "9", "comment": "Again some day"}, "Your rating was saved."),
        ({"comment": "Again some day"}, "Your comment was saved."),
        ({"comment": ""}, "Watch history, ratings, and AniList were not changed."),
    ],
)
def test_the_message_after_rating_and_removing_in_one_step(db, monkeypatch, plex, answers, said):
    from omakase.plus import routes

    async def nothing_yet(*_, **__):
        return 0

    owner, monitor, _ = _seed_title(db)
    db.execute(
        """INSERT INTO watch_entries (user_id, monitor_id, anilist_id, season_number,
               status, progress_episodes, episode_total, completed_at, last_source)
           VALUES (?, ?, 151807, 1, 'completed', 12, 12, '2026-07-28T08:04:00Z', 'manual')""",
        (owner, monitor),
    )
    db.commit()
    _watch_from(monkeypatch, "plex" if plex else "realdebrid")
    monkeypatch.setattr(playback, "plex_linked", lambda *_: plex)
    monkeypatch.setattr(routes, "process_provider_removals", nothing_yet)

    message = _press_remove(
        db, monkeypatch, owner, monitor, confirmation="", completion_prompt="1", **answers
    )

    assert message.startswith("Removal started. ") and message.endswith(f" {said}")
    assert ("Plex will unpublish this title first" in message) is plex
    assert message.count("AniList") == said.count("AniList")


@pytest.mark.parametrize("source", ["plex", "realdebrid"])
@pytest.mark.parametrize(
    "status,said",
    [
        ("awaiting_plex", "Removal started. Plex will unpublish this title first; "),
        ("plex_removed", "Removal started. Watch history, "),
    ],
)
def test_the_message_for_a_removal_that_is_still_open_is_a_sentence_of_its_own(
    db, monkeypatch, source, status, said
):
    from omakase.plus import routes

    async def nothing_yet(*_, **__):
        return 0

    owner, monitor = _stored_removal(db, written="Written for the technical details", status=status)
    _watch_from(monkeypatch, source)
    monkeypatch.setattr(playback, "plex_linked", lambda *_: source == "plex")
    monkeypatch.setattr(routes, "process_provider_removals", nothing_yet)

    message = _press_remove(db, monkeypatch, owner, monitor)

    assert message.startswith(said) and "technical details" not in message


def test_a_local_file_that_cannot_be_deleted_is_recorded_and_tried_again(db, monkeypatch, tmp_path):
    def in_use(path):
        raise PermissionError(13, "Permission denied", str(path))

    owner, monitor, _ = _seed_title(db)
    _watch_from(monkeypatch, "local")
    episode = _one_local_file(monkeypatch, tmp_path)

    def remove():
        return request_title_removal(
            db,
            user_id=owner,
            monitor_id=monitor,
            confirmation="Solo Leveling",
            requested_at="2026-07-28T08:05:00Z",
        )

    with monkeypatch.context() as locked:
        locked.setattr(Path, "unlink", in_use)
        with pytest.raises(TitleRemovalError, match="Permission denied"):
            remove()

    assert episode.exists()
    stored = db.execute("SELECT status, detail FROM media_title_removals").fetchone()
    assert stored["status"] == "provider_failed"
    assert "1 local file still to delete." in stored["detail"]
    assert "Local files removed" not in stored["detail"]
    assert db.execute("SELECT status FROM package_receipts").fetchone()[0] == "active"
    assert db.execute("SELECT active FROM media_monitors").fetchone()[0] == 0

    assert remove()["idempotent"]

    assert not episode.exists()
    assert db.execute("SELECT status FROM package_receipts").fetchone()[0] == "deleted"


def test_a_crash_while_deleting_never_leaves_a_deleted_file_recorded_as_present(
    db, monkeypatch, tmp_path
):
    """The removal is on disk before the first file goes, and the next pass finishes it."""
    from omakase.plus import local_library

    owner, monitor, _ = _seed_title(db)
    _watch_from(monkeypatch, "local")
    episode = _one_local_file(monkeypatch, tmp_path)
    delete = local_library.delete_local_title_files

    def delete_then_die(paths):
        delete(paths)
        raise KeyboardInterrupt

    with monkeypatch.context() as crash:
        crash.setattr(local_library, "delete_local_title_files", delete_then_die)
        with pytest.raises(KeyboardInterrupt):
            request_title_removal(
                db,
                user_id=owner,
                monitor_id=monitor,
                confirmation="Solo Leveling",
                requested_at="2026-07-28T08:05:00Z",
            )
    db.rollback()  # what a restart does to anything not committed

    assert not episode.exists()
    assert db.execute("SELECT count(*) FROM media_title_removals").fetchone()[0] == 1
    assert db.execute("SELECT outcome FROM server_file_removals").fetchone()[0] == "pending"
    assert db.execute("SELECT status FROM package_receipts").fetchone()[0] == "active"

    account = _RealDebrid()
    asyncio.run(
        process_provider_removals(
            db, provider_factory=lambda *_: account, completed_at="2026-07-28T08:07:00Z"
        )
    )

    assert db.execute("SELECT outcome FROM server_file_removals").fetchone()[0] == "deleted"
    assert db.execute("SELECT status FROM package_receipts").fetchone()[0] == "deleted"
    assert db.execute("SELECT status FROM media_title_removals").fetchone()[0] == "complete"


def test_an_automatic_cleanup_keeps_a_local_file_it_could_not_delete_and_tries_again(
    db, monkeypatch, tmp_path
):
    def in_use(path):
        raise PermissionError(13, "Permission denied", str(path))

    _watch_from(monkeypatch, "local")
    episode = _one_local_file(monkeypatch, tmp_path)
    owner, monitor, account = _automatic_cleanup(db, monkeypatch, plex=False, server=True)
    assert episode.exists()  # recorded first; nothing is deleted inside the watch event

    with monkeypatch.context() as locked:
        locked.setattr(Path, "unlink", in_use)
        _finish(db)
    assert episode.exists()
    stored = db.execute("SELECT status, detail FROM media_title_removals").fetchone()
    assert stored["status"] == "provider_failed"
    assert "1 local file still to delete." in stored["detail"]

    _finish(db)

    assert not episode.exists()
    stored = db.execute("SELECT status, detail FROM media_title_removals").fetchone()
    assert tuple(stored) == ("complete", f"{LOCAL_DONE} 1 Real-Debrid item deleted.")


@pytest.mark.parametrize("way", ["try again", "remove by hand"])
def test_a_blocked_automatic_cleanup_can_be_made_up_for(db, monkeypatch, tmp_path, way):
    from types import SimpleNamespace
    from urllib.parse import unquote

    from markupsafe import escape

    from omakase.plus import completion_cleanup, routes

    failure = "Failed deleting 1.mkv: in use"

    def refused(*_, **__):
        raise TitleRemovalError(failure)

    stuck = escape(failure)
    _watch_from(monkeypatch, "local")
    _one_local_file(monkeypatch, tmp_path)
    with monkeypatch.context() as locked:
        locked.setattr(completion_cleanup, "request_title_removal", refused)
        owner, monitor, account = _automatic_cleanup(
            db, monkeypatch, plex=False, server=True, expected="blocked"
        )
    said = routes._completion_message(SimpleNamespace(cleanup={"status": "blocked"}))
    assert "Automatic cleanup needs attention" in said and "Plex" not in said

    def page(direct_playback=True, **context):
        title = title_detail(db, user_id=owner, monitor_id=monitor)
        html = _render("title.html", title=title, direct_playback=direct_playback, **context)
        return html if "needs attention" in html else ""

    def press_try_again():
        monkeypatch.setattr(routes, "_require_csrf", lambda *_: None)
        user = SimpleNamespace(id=owner)
        answer = asyncio.run(
            routes.retry_completed_plex_cleanup(None, monitor, csrf_token="", user=user, db=db)
        )
        return unquote(answer.headers["location"].split("message=", 1)[1]).split("&")[0]

    assert f"<strong>Automatic cleanup needs attention.</strong> {stuck}" in page()
    assert "Try again</button>" in page() and "from Plex" not in page()
    assert f"<strong>Removal from Plex needs attention.</strong> {stuck}" in page(
        direct_playback=False
    )
    assert "Try the removal again</button>" in page(direct_playback=False)
    unknown = page(direct_playback=False, playback_unreadable=True)  # so Plex is a guess
    assert f"<strong>Automatic cleanup needs attention.</strong> {stuck}" in unknown
    assert "Try again</button>" in unknown and "from Plex" not in unknown

    if way == "try again":
        choices = (
            completion_cleanup.set_realdebrid_cleanup_preference,
            partial(completion_cleanup.set_server_cleanup_preference, now=0.0),
        )
        for choose in choices:
            choose(db, user_id=owner, enabled=False)
        assert press_try_again().startswith("Nothing was removed.")
        assert page() and account.deleted == []
        for choose in choices:
            choose(db, user_id=owner, enabled=True)
        assert press_try_again() == "Removal started."
        _finish(db)
    else:
        monkeypatch.setattr(connections, "removal_provider", lambda *_: account)
        _press_remove(db, monkeypatch, owner, monitor)
    assert page() == page(direct_playback=False) == ""
    receipt = db.execute("SELECT status, detail FROM media_title_removals").fetchone()
    assert tuple(receipt) == ("complete", f"{LOCAL_DONE} 1 Real-Debrid item deleted.")
    assert account.deleted == ["rd-solo-leveling"]


@pytest.mark.parametrize("reason", ["shared Plex title", "Shared media must stay available"])
def test_a_blocked_cleanup_that_is_no_problem_without_plex_is_not_shown_there(
    db, monkeypatch, reason
):
    owner, monitor, _ = _seed_title(db)
    db.execute(
        "INSERT INTO completion_plex_cleanup_blocks(monitor_id,user_id,requested_at,detail) "
        "VALUES(?,?,'2026-07-28T08:05:00Z',?)",
        (monitor, owner, reason),
    )
    title = title_detail(db, user_id=owner, monitor_id=monitor)

    assert reason in _render("title.html", title=title, direct_playback=False)
    assert reason not in _render("title.html", title=title, direct_playback=True)


def test_local_only_title_removal_renders_single_clean_action_without_duplicate_form(db):
    owner, monitor, _ = _seed_title(db)
    preview = title_removal_preview(db, user_id=owner, monitor_id=monitor)
    preview["cloud_only"] = True
    preview["local_only"] = True
    preview["local_file_count"] = 26
    preview["local_list_removed"] = False

    html = _render_removal(preview)
    assert "Quick delete copy" not in html
    assert 'name="quick_delete" value="1"' in html
    assert 'name="confirmation"' not in html
    assert ">Delete media copy</button>" in html
    assert html.index("Delete media copy") < html.index("Remove from Omakase list")


def test_a_title_page_offers_delete_once_and_home_covers_do_not():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "src" / "omakase" / "plus" / "templates"
    title_src = (root / "title.html").read_text(encoding="utf-8")
    assert title_src.count("menu-item--danger") == 1  # one place in the title's own menu
    assert "poster-delete" not in (root / "_home_parts.html").read_text(encoding="utf-8")


def test_a_title_kept_while_the_automatic_cleanup_asks_keeps_its_copy(db, monkeypatch):
    from omakase.plus.server_files import keep_anime

    _, monitor, account = _automatic_cleanup(db, monkeypatch, plex=False)
    ask = account.get_torrent

    async def owner_keeps_it_meanwhile(torrent_id, **options):
        item = await ask(torrent_id, **options)
        keep_anime(db, monitor)
        return item

    account.get_torrent = owner_keeps_it_meanwhile
    asyncio.run(
        process_provider_removals(
            db, provider_factory=lambda *_: None, completed_at="2026-07-28T08:07:00Z"
        )
    )

    assert account.deleted == []
    outcomes = db.execute("SELECT outcome FROM media_title_removal_assets").fetchall()
    assert [row[0] for row in outcomes] == ["retained"]
