"""The service follows Guaardvark's Network Access: which door phones may use, live
connections, the page's Tailscale actions and Install."""
import asyncio
import socket

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web

from gvremote import config, netinfo
from gvremote.admin import SECRET_HEADER, Admin
from gvremote.machine_key import MachineKey
from gvremote.network_access import (INTERNET, LOCAL, OFF, REFUSED_CODE, UNKNOWN_CODE, NetworkAccess,
                                     follow)
from gvremote.proxy import Proxy
from gvremote.store import Store
from gvremote.tailscale import Tailscale


class Mode:
    """Stands in for the backend's answer."""

    def __init__(self, value=None, error=None):
        self.value, self.error = value, error

    async def __call__(self):
        if self.error is not None:
            raise self.error
        return self.value


async def _serve(app, host="127.0.0.1"):
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, 0)
    await site.start()
    return runner, runner.addresses[0][1]


async def _ws_echo(request):
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    async for msg in ws:
        if msg.type == aiohttp.WSMsgType.TEXT:
            await ws.send_str("echo:" + msg.data)
    return ws


@pytest_asyncio.fixture
async def rig(tmp_path):
    backend = web.Application()
    backend.router.add_get("/socket.io/", _ws_echo)
    backend.router.add_route("*", "/{tail:.*}", lambda r: web.json_response({"path": r.path,
                                                                             "xff": r.headers.get("X-Forwarded-For")}))
    backend_runner, backend_port = await _serve(backend)

    mode = Mode(LOCAL)
    network = NetworkAccess("http://127.0.0.1:1", fetch=mode)
    store = Store(tmp_path / "state.json")
    # Two listeners on one proxy, as the service runs it: the home door and the Tailscale handoff.
    proxy = Proxy(store, MachineKey(None, {"GUAARDVARK_API_KEY": "k"}), f"http://127.0.0.1:{backend_port}",
                  network=network)
    app = proxy.app()
    runner = web.AppRunner(app)
    await runner.setup()
    home = web.TCPSite(runner, "127.0.0.1", 0)
    await home.start()
    tail = web.TCPSite(runner, "127.0.0.1", 0)
    await tail.start()
    home_port, tail_port = runner.addresses[0][1], runner.addresses[1][1]
    proxy.tailnet_port = tail_port
    code, _ = store.new_code()
    _, token = store.redeem(code, "Phone", "10.42.0.7")
    async with aiohttp.ClientSession(headers={"X-API-Key": token}) as session:
        yield {"session": session, "home": f"http://127.0.0.1:{home_port}", "tail": f"http://127.0.0.1:{tail_port}",
               "network": network, "mode": mode, "proxy": proxy}
    await runner.cleanup()
    await backend_runner.cleanup()


@pytest.mark.asyncio
async def test_nothing_is_let_through_before_the_mode_is_known(rig):
    for door in ("home", "tail"):
        async with rig["session"].get(rig[door] + "/api/version") as r:
            body = await r.json()
            assert r.status == 503 and body["code"] == UNKNOWN_CODE and "path" not in body


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,home,away", [(OFF, False, False), (LOCAL, True, False), (INTERNET, True, True)])
async def test_each_door_follows_the_mode(rig, mode, home, away):
    rig["mode"].value = mode
    await rig["network"].refresh()
    for door, open_ in (("home", home), ("tail", away)):
        async with rig["session"].get(rig[door] + "/api/version") as r:
            body = await r.json()
            if open_:
                assert r.status == 200 and body["path"] == "/api/version"
            else:
                assert r.status == 403 and body["code"] == REFUSED_CODE
                assert "Network Access" in body["error"] and body["machine"] in body["error"]


@pytest.mark.asyncio
async def test_the_phone_address_reaches_the_backend(rig):
    rig["mode"].value = INTERNET
    await rig["network"].refresh()
    async with rig["session"].get(rig["home"] + "/api/version") as r:
        assert (await r.json())["xff"] == "127.0.0.1"
    async with rig["session"].get(rig["tail"] + "/api/version", headers={"X-Forwarded-For": "100.101.102.103"}) as r:
        assert (await r.json())["xff"] == "100.101.102.103"


@pytest.mark.asyncio
async def test_a_mode_change_closes_live_connections_it_no_longer_allows(rig):
    rig["mode"].value = INTERNET
    await rig["network"].refresh()
    home = await rig["session"].ws_connect(rig["home"] + "/socket.io/")
    away = await rig["session"].ws_connect(rig["tail"] + "/socket.io/")
    rig["mode"].value = LOCAL
    await rig["network"].refresh()
    assert await rig["proxy"].apply_network_access() == 1
    msg = await asyncio.wait_for(away.receive(), 5)
    assert msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING)
    await home.send_str("hi")
    assert (await asyncio.wait_for(home.receive(), 5)).data == "echo:hi"
    await home.close()


@pytest.mark.asyncio
async def test_a_backend_that_stops_answering_leaves_the_last_mode():
    mode = Mode(LOCAL)
    network = NetworkAccess("http://127.0.0.1:1", fetch=mode)
    await network.refresh()
    mode.error = aiohttp.ClientConnectionError("refused")
    assert await network.refresh() == LOCAL
    assert network.allows(LOCAL) and not network.allows(INTERNET) and network.last_error


@pytest.mark.asyncio
async def test_a_backend_without_the_setting_counts_as_internet():
    backend = web.Application()
    runner, port = await _serve(backend)  # every path 404s
    network = NetworkAccess(f"http://127.0.0.1:{port}")
    try:
        assert await network.refresh() == INTERNET
        assert network.supported is False
    finally:
        await network.close()
        await runner.cleanup()


@pytest.mark.asyncio
async def test_the_mode_is_read_from_the_settings_route():
    backend = web.Application()
    backend.router.add_get("/api/settings/network_access",
                           lambda r: web.json_response({"success": True, "data": {"mode": "local"}}))
    runner, port = await _serve(backend)
    network = NetworkAccess(f"http://127.0.0.1:{port}")
    try:
        assert await network.refresh() == LOCAL and network.supported
    finally:
        await network.close()
        await runner.cleanup()


@pytest.mark.asyncio
async def test_follow_reports_each_change_once():
    mode = Mode(OFF)
    network = NetworkAccess("http://127.0.0.1:1", fetch=mode)
    seen, stop = [], asyncio.Event()

    async def on_change(old, new):
        seen.append((old, new))
        if new == OFF:
            mode.value = INTERNET
        else:
            stop.set()

    await asyncio.wait_for(follow(network, on_change, stop, interval=0.01), 5)
    assert seen == [(None, OFF), (OFF, INTERNET)]


# ---- the page at the machine ---------------------------------------------------------

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest_asyncio.fixture
async def page(tmp_path):
    port = _free_port()
    cfg = config.load({"GUAARDVARK_REMOTE_DATA": str(tmp_path), "GUAARDVARK_REMOTE_ADMIN_PORT": str(port)})
    mode = Mode(LOCAL)
    network = NetworkAccess("http://127.0.0.1:1", fetch=mode)
    await network.refresh()
    store = Store(tmp_path / "state.json")
    proxy = Proxy(store, MachineKey(None, {}), "http://127.0.0.1:1", network=network)
    admin = Admin(cfg, store, Tailscale(cfg), proxy)
    runner = web.AppRunner(admin.app())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    headers = {SECRET_HEADER: admin.secret}
    async with aiohttp.ClientSession() as session:
        yield {"session": session, "url": f"http://127.0.0.1:{port}", "headers": headers, "mode": mode,
               "network": network, "admin": admin}
    await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/admin/install", "/admin/tailscale/start", "/admin/tailscale/login",
                                  "/admin/tailscale/serve-on", "/admin/tailscale/logout"])
async def test_tailscale_waits_for_internet(page, path):
    async with page["session"].post(page["url"] + path, headers=page["headers"]) as r:
        body = await r.json()
        assert r.status == 409 and body["code"] == "network_access_off"
        assert "set to Local network" in body["error"] and "Internet" in body["error"]


@pytest.mark.asyncio
async def test_the_page_shows_the_mode(page):
    async with page["session"].get(page["url"] + "/admin/state", headers=page["headers"]) as r:
        na = (await r.json())["network_access"]
    assert na["mode"] == LOCAL and na["home"] and not na["away"]
    assert "home network only" in na["note"]


@pytest.mark.asyncio
async def test_no_qr_code_while_phones_are_kept_out(page, monkeypatch):
    monkeypatch.setattr(netinfo, "lan_addresses", lambda limit=3: ["192.168.1.5"])
    page["admin"].fingerprint = "ab" * 32
    page["mode"].value = OFF
    await page["network"].refresh()
    async with page["session"].post(page["url"] + "/admin/pair", headers=page["headers"]) as r:
        body = await r.json()
        assert r.status == 409 and body["code"] == "network_access_off" and "svg" not in body
    page["mode"].value = LOCAL
    await page["network"].refresh()
    async with page["session"].post(page["url"] + "/admin/pair", headers=page["headers"]) as r:
        body = await r.json()
        assert r.status == 200 and body["lan"] == ["https://192.168.1.5:8211"] and body["remote"] is None
