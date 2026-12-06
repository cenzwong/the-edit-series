from __future__ import annotations

import pytest

from aliasedit_cli.model import (
    AliasChange,
    AliasFileDocument,
    AliasModel,
    display_alias_value,
    encode_managed_alias,
    parse_shell_alias_listing,
)


def test_parse_shell_listing_preserves_quotes_and_multiline_values() -> None:
    listing = (
        b"alias empty=''\n"
        b"alias multi='echo first\necho second'\n"
        b"alias quoted='printf '\\''single quoted'\\'''\n"
        b"alias -g WORD='--color=auto'\n"
        b"alias -s txt='less'\n"
        b"alias aliasedit='reserved'\n"
    )

    rows = parse_shell_alias_listing(listing, "bash")

    assert [(row.name, row.value) for row in rows[:3]] == [
        ("empty", ""),
        ("multi", "echo first\necho second"),
        ("quoted", "printf 'single quoted'"),
    ]
    assert [(row.name, row.kind, row.editable) for row in rows[3:5]] == [
        ("WORD", "global", False),
        ("txt", "suffix", False),
    ]
    assert rows[5].editable is False


def test_parse_zsh_listing_preserves_alias_values_as_literal_data() -> None:
    value = "printf 'single quote'\necho $(touch /tmp/should-not-run)"
    listing = b"ALIASEDIT-LIST/1\0" + b"R\0build\0" + value.encode() + b"\0S\0txt\0less\0END\0"

    rows = parse_shell_alias_listing(listing, "zsh")

    assert [(row.name, row.value, row.kind, row.editable) for row in rows] == [
        ("build", value, "regular", True),
        ("txt", "less", "suffix", False),
    ]


@pytest.mark.parametrize(
    "listing",
    [
        b"ALIASEDIT-LIST/1\0END",
        b"ALIASEDIT-LIST/1\0R\0name\0END\0",
        b"ALIASEDIT-LIST/1\0X\0name\0value\0END\0",
        b"ALIASEDIT-LIST/1\0R\0\0value\0END\0",
    ],
)
def test_parse_zsh_listing_rejects_malformed_data(listing: bytes) -> None:
    with pytest.raises(ValueError):
        parse_shell_alias_listing(listing, "zsh")


def test_parse_zsh_listing_marks_duplicate_aliases_read_only() -> None:
    listing = b"ALIASEDIT-LIST/1\0R\0repeat\0one\0R\0repeat\0two\0END\0"

    rows = parse_shell_alias_listing(listing, "zsh")

    assert [row.value for row in rows] == ["one", "two"]
    assert all(not row.editable for row in rows)


@pytest.mark.parametrize(
    "listing", [b"not an alias listing\n", b"alias missing\n", b"alias a=1\0bad"]
)
def test_parse_shell_listing_rejects_untrusted_or_incomplete_data(listing: bytes) -> None:
    with pytest.raises(ValueError):
        parse_shell_alias_listing(listing, "bash")


def test_managed_alias_encoding_round_trips_arbitrary_non_nul_text() -> None:
    value = "printf '%s\\n' 'snowman ☃'\nnext"
    encoded = encode_managed_alias("build.local", value)
    document = AliasFileDocument.from_text(
        f"# >>> aliasedit managed aliases >>>\n{encoded}\n# <<< aliasedit managed aliases <<<\n"
    )

    row = document.aliases()[0]

    assert row.name == "build.local"
    assert row.value == value
    assert row.editable is True


def test_document_edits_only_managed_block_and_preserves_crlf() -> None:
    start = "# >>> aliasedit managed aliases >>>"
    end = "# <<< aliasedit managed aliases <<<"
    original = (
        b"# user header\r\nexport KEEP=1\r\n"
        + start.encode()
        + b"\r\n"
        + encode_managed_alias("old", "echo before").encode()
        + b"\r\n# local note\r\n"
        + end.encode()
        + b"\r\n# user footer"
    )
    document = AliasFileDocument.from_bytes(original)
    model = AliasModel(document.aliases())
    model.set("old", "echo after")
    model.set("new", "printf 'created'")
    proposed = document.clone()
    proposed.apply_changes(model.changes())

    saved = proposed.to_bytes()
    assert saved.startswith(b"# user header\r\nexport KEEP=1\r\n")
    assert saved.endswith(b"\r\n# user footer")
    assert b"# local note\r\n" in saved
    assert b"\n" not in saved.replace(b"\r\n", b"")
    assert {row.name: row.value for row in proposed.aliases()} == {
        "old": "echo after",
        "new": "printf 'created'",
    }


def test_unrecognized_managed_content_is_reported_and_left_unchanged() -> None:
    text = (
        "# >>> aliasedit managed aliases >>>\n"
        "echo do-not-run\n"
        "# <<< aliasedit managed aliases <<<\n"
    )
    document = AliasFileDocument.from_text(text)

    assert document.warnings() == ["Unrecognized managed-block content on line 2; left unchanged."]
    assert document.to_text() == text


def test_duplicate_aliases_are_read_only_and_marker_errors_are_rejected() -> None:
    encoded = encode_managed_alias("repeat", "echo one")
    document = AliasFileDocument.from_text(
        f"# >>> aliasedit managed aliases >>>\n{encoded}\n{encoded}\n"
        "# <<< aliasedit managed aliases <<<\n"
    )

    assert all(not row.editable for row in document.aliases())
    with pytest.raises(ValueError, match="duplicated"):
        document.apply_changes([AliasChange("repeat", "echo one", "echo two")])
    with pytest.raises(ValueError, match="malformed"):
        AliasFileDocument.from_text("# >>> aliasedit managed aliases >>>\n").aliases()


def test_alias_model_tracks_add_update_remove_and_cancels_new_aliases() -> None:
    model = AliasModel(parse_shell_alias_listing("alias old='before'", "bash"))
    model.set("old", "after")
    model.set("added", "new value")
    model.set("temporary", "gone")
    model.unset("temporary")

    assert model.changes() == [
        AliasChange("old", "before", "after"),
        AliasChange("added", None, "new value"),
    ]
    model.unset("old")
    assert model.changes()[0] == AliasChange("old", "before", None)


def test_terminal_display_escapes_controls_without_changing_source() -> None:
    value = "safe\x1b[31m\nline\t"

    assert display_alias_value(value) == r"safe\x1b[31m\nline\t"
    assert display_alias_value("x" * 20, limit=5) == "xxxx…"
