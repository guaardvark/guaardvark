"""The Chromium build the agent's browser tools launch through Playwright.

The playwright wheel carries its driver but no browser. Each Playwright
release launches one exact Chromium build, so a missing browser and a
Playwright upgrade look the same to the browser tools: the launch fails with
"Executable doesn't exist". Settings > Chat > Agent browser shows whether that
build is here and offers Install, which runs Playwright's own installer. That
click is the only path that downloads it; launching never does.

Install writes where Playwright itself looks: PLAYWRIGHT_BROWSERS_PATH, or its
per-user default (~/.cache/ms-playwright on Linux). It passes --no-remove so
builds other Playwright installs on the machine use are left alone.

The download is made by Playwright's own child process, which the in-process
network guard cannot see, so Install asks Network Access first and is refused
(HTTP 409, network_access_off) below the mode its download host needs.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Measured with Playwright 1.65.2 on Linux x86-64: the headless shell zip is
# 125.7 MiB and FFmpeg 2.2 MiB; 287 MB once unpacked.
DOWNLOAD_MB = 132
DOWNLOAD_HOST = "cdn.playwright.dev"

NEEDS_CLICK = ("The agent's browser installs only from its Install button in Settings > "
               "Chat > Agent browser.")

_CHECK_FOR_SECONDS = 30.0
_INSTALL_TIME_LIMIT_SECONDS = 1800
_MARKER = "INSTALLATION_COMPLETE"
_LOCATION = re.compile(r"Install location:\s+(.+)$")
_PERCENT = re.compile(r"(\d{1,3})% of ")

_lock = threading.Lock()
_install: Dict[str, Any] = {"state": "idle", "progress": None, "error": None,
                            "started_at": None, "finished_at": None}
_checked: Dict[str, Any] = {"at": 0.0, "result": None}


def _headless() -> bool:
    from backend.services.browser_automation_service import BROWSER_HEADLESS
    return BROWSER_HEADLESS


def browser_args() -> List[str]:
    """What `playwright install` is given: the headless shell the tools launch,
    or full Chromium when GUAARDVARK_BROWSER_HEADLESS is false."""
    return ["chromium", "--only-shell"] if _headless() else ["chromium", "--no-shell"]


def playwright_version() -> Optional[str]:
    try:
        from importlib.metadata import version
        return version("playwright")
    except Exception:
        return None


def _playwright_cmd(*args: str) -> List[str]:
    return [sys.executable, "-m", "playwright", *args]


def _locations() -> List[str]:
    """The folders this Playwright launches from, read with --dry-run, which
    prints them without touching the network."""
    out = subprocess.run(_playwright_cmd("install", "--dry-run", *browser_args()),
                         capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout).strip()[-300:] or
                           f"playwright install --dry-run exited {out.returncode}")
    return [m.group(1).strip() for line in out.stdout.splitlines()
            if (m := _LOCATION.search(line.strip()))]


def check(*, fresh: bool = False) -> Dict[str, Any]:
    """{"installed": bool, "missing": [folders], "problem": str|None}. Reused for 30 s."""
    with _lock:
        if (not fresh and _checked["result"] is not None
                and time.monotonic() - _checked["at"] < _CHECK_FOR_SECONDS):
            return dict(_checked["result"])
    if playwright_version() is None:
        result = {"installed": False, "missing": [], "problem": "the playwright package is not installed"}
    else:
        try:
            locations = _locations()
            missing = [p for p in locations if not os.path.isfile(os.path.join(p, _MARKER))]
            result = {"installed": bool(locations) and not missing, "missing": missing, "problem": None}
        except Exception as e:  # noqa: BLE001 - an unreadable state is "not installed", with the reason
            result = {"installed": False, "missing": [], "problem": str(e)[:300]}
    with _lock:
        _checked.update(at=time.monotonic(), result=dict(result))
    return result


def is_installed() -> bool:
    return check()["installed"]


def not_installed_reason() -> str:
    """What a browser tool answers when the browser cannot start for want of it."""
    version = playwright_version()
    if version is None:
        return ("The agent's browser is not available: the playwright Python package is not "
                "installed in the backend. Reinstall the backend requirements.")
    return (f"The agent's browser is not installed (Chromium for Playwright {version}, about "
            f"{DOWNLOAD_MB} MB from {DOWNLOAD_HOST}). Install it in Settings > Chat > Agent "
            f"browser, then try again. Until then use fetch_url or web_search to read pages.")


def is_missing_browser_error(error: BaseException) -> bool:
    return "Executable doesn't exist" in str(error)


def install_status() -> Dict[str, Any]:
    """For Settings > Chat > Agent browser."""
    state = check()
    with _lock:
        job = dict(_install)
    return {
        "playwright": playwright_version(),
        "browser": "Chromium headless shell" if _headless() else "Chromium",
        "installed": state["installed"],
        "problem": state["problem"],
        "size_mb": DOWNLOAD_MB,
        "download_host": DOWNLOAD_HOST,
        "location": os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or None,
        "install": job,
    }


def require_network() -> None:
    """Raise NetworkAccessBlocked unless Network Access reaches the download host:
    PLAYWRIGHT_DOWNLOAD_HOST when set (a mirror may be on the local network),
    otherwise the internet, where Playwright's CDN and its fallbacks sit."""
    from backend.utils import network_access as na
    action = "install the agent's browser"
    mirror = (os.environ.get("PLAYWRIGHT_DOWNLOAD_HOST") or "").strip()
    if mirror:
        na.require(mirror, "package-install", action=action)
    else:
        na.require_mode(na.INTERNET, "package-install", action=action, host=DOWNLOAD_HOST)


def start_install() -> Dict[str, Any]:
    """Download the browser in the background. The only path that fetches it.
    Raises NetworkAccessBlocked when Network Access does not allow the download."""
    if check(fresh=True)["installed"]:
        return install_status()
    with _lock:
        running = _install["state"] == "running"
    if not running:
        require_network()
    start = False
    with _lock:
        if _install["state"] != "running":
            _install.update({"state": "running", "progress": 0, "error": None,
                             "started_at": time.time(), "finished_at": None})
            start = True
    if start:
        threading.Thread(target=_run_install, daemon=True, name="agent-browser-install").start()
    return install_status()


def _run_install() -> None:
    cmd = _playwright_cmd("install", "--no-remove", *browser_args())
    logger.info("Agent browser: running %s", " ".join(cmd[1:]))
    tail: List[str] = []
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1)
        deadline = time.monotonic() + _INSTALL_TIME_LIMIT_SECONDS
        assert proc.stdout is not None
        # Progress bars are redrawn with carriage returns; split on both.
        for chunk in proc.stdout:
            for line in chunk.replace("\r", "\n").splitlines():
                line = line.strip()
                if not line:
                    continue
                tail = (tail + [line])[-20:]
                m = _PERCENT.search(line)
                if m:
                    with _lock:
                        _install["progress"] = min(99, int(m.group(1)))
            if time.monotonic() > deadline:
                proc.kill()
                raise RuntimeError(f"no result after {_INSTALL_TIME_LIMIT_SECONDS // 60} minutes")
        code = proc.wait(timeout=60)
        if code != 0:
            raise RuntimeError(f"playwright install exited {code}: {' | '.join(tail[-3:])[:300]}")
        if not check(fresh=True)["installed"]:
            raise RuntimeError("the install finished but the browser is still missing")
        with _lock:
            _install.update({"state": "done", "progress": 100, "finished_at": time.time()})
        logger.info("Agent browser installed")
    except Exception as e:  # noqa: BLE001 - every failure is a reason on the button
        logger.error("Agent browser install failed: %s", e)
        with _lock:
            _install.update({"state": "failed", "error": f"{e.__class__.__name__}: {str(e)[:300]}",
                             "finished_at": time.time()})
