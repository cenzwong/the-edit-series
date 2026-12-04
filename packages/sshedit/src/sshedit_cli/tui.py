"""Small curses editor for staged SSH client config changes."""

from __future__ import annotations

import curses

from sshedit_cli.model import ConfigBlock, ConfigLine, SSHConfigDocument
from sshedit_cli.terminal import safe_terminal


class Cancelled(Exception):
    """The user chose not to continue editing."""


def _prompt(stdscr, label: str, initial: str = "") -> str | None:
    height, width = stdscr.getmaxyx()
    if height < 4 or width < 24:
        return None
    y = height - 2
    value = initial
    curses.curs_set(1)
    try:
        while True:
            stdscr.move(y, 0)
            stdscr.clrtoeol()
            shown = safe_terminal(label + value)
            stdscr.addnstr(y, 0, shown, max(1, width - 1))
            stdscr.move(y, min(width - 2, len(shown)))
            stdscr.refresh()
            key = stdscr.get_wch()
            if key in ("\n", "\r", curses.KEY_ENTER):
                return value
            if key in ("\x1b",):
                return None
            if key in ("\x7f", "\b", curses.KEY_BACKSPACE, 263):
                value = value[:-1]
            elif isinstance(key, str) and len(key) == 1 and key.isprintable():
                value += key
    except curses.error:
        return None
    finally:
        curses.curs_set(0)


def _confirm(stdscr, message: str) -> bool:
    height, width = stdscr.getmaxyx()
    y = max(0, height - 2)
    stdscr.move(y, 0)
    stdscr.clrtoeol()
    stdscr.addnstr(y, 0, f"{safe_terminal(message)} [y/N]", max(1, width - 1))
    stdscr.refresh()
    return stdscr.getkey().lower() == "y"


def _block_label(document: SSHConfigDocument, block: ConfigBlock) -> str:
    if block.kind == "global":
        label = "Global options"
    elif block.kind == "match":
        label = "Match " + " ".join(block.patterns)
    else:
        label = "Host " + " ".join(block.patterns)
    if block.editable:
        return safe_terminal(f"{block.line_number:04d}  {label}")
    return safe_terminal(f"{block.line_number:04d}  {label}  [read-only]")


def _directive_label(index: int, line: ConfigLine) -> str:
    value = f"{line.keyword} {line.value}".rstrip()
    if line.normalized_keyword == "include":
        value += "  [protected]"
    return safe_terminal(f"{index + 1:04d}  {value}")


def _edit_options(stdscr, document: SSHConfigDocument, header_index: int) -> str:
    selected_line: int | None = None
    message = "A add option  E edit value  D remove option  B back"
    while True:
        block = document.stanza(header_index)
        rows = document.directives(header_index)
        height, width = stdscr.getmaxyx()
        stdscr.erase()
        if height < 8 or width < 36:
            stdscr.addnstr(0, 0, "Terminal too small (need 36 columns × 8 rows).", width - 1)
            stdscr.refresh()
            if stdscr.getkey().casefold() in {"b", "q", "\x1b"}:
                return message
            continue

        title = safe_terminal(f"SSHEdit · Host {block.alias} · options")
        stdscr.addnstr(0, 0, title, width - 1, curses.A_BOLD)
        stdscr.addnstr(1, 0, "─" * (width - 1), width - 1)
        list_top, footer = 2, height - 3
        visible = max(1, footer - list_top)
        if rows and selected_line not in [index for index, _ in rows]:
            selected_line = rows[0][0]
        if not rows:
            selected_line = None
        selected_pos = next(
            (position for position, (index, _) in enumerate(rows) if index == selected_line), 0
        )
        start = max(0, min(selected_pos - visible + 1, max(0, len(rows) - visible)))
        for row, (line_index, line) in enumerate(rows[start : start + visible], list_top):
            style = curses.A_REVERSE if line_index == selected_line else curses.A_NORMAL
            if line.normalized_keyword == "include":
                style |= curses.A_DIM
            stdscr.addnstr(row, 0, _directive_label(line_index, line), width - 1, style)
        if not rows:
            stdscr.addnstr(list_top, 0, "No options in this Host stanza", width - 1, curses.A_DIM)
        stdscr.addnstr(footer, 0, "─" * (width - 1), width - 1)
        stdscr.addnstr(height - 1, 0, safe_terminal(message), width - 1)
        stdscr.refresh()
        key = stdscr.getkey()

        if key == "KEY_UP" and rows:
            selected_line = rows[max(0, selected_pos - 1)][0]
        elif key == "KEY_DOWN" and rows:
            selected_line = rows[min(len(rows) - 1, selected_pos + 1)][0]
        elif key in ("a", "A"):
            keyword = _prompt(stdscr, "SSH option name: ")
            if keyword is None:
                message = "Add cancelled."
                continue
            value = _prompt(stdscr, "Option value: ")
            if value is None:
                message = "Add cancelled."
                continue
            try:
                selected_line = document.add_directive(header_index, keyword, value)
                message = f"Added {keyword}."
            except ValueError as exc:
                message = str(exc)
        elif key in ("e", "E"):
            selected = next(((index, line) for index, line in rows if index == selected_line), None)
            if selected is None:
                message = "Select an SSH option to edit."
            elif selected[1].normalized_keyword == "include":
                message = "Include directives are protected and stay unchanged."
            else:
                value = _prompt(stdscr, f"{selected[1].keyword} value: ", selected[1].value)
                if value is not None:
                    try:
                        document.edit_directive(header_index, selected[0], value)
                        message = f"Updated {selected[1].keyword}."
                    except ValueError as exc:
                        message = str(exc)
        elif key in ("d", "D"):
            selected = next(((index, line) for index, line in rows if index == selected_line), None)
            if selected is None:
                message = "Select an SSH option to remove."
            elif selected[1].normalized_keyword == "include":
                message = "Include directives are protected and stay unchanged."
            else:
                document.remove_directive(header_index, selected[0])
                selected_line = None
                message = "Removed the selected option."
        elif key in ("b", "B", "\x1b"):
            return message
        elif key == "?":
            message = "Arrows select · A add · E edit value · D remove · B back"


def edit(document: SSHConfigDocument) -> SSHConfigDocument:
    """Return a staged document; the caller owns preview and final confirmation."""
    working = document.clone()
    blocks = working.blocks()
    selected = next((block.header_index for block in blocks if block.editable), None)
    filter_text = ""
    message = (
        "↑↓ select  A add Host  E edit options  R rename  D remove  / search  "
        "S preview/save  Q cancel"
    )

    def draw(stdscr) -> SSHConfigDocument:
        nonlocal working, selected, filter_text, message
        curses.curs_set(0)
        while True:
            height, width = stdscr.getmaxyx()
            stdscr.erase()
            if height < 8 or width < 36:
                stdscr.addnstr(0, 0, "Terminal too small (need 36 columns × 8 rows).", width - 1)
                stdscr.refresh()
                if stdscr.getkey().casefold() in {"q", "\x1b"}:
                    raise Cancelled
                continue

            stdscr.addnstr(0, 0, "SSHEdit · SSH Client Config Editor", width - 1, curses.A_BOLD)
            stdscr.addnstr(0, max(0, width - 18), f"{len(working.lines)} lines", 17)
            stdscr.addnstr(1, 0, "─" * (width - 1), width - 1)
            list_top, footer = 2, height - 4
            visible = max(1, footer - list_top)
            rows = working.search(filter_text)
            selected_block = next((block for block in rows if block.header_index == selected), None)
            if rows and selected_block is None:
                selected_block = rows[0]
                selected = selected_block.header_index
            if not rows:
                selected = None
            selected_pos = next(
                (position for position, block in enumerate(rows) if block.header_index == selected),
                0,
            )
            start = max(0, min(selected_pos - visible + 1, max(0, len(rows) - visible)))
            for row, block in enumerate(rows[start : start + visible], list_top):
                label = _block_label(working, block)
                style = curses.A_REVERSE if block.header_index == selected else curses.A_NORMAL
                if not block.editable:
                    style |= curses.A_DIM
                stdscr.addnstr(row, 0, label, width - 1, style)
            if not rows:
                stdscr.addnstr(list_top, 0, "No matching sections", width - 1, curses.A_DIM)
            stdscr.addnstr(footer, 0, "─" * (width - 1), width - 1)
            stdscr.addnstr(
                footer + 1,
                0,
                safe_terminal(
                    f"{len(working.duplicate_aliases())} duplicate exact alias(es)"
                    + (f" · search: {filter_text}" if filter_text else "")
                ),
                width - 1,
            )
            stdscr.addnstr(height - 1, 0, safe_terminal(message), width - 1)
            stdscr.refresh()
            key = stdscr.getkey()

            if key == "KEY_UP" and rows:
                selected = rows[max(0, selected_pos - 1)].header_index
            elif key == "KEY_DOWN" and rows:
                selected = rows[min(len(rows) - 1, selected_pos + 1)].header_index
            elif key in ("a", "A"):
                alias = _prompt(stdscr, "New Host alias: ")
                if alias is not None:
                    try:
                        selected = working.add_host(alias)
                        filter_text = ""
                        message = f"Added Host {alias}; use E to add its options."
                    except ValueError as exc:
                        message = str(exc)
            elif key in ("e", "E"):
                block = next(
                    (item for item in working.blocks() if item.header_index == selected), None
                )
                if block is None or not block.editable:
                    message = "Select an editable single-alias Host stanza."
                else:
                    message = _edit_options(stdscr, working, block.header_index or 0)
            elif key in ("r", "R"):
                block = next(
                    (item for item in working.blocks() if item.header_index == selected), None
                )
                if block is None or not block.editable:
                    message = "Select an editable single-alias Host stanza."
                else:
                    alias = _prompt(stdscr, "New Host alias: ", block.alias or "")
                    if alias is not None:
                        try:
                            working.rename_host(block.header_index or 0, alias)
                            filter_text = ""
                            message = f"Renamed Host to {alias}."
                        except ValueError as exc:
                            message = str(exc)
            elif key in ("d", "D"):
                block = next(
                    (item for item in working.blocks() if item.header_index == selected), None
                )
                if block is None or not block.editable:
                    message = "Select an editable single-alias Host stanza."
                elif _confirm(stdscr, f"Remove the complete Host {block.alias} stanza?"):
                    try:
                        working.remove_host(block.header_index or 0)
                        selected = None
                        message = f"Removed Host {block.alias}."
                    except ValueError as exc:
                        message = str(exc)
            elif key == "/":
                value = _prompt(stdscr, "Search SSH config: ", filter_text)
                if value is not None:
                    filter_text = value
                    message = f"Showing sections matching {filter_text!r}."
            elif key in ("c", "C"):
                filter_text = ""
                message = "Search cleared."
            elif key in ("s", "S"):
                return working
            elif key == "?":
                message = (
                    "Arrows select · A add Host · E options · R rename · D remove stanza · "
                    "/ search · C clear · S preview/save · Q cancel"
                )
            elif key in ("q", "Q", "\x1b"):
                if working.to_bytes() == document.to_bytes() or _confirm(
                    stdscr, "Discard staged changes?"
                ):
                    raise Cancelled

    return curses.wrapper(draw)
