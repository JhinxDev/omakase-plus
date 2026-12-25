"""Unit tests for the friend-friendly installer script and GHCR workflow."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
INSTALL_SCRIPT = ROOT / "install.sh"
GHCR_WORKFLOW = ROOT / ".github" / "workflows" / "docker-publish.yml"


def _bash() -> str:
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash is unavailable on this host")
    # Prefer Git Bash / POSIX bash over WSL stubs that fail on Windows paths.
    if os.name == "nt" and bash.lower().endswith("\\system32\\bash.exe"):
        git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if not git_bash.exists():
            pytest.skip("WSL bash stub cannot translate temp paths without a distro")
        return str(git_bash)
    return bash


DOCKER = """#!/usr/bin/env bash
folder="$(dirname "$0")"
printf '%s\\n' "$*" >> "$folder/docker.log"
if [[ "$1" == inspect && -e "$folder/container" ]]; then
  case "$*" in
    *Labels*) cat "$folder/installed-from" ;;
    *Env*) cat "$folder/container" ;;
  esac
  exit 0
fi
exit 1
"""


@pytest.fixture(autouse=True)
def stubs(tmp_path, monkeypatch) -> Path:
    """A stand-in for docker, so that no test looks at a real container."""
    folder = tmp_path / "stubs"
    folder.mkdir()
    _stub(folder, "docker", DOCKER)
    monkeypatch.setenv("PATH", os.pathsep.join([str(folder), os.environ["PATH"]]))
    return folder


def _stub(folder: Path, name: str, script: str) -> None:
    (folder / name).write_text(script, encoding="utf-8", newline="\n")
    (folder / name).chmod(0o755)


def _old_container(stubs: Path, *, installed_from: str = "") -> None:
    """The container of an earlier installation, which still knows its key."""
    (stubs / "container").write_text(f"PATH=/bin\n{RESTORED}TZ=Etc/UTC\n", encoding="utf-8")
    (stubs / "installed-from").write_text(f"{installed_from}\n", encoding="utf-8")


def test_ghcr_workflow_is_valid_yaml():
    assert GHCR_WORKFLOW.is_file()
    workflow = yaml.safe_load(GHCR_WORKFLOW.read_text(encoding="utf-8"))
    assert workflow["name"] == "Publish container image (GHCR)"
    assert "packages" in workflow["permissions"]
    assert workflow["permissions"]["packages"] == "write"
    steps = workflow["jobs"]["publish"]["steps"]
    text = GHCR_WORKFLOW.read_text(encoding="utf-8")
    assert "ghcr.io/jhinxdev/omakase-plus" in text
    assert any("docker/build-push-action" in step.get("uses", "") for step in steps)


def test_install_script_syntax_and_lf_endings():
    raw = INSTALL_SCRIPT.read_bytes()
    assert b"\r\n" not in raw, "install.sh must keep LF line endings"
    # Keep install.sh free of private hostnames/RFC1918 literals so docs public boundary checks pass.
    text = raw.decode("utf-8")
    assert "192.168." not in text
    assert "anime.jhinx.dev" not in text

    res = subprocess.run([_bash(), "-n", str(INSTALL_SCRIPT)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_install_script_generates_compose_and_preserves_master_key(tmp_path):
    bash = _bash()
    target = tmp_path / "omakase-install"
    cmd = [
        bash,
        str(INSTALL_SCRIPT),
        "--non-interactive",
        "--no-start",
        "--dir",
        str(target),
        "--port",
        "8899",
        "--bind",
        "0.0.0.0",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr + res.stdout

    env_text = (target / ".env.local").read_text(encoding="utf-8")
    secrets_text = (target / ".env.local.secrets").read_text(encoding="utf-8")
    compose_text = (target / "compose.yaml").read_text(encoding="utf-8")

    assert "OMAKASE_PLUS_MASTER_KEY" not in env_text
    assert "OMAKASE_PORT=8899" in env_text
    assert "OMAKASE_BIND_ADDRESS=0.0.0.0" in env_text

    match = re.search(r"^OMAKASE_PLUS_MASTER_KEY=([0-9a-f]{64})$", secrets_text, re.MULTILINE)
    assert match is not None
    first_key = match.group(1)

    parsed = yaml.safe_load(compose_text)
    svc = parsed["services"]["omakase-plus"]
    assert svc["image"] == "${OMAKASE_IMAGE:-ghcr.io/jhinxdev/omakase-plus:latest}"
    assert svc["security_opt"] == ["no-new-privileges:true"]
    assert svc["cap_drop"] == ["ALL"]
    assert svc["environment"]["OMAKASE_PLUS_WEB_PLAYER_ENABLED"] == (
        "${OMAKASE_PLUS_WEB_PLAYER_ENABLED:-true}"
    )
    assert "com.centurylinklabs.watchtower.enable=true" in svc["labels"]
    assert "OMAKASE_PLUS_WEB_PLAYER_ENABLED=true" in env_text
    assert any(v["target"] == "/home/omakase/data" for v in svc["volumes"])
    assert "plex" not in parsed["services"]
    watchtower = parsed["services"]["watchtower"]
    assert watchtower["image"] == "nickfedor/watchtower:latest"
    assert watchtower["environment"]["WATCHTOWER_LABEL_ENABLE"] == "true"
    assert watchtower["environment"]["WATCHTOWER_CLEANUP"] == "true"

    # Second run against same directory must preserve the generated encryption key.
    res2 = subprocess.run(cmd, capture_output=True, text=True)
    assert res2.returncode == 0, res2.stderr + res2.stdout
    secrets_again = (target / ".env.local.secrets").read_text(encoding="utf-8")
    assert f"OMAKASE_PLUS_MASTER_KEY={first_key}" in secrets_again


def test_install_script_no_auto_update_and_root_exit_guards(tmp_path):
    bash = _bash()
    target = tmp_path / "omakase-no-update"
    res = subprocess.run(
        [
            bash,
            str(INSTALL_SCRIPT),
            "--non-interactive",
            "--no-start",
            "--no-auto-update",
            "--dir",
            str(target),
        ],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr + res.stdout
    parsed = yaml.safe_load((target / "compose.yaml").read_text(encoding="utf-8"))
    assert "watchtower" not in parsed["services"]
    assert "labels" not in parsed["services"]["omakase-plus"]

    script_text = INSTALL_SCRIPT.read_text(encoding="utf-8")
    assert 'if [[ "$HOST_UID" == "0" ]]; then' in script_text
    assert 'PUID="1000"' in script_text
    assert 'chown -R "${PUID}:${PGID}" "$INSTALL_DIR/data"' in script_text
    assert "exit 1" in script_text
    assert script_text.index("exit 1") < script_text.index("Omakase Plus is running!")


def test_install_script_optional_media_and_plex_flags(tmp_path):
    bash = _bash()
    target = tmp_path / "omakase-media"
    media = tmp_path / "my-media"
    media.mkdir()
    res = subprocess.run(
        [
            bash,
            str(INSTALL_SCRIPT),
            "--non-interactive",
            "--no-start",
            "--dir",
            str(target),
            "--media-path",
            str(media),
            "--with-plex",
        ],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr + res.stdout

    compose = yaml.safe_load((target / "compose.yaml").read_text(encoding="utf-8"))
    volumes = compose["services"]["omakase-plus"]["volumes"]
    targets = {v["target"]: v for v in volumes}
    assert "/media/import" in targets
    assert targets["/media/import"]["read_only"] is True
    assert "/media/library" in targets
    assert "plex" in compose["services"]


KEY = "test-key-" + "a" * 55
RESTORED = f"OMAKASE_PLUS_MASTER_KEY={KEY}\n"


def _install(target: Path, *options: str, env=None, cwd=None) -> subprocess.CompletedProcess:
    res = subprocess.run(
        [
            _bash(),
            str(INSTALL_SCRIPT),
            "--non-interactive",
            "--no-start",
            "--dir",
            str(target),
            *options,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=cwd,
    )
    assert KEY not in res.stdout + res.stderr
    assert not re.search(r"[0-9a-f]{64}", res.stdout + res.stderr)
    return res


def _installation(
    target: Path, *, secrets: bytes | None, folder: str = "data", data_path: str = "./data"
) -> Path:
    """An install folder whose app has already saved something."""
    data = target / folder
    data.mkdir(parents=True)
    (data / "omakase-plus.db").write_bytes(b"SQLite format 3\0 saved settings")
    (target / ".env.local").write_text(
        f"OMAKASE_PORT=8766\nOMAKASE_DATA_PATH={data_path}\n", encoding="utf-8"
    )
    if secrets is not None:
        (target / ".env.local.secrets").write_bytes(secrets)
    return target


def _files(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes() if path.is_file() else b"folder"
        for path in folder.rglob("*")
    }


@pytest.mark.parametrize(
    "secrets",
    [
        pytest.param(None, id="file missing"),
        pytest.param(b"ANILIST_CLIENT_ID=test-id\n", id="no key line"),
        pytest.param(b'OMAKASE_PLUS_MASTER_KEY=""\nANILIST_CLIENT_ID=test-id\n', id="empty key"),
        pytest.param(f"#{RESTORED}".encode(), id="key commented out"),
        pytest.param(f"{RESTORED}OMAKASE_PLUS_MASTER_KEY=\n".encode(), id="last line is empty"),
    ],
)
def test_missing_key_next_to_a_database_stops_before_any_change(tmp_path, secrets):
    target = _installation(tmp_path / "omakase", secrets=secrets)
    before = _files(target)

    res = _install(target, "--port", "9000")

    assert res.returncode != 0
    assert _files(target) == before
    assert "Nothing was changed" in res.stderr
    assert "omakase-plus.db" in res.stderr
    problem = "is missing" if secrets is None else "has no OMAKASE_PLUS_MASTER_KEY"
    assert f".env.local.secrets ({problem})" in res.stderr
    assert "docker inspect omakase-plus" in res.stderr
    assert "--new-master-key" in res.stderr


@pytest.mark.parametrize(
    "data_path",
    ["/mnt/not-connected/omakase", "${POOL}/omakase"],
    ids=["drive missing", "variable"],
)
def test_missing_key_stops_when_the_database_cannot_be_seen(tmp_path, data_path):
    target = _installation(tmp_path / "omakase", secrets=None, data_path=data_path)
    shutil.rmtree(target / "data")
    before = _files(target)

    res = _install(target)

    assert res.returncode != 0
    assert _files(target) == before
    assert "Nothing was changed" in res.stderr
    assert re.search(r"Found +: .*omakase/\.env\.local\n", res.stderr)


def test_missing_key_stops_before_root_changes_owners_or_containers(tmp_path, stubs):
    _stub(stubs, "id", "#!/usr/bin/env bash\necho 0\n")
    _stub(stubs, "chown", '#!/usr/bin/env bash\ntouch "$(dirname "$0")/chown.log"\n')
    target = _installation(tmp_path / "omakase", secrets=None)
    before = _files(target)

    res = subprocess.run(
        [_bash(), str(INSTALL_SCRIPT), "--non-interactive", "--dir", str(target)],
        capture_output=True,
        text=True,
    )

    assert res.returncode != 0
    assert "Nothing was changed" in res.stderr
    assert _files(target) == before
    assert not (stubs / "chown.log").exists()
    calls = (stubs / "docker.log").read_text(encoding="utf-8").splitlines()
    assert calls and all(call.startswith("inspect ") for call in calls)


@pytest.mark.parametrize("options", [(), ("--new-master-key",)], ids=["plain", "new key"])
def test_the_last_copy_of_the_key_in_the_old_container_is_kept(tmp_path, stubs, options):
    elsewhere = tmp_path / "earlier install"
    elsewhere.mkdir()
    _old_container(stubs, installed_from=elsewhere.as_posix())
    target = tmp_path / "omakase"

    res = _install(target, *options)

    assert res.returncode != 0
    assert not target.exists()
    assert "Nothing was changed" in res.stderr
    assert "container omakase-plus still has one" in res.stderr
    assert "--dir " in res.stderr and "earlier\\ install" in res.stderr
    assert "docker rm -f omakase-plus" in res.stderr


def test_an_old_container_without_a_key_does_not_stop_a_new_installation(tmp_path, stubs):
    (stubs / "container").write_text("OMAKASE_PLUS_MASTER_KEY=\n", encoding="utf-8")

    res = _install(tmp_path / "omakase")

    assert res.returncode == 0, res.stderr


def test_the_printed_command_puts_the_key_of_the_old_container_back(tmp_path, stubs):
    target = _installation(tmp_path / "my omakase", secrets=b"ANILIST_CLIENT_ID=test-id")
    _old_container(stubs, installed_from=target.as_posix())

    stopped = _install(target)
    assert stopped.returncode != 0
    assert "If you meant" not in stopped.stderr
    command = next(line for line in stopped.stderr.splitlines() if "docker inspect" in line)
    _stub(stubs, "printed.sh", command.strip() + "\n")
    subprocess.run([_bash(), str(stubs / "printed.sh")], check=True)

    assert _install(target).returncode == 0
    lines = (target / ".env.local.secrets").read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if line] == ["ANILIST_CLIENT_ID=test-id", RESTORED.strip()]


@pytest.mark.parametrize(
    "data_path",
    [
        "./storage/app",
        '"storage/app"',
        "./storage/app  # moved to the big disk",
        "~/storage/app",
        "$HOME/storage/app",
        "${HOME}/storage/app",
    ],
)
def test_missing_key_is_noticed_for_a_moved_data_folder(tmp_path, data_path):
    target = _installation(
        tmp_path / "omakase", secrets=None, folder="storage/app", data_path=data_path
    )
    before = _files(target)

    res = _install(target, env={**os.environ, "HOME": str(target)})

    assert res.returncode != 0
    assert _files(target) == before
    assert "storage/app/omakase-plus.db" in res.stderr


def test_dry_run_reports_the_missing_key_too(tmp_path):
    target = _installation(tmp_path / "omakase", secrets=None)

    res = _install(target, "--dry-run")

    assert res.returncode != 0
    assert "--new-master-key" in res.stderr


@pytest.mark.parametrize(
    "line",
    [
        pytest.param(RESTORED, id="plain"),
        pytest.param(f"export {RESTORED}", id="export"),
        pytest.param(f"  OMAKASE_PLUS_MASTER_KEY = {KEY}\n", id="spaces"),
        pytest.param(f'OMAKASE_PLUS_MASTER_KEY="{KEY}"\n', id="double quotes"),
        pytest.param(f"OMAKASE_PLUS_MASTER_KEY: '{KEY}' # mine\n", id="colon and single quotes"),
        pytest.param(f"\ufeff{RESTORED}".replace("\n", "\r\n"), id="saved by Notepad"),
        pytest.param(RESTORED.rstrip(), id="no line break at the end"),
        pytest.param(f"OMAKASE_PLUS_MASTER_KEY=\n{RESTORED}", id="empty example line before"),
        pytest.param(f"# caf\udce9\n{RESTORED}", id="character from another encoding"),
    ],
)
def test_existing_key_is_found_however_compose_accepts_it(tmp_path, line):
    secrets = line.encode("utf-8", "surrogateescape")
    target = _installation(tmp_path / "omakase", secrets=secrets)
    (target / ".env.local.secrets").chmod(0o644)

    res = _install(target)

    assert res.returncode == 0, res.stderr
    assert (target / ".env.local.secrets").read_bytes() == secrets
    if os.name != "nt":
        assert (target / ".env.local.secrets").stat().st_mode & 0o777 == 0o600


def test_new_master_key_is_added_once_and_keeps_every_other_line(tmp_path):
    other = b"# my notes\nANILIST_CLIENT_ID=test-id\nGOOGLE_CLIENT_ID=test-google"
    target = _installation(tmp_path / "omakase", secrets=other)

    res = _install(target, "--new-master-key")

    assert res.returncode == 0, res.stderr
    assert "enter them again" in res.stderr
    secrets = (target / ".env.local.secrets").read_bytes()
    added = secrets.removeprefix(other + b"\n")
    assert re.fullmatch(rb"OMAKASE_PLUS_MASTER_KEY=[0-9a-f]{64}\n", added)
    if os.name != "nt":
        assert (target / ".env.local.secrets").stat().st_mode & 0o777 == 0o600

    # The same command from the shell history must not replace the key again.
    again = _install(target, "--new-master-key")
    assert again.returncode == 0, again.stderr
    assert (target / ".env.local.secrets").read_bytes() == secrets


@pytest.mark.parametrize("database", [None, b""], ids=["no database", "database never written"])
def test_key_is_added_without_questions_when_nothing_was_saved(tmp_path, database):
    target = tmp_path / "omakase"
    (target / "data").mkdir(parents=True)
    if database is not None:
        (target / "data" / "omakase-plus.db").write_bytes(database)
    (target / ".env.local.secrets").write_bytes(b"ANILIST_CLIENT_ID=test-id\n")

    res = _install(target)

    assert res.returncode == 0, res.stderr
    secrets = (target / ".env.local.secrets").read_bytes()
    assert re.fullmatch(
        rb"ANILIST_CLIENT_ID=test-id\nOMAKASE_PLUS_MASTER_KEY=[0-9a-f]{64}\n", secrets
    )


@pytest.mark.skipif(
    os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
    reason="needs a file the current user cannot read",
)
@pytest.mark.parametrize("name", [".env.local", ".env.local.secrets"])
def test_unreadable_file_is_not_taken_for_a_missing_one(tmp_path, name):
    target = _installation(tmp_path / "omakase", secrets=RESTORED.encode())
    before = _files(target)
    (target / name).chmod(0)
    try:
        res = _install(target, "--new-master-key")
    finally:
        (target / name).chmod(0o600)

    assert res.returncode != 0
    assert "Cannot read" in res.stderr and name in res.stderr
    assert _files(target) == before


def test_no_key_is_written_when_none_can_be_created(tmp_path, stubs):
    for name in ("openssl", "python3", "python", "od"):
        _stub(stubs, name, "#!/usr/bin/env bash\nexit 1\n")
    target = tmp_path / "omakase"

    res = _install(target)

    assert res.returncode != 0
    assert "Cannot create a master key" in res.stderr
    assert not target.exists()


def test_another_tool_creates_the_key_when_openssl_fails(tmp_path, stubs):
    _stub(stubs, "openssl", "#!/usr/bin/env bash\nexit 1\n")

    res = _install(tmp_path / "omakase")

    assert res.returncode == 0, res.stderr
    secrets = (tmp_path / "omakase" / ".env.local.secrets").read_bytes()
    assert re.fullmatch(rb"OMAKASE_PLUS_MASTER_KEY=[0-9a-f]{64}\n", secrets)


def _settings(target: Path) -> dict[str, str]:
    lines = (target / ".env.local").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


FIRST_ANSWERS = ("--port", "9000", "--bind", "0.0.0.0", "--public-url", "https://media.example.com")


def test_second_run_without_answers_changes_nothing(tmp_path):
    target = tmp_path / "omakase"
    media = tmp_path / "media"
    media.mkdir()
    options = ("--image", "example/omakase:1", "--media-path", str(media), "--with-plex")
    first = _install(
        target, *FIRST_ANSWERS, *options, "--no-auto-update", "--allowed-hosts", "nas.example.com"
    )
    assert first.returncode == 0, first.stderr
    before = _files(target)

    again = _install(target)

    assert again.returncode == 0, again.stderr
    assert _files(target) == before
    settings = _settings(target)
    assert settings["OMAKASE_BIND_ADDRESS"] == "0.0.0.0"
    assert settings["OMAKASE_PLUS_URL"] == "https://media.example.com"
    assert settings["OMAKASE_ALLOWED_HOSTS"] == "nas.example.com"
    assert settings["OMAKASE_SESSION_COOKIE_SECURE"] == "true"


@pytest.mark.parametrize(
    "options,changed",
    [
        (("--port", "9100"), {"OMAKASE_PORT": "9100"}),
        (("--allowed-hosts", "b.example.com"), {"OMAKASE_ALLOWED_HOSTS": "b.example.com"}),
        (("--image", "example/omakase:2"), {"OMAKASE_IMAGE": "example/omakase:2"}),
        (
            ("--bind", "127.0.0.1"),
            {
                "OMAKASE_BIND_ADDRESS": "127.0.0.1",
                "OMAKASE_PLUS_URL": "http://127.0.0.1:9000",
                "OMAKASE_ALLOWED_HOSTS": "localhost,127.0.0.1",
                "OMAKASE_SESSION_COOKIE_SECURE": "false",
            },
        ),
    ],
    ids=["port", "hosts", "image", "address"],
)
def test_second_run_with_one_answer_changes_only_that(tmp_path, options, changed):
    target = tmp_path / "omakase"
    assert _install(target, *FIRST_ANSWERS).returncode == 0
    before = _settings(target)

    res = _install(target, *options)

    assert res.returncode == 0, res.stderr
    assert _settings(target) == before | changed


def test_a_media_folder_stays_until_none_is_chosen(tmp_path):
    target = tmp_path / "omakase"
    media = tmp_path / "media"
    media.mkdir()
    assert _install(target, "--media-path", str(media)).returncode == 0
    assert _install(target).returncode == 0
    assert _settings(target)["OMAKASE_IMPORT_PATH"] == str(media)
    assert "/media/import" in (target / "compose.yaml").read_text(encoding="utf-8")

    assert _install(target, "--media-path", "none").returncode == 0
    assert "OMAKASE_IMPORT_PATH" not in _settings(target)
    assert "/media/import" not in (target / "compose.yaml").read_text(encoding="utf-8")


def test_automatic_updates_start_on_and_stay_off_once_refused(tmp_path):
    target = tmp_path / "omakase"
    compose = target / "compose.yaml"
    assert _install(target).returncode == 0
    assert _install(target).returncode == 0
    assert "watchtower" in compose.read_text(encoding="utf-8")
    assert _install(target, "--no-auto-update").returncode == 0
    assert _install(target).returncode == 0
    assert "watchtower" not in compose.read_text(encoding="utf-8")
    assert _install(target, "--auto-update").returncode == 0
    assert "watchtower" in compose.read_text(encoding="utf-8")


def test_settings_with_a_character_from_another_encoding_stay(tmp_path):
    target = _installation(tmp_path / "omakase", secrets=RESTORED.encode())
    line = b"OMAKASE_DATA_PATH=./storage # d\xe9plac\xe9"
    (target / ".env.local").write_bytes(b"OMAKASE_PORT=9000\n" + line + b"\n")

    res = _install(target)

    assert res.returncode == 0, res.stderr
    lines = (target / ".env.local").read_bytes().splitlines()
    assert line in lines and b"OMAKASE_PORT=9000" in lines


def test_a_relative_folder_is_printed_in_full(tmp_path):
    _installation(tmp_path / "omakase", secrets=None)

    res = _install(Path("omakase"), cwd=tmp_path)

    assert res.returncode != 0
    command = next(
        line for line in res.stderr.splitlines() if "--new-master-key" in line and "|" in line
    )
    folder = re.search(r"--dir (\S+) ", command).group(1)
    assert folder.startswith("/") and folder.endswith("/omakase")


def test_second_run_changes_only_what_was_asked(tmp_path):
    target = tmp_path / "omakase"
    media = tmp_path / "media"
    media.mkdir()
    assert _install(target, "--port", "8899", "--media-path", str(media)).returncode == 0
    env_file = target / ".env.local"
    changed = (
        env_file.read_text(encoding="utf-8")
        .replace("PRIVATE_CATALOG_URLS=false", "PRIVATE_CATALOG_URLS=true")
        .replace("OMAKASE_DATA_PATH=./data", "OMAKASE_DATA_PATH=./storage")
        .replace("OMAKASE_LIBRARY_PATH=./library", "OMAKASE_LIBRARY_PATH=./shows")
        + "# pinned by me\nPLEX_IMAGE_TAG=test-tag\n"
    )
    env_file.write_text(changed, encoding="utf-8")

    res = _install(target, "--port", "9000", "--media-path", str(media))

    assert res.returncode == 0, res.stderr
    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert "OMAKASE_PORT=9000" in lines
    assert sorted(lines) == sorted(
        changed.replace("PORT=8899", "PORT=9000").replace(":8899", ":9000").splitlines()
    )
    third = _install(target, "--port", "9000", "--media-path", str(media))
    assert third.returncode == 0, third.stderr
    assert sorted(env_file.read_text(encoding="utf-8").splitlines()) == sorted(lines)


def test_second_run_updates_a_settings_file_saved_by_notepad(tmp_path):
    target = _installation(tmp_path / "omakase", secrets=RESTORED.encode())
    title = "# Omakase Plus configuration (keep secrets in .env.local.secrets)"
    lines = ["OMAKASE_IMAGE=old-image", title, "export OMAKASE_PORT = 1", "TZ=America/Toronto"]
    env_file = target / ".env.local"
    env_file.write_bytes("\r\n".join(["\ufeff" + lines[0], *lines[1:], ""]).encode("utf-8"))

    res = _install(target, "--port", "9000", "--image", "new-image")

    assert res.returncode == 0, res.stderr
    text = env_file.read_bytes().decode("utf-8")
    assert "\ufeff" not in text and "\r" not in text
    result = text.splitlines()
    assert result.count(title) == 1
    assert [line for line in result if "IMAGE" in line or "PORT" in line] == [
        "OMAKASE_IMAGE=new-image",
        "OMAKASE_PORT=9000",
    ]
    assert "TZ=America/Toronto" in result


@pytest.mark.parametrize("moved", [False, True], ids=["default folder", "moved folder"])
@pytest.mark.parametrize("user", ["", "1001"], ids=["first run", "earlier user"])
def test_root_keeps_the_user_and_prepares_only_the_default_data_folder(
    tmp_path, stubs, moved, user
):
    _stub(stubs, "id", "#!/usr/bin/env bash\necho 0\n")
    _stub(
        stubs, "chown", '#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$(dirname "$0")/chown.log"\n'
    )
    (stubs / "chown.log").touch()
    folder = "storage" if moved else "data"
    target = _installation(
        tmp_path / "omakase", secrets=RESTORED.encode(), folder=folder, data_path=f"./{folder}"
    )
    if user:
        with (target / ".env.local").open("a", encoding="utf-8") as settings:
            settings.write(f"OMAKASE_PUID={user}\nOMAKASE_PGID={user}\n")

    res = _install(target)

    assert res.returncode == 0, res.stderr
    assert "Running as root" in res.stdout
    settings = _settings(target)
    owner = user or "1000"
    assert (settings["OMAKASE_PUID"], settings["OMAKASE_PGID"]) == (owner, owner)
    owned = (stubs / "chown.log").read_text(encoding="utf-8").splitlines()
    assert [line.split()[:2] for line in owned] == ([] if moved else [["-R", f"{owner}:{owner}"]])
    assert (target / "data").exists() is not moved


@pytest.mark.parametrize(
    "guide", ["README.md", "docs/getting-started.md", "docs/local-storage-plex-setup.md"]
)
def test_documented_copy_steps_never_replace_existing_settings(tmp_path, guide):
    text = (ROOT / guide).read_text(encoding="utf-8")
    steps = [line for line in text.splitlines() if "cp .env.local" in line]
    assert len(steps) == 2
    for name in (".env.local", ".env.local.secrets"):
        (tmp_path / f"{name}.example").write_text("EXAMPLE=\n", encoding="utf-8")
    script = "\n".join(steps)

    fresh = subprocess.run([_bash(), "-ec", script], cwd=tmp_path, capture_output=True, text=True)
    assert fresh.returncode == 0, fresh.stderr
    for name in (".env.local", ".env.local.secrets"):
        assert (tmp_path / name).read_text(encoding="utf-8") == "EXAMPLE=\n"
        (tmp_path / name).write_text(RESTORED, encoding="utf-8")

    again = subprocess.run([_bash(), "-ec", script], cwd=tmp_path, capture_output=True, text=True)
    assert again.returncode == 0, again.stderr
    for name in (".env.local", ".env.local.secrets"):
        assert (tmp_path / name).read_text(encoding="utf-8") == RESTORED
