"""A call a tool already knows it will refuse is answered before anyone is
asked to approve it, and a plan step whose action is not approved ends there."""

import backend.services.unified_chat_engine as uce
from backend.tests.test_unified_chat_iteration_limit import _engine, _run


class _GatedTool:
    """Needs approval; refuses calls whose target is "advisory" without running."""
    name = "hand_over"
    description = "hand a finding over"
    parameters = {}
    category = "test"
    requires_approval = True
    read_only = False
    observation_chars = 500

    def refusal_reason(self, params):
        return "That finding is a usage observation; there is nothing to fix." \
            if params.get("target") == "advisory" else None


def _call(target):
    return f"<tool_call>\n<tool>hand_over</tool>\n<target>{target}</target>\n</tool_call>"


def _gated_engine(monkeypatch, replies):
    e = _engine(monkeypatch, replies=replies)
    e.registry._tools["hand_over"] = _GatedTool()
    monkeypatch.setattr(uce, "APPROVAL_TIMEOUT_S", 0.2)
    return e


def _events(events, name):
    return [p for n, p in events if n == name]


def test_a_call_the_tool_refuses_shows_no_approval_card(monkeypatch):
    e = _gated_engine(monkeypatch, [_call("advisory"), "Nothing to fix there."])

    result, events = _run(e)

    assert _events(events, "chat:tool_approval_request") == []
    assert e.registry.executions == []
    refused = _events(events, "chat:tool_result")[0]["result"]
    assert refused["success"] is False and "usage observation" in refused["error"]
    assert any("NOT RUN: That finding is a usage observation" in m["content"]
               for m in e.calls["llm_messages"][-1])
    assert result["response"] == "Nothing to fix there."


def test_a_plan_step_ends_when_its_action_is_not_approved(monkeypatch):
    e = _gated_engine(monkeypatch, [_call("real"), _call("another"), "tried something else"])

    result, events = _run(e, options={"plan_step": {"plan_id": "p1", "index": 2}})

    assert len(_events(events, "chat:tool_approval_request")) == 1
    assert len(e.calls["llm_messages"]) == 1, "the model is not asked for another way"
    assert result["response"].startswith("NOT APPROVED: Nobody answered")
    assert e.registry.executions == []


def test_an_ordinary_turn_still_lets_the_model_answer_a_declined_card(monkeypatch):
    e = _gated_engine(monkeypatch, [_call("real"), "Understood, I will leave it."])

    result, _ = _run(e)

    assert len(e.calls["llm_messages"]) == 2
    assert result["response"] == "Understood, I will leave it."
