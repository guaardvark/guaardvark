"""LTX-2.5 GGUF Q4_K_M beside the int8 entry (#534)."""
from backend.services import video_model_registry as reg
from backend.services.comfyui_video_generator import ComfyUIVideoGenerator

INT8 = "ltx25-distilled-int8"
GGUF = "ltx25-distilled-gguf"


def _gen():
    # Skip __init__ (it probes a live ComfyUI); the graph builders need only class state.
    return ComfyUIVideoGenerator.__new__(ComfyUIVideoGenerator)


def _t2v(model_key):
    return _gen()._create_ltx25_t2v_workflow(
        prompt="a dog barks at the sea", model_key=model_key, num_frames=121,
        width=768, height=512, seed=42, fps=24, audio_out=True,
    )


def _nodes(wf, class_type):
    return [n for n in wf.values() if isinstance(n, dict) and n.get("class_type") == class_type]


def test_gguf_entry_sits_beside_int8_and_shares_its_companions():
    video_ids = [k for k, v in reg.VIDEO_MODEL_REGISTRY.items() if v.get("type") == "ltx"]
    assert video_ids[video_ids.index(INT8) + 1] == GGUF
    gguf, int8 = reg.VIDEO_MODEL_REGISTRY[GGUF], reg.VIDEO_MODEL_REGISTRY[INT8]
    assert gguf["lower_ram_variant_of"] == INT8
    shared = {"ltx25-vae", "ltx25-audio-vae", "ltx25-spatial-upscaler"}
    assert shared <= set(gguf["requires"]) and shared <= set(int8["requires"])
    assert "ltx25-gemma4-gguf" in gguf["requires"]


def test_gguf_files_are_pinned_to_the_measured_bytes():
    for mid in (GGUF, "ltx25-gemma4-gguf"):
        for spec in reg.VIDEO_MODEL_REGISTRY[mid]["files"]:
            assert len(spec["revision"]) == 40
            assert len(spec["sha256"]) == 64


def test_the_gated_encoder_says_so_before_install():
    text = reg.VIDEO_MODEL_REGISTRY["ltx25-gemma4-gguf"]["description"]
    assert "Gated" in text and "elix3r/gemma4-12b-with-proj-ltx-2.5-GGUF" in text
    assert "gated" in reg.VIDEO_MODEL_REGISTRY[GGUF]["description"].lower()


def test_gguf_is_text_to_video_with_audio_and_carries_its_measurement():
    entry = reg.VIDEO_MODEL_REGISTRY[GGUF]
    assert entry["modes"] == ["t2v"]
    assert not reg.supports_first_frame_i2v(GGUF)
    assert entry["audio_out"] is True
    m = entry["measured"]
    assert m["card"] and m["seconds"] > 0 and m["ram_available_low_mb"] > 0


def test_loader_map_marks_gguf_and_names_the_gguf_files():
    m = reg.ltx_comfyui_map()
    assert m[GGUF]["loader"] == "gguf"
    assert m[GGUF]["unet"].endswith(".gguf") and m[GGUF]["clip"].endswith(".gguf")
    assert m[GGUF]["vae"] == m[INT8]["vae"]
    assert "loader" not in m[INT8]


def test_gguf_graph_loads_through_comfyui_gguf():
    wf = _t2v(GGUF)
    assert not _nodes(wf, "UNETLoader") and not _nodes(wf, "CLIPLoader")
    (unet,) = _nodes(wf, "UnetLoaderGGUF")
    (clip,) = _nodes(wf, "CLIPLoaderGGUF")
    assert unet["inputs"]["unet_name"] == "LTX-2.5-Distilled-Q4_K_M.gguf"
    assert clip["inputs"] == {"clip_name": "gemma4-12b-with-proj-ltx-2.5-Q4_K_M.gguf", "type": "ltxv"}


def test_int8_graph_is_unchanged():
    wf = _t2v(INT8)
    assert not _nodes(wf, "UnetLoaderGGUF") and not _nodes(wf, "CLIPLoaderGGUF")
    (unet,) = _nodes(wf, "UNETLoader")
    assert unet["inputs"]["unet_name"] == "ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors"


def test_gguf_is_suggested_only_below_the_int8_ram_need():
    need = reg.VIDEO_MODEL_REGISTRY[INT8]["min_system_ram_gb"]
    assert reg.lower_ram_variant_suggested(GGUF, need - 4)
    assert not reg.lower_ram_variant_suggested(GGUF, need)
    assert not reg.lower_ram_variant_suggested(GGUF, 0)  # RAM unknown: no suggestion
    assert not reg.lower_ram_variant_suggested(INT8, need - 4)


def test_a_32_gb_machine_is_not_called_short_for_int8():
    # psutil reads a 32 GB box as about 31.1-31.4 GiB.
    need = reg.VIDEO_MODEL_REGISTRY[INT8]["min_system_ram_gb"]
    assert need == 32
    for reported in (31.1, 31.4):
        assert not reg.short_on_ram(need, reported)
        assert not reg.lower_ram_variant_suggested(GGUF, reported)
    assert reg.short_on_ram(need, 27.3)
    assert not reg.short_on_ram(None, 27.3)


def test_model_listing_carries_the_suggestion_and_the_measurement(monkeypatch):
    from flask import Flask
    from backend.api import batch_video_generation_api as api

    monkeypatch.setattr(api, "_detected_total_vram_mb", lambda: 24 * 1024)
    monkeypatch.setattr(api, "_detected_total_ram_gb", lambda: 27.3)
    # Offer every entry, whatever ComfyUI version this machine runs.
    monkeypatch.setattr("backend.services.comfyui_version.offered", lambda model_id, ver: True)
    app = Flask(__name__)
    app.register_blueprint(api.batch_video_bp)
    data = app.test_client().get("/api/batch-video/models").get_json()["data"]
    rows = {m["id"]: m for m in data["models"]}
    assert data["total_ram_gb"] == 27.3
    assert rows[GGUF]["suggested_for_ram"] is True
    assert rows[GGUF]["lower_ram_variant_of"] == INT8
    assert rows[GGUF]["measured"]["seconds"] == 125
    assert rows[INT8]["suggested_for_ram"] is False
    assert rows[INT8]["short_on_ram"] is True
    assert rows[GGUF]["short_on_ram"] is False
    assert rows[INT8]["min_system_ram_gb"] > 27.3
