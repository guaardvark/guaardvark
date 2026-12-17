"""The reranker loads where this process can run it: a hidden GPU means CPU.

NVML reports the card even where CUDA_VISIBLE_DEVICES hides it, as in every
Celery worker, so NVML alone must not choose "cuda".
"""

import logging
import sys
from types import ModuleType, SimpleNamespace

import pytest

from backend.utils import reranker


@pytest.fixture(autouse=True)
def _clean_reranker_state():
    saved = (reranker._model, reranker._model_device, reranker._model_vram_mb,
             reranker._inflight, reranker._load_failed_reason)
    yield
    (reranker._model, reranker._model_device, reranker._model_vram_mb,
     reranker._inflight, reranker._load_failed_reason) = saved


@pytest.fixture
def card_with_room(monkeypatch):
    """NVML sees a card with plenty free; records whether it was asked."""
    probe = ModuleType("backend.services.gpu_resource_coordinator")
    calls = []

    def has_gpu():
        calls.append("has_gpu")
        return True

    def get_available_vram():
        calls.append("get_available_vram")
        return {"success": True, "available_mb": 24000}

    probe.has_gpu = has_gpu
    probe.get_available_vram = get_available_vram
    monkeypatch.setitem(sys.modules, probe.__name__, probe)
    monkeypatch.delenv("GUAARDVARK_MCP_PROCESS", raising=False)
    monkeypatch.setenv("GUAARDVARK_RERANK_MIN_VRAM_MB", "3000")
    # No render on this machine decides these tests, and no idle timer outlives them.
    monkeypatch.setattr(reranker, "_gpu_job_reason", lambda: None)
    monkeypatch.setattr(reranker, "_idle", _NoIdle())
    return calls


class _NoIdle:
    def arm(self):
        pass

    def touch(self):
        pass


def _fake_torch(available: bool) -> ModuleType:
    torch = ModuleType("torch")
    torch.cuda = SimpleNamespace(is_available=lambda: available)
    torch.float16 = "float16"
    return torch


def test_an_empty_cuda_visible_devices_means_no_gpu_here(monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    # Decided from the variable alone: torch may have seen the card before it was blanked.
    monkeypatch.setitem(sys.modules, "torch", _fake_torch(True))
    assert reranker._cuda_unusable_reason() == "CUDA_VISIBLE_DEVICES is empty"


@pytest.mark.parametrize("available, expected", [
    (True, None),
    (False, "torch sees no CUDA device"),
])
def test_otherwise_torch_decides(monkeypatch, available, expected):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    monkeypatch.setitem(sys.modules, "torch", _fake_torch(available))
    assert reranker._cuda_unusable_reason() == expected


def test_a_broken_cuda_check_counts_as_no_gpu(monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    torch = _fake_torch(True)

    def _raise():
        raise RuntimeError("driver mismatch")

    torch.cuda = SimpleNamespace(is_available=_raise)
    monkeypatch.setitem(sys.modules, "torch", torch)
    assert reranker._cuda_unusable_reason() == "CUDA check failed (RuntimeError)"


def test_a_hidden_gpu_picks_the_cpu_and_says_why(monkeypatch, card_with_room, caplog):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    with caplog.at_level(logging.INFO, logger=reranker.logger.name):
        assert reranker._pick_device() == "cpu"
    assert card_with_room == [], "NVML sees the card regardless; it must not decide here"
    assert any("no usable GPU in this process" in r.getMessage()
               and "CUDA_VISIBLE_DEVICES is empty" in r.getMessage()
               for r in caplog.records)


def test_a_visible_gpu_with_room_still_takes_the_card(monkeypatch, card_with_room):
    monkeypatch.setattr(reranker, "_cuda_unusable_reason", lambda: None)
    assert reranker._pick_device() == "cuda"
    assert card_with_room == ["has_gpu", "get_available_vram"]


def test_a_worker_loads_the_model_on_cpu_in_full_precision_and_reranks(monkeypatch, card_with_room):
    """The worker path when the backend cannot score for it, end to end with the
    CrossEncoder stubbed: a CPU load, no fp16, no VRAM reported, and a rerank
    that applies and names its device."""
    monkeypatch.setenv("CELERY_WORKER_MODE", "true")
    monkeypatch.setattr(reranker, "_scores_from_backend",
                        lambda query, texts: (None, {"reason": "the backend did not answer"}))
    loads = []

    class _FakeCrossEncoder:
        def __init__(self, name, **kwargs):
            loads.append((name, kwargs))

        def predict(self, pairs, show_progress_bar=False):
            return [float(len(p[1])) for p in pairs]

    st = ModuleType("sentence_transformers")
    st.CrossEncoder = _FakeCrossEncoder
    monkeypatch.setitem(sys.modules, "sentence_transformers", st)
    monkeypatch.setattr(reranker, "is_installed", lambda: True)
    monkeypatch.setattr(reranker, "is_enabled", lambda: True)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    reranker._model = None
    reranker._model_device = None
    reranker._model_vram_mb = 0
    reranker._load_failed_reason = None

    out, info = reranker.rerank("q", [{"text": "short"}, {"text": "a much longer passage"}])

    assert len(loads) == 1
    _name, kwargs = loads[0]
    assert kwargs["device"] == "cpu"
    assert kwargs["local_files_only"] is True
    assert "model_kwargs" not in kwargs, "CPU stays fp32"
    assert reranker._model_device == "cpu" and reranker._model_vram_mb == 0
    assert info["applied"] is True and info["device"] == "cpu"
    assert info["backend_unavailable"] == "the backend did not answer"
    assert out[0]["text"] == "a much longer passage"
    assert reranker._load_failed_reason is None


def test_a_gpu_job_keeps_the_model_off_the_card_even_with_room(monkeypatch, card_with_room):
    """Mid-render a ComfyUI job left ~3.3 GB free, above the 3000 MB floor."""
    monkeypatch.setattr(reranker, "_cuda_unusable_reason", lambda: None)
    monkeypatch.setattr(reranker, "_gpu_job_reason", lambda: "ComfyUI is rendering")
    assert reranker._pick_device() == "cpu"
    assert "ComfyUI is rendering" in reranker._why_not_cuda()


def test_during_a_gpu_job_a_query_skips_the_cross_encoder_and_loads_nothing(monkeypatch, card_with_room):
    monkeypatch.setattr(reranker, "_cuda_unusable_reason", lambda: None)
    monkeypatch.setattr(reranker, "_gpu_job_reason", lambda: "a render or training job holds the GPU lease")
    monkeypatch.setattr(reranker, "is_installed", lambda: True)
    monkeypatch.setattr(reranker, "is_enabled", lambda: True)
    monkeypatch.setattr(reranker, "_load_locked", lambda device: pytest.fail(f"loaded on {device}"))
    monkeypatch.delenv("CELERY_WORKER_MODE", raising=False)
    reranker._model = None
    reranker._load_failed_reason = None

    results = [{"text": "a"}, {"text": "bb"}]
    out, info = reranker.rerank("q", results)

    assert out == results, "the fused order is kept"
    assert info["applied"] is False
    assert "GPU lease" in info["reason"]


def test_a_model_already_loaded_keeps_serving_during_a_gpu_job(monkeypatch, card_with_room):
    class _Loaded:
        def predict(self, pairs, show_progress_bar=False):
            return [float(len(p[1])) for p in pairs]

    monkeypatch.setattr(reranker, "_gpu_job_reason", lambda: "ComfyUI is rendering")
    monkeypatch.setattr(reranker, "is_enabled", lambda: True)
    monkeypatch.delenv("CELERY_WORKER_MODE", raising=False)
    reranker._model = _Loaded()
    reranker._model_device = "cuda"
    reranker._load_failed_reason = None

    out, info = reranker.rerank("q", [{"text": "a"}, {"text": "bb"}])
    assert info["applied"] is True and out[0]["text"] == "bb"


def _card_with(monkeypatch, free_mb):
    probe = ModuleType("backend.services.gpu_resource_coordinator")
    probe.has_gpu = lambda: True
    probe.get_available_vram = lambda: {"success": True, "available_mb": free_mb}
    monkeypatch.setitem(sys.modules, probe.__name__, probe)


def test_a_full_card_skips_the_cross_encoder_instead_of_the_cpu(monkeypatch, card_with_room):
    """On the CPU it took 10-25 s of every chat turn (2026-12-17)."""
    _card_with(monkeypatch, 2100)
    monkeypatch.setattr(reranker, "_cuda_unusable_reason", lambda: None)
    monkeypatch.setattr(reranker, "is_installed", lambda: True)
    monkeypatch.setattr(reranker, "is_enabled", lambda: True)
    monkeypatch.setattr(reranker, "_load_locked", lambda device: pytest.fail(f"loaded on {device}"))
    monkeypatch.delenv("CELERY_WORKER_MODE", raising=False)
    reranker._model = None
    reranker._load_failed_reason = None

    results = [{"text": "a"}, {"text": "bb"}]
    out, info = reranker.rerank("q", results)

    assert out == results
    assert info["applied"] is False and "2100 MB free < 3000 MB floor" in info["reason"]


def test_the_chat_window_keeps_room_only_for_a_model_searches_will_load(monkeypatch):
    monkeypatch.delenv("GUAARDVARK_RERANK_MIN_VRAM_MB", raising=False)
    monkeypatch.setattr(reranker, "is_enabled", lambda: True)
    monkeypatch.setattr(reranker, "is_installed", lambda: False)
    reranker._model_device = None
    assert reranker.vram_to_keep_free_mb() == 0
    monkeypatch.setattr(reranker, "is_installed", lambda: True)
    assert reranker.vram_to_keep_free_mb() == reranker.MIN_FREE_VRAM_MB + reranker.DESKTOP_GROWTH_MB
    reranker._model_device = "cuda"
    assert reranker.vram_to_keep_free_mb() == 0
