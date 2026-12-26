"""Booking VRAM for an Ollama model never unloads that model.

The chat engine books ~8 GB before every model call of a turn. The free-memory
measure counts the chat model's own weights as used, so a second call in the
same turn read as a shortfall and the reclaim unloaded the chat model, which
then reloaded for every call.
"""
from __future__ import annotations

import threading
from unittest.mock import MagicMock, patch

MB = 1024 * 1024


def _bare_orch():
    from backend.services.gpu_memory_orchestrator import GPUMemoryOrchestrator

    orch = GPUMemoryOrchestrator.__new__(GPUMemoryOrchestrator)
    orch._lock = threading.RLock()
    orch._registry = {}
    orch._ollama_expiry = {}
    orch._eviction_grace_s = 30
    orch._idle_timeout_s = 600
    return orch


def _ps(*entries):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"models": list(entries)}
    return resp


def _entry(name, size_mb, gpu_mb):
    return {"name": name, "model": name, "size": size_mb * MB, "size_vram": gpu_mb * MB}


def _short_card():
    return {"success": True, "available_mb": 397, "total_mb": 15938}


def test_ollama_on_gpu_is_a_ratio_of_the_reported_sizes():
    from backend.services.gpu_memory_orchestrator import ollama_on_gpu

    assert ollama_on_gpu(_entry("gemma4:12b", 1321, 1321))
    assert not ollama_on_gpu(_entry("gemma4:12b", 9000, 5400))
    assert not ollama_on_gpu(_entry("gemma4:e4b", 2025, 0))
    assert not ollama_on_gpu({"name": "x", "size": 0, "size_vram": 0})


def test_booking_a_model_already_on_the_gpu_evicts_nothing():
    from backend.services.gpu_memory_orchestrator import ModelType, SlotState

    orch = _bare_orch()
    ps = _ps(_entry("gemma4:12b", 1321, 1321))
    with patch("backend.services.gpu_memory_orchestrator.requests.get", return_value=ps), \
         patch.object(orch, "_get_vram_info", side_effect=_short_card), \
         patch.object(orch, "_evict_until_free") as evict, \
         patch.object(orch, "_physical_reclaim_untracked") as reclaim:
        slot = orch.request_model("ollama:gemma4:12b", vram_estimate_mb=8192, priority=90,
                                  model_type=ModelType.OLLAMA_LLM, hard_fit=True)

    evict.assert_not_called()
    reclaim.assert_not_called()
    assert slot.state == SlotState.LOADED
    assert slot.vram_mb == 1321


def test_a_slot_left_loading_by_the_first_call_is_promoted_not_reclaimed():
    """The turn's first call registers the slot LOADING; the background sync is
    30 s away, so the second call must not read the model as missing."""
    from backend.services.gpu_memory_orchestrator import ModelType, SlotState

    orch = _bare_orch()
    with patch.object(orch, "_get_vram_info",
                      return_value={"success": True, "available_mb": 10097, "total_mb": 15938}), \
         patch("backend.services.gpu_memory_orchestrator.requests.get", return_value=_ps()):
        first = orch.request_model("ollama:gemma4:12b", vram_estimate_mb=8192, priority=90,
                                   model_type=ModelType.OLLAMA_LLM)
    assert first.state == SlotState.LOADING

    ps = _ps(_entry("gemma4:12b", 1321, 1321))
    with patch("backend.services.gpu_memory_orchestrator.requests.get", return_value=ps), \
         patch.object(orch, "_get_vram_info", side_effect=_short_card), \
         patch.object(orch, "_physical_reclaim_untracked") as reclaim:
        second = orch.request_model("ollama:gemma4:12b", vram_estimate_mb=8192, priority=90,
                                    model_type=ModelType.OLLAMA_LLM)

    reclaim.assert_not_called()
    assert second is first
    assert second.state == SlotState.LOADED
    assert second.use_count == 2


def test_reclaim_for_a_partly_offloaded_model_keeps_that_model():
    from backend.services.gpu_memory_orchestrator import ModelType

    orch = _bare_orch()
    ps = _ps(_entry("gemma4:12b", 9000, 5400))
    with patch("backend.services.gpu_memory_orchestrator.requests.get", return_value=ps), \
         patch.object(orch, "_get_vram_info", side_effect=_short_card), \
         patch.object(orch, "_evict_until_free", return_value=0), \
         patch.object(orch, "_physical_reclaim_untracked", return_value=0) as reclaim:
        orch.request_model("ollama:gemma4:12b", vram_estimate_mb=8192, priority=90,
                           model_type=ModelType.OLLAMA_LLM, hard_fit=False)

    assert reclaim.call_count == 1
    assert reclaim.call_args.kwargs == {"keep": ["gemma4:12b"], "keep_slots": ["ollama:gemma4:12b"]}


def test_a_non_ollama_booking_does_not_ask_ollama():
    orch = _bare_orch()
    with patch("backend.services.gpu_memory_orchestrator.requests.get") as get, \
         patch.object(orch, "_get_vram_info",
                      return_value={"success": True, "available_mb": 15000, "total_mb": 16000}):
        orch.request_model("sd:pipeline", vram_estimate_mb=4000, priority=85)
    get.assert_not_called()


def test_physical_reclaim_passes_keep_to_the_ollama_eviction():
    orch = _bare_orch()
    with patch.object(orch, "_reclaim_in_process_locked", return_value=0), \
         patch("backend.services.gpu_resource_policy.evict_ollama_models") as evict:
        orch._physical_reclaim_untracked(5000, keep=["gemma4:12b"])
    evict.assert_called_once_with(keep=["gemma4:12b"])


def test_unload_ollama_models_skips_the_kept_model():
    from backend.services import gpu_resource_coordinator as grc

    coord = grc.GPUResourceCoordinator.__new__(grc.GPUResourceCoordinator)
    posted = []

    def post(url, json=None, **kwargs):
        posted.append(json["model"])
        return MagicMock(status_code=200)

    ps = _ps(_entry("gemma4:12b", 1321, 1321), _entry("embeddinggemma-2:latest", 507, 507))
    with patch.object(grc.requests, "get", return_value=ps), \
         patch.object(grc.requests, "post", side_effect=post), \
         patch.object(grc.time, "sleep"), \
         patch.object(coord, "get_available_vram", return_value={"success": False}):
        result = coord.unload_ollama_models("http://ollama.test", keep=["gemma4:12b"])

    assert posted == ["embeddinggemma-2:latest"]
    assert result["models_unloaded"] == ["embeddinggemma-2:latest"]
