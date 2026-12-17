"""Install a catalogued extension from the Plugins page, the CLI or the API.

An extension that lives in its own repository (Mr. McBeak) used to take five
steps across two checkouts: clone it, install its system packages, run its
setup, link its ``guaardvark/`` folder into ``extensions/<id>`` and restart.
This does the same in one press, as a background job:

    network   Network Access must reach the internet (the clone and the setup
              download models). Checked before the job starts, so the caller
              gets the usual ``network_access_off`` answer.
    checkout  A fresh clone, detached at the catalogued commit; or an existing
              checkout at the catalogued path, reused as it is when its origin
              is the catalogued repository (a developer's working copy is never
              moved to another commit). Anything else at that path is refused.
    setup     The extension's own setup script, with no terminal and the
              catalog's environment (Guaardvark's Python 3.12 for Mr. McBeak).
    libraries Shared libraries the extension needs at run time. A missing one
              is reported with the package that provides it; it is not fatal
              (``start.sh`` installs declared ``system_deps`` with its one
              password prompt), and it is not installed here: the backend never
              asks for sudo.
    link      ``extensions/<id>`` -> ``<checkout>/<subdir>``. An existing link
              to the same place is kept; anything else there is refused.
    restart   The link is recorded as a pending change, which raises the
              "restart to finish" state and rebuilds the served web UI.

One install runs at a time. Its output goes to ``logs/extension_install.log``.
"""
from __future__ import annotations

import ctypes.util
import logging
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
LOG_NAME = "extension_install.log"
_GIT_TIMEOUT_S = 600
_SETUP_TIMEOUT_S = 3 * 60 * 60


@dataclass(frozen=True)
class CatalogEntry:
    id: str
    name: str
    description: str
    repo: str                      # https clone URL
    ref: str                       # full commit id a fresh clone is pinned to
    subdir: str                    # the folder linked as extensions/<id>
    checkout_dir: Path             # where the repository lives
    setup: Tuple[str, ...] = ()    # command run in the checkout, no terminal
    setup_env: Dict[str, str] = field(default_factory=dict)
    # (library name for ctypes.util.find_library, package that provides it)
    libraries: Tuple[Tuple[str, str], ...] = ()
    download_gb: float = 0.0
    hosts: Tuple[str, ...] = ()    # what the clone and setup reach (egress.json)


def _guaardvark_python() -> Optional[str]:
    """The Python 3.12 this install runs on, outside its venv."""
    base = Path(sys.base_prefix) / "bin"
    for name in (f"python{sys.version_info.major}.{sys.version_info.minor}", "python3"):
        candidate = base / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _catalog() -> Dict[str, CatalogEntry]:
    env = {"MCBEAK_GUAARDVARK_LINK": "0"}  # Guaardvark links it itself
    py = _guaardvark_python()
    if py:
        env["MCBEAK_PYTHON"] = py
    mcbeak = CatalogEntry(
        id="mcbeak",
        name="Mr. McBeak",
        description=("Hands-free voice for Guaardvark and your coding agents: local speech "
                     "recognition and voices, one wake word per assistant. Adds the Voice "
                     "Team page and a Mr. McBeak card here."),
        repo="https://github.com/guaardvark/mr-mcbeak.git",
        ref="7e372ab610bd240c8ce1fee27c9b45d32468776a",
        subdir="guaardvark",
        checkout_dir=Path(os.environ.get("MCBEAK_HOME") or (Path.home() / "mr-mcbeak")),
        setup=("bash", "setup.sh"),
        setup_env=env,
        libraries=(("portaudio", "libportaudio2"),),
        download_gb=2.6,
        hosts=("github.com", "huggingface.co"),
    )
    return {mcbeak.id: mcbeak}


CATALOG: Dict[str, CatalogEntry] = _catalog()


class InstallRefused(Exception):
    """A precondition failed before anything was changed."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ─── state ────────────────────────────────────────────────────────────────────

_lock = threading.Lock()
_jobs: Dict[str, dict] = {}


def _set(ext_id: str, **changes) -> None:
    with _lock:
        job = _jobs.setdefault(ext_id, {})
        job.update(changes, updated_at=time.time())


def _log_path(root: Path) -> Path:
    return root / "logs" / LOG_NAME


def link_path(entry: CatalogEntry, root: Optional[Path] = None) -> Path:
    root = root or REPO_ROOT
    return root / "extensions" / entry.id


def _link_target(entry: CatalogEntry) -> Path:
    return entry.checkout_dir / entry.subdir


def is_linked(entry: CatalogEntry, root: Optional[Path] = None) -> bool:
    root = root or REPO_ROOT
    link = link_path(entry, root)
    try:
        return link.is_symlink() and link.resolve() == _link_target(entry).resolve() \
            and (link / "extension.json").is_file()
    except OSError:
        return False


def _loaded_ids() -> set:
    try:
        from backend import extensions as ext
        return {k for k, v in ext.load_report().items() if v.get("ok", True)}
    except Exception:  # noqa: BLE001 - a report we can't read means "not loaded"
        return set()


def missing_libraries(entry: CatalogEntry,
                      find: Callable[[str], Optional[str]] = ctypes.util.find_library) -> List[str]:
    """Packages whose shared library is not on this machine."""
    return [pkg for lib, pkg in entry.libraries if not find(lib)]


def status(ext_id: str, root: Optional[Path] = None, loaded: Optional[set] = None) -> dict:
    root = root or REPO_ROOT
    entry = CATALOG.get(ext_id)
    if entry is None:
        raise KeyError(ext_id)
    with _lock:
        job = dict(_jobs.get(ext_id) or {})
    linked = is_linked(entry, root)
    loaded = _loaded_ids() if loaded is None else loaded
    if job.get("state") == "installing":
        state = "installing"
    elif linked and ext_id in loaded:
        state = "installed"
    elif linked:
        state = "needs_restart"
    elif job.get("state") == "failed":
        state = "failed"
    else:
        state = "not_installed"
    return {
        "id": entry.id,
        "name": entry.name,
        "description": entry.description,
        "repo": entry.repo,
        "ref": entry.ref,
        "checkout": str(entry.checkout_dir),
        "download_gb": entry.download_gb,
        "state": state,
        "step": job.get("step"),
        "detail": job.get("detail"),
        "error": job.get("error"),
        "error_code": job.get("error_code"),
        "warnings": job.get("warnings") or [],
        "missing_packages": missing_libraries(entry),
        "log": str(_log_path(root)),
    }


def catalog(root: Optional[Path] = None) -> List[dict]:
    root = root or REPO_ROOT
    loaded = _loaded_ids()
    return [status(ext_id, root, loaded) for ext_id in CATALOG]


# ─── the job ──────────────────────────────────────────────────────────────────

def setup_env(entry: CatalogEntry, base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """The environment the setup script runs in: Guaardvark's own, minus the
    offline flags (HF_HUB_OFFLINE and the like) it may have inherited from the
    shell that started it, plus the catalog's variables. The install only runs
    once Network Access reaches the internet, and the setup's job is to
    download, so an inherited flag would only stop it partway through."""
    from backend.utils.child_network import OFFLINE_FLAGS

    env = dict(os.environ if base is None else base)
    for name in OFFLINE_FLAGS:
        env.pop(name, None)
    env.update(entry.setup_env)
    return env


def _run(cmd: List[str], cwd: Path, log, timeout: int, env: Optional[dict] = None,
         on_line: Optional[Callable[[str], None]] = None) -> int:
    log.write(f"\n$ {' '.join(cmd)}   (in {cwd})\n")
    log.flush()
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", start_new_session=True)
    deadline = time.monotonic() + timeout
    assert proc.stdout is not None
    for line in proc.stdout:
        log.write(line)
        log.flush()
        if on_line and line.strip():
            on_line(line.strip()[:200])
        if time.monotonic() > deadline:
            proc.kill()
            log.write(f"\n(timed out after {timeout} s)\n")
            return -9
    return proc.wait()


def _origin(path: Path) -> Optional[str]:
    try:
        out = subprocess.run(["git", "-C", str(path), "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _same_repo(a: Optional[str], b: str) -> bool:
    def norm(u: str) -> str:
        u = u.strip().rstrip("/")
        u = u[:-4] if u.endswith(".git") else u
        return u.replace("git@github.com:", "https://github.com/").lower()
    return bool(a) and norm(a) == norm(b)


def preflight(entry: CatalogEntry, root: Optional[Path] = None) -> None:
    """Refuse before changing anything. Raises InstallRefused."""
    root = root or REPO_ROOT
    link = link_path(entry, root)
    if (link.exists() or link.is_symlink()) and not is_linked(entry, root):
        raise InstallRefused(
            "link_taken",
            f"{link} already exists and is not a link to {_link_target(entry)}. "
            "Move it away, then install again.")
    co = entry.checkout_dir
    if co.exists():
        if not (co / ".git").exists():
            raise InstallRefused(
                "checkout_taken",
                f"{co} exists but is not a git checkout. Move it away, or set "
                f"the folder to use, then install again.")
        if not _same_repo(_origin(co), entry.repo):
            raise InstallRefused(
                "checkout_other_repo",
                f"{co} is a checkout of another repository ({_origin(co) or 'no origin'}), "
                f"not {entry.repo}.")


def _job(entry: CatalogEntry, root: Path) -> None:
    from backend.utils import update_state

    logs = _log_path(root)
    logs.parent.mkdir(parents=True, exist_ok=True)
    warnings: List[str] = []

    def step(name: str, detail: str = "") -> None:
        _set(entry.id, step=name, detail=detail)
        logger.info("extension install %s: %s %s", entry.id, name, detail)

    try:
        with open(logs, "a", encoding="utf-8") as log:
            log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} install {entry.id} =====\n")
            co = entry.checkout_dir

            if co.exists():
                step("checkout", f"Using the existing checkout at {co}")
                log.write(f"Reusing {co} as it is (origin {entry.repo}).\n")
            else:
                step("checkout", f"Downloading {entry.name}")
                co.parent.mkdir(parents=True, exist_ok=True)
                rc = _run(["git", "clone", "--quiet", entry.repo, str(co)], root, log, _GIT_TIMEOUT_S)
                if rc == 0:
                    rc = _run(["git", "-C", str(co), "checkout", "--quiet", "--detach", entry.ref],
                              root, log, _GIT_TIMEOUT_S)
                if rc != 0:
                    raise InstallRefused("clone_failed",
                                         f"Could not download {entry.name} (git exit {rc}); see {logs}.")

            if entry.setup:
                step("setup", f"Setting up {entry.name} (about {entry.download_gb:g} GB of models, once)")
                rc = _run(list(entry.setup), co, log, _SETUP_TIMEOUT_S, env=setup_env(entry),
                          on_line=lambda line: _set(entry.id, detail=line))
                if rc != 0:
                    raise InstallRefused("setup_failed",
                                         f"{entry.name}'s setup stopped (exit {rc}); see {logs}.")

            step("libraries", "Checking system libraries")
            for pkg in missing_libraries(entry):
                warnings.append(
                    f"{pkg} is not installed, so the microphone and speakers won't work yet. "
                    f"Run `sudo apt install {pkg}`, or restart Guaardvark with ./start.sh "
                    f"from a terminal, which installs it with its one password prompt.")

            step("link", f"Adding {entry.name} to Guaardvark")
            link = link_path(entry, root)
            if not is_linked(entry, root):
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(_link_target(entry), target_is_directory=True)
            log.write(f"Linked {link} -> {_link_target(entry)}\n")

            rel = f"extensions/{entry.id}"
            changed = [f"{rel}/extension.json"]
            if (link / "frontend").is_dir():
                changed.append(f"{rel}/frontend/index.jsx")
            if (link / "api").is_dir():
                changed.append(f"{rel}/api/")
            update_state.record_update_applied(root, changed)

        _set(entry.id, state="done", step="restart",
             detail="Installed. Restart Guaardvark to finish.", warnings=warnings, error=None)
    except InstallRefused as e:
        logger.warning("extension install %s refused: %s", entry.id, e.message)
        _set(entry.id, state="failed", error=e.message, error_code=e.code, warnings=warnings)
    except Exception as e:  # noqa: BLE001 - reported to the person, not swallowed
        logger.exception("extension install %s failed", entry.id)
        _set(entry.id, state="failed", error=str(e), error_code="internal", warnings=warnings)


def start_install(ext_id: str, root: Optional[Path] = None, *, check_network: bool = True,
                  run_inline: bool = False) -> dict:
    """Start installing ``ext_id``. Raises KeyError, InstallRefused or
    NetworkAccessBlocked before anything changes."""
    root = root or REPO_ROOT
    entry = CATALOG[ext_id]
    if check_network:
        from backend.utils import network_access as na
        na.require_mode("internet", purpose="plugin-install", host=entry.hosts[0] if entry.hosts else "")
    preflight(entry, root)
    with _lock:
        if (_jobs.get(ext_id) or {}).get("state") == "installing":
            raise InstallRefused("already_running", f"{entry.name} is already being installed.")
        _jobs[ext_id] = {"state": "installing", "step": "starting", "detail": "",
                         "error": None, "error_code": None, "warnings": [],
                         "started_at": time.time(), "updated_at": time.time()}
    if run_inline:
        _job(entry, root)
    else:
        threading.Thread(target=_job, args=(entry, root), name=f"ext-install-{ext_id}",
                         daemon=True).start()
    return status(ext_id, root)
