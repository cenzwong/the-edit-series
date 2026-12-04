from __future__ import annotations

import json

import pytest

from cronedit_cli import cli
from cronedit_cli.backend import ConcurrentCrontabError, CrontabSnapshot
from cronedit_cli.model import CronChange, CrontabDocument


class MemoryBackend:
    def __init__(self, snapshot: CrontabSnapshot) -> None:
        self.snapshot = snapshot
        self.writes: list[bytes] = []
        self.fail_install: Exception | None = None

    def read(self) -> CrontabSnapshot:
        return self.snapshot

    def install(self, expected: CrontabSnapshot, proposed: bytes) -> bool:
        assert expected == self.snapshot
        if self.fail_install is not None:
            raise self.fail_install
        self.writes.append(proposed)
        self.snapshot = CrontabSnapshot(proposed, True)
        return True


def test_list_json_labels_schedule_fields_and_current_user_scope(
    capsys: pytest.CaptureFixture,
) -> None:
    backend = MemoryBackend(CrontabSnapshot(b"*/5 2 * * 1-5 /usr/bin/backup\n", True))

    assert cli._list(backend, as_json=True, search="backup") == 0

    result = json.loads(capsys.readouterr().out)
    assert result["installed"] is True
    assert result["jobs"] == [
        {
            "line": 1,
            "schedule": "*/5 2 * * 1-5",
            "fields": {
                "minute": "*/5",
                "hour": "2",
                "day_of_month": "*",
                "month": "*",
                "day_of_week": "1-5",
            },
            "command": "/usr/bin/backup",
            "kind": "standard",
            "editable": True,
            "reason": "",
        }
    ]
    assert result["read_only_lines"] == []
    assert result["warnings"] == []


def test_list_shows_unrecognized_crontab_lines_as_read_only(capsys: pytest.CaptureFixture) -> None:
    backend = MemoryBackend(CrontabSnapshot(b"# keep\nMAILTO=ops@example.test\nodd line\n", True))

    assert cli._list(backend, as_json=False, search=None) == 0

    result = capsys.readouterr()
    assert "[read-only line 1: comment] # keep" in result.out
    assert "[read-only line 2: environment setting] MAILTO=ops@example.test" in result.out
    assert "[read-only line 3: unrecognized] odd line" in result.out
    assert "Unrecognized line 3" in result.err


def test_list_displays_missing_crontab_without_treating_it_as_an_error(
    capsys: pytest.CaptureFixture,
) -> None:
    backend = MemoryBackend(CrontabSnapshot(b"", False))

    assert cli._list(backend, as_json=False, search=None) == 0

    assert "No current-user crontab is installed." in capsys.readouterr().out


def test_cancelled_edit_does_not_call_native_install(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    backend = MemoryBackend(CrontabSnapshot(b"0 1 * * * /usr/bin/old\n", True))
    job = CrontabDocument.from_bytes(backend.snapshot.content).jobs()[0]
    monkeypatch.setattr(
        cli,
        "edit",
        lambda document: [CronChange(job.line_index, job.line, "0 2 * * * /usr/bin/new")],
    )
    monkeypatch.setattr(cli, "_confirm", lambda prompt: False)

    assert cli._edit(backend) == cli.EXIT_CANCELLED

    assert backend.writes == []
    assert "Cancelled" in capsys.readouterr().err


def test_confirmed_edit_installs_only_after_diff_preview(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    backend = MemoryBackend(CrontabSnapshot(b"0 1 * * * /usr/bin/old\n", True))
    job = CrontabDocument.from_bytes(backend.snapshot.content).jobs()[0]
    monkeypatch.setattr(
        cli,
        "edit",
        lambda document: [CronChange(job.line_index, job.line, "0 2 * * * /usr/bin/new")],
    )
    previews: list[str] = []

    def confirm(prompt: str) -> bool:
        previews.append(capsys.readouterr().err)
        return True

    monkeypatch.setattr(cli, "_confirm", confirm)

    assert cli._edit(backend) == 0

    assert "-0 1 * * * /usr/bin/old" in previews[0]
    assert "+0 2 * * * /usr/bin/new" in previews[0]
    assert backend.writes == [b"0 2 * * * /usr/bin/new\n"]


def test_changed_crontab_failure_is_reported_without_success_claim(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    backend = MemoryBackend(CrontabSnapshot(b"0 1 * * * /usr/bin/old\n", True))
    job = CrontabDocument.from_bytes(backend.snapshot.content).jobs()[0]
    backend.fail_install = ConcurrentCrontabError("changed while editing")
    monkeypatch.setattr(
        cli,
        "edit",
        lambda document: [CronChange(job.line_index, job.line, "0 2 * * * /usr/bin/new")],
    )
    monkeypatch.setattr(cli, "_confirm", lambda prompt: True)

    assert cli._edit(backend) == cli.EXIT_FAILURE

    result = capsys.readouterr()
    assert "changed while editing" in result.err
    assert "Updated" not in result.out
    assert backend.writes == []


def test_cli_has_no_path_override() -> None:
    args = cli.parser().parse_args(["list"])

    assert args.command == "list"
    assert not hasattr(args, "file")


def test_cli_refuses_crontab_operations_outside_linux(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setattr(cli.sys, "platform", "darwin")
    monkeypatch.setattr(
        cli,
        "CrontabBackend",
        lambda: pytest.fail("the native command must not be invoked outside Linux"),
    )

    assert cli.main(["list"]) == cli.EXIT_PLATFORM

    assert "Linux only" in capsys.readouterr().err
