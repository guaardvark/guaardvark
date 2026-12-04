"""One admission margin, and one booking per job.

Music video 18 (2026-12-03): the cut's gpu_session admitted 11000 MB with a
1024 MB margin ("already fits; skipping eviction"), then the keyframe inside it
booked sd:pipeline for another 11000 MB with a 1637 MB margin and was refused,
and the last-resort reclaim unloaded the cut's own video_render booking.
"""
from __future__ import annotations

import threading
from unittest.mock import patch

import pytest

import backend.services.gpu_resource_policy as grp
from backend.services.gpu_memory_orchestrator import (
    GPUMemoryOrchestrator,
    ModelSlot,
    ModelType,
    SlotState,
    admission_margin_mb,
)


def _bare_orch() -> GPUMemoryOrchestrator:
    orch = GPUMemoryOrchestrator.__new__(GPUMemoryOrchestrator)
    orch._lock = threading.RLock()
    orch._registry = {}
    orch._eviction_grace_s = 0
    orch._idle_timeout_s = 300
    return orch


@pytest.fixture
def no_booking(monkeypatch):
    monkeypatch.setattr(grp._session_tls, "booking", None, raising=False)


# --------------------------------------------------------------------------
# One margin
# --------------------------------------------------------------------------
@pytest.mark.parametrize("card_mb, margin", [
    (8192, 1024), (12288, 1228), (16376, 1637), (24576, 2457), (0, 1024),
])
def test_the_margin_is_a_gigabyte_or_a_tenth_of_the_card(monkeypatch, card_mb, margin):
    monkeypatch.delenv("GUAARDVARK_GPU_SAFETY_MARGIN_PCT", raising=False)
    assert admission_margin_mb(card_mb) == margin


def test_the_session_check_and_the_booking_use_the_same_margin(monkeypatch):
    """At 12480 MB free the session said "fits" and the booking inside refused.
    Now both refuse, so the session reclaims before anything inside it books."""
    import backend.services.gpu_resource_coordinator as coord

    class _Card:
        def get_available_vram(self):
            return {"success": True, "available_mb": 12480, "total_mb": 16376}

    monkeypatch.setattr(coord, "get_gpu_coordinator", lambda: _Card())
    fit = grp.fit_verdict(11000)
    assert fit.ok is False and fit.need_mb == 11000 + 1637

    orch = _bare_orch()
    with patch.object(orch, "_get_vram_info",
                      return_value={"success": True, "available_mb": 12480, "total_mb": 16376}), \
         patch.object(orch, "_physical_reclaim_untracked", return_value=0):
        with pytest.raises(Exception):
            orch.request_model("sd:pipeline", vram_estimate_mb=11000, priority=85, hard_fit=True)


# --------------------------------------------------------------------------
# A booking inside the job's own session
# --------------------------------------------------------------------------
def test_a_keyframe_inside_the_cuts_session_is_covered_not_booked_again(monkeypatch):
    orch = _bare_orch()
    orch._registry["video_render:mv_18_3"] = ModelSlot(
        slot_id="video_render:mv_18_3", model_type=ModelType.VIDEO_PIPELINE, vram_mb=11000,
        state=SlotState.LOADING,
    )
    monkeypatch.setattr(grp._session_tls, "booking", ("video_render:mv_18_3", 11000), raising=False)

    with patch.object(orch, "_get_vram_info",
                      return_value={"success": True, "available_mb": 12480, "total_mb": 16376}), \
         patch.object(orch, "_physical_reclaim_untracked", return_value=0):
        slot = orch.request_model("sd:pipeline", vram_estimate_mb=6400, priority=85, hard_fit=True)

    assert slot.covered_by == "video_render:mv_18_3"
    assert slot.vram_mb == 0, "the cut's booking already counts this memory"
    tracked = sum(s.vram_mb for s in orch._registry.values())
    assert tracked == 11000


def test_a_covered_booking_is_admitted_even_when_short(monkeypatch):
    """The session already ran the same check for at least this much; a
    shortfall here reclaims but never refuses work the session admitted."""
    orch = _bare_orch()
    monkeypatch.setattr(grp._session_tls, "booking", ("video_render:mv_18_3", 11000), raising=False)
    reclaims = []

    with patch.object(orch, "_get_vram_info",
                      return_value={"success": True, "available_mb": 9000, "total_mb": 16376}), \
         patch.object(orch, "_physical_reclaim_untracked",
                      side_effect=lambda n, **kw: reclaims.append(kw) or 0):
        slot = orch.request_model("sd:pipeline", vram_estimate_mb=11000, priority=85, hard_fit=True)

    assert slot.covered_by == "video_render:mv_18_3"
    assert reclaims and "video_render:mv_18_3" in reclaims[0]["keep_slots"]


def test_a_bigger_booking_than_the_session_made_is_not_covered(monkeypatch):
    orch = _bare_orch()
    monkeypatch.setattr(grp._session_tls, "booking", ("video_render:small", 4000), raising=False)
    with patch.object(orch, "_get_vram_info",
                      return_value={"success": True, "available_mb": 9000, "total_mb": 16376}), \
         patch.object(orch, "_physical_reclaim_untracked", return_value=0):
        with pytest.raises(Exception):
            orch.request_model("sd:pipeline", vram_estimate_mb=11000, priority=85, hard_fit=True)


def test_outside_a_session_nothing_is_covered(no_booking):
    orch = _bare_orch()
    with patch.object(orch, "_get_vram_info",
                      return_value={"success": True, "available_mb": 15000, "total_mb": 16376}):
        slot = orch.request_model("sd:pipeline", vram_estimate_mb=6400, priority=85, hard_fit=True)
    assert slot.covered_by is None and slot.vram_mb == 6400


def test_the_session_records_its_booking_for_its_thread_only(monkeypatch):
    from backend.services.job_types import JobKind
    import backend.services.job_operation_gate as jog

    monkeypatch.setattr(jog, "get_gate", lambda: jog.JobOperationGate())
    monkeypatch.setattr(grp, "_orchestrator_request", lambda *a, **k: None)
    monkeypatch.setattr(grp, "_orchestrator_release", lambda *a, **k: None)
    monkeypatch.setattr(grp, "_load_admit_or_busy", lambda *a, **k: None)
    seen = {}

    with grp.gpu_session(JobKind.VIDEO_RENDER, "mv_18_3", vram_estimate_mb=11000,
                         slot_id="video_render:mv_18_3"):
        seen["inside"] = grp.session_booking()
        other = threading.Thread(target=lambda: seen.__setitem__("other", grp.session_booking()))
        other.start()
        other.join()
    seen["after"] = grp.session_booking()

    assert seen == {"inside": ("video_render:mv_18_3", 11000), "other": None, "after": None}


# --------------------------------------------------------------------------
# The last-resort reclaim leaves the job's own booking alone
# --------------------------------------------------------------------------
def test_reclaim_does_not_unload_the_asking_jobs_own_booking():
    orch = _bare_orch()
    own = ModelSlot(slot_id="video_render:mv_18_3", model_type=ModelType.VIDEO_PIPELINE,
                    vram_mb=11000, state=SlotState.LOADING)
    stale = ModelSlot(slot_id="video:old", model_type=ModelType.VIDEO_PIPELINE,
                      vram_mb=5000, state=SlotState.LOADED)
    orch._registry = {own.slot_id: own, stale.slot_id: stale}
    unloaded = []

    with patch.object(orch, "_unload_model", side_effect=lambda s: unloaded.append(s.slot_id) or True), \
         patch.object(orch, "_unload_sd_pipeline", return_value=False), \
         patch.object(orch, "_reclaim_auxiliary_locked", return_value=0):
        orch._reclaim_in_process_locked(157, keep_slots=["sd:pipeline", "video_render:mv_18_3"])

    assert unloaded == ["video:old"]


def test_a_chat_model_booked_on_the_jobs_thread_is_not_covered(monkeypatch):
    """A Media Director rewrite inside a batch reloads the chat model; that is
    not the job's render and must pass the fit check on its own."""
    orch = _bare_orch()
    monkeypatch.setattr(grp._session_tls, "booking", ("image_batch:b1", 11000), raising=False)
    monkeypatch.setattr(orch, "_ollama_ps_entry", lambda name: None)
    with patch.object(orch, "_get_vram_info",
                      return_value={"success": True, "available_mb": 3000, "total_mb": 16376}), \
         patch.object(orch, "_physical_reclaim_untracked", return_value=0):
        with pytest.raises(Exception):
            orch.request_model("ollama:gemma4:12b", vram_estimate_mb=8192, priority=90, hard_fit=True)
