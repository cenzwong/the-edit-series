# Project Context

## Mission

The Edit Series is a collection of small, independent, local-first utilities for safely editing native system configuration. Each tool has its own implementation, command, distribution, documentation, and release cycle. The operating system and its native configuration remain the source of truth.

## Current Scope

- PathEdit is the only currently published tool.
- EnvEdit, HostEdit, and SSHEdit are implemented as independent workspace packages but are not published.
- AliasEdit is in development as an independent workspace package and is not published.
- CronEdit is in development as an independent Linux-only workspace package and is not published.
- GitEdit is in development as an independent cross-platform workspace package and is not published.
- ConfigEdit remains exploratory and documentation-only, not an active package or executable work order.
- The repository root coordinates the uv workspace, shared development tools, and project documentation. It is not a distributable product or shared runtime framework.

## Constraints

- Preserve product behavior, native configuration semantics, and unrelated user data.
- Prefer the Python standard library; add runtime dependencies only for a demonstrated need.
- Require Python 3.11 or newer and list only active packages explicitly in the uv workspace.
- Keep packages independently installable and versioned. Do not create a shared runtime framework or umbrella installer without a demonstrated requirement.
- Do not publish packages, create release tags, or change external publisher settings without explicit authorization.

## Project Management

- GitHub repository: [cenzwong/the-edit-series](https://github.com/cenzwong/the-edit-series).
- Use GitHub Issues as work orders and the private [The Edit Series development project](https://github.com/users/cenzwong/projects/2) (owner `cenzwong`, project number `2`) as the execution queue. Its `Execution board` view groups cards by the native Status field, whose options are `Todo`, `In Progress`, and `Done`; repository clones do not contain complete execution state.
- Add only refined, actionable issues to the project. Planned README entries are product direction, not executable work orders.
- Do not maintain local task files or another board alongside GitHub. If project access is unavailable, report the access blocker rather than creating a local replacement.

See [agent operating instructions](AGENTS.md) and the [native project management decision](docs/decisions/ADR-0001-native-project-management.md).
