"""Settings -> Outside agents: three switches, off by default, that decide
whether MCP clients are offered ask_guaardvark, submit_improvement and
agent_task_execute. Not run by CI; run by hand with
``pytest backend/mcp/tests/test_outside_agents.py``."""

import json

import pytest

from backend.tests._mcp_sdk import use_mcp_sdk

use_mcp_sdk()  # mcp below must be the SDK; see backend/tests/_mcp_sdk.py

from backend.mcp import config as mcp_config  # noqa: E402
from backend.mcp import tools_adapter  # noqa: E402
from backend.mcp.config import OUTSIDE_AGENT_SWITCHES, load_config  # noqa: E402
from backend.tools import outside_agent_tools  # noqa: E402
from backend.utils import backend_http  # noqa: E402


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    path = tmp_path / "mcp.json"
    monkeypatch.setattr(mcp_config, "_config_path", lambda: path)
    monkeypatch.delenv(mcp_config.CONFIG_ENV, raising=False)
    monkeypatch.delenv(mcp_config.TOOLSET_ENV, raising=False)
    return path


@pytest.fixture
def in_mcp(monkeypatch):
    monkeypatch.setenv("GUAARDVARK_MCP_PROCESS", "1")


@pytest.fixture(scope="module")
def registry():
    from backend.mcp.server import _ensure_tools_initialized
    from backend.services.agent_tools import get_tool_registry

    _ensure_tools_initialized()
    return get_tool_registry()


def _exposed():
    return {base.name for base, _tool in tools_adapter.collect_exposed_tools(load_config())}


def test_every_switch_is_off_with_no_file_and_with_values_that_are_not_true(config_file):
    assert mcp_config.outside_agents() == {switch: False for switch in OUTSIDE_AGENT_SWITCHES}
    config_file.write_text(json.dumps({"server": {"outside_agents": {"chat": "yes", "agent_tasks": 1}}}))
    assert not any(mcp_config.outside_agents().values())
    config_file.write_text("{ not json")
    assert not any(mcp_config.outside_agents().values())


def test_a_switch_is_saved_beside_what_the_file_already_holds(config_file):
    config_file.write_text(json.dumps({"server": {"tools": {"allow": ["update_memory", "gui_click"]}}, "kept": 1}))
    assert mcp_config.set_outside_agents({"chat": True}) == {"chat": True, "self_improvement": False,
                                                             "agent_tasks": False}
    saved = json.loads(config_file.read_text())
    assert saved["kept"] == 1 and saved["server"]["tools"]["allow"] == ["update_memory", "gui_click"]
    assert saved["server"]["outside_agents"] == {"chat": True}
    assert mcp_config.set_outside_agents({"chat": False, "agent_tasks": True})["agent_tasks"] is True
    assert mcp_config.outside_agents() == {"chat": False, "self_improvement": False, "agent_tasks": True}


def test_a_bad_request_or_a_broken_file_changes_nothing(config_file):
    with pytest.raises(ValueError):
        mcp_config.set_outside_agents({"shell": True})
    with pytest.raises(ValueError):
        mcp_config.set_outside_agents({"chat": "true"})
    assert not config_file.exists()
    config_file.write_text("{ not json")
    with pytest.raises(ValueError):
        mcp_config.set_outside_agents({"chat": True})
    assert config_file.read_text() == "{ not json"


def test_no_outside_agent_tool_is_offered_by_default(registry, config_file, in_mcp):
    exposed = _exposed()
    for tools in OUTSIDE_AGENT_SWITCHES.values():
        for name in tools:
            assert registry.get_tool(name) is not None, name
            assert name not in exposed, name


@pytest.mark.parametrize("switch", sorted(OUTSIDE_AGENT_SWITCHES))
def test_a_switch_offers_its_tools_and_no_other_switch_s(registry, config_file, in_mcp, switch):
    mcp_config.set_outside_agents({switch: True})
    exposed = _exposed()
    for other, tools in OUTSIDE_AGENT_SWITCHES.items():
        for name in tools:
            assert (name in exposed) == (other == switch), (switch, name)


def test_guaardvark_s_own_chat_is_never_offered_the_chat_tool(registry, config_file, monkeypatch):
    monkeypatch.delenv("GUAARDVARK_MCP_PROCESS", raising=False)
    mcp_config.set_outside_agents({"chat": True})
    assert "ask_guaardvark" not in registry.list_tools()
    result = outside_agent_tools.AskGuaardvarkTool().execute(message="hello")
    assert not result.success and "outside agents" in result.error


def test_a_call_made_while_the_switch_is_off_is_refused(config_file, in_mcp, monkeypatch):
    monkeypatch.setattr(backend_http, "request_json", lambda *a, **k: pytest.fail("the backend was called"))
    result = outside_agent_tools.AskGuaardvarkTool().execute(message="hello")
    assert not result.success and "Outside agents" in result.error


class _Answer:
    def __init__(self, body):
        self.body = body


def test_a_message_returns_the_reply_and_a_session_to_continue(config_file, in_mcp, monkeypatch):
    mcp_config.set_outside_agents({"chat": True})
    sent = []

    def request_json(method, path, **kwargs):
        sent.append((method, path, kwargs))
        return _Answer({"success": True, "data": {"response": "Three documents mention it.",
                                                  "approval_declined": ["edit_code"]}})

    monkeypatch.setattr(backend_http, "request_json", request_json)
    tool = outside_agent_tools.AskGuaardvarkTool()
    first = tool.execute(message="What do my documents say about the lease?", wait_seconds=30)
    assert first.success and first.output.startswith("Three documents mention it.")
    assert "declined" in first.output
    session = first.metadata["session_id"]
    assert session.startswith("mcp-") and session in first.output
    method, path, kwargs = sent[0]
    assert (method, path) == ("POST", "/api/chat/unified")
    assert kwargs["payload"] == {"session_id": session, "message": "What do my documents say about the lease?",
                                 "wait": True, "wait_timeout": 30}
    tool.execute(message="And the notice period?", session_id=session)
    assert sent[1][2]["payload"]["session_id"] == session


def test_a_reply_still_being_written_is_read_later_without_a_new_message(config_file, in_mcp, monkeypatch):
    mcp_config.set_outside_agents({"chat": True})
    history = {"messages": [{"role": "user", "content": "Summarize the report."}]}

    def request_json(method, path, **kwargs):
        if method == "POST":
            raise backend_http.BackendError("http", "still writing", status=504,
                                            body={"still_running": True, "session_id": "mcp-1"})
        assert path == "/api/chat/unified/mcp-1/history"
        return _Answer({"success": True, **history})

    monkeypatch.setattr(backend_http, "request_json", request_json)
    tool = outside_agent_tools.AskGuaardvarkTool()
    waiting = tool.execute(message="Summarize the report.", session_id="mcp-1")
    assert waiting.success and waiting.metadata["still_running"] and "no message" in waiting.output
    assert tool.execute(session_id="mcp-1").metadata["still_running"] is True
    history["messages"].append({"role": "assistant", "content": "It covers three quarters."})
    done = tool.execute(session_id="mcp-1")
    assert done.output.startswith("It covers three quarters.") and done.metadata["still_running"] is False


def test_an_outside_agent_s_fix_request_is_handed_to_the_backend(in_mcp, monkeypatch):
    from backend.tools.workstation_tools import SubmitImprovementTool
    from backend.services.agent_tools import ToolResult

    sent = []
    monkeypatch.setattr(backend_http, "run_tool_in_backend",
                        lambda name, arguments, **k: sent.append((name, dict(arguments))) or ToolResult(success=True, output="queued"))
    result = SubmitImprovementTool().execute(description="The Jobs page shows a stale count", priority="low")
    assert result.success
    assert sent == [("submit_improvement", {"description": "The Jobs page shows a stale count", "priority": "low"})]


def test_an_outside_agent_s_screen_task_starts_as_a_job_to_poll(in_mcp, monkeypatch):
    from backend.tools.agent_control_tools import AgentTaskExecuteTool

    sent = []

    def request_json(method, path, **kwargs):
        sent.append((method, path, kwargs["payload"]))
        return _Answer({"success": True, "data": {"job_id": "tooljob_agent_0123456789ab", "status": "queued"}})

    monkeypatch.setattr(backend_http, "request_json", request_json)
    result = AgentTaskExecuteTool().execute(task="Open the Jobs page and read the first row")
    assert result.success and "tooljob_agent_0123456789ab" in result.output
    method, path, payload = sent[0]
    assert (method, path) == ("POST", "/api/tools/execute")
    assert payload["as_job"] is True and payload["parameters"] == {"task": "Open the Jobs page and read the first row"}
    assert payload[backend_http.CALLER_TRANSPORT_FIELD] == "mcp"
