"""Command-line interface for safe current-user crontab editing."""

from __future__ import annotations

import argparse
import curses
import difflib
import json
import sys

from cronedit_cli import __version__
from cronedit_cli.backend import (
    ConcurrentCrontabError,
    CrontabBackend,
    CrontabCommandError,
    CrontabSnapshot,
)
from cronedit_cli.model import CronChange, CronJob, CrontabDocument
from cronedit_cli.tui import Cancelled, edit

EXIT_FAILURE = 1
EXIT_CANCELLED = 3
EXIT_TERMINAL = 4
EXIT_PLATFORM = 5


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog="cronedit", description="Review and edit the current user's crontab."
    )
    result.add_argument("--version", action="version", version=f"cronedit {__version__}")
    commands = result.add_subparsers(dest="command")
    listing = commands.add_parser("list", help="list current-user jobs without running them")
    listing.add_argument("--search", help="search schedule and command text")
    listing.add_argument("--json", action="store_true", help="write JSON output")
    commands.add_parser("edit", help="interactively edit the current user's crontab")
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


def _matching_jobs(jobs: list[CronJob], search: str | None) -> list[CronJob]:
    needle = (search or "").casefold()
    return [job for job in jobs if needle in f"{job.schedule} {job.command}".casefold()]


def _list(backend: CrontabBackend, *, as_json: bool, search: str | None) -> int:
    try:
        snapshot = backend.read()
        document = CrontabDocument.from_bytes(snapshot.content)
    except (CrontabCommandError, ValueError) as exc:
        print(f"Could not inspect the current user's crontab: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    jobs = _matching_jobs(document.jobs(), search)
    needle = (search or "").casefold()
    read_only = [
        line
        for line in document.read_only_lines()
        if needle in f"{line.reason} {line.text}".casefold()
    ]
    warnings = document.warnings()
    if as_json:
        print(
            json.dumps(
                {
                    "installed": snapshot.installed,
                    "jobs": [
                        {
                            "line": job.line_index + 1,
                            "schedule": job.schedule,
                            "fields": job.labeled_fields,
                            "command": job.command,
                            "kind": job.kind,
                            "editable": job.editable,
                            "reason": job.reason,
                        }
                        for job in jobs
                    ],
                    "read_only_lines": [
                        {
                            "line": line.line_index + 1,
                            "text": line.text,
                            "reason": line.reason,
                        }
                        for line in read_only
                    ],
                    "warnings": warnings,
                },
                ensure_ascii=True,
            )
        )
        return 0

    if not snapshot.installed:
        print("No current-user crontab is installed.")
    for job in jobs:
        if job.kind == "standard":
            fields = " ".join(f"{name}={value}" for name, value in job.labeled_fields.items())
            label = f"{fields}  command={job.command}"
        else:
            label = f"{job.schedule}  {job.command}"
        if not job.editable:
            label = f"[read-only] {label}"
        print(_safe_terminal(label))
    for line in read_only:
        print(_safe_terminal(f"[read-only line {line.line_index + 1}: {line.reason}] {line.text}"))
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    return 0


def _confirm(prompt: str) -> bool:
    try:
        print(f"{prompt} [y/N] ", end="", file=sys.stderr, flush=True)
        with open("/dev/tty", encoding="utf-8") as tty:
            return tty.readline().strip().lower() == "y"
    except (EOFError, OSError, KeyboardInterrupt):
        return False


def _preview_diff(snapshot: CrontabSnapshot, proposed: bytes) -> None:
    old = snapshot.content.decode("utf-8", errors="surrogateescape")
    new = proposed.decode("utf-8", errors="surrogateescape")
    old_name = "current user's crontab" if snapshot.installed else "(no crontab installed)"
    diff = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=old_name,
        tofile="proposed current-user crontab",
    )
    print("".join(_safe_terminal(line) for line in diff), file=sys.stderr, end="")


def _edit(backend: CrontabBackend) -> int:
    try:
        snapshot = backend.read()
        document = CrontabDocument.from_bytes(snapshot.content)
        for warning in document.warnings():
            print(f"Warning: {warning}", file=sys.stderr)
        changes: list[CronChange] = edit(document)
    except Cancelled:
        print("Cancelled; the current crontab was not changed.", file=sys.stderr)
        return EXIT_CANCELLED
    except KeyboardInterrupt:
        print("Cancelled; the current crontab was not changed.", file=sys.stderr)
        return EXIT_CANCELLED
    except curses.error as exc:
        print(f"Terminal error: {exc}", file=sys.stderr)
        return EXIT_TERMINAL
    except OSError as exc:
        print(f"Terminal error: {exc}", file=sys.stderr)
        return EXIT_TERMINAL
    except (CrontabCommandError, ValueError) as exc:
        print(f"Could not edit the current user's crontab: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    if not changes:
        print("No changes.")
        return 0
    proposed_document = document.clone()
    try:
        proposed_document.apply_changes(changes)
    except ValueError as exc:
        print(f"Could not prepare the proposed crontab: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    proposed = proposed_document.to_bytes()
    _preview_diff(snapshot, proposed)
    if not _confirm("Install these changes in the current user's crontab?"):
        print("Cancelled; the current crontab was not changed.", file=sys.stderr)
        return EXIT_CANCELLED
    try:
        if backend.install(snapshot, proposed):
            print("Updated the current user's crontab.")
    except (ConcurrentCrontabError, CrontabCommandError, ValueError) as exc:
        print(f"Could not update the current user's crontab: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command in {"list", "edit"} and sys.platform != "linux":
        print(
            "CronEdit supports crontab operations on Linux only. "
            "On macOS, use launchd for new scheduled jobs.",
            file=sys.stderr,
        )
        return EXIT_PLATFORM
    if args.command == "list":
        return _list(CrontabBackend(), as_json=args.json, search=args.search)
    if args.command == "edit":
        return _edit(CrontabBackend())
    parser().print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
