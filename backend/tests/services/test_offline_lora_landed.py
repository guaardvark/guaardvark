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


@pytest.fixture(autouse=True)
def library(tmp_path, monkeypatch):
    """tmp_path stands in for Guaardvark's model and Cast Library folders."""
    from backend.services import comfyui_zimage_lora as z
    monkeypatch.setattr(z, "_library_roots", lambda loras_dir: [str(tmp_path)])
    return tmp_path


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
    # Text-encoder keys pass the header check and the key normalizer unchanged,
    # but the loader keeps only "transformer." keys, so nothing is placed.
    lora = _write_lora(tmp_path / "te.safetensors", "text_encoder.", ZIMAGE_BLOCK)
    gen = _generator(_FakePipeline())

    with pytest.raises(RuntimeError, match="Z-Image LoRA te.safetensors: none of its weights"):
        gen._apply_loras("zimage", [str(lora)], 1.0)
    assert gen._loaded_lora_adapters == []


class _RecordingPipeline(_FakePipeline):
    """Records deletes; ``fail_on`` registers that adapter, then raises (a shape
    mismatch after injection)."""

    def __init__(self, fail_on=None):
        super().__init__()
        self.fail_on = fail_on
        self.deleted = []

    def load_lora_weights(self, state_dict, adapter_name=None):
        super().load_lora_weights(state_dict, adapter_name=adapter_name)
        if adapter_name == self.fail_on:
            raise RuntimeError("size mismatch for lora_A")

    def delete_adapters(self, names):
        self.deleted.extend(names)
        super().delete_adapters(names)


def test_stack_that_fails_midway_deletes_the_adapters_it_loaded(tmp_path):
    good = _write_lora(tmp_path / "a.safetensors", "transformer.", ZIMAGE_BLOCK)
    bad = _write_lora(tmp_path / "b.safetensors", "transformer.", ZIMAGE_BLOCK)
    pipe = _RecordingPipeline(fail_on="cast_1")
    gen = _generator(pipe)

    with pytest.raises(RuntimeError, match="Z-Image LoRA b.safetensors: .*size mismatch"):
        gen._apply_loras("zimage", [str(good), str(bad)], 0.8)

    assert pipe.deleted == ["cast_0", "cast_1"]
    assert pipe.transformer.peft_config == {}
    assert gen._loaded_lora_adapters == []
    assert pipe.adapters_set is None


def test_stack_whose_later_file_places_nothing_deletes_the_earlier_one(tmp_path):
    good = _write_lora(tmp_path / "a.safetensors", "transformer.", ZIMAGE_BLOCK)
    te_only = _write_lora(tmp_path / "te.safetensors", "text_encoder.", ZIMAGE_BLOCK)
    pipe = _RecordingPipeline()
    gen = _generator(pipe)

    with pytest.raises(RuntimeError, match="te.safetensors: none of its weights"):
        gen._apply_loras("zimage", [str(good), str(te_only)], 0.8)

    assert pipe.deleted == ["cast_0", "cast_1"]
    assert pipe.transformer.peft_config == {}
    assert gen._loaded_lora_adapters == []


def test_stack_refused_before_loading_deletes_the_earlier_one(tmp_path):
    good = _write_lora(tmp_path / "a.safetensors", "transformer.", ZIMAGE_BLOCK)
    sdxl = _write_lora(tmp_path / "s.safetensors", "transformer.", ZIMAGE_BLOCK)
    (tmp_path / "s.json").write_text('{"family": "sdxl"}')
    pipe = _RecordingPipeline()
    gen = _generator(pipe)

    with pytest.raises(RuntimeError, match="family=sdxl"):
        gen._apply_loras("zimage", [str(good), str(sdxl)], 0.8)

    assert pipe.deleted == ["cast_0"]
    assert pipe.transformer.peft_config == {}


class _OffloadedPipeline(_RecordingPipeline):
    """Model-offloaded pipeline whose failed load strips the hooks, as diffusers'
    load_lora_adapter does when injection or the state-dict copy fails."""

    def __init__(self, fail_on, strip=True, enable_error=None):
        super().__init__(fail_on=fail_on)
        self.module = torch.nn.Linear(2, 2)
        self.module._hf_hook = object()
        self.components = {"transformer": self.module, "scheduler": object()}
        self.strip = strip
        self.enable_error = enable_error
        self.enabled = []

    def load_lora_weights(self, state_dict, adapter_name=None):
        if adapter_name == self.fail_on and self.strip:
            del self.module._hf_hook
        super().load_lora_weights(state_dict, adapter_name=adapter_name)

    def enable_model_cpu_offload(self):
        self.enabled.append("model")
        if self.enable_error:
            raise RuntimeError(self.enable_error)
        self.module._hf_hook = object()


def _offloaded_run(tmp_path, pipe):
    good = _write_lora(tmp_path / "a.safetensors", "transformer.", ZIMAGE_BLOCK)
    bad = _write_lora(tmp_path / "b.safetensors", "transformer.", ZIMAGE_BLOCK)
    gen = _generator(pipe)
    gen._pipeline_offload_mode = "model"
    unloaded = []
    gen._unload_pipeline_unlocked = lambda: unloaded.append(True) or True
    with pytest.raises(RuntimeError, match="size mismatch"):
        gen._apply_loras("zimage", [str(good), str(bad)], 0.8)
    return unloaded


def test_failed_load_puts_back_stripped_offload_hooks(tmp_path):
    pipe = _OffloadedPipeline(fail_on="cast_1")
    unloaded = _offloaded_run(tmp_path, pipe)
    assert pipe.enabled == ["model"]
    assert hasattr(pipe.module, "_hf_hook")
    assert unloaded == []


def test_failed_load_leaves_intact_offload_hooks_alone(tmp_path):
    pipe = _OffloadedPipeline(fail_on="cast_1", strip=False)
    unloaded = _offloaded_run(tmp_path, pipe)
    assert pipe.enabled == []
    assert unloaded == []


def test_offload_that_cannot_be_restored_unloads_the_pipeline(tmp_path):
    pipe = _OffloadedPipeline(fail_on="cast_1", enable_error="no accelerator")
    unloaded = _offloaded_run(tmp_path, pipe)
    assert pipe.enabled == ["model"]
    assert unloaded == [True]
