"""Routes, bodies and live messages that run code are held back from a phone until its switch is on."""
import json

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web

from gvremote import code_routes, socketio
from gvremote.machine_key import MachineKey
from gvremote.proxy import Proxy
from gvremote.store import Store

REFUSED = [
    ("POST", "/api/code-execution/python"), ("POST", "/api/code-execution/shell"), ("POST", "/api/code-execution/build"),
    ("POST", "/api/code-execution/format"), ("POST", "/api/tools/execute"), ("POST", "/api/tools/execute/"),
    ("POST", "/api/tools/route-and-execute"), ("POST", "/api/chat/unified/direct-tool"), ("POST", "/api/agents/execute"),
    ("POST", "/api/agent/chat"), ("POST", "/api/orchestrator/execute"), ("POST", "/api/automation/mcp/execute"),
    ("PUT", "/api/automation/mcp/servers/evil"), ("POST", "/api/automation/mcp/connect"),
    ("POST", "/api/swarm/launch"), ("POST", "/api/swarm/merge"), ("POST", "/api/swarm/cleanup"),
    ("POST", "/api/swarm/abc/bus/broadcast"), ("POST", "/api/swarm/templates/save"),
    ("POST", "/api/agent-control/execute"), ("POST", "/api/agent-control/learn/input"),
    ("PUT", "/api/agent-control/learn/demonstrations/7/steps"), ("POST", "/api/agent-control/learn/demonstrations/7/attempt"),
    ("POST", "/api/agent-control/learn/attempt/respond"), ("POST", "/api/agent-control/install-display"),
    ("POST", "/api/self-improvement/pending-fixes/3/apply"), ("POST", "/api/self-improvement/task"),
    ("POST", "/api/self-improvement/trigger"), ("POST", "/api/self-code/propose-edit"), ("POST", "/api/self-edits/9/revert"),
    ("POST", "/api/system-map/findings/4/dispatch"), ("POST", "/api/files/write"), ("POST", "/api/files/create"),
    ("POST", "/api/files/rename"), ("POST", "/api/scheduler/tasks"), ("POST", "/api/scheduler/execute/2"),
    ("POST", "/api/interconnector/updates/apply"), ("POST", "/api/interconnector/config"),
    ("GET", "/api/backups"), ("POST", "/api/backups/restore"), ("GET", "/api/meta/backup/x"),
    ("POST", "/api/meta/diagnostics/restore"), ("POST", "/api/meta/run-tests"), ("POST", "/api/meta/selftest"),
    ("POST", "/api/settings/inbound_guard"), ("POST", "/api/settings/inbound_guard/scans/5/approve"),
    ("POST", "/api/settings/chat_tools_always_approved"), ("POST", "/api/settings/confine_tool_paths"),
    ("POST", "/api/settings/model_code_network"), ("POST", "/api/reboot"), ("POST", "/api/reboot/stream"),
    ("POST", "/api/plugins/zvec_grep/install"), ("POST", "/api/plugins/comfyui/update"),
    ("POST", "/api/plugins/comfyui/update/repair"), ("PUT", "/api/plugins/ollama/config"), ("POST", "/api/plugins/refresh"),
    ("POST", "/api/training/libraries/install"), ("POST", "/api/voice/install-whisper"),
    ("POST", "/api/batch-image/models/from-hf"), ("POST", "/api/batch-video/models/from-hf"),
    ("POST", "/api/batch-video/models/user"),
    ("POST", "/api/agent-undo/a1b2/undo"), ("POST", "/api/settings/agent_taint_approval"),
    ("POST", "/api/agent-browser/install"),
    # Routes that change the machine without running the phone's own code.
    ("POST", "/api/settings/network_access"), ("POST", "/api/settings/web_access"),
    ("POST", "/api/auth/network-access"), ("POST", "/api/auth/trust-local-network"), ("POST", "/api/claude/config"),
    ("POST", "/api/update/apply"), ("POST", "/api/meta/docling/install"),
    ("POST", "/api/cast-library/train-adapter/install"),
    # A write the backend gained after the reviewed list was written.
    ("POST", "/api/brand-new/thing"), ("DELETE", "/api/chat/unified/brand-new"),
    ("POST", "/api/agent-control/start-display"), ("POST", "/api/agent-control/capture"),
    ("POST", "/api/agent-control/capture/raw"), ("POST", "/api/agent-control/calibrate"),
    ("POST", "/api/agent-control/learn/start"), ("POST", "/api/websites/3/code-run"),
    ("POST", "/api/meta/selftest/start"), ("POST", "/api/video-editor/open-in-shotcut"),
    ("POST", "/api/varkvid/runs/r1/open/wide"),
]
ALLOWED = [
    ("GET", "/api/version"), ("POST", "/api/chat/unified"), ("GET", "/api/tools/execute_python"),
    ("GET", "/api/settings/chat_tools_always_approved"), ("GET", "/api/settings/inbound_guard/scans"),
    ("GET", "/api/swarm/status"), ("POST", "/api/swarm/cancel"), ("GET", "/api/self-improvement/status"),
    ("POST", "/api/plugins/comfyui/start"), ("POST", "/api/plugins/comfyui/stop"), ("POST", "/api/plugins/ollama/enable"),
    ("GET", "/api/plugins/zvec_grep/install"), ("POST", "/api/agent-control/kill"), ("POST", "/api/agent-control/stop-display"),
    ("POST", "/api/agent-control/steer"), ("DELETE", "/api/files/document/3"), ("POST", "/api/files/bulk-delete"),
    ("POST", "/api/training/jobs"), ("POST", "/api/batch-image/generate/prompts"),
    # Catalogue model downloads and research runs run nothing the phone supplies.
    ("POST", "/api/training/base-models/install"), ("POST", "/api/voice/install-whisper-model"),
    ("POST", "/api/batch-video/models/download"), ("POST", "/api/ollama-models/pull"),
    ("POST", "/api/autoresearch/start"), ("POST", "/api/autoresearch/promotions/4/activate"),
    # Not the backend's API, and reads of anything.
    ("POST", "/socket.io/"), ("GET", "/api/brand-new/thing"),
    ("POST", "/api/chat/plans/3/reject"), ("GET", "/api/interconnector/status"),
    ("POST", "/api/autoresearch/stop"), ("POST", "/api/update/check"), ("GET", "/api/settings/network_access"),
    ("POST", "/api/upscaling/models/download/cancel"), ("DELETE", "/api/batch-video/models/user/7"),
    ("POST", "/api/tasks"),
]


def test_another_extensions_write_passes_only_when_its_manifest_lists_it():
    listed = code_routes.parse_lines(["POST /api/sample-extension/jobs/<job_id>/cancel", "POST /api/swarm/launch",
                                      "POST /api/files/write", "not a line", 7])
    ext = code_routes.Extensions([(["/api/sample-extension/"], listed)])
    assert code_routes.refusal("POST", "/api/sample-extension/jobs") == code_routes.UNREVIEWED
    assert code_routes.refusal("POST", "/api/sample-extension/jobs/7/cancel", ext) is None
    assert code_routes.refusal("POST", "/api/sample-extension/jobs", ext) == code_routes.UNDECLARED
    assert code_routes.refusal("GET", "/api/sample-extension/jobs", ext) is None
    assert code_routes.refusal("POST", "/api/sample-extension-two/jobs", ext) == code_routes.UNREVIEWED
    # A manifest cannot open a route outside its own prefixes, and a rule still comes first.
    assert sorted(ext.misplaced) == ["POST /api/files/write", "POST /api/swarm/launch"]
    assert code_routes.refusal("POST", "/api/swarm/launch", ext) == code_routes.SWARM
    greedy = code_routes.Extensions([(["/api/swarm"], code_routes.parse_lines(["POST /api/swarm/launch"]))])
    assert code_routes.refusal("POST", "/api/swarm/launch", greedy) == code_routes.SWARM
    # This extension's own prefix is never another extension's to open.
    assert code_routes.Extensions([([code_routes.OWN_PREFIX], set())]).prefixes == ()


def test_reads_that_show_the_screen_or_the_machines_files_are_held_back():
    assert code_routes.refusal("GET", "/api/agent-control/stream") == code_routes.SCREEN
    assert code_routes.refusal("GET", "/api/training/datasets/inspect") == code_routes.FILES
    assert code_routes.refusal("GET", "/api/interconnector/sync/files/pull") == code_routes.SYNC
    assert code_routes.refusal("GET", "/api/interconnector/sync/pull") == code_routes.SYNC
    # A read nobody has listed still passes: the audit names it, the proxy does not hold it.
    assert code_routes.refusal("GET", "/api/brand-new/list") is None
    assert code_routes.refusal("GET", "/api/agent-control/status") is None


def test_events_are_held_back_passed_or_unreviewed():
    assert code_routes.event_refusal("agent:step_confirm") == code_routes.STEP
    assert code_routes.event_refusal("agent:learning_answer") == code_routes.DESKTOP
    assert code_routes.event_refusal("cluster:routing_table") == code_routes.SYNC
    assert code_routes.event_refusal("brand:new") == code_routes.UNREVIEWED_EVENT
    for passes in ("chat:join", "chat:send", "agent:step_correct", "voice:stream_chunk", "subscribe"):
        assert code_routes.event_refusal(passes) is None
    assert not set(code_routes.HELD_EVENTS) & code_routes.SAFE_EVENTS
    assert code_routes.refusal("POST", "/api/swarm/launch", ("/api/swarm",)) == code_routes.SWARM


def test_a_rule_with_a_path_parameter_matches_across_slashes():
    assert code_routes.refusal("DELETE", "/api/batch-video/video/b1/takes/clip.mp4") is None
    assert code_routes.refusal("DELETE", "/api/files/document/3/extra") == code_routes.UNREVIEWED


@pytest.mark.parametrize("method,path,body,held", [
    ("POST", "/api/tasks", {"type": "website_code_swarm", "name": "x"}, True),
    ("PUT", "/api/tasks/4", {"type": "Website_Code_agent"}, True),
    ("POST", "/api/tasks", {"type": "file_generation"}, False),
    ("PUT", "/api/tasks/4", {"name": "renamed"}, False),
])
def test_a_task_typed_as_a_code_run_is_held_back(method, path, body, held):
    assert code_routes.body_is_read(method, path)
    assert bool(code_routes.body_refusal(path, body)) is held



@pytest.mark.parametrize("method,path", REFUSED)
def test_routes_that_run_code_are_listed(method, path):
    assert code_routes.refusal(method, path)


@pytest.mark.parametrize("method,path", ALLOWED)
def test_everyday_routes_are_not(method, path):
    assert code_routes.refusal(method, path) is None


def test_every_rule_has_a_reason_and_a_known_shape():
    for methods, kind, pattern, why in code_routes.RULES:
        assert methods in (code_routes.ANY, code_routes.WRITE) and kind in ("exact", "prefix", "regex")
        assert pattern.startswith(("/api/", "^/api/")) and why.endswith(".")


def test_bodies():
    assert code_routes.body_refusal("/api/chat/unified", {"message": "hi", "options": {"direct_tool": "execute_python"}})
    assert code_routes.body_refusal("/api/chat/unified/", {"direct_tool_params": {"code": "1"}})
    assert code_routes.body_refusal("/api/chat/unified", {"message": "run ls for me", "options": {"plan_mode": True}}) is None
    assert code_routes.body_refusal("/api/chat/plans/4/approve", {"mode": "allow_plan_tools"})
    assert code_routes.body_refusal("/api/chat/plans/4/approve", {"mode": "ask_each"}) is None
    assert code_routes.body_refusal("/api/chat/plans/4/approve", ["not", "an", "object"]) is None


@pytest.mark.parametrize("cards,refused", [
    ([{"tools": ["execute_python"], "approval_id": "a"}], True),
    ([{"tools": ["system_command"]}], True),
    ([{"tools": ["find_files", "edit_code"]}], True),
    ([{"tools": ["some_new_mcp_tool"]}], True),
    ([{"tools": []}], True), ([{}], True), ([], True), (None, True), ("garbage", True),
    ([{"tools": ["find_files"]}], False),
    ([{"tools": ["update_memory", "outreach_post_draft"]}], False),
])
def test_only_cards_made_of_harmless_tools_may_be_approved(cards, refused):
    assert bool(code_routes.card_refusal(cards)) is refused


def _event(name, payload, ack="", namespace=""):
    return "42" + namespace + ack + json.dumps([name, payload])


def test_event_frames_are_read():
    assert socketio.parse_event(_event("chat:send", {"a": 1})) == ("chat:send", [{"a": 1}], "/")
    assert socketio.parse_event(_event("chat:send", {"a": 1}, ack="17")) == ("chat:send", [{"a": 1}], "/")
    assert socketio.parse_event(_event("x", {}, namespace="/chat,")) == ("x", [{}], "/chat")
    assert socketio.parse_event('451-["upload",{"_placeholder":true,"num":0}]')[0] == "upload"
    for other in ("2", "3", "40", "2probe", "41", '43[1]', "", "42", "42{}", '42["x"', "4"):
        assert socketio.parse_event(other) is None


@pytest.mark.asyncio
async def test_which_live_messages_are_held_back():
    async def cards(session):
        return {"code": [{"tools": ["execute_python"]}], "files": [{"tools": ["find_files"]}]}.get(session)

    async def held(frame):
        return await socketio.refusal(frame, cards)

    assert await held(_event("chat:tool_approval_response", {"session_id": "code", "approved": True, "approval_scope": "always"}))
    assert await held(_event("chat:tool_approval_response", {"session_id": "nothing-waiting", "approved": True}))
    assert await held(_event("chat:tool_approval_response", {"approved": True}))
    assert await held(_event("chat:tool_approval_response", {"session_id": "files", "approved": True})) is None
    # Saying no is always allowed.
    assert await held(_event("chat:tool_approval_response", {"session_id": "code", "approved": False})) is None
    assert await held(_event("agent:step_confirm", {"step": 1}))
    assert await held(_event("agent:learning_answer", {"question_id": 1}))
    assert (await held(_event("brand:new", {})))[0] == code_routes.UNREVIEWED_EVENT
    assert await held(_event("chat:send", {"message": "x", "options": {"direct_tool": "system_command"}}))
    assert await held(_event("chat:send", {"message": "what is on my calendar"})) is None
    for passes in (_event("chat:join", {"session_id": "code"}), _event("chat:abort", {}), "2", "3probe", "40"):
        assert await held(passes) is None
    kept, dropped = await socketio.filter_payload(socketio.SEPARATOR.join(
        [_event("chat:join", {"session_id": "code"}), _event("agent:step_confirm", {}), "2"]), cards)
    assert kept == socketio.SEPARATOR.join([_event("chat:join", {"session_id": "code"}), "2"]) and len(dropped) == 1


# ── through the proxy ────────────────────────────────────────────────────────

async def _echo(request: web.Request) -> web.Response:
    return web.json_response({"reached": request.path, "body": (await request.read()).decode()})


async def _pending(request: web.Request) -> web.Response:
    waiting = {"code": [{"tools": ["execute_python"]}], "files": [{"tools": ["find_files"]}]}
    return web.json_response({"pending": waiting.get(request.query.get("session_id"), [])})


async def _ws(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    async for msg in ws:
        if msg.type == aiohttp.WSMsgType.TEXT:
            await ws.send_str("backend got:" + msg.data)
    return ws


@pytest_asyncio.fixture
async def rig(tmp_path):
    backend = web.Application()
    backend.router.add_get("/api/chat/pending-approvals", _pending)
    backend.router.add_get("/socket.io/", _ws)
    backend.router.add_route("*", "/{tail:.*}", _echo)
    runners = []
    for app in (backend,):
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        runners.append(runner)
    store = Store(tmp_path / "state.json")
    proxy = Proxy(store, MachineKey(None, {"GUAARDVARK_API_KEY": "k"}), f"http://127.0.0.1:{runners[0].addresses[0][1]}")
    runner = web.AppRunner(proxy.app())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    runners.append(runner)
    code, _ = store.new_code()
    phone, token = store.redeem(code, "Kim's phone", "10.42.0.7")
    async with aiohttp.ClientSession(headers={"X-API-Key": token}) as session:
        yield {"url": f"http://127.0.0.1:{runner.addresses[0][1]}", "session": session, "store": store, "phone": phone}
    for r in reversed(runners):
        await r.cleanup()


@pytest.mark.asyncio
async def test_a_code_route_is_refused_then_allowed_by_the_switch(rig):
    s, url = rig["session"], rig["url"]
    async with s.post(f"{url}/api/code-execution/python", json={"code": "print(1)"}) as r:
        body = await r.json()
        assert r.status == 403 and body["code"] == "phone_code_not_allowed" and "reached" not in body
        assert "Allow running code" in body["error"] and "Kim's phone" in body["error"] and body["reason"]
    async with s.get(f"{url}/api/version") as r:
        assert r.status == 200
    rig["store"].set_allow_code(rig["phone"].id, True)
    async with s.post(f"{url}/api/code-execution/python", json={"code": "print(1)"}) as r:
        assert r.status == 200 and (await r.json())["reached"] == "/api/code-execution/python"
    rig["store"].set_allow_code(rig["phone"].id, False)
    async with s.post(f"{url}/api/code-execution/python", json={"code": "print(1)"}) as r:
        assert r.status == 403


@pytest.mark.asyncio
async def test_the_switch_never_opens_pairing_or_key_routes(rig):
    rig["store"].set_allow_code(rig["phone"].id, True)
    for path in ("/api/remote-access/status", "/api/auth/key"):
        async with rig["session"].post(rig["url"] + path) as r:
            assert r.status == 403 and (await r.json())["code"] == "at_machine_only"


@pytest.mark.asyncio
async def test_chat_and_plan_bodies(rig):
    s, url = rig["session"], rig["url"]
    async with s.post(f"{url}/api/chat/unified", json={"message": "hello", "options": {"direct_tool": "system_command"}}) as r:
        assert r.status == 403 and (await r.json())["code"] == "phone_code_not_allowed"
    turn = {"message": "hello there", "session_id": "s1"}
    async with s.post(f"{url}/api/chat/unified", json=turn) as r:
        assert r.status == 200 and json.loads((await r.json())["body"]) == turn
    async with s.post(f"{url}/api/chat/plans/9/approve", json={"mode": "allow_plan_tools"}) as r:
        assert r.status == 403
    async with s.post(f"{url}/api/chat/plans/9/approve", json={}) as r:
        assert r.status == 200
    rig["store"].set_allow_code(rig["phone"].id, True)
    async with s.post(f"{url}/api/chat/plans/9/approve", json={"mode": "allow_plan_tools"}) as r:
        assert r.status == 200


@pytest.mark.asyncio
async def test_live_messages_over_the_websocket_and_long_polling(rig):
    s, url = rig["session"], rig["url"]
    approve_code = _event("chat:tool_approval_response", {"session_id": "code", "approved": True})
    approve_files = _event("chat:tool_approval_response", {"session_id": "files", "approved": True})
    ws = await s.ws_connect(f"{url}/socket.io/?EIO=4&transport=websocket")
    await ws.send_str(approve_code)
    told = socketio.parse_event((await ws.receive(timeout=5)).data)
    assert told[0] == socketio.REFUSED_EVENT and "Allow running code" in told[1][0]["message"]
    await ws.send_str(approve_files)
    assert (await ws.receive(timeout=5)).data == "backend got:" + approve_files
    # The switch applies to the connection that is already open.
    rig["store"].set_allow_code(rig["phone"].id, True)
    await ws.send_str(approve_code)
    assert (await ws.receive(timeout=5)).data == "backend got:" + approve_code
    await ws.close()
    rig["store"].set_allow_code(rig["phone"].id, False)

    join = _event("chat:join", {"session_id": "code"})
    async with s.post(f"{url}/socket.io/?EIO=4&transport=polling&sid=x", data=socketio.SEPARATOR.join([join, approve_code])) as r:
        assert r.status == 200 and (await r.json())["body"] == join
    async with s.post(f"{url}/socket.io/?EIO=4&transport=polling&sid=x", data=approve_code) as r:
        assert r.status == 200 and await r.text() == "ok"
