"""A Video page batch that draws a keyframe still for each clip is refused up
front when the still cannot be drawn here, and a still that fails is never
replaced by a plain text-to-video render.

Nothing here reaches ComfyUI, loads a model or touches a GPU.
"""
from types import SimpleNamespace

import pytest

from backend.services import batch_video_generator as bvg
from backend.services import video_model_registry as vmr
from backend.services.batch_video_generator import BatchVideoGenerator, keyframe_refusal
from backend.services.job_types import RenderErrorKind, RenderFailure, failure_kind


@pytest.fixture
def stills(monkeypatch):
    """Which keyframe models are installed, as the Music Video page's list reads them."""
    installed = set()

    def rows():
        return [
            {"id": "flux-schnell", "name": "FLUX.1 Schnell", "installed": "flux-schnell" in installed,
             "install": {"kind": "video", "body": {"model_id": "flux-schnell"}}},
            {"id": "sdxl", "name": "SDXL", "installed": "sdxl" in installed,
             "install": {"kind": "image", "body": {"model_path": "sd-xl"}}},
            {"id": "flux-dev-lora", "name": "FLUX.1 Dev + LoRA", "installed": None,
             "install": {"kind": "video", "body": {"model_id": "flux-dev"}}},
        ]
    monkeypatch.setattr("backend.services.music_video_service.keyframe_model_rows", rows)
    return installed


def _params(**kw):
    meta = kw.pop("metadata", {})
    return {"cinematic_keyframe": True, "metadata": meta, **kw}


def test_a_batch_without_a_keyframe_is_not_checked(stills):
    assert keyframe_refusal({"cinematic_keyframe": False, "metadata": {"keyframe_model": "flux-schnell"}}) is None


def test_an_uninstalled_keyframe_model_is_refused_with_its_install(stills):
    refused = keyframe_refusal(_params(metadata={"keyframe_model": "flux-schnell"}))
    assert failure_kind(refused["error"]) == RenderErrorKind.MODEL_NOT_INSTALLED
    assert str(refused["error"]).startswith("The keyframe model FLUX.1 Schnell is not installed")
    assert "Manage Video Models" in refused["error"] and "turn Keyframe → I2V off" in refused["error"]
    assert refused["model"] == "flux-schnell"
    assert refused["install"] == {"kind": "video", "body": {"model_id": "flux-schnell"}}
    # No model named, and the cast's own with no cast, are the default still model.
    assert keyframe_refusal(_params())["model"] == "flux-schnell"
    assert keyframe_refusal(_params(metadata={"keyframe_model": "from-lora"}))["model"] == "flux-schnell"
    sdxl = keyframe_refusal(_params(metadata={"keyframe_model": "sdxl"}))
    assert sdxl["install"]["kind"] == "image" and "Manage Image Models" in sdxl["error"]


def test_an_installed_unreadable_or_unlisted_keyframe_model_is_let_through(stills):
    stills.add("flux-schnell")
    assert keyframe_refusal(_params(metadata={"keyframe_model": "flux-schnell"})) is None
    assert keyframe_refusal(_params(metadata={"keyframe_model": "flux-dev-lora"})) is None
    assert keyframe_refusal(_params(metadata={"keyframe_model": "moss-image"})) is None


def test_a_cast_is_checked_on_its_own_base_not_on_the_picker(stills, monkeypatch):
    asked = []
    need = {"message": "FLUX.1 Dev is not installed: 4 of its files are missing.", "model": "flux-dev",
            "install": {"kind": "image", "body": {"model_path": "flux-dev"}}}
    monkeypatch.setattr("backend.services.character_still_pipeline.cast_base_need",
                        lambda ids, *a, **k: asked.append(list(ids)) or need)
    refused = keyframe_refusal({"subject_ids": [7], "metadata": {"keyframe_model": "from-lora"}})
    assert asked == [[7]]
    assert str(refused["error"]).startswith("The Cast's keyframe still cannot be drawn: FLUX.1 Dev is not installed")
    assert refused["install"] == need["install"]
    # An approved still picked as the start frame is animated as it is: nothing is drawn.
    assert keyframe_refusal({"subject_ids": [7], "metadata": {"keyframe_sample_id": 3}}) is None


def test_the_model_that_animates_the_still_must_be_installed_too(stills, monkeypatch):
    stills.add("flux-schnell")
    monkeypatch.setattr(vmr, "i2v_model_for", lambda model, default=None: "wan22-14b-i2v")
    monkeypatch.setattr(vmr, "preflight_video_model", lambda mid: (False, RenderFailure(
        RenderErrorKind.MODEL_NOT_INSTALLED, "not installed")))
    refused = keyframe_refusal(_params(model="wan22-14b", metadata={"keyframe_model": "flux-schnell"}))
    assert refused["model"] == "wan22-14b-i2v"
    assert refused["install"] == {"kind": "video", "body": {"model_id": "wan22-14b-i2v"}}
    assert "which is not installed" in refused["error"]
    # A stopped ComfyUI is the model check's to start, not a reason to refuse here.
    monkeypatch.setattr(vmr, "preflight_video_model", lambda mid: (False, RenderFailure(
        RenderErrorKind.COMFYUI_DOWN, "ComfyUI is not running")))
    assert keyframe_refusal(_params(model="wan22-14b", metadata={"keyframe_model": "flux-schnell"})) is None


def _still(monkeypatch, tmp_path, render):
    """_generate_keyframe_still with the ComfyUI still render replaced by ``render``."""
    monkeypatch.setattr("backend.services.gpu_resource_policy.free_comfyui_vram", lambda: None)
    monkeypatch.setattr("backend.services.comfyui_image_generator.ComfyUIImageGenerator",
                        lambda **kw: SimpleNamespace(generate_image=render))
    generator = BatchVideoGenerator.__new__(BatchVideoGenerator)
    return lambda **kw: generator._generate_keyframe_still(
        prompt="a harbor at dusk", width=832, height=480, out_path=str(tmp_path / "kf.png"), seed=1, **kw)


def test_a_still_that_cannot_be_drawn_fails_the_clip_with_the_reason(stills, monkeypatch, tmp_path):
    def boom(**kw):
        raise ValueError("Value not in list: unet_name")
    draw = _still(monkeypatch, tmp_path, boom)
    # Not installed: refused with the install sentence before ComfyUI is asked.
    with pytest.raises(RuntimeError, match="The keyframe model FLUX.1 Schnell is not installed"):
        draw(keyframe_model="flux-schnell")
    # Installed, and the render itself fails: the reason is kept, and nothing is returned
    # for the caller to render as text-to-video.
    stills.add("flux-schnell")
    with pytest.raises(RuntimeError, match=r"could not be drawn \(Value not in list: unet_name\), so this clip was not rendered"):
        draw(keyframe_model="flux-schnell")
    draw = _still(monkeypatch, tmp_path, lambda **kw: None)
    with pytest.raises(RuntimeError, match="The keyframe still was not drawn"):
        draw(keyframe_model="flux-schnell")


def test_a_drawn_still_is_returned(stills, monkeypatch, tmp_path):
    stills.add("flux-schnell")

    def render(**kw):
        (tmp_path / "kf.png").write_bytes(b"png")
        return kw["output_path"]
    assert _still(monkeypatch, tmp_path, render)(keyframe_model="flux-schnell") == str(tmp_path / "kf.png")


def test_the_request_refusal_carries_what_the_page_installs(stills):
    from flask import Flask
    from backend.api import batch_video_generation_api as api
    app = Flask(__name__)
    with app.app_context():
        assert api._keyframe_blocked({"cinematic_keyframe": False, "metadata": {}}) is None
        response, status = api._keyframe_blocked(_params(metadata={"keyframe_model": "flux-schnell"}))
    body = response.get_json()
    assert status == 400 and body["success"] is False
    details = body["error"]["details"] if isinstance(body["error"], dict) else body["details"]
    assert details["install"] == {"kind": "video", "body": {"model_id": "flux-schnell"}}
    assert details["missing_model"] == "flux-schnell"
    assert details["failure"]["kind"] == "model_not_installed"
