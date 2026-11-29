"""Plain-words verdicts on files offered as Z-Image LoRAs, from key names alone."""

import json
import struct

from backend.services.zimage_lora_check import (
    NOT_SAFETENSORS,
    lora_file_problem,
    plain_load_error,
    zimage_lora_problem,
)


def test_loadable_layouts_pass():
    for keys in (
        ["diffusion_model.layers.0.attention.to_q.lora_A.weight",
         "diffusion_model.layers.0.attention.to_q.lora_B.weight"],
        ["lora_unet_layers_3_attention_qkv.lora_down.weight",
         "lora_unet_layers_3_attention_qkv.lora_up.weight",
         "lora_unet_layers_3_attention_qkv.alpha"],
        ["transformer.base_model.model.context_refiner.1.feed_forward.w2.lora_A.weight"],
    ):
        assert zimage_lora_problem(keys) is None, keys


def test_lokr_and_loha_are_named():
    assert "LoKr" in zimage_lora_problem(
        ["diffusion_model.layers.0.attention.to_q.lokr_w1",
         "diffusion_model.layers.0.attention.to_q.alpha"])
    assert "LoHa" in zimage_lora_problem(["lora_unet_layers_0_attention_to_q.hada_w1_a"])


def test_full_checkpoint_is_not_a_lora():
    problem = zimage_lora_problem(
        ["conditioner.embedders.0.transformer.text_model.final_layer_norm.weight",
         "first_stage_model.decoder.conv_in.weight"])
    assert "no LoRA weights" in problem


def test_other_model_adapters_are_named():
    assert "FLUX" in zimage_lora_problem(["lora_unet_double_blocks_0_img_mlp_0.lora_down.weight"])
    assert "Qwen-Image" in zimage_lora_problem(
        ["transformer_blocks.0.img_mlp.net.0.proj.lora_A.weight"])
    assert "SDXL" in zimage_lora_problem(
        ["lora_unet_input_blocks_4_1_proj_in.lora_down.weight"])
    assert "Wan" in zimage_lora_problem(["diffusion_model.blocks.0.self_attn.q.lora_A.weight"])
    assert "Krea 2" in zimage_lora_problem(["diffusion_model.blocks.0.attn.wq.lora_A.weight"])


def test_local_header_read(tmp_path):
    header = json.dumps({
        "__metadata__": {"format": "pt"},
        "layers.0.attention.to_q.lokr_w1": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]},
    }).encode()
    path = tmp_path / "x.safetensors"
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"\0\0")
    assert "LoKr" in lora_file_problem(path)
    assert lora_file_problem(tmp_path / "x.ckpt") == NOT_SAFETENSORS


def test_plain_load_error_drops_the_key_list():
    err = ValueError(
        "`state_dict` should be empty at this point but has state_dict.keys()=dict_keys("
        + str([f"layers.{i}.attention.to_out.0.alpha" for i in range(30)]) + ")"
    )
    msg = plain_load_error(err)
    assert msg.startswith("30 of its weights have nowhere to go in Z-Image")
    assert "layers." not in msg


_MISMATCH = (
    "Error(s) in loading state_dict for ZImageTransformer2DModel:\n"
    "\tsize mismatch for context_refiner.0.attention.to_k.lora_A.cast_1.weight: copying a param "
    "with shape torch.Size([16, 3833]) from checkpoint, the shape in current model is "
    "torch.Size([16, 3840]).\n"
    "\tsize mismatch for context_refiner.0.attention.to_k.lora_B.cast_1.weight: copying a param "
    "with shape torch.Size([3833, 16]) from checkpoint, the shape in current model is "
    "torch.Size([3840, 16]).\n"
    "\tsize mismatch for layers.4.feed_forward.w1.lora_A.cast_1.weight: copying a param "
    "with shape torch.Size([16, 3833]) from checkpoint, the shape in current model is "
    "torch.Size([16, 3840])."
)


def test_a_size_mismatch_names_the_cause_and_one_layer():
    msg = plain_load_error(RuntimeError(_MISMATCH))
    assert "wrong size for Z-Image" in msg
    assert "2 layers" in msg
    assert ("the LoRA weights for context_refiner.0.attention.to_k are 16x3833 in the file "
            "where Z-Image needs 16x3840") in msg
    assert "different model" in msg
    assert "torch.Size" not in msg and "lora_A" not in msg and "layers.4" not in msg


def test_a_size_mismatch_names_krea2_on_krea2():
    msg = plain_load_error(RuntimeError(_MISMATCH.replace("ZImage", "Krea2")), "krea2")
    assert "wrong size for Krea 2" in msg and "made for Krea 2" in msg
    assert "Z-Image" not in msg


def test_other_loader_errors_in_plain_words():
    peft = ValueError(
        "Target modules {'double_blocks.0.img_attn.qkv'} not found in the base model. "
        "Please check the target modules and try again."
    )
    assert "none of its layers exist in Krea 2" in plain_load_error(peft, "krea2")
    # Krea 2's and Z-Image's wordings of the same check in Diffusers 0.43.
    invalid = ValueError("Invalid LoRA checkpoint. Make sure all LoRA param names contain `'lora'` substring.")
    assert "other weights the Krea 2 engine cannot load" in plain_load_error(invalid, "krea2")
    invalid = ValueError("Invalid adapter checkpoint. We currently support LoRA and LoKr.")
    msg = plain_load_error(invalid)
    assert "other weights the Z-Image engine cannot load" in msg
    assert "plain LoRA version" in msg
    damaged = Exception("Error while deserializing header: invalid header length")
    assert "damaged or incomplete" in plain_load_error(damaged)


def test_an_unrecognised_error_is_kept_and_cut_short():
    assert plain_load_error(ValueError("CUDA out of memory.")) == "CUDA out of memory."
    assert plain_load_error(ValueError("x" * 500)).endswith("...")
