"""Command-line interface for SSHEdit."""

from __future__ import annotations

import argparse
import curses
import difflib
import json
import sys
from pathlib import Path

from sshedit_cli import __version__
from sshedit_cli.model import ConfigBlock, SSHConfigDocument
from sshedit_cli.store import (
    ConcurrentUpdateError,
    ConfigSnapshot,
    read_config_snapshot,
    safe_write_config_file,
)
from sshedit_cli.terminal import safe_terminal
from sshedit_cli.tui import Cancelled, edit

DEFAULT_CONFIG_FILE = Path.home() / ".ssh" / "config"
EXIT_FAILURE = 1
EXIT_CANCELLED = 3
EXIT_TERMINAL = 4


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog="sshedit",
        description="Inspect and safely edit OpenSSH client host configuration.",
    )
    result.add_argument("--version", action="version", version=f"sshedit {__version__}")
    commands = result.add_subparsers(dest="command")
    list_cmd = commands.add_parser("list", help="list Host and Match sections without writing")
    list_cmd.add_argument("--search", metavar="TEXT", help="filter sections by text")
    list_cmd.add_argument("--json", action="store_true", help="write sections as JSON")
    show_cmd = commands.add_parser("show", help="display a complete section by its header line")
    show_cmd.add_argument(
        "--line", type=int, required=True, help="1-based Host or Match header line"
    )
    commands.add_parser("edit", help="stage, preview, and optionally save changes")
    return result


def _block_row(document: SSHConfigDocument, block: ConfigBlock) -> dict[str, object]:
    return {
        "line": block.line_number,
        "kind": block.kind,
        "patterns": list(block.patterns),
        "alias": block.alias,
        "editable": block.editable,
        "reason": block.reason,
        "text": "".join(line.render() for line in document.lines[block.start : block.end]),
    }


def _list(document: SSHConfigDocument, search: str | None, as_json: bool) -> int:
    blocks = document.search(search or "")
    rows = [_block_row(document, block) for block in blocks]
    if as_json:
        print(json.dumps(rows, ensure_ascii=True))
        return 0
    for row in rows:
        line = f"{row['line']:04d}  "
        if row["kind"] == "global":
            label = "Global directives"
        elif row["kind"] == "match":
            label = "Match " + " ".join(row["patterns"])
        else:
            label = "Host " + " ".join(row["patterns"])
        line += label
        if row["editable"]:
            line += "  [editable]"
        else:
            line += f"  [read-only: {row['reason']}]"
        print(safe_terminal(line))
    return 0


def _show(document: SSHConfigDocument, line_number: int) -> int:
    if line_number < 1:
        print("Line numbers start at 1.", file=sys.stderr)
        return EXIT_FAILURE
    try:
        block = document.stanza(line_number - 1)
    except ValueError as exc:
        print(safe_terminal(str(exc)), file=sys.stderr)
        return EXIT_FAILURE
    sys.stdout.write(
        safe_terminal(
            "".join(line.render() for line in document.lines[block.start : block.end]),
            preserve_newlines=True,
        )
    )
    return 0


def _confirm(message: str) -> bool:
    try:
        print(f"{safe_terminal(message)} [y/N] ", end="", file=sys.stderr, flush=True)
        with open("/dev/tty", encoding="utf-8") as tty:
            return tty.readline().strip().casefold() == "y"
    except (EOFError, KeyboardInterrupt, OSError):
        return False


def _show_preview(path: Path, before: bytes, after: bytes) -> None:
    old_text = before.decode("utf-8", errors="surrogateescape")
    new_text = after.decode("utf-8", errors="surrogateescape")
    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    diff = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=str(path),
            tofile=f"{path} (proposed)",
            n=max(len(old_lines), len(new_lines), 1),
        )
    )
    sys.stderr.writelines(safe_terminal(line, preserve_newlines=True) for line in diff)
    if diff and not diff[-1].endswith(("\n", "\r")):
        print(file=sys.stderr)


def _load(path: Path) -> tuple[ConfigSnapshot, SSHConfigDocument]:
    snapshot = read_config_snapshot(path)
    return snapshot, SSHConfigDocument.from_bytes(snapshot.content)


def _edit(path: Path) -> int:
    try:
        snapshot, document = _load(path)
    except (OSError, ValueError) as exc:
        print(
            f"Could not read SSH config {safe_terminal(str(path))}: {safe_terminal(str(exc))}",
            file=sys.stderr,
        )
        return EXIT_FAILURE

    try:
        proposed_document = edit(document)
    except Cancelled:
        print("Cancelled; SSH config was not changed.", file=sys.stderr)
        return EXIT_CANCELLED
    except KeyboardInterrupt:
        print("Interrupted; SSH config was not changed.", file=sys.stderr)
        return EXIT_CANCELLED
    except curses.error as exc:
        print(f"Terminal error: {safe_terminal(str(exc))}", file=sys.stderr)
        return EXIT_TERMINAL

    proposed = proposed_document.to_bytes()
    if proposed == snapshot.content:
        print("No staged changes.")
        return 0
    _show_preview(path, snapshot.content, proposed)
    if not _confirm("Apply this complete SSH config change?"):
        print("Cancelled; SSH config was not changed.", file=sys.stderr)
        return EXIT_CANCELLED
    try:
        changed = safe_write_config_file(path, snapshot, proposed)
    except (OSError, ValueError, ConcurrentUpdateError) as exc:
        print(
            f"Could not update SSH config {safe_terminal(str(path))}: {safe_terminal(str(exc))}",
            file=sys.stderr,
        )
        return EXIT_FAILURE
    print("SSH config updated." if changed else "No changes to save.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "list":
        try:
            _, document = _load(DEFAULT_CONFIG_FILE)
        except (OSError, ValueError) as exc:
            print(
                f"Could not read SSH config {safe_terminal(str(DEFAULT_CONFIG_FILE))}: "
                f"{safe_terminal(str(exc))}",
                file=sys.stderr,
            )
            return EXIT_FAILURE
        return _list(document, args.search, args.json)
    if args.command == "show":
        try:
            _, document = _load(DEFAULT_CONFIG_FILE)
        except (OSError, ValueError) as exc:
            print(
                f"Could not read SSH config {safe_terminal(str(DEFAULT_CONFIG_FILE))}: "
                f"{safe_terminal(str(exc))}",
                file=sys.stderr,
            )
            return EXIT_FAILURE
        return _show(document, args.line)
    return _edit(DEFAULT_CONFIG_FILE)


if __name__ == "__main__":
    raise SystemExit(main())
