"""The Cast sheet planner asks an installed chat model, not a hard-coded tag.

`_default_llm` sent every ShotDesigner call to gemma4:12b. Without that tag
Ollama answered 404 twelve times (4 batches x 3 tries) and every one of the 32
shots came back without expression, lighting or scene (issue #579).
"""
from __future__ import annotations

import sys
import types
from unittest.mock import patch

from backend.services import character_generator_service as cgs

RESOLVER = "backend.services.ollama_chat_model"


def _fake_ollama(calls: list):
    mod = types.ModuleType("ollama")

    def chat(*, model, messages, format=None, **kw):
        calls.append(model)
        return {"message": {"content": "{}"}}

    mod.chat = chat
    return mod


def test_default_llm_uses_an_installed_model_when_the_preferred_one_is_missing():
    calls: list = []
    with patch.dict(sys.modules, {"ollama": _fake_ollama(calls)}), \
         patch(f"{RESOLVER}.installed_chat_tags", return_value={"qwen3.5:9b"}), \
         patch(f"{RESOLVER}._saved_active_model", return_value="qwen3.5:9b"):
        cgs._default_llm(system="s", user="u")
    assert calls == ["qwen3.5:9b"]


def test_default_llm_keeps_the_preferred_model_when_installed():
    calls: list = []
    with patch.dict(sys.modules, {"ollama": _fake_ollama(calls)}), \
         patch(f"{RESOLVER}.installed_chat_tags", return_value={"gemma4:12b", "qwen3.5:9b"}):
        cgs._default_llm(system="s", user="u")
    assert calls == ["gemma4:12b"]


def test_sheet_planner_reaches_the_installed_model():
    """End to end through ShotDesigner: no call goes to the missing tag."""
    calls: list = []
    with patch.dict(sys.modules, {"ollama": _fake_ollama(calls)}), \
         patch(f"{RESOLVER}.installed_chat_tags", return_value={"qwen3.5:9b"}), \
         patch(f"{RESOLVER}._saved_active_model", return_value="qwen3.5:9b"):
        cgs.generate_character_sheet(
            "Test", n=8, existing_bible="a man with brown hair", invent_bible=False,
            max_batch_retries=0,
        )
    assert calls, "the planner never asked a model"
    assert set(calls) == {"qwen3.5:9b"}


def test_shots_without_variations_are_logged(caplog):
    """When the model cannot answer, the padded shots are named in the log."""
    def broken_llm(*, system, user, model):
        raise RuntimeError("model 'gemma4:12b' not found (status code: 404)")

    with caplog.at_level("WARNING", logger=cgs.log.name):
        plan = cgs.generate_character_sheet(
            "Test", n=8, llm=broken_llm, existing_bible="a man with brown hair",
            invent_bible=False, max_batch_retries=1,
        )
    assert len(plan["shots"]) == 8
    msgs = [r.getMessage() for r in caplog.records if "no expression, lighting or scene" in r.getMessage()]
    assert msgs, caplog.text
    assert "8 of 8" in msgs[0] and "404" in msgs[0] and "2 tries" in msgs[0]
