"""A tool stopped by Network Access says which setting is in the way, so the
chat can offer the button that changes it and the CLI the command."""

from backend.services.agent_tools import BaseTool, ToolParameter, ToolRegistry
from backend.tools import web_tools
from backend.utils import network_access as na


class _ReachesHuggingFace(BaseTool):
    name = "fetch_weights"
    description = "Download a model's weights."
    parameters = {"repo": ToolParameter(name="repo", type="string", required=True)}

    def execute(self, **kwargs):
        raise na.NetworkAccessBlocked("model-install", "huggingface.co", na.OFF, na.INTERNET)


def test_a_tool_the_mode_refuses_carries_the_refusal():
    registry = ToolRegistry()
    registry.register(_ReachesHuggingFace())
    result = registry.execute_tool("fetch_weights", repo="org/model")
    assert result.success is False
    refusal = result.metadata["network_access"]
    assert refusal["code"] == na.CODE
    assert refusal["needed"] == na.INTERNET
    assert refusal["host"] == "huggingface.co"
    # The person reads the sentence, not "Tool execution failed: [Errno 111] ...".
    assert result.error == refusal["error"]


def test_a_web_tool_refused_by_the_mode_carries_the_refusal(monkeypatch):
    monkeypatch.setattr(web_tools, "_web_access_block_reason", lambda action: "refused")

    def off(needed, purpose="", action=None, host=""):
        raise na.NetworkAccessBlocked(purpose, host, na.OFF, needed)

    monkeypatch.setattr(na, "require_mode", off)
    result = web_tools._blocked_result("use web search")
    assert result.success is False and result.error == "refused"
    assert result.metadata["network_access"]["code"] == na.CODE
    assert result.metadata["network_access"]["purpose"] == "web-search"


def test_a_web_tool_refused_by_its_own_switch_says_so(monkeypatch):
    monkeypatch.setattr(web_tools, "_web_access_block_reason", lambda action: "Web search is off.")
    monkeypatch.setattr(na, "require_mode", lambda *a, **k: None)
    result = web_tools._blocked_result("use web search")
    assert result.metadata["network_access"] == {"code": web_tools.WEB_SEARCH_OFF, "error": "Web search is off."}


def test_a_web_tool_that_may_run_is_not_stopped(monkeypatch):
    monkeypatch.setattr(web_tools, "_web_access_block_reason", lambda action: None)
    assert web_tools._blocked_result("use web search") is None
