"""Auto prompts carrying user LoRAs render with the model the LoRAs were checked
against (BatchImageRequest.lora_auto_model), so routing, the render and the
check agree for every LoRA family. Auto without LoRAs is unchanged.

Nothing here loads a pipeline, reaches ComfyUI or touches a GPU.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.services.batch_image_generator import (
    BatchImageGenerator,
    BatchImageRequest,
    BatchPrompt,
)

LORA = ["/loras/style.safetensors"]


def _batch(preferred=None):
    # Only the intake and routing methods are exercised: no queue worker, no generator.
    bg = BatchImageGenerator.__new__(BatchImageGenerator)
    bg.image_generator = SimpleNamespace(configured_default_for_auto=lambda: preferred)
    return bg


def _row(pid="p1", loras=LORA, **kw):
    meta = {"steps_explicit": kw.pop("steps_explicit", False)}
    return BatchPrompt(id=pid, prompt="a lighthouse", model=kw.pop("model", "auto"),
                       steps=kw.pop("steps", 9), guidance=kw.pop("guidance", 0.0),
                       adapter_loras=list(loras or []), metadata=meta)


def _request(*rows, pin=None, workers=2):
    return BatchImageRequest(batch_id="b1", prompts=list(rows), output_dir="unused",
                             max_workers=workers, lora_auto_model=pin)


def test_every_lora_row_gets_the_pinned_model_with_nothing_chosen_in_settings():
    rows = [_row("p1"), _row("p2")]
    bg = _batch(None)
    assert bg._apply_stills_default_to_auto(_request(*rows, pin="zimage-turbo")) == "zimage-turbo"
    assert [r.model for r in rows] == ["zimage-turbo", "zimage-turbo"]
    # Z-Image is the family the page's Auto presets are for: sampling stands.
    assert (rows[0].steps, rows[0].guidance) == (9, 0.0)
    assert "steps_notice" not in rows[0].metadata
    assert bg._should_use_comfy_stills(rows[0]) is False


def test_a_krea2_pin_takes_krea2_sampling_and_says_why():
    row = _row()
    _batch(None)._apply_stills_default_to_auto(_request(row, pin="krea2-turbo"))
    assert (row.model, row.steps, row.guidance) == ("krea2-turbo", 8, 0.0)
    assert "(the model your LoRAs are for)" in row.metadata["steps_notice"]


def test_a_flux_settings_choice_routes_lora_rows_to_comfy_one_at_a_time():
    row = _row()
    req = _request(row, pin="flux-dev")
    bg = _batch("flux-dev")
    bg._apply_stills_default_to_auto(req)
    assert (row.model, row.steps, row.guidance) == ("flux-dev", 28, 3.5)
    assert "(Settings > Generation > Stills model)" in row.metadata["steps_notice"]
    assert req.max_workers == 1
    assert bg._should_use_comfy_stills(row) is True


def test_an_sdxl_pin_routes_lora_rows_to_the_comfy_sdxl_graph():
    row = _row()
    bg = _batch("sd-xl")
    bg._apply_stills_default_to_auto(_request(row, pin="sd-xl"))
    assert (row.model, row.steps, row.guidance) == ("sd-xl", 25, 7.0)
    assert bg._should_use_comfy_stills(row) is True


def test_an_uninstalled_sdxl_choice_keeps_zimage_loras_off_comfy():
    """Settings says SDXL but it is not installed, so Auto (and the LoRA check)
    resolve to Z-Image. The row is pinned to zimage-turbo and is not routed by
    the Stills setting's family, so Z-Image LoRA files never reach the ComfyUI
    SDXL graph."""
    row = _row()
    bg = _batch(None)          # configured_default_for_auto: not installed -> None
    bg._apply_stills_default_to_auto(_request(row, pin="zimage-turbo"))
    assert row.model == "zimage-turbo"
    assert bg._should_use_comfy_stills(row) is False


def test_a_typed_step_count_stands_under_the_pin():
    row = _row(steps=12, steps_explicit=True)
    _batch(None)._apply_stills_default_to_auto(_request(row, pin="krea2-turbo"))
    assert row.steps == 12


def test_without_a_pin_auto_rows_follow_the_settings_choice_as_before():
    plain = _row(loras=None)
    lora = _row("p2")
    bg = _batch("sd-xl")
    assert bg._apply_stills_default_to_auto(_request(plain, lora)) == "sd-xl"
    assert plain.model == "sd-xl" and lora.model == "sd-xl"


def test_without_a_pin_or_a_choice_nothing_changes():
    plain = _row(loras=None)
    assert _batch(None)._apply_stills_default_to_auto(_request(plain)) is None
    assert plain.model == "auto"


def test_named_and_cast_rows_keep_their_model_under_a_pin():
    named = _row(model="flux-dev")
    cast = _row("p2")
    cast.subject_ids = [7]
    _batch(None)._apply_stills_default_to_auto(_request(named, cast, pin="zimage-turbo"))
    assert named.model == "flux-dev"
    assert cast.model == "auto"


def test_a_lora_row_still_on_auto_is_not_routed_by_the_stills_setting(monkeypatch):
    from backend.services import stills_defaults
    monkeypatch.setattr(stills_defaults, "model_family", lambda model: "sdxl")
    assert _batch(None)._should_use_comfy_stills(_row()) is False


def test_lora_rows_take_the_comfy_zimage_graph_under_the_flag(monkeypatch):
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    bg = _batch(None)
    assert bg._comfy_zimage_route(_row(model="zimage-turbo", loras=None)) is True
    assert bg._comfy_zimage_route(_row(model="zimage-turbo")) is True
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI")
    assert bg._comfy_zimage_route(_row(model="zimage-turbo", loras=None)) is False
    assert bg._comfy_zimage_route(_row(model="zimage-turbo")) is False


def test_a_zimage_lora_row_under_the_comfy_flag_needs_no_offline_weights(monkeypatch):
    from backend.services.job_types import RenderErrorKind, RenderFailure

    bg = _batch(None)
    bg.image_generator = SimpleNamespace(
        missing_model_message=lambda key: RenderFailure(
            RenderErrorKind.MODEL_NOT_INSTALLED, f"{key} is not downloaded."),
    )
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    assert bg._missing_offline_model(_row(model="zimage-turbo")) is None
    assert bg._missing_offline_model(_row(model="zimage-turbo", loras=None)) is None
    # Flag off: the row renders offline and is refused with the plain install hint.
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI")
    assert str(bg._missing_offline_model(_row(model="zimage-turbo"))) == "zimage-turbo is not downloaded."


def test_a_zimage_lora_row_renders_on_the_comfy_graph_with_its_loras_and_strength(monkeypatch):
    from backend.services import comfyui_image_generator as cig

    seen = {}

    class FakeComfy:
        def __init__(self, **kw):
            seen["init"] = kw

        def generate_image(self, **kw):
            seen["call"] = kw
            return kw["output_path"]

    monkeypatch.setattr(cig, "ComfyUIImageGenerator", FakeComfy)
    row = _row(model="zimage-turbo")
    row.adapter_scale = 0.6
    row.adapter_scales = {LORA[0]: 0.4}
    result = _batch(None)._generate_with_comfyui_zimage(row)
    assert result.success
    assert seen["init"] == {"model": "zimage", "lora_strength": 0.6, "lora_strengths": {LORA[0]: 0.4}}
    assert seen["call"]["loras"] == LORA and seen["call"]["model"] == "zimage"
    assert result.success and result.metadata == {"steps": seen["call"]["steps"]}


def test_two_loras_of_one_file_name_keep_their_own_strengths_in_comfyui(monkeypatch, tmp_path):
    from backend.services import comfyui_image_generator as cig, lora_library_paths

    paths = [str(tmp_path / d / "style.safetensors") for d in ("a", "b")]
    seen = {}

    class Built(Exception):
        pass

    def build(self, *, lora_names, **kw):
        seen["strengths"] = [self._lora_strength_for(n) for n in lora_names]
        raise Built

    monkeypatch.setattr(cig, "_comfyui_loras_dir", lambda: tmp_path)
    monkeypatch.setattr(lora_library_paths, "require_library_loras", lambda *a, **k: None)
    monkeypatch.setattr(cig.ComfyUIImageGenerator, "_require_up", lambda self, *a, **k: None)
    monkeypatch.setattr(cig.ComfyUIImageGenerator, "_preflight_loras", lambda self, *a, **k: None)
    monkeypatch.setattr(cig.ComfyUIImageGenerator, "_loras_on_zimage_graph", staticmethod(lambda *a: False))
    monkeypatch.setattr(cig.ComfyUIImageGenerator, "_build_workflow", build)
    gen = cig.ComfyUIImageGenerator(lora_strength=0.8, lora_strengths=dict(zip(paths, (0.3, 0.7))))
    with pytest.raises(Built):
        gen.generate_image(prompt="p", loras=paths, output_path=str(tmp_path / "o.png"), width=512, height=512)
    assert seen["strengths"] == [0.3, 0.7]


def test_a_cast_or_lora_row_is_refused_when_its_base_model_is_not_installed(monkeypatch):
    asked = []

    def need(subject_ids, lora_paths=None, image_model=None):
        asked.append((list(subject_ids or []), list(lora_paths or []), image_model))
        return {"message": "FLUX.1 Dev is not installed: 4 of its files are missing.", "model": "flux-dev"}

    monkeypatch.setattr("backend.services.character_still_pipeline.cast_base_need", need)
    bg = _batch(None)
    cast = BatchPrompt(id="p1", prompt="a ranger on a harbor pier", model="auto", subject_ids=[7])
    lora = BatchPrompt(id="p2", prompt="a ranger on a harbor pier", model="flux-dev",
                       loras=["/loras/ranger.safetensors"])
    assert bg._missing_offline_model(cast) == "FLUX.1 Dev is not installed: 4 of its files are missing."
    assert bg.refusal_before_start([cast, lora]) == "FLUX.1 Dev is not installed: 4 of its files are missing."
    assert asked[0] == ([7], [], "auto") and asked[-1] == ([], ["/loras/ranger.safetensors"], "flux-dev")


def test_a_cast_row_with_its_base_installed_or_unreadable_is_let_through(monkeypatch):
    bg = _batch(None)
    cast = BatchPrompt(id="p1", prompt="a ranger under an old oak", model="auto", subject_ids=[7])
    monkeypatch.setattr("backend.services.character_still_pipeline.cast_base_need", lambda *a, **k: None)
    assert bg._missing_offline_model(cast) is None

    def unreadable(*a, **k):
        raise RuntimeError("no app context")
    monkeypatch.setattr("backend.services.character_still_pipeline.cast_base_need", unreadable)
    assert bg._missing_offline_model(cast) is None
