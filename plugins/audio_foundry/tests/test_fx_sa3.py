"""The FX facade routes a request's ``model`` to Stable Audio Open or Stable Audio 3 Medium.

A request that names no model behaves as SAO alone did. Stable Audio 3 asks the
orchestrator for the whole card before its load, refuses when its environment or
weights are missing (it never downloads), and its result names the model, license,
seed and steps. Each model's length limit is checked before a job is queued. Stub
engines, a stub orchestrator and a stubbed daemon; no subprocess, GPU or network.
"""
from __future__ import annotations

import sys
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backends import audio_fx_sa3  # noqa: E402
from backends.audio_fx import MODEL_SA3, FxBackend, UnknownFxModel, max_duration_s  # noqa: E402
from backends.base import AudioBackend, GenerationResult  # noqa: E402
from backends.hub_weights import WeightsNotInstalled  # noqa: E402
from service.dispatcher import Dispatcher, Intent  # noqa: E402


class _Engine(AudioBackend):
    def __init__(self, name: str, vram: int, exclusive: bool) -> None:
        self.name = name
        self.vram_mb_estimate = vram
        self.requires_exclusive_vram = exclusive
        self.loaded = False
        self.calls: list = []

    @property
    def is_loaded(self) -> bool:
        return self.loaded

    def load(self) -> None:
        self.loaded = True
        self.calls.append("load")

    def unload(self) -> None:
        if self.loaded:
            self.calls.append("unload")
        self.loaded = False

    def generate(self, **params):
        self.calls.append(("generate", dict(params)))
        return GenerationResult(path=Path("/dev/null"), duration_s=1.0, sample_rate=44100,
                                meta={"backend": self.name})


@pytest.fixture
def rig(monkeypatch):
    import service.dispatcher as dispatcher

    monkeypatch.setattr(dispatcher, "_free_vram_mb", lambda: None)
    sao = _Engine("stable_audio_open_1.0", 6000, False)
    sa3 = _Engine("stable_audio_3_medium", 9200, True)
    orch = MagicMock()
    orch.enabled = True
    orch.gpu_holder.return_value = None
    orch.reserve_vram.return_value = ("granted", "")
    d = Dispatcher(orchestrator=orch)
    d.register(Intent.FX, FxBackend(sao, sa3))
    return d, sao, sa3, orch


def test_no_model_is_stable_audio_open(rig):
    d, sao, sa3, orch = rig
    d.generate(Intent.FX, prompt="rain")
    assert sao.calls[0] == "load" and sao.calls[1][0] == "generate"
    assert sa3.calls == []
    orch.reserve_vram.assert_called_once_with("audio_foundry:fx", 6000, 70, exclusive=False)


def test_sa3_takes_the_whole_card_before_it_loads(rig):
    d, sao, sa3, orch = rig
    d.generate(Intent.FX, prompt="rain")
    orch.reset_mock()
    d.generate(Intent.FX, prompt="ambient pads", model=MODEL_SA3)
    assert "unload" in sao.calls
    assert sa3.calls[0] == "load"
    assert "model" not in sa3.calls[1][1]
    orch.reserve_vram.assert_called_once_with("audio_foundry:fx", 9200, 70, exclusive=True)
    # The slot SAO held was given back when SA3 replaced it.
    orch.evict.assert_any_call("audio_foundry:fx")


def test_the_wait_for_the_gpu_is_for_the_engine_the_request_names(rig, monkeypatch):
    d, _sao, _sa3, _orch = rig
    seen = []
    monkeypatch.setattr(d, "wait_for_gpu", lambda intent, **kw: seen.append(
        d._backends[intent].requires_exclusive_vram))
    d.generate(Intent.FX, prompt="x", model=MODEL_SA3)
    assert seen == [True]


def test_an_unknown_fx_model_is_refused(rig):
    d, sao, sa3, _orch = rig
    with pytest.raises(UnknownFxModel):
        d.generate(Intent.FX, prompt="x", model="stable-audio-9")
    assert sao.calls == [] and sa3.calls == []


def test_each_model_declares_its_own_limit():
    assert max_duration_s("stable-audio-open", 47) == 47
    limits = audio_fx_sa3.load_catalog()["limits"]
    assert max_duration_s(MODEL_SA3, 47) == limits["max_duration_s"]


# ---- Stable Audio 3 itself ----------------------------------------------------------

@pytest.fixture
def sa3_root(tmp_path, monkeypatch):
    monkeypatch.setattr(audio_fx_sa3, "_PLUGIN_ROOT", tmp_path / "plugin")
    monkeypatch.setattr(audio_fx_sa3, "_REPO_ROOT", tmp_path)
    # A fake nvidia-smi that reports no card, unless a test writes one in.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _cards(tmp_path)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    return tmp_path


def _cards(root, *caps: str) -> None:
    smi = root / "bin" / "nvidia-smi"
    smi.write_text("#!/bin/sh\n" + "".join(f"echo {c}\n" for c in caps))
    smi.chmod(0o755)


def _build_env(root, marker: str) -> None:
    cat = audio_fx_sa3.load_catalog()
    venv = root / "plugin" / cat["environment"]
    (venv / "bin").mkdir(parents=True, exist_ok=True)
    (venv / "bin" / "python").write_text("")
    (venv / cat["environment_marker"]).write_text(marker)


def _backend(tmp_path) -> audio_fx_sa3.StableAudio3Backend:
    b = audio_fx_sa3.StableAudio3Backend(output_root=tmp_path / "out")
    b._availability = (True, None)
    return b


def test_sa3_refuses_without_its_environment_and_never_starts_a_daemon(sa3_root, monkeypatch):
    b = _backend(sa3_root)
    monkeypatch.setattr(b, "_start_daemon", lambda *a, **k: pytest.fail("no daemon before an Install"))
    with pytest.raises(WeightsNotInstalled, match="Manage models"):
        b.load()


def test_sa3_refuses_missing_weights_once_the_environment_is_built(sa3_root, monkeypatch):
    cat = audio_fx_sa3.load_catalog()
    venv = sa3_root / "plugin" / cat["environment"]
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").write_text("")
    (venv / cat["environment_marker"]).write_text(cat["source"]["commit"])
    b = _backend(sa3_root)
    monkeypatch.setattr(b, "_start_daemon", lambda *a, **k: pytest.fail("no daemon without weights"))
    with pytest.raises(WeightsNotInstalled, match="missing model_config.json"):
        b.load()


def test_sa3_built_for_an_rtx_40_refuses_an_rtx_50_card_before_loading(sa3_root, monkeypatch):
    cat = audio_fx_sa3.load_catalog()
    # A marker from before the torch build was recorded: the lock's CUDA 12.6 build.
    _build_env(sa3_root, cat["source"]["commit"] + "\n")
    _cards(sa3_root, "12.0")
    b = _backend(sa3_root)
    monkeypatch.setattr(b, "_start_daemon", lambda *a, **k: pytest.fail("no daemon on a card the build cannot run on"))
    with pytest.raises(WeightsNotInstalled, match="installed for a different graphics card"):
        b.load()


def test_sa3_built_for_the_card_here_goes_on_to_the_weights(sa3_root, monkeypatch):
    cat = audio_fx_sa3.load_catalog()
    tb = audio_fx_sa3._torch_build()
    _build_env(sa3_root, tb.marker(cat, "cu128"))
    _cards(sa3_root, "12.0")
    assert audio_fx_sa3.environment_ready(cat) and audio_fx_sa3.environment_card_note(cat) is None
    b = _backend(sa3_root)
    monkeypatch.setattr(b, "_start_daemon", lambda *a, **k: pytest.fail("no daemon without weights"))
    with pytest.raises(WeightsNotInstalled, match="missing model_config.json"):
        b.load()


def test_sa3_refuses_where_there_is_no_cuda(sa3_root):
    b = _backend(sa3_root)
    b._availability = (False, "Stable Audio 3 Medium requires an NVIDIA GPU with CUDA — none was detected.")
    with pytest.raises(RuntimeError, match="NVIDIA GPU"):
        b.load()


def test_sa3_result_names_model_licence_seed_and_steps(sa3_root, monkeypatch):
    b = _backend(sa3_root)
    b._proc = SimpleNamespace(poll=lambda: None)
    sent = []

    def fake_send(cmd, timeout_s=30):
        sent.append(cmd)
        out = Path(cmd["params"]["out_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(b"\x00\x01" * 2 * 441)
        return {"ok": True, "duration_s": 300.0, "sample_rate": 44100, "seed": cmd["params"]["seed"],
                "takes": [{"seconds": 240.0, "seed": 5}, {"from_s": 240.0, "seconds": 300.0, "seed": 6}]}

    monkeypatch.setattr(b, "_send", fake_send)
    result = b.generate(prompt="slow ambient piano", duration_s=300, seed=5)
    params = sent[0]["params"]
    cat = audio_fx_sa3.load_catalog()
    assert params["steps"] == 8 and params["cfg_scale"] == 1.0 and params["seed"] == 5
    assert params["single_take_max_s"] == cat["limits"]["single_take_max_s"]
    meta = result.meta
    assert meta["model"] == "stabilityai/stable-audio-3-medium"
    assert meta["license"] == "Stability AI Community License"
    assert meta["seed"] == 5 and meta["steps"] == 8 and meta["model_revision"] == cat["hf_revision"]
    assert len(meta["takes"]) == 2 and result.duration_s == 300.0


def test_sa3_clamps_to_its_declared_limit(sa3_root, monkeypatch):
    b = _backend(sa3_root)
    b._proc = SimpleNamespace(poll=lambda: None)
    sent = []
    monkeypatch.setattr(b, "_send", lambda cmd, timeout_s=30: sent.append(cmd) or {"ok": False, "error": "stop"})
    with pytest.raises(RuntimeError, match="stop"):
        b.generate(prompt="x", duration_s=999)
    assert sent[0]["params"]["duration_s"] == audio_fx_sa3.load_catalog()["limits"]["max_duration_s"]


# ---- the route ------------------------------------------------------------------------

@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from service.app import app

    return TestClient(app, base_url="http://127.0.0.1:8206")


def test_sao_keeps_its_47_second_limit(client):
    r = client.post("/generate/fx", json={"prompt": "x", "duration_s": 60.0})
    assert r.status_code == 422 and "47" in r.text
    r = client.post("/generate/fx", json={"prompt": "x", "duration_s": 60.0, "model": "stable-audio-open"})
    assert r.status_code == 422


def test_sa3_accepts_up_to_its_limit(client):
    # No backend is registered in tests, so a request past validation answers 501.
    r = client.post("/generate/fx", json={"prompt": "x", "duration_s": 300.0, "model": MODEL_SA3})
    assert r.status_code == 501
    r = client.post("/generate/fx", json={"prompt": "x", "duration_s": 400.0, "model": MODEL_SA3})
    assert r.status_code == 422


def test_an_unknown_model_is_refused_by_the_route(client):
    r = client.post("/generate/fx", json={"prompt": "x", "model": "stable-audio-9"})
    assert r.status_code == 422
