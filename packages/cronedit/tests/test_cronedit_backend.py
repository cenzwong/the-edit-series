from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from cronedit_cli.backend import (
    ConcurrentCrontabError,
    CrontabBackend,
    CrontabCommandError,
    CrontabSnapshot,
)


@pytest.fixture
def fake_crontab(tmp_path: Path) -> tuple[CrontabBackend, Path, Path]:
    command_dir = tmp_path / "bin"
    command_dir.mkdir()
    executable = command_dir / "crontab"
    state = tmp_path / "current-crontab"
    log = tmp_path / "invocations.jsonl"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "args = sys.argv[1:]\n"
        "state = pathlib.Path(os.environ['CRONEDIT_TEST_STATE'])\n"
        "log = pathlib.Path(os.environ['CRONEDIT_TEST_LOG'])\n"
        "with log.open('a', encoding='utf-8') as stream:\n"
        "    stream.write(json.dumps(args) + '\\n')\n"
        "if args == ['-l']:\n"
        "    if os.environ.get('CRONEDIT_TEST_READ_ERROR'):\n"
        "        print('permission denied', file=sys.stderr)\n"
        "        raise SystemExit(1)\n"
        "    if state.exists():\n"
        "        sys.stdout.buffer.write(state.read_bytes())\n"
        "        raise SystemExit(0)\n"
        "    print('no crontab for cronedit-test', file=sys.stderr)\n"
        "    raise SystemExit(1)\n"
        "if args == ['-']:\n"
        "    if os.environ.get('CRONEDIT_TEST_WRITE_ERROR'):\n"
        "        print('installation refused', file=sys.stderr)\n"
        "        raise SystemExit(2)\n"
        "    state.write_bytes(sys.stdin.buffer.read())\n"
        "    raise SystemExit(0)\n"
        "print('unexpected arguments', file=sys.stderr)\n"
        "raise SystemExit(64)\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    backend = CrontabBackend(
        executable,
        environment={
            "CRONEDIT_TEST_STATE": str(state),
            "CRONEDIT_TEST_LOG": str(log),
        },
    )
    return backend, state, log


def _calls(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def test_reads_missing_user_crontab_only_from_recognized_native_result(
    fake_crontab: tuple[CrontabBackend, Path, Path],
) -> None:
    backend, _, _ = fake_crontab

    assert backend.read() == CrontabSnapshot(b"", False)


def test_arbitrary_read_failure_is_not_treated_as_an_empty_crontab(
    fake_crontab: tuple[CrontabBackend, Path, Path],
) -> None:
    backend, _, _ = fake_crontab
    backend.environment["CRONEDIT_TEST_READ_ERROR"] = "1"

    with pytest.raises(CrontabCommandError, match="permission denied"):
        backend.read()


def test_installs_reviewed_bytes_on_stdin_and_never_puts_job_text_in_arguments(
    fake_crontab: tuple[CrontabBackend, Path, Path],
) -> None:
    backend, state, log = fake_crontab
    snapshot = backend.read()
    proposed = b"0 1 * * * printf '%s' '$HOME'\n"

    assert backend.install(snapshot, proposed)

    assert state.read_bytes() == proposed
    assert _calls(log) == [["-l"], ["-l"], ["-"]]
    assert proposed.decode() not in log.read_text(encoding="utf-8")


def test_refuses_to_install_if_user_crontab_changed_after_review(
    fake_crontab: tuple[CrontabBackend, Path, Path],
) -> None:
    backend, state, log = fake_crontab
    state.write_bytes(b"0 1 * * * /usr/bin/original\n")
    snapshot = backend.read()
    state.write_bytes(b"0 2 * * * /usr/bin/changed\n")

    with pytest.raises(ConcurrentCrontabError, match="changed"):
        backend.install(snapshot, b"0 3 * * * /usr/bin/proposed\n")

    assert state.read_bytes() == b"0 2 * * * /usr/bin/changed\n"
    assert _calls(log) == [["-l"], ["-l"]]


def test_native_write_failure_does_not_replace_test_state(
    fake_crontab: tuple[CrontabBackend, Path, Path],
) -> None:
    backend, state, _ = fake_crontab
    original = b"0 1 * * * /usr/bin/original\n"
    state.write_bytes(original)
    snapshot = backend.read()
    backend.environment["CRONEDIT_TEST_WRITE_ERROR"] = "1"

    with pytest.raises(CrontabCommandError, match="installation refused"):
        backend.install(snapshot, b"0 2 * * * /usr/bin/proposed\n")

    assert state.read_bytes() == original


def test_missing_native_command_fails_without_invoking_anything() -> None:
    backend = CrontabBackend(executable="")

    with pytest.raises(CrontabCommandError, match="PATH"):
        backend.read()
