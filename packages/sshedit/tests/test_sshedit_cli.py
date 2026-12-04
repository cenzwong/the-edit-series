import json
import stat

from sshedit_cli import cli
from sshedit_cli.model import SSHConfigDocument


def test_list_json_and_show_include_read_only_sections(tmp_path, monkeypatch, capsys) -> None:
    config = tmp_path / "config"
    config.write_text(
        "User shared\n"
        "Host work\n  HostName work.example.test\n"
        "Host *.example.test\n  User wildcard\n"
        'Match exec "true"\n  User conditional\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "DEFAULT_CONFIG_FILE", config)

    status = cli.main(["list", "--search", "example", "--json"])
    rows = json.loads(capsys.readouterr().out)
    assert status == 0
    assert [(row["line"], row["kind"], row["editable"]) for row in rows] == [
        (2, "host", True),
        (4, "host", False),
    ]

    assert cli.main(["show", "--line", "2"]) == 0
    assert "Host work\n  HostName work.example.test\n" in capsys.readouterr().out


def test_list_missing_config_is_empty_without_creating_file(tmp_path, monkeypatch, capsys) -> None:
    config = tmp_path / "config"
    monkeypatch.setattr(cli, "DEFAULT_CONFIG_FILE", config)

    assert cli.main(["list", "--json"]) == 0
    assert capsys.readouterr().out == "[]\n"
    assert not config.exists()


def test_cancelled_confirmation_leaves_config_unchanged(tmp_path, monkeypatch, capsys) -> None:
    config = tmp_path / "config"
    original = b"Host work\n  User deploy\n"
    config.write_bytes(original)
    monkeypatch.setattr(cli, "DEFAULT_CONFIG_FILE", config)
    proposed = SSHConfigDocument.from_bytes(original)
    proposed.rename_host(0, "release")
    monkeypatch.setattr(cli, "edit", lambda _document: proposed)
    monkeypatch.setattr(cli, "_confirm", lambda _message: False)

    status = cli.main(["edit"])

    assert status == cli.EXIT_CANCELLED
    assert config.read_bytes() == original
    assert "Cancelled" in capsys.readouterr().err


def test_confirmed_update_writes_only_proposed_change(tmp_path, monkeypatch, capsys) -> None:
    config = tmp_path / "config"
    original = b"Host work\n  User deploy\n# keep\n"
    config.write_bytes(original)
    monkeypatch.setattr(cli, "DEFAULT_CONFIG_FILE", config)
    proposed = SSHConfigDocument.from_bytes(original)
    proposed.rename_host(0, "release")
    confirmations = []
    monkeypatch.setattr(cli, "edit", lambda _document: proposed)
    monkeypatch.setattr(cli, "_confirm", lambda message: confirmations.append(message) or True)

    assert cli.main(["edit"]) == 0
    assert config.read_bytes() == b"Host release\n  User deploy\n# keep\n"
    assert confirmations == ["Apply this complete SSH config change?"]
    assert "Host work" in capsys.readouterr().err


def test_confirmed_creation_uses_private_mode(tmp_path, monkeypatch):
    config = tmp_path / "config"
    monkeypatch.setattr(cli, "DEFAULT_CONFIG_FILE", config)
    proposed = SSHConfigDocument()
    proposed.add_host("work")
    monkeypatch.setattr(cli, "edit", lambda _document: proposed)
    monkeypatch.setattr(cli, "_confirm", lambda _message: True)

    assert cli.main(["edit"]) == 0
    assert config.read_bytes() == b"Host work\n"
    assert stat.S_IMODE(config.stat().st_mode) == 0o600


def test_concurrent_update_after_preview_is_not_overwritten(tmp_path, monkeypatch, capsys) -> None:
    config = tmp_path / "config"
    original = b"Host work\n  User deploy\n"
    external = b"Host other\n  User external\n"
    config.write_bytes(original)
    monkeypatch.setattr(cli, "DEFAULT_CONFIG_FILE", config)
    proposed = SSHConfigDocument.from_bytes(original)
    proposed.rename_host(0, "release")
    monkeypatch.setattr(cli, "edit", lambda _document: proposed)
    monkeypatch.setattr(cli, "_confirm", lambda _message: True)

    real_write = cli.safe_write_config_file

    def race(path, expected, content):
        config.write_bytes(external)
        return real_write(path, expected, content)

    monkeypatch.setattr(cli, "safe_write_config_file", race)

    assert cli.main(["edit"]) == cli.EXIT_FAILURE
    assert config.read_bytes() == external
    assert "changed after it was read" in capsys.readouterr().err
