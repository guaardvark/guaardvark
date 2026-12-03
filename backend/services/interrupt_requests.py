"""A record of the interrupts this install asked ComfyUI for.

ComfyUI reports a stopped render the same way whoever stopped it:
``execution_interrupted``. A cancel a person or a job of this install asked for
and an interrupt that came from anywhere else (another client of the same
ComfyUI, a stray ``/interrupt``) then read alike. Every place that sends an
interrupt notes it here first; the render that ends interrupted looks for its
note and, finding none, is reported as stopped from outside rather than cancelled.

The notes are lines in one small file under the cache folder, so the web
process, the Celery workers and the MCP server share them. Standard library only.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

FILE_NAME = "comfyui_interrupt_requests.jsonl"
# A note older than this no longer explains an interrupt.
KEEP_S = 3600.0
# An interrupt sent without a prompt id stops whatever is running; it explains a
# render that ends within this long after it.
UNSCOPED_WINDOW_S = 120.0
_PRUNE_AT_BYTES = 256 * 1024


def _path() -> Path:
    try:
        from backend.config import CACHE_DIR
        root = Path(CACHE_DIR)
    except Exception:  # noqa: BLE001 - config unavailable in a bare script
        root = Path(os.environ.get("GUAARDVARK_CACHE_DIR") or "data/cache")
    return root / FILE_NAME


def note(prompt_id: Optional[str] = None, *, reason: str = "") -> None:
    """Record that this install is about to interrupt ``prompt_id`` (None: whatever
    is running). Never raises: a missed note only makes a cancel read as outside."""
    try:
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"t": time.time(), "prompt_id": prompt_id or None,
                           "pid": os.getpid(), "reason": reason[:120]})
        # One short append is atomic between processes.
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        if path.stat().st_size > _PRUNE_AT_BYTES:
            _prune(path)
    except Exception as e:  # noqa: BLE001
        logger.debug("interrupt note not written: %s", e)


def _read(path: Path) -> list:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    out = []
    for raw in text.splitlines():
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("t"), (int, float)):
            out.append(entry)
    return out


def _prune(path: Path) -> None:
    cutoff = time.time() - KEEP_S
    kept = [e for e in _read(path) if e["t"] >= cutoff]
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text("".join(json.dumps(e) + "\n" for e in kept), encoding="utf-8")
    os.replace(tmp, path)


def requested(prompt_id: Optional[str], *, now: Optional[float] = None) -> bool:
    """True when this install asked for the interrupt that stopped ``prompt_id``:
    a note naming it within the last hour, or an unscoped one in the last two minutes."""
    now = time.time() if now is None else now
    for entry in reversed(_read(_path())):
        age = now - entry["t"]
        if age > KEEP_S:
            break
        if prompt_id and entry.get("prompt_id") == prompt_id:
            return True
        if not entry.get("prompt_id") and 0 <= age <= UNSCOPED_WINDOW_S:
            return True
    return False
