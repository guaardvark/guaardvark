"""Media model registry — single source of truth for stills + character LoRA bases.

Mirrors the philosophy of the Ollama model selector and video_model_registry:
profiles are declared here; Settings pick defaults; Cast/LoRA train + inference
must agree on `base_model_id` (no more silent "force SDXL when any LoRA").

Roles:
  - stills_t2i: default / chat / batch image generation
  - lora_train: character/environment/prop LoRA training target
  - max_quality: optional higher-ceiling stills (FLUX-dev)

Train backends are pluggable. Only backends with train_ready=True may run.
Z-Image is the product default; FLUX is max-quality; SDXL is legacy only.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

from backend.services import model_license

logger = logging.getLogger(__name__)

# ── Profile IDs (stable API / DB values) ─────────────────────────────────────
ZIMAGE_TURBO = "zimage-turbo"
FLUX_DEV = "flux-dev"
SDXL_LEGACY = "sdxl-legacy"
KREA2_TURBO = "krea2-turbo"
IDEOGRAM4 = "ideogram4"
MOSS_IMAGE = "moss-image"
FLUX3_KLEIN = "flux3-klein"
QWEN_IMAGE_21 = "qwen-image-21"
AUTO = "auto"

DEFAULT_STILLS_MODEL = ZIMAGE_TURBO
DEFAULT_CAST_TRAIN_BASE = ZIMAGE_TURBO
DEFAULT_MAX_QUALITY_MODEL = FLUX_DEV

# Setting keys (settings table via get_setting / save_setting)
SETTING_STILLS_MODEL = "media_stills_model"
SETTING_CAST_TRAIN_BASE = "media_cast_train_base"
SETTING_MAX_QUALITY_MODEL = "media_max_quality_model"

ENV_STILLS = "GUAARDVARK_STILLS_MODEL"
ENV_CAST_TRAIN = "GUAARDVARK_CAST_TRAIN_BASE"
ENV_MAX_QUALITY = "GUAARDVARK_MAX_QUALITY_MODEL"


MEDIA_MODEL_REGISTRY: dict[str, dict[str, Any]] = {
    ZIMAGE_TURBO: {
        "id": ZIMAGE_TURBO,
        # The base model's license (backend/services/model_license.py), read 2026-12-02.
        "license": model_license.APACHE_2,
        "name": "Z-Image Turbo",
        "description": (
            "Default stills + character LoRA base. Fast, strong prompt adherence, "
            "best daily-driver quality on 16GB GPUs."
        ),
        "family": "zimage",
        "roles": ["stills_t2i", "lora_train"],
        "recommended": True,
        "tier": "default",
        # Diffusers / offline_image_generator catalog key
        "offline_model_key": "zimage-turbo",
        "hf_id": "Tongyi-MAI/Z-Image-Turbo",
        "lora_format": "zimage",
        "inference_engine": "offline",  # offline_image_generator (+ future Comfy)
        "comfy_model_tag": None,
        "train_backend": "peft_zimage",
        "train_ready": True,
        "train_status_note": (
            "PEFT flow-matching LoRA on Z-Image Turbo, 1024 px on a 16 GB card. "
            "Install the Turbo training adapter on the Cast page for sharp results."
        ),
        # What a Cast training run uses when the person set nothing. Measured
        # 2026-11-19 on a 16 GB NVIDIA card, 31 pictures, with the training
        # adapter fused, renders on the trigger word alone (6 prompts x 3 seeds):
        # this recipe held the face, hair streaks, piercings and an arm sleeve;
        # the 512 px / rank 16 / attention-only recipe it replaces held none of
        # the marks. 1500 steps took 89 minutes (3.6 s a step) then; three runs on
        # another 16 GB card on 2026-12-28 and 29 took 6.0 to 6.1 s a step.
        "train_recipe": {
            "resolution": 1024,
            "rank": 32,
            "alpha": 32,
            "lora_targets": "attention_ffn",
            "base_storage": "float8",
            "steps_per_image": 80,
            "steps_min": 400,
            "steps_max": 1500,
            "seconds_per_step": 6.0,
        },
        # Z-Image Turbo is distilled; training straight on it erodes the
        # distillation and the LoRA renders soft (same measurement: without the
        # adapter only hair and lip colour survived). The adapter is fused into
        # the frozen base for training only; renders run on plain Turbo.
        "train_adapter": {
            "name": "Turbo training adapter",
            "hf_repo": "ostris/zimage_turbo_training_adapter",
            "filename": "zimage_turbo_training_adapter_v2.safetensors",
            "size_mb": 340,
            "license": "Apache-2.0",
            "env": "ZIMAGE_TURBO_TRAIN_ADAPTER",
        },
        # Peak 12818 MB for the trainer process (nvidia-smi, 0.5 s samples),
        # measured 2026-11-07 on a 16 GB NVIDIA card: 512 px, rank 16, bf16
        # transformer on the card for the whole run. The fit check adds 1 GB
        # headroom and the compositor reserve, so a 12 GB card is refused.
        "vram_train_mb": 12900,
        "vram_train_measured": "peak 12818 MB, 512 px, rank 16, 2026-11-07",
        # With the frozen base stored in float8: peak 10428 MB for the trainer
        # process (nvidia-smi, 0.5 s samples), measured 2026-11-21 on a 16 GB
        # NVIDIA card at 1024 px, rank 32, attention and feed-forward layers,
        # 1500 steps, memory reclaimed every 5 steps; 10288 and 10390 MB on two
        # earlier runs.
        "vram_train_mb_by_storage": {"float8": 10500},
        "vram_infer_mb": 11000,
        "order": 0,
    },
    FLUX_DEV: {
        "id": FLUX_DEV,
        # The base model's license (backend/services/model_license.py), read 2026-12-02.
        "license": model_license.FLUX_DEV_NON_COMMERCIAL,
        "name": "FLUX.1 Dev",
        "description": (
            "Max-quality stills / character path. Heavier, slower, stronger ceiling "
            "and mature LoRA ecosystem."
        ),
        "family": "flux",
        "roles": ["stills_t2i", "lora_train", "max_quality"],
        "recommended": False,
        "tier": "max_quality",
        "offline_model_key": None,  # Comfy path today
        "hf_id": "black-forest-labs/FLUX.1-dev",
        "lora_format": "flux",
        "inference_engine": "comfy",
        "comfy_model_tag": "flux-dev",
        "train_backend": "ai_toolkit_flux",
        "train_ready": False,
        "train_status_note": (
            "FLUX character training will use a dedicated recipe (quantized on 16GB). "
            "Not the product default — use for max-quality identity."
        ),
        "vram_train_mb": 14000,
        "vram_infer_mb": 12000,
        "order": 1,
    },
    KREA2_TURBO: {
        "id": KREA2_TURBO,
        # The base model's license (backend/services/model_license.py), read 2026-12-02.
        "license": model_license.KREA2_COMMUNITY,
        "name": "Krea 2 Turbo",
        "description": "Optional stills model. High quality but much slower than Z-Image on this box.",
        "family": "krea2",
        "roles": ["stills_t2i"],
        "recommended": False,
        "tier": "optional",
        "offline_model_key": "krea2-turbo",
        "hf_id": "krea/Krea-2-Turbo",
        "lora_format": None,  # not a cast train base
        "inference_engine": "offline",
        "comfy_model_tag": None,
        "train_backend": None,
        "train_ready": False,
        "train_status_note": "Not used for character LoRA training.",
        "vram_train_mb": 0,
        "vram_infer_mb": 14000,
        "order": 2,
    },
    IDEOGRAM4: {
        "id": IDEOGRAM4,
        "license": model_license.IDEOGRAM_NON_COMMERCIAL,
        "name": "Ideogram 4",
        "description": (
            "Character LoRA base with the best measured likeness on a 16 GB card. "
            "Trains with ai-toolkit (about 3 hours for 27 pictures); renders through ComfyUI."
        ),
        "family": "ideogram4",
        "roles": ["stills_t2i", "lora_train"],
        "recommended": False,
        "tier": "optional",
        # Training reads Ideogram's official fp8 diffusers weights (gated: accept
        # the license on Hugging Face) from this folder under the image models
        # directory; renders use the Comfy-Org split files (video registry
        # "ideogram4").
        "offline_model_key": None,
        "train_base_dir": "ideogram-ai--ideogram-4-fp8",
        "hf_id": "ideogram-ai/ideogram-4-fp8",
        # ai-toolkit encodes the captions with the stock bf16 Qwen3-VL-8B-Instruct
        # (Apache 2.0): the fp8 copy in Ideogram's repo is scaled in a format its
        # text-encoder loader does not read.
        "train_text_encoder_dir": "Qwen--Qwen3-VL-8B-Instruct",
        "train_text_encoder_hf_id": "Qwen/Qwen3-VL-8B-Instruct",
        # What Install on the Cast page fetches (cast_train_adapter), into the
        # image models directory. The second transformer is for rendering only.
        "train_downloads": [
            {"hf_repo": "ideogram-ai/ideogram-4-fp8", "dir": "ideogram-ai--ideogram-4-fp8",
             "ignore": ["unconditional_transformer/*", "assets/*"], "size_gb": 20.0, "gated": True},
            {"hf_repo": "Qwen/Qwen3-VL-8B-Instruct", "dir": "Qwen--Qwen3-VL-8B-Instruct", "size_gb": 17.5},
        ],
        "lora_format": "ideogram4",
        "inference_engine": "comfy",
        "comfy_model_tag": "ideogram4",
        "train_backend": "ai_toolkit",
        # The run's ai-toolkit settings (RealLoraTrainer._train_ai_toolkit): its
        # model class, the model block, and how each caption is written.
        "ai_toolkit": {
            "arch": "ideogram4",
            "model": {"quantize": True, "quantize_te": True, "low_vram": True},
            "caption_format": "ideogram4",
        },
        "train_ready": True,
        "train_status_note": (
            "ai-toolkit LoRA on Ideogram 4 (fp8 base, quantized, low-VRAM mode). "
            "Install on the Cast page fetches the training weights and ai-toolkit."
        ),
        # Steps from the comparison this base was chosen on (mesmer.tools, a
        # 16 GB NVIDIA card, fp8): best likeness at about 2,700 of 3,000 steps.
        # Pace measured 2026-12-07 on a 16 GB NVIDIA card, 27 pictures, buckets
        # 512/768/1024, rank 32, text embeddings cached: 2,700 steps in 2 h 50 min,
        # 3.8 s a step (3.3-3.5 s over the first 30).
        # A save is 212 MB at rank 32 and the optimizer state 215 MB; the same run
        # left 782 MB of saves and caches with one save kept, and two are kept now.
        "train_recipe": {
            "resolution": 1024,
            "rank": 32,
            "alpha": 32,
            "steps_per_image": 100,
            "steps_min": 1500,
            "steps_max": 3000,
            "seconds_per_step": 3.8,
            "save_every_steps": 250,
            "scratch_mb": 2000,
        },
        # Measured 2026-12-07, same run: the card peaked at 15920 MB with 2919 MB
        # held by other processes before it started, so ~13000 MB for the trainer,
        # reached when the 1024 bucket came up.
        "vram_train_mb": 13000,
        "vram_train_measured": "~13000 MB trainer peak (15920 MB card, 2919 MB others), 1024 px, rank 32, 2026-12-07",
        "vram_infer_mb": 13500,
        "order": 3,
    },
    MOSS_IMAGE: {
        "id": MOSS_IMAGE,
        "license": model_license.APACHE_2,
        "name": "MOSS-Image",
        "description": (
            "Character LoRA base for the model that letters posters and layouts exactly. "
            "Trains with ai-toolkit on the files MOSS-Image renders with; renders through ComfyUI."
        ),
        "family": "moss-image",
        # A Stills choice too: Image Gen renders it through ComfyUI (#689).
        "roles": ["stills_t2i", "lora_train"],
        "recommended": False,
        "tier": "optional",
        "offline_model_key": None,
        "hf_id": "OpenMOSS-Team/MOSS-Image-SFT",
        # Training reads ComfyUI's own files (video registry ids): the int8
        # transformer and the VAE the render graph loads, the int8 Qwen3.5
        # encoder and the tokenizer. Install on the Cast page fetches the ones
        # that are missing.
        "train_comfy_models": ["moss-image", "moss-image-vae", "moss-image-clip-int8",
                               "moss-image-tokenizer", "moss-image-encoder-config"],
        "lora_format": "moss_image",
        "inference_engine": "comfy",
        "comfy_model_tag": "moss-image",
        "train_backend": "ai_toolkit",
        # ai-toolkit's own defaults for this model (its UI and load test at the
        # pinned commit): 8-bit convrot for the transformer and the encoder,
        # shifted timesteps, and the LoRA kept off block 22, which the render's
        # negative pass skips.
        "ai_toolkit": {
            "arch": "moss_image",
            "model": {"quantize": True, "qtype": "convrot8", "quantize_te": True,
                      "qtype_te": "convrot8", "low_vram": True,
                      "model_kwargs": {"uncond_skip_layers": [22]}},
            "network_kwargs": {"ignore_if_contains": ["layers.22."]},
            "train": {"timestep_type": "shift"},
            "caption_format": "plain",
        },
        "train_ready": True,
        "train_status_note": (
            "ai-toolkit LoRA on MOSS-Image (int8 files, low-VRAM mode). "
            "Install on the Cast page fetches the training files and ai-toolkit."
        ),
        # Steps as for Ideogram 4, the other ai-toolkit base, until a comparison
        # on this base says otherwise. Pace measured 2026-12-08 on a 16 GB NVIDIA
        # card, 27 pictures, buckets 512/768/1024, rank 32, text embeddings
        # cached: steps 250 to 2,700 in 73 minutes with the load, 1.8 s a step
        # (1.65 s once running). That LoRA scored 0.74 on the identity check.
        # Measured again 2026-12-30 from the Cast page, same kind of card, 31
        # pictures: 2,200 steps in 1 h 58 min with the load, 3.2 s a step. The
        # slower figure is kept, since it sets how long a run may take.
        "train_recipe": {
            "resolution": 1024,
            "rank": 32,
            "alpha": 32,
            "steps_per_image": 100,
            "steps_min": 1500,
            "steps_max": 3000,
            "seconds_per_step": 3.2,
            "save_every_steps": 250,
            "scratch_mb": 2000,
        },
        # A 30-step run on 2026-12-07: the card peaked at 11654 MB with 1957 MB
        # held by other processes before it started, so about 9700 MB for the
        # trainer, reached while it loads. The full run held about 9800 MB on the
        # card in its steps. 800 MB is kept above the measured peak.
        "vram_train_mb": 10500,
        "vram_train_measured": "9697 MB trainer peak (11654 MB card, 1957 MB others), 1024 px, rank 32, 30 steps, 2026-12-07",
        "vram_infer_mb": 8200,
        "order": 4,
    },
    # Stills models Image Gen renders through ComfyUI only, choosable as the
    # Stills default like Ideogram 4 (#689). Not train bases: Guaardvark trains
    # no LoRA on them, and FLUX 3 Klein renders take no LoRAs yet. The license
    # records are the video registry entries' (a test keeps them the same).
    FLUX3_KLEIN: {
        "id": FLUX3_KLEIN,
        "license": model_license._record(
            "FLUX Kommunity License v1.0", None,
            "https://huggingface.co/black-forest-labs/flux-3-image-klein-comfy/blob/main/LICENSE.md",
            "conditional",
            "non-commercial, except that an organisation under US$5,000,000 annual revenue may "
            "run it to make pictures it uses commercially, with content filtering and AI disclosure"),
        "name": "FLUX 3 Image Klein",
        "description": (
            "BFL's FLUX 3 open-weights stills model with its prompt upsampler; renders through "
            "ComfyUI. No LoRAs."
        ),
        "family": "flux3-klein",
        "roles": ["stills_t2i"],
        "recommended": False,
        "tier": "optional",
        "offline_model_key": None,
        "hf_id": "black-forest-labs/flux-3-image-klein-comfy",
        "lora_format": None,
        "inference_engine": "comfy",
        "comfy_model_tag": "flux3-klein",
        "train_backend": None,
        "train_ready": False,
        "train_status_note": "Not used for character LoRA training.",
        "vram_train_mb": 0,
        "order": 5,
    },
    QWEN_IMAGE_21: {
        "id": QWEN_IMAGE_21,
        "license": model_license._record(
            "Qwen Research License", None,
            "https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE", "no",
            "Research and evaluation only; commercial use needs a license from Tongyi Lab."),
        "name": "Qwen-Image 2.1",
        "description": (
            "Prose prompts, lettering and native 2K stills; renders through ComfyUI."
        ),
        "family": "qwen-image-21",
        "roles": ["stills_t2i"],
        "recommended": False,
        "tier": "optional",
        "offline_model_key": None,
        "hf_id": "Qwen/Qwen-Image-2.1",
        "lora_format": None,
        "inference_engine": "comfy",
        "comfy_model_tag": "qwen-image-21",
        "train_backend": None,
        "train_ready": False,
        "train_status_note": "Not used for character LoRA training.",
        "vram_train_mb": 0,
        "order": 6,
    },
    SDXL_LEGACY: {
        "id": SDXL_LEGACY,
        # The base model's license (backend/services/model_license.py), read 2026-12-02.
        "license": model_license.OPENRAIL_PP_M,
        "name": "SDXL (Legacy)",
        "description": (
            "Deprecated identity base. Kept only so existing SDXL LoRAs and the "
            "current PEFT trainer still work until Z-Image/FLUX trainers ship."
        ),
        "family": "sdxl",
        "roles": ["stills_t2i", "lora_train"],
        "recommended": False,
        "tier": "legacy",
        "offline_model_key": "sd-xl",
        "hf_id": "stabilityai/stable-diffusion-xl-base-1.0",
        "lora_format": "kohya_sdxl",
        "inference_engine": "comfy",
        "comfy_model_tag": "sdxl",
        "train_backend": "peft_sdxl",
        "train_ready": True,  # only fully wired trainer today
        "train_status_note": "Legacy. Prefer Z-Image once its train backend is ready.",
        "vram_train_mb": 12000,
        "vram_train_measured": "not measured",
        "vram_infer_mb": 8000,
        "order": 99,
        "deprecated": True,
    },
}


# ── Render limits (read through backend/services/image_render_limits.py) ──────
#
# One row per family, then per-model rows keyed by the stills catalog id
# (OfflineImageGenerator.available_models) that name their family and override
# what differs. Fields:
#   max_side / max_pixel_area / min_side   canvas ceiling and floor (px)
#   dimension_alignment                   grid each side snaps to (px)
#   width / height                        canvas when a request names none
#   default_steps / min_steps             steps when none are given; the floor a
#                                         default or an agent may not go under
#   cfg_when_unset                        guidance when none is given
#   steps_range / cfg_range               the model's working envelope
#   min_dimensions                        smallest canvas the model is validated at
#   hard_clamp                            False: out-of-range values are kept and
#                                         warned about (quality slider owns them)
#   prompt_style                          "natural" (LLM encoder, prose) or "tags"
#   vram_mb / ram_gb                      admission price at 1 MP; *_slope_* add
#                                         per megapixel above that; ComfyUI
#                                         families are priced flat, with no slope
#   vram_mb_offload, offload_below_vram_gb  price on a card under the threshold,
#                                         where the pipeline runs with model offload
#   vram_mb_sequential,                   price with sequential offload, which the
#   sequential_at_or_below_vram_gb        pipeline uses on cards up to the threshold
#   group_offload_at_or_below_vram_gb     cards up to this size load with leaf-level
#                                         group offload (CUDA streams) instead of
#                                         sequential, priced at vram_mb_group when the
#                                         family has one, else at the row's vram_mb
#   group_offload_pin_rss_gb              peak process RAM with the pinned (fastest)
#                                         variant; it is used only when the growth to
#                                         that peak still leaves the render RAM stop
#                                         (system_load_gate.render_ram_stop_gb) free,
#                                         else the pipeline uses the low-RAM variant
#                                         (image_render_limits.family_still_vram_mb
#                                         reads all of these; nothing else prices a still)
#   engine                                "offline" (Diffusers) or "comfy"
#   starts_from_family                    the caller-side defaults are the family
#                                         row's unless GUAARDVARK_IMAGE_STRICT_LIMITS
#                                         is on (the model's own values are what the
#                                         validator recommends)


def _registry_vram_mb(model_id: str, default: int) -> int:
    """A ComfyUI family's admission price, read once from its registry entry so
    the number is declared in one place."""
    try:
        from backend.services.video_model_registry import vram_mb_for_model
        return int(vram_mb_for_model(model_id, default=default))
    except Exception:  # noqa: BLE001 — the registry import is environment-specific
        return default


IMAGE_FAMILY_SPECS: dict[str, dict[str, Any]] = {
    # Z-Image: official canvas ~512-2048 per side / ~2048^2 area. The long side
    # may reach 2688 so 16:9 2K packs (2688x1472, ~3.95 MP) fit under the area.
    # 9 steps / guidance 0.0 is the official HF recipe (9 steps -> 8 DiT
    # forwards, CFG distilled out). min_steps 2 measured 2026-09-13 on a 16 GB
    # card at 1024x1024, seed 1984, verbatim prompts, three scenes at 1-9 steps:
    # 1 step is visibly broken (grain, blank faces, smeared text), 2 is clean and
    # only slightly softer than 3-9. prompt_style "natural": Qwen3 encoder,
    # measured 2026-09-07 (tag suffixes read as scene content, 4/4 seeds).
    # vram 11000 with CPU model offload; ram 21.0 measured 2026-08-05 (peak RSS
    # 20.9-21.0 GB flat at 1024/1448/2048 after the unload-leak fixes; 16.3 GB
    # for one 1024 image on a 32 GB box). Slopes calibrated 2026-08-04 on a
    # 16 GB 4070 Ti SUPER, sequential offload with VAE tiling: 1448^2 peak
    # 12467 MB, 2048^2 peak 9534 MB.
    # max_prompt_tokens: how much of a prompt the offline pipeline encodes
    # (chat template included); the tokenizer drops the rest without a warning.
    # The diffusers default is 512. 1024 measured 2026-10-12 on a 16 GB card,
    # 1344x768, 9 steps, three seeds, same prompt and seed at 512 and 1024: five
    # objects named after token 512 appeared on 3/3 seeds at 1024 and 0/3 at 512,
    # with the same composition and no visible quality loss; a prompt under 512
    # gave the same picture (pixel-level noise only); ~0.3 s more, no VRAM change.
    # The transformer's caption positions run to 1536; nothing above 1024 tested.
    "zimage": {
        "max_side": 2688, "max_pixel_area": 2048 * 2048, "min_side": 256, "dimension_alignment": 16,
        "width": 1024, "height": 1024, "default_steps": 9, "min_steps": 2, "cfg_when_unset": 0.0,
        "prompt_style": "natural", "engine": "offline", "max_prompt_tokens": 1024,
        # How many characters of a Cast member's identity bible a picture with its
        # LoRA reads (cast_lock). None: all that max_prompt_tokens leaves after the
        # request. A family without the key reads DEFAULT_BIBLE_LOCK_MAX_CHARS (480),
        # as none but Z-Image Turbo has been compared. Measured 2027-01-01, two
        # members (653 and 805 characters), 1024², 9 steps, seed 1101, judged blind:
        # of 8 pairs at 480 and whole, whole was better in 8. Marks named after
        # character 480 (neck and hand tattoos, pearls, a watch) appeared, and a
        # bicycle and a raincoat went to the member instead of someone behind her.
        # ArcFace likeness to the photos: 0.68 at 480, 0.64 whole. Nothing longer
        # than 805 characters was tried. Head-to-toe pictures keep their own 280.
        "max_bible_chars": None,
        # The same for each of several members in one picture, where it is the other
        # way round. Measured 2027-01-01, the same two members together, seeds 1101,
        # 2202 and 3303: of nine marks looked for in each picture (tattoos, nose ring,
        # hoops, chains, lipstick, pearls, watch), 7 of 27 were on the wrong person at
        # 480 and 18 of 27 whole. A member beside a prop or a place was not compared.
        "max_bible_chars_shared": 480,
        "vram_mb": 11000, "ram_gb": 21.0, "vram_slope_mb_per_mp": 500, "ram_slope_gb_per_mp": 1.0,
        # vram_mb above is the model-offload price: the mode on cards over
        # group_offload_at_or_below_vram_gb and the one an unknown card is priced
        # for. Cards up to that size load with group offload (offline_image_generator)
        # and are priced at vram_mb_group, from the 2026-12-01 measurement below:
        # card 8.2 GB at 1024² and 9.8 GB at 2048², each including ~1.8 GB held by
        # other processes, so this pipeline's own peak was ~6.4 GB at 1 MP and ~8.0 GB
        # at 4.2 MP. 6400 plus the 500 MB/MP slope gives 8000 at 2048². That was the
        # pinned variant; the low-RAM variant music videos used on 2026-12-03 peaked
        # at 1165-2409 MB allocated at 1344x768, so the pinned figure covers both.
        "vram_mb_group": 6400,
        # Group offload, measured 2026-12-01 on a 16 GB 4070 Ti SUPER (62 GB RAM),
        # diffusers 0.43, bf16, cuDNN attention, VAE tiling, 9 steps, per image after
        # the first: sequential 23.3 s at 1024² (card ~4 GB, RSS 20.8 GB); group
        # pinned 9.8 s at 1024², 19.6 s at 1920x1088, 45.9 s at 2048² (card 8.2-9.8 GB
        # including ~1.8 GB of other processes, RSS 33.2-33.4 GB); group low-RAM
        # 16.8 s at 1024² (RSS 22.2 GB). Outputs pixel-identical to sequential (same
        # seed, max difference 0). Free RAM right after loading is not a guide: the
        # weights are memory-mapped and count as free until pinning copies them, and
        # a check made that way let the 8 GB render RAM stop abort step 0 twice.
        # With a Cast LoRA applied the pinned peak is higher: music-video keyframes
        # at 1344x768 with one LoRA peaked at RSS 36.5, 38.1 and 38.8 GB (2026-12-03),
        # and 33.5 let the render RAM stop abort step 0 twice, so the row carries the
        # LoRA peak plus a little room.
        "group_offload_at_or_below_vram_gb": 18.0, "group_offload_pin_rss_gb": 39.5,
        # Following a picture (picture_guide, the "zimage-control" pack): the
        # ControlNet's weights join the pipeline's in RAM and stream to the card a
        # layer at a time. Measured 2027-01-01 on a 16 GB card, 1024², 9 steps, group
        # offload low-RAM: peak 2519 MB allocated against 2447 without it, 23 s a
        # picture against 17. Strengths, one reference (a crouching skater) redrawn
        # as a fisherman: pose 0.7 followed loosely, 0.9 held the stance with clothes
        # from the prompt; depth 0.7 held it, 0.9 also carried over helmet and
        # skates; outline 0.5 was ignored, 0.7 kept every line, clothing included.
        # The same strengths then held on three more references (a seated cellist, two
        # boxers, a diner interior), one seed each. Sequential offload gave the same
        # pixels; model offload peaked at 13555 MB against 12374 without it.
        # The 1.9 GB "lite" file did not hold a pose at 0.8 or 1.0.
        "control": {
            "ram_gb": 6.3,
            "kinds": {
                "pose": {"strength": 0.9, "min": 0.7, "max": 1.0},
                "depth": {"strength": 0.7, "min": 0.6, "max": 1.0},
                "outline": {"strength": 0.7, "min": 0.6, "max": 1.0},
            },
        },
        # RAM when GUAARDVARK_ZIMAGE_USE_COMFYUI=1 sends Z-Image to ComfyUI: the
        # offline pipeline's ram_gb above is not loaded then. Measured 2026-12-10,
        # RX 7900 XTX (24 GB), 28 GB RAM, ComfyUI 0.46.0 in its own container with
        # --cache-none, z_image_turbo_bf16 + qwen_3_4b + ae, 1024², 9 steps: the
        # container's anonymous memory went from 2.9 GB idle to 13.6 GB, with and
        # without a Cast LoRA (+10.7 GB); system MemAvailable fell from ~22.0 GB to
        # 11.5 GB. Other card sizes and canvases not measured.
        "comfyui_ram_gb": 11.0,
    },
    # Krea 2: native 2K, same canvas as Z-Image. The family row is Turbo
    # (8 steps, CFG-free); Raw overrides below. Model-offload peak ~14 GB on a
    # 16 GB card (2026-07-11); sequential offload on cards up to 18 GB peaks at
    # ~10 GB. Also an LLM encoder (Qwen3-VL) but not A/B'd, so "tags".
    # max_prompt_tokens 512 is the Krea2Pipeline default; longer has not been tried.
    "krea2": {
        "max_side": 2688, "max_pixel_area": 2048 * 2048, "min_side": 256, "dimension_alignment": 16,
        "width": 1024, "height": 1024, "default_steps": 8, "cfg_when_unset": 0.0,
        "prompt_style": "tags", "engine": "offline", "max_prompt_tokens": 512,
        "vram_mb": 14000, "vram_mb_sequential": 10000, "sequential_at_or_below_vram_gb": 18.0,
        "ram_gb": 24.0, "vram_slope_mb_per_mp": 1000, "ram_slope_gb_per_mp": 1.0,
    },
    # FLUX.1-dev: design range ~0.1-2.0 MP (not 2048^2), through ComfyUI.
    # 28 steps / FluxGuidance 3.5 is the verified quality point.
    "flux": {
        "max_side": 1920, "max_pixel_area": 2_100_000, "min_side": 256, "dimension_alignment": 16,
        "width": 1024, "height": 1024, "default_steps": 28, "cfg_when_unset": 3.5,
        "prompt_style": "tags", "engine": "comfy",
        "vram_mb": 12000, "ram_gb": 16.0,
    },
    # Qwen-Image 2.1 through ComfyUI. Every number is the official Comfy-Org
    # template's (image_qwen_image_2_1_t2i: 1024x1024, 25 steps, cfg 1.0; its
    # usage note names native 2K output and sides in multiples of 32). No step
    # count below 25 has been compared, so there is no min_steps. vram_mb is the
    # registry entry's measured figure (video_model_registry "qwen-image-21");
    # ram_gb is sized from the files, not measured.
    # prompt_style "natural": a Qwen3-VL encoder reads prompts as prose.
    "qwen-image-21": {
        "max_side": 2048, "max_pixel_area": 2048 * 2048, "min_side": 256, "dimension_alignment": 32,
        "width": 1024, "height": 1024, "default_steps": 25, "cfg_when_unset": 1.0,
        "prompt_style": "natural", "engine": "comfy",
        "vram_mb": _registry_vram_mb("qwen-image-21", 9500), "ram_gb": 16.0,
    },
    # MOSS-Image through ComfyUI. Canvas, steps and cfg are the official
    # Comfy-Org template's (image_moss_image_t2i: 1024x1024, 25 steps, cfg 2.5,
    # er_sde/simple); the model's user guide recommends 1 to 2 MP and sides in
    # multiples of 16. vram_mb is the registry entry's figure.
    # prompt_style "natural": a Qwen3.5 encoder reads prompts as prose.
    "moss-image": {
        "max_side": 2048, "max_pixel_area": 2048 * 1024, "min_side": 512, "dimension_alignment": 16,
        "width": 1024, "height": 1024, "default_steps": 25, "cfg_when_unset": 2.5,
        "prompt_style": "natural", "engine": "comfy",
        "vram_mb": _registry_vram_mb("moss-image", 9500), "ram_gb": 16.0,
    },
    # FLUX 3 Image Klein (distilled) through ComfyUI. Steps and cfg are the
    # official distilled template's (image_flux3_klein_distilled_t2i: 15 steps,
    # cfg 1, er_sde/simple, 1024x1024; the docs give 4-16 steps). The template's
    # canvas is a ResolutionSelector at 1 MP; sides in multiples of 16.
    "flux3-klein": {
        "max_side": 2048, "max_pixel_area": 2048 * 1024, "min_side": 512, "dimension_alignment": 16,
        "width": 1024, "height": 1024, "default_steps": 15, "cfg_when_unset": 1.0,
        "prompt_style": "natural", "engine": "comfy",
        # ram_gb: what ComfyUI takes. Measured 2026-12-29, RX 7900 XTX (24 GB),
        # 28 GB RAM, ComfyUI 0.50.0 in its own container with --cache-none,
        # flux3-image-klein-int8-convrot, 1024², default steps: the container's
        # anonymous memory went from 1.9 GB idle to 8.5 GB for about 5 s while
        # loading (+6.6 GB); system MemAvailable fell to 13.9 GB. At 2048x1024,
        # the largest canvas the row allows, sampled the same way: 1.9 GB idle to
        # 7.6 GB (+5.7 GB), MemAvailable fell to 15.9 GB, 54 s in ComfyUI. The
        # flat 16.0 kept a 28 GB machine with 17.2 GB free waiting (#682). A
        # ComfyUI with its RAM cache on not measured.
        "vram_mb": _registry_vram_mb("flux3-klein", 9500), "ram_gb": 8.0,
    },
    # Ideogram 4 through ComfyUI. Steps and cfg are the official template's
    # Default preset (image_ideogram4_t2i_int8: 20 steps, DualModelGuider cfg 7,
    # 1024x1024); its scheduler accepts sides of 256 to 8192 in steps of 16 and
    # the model card gives 256-2048 px. vram_mb is the registry entry's figure.
    "ideogram4": {
        "max_side": 2048, "max_pixel_area": 2048 * 1024, "min_side": 256, "dimension_alignment": 16,
        "width": 1024, "height": 1024, "default_steps": 20, "cfg_when_unset": 7.0,
        "prompt_style": "natural", "engine": "comfy",
        "vram_mb": _registry_vram_mb("ideogram4", 9500), "ram_gb": 24.0,
    },
    # MiniMax H3 stills through ComfyUI (video_model_registry "minimax-h3-t2i",
    # where the measurements are). No CFG; sides in multiples of 32. The area is
    # capped at the largest canvas rendered (1024x1024; 1344x768 also measured)
    # and the short side at the smallest measured (768) until another size is
    # rendered. prompt_style "natural": the Qwen3-VL encoder reads prose.
    "minimax-h3-t2i": {
        "max_side": 1344, "max_pixel_area": 1024 * 1024, "min_side": 768, "dimension_alignment": 32,
        "width": 1024, "height": 1024, "default_steps": 30, "min_steps": 30, "cfg_when_unset": 0.0,
        "prompt_style": "natural", "engine": "comfy",
        # ram_gb: ComfyUI's resident RAM peaked at 27 GB on the H3 video render
        # that loads the same files (video_model_registry); not measured for stills.
        "vram_mb": _registry_vram_mb("minimax-h3-t2i", 11000), "ram_gb": 27.0,
    },
    # SDXL loads whole onto cards of 10 GB and up (vram_mb 8000: ~6.9 GB of fp16
    # weights plus the working set). Below that it runs with CPU model offload,
    # one component on the card at a time. vram_mb_offload measured 2026-10-07 on
    # an 8 GB GTX 1080 (torch 2.7.1, VAE tiling): peak allocated 5512 MB for
    # 1024^2 without guidance, 5593 MB with CFG 7.0 (the batch-of-two SD-XL path),
    # 5682 MB at 1280^2; the allocator reserved up to 6454 MB, which the admission
    # headroom covers. Loaded whole, the same card ran out of memory at 1024^2.
    "sdxl": {
        "max_side": 1536, "max_pixel_area": 1536 * 1536, "min_side": 256, "dimension_alignment": 16,
        "width": 1024, "height": 1024, "default_steps": 25, "cfg_when_unset": 7.0,
        "prompt_style": "tags", "engine": "offline",
        "vram_mb": 8000, "ram_gb": 10.0, "vram_slope_mb_per_mp": 1500, "ram_slope_gb_per_mp": 1.0,
        "offload_below_vram_gb": 10.0, "vram_mb_offload": 5700,
    },
    # Sana Sprint: 1-4 step DiT on a 32x DC-AE; the pipeline renders the nearest
    # ~1 MP aspect bin and resizes to the canvas asked, so the area stays at 1 MP.
    # Guidance is an embedded scale (one forward per step), not CFG. Measured
    # 2026-10-08 on an 8 GB GTX 1080 (torch 2.7.1, diffusers 0.41), 1024^2, model
    # CPU offload, fp32 transformer/VAE with a bf16 Gemma encoder. 1.6B (this row):
    # 10.8 s at 2 steps (1 step 10.9, 4 steps 13.3), peak 6429 MB standalone and
    # 6280 MB through the generator, peak RSS 18.9 GB. 2 steps was the cleanest of
    # 1/2/4 on three prompts; embedded guidance 2.5-8.0 all rendered clean (8.0
    # slightly flat). With the 1 GB admission margin the 1.6B just fits an idle
    # 8 GB card (~7.5 GB free); the 0.6B row carries its own, smaller price.
    "sana": {
        "max_side": 2048, "max_pixel_area": 1024 * 1024, "min_side": 512, "dimension_alignment": 32,
        "width": 1024, "height": 1024, "default_steps": 2, "cfg_when_unset": 4.5,
        "prompt_style": "tags", "engine": "offline",
        "vram_mb": 6450, "ram_gb": 19.0,
    },
    "sd": {
        "max_side": 768, "max_pixel_area": 768 * 768, "min_side": 256, "dimension_alignment": 16,
        "width": 512, "height": 512, "default_steps": 20, "cfg_when_unset": 7.5,
        "prompt_style": "tags", "engine": "offline",
        "vram_mb": 4000, "ram_gb": 6.0, "vram_slope_mb_per_mp": 800, "ram_slope_gb_per_mp": 0.5,
    },
}

IMAGE_MODEL_LIMITS: dict[str, dict[str, Any]] = {
    # CFG-distilled: the steps range is the recommended envelope, low end the
    # measured floor above; out-of-range values are warned about, not clamped.
    "zimage-turbo": {"family": "zimage", "steps_range": (2, 30), "cfg_range": (0.0, 2.0),
                     "min_dimensions": (512, 512), "hard_clamp": False},
    # 8 steps, the family's default, against the 9 an unset request used to take from
    # Z-Image: four prompts on the same seeds at 1024x1024 (2026-12-31) were equal in
    # faces, hands, lettering and fine metalwork.
    "krea2-turbo": {"family": "krea2", "steps_range": (4, 20), "cfg_range": (0.0, 1.0),
                    "min_dimensions": (512, 512), "hard_clamp": False},
    # Krea 2 Raw: the base checkpoint, ~52 steps / CFG 3.5.
    "krea2-raw": {"family": "krea2", "default_steps": 52, "cfg_when_unset": 3.5,
                  "steps_range": (20, 80), "cfg_range": (1.0, 7.0),
                  "min_dimensions": (512, 512), "hard_clamp": False},
    # FluxGuidance, not classic CFG. Heavy: batches run one image at a time.
    "flux-dev": {"family": "flux", "steps_range": (8, 50), "cfg_range": (1.0, 6.0),
                 "min_dimensions": (512, 512), "hard_clamp": False, "force_max_workers": 1},
    # The template's usage note: cfg stays 1.0 unless a negative prompt is used;
    # the official pipeline samples 40-50 steps, the template starts at 25.
    # cfg compared 2026-10-11 (1024x1024, 25 steps, seed 1984, with a negative
    # prompt): 3 and 5 render clean; 9 crushes the shadows to black and hardens
    # the contrast. The Studio slider stops at 5; a value typed through the API
    # still wins, so the range is not hard-clamped.
    "qwen-image-21": {"family": "qwen-image-21", "steps_range": (10, 50), "cfg_range": (1.0, 5.0),
                      "min_dimensions": (512, 512), "hard_clamp": False, "force_max_workers": 1},
    # The official settings: 50 steps at cfg 3.0 (user guide, Base), 25 at 2.5
    # (Comfy templates). Compared 2026-10-30 at 1024x1024, seed 1984, on a
    # lettered poster and a full-length portrait: 12, 16, 20, 25, 35 and 50 steps
    # all render the lettering exactly and the figure clean (12 a little
    # smoother); cfg 2.5, 3, 4.5 and 6 all render clean, higher adding contrast.
    # Distilled: cfg is fixed at 1 ("raising it does not help", ComfyUI docs).
    "flux3-klein": {"family": "flux3-klein", "steps_range": (4, 16), "cfg_range": (1.0, 1.0),
                    "min_dimensions": (512, 512), "hard_clamp": False, "force_max_workers": 1,
                    "distilled": True},
    # The template's presets: Turbo 12, Default 20, Quality 48 steps; cfg 7.
    "ideogram4": {"family": "ideogram4", "steps_range": (12, 48), "cfg_range": (3.0, 9.0),
                  "min_dimensions": (512, 512), "hard_clamp": False, "force_max_workers": 1},
    "moss-image": {"family": "moss-image", "steps_range": (12, 50), "cfg_range": (2.5, 6.0),
                   "min_dimensions": (512, 512), "hard_clamp": False, "force_max_workers": 1},
    # MiniMax H3 stills: 30 steps is the template's default and the only count
    # rendered clean (the template says fewer steps lose fine texture first; the
    # 8-step turbo LoRA garbled lettering, see video_model_registry). No CFG.
    "minimax-h3-t2i": {"family": "minimax-h3-t2i", "steps_range": (30, 50), "cfg_range": (0.0, 0.0),
                       "min_dimensions": (768, 768), "hard_clamp": False, "force_max_workers": 1},
    # SDXL: guidance above 9 renders black images, so its range is enforced.
    # 7.0, the family's default, against the 6.0 an unset request used to be corrected
    # to: twelve prompts on the same seeds, 25 steps at 1024x1024 (2026-12-31), came
    # out even. Two were better at 7 (a sign's lettering, a bow), two at 6 (a held
    # clipboard, a crowded figure), eight equal.
    "sd-xl": {"family": "sdxl", "steps_range": (20, 40), "cfg_range": (4.0, 9.0),
              "min_dimensions": (768, 768)},
    # distilled: adversarially distilled for its own Euler Ancestral (trailing)
    # scheduler, 1-4 steps, no guidance. It keeps that scheduler and samples inside
    # this row, not the base-SDXL correction (guidance 6, 25 steps, DPM++), which
    # rendered it over-sharpened and posterized at 5x the work; compared
    # 2026-10-07 at 512^2 and 1024^2.
    "sdxl-turbo": {"family": "sdxl", "starts_from_family": True, "default_steps": 4, "cfg_when_unset": 0.0,
                   "steps_range": (1, 4), "cfg_range": (0.0, 1.0), "min_dimensions": (768, 768),
                   "distilled": True},
    # distilled: samples with its own SCM scheduler inside this row. Out-of-range
    # steps are warned about, not clamped, so an unset or runaway count (the
    # Discord bot sends 9) takes the default instead of the range's top.
    "sana-sprint": {"family": "sana", "steps_range": (1, 4), "cfg_range": (2.5, 8.0),
                    "min_dimensions": (512, 512), "hard_clamp": False, "distilled": True},
    # The 0.6B's own price (vram_mb/ram_gb override the family's 1.6B figures):
    # peak allocated 5096 MB, the Gemma encoder's stage; peak RSS 15.3 GB. That
    # plus the 1 GB admission margin fits an idle 8 GB card with room to spare.
    "sana-sprint-0.6b": {"family": "sana", "steps_range": (1, 4), "cfg_range": (2.5, 8.0),
                         "min_dimensions": (512, 512), "hard_clamp": False, "distilled": True,
                         "vram_mb": 5100, "ram_gb": 15.5},
    "sd-1.5": {"family": "sd", "steps_range": (10, 50), "cfg_range": (1.0, 15.0),
               "min_dimensions": (512, 512)},
    # SD 1.5 fine-tunes, portrait-first canvases.
    "realistic-vision": {"family": "sd", "starts_from_family": True, "default_steps": 30, "cfg_when_unset": 8.0,
                         "steps_range": (25, 40), "cfg_range": (7.0, 10.0),
                         "min_dimensions": (512, 512), "width": 512, "height": 768},
    "epic-realism": {"family": "sd", "starts_from_family": True, "default_steps": 35, "cfg_when_unset": 7.5,
                     "steps_range": (30, 40), "cfg_range": (7.0, 9.0),
                     "min_dimensions": (512, 512), "width": 512, "height": 768},
}

def get_profile(model_id: str | None) -> Optional[dict[str, Any]]:
    if not model_id:
        return None
    mid = str(model_id).strip().lower()
    if mid in ("sd-xl", "sdxl", "sdxl-base", "sdxl-base-1.0"):
        mid = SDXL_LEGACY
    if mid in ("flux", "flux.1-dev", "flux1-dev"):
        mid = FLUX_DEV
    if mid in ("z-image-turbo", "zimage", "tongyi-mai/z-image-turbo"):
        mid = ZIMAGE_TURBO
    return MEDIA_MODEL_REGISTRY.get(mid)


def list_profiles(
    *,
    role: str | None = None,
    include_legacy: bool = True,
) -> list[dict[str, Any]]:
    rows = []
    for p in MEDIA_MODEL_REGISTRY.values():
        if role and role not in (p.get("roles") or []):
            continue
        if not include_legacy and p.get("deprecated"):
            continue
        rows.append(dict(p))
    rows.sort(key=lambda r: (r.get("order", 50), r.get("name") or ""))
    return rows


def resolve_stills_model(requested: str | None = None) -> str:
    """Resolve stills model id for generation (auto → Settings default)."""
    req = (requested or "").strip().lower()
    if req and req != AUTO:
        # Accept offline catalog keys that map into registry
        if req in MEDIA_MODEL_REGISTRY:
            return req
        p = get_profile(req)
        if p:
            return p["id"]
        # Pass through offline keys (realistic-vision, etc.) outside registry
        return req
    return get_stills_model_setting()


def get_stills_model_setting() -> str:
    # "auto" saved in the picker is no choice: answer with the product default,
    # as when nothing was saved, or sampling and prompt style would follow an
    # unknown family (SD defaults on a Z-Image render).
    val = _read_setting(SETTING_STILLS_MODEL, ENV_STILLS, DEFAULT_STILLS_MODEL)
    return DEFAULT_STILLS_MODEL if val == AUTO else val


def configured_stills_default() -> Optional[str]:
    """The Stills model a person chose in Settings > Generation (or set through
    GUAARDVARK_STILLS_MODEL), or None when nothing was chosen.

    get_stills_model_setting() answers "which model" and fills in the product
    default; this answers "did anyone choose one", which is what an Auto pick
    needs: a chosen model is honoured, an unchosen one leaves Auto to its own
    per-card routing. "auto" saved in the picker counts as no choice.
    """
    val = _read_setting(SETTING_STILLS_MODEL, ENV_STILLS, "")
    if not val or val == AUTO:
        return None
    return val


def stills_default_catalog_key(model_id: str) -> str:
    """The image catalog key a Stills profile id renders with (sdxl-legacy ->
    sd-xl, flux-dev -> flux-dev); ids outside the registry pass through."""
    p = get_profile(model_id)
    if not p:
        return (model_id or "").strip().lower()
    return p.get("offline_model_key") or p.get("comfy_model_tag") or p["id"]


def get_cast_train_base_setting() -> str:
    return _read_setting(SETTING_CAST_TRAIN_BASE, ENV_CAST_TRAIN, DEFAULT_CAST_TRAIN_BASE)


def get_max_quality_model_setting() -> str:
    return _read_setting(SETTING_MAX_QUALITY_MODEL, ENV_MAX_QUALITY, DEFAULT_MAX_QUALITY_MODEL)


def set_stills_model_setting(model_id: str) -> str:
    return _write_setting(SETTING_STILLS_MODEL, model_id, allow_auto=True)


def set_cast_train_base_setting(model_id: str) -> str:
    mid = _normalize_train_base(model_id)
    return _write_setting(SETTING_CAST_TRAIN_BASE, mid, allow_auto=False)


def set_max_quality_model_setting(model_id: str) -> str:
    mid = (model_id or DEFAULT_MAX_QUALITY_MODEL).strip().lower()
    if mid not in MEDIA_MODEL_REGISTRY:
        raise ValueError(f"Unknown max-quality model: {model_id}")
    return _write_setting(SETTING_MAX_QUALITY_MODEL, mid, allow_auto=False)


def _normalize_train_base(model_id: str) -> str:
    p = get_profile(model_id)
    if not p:
        raise ValueError(f"Unknown cast train base: {model_id}")
    if "lora_train" not in (p.get("roles") or []):
        raise ValueError(f"{p['id']} is not a character LoRA train base")
    return p["id"]


def _read_setting(key: str, env_name: str, default: str) -> str:
    try:
        from backend.utils.settings_utils import get_setting
        val = get_setting(key, default=None)
        if val:
            return str(val).strip().lower()
    except Exception:
        pass
    env = os.environ.get(env_name, "").strip().lower()
    if env:
        return env
    return default


def _write_setting(key: str, model_id: str, *, allow_auto: bool) -> str:
    mid = (model_id or "").strip().lower() or (AUTO if allow_auto else "")
    if allow_auto and mid == AUTO:
        pass
    elif mid not in MEDIA_MODEL_REGISTRY and not (allow_auto and mid == AUTO):
        # stills may use offline keys not in registry (e.g. realistic-vision)
        if not allow_auto:
            raise ValueError(f"Unknown model id: {model_id}")
    try:
        from backend.utils.settings_utils import save_setting
        save_setting(key, mid)
    except Exception as e:
        logger.warning("media_model_registry: save_setting(%s) failed: %s", key, e)
    return mid


def subject_base_model_id(subject) -> str:
    """Base model this subject's LoRA is trained for (or will be)."""
    raw = getattr(subject, "training_settings_json", None) or {}
    if isinstance(raw, dict):
        bid = raw.get("base_model_id") or raw.get("base_model")
        if bid:
            p = get_profile(str(bid))
            if p:
                return p["id"]
    # Infer from existing LoRA sidecar if present
    lp = getattr(subject, "lora_path", None)
    if lp:
        meta = read_lora_sidecar(lp)
        if meta and meta.get("base_model_id"):
            p = get_profile(str(meta["base_model_id"]))
            if p:
                return p["id"]
        # Historic LoRAs with no sidecar field → SDXL (old trainer)
        if meta is not None or (lp and Path(lp).is_file()):
            return SDXL_LEGACY
    return get_cast_train_base_setting()




# Bases a member's sheet may be drawn with while it has no LoRA (#583).
MEMBER_SHEET_MODEL_CHOICES = ("zimage-turbo", "flux-dev", "sdxl-legacy")


def subject_sheet_model_id(subject) -> str:
    """Model that draws this member's reference sheet while it has no LoRA.

    The member's optional "Draw sheet with" (``sheet_model_id`` in
    ``training_settings_json``); unset, unknown or not a sheet choice, it is the
    "Train LoRA on" base (:func:`subject_base_model_id`), so a member stored
    before the field existed draws as it did."""
    raw = getattr(subject, "training_settings_json", None) or {}
    if isinstance(raw, dict) and raw.get("sheet_model_id"):
        p = get_profile(str(raw["sheet_model_id"]))
        if p and p["id"] in MEMBER_SHEET_MODEL_CHOICES:
            return p["id"]
    return subject_base_model_id(subject)

def _license_pairs(profile: dict[str, Any]) -> list:
    """The profile's base model and, where it has one, its training adapter."""
    pairs = [(profile, profile["name"])]
    if profile.get("train_adapter"):
        pairs.append((profile["train_adapter"], profile["train_adapter"].get("name")))
    return pairs


def license_entries():
    """``(entry, name)`` for every stills / LoRA-base profile and training
    adapter, as the gates hand them to model_license."""
    for profile in MEDIA_MODEL_REGISTRY.values():
        yield from _license_pairs(profile)


def trainable_base_names() -> list[str]:
    """Names of the bases a Cast LoRA can be trained on here, in registry order:
    a LoRA-base role, a ready trainer and no licence block."""
    out = []
    for p in sorted(MEDIA_MODEL_REGISTRY.values(), key=lambda q: q.get("order", 0)):
        if "lora_train" not in (p.get("roles") or []) or not p.get("train_ready"):
            continue
        if model_license.first_block_reason(_license_pairs(p)):
            continue
        out.append(p["name"])
    return out


def assert_train_ready(base_model_id: str, *, from_member: bool = False) -> dict[str, Any]:
    """Return profile or raise ValueError if training cannot run.

    ``from_member``: the base came from the member's own "Train base" field,
    which wins over Settings, so the message points there instead."""
    p = get_profile(base_model_id)
    if not p:
        raise ValueError(f"Unknown train base: {base_model_id}")
    if "lora_train" not in (p.get("roles") or []):
        raise ValueError(f"{p['id']} does not support LoRA training")
    # Commercial-safe models: the base a LoRA is trained on, and the training
    # adapter fused into it for the run.
    blocked = model_license.first_block_reason(_license_pairs(p))
    if blocked:
        raise ValueError(blocked)
    if not p.get("train_ready"):
        note = p.get("train_status_note") or "Trainer not ready for this base."
        trainable = " or ".join(f"'{n}'" for n in trainable_base_names()) or "a trainable base"
        if from_member:
            where = (
                f"This member's own Train base (Training Data tab) is set to "
                f"'{p['name']}' and is used instead of Settings. Set it to {trainable} there."
            )
        else:
            where = f"Use Settings → Media models → Cast train base → {trainable}."
        raise ValueError(f"Character training for '{p['name']}' is not ready yet. {note} {where}")
    return p


def _models_dir() -> Path:
    from backend.services.offline_image_generator import get_image_generator
    return Path(get_image_generator().models_dir)


def train_text_encoder_path(profile: dict[str, Any]) -> Optional[str]:
    """The folder of a base's separate training text encoder, or None when it is not installed."""
    te_dir = profile.get("train_text_encoder_dir")
    if not te_dir:
        return None
    folder = _models_dir() / te_dir
    return str(folder) if (folder / "config.json").is_file() and any(folder.glob("*.safetensors")) else None


def _comfy_train_files(profile: dict[str, Any]) -> dict[str, Optional[str]]:
    """Registry id -> the first file of each ComfyUI model a base trains from, or
    None for one that is not installed whole."""
    from backend.services.video_model_registry import (
        VIDEO_MODEL_REGISTRY, _entry_file_paths, is_model_installed,
    )
    out: dict[str, Optional[str]] = {}
    for mid in profile.get("train_comfy_models") or []:
        entry = VIDEO_MODEL_REGISTRY.get(mid)
        if not entry or not is_model_installed(mid):
            out[mid] = None
            continue
        out[mid] = str(_entry_file_paths(entry)[0][1])
    return out


def ai_toolkit_model(profile: dict[str, Any]) -> dict[str, Any]:
    """The ``model`` block of an ai-toolkit run on this base: its declared
    settings plus where the installed weights are. Call only once
    train_base_missing_message() is None."""
    spec = profile.get("ai_toolkit") or {}
    model = {k: (dict(v) if isinstance(v, dict) else v) for k, v in (spec.get("model") or {}).items()}
    model["arch"] = spec.get("arch")
    kwargs = dict(model.get("model_kwargs") or {})
    comfy = profile.get("train_comfy_models")
    if comfy:
        files = _comfy_train_files(profile)
        transformer, vae, encoder = (files.get(mid) for mid in comfy[:3])
        model["name_or_path"] = transformer
        model["vae_path"] = vae
        kwargs["text_encoder_path"] = encoder
    else:
        model["name_or_path"] = train_base_path(profile)
        text_encoder = train_text_encoder_path(profile)
        if text_encoder:
            kwargs["text_encoder_path"] = text_encoder
    if kwargs:
        model["model_kwargs"] = kwargs
    return model


def train_base_path(profile: dict[str, Any]) -> Optional[str]:
    """The folder holding an installed train base, or None when it is not installed."""
    if profile.get("train_comfy_models"):
        files = _comfy_train_files(profile)
        return None if None in files.values() else next(iter(files.values()), None)
    base_dir = profile.get("train_base_dir")
    if base_dir:
        folder = _models_dir() / base_dir
        return str(folder) if (folder / "model_index.json").is_file() else None
    key = profile.get("offline_model_key")
    if not key:
        return None
    from backend.services.offline_image_generator import get_image_generator
    gen = get_image_generator()
    model_id = gen.available_models.get(key)
    if not model_id or not gen._is_model_downloaded(model_id):
        return None
    return str(gen._get_model_path(model_id))


def train_base_missing_message(profile: dict[str, Any]) -> Optional[str]:
    """Why a train base cannot load, or None when its weights are installed.

    Training loads the installed copy only and never downloads a base model, so
    a base that is not installed is refused before any work starts.
    """
    if profile.get("train_comfy_models"):
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
        missing = [(VIDEO_MODEL_REGISTRY.get(mid) or {}).get("name") or mid
                   for mid, path in _comfy_train_files(profile).items() if path is None]
        if not missing:
            return None
        return (
            f"{profile.get('name')} training needs files that are not installed: "
            f"{', '.join(missing)}. Install them on the Cast page, then train again. "
            "Training never downloads a model on its own."
        )
    if profile.get("train_base_dir"):
        if not train_base_path(profile):
            return (
                f"{profile.get('name')} training weights are not installed. Accept the license at "
                f"huggingface.co/{profile.get('hf_id')}, then install them, and train again. "
                "Training never downloads a base model on its own."
            )
        if profile.get("train_text_encoder_dir") and not train_text_encoder_path(profile):
            return (
                f"{profile.get('name')} training also needs the text encoder "
                f"{profile.get('train_text_encoder_hf_id')}, which is not installed. Install it and "
                "train again. Training never downloads a model on its own."
            )
        return None
    key = profile.get("offline_model_key")
    if not key or train_base_path(profile):
        return None
    return (
        f"{profile.get('name') or key} is not installed. Install it from Manage models on "
        "the Images page or Settings > Model libraries > Image, then train again. "
        "Training never downloads a base model on its own."
    )


def train_recipe(base_model_id: str | None) -> dict[str, Any]:
    """The base's declared training recipe; empty for a base that declares none."""
    return dict((get_profile(base_model_id) or {}).get("train_recipe") or {})


def train_vram_mb(profile: dict[str, Any], base_storage: str | None = None) -> int:
    """The training peak to claim for a base, for the storage format the run uses."""
    by_storage = profile.get("vram_train_mb_by_storage") or {}
    return int(by_storage.get(base_storage) or profile.get("vram_train_mb") or 12000)


def default_train_steps(base_model_id: str | None, image_count: int) -> Optional[int]:
    """Steps for a run that names none, from the base's recipe. None when the
    base declares no recipe and the trainer's own rule applies."""
    r = train_recipe(base_model_id)
    if not r.get("steps_per_image"):
        return None
    steps = int(image_count) * int(r["steps_per_image"])
    return min(int(r["steps_max"]), max(int(r["steps_min"]), steps))


def lora_compatible_with_inference(base_model_id: str, inference_model: str | None) -> bool:
    """True if a LoRA trained for base_model_id can be applied under inference_model."""
    base = get_profile(base_model_id)
    if not base:
        return False
    inf = (inference_model or "").strip().lower()
    if not inf or inf == AUTO:
        # Default stills path must match train base family for cast
        stills = get_stills_model_setting()
        if stills == AUTO:
            stills = DEFAULT_STILLS_MODEL
        inf_profile = get_profile(stills)
    else:
        inf_profile = get_profile(inf)
        if not inf_profile and inf in ("sd-xl", "sdxl"):
            inf_profile = get_profile(SDXL_LEGACY)
        if not inf_profile and "flux" in inf:
            inf_profile = get_profile(FLUX_DEV)
        if not inf_profile and ("zimage" in inf or "z-image" in inf):
            inf_profile = get_profile(ZIMAGE_TURBO)
    if not inf_profile:
        # Unknown offline key: only OK if same string as offline_model_key
        return base.get("offline_model_key") == inf
    return base.get("family") == inf_profile.get("family")


def read_lora_sidecar(lora_path: str | None) -> Optional[dict[str, Any]]:
    if not lora_path:
        return None
    p = Path(lora_path)
    side = p.with_suffix(".json")
    if not side.is_file():
        return None
    try:
        data = json.loads(side.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_lora_sidecar(
    lora_path: str | Path,
    *,
    subject_id: int,
    subject_name: str,
    trigger_word: str,
    base_model_id: str,
    ref_count: int,
    steps: int | None = None,
    mock: bool = False,
    extra: dict | None = None,
) -> Path:
    """Write the mandatory LoRA artifact sidecar (base_model_id is required)."""
    payload = lora_sidecar_payload(
        subject_id=subject_id, subject_name=subject_name, trigger_word=trigger_word,
        base_model_id=base_model_id, ref_count=ref_count, steps=steps, mock=mock, extra=extra,
    )
    out = Path(lora_path).with_suffix(".json")
    # Written whole under another name first: a reader never sees half a sidecar.
    tmp = out.with_name(out.name + ".part")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(out)
    return out


def lora_sidecar_payload(
    *,
    subject_id: int,
    subject_name: str,
    trigger_word: str,
    base_model_id: str,
    ref_count: int,
    steps: int | None = None,
    mock: bool = False,
    extra: dict | None = None,
) -> dict[str, Any]:
    """What ``write_lora_sidecar`` writes. The trainer scripts take it ready-made
    so they can write the sidecar the moment the LoRA file is saved."""
    profile = get_profile(base_model_id) or {}
    payload = {
        "subject_id": subject_id,
        "subject_name": subject_name,
        "trigger_word": trigger_word,
        "base_model_id": profile.get("id") or base_model_id,
        "lora_format": profile.get("lora_format"),
        "family": profile.get("family"),
        "train_backend": profile.get("train_backend"),
        "instance_prompt": f"a photo of {trigger_word}",
        "ref_count": ref_count,
        "steps": steps,
        "mock": bool(mock),
        "schema_version": 2,
    }
    if extra:
        payload.update(extra)
    return payload


def _base_without_sidecar(lora_path: str) -> str:
    """The base a LoRA with no sidecar was trained for, read from its weight names.

    Raises ValueError when the names match no supported base, rather than
    rendering it on SDXL where it would load nothing. A file whose names cannot
    be read (a bare name for ComfyUI to find, a missing or damaged file) keeps
    the old reading, SDXL: there is nothing to go on, and a missing file is
    reported by the render's own LoRA check. Only files inside the LoRA library
    are opened; a path anywhere else gets the old reading too, and the render's
    own library check refuses it."""
    from backend.services.lora_key_family import base_from_keys, safetensors_keys
    from backend.services.lora_library_paths import library_lora_file
    inside = library_lora_file(lora_path)
    if inside is None:
        return SDXL_LEGACY
    try:
        keys = safetensors_keys(inside)
    except (OSError, ValueError):
        return SDXL_LEGACY
    base = base_from_keys(keys)
    if base is None:
        name = Path(str(lora_path)).name
        raise ValueError(
            f"Can't tell which model LoRA {name} was trained for: it has no "
            f"{Path(name).with_suffix('.json').name} beside it, and its weight names match "
            "no supported base (Z-Image Turbo, FLUX.1 Dev, SDXL)."
        )
    return base


def lora_file_base(lora_path: str | None) -> Optional[str]:
    """The base a LoRA file itself tells: its sidecar's, else the one its weight
    names match. None when neither says, as for a MOSS-Image or Ideogram 4 file
    without a sidecar. Only files inside the LoRA library are opened."""
    recorded = (read_lora_sidecar(lora_path) or {}).get("base_model_id")
    if recorded:
        return str(recorded)
    from backend.services.lora_key_family import base_from_lora_file
    from backend.services.lora_library_paths import library_lora_file
    inside = library_lora_file(lora_path) if lora_path else None
    return base_from_lora_file(inside) if inside is not None else None


def resolve_inference_for_loras(lora_paths: list[str]) -> dict[str, Any]:
    """Given LoRA file paths, decide inference engine/model or raise on conflict.

    Returns dict: base_model_id, family, inference_engine, comfy_model_tag,
    offline_model_key, lora_format.
    """
    if not lora_paths:
        raise ValueError("no loras")
    bases: list[str] = []
    for lp in lora_paths:
        meta = read_lora_sidecar(lp)
        if meta and meta.get("base_model_id"):
            bases.append(str(meta["base_model_id"]))
        else:
            # No sidecar: pre-registry SDXL LoRAs are real, and so is a run that
            # died before its sidecar was written. The weight names tell them apart.
            bases.append(_base_without_sidecar(lp))
    uniq = []
    for b in bases:
        p = get_profile(b)
        bid = p["id"] if p else b
        if bid not in uniq:
            uniq.append(bid)
    if len(uniq) > 1:
        raise ValueError(
            f"Cannot mix LoRAs trained for different bases in one generate: {uniq}. "
            "Generate one character base at a time."
        )
    bid = uniq[0]
    p = get_profile(bid)
    if not p:
        raise ValueError(f"Unknown LoRA base_model_id: {bid}")
    return {
        "base_model_id": p["id"],
        "family": p["family"],
        "inference_engine": p["inference_engine"],
        "comfy_model_tag": p.get("comfy_model_tag"),
        "offline_model_key": p.get("offline_model_key"),
        "lora_format": p.get("lora_format"),
        "profile": p,
    }


def _lora_strength_settings() -> dict[str, float]:
    from backend.services.cast_lock import (
        DEFAULT_FLUX_DEV_STRENGTH,
        DEFAULT_SDXL_STRENGTH,
        DEFAULT_ZIMAGE_STRENGTH,
        SETTING_STRENGTH_FLUX,
        SETTING_STRENGTH_SDXL,
        SETTING_STRENGTH_ZIMAGE,
        resolve_lora_strength,
    )
    return {
        "zimage": resolve_lora_strength("zimage-turbo"),
        "sdxl": resolve_lora_strength("sdxl"),
        "flux": resolve_lora_strength("flux-dev"),
        "defaults": {
            "zimage": DEFAULT_ZIMAGE_STRENGTH,
            "sdxl": DEFAULT_SDXL_STRENGTH,
            "flux": DEFAULT_FLUX_DEV_STRENGTH,
        },
        "keys": {
            "zimage": SETTING_STRENGTH_ZIMAGE,
            "sdxl": SETTING_STRENGTH_SDXL,
            "flux": SETTING_STRENGTH_FLUX,
        },
    }


def set_character_lora_strength(family: str, value: float) -> float:
    """Persist operator override for character LoRA strength for a family."""
    from backend.services.cast_lock import (
        SETTING_STRENGTH_FLUX,
        SETTING_STRENGTH_SDXL,
        SETTING_STRENGTH_ZIMAGE,
        resolve_lora_strength,
    )
    from backend.models import SystemSetting, db

    fam = (family or "").lower().strip()
    key = {
        "zimage": SETTING_STRENGTH_ZIMAGE,
        "zimage-turbo": SETTING_STRENGTH_ZIMAGE,
        "sdxl": SETTING_STRENGTH_SDXL,
        "flux": SETTING_STRENGTH_FLUX,
        "flux-dev": SETTING_STRENGTH_FLUX,
    }.get(fam)
    if not key:
        raise ValueError(f"Unknown LoRA strength family: {family}")
    clamped = resolve_lora_strength(
        "zimage-turbo" if "zimage" in fam else ("flux-dev" if "flux" in fam else "sdxl"),
        float(value),
    )
    row = SystemSetting.query.filter_by(key=key).first()
    if row is None:
        row = SystemSetting(key=key, value=str(clamped))
        db.session.add(row)
    else:
        row.value = str(clamped)
    db.session.commit()
    return clamped


def public_settings_payload() -> dict[str, Any]:
    """JSON for Settings / Studio headers."""
    from backend.services.lora_training_settings import defaults_for_base
    stills = get_stills_model_setting()
    train = get_cast_train_base_setting()
    maxq = get_max_quality_model_setting()
    return {
        "stills_model": stills,
        # The choice itself, None when nothing was chosen: the Settings picker
        # shows Auto then, not the filled-in default as if someone picked it.
        "stills_chosen": configured_stills_default(),
        "cast_train_base": train,
        "max_quality_model": maxq,
        "character_lora_strength": _lora_strength_settings(),
        "defaults": {
            "stills_model": DEFAULT_STILLS_MODEL,
            "cast_train_base": DEFAULT_CAST_TRAIN_BASE,
            "max_quality_model": DEFAULT_MAX_QUALITY_MODEL,
        },
        "profiles": list_profiles(include_legacy=True),
        # train_defaults: what the Cast page's fields become when the base changes.
        "train_profiles": [{**p, "train_defaults": defaults_for_base(p["id"])}
                           for p in list_profiles(role="lora_train", include_legacy=True)],
        "stills_profiles": [_with_installed(p) for p in list_profiles(role="stills_t2i", include_legacy=True)],
    }


def _with_installed(profile: dict) -> dict:
    """A Stills profile with ``installed`` for a ComfyUI-only model (its video
    registry install plan), so the Settings picker can say a choice is missing
    instead of Auto quietly rendering with another model. Offline models are
    left unmarked."""
    if profile.get("offline_model_key") or profile.get("inference_engine") != "comfy":
        return profile
    try:
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, is_plan_installed
        tag = profile.get("comfy_model_tag") or profile["id"]
        if tag not in VIDEO_MODEL_REGISTRY:
            return profile
        # install_id: what the video downloader takes to install it.
        return {**profile, "installed": bool(is_plan_installed(tag)), "install_id": tag}
    except Exception as e:  # noqa: BLE001 - the picker lists the model without it
        logger.debug("Stills install check failed for %s: %s", profile.get("id"), e)
        return profile
