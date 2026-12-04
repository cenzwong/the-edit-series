"""Small curses interface for staging scoped Git config changes."""

from __future__ import annotations

import curses
from dataclasses import dataclass

from gitedit_cli.model import (
    GitConfigChange,
    GitConfigEntry,
    key_identity,
    validate_key,
    validate_value,
)


class Cancelled(Exception):
    """The user discarded staged Git config changes."""


@dataclass
class _Draft:
    entry: GitConfigEntry
    value: str
    removed: bool = False


def _safe(text: str) -> str:
    output = []
    for char in text:
        if char.isprintable():
            output.append(char)
        elif char == "\t":
            output.append("\\t")
        else:
            output.append(f"\\x{ord(char):02x}" if ord(char) <= 0xFF else f"\\u{ord(char):04x}")
    return "".join(output)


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


def _changes(drafts: list[_Draft], target_path) -> list[GitConfigChange]:
    changes = []
    for draft in drafts:
        is_new = not draft.entry.scope
        if is_new and draft.removed:
            continue
        if is_new:
            changes.append(GitConfigChange(draft.entry.key, None, draft.value, target_path))
        elif draft.removed:
            changes.append(GitConfigChange(draft.entry.key, draft.entry.value, None, target_path))
        elif draft.value != draft.entry.value:
            changes.append(
                GitConfigChange(draft.entry.key, draft.entry.value, draft.value, target_path)
            )
    return changes


def _matches_filter(draft: _Draft, needle: str) -> bool:
    content = f"{draft.entry.display_key} {draft.value} {draft.entry.reason}".casefold()
    return needle in content


def _draw(window, entries: list[GitConfigEntry], target_path) -> list[GitConfigChange]:
    drafts = [_Draft(entry, entry.value) for entry in entries]
    existing_keys = {key_identity(entry.key) for entry in entries}
    selected = 0
    scroll = 0
    filter_text = ""
    message = "A add | E edit | D stage remove | / search | S review | Q cancel | ? help"
    while True:
        window.erase()
        height, width = window.getmaxyx()
        active = [index for index, draft in enumerate(drafts) if not draft.removed]
        needle = filter_text.casefold()
        visible = [index for index in active if _matches_filter(drafts[index], needle)]
        _put(window, 0, 0, "GitEdit — selected Git configuration", width - 1, curses.A_BOLD)
        if filter_text:
            _put(window, 1, 0, f"Search: {filter_text}", width - 1)
        if visible:
            selected %= len(visible)
            body_rows = max(1, height - 4)
            if selected < scroll:
                scroll = selected
            elif selected >= scroll + body_rows:
                scroll = selected - body_rows + 1
            for row, index in enumerate(visible[scroll : scroll + body_rows], start=2):
                draft = drafts[index]
                entry = draft.entry
                marker = "! " if not entry.editable else "  "
                display = f"{marker}{entry.display_key} = {entry.display_value}"
                attr = curses.A_REVERSE if visible[selected] == index else 0
                _put(window, row, 0, display, width - 1, attr)
        else:
            _put(window, 2, 0, "No matching settings. Press A to add one.", width - 1)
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
            filter_text = _prompt(window, "Filter settings:")
            selected = 0
            message = ""
        elif key == ord("c"):
            filter_text = ""
            selected = 0
            message = "Search cleared."
        elif key in {ord("a"), ord("A")}:
            config_key = _prompt(window, "New Git config key:").strip()
            try:
                validate_key(config_key)
                if key_identity(config_key) in existing_keys:
                    raise ValueError("That key already exists in the selected scope.")
                value = validate_value(config_key, _prompt(window, "Value:"))
            except ValueError as exc:
                message = str(exc)
            else:
                entry = GitConfigEntry(
                    config_key,
                    "",
                    "",
                    "",
                    target_path,
                )
                drafts.append(_Draft(entry, value))
                existing_keys.add(key_identity(config_key))
                message = "Setting staged. Review the full diff before saving."
        elif key in {ord("e"), ord("E")} and visible:
            draft = drafts[visible[selected]]
            if not draft.entry.editable:
                message = draft.entry.reason or "This setting is read-only."
                continue
            value = _prompt(window, "Value:", draft.value)
            try:
                draft.value = validate_value(draft.entry.key, value)
            except ValueError as exc:
                message = str(exc)
            else:
                message = "Change staged. Review the full diff before saving."
        elif key in {ord("d"), ord("D")} and visible:
            draft = drafts[visible[selected]]
            if not draft.entry.editable:
                message = draft.entry.reason or "This setting is read-only."
                continue
            draft.removed = True
            selected = max(0, selected - 1)
            message = "Removal staged. Review the full diff before saving."
        elif key in {ord("s"), ord("S")}:
            return _changes(drafts, target_path)
        elif key in {ord("q"), ord("Q"), 27}:
            raise Cancelled
        elif key in {ord("?"), curses.KEY_F1}:
            message = "A add | E edit | D remove | / filter | C clear | S review | Q cancel"
        elif key in {10, 13, curses.KEY_ENTER} and visible:
            entry = drafts[visible[selected]].entry
            message = entry.reason if not entry.editable else "Direct selected-scope setting."


def edit(entries: list[GitConfigEntry], target_path) -> list[GitConfigChange]:
    """Run the curses editor and return proposed changes without writing config."""
    return curses.wrapper(_draw, entries, target_path)
