import json
from pathlib import Path

from gitedit_cli import cli
from gitedit_cli.model import GitConfigEntry
from gitedit_cli.store import FileSnapshot


class _Backend:
    def list(self, scope: str) -> list[GitConfigEntry]:
        return [
            GitConfigEntry(
                "credential.helper",
                "secret-helper output",
                scope,
                "file:/tmp/config",
                Path("/tmp/config"),
                False,
                "Likely credential-bearing values are masked and read-only.",
                True,
            ),
            GitConfigEntry(
                "http.https://alice:password@example.test/.extraheader",
                "Authorization: Basic hidden",
                scope,
                "file:/tmp/config",
                Path("/tmp/config"),
                False,
                "Likely credential-bearing values are masked and read-only.",
                True,
            ),
        ]


def test_list_json_redacts_sensitive_values(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "GitConfigBackend", _Backend)

    assert cli.main(["list", "--scope", "global", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)

    assert result["settings"][0]["value"] == "<redacted>"
    assert "secret-helper output" not in json.dumps(result)
    assert "password@example" not in json.dumps(result)
    assert result["settings"][1]["key"] == "http.<redacted>.extraheader"


def test_diff_redacts_sensitive_lines_and_shows_unrelated_changes(capsys, tmp_path: Path) -> None:
    target = tmp_path / "config"
    before = b'[credential]\n\thelper = "secret before"\n[user]\n\tname = Alice\n'
    after = b'[credential]\n\thelper = "secret after"\n[user]\n\tname = Bob\n'

    cli._preview_diff(
        target,
        FileSnapshot(before, None),
        after,
        [],
    )
    output = capsys.readouterr().err

    assert "secret before" not in output
    assert "secret after" not in output
    assert "Alice" in output
    assert "Bob" in output
    assert "<redacted>" in output


def test_review_redacts_url_user_info_in_config_header(capsys, tmp_path: Path) -> None:
    target = tmp_path / "config"
    before = b'[url "https://alice:password@example.test/"]\n\tinsteadOf = host:\n'

    cli._preview_diff(target, FileSnapshot(b"", None), before, [])
    output = capsys.readouterr().err

    assert "alice" not in output
    assert "password@example" not in output
    assert "<redacted>" in output


def test_review_redacts_url_user_info_in_http_section_header(capsys, tmp_path: Path) -> None:
    target = tmp_path / "config"
    before = b'[http "https://alice:password@example.test"]\n\textraHeader = Basic secret\n'

    cli._preview_diff(target, FileSnapshot(b"", None), before, [])
    output = capsys.readouterr().err

    assert "alice" not in output
    assert "password@example" not in output
    assert "Basic secret" not in output


def test_review_redacts_entire_multiline_credential_value() -> None:
    config = (
        b'[credential]\n\thelper = "first line\n'
        b'  second "quoted" line\n'
        b'  final line"\n[user]\n\tname = Alice\n'
    )

    redacted = cli._redact_config(config)

    assert "first line" not in redacted
    assert "second" not in redacted
    assert "final line" not in redacted
    assert "name = Alice" in redacted


def test_parser_requires_explicit_scope() -> None:
    args = cli.parser().parse_args(["list", "--scope", "local"])
    assert args.command == "list"
    assert args.scope == "local"
