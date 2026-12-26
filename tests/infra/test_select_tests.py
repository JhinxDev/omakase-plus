"""Tests for scripts/select_tests.py change classification and pytest targeting."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "select_tests.py"
_SPEC = importlib.util.spec_from_file_location("select_tests", _SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
select_tests = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(select_tests)


def test_docs_and_native_changes_skip_python_and_web_ci():
    docs = select_tests.classify_changes(["README.md", "docs/QUALITY.md", "CHANGELOG.md"])
    assert docs["run_python"] is False
    assert docs["run_web_ui"] is False
    assert docs["run_docker"] is False
    assert docs["test_mode"] == "skip"

    native = select_tests.classify_changes(
        [
            "tv-source/OmakasePlusTV/HomeScreen.swift",
            "ios-source/OmakasePlusPhone/PhoneHomeView.swift",
            "android-source/core/src/main/kotlin/dev/omakase/plus/android/core/Pairing.kt",
            "android-source/app/src/main/AndroidManifest.xml",
            ".github/workflows/android.yml",
        ]
    )
    assert native["run_python"] is False
    assert native["run_web_ui"] is False
    assert native["test_mode"] == "skip"


def test_small_backend_fix_runs_targeted_tests_without_docker():
    result = select_tests.classify_changes(
        [
            "src/omakase/plus/transfer_activity.py",
            "tests/plus/test_requests_delete_and_diagnostics.py",
        ]
    )
    assert result["run_python"] is True
    assert result["run_web_ui"] is True
    assert result["run_docker"] is False
    assert result["run_mcp"] is False
    assert result["test_mode"] == "targeted"
    targets = result["pytest_target_list"]
    assert "tests/plus/test_requests_delete_and_diagnostics.py" in targets
    assert "tests/plus/test_local_ui_and_transfers.py" in targets
    assert "tests/plus/test_genericity.py" in targets
    # A change to what the apps receive has to show up before the merge.
    assert "tests/plus/test_native_app_contract.py" in targets


def test_version_only_bump_does_not_escalate_to_full(monkeypatch):
    monkeypatch.setattr(
        select_tests,
        "is_version_only_diff",
        lambda path, base, head, repo_root=None: (
            path in {"pyproject.toml", "uv.lock", "src/omakase/__init__.py"}
        ),
    )
    result = select_tests.classify_changes(
        [
            "src/omakase/plus/transfer_activity.py",
            "pyproject.toml",
            "uv.lock",
            "src/omakase/__init__.py",
            "CHANGELOG.md",
        ],
        base="origin/main",
        head="HEAD",
    )
    assert result["run_python"] is True
    assert result["run_docker"] is False
    assert result["test_mode"] == "targeted"


def test_core_files_and_non_version_dependency_changes_escalate_to_full(monkeypatch):
    db_change = select_tests.classify_changes(["src/omakase/plus/db.py"])
    assert db_change["test_mode"] == "full"

    migration_change = select_tests.classify_changes(["src/omakase/plus/migrations/074-future.sql"])
    assert migration_change["test_mode"] == "full"

    monkeypatch.setattr(select_tests, "is_version_only_diff", lambda *_a, **_kw: False)
    dep_change = select_tests.classify_changes(["pyproject.toml"], base="origin/main", head="HEAD")
    assert dep_change["run_docker"] is True
    assert dep_change["test_mode"] == "full"


@pytest.mark.parametrize(
    ("path", "flag"),
    [
        ("src/omakase/plus/agent_tools.py", "run_mcp"),
        ("src/omakase/plus/static/requests.css", "run_node_unit"),
        ("src/omakase/plus/static/requests.css", "run_web_ui"),
        ("scripts/check_pages.cjs", "run_web_ui"),
        ("scripts/qa-showcase.cjs", "run_web_ui"),
        ("scripts/showcase_art.py", "run_web_ui"),
        ("scripts/showcase_data_titles.py", "run_web_ui"),
        ("scripts/showcase_preview.py", "run_web_ui"),
        ("Dockerfile", "run_docker"),
    ],
)
def test_feature_area_flags_activate_only_relevant_gates(path: str, flag: str):
    result = select_tests.classify_changes([path])
    assert result[flag] is True
