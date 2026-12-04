"""Small curses editor for explicit crontab job entries."""

from __future__ import annotations

import curses
from dataclasses import dataclass

from cronedit_cli.model import (
    CronChange,
    CronJob,
    CrontabDocument,
    ReadOnlyLine,
    render_job,
)


class Cancelled(Exception):
    """The user discarded the staged crontab changes."""


@dataclass
class _Draft:
    original: CronJob | None
    schedule: str
    command: str
    removed: bool = False

    @classmethod
    def from_job(cls, job: CronJob) -> _Draft:
        return cls(job, job.schedule, job.command)

    def change(self) -> CronChange | None:
        if self.original is None:
            if self.removed:
                return None
            return CronChange(None, None, render_job(self.schedule, self.command))
        if self.removed:
            return CronChange(self.original.line_index, self.original.line, None)
        if (self.schedule, self.command) == (self.original.schedule, self.original.command):
            return None
        return CronChange(
            self.original.line_index,
            self.original.line,
            render_job(self.schedule, self.command),
        )


def _safe(text: str) -> str:
    result = []
    for char in text:
        if char.isprintable():
            result.append(char)
        elif char == "\t":
            result.append("\\t")
        else:
            result.append(f"\\x{ord(char):02x}" if ord(char) <= 0xFF else f"\\u{ord(char):04x}")
    return "".join(result)


def _put(window, y: int, x: int, text: str, width: int, attr: int = 0) -> None:
    height, _ = window.getmaxyx()
    if 0 <= y < height and width > 0:
        try:
            window.addnstr(y, x, _safe(text), width, attr)
        except curses.error:
            pass


def _prompt(window, prompt: str, default: str | None = None) -> str:
    height, width = window.getmaxyx()
    if height < 1 or width < 1:
        return ""
    shown = prompt if default is None else f"{prompt} [{_safe(default)}]"
    _put(window, height - 1, 0, shown, width - 1, curses.A_REVERSE)
    window.clrtoeol()
    window.refresh()
    curses.echo()
    try:
        raw = window.getstr(height - 1, min(len(shown), width - 1), max(1, min(4096, width * 8)))
    finally:
        curses.noecho()
    value = raw.decode("utf-8", errors="surrogateescape").rstrip("\r\n")
    return default if default is not None and not value else value


def _visible_items(
    drafts: list[_Draft], read_only: list[ReadOnlyLine], filter_text: str
) -> list[tuple[str, int]]:
    needle = filter_text.casefold()
    result = [
        ("job", index)
        for index, draft in enumerate(drafts)
        if not draft.removed and needle in f"{draft.schedule} {draft.command}".casefold()
    ]
    result.extend(
        ("read-only", index)
        for index, line in enumerate(read_only)
        if needle in f"{line.reason} {line.text}".casefold()
    )
    return result


def _draw(window, drafts: list[_Draft], read_only: list[ReadOnlyLine]) -> list[CronChange]:
    selected = 0
    scroll = 0
    filter_text = ""
    message = "A add | E edit | D stage remove | / search | S review | Q cancel | ? help"
    while True:
        window.erase()
        height, width = window.getmaxyx()
        visible = _visible_items(drafts, read_only, filter_text)
        _put(window, 0, 0, "CronEdit — current user's crontab", width - 1, curses.A_BOLD)
        if filter_text:
            _put(window, 1, 0, f"Search: {filter_text}", width - 1)
        if visible:
            selected %= len(visible)
            body_rows = max(1, height - 4)
            if selected < scroll:
                scroll = selected
            elif selected >= scroll + body_rows:
                scroll = selected - body_rows + 1
            for row, (kind, item_index) in enumerate(visible[scroll : scroll + body_rows], start=2):
                if kind == "job":
                    draft = drafts[item_index]
                    marker = "!" if draft.original and not draft.original.editable else " "
                    display = f"{marker} {draft.schedule}  {draft.command}"
                else:
                    line = read_only[item_index]
                    display = f"[read-only line {line.line_index + 1}: {line.reason}] {line.text}"
                attr = curses.A_REVERSE if visible[selected] == (kind, item_index) else 0
                _put(window, row, 0, display, width - 1, attr)
        else:
            _put(window, 2, 0, "No matching jobs. Press A to add one.", width - 1)
        _put(window, max(0, height - 2), 0, message, width - 1)
        window.refresh()
        key = window.getch()
        if key in {curses.KEY_UP, ord("k")} and visible:
            selected = (selected - 1) % len(visible)
            message = ""
        elif key in {curses.KEY_DOWN, ord("j")} and visible:
            selected = (selected + 1) % len(visible)
            message = ""
        elif key == ord("/"):
            filter_text = _prompt(window, "Filter jobs:")
            selected = 0
            message = ""
        elif key == ord("c"):
            filter_text = ""
            selected = 0
            message = "Search cleared."
        elif key in {ord("a"), ord("A")}:
            schedule = _prompt(window, "Schedule (five fields or @hourly):")
            command = _prompt(window, "Command:")
            try:
                render_job(schedule, command)
            except ValueError as exc:
                message = str(exc)
            else:
                drafts.append(_Draft(None, schedule.strip(), command))
                visible = _visible_items(drafts, read_only, filter_text)
                new_item = ("job", len(drafts) - 1)
                if new_item in visible:
                    selected = visible.index(new_item)
                message = "Job staged. Review the full diff before installing."
        elif key in {ord("e"), ord("E")} and visible:
            kind, item_index = visible[selected]
            if kind != "job":
                message = "This crontab line is read-only and will be preserved."
                continue
            draft = drafts[item_index]
            if draft.original is not None and not draft.original.editable:
                message = draft.original.reason
                continue
            schedule = _prompt(window, "Schedule:", draft.schedule)
            command = _prompt(window, "Command:", draft.command)
            try:
                render_job(schedule, command)
            except ValueError as exc:
                message = str(exc)
            else:
                draft.schedule = schedule.strip()
                draft.command = command
                message = "Job staged. Review the full diff before installing."
        elif key in {ord("d"), ord("D")} and visible:
            kind, item_index = visible[selected]
            if kind != "job":
                message = "This crontab line is read-only and will be preserved."
                continue
            draft = drafts[item_index]
            if draft.original is not None and not draft.original.editable:
                message = draft.original.reason
                continue
            if draft.original is None:
                drafts.remove(draft)
            else:
                draft.removed = True
            selected = max(0, selected - 1)
            message = "Removal staged. Review the full diff before installing."
        elif key in {ord("s"), ord("S")}:
            return [change for draft in drafts if (change := draft.change()) is not None]
        elif key in {ord("q"), ord("Q"), 27}:
            raise Cancelled
        elif key in {ord("?"), curses.KEY_F1}:
            message = "A add | E edit | D remove | / filter | C clear | S save | Q cancel"
        elif key in {10, 13, curses.KEY_ENTER} and visible:
            kind, item_index = visible[selected]
            if kind == "job":
                draft = drafts[item_index]
                detail = (
                    draft.original.reason
                    if draft.original
                    else "New job; not installed until review."
                )
            else:
                line = read_only[item_index]
                detail = f"Line {line.line_index + 1}: {line.reason}; preserved unchanged."
            _put(window, max(0, height - 3), 0, detail, width - 1)
            window.refresh()


def edit(document: CrontabDocument) -> list[CronChange]:
    """Open the editor and return staged changes without writing anything."""
    drafts = [_Draft.from_job(job) for job in document.jobs()]
    return curses.wrapper(_draw, drafts, document.read_only_lines())
