"""Versioned NUL-delimited updates for the calling shell function."""

from __future__ import annotations

import os

from aliasedit_cli.model import AliasChange, validate_alias_name, validate_alias_value

PROTOCOL_HEADER = b"ALIASEDIT/1\0"


def encode_result(changes: list[AliasChange], status: int) -> bytes:
    """Encode a complete update, including a terminal status record."""
    if status not in {0, 1, 3, 4}:
        raise ValueError("Unsupported AliasEdit protocol status.")
    if status != 0 and changes:
        raise ValueError("A failed or cancelled result cannot contain alias changes.")
    output = bytearray(PROTOCOL_HEADER)
    seen: set[str] = set()
    for change in changes:
        validate_alias_name(change.name)
        if change.name in seen:
            raise ValueError("A protocol result cannot update one alias more than once.")
        seen.add(change.name)
        if change.old_value is not None:
            validate_alias_value(change.old_value)
        if change.new_value is not None:
            validate_alias_value(change.new_value)
        if change.old_value == change.new_value:
            raise ValueError("A protocol result must contain an actual alias change.")
        if change.old_value is None and change.new_value is None:
            raise ValueError("A new alias needs a value.")
        operation = "U" if change.new_value is None else "S"
        fields = (
            operation,
            change.name,
            "0" if change.old_value is None else "1",
            "" if change.old_value is None else change.old_value,
            "0" if change.new_value is None else "1",
            "" if change.new_value is None else change.new_value,
        )
        output.extend(_record(fields))
    output.extend(_record(("END", str(status), "", "", "", "")))
    return bytes(output)


def write_result(changes: list[AliasChange], status: int) -> None:
    """Write protocol bytes to stdout without text transcoding or extra output."""
    data = memoryview(encode_result(changes, status))
    while data:
        written = os.write(1, data)
        if written <= 0:
            raise OSError("Could not write the AliasEdit shell update.")
        data = data[written:]


def _record(fields: tuple[str, ...]) -> bytes:
    return b"".join(field.encode("utf-8", errors="surrogateescape") + b"\0" for field in fields)
