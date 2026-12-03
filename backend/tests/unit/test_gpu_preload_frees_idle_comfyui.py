"""A whole-card preload that is refused frees ComfyUI's idle models and asks once more."""
from __future__ import annotations

from types import SimpleNamespace

from flask import Flask

from backend.api import gpu_orchestrator_api as api
from backend.services.gpu_memory_orchestrator import GpuShortError


class _Orch:
    def __init__(self, refusals: int) -> None:
        self.refusals = refusals
        self.calls = 0

    def request_model(self, slot_id, **_kw):
        self.calls += 1
        if self.calls <= self.refusals:
            raise GpuShortError("GPU short")
        return SimpleNamespace(to_dict=lambda: {"slot_id": slot_id})


def _post(monkeypatch, orch, *, freed: bool, exclusive: bool = True):
    freed_calls = []
    monkeypatch.setattr(api, "_get_orch", lambda: orch)
    monkeypatch.setattr(api, "_force_unload_ollama_models", lambda: None)
    monkeypatch.setattr(api, "_free_idle_comfyui_if_short",
                        lambda mb: freed_calls.append(mb) or freed)
    app = Flask(__name__)
    app.register_blueprint(api.gpu_orchestrator_bp)
    reply = app.test_client().post("/api/gpu/memory/preload", json={
        "slot_id": "audio_foundry:music", "vram_mb": 10000, "exclusive": exclusive})
    return reply, freed_calls


def test_refusal_frees_idle_comfyui_and_is_then_granted(monkeypatch):
    orch = _Orch(refusals=1)
    reply, freed = _post(monkeypatch, orch, freed=True)
    assert reply.status_code == 200
    assert orch.calls == 2 and freed[0] == 10000


def test_refusal_stands_when_comfyui_is_busy_or_holds_nothing(monkeypatch):
    orch = _Orch(refusals=1)
    reply, freed = _post(monkeypatch, orch, freed=False)
    assert reply.status_code == 409 and reply.get_json()["refused"] is True
    assert orch.calls == 1 and freed == [10000]


def test_a_second_refusal_is_final(monkeypatch):
    orch = _Orch(refusals=2)
    reply, _freed = _post(monkeypatch, orch, freed=True)
    assert reply.status_code == 409
    assert orch.calls == 2


def test_a_shared_request_does_not_touch_comfyui(monkeypatch):
    orch = _Orch(refusals=1)
    reply, freed = _post(monkeypatch, orch, freed=True, exclusive=False)
    assert reply.status_code == 409
    assert freed == []
