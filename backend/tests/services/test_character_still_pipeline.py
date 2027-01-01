"""character_still_pipeline chokepoint — routing, trigger lock, no Comfy for Z-Image."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from backend.services import character_still_pipeline as pipeline
from backend.services.character_still_pipeline import render_character_still
# The real check, named before the suite's conftest stubs it for other tests.
from backend.services.character_still_pipeline import still_base_need
from backend.services.stills_pipeline import StillResult


@pytest.fixture
def zimage_route():
    return {
        "family": "zimage",
        "inference_engine": "offline",
        "offline_model_key": "zimage-turbo",
        "comfy_model_tag": None,
        "base_model_id": "zimage-turbo",
        "profile": {"vram_infer_mb": 11000},
    }


def test_render_injects_trigger_and_uses_offline_for_zimage(tmp_path, zimage_route, monkeypatch):
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", raising=False)
    out = tmp_path / "out.png"
    out.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    class Subj:
        lora_path = str(tmp_path / "char.safetensors")
        trigger_word = "hero_tok"
        name = "Hero"
        bible = "long invented paragraph about teal highlights"  # must NOT dump full bible
        training_settings_json = {
            "base_model_id": "zimage-turbo",
            "class_token": "man",
            "bible_identity_marks": "teal highlights, cowl",
        }

    (tmp_path / "char.safetensors").write_bytes(b"x" * 200)

    offline_result = MagicMock()
    offline_result.success = True
    offline_result.image_path = str(out)
    offline_result.seed_used = 7
    offline_result.error = None

    with patch(
        "backend.services.media_model_registry.resolve_inference_for_loras",
        return_value=zimage_route,
    ), patch(
        "backend.services.offline_image_generator.get_image_generator"
    ) as get_gen, patch(
        "backend.services.comfyui_image_generator.ComfyUIImageGenerator"
    ) as Comfy:
        gen = MagicMock()
        gen.generate_image.return_value = offline_result
        get_gen.return_value = gen

        still = render_character_still(
            "neon alley at night",
            subjects=[Subj()],
            include_bible=False,
            source="cast",
            output_path=str(tmp_path / "dest.png"),
            width=512,
            height=512,
        )

        assert still.success is True
        assert "hero_tok" in still.prompt_used
        assert "a photo of hero_tok" in still.prompt_used
        assert "man" in still.prompt_used
        assert "teal highlights" in still.prompt_used
        assert "long invented paragraph" not in still.prompt_used
        assert still.metadata.get("family") == "zimage"
        assert still.metadata.get("engine") == "offline"
        assert abs(still.metadata.get("lora_strength") - 0.9) < 1e-6
        gen.generate_image.assert_called_once()
        req = gen.generate_image.call_args[0][0]
        assert req.loras
        assert abs(req.lora_scale - 0.9) < 1e-6
        Comfy.assert_not_called()


@pytest.mark.parametrize("family, tokens, members, read", [
    ("zimage", 1024, 1, "all"), ("zimage", 200, 1, "some"), ("zimage", 1024, 2, "480"), ("moss-image", None, 1, "480"),
])
def test_how_much_of_the_bible_a_picture_reads(tmp_path, zimage_route, monkeypatch, family, tokens, members, read):
    from types import SimpleNamespace
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", raising=False)
    out = tmp_path / "out.png"
    out.write_bytes(b"\x89PNG")
    bible = "A woman with black hair, " + "a long green coat with brass buttons, " * 15 + "a swallow on her hand."
    member = SimpleNamespace(lora_path=str(tmp_path / "x.safetensors"), trigger_word="tok", name="Hero", bible=bible,
                             training_settings_json={"base_model_id": "zimage-turbo" if family == "zimage" else family,
                                                     "class_token": "woman"})
    route = zimage_route
    cast = [member, SimpleNamespace(**{**vars(member), "lora_path": str(tmp_path / "y.safetensors"), "trigger_word": "tik",
                                       "bible": "A man with a beard."})][:members]
    gen = MagicMock()
    gen.generate_image.return_value = SimpleNamespace(success=True, image_path=str(out), seed_used=1, error=None, metadata={})
    comfy = MagicMock()
    comfy.generate_image.return_value = str(out)
    monkeypatch.setattr("backend.services.media_model_registry.resolve_inference_for_loras", lambda paths: route)
    monkeypatch.setattr("backend.services.offline_image_generator.get_image_generator", lambda: gen)
    monkeypatch.setattr("backend.services.comfyui_image_generator.ComfyUIImageGenerator", lambda **k: comfy)
    monkeypatch.setattr("backend.services.prompt_token_budget.max_prompt_tokens", lambda f: tokens)
    request = "waiting under a clock at a train station " + "with suitcases " * 30
    used = render_character_still(request, subjects=cast, output_path=str(tmp_path / "d.png")).prompt_used
    assert used.endswith(request.strip())
    coats = used.count("green coat")
    if read == "all":
        assert coats == 15 and "a swallow on her hand" in used
    elif read == "480":
        assert coats == 12 and "swallow" not in used
    else:
        from backend.services.prompt_token_budget import estimate_prompt_tokens
        assert 0 < coats < 15 and estimate_prompt_tokens(used) <= 200


def test_render_routes_zimage_to_comfy_when_opted_in(tmp_path, zimage_route, monkeypatch):
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    out = tmp_path / "out.png"
    out.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)

    class Subj:
        lora_path = str(tmp_path / "char.safetensors")
        trigger_word = "hero_tok"
        name = "Hero"
        bible = "long invented paragraph"
        training_settings_json = {
            "base_model_id": "zimage-turbo",
            "class_token": "man",
            "bible_identity_marks": "teal highlights",
        }

    (tmp_path / "char.safetensors").write_bytes(b"x" * 200)

    with patch(
        "backend.services.media_model_registry.resolve_inference_for_loras",
        return_value=zimage_route,
    ), patch(
        "backend.services.offline_image_generator.get_image_generator"
    ) as get_gen, patch(
        "backend.services.comfyui_image_generator.ComfyUIImageGenerator"
    ) as Comfy:
        comfy_gen = MagicMock()
        comfy_gen.generate_image.return_value = str(out)
        Comfy.return_value = comfy_gen

        still = render_character_still(
            "neon alley at night",
            subjects=[Subj()],
            include_bible=False,
            source="cast",
            output_path=str(tmp_path / "dest.png"),
            width=512,
            height=512,
        )

        assert still.success is True
        assert still.metadata.get("family") == "zimage"
        assert still.metadata.get("engine") == "comfy"
        Comfy.assert_called_once()
        comfy_gen.generate_image.assert_called_once()
        assert comfy_gen.generate_image.call_args[1]["model"] == "zimage"
        get_gen.assert_not_called()


def test_render_refuses_mixed_family_error(tmp_path):
    with patch(
        "backend.services.media_model_registry.resolve_inference_for_loras",
        side_effect=ValueError("mixed LoRA families"),
    ):
        still = render_character_still(
            "portrait",
            lora_paths=[str(tmp_path / "a.safetensors")],
            source="batch",
        )
        assert still.success is False
        assert "family" in (still.error or "").lower() or "mixed" in (still.error or "").lower()


def test_render_without_lora_returns_still_result_type(monkeypatch):
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", raising=False)
    # Empty path: still returns StillResult (may fail offline without GPU — mock).
    with patch(
        "backend.services.offline_image_generator.get_image_generator"
    ) as get_gen:
        gen = MagicMock()
        res = MagicMock()
        res.success = False
        res.error = "no gpu"
        res.image_path = None
        gen.generate_image.return_value = res
        get_gen.return_value = gen
        still = render_character_still("a cat", source="chat", apply_subject_loras=False)
        assert isinstance(still, StillResult)
        assert still.success is False


def test_cast_requested_but_empty_paths_fails_loudly(monkeypatch):
    """Do not silently render generic T2I when cast was requested but nothing resolved."""
    # The missing member is simulated: the real lookup, called outside an app
    # context, imports backend.app, which builds the whole backend (scheduler and
    # LLM threads) against whatever DATABASE_URL the environment or .env holds.
    monkeypatch.setattr(
        "backend.services.character_still_pipeline._subjects_from_ids", lambda ids: []
    )
    still = render_character_still(
        "batman in the rain",
        subject_ids=[999999],  # missing — resolve yields no paths
        lora_paths=[],
        source="batch",
    )
    assert still.success is False
    assert "no LoRA" in (still.error or "").lower() or "cast" in (still.error or "").lower()


# ── the base a cast still renders on is checked before the request ───────────

class _Catalog:
    """An Images catalog with FLUX.1 Dev listed and four of its files missing."""
    available_models = {"zimage-turbo": "Tongyi-MAI/Z-Image-Turbo", "flux-dev": "comfy:flux-dev"}
    model_meta = {"flux-dev": {"label": "FLUX.1 Dev"}}

    def __init__(self, missing=(), offline_message=None, licence=None):
        self.missing, self.offline_message, self.licence = list(missing), offline_message, licence

    def missing_model_message(self, key):
        return self.offline_message

    def license_refusal(self, key):
        return self.licence

    def missing_files_for(self, key):
        return list(self.missing)


FLUX_MISSING = ["flux-dev:flux1-dev.safetensors", "flux-clip-l:clip_l.safetensors",
                "flux-t5-fp16:t5xxl_fp16.safetensors", "flux-vae-ae:ae.safetensors"]


def _catalog(monkeypatch, **kw):
    gen = _Catalog(**kw)
    monkeypatch.setattr("backend.services.offline_image_generator.get_image_generator", lambda *a, **k: gen)
    return gen


def test_a_comfyui_base_with_missing_files_is_named_with_its_install(monkeypatch):
    _catalog(monkeypatch, missing=FLUX_MISSING)
    need = still_base_need(comfy_tag="flux-dev")
    assert need["model"] == "flux-dev"
    assert need["install"] == {"kind": "image", "body": {"model_path": "flux-dev"}}
    assert str(need["message"]).startswith("FLUX.1 Dev is not installed: 4 of its files are missing (flux1-dev.safetensors,")
    assert "Manage Image Models" in need["message"]


def test_a_base_outside_the_images_catalog_installs_through_the_video_downloader(monkeypatch):
    _catalog(monkeypatch, missing=["flux-schnell:flux1-schnell-Q8_0.gguf"])
    need = still_base_need(comfy_tag="flux-schnell")
    assert need["install"] == {"kind": "video", "body": {"model_id": "flux-schnell"}}
    assert "Manage Video Models" in need["message"]


def test_an_installed_base_and_the_operator_s_own_zimage_graph_are_let_through(monkeypatch):
    _catalog(monkeypatch)
    assert still_base_need(comfy_tag="flux-dev") is None
    assert still_base_need(comfy_tag="zimage") is None
    assert still_base_need(offline_key="zimage-turbo") is None
    assert still_base_need() is None


def test_an_offline_base_gives_the_generator_s_own_sentence(monkeypatch):
    _catalog(monkeypatch, offline_message="'zimage-turbo' is not installed.")
    assert still_base_need(offline_key="zimage-turbo") == {
        "message": "'zimage-turbo' is not installed.", "model": "zimage-turbo",
        "install": {"kind": "image", "body": {"model_path": "zimage-turbo"}}}


def test_a_license_refusal_offers_no_install(monkeypatch):
    _catalog(monkeypatch, missing=FLUX_MISSING, licence="FLUX.1 Dev is non-commercial.")
    assert still_base_need(comfy_tag="flux-dev") == {
        "message": "FLUX.1 Dev is non-commercial.", "model": "flux-dev", "install": None}


def test_the_sdxl_graph_asks_for_sdxl_base(monkeypatch):
    _catalog(monkeypatch)
    monkeypatch.setattr("backend.services.comfyui_image_generator.sdxl_lora_graph_problem",
                        lambda key: "SDXL Base is not installed.")
    assert still_base_need(comfy_tag="sdxl") == {
        "message": "SDXL Base is not installed.", "model": "sd-xl",
        "install": {"kind": "image", "body": {"model_path": "sd-xl"}}}


def test_a_cast_is_checked_on_the_base_its_lora_renders_on(monkeypatch):
    asked = []
    monkeypatch.setattr(pipeline, "still_base_need", lambda **kw: asked.append(kw) or {"message": "missing"})
    monkeypatch.setattr(pipeline, "_subjects_from_ids", lambda ids: [])
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", raising=False)
    flux = {"family": "flux", "inference_engine": "comfy", "offline_model_key": None, "comfy_model_tag": "flux-dev"}
    monkeypatch.setattr(pipeline, "_cast_route", lambda paths, subjs: (flux, None))
    assert pipeline.cast_base_need(None, ["/loras/ranger.safetensors"]) == {"message": "missing"}
    zimage = {"family": "zimage", "inference_engine": "offline", "offline_model_key": "zimage-turbo"}
    monkeypatch.setattr(pipeline, "_cast_route", lambda paths, subjs: (zimage, None))
    pipeline.cast_base_need(None, ["/loras/scout.safetensors"])
    assert asked == [{"comfy_tag": "flux-dev"}, {"offline_key": "zimage-turbo"}]
    # Nothing to render with, and the operator's own ComfyUI Z-Image, are not this check's.
    assert pipeline.cast_base_need(None, None) is None
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    assert pipeline.cast_base_need(None, ["/loras/scout.safetensors"]) is None
