from __future__ import annotations

import io
import json

import aliasedit_cli.cli as cli
from aliasedit_cli.model import AliasChange, AliasModel, encode_managed_alias
from aliasedit_cli.tui import Cancelled


def test_config_list_reads_only_managed_alias_block(monkeypatch, tmp_path, capsys) -> None:
    path = tmp_path / ".bashrc"
    marker = tmp_path / "startup-was-executed"
    path.write_text(
        f"touch {marker}\n"
        "# >>> aliasedit managed aliases >>>\n"
        f"{encode_managed_alias('ll', 'ls -la')}\n"
        "# <<< aliasedit managed aliases <<<\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ALIASEDIT_SHELL_INTEGRATION", "bash")
    monkeypatch.setenv("ALIASEDIT_RC_FILE", str(path))

    assert cli.main(["list", "--scope", "config", "--json"]) == 0

    rows = json.loads(capsys.readouterr().out)
    assert rows == [
        {"name": "ll", "value": "ls -la", "kind": "regular", "editable": True, "reason": ""}
    ]
    assert not marker.exists()


def test_session_list_reads_alias_listing_only_with_shell_integration(monkeypatch, capsys) -> None:
    monkeypatch.setenv("ALIASEDIT_SHELL_INTEGRATION", "bash")
    monkeypatch.setattr(cli.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"alias ll='ls -la'\n")))

    assert cli.main(["__session_list", "--json", "--filter", "ll"]) == 0

    assert json.loads(capsys.readouterr().out)[0]["value"] == "ls -la"


def test_combined_list_labels_scopes_and_filters_alias_names(monkeypatch, tmp_path, capsys) -> None:
    path = tmp_path / ".bashrc"
    path.write_text(
        "# >>> aliasedit managed aliases >>>\n"
        f"{encode_managed_alias('persisted', 'echo saved')}\n"
        "# <<< aliasedit managed aliases <<<\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ALIASEDIT_SHELL_INTEGRATION", "bash")
    monkeypatch.setenv("ALIASEDIT_RC_FILE", str(path))
    monkeypatch.setattr(
        cli.sys,
        "stdin",
        io.TextIOWrapper(io.BytesIO(b"alias current='echo now'\n")),
    )

    assert cli.main(["__session_list", "--scope", "both", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {(row["scope"], row["name"]) for row in rows} == {
        ("session", "current"),
        ("config", "persisted"),
    }

    monkeypatch.setattr(
        cli.sys,
        "stdin",
        io.TextIOWrapper(io.BytesIO(b"alias current='echo now'\n")),
    )
    assert cli.main(["__session_list", "--scope", "both", "--filter", "current", "--json"]) == 0
    filtered = json.loads(capsys.readouterr().out)
    assert [(row["scope"], row["name"]) for row in filtered] == [("session", "current")]


def test_direct_session_list_requires_shell_function(monkeypatch, capsys) -> None:
    monkeypatch.delenv("ALIASEDIT_SHELL_INTEGRATION", raising=False)

    assert cli.main(["list", "--scope", "session"]) == cli.EXIT_CONFIG
    assert "installed shell function" in capsys.readouterr().err


def test_session_edit_returns_changes_through_protocol(monkeypatch) -> None:
    monkeypatch.setenv("ALIASEDIT_SHELL_INTEGRATION", "bash")
    monkeypatch.setattr(cli.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"alias old='before'\n")))
    protocol_results = []

    def fake_tty_edit(model: AliasModel) -> AliasModel:
        model.set("old", "after")
        model.set("new", "created")
        return model

    monkeypatch.setattr(cli, "_edit_on_tty", fake_tty_edit)
    monkeypatch.setattr(cli, "_confirm", lambda prompt: True)
    monkeypatch.setattr(
        cli, "write_result", lambda changes, status: protocol_results.append((changes, status))
    )

    assert cli._session_edit() == 0
    assert protocol_results == [
        ([AliasChange("old", "before", "after"), AliasChange("new", None, "created")], 0)
    ]


def test_cancelled_session_edit_emits_cancel_status(monkeypatch) -> None:
    monkeypatch.setenv("ALIASEDIT_SHELL_INTEGRATION", "bash")
    monkeypatch.setattr(cli.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"")))
    protocol_results = []

    def cancel(*args, **kwargs):
        raise Cancelled

    monkeypatch.setattr(cli, "_edit_on_tty", cancel)
    monkeypatch.setattr(
        cli, "write_result", lambda changes, status: protocol_results.append((changes, status))
    )

    assert cli._session_edit() == cli.EXIT_CANCELLED
    assert protocol_results == [([], cli.EXIT_CANCELLED)]


def test_edit_on_tty_redirects_and_restores_shell_protocol_fds(monkeypatch) -> None:
    model = AliasModel([])
    events = []
    monkeypatch.setattr(
        cli.os, "open", lambda path, flags: events.append(("open", path, flags)) or 90
    )
    monkeypatch.setattr(cli.os, "dup", lambda fd: events.append(("dup", fd)) or fd + 10)
    monkeypatch.setattr(
        cli.os, "dup2", lambda source, target: events.append(("dup2", source, target))
    )
    monkeypatch.setattr(cli.os, "close", lambda fd: events.append(("close", fd)))

    def fake_edit(actual: AliasModel, *, scope: str) -> AliasModel:
        assert actual is model
        assert scope == "session"
        assert events[-2:] == [("dup2", 90, 0), ("dup2", 90, 1)]
        return model

    monkeypatch.setattr(cli, "edit", fake_edit)

    assert cli._edit_on_tty(model) is model
    assert events[-5:] == [
        ("dup2", 10, 0),
        ("dup2", 11, 1),
        ("close", 10),
        ("close", 11),
        ("close", 90),
    ]


def test_session_edit_reports_missing_controlling_terminal(monkeypatch) -> None:
    monkeypatch.setenv("ALIASEDIT_SHELL_INTEGRATION", "bash")
    monkeypatch.setattr(cli.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"")))

    def no_tty(*args):
        raise OSError("no tty")

    monkeypatch.setattr(cli.os, "open", no_tty)
    protocol_results = []
    monkeypatch.setattr(
        cli, "write_result", lambda changes, status: protocol_results.append((changes, status))
    )

    assert cli._session_edit() == cli.EXIT_TERMINAL
    assert protocol_results == [([], cli.EXIT_TERMINAL)]
