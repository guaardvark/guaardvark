"""Phonemes: the spelling fallback, the script's bookkeeping and the choice between them. The
misaki run itself is proven on the real path in Task 19."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

from backend.services import audio_foundry_models, mouth_pass as mp

SCRIPT = Path(audio_foundry_models.PLUGIN_DIR) / "scripts" / "phonemes.py"


def _script():
    spec = importlib.util.spec_from_file_location("phonemes_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_spelling_gives_closures_and_rough_vowels():
    assert mp.letter_phonemes("move") == ["m", "ɔ", "v"]
    assert mp.letter_phonemes("Tell") == ["t", "ɛ", "l"]
    assert mp.letter_phonemes("why") == ["w", "h", "ɪ"]
    assert mp.letter_phonemes("you") == ["j", "ɔ", "u"]
    assert mp.letter_phonemes("me") == ["m", "ɛ"] and mp.letter_phonemes("'") == []


def test_without_the_plugin_venv_phonemes_come_from_letters(monkeypatch):
    monkeypatch.setattr(audio_foundry_models, "plugin_venv_python", lambda: None)
    got = mp.phonemes(["Count every stone"])
    assert got["source"] == "letters" and "not installed" in got["reason"]
    assert got["lines"][0]["words"][0] == ["count", ["k", "ɔ", "u", "n", "t"]]


def test_without_the_language_pack_the_script_is_not_started(monkeypatch):
    started = []
    monkeypatch.setattr(audio_foundry_models, "plugin_venv_python", lambda: Path("/nonexistent/python"))
    monkeypatch.setattr(audio_foundry_models, "venv_has_package", lambda name: name == "misaki")
    monkeypatch.setattr(mp.subprocess, "run", lambda *a, **k: started.append(a))
    assert mp.phonemes(["Count"])["source"] == "letters" and started == []


def test_the_script_lists_tokens_and_refuses_without_the_pack():
    script = _script()
    tokens = [SimpleNamespace(text="Oh", phonemes="ˈO"), SimpleNamespace(text=",", phonemes=","),
              SimpleNamespace(text="tell", phonemes="tˈɛl"), SimpleNamespace(text="Zyx", phonemes=None)]
    assert script.rows(["Oh, tell Zyx"], lambda line: ("", tokens)) == [
        {"line": "Oh, tell Zyx", "tokens": [["Oh", "ˈO"], [",", ","], ["tell", "tˈɛl"], ["Zyx", None]]}]
    assert script.refusal(True) is None and "en_core_web_sm" in script.refusal(False)
