"""Reversible Bash and Zsh integration for current-session aliases."""

from __future__ import annotations

import os
import re
import shlex
import shutil
from pathlib import Path

INTEGRATION_START = "# >>> aliasedit shell integration >>>"
INTEGRATION_END = "# <<< aliasedit shell integration <<<"


def default_rc_file(shell: str, environ: dict[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    home = Path(env.get("HOME") or str(Path.home())).expanduser()
    if shell == "bash":
        return home / ".bashrc"
    if shell == "zsh":
        return Path(env.get("ZDOTDIR") or str(home)).expanduser() / ".zshrc"
    raise ValueError("AliasEdit supports Bash and Zsh.")


def find_executable() -> str | None:
    executable = shutil.which("aliasedit")
    return str(Path(executable).resolve()) if executable else None


def shell_function(shell: str, executable: str, rc_file: str | Path) -> str:
    """Return a marked function that transports aliases as NUL-delimited data."""
    if shell not in {"bash", "zsh"}:
        raise ValueError("AliasEdit supports Bash and Zsh integration.")
    exe = shlex.quote(str(executable))
    alias_command = "builtin alias -p" if shell == "bash" else _zsh_alias_listing_command()
    shell_setup = "    emulate -L zsh\n    unsetopt monitor\n" if shell == "zsh" else ""
    parser = _zsh_response_parser() if shell == "zsh" else _bash_response_parser()
    fd = "__AE_FD"
    parser = parser.replace(f" <&${fd}", "")
    parser = parser.replace(f"                exec {{{fd}}}<&-\n", "")
    parser = parser.replace(
        '                done\n                if [ "$__AE_BAD" -ne 0 ]',
        f"                done < <({{ {alias_command}; }} | ALIASEDIT_SHELL_INTEGRATION={shell} "
        f"{shlex.quote(str(executable))} __session_edit)\n"
        '                if [ -n "$__AE_OP" ]; then __AE_BAD=1; fi\n'
        '                if [ "$__AE_BAD" -ne 0 ]',
    )
    parser = parser.replace(
        "                            0|3)", "                            0|1|3|4)"
    )
    parser = parser.replace(
        'if [ "$__AE_STATUS" = "3" ]',
        'if [ "$__AE_STATUS" != "0" ]',
    )
    rc = shlex.quote(str(Path(rc_file).expanduser()))
    return (
        f"{INTEGRATION_START}\n"
        "aliasedit() {\n"
        f"{shell_setup}"
        '    case "${1-}" in\n'
        "        init|uninstall|--help|--version|-h)\n"
        f'            ALIASEDIT_SHELL_INTEGRATION={shell} ALIASEDIT_RC_FILE={rc} {exe} "$@"\n'
        "            return $? ;;\n"
        "        list)\n"
        "            local __AE_LIST_CONFIG=0 __AE_LIST_HELP=0 __AE_LIST_PREV= __AE_LIST_ARG\n"
        '            for __AE_LIST_ARG in "$@"; do\n'
        '                if [ "$__AE_LIST_PREV" = "scope" ]; then\n'
        '                    if [ "$__AE_LIST_ARG" = "config" ]; then __AE_LIST_CONFIG=1; fi\n'
        "                    __AE_LIST_PREV=\n"
        "                    continue\n"
        "                fi\n"
        '                if [ "$__AE_LIST_PREV" = "filter" ]; then\n'
        "                    __AE_LIST_PREV=\n"
        "                    continue\n"
        "                fi\n"
        '                case "$__AE_LIST_ARG" in\n'
        "                    --scope=config) __AE_LIST_CONFIG=1 ;;\n"
        "                    --scope) __AE_LIST_PREV=scope ;;\n"
        "                    --filter) __AE_LIST_PREV=filter ;;\n"
        "                    --help|-h) __AE_LIST_HELP=1 ;;\n"
        "                esac\n"
        "            done\n"
        '            if [ "$__AE_LIST_HELP" -eq 1 ] || [ "$__AE_LIST_CONFIG" -eq 1 ]; then\n'
        f'                ALIASEDIT_SHELL_INTEGRATION={shell} ALIASEDIT_RC_FILE={rc} {exe} "$@"\n'
        "            else\n"
        "                shift\n"
        f"                {{ {alias_command}; }} | "
        f"ALIASEDIT_SHELL_INTEGRATION={shell} ALIASEDIT_RC_FILE={rc} "
        f'{exe} __session_list "$@"\n'
        "            fi\n"
        "            return $? ;;\n"
        "        edit)\n"
        '            if [ "${2-}" = "--scope=session" ] || \\\n'
        '                { [ "${2-}" = "--scope" ] && [ "${3-}" = "session" ]; }; then\n'
        f"{parser}\n"
        "                return $?\n"
        "            fi\n"
        f'            ALIASEDIT_SHELL_INTEGRATION={shell} ALIASEDIT_RC_FILE={rc} {exe} "$@"\n'
        "            return $? ;;\n"
        "        *)\n"
        f'            ALIASEDIT_SHELL_INTEGRATION={shell} ALIASEDIT_RC_FILE={rc} {exe} "$@"\n'
        "            return $? ;;\n"
        "    esac\n"
        "}\n"
        f"{INTEGRATION_END}"
    )


def _zsh_alias_listing_command() -> str:
    """Serialize Zsh alias tables as NUL-delimited literal data."""
    return r"""builtin zmodload zsh/parameter || exit 4
builtin print -rN -- 'ALIASEDIT-LIST/1'
for __AE_NAME in "${(@ok)aliases}"; do
    builtin print -rN -- 'R' "$__AE_NAME" "${aliases[(e)$__AE_NAME]}"
done
for __AE_NAME in "${(@ok)galiases}"; do
    builtin print -rN -- 'G' "$__AE_NAME" "${galiases[(e)$__AE_NAME]}"
done
for __AE_NAME in "${(@ok)saliases}"; do
    builtin print -rN -- 'S' "$__AE_NAME" "${saliases[(e)$__AE_NAME]}"
done
builtin print -rN -- 'END'"""


def _bash_response_parser() -> str:
    return r"""                local __AE_HEADER=0 __AE_DONE=0
                local __AE_BAD=0 __AE_STATUS=4
                local __AE_OP __AE_NAME
                local __AE_OLD_SET __AE_OLD
                local __AE_NEW_SET __AE_NEW
                local __AE_FIELD __AE_I __AE_J
                local __AE_ASSIGN
                local -a __AE_OPS=() __AE_NAMES=()
                local -a __AE_OLD_SETS=() __AE_OLD_VALUES=()
                local -a __AE_NEW_SETS=() __AE_NEW_VALUES=()
                while IFS= read -r -d '' __AE_OP <&$__AE_FD; do
                    if [ "$__AE_DONE" -eq 1 ]; then
                        __AE_BAD=1
                        break
                    fi
                    if [ "$__AE_HEADER" -eq 0 ]; then
                        if [ "$__AE_OP" != "ALIASEDIT/1" ]; then
                            __AE_BAD=1
                            break
                        fi
                        __AE_HEADER=1
                        continue
                    fi
                    if ! IFS= read -r -d '' __AE_NAME <&$__AE_FD \
                        || ! IFS= read -r -d '' __AE_OLD_SET <&$__AE_FD \
                        || ! IFS= read -r -d '' __AE_OLD <&$__AE_FD \
                        || ! IFS= read -r -d '' __AE_NEW_SET <&$__AE_FD \
                        || ! IFS= read -r -d '' __AE_NEW <&$__AE_FD; then
                        __AE_BAD=1
                        break
                    fi
                    if [ "$__AE_OP" = "END" ]; then
                        if [ -n "$__AE_OLD_SET" ] \
                            || [ -n "$__AE_OLD" ] \
                            || [ -n "$__AE_NEW_SET" ] \
                            || [ -n "$__AE_NEW" ]; then
                            __AE_BAD=1
                            break
                        fi
                        case "$__AE_NAME" in
                            0|3)
                                __AE_STATUS=$__AE_NAME
                                if [ "$__AE_STATUS" = "3" ] \
                                    && [ "${#__AE_OPS[@]}" -ne 0 ]; then
                                    __AE_BAD=1
                                    break
                                fi
                                __AE_DONE=1
                                ;;
                            *) __AE_BAD=1 ;;
                        esac
                        continue
                    fi
                    case "$__AE_OP" in S|U) ;; *) __AE_BAD=1 ;; esac
                    case "$__AE_NAME" in
                        ""|[!a-zA-Z0-9_]*|*[!a-zA-Z0-9_.-]*) __AE_BAD=1 ;;
                    esac
                    case "$__AE_NAME" in
                        [Aa][Ll][Ii][Aa][Ss][Ee][Dd][Ii][T]|__[Aa][Ee]_*) __AE_BAD=1 ;;
                    esac
                    case "$__AE_OLD_SET:$__AE_NEW_SET:$__AE_OP" in
                        0:1:S|1:1:S|0:0:U|1:0:U) ;;
                        *) __AE_BAD=1 ;;
                    esac
                    if [ "$__AE_OLD_SET" = "0" ] \
                        && [ -n "$__AE_OLD" ]; then
                        __AE_BAD=1
                    fi
                    if [ "$__AE_NEW_SET" = "0" ] \
                        && [ -n "$__AE_NEW" ]; then
                        __AE_BAD=1
                    fi
                    for __AE_FIELD in "${__AE_NAMES[@]}"; do
                        if [ "$__AE_FIELD" = "$__AE_NAME" ]; then
                            __AE_BAD=1
                            break
                        fi
                    done
                    if [ "$__AE_BAD" -ne 0 ]; then break; fi
                    __AE_OPS+=("$__AE_OP")
                    __AE_NAMES+=("$__AE_NAME")
                    __AE_OLD_SETS+=("$__AE_OLD_SET")
                    __AE_OLD_VALUES+=("$__AE_OLD")
                    __AE_NEW_SETS+=("$__AE_NEW_SET")
                    __AE_NEW_VALUES+=("$__AE_NEW")
                done
                exec {__AE_FD}<&-
                if [ "$__AE_BAD" -ne 0 ] \
                    || [ "$__AE_HEADER" -ne 1 ] \
                    || [ "$__AE_DONE" -ne 1 ]; then
                    printf '%s\n' 'AliasEdit received an incomplete or invalid update.' >&2
                    return 4
                fi
                if [ "$__AE_STATUS" -ne 0 ]; then return "$__AE_STATUS"; fi
                for ((
                    __AE_I=0;
                    __AE_I<${#__AE_OPS[@]};
                    __AE_I++
                )); do
                    __AE_BAD=0
                    if [ "${__AE_NEW_SETS[$__AE_I]}" = "1" ]; then
                        __AE_ASSIGN=${__AE_NAMES[$__AE_I]}=${__AE_NEW_VALUES[$__AE_I]}
                        if ! builtin alias "$__AE_ASSIGN" 2>/dev/null; then
                            __AE_BAD=1
                        fi
                    elif ! builtin unalias "${__AE_NAMES[$__AE_I]}" 2>/dev/null; then
                        __AE_BAD=1
                    fi
                    if [ "$__AE_BAD" -ne 0 ]; then
                        for ((
                            __AE_J=__AE_I;
                            __AE_J>=0;
                            __AE_J--
                        )); do
                            if [ "${__AE_OLD_SETS[$__AE_J]}" = "1" ]; then
                                __AE_ASSIGN=${__AE_NAMES[$__AE_J]}=${__AE_OLD_VALUES[$__AE_J]}
                                builtin alias "$__AE_ASSIGN" 2>/dev/null || :
                            else
                                builtin unalias "${__AE_NAMES[$__AE_J]}" 2>/dev/null || :
                            fi
                        done
                        printf '%s\n' 'AliasEdit update failed; rollback was attempted.' >&2
                        return 1
                    fi
                done"""


def _zsh_response_parser() -> str:
    return r"""                local __AE_HEADER=0 __AE_DONE=0
                local __AE_BAD=0 __AE_STATUS=4
                local __AE_OP __AE_NAME
                local __AE_OLD_SET __AE_OLD
                local __AE_NEW_SET __AE_NEW
                local __AE_FIELD __AE_I __AE_J
                local __AE_ASSIGN
                local -a __AE_OPS=() __AE_NAMES=()
                local -a __AE_OLD_SETS=() __AE_OLD_VALUES=()
                local -a __AE_NEW_SETS=() __AE_NEW_VALUES=()
                while IFS= read -r -d '' __AE_OP <&$__AE_FD; do
                    if [ "$__AE_DONE" -eq 1 ]; then
                        __AE_BAD=1
                        break
                    fi
                    if [ "$__AE_HEADER" -eq 0 ]; then
                        if [ "$__AE_OP" != "ALIASEDIT/1" ]; then
                            __AE_BAD=1
                            break
                        fi
                        __AE_HEADER=1
                        continue
                    fi
                    if ! IFS= read -r -d '' __AE_NAME <&$__AE_FD \
                        || ! IFS= read -r -d '' __AE_OLD_SET <&$__AE_FD \
                        || ! IFS= read -r -d '' __AE_OLD <&$__AE_FD \
                        || ! IFS= read -r -d '' __AE_NEW_SET <&$__AE_FD \
                        || ! IFS= read -r -d '' __AE_NEW <&$__AE_FD; then
                        __AE_BAD=1
                        break
                    fi
                    if [ "$__AE_OP" = "END" ]; then
                        if [ -n "$__AE_OLD_SET" ] \
                            || [ -n "$__AE_OLD" ] \
                            || [ -n "$__AE_NEW_SET" ] \
                            || [ -n "$__AE_NEW" ]; then
                            __AE_BAD=1
                            break
                        fi
                        case "$__AE_NAME" in
                            0|3)
                                __AE_STATUS=$__AE_NAME
                                if [ "$__AE_STATUS" = "3" ] \
                                    && [ "${#__AE_OPS[@]}" -ne 0 ]; then
                                    __AE_BAD=1
                                    break
                                fi
                                __AE_DONE=1
                                ;;
                            *) __AE_BAD=1 ;;
                        esac
                        continue
                    fi
                    case "$__AE_OP" in S|U) ;; *) __AE_BAD=1 ;; esac
                    case "$__AE_NAME" in
                        ""|[!a-zA-Z0-9_]*|*[!a-zA-Z0-9_.-]*) __AE_BAD=1 ;;
                    esac
                    case "$__AE_NAME" in
                        aliasedit|ALIASEDIT|__AE_*) __AE_BAD=1 ;;
                    esac
                    case "$__AE_OLD_SET:$__AE_NEW_SET:$__AE_OP" in
                        0:1:S|1:1:S|0:0:U|1:0:U) ;;
                        *) __AE_BAD=1 ;;
                    esac
                    if [ "$__AE_OLD_SET" = "0" ] \
                        && [ -n "$__AE_OLD" ]; then
                        __AE_BAD=1
                    fi
                    if [ "$__AE_NEW_SET" = "0" ] \
                        && [ -n "$__AE_NEW" ]; then
                        __AE_BAD=1
                    fi
                    for __AE_FIELD in "${__AE_NAMES[@]}"; do
                        if [ "$__AE_FIELD" = "$__AE_NAME" ]; then
                            __AE_BAD=1
                            break
                        fi
                    done
                    if [ "$__AE_BAD" -ne 0 ]; then break; fi
                    __AE_OPS+=("$__AE_OP")
                    __AE_NAMES+=("$__AE_NAME")
                    __AE_OLD_SETS+=("$__AE_OLD_SET")
                    __AE_OLD_VALUES+=("$__AE_OLD")
                    __AE_NEW_SETS+=("$__AE_NEW_SET")
                    __AE_NEW_VALUES+=("$__AE_NEW")
                done
                exec {__AE_FD}<&-
                if [ "$__AE_BAD" -ne 0 ] \
                    || [ "$__AE_HEADER" -ne 1 ] \
                    || [ "$__AE_DONE" -ne 1 ]; then
                    printf '%s\n' 'AliasEdit received an incomplete or invalid update.' >&2
                    return 4
                fi
                if [ "$__AE_STATUS" -ne 0 ]; then return "$__AE_STATUS"; fi
                for ((
                    __AE_I=1;
                    __AE_I<=${#__AE_OPS[@]};
                    __AE_I++
                )); do
                    __AE_BAD=0
                    if [ "${__AE_NEW_SETS[$__AE_I]}" = "1" ]; then
                        __AE_ASSIGN=${__AE_NAMES[$__AE_I]}=${__AE_NEW_VALUES[$__AE_I]}
                        if ! builtin alias "$__AE_ASSIGN" 2>/dev/null; then
                            __AE_BAD=1
                        fi
                    elif ! builtin unalias "${__AE_NAMES[$__AE_I]}" 2>/dev/null; then
                        __AE_BAD=1
                    fi
                    if [ "$__AE_BAD" -ne 0 ]; then
                        for ((
                            __AE_J=__AE_I;
                            __AE_J>=1;
                            __AE_J--
                        )); do
                            if [ "${__AE_OLD_SETS[$__AE_J]}" = "1" ]; then
                                __AE_ASSIGN=${__AE_NAMES[$__AE_J]}=${__AE_OLD_VALUES[$__AE_J]}
                                builtin alias "$__AE_ASSIGN" 2>/dev/null || :
                            else
                                builtin unalias "${__AE_NAMES[$__AE_J]}" 2>/dev/null || :
                            fi
                        done
                        printf '%s\n' 'AliasEdit update failed; rollback was attempted.' >&2
                        return 1
                    fi
                done"""


def update_integration_block(text: str, block: str | None) -> str:
    """Replace or remove only AliasEdit's marked shell-function block."""
    lines = text.splitlines(keepends=True)
    starts: list[int] = []
    ends: list[int] = []
    for index, line in enumerate(lines):
        content = line.rstrip("\r\n")
        if INTEGRATION_START in content:
            if content != INTEGRATION_START:
                raise ValueError("AliasEdit integration markers are malformed.")
            starts.append(index)
        if INTEGRATION_END in content:
            if content != INTEGRATION_END:
                raise ValueError("AliasEdit integration markers are malformed.")
            ends.append(index)

    if not starts and not ends:
        if block is None:
            return text
        ending = _preferred_ending(text)
        separator = ""
        if text:
            separator = ending if text.endswith(("\n", "\r")) else ending + ending
            if text.endswith(ending + ending):
                separator = ""
        return text + separator + _block_text(block, ending, ending)

    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise ValueError("AliasEdit integration markers are malformed or duplicated.")
    start, end = starts[0], ends[0]
    if block is None:
        return "".join(lines[:start] + lines[end + 1 :])
    old_end = lines[end]
    ending = _preferred_ending(text)
    replacement = _block_text(block, ending, old_end[len(old_end.rstrip("\r\n")) :])
    return "".join(lines[:start]) + replacement + "".join(lines[end + 1 :])


def _block_text(block: str, ending: str, final_ending: str) -> str:
    normalized = block.replace("\r\n", "\n").replace("\r", "\n")
    rows = normalized.split("\n")
    if rows and rows[-1] == "":
        rows.pop()
    if not rows:
        return ""
    return "".join(
        row + (final_ending if index == len(rows) - 1 else ending) for index, row in enumerate(rows)
    )


def _preferred_ending(text: str) -> str:
    match = re.search(r"\r\n|\n|\r", text)
    return match.group() if match else "\n"
