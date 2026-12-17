"""A reply Ollama refuses because it cannot parse the tool call in it is asked for again, not shown as an error."""
import threading
from unittest.mock import patch

import pytest

import backend.services.unified_chat_engine as uce

REFUSED = "expected '{' in tool call (status code: 500)"
GOOD = [{"message": {"content": "[tool_call]\n[tool]web_search[/tool]\n[/tool_call]"}, "done": True}]


def _engine():
    class _LLM:
        model = "gemma4:12b"
        context_window = 8192
        additional_kwargs = {"num_ctx": 8192}

    e = uce.UnifiedChatEngine.__new__(uce.UnifiedChatEngine)
    e.llm = _LLM()
    e.app = None
    e._think = False
    e._lock = threading.Lock()
    return e


def _call(replies):
    sent = []

    def chat(**kwargs):
        sent.append(kwargs["messages"])
        reply = replies[min(len(sent), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return iter(reply)

    with patch("ollama.chat", side_effect=chat), \
         patch("backend.utils.ollama_resource_manager.gpu_job_running", return_value=False), \
         patch.object(uce, "is_aborted", return_value=False):
        out = _engine()._call_llm_streaming([{"role": "user", "content": "who won?"}], lambda *a: None, "s")
    return out, sent


def test_the_call_is_asked_for_again():
    (text, _in, _out), sent = _call([RuntimeError(REFUSED), GOOD])
    assert "web_search" in text
    assert len(sent) == 2
    assert "could not be read" in sent[1][-1]["content"]


def test_it_gives_up_after_the_retries():
    with pytest.raises(RuntimeError):
        _call([RuntimeError(REFUSED)])


@pytest.mark.parametrize("error, unreadable", [
    (REFUSED, True),
    ("model requires more system memory (status code: 500)", False),
    ("EOF (status code: -1)", False),
])
def test_only_refused_tool_calls_count(error, unreadable):
    assert uce._unreadable_call(error) is unreadable


@pytest.mark.parametrize("message, live", [
    ("Thank you, who won the last Pittsburgh Steelers game?", True),
    ("And what is the price of gold today?", True),
    ("Who won the last game of the 1960 World Series?", False),
    ("Is this the next race condition in my code?", False),
    ("What is the capital of Australia?", False),
])
def test_questions_about_the_latest_event_are_current(message, live):
    assert uce.UnifiedChatEngine._is_realtime_query(message) is live
