"""Face restoration and background removal on an image request are done, or the
request is refused with what to install; a picture is never reported as a
success without the finish it was asked for."""
from types import SimpleNamespace

import pytest
from PIL import Image

import backend.services.offline_image_generator as oig
from backend.services import background_removal, stills_pipeline
from backend.services.offline_image_generator import ImageGenerationRequest


def test_nothing_asked_is_never_refused(monkeypatch):
    monkeypatch.setattr(oig, "face_restoration_available", False)
    monkeypatch.setattr(background_removal, "installed_model", lambda: None)
    assert oig.post_process_refusal(False, False) is None


def test_face_restoration_without_its_packages_names_the_step(monkeypatch):
    monkeypatch.setattr(oig, "face_restoration_available", False)
    refused = oig.post_process_refusal(True, False)
    assert "requirements-cv.txt" in refused and "gfpgan" in refused


def test_face_restoration_without_its_weights_names_the_install(monkeypatch):
    monkeypatch.setattr(oig, "face_restoration_available", True)
    service = SimpleNamespace(problem=lambda: "Install 'GFPGAN v1.4' in Manage Video Models")
    monkeypatch.setattr(oig, "get_face_restoration_service", lambda: service, raising=False)
    assert "GFPGAN" in oig.post_process_refusal(True, False)


def test_background_removal_without_a_pack_names_the_install(monkeypatch):
    monkeypatch.setattr(background_removal, "installed_model", lambda: None)
    refused = oig.post_process_refusal(False, True)
    assert "not installed" in refused and "Manage Image Models" in refused


def test_generator_refuses_before_the_gpu_session(monkeypatch):
    monkeypatch.setattr(background_removal, "installed_model", lambda: None)
    gen = oig.OfflineImageGenerator()
    gen.service_available = True
    monkeypatch.setattr(gen, "gpu_fault_message", lambda: None)
    monkeypatch.setattr(gen, "_notify_vision_pipeline",
                        lambda *a, **k: pytest.fail("the render was started"))
    result = gen.generate_image(ImageGenerationRequest(prompt="a red kettle", remove_background=True))
    assert result.success is False and "not installed" in result.error


def test_pipeline_refuses_every_prompt_before_any_route(monkeypatch):
    monkeypatch.setattr(background_removal, "installed_model", lambda: None)
    monkeypatch.setattr(stills_pipeline, "_generate_one",
                        lambda **k: pytest.fail("a render was started"))
    stills = stills_pipeline.run_stills_pipeline(
        ["a red kettle", "a blue kettle"], model="zimage-turbo", remove_background=True)
    assert [s.success for s in stills] == [False, False]
    assert all("not installed" in s.error for s in stills)


def test_a_finish_that_fails_is_not_a_success(monkeypatch, tmp_path):
    def broken(image):
        raise RuntimeError("session did not load")

    monkeypatch.setattr(background_removal, "remove_background", broken)
    path = tmp_path / "still.png"
    Image.new("RGB", (8, 8), "white").save(path)
    still = stills_pipeline.StillResult(success=True, image_path=str(path))
    done = stills_pipeline.finish_still(still, remove_background=True)
    assert done.success is False
    assert "Background removal failed: session did not load" in done.error and str(path) in done.error


def test_a_comfyui_still_gets_the_finish_it_asked_for(monkeypatch, tmp_path):
    monkeypatch.setattr(background_removal, "remove_background", lambda image: image.convert("RGBA"))
    path = tmp_path / "still.png"
    Image.new("RGB", (8, 8), "white").save(path)
    still = stills_pipeline.StillResult(success=True, image_path=str(path))
    done = stills_pipeline.finish_still(still, remove_background=True)
    assert done.success is True
    with Image.open(path) as saved:
        assert saved.mode == "RGBA"
