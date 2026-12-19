"""Visible chat tokens go out in batches, never out of order.

The page re-renders the reply for every chat:token event; Ollama sends about
one token per chunk. _TokenCoalescer joins consecutive plain tokens, sends the
first one of a call at once, and sends what it holds before any other event.
"""
import pytest

import backend.services.unified_chat_engine as uce


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(uce.time, "monotonic", c)
    return c


def _tok(text, sid="s1"):
    return ("chat:token", {"content": text, "session_id": sid})


def test_first_token_at_once_then_batched_until_the_window_passes(clock):
    sent = []
    emit = uce._TokenCoalescer(lambda e, d=None, *a, **k: sent.append((e, d)))
    emit(*_tok("Hel"))
    assert sent == [_tok("Hel")]
    emit(*_tok("lo"))
    emit(*_tok(" wor"))
    assert len(sent) == 1
    clock.now += uce._TOKEN_FLUSH_SECS + 0.001
    emit.tick()
    assert sent[-1] == _tok("lo wor")
    emit(*_tok("ld"))
    emit.flush()
    assert "".join(d["content"] for _e, d in sent) == "Hello world"


def test_other_events_send_held_text_first(clock):
    sent = []
    emit = uce._TokenCoalescer(lambda e, d=None, *a, **k: sent.append((e, d)))
    emit(*_tok("a"))
    emit(*_tok("b"))
    emit(*_tok("c"))
    emit("chat:tool_call", {"session_id": "s1", "tool_name": "web_search"})
    emit("chat:token", {"content": "", "reset": True, "session_id": "s1"})
    assert sent == [
        _tok("a"),
        _tok("bc"),
        ("chat:tool_call", {"session_id": "s1", "tool_name": "web_search"}),
        ("chat:token", {"content": "", "reset": True, "session_id": "s1"}),
    ]


def test_a_large_batch_goes_out_without_waiting(clock):
    sent = []
    emit = uce._TokenCoalescer(lambda e, d=None, *a, **k: sent.append((e, d)))
    emit(*_tok("x"))
    emit(*_tok("y" * uce._TOKEN_FLUSH_CHARS))
    assert sent[-1] == _tok("y" * uce._TOKEN_FLUSH_CHARS)


def test_call_llm_streaming_sends_what_is_held_when_it_returns(monkeypatch):
    sent = []

    def unbatched(self, messages, emit_fn, session_id, **kwargs):
        assert isinstance(emit_fn, uce._TokenCoalescer)
        for piece in ("one ", "two ", "three"):
            emit_fn("chat:token", {"content": piece, "session_id": session_id})
        return "one two three", 1, 3

    monkeypatch.setattr(uce.UnifiedChatEngine, "_call_llm_streaming_unbatched", unbatched)
    engine = uce.UnifiedChatEngine.__new__(uce.UnifiedChatEngine)
    out = engine._call_llm_streaming([], lambda e, d=None: sent.append((e, d)), "s9")
    assert out == ("one two three", 1, 3)
    assert "".join(d["content"] for _e, d in sent) == "one two three"
    assert len(sent) == 2  # the first token at once, the rest in one batch
