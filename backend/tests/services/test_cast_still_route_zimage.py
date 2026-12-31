"""Cast still routing for Z-Image — the ComfyUI opt-in must reach the route.

``_resolve_cast_still_route`` drives both the generator build and the GPU session
in ``generate_samples``. Historically Z-Image always resolved to ``offline``, so
``GUAARDVARK_ZIMAGE_USE_COMFYUI=1`` never reached Cast sample generation (the
offline Diffusers path is CUDA-only). These tests pin the flag into the route.
"""
import pytest

try:
    from backend.services import media_model_registry as mmr
    from backend.tasks.character_generation_tasks import _resolve_cast_still_route
except Exception:  # pragma: no cover - import guard mirrors sibling tests
    pytest.skip("Backend modules not available", allow_module_level=True)


def _zimage_profile():
    return {
        "family": "zimage",
        "inference_engine": "offline",
        "offline_model_key": "zimage-turbo",
        "base_model_id": "zimage-turbo",
        "profile": {"id": "zimage-turbo", "family": "zimage", "vram_infer_mb": 11000},
    }


def test_cast_route_zimage_is_offline_by_default(monkeypatch):
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", raising=False)
    monkeypatch.setattr(mmr, "resolve_inference_for_loras", lambda paths: _zimage_profile())

    route = _resolve_cast_still_route(None, ["/tmp/does-not-matter.safetensors"])

    assert route["engine"] == "offline"
    assert route["family"] == "zimage"


def test_cast_route_zimage_uses_comfy_when_opted_in(monkeypatch):
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    monkeypatch.setattr(mmr, "resolve_inference_for_loras", lambda paths: _zimage_profile())

    route = _resolve_cast_still_route(None, ["/tmp/does-not-matter.safetensors"])

    assert route["engine"] == "comfy"
    assert route["comfy_model"] == "zimage"
    assert route["family"] == "zimage"


@pytest.mark.parametrize("sidecar_base, drawn_on", [("zimage-turbo", "zimage-turbo"), (None, "moss-image")])
def test_a_picture_follows_the_trained_file_not_the_next_training(tmp_path, sidecar_base, drawn_on):
    import json
    from types import SimpleNamespace
    from backend.services.character_still_pipeline import _cast_route

    lora = tmp_path / "Hero_v1.safetensors"
    if sidecar_base:
        lora.with_suffix(".json").write_text(json.dumps({"base_model_id": sidecar_base}))
    member = SimpleNamespace(lora_path=str(lora), training_settings_json={"base_model_id": "moss-image"})
    route, error = _cast_route([str(lora)], [member])
    assert error is None and route["base_model_id"] == drawn_on
    from backend.services.image_lora_choices import cast_family
    assert cast_family([member]) == {"zimage-turbo": "zimage", "moss-image": "moss-image"}[drawn_on]


def test_a_file_without_a_record_is_read_by_its_weight_names(tmp_path, monkeypatch):
    import json
    import struct
    from pathlib import Path
    from types import SimpleNamespace
    from backend.services import lora_library_paths
    from backend.services.cast_lora_selection import default_base
    from backend.services.character_still_pipeline import _cast_route
    from backend.services.image_lora_choices import cast_family

    monkeypatch.setattr(lora_library_paths, "library_lora_file", lambda p: Path(p))
    drawn = {}
    for name, key in (("sdxl", "lora_unet_down_blocks_1.lora_down.weight"),
                      ("moss", "diffusion_model.layers.0.proj.ffn_down.lora_A.weight")):
        header = json.dumps({key: {"dtype": "F32", "shape": [0], "data_offsets": [0, 0]}}).encode()
        lora = tmp_path / f"{name}.safetensors"
        lora.write_bytes(struct.pack("<Q", len(header)) + header)
        member = SimpleNamespace(lora_path=str(lora), training_settings_json={"base_model_id": "moss-image"})
        route, error = _cast_route([str(lora)], [member])
        drawn[name] = (error, route["base_model_id"], cast_family([member]), default_base(member, []))
    assert drawn == {"sdxl": (None, "sdxl-legacy", "sdxl", "sdxl-legacy"),
                     "moss": (None, "moss-image", "moss-image", "moss-image")}
