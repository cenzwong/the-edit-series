"""Alias data and line-preserving managed startup-file primitives."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

_LINE_ENDING = re.compile(r"\r\n|\n|\r")
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\Z")
_ZSH_LISTING_HEADER = b"ALIASEDIT-LIST/1"
_ZSH_LISTING_KINDS = {b"R": "regular", b"G": "global", b"S": "suffix"}
_ALIAS_START = "# >>> aliasedit managed aliases >>>"
_ALIAS_END = "# <<< aliasedit managed aliases <<<"
_MANAGED_ALIAS = re.compile(
    r"^(?P<indent>[ \t]*)alias(?: (?P<kind>-g|-s))? "
    r"(?P<name>[A-Za-z0-9_][A-Za-z0-9_.-]*)=\$'(?P<value>(?:\\x[0-9A-Fa-f]{2})*)'$"
)


@dataclass(frozen=True)
class AliasDefinition:
    name: str
    value: str
    kind: str = "regular"
    editable: bool = True
    reason: str = ""
    line_index: int | None = None


@dataclass(frozen=True)
class AliasChange:
    name: str
    old_value: str | None
    new_value: str | None


@dataclass(frozen=True)
class ConfigLine:
    content: str
    ending: str

    def render(self) -> str:
        return self.content + self.ending


def validate_alias_name(name: str) -> None:
    if (
        not _NAME.fullmatch(name)
        or name.casefold() == "aliasedit"
        or name.casefold().startswith("__ae_")
    ):
        raise ValueError(
            "Use a shell-safe alias name (letters, digits, underscore, dot, or hyphen); "
            "aliasedit and the __ae_ prefix are reserved."
        )


def validate_alias_value(value: str) -> None:
    if "\0" in value:
        raise ValueError("Shell aliases cannot contain NUL characters.")


def _definition(name: str, value: str, kind: str, line_index: int | None = None) -> AliasDefinition:
    if "\0" in value:
        return AliasDefinition(
            name, value, kind, False, "Shell aliases cannot contain NUL characters.", line_index
        )
    if kind != "regular":
        return AliasDefinition(
            name, value, kind, False, "Zsh global and suffix aliases are read-only.", line_index
        )
    if not _NAME.fullmatch(name):
        return AliasDefinition(
            name,
            value,
            kind,
            False,
            "This alias name is outside AliasEdit's safe editable form.",
            line_index,
        )
    if name.casefold() == "aliasedit":
        return AliasDefinition(
            name, value, kind, False, "The aliasedit command name is reserved.", line_index
        )
    if name.casefold().startswith("__ae_"):
        return AliasDefinition(
            name,
            value,
            kind,
            False,
            "The __ae_ prefix is reserved for shell integration.",
            line_index,
        )
    return AliasDefinition(name, value, kind, True, "", line_index)


def parse_shell_alias_listing(data: bytes | str, shell: str) -> list[AliasDefinition]:
    """Decode shell alias data without executing values or parsing Zsh source output."""
    if shell not in {"bash", "zsh"}:
        raise ValueError("AliasEdit supports Bash and Zsh alias listings.")
    raw = data if isinstance(data, bytes) else data.encode("utf-8", errors="surrogateescape")
    if shell == "zsh" and raw.startswith(_ZSH_LISTING_HEADER + b"\0"):
        return _parse_zsh_alias_listing(raw)
    if b"\0" in raw:
        raise ValueError("Shell alias listings cannot contain NUL characters.")
    text = raw.decode("utf-8", errors="surrogateescape")
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    tokens = list(lexer)
    rows: list[AliasDefinition] = []
    cursor = 0
    while cursor < len(tokens):
        if tokens[cursor] != "alias":
            raise ValueError("The shell returned an unrecognized alias listing.")
        cursor += 1
        kind = "regular"
        if cursor < len(tokens) and tokens[cursor] in {"-g", "-s"}:
            flag = tokens[cursor]
            kind = "global" if flag == "-g" else "suffix"
            cursor += 1
        if cursor >= len(tokens):
            raise ValueError("The shell returned an incomplete alias listing.")
        assignment = tokens[cursor]
        cursor += 1
        name, separator, value = assignment.partition("=")
        if not separator:
            raise ValueError("The shell returned an incomplete alias definition.")
        rows.append(_definition(name, value, kind))
    return _mark_duplicates(rows)


def _parse_zsh_alias_listing(data: bytes) -> list[AliasDefinition]:
    if not data.endswith(b"\0"):
        raise ValueError("The Zsh alias listing is incomplete.")
    fields = data[:-1].split(b"\0")
    if not fields or fields[0] != _ZSH_LISTING_HEADER:
        raise ValueError("The Zsh alias listing has an unsupported protocol header.")
    records = fields[1:]
    if not records or records[-1] != b"END":
        raise ValueError("The Zsh alias listing has no complete end record.")
    records = records[:-1]
    if len(records) % 3:
        raise ValueError("The Zsh alias listing contains an incomplete alias record.")
    rows: list[AliasDefinition] = []
    for index in range(0, len(records), 3):
        kind = _ZSH_LISTING_KINDS.get(records[index])
        name = records[index + 1]
        if kind is None or not name:
            raise ValueError("The Zsh alias listing contains an invalid alias record.")
        rows.append(
            _definition(
                name.decode("utf-8", errors="surrogateescape"),
                records[index + 2].decode("utf-8", errors="surrogateescape"),
                kind,
            )
        )
    return _mark_duplicates(rows)


def _mark_duplicates(rows: list[AliasDefinition]) -> list[AliasDefinition]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.name] = counts.get(row.name, 0) + 1
    return [
        AliasDefinition(
            row.name,
            row.value,
            row.kind,
            False if counts[row.name] > 1 else row.editable,
            "Duplicate alias definitions are read-only." if counts[row.name] > 1 else row.reason,
            row.line_index,
        )
        for row in rows
    ]


def encode_managed_alias(name: str, value: str, *, kind: str = "regular") -> str:
    """Serialize an alias as shell data without expanding its value."""
    validate_alias_name(name)
    validate_alias_value(value)
    if kind not in {"regular", "global", "suffix"}:
        raise ValueError("Unsupported alias type.")
    flag = {"regular": "", "global": "-g ", "suffix": "-s "}[kind]
    raw = value.encode("utf-8", errors="surrogateescape")
    escaped = "".join(f"\\x{byte:02x}" for byte in raw)
    return f"alias {flag}{name}=$'{escaped}'"


def _decode_managed_value(value: str) -> str:
    raw = bytes(int(value[index + 2 : index + 4], 16) for index in range(0, len(value), 4))
    return raw.decode("utf-8", errors="surrogateescape")


def _lines(text: str) -> list[ConfigLine]:
    result: list[ConfigLine] = []
    start = 0
    for match in _LINE_ENDING.finditer(text):
        result.append(ConfigLine(text[start : match.start()], match.group()))
        start = match.end()
    if start < len(text):
        result.append(ConfigLine(text[start:], ""))
    return result


class AliasFileDocument:
    """A startup file that updates only its AliasEdit managed alias block."""

    def __init__(self, lines: list[ConfigLine] | None = None) -> None:
        self.lines = list(lines or [])

    @classmethod
    def from_text(cls, text: str) -> AliasFileDocument:
        return cls(_lines(text))

    @classmethod
    def from_bytes(cls, data: bytes) -> AliasFileDocument:
        return cls.from_text(data.decode("utf-8", errors="surrogateescape"))

    def to_text(self) -> str:
        return "".join(line.render() for line in self.lines)

    def to_bytes(self) -> bytes:
        return self.to_text().encode("utf-8", errors="surrogateescape")

    def clone(self) -> AliasFileDocument:
        return AliasFileDocument.from_text(self.to_text())

    def _block(self) -> tuple[int, int] | None:
        start_hits: list[int] = []
        end_hits: list[int] = []
        for index, line in enumerate(self.lines):
            if _ALIAS_START in line.content:
                if line.content != _ALIAS_START:
                    raise ValueError("AliasEdit managed alias markers are malformed.")
                start_hits.append(index)
            if _ALIAS_END in line.content:
                if line.content != _ALIAS_END:
                    raise ValueError("AliasEdit managed alias markers are malformed.")
                end_hits.append(index)
        if not start_hits and not end_hits:
            return None
        if len(start_hits) != 1 or len(end_hits) != 1 or start_hits[0] >= end_hits[0]:
            raise ValueError("AliasEdit managed alias markers are malformed or duplicated.")
        return start_hits[0], end_hits[0]

    def aliases(self) -> list[AliasDefinition]:
        block = self._block()
        if block is None:
            return []
        start, end = block
        rows: list[AliasDefinition] = []
        for index in range(start + 1, end):
            line = self.lines[index]
            match = _MANAGED_ALIAS.fullmatch(line.content)
            if match is not None:
                kind = {None: "regular", "-g": "global", "-s": "suffix"}[match.group("kind")]
                row = _definition(
                    match.group("name"),
                    _decode_managed_value(match.group("value")),
                    kind,
                    index,
                )
                rows.append(row)
                continue
            if not line.content.strip() or line.content.lstrip().startswith("#"):
                continue
            try:
                parsed = parse_shell_alias_listing(line.content, "zsh")
            except ValueError:
                continue
            if len(parsed) == 1:
                row = parsed[0]
                kind = row.kind
                rows.append(
                    AliasDefinition(
                        row.name,
                        row.value,
                        kind,
                        False,
                        "Only AliasEdit's literal managed format is editable.",
                        index,
                    )
                )
        return _mark_duplicates(rows)

    def warnings(self) -> list[str]:
        block = self._block()
        if block is None:
            return []
        start, end = block
        warnings = []
        known = {row.line_index for row in self.aliases()}
        for index in range(start + 1, end):
            line = self.lines[index]
            if index in known or not line.content.strip() or line.content.lstrip().startswith("#"):
                continue
            warnings.append(
                f"Unrecognized managed-block content on line {index + 1}; left unchanged."
            )
        return warnings

    def apply_changes(self, changes: list[AliasChange]) -> None:
        seen: set[str] = set()
        for change in changes:
            if change.name in seen:
                raise ValueError("A change set cannot update one alias more than once.")
            seen.add(change.name)
            validate_alias_value(change.new_value or "")
            matches = [row for row in self.aliases() if row.name == change.name]
            if change.old_value is None:
                validate_alias_name(change.name)
                if matches:
                    raise ValueError(f"Alias {change.name!r} already exists.")
                if change.new_value is None:
                    raise ValueError("A new alias needs a value.")
                block = self._ensure_block()
                ending = self._preferred_ending()
                self.lines.insert(
                    block[1],
                    ConfigLine(encode_managed_alias(change.name, change.new_value), ending),
                )
                continue
            if len(matches) != 1 or not matches[0].editable:
                raise ValueError(f"Alias {change.name!r} is missing, duplicated, or read-only.")
            current = matches[0]
            if current.value != change.old_value:
                raise ValueError(f"Alias {change.name!r} changed while it was being edited.")
            if change.new_value == change.old_value:
                continue
            if change.new_value is None:
                if current.line_index is None:
                    raise ValueError("The selected alias has no editable managed line.")
                del self.lines[current.line_index]
            else:
                if current.line_index is None:
                    raise ValueError("The selected alias has no editable managed line.")
                old = self.lines[current.line_index]
                self.lines[current.line_index] = ConfigLine(
                    encode_managed_alias(change.name, change.new_value), old.ending
                )

    def _ensure_block(self) -> tuple[int, int]:
        block = self._block()
        if block is not None:
            return block
        ending = self._preferred_ending()
        if self.lines and not self.lines[-1].ending:
            previous = self.lines[-1]
            self.lines[-1] = ConfigLine(previous.content, ending)
        if self.lines and self.lines[-1].content:
            self.lines.append(ConfigLine("", ending))
        start = len(self.lines)
        self.lines.extend((ConfigLine(_ALIAS_START, ending), ConfigLine(_ALIAS_END, ending)))
        return start, start + 1

    def _preferred_ending(self) -> str:
        return next((line.ending for line in self.lines if line.ending), "\n")


class AliasModel:
    """An editable view of alias definitions with an explicit change set."""

    def __init__(self, rows: list[AliasDefinition]) -> None:
        marked = _mark_duplicates(rows)
        self._source: dict[str, AliasDefinition] = {}
        self._order: list[str] = []
        self._initial: dict[str, str] = {}
        self._values: dict[str, str | None] = {}
        self._editable: dict[str, bool] = {}
        for row in marked:
            if row.name not in self._source:
                self._source[row.name] = row
                self._order.append(row.name)
                self._initial[row.name] = row.value
                self._values[row.name] = row.value
                self._editable[row.name] = row.editable

    def clone(self) -> AliasModel:
        copy = object.__new__(AliasModel)
        copy._source = dict(self._source)
        copy._order = list(self._order)
        copy._initial = dict(self._initial)
        copy._values = dict(self._values)
        copy._editable = dict(self._editable)
        return copy

    @property
    def names(self) -> list[str]:
        return [name for name in self._order if self._values.get(name) is not None]

    def get(self, name: str) -> str | None:
        return self._values.get(name)

    def is_editable(self, name: str) -> bool:
        return self._editable.get(name, name not in self._initial)

    def reason(self, name: str) -> str:
        row = self._source.get(name)
        return row.reason if row is not None else ""

    def definitions(self) -> list[AliasDefinition]:
        rows: list[AliasDefinition] = []
        for name in self.names:
            value = self._values[name]
            assert value is not None
            source = self._source.get(name)
            if source is None:
                rows.append(AliasDefinition(name, value))
            else:
                rows.append(
                    AliasDefinition(
                        name,
                        value,
                        source.kind,
                        self._editable[name],
                        source.reason,
                        source.line_index,
                    )
                )
        return rows

    def set(self, name: str, value: str) -> None:
        validate_alias_name(name)
        validate_alias_value(value)
        if name in self._initial and not self._editable[name]:
            raise ValueError(self.reason(name) or f"Alias {name!r} is read-only.")
        if name not in self._values:
            self._order.append(name)
        self._values[name] = value

    def unset(self, name: str) -> None:
        if name not in self._values or self._values[name] is None:
            raise ValueError(f"Alias {name!r} does not exist.")
        if not self.is_editable(name):
            raise ValueError(self.reason(name) or f"Alias {name!r} is read-only.")
        self._values[name] = None

    def changes(self) -> list[AliasChange]:
        changes: list[AliasChange] = []
        for name in self._order:
            old_exists = name in self._initial
            new_value = self._values.get(name)
            new_exists = new_value is not None
            old_value = self._initial.get(name)
            if old_exists == new_exists and old_value == new_value:
                continue
            if old_exists and not self._editable[name]:
                raise ValueError(f"Alias {name!r} is read-only.")
            changes.append(
                AliasChange(
                    name, old_value if old_exists else None, new_value if new_exists else None
                )
            )
        return changes


def display_alias_value(value: str, *, limit: int = 100) -> str:
    """Render alias text without allowing control characters to reach a terminal."""
    pieces: list[str] = []
    for char in value:
        if char == "\n":
            pieces.append("\\n")
        elif char == "\t":
            pieces.append("\\t")
        elif char.isprintable():
            pieces.append(char)
        else:
            codepoint = ord(char)
            if codepoint <= 0xFF:
                pieces.append(f"\\x{codepoint:02x}")
            elif codepoint <= 0xFFFF:
                pieces.append(f"\\u{codepoint:04x}")
            else:
                pieces.append(f"\\U{codepoint:08x}")
    rendered = "".join(pieces)
    if len(rendered) > limit:
        return rendered[: max(0, limit - 1)] + "…"
    return rendered
