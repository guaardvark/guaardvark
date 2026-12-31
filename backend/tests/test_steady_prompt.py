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
@pytest.fixture
def one_tool_list(monkeypatch, stamp):
    monkeypatch.setenv("GUAARDVARK_STEADY_PROMPT", "1")
    monkeypatch.setenv("GUAARDVARK_CHAT_TOOLS", "read_file, save_memory,not_registered,read_file")
    monkeypatch.setattr(steady_prompt, "_opening_read", None)
    steady_prompt._OPENING.clear()
    stamp["value"] = {1: "a"}
    yield stamp
    steady_prompt._OPENING.clear()


def test_a_fixed_tool_list_keeps_its_order_and_drops_what_is_not_registered(one_tool_list, monkeypatch):
    assert steady_prompt.fixed_tools(REGISTERED) == ["read_file", "save_memory"]
    monkeypatch.setenv("GUAARDVARK_STEADY_PROMPT", "0")
    assert steady_prompt.fixed_tools(REGISTERED) == []


class _Registry:
    def list_tools(self):
        return list(REGISTERED)

    def get_tool(self, name):
        from types import SimpleNamespace
        return SimpleNamespace(name=name, description=f"{name} does it.", parameters={})

    def get_tool_schemas(self, **_):
        return ""


def _memories(limit=20, max_tokens=500, query=None, **_):
    return TRUCK if query and "truck" in query else NOTES


@pytest.fixture
def state(one_tool_list):
    BrainState.reset()
    state = BrainState.get_instance()
    state.system_prompts = {"chat": "PREFIX\n\n{MEMORY_BLOCK}{DESKTOP_STATE}"}
    state._app, state.tool_registry, state.active_model = None, _Registry(), "plain-model"
    with patch("backend.api.memory_api.get_memories_for_context", side_effect=_memories), \
            patch("backend.utils.ollama_resource_manager.model_supports_thinking", return_value=False):
        yield state
    BrainState.reset()


def test_what_is_read_ahead_is_what_a_new_chat_sends(state):
    from backend.services.unified_chat_engine import build_concise_tool_list
    (opening,), think = state.opening_messages()
    tools = build_concise_tool_list(state.tool_registry, steady_prompt.fixed_tools(REGISTERED))
    for session, message, extra in (("a", "hello", []), ("b", "my truck", ["Known facts:\n- Drives a 2019 truck"])):
        notes = []
        assert state.get_system_prompt("chat", query=message, session_id=session, tool_list=tools,
                                       turn_notes=notes) == opening["content"]
        assert notes == extra
    assert think is None and "metric units" in opening["content"]


def test_a_new_memory_leaves_a_running_chat_alone_and_an_edited_one_does_not(one_tool_list):
    assert steady_prompt.pin_memories("s", None, "", NOTES) == (NOTES, "")
    one_tool_list["value"] = {1: "a", 2: "b"}
    assert steady_prompt.pin_memories("s", None, TRUCK, TRUCK) == (NOTES, "Known facts:\n- Drives a 2019 truck")
    one_tool_list["value"] = {1: "changed", 2: "b"}
    assert steady_prompt.pin_memories("s", None, "", TRUCK) == (TRUCK, "")


def test_rules_for_tools_that_are_not_there_are_left_out(one_tool_list, monkeypatch):
    from backend.services.chat_prompt_blocks import CHAT_KB_CONTEXT_HEADER, build_chat_tools_prompt_tail
    small = build_chat_tools_prompt_tail("- read_file() - reads")
    assert "generate_image" not in small and "agent_task_execute" not in small
    assert "17. FILES ON DISK" in small and CHAT_KB_CONTEXT_HEADER in small
    monkeypatch.delenv("GUAARDVARK_CHAT_TOOLS")
    usual = build_chat_tools_prompt_tail("- read_file() - reads")
    assert "8. IMAGE GENERATION" in usual and CHAT_KB_CONTEXT_HEADER not in usual


class _Reply:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


def test_the_read_ahead_stops_where_the_persons_words_start(monkeypatch):
    sent = []

    def post(url, json=None, timeout=None):
        sent.append((url.rsplit("/", 1)[1], json))
        if url.endswith("/chat"):
            return _Reply({"_debug_info": {"rendered_template": "<sys>S</sys><user>" + json["messages"][-1]["content"] + "</user><bot>"}})
        return _Reply({"prompt_eval_count": 9, "prompt_eval_duration": 1e9})

    monkeypatch.setattr("requests.post", post)
    assert steady_prompt.read_opening("m", [{"role": "system", "content": "S"}], 4096, -1, False)
    assert [s[0] for s in sent] == ["chat", "generate"]
    assert sent[1][1]["raw"] is True and sent[1][1]["prompt"] == "<sys>S</sys><user>" + steady_prompt._PAD
    assert sent[0][1]["options"]["num_ctx"] == sent[1][1]["options"]["num_ctx"] == 4096


def test_an_ollama_that_does_not_show_its_layout_is_left_alone(monkeypatch):
    sent = []
    monkeypatch.setattr("requests.post", lambda url, json=None, timeout=None: sent.append(url) or _Reply({"message": {}}))
    assert steady_prompt.read_opening("m", [], 4096, -1) is False
    assert len(sent) == 1


@pytest.mark.parametrize("entry, limited", [({"size": 100, "size_vram": 0}, True), ({"size": 100, "size_vram": 100}, False)])
def test_excerpts_are_short_only_off_the_graphics_card(one_tool_list, monkeypatch, entry, limited):
    monkeypatch.setattr("backend.services.chat_keep_ready._loaded_entry", lambda model: entry)
    assert (steady_prompt.excerpt_chars("m") is not None) is limited
    monkeypatch.delenv("GUAARDVARK_CHAT_TOOLS")
    assert steady_prompt.excerpt_chars("m") is None


def _notice(name, status="Uploaded and indexed. It is available for search and context retrieval now."):
    return (f"**Document Uploaded Successfully**\n\n**File Details:**\n- **Name:** {name}\n- **Type:** PDF\n"
            f"- **Document ID:** 1\n\n**Status:** {status}")


@pytest.mark.parametrize("notice, reply", [
    (_notice("lease.pdf"), "I have lease.pdf now. What would you like to know?"),
    (_notice("lease.pdf") + "\n\n" + _notice("policy.pdf"), "I have lease.pdf and policy.pdf now. What would you like to know?"),
    (_notice("big.pdf", "Uploaded; indexing queued. It becomes searchable once indexing finishes."),
     "big.pdf is still being read. You can ask about it in a moment."),
    ("**Unsupported File Type**\n\n**File:** tool.exe\n**Type:** .exe", "I could not take in tool.exe. The note above says why."),
    ("Tell me about my lease", ""),
])
def test_the_answer_to_an_upload_note(notice, reply):
    from backend.services.chat_prompt_blocks import upload_reply
    assert upload_reply(notice) == reply


@pytest.mark.parametrize("fixed, options, answered", [
    (True, {"document_notice": True}, True), (False, {"document_notice": True}, False), (True, {}, False)])
def test_an_upload_note_reaches_the_model_only_without_a_fixed_tool_list(monkeypatch, fixed, options, answered):
    from backend.services.unified_chat_engine import UnifiedChatEngine
    engine = UnifiedChatEngine.__new__(UnifiedChatEngine)
    saved, sent = [], []
    monkeypatch.setattr(steady_prompt, "fixed_tools_on", lambda: fixed)
    monkeypatch.setattr(engine, "_save_message", lambda *a, **k: saved.append(a))
    out = engine._answer_at_once(_notice("lease.pdf"), "s1", options, lambda e, d: sent.append(e), "r1")
    assert (out is not None) is answered
    assert sent == (["chat:token", "chat:complete"] if answered else [])
    assert len(saved) == (1 if answered else 0)


@pytest.mark.parametrize("message, fact", [
    ("Remember that my sister Joan is allergic to walnuts.", "my sister Joan is allergic to walnuts."),
    ("Remember that I park in space 27. Then list my files.", None),
    ("My sister is allergic to walnuts", None),
    ("What do you remember about my sister?", None),
])
def test_a_message_that_only_asks_to_remember(message, fact):
    from backend.services.memory_capture import only_a_remember
    assert only_a_remember(message) == fact


@pytest.mark.parametrize("fixed, kept, said", [
    (True, "m1", "I'll remember: my dentist is on Elm Street"), (True, None, None), (False, "m1", None)])
def test_the_app_confirms_a_fact_only_when_it_stored_it(monkeypatch, fixed, kept, said):
    from backend.services import memory_capture
    from backend.services.unified_chat_engine import UnifiedChatEngine
    engine = UnifiedChatEngine.__new__(UnifiedChatEngine)
    monkeypatch.setattr(steady_prompt, "fixed_tools_on", lambda: fixed)
    monkeypatch.setattr(memory_capture, "capture_from_message", lambda *a, **k: kept)
    monkeypatch.setattr(engine, "_save_message", lambda *a, **k: None)
    out = engine._answer_at_once("Remember that my dentist is on Elm Street", "s1", {}, lambda e, d: None, "r1")
    assert (out or {}).get("response") == said


class TestTheOpeningWhenAMemoryIsAdded:
    @pytest.fixture(autouse=True)
    def _fresh(self, monkeypatch):
        self.stored = {1: "a"}
        monkeypatch.setattr(steady_prompt, "_memory_stamp", lambda: dict(self.stored))
        monkeypatch.setattr(steady_prompt, "fixed_tools_on", lambda: True)
        steady_prompt._OPENING.clear()
        yield
        steady_prompt._OPENING.clear()
        steady_prompt._refreshing.found = None

    def _opening(self):
        return steady_prompt.opening_memories(None, lambda: " ".join(sorted(self.stored.values())))

    def test_new_chats_keep_it_until_it_was_read_again(self):
        assert self._opening() == "a"
        self.stored[2] = "b"
        assert self._opening() == "a"
        steady_prompt._refreshing.found = newer = {}
        assert self._opening() == "a b"
        steady_prompt._refreshing.found = None
        assert self._opening() == "a"
        steady_prompt._OPENING.update(newer)
        assert self._opening() == "a b"

    def test_an_edited_or_deleted_memory_leaves_at_once(self):
        self.stored[2] = "b"
        assert self._opening() == "a b"
        self.stored[2] = "c"
        assert self._opening() == "a c"
        del self.stored[2]
        assert self._opening() == "a"

    def test_the_pass_reads_an_added_memory_only_when_the_chat_is_quiet(self, monkeypatch):
        from unittest.mock import MagicMock
        from backend.services import brain_state, chat_decisions, chat_keep_ready
        from backend.utils import ollama_resource_manager as orm
        state = MagicMock()
        state.llm.model = "m"
        state.opening_messages.side_effect = lambda: ([{"role": "system", "content": self._opening()}], None)
        monkeypatch.setattr(brain_state.BrainState, "existing", staticmethod(lambda: state))
        monkeypatch.setattr(chat_decisions, "turns_running", lambda: False)
        monkeypatch.setattr(chat_keep_ready, "_loaded_entry", lambda m: {"digest": "d", "context_length": 100})
        monkeypatch.setattr(orm, "gpu_job_running", lambda: False)
        monkeypatch.setattr(orm, "chat_num_ctx", lambda llm: 100)
        read = []
        monkeypatch.setattr(steady_prompt, "read_opening", lambda m, messages, *a: read.append(messages[0]["content"]) or True)
        monkeypatch.setattr(steady_prompt, "_opening_read", None)
        monkeypatch.setattr(steady_prompt, "_last_message", steady_prompt.time.monotonic())
        assert steady_prompt.opening_pass() is True and read == ["a"]
        self.stored[2] = "b"
        assert steady_prompt.opening_pass() is False and read == ["a"]
        monkeypatch.setattr(steady_prompt, "_last_message", steady_prompt.time.monotonic() - 1000)
        assert steady_prompt.opening_pass() is True and read == ["a", "a b"]
        assert self._opening() == "a b"
        assert steady_prompt.opening_pass() is False and len(read) == 2
