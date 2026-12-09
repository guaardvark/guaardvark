"""ACE-Step 1.5 "cover": a new take of a recording, at the recording's length,
with the planner out of VRAM (issue #507). No GPU here: acestep, torch and
soundfile are faked; the runner is the real script.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("run_acestep15_cover_under_test", PLUGIN_ROOT / "scripts" / "run_acestep15.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)

RATE = 48000


class _Params:
    def __init__(self, **kw):
        self.__dict__.update(kw)
        self.cot_bpm = None
        self.cot_keyscale = ""
        self.cot_timesignature = ""


@pytest.fixture
def fakes(monkeypatch, tmp_path):
    calls = []
    lengths = {}

    def generate_music(dit, lm, params, config, save_dir):
        calls.append({"lm": lm, "params": params})
        out = Path(save_dir) / "take.wav"
        out.write_bytes(b"RIFF")
        lengths["last take"] = params.duration
        return SimpleNamespace(success=True, audios=[{"path": str(out)}], error=None, status_message="")

    inference = ModuleType("acestep.inference")
    inference.GenerationParams = _Params
    inference.GenerationConfig = lambda **kw: SimpleNamespace(**kw)
    inference.generate_music = generate_music
    acestep = ModuleType("acestep")
    acestep.inference = inference
    monkeypatch.setitem(sys.modules, "acestep", acestep)
    monkeypatch.setitem(sys.modules, "acestep.inference", inference)

    def info(path):
        frames = int(round(lengths.get(path, lengths.get("last take", 0)) * RATE))
        return SimpleNamespace(frames=frames, samplerate=RATE, channels=2)

    monkeypatch.setitem(sys.modules, "soundfile", SimpleNamespace(info=info))
    cuda = SimpleNamespace(is_available=lambda: True, empty_cache=lambda: None, manual_seed_all=lambda s: None)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda, manual_seed=lambda s: None))

    src = tmp_path / "recording.wav"
    src.write_bytes(b"RIFF")
    lengths[str(src)] = 207.52

    loads = []
    monkeypatch.setattr(runner, "_dit", object())
    monkeypatch.setattr(runner, "_lm", "planner")
    monkeypatch.setattr(runner, "_planner_offload", False)
    monkeypatch.setattr(runner, "_load_planner", lambda offload: (loads.append(offload) or "planner again", None))
    return SimpleNamespace(calls=calls, loads=loads, src=src, out=tmp_path / "out")


def _cover(fakes, **extra):
    return {"style_prompt": "death metal", "lyrics": "[verse]\nla", "task": "cover",
            "src_path": str(fakes.src), "cover_strength": 0.6, "duration_s": 30.0,
            "out_path": str(fakes.out / "cover.wav"), "seed": 1, **extra}


def test_a_cover_is_the_recordings_length_without_the_planner(fakes):
    res = runner._do_generate(_cover(fakes))

    assert res["ok"] is True
    assert res["duration_s"] == pytest.approx(207.52)
    call = fakes.calls[-1]
    assert call["lm"] is None
    p = call["params"]
    assert p.task_type == "cover"
    assert p.src_audio == str(fakes.src)
    assert p.audio_cover_strength == 0.6
    assert p.duration == pytest.approx(207.52)
    assert (p.thinking, p.use_cot_caption, p.use_cot_metas, p.use_cot_language) == (False, False, False, False)
    assert runner._lm is None


def test_cover_strength_stays_between_0_and_1(fakes):
    runner._do_generate(_cover(fakes, cover_strength=3))
    assert fakes.calls[-1]["params"].audio_cover_strength == 1.0
    runner._do_generate(_cover(fakes, cover_strength=-1))
    assert fakes.calls[-1]["params"].audio_cover_strength == 0.0


def test_a_song_after_a_cover_gets_its_planner_back(fakes):
    runner._do_generate(_cover(fakes))
    res = runner._do_generate({"style_prompt": "garage rock", "duration_s": 30.0, "seed": 1,
                               "out_path": str(fakes.out / "song.wav")})

    assert res["ok"] is True
    assert fakes.loads == [False]
    call = fakes.calls[-1]
    assert call["lm"] == "planner again"
    assert call["params"].task_type == "text2music"
    assert not hasattr(call["params"], "src_audio")


def test_a_plan_after_a_cover_gets_its_planner_back(fakes, monkeypatch):
    runner._do_generate(_cover(fakes))
    monkeypatch.setattr(runner, "_expand_query", lambda *a: ({"caption": "rock"}, ""))
    res = runner._do_plan({"query": "rock"})

    assert res["ok"] is True
    assert fakes.loads == [False]


def test_a_song_with_its_planner_loaded_does_not_load_it_again(fakes):
    runner._do_generate({"style_prompt": "rock", "duration_s": 30.0, "seed": 1,
                         "out_path": str(fakes.out / "song.wav")})
    assert fakes.loads == []
    assert fakes.calls[-1]["lm"] == "planner"


@pytest.mark.parametrize("src", ["", "relative.wav", "/no/such/recording.wav"])
def test_a_cover_without_its_recording_is_refused(fakes, src):
    res = runner._do_generate(_cover(fakes, src_path=src))
    assert res == {"ok": False, "error": "The recording to cover was not found."}
    assert fakes.calls == []


def test_an_unknown_task_is_refused(fakes):
    res = runner._do_generate(_cover(fakes, task="repaint"))
    assert res["ok"] is False
    assert "repaint" in res["error"]
    assert fakes.calls == []
