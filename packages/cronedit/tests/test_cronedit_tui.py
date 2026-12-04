from __future__ import annotations

import curses

import pytest

from cronedit_cli import tui
from cronedit_cli.model import CrontabDocument


class FakeWindow:
    def __init__(self, keys: list[int], input_lines: list[bytes] | None = None) -> None:
        self.keys = iter(keys)
        self.input_lines = iter(input_lines or [])
        self.rendered: list[str] = []

    def getmaxyx(self) -> tuple[int, int]:
        return 20, 100

    def erase(self) -> None:
        pass

    def addnstr(self, y: int, x: int, text: str, width: int, attr: int = 0) -> None:
        self.rendered.append(text[:width])

    def clrtoeol(self) -> None:
        pass

    def refresh(self) -> None:
        pass

    def getch(self) -> int:
        return next(self.keys)

    def getstr(self, y: int, x: int, width: int) -> bytes:
        return next(self.input_lines)


def _run_editor(
    monkeypatch: pytest.MonkeyPatch,
    document: CrontabDocument,
    keys: list[int],
    input_lines: list[bytes] | None = None,
) -> tuple[list, FakeWindow]:
    window = FakeWindow(keys, input_lines)
    monkeypatch.setattr(tui.curses, "wrapper", lambda callback, *args: callback(window, *args))
    monkeypatch.setattr(tui.curses, "echo", lambda: None)
    monkeypatch.setattr(tui.curses, "noecho", lambda: None)
    return tui.edit(document), window


def test_adds_job_as_staged_change_without_installing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = CrontabDocument.from_bytes(b"# keep\n")

    changes, _ = _run_editor(
        monkeypatch,
        document,
        [ord("a"), ord("s")],
        [b"@hourly", b"/usr/bin/refresh"],
    )

    assert [(change.line_index, change.new_line) for change in changes] == [
        (None, "@hourly /usr/bin/refresh")
    ]
    assert document.to_bytes() == b"# keep\n"


def test_edits_an_explicitly_selected_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = CrontabDocument.from_bytes(b"0 1 * * * /usr/bin/old\n")
    changes, _ = _run_editor(
        monkeypatch,
        document,
        [ord("e"), ord("s")],
        [b"0 2 * * *", b"/usr/bin/new"],
    )

    assert len(changes) == 1
    assert changes[0].old_line == "0 1 * * * /usr/bin/old"
    assert changes[0].new_line == "0 2 * * * /usr/bin/new"


def test_removes_an_explicitly_selected_job(monkeypatch: pytest.MonkeyPatch) -> None:
    document = CrontabDocument.from_bytes(b"0 1 * * * /usr/bin/old\n")
    changes, _ = _run_editor(monkeypatch, document, [ord("d"), ord("s")])

    assert len(changes) == 1
    assert changes[0].old_line == "0 1 * * * /usr/bin/old"
    assert changes[0].new_line is None


def test_shows_context_lines_as_read_only_and_cancel_discards_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = CrontabDocument.from_bytes(b"0 1 * * * /usr/bin/task\n# keep this note\n")
    window = FakeWindow([curses.KEY_DOWN, 10, ord("q")])
    monkeypatch.setattr(tui.curses, "wrapper", lambda callback, *args: callback(window, *args))

    with pytest.raises(tui.Cancelled):
        tui.edit(document)

    assert any("[read-only line 2: comment] # keep this note" in line for line in window.rendered)
    assert any("preserved unchanged" in line for line in window.rendered)
