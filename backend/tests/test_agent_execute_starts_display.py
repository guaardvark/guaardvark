"""POST /api/agent-control/execute brings the agent display up first.

The display starts on demand and is stopped by stop.sh, so after a restart a
screen task used to fail at its first capture. The route now starts it, as the
chat tool does, and refuses with 503 when it cannot.
"""
import os
import sys
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ["GUAARDVARK_MODE"] = "test"


@pytest.fixture
def client():
    from backend.api.agent_control_api import agent_control_bp
    app = Flask(__name__)
    app.register_blueprint(agent_control_bp)
    return app.test_client()


def _post(client, display_up):
    service = MagicMock(is_active=False)
    with patch("backend.utils.agent_display_utils.start_agent_display_if_needed",
               return_value=display_up) as start, \
            patch("backend.services.agent_control_service.get_agent_control_service", return_value=service), \
            patch("backend.services.local_screen_backend.LocalScreenBackend"), \
            patch("threading.Thread") as thread:
        resp = client.post("/api/agent-control/execute", json={"task": "open firefox"})
    return resp, start, thread


def test_execute_starts_the_display_before_the_task(client):
    resp, start, thread = _post(client, display_up=True)
    assert resp.status_code == 200
    start.assert_called_once()
    thread.return_value.start.assert_called_once()


def test_execute_refuses_when_the_display_cannot_start(client):
    resp, start, thread = _post(client, display_up=False)
    assert resp.status_code == 503
    assert "display" in resp.get_json()["error"].lower()
    thread.assert_not_called()


NEED = {"success": False, "code": "display_packages_missing", "error": "needs xvfb",
        "missing_apt_packages": ["xvfb"], "missing_pip_packages": [], "install_method": "pkexec",
        "can_auto_install": True, "manual_command": None}


def test_execute_names_the_missing_packages_instead_of_a_bare_503(client):
    with patch("backend.api.agent_control_api.display_install_need", return_value=NEED):
        resp, _, thread = _post(client, display_up=False)
    assert resp.status_code == 409
    assert resp.get_json()["code"] == "display_packages_missing"
    assert resp.get_json()["missing_apt_packages"] == ["xvfb"]
    thread.assert_not_called()


def test_start_display_names_the_missing_packages_and_runs_no_script(client):
    with patch("backend.utils.agent_display_utils.start_agent_display_if_needed", return_value=False), \
            patch("backend.api.agent_control_api.display_install_need", return_value=NEED), \
            patch("backend.api.agent_control_api._run_display_script") as script:
        resp = client.post("/api/agent-control/start-display")
    assert resp.status_code == 409 and resp.get_json()["code"] == "display_packages_missing"
    script.assert_not_called()


def test_the_need_lists_packages_and_how_they_would_be_installed():
    import backend.api.agent_control_api as api
    with patch.object(api, "_missing_display_packages", return_value=(["xvfb", "x11vnc"], ["mss"])), \
            patch.object(api, "_passwordless_sudo_available", return_value=False), \
            patch.object(api, "_desktop_session_available", return_value=True):
        need = api.display_install_need()
    assert need["code"] == "display_packages_missing" and need["install_method"] == "pkexec"
    assert need["missing_apt_packages"] == ["xvfb", "x11vnc"] and need["missing_pip_packages"] == ["mss"]
    assert need["can_auto_install"] is True and need["manual_command"] is None
    assert "xvfb" in need["error"]

    with patch.object(api, "_missing_display_packages", return_value=(["xvfb"], [])), \
            patch.object(api, "_passwordless_sudo_available", return_value=False), \
            patch.object(api, "_desktop_session_available", return_value=False):
        need = api.display_install_need()
    assert need["can_auto_install"] is False
    assert need["manual_command"].endswith("apt-get install -y xvfb") and need["manual_command"] in need["error"]

    with patch.object(api, "_missing_display_packages", return_value=([], [])):
        assert api.display_install_need() is None
