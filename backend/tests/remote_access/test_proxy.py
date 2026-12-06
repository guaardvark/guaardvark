"""The phone proxy in front of a stand-in backend that reports what reached it."""
import asyncio
import json

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web

from gvremote.machine_key import MachineKey
from gvremote.proxy import PHONE_HEADER, Proxy
from gvremote.store import Store

MACHINE_KEY = "the-machine-key"


async def _echo(request: web.Request) -> web.Response:
    body = await request.read()
    response = web.json_response({
        "path": request.path_qs, "method": request.method, "headers": dict(request.headers),
        "body": body.decode("utf-8", "replace"),
    })
    response.set_cookie("guaardvark_session_abc", "derived-from-the-machine-key")
    return response


async def _ws_echo(request: web.Request) -> web.WebSocketResponse:
    if request.headers.get("X-API-Key") != MACHINE_KEY:
        raise web.HTTPUnauthorized()
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    async for msg in ws:
        if msg.type == aiohttp.WSMsgType.TEXT:
            await ws.send_str("echo:" + msg.data)
    return ws


async def _serve(app: web.Application):
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{runner.addresses[0][1]}"


@pytest_asyncio.fixture
async def rig(tmp_path):
    backend = web.Application(client_max_size=64 << 20)
    backend.router.add_get("/socket.io/", _ws_echo)
    backend.router.add_route("*", "/{tail:.*}", _echo)
    backend_runner, backend_url = await _serve(backend)

    store = Store(tmp_path / "state.json")
    proxy = Proxy(store, MachineKey(None, {"GUAARDVARK_API_KEY": MACHINE_KEY}), backend_url)
    proxy_runner, url = await _serve(proxy.app())
    code, _ = store.new_code()
    phone, token = store.redeem(code, "Phone", "10.42.0.7")
    async with aiohttp.ClientSession() as session:
        yield {"url": url, "session": session, "store": store, "proxy": proxy, "phone": phone, "token": token}
    await proxy_runner.cleanup()
    await backend_runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [
    {},
    {"X-API-Key": "gvp_not-a-real-token"},
    {"X-API-Key": MACHINE_KEY},
    {"Authorization": "Bearer nope"},
    {"Cookie": "guaardvark_session_abc=derived-from-the-machine-key"},
    {PHONE_HEADER: "abc", "X-Forwarded-For": "127.0.0.1"},
])
async def test_requests_without_a_paired_token_are_refused(rig, headers):
    for method, path in (("GET", "/api/version"), ("POST", "/api/chat"), ("GET", "/socket.io/?EIO=4&transport=polling")):
        async with rig["session"].request(method, rig["url"] + path, headers=headers) as r:
            body = await r.json()
            assert r.status == 401 and body["code"] == "phone_not_paired"
            assert "headers" not in body  # nothing came back from the backend


@pytest.mark.asyncio
async def test_token_in_the_query_string_is_not_accepted(rig):
    async with rig["session"].get(f"{rig['url']}/api/version?api_key={rig['token']}&token={rig['token']}") as r:
        assert r.status == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("scheme", ["key", "bearer"])
async def test_a_paired_phone_reaches_the_backend_with_the_machine_key(rig, scheme):
    auth = {"X-API-Key": rig["token"]} if scheme == "key" else {"Authorization": f"Bearer {rig['token']}"}
    spoofed = {PHONE_HEADER: "someone-else", "X-Forwarded-For": "127.0.0.1", "Cookie": "a=b"}
    async with rig["session"].post(f"{rig['url']}/api/docs/query?x=1", json={"q": "hi"}, headers={**auth, **spoofed}) as r:
        assert r.status == 200
        seen = await r.json()
        assert "Set-Cookie" not in r.headers
    h = {k.lower(): v for k, v in seen["headers"].items()}
    assert seen["path"] == "/api/docs/query?x=1" and seen["method"] == "POST" and json.loads(seen["body"]) == {"q": "hi"}
    assert h["x-api-key"] == MACHINE_KEY
    assert h[PHONE_HEADER.lower()] == rig["phone"].id
    assert h["x-forwarded-for"] == "127.0.0.1" and "," not in h["x-forwarded-for"]
    assert "authorization" not in h and "cookie" not in h
    assert rig["token"] not in json.dumps(seen)


@pytest.mark.asyncio
async def test_without_a_machine_key_nothing_is_added(rig):
    rig["proxy"].machine_key = MachineKey(None, {})
    async with rig["session"].get(f"{rig['url']}/api/version", headers={"X-API-Key": rig["token"]}) as r:
        h = {k.lower(): v for k, v in (await r.json())["headers"].items()}
    assert "x-api-key" not in h and "x-forwarded-for" not in h and h[PHONE_HEADER.lower()] == rig["phone"].id


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api/remote-access/status", "/api/remote-access/phone/other", "/api/auth/key",
                                  "/api/auth/key/rotate"])
async def test_a_paired_phone_cannot_reach_the_pairing_or_key_routes(rig, path):
    for method in ("GET", "POST", "PUT", "DELETE"):
        async with rig["session"].request(method, rig["url"] + path, headers={"X-API-Key": rig["token"]}) as r:
            assert r.status in (403, 405) and "headers" not in await r.json(content_type=None)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/api//remote-access/status", "/api/x/../remote-access/status", "/api/./auth/key"])
async def test_paths_that_dodge_the_check_are_refused(rig, path):
    url = aiohttp.client.URL(rig["url"] + path, encoded=True)
    async with rig["session"].get(url, headers={"X-API-Key": rig["token"]}) as r:
        assert r.status in (400, 403) and "headers" not in await r.json()


@pytest.mark.asyncio
async def test_sign_in_is_answered_here_and_gives_no_backend_cookie(rig):
    async with rig["session"].post(f"{rig['url']}/api/auth/session", json={"key": rig["token"]},
                                   headers={"X-API-Key": rig["token"]}) as r:
        assert r.status == 200 and await r.json() == {"session": True}
        assert "Set-Cookie" not in r.headers
    async with rig["session"].post(f"{rig['url']}/api/auth/session", json={"key": rig["token"]}) as r:
        assert r.status == 401


@pytest.mark.asyncio
async def test_revoking_cuts_the_phone_off_at_once(rig):
    auth = {"X-API-Key": rig["token"]}
    async with rig["session"].get(f"{rig['url']}/api/version", headers=auth) as r:
        assert r.status == 200
    ws = await rig["session"].ws_connect(f"{rig['url']}/socket.io/?EIO=4&transport=websocket", headers=auth)
    await ws.send_str("hello")
    assert (await ws.receive(timeout=5)).data == "echo:hello"

    assert await rig["proxy"].revoke(rig["phone"].id) is True

    closed = await ws.receive(timeout=5)
    assert closed.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED)
    async with rig["session"].get(f"{rig['url']}/api/version", headers=auth) as r:
        body = await r.json()
        assert r.status == 401 and body["credential_rejected"] is True
    with pytest.raises(aiohttp.WSServerHandshakeError) as e:
        await rig["session"].ws_connect(f"{rig['url']}/socket.io/?EIO=4&transport=websocket", headers=auth)
    assert e.value.status == 401


@pytest.mark.asyncio
async def test_websocket_without_a_token_is_refused(rig):
    for headers in ({}, {"X-API-Key": "gvp_wrong"}, {"X-API-Key": MACHINE_KEY}):
        with pytest.raises(aiohttp.WSServerHandshakeError) as e:
            await rig["session"].ws_connect(f"{rig['url']}/socket.io/?EIO=4&transport=websocket", headers=headers)
        assert e.value.status == 401


@pytest.mark.asyncio
async def test_pairing_over_http_and_forgetting(rig):
    store, url, session = rig["store"], rig["url"], rig["session"]
    code, _ = store.new_code()
    async with session.post(f"{url}/api/remote-access/phone/redeem", json={"code": code, "device_name": "Pixel"}) as r:
        first = await r.json()
        assert r.status == 200 and first["token"].startswith("gvp_") and first["name"] == "Pixel"
    async with session.post(f"{url}/api/remote-access/phone/redeem", json={"code": code}) as r:
        assert r.status == 400 and (await r.json())["code"] == "code_used"
    async with session.post(f"{url}/api/remote-access/phone/redeem", data=b"not json") as r:
        assert r.status == 400
    auth = {"X-API-Key": first["token"]}
    async with session.get(f"{url}/api/remote-access/phone/me", headers=auth) as r:
        me = await r.json()
        assert me["phone_id"] == first["phone_id"] and me["remote"] is None
    async with session.post(f"{url}/api/remote-access/phone/forget", headers=auth) as r:
        assert r.status == 200
    async with session.get(f"{url}/api/remote-access/phone/me", headers=auth) as r:
        assert r.status == 401
    # The first phone is untouched by the second one leaving.
    async with session.get(f"{url}/api/version", headers={"X-API-Key": rig["token"]}) as r:
        assert r.status == 200


@pytest.mark.asyncio
async def test_a_peer_outside_the_local_network_is_refused(rig, monkeypatch):
    monkeypatch.setattr("gvremote.netinfo.is_local_network", lambda address: False)
    async with rig["session"].get(f"{rig['url']}/api/version", headers={"X-API-Key": rig["token"]}) as r:
        assert r.status == 403 and (await r.json())["code"] == "not_local_network"


@pytest.mark.asyncio
async def test_backend_down_is_said_plainly(rig):
    rig["proxy"].backend_url = "http://127.0.0.1:1"
    async with rig["session"].get(f"{rig['url']}/api/version", headers={"X-API-Key": rig["token"]}) as r:
        assert r.status == 502 and (await r.json())["code"] == "backend_unreachable"


@pytest.mark.asyncio
async def test_large_bodies_pass_in_both_directions(rig):
    """An upload bigger than the proxy's own JSON limit, and its echo back, arrive whole."""
    payload = ("0123456789abcdef" * 65536 * 3)  # 3 MiB
    async with rig["session"].post(f"{rig['url']}/api/files/upload", data=payload.encode(),
                                   headers={"X-API-Key": rig["token"], "Content-Type": "application/octet-stream"}) as r:
        assert r.status == 200
        seen = await r.json()
    assert seen["body"] == payload
    assert {k.lower(): v for k, v in seen["headers"].items()}["content-length"] == str(len(payload))
