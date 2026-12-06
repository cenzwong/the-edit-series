# GitEdit

Part of [The Edit Series](../../README.md). GitEdit is implemented but unpublished.

GitEdit is a small, local-first editor for Git's native configuration. It inspects and edits one explicit scope at a time:

- `local` edits the repository's shared `.git/config`.
- `global` edits Git's selected global file: `GIT_CONFIG_GLOBAL`, `~/.gitconfig`, or `$XDG_CONFIG_HOME/git/config` when that is the file Git selects.

```bash
uv tool install "git+https://github.com/cenzwong/the-edit-series.git#subdirectory=packages/gitedit"
gitedit list --scope global
gitedit edit --scope global
gitedit list --scope local --json
```

GitEdit supports Linux and macOS, Python 3.11+, and the Git executable. It has no Python runtime dependencies. GitEdit follows the global file Git selects in the current environment; an explicit `GIT_CONFIG_GLOBAL` selects the global target.

The distribution is `gitedit-cli`, the Python import package is `gitedit_cli`, and the command is `gitedit`. PyPI returned HTTP 404 for `gitedit-cli` on 2026-12-06; `gitedit_cli` was not installed locally and `gitedit` was not on `PATH`. Recheck the names before release.

## Editing behavior

GitEdit uses Git itself to parse and update config files. It shows effective settings and their origins, then permits changes only to unique, single-line settings written directly in the selected target file. Included settings, duplicate or multivalue settings, include directives, and values containing control characters are read-only. Git values are literal data: GitEdit does not run shell commands, aliases, helpers, editors, or hooks.

Credential protection uses key and URL heuristics. Common credential, password, token, secret, API key, authorization, cookie, and credential-helper settings are masked and read-only. Recognized credential values are also masked in the review diff. This is a heuristic; avoid placing secrets in arbitrary, unrecognized Git config keys.

Each edit is staged in a private same-directory file, previewed as a complete diff, and saved only after confirmation. GitEdit checks that the selected target has not changed before replacing it. It refuses symlinks, hard-linked config files, targets not owned by the invoking user, and write targets in shared or foreign-owned directories. System, command-scope, and worktree config are outside its editing scope.

## Commands

```text
gitedit list --scope {local,global} [--search TEXT] [--json]
gitedit edit --scope {local,global}
```

Run `gitedit --help` for command help. GitEdit does not publish packages or alter Git's publisher settings.

## Uninstall

Remove the installed command with its installer:

```bash
uv tool uninstall gitedit-cli
# or
pipx uninstall gitedit-cli
```

Uninstalling GitEdit does not revert saved Git config changes.

## Development

From the repository root:

```bash
uv sync --all-packages --group dev
uv run --all-packages pytest packages/gitedit/tests
uv run ruff check packages/gitedit
```

Tests use temporary repositories, isolated home directories, and temporary config files. They do not inspect or write the maintainer's Git configuration.
