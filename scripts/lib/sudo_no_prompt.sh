#!/bin/bash
# scripts/lib/sudo_no_prompt.sh — sudo that never asks for a password while start.sh
# runs for the desktop app. Sourced by start.sh, start_redis.sh and start_postgres.sh.
#
# The app runs start.sh with a progress file and a stdin that is not a terminal, and
# nobody can type a password. sudo fails at once when there is no controlling
# terminal, but asks on one when there is and then waits for good. In that mode this
# file defines a sudo() function for the shell that sources it, so every sudo there
# runs as `sudo -n` through scripts/lib/sudo_no_prompt/sudo, which notes each refusal
# in GV_SUDO_REFUSED_FILE for the "failed" line. Only the setup scripts get it: the
# environment of the services start.sh launches is left as it was.
#
#   GV_SUDO_NO_PROMPT        1 when the mode is on (not exported)
#   gv_sudo_external CMD...  run an outside program that calls sudo itself (an
#                            installer) with the same rule, by PATH for that command only

_GV_SUDO_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GV_SUDO_REFUSED_FILE="$(cd "$_GV_SUDO_LIB_DIR/../.." && pwd)/.start_cache/sudo-refused"
GV_SUDO_NO_PROMPT=0
_GV_REAL_SUDO="$(type -P sudo 2>/dev/null)"

if [ -n "${GUAARDVARK_PROGRESS_FILE:-}" ] && [ ! -t 0 ] && [ -n "$_GV_REAL_SUDO" ]; then
    GV_SUDO_NO_PROMPT=1
    sudo() {
        GUAARDVARK_REAL_SUDO="$_GV_REAL_SUDO" GUAARDVARK_SUDO_REFUSED="$GV_SUDO_REFUSED_FILE" \
            "$_GV_SUDO_LIB_DIR/sudo_no_prompt/sudo" "$@"
    }
elif [ -n "$_GV_REAL_SUDO" ]; then
    # Terminal mode: sudo behaves as usual, but a call that is about to ask for
    # a password is noted in .start_cache/sudo-asked.log (time | file:line | command word, never the arguments)
    # so the step that asks can be named. Calls that skip this function (exec sudo,
    # gv_sudo_external, subprocesses) are not seen.
    GV_SUDO_ASKED_FILE="$(cd "$_GV_SUDO_LIB_DIR/../.." && pwd)/.start_cache/sudo-asked.log"
    # True when the leading sudo options include -n / --non-interactive. Options that
    # take a value (-u -p -g -C -h -r -t -T) consume the next word; scanning stops at
    # the first non-option word or `--`.
    _gv_sudo_is_noninteractive() {
        while [ $# -gt 0 ]; do
            case "$1" in
                --non-interactive) return 0 ;;
                --) return 1 ;;
                --*) ;;
                -*n*) return 0 ;;
                -[upgChrtT]) shift ;;
                -*) ;;
                *) return 1 ;;
            esac
            shift
        done
        return 1
    }
    # Prints the command word of a sudo call: the first non-option word after the
    # sudo options (same scan as above). Arguments are never logged, since they can
    # carry passwords (psql -c "ALTER USER ... PASSWORD ...").
    _gv_sudo_command_word() {
        while [ $# -gt 0 ]; do
            case "$1" in
                --) shift; break ;;
                --*) ;;
                -[upgChrtT]) shift ;;
                -*) ;;
                *) break ;;
            esac
            shift
        done
        printf '%s' "${1:--}"
    }
    sudo() {
        local _nonint=0
        _gv_sudo_is_noninteractive "$@" && _nonint=1
        if [ "$_nonint" = 0 ] && [ "${_GV_SUDO_SKIP_LOG:-0}" != 1 ] \
            && ! "$_GV_REAL_SUDO" -n true 2>/dev/null; then
            mkdir -p "$(dirname "$GV_SUDO_ASKED_FILE")" 2>/dev/null || true
            printf '%s | %s:%s | %s\n' "$(date -Is)" "${BASH_SOURCE[1]:-?}" "${BASH_LINENO[0]:-0}" "$(_gv_sudo_command_word "$@")" \
                >> "$GV_SUDO_ASKED_FILE" 2>/dev/null || true
        fi
        "$_GV_REAL_SUDO" "$@"
    }
fi

gv_sudo_external() {
    if [ "$GV_SUDO_NO_PROMPT" = 1 ]; then
        PATH="$_GV_SUDO_LIB_DIR/sudo_no_prompt:$PATH" GUAARDVARK_REAL_SUDO="$_GV_REAL_SUDO" \
            GUAARDVARK_SUDO_REFUSED="$GV_SUDO_REFUSED_FILE" "$@"
    else
        "$@"
    fi
}
