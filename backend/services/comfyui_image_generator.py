"""ComfyUI SDXL image generator — the LoRA-aware ImageGenerator the Storyboard
Artist needs but never had.

This is the missing bridge: the LoRA trainer produces SDXL character LoRAs, but
nothing applied them at generation time (storyboard gen ignored `loras`
entirely). This class builds an SDXL txt2img workflow with a LoraLoader chain so
the trained character actually shows up in the frame — and that consistent frame
is what the SVD I2V step animates, carrying identity into video.

Model loading uses DiffusersLoader against ComfyUI/models/diffusers/sdxl-base-1.0,
linked to the SDXL Base the offline engine installed (sdxl_diffusers_folder), so no
single-file checkpoint conversion is needed. Trained LoRAs are referenced by
basename because STORAGE_DIR/training/loras is on ComfyUI's LoRA search path
(plugins/comfyui/guaardvark_model_paths.yaml, passed at launch).
"""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

import requests

# Failure kinds named where each failure is detected (job_types).
from backend.services import model_license
from backend.services.job_types import RenderErrorKind as K, RenderFailure

logger = logging.getLogger(__name__)

from backend.config import COMFYUI_URL as _COMFY_URL

# DiffusersLoader reads from ComfyUI/models/diffusers/<this>. A folder already
# there is used as is; otherwise sdxl_diffusers_folder links the installed SDXL Base.
SDXL_DIFFUSERS_MODEL = os.environ.get("GUAARDVARK_SDXL_DIFFUSERS", "sdxl-base-1.0")

# Flux asset names for the keyframe/storyboard flux branch (align with infographic
# documented downloads for out-of-box success). Users can override via env if they
# use different quants / filenames in their ComfyUI/models/unet/ and clip/ dirs.
# Common issue: exact filename must appear in ComfyUI's object_info list for the
# loader node, or you get "Value not in list" validation errors.
FLUX_UNET = os.environ.get("GUAARDVARK_FLUX_UNET", "flux1-schnell-Q8_0.gguf")
FLUX_T5 = os.environ.get("GUAARDVARK_FLUX_T5", "t5/t5xxl_fp8_e4m3fn.safetensors")
FLUX_CLIP = os.environ.get("GUAARDVARK_FLUX_CLIP", "clip_l.safetensors")
FLUX_VAE = os.environ.get("GUAARDVARK_FLUX_VAE", "ae.safetensors")

# ── Z-Image Turbo via ComfyUI ────────────────────────────────────────────────
# Gated by GUAARDVARK_ZIMAGE_USE_COMFYUI=1 in batch_image_generator. These names
# must exist inside the reachable ComfyUI (they are checked by the running server's
# object_info). Overridable so a different Z-Image build / Qwen CLIP / VAE works.
ZIMAGE_UNET = os.environ.get("GUAARDVARK_ZIMAGE_UNET", "z_image_turbo_bf16.safetensors")
ZIMAGE_CLIP = os.environ.get("GUAARDVARK_ZIMAGE_CLIP", "qwen_3_4b.safetensors")
ZIMAGE_CLIP_TYPE = os.environ.get("GUAARDVARK_ZIMAGE_CLIP_TYPE", "lumina2")
ZIMAGE_VAE = os.environ.get("GUAARDVARK_ZIMAGE_VAE", "ae.safetensors")
ZIMAGE_SAMPLER = os.environ.get("GUAARDVARK_ZIMAGE_SAMPLER", "res_multistep")
ZIMAGE_SCHEDULER = os.environ.get("GUAARDVARK_ZIMAGE_SCHEDULER", "simple")
# Flow-matching shift for Z-Image Turbo (ModelSamplingAuraFlow). 3 matches the
# working Z-Image Turbo workflow on the reference machine (ComfyUI's
# image_z_image_turbo-api_guaardvark.json sets ModelSamplingAuraFlow shift=3);
# it is not a guess. The distilled model is CFG-free: positive conditioning
# drives the sampler, the negative is zeroed via ConditioningZeroOut, and cfg
# stays 1.0. Env-overridable for other Z-Image builds.
ZIMAGE_SHIFT = float(os.environ.get("GUAARDVARK_ZIMAGE_SHIFT", "3"))

# FLUX-dev (full transformer) keyframe path — the identity-lock route for trained
# character LoRAs. Unlike the schnell GGUF branch, this one ACTUALLY chains LoRAs
# (LoraLoaderModelOnly), uses FluxGuidance, and renders at dev step counts. An fp8
# unet keeps the 12B transformer inside a 16 GB card (ComfyUI smart-offloads T5/clip).
# Verified end-to-end on sage_harlow 2026-06-22 (strength 0.9, 28 steps, guidance 3.5).
FLUX_DEV_UNET = os.environ.get("GUAARDVARK_FLUX_DEV_UNET", "flux1-dev.safetensors")
FLUX_DEV_T5 = os.environ.get("GUAARDVARK_FLUX_DEV_T5", "t5xxl_fp16.safetensors")
FLUX_DEV_WEIGHT_DTYPE = os.environ.get("GUAARDVARK_FLUX_DEV_DTYPE", "fp8_e4m3fn")
FLUX_DEV_GUIDANCE = float(os.environ.get("GUAARDVARK_FLUX_DEV_GUIDANCE", "3.5"))

# PuLID identity experiment switches (the likeness loss at weight 1.0 and 1.5
# on fp8 was the 2026-09-15 suspicion; the real cause was the node freeing its data).
# UNETLoader's weight_dtype choices are default | fp8_e4m3fn | fp8_e4m3fn_fast
# | fp8_e5m2 (ComfyUI nodes.py, UNETLoader.INPUT_TYPES); there is no bf16
# choice. "default" loads the tensors as stored, and flux1-dev.safetensors is
# stored as BF16 (780 tensors in its header, read 2026-09-19), so a bf16
# request maps to "default".
PULID_UNET_DTYPES = {
    "fp8_e4m3fn": "fp8_e4m3fn",
    "fp8_e4m3fn_fast": "fp8_e4m3fn_fast",
    "fp8_e5m2": "fp8_e5m2",
    "bf16": "default",
    "default": "default",
}
# Which apply node builds the graph. PuLID_ComfyUI (the SD/SDXL node) cannot
# drive FLUX: its loader splits the checkpoint into image_proj.* and
# ip_adapter.* keys and ApplyPulid patches the UNet's attn2 cross-attention
# (custom_nodes/PuLID_ComfyUI/pulid.py), while pulid_flux_v0.9.1.safetensors
# carries only pulid_ca.* and pulid_encoder.* keys and FLUX's double/single
# blocks have no attn2 (custom_nodes/ComfyUI-PuLID-Flux/pulidflux.py). Both
# read 2026-09-19.
# The identity weight/window defaults live on the pulid-flux registry entry
# (with the measurement behind them); None in a signature means "use those".
PULID_IDENTITY_DEFAULTS = {"weight": 1.0, "start_at": 0.2, "end_at": 1.0}


def _identity_default(name: str, value):
    return PULID_IDENTITY_DEFAULTS[name] if value is None else value


PULID_NODE_VARIANTS = {
    "pulid_flux": {
        "supported": True,
        "package": "ComfyUI-PuLID-Flux",
        "apply_class": "ApplyPulidFlux",
        "reason": "",
    },
    "pulid_classic": {
        "supported": False,
        "package": "PuLID_ComfyUI",
        "apply_class": "ApplyPulid",
        "reason": (
            "PuLID_ComfyUI targets SD/SDXL: its loader expects image_proj.* and "
            "ip_adapter.* keys and ApplyPulid patches attn2 cross-attention; the "
            "FLUX checkpoint has pulid_ca.*/pulid_encoder.* keys and FLUX blocks "
            "have no attn2, so this node cannot drive FLUX.1-dev."
        ),
    },
}


def resolve_pulid_unet_dtype(unet_dtype: str | None) -> str:
    """The UNETLoader weight_dtype for a requested dtype; None keeps the env default."""
    if unet_dtype is None or unet_dtype == "":
        return FLUX_DEV_WEIGHT_DTYPE
    try:
        return PULID_UNET_DTYPES[str(unet_dtype)]
    except KeyError:
        raise ValueError(
            f"unet_dtype {unet_dtype!r} is not one of {sorted(PULID_UNET_DTYPES)}"
        ) from None


def resolve_pulid_node_variant(node_variant: str | None) -> dict:
    """The variant entry, or ValueError naming why it cannot be used."""
    key = node_variant or "pulid_flux"
    entry = PULID_NODE_VARIANTS.get(str(key))
    if entry is None:
        raise ValueError(f"node_variant {key!r} is not one of {sorted(PULID_NODE_VARIANTS)}")
    if not entry["supported"]:
        raise ValueError(f"node_variant {key!r} unsupported: {entry['reason']}")
    return entry

# ── FLUX.1 Kontext [dev] — instruction image editing ───────────────────────────
# The loader filename is single-sourced from the ComfyUI-models registry (SSOT) so
# the download destination and the loader node can never drift (issue #36 class of
# bug). Companions (t5xxl_fp8, clip_l, ae) are the SAME files the FLUX branches
# already use above — no new asset names introduced.
try:
    from backend.services.video_model_registry import (
        VIDEO_MODEL_REGISTRY as _VMR,
        is_model_installed as _is_model_installed,
        comfyui_models_dir as _comfy_models_dir,
    )
    _KONTEXT = _VMR.get("flux-kontext-dev") or {}
    KONTEXT_UNET = _KONTEXT.get("hf_filename", "flux1-kontext-dev-Q6_K.gguf")
    KONTEXT_DEFAULT_STEPS = int(_KONTEXT.get("default_steps") or 28)
    _QWEN_EDIT = _VMR.get("qwen-image-edit") or {}
    QWEN_EDIT_UNET = ((_QWEN_EDIT.get("files") or [{}])[0].get("dst")
                      or "qwen_image_edit_2509_fp8_e4m3fn.safetensors")
    QWEN_EDIT_MIN_STEPS = int(_QWEN_EDIT.get("min_steps") or 20)
    QWEN_EDIT_WORK_MEGAPIXELS = float(_QWEN_EDIT.get("work_megapixels") or 1.0)
    QWEN_EDIT_WORK_GRID = int(_QWEN_EDIT.get("work_grid") or 16)
    QWEN_OUTPAINT = dict(_QWEN_EDIT.get("outpaint") or {})
    _QWEN_CLIP = _VMR.get("qwen-image-clip") or {}
    QWEN_EDIT_CLIP = ((_QWEN_CLIP.get("files") or [{}])[0].get("dst")
                      or "qwen_2.5_vl_7b_fp8_scaled.safetensors")
    _QWEN_VAE = _VMR.get("qwen-image-vae") or {}
    QWEN_EDIT_VAE = ((_QWEN_VAE.get("files") or [{}])[0].get("dst")
                     or "qwen_image_vae.safetensors")
    _PULID = _VMR.get("pulid-flux") or {}
    PULID_FLUX_FILE = ((_PULID.get("files") or [{}])[0].get("dst")
                       or "pulid_flux_v0.9.1.safetensors")
    PULID_MIN_STEPS = int(_PULID.get("min_steps") or 20)
    PULID_IDENTITY_DEFAULTS.update(_PULID.get("identity_defaults") or {})
    # Qwen-Image 2.1 text-to-image: loader filenames, the official template's
    # sampling defaults and the ComfyUI node classes the graph needs.
    _QWEN21 = _VMR.get("qwen-image-21") or {}
    QWEN21_UNET = ((_QWEN21.get("files") or [{}])[0].get("dst")
                   or "qwen_image_2.1_int8_convrot.safetensors")
    QWEN21_CLIP = (((_VMR.get("qwen-image-21-clip") or {}).get("files") or [{}])[0].get("dst")
                   or "qwen3vl_8b_int8_convrot.safetensors")
    QWEN21_VAE = (((_VMR.get("qwen-image-21-vae") or {}).get("files") or [{}])[0].get("dst")
                  or "qwen_image_2.1_vae_bf16.safetensors")
    QWEN21_DEFAULT_STEPS = int(_QWEN21.get("default_steps") or 25)
    QWEN21_DEFAULT_CFG = float(_QWEN21.get("default_cfg") or 1.0)
    QWEN21_NODES = tuple(_QWEN21.get("comfy_nodes") or ("TextEncodeQwenImage21", "QwenImage21Cache"))
    # MOSS-Image text-to-image: loader filenames, sampling defaults and nodes.
    _MOSS = _VMR.get("moss-image") or {}
    MOSS_UNET = ((_MOSS.get("files") or [{}])[0].get("dst")
                 or "moss_image_sft_int8_convrot.safetensors")
    MOSS_CLIP = (((_VMR.get("moss-image-clip") or {}).get("files") or [{}])[0].get("dst")
                 or "qwen3.5_9b_w4a8_gptq.safetensors")
    MOSS_VAE = (((_VMR.get("moss-image-vae") or {}).get("files") or [{}])[0].get("dst")
                or "flux2-vae_small.safetensors")
    MOSS_DEFAULT_STEPS = int(_MOSS.get("default_steps") or 25)
    MOSS_DEFAULT_CFG = float(_MOSS.get("default_cfg") or 2.5)
    MOSS_NODES = tuple(_MOSS.get("comfy_nodes") or ("MOSSImageLayoutPrompt", "EmptyFlux2LatentImage"))
    # FLUX 3 Image Klein (distilled): loader filenames, sampling defaults, nodes.
    _FLUX3 = _VMR.get("flux3-klein") or {}
    FLUX3_UNET = ((_FLUX3.get("files") or [{}])[0].get("dst") or "flux3-image-klein-int8-convrot.safetensors")
    FLUX3_CLIP = (((_VMR.get("flux3-klein-clip") or {}).get("files") or [{}])[0].get("dst")
                  or "qwen3vl_4b_int8_convrot.safetensors")
    FLUX3_UPSAMPLER = (((_VMR.get("flux3-klein-upsampler") or {}).get("files") or [{}])[0].get("dst")
                       or "qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors")
    FLUX3_VAE = (((_VMR.get("flux3-klein-vae") or {}).get("files") or [{}])[0].get("dst")
                 or "flux2-vae.safetensors")
    FLUX3_DEFAULT_STEPS = int(_FLUX3.get("default_steps") or 15)
    FLUX3_NODES = tuple(_FLUX3.get("comfy_nodes") or ("Flux3LayoutPrompt", "TextGenerate", "EmptyFlux2LatentImage"))
    # Ideogram 4: the conditional and unconditional transformers, encoder, VAE.
    _IDEO4 = _VMR.get("ideogram4") or {}
    IDEO4_UNET = ((_IDEO4.get("files") or [{}])[0].get("dst") or "ideogram4_int8_convrot.safetensors")
    IDEO4_UNCOND = (((_VMR.get("ideogram4-uncond") or {}).get("files") or [{}])[0].get("dst")
                    or "ideogram4_unconditional_int8_convrot.safetensors")
    IDEO4_CLIP = (((_VMR.get("ideogram4-clip") or {}).get("files") or [{}])[0].get("dst")
                  or "qwen3vl_8b_fp8_scaled.safetensors")
    IDEO4_VAE = (((_VMR.get("ideogram4-vae") or {}).get("files") or [{}])[0].get("dst")
                 or "flux2-vae.safetensors")
    IDEO4_DEFAULT_STEPS = int(_IDEO4.get("default_steps") or 20)
    IDEO4_DEFAULT_CFG = float(_IDEO4.get("default_cfg") or 7.0)
    IDEO4_NODES = tuple(_IDEO4.get("comfy_nodes") or ("Ideogram4Scheduler", "DualModelGuider", "CFGOverride",
                                                      "EmptyFlux2LatentImage"))
    # MiniMax H3 stills: the H3 video model's files, the template's sampling.
    _H3S = _VMR.get("minimax-h3-t2i") or {}
    H3S_UNET = ((_H3S.get("files") or [{}])[0].get("dst") or "minimax_h3_fl2va_pruned_int8_convrot.safetensors")
    H3S_CLIP = (((_VMR.get("minimax-h3-qwen3vl-nvfp4") or {}).get("files") or [{}])[0].get("dst")
                or "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors")
    H3S_VAE = (((_VMR.get("minimax-h3-vae") or {}).get("files") or [{}])[0].get("dst")
               or "minimax_h3_video_vae_fp16.safetensors")
    H3S_DEFAULT_STEPS = int(_H3S.get("default_steps") or 30)
    H3S_NODES = tuple(_H3S.get("comfy_nodes") or ("LTXVSeparateAVLatent",))
    H3S_ATTENTION_VERIFIED = dict(_H3S.get("attention_verified") or {"pytorch": ["*"]})
    _MOSS_EDIT = _VMR.get("moss-image-edit") or {}
    MOSS_EDIT_LORA = ((_MOSS_EDIT.get("files") or [{}])[0].get("dst")
                      or "moss_image_edit_lora_rank_64_bf16.safetensors")
    MOSS_EDIT_DEFAULT_STEPS = int(_MOSS_EDIT.get("default_steps") or 30)
    MOSS_EDIT_DEFAULT_CFG = float(_MOSS_EDIT.get("default_cfg") or 4.0)
except Exception:  # pragma: no cover - registry import is environment-specific
    KONTEXT_UNET = "flux1-kontext-dev-Q6_K.gguf"
    KONTEXT_DEFAULT_STEPS = 28
    QWEN_EDIT_UNET = "qwen_image_edit_2509_fp8_e4m3fn.safetensors"
    QWEN_EDIT_MIN_STEPS = 20
    QWEN_EDIT_WORK_MEGAPIXELS = 1.0
    QWEN_EDIT_WORK_GRID = 16
    QWEN_OUTPAINT = {}
    QWEN_EDIT_CLIP = "qwen_2.5_vl_7b_fp8_scaled.safetensors"
    QWEN_EDIT_VAE = "qwen_image_vae.safetensors"
    PULID_FLUX_FILE = "pulid_flux_v0.9.1.safetensors"
    PULID_MIN_STEPS = 20
    QWEN21_UNET = "qwen_image_2.1_int8_convrot.safetensors"
    QWEN21_CLIP = "qwen3vl_8b_int8_convrot.safetensors"
    QWEN21_VAE = "qwen_image_2.1_vae_bf16.safetensors"
    QWEN21_DEFAULT_STEPS = 25
    QWEN21_DEFAULT_CFG = 1.0
    QWEN21_NODES = ("TextEncodeQwenImage21", "QwenImage21Cache")
    MOSS_UNET = "moss_image_sft_int8_convrot.safetensors"
    MOSS_CLIP = "qwen3.5_9b_w4a8_gptq.safetensors"
    MOSS_VAE = "flux2-vae_small.safetensors"
    MOSS_DEFAULT_STEPS = 25
    MOSS_DEFAULT_CFG = 2.5
    MOSS_NODES = ("MOSSImageLayoutPrompt", "EmptyFlux2LatentImage")
    FLUX3_UNET = "flux3-image-klein-int8-convrot.safetensors"
    FLUX3_CLIP = "qwen3vl_4b_int8_convrot.safetensors"
    FLUX3_UPSAMPLER = "qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors"
    FLUX3_VAE = "flux2-vae.safetensors"
    FLUX3_DEFAULT_STEPS = 15
    FLUX3_NODES = ("Flux3LayoutPrompt", "TextGenerate", "EmptyFlux2LatentImage")
    IDEO4_UNET = "ideogram4_int8_convrot.safetensors"
    IDEO4_UNCOND = "ideogram4_unconditional_int8_convrot.safetensors"
    IDEO4_CLIP = "qwen3vl_8b_fp8_scaled.safetensors"
    IDEO4_VAE = "flux2-vae.safetensors"
    IDEO4_DEFAULT_STEPS = 20
    IDEO4_DEFAULT_CFG = 7.0
    IDEO4_NODES = ("Ideogram4Scheduler", "DualModelGuider", "CFGOverride", "EmptyFlux2LatentImage")
    H3S_UNET = "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
    H3S_CLIP = "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
    H3S_VAE = "minimax_h3_video_vae_fp16.safetensors"
    H3S_DEFAULT_STEPS = 30
    H3S_NODES = ("LTXVSeparateAVLatent",)
    H3S_ATTENTION_VERIFIED = {"pytorch": ["*"]}
    MOSS_EDIT_LORA = "moss_image_edit_lora_rank_64_bf16.safetensors"
    MOSS_EDIT_DEFAULT_STEPS = 30
    MOSS_EDIT_DEFAULT_CFG = 4.0
    _is_model_installed = None
    _comfy_models_dir = None

# The model tag the Qwen-Image 2.1 graph dispatches on (shipped id and the
# prefix of every user id of the family).
QWEN21_TAG = "qwen-image-21"
# TextEncodeQwenImage21's resolution input, as the official template sets it.
QWEN21_ENCODER_RESOLUTION = 1024
# The sides the model samples on; the template's usage note asks for multiples of 32.
QWEN21_SIDE_ALIGNMENT = 32

# The model tag the MOSS-Image graph dispatches on (shipped id and the prefix of
# every user id of the family).
MOSS_TAG = "moss-image"
# MOSS-Image samples a FLUX.2 latent; its loader asks for sides in multiples of 16.
MOSS_SIDE_ALIGNMENT = 16
# The official templates' negative (image_moss_image_t2i). A caller's own
# negative replaces it.
MOSS_NEGATIVE = "nsfw, worst quality, bad anatomy, watermark, jpeg artifact"
# The model tag the FLUX 3 Image Klein graph dispatches on. Checked before every
# FLUX.1 branch: "flux" is in the tag.
FLUX3_TAG = "flux3"
# The official distilled template's TextGenerate settings for the prompt
# upsampler (image_flux3_klein_distilled_t2i).
FLUX3_UPSAMPLE_MAX_TOKENS = 3584
# The PyTorch FLUX 3 Klein's upsampler is usable from. Measured 2026-10-30 on a
# 16 GB card, ComfyUI 0.43.0: on torch 2.15 the upsampler wrote ~93 tokens/s and
# a 1024x1024 render took 16 s; on torch 2.6, where comfy-kitchen's decode kernel
# does not run, it wrote 1.1 s per token and a render took more than 5 minutes.
FLUX3_MIN_TORCH = (2, 7)
# The model tag the Ideogram 4 graph dispatches on (shipped id and the prefix of
# every user id of the family).
IDEO4_TAG = "ideogram4"
# The official template's sampler presets (image_ideogram4_t2i_int8): the
# logit-normal schedule's mu and std per step count. Default is 20 steps.
IDEO4_PRESETS = {"quality": (48, 0.0, 1.5), "default": (20, 0.0, 1.75), "turbo": (12, 0.5, 1.75)}
# CFGOverride in the template: cfg 3 over the last 30% of the steps.
IDEO4_LATE_CFG = (3.0, 0.7, 1.0)
# The model tag the MiniMax H3 stills graph dispatches on.
H3S_TAG = "minimax-h3-t2i"
# H3 samples on a 32 px grid (the template's ResolutionSelector).
H3S_SIDE_ALIGNMENT = 32
# Each ComfyUI-only graph's name and the registry entry that declares its
# ComfyUI floor (min_comfyui in video_model_registry). Matched in this order.
_GRAPHS = {H3S_TAG: ("MiniMax H3 Stills", "minimax-h3-t2i"), MOSS_TAG: ("MOSS-Image", "moss-image"),
           FLUX3_TAG: ("FLUX 3 Image Klein", "flux3-klein"), QWEN21_TAG: ("Qwen-Image 2.1", "qwen-image-21"),
           IDEO4_TAG: ("Ideogram 4", "ideogram4")}


def _graph_tag(model: str | None) -> str | None:
    """The ComfyUI-only graph a model id renders through, or None."""
    ml = (model or "").lower()
    return next((tag for tag in _GRAPHS if tag in ml), None)


FLUX3_TEMPLATE = "image_flux3_klein_distilled_t2i.json"
# Instructions found, per ComfyUI URL: a template does not change while ComfyUI runs.
_FLUX3_INSTRUCTIONS: dict[str, str] = {}


def _upsampler_text(template: dict) -> str | None:
    """The upsampler's system prompt in the template: the multiline string
    primitive inside a subgraph that names the prompt upsampler."""
    for sg in (template.get("definitions") or {}).get("subgraphs") or []:
        for node in sg.get("nodes") or []:
            text = ((node.get("widgets_values") or [""])[0]) if node.get("type") == "PrimitiveStringMultiline" else ""
            if isinstance(text, str) and "prompt upsampler" in text:
                return text
    return None


def _flux3_upsampler_instructions(comfy_url: str | None = None) -> str | None:
    """BFL's system prompt for the FLUX 3 prompt upsampler, read from the
    official template image_flux3_klein_distilled_t2i.

    First from the comfyui-workflow-templates package in the backend's own
    environment, as before. That package comes with ComfyUI, so with ComfyUI in
    another container or on another host it is usually not there; ComfyUI
    serves the same template at /templates/<name>, so the generator's ComfyUI
    is asked next. None when neither has it."""
    try:
        from importlib import resources
        tpl = resources.files("comfyui_workflow_templates_json") / "templates" / FLUX3_TEMPLATE
        text = _upsampler_text(json.loads(tpl.read_text(encoding="utf-8")))
        if text:
            return text
    except Exception as e:  # noqa: BLE001 — absent package or a changed template
        logger.info("FLUX 3 template not in the backend environment: %s", e)
    url = (comfy_url or _COMFY_URL).rstrip("/")
    if url in _FLUX3_INSTRUCTIONS:
        return _FLUX3_INSTRUCTIONS[url]
    try:
        resp = requests.get(f"{url}/templates/{FLUX3_TEMPLATE}", timeout=10)
        resp.raise_for_status()
        text = _upsampler_text(resp.json())
        if text:
            _FLUX3_INSTRUCTIONS[url] = text
            return text
        logger.warning("ComfyUI's %s at %s has no prompt upsampler instructions", FLUX3_TEMPLATE, url)
    except Exception as e:  # noqa: BLE001 — unreachable ComfyUI, no route, or not JSON
        logger.warning("FLUX 3 template not served by ComfyUI at %s: %s", url, e)
    return None

# A neutral SDXL negative — keeps anatomy/quality sane without fighting the LoRA.
DEFAULT_NEGATIVE = (
    "lowres, bad anatomy, bad hands, cropped, worst quality, low quality, "
    "jpeg artifacts, watermark, signature, deformed, extra limbs, blurry, "
    # Identity/anatomy-bleed guard (character-LoRA "horse-head" failure mode). Scoped to
    # human-animal HYBRID artifacts so a legitimately-present animal still renders. Kept in
    # sync with backend/utils/prompt_enhancer.IDENTITY_BLEED_NEGATIVE.
    "animal head, horse head, animal ears, animal face, fur on face, snout, muzzle, "
    "human-animal hybrid, anthropomorphic, extra head, two heads, mutated anatomy"
)



def _registry_vram(model_id: str, default: int = 12000) -> int:
    """VRAM debit for a chat edit graph: the registry entry's measured value."""
    try:
        from backend.services.video_model_registry import vram_mb_for_model
        return int(vram_mb_for_model(model_id, default=default))
    except Exception:  # noqa: BLE001 — registry import is environment-specific
        return default
def _comfyui_loras_dir() -> Optional[Path]:
    """Locate the running ComfyUI's ``models/loras`` directory (best-effort).

    ``GUAARDVARK_COMFYUI_LORAS_DIR`` wins when set (the operator knows where the
    running ComfyUI keeps its loras). Otherwise the configured ``COMFYUI_DIR`` and
    the bundled plugin copy are probed, and the first that exists wins.
    """
    candidates: list[Path] = []
    env_dir = os.environ.get("GUAARDVARK_COMFYUI_LORAS_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    try:
        from backend.config import COMFYUI_DIR
        candidates.append(Path(COMFYUI_DIR) / "models" / "loras")
    except Exception:
        pass
    candidates.append(
        Path(__file__).resolve().parents[3] / "plugins" / "comfyui" / "ComfyUI" / "models" / "loras"
    )
    for c in candidates:
        if c.is_dir():
            return c
    return None


def _inside_dir(path, folder: Optional[Path]) -> Optional[str]:
    """``path`` relative to ``folder`` when it lies inside it, else None."""
    if folder is None:
        return None
    for root, p in ((os.path.abspath(folder), os.path.abspath(path)),
                    (os.path.realpath(folder), os.path.realpath(path))):
        try:
            rel = os.path.relpath(p, root)
        except ValueError:  # another drive (Windows)
            continue
        if rel != "." and rel != os.pardir and not rel.startswith(os.pardir + os.sep):
            return rel
    return None


def comfy_lora_load_name(path, loras_dir: Optional[Path]) -> str:
    """The ``lora_name`` ComfyUI loads ``path`` by: its path under ComfyUI's
    LoRA folder when it is in there (subfolders included, the way ComfyUI
    lists them), else its file name, which ComfyUI looks up in its LoRA folders."""
    raw = os.fspath(path)
    name = os.path.basename(raw)
    if raw == name:
        return name
    return _inside_dir(raw, loras_dir) or name


def ensure_lora_in_comfyui(lora_path: str) -> bool:
    """Place a trained LoRA in ComfyUI's ``models/loras`` so a
    ``LoraLoaderModelOnly`` node can resolve it: a symlink, or with an external
    ComfyUI the file itself, with a link left at the old path.

    Only acts when Z-Image is routed through ComfyUI
    (``GUAARDVARK_ZIMAGE_USE_COMFYUI=1``). Returns True if the LoRA is present in
    ComfyUI's loras dir (linked now, or already there). Best-effort: never raises.
    Only files inside Guaardvark's model and Cast Library folders are linked
    (``lora_library_paths``); a bare name is looked up in the loras dir as is.
    """
    # Parse the flag in exactly one place (stills_pipeline owns the env var), so
    # renaming it cannot leave this gate reading a dead name.
    from backend.services.stills_pipeline import zimage_via_comfyui_enabled
    if not zimage_via_comfyui_enabled():
        return False
    from backend.services.lora_library_paths import is_bare_name, library_lora_file
    loras_dir = _comfyui_loras_dir()
    if loras_dir is None:
        logger.warning(
            "ensure_lora_in_comfyui: could not locate ComfyUI loras dir for %s",
            os.path.basename(os.fspath(lora_path)),
        )
        return False
    if is_bare_name(lora_path):
        return (loras_dir / lora_path).exists()
    p = library_lora_file(lora_path, loras_dir)
    if p is None:
        logger.warning(
            "Not linking LoRA %s into ComfyUI: it is outside Guaardvark's model and "
            "Cast Library folders", os.path.basename(os.fspath(lora_path)),
        )
        return False
    from backend.services.comfyui_zimage_lora import moved_lora_problem, place_in_loras_dir
    missing = moved_lora_problem(p)
    if missing:
        logger.warning("%s", missing)
        return False
    if not p.exists():
        return False
    if _inside_dir(p, loras_dir):
        # Already in ComfyUI's LoRA folder (a LoRA added in Manage Image Models
        # sits in its own subfolder there, and a moved Cast LoRA's old path links
        # there): loaded by its path, never placed again.
        return True
    # The same placement the Z-Image graph uses (comfy_lora_name), so the two
    # cannot drift apart: a link, or with an external ComfyUI a move.
    try:
        place_in_loras_dir(p, loras_dir)
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not place LoRA %s in ComfyUI's LoRA folder: %s", p.name, e)
        return False


# Model keys the SDXL LoRA graph renders as SDXL Base: the offline catalog key,
# and the tags music-video and storyboard settings pass.
_SDXL_BASE_KEYS = ("", "auto", "sdxl", "sd-xl", "sdxl-lora", "sdxl-base", "sdxl-base-1.0")


def _sdxl_base_snapshot(model_key: str | None) -> tuple[Optional[Path], Optional[str]]:
    """(diffusers folder of the installed SDXL Base, None), or (None, why not).

    The SDXL graph's sampler settings are SDXL Base's, so another SDXL model
    (Turbo, a user checkpoint) is refused rather than rendered on them."""
    from backend.services.offline_image_generator import get_image_generator
    gen = get_image_generator()
    key = (model_key or "").strip()
    if key.lower() not in _SDXL_BASE_KEYS:
        from backend.services.user_image_models import model_label
        return None, (
            f"SDXL LoRAs render in ComfyUI on SDXL Base, and {model_label(gen, key)} is "
            "another SDXL model. Pick SDXL Base for these LoRAs."
        )
    model_id = (getattr(gen, "available_models", {}) or {}).get("sd-xl")
    if model_id:
        snapshot = gen._get_model_path(model_id)
        if gen._is_model_downloaded(model_id) and (snapshot / "model_index.json").is_file():
            return snapshot, None
    return None, (
        "SDXL LoRAs render in ComfyUI on SDXL Base, which is not installed. "
        "Install SDXL Base in Manage Image Models."
    )


def sdxl_lora_graph_problem(model_key: str | None) -> Optional[str]:
    """Why the SDXL LoRA graph cannot render for ``model_key``, or None. Asked
    before a batch is queued, so it is refused once instead of failing every row."""
    from backend.services.video_model_registry import comfyui_models_dir
    if (comfyui_models_dir() / "diffusers" / SDXL_DIFFUSERS_MODEL / "model_index.json").is_file() \
            and (model_key or "").strip().lower() in _SDXL_BASE_KEYS:
        return None
    return _sdxl_base_snapshot(model_key)[1]


def sdxl_diffusers_folder(model_key: str | None = None) -> str:
    """The ``model_path`` the SDXL graph's DiffusersLoader loads.

    A folder already at ``ComfyUI/models/diffusers/<SDXL_DIFFUSERS_MODEL>`` is
    used as it is. Otherwise the SDXL Base the offline engine installed is
    linked there (DiffusersLoader follows links), so nothing is downloaded or
    copied. Raises a RenderFailure saying what is missing.
    """
    from backend.services.video_model_registry import comfyui_models_dir
    models_dir = comfyui_models_dir()
    target = models_dir / "diffusers" / SDXL_DIFFUSERS_MODEL
    base_key = (model_key or "").strip().lower() in _SDXL_BASE_KEYS
    if base_key and (target / "model_index.json").is_file():
        return SDXL_DIFFUSERS_MODEL
    snapshot, why = _sdxl_base_snapshot(model_key)
    if snapshot is None:
        raise RuntimeError(_failure(K.MODEL_NOT_INSTALLED, why))
    if not models_dir.is_dir():
        raise RuntimeError(_failure(
            K.MODEL_NOT_INSTALLED,
            f"ComfyUI's models folder was not found at {models_dir}, so SDXL Base cannot "
            "be linked into it. Check that ComfyUI is installed through Guaardvark.",
        ))
    if target.is_symlink():
        # A link to a folder that moved or was removed, or to another model.
        target.unlink()
    elif target.exists():
        raise RuntimeError(_failure(
            K.INVALID_REQUEST,
            f"{target} is not a diffusers SDXL folder. Remove it, or set "
            "GUAARDVARK_SDXL_DIFFUSERS to the folder ComfyUI should load.",
        ))
    target.parent.mkdir(exist_ok=True)
    target.symlink_to(snapshot.resolve(), target_is_directory=True)
    logger.info("Linked SDXL Base %s into ComfyUI as diffusers/%s", snapshot, SDXL_DIFFUSERS_MODEL)
    return SDXL_DIFFUSERS_MODEL


# /object_info is a large payload that answers both "which engines are installed"
# and "which node classes exist". Cache it briefly so a per-model listing does
# not fan out one probe per row, and so a down ComfyUI does not cost a timeout
# per row. Short enough that starting/stopping the plugin is picked up within a
# few seconds. Set the TTL to 0 to disable caching.
_ENGINE_CACHE_TTL_SECONDS = float(
    os.environ.get("GUAARDVARK_COMFYUI_ENGINE_CACHE_TTL", "5")
)
_ENGINE_CACHE: dict[str, tuple[float, dict | None]] = {}
_CACHE_MISS = object()


def _engine_cache_get(comfy_url: str):
    """The cached object_info (a dict, or None for an unreachable server), or
    ``_CACHE_MISS`` when nothing fresh is cached."""
    if _ENGINE_CACHE_TTL_SECONDS <= 0:
        return _CACHE_MISS
    cached = _ENGINE_CACHE.get(comfy_url)
    if cached is not None and (time.monotonic() - cached[0]) < _ENGINE_CACHE_TTL_SECONDS:
        return cached[1]
    return _CACHE_MISS


def _engine_cache_put(comfy_url: str, info: dict | None) -> None:
    if _ENGINE_CACHE_TTL_SECONDS > 0:
        _ENGINE_CACHE[comfy_url] = (time.monotonic(), info)



# What the model is told when it outpaints. "A wider shot" and "zoom out" made it
# draw the scene at another scale, and its margins missed the photo's lines.
OUTPAINT_MISSED_JOIN = 2.5  # outpaint_join.mismatch above this is a join that shows
QWEN_OUTPAINT_INSTRUCTION = (
    "Expand the image: continue the scene past the edges of the photo, in the same focus, detail and lighting. "
    "Keep everything already in the picture unchanged."
)


def restore_size_nodes(image_ref: list, like_ref: list) -> dict:
    """Graph nodes that resize ``image_ref`` to the exact width and height of
    ``like_ref``. An edit samples at the model's working resolution; this hands
    back a picture the size of the one that was asked for."""
    return {
        "out_size": {"class_type": "GetImageSize", "inputs": {"image": like_ref}},
        "out_scale": {"class_type": "ImageScale", "inputs": {
            "image": image_ref, "upscale_method": "lanczos",
            "width": ["out_size", 0], "height": ["out_size", 1],
            "crop": "disabled"}},
    }


def edit_steps(steps, *, default: int, floor: int = 0, label: str = "") -> tuple:
    """Sampling steps for an edit graph: ``(steps, notice)``.

    No count given renders the model's ``default``; a count that is given is
    used as given. Where the model's registry entry declares a ``floor``, a
    count below it is raised to the floor and ``notice`` says so.
    """
    try:
        asked = int(steps or 0)
    except (TypeError, ValueError):
        asked = 0
    if asked <= 0:
        return max(int(default), int(floor)), None
    if asked >= floor:
        return asked, None
    return int(floor), f"{label} needs at least {floor} steps; raised {asked} to {floor}."


def _input_choices(info: dict, node: str, key: str) -> list[str]:
    """The values ``/object_info`` lists for one loader input, e.g. the files
    DualCLIPLoader's clip_name1 can name."""
    try:
        lst = info.get(node, {}).get("input", {}).get("required", {}).get(key, [])
        if isinstance(lst, list) and lst and isinstance(lst[0], list):
            return [str(x) for x in lst[0]]
        if isinstance(lst, list) and lst and isinstance(lst[0], str):
            return [str(x) for x in lst]
    except Exception:
        pass
    return []


def _uuid_hex() -> str:
    import uuid
    return uuid.uuid4().hex


def _prompt_rejection_detail(response) -> str:
    """ComfyUI's reason for refusing a /prompt, from its validation body: the
    error message and the first few node errors (which input, which value)."""
    try:
        body = response.json()
    except Exception:  # noqa: BLE001 — not JSON: the raw text is the reason
        return (getattr(response, "text", "") or "")[:500] or f"HTTP {response.status_code}"
    if not isinstance(body, dict):
        return str(body)[:500]
    err = body.get("error", body)
    detail = (err.get("message") or str(err)) if isinstance(err, dict) else str(err)
    specifics = []
    for node in (body.get("node_errors") or {}).values():
        for ne in (node or {}).get("errors") or []:
            msg, det = ne.get("message", ""), ne.get("details", "")
            specifics.append(f"{msg}: {det}" if det else msg)
    specifics = [x for x in specifics[:3] if x]
    return detail + (" — " + "; ".join(specifics) if specifics else "")


def _failure(kind, message: str):
    """A failure message that carries its RenderErrorKind (job_types)."""
    return RenderFailure(kind, message)


class ComfyUIImageGenerator:
    """Implements the storyboard ImageGenerator protocol with real LoRA support.

    generate_image(prompt, loras, output_path, width, height) -> output_path
    """

    # 0.25 is the sweet spot for these rank-16 SDXL character LoRAs — verified on
    # sage_harlow at a fixed seed: 0.25 is sharp + on-model, 0.4 starts to look
    # over-processed, and 0.6 "fries" the image into a blurry mush.
    def __init__(self, comfy_url: str | None = None, lora_strength: float = 0.25, model: str | None = None,
                 flux_unet: str | None = None, flux_t5: str | None = None,
                 flux_clip: str | None = None, flux_vae: str | None = None,
                 flux_dev_unet: str | None = None, qwen21_unet: str | None = None,
                 flux_dev_t5: str | None = None, text_encoders: dict | None = None,
                 moss_unet: str | None = None, flux3_unet: str | None = None,
                 ideogram4_unet: str | None = None, sdxl_model: str | None = None,
                 lora_strengths: dict | None = None):
        self.comfy_url = (comfy_url or _COMFY_URL).rstrip("/")
        # A strength of its own for some LoRAs, by file name; the rest load at lora_strength.
        self.lora_strengths = {Path(str(k)).name: float(v) for k, v in (lora_strengths or {}).items()}
        # The same by path: generate_image files these under the name each LoRA loads
        # by, which tells two files of one name apart and follows a renamed copy.
        self._lora_path_strengths = {str(k): float(v) for k, v in (lora_strengths or {}).items()}
        # The catalog key an SDXL LoRA render was asked for (sdxl_diffusers_folder).
        self.sdxl_model = sdxl_model
        self.lora_strength = lora_strength
        self.model = model or "sdxl"  # "flux-schnell", "sdxl", "sdxl-lora" etc. (from MV keyframe_model)
        # Allow per-instance override (e.g. from MV settings for different quants)
        self.flux_unet = flux_unet or FLUX_UNET
        self.flux_t5 = flux_t5 or FLUX_T5
        self.flux_clip = flux_clip or FLUX_CLIP
        self.flux_vae = flux_vae or FLUX_VAE
        self.flux_dev_unet = flux_dev_unet or FLUX_DEV_UNET
        self.flux_dev_t5 = flux_dev_t5 or FLUX_DEV_T5
        # A user-added Qwen-Image 2.1 UNET; the shipped registry file otherwise.
        self.qwen21_unet = qwen21_unet or QWEN21_UNET
        # A user-added MOSS-Image UNET; the shipped registry file otherwise.
        self.moss_unet = moss_unet or MOSS_UNET
        self.flux3_unet = flux3_unet or FLUX3_UNET
        self.ideogram4_unet = ideogram4_unet or IDEO4_UNET
        # Text encoders picked for this render, {slot: loader filename}
        # (user_image_models.resolve_user_encoders; slots from the FLUX family
        # row). A T5-XXL fills the T5 slot of whichever FLUX graph renders, a
        # CLIP-L the CLIP-L slot of both.
        self.user_text_encoders = {k: v for k, v in (text_encoders or {}).items() if v}
        if self.user_text_encoders.get("t5"):
            self.flux_t5 = self.flux_dev_t5 = self.user_text_encoders["t5"]
        if self.user_text_encoders.get("clip_l"):
            self.flux_clip = self.user_text_encoders["clip_l"]

    # ── connectivity ──────────────────────────────────────────────────
    def _lora_strength_for(self, name: str) -> float:
        """The strength one LoRA loads at: its own when the caller gave one for
        its file, else the generator's."""
        if str(name) in self.lora_strengths:
            return self.lora_strengths[str(name)]
        return self.lora_strengths.get(Path(str(name)).name, self.lora_strength)

    def _available(self) -> bool:
        try:
            return requests.get(self.comfy_url, timeout=3).status_code == 200
        except requests.exceptions.RequestException:
            return False

    def _object_info(self, *, fresh: bool = False) -> dict | None:
        """The running server's ``/object_info``: the authoritative source for the
        node classes it has and where its models are (an external Comfy Desktop
        install, not the bundled plugin dir). None when the server is unreachable.

        Cached for a few seconds (``_ENGINE_CACHE_TTL_SECONDS``) so callers that
        must not block, and per-model listings, do not issue a probe each time;
        an unreachable server is cached too, so a down ComfyUI does not cost a
        timeout per model. ``fresh`` skips the cache for one probe.
        """
        cached = _CACHE_MISS if fresh else _engine_cache_get(self.comfy_url)
        if cached is not _CACHE_MISS:
            return cached
        try:
            resp = requests.get(f"{self.comfy_url}/object_info", timeout=5)
            resp.raise_for_status()
            info = resp.json()
            if not isinstance(info, dict):
                info = {}
        except Exception as e:
            logger.warning("ComfyUI object_info probe failed: %s", e)
            info = None
        _engine_cache_put(self.comfy_url, info)
        return info

    def missing_node_classes(self, class_names) -> list[str]:
        """The node classes in ``class_names`` the running ComfyUI does not have.

        Empty when nothing is asked for (no probe is made), when every one is
        there, and when the server could not be asked even by a fresh probe (its
        own validation then reports what is missing). A cached empty answer, from
        a server that was still starting, is not trusted for this: one uncached
        probe is made first.
        """
        names = list(class_names or ())
        if not names:
            return []
        info = self._object_info()
        if not info:
            info = self._object_info(fresh=True)
        if not info:
            return []
        return [name for name in names if name not in info]

    def comfyui_installed_engines(self) -> list[str]:
        """Which image engines can the reachable ComfyUI actually run?

        Reads ``_object_info`` and returns engine tags like ``['zimage', 'flux-dev']``;
        an unreachable server reads as no engines.
        """
        info = self._object_info()
        if not info:
            return []

        def _choices(node: str, key: str) -> list[str]:
            return _input_choices(info, node, key)

        unet = set(_choices("UNETLoader", "unet_name"))
        unet_gguf = set(_choices("UnetLoaderGGUF", "unet_name"))
        all_unet = unet | unet_gguf
        clip = set(_choices("CLIPLoader", "clip_name"))
        dual = set(_choices("DualCLIPLoader", "clip_name1"))
        vae = set(_choices("VAELoader", "vae_name"))

        engines: list[str] = []
        if ZIMAGE_UNET in all_unet and ZIMAGE_CLIP in clip and ZIMAGE_VAE in vae:
            engines.append("zimage")
        if (FLUX_DEV_UNET in all_unet and FLUX_DEV_T5 in dual
                and FLUX_CLIP in dual and FLUX_VAE in vae):
            engines.append("flux-dev")
        if (FLUX_UNET in all_unet and FLUX_T5 in dual
                and FLUX_CLIP in dual and FLUX_VAE in vae):
            engines.append("flux-schnell")
        return engines

    def _require_up(self, down_message: str) -> None:
        """Raise ``down_message`` unless ComfyUI answers, followed by the
        sentence every tool gives for a stopped service
        (plugin_bridge.service_down_message), as a COMFYUI_DOWN failure.

        ComfyUI is started first through the image stage, unless
        GUAARDVARK_JOB_SERVICE_START=0, the person turned the plugin off or runs
        their own ComfyUI; the reason a start did not help is added to the error.
        A ComfyUI that is not installed is not started; the error names the Install.
        """
        if self._available():
            return
        from backend.services.plugin_bridge import (
            job_service_start_enabled, service_down_message, start_for_job,
        )
        why = ""
        try:
            from backend.services.comfyui_update_service import not_installed
            missing = not_installed(probe_server=False)
        except Exception:  # noqa: BLE001 - the start below reports what it finds
            missing = None
        # Not installed: there is nothing to start, and the sentence below says so.
        if not missing and job_service_start_enabled("image"):
            logger.info("ComfyUI is stopped; starting it for this picture")
            ok, why = start_for_job("image", "generating", is_up=self._available)
            if ok:
                return
        raise RuntimeError(_failure(
            K.COMFYUI_DOWN,
            f"{down_message}. {service_down_message('comfyui', context='image', why=why)}",
        ))

    # ── workflow ──────────────────────────────────────────────────────
    def _build_workflow(
        self, *, prompt: str, negative: str, lora_names: list[str],
        width: int, height: int, seed: int, steps: int, cfg: float,
        model: str | None = None,
        steps_explicit: bool = False,
    ) -> dict:
        effective_model = model or self.model
        ml = (effective_model or "").lower()

        # ── Capability guard (subject-16 + media model registry) ──────────────
        # Character LoRAs are tied to a base_model_id (sidecar schema v2). Never
        # force every LoRA onto SDXL — only SDXL-format LoRAs use the SDXL chain.
        # FLUX LoRAs use flux-dev; mismatched model tags are corrected to the
        # LoRA's family so identity is applied, not silently dropped.
        if lora_names:
            info = None
            try:
                from backend.services.media_model_registry import resolve_inference_for_loras
                # Caller may pass basenames only; resolve_inference needs paths when possible.
                # Prefer full paths from kwargs stored on self if present.
                lora_paths = getattr(self, "_last_lora_paths", None) or list(lora_names)
                info = resolve_inference_for_loras(
                    [p if ("/" in p or p.endswith(".safetensors")) else p for p in lora_paths]
                )
            except Exception as e:
                # Pre-registry LoRAs / basename-only: fall back to historic SDXL force
                # when flux-schnell would drop LoRAs entirely.
                logger.debug("LoRA base resolve failed (%s); using legacy flux→sdxl guard", e)
                if "flux" in ml and "dev" not in ml:
                    logger.warning(
                        "Keyframe model=%r WITH %d LoRA(s); assuming SDXL legacy LoRAs — "
                        "overriding to sdxl.",
                        effective_model, len(lora_names),
                    )
                    effective_model = "sdxl"
                    ml = "sdxl"
            # Family correction runs OUTSIDE the resolve try/except so the deliberate
            # Z-Image refusal below propagates instead of being swallowed by the
            # legacy-SDXL fallback above.
            if info is not None:
                tag = info.get("comfy_model_tag") or "sdxl"
                if info.get("family") == "sdxl" and ("flux" in ml or "zimage" in ml or "z-image" in ml):
                    logger.warning(
                        "LoRAs are SDXL (base=%s) but model=%r — overriding to sdxl so identity applies.",
                        info.get("base_model_id"), effective_model,
                    )
                    effective_model = "sdxl"
                    ml = "sdxl"
                elif info.get("family") == "flux" and "flux" not in ml:
                    logger.warning(
                        "LoRAs are FLUX (base=%s) but model=%r — overriding to %s.",
                        info.get("base_model_id"), effective_model, tag,
                    )
                    effective_model = tag
                    ml = tag
                elif info.get("family") == "zimage" and "zimage" not in ml and "z-image" not in ml:
                    from backend.services.stills_pipeline import zimage_via_comfyui_enabled
                    if not zimage_via_comfyui_enabled():
                        # Explicit refusal rather than a silent reroute: with the flag
                        # off the LoRA is never linked into ComfyUI
                        # (ensure_lora_in_comfyui returns early), so correcting to
                        # zimage could only fail later inside ComfyUI with a less
                        # clear error.
                        raise RuntimeError(
                            "Z-Image LoRA (base_model_id=%s) paired with model=%r needs "
                            "GUAARDVARK_ZIMAGE_USE_COMFYUI=1 to render on the ComfyUI "
                            "Z-Image graph; set the flag or use the offline Z-Image engine."
                            % (info.get("base_model_id"), effective_model)
                        )
                    # Deliberate: with the opt-in on, a Z-Image LoRA paired with
                    # another engine is corrected to the Z-Image graph instead of
                    # being refused, so a trained identity is applied rather than
                    # silently dropped.
                    logger.warning(
                        "LoRAs are Z-Image (base=%s) but model=%r — overriding to zimage so identity applies.",
                        info.get("base_model_id"), effective_model,
                    )
                    effective_model = "zimage"
                    ml = "zimage"

        if H3S_TAG in ml:
            if lora_names:
                raise RuntimeError(
                    "MiniMax H3 stills do not take LoRAs yet. Remove the LoRA "
                    "or pick a FLUX.1, SDXL, Z-Image or MOSS-Image model for it."
                )
            return self._build_h3_still_workflow(
                prompt=prompt, width=width, height=height, seed=seed, steps=steps,
            )

        if MOSS_TAG in ml:
            return self._build_moss_workflow(
                prompt=prompt, negative=negative, width=width, height=height,
                seed=seed, steps=steps, cfg=cfg, lora_names=lora_names,
            )

        if IDEO4_TAG in ml:
            return self._build_ideogram4_workflow(
                prompt=prompt, width=width, height=height, seed=seed, steps=steps,
                cfg=cfg, lora_names=lora_names,
            )

        if FLUX3_TAG in ml:
            if lora_names:
                raise RuntimeError(
                    "FLUX 3 Image Klein renders do not take LoRAs yet. Remove the LoRA "
                    "or pick a FLUX.1, SDXL, Z-Image or MOSS-Image model for it."
                )
            return self._build_flux3_workflow(
                prompt=prompt, width=width, height=height, seed=seed, steps=steps,
            )

        if QWEN21_TAG in ml:
            if lora_names:
                # The graph has no LoRA input; dropping them would silently lose
                # the identity or style the caller asked for.
                raise RuntimeError(
                    "Qwen-Image 2.1 renders do not take LoRAs yet. Remove the LoRA "
                    "or pick a FLUX, SDXL or Z-Image model for it."
                )
            return self._build_qwen21_workflow(
                prompt=prompt, negative=negative, width=width, height=height,
                seed=seed, steps=steps, cfg=cfg,
            )

        if "flux" in ml and "dev" in ml:
            # FLUX-dev branch: plain flux-dev stills, and LoRAs whose sidecar names
            # a FLUX base (the capability guard above retags a non-FLUX model
            # request to flux-dev for them; SDXL LoRAs go to the SDXL branch).
            # Model-only chain: FLUX character LoRAs don't train the
            # text encoder (SimpleTuner "text encoder was not trained"), so clip is
            # left untouched and the trigger word in the prompt does the identity work.
            # Dev UNET/T5 default to the FLUX_DEV_* module constants (override via
            # GUAARDVARK_FLUX_DEV_UNET / _T5), held per instance as flux_dev_unet /
            # flux_dev_t5 — NOT flux_unet/flux_t5, which default to the schnell
            # GGUF and its fp8 T5 and would break this graph.
            model_src = ["unet", 0]
            wf: dict = {
                "unet": {
                    "class_type": "UNETLoader",
                    "inputs": {"unet_name": self.flux_dev_unet, "weight_dtype": FLUX_DEV_WEIGHT_DTYPE},
                },
                "clip": {
                    "class_type": "DualCLIPLoader",
                    "inputs": {"clip_name1": self.flux_dev_t5, "clip_name2": self.flux_clip, "type": "flux"},
                },
                "vae_loader": {
                    "class_type": "VAELoader",
                    "inputs": {"vae_name": self.flux_vae},
                },
            }
            for i, name in enumerate(lora_names):
                nid = f"lora_{i}"
                wf[nid] = {
                    "class_type": "LoraLoaderModelOnly",
                    "inputs": {"model": model_src, "lora_name": name, "strength_model": self._lora_strength_for(name)},
                }
                model_src = [nid, 0]
            # FluxGuidance owns "guidance" (user slider). KSampler cfg stays 1.0
            # (distilled). Soft floor on steps avoids accidental 1-step garbage;
            # upper bound is operator-owned (quality slider / batch params).
            flux_guidance = float(cfg) if cfg is not None and float(cfg) > 0 else FLUX_DEV_GUIDANCE
            flux_guidance = max(1.0, min(flux_guidance, 10.0))
            flux_steps = int(steps) if steps_explicit else max(4, min(int(steps) if steps else 28, 100))
            wf["pos"] = {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["clip", 0]}}
            wf["guid"] = {"class_type": "FluxGuidance", "inputs": {"conditioning": ["pos", 0], "guidance": flux_guidance}}
            # FLUX-dev is CFG-distilled (cfg=1.0) so the negative is inert; an empty
            # encode keeps the KSampler contract valid without fighting the LoRA.
            wf["neg"] = {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["clip", 0]}}
            wf["latent"] = {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}}
            wf["sampler"] = {
                "class_type": "KSampler",
                "inputs": {
                    "seed": seed,
                    "steps": flux_steps,
                    "cfg": 1.0,
                    "sampler_name": "euler",
                    "scheduler": "simple",
                    "denoise": 1.0,
                    "model": model_src,
                    "positive": ["guid", 0],
                    "negative": ["neg", 0],
                    "latent_image": ["latent", 0],
                },
            }
            wf["vae"] = {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]}}
            wf["save"] = {"class_type": "SaveImage", "inputs": {"filename_prefix": "storyboard-flux-dev", "images": ["vae", 0]}}
            return wf

        if "zimage" in ml or "z-image" in ml:
            # Z-Image Turbo via ComfyUI — UNETLoader + Lumina2 CLIP + ae VAE.
            # Flow-matching: ModelSamplingAuraFlow (shift) wraps the UNet, the
            # distilled model is CFG-free (cfg=1.0) with the negative zeroed via
            # ConditioningZeroOut, and latents use EmptySD3LatentImage.
            # Z-Image character LoRAs train only the transformer (not the text
            # encoder), so they are applied model-only via LoraLoaderModelOnly —
            # the same node the FLUX-dev branch uses. The chain feeds the UNet
            # into the AuraFlow sampler; the CLIP is untouched and the trigger
            # word in the prompt does the identity work.
            wf = {
                "unet": {
                    "class_type": "UNETLoader",
                    "inputs": {"unet_name": ZIMAGE_UNET, "weight_dtype": "default"},
                },
                "clip": {
                    "class_type": "CLIPLoader",
                    "inputs": {"clip_name": ZIMAGE_CLIP, "type": ZIMAGE_CLIP_TYPE},
                },
                "vae_loader": {
                    "class_type": "VAELoader",
                    "inputs": {"vae_name": ZIMAGE_VAE},
                },
                "pos": {
                    "class_type": "CLIPTextEncode",
                    "inputs": {"text": prompt, "clip": ["clip", 0]},
                },
                "neg": {
                    "class_type": "CLIPTextEncode",
                    "inputs": {"text": negative, "clip": ["clip", 0]},
                },
                "neg_zero": {
                    "class_type": "ConditioningZeroOut",
                    "inputs": {"conditioning": ["neg", 0]},
                },
                "latent": {
                    "class_type": "EmptySD3LatentImage",
                    "inputs": {"width": width, "height": height, "batch_size": 1},
                },
            }
            # Chain LoraLoaderModelOnly nodes (model-only): each wraps the previous
            # node's MODEL so multiple LoRAs stack; the CLIP is not touched.
            model_src = ["unet", 0]
            for i, name in enumerate(lora_names):
                nid = f"lora_{i}"
                wf[nid] = {
                    "class_type": "LoraLoaderModelOnly",
                    "inputs": {"model": model_src, "lora_name": name, "strength_model": self._lora_strength_for(name)},
                }
                model_src = [nid, 0]
            wf["sampling"] = {
                "class_type": "ModelSamplingAuraFlow",
                "inputs": {"shift": ZIMAGE_SHIFT, "model": model_src},
            }
            wf["sampler"] = {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["sampling", 0],
                    "seed": seed,
                    "steps": steps,
                    "cfg": 1.0,
                    "sampler_name": ZIMAGE_SAMPLER,
                    "scheduler": ZIMAGE_SCHEDULER,
                    "positive": ["pos", 0],
                    "negative": ["neg_zero", 0],
                    "latent_image": ["latent", 0],
                    "denoise": 1.0,
                },
            }
            wf["vae"] = {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]},
            }
            wf["save"] = {
                "class_type": "SaveImage",
                "inputs": {"filename_prefix": "guaardvark-zimage", "images": ["vae", 0]},
            }
            return wf

        if effective_model and "flux" in effective_model.lower():
            # Basic flux branch for storyboard keyframes (P1 wiring per approved plan).
            # Reuses patterns from the working infographic flux workflow.
            # Uses separate VAELoader (ae.safetensors) + correct clip_l (not _sdxl).
            # Hardcoded names must match files present in the running ComfyUI
            # (see GUAARDVARK_FLUX_* envs above). Mismatch => "Value not in list"
            # validation errors from UnetLoaderGGUF / DualCLIPLoader.
            # VAEDecode must not index non-existent output (was ["clip", 2] causing
            # "tuple index out of range").
            wf: dict = {
                "unet": {
                    "class_type": "UnetLoaderGGUF",
                    "inputs": {"unet_name": self.flux_unet},
                },
                "clip": {
                    "class_type": "DualCLIPLoader",
                    "inputs": {
                        "clip_name1": self.flux_t5,
                        "clip_name2": self.flux_clip,
                        "type": "flux",
                    },
                },
                "vae_loader": {
                    "class_type": "VAELoader",
                    "inputs": {"vae_name": self.flux_vae},
                },
                "pos": {
                    "class_type": "CLIPTextEncode",
                    "inputs": {"text": prompt, "clip": ["clip", 0]},
                },
                "neg": {
                    "class_type": "CLIPTextEncode",
                    "inputs": {"text": negative, "clip": ["clip", 0]},
                },
                "latent": {
                    "class_type": "EmptyLatentImage",
                    "inputs": {"width": width, "height": height, "batch_size": 1},
                },
                "sampler": {
                    "class_type": "KSampler",
                    "inputs": {
                        "seed": seed,
                        "steps": steps if steps_explicit else min(steps, 8),
                        "cfg": 1.0,
                        "sampler_name": "euler",
                        "scheduler": "simple",
                        "denoise": 1.0,
                        "model": ["unet", 0],
                        "positive": ["pos", 0],
                        "negative": ["neg", 0],
                        "latent_image": ["latent", 0],
                    },
                },
                "vae": {
                    "class_type": "VAEDecode",
                    "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]},
                },
                "save": {
                    "class_type": "SaveImage",
                    "inputs": {"filename_prefix": "storyboard-flux", "images": ["vae", 0]},
                },
            }
            return wf

        # Default SDXL path (unchanged for compat; supports LoRA chaining).
        wf: dict = {
            "loader": {
                "class_type": "DiffusersLoader",
                "inputs": {"model_path": SDXL_DIFFUSERS_MODEL},
            },
        }

        # Chain LoraLoaders: each consumes the previous node's MODEL+CLIP.
        model_src = ["loader", 0]
        clip_src = ["loader", 1]
        for i, name in enumerate(lora_names):
            node_id = f"lora_{i}"
            wf[node_id] = {
                "class_type": "LoraLoader",
                "inputs": {
                    "lora_name": name,
                    "strength_model": self._lora_strength_for(name),
                    "strength_clip": self._lora_strength_for(name),
                    "model": model_src,
                    "clip": clip_src,
                },
            }
            model_src = [node_id, 0]
            clip_src = [node_id, 1]

        wf["pos"] = {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": prompt, "clip": clip_src},
        }
        wf["neg"] = {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": negative, "clip": clip_src},
        }
        wf["latent"] = {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": width, "height": height, "batch_size": 1},
        }
        wf["ksampler"] = {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed, "steps": steps, "cfg": cfg,
                "sampler_name": "dpmpp_2m", "scheduler": "karras", "denoise": 1.0,
                "model": model_src, "positive": ["pos", 0],
                "negative": ["neg", 0], "latent_image": ["latent", 0],
            },
        }
        wf["vae"] = {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["ksampler", 0], "vae": ["loader", 2]},
        }
        wf["save"] = {
            "class_type": "SaveImage",
            "inputs": {"filename_prefix": "storyboard", "images": ["vae", 0]},
        }
        return wf

    def _place_sdxl_model(self, workflow: dict) -> None:
        """Point the SDXL graph's DiffusersLoader at a folder ComfyUI has."""
        loader = workflow.get("loader") or {}
        if loader.get("class_type") == "DiffusersLoader":
            loader["inputs"]["model_path"] = sdxl_diffusers_folder(self.sdxl_model)

    # ── submission ────────────────────────────────────────────────────
    def _queue(self, workflow: dict, client_id: Optional[str] = None) -> Optional[str]:
        # Commercial-safe models: the last check, on the files the finished graph loads.
        from backend.services.video_model_registry import graph_block_reason
        blocked = graph_block_reason(workflow)
        if blocked:
            raise RuntimeError(model_license.render_failure(blocked))
        body = {"prompt": workflow}
        if client_id:
            body["client_id"] = client_id
        resp = requests.post(f"{self.comfy_url}/prompt", json=body, timeout=15)
        status = getattr(resp, "status_code", None)
        if isinstance(status, int) and status >= 400:
            # ComfyUI says why in the body (a loader file not in its list, a node
            # it does not have); raise_for_status alone keeps only "400 Bad Request".
            from backend.services.comfyui_video_generator import ComfyUIVideoGenerator
            raise RuntimeError(_failure(
                ComfyUIVideoGenerator._prompt_rejection_kind(resp),
                f"ComfyUI refused the image workflow: {_prompt_rejection_detail(resp)}",
            ))
        resp.raise_for_status()
        return resp.json().get("prompt_id")

    # Seconds an image prompt may run once ComfyUI has started it. Z-Image
    # Turbo at 1536x1024 on an 8 GB card runs 380 to 460 s, past the 300 s
    # this used to be, and such renders were cancelled near their end.
    RENDER_TIMEOUT_S = 900
    # Seconds a prompt may sit behind other prompts before it starts.
    QUEUE_TIMEOUT_S = 3600
    # A prompt past its limit goes on while its last step is this recent, up to
    # the ceiling (the one video renders have). A 3D run sharing the card with
    # a chat model was at step 2 of 12 of its last stage at 900 s.
    STEP_GAP_S = 600
    RENDER_CEILING_S = 10800
    # Seconds a stopped prompt is given to leave ComfyUI. A large model being
    # read from disk is the longest it takes no notice of an interrupt.
    STOP_WAIT_S = 120

    def _wait(self, prompt_id: str, timeout: int = RENDER_TIMEOUT_S, should_stop=None,
              bridge=None) -> Optional[dict]:
        """Poll for the prompt's outputs; None on timeout. ``timeout`` counts
        only while the prompt runs: time spent waiting behind other prompts in
        ComfyUI's queue does not use it up. ``bridge`` (_step_bridge) hears the
        prompt's steps: while they keep coming the prompt is slow, not stuck,
        and may run on to RENDER_CEILING_S. When ``should_stop`` answers True,
        or this thread's work is stopped another way (``stop_asked``), the
        prompt is cancelled and RenderStopped is raised."""
        from backend.services.gpu_resource_policy import RenderStopped, stop_asked
        start = time.time()
        queued_s = 0.0
        last = start
        while self._may_run_on(time.time() - start - queued_s, timeout, bridge):
            if stop_asked(should_stop):
                self._cancel(prompt_id)
                raise RenderStopped(f"while ComfyUI rendered prompt {prompt_id}")
            try:
                resp = requests.get(f"{self.comfy_url}/history/{prompt_id}", timeout=5)
                resp.raise_for_status()
                hist = resp.json()
                if prompt_id in hist:
                    # A prompt that ended in an error has empty outputs; say what
                    # failed (out of memory, a node, an interrupt) with its kind
                    # instead of a later "produced no image".
                    from backend.services.comfyui_video_generator import ComfyUIVideoGenerator
                    failed = ComfyUIVideoGenerator._history_failure(hist[prompt_id])
                    if failed is not None and not hist[prompt_id].get("outputs"):
                        raise RuntimeError(failed)
                    return hist[prompt_id].get("outputs", {})
            except requests.exceptions.RequestException as e:
                logger.warning("ComfyUI history poll error: %s", e)
            now = time.time()
            if self._prompt_pending(prompt_id) and queued_s < self.QUEUE_TIMEOUT_S:
                queued_s += now - last
            last = now
            time.sleep(1)
        # The caller gives up and releases the GPU; the prompt must not keep rendering.
        self._cancel(prompt_id)
        return None

    def _may_run_on(self, ran_s: float, timeout: float, bridge) -> bool:
        """Whether a prompt that has run ``ran_s`` seconds gets more time."""
        if ran_s < timeout:
            return True
        step_at = getattr(bridge, "last_step_at", None)
        return (ran_s < self.RENDER_CEILING_S and step_at is not None
                and time.monotonic() - step_at < self.STEP_GAP_S)

    def _prompt_pending(self, prompt_id: str) -> bool:
        """True while the prompt waits in ComfyUI's queue behind others, not yet
        started. False when it runs, has finished, or the queue can't be read."""
        return self._in_queue(prompt_id, "queue_pending")

    def _in_queue(self, prompt_id: str, *sections: str) -> bool:
        """Whether one of these ``/queue`` sections lists the prompt."""
        try:
            resp = requests.get(f"{self.comfy_url}/queue", timeout=5)
            resp.raise_for_status()
            queue = resp.json()
            listed = [entry for section in sections for entry in queue.get(section) or []]
        except (requests.exceptions.RequestException, ValueError):
            return False
        for entry in listed:
            if isinstance(entry, (list, tuple)) and len(entry) > 1 and str(entry[1]) == prompt_id:
                return True
            if isinstance(entry, dict) and str(entry.get("prompt_id")) == prompt_id:
                return True
        return False

    def _cancel(self, prompt_id: str) -> None:
        """Drop one prompt from ComfyUI, pending or running, and nothing else.

        ComfyUI is shared with the Studio and batch runs, so neither the bare
        ``/interrupt`` nor ``/queue {"clear": true}`` is used. The queue delete
        goes first: ``/interrupt`` with a prompt_id acts only on a running
        prompt, so in the other order a prompt that started between the two
        calls would render to the end.

        Returns once ComfyUI has let go of the prompt, so the caller's GPU claim
        is not released while the card is still busy: ComfyUI acts on an
        interrupt between two steps, and finishes a model load first.
        """
        from backend.services import interrupt_requests
        interrupt_requests.note(prompt_id, reason="image cancel")
        for route, body in (("queue", {"delete": [prompt_id]}), ("interrupt", {"prompt_id": prompt_id})):
            try:
                requests.post(f"{self.comfy_url}/{route}", json=body, timeout=5)
            except requests.exceptions.RequestException as e:
                logger.warning("ComfyUI /%s for stopped prompt %s failed: %s", route, prompt_id, e)
        end = time.time() + self.STOP_WAIT_S
        while self._in_queue(prompt_id, "queue_running", "queue_pending"):
            if time.time() >= end:
                logger.warning("ComfyUI still runs stopped prompt %s after %s s", prompt_id, self.STOP_WAIT_S)
                return
            time.sleep(0.5)

    def _fetch_first_image(self, outputs: dict, output_path: str) -> Optional[str]:
        for node_output in outputs.values():
            for item in node_output.get("images", []):
                filename = item.get("filename")
                if not filename:
                    continue
                params = {"filename": filename, "type": item.get("type", "output")}
                if item.get("subfolder"):
                    params["subfolder"] = item["subfolder"]
                Path(output_path).parent.mkdir(parents=True, exist_ok=True)
                from backend.services.comfyui_video_generator import download_comfyui_view
                download_comfyui_view(f"{self.comfy_url}/view", params, output_path)
                return output_path
        return None

    # ── instruction editing (FLUX.1 Kontext) ──────────────────────────
    def _upload_image_to_comfyui(self, image_path: str) -> Optional[str]:
        """POST a local image to ComfyUI's /upload/image and return its server-side
        name (replicates comfyui_video_generator._upload_image_to_comfyui — that file
        is owned by the video path, so the small uploader is duplicated here)."""
        try:
            with open(image_path, "rb") as fh:
                files = {"image": (os.path.basename(image_path), fh, "image/png")}
                resp = requests.post(f"{self.comfy_url}/upload/image", files=files, timeout=30)
            resp.raise_for_status()
            return resp.json().get("name")
        except Exception as e:
            logger.error("Kontext: failed to upload edit image to ComfyUI: %s", e)
            return None

    def _kontext_installed(self) -> bool:
        """Honest install gate — True only when the Kontext GGUF is actually on disk."""
        if _is_model_installed:
            try:
                return _is_model_installed("flux-kontext-dev")
            except Exception:
                pass
        try:
            base = _comfy_models_dir() if _comfy_models_dir else (
                Path(__file__).resolve().parents[3] / "plugins" / "comfyui" / "ComfyUI" / "models"
            )
            from backend.utils.model_file_integrity import file_complete
            return file_complete(base / "unet" / KONTEXT_UNET)
        except Exception:
            return False

    def _registry_installed(self, model_id: str) -> bool:
        if _is_model_installed:
            try:
                return bool(_is_model_installed(model_id))
            except Exception:
                return False
        return False

    def moss_edit_installed(self) -> bool:
        return self._registry_installed("moss-image-edit")

    def qwen_edit_installed(self) -> bool:
        return self._registry_installed("qwen-image-edit")

    def pulid_installed(self) -> bool:
        """The whole pack, companions included: the node fetches a missing face
        file or EVA02 on its own, which is a download nobody pressed Install for."""
        try:
            from backend.services.image_editing_packs import pack_by_id, pack_installed
            pack = pack_by_id("pulid-flux")
            if pack is not None:
                return pack_installed(pack)
        except Exception:  # noqa: BLE001 - fall back to the two main entries
            logger.debug("PuLID pack check unavailable", exc_info=True)
        return self._registry_installed("pulid-flux") and self._registry_installed("flux-dev")

    def _edit_lora_stack(self, loras) -> list:
        """(ComfyUI load name, strength) for each LoRA an edit stacks.

        ``loras`` is a list of ``{"path", "strength"}``. A file outside the LoRA
        library, or one that is not on disk, is refused before anything is queued:
        an edit that dropped it would hand back a picture without the style that
        was asked for, reported as a success.
        """
        picked = [(l.get("path"), l.get("strength")) for l in (loras or []) if l and l.get("path")]
        if not picked:
            return []
        from backend.services.lora_library_paths import LoraOutsideLibrary, require_library_loras
        loras_dir = _comfyui_loras_dir()
        paths = [p for p, _ in picked]
        try:
            require_library_loras(paths, loras_dir)
        except LoraOutsideLibrary as e:
            raise RuntimeError(_failure(K.INVALID_REQUEST, str(e))) from None
        self._preflight_loras(paths)
        return [(comfy_lora_load_name(p, loras_dir), float(s) if s is not None else 1.0) for p, s in picked]

    @staticmethod
    def _chain_loras(model_ref: list, stack) -> tuple:
        """Model-only LoRA loaders chained after ``model_ref``: (nodes, the last
        node's MODEL output). Each LoRA keeps its own strength."""
        nodes: dict = {}
        for i, (name, strength) in enumerate(stack or []):
            nid = f"user_lora_{i}"
            nodes[nid] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {"model": model_ref, "lora_name": name, "strength_model": float(strength)},
            }
            model_ref = [nid, 0]
        return nodes, model_ref

    def _qwen_edit_model_nodes(self, lora_stack: list | None) -> dict:
        """The loaders and sampling patches every Qwen-Image-Edit graph starts with; the model ends at ``shift``."""
        lora_nodes, model_ref = self._chain_loras(["unet", 0], lora_stack)
        return {
            "unet": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": QWEN_EDIT_UNET, "weight_dtype": "default"},
            },
            **lora_nodes,
            "clip": {
                "class_type": "CLIPLoader",
                "inputs": {"clip_name": QWEN_EDIT_CLIP, "type": "qwen_image"},
            },
            "vae_loader": {"class_type": "VAELoader", "inputs": {"vae_name": QWEN_EDIT_VAE}},
            "cfg_norm": {
                "class_type": "CFGNorm",
                "inputs": {"model": model_ref, "strength": 1.0},
            },
            "shift": {
                "class_type": "ModelSamplingAuraFlow",
                "inputs": {"model": ["cfg_norm", 0], "shift": 3.0},
            },
        }

    def _build_qwen_edit_workflow(
        self, *, src_names: list[str], instruction: str, steps: int,
        cfg: float, seed: int, lora_stack: list | None = None,
        mask: dict | None = None,
    ) -> dict:
        """Official Comfy Qwen-Image-Edit 2509 graph (FP8, AuraFlow shift 3, CFGNorm).

        ``lora_stack`` (``_edit_lora_stack``) chains model-only between the UNET
        and CFGNorm.

        ``mask`` confines an edit to a painted area: ``{"noise", "blend"}`` name
        two uploaded pictures the photo's size, white where the edit goes. Only
        the ``noise`` area is sampled, and the result is laid over the photo
        through ``blend`` (the same area with a soft edge), so everything
        outside it is the photo's own pixels.

        Sampler floor is the Comfy Original table: 20 steps / CFG 2.5. The 4-step
        Lightning LoRA is not in this graph — it is a different quality contract.

        An edit is sampled at the registry's working area with the picture's
        shape kept, then resized back to the picture's own width and height.
        """
        n = max(int(steps), QWEN_EDIT_MIN_STEPS)
        cfg = float(cfg) if cfg else 2.5
        names = [s for s in (src_names or []) if s][:3]
        if not names:
            raise RuntimeError("Qwen-Image-Edit needs at least one source image")
        wf = self._qwen_edit_model_nodes(lora_stack)
        image_src = None
        for i, name in enumerate(names):
            nid = f"load{i+1}"
            wf[nid] = {"class_type": "LoadImage", "inputs": {"image": name}}
            img_ref = [nid, 0]
            if i == 0:
                canvas_ref = img_ref
                # Not FluxKontextImageScale: it centre-crops the picture to
                # the nearest of a fixed list of sizes, which cuts its edges
                # and changes its shape.
                wf["scale"] = {"class_type": "ImageScaleToTotalPixels", "inputs": {
                    "image": img_ref, "upscale_method": "lanczos",
                    "megapixels": QWEN_EDIT_WORK_MEGAPIXELS, "resolution_steps": QWEN_EDIT_WORK_GRID}}
                image_src = ["scale", 0]
                wf["encode"] = {
                    "class_type": "VAEEncode",
                    "inputs": {"pixels": ["scale", 0], "vae": ["vae_loader", 0]},
                }
            # Plus node: image1 is the scaled primary; 2 and 3 are extra refs.
            if i == 0:
                wf["_img1"] = image_src
            elif i == 1:
                wf["_img2"] = img_ref
            else:
                wf["_img3"] = img_ref
        pos_inputs = {
            "clip": ["clip", 0],
            "prompt": instruction,
            "vae": ["vae_loader", 0],
            "image1": wf.pop("_img1"),
        }
        img2 = wf.pop("_img2", None)
        img3 = wf.pop("_img3", None)
        if img2:
            pos_inputs["image2"] = img2
        if img3:
            pos_inputs["image3"] = img3
        wf["pos"] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": pos_inputs}
        neg_inputs = dict(pos_inputs)
        neg_inputs["prompt"] = ""
        wf["neg"] = {"class_type": "TextEncodeQwenImageEditPlus", "inputs": neg_inputs}
        latent = ["encode", 0]
        if mask:
            wf["mask_noise"] = {"class_type": "LoadImageMask", "inputs": {"image": mask["noise"], "channel": "red"}}
            wf["masked"] = {"class_type": "SetLatentNoiseMask",
                            "inputs": {"samples": ["encode", 0], "mask": ["mask_noise", 0]}}
            latent = ["masked", 0]
        wf["sampler"] = {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed, "steps": n, "cfg": cfg,
                "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0,
                "model": ["shift", 0], "positive": ["pos", 0],
                "negative": ["neg", 0], "latent_image": latent,
            },
        }
        wf["vae"] = {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]}}
        wf.update(restore_size_nodes(["vae", 0], canvas_ref))
        result = ["out_scale", 0]
        if mask:
            wf["mask_blend"] = {"class_type": "LoadImageMask", "inputs": {"image": mask["blend"], "channel": "red"}}
            wf["composite"] = {"class_type": "ImageCompositeMasked", "inputs": {
                "destination": ["load1", 0], "source": ["out_scale", 0], "x": 0, "y": 0,
                "resize_source": False, "mask": ["mask_blend", 0]}}
            result = ["composite", 0]
        wf["save"] = {"class_type": "SaveImage", "inputs": {"filename_prefix": "edit-qwen", "images": result}}
        return wf

    def _build_qwen_outpaint_workflow(
        self, *, canvas: str, mask: str, photo: str, reference: str, instruction: str,
        steps: int, cfg: float, seed: int, denoise: float = 1.0, lora_stack: list | None = None,
    ) -> dict:
        """Paint the margins of a canvas on Qwen-Image-Edit (the pictures are outpaint_join's).

        ``canvas`` is sampled at its own size, only where ``mask`` is white; the
        mask's soft edge is opened step by step (DifferentialDiffusion). The text
        encoder sees the whole ``photo``. The sampler's reference is
        ``reference``, encoded here at its own size: TextEncodeQwenImageEditPlus
        would scale it to a megapixel, and a reference lines up with the canvas
        pixel for pixel.
        """
        wf = self._qwen_edit_model_nodes(lora_stack)
        for name, picture in (("canvas", canvas), ("photo", photo), ("reference", reference)):
            wf[name] = {"class_type": "LoadImage", "inputs": {"image": picture}}
        for name, source in (("encode", "canvas"), ("encode_ref", "reference")):
            wf[name] = {"class_type": "VAEEncode", "inputs": {"pixels": [source, 0], "vae": ["vae_loader", 0]}}
        for name, text in (("pos", instruction), ("neg", "")):
            wf[name] = {"class_type": "TextEncodeQwenImageEditPlus",
                        "inputs": {"clip": ["clip", 0], "prompt": text, "image1": ["photo", 0]}}
            wf[f"{name}_ref"] = {"class_type": "ReferenceLatent",
                                 "inputs": {"conditioning": [name, 0], "latent": ["encode_ref", 0]}}
        wf["mask"] = {"class_type": "LoadImageMask", "inputs": {"image": mask, "channel": "red"}}
        wf["masked"] = {"class_type": "SetLatentNoiseMask", "inputs": {"samples": ["encode", 0], "mask": ["mask", 0]}}
        wf["soft"] = {"class_type": "DifferentialDiffusion", "inputs": {"model": ["shift", 0]}}
        wf["sampler"] = {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed, "steps": int(steps), "cfg": float(cfg) if cfg else 2.5,
                "sampler_name": "euler", "scheduler": "simple", "denoise": float(denoise),
                "model": ["soft", 0], "positive": ["pos_ref", 0],
                "negative": ["neg_ref", 0], "latent_image": ["masked", 0],
            },
        }
        wf["vae"] = {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]}}
        wf["save"] = {"class_type": "PreviewImage", "inputs": {"images": ["vae", 0]}}
        return wf

    def _build_qwen21_workflow(
        self, *, prompt: str, negative: str, width: int, height: int,
        seed: int, steps: int, cfg: float,
    ) -> dict:
        """The official Comfy-Org Qwen-Image 2.1 text-to-image graph
        (image_qwen_image_2_1_t2i): UNETLoader + CLIPLoader(qwen_image) +
        VAELoader, QwenImage21Cache on the model, TextEncodeQwenImage21 for both
        conditionings, EmptyLatentImage, KSampler euler/simple.

        Steps and cfg default to the template's (25, 1.0) when the caller gives
        none; a value that is given is used as given. No floor is declared: nothing
        has been measured on a card yet. Sides snap down to multiples of 32.
        """
        n = int(steps) if steps and int(steps) > 0 else QWEN21_DEFAULT_STEPS
        guidance = float(cfg) if cfg is not None and float(cfg) > 0 else QWEN21_DEFAULT_CFG
        grid = QWEN21_SIDE_ALIGNMENT
        w = max(grid, (int(width) // grid) * grid)
        h = max(grid, (int(height) // grid) * grid)
        # The generic SDXL negative is tag stuffing a prose encoder reads as
        # content; the template leaves the negative empty unless one is asked for.
        neg = "" if negative in (None, "", DEFAULT_NEGATIVE) else str(negative)
        return {
            "unet": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": self.qwen21_unet, "weight_dtype": "default"},
            },
            "clip": {
                "class_type": "CLIPLoader",
                "inputs": {"clip_name": QWEN21_CLIP, "type": "qwen_image"},
            },
            "vae_loader": {"class_type": "VAELoader", "inputs": {"vae_name": QWEN21_VAE}},
            "cache": {
                "class_type": "QwenImage21Cache",
                "inputs": {"model": ["unet", 0], "device": "auto", "dtype": "default"},
            },
            "encode": {
                "class_type": "TextEncodeQwenImage21",
                "inputs": {
                    "clip": ["clip", 0],
                    "prompt": prompt,
                    "negative_prompt": neg,
                    "resolution": QWEN21_ENCODER_RESOLUTION,
                },
            },
            "latent": {
                "class_type": "EmptyLatentImage",
                "inputs": {"width": w, "height": h, "batch_size": 1},
            },
            "sampler": {
                "class_type": "KSampler",
                "inputs": {
                    "seed": seed, "steps": n, "cfg": guidance,
                    "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0,
                    "model": ["cache", 0], "positive": ["encode", 0],
                    "negative": ["encode", 1], "latent_image": ["latent", 0],
                },
            },
            "vae": {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]}},
            "save": {"class_type": "SaveImage", "inputs": {"filename_prefix": "guaardvark-qwen-image-21", "images": ["vae", 0]}},
        }

    def _build_moss_workflow(
        self, *, prompt: str, negative: str, width: int, height: int,
        seed: int, steps: int, cfg: float, lora_names: list[str] | None = None,
    ) -> dict:
        """The official Comfy-Org MOSS-Image SFT text-to-image graph
        (image_moss_image_t2i) with its prompt enhancer off: UNETLoader +
        CLIPLoader(moss_image) + VAELoader, CLIPTextEncode for both
        conditionings, EmptyFlux2LatentImage, KSampler er_sde/simple. The
        model's sampling shift (5.0) is ComfyUI's default for the architecture.

        Steps and cfg default to the template's (25, 2.5) when the caller gives
        none; a value that is given is used as given. Sides snap down to
        multiples of 16. LoRAs chain model-only (LoraLoaderModelOnly) between
        the loader and the sampler; MOSS-Image LoRAs train the transformer, not
        the Qwen3.5 encoder.
        """
        n = int(steps) if steps and int(steps) > 0 else MOSS_DEFAULT_STEPS
        guidance = float(cfg) if cfg is not None and float(cfg) > 0 else MOSS_DEFAULT_CFG
        grid = MOSS_SIDE_ALIGNMENT
        w = max(grid, (int(width) // grid) * grid)
        h = max(grid, (int(height) // grid) * grid)
        # The generic SDXL negative is tag stuffing written for another model;
        # the template's own negative stands in for it.
        neg = MOSS_NEGATIVE if negative in (None, "", DEFAULT_NEGATIVE) else str(negative)
        model_src = ["unet", 0]
        loras = {}
        for i, name in enumerate(lora_names or []):
            nid = f"lora_{i}"
            loras[nid] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {"model": model_src, "lora_name": name, "strength_model": self._lora_strength_for(name)},
            }
            model_src = [nid, 0]
        return {
            "unet": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": self.moss_unet, "weight_dtype": "default"},
            },
            **loras,
            "clip": {
                "class_type": "CLIPLoader",
                "inputs": {"clip_name": MOSS_CLIP, "type": "moss_image"},
            },
            "vae_loader": {"class_type": "VAELoader", "inputs": {"vae_name": MOSS_VAE}},
            "positive": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": prompt}},
            "negative": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": neg}},
            "latent": {
                "class_type": "EmptyFlux2LatentImage",
                "inputs": {"width": w, "height": h, "batch_size": 1},
            },
            "sampler": {
                "class_type": "KSampler",
                "inputs": {
                    "seed": seed, "steps": n, "cfg": guidance,
                    "sampler_name": "er_sde", "scheduler": "simple", "denoise": 1.0,
                    "model": model_src, "positive": ["positive", 0],
                    "negative": ["negative", 0], "latent_image": ["latent", 0],
                },
            },
            "vae": {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]}},
            "save": {"class_type": "SaveImage", "inputs": {"filename_prefix": "guaardvark-moss-image", "images": ["vae", 0]}},
        }

    def _h3_still_attention(self, profile: str) -> str | None:
        """The ModelAttentionBackend choice to pin for an H3 still, or None to
        leave ComfyUI's launch backend. As on the video path
        (video_render_limits.attention_pin): the PyTorch default is never
        pinned, and another launch backend is pinned back to PyTorch unless the
        registry entry lists it as verified for this profile."""
        from backend.services.comfyui_launch_flags import ATTENTION_BACKENDS, ATTENTION_DEFAULT, ATTENTION_ENV
        launch = (os.environ.get(ATTENTION_ENV) or ATTENTION_DEFAULT).strip().lower()
        if launch not in ATTENTION_BACKENDS or launch == ATTENTION_DEFAULT:
            return None
        verified = H3S_ATTENTION_VERIFIED.get(launch) or []
        if "*" in verified or profile in verified:
            return None
        try:
            if self.missing_node_classes(("ModelAttentionBackend",)):
                return None
        except Exception:  # noqa: BLE001 — leave ComfyUI's choice when it cannot be asked
            return None
        return "pytorch attention"

    def _build_h3_still_workflow(
        self, *, prompt: str, width: int, height: int, seed: int, steps: int,
    ) -> dict:
        """The official Comfy-Org MiniMax H3 text-to-image graph
        (image_minimax_h3_t2i) without its optional turbo LoRA: UNETLoader on the
        H3 fl2va transformer, CLIPLoader type minimax on the
        Qwen3-VL encoder, the video VAE, EmptyLatentImage, BasicGuider with no
        CFG and no negative prompt, RandomNoise, res_multistep / simple through
        SamplerCustomAdvanced, then LTXVSeparateAVLatent's video half into
        VAEDecode. Steps default to the template's 30; a value that
        is given is used as given. Sides snap down to multiples of 32."""
        n = int(steps) if steps and int(steps) > 0 else H3S_DEFAULT_STEPS
        grid = H3S_SIDE_ALIGNMENT
        w = max(grid, (int(width) // grid) * grid)
        h = max(grid, (int(height) // grid) * grid)
        model_src = ["unet", 0]
        wf: dict = {
            "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": H3S_UNET, "weight_dtype": "default"}},
        }
        pin = self._h3_still_attention("standard")
        if pin:
            wf["attention"] = {"class_type": "ModelAttentionBackend", "inputs": {"model": model_src, "attention": pin}}
            model_src = ["attention", 0]
        wf.update({
            "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": H3S_CLIP, "type": "minimax", "device": "default"}},
            "vae_loader": {"class_type": "VAELoader", "inputs": {"vae_name": H3S_VAE}},
            "positive": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": prompt}},
            "latent": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
            "noise": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed) % (2 ** 63)}},
            "sampler_select": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
            "scheduler": {"class_type": "BasicScheduler", "inputs": {
                "model": model_src, "scheduler": "simple", "steps": n, "denoise": 1.0}},
            "guider": {"class_type": "BasicGuider", "inputs": {"model": model_src, "conditioning": ["positive", 0]}},
            "sampler": {"class_type": "SamplerCustomAdvanced", "inputs": {
                "noise": ["noise", 0], "guider": ["guider", 0], "sampler": ["sampler_select", 0],
                "sigmas": ["scheduler", 0], "latent_image": ["latent", 0]}},
            "split": {"class_type": "LTXVSeparateAVLatent", "inputs": {"av_latent": ["sampler", 0]}},
            "vae": {"class_type": "VAEDecode", "inputs": {"samples": ["split", 0], "vae": ["vae_loader", 0]}},
            "save": {"class_type": "SaveImage", "inputs": {"filename_prefix": "guaardvark-h3-still", "images": ["vae", 0]}},
        })
        return wf

    def _build_flux3_workflow(
        self, *, prompt: str, width: int, height: int, seed: int, steps: int,
    ) -> dict:
        """The official Comfy-Org FLUX 3 Image Klein distilled text-to-image graph
        (image_flux3_klein_distilled_t2i) with its prompt upsampler on, as the
        model card asks: BFL's Qwen3.5 upsampler expands the prompt through
        TextGenerate, the Qwen3-VL encoder (CLIPLoader type flux3) reads the
        result, EmptyFlux2LatentImage, KSampler er_sde/simple at cfg 1 (the
        checkpoint is distilled; a typed guidance has no use here). Steps default
        to the template's 15; sides snap to multiples of 16."""
        instructions = _flux3_upsampler_instructions(self.comfy_url)
        if not instructions:
            raise RuntimeError(
                "FLUX 3 Image Klein needs its prompt upsampler instructions from ComfyUI's "
                f"workflow template {FLUX3_TEMPLATE}. Neither the backend's Python environment "
                f"(package comfyui-workflow-templates) nor ComfyUI at {self.comfy_url} provided "
                "it. Updating ComfyUI's workflow templates fixes this."
            )
        n = int(steps) if steps and int(steps) > 0 else FLUX3_DEFAULT_STEPS
        w = max(16, (int(width) // 16) * 16)
        h = max(16, (int(height) // 16) * 16)
        return {
            "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": self.flux3_unet, "weight_dtype": "default"}},
            "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": FLUX3_CLIP, "type": "flux3"}},
            "upsampler_clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": FLUX3_UPSAMPLER, "type": "flux3"}},
            "vae_loader": {"class_type": "VAELoader", "inputs": {"vae_name": FLUX3_VAE}},
            "upsample": {"class_type": "TextGenerate", "inputs": {
                "clip": ["upsampler_clip", 0], "prompt": prompt, "system_prompt": instructions,
                "max_length": FLUX3_UPSAMPLE_MAX_TOKENS, "sampling_mode": "on",
                "sampling_mode.temperature": 1.0, "sampling_mode.top_k": 1, "sampling_mode.top_p": 0.95,
                "sampling_mode.min_p": 0.0, "sampling_mode.repetition_penalty": 1.05,
                "sampling_mode.seed": int(seed) % (2 ** 63), "sampling_mode.presence_penalty": 1.5,
                "thinking": False, "use_default_template": True, "mtp": "off"}},
            "positive": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": ["upsample", 0]}},
            "negative": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": ""}},
            "latent": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
            "sampler": {"class_type": "KSampler", "inputs": {
                "seed": seed, "steps": n, "cfg": 1.0, "sampler_name": "er_sde", "scheduler": "simple",
                "denoise": 1.0, "model": ["unet", 0], "positive": ["positive", 0],
                "negative": ["negative", 0], "latent_image": ["latent", 0]}},
            "vae": {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]}},
            "save": {"class_type": "SaveImage", "inputs": {"filename_prefix": "guaardvark-flux3-klein", "images": ["vae", 0]}},
        }

    def _build_ideogram4_workflow(
        self, *, prompt: str, width: int, height: int, seed: int, steps: int,
        cfg: float, lora_names: list[str] | None = None,
    ) -> dict:
        """The official Comfy-Org Ideogram 4 text-to-image graph
        (image_ideogram4_t2i_int8): the conditional transformer through
        CFGOverride, the unconditional transformer on the negative pass of
        DualModelGuider, the negative being the prompt's conditioning zeroed,
        Ideogram4Scheduler's logit-normal sigmas, euler, EmptyFlux2LatentImage.

        Steps default to the template's Default preset (20); 12 and 48 use the
        Turbo and Quality presets' mu/std, other counts the nearest preset's.
        cfg defaults to the template's 7. A prompt that is an Ideogram caption
        goes to the encoder as given; any other is laid out as one by the local
        chat model first (ideogram_caption.write_caption), since the model's
        safety filter blocks most plain prompts. LoRAs chain model-only on the
        conditional transformer, which is the one ai-toolkit trains. Sides snap
        to multiples of 16, at least 256."""
        from backend.services.ideogram_caption import CaptionUnavailable, write_caption
        n = int(steps) if steps and int(steps) > 0 else IDEO4_DEFAULT_STEPS
        _, mu, std = min(IDEO4_PRESETS.values(), key=lambda p: abs(p[0] - n))
        guidance = float(cfg) if cfg is not None and float(cfg) > 0 else IDEO4_DEFAULT_CFG
        w = max(256, (int(width) // 16) * 16)
        h = max(256, (int(height) // 16) * 16)
        try:
            caption = write_caption(prompt, w, h)
        except CaptionUnavailable as e:
            raise RuntimeError(
                f"Ideogram 4 needs its prompt written as a caption, and that failed: {e} "
                "Paste a JSON caption as the prompt, or check that the chat model runs."
            ) from e
        model_src = ["unet", 0]
        loras = {}
        for i, name in enumerate(lora_names or []):
            nid = f"lora_{i}"
            loras[nid] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {"model": model_src, "lora_name": name, "strength_model": self._lora_strength_for(name)},
            }
            model_src = [nid, 0]
        late_cfg, late_start, late_end = IDEO4_LATE_CFG
        return {
            "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": self.ideogram4_unet, "weight_dtype": "default"}},
            "uncond_unet": {"class_type": "UNETLoader", "inputs": {"unet_name": IDEO4_UNCOND, "weight_dtype": "default"}},
            **loras,
            "late_cfg": {"class_type": "CFGOverride", "inputs": {
                "model": model_src, "cfg": late_cfg, "start_percent": late_start, "end_percent": late_end}},
            "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": IDEO4_CLIP, "type": "ideogram4", "device": "default"}},
            "vae_loader": {"class_type": "VAELoader", "inputs": {"vae_name": IDEO4_VAE}},
            "positive": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["clip", 0], "text": caption}},
            "negative": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["positive", 0]}},
            "guider": {"class_type": "DualModelGuider", "inputs": {
                "model": ["late_cfg", 0], "model_negative": ["uncond_unet", 0],
                "positive": ["positive", 0], "negative": ["negative", 0], "cfg": guidance}},
            "latent": {"class_type": "EmptyFlux2LatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
            "noise": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed) % (2 ** 63)}},
            "sampler_select": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
            "scheduler": {"class_type": "Ideogram4Scheduler", "inputs": {
                "steps": n, "width": w, "height": h, "mu": mu, "std": std}},
            "sampler": {"class_type": "SamplerCustomAdvanced", "inputs": {
                "noise": ["noise", 0], "guider": ["guider", 0], "sampler": ["sampler_select", 0],
                "sigmas": ["scheduler", 0], "latent_image": ["latent", 0]}},
            "vae": {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]}},
            "save": {"class_type": "SaveImage", "inputs": {"filename_prefix": "guaardvark-ideogram4", "images": ["vae", 0]}},
        }

    def _build_moss_edit_workflow(
        self, *, src_name: str, instruction: str, steps: int, cfg: float, seed: int,
        lora_stack: list | None = None,
    ) -> dict:
        """The official Comfy-Org MOSS-Image edit graph (image_moss_image_edit):
        the photo scaled to ~1 MP on a 16 px grid, MOSS-Image SFT with the edit
        LoRA at 1.0 and skip-layer guidance on block 22, TextEncodeMOSSImageEdit
        for both conditionings (the photo and the VAE as reference), a FLUX.2
        latent the scaled photo's size, KSampler euler/normal. The decoded
        result is resized to the photo's own width and height. ``lora_stack``
        (MOSS-Image LoRAs, ``_edit_lora_stack``) chains after the edit LoRA."""
        lora_nodes, model_ref = self._chain_loras(["edit_lora", 0], lora_stack)
        edit_inputs = {"clip": ["clip", 0], "edit_format": "Moss-Image-Edit", "image_strength": 1.0,
                       "images.image_0": ["scaled", 0], "vae": ["vae_loader", 0]}
        return {
            "src": {"class_type": "LoadImage", "inputs": {"image": src_name}},
            "scaled": {"class_type": "ImageScaleToTotalPixels", "inputs": {
                "image": ["src", 0], "upscale_method": "lanczos", "megapixels": 1.0, "resolution_steps": 16}},
            "size": {"class_type": "GetImageSize", "inputs": {"image": ["scaled", 0]}},
            "latent": {"class_type": "EmptyFlux2LatentImage", "inputs": {
                "width": ["size", 0], "height": ["size", 1], "batch_size": 1}},
            "unet": {"class_type": "UNETLoader", "inputs": {"unet_name": self.moss_unet, "weight_dtype": "default"}},
            "edit_lora": {"class_type": "LoraLoaderModelOnly", "inputs": {
                "model": ["unet", 0], "lora_name": MOSS_EDIT_LORA, "strength_model": 1.0}},
            **lora_nodes,
            "slg": {"class_type": "SkipLayerGuidanceDiTSimple", "inputs": {
                "model": model_ref, "double_layers": "", "single_layers": "22",
                "start_percent": 0.0, "end_percent": 1.0}},
            "clip": {"class_type": "CLIPLoader", "inputs": {"clip_name": MOSS_CLIP, "type": "moss_image"}},
            "vae_loader": {"class_type": "VAELoader", "inputs": {"vae_name": MOSS_VAE}},
            "positive": {"class_type": "TextEncodeMOSSImageEdit", "inputs": {**edit_inputs, "prompt": instruction}},
            "negative": {"class_type": "TextEncodeMOSSImageEdit", "inputs": {**edit_inputs, "prompt": MOSS_NEGATIVE}},
            "sampler": {"class_type": "KSampler", "inputs": {
                "seed": seed, "steps": int(steps), "cfg": float(cfg), "sampler_name": "euler",
                "scheduler": "normal", "denoise": 1.0, "model": ["slg", 0],
                "positive": ["positive", 0], "negative": ["negative", 0], "latent_image": ["latent", 0]}},
            "vae": {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]}},
            **restore_size_nodes(["vae", 0], ["src", 0]),
            "save": {"class_type": "SaveImage", "inputs": {"filename_prefix": "guaardvark-moss-edit", "images": ["out_scale", 0]}},
        }

    def comfy_torch_version(self) -> tuple | None:
        """(major, minor) of the PyTorch the running ComfyUI reports, or None."""
        try:
            stats = requests.get(f"{self.comfy_url}/system_stats", timeout=5).json()
            raw = str((stats.get("system") or {}).get("pytorch_version") or "")
            parts = raw.split("+")[0].split(".")
            return int(parts[0]), int(parts[1])
        except Exception:  # noqa: BLE001 — unknown is not a refusal
            return None

    def check_flux3_torch(self, model: str | None) -> None:
        """Refuse a FLUX 3 Klein render on a ComfyUI whose PyTorch is too old for
        its prompt upsampler to finish in reasonable time (FLUX3_MIN_TORCH)."""
        if FLUX3_TAG not in (model or "").lower():
            return
        ver = self.comfy_torch_version()
        if ver is not None and ver < FLUX3_MIN_TORCH:
            raise RuntimeError(
                f"FLUX 3 Image Klein needs ComfyUI on PyTorch {FLUX3_MIN_TORCH[0]}.{FLUX3_MIN_TORCH[1]} "
                f"or newer: its prompt upsampler runs about 100 times slower on the PyTorch "
                f"{ver[0]}.{ver[1]} this ComfyUI uses. Run ComfyUI from its own environment on a newer PyTorch, "
                f"or pick another model."
            )

    def comfy_version(self) -> tuple | None:
        """(major, minor) of the ComfyUI release the running server reports, or None."""
        try:
            stats = requests.get(f"{self.comfy_url}/system_stats", timeout=5).json()
            raw = str((stats.get("system") or {}).get("comfyui_version") or "")
            parts = raw.lstrip("v").split(".")
            return int(parts[0]), int(parts[1])
        except Exception:  # noqa: BLE001 — unknown is not a refusal
            return None

    def check_graph_comfy_version(self, model: str | None) -> None:
        """Refuse a render on a ComfyUI older than the floor the graph's registry
        entry declares (min_comfyui). Unknown versions are not refused."""
        tag = _graph_tag(model)
        if tag is None:
            return
        from backend.services.comfyui_version import refusal
        label, registry_id = _GRAPHS[tag]
        message = refusal(registry_id, label)
        if message:
            raise RuntimeError(message)

    def check_text_encoder_files(self, filenames) -> None:
        """Raise before queueing when the running ComfyUI does not list a text
        encoder picked for this render, instead of ComfyUI's "Value not in list"
        naming every file it has. Not probed when nothing was picked or the
        server cannot be asked; its own validation then speaks."""
        wanted = [f for f in (filenames or ()) if f]
        if not wanted:
            return
        info = self._object_info(fresh=True)
        if not info:
            return
        listed = set(_input_choices(info, "DualCLIPLoader", "clip_name1"))
        missing = [f for f in wanted if f not in listed]
        if missing:
            raise RuntimeError(_failure(
                K.COMPANION_MISSING,
                f"ComfyUI does not list the text encoder {', '.join(missing)} in models/clip or "
                "models/text_encoders. Install it in Manage Image Models, or restart ComfyUI "
                "if it was copied there by hand.",
            ))

    def required_node_classes(self, model: str | None) -> tuple:
        """Node classes a model's graph needs beyond ComfyUI's long-standing core."""
        ml = (model or "").lower()
        if H3S_TAG in ml:
            return tuple(H3S_NODES)
        if MOSS_TAG in ml:
            return tuple(MOSS_NODES)
        if IDEO4_TAG in ml:
            return tuple(IDEO4_NODES)
        if FLUX3_TAG in ml:
            return tuple(FLUX3_NODES)
        if QWEN21_TAG in ml:
            return tuple(QWEN21_NODES)
        return ()

    def check_graph_nodes(self, model: str | None) -> None:
        """Raise before queueing when the running ComfyUI lacks a node the
        model's graph uses; the message names the ComfyUI version that has it.
        A graph that declares no nodes is not probed for."""
        required = self.required_node_classes(model)
        if not required:
            return
        missing = self.missing_node_classes(required)
        if missing:
            from backend.services.comfyui_version import min_comfyui
            label, registry_id = _GRAPHS[_graph_tag(model) or QWEN21_TAG]
            floor = min_comfyui(registry_id)
            needs = f"ComfyUI {floor[0]}.{floor[1]} or newer" if floor else "a newer ComfyUI"
            raise RuntimeError(
                f"{label} needs {needs}: the running ComfyUI has no "
                f"{', '.join(missing)} node. Update the ComfyUI plugin and try again."
            )

    def _build_pulid_workflow(
        self, *, src_image_name: str | None = None, prompt: str, width: int, height: int,
        steps: int, seed: int, weight: float | None = None, start_at: float | None = None,
        end_at: float | None = None, unet_dtype: str | None = None,
        node_variant: str | None = "pulid_flux", src_image_names: list[str] | None = None,
        people: list[dict] | None = None, lora_stack: list | None = None, inside: dict | None = None,
    ) -> dict:
        """The PuLID-FLUX graph. Defaults are the product's; the keyword
        overrides are the likeness experiment's switches (see
        scripts/experiments/pulid_matrix.py).

        Several ``src_image_names`` go to the apply node as one batch, which
        averages their identity embeddings; they must already share a size
        (face_reference.batch_references).

        ``people`` places more than one identity, or one on part of the
        picture: each ``{"names": [...], "weight": w, "mask": name}`` gets its
        own apply node, chained, and its identity only where its mask (an
        uploaded grayscale picture, white = this face) is. The first person
        keeps the single-person node names.

        ``lora_stack`` (FLUX.1 LoRAs, ``_edit_lora_stack``) chains model-only on
        the UNET, before the identity is applied.

        ``inside`` (``{"scene", "mask"}``, two uploaded pictures) samples only the
        white part of the mask, with the scene around it, instead of a new picture."""
        if people is None:
            names = list(src_image_names or ([src_image_name] if src_image_name else []))
            people = [{"names": names, "weight": weight, "mask": None}]
        if not people or not all(p.get("names") for p in people):
            raise ValueError("a PuLID graph needs at least one reference image per person")
        start_at = _identity_default('start_at', start_at)
        end_at = _identity_default('end_at', end_at)
        n = max(int(steps), PULID_MIN_STEPS)
        variant = resolve_pulid_node_variant(node_variant)
        weight_dtype = resolve_pulid_unet_dtype(unet_dtype)
        start_at = float(start_at)
        end_at = float(end_at)
        if not (0.0 <= start_at <= 1.0 and 0.0 <= end_at <= 1.0 and start_at <= end_at):
            raise ValueError(f"start_at/end_at must satisfy 0 <= start_at <= end_at <= 1, got {start_at}/{end_at}")

        nodes, model_ref = self._chain_loras(["unet", 0], lora_stack)
        for k, person in enumerate(people):
            tag = "" if k == 0 else f"p{k + 1}_"
            names = list(person["names"])
            if len(names) == 1:
                nodes[f"{tag}load"] = {"class_type": "LoadImage", "inputs": {"image": names[0]}}
                reference = [f"{tag}load", 0]
            else:
                batch_inputs = {}
                for i, name in enumerate(names):
                    nodes[f"{tag}load_{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
                    batch_inputs[f"images.image{i}"] = [f"{tag}load_{i}", 0]
                nodes[f"{tag}references"] = {"class_type": "BatchImagesNode", "inputs": batch_inputs}
                reference = [f"{tag}references", 0]
            apply_id = "apply" if k == 0 else f"apply_{k + 1}"
            inputs = {
                "model": model_ref,
                "pulid_flux": ["pulid", 0],
                "eva_clip": ["eva", 0],
                "face_analysis": ["insight", 0],
                "image": reference,
                "weight": float(_identity_default('weight', person.get("weight"))),
                "start_at": start_at,
                "end_at": end_at,
                "unique_id": "pulid_apply" if k == 0 else f"pulid_apply_{k + 1}",
            }
            if person.get("mask"):
                nodes[f"{tag}mask"] = {"class_type": "LoadImageMask",
                                       "inputs": {"image": person["mask"], "channel": "red"}}
                inputs["attn_mask"] = [f"{tag}mask", 0]
            nodes[apply_id] = {"class_type": variant["apply_class"], "inputs": inputs}
            model_ref = [apply_id, 0]
        latent = ["latent", 0]
        if inside:
            nodes["scene"] = {"class_type": "LoadImage", "inputs": {"image": inside["scene"]}}
            nodes["scene_latent"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["scene", 0], "vae": ["vae_loader", 0]}}
            nodes["heads"] = {"class_type": "LoadImageMask", "inputs": {"image": inside["mask"], "channel": "red"}}
            nodes["masked"] = {"class_type": "SetLatentNoiseMask", "inputs": {"samples": ["scene_latent", 0], "mask": ["heads", 0]}}
            latent = ["masked", 0]

        return {
            "unet": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": self.flux_dev_unet, "weight_dtype": weight_dtype},
            },
            "clip": {
                "class_type": "DualCLIPLoader",
                "inputs": {"clip_name1": FLUX_DEV_T5, "clip_name2": self.flux_clip, "type": "flux"},
            },
            "vae_loader": {"class_type": "VAELoader", "inputs": {"vae_name": self.flux_vae}},
            "pulid": {"class_type": "PulidFluxModelLoader", "inputs": {"pulid_file": PULID_FLUX_FILE}},
            "insight": {"class_type": "PulidFluxInsightFaceLoader", "inputs": {"provider": "CPU"}},
            "eva": {"class_type": "PulidFluxEvaClipLoader", "inputs": {}},
            **nodes,
            "pos": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["clip", 0]}},
            "guid": {"class_type": "FluxGuidance", "inputs": {"conditioning": ["pos", 0], "guidance": FLUX_DEV_GUIDANCE}},
            "neg": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["clip", 0]}},
            **({} if inside else {"latent": {
                "class_type": "EmptySD3LatentImage",
                "inputs": {"width": int(width), "height": int(height), "batch_size": 1},
            }}),
            "sampler": {
                "class_type": "KSampler",
                "inputs": {
                    "seed": seed, "steps": n, "cfg": 1.0,
                    "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0,
                    "model": model_ref, "positive": ["guid", 0],
                    "negative": ["neg", 0], "latent_image": latent,
                },
            },
            "vae": {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]}},
            "save": {"class_type": "SaveImage", "inputs": {"filename_prefix": "identity-pulid", "images": ["vae", 0]}},
        }

    @staticmethod
    def _edit_gpu_session(op_id: str, gpu_wait: dict | None, **session_kwargs):
        """The GPU claim for an edit: refuse when busy, or wait when the caller asks.

        ``gpu_wait`` is ``{"wait_s", "on_wait", "should_stop"}``; chat passes it so
        a second edit queues behind the first instead of failing.
        """
        from backend.services.gpu_resource_policy import gpu_session, gpu_session_when_free
        from backend.services.job_types import JobKind
        if gpu_wait and gpu_wait.get("wait_s"):
            return gpu_session_when_free(
                JobKind.VIDEO_RENDER, op_id,
                wait_s=gpu_wait["wait_s"],
                on_wait=gpu_wait.get("on_wait"),
                should_stop=gpu_wait.get("should_stop"),
                **session_kwargs,
            )
        return gpu_session(JobKind.VIDEO_RENDER, op_id, on_busy="raise", **session_kwargs)

    def _step_bridge(self, workflow: dict):
        """ComfyUI's step progress, relayed onto this work's footer entry
        (footer_jobs; gpu_session opens one when nothing else did). None when
        the thread's entry belongs to other code, or the relay is off."""
        try:
            from backend.services import footer_jobs
            from backend.services.comfyui_progress_bridge import ComfyUIProgressBridge
            entry = footer_jobs.current()
            if entry is None:
                return None
            bridge = ComfyUIProgressBridge()
            bridge.client_id = _uuid_hex()
            bridge.start(
                client_id=bridge.client_id, process_id=entry.process_id, comfy_url=self.comfy_url,
                workflow=workflow, max_seconds=self.QUEUE_TIMEOUT_S + self.RENDER_CEILING_S, process_type=entry.process_type,
                message_prefix=f"{entry.title}: ",
            )
            return bridge
        except Exception:  # noqa: BLE001 - progress only; the render goes on without it
            logger.debug("no step progress for this image job", exc_info=True)
            return None

    def _run_edit_graph(self, workflow: dict, output_path: str, *, job: str, vram_mb: int, timeout: int,
                        gpu_wait: dict | None = None, should_stop=None) -> str:
        should_stop = self._job_stop(should_stop)
        with self._edit_graphs_session(job, vram_mb, gpu_wait):
            return self._render_edit_graph(workflow, output_path, timeout=timeout, should_stop=should_stop)

    @staticmethod
    def _job_stop(should_stop=None):
        """``should_stop``, or the tool job's own: one that was asked to stop cancels its prompt."""
        from backend.services import tool_jobs
        return tool_jobs.stop_requested if should_stop is None and tool_jobs.in_job() else should_stop

    def _edit_graphs_session(self, job: str, vram_mb: int, gpu_wait: dict | None):
        """The GPU claim around one or more edit graphs."""
        return self._edit_gpu_session(
            f"{job}_{_uuid_hex()[:8]}", gpu_wait,
            evict_ollama=True, free_comfyui=True,
            vram_estimate_mb=vram_mb, require_fit=True, cross_process=True,
        )

    def _render_edit_graph(self, workflow: dict, output_path: str, *, timeout: int, should_stop=None) -> str:
        """One graph's first picture, saved to ``output_path``. Call inside ``_edit_graphs_session``."""
        from backend.services.gpu_resource_policy import raise_if_stopped
        raise_if_stopped(should_stop, "before ComfyUI was given the graph")
        bridge = self._step_bridge(workflow)
        try:
            prompt_id = self._queue(workflow, client_id=bridge.client_id if bridge else None)
            if not prompt_id:
                raise RuntimeError(_failure(K.NODE_ERROR, "ComfyUI did not accept the image workflow"))
            outputs = self._wait(prompt_id, timeout=timeout, should_stop=should_stop, bridge=bridge)
        finally:
            if bridge is not None:
                bridge.stop(wait=True)
        if outputs is None:
            raise RuntimeError(_failure(K.RENDER_TIMEOUT, f"ComfyUI image job timed out (prompt {prompt_id})"))
        result = self._fetch_first_image(outputs, output_path)
        if result is None:
            raise RuntimeError(_failure(K.OUTPUT_MISSING, f"ComfyUI produced no image for prompt {prompt_id}"))
        return result

    def _outpaint_qwen(
        self, *, image_path: str, instruction: str, output_path: str, steps: int, cfg: float, seed: int,
        pad: dict, gpu_wait: dict | None, lora_stack: list,
    ) -> str:
        """Add ``pad`` pixels around a photo, painted to go on from it.

        Small drafts decide what the margins show: where the model puts a limb or
        a line past the photo's edge is settled by the seed, and some seeds miss.
        Drafts on successive seeds from ``seed`` are measured against the photo
        (outpaint_join.mismatch) until one meets it; the best is then finished at
        the model's working size, and the photo's own pixels are laid back. The
        numbers are the registry entry's ``outpaint``.

        ``instruction`` can ask for what the photo leaves no room for: boots under
        a close portrait came out as a shrunken body behind the face on every
        seed. When every draft with it misses, the photo is continued without it
        and ``last_words_left_out`` is True.
        """
        import tempfile
        from PIL import Image, ImageOps
        from backend.services import outpaint_join
        tune = {"draft_megapixels": 0.5, "drafts": 4, "good_join": 1.5, "finish_denoise": 0.6, **QWEN_OUTPAINT}
        with Image.open(image_path) as opened:
            photo = ImageOps.exif_transpose(opened).convert("RGB")
        canvas = outpaint_join.Canvas.around(photo, pad)
        # The words are a sentence of their own: behind "The new area shows:" every margin got all of it.
        words = (instruction or "").strip()
        if words:
            words = words[0].upper() + words[1:] + ("" if words[-1] in ".!?" else ".")
        should_stop = self._job_stop()
        with tempfile.TemporaryDirectory(prefix="outpaint_") as folder, \
                self._edit_graphs_session("chat_qwen_outpaint", _registry_vram("qwen-image-edit"), gpu_wait):

            def send(picture) -> str:
                path = os.path.join(folder, f"outpaint_{_uuid_hex()[:12]}.png")
                picture.save(path)
                name = self._upload_image_to_comfyui(path)
                if not name:
                    raise RuntimeError("Failed to upload the picture to ComfyUI")
                return name

            shown = photo.copy()
            shown.thumbnail((1024, 1024), Image.LANCZOS)
            shown = send(shown)

            def paint(on, size, name, said, **sampling):
                workflow = self._build_qwen_outpaint_workflow(
                    canvas=send(on), mask=send(outpaint_join.mask(canvas, size)), photo=shown,
                    reference=send(outpaint_join.reference(photo, canvas, size)),
                    instruction=f"{QWEN_OUTPAINT_INSTRUCTION} {said}".strip(), cfg=cfg, lora_stack=lora_stack, **sampling)
                path = self._render_edit_graph(workflow, os.path.join(folder, f"{name}.png"), timeout=600, should_stop=should_stop)
                with Image.open(path) as made:
                    return made.convert("RGB")

            size = canvas.sampled(tune["draft_megapixels"], QWEN_EDIT_WORK_GRID)
            best = None
            attempts = [(words, seed + i) for i in range(int(tune["drafts"]))]
            if words:
                attempts += [("", seed), ("", seed + 1)]
            for i, (said, at_seed) in enumerate(attempts):
                if words and not said and best[0] <= OUTPAINT_MISSED_JOIN:
                    break
                draft = paint(outpaint_join.start(photo, canvas, size), size, f"draft{i}", said,
                              steps=round(steps * 0.6), seed=at_seed)
                missed = outpaint_join.mismatch(draft, photo, canvas)
                logger.info("Outpaint draft %s, seed %s: mismatch %.2f", i + 1, at_seed, missed)
                if best is None or missed < best[0]:
                    best = (missed, at_seed, draft, said)
                if missed <= tune["good_join"]:
                    break
            self.last_words_left_out = bool(words) and not best[3]
            self.last_join = best[0]
            size = canvas.sampled(QWEN_EDIT_WORK_MEGAPIXELS, QWEN_EDIT_WORK_GRID)
            first = outpaint_join.lay_back(best[2], photo, canvas, grain=False)
            finished = paint(first.resize(size, Image.LANCZOS), size, "finished", best[3],
                             steps=round(steps * 0.8), seed=best[1], denoise=tune["finish_denoise"])
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        outpaint_join.lay_back(finished, photo, canvas).save(output_path)
        logger.info("Qwen-Image-Edit outpaint complete: %s", output_path)
        return output_path

    def edit_image_qwen(
        self, *, image_paths: list[str], instruction: str, output_path: str,
        steps: int | None = None, cfg: float = 2.5, seed: int = 42, pad: dict | None = None,
        gpu_wait: dict | None = None, loras: list | None = None, mask: dict | None = None,
    ) -> str:
        """Instruction edit on Qwen-Image-Edit. ``steps`` below the registry floor is
        raised to it; ``last_steps`` and ``last_steps_notice`` say what was rendered.
        ``loras`` (``{"path", "strength"}`` each) stack on the model. ``mask``
        (``{"noise", "blend"}`` file paths, edit_area_masks) keeps the edit to
        a painted area of the first picture. ``pad`` (pixels per side) outpaints it
        instead; ``instruction`` then says what the new area shows, and may be empty."""
        if not self.qwen_edit_installed():
            from backend.services.image_editing_packs import missing_message
            raise RuntimeError(_failure(K.MODEL_NOT_INSTALLED, missing_message("edit_image")))
        self._require_up(f"ComfyUI not reachable at {self.comfy_url} — cannot edit image")
        lora_stack = self._edit_lora_stack(loras)
        if pad and any(int(pad.get(side) or 0) > 0 for side in ("left", "right", "top", "bottom")):
            if not image_paths or not os.path.exists(image_paths[0] or ""):
                raise RuntimeError(f"Source image not found: {image_paths[0] if image_paths else None}")
            self.last_steps, self.last_steps_notice = edit_steps(
                steps, floor=QWEN_EDIT_MIN_STEPS, default=QWEN_EDIT_MIN_STEPS, label="Qwen-Image-Edit")
            return self._outpaint_qwen(
                image_path=image_paths[0], instruction=instruction, output_path=output_path, steps=self.last_steps,
                cfg=cfg, seed=seed, pad=pad, gpu_wait=gpu_wait, lora_stack=lora_stack)
        names = []
        for p in image_paths:
            if not p or not os.path.exists(p):
                raise RuntimeError(f"Source image not found: {p}")
            name = self._upload_image_to_comfyui(p)
            if not name:
                raise RuntimeError("Failed to upload the source image to ComfyUI")
            names.append(name)
        mask_names = None
        if mask:
            mask_names = {}
            for key in ("noise", "blend"):
                mask_names[key] = self._upload_image_to_comfyui(mask[key])
                if not mask_names[key]:
                    raise RuntimeError("Failed to upload the painted area to ComfyUI")
        self.last_steps, self.last_steps_notice = edit_steps(
            steps, floor=QWEN_EDIT_MIN_STEPS, default=QWEN_EDIT_MIN_STEPS, label="Qwen-Image-Edit")
        workflow = self._build_qwen_edit_workflow(
            src_names=names, instruction=instruction,
            steps=self.last_steps, cfg=cfg, seed=seed, lora_stack=lora_stack, mask=mask_names,
        )
        result = self._run_edit_graph(
            workflow, output_path, job="chat_qwen_edit",
            vram_mb=_registry_vram("qwen-image-edit"), timeout=600, gpu_wait=gpu_wait,
        )
        logger.info("Qwen-Image-Edit complete: %s", result)
        return result

    def edit_image_moss(
        self, *, image_path: str, instruction: str, output_path: str,
        steps: int | None = None, cfg: float | None = None, seed: int = 42,
        gpu_wait: dict | None = None, loras: list | None = None,
    ) -> str:
        """Instruction edit of one photo on MOSS-Image with its edit LoRA. No step
        count renders the template's 30; a given one is used as given. ``loras``
        (``{"path", "strength"}`` each, MOSS-Image LoRAs) stack after the edit LoRA."""
        if not self.moss_edit_installed():
            from backend.services.image_editing_packs import missing_message
            raise RuntimeError(_failure(K.MODEL_NOT_INSTALLED, missing_message("edit_image")))
        self._require_up(f"ComfyUI not reachable at {self.comfy_url} — cannot edit image")
        if not image_path or not os.path.exists(image_path):
            raise RuntimeError(f"Source image not found: {image_path}")
        missing = self.missing_node_classes(("TextEncodeMOSSImageEdit", "SkipLayerGuidanceDiTSimple"))
        if missing:
            raise RuntimeError(
                "MOSS-Image Edit needs ComfyUI 0.43 or newer: the running ComfyUI has no "
                f"{', '.join(missing)} node. Update the ComfyUI plugin and try again."
            )
        lora_stack = self._edit_lora_stack(loras)
        name = self._upload_image_to_comfyui(image_path)
        if not name:
            raise RuntimeError("Failed to upload the source image to ComfyUI")
        self.last_steps, self.last_steps_notice = edit_steps(
            steps, floor=0, default=MOSS_EDIT_DEFAULT_STEPS, label="MOSS-Image Edit")
        workflow = self._build_moss_edit_workflow(
            src_name=name, instruction=instruction, steps=self.last_steps,
            cfg=float(cfg) if cfg else MOSS_EDIT_DEFAULT_CFG, seed=seed, lora_stack=lora_stack,
        )
        result = self._run_edit_graph(
            workflow, output_path, job="chat_moss_edit",
            vram_mb=_registry_vram("moss-image-edit"), timeout=600, gpu_wait=gpu_wait,
        )
        logger.info("MOSS-Image Edit complete: %s", result)
        return result

    # ── image to 3D (TRELLIS.2) ───────────────────────────────────────
    def trellis2_installed(self) -> bool:
        """The whole pack: TRELLIS.2, its encoder, both VAEs and the cut-out model."""
        try:
            from backend.services.image_editing_packs import pack_by_id, pack_installed
            pack = pack_by_id("trellis2-int8")
            if pack is not None:
                return pack_installed(pack)
        except Exception:  # noqa: BLE001 - fall back to the registry entries
            logger.debug("TRELLIS.2 pack check unavailable", exc_info=True)
        from backend.services.video_model_registry import install_plan
        return all(self._registry_installed(eid) for eid in install_plan("trellis2-int8"))

    def _build_trellis2_workflow(self, *, src_name: str, prefix: str, seed: int) -> dict:
        """The image-to-3D graph: cut-out, structure, shape, upsampled shape,
        texture, remesh, a vertex-colour GLB, a UV-textured GLB, and a lit and
        a clay front preview. Values come from image_to_3d_data.PRESET."""
        from backend.services import image_to_3d_data as d
        P, F, V = d.PRESET, d.FILES, d.PREVIEW
        s_struct, s_shape, s_tex = d.seeds_from(seed)
        st, sh, hr, tx, rm = P["structure"], P["shape"], P["shape_hr"], P["texture"], P["remesh"]
        tex = P["texture_size"]

        def ks(model, stage, seed_value, spec):
            return {"class_type": "KSampler", "inputs": {
                "model": [model, 0], "positive": [stage, 0], "negative": [stage, 1],
                "latent_image": [stage, 2], "seed": seed_value, "steps": spec["steps"],
                "cfg": spec["cfg"], "sampler_name": spec["sampler"],
                "scheduler": spec["scheduler"], "denoise": 1.0}}

        def camera(yaw):
            return {"class_type": "CreateCameraInfo", "inputs": {
                "mode": "orbit", "mode.yaw": yaw, "mode.pitch": 0.0, "mode.distance": V["distance"],
                "target_x": 0.0, "target_y": 0.0, "target_z": 0.0, "roll": 0.0,
                "fov": V["fov"], "zoom": 1.0, "camera_type": "perspective"}}

        def render(mesh, mode):
            return {"class_type": "RenderMesh", "inputs": {
                "mesh": [mesh, 0], "mode": mode, "width": V["size"], "height": V["size"],
                "background": V["background"], "camera_info": ["cam_front", 0]}}

        g = {
            "load_image": {"class_type": "LoadImage", "inputs": {"image": src_name}},
            "bg_model": {"class_type": "LoadBackgroundRemovalModel",
                         "inputs": {"bg_removal_name": F["cutout"]}},
            "bg_mask": {"class_type": "RemoveBackground",
                        "inputs": {"bg_removal_model": ["bg_model", 0], "image": ["load_image", 0]}},
            "crop": {"class_type": "ImageCropToMask", "inputs": {
                "images": ["load_image", 0], "masks": ["bg_mask", 0], "width": P["crop"],
                "height": P["crop"], "pad_factor": 1.0, "grow_mask": 0, "background": "#000000"}},
            "save_crop": {"class_type": "SaveImage",
                          "inputs": {"images": ["crop", 0], "filename_prefix": f"{prefix}_cutout"}},

            "unet": {"class_type": "UNETLoader",
                     "inputs": {"unet_name": F["unet"], "weight_dtype": "default"}},
            "model": {"class_type": "ModelAttentionBackend",
                      "inputs": {"model": ["unet", 0], "attention": P["attention"]}},
            "dino": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": F["image_encoder"]}},
            "shape_vae": {"class_type": "VAELoader", "inputs": {"vae_name": F["shape_vae"]}},
            "tex_vae": {"class_type": "VAELoader", "inputs": {"vae_name": F["texture_vae"]}},
            "cond": {"class_type": "Trellis2Conditioning",
                     "inputs": {"clip_vision_model": ["dino", 0], "image": ["crop", 0]}},

            "cfg_struct": {"class_type": "CFGOverride", "inputs": {
                "model": ["model", 0], "cfg": 1.0, "start_percent": st["cfg_override_start"],
                "end_percent": 1.0}},
            "rescale_struct": {"class_type": "RescaleCFG",
                               "inputs": {"model": ["cfg_struct", 0], "multiplier": st["rescale"]}},
            "shift_struct": {"class_type": "ModelSamplingSD3",
                             "inputs": {"model": ["rescale_struct", 0], "shift": st["shift"]}},
            "empty_struct": {"class_type": "EmptyTrellis2LatentStructure", "inputs": {"batch_size": 1}},
            "ks_struct": {"class_type": "KSampler", "inputs": {
                "model": ["shift_struct", 0], "positive": ["cond", 0], "negative": ["cond", 1],
                "latent_image": ["empty_struct", 0], "seed": s_struct, "steps": st["steps"],
                "cfg": st["cfg"], "sampler_name": st["sampler"], "scheduler": st["scheduler"],
                "denoise": 1.0}},
            "dec_struct": {"class_type": "VaeDecodeStructureTrellis2", "inputs": {
                "samples": ["ks_struct", 0], "vae": ["shape_vae", 0], "resolution": st["resolution"]}},

            "shape_stage": {"class_type": "Trellis2ShapeStage", "inputs": {
                "positive": ["cond", 0], "negative": ["cond", 1], "voxel": ["dec_struct", 0]}},
            "cfg_shape": {"class_type": "CFGOverride", "inputs": {
                "model": ["model", 0], "cfg": 1.0, "start_percent": sh["cfg_override_start"],
                "end_percent": 1.0}},
            "rescale_shape": {"class_type": "RescaleCFG",
                              "inputs": {"model": ["cfg_shape", 0], "multiplier": sh["rescale"]}},
            "ks_shape512": ks("rescale_shape", "shape_stage", s_shape, sh),
            "upsample": {"class_type": "Trellis2UpsampleStage", "inputs": {
                "positive": ["shape_stage", 0], "negative": ["shape_stage", 1],
                "shape_latent": ["ks_shape512", 0], "vae": ["shape_vae", 0],
                "target_resolution": hr["resolution"]}},
            "ks_shape_hr": ks("rescale_shape", "upsample", s_shape, hr),

            "tex_stage": {"class_type": "Trellis2TextureStage", "inputs": {
                "positive": ["upsample", 0], "negative": ["upsample", 1],
                "shape_latent": ["ks_shape_hr", 0]}},
            "ks_tex": ks("model", "tex_stage", s_tex, tx),

            "dec_shape": {"class_type": "VaeDecodeShapeTrellis",
                          "inputs": {"samples": ["ks_shape_hr", 0], "vae": ["shape_vae", 0]}},
            "dec_tex": {"class_type": "VaeDecodeTextureTrellis", "inputs": {
                "samples": ["ks_tex", 0], "vae": ["tex_vae", 0], "shape_subdivides": ["dec_shape", 1]}},

            "mesh_info": {"class_type": "GetMeshInfo", "inputs": {"mesh": ["dec_shape", 0]}},
            "remesh": {"class_type": "RemeshMesh", "inputs": {
                "mesh": ["mesh_info", 0], "resolution": rm["resolution"], "sign_mode": rm["sign_mode"],
                "sign_mode.qef": False, "sign_mode.drop_inverted_components": False,
                "sign_mode.drop_enclosed_components": False, "band": 1.0, "project_back": 0.0,
                "fix_poles": False, "smooth_iters": rm["smooth_iters"],
                "drop_small_components": rm["drop_small_components"],
                "precluster_max_verts": 20000000}},
            "decimate": {"class_type": "DecimateMesh", "inputs": {
                "mesh": ["remesh", 0], "target_face_count": P["target_faces"],
                "placement_mode": "midpoint"}},
            "smooth": {"class_type": "MeshSmoothNormals",
                       "inputs": {"mesh": ["decimate", 0], "crease_angle": 180.0}},
            "paint": {"class_type": "PaintMesh",
                      "inputs": {"mesh": ["smooth", 0], "voxel_colors": ["dec_tex", 0]}},
            "save_vc": {"class_type": "SaveGLB",
                        "inputs": {"mesh": ["paint", 0], "filename_prefix": f"{prefix}_vc"}},

            "unwrap": {"class_type": "UnwrapMesh", "inputs": {
                "mesh": ["smooth", 0], "segmenter": "pec", "resolution": tex, "padding": 1,
                "weld_distance": 0.0002}},
            "bake": {"class_type": "BakeTextureFromVoxel", "inputs": {
                "mesh": ["unwrap", 0], "voxel_colors": ["dec_tex", 0], "texture_size": tex,
                "reference_mesh": ["dec_shape", 0]}},
            "apply_tex": {"class_type": "ApplyTextureToMesh", "inputs": {
                "mesh": ["unwrap", 0], "base_color": ["bake", 0], "metallic": ["bake", 1],
                "roughness": ["bake", 2]}},
            "smooth_tex": {"class_type": "MeshSmoothNormals",
                           "inputs": {"mesh": ["apply_tex", 0], "crease_angle": 180.0}},
            "save_tex": {"class_type": "SaveGLB",
                         "inputs": {"mesh": ["smooth_tex", 0], "filename_prefix": prefix}},

            "cam_front": camera(0.0),
            "render_preview": render("smooth_tex", "auto"),
            "save_preview": {"class_type": "SaveImage", "inputs": {
                "images": ["render_preview", 0], "filename_prefix": f"{prefix}_preview"}},
            "render_clay": render("smooth", "solid"),
            "save_clay": {"class_type": "SaveImage", "inputs": {
                "images": ["render_clay", 0], "filename_prefix": f"{prefix}_clay"}},
        }
        return g

    # SaveGLB / SaveImage node -> the key its file is returned under.
    _3D_OUTPUT_NODES = {
        "save_tex": ("3d", "glb"),
        "save_vc": ("3d", "glb_vertexcolor"),
        "save_preview": ("images", "preview_png"),
        "save_clay": ("images", "clay_png"),
        "save_crop": ("images", "cutout_png"),
    }
    _3D_SUFFIX = {"glb": ".glb", "glb_vertexcolor": "_vc.glb", "preview_png": "_preview.png",
                  "clay_png": "_clay.png", "cutout_png": "_cutout.png"}

    def _fetch_3d_outputs(self, outputs: dict, dest_dir, stem: str) -> dict:
        """Download the graph's files into ``dest_dir`` as ``<stem><suffix>``.
        ComfyUI lists a SaveGLB file under "3d" and a SaveImage file under
        "images"; each is taken from the node that saved it."""
        from backend.services.comfyui_video_generator import download_comfyui_view
        dest = Path(dest_dir)
        dest.mkdir(parents=True, exist_ok=True)
        got: dict = {}
        for node_id, (key, name) in self._3D_OUTPUT_NODES.items():
            for item in (outputs.get(node_id) or {}).get(key, []) or []:
                filename = item.get("filename")
                if not filename:
                    continue
                params = {"filename": filename, "type": item.get("type", "output")}
                if item.get("subfolder"):
                    params["subfolder"] = item["subfolder"]
                path = dest / f"{stem}{self._3D_SUFFIX[name]}"
                download_comfyui_view(f"{self.comfy_url}/view", params, path)
                got[name] = str(path)
                break
        return got

    def _run_3d_graph(self, workflow: dict, dest_dir, stem: str, *, gpu_wait: dict | None = None,
                      should_stop=None, timeout: int = 900) -> dict:
        import uuid as _uuid
        from backend.services.gpu_resource_policy import raise_if_stopped
        with self._edit_gpu_session(
            f"image_to_3d_{_uuid.uuid4().hex[:8]}", gpu_wait,
            evict_ollama=True, free_comfyui=True,
            vram_estimate_mb=_registry_vram("trellis2-int8", default=9500),
            require_fit=True, cross_process=True,
        ):
            raise_if_stopped(should_stop, "before ComfyUI was given the graph")
            bridge = self._step_bridge(workflow)
            try:
                prompt_id = self._queue(workflow, client_id=bridge.client_id if bridge else None)
                if not prompt_id:
                    raise RuntimeError(_failure(K.NODE_ERROR, "ComfyUI did not accept the 3D workflow"))
                outputs = self._wait(prompt_id, timeout=timeout, should_stop=should_stop, bridge=bridge)
            finally:
                if bridge is not None:
                    bridge.stop(wait=True)
            if outputs is None:
                raise RuntimeError(_failure(K.RENDER_TIMEOUT, f"ComfyUI 3D job timed out (prompt {prompt_id})"))
            files = self._fetch_3d_outputs(outputs, dest_dir, stem)
            if "glb" not in files:
                raise RuntimeError(_failure(K.OUTPUT_MISSING, f"ComfyUI produced no 3D model for prompt {prompt_id}"))
        return files

    def generate_3d_trellis2(
        self, *, image_path: str, output_dir, stem: str, seed: int,
        gpu_wait: dict | None = None, should_stop=None,
    ) -> dict:
        """One picture to a textured GLB with TRELLIS.2. Returns the paths of
        the files written into ``output_dir`` (glb, glb_vertexcolor,
        preview_png, clay_png, cutout_png), each named ``<stem><suffix>``."""
        from backend.services import image_to_3d_data as d
        if not self.trellis2_installed():
            from backend.services.image_editing_packs import missing_message
            raise RuntimeError(_failure(K.MODEL_NOT_INSTALLED, missing_message("generate_3d_model")))
        self._require_up(f"ComfyUI not reachable at {self.comfy_url} — cannot make a 3D model")
        if not image_path or not os.path.exists(image_path):
            raise RuntimeError(f"Source image not found: {image_path}")
        missing = self.missing_node_classes(d.NODE_CLASSES)
        if missing:
            raise RuntimeError(_failure(
                K.NODE_MISSING,
                "TRELLIS.2 needs ComfyUI 0.39 or newer: the running ComfyUI has no "
                f"{', '.join(missing)} node. Update the ComfyUI plugin and try again.",
            ))
        name = self._upload_image_to_comfyui(image_path)
        if not name:
            raise RuntimeError("Failed to upload the source image to ComfyUI")
        workflow = self._build_trellis2_workflow(
            src_name=name, prefix=f"guaardvark_3d/{stem}", seed=seed)
        files = self._run_3d_graph(workflow, output_dir, stem, gpu_wait=gpu_wait, should_stop=should_stop)
        self.last_workflow = workflow
        logger.info("TRELLIS.2 model complete: %s", files.get("glb"))
        return files

    def generate_with_identity(
        self, *, image_path: str, prompt: str, output_path: str,
        width: int = 768, height: int = 1024, steps: int = 20, seed: int = 42,
        weight: float | None = None, start_at: float | None = None, end_at: float | None = None,
        unet_dtype: str | None = None, node_variant: str | None = "pulid_flux",
        gpu_wait: dict | None = None, extra_image_paths: list[str] | None = None,
        face_box: list | None = None, second_person: dict | None = None, scene_only: bool = False,
        loras: list | None = None, scene: dict | None = None,
    ) -> str:
        """A new picture keeping the face of ``image_path`` (and of
        ``extra_image_paths``, averaged with it). A reference the node's face
        detector finds nothing in is refused here; the node would skip it and,
        with nothing left, render without the face while reporting success.

        In a scene with other people the identity would land on every face, so
        the work is done in two renders of one graph and seed. ``scene_only``
        renders it with every identity at weight 0: the people where the prompt
        put them, faces found by find_faces. The second render passes the face
        chosen for this person as ``face_box`` (render pixels), and optionally
        ``second_person`` ``{"paths": [...], "face_box": [...]}``; each identity
        is then masked to its face. PuLID starts at start_at (0.2), after the
        composition is set, so the second render keeps the first one's layout.

        The second render still changes more than those faces, so ``scene``
        (``{"path", "heads", "others", "new_take"}``, face boxes of the first
        render) lays that picture's own pixels back around the chosen heads
        (outpaint_join.lay_around_heads). With ``new_take`` the seed is not the
        scene's, which would draw another layout, so only the heads are sampled.

        ``loras`` (``{"path", "strength"}`` each, FLUX.1 LoRAs) stack on the
        UNET; both renders of a scene must be given the same ones."""
        start_at = _identity_default('start_at', start_at)
        end_at = _identity_default('end_at', end_at)
        persons = [{"paths": [image_path, *(p for p in (extra_image_paths or []) if p)],
                    "box": face_box, "weight": weight}]
        if second_person:
            persons.append({"paths": [p for p in second_person.get("paths") or [] if p],
                            "box": second_person.get("face_box"), "weight": second_person.get("weight", weight)})
        for person in persons:
            if not person["paths"]:
                raise RuntimeError("Every person needs at least one face photo")
            for path in person["paths"]:
                if not os.path.exists(path):
                    raise RuntimeError(f"Source image not found: {path}")
        # The identity path loads InsightFace weights no graph input names, so the
        # queue check cannot see them; the pack's install plan can.
        from backend.services.image_editing_packs import commercial_block_reason
        blocked = commercial_block_reason("pulid-flux")
        if blocked:
            raise RuntimeError(model_license.render_failure(blocked))
        if not self.pulid_installed():
            from backend.services.image_editing_packs import missing_message
            raise RuntimeError(_failure(K.MODEL_NOT_INSTALLED, missing_message("generate_identity")))
        self._require_up(f"ComfyUI not reachable at {self.comfy_url}")
        lora_stack = self._edit_lora_stack(loras)
        from backend.config import OUTPUT_DIR
        from backend.services.face_reference import (
            FaceCheckUnavailable, batch_references, crop_to_face, face_mask, find_faces,
        )
        inputs_dir = os.path.join(OUTPUT_DIR, "edit_inputs")

        def faces_in(path, original):
            try:
                found = find_faces(path)
            except FaceCheckUnavailable as e:
                raise RuntimeError(_failure(K.MODEL_NOT_INSTALLED, str(e)))
            if not found["count"]:
                raise RuntimeError(
                    f"No face was found in {os.path.basename(original)}. PuLID needs a clear, "
                    "front or three-quarter view of one face; use a photo where the face is "
                    "larger and in focus."
                )
            return found

        people = []
        for person in persons:
            single = []
            for original in person["paths"]:
                found = faces_in(original, original)
                single.append(original if found["count"] == 1
                              else crop_to_face(original, found["faces"][0]["box"], inputs_dir))
            prepared = batch_references(single, inputs_dir)
            if len(prepared) > 1:
                # Batching scales each photo down; the face must still be found.
                for original, path in zip(person["paths"], prepared):
                    faces_in(path, original)
            names = []
            for path in prepared:
                name = self._upload_image_to_comfyui(path)
                if not name:
                    raise RuntimeError("Failed to upload the face reference to ComfyUI")
                names.append(name)
            mask_name = None
            if person["box"] and not scene_only:
                mask_name = self._upload_image_to_comfyui(face_mask(person["box"], width, height, inputs_dir))
                if not mask_name:
                    raise RuntimeError("Failed to upload the face mask to ComfyUI")
            people.append({"names": names, "mask": mask_name,
                           "weight": 0.0 if scene_only else person["weight"]})
        inside = self._heads_only(scene, inputs_dir) if scene and scene.get("new_take") else None
        workflow = self._build_pulid_workflow(
            people=people, prompt=prompt, width=width, height=height, steps=steps, seed=seed,
            start_at=start_at, end_at=end_at, unet_dtype=unet_dtype, node_variant=node_variant,
            lora_stack=lora_stack, inside=inside,
        )
        result = self._run_edit_graph(
            workflow, output_path, job="chat_pulid",
            vram_mb=_registry_vram("pulid-flux"), timeout=600, gpu_wait=gpu_wait,
        )
        if scene:
            from PIL import Image
            from backend.services import outpaint_join
            with Image.open(result) as rendered, Image.open(scene["path"]) as kept:
                laid = outpaint_join.lay_around_heads(rendered, kept, scene["heads"], scene.get("others") or [])
            laid.save(result)
        logger.info("PuLID-FLUX identity %s complete: %s", "scene" if scene_only else "generate", result)
        return result

    def _heads_only(self, scene: dict, folder: str) -> dict:
        """``inside`` for the PuLID graph: the scene and a mask of its chosen heads, uploaded."""
        from PIL import Image
        from backend.services import outpaint_join
        with Image.open(scene["path"]) as kept:
            share = outpaint_join.head_share(kept.size, scene["heads"], scene.get("others") or [])
        path = os.path.join(folder, f"identity_mask_{_uuid_hex()[:12]}.png")
        Image.fromarray((share * 255).round().astype("uint8")).convert("RGB").save(path)
        names = {"scene": self._upload_image_to_comfyui(scene["path"]), "mask": self._upload_image_to_comfyui(path)}
        if not all(names.values()):
            raise RuntimeError("Failed to upload the scene to ComfyUI")
        return names

    def _build_kontext_workflow(self, *, src_image_name: str, instruction: str,
                                steps: int, guidance: float, seed: int,
                                lora_stack: list | None = None) -> dict:
        # Native ComfyUI Kontext graph (nodes verified present in this fork:
        # comfy_extras/nodes_flux.py + nodes_edit_model.py). We use CLIPTextEncode +
        # FluxGuidance + ReferenceLatent — NOT CLIPTextEncodeFlux, which bakes its own
        # guidance and would double-apply it alongside FluxGuidance. FLUX.1 LoRAs
        # (lora_stack, _edit_lora_stack) chain model-only on the UNET.
        lora_nodes, model_ref = self._chain_loras(["unet", 0], lora_stack)
        return {
            "unet": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": KONTEXT_UNET}},
            **lora_nodes,
            "clip": {"class_type": "DualCLIPLoader",
                     "inputs": {"clip_name1": self.flux_t5, "clip_name2": self.flux_clip, "type": "flux"}},
            "vae_loader": {"class_type": "VAELoader", "inputs": {"vae_name": self.flux_vae}},
            "load": {"class_type": "LoadImage", "inputs": {"image": src_image_name}},
            "scale": {"class_type": "FluxKontextImageScale", "inputs": {"image": ["load", 0]}},
            "encode": {"class_type": "VAEEncode", "inputs": {"pixels": ["scale", 0], "vae": ["vae_loader", 0]}},
            "pos": {"class_type": "CLIPTextEncode", "inputs": {"text": instruction, "clip": ["clip", 0]}},
            "ref": {"class_type": "ReferenceLatent", "inputs": {"conditioning": ["pos", 0], "latent": ["encode", 0]}},
            "guid": {"class_type": "FluxGuidance", "inputs": {"conditioning": ["ref", 0], "guidance": guidance}},
            "neg": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["pos", 0]}},
            "sampler": {"class_type": "KSampler",
                        "inputs": {"seed": seed, "steps": steps, "cfg": 1.0,
                                   "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0,
                                   "model": model_ref, "positive": ["guid", 0],
                                   "negative": ["neg", 0], "latent_image": ["encode", 0]}},
            "vae": {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0], "vae": ["vae_loader", 0]}},
            "save": {"class_type": "SaveImage", "inputs": {"filename_prefix": "edit-kontext", "images": ["vae", 0]}},
        }

    def edit_image(self, *, image_path: str, instruction: str, output_path: str,
                   steps: int | None = None, guidance: float = 2.5, seed: int = 42,
                   gpu_wait: dict | None = None, loras: list | None = None) -> str:
        """Instruction-guided edit of an existing image via FLUX.1 Kontext [dev].
        Honest failure if ComfyUI is down or the Kontext model isn't installed —
        never returns a fake/unedited image. No step count renders the registry entry's
        default_steps (Kontext is under-rendered at 20); a count that is given is used as
        given. ``last_steps`` says what was rendered.
        Guidance ~2.5 (do not exceed ~3.5 — over-bakes/identity-drift; cfg stays 1.0).

        Holds the GPU for the whole edit (exclusivity + evict Ollama + free ComfyUI UNDER
        the held lease) so the ~11GB Kontext load can't OOM against a resident chat model
        or a concurrent render — enforced HERE so no caller can bypass it."""
        if not os.path.exists(image_path):
            raise RuntimeError(f"Source image not found: {image_path}")
        if not self._kontext_installed():
            raise RuntimeError(
                f"FLUX.1 Kontext [dev] model not installed (expected "
                f"ComfyUI/models/unet/{KONTEXT_UNET}). Image editing is unavailable "
                f"until that model finishes downloading."
            )
        self._require_up(f"ComfyUI not reachable at {self.comfy_url} — cannot edit image")
        self.last_steps, self.last_steps_notice = edit_steps(steps, default=KONTEXT_DEFAULT_STEPS)
        lora_stack = self._edit_lora_stack(loras)
        import uuid as _uuid
        with self._edit_gpu_session(f"chat_edit_{_uuid.uuid4().hex[:8]}", gpu_wait,
                                    evict_ollama=True, free_comfyui=True,
                                    vram_estimate_mb=11000, require_fit=True, cross_process=True):
            src_name = self._upload_image_to_comfyui(image_path)
            if not src_name:
                raise RuntimeError("Failed to upload the source image to ComfyUI")
            workflow = self._build_kontext_workflow(
                src_image_name=src_name, instruction=instruction,
                steps=self.last_steps, guidance=guidance, seed=seed, lora_stack=lora_stack,
            )
            prompt_id = self._queue(workflow)
            if not prompt_id:
                raise RuntimeError(_failure(K.NODE_ERROR, "ComfyUI did not accept the Kontext edit workflow"))
            from backend.services import tool_jobs
            outputs = self._wait(prompt_id, should_stop=tool_jobs.stop_requested if tool_jobs.in_job() else None)
            if outputs is None:
                raise RuntimeError(_failure(K.RENDER_TIMEOUT, f"ComfyUI image edit timed out (prompt {prompt_id})"))
            result = self._fetch_first_image(outputs, output_path)
            if result is None:
                raise RuntimeError(_failure(K.OUTPUT_MISSING, f"ComfyUI produced no edited image for prompt {prompt_id}"))
        logger.info("Kontext edit complete: %s", result)
        return result

    # ── public API (ImageGenerator protocol) ──────────────────────────
    @staticmethod
    def _loras_on_zimage_graph(model: str | None, lora_paths: list[str]) -> bool:
        """Whether these LoRAs will render on the ComfyUI Z-Image graph under the
        opt-in. The LoRAs' family decides, as it does in _build_workflow, which
        moves Z-Image LoRAs onto this graph and SDXL or FLUX ones off it whatever
        the model says; the model name decides only when the family cannot be
        read (mixed or unknown bases)."""
        from backend.services.stills_pipeline import zimage_via_comfyui_enabled
        if not lora_paths or not zimage_via_comfyui_enabled():
            return False
        try:
            from backend.services.media_model_registry import resolve_inference_for_loras
            return resolve_inference_for_loras(lora_paths).get("family") == "zimage"
        except Exception:  # noqa: BLE001 — fall back to the model name below
            pass
        ml = (model or "").lower()
        return "zimage" in ml or "z-image" in ml

    def _preflight_loras(self, lora_paths: list[str], link: bool = True) -> None:
        """Check every LoRA is somewhere ComfyUI can load it from before the graph
        is queued: Guaardvark's Cast Library folder, ComfyUI's LoRA folder, or the
        list the running ComfyUI gives for its LoRA loaders.

        A missing file raises (INVALID_REQUEST) naming it. Rendering without it
        would hand back a picture without the character or style that was asked
        for, reported as a success; ComfyUI itself would refuse the graph with a
        bare 400.
        """
        if not lora_paths:
            return
        search_dirs = []
        try:
            # data/training/loras is the canonical storage for user-trained ones.
            from backend.config import STORAGE_DIR
            search_dirs.append(Path(STORAGE_DIR) / "training" / "loras")
        except Exception:
            pass
        loras_dir = _comfyui_loras_dir()
        if loras_dir is not None:
            search_dirs.append(loras_dir)

        missing = []
        from backend.services.comfyui_zimage_lora import moved_lora_problem
        for p in lora_paths:
            if not p:
                continue
            gone = moved_lora_problem(p) if isinstance(p, (str, os.PathLike)) else None
            if gone:
                # A LoRA moved into an external ComfyUI's folder whose volume is
                # not mounted: name the missing path, not ComfyUI's "not found".
                raise RuntimeError(_failure(K.INVALID_REQUEST, gone))
            # When Z-Image is routed through ComfyUI, make sure the trained LoRA is
            # linked into ComfyUI's models/loras so LoraLoaderModelOnly can find it.
            if link:
                try:
                    ensure_lora_in_comfyui(p)
                except Exception:
                    pass
            pth = Path(p)
            found = pth.exists()
            if not found:
                for d in search_dirs:
                    if (d / pth.name).exists():
                        pth = d / pth.name
                        found = True
                        break
            if found:
                from backend.utils.model_file_integrity import file_incomplete
                cut = file_incomplete(pth)
                if cut:
                    logger.warning("LoRA preflight: %s is incomplete (%s); the render will fail to load it", pth, cut)
            elif not self._comfy_lists_lora(p):
                missing.append(os.path.basename(os.fspath(p)))
        if missing:
            names = ", ".join(missing)
            raise RuntimeError(_failure(
                K.INVALID_REQUEST,
                f"LoRA {names} is missing: the file is not in Guaardvark's LoRA folders or "
                "ComfyUI's. Install it again in Manage Image Models, retrain it in the Cast "
                "Library, or take it off this render.",
            ))

    def _comfy_lists_lora(self, path) -> bool:
        """Whether the running ComfyUI lists ``path`` (by its name) for its LoRA
        loaders, which covers LoRA folders Guaardvark does not know about. True
        when ComfyUI cannot be asked: its own validation then has the last word."""
        info = self._object_info()
        if not info:
            return True
        raw = os.fspath(path)
        wanted = {raw, os.path.basename(raw)}
        listed: set[str] = set()
        for node in ("LoraLoader", "LoraLoaderModelOnly"):
            spec = info.get(node, {}).get("input", {}).get("required", {}).get("lora_name") or []
            if spec and spec[0] == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict):
                listed.update(str(x) for x in spec[1].get("options") or [])
            else:
                listed.update(_input_choices(info, node, "lora_name"))
        # No list to read (an unfamiliar answer): ComfyUI's validation decides.
        return not listed or bool(wanted & listed)

    def generate_image(
        self, *, prompt: str, loras: list[str] | None = None,
        output_path: str, width: int = 1024, height: int = 1024,
        negative_prompt: str | None = None, seed: int = 42,
        steps: int = 30, cfg: float = 7.0,
        steps_explicit: bool = False,
        model: str | None = None,  # e.g. keyframe_model from MV settings ("flux-schnell", "sdxl"...)
        admit_vram_mb: int | None = None,
        should_stop=None,
    ) -> str:
        """Render one still on the ComfyUI graph ``model`` names.

        ``admit_vram_mb`` claims the GPU for the render the way a chat edit does
        (refuse when busy, require the estimate to fit); callers that already
        hold a session (the batch runner) leave it None.

        ``should_stop`` is polled while the prompt waits and renders; True
        cancels this prompt only and raises RenderStopped.
        """
        self._require_up(
            f"ComfyUI not reachable at {self.comfy_url} — cannot generate the image"
        )

        effective_model = model or self.model
        # ComfyUI resolves LoRAs by basename within its loras search paths;
        # STORAGE_DIR/training/loras is added by plugins/comfyui/guaardvark_model_paths.yaml.
        lora_paths = [p for p in (loras or []) if p]
        # Nothing below may read, inspect or link a file from outside the LoRA
        # library; bare names pass for ComfyUI to look up.
        from backend.services.lora_library_paths import LoraOutsideLibrary, require_library_loras
        try:
            require_library_loras(lora_paths, _comfyui_loras_dir())
        except LoraOutsideLibrary as e:
            raise RuntimeError(_failure(K.INVALID_REQUEST, str(e))) from None
        loras_dir = _comfyui_loras_dir()
        lora_names = [comfy_lora_load_name(p, loras_dir) for p in lora_paths]
        # Full paths for media_model_registry sidecar lookup in _build_workflow.
        self._last_lora_paths = lora_paths

        zimage_loras = self._loras_on_zimage_graph(effective_model, lora_paths)
        # Refuses a LoRA that is not on disk. The Z-Image graph links its own
        # files below, under names that cannot collide.
        self._preflight_loras(lora_paths, link=not zimage_loras)
        if zimage_loras:
            # Refuses a file ComfyUI would apply only in part, and renames a
            # layout it cannot read into a copy it can (comfyui_zimage_lora).
            from backend.services.comfyui_zimage_lora import comfy_lora_names
            lora_names = comfy_lora_names(lora_paths, _comfyui_loras_dir())
        self.lora_strengths.update({
            name: self._lora_path_strengths[str(path)]
            for path, name in zip(lora_paths, lora_names) if str(path) in self._lora_path_strengths
        })

        # Align model tag with LoRA base when possible (SDXL vs FLUX).
        if lora_paths:
            try:
                from backend.services.media_model_registry import resolve_inference_for_loras
                info = resolve_inference_for_loras(lora_paths)
                if info.get("comfy_model_tag"):
                    effective_model = info["comfy_model_tag"]
                # Z-Image family is applied via the model-only LoRA chain in the
                # Z-Image workflow branch; no refusal needed.
            except RuntimeError:
                raise
            except Exception:
                pass

        workflow = self._build_workflow(
            prompt=prompt,
            negative=negative_prompt or DEFAULT_NEGATIVE,
            lora_names=lora_names,
            width=width, height=height, seed=seed, steps=steps, cfg=cfg,
            model=effective_model,
            steps_explicit=steps_explicit,
        )
        self.check_graph_nodes(effective_model)
        self.check_flux3_torch(effective_model)
        self.check_graph_comfy_version(effective_model)
        self.check_text_encoder_files(self.user_text_encoders.values())

        if admit_vram_mb:
            self._place_sdxl_model(workflow)
            result = self._run_edit_graph(
                workflow, output_path, job="stills_comfy", vram_mb=int(admit_vram_mb), timeout=self.RENDER_TIMEOUT_S,
                should_stop=should_stop,
            )
        else:
            from backend.services.gpu_resource_policy import raise_if_stopped
            raise_if_stopped(should_stop, "before ComfyUI was given the graph")
            self._place_sdxl_model(workflow)
            prompt_id = self._queue(workflow)
            if not prompt_id:
                raise RuntimeError(_failure(K.NODE_ERROR, "ComfyUI did not accept the image workflow"))

            outputs = self._wait(prompt_id, should_stop=should_stop)
            if outputs is None:
                raise RuntimeError(_failure(K.RENDER_TIMEOUT, f"ComfyUI image generation timed out (prompt {prompt_id})"))

            result = self._fetch_first_image(outputs, output_path)
            if result is None:
                raise RuntimeError(_failure(K.OUTPUT_MISSING, f"ComfyUI produced no image for prompt {prompt_id}"))

        # The steps the graph ran: a KSampler's, or the BasicScheduler's on
        # SamplerCustomAdvanced graphs (H3 stills) that have no KSampler.
        self.last_steps = next(
            (node["inputs"]["steps"] for node in workflow.values()
             if node.get("class_type") in ("KSampler", "BasicScheduler") and "steps" in node.get("inputs", {})),
            steps,
        )
        logger.info("Storyboard image generated (%d LoRAs): %s", len(lora_names), result)
        return result
