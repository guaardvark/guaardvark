"""A worker can update a job the backend created from its very first task,
before anything in it has built the Flask app."""
import pytest

from backend.utils import unified_progress_system as ups


def test_a_starting_worker_can_find_the_backends_jobs(tmp_path, monkeypatch):
    celery_app = pytest.importorskip("backend.celery_app")
    from celery.signals import celeryd_init

    monkeypatch.setattr("backend.config.OUTPUT_DIR", str(tmp_path))
    backend_side = ups.UnifiedProgressSystem()
    backend_side._emit_event = lambda event: None
    backend_side.initialize(output_dir=str(tmp_path))
    job = backend_side.create_process(ups.ProcessType.ANALYSIS, "Reading 8 photos")
    backend_side._cancel_timeout_timer(job)

    worker_side = ups.UnifiedProgressSystem()
    worker_side._emit_event = lambda event: None
    monkeypatch.setattr(ups, "_unified_progress", worker_side)
    assert worker_side._load_process_from_file(job) is False

    celeryd_init.send(sender="main@host", instance=None, conf=celery_app.celery.conf, options={})
    assert worker_side.update_process(job, 40, "Read 3 of 8") is True
    worker_side._cancel_timeout_timer(job)
