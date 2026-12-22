"""Every piece of work shows in the progress footer.

The footer draws the unified progress feed (the job_progress socket event).
Work that never opened an entry there ran with an empty footer: photo edits,
identity renders and tool jobs did, from chat, MCP and the Image Edit page.

``footer_job`` opens an entry and closes it complete, failed or cancelled.
``ensure`` opens one only when this thread has none open yet, and every GPU
claim calls it (gpu_resource_policy.gpu_session), so a job that takes the GPU
shows even when its own code reports nothing. Work nested on the same thread
names itself on the entry it is inside instead of adding a second one.

A person can stop an entry from the footer (``request_stop``). The work reads
that through ``stop_requested`` wherever it already looks for a stop: waiting
for the GPU, waiting for ComfyUI, and between denoise steps. The entry stays
open, marked as stopping, until the work has really ended.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Optional

logger = logging.getLogger(__name__)

_tls = threading.local()

# Exceptions that mean the person stopped the work, not that it failed.
_STOPPED = ("GpuWaitStopped", "RenderStopped")

# A fallback entry stands for whatever claimed the GPU. Only these kinds of
# work look for a stop; a trainer or an upscaler has its own job to cancel.
_FALLBACK_STOPPABLE = ("image_generation", "video_render")

# Left in the entry's progress folder to stop work running in another process.
_STOP_FILE = "stop_requested"
_STOP_FILE_POLL_S = 1.0

# Entries open in this process, by id.
_open: Dict[str, "FooterJob"] = {}
_open_lock = threading.Lock()


def _emit(process_id: str, progress: int, message: str, status: str, process_type: str,
          extra: Optional[Dict[str, Any]] = None) -> None:
    try:
        from backend.utils.progress_emitter import emit_progress_event
        emit_progress_event(process_id=process_id, progress=progress, message=message[:300],
                            status=status, process_type=process_type, additional_data=extra)
    except Exception:  # noqa: BLE001 - the footer never fails the work it shows
        logger.debug("footer entry %s not emitted", process_id, exc_info=True)


class FooterJob:
    """One footer entry. ``update`` changes its line; ``fail`` marks it failed at close."""

    def __init__(self, process_id: str, process_type: str, title: str):
        self.process_id = process_id
        self.process_type = process_type
        self.title = title
        self.progress = 0
        self._failure: Optional[str] = None
        # Called once when a person stops this entry.
        self.on_stop: Optional[Callable[[], Any]] = None
        self._stop = False
        self._stop_file_checked = 0.0

    def update(self, message: str, progress: Optional[int] = None, **extra: Any) -> None:
        if progress is not None:
            self.progress = max(0, min(99, int(progress)))
        _emit(self.process_id, self.progress, message, "processing", self.process_type, extra or None)

    def fail(self, message: str) -> None:
        self._failure = message or "Failed"

    def stop(self) -> None:
        if self._stop:
            return
        self._stop = True
        _emit(self.process_id, self.progress, f"{self.title}: stopping", "processing", self.process_type,
              {"stopping": True})
        if self.on_stop is not None:
            try:
                self.on_stop()
            except Exception:  # noqa: BLE001 - the flag above already stops the work
                logger.debug("on_stop for %s failed", self.process_id, exc_info=True)

    def stopped(self) -> bool:
        """Whether a person stopped this entry, from this process or another."""
        if not self._stop and time.monotonic() - self._stop_file_checked >= _STOP_FILE_POLL_S:
            self._stop_file_checked = time.monotonic()
            path = _stop_file(self.process_id)
            if path is not None and path.exists():
                self.stop()
        return self._stop


def current() -> Optional[FooterJob]:
    """The entry this thread's work is showing on, if footer_jobs opened one."""
    return getattr(_tls, "job", None)


def stop_requested() -> bool:
    """On the thread doing the work: whether a person stopped its footer entry."""
    job = current()
    return job is not None and job.stopped()


def can_stop(additional_data: Optional[Dict[str, Any]]) -> bool:
    """Whether an entry with this additional_data is one ``request_stop`` can stop."""
    data = additional_data or {}
    return bool(data.get("stoppable")) and not data.get("stopping")


def request_stop(process_id: str) -> bool:
    """Ask the work behind a footer entry to stop. False when no open entry of ours has that id."""
    with _open_lock:
        job = _open.get(process_id)
    if job is not None:
        job.stop()
        return True
    try:
        from backend.utils.unified_progress_system import get_unified_progress
        state = get_unified_progress().get_job_status(process_id)
    except Exception:  # noqa: BLE001
        return False
    if not state or state.get("is_complete") or not can_stop(state.get("additional_data")):
        return False
    path = _stop_file(process_id)
    if path is None or not path.parent.is_dir():
        return False
    path.touch()
    return True


def _stop_file(process_id: str) -> Optional[Path]:
    try:
        from backend.config import OUTPUT_DIR
        return Path(OUTPUT_DIR) / ".progress_jobs" / process_id / _STOP_FILE
    except Exception:  # noqa: BLE001
        return None


def _thread_has_entry() -> bool:
    try:
        from backend.utils.unified_progress_system import get_unified_progress
        return get_unified_progress().has_open_process_on_this_thread()
    except Exception:  # noqa: BLE001
        return False


@contextlib.contextmanager
def footer_job(process_type: str, title: str, *,
               extra: Optional[Dict[str, Any]] = None) -> Iterator[FooterJob]:
    """Show this work in the footer from start to finish."""
    outer = current()
    if outer is not None:
        outer.update(title)
        yield outer
        return
    job = FooterJob(f"{process_type}_{uuid.uuid4().hex[:10]}", process_type, title)
    _emit(job.process_id, 0, title, "start", process_type, {"stoppable": True, **(extra or {})})
    _tls.job = job
    with _open_lock:
        _open[job.process_id] = job
    try:
        yield job
    except BaseException as e:
        if job._stop or type(e).__name__ in _STOPPED:
            _emit(job.process_id, job.progress, f"{title}: stopped", "cancelled", process_type)
        else:
            _emit(job.process_id, job.progress, f"{title}: {e}", "error", process_type)
        raise
    else:
        if job._failure and job._stop:
            _emit(job.process_id, job.progress, f"{title}: stopped", "cancelled", process_type)
        elif job._failure:
            _emit(job.process_id, job.progress, job._failure, "error", process_type)
        else:
            _emit(job.process_id, 100, f"{title}: done", "complete", process_type)
    finally:
        _tls.job = None
        with _open_lock:
            _open.pop(job.process_id, None)


@contextlib.contextmanager
def ensure(process_type: str, title: str, *, fallback: bool = False) -> Iterator[Optional[FooterJob]]:
    """``footer_job``, unless this thread's work already shows in the footer.

    ``fallback`` marks an entry opened only so the work is not invisible (every
    GPU claim opens one). The footer shows a fallback entry only while nothing
    else is showing: work that reports on another thread or feed (a video
    batch's job events, ComfyUI's step relay) is not listed twice.
    """
    if current() is not None or _thread_has_entry():
        yield current()
        return
    extra = {"fallback": True, "stoppable": process_type in _FALLBACK_STOPPABLE} if fallback else None
    with footer_job(process_type, title, extra=extra) as job:
        yield job
