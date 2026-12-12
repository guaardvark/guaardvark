"""/api/remote-access/status: who is told where the pairing page is."""
import flask
import pytest

from backend.api import remote_access_api as module


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(module, "_service_page_url", lambda: "http://127.0.0.2:8212/")
    app = flask.Flask(__name__)
    app.register_blueprint(module.remote_access_bp)
    return app.test_client()


def _status(client, peer, headers=None):
    r = client.get("/api/remote-access/status", environ_base={"REMOTE_ADDR": peer}, headers=headers or {})
    assert r.status_code == 200
    body = r.get_json()
    return body.get("data", body)


def test_a_browser_on_the_machine_gets_the_page_address(client):
    data = _status(client, "127.0.0.1")
    assert data["at_machine"] is True and data["page_url"] == "http://127.0.0.2:8212/" and data["running"] is True


@pytest.mark.parametrize("peer", ["10.42.0.7", "192.168.1.50", "100.64.0.9", "8.8.8.8"])
def test_another_device_does_not(client, peer):
    data = _status(client, peer)
    assert data["at_machine"] is False and "page_url" not in data and "running" not in data


def test_a_device_behind_the_local_web_proxy_does_not(client):
    """The web UI's own proxy connects from loopback and names the real device in X-Forwarded-For."""
    data = _status(client, "127.0.0.1", {"X-Forwarded-For": "10.42.0.7"})
    assert data["at_machine"] is False and "page_url" not in data


def test_a_paired_phone_does_not(client):
    """Should the proxy's own block ever be bypassed, its marker still gives the phone away."""
    data = _status(client, "127.0.0.1", {"X-Guaardvark-Phone": "abc123"})
    assert data["at_machine"] is False and "page_url" not in data


def test_a_tailnet_device_handed_to_loopback_does_not(client, monkeypatch):
    """A userspace tailscaled forwards tailnet devices to 127.0.0.1; the host they addressed gives them away."""
    monkeypatch.setenv("GUAARDVARK_LOOPBACK_HOST_CHECK", "1")
    data = _status(client, "127.0.0.1", {"Host": "100.101.102.103:5000"})
    assert data["at_machine"] is False and "page_url" not in data
