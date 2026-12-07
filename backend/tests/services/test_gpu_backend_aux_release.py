"""A worker's GPU booking can reclaim the auxiliary models the backend holds.

The retrieval cross-encoder loads itself in whichever process runs the search,
and for chat that is the backend. A Celery worker's reclaim used to unload only
its own (empty) copy, log it as released, and refuse the booking while the
backend's ~1.3 GB copy stayed on the card: a music-video keyframe booked at
11000 MB was refused at 12480 MB free against a need of 12637.
"""
from __future__ import annotations

import logging
import sys
import threading
import types
from unittest.mock import patch

import pytest

import backend.services.gpu_resource_policy as grp
from backend.services.gpu_memory_orchestrator import GPUMemoryOrchestrator, GpuShortError


def _bare_orch() -> GPUMemoryOrchestrator:
    """A registry-only orchestrator (the class is a singleton: reset what we use)."""
    orch = GPUMemoryOrchestrator.__new__(GPUMemoryOrchestrator)
    orch._lock = threading.RLock()
    orch._registry = {}
    orch._eviction_grace_s = 0
    orch._idle_timeout_s = 300
    return orch


class _Reply:
    def __init__(self, data):
        self.data = data


# --------------------------------------------------------------------------
# release_backend_auxiliary_models: who asks, and what a failure costs
# --------------------------------------------------------------------------
def test_only_a_worker_asks_the_backend(monkeypatch):
    """The backend reclaims its own memory in-process; asking itself over HTTP
    from a request thread is pointless at best."""
    monkeypatch.delenv("CELERY_WORKER_MODE", raising=False)
    with patch("backend.utils.backend_http.request_json") as rj:
        assert grp.release_backend_auxiliary_models() == 0
    rj.assert_not_called()


def test_a_worker_asks_its_own_backend_and_reports_what_it_freed(monkeypatch):
    monkeypatch.setenv("CELERY_WORKER_MODE", "true")
    with patch("backend.utils.backend_http.request_json",
               return_value=_Reply({"success": True, "freed_mb": 1478})) as rj:
        assert grp.release_backend_auxiliary_models() == 1478
    args, kwargs = rj.call_args
    assert args[:2] == ("POST", grp.BACKEND_AUX_RELEASE_PATH)
    assert kwargs.get("own_backend") is True, "the GPU is this machine's; never a remote backend"


def test_an_unreachable_backend_costs_nothing(monkeypatch):
    from backend.utils.backend_http import BackendError

    monkeypatch.setenv("CELERY_WORKER_MODE", "true")
    with patch("backend.utils.backend_http.request_json",
               side_effect=BackendError("unreachable", "down")):
        assert grp.release_backend_auxiliary_models() == 0   # never raises


def test_reclaim_gpu_in_process_also_reaches_the_backend(monkeypatch):
    seen = []
    monkeypatch.setattr(grp, "evict_audio_foundry_backends", lambda: [])
    monkeypatch.setattr(grp, "evict_upscaler_model", lambda keep=None: None)
    monkeypatch.setattr(grp, "reclaim_in_process_vram", lambda n=0: seen.append("here") or 0)
    monkeypatch.setattr(grp, "release_backend_auxiliary_models", lambda: seen.append("backend") or 0)
    grp.reclaim_gpu(in_process=True, needed_mb=11000)
    assert seen == ["here", "backend"]


def test_reclaim_gpu_without_in_process_leaves_the_backend_alone(monkeypatch):
    seen = []
    monkeypatch.setattr(grp, "evict_ollama_models", lambda: True)
    monkeypatch.setattr(grp, "release_backend_auxiliary_models", lambda: seen.append("backend") or 0)
    grp.reclaim_gpu(evict_ollama=True)
    assert seen == []


# --------------------------------------------------------------------------
# release_auxiliary_models_here: what the backend does when asked
# --------------------------------------------------------------------------
class _FakeCuda:
    def __init__(self, reserved_mb):
        self.reserved_mb = reserved_mb

    def is_initialized(self):
        return True

    def memory_reserved(self):
        return self.reserved_mb * 1024 * 1024


def test_backend_release_reports_what_its_cuda_memory_actually_dropped(monkeypatch):
    """1720 MiB -> 242 MiB is the backend before and after a restart; the answer is
    the measured drop, not what the unloads claim."""
    cuda = _FakeCuda(1478)
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=cuda))

    def reclaim(needed_mb=0):
        cuda.reserved_mb = 0
        return 1334

    monkeypatch.setattr(grp, "reclaim_in_process_vram", reclaim)
    monkeypatch.setattr(grp, "empty_own_cuda_cache", lambda: True)

    assert grp.release_auxiliary_models_here() == 1478


def test_backend_release_without_cuda_reports_what_the_unloads_said(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", None)
    monkeypatch.setattr(grp, "reclaim_in_process_vram", lambda needed_mb=0: 1334)
    monkeypatch.setattr(grp, "empty_own_cuda_cache", lambda: False)

    assert grp.release_auxiliary_models_here() == 1334


def test_backend_release_route_answers_with_the_mb(monkeypatch):
    from flask import Flask

    import backend.api.gpu_orchestrator_api as api

    monkeypatch.setattr(grp, "release_auxiliary_models_here", lambda: 1478)
    app = Flask("t")
    app.register_blueprint(api.gpu_orchestrator_bp)
    reply = app.test_client().post("/api/gpu/memory/release-auxiliary", json={})
    assert reply.status_code == 200
    assert reply.get_json() == {"success": True, "freed_mb": 1478}


# --------------------------------------------------------------------------
# The orchestrator's last-resort reclaim reaches the backend
# --------------------------------------------------------------------------
def test_keyframe_booking_is_admitted_once_the_backend_releases_its_reranker(monkeypatch):
    """The regression, with the figures from the refused keyframe: 12480 MB free
    on a 16376 MB card, estimate 11000, margin max(1024, 10%) = 1637."""
    orch = _bare_orch()
    card = {"free": 12480}
    calls = []

    def backend_release():
        calls.append("backend")
        card["free"] += 1478   # the backend process went from 1720 MiB to 242
        return 1478

    monkeypatch.setattr(grp, "release_backend_auxiliary_models", backend_release)
    monkeypatch.setattr(grp, "empty_own_cuda_cache", lambda: calls.append("own cache") or False)
    monkeypatch.setattr(grp, "evict_ollama_models", lambda keep=None: calls.append("ollama") or True)

    with patch.object(orch, "_get_vram_info",
                      side_effect=lambda: {"success": True, "available_mb": card["free"], "total_mb": 16376}), \
         patch.object(orch, "_reclaim_in_process_locked", return_value=0):
        slot = orch.request_model("sd:pipeline", vram_estimate_mb=11000, priority=85, hard_fit=True)

    assert slot.slot_id == "sd:pipeline"
    assert "backend" in calls and "own cache" in calls


def test_booking_is_still_refused_when_nothing_anywhere_can_leave(monkeypatch):
    """The fix reaches more memory; it does not lower the bar."""
    orch = _bare_orch()
    monkeypatch.setattr(grp, "release_backend_auxiliary_models", lambda: 0)
    monkeypatch.setattr(grp, "empty_own_cuda_cache", lambda: False)
    monkeypatch.setattr(grp, "evict_ollama_models", lambda keep=None: True)

    with patch.object(orch, "_get_vram_info",
                      return_value={"success": True, "available_mb": 12480, "total_mb": 16376}), \
         patch.object(orch, "_reclaim_in_process_locked", return_value=0):
        with pytest.raises(GpuShortError):
            orch.request_model("sd:pipeline", vram_estimate_mb=11000, priority=85, hard_fit=True)


def test_a_booking_that_fits_never_asks_the_backend(monkeypatch):
    orch = _bare_orch()
    seen = []
    monkeypatch.setattr(grp, "release_backend_auxiliary_models", lambda: seen.append("backend") or 0)

    with patch.object(orch, "_get_vram_info",
                      return_value={"success": True, "available_mb": 14341, "total_mb": 16376}):
        orch.request_model("sd:pipeline", vram_estimate_mb=11000, priority=85, hard_fit=True)

    assert seen == []


def test_worker_reclaim_does_not_report_a_reranker_it_never_had(caplog):
    """"Reclaim: reranker released (~unmeasuredMB)" was logged for a worker whose
    reranker had never loaded, which hid where the memory really was."""
    orch = _bare_orch()
    with patch("backend.utils.reranker.unload",
               return_value={"unloaded": True, "freed_mb": 0, "reason": "not loaded"}), \
         patch("backend.utils.docling_loader.unload", return_value=False), \
         patch("backend.utils.faster_whisper_utils.unload", return_value=False), \
         caplog.at_level(logging.INFO):
        assert orch.reclaim_auxiliary_models() == 0
    assert "reranker released" not in caplog.text
