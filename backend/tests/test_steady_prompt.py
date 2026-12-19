"""The system prompt stays the same between messages; what one message needs goes with it."""
from unittest.mock import patch

import pytest

from backend.services import steady_prompt
from backend.services.brain_state import BrainState

CORE = ["web_search", "save_memory", "read_file", "not_registered"]
REGISTERED = ["web_search", "save_memory", "read_file", "generate_image", "fetch_url"]


def test_every_message_gets_the_same_steady_tools():
    first, more_first = steady_prompt.split_tools(["generate_image", "web_search", "save_memory"], CORE, REGISTERED)
    second, more_second = steady_prompt.split_tools(["fetch_url", "read_file"], CORE, REGISTERED)
    assert first == second == ["web_search", "read_file"]
    assert more_first == ["generate_image", "save_memory"]
    assert more_second == ["fetch_url"]


@pytest.mark.parametrize("value, on", [(None, False), ("1", True), ("0", False), ("off", False)])
def test_the_switch(monkeypatch, value, on):
    monkeypatch.delenv("GUAARDVARK_STEADY_PROMPT", raising=False)
    if value is not None:
        monkeypatch.setenv("GUAARDVARK_STEADY_PROMPT", value)
    assert steady_prompt.enabled() is on


NOTES = "Operating notes:\n- Answer in metric units"
TRUCK = "Known facts:\n- Drives a 2019 truck\n\nOperating notes:\n- Answer in metric units"


@pytest.fixture
def stamp(monkeypatch):
    held = {"value": "one"}
    monkeypatch.setattr(steady_prompt, "_memory_stamp", lambda: held["value"])
    steady_prompt._PINNED.clear()
    yield held
    steady_prompt._PINNED.clear()


def test_a_chat_keeps_its_memories_at_the_top(stamp):
    assert steady_prompt.pin_memories("s", None, NOTES) == (NOTES, "")
    assert steady_prompt.pin_memories("s", None, TRUCK) == (NOTES, "Known facts:\n- Drives a 2019 truck")
    assert steady_prompt.pin_memories("s", None, "") == (NOTES, "")
    assert steady_prompt.pin_memories("other", None, TRUCK) == (TRUCK, "")


def test_an_edited_or_deleted_memory_is_not_repeated(stamp):
    steady_prompt.pin_memories("s", None, TRUCK)
    stamp["value"] = "two"
    assert steady_prompt.pin_memories("s", None, NOTES) == (NOTES, "")


def test_a_memory_of_several_lines_stays_whole():
    assert steady_prompt._not_in("Facts:\n- a", "Facts:\n- a\n- b\n  more b") == "Facts:\n- b\n  more b"


def test_the_prompt_does_not_change_between_messages(stamp):
    BrainState.reset()
    try:
        state = BrainState.get_instance()
        state.system_prompts = {"chat": "PREFIX\n\n{MEMORY_BLOCK}{DESKTOP_STATE}"}
        state._app = None
        prompts, notes = [], []
        for memory in (NOTES, TRUCK):
            turn_notes = []
            with patch("backend.api.memory_api.get_memories_for_context", return_value=memory):
                prompts.append(state.get_system_prompt("chat", session_id="s", tool_list="- web_search()", turn_notes=turn_notes))
            notes.append(turn_notes)
        assert prompts[0] == prompts[1] and "metric units" in prompts[0]
        assert notes == [[], ["Known facts:\n- Drives a 2019 truck"]]
    finally:
        BrainState.reset()


def test_the_engines_own_prompt_does_not_change_either(stamp):
    from backend.services.unified_chat_engine import UnifiedChatEngine
    engine = UnifiedChatEngine.__new__(UnifiedChatEngine)
    engine.app = None
    prompts, notes = [], []
    for memory in (NOTES, TRUCK):
        turn_notes = []
        with patch("backend.api.memory_api.get_memories_for_context", return_value=memory):
            prompts.append(engine._build_system_prompt("RULES", "- web_search()", session_id="s", turn_notes=turn_notes))
        notes.append(turn_notes)
    assert prompts[0] == prompts[1] and "metric units" in prompts[0]
    assert notes == [[], ["Known facts:\n- Drives a 2019 truck"]]


REQUEST = {"model": "m:1", "messages": [{"role": "system", "content": "s"}], "options": {"num_ctx": 8192}}


@pytest.mark.parametrize("entry, busy, reads", [
    ({"context_length": 8192, "size": 100, "size_vram": 100}, False, True),
    ({"context_length": 8192, "size": 100, "size_vram": 100}, True, False),
    ({"context_length": 4096, "size": 100, "size_vram": 100}, False, False),
    ({"context_length": 8192, "size": 100, "size_vram": 40}, False, False),
    (None, False, False),
])
def test_read_ahead_only_on_a_model_ready_on_the_gpu(entry, busy, reads):
    with patch("backend.services.chat_keep_ready._loaded_entry", return_value=entry), \
         patch("backend.utils.ollama_resource_manager.gpu_job_running", return_value=busy), \
         patch("ollama.chat", return_value={}) as chat:
        assert steady_prompt.read_ahead(REQUEST) is reads
    assert chat.called is reads
    if reads:
        assert chat.call_args.kwargs["options"] == {"num_ctx": 8192, "num_predict": 1}
