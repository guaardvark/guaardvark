"""Resuming a paused video batch checks its saved request first."""
import types

import pytest

from backend.services import batch_video_generator, job_pause
from backend.services import video_model_registry as vmr
from backend.services.job_types import JobKind


@pytest.fixture(autouse=True)
def _a_machine_with_a_card(monkeypatch):
    """These models are asked for on a machine that has a graphics card, whatever runs the tests."""
    from backend.services import video_model_registry
    monkeypatch.setattr(video_model_registry, "_no_gpu_hardware", lambda: False)


def _paused_batch(monkeypatch, params):
    status = types.SimpleNamespace(retry_data={"mode": "text", "params": params})
    generator = types.SimpleNamespace(get_batch_status=lambda batch_id: status)
    monkeypatch.setattr(batch_video_generator, "get_batch_video_generator", lambda: generator)
    monkeypatch.setattr(vmr, "preflight_video_model", lambda model_id: (True, ""))


@pytest.mark.real_rife_check
def test_resume_is_refused_when_the_saved_upscale_has_no_model(monkeypatch):
    _paused_batch(monkeypatch, {"model": "wan22-5b", "interpolation_multiplier": 1, "metadata": {"upscale": True}})
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: m != vmr.UPSCALER_ENTRY)
    reason = job_pause.resume_refusal(JobKind.VIDEO_GEN, "VideoBatch_1")
    assert reason and "Real-ESRGAN" in reason


@pytest.mark.real_rife_check
def test_resume_goes_ahead_when_everything_saved_is_installed(monkeypatch):
    _paused_batch(monkeypatch, {"model": "wan22-5b", "interpolation_multiplier": 2, "metadata": {"upscale": True}})
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: True)
    assert job_pause.resume_refusal(JobKind.VIDEO_GEN, "VideoBatch_1") is None


def test_resume_of_a_batch_with_no_saved_request_is_left_to_the_generator(monkeypatch):
    _paused_batch(monkeypatch, {})
    assert job_pause.resume_refusal(JobKind.VIDEO_GEN, "VideoBatch_1") is None


def test_resume_is_refused_when_the_saved_keyframe_model_is_not_installed(monkeypatch):
    _paused_batch(monkeypatch, {"model": "wan22-5b", "interpolation_multiplier": 1,
                                "cinematic_keyframe": True, "metadata": {"keyframe_model": "flux-schnell"}})
    monkeypatch.setattr(vmr, "prepare_video_model", lambda model_id, **kw: (True, ""))
    monkeypatch.setattr(batch_video_generator, "keyframe_refusal", lambda params: {
        "error": "The keyframe model FLUX.1 Schnell is not installed.", "model": "flux-schnell", "install": None})
    reason = job_pause.resume_refusal(JobKind.VIDEO_GEN, "VideoBatch_1")
    assert reason == "The keyframe model FLUX.1 Schnell is not installed."
