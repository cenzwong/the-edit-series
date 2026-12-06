from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aliasedit_cli.model import parse_shell_alias_listing
from aliasedit_cli.shell import (
    INTEGRATION_END,
    INTEGRATION_START,
    _zsh_alias_listing_command,
    default_rc_file,
    shell_function,
    update_integration_block,
)


def test_default_startup_files_follow_shell_and_zdotdir() -> None:
    assert default_rc_file("bash", {"HOME": "/home/example"}) == Path("/home/example/.bashrc")
    assert default_rc_file(
        "zsh", {"HOME": "/home/example", "ZDOTDIR": "/home/example/zsh"}
    ) == Path("/home/example/zsh/.zshrc")
    with pytest.raises(ValueError):
        default_rc_file("fish", {"HOME": "/home/example"})


def test_integration_block_updates_and_removes_only_exact_markers() -> None:
    original = "# user config\r\n\r\n"
    block = shell_function("bash", "/bin/aliasedit", "/home/example/.bashrc")
    installed = update_integration_block(original, block)

    assert installed.startswith(original)
    assert installed.count(INTEGRATION_START) == installed.count(INTEGRATION_END) == 1
    assert "exec {__ALIASEDIT_INTERNAL_FD}" not in installed
    assert "eval " not in installed
    assert "done < <(" in installed
    assert update_integration_block(installed, block) == installed
    assert update_integration_block(installed, None) == original
    with pytest.raises(ValueError, match="malformed"):
        update_integration_block(installed + INTEGRATION_START + "\n", None)


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_generated_shell_function_parses(shell: str, tmp_path: Path) -> None:
    executable = shutil.which(shell)
    if executable is None:
        pytest.skip(f"{shell} is not installed")
    text = shell_function(shell, "/path with spaces/aliasedit", tmp_path / ".rc")
    result = subprocess.run(
        [executable, "-n"], input=text, text=True, capture_output=True, check=False
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_shell_function_lists_and_applies_aliases_as_data(shell: str, tmp_path: Path) -> None:
    shell_path = shutil.which(shell)
    if shell_path is None:
        pytest.skip(f"{shell} is not installed")

    package_source = Path(__file__).resolve().parents[1] / "src"
    executable = tmp_path / "fake aliasedit"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        f"sys.path.insert(0, {str(package_source)!r})\n"
        "if sys.argv[1] == '__session_edit':\n"
        "    from aliasedit_cli.model import AliasChange\n"
        "    from aliasedit_cli.protocol import encode_result\n"
        "    sys.stdin.buffer.read()\n"
        "    changes = [\n"
        "        AliasChange('old', os.environ['AE_OLD'], os.environ['AE_UPDATED']),\n"
        "        AliasChange('created', None, os.environ['AE_NEW']),\n"
        "    ]\n"
        "    sys.stdout.buffer.write(encode_result(changes, 0))\n"
        "elif sys.argv[1] == '__session_list':\n"
        "    from aliasedit_cli.cli import main\n"
        "    raise SystemExit(main())\n"
        "else:\n"
        "    raise SystemExit(2)\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    rc_file = tmp_path / f".{shell}rc"
    integration = tmp_path / "integration file"
    integration.write_text(shell_function(shell, str(executable), rc_file), encoding="utf-8")

    marker = tmp_path / "alias-value-was-executed"
    environment = os.environ.copy()
    environment.update(
        {
            "PYTHONPATH": str(package_source),
            "AE_OLD": "printf before",
            "AE_UPDATED": "printf after",
            "AE_NEW": f"printf 'literal'\n$(touch {marker})",
            "ALIASEDIT_SHELL_INTEGRATION": shell,
        }
    )
    command = f'source {shlex.quote(str(integration))}; builtin alias old="$AE_OLD"; '
    if shell == "zsh":
        command += "builtin alias -s txt='less'; "
    command += (
        "aliasedit list --scope both --json; "
        "aliasedit list --filter old --scope both --json; "
        "aliasedit edit --scope=session; "
    )
    command += "builtin alias -p" if shell == "bash" else _zsh_alias_listing_command()
    result = subprocess.run(
        [shell_path, "--noprofile", "--norc", "-c", command]
        if shell == "bash"
        else [shell_path, "-f", "-c", command],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    list_output, filtered_output, alias_output = result.stdout.split("\n", 2)
    listed = json.loads(list_output)
    filtered = json.loads(filtered_output)
    assert [(row["scope"], row["name"]) for row in filtered] == [("session", "old")]
    assert any(
        row["name"] == "old" and row["scope"] == "session" and row["value"] == "printf before"
        for row in listed
    )
    aliases = parse_shell_alias_listing(alias_output, shell)
    values = {row.name: row.value for row in aliases}
    assert values["old"] == "printf after"
    assert values["created"] == environment["AE_NEW"]
    if shell == "zsh":
        assert any(
            row.name == "txt" and row.kind == "suffix" and not row.editable for row in aliases
        )
        assert any(
            row["name"] == "txt" and row["kind"] == "suffix" and not row["editable"]
            for row in listed
        )
    assert not marker.exists()
