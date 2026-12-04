import os
import stat

import pytest

from sshedit_cli.store import (
    ConcurrentUpdateError,
    read_config_file,
    read_config_snapshot,
    safe_write_config_file,
)


def _file(tmp_path, name: str = "config", content: bytes = b"Host work\n  User deploy\n"):
    path = tmp_path / name
    path.write_bytes(content)
    path.chmod(0o640)
    return path


def test_read_and_atomic_update_preserve_owner_and_mode(tmp_path) -> None:
    path = _file(tmp_path)
    original_stat = path.stat()
    before = read_config_snapshot(path)

    assert read_config_file(path) == before.content
    assert safe_write_config_file(path, before, b"Host work\n  User release\n")

    updated_stat = path.stat()
    assert path.read_bytes() == b"Host work\n  User release\n"
    assert (updated_stat.st_uid, updated_stat.st_gid) == (
        original_stat.st_uid,
        original_stat.st_gid,
    )
    assert stat.S_IMODE(updated_stat.st_mode) == stat.S_IMODE(original_stat.st_mode)
    assert not list(tmp_path.glob(".config.sshedit-*"))


def test_new_config_is_created_with_private_mode(tmp_path) -> None:
    path = tmp_path / "config"
    before = read_config_snapshot(path)

    assert before == read_config_snapshot(path)
    assert safe_write_config_file(path, before, b"Host work\n")

    assert path.read_bytes() == b"Host work\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_unchanged_update_does_not_replace_file(tmp_path) -> None:
    path = _file(tmp_path)
    original_inode = path.stat().st_ino
    before = read_config_snapshot(path)

    assert not safe_write_config_file(path, before, before.content)
    assert path.stat().st_ino == original_inode


def test_stale_content_or_metadata_is_rejected(tmp_path) -> None:
    path = _file(tmp_path)
    before = read_config_snapshot(path)
    path.write_bytes(b"Host other\n")

    with pytest.raises(ConcurrentUpdateError):
        safe_write_config_file(path, before, b"Host proposed\n")
    assert path.read_bytes() == b"Host other\n"

    fresh = read_config_snapshot(path)
    path.chmod(0o600)
    with pytest.raises(ConcurrentUpdateError):
        safe_write_config_file(path, fresh, b"Host proposed\n")
    assert path.read_bytes() == b"Host other\n"


def test_config_appearing_after_read_is_not_overwritten(tmp_path) -> None:
    path = tmp_path / "config"
    before = read_config_snapshot(path)
    path.write_bytes(b"Host external\n")

    with pytest.raises(ConcurrentUpdateError, match="appeared"):
        safe_write_config_file(path, before, b"Host proposed\n")
    assert path.read_bytes() == b"Host external\n"


def test_symbolic_link_target_is_refused(tmp_path) -> None:
    target = _file(tmp_path, "real-config")
    link = tmp_path / "config-link"
    link.symlink_to(target)

    with pytest.raises(ValueError, match="symbolic-link"):
        read_config_file(link)
    before = read_config_snapshot(target)
    with pytest.raises(ValueError, match="symbolic-link"):
        safe_write_config_file(link, before, b"Host changed\n")
    assert target.read_bytes() == b"Host work\n  User deploy\n"


def test_multiple_hard_links_and_non_regular_targets_are_refused(tmp_path) -> None:
    path = _file(tmp_path)
    os.link(path, tmp_path / "other-config-name")

    with pytest.raises(ValueError, match="hard links"):
        read_config_file(path)
    with pytest.raises(ValueError, match="regular file"):
        read_config_file(tmp_path)


def test_read_only_config_is_not_replaced(tmp_path) -> None:
    path = _file(tmp_path)
    path.chmod(0o444)
    before = read_config_snapshot(path)

    with pytest.raises(PermissionError, match="no write permission bits"):
        safe_write_config_file(path, before, b"Host changed\n")
    assert path.read_bytes() == before.content
