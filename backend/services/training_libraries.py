"""The optional training libraries: Unsloth, TRL and Datasets.

Fine-tuning on the Training page needs them and a stock install does not carry
them. Settings > Training libraries lists them at the versions pinned here,
installs them into this backend's Python environment when a person clicks
Install, and takes them out again on Remove. An install ends by running the
trainer's own `check --json` offline, and reports only the `pip check`
complaints it introduced.

Nothing else starts either run. The routes refuse a request without a one-use
plan token that only the modal's status read hands out (issue_plan_token), and
no task, schedule or startup step calls start_install or start_remove
(backend/tests/test_training_libraries.py checks the second part).
"""
from __future__ import annotations

import importlib.metadata as metadata
import json
import logging
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from backend.utils import network_access as na

logger = logging.getLogger(__name__)

# Versions, requirements and wheel sizes read from PyPI on 2026-12-31 (CPython
# 3.12, Linux x86_64) against the stack backend/requirements.txt installs.
# download_mb counts the library and the new packages it brings (download_includes).
# requires: what the pinned release declares of packages Guaardvark installs.
# scripts/check_training_libraries.py resolves the set against a fresh install.
LIBRARIES = (
    {
        "id": "unsloth",
        "name": "Unsloth",
        "version": "2026.12.19",
        "pinned_because": ("Accepts transformers up to 5.27.1, which a new install gets; "
                           "releases before 2026.12.17 stop at 5.18.0."),
        "role": "Loads the base model in 4-bit and trains the LoRA adapter on the GPU, for text and vision jobs.",
        "download_mb": 101,
        "download_includes": "unsloth_zoo, bitsandbytes (50 MB) and four small packages",
        "companions": {"unsloth-zoo": "2026.12.16"},
        "requires": (),
    },
    {
        "id": "trl",
        "name": "TRL",
        "version": "1.20.0",
        "pinned_because": "The newest release Unsloth 2026.12.19 accepts (trl<=1.20.0).",
        "role": "The supervised fine-tuning loop (SFTTrainer) the trainer runs.",
        "download_mb": 1.4,
        "download_includes": "accelerate",
        "companions": {},
        "requires": ("accelerate>=1.12.0", "transformers>=4.56.2,!=5.25.0", "torch>=2.6.0",
                     "huggingface_hub>=0.34.0", "numpy>=1.26.0", "pandas>=2.1.1", "pyyaml>=6.0.1",
                     "psutil>=5.9.4"),
    },
    {
        "id": "datasets",
        "name": "Datasets",
        "version": "5.2.0",
        "pinned_because": "The newest release Unsloth 2026.12.19 accepts; 5.1.0 is the first to take huggingface_hub 2.",
        "role": "Reads a job's JSONL rows into training batches.",
        "download_mb": 51,
        "download_includes": "pyarrow (50 MB) and xxhash",
        "companions": {},
        "requires": ("huggingface_hub>=1.31.0,<3.0", "fsspec>=2023.1.0,<=2026.9.0", "tqdm>=4.66.3",
                     "pyarrow>=24.0.0", "dill>=0.3.0,<0.4.2", "multiprocess<0.70.20"),
    },
)

# unsloth 2026.12.19's and unsloth_zoo 2026.12.16's Linux requirements as
# published, less the pins above and LEFT_OUT. pip has no way to skip one
# declared dependency, so these install first and the Unsloth packages follow
# with --no-deps.
UNSLOTH_REQUIREMENTS = (
    "torch>=2.4.0,<2.17.0",
    "torchvision",
    "triton>=3.0.0; sys_platform == 'linux'",
    "transformers>=4.52.4,<=5.27.1,!=4.53.0,!=4.54.0,!=4.55.0,!=4.55.1,!=4.57.0,!=4.57.4,!=4.57.5,!=5.0.0,!=5.1.0",
    "peft>=0.18.0,!=0.11.0",
    "accelerate>=0.34.1",
    "bitsandbytes>=0.45.5,!=0.46.0,!=0.48.0",
    "huggingface_hub>=0.34.0",
    "diffusers",
    "sentencepiece>=0.2.0",
    "protobuf",
    "numpy",
    "tqdm",
    "psutil",
    "wheel>=0.42.0",
    "packaging>=24.1",
    "typer>=0.19.0,<0.29",
    "rich",
    "pydantic",
    "pyyaml",
    "json5>=0.9.25",
    "nest-asyncio",
    "structlog>=24.1.0",
    "click>=8.0",
    "certifi>=2026.10.19",
    "cut_cross_entropy",
    "einops",
    "regex",
    "pillow",
    "filelock",
    "requests>=2.32.4",
    "typing_extensions",
)

# Declared by Unsloth, deliberately not installed.
LEFT_OUT = {
    "xformers": ("scripts/install_pytorch.sh removes it from this environment on every run "
                 "because it breaks diffusers imports here; Unsloth uses PyTorch attention without it."),
    "torchao": ("Unsloth needs it only for QAT and float8 export, which this trainer does not use. "
                "Once installed, peft imports it for every LoRA layer anywhere in Guaardvark, "
                "image LoRAs included."),
}

# The only installed packages an install may move, and only when the version
# here is outside the range; every other one is held at its version, so pip
# either adds packages or refuses. Remove puts these back.
# backend/requirements*.txt must accept the version an install moves one to:
# start-up runs `pip install -r` on them, which reinstalls anything outside.
# transformers is here because Guaardvark takes any 5.x from 5.2 and Unsloth
# caps it: a release newer than the cap would otherwise block every install.
MAY_CHANGE = {
    "accelerate": (">=1.12.0", "trl 1.20.0 needs 1.12.0 or newer"),
    "certifi": (">=2026.10.19", "Unsloth 2026.12.19 needs 2026.10.19 or newer"),
    "fsspec": ("<=2026.9.0", "datasets 5.2.0 needs 2026.9.0 or older"),
    "transformers": (">=5.2.0,<=5.27.1,!=5.25.0",
                     "Unsloth 2026.12.19 takes 5.27.1 at the newest, and trl 1.20.0 not 5.25.0"),
    "typer": (">=0.19.0,<0.29", "Unsloth 2026.12.19 needs a version below 0.29"),
}

NEEDS_CLICK = ("Training libraries install and uninstall only from the buttons in "
               "Settings > Training libraries. Open it there and click the button.")

_PIP_FLAGS = ("--disable-pip-version-check", "--no-input", "--progress-bar", "off")
_BACKEND_CONSTRAINTS = Path(__file__).resolve().parents[1] / "constraints.txt"
_RECORD_NAME = "guaardvark-training-libraries.json"
_TOKEN_TTL_SECONDS = 15 * 60
_MAX_TOKENS = 32
# pip prints a line per package it resolves, fetches or installs; this much
# silence means it is stuck (a dead connection), not slow.
_SILENCE_LIMIT_SECONDS = 10 * 60
_FETCH_LINE = re.compile(r"^\s*(?:Downloading|Using cached)\s+\S+\s+\(([\d.]+)\s*(kB|MB|GB)\)")
_UNIT_MB = {"kB": 1 / 1000, "MB": 1.0, "GB": 1000.0}


class Refused(Exception):
    """A request the routes answer with an error, never with a run."""

    def __init__(self, message: str, status: int = 400, code: str = "REFUSED"):
        super().__init__(message)
        self.status = status
        self.code = code


_lock = threading.Lock()
_tokens: dict[str, float] = {}
_run: dict[str, Any] = {}
_fit: dict[str, Any] | None = None


def _idle_run() -> dict[str, Any]:
    return {"state": "idle", "action": None, "phase": "", "progress": 0, "error": None,
            "started_at": None, "finished_at": None, "log": deque(maxlen=200),
            "expected_mb": 0.0, "fetched_mb": 0.0, "restart_needed": False,
            "check": None, "pip_check_new": []}


_run.update(_idle_run())


# ---- what is installed ---------------------------------------------------------

def _dist_names() -> list[str]:
    names = []
    for lib in LIBRARIES:
        names.append(lib["id"])
        names.extend(lib["companions"])
    return names


def installed_versions() -> dict[str, str]:
    """Canonical distribution name -> version for this Python environment."""
    found: dict[str, str] = {}
    for dist in metadata.distributions():
        try:
            name = dist.metadata["Name"]
        except Exception:
            name = None
        if name:
            found.setdefault(canonicalize_name(name), dist.version)
    return found


def _requires(dist_name: str) -> list[str]:
    try:
        return metadata.requires(dist_name) or []
    except metadata.PackageNotFoundError:
        return []


def unmet_requirements(versions: dict[str, str]) -> list[str]:
    """What the installed training libraries declare and this environment
    lacks, LEFT_OUT excepted, in words: "trl 1.13.0 needs accelerate>=1.4.0
    (1.2.1 installed)". Empty when every one is met."""
    problems = []
    for dist_name in _dist_names():
        have_dist = versions.get(dist_name)
        if have_dist is None:
            continue
        for raw in _requires(dist_name):
            try:
                req = Requirement(raw)
            except InvalidRequirement:
                continue
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue
            name = canonicalize_name(req.name)
            if name in LEFT_OUT:
                continue
            have = versions.get(name)
            if have is None:
                problems.append(f"{dist_name} {have_dist} needs {req.name}, which is not installed")
            elif req.specifier and not req.specifier.contains(have, prereleases=True):
                problems.append(f"{dist_name} {have_dist} needs {req.name}{req.specifier} ({have} installed)")
    return problems


def will_not_fit(versions: dict[str, str]) -> list[str]:
    """Installed packages an install must hold that the pinned set refuses, in
    words: "torch 2.18.0 (Unsloth 2026.12.19 needs <2.17.0,>=2.4.0)". Empty when
    the set can go in. Reads only the pins above, so it answers without a
    network; pip still resolves what the new packages need of each other."""
    declared = [(f"{lib['name']} {lib['version']}", raw)
                for lib in LIBRARIES
                for raw in (UNSLOTH_REQUIREMENTS if lib["id"] == "unsloth" else lib["requires"])]
    free = set(_dist_names()) | set(MAY_CHANGE)
    problems = []
    for library, raw in declared:
        req = Requirement(raw)
        name = canonicalize_name(req.name)
        have = versions.get(name)
        if have is None or name in free or (req.marker is not None and not req.marker.evaluate()):
            continue
        if not req.specifier.contains(have, prereleases=True):
            problems.append(f"{req.name} {have} ({library} needs {req.specifier})")
    return problems


def unavailable_reason() -> str | None:
    """Why a training job cannot run for want of the libraries, or None: one
    is missing, or one declares a requirement this environment does not meet
    (unmet_requirements), which a run would otherwise hit only once started,
    on the GPU."""
    with _lock:
        busy = _run["state"] == "running"
    if busy:
        return ("The training libraries are being installed or removed. Create the job once "
                "Settings > Training libraries shows them installed.")
    missing = []
    for lib in LIBRARIES:
        try:
            metadata.version(lib["id"])
        except metadata.PackageNotFoundError:
            missing.append(lib["id"])
    if missing:
        one = len(missing) == 1
        names = missing[0] if one else ", ".join(missing[:-1]) + " and " + missing[-1]
        return (f"Training needs {names}, which {'is' if one else 'are'} not installed. "
                f"Install {'it' if one else 'them'} in Settings > Training libraries.")
    unmet = unmet_requirements(installed_versions())
    if not unmet:
        return None
    return ("The training libraries are installed, but incomplete: " + "; ".join(unmet) + ". "
            "Open Settings > Training libraries and click Repair.")


# ---- the hardware verdict ----------------------------------------------------------

def hardware_fit() -> dict[str, Any]:
    """hardware_policy.training_fit for this machine, read once per process."""
    global _fit
    if _fit is not None:
        return _fit
    from backend.services import hardware_policy
    try:
        hw = hardware_policy._load_hardware() or {}
    except Exception as e:
        logger.warning("Training libraries: could not read this machine's hardware: %s", e)
        return {"practical": False, "reason": f"This machine's hardware could not be read ({e}).",
                "gpu": None, "vram_mb": None, "ram_gb": None}
    gpu = hw.get("gpu", {}) or {}
    ram_gb = (hw.get("ram", {}) or {}).get("total_gb", 0)
    fit = hardware_policy.training_fit(ram_gb, gpu, hw.get("arch", ""))
    _fit = {**fit, "gpu": gpu.get("model"), "vram_mb": gpu.get("vram_mb"), "ram_gb": ram_gb}
    return _fit


# ---- the plan token ----------------------------------------------------------------

def issue_plan_token() -> str:
    """A one-use token for the next Install or Remove click, valid 15 minutes."""
    now = time.monotonic()
    token = secrets.token_urlsafe(24)
    with _lock:
        for old, expires in list(_tokens.items()):
            if expires < now:
                del _tokens[old]
        while len(_tokens) >= _MAX_TOKENS:
            del _tokens[min(_tokens, key=_tokens.get)]
        _tokens[token] = now + _TOKEN_TTL_SECONDS
    return token


def _take_token(token: Any) -> bool:
    if not isinstance(token, str) or not token:
        return False
    with _lock:
        expires = _tokens.pop(token, None)
    return expires is not None and expires >= time.monotonic()


def take_plan_token(token: Any) -> bool:
    """Use up a plan token; True when it was issued and has not expired. The
    base-model Download and Remove (training_base_models) spend these too."""
    return _take_token(token)


# ---- the record of what an install changed ---------------------------------------

def _record_path() -> Path:
    return Path(sys.prefix) / _RECORD_NAME


def _read_record() -> dict[str, Any]:
    try:
        return json.loads(_record_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_record(before: dict[str, str], after: dict[str, str], anyway: bool) -> None:
    """Fold one install's changes into the record Remove works from: packages
    it added, and the earlier version of each package it moved."""
    record = _read_record()
    added = dict(record.get("added", {}))
    changed = dict(record.get("changed", {}))
    for name, version in after.items():
        if name not in before:
            added[name] = version
        elif before[name] != version:
            if name in added:
                added[name] = version
            elif name in changed:
                changed[name] = {"from": changed[name]["from"], "to": version}
            else:
                changed[name] = {"from": before[name], "to": version}
    if not added and not changed and not record:
        return
    record.update({"added": added, "changed": changed, "installed_anyway": bool(anyway),
                   "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    _record_path().write_text(json.dumps(record, indent=2, sort_keys=True), encoding="utf-8")


def removal_plan(versions: dict[str, str] | None = None) -> dict[str, Any]:
    """What Remove would do now: the packages it uninstalls and the earlier
    versions it puts back (only where nothing has moved them since)."""
    versions = installed_versions() if versions is None else versions
    record = _read_record()
    names = set(_dist_names()) | set(record.get("added", {}))
    remove = sorted(n for n in names if n in versions)
    restore = {name: change["from"] for name, change in sorted(record.get("changed", {}).items())
               if versions.get(name) == change.get("to") and name not in names}
    return {"remove": remove, "restore": restore}


# ---- status ------------------------------------------------------------------------

def _would_move(name: str, installed: str) -> bool:
    try:
        return not SpecifierSet(MAY_CHANGE[name][0]).contains(installed, prereleases=True)
    except Exception:
        return False


def _run_snapshot() -> dict[str, Any]:
    with _lock:
        run = {k: v for k, v in _run.items() if k not in ("log", "expected_mb", "fetched_mb")}
        run["log"] = list(_run["log"])[-40:]
    return run


def status(*, with_plan_token: bool = False) -> dict[str, Any]:
    versions = installed_versions()
    libraries = []
    for lib in LIBRARIES:
        have = versions.get(lib["id"])
        if have is None:
            state = "missing"
        elif have == lib["version"]:
            state = "installed"
        else:
            state = "other_version"
        libraries.append({
            "id": lib["id"], "name": lib["name"], "role": lib["role"],
            "version": lib["version"], "pinned_because": lib["pinned_because"],
            "installed_version": have, "state": state,
            "download_mb": lib["download_mb"], "download_includes": lib["download_includes"],
        })
    missing = [lib for lib in libraries if lib["state"] == "missing"]
    changes = [{"name": name, "installed": versions[name], "needs": spec, "why": why}
               for name, (spec, why) in MAY_CHANGE.items()
               if name in versions and _would_move(name, versions[name])]
    unmet = unmet_requirements(versions)
    result = {
        "libraries": libraries,
        # A job may start (unavailable_reason): all installed, every requirement met.
        "ready": not missing and not unmet,
        "download_mb": round(sum(lib["download_mb"] for lib in missing), 1),
        "unmet": unmet,
        "changes": changes,
        # Why Install would be refused here (start_install); empty when it fits.
        "will_not_fit": will_not_fit(versions),
        "left_out": [{"name": name, "why": why} for name, why in LEFT_OUT.items()],
        "hardware": hardware_fit(),
        "removal": removal_plan(versions),
        "run": _run_snapshot(),
    }
    if with_plan_token:
        result["plan_token"] = issue_plan_token()
    return result


# ---- starting a run ----------------------------------------------------------------

def _claim(action: str, expected_mb: float) -> None:
    with _lock:
        if _run["state"] == "running":
            raise Refused(f"A training libraries {_run['action']} is already running.", 409, "BUSY")
        restart_needed = _run["restart_needed"]
        _run.update(_idle_run())
        _run.update({"state": "running", "action": action, "phase": "Starting", "progress": 1,
                     "started_at": time.time(), "expected_mb": max(1.0, expected_mb),
                     "restart_needed": restart_needed})


def start_install(token: Any, *, anyway: bool = False) -> dict[str, Any]:
    """Install the pinned libraries in a background thread.

    token: the plan token the modal's status read returned. anyway: the person
    chose Install anyway on a machine the hardware policy calls not practical."""
    # Before the token is spent, so the same click works once Network Access is on.
    na.require_mode(na.INTERNET, "package-install")
    if not _take_token(token):
        raise Refused(NEEDS_CLICK, 403, "NEEDS_CLICK")
    fit = hardware_fit()
    if not fit.get("practical") and not anyway:
        raise Refused(f"Training is not practical on this machine: {fit.get('reason')} "
                      f"Nothing was installed. Choose Install anyway to install regardless.",
                      409, "NOT_PRACTICAL")
    versions = installed_versions()
    blockers = will_not_fit(versions)
    if blockers:
        raise Refused(f"The training libraries this version of Guaardvark installs do not work with "
                      f"{'; '.join(blockers)}. Nothing was downloaded. If Settings > Updates offers a newer "
                      f"Guaardvark, install it and try again.", 409, "WILL_NOT_FIT")
    expected = sum(lib["download_mb"] for lib in LIBRARIES if lib["id"] not in versions)
    _claim("install", expected)
    _spawn(_install, bool(anyway), name="training-libraries-install")
    return status()


def start_remove(token: Any) -> dict[str, Any]:
    """Uninstall the libraries and what their install added, in a background thread."""
    if not _take_token(token):
        raise Refused(NEEDS_CLICK, 403, "NEEDS_CLICK")
    if not removal_plan()["remove"]:
        raise Refused("The training libraries are not installed; there is nothing to remove.",
                      409, "NOTHING_TO_REMOVE")
    _claim("remove", 1.0)
    _spawn(_remove, name="training-libraries-remove")
    return status()


# ---- the runs ----------------------------------------------------------------------

def _spawn(target, *args, name: str) -> None:
    threading.Thread(target=target, args=args, daemon=True, name=name).start()


class _Failed(Exception):
    pass


def _log(line: str) -> None:
    with _lock:
        _run["log"].append(line)


def _phase(phase: str, progress: int) -> None:
    with _lock:
        _run["phase"] = phase
        _run["progress"] = max(_run["progress"], progress)
    _log(f"-- {phase}")


def _finish(state: str, error: str | None = None) -> None:
    with _lock:
        _run.update({"state": state, "error": error, "finished_at": time.time(),
                     "progress": 100 if state == "completed" else _run["progress"]})
        if state == "completed":
            _run["phase"] = "Done"
            _run["restart_needed"] = True


def _on_pip_line(line: str, *, fetching: bool) -> None:
    _log(line)
    if not fetching:
        return
    match = _FETCH_LINE.match(line)
    with _lock:
        if match:
            _run["fetched_mb"] += float(match.group(1)) * _UNIT_MB[match.group(2)]
            share = min(1.0, _run["fetched_mb"] / _run["expected_mb"])
            _run["progress"] = max(_run["progress"], 5 + int(80 * share))
        elif line.startswith("Installing collected packages"):
            _run["phase"] = "Installing collected packages"
            _run["progress"] = max(_run["progress"], 85)


def _pip(args: list[str], *, fetching: bool = False) -> int:
    """Run pip in this environment, streaming its output into the run's log."""
    env = dict(os.environ)
    # The constraints each call needs are passed on its own command line.
    env.pop("PIP_CONSTRAINT", None)
    env["PYTHONUNBUFFERED"] = "1"
    _log("$ pip " + " ".join(args))
    proc = subprocess.Popen([sys.executable, "-m", "pip", *args], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1, env=env)
    last_output = [time.monotonic()]
    stopped = threading.Event()

    def watchdog():
        while not stopped.wait(5):
            if time.monotonic() - last_output[0] > _SILENCE_LIMIT_SECONDS:
                _log(f"pip printed nothing for {_SILENCE_LIMIT_SECONDS // 60} minutes; stopping it.")
                proc.kill()
                return

    threading.Thread(target=watchdog, daemon=True, name="training-libraries-pip-watchdog").start()
    try:
        for line in proc.stdout:
            last_output[0] = time.monotonic()
            _on_pip_line(line.rstrip(), fetching=fetching)
        return proc.wait()
    finally:
        stopped.set()


_PIP_CHECK_CLEAN = "No broken requirements found."
_CHECK_TIMEOUT_SECONDS = 600


def _pip_check() -> set[str]:
    """What `pip check` complains about in this environment, one line each."""
    env = dict(os.environ)
    env.pop("PIP_CONSTRAINT", None)
    try:
        proc = subprocess.run([sys.executable, "-m", "pip", "check", "--disable-pip-version-check"],
                              capture_output=True, text=True, timeout=_CHECK_TIMEOUT_SECONDS, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {f"pip check could not run: {e}"}
    lines = {line.strip() for line in (proc.stdout + proc.stderr).splitlines() if line.strip()}
    lines.discard(_PIP_CHECK_CLEAN)
    return lines


def new_pip_complaints(before: set[str], after: set[str]) -> list[str]:
    """pip check lines an install introduced, less those about LEFT_OUT
    packages (declared by Unsloth, deliberately not installed)."""
    return sorted(line for line in after - before
                  if not any(name in line.lower() for name in LEFT_OUT))


def _trainer_check() -> dict[str, Any]:
    """`finetune_model.py check --json`, run as the trainer runs (no Hub
    token, offline) from a scratch folder, so Unsloth's compile cache is not
    left in the checkout. Returns its report, or {"ok": False, "problems"}."""
    from backend.services import training_runner

    with tempfile.TemporaryDirectory(prefix="guaardvark-trainer-check-") as scratch:
        try:
            proc = subprocess.run([sys.executable, str(training_runner.SCRIPT), "check", "--json"],
                                  capture_output=True, text=True, timeout=_CHECK_TIMEOUT_SECONDS,
                                  env=training_runner.trainer_env(), cwd=scratch)
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"ok": False, "problems": [f"the trainer check could not run: {e}"]}
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                break
    tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or ["no output"]
    return {"ok": False, "problems": [f"the trainer check printed no report (exit {proc.returncode}): {tail[0]}"]}


def _hold_lines(versions: dict[str, str]) -> list[str]:
    """pip constraints for the install: name==version for every installed
    package it may not move, and the range of each one it may."""
    free = set(_dist_names()) | set(MAY_CHANGE)
    lines = []
    for name, version in sorted(versions.items()):
        if name in free:
            continue
        try:
            Version(version)
        except InvalidVersion:
            continue
        lines.append(f"{name}=={version}")
    # A package that may move stays inside its range, which never reaches below
    # what Guaardvark itself needs.
    lines.extend(f"{name}{spec}" for name, (spec, _why) in sorted(MAY_CHANGE.items()))
    return lines


def install_commands(hold_file: str) -> list[list[str]]:
    """The two pip calls an install makes, in order."""
    constraints = []
    if _BACKEND_CONSTRAINTS.is_file():
        constraints += ["-c", str(_BACKEND_CONSTRAINTS)]
    constraints += ["-c", hold_file]
    first = ["install", *_PIP_FLAGS, *constraints]
    for lib in LIBRARIES:
        if lib["id"] != "unsloth":
            first.append(f"{lib['id']}=={lib['version']}")
    first.extend(UNSLOTH_REQUIREMENTS)
    unsloth = next(lib for lib in LIBRARIES if lib["id"] == "unsloth")
    second = ["install", *_PIP_FLAGS, "--no-deps", f"unsloth=={unsloth['version']}",
              *(f"{name}=={version}" for name, version in unsloth["companions"].items())]
    return [first, second]


def _install(anyway: bool) -> None:
    before = installed_versions()
    hold_path = None
    try:
        _phase("Reading what pip check already reports", 2)
        complaints_before = _pip_check()
        with tempfile.NamedTemporaryFile("w", prefix="guaardvark-training-hold-", suffix=".txt",
                                         delete=False, encoding="utf-8") as hold:
            hold.write("# Installed packages a training libraries install may not move.\n")
            hold.write("\n".join(_hold_lines(before)) + "\n")
            hold_path = hold.name
        first, second = install_commands(hold_path)

        _phase("Installing TRL, Datasets and Unsloth's dependencies", 5)
        code = _pip(first, fetching=True)
        if code != 0:
            raise _Failed(f"pip could not install TRL, Datasets and Unsloth's dependencies (exit {code}). "
                          f"The log shows why; packages already installed were held where they were.")
        _phase("Installing Unsloth", 90)
        code = _pip(second, fetching=True)
        if code != 0:
            raise _Failed(f"pip could not install Unsloth (exit {code}). The log shows why.")

        _phase("Checking what is installed", 97)
        after = installed_versions()
        missing = [lib["id"] for lib in LIBRARIES if lib["id"] not in after]
        if missing:
            raise _Failed(f"pip finished, but {', '.join(missing)} is still not installed.")
        unmet = unmet_requirements(after)
        if unmet:
            raise _Failed("Installed, but some requirements are not met: " + "; ".join(unmet))

        _phase("Checking the trainer loads them (offline)", 98)
        report = _trainer_check()
        new_complaints = new_pip_complaints(complaints_before, _pip_check())
        with _lock:
            _run["check"] = report
            _run["pip_check_new"] = new_complaints
        for line in new_complaints:
            _log(f"pip check (new since the install): {line}")
        if not report.get("ok"):
            raise _Failed("Installed, but the trainer cannot load them: "
                          + "; ".join(report.get("problems") or ["no report"]))
        _finish("completed")
    except _Failed as e:
        _log(str(e))
        _finish("failed", str(e))
    except Exception as e:
        logger.exception("Training libraries install failed")
        _finish("failed", f"{type(e).__name__}: {e}")
    finally:
        if hold_path:
            try:
                os.unlink(hold_path)
            except OSError:
                pass
        try:
            _write_record(before, installed_versions(), anyway)
        except Exception as e:
            logger.warning("Training libraries: could not write the install record: %s", e)


def _remove() -> None:
    try:
        plan = removal_plan()
        _phase("Uninstalling " + ", ".join(plan["remove"]), 10)
        code = _pip(["uninstall", "-y", *plan["remove"]])
        if code != 0:
            raise _Failed(f"pip could not uninstall them (exit {code}). The log shows why.")
        if plan["restore"]:
            _phase("Putting back " + ", ".join(f"{n} {v}" for n, v in plan["restore"].items()), 60)
            code = _pip(["install", *_PIP_FLAGS, "--no-deps",
                         *(f"{name}=={version}" for name, version in plan["restore"].items())],
                        fetching=True)
            if code != 0:
                raise _Failed(f"The libraries are removed, but pip could not put back "
                              f"{', '.join(plan['restore'])} (exit {code}). The log shows why.")
        try:
            _record_path().unlink()
        except FileNotFoundError:
            pass
        _finish("completed")
    except _Failed as e:
        _log(str(e))
        _finish("failed", str(e))
    except Exception as e:
        logger.exception("Training libraries remove failed")
        _finish("failed", f"{type(e).__name__}: {e}")
