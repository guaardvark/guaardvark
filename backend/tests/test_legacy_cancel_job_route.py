"""POST /api/meta/cancel_job/<id> says whether anything was cancelled."""

from flask import Flask

import backend.api.jobs_api as jobs_api


class _Progress:
    def __init__(self, states):
        self.states = states
        self.cancelled = []

    def get_job_status(self, pid):
        return self.states.get(pid)

    def cancel_process(self, pid, message):
        if pid not in self.states:
            return False
        self.cancelled.append(pid)
        return True


def _client(monkeypatch, progress):
    monkeypatch.setattr(jobs_api, "get_unified_progress", lambda: progress)
    monkeypatch.setattr(jobs_api, "db", None)
    monkeypatch.setattr(jobs_api, "Task", None)
    app = Flask(__name__)
    app.config["OUTPUT_DIR"] = "/nonexistent"
    app.register_blueprint(jobs_api.jobs_bp)
    return app.test_client()


def test_running_job_is_cancelled(monkeypatch):
    progress = _Progress({"live": {"status": "processing", "is_complete": False}})
    r = _client(monkeypatch, progress).post("/api/meta/cancel_job/live")
    assert r.status_code == 200
    assert r.get_json()["cancelled"] is True
    assert progress.cancelled == ["live"]


def test_ended_job_is_409_and_left_alone(monkeypatch):
    progress = _Progress({"done": {"status": "complete", "is_complete": True}})
    r = _client(monkeypatch, progress).post("/api/meta/cancel_job/done")
    assert r.status_code == 409
    assert r.get_json()["cancelled"] is False
    assert progress.cancelled == []


def test_unknown_job_is_404(monkeypatch):
    r = _client(monkeypatch, _Progress({})).post("/api/meta/cancel_job/nope")
    assert r.status_code == 404
    assert "nope" in r.get_json()["error"]
