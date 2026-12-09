"""Voice script markup: pauses, emotion spans and reaction tags.

The parser (backends/voice_markup.py) on its own, then Chatterbox's _generate
with a stand-in model that records what each chunk was asked for, so the tests
see the per-line delivery and the exact silence the WAV gets. No GPU or weights.
"""
from __future__ import annotations

import numpy as np
import pytest
import soundfile as sf

from backends import voice_markup as vm
from backends.voice_gen_chatterbox import ChatterboxBackend
from backends.voice_gen_chatterbox_turbo import ChatterboxTurboBackend, wants_turbo


def _speech(parsed):
    return [it for it in parsed.items if isinstance(it, vm.SpeechSegment)]


def _pauses(parsed):
    return [round(it.duration_s, 3) for it in parsed.items if isinstance(it, vm.PauseSegment)]


@pytest.mark.parametrize("tag, seconds", [
    ("[pause 1.5s]", 1.5), ("[pause 500ms]", 0.5), ("[pause 2]", 2.0),
    ("[PAUSE 1s]", 1.0), ("[break 0.75s]", 0.75), ("[pause 99s]", vm.MAX_PAUSE_S), ("[pause 1ms]", vm.MIN_PAUSE_S),
])
def test_a_pause_tag_becomes_that_much_silence(tag, seconds):
    parsed = vm.parse_script(f"One. {tag} Two.")
    assert [s.text for s in _speech(parsed)] == ["One.", "Two."]
    assert _pauses(parsed) == [seconds]


def test_plain_text_is_one_neutral_segment_and_no_markup():
    parsed = vm.parse_script("Just a plain line. And another.")
    assert parsed.used_markup is False
    assert len(parsed.items) == 1
    seg = parsed.items[0]
    assert seg.text == "Just a plain line. And another."
    assert (seg.emotion, seg.exaggeration, seg.cfg_weight, seg.temperature) == ("neutral", 0.5, 0.5, 0.8)


def test_a_blank_line_adds_a_breath_and_a_single_line_break_stays():
    parsed = vm.parse_script("First line\nsecond line\n\nNext paragraph.")
    assert [s.text for s in _speech(parsed)] == ["First line\nsecond line", "Next paragraph."]
    assert _pauses(parsed) == [vm.DEFAULT_PARAGRAPH_PAUSE_S]


def test_a_blank_line_next_to_a_pause_tag_does_not_add_to_it():
    parsed = vm.parse_script("One. [pause 1.2s]\n\nTwo.")
    assert _pauses(parsed) == [1.2]


def test_leading_and_trailing_blank_lines_add_no_silence():
    assert _pauses(vm.parse_script("\n\nOnly line.\n\n")) == []


def test_an_emotion_span_reads_its_words_that_way_and_then_returns():
    parsed = vm.parse_script("Calm start. [angry]Get out![/angry] Back again.", base_emotion="warm")
    segs = _speech(parsed)
    assert [(s.text, s.emotion) for s in segs] == [
        ("Calm start.", "warm"), ("Get out!", "angry"), ("Back again.", "warm"),
    ]
    assert segs[1].exaggeration == vm.EMOTION_PRESETS["angry"]["exaggeration"]


def test_aliases_open_and_close_their_preset():
    segs = _speech(vm.parse_script("[shout]Run[/shout] [whisper]quiet[/whisper]"))
    assert [s.emotion for s in segs] == ["yell", "calm"]


def test_yell_ends_its_line_with_an_exclamation():
    segs = _speech(vm.parse_script("[yell]Shut it down.[/yell] [yell]Now[/yell]"))
    assert [s.text for s in segs] == ["Shut it down! Now!"]


def test_tone_holds_until_reset():
    segs = _speech(vm.parse_script("[tone: sad]One. [pause 1s] Two. [tone: reset] Three."))
    assert [(s.text, s.emotion) for s in segs] == [("One.", "sad"), ("Two.", "sad"), ("Three.", "neutral")]


def test_numeric_spans_change_one_knob_and_restore_it():
    segs = _speech(vm.parse_script("A. [intensity 1.3]B.[/intensity] [pace 0.2]C.[/pace] D."))
    assert [(s.text, s.exaggeration, s.cfg_weight) for s in segs] == [
        ("A.", 0.5, 0.5), ("B.", 1.3, 0.5), ("C.", 0.5, 0.2), ("D.", 0.5, 0.5),
    ]


def test_request_knobs_override_the_base_preset():
    seg = _speech(vm.parse_script("Line.", base_emotion="sad", base_exaggeration=0.9))[0]
    assert (seg.emotion, seg.exaggeration, seg.cfg_weight) == ("sad", 0.9, vm.EMOTION_PRESETS["sad"]["cfg_weight"])


def test_unknown_brackets_and_escaped_tags_are_read_as_written():
    segs = _speech(vm.parse_script(r"He said [sic] it, see [1]. Type \[pause 1s] here."))
    assert [s.text for s in segs] == ["He said [sic] it, see [1]. Type [pause 1s] here."]


def test_reactions_are_left_out_unless_kept():
    left_out = vm.parse_script("Oh really? [chuckle] Fine. [clear throat]")
    assert [s.text for s in _speech(left_out)] == ["Oh really? Fine."]
    assert left_out.filtered_reactions == ["chuckle", "clear throat"]
    kept = vm.parse_script("Oh really? [chuckle] Fine.", keep_reactions=True)
    assert [s.text for s in _speech(kept)] == ["Oh really? [chuckle] Fine."]


def test_strip_markup_gives_the_spoken_words():
    assert vm.strip_markup("[angry]Hello[/angry] [pause 1s] world [laugh]") == "Hello world"


def test_unknown_emotion_is_refused():
    with pytest.raises(ValueError):
        vm.parse_script("x", base_emotion="furious")


# ---------- Chatterbox synthesis with a stand-in model -----------------------

SR = 24000


class RecordingTTS:
    """Answers each generate() with 0.1 s of tone and records its keywords."""

    def __init__(self, accepts_knobs=True):
        self.calls = []
        self.conds = "stock"
        if not accepts_knobs:
            self.generate = self._generate_turbo  # type: ignore[method-assign]

    def generate(self, text, exaggeration=0.5, cfg_weight=0.5, temperature=0.8):
        self.calls.append({"text": text, "exaggeration": exaggeration, "cfg_weight": cfg_weight, "temperature": temperature})
        return np.full(SR // 10, 0.5, dtype=np.float32)

    def _generate_turbo(self, text, temperature=0.8):
        self.calls.append({"text": text, "temperature": temperature})
        return np.full(SR // 10, 0.5, dtype=np.float32)


def _backend(cls, tmp_path, monkeypatch, model):
    backend = cls(tmp_path / "out")
    backend._model = model
    backend._stock_conds = model.conds
    monkeypatch.setattr(backend, "post_process", lambda path, output_format="wav": path)
    return backend


def test_each_line_is_spoken_with_its_own_delivery_and_pauses_are_exact(tmp_path, monkeypatch):
    model = RecordingTTS()
    backend = _backend(ChatterboxBackend, tmp_path, monkeypatch, model)
    result = backend.generate(text="Steady now. [pause 1.5s] [angry]Get out![/angry]", emotion="calm")

    assert [(c["text"], c["exaggeration"], c["cfg_weight"]) for c in model.calls] == [
        ("Steady now.", 0.2, 0.65), ("Get out!", 1.25, 0.35),
    ]
    audio, rate = sf.read(str(result.path), dtype="float32")
    assert rate == SR
    # Two 0.1 s chunks around 1.5 s of silence.
    assert len(audio) == SR // 10 * 2 + int(1.5 * SR)
    gap = audio[SR // 10: SR // 10 + int(1.5 * SR)]
    assert not gap.any()
    # Chunks next to the pause fade to zero instead of clicking.
    assert audio[SR // 10 - 1] == 0.0 and audio[SR // 10 + int(1.5 * SR)] == 0.0
    assert result.meta["pauses"] == 1 and result.meta["emotion"] == "calm"


def test_reactions_never_reach_the_standard_model(tmp_path, monkeypatch):
    model = RecordingTTS()
    backend = _backend(ChatterboxBackend, tmp_path, monkeypatch, model)
    backend.generate(text="Well [laugh] that went fine. [sigh]")
    assert [c["text"] for c in model.calls] == ["Well that went fine."]


def test_a_script_of_tags_alone_is_refused_before_any_audio(tmp_path, monkeypatch):
    model = RecordingTTS()
    backend = _backend(ChatterboxBackend, tmp_path, monkeypatch, model)
    with pytest.raises(ValueError):
        backend.generate(text="[laugh] [pause 1s]")
    assert model.calls == []


def test_turbo_keeps_reactions_and_sends_no_emotion_knobs(tmp_path, monkeypatch):
    model = RecordingTTS(accepts_knobs=False)
    backend = _backend(ChatterboxTurboBackend, tmp_path, monkeypatch, model)
    result = backend.generate(text="Oh really? [chuckle] Fine.", exaggeration=1.2)
    assert model.calls == [{"text": "Oh really? [chuckle] Fine.", "temperature": 0.8}]
    assert result.meta["model"] == "turbo" and result.meta["exaggeration"] is None


def test_turbo_refuses_a_clip_of_five_seconds_or_less(tmp_path, monkeypatch):
    model = RecordingTTS(accepts_knobs=False)
    backend = _backend(ChatterboxTurboBackend, tmp_path, monkeypatch, model)
    monkeypatch.setattr("backends.voice_consent.require_consent", lambda clip: clip)
    clip = tmp_path / "short.wav"
    sf.write(str(clip), np.zeros(SR * 4, dtype=np.float32), SR)
    with pytest.raises(ValueError, match="longer than 5"):
        backend.generate(text="Hello there.", reference_clip_path=str(clip))
    assert model.calls == []


def test_turbo_is_asked_for_by_name():
    assert wants_turbo({"chatterbox_model": "Turbo"}) is True
    assert wants_turbo({"chatterbox_model": "english"}) is False
    assert wants_turbo({}) is False
