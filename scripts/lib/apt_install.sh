#!/bin/bash
# scripts/lib/apt_install.sh — apt-get install that survives empty package lists.
# Sourced by start.sh (which scripts/platform/linux.sh relies on) and start_postgres.sh.
# Also loads scripts/lib/pkg_install.sh (dnf on Fedora, gv_sys_install).
#
# Fresh cloud, container and minimal server images ship with no apt package
# lists, so a bare `apt-get install` answers "Unable to locate package" for
# packages the release does carry (zstd, postgresql-16-pgvector, python3.12-dev).

# gv_apt_install PKG...
#   sudo apt-get install -y PKG...; when that fails, refresh the package lists
#   once per run (shared with child scripts through _GV_APT_REFRESHED) and try
#   again. Returns apt-get's status. Output goes wherever the caller sends it.
#   GV_APT_SUDO="sudo -n" makes a caller that must never prompt say so.
#   A script that loaded scripts/lib/network_access.sh (start.sh and what it runs)
#   installs only when gv_may_download allows it; run by hand, nothing is asked.
gv_apt_install() {
    command -v apt-get >/dev/null 2>&1 || return 1
    if declare -F gv_may_download >/dev/null 2>&1 && ! gv_may_download "system packages ($*)"; then
        return 1
    fi
    local as_root="${GV_APT_SUDO:-sudo}"
    $as_root apt-get install -y "$@" && return 0
    [ "${_GV_APT_REFRESHED:-0}" = 1 ] && return 1
    _GV_APT_REFRESHED=1
    export _GV_APT_REFRESHED
    $as_root apt-get update -qq || return 1
    $as_root apt-get install -y "$@"
}

# shellcheck source=scripts/lib/pkg_install.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/pkg_install.sh"
