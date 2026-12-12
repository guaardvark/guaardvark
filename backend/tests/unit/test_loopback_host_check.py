"""A tailnet device that a userspace tailscaled hands to 127.0.0.1 is not this machine.

tailscaled in userspace-networking mode forwards a tailnet device's connection
to any port on the machine to 127.0.0.1:<port>, so the backend and the Vite
proxy see it as loopback. While such a forwarder runs, loopback counts as this
machine only when the request addressed one of the machine's own local names.
"""
import pytest
from flask import Flask

from backend.utils import auth_guard, network_access

LOOPBACK = {"REMOTE_ADDR": "127.0.0.1"}


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(auth_guard, "_local_ips_cache", {"127.0.0.1", "::1", "localhost", "192.168.1.111"})
    monkeypatch.setattr(auth_guard.socket, "gethostname", lambda: "boxname")
    monkeypatch.setenv(auth_guard.LOOPBACK_HOST_CHECK_ENV, "1")
    return Flask(__name__)


def _ask(app, headers, environ=LOOPBACK):
    with app.test_request_context("/api/auth/status", headers=headers, environ_base=environ):
        return (auth_guard.request_is_from_this_machine(), auth_guard.request_is_from_local_network(),
                auth_guard.loopback_request_forwarded())


@pytest.mark.parametrize("host", ["localhost:5000", "127.0.0.1:5000", "[::1]:5000", "app.localhost:5173",
                                  "192.168.1.111:5173", "boxname.local:5173", "LOCALHOST"])
def test_a_local_name_from_loopback_is_this_machine(app, host):
    assert _ask(app, {"Host": host}) == (True, True, False)


@pytest.mark.parametrize("host", ["100.101.102.103:5000", "[fd7a:115c:a1e0::1234]:5000",
                                  "boxname.tail1234.ts.net", "boxname:5173", "evil.example", "0.0.0.0:5000"])
def test_any_other_host_from_loopback_is_a_forwarded_device(app, host):
    assert _ask(app, {"Host": host}) == (False, False, True)


def test_the_vite_proxy_passes_the_browsers_host_on(app):
    """Vite rewrites Host to the backend's (changeOrigin) and keeps the browser's in X-Forwarded-Host."""
    at_machine = {"Host": "127.0.0.1:5000", "X-Forwarded-For": "127.0.0.1", "X-Forwarded-Host": "localhost:5173"}
    from_tailnet = {"Host": "127.0.0.1:5000", "X-Forwarded-For": "127.0.0.1", "X-Forwarded-Host": "100.101.102.103:5173"}
    assert _ask(app, at_machine)[0] is True
    assert _ask(app, from_tailnet)[0] is False


def test_a_lan_device_is_unchanged(app):
    """Not loopback at all: the Host check never applies."""
    assert _ask(app, {"Host": "192.168.1.111:5000"}, {"REMOTE_ADDR": "192.168.1.50"}) == (False, True, False)


def test_auto_follows_the_forwarder(app, monkeypatch):
    monkeypatch.delenv(auth_guard.LOOPBACK_HOST_CHECK_ENV)
    monkeypatch.setattr(auth_guard, "_userspace_tailscaled_running", lambda: False)
    assert _ask(app, {"Host": "100.101.102.103:5000"})[0] is True
    monkeypatch.setattr(auth_guard, "_userspace_tailscaled_running", lambda: True)
    assert _ask(app, {"Host": "100.101.102.103:5000"})[0] is False


def test_off_keeps_the_old_answer(app, monkeypatch):
    monkeypatch.setenv(auth_guard.LOOPBACK_HOST_CHECK_ENV, "0")
    assert _ask(app, {"Host": "100.101.102.103:5000"})[0] is True


def test_this_machine_only_refuses_a_forwarded_device(app, monkeypatch):
    monkeypatch.setattr(network_access, "get_mode", lambda: network_access.OFF)
    with app.test_request_context("/api/files/browse", headers={"Host": "localhost:5000"}, environ_base=LOOPBACK):
        assert network_access.inbound_refusal() is None
    with app.test_request_context("/api/files/browse", headers={"Host": "100.101.102.103:5000"}, environ_base=LOOPBACK):
        refusal = network_access.inbound_refusal()
        assert refusal is not None and refusal[1] == network_access.INTERNET
