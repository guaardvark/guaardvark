"""Which Ollama model checks a Cast shot's angle, and an empty reply (#578).

The angle check used the general vision auto-detect, which ranks by pointing
confidence for screen clicks and then by name. On a shared Ollama that picked a
9.7 GB Q8 model another app had installed, reloaded for every shot.
"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.services import character_angle_verify as cav
from backend.services import model_capability_resolver as mcr

GB = 1000.0


@pytest.fixture
def ollama(monkeypatch):
    """A fake Ollama: installed models with sizes in MB, which are resident."""
    state = {"installed": {}, "resident": [], "vision": set()}
    monkeypatch.setattr(mcr, "_installed", lambda: list(state["installed"]))
    monkeypatch.setattr(mcr, "_resident", lambda: list(state["resident"]))
    monkeypatch.setattr(mcr, "_size_mb", lambda tag: state["installed"].get(tag, 1e9))
    monkeypatch.setattr(mcr, "sees_natively", lambda tag: tag in state["vision"])
    monkeypatch.setattr(mcr, "coords_for", lambda tag: SimpleNamespace(confidence=0.9))
    return state


def test_preferred_model_in_measured_order(ollama):
    ollama["installed"] = {"gemma3:4b": 3.3 * GB, "qwen3.5:9b": 6.6 * GB, "qwen3.5:4b": 3.4 * GB}
    assert cav.angle_check_model() == "qwen3.5:4b"
    del ollama["installed"]["qwen3.5:4b"]
    assert cav.angle_check_model() == "qwen3.5:9b"


def test_a_resident_preferred_model_is_used_first(ollama):
    ollama["installed"] = {"qwen3.5:4b": 3.4 * GB, "qwen3.5:9b": 6.6 * GB}
    ollama["resident"] = ["qwen3.5:9b"]
    assert cav.angle_check_model() == "qwen3.5:9b"


def test_preferred_beats_an_alphabetically_earlier_big_model(ollama):
    big = "hf.co/mradermacher/Ornith-1.5-9B-uncensored-GGUF:Q8_0"
    ollama["installed"] = {big: 9.7 * GB, "qwen3.5:4b": 3.4 * GB}
    ollama["vision"] = {big, "qwen3.5:4b"}
    assert cav.angle_check_model() == "qwen3.5:4b"


def test_fallback_skips_models_above_the_limit(ollama):
    big, small = "hf.co/some/big-vision:Q8_0", "zz-small-vision:latest"
    ollama["installed"] = {big: 9.7 * GB, "qwen3.8:27b": 17 * GB, small: 2.0 * GB}
    ollama["vision"] = {big, "qwen3.8:27b", small}
    assert cav.angle_check_model() == small


def test_nothing_small_enough_is_reported_not_loaded(ollama, tmp_path):
    from PIL import Image
    ollama["installed"] = {"qwen3.8:27b": 17 * GB}
    ollama["vision"] = {"qwen3.8:27b"}
    assert cav.angle_check_model() is None
    img = tmp_path / "x.png"
    Image.new("RGB", (8, 8)).save(img)
    out = cav.classify_image_angle(str(img))
    assert out["ok"] is False
    assert "no vision model for the angle check" in out["error"]


def test_empty_reply_is_no_answer_with_the_model_name(tmp_path, caplog):
    from PIL import Image
    img = tmp_path / "x.png"
    Image.new("RGB", (8, 8)).save(img)
    az = MagicMock()
    az.analyze.return_value = SimpleNamespace(success=True, description="", model_used="qwen3-vl:4b", error=None)
    with caplog.at_level("WARNING", logger=cav.__name__):
        out = cav.classify_image_angle(str(img), analyzer=az)
    assert out == {"ok": False, "angle": None, "raw": "", "model": "qwen3-vl:4b",
                   "error": "no answer from qwen3-vl:4b"}
    assert "qwen3-vl:4b gave no answer" in caplog.text
