#!/bin/bash
# scripts/lib/pkg_install.sh — system packages through apt (Debian, Ubuntu) or dnf
# (Fedora and derivatives such as Nobara). Sourced by scripts/lib/apt_install.sh,
# so every script that loads that file has these too.
#
# Callers name packages the Debian way; gv_dnf_names translates them for dnf.
# Image-based Fedora (Bazzite, Silverblue, Kinoite) has dnf but cannot install
# into the running system, so it gets a notice instead of an obscure failure.

# gv_pkg_manager: prints apt, dnf, rpm-ostree, or nothing (macOS, others).
gv_pkg_manager() {
    if command -v apt-get >/dev/null 2>&1; then
        echo apt
    elif [ -e /run/ostree-booted ]; then
        echo rpm-ostree
    elif command -v dnf >/dev/null 2>&1; then
        echo dnf
    fi
}

# gv_dnf_names PKG... — Fedora names for Debian package names; unknown names pass through.
gv_dnf_names() {
    local p maj out=""
    for p in "$@"; do
        case "$p" in
            redis-server)            out="$out valkey valkey-compat-redis" ;;  # compat adds redis-cli/redis-server
            postgresql)              out="$out postgresql-server" ;;
            ffmpeg)                  out="$out ffmpeg-free" ;;
            build-essential)         out="$out gcc gcc-c++ make" ;;
            npm)                     out="$out nodejs-npm" ;;
            libatomic1)              out="$out libatomic" ;;
            libportaudio2)           out="$out portaudio" ;;
            melt)                    out="$out mlt" ;;  # its program is named mlt-melt there
            python3*-dev)            out="$out ${p%-dev}-devel" ;;
            python3*-venv)           out="$out ${p%-venv}" ;;  # venv ships in python3.X itself
            postgresql-[0-9]*-pgvector)
                maj="${p#postgresql-}"; out="$out postgresql${maj%-pgvector}-pgvector" ;;
            *)                       out="$out $p" ;;
        esac
    done
    # shellcheck disable=SC2086  # one word per package
    printf '%s\n' $out | awk '!seen[$0]++' | tr '\n' ' ' | sed 's/ $//'
}

# gv_pkg_names PKG... — the names this system's package manager uses.
gv_pkg_names() {
    case "$(gv_pkg_manager)" in
        dnf|rpm-ostree) gv_dnf_names "$@" ;;
        *)              echo "$*" ;;
    esac
}

# gv_pkg_hint PKG... — the install command to show a person, in this system's terms.
gv_pkg_hint() {
    case "$(gv_pkg_manager)" in
        dnf)        echo "sudo dnf install -y $(gv_dnf_names "$@")" ;;
        rpm-ostree) echo "sudo rpm-ostree install $(gv_dnf_names "$@") (then reboot), or run Guaardvark inside a toolbox/distrobox" ;;
        *)          echo "sudo apt-get install -y $*" ;;
    esac
}

_gv_immutable_notice() {
    [ "${_GV_IMMUTABLE_NOTICE_SHOWN:-0}" = 1 ] && return 0
    _GV_IMMUTABLE_NOTICE_SHOWN=1   # once per script; each names its own packages
    local msg="This is an image-based system (rpm-ostree, e.g. Bazzite or Silverblue): dnf cannot install system packages here. Run Guaardvark inside a Fedora toolbox or distrobox ('toolbox create && toolbox enter', then ./start.sh), or layer the packages with 'sudo rpm-ostree install $(gv_dnf_names "$@")' and reboot."
    if declare -F vader_warn >/dev/null 2>&1; then vader_warn "$msg"; else echo "WARNING: $msg" >&2; fi
}

# gv_melt_missing — the packages (Debian names) this system still needs to put
# finished videos together: melt itself, and frei0r-plugins for the Video
# Editor's glow and pixelate filters. Empty when there is nothing to install.
# Shotcut's own melt brings its filters with it.
gv_melt_missing() {
    if [ -n "${VIDEO_EDITOR_MELT_PATH:-${MELT_PATH:-}}" ] || [ -x "${GV_ROOT:-}/snap/shotcut/current/melt" ]; then
        return 0
    fi
    local need="" dir found=0
    command -v melt >/dev/null 2>&1 || command -v mlt-melt >/dev/null 2>&1 || need="melt"
    for dir in "${GV_ROOT:-}"/usr/lib/frei0r-1 "${GV_ROOT:-}"/usr/lib64/frei0r-1 "${GV_ROOT:-}"/usr/lib/*/frei0r-1; do
        [ -d "$dir" ] && found=1
    done
    [ "$found" = 1 ] || need="$need frei0r-plugins"
    echo "${need# }"
}

# gv_dnf_install PKG... — Fedora names. Same rules as gv_apt_install: follows
# Network Access when loaded, and GV_APT_SUDO="sudo -n" means never prompt.
gv_dnf_install() {
    command -v dnf >/dev/null 2>&1 || return 1
    if declare -F gv_may_download >/dev/null 2>&1 && ! gv_may_download "system packages ($*)"; then
        return 1
    fi
    local as_root="${GV_APT_SUDO:-sudo}"
    $as_root dnf install -y "$@"
}

# gv_sys_install PKG... — Debian package names, installed with whichever manager this system has.
gv_sys_install() {
    case "$(gv_pkg_manager)" in
        apt)        gv_apt_install "$@" ;;
        # shellcheck disable=SC2046  # one word per package
        dnf)        gv_dnf_install $(gv_dnf_names "$@") ;;
        rpm-ostree) _gv_immutable_notice "$@"; return 1 ;;
        *)          return 1 ;;
    esac
}
