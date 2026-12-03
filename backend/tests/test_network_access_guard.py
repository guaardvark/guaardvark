"""backend/utils/network_access_guard.py: the process-wide socket guard.

No test here opens a connection off this machine: refused targets are refused
before the real call, and allowed non-loopback targets reach a stand-in.
"""

import errno
import socket

import pytest

from backend.utils import network_access as na
from backend.utils import network_access_guard as guard


@pytest.fixture
def mode(monkeypatch):
    monkeypatch.setattr(na, "_host_facts", lambda: {"at": 0, "own": frozenset(), "host_side": ()})
    monkeypatch.setattr(na, "_hosts_entries", lambda: {})
    monkeypatch.setattr(na, "in_docker", lambda: False)
    monkeypatch.setitem(na._infra, "names", frozenset({"redis.example"}))
    monkeypatch.setitem(na._infra, "ips", set())

    def set_mode(value):
        monkeypatch.setenv(na.PIN_ENV, value)
        na.invalidate_cache()

    assert guard.install(force=True)
    yield set_mode
    guard.uninstall()
    na.invalidate_cache()


@pytest.fixture
def reached(mode):
    """Stand-ins for the real connect calls, recording what got through. Put
    back before ``mode`` uninstalls the guard, so the originals are restored."""
    seen = []
    saved = dict(guard._real)
    guard._real.update(
        connect=lambda sock, address: seen.append(address),
        connect_ex=lambda sock, address: seen.append(address) or 0,
        getaddrinfo=lambda host, *a, **k: seen.append(host) or [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.9.9.9", 0))],
    )
    yield seen
    guard._real.update(saved)


def _tcp():
    return socket.socket(socket.AF_INET, socket.SOCK_STREAM)


def test_loopback_always_reaches_a_real_listener(mode):
    mode("off")
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    try:
        client = socket.create_connection(server.getsockname(), timeout=2)
        client.close()
    finally:
        server.close()


def test_unix_sockets_are_never_checked(mode, tmp_path):
    mode("off")
    path = str(tmp_path / "s.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.connect(path)
    finally:
        client.close()
        server.close()


def test_off_refuses_the_local_network(mode, reached):
    mode("off")
    sock = _tcp()
    try:
        with pytest.raises(na.NetworkAccessBlocked) as caught:
            sock.connect(("192.168.1.20", 5000))
        assert caught.value.needed == na.LOCAL and caught.value.mode == na.OFF
        assert isinstance(caught.value, OSError)
        assert sock.connect_ex(("192.168.1.20", 5000)) == errno.ECONNREFUSED
    finally:
        sock.close()
    assert reached == []


def test_local_reaches_the_lan_and_refuses_the_internet(mode, reached):
    mode("local")
    sock = _tcp()
    try:
        sock.connect(("192.168.1.20", 5000))
        with pytest.raises(na.NetworkAccessBlocked) as caught:
            sock.connect(("192.0.2.10", 443))
        assert caught.value.needed == na.INTERNET
        with pytest.raises(na.NetworkAccessBlocked):
            sock.connect(("100.100.1.1", 443))
    finally:
        sock.close()
    assert reached == [("192.168.1.20", 5000)]


def test_internet_lets_everything_through(mode, reached):
    mode("internet")
    sock = _tcp()
    try:
        sock.connect(("192.0.2.10", 443))
    finally:
        sock.close()
    assert reached == [("192.0.2.10", 443)]


def test_name_lookups_follow_the_mode(mode, reached):
    mode("local")
    with pytest.raises(na.NetworkAccessBlocked):
        socket.getaddrinfo("huggingface.co", 443)
    with pytest.raises(na.NetworkAccessBlocked):
        socket.create_connection(("huggingface.co", 443), timeout=1)
    socket.getaddrinfo("printer.local", 631)
    mode("off")
    with pytest.raises(na.NetworkAccessBlocked):
        socket.getaddrinfo("printer.local", 631)
    assert reached == ["printer.local"]


def test_infrastructure_names_and_what_they_resolve_to_always_pass(mode, reached):
    mode("off")
    socket.getaddrinfo("redis.example", 6379)
    sock = _tcp()
    try:
        sock.connect(("10.9.9.9", 6379))
    finally:
        sock.close()
    assert reached == ["redis.example", ("10.9.9.9", 6379)]


def test_uninstall_restores_the_originals(mode):
    assert socket.socket.connect is guard._guarded_connect
    guard.uninstall()
    assert not guard.installed()
    assert socket.socket.connect is not guard._guarded_connect
    assert guard.install(force=True)


def test_the_switch_leaves_it_out(monkeypatch):
    monkeypatch.setenv(guard.DISABLE_ENV, "0")
    assert guard.install() is False
    assert not guard.installed()
