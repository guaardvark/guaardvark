"""Krea 2 LoRA verdicts and key rewrites, on key layouts seen in public Hub files."""

import torch

from backend.services.krea2_lora import krea2_lora_problem, normalize_krea2_lora_state_dict
from backend.services.zimage_lora_check import zimage_lora_problem


def test_loadable_layouts_pass():
    for keys in (
        # Diffusers (krea/Krea-2-LoRA-*)
        ["transformer.transformer_blocks.0.attn.to_q.lora_A.weight",
         "transformer.transformer_blocks.0.attn.to_q.lora_B.weight",
         "transformer.text_fusion.layerwise_blocks.1.ff.up.lora_A.weight"],
        # ai-toolkit / ComfyUI
        ["diffusion_model.blocks.3.attn.wq.lora_A.weight",
         "diffusion_model.txtfusion.refiner_blocks.0.mlp.gate.lora_B.weight"],
        # Krea reference trainer
        ["base_model.model.blocks.0.attn.gate.lora_A.weight",
         "base_model.model.tproj.1.lora_B.weight"],
        # kohya flattened with alphas
        ["lora_unet_blocks_0_attn_wq.lora_down.weight",
         "lora_unet_blocks_0_attn_wq.lora_up.weight",
         "lora_unet_blocks_0_attn_wq.alpha"],
        # bare Diffusers names with alphas
        ["transformer_blocks.0.attn.to_gate.lora_A.weight", "transformer_blocks.0.attn.to_gate.alpha",
         "time_mod_proj.lora_A.weight", "time_mod_proj.alpha"],
    ):
        assert krea2_lora_problem(keys) is None, keys


def test_unloadable_files_are_named():
    assert "LoKr" in krea2_lora_problem(["diffusion_model.blocks.0.attn.wq.lokr_w1"])
    assert "DoRA" in krea2_lora_problem(
        ["diffusion_model.blocks.0.attn.wq.lora_A.weight", "diffusion_model.blocks.0.attn.wq.magnitude"])
    assert "diff_b" in krea2_lora_problem(
        ["diffusion_model.blocks.0.attn.wq.lora_down.weight", "diffusion_model.first.diff_b"])
    assert "qknorm" in krea2_lora_problem(
        ["lora_unet_blocks_0_attn_wq.lora_down.weight", "lora_unet_blocks_0_attn_qknorm_qnorm.lora_down.weight"])
    assert "modulation" in krea2_lora_problem(
        ["diffusion_model.blocks.0.attn.wq.lora_A.weight", "diffusion_model.last.modulation.lin.lora_A.weight"])
    assert "not a LoRA" in krea2_lora_problem(["blocks.0.attn.wq.weight"])


def test_other_models_are_named():
    assert "FLUX" in krea2_lora_problem(["transformer.single_transformer_blocks.0.attn.to_q.lora_A.weight"])
    assert "Z-Image" in krea2_lora_problem(["diffusion_model.layers.0.attention.to_q.lora_A.weight"])
    assert "SDXL" in krea2_lora_problem(["lora_unet_down_blocks_0_attentions_0.lora_down.weight"])


def test_zimage_check_points_diffusers_krea_files_at_krea2():
    msg = zimage_lora_problem(["transformer.transformer_blocks.0.attn.to_gate.lora_A.weight"])
    assert "Krea 2" in msg and "Krea 2 as the family" in msg


def test_kohya_names_unflatten_and_alpha_folds():
    out = normalize_krea2_lora_state_dict({
        "lora_unet_txtfusion_layerwise_blocks_1_mlp_down.lora_down.weight": torch.ones(4, 8, dtype=torch.bfloat16),
        "lora_unet_txtfusion_layerwise_blocks_1_mlp_down.lora_up.weight": torch.ones(8, 4),
        "lora_unet_txtfusion_layerwise_blocks_1_mlp_down.alpha": torch.tensor(2.0),
        "lora_unet_last_linear.lora_down.weight": torch.ones(4, 8),
        "lora_unet_last_linear.lora_up.weight": torch.ones(8, 4),
    })
    a = out["diffusion_model.txtfusion.layerwise_blocks.1.mlp.down.lora_A.weight"]
    assert a.dtype == torch.bfloat16 and float(a[0, 0]) == 0.5
    assert "diffusion_model.txtfusion.layerwise_blocks.1.mlp.down.lora_B.weight" in out
    assert "diffusion_model.last.linear.lora_A.weight" in out
    assert not any(k.endswith(".alpha") for k in out)


def test_bare_diffusers_names_get_the_transformer_prefix():
    out = normalize_krea2_lora_state_dict({
        "time_mod_proj.lora_A.weight": torch.ones(2, 4),
        "time_mod_proj.lora_B.weight": torch.ones(4, 2),
        "transformer_blocks.0.attn.to_q.lora_A.weight": torch.ones(2, 4),
    })
    assert set(out) == {
        "transformer.time_mod_proj.lora_A.weight",
        "transformer.time_mod_proj.lora_B.weight",
        "transformer.transformer_blocks.0.attn.to_q.lora_A.weight",
    }


def test_loader_native_layouts_pass_through():
    sd = {"diffusion_model.blocks.0.attn.wq.lora_A.weight": torch.ones(2, 4)}
    assert normalize_krea2_lora_state_dict(sd).keys() == sd.keys()
