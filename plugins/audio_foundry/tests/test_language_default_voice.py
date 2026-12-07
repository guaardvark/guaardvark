"""A saved voice as a language's default (issue #457).

A request that names a language and no voice is spoken in the saved voice
marked as that language's default; a named voice or clip always wins, and
with no default the request is spoken as before. Each language has at most
one default, kept in the voices' name records.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import service.app as app_module  # noqa: E402
from backends import saved_voices, voice_consent  # noqa: E402
from backends import voice_gen_chatterbox_mtl as chatterbox_mtl  # noqa: E402


def _clip(folder: Path, name: str, consented: bool = True) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    clip = folder / name
    clip.write_bytes(b"RIFF0000WAVEfmt " + name.encode())
    if consented:
        voice_consent.write_record(clip, source="test")
    return clip


@pytest.fixture
def refs(tmp_path, monkeypatch):
    """voice_references with two saved voices and a clip without consent;
    Chatterbox Multilingual and its languages reported installed."""
    uploads = tmp_path / "uploads"
    monkeypatch.setenv("GUAARDVARK_UPLOAD_DIR", str(uploads))
    folder = uploads / "voice_references"
    _clip(folder, "anna.wav")
    _clip(folder, "ben.wav")
    _clip(folder, "unasked.wav", consented=False)
    monkeypatch.setattr(chatterbox_mtl, "require_installed", lambda: None)
    monkeypatch.setattr(chatterbox_mtl, "require_language", lambda code: None)
    return folder


def test_no_language_has_a_default_until_one_is_set(refs):
    assert saved_voices.language_defaults() == {}
    assert saved_voices.default_voice_for("de") is None


def test_a_language_has_one_default_and_setting_it_moves_it(refs):
    assert saved_voices.set_language_default("clone:anna.wav", "DE") == {"de": "clone:anna.wav"}
    saved_voices.set_language_default("clone:anna.wav", "fr")
    defaults = saved_voices.set_language_default("clone:ben.wav", "de")
    assert defaults == {"de": "clone:ben.wav", "fr": "clone:anna.wav"}
    anna = next(v for v in saved_voices.list_voices() if v["id"] == "clone:anna.wav")
    assert anna["default_for"] == ["fr"]


def test_clearing_a_default_leaves_the_name_and_other_languages(refs):
    saved_voices.write_meta(refs / "anna.wav", name="Anna")
    saved_voices.set_language_default("clone:anna.wav", "de")
    saved_voices.set_language_default("clone:anna.wav", "fr")
    assert saved_voices.set_language_default("clone:anna.wav", "de", default=False) == {"fr": "clone:anna.wav"}
    assert saved_voices.display_name(refs / "anna.wav") == "Anna"


def test_renaming_keeps_the_default(refs):
    saved_voices.set_language_default("clone:anna.wav", "de")
    saved_voices.write_meta(refs / "anna.wav", name="Anna DE")
    assert saved_voices.default_voice_for("de") == "clone:anna.wav"


def test_only_a_saved_voice_can_be_a_default(refs):
    with pytest.raises(voice_consent.ConsentRequired):
        saved_voices.set_language_default("clone:unasked.wav", "de")
    with pytest.raises(ValueError):
        saved_voices.set_language_default("clone:anna.wav", " ")


def test_withdrawn_consent_ends_the_default(refs):
    saved_voices.set_language_default("clone:anna.wav", "de")
    voice_consent.remove_record(refs / "anna.wav")
    assert saved_voices.default_voice_for("de") is None


def _checked(**body):
    return app_module._checked_voice_request(app_module.VoiceRequest(text="Hallo", **body))


def test_a_language_without_a_voice_is_spoken_in_its_default(refs):
    saved_voices.set_language_default("clone:anna.wav", "de")
    req = _checked(language="de")
    assert Path(req.reference_clip_path) == (refs / "anna.wav").resolve()
    assert req.voice_id is None


@pytest.mark.parametrize("body", [
    {"language": "de", "voice_id": "clone:ben.wav"},
    {"language": "de", "reference_clip_path": "ben.wav"},
])
def test_a_named_voice_wins_over_the_default(refs, body):
    saved_voices.set_language_default("clone:anna.wav", "de")
    req = _checked(**body)
    assert Path(req.reference_clip_path).name == "ben.wav"


def test_english_has_a_default_too(refs):
    saved_voices.set_language_default("clone:ben.wav", "en")
    assert Path(_checked(language="en").reference_clip_path).name == "ben.wav"


@pytest.mark.parametrize("body", [
    {"language": "fr"},                           # no default for French
    {},                                           # no language named
    {"language": "de", "backend": "kokoro"},      # Kokoro has no saved voices
])
def test_without_a_default_for_the_request_nothing_changes(refs, body):
    saved_voices.set_language_default("clone:anna.wav", "de")
    saved_voices.set_language_default("clone:anna.wav", "en")
    if body.get("backend") == "kokoro":
        with pytest.raises(app_module.HTTPException) as refused:
            _checked(**body)
        assert refused.value.status_code == 400     # refused as before, not cloned
        return
    req = _checked(**body)
    assert req.reference_clip_path is None and req.voice_id is None
