from pathlib import Path

import pytest

from gitedit_cli.model import (
    key_identity,
    key_is_sensitive,
    parse_config_list,
    validate_key,
    validate_value,
)


def _row(scope: str, origin: str, key: str, value: str) -> bytes:
    return (
        scope.encode()
        + b"\0"
        + origin.encode()
        + b"\0"
        + key.encode()
        + b"\n"
        + value.encode()
        + b"\0"
    )


def test_parse_preserves_newlines_and_marks_multiline_values_read_only(tmp_path: Path) -> None:
    target = tmp_path / "config"
    data = _row("global", f"file:{target}", "user.name", "First\nSecond")

    [entry] = parse_config_list(data, expected_scope="global", target_paths={target})

    assert entry.value == "First\nSecond"
    assert not entry.editable
    assert "line breaks" in entry.reason


def test_parse_marks_included_and_include_directives_read_only_without_redaction(
    tmp_path: Path,
) -> None:
    target = tmp_path / "config"
    include = tmp_path / "included"
    data = _row("global", f"file:{include}", "user.email", "person@example.test")
    data += _row("global", f"file:{target}", "include.path", str(include))

    entries = parse_config_list(data, expected_scope="global", target_paths={target})

    assert entries[0].display_value == "person@example.test"
    assert not entries[0].editable
    assert "included" in entries[0].reason
    assert entries[1].display_value == str(include)
    assert entries[1].redacted is False
    assert not entries[1].editable
    assert "Include directives" in entries[1].reason


def test_duplicate_settings_are_read_only_but_subsection_case_is_preserved(tmp_path: Path) -> None:
    target = tmp_path / "config"
    data = _row("local", f"file:{target}", "remote.origin.url", "https://one.test")
    data += _row("local", f"file:{target}", "remote.origin.URL", "https://two.test")
    data += _row(
        "local", f"file:{target}", "remote.Origin.fetch", "+refs/heads/*:refs/remotes/origin/*"
    )

    entries = parse_config_list(data, expected_scope="local", target_paths={target})

    assert not entries[0].editable
    assert not entries[1].editable
    assert "Repeated" in entries[0].reason
    assert entries[2].editable
    assert key_identity("remote.Origin.fetch") != key_identity("remote.origin.fetch")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("credential.helper", "!helper with token"),
        ("http.https://example.test.extraheader", "Authorization: Bearer abc"),
        ("custom.apiKey", "abc"),
        ("url.https://user:password@example.test/.insteadOf", "host:"),
        ("custom.url", "https://user:password@example.test/path"),
    ],
)
def test_likely_credentials_are_masked_and_read_only(tmp_path: Path, key: str, value: str) -> None:
    target = tmp_path / "config"
    data = _row("global", f"file:{target}", key, value)

    [entry] = parse_config_list(data, expected_scope="global", target_paths={target})

    assert entry.redacted
    assert entry.display_value == "<redacted>"
    assert not entry.editable


def test_parser_rejects_incomplete_or_unrecognized_git_output(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="incomplete"):
        parse_config_list(
            b"global\0file:x\0user.name\nA", expected_scope="global", target_paths=set()
        )
    with pytest.raises(ValueError, match="unrecognized"):
        parse_config_list(
            b"global\0file:x\0user.name\nA\0extra\0",
            expected_scope="global",
            target_paths=set(),
        )


@pytest.mark.parametrize(
    "key", ["", "no-dot", "include.path", "includeIf.gitdir.path", "1name.key"]
)
def test_key_validation_rejects_unsupported_keys(key: str) -> None:
    with pytest.raises(ValueError):
        validate_key(key)


@pytest.mark.parametrize("value", ["two\nlines", "carriage\rreturn", "contains\0nul"])
def test_value_validation_rejects_control_delimiters(value: str) -> None:
    with pytest.raises(ValueError):
        validate_value("user.name", value)


def test_secret_detection_is_available_to_other_layers() -> None:
    assert key_is_sensitive("http.extraheader", "Authorization: Basic secret")


def test_url_user_info_in_config_key_is_redacted_from_display_key(tmp_path: Path) -> None:
    target = tmp_path / "config"
    key = "http.https://alice:password@example.test/.extraheader"
    data = _row("global", f"file:{target}", key, "Authorization: Basic secret")

    [entry] = parse_config_list(data, expected_scope="global", target_paths={target})

    assert entry.display_key == "http.<redacted>.extraheader"
    assert "alice" not in entry.display_key
    assert "password" not in repr(entry)
