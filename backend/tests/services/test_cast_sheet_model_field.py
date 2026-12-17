"""A Cast member's sheet model is its own choice, apart from the LoRA base (#583).

"Train LoRA on" stays ``training_settings_json.base_model_id``. "Draw sheet
with" is the optional ``sheet_model_id`` and defaults to it, so a member
stored before the field existed draws and trains as before.
"""
from types import SimpleNamespace

import pytest

from backend.services import media_model_registry as reg
from backend.services.lora_training_settings import merge_training_settings, settings_for_subject
from backend.tasks import character_generation_tasks as cg


def _member(**cfg):
    return SimpleNamespace(id=1, lora_path=None, training_settings_json=cfg)


@pytest.fixture(autouse=True)
def _offline_zimage(monkeypatch):
    monkeypatch.setattr("backend.services.stills_pipeline.zimage_via_comfyui_enabled", lambda: False)


def test_without_a_sheet_model_the_train_base_draws():
    assert reg.subject_sheet_model_id(_member(base_model_id="zimage-turbo")) == "zimage-turbo"
    assert reg.subject_sheet_model_id(_member(base_model_id="flux-dev")) == "flux-dev"


def test_the_sheet_model_draws_and_the_train_base_stays():
    m = _member(base_model_id="zimage-turbo", sheet_model_id="flux-dev")
    assert reg.subject_sheet_model_id(m) == "flux-dev"
    assert reg.subject_base_model_id(m) == "zimage-turbo"


def test_an_unknown_sheet_model_falls_back_to_the_train_base():
    assert reg.subject_sheet_model_id(_member(base_model_id="zimage-turbo", sheet_model_id="nope")) == "zimage-turbo"


def test_the_sheet_route_follows_draw_sheet_with():
    route = cg._resolve_cast_still_route(_member(base_model_id="zimage-turbo", sheet_model_id="flux-dev"))
    assert route["engine"] == "comfy" and route["family"] == "flux"
    assert route["base_model_id"] == "flux-dev"
    route = cg._resolve_cast_still_route(_member(base_model_id="zimage-turbo"))
    assert route["family"] == "zimage" and route["base_model_id"] == "zimage-turbo"


def test_with_a_lora_the_lora_decides_not_the_sheet_model(monkeypatch):
    monkeypatch.setattr(reg, "resolve_inference_for_loras", lambda paths: {
        "inference_engine": "offline", "family": "zimage", "offline_model_key": "zimage-turbo",
        "base_model_id": "zimage-turbo", "profile": {}})
    route = cg._resolve_cast_still_route(_member(base_model_id="zimage-turbo", sheet_model_id="flux-dev"),
                                         ["/l/m.safetensors"])
    assert route["family"] == "zimage"


def test_settings_keep_set_and_clear_the_sheet_model():
    stored = merge_training_settings({"base_model_id": "zimage-turbo"},
                                     {"base_model_id": "zimage-turbo", "sheet_model_id": "flux-dev"})
    assert stored["sheet_model_id"] == "flux-dev" and stored["base_model_id"] == "zimage-turbo"
    # A writer that does not send it (an older page, the train call) keeps it.
    assert merge_training_settings(stored, {"base_model_id": "zimage-turbo"})["sheet_model_id"] == "flux-dev"
    # Sent empty: back to "same as Train LoRA on".
    assert "sheet_model_id" not in merge_training_settings(stored, {"sheet_model_id": ""})
    # Not a sheet choice: not stored.
    assert "sheet_model_id" not in merge_training_settings({}, {"sheet_model_id": "ltx25-distilled-gguf"})


def test_the_page_reads_the_choice_from_the_effective_settings():
    assert settings_for_subject(_member(base_model_id="zimage-turbo", sheet_model_id="flux-dev"))["sheet_model_id"] == "flux-dev"
    assert settings_for_subject(_member(base_model_id="zimage-turbo"))["sheet_model_id"] is None


def test_the_member_json_names_the_model_that_draws():
    from backend.api.cast_library_api import _sheet_model_fields
    m = _member(base_model_id="zimage-turbo", sheet_model_id="flux-dev")
    got = _sheet_model_fields(m, "zimage-turbo", reg.get_profile("zimage-turbo"))
    assert got == {"sheet_model_id": "flux-dev", "sheet_model_name": reg.get_profile("flux-dev")["name"]}
