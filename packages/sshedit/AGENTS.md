# SSHEdit development guidance

- Python 3.11+, `src` layout, standard-library runtime only; SSHEdit is independently installable and must not depend on other Edit Series packages.
- Support Linux and macOS user client configuration only. Default to `~/.ssh/config`; never operate on `sshd_config`, system-wide files, key files, or `known_hosts`.
- Treat OpenSSH configuration as text. Never run `ssh`, `ssh -G`, DNS, network commands, shell evaluation, or `Match exec`.
- Preserve unmodified text, comments, blank lines, quoting, directive order, and line endings. Keep `Include` directives opaque and unchanged; never read or write included files.
- Only edit a `Host` stanza with one simple literal alias and no duplicate exact alias. Keep wildcard, negated, multi-pattern, malformed, `Match`, and global sections read-only.
- Show the complete proposed-file diff and require explicit confirmation before writing. Refuse symlinks, hard links, non-regular files, read-only files, and concurrent changes. Preserve existing owner and mode; create new config files with mode 0600. Never invoke `sudo` or change privileges.
- Keep file-update tests on isolated temporary files. Tests must never read or modify the maintainer's real SSH configuration.
- Do not publish the distribution or change publisher settings without explicit authorization.
