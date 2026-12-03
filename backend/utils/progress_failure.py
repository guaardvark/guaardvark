"""Turn a Celery task failure into a visible progress error.

Progress entries are created by the task itself, keyed by its Celery id or by a
``job_id``/``process_id`` argument. When the task raises, nothing else ever
finishes that entry, so the UI keeps showing 0 %. This helper finds the entry
and marks it errored with the exception text; a Network Access refusal gets
its own sentence and its payload under ``network_access``.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

MESSAGE_LIMIT = 500
_ID_KEYS = ("job_id", "process_id", "task_id")


def candidate_ids(task_id: Optional[str], kwargs: Optional[dict]) -> Iterable[str]:
    """Progress ids a failing task may have used, most specific first."""
    seen = []
    for value in [task_id] + [(kwargs or {}).get(k) for k in _ID_KEYS]:
        if value and str(value) not in seen:
            seen.append(str(value))
    return seen


def _network_access_refusal(exception: Any):
    from backend.utils.network_access import NetworkAccessBlocked, blocked_from

    if isinstance(exception, BaseException):
        return blocked_from(exception)
    return exception if isinstance(exception, NetworkAccessBlocked) else None


def failure_message(exception: Any) -> str:
    blocked = _network_access_refusal(exception)
    if blocked is not None:
        # Already a sentence for the person; the class name would only get in the way.
        return blocked.message[:MESSAGE_LIMIT]
    text = f"{type(exception).__name__}: {exception}" if exception is not None else "Task failed"
    return text[:MESSAGE_LIMIT]


def mark_progress_failed(task_id: Optional[str], exception: Any, kwargs: Optional[dict] = None, progress=None) -> Optional[str]:
    """Mark the first matching progress entry as errored; returns the id marked, or None."""
    if progress is None:
        from backend.utils.unified_progress_system import get_unified_progress

        progress = get_unified_progress()
    blocked = _network_access_refusal(exception)
    for pid in candidate_ids(task_id, kwargs):
        if progress.get_process(pid) is not None:
            if blocked is not None:
                progress.error_process(pid, failure_message(exception),
                                       additional_data={"network_access": blocked.to_dict()})
            else:
                progress.error_process(pid, failure_message(exception))
            return pid
    return None
