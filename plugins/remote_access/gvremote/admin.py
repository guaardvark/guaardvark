"""The page and API for the person sitting at the machine.

Listens on loopback only. A request is served only when it comes straight from
this machine: the peer is loopback, the Host header names localhost, and no
proxy has forwarded it. That is what keeps the pairing QR code at the machine;
the phone proxy and `tailscale serve` never route here. Calls that change or
reveal anything also need the admin secret, which only this page (and the
Guaardvark backend on this machine) can read, so another site open in the
machine's browser cannot make them.

The page itself is served on its own loopback address (config.PAGE_HOSTS), not
127.0.0.1: tailscaled in userspace networking hands any tailnet device's
connection to 127.0.0.1:<port>, peer loopback and Host whatever the device
wrote, so neither check above can tell it from this machine there. On
127.0.0.1 this service answers /health and sends GET / to the page.

The page shows Guaardvark's Network Access and what it leaves open; Install,
and the Tailscale actions that talk to Tailscale's servers, are refused with
the reason unless it is Internet (network_access.py).
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import time
from pathlib import Path
from typing import Optional

from aiohttp import web

from . import config, install, netinfo, pairing, qr
from .network_access import INTERNET, LOCAL
from .proxy import PHONE_HEADER, Proxy
from .store import Store
from .tailscale import Tailscale

logger = logging.getLogger("gvremote.admin")

SECRET_HEADER = "X-Remote-Admin"
_FORWARDED = ("X-Forwarded-For", "X-Forwarded-Host", "Forwarded", "X-Real-IP", "Tailscale-User-Login", PHONE_HEADER)
_PAGE = Path(__file__).with_name("page.html")
# The phone app's page on Google Play; Play's own report counts visits by utm_source.
STORE_URL = "https://play.google.com/store/apps/details?id=com.guaardvark.mobile&utm_source=desktop&utm_campaign=pairing_page"
_STORE_CODE = (" The phone's camera opens it from this code:"
               '<div class="qr store" role="img" aria-label="QR code that opens Guaardvark Mobile on Google Play">{svg}</div>')
_SUMMARY_SECONDS = 3
AT_MACHINE_ONLY = "Remote Access is set up on the machine itself. Open this page in a browser on that machine."
# Tailscale actions that reach Tailscale's servers, and what each does, for the refusal sentence.
_NEEDS_INTERNET = {"start": "start Tailscale", "login": "sign in to Tailscale",
                   "serve-on": "publish this machine on Tailscale", "logout": "sign out of Tailscale"}


def _url_host(host: str) -> str:
    return f"[{host}]" if ":" in host else host


def at_this_machine(peer: Optional[str], host: Optional[str], headers, port: int, page_host: str = "127.0.0.1") -> bool:
    """True only for a request made on this machine, directly to this service."""
    if not netinfo.is_loopback(peer):
        return False
    names = {"127.0.0.1", "localhost", "[::1]", _url_host(page_host)}
    if (host or "").lower() not in {f"{n}:{port}" for n in names}:
        return False
    return not any(h in headers for h in _FORWARDED)


class Admin:
    def __init__(self, cfg: config.Config, store: Store, tailscale: Tailscale, proxy: Proxy):
        self.cfg = cfg
        self.store = store
        self.ts = tailscale
        self.proxy = proxy
        self.secret = config.admin_secret(cfg)
        # The loopback address the page and its API answer on (server._listen_for_page sets it).
        self.page_host = "127.0.0.1"
        # Progress of Install or Update: kind is which, lines what it said.
        self._install: dict = {"state": "idle", "kind": "install", "lines": []}
        self._code: Optional[str] = None
        # Why the last Publish did not happen; kept until one succeeds or publishing is stopped.
        self._publish_error: Optional[str] = None
        # One Publish is tried without being asked each time Tailscale becomes connected.
        self._publish_tried = False
        self._away_qr: tuple[str, Optional[str]] = ("", None)
        self._summary: tuple[float, dict] = (0.0, {})
        # Fingerprint of the home-network certificate; None until that listener is up.
        self.fingerprint: Optional[str] = None
        proxy.routes = self.routes

    def app(self) -> web.Application:
        app = web.Application(client_max_size=1 << 16, middlewares=[self._gate])
        r = app.router
        r.add_get("/health", self.health)
        r.add_get("/", self.page)
        r.add_get("/admin/state", self.state)
        r.add_post("/admin/install", self.start_install)
        r.add_post("/admin/tailscale/update", self.start_update)
        r.add_post("/admin/tailscale/{action}", self.tailscale_action)
        r.add_post("/admin/pair", self.pair)
        r.add_post("/admin/pair/cancel", self.pair_cancel)
        r.add_post("/admin/phones/{phone_id}/revoke", self.revoke)
        r.add_post("/admin/phones/{phone_id}/rename", self.rename)
        r.add_post("/admin/phones/{phone_id}/allow-code", self.allow_code)
        return app

    @property
    def page_url(self) -> str:
        return f"http://{_url_host(self.page_host)}:{self.cfg.admin_port}/"

    @web.middleware
    async def _gate(self, request: web.Request, handler):
        transport = request.transport
        peer = (transport.get_extra_info("peername") or ("",))[0] if transport else ""
        if not at_this_machine(peer, request.headers.get("Host"), request.headers, self.cfg.admin_port,
                               self.page_host):
            return web.json_response({"error": AT_MACHINE_ONLY, "code": "at_machine_only"}, status=403)
        door = netinfo.normalize((transport.get_extra_info("sockname") or ("",))[0] if transport else "")
        if request.path != "/health" and door != netinfo.normalize(self.page_host):
            # The 127.0.0.1 door, which a userspace tailscaled also reaches: no page, no secret.
            if request.method == "GET" and request.path == "/":
                raise web.HTTPFound(self.page_url, headers={"Cache-Control": "no-store"})
            return web.json_response({"error": AT_MACHINE_ONLY, "code": "at_machine_only",
                                      "page_url": self.page_url}, status=403)
        if request.path.startswith("/admin/"):
            given = request.headers.get(SECRET_HEADER, "")
            if not hmac.compare_digest(given.encode("utf-8"), self.secret.encode("utf-8")):
                return web.json_response({"error": AT_MACHINE_ONLY, "code": "admin_secret_required"}, status=403)
        response = await handler(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    # ── reads ────────────────────────────────────────────────────────────────

    async def health(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "service": "remote_access", "page_url": self.page_url})

    async def page(self, request: web.Request) -> web.Response:
        html = _PAGE.read_text(encoding="utf-8").replace("__ADMIN_SECRET__", self.secret)
        html = html.replace("<!-- STORE_QR -->", _STORE_CODE.format(svg=qr.svg(STORE_URL)))
        # Only Guaardvark's own pages on this machine may show this page inside theirs.
        ancestors = " ".join(["'self'", "http://localhost:*", "http://127.0.0.1:*"]
                             + [f"http://{a}:*" for a in netinfo.lan_addresses()])
        return web.Response(text=html, content_type="text/html", headers={
            "Content-Security-Policy": f"default-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                       f"frame-ancestors {ancestors}",
            "Referrer-Policy": "no-referrer",
        })

    def forget_summary(self) -> None:
        """The next read of the Tailscale summary asks tailscaled again."""
        self._summary = (0.0, {})

    async def tailscale_summary(self, fresh: bool = False) -> dict:
        at, value = self._summary
        if fresh or time.monotonic() - at > _SUMMARY_SECONDS:
            value = await asyncio.get_running_loop().run_in_executor(None, self.ts.summary)
            self._summary = (time.monotonic(), value)
        return value

    def _refusal(self, action: str) -> Optional[str]:
        """The Network Access sentence when ``action`` needs the internet and may not have it."""
        network = self.proxy.network
        return network.internet_refusal(action) if network is not None else None

    def _open(self, needed: str) -> bool:
        network = self.proxy.network
        return network is None or network.allows(needed)

    def lan_urls(self) -> list[str]:
        if not self.fingerprint or not self._open(LOCAL):
            return []
        return [f"https://{a}:{self.cfg.proxy_port}" for a in netinfo.lan_addresses()]

    async def routes(self) -> dict:
        remote = (await self.tailscale_summary()).get("remote_url") if self._open(INTERNET) else None
        return {"lan": self.lan_urls(), "remote": remote, "fingerprint": self.fingerprint}

    def _away_svg(self, remote_url: Optional[str]) -> Optional[str]:
        """The QR that gives an already paired phone this machine's Tailscale address."""
        if not remote_url:
            return None
        text = pairing.away_payload(netinfo.machine_name(), remote_url, self.fingerprint)
        if self._away_qr[0] != text:
            self._away_qr = (text, qr.svg(text))
        return self._away_qr[1]

    def _phones(self) -> list[dict]:
        live = self.proxy.connections()
        out = []
        for phone in self.store.phones():
            d = phone.public()
            d.pop("fingerprint", None)
            d["connections"] = live.get(phone.id, 0)
            # The app accepts only the certificate from the QR it scanned.
            d["scan_again"] = bool(self.fingerprint and phone.fingerprint and phone.fingerprint != self.fingerprint)
            out.append(d)
        return out

    async def _publish(self) -> dict:
        result = await asyncio.get_running_loop().run_in_executor(None, self.ts.serve_on)
        self._publish_error = None if result.get("ok") else (
            result.get("message") or "Tailscale did not publish this machine and gave no reason.")
        self.forget_summary()
        return result

    def _publish_once(self, ts: dict) -> None:
        """Publishes without being asked the first time Tailscale is connected and ready, unless the
        person stopped publishing. A failure stays in publish_error; the button tries again."""
        if ts.get("state") != "connected":
            self._publish_tried = False
            return
        if ts.get("serving") or ts.get("steps") or self._publish_tried:
            return
        self._publish_tried = True
        if self.ts.publish_stopped() or self._refusal(_NEEDS_INTERNET["serve-on"]):
            return
        asyncio.ensure_future(self._publish())

    async def state(self, request: web.Request) -> web.Response:
        ts = dict(await self.tailscale_summary(fresh=request.query.get("fresh") == "1"))
        self._publish_once(ts)
        ts["login_qr"] = qr.svg(ts["login_url"]) if ts.get("login_url") else None
        ts["away_qr"] = self._away_svg(ts.get("remote_url"))
        shown = any(step.get("text") == self._publish_error for step in ts.get("steps") or [])
        ts["publish_error"] = None if shown or ts.get("serving") else self._publish_error
        phones = self._phones()
        lan_urls = self.lan_urls()
        body = {
            "machine": netinfo.machine_name(),
            "tailscale": ts,
            "install": self._install,
            "lan_urls": lan_urls,
            # The addresses the pairing QR carries, in the order the phone tries them.
            "lan_addresses": netinfo.lan_addresses() if lan_urls else [],
            "machine_key_set": bool(self.proxy.machine_key.get()),
            "network_access": self.proxy.network.describe() if self.proxy.network is not None else None,
            "phones": phones,
            "scan_again": sum(1 for p in phones if p["scan_again"]),
            "pairing": self.store.code_status(self._code) if self._code else None,
        }
        return web.json_response(body)

    # ── install and Tailscale ────────────────────────────────────────────────

    async def start_install(self, request: web.Request) -> web.Response:
        return self._start_install("install")

    async def start_update(self, request: web.Request) -> web.Response:
        """Update: the same checksummed download as Install, over the installed programs."""
        if not self.ts.installed():
            return web.json_response({"error": "Tailscale is not installed yet. Run Install first."}, status=409)
        return self._start_install("update")

    def _start_install(self, kind: str) -> web.Response:
        if self._install["state"] == "running":
            return web.json_response({"error": "Install is already running."}, status=409)
        refused = self._refusal("download Tailscale from pkgs.tailscale.com")
        if refused:
            return web.json_response({"error": refused, "code": "network_access_off"}, status=409)
        self._install = progress = {"state": "running", "kind": kind, "lines": []}
        lines = progress["lines"]
        word = "Update" if kind == "update" else "Install"

        def run() -> None:
            try:
                if kind == "update":
                    self.ts.update(lines.append)
                else:
                    install.install(self.cfg, lines.append)
                progress["state"] = "done"
            except (install.InstallError, OSError, RuntimeError) as e:
                lines.append(f"{word} failed: {e}")
                progress["state"] = "failed"
            self.forget_summary()

        asyncio.get_running_loop().run_in_executor(None, run)
        return web.json_response({"started": True}, status=202)

    async def tailscale_action(self, request: web.Request) -> web.Response:
        action = request.match_info["action"]
        try:
            body = await request.json() if request.can_read_body else {}
        except ValueError:
            body = {}
        calls = {
            "start": self.ts.start,
            "stop": self.ts.stop,
            "login": lambda: self.ts.login(body.get("device_name") if isinstance(body, dict) else None),
            "logout": self.ts.logout,
            "serve-on": None,
            "serve-off": self.ts.serve_off,
        }
        if action not in calls:
            return web.json_response({"error": "Unknown action."}, status=404)
        refused = self._refusal(_NEEDS_INTERNET[action]) if action in _NEEDS_INTERNET else None
        if refused:
            if action == "serve-on":
                self._publish_error = refused
            return web.json_response({"error": refused, "code": "network_access_off"}, status=409)
        try:
            if action == "serve-on":
                result = await self._publish()
            else:
                result = await asyncio.get_running_loop().run_in_executor(None, calls[action])
                if action in ("serve-off", "logout", "stop"):
                    self._publish_error = None
        except RuntimeError as e:
            return web.json_response({"error": str(e)}, status=409)
        if action == "login":
            # The sign-in link appears in the daemon's status a moment after `tailscale up` starts.
            for _ in range(20):
                if (await self.tailscale_summary(fresh=True)).get("state") != "needs_login" or self._summary[1].get("login_url"):
                    break
                await asyncio.sleep(0.5)
        return web.json_response({"result": result if isinstance(result, (dict, str)) else None,
                                  "tailscale": await self.tailscale_summary(fresh=True)})

    # ── pairing and phones ───────────────────────────────────────────────────

    async def pair(self, request: web.Request) -> web.Response:
        routes = await self.routes()
        if not routes["lan"] and not routes["remote"]:
            network = self.proxy.network
            if network is not None and not network.allows(LOCAL):
                return web.json_response({"error": network.describe()["note"], "code": "network_access_off"},
                                         status=409)
            return web.json_response({"error": "There is no address a phone could reach yet. Connect this machine "
                                               "to a network, or finish the Tailscale steps above."}, status=409)
        code, expires_at = self.store.new_code()
        self._code = code
        text = pairing.payload(code, netinfo.machine_name(), routes["lan"], routes["remote"], routes["fingerprint"])
        return web.json_response({"svg": qr.svg(text), "expires_at": expires_at, "now": self.store.clock(),
                                  "lan": routes["lan"], "remote": routes["remote"]})

    async def pair_cancel(self, request: web.Request) -> web.Response:
        self.store.cancel_codes()
        self._code = None
        return web.json_response({"cancelled": True})

    async def revoke(self, request: web.Request) -> web.Response:
        removed = await self.proxy.revoke(request.match_info["phone_id"])
        return web.json_response({"revoked": removed}, status=200 if removed else 404)

    async def allow_code(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict) or not isinstance(body.get("allow"), bool):
            return web.json_response({"error": "Send {\"allow\": true} or {\"allow\": false}."}, status=400)
        ok = self.store.set_allow_code(request.match_info["phone_id"], body["allow"])
        return web.json_response({"allow_code": body["allow"]} if ok else {"error": "No such phone."},
                                 status=200 if ok else 404)

    async def rename(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except ValueError:
            body = {}
        ok = self.store.rename(request.match_info["phone_id"], (body or {}).get("name"))
        return web.json_response({"renamed": ok}, status=200 if ok else 404)
