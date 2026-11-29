"""Z-Image LoRAs on the ComfyUI Z-Image graph (comfyui_zimage_lora).

ComfyUI applies a LoRA weight only under the module names its Z-Image key map
knows and skips the rest with a log line, so these pin which files load as they
are, which are renamed into a copy, and which are refused with the reason.

Nothing here reaches ComfyUI or a GPU; files are small CPU tensors in tmp_path.
"""
from __future__ import annotations

import json

import pytest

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
    assert plan.problem.startswith("None of its weights land on Z-Image in ComfyUI")
    assert "FLUX" in plan.problem


def test_a_lora_comfyui_would_apply_in_part_is_refused():
    plan = z.plan_lora(_header(*_pair("diffusion_model.layers.0.attention.to_q"),
                               *_pair("diffusion_model.layers.0.mystery_proj")))
    assert plan.problem.startswith("2 of its 4 weights would not land")
    assert "mystery_proj" in plan.problem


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


# ── files on disk ────────────────────────────────────────────────────────────

torch = pytest.importorskip("torch")
safetensors_torch = pytest.importorskip("safetensors.torch")


def _write(path, keys, meta=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    tensors = {k: torch.tensor(4.0) if k.endswith(".alpha") else torch.ones(4, 8) for k in keys}
    safetensors_torch.save_file(tensors, str(path), metadata=meta or {"format": "pt"})
    return str(path)


def test_a_file_comfyui_reads_is_linked_by_its_own_name(tmp_path):
    loras = tmp_path / "loras"
    loras.mkdir()
    src = _write(tmp_path / "cast" / "Sage_v1.safetensors", _pair("transformer.layers.0.attention.to_q"))
    assert z.comfy_lora_name(src, loras) == "Sage_v1.safetensors"
    assert (loras / "Sage_v1.safetensors").resolve() == (tmp_path / "cast" / "Sage_v1.safetensors").resolve()


def test_two_loras_sharing_a_filename_never_load_as_each_other(tmp_path):
    loras = tmp_path / "loras"
    loras.mkdir()
    a = _write(tmp_path / "a" / "pytorch_lora_weights.safetensors", _pair("transformer.layers.0.attention.to_q"))
    b = _write(tmp_path / "b" / "pytorch_lora_weights.safetensors", _pair("transformer.layers.1.attention.to_q"))
    name_a, name_b = z.comfy_lora_name(a, loras), z.comfy_lora_name(b, loras)
    assert name_a == "pytorch_lora_weights.safetensors" and name_b != name_a
    assert (loras / name_b).resolve() == (tmp_path / "b" / "pytorch_lora_weights.safetensors").resolve()
    assert z.comfy_lora_name(b, loras) == name_b


def test_a_kohya_file_gets_a_renamed_copy_that_is_reused(tmp_path):
    loras = tmp_path / "loras"
    loras.mkdir()
    keys = list(_pair("lora_unet_layers_0_attention_to_q", "lora_down", "lora_up")) + \
        ["lora_unet_layers_0_attention_to_q.alpha"]
    src = _write(tmp_path / "hub" / "style.safetensors", keys)
    name = z.comfy_lora_name(src, loras)
    copy = loras / name
    assert name.startswith("style.comfyui-") and not copy.is_symlink()
    written = safetensors_torch.load_file(str(copy))
    assert set(written) == {"diffusion_model.layers.0.attention.to_q.lora_down.weight",
                            "diffusion_model.layers.0.attention.to_q.lora_up.weight",
                            "diffusion_model.layers.0.attention.to_q.alpha"}
    assert not z.plan_lora(z.read_header(copy)).needs_copy
    stamp = copy.stat().st_mtime_ns
    assert z.comfy_lora_name(src, loras) == name
    assert copy.stat().st_mtime_ns == stamp


def test_an_unplaceable_file_is_refused_as_an_invalid_request(tmp_path):
    from backend.services.job_types import RenderErrorKind, failure_kind

    src = _write(tmp_path / "flux.safetensors", _pair("transformer.single_transformer_blocks.0.attn.to_q"))
    with pytest.raises(RuntimeError) as err:
        z.comfy_lora_name(src, tmp_path)
    assert failure_kind(err.value.args[0]) == RenderErrorKind.INVALID_REQUEST
    assert "Can't use LoRA flux.safetensors on Z-Image in ComfyUI" in str(err.value)


def test_a_copy_with_nowhere_to_go_is_refused_saying_how_to_fix_it(tmp_path):
    src = _write(tmp_path / "style.safetensors", _pair("lora_unet_layers_0_attention_to_q", "lora_down", "lora_up"))
    with pytest.raises(RuntimeError, match="GUAARDVARK_COMFYUI_LORAS_DIR"):
        z.comfy_lora_name(src, None)


def test_the_generator_names_zimage_loras_only_under_the_flag(monkeypatch):
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator

    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", raising=False)
    assert ComfyUIImageGenerator._loras_on_zimage_graph("zimage", ["/x/a.safetensors"]) is False
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    assert ComfyUIImageGenerator._loras_on_zimage_graph("zimage", ["/x/a.safetensors"]) is True
    assert ComfyUIImageGenerator._loras_on_zimage_graph("zimage", []) is False
