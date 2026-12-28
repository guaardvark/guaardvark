#!/bin/bash
# Guaardvark bootstrap installer — safe to run via:
#   curl -fsSL https://raw.githubusercontent.com/guaardvark/guaardvark/main/install.sh | bash
#
# Installs the newest release and hands off to ./start.sh, which does the real
# work (Python 3.12, venv, Node deps, PostgreSQL, Redis, Ollama, migrations,
# frontend build). A release is a signed tag vX.Y.Z; its signature is checked
# against packaging/release-signers (see verify_release below). Re-running
# moves an existing install to the newest release. Overridables:
#   GUAARDVARK_HOME      install directory        (default: ~/guaardvark)
#   GUAARDVARK_REPO_URL  repo to clone            (default: official GitHub)
#   GUAARDVARK_BRANCH    a branch or tag to install instead of the newest
#                        release, with no signature check. For development:
#                        GUAARDVARK_BRANCH=main installs the tip of main.
#   GUAARDVARK_NO_START  set to 1 to clone/update only, without launching
#   GUAARDVARK_PROFILE   chat installs Guaardvark Chat: chat, memory, documents
#                        and planning, without the media studio
#
# Everything lives inside main(), called on the last line — a truncated
# download can never execute a half-script.

set -euo pipefail

REPO_URL="${GUAARDVARK_REPO_URL:-https://github.com/guaardvark/guaardvark.git}"
BRANCH="${GUAARDVARK_BRANCH:-}"
DEST="${GUAARDVARK_HOME:-$HOME/guaardvark}"
SIGNERS_FILE="packaging/release-signers"
RELEASE_PRINCIPAL="guaardvark-release"
CANDIDATE_REF="refs/guaardvark-update/candidate"

if [ -t 1 ]; then
    C_GREEN=$'\033[0;32m'; C_YELLOW=$'\033[1;33m'; C_RED=$'\033[0;31m'; C_RESET=$'\033[0m'
else
    C_GREEN=""; C_YELLOW=""; C_RED=""; C_RESET=""
fi
info()  { echo "${C_GREEN}[guaardvark]${C_RESET} $*"; }
warn()  { echo "${C_YELLOW}[guaardvark]${C_RESET} $*"; }
fail()  { echo "${C_RED}[guaardvark] ERROR:${C_RESET} $*" >&2; exit 1; }

ensure_git() {
    command -v git >/dev/null 2>&1 && return 0
    warn "git is not installed — attempting to install it."
    if command -v apt-get >/dev/null 2>&1; then
        # sudo may prompt for a password; read it from the terminal, not the
        # curl pipe. Without a controlling terminal (headless), require
        # passwordless sudo.
        if ( : < /dev/tty ) 2>/dev/null; then
            sudo apt-get update -qq && sudo apt-get install -y git < /dev/tty \
                || fail "Could not install git. Install it manually (sudo apt-get install -y git) and re-run."
        else
            sudo -n apt-get install -y git \
                || { sudo -n apt-get update -qq && sudo -n apt-get install -y git; } \
                || fail "Could not install git non-interactively. Install it manually and re-run."
        fi
    elif command -v dnf >/dev/null 2>&1 && [ ! -e /run/ostree-booted ]; then
        if ( : < /dev/tty ) 2>/dev/null; then
            sudo dnf install -y git < /dev/tty \
                || fail "Could not install git. Install it manually (sudo dnf install -y git) and re-run."
        else
            sudo -n dnf install -y git \
                || fail "Could not install git non-interactively. Install it manually and re-run."
        fi
    else
        fail "git is required. Install it with your package manager and re-run."
    fi
}

# The Node.js build start.sh downloads needs libatomic.so.1, which stock Ubuntu
# 24.04 (desktop, server, WSL and the Docker image) does not ship. Install it
# up front on apt systems so the first start does not stop at the Node step.
ensure_libatomic() {
    command -v apt-get >/dev/null 2>&1 || return 0
    if command -v ldconfig >/dev/null 2>&1; then
        ldconfig -p 2>/dev/null | grep -q 'libatomic\.so\.1' && return 0
    fi
    dpkg -s libatomic1 >/dev/null 2>&1 && return 0
    info "Installing libatomic1, a system library Node.js needs."
    if ( : < /dev/tty ) 2>/dev/null; then
        sudo apt-get install -y libatomic1 < /dev/tty \
            || { sudo apt-get update -qq < /dev/tty && sudo apt-get install -y libatomic1 < /dev/tty; } \
            || warn "Could not install libatomic1. If the Node.js step fails, run: sudo apt-get install -y libatomic1"
    else
        sudo -n apt-get install -y libatomic1 \
            || { sudo -n apt-get update -qq && sudo -n apt-get install -y libatomic1; } \
            || warn "Could not install libatomic1 non-interactively. If the Node.js step fails, run: sudo apt-get install -y libatomic1"
    fi
}

# The newest vX.Y.Z tag the repository lists, or nothing.
latest_release_tag() {
    git ls-remote --tags --refs "$REPO_URL" 'v*' 2>/dev/null \
        | sed 's#.*refs/tags/##' \
        | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' \
        | sort -t. -k1.2,1n -k2,2n -k3,3n \
        | tail -n 1
}

# version_newer A B: true when X.Y.Z version A is higher than B.
version_newer() {
    local a1 a2 a3 b1 b2 b3
    IFS=. read -r a1 a2 a3 <<< "$1"
    IFS=. read -r b1 b2 b3 <<< "$2"
    case "$a1$a2$a3$b1$b2$b3" in ''|*[!0-9]*) return 1 ;; esac
    [ "$a1" -gt "$b1" ] && return 0; [ "$a1" -lt "$b1" ] && return 1
    [ "$a2" -gt "$b2" ] && return 0; [ "$a2" -lt "$b2" ] && return 1
    [ "$a3" -gt "$b3" ]
}

# The release keys this script was published with, the same lines as
# packaging/release-signers. A first install checks the release it clones
# against these, so the key comes from where this script came from, not from
# the tree being installed. Fingerprints are listed in the README.
EMBEDDED_SIGNERS='guaardvark-release namespaces="git" sk-ssh-ed25519@openssh.com AAAAGnNrLXNzaC1lZDI1NTE5QG9wZW5zc2guY29tAAAAIEBOSOTqNCqiJkLM/KdwOUSdE5v1WnOglApozLzomUN1AAAAFnNzaDpndWFhcmR2YXJrLXJlbGVhc2U= guaardvark-release A
guaardvark-release namespaces="git" sk-ecdsa-sha2-nistp256@openssh.com AAAAInNrLWVjZHNhLXNoYTItbmlzdHAyNTZAb3BlbnNzaC5jb20AAAAIbmlzdHAyNTYAAABBBLvIRMJTlpFRqT0au3yl0YvSWlu4C12KUrp396Mmhi+ISi53MXMHfE2wolr3mPoNiT0cJC3Xyprv1CI3HGr+UuIAAAAWc3NoOmd1YWFyZHZhcmstcmVsZWFzZQ== guaardvark-release B'

# embedded_signers: a file holding EMBEDDED_SIGNERS, printed when it lists a key.
embedded_signers() {
    local f
    f="$(mktemp)"
    printf '%s\n' "$EMBEDDED_SIGNERS" > "$f"
    if signers_list_a_key "$f"; then echo "$f"; else rm -f "$f"; return 1; fi
}

signers_list_a_key() {
    [ -f "$1" ] && grep -Eq "^${RELEASE_PRINCIPAL}[, ]" "$1"
}

# verify_release DIR REF TAG SIGNERS: true when REF in DIR is an annotated tag
# named TAG, signed (SSH) by a key SIGNERS lists for the release principal, on a
# commit whose VERSION file says the same version. The same rule as
# backend/utils/release_verify.py, in shell because Python may not be here yet.
verify_release() {
    local dir="$1" ref="$2" tag="$3" signers="$4" tmp commit ok=1
    command -v ssh-keygen >/dev/null 2>&1 || return 1
    [ "$(git -C "$dir" cat-file -t "$ref" 2>/dev/null)" = "tag" ] || return 1
    tmp="$(mktemp -d)" || return 1
    if git -C "$dir" cat-file tag "$ref" > "$tmp/object" \
        && grep -q '^-----BEGIN SSH SIGNATURE-----$' "$tmp/object"; then
        sed '/^-----BEGIN SSH SIGNATURE-----$/,$d' "$tmp/object" > "$tmp/payload"
        sed -n '/^-----BEGIN SSH SIGNATURE-----$/,$p' "$tmp/object" > "$tmp/signature"
        commit="$(sed -n '1s/^object //p' "$tmp/payload")"
        if ssh-keygen -Y verify -f "$signers" -I "$RELEASE_PRINCIPAL" -n git \
                -s "$tmp/signature" < "$tmp/payload" >/dev/null 2>&1 \
            && sed '/^$/q' "$tmp/payload" | grep -qx "tag $tag" \
            && sed '/^$/q' "$tmp/payload" | grep -qx "type commit" \
            && [ "$(git -C "$dir" show "$commit:VERSION" 2>/dev/null)" = "${tag#v}" ]; then
            ok=0
        fi
    fi
    rm -rf "$tmp"
    return "$ok"
}

# The signers file that came with this script, when it runs from a checkout
# or an unpacked copy of the repository rather than from a pipe.
script_signers() {
    local here="${BASH_SOURCE[0]:-}"
    [ -n "$here" ] && [ -f "$here" ] || return 1
    here="$(cd "$(dirname "$here")" && pwd)/$SIGNERS_FILE"
    signers_list_a_key "$here" && echo "$here"
}

install_release() {
    local tag signers temp_signers=""
    tag="$(latest_release_tag || true)"
    [ -n "$tag" ] || fail "Could not read the list of releases from $REPO_URL. Check your network connection and re-run."
    info "Installing Guaardvark ${tag#v} into $DEST..."
    # Shallow clone keeps the first download small; start.sh needs the
    # working tree, not history.
    git -c advice.detachedHead=false clone --depth 1 --branch "$tag" "$REPO_URL" "$DEST" \
        || fail "git clone failed. Check your network connection and re-run — cloning resumes from scratch."
    # A piped script checks against the keys embedded above; from then on every
    # update is checked against the installed copy.
    signers="$(script_signers || true)"
    if [ -z "$signers" ]; then
        signers="$(embedded_signers || true)"
        temp_signers="$signers"
    fi
    [ -n "$signers" ] || signers="$DEST/$SIGNERS_FILE"
    if signers_list_a_key "$signers"; then
        if verify_release "$DEST" "refs/tags/$tag" "$tag" "$signers"; then
            info "Release signature verified."
        else
            rm -rf "$DEST"
            fail "$tag is not signed with the Guaardvark release key, so it was not installed.
       (Checking the signature needs ssh-keygen from OpenSSH 8.2 or newer.)"
        fi
    else
        warn "Release ${tag#v} carries no release key yet, so its signature was not checked."
    fi
    [ -z "$temp_signers" ] || rm -f "$temp_signers"
}

update_release() {
    local tag current signers kept commit shallow embedded
    current="$(cat "$DEST/VERSION" 2>/dev/null || true)"
    tag="$(latest_release_tag || true)"
    if [ -z "$tag" ]; then
        warn "Could not read the list of releases. Continuing with the installed version."
        return 0
    fi
    if ! version_newer "${tag#v}" "$current"; then
        info "Guaardvark $current is the newest release."
        return 0
    fi
    if [ "$(git -C "$DEST" rev-list --count HEAD --not --remotes=origin '--tags=v*' 2>/dev/null || echo 0)" != "0" ]; then
        warn "$DEST has commits of its own, so it was left alone. To update it:
       git -C $DEST fetch $REPO_URL tag $tag && git -C $DEST merge $tag"
        return 0
    fi
    info "Updating $DEST from $current to ${tag#v}..."
    # The installed signers file decides, copied aside before anything is fetched.
    kept="$(mktemp)"
    cp "$DEST/$SIGNERS_FILE" "$kept" 2>/dev/null || : > "$kept"
    shallow=""
    [ "$(git -C "$DEST" rev-parse --is-shallow-repository 2>/dev/null)" = "true" ] && shallow="--depth=1"
    if ! git -C "$DEST" fetch --no-tags --force $shallow "$REPO_URL" "+refs/tags/$tag:$CANDIDATE_REF"; then
        rm -f "$kept"
        warn "Could not download $tag. Continuing with the installed version."
        return 0
    fi
    signers="$kept"
    if ! signers_list_a_key "$signers"; then
        # An install from before releases were signed has no key to check with:
        # it uses the keys embedded in this script.
        embedded="$(embedded_signers || true)"
        if [ -n "$embedded" ]; then
            mv "$embedded" "$kept"
        else
            commit="$(git -C "$DEST" rev-parse "$CANDIDATE_REF^{commit}" 2>/dev/null || true)"
            git -C "$DEST" show "$commit:$SIGNERS_FILE" > "$kept" 2>/dev/null || : > "$kept"
        fi
    fi
    if signers_list_a_key "$signers"; then
        if ! verify_release "$DEST" "$CANDIDATE_REF" "$tag" "$signers"; then
            git -C "$DEST" update-ref -d "$CANDIDATE_REF"
            rm -f "$kept"
            fail "$tag is not signed with the Guaardvark release key, so it was not installed. $DEST is unchanged."
        fi
        info "Release signature verified."
    else
        warn "Release ${tag#v} carries no release key yet, so its signature was not checked."
    fi
    rm -f "$kept"
    if git -C "$DEST" -c advice.detachedHead=false checkout --detach "$CANDIDATE_REF^{commit}"; then
        git -C "$DEST" update-ref "refs/tags/$tag" "$(git -C "$DEST" rev-parse "$CANDIDATE_REF")" 2>/dev/null || true
        git -C "$DEST" update-ref -d "$CANDIDATE_REF"
    else
        warn "Could not switch $DEST to $tag (local changes?). Continuing with the current checkout."
    fi
}

clone_or_update() {
    if [ -d "$DEST/.git" ]; then
        # Existing checkout: only touch it if it is actually a guaardvark clone.
        local origin
        origin="$(git -C "$DEST" remote get-url origin 2>/dev/null || true)"
        case "$origin" in
            *guaardvark*|"$REPO_URL")
                if [ -n "$BRANCH" ]; then
                    info "Existing install found at $DEST — updating (git pull --ff-only)..."
                    git -C "$DEST" pull --ff-only \
                        || warn "Could not fast-forward $DEST (local changes?). Continuing with the current checkout."
                else
                    update_release
                fi
                ;;
            *)
                fail "$DEST exists but is not a Guaardvark checkout (origin: ${origin:-none}).
       Set GUAARDVARK_HOME to a different directory and re-run."
                ;;
        esac
    elif [ -e "$DEST" ] && [ -n "$(ls -A "$DEST" 2>/dev/null)" ]; then
        fail "$DEST exists and is not empty. Set GUAARDVARK_HOME to a different directory and re-run."
    elif [ -n "$BRANCH" ]; then
        info "Cloning $REPO_URL ($BRANCH, not a verified release) into $DEST..."
        git clone --depth 1 --branch "$BRANCH" "$REPO_URL" "$DEST" \
            || fail "git clone failed. Check your network connection and re-run — cloning resumes from scratch."
    else
        install_release
    fi
}

main() {
    [ "$(uname -s)" = "Linux" ] || warn "Guaardvark's installer targets Linux; other platforms are unsupported and may not work."
    ensure_git
    ensure_libatomic
    clone_or_update
    chmod +x "$DEST/start.sh" "$DEST/stop.sh" 2>/dev/null || true

    if [ "${GUAARDVARK_NO_START:-0}" = "1" ]; then
        info "Clone complete (GUAARDVARK_NO_START=1). To launch:  cd $DEST && ./start.sh"
        return 0
    fi

    info "Handing off to start.sh — first run installs everything and can take a while."
    cd "$DEST"
    # GUAARDVARK_PROFILE=chat installs Guaardvark Chat; start.sh keeps the choice in .env.
    set --
    [ -z "${GUAARDVARK_PROFILE:-}" ] || set -- --profile "$GUAARDVARK_PROFILE"
    # Under `curl | bash`, stdin is the script pipe. start.sh (and sudo/apt
    # inside it) must talk to the real terminal, so reattach stdin to /dev/tty
    # when one exists; headless runs proceed with stdin at /dev/null.
    if ( : < /dev/tty ) 2>/dev/null; then
        exec ./start.sh "$@" < /dev/tty
    else
        warn "No controlling terminal — running start.sh non-interactively."
        exec ./start.sh "$@" < /dev/null
    fi
}

main "$@"
