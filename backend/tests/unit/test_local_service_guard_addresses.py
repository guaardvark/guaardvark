"""The root conftest's service guard knows every spelling of "this machine".

A service that listens on every interface answers on all of 127.0.0.0/8, on
each interface address and under the machine's own name, so a unit test that
reaches a service port through any of them is refused like one that names
127.0.0.1. No socket is opened here: the guard's decision is asked directly.
"""
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
PORT = 8188  # ComfyUI's stock port, always in LOCAL_SERVICE_PORTS


@pytest.fixture
def guard(monkeypatch):
    path = REPO_ROOT / "conftest.py"
    for mod in list(sys.modules.values()):
        file = getattr(mod, "__file__", None)
        if file and Path(file).resolve() == path:
            monkeypatch.setattr(mod._SERVICE_GATE, "allowed", False)
            return mod
    raise AssertionError("the root conftest is not loaded")


@pytest.mark.parametrize("host", [
    "127.0.0.1", "127.0.1.1", "127.8.9.10", "localhost", "LOCALHOST", "localhost.", "api.localhost",
    "localhost.localdomain", "ip6-localhost", "::1", "0.0.0.0", "::", "::ffff:127.0.0.1",
    "::ffff:127.0.1.1", "::ffff:7f00:1", b"127.0.0.1", "",
])
def test_every_loopback_spelling_is_this_machine(guard, host):
    assert guard._refused_service((host, PORT)) == "ComfyUI"
    assert guard._refused_service((host, PORT, 0, 0)) == "ComfyUI"      # an IPv6 socket address


def test_the_machines_own_name_and_interface_addresses_are_this_machine(guard, monkeypatch):
    monkeypatch.setattr(guard, "_OWN_HOSTS", frozenset({"workstation", "192.0.2.44", "2001:db8::44"}))
    for host in ("workstation", "Workstation", "192.0.2.44", "::ffff:192.0.2.44", "2001:db8::44",
                 "2001:DB8:0::44", "2001:db8::44%eth0"):
        assert guard._refused_service((host, PORT)) == "ComfyUI", host


def test_this_machines_names_are_read_without_a_lookup(guard):
    import socket

    name = socket.gethostname().lower()
    assert name in guard._OWN_HOSTS and name.split(".", 1)[0] in guard._OWN_HOSTS


@pytest.mark.parametrize("host", ["192.0.2.10", "198.51.100.7", "2001:db8::1", "ollama.example",
                                  "localhost.attacker.example", "127.0.0.1.attacker.example"])
def test_another_machine_is_not(guard, host):
    assert guard._refused_service((host, PORT)) is None


def test_a_port_that_is_no_service_is_never_refused(guard):
    free = next(port for port in range(40000, 41000) if port not in guard.LOCAL_SERVICE_PORTS)
    for host in ("127.0.0.1", "127.0.1.1", "localhost"):
        assert guard._refused_service((host, free)) is None
