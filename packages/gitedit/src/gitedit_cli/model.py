"""Data model and NUL-safe parser for Git config output."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

_SECTION_OR_KEY = re.compile(r"[A-Za-z][A-Za-z0-9-]*\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_URL_IN_KEY = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s\"']+")
_SENSITIVE_PARTS = (
    "credential.",
    "password",
    "passwd",
    "apikey",
    "api_key",
    "api-key",
    "privatekey",
    "private_key",
    "clientsecret",
    "client_secret",
    "accesskey",
    "access_key",
    "token",
    "secret",
    "authorization",
    "extraheader",
    "bearer",
    "cookie",
)


@dataclass(frozen=True)
class GitConfigEntry:
    key: str = field(repr=False)
    value: str = field(repr=False)
    scope: str
    origin: str
    origin_path: Path | None
    editable: bool = True
    reason: str = ""
    redacted: bool = False

    @property
    def display_key(self) -> str:
        return safe_display_key(self.key)

    @property
    def display_value(self) -> str:
        return "<redacted>" if self.redacted else self.value


@dataclass(frozen=True)
class GitConfigChange:
    key: str = field(repr=False)
    old_value: str | None = field(repr=False)
    new_value: str | None = field(repr=False)
    target_path: Path


def key_identity(key: str) -> tuple[str, str, str]:
    """Normalize section and variable case while preserving subsection case."""
    pieces = key.split(".")
    if len(pieces) < 2:
        return key.casefold(), "", ""
    section = pieces[0].casefold()
    variable = pieces[-1].casefold()
    subsection = ".".join(pieces[1:-1])
    return section, subsection, variable


def key_is_sensitive(key: str, value: str) -> bool:
    lowered = key.casefold()
    if any(part in lowered for part in _SENSITIVE_PARTS):
        return True
    if _key_url_has_credentials(key):
        return True
    try:
        parsed = urlsplit(value.strip().strip('"'))
    except ValueError:
        return False
    if parsed.scheme and (parsed.username is not None or parsed.password is not None):
        return True
    return False


def _key_url_has_credentials(key: str) -> bool:
    for match in _URL_IN_KEY.finditer(key):
        try:
            parsed = urlsplit(match.group())
        except ValueError:
            continue
        if parsed.username is not None or parsed.password is not None:
            return True
    return False


def safe_display_key(key: str) -> str:
    if _key_url_has_credentials(key):
        pieces = key.split(".")
        if len(pieces) > 2:
            return f"{pieces[0]}.<redacted>.{pieces[-1]}"
    return key


def key_is_include(key: str) -> bool:
    section = key.partition(".")[0].casefold()
    return section in {"include", "includeif"}


def validate_key(key: str) -> str:
    if "\0" in key or "\n" in key or "\r" in key:
        raise ValueError("A Git config key cannot contain NUL or line breaks.")
    pieces = key.split(".")
    if (
        len(pieces) < 2
        or not _SECTION_OR_KEY.fullmatch(pieces[0])
        or not _SECTION_OR_KEY.fullmatch(pieces[-1])
    ):
        raise ValueError("Use a Git key in section.name or section.subsection.name form.")
    subsection = ".".join(pieces[1:-1])
    if subsection and _CONTROL.search(subsection):
        raise ValueError("The Git config subsection contains an unsupported control character.")
    if pieces[0].casefold() == "include":
        raise ValueError("Include directives are read-only in GitEdit.")
    if pieces[0].casefold() == "includeif":
        raise ValueError("Conditional include directives are read-only in GitEdit.")
    return key


def validate_value(key: str, value: str) -> str:
    if "\0" in value or "\n" in value or "\r" in value:
        raise ValueError("GitEdit currently supports single-line config values only.")
    if key_is_sensitive(key, value):
        raise ValueError("Likely credential-bearing values are read-only in GitEdit.")
    return value


def parse_config_list(
    data: bytes,
    *,
    expected_scope: str,
    target_paths: set[Path],
    cwd: Path | None = None,
) -> list[GitConfigEntry]:
    """Parse `git config --show-scope --show-origin --null --list` output."""
    if expected_scope not in {"local", "global"}:
        raise ValueError("GitEdit supports local and global scopes only.")
    if not data:
        return []
    if not data.endswith(b"\0"):
        raise ValueError("Git returned an incomplete NUL-delimited config listing.")
    fields = data[:-1].split(b"\0")
    if len(fields) % 3:
        raise ValueError("Git returned an unrecognized NUL-delimited config listing.")

    normalized_targets = {_absolute(path) for path in target_paths}
    entries = []
    for index in range(0, len(fields), 3):
        scope = fields[index].decode("utf-8", errors="surrogateescape")
        origin = fields[index + 1].decode("utf-8", errors="surrogateescape")
        pair = fields[index + 2]
        key_bytes, separator, value_bytes = pair.partition(b"\n")
        if not separator or not key_bytes:
            raise ValueError("Git returned a config row without a key/value separator.")
        key = key_bytes.decode("utf-8", errors="surrogateescape")
        value = value_bytes.decode("utf-8", errors="surrogateescape")
        origin_path = _origin_path(origin, cwd=cwd)
        reason = ""
        editable = True
        if scope != expected_scope:
            editable = False
            reason = "This value is outside the selected config scope."
        elif origin_path is None or _absolute(origin_path) not in normalized_targets:
            editable = False
            reason = "Values from included or non-target config files are read-only."
        elif key_is_include(key):
            editable = False
            reason = "Include directives are read-only."
        elif "\n" in value or "\r" in value or "\0" in value or _CONTROL.search(value):
            editable = False
            reason = "Values with line breaks or control characters are read-only."
        if editable:
            try:
                validate_key(key)
            except ValueError:
                editable = False
                reason = "This Git config key is unsupported for editing."
        if key_is_sensitive(key, value):
            editable = False
            reason = "Likely credential-bearing values are masked and read-only."
        entries.append(
            GitConfigEntry(
                key,
                value,
                scope,
                origin,
                origin_path,
                editable,
                reason,
                key_is_sensitive(key, value),
            )
        )

    counts: dict[tuple[str, str, str], int] = {}
    for entry in entries:
        identity = key_identity(entry.key)
        counts[identity] = counts.get(identity, 0) + 1
    return [
        replace(
            entry,
            editable=False,
            reason="Repeated or multivalue settings are read-only in this version.",
        )
        if counts[key_identity(entry.key)] > 1 and entry.editable
        else entry
        for entry in entries
    ]


def _origin_path(origin: str, *, cwd: Path | None = None) -> Path | None:
    if not origin.startswith("file:"):
        return None
    raw = origin[5:]
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_absolute() else (cwd or Path.cwd()) / path


def _absolute(path: Path) -> Path:
    return Path.cwd() / path if not path.is_absolute() else path
