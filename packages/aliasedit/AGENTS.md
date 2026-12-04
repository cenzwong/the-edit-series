# AliasEdit development guidance

- Python 3.11+, `src` layout, standard-library runtime only; AliasEdit is independently installable and must not depend on other Edit Series packages.
- Support user Bash and Zsh shells on Linux and macOS. Manage ordinary aliases; Zsh global and suffix aliases remain visible but read-only.
- Keep current-session and persisted aliases separate. Persist only in AliasEdit's marked block in the selected user's startup file; never parse, source, or execute arbitrary startup-file contents.
- Treat alias values as data. Never use `eval`, run alias values, or pass values in argv, shell history, logs, or temporary files. Use a strict NUL-delimited protocol for current-shell changes and apply only through quoted shell alias builtins.
- Preserve unrelated startup-file text, comments, blank lines, spelling, and line endings. Preview the complete file diff and require confirmation before writes. Refuse symlinks, hard links, non-regular files, read-only files, and concurrent changes; preserve owner and mode.
- Keep startup-file and shell-integration tests on isolated temporary files and shell processes. Never read or modify the maintainer's real startup files or live shell aliases in tests.
- Do not publish the distribution or change publisher settings without explicit authorization.
