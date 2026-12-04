# CronEdit

**Your schedules, under your control.**

Part of [The Edit Series](../../README.md). CronEdit is in development and has not been released.

## Scope

CronEdit inspects and edits only the invoking Linux user's crontab through the native `crontab` command. It does not read or modify `/etc/crontab`, `/etc/cron.d`, another user's table, or system cron services. It never executes a job command or calculates a next run time.

CronEdit builds and runs isolated tests on macOS, but performs no crontab operations there. Apple describes cron as deprecated in favor of launchd and recommends launchd for new timed jobs. See [Apple's scheduling guidance](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/ScheduledJobs.html).

The distribution is `cronedit-cli`, the import package is `cronedit_cli`, and the command is `cronedit`. PyPI returned HTTP 404 for `cronedit-cli` and `cronedit_cli` on 2026-12-04. The import name did not collide locally and `cronedit` was not on `PATH`; recheck before any release.

## Use

The `crontab` command must be available. From a checkout:

```bash
uv run --package cronedit-cli cronedit list
uv run --package cronedit-cli cronedit list --search backup --json
uv run --package cronedit-cli cronedit edit
```

`list` is read-only. The editor stages additions, edits, and removals, then shows the complete proposed crontab and waits for confirmation before passing it to `crontab -` on stdin. A cancel leaves the native table unchanged.

Five-field schedules are displayed with their minute, hour, day-of-month, month, and day-of-week fields. Common special schedules such as `@reboot` and `@hourly` are also supported. CronEdit preserves schedule text and leaves comments, blank lines, environment assignments, unsupported lines, and duplicate jobs unchanged. The native `crontab` command validates the proposed table when installing it.

## Safety and limitations

- CronEdit invokes `crontab -l` and `crontab -` with argument arrays. Job text is not placed in command arguments, interpreted by CronEdit, or executed by it.
- CronEdit recognizes only a clearly identified no-crontab response as an empty current-user table. Other read failures stop editing.
- Before saving, CronEdit reads the table again and refuses if its content or installed state changed. The native crontab interface has no compare-and-swap operation, so another editor could still race between this check and installation.
- The complete change is previewed and confirmed. CronEdit never uses `sudo`, specifies another username, or changes privileges.
- CronEdit does not validate every cron implementation's schedule extensions or estimate run times. Unsupported or malformed lines are reported read-only and preserved.
- Runtime dependencies are limited to the Python standard library. Python 3.11 or newer is required.

## Uninstall

Uninstalling `cronedit-cli` does not remove or change scheduled jobs. Manage jobs with `cronedit edit`; remove a complete table only with an explicit native crontab operation outside CronEdit.

```bash
uv tool uninstall cronedit-cli
# or
pipx uninstall cronedit-cli
```
