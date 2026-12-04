"""No-follow snapshots and atomic updates for selected Git config files."""

from __future__ import annotations

import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path


class ConcurrentConfigError(RuntimeError):
    """A config file changed after it was read for editing."""


@dataclass(frozen=True)
class FileSnapshot:
    content: bytes
    metadata: os.stat_result | None


def read_file_snapshot(path: Path) -> FileSnapshot:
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


def create_candidate(path: Path, expected: FileSnapshot) -> Path:
    """Create a private same-directory working copy for the native Git writer."""
    normalized = _absolute_path(path)
    parent_fd, name = _open_parent(normalized, writable=True)
    temporary_name: str | None = None
    keep_candidate = False
    try:
        if expected.metadata is None:
            if _lstat_optional(parent_fd, name) is not None:
                raise ConcurrentConfigError(
                    f"Git config appeared after it was read; reload before editing: {normalized}"
                )
        else:
            target_fd, target_stat = _open_target(parent_fd, name)
            try:
                if not _same_file_metadata(expected.metadata, target_stat):
                    raise ConcurrentConfigError(
                        f"Git config changed after it was read; reload before editing: {normalized}"
                    )
                current_content, stable_stat = _read_stable_fd(target_fd, target_stat)
                if (
                    not _same_file_metadata(expected.metadata, stable_stat)
                    or current_content != expected.content
                ):
                    raise ConcurrentConfigError(
                        f"Git config changed after it was read; reload before editing: {normalized}"
                    )
                if not target_stat.st_mode & 0o222:
                    raise PermissionError(f"Git config has no write permission bits: {normalized}")
                if target_stat.st_uid != os.getuid():
                    raise PermissionError(
                        f"Git config is not owned by the invoking user: {normalized}"
                    )
            finally:
                os.close(target_fd)

        candidate_fd, temporary_name = _create_temp(parent_fd)
        try:
            _write_all(candidate_fd, expected.content)
            os.fchmod(candidate_fd, 0o600)
            os.fsync(candidate_fd)
        finally:
            os.close(candidate_fd)
        keep_candidate = True
        return normalized.parent / temporary_name
    finally:
        if temporary_name is not None and not keep_candidate:
            try:
                os.unlink(temporary_name, dir_fd=parent_fd)
            except FileNotFoundError:
                pass
        os.close(parent_fd)


def commit_candidate(
    path: Path,
    expected: FileSnapshot,
    candidate: Path,
    proposed: bytes,
) -> bool:
    """Install a reviewed candidate only if the selected target is unchanged."""
    normalized = _absolute_path(path)
    candidate_path = _absolute_path(candidate)
    if candidate_path.parent != normalized.parent:
        raise ValueError("The candidate must be in the same directory as the Git config file.")
    if proposed == expected.content:
        remove_candidate(candidate_path)
        return False

    parent_fd, name = _open_parent(normalized, writable=True)
    candidate_name = candidate_path.name
    try:
        candidate_fd, candidate_stat = _open_target(parent_fd, candidate_name, writable=True)
        try:
            candidate_content, candidate_stat = _read_stable_fd(candidate_fd, candidate_stat)
            if candidate_content != proposed:
                raise ConcurrentConfigError(
                    "The proposed Git config changed after its diff was reviewed."
                )
            current_stat, _ = _read_expected_target(parent_fd, name, expected, normalized)
            if current_stat is not None:
                if not current_stat.st_mode & 0o222:
                    raise PermissionError(f"Git config has no write permission bits: {normalized}")
                if current_stat.st_uid != os.getuid():
                    raise PermissionError(
                        f"Git config is not owned by the invoking user: {normalized}"
                    )
                os.fchown(candidate_fd, current_stat.st_uid, current_stat.st_gid)
                os.fchmod(candidate_fd, stat.S_IMODE(current_stat.st_mode))
            else:
                os.fchmod(candidate_fd, 0o600)
            os.fsync(candidate_fd)

            # Recheck after preparing the candidate, immediately before the atomic update.
            current_stat, _ = _read_expected_target(parent_fd, name, expected, normalized)
            candidate_now = os.fstat(candidate_fd)
            candidate_path_stat = os.stat(
                candidate_name,
                dir_fd=parent_fd,
                follow_symlinks=False,
            )
            if not _same_file_metadata(candidate_now, candidate_path_stat):
                raise ConcurrentConfigError("The staged Git config candidate changed during save.")
            if current_stat is None:
                try:
                    os.link(
                        candidate_name,
                        name,
                        src_dir_fd=parent_fd,
                        dst_dir_fd=parent_fd,
                        follow_symlinks=False,
                    )
                except FileExistsError as exc:
                    raise ConcurrentConfigError(
                        f"Git config appeared during editing; reload before saving: {normalized}"
                    ) from exc
                os.unlink(candidate_name, dir_fd=parent_fd)
            else:
                os.replace(candidate_name, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            _sync_directory(parent_fd)
            return True
        finally:
            os.close(candidate_fd)
    finally:
        os.close(parent_fd)


def remove_candidate(candidate: Path) -> None:
    try:
        candidate.unlink()
    except FileNotFoundError:
        pass


def _read_expected_target(
    parent_fd: int,
    name: str,
    expected: FileSnapshot,
    path: Path,
) -> tuple[os.stat_result | None, bytes]:
    try:
        target_fd, target_stat = _open_target(parent_fd, name)
    except FileNotFoundError:
        if expected.metadata is not None:
            raise ConcurrentConfigError(f"Git config disappeared during editing: {path}")
        return None, b""
    try:
        current, stable_stat = _read_stable_fd(target_fd, target_stat)
        if (
            expected.metadata is None
            or not _same_file_metadata(expected.metadata, stable_stat)
            or current != expected.content
        ):
            raise ConcurrentConfigError(f"Git config changed during editing: {path}")
        return stable_stat, current
    finally:
        os.close(target_fd)


def _lstat_optional(parent_fd: int, name: str) -> os.stat_result | None:
    try:
        return os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _absolute_path(path: Path) -> Path:
    expanded = Path(path).expanduser()
    return expanded if expanded.is_absolute() else Path.cwd() / expanded


def _open_parent(path: Path, *, writable: bool = False) -> tuple[int, str]:
    if not path.name or path.name in {".", ".."}:
        raise ValueError(f"Expected a Git config-file path, not a directory: {path}")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    parent_fd = os.open(path.parent, flags)
    parent_stat = os.fstat(parent_fd)
    if writable and (parent_stat.st_uid != os.getuid() or parent_stat.st_mode & 0o022):
        os.close(parent_fd)
        raise PermissionError(
            "The Git config directory must be owned by the invoking user and not "
            "group- or world-writable."
        )
    return parent_fd, path.name


def _open_target(
    parent_fd: int,
    name: str,
    *,
    writable: bool = False,
) -> tuple[int, os.stat_result]:
    link_stat = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    if stat.S_ISLNK(link_stat.st_mode):
        raise ValueError("Refusing to read or edit a symbolic-link Git config file.")
    if not stat.S_ISREG(link_stat.st_mode):
        raise ValueError("Git config target must be a regular file.")
    if link_stat.st_nlink != 1:
        raise ValueError("Refusing a Git config file with multiple hard links.")
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise OSError("This platform cannot safely refuse symbolic-link targets.")
    access = os.O_RDWR if writable else os.O_RDONLY
    file_fd = os.open(name, access | nofollow, dir_fd=parent_fd)
    opened_stat = os.fstat(file_fd)
    if not _same_file_metadata(link_stat, opened_stat):
        os.close(file_fd)
        raise ConcurrentConfigError("Git config changed while it was being opened.")
    return file_fd, opened_stat


def _read_fd(file_fd: int, file_stat: os.stat_result) -> bytes:
    if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink != 1:
        raise ValueError("Git config target must be a regular file with one hard link.")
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
        raise ConcurrentConfigError("Git config changed while it was being read.")
    return content, after


def _create_temp(parent_fd: int) -> tuple[int, str]:
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    for _ in range(10):
        name = f".gitedit-{secrets.token_hex(8)}"
        try:
            return os.open(name, flags, 0o600, dir_fd=parent_fd), name
        except FileExistsError:
            continue
    raise FileExistsError("Could not allocate a private temporary Git config file.")


def _write_all(file_fd: int, content: bytes) -> None:
    view = memoryview(content)
    while view:
        written = os.write(file_fd, view)
        if written <= 0:
            raise OSError("Could not write the temporary Git config file.")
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
