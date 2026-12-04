"""No-follow reads and guarded in-place updates for user startup files."""

from __future__ import annotations

import fcntl
import os
import stat
from dataclasses import dataclass
from pathlib import Path


class ConcurrentUpdateError(RuntimeError):
    """The startup file changed after it was read for editing."""


@dataclass(frozen=True)
class FileSnapshot:
    content: bytes
    metadata: os.stat_result | None


def read_file_snapshot(path: Path) -> FileSnapshot:
    """Read a regular startup file without following its final path component."""
    normalized = _absolute_path(path)
    parent_fd, name = _open_parent(normalized)
    try:
        try:
            file_fd, file_stat = _open_target(parent_fd, name)
        except FileNotFoundError:
            return FileSnapshot(b"", None)
        try:
            content, stable_stat = _read_stable_fd(file_fd, file_stat)
            return FileSnapshot(content, stable_stat)
        finally:
            os.close(file_fd)
    finally:
        os.close(parent_fd)


def safe_write_file(path: Path, expected: FileSnapshot, proposed: bytes) -> bool:
    """Write a reviewed startup-file snapshot in place without creating temp files.

    Existing file contents are retained in memory so ordinary write failures can be
    rolled back. An abrupt process or machine failure during the write can still leave
    a partially updated file.
    """
    if proposed == expected.content:
        return False

    normalized = _absolute_path(path)
    parent_fd, name = _open_parent(normalized)
    try:
        if expected.metadata is None:
            return _create_new_file(parent_fd, name, normalized, proposed)
        return _update_existing_file(parent_fd, name, normalized, expected, proposed)
    finally:
        os.close(parent_fd)


def _create_new_file(parent_fd: int, name: str, path: Path, proposed: bytes) -> bool:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise OSError("This platform cannot safely refuse symbolic-link targets.")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow
    try:
        file_fd = os.open(name, flags, 0o600, dir_fd=parent_fd)
    except FileExistsError as exc:
        raise ConcurrentUpdateError(
            f"Startup file appeared after it was read; reload before editing: {path}"
        ) from exc

    try:
        os.fchmod(file_fd, 0o600)
        _write_all(file_fd, proposed)
        os.ftruncate(file_fd, len(proposed))
        os.fsync(file_fd)
        created_stat = os.fstat(file_fd)
        if not _path_matches_fd(parent_fd, name, created_stat):
            raise ConcurrentUpdateError(
                f"Startup file changed during creation; reload before editing: {path}"
            )
        _sync_directory(parent_fd)
        return True
    except BaseException:
        try:
            created_stat = os.fstat(file_fd)
            if _path_matches_fd(parent_fd, name, created_stat):
                os.unlink(name, dir_fd=parent_fd)
                _sync_directory(parent_fd)
        except OSError:
            pass
        raise
    finally:
        os.close(file_fd)


def _update_existing_file(
    parent_fd: int,
    name: str,
    path: Path,
    expected: FileSnapshot,
    proposed: bytes,
) -> bool:
    file_fd, opened_stat = _open_target(parent_fd, name, writable=True)
    try:
        try:
            fcntl.flock(file_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ConcurrentUpdateError(
                f"Startup file is locked by another editor; reload before editing: {path}"
            ) from exc

        current, stable_stat = _read_stable_fd(file_fd, opened_stat)
        if (
            expected.metadata is None
            or not _same_file_metadata(expected.metadata, stable_stat)
            or current != expected.content
        ):
            raise ConcurrentUpdateError(
                f"Startup file changed after it was read; reload before editing: {path}"
            )
        if not _path_matches_fd(parent_fd, name, stable_stat):
            raise ConcurrentUpdateError(
                f"Startup file was replaced during editing; reload before saving: {path}"
            )

        try:
            os.lseek(file_fd, 0, os.SEEK_SET)
            _write_all(file_fd, proposed)
            os.ftruncate(file_fd, len(proposed))
            os.fsync(file_fd)
        except BaseException as write_error:
            try:
                _rollback_failed_write(
                    file_fd,
                    parent_fd,
                    name,
                    stable_stat,
                    expected.content,
                    proposed,
                    path,
                )
            except (OSError, ConcurrentUpdateError) as rollback_error:
                raise OSError(
                    f"Startup-file write failed and rollback could not restore the original: "
                    f"{rollback_error}"
                ) from write_error
            raise

        after_write, after_stat = _read_stable_fd(file_fd, os.fstat(file_fd))
        if after_write != proposed or not _path_matches_fd(parent_fd, name, after_stat):
            raise ConcurrentUpdateError(
                f"Startup file changed during saving; inspect it before retrying: {path}"
            )
        return True
    finally:
        os.close(file_fd)


def _rollback_failed_write(
    file_fd: int,
    parent_fd: int,
    name: str,
    opened_stat: os.stat_result,
    original: bytes,
    proposed: bytes,
    path: Path,
) -> None:
    if not _path_matches_fd(parent_fd, name, opened_stat):
        raise ConcurrentUpdateError(
            f"Startup file was replaced during a failed save; left it untouched: {path}"
        )
    current = _read_fd(file_fd, os.fstat(file_fd))
    if current != proposed and not _matches_partial_write(current, original, proposed):
        raise ConcurrentUpdateError(
            f"Startup file changed during a failed save; rollback was skipped: {path}"
        )
    os.ftruncate(file_fd, 0)
    os.lseek(file_fd, 0, os.SEEK_SET)
    _write_all(file_fd, original)
    os.ftruncate(file_fd, len(original))
    os.fsync(file_fd)
    restored = _read_fd(file_fd, os.fstat(file_fd))
    if restored != original:
        raise OSError("The in-memory rollback did not restore the original startup-file bytes.")


def _matches_partial_write(current: bytes, original: bytes, proposed: bytes) -> bool:
    common = 0
    limit = min(len(current), len(proposed))
    while common < limit and current[common] == proposed[common]:
        common += 1
    return current[common:] == original[common:]


def _path_matches_fd(parent_fd: int, name: str, file_stat: os.stat_result) -> bool:
    try:
        path_stat = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return (
        stat.S_ISREG(path_stat.st_mode)
        and path_stat.st_nlink == 1
        and (path_stat.st_dev, path_stat.st_ino) == (file_stat.st_dev, file_stat.st_ino)
    )


def _absolute_path(path: Path) -> Path:
    expanded = Path(path).expanduser()
    return expanded if expanded.is_absolute() else Path.cwd() / expanded


def _open_parent(path: Path) -> tuple[int, str]:
    if not path.name or path.name in {".", ".."}:
        raise ValueError(f"Expected a startup-file path, not a directory: {path}")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    return os.open(path.parent, flags), path.name


def _open_target(
    parent_fd: int,
    name: str,
    *,
    writable: bool = False,
) -> tuple[int, os.stat_result]:
    link_stat = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    if stat.S_ISLNK(link_stat.st_mode):
        raise ValueError("Refusing to read or edit a symbolic-link startup file.")
    if not stat.S_ISREG(link_stat.st_mode):
        raise ValueError("Startup-file target must be a regular file.")
    if link_stat.st_nlink != 1:
        raise ValueError("Refusing a startup file with multiple hard links.")
    if writable and not link_stat.st_mode & 0o222:
        raise PermissionError("Startup file has no write permission bits.")
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise OSError("This platform cannot safely refuse symbolic-link targets.")
    access = os.O_RDWR if writable else os.O_RDONLY
    file_fd = os.open(name, access | nofollow, dir_fd=parent_fd)
    opened_stat = os.fstat(file_fd)
    if not _same_file_metadata(link_stat, opened_stat):
        os.close(file_fd)
        raise ConcurrentUpdateError("Startup file changed while it was being opened.")
    return file_fd, opened_stat


def _read_fd(file_fd: int, file_stat: os.stat_result) -> bytes:
    if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink != 1:
        raise ValueError("Startup-file target must be a regular file with one hard link.")
    os.lseek(file_fd, 0, os.SEEK_SET)
    chunks: list[bytes] = []
    while chunk := os.read(file_fd, 1024 * 1024):
        chunks.append(chunk)
    return b"".join(chunks)


def _read_stable_fd(
    file_fd: int,
    before: os.stat_result,
) -> tuple[bytes, os.stat_result]:
    content = _read_fd(file_fd, before)
    after = os.fstat(file_fd)
    if not _same_file_metadata(before, after):
        raise ConcurrentUpdateError("Startup file changed while it was being read.")
    return content, after


def _write_all(file_fd: int, content: bytes) -> None:
    view = memoryview(content)
    while view:
        written = os.write(file_fd, view)
        if written <= 0:
            raise OSError("Could not write the startup file.")
        view = view[written:]


def _sync_directory(parent_fd: int) -> None:
    try:
        os.fsync(parent_fd)
    except OSError:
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
        left.st_nlink,
    ) == (
        right.st_dev,
        right.st_ino,
        right.st_mode,
        right.st_uid,
        right.st_gid,
        right.st_size,
        right.st_mtime_ns,
        right.st_ctime_ns,
        right.st_nlink,
    )
