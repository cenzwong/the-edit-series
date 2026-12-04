"""Command-line interface for safe Bash and Zsh alias editing."""

from __future__ import annotations

import argparse
import curses
import difflib
import json
import os
import sys
from pathlib import Path

from aliasedit_cli import __version__
from aliasedit_cli.model import (
    AliasFileDocument,
    AliasModel,
    display_alias_value,
    parse_shell_alias_listing,
)
from aliasedit_cli.protocol import write_result
from aliasedit_cli.shell import (
    default_rc_file,
    find_executable,
    shell_function,
    update_integration_block,
)
from aliasedit_cli.store import read_file_snapshot, safe_write_file
from aliasedit_cli.tui import Cancelled, edit

EXIT_FAILURE = 1
EXIT_ARGUMENTS = 2
EXIT_CANCELLED = 3
EXIT_TERMINAL = 4
EXIT_CONFIG = 5


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog="aliasedit", description="Your shortcuts, under your control."
    )
    result.add_argument("--version", action="version", version=f"aliasedit {__version__}")
    commands = result.add_subparsers(dest="command")

    listing = commands.add_parser("list", help="list aliases in a selected scope")
    listing.add_argument("--scope", choices=("session", "config", "both"), default="config")
    listing.add_argument("--json", action="store_true", help="write aliases as JSON")
    listing.add_argument("--filter", help="search alias names")

    editing = commands.add_parser("edit", help="edit aliases in a selected scope")
    editing.add_argument("--scope", choices=("session", "config"), default="config")

    init = commands.add_parser("init", help="install shell integration")
    init.add_argument("--shell", choices=("bash", "zsh"))
    uninstall = commands.add_parser("uninstall", help="remove shell integration")
    uninstall.add_argument("--shell", choices=("bash", "zsh"))

    session_listing = commands.add_parser("__session_list", help=argparse.SUPPRESS)
    session_listing.add_argument("--scope", choices=("session", "both"), default="session")
    session_listing.add_argument("--json", action="store_true")
    session_listing.add_argument("--filter")
    commands.add_parser("__session_edit", help=argparse.SUPPRESS)
    return result


def _integrated_shell() -> str:
    shell = os.environ.get("ALIASEDIT_SHELL_INTEGRATION", "")
    return shell if shell in {"bash", "zsh"} else ""


def _configuration_path(shell: str) -> Path:
    configured_shell = _integrated_shell()
    configured_path = os.environ.get("ALIASEDIT_RC_FILE")
    if configured_shell == shell and configured_path:
        return Path(configured_path).expanduser()
    return default_rc_file(shell)


def _detect_shell() -> str:
    shell = Path(os.environ.get("SHELL", "")).name
    return shell if shell in {"bash", "zsh"} else ""


def _confirm(prompt: str) -> bool:
    try:
        print(f"{prompt} [y/N] ", end="", file=sys.stderr, flush=True)
        with open("/dev/tty", encoding="utf-8") as tty:
            return tty.readline().strip().lower() == "y"
    except (EOFError, OSError, KeyboardInterrupt):
        return False


def _terminal_safe(value: str) -> str:
    result: list[str] = []
    for char in value:
        if char == "\n":
            result.append(char)
        elif char == "\t":
            result.append("\\t")
        elif char == "\r":
            result.append("\\r")
        elif char.isprintable():
            result.append(char)
        else:
            codepoint = ord(char)
            if codepoint <= 0xFF:
                result.append(f"\\x{codepoint:02x}")
            elif codepoint <= 0xFFFF:
                result.append(f"\\u{codepoint:04x}")
            else:
                result.append(f"\\U{codepoint:08x}")
    return "".join(result)


def _show_rows(rows, *, as_json: bool, filter_text: str | None = None) -> int:
    return _show_entries([(None, row) for row in rows], as_json=as_json, filter_text=filter_text)


def _show_entries(entries, *, as_json: bool, filter_text: str | None = None) -> int:
    normalized_filter = (filter_text or "").casefold()
    selected = [(scope, row) for scope, row in entries if normalized_filter in row.name.casefold()]
    include_scope = any(scope is not None for scope, _ in selected)
    output = []
    for scope, row in selected:
        item = {
            "name": row.name,
            "value": row.value,
            "kind": row.kind,
            "editable": row.editable,
            "reason": row.reason,
        }
        if include_scope:
            item["scope"] = scope
        output.append(item)
    if as_json:
        print(json.dumps(output, ensure_ascii=True))
        return 0
    for scope, row in selected:
        name = display_alias_value(row.name, limit=max(1, len(row.name) * 10 + 1))
        value = display_alias_value(row.value, limit=max(1, len(row.value) * 10 + 1))
        label = f"{name}={value}"
        if scope is not None:
            label = f"[{scope}] {label}"
        if row.kind != "regular":
            label = f"[{row.kind}] {label}"
        if not row.editable:
            label = f"[read-only] {label}"
        print(label)
    return 0


def _list_config(*, as_json: bool, shell: str, filter_text: str | None = None) -> int:
    if shell not in {"bash", "zsh"}:
        print(
            "Could not detect Bash or Zsh. Specify a shell with the installed integration.",
            file=sys.stderr,
        )
        return EXIT_CONFIG
    path = _configuration_path(shell)
    try:
        snapshot = read_file_snapshot(path)
        document = AliasFileDocument.from_bytes(snapshot.content)
        rows = document.aliases()
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Could not inspect {path}: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    if not as_json:
        for warning in document.warnings():
            print(f"Warning: {warning}", file=sys.stderr)
    return _show_rows(rows, as_json=as_json, filter_text=filter_text)


def _read_session_aliases() -> list:
    try:
        return parse_shell_alias_listing(sys.stdin.buffer.read(), _integrated_shell())
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Could not read the current shell aliases: {exc}", file=sys.stderr)
        raise


def _list_session(*, as_json: bool, filter_text: str | None = None) -> int:
    try:
        rows = _read_session_aliases()
    except (OSError, UnicodeError, ValueError):
        return EXIT_CONFIG
    return _show_rows(rows, as_json=as_json, filter_text=filter_text)


def _install(args: argparse.Namespace) -> int:
    shell = args.shell or _integrated_shell() or _detect_shell()
    if shell not in {"bash", "zsh"}:
        print("Could not detect Bash or Zsh. Specify --shell bash|zsh.", file=sys.stderr)
        return EXIT_CONFIG
    executable = find_executable()
    if executable is None:
        print("Could not locate the aliasedit executable on PATH.", file=sys.stderr)
        return EXIT_CONFIG
    path = _configuration_path(shell)
    block = shell_function(shell, executable, path)
    try:
        snapshot = read_file_snapshot(path)
        before = snapshot.content.decode("utf-8", errors="surrogateescape")
        proposed = update_integration_block(before, block)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Could not inspect {path}: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    if proposed == before:
        print(f"AliasEdit integration is already installed in {path}.")
        return 0
    proposed_bytes = proposed.encode("utf-8", errors="surrogateescape")
    _preview_diff(path, snapshot.content, proposed_bytes)
    if not _confirm("Install or update this shell integration?"):
        print("Cancelled.", file=sys.stderr)
        return EXIT_CANCELLED
    try:
        safe_write_file(path, snapshot, proposed_bytes)
    except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
        print(f"Could not update {path}: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    print("AliasEdit integration installed. Start a new shell or source the file to activate it.")
    return 0


def _uninstall(args: argparse.Namespace) -> int:
    shell = args.shell or _integrated_shell() or _detect_shell()
    if shell not in {"bash", "zsh"}:
        print("Could not detect Bash or Zsh. Specify --shell bash|zsh.", file=sys.stderr)
        return EXIT_CONFIG
    path = _configuration_path(shell)
    try:
        snapshot = read_file_snapshot(path)
        before = snapshot.content.decode("utf-8", errors="surrogateescape")
        proposed = update_integration_block(before, None)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Could not inspect {path}: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    if proposed == before:
        print(f"No AliasEdit integration block found in {path}.")
        return 0
    _preview_diff(path, snapshot.content, proposed.encode("utf-8", errors="surrogateescape"))
    if not _confirm("Remove the AliasEdit shell integration?"):
        print("Cancelled.", file=sys.stderr)
        return EXIT_CANCELLED
    try:
        safe_write_file(path, snapshot, proposed.encode("utf-8", errors="surrogateescape"))
    except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
        print(f"Could not update {path}: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    print("AliasEdit integration removed. The function in this shell remains until it restarts.")
    return 0


def _preview_diff(path: Path, before: bytes, after: bytes) -> None:
    old_text = before.decode("utf-8", errors="surrogateescape")
    new_text = after.decode("utf-8", errors="surrogateescape")
    diff = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=str(path),
        tofile=f"{path} (proposed)",
    )
    print("".join(_terminal_safe(line) for line in diff), file=sys.stderr, end="")


def _edit_config() -> int:
    shell = _integrated_shell() or _detect_shell()
    if shell not in {"bash", "zsh"}:
        print(
            "Could not detect Bash or Zsh. Run 'aliasedit edit --scope config' from Bash or Zsh.",
            file=sys.stderr,
        )
        return EXIT_CONFIG
    path = _configuration_path(shell)
    try:
        snapshot = read_file_snapshot(path)
        document = AliasFileDocument.from_bytes(snapshot.content)
        for warning in document.warnings():
            print(f"Warning: {warning}", file=sys.stderr)
        edited = edit(AliasModel(document.aliases()), scope="config")
    except Cancelled:
        print("Cancelled.", file=sys.stderr)
        return EXIT_CANCELLED
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return EXIT_CANCELLED
    except curses.error as exc:
        print(f"Terminal error: {exc}", file=sys.stderr)
        return EXIT_TERMINAL
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Could not edit {path}: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    try:
        changes = edited.changes()
        if not changes:
            print("No changes.")
            return 0
        proposed = document.clone()
        proposed.apply_changes(changes)
        after = proposed.to_bytes()
        _preview_diff(path, snapshot.content, after)
        if not _confirm("Write these changes to the managed alias block?"):
            print("Cancelled.", file=sys.stderr)
            return EXIT_CANCELLED
        safe_write_file(path, snapshot, after)
    except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
        print(f"Could not update {path}: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    print(f"Updated aliases in {path}.")
    return 0


def _preview_session(changes) -> None:
    print(f"Current-shell alias update: {len(changes)} change(s)", file=sys.stderr)
    for change in changes:
        name = display_alias_value(change.name, limit=max(1, len(change.name) * 10 + 1))
        action = (
            "add"
            if change.old_value is None
            else "remove"
            if change.new_value is None
            else "update"
        )
        print(f"  {action}: {name}", file=sys.stderr)


def _session_list(args: argparse.Namespace) -> int:
    if not _integrated_shell():
        print("Current-session aliases require AliasEdit's shell integration.", file=sys.stderr)
        return EXIT_CONFIG
    if args.scope == "session":
        return _list_session(as_json=args.json, filter_text=args.filter)
    try:
        session_rows = _read_session_aliases()
        shell = _integrated_shell()
        path = _configuration_path(shell)
        snapshot = read_file_snapshot(path)
        document = AliasFileDocument.from_bytes(snapshot.content)
        for warning in document.warnings():
            print(f"Warning: {warning}", file=sys.stderr)
        config_rows = document.aliases()
    except (OSError, UnicodeError, ValueError):
        return EXIT_CONFIG
    entries = [("session", row) for row in session_rows]
    entries.extend(("config", row) for row in config_rows)
    return _show_entries(entries, as_json=args.json, filter_text=args.filter)


def _edit_on_tty(model: AliasModel) -> AliasModel:
    """Run curses on the controlling terminal while stdout carries shell data."""
    try:
        tty_fd = os.open("/dev/tty", os.O_RDWR)
    except OSError as exc:
        raise OSError("AliasEdit needs a controlling terminal.") from exc
    saved: list[int] = []
    try:
        saved.append(os.dup(0))
        saved.append(os.dup(1))
        os.dup2(tty_fd, 0)
        os.dup2(tty_fd, 1)
        return edit(model, scope="session")
    finally:
        restore_error: OSError | None = None
        for target_fd, saved_fd in enumerate(saved):
            try:
                os.dup2(saved_fd, target_fd)
            except OSError as exc:
                restore_error = exc
        for file_fd in (*saved, tty_fd):
            try:
                os.close(file_fd)
            except OSError as exc:
                restore_error = restore_error or exc
        if restore_error is not None:
            raise restore_error


def _session_edit() -> int:
    if not _integrated_shell():
        print(
            "Current-shell editing needs the AliasEdit shell function. Run 'aliasedit init'.",
            file=sys.stderr,
        )
        write_result([], EXIT_TERMINAL)
        return EXIT_TERMINAL
    try:
        rows = parse_shell_alias_listing(sys.stdin.buffer.read(), _integrated_shell())
        model = AliasModel(rows)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Could not read the current shell aliases: {exc}", file=sys.stderr)
        write_result([], EXIT_TERMINAL)
        return EXIT_TERMINAL
    try:
        edited = _edit_on_tty(model)
        changes = edited.changes()
    except Cancelled:
        write_result([], EXIT_CANCELLED)
        return EXIT_CANCELLED
    except KeyboardInterrupt:
        write_result([], EXIT_CANCELLED)
        return EXIT_CANCELLED
    except curses.error as exc:
        print(f"Terminal error: {exc}", file=sys.stderr)
        write_result([], EXIT_TERMINAL)
        return EXIT_TERMINAL
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Could not edit current shell aliases: {exc}", file=sys.stderr)
        write_result([], EXIT_TERMINAL)
        return EXIT_TERMINAL
    if changes:
        _preview_session(changes)
        if not _confirm("Apply these alias changes to the current shell?"):
            write_result([], EXIT_CANCELLED)
            return EXIT_CANCELLED
    try:
        write_result(changes, 0)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Could not return the alias update to the shell: {exc}", file=sys.stderr)
        return EXIT_TERMINAL
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "list":
        if args.scope in {"session", "both"}:
            print(
                "Use the installed shell function for current-session or combined alias listing.",
                file=sys.stderr,
            )
            return EXIT_CONFIG
        return _list_config(
            as_json=args.json,
            shell=_integrated_shell() or _detect_shell(),
            filter_text=args.filter,
        )
    if args.command == "edit":
        if args.scope == "session":
            print(
                "Use 'aliasedit edit --scope session' through the installed shell function.",
                file=sys.stderr,
            )
            return EXIT_CONFIG
        return _edit_config()
    if args.command == "init":
        return _install(args)
    if args.command == "uninstall":
        return _uninstall(args)
    if args.command == "__session_list":
        return _session_list(args)
    if args.command == "__session_edit":
        return _session_edit()
    parser().print_help()
    return EXIT_ARGUMENTS


if __name__ == "__main__":
    raise SystemExit(main())
