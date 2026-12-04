# The Edit Series

**Your system, under your control.**
Small tools. Full control. No unnecessary complexity.

The Edit Series is a collection of independent, local-first utilities for safely editing native system configuration. Each tool has its own implementation, distribution, command, and release cycle. The operating system and its native configuration remain the source of truth.

## Projects

| Project | Status | Purpose |
| --- | --- | --- |
| [PathEdit](packages/pathedit/README.md) | Active | Inspect and edit the current shell `PATH` interactively. |
| [EnvEdit](packages/envedit/README.md) | Implemented, unpublished | Inspect and safely edit exported environment variables in the current shell. |
| [HostEdit](packages/hostedit/README.md) | Implemented, unpublished | Safely inspect and edit hosts file entries. |
| [SSHEdit](packages/sshedit/README.md) | Implemented, unpublished | Safely inspect and edit OpenSSH client host configuration. |
| [AliasEdit](packages/aliasedit/README.md) | In development | Manage Bash and Zsh aliases. |
| [CronEdit](packages/cronedit/README.md) | In development | Review and edit the current Linux user's crontab. |
| [GitEdit](packages/gitedit/README.md) | In development | Review and edit Git configuration by local or global scope. |
| [ConfigEdit](packages/configedit/README.md) | Exploratory | Explore safe editing of structured configuration. |

PathEdit, EnvEdit, HostEdit, and SSHEdit are implemented as independent workspace packages. AliasEdit, CronEdit, and GitEdit are in development as independent packages. PathEdit is published; EnvEdit, HostEdit, SSHEdit, AliasEdit, CronEdit, and GitEdit are not yet published. Other project directories remain documentation placeholders, not packages.

## Install PathEdit

From PyPI, when available:

```bash
uv tool install pathedit
# or
pipx install pathedit
```

Install directly from this repository with uv:

```bash
uv tool install "git+https://github.com/cenzwong/the-edit-series.git#subdirectory=packages/pathedit"
# or
pipx install "git+https://github.com/cenzwong/the-edit-series.git#subdirectory=packages/pathedit"
```

The repository rename redirects old GitHub URLs, but it does not preserve the old repository-root package layout. Legacy direct Git installs without `#subdirectory=packages/pathedit` may fail. Existing PyPI installations and historical tags/releases are unaffected.

See the [PathEdit guide](packages/pathedit/README.md) for behavior, safety details, and uninstall instructions.

See [project context](PROJECT.md) for the repository's scope and engineering constraints.

## Development

Requirements: Python 3.11+ and [uv](https://docs.astral.sh/uv/). Mise is optional.

```bash
uv sync --all-packages --group dev
uv run --all-packages pytest
uv run ruff check .
uv run ruff format --check .
uv build --package pathedit --no-sources --out-dir dist/pathedit
uv build --package envedit-cli --no-sources --out-dir dist/envedit
uv build --package hostedit-cli --no-sources --out-dir dist/hostedit
uv build --package sshedit-cli --no-sources --out-dir dist/sshedit
uv build --package aliasedit-cli --no-sources --out-dir dist/aliasedit
uv build --package cronedit-cli --no-sources --out-dir dist/cronedit
uv build --package gitedit-cli --no-sources --out-dir dist/gitedit
```

See [contributing](CONTRIBUTING.md), [project context](PROJECT.md), [design principles](docs/design-principles.md), [architecture](docs/architecture.md), and [package lifecycle](docs/package-lifecycle.md).

## License

The projects are licensed under the MIT License. See [LICENSE](LICENSE) and each active package's license file.
