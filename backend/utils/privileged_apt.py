"""Install apt packages from a Flask request, without a terminal.

A web handler cannot answer an interactive sudo prompt. Stock Ubuntu does not
grant passwordless sudo, so `sudo apt-get install` from an API route fails (or
hangs until timeout) on the machine a person actually uses. Two ways in, tried
in order:

  0. already root (``os.geteuid() == 0``) — the published container images run
     the backend as root and have neither sudo nor pkexec, so apt runs directly
  1. ``sudo -n`` — silent when the host is configured for it
  2. ``pkexec`` — raises a password dialog on the user's desktop

When neither is possible the caller hands back a command to paste. Package
names are allowlisted at the call site: they are interpolated into a shell
line run as root.
"""
from __future__ import annotations

import logging
import os
import shlex
import shutil
import subprocess
from typing import Callable, Dict, FrozenSet, Iterable, Optional

logger = logging.getLogger(__name__)

SudoProbe = Callable[[], bool]
DesktopProbe = Callable[[], bool]
RootProbe = Callable[[], bool]


def running_as_root() -> bool:
    """True when this process is root, as the backend is in the container images."""
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid) and geteuid() == 0


def passwordless_sudo_available() -> bool:
    """True when ``sudo -n`` runs without prompting for a password."""
    try:
        result = subprocess.run(
            ["sudo", "-n", "true"], capture_output=True, timeout=10
        )
        return result.returncode == 0
    except Exception:
        return False


def desktop_session_available() -> bool:
    """True when pkexec can raise a graphical password prompt.

    pkexec defers to polkit, which needs an authentication agent attached to the
    caller's session. The backend inherits DISPLAY/WAYLAND_DISPLAY and the
    session bus when launched from a desktop session; with none of those there
    is nothing to prompt on.
    """
    if not shutil.which("pkexec"):
        return False
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    return bool(
        os.environ.get("DBUS_SESSION_BUS_ADDRESS") or os.environ.get("XDG_RUNTIME_DIR")
    )


def manual_apt_command(packages: Iterable[str], *, root_probe: Optional[RootProbe] = None) -> str:
    """The exact line a user should paste to install ``packages`` themselves.

    Without ``sudo`` when the backend is root: a container has no sudo, and the
    line is meant for a shell like the backend's (``podman exec``)."""
    names = " ".join(packages)
    if (root_probe or running_as_root)():
        return "apt-get update && apt-get install -y " + names
    return "sudo apt-get update && sudo apt-get install -y " + names


def apt_install_script(
    packages: list,
    *,
    allowed: FrozenSet[str],
    no_candidate_fallbacks: Optional[Dict[str, str]] = None,
) -> str:
    """One shell line that refreshes the index then installs ``packages``.

    Combined on purpose: pkexec authenticates per invocation, so splitting
    update and install would ask for a password twice. The index refresh is
    best-effort — a warm cache can still satisfy the install.

    ``no_candidate_fallbacks`` maps a package to the one installed instead when
    apt has no candidate for it (Debian has ``firefox-esr`` and no ``firefox``).
    The choice is made in the script, after the index refresh: a container's
    apt lists are empty until then, so asking apt earlier says nothing.
    """
    fallbacks = no_candidate_fallbacks or {}
    unknown = [p for p in packages if p not in allowed]
    unknown += [fallbacks[p] for p in packages if p in fallbacks and fallbacks[p] not in allowed]
    if unknown:
        raise ValueError(f"Refusing to install unexpected packages: {unknown}")
    picks, words = [], []
    for i, pkg in enumerate(packages):
        if pkg not in fallbacks:
            words.append(shlex.quote(pkg))
            continue
        var = f"GV_PKG_{i}"
        picks.append(
            f"{var}={shlex.quote(pkg)}; "
            f"LC_ALL=C apt-cache policy {shlex.quote(pkg)} 2>/dev/null "
            f"| grep -q 'Candidate: [^(]' || {var}={shlex.quote(fallbacks[pkg])}; "
        )
        words.append(f'"${var}"')
    return (
        "apt-get update -qq || true; "
        + "".join(picks)
        + f"DEBIAN_FRONTEND=noninteractive apt-get install -y {' '.join(words)}"
    )


def escalation_method(
    *,
    sudo_probe: Optional[SudoProbe] = None,
    desktop_probe: Optional[DesktopProbe] = None,
    root_probe: Optional[RootProbe] = None,
) -> str:
    """``root``, ``sudo``, ``pkexec``, or ``none`` — what a later install would use."""
    if (root_probe or running_as_root)():
        return "root"
    if (sudo_probe or passwordless_sudo_available)():
        return "sudo"
    if (desktop_probe or desktop_session_available)():
        return "pkexec"
    return "none"


def run_privileged_apt(
    packages: list,
    *,
    allowed: FrozenSet[str],
    timeout: int = 600,
    log_label: str = "apt",
    sudo_probe: Optional[SudoProbe] = None,
    desktop_probe: Optional[DesktopProbe] = None,
    root_probe: Optional[RootProbe] = None,
    no_candidate_fallbacks: Optional[Dict[str, str]] = None,
) -> dict:
    """Install apt packages as root, without a terminal.

    Returns method=``none`` when neither escalation route exists, so the
    caller can fall back to telling the user what to run by hand.
    """
    script = apt_install_script(
        packages, allowed=allowed, no_candidate_fallbacks=no_candidate_fallbacks
    )
    if (root_probe or running_as_root)():
        cmd, method = ["/bin/sh", "-c", script], "root"
    elif (sudo_probe or passwordless_sudo_available)():
        cmd, method = ["sudo", "-n", "/bin/sh", "-c", script], "sudo"
    elif (desktop_probe or desktop_session_available)():
        cmd, method = ["pkexec", "/bin/sh", "-c", script], "pkexec"
    else:
        return {"ok": False, "method": "none", "returncode": None, "stderr": ""}

    logger.info("%s: escalating via %s for %s", log_label, method, packages)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "method": method, "returncode": "timeout", "stderr": ""}

    return {
        "ok": result.returncode == 0,
        "method": method,
        "returncode": result.returncode,
        "stderr": (result.stderr or ""),
    }
