"""FLUX 3 Klein, Qwen-Image 2.1 and MOSS-Image can be chosen as the Stills default (#689).

The Settings picker lists list_profiles(role="stills_t2i"). The three render in
Image Gen through ComfyUI but had no profile there (MOSS-Image only as a train
base), so they could not be picked. Auto with nothing chosen is unchanged, and a
ComfyUI-only choice that is not installed is marked so in the picker.
"""
import pytest

from backend.services import media_model_registry as mmr
from backend.services import video_model_registry as vmr

NEW = ("flux3-klein", "qwen-image-21", "moss-image")


@pytest.mark.parametrize("model_id", NEW)
def test_the_three_are_stills_choices(model_id):
    assert model_id in [p["id"] for p in mmr.list_profiles(role="stills_t2i")]


@pytest.mark.parametrize("model_id", NEW)
def test_a_choice_renders_with_its_comfyui_catalog_key(model_id):
    assert mmr.stills_default_catalog_key(model_id) == model_id
    p = mmr.get_profile(model_id)
    assert p["inference_engine"] == "comfy" and p["offline_model_key"] is None


def test_flux3_and_qwen_are_not_train_bases():
    bases = [p["id"] for p in mmr.list_profiles(role="lora_train")]
    assert "flux3-klein" not in bases and "qwen-image-21" not in bases
    assert "moss-image" in bases


@pytest.mark.parametrize("model_id", ["flux3-klein", "qwen-image-21"])
def test_license_records_match_the_video_registry(model_id):
    from backend.services.model_license import entry_license
    assert entry_license(mmr.get_profile(model_id)) == entry_license(vmr.VIDEO_MODEL_REGISTRY[model_id])


def test_auto_with_nothing_chosen_is_unchanged(monkeypatch):
    monkeypatch.setattr(mmr, "_read_setting", lambda key, env, default: default)
    assert mmr.configured_stills_default() is None
    assert mmr.get_stills_model_setting() == mmr.DEFAULT_STILLS_MODEL == "zimage-turbo"


@pytest.mark.parametrize("model_id", NEW)
def test_a_saved_choice_is_kept(monkeypatch, model_id):
    saved = {}
    monkeypatch.setattr("backend.utils.settings_utils.save_setting", lambda k, v: saved.update({k: v}))
    assert mmr.set_stills_model_setting(model_id) == model_id
    assert saved[mmr.SETTING_STILLS_MODEL] == model_id


@pytest.mark.parametrize("installed", [True, False])
def test_the_picker_says_whether_a_comfyui_choice_is_installed(monkeypatch, installed):
    monkeypatch.setattr(vmr, "is_plan_installed", lambda model_id: installed)
    rows = {p["id"]: p for p in (mmr._with_installed(p) for p in mmr.list_profiles(role="stills_t2i"))}
    for model_id in NEW + ("ideogram4",):
        assert rows[model_id]["installed"] is installed
        assert rows[model_id]["install_id"] == model_id
    assert "installed" not in rows["zimage-turbo"]


def test_a_chosen_comfyui_model_that_is_not_installed_leaves_auto_to_the_card(monkeypatch):
    from backend.services.offline_image_generator import OfflineImageGenerator
    gen = OfflineImageGenerator.__new__(OfflineImageGenerator)
    gen.available_models = {"flux3-klein": "comfy:flux3-klein"}
    gen.comfy_only_models = {"flux3-klein"}
    monkeypatch.setattr(mmr, "configured_stills_default", lambda: "flux3-klein")
    monkeypatch.setattr(OfflineImageGenerator, "_is_model_downloaded", lambda self, mid: False)
    assert gen.configured_default_for_auto() is None
    monkeypatch.setattr(OfflineImageGenerator, "_is_model_downloaded", lambda self, mid: True)
    monkeypatch.setattr(OfflineImageGenerator, "_cuda_total_vram_gb", lambda self: 24.0)
    assert gen.configured_default_for_auto() == "flux3-klein"
