# SSHEdit

**Your connections, under your control.**

Part of [The Edit Series](../../README.md). SSHEdit is implemented but unpublished.

## Scope

SSHEdit inspects and edits the OpenSSH client config on Linux and macOS. It defaults to `~/.ssh/config`; the parent directory must already exist. Server configuration, system-wide configuration, Windows, private keys, public keys, and `known_hosts` are out of scope.

`list` and `show` are read-only. They display Host, Match, and global sections. The editor can add a simple Host alias, rename or remove an eligible Host stanza, and add, edit, or remove options inside that stanza. Every proposed edit remains staged until the complete diff is shown and confirmed.

## Use

The distribution is `sshedit-cli`, the Python import package is `sshedit_cli`, and the command is `sshedit`. The distribution name was checked against PyPI on 2026-12-04 and was available; `sshedit` is used as the command because the existing unrelated `sshedit` distribution does not expose that command. The import name did not collide with an installed package in the development environment.

From a checkout:

```bash
uv run --package sshedit-cli sshedit list
uv run --package sshedit-cli sshedit list --search work --json
uv run --package sshedit-cli sshedit show --line 4
uv run --package sshedit-cli sshedit edit
```

In the editor, use `A` to add a Host alias, `E` to manage options in the selected Host stanza, `R` to rename it, and `D` to remove it. Press `S` to stage a proposal, review the complete diff, then confirm the write. `Q` discards staged changes.

## Safety and limitations

- SSHEdit reads configuration text only. It never runs `ssh`, `ssh -G`, DNS, network commands, shell evaluation, or `Match exec`.
- Only a single simple literal alias with no duplicate exact alias can be changed. New aliases accept letters, digits, dot, underscore, colon, and hyphen. Wildcard, negated, multi-pattern, quoted, malformed, Match, and global sections remain read-only.
- `Include` paths are opaque. SSHEdit neither opens included files nor permits Include lines to be changed or removed. Their position and text stay unchanged.
- Removing a Host deletes its header and active options while retaining standalone comments and blank lines. A stanza containing an Include cannot be removed.
- Unmodified lines, comments, blank lines, quoting, directive order, spelling, and line endings are preserved. Adding a Host inserts it before existing Host or Match sections, after any global directives. SSHEdit does not compute effective OpenSSH settings; earlier global directives and included configuration may still affect a host because OpenSSH applies first-obtained values.
- SSHEdit operates only on `~/.ssh/config`; it does not expose a path override that could target system-wide SSH configuration. It refuses symlinks, non-regular files, files with multiple hard links, read-only files, and concurrent changes. It uses an atomic replacement in the same directory and preserves owner and mode. A newly created config uses mode `0600`.
- A permission failure is reported without invoking `sudo` or changing privileges. SSHEdit never changes privileges.
- Runtime dependencies are limited to the Python standard library. Python 3.11 or newer is required.
- Control characters from config text are escaped when displayed in terminals; edits still preserve the original text unless the selected value is changed.

## Uninstall

Remove the installed `sshedit-cli` tool with its installer:

```bash
uv tool uninstall sshedit-cli
# or
pipx uninstall sshedit-cli
```

Uninstalling SSHEdit does not revert SSH config changes; edit the file again to reverse a saved change.
