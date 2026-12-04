import os
from pathlib import Path

import pytest

from gitedit_cli.store import (
    ConcurrentConfigError,
    commit_candidate,
    create_candidate,
    read_file_snapshot,
)


def test_read_only_config_can_be_snapshotted(tmp_path: Path) -> None:
    target = tmp_path / "config"
    target.write_text("[user]\n\tname = Alice\n")
    target.chmod(0o400)

    snapshot = read_file_snapshot(target)

    assert snapshot.content == b"[user]\n\tname = Alice\n"


def test_candidate_is_private_and_commit_preserves_file_mode(tmp_path: Path) -> None:
    target = tmp_path / "config"
    target.write_text("[user]\n\tname = Alice\n")
    target.chmod(0o640)
    snapshot = read_file_snapshot(target)

    candidate = create_candidate(target, snapshot)
    assert candidate.parent == target.parent
    assert candidate.stat().st_mode & 0o777 == 0o600
    candidate.write_bytes(b"[user]\n\tname = Bob\n")

    assert commit_candidate(target, snapshot, candidate, b"[user]\n\tname = Bob\n")
    assert target.read_bytes() == b"[user]\n\tname = Bob\n"
    assert target.stat().st_mode & 0o777 == 0o640
    assert not candidate.exists()


def test_missing_target_is_created_with_private_permissions(tmp_path: Path) -> None:
    target = tmp_path / "config"
    snapshot = read_file_snapshot(target)
    candidate = create_candidate(target, snapshot)
    candidate.write_bytes(b"[user]\n\tname = Alice\n")

    assert commit_candidate(target, snapshot, candidate, b"[user]\n\tname = Alice\n")
    assert target.read_bytes() == b"[user]\n\tname = Alice\n"
    assert target.stat().st_mode & 0o777 == 0o600


def test_changed_target_rejects_candidate_without_overwriting_change(tmp_path: Path) -> None:
    target = tmp_path / "config"
    target.write_text("[user]\n\tname = Alice\n")
    snapshot = read_file_snapshot(target)
    candidate = create_candidate(target, snapshot)
    candidate.write_bytes(b"[user]\n\tname = Bob\n")
    target.write_text("[user]\n\tname = Carol\n")

    with pytest.raises(ConcurrentConfigError):
        commit_candidate(target, snapshot, candidate, b"[user]\n\tname = Bob\n")

    assert target.read_text() == "[user]\n\tname = Carol\n"
    candidate.unlink()


def test_read_refuses_symlinks_and_hardlinks(tmp_path: Path) -> None:
    original = tmp_path / "original"
    original.write_text("[user]\nname = Alice\n")
    symlink = tmp_path / "symlink"
    symlink.symlink_to(original)
    hardlink = tmp_path / "hardlink"
    os.link(original, hardlink)

    with pytest.raises(ValueError, match="symbolic-link"):
        read_file_snapshot(symlink)
    with pytest.raises(ValueError, match="hard links"):
        read_file_snapshot(hardlink)


def test_stale_snapshot_does_not_leave_candidate_file(tmp_path: Path) -> None:
    target = tmp_path / "config"
    target.write_text("[user]\nname = Alice\n")
    snapshot = read_file_snapshot(target)
    target.write_text("[user]\nname = Bob\n")

    with pytest.raises(ConcurrentConfigError):
        create_candidate(target, snapshot)

    assert not list(tmp_path.glob(".gitedit-*"))


def test_read_only_access_allows_shared_parent_but_editing_refuses_it(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o775)
    target = shared / "config"
    target.write_text("[user]\nname = Alice\n")

    snapshot = read_file_snapshot(target)

    with pytest.raises(PermissionError, match="directory"):
        create_candidate(target, snapshot)
