"""Narrow adapter for the invoking user's native crontab command."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class CrontabCommandError(RuntimeError):
    """The native crontab command could not complete the requested operation."""


class ConcurrentCrontabError(RuntimeError):
    """The invoking user's crontab changed after it was reviewed."""


@dataclass(frozen=True)
class CrontabSnapshot:
    content: bytes
    installed: bool


_NO_CRONTAB = re.compile(r"(?:crontab:\s*)?no crontab for [^\s]+\Z")


class CrontabBackend:
    """Read and replace only the current user's crontab through its native CLI."""

    def __init__(
        self,
        executable: str | Path | None = None,
        *,
        environment: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> None:
        if executable is None:
            executable = shutil.which("crontab")
        self.executable = str(executable) if executable is not None else ""
        self.environment = environment or {}
        self.timeout = timeout

    def read(self) -> CrontabSnapshot:
        result = self._run(("-l",))
        if result.returncode == 0:
            if b"\0" in result.stdout:
                raise CrontabCommandError(
                    "The current crontab contains NUL and cannot be read safely."
                )
            return CrontabSnapshot(result.stdout, True)
        if (
            result.returncode == 1
            and not result.stdout
            and _NO_CRONTAB.fullmatch(_single_line(result.stderr))
        ):
            return CrontabSnapshot(b"", False)
        raise CrontabCommandError(_diagnostic("Could not read the current user's crontab", result))

    def install(self, expected: CrontabSnapshot, proposed: bytes) -> bool:
        if b"\0" in proposed:
            raise ValueError("A crontab cannot contain NUL bytes.")
        if proposed == expected.content and expected.installed:
            return False
        if proposed == expected.content and not expected.installed:
            return False

        current = self.read()
        if current != expected:
            raise ConcurrentCrontabError(
                "The current user's crontab changed while it was being edited; "
                "reload before saving."
            )

        result = self._run(("-",), input_bytes=proposed)
        if result.returncode != 0:
            raise CrontabCommandError(_diagnostic("Could not install the reviewed crontab", result))
        return True

    def _run(
        self, arguments: tuple[str, ...], *, input_bytes: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        if not self.executable:
            raise CrontabCommandError(
                "Could not find the `crontab` command on PATH; no native crontab was changed."
            )
        environment = os.environ.copy()
        environment.update(self.environment)
        environment["LC_ALL"] = "C"
        environment["NO_COLOR"] = "1"
        try:
            return subprocess.run(
                (self.executable, *arguments),
                input=input_bytes,
                stdin=subprocess.DEVNULL if input_bytes is None else None,
                capture_output=True,
                check=False,
                shell=False,
                env=environment,
                timeout=self.timeout,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise CrontabCommandError(f"Could not run the native crontab command: {exc}") from exc


def _single_line(content: bytes) -> str:
    text = content.decode("utf-8", errors="replace").strip()
    return text if "\n" not in text and "\r" not in text else ""


def _diagnostic(action: str, result: subprocess.CompletedProcess[bytes]) -> str:
    details = result.stderr or result.stdout
    text = details.decode("utf-8", errors="replace").strip()
    safe = "".join(char if char.isprintable() or char == "\t" else "?" for char in text)
    suffix = f": {safe[:1000]}" if safe else ""
    return f"{action} (exit {result.returncode}){suffix}. No privilege escalation was attempted."
