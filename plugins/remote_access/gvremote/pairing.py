"""What the QR code says.

    guaardvark://pair?v=2&c=<code>&n=<machine name>&f=<fingerprint>&l=<LAN URL>&l=<LAN URL>&r=<ts.net URL>

`c` is the single-use code. `l` repeats, one per home-network address of the
phone proxy (https); `f` is the SHA-256 fingerprint of the certificate those
addresses show (tls.fingerprint), which the app pins. `r` is the HTTPS address
through Tailscale, checked against the system's authorities as usual, and is
absent until the machine is signed in and publishing.

`away_payload` is the second code, for a phone that was paired before the
machine had a Tailscale address:

    guaardvark://away?v=1&n=<machine name>&r=<ts.net URL>&f=<fingerprint>

It carries no code and makes no new pairing. The app adds `r` to the machine it
already holds (the one pinned to `f`, or named `n`) after that address has
proved it is the machine (proxy.prove).
"""
from __future__ import annotations

from typing import Optional
from urllib.parse import quote

SCHEME = "guaardvark"
VERSION = 2
AWAY_VERSION = 1


def away_payload(machine: str, remote_url: str, fingerprint: Optional[str] = None) -> str:
    parts = [f"v={AWAY_VERSION}", f"n={quote(machine, safe='')}", f"r={quote(remote_url, safe=':/')}"]
    if fingerprint:
        parts.append(f"f={quote(fingerprint, safe='')}")
    return f"{SCHEME}://away?" + "&".join(parts)


def payload(code: str, machine: str, lan_urls: list[str], remote_url: Optional[str],
            fingerprint: Optional[str] = None) -> str:
    parts = [f"v={VERSION}", f"c={quote(code, safe='')}", f"n={quote(machine, safe='')}"]
    if fingerprint and lan_urls:
        parts.append(f"f={quote(fingerprint, safe='')}")
    parts += [f"l={quote(u, safe=':/[]')}" for u in lan_urls]
    if remote_url:
        parts.append(f"r={quote(remote_url, safe=':/')}")
    return f"{SCHEME}://pair?" + "&".join(parts)
