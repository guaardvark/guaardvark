"""Undo for the file changes an agent tool makes.

Before a tool writes over, moves or deletes a file, what is needed to put it
back is kept in a holding folder under the data folder (``agent_undo``). A
tool says which files a call may touch with ``file_effects(params)``, a list
of ``{"op": "write" | "delete" | "move", "path": ..., "dest": ...}``; the
registry calls :func:`begin` before the tool runs and :func:`finish` after,
and only the changes that really happened are recorded.

Bounds: the last ``MAX_ACTIONS`` actions, ``MAX_ACTION_BYTES`` kept for one
action and ``MAX_TOTAL_BYTES`` for the folder; the oldest go first. An action
too large to keep still runs and is recorded as not undoable, with the reason.

Undo restores the bytes, mode and modification time. A file that changed
after the action is reported as a conflict and left alone unless the caller
passes ``force``.
"""

import hashlib
import json
import logging
import os
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

ENV_VAR = "GUAARDVARK_AGENT_UNDO"
MAX_ACTIONS = 50
MAX_ACTION_BYTES = 256 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024 * 1024
# Above this a file is recognised by size and modification time, not content.
_HASH_MAX_BYTES = 64 * 1024 * 1024

_lock = threading.RLock()


def enabled() -> bool:
    return os.environ.get(ENV_VAR, "").strip().lower() not in ("0", "false", "no", "off")


def holding_dir() -> str:
    import backend.config as cfg
    return os.path.join(cfg.STORAGE_DIR, "agent_undo")


def _index_path() -> str:
    return os.path.join(holding_dir(), "index.json")


@contextmanager
def _index_lock():
    """One writer at a time, across threads and processes (the web process
    and a worker can both run tools)."""
    os.makedirs(holding_dir(), exist_ok=True)
    with _lock:
        handle = open(os.path.join(holding_dir(), ".lock"), "a+")
        try:
            try:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX)
            except ImportError:
                pass
            yield
        finally:
            handle.close()


def _read_index() -> List[Dict[str, Any]]:
    try:
        with open(_index_path(), "r", encoding="utf-8") as f:
            actions = json.load(f).get("actions")
        return actions if isinstance(actions, list) else []
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        logger.warning("agent undo index unreadable; starting a new one", exc_info=True)
        return []


def _write_index(actions: List[Dict[str, Any]]) -> None:
    tmp = _index_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"actions": actions}, f, indent=1)
    os.replace(tmp, _index_path())


def _norm(path: Any) -> str:
    return os.path.abspath(os.path.expanduser(str(path)))


def _signature(path: str) -> Optional[str]:
    """What is at ``path`` now: None, "dir", or a value that changes when the
    file's content does."""
    try:
        if os.path.isdir(path):
            return "dir"
        st = os.stat(path)
    except OSError:
        return None
    if st.st_size > _HASH_MAX_BYTES:
        return f"size:{st.st_size}:mtime:{st.st_mtime_ns}"
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return None
    return "sha256:" + digest.hexdigest()


def _tree_bytes(path: str) -> int:
    if not os.path.isdir(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def _remove(path: str) -> None:
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


class Pending:
    """What :func:`begin` kept for one tool call, waiting for :func:`finish`."""

    def __init__(self, tool_name: str, run_id: Optional[str], session_id: Optional[str]):
        self.id = uuid.uuid4().hex[:16]
        self.tool = tool_name
        self.run_id = run_id
        self.session_id = session_id
        self.dir = os.path.join(holding_dir(), self.id)
        self.entries: List[Dict[str, Any]] = []
        self.bytes = 0
        self.not_kept: Optional[str] = None

    def _blob(self) -> str:
        os.makedirs(self.dir, exist_ok=True)
        return os.path.join(self.dir, str(len(os.listdir(self.dir))))

    def _keep(self, path: str, may_link: bool = False) -> Optional[str]:
        """Copy ``path`` into the holding folder; returns the blob's name, or
        None once the action is over its size cap."""
        if self.not_kept:
            return None
        size = _tree_bytes(path)
        if self.bytes + size > MAX_ACTION_BYTES:
            self.not_kept = (
                f"the files are larger than the {MAX_ACTION_BYTES // (1024 * 1024)} MB "
                "kept for one action"
            )
            shutil.rmtree(self.dir, ignore_errors=True)
            return None
        blob = self._blob()
        if os.path.isdir(path):
            shutil.copytree(path, blob, symlinks=True)
        else:
            linked = False
            if may_link:
                # A file about to be unlinked keeps its bytes under a second
                # name at no cost; one about to be written in place must be copied.
                try:
                    os.link(path, blob)
                    linked = True
                except OSError:
                    pass
            if not linked:
                shutil.copy2(path, blob)
        self.bytes += size
        return os.path.basename(blob)


def begin(tool_name: str, effects: Iterable[Dict[str, Any]], run_id: Optional[str] = None,
          session_id: Optional[str] = None) -> Optional[Pending]:
    """Keep what the listed effects would destroy. Returns None when there is
    nothing to watch."""
    if not enabled():
        return None
    pending = Pending(tool_name, run_id, session_id)
    hold = _norm(holding_dir())
    seen = set()
    for effect in effects or ():
        op = str((effect or {}).get("op") or "")
        raw = (effect or {}).get("path")
        if op not in ("write", "delete", "move") or not raw:
            continue
        path = _norm(raw)
        if (op, path) in seen or path == hold or path.startswith(hold + os.sep):
            continue
        seen.add((op, path))
        entry: Dict[str, Any] = {"op": op, "path": path, "before": _signature(path)}
        if op == "write":
            if entry["before"] == "dir":
                continue
            if entry["before"] is not None:
                entry["blob"] = pending._keep(path)
        elif op == "delete":
            if entry["before"] is None:
                continue
            entry["blob"] = pending._keep(path, may_link=True)
        else:
            if entry["before"] is None or not effect.get("dest"):
                continue
            entry["dest"] = _norm(effect["dest"])
            entry["dest_before"] = _signature(entry["dest"])
            if entry["dest_before"] not in (None, "dir"):
                entry["dest_blob"] = pending._keep(entry["dest"])
        pending.entries.append(entry)
    if not pending.entries:
        shutil.rmtree(pending.dir, ignore_errors=True)
        return None
    return pending


def finish(pending: Optional[Pending]) -> Optional[Dict[str, Any]]:
    """Record the effects that happened; returns the summary a tool result
    carries (``id``, ``files``, ``undoable``, ``reason``) or None when the
    call changed none of the files it named."""
    if pending is None:
        return None
    happened: List[Dict[str, Any]] = []
    for entry in pending.entries:
        op, path = entry["op"], entry["path"]
        now = _signature(path)
        if op == "write":
            if now is None or now == entry["before"]:
                continue
            happened.append({"op": op, "path": path, "existed": entry["before"] is not None,
                             "blob": entry.get("blob"), "after": now})
        elif op == "delete":
            if now is not None:
                continue
            happened.append({"op": op, "path": path, "blob": entry.get("blob"),
                             "is_dir": entry["before"] == "dir"})
        else:
            dest = entry["dest"]
            dest_now = _signature(dest)
            if now is not None or dest_now is None:
                continue
            happened.append({"op": op, "path": path, "dest": dest, "after": dest_now,
                             "dest_blob": entry.get("dest_blob")})
    if not happened:
        shutil.rmtree(pending.dir, ignore_errors=True)
        return None
    needs_blob = any(
        (e["op"] == "write" and e["existed"] and not e.get("blob"))
        or (e["op"] == "delete" and not e.get("blob"))
        for e in happened
    )
    reason = pending.not_kept or ("no copy could be kept" if needs_blob else None)
    action = {
        "id": pending.id,
        "tool": pending.tool,
        "run_id": pending.run_id,
        "session_id": pending.session_id,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "status": "kept" if not reason else "not_kept",
        "reason": reason,
        "bytes": pending.bytes if not reason else 0,
        "entries": happened,
    }
    with _index_lock():
        actions = _read_index()
        actions.append(action)
        _write_index(_prune(actions))
    return summary(action)


def _prune(actions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep the newest actions inside the count and size bounds."""
    def drop(action):
        shutil.rmtree(os.path.join(holding_dir(), str(action.get("id"))), ignore_errors=True)

    while len(actions) > MAX_ACTIONS:
        drop(actions.pop(0))
    while len(actions) > 1 and sum(int(a.get("bytes") or 0) for a in actions) > MAX_TOTAL_BYTES:
        drop(actions.pop(0))
    return actions


def summary(action: Dict[str, Any]) -> Dict[str, Any]:
    files = []
    for entry in action.get("entries") or []:
        files.append(entry["path"])
    return {
        "id": action.get("id"),
        "tool": action.get("tool"),
        "created_at": action.get("created_at"),
        "status": action.get("status"),
        "files": files,
        "changes": [
            {"op": e["op"], "path": e["path"], **({"dest": e["dest"]} if e.get("dest") else {})}
            for e in action.get("entries") or []
        ],
        "undoable": action.get("status") == "kept",
        "reason": action.get("reason"),
        "run_id": action.get("run_id"),
        "session_id": action.get("session_id"),
    }


def list_actions(limit: int = MAX_ACTIONS, run_id: Optional[str] = None,
                 session_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Newest first."""
    actions = _read_index()
    if run_id:
        actions = [a for a in actions if a.get("run_id") == run_id]
    if session_id:
        actions = [a for a in actions if a.get("session_id") == session_id]
    return [summary(a) for a in reversed(actions)][: max(1, int(limit))]


def get(action_id: str) -> Optional[Dict[str, Any]]:
    for action in _read_index():
        if action.get("id") == action_id:
            return summary(action)
    return None


def _conflict(entry: Dict[str, Any]) -> Optional[str]:
    """Why undoing ``entry`` would lose something newer, or None."""
    op, path = entry["op"], entry["path"]
    if op == "write":
        now = _signature(path)
        if now == entry.get("after"):
            return None
        return "it was deleted after the change" if now is None else "it changed again after the change"
    if op == "delete":
        return "something else is at that path now" if _signature(path) is not None else None
    dest_now = _signature(entry["dest"])
    if dest_now is None:
        return "the moved file is no longer where it was moved to"
    if dest_now != entry.get("after"):
        return "the moved file changed after the move"
    if _signature(path) is not None:
        return "something else is at the original path now"
    return None


def _restore_blob(action_id: str, blob: str, path: str) -> None:
    source = os.path.join(holding_dir(), action_id, blob)
    _remove(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if os.path.isdir(source):
        shutil.copytree(source, path, symlinks=True)
    else:
        shutil.copy2(source, path)


def _undo_entry(action_id: str, entry: Dict[str, Any]) -> None:
    op, path = entry["op"], entry["path"]
    if op == "write":
        if entry.get("existed"):
            _restore_blob(action_id, entry["blob"], path)
        else:
            _remove(path)
    elif op == "delete":
        _restore_blob(action_id, entry["blob"], path)
    else:
        dest = entry["dest"]
        if _signature(dest) is None:
            raise FileNotFoundError(f"{dest} is gone, so it cannot be moved back")
        _remove(path)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        shutil.move(dest, path)
        if entry.get("dest_blob"):
            _restore_blob(action_id, entry["dest_blob"], dest)


def undo(action_id: str, force: bool = False) -> Dict[str, Any]:
    """Put back what one action changed.

    Returns ``{"undone": True, "restored": [...]}``; ``{"undone": False,
    "conflicts": [{"path", "reason"}]}`` when a file changed since and
    ``force`` is not set (nothing is touched); or ``{"undone": False,
    "error": ...}``. With ``force`` the newer content is overwritten.
    """
    with _index_lock():
        actions = _read_index()
        action = next((a for a in actions if a.get("id") == action_id), None)
        if action is None:
            return {"undone": False, "error": "That action is no longer kept.", "missing": True}
        if action.get("status") == "undone":
            return {"undone": False, "error": "That action was already undone.", "status": "undone"}
        if action.get("status") != "kept":
            return {"undone": False, "status": action.get("status"),
                    "error": f"No copy was kept for that action: {action.get('reason')}."}
        entries = list(reversed(action.get("entries") or []))
        conflicts = [{"path": e["path"], "reason": reason}
                     for e in entries for reason in [_conflict(e)] if reason]
        if conflicts and not force:
            return {"undone": False, "conflicts": conflicts}
        restored, failed = [], []
        for entry in entries:
            try:
                _undo_entry(action_id, entry)
                restored.append(entry["path"])
            except Exception as exc:
                logger.warning("undo of %s failed for %s", action_id, entry["path"], exc_info=True)
                failed.append({"path": entry["path"], "error": str(exc)})
        if failed:
            # Left as kept: the copies are still there for another try.
            return {"undone": False, "restored": restored, "failed": failed,
                    "error": "Some files could not be put back."}
        action["status"] = "undone"
        action["undone_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        action["bytes"] = 0
        shutil.rmtree(os.path.join(holding_dir(), action_id), ignore_errors=True)
        _write_index(actions)
        return {"undone": True, "restored": restored, "status": "undone"}
