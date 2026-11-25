"""Check that a state-changing tool call really did what it reported.

After a tool returns, the registry asks :func:`verify` to look at the world:
a written file exists with the expected size, a deleted file is gone, a moved
file arrived, a started process is running, a page answered, a command's exit
code. The checks come from data the tool declares:

- ``outcome_checks(params, result)`` on the tool returns check specs
  (``{"kind": "file_exists", "path": ..., "bytes": ...}``);
- the ``file_effects(params)`` a tool declares for undo are checked as well;
- a tool that changes state and names ``output_path`` or ``file_path`` in its
  result gets a file check without declaring anything.

A check that fails turns a reported success into a failure whose error says
what was looked for, so no loop can pass the success on. Nothing is retried.
A check that cannot be decided (a launched app that has already handed off
and exited) is reported as not confirmed and leaves the result alone.
"""

import logging
import os
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

ENV_VAR = "GUAARDVARK_OUTCOME_CHECKS"
_PATH_KEYS = ("output_path", "file_path")
# A bulk operation names every path it touched; more than this are sampled.
_MAX_CHECKS = 200
# How long a write may predate the call's start and still count as this call's
# (filesystems with coarse timestamps).
_MTIME_SLACK_S = 2.0


def enabled() -> bool:
    return os.environ.get(ENV_VAR, "").strip().lower() not in ("0", "false", "no", "off")


def _resolve(path: Any) -> str:
    """Tools report paths as written, relative to the checkout, or with ~."""
    text = os.path.expanduser(str(path))
    if not os.path.isabs(text):
        from backend.utils.display_paths import _root
        text = os.path.join(str(_root()), text)
    return os.path.abspath(text)


def _show(path: str) -> str:
    try:
        from backend.utils.display_paths import display_path
        return display_path(path)
    except Exception:
        return path


def _check_file_exists(spec: Dict[str, Any], started: Optional[float]) -> Dict[str, Any]:
    path = _resolve(spec["path"])
    shown = _show(path)
    if not os.path.isfile(path):
        return {"ok": False, "detail": f"{shown} does not exist"}
    size = os.path.getsize(path)
    want = spec.get("bytes")
    if isinstance(want, int) and size != want:
        return {"ok": False, "detail": f"{shown} is {size:,} bytes, expected {want:,}"}
    least = spec.get("min_bytes", 1)
    if isinstance(least, int) and size < least:
        return {"ok": False, "detail": f"{shown} is {size:,} bytes, expected at least {least:,}"}
    if spec.get("written_now") and started is not None:
        if os.path.getmtime(path) < started - _MTIME_SLACK_S:
            return {"ok": False, "detail": f"{shown} was not written by this call (last changed before it started)"}
    return {"ok": True, "detail": f"{shown} exists ({size:,} bytes)"}


def _check_file_absent(spec: Dict[str, Any], _started) -> Dict[str, Any]:
    path = _resolve(spec["path"])
    if os.path.lexists(path):
        return {"ok": False, "detail": f"{_show(path)} is still there"}
    return {"ok": True, "detail": f"{_show(path)} is gone"}


def _check_dir_exists(spec: Dict[str, Any], _started) -> Dict[str, Any]:
    path = _resolve(spec["path"])
    if os.path.isdir(path):
        return {"ok": True, "detail": f"folder {_show(path)} exists"}
    return {"ok": False, "detail": f"folder {_show(path)} does not exist"}


def _check_moved(spec: Dict[str, Any], _started) -> Dict[str, Any]:
    source, dest = _resolve(spec["path"]), _resolve(spec["dest"])
    if os.path.lexists(source):
        return {"ok": False, "detail": f"{_show(source)} is still at its old path"}
    if not os.path.lexists(dest):
        return {"ok": False, "detail": f"{_show(dest)} does not exist"}
    return {"ok": True, "detail": f"{_show(source)} is now {_show(dest)}"}


def _check_exit_code(spec: Dict[str, Any], _started) -> Dict[str, Any]:
    code, expect = spec.get("code"), spec.get("expect", 0)
    if code is None:
        return {"ok": None, "detail": "the command reported no exit code"}
    return {"ok": code == expect, "detail": f"exit code {code}"}


def _process_state(pid: int) -> Optional[bool]:
    """True running, False exited, None unknown."""
    try:
        with open(f"/proc/{pid}/stat", "r") as f:
            # The state letter follows the command name's closing parenthesis.
            return f.read().rsplit(")", 1)[1].split()[0] not in ("Z", "X")
    except FileNotFoundError:
        if os.path.isdir("/proc/self"):
            return False
    except (OSError, IndexError):
        pass
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return None


def _check_process_running(spec: Dict[str, Any], _started) -> Dict[str, Any]:
    try:
        pid = int(spec.get("pid"))
    except (TypeError, ValueError):
        return {"ok": None, "detail": "no process id was reported"}
    state = _process_state(pid)
    if state:
        return {"ok": True, "detail": f"process {pid} is running"}
    if state is None:
        return {"ok": None, "detail": f"process {pid} could not be checked"}
    # Many desktop apps hand a request to a window that is already open and
    # exit at once, so a process that is gone is not proof the launch failed.
    return {"ok": None, "detail": f"process {pid} is no longer running; it either handed off "
                                  "to a window that was already open or exited"}


def _check_page_loaded(spec: Dict[str, Any], _started) -> Dict[str, Any]:
    status, url = spec.get("status"), spec.get("url") or "the page"
    if status is None:
        return {"ok": None, "detail": f"{url}: the address was sent to the browser, but the page was not read back"}
    try:
        status = int(status)
    except (TypeError, ValueError):
        return {"ok": None, "detail": f"{url}: the browser reported no status"}
    if status >= 400:
        return {"ok": False, "detail": f"{url} answered HTTP {status}"}
    return {"ok": True, "detail": f"{url} loaded (HTTP {status})"}


_CHECKS = {
    "file_exists": _check_file_exists,
    "file_absent": _check_file_absent,
    "dir_exists": _check_dir_exists,
    "moved": _check_moved,
    "exit_code": _check_exit_code,
    "process_running": _check_process_running,
    "page_loaded": _check_page_loaded,
}


def checks_from_effects(effects) -> List[Dict[str, Any]]:
    """The checks implied by a tool's declared file effects."""
    specs = []
    for effect in effects or ():
        op, path = (effect or {}).get("op"), (effect or {}).get("path")
        if not path:
            continue
        if op == "write":
            specs.append({"kind": "file_exists", "path": path, "written_now": True})
        elif op == "delete":
            specs.append({"kind": "file_absent", "path": path})
        elif op == "move" and effect.get("dest"):
            specs.append({"kind": "moved", "path": path, "dest": effect["dest"]})
    return specs


def _named_file(result) -> Optional[str]:
    for container in (getattr(result, "output", None), getattr(result, "metadata", None)):
        if isinstance(container, dict):
            for key in _PATH_KEYS:
                value = container.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
    return None


def _specs(tool, params: Dict[str, Any], result, effects) -> List[Dict[str, Any]]:
    specs: List[Dict[str, Any]] = []
    declared = getattr(tool, "outcome_checks", None)
    if callable(declared):
        specs.extend(s for s in (declared(params or {}, result) or []) if isinstance(s, dict))
    if not getattr(result, "success", False):
        return specs
    paths = {(s.get("kind"), _resolve(s["path"])) for s in specs if s.get("path")}
    for spec in checks_from_effects(effects):
        if (spec["kind"], _resolve(spec["path"])) not in paths:
            specs.append(spec)
            paths.add((spec["kind"], _resolve(spec["path"])))
    if getattr(tool, "read_only", None) is not True:
        named = _named_file(result)
        if named and ("file_exists", _resolve(named)) not in paths:
            specs.append({"kind": "file_exists", "path": named, "min_bytes": 0})
    return specs


def verify(tool, params: Dict[str, Any], result, effects=None,
           started: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Run the checks for one finished call.

    Returns ``{"ok": True | False | None, "checks": [{"check", "ok",
    "detail"}], "summary": str}``, or None when there is nothing to check.
    ``ok`` is False when any check failed, True when every decided check
    passed, None when none could be decided.
    """
    if not enabled() or tool is None or result is None:
        return None
    try:
        specs = _specs(tool, params, result, effects)
    except Exception:
        logger.debug("outcome checks for %s could not be listed", getattr(tool, "name", tool), exc_info=True)
        return None
    if not specs:
        return None
    total = len(specs)
    checks = []
    for spec in specs[:_MAX_CHECKS]:
        run = _CHECKS.get(str(spec.get("kind")))
        if run is None:
            continue
        try:
            outcome = run(spec, started)
        except Exception as exc:
            outcome = {"ok": None, "detail": f"could not check {spec.get('path') or spec.get('kind')}: {exc}"}
        checks.append({"check": spec["kind"], **outcome})
    if not checks:
        return None
    failed = [c for c in checks if c["ok"] is False]
    passed = [c for c in checks if c["ok"] is True]
    ok = False if failed else (True if passed else None)
    if failed:
        body = "; ".join(c["detail"] for c in failed[:5])
        if len(failed) > 5:
            body += f"; and {len(failed) - 5} more"
        text = f"Check failed: {body}."
    elif len(checks) > 3:
        unsure = len(checks) - len(passed)
        text = f"Checked: {len(passed)} of {len(checks)} results confirmed"
        text += f", {unsure} not confirmed." if unsure else "."
    else:
        text = ("Checked: " if passed else "Not confirmed: ") + "; ".join(c["detail"] for c in checks) + "."
    if total > _MAX_CHECKS:
        text += f" Only the first {_MAX_CHECKS} of {total} were checked."
    return {"ok": ok, "checks": checks[:20], "summary": text, "checked_at": round(time.time(), 3)}


def apply(tool_name: str, result, verification: Optional[Dict[str, Any]]) -> None:
    """Attach the verification to the result. A failed check on a reported
    success makes the result a failure that says so."""
    if not verification:
        return
    if result.metadata is None:
        result.metadata = {}
    result.metadata["verification"] = verification
    if verification["ok"] is False and result.success:
        result.success = False
        result.error = (
            f"{tool_name} reported success, but it could not be confirmed. "
            f"{verification['summary']} Nothing was retried."
        )
