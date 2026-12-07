#!/bin/bash
# scripts/lib/network_access.sh: Network Access for shell scripts.
#
# The mode lives in Guaardvark's database and is read through
# backend/utils/network_access.py, so every process agrees on it.
#
#   gv_network_mode                print off | local | internet (off when it cannot be read)
#   gv_network_allows NEEDED       true when the mode reaches NEEDED (local | internet)
#   gv_network_refusal MODE NEEDED [ACTION]
#                                  the sentence a person reads, worded as the backend words it
#   gv_may_download WHAT           true when this script may download WHAT from the internet;
#                                  otherwise says why (stderr) and returns 1
#   gv_network_offline_env [MODE]  export the variables that keep a program this script
#                                  starts from downloading on its own (none for internet)
#   gv_network_run CMD...          run CMD with those variables, leaving this shell's alone:
#                                  a `pip install -r` then passes when everything is
#                                  installed and fails at once when something is missing
#
# start.sh sets GV_START_CONTEXT=1 (and passes it to the scripts it runs), which
# gives gv_may_download start.sh's rule, see gv_start_network. Everywhere else
# (plugin start scripts) it follows the mode.
#
# GV_NETWORK_ROOT is the checkout; it defaults to two folders above this file.
# backend/utils/child_network.py holds the same proxy values for Python; a test
# keeps the two in step.

GV_NETWORK_ROOT="${GV_NETWORK_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
GV_NETWORK_CLOSED_PROXY="http://127.0.0.1:9"
GV_NETWORK_LOOPBACK_NO_PROXY="localhost,127.0.0.1,::1"
GV_NETWORK_LOCAL_NO_PROXY=".local,.lan,.home.arpa,.internal,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,169.254.0.0/16"

# Runs `python -m backend.utils.network_access ARGS` with the checkout's venv,
# its .env loaded when DATABASE_URL is not already set. 127 without a venv.
_gv_network_helper() {
    local py="$GV_NETWORK_ROOT/backend/venv/bin/python"
    [ -x "$py" ] || return 127
    (
        cd "$GV_NETWORK_ROOT" || exit 1
        if [ -z "${DATABASE_URL:-}" ] && [ -f .env ]; then
            set -a
            # shellcheck disable=SC1091
            . ./.env >/dev/null 2>&1
            set +a
        fi
        # type -P: start.sh defines a `timeout` function on macOS, which exec cannot run.
        if [ -n "$(type -P timeout)" ]; then
            exec timeout 30 "$py" -m backend.utils.network_access "$@"
        fi
        exec "$py" -m backend.utils.network_access "$@"
    )
}

# Reads the mode once per script run into GV_NETWORK_MODE.
_gv_network_load() {
    [ -n "${GV_NETWORK_MODE:-}" ] && return 0
    local mode
    # GUAARDVARK_NETWORK_ACCESS_MODE pins the mode, as in Python; no venv needed to read it.
    mode="$(printf '%s' "${GUAARDVARK_NETWORK_ACCESS_MODE:-}" | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')"
    case "$mode" in
        off|local|internet) GV_NETWORK_MODE="$mode"; return 0 ;;
    esac
    # `|| true`: under set -eo pipefail a failed read must fall back to off, not end the caller.
    mode="$(_gv_network_helper mode 2>/dev/null | tail -n 1)" || true
    case "$mode" in
        off|local|internet) ;;
        *) mode=off ;;
    esac
    GV_NETWORK_MODE="$mode"
}

gv_network_mode() {
    _gv_network_load
    echo "$GV_NETWORK_MODE"
}

_gv_network_rank() {
    case "$1" in
        internet) echo 2 ;;
        local) echo 1 ;;
        *) echo 0 ;;
    esac
}

gv_network_allows() {
    _gv_network_load
    [ "$(_gv_network_rank "$GV_NETWORK_MODE")" -ge "$(_gv_network_rank "${1:-internet}")" ]
}

# Same words as blocked_message() in backend/utils/network_access.py, for a refusal with no host.
gv_network_refusal() {
    local mode="$1" needed="${2:-internet}" action="${3:-}" head target label sentence
    if [ "$mode" = off ]; then head="Network Access is off"; else head="Network Access is set to Local network"; fi
    if [ "$needed" = local ]; then target="your local network"; label="Local network"
    else target="the internet"; label="Internet"; fi
    sentence="$head, so Guaardvark cannot reach $target"
    [ -n "$action" ] && sentence="$sentence to $action"
    echo "$sentence. Set Network Access to $label in Settings to allow it."
}

_gv_network_say() {
    if declare -F vader_warn >/dev/null 2>&1; then
        vader_warn "$*"
    else
        echo "$*" >&2
    fi
}

# start.sh's rule for its automatic downloads, decided once per run into GV_START_NETWORK:
#   allowed   ./start.sh --allow-downloads (GV_START_ALLOW_DOWNLOADS=1); no venv yet, or one whose
#             first bootstrap never finished (no .guaardvark_bootstrap_ts): this run is the
#             installation; no mode recorded yet (the first start of a fresh install, or of this
#             version on an older one, which becomes Internet); or the mode is Internet
#   off|local the stored mode keeps the internet out
#   unknown   the database could not be read (not cached: a later step may read it)
gv_start_network() {
    [ -n "${GV_START_NETWORK:-}" ] && return 0
    local stored
    if [ "${GV_START_ALLOW_DOWNLOADS:-0}" = 1 ] || [ ! -x "$GV_NETWORK_ROOT/backend/venv/bin/python" ] \
       || [ ! -f "$GV_NETWORK_ROOT/backend/venv/.guaardvark_bootstrap_ts" ]; then
        GV_START_NETWORK=allowed
        return 0
    fi
    if ! stored="$(_gv_network_helper stored 2>/dev/null | tail -n 1)"; then
        return 1
    fi
    case "$stored" in
        none|internet) GV_START_NETWORK=allowed ;;
        off|local) GV_START_NETWORK="$stored" ;;
        *) return 1 ;;
    esac
    return 0
}

gv_may_download() {
    local what="$1"
    if [ "${GV_START_CONTEXT:-0}" = 1 ]; then
        if ! gv_start_network; then
            _gv_network_say "start.sh could not read the Network Access setting, so it did not download $what. Run ./start.sh --allow-downloads to let this start download it."
            return 1
        fi
        [ "$GV_START_NETWORK" = allowed ] && return 0
        _gv_network_say "$(gv_network_refusal "$GV_START_NETWORK" internet "download $what") To allow this start's downloads only, run ./start.sh --allow-downloads."
        return 1
    fi
    gv_network_allows internet && return 0
    _gv_network_say "$(gv_network_refusal "$GV_NETWORK_MODE" internet "download $what")"
    return 1
}

gv_network_offline_env() {
    local mode="${1:-}" bypass name
    if [ -z "$mode" ]; then
        _gv_network_load
        mode="$GV_NETWORK_MODE"
    fi
    [ "$mode" = internet ] && return 0
    bypass="$GV_NETWORK_LOOPBACK_NO_PROXY"
    [ "$mode" = local ] && bypass="$bypass,$GV_NETWORK_LOCAL_NO_PROXY"
    for name in HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy; do
        export "$name=$GV_NETWORK_CLOSED_PROXY"
    done
    # Not a local named no_proxy: exporting a local leaves the child without it.
    export NO_PROXY="$bypass" no_proxy="$bypass"
    export PIP_NO_INDEX=1 npm_config_offline=true HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
}

gv_network_run() {
    _gv_network_load
    ( gv_network_offline_env "$GV_NETWORK_MODE"; "$@" )
}
