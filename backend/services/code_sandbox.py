"""Run code a model wrote without network access.

execute_python and execute_javascript run what a chat model writes. Unless
the person allows it (Settings, model_code_network, a sub-option of Web access
that counts only while Web access is on; both off by default), that code runs
with no network: on Linux inside a bubblewrap network namespace, where
connections fail with "Network is unreachable" and names do not resolve, while
files, devices and the working folder stay as they are. Loopback inside the
namespace is its own, so the code cannot reach local services either. Where no
such sandbox is available (no bwrap, a container without user namespaces,
macOS, Windows), the code is not run and the reason says how to allow it.

A model's reply is text; it reaches the network only when something runs it.
This is the limit on the part of Guaardvark that runs it.
"""
from __future__ import annotations

import functools
import logging
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple, Union

logger = logging.getLogger(__name__)

SETTING_KEY = "model_code_network"
WEB_ACCESS_KEY = "allow_web_search"

# Same files and devices as a normal run; only the network is new and empty.
_BWRAP_ARGS = ["--bind", "/", "/", "--dev-bind", "/dev", "/dev", "--proc", "/proc",
               "--unshare-net", "--die-with-parent", "--"]


def _on(key: str) -> bool:
    from backend.utils.settings_utils import get_setting
    return str(get_setting(key, default="false")).strip().lower() in ("true", "1", "yes", "on")


def network_allowed() -> bool:
    """Whether model-run code may use the network: Network Access set to
    Internet, and Web access and its "code it runs" sub-option both on (both
    off by default)."""
    try:
        from backend.utils.network_access import INTERNET, get_mode

        return _on(WEB_ACCESS_KEY) and _on(SETTING_KEY) and get_mode() == INTERNET
    except Exception:
        return False


@functools.lru_cache(maxsize=1)
def _bwrap() -> Optional[str]:
    """bwrap's path when it can make a network namespace here, else None.

    Checked once by running `true` inside one: Ubuntu's AppArmor rule on
    unprivileged user namespaces stops `unshare` but allows bwrap, and a
    container without user namespaces stops both.
    """
    if not sys.platform.startswith("linux"):
        return None
    path = shutil.which("bwrap")
    if not path:
        return None
    try:
        probe = subprocess.run([path, *_BWRAP_ARGS, "true"], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.info("code sandbox: bwrap probe failed: %s", exc)
        return None
    if probe.returncode != 0:
        logger.info("code sandbox: bwrap cannot make a network namespace here: %s",
                    (probe.stderr or b"").decode(errors="replace").strip()[:200])
        return None
    return path


def wrap(command: List[str]) -> Tuple[Optional[List[str]], Optional[str]]:
    """(command to run, None), or (None, why it cannot run).

    With the network allowed the command is unchanged. Otherwise it runs in a
    network namespace, or not at all where none can be made.
    """
    if network_allowed():
        return list(command), None
    bwrap = _bwrap()
    if bwrap:
        return [bwrap, *_BWRAP_ARGS, *command], None
    if sys.platform.startswith("linux"):
        how = ("Installing bubblewrap (the bwrap command) lets it run without the network; "
               "inside a container, user namespaces must be allowed.")
    else:
        how = "This system has no sandbox Guaardvark can use to cut code off from the network."
    return None, ("Code the assistant writes runs without internet access, and this machine cannot "
                  f"enforce that. {how} To run it with network access, turn on Web access and "
                  "its \"code it runs\" option in Settings → Chat.")


def wrap_confined(command: List[str], folder: Union[str, Path]) -> Tuple[Optional[List[str]], Optional[str]]:
    """(command to run, None), or (None, why it cannot run): ``command`` with
    no network and one writable folder.

    For code an agent wrote in a working folder (a swarm task's worktree) and
    now runs, such as its tests. Everything else on the machine is read-only,
    /tmp is a fresh empty one, and the command starts in ``folder``. Unlike
    wrap(), no setting opens the network.
    """
    bwrap = _bwrap()
    if not bwrap:
        return None, "This machine has no sandbox (bubblewrap) to confine the command to one folder."
    folder = str(Path(folder).resolve())
    return [bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
            "--bind", folder, folder, "--chdir", folder,
            "--unshare-net", "--die-with-parent", "--", *command], None
