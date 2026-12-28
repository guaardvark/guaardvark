"""On the small install a picture or video asked for in words gets a plain answer, not a failed tool."""
import pytest

from backend.services.turn_router import Route
from backend.services.unified_chat_engine import UnifiedChatEngine


@pytest.fixture
def engine(monkeypatch):
    said = []
    engine = object.__new__(UnifiedChatEngine)
    monkeypatch.setattr(engine, "_save_message", lambda *a, **k: said.append(a[1:]), raising=False)
    monkeypatch.setattr(engine, "_try_image_generate_direct", lambda *a, **k: {"response": "drawn"}, raising=False)
    engine.said = said
    return engine


def _ask(engine):
    return engine._shortcut(Route.NEW_IMAGE, {}, "draw a cat", "s1", {}, lambda *a, **k: None, "r1")


def test_the_small_install_says_what_it_leaves_out(engine, monkeypatch):
    monkeypatch.setenv("GUAARDVARK_INSTALL_SET", "chat")
    assert "isn't part of" in _ask(engine)["response"]
    assert [role for role, _ in engine.said] == ["user", "assistant"]


def test_a_full_install_draws(engine, monkeypatch):
    monkeypatch.delenv("GUAARDVARK_INSTALL_SET", raising=False)
    assert _ask(engine)["response"] == "drawn"
