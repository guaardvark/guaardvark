"""Commercial-safe models: the licence records and the gates that read them.

With the switch off nothing is refused; with it on only a licence recorded as
a plain "yes" passes, and a refusal names the model and its licence. No
network, GPU or database: the switch is set through model_license's own
per-process cache.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from backend.services import model_license as ml

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def switch(monkeypatch):
    """Set the switch for this process without a database."""
    def _set(on: bool) -> None:
        monkeypatch.setattr(ml, "_seen", {"value": on, "at": time.monotonic() + 3600})
    _set(False)
    return _set


# ── the helper ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value, commercial", [
    ("Apache-2.0", "yes"),
    ("apache-2.0", "yes"),
    ("MIT", "yes"),
    ("creativeml-openrail-m", "yes"),
    ("cc-by-nc-4.0", "no"),
    ("cc-by-nc-sa-4.0", "no"),
    ("other", "unknown"),
    ("flux-1-dev-non-commercial-license", "unknown"),
    ("", "unknown"),
    (None, "unknown"),
    ({"name": "Some licence"}, "unknown"),
    ({"name": "Apache License 2.0", "spdx": "Apache-2.0"}, "yes"),
    ({"name": "X", "commercial": "conditional", "note": "a cap"}, "conditional"),
    ({"name": "X", "commercial": "maybe"}, "unknown"),
])
def test_license_record_never_guesses_yes(value, commercial):
    assert ml.license_record(value)["commercial"] == commercial


def test_a_note_is_the_condition_when_none_is_given():
    record = ml.license_record({"name": "X", "commercial": "conditional", "note": "a revenue cap"})
    assert record["condition"] == "a revenue cap"


def test_an_entry_without_a_license_key_is_unknown():
    assert ml.entry_license({"name": "A model"})["commercial"] == "unknown"
    assert not ml.is_commercially_usable({"name": "A model"})
    assert ml.is_commercially_usable({"license": ml.APACHE_2})


def test_off_refuses_nothing(switch):
    switch(False)
    for licence in (ml.FLUX_DEV_NON_COMMERCIAL, ml.STABILITY_COMMUNITY, None, "other"):
        assert ml.commercial_block_reason({"name": "M", "license": licence}) is None
        fields = ml.license_fields({"name": "M", "license": licence})
        assert fields["commercial_blocked"] is False
        assert fields["commercial_block_reason"] is None


def test_on_refuses_everything_but_yes_and_names_the_licence(switch):
    switch(True)
    assert ml.commercial_block_reason({"name": "M", "license": ml.APACHE_2}) is None

    no = ml.commercial_block_reason({"license": ml.FLUX_DEV_NON_COMMERCIAL}, "FLUX.1 [dev]")
    assert no == ("FLUX.1 [dev] uses a non-commercial licence (FLUX.1 [dev] Non-Commercial "
                  "License v1.1.1); Commercial-safe models is on in Settings.")

    conditional = ml.commercial_block_reason({"license": ml.STABILITY_COMMUNITY}, "SDXL Turbo")
    assert conditional.startswith("SDXL Turbo allows commercial use only under conditions "
                                  "(Stability AI Community License: ")
    assert "US$1,000,000" in conditional
    assert conditional.endswith("; Commercial-safe models is on in Settings.")

    unknown = ml.commercial_block_reason({"license": None}, "my-upload")
    assert "no licence on record" in unknown

    tagged = ml.commercial_block_reason({"license": "other"}, "org/repo")
    assert "not confirmed for commercial use (other)" in tagged


def test_first_block_reason_reports_the_first_refused_companion(switch):
    switch(True)
    pairs = [({"license": ml.MIT}, "A"), ({"license": ml.S_LAB_1}, "B"), ({"license": None}, "C")]
    assert ml.first_block_reason(pairs).startswith("B uses a non-commercial licence")
    switch(False)
    assert ml.first_block_reason(pairs) is None


def test_the_environment_turns_it_on_when_no_row_exists(monkeypatch):
    from backend import celery_beat_gates

    monkeypatch.setattr(celery_beat_gates, "_read_setting", lambda key, default=None, table="settings": None)
    monkeypatch.setattr(ml, "_seen", {"value": None, "at": 0.0})
    monkeypatch.delenv(ml.ENV_VAR, raising=False)
    assert ml.commercial_safe_enabled() is False

    monkeypatch.setattr(ml, "_seen", {"value": None, "at": 0.0})
    monkeypatch.setenv(ml.ENV_VAR, "true")
    assert ml.commercial_safe_enabled() is True


def test_a_stored_row_wins_over_the_environment(monkeypatch):
    from backend import celery_beat_gates

    monkeypatch.setattr(celery_beat_gates, "_read_setting", lambda key, default=None, table="settings": "false")
    monkeypatch.setattr(ml, "_seen", {"value": None, "at": 0.0})
    monkeypatch.setenv(ml.ENV_VAR, "true")
    assert ml.commercial_safe_enabled() is False


# ── every table carries a record ──────────────────────────────────────────

def test_every_video_registry_entry_has_a_record():
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY

    for model_id, entry in VIDEO_MODEL_REGISTRY.items():
        if entry.get("user"):
            continue
        licence = entry.get("license")
        assert isinstance(licence, dict) and licence.get("name"), model_id
        assert licence.get("commercial") in ml.COMMERCIAL_VALUES, model_id
        if licence["commercial"] in ("no", "conditional"):
            assert licence.get("condition") or licence.get("note"), model_id


@pytest.mark.parametrize("model_id, commercial", [
    ("wan22-14b", "yes"),
    ("flux-schnell", "yes"),
    ("flux-dev", "no"),
    ("flux-kontext-dev", "no"),
    ("qwen-image-21", "no"),
    ("codeformer", "no"),
    ("pulid-antelopev2", "no"),
    ("minimax-h3-int8", "conditional"),
    ("minimax-music3-int8", "conditional"),
    ("ltx23-distilled-fp8", "conditional"),
    ("hunyuan-t2v", "conditional"),
    ("cogvideox-5b", "conditional"),
    ("flux3-klein", "conditional"),
])
def test_video_registry_records(model_id, commercial):
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY

    assert ml.entry_license(VIDEO_MODEL_REGISTRY[model_id])["commercial"] == commercial


def test_every_other_table_has_a_record():
    from backend.api.voice_api import PIPER_VOICES, WHISPER_MODELS
    from backend.services import audio_foundry_models as afm
    from backend.services.media_model_registry import MEDIA_MODEL_REGISTRY
    from backend.services.training_base_models import BASE_MODELS
    from backend.utils.docling_loader import PDF_MODELS

    for entry in afm.AUDIO_FOUNDRY_MODELS:
        assert ml.entry_license(afm.license_entry(entry))["commercial"] != "unknown", entry["id"]
    for table in (PIPER_VOICES, WHISPER_MODELS, MEDIA_MODEL_REGISTRY):
        for key, entry in table.items():
            assert ml.entry_license(entry)["commercial"] != "unknown", key
    for entry in list(BASE_MODELS) + list(PDF_MODELS):
        assert ml.entry_license(entry)["commercial"] == "yes", entry
    assert ml.entry_license(PIPER_VOICES["lessac"])["commercial"] == "no"
    assert ml.entry_license(PIPER_VOICES["ryan"])["commercial"] == "no"
    assert ml.entry_license(PIPER_VOICES["libritts"])["commercial"] == "yes"


def test_every_ollama_catalog_entry_has_curated_terms():
    from backend.services import ollama_model_catalog as omc

    catalog = json.loads((ROOT / "backend" / "services" / "ollama_catalog.json").read_text())
    for entry in catalog["models"]:
        terms = entry.get("license_terms") or {}
        assert terms.get("commercial") in ml.COMMERCIAL_VALUES, entry["name"]
        assert terms.get("checked"), entry["name"]
        record = ml.entry_license(omc.license_entry(entry["name"]))
        assert record["commercial"] == terms["commercial"]
        assert record["name"], entry["name"]
    assert ml.entry_license(omc.license_entry("lfm3:1.7b"))["commercial"] == "conditional"
    # A name outside the catalog carries no licence.
    assert ml.entry_license(omc.license_entry("someone/thing:latest"))["commercial"] == "unknown"


def test_the_upscaler_table_has_records():
    source = (ROOT / "plugins" / "upscaling" / "service" / "model_manager.py").read_text()
    start = source.index("_BSD_3 = {")
    end = source.index("# The largest measured figure above")
    namespace: dict = {}
    exec("from typing import Any, Dict, List\n" + source[start:end], namespace)  # noqa: S102 - the table only
    by_name = {e["name"]: e["license"] for e in namespace["MODEL_REGISTRY"]}
    assert all(lic["commercial"] in ml.COMMERCIAL_VALUES for lic in by_name.values())
    assert by_name["4x_foolhardy_Remacri"]["commercial"] == "no"
    assert by_name["4x-UltraSharp"]["commercial"] == "no"
    assert by_name["RealESRGAN_x4plus"]["commercial"] == "yes"


# ── video registry gates ──────────────────────────────────────────────────

def test_a_blocked_companion_blocks_the_model_that_requires_it(switch):
    from backend.services import video_model_registry as vmr

    switch(False)
    assert vmr.commercial_block_reason("pulid-flux") is None
    switch(True)
    reason = vmr.commercial_block_reason("pulid-flux")
    assert reason.startswith(f"{vmr.VIDEO_MODEL_REGISTRY['pulid-flux']['name']} needs ")
    assert "non-commercial licence" in reason
    assert vmr.commercial_block_reason("wan22-14b") is None
    assert vmr.commercial_block_reason("qwen-image-edit") is None
    assert vmr.license_fields("flux-dev")["commercial_blocked"] is True
    assert vmr.license_fields("wan22-14b")["commercial_blocked"] is False


def test_preflight_refuses_with_the_licence_kind(switch):
    from backend.services import video_model_registry as vmr
    from backend.services.job_types import RenderErrorKind, describe_failure

    switch(True)
    ready, err = vmr.preflight_video_model("minimax-h3-int8")
    assert ready is False
    assert err.kind == RenderErrorKind.LICENSE_NOT_COMMERCIAL
    assert "MiniMax H3 Community License" in err
    assert describe_failure(err.kind, err)["retryable"] is False


def test_download_backstop_raises_before_any_network_call(switch, tmp_path):
    from backend.services import video_model_registry as vmr

    switch(True)
    with pytest.raises(ml.CommercialLicenseBlocked):
        vmr.download_entry_files(vmr.VIDEO_MODEL_REGISTRY["flux-dev"], tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_graph_check_matches_loader_files_to_registry_entries(switch):
    from backend.services import video_model_registry as vmr

    dev = {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux1-dev.safetensors"}}}
    schnell = {
        "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": "flux1-schnell-Q8_0.gguf"}},
        "2": {"class_type": "DualCLIPLoader", "inputs": {"clip_name1": "clip_l.safetensors", "type": "flux"}},
        "3": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "steps": 8}},
    }
    by_hand = {"1": {"inputs": {"ckpt_name": "something-i-dropped-in.safetensors"}}}
    restore = {"1": {"class_type": "FaceRestoreModelLoader", "inputs": {"model_name": "codeformer.pth"}}}

    switch(False)
    assert vmr.graph_block_reason(dev) is None
    switch(True)
    assert "FLUX.1 [dev] Non-Commercial License" in vmr.graph_block_reason(dev)
    assert "S-Lab License" in vmr.graph_block_reason(restore)
    # clip_l.safetensors is installed by a permissive entry as well as a restricted one.
    assert vmr.graph_block_reason(schnell) is None
    assert vmr.graph_block_reason(by_hand) is None


def test_listed_license_notice_is_unchanged_for_rows_that_had_one():
    from backend.services import video_model_registry as vmr

    reg = vmr.VIDEO_MODEL_REGISTRY
    assert vmr.license_notice(reg["minimax-h3-int8"])["attribution"] == "MiniMax H3"
    assert vmr.license_notice(reg["pan2-int8"])["name"] == "Apache License 2.0"
    # Entries that never showed a licence in the pickers still show none.
    assert vmr.license_notice(reg["wan22-14b"]) is None
    assert vmr.license_notice(reg["flux-dev"]) is None
    assert vmr.license_notice({"license": "apache-2.0"}) is None


# ── other gates ───────────────────────────────────────────────────────────

def test_audio_models(switch):
    from backend.services import audio_foundry_models as afm

    switch(False)
    assert afm.commercial_block_reason("stable-audio-open") is None
    assert afm.generation_block_reason("fx") is None
    switch(True)
    assert "Stability AI Community License" in afm.commercial_block_reason("stable-audio-open")
    assert "Stability AI Community License" in afm.commercial_block_reason("stable-audio-3-medium")
    for model_id in ("chatterbox", "kokoro", "ace-step", "ace-step-1.5", "ace-step-1.5-xl"):
        assert afm.commercial_block_reason(model_id) is None, model_id
    assert afm.generation_block_reason("music") is None
    assert afm.generation_block_reason("voice") is None
    assert afm.generation_block_reason("fx") is not None
    payload, status = afm.start_download("stable-audio-open")
    assert status == 409 and payload["error_kind"] == "license_not_commercial"


def test_listed_audio_license_strings_are_unchanged():
    from backend.services import audio_foundry_models as afm

    shown = {e["id"]: afm.license_info(e)["name"] for e in afm.AUDIO_FOUNDRY_MODELS}
    assert shown["ace-step"] == "Apache-2.0"
    assert shown["ace-step-1.5"] == "MIT"
    assert shown["stable-audio-3-medium"] == "Stability AI Community License"
    # These rows printed no licence before the records were added.
    assert shown["chatterbox"] is None
    assert shown["kokoro"] is None
    assert shown["stable-audio-open"] is None


def test_training_bases(switch):
    from backend.services import media_model_registry as mmr

    switch(True)
    with pytest.raises(ValueError, match="non-commercial licence"):
        mmr.assert_train_ready(mmr.FLUX_DEV)
    assert mmr.assert_train_ready(mmr.ZIMAGE_TURBO)["id"] == mmr.ZIMAGE_TURBO


def test_piper_voices(switch):
    from backend.api import voice_api

    switch(False)
    assert voice_api.piper_block_reason("lessac") is None
    switch(True)
    assert voice_api.piper_block_reason("libritts") is None
    assert "non-commercial licence" in voice_api.piper_block_reason("lessac")
    assert "non-commercial licence" in voice_api.piper_file_block_reason("en_US-ryan-high.onnx")
    assert voice_api.piper_file_block_reason("a-voice-i-added.onnx") is None
    assert voice_api.whisper_block_reason("tiny.en") is None


def test_ollama_pull_and_switch_reasons(switch):
    from backend.services import ollama_model_catalog as omc

    switch(False)
    assert omc.commercial_block_reason("lfm3:1.7b") is None
    switch(True)
    assert "LFM Open License" in omc.commercial_block_reason("lfm3:1.7b")
    assert omc.commercial_block_reason("qwen3.5:4b") is None
    assert omc.commercial_block_reason("glm-ocr") is None
    assert "no licence on record" in omc.commercial_block_reason("hf.co/someone/model:Q4_K_M")


def test_upscale_requests(switch):
    from backend.services import upscaling_license as ul

    nc = {"name": "CC BY-NC-SA 4.0", "commercial": "no"}
    bsd = {"name": "BSD 3-Clause License", "commercial": "yes"}
    models = {
        "downloaded": [{"name": "Remacri", "license": nc}, {"name": "RealESRGAN", "license": bsd},
                       {"name": "dropped-in"}],
        "available": [{"name": "UltraSharp", "license": nc}],
        "default_model": "Remacri",
        "request_default": "Remacri",
        "face_enhance": {"name": "GFPGANv1.4", "licenses": [{"name": "G", "commercial": "unknown"}, bsd]},
    }
    switch(False)
    payload = {}
    assert ul.request_block_reason(models, payload) is None and payload == {}

    switch(True)
    # No model named: the refused default gives way to an installed usable one.
    payload = {}
    assert ul.request_block_reason(models, payload) is None
    assert payload == {"model": "RealESRGAN"}
    # A named model is refused, never replaced.
    payload = {"model": "Remacri"}
    assert "non-commercial licence" in ul.request_block_reason(models, payload)
    assert payload == {"model": "Remacri"}
    assert "no licence on record" in ul.request_block_reason(models, {"model": "dropped-in"})
    assert "Face Enhancement" in ul.request_block_reason(models, {"model": "RealESRGAN", "face_enhance": "true"})
    assert ul.install_block_reason(models, "UltraSharp") is not None
    assert ul.install_block_reason(models, "GFPGANv1.4") is not None
    rows = ul.with_license_fields(models)
    assert [r["commercial_blocked"] for r in rows["downloaded"]] == [True, False, True]
    assert rows["face_enhance"]["commercial_blocked"] is True
    # Nothing usable installed: the refusal, not a silent run.
    only_nc = {**models, "downloaded": models["downloaded"][:1]}
    assert ul.request_block_reason(only_nc, {}) is not None


def test_card_license_of_a_repo_being_added(switch):
    switch(True)
    assert ml.card_license_fields("apache-2.0", "org/repo")["commercial_blocked"] is False
    assert ml.card_license_fields("cc-by-nc-4.0", "org/repo")["commercial_blocked"] is True
    assert ml.card_license_fields(None, "org/repo")["commercial_blocked"] is True
    assert ml.card_license_fields("other", "org/repo")["commercial_blocked"] is True
    switch(False)
    assert ml.card_license_fields(None, "org/repo")["commercial_blocked"] is False


def test_image_generator_lookups(switch):
    """The image generator's lookups, on an object that holds only its tables."""
    from backend.services.offline_image_generator import OfflineImageGenerator

    gen = object.__new__(OfflineImageGenerator)
    gen.available_models = {
        "zimage-turbo": "Tongyi-MAI/Z-Image-Turbo", "sdxl-turbo": "stabilityai/sdxl-turbo",
        "flux-dev": "comfy:flux-dev", "comfyui": "comfy:comfyui", "user-lora": "user:user-lora",
    }
    gen.model_meta = {
        "zimage-turbo": {"label": "Z-Image Turbo", "license": ml.APACHE_2},
        "sdxl-turbo": {"label": "SDXL Turbo", "license": ml.STABILITY_COMMUNITY},
        "flux-dev": {"label": "FLUX.1 Dev"},
        "user-lora": {"label": "My LoRA"},
    }
    gen.user_entries = {"user-lora": {"name": "My LoRA", "license": "cc-by-nc-4.0"}}

    switch(False)
    assert all(gen.commercial_block_reason(k) is None for k in gen.available_models)
    switch(True)
    assert gen.commercial_block_reason("zimage-turbo") is None
    assert gen.commercial_block_reason("auto") is None
    assert gen.commercial_block_reason("comfyui") is None
    assert "Stability AI Community License" in gen.commercial_block_reason("sdxl-turbo")
    assert "FLUX.1 [dev] Non-Commercial License" in gen.commercial_block_reason("flux-dev")
    assert "non-commercial licence" in gen.commercial_block_reason("user-lora")
    refusal = gen.license_refusal("sdxl-turbo")
    assert refusal.kind == "license_not_commercial"
    assert gen.license_refusal("zimage-turbo") is None
    assert gen._catalog_key_for("stabilityai/sdxl-turbo") == "sdxl-turbo"
