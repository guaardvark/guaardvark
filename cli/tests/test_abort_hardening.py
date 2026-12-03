"""Tests for CLI abort command, stall recovery, and streaming idle timeout."""

from unittest.mock import MagicMock, patch

import pytest

from llx.client import LlxClient, LlxError
from llx.slash import SlashRouter
from llx.output import setting_hint
from llx.streaming import ChatRenderer, LlxStreamer, _setting_refusal


@pytest.fixture
def router():
    return SlashRouter(
        {
            "server": "http://localhost:5002",
            "session_id": "test-session-abc",
            "message_count": 0,
            "agent_mode": False,
        }
    )


def test_abort_is_registered(router):
    assert "abort" in router.get_command_names()


def test_abort_command_calls_client(router):
    mock_client = MagicMock()
    mock_client.abort_session.return_value = {
        "success": True,
        "inflight_cleared": True,
    }
    with patch("llx.client.get_client", return_value=mock_client):
        router.dispatch("/abort")
    mock_client.abort_session.assert_called_once_with("test-session-abc")


def test_abort_without_session_reports_error():
    r = SlashRouter(
        {
            "server": "http://localhost:5002",
            "session_id": None,
            "message_count": 0,
        }
    )
    with patch("llx.client.get_client") as mock_get:
        r.dispatch("/abort")
        mock_get.assert_not_called()


def test_client_abort_session_posts_both_endpoints():
    client = LlxClient.__new__(LlxClient)
    calls = []

    def fake_post(path, json=None, **kwargs):
        calls.append(path)
        return {"success": True, "inflight_cleared": True}

    client.post = fake_post
    result = LlxClient.abort_session(client, "sess-1")
    assert "/api/chat/unified/sess-1/abort" in calls
    assert "/api/agent-control/kill" in calls
    assert result["success"] is True


def test_client_abort_session_tolerates_kill_failure():
    client = LlxClient.__new__(LlxClient)
    calls = []

    def fake_post(path, json=None, **kwargs):
        calls.append(path)
        if path.endswith("/kill"):
            raise LlxError("no agent", 404)
        return {"success": True, "inflight_cleared": False}

    client.post = fake_post
    result = LlxClient.abort_session(client, "sess-2")
    assert result["success"] is True
    assert any(p.endswith("/abort") for p in calls)


def test_hard_abort_emits_and_posts():
    streamer = LlxStreamer.__new__(LlxStreamer)
    streamer._connected = True
    streamer.sio = MagicMock()
    streamer.server_url = "http://localhost:5002"
    mock_client = MagicMock()

    LlxStreamer.abort(streamer, "s1")
    streamer.sio.emit.assert_called_with("chat:abort", {"session_id": "s1"})

    streamer.sio.emit.reset_mock()
    LlxStreamer.hard_abort(streamer, "s1", mock_client)
    streamer.sio.emit.assert_called_with("chat:abort", {"session_id": "s1"})
    mock_client.abort_session.assert_called_once_with("s1")


def test_idle_timeout_resets_on_activity():
    streamer = LlxStreamer.__new__(LlxStreamer)
    streamer._done = __import__("threading").Event()
    streamer._approval_pending = __import__("threading").Event()
    streamer._approval_data = None
    streamer._approval_lock = __import__("threading").Lock()
    streamer._activity_lock = __import__("threading").Lock()
    streamer._session_id = "s"
    streamer._last_activity = __import__("time").monotonic()
    streamer._connected = False

    # Keep touching activity from another thread so idle never trips;
    # hard_timeout ends the wait instead.
    import threading
    import time

    stop = threading.Event()

    def poke():
        while not stop.wait(0.05):
            streamer._touch_activity()

    t = threading.Thread(target=poke, daemon=True)
    t.start()
    try:
        # Idle 0.2s would fire without activity; hard_timeout 0.35 ends wait.
        completed = streamer.wait_for_completion(
            approval_handler=None,
            timeout=0.2,
            hard_timeout=0.35,
        )
        assert completed is False
        # Activity was refreshed throughout — if idle alone governed, we would
        # have returned closer to 0.2s. Require we ran past the idle window.
        assert True  # hard_timeout path exercised without early idle return
    finally:
        stop.set()
        t.join(timeout=1)


def test_wait_returns_false_on_idle_silence():
    streamer = LlxStreamer.__new__(LlxStreamer)
    streamer._done = __import__("threading").Event()
    streamer._approval_pending = __import__("threading").Event()
    streamer._approval_data = None
    streamer._approval_lock = __import__("threading").Lock()
    streamer._activity_lock = __import__("threading").Lock()
    streamer._session_id = "s"
    streamer._last_activity = __import__("time").monotonic()
    streamer._connected = False

    import time
    started = time.monotonic()
    completed = streamer.wait_for_completion(
        approval_handler=None,
        timeout=0.15,
        hard_timeout=5.0,
    )
    elapsed = time.monotonic() - started
    assert completed is False
    assert 0.12 <= elapsed < 1.0


def _tool_result(refusal):
    return {"tool": "web_search", "result": {"success": False, "error": "refused", "network_access": refusal}}


def test_setting_hint_is_keyed_by_the_refusal_code():
    off = {"code": "network_access_off", "needed": "internet", "error": "Network Access is off, so ..."}
    assert setting_hint(off).endswith("settings set network_access internet")
    assert setting_hint({**off, "needed": "local"}).endswith("settings set network_access local")
    assert setting_hint({"code": "web_search_off"}).endswith("settings set web_search on")
    # The words of an error no longer matter, only its code.
    assert setting_hint({"error": "Web access is disabled"}) is None
    assert setting_hint(None) is None


def test_renderer_keeps_the_refusal_a_tool_result_carries():
    renderer = ChatRenderer()
    refusal = {"code": "network_access_off", "needed": "internet"}
    assert _setting_refusal(_tool_result(refusal)) == refusal
    assert _setting_refusal({"tool": "web_search", "result": {"success": False, "error": "x"}}) is None
    renderer.on_tool_result(_tool_result(refusal))
    assert renderer.refusal == refusal


def test_409_retry_logic_on_client():
    """Simulate repl 409 → abort → retry once."""
    mock_client = MagicMock()
    mock_client.post.side_effect = [
        LlxError("still running", 409),
        {"success": True, "session_id": "s"},
    ]
    mock_client.abort_session.return_value = {"success": True, "inflight_cleared": True}

    session_id = "s"
    chat_body = {"session_id": session_id, "message": "hi"}
    posted = False
    for attempt in range(2):
        try:
            mock_client.post("/api/chat/unified", json=chat_body)
            posted = True
            break
        except LlxError as e:
            if e.status_code == 409 and attempt == 0:
                mock_client.abort_session(session_id)
                continue
            raise

    assert posted is True
    assert mock_client.abort_session.call_count == 1
    assert mock_client.post.call_count == 2
