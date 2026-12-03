"""Cron tasks repeat: a finished cron task is re-armed at its next run time.

Hermetic: in-memory sqlite, no Celery, no LLM.
"""
from __future__ import annotations

import datetime

import pytest
from flask import Flask

pytest.importorskip("croniter")

from backend.models import Task, db
from backend.services.cron_schedule import next_cron_run, rearm_finished_cron_tasks


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _cron_task(name, status, **kw):
    return Task(
        name=name,
        status=status,
        schedule_type="scheduled",
        cron_expression=kw.pop("cron_expression", "*/5 * * * *"),
        job_id=kw.pop("job_id", "task_x"),
        **kw,
    )


def test_completed_cron_task_is_due_again(app):
    t = _cron_task("ok", "completed", result="last output", error_message="Attempt 1 failed: x",
                   retry_count=1, progress=100)
    db.session.add(t)
    db.session.commit()

    assert rearm_finished_cron_tasks(db.session) == 1
    db.session.refresh(t)

    now_utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    assert t.status == "pending" and t.job_id is None
    assert t.due_date > now_utc
    assert t.due_date - now_utc <= datetime.timedelta(minutes=5)
    assert t.next_run_at is not None and t.last_run_at is not None
    assert t.result == "last output"
    assert t.error_message is None
    assert t.retry_count == 0 and t.progress == 0


def test_failed_cron_task_keeps_its_error(app):
    t = _cron_task("bad", "failed", error_message="boom")
    db.session.add(t)
    db.session.commit()

    assert rearm_finished_cron_tasks(db.session) == 1
    db.session.refresh(t)
    assert t.status == "pending"
    assert t.error_message == "boom"


def test_second_sweep_does_not_rearm_again(app):
    t = _cron_task("once", "completed")
    db.session.add(t)
    db.session.commit()

    assert rearm_finished_cron_tasks(db.session) == 1
    due = db.session.get(Task, t.id).due_date
    assert rearm_finished_cron_tasks(db.session) == 0
    assert db.session.get(Task, t.id).due_date == due


def test_other_tasks_are_left_alone(app):
    plain = Task(name="plain", status="completed", schedule_type="immediate", job_id="task_1")
    one_off = Task(name="one-off", status="completed", schedule_type="scheduled", job_id="task_2")
    cancelled = _cron_task("stopped", "cancelled")
    running = _cron_task("running", "in-progress")
    retrying = _cron_task("retrying", "queued")
    invalid = _cron_task("invalid", "completed", cron_expression="not a cron")
    rows = [plain, one_off, cancelled, running, retrying, invalid]
    db.session.add_all(rows)
    db.session.commit()

    assert rearm_finished_cron_tasks(db.session) == 0
    for row in rows:
        db.session.refresh(row)
    assert [r.status for r in rows] == [
        "completed", "completed", "cancelled", "in-progress", "queued", "completed",
    ]


def test_rearmed_task_waits_for_its_run_time(app, monkeypatch):
    import backend.services.task_scheduler as ts

    t = _cron_task("waits", "completed", cron_expression="0 0 1 1 *")
    db.session.add(t)
    db.session.commit()

    ran = []
    monkeypatch.setattr(ts, "_execute_task", lambda app, tid: ran.append(tid))
    ts.process_pending_tasks(app)

    assert db.session.get(Task, t.id).status == "pending"
    assert ran == []


def test_next_cron_run_is_after_base():
    base = datetime.datetime(2026, 1, 1, 9, 0, 30).astimezone()
    local_run, utc_run = next_cron_run("0 9 * * *", base)
    assert local_run == datetime.datetime(2026, 1, 2, 9, 0)
    assert utc_run == base.replace(day=2, second=0).astimezone(datetime.timezone.utc).replace(tzinfo=None)
