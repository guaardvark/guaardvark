"""The agent browser's request gate follows Network Access for local addresses.

The browser is a child process, so the socket guard does not see what it
opens; the gate in front of every request is what holds it to the mode. No
browser is started here: the gate's decision is asked directly.
"""
import asyncio

import pytest

from backend.services.browser_automation_service import BrowserAutomationService
from backend.utils import network_access as na


@pytest.fixture
def gate(monkeypatch):
    monkeypatch.setattr(na, "_host_facts", lambda: {"at": 0, "own": frozenset(), "host_side": ()})
    monkeypatch.setattr(na, "_hosts_entries", lambda: {})
    monkeypatch.setattr(na, "in_docker", lambda: False)
    service = object.__new__(BrowserAutomationService)
    service._app = None
    service._web_checked_at = 0.0
    service._web_allowed = False

    def allows(mode, url, method="GET", web=False):
        monkeypatch.setenv(na.PIN_ENV, mode)
        na.invalidate_cache()
        monkeypatch.setattr(service, "_outside_allowed", lambda: web)
        return asyncio.run(service._allows(url, method))

    yield allows
    na.invalidate_cache()


@pytest.mark.parametrize("mode", [na.OFF, na.LOCAL, na.INTERNET])
def test_this_machine_is_always_reachable(gate, mode):
    for url in ("http://localhost:5173/", "http://127.0.0.1:8188/view", "http://[::1]:5000/api/health",
                "http://app.localhost/"):
        assert gate(mode, url) is True, url


def test_a_device_on_the_local_network_needs_local_network(gate):
    for url in ("http://192.168.1.20/", "http://10.0.0.5:8080/admin", "http://169.254.10.10/", "ws://172.16.4.4/"):
        assert gate(na.OFF, url) is False, url
        assert gate(na.LOCAL, url) is True, url
        assert gate(na.INTERNET, url) is True, url


def test_a_tailnet_address_needs_internet(gate):
    assert gate(na.OFF, "http://100.64.0.7/") is False
    assert gate(na.LOCAL, "http://100.64.0.7/") is False
    assert gate(na.INTERNET, "http://100.64.0.7/") is True


def test_an_outside_site_still_follows_web_access(gate):
    assert gate(na.INTERNET, "https://pages.example/", web=False) is False
    assert gate(na.INTERNET, "https://pages.example/", web=True) is True


def test_a_write_to_this_installs_own_api_is_refused_in_every_mode(gate):
    assert gate(na.INTERNET, "http://localhost:5000/api/settings", method="POST", web=True) is False


def test_the_tool_names_the_reason_before_a_page_loads(gate, monkeypatch):
    from backend.tools import browser_tools

    def reason(mode, url):
        monkeypatch.setenv(na.PIN_ENV, mode)
        na.invalidate_cache()
        return browser_tools._outside_refusal(url)

    assert reason(na.OFF, "http://localhost:5173/") is None
    refusal = reason(na.OFF, "http://192.168.1.20/admin")
    assert "Network Access is off" in refusal and "192.168.1.20" in refusal and "Local network" in refusal
    assert reason(na.LOCAL, "http://192.168.1.20/admin") is None
    assert "Internet" in reason(na.LOCAL, "http://100.64.0.7/")


def test_a_mode_that_cannot_be_read_refuses(gate, monkeypatch):
    def unreadable(host, purpose="", action=None):
        raise RuntimeError("database gone")

    monkeypatch.setattr(na, "check", unreadable)
    assert gate(na.INTERNET, "http://192.168.1.20/") is False
