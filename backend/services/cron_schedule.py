"""Cron schedules for scheduler tasks.

A cron task is a Task row with schedule_type 'scheduled' and a cron_expression.
It waits as 'pending' with due_date set to its next run; the dispatchers
(check_scheduled_tasks on Celery beat and the in-process TaskScheduler) run it
when due. After a run ends, rearm_finished_cron_tasks puts it back to
'pending' at its next run time, so the same row repeats.

Times: due_date is naive UTC (the dispatchers compare it with the UTC clock);
next_run_at and last_run_at are naive server-local time, as the scheduler API
shows them.
"""

import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import bindparam, text

logger = logging.getLogger(__name__)

# Statuses a run ends in: the Celery executor and the TaskScheduler write
# completed/failed ('failed' only once retries are spent), and
# /api/scheduler/execute writes the handler's result status. 'cancelled' is
# deliberately absent so a cancelled cron task stays stopped.
FINISHED_STATUSES = ("completed", "success", "partial", "failed")

_warned: set = set()


class CronUnavailable(RuntimeError):
    """croniter is missing from the backend venv, so no cron schedule can be read."""


def next_cron_run(expression: str, base: Optional[datetime] = None) -> tuple[datetime, datetime]:
    """The next time ``expression`` fires after ``base`` (default now), read in
    the server's local time.

    Returns (local naive, UTC naive). Raises CronUnavailable when croniter is
    not installed and ValueError for an expression it cannot read.
    """
    try:
        from croniter import croniter
    except ImportError as e:
        logger.error("Cron task refused: croniter is not installed in the backend venv (%s)", e)
        raise CronUnavailable(
            "Cron schedules need the croniter package, which is not installed in the "
            "backend venv. It is listed in backend/requirements.txt; run ./start.sh "
            "to reinstall the backend requirements."
        ) from e
    start = base if base is not None else datetime.now().astimezone()
    try:
        local_run = croniter(expression, start).get_next(datetime)
    except (ValueError, KeyError, TypeError, AttributeError) as e:  # a non-string raises AttributeError
        raise ValueError(f"Cron expression {expression!r} is not valid: {e}") from e
    return (
        local_run.replace(tzinfo=None),
        local_run.astimezone(timezone.utc).replace(tzinfo=None),
    )


def _warn_once(key, msg, *args) -> None:
    if key not in _warned:
        _warned.add(key)
        logger.warning(msg, *args)


def rearm_finished_cron_tasks(session) -> int:
    """Make each cron task whose run has ended due again at its next run time.

    Works on a Flask-SQLAlchemy db.session or a plain SQLAlchemy session and
    commits. The update is conditional on the status it read, so when two
    dispatchers sweep at once only one re-arms a row, and the existing claim
    (status 'pending' AND job_id NULL) lets only one of them run it.

    The row keeps a record of the run: last_run_at is when the run was seen
    finished, result keeps the last output, and error_message is cleared after
    a success and kept after a failure. retry_count and progress start over.
    Returns the number of tasks re-armed.
    """
    rows = session.execute(
        text(
            "SELECT id, cron_expression, status FROM tasks "
            "WHERE schedule_type = 'scheduled' AND cron_expression IS NOT NULL "
            "AND cron_expression <> '' AND status IN :statuses"
        ).bindparams(bindparam("statuses", expanding=True)),
        {"statuses": list(FINISHED_STATUSES)},
    ).fetchall()
    if not rows:
        return 0

    now_local = datetime.now()
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    rearmed = 0
    for task_id, expression, status in rows:
        try:
            local_run, utc_run = next_cron_run(expression)
        except CronUnavailable:
            _warn_once("croniter", "Cron tasks are not repeating: croniter is not installed")
            break
        except ValueError as e:
            _warn_once((task_id, expression), "Cron task %s not repeated: %s", task_id, e)
            continue
        result = session.execute(
            text(
                "UPDATE tasks SET status = 'pending', job_id = NULL, "
                "due_date = :due, next_run_at = :next_local, last_run_at = :now_local, "
                "retry_count = 0, progress = 0, "
                "error_message = CASE WHEN status = 'failed' THEN error_message ELSE NULL END, "
                "updated_at = :now_utc "
                "WHERE id = :id AND status = :status AND cron_expression = :expr"
            ),
            {
                "due": utc_run,
                "next_local": local_run,
                "now_local": now_local,
                "now_utc": now_utc,
                "id": task_id,
                "status": status,
                "expr": expression,
            },
        )
        if result.rowcount:
            rearmed += 1
            logger.info("Cron task %s (%s, last run %s) next runs at %s", task_id, expression, status, local_run)
    session.commit()
    return rearmed
