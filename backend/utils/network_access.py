"""Network Access: what this install may reach, and who may reach it.

One setting with three positions, the same answer for both directions:

- ``off``: this machine only. Nothing leaves it and no other device gets in;
  loopback, unix sockets and this machine's own addresses still work.
- ``local``: devices on the local network (RFC 1918, link-local, IPv6 ULA,
  ``.local`` names) in and out, nothing on the internet.
- ``internet``: everything.

Tailscale (the shared 100.64/10 range, MagicDNS names under ts.net) counts as
the internet: it needs the internet to work. A name is classified by its suffix or by the hosts file,
never by a DNS lookup, since the lookup itself would leave the machine; a name
this module cannot place needs ``internet``.

The position is the ``settings`` row ``network_access_mode``, read through its
own database connection so Flask, Celery workers and scripts agree (each
process keeps it for CACHE_SECONDS; a change made here applies at once).
``GUAARDVARK_NETWORK_ACCESS_MODE`` in the environment pins it instead, and
Settings cannot change it then. ``python -m backend.utils.network_access``
prints it for shell scripts.

Sub-options: web search (``allow_web_search``) and "code it runs"
(``model_code_network``) count only in ``internet``; Trust local network
(``GUAARDVARK_TRUST_LOCAL_NETWORK`` in .env, see auth_guard) counts in
``local`` and ``internet``. Their stored values are kept across mode changes.

A path that would reach out calls :func:`require` first. A refusal raises
:class:`NetworkAccessBlocked`, which Flask turns into HTTP 409 with
``{"error", "code": "network_access_off", "needed", "purpose", "mode", "host"}``
(:func:`init_app`). The process guard in ``network_access_guard`` refuses the
sockets that slip past; it cannot see child processes or native clients.
"""

from __future__ import annotations

import errno
import ipaddress
import logging
import os
import re
import socket
import struct
import threading
import time
from datetime import datetime, timezone
from typing import Dict, FrozenSet, Iterable, List, Literal, Optional, Set, Tuple

logger = logging.getLogger(__name__)

Mode = Literal["off", "local", "internet"]

OFF: Mode = "off"
LOCAL: Mode = "local"
INTERNET: Mode = "internet"
MODES: Tuple[str, ...] = (OFF, LOCAL, INTERNET)
_RANK = {OFF: 0, LOCAL: 1, INTERNET: 2}
LABELS = {OFF: "This machine only", LOCAL: "Local network", INTERNET: "Internet"}

SETTING_KEY = "network_access_mode"
# How the first value was chosen ("fresh-install" or "existing-install") and when.
ORIGIN_KEY = "network_access_mode_origin"
WEB_SEARCH_KEY = "allow_web_search"
MODEL_CODE_NETWORK_KEY = "model_code_network"
PIN_ENV = "GUAARDVARK_NETWORK_ACCESS_MODE"

CODE = "network_access_off"
HTTP_STATUS = 409
INBOUND_CODE = "network_access_device_refused"
INBOUND_HTTP_STATUS = 403

CACHE_SECONDS = 3.0
_HOST_FACTS_SECONDS = 30.0

# Short phrases for the refusal sentence, keyed by the purpose a call site names.
PURPOSE_ACTIONS: Dict[str, str] = {
    "model-install": "install this model",
    "model-lookup": "look up this model",
    "package-install": "install packages",
    "plugin-install": "install this plugin",
    "update-check": "check for updates",
    "update-apply": "install the update",
    "claude-advisor": "ask Claude",
    "web-search": "search the web",
    "web-fetch": "read that page",
    "browser": "open that page",
    "interconnector": "reach your other machines",
    "remote-access": "open Remote Access",
    "publish": "publish this post",
    "outreach": "reach that site",
    "mcp-server": "connect to that MCP server",
    "wordpress": "reach that WordPress site",
    "website-crawl": "crawl that website",
    "indexing": "send pages to Google",
    "discord": "connect to Discord",
    "install-count": "count this install",
}


class NetworkAccessBlocked(ConnectionRefusedError):
    """A connection Network Access does not allow.

    An OSError (ECONNREFUSED), so HTTP libraries and socket code fail the way
    they fail for a refused connection. ``str()`` is the plain sentence.
    """

    code = CODE

    def __init__(self, purpose: str = "", host: str = "", mode: str = OFF,
                 needed: str = INTERNET, message: Optional[str] = None):
        self.purpose = purpose or ""
        self.host = host or ""
        self.mode = mode
        self.needed = needed
        self.message = message or blocked_message(self.host, mode, needed, self.purpose)
        super().__init__(errno.ECONNREFUSED, self.message)

    def __str__(self) -> str:
        return self.message

    def __reduce__(self):
        return (self.__class__, (self.purpose, self.host, self.mode, self.needed, self.message))

    def to_dict(self) -> dict:
        return {
            "error": self.message,
            "code": self.code,
            "needed": self.needed,
            "purpose": self.purpose,
            "mode": self.mode,
            "host": self.host,
        }


class NetworkAccessNotManageable(Exception):
    """The mode cannot be changed from here (pinned in the environment)."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


PINNED_NOTE = (
    "Network Access is set by GUAARDVARK_NETWORK_ACCESS_MODE in the environment "
    "Guaardvark was started with. Change it there, then restart Guaardvark."
)


def blocked_message(host: str, mode: str, needed: str, purpose: str = "",
                    action: Optional[str] = None) -> str:
    """The sentence a person reads when ``host`` is refused."""
    action = action or PURPOSE_ACTIONS.get(purpose or "")
    if host:
        target = host + (" on the internet" if mode == LOCAL else "")
    else:
        target = "the internet" if needed == INTERNET else "your local network"
    head = "Network Access is off" if mode == OFF else "Network Access is set to Local network"
    sentence = f"{head}, so Guaardvark cannot reach {target}"
    if action:
        sentence += f" to {action}"
    return f"{sentence}. Set Network Access to {LABELS.get(needed, 'Internet')} in Settings to allow it."


def allows(mode: str, needed: str) -> bool:
    """True when ``mode`` reaches what ``needed`` names."""
    return _RANK.get(mode, 0) >= _RANK.get(needed, 2)


# ---------------------------------------------------------------------------
# Facts about this machine, read from the kernel, never from the network.
# ---------------------------------------------------------------------------

_VIRTUAL_BRIDGE_PREFIXES = ("docker", "br-", "virbr", "veth", "podman", "cni", "lxcbr", "lxdbr")
_facts_lock = threading.Lock()
_facts: dict = {"at": -1e9, "own": frozenset(), "host_side": ()}
_infra: dict = {"names": None, "ips": set()}
_hosts_file: dict = {"mtime": None, "map": {}}


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def in_docker() -> bool:
    return _truthy(os.environ.get("GUAARDVARK_DOCKER")) or os.path.exists("/.dockerenv")


def in_wsl() -> bool:
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        with open("/proc/sys/kernel/osrelease", encoding="ascii", errors="replace") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


_wsl_nat: dict = {"checked": False, "value": None}


def _wsl_nat_mode() -> Optional[bool]:
    """True for WSL's default NAT networking, where the default gateway is the
    Windows host; False in mirrored mode, where it is the real router; None
    when wslinfo cannot say."""
    if not _wsl_nat["checked"]:
        mode = ""
        try:
            import subprocess

            mode = subprocess.run(["wslinfo", "--networking-mode"], capture_output=True,
                                  text=True, timeout=3).stdout.strip().lower()
        except (OSError, subprocess.SubprocessError):
            pass
        _wsl_nat.update(checked=True, value=(mode == "nat") if mode else None)
    return _wsl_nat["value"]


def _read_own_addresses() -> Set[str]:
    found: Set[str] = set()
    try:
        last = None
        with open("/proc/net/fib_trie", encoding="ascii", errors="replace") as f:
            for line in f:
                stripped = line.strip()
                if stripped.startswith("|--"):
                    last = stripped[3:].strip()
                elif last and "/32 host LOCAL" in stripped:
                    found.add(last)
    except OSError:
        pass
    try:
        with open("/proc/net/if_inet6", encoding="ascii", errors="replace") as f:
            for line in f:
                raw = line.split()[0] if line.strip() else ""
                if len(raw) == 32:
                    found.add(str(ipaddress.IPv6Address(bytes.fromhex(raw))))
    except (OSError, ValueError):
        pass
    return found


def _route_ip(hex_le: str) -> ipaddress.IPv4Address:
    return ipaddress.IPv4Address(struct.pack("<I", int(hex_le, 16)))


def _read_host_side_networks() -> Tuple[ipaddress.IPv4Network, ...]:
    """Networks that are this machine seen from here: virtual bridges on the
    host, the compose network inside a container, the Windows host under WSL."""
    docker, wsl = in_docker(), in_wsl()
    nets: List[ipaddress.IPv4Network] = []
    try:
        with open("/proc/net/route", encoding="ascii", errors="replace") as f:
            next(f, None)
            for line in f:
                parts = line.split()
                if len(parts) < 8:
                    continue
                iface, dest, gateway, mask = parts[0], parts[1], parts[2], parts[7]
                if dest == "00000000":
                    if wsl and gateway != "00000000":
                        gw = _route_ip(gateway)
                        # Without wslinfo, only the Hyper-V NAT range WSL uses by default.
                        nat = _wsl_nat_mode()
                        if nat or (nat is None and gw in ipaddress.ip_network("172.16.0.0/12")):
                            nets.append(ipaddress.IPv4Network(f"{gw}/32"))
                    continue
                if gateway != "00000000":
                    continue
                if docker or iface.startswith(_VIRTUAL_BRIDGE_PREFIXES):
                    prefix = bin(int(mask, 16)).count("1")
                    nets.append(ipaddress.IPv4Network(f"{_route_ip(dest)}/{prefix}", strict=False))
    except (OSError, ValueError):
        pass
    return tuple(nets)


def _host_facts() -> dict:
    now = time.monotonic()
    if now - _facts["at"] < _HOST_FACTS_SECONDS:
        return _facts
    with _facts_lock:
        if now - _facts["at"] >= _HOST_FACTS_SECONDS:
            _facts.update(own=frozenset(_read_own_addresses()),
                          host_side=_read_host_side_networks(), at=now)
    return _facts


def own_addresses() -> FrozenSet[str]:
    """This machine's interface addresses (Linux; empty elsewhere)."""
    return _host_facts()["own"]


def _infra_names() -> FrozenSet[str]:
    """Hosts of the database and the task broker. Guaardvark cannot run, or
    turn Network Access back on, without them, so they always count as this
    machine."""
    names = _infra["names"]
    if names is not None:
        return names
    from urllib.parse import urlsplit

    urls = [os.environ.get(k, "") for k in
            ("DATABASE_URL", "REDIS_URL", "CELERY_BROKER_URL", "CELERY_RESULT_BACKEND")]
    try:
        from backend import config

        urls.append(getattr(config, "DATABASE_URL", "") or "")
    except Exception:
        pass
    found = set()
    for url in urls:
        try:
            host = urlsplit(url).hostname if url else None
        except ValueError:
            host = None
        if host:
            found.add(host.lower())
    _infra["names"] = frozenset(found)
    for host in found:
        try:
            _infra["ips"].add(str(ipaddress.ip_address(host)))
        except ValueError:
            pass
    return _infra["names"]


def note_resolved(name: str, addresses: Iterable[str]) -> None:
    """Record what an infrastructure name resolved to, so connecting to it passes."""
    if name and name.lower().rstrip(".") in _infra_names():
        for address in addresses:
            _infra["ips"].add(_normalize(address))


def _hosts_entries() -> Dict[str, str]:
    try:
        mtime = os.stat("/etc/hosts").st_mtime
    except OSError:
        return {}
    if _hosts_file["mtime"] != mtime:
        mapping: Dict[str, str] = {}
        try:
            with open("/etc/hosts", encoding="utf-8", errors="replace") as f:
                for line in f:
                    words = line.split("#", 1)[0].split()
                    for name in words[1:]:
                        mapping.setdefault(name.lower().rstrip("."), words[0])
        except OSError:
            pass
        _hosts_file.update(mtime=mtime, map=mapping)
    return _hosts_file["map"]


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

_LOOPBACK_NAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"})
_DOCKER_HOST_NAMES = frozenset({"host.docker.internal", "gateway.docker.internal"})
_LOCAL_SUFFIXES = (".local", ".home.arpa", ".lan", ".internal")
_LOCAL_NETS = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "fe80::/10", "fc00::/7",
))
_BROADCAST = ipaddress.IPv4Address("255.255.255.255")


def _normalize(addr: str) -> str:
    a = (addr or "").strip().strip("[]").lower()
    if "%" in a:
        a = a.split("%", 1)[0]
    if a.startswith("::ffff:") and "." in a:
        a = a[7:]
    return a


def host_of(target) -> str:
    """The host in a URL, ``host:port``, ``(host, port)`` tuple or bare host."""
    if isinstance(target, (tuple, list)):
        return str(target[0]) if target else ""
    text = str(target or "").strip()
    if "://" in text:
        from urllib.parse import urlsplit

        try:
            return urlsplit(text).hostname or ""
        except ValueError:
            return ""
    if text.startswith("["):
        return text[1:].split("]", 1)[0]
    if text.count(":") == 1:
        return text.split(":", 1)[0]
    return text


def _is_this_machine_ip(ip: ipaddress._BaseAddress) -> bool:
    if ip.is_loopback or ip.is_unspecified:
        return True
    text = str(ip)
    facts = _host_facts()
    _infra_names()
    if text in facts["own"] or text in _infra["ips"]:
        return True
    if ip.version == 4:
        return any(ip in net for net in facts["host_side"])
    return False


def _needed_for_ip(ip: ipaddress._BaseAddress) -> str:
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if _is_this_machine_ip(ip):
        return OFF
    if any(ip.version == net.version and ip in net for net in _LOCAL_NETS):
        return LOCAL
    if ip.is_multicast:
        if ip.version == 4:
            return LOCAL
        scope = ip.packed[1] & 0x0F
        return OFF if scope == 1 else LOCAL if scope <= 5 else INTERNET
    if ip == _BROADCAST:
        return LOCAL
    return INTERNET


def _needed_for_name(name: str) -> str:
    if name in _LOOPBACK_NAMES or name.endswith(".localhost"):
        return OFF
    if name in _infra_names():
        return OFF
    try:
        own = socket.gethostname().lower()
    except OSError:
        own = ""
    if own and name in (own, own.split(".", 1)[0]):
        return OFF
    mapped = _hosts_entries().get(name)
    if mapped:
        try:
            return _needed_for_ip(ipaddress.ip_address(_normalize(mapped)))
        except ValueError:
            pass
    if in_docker() and ("." not in name or name in _DOCKER_HOST_NAMES):
        # Compose service names and Docker's names for the host.
        return OFF
    if name.endswith(_LOCAL_SUFFIXES):
        return LOCAL
    return INTERNET


_NUMBERS_ONLY = re.compile(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+)){0,3}")


def _needed_for_numbers(host: str) -> str:
    """A host made of numbers alone ("2130706433", "0x7f.1", "010.0.0.1").
    ``ipaddress`` refuses these forms, but the socket layer reads an address
    from them and connects to it, so the host is placed as that address.
    Numbers that are no address are no name of this machine either."""
    try:
        return _needed_for_ip(ipaddress.IPv4Address(socket.inet_aton(host)))
    except (OSError, ValueError):
        return INTERNET


def needed_mode(target) -> str:
    """The least mode that reaches ``target``: ``"off"`` for this machine,
    ``"local"`` for the local network, ``"internet"`` for anything else."""
    host = _normalize(host_of(target)).rstrip(".")
    if not host:
        return INTERNET
    try:
        return _needed_for_ip(ipaddress.ip_address(host))
    except ValueError:
        pass
    if _NUMBERS_ONLY.fullmatch(host):
        return _needed_for_numbers(host)
    return _needed_for_name(host)


# ---------------------------------------------------------------------------
# The stored mode
# ---------------------------------------------------------------------------

_cache: dict = {"mode": None, "at": -1e9}
_reading = threading.local()
_engine: dict = {"engine": None, "pid": None}
_last_read_error: dict = {"at": -1e9}
_unreadable_pin: dict = {"value": None}


def pinned_mode() -> Optional[str]:
    """The mode GUAARDVARK_NETWORK_ACCESS_MODE pins, or None."""
    raw = (os.environ.get(PIN_ENV) or "").strip().lower()
    if raw in MODES:
        return raw
    if raw and raw != _unreadable_pin.get("value"):
        # Said once per value: a pin that is misspelled pins nothing, and the
        # stored mode, which may be wider, applies instead.
        _unreadable_pin["value"] = raw
        logger.warning("network access: %s=%r is not one of %s, so it pins nothing; the mode stored "
                       "in Settings applies", PIN_ENV, raw, ", ".join(MODES))
    return None


def _process_engine():
    if _engine["engine"] is None or _engine["pid"] != os.getpid():
        from sqlalchemy import create_engine

        from backend import config

        _engine.update(engine=create_engine(config.DATABASE_URL, pool_pre_ping=True), pid=os.getpid())
    return _engine["engine"]


def _db_engine():
    """The app's engine inside an app context, else one of this process's own.
    A connection of its own, never the request's session."""
    try:
        from flask import has_app_context

        if has_app_context():
            from backend.models import db

            return db.engine
    except Exception:
        pass
    return _process_engine()


def _select(conn, key: str) -> Optional[str]:
    from sqlalchemy import text

    row = conn.execute(text("SELECT value FROM settings WHERE key = :k"), {"k": key}).fetchone()
    return None if row is None else row[0]


def _upsert(conn, key: str, value: str, *, replace: bool = True) -> None:
    from sqlalchemy import text

    action = "DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at" if replace else "DO NOTHING"
    conn.execute(
        text(f"INSERT INTO settings (key, value, updated_at) VALUES (:k, :v, :t) ON CONFLICT (key) {action}"),
        {"k": key, "v": value, "t": datetime.now()},
    )


def _parse_mode(value: Optional[str]) -> str:
    mode = (value or "").strip().lower()
    if mode in MODES:
        return mode
    logger.warning("network access: stored mode %r is not one of %s; using %s", value, MODES, OFF)
    return OFF


_HISTORY_QUERIES = (
    # Default folders are created at every start, and the bundle record at
    # every start since that feature shipped: both mean an earlier version ran.
    "SELECT 1 FROM folders LIMIT 1",
    "SELECT 1 FROM settings WHERE key IN ('shipped_bundles_applied', 'allow_web_search', "
    "'model_code_network') LIMIT 1",
    "SELECT 1 FROM llm_sessions LIMIT 1",
    "SELECT 1 FROM documents LIMIT 1",
)


def install_has_history(engine) -> bool:
    """True when this database was used by Guaardvark before Network Access existed.

    The rule: any default folder, any chat session, any document, or a
    ``shipped_bundles_applied`` / ``allow_web_search`` / ``model_code_network``
    settings row. Every earlier start created the default folders, so an
    update finds them; a brand-new database has none of these, because the
    mode is recorded before this start creates its own folders. A missing
    table counts as no.
    """
    from sqlalchemy import text

    for query in _HISTORY_QUERIES:
        try:
            with engine.connect() as conn:
                if conn.execute(text(query)).fetchone() is not None:
                    return True
        except Exception:
            continue
    return False


def ensure_mode_recorded(engine=None) -> str:
    """Record the first mode once, then return the stored mode.

    A fresh install starts ``off``. An install updated from a version without
    Network Access starts ``internet`` (see :func:`install_has_history`), so
    nothing it did before stops working; its web search keeps its value. The
    row itself is the record: once it exists this never decides again, and two
    processes deciding at once keep whichever wrote first.
    """
    engine = engine or _db_engine()
    with engine.connect() as conn:
        stored = _select(conn, SETTING_KEY)
    if stored is None:
        existing = install_has_history(engine)
        mode = INTERNET if existing else OFF
        origin = "existing-install" if existing else "fresh-install"
        with engine.begin() as conn:
            _upsert(conn, SETTING_KEY, mode, replace=False)
            _upsert(conn, ORIGIN_KEY, f"{origin} {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
                    replace=False)
        with engine.connect() as conn:
            stored = _select(conn, SETTING_KEY)
        logger.warning("network access: first start of this version on this database (%s); mode %s",
                       origin, stored)
    return _parse_mode(stored)


def stored_mode() -> Optional[str]:
    """The recorded mode, without recording one: the pin, else the stored
    value, else None when this database has no mode yet (a fresh install
    before its first backend start, or the first start of this version on an
    older install). Raises when the database cannot be read."""
    pinned = pinned_mode()
    if pinned:
        return pinned
    from sqlalchemy import inspect

    with _db_engine().connect() as conn:
        if not inspect(conn).has_table("settings"):
            return None
        value = _select(conn, SETTING_KEY)
    return None if value is None else _parse_mode(value)


def invalidate_cache() -> None:
    _cache.update(mode=None, at=-1e9)


def get_mode() -> str:
    """The current mode: ``"off"``, ``"local"`` or ``"internet"``.

    Cheap: kept for CACHE_SECONDS per process. When the database cannot be
    read, the last value this process saw stands, and with none it is ``off``.
    """
    pinned = pinned_mode()
    if pinned:
        return pinned
    now = time.monotonic()
    if _cache["mode"] is not None and now - _cache["at"] < CACHE_SECONDS:
        return _cache["mode"]
    if getattr(_reading, "active", False):
        return _cache["mode"] or OFF
    _reading.active = True
    try:
        mode = ensure_mode_recorded()
    except Exception as exc:
        if now - _last_read_error["at"] > 60:
            _last_read_error["at"] = now
            logger.warning("network access: could not read the mode (%s); keeping %s",
                           exc, _cache["mode"] or OFF)
        mode = _cache["mode"] or OFF
    finally:
        _reading.active = False
    _cache.update(mode=mode, at=now)
    return mode


def set_mode(mode: str) -> str:
    """Store a new mode; this process uses it at once, others within CACHE_SECONDS."""
    mode = (mode or "").strip().lower()
    if mode not in MODES:
        raise ValueError(f"Network Access is one of {', '.join(MODES)}, not {mode!r}.")
    if pinned_mode():
        raise NetworkAccessNotManageable(PINNED_NOTE)
    with _db_engine().begin() as conn:
        _upsert(conn, SETTING_KEY, mode)
    _cache.update(mode=mode, at=time.monotonic())
    logger.warning("network access: mode set to %s", mode)
    return mode


# ---------------------------------------------------------------------------
# Sub-options
# ---------------------------------------------------------------------------

def _read_bool(key: str) -> bool:
    try:
        with _db_engine().connect() as conn:
            value = _select(conn, key)
    except Exception as exc:
        logger.warning("network access: could not read %s (%s); treating it as off", key, exc)
        return False
    return (value or "").strip().lower() in ("true", "1", "yes", "on")


def _write_bool(key: str, value: bool) -> None:
    with _db_engine().begin() as conn:
        _upsert(conn, key, "true" if value else "false")


def web_search_setting() -> bool:
    """The Web search switch as stored (counts only in ``internet``)."""
    return _read_bool(WEB_SEARCH_KEY)


def set_web_search(enabled: bool) -> None:
    """Store the Web search switch. Off also clears "code it runs", so turning
    web search on later does not quietly give model-run code the internet."""
    _write_bool(WEB_SEARCH_KEY, bool(enabled))
    if not enabled:
        _write_bool(MODEL_CODE_NETWORK_KEY, False)


def model_code_network_setting() -> bool:
    return _read_bool(MODEL_CODE_NETWORK_KEY)


def set_model_code_network(enabled: bool) -> None:
    """Store "code it runs". The caller checks that web search is on first."""
    _write_bool(MODEL_CODE_NETWORK_KEY, bool(enabled))


def web_search_allowed() -> bool:
    return get_mode() == INTERNET and web_search_setting()


def model_code_network_allowed() -> bool:
    return web_search_allowed() and model_code_network_setting()


def trust_local_network_setting() -> bool:
    from backend.utils import auth_guard

    return auth_guard.trust_local_network_setting()


def trust_local_network_allowed() -> bool:
    from backend.utils import auth_guard

    return auth_guard.trust_local_network_open()


def set_trust_local_network(enabled: bool) -> bool:
    """Store Trust local network in .env (raises TrustLocalNetworkRefused where
    it cannot be changed from here)."""
    from backend.services import trust_local_network_service

    return trust_local_network_service.set_trust_local_network(bool(enabled))


def snapshot() -> dict:
    """Everything Settings shows: the stored values and what is in effect."""
    mode = get_mode()
    web = web_search_setting()
    code = model_code_network_setting()
    trust = trust_local_network_setting()
    try:
        from backend.services import trust_local_network_service

        trust_state = trust_local_network_service.trust_local_network_state()
        trust_manageable, trust_note = trust_state.manageable, trust_state.manage_note
    except Exception as exc:
        trust_manageable, trust_note = False, f"Trust local network could not be read: {exc}"
    pinned = pinned_mode() is not None
    return {
        "mode": mode,
        "modes": list(MODES),
        "web_search": web,
        "model_code_network": code,
        "trust_local_network": trust,
        "effective": {
            "outbound": mode,
            "inbound": mode,
            "web_search": mode == INTERNET and web,
            "model_code_network": mode == INTERNET and web and code,
            "trust_local_network": mode != OFF and trust,
        },
        "pinned": pinned,
        "pinned_note": PINNED_NOTE if pinned else None,
        "trust_local_network_manageable": trust_manageable,
        "trust_local_network_note": trust_note,
    }


# ---------------------------------------------------------------------------
# Gating
# ---------------------------------------------------------------------------

def check(target, purpose: str = "", action: Optional[str] = None) -> Optional[NetworkAccessBlocked]:
    """The refusal for reaching ``target`` now, or None when it is allowed."""
    host = host_of(target)
    needed = needed_mode(host)
    if needed == OFF:
        return None
    mode = get_mode()
    if allows(mode, needed):
        return None
    return NetworkAccessBlocked(purpose, host, mode, needed,
                                blocked_message(host, mode, needed, purpose, action))


def require(target, purpose: str = "", action: Optional[str] = None) -> None:
    """Raise NetworkAccessBlocked unless the mode reaches ``target`` (a URL,
    ``host:port``, ``(host, port)`` or host). ``purpose`` is a short stable id
    such as ``"model-install"``; ``action`` overrides its phrase."""
    blocked = check(target, purpose, action)
    if blocked is not None:
        raise blocked


def require_mode(needed: str, purpose: str = "", action: Optional[str] = None, host: str = "") -> None:
    """Raise NetworkAccessBlocked unless the mode is at least ``needed``. For
    work with no single host to name (a pip install, a sidecar that dials out)."""
    if needed not in MODES:
        raise ValueError(f"needed is one of {MODES}, not {needed!r}")
    mode = get_mode()
    if not allows(mode, needed):
        raise NetworkAccessBlocked(purpose, host, mode, needed,
                                   blocked_message(host, mode, needed, purpose, action))


def hugging_face_url() -> str:
    """Where huggingface_hub downloads from: ``HF_ENDPOINT`` (a mirror, which
    may be on the local network) or huggingface.co. Gate Hub work on this."""
    return (os.environ.get("HF_ENDPOINT") or "").strip() or "https://huggingface.co"


def blocked_from(exc: BaseException) -> Optional[NetworkAccessBlocked]:
    """The NetworkAccessBlocked behind ``exc`` (requests and urllib3 wrap it), or None."""
    seen = set()
    stack = [exc]
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, NetworkAccessBlocked):
            return current
        stack.extend([getattr(current, "__cause__", None), getattr(current, "__context__", None),
                      getattr(current, "reason", None)])
        stack.extend(a for a in getattr(current, "args", ()) if isinstance(a, BaseException))
    return None


def record_blocked_on_job(exc: NetworkAccessBlocked, *, task_id: Optional[str] = None,
                          job_id: Optional[str] = None, progress=None) -> dict:
    """Mark a job's progress entry errored with the refusal and return the
    payload for the task's own result. For Celery tasks that catch the refusal;
    one that lets it propagate gets the same through the task_failure handler."""
    payload = exc.to_dict()
    try:
        from backend.utils.progress_failure import candidate_ids

        if progress is None:
            from backend.utils.unified_progress_system import get_unified_progress

            progress = get_unified_progress()
        for pid in candidate_ids(task_id, {"job_id": job_id}):
            if progress.get_process(pid) is not None:
                progress.error_process(pid, exc.message, additional_data={"network_access": payload})
                break
    except Exception as err:
        logger.warning("network access: could not record the refusal on job %s: %s", job_id or task_id, err)
    return {"status": "blocked", **payload}


# ---------------------------------------------------------------------------
# Flask: the error contract and the inbound check
# ---------------------------------------------------------------------------

def error_response(exc: NetworkAccessBlocked):
    from flask import jsonify

    return jsonify(exc.to_dict()), HTTP_STATUS


def request_origin() -> str:
    """The address the current request came from.

    Natively that is auth_guard's answer (X-Forwarded-For only from the
    loopback Vite proxy). In Docker the UI's nginx container is the peer, so
    its X-Real-IP names the browser; only a peer on the container's own
    networks is believed.
    """
    from flask import request

    from backend.utils import auth_guard

    peer = request.remote_addr or ""
    if in_docker():
        try:
            peer_ip = ipaddress.ip_address(_normalize(peer))
        except ValueError:
            peer_ip = None
        if peer_ip is not None and peer_ip.version == 4 and any(
                peer_ip in net for net in _host_facts()["host_side"]):
            forwarded = (request.headers.get("X-Real-IP")
                         or request.headers.get("X-Forwarded-For", "").split(",")[-1]).strip()
            return forwarded or peer
    return auth_guard._effective_client_ip()


def origin_needs(address: str) -> str:
    """The mode a device at ``address`` needs to be let in."""
    if not address:
        return OFF  # a unix socket or an in-process caller
    from backend.utils import auth_guard

    if auth_guard._is_localhost(address):
        return OFF
    try:
        return _needed_for_ip(ipaddress.ip_address(_normalize(address)))
    except ValueError:
        return INTERNET


def inbound_refusal_message(mode: str) -> str:
    from backend.utils.auth_guard import machine_name

    machine = machine_name()
    if mode == OFF:
        return (f"Network Access on {machine} is set to This machine only, so other devices "
                f"cannot use Guaardvark. Change it in Settings on {machine} itself.")
    return (f"Network Access on {machine} is set to Local network, so only devices on its "
            f"local network can use Guaardvark. Change it in Settings on {machine} itself.")


def inbound_refusal() -> Optional[Tuple[str, str]]:
    """(message, needed) when the current request's device is not let in, else None."""
    mode = get_mode()
    if mode == INTERNET:
        return None
    origin = request_origin()
    needed = origin_needs(origin)
    if needed == OFF and origin:
        from backend.utils import auth_guard

        # A tailnet device handed to loopback by a userspace tailscaled: it
        # comes from the tailnet, which needs Internet.
        if auth_guard.loopback_request_forwarded():
            needed = INTERNET
    if allows(mode, needed):
        return None
    logger.info("network access: refused %s from %s (mode %s)", _request_path(), origin, mode)
    return inbound_refusal_message(mode), needed


def _request_path() -> str:
    try:
        from flask import request

        return request.path
    except Exception:
        return "a request"


def refuse_other_devices():
    """Flask before_request: other devices get 403 when the mode keeps them out."""
    refusal = inbound_refusal()
    if refusal is None:
        return None
    from flask import jsonify

    message, needed = refusal
    return jsonify({"error": message, "code": INBOUND_CODE, "needed": needed,
                    "mode": get_mode()}), INBOUND_HTTP_STATUS


def init_app(app) -> None:
    """The error handler for NetworkAccessBlocked and the inbound check, first
    among the before_request hooks so nothing else runs for a refused device."""
    app.register_error_handler(NetworkAccessBlocked, error_response)
    app.before_request_funcs.setdefault(None, []).insert(0, refuse_other_devices)


def main(argv: Optional[List[str]] = None) -> int:
    """``python -m backend.utils.network_access [mode | stored | needs <host>]`` for scripts.

    ``stored`` prints the recorded mode or ``none`` and records nothing; it
    exits 1 when the database cannot be read (start.sh tells that apart from
    ``off``, which ``mode`` falls back to)."""
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] == "mode":
        print(get_mode())
        return 0
    if args[0] == "stored":
        try:
            print(stored_mode() or "none")
        except Exception as exc:
            print(f"network access: could not read the stored mode: {exc}", file=sys.stderr)
            return 1
        return 0
    if args[0] == "needs" and len(args) == 2:
        print(needed_mode(args[1]))
        return 0
    print("usage: python -m backend.utils.network_access [mode | stored | needs <host-or-url>]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
