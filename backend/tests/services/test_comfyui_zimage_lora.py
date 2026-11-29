"""Z-Image LoRAs on the ComfyUI Z-Image graph (comfyui_zimage_lora).

ComfyUI applies a LoRA weight only under the module names its Z-Image key map
knows and skips the rest with a log line, so these pin which files load as they
are, which are renamed into a copy, and which are refused with the reason.

These read headers only; the files written to disk are in
test_comfyui_zimage_lora_files.py, which needs torch. Nothing here reaches
ComfyUI or a GPU.
"""
from __future__ import annotations

import json

from backend.services import comfyui_zimage_lora as z


def _header(*keys, rank=4, meta=None):
    h = {k: {"dtype": "F32", "shape": [] if k.endswith(".alpha") else [rank, 8]} for k in keys}
    if meta is not None:
        h["__metadata__"] = meta
    return h


def _pair(module, a="lora_A", b="lora_B"):
    return (f"{module}.{a}.weight", f"{module}.{b}.weight")


def test_our_trainers_diffusers_layout_loads_as_it_is():
    plan = z.plan_lora(_header(*_pair("transformer.layers.0.attention.to_q"),
                               *_pair("transformer.context_refiner.1.feed_forward.w2")))
    assert plan.problem is None and not plan.needs_copy


def test_comfyui_native_names_load_as_they_are():
    plan = z.plan_lora(_header(*_pair("lora_unet_layers_3_attention_qkv", "lora_down", "lora_up"),
                               "lora_unet_layers_3_attention_qkv.alpha",
                               *_pair("diffusion_model.layers.3.attention.out")))
    assert plan.problem is None and not plan.needs_copy


def test_kohya_split_names_are_renamed_with_their_alpha():
    plan = z.plan_lora(_header(*_pair("lora_unet_layers_0_attention_to_q", "lora_down", "lora_up"),
                               "lora_unet_layers_0_attention_to_q.alpha",
                               *_pair("lora_unet_noise_refiner_1_attention_to_out_0", "lora_down", "lora_up")))
    assert plan.problem is None
    assert plan.renames["lora_unet_layers_0_attention_to_q.alpha"] == \
        "diffusion_model.layers.0.attention.to_q.alpha"
    assert plan.renames["lora_unet_noise_refiner_1_attention_to_out_0.lora_up.weight"] == \
        "diffusion_model.noise_refiner.1.attention.to_out.0.lora_up.weight"


def test_peft_wrapper_and_transformer_prefixed_native_names_are_renamed():
    plan = z.plan_lora(_header(*_pair("base_model.model.layers.2.feed_forward.w1"),
                               *_pair("transformer.layers.2.attention.qkv")))
    assert plan.problem is None
    assert set(plan.renames.values()) == {
        "diffusion_model.layers.2.feed_forward.w1.lora_A.weight",
        "diffusion_model.layers.2.feed_forward.w1.lora_B.weight",
        "diffusion_model.layers.2.attention.qkv.lora_A.weight",
        "diffusion_model.layers.2.attention.qkv.lora_B.weight",
    }


def test_a_block_written_both_fused_and_split_keeps_only_the_split_copy():
    keys = []
    for proj in ("to.q", "to.k", "to.v", "qkv", "out", "to.out.0"):
        keys += _pair(f"layers.0.attention.{proj}", "lora.down", "lora.up")
    plan = z.plan_lora(_header(*keys))
    assert plan.problem is None
    assert sorted(plan.drops) == sorted(_pair("layers.0.attention.qkv", "lora.down", "lora.up")
                                        + _pair("layers.0.attention.out", "lora.down", "lora.up"))
    kept = set(plan.renames.values())
    assert "diffusion_model.layers.0.attention.to_q.lora.down.weight" in kept
    assert "diffusion_model.layers.0.attention.to_out.0.lora.up.weight" in kept


def test_a_lora_for_another_model_is_refused_saying_which():
    plan = z.plan_lora(_header(*_pair("transformer.single_transformer_blocks.0.attn.to_q")))
    assert plan.problem.startswith("None of its weights have anywhere to go")
    assert "FLUX" in plan.problem


def test_a_lora_comfyui_would_apply_in_part_is_refused():
    plan = z.plan_lora(_header(*_pair("diffusion_model.layers.0.attention.to_q"),
                               *_pair("diffusion_model.layers.0.mystery_proj")))
    assert plan.problem.startswith("2 of its 4 weights have nowhere to go")
    # The key names go to the log, not into the message the person reads.
    assert "mystery_proj" not in plan.problem
    assert plan.unplaced == list(_pair("diffusion_model.layers.0.mystery_proj"))


def test_the_context_refiner_has_no_adaln_to_land_on():
    plan = z.plan_lora(_header(*_pair("diffusion_model.context_refiner.0.adaLN_modulation.0")))
    assert plan.problem is not None


def test_text_encoder_weights_are_left_out_without_forcing_a_copy():
    plan = z.plan_lora(_header(*_pair("transformer.layers.0.attention.to_k"),
                               *_pair("lora_te_text_model_encoder_layers_0_mlp_fc1", "lora_down", "lora_up")))
    assert plan.problem is None and not plan.needs_copy
    assert len(plan.text_encoder) == 2
    only_te = z.plan_lora(_header(*_pair("lora_te_text_model_encoder_layers_0_mlp_fc1", "lora_down", "lora_up")))
    assert "text-encoder" in only_te.problem


def test_a_declared_lora_alpha_becomes_an_alpha_weight():
    meta = {"format": "pt", "lora_adapter_metadata": json.dumps(
        {"transformer.r": 4, "transformer.lora_alpha": 2,
         "transformer.alpha_pattern": {"layers.1.attention.to_v": 8}})}
    plan = z.plan_lora(_header(*_pair("transformer.layers.0.attention.to_q"),
                               *_pair("transformer.layers.1.attention.to_v"), meta=meta))
    assert plan.alphas == {"transformer.layers.0.attention.to_q.alpha": 2.0,
                           "transformer.layers.1.attention.to_v.alpha": 8.0}
    same = {"format": "pt", "lora_adapter_metadata": json.dumps({"r": 4, "lora_alpha": 4})}
    assert not z.plan_lora(_header(*_pair("transformer.layers.0.attention.to_q"), meta=same)).needs_copy


def test_the_same_weight_twice_is_refused_without_quoting_keys():
    plan = z.plan_lora(_header(*_pair("transformer.layers.0.feed_forward.w1"),
                               *_pair("diffusion_model.layers.0.feed_forward.w1")))
    assert plan.problem.startswith("It holds the same weight twice")
    assert "feed_forward" not in plan.problem and plan.duplicate is not None


# ── which LoRAs go to the Z-Image graph ──────────────────────────────────────

def _sidecar(tmp_path, name, base_model_id):
    lora = tmp_path / name
    lora.write_bytes(b"")
    lora.with_suffix(".json").write_text(json.dumps({"base_model_id": base_model_id}))
    return str(lora)


def test_the_generator_names_zimage_loras_only_under_the_flag(monkeypatch, tmp_path):
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator

    zimage = _sidecar(tmp_path, "z.safetensors", "zimage-turbo")
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", raising=False)
    assert ComfyUIImageGenerator._loras_on_zimage_graph("zimage", [zimage]) is False
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    assert ComfyUIImageGenerator._loras_on_zimage_graph("zimage", [zimage]) is True
    assert ComfyUIImageGenerator._loras_on_zimage_graph("zimage", []) is False


def test_the_loras_family_decides_before_the_model_name(monkeypatch, tmp_path):
    """_build_workflow moves SDXL and FLUX LoRAs off a Z-Image model and Z-Image
    LoRAs onto it, so the Z-Image file check follows the LoRAs, not the model."""
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator

    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    on_graph = ComfyUIImageGenerator._loras_on_zimage_graph
    sdxl = _sidecar(tmp_path, "xl.safetensors", "sdxl-legacy")
    flux = _sidecar(tmp_path, "fx.safetensors", "flux-dev")
    zimage = _sidecar(tmp_path, "z.safetensors", "zimage-turbo")
    assert on_graph("zimage", [sdxl]) is False
    assert on_graph("zimage", [flux]) is False
    assert on_graph("flux-dev", [zimage]) is True
    # Mixed bases cannot be read as one family; the model name decides.
    assert on_graph("zimage", [zimage, sdxl]) is True
    assert on_graph("sdxl", [zimage, sdxl]) is False
