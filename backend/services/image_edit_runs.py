"""The Image Edit page's runs: a queue that renders one at a time, and a record of every run.

A run is one press of the page's button (or one take of it). Runs wait their
turn here and each renders as a tool job (backend/services/tool_jobs.py), so
the progress footer, the GPU wait and Stop behave as they do for any tool job.

Every run is kept as one JSON file in outputs/image_edit_runs: what was asked
(the page's request, so it can be loaded back into the form or run again) and
what came out. The queue itself lives in this process: after a restart, a run
that had not finished is marked as interrupted and can be retried.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections import deque
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

RUNS_DIR_NAME = "image_edit_runs"
ACTIVE = ("queued", "running")
# Most runs waiting or rendering at once. A Qwen-Image-Edit takes about two
# minutes on a 16 GB card, so this is most of an hour of work already in line.
MAX_ACTIVE = 24
# Most pictures waiting to be upscaled at once, counted apart from the edits:
# a 900x514 drawing at 4x took 4 s on a 16 GB card (2027-01-01), and a folder of them is
# opened in one go.
MAX_ACTIVE_UPSCALES = 200
# What the page keeps of a finished tool result.
RESULT_KEYS = ("image_url", "filename", "seed", "steps", "steps_notice", "likeness", "stage", "faces",
               "width", "height", "background", "backend", "join_notes")
INTERRUPTED = "Guaardvark restarted before this edit finished. Retry it."

_lock = threading.RLock()
_wake = threading.Condition(_lock)
_runs: Dict[str, Dict[str, Any]] = {}
_waiting: "deque[str]" = deque()
# run id -> (tool name, callable that runs it and returns a ToolResult, footer title)
_work: Dict[str, tuple] = {}
_loaded = False
_worker: Optional[threading.Thread] = None
# Millisecond part of the newest run id handed out or read back. Runs list by
# id, and several takes added at once land in the same millisecond, where the
# random tail of the id decided their order.
_last_stamp = 0


class RunsBusy(RuntimeError):
    """As many runs as the line takes are already waiting or rendering."""


def _dir() -> str:
    from backend.config import OUTPUT_DIR
    return os.path.join(OUTPUT_DIR, RUNS_DIR_NAME)


def _path(run_id: str) -> str:
    return os.path.join(_dir(), f"{run_id}.json")


def _save(record: Dict[str, Any]) -> None:
    os.makedirs(_dir(), exist_ok=True)
    tmp = _path(record["id"]) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=1)
    os.replace(tmp, _path(record["id"]))


def _load() -> None:
    """Read the records once. Call under _lock."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        names = sorted(n for n in os.listdir(_dir()) if n.endswith(".json"))
    except OSError:
        return
    for name in names:
        try:
            with open(os.path.join(_dir(), name), encoding="utf-8") as f:
                record = json.load(f)
        except (OSError, ValueError):
            logger.warning("image edit run %s could not be read", name)
            continue
        if not isinstance(record, dict) or record.get("id") != name[:-5]:
            continue
        if record.get("status") in ACTIVE:
            # Nothing is queued in a process that has just started.
            record.update(status="failed", error=INTERRUPTED, interrupted=True, finished=time.time())
            _save(record)
        _runs[record["id"]] = record
        _note_stamp(record["id"])


def _note_stamp(run_id: str) -> None:
    global _last_stamp
    head = run_id[:13]
    if head.isdigit():
        _last_stamp = max(_last_stamp, int(head))


def _new_run_id() -> str:
    """An id that sorts after every id already made. Call under _lock."""
    stamp = max(int(time.time() * 1000), _last_stamp + 1)
    run_id = f"{stamp:013d}_{uuid.uuid4().hex[:6]}"
    _note_stamp(run_id)
    return run_id


def _view(record: Dict[str, Any]) -> Dict[str, Any]:
    """A record as the page reads it, with the live state of a run in progress."""
    view = dict(record)
    if record["status"] == "queued":
        view["position"] = list(_waiting).index(record["id"]) + 1 if record["id"] in _waiting else 1
    elif record["status"] == "running" and record.get("job_id"):
        from backend.services import tool_jobs
        job = tool_jobs.get(record["job_id"])
        if job:
            view["elapsed_s"] = job.get("elapsed_s")
            view["note"] = job.get("note")
            view["stage"] = job.get("stage")
            view["progress"] = job.get("progress")
    return view


def create(*, mode: str, request: Dict[str, Any], sources: List[str], title: str, tool: str,
           work: Callable[[], Any]) -> Dict[str, Any]:
    """Put one run in line and return its record. Needs the request's Flask app context."""
    from flask import current_app
    app = current_app._get_current_object()
    with _lock:
        _load()
        upscale = mode == "upscale"
        most = MAX_ACTIVE_UPSCALES if upscale else MAX_ACTIVE
        if sum(1 for r in _runs.values() if r["status"] in ACTIVE and (r["mode"] == "upscale") == upscale) >= most:
            raise RunsBusy(f"{most} {'pictures' if upscale else 'edits'} are already waiting or "
                           f"{'being upscaled' if upscale else 'rendering'}. Add this one when some have finished.")
        record = {
            "id": _new_run_id(),
            "created": time.time(), "status": "queued", "mode": mode, "title": title, "tool": tool,
            "request": request, "sources": list(sources),
            "job_id": None, "result": None, "output": None, "error": None, "finished": None,
        }
        _runs[record["id"]] = record
        _work[record["id"]] = (tool, work, title)
        _waiting.append(record["id"])
        _save(record)
        _start_worker(app)
        _wake.notify_all()
        return _view(record)


def add_finished(*, mode: str, request: Dict[str, Any], sources: List[str], result: Dict[str, Any],
                 created: float) -> Dict[str, Any]:
    """Record a result made before runs were kept (the page's earlier browser-side list)."""
    with _lock:
        _load()
        record = {
            "id": f"{int(created * 1000):013d}_{uuid.uuid4().hex[:6]}",
            "created": created, "status": "done", "mode": mode, "title": "", "tool": "",
            "request": request, "sources": list(sources), "job_id": None,
            "result": {k: result[k] for k in RESULT_KEYS if result.get(k) is not None},
            "output": None, "error": None, "finished": created,
        }
        _runs[record["id"]] = record
        _save(record)
        return dict(record)


def list_runs(limit: int = 200) -> List[Dict[str, Any]]:
    """Runs newest first; every run still waiting or rendering is included whatever the limit."""
    with _lock:
        _load()
        ordered = sorted(_runs.values(), key=lambda r: r["id"], reverse=True)
        kept = [r for i, r in enumerate(ordered) if i < limit or r["status"] in ACTIVE]
        return [_view(r) for r in kept]


def under_way() -> Optional[str]:
    """The title of a run that is waiting or rendering, or None."""
    with _lock:
        return next((r.get("title") or "Image Edit" for r in _runs.values() if r.get("status") in ACTIVE), None)


def names_picture(url: str) -> bool:
    """Whether a kept run was made from, or asks for, the picture at ``url``."""
    with _lock:
        _load()
        return any(url == value or (isinstance(value, list) and url in value)
                   for r in _runs.values() for value in (r.get("sources"), *(r.get("request") or {}).values()))


def get(run_id: str) -> Optional[Dict[str, Any]]:
    with _lock:
        _load()
        record = _runs.get(run_id)
        return _view(record) if record else None


def cancel(run_id: str) -> Optional[Dict[str, Any]]:
    """Take a waiting run out of line, or ask a rendering one to stop. None when unknown."""
    with _lock:
        _load()
        record = _runs.get(run_id)
        if record is None:
            return None
        if record["status"] == "queued":
            if run_id in _waiting:
                _waiting.remove(run_id)
            _work.pop(run_id, None)
            record.update(status="cancelled", finished=time.time())
            _save(record)
        elif record["status"] == "running":
            record["cancel_requested"] = True
            _save(record)
            if record.get("job_id"):
                from backend.services import tool_jobs
                tool_jobs.request_stop(record["job_id"])
        return _view(record)


def delete(run_id: str, remove_file: Callable[[Dict[str, Any]], None]) -> Optional[str]:
    """Forget a finished run and delete its picture through ``remove_file``.
    Returns None when done, else why not ('unknown' or 'active')."""
    with _lock:
        _load()
        record = _runs.get(run_id)
        if record is None:
            return "unknown"
        if record["status"] in ACTIVE:
            return "active"
        remove_file(record)
        try:
            os.remove(_path(run_id))
        except FileNotFoundError:
            pass
        _runs.pop(run_id, None)
        return None


def clear_unfinished() -> int:
    """Forget every failed or cancelled run (none of them made a picture)."""
    with _lock:
        _load()
        gone = [rid for rid, r in _runs.items() if r["status"] in ("failed", "cancelled")]
        for rid in gone:
            try:
                os.remove(_path(rid))
            except FileNotFoundError:
                pass
            _runs.pop(rid, None)
        return len(gone)


def _start_worker(app) -> None:
    """Call under _lock."""
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_work_loop, args=(app,), name="image-edit-runs", daemon=True)
        _worker.start()


def _work_loop(app) -> None:
    while True:
        with _wake:
            while not _waiting:
                _wake.wait()
            run_id = _waiting.popleft()
            record = _runs.get(run_id)
            work = _work.pop(run_id, None)
            if record is None or work is None or record["status"] != "queued":
                continue
        try:
            _render(app, record, work)
        except Exception as e:  # noqa: BLE001 - one run's failure never stops the line
            logger.exception("image edit run %s failed outside its job", run_id)
            with _lock:
                record.update(status="failed", error=f"The edit could not be started: {e}", finished=time.time())
                _save(record)


def _render(app, record: Dict[str, Any], work: tuple) -> None:
    from backend.services import tool_jobs
    tool, run, title = work
    while True:
        try:
            with app.app_context():
                job = tool_jobs.submit(tool, run, for_mcp=False, title=title)
            break
        except tool_jobs.ToolJobsBusy:
            # Other clients' tool jobs fill the server; this run keeps its place.
            time.sleep(5)
    with _lock:
        record.update(status="running", job_id=job["job_id"], started=time.time())
        _save(record)
        if record.get("cancel_requested"):
            tool_jobs.request_stop(job["job_id"])
    snapshot = job
    while snapshot is not None and snapshot.get("status") not in ("done", "failed"):
        snapshot = tool_jobs.wait(job["job_id"], tool_jobs.MAX_WAIT_S)
    outcome = (snapshot or {}).get("result") or {}
    meta = outcome.get("metadata") or {}
    with _lock:
        if outcome.get("success"):
            status = "done"
        elif meta.get("stopped") or record.get("cancel_requested"):
            status = "cancelled"
        else:
            status = "failed"
        record.update(
            status=status, finished=time.time(),
            elapsed_s=(snapshot or {}).get("elapsed_s"),
            result={k: meta[k] for k in RESULT_KEYS if meta.get(k) is not None} or None,
            output=outcome.get("output"),
            error=None if status == "done" else (outcome.get("error") or "The edit did not finish."),
        )
        _save(record)
