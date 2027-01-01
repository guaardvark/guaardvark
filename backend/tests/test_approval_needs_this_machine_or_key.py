"""A device on the local network without the key cannot run a tool by approving it itself.

Every way a yes, a standing grant or a card-free route could reach a tool is
asked from another device, with and without a key set and with Trust local
network on and off; the same calls are asked from this machine and with the key.
"""
import pytest
from flask import Flask
from flask_socketio import SocketIO

import backend.services.unified_chat_engine as uce
from backend.services.agent_tools import ToolRegistry
from backend.utils import auth_guard

LAN_DEVICE = "192.168.1.20"
THIS_MACHINE = "127.0.0.1"
KEY = "a-key-for-this-test-0123456789"
SID = "approve-from-elsewhere"

RUNS_WITHOUT_A_CARD = [
    "/api/chat/unified/direct-tool",
    "/api/chat/unified/direct-tool/",
    "/api/tools/route-and-execute",
    "/api/agents/execute",
    "/api/agent/chat",
    "/api/orchestrator/plan",
    "/api/orchestrator/execute",
    "/api/self-improvement/trigger",
    "/api/self-improvement/task",
    "/api/self-improvement/lock-codebase",
    "/api/self-edits/7/revert",
    "/api/agent-undo/7/undo",
    "/api/websites/3/code-run",
    "/api/system-map/findings/3/dispatch",
    "/api/swarm/s1/bus/broadcast",
    "/api/swarm/templates/save",
]


@pytest.fixture(params=["no key", "key set"])
def key(request, monkeypatch):
    if request.param == "key set":
        monkeypatch.setenv("GUAARDVARK_API_KEY", KEY)
        return KEY
    monkeypatch.delenv("GUAARDVARK_API_KEY", raising=False)
    return ""


@pytest.fixture(params=["trust off", "trust on"])
def trust(request, monkeypatch):
    on = request.param == "trust on"
    monkeypatch.setattr(auth_guard, "trust_local_network_open", lambda: on)
    monkeypatch.setattr(auth_guard, "network_access_open", lambda: on)
    return on


@pytest.fixture
def app():
    test_app = Flask(__name__)
    test_app.secret_key = "test"
    test_app.url_map.strict_slashes = False
    test_app.before_request(auth_guard.check_endpoint_auth)
    test_app.add_url_rule("/api/<path:rest>", "anything", lambda rest: {"ok": True},
                          methods=["GET", "POST", "DELETE"])
    return test_app


def _post(app, path, addr, **headers):
    return app.test_client().post(path, json={}, headers=headers, environ_base={"REMOTE_ADDR": addr})


@pytest.mark.parametrize("path", RUNS_WITHOUT_A_CARD)
def test_routes_that_run_tools_without_a_card_refuse_another_device(app, key, trust, path):
    assert _post(app, path, LAN_DEVICE).status_code in (401, 403)
    if key:
        assert _post(app, path, LAN_DEVICE, **{"X-API-Key": key}).status_code == 200
    else:
        assert _post(app, path, THIS_MACHINE).status_code == 200


def test_reading_runs_and_undo_lists_stays_open(app, key, trust):
    for path in ("/api/self-improvement/runs", "/api/agent-undo", "/api/self-edits", "/api/orchestrator/status/1"):
        assert app.test_client().get(path, environ_base={"REMOTE_ADDR": LAN_DEVICE}).status_code == 200


def test_a_library_folder_is_added_like_any_file_access(app, monkeypatch):
    monkeypatch.delenv("GUAARDVARK_API_KEY", raising=False)
    monkeypatch.setattr(auth_guard, "trust_local_network_open", lambda: False)
    monkeypatch.setattr(auth_guard, "network_access_open", lambda: False)
    assert _post(app, "/api/library/folders", LAN_DEVICE).status_code == 403
    assert _post(app, "/api/library/folders", THIS_MACHINE).status_code == 200


# ── The approval card, over the live connection ──────────────────────────────

@pytest.fixture
def live(app, monkeypatch):
    """The real handlers of socketio_events on a Socket.IO server of the test's own."""
    from backend import socketio_events as events
    server = SocketIO(app, async_mode="threading")
    server.on_event("chat:tool_approval_response", events.handle_tool_approval_response)
    server.on_event("agent:step_confirm", events.handle_step_confirm)
    server.on_event("agent:learning_answer", events.handle_learning_answer)
    monkeypatch.setattr(uce, "APPROVAL_TIMEOUT_S", 2)
    yield lambda addr, **headers: server.test_client(
        app, headers=headers, flask_test_client=_client_from(app, addr))


def _client_from(app, addr):
    client = app.test_client()
    client.environ_base["REMOTE_ADDR"] = addr
    return client


def _card_answered_by(live_client, approved=True, scope=None):
    """Show a real card and answer it over ``live_client``: (was it approved, what the sender got back)."""
    engine = uce.UnifiedChatEngine(ToolRegistry(), object())

    def emit(event, payload):
        if event == "chat:tool_approval_request":
            answer = {"session_id": SID, "approved": approved, "approval_id": payload["approval_id"]}
            live_client.emit("chat:tool_approval_response", {**answer, **({"approval_scope": scope} if scope else {})})

    yes = engine._await_tool_approval(SID, emit, "req-1", 1, [{"tool": "read_file", "params": {}}])
    return yes, {m["name"]: m["args"][0] for m in live_client.get_received()}


@pytest.fixture(autouse=True)
def _clean():
    def clear():
        for d in (uce._approval_events, uce._approval_responses, uce._approval_batch_meta,
                  uce._session_tool_grants, uce._task_tool_grants, uce._plan_runs):
            d.pop(SID, None)
        uce._guest_turns.discard(SID)
    clear()
    yield
    clear()


@pytest.mark.parametrize("scope", [None, "session", "always"])
def test_another_device_cannot_approve_a_card(live, key, trust, scope):
    yes, got = _card_answered_by(live(LAN_DEVICE), scope=scope)
    assert yes is False
    assert got["chat:tool_approval_ignored"]["code"] == ("api_key_required" if key else "runs_code_key_required")
    assert not uce._session_tool_grants.get(SID)


def test_another_device_may_still_say_no(live, key, trust):
    yes, got = _card_answered_by(live(LAN_DEVICE), approved=False)
    assert yes is False
    assert uce._last_approval_outcome() != "timed_out"
    assert "chat:tool_approval_ignored" not in got


def test_this_machine_and_the_key_approve(live, key, trust):
    assert _card_answered_by(live(THIS_MACHINE))[0] is True
    if key:
        assert _card_answered_by(live(LAN_DEVICE, **{"X-API-Key": key}))[0] is True


def test_another_device_cannot_drive_the_agents_next_step(live, key, trust, monkeypatch):
    from backend.services import agent_control_service
    done = []

    class Service:
        _learning_answer_queue = type("Q", (), {"put": staticmethod(done.append)})()
        confirm_apprentice_step = staticmethod(lambda data: done.append(data) or True)

    monkeypatch.setattr(agent_control_service, "get_agent_control_service", lambda: Service)
    for event in ("agent:step_confirm", "agent:learning_answer"):
        client = live(LAN_DEVICE)
        client.emit(event, {"step_index": 1})
        assert not done, event
        live(THIS_MACHINE).emit(event, {"step_index": 1})
        assert done.pop(), event


# ── What was allowed ahead of time ───────────────────────────────────────────

def test_a_turn_from_another_device_does_not_use_standing_grants(monkeypatch):
    from backend.services import tool_approval_prefs
    monkeypatch.setattr(tool_approval_prefs, "always_approved", lambda: {"read_file"})
    uce._session_tool_grants[SID] = {"edit_code"}
    uce.note_turn_caller(SID, False)
    assert uce._preapproved_tool_names(SID) == set()
    uce.note_turn_caller(SID, True)
    assert uce._preapproved_tool_names(SID) == {"read_file", "edit_code"}


def test_chat_notes_who_sent_the_turn(app, key, trust):
    from backend.api.unified_chat_api import _note_caller
    for addr, guest in ((LAN_DEVICE, True), (THIS_MACHINE, False)):
        with app.test_request_context("/api/chat/unified", method="POST", environ_base={"REMOTE_ADDR": addr}):
            _note_caller(SID)
        assert (SID in uce._guest_turns) is guest


def test_a_device_behind_the_page_server_is_still_another_device(app, key, trust):
    """The page's own server forwards from loopback and names the device it serves."""
    with app.test_request_context("/", headers={"X-Forwarded-For": LAN_DEVICE},
                                  environ_base={"REMOTE_ADDR": THIS_MACHINE}):
        assert auth_guard.caller_may_approve_tools() is False

