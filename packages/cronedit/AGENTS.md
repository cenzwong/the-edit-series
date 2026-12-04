# CronEdit development guidance

- Python 3.11+, `src` layout, standard-library runtime only; CronEdit is independently installable and must not depend on other Edit Series packages.
- Support current-user crontab editing on Linux only. On macOS, build and test the package but do not use it to edit cron; document Apple's recommendation to use launchd for new schedules.
- Interact only with the `crontab` executable for the invoking user. Never pass `-u`, call `sudo`, access `/etc/crontab` or `/etc/cron.d`, or manage system cron services.
- Treat crontab content as text. Never execute job commands, source crontab content, use `shell=True`, or put job text in command arguments. Use `crontab -l` for reads and pass the proposed table to `crontab -` on stdin.
- Preserve comments, blank lines, environment assignments, unsupported entries, order, and line endings. Only recognized, unambiguous job rows are editable. Do not normalize schedules or calculate next-run times.
- Show a complete diff and require explicit confirmation before writes. Re-read before install and refuse a changed crontab. Never auto-escalate privileges.
- Keep all native-command integration tests on isolated fake `crontab` executables and fixtures. Never invoke or read the maintainer's real crontab or system cron files from tests.
- Do not publish the distribution or change publisher settings without explicit authorization.
