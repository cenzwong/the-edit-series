import os
import shutil
import subprocess
from pathlib import Path

import pytest

from gitedit_cli.backend import ConcurrentConfigError, GitConfigBackend
from gitedit_cli.model import GitConfigChange

GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="Git executable is required")


def _environment(home: Path, xdg: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(xdg),
        "GIT_CONFIG_NOSYSTEM": "1",
        "LC_ALL": "C",
    }


def _git(cwd: Path, environment: dict[str, str], *args: str) -> bytes:
    completed = subprocess.run(
        [str(GIT), "-C", str(cwd), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        shell=False,
        env=environment,
        timeout=10,
    )
    assert completed.returncode == 0, completed.stderr.decode(errors="replace")
    return completed.stdout


def _repo(tmp_path: Path, environment: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, environment, "-c", "init.defaultBranch=main", "init", "-q")
    (repo / ".git").chmod(0o755)
    return repo


def test_local_listing_marks_included_config_read_only(tmp_path: Path) -> None:
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    home.mkdir()
    xdg.mkdir()
    environment = _environment(home, xdg)
    repo = _repo(tmp_path, environment)
    included = tmp_path / "included.config"
    included.write_text("[user]\n\temail = included@example.test\n")
    _git(repo, environment, "config", "--local", "include.path", str(included))
    _git(repo, environment, "config", "--local", "user.name", "Local User")
    backend = GitConfigBackend(repo, environment=environment)

    entries = backend.list("local")
    by_key = {entry.key: entry for entry in entries}

    assert by_key["user.name"].editable
    assert by_key["user.email"].value == "included@example.test"
    assert not by_key["user.email"].editable
    assert "included" in by_key["user.email"].reason
    assert not by_key["include.path"].editable


def test_global_scope_uses_home_config_when_both_global_files_exist(tmp_path: Path) -> None:
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    home.mkdir()
    (xdg / "git").mkdir(parents=True)
    environment = _environment(home, xdg)
    (xdg / "git" / "config").write_text("[user]\n\temail = xdg@example.test\n")
    home_config = home / ".gitconfig"
    home_config.write_text("[user]\n\tname = Global User\n")
    backend = GitConfigBackend(tmp_path, environment=environment)

    entries = backend.list("global")
    by_key = {entry.key: entry for entry in entries}

    assert by_key["user.name"].editable
    assert "user.email" not in by_key
    assert backend.default_target("global") == home_config
    assert backend.target_paths("global") == {home_config}


def test_global_scope_uses_xdg_config_when_home_config_is_absent(tmp_path: Path) -> None:
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    home.mkdir()
    xdg_config = xdg / "git" / "config"
    xdg_config.parent.mkdir(parents=True)
    xdg_config.write_text("[user]\n\temail = xdg@example.test\n")
    backend = GitConfigBackend(tmp_path, environment=_environment(home, xdg))

    entries = backend.list("global")

    assert entries[0].key == "user.email"
    assert entries[0].editable
    assert backend.default_target("global") == xdg_config


def test_global_xdg_target_is_updated_without_creating_home_gitconfig(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    home.chmod(0o700)
    xdg = tmp_path / "xdg"
    xdg_config = xdg / "git" / "config"
    xdg_config.parent.mkdir(parents=True)
    xdg.chmod(0o700)
    xdg_config.parent.chmod(0o700)
    xdg_config.write_text("[user]\n\temail = old@example.test\n")
    backend = GitConfigBackend(tmp_path, environment=_environment(home, xdg))
    snapshot = backend.read_snapshot(xdg_config)
    change = GitConfigChange("user.email", "old@example.test", "new@example.test", xdg_config)

    candidate, proposed = backend.prepare_changes(xdg_config, [change], snapshot)
    assert backend.commit_change(xdg_config, snapshot, candidate, proposed)

    assert b"new@example.test" in xdg_config.read_bytes()
    assert not (home / ".gitconfig").exists()


def test_global_override_and_relative_path_are_resolved_from_backend_cwd(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "work"
    repo.mkdir()
    override = repo / "custom.gitconfig"
    override.write_text("[user]\n\tname = Relative Override\n")
    environment = _environment(home, tmp_path / "xdg") | {"GIT_CONFIG_GLOBAL": "custom.gitconfig"}
    backend = GitConfigBackend(repo, environment=environment)

    assert backend.default_target("global") == repo / "custom.gitconfig"
    assert backend.target_paths("global") == {override}
    assert backend.list("global")[0].key == "user.name"


def test_command_scope_environment_injection_is_ignored(tmp_path: Path) -> None:
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    home.mkdir()
    xdg.mkdir()
    environment = _environment(home, xdg) | {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "user.name",
        "GIT_CONFIG_VALUE_0": "Injected User",
    }
    repo = _repo(tmp_path, environment)
    backend = GitConfigBackend(repo, environment=environment)

    assert "user.name" not in {entry.key for entry in backend.list("local")}


def test_git_trace_environment_cannot_write_outside_the_selected_config(tmp_path: Path) -> None:
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    home.mkdir()
    xdg.mkdir()
    environment = _environment(home, xdg) | {"GIT_TRACE": str(tmp_path / "trace.log")}
    repo = _repo(tmp_path, _environment(home, xdg))
    backend = GitConfigBackend(repo, environment=environment)

    backend.list("local")

    assert not (tmp_path / "trace.log").exists()


def test_prepare_and_commit_multiple_local_changes(tmp_path: Path) -> None:
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    home.mkdir()
    xdg.mkdir()
    environment = _environment(home, xdg)
    repo = _repo(tmp_path, environment)
    target = repo / ".git" / "config"
    _git(repo, environment, "config", "--local", "user.name", "Before")
    backend = GitConfigBackend(repo, environment=environment)
    snapshot = backend.read_snapshot(target)
    changes = [
        GitConfigChange("user.name", "Before", "After", target),
        GitConfigChange("user.email", None, "after@example.test", target),
    ]

    candidate, proposed = backend.prepare_changes(target, changes, snapshot)

    assert target.read_bytes() == snapshot.content
    assert candidate.read_bytes() == proposed
    assert b"After" in proposed and b"after@example.test" in proposed
    assert backend.commit_change(target, snapshot, candidate, proposed)
    assert b"After" in target.read_bytes()
    assert b"after@example.test" in target.read_bytes()


def test_commit_refuses_concurrent_change_and_removes_candidate(tmp_path: Path) -> None:
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    home.mkdir()
    xdg.mkdir()
    environment = _environment(home, xdg)
    repo = _repo(tmp_path, environment)
    target = repo / ".git" / "config"
    _git(repo, environment, "config", "--local", "user.name", "Before")
    backend = GitConfigBackend(repo, environment=environment)
    snapshot = backend.read_snapshot(target)
    changes = [GitConfigChange("user.name", "Before", "Proposed", target)]
    candidate, proposed = backend.prepare_changes(target, changes, snapshot)
    _git(repo, environment, "config", "--local", "user.name", "Concurrent")

    with pytest.raises(ConcurrentConfigError):
        backend.commit_change(target, snapshot, candidate, proposed)

    assert b"Concurrent" in target.read_bytes()
    assert not candidate.exists()
