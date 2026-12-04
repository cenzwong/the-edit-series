"""Small curses editor for current-session and persisted aliases."""

from __future__ import annotations

import curses

from aliasedit_cli.model import AliasModel, display_alias_value


class Cancelled(Exception):
    """The user left the editor without saving."""


def _prompt_line(stdscr, label: str, initial: str = "") -> str | None:
    height, width = stdscr.getmaxyx()
    if height < 4 or width < 24:
        return None
    value = initial
    y = height - 2
    curses.curs_set(1)
    try:
        while True:
            stdscr.move(y, 0)
            stdscr.clrtoeol()
            stdscr.addnstr(y, 0, label + display_alias_value(value, limit=width), width - 1)
            stdscr.move(y, min(width - 2, len(label) + len(value)))
            stdscr.refresh()
            key = stdscr.get_wch()
            if key in ("\n", "\r", curses.KEY_ENTER):
                return value
            if key == "\x1b":
                return None
            if key in ("\x7f", "\b", curses.KEY_BACKSPACE, 263):
                value = value[:-1]
            elif key == "\x15":
                value = ""
            elif isinstance(key, str) and len(key) == 1 and key.isprintable():
                value += key
    except curses.error:
        return None
    finally:
        curses.curs_set(0)


def _prompt_text(stdscr, label: str, initial: str = "") -> str | None:
    """Edit alias text; F2 accepts and Escape cancels."""
    height, width = stdscr.getmaxyx()
    if height < 7 or width < 24:
        return None
    lines = initial.split("\n")
    row, column = len(lines) - 1, len(lines[-1])
    curses.curs_set(1)
    try:
        while True:
            stdscr.erase()
            stdscr.addnstr(0, 0, label, width - 1, curses.A_BOLD)
            stdscr.addnstr(1, 0, "Enter inserts a newline · F2 saves · Esc cancels", width - 1)
            visible = max(1, height - 5)
            first_row = max(0, row - visible + 1)
            for screen_row, text_row in enumerate(
                range(first_row, min(len(lines), first_row + visible)), 3
            ):
                shown = display_alias_value(lines[text_row], limit=width - 1)
                stdscr.addnstr(screen_row, 0, shown, width - 1)
            cursor_row = min(height - 2, 3 + row - first_row)
            stdscr.move(cursor_row, min(column, width - 2))
            stdscr.refresh()
            key = stdscr.get_wch()
            if key == curses.KEY_F2:
                return "\n".join(lines)
            if key == "\x1b":
                return None
            if key in ("\n", "\r", curses.KEY_ENTER):
                tail = lines[row][column:]
                lines[row] = lines[row][:column]
                lines.insert(row + 1, tail)
                row += 1
                column = 0
            elif key in ("\x7f", "\b", curses.KEY_BACKSPACE, 263):
                if column:
                    lines[row] = lines[row][: column - 1] + lines[row][column:]
                    column -= 1
                elif row:
                    column = len(lines[row - 1])
                    lines[row - 1] += lines[row]
                    del lines[row]
                    row -= 1
            elif key == "\x15":
                lines[row] = ""
                column = 0
            elif key == curses.KEY_LEFT:
                if column:
                    column -= 1
                elif row:
                    row -= 1
                    column = len(lines[row])
            elif key == curses.KEY_RIGHT:
                if column < len(lines[row]):
                    column += 1
                elif row + 1 < len(lines):
                    row += 1
                    column = 0
            elif key == curses.KEY_UP and row:
                row -= 1
                column = min(column, len(lines[row]))
            elif key == curses.KEY_DOWN and row + 1 < len(lines):
                row += 1
                column = min(column, len(lines[row]))
            elif key == curses.KEY_HOME:
                column = 0
            elif key == curses.KEY_END:
                column = len(lines[row])
            elif key == curses.KEY_DC:
                if column < len(lines[row]):
                    lines[row] = lines[row][:column] + lines[row][column + 1 :]
                elif row + 1 < len(lines):
                    lines[row] += lines[row + 1]
                    del lines[row + 1]
            elif isinstance(key, str) and len(key) == 1 and key.isprintable():
                lines[row] = lines[row][:column] + key + lines[row][column:]
                column += 1
            elif key == "\t":
                lines[row] = lines[row][:column] + key + lines[row][column:]
                column += 1
    except curses.error:
        return None
    finally:
        curses.curs_set(0)


def _confirm(stdscr, message: str) -> bool:
    height, width = stdscr.getmaxyx()
    stdscr.move(max(0, height - 2), 0)
    stdscr.clrtoeol()
    stdscr.addnstr(max(0, height - 2), 0, f"{message} [y/N]", max(1, width - 1))
    stdscr.refresh()
    try:
        return stdscr.get_wch().lower() == "y"
    except (AttributeError, curses.error):
        return False


def edit(model: AliasModel, *, scope: str) -> AliasModel:
    """Return an edited copy; the caller previews and confirms the changes."""
    working = model.clone()
    selected = ""
    filter_text = ""
    message = "A add · E edit · U unset · / filter · S save · Q cancel"

    def draw(stdscr) -> AliasModel:
        nonlocal working, selected, filter_text, message
        curses.curs_set(0)
        while True:
            height, width = stdscr.getmaxyx()
            stdscr.erase()
            if height < 8 or width < 32:
                stdscr.addnstr(0, 0, "Terminal too small (need 32 columns × 8 rows).", width - 1)
                stdscr.refresh()
                if stdscr.get_wch() in ("q", "Q", "\x1b"):
                    raise Cancelled
                continue
            stdscr.addnstr(0, 0, f"AliasEdit · {scope.title()} Aliases", width - 1, curses.A_BOLD)
            stdscr.addnstr(0, max(0, width - 18), f"{len(working.names)} aliases", 17)
            stdscr.addnstr(1, 0, "─" * (width - 1), width - 1)
            list_top, footer = 2, height - 4
            visible = max(1, footer - list_top)
            names = [name for name in working.names if filter_text.casefold() in name.casefold()]
            if names and selected not in names:
                selected = names[0]
            elif not names:
                selected = ""
            selected_pos = names.index(selected) if selected else 0
            start = max(0, min(selected_pos - visible + 1, max(0, len(names) - visible)))
            for screen_row, name in enumerate(names[start : start + visible], list_top):
                value = working.get(name)
                assert value is not None
                safe_name = display_alias_value(name, limit=max(1, len(name) * 10 + 1))
                marker = "" if working.is_editable(name) else " [read-only]"
                shown_value = display_alias_value(value, limit=max(1, width - len(safe_name) - 16))
                shown = f"{safe_name}={shown_value}{marker}"
                if name == selected:
                    shown = "> " + shown
                    attr = curses.A_REVERSE
                else:
                    shown = "  " + shown
                    attr = 0
                stdscr.addnstr(screen_row, 0, shown, width - 1, attr)
            if not names:
                stdscr.addnstr(list_top, 0, "No matching aliases", width - 1, curses.A_DIM)
            stdscr.addnstr(footer, 0, "─" * (width - 1), width - 1)
            details = f"{len(working.changes())} pending change(s)"
            if filter_text:
                details += f" · filter: {display_alias_value(filter_text, limit=24)}"
            stdscr.addnstr(footer + 1, 0, details, width - 1)
            stdscr.addnstr(height - 1, 0, message, width - 1)
            stdscr.refresh()
            key = stdscr.get_wch()
            if key == curses.KEY_UP and names:
                selected = names[max(0, selected_pos - 1)]
            elif key == curses.KEY_DOWN and names:
                selected = names[min(len(names) - 1, selected_pos + 1)]
            elif key in ("a", "A"):
                name = _prompt_line(stdscr, "Alias name: ")
                if name is not None:
                    if not name or name in working.names:
                        message = "Enter a new alias name."
                    else:
                        value = _prompt_text(
                            stdscr, f"Set {name} (F2 saves; Enter inserts newline)"
                        )
                        if value is not None:
                            try:
                                working.set(name, value)
                                selected = name
                                message = f"Added {name}."
                            except ValueError as exc:
                                message = str(exc)
            elif key in ("e", "E") and selected:
                if not working.is_editable(selected):
                    message = working.reason(selected) or f"{selected} is read-only."
                    continue
                current = working.get(selected)
                assert current is not None
                safe_to_prefill = all(char.isprintable() or char in "\n\t" for char in current)
                initial = current if safe_to_prefill else ""
                prompt = f"Edit {selected} (F2 saves; Enter inserts newline)"
                if not safe_to_prefill:
                    prompt = (
                        f"Edit {selected}; current value has control characters (type replacement)"
                    )
                value = _prompt_text(stdscr, prompt, initial)
                if value is not None:
                    try:
                        working.set(selected, value)
                        message = f"Updated {selected}."
                    except ValueError as exc:
                        message = str(exc)
            elif key in ("u", "U") and selected:
                if not working.is_editable(selected):
                    message = working.reason(selected) or f"{selected} is read-only."
                elif _confirm(stdscr, f"Remove alias {selected}"):
                    removed = selected
                    working.unset(selected)
                    selected = ""
                    message = f"Removed {removed}."
            elif key == "/":
                value = _prompt_line(stdscr, "Filter: ", filter_text)
                if value is not None:
                    filter_text = value
            elif key in ("s", "S"):
                return working
            elif key in ("q", "Q", "\x1b"):
                raise Cancelled

    return curses.wrapper(draw)
