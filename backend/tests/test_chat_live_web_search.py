"""A current-information question is answered in its own turn: with web search
available the model is told to call web_search and is asked once more if it
answers without it; with web search off it is told so and the reply says so.
Nothing is left for the person to click.

Stubs stand in for the model, the tools and the web-access setting. No
network, no live database.
"""

from types import SimpleNamespace

import pytest

import backend.utils.intent_classifier as ic
import backend.utils.settings_utils as su

WEB_OFF = "Web search is off. Turn it on in Settings → Network Access to look up current information."


@pytest.fixture
def web_access(monkeypatch):
    """Sets whether web search may run; on unless a test says otherwise."""
    state = {"on": True}
    monkeypatch.setattr(su, "web_access_block_reason", lambda action: None if state["on"] else WEB_OFF)

    def set_to(value):
        state["on"] = value

    return set_to


@pytest.fixture
def keyword_classifier(monkeypatch):
    """Keyword classification only, whatever semantic model this box has."""
    monkeypatch.setattr(ic, "_semantic_classifier", None)


CURRENT_INFO = "what is the latest news on the merger"
ORDINARY = "write a haiku about autumn"
_UNVERIFIED = "Note: I was unable to verify this through a web search."


class _Tool:
    requires_approval = False
    read_only = True
    observation_chars = 500

    def __init__(self, name):
        self.name = name
        self.description = f"{name} tool"
        self.parameters = {}
        self.category = "test"


class _Result:
    def __init__(self, success, output=None, error=None):
        self.success = success
        self.output = output
        self.error = error
        self.metadata = {}


class _Registry:
    def __init__(self, names, result):
        self._tools = {n: _Tool(n) for n in names}
        self._result = result
        self.executions = []

    def list_tools(self):
        return list(self._tools)

    def get_tool(self, name):
        return self._tools.get(name)

    def get_tool_names(self):
        return list(self._tools)

    def as_ollama_tools(self, tool_names=None):
        return []

    def execute_tool(self, name, on_output=None, agent_context=None, **params):
        self.executions.append((name, params))
        return self._result


def _search_call(query):
    return f"<tool_call>\n<tool>web_search</tool>\n<query>{query}</query>\n</tool_call>"


def _engine(monkeypatch, replies, tool_result=None):
    """An engine built without __init__ (as test_unified_chat_iteration_limit
    builds it), with a scripted model and a registry holding web_search."""
    import backend.services.unified_chat_engine as uce

    e = uce.UnifiedChatEngine.__new__(uce.UnifiedChatEngine)
    e.registry = _Registry(["web_search"], tool_result or _Result(True, "Results: none relevant."))
    e.llm = SimpleNamespace(model="test-model")
    e.max_iterations = 3
    e._image_data = None
    e._skip_tools = False
    e._brain_state = None
    e.saved = []

    class _Selector:
        def select(self, message, registry):
            return registry.list_tools()

    e._semantic_selector = _Selector()
    e._load_history = lambda session_id, limit=None: []
    e._load_rules = lambda model_name: "ENGINE PERSONA"
    e._get_routed_tools = lambda message: []
    e._retrieve_rag_context = lambda message: ""
    e._should_skip_rag = lambda message: True
    e._format_interface_context = lambda options: ""
    e._compact_history = lambda history, *a, **k: history
    e._analyze_pasted_image = lambda *a, **k: None
    e._warmup_chat_llm_async = lambda *a, **k: None
    e._maybe_summarize_session = lambda session_id: None
    e._save_message = lambda session_id, role, content, extra_data=None: e.saved.append((role, content, extra_data))
    e._try_direct_tool = lambda *a, **k: None
    for name in (
        "_try_image_generate_retry", "_try_image_edit_retry", "_try_media_direct",
        "_try_named_image_direct", "_try_image_edit_direct", "_try_music_video_direct",
        "_try_film_crew_direct", "_try_video_generate_direct", "_try_image_generate_direct",
    ):
        setattr(e, name, lambda *a, **k: None)

    scripted = list(replies)

    def _llm(messages, emit_fn, session_id, emit_tokens=True, max_tokens=768, iteration=1):
        return (scripted.pop(0) if scripted else "Done."), 1, 1

    e._call_llm_streaming = _llm
    e._last_llm_call_meta = {}

    monkeypatch.setattr(uce, "is_aborted", lambda session_id: False)
    monkeypatch.setattr(uce, "match_workstation_direct", lambda message: None)
    monkeypatch.setattr(su, "get_setting", lambda key, default=None: default)
    return e


def _run(e, message):
    events = []
    result = e._run_chat("sess-live", message, {"think": False}, lambda n, p: events.append((n, p)), "req-1", [])
    complete = [p for n, p in events if n == "chat:complete"][-1]
    saved = [extra for role, _content, extra in e.saved if role == "assistant"][-1]
    return result, complete, saved


def _run_recording(e, message):
    """_run, plus the prompt each model call saw."""
    seen = []
    scripted = e._call_llm_streaming

    def _record(messages, *args, **kwargs):
        seen.append(" ".join(str(m.get("content", "")) for m in messages))
        return scripted(messages, *args, **kwargs)

    e._call_llm_streaming = _record
    result, complete, _saved = _run(e, message)
    return result, complete, seen


class TestCurrentInformationTurn:
    def test_the_model_is_told_to_search_before_it_answers(self, monkeypatch, web_access, keyword_classifier):
        import backend.services.unified_chat_engine as uce

        e = _engine(monkeypatch, [_search_call("merger news"), "Here is what the search found."])

        result, _complete, seen = _run_recording(e, CURRENT_INFO)

        assert uce._LIVE_SEARCH_NOTE in seen[0]
        assert [name for name, _ in e.registry.executions] == ["web_search"]
        assert result["response"] == "Here is what the search found."

    def test_an_answer_without_a_search_is_asked_again_and_searches(
            self, monkeypatch, web_access, keyword_classifier):
        import backend.services.unified_chat_engine as uce

        e = _engine(monkeypatch, [
            "The merger closed last spring, according to your documents.",
            _search_call("merger news"),
            "Here is what the search found.",
        ])

        result, _complete, seen = _run_recording(e, CURRENT_INFO)

        assert uce._LIVE_SEARCH_NUDGE not in seen[0]
        assert uce._LIVE_SEARCH_NUDGE in seen[1]
        assert [name for name, _ in e.registry.executions] == ["web_search"]
        assert result["response"] == "Here is what the search found."

    def test_a_model_that_never_searches_gets_the_unverified_note(
            self, monkeypatch, web_access, keyword_classifier):
        e = _engine(monkeypatch, ["The merger closed last spring.", "The merger closed last spring."])

        result, complete, seen = _run_recording(e, CURRENT_INFO)

        assert len(seen) == 2, "asked again once, not in a loop"
        assert e.registry.executions == []
        assert result["response"].startswith(_UNVERIFIED)
        assert complete["response"] == result["response"]

    def test_with_web_search_off_the_model_is_told_and_not_asked_again(
            self, monkeypatch, web_access, keyword_classifier):
        import backend.services.unified_chat_engine as uce

        web_access(False)
        e = _engine(monkeypatch, ["The merger closed last spring."])

        result, _complete, seen = _run_recording(e, CURRENT_INFO)

        assert len(seen) == 1
        assert WEB_OFF in seen[0]
        assert uce._LIVE_SEARCH_NOTE not in seen[0]
        assert e.registry.executions == []
        assert result["response"] == f"{WEB_OFF}\n\nThe merger closed last spring."

    def test_a_reply_that_says_web_search_is_off_is_left_as_written(
            self, monkeypatch, web_access, keyword_classifier):
        web_access(False)
        reply = "Web search is off, so I can't check today's news. Turn it on in Settings → Network Access."
        e = _engine(monkeypatch, [reply])

        result, _complete, _seen = _run_recording(e, CURRENT_INFO)

        assert result["response"] == reply

    def test_ordinary_chat_is_left_alone(self, monkeypatch, web_access, keyword_classifier):
        import backend.services.unified_chat_engine as uce

        e = _engine(monkeypatch, ["Leaves drift and settle."])

        result, complete, seen = _run_recording(e, ORDINARY)

        assert len(seen) == 1
        assert uce._LIVE_SEARCH_NOTE not in seen[0]
        assert result["response"] == "Leaves drift and settle."
        assert "web_search_offer" not in complete
        assert "web_search_offer" not in result

    def test_no_reply_carries_an_offer_to_search(self, monkeypatch, web_access, keyword_classifier):
        e = _engine(monkeypatch, ["The merger closed last spring.", "The merger closed last spring."])

        result, complete, saved = _run(e, CURRENT_INFO)

        assert "web_search_offer" not in complete
        assert "web_search_offer" not in result
        assert not saved or "web_search_offer" not in saved


# ── Realtime nudge ──────────────────────────────────────────────────────────

_NUDGE = "You MUST call web_search"
_READ_CALL = "<tool_call>\n<tool>read_code</tool>\n<filepath>notes.md</filepath>\n</tool_call>"


def _prompts_after(monkeypatch, first_reply):
    """The prompts the model sees on a realtime question whose first reply is
    ``first_reply``, with web_search and read_code both succeeding."""
    e = _engine(monkeypatch, [first_reply, "Here is what I found."])
    e.registry = _Registry(["web_search", "read_code"], _Result(True, "Results."))
    seen = []
    scripted = e._call_llm_streaming

    def _record(messages, *args, **kwargs):
        seen.append(" ".join(str(m.get("content", "")) for m in messages))
        return scripted(messages, *args, **kwargs)

    e._call_llm_streaming = _record
    _run(e, CURRENT_INFO)
    return seen


class TestRealtimeNudge:
    def test_no_nudge_after_a_search_followed_by_another_tool(self, monkeypatch, web_access, keyword_classifier):
        seen = _prompts_after(monkeypatch, _search_call("merger news") + "\n" + _READ_CALL)
        assert len(seen) >= 2
        assert _NUDGE not in seen[1]

    def test_nudge_when_no_search_ran(self, monkeypatch, web_access, keyword_classifier):
        seen = _prompts_after(monkeypatch, _READ_CALL)
        assert len(seen) >= 2
        assert _NUDGE in seen[1]

    def test_web_search_succeeded(self):
        from backend.services.unified_chat_engine import _web_search_succeeded

        ran = [{"tool_calls": [{"tool_name": "web_search", "success": True},
                               {"tool_name": "read_code", "success": True}]}]
        failed = [{"tool_calls": [{"tool_name": "web_search", "success": False}]}]
        assert _web_search_succeeded(ran) is True
        assert _web_search_succeeded(failed) is False
        assert _web_search_succeeded([]) is False

    def test_no_nudge_to_search_with_web_search_off(self, monkeypatch, web_access, keyword_classifier):
        web_access(False)
        seen = _prompts_after(monkeypatch, _READ_CALL)
        assert len(seen) >= 2
        assert _NUDGE not in seen[1]


# The web-search keywords alone fire on "check my code" or "find my invoice";
# a current-information question needs the realtime signal too.
@pytest.mark.parametrize("message", [
    "check my code",
    "find my invoice from March",
    "how do I update my python packages",
    "make me a song about now",
    "what is the capital of France",
    "who is Ada Lovelace",
])
def test_ordinary_questions_do_not_ask_for_current_information(message):
    assert ic.asks_current_information(message) is False


@pytest.mark.parametrize("message", [
    "who won the game last night?",
    "what's the weather in Boston today",
    "bitcoin price today",
])
def test_current_information_questions_are_recognised(message):
    assert ic.asks_current_information(message) is True


def test_a_long_message_is_not_a_current_information_question(keyword_classifier):
    assert ic.asks_current_information("latest news " + "x" * ic.CURRENT_INFO_MAX_CHARS) is False
