# GitEdit development guidance

- Python 3.11+, `src` layout, standard-library runtime only; GitEdit is an independently installable package.
- Support local and global scopes on Linux and macOS. Use Git's native config parser and writer; do not implement a competing config serializer.
- Local means the repository's shared `config` file. Do not edit system, command, worktree, or arbitrary user-selected files.
- Show included and non-target settings as read-only. Only unique, single-line settings written directly to the selected target are editable.
- Do not evaluate config data or invoke hooks, aliases, helpers, editors, shells, or network actions. Use argument arrays with `shell=False`.
- Redact likely credential values in listings and review output. Credential detection is heuristic and must be documented as such.
- Stage updates in a private same-directory candidate, preview the full config diff, require confirmation, and reject concurrent target changes. Refuse symbolic links and multiply linked targets.
- Keep Git integration tests in isolated temporary repositories and HOME/XDG directories. Never inspect or modify the maintainer's live Git config in tests.
- Do not publish the distribution or change publisher settings without explicit authorization.
