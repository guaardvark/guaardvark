"""A self-improvement run reaches the jobs list with its times and what it did.

SelfImprovementRun records ``timestamp``, ``duration_seconds``, ``trigger`` and
``changes_made``. The adapter used to read ``started_at``, ``completed_at``,
``duration_s`` and ``results_json``, which the row does not have, so every run
was listed with no start, finish, duration or result.
"""
from datetime import datetime, timedelta
from types import SimpleNamespace

from backend.services.job_registry import adapt_self_improvement
from backend.services.job_types import JobKind, JobStatus


def _run(**over):
    base = dict(
        id=9,
        timestamp=datetime(2026, 12, 15, 2, 0, 0),
        duration_seconds=125.5,
        status="success",
        trigger="scheduled",
        changes_made='[{"file": "backend/services/a.py", "pending_fix_id": 3}, {"file": "unknown"}]',
        error_message=None,
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_finished_run_has_times_duration_and_fixes():
    job = adapt_self_improvement(_run())
    assert job.kind == JobKind.SELF_IMPROVEMENT
    assert job.status == JobStatus.COMPLETED
    assert job.started_at is not None
    assert job.finished_at - job.started_at == timedelta(seconds=125.5)
    assert job.duration_s == 125.5
    assert job.metadata["trigger"] == "scheduled"
    assert job.metadata["fixes_staged"] == 2
    assert job.metadata["changed_files"] == ["backend/services/a.py"]
    # The old key stays for readers that look for it.
    assert "results_json" in job.metadata


def test_running_run_has_no_finish():
    job = adapt_self_improvement(_run(status="running", duration_seconds=None, changes_made=None))
    assert job.status == JobStatus.RUNNING
    assert job.finished_at is None
    assert job.duration_s is None
    assert job.metadata["fixes_staged"] == 0
    assert job.metadata["changed_files"] == []


def test_unreadable_changes_count_as_none():
    job = adapt_self_improvement(_run(changes_made="not json"))
    assert job.metadata["fixes_staged"] == 0
