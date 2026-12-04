"""Escape untrusted config text before displaying it in a terminal."""

from __future__ import annotations


def safe_terminal(text: str, *, preserve_newlines: bool = False) -> str:
    output = []
    for char in text:
        if char == "\n" and preserve_newlines:
            output.append(char)
        elif char == "\t":
            output.append("\\t")
        elif char.isprintable():
            output.append(char)
        else:
            codepoint = ord(char)
            if codepoint <= 0xFF:
                output.append(f"\\x{codepoint:02x}")
            elif codepoint <= 0xFFFF:
                output.append(f"\\u{codepoint:04x}")
            else:
                output.append(f"\\U{codepoint:08x}")
    return "".join(output)
