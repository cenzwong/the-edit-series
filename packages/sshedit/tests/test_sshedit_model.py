import pytest

from sshedit_cli.model import SSHConfigDocument


def test_parse_and_serialize_preserve_bytes_line_endings_and_quotes() -> None:
    source = (
        b"# header\r\n"
        b'Include "conf.d/*.conf"\r\n'
        b"Host work\r\n"
        b'  HostName "build host.example"\r\n'
        b"  ProxyCommand printf '%s' \"$SSH_ORIGINAL_COMMAND\"\r"
        b'Match exec "test -n $SSH_CONNECTION"\n'
        b"  User deploy"
    )

    document = SSHConfigDocument.from_bytes(source)

    assert document.to_bytes() == source
    blocks = document.blocks()
    assert [block.kind for block in blocks] == ["global", "host", "match"]
    assert blocks[1].alias == "work"
    assert blocks[1].editable
    assert not blocks[2].editable


@pytest.mark.parametrize(
    ("header", "reason_fragment"),
    [
        ("Host *.example.test", "Wildcard"),
        ("Host !blocked.example.test", "Wildcard"),
        ("Host one two", "single literal"),
        ('Host "quoted.example.test"', "quoted"),
        ("Host repeated.example.test", "Duplicate"),
    ],
)
def test_ambiguous_and_duplicate_host_headers_are_read_only(
    header: str, reason_fragment: str
) -> None:
    source = f"{header}\n  HostName 192.0.2.1\n"
    if header.startswith("Host repeated"):
        source += "Host REPEATED.example.test\n  User other\n"

    blocks = SSHConfigDocument.from_text(source).blocks()
    host_blocks = [block for block in blocks if block.kind == "host"]

    assert host_blocks
    assert not any(block.editable for block in host_blocks)
    assert all(reason_fragment.casefold() in block.reason.casefold() for block in host_blocks)
    if reason_fragment != "Duplicate":
        assert all(block.alias is None for block in host_blocks)


def test_add_host_preserves_global_include_and_precedes_existing_sections() -> None:
    source = "# preamble\nInclude conf.d/*.conf\nHost *.example.test\n  User shared\n"
    document = SSHConfigDocument.from_text(source)

    header_index = document.add_host("build.example.test")

    assert document.to_text() == (
        "# preamble\nInclude conf.d/*.conf\nHost build.example.test\n"
        "Host *.example.test\n  User shared\n"
    )
    assert document.stanza(header_index).alias == "build.example.test"


def test_adding_to_global_config_without_final_newline_keeps_all_existing_text() -> None:
    document = SSHConfigDocument.from_text("HostName default.example.test")

    document.add_host("work")

    assert document.to_text() == "HostName default.example.test\nHost work\n"


def test_rename_edit_remove_directive_and_remove_stanza_are_scoped() -> None:
    source = (
        "# keep\nHost old # header note\n  User deploy\n  Port 22\n"
        "  # keep this note\n\nHost next\n  User other\n"
    )
    document = SSHConfigDocument.from_text(source)
    selected = document.blocks()[0].header_index
    assert selected == 1

    document.rename_host(selected, "new")
    user_line, _ = document.directives(selected)[0]
    document.edit_directive(selected, user_line, "release")
    port_line, _ = document.directives(selected)[1]
    document.remove_directive(selected, port_line)

    assert document.to_text() == (
        "# keep\nHost new # header note\n  User release\n  # keep this note\n\n"
        "Host next\n  User other\n"
    )
    document.remove_host(selected)
    assert document.to_text() == "# keep\n  # keep this note\n\nHost next\n  User other\n"


def test_duplicate_aliases_are_case_insensitive_and_not_editable() -> None:
    document = SSHConfigDocument.from_text("Host Work\n  User one\nHost work\n  User two\n")

    assert document.duplicate_aliases() == {"work": (1, 3)}
    assert all(not block.editable for block in document.blocks())
    with pytest.raises(ValueError, match="Duplicate"):
        document.rename_host(0, "renamed")


def test_include_is_visible_but_cannot_be_changed_or_removed() -> None:
    document = SSHConfigDocument.from_text("Host work\n  Include conf.d/work.conf\n  User deploy\n")
    header = 0
    include_line = document.directives(header)[0][0]

    with pytest.raises(ValueError, match="Include"):
        document.edit_directive(header, include_line, "other.conf")
    with pytest.raises(ValueError, match="Include"):
        document.remove_directive(header, include_line)
    with pytest.raises(ValueError, match="contains Include"):
        document.remove_host(header)

    assert document.to_text() == "Host work\n  Include conf.d/work.conf\n  User deploy\n"


def test_editing_another_option_keeps_include_text_and_position() -> None:
    document = SSHConfigDocument.from_text("Host work\n  Include conf.d/work.conf\n  User deploy\n")
    user_line, _ = document.directives(0)[1]

    document.edit_directive(0, user_line, "release")

    assert document.to_text() == ("Host work\n  Include conf.d/work.conf\n  User release\n")


@pytest.mark.parametrize("alias", ["", "two names", "*.example.test", "!blocked", "bad#name"])
def test_invalid_aliases_are_rejected(alias: str) -> None:
    with pytest.raises(ValueError):
        SSHConfigDocument().add_host(alias)


def test_include_cannot_be_added_and_values_must_remain_one_line() -> None:
    document = SSHConfigDocument.from_text("Host work\n")

    with pytest.raises(ValueError, match="Include"):
        document.add_directive(0, "Include", "other.conf")
    for invalid_value in ("deploy\nHost injected", "deploy\x85value"):
        with pytest.raises(ValueError, match="one printable line"):
            document.add_directive(0, "User", invalid_value)
