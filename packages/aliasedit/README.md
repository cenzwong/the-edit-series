# AliasEdit

**Your shortcuts, under your control.**

Part of [The Edit Series](../../README.md). AliasEdit is in development and has not been released.

## Scope

AliasEdit supports user Bash and Zsh shells on Linux and macOS. It keeps aliases in the invoking shell separate from aliases in an AliasEdit-managed block in the user's startup file. It manages ordinary aliases; Zsh global and suffix aliases remain visible and read-only.

The current-session editor requires AliasEdit's shell integration. The persisted editor changes only its marked alias block. AliasEdit never sources or evaluates startup-file contents or alias values. Unrelated shell configuration stays in place.

## Use

The distribution is `aliasedit-cli`, the Python import package is `aliasedit_cli`, and the command is `aliasedit`. The distribution name returned HTTP 404 from PyPI on 2026-12-04; the import name did not collide locally and the command was not present on `PATH`. Recheck names before any release.

From a checkout, install the shell integration for the shell you use:

```bash
uv run --package aliasedit-cli aliasedit init --shell bash
# or
uv run --package aliasedit-cli aliasedit init --shell zsh
```

Start a new shell or source the selected startup file, then use:

```bash
aliasedit list
aliasedit list --scope session --json
aliasedit list --scope config
aliasedit list --scope both --filter git --json
aliasedit edit --scope session
aliasedit edit --scope config
```

The `both` scope combines current and persisted aliases; JSON rows include a `scope` field. `--filter` searches alias names. The defaults are `~/.bashrc` for Bash and `$ZDOTDIR/.zshrc` or `~/.zshrc` for Zsh. AliasEdit installs its function after a full preview and confirmation. `uninstall` removes only the function; it leaves managed alias definitions intact.

## Safety and limitations

- Alias values are treated as data. AliasEdit does not run them, use `eval`, or pass them in arguments, shell history, logs, or temporary files. Current-session updates use a versioned NUL-delimited protocol and shell alias builtins.
- Persisted editing is limited to AliasEdit's marked block. AliasEdit does not parse or execute arbitrary code in `.bashrc` or `.zshrc`.
- Startup-file writes show a complete diff and require confirmation. To keep alias values out of temporary files, persisted saves update the selected file in place while holding an advisory lock and checking the reviewed snapshot. Ordinary write failures trigger an in-memory rollback attempt. An abrupt process or system failure during a save can still leave a partial startup file. Symlinks, hard links, non-regular files, read-only files, and detected concurrent changes are refused. Existing owner, mode, and inode are preserved; no privilege escalation is attempted.
- Alias names are limited to a conservative shell-safe form; `aliasedit` and the `__ae_` prefix are reserved. NUL bytes are unsupported because shells cannot store them.
- Runtime dependencies are limited to Python's standard library. Python 3.11 or newer is required.

## Uninstall

Remove the shell integration before removing the command:

```bash
aliasedit uninstall --shell bash
# or
aliasedit uninstall --shell zsh
```

This removes only AliasEdit's function. Managed aliases remain in the startup file. To remove them, delete them with `aliasedit edit --scope config` first, or edit the managed block manually. Then uninstall the package:

```bash
uv tool uninstall aliasedit-cli
# or
pipx uninstall aliasedit-cli
```
