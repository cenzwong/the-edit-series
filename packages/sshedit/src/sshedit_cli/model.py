"""Line-preserving inspection and editing primitives for SSH client config."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

_LINE_ENDING = re.compile(r"\r\n|\n|\r")
_ALIAS = re.compile(r"[A-Za-z0-9_.:-]+\Z")
_OPTION = re.compile(r"[A-Za-z][A-Za-z0-9]*\Z")
_RESERVED_OPTIONS = {"host", "match", "include"}


@dataclass(frozen=True)
class ConfigLine:
    content: str
    ending: str
    indent: str = ""
    keyword: str | None = None
    separator: str = ""
    value: str = ""

    def render(self) -> str:
        return self.content + self.ending

    @property
    def normalized_keyword(self) -> str | None:
        return self.keyword.casefold() if self.keyword is not None else None


@dataclass(frozen=True)
class ConfigBlock:
    kind: str
    start: int
    end: int
    header_index: int | None
    patterns: tuple[str, ...] = ()
    alias: str | None = None
    editable: bool = False
    reason: str = ""

    @property
    def line_number(self) -> int:
        return (self.header_index if self.header_index is not None else self.start) + 1


def _parse_line(content: str, ending: str) -> ConfigLine:
    indent_length = len(content) - len(content.lstrip(" \t"))
    indent = content[:indent_length]
    body = content[indent_length:]
    if not body or body.startswith("#"):
        return ConfigLine(content, ending, indent)

    token_end = next((i for i, char in enumerate(body) if char in " \t="), len(body))
    keyword = body[:token_end]
    if not keyword:
        return ConfigLine(content, ending, indent)
    rest = body[token_end:]
    if rest.startswith("="):
        equals_end = 1
        while equals_end < len(rest) and rest[equals_end] in " \t":
            equals_end += 1
        separator = rest[:equals_end]
        value = rest[equals_end:]
    elif rest:
        value_start = len(rest) - len(rest.lstrip(" \t"))
        separator = rest[:value_start]
        value = rest[value_start:]
    else:
        separator = ""
        value = ""
    return ConfigLine(content, ending, indent, keyword, separator, value)


def _tokens(value: str) -> tuple[str, ...] | None:
    try:
        return tuple(shlex.split(value, comments=True, posix=True))
    except ValueError:
        return None


def validate_alias(alias: str) -> None:
    if not _ALIAS.fullmatch(alias):
        raise ValueError(
            "Use one simple host alias containing only letters, digits, dot, underscore, "
            "colon, or hyphen."
        )


def _validate_option(keyword: str, value: str) -> None:
    if not _OPTION.fullmatch(keyword) or keyword.casefold() in _RESERVED_OPTIONS:
        raise ValueError("Use an SSH option name; Host, Match, and Include cannot be added here.")
    _validate_value(value)


def _validate_value(value: str) -> None:
    if not value or any(not char.isprintable() and char != "\t" for char in value):
        raise ValueError("An SSH option value must be non-empty and stay on one printable line.")


class SSHConfigDocument:
    """SSH config text with exact serialization for every unedited line."""

    def __init__(self, lines: list[ConfigLine] | None = None) -> None:
        self.lines = list(lines or [])

    @classmethod
    def from_text(cls, text: str) -> SSHConfigDocument:
        lines: list[ConfigLine] = []
        start = 0
        for match in _LINE_ENDING.finditer(text):
            lines.append(_parse_line(text[start : match.start()], match.group()))
            start = match.end()
        if start < len(text):
            lines.append(_parse_line(text[start:], ""))
        return cls(lines)

    @classmethod
    def from_bytes(cls, content: bytes) -> SSHConfigDocument:
        return cls.from_text(content.decode("utf-8", errors="surrogateescape"))

    def to_text(self) -> str:
        return "".join(line.render() for line in self.lines)

    def to_bytes(self) -> bytes:
        return self.to_text().encode("utf-8", errors="surrogateescape")

    def clone(self) -> SSHConfigDocument:
        return SSHConfigDocument.from_text(self.to_text())

    def blocks(self) -> list[ConfigBlock]:
        boundaries = [
            index
            for index, line in enumerate(self.lines)
            if line.normalized_keyword in {"host", "match"}
        ]
        blocks: list[ConfigBlock] = []
        first_boundary = boundaries[0] if boundaries else len(self.lines)
        if any(line.keyword is not None for line in self.lines[:first_boundary]):
            blocks.append(
                ConfigBlock(
                    "global", 0, first_boundary, None, reason="Global options are read-only."
                )
            )

        for position, start in enumerate(boundaries):
            end = boundaries[position + 1] if position + 1 < len(boundaries) else len(self.lines)
            header = self.lines[start]
            kind = header.normalized_keyword or ""
            tokens = _tokens(header.value)
            patterns = tokens or ()
            if kind == "match":
                blocks.append(
                    ConfigBlock(
                        "match",
                        start,
                        end,
                        start,
                        patterns,
                        reason="Match sections are read-only.",
                    )
                )
                continue

            raw_pattern = header.value.lstrip().split(None, 1)[0] if header.value.split() else ""
            simple_alias = (
                len(patterns) == 1
                and _ALIAS.fullmatch(patterns[0]) is not None
                and raw_pattern == patterns[0]
                and not any(char in raw_pattern for char in "\\\"'")
            )
            alias = patterns[0] if simple_alias else None
            if tokens is None:
                editable, reason = False, "The Host pattern cannot be parsed safely."
            elif len(patterns) != 1:
                editable, reason = False, "Only a single literal Host alias can be edited."
            elif not simple_alias:
                editable, reason = (
                    False,
                    "Wildcard, negated, quoted, or complex Host patterns are read-only.",
                )
            else:
                editable, reason = True, ""
            blocks.append(ConfigBlock("host", start, end, start, patterns, alias, editable, reason))

        aliases: dict[str, list[int]] = {}
        for block in blocks:
            if block.kind == "host" and block.alias is not None:
                aliases.setdefault(block.alias.casefold(), []).append(block.header_index or 0)
        duplicate_indices = {
            index for indices in aliases.values() if len(indices) > 1 for index in indices
        }
        if duplicate_indices:
            blocks = [
                ConfigBlock(
                    block.kind,
                    block.start,
                    block.end,
                    block.header_index,
                    block.patterns,
                    block.alias,
                    False if block.header_index in duplicate_indices else block.editable,
                    "Duplicate exact Host aliases are read-only."
                    if block.header_index in duplicate_indices
                    else block.reason,
                )
                for block in blocks
            ]
        return blocks

    def stanza(self, header_line: int) -> ConfigBlock:
        for block in self.blocks():
            if block.header_index == header_line and block.kind in {"host", "match"}:
                return block
        raise ValueError(f"No Host or Match stanza starts on line {header_line + 1}.")

    def search(self, query: str = "") -> list[ConfigBlock]:
        blocks = self.blocks()
        if not query:
            return blocks
        needle = query.casefold()
        return [
            block
            for block in blocks
            if needle
            in "".join(line.render() for line in self.lines[block.start : block.end]).casefold()
        ]

    def duplicate_aliases(self) -> dict[str, tuple[int, ...]]:
        aliases: dict[str, list[int]] = {}
        for block in self.blocks():
            if block.kind == "host" and block.alias is not None:
                aliases.setdefault(block.alias.casefold(), []).append(block.line_number)
        return {alias: tuple(lines) for alias, lines in aliases.items() if len(lines) > 1}

    def add_host(self, alias: str) -> int:
        validate_alias(alias)
        if alias.casefold() in self.duplicate_aliases() or any(
            block.kind == "host" and block.alias and block.alias.casefold() == alias.casefold()
            for block in self.blocks()
        ):
            raise ValueError(f"A Host stanza for {alias!r} already exists.")
        boundary = next(
            (
                index
                for index, line in enumerate(self.lines)
                if line.normalized_keyword in {"host", "match"}
            ),
            len(self.lines),
        )
        ending = self._preferred_ending()
        if boundary > 0 and not self.lines[boundary - 1].ending:
            previous = self.lines[boundary - 1]
            self.lines[boundary - 1] = _parse_line(previous.content, ending)
        self.lines.insert(boundary, _parse_line(f"Host {alias}", ending))
        return boundary

    def rename_host(self, header_index: int, alias: str) -> None:
        block = self._editable_host(header_index)
        validate_alias(alias)
        if any(
            other.kind == "host"
            and other.header_index != header_index
            and other.alias
            and other.alias.casefold() == alias.casefold()
            for other in self.blocks()
        ):
            raise ValueError(f"A Host stanza for {alias!r} already exists.")
        header = self.lines[block.header_index or 0]
        match = re.match(r"^(\s*)([^\s=#]+)(.*)$", header.value)
        if match is None:
            raise ValueError("The selected Host header cannot be edited safely.")
        suffix = match.group(3)
        self.lines[block.header_index or 0] = _parse_line(
            header.indent + (header.keyword or "Host") + header.separator + alias + suffix,
            header.ending,
        )

    def remove_host(self, header_index: int) -> None:
        block = self._editable_host(header_index)
        if any(
            self.lines[index].normalized_keyword == "include"
            for index in range(block.start + 1, block.end)
        ):
            raise ValueError("This stanza contains Include; remove or relocate it manually first.")
        for index in range(block.end - 1, block.start - 1, -1):
            if index == block.start or self.lines[index].keyword is not None:
                del self.lines[index]

    def directives(self, header_index: int) -> list[tuple[int, ConfigLine]]:
        block = self._editable_host(header_index)
        return [
            (index, line)
            for index, line in enumerate(self.lines[block.start + 1 : block.end], block.start + 1)
            if line.keyword is not None
        ]

    def add_directive(self, header_index: int, keyword: str, value: str) -> int:
        block = self._editable_host(header_index)
        _validate_option(keyword, value)
        ending = self._preferred_ending()
        insert_at = block.end
        if insert_at > 0 and not self.lines[insert_at - 1].ending:
            previous = self.lines[insert_at - 1]
            self.lines[insert_at - 1] = _parse_line(previous.content, ending)
        self.lines.insert(insert_at, _parse_line(f"  {keyword} {value}", ending))
        return insert_at

    def edit_directive(self, header_index: int, line_index: int, value: str) -> None:
        block = self._editable_host(header_index)
        if not block.start < line_index < block.end:
            raise ValueError("Select an option inside the chosen Host stanza.")
        line = self.lines[line_index]
        if line.keyword is None or line.normalized_keyword == "include":
            raise ValueError("Include lines and non-directive lines cannot be edited.")
        _validate_value(value)
        separator = line.separator or " "
        self.lines[line_index] = _parse_line(
            line.indent + line.keyword + separator + value,
            line.ending,
        )

    def remove_directive(self, header_index: int, line_index: int) -> None:
        block = self._editable_host(header_index)
        if not block.start < line_index < block.end:
            raise ValueError("Select an option inside the chosen Host stanza.")
        line = self.lines[line_index]
        if line.keyword is None or line.normalized_keyword == "include":
            raise ValueError("Include lines and non-directive lines cannot be removed.")
        del self.lines[line_index]

    def _editable_host(self, header_index: int) -> ConfigBlock:
        block = self.stanza(header_index)
        if block.kind != "host" or not block.editable:
            raise ValueError(
                block.reason or "Only an unambiguous single-alias Host stanza can be edited."
            )
        return block

    def _preferred_ending(self) -> str:
        return next((line.ending for line in self.lines if line.ending), "\n")
