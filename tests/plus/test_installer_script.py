"""Unit tests for the friend-friendly installer script and GHCR workflow."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
INSTALL_SCRIPT = ROOT / "install.sh"
GHCR_WORKFLOW = ROOT / ".github" / "workflows" / "docker-publish.yml"
KEY = "test-key-" + "a" * 55
RESTORED = f"OMAKASE_PLUS_MASTER_KEY={KEY}\n"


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
[[ "$*" == "compose version" ]] && exit 0  # needs no running Docker
[[ -e "$folder/stopped" ]] && exit 1
container="$folder/containers/${2:-}"
case "$*" in
  *" up -d") cp .env.local.secrets "$folder/secrets-at-start" ;;
  "ps -a "*)  # finds a container only by the three labels that Compose looks for
    for container in "$folder"/containers/*; do
      labels="project=$(cat "$container/project") *service=omakase-plus *oneoff=False "
      [[ "$* " == *$labels* ]] && basename "$container"
    done ;;
  inspect*Health*) echo healthy ;;
  inspect*working_dir*) cat "$container/folder" || exit 1 ;;
  inspect*Env*) cat "$container/env" || exit 1 ;;
esac
exit 0
"""


@pytest.fixture(autouse=True)
def stubs(tmp_path, monkeypatch) -> Path:
    """A stand-in for docker, so that no test looks at a real container."""
    folder = tmp_path / "stubs"
    folder.mkdir()
    _stub(folder, "docker", DOCKER)
    monkeypatch.setenv("PATH", os.pathsep.join([str(folder), os.environ["PATH"]]))
    monkeypatch.delenv("SUDO_USER", raising=False)
    return folder


def _stub(folder: Path, name: str, script: str) -> None:
    (folder / name).write_text(script, encoding="utf-8", newline="\n")
    (folder / name).chmod(0o755)


def _old_container(
    stubs: Path,
    *,
    installed_from: str = "",
    key: str = KEY,
    name: str = "omakase-plus",
    project: str = "omakase-plus",
) -> None:
    """The container of an earlier installation, which still knows its key."""
    container = stubs / "containers" / name
    container.mkdir(parents=True)
    env = f"PATH=/bin\nOMAKASE_PLUS_MASTER_KEY={key}\nTZ=Etc/UTC\n"
    for file, text in (("env", env), ("folder", f"{installed_from}\n"), ("project", project)):
        (container / file).write_text(text, encoding="utf-8", newline="\n")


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
    # The only site the installer may name is the public project site.
    assert set(re.findall(r"[a-z0-9-]*\.?jhinx\.dev", text)) <= {"omakase-plus.jhinx.dev"}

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


def _run(*options: str, piped: bool = False, **how) -> subprocess.CompletedProcess:
    script = ["-s", "--"] if piped else [str(INSTALL_SCRIPT)]
    res = subprocess.run(
        [_bash(), *script, *options],
        capture_output=True,
        text=True,
        encoding="utf-8",
        **how,
    )
    assert KEY not in res.stdout + res.stderr
    assert not re.search(r"[0-9a-f]{64}", res.stdout + res.stderr)
    return res


def _install(target: Path | str, *options: str, **how) -> subprocess.CompletedProcess:
    return _run("--non-interactive", "--no-start", "--dir", str(target), *options, **how)


def _printed(res: subprocess.CompletedProcess) -> list[list[str]]:
    """The options of every installer command that a message suggests."""
    lines = [line for line in res.stderr.splitlines() if "install.sh | " in line]
    # They hold only the folder and one option, so the message has to ask for the rest.
    assert not lines or "If you used other options, such as --port" in res.stderr
    return [shlex.split(line.split("bash -s -- ")[1]) for line in lines]


def _printed_with_sudo(res: subprocess.CompletedProcess) -> list[bool]:
    """Which of these commands run the installer, and not only the download, as root."""
    return [
        "install.sh | sudo bash -s" in line
        for line in res.stderr.splitlines()
        if "install.sh | " in line
    ]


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


SETTINGS_MISSING = "The hidden file .env.local with your settings is missing here too."
DEFAULTS = ".env.local is missing. Port, address, media folder and data folder start from"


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
    assert SETTINGS_MISSING not in res.stderr
    assert _printed(res) == [["--dir", str(target), "--new-master-key"]]


@pytest.mark.parametrize(
    "data_path,left",
    [
        ("/mnt/not-connected/omakase", ".env.local"),
        ("${POOL}/omakase", ".env.local"),
        ("/mnt/not-connected/omakase", "compose.yaml"),
    ],
    ids=["drive missing", "variable", "hidden files lost"],
)
def test_missing_key_stops_when_the_database_cannot_be_seen(tmp_path, data_path, left):
    target = tmp_path / "omakase"
    assert _install(target).returncode == 0
    env_file = target / ".env.local"
    env_file.write_text(f"OMAKASE_DATA_PATH={data_path}\n", encoding="utf-8")
    for name in (".env.local", ".env.local.secrets", "compose.yaml"):
        if name != left:
            (target / name).unlink()
    shutil.rmtree(target / "data")
    before = _files(target)

    res = _install(target)

    assert res.returncode != 0
    assert _files(target) == before
    assert "Nothing was changed" in res.stderr
    assert re.search(rf"Found +: .*omakase/{re.escape(left)}\n", res.stderr)
    assert (SETTINGS_MISSING in res.stderr) == (left != ".env.local")


def test_missing_key_stops_before_root_changes_owners_or_containers(tmp_path, stubs):
    _stub(stubs, "id", "#!/usr/bin/env bash\necho 0\n")
    _stub(stubs, "chown", '#!/usr/bin/env bash\ntouch "$(dirname "$0")/chown.log"\n')
    target = _installation(tmp_path / "omakase", secrets=None)
    before = _files(target)

    res = _run("--non-interactive", "--dir", str(target))

    assert res.returncode != 0
    assert "Nothing was changed" in res.stderr
    assert _files(target) == before
    assert not (stubs / "chown.log").exists()
    calls = (stubs / "docker.log").read_text(encoding="utf-8").splitlines()
    assert calls and all(call.startswith(("inspect ", "ps")) for call in calls)


@pytest.mark.parametrize("options", [(), ("--new-master-key",)], ids=["plain", "new key"])
@pytest.mark.parametrize("earlier", ["earlier install", "gone", ""])
def test_the_last_copy_of_the_key_in_the_old_container_is_kept(tmp_path, stubs, options, earlier):
    (tmp_path / "earlier install").mkdir()
    folder = (tmp_path / earlier).as_posix() if earlier else ""
    # Without a folder it was started by hand and only its name tells what it is.
    _old_container(stubs, installed_from=folder, project="omakase-plus" if earlier else "")
    target = tmp_path / "my omakase"

    res = _install(target, *options)

    assert res.returncode != 0
    assert not target.exists()
    assert "Nothing was changed" in res.stderr
    assert "container omakase-plus still has one" in res.stderr
    assert "docker rm -f omakase-plus" in res.stderr
    assert SETTINGS_MISSING in res.stderr
    here = ["--dir", str(target)]
    assert _printed(res) == [
        *([["--dir", folder]] if folder else []),
        [*here, "--restore-master-key"],
        [*here, "--new-master-key"],
    ]


def test_an_old_container_without_a_key_does_not_stop_a_new_installation(tmp_path, stubs):
    _old_container(stubs, key="")

    res = _install(tmp_path / "omakase")

    assert res.returncode == 0, res.stderr


SOURCE_CONTAINER = {"name": "omakase-local-app", "project": "omakase-local"}


def test_the_container_of_a_source_installation_keeps_its_key_too(tmp_path, stubs):
    """Its name is another one, but Compose replaces it because of the same project name."""
    target = tmp_path / "omakase"
    target.mkdir()
    shutil.copy(ROOT / ".env.local.example", target / ".env.local")
    secrets = target / ".env.local.secrets"
    secrets.write_bytes(b"OMAKASE_PLUS_MASTER_KEY=\n")
    before = _files(target)
    _old_container(stubs, **SOURCE_CONTAINER)

    for options in [(), ("--new-master-key",)]:
        res = _install(target, *options)
        assert res.returncode != 0
        assert "container omakase-local-app still has one" in res.stderr
        assert "docker rm -f omakase-local-app" in res.stderr
        assert _files(target) == before

    res = _install(target, "--restore-master-key")
    assert res.returncode == 0, res.stderr
    assert secrets.read_text(encoding="utf-8") == f"OMAKASE_PLUS_MASTER_KEY=\n{RESTORED}"


@pytest.mark.parametrize("key", [KEY, "it's my $own key #1"], ids=["created", "chosen"])
@pytest.mark.parametrize("folder", ["there", "deleted"])
def test_the_printed_option_puts_the_key_of_the_old_container_back(tmp_path, stubs, key, folder):
    target = tmp_path / "my omakase"
    if folder == "there":
        _installation(target, secrets=b"ANILIST_CLIENT_ID=test-id")
    _old_container(stubs, installed_from=str(target), key=key)
    stopped = _install(f"{target}/")
    assert stopped.returncode != 0
    assert "If you meant" not in stopped.stderr
    assert (SETTINGS_MISSING in stopped.stderr) == (folder == "deleted")

    restore = next(options for options in _printed(stopped) if "--restore-master-key" in options)
    res = _run("--non-interactive", "--no-start", *restore)

    assert res.returncode == 0, res.stderr
    assert key not in res.stdout + res.stderr
    assert (DEFAULTS in res.stderr) == (folder == "deleted")
    secrets = target / ".env.local.secrets"
    lines = secrets.read_text(encoding="utf-8").splitlines()
    value = key if key == KEY else r"'it\'s my $own key #1'"
    others = ["ANILIST_CLIENT_ID=test-id"] if folder == "there" else []
    assert lines == [*others, f"OMAKASE_PLUS_MASTER_KEY={value}"]
    if os.name != "nt":
        assert secrets.stat().st_mode & 0o777 == 0o600
    # The next run finds the same key in both places.
    for options in [(), ("--restore-master-key",)]:
        again = _install(target, *options)
        assert again.returncode == 0, again.stderr
        assert "another master key" not in again.stderr
        assert secrets.read_text(encoding="utf-8").splitlines() == lines


@pytest.mark.parametrize("docker", ["no container", "stopped"])
def test_nothing_changes_when_there_is_no_key_to_put_back(tmp_path, stubs, docker):
    target = tmp_path / "omakase"
    if docker == "stopped":
        _old_container(stubs)
        (stubs / "stopped").touch()

    res = _install(target, "--restore-master-key")

    assert res.returncode != 0
    assert "Nothing was changed" in res.stderr
    assert not target.exists()
    if docker == "stopped":
        assert "Docker does not answer" in res.stderr
        assert _printed(res) == [["--dir", str(target), "--restore-master-key"]]
        assert _printed_with_sudo(res) == [True]
    else:
        assert "Found no container omakase-plus with a master key" in res.stderr


def test_putting_a_key_back_never_starts_with_another_one(tmp_path, stubs):
    target = _installation(tmp_path / "omakase", secrets=b"OMAKASE_PLUS_MASTER_KEY=another-key\n")
    _old_container(stubs)
    before = _files(target)
    command = ("--non-interactive", "--dir", str(target), "--restore-master-key")

    res = _run(*command)

    assert res.returncode != 0
    assert "already has another master key" in res.stderr and "Nothing was changed" in res.stderr
    assert "put # in front of the OMAKASE_PLUS_MASTER_KEY line" in res.stderr
    assert _files(target) == before
    assert " up -d" not in (stubs / "docker.log").read_text(encoding="utf-8")

    # Do what the message says.
    secrets = target / ".env.local.secrets"
    secrets.write_bytes(b"# OMAKASE_PLUS_MASTER_KEY=another-key\n")
    res = _run(*command)
    assert res.returncode == 0, res.stderr
    expected = f"# OMAKASE_PLUS_MASTER_KEY=another-key\n{RESTORED}"
    assert secrets.read_text(encoding="utf-8") == expected
    assert (stubs / "secrets-at-start").read_text(encoding="utf-8") == expected


@pytest.mark.parametrize(
    "container,other",
    [({}, "another-test-key"), ({}, f"{KEY}a"), (SOURCE_CONTAINER, "another-test-key")],
    ids=["another key", "one letter more", "source installation"],
)
def test_another_key_in_the_old_container_is_saved_before_it_is_replaced(
    tmp_path, stubs, container, other
):
    """An earlier version could write a new key and then fail to replace the container."""
    current = f"ANILIST_CLIENT_ID=test-id\nOMAKASE_PLUS_MASTER_KEY={other}"
    target = _installation(tmp_path / "omakase", secrets=current.encode())
    if container:
        with (target / ".env.local").open("a", encoding="utf-8") as settings:
            settings.write(f"COMPOSE_PROJECT_NAME={container['project']}\n")
    _old_container(stubs, installed_from=target.as_posix(), **container)

    res = _run("--non-interactive", "--dir", str(target))

    assert res.returncode == 0, res.stderr
    name = container.get("name", "omakase-plus")
    assert f"The container {name} used another master key" in res.stderr
    assert (stubs / "docker.log").read_text(encoding="utf-8").count(" up -d") == 1
    secrets = (target / ".env.local.secrets").read_text(encoding="utf-8")
    assert (stubs / "secrets-at-start").read_text(encoding="utf-8") == secrets
    kept, note, saved = secrets.removeprefix(current).split("\n")[:3]
    assert kept == "" and note.startswith(f"# The container {name} used this key")
    assert saved == f"# {RESTORED.strip()}"

    again = _run("--non-interactive", "--dir", str(target))
    assert "used another master key" not in again.stderr
    assert (target / ".env.local.secrets").read_text(encoding="utf-8") == secrets


def test_docker_that_does_not_answer_stops_a_new_key_before_any_change(tmp_path, stubs):
    (stubs / "stopped").touch()
    target = _installation(tmp_path / "omakase", secrets=None)
    before = _files(target)

    missing = _run("--non-interactive", "--dir", str(target))
    assert "Docker does not answer" in missing.stderr
    # Its name cannot be looked up now, so the message does not guess one.
    assert "If the old container still exists" in missing.stderr
    here = ["--dir", str(target)]
    assert _printed(missing) == [[*here, "--restore-master-key"], [*here, "--new-master-key"]]

    res = _run("--non-interactive", *here, "--new-master-key")
    assert res.returncode != 0
    assert "Docker does not answer" in res.stderr and "Nothing was changed" in res.stderr
    assert _files(target) == before


def test_docker_that_does_not_answer_may_hide_another_key(tmp_path, stubs):
    (stubs / "stopped").touch()
    target = _installation(tmp_path / "omakase", secrets=RESTORED.encode())
    before = _files(target)

    res = _run("--non-interactive", "--dir", str(target))
    assert res.returncode != 0
    assert "Docker does not answer" in res.stderr and "Nothing was changed" in res.stderr
    assert _printed(res) == [["--dir", str(target)]] and _printed_with_sudo(res) == [True]
    assert _files(target) == before

    # Files alone need no Docker, but starting Omakase later would still replace the container.
    files_only = _install(target)
    assert files_only.returncode == 0, files_only.stderr
    assert "If a container of an earlier installation has another" in files_only.stderr
    assert "starting Omakase replaces it and that key is gone" in files_only.stderr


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


@pytest.mark.parametrize("left", ["data/omakase-plus.db", "compose.yaml", ".env.local.secrets"])
def test_a_missing_settings_file_is_mentioned(tmp_path, left):
    """Any single file of an earlier installation is enough. A folder moved with * has no hidden ones."""
    old = _installation(tmp_path / "old", secrets=RESTORED.encode())
    assert _install(old).returncode == 0
    target = tmp_path / "omakase"
    (target / left).parent.mkdir(parents=True)
    shutil.copy(old / left, target / left)

    res = _install(target, *(() if left == ".env.local.secrets" else ("--new-master-key",)))

    assert res.returncode == 0, res.stderr
    assert DEFAULTS in res.stderr
    assert DEFAULTS not in _install(target).stderr
    assert DEFAULTS not in _install(tmp_path / "new").stderr


def test_dry_run_changes_nothing(tmp_path, stubs):
    target = tmp_path / "omakase"

    def plan(*options):
        res = _install(target, "--dry-run", *options)
        assert res.returncode == 0, res.stderr
        return re.search(r"Master key +: (.*)", res.stdout).group(1)

    assert plan() == "create a new one"
    assert not target.exists()

    _installation(target, secrets=b"")
    before = _files(target)
    _old_container(stubs)
    assert plan("--restore-master-key") == "take the one of the old container"
    assert _files(target) == before

    (target / ".env.local.secrets").write_bytes(b"OMAKASE_PLUS_MASTER_KEY=another-key\n")
    before = _files(target)
    assert plan("--port", "9000") == "keep the existing one"
    assert _files(target) == before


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
def test_existing_key_is_found_however_compose_accepts_it(tmp_path, stubs, line):
    secrets = line.encode("utf-8", "surrogateescape")
    target = _installation(tmp_path / "omakase", secrets=secrets)
    (target / ".env.local.secrets").chmod(0o644)
    _old_container(stubs, installed_from=str(target))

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
    assert "enters its connections again" in res.stderr
    assert "--image" not in res.stderr
    secrets = (target / ".env.local.secrets").read_bytes()
    added = secrets.removeprefix(other + b"\n")
    assert re.fullmatch(rb"OMAKASE_PLUS_MASTER_KEY=[0-9a-f]{64}\n", added)
    if os.name != "nt":
        assert (target / ".env.local.secrets").stat().st_mode & 0o777 == 0o600

    # The same command from the shell history must not replace the key again.
    again = _install(target, "--new-master-key")
    assert again.returncode == 0, again.stderr
    assert (target / ".env.local.secrets").read_bytes() == secrets


def test_a_new_key_names_an_image_that_may_be_too_old_for_it(tmp_path):
    target = _installation(tmp_path / "omakase", secrets=None)
    with (target / ".env.local").open("a", encoding="utf-8") as settings:
        settings.write("OMAKASE_IMAGE=ghcr.io/jhinxdev/omakase-plus:1.0.12\n")

    res = _install(target, "--new-master-key")

    assert res.returncode == 0, res.stderr
    assert "Your image is ghcr.io/jhinxdev/omakase-plus:1.0.12" in res.stderr
    assert "--image ghcr.io/jhinxdev/omakase-plus:latest" in res.stderr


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


@pytest.mark.parametrize("docker", ["old container", "no container", "stopped"])
@pytest.mark.parametrize("way", ["sudo", "root", "user"])
def test_a_printed_command_works_when_it_is_pasted(tmp_path, stubs, monkeypatch, way, docker):
    """Only root may use a folder or Docker that needed sudo before. Not every root has sudo."""
    if way != "user":
        _stub(stubs, "id", "#!/usr/bin/env bash\necho 0\n")
    if way == "sudo":
        monkeypatch.setenv("SUDO_USER", "someone")
    target = _installation(tmp_path / "omakase", secrets=None)
    if docker == "old container":
        _old_container(stubs, installed_from=str(target))
    elif docker == "stopped":
        (stubs / "stopped").touch()

    res = _install(target)

    assert res.returncode != 0
    commands = re.findall(r"^  ((?:curl|docker|sudo) .+)", res.stderr, re.M)
    assert len(commands) == {"old container": 3, "no container": 1, "stopped": 2}[docker]
    assert ["sudo " in command for command in commands] == [way == "sudo"] * len(commands)
    # Root is told nothing about sudo: it already may do everything, and may not even have it.
    assert ('write "sudo bash"' in res.stderr) == (docker == "stopped" and way == "user")


@pytest.mark.parametrize("way", ["sudo", "root", "user"])
def test_the_commands_after_installing_use_sudo_when_the_installer_did(
    tmp_path, stubs, monkeypatch, way
):
    if way != "user":
        _stub(stubs, "id", "#!/usr/bin/env bash\necho 0\n")
        _stub(stubs, "chown", "#!/usr/bin/env bash\n")  # only a real root may change owners
    if way == "sudo":
        monkeypatch.setenv("SUDO_USER", "someone")

    res = _install(tmp_path / "omakase")

    assert res.returncode == 0, res.stderr
    started = res.stdout.split("Start later with:\n")[1].splitlines()[0]
    prefix = "sudo " if way == "sudo" else ""
    assert started.endswith(f"&& {prefix}docker compose --env-file .env.local up -d")


def test_every_printed_docker_command_uses_the_same_sudo_rule():
    """The update and log lines are only printed after a real start, so they are read here."""
    script = INSTALL_SCRIPT.read_text(encoding="utf-8")
    ending = script[script.index('if [[ "$NO_START" == "true" ]]; then\n  info') :]
    printed = [line for line in ending.splitlines() if re.match(r"\s*(printf|warn) ", line)]
    assert not [line for line in printed if "docker compose" in line]
    assert sum("docker_command" in line for line in printed) == 4


needs_a_locked_file = pytest.mark.skipif(
    os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
    reason="needs a file the current user cannot read",
)


@needs_a_locked_file
def test_a_folder_of_another_user_is_not_taken_for_an_empty_one(tmp_path, stubs):
    locked = tmp_path / "locked"
    target = _installation(locked / "my omakase", secrets=RESTORED.encode())
    before = _files(target)
    _old_container(stubs, installed_from=str(target))
    new = tmp_path / "omakase"
    locked.chmod(0)
    try:
        same_folder = _install(target, "--new-master-key")
        other_folder = _install(new)
    finally:
        locked.chmod(0o755)

    assert same_folder.returncode != 0
    assert "Cannot read" in same_folder.stderr and "is missing" not in same_folder.stderr
    assert _printed(same_folder) == [["--dir", str(target)]]
    assert _printed_with_sudo(same_folder) == [True]
    assert other_folder.returncode != 0
    assert _printed(other_folder)[0] == ["--dir", str(target)]
    assert _printed_with_sudo(other_folder) == [True, False, False]
    assert _files(target) == before
    assert not new.exists()


@needs_a_locked_file
def test_a_folder_that_only_root_may_change_needs_sudo(tmp_path, stubs):
    target = _installation(tmp_path / "omakase", secrets=None)
    _old_container(stubs, installed_from=str(tmp_path / "gone" / "omakase"))
    target.chmod(0o555)
    try:
        res = _install(target)
    finally:
        target.chmod(0o755)

    assert res.returncode != 0
    assert _printed(res)[0] == ["--dir", str(tmp_path / "gone" / "omakase")]
    assert _printed_with_sudo(res) == [False, True, True]


@needs_a_locked_file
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
    assert _printed(res) == [["--dir", str(target)]] and _printed_with_sudo(res) == [True]
    assert _files(target) == before


@pytest.mark.parametrize("answer", ["exit 1", "echo library not found"], ids=["fails", "no key"])
def test_no_key_is_written_when_none_can_be_created(tmp_path, stubs, answer):
    for name in ("openssl", "python3", "python", "od"):
        _stub(stubs, name, f"#!/usr/bin/env bash\n{answer}\n")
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
    env_file = target / ".env.local"
    text = env_file.read_text(encoding="utf-8")
    assert "OMAKASE_SESSION_COOKIE_SECURE=true\n" in text
    env_file.write_bytes(text.replace("SECURE=true", "SECURE=false").encode())
    before = _files(target)

    again = _install(target)

    assert again.returncode == 0, again.stderr
    assert _files(target) == before
    settings = _settings(target)
    assert settings["OMAKASE_BIND_ADDRESS"] == "0.0.0.0"
    assert settings["OMAKASE_PLUS_URL"] == "https://media.example.com"
    assert settings["OMAKASE_ALLOWED_HOSTS"] == "nas.example.com"


@pytest.mark.parametrize(
    "options,changed",
    [
        (("--port", "9100"), {"OMAKASE_PORT": "9100"}),
        (("--allowed-hosts", "b.example.com"), {"OMAKASE_ALLOWED_HOSTS": "b.example.com"}),
        (("--image", "example/omakase:2"), {"OMAKASE_IMAGE": "example/omakase:2"}),
        (("--bind", "127.0.0.1"), {"OMAKASE_BIND_ADDRESS": "127.0.0.1"}),
        (
            ("--public-url", "https://films.example.com"),
            {
                "OMAKASE_PLUS_URL": "https://films.example.com",
                "OMAKASE_ALLOWED_HOSTS": "localhost,127.0.0.1,media.example.com,films.example.com",
            },
        ),
        (
            ("--public-url", "http://media.example.com:9000"),
            {
                "OMAKASE_PLUS_URL": "http://media.example.com:9000",
                "OMAKASE_SESSION_COOKIE_SECURE": "false",
            },
        ),
    ],
    ids=["port", "hosts", "image", "bind address", "domain", "no longer https"],
)
def test_second_run_with_one_answer_changes_only_that(tmp_path, options, changed):
    target = tmp_path / "omakase"
    assert _install(target, *FIRST_ANSWERS).returncode == 0
    before = _settings(target)

    res = _install(target, *options)

    assert res.returncode == 0, res.stderr
    assert _settings(target) == before | changed


def test_an_address_straight_to_the_port_follows_port_and_bind_address(tmp_path, stubs):
    _stub(
        stubs, "ip", "#!/usr/bin/env bash\necho 1.1.1.1 via 10.0.0.1 dev eth0 src 10.0.0.5 uid 0\n"
    )
    target = tmp_path / "omakase"

    def address(*options):
        res = _install(target, *options)
        assert res.returncode == 0, res.stderr
        settings = _settings(target)
        return settings["OMAKASE_PLUS_URL"], settings["OMAKASE_ALLOWED_HOSTS"]

    local, network = "localhost,127.0.0.1", "localhost,127.0.0.1,10.0.0.5"
    assert address() == ("http://127.0.0.1:8766", local)
    assert address("--bind", "0.0.0.0") == ("http://10.0.0.5:8766", network)
    assert address("--port", "9000") == ("http://10.0.0.5:9000", network)
    assert address("--bind", "0.0.0.0") == ("http://10.0.0.5:9000", network)
    assert address("--bind", "127.0.0.1") == ("http://127.0.0.1:9000", network)
    chosen = f"{network},10.0.0.7"
    assert address("--bind", "10.0.0.7") == ("http://10.0.0.7:9000", chosen)
    named = f"{chosen},nas.example.com"
    at_9000 = ("http://nas.example.com:9000/", named)
    assert address("--public-url", at_9000[0]) == at_9000
    assert address("--bind", "10.0.0.7") == at_9000
    assert address("--port", "9100") == ("http://nas.example.com:9100/", named)
    # Another program answers https, so its port has nothing to do with this one.
    secure = ("https://nas.example.com:9100", named)
    assert address("--public-url", secure[0]) == secure
    assert address("--port", "9200") == secure


def test_a_port_that_uses_a_variable_is_not_guessed(tmp_path):
    target = _installation(tmp_path / "omakase", secrets=RESTORED.encode())
    settings = "WEB=9000\nTAG=1\nOMAKASE_IMAGE=example/omakase:${TAG}\nOMAKASE_PORT=${WEB:-8766}\n"
    (target / ".env.local").write_text(settings, encoding="utf-8")

    res = _install(target)
    assert res.returncode != 0
    assert "OMAKASE_PORT=${WEB:-8766}" in res.stderr and "--port" in res.stderr
    assert (target / ".env.local").read_text(encoding="utf-8") == settings

    # Compose only knows the settings above the one that uses them.
    assert _install(target, "--port", "9000").returncode == 0
    lines = (target / ".env.local").read_text(encoding="utf-8").splitlines()
    assert lines.index("TAG=1") < lines.index("OMAKASE_IMAGE=example/omakase:${TAG}")


@pytest.mark.skipif(os.name == "nt", reason="needs a terminal")
@pytest.mark.parametrize("piped", [False, True], ids=["saved script", "curl to bash"])
def test_answers_in_a_terminal(tmp_path, piped):
    import fcntl
    import pty
    import termios

    target = tmp_path / "omakase"

    def answer(*answers):
        keyboard, terminal = pty.openpty()
        how = {"stdin": terminal}
        if piped:
            # The script itself comes through the pipe, so the answers come from the terminal.
            how = {
                "piped": True,
                "stdin": INSTALL_SCRIPT.open("rb"),
                "start_new_session": True,
                "preexec_fn": lambda: fcntl.ioctl(terminal, termios.TIOCSCTTY, 0),
            }
        try:
            os.write(keyboard, "".join(f"{line}\n" for line in answers).encode())
            res = _run("--no-start", "--dir", str(target), **how)
        finally:
            os.close(keyboard)
            os.close(terminal)
            if piped:
                how["stdin"].close()
        assert res.returncode == 0, res.stderr
        return res.stderr

    # Port, access mode, domain, media folder, Plex, automatic updates.
    assert "4) Keep" not in answer("9000", "3", "https://media.example.com", "", "n", "n")
    first = _settings(target)
    assert first["OMAKASE_PORT"] == "9000"
    assert first["OMAKASE_BIND_ADDRESS"] == "127.0.0.1"
    assert first["OMAKASE_PLUS_URL"] == "https://media.example.com"
    assert "watchtower" not in (target / "compose.yaml").read_text(encoding="utf-8")
    before = _files(target)

    assert "4) Keep the current address (https://media.example.com)" in answer(*[""] * 5)
    assert _files(target) == before

    answer("", "1", "", "", "")
    assert _settings(target) == first | {
        "OMAKASE_PLUS_URL": "http://127.0.0.1:9000",
        "OMAKASE_SESSION_COOKIE_SECURE": "false",
    }

    # A proxy on another computer still needs the address the port is bound to.
    answer("", "2", "http://nas.example.com:9000", "", "", "")
    assert _settings(target)["OMAKASE_BIND_ADDRESS"] == "0.0.0.0"
    answer("", "3", "https://films.example.com", "", "", "")
    last = _settings(target)
    assert last["OMAKASE_BIND_ADDRESS"] == "0.0.0.0"
    assert last["OMAKASE_PLUS_URL"] == "https://films.example.com"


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


def test_printed_commands_work_for_a_folder_with_a_space(tmp_path):
    target = tmp_path / "my omakase"

    def folder(res, text):
        assert res.returncode == 0, res.stderr
        command = next(line for line in res.stdout.splitlines() if text in line)
        return shlex.split(command[command.index("cd ") :])[1]

    assert folder(_install(target), "cd ") == str(target)
    assert folder(_run("--non-interactive", "--dir", str(target)), "Update ") == str(target)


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


@pytest.mark.parametrize("folder", ["data", "storage", "elsewhere"])
@pytest.mark.parametrize("user", ["", "1001", "0"], ids=["first run", "earlier user", "root"])
def test_root_keeps_the_user_and_prepares_only_its_own_folders(tmp_path, stubs, folder, user):
    _stub(stubs, "id", "#!/usr/bin/env bash\necho 0\n")
    _stub(
        stubs, "chown", '#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$(dirname "$0")/chown.log"\n'
    )
    (stubs / "chown.log").touch()
    data_path = "/mnt/not-connected/omakase" if folder == "elsewhere" else f"./{folder}"
    target = tmp_path / "omakase"
    target.mkdir()
    (target / ".env.local.secrets").write_text(RESTORED, encoding="utf-8")
    ids = f"OMAKASE_PUID={user}\nOMAKASE_PGID={user}\n" if user else ""
    (target / ".env.local").write_text(f"{ids}OMAKASE_DATA_PATH={data_path}\n", encoding="utf-8")

    res = _install(target)

    assert res.returncode == 0, res.stderr
    assert "Running as root" in res.stdout
    settings = _settings(target)
    # Early versions saved user 0. It becomes 1000 where the data folder gets that owner as well.
    owner = user if user == "1001" or (user and folder == "elsewhere") else "1000"
    assert (settings["OMAKASE_PUID"], settings["OMAKASE_PGID"]) == (owner, owner)
    owned = (stubs / "chown.log").read_text(encoding="utf-8").splitlines()
    prepared = [] if folder == "elsewhere" else [folder]
    assert [line.split()[:2] for line in owned] == [["-R", f"{owner}:{owner}"]] * len(prepared)
    assert [path.name for path in target.iterdir() if path.is_dir()] == prepared


@pytest.mark.parametrize("in_use", [True, False], ids=["in use", "copied example"])
def test_a_user_chosen_by_hand_stays_once_the_installation_is_in_use(tmp_path, stubs, in_use):
    _stub(stubs, "id", "#!/usr/bin/env bash\necho 1001\n")
    target = _installation(tmp_path / "omakase", secrets=RESTORED.encode())
    if not in_use:
        (target / "data" / "omakase-plus.db").unlink()
    with (target / ".env.local").open("a", encoding="utf-8") as settings:
        settings.write("OMAKASE_PUID=2000\nOMAKASE_PGID=3000\n")

    assert _install(target).returncode == 0

    settings = _settings(target)
    expected = ("2000", "3000") if in_use else ("1001", "1001")
    assert (settings["OMAKASE_PUID"], settings["OMAKASE_PGID"]) == expected


def test_the_folders_of_the_copied_example_files_are_created(tmp_path):
    target = tmp_path / "omakase"
    target.mkdir()
    shutil.copy(ROOT / ".env.local.example", target / ".env.local")
    (target / ".env.local.secrets").write_text(RESTORED, encoding="utf-8")

    assert _install(target).returncode == 0

    settings = _settings(target)
    for name in ("DATA", "IMPORT", "LIBRARY"):
        folder = settings[f"OMAKASE_{name}_PATH"]
        assert folder.startswith("./data/") and (target / folder).is_dir()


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
