"""Who may reach this install under each Network Access mode, the 409 error
contract, and the routes that change Network Access being protected."""

import ipaddress

import pytest
from flask import Flask

from backend.utils import auth_guard
from backend.utils import network_access as na

LAN_DEVICE = "192.168.1.20"
TAILNET_DEVICE = "100.101.102.103"
INTERNET_DEVICE = "203.0.113.9"


@pytest.fixture
def mode(monkeypatch):
    monkeypatch.setattr(na, "_host_facts", lambda: {"at": 0, "own": frozenset(), "host_side": ()})
    monkeypatch.setattr(na, "in_docker", lambda: False)
    monkeypatch.setattr(auth_guard, "_local_ips_cache", {"127.0.0.1", "::1", "localhost"})
    monkeypatch.delenv(auth_guard.API_KEY_ENV, raising=False)
    monkeypatch.delenv(auth_guard.LEGACY_TRUST_LOCAL_NETWORK_ENV, raising=False)
    monkeypatch.setenv(auth_guard.TRUST_LOCAL_NETWORK_ENV, "")

    def set_mode(value):
        monkeypatch.setenv(na.PIN_ENV, value)
        na.invalidate_cache()

    yield set_mode
    na.invalidate_cache()


@pytest.fixture
def app():
    test_app = Flask(__name__)
    na.init_app(test_app)
    test_app.before_request(auth_guard.check_endpoint_auth)

    @test_app.route("/api/chat")
    def chat():
        return {"ok": True}

    @test_app.route("/api/models/install", methods=["POST"])
    def install():
        na.require("https://huggingface.co/org/model", "model-install")
        return {"ok": True}

    for path in ("/api/settings/network_access", "/api/settings/web_access",
                 "/api/settings/model_code_network", "/api/settings/confine_tool_paths"):
        test_app.add_url_rule(path, path, lambda: {"ok": True}, methods=["GET", "POST"])
    return test_app


def _get(client, address, path="/api/chat", **kwargs):
    return client.get(path, environ_base={"REMOTE_ADDR": address}, **kwargs)


# -- inbound ----------------------------------------------------------------

def test_off_lets_only_this_machine_in(app, mode):
    mode("off")
    client = app.test_client()
    assert _get(client, "127.0.0.1").status_code == 200
    assert _get(client, "::1").status_code == 200
    for address in (LAN_DEVICE, TAILNET_DEVICE, INTERNET_DEVICE):
        response = _get(client, address)
        assert response.status_code == 403
        body = response.get_json()
        assert body["code"] == na.INBOUND_CODE and body["mode"] == "off"
        assert "This machine only" in body["error"]


def test_off_refuses_a_lan_device_through_the_local_proxy(app, mode):
    mode("off")
    response = app.test_client().get("/api/chat", headers={"X-Forwarded-For": LAN_DEVICE},
                                     environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert response.status_code == 403


def test_local_lets_the_lan_in_and_keeps_tailscale_and_the_internet_out(app, mode):
    mode("local")
    client = app.test_client()
    assert _get(client, LAN_DEVICE).status_code == 200
    assert _get(client, "fe80::1").status_code == 200
    assert _get(client, TAILNET_DEVICE).status_code == 403
    response = _get(client, INTERNET_DEVICE)
    assert response.status_code == 403 and response.get_json()["needed"] == "internet"


def test_internet_lets_everyone_reach_the_open_routes(app, mode):
    mode("internet")
    client = app.test_client()
    for address in ("127.0.0.1", LAN_DEVICE, TAILNET_DEVICE, INTERNET_DEVICE):
        assert _get(client, address).status_code == 200


def test_docker_counts_the_compose_network_as_this_machine(app, mode, monkeypatch):
    # The UI's nginx container is the peer; X-Real-IP names the browser.
    monkeypatch.setattr(na, "in_docker", lambda: True)
    monkeypatch.setattr(na, "_host_facts", lambda: {
        "at": 0, "own": frozenset(), "host_side": (ipaddress.IPv4Network("172.18.0.0/16"),)})
    mode("off")
    client = app.test_client()
    host_browser = client.get("/api/chat", headers={"X-Real-IP": "172.18.0.1"},
                              environ_base={"REMOTE_ADDR": "172.18.0.3"})
    assert host_browser.status_code == 200
    lan_browser = client.get("/api/chat", headers={"X-Real-IP": LAN_DEVICE},
                             environ_base={"REMOTE_ADDR": "172.18.0.3"})
    assert lan_browser.status_code == 403
    # A forwarded header from a peer outside the compose network is not believed.
    spoofed = client.get("/api/chat", headers={"X-Real-IP": "172.18.0.1"},
                         environ_base={"REMOTE_ADDR": LAN_DEVICE})
    assert spoofed.status_code == 403


def test_wsl_counts_the_windows_host_as_this_machine(app, mode, monkeypatch):
    monkeypatch.setattr(na, "_host_facts", lambda: {
        "at": 0, "own": frozenset(), "host_side": (ipaddress.IPv4Network("172.27.80.1/32"),)})
    mode("off")
    assert _get(app.test_client(), "172.27.80.1").status_code == 200


def test_socket_io_connect_uses_the_same_rule(mode):
    mode("off")
    app = Flask(__name__)
    with app.test_request_context("/socket.io/", environ_base={"REMOTE_ADDR": LAN_DEVICE}):
        message, needed = na.inbound_refusal()
        assert needed == "local" and "This machine only" in message
    with app.test_request_context("/socket.io/", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        assert na.inbound_refusal() is None


# -- the error contract -----------------------------------------------------

def test_a_route_that_lets_the_refusal_through_answers_409(app, mode):
    mode("off")
    response = app.test_client().post("/api/models/install", environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert response.status_code == 409
    assert response.get_json() == {
        "error": "Network Access is off, so Guaardvark cannot reach huggingface.co to install this "
                 "model. Set Network Access to Internet in Settings to allow it.",
        "code": "network_access_off", "needed": "internet", "purpose": "model-install",
        "mode": "off", "host": "huggingface.co",
    }


# -- the routes that change Network Access are protected --------------------

NETWORK_CONTROL_WRITES = ("/api/settings/network_access", "/api/settings/web_access",
                          "/api/settings/model_code_network")


@pytest.mark.parametrize("path", NETWORK_CONTROL_WRITES)
def test_a_lan_device_cannot_change_network_access_without_the_key(app, mode, path):
    mode("internet")
    response = app.test_client().post(path, json={}, environ_base={"REMOTE_ADDR": LAN_DEVICE})
    assert response.status_code == 403
    assert response.get_json()["code"] == auth_guard.LOCAL_ONLY_CODE


@pytest.mark.parametrize("path", NETWORK_CONTROL_WRITES)
def test_trust_local_network_does_not_open_them(app, mode, monkeypatch, path):
    mode("internet")
    monkeypatch.setenv(auth_guard.TRUST_LOCAL_NETWORK_ENV, "1")
    client = app.test_client()
    response = client.post(path, json={}, environ_base={"REMOTE_ADDR": LAN_DEVICE})
    assert response.status_code == 403
    assert response.get_json()["code"] == auth_guard.NETWORK_CONTROL_CODE
    # Other protected settings stay open to a trusted LAN device.
    assert client.post("/api/settings/confine_tool_paths", json={},
                       environ_base={"REMOTE_ADDR": LAN_DEVICE}).status_code == 200


@pytest.mark.parametrize("path", NETWORK_CONTROL_WRITES)
def test_this_machine_and_the_key_change_them_and_anyone_reads_them(app, mode, monkeypatch, path):
    mode("internet")
    client = app.test_client()
    assert client.post(path, json={}, environ_base={"REMOTE_ADDR": "127.0.0.1"}).status_code == 200
    assert _get(client, LAN_DEVICE, path).status_code == 200
    monkeypatch.setenv(auth_guard.API_KEY_ENV, "install-key")
    assert client.post(path, json={}, headers={"X-API-Key": "install-key"},
                       environ_base={"REMOTE_ADDR": LAN_DEVICE}).status_code == 200


def test_the_trust_routes_are_protected():
    for path in ("/api/auth/trust-local-network", "/api/auth/network-access"):
        assert path.startswith(auth_guard.PROTECTED_PREFIXES)
        assert path.startswith(auth_guard.NETWORK_CONTROL_MUTATION_PREFIXES)
