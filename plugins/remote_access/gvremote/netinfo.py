"""Addresses: which requests come from this machine, and where a phone on the local network finds it."""
from __future__ import annotations

import ipaddress
import json
import socket
import subprocess

# Bridges and virtual interfaces a phone cannot reach.
_SKIP_INTERFACES = ("lo", "docker", "br-", "veth", "virbr", "tailscale", "tun", "tap", "wg", "zt")


def normalize(address: str | None) -> str:
    a = (address or "").strip()
    if a.lower().startswith("::ffff:"):
        a = a[7:]
    return a.split("%", 1)[0].lower()


def is_loopback(address: str | None) -> bool:
    try:
        return ipaddress.ip_address(normalize(address)).is_loopback
    except ValueError:
        return False


def is_local_network(address: str | None) -> bool:
    """Loopback, private and link-local addresses: the peers the proxy answers at all."""
    try:
        ip = ipaddress.ip_address(normalize(address))
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def lan_addresses(limit: int = 3) -> list[str]:
    """This machine's private IPv4 addresses on real interfaces, hotspot and wired alike."""
    found: list[str] = []
    try:
        out = subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True, timeout=5).stdout
        for iface in json.loads(out or "[]"):
            name = iface.get("ifname", "")
            if name.startswith(_SKIP_INTERFACES) or "UP" not in iface.get("flags", []):
                continue
            for info in iface.get("addr_info", []):
                addr = info.get("local", "")
                if addr and ipaddress.ip_address(addr).is_private and addr not in found:
                    found.append(addr)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    if not found:
        # No `ip` command: the address of the default route. connect() on UDP sends nothing.
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 9))
            addr = s.getsockname()[0]
            if ipaddress.ip_address(addr).is_private and not ipaddress.ip_address(addr).is_loopback:
                found.append(addr)
        except OSError:
            pass
        finally:
            s.close()
    return found[:limit]


def machine_name() -> str:
    return socket.gethostname().split(".")[0] or "This machine"
