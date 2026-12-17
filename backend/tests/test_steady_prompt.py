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


def test_memories_go_with_the_message():
    BrainState.reset()
    try:
        state = BrainState.get_instance()
        state.system_prompts = {"chat": "PREFIX\n\n{MEMORY_BLOCK}{DESKTOP_STATE}"}
        state._app = None
        prompts, notes = [], []
        for memory in ("- likes tea", "- drives a truck"):
            turn_notes = []
            with patch("backend.api.memory_api.get_memories_for_context", return_value=memory):
                prompts.append(state.get_system_prompt("chat", tool_list="- web_search()", turn_notes=turn_notes))
            notes.append(turn_notes)
        assert prompts[0] == prompts[1]
        assert "likes tea" not in prompts[0]
        assert notes[0][0] == "- likes tea" and notes[1][0] == "- drives a truck"
    finally:
        BrainState.reset()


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
