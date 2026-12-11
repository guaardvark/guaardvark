"""POST /generate/music with cover_path: a recording covered by ACE-Step 1.5 (issue #507).

What the service refuses before a job is queued, what the backend sends its
runner, and that the runner is ended after every cover. No GPU or model: the
runner is not started; its replies are faked.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

np = pytest.importorskip("numpy")
sf = pytest.importorskip("soundfile")
pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import service.app as app_module  # noqa: E402
import service.dispatcher as dispatcher_module  # noqa: E402
from backends import music_gen_acestep15 as m  # noqa: E402
from backends.base import GenerationResult  # noqa: E402
from service.dispatcher import Dispatcher, Intent  # noqa: E402

client = TestClient(app_module.app, base_url="http://127.0.0.1:8206")


def _wav(path: Path, seconds: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.zeros((int(seconds * 8000), 2), dtype="float32"), 8000)
    return path


@pytest.fixture
def library(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    monkeypatch.setenv("GUAARDVARK_UPLOAD_DIR", str(uploads))
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(app_module, "_out_dir", out)
    seen = []
    monkeypatch.setattr(app_module, "_dispatch", lambda intent, req: seen.append(req) or {"ok": True})
    return {"uploads": uploads, "tmp": tmp_path, "seen": seen}


def _cover(path, **extra):
    return {"model": "ace-step-1.5", "style_prompt": "death metal", "cover_path": str(path), **extra}


def test_a_cover_gets_the_recordings_path_and_length(library):
    rec = _wav(library["uploads"] / "Audio" / "take.wav", 12.5)
    r = client.post("/generate/music", json=_cover(rec, cover_strength=0.3))

    assert r.status_code == 200
    req = library["seen"][-1]
    assert req.cover_path == str(rec.resolve())
    assert req.duration_s == pytest.approx(12.5)
    assert req.cover_strength == 0.3


def test_a_song_saved_as_mp3_can_be_covered(library):
    # The Music tab can save a song as MP3 (#529); a cover reads its length from it.
    if "MP3" not in sf.available_formats():
        pytest.skip("this libsndfile cannot write MP3")
    rec = library["uploads"] / "Audio" / "song.mp3"
    rec.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(rec), np.zeros((int(6.0 * 44100), 2), dtype="float32"), 44100, format="MP3")
    r = client.post("/generate/music", json=_cover(rec))

    assert r.status_code == 200
    req = library["seen"][-1]
    assert req.cover_path == str(rec.resolve())
    assert req.duration_s == pytest.approx(6.0, abs=0.1)


def test_a_cover_is_for_ace_step_15_only(library):
    rec = _wav(library["uploads"] / "Audio" / "take.wav", 2)
    for model in (None, "ace-step"):
        body = _cover(rec)
        body["model"] = model
        r = client.post("/generate/music", json=body)
        assert r.status_code == 400
        assert "ACE-Step 1.5" in r.json()["detail"]
    assert library["seen"] == []


def test_a_recording_outside_the_library_is_not_read(library):
    rec = _wav(library["tmp"] / "elsewhere" / "take.wav", 2)
    r = client.post("/generate/music", json=_cover(rec))
    assert r.status_code == 400
    assert library["seen"] == []


def test_a_file_that_is_not_audio_is_refused(library):
    rec = library["uploads"] / "Audio" / "take.wav"
    rec.parent.mkdir(parents=True)
    rec.write_bytes(b"not a wav")
    r = client.post("/generate/music", json=_cover(rec))
    assert r.status_code == 400
    assert "could not be read as audio" in r.json()["detail"]


def test_a_recording_longer_than_a_song_may_be_is_refused(library):
    rec = _wav(library["uploads"] / "Audio" / "long.wav", 241)
    r = client.post("/generate/music", json=_cover(rec))
    assert r.status_code == 400
    assert "at most 240 s" in r.json()["detail"]
    assert library["seen"] == []


@pytest.mark.parametrize("strength", [-0.1, 1.1])
def test_the_strength_is_between_0_and_1(library, strength):
    rec = _wav(library["uploads"] / "Audio" / "take.wav", 2)
    assert client.post("/generate/music", json=_cover(rec, cover_strength=strength)).status_code == 422


# ---- the backend ------------------------------------------------------------------

@pytest.fixture
def backend(tmp_path, monkeypatch):
    b = m.ACEStep15Backend(output_root=tmp_path / "out", max_duration_s=240.0)
    state = {"loaded": True, "reply": None}
    monkeypatch.setattr(type(b), "is_loaded", property(lambda self: state["loaded"]))
    monkeypatch.setattr(b, "unload", lambda: state.update(loaded=False))
    monkeypatch.setattr(b, "post_process", lambda path, output_format="wav": path)
    sent = []

    def fake_send(message, timeout_s=None):
        sent.append(message)
        return state["reply"] or {"ok": True, "duration_s": 207.52, "sample_rate": 48000, "seed": 7}

    monkeypatch.setattr(b, "_send", fake_send)
    b.sent, b.state = sent, state
    return b


def test_the_backend_asks_its_runner_for_a_cover_and_ends_it_after(backend, tmp_path):
    res = backend.generate(style_prompt="death metal", lyrics="[verse]\nla", cover_path=str(tmp_path / "take.wav"),
                           cover_strength=0.3, duration_s=207.52, seed=7)

    params = backend.sent[-1]["params"]
    assert params["task"] == "cover"
    assert params["src_path"] == str(tmp_path / "take.wav")
    assert params["cover_strength"] == 0.3
    assert params["lyrics"] == "[verse]\nla"
    assert res.duration_s == 207.52
    assert res.meta["task"] == "cover"
    assert res.meta["cover_of"] == "take.wav"
    assert res.meta["planner"] is None
    assert backend.state["loaded"] is False


def test_a_cover_without_a_strength_uses_the_default(backend, tmp_path):
    backend.generate(style_prompt="rock", cover_path=str(tmp_path / "take.wav"))
    assert backend.sent[-1]["params"]["cover_strength"] == m.COVER_STRENGTH


def test_a_failed_cover_ends_the_runner_too(backend, tmp_path):
    backend.state["reply"] = {"ok": False, "error": "HIP out of memory"}
    with pytest.raises(RuntimeError, match="cover failed"):
        backend.generate(style_prompt="rock", cover_path=str(tmp_path / "take.wav"))
    assert backend.state["loaded"] is False


def test_a_song_keeps_the_runner(backend):
    backend.state["reply"] = {"ok": True, "duration_s": 30.0, "sample_rate": 48000, "seed": 7}
    backend.generate(style_prompt="rock", lyrics="la", duration_s=30.0, direct=True)
    assert backend.sent[-1]["params"].get("task") is None
    assert backend.state["loaded"] is True


# ---- the dispatcher ---------------------------------------------------------------

class _SelfUnloading:
    name = "self-unloading"
    vram_mb_estimate = 0
    last_vram_mb = 0
    requires_exclusive_vram = False

    def __init__(self):
        self.loaded = True

    @property
    def is_loaded(self):
        return self.loaded

    def availability(self):
        return True, None

    def load(self):
        self.loaded = True

    def unload(self):
        self.loaded = False

    def generate(self, **params):
        self.loaded = False
        return GenerationResult(path=Path("/x.wav"), duration_s=1.0, sample_rate=48000, meta={})


def test_the_dispatcher_forgets_the_slot_of_a_backend_that_ended_its_runner(monkeypatch):
    calls = []

    class Orch:
        def __getattr__(self, name):
            return lambda *a, **k: calls.append(name)

    monkeypatch.setattr(dispatcher_module, "_free_vram_mb", lambda: None)
    d = Dispatcher(orchestrator=Orch())
    d.register(Intent.MUSIC, _SelfUnloading())
    d._claimed.add(Intent.MUSIC)
    monkeypatch.setattr(d, "load_when_free", lambda intent, prepare, **kw: d._backends[intent])

    d.generate(Intent.MUSIC)

    assert "evict" in calls
    assert "release" not in calls
    assert Intent.MUSIC not in d._claimed


# ---- the name in the library ------------------------------------------------------

def _filed_name(monkeypatch, params):
    seen = {}
    monkeypatch.setattr(app_module, "register_output", lambda result, **kw: seen.update(kw) or {"id": 1})
    result = GenerationResult(path=Path("/out/0f3a9c.wav"), duration_s=207.5, sample_rate=48000, meta={})
    app_module._finalize(result, Intent.MUSIC, params)
    return seen["filename"]


def test_a_cover_is_filed_under_the_recordings_library_name(monkeypatch):
    params = {"cover_path": "/up/Audio/5d1e.wav", "cover_title": "Messias"}
    assert _filed_name(monkeypatch, params) == "Messias (cover).wav"


def test_a_cover_without_a_library_name_takes_the_files(monkeypatch):
    assert _filed_name(monkeypatch, {"cover_path": "/up/Audio/Garage take.wav"}) == "Garage take (cover).wav"


def test_a_song_keeps_its_file_name(monkeypatch):
    assert _filed_name(monkeypatch, {"style_prompt": "rock"}) is None
