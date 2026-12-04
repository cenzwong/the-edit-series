"""No-follow reads and guarded atomic updates for SSH client config files."""

from __future__ import annotations

import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path


class ConcurrentUpdateError(RuntimeError):
    """The SSH config changed after it was read for editing."""


@dataclass(frozen=True)
class ConfigSnapshot:
    content: bytes
    metadata: os.stat_result | None


def read_config_snapshot(path: Path) -> ConfigSnapshot:
    """Read config bytes and metadata without following the target file."""
    normalized = _absolute_path(path)
    parent_fd, name = _open_parent(normalized)
    try:
        try:
            file_fd, file_stat = _open_target(parent_fd, name)
        except FileNotFoundError:
            return ConfigSnapshot(b"", None)
        try:
            return ConfigSnapshot(_read_fd(file_fd, file_stat), file_stat)
        finally:
            os.close(file_fd)
    finally:
        os.close(parent_fd)


def read_config_file(path: Path) -> bytes:
    """Read a regular, single-link config file, or return empty for a missing file."""
    return read_config_snapshot(path).content


def safe_write_config_file(path: Path, expected: ConfigSnapshot, proposed: bytes) -> bool:
    """Atomically replace a reviewed snapshot, or safely create a private config."""
    if proposed == expected.content:
        return False

    normalized = _absolute_path(path)
    parent_fd, name = _open_parent(normalized)
    temp_name: str | None = None
    try:
        if expected.metadata is None:
            try:
                os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ConcurrentUpdateError(
                    f"SSH config appeared after it was read; reload before editing: {normalized}"
                )
            temp_fd, temp_name = _create_temp(parent_fd, name)
            try:
                _write_all(temp_fd, proposed)
                os.fchmod(temp_fd, 0o600)
                os.fsync(temp_fd)
            finally:
                os.close(temp_fd)
            try:
                os.link(
                    temp_name,
                    name,
                    src_dir_fd=parent_fd,
                    dst_dir_fd=parent_fd,
                    follow_symlinks=False,
                )
            except FileExistsError as exc:
                raise ConcurrentUpdateError(
                    f"SSH config appeared during editing; reload before saving: {normalized}"
                ) from exc
            os.unlink(temp_name, dir_fd=parent_fd)
            temp_name = None
            _sync_directory(parent_fd)
            return True

        target_fd, original_stat = _open_target(parent_fd, name)
        try:
            current = _read_fd(target_fd, original_stat)
            if (
                not _same_file_metadata(expected.metadata, original_stat)
                or current != expected.content
            ):
                raise ConcurrentUpdateError(
                    f"SSH config changed after it was read; reload before editing: {normalized}"
                )
            if not original_stat.st_mode & 0o222:
                raise PermissionError(f"SSH config has no write permission bits: {normalized}")

            temp_fd, temp_name = _create_temp(parent_fd, name)
            try:
                _write_all(temp_fd, proposed)
                os.fchown(temp_fd, original_stat.st_uid, original_stat.st_gid)
                os.fchmod(temp_fd, stat.S_IMODE(original_stat.st_mode))
                os.fsync(temp_fd)
            finally:
                os.close(temp_fd)

            current_stat = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            if not _same_file_metadata(original_stat, current_stat):
                raise ConcurrentUpdateError(
                    f"SSH config was replaced during editing; reload before saving: {normalized}"
                )
            verify_fd, verify_stat = _open_target(parent_fd, name)
            try:
                if not _same_file_metadata(original_stat, verify_stat):
                    raise ConcurrentUpdateError(
                        "SSH config was replaced during editing; "
                        f"reload before saving: {normalized}"
                    )
                if _read_fd(verify_fd, verify_stat) != expected.content:
                    raise ConcurrentUpdateError(
                        f"SSH config changed during editing; reload before saving: {normalized}"
                    )
            finally:
                os.close(verify_fd)

            os.replace(temp_name, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            temp_name = None
            _sync_directory(parent_fd)
            return True
        finally:
            os.close(target_fd)
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name, dir_fd=parent_fd)
            except FileNotFoundError:
                pass
        os.close(parent_fd)


def _absolute_path(path: Path) -> Path:
    expanded = Path(path).expanduser()
    return expanded if expanded.is_absolute() else Path.cwd() / expanded


def _open_parent(path: Path) -> tuple[int, str]:
    if not path.name or path.name in {".", ".."}:
        raise ValueError(f"Expected an SSH config-file path, not a directory: {path}")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    return os.open(path.parent, flags), path.name


def _open_target(parent_fd: int, name: str) -> tuple[int, os.stat_result]:
    link_stat = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    if stat.S_ISLNK(link_stat.st_mode):
        raise ValueError("Refusing to read or edit a symbolic-link SSH config file.")
    if not stat.S_ISREG(link_stat.st_mode):
        raise ValueError("SSH config target must be a regular file.")
    if link_stat.st_nlink != 1:
        raise ValueError("Refusing an SSH config file with multiple hard links.")
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise OSError("This platform cannot safely refuse symbolic-link targets.")
    file_fd = os.open(name, os.O_RDONLY | nofollow, dir_fd=parent_fd)
    opened_stat = os.fstat(file_fd)
    if not _same_file_metadata(link_stat, opened_stat):
        os.close(file_fd)
        raise ConcurrentUpdateError("SSH config changed while it was being opened.")
    return file_fd, opened_stat


def _read_fd(file_fd: int, file_stat: os.stat_result) -> bytes:
    if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink != 1:
        raise ValueError("SSH config target must be a regular file with one hard link.")
    chunks: list[bytes] = []
    while chunk := os.read(file_fd, 1024 * 1024):
        chunks.append(chunk)
    return b"".join(chunks)


def _create_temp(parent_fd: int, name: str) -> tuple[int, str]:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    for _ in range(10):
        temp_name = f".{name}.sshedit-{secrets.token_hex(8)}"
        try:
            return os.open(temp_name, flags, 0o600, dir_fd=parent_fd), temp_name
        except FileExistsError:
            continue
    raise FileExistsError("Could not allocate a unique temporary file next to the SSH config.")


def _write_all(file_fd: int, content: bytes) -> None:
    view = memoryview(content)
    while view:
        written = os.write(file_fd, view)
        view = view[written:]


def _sync_directory(parent_fd: int) -> None:
    try:
        os.fsync(parent_fd)
    except OSError:
        # Some filesystems do not support syncing directory descriptors.
        pass


def _same_file_metadata(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        left.st_dev,
        left.st_ino,
        left.st_mode,
        left.st_uid,
        left.st_gid,
        left.st_size,
        left.st_mtime_ns,
        left.st_ctime_ns,
    ) == (
        right.st_dev,
        right.st_ino,
        right.st_mode,
        right.st_uid,
        right.st_gid,
        right.st_size,
        right.st_mtime_ns,
        right.st_ctime_ns,
    )
