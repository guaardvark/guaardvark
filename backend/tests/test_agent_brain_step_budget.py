"""In agent mode every chat:complete carries the turn's step budget."""
from types import SimpleNamespace
from unittest.mock import patch

from backend.services.agent_brain import AgentBrain, _emit_with_step_budget
from backend.services.step_budget import StepBudget


def test_wrapper_reads_the_budget_when_the_event_is_emitted():
    events = []
    budget = StepBudget(total=20)
    emit = _emit_with_step_budget(lambda e, p: events.append((e, p)), budget)
    budget.charge(3, 3, "the turn's steps")
    emit("chat:thinking", {"iteration": 1})
    emit("chat:complete", {"response": "done"})
    assert events[0] == ("chat:thinking", {"iteration": 1})
    assert events[1][1]["budget"] == {"remaining": 17, "total": 20}


def test_wrapper_keeps_a_budget_the_payload_already_names():
    events = []
    emit = _emit_with_step_budget(lambda e, p: events.append(p), StepBudget(total=20))
    emit("chat:complete", {"budget": {"remaining": 1, "total": 5}})
    assert events[0]["budget"] == {"remaining": 1, "total": 5}


def _process(options, events):
    brain = AgentBrain.__new__(AgentBrain)
    brain.state = SimpleNamespace(
        active_model="m",
        health=SimpleNamespace(llm_available=True, tools_available=True, reflexes_loaded=False),
        tool_registry=None,
    )

    def deliberate(session_id, message, options, emit_fn, app, **kw):
        kw["budget"].charge(2, 3, "two tool steps")
        brain._emit_response(emit_fn, session_id, "done", kw.get("request_id") or "")
        return {"success": True, "response": "done", "tier": 3}

    with patch("backend.services.hardware_policy._load_hardware", return_value=None), \
            patch("backend.services.agent_brain._log_telemetry"), \
            patch.object(AgentBrain, "_deliberate", side_effect=deliberate):
        brain.process("s1", "open the docs", options,
                      lambda e, p: events.append((e, p)), None, force_tier=3)
    return [p for e, p in events if e == "chat:complete"]


def test_agent_mode_reply_carries_the_steps_left_after_the_turn():
    completes = _process({"agent_mode": True}, [])
    # 20 from the default cap, minus the forced Tier 3 entry and the two steps.
    assert completes[0]["budget"] == {"remaining": 17, "total": 20}


def test_persisted_agent_session_mode_counts_too():
    completes = _process({"session_mode": "agent"}, [])
    assert completes[0]["budget"]["total"] == 20


def test_plain_chat_payload_is_unchanged():
    completes = _process({"session_mode": "chat"}, [])
    assert completes and "budget" not in completes[0]
