"""GET /api/meta/metrics: nvidia-smi is bounded and one reading serves every caller.

The metrics modal and Dev Tools poll this route, every open tab on its own.
An unbounded nvidia-smi held a server thread per poll while a driver hung, and
each poll ran its own copy.
"""
import subprocess

import pytest
from flask import Flask

import backend.api.diagnostics_api as diag


@pytest.fixture
def client(monkeypatch):
    diag._metrics_cache.update(at=0.0, data=None)
    app = Flask(__name__)
    app.register_blueprint(diag.diagnostics_bp)
    monkeypatch.setattr(diag.shutil, "which", lambda name: "/usr/bin/nvidia-smi" if name == "nvidia-smi" else None)
    yield app.test_client()
    diag._metrics_cache.update(at=0.0, data=None)


def test_nvidia_smi_gets_a_timeout_and_one_reading_serves_repeat_polls(client, monkeypatch):
    calls = []

    def fake_check_output(cmd, **kwargs):
        calls.append(kwargs)
        return "55, 40, 2048, 16384\n"

    monkeypatch.setattr(diag.subprocess, "check_output", fake_check_output)

    first = client.get("/api/meta/metrics")
    second = client.get("/api/meta/metrics")

    assert first.status_code == 200 and second.status_code == 200
    assert first.get_json()["gpu_percent"] == 40.0
    assert first.get_json()["gpu_mem"] == 12.5
    assert second.get_json() == first.get_json()
    assert len(calls) == 1, "a second poll inside the cache window ran nvidia-smi again"
    assert calls[0].get("timeout") == diag.GPU_QUERY_TIMEOUT_S


def test_a_reading_older_than_the_window_is_taken_again(client, monkeypatch):
    calls = []
    monkeypatch.setattr(diag.subprocess, "check_output",
                        lambda cmd, **kw: calls.append(1) or "50, 10, 1024, 8192\n")
    client.get("/api/meta/metrics")
    diag._metrics_cache["at"] -= diag.METRICS_CACHE_SECONDS + 0.1
    client.get("/api/meta/metrics")
    assert len(calls) == 2


def test_a_hung_nvidia_smi_is_reported_not_waited_on(client, monkeypatch):
    def hang(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))

    monkeypatch.setattr(diag.subprocess, "check_output", hang)
    body = client.get("/api/meta/metrics").get_json()
    assert body["gpu_percent"] is None
    assert "nvidia-smi error" in body["gpu_check_error"]
