from __future__ import annotations

import fcntl
import os
import stat

import pytest

from aliasedit_cli.store import ConcurrentUpdateError, read_file_snapshot, safe_write_file


def test_create_uses_private_mode_and_in_place_update_preserves_inode_and_mode(tmp_path) -> None:
    created = tmp_path / ".bashrc"
    empty = read_file_snapshot(created)

    assert safe_write_file(created, empty, b"# managed\n") is True
    assert stat.S_IMODE(created.stat().st_mode) == 0o600

    created.chmod(0o640)
    snapshot = read_file_snapshot(created)
    inode = created.stat().st_ino
    assert safe_write_file(created, snapshot, b"# updated\n") is True
    assert stat.S_IMODE(created.stat().st_mode) == 0o640
    assert created.stat().st_ino == inode
    assert created.read_bytes() == b"# updated\n"
    assert not list(tmp_path.glob(".*.aliasedit-*"))


def test_concurrent_file_change_is_refused(tmp_path) -> None:
    path = tmp_path / ".zshrc"
    path.write_bytes(b"before\n")
    snapshot = read_file_snapshot(path)
    path.write_bytes(b"changed elsewhere\n")

    with pytest.raises(ConcurrentUpdateError, match="changed"):
        safe_write_file(path, snapshot, b"proposed\n")


def test_startup_file_appearing_after_read_is_not_overwritten(tmp_path) -> None:
    path = tmp_path / ".bashrc"
    snapshot = read_file_snapshot(path)
    path.write_bytes(b"created by another process\n")

    with pytest.raises(ConcurrentUpdateError, match="appeared"):
        safe_write_file(path, snapshot, b"proposed\n")

    assert path.read_bytes() == b"created by another process\n"


def test_symlink_and_hard_link_targets_are_refused(tmp_path) -> None:
    target = tmp_path / "target"
    target.write_bytes(b"config\n")
    symlink = tmp_path / "symlink"
    symlink.symlink_to(target)
    with pytest.raises(ValueError, match="symbolic-link"):
        read_file_snapshot(symlink)

    hard_link = tmp_path / "hard-link"
    os.link(target, hard_link)
    with pytest.raises(ValueError, match="hard links"):
        read_file_snapshot(target)


def test_read_only_mode_bits_are_respected_even_when_tests_run_as_root(tmp_path) -> None:
    path = tmp_path / ".bashrc"
    path.write_bytes(b"unchanged\n")
    path.chmod(0o400)
    snapshot = read_file_snapshot(path)

    with pytest.raises(PermissionError, match="no write permission bits"):
        safe_write_file(path, snapshot, b"changed\n")


def test_write_failure_rolls_back_from_memory_without_a_temporary_file(
    tmp_path, monkeypatch
) -> None:
    path = tmp_path / ".bashrc"
    original = b"# existing aliases\n" + b"alias keep='old value'\n"
    path.write_bytes(original)
    snapshot = read_file_snapshot(path)
    real_write = os.write
    calls = 0

    def fail_once_after_partial_write(fd, content):
        nonlocal calls
        calls += 1
        if calls == 1:
            return real_write(fd, content[:8])
        if calls == 2:
            raise OSError("simulated write failure")
        return real_write(fd, content)

    monkeypatch.setattr(os, "write", fail_once_after_partial_write)

    with pytest.raises(OSError, match="simulated write failure"):
        safe_write_file(path, snapshot, b"# new aliases\nalias keep='new value'\n")

    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".*.aliasedit-*"))


def test_keyboard_interrupt_during_write_rolls_back_from_memory(tmp_path, monkeypatch) -> None:
    path = tmp_path / ".bashrc"
    original = b"# existing aliases\nalias keep='old value'\n"
    path.write_bytes(original)
    snapshot = read_file_snapshot(path)
    real_write = os.write
    calls = 0

    def interrupt_once_after_partial_write(fd, content):
        nonlocal calls
        calls += 1
        if calls == 1:
            return real_write(fd, content[:8])
        if calls == 2:
            raise KeyboardInterrupt
        return real_write(fd, content)

    monkeypatch.setattr(os, "write", interrupt_once_after_partial_write)

    with pytest.raises(KeyboardInterrupt):
        safe_write_file(path, snapshot, b"# new aliases\nalias keep='new value'\n")

    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".*.aliasedit-*"))


def test_keyboard_interrupt_while_creating_file_removes_partial_target(
    tmp_path, monkeypatch
) -> None:
    path = tmp_path / ".zshrc"
    snapshot = read_file_snapshot(path)
    real_write = os.write
    calls = 0

    def interrupt_once_after_partial_write(fd, content):
        nonlocal calls
        calls += 1
        if calls == 1:
            return real_write(fd, content[:4])
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "write", interrupt_once_after_partial_write)

    with pytest.raises(KeyboardInterrupt):
        safe_write_file(path, snapshot, b"# managed aliases\n")

    assert not path.exists()


def test_locked_startup_file_is_not_modified(tmp_path) -> None:
    path = tmp_path / ".zshrc"
    original = b"alias keep='original'\n"
    path.write_bytes(original)
    snapshot = read_file_snapshot(path)
    lock_fd = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        with pytest.raises(ConcurrentUpdateError, match="locked"):
            safe_write_file(path, snapshot, b"alias keep='updated'\n")
    finally:
        os.close(lock_fd)

    assert path.read_bytes() == original
