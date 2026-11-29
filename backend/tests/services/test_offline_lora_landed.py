"""_apply_loras fails when Diffusers accepts a LoRA but registers no adapter.

Diffusers keeps only keys prefixed "transformer." and returns quietly when none are
left, so the check runs on the adapter name in the transformer's peft_config for
every offline LoRA family.
"""

from types import SimpleNamespace

import pytest
import torch
from safetensors.torch import save_file

from backend.services.offline_image_generator import OfflineImageGenerator


class _FakePipeline:
    """Registers the adapter only when a key survives Diffusers' prefix filter."""

    def __init__(self):
        self.transformer = SimpleNamespace(peft_config={})
        self.adapters_set = None

    def load_lora_weights(self, state_dict, adapter_name=None):
        if any(k.startswith("transformer.") for k in state_dict):
            self.transformer.peft_config[adapter_name] = object()

    def set_adapters(self, names, adapter_weights=None):
        self.adapters_set = (list(names), list(adapter_weights or []))

    def delete_adapters(self, names):
        for n in names:
            self.transformer.peft_config.pop(n, None)


def _generator(pipeline):
    gen = object.__new__(OfflineImageGenerator)
    gen._pipeline = pipeline
    gen._loaded_lora_adapters = []
    return gen


def _write_lora(path, prefix, block):
    save_file(
        {
            f"{prefix}{block}.lora_A.weight": torch.zeros(4, 8),
            f"{prefix}{block}.lora_B.weight": torch.zeros(8, 4),
        },
        str(path),
    )
    return path


ZIMAGE_BLOCK = "layers.0.attention.to_q"
KREA2_BLOCK = "transformer_blocks.0.attn.to_q"


@pytest.mark.parametrize("family, block", [("zimage", ZIMAGE_BLOCK), ("krea2", KREA2_BLOCK)])
def test_adapter_that_lands_is_applied(tmp_path, family, block):
    lora = _write_lora(tmp_path / "style.safetensors", "transformer.", block)
    pipe = _FakePipeline()
    gen = _generator(pipe)

    gen._apply_loras(family, [str(lora)], 0.8)

    assert gen._loaded_lora_adapters == ["cast_0"]
    assert pipe.adapters_set == (["cast_0"], [0.8])


def test_zimage_load_that_places_nothing_fails(tmp_path):
    # Bare Diffusers names pass the header check but are dropped by the loader.
    lora = _write_lora(tmp_path / "bare.safetensors", "", ZIMAGE_BLOCK)
    gen = _generator(_FakePipeline())

    with pytest.raises(RuntimeError, match="Z-Image LoRA bare.safetensors: none of its weights"):
        gen._apply_loras("zimage", [str(lora)], 1.0)
    assert gen._loaded_lora_adapters == []
