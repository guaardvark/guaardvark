"""The upscaling model-download proxy routes.

The plugin installs in the background; the backend relays the start, the
status (which the app's shared download tracker reads on every page load) and
the cancel. The plugin is stood in for at the proxy helpers.
"""
from __future__ import annotations

import pytest
from flask import Flask

import backend.api.upscaling_api as m


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(m, "_upscaling_up", lambda: True)
    app = Flask(__name__)
    app.register_blueprint(m.upscaling_bp)
    return app.test_client()


def _stand_in(monkeypatch, name, reply, calls=None):
    def fake(path, *args, **kwargs):
        if calls is not None:
            calls.append((path, args))
        return reply

    monkeypatch.setattr(m, name, fake)


def test_a_started_download_answers_202(client, monkeypatch):
    calls = []
    _stand_in(monkeypatch, "_proxy_post_download",
              ({"status": "started", "model": "RealESRGAN_x2plus", "total_bytes": 10}, 202), calls)
    resp = client.post("/api/upscaling/models/download", json={"model": "RealESRGAN_x2plus"})
    assert resp.status_code == 202
    body = resp.get_json()
    assert body["success"] is True
    assert body["data"]["status"] == "started"
    assert calls == [("/models/download", ({"model": "RealESRGAN_x2plus"},))]


def test_an_installed_model_answers_already_installed(client, monkeypatch):
    _stand_in(monkeypatch, "_proxy_post_download",
              ({"already_installed": True, "model": "RealESRGAN_x2plus"}, 200))
    resp = client.post("/api/upscaling/models/download", json={"model": "RealESRGAN_x2plus"})
    assert resp.status_code == 200
    assert resp.get_json()["data"]["already_installed"] is True


def test_a_busy_downloader_is_a_409_with_its_reason(client, monkeypatch):
    _stand_in(monkeypatch, "_proxy_post_download", ({"detail": "Already downloading: HAT-L_SRx4"}, 409))
    resp = client.post("/api/upscaling/models/download", json={"model": "RealESRGAN_x2plus"})
    assert resp.status_code == 409
    assert "Already downloading: HAT-L_SRx4" in str(resp.get_json()["error"])


def test_a_stopped_service_is_started_for_a_download_or_says_why_not(client, monkeypatch):
    calls, starts = [], []
    _stand_in(monkeypatch, "_proxy_post_download", ({"status": "started", "model": "HAT-L_SRx4"}, 202), calls)
    monkeypatch.setattr(m, "_upscaling_up", lambda: False)
    outcome = (True, "")
    monkeypatch.setattr("backend.services.plugin_bridge.start_for_job",
                        lambda context, stage, *, is_up: starts.append(context) or outcome)
    assert client.post("/api/upscaling/models/download", json={"model": "HAT-L_SRx4"}).status_code == 202
    assert starts == ["upscale"] and len(calls) == 1

    outcome = (False, "automatic start failed: turned off on the Plugins page")
    resp = client.post("/api/upscaling/models/download", json={"model": "HAT-L_SRx4"})
    assert resp.status_code == 503 and len(calls) == 1
    assert "turned off on the Plugins page" in str(resp.get_json()["error"])


def test_a_download_needs_a_model_name(client):
    assert client.post("/api/upscaling/models/download", json={}).status_code == 400


def test_status_is_relayed(client, monkeypatch):
    calls = []
    status = {"is_downloading": True, "status": "downloading", "current_model": "x", "progress": 40,
              "downloaded_mb": 26.0, "total_mb": 64.0}
    _stand_in(monkeypatch, "_proxy_get", (status, 200), calls)
    resp = client.get("/api/upscaling/models/download-status")
    assert resp.status_code == 200
    assert resp.get_json()["data"] == status
    assert calls[0][0] == "/models/download/status"


def test_status_is_idle_when_the_service_is_down(client, monkeypatch):
    """The tracker reads this on every page load; a stopped plugin is not an
    error, and the route never starts it."""
    _stand_in(monkeypatch, "_proxy_get", ({"error": "Upscaling service not running"}, 503))
    monkeypatch.setattr(m, "_start_upscaling_for_job",
                        lambda: pytest.fail("a status read must not start the service"))
    resp = client.get("/api/upscaling/models/download-status")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["is_downloading"] is False
    assert data["status"] == "idle"
    assert data["service_running"] is False


def test_cancel_is_relayed(client, monkeypatch):
    calls = []
    _stand_in(monkeypatch, "_proxy_post", ({"cancelled": True}, 200), calls)
    resp = client.post("/api/upscaling/models/download/cancel")
    assert resp.status_code == 200
    assert resp.get_json()["data"] == {"cancelled": True}
    assert calls[0][0] == "/models/download/cancel"


# ---- the Python packages Face Enhancement runs on install from a press ----
@pytest.fixture
def packages(monkeypatch):
    """The package installer with pip, the thread and Network Access stood in."""
    import subprocess
    import threading

    from backend.services import face_restoration_service as frs
    from backend.utils import network_access as na

    state = {"missing": ["gfpgan", "realesrgan", "basicsr"], "pip": [], "returncode": 0, "stderr": ""}

    def pip(cmd, **kwargs):
        state["pip"].append((cmd, kwargs.get("env", {}).get("PIP_CONSTRAINT")))
        if state["returncode"] == 0:
            state["missing"] = []
        return subprocess.CompletedProcess(cmd, state["returncode"], "", state["stderr"])

    class _InlineThread:
        def __init__(self, target, **kwargs):
            self.target = target

        def start(self):
            self.target()

    def loaded():
        frs.restoration_available = not state["missing"]

    monkeypatch.setattr(frs, "packages_missing", lambda: list(state["missing"]))
    monkeypatch.setattr(subprocess, "run", pip)
    monkeypatch.setattr(threading, "Thread", _InlineThread)
    monkeypatch.setattr(na, "require_mode", lambda *a, **k: None)
    monkeypatch.setattr(frs, "_load_dependencies", loaded)
    monkeypatch.setattr(frs, "restoration_available", False)
    monkeypatch.setattr(frs, "_packages_run", {"is_installing": False, "status": "idle", "error": None})
    return state


def test_package_status_names_what_is_missing(client, packages):
    body = client.get("/api/upscaling/face-enhance/packages/status").get_json()["data"]
    assert body["installed"] is False and body["missing"] == ["gfpgan", "realesrgan", "basicsr"]


def test_package_install_runs_pip_on_the_cv_extra_under_the_constraints(client, packages):
    resp = client.post("/api/upscaling/face-enhance/packages/install")
    assert resp.status_code == 202
    (cmd, constraint), = packages["pip"]
    assert cmd[1:4] == ["-m", "pip", "install"] and cmd[-1].endswith("requirements-cv.txt")
    assert constraint and constraint.endswith("constraints.txt")
    body = client.get("/api/upscaling/face-enhance/packages/status").get_json()["data"]
    assert body["status"] == "completed" and body["installed"] is True and body["error"] is None


def test_package_install_reports_pips_own_reason(client, packages):
    packages["returncode"] = 1
    packages["stderr"] = "ERROR: Failed building wheel for basicsr"
    client.post("/api/upscaling/face-enhance/packages/install")
    body = client.get("/api/upscaling/face-enhance/packages/status").get_json()["data"]
    assert body["status"] == "failed" and "Failed building wheel for basicsr" in body["error"]
    assert body["installed"] is False


def test_package_install_does_nothing_when_they_are_present(client, packages):
    packages["missing"] = []
    resp = client.post("/api/upscaling/face-enhance/packages/install")
    assert resp.status_code == 200 and resp.get_json()["data"]["already_installed"] is True
    assert packages["pip"] == []
