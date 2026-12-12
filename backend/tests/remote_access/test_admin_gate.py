import socket

import pytest
import pytest_asyncio
from aiohttp import ClientSession, web

from gvremote import config
from gvremote.admin import SECRET_HEADER, Admin, at_this_machine
from gvremote.machine_key import MachineKey
from gvremote.proxy import PHONE_HEADER, Proxy
from gvremote.store import Store
from gvremote.tailscale import Tailscale

PORT = 8212
HOST = f"127.0.0.1:{PORT}"


@pytest.mark.parametrize("peer", ["127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_loopback_with_a_local_host_header_is_the_machine(peer):
    assert at_this_machine(peer, HOST, {}, PORT)
    assert at_this_machine(peer, f"localhost:{PORT}", {}, PORT)


@pytest.mark.parametrize("peer", ["10.42.0.7", "192.168.1.20", "100.64.0.9", "8.8.8.8", "", None, "garbage"])
def test_any_other_peer_is_not_the_machine(peer):
    assert not at_this_machine(peer, HOST, {}, PORT)


@pytest.mark.parametrize("host", ["evil.example:8212", "10.42.0.1:8212", "box.tail1234.ts.net", "127.0.0.1:5000", "", None])
def test_a_foreign_host_header_is_refused(host):
    assert not at_this_machine("127.0.0.1", host, {}, PORT)


@pytest.mark.parametrize("header", ["X-Forwarded-For", "Forwarded", "X-Real-IP", "Tailscale-User-Login", PHONE_HEADER])
def test_a_forwarded_request_is_not_the_machine(header):
    """`tailscale serve` and the phone proxy both connect from loopback; their headers give them away."""
    assert not at_this_machine("127.0.0.1", HOST, {header: "x"}, PORT)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest_asyncio.fixture
async def admin(tmp_path):
    port = _free_port()
    cfg = config.load({"GUAARDVARK_REMOTE_DATA": str(tmp_path), "GUAARDVARK_REMOTE_ADMIN_PORT": str(port)})
    store = Store(cfg.state_file)
    proxy = Proxy(store, MachineKey(None, {}), "http://127.0.0.1:1")
    service = Admin(cfg, store, Tailscale(cfg), proxy)
    runner = web.AppRunner(service.app())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    async with ClientSession() as session:
        yield service, session, f"http://127.0.0.1:{port}"
    await runner.cleanup()


@pytest.mark.asyncio
async def test_pairing_needs_the_admin_secret(admin):
    service, session, base = admin
    async with session.post(f"{base}/admin/pair") as r:
        assert r.status == 403 and (await r.json())["code"] == "admin_secret_required"
    async with session.post(f"{base}/admin/pair", headers={SECRET_HEADER: "guess"}) as r:
        assert r.status == 403
    async with session.get(f"{base}/admin/state") as r:
        assert r.status == 403


@pytest.mark.asyncio
async def test_forwarded_and_rebound_requests_get_no_page_and_no_code(admin):
    service, session, base = admin
    good = {SECRET_HEADER: service.secret}
    for extra in ({"X-Forwarded-For": "100.64.0.9"}, {"Host": "evil.example"}, {PHONE_HEADER: "abc"}):
        async with session.get(f"{base}/", headers=extra) as r:
            assert r.status == 403 and service.secret not in await r.text()
        async with session.post(f"{base}/admin/pair", headers={**good, **extra}) as r:
            assert r.status == 403 and (await r.json())["code"] == "at_machine_only"


@pytest.mark.asyncio
async def test_page_and_state_at_the_machine(admin, monkeypatch):
    service, session, base = admin
    monkeypatch.setattr("gvremote.netinfo.lan_addresses", lambda limit=3: ["10.42.0.1"])
    good = {SECRET_HEADER: service.secret}
    # No certificate yet means no home-network listener, so there is no address to pair at.
    async with session.post(f"{base}/admin/pair", headers=good) as r:
        assert r.status == 409
    service.fingerprint = "f" * 43
    async with session.get(f"{base}/") as r:
        assert r.status == 200 and service.secret in await r.text()
        assert "frame-ancestors" in r.headers["Content-Security-Policy"]
    async with session.post(f"{base}/admin/pair", headers=good) as r:
        body = await r.json()
        assert r.status == 200 and body["svg"].startswith("<svg") and body["lan"] == [f"https://10.42.0.1:{service.cfg.proxy_port}"]
    async with session.get(f"{base}/admin/state", headers=good) as r:
        state = await r.json()
        assert state["pairing"]["state"] == "open" and state["tailscale"]["state"] == "not_installed"
    async with session.post(f"{base}/admin/pair/cancel", headers=good) as r:
        assert r.status == 200
    async with session.get(f"{base}/admin/state", headers=good) as r:
        assert (await r.json())["pairing"] is None


@pytest.mark.asyncio
async def test_the_code_switch_is_per_phone_and_off_until_set(admin):
    service, session, base = admin
    phones = []
    for name in ("One", "Two"):
        code, _ = service.store.new_code()
        phones.append(service.store.redeem(code, name, "10.42.0.7")[0])
    assert [p.allow_code for p in phones] == [False, False]
    good = {SECRET_HEADER: service.secret}
    async with session.post(f"{base}/admin/phones/{phones[0].id}/allow-code", json={"allow": True}) as r:
        assert r.status == 403
    async with session.post(f"{base}/admin/phones/{phones[0].id}/allow-code", json={"allow": "yes"}, headers=good) as r:
        assert r.status == 400
    async with session.post(f"{base}/admin/phones/{phones[0].id}/allow-code", json={"allow": True}, headers=good) as r:
        assert r.status == 200
    async with session.get(f"{base}/admin/state", headers=good) as r:
        listed = {p["name"]: p["allow_code"] for p in (await r.json())["phones"]}
    assert listed == {"One": True, "Two": False}
    async with session.post(f"{base}/admin/phones/nope/allow-code", json={"allow": True}, headers=good) as r:
        assert r.status == 404


@pytest.mark.asyncio
async def test_revoke_from_the_page(admin):
    service, session, base = admin
    code, _ = service.store.new_code()
    phone, token = service.store.redeem(code, "Phone", "10.42.0.7")
    good = {SECRET_HEADER: service.secret}
    async with session.post(f"{base}/admin/phones/{phone.id}/revoke", headers=good) as r:
        assert r.status == 200
    assert service.store.phone_for(token) is None
    async with session.post(f"{base}/admin/phones/{phone.id}/revoke", headers=good) as r:
        assert r.status == 404


def test_the_page_address_is_a_local_host_name():
    assert at_this_machine("127.0.0.1", f"127.0.0.2:{PORT}", {}, PORT, "127.0.0.2")
    assert at_this_machine("::1", f"[::1]:{PORT}", {}, PORT, "::1")
    assert not at_this_machine("127.0.0.1", f"127.0.0.2:{PORT}", {}, PORT)


def _can_bind(host: str) -> bool:
    try:
        with socket.socket() as s:
            s.bind((host, 0))
        return True
    except OSError:
        return False


@pytest_asyncio.fixture
async def two_doors(tmp_path):
    """The service as it runs: /health on 127.0.0.1, the page on 127.0.0.2."""
    if not _can_bind("127.0.0.2"):
        pytest.skip("127.0.0.2 cannot be bound here")
    port = _free_port()
    cfg = config.load({"GUAARDVARK_REMOTE_DATA": str(tmp_path), "GUAARDVARK_REMOTE_ADMIN_PORT": str(port)})
    store = Store(cfg.state_file)
    service = Admin(cfg, store, Tailscale(cfg), Proxy(store, MachineKey(None, {}), "http://127.0.0.1:1"))
    runner = web.AppRunner(service.app())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    from gvremote.server import _listen_for_page
    await _listen_for_page(runner, service, cfg)
    assert service.page_host == "127.0.0.2"
    async with ClientSession() as session:
        yield service, session, port
    await runner.cleanup()


@pytest.mark.asyncio
async def test_the_127_0_0_1_door_has_no_page_and_no_secret(two_doors):
    """A userspace tailscaled hands tailnet devices to 127.0.0.1:<port> with any Host they write."""
    service, session, port = two_doors
    base = f"http://127.0.0.1:{port}"
    async with session.get(f"{base}/health") as r:
        assert r.status == 200 and (await r.json())["page_url"] == f"http://127.0.0.2:{port}/"
    async with session.get(f"{base}/", allow_redirects=False) as r:
        assert r.status == 302 and r.headers["Location"] == f"http://127.0.0.2:{port}/"
        assert service.secret not in await r.text()
    good = {SECRET_HEADER: service.secret}
    for path in ("/admin/state", "/admin/pair"):
        async with session.request("GET" if path.endswith("state") else "POST", f"{base}{path}", headers=good) as r:
            assert r.status == 403 and (await r.json())["code"] == "at_machine_only"


@pytest.mark.asyncio
async def test_the_page_door_serves_the_page(two_doors):
    service, session, port = two_doors
    async with session.get(f"http://127.0.0.2:{port}/") as r:
        assert r.status == 200 and service.secret in await r.text()
    async with session.get(f"http://127.0.0.2:{port}/admin/state", headers={SECRET_HEADER: service.secret}) as r:
        assert r.status == 200
