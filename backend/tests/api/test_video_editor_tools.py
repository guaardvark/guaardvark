"""The programs the Video Editor needs: melt renders, Shotcut opens a project.

The routes say what is on the machine now, refuse a render without melt before
anything is composed, and install either program at a press through the
privileged-apt helper. No package is installed and no service is reached here.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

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
    state["up"] = True
    monkeypatch.setattr(vea, "_service_up", lambda: state["up"])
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


@pytest.mark.parametrize("tool, packages", [("melt", ["frei0r-plugins", "melt"]), ("shotcut", ["shotcut"])])
def test_install_installs_only_its_own_packages(client, machine, tool, packages):
    resp = client.post(f"/api/video-editor/install-{tool}")
    assert resp.status_code == 200 and resp.get_json() == {"success": True, "method": "sudo"}
    assert machine["installs"] == [packages]
    # Already there: nothing is installed again.
    assert client.post(f"/api/video-editor/install-{tool}").get_json() == {"success": True, "already_installed": True}
    assert machine["installs"] == [packages]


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


# ---------- What ./start.sh installs for the same programs -------------------
PKG_INSTALL = Path(__file__).resolve().parents[3] / "scripts" / "lib" / "pkg_install.sh"


def _needs(root, *programs, frei0r=None, env=None):
    """gv_melt_missing on a machine holding only ``programs`` on PATH."""
    bin_dir = root / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in programs:
        (bin_dir / name).write_text("#!/bin/sh\n")
        (bin_dir / name).chmod(0o755)
    if frei0r:
        (root / frei0r).mkdir(parents=True, exist_ok=True)
    out = subprocess.run(["/bin/bash", "-c", f". '{PKG_INSTALL}'; PATH='{bin_dir}'; gv_melt_missing"],
                         capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "GV_ROOT": str(root), **(env or {})})
    assert out.returncode == 0, out.stderr
    return out.stdout.split()


def test_start_installs_what_a_render_lacks(tmp_path):
    fresh, no_effects, ready, fedora, snap = (tmp_path / n for n in ("fresh", "no_effects", "ready", "fedora", "snap"))
    for root in (fresh, no_effects, ready, fedora, snap):
        root.mkdir()
    assert _needs(fresh) == ["melt", "frei0r-plugins"]
    assert _needs(no_effects, "melt") == ["frei0r-plugins"]
    assert _needs(ready, "melt", frei0r="usr/lib/x86_64-linux-gnu/frei0r-1") == []
    # Fedora's melt is called mlt-melt.
    assert _needs(fedora, "mlt-melt", frei0r="usr/lib64/frei0r-1") == []
    # Shotcut's snap has its own melt and effects, and a melt someone named is used as it is.
    shotcut = snap / "snap/shotcut/current"
    shotcut.mkdir(parents=True)
    (shotcut / "melt").write_text("#!/bin/sh\n")
    (shotcut / "melt").chmod(0o755)
    assert _needs(snap) == []
    assert _needs(fresh, env={"VIDEO_EDITOR_MELT_PATH": "/opt/melt"}) == []


def test_fedora_names_the_melt_package_mlt():
    out = subprocess.run(["bash", "-c", f". '{PKG_INSTALL}'; gv_dnf_names melt frei0r-plugins"],
                         capture_output=True, text=True, check=True)
    assert out.stdout == "mlt frei0r-plugins"


def test_a_melt_with_fedora_s_name_is_found(monkeypatch):
    from backend.services.varkvid import render
    for key in ("VIDEO_EDITOR_MELT_PATH", "MELT_PATH"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(render.shutil, "which", lambda name: "/usr/bin/mlt-melt" if name == "mlt-melt" else None)
    assert render.resolve_melt() == "/usr/bin/mlt-melt"



@pytest.fixture
def stopped(machine, monkeypatch, tmp_path):
    """The editor service is stopped and its packages are installed. ``starts``
    records each start asked for; a start brings the service up unless
    ``start_error`` is set."""
    machine.update(up=False, starts=[], start_error=None)
    python = tmp_path / "python"
    python.write_text("")
    monkeypatch.setattr(vea, "_PLUGIN_VENV_PYTHON", python)
    monkeypatch.delenv("GUAARDVARK_JOB_SERVICE_START", raising=False)

    def start(route):
        machine["starts"].append(route)
        machine["up"] = machine["start_error"] is None
        return {"success": machine["up"], "error": machine["start_error"]}
    monkeypatch.setattr("backend.services.plugin_bridge.start_route_plugins", start)
    return machine


PLAN = {"bin_clips": [{"clip_id": "a", "source_path": "/x/a.mp4"}], "song_path": "/x/song.mp3"}


def test_a_press_starts_the_stopped_service_then_carries_on(client, stopped):
    resp = client.post("/api/video-editor/plan", json=PLAN)
    assert resp.status_code == 200
    assert stopped["starts"] == ["/video-editor"] and stopped["posted"] == ["/plan"]


def test_a_running_service_is_not_started_again(client, stopped):
    stopped["up"] = True
    assert client.post("/api/video-editor/plan", json=PLAN).status_code == 200
    assert stopped["starts"] == []


def test_a_start_that_fails_says_why_and_forwards_nothing(client, stopped):
    stopped["start_error"] = "could not start 'video_editor': Start script failed: noise\nError: setup_venv.sh failed"
    resp = client.post("/api/video-editor/shotcut/compose-arrangement", json={"render_mp4": False})
    assert resp.status_code == 503
    assert resp.get_json()["error"] == "The Video Editor service could not be started: setup_venv.sh failed"
    assert stopped["posted"] == []


def test_missing_packages_with_network_access_off_get_the_network_refusal(client, stopped, monkeypatch, tmp_path):
    from backend.utils import network_access as na
    monkeypatch.setattr(vea, "_PLUGIN_VENV_PYTHON", tmp_path / "absent")

    def refuse(needed, purpose="", action=None, host=""):
        raise na.NetworkAccessBlocked(purpose, host, na.OFF, needed, na.blocked_message(host, na.OFF, needed, purpose, action))
    monkeypatch.setattr("backend.utils.network_access.require_mode", refuse)
    resp = client.post("/api/video-editor/plan", json=PLAN)
    body = resp.get_json()
    assert resp.status_code == 409 and body["code"] == na.CODE and body["needed"] == "internet"
    assert "install the Video Editor's packages" in body["error"]
    assert stopped["starts"] == [] and stopped["posted"] == []


def test_the_switch_that_keeps_services_stopped_is_obeyed(client, stopped, monkeypatch):
    monkeypatch.setenv("GUAARDVARK_JOB_SERVICE_START", "0")
    resp = client.post("/api/video-editor/plan", json=PLAN)
    assert resp.status_code == 503 and "GUAARDVARK_JOB_SERVICE_START" in resp.get_json()["error"]
    assert stopped["starts"] == []


def test_the_routes_a_page_polls_never_start_the_service(client, stopped, monkeypatch):
    monkeypatch.setattr(vea, "_proxy_get", lambda path, timeout=10: ({"error": "Video Editor service not running"}, 503))
    for path in ("/health", "/status", "/recipes", "/jobs"):
        assert client.get(f"/api/video-editor{path}").status_code == 503
    assert stopped["starts"] == []
