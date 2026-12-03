"""Refuse the sockets Network Access does not allow, in this Python process.

:func:`install` wraps ``socket.socket.connect``, ``connect_ex`` and
``sendto``, and ``socket.getaddrinfo``, ``gethostbyname``,
``gethostbyname_ex`` and ``gethostbyaddr``. ``socket.create_connection``,
requests, urllib3, httpx, aiohttp and asyncio all go through those, so they
fail with :class:`~backend.utils.network_access.NetworkAccessBlocked` (an
OSError, ECONNREFUSED). Loopback, unix sockets, this machine's own addresses
and the database and broker hosts always pass, before the mode is even read.

This is the backstop behind the call-site gates, not a replacement for them.
It does not see:

- child processes (pip, git, curl, npm, apt, ollama pulls, plugin scripts,
  ComfyUI, Firefox, tailscaled): gate them before launching;
- native clients that open sockets in C, Rust or Go inside this process (the
  primp client web search uses, gRPC): gate the call that uses them;
- name lookups made inside C code (a native ``connect`` to a name).

The backend installs it from ``create_app`` and each Celery worker at
``celeryd_init``; ``GUAARDVARK_NETWORK_GUARD=0`` leaves it out.
"""

from __future__ import annotations

import errno
import logging
import os
import socket
import threading
import time
from typing import Optional

from backend.utils import network_access as na

logger = logging.getLogger(__name__)

DISABLE_ENV = "GUAARDVARK_NETWORK_GUARD"

_lock = threading.Lock()
_real: dict = {}
_ALWAYS = frozenset({"127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1", "0.0.0.0", "::", ""})
_INET = (socket.AF_INET, socket.AF_INET6)
_last_logged: dict = {}


def installed() -> bool:
    return bool(_real)


def _log_refusal(host: str, mode: str, needed: str, via: str) -> None:
    now = time.monotonic()
    if now - _last_logged.get(host, -1e9) > 60:
        _last_logged[host] = now
        logger.warning("network access: refused %s to %s (mode %s, needs %s)", via, host, mode, needed)


def _refusal(host: str, via: str) -> Optional[na.NetworkAccessBlocked]:
    if host in _ALWAYS:
        return None
    needed = na.needed_mode(host)
    if needed == na.OFF:
        return None
    mode = na.get_mode()
    if na.allows(mode, needed):
        return None
    _log_refusal(host, mode, needed, via)
    return na.NetworkAccessBlocked("connection", host, mode, needed)


def _address_host(sock, address) -> Optional[str]:
    if getattr(sock, "family", None) not in _INET:
        return None
    if isinstance(address, (tuple, list)) and address:
        host = address[0]
        if isinstance(host, bytes):
            host = host.decode("ascii", "replace")
        return str(host)
    return None


def _guarded_connect(self, address):
    host = _address_host(self, address)
    if host is not None:
        blocked = _refusal(host, "connect")
        if blocked is not None:
            raise blocked
    return _real["connect"](self, address)


def _guarded_connect_ex(self, address):
    host = _address_host(self, address)
    if host is not None and _refusal(host, "connect") is not None:
        return errno.ECONNREFUSED
    return _real["connect_ex"](self, address)


def _guarded_sendto(self, data, *args):
    host = _address_host(self, args[-1]) if args else None
    if host is not None:
        blocked = _refusal(host, "sendto")
        if blocked is not None:
            raise blocked
    return _real["sendto"](self, data, *args)


def _name(host) -> Optional[str]:
    if host is None:
        return None
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    return str(host)


def _guarded_getaddrinfo(host, *args, **kwargs):
    name = _name(host)
    if name is not None:
        blocked = _refusal(name.lower().strip("[]"), "name lookup")
        if blocked is not None:
            raise blocked
    results = _real["getaddrinfo"](host, *args, **kwargs)
    if name:
        na.note_resolved(name, (r[4][0] for r in results if r and len(r) > 4 and r[4]))
    return results


def _guarded_gethostbyname(host):
    name = _name(host) or ""
    blocked = _refusal(name.lower(), "name lookup")
    if blocked is not None:
        raise blocked
    result = _real["gethostbyname"](host)
    na.note_resolved(name, [result])
    return result


def _guarded_gethostbyname_ex(host):
    name = _name(host) or ""
    blocked = _refusal(name.lower(), "name lookup")
    if blocked is not None:
        raise blocked
    result = _real["gethostbyname_ex"](host)
    na.note_resolved(name, result[2])
    return result


def _guarded_gethostbyaddr(host):
    # A reverse lookup asks the DNS server, so anything but this machine needs
    # at least the local network.
    name = (_name(host) or "").lower()
    if name not in _ALWAYS and na.needed_mode(name) != na.OFF:
        mode = na.get_mode()
        needed = na.INTERNET if na.needed_mode(name) == na.INTERNET else na.LOCAL
        if not na.allows(mode, needed):
            _log_refusal(name, mode, needed, "reverse lookup")
            raise na.NetworkAccessBlocked("connection", name, mode, needed)
    return _real["gethostbyaddr"](host)


_PATCHES = (
    (socket.socket, "connect", _guarded_connect),
    (socket.socket, "connect_ex", _guarded_connect_ex),
    (socket.socket, "sendto", _guarded_sendto),
    (socket, "getaddrinfo", _guarded_getaddrinfo),
    (socket, "gethostbyname", _guarded_gethostbyname),
    (socket, "gethostbyname_ex", _guarded_gethostbyname_ex),
    (socket, "gethostbyaddr", _guarded_gethostbyaddr),
)


def install(force: bool = False) -> bool:
    """Put the guard in place for this process; True when it is in place.

    Idempotent. Skipped when GUAARDVARK_NETWORK_GUARD is 0/false/off, unless
    ``force`` (tests).
    """
    if not force and (os.environ.get(DISABLE_ENV) or "").strip().lower() in ("0", "false", "no", "off"):
        logger.warning("network access: the process guard is switched off (%s)", DISABLE_ENV)
        return False
    with _lock:
        if _real:
            return True
        for owner, attr, wrapper in _PATCHES:
            _real[attr] = getattr(owner, attr)
            setattr(owner, attr, wrapper)
    logger.info("network access: process guard installed (pid %s)", os.getpid())
    return True


def uninstall() -> None:
    """Put the original functions back (tests)."""
    with _lock:
        for owner, attr, _wrapper in _PATCHES:
            if attr in _real:
                setattr(owner, attr, _real.pop(attr))
