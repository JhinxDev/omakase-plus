"""Suite wide safety net for external processes.

The repository rule is that every external process needs a finite deadline,
captured output and a diagnostic on expiry. A test that waits forever reports
nothing and hides the defect it was written to catch, so this fixture fills in a
deadline for any call site that forgot one. A test that knows its own bound still
passes ``timeout=`` and keeps it: only a missing deadline is supplied here, the
value is never overridden. Children still alive when a test ends are killed, so a
stuck helper cannot outlive the run that started it.
"""

from __future__ import annotations

import gc
import os
import shutil
import subprocess
import tempfile

import pytest

DEFAULT_PROCESS_TIMEOUT_SECONDS = 180
CHILD_REAP_TIMEOUT_SECONDS = 10


@pytest.fixture(scope="session", autouse=True)
def suite_temp_folder(tmp_path_factory):
    """Give ``tempfile`` one folder per run and remove it afterwards.

    Many fixtures call ``tempfile.mkdtemp()`` and never delete the result, so every
    run used to leave its test databases in the user's temp folder for good. A file
    that is still open on Windows stays behind, but inside pytest's own folder, which
    pytest prunes on later runs.
    """
    folder = tmp_path_factory.mktemp("tempfile")
    with pytest.MonkeyPatch.context() as patch:
        for name in ("TMPDIR", "TEMP", "TMP"):
            patch.setenv(name, str(folder))
        patch.setattr(tempfile, "tempdir", str(folder))
        yield folder
    gc.collect()  # Close database connections nobody holds any more, so Windows lets go of the files.
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(scope="session")
def git_local_environment_names():
    git = shutil.which("git")
    if git is None:
        return frozenset()
    # Git documents this query for hooks that need to operate on another repository.
    result = subprocess.run(
        [git, "rev-parse", "--local-env-vars"],
        check=True,
        capture_output=True,
        text=True,
        timeout=DEFAULT_PROCESS_TIMEOUT_SECONDS,
    )
    return frozenset(result.stdout.splitlines())


@pytest.fixture
def isolated_git_environment(monkeypatch, git_local_environment_names):
    """Point temporary Git repositories at their own files, not a parent hook's."""
    # git -C <fixture> does not override repository selection injected by a hook.
    # Keep ordinary global/system config and configured hooks enabled.
    for name in tuple(os.environ):
        if (
            name in git_local_environment_names
            or name == "GIT_NAMESPACE"
            or name.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
        ):
            monkeypatch.delenv(name)


def _tail(stream, limit: int = 800) -> str:
    if stream is None:
        return "<none>"
    text = stream.decode("utf-8", "ignore") if isinstance(stream, bytes) else str(stream)
    return text[-limit:] or "<empty>"


def _diagnostic(command, timeout: float, expired: subprocess.TimeoutExpired) -> str:
    return (
        f"external process exceeded its {timeout:g}s deadline: {command!r}\n"
        f"captured stdout: {_tail(expired.stdout)}\n"
        f"captured stderr: {_tail(expired.stderr)}"
    )


class _BoundedWaitTimeout(subprocess.TimeoutExpired):
    """A wait that overran, described the way the ``run`` guard describes one.

    It stays a ``TimeoutExpired`` so the standard library keeps working: ``run``
    kills the child it started and re-raises, and the guard above then turns the
    whole thing into one explained failure instead of a stalled run.
    """

    def __init__(self, expired, command, timeout: float, step: str) -> None:
        super().__init__(command, timeout, output=expired.output, stderr=expired.stderr)
        self.step = step

    def __str__(self) -> str:
        return _diagnostic(self.cmd, self.timeout, self).replace(
            "external process exceeded", f"external process Popen.{self.step} exceeded", 1
        )


@pytest.fixture(autouse=True)
def bounded_external_processes(monkeypatch):
    """Give every external process a deadline and reap the children it leaves."""
    real_run = subprocess.run
    real_check_output = subprocess.check_output
    real_check_call = subprocess.check_call
    real_popen = subprocess.Popen
    children: list = []

    def with_deadline(kwargs: dict) -> dict:
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = DEFAULT_PROCESS_TIMEOUT_SECONDS
        return kwargs

    def guarded(call):
        def wrapper(*args, **kwargs):
            kwargs = with_deadline(kwargs)
            try:
                return call(*args, **kwargs)
            except subprocess.TimeoutExpired as expired:
                command = args[0] if args else kwargs.get("args")
                raise AssertionError(_diagnostic(command, kwargs["timeout"], expired)) from expired

        return wrapper

    class BoundedPopen(real_popen):
        """A child process whose blocking waits carry the same deadline as ``run``.

        ``Popen`` takes no deadline when it is constructed: the deadline belongs to
        the wait. Both blocking waits therefore supply one for a caller that forgot,
        and report it in the same words the ``run`` guard uses. Every child is also
        recorded, so the teardown below can kill one the test abandoned.
        """

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            children.append(self)

        def _deadline(self, timeout):
            return DEFAULT_PROCESS_TIMEOUT_SECONDS if timeout is None else timeout

        def wait(self, timeout=None):
            deadline = self._deadline(timeout)
            try:
                return super().wait(deadline)
            except subprocess.TimeoutExpired as expired:
                raise _BoundedWaitTimeout(expired, self.args, deadline, "wait") from expired

        def communicate(self, input=None, timeout=None):
            deadline = self._deadline(timeout)
            try:
                return super().communicate(input=input, timeout=deadline)
            except subprocess.TimeoutExpired as expired:
                raise _BoundedWaitTimeout(expired, self.args, deadline, "communicate") from expired

    monkeypatch.setattr(subprocess, "run", guarded(real_run))
    monkeypatch.setattr(subprocess, "check_output", guarded(real_check_output))
    monkeypatch.setattr(subprocess, "check_call", guarded(real_check_call))
    monkeypatch.setattr(subprocess, "Popen", BoundedPopen)
    try:
        yield
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                try:
                    child.wait(timeout=CHILD_REAP_TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:
                    pass
