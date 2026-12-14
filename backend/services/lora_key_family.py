"""Which base a LoRA file was trained for, read from its weight names.

The Cast import uses it to accept or refuse a file, and
``media_model_registry.resolve_inference_for_loras`` uses it for a LoRA that has
no sidecar. Z-Image, FLUX and SDXL LoRA keys look nothing alike, so the names
decide; the tensors are never read.
"""
from __future__ import annotations

import json
import re
import struct
from pathlib import Path
from typing import Iterable, Optional

ZIMAGE_TURBO = "zimage-turbo"
FLUX_DEV = "flux-dev"
SDXL_LEGACY = "sdxl-legacy"

# Z-Image (diffusers/PEFT) module path, after stripping a known prefix.
ZIMAGE_MODULE_RE = re.compile(
    r"^(?:layers|context_refiner|noise_refiner)\.\d+\."
    r"(?:attention\.to_(?:q|k|v|out\.0)|feed_forward\.w[123]|adaLN_modulation\.0)"
)
ZIMAGE_PREFIXES = ("diffusion_model.", "transformer.")
ZIMAGE_SUFFIXES = (".lora_A.weight", ".lora_B.weight", ".lora_down.weight", ".lora_up.weight", ".alpha")

# FLUX module path — kohya form keeps the lora_unet_ prefix baked into the
# name (no dot after it), the dotted form doesn't.
FLUX_KOHYA_RE = re.compile(r"^lora_unet_(?:double|single)_blocks_\d+_")
FLUX_DOTTED_RE = re.compile(r"^diffusion_model\.(?:double|single)_blocks\.\d+\.")

# SDXL, kohya layout (what the SDXL trainer writes since it converts on save):
# it also uses a lora_unet_ prefix, but its block names never match FLUX's.
SDXL_RE = re.compile(r"^lora_unet_(?:down|up|input|output|middle|mid)_blocks?|^lora_te")
# SDXL, diffusers/PEFT layout: what the early SDXL trainer saved before it
# converted to kohya (unet.* or raw base_model.model.* keys).
SDXL_DIFFUSERS_RE = re.compile(
    r"^(?:unet\.|base_model\.model\.)?(?:down_blocks|up_blocks|mid_block)\.\d*\.?"
    r".*\.(?:lora_A|lora_B|lora\.down|lora\.up)(?:\.[a-z_]+)?\.weight$"
)

# Text-encoder keys ("lora_te1_"/"lora_te2_") appear both on true SDXL LoRAs
# and on a FLUX LoRA that was also trained on its text encoder.
TEXT_ENCODER_RE = re.compile(r"^lora_te\d*_")


def base_from_keys(keys: Iterable[str]) -> Optional[str]:
    """``zimage-turbo``, ``flux-dev``, ``sdxl-legacy`` or None (no clear match).

    Z-Image and FLUX need 90 % of the keys to match; SDXL needs more than half
    (its text-encoder keys may sit beside the U-Net's)."""
    tensor_keys = [k for k in keys if k != "__metadata__"]
    if not tensor_keys:
        return None
    zimage_hits = flux_hits = sdxl_hits = 0
    for key in tensor_keys:
        if SDXL_RE.match(key) or SDXL_DIFFUSERS_RE.match(key):
            sdxl_hits += 1
            continue
        stripped = key
        for prefix in ZIMAGE_PREFIXES:
            if key.startswith(prefix):
                stripped = key[len(prefix):]
                break
        if key.endswith(ZIMAGE_SUFFIXES) and ZIMAGE_MODULE_RE.search(stripped):
            zimage_hits += 1
            continue
        if FLUX_KOHYA_RE.match(key) or FLUX_DOTTED_RE.match(key):
            flux_hits += 1
    total = len(tensor_keys)
    if sdxl_hits > total * 0.5:
        return SDXL_LEGACY
    if zimage_hits >= total * 0.9:
        return ZIMAGE_TURBO
    if flux_hits >= total * 0.9:
        return FLUX_DEV
    return None


def safetensors_keys(path) -> list[str]:
    """The tensor names in a .safetensors file's header (no tensor data read)."""
    with open(path, "rb") as f:
        raw = f.read(8)
        if len(raw) != 8:
            raise ValueError("file too small to be a safetensors file")
        (length,) = struct.unpack("<Q", raw)
        if length <= 0 or length > 50 * 1024 * 1024:
            raise ValueError(f"implausible header length ({length} bytes)")
        header = json.loads(f.read(length))
    return [k for k in header if k != "__metadata__"]


def base_from_lora_file(path) -> Optional[str]:
    """``base_from_keys`` for a file on disk; None when it cannot be read."""
    try:
        return base_from_keys(safetensors_keys(Path(str(path))))
    except (OSError, ValueError):
        return None
