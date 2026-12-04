"""Scope-limited Git config commands and native config-file updates."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from gitedit_cli.model import (
    GitConfigChange,
    GitConfigEntry,
    key_is_include,
    key_is_sensitive,
    parse_config_list,
    validate_key,
    validate_value,
)
from gitedit_cli.store import (
    ConcurrentConfigError,
    FileSnapshot,
    commit_candidate,
    create_candidate,
    read_file_snapshot,
)


class GitCommandError(RuntimeError):
    """A scoped Git config operation could not complete."""


class GitConfigBackend:
    """Read only local/global config scopes and stage one native config update."""

    def __init__(
        self,
        cwd: str | Path | None = None,
        *,
        executable: str | Path | None = None,
        environment: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> None:
        if executable is None:
            executable = shutil.which("git")
        self.executable = str(executable) if executable is not None else ""
        self.cwd = Path(cwd or Path.cwd()).absolute()
        self.environment = environment or {}
        self.timeout = timeout

    def list(self, scope: str) -> list[GitConfigEntry]:
        self._validate_scope(scope)
        command_cwd = self._repository_root() if scope == "local" else self.cwd
        result = self._run(
            (
                "config",
                f"--{scope}",
                "--includes",
                "--show-origin",
                "--show-scope",
                "--null",
                "--list",
            ),
            cwd=command_cwd,
        )
        if result.returncode != 0:
            raise GitCommandError(_diagnostic(f"Could not list {scope} Git config", result))
        targets = self.target_paths(scope, command_cwd=command_cwd)
        try:
            return parse_config_list(
                result.stdout,
                expected_scope=scope,
                target_paths=targets,
                cwd=command_cwd,
            )
        except ValueError as exc:
            raise GitCommandError(f"Could not parse Git config output: {exc}") from exc

    def target_paths(self, scope: str, *, command_cwd: Path | None = None) -> set[Path]:
        self._validate_scope(scope)
        if scope == "local":
            root = command_cwd or self._repository_root()
            result = self._run(("rev-parse", "--git-path", "config"), cwd=root)
            if result.returncode != 0:
                raise GitCommandError(_diagnostic("Could not locate local Git config", result))
            path = Path(_stdout_line(result.stdout))
            if not path.is_absolute():
                path = root / path
            return {_absolute(path)}

        override = self._environment_value("GIT_CONFIG_GLOBAL")
        if override:
            return {self._resolve_environment_path(override)}
        return {self.default_target("global")}

    def default_target(self, scope: str) -> Path:
        self._validate_scope(scope)
        if scope == "local":
            return next(iter(self.target_paths("local")))
        override = self._environment_value("GIT_CONFIG_GLOBAL")
        if override:
            return self._resolve_environment_path(override)
        home = self._home_directory()
        home_config = home / ".gitconfig"
        xdg = self._environment_value("XDG_CONFIG_HOME")
        xdg_home = self._resolve_environment_path(xdg) if xdg else home / ".config"
        xdg_config = xdg_home / "git" / "config"
        if os.path.lexists(home_config):
            return _absolute(home_config)
        if os.path.lexists(xdg_config):
            return _absolute(xdg_config)
        return _absolute(home_config)

    def prepare_changes(
        self,
        target_path: Path,
        changes: list[GitConfigChange],
        expected: FileSnapshot,
    ) -> tuple[Path, bytes]:
        for change in changes:
            if change.target_path != target_path:
                raise ValueError("All staged changes must target the selected Git config file.")
            validate_key(change.key)
            if key_is_include(change.key):
                raise ValueError("Include directives are read-only in GitEdit.")
            if change.old_value is not None:
                if any(char in change.old_value for char in "\0\n\r"):
                    raise ValueError("Multiline or control-character settings are read-only.")
                if key_is_sensitive(change.key, change.old_value):
                    raise ValueError("Likely credential-bearing settings are read-only.")
            if change.new_value is not None:
                validate_value(change.key, change.new_value)
        candidate = create_candidate(target_path, expected)
        try:
            for change in changes:
                if change.new_value is None:
                    operation = ("--unset", change.key)
                elif change.old_value is None:
                    operation = ("--add", change.key, change.new_value)
                else:
                    operation = ("--replace-all", change.key, change.new_value)
                result = self._run(("config", "--file", str(candidate), *operation), cwd=self.cwd)
                if result.returncode != 0:
                    raise GitCommandError(
                        _diagnostic("Git rejected a proposed config change", result)
                    )
            proposed = read_file_snapshot(candidate).content
            return candidate, proposed
        except Exception:
            try:
                candidate.unlink()
            except FileNotFoundError:
                pass
            raise

    def commit_change(
        self,
        target_path: Path,
        expected: FileSnapshot,
        candidate: Path,
        proposed: bytes,
    ) -> bool:
        try:
            return commit_candidate(target_path, expected, candidate, proposed)
        except ConcurrentConfigError:
            try:
                candidate.unlink()
            except FileNotFoundError:
                pass
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            try:
                candidate.unlink()
            except FileNotFoundError:
                pass
            raise GitCommandError(f"Could not update Git config: {exc}") from exc

    def read_snapshot(self, target_path: Path) -> FileSnapshot:
        return read_file_snapshot(target_path)

    def _repository_root(self) -> Path:
        result = self._run(("rev-parse", "--show-toplevel"), cwd=self.cwd)
        if result.returncode != 0:
            raise GitCommandError("Local scope requires a Git working tree.")
        return Path(_stdout_line(result.stdout)).absolute()

    def _run(
        self,
        arguments: tuple[str, ...],
        *,
        cwd: Path,
    ) -> subprocess.CompletedProcess[bytes]:
        if not self.executable:
            raise GitCommandError("Could not find Git on PATH.")
        environment = os.environ.copy()
        environment.update(self.environment)
        for name in tuple(environment):
            if name in {
                "GIT_CONFIG",
                "GIT_CONFIG_COUNT",
                "GIT_CONFIG_PARAMETERS",
            } or name.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_", "GIT_TRACE")):
                environment.pop(name, None)
        for name in (
            "GIT_COMMON_DIR",
            "GIT_DIR",
            "GIT_INDEX_FILE",
            "GIT_WORK_TREE",
        ):
            environment.pop(name, None)
        environment["GIT_CONFIG_NOSYSTEM"] = "1"
        try:
            return subprocess.run(
                (self.executable, "-C", str(cwd), *arguments),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
                shell=False,
                env=environment,
                timeout=self.timeout,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise GitCommandError(f"Could not run Git: {exc}") from exc

    @staticmethod
    def _validate_scope(scope: str) -> None:
        if scope not in {"local", "global"}:
            raise ValueError("GitEdit supports local and global scopes only.")

    def _environment_value(self, name: str) -> str | None:
        if name in self.environment:
            return self.environment[name]
        return os.environ.get(name)

    def _home_directory(self) -> Path:
        value = self._environment_value("HOME")
        return Path(value).absolute() if value else Path.home()

    def _resolve_environment_path(self, value: str | Path) -> Path:
        raw = str(value)
        if raw == "~":
            path = self._home_directory()
        elif raw.startswith("~/"):
            path = self._home_directory() / raw[2:]
        else:
            path = Path(raw)
        return _absolute(path, base=self.cwd)


def _absolute(path: Path, *, base: Path | None = None) -> Path:
    return path if path.is_absolute() else (base or Path.cwd()) / path


def _stdout_text(data: bytes) -> str:
    return data.decode("utf-8", errors="surrogateescape")


def _stdout_line(data: bytes) -> str:
    text = _stdout_text(data)
    return text[:-1] if text.endswith("\n") else text


def _diagnostic(action: str, result: subprocess.CompletedProcess[bytes]) -> str:
    content = result.stderr or result.stdout
    text = _stdout_text(content).strip()
    safe = "".join(char if char.isprintable() or char == "\t" else "?" for char in text)
    suffix = f": {safe[:1000]}" if safe else ""
    return f"{action} (exit {result.returncode}){suffix}."
