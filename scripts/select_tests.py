"""Fast, deterministic change classifier and pytest target selector."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

_NATIVE_SUFFIXES = (
    ".swift",
    ".m",
    ".mm",
    ".h",
    ".pbxproj",
    ".plist",
    ".entitlements",
    ".storyboard",
    ".xib",
    ".xcscheme",
    ".xcworkspacedata",
    ".xcprivacy",
    ".strings",
    ".xcstrings",
)
_DOC_ASSET_SUFFIXES = (
    ".md",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".svg",
    ".ico",
    ".pdf",
)
_ROOT_IGNORED = frozenset(
    {
        ".gitignore",
        ".gitattributes",
        "LICENSE",
        "THIRD-PARTY-NOTICES.md",
        "CHANGELOG.md",
    }
)
_VERSION_FILES = frozenset({"pyproject.toml", "uv.lock", "src/omakase/__init__.py"})
_FULL_TRIGGER_FILES = frozenset(
    {
        ".github/workflows/ci.yml",
        "Dockerfile",
        "scripts/select_tests.py",
        "tests/conftest.py",
        "tests/plus/conftest.py",
        "src/omakase/plus/auth.py",
        "src/omakase/plus/crypto.py",
        "src/omakase/plus/db.py",
        "src/omakase/plus/media_store.py",
        "src/omakase/plus/media_sync.py",
        "src/omakase/plus/routes.py",
        "src/omakase/plus/secrets.py",
    }
)
_WEB_UI_MODULES = frozenset(
    {
        "src/omakase/plus/discover_hub.py",
        "src/omakase/plus/home_projection.py",
        "src/omakase/plus/product_views.py",
        "src/omakase/plus/request_status.py",
        "src/omakase/plus/routes.py",
        "src/omakase/plus/transfer_activity.py",
    }
)
# The demo server and its generated pictures are what the browser checks run against.
_BROWSER_QA_FILES = frozenset(
    {
        ".github/workflows/ci.yml",
        "scripts/qa-environment.cjs",
        "scripts/qa-showcase.cjs",
        "scripts/showcase_art.py",
        "scripts/showcase_preview.py",
    }
)
_MCP_FILES = frozenset(
    {
        "requirements-agents.txt",
        "src/omakase/plus/agent_tools.py",
        "tests/plus/test_agent_tools.py",
    }
)
_STATIC_WEB_TESTS: dict[str, tuple[str, ...]] = {
    "requests": (
        "tests/plus/test_requests_delete_and_diagnostics.py",
        "tests/plus/test_local_ui_and_transfers.py",
    ),
    "receipts": (
        "tests/plus/test_requests_delete_and_diagnostics.py",
        "tests/plus/test_local_ui_and_transfers.py",
    ),
    "request_detail": (
        "tests/plus/test_requests_delete_and_diagnostics.py",
        "tests/plus/test_local_ui_and_transfers.py",
    ),
    "request-timeline": (
        "tests/plus/test_requests_delete_and_diagnostics.py",
        "tests/plus/test_local_ui_and_transfers.py",
    ),
    "title": ("tests/plus/test_v0_10_8_ui_rework.py",),
    "series-detail": ("tests/plus/test_v0_10_8_ui_rework.py",),
    "home": ("tests/plus/test_v0_10_8_ui_rework.py",),
}
_VERSION_LINE_RE = re.compile(r'^[+-](?:__version__|version)\s*=\s*"[^"]+"\s*$')


def _git_lines(args: Sequence[str], *, repo_root: Path) -> list[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return [line.strip().replace("\\", "/") for line in proc.stdout.splitlines() if line.strip()]


def changed_files_for_range(base: str, head: str, *, repo_root: Path = REPO_ROOT) -> list[str]:
    merge_base_proc = subprocess.run(
        ["git", "merge-base", base, head],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    anchor = merge_base_proc.stdout.strip() if merge_base_proc.returncode == 0 else base
    if not anchor:
        anchor = base
    return _git_lines(["diff", "--name-only", f"{anchor}..{head}"], repo_root=repo_root)


def is_version_only_diff(path: str, base: str, head: str, *, repo_root: Path = REPO_ROOT) -> bool:
    if path not in _VERSION_FILES:
        return False
    proc = subprocess.run(
        ["git", "diff", "-U0", f"{base}..{head}", "--", path],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        return False
    content_changes: list[str] = []
    for raw in proc.stdout.splitlines():
        if raw.startswith(("---", "+++", "@@")):
            continue
        if raw.startswith(("+", "-")):
            content_changes.append(raw)
    if not content_changes:
        return False
    if path == "uv.lock" and len(content_changes) > 2:
        return False
    return all(_VERSION_LINE_RE.match(line) for line in content_changes)


def _is_native_only_file(path: str) -> bool:
    if path.startswith(("ios-source/", "tv-source/", "android-source/")):
        return True
    if path == ".github/workflows/android.yml":
        return True
    if path in {"scripts/build-tvos.sh", "scripts/capture-apple-simulators.sh"}:
        return True
    if path in {
        "scripts/deploy-testflight-ios.sh",
        "scripts/deploy-testflight-tvos.sh",
        "scripts/qualify-ios.sh",
        "scripts/qualify-tvos.ps1",
    }:
        return True
    if path.startswith(".github/workflows/") and (
        path.endswith(("ios-simulator.yml", "ios-testflight.yml", "tvos.yml", "tvos-focus.yml"))
        or "apple-" in path
        or "tvos-" in path
    ):
        return True
    if path.endswith(_NATIVE_SUFFIXES):
        return True
    return "/Assets.xcassets/" in path


def _is_doc_or_asset(path: str) -> bool:
    if path in _ROOT_IGNORED or path.startswith("docs/"):
        return True
    if path in {"AGENTS.md", "CLAUDE.md", "README.md", "CONTRIBUTING.md", "DESIGN.md"}:
        return True
    return path.endswith(_DOC_ASSET_SUFFIXES)


def _discover_tests_for_file(
    rel_path: str, *, all_tests: list[Path], repo_root: Path
) -> tuple[set[str], bool]:
    matched: set[str] = set()
    p = Path(rel_path)
    if rel_path.startswith("tests/") and rel_path.endswith(".py"):
        if (repo_root / rel_path).exists():
            matched.add(rel_path)
        return matched, False

    if rel_path.startswith(("src/omakase/plus/templates/", "src/omakase/plus/static/")):
        stem = p.stem.split(".")[0]
        for target in _STATIC_WEB_TESTS.get(stem, ()):
            if (repo_root / target).exists():
                matched.add(target)
        for test_file in all_tests:
            rel_test = test_file.relative_to(repo_root).as_posix()
            text = test_file.read_text(encoding="utf-8", errors="ignore")
            if p.name in text:
                matched.add(rel_test)
        if not matched:
            return matched, True
        return matched, False

    if rel_path.endswith(".py"):
        stem = p.stem
        if stem == "__init__":
            return matched, True
        for test_file in all_tests:
            rel_test = test_file.relative_to(repo_root).as_posix()
            if test_file.stem == f"test_{stem}" or f"_{stem}" in test_file.stem:
                matched.add(rel_test)
                continue
            text = test_file.read_text(encoding="utf-8", errors="ignore")
            if re.search(rf"\b{re.escape(stem)}\b", text):
                matched.add(rel_test)
        if (
            rel_path.startswith("src/omakase/")
            and (repo_root / "tests/plus/test_genericity.py").exists()
        ):
            matched.add("tests/plus/test_genericity.py")
        # Almost any server module can change what the apps receive.
        contract = "tests/plus/test_native_app_contract.py"
        if rel_path.startswith("src/omakase/plus/") and (repo_root / contract).exists():
            matched.add(contract)
        if rel_path.startswith("scripts/") or rel_path.startswith("ops/"):
            for infra in sorted((repo_root / "tests/infra").glob("test_*.py")):
                matched.add(infra.relative_to(repo_root).as_posix())
        return matched, False

    return matched, True


def classify_changes(
    files: Sequence[str],
    *,
    base: str | None = None,
    head: str = "HEAD",
    force_full: bool = False,
    repo_root: Path = REPO_ROOT,
) -> dict[str, object]:
    normalized = [f.strip().replace("\\", "/") for f in files if f.strip()]
    all_tests = sorted((repo_root / "tests").rglob("test_*.py"))

    run_python = False
    run_web_ui = False
    run_node_unit = False
    run_mcp = False
    run_docker = False
    escalate_full = force_full
    python_source_count = 0
    selected_tests: set[str] = set()

    for path in normalized:
        if _is_doc_or_asset(path) or _is_native_only_file(path):
            continue

        version_only = (
            bool(base)
            and path in _VERSION_FILES
            and is_version_only_diff(path, base, head, repo_root=repo_root)
        )
        if version_only:
            run_python = True
            if (repo_root / "tests/infra/test_release_tooling.py").exists():
                selected_tests.add("tests/infra/test_release_tooling.py")
            continue

        if path in _MCP_FILES:
            run_mcp = True
        if (
            path == "Dockerfile"
            or path == ".dockerignore"
            or path == "compose-plus.yaml"
            or path == ".github/workflows/ci.yml"
            or path.startswith("requirements")
            or path in {"pyproject.toml", "uv.lock"}
        ):
            run_docker = True

        if (
            path.startswith("src/omakase/plus/static/")
            or path.startswith("tests/browser/")
            or path
            in {
                "scripts/qa-environment.cjs",
                "scripts/qa-environment.test.cjs",
                "package.json",
                ".github/workflows/ci.yml",
            }
        ):
            run_node_unit = True

        if (
            path in _WEB_UI_MODULES
            or path.startswith("src/omakase/plus/templates/")
            or path.startswith("src/omakase/plus/static/")
            or (path.startswith("scripts/check_") and path.endswith(".cjs"))
            or path in _BROWSER_QA_FILES
            or path.startswith("scripts/showcase_data")
        ):
            run_web_ui = True

        if path.startswith("tests/browser/") or path.endswith(".cjs"):
            continue

        run_python = True
        if path in _FULL_TRIGGER_FILES or path.startswith("src/omakase/plus/migrations/"):
            escalate_full = True
            continue
        if path.startswith("requirements") or path in {"pyproject.toml", "uv.lock"}:
            escalate_full = True
            continue

        if path.startswith(("src/", "scripts/", "ops/")) and path.endswith(".py"):
            python_source_count += 1

        matched, need_full = _discover_tests_for_file(
            path, all_tests=all_tests, repo_root=repo_root
        )
        selected_tests.update(matched)
        if need_full:
            escalate_full = True

    if force_full:
        run_python = True
        run_web_ui = True
        run_node_unit = True
        run_mcp = True
        run_docker = True
        test_mode = "full"
    elif not run_python:
        test_mode = "skip"
    elif escalate_full or python_source_count > 6 or not selected_tests or len(selected_tests) > 25:
        test_mode = "full"
    else:
        test_mode = "targeted"

    ordered_targets = sorted(selected_tests) if test_mode == "targeted" else []
    return {
        "run_python": run_python,
        "run_web_ui": run_web_ui,
        "run_node_unit": run_node_unit,
        "run_mcp": run_mcp,
        "run_docker": run_docker,
        "test_mode": test_mode,
        "pytest_targets": " ".join(ordered_targets),
        "pytest_target_list": ordered_targets,
        "changed_count": len(normalized),
    }


def _write_github_outputs(path: Path, result: dict[str, object]) -> None:
    lines = [
        f"run_python={'true' if result['run_python'] else 'false'}",
        f"run_web_ui={'true' if result['run_web_ui'] else 'false'}",
        f"run_node_unit={'true' if result['run_node_unit'] else 'false'}",
        f"run_mcp={'true' if result['run_mcp'] else 'false'}",
        f"run_docker={'true' if result['run_docker'] else 'false'}",
        f"test_mode={result['test_mode']}",
        f"pytest_targets={result['pytest_targets']}",
        f"changed_count={result['changed_count']}",
    ]
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Select pytest targets from changed repository files."
    )
    parser.add_argument("--base", default=None, help="Base git ref for diffing")
    parser.add_argument("--head", default="HEAD", help="Head git ref for diffing")
    parser.add_argument(
        "--files", nargs="*", default=None, help="Explicit list of changed repo-relative paths"
    )
    parser.add_argument("--force-full", action="store_true", help="Force full suite mode")
    parser.add_argument("--json", action="store_true", help="Print full JSON result to stdout")
    parser.add_argument(
        "--github-output", type=Path, default=None, help="Write key=value lines for GitHub Actions"
    )
    args = parser.parse_args(argv)

    if args.files is not None:
        files = list(args.files)
    elif args.base:
        files = changed_files_for_range(args.base, args.head, repo_root=REPO_ROOT)
    else:
        files = _git_lines(["diff", "--name-only", "HEAD"], repo_root=REPO_ROOT)

    result = classify_changes(
        files,
        base=args.base,
        head=args.head,
        force_full=args.force_full,
        repo_root=REPO_ROOT,
    )
    if args.github_output is not None:
        _write_github_outputs(args.github_output, result)
    if args.json or args.github_output is None:
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
