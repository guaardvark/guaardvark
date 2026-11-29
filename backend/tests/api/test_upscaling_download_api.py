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
def client():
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
