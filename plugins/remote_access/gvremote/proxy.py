"""The door phones come through.

Every request and websocket must carry a paired phone's token (X-API-Key, or
Authorization: Bearer). The token is checked here and removed; the request then
goes to the Guaardvark backend on 127.0.0.1 with the machine's own API key added,
so a phone never holds that key and a revoked phone is refused on its next
request. `tailscale serve` and phones on the local network both arrive here;
nothing reaches the backend's port directly.

Guaardvark's Network Access decides which door is open (network_access.py): the
home-network door needs Local network or Internet, the Tailscale handoff needs
Internet. A closed door answers every request with the reason, and a live
connection through it is closed when the mode changes.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
from typing import Optional

import aiohttp
from aiohttp import web

from . import code_routes, netinfo, socketio
from .machine_key import MachineKey
from .network_access import INTERNET, LOCAL, NetworkAccess
from .store import PairingError, Phone, Store

logger = logging.getLogger("gvremote.proxy")

# Set on every forwarded request so the backend's /api/remote-access route can tell a phone
# from the person at the machine; a phone cannot supply it, it is stripped on the way in.
PHONE_HEADER = "X-Guaardvark-Phone"
PREFIX = code_routes.OWN_PREFIX
BLOCKED_PREFIXES = code_routes.MACHINE_ONLY_PREFIXES
SIGN_IN_PATH = "/api/auth/session"

_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
        "transfer-encoding", "upgrade", "host", "content-length"}
_DROP_IN = _HOP | {"x-api-key", "authorization", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto",
                   "x-forwarded-port", "x-real-ip", "forwarded", "cookie", PHONE_HEADER.lower()}
# Cookies are not passed in either direction: see SIGN_IN_PATH in forward().
_DROP_BACK = _HOP | {"set-cookie"}
_WS_DROP = _DROP_IN | {"sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions",
                       "sec-websocket-protocol", "sec-websocket-accept"}

NOT_PAIRED = ("This phone is not paired with {machine}, or its pairing was removed. On {machine}, open "
              "Remote Access, show a QR code and scan it with the app.")
BLOCKED = "This action works only on {machine} itself."
NOT_LOCAL = "This address answers phones on the local network and through Tailscale only."
BACKEND_DOWN = "Guaardvark on {machine} is not answering right now."
SWITCH = "Allow running code"
NO_CODE = ("Running code on {machine} from this phone is off. To allow it, open Remote Access on {machine} "
           "and turn on “" + SWITCH + "” for {phone}.")
SOCKET_PATH = "/socket.io"
# Bodies read whole before they are passed on (code_routes.body_is_read) are small JSON; anything
# larger is not one of them and is refused rather than guessed at.
_READ_LIMIT = 2 << 20
# Long-polling sessions whose attachment counts are remembered; the least recently used goes first.
_OWED_SESSIONS = 256


def _refuse(status: int, code: str, message: str, **extra) -> web.Response:
    machine = netinfo.machine_name()
    body = {"error": message.format(machine=machine), "code": code, "machine": machine, **extra}
    return web.json_response(body, status=status, headers={"Cache-Control": "no-store"})


def client_address(request: web.Request) -> str:
    """The phone's address. `tailscale serve` connects from loopback and names the phone in
    X-Forwarded-For; from any other peer that header is the sender's own claim and is ignored."""
    peer = netinfo.normalize((request.transport.get_extra_info("peername") or ("",))[0] if request.transport else "")
    if netinfo.is_loopback(peer):
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded:
            return netinfo.normalize(forwarded.split(",")[-1])
    return peer


def _token(request: web.Request) -> Optional[str]:
    key = request.headers.get("X-API-Key")
    if key:
        return key.strip()
    auth = request.headers.get("Authorization", "")
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    return None


class Proxy:
    def __init__(self, store: Store, machine_key: MachineKey, backend_url: str, routes=None,
                 network: Optional[NetworkAccess] = None, tailnet_port: Optional[int] = None,
                 extensions: code_routes.Extensions = code_routes.NO_EXTENSIONS):
        self.store = store
        self.machine_key = machine_key
        self.backend_url = backend_url.rstrip("/")
        # The other extensions in this Guaardvark and the writes each one lists as safe for a phone.
        self.extensions = extensions
        # Attachment counts of long-polling sessions, by (phone id, Engine.IO session id).
        self._owed: dict[tuple[str, str], socketio.Owed] = {}
        # Network Access to follow; None follows none (the tests' stand-in backends).
        self.network = network
        # The port `tailscale serve` hands requests to: requests there came from away from home.
        self.tailnet_port = tailnet_port
        # Async callable returning {"lan": [urls], "remote": url or None, "fingerprint": str or None}:
        # where phones find this machine and the certificate its home-network addresses show.
        self.routes = routes
        self._session: Optional[aiohttp.ClientSession] = None
        self._sockets: dict[str, set[web.WebSocketResponse]] = {}
        # What each live connection's door needs, so a mode change can close it.
        self._socket_needs: dict[web.WebSocketResponse, str] = {}
        # Answers prove() for a phone that is not paired, so the answer does not say which are.
        self._decoy_key = secrets.token_bytes(32)

    def app(self) -> web.Application:
        app = web.Application(client_max_size=1 << 20, middlewares=[self._gate])
        app.router.add_post(f"{PREFIX}/phone/redeem", self.redeem)
        app.router.add_get(f"{PREFIX}/phone/me", self.me)
        app.router.add_post(f"{PREFIX}/phone/forget", self.forget)
        app.router.add_post(f"{PREFIX}/phone/prove", self.prove)
        app.router.add_route("*", "/{tail:.*}", self.forward)
        app.on_startup.append(self._startup)
        app.on_cleanup.append(self._cleanup)
        return app

    async def _startup(self, app: web.Application) -> None:
        # auto_decompress off and no cookie jar: bodies and cookies pass through untouched.
        self._session = aiohttp.ClientSession(
            auto_decompress=False, cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=None, connect=10, sock_read=None),
        )

    async def _cleanup(self, app: web.Application) -> None:
        if self._session is not None:
            await self._session.close()

    @web.middleware
    async def _gate(self, request: web.Request, handler):
        peer = (request.transport.get_extra_info("peername") or ("",))[0] if request.transport else ""
        if not netinfo.is_local_network(peer):
            return _refuse(403, "not_local_network", NOT_LOCAL)
        if self.network is not None:
            refusal = self.network.phone_refusal(self.needed(request))
            if refusal is not None:
                return _refuse(*refusal)
        return await handler(request)

    def needed(self, request: web.Request) -> str:
        """The Network Access a request needs: Internet when it came through Tailscale, else Local network."""
        sock = request.transport.get_extra_info("sockname") if request.transport else None
        port = sock[1] if isinstance(sock, (tuple, list)) and len(sock) > 1 else None
        return INTERNET if self.tailnet_port is not None and port == self.tailnet_port else LOCAL

    async def apply_network_access(self) -> int:
        """Closes live connections whose door Network Access no longer opens. Returns how many."""
        if self.network is None:
            return 0
        closed = 0
        for ws, needed in list(self._socket_needs.items()):
            if self.network.phone_refusal(needed) is not None and not ws.closed:
                await ws.close(code=4403, message=b"network access")
                closed += 1
        return closed

    # ── this service's own routes ────────────────────────────────────────────

    async def redeem(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            body = None
        if not isinstance(body, dict):
            return _refuse(400, "json_required", "Send the pairing code as JSON.")
        routes = await self.routes() if self.routes else {}
        try:
            phone, token = self.store.redeem(body.get("code"), body.get("device_name"), client_address(request),
                                             fingerprint=routes.get("fingerprint") if routes.get("lan") else None)
        except PairingError as e:
            return _refuse(e.status, e.code, e.message)
        logger.info("paired phone %s (%s) from %s", phone.id, phone.name, phone.last_address)
        return web.json_response(
            {"token": token, "phone_id": phone.id, "name": phone.name, "machine": netinfo.machine_name()},
            headers={"Cache-Control": "no-store"},
        )

    def _phone(self, request: web.Request) -> Optional[Phone]:
        return self.store.phone_for(_token(request), client_address(request))

    async def me(self, request: web.Request) -> web.Response:
        phone = self._phone(request)
        if phone is None:
            return _refuse(401, "phone_not_paired", NOT_PAIRED, credential_rejected=_token(request) is not None)
        routes = await self.routes() if self.routes else {"lan": [], "remote": None, "fingerprint": None}
        return web.json_response({"phone_id": phone.id, "name": phone.name, "machine": netinfo.machine_name(),
                                  **routes})

    async def forget(self, request: web.Request) -> web.Response:
        phone = self._phone(request)
        if phone is None:
            return _refuse(401, "phone_not_paired", NOT_PAIRED, credential_rejected=_token(request) is not None)
        await self.revoke(phone.id)
        return web.json_response({"forgotten": True})

    async def prove(self, request: web.Request) -> web.Response:
        """Shows a paired phone that this address is its machine, before the phone sends its token here.

        A phone that learns a new address for a machine it already has (the away-address QR) sends
        `phone`, which is store.proof_id_of(SHA-256 of its token), and a nonce of its own; no token. The
        answer is HMAC-SHA256 of the nonce, keyed with the SHA-256 of that phone's token (hex): only the
        machine holding the pairing can make it."""
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            body = None
        nonce = body.get("nonce") if isinstance(body, dict) else None
        proof_id = body.get("phone") if isinstance(body, dict) else None
        if not isinstance(nonce, str) or not 16 <= len(nonce) <= 200 or not isinstance(proof_id, str) or len(proof_id) > 200:
            return _refuse(400, "nonce_required", "Send the phone's proof id and a nonce of 16 to 200 characters as JSON.")
        digest = self.store.token_digest_for(proof_id)
        key = digest.encode("ascii") if digest else hmac.new(self._decoy_key, proof_id.encode("utf-8"), hashlib.sha256).digest()
        proof = hmac.new(key, nonce.encode("utf-8"), hashlib.sha256).hexdigest()
        return web.json_response({"proof": proof, "machine": netinfo.machine_name()},
                                 headers={"Cache-Control": "no-store"})

    def connections(self) -> dict[str, int]:
        """Open live connections per phone id."""
        return {pid: n for pid, socks in self._sockets.items() if (n := sum(1 for ws in socks if not ws.closed))}

    async def revoke(self, phone_id: str) -> bool:
        """Removes a phone and closes any live connection it holds."""
        removed = self.store.revoke(phone_id)
        for ws in list(self._sockets.pop(phone_id, ())):
            await ws.close(code=4401, message=b"pairing removed")
        return removed

    # ── forwarding ───────────────────────────────────────────────────────────

    def _upstream_headers(self, request: web.Request, phone: Phone, drop: set[str]) -> dict[str, str]:
        headers = {k: v for k, v in request.headers.items() if k.lower() not in drop}
        headers[PHONE_HEADER] = phone.id
        key = self.machine_key.get()
        if key:
            headers["X-API-Key"] = key
            # With a key the backend can be told the truth about where the request came from.
            # Without one it only answers this machine, so the request goes as this machine's.
            headers["X-Forwarded-For"] = client_address(request)
            # A tailnet device that reaches 127.0.0.1:<loopback port> past `tailscale serve` (userspace
            # tailscaled forwards any port) has no X-Forwarded-For and looks like this machine; the host
            # it addressed lets the backend tell (auth_guard.loopback_request_forwarded).
            headers["X-Forwarded-Host"] = request.headers.get("Host") or "unknown"
        return headers

    async def forward(self, request: web.Request) -> web.StreamResponse:
        phone = self._phone(request)
        if phone is None:
            return _refuse(401, "phone_not_paired", NOT_PAIRED, credential_rejected=_token(request) is not None)
        path = request.path
        # The backend must route exactly the path that was checked here.
        if any(seg in ("", ".", "..") for seg in path.rstrip("/").split("/")[1:]) or "\\" in path:
            return _refuse(400, "bad_path", "That address is not valid.")
        if path.startswith(BLOCKED_PREFIXES):
            return _refuse(403, "at_machine_only", BLOCKED)
        if not phone.allow_code:
            why = code_routes.refusal(request.method, path, self.extensions)
            if why:
                return self._no_code(phone, why, request)
        if path.rstrip("/") == SIGN_IN_PATH:
            # The backend's sign-in cookie is derived from the machine key and works on the backend's
            # own port, where a revoked phone could keep using it. A phone is signed in by its token
            # alone, so the app's sign-in call is answered here and no such cookie is ever passed on.
            return web.json_response({"session": request.method == "POST"}, headers={"Cache-Control": "no-store"})
        if (request.headers.get("Upgrade", "").lower() == "websocket"
                and "upgrade" in request.headers.get("Connection", "").lower()):
            return await self._forward_websocket(request, phone)

        url = self.backend_url + request.rel_url.raw_path_qs
        headers = self._upstream_headers(request, phone, _DROP_IN)
        data = None
        if request.headers.get("Content-Length"):
            # Keeps the upload at its stated length instead of re-sending it chunked.
            headers["Content-Length"] = request.headers["Content-Length"]
        if request.body_exists:
            data = request.content.iter_any()
        if not phone.allow_code and request.body_exists and (
                code_routes.body_is_read(request.method, path)
                or (request.method == "POST" and path.rstrip("/") == SOCKET_PATH)):
            # A chat turn, a plan approval or a long-polled batch of live messages: read it, hold back
            # what runs code, pass the rest on as it came.
            raw = await self._read_limited(request)
            if raw is None:
                return _refuse(413, "too_large", "That request is too large.")
            if path.rstrip("/") == SOCKET_PATH:
                body = raw.decode("utf-8", "replace")
                text, held = await socketio.filter_payload(body, self._pending_cards, self._owed_for(phone, request))
                for why, event, _ in held:
                    logger.info("held back %s from phone %s: %s", event, phone.id, why)
                if text != body and not text:
                    return web.Response(text="ok", content_type="text/plain")
                data = raw if text == body else text.encode("utf-8")
            else:
                try:
                    why = code_routes.body_refusal(path, json.loads(raw))
                except ValueError:
                    why = None
                if why:
                    return self._no_code(phone, why, request)
                data = raw
            headers["Content-Length"] = str(len(data))
        try:
            upstream = await self._session.request(request.method, url, headers=headers, data=data,
                                                   allow_redirects=False)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            return _refuse(502, "backend_unreachable", BACKEND_DOWN)
        try:
            response = web.StreamResponse(status=upstream.status, reason=upstream.reason)
            for k, v in upstream.headers.items():
                if k.lower() not in _DROP_BACK:
                    response.headers.add(k, v)
            if "Content-Length" in upstream.headers and request.method != "HEAD":
                response.content_length = int(upstream.headers["Content-Length"])
            await response.prepare(request)
            async for chunk in upstream.content.iter_any():
                await response.write(chunk)
            await response.write_eof()
            return response
        finally:
            upstream.release()

    def _no_code(self, phone: Phone, why: str, request: Optional[web.Request] = None) -> web.Response:
        if request is not None:
            # Says which action a phone was refused, for the person reading the log after "it did nothing".
            logger.info("held back %s %s from phone %s: %s", request.method, request.path, phone.id, why)
        return _refuse(403, "phone_code_not_allowed", NO_CODE.replace("{phone}", phone.name.replace("{", "(").replace("}", ")")),
                       reason=why, switch=SWITCH)

    def _owed_for(self, phone: Phone, request: web.Request) -> socketio.Owed:
        key = (phone.id, request.query.get("sid", ""))
        owed = self._owed.pop(key, None) or socketio.Owed()
        self._owed[key] = owed
        while len(self._owed) > _OWED_SESSIONS:
            # Oldest first: a session re-enters at the end each time it posts.
            self._owed.pop(next(iter(self._owed)))
        return owed

    @staticmethod
    async def _read_limited(request: web.Request) -> Optional[bytes]:
        chunks, size = [], 0
        async for chunk in request.content.iter_any():
            size += len(chunk)
            if size > _READ_LIMIT:
                return None
            chunks.append(chunk)
        return b"".join(chunks)

    async def _pending_cards(self, session_id: str) -> object:
        """The tool card waiting in a chat, as the backend lists it; None when it cannot be read."""
        headers = {"X-API-Key": self.machine_key.get()} if self.machine_key.get() else {}
        try:
            async with self._session.get(f"{self.backend_url}/api/chat/pending-approvals",
                                         params={"session_id": session_id}, headers=headers,
                                         timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status != 200:
                    return None
                return (await r.json(content_type=None)).get("pending")
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, AttributeError, OSError):
            return None

    async def _forward_websocket(self, request: web.Request, phone: Phone) -> web.StreamResponse:
        url = self.backend_url.replace("http", "ws", 1) + request.rel_url.raw_path_qs
        headers = self._upstream_headers(request, phone, _WS_DROP)
        protocols = [p.strip() for p in request.headers.get("Sec-WebSocket-Protocol", "").split(",") if p.strip()]
        try:
            upstream = await self._session.ws_connect(url, headers=headers, protocols=protocols,
                                                      autoping=False, max_msg_size=0, heartbeat=None)
        except aiohttp.WSServerHandshakeError as e:
            return _refuse(e.status or 502, "backend_refused", "The machine did not open the live connection.")
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            return _refuse(502, "backend_unreachable", BACKEND_DOWN)
        downstream = web.WebSocketResponse(autoping=False, max_msg_size=0,
                                           protocols=[upstream.protocol] if upstream.protocol else ())
        await downstream.prepare(request)
        self._sockets.setdefault(phone.id, set()).add(downstream)
        self._socket_needs[downstream] = self.needed(request)

        async def pump(src, dst, from_phone: bool):
            owed = socketio.Owed()
            async for msg in src:
                if from_phone and msg.type in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                    self.store.seen(phone)
                if msg.type == aiohttp.WSMsgType.TEXT:
                    # The switch is read per message, so turning it on or off applies to an open connection.
                    held = None
                    if from_phone and not phone.allow_code:
                        held = await socketio.refusal(msg.data, self._pending_cards)
                    if from_phone:
                        owed.text(msg.data, held is not None)
                    if held is not None:
                        why, event, namespace = held
                        logger.info("held back %s from phone %s: %s", event, phone.id, why)
                        message = NO_CODE.format(machine=netinfo.machine_name(), phone=phone.name.replace("{", "(").replace("}", ")"))
                        await src.send_str(socketio.refusal_frame(namespace, message, event))
                        continue
                    await dst.send_str(msg.data)
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    # Only attachments of an event that was read and passed on go through.
                    if from_phone and not owed.binary_passes() and not phone.allow_code:
                        logger.info("held back a binary frame from phone %s: its event was held back, or none announced it", phone.id)
                        continue
                    await dst.send_bytes(msg.data)
                elif msg.type == aiohttp.WSMsgType.PING:
                    await dst.ping(msg.data)
                elif msg.type == aiohttp.WSMsgType.PONG:
                    await dst.pong(msg.data)
                else:
                    break

        tasks = [asyncio.ensure_future(pump(downstream, upstream, True)),
                 asyncio.ensure_future(pump(upstream, downstream, False))]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            self._sockets.get(phone.id, set()).discard(downstream)
            self._socket_needs.pop(downstream, None)
            await upstream.close()
            if not downstream.closed:
                await downstream.close()
        return downstream
