# Architecture

The repository is a workspace for independent distributions. The root coordinates development tools and documentation; it is not installable. Each active package declares its runtime metadata and build configuration and can be built or installed on its own.

```mermaid
flowchart TD
  U[User] --> S[The Edit Series]
  S --> P[PathEdit — active]
  S --> E[EnvEdit — implemented, unpublished]
  S --> H[HostEdit — implemented, unpublished]
  S --> SS[SSHEdit — implemented, unpublished]
  S --> F[Other documented ideas]
  P --> N[Native operating system configuration]
  E --> N
  H --> N
  SS --> N
```

The uv workspace includes `packages/pathedit`, `packages/envedit`, `packages/hostedit`, and `packages/sshedit`. EnvEdit safely edits exported variables in the invoking Bash or Zsh shell through a validated NUL-delimited transport and an explicit interactive save. It has no persistent value store. HostEdit edits the native hosts file after a full diff and explicit confirmation, preserving unmodified lines and refusing unsafe or concurrent file updates. SSHEdit inspects OpenSSH client config as text without invoking OpenSSH, follows no `Include` directives, and requires a full diff and explicit confirmation for safe single-alias edits. Other planned directories have no `pyproject.toml`, source, or executable. Shared tooling does not create a shared runtime framework: each utility remains independently installable and versioned.

## Engineering control plane

GitHub Issues represent work orders, and the appropriate native GitHub Project represents execution state. Product context and durable decisions remain in repository documentation; implementation history remains in Git. Do not maintain a parallel file-based task board. See [ADR-0001](decisions/ADR-0001-native-project-management.md).

See [design principles](design-principles.md) and [package lifecycle](package-lifecycle.md).
