"""Guaardvark's Network Access setting, as this service follows it.

Guaardvark has one switch for what the machine reaches and who reaches it:
``off`` (this machine only), ``local`` (plus the home network) or ``internet``
(everything). This service is a process of its own, so the backend's switch
cannot close its doors; it reads the mode from the backend on 127.0.0.1
(``GET /api/settings/network_access``) every POLL_SECONDS and applies it:

- ``off``: every phone request is refused, on the home network and through Tailscale;
  tailscaled is stopped.
- ``local``: phones on the home network (port 8211) work; Tailscale (port 8213,
  away from home) is refused and tailscaled is stopped, since it needs the internet.
- ``internet``: both, and tailscaled comes back if the person had turned it on.

Until the backend has answered once nothing is let through. Afterwards a
backend that stops answering leaves the last mode standing. A backend without
the setting (404, a Guaardvark from before Network Access) counts as
``internet``: nothing restricted this service there.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable, Optional

import aiohttp

from . import netinfo

logger = logging.getLogger("gvremote.network_access")

OFF, LOCAL, INTERNET = "off", "local", "internet"
MODES = (OFF, LOCAL, INTERNET)
_RANK = {OFF: 0, LOCAL: 1, INTERNET: 2}
LABELS = {OFF: "This machine only", LOCAL: "Local network", INTERNET: "Internet"}
SETTINGS_PATH = "/api/settings/network_access"
POLL_SECONDS = 3.0

# Same code and status the backend gives a device its mode keeps out.
REFUSED_CODE = "network_access_device_refused"
UNKNOWN_CODE = "network_access_unknown"

REFUSED_OFF = ("Network Access on {machine} is set to This machine only, so phones cannot use it. "
               "Change it in Settings on {machine} itself.")
REFUSED_AWAY = ("Network Access on {machine} is set to Local network, so phones can use it on the "
                "home network only, not through Tailscale. Set Network Access to Internet in Settings "
                "on {machine} to use it away from home.")
UNKNOWN = ("{machine} cannot tell yet whether Network Access lets phones in: Guaardvark is not "
           "answering. Try again in a moment.")
NEEDS_INTERNET = ("Network Access on {machine} is {setting}, so Remote Access cannot {action}. "
                  "Set Network Access to Internet in Settings to allow it.")


def allows(mode: Optional[str], needed: str) -> bool:
    return mode in _RANK and _RANK[mode] >= _RANK[needed]


def _setting(mode: Optional[str]) -> str:
    return "off" if mode == OFF else f"set to {LABELS.get(mode or '', 'an unknown value')}"


Fetch = Callable[[], Awaitable[Optional[str]]]


class NetworkAccess:
    """The mode as last read from the backend, and what it allows."""

    def __init__(self, backend_url: str, fetch: Optional[Fetch] = None):
        self.backend_url = backend_url.rstrip("/")
        self._fetch = fetch or self._fetch_from_backend
        self._session: Optional[aiohttp.ClientSession] = None
        self.mode: Optional[str] = None
        # False when the backend has no such setting (it answered 404).
        self.supported = True
        self.read_at: Optional[float] = None
        self.last_error: Optional[str] = None

    @property
    def known(self) -> bool:
        return self.mode is not None

    async def _fetch_from_backend(self) -> Optional[str]:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5))
        async with self._session.get(self.backend_url + SETTINGS_PATH) as r:
            if r.status == 404:
                self.supported = False
                return INTERNET
            if r.status != 200:
                raise RuntimeError(f"the backend answered {r.status}")
            body = await r.json(content_type=None)
        data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
        mode = data.get("mode") if isinstance(data, dict) else None
        if mode not in MODES:
            raise RuntimeError(f"the backend reported {mode!r}")
        self.supported = True
        return mode

    async def refresh(self) -> Optional[str]:
        """Read the mode now. Returns the mode in force (the last one when the read fails)."""
        try:
            mode = await self._fetch()
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, RuntimeError, ValueError) as e:
            self.last_error = str(e) or type(e).__name__
            return self.mode
        if mode != self.mode:
            logger.info("Network Access is %s", mode)
        self.mode, self.read_at, self.last_error = mode, time.time(), None
        return mode

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()

    # ── what it allows ──────────────────────────────────────────────────────

    def allows(self, needed: str) -> bool:
        return allows(self.mode, needed)

    def phone_refusal(self, needed: str) -> Optional[tuple[int, str, str]]:
        """(status, code, message) for a phone request that needs ``needed``, or None to let it in.
        ``needed`` is "local" for the home-network door and "internet" for Tailscale."""
        if not self.known:
            return 503, UNKNOWN_CODE, UNKNOWN
        if self.allows(needed):
            return None
        return 403, REFUSED_CODE, REFUSED_OFF if self.mode == OFF else REFUSED_AWAY

    def internet_refusal(self, action: str) -> Optional[str]:
        """The sentence when something this service would do needs the internet, or None."""
        if self.allows(INTERNET):
            return None
        if not self.known:
            return UNKNOWN.format(machine=netinfo.machine_name())
        return NEEDS_INTERNET.format(machine=netinfo.machine_name(), setting=_setting(self.mode), action=action)

    def describe(self) -> dict:
        """What the page at the machine shows."""
        machine = netinfo.machine_name()
        out = {
            "mode": self.mode,
            "label": LABELS.get(self.mode or ""),
            "known": self.known,
            "supported": self.supported,
            "home": self.allows(LOCAL),
            "away": self.allows(INTERNET),
            "error": self.last_error,
            "note": None,
        }
        if not self.known:
            out["note"] = UNKNOWN.format(machine=machine)
        elif self.mode == OFF:
            out["note"] = (f"Network Access is set to This machine only, so no phone can use {machine}, at home "
                           f"or away, and Tailscale is stopped. Change it in Guaardvark's Settings.")
        elif self.mode == LOCAL:
            out["note"] = (f"Network Access is set to Local network, so phones can use {machine} on the home "
                           f"network only. Tailscale (away from home) needs Network Access set to Internet, "
                           f"and stays stopped until then.")
        return out


Hook = Callable[[Optional[str], Optional[str]], Awaitable[None]]


async def follow(access: NetworkAccess, on_change: Hook, stop: asyncio.Event,
                 interval: float = POLL_SECONDS) -> None:
    """Reads the mode every ``interval`` until ``stop`` is set, and awaits
    ``on_change(old, new)`` when a read finds a different one (the first
    successful read included, with ``old`` None)."""
    while not stop.is_set():
        before = access.mode
        after = await access.refresh()
        if after != before:
            try:
                await on_change(before, after)
            except Exception:
                logger.exception("applying Network Access %s failed", after)
        try:
            await asyncio.wait_for(stop.wait(), interval)
        except asyncio.TimeoutError:
            pass
