"""The programs the Video Editor needs: melt renders, Shotcut opens a project.

The routes say what is on the machine now, refuse a render without melt before
anything is composed, and install either program at a press through the
privileged-apt helper. No package is installed and no service is reached here.
"""
from __future__ import annotations

import pytest
from flask import Flask

from backend.api import video_editor_api as vea


@pytest.fixture
def machine(monkeypatch):
    """A Linux machine with apt and Network Access on. ``melt`` and ``shotcut``
    say what is installed; ``result`` is what the privileged install returns,
    and a successful one puts the package on the machine. ``posted`` records
    what reached the editor service."""
    state = {"melt": False, "shotcut": False, "installs": [], "posted": [],
             "result": {"ok": True, "method": "sudo", "returncode": 0, "stderr": ""}}
    monkeypatch.setattr(vea, "_melt_found", lambda: state["melt"])
    monkeypatch.setattr(vea, "_shotcut_found", lambda: state["shotcut"])
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr("backend.utils.network_access.require_mode", lambda *a, **k: None)

    def run(packages, *, allowed, **kw):
        assert set(packages) <= allowed
        state["installs"].append(list(packages))
        for package in packages:
            state[package] = bool(state["result"]["ok"])
        return state["result"]
    monkeypatch.setattr("backend.utils.privileged_apt.run_privileged_apt", run)

    def post(path, payload, timeout):
        state["posted"].append(path)
        return {"rendered_mp4": "/x/cut.mp4"}, 200
    monkeypatch.setattr(vea, "_proxy_post", post)
    return state


@pytest.fixture
def client(machine):
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(vea.video_editor_bp)
    return app.test_client()


def test_tools_says_what_is_on_the_machine_now(client, machine):
    assert client.get("/api/video-editor/tools").get_json() == {
        "success": True, "melt": {"found": False}, "shotcut": {"found": False}}
    machine["melt"] = True
    assert client.get("/api/video-editor/tools").get_json()["melt"] == {"found": True}


@pytest.mark.parametrize("path", ["/shotcut/compose-arrangement", "/shotcut/compose", "/beat-sync/render"])
def test_a_render_without_melt_is_refused_before_the_editor_service_is_asked(client, machine, path):
    resp = client.post(f"/api/video-editor{path}", json={"render_mp4": True})
    body = resp.get_json()
    assert resp.status_code == 409 and body["missing"] == "melt"
    assert body["error"].startswith("The video is rendered with melt, which is not installed on this machine.")
    assert "sudo apt-get install -y melt" in body["error"]
    assert machine["posted"] == []
    # A project written without a render needs no melt, and with melt the render goes through.
    assert client.post(f"/api/video-editor{path}", json={"render_mp4": False}).status_code == 200
    machine["melt"] = True
    assert client.post(f"/api/video-editor{path}", json={"render_mp4": True}).status_code == 200
    assert machine["posted"] == [path, path]


@pytest.mark.parametrize("tool, package", [("melt", "melt"), ("shotcut", "shotcut")])
def test_install_installs_only_its_own_package(client, machine, tool, package):
    resp = client.post(f"/api/video-editor/install-{tool}")
    assert resp.status_code == 200 and resp.get_json() == {"success": True, "method": "sudo"}
    assert machine["installs"] == [[package]]
    # Already there: nothing is installed again.
    assert client.post(f"/api/video-editor/install-{tool}").get_json() == {"success": True, "already_installed": True}
    assert machine["installs"] == [[package]]


def test_install_shotcut_without_a_way_to_ask_for_the_password_gives_the_command(client, machine):
    machine["result"] = {"ok": False, "method": "none", "returncode": None, "stderr": ""}
    resp = client.post("/api/video-editor/install-shotcut")
    body = resp.get_json()
    assert resp.status_code == 409 and body["needs_manual_install"] is True
    assert body["manual_command"] == "sudo apt-get update && sudo apt-get install -y shotcut"
    assert body["error"].startswith("Installing Shotcut needs an administrator password")


def test_install_shotcut_reports_a_dismissed_prompt_and_apt_s_own_error(client, machine):
    machine["result"] = {"ok": False, "method": "pkexec", "returncode": 126, "stderr": ""}
    resp = client.post("/api/video-editor/install-shotcut")
    assert resp.status_code == 403 and "Press Install Shotcut again" in resp.get_json()["error"]
    machine["result"] = {"ok": False, "method": "sudo", "returncode": 100, "stderr": "E: Unable to locate package shotcut"}
    resp = client.post("/api/video-editor/install-shotcut")
    assert resp.status_code == 500 and "Unable to locate package shotcut" in resp.get_json()["error"]


def test_install_off_apt_says_what_to_run(client, machine, monkeypatch):
    monkeypatch.setattr("sys.platform", "darwin")
    body = client.post("/api/video-editor/install-shotcut").get_json()
    assert body["manual_command"] == "brew install --cask shotcut" and machine["installs"] == []
    assert client.post("/api/video-editor/install-melt").get_json()["manual_command"] == "brew install mlt"


def test_a_refusal_for_want_of_shotcut_is_marked_for_the_page(client, machine, monkeypatch):
    sentence = "Shotcut is not installed on this machine, so the project cannot be opened in it."
    monkeypatch.setattr(vea, "_proxy_post", lambda path, payload, timeout: (
        {"detail": {"message": sentence, "missing": "shotcut"}, "error": sentence, "message": sentence}, 409))
    resp = client.post("/api/video-editor/open-in-shotcut", json={"mlt_path": "cut.mlt"})
    assert resp.status_code == 409
    assert resp.get_json()["missing"] == "shotcut" and resp.get_json()["error"] == sentence
    # Another refusal (the window closed at once) is not an install matter.
    monkeypatch.setattr(vea, "_proxy_post", lambda path, payload, timeout: (
        {"detail": {"message": "closed"}, "error": "closed"}, 409))
    assert "missing" not in client.post("/api/video-editor/open-in-shotcut", json={"mlt_path": "cut.mlt"}).get_json()


def test_shotcut_is_read_from_the_running_editor_service_else_from_path(monkeypatch):
    monkeypatch.setattr(vea, "_proxy_get", lambda path: ({"prereqs": {"shotcut": {"found": True}}}, 200))
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert vea._shotcut_found() is True
    monkeypatch.setattr(vea, "_proxy_get", lambda path: ({"error": "Video Editor service not running"}, 503))
    assert vea._shotcut_found() is False
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/shotcut")
    assert vea._shotcut_found() is True
