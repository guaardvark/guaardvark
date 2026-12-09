"""Commercial-safe models: the license records and the gates that read them.

With the switch off nothing is refused. With it on a "yes" license passes, a
"no" license is refused, and a "conditional" or "unknown" one is refused
until that license is acknowledged; a refusal names the model and its
license. No network, GPU or database: the switch and the acknowledgements
are set through model_license's own per-process cache.
"""

from __future__ import annotations

import ast
import json
import time
from pathlib import Path

import pytest

from backend.services import model_license as ml

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def switch(monkeypatch):
    """Set the switch for this process without a database."""
    def _set(on: bool, acks: dict | None = None) -> None:
        monkeypatch.setattr(ml, "_seen", {"value": on, "at": time.monotonic() + 3600,
                                          "acks": dict(acks or {})})
    _set(False)
    return _set


def _upscaler_licences() -> dict:
    """{model name: license record} read from the plugin's model table without
    importing or running the module (it loads torch)."""
    tree = ast.parse((ROOT / "plugins" / "upscaling" / "service" / "model_manager.py").read_text())
    shared: dict = {}
    registry = None
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else (
            [node.target] if isinstance(node, ast.AnnAssign) else [])
        for target in targets:
            if not isinstance(target, ast.Name) or node.value is None:
                continue
            if target.id == "MODEL_REGISTRY":
                registry = node.value
            elif isinstance(node.value, ast.Dict):
                try:
                    shared[target.id] = ast.literal_eval(node.value)
                except ValueError:
                    pass
    assert isinstance(registry, ast.List), "MODEL_REGISTRY is no longer a list literal"
    licences = {}
    for element in registry.elts:
        fields = {ast.literal_eval(k): v for k, v in zip(element.keys, element.values)}
        value = fields["license"]
        licences[ast.literal_eval(fields["name"])] = (
            shared[value.id] if isinstance(value, ast.Name) else ast.literal_eval(value))
    return licences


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
    ({"name": "Some license"}, "unknown"),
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
    assert no == ("FLUX.1 [dev] uses a non-commercial license (FLUX.1 [dev] Non-Commercial "
                  "License v1.1.1); Commercial-safe models is on in Settings.")

    conditional = ml.commercial_block_reason({"license": ml.STABILITY_COMMUNITY}, "SDXL Turbo")
    assert conditional.startswith("SDXL Turbo allows commercial use only under conditions "
                                  "(Stability AI Community License: ")
    assert "US$1,000,000" in conditional
    assert conditional.endswith("; Commercial-safe models is on in Settings. "
                                "Confirm you meet the conditions on the model's row to use it.")

    unknown = ml.commercial_block_reason({"license": None}, "my-upload")
    assert "no license on record" in unknown

    tagged = ml.commercial_block_reason({"license": "other"}, "org/repo")
    assert "not confirmed for commercial use (other)" in tagged


def test_first_block_reason_reports_the_first_refused_companion(switch):
    switch(True)
    pairs = [({"license": ml.MIT}, "A"), ({"license": ml.S_LAB_1}, "B"), ({"license": None}, "C")]
    assert ml.first_block_reason(pairs).startswith("B uses a non-commercial license")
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
    # A name outside the catalog carries no license.
    assert ml.entry_license(omc.license_entry("someone/thing:latest"))["commercial"] == "unknown"


def test_the_upscaler_table_has_records():
    by_name = _upscaler_licences()
    assert len(by_name) >= 9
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
    assert "non-commercial license" in reason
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
    # Entries that never showed a license in the pickers still show none.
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
    # These rows printed no license before the records were added.
    assert shown["chatterbox"] is None
    assert shown["kokoro"] is None
    assert shown["stable-audio-open"] is None


def test_training_bases(switch):
    from backend.services import media_model_registry as mmr

    switch(True)
    with pytest.raises(ValueError, match="non-commercial license"):
        mmr.assert_train_ready(mmr.FLUX_DEV)
    assert mmr.assert_train_ready(mmr.ZIMAGE_TURBO)["id"] == mmr.ZIMAGE_TURBO


def test_piper_voices(switch):
    from backend.api import voice_api

    switch(False)
    assert voice_api.piper_block_reason("lessac") is None
    switch(True)
    assert voice_api.piper_block_reason("libritts") is None
    assert "non-commercial license" in voice_api.piper_block_reason("lessac")
    assert "non-commercial license" in voice_api.piper_file_block_reason("en_US-ryan-high.onnx")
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
    assert "no license on record" in omc.commercial_block_reason("hf.co/someone/model:Q4_K_M")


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
    assert "non-commercial license" in ul.request_block_reason(models, payload)
    assert payload == {"model": "Remacri"}
    assert "no license on record" in ul.request_block_reason(models, {"model": "dropped-in"})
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
    assert "non-commercial license" in gen.commercial_block_reason("user-lora")
    refusal = gen.license_refusal("sdxl-turbo")
    assert refusal.kind == "license_not_commercial"
    assert gen.license_refusal("zimage-turbo") is None
    assert gen._catalog_key_for("stabilityai/sdxl-turbo") == "sdxl-turbo"


# ── acknowledging a license ───────────────────────────────────────────────

def test_a_refusal_says_what_can_be_acknowledged(switch):
    switch(True)
    conditional = ml.commercial_block_reason({"license": ml.STABILITY_COMMUNITY}, "SDXL Turbo")
    assert conditional.ack == {
        "key": "stability-ai-community-license",
        "kind": "conditional",
        "name": "Stability AI Community License",
        "condition": ml.STABILITY_COMMUNITY["condition"],
        "url": ml.STABILITY_COMMUNITY["url"],
    }
    unknown = ml.commercial_block_reason({"license": None, "hf_repo": "Org/Repo"}, "Org/Repo")
    assert unknown.ack["kind"] == "unknown" and unknown.ack["key"] == "unknown:org-repo"
    assert "checked its license" in unknown
    # A non-commercial license offers nothing to acknowledge.
    no = ml.commercial_block_reason({"license": ml.FLUX_DEV_NON_COMMERCIAL}, "FLUX.1 [dev]")
    assert no.ack is None
    assert ml.license_fields({"license": ml.FLUX_DEV_NON_COMMERCIAL}, "F")["commercial_ack"] is None
    assert ml.license_fields({"license": ml.APACHE_2}, "A")["commercial_ack"] is None


def test_off_offers_nothing_to_acknowledge(switch):
    switch(False)
    fields = ml.license_fields({"license": ml.STABILITY_COMMUNITY}, "SDXL Turbo")
    assert fields["commercial_blocked"] is False and fields["commercial_ack"] is None


def test_one_acknowledgement_covers_every_model_under_the_licence(switch):
    from backend.services import video_model_registry as vmr

    h3 = [m for m, e in vmr.VIDEO_MODEL_REGISTRY.items() if e.get("license") is vmr.H3_LICENSE]
    assert len(h3) > 5
    switch(True)
    key = vmr.license_fields("minimax-h3-int8")["commercial_ack"]["key"]
    assert key == ml.license_key(ml.license_record(vmr.H3_LICENSE))
    assert all(vmr.commercial_block_reason(m) for m in h3)

    switch(True, {key: {"name": "MiniMax H3 Community License", "kind": "conditional"}})
    assert not any(vmr.commercial_block_reason(m) for m in h3)
    ready_reason = vmr.license_fields("minimax-h3-int8")
    assert ready_reason["commercial_blocked"] is False and ready_reason["commercial_ack"] is None
    graph = {"1": {"inputs": {"unet_name": vmr.VIDEO_MODEL_REGISTRY["minimax-h3-int8"]["check_files"][0]}}}
    assert vmr.graph_block_reason(graph) is None
    # Another license, and a non-commercial one, are untouched.
    assert vmr.commercial_block_reason("minimax-music3-int8")
    assert vmr.commercial_block_reason("flux-dev")


def test_an_acknowledgement_never_lifts_a_non_commercial_licence(switch):
    key = ml.license_key(ml.FLUX_DEV_NON_COMMERCIAL)
    switch(True, {key: {"name": "x", "kind": "conditional"}})
    assert ml.commercial_block_reason({"license": ml.FLUX_DEV_NON_COMMERCIAL}, "FLUX.1 [dev]")


def test_an_unknown_licence_is_acknowledged_per_model(switch):
    switch(True, {"unknown:org-repo": {"name": "Org/Repo", "kind": "unknown"}})
    assert ml.card_license_fields(None, "Org/Repo")["commercial_blocked"] is False
    assert ml.card_license_fields(None, "Other/Repo")["commercial_blocked"] is True
    assert ml.card_license_fields("other", "Org/Repo")["commercial_ack"]["key"] == "unknown:other:org-repo"
    assert ml.card_license_fields("cc-by-nc-4.0", "Org/Repo")["commercial_ack"] is None


@pytest.fixture
def install(monkeypatch):
    """A settings store and one model table, standing in for the database and
    for every registry model_license reads. Returns (rows, table)."""
    from backend import celery_beat_gates
    from backend.utils import settings_utils

    rows = {ml.SETTING_KEY: "true"}
    table = [
        ({"license": ml.KREA2_COMMUNITY}, "Krea 2 Turbo"),
        ({"license": ml.KREA2_COMMUNITY}, "Krea 2 Raw"),
        ({"license": ml.FLUX_DEV_NON_COMMERCIAL}, "FLUX.1 [dev]"),
        ({"license": ml.APACHE_2}, "Z-Image Turbo"),
        ({"license": None, "hf_repo": "Org/Repo"}, "My LoRA"),
    ]
    monkeypatch.setattr(settings_utils, "save_setting", lambda key, value: rows.__setitem__(key, value))
    monkeypatch.setattr(celery_beat_gates, "_read_setting",
                        lambda key, default=None, table="settings": rows.get(key, default))
    monkeypatch.setattr(ml, "_read_row", lambda key: rows.get(key))
    monkeypatch.setattr(ml, "_seen", {"value": None, "at": 0.0, "acks": {}})
    monkeypatch.setattr(ml, "_index", {"keys": None, "at": 0.0, "complete": False})
    monkeypatch.setattr(ml, "LICENSE_SOURCES", ("the-only-table",))
    monkeypatch.setattr(ml, "_source_entries", lambda module_name: iter(list(table)))
    return rows, table


KREA_KEY = "krea-2-community-license-v1"


def test_the_index_lists_only_licences_that_can_be_acknowledged(install):
    index = ml.acknowledgeable(fresh=True)
    assert sorted(index) == [KREA_KEY, "unknown:org-repo"]
    assert index[KREA_KEY]["models"] == ["Krea 2 Turbo", "Krea 2 Raw"]
    assert index[KREA_KEY]["kind"] == "conditional"
    # An unknown license is shown by the model's name.
    assert index["unknown:org-repo"]["name"] == "My LoRA"


def test_the_index_reads_the_same_tables_the_gates_do():
    """Every source module exists and offers license_entries()."""
    import importlib.util

    for module_name in ml.LICENSE_SOURCES:
        path = ROOT / (module_name.replace(".", "/") + ".py")
        assert path.is_file(), module_name
        tree = ast.parse(path.read_text())
        assert any(isinstance(n, ast.FunctionDef) and n.name == "license_entries" for n in tree.body), module_name
    assert importlib.util.find_spec("backend.services.model_license") is not None


def test_acknowledge_stores_the_installs_own_record(install):
    rows, _table = install
    entry = {"license": ml.KREA2_COMMUNITY}
    assert ml.commercial_block_reason(entry, "Krea 2 Turbo").ack["key"] == KREA_KEY

    listed = ml.acknowledge(KREA_KEY)
    stored = json.loads(rows[ml.ACK_SETTING_KEY])[KREA_KEY]
    assert stored["name"] == "Krea 2 Community License v1"
    assert stored["kind"] == "conditional"
    assert stored["condition"] == ml.KREA2_COMMUNITY["condition"]
    assert stored["url"] == ml.KREA2_COMMUNITY["url"]
    assert listed[KREA_KEY]["name"] == "Krea 2 Community License v1"
    # This process sees it at once; another one reads the row after its cache window.
    assert ml.commercial_block_reason(entry, "Krea 2 Turbo") is None
    ml.forget_cached_setting()
    assert ml.commercial_block_reason(entry, "Krea 2 Raw") is None

    assert ml.revoke(KREA_KEY) == {}
    assert ml.commercial_block_reason(entry, "Krea 2 Turbo") is not None


def test_acknowledge_takes_nothing_but_the_key():
    import inspect

    assert list(inspect.signature(ml.acknowledge).parameters) == ["key"]


@pytest.mark.parametrize("key", ["a-licence-nobody-wrote", "unknown:some-other-repo", "", None, 7, {"key": KREA_KEY}])
def test_a_key_no_model_carries_is_rejected(install, key):
    rows, _table = install
    with pytest.raises(ml.NotAcknowledgeable, match="No model on this install carries that license"):
        ml.acknowledge(key)
    assert ml.ACK_SETTING_KEY not in rows


def test_a_non_commercial_licence_key_is_rejected(install):
    rows, _table = install
    key = ml.license_key(ml.FLUX_DEV_NON_COMMERCIAL)
    with pytest.raises(ml.NotAcknowledgeable, match="does not allow commercial use"):
        ml.acknowledge(key)
    assert ml.ACK_SETTING_KEY not in rows
    assert ml.commercial_block_reason({"license": ml.FLUX_DEV_NON_COMMERCIAL}, "FLUX.1 [dev]")


def test_a_stale_stored_acknowledgement_is_dropped(install):
    rows, table = install
    flux_key = ml.license_key(ml.FLUX_DEV_NON_COMMERCIAL)
    rows[ml.ACK_SETTING_KEY] = json.dumps({
        KREA_KEY: {"name": "a name the server never wrote", "kind": "unknown", "at": "2026-12-01T00:00:00+00:00"},
        flux_key: {"name": "FLUX.1 [dev]", "kind": "conditional"},
        "unknown:a-model-since-removed": {"name": "Gone", "kind": "unknown"},
        "not-an-object": "text",
    })
    listed = ml.acknowledged()
    assert sorted(listed) == [KREA_KEY]
    # What is shown is this install's record, not what the row says.
    assert listed[KREA_KEY]["name"] == "Krea 2 Community License v1"
    assert listed[KREA_KEY]["kind"] == "conditional"
    assert listed[KREA_KEY]["at"] == "2026-12-01T00:00:00+00:00"
    # The non-commercial model stays refused whatever the row holds.
    assert ml.commercial_block_reason({"license": ml.FLUX_DEV_NON_COMMERCIAL}, "FLUX.1 [dev]")
    # Every table was read, so the next write leaves the stale keys out.
    ml.acknowledge("unknown:org-repo")
    assert sorted(json.loads(rows[ml.ACK_SETTING_KEY])) == [KREA_KEY, "unknown:org-repo"]

    # A license reclassified as non-commercial takes its acknowledgement with it.
    table[:2] = [({"license": {**ml.KREA2_COMMUNITY, "commercial": "no"}}, "Krea 2 Turbo")]
    ml.forget_license_index()
    assert sorted(ml.acknowledged()) == ["unknown:org-repo"]
    assert ml.commercial_block_reason(table[0][0], "Krea 2 Turbo") is not None


def test_keys_of_a_table_that_cannot_be_read_are_kept(install, monkeypatch):
    rows, table = install
    rows[ml.ACK_SETTING_KEY] = json.dumps({"unknown:an-upscaler": {"name": "an-upscaler", "kind": "unknown"}})
    monkeypatch.setattr(ml, "LICENSE_SOURCES", ("the-only-table", "a-stopped-plugin"))

    def _entries(module_name):
        if module_name == "a-stopped-plugin":
            raise RuntimeError("not listing its models")
        return iter(list(table))

    monkeypatch.setattr(ml, "_source_entries", _entries)
    ml.acknowledge(KREA_KEY)
    assert sorted(json.loads(rows[ml.ACK_SETTING_KEY])) == [KREA_KEY, "unknown:an-upscaler"]
    # Not listed while its table is unreadable, and not lost.
    assert sorted(ml.acknowledged()) == [KREA_KEY]


def test_a_model_added_later_can_be_acknowledged(install):
    _rows, table = install
    ml.acknowledgeable(fresh=True)
    table.append(({"license": "other", "hf_repo": "New/Thing"}, "New thing"))
    ml.forget_license_index()
    assert "unknown:other:new-thing" in ml.acknowledge("unknown:other:new-thing")


def test_a_failure_record_carries_the_licence_to_acknowledge(switch):
    from backend.services import video_model_registry as vmr
    from backend.services.job_types import describe_failure

    switch(True)
    _ready, err = vmr.preflight_video_model("ltx23-distilled-fp8")
    record = describe_failure(err.kind, err)
    assert record["kind"] == "license_not_commercial"
    assert record["license"]["key"] == ml.license_key(ml.license_record(vmr.LTX2_LICENSE))
    _ready, err = vmr.preflight_video_model("flux-dev")
    assert "license" not in describe_failure(err.kind, err)
