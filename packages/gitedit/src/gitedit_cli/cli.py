"""Command-line interface for scoped Git config inspection and editing."""

from __future__ import annotations

import argparse
import curses
import difflib
import json
import re
import sys
from pathlib import Path

from gitedit_cli import __version__
from gitedit_cli.backend import (
    ConcurrentConfigError,
    GitCommandError,
    GitConfigBackend,
)
from gitedit_cli.model import GitConfigChange, GitConfigEntry, key_is_sensitive, safe_display_key
from gitedit_cli.store import FileSnapshot, remove_candidate
from gitedit_cli.tui import Cancelled, edit

EXIT_FAILURE = 1
EXIT_CANCELLED = 3
EXIT_TERMINAL = 4

_SECTION = re.compile(
    r'^\s*\[\s*([A-Za-z][A-Za-z0-9-]*)(?:\s+"((?:\\.|[^"])*)")?\s*\]\s*(?:[#;].*)?$'
)
_ASSIGNMENT = re.compile(
    r"^(?P<indent>\s*)(?P<name>[A-Za-z][A-Za-z0-9-]*)(?P<separator>\s*=\s*|\s+)(?P<value>.*)$"
)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog="gitedit",
        description="Inspect and safely edit local or global Git config.",
    )
    result.add_argument("--version", action="version", version=f"gitedit {__version__}")
    commands = result.add_subparsers(dest="command")
    listing = commands.add_parser("list", help="list settings in one Git config scope")
    listing.add_argument("--scope", required=True, choices=("local", "global"))
    listing.add_argument("--search", help="search keys, values, and read-only reasons")
    listing.add_argument("--json", action="store_true", help="write JSON output")
    editing = commands.add_parser("edit", help="interactively edit one Git config scope")
    editing.add_argument("--scope", required=True, choices=("local", "global"))
    return result


def _safe_terminal(text: str) -> str:
    visible = []
    for char in text:
        if char == "\n":
            visible.append(char)
        elif char == "\t":
            visible.append("\\t")
        elif char.isprintable():
            visible.append(char)
        else:
            codepoint = ord(char)
            visible.append(f"\\x{codepoint:02x}" if codepoint <= 0xFF else f"\\u{codepoint:04x}")
    return "".join(visible)


def _matches(entry: GitConfigEntry, search: str | None) -> bool:
    needle = (search or "").casefold()
    return (
        needle
        in (f"{entry.display_key} {entry.display_value} {entry.reason} {entry.origin}").casefold()
    )


def _list(backend: GitConfigBackend, scope: str, *, as_json: bool, search: str | None) -> int:
    try:
        entries = [entry for entry in backend.list(scope) if _matches(entry, search)]
    except (GitCommandError, ValueError, OSError) as exc:
        print(f"Could not inspect {scope} Git config: {_safe_terminal(str(exc))}", file=sys.stderr)
        return EXIT_FAILURE

    if as_json:
        print(
            json.dumps(
                {
                    "scope": scope,
                    "settings": [
                        {
                            "key": entry.display_key,
                            "value": entry.display_value,
                            "origin": entry.origin,
                            "editable": entry.editable,
                            "reason": entry.reason,
                            "redacted": entry.redacted,
                        }
                        for entry in entries
                    ],
                },
                ensure_ascii=True,
            )
        )
        return 0

    if not entries:
        print(f"No {scope} Git config settings found.")
    for entry in entries:
        marker = "[read-only] " if not entry.editable else ""
        print(_safe_terminal(f"{marker}{entry.display_key} = {entry.display_value}"))
        if not entry.editable and entry.reason:
            print(_safe_terminal(f"  reason: {entry.reason}"))
    return 0


def _confirm(prompt: str) -> bool:
    try:
        print(f"{prompt} [y/N] ", end="", file=sys.stderr, flush=True)
        with open("/dev/tty", encoding="utf-8") as tty:
            return tty.readline().strip().casefold() == "y"
    except (EOFError, OSError, KeyboardInterrupt):
        return False


def _quote_count(value: str) -> int:
    count = 0
    escaped = False
    for char in value:
        if char == '"' and not escaped:
            count += 1
        escaped = char == "\\" and not escaped
        if char != "\\":
            escaped = False
    return count


def _redact_config(data: bytes) -> str:
    """Hide values from common credential-bearing config keys in review output."""
    text = data.decode("utf-8", errors="surrogateescape")
    lines = text.splitlines(keepends=True)
    section = ""
    subsection = ""
    section_sensitive = False
    redact_continuation = False
    continuation_quote_parity = 0
    output: list[str] = []
    for line in lines:
        ending = "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""
        body = line[: -len(ending)] if ending else line
        if redact_continuation:
            output.append(f"    <redacted continuation>{ending}")
            continuation_quote_parity = (continuation_quote_parity + _quote_count(body)) % 2
            redact_continuation = bool(continuation_quote_parity) or body.rstrip().endswith("\\")
            continue

        match = _SECTION.fullmatch(body)
        if match:
            section, subsection = match.group(1), match.group(2) or ""
            section_sensitive = key_is_sensitive(f"{section}.{subsection}.value", "")
            if section_sensitive and subsection:
                output.append(f'[{section} "<redacted>"]{ending}')
            else:
                output.append(line)
            continue

        assignment = _ASSIGNMENT.fullmatch(body)
        if not assignment:
            if re.search(
                r"(?i)(password|passwd|token|secret|api[_-]?key|authorization)", body
            ) or re.search(r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s]*@", body):
                output.append(f"<redacted comment or unsupported line>{ending}")
            else:
                output.append(line)
            continue

        key = f"{section}.{assignment.group('name')}" if section else assignment.group("name")
        value = assignment.group("value")
        if section_sensitive or key_is_sensitive(key, value):
            prefix = (
                assignment.group("indent")
                + assignment.group("name")
                + assignment.group("separator")
            )
            output.append(f"{prefix}<redacted>{ending}")
            continuation_quote_parity = _quote_count(value) % 2
            redact_continuation = bool(continuation_quote_parity) or value.rstrip().endswith("\\")
        else:
            output.append(line)
    return "".join(output)


def _display_value(key: str, value: str | None) -> str:
    if value is None:
        return "<removed>"
    return "<redacted>" if key_is_sensitive(key, value) else _safe_terminal(value)


def _preview_diff(
    target: Path, snapshot: FileSnapshot, proposed: bytes, changes: list[GitConfigChange]
) -> None:
    print("Proposed settings:", file=sys.stderr)
    for change in changes:
        if change.old_value is None:
            action = "add"
        elif change.new_value is None:
            action = "remove"
        else:
            action = "update"
        print(
            _safe_terminal(
                f"  {action} {safe_display_key(change.key)}: "
                f"{_display_value(change.key, change.old_value)}"
                f" -> {_display_value(change.key, change.new_value)}"
            ),
            file=sys.stderr,
        )
    old = _redact_config(snapshot.content).splitlines(keepends=True)
    new = _redact_config(proposed).splitlines(keepends=True)
    diff = difflib.unified_diff(
        old,
        new,
        fromfile=str(target) if snapshot.metadata else "(new Git config file)",
        tofile=f"proposed {target}",
    )
    print("Full config diff (recognized credential values redacted):", file=sys.stderr)
    print("".join(_safe_terminal(line) for line in diff), file=sys.stderr, end="")


def _edit(backend: GitConfigBackend, scope: str) -> int:
    try:
        target = backend.default_target(scope)
        snapshot = backend.read_snapshot(target)
        entries = backend.list(scope)
        if backend.read_snapshot(target) != snapshot:
            raise ConcurrentConfigError("Git config changed while it was being inspected; retry.")
    except (GitCommandError, ConcurrentConfigError, ValueError, OSError) as exc:
        print(f"Could not inspect {scope} Git config: {_safe_terminal(str(exc))}", file=sys.stderr)
        return EXIT_FAILURE

    try:
        changes = edit(entries, target)
    except Cancelled:
        print("Cancelled; Git config was not changed.", file=sys.stderr)
        return EXIT_CANCELLED
    except KeyboardInterrupt:
        print("Cancelled; Git config was not changed.", file=sys.stderr)
        return EXIT_CANCELLED
    except curses.error as exc:
        print(f"Terminal error: {_safe_terminal(str(exc))}", file=sys.stderr)
        return EXIT_TERMINAL
    except OSError as exc:
        print(f"Terminal error: {_safe_terminal(str(exc))}", file=sys.stderr)
        return EXIT_TERMINAL

    if not changes:
        print("No changes.")
        return 0

    candidate = None
    try:
        candidate, proposed = backend.prepare_changes(target, changes, snapshot)
        _preview_diff(target, snapshot, proposed, changes)
        if not _confirm(f"Save these changes to {scope} Git config at {target}?"):
            print("Cancelled; Git config was not changed.", file=sys.stderr)
            return EXIT_CANCELLED
        if backend.commit_change(target, snapshot, candidate, proposed):
            candidate = None
            print(f"Updated {scope} Git config at {target}.")
        else:
            candidate = None
            print("No file changes.")
    except (GitCommandError, ConcurrentConfigError, ValueError, OSError) as exc:
        print(f"Could not update {scope} Git config: {_safe_terminal(str(exc))}", file=sys.stderr)
        return EXIT_FAILURE
    finally:
        if candidate is not None:
            remove_candidate(candidate)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "list":
        return _list(
            GitConfigBackend(),
            args.scope,
            as_json=args.json,
            search=args.search,
        )
    if args.command == "edit":
        return _edit(GitConfigBackend(), args.scope)
    parser().print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
