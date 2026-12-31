"""ComfyUI video workflow builders (mixin).

Extracted from comfyui_video_generator.py so generate orchestration stays thin.
Methods are unchanged — ComfyUIVideoGenerator inherits ComfyUIVideoWorkflowMixin.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Optional

from backend.services.video_render_limits import UNKNOWN_PROFILE, vae_decode_whole_clip

logger = logging.getLogger(__name__)


# One Wan 2.2 S2V pass covers this many frames of the voice track, whatever
# frame count it is asked for (four per latent frame).
S2V_PASS_AUDIO_FRAMES = 80


def s2v_take_frames(pass_frames: int, chunks: int) -> int:
    """Frames a chained S2V take decodes to after its lead-in is dropped."""
    latents = ((int(pass_frames) - 1) // 4 + 1) * int(chunks)
    return latents * 4 - 2


def graph_sampling(workflow: dict) -> dict:
    """What a finished graph samples with: ``{"steps": [...], "cfg": float|None}``.

    ``steps`` lists each different pass once, in graph order. The two experts of
    one KSamplerAdvanced split share a schedule and count as one pass; a second
    stage at its own length is its own entry. ``cfg`` is None where the graph
    guides without one (BasicGuider)."""
    steps: list = []
    cfg = None
    for node in (workflow or {}).values():
        kind = str((node or {}).get("class_type") or "")
        inputs = (node or {}).get("inputs") or {}
        count = None
        if kind == "ManualSigmas":
            count = len([v for v in str(inputs.get("sigmas") or "").split(",") if v.strip()]) - 1
        elif "Sampler" in kind or kind == "BasicScheduler":
            count = inputs.get("steps")
        if isinstance(count, (int, float)) and count > 0 and int(count) not in steps:
            steps.append(int(count))
        value = inputs.get("cfg") if "Sampler" in kind or kind == "CFGGuider" else None
        if cfg is None and isinstance(value, (int, float)):
            cfg = float(value)
    return {"steps": steps, "cfg": cfg}


def _next_node_id(workflow: dict) -> int:
    """The id after the graph's highest numeric node id (1 for an empty graph).
    Non-numeric ids ("4v", "13b") never collide with it."""
    ids = [int(k) for k in workflow if str(k).isdigit()]
    return (max(ids) + 1) if ids else 1


# MiniMax ref2va loader id ranges: (first id, slots before the next range).
# Tests and the template's API JSON pin the first ids; user LoRAs start at 40.
_MINIMAX_REF_RANGES = {"images": (20, 10), "videos": (30, 3), "video_audios": (33, 3), "audios": (36, 4)}


class ComfyUIVideoWorkflowMixin:
    """Wan / CogVideoX / LTX workflow graphs + post nodes (RIFE, upscale, …)."""

    def _create_svd_workflow(
        self,
        image_filename: str,
        num_frames: int = 25,
        motion_bucket_id: int = 127,
        fps: int = 7,
        seed: Optional[int] = None,
    ) -> dict:
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        workflow = {
            "3": {
                "class_type": "KSampler",
                "inputs": {
                    "seed": seed,
                    "steps": 20,
                    "cfg": 2.5,
                    "sampler_name": "euler",
                    "scheduler": "karras",
                    "denoise": 1,
                    "model": ["4", 0],
                    "positive": ["6", 0],
                    "negative": ["7", 0],
                    "latent_image": ["5", 0]
                }
            },
            "4": {
                "class_type": "ImageOnlyCheckpointLoader",
                "inputs": {
                    "ckpt_name": "svd_xt.safetensors"
                }
            },
            "5": {
                "class_type": "SVD_img2vid_Conditioning",
                "inputs": {
                    "width": 512,
                    "height": 512,
                    "video_frames": num_frames,
                    "motion_bucket_id": motion_bucket_id,
                    "fps": fps,
                    "augmentation_level": 0,
                    "clip_vision": ["4", 1],
                    "init_image": ["8", 0],
                    "vae": ["4", 2]
                }
            },
            "6": {
                "class_type": "EmptyLatentImage",
                "inputs": {
                    "width": 512,
                    "height": 512,
                    "batch_size": 1
                }
            },
            "7": {
                "class_type": "EmptyLatentImage",
                "inputs": {
                    "width": 512,
                    "height": 512,
                    "batch_size": 1
                }
            },
            "8": {
                "class_type": "LoadImage",
                "inputs": {
                    "image": image_filename
                }
            },
            "9": {
                "class_type": "VAEDecode",
                "inputs": {
                    "samples": ["3", 0],
                    "vae": ["4", 2]
                }
            },
            "10": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "frame_rate": fps,
                    "loop_count": 0,
                    "filename_prefix": "svd_video",
                    "format": "video/h264-mp4",
                    "images": ["9", 0]
                }
            }
        }

        return workflow


    def _add_cogvideox_optional_nodes(
        self,
        workflow: dict,
        sampler_node_id: str,
        teacache_threshold: Optional[float] = None,
        feta_weight: Optional[float] = None,
    ) -> dict:
        """Add optional TeaCache and/or FETA nodes to a CogVideoX workflow.

        Args:
            workflow: The ComfyUI workflow dict (modified in-place).
            sampler_node_id: Node ID of the CogVideoSampler.
            teacache_threshold: If set, add TeaCache with this rel_l1_thresh (0.1-1.0).
            feta_weight: If set, add Enhance-A-Video with this weight (0.1-3.0).

        Returns:
            The modified workflow dict.
        """
        next_id = _next_node_id(workflow)

        if teacache_threshold is not None:
            tea_id = str(next_id)
            next_id += 1
            workflow[tea_id] = {
                "class_type": "CogVideoXTeaCache",
                "inputs": {
                    "rel_l1_thresh": float(teacache_threshold),
                }
            }
            workflow[sampler_node_id]["inputs"]["teacache_args"] = [tea_id, 0]
            logger.info(f"Added TeaCache (threshold={teacache_threshold}) to CogVideoX workflow")

        if feta_weight is not None:
            feta_id = str(next_id)
            next_id += 1
            workflow[feta_id] = {
                "class_type": "CogVideoEnhanceAVideo",
                "inputs": {
                    "weight": float(feta_weight),
                    "start_percent": 0.0,
                    "end_percent": 1.0,
                }
            }
            workflow[sampler_node_id]["inputs"]["feta_args"] = [feta_id, 0]
            logger.info(f"Added Enhance-A-Video (weight={feta_weight}) to CogVideoX workflow")

        return workflow


    def _create_cogvideox_text2video_workflow(
        self,
        prompt: str,
        negative_prompt: str = "",
        model_name: str = "THUDM/CogVideoX-2b",
        num_frames: int = 49,
        num_inference_steps: int = 50,
        guidance_scale: float = 6.0,
        width: int = 720,
        height: int = 480,
        seed: Optional[int] = None,
        fps: int = 8,
        interpolation_multiplier: int = 2,
    ) -> dict:
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        workflow = {
            "1": {
                "class_type": "CLIPLoader",
                "inputs": {
                    "clip_name": "t5/google_t5-v1_1-xxl_encoderonly-fp8_e4m3fn.safetensors",
                    "type": "sd3",
                }
            },
            "2": {
                "class_type": "CogVideoTextEncode",
                "inputs": {
                    "clip": ["1", 0],
                    "prompt": prompt,
                    "strength": 1,
                    # Offload the T5 encoder off-GPU after the positive encode too
                    # (was False) so T5 isn't co-resident with the transformer+VAE
                    # — cuts the CogVideoX OOM hotspot on a 16GB card.
                    "force_offload": True,
                }
            },
            "3": {
                "class_type": "CogVideoTextEncode",
                "inputs": {
                    "clip": ["2", 1],
                    "prompt": negative_prompt,
                    "strength": 1,
                    "force_offload": True,
                }
            },
            "4": {
                "class_type": "DownloadAndLoadCogVideoModel",
                "inputs": {
                    "model": model_name,
                    "precision": "bf16",
                    "quantization": "disabled",
                    "attention_mode": "sdpa",
                    # As in the I2V graph: the sampler moves the transformer to the
                    # GPU when sampling starts. On main_device it lands on the card
                    # whenever ComfyUI runs this loader before the text encode, and
                    # CogVideoTextEncode then forces T5 onto the GPU beside it.
                    "load_device": "offload_device",
                }
            },
            "5": {
                "class_type": "EmptyLatentImage",
                "inputs": {
                    "width": width,
                    "height": height,
                    "batch_size": 1,
                }
            },
            "6": {
                "class_type": "CogVideoSampler",
                "inputs": {
                    "model": ["4", 0],
                    "positive": ["2", 0],
                    "negative": ["3", 0],
                    "samples": ["5", 0],
                    "num_frames": num_frames,
                    "steps": num_inference_steps,
                    "cfg": guidance_scale,
                    "seed": seed,
                    "control_after_generate": "fixed",
                    "scheduler": "CogVideoXDDIM",
                    "denoise_strength": 1.0,
                }
            },
            "7": {
                "class_type": "CogVideoDecode",
                "inputs": {
                    "vae": ["4", 1],
                    "samples": ["6", 0],
                    "enable_vae_tiling": True,
                    "tile_sample_min_height": 240,
                    "tile_sample_min_width": 360,
                    "tile_overlap_factor_height": 0.2,
                    "tile_overlap_factor_width": 0.2,
                    "auto_tile_size": True,
                }
            },
            "8": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["7", 0],
                    "frame_rate": fps,
                    "loop_count": 0,
                    "filename_prefix": "cogvideo",
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {
                        "hidden": False,
                        "paused": False,
                        "params": {},
                    },
                }
            },
        }

        # Add RIFE frame interpolation if multiplier > 1
        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="7",        # CogVideoDecode
                video_combine_node_id="8",  # VHS_VideoCombine
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )

        return workflow


    def _create_cogvideox_i2v_workflow(
        self,
        image_filename: str,
        prompt: str,
        negative_prompt: str = "",
        model_file: str = "CogVideoX_1_5_5b_I2V_bf16.safetensors",
        vae_file: str = "cogvideox_vae_bf16.safetensors",
        num_frames: int = 81,
        num_inference_steps: int = 50,
        guidance_scale: float = 6.0,
        width: int = 1360,
        height: int = 768,
        seed: Optional[int] = None,
        fps: int = 16,
        interpolation_multiplier: int = 2,
        sequential_cpu_offload: bool = False,
    ) -> dict:
        """CogVideoX 1.5 5B I2V from the registry's local files — never a hub id.

        CogVideoXModelLoader reads models/diffusion_models, CogVideoXVAELoader
        reads models/vae; both names come from VIDEO_MODEL_REGISTRY via
        cogvideox_comfyui_map(). The transformer is loaded to the offload
        device: the wrapper's sampler moves it to the GPU only when sampling
        starts, by which time the T5 encoder and the image VAE have been
        offloaded again. Loading it to main_device up front is what put 14.4GB
        on a 16GB card before T5 had even been encoded (OOM, 2026-08-28).
        ``sequential_cpu_offload`` streams the transformer's layers from CPU
        memory, for an entry that declares it does not fit the card otherwise.
        """
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        workflow = {
            "1": {
                "class_type": "CLIPLoader",
                "inputs": {
                    "clip_name": "t5/google_t5-v1_1-xxl_encoderonly-fp8_e4m3fn.safetensors",
                    "type": "sd3",
                }
            },
            "2": {
                "class_type": "CogVideoTextEncode",
                "inputs": {
                    "clip": ["1", 0],
                    "prompt": prompt,
                    "strength": 1,
                    # Offload the T5 encoder off-GPU after the positive encode too
                    # (was False) so T5 isn't co-resident with the transformer+VAE
                    # — cuts the CogVideoX OOM hotspot on a 16GB card.
                    "force_offload": True,
                }
            },
            "3": {
                "class_type": "CogVideoTextEncode",
                "inputs": {
                    "clip": ["2", 1],
                    "prompt": negative_prompt,
                    "strength": 1,
                    "force_offload": True,
                }
            },
            "4": {
                "class_type": "CogVideoXModelLoader",
                "inputs": {
                    "model": model_file,
                    "base_precision": "bf16",
                    "quantization": "disabled",
                    "load_device": "offload_device",
                    "enable_sequential_cpu_offload": sequential_cpu_offload,
                    "attention_mode": "sdpa",
                }
            },
            "4v": {
                "class_type": "CogVideoXVAELoader",
                "inputs": {
                    "model_name": vae_file,
                    "precision": "bf16",
                }
            },
            "5": {
                "class_type": "LoadImage",
                "inputs": {
                    "image": image_filename,
                }
            },
            "10": {
                "class_type": "ImageResizeKJ",
                "inputs": {
                    # KJNodes ImageResizeKJ schema drifted: fields used to be
                    # width_input/height_input/interpolation; now they're
                    # width/height/upscale_method (with upscale_method as a
                    # required enum). divisible_by stays required as well.
                    "image": ["5", 0],
                    "width": width,
                    "height": height,
                    "upscale_method": "lanczos",
                    "keep_proportion": False,
                    "divisible_by": 16,
                }
            },
            "9": {
                "class_type": "CogVideoImageEncode",
                "inputs": {
                    "vae": ["4v", 0],
                    "start_image": ["10", 0],
                }
            },
            "6": {
                "class_type": "CogVideoSampler",
                "inputs": {
                    "model": ["4", 0],
                    "positive": ["2", 0],
                    "negative": ["3", 0],
                    "image_cond_latents": ["9", 0],
                    "num_frames": num_frames,
                    "steps": num_inference_steps,
                    "cfg": guidance_scale,
                    "seed": seed,
                    "control_after_generate": "fixed",
                    "scheduler": "CogVideoXDDIM",
                    "denoise_strength": 1.0,
                }
            },
            "7": {
                "class_type": "CogVideoDecode",
                "inputs": {
                    "vae": ["4v", 0],
                    "samples": ["6", 0],
                    "enable_vae_tiling": True,
                    "tile_sample_min_height": 240,
                    "tile_sample_min_width": 360,
                    "tile_overlap_factor_height": 0.2,
                    "tile_overlap_factor_width": 0.2,
                    "auto_tile_size": True,
                }
            },
            "8": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["7", 0],
                    "frame_rate": fps,
                    "loop_count": 0,
                    "filename_prefix": "cogvideo_i2v",
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {
                        "hidden": False,
                        "paused": False,
                        "params": {},
                    },
                }
            },
        }

        # Add RIFE frame interpolation if multiplier > 1
        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="7",        # CogVideoDecode
                video_combine_node_id="8",  # VHS_VideoCombine
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )

        return workflow


    def _create_wan22_t2v_workflow(
        self,
        prompt: str,
        negative_prompt: str = "",
        model_key: str = "wan22-14b",
        num_frames: int = 81,
        num_inference_steps: int = 20,
        guidance_scale: float = 3.5,
        width: int = 640,
        height: int = 640,
        seed: Optional[int] = None,
        fps: int = 16,
        interpolation_multiplier: int = 2,
        lora_high: Optional[str] = None,
        lora_low: Optional[str] = None,
        lora_strength: float = 1.0,
        shift_override: Optional[float] = None,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
        handoff_step: Optional[int] = None,
    ) -> dict:
        """Build a ComfyUI API-format workflow for Wan 2.2 MoE text-to-video.

        Uses two-pass architecture: HighNoise expert for layout/motion,
        LowNoise expert for detail refinement. GGUF models loaded via
        ComfyUI-GGUF custom node (UnetLoaderGGUF).
        """
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        model_files = dict(self.WAN22_MODELS.get(model_key, self.WAN22_MODELS["wan22-14b"]))
        if text_encoder:
            model_files["clip"] = text_encoder
        clip_device = self._text_encoder_device(model_key)

        # Default negative prompt for anatomy quality
        if not negative_prompt:
            negative_prompt = (
                "blurry, low quality, worst quality, deformed, disfigured, poor anatomy, "
                "bad proportions, extra limbs, missing limbs, mutated hands, fused fingers, "
                "extra fingers, deformed face, asymmetrical eyes, weird body, static, "
                "overexposed, "
            )

        midpoint = int(handoff_step) if handoff_step else num_inference_steps // 2
        logger.info(
            "Wan T2V MoE workflow clip_device=%s (TE off-GPU frees UNet residency on 16GB)",
            clip_device,
        )

        shift = float(shift_override) if shift_override is not None else self._wan_dynamic_shift(width, height)

        workflow = {
            # ── Model Loading ──────────────────────────────────────────────
            # Node 1: Load HighNoise GGUF expert
            "1": {
                "class_type": "UnetLoaderGGUF",
                "inputs": {
                    "unet_name": model_files["unet_high"],
                }
            },
            # Node 2: Load LowNoise GGUF expert
            "2": {
                "class_type": "UnetLoaderGGUF",
                "inputs": {
                    "unet_name": model_files["unet_low"],
                }
            },
            # Node 3: Load UMT5 text encoder (Wan clip type).
            # device=cpu on ≤20GB cards: same weights, TE never occupies GPU VRAM
            # so the ~10GB UNet is not forced into CPU offload thrash.
            "3": {
                "class_type": "CLIPLoader",
                "inputs": {
                    "clip_name": model_files["clip"],
                    "type": "wan",
                    "device": clip_device,
                }
            },
            # Node 4: Load Wan VAE
            "4": {
                "class_type": "VAELoader",
                "inputs": {
                    "vae_name": model_files["vae"],
                }
            },

            # ── Text Encoding ──────────────────────────────────────────────
            # Node 5: Positive prompt
            "5": {
                "class_type": "CLIPTextEncode",
                "inputs": {
                    "clip": ["3", 0],
                    "text": prompt,
                }
            },
            # Node 6: Negative prompt
            "6": {
                "class_type": "CLIPTextEncode",
                "inputs": {
                    "clip": ["3", 0],
                    "text": negative_prompt,
                }
            },

            # ── Latent ─────────────────────────────────────────────────────
            # Node 7: Empty video latent
            "7": {
                "class_type": "EmptyHunyuanLatentVideo",
                "inputs": {
                    "width": width,
                    "height": height,
                    "length": num_frames,
                    "batch_size": 1,
                }
            },

            # ── Noise Scheduling ───────────────────────────────────────────
            # Node 8: ModelSamplingSD3 for HighNoise expert
            "8": {
                "class_type": "ModelSamplingSD3",
                "inputs": {
                    "model": ["1", 0],
                    "shift": shift,
                }
            },
            # Node 9: ModelSamplingSD3 for LowNoise expert
            "9": {
                "class_type": "ModelSamplingSD3",
                "inputs": {
                    "model": ["2", 0],
                    "shift": shift,
                }
            },

            # ── Two-Pass Sampling (MoE) ────────────────────────────────────
            # Steps are SPLIT at midpoint: HighNoise does steps 0→mid,
            # LowNoise continues from mid→end. Total steps = num_inference_steps.

            # Node 10: Pass 1 — HighNoise expert (layout + motion, first half)
            "10": {
                "class_type": "KSamplerAdvanced",
                "inputs": {
                    "model": ["8", 0],
                    "positive": ["5", 0],
                    "negative": ["6", 0],
                    "latent_image": ["7", 0],
                    "add_noise": "enable",
                    "noise_seed": seed,
                    "control_after_generate": "randomize",
                    "steps": num_inference_steps,
                    "cfg": guidance_scale,
                    "sampler_name": "euler",
                    "scheduler": "simple",
                    "start_at_step": 0,
                    "end_at_step": midpoint,
                    "return_with_leftover_noise": "enable",
                }
            },
            # Node 11: Pass 2 — LowNoise expert (detail refinement, second half)
            "11": {
                "class_type": "KSamplerAdvanced",
                "inputs": {
                    "model": ["9", 0],
                    "positive": ["5", 0],
                    "negative": ["6", 0],
                    "latent_image": ["10", 0],
                    "add_noise": "disable",
                    "noise_seed": 0,
                    "control_after_generate": "fixed",
                    "steps": num_inference_steps,
                    "cfg": guidance_scale,
                    "sampler_name": "euler",
                    "scheduler": "simple",
                    "start_at_step": midpoint,
                    "end_at_step": 10000,
                    "return_with_leftover_noise": "disable",
                }
            },

            # ── Decode + Output ────────────────────────────────────────────
            # Node 12: VAE Decode — tiled for HD+ so your GPU doesn't rage-quit
            "12": self._build_vae_decode_node("11", "4", width, height, model_key=model_key, num_frames=num_frames),
            # Node 13: Create video from frames
            "13": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["12", 0],
                    "frame_rate": fps,
                    "loop_count": 0,
                    "filename_prefix": "wan22_t2v",
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {
                        "hidden": False,
                        "paused": False,
                        "params": {},
                    },
                }
            },
        }

        if lora_high or lora_low:
            # A speed profile's distilled LoRA pair, one per expert. Model-only
            # loaders so the text encoder is untouched; the two ModelSamplingSD3
            # nodes read the patched experts. ComfyUI-GGUF applies LoRAs to the
            # GGUF experts through the built-in loader (its README: experimental).
            if lora_high:
                workflow["17"] = {
                    "class_type": "LoraLoaderModelOnly",
                    "inputs": {"model": ["1", 0], "lora_name": lora_high, "strength_model": float(lora_strength)},
                }
                workflow["8"]["inputs"]["model"] = ["17", 0]
            if lora_low:
                workflow["18"] = {
                    "class_type": "LoraLoaderModelOnly",
                    "inputs": {"model": ["2", 0], "lora_name": lora_low, "strength_model": float(lora_strength)},
                }
                workflow["9"]["inputs"]["model"] = ["18", 0]

        high_ref = ["17", 0] if lora_high else ["1", 0]
        low_ref = ["18", 0] if lora_low else ["2", 0]
        high_ref, next_id = self._chain_model_only_loras(workflow, high_ref, extra_loras, 40, expert="high")
        low_ref, next_id = self._chain_model_only_loras(workflow, low_ref, extra_loras, next_id, expert="low")
        high_ref, low_ref = self._apply_declared_attention(
            workflow, model_key, [high_ref, low_ref], next_id, speed_profile
        )
        workflow["8"]["inputs"]["model"] = high_ref
        workflow["9"]["inputs"]["model"] = low_ref

        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="12",       # VAEDecode
                video_combine_node_id="13", # VHS_VideoCombine
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )

        return workflow


    @staticmethod
    def _pin_wan_frames(workflow: dict, pinned_frames: list) -> None:
        """Swap the start/end-frame conditioning (node 7) for pictures pinned
        at any frames: [{"image": <uploaded name>, "frame": <index>}].
        plugins/comfyui/guaardvark_nodes/guaardvark_wan_keyframes.py.

        A row may carry "strength" (0 to 1; absent or 1 pins hard) and
        "strength_low", the strength the low-noise expert is given when it
        differs. With any strength_low set, a second conditioning node holds
        the low-noise expert's pins and the second sampler (node 11) reads it;
        a row at strength 0 is left out of that node's list. Rows that carry
        neither give the graph as it was before strengths existed."""
        def rows(key: str) -> list:
            out = []
            for p in pinned_frames:
                strength = p.get(key)
                strength = float(p.get("strength", 1.0) if strength is None else strength)
                if strength <= 0.0:
                    continue
                row = {"image": str(p["image"]), "frame": int(p["frame"])}
                if strength < 1.0:
                    row["strength"] = round(strength, 4)
                out.append(row)
            return out

        high, low = rows("strength"), rows("strength_low")
        inputs = {k: v for k, v in workflow["7"]["inputs"].items() if k not in ("start_image", "end_image")}
        inputs["frames"] = json.dumps(high)
        if low != high or any("strength" in row for row in high):
            # Also tells a node loaded before strengths existed apart: it has no such input.
            inputs["soft_pins"] = True
        workflow["7"] = {"class_type": "GuaardvarkWanKeyframesToVideo", "inputs": inputs}
        workflow.pop("14", None)
        workflow.pop("15", None)
        if low != high:
            low_id = str(max(int(k) for k in workflow if k.isdigit()) + 1)
            workflow[low_id] = {"class_type": "GuaardvarkWanKeyframesToVideo",
                                "inputs": {**inputs, "frames": json.dumps(low)}}
            workflow["11"]["inputs"]["positive"] = [low_id, 0]
            workflow["11"]["inputs"]["negative"] = [low_id, 1]

    @staticmethod
    def _wan_context_window_node(model_ref: list, window: dict) -> dict:
        """ComfyUI's Wan context windows: a clip longer than the model's window
        is sampled as overlapping windows fused at every step."""
        return {
            "class_type": "WanContextWindowsManual",
            "inputs": {
                "model": model_ref,
                "context_length": int(window.get("length", 81)),
                "context_overlap": int(window.get("overlap", 44)),
                "context_schedule": str(window.get("schedule", "standard_static")),
                "context_stride": int(window.get("stride", 1)),
                "closed_loop": False,
                "fuse_method": str(window.get("fuse", "pyramid")),
                "freenoise": bool(window.get("freenoise", True)),
                "retain_first_frame": False,
                # With several prompts (window["prompts"]) each window takes
                # the one its middle falls in; otherwise one prompt covers all.
                "split_conds_to_windows": len(window.get("prompts") or []) > 1,
            },
        }

    @staticmethod
    def _schedule_wan_prompts(workflow: dict, prompts: list, clip_ref: list, cond_node: str = "7") -> None:
        """Give ``cond_node`` one positive conditioning per entry of
        ``prompts``, in order, for context windows that split them."""
        next_id = max(int(k) for k in workflow if k.isdigit()) + 1
        combined = None
        for text in prompts:
            workflow[str(next_id)] = {"class_type": "CLIPTextEncode", "inputs": {"clip": clip_ref, "text": text}}
            ref = [str(next_id), 0]
            next_id += 1
            if combined is not None:
                workflow[str(next_id)] = {"class_type": "ConditioningCombine",
                                          "inputs": {"conditioning_1": combined, "conditioning_2": ref}}
                ref = [str(next_id), 0]
                next_id += 1
            combined = ref
        workflow[cond_node]["inputs"]["positive"] = combined

    def _create_wan22_i2v_workflow(
        self,
        image_filename: str,
        prompt: str,
        negative_prompt: str = "",
        model_key: str = "wan22-14b-i2v",
        num_frames: int = 81,
        num_inference_steps: int = 20,
        guidance_scale: float = 3.5,
        width: int = 832,
        height: int = 480,
        seed: Optional[int] = None,
        fps: int = 16,
        interpolation_multiplier: int = 2,
        sampler_profile: Optional[str] = None,
        lora_high: Optional[str] = None,
        lora_low: Optional[str] = None,
        lora_strength: float = 1.0,
        shift_override: Optional[float] = None,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
        end_image_filename: Optional[str] = None,
        pinned_frames: Optional[list] = None,
        context_window: Optional[dict] = None,
        handoff_step: Optional[int] = None,
    ) -> dict:
        # Same MoE two-pass dance as Wan T2V, but the empty latent gets swapped
        # for WanImageToVideo — that node bakes the start frame into the
        # conditioning and hands back a properly-shaped image-conditioned latent.
        # With an end frame, WanFirstLastFrameToVideo takes its place: the same
        # inputs and outputs plus end_image, which pins the clip's last frame.
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        model_files = dict(self.WAN22_MODELS.get(model_key, self.WAN22_MODELS["wan22-14b-i2v"]))
        if text_encoder:
            model_files["clip"] = text_encoder
        clip_device = self._text_encoder_device(model_key)

        if not negative_prompt:
            negative_prompt = (
                "blurry, low quality, worst quality, deformed, disfigured, poor anatomy, "
                "bad proportions, extra limbs, missing limbs, mutated hands, fused fingers, "
                "extra fingers, deformed face, asymmetrical eyes, weird body, static, "
                "overexposed"
            )

        midpoint = int(handoff_step) if handoff_step else num_inference_steps // 2

        # The 14B experts are trained at shift 8.0. `3497c52` replaced that with a
        # curve scaled by pixel area, on the theory that a fixed 8.0 over-shifts at
        # lower resolutions; three weeks later `a4301f8` found the opposite -- that
        # the curve starves sampling at high noise and produces the warping and
        # colour bleed reported as "the character goes crazy and rainbow morphs" --
        # and restored a fixed 8.0 for the 5B. The 14B was left on the curve that had
        # just been shown to be the cause, which is why it renders cleanly at native
        # 1280x704 (where the curve happens to return 8.0) and badly everywhere else.
        #
        # Same profile mechanism as the 5B, so the two models behave alike and the
        # scaled curve stays available for whoever wants to re-test it.
        profile_key = self._wan5b_sampler_profile(sampler_profile)
        profile = self.WAN5B_SAMPLER_PROFILES[profile_key]
        shift = float(shift_override) if shift_override is not None else (
            profile["shift"] if profile["shift"] is not None else self._wan_dynamic_shift(width, height)
        )
        logger.info(
            "Wan I2V MoE workflow clip_device=%s profile=%s shift=%.1f "
            "(TE off-GPU frees UNet residency on 16GB)",
            clip_device, profile_key, shift,
        )

        workflow = {
            "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": model_files["unet_high"]}},
            "2": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": model_files["unet_low"]}},
            "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": model_files["clip"], "type": "wan", "device": clip_device}},
            "4": {"class_type": "VAELoader", "inputs": {"vae_name": model_files["vae"]}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["3", 0], "text": prompt}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["3", 0], "text": negative_prompt}},
            "14": {"class_type": "LoadImage", "inputs": {"image": image_filename}},
            # WanImageToVideo: takes pos/neg cond + start image + vae →
            # returns image-conditioned pos/neg + a length-N latent.
            "7": {
                "class_type": "WanFirstLastFrameToVideo" if end_image_filename else "WanImageToVideo",
                "inputs": {
                    "positive": ["5", 0],
                    "negative": ["6", 0],
                    "vae": ["4", 0],
                    "width": width,
                    "height": height,
                    "length": num_frames,
                    "batch_size": 1,
                    "start_image": ["14", 0],
                    **({"end_image": ["15", 0]} if end_image_filename else {}),
                },
            },
            **({"15": {"class_type": "LoadImage", "inputs": {"image": end_image_filename}}}
               if end_image_filename else {}),
            "8": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": shift}},
            "9": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["2", 0], "shift": shift}},
            "10": {
                "class_type": "KSamplerAdvanced",
                "inputs": {
                    "model": ["8", 0],
                    "positive": ["7", 0],
                    "negative": ["7", 1],
                    "latent_image": ["7", 2],
                    "add_noise": "enable",
                    "noise_seed": seed,
                    "control_after_generate": "randomize",
                    "steps": num_inference_steps,
                    "cfg": guidance_scale,
                    "sampler_name": "euler",
                    "scheduler": "simple",
                    "start_at_step": 0,
                    "end_at_step": midpoint,
                    "return_with_leftover_noise": "enable",
                },
            },
            "11": {
                "class_type": "KSamplerAdvanced",
                "inputs": {
                    "model": ["9", 0],
                    "positive": ["7", 0],
                    "negative": ["7", 1],
                    "latent_image": ["10", 0],
                    "add_noise": "disable",
                    "noise_seed": 0,
                    "control_after_generate": "fixed",
                    "steps": num_inference_steps,
                    "cfg": guidance_scale,
                    "sampler_name": "euler",
                    "scheduler": "simple",
                    "start_at_step": midpoint,
                    "end_at_step": 10000,
                    "return_with_leftover_noise": "disable",
                },
            },
            "12": self._build_vae_decode_node("11", "4", width, height, model_key=model_key, num_frames=num_frames),
            "13": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["12", 0],
                    "frame_rate": fps,
                    "loop_count": 0,
                    "filename_prefix": "wan22_i2v",
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {"hidden": False, "paused": False, "params": {}},
                },
            },
        }

        if lora_high or lora_low:
            # A speed profile's distilled LoRA pair, one per expert. Model-only
            # loaders so the text encoder is untouched; the two ModelSamplingSD3
            # nodes read the patched experts. ComfyUI-GGUF applies LoRAs to the
            # GGUF experts through the built-in loader (its README: experimental).
            if lora_high:
                workflow["17"] = {
                    "class_type": "LoraLoaderModelOnly",
                    "inputs": {"model": ["1", 0], "lora_name": lora_high, "strength_model": float(lora_strength)},
                }
                workflow["8"]["inputs"]["model"] = ["17", 0]
            if lora_low:
                workflow["18"] = {
                    "class_type": "LoraLoaderModelOnly",
                    "inputs": {"model": ["2", 0], "lora_name": lora_low, "strength_model": float(lora_strength)},
                }
                workflow["9"]["inputs"]["model"] = ["18", 0]

        high_ref = ["17", 0] if lora_high else ["1", 0]
        low_ref = ["18", 0] if lora_low else ["2", 0]
        high_ref, next_id = self._chain_model_only_loras(workflow, high_ref, extra_loras, 40, expert="high")
        low_ref, next_id = self._chain_model_only_loras(workflow, low_ref, extra_loras, next_id, expert="low")
        high_ref, low_ref = self._apply_declared_attention(
            workflow, model_key, [high_ref, low_ref], next_id, speed_profile
        )
        workflow["8"]["inputs"]["model"] = high_ref
        workflow["9"]["inputs"]["model"] = low_ref

        if pinned_frames:
            self._pin_wan_frames(workflow, pinned_frames)
        if context_window:
            if len(context_window.get("prompts") or []) > 1:
                self._schedule_wan_prompts(workflow, context_window["prompts"], ["3", 0])
                # The low-noise expert's own keyframe node, when pins differ per expert,
                # reads the same schedule.
                low_cond = workflow["11"]["inputs"]["positive"][0]
                if low_cond != "7":
                    workflow[low_cond]["inputs"]["positive"] = workflow["7"]["inputs"]["positive"]
            next_id = max(int(k) for k in workflow if k.isdigit()) + 1
            for sampling_node in ("8", "9"):
                workflow[str(next_id)] = self._wan_context_window_node(
                    workflow[sampling_node]["inputs"]["model"], context_window)
                workflow[sampling_node]["inputs"]["model"] = [str(next_id), 0]
                next_id += 1

        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="12",
                video_combine_node_id="13",
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )

        return workflow


    def _create_wan22_5b_workflow(
        self,
        prompt: str,
        negative_prompt: str = "",
        model_key: str = "wan22-5b",
        image_filename: Optional[str] = None,
        num_frames: int = 121,
        num_inference_steps: int = 20,
        guidance_scale: float = 5.0,
        width: int = 1280,
        height: int = 704,
        seed: Optional[int] = None,
        fps: int = 24,
        interpolation_multiplier: int = 1,
        sampler_profile: Optional[str] = None,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
    ) -> dict:
        """Wan 2.2 TI2V-5B — single-model text+image-to-video that FITS 16GB (no MoE
        two-pass, no CPU offload → none of the 38-min-per-clip A14B pain). Graph mirrors
        ComfyUI's bundled `video_wan2_2_5B_ti2v` template: UNETLoader + CLIPLoader(wan) +
        VAELoader(wan2.2 VAE) → CLIPTextEncode ×2 → Wan22ImageToVideoLatent (start_image
        optional) → ModelSamplingSD3(dynamic shift) → single KSampler (euler/simple, denoise 1)
        → decode. image_filename set → image-to-video; else text-to-video.
        """
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        cfg = self.WAN22_MODELS.get(model_key, {})
        unet = cfg.get("unet") or "wan2.2_ti2v_5B_fp16.safetensors"
        clip = text_encoder or cfg.get("clip") or "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
        vae = cfg.get("vae") or "wan2.2_vae.safetensors"
        clip_device = self._text_encoder_device(model_key)

        if not negative_prompt:
            negative_prompt = (
                "blurry, low quality, worst quality, deformed, disfigured, poor anatomy, "
                "bad proportions, extra limbs, missing limbs, mutated hands, fused fingers, "
                "extra fingers, deformed face, asymmetrical eyes, weird body, static, "
                "overexposed"
            )

        # Wan22ImageToVideoLatent: vae + dims (+ optional start_image) → conditioned LATENT.
        latent_inputs = {
            "vae": ["4", 0],
            "width": width,
            "height": height,
            "length": num_frames,
            "batch_size": 1,
        }
        
        profile_key = self._wan5b_sampler_profile(sampler_profile)
        profile = self.WAN5B_SAMPLER_PROFILES[profile_key]
        shift = profile["shift"] if profile["shift"] is not None else self._wan_dynamic_shift(width, height)

        logger.info(
            "Wan TI2V-5B workflow clip_device=%s profile=%s sampler=%s shift=%.1f",
            clip_device, profile_key, profile["sampler"], shift,
        )

        workflow = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": unet, "weight_dtype": "default"}},
            "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip, "type": "wan", "device": clip_device}},
            "4": {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["3", 0], "text": prompt}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["3", 0], "text": negative_prompt}},
            "7": {"class_type": "Wan22ImageToVideoLatent", "inputs": latent_inputs},
            "8": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": shift}},
            # Single sampling pass — the whole point (no high/low expert swap).
            "10": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["8", 0],
                    "positive": ["5", 0],
                    "negative": ["6", 0],
                    "latent_image": ["7", 0],
                    "seed": seed,
                    "steps": num_inference_steps,
                    "cfg": guidance_scale,
                    "sampler_name": profile["sampler"],
                    "scheduler": "simple",
                    "denoise": 1.0,
                },
            },
            "12": self._build_vae_decode_node("10", "4", width, height, model_key=model_key, num_frames=num_frames),
            "13": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["12", 0],
                    "frame_rate": fps,
                    "loop_count": 0,
                    "filename_prefix": "wan22_5b",
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {"hidden": False, "paused": False, "params": {}},
                },
            },
        }

        model_ref, _ = self._chain_model_only_loras(workflow, ["1", 0], extra_loras, 20)
        workflow["8"]["inputs"]["model"] = model_ref

        # Image-to-video: bake the start frame into the latent node.
        if image_filename:
            workflow["14"] = {"class_type": "LoadImage", "inputs": {"image": image_filename}}
            workflow["7"]["inputs"]["start_image"] = ["14", 0]

        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="12",
                video_combine_node_id="13",
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )

        self._pin_model_attention(workflow, model_key, speed_profile)
        return workflow


    def _create_pan2_workflow(
        self,
        caption: str,
        negative_caption: str,
        model_key: str = "pan2-int8",
        image_filename: Optional[str] = None,
        num_frames: int = 121,
        num_inference_steps: int = 50,
        guidance_scale: float = 2.5,
        width: int = 1248,
        height: int = 704,
        seed: Optional[int] = None,
        fps: int = 24,
        interpolation_multiplier: int = 1,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
    ) -> dict:
        """PAN 2, text or image to video, as the reference workflows build it:
        UNETLoader + CLIPLoader(pan2) + Wan 2.2 VAE -> CLIPTextEncode x2 on the
        JSON captions -> Wan22ImageToVideoLatent (start_image when given) ->
        KSampler (euler/simple) -> decode -> VHS_VideoCombine."""
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)
        from backend.services.video_model_registry import pan2_comfyui_map
        files = pan2_comfyui_map().get(model_key) or {}
        workflow = {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": files.get("unet"), "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {
                "clip_name": files.get("clip"), "type": "pan2", "device": self._text_encoder_device(model_key)}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": files.get("vae")}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": caption}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": negative_caption}},
            "6": {"class_type": "Wan22ImageToVideoLatent", "inputs": {
                "vae": ["3", 0], "width": width, "height": height, "length": num_frames, "batch_size": 1}},
            "7": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["1", 0],
                    "positive": ["4", 0],
                    "negative": ["5", 0],
                    "latent_image": ["6", 0],
                    "seed": seed,
                    "steps": num_inference_steps,
                    "cfg": guidance_scale,
                    "sampler_name": "euler",
                    "scheduler": "simple",
                    "denoise": 1.0,
                },
            },
            "8": self._build_vae_decode_node("7", "3", width, height, model_key=model_key, num_frames=num_frames),
            "9": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["8", 0],
                    "frame_rate": fps,
                    "loop_count": 0,
                    "filename_prefix": "pan2",
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 17,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {"hidden": False, "paused": False, "params": {}},
                },
            },
        }
        if image_filename:
            workflow["10"] = {"class_type": "LoadImage", "inputs": {"image": image_filename}}
            workflow["6"]["inputs"]["start_image"] = ["10", 0]
        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow, source_node_id="8", video_combine_node_id="9",
                base_fps=fps, multiplier=interpolation_multiplier,
            )
        self._pin_model_attention(workflow, model_key, speed_profile)
        return workflow

    def _create_wan22_s2v_workflow(
        self,
        prompt: str,
        negative_prompt: str,
        image_filename: str,
        audio_filename: str,
        model_key: str = "wan22-s2v-14b",
        num_frames: int = 77,
        num_inference_steps: int = 20,
        guidance_scale: float = 6.0,
        width: int = 832,
        height: int = 480,
        seed: Optional[int] = None,
        fps: int = 16,
        interpolation_multiplier: int = 2,
        shift: float = 8.0,
        filename_prefix: str = "wan_s2v",
        lora_file: Optional[str] = None,
        lora_strength: float = 1.0,
        speed_profile: Optional[str] = None,
        chunks: int = 1,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        motion_filename: Optional[str] = None,
        redraw: Optional[dict] = None,
    ) -> dict:
        """Wan 2.2 S2V: a still sings the voice track. The graph the music-video
        singing cuts were rendered and approved with: UnetLoaderGGUF ->
        ModelSamplingSD3(8) ; umt5 + Wan 2.1 VAE ; wav2vec2 encoder on the voice
        slice ; WanSoundImageToVideo(ref_image, audio) -> KSampler(uni_pc/simple)
        -> VAEDecode -> RIFE -> VHS_VideoCombine. The voice slice is the whole
        audio input, so its first sample is frame 0. ``lora_file`` (a speed
        profile's LoRA) sits between the loader and ModelSamplingSD3, and
        ``extra_loras`` (the person's own) follow it.

        ``chunks`` above 1 renders one continuous take: each further pass is a
        WanSoundImageToVideoExtend conditioned on the frames already made and
        on the next stretch of the voice, as ComfyUI's video_wan2_2_14B_s2v
        template chains them. ``num_frames`` is then the length of one pass and
        the take is ``chunks`` passes long (see ``s2v_take_frames``).

        ``motion_filename`` (a video in ComfyUI's input) carries the render on
        from that footage: its last 73 frames go to the first pass as
        ``ref_motion``, the conditioning an Extend pass gets from the frames
        before it, while the face and look still come from the still.

        ``redraw`` (``filename`` in ComfyUI's input, ``every``, ``skip``,
        ``denoise``) draws a finished take again: every ``every``-th of its
        frames after ``skip``, scaled to the canvas and encoded, is what the
        sampler starts from, at ``denoise`` instead of from pure noise."""
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)
        from backend.services.video_model_registry import s2v_comfyui_map
        files = s2v_comfyui_map().get(model_key) or {}
        workflow = {
            "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": files.get("unet")}},
            "2": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": float(shift)}},
            "3": {"class_type": "CLIPLoader", "inputs": {
                "clip_name": text_encoder or files.get("clip"), "type": "wan", "device": "default"}},
            "4": {"class_type": "VAELoader", "inputs": {"vae_name": files.get("vae")}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["3", 0], "text": prompt}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["3", 0], "text": negative_prompt}},
            "7": {"class_type": "AudioEncoderLoader", "inputs": {"audio_encoder_name": files.get("audio_encoder")}},
            "8": {"class_type": "LoadAudio", "inputs": {"audio": audio_filename}},
            "9": {"class_type": "AudioEncoderEncode", "inputs": {"audio_encoder": ["7", 0], "audio": ["8", 0]}},
            "10": {"class_type": "LoadImage", "inputs": {"image": image_filename}},
            "11": {"class_type": "WanSoundImageToVideo", "inputs": {
                "positive": ["5", 0], "negative": ["6", 0], "vae": ["4", 0], "width": width, "height": height,
                "length": num_frames, "batch_size": 1, "audio_encoder_output": ["9", 0], "ref_image": ["10", 0]}},
            "12": {"class_type": "KSampler", "inputs": {
                "model": ["2", 0], "positive": ["11", 0], "negative": ["11", 1], "latent_image": ["11", 2],
                "seed": seed, "steps": num_inference_steps, "cfg": guidance_scale,
                "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1.0}},
            # Plain VAEDecode, as rendered at 832x480 on a 16 GB card; the
            # tiled decode _build_vae_decode_node picks from 720 px up was never
            # run on this model.
            "13": {"class_type": "VAEDecode", "inputs": {"samples": ["12", 0], "vae": ["4", 0]}},
            "14": {"class_type": "VHS_VideoCombine", "inputs": {
                "images": ["13", 0], "frame_rate": fps, "loop_count": 0, "filename_prefix": filename_prefix,
                "format": "video/h264-mp4", "pix_fmt": "yuv420p", "crf": 17, "save_metadata": False,
                "pingpong": False, "save_output": True}},
        }
        if motion_filename:
            nid = str(_next_node_id(workflow))
            workflow[nid] = {"class_type": "VHS_LoadVideo", "inputs": {
                "video": motion_filename, "force_rate": 0, "custom_width": 0, "custom_height": 0,
                "frame_load_cap": 0, "skip_first_frames": 0, "select_every_nth": 1}}
            workflow["11"]["inputs"]["ref_motion"] = [nid, 0]
        if redraw:
            nid = _next_node_id(workflow)
            load, fit, encode = str(nid), str(nid + 1), str(nid + 2)
            workflow[load] = {"class_type": "VHS_LoadVideo", "inputs": {
                "video": redraw["filename"], "force_rate": 0, "custom_width": 0, "custom_height": 0,
                "frame_load_cap": num_frames, "skip_first_frames": redraw["skip"],
                "select_every_nth": redraw["every"]}}
            workflow[fit] = {"class_type": "ImageScale", "inputs": {
                "image": [load, 0], "upscale_method": "lanczos", "width": width, "height": height, "crop": "center"}}
            workflow[encode] = {"class_type": "VAEEncodeTiled", "inputs": {
                "pixels": [fit, 0], "vae": ["4", 0], "tile_size": 512, "overlap": 64,
                "temporal_size": 64, "temporal_overlap": 8}}
            workflow["12"]["inputs"].update(latent_image=[encode, 0], denoise=float(redraw["denoise"]))
            workflow["13"] = self._build_vae_decode_node(
                "12", "4", width, height, model_key=model_key, num_frames=num_frames)
        chain = ([{"filename": lora_file, "strength": lora_strength}] if lora_file else []) + list(extra_loras or [])
        if chain:
            model_ref, _ = self._chain_model_only_loras(workflow, ["1", 0], chain, _next_node_id(workflow))
            workflow["2"]["inputs"]["model"] = model_ref
        frames_node = "13"
        extend_samplers = []
        if chunks > 1:
            take = ["12", 0]
            for i in range(1, int(chunks)):
                nid = _next_node_id(workflow)
                ext, sampler, joined = str(nid), str(nid + 1), str(nid + 2)
                workflow[ext] = {"class_type": "WanSoundImageToVideoExtend", "inputs": {
                    "positive": ["5", 0], "negative": ["6", 0], "vae": ["4", 0], "length": num_frames,
                    "video_latent": take, "audio_encoder_output": ["9", 0], "ref_image": ["10", 0]}}
                workflow[sampler] = {"class_type": "KSampler", "inputs": {
                    **workflow["12"]["inputs"], "positive": [ext, 0], "negative": [ext, 1],
                    "latent_image": [ext, 2], "seed": seed + i}}
                extend_samplers.append(sampler)
                workflow[joined] = {"class_type": "LatentConcat", "inputs": {
                    "samples1": take, "samples2": [sampler, 0], "dim": "t"}}
                take = [joined, 0]
            # The template's ending: the first latent is repeated ahead of the
            # take and the three frames that adds are dropped after the decode,
            # which keeps picture and voice in step from the first frame.
            nid = _next_node_id(workflow)
            first, lead, kept = str(nid), str(nid + 1), str(nid + 2)
            workflow[first] = {"class_type": "LatentCut", "inputs": {
                "samples": take, "dim": "t", "index": 0, "amount": 1}}
            workflow[lead] = {"class_type": "LatentConcat", "inputs": {
                "samples1": [first, 0], "samples2": take, "dim": "t"}}
            workflow["13"] = self._build_vae_decode_node(
                lead, "4", width, height, model_key=model_key, num_frames=s2v_take_frames(num_frames, chunks))
            workflow[kept] = {"class_type": "ImageFromBatch", "inputs": {
                "image": ["13", 0], "batch_index": 3, "length": 4096}}
            workflow["14"]["inputs"]["images"] = [kept, 0]
            frames_node = kept
        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow, source_node_id=frames_node, video_combine_node_id="14",
                base_fps=fps, multiplier=interpolation_multiplier,
            )
        # ModelSamplingSD3 reads the loader (or its LoRA) directly, so a pin lands between them.
        self._pin_model_attention(workflow, model_key, speed_profile)
        if chain:
            for sampler in extend_samplers:
                workflow[sampler]["inputs"]["model"] = self._copy_model_chain(workflow, ["2", 0])
        return workflow

    def _create_ltx23_t2v_workflow(
        self,
        prompt: str,
        negative_prompt: str = "",
        model_key: str = "ltx23-distilled-fp8",
        num_frames: int = 65,
        num_inference_steps: int = 8,
        guidance_scale: float = 1.0,
        width: int = 768,
        height: int = 512,
        seed: Optional[int] = None,
        fps: float = 16.0,
        interpolation_multiplier: int = 1,
        audio_out: bool = False,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
    ) -> dict:
        """LTX-2.3 distilled T2V — AV-aware core ComfyUI graph.

        LTX-2.3 is an audio-video model: sampling on a video-only latent crashes
        in rotary PE with T=0 audio (`reshape [2, 0, 32, -1]`). We always concat
        an empty audio latent, sample the AV pair, then separate and decode video.

        Graph: UNETLoader + DualCLIPLoader(ltxv) + video VAE + audio VAE →
        CLIPTextEncode ×2 → EmptyLTXVLatentVideo + LTXVEmptyLatentAudio →
        LTXVConcatAVLatent → LTXVConditioning → ModelSamplingLTXV → KSampler →
        LTXVSeparateAVLatent → VAEDecode → VHS_VideoCombine.
        """
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        self._ensure_ltx_models()
        cfg = self.LTX_MODELS.get(model_key, {})
        unet = cfg.get("unet") or "ltx-2.3-22b-distilled-1.1_transformer_only_fp8_scaled.safetensors"
        clip = text_encoder or cfg.get("clip") or "gemma_3_12B_it_fp4_mixed.safetensors"
        text_proj = cfg.get("text_projection") or "ltx-2.3_text_projection_bf16.safetensors"
        vae = cfg.get("vae") or "LTX23_video_vae_bf16.safetensors"
        audio_vae = cfg.get("audio_vae") or "LTX23_audio_vae_bf16.safetensors"
        length = self._ltx_frame_count(num_frames)

        if not negative_prompt:
            negative_prompt = (
                "blurry, low quality, worst quality, deformed, disfigured, poor anatomy, "
                "bad proportions, extra limbs, static, jitter, morphing, watermark"
            )

        clip_device = self._text_encoder_device(model_key)

        workflow = {
            "1": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": unet, "weight_dtype": "default"},
            },
            "2": {
                "class_type": "DualCLIPLoader",
                "inputs": {
                    "clip_name1": clip,
                    "clip_name2": text_proj,
                    "type": "ltxv",
                    "device": clip_device,
                },
            },
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
            "4": {"class_type": "LTXVAudioVAELoader", "inputs": {"ckpt_name": audio_vae}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": negative_prompt}},
            "7": {
                "class_type": "EmptyLTXVLatentVideo",
                "inputs": {
                    "width": width,
                    "height": height,
                    "length": length,
                    "batch_size": 1,
                },
            },
            "8": {
                "class_type": "LTXVEmptyLatentAudio",
                "inputs": {
                    "frames_number": length,
                    "frame_rate": float(fps),
                    "batch_size": 1,
                    "audio_vae": ["4", 0],
                },
            },
            "9": {
                "class_type": "LTXVConcatAVLatent",
                "inputs": {"video_latent": ["7", 0], "audio_latent": ["8", 0]},
            },
            "10": {
                "class_type": "LTXVConditioning",
                "inputs": {
                    "positive": ["5", 0],
                    "negative": ["6", 0],
                    "frame_rate": float(fps),
                },
            },
            "11": {
                "class_type": "ModelSamplingLTXV",
                "inputs": {
                    "model": ["1", 0],
                    "max_shift": 2.05,
                    "base_shift": 0.95,
                    "latent": ["9", 0],
                },
            },
            "12": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["11", 0],
                    "positive": ["10", 0],
                    "negative": ["10", 1],
                    "latent_image": ["9", 0],
                    "seed": seed,
                    "steps": max(1, int(num_inference_steps or 8)),
                    "cfg": float(guidance_scale if guidance_scale is not None else 1.0),
                    "sampler_name": "euler_ancestral_cfg_pp",
                    "scheduler": "simple",
                    "denoise": 1.0,
                },
            },
            "13": {
                "class_type": "LTXVSeparateAVLatent",
                "inputs": {"av_latent": ["12", 0]},
            },
            "14": self._build_vae_decode_node("13", "3", width, height, model_key=model_key, num_frames=length),
            "15": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["14", 0],
                    "frame_rate": float(fps),
                    "loop_count": 0,
                    "filename_prefix": "ltx23_t2v",
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {"hidden": False, "paused": False, "params": {}},
                },
            },
        }

        if audio_out:
            self._add_av_audio_decode(workflow, "13", "4", "15")

        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="14",
                video_combine_node_id="15",
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )
        self._stack_user_loras(workflow, extra_loras)
        self._pin_model_attention(workflow, model_key, speed_profile)
        return workflow


    def _create_ltx23_i2v_workflow(
        self,
        image_filename: str,
        prompt: str,
        negative_prompt: str = "",
        model_key: str = "ltx23-distilled-fp8",
        num_frames: int = 65,
        num_inference_steps: int = 8,
        guidance_scale: float = 1.0,
        width: int = 768,
        height: int = 512,
        seed: Optional[int] = None,
        fps: float = 16.0,
        interpolation_multiplier: int = 1,
        strength: float = 1.0,
        audio_out: bool = False,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
    ) -> dict:
        """LTX-2.3 distilled I2V — AV concat path with LTXVImgToVideo start frame."""
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        self._ensure_ltx_models()
        cfg = self.LTX_MODELS.get(model_key, {})
        unet = cfg.get("unet") or "ltx-2.3-22b-distilled-1.1_transformer_only_fp8_scaled.safetensors"
        clip = text_encoder or cfg.get("clip") or "gemma_3_12B_it_fp4_mixed.safetensors"
        text_proj = cfg.get("text_projection") or "ltx-2.3_text_projection_bf16.safetensors"
        vae = cfg.get("vae") or "LTX23_video_vae_bf16.safetensors"
        audio_vae = cfg.get("audio_vae") or "LTX23_audio_vae_bf16.safetensors"
        length = self._ltx_frame_count(num_frames)
        clip_device = self._text_encoder_device(model_key)

        if not negative_prompt:
            negative_prompt = (
                "blurry, low quality, worst quality, deformed, disfigured, poor anatomy, "
                "bad proportions, extra limbs, static, jitter, morphing, watermark"
            )

        workflow = {
            "1": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": unet, "weight_dtype": "default"},
            },
            "2": {
                "class_type": "DualCLIPLoader",
                "inputs": {
                    "clip_name1": clip,
                    "clip_name2": text_proj,
                    "type": "ltxv",
                    "device": clip_device,
                },
            },
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
            "4": {"class_type": "LTXVAudioVAELoader", "inputs": {"ckpt_name": audio_vae}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
            "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": negative_prompt}},
            "7": {"class_type": "LoadImage", "inputs": {"image": image_filename}},
            "8": {
                "class_type": "LTXVPreprocess",
                "inputs": {"image": ["7", 0], "img_compression": 18},
            },
            "9": {
                "class_type": "LTXVImgToVideo",
                "inputs": {
                    "positive": ["5", 0],
                    "negative": ["6", 0],
                    "vae": ["3", 0],
                    "image": ["8", 0],
                    "width": width,
                    "height": height,
                    "length": length,
                    "batch_size": 1,
                    "strength": float(strength),
                },
            },
            "10": {
                "class_type": "LTXVEmptyLatentAudio",
                "inputs": {
                    "frames_number": length,
                    "frame_rate": float(fps),
                    "batch_size": 1,
                    "audio_vae": ["4", 0],
                },
            },
            "11": {
                "class_type": "LTXVConcatAVLatent",
                "inputs": {"video_latent": ["9", 2], "audio_latent": ["10", 0]},
            },
            "12": {
                "class_type": "LTXVConditioning",
                "inputs": {
                    "positive": ["9", 0],
                    "negative": ["9", 1],
                    "frame_rate": float(fps),
                },
            },
            "13": {
                "class_type": "ModelSamplingLTXV",
                "inputs": {
                    "model": ["1", 0],
                    "max_shift": 2.05,
                    "base_shift": 0.95,
                    "latent": ["11", 0],
                },
            },
            "14": {
                "class_type": "KSampler",
                "inputs": {
                    "model": ["13", 0],
                    "positive": ["12", 0],
                    "negative": ["12", 1],
                    "latent_image": ["11", 0],
                    "seed": seed,
                    "steps": max(1, int(num_inference_steps or 8)),
                    "cfg": float(guidance_scale if guidance_scale is not None else 1.0),
                    "sampler_name": "euler_ancestral_cfg_pp",
                    "scheduler": "simple",
                    "denoise": 1.0,
                },
            },
            "15": {
                "class_type": "LTXVSeparateAVLatent",
                "inputs": {"av_latent": ["14", 0]},
            },
            "16": self._build_vae_decode_node("15", "3", width, height, model_key=model_key, num_frames=length),
            "17": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["16", 0],
                    "frame_rate": float(fps),
                    "loop_count": 0,
                    "filename_prefix": "ltx23_i2v",
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {"hidden": False, "paused": False, "params": {}},
                },
            },
        }

        if audio_out:
            self._add_av_audio_decode(workflow, "15", "4", "17")

        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="16",
                video_combine_node_id="17",
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )
        self._stack_user_loras(workflow, extra_loras)
        self._pin_model_attention(workflow, model_key, speed_profile)
        return workflow


    # Official LTX-2.5 distilled sigma schedules (ComfyUI 0.32 T2V/I2V templates).
    _LTX25_STAGE1_SIGMAS = "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"
    _LTX25_STAGE2_SIGMAS = "0.909375, 0.725, 0.421875, 0.0"

    @staticmethod
    def _ltx25_stage1_size(width: int, height: int, align: int = 32) -> tuple[int, int]:
        """Half-res stage-1 so the x2 latent upsampler lands on the requested size."""
        w = max(align, (int(width) // 2) // align * align)
        h = max(align, (int(height) // 2) // align * align)
        return w, h

    def _ltx25_loader_cfg(self, model_key: str) -> dict:
        self._ensure_ltx_models()
        cfg = self.LTX_MODELS.get(model_key, {})
        return {
            "unet": cfg.get("unet") or "ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors",
            "clip": cfg.get("clip") or "gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors",
            "vae": cfg.get("vae") or "ltx-2.5-video-vae-bf16.safetensors",
            "audio_vae": cfg.get("audio_vae") or "ltx-2.5-audio-vae-bf16.safetensors",
            "upscale_model": cfg.get("upscale_model") or "ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors",
            "loader": cfg.get("loader") or "safetensors",
        }

    @staticmethod
    def _ltx25_model_loaders(files: dict, clip_device: str) -> dict:
        """Nodes 1 (transformer) and 2 (Gemma 4 encoder) of the LTX-2.5 graphs.

        GGUF entries load through ComfyUI-GGUF: UnetLoaderGGUF and
        CLIPLoaderGGUF (type ltxv, no device input). The encoder GGUF loads only
        with Guaardvark's ComfyUI-GGUF patch (architecture gemma4, #534).
        """
        if files.get("loader") == "gguf":
            return {
                "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": files["unet"]}},
                "2": {"class_type": "CLIPLoaderGGUF",
                      "inputs": {"clip_name": files["clip"], "type": "ltxv"}},
            }
        return {
            "1": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": files["unet"], "weight_dtype": "default"},
            },
            "2": {
                "class_type": "CLIPLoader",
                "inputs": {
                    "clip_name": files["clip"],
                    "type": "ltxv",
                    "device": clip_device,
                },
            },
        }

    @staticmethod
    def _ltx25_default_negative(negative_prompt: str) -> str:
        if negative_prompt:
            return negative_prompt
        return (
            "blurry, low quality, worst quality, deformed, disfigured, poor anatomy, "
            "bad proportions, extra limbs, static, jitter, morphing, watermark"
        )

    def _create_ltx25_t2v_workflow(
        self,
        prompt: str,
        negative_prompt: str = "",
        model_key: str = "ltx25-distilled-int8",
        num_frames: int = 65,
        num_inference_steps: int = 8,
        guidance_scale: float = 1.0,
        width: int = 768,
        height: int = 512,
        seed: Optional[int] = None,
        fps: float = 16.0,
        interpolation_multiplier: int = 1,
        audio_out: bool = False,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
    ) -> dict:
        """LTX-2.5 distilled T2V — official two-stage ComfyUI graph, video-only decode.

        Stage 1 runs at half the requested size; LTXVLatentUpsampler ×2 restores
        the user-facing resolution so 16GB cards stay at 768×512 out, not 1536×1024.

        Graph: UNETLoader + CLIPLoader(ltxv) + DiffVAE + audio VAE →
        CLIPTextEncode ×2 → EmptyLTXVLatentVideo (half) + LTXVEmptyLatentAudio →
        concat → CFGGuider + ManualSigmas stage-1 → upsample → CFGGuider stage-2 →
        separate → VAEDecode → VHS_VideoCombine.

        Audio is sampled (required by rotary PE) then discarded — same contract as 2.3.
        """
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        files = dict(self._ltx25_loader_cfg(model_key))
        if text_encoder:
            files["clip"] = text_encoder
        length = self._ltx_frame_count(num_frames)
        stage_w, stage_h = self._ltx25_stage1_size(width, height)
        clip_device = self._text_encoder_device(model_key)
        negative_prompt = self._ltx25_default_negative(negative_prompt)
        cfg = float(guidance_scale if guidance_scale is not None else 1.0)
        # Distilled schedule is fixed; keep the arg for API symmetry / logging.
        _ = num_inference_steps

        workflow = {
            **self._ltx25_model_loaders(files, clip_device),
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": files["vae"]}},
            "4": {"class_type": "LTXVAudioVAELoader", "inputs": {"ckpt_name": files["audio_vae"]}},
            "5": {
                "class_type": "LatentUpscaleModelLoader",
                "inputs": {"model_name": files["upscale_model"]},
            },
            "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
            "7": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": negative_prompt}},
            "8": {
                "class_type": "EmptyLTXVLatentVideo",
                "inputs": {
                    "width": stage_w,
                    "height": stage_h,
                    "length": length,
                    "batch_size": 1,
                },
            },
            "9": {
                "class_type": "LTXVEmptyLatentAudio",
                "inputs": {
                    "frames_number": length,
                    "frame_rate": float(fps),
                    "batch_size": 1,
                    "audio_vae": ["4", 0],
                },
            },
            "10": {
                "class_type": "LTXVConcatAVLatent",
                "inputs": {"video_latent": ["8", 0], "audio_latent": ["9", 0]},
            },
            "11": {
                "class_type": "LTXVConditioning",
                "inputs": {
                    "positive": ["6", 0],
                    "negative": ["7", 0],
                    "frame_rate": float(fps),
                },
            },
            "12": {
                "class_type": "CFGGuider",
                "inputs": {
                    "model": ["1", 0],
                    "positive": ["11", 0],
                    "negative": ["11", 1],
                    "cfg": cfg,
                },
            },
            "13": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
            "13b": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "gradient_estimation"}},
            "14": {
                "class_type": "ManualSigmas",
                "inputs": {"sigmas": self._LTX25_STAGE1_SIGMAS},
            },
            "15": {
                "class_type": "RandomNoise",
                "inputs": {"noise_seed": seed},
            },
            "16": {
                "class_type": "SamplerCustomAdvanced",
                "inputs": {
                    "noise": ["15", 0],
                    "guider": ["12", 0],
                    "sampler": ["13", 0],
                    "sigmas": ["14", 0],
                    "latent_image": ["10", 0],
                },
            },
            "17": {
                "class_type": "LTXVSeparateAVLatent",
                "inputs": {"av_latent": ["16", 0]},
            },
            "18": {
                "class_type": "LTXVLatentUpsampler",
                "inputs": {
                    "samples": ["17", 0],
                    "upscale_model": ["5", 0],
                    "vae": ["3", 0],
                },
            },
            "19": {
                "class_type": "LTXVConcatAVLatent",
                "inputs": {"video_latent": ["18", 0], "audio_latent": ["17", 1]},
            },
            "20": {
                "class_type": "ManualSigmas",
                "inputs": {"sigmas": self._LTX25_STAGE2_SIGMAS},
            },
            "20b": {
                "class_type": "RandomNoise",
                "inputs": {"noise_seed": (seed + 1) % (2**31)},
            },
            "21": {
                "class_type": "SamplerCustomAdvanced",
                "inputs": {
                    "noise": ["20b", 0],
                    "guider": ["12", 0],
                    "sampler": ["13b", 0],
                    "sigmas": ["20", 0],
                    "latent_image": ["19", 0],
                },
            },
            "22": {
                "class_type": "LTXVSeparateAVLatent",
                "inputs": {"av_latent": ["21", 0]},
            },
            "23": self._build_vae_decode_node("22", "3", width, height, model_key=model_key, num_frames=length),
            "24": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["23", 0],
                    "frame_rate": float(fps),
                    "loop_count": 0,
                    "filename_prefix": "ltx25_t2v",
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {"hidden": False, "paused": False, "params": {}},
                },
            },
        }

        if audio_out:
            self._add_av_audio_decode(workflow, "22", "4", "24")

        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="23",
                video_combine_node_id="24",
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )
        self._stack_user_loras(workflow, extra_loras)
        self._pin_model_attention(workflow, model_key, speed_profile)
        return workflow

    def _create_ltx25_i2v_workflow(
        self,
        image_filename: str,
        prompt: str,
        negative_prompt: str = "",
        model_key: str = "ltx25-distilled-int8",
        num_frames: int = 65,
        num_inference_steps: int = 8,
        guidance_scale: float = 1.0,
        width: int = 768,
        height: int = 512,
        seed: Optional[int] = None,
        fps: float = 16.0,
        interpolation_multiplier: int = 1,
        strength: float = 1.0,
        audio_out: bool = False,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
    ) -> dict:
        """LTX-2.5 distilled I2V — two-stage stack with LTXVImgToVideo start frame."""
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        files = dict(self._ltx25_loader_cfg(model_key))
        if text_encoder:
            files["clip"] = text_encoder
        length = self._ltx_frame_count(num_frames)
        stage_w, stage_h = self._ltx25_stage1_size(width, height)
        clip_device = self._text_encoder_device(model_key)
        negative_prompt = self._ltx25_default_negative(negative_prompt)
        cfg = float(guidance_scale if guidance_scale is not None else 1.0)
        _ = num_inference_steps

        workflow = {
            **self._ltx25_model_loaders(files, clip_device),
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": files["vae"]}},
            "4": {"class_type": "LTXVAudioVAELoader", "inputs": {"ckpt_name": files["audio_vae"]}},
            "5": {
                "class_type": "LatentUpscaleModelLoader",
                "inputs": {"model_name": files["upscale_model"]},
            },
            "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
            "7": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": negative_prompt}},
            "8": {"class_type": "LoadImage", "inputs": {"image": image_filename}},
            "9": {
                "class_type": "LTXVPreprocess",
                "inputs": {"image": ["8", 0], "img_compression": 18},
            },
            "10": {
                "class_type": "LTXVImgToVideo",
                "inputs": {
                    "positive": ["6", 0],
                    "negative": ["7", 0],
                    "vae": ["3", 0],
                    "image": ["9", 0],
                    "width": stage_w,
                    "height": stage_h,
                    "length": length,
                    "batch_size": 1,
                    "strength": float(strength),
                },
            },
            "11": {
                "class_type": "LTXVEmptyLatentAudio",
                "inputs": {
                    "frames_number": length,
                    "frame_rate": float(fps),
                    "batch_size": 1,
                    "audio_vae": ["4", 0],
                },
            },
            "12": {
                "class_type": "LTXVConcatAVLatent",
                "inputs": {"video_latent": ["10", 2], "audio_latent": ["11", 0]},
            },
            "13": {
                "class_type": "LTXVConditioning",
                "inputs": {
                    "positive": ["10", 0],
                    "negative": ["10", 1],
                    "frame_rate": float(fps),
                },
            },
            "14": {
                "class_type": "CFGGuider",
                "inputs": {
                    "model": ["1", 0],
                    "positive": ["13", 0],
                    "negative": ["13", 1],
                    "cfg": cfg,
                },
            },
            "15": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
            "15b": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "gradient_estimation"}},
            "16": {
                "class_type": "ManualSigmas",
                "inputs": {"sigmas": self._LTX25_STAGE1_SIGMAS},
            },
            "17": {
                "class_type": "RandomNoise",
                "inputs": {"noise_seed": seed},
            },
            "18": {
                "class_type": "SamplerCustomAdvanced",
                "inputs": {
                    "noise": ["17", 0],
                    "guider": ["14", 0],
                    "sampler": ["15", 0],
                    "sigmas": ["16", 0],
                    "latent_image": ["12", 0],
                },
            },
            "19": {
                "class_type": "LTXVSeparateAVLatent",
                "inputs": {"av_latent": ["18", 0]},
            },
            "20": {
                "class_type": "LTXVLatentUpsampler",
                "inputs": {
                    "samples": ["19", 0],
                    "upscale_model": ["5", 0],
                    "vae": ["3", 0],
                },
            },
            # Re-anchor the source image on the upscaled latent before stage-2
            # sampling (official distilled-I2V structure) — without this, stage 2
            # re-paints full-res detail guided by text alone and identity drifts.
            "20b": {
                "class_type": "LTXVImgToVideoInplace",
                "inputs": {
                    "vae": ["3", 0],
                    "image": ["9", 0],
                    "latent": ["20", 0],
                    "strength": float(strength),
                    "bypass": False,
                },
            },
            "21": {
                "class_type": "LTXVConcatAVLatent",
                "inputs": {"video_latent": ["20b", 0], "audio_latent": ["19", 1]},
            },
            "22": {
                "class_type": "ManualSigmas",
                "inputs": {"sigmas": self._LTX25_STAGE2_SIGMAS},
            },
            "22b": {
                "class_type": "RandomNoise",
                "inputs": {"noise_seed": (seed + 1) % (2**31)},
            },
            "23": {
                "class_type": "SamplerCustomAdvanced",
                "inputs": {
                    "noise": ["22b", 0],
                    "guider": ["14", 0],
                    "sampler": ["15b", 0],
                    "sigmas": ["22", 0],
                    "latent_image": ["21", 0],
                },
            },
            "24": {
                "class_type": "LTXVSeparateAVLatent",
                "inputs": {"av_latent": ["23", 0]},
            },
            "25": self._build_vae_decode_node("24", "3", width, height, model_key=model_key, num_frames=length),
            "26": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["25", 0],
                    "frame_rate": float(fps),
                    "loop_count": 0,
                    "filename_prefix": "ltx25_i2v",
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {"hidden": False, "paused": False, "params": {}},
                },
            },
        }

        if audio_out:
            self._add_av_audio_decode(workflow, "24", "4", "26")

        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="25",
                video_combine_node_id="26",
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )
        self._stack_user_loras(workflow, extra_loras)
        self._pin_model_attention(workflow, model_key, speed_profile)
        return workflow


    # ── HunyuanVideo (Tencent, 13B) ────────────────────────────────────────
    # Guidance-distilled flow model: no negative prompt; the guidance scale rides
    # in FluxGuidance. Values mirror ComfyUI's bundled hunyuan_video template.
    HUNYUAN_SHIFT = 7.0
    HUNYUAN_VAE_TILE = {"tile_size": 256, "overlap": 64, "temporal_size": 64, "temporal_overlap": 8}
    # I2V v2 ("replace") weights. Higher = more weight on the text prompt vs the image.
    HUNYUAN_I2V_IMAGE_INTERLEAVE = 4

    def _hunyuan_cfg(self, model_key: str, fallback_key: str) -> dict:
        cfg = self.HUNYUAN_MODELS.get(model_key) or self.HUNYUAN_MODELS.get(fallback_key) or {}
        return {
            "unet": cfg.get("unet") or f"hunyuan-video-{'i2v' if 'i2v' in fallback_key else 't2v'}-720p-Q5_K_M.gguf",
            "clip_l": cfg.get("clip_l") or "clip_l.safetensors",
            "clip_llava": cfg.get("clip_llava") or "llava_llama3_fp8_scaled.safetensors",
            "vae": cfg.get("vae") or "hunyuan_video_vae_bf16.safetensors",
            "clip_vision": cfg.get("clip_vision") or "llava_llama3_vision.safetensors",
        }

    def _hunyuan_loader_nodes(self, cfg: dict) -> dict:
        """Nodes 1-3: GGUF UNet, DualCLIPLoader (clip_l + LLaVA-3), VAE."""
        from backend.services.video_render_limits import text_encoder_device
        clip_device = text_encoder_device("", family="hunyuan")
        logger.info("HunyuanVideo workflow unet=%s clip_device=%s", cfg["unet"], clip_device)
        return {
            "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": cfg["unet"]}},
            "2": {
                "class_type": "DualCLIPLoader",
                "inputs": {
                    "clip_name1": cfg["clip_l"],
                    "clip_name2": cfg["clip_llava"],
                    "type": "hunyuan_video",
                    "device": clip_device,
                },
            },
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": cfg["vae"]}},
        }

    def _hunyuan_tail_nodes(
        self,
        *,
        guidance_node: str,
        latent: list,
        num_inference_steps: int,
        seed: int,
        fps: int,
        filename_prefix: str,
    ) -> dict:
        """Nodes 20-27: shift → guider/scheduler/sampler → tiled decode → mp4 mux."""
        return {
            "20": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": self.HUNYUAN_SHIFT}},
            "21": {"class_type": "BasicGuider", "inputs": {"model": ["20", 0], "conditioning": [guidance_node, 0]}},
            "22": {
                "class_type": "BasicScheduler",
                "inputs": {"model": ["20", 0], "scheduler": "simple", "steps": num_inference_steps, "denoise": 1.0},
            },
            "23": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
            "24": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
            "25": {
                "class_type": "SamplerCustomAdvanced",
                "inputs": {
                    "noise": ["24", 0],
                    "guider": ["21", 0],
                    "sampler": ["23", 0],
                    "sigmas": ["22", 0],
                    "latent_image": latent,
                },
            },
            "26": {
                "class_type": "VAEDecodeTiled",
                "inputs": {"samples": ["25", 0], "vae": ["3", 0], **self.HUNYUAN_VAE_TILE},
            },
            "27": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["26", 0],
                    "frame_rate": fps,
                    "loop_count": 0,
                    "filename_prefix": filename_prefix,
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {"hidden": False, "paused": False, "params": {}},
                },
            },
        }

    def _create_hunyuan_t2v_workflow(
        self,
        prompt: str,
        model_key: str = "hunyuan-t2v",
        num_frames: int = 73,
        num_inference_steps: int = 20,
        guidance_scale: float = 6.0,
        width: int = 848,
        height: int = 480,
        seed: Optional[int] = None,
        fps: int = 24,
        interpolation_multiplier: int = 1,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
    ) -> dict:
        """HunyuanVideo text-to-video on ComfyUI's native nodes with a GGUF UNet.

        Graph: DualCLIPLoader(clip_l + LLaVA-3, hunyuan_video) → CLIPTextEncode →
        FluxGuidance → BasicGuider → SamplerCustomAdvanced (euler/simple, shift 7)
        → VAEDecodeTiled → VHS mp4. ``num_frames`` must already be 4n+1.
        """
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)
        cfg = self._hunyuan_cfg(model_key, "hunyuan-t2v")
        if text_encoder:
            cfg["clip_llava"] = text_encoder
        workflow = self._hunyuan_loader_nodes(cfg)
        workflow.update({
            "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": prompt}},
            "5": {"class_type": "FluxGuidance", "inputs": {"conditioning": ["4", 0], "guidance": guidance_scale}},
            "6": {
                "class_type": "EmptyHunyuanLatentVideo",
                "inputs": {"width": width, "height": height, "length": num_frames, "batch_size": 1},
            },
        })
        workflow.update(self._hunyuan_tail_nodes(
            guidance_node="5",
            latent=["6", 0],
            num_inference_steps=num_inference_steps,
            seed=seed,
            fps=fps,
            filename_prefix="hunyuan_t2v",
        ))
        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="26",
                video_combine_node_id="27",
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )
        self._stack_user_loras(workflow, extra_loras)
        self._pin_model_attention(workflow, model_key, speed_profile)
        return workflow

    def _create_hunyuan_i2v_workflow(
        self,
        image_filename: str,
        prompt: str,
        model_key: str = "hunyuan-i2v",
        num_frames: int = 73,
        num_inference_steps: int = 20,
        guidance_scale: float = 6.0,
        width: int = 848,
        height: int = 480,
        seed: Optional[int] = None,
        fps: int = 24,
        interpolation_multiplier: int = 1,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
    ) -> dict:
        """HunyuanVideo image-to-video (v2 "replace" conditioning).

        The start frame goes through the LLaVA vision tower into
        TextEncodeHunyuanVideo_ImageToVideo and is also written into the first
        latent frame by HunyuanImageToVideo; sampling/decoding matches the T2V graph.
        """
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)
        cfg = self._hunyuan_cfg(model_key, "hunyuan-i2v")
        if text_encoder:
            cfg["clip_llava"] = text_encoder
        workflow = self._hunyuan_loader_nodes(cfg)
        workflow.update({
            "4": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": cfg["clip_vision"]}},
            "5": {"class_type": "LoadImage", "inputs": {"image": image_filename}},
            "6": {"class_type": "CLIPVisionEncode", "inputs": {"clip_vision": ["4", 0], "image": ["5", 0], "crop": "center"}},
            "7": {
                "class_type": "TextEncodeHunyuanVideo_ImageToVideo",
                "inputs": {
                    "clip": ["2", 0],
                    "clip_vision_output": ["6", 0],
                    "prompt": prompt,
                    "image_interleave": self.HUNYUAN_I2V_IMAGE_INTERLEAVE,
                },
            },
            "8": {
                "class_type": "HunyuanImageToVideo",
                "inputs": {
                    "positive": ["7", 0],
                    "vae": ["3", 0],
                    "width": width,
                    "height": height,
                    "length": num_frames,
                    "batch_size": 1,
                    "guidance_type": "v2 (replace)",
                    "start_image": ["5", 0],
                },
            },
            "9": {"class_type": "FluxGuidance", "inputs": {"conditioning": ["8", 0], "guidance": guidance_scale}},
        })
        workflow.update(self._hunyuan_tail_nodes(
            guidance_node="9",
            latent=["8", 1],
            num_inference_steps=num_inference_steps,
            seed=seed,
            fps=fps,
            filename_prefix="hunyuan_i2v",
        ))
        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="26",
                video_combine_node_id="27",
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )
        self._stack_user_loras(workflow, extra_loras)
        self._pin_model_attention(workflow, model_key, speed_profile)
        return workflow

    # ── MiniMax H3 ────────────────────────────────────────────────────────────

    def _minimax_loader_cfg(self, model_key: str) -> dict:
        self._ensure_minimax_models()
        cfg = self.MINIMAX_MODELS.get(model_key, {})
        return {
            "unet": cfg.get("unet") or "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
            "clip": cfg.get("clip") or "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
            "vae": cfg.get("vae") or "minimax_h3_video_vae_fp16.safetensors",
            "audio_vae": cfg.get("audio_vae") or "minimax_h3_audio_vae_fp32.safetensors",
        }

    @staticmethod
    def _minimax_clip_device() -> str:
        """Where the Qwen3-VL 32B encoder loads. Unlike Wan/LTX this is not
        pinned to CPU on 16GB cards: the encoder ships as NVFP4, which ComfyUI
        runs as emulated ops on pre-Blackwell GPUs, and emulating a 32B model on
        the CPU is the slowest possible way to run it. Let ComfyUI partial-load
        it on the GPU (the official template does the same). The Wan override
        is honoured for anyone who wants to force it."""
        from backend.services.video_render_limits import text_encoder_device
        return text_encoder_device("", family="minimax")

    def _create_minimax_ref_workflow(
        self,
        prompt: str,
        model_key: str = "minimax-h3-ref2va-int8",
        num_frames: int = 124,
        num_inference_steps: int = 20,
        width: int = 864,
        height: int = 480,
        seed: Optional[int] = None,
        fps: float = 24.0,
        interpolation_multiplier: int = 1,
        ref_images: Optional[list] = None,
        ref_videos: Optional[list] = None,
        ref_audios: Optional[list] = None,
        ref_image_size: str = "match",
        lora_name: Optional[str] = None,
        lora_strength: float = 1.0,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
    ) -> dict:
        """MiniMax H3 ref2va graph — the official video_minimax_h3_r2v template.

        Same spine as the fl2va graph (ids 1-4 loaders, 7-14 sampler and
        decode, 15 LoRA) with MiniMaxH3ReferenceToVideo at 6. Its grown inputs
        are addressed the way the API JSON of the template does: dotted and
        zero-based (``ref_images.ref_image_0``). Prompt tags stay one-based
        (``<Picture 1>``) and follow wiring order: images, then each video's
        soundtrack right before the video, then standalone audio.

        ``ref_images``: filenames in ComfyUI's input/. ``ref_videos``: dicts
        ``{"filename": str, "audio": True | False | "<audio filename>"}`` —
        True wires the clip's own soundtrack from VHS_LoadVideo, a filename
        loads a separate track. Videos are resampled to 24 fps and capped at
        the model's longest clip; the node crops to its valid lengths.
        Reference loaders sit at 20+ (images), 30+ (videos), 33+ (their
        separate soundtracks) and 36+ (standalone audio).
        """
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        files = self._minimax_loader_cfg(model_key)
        if text_encoder:
            files["clip"] = text_encoder
        length = self._minimax_frame_count(num_frames)
        steps = int(num_inference_steps or 20)
        max_ref_frames = 362  # 15 s at 24 fps on the 17k+5 grid

        # Each kind of reference has a fixed id range; one more than a range
        # holds would overwrite the next range's loaders (or the LoRA chain at
        # 40) without a word. The registry's ref_limits stay inside these.
        for kind, count in (("images", len(ref_images or [])), ("videos", len(ref_videos or [])),
                            ("audios", len(ref_audios or []))):
            first, slots = _MINIMAX_REF_RANGES[kind]
            if count > slots:
                raise ValueError(f"MiniMax H3 reference graph takes at most {slots} {kind}, got {count}")

        ref_inputs: dict = {}
        workflow = {
            "1": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": files["unet"], "weight_dtype": "default"},
            },
            "2": {
                "class_type": "CLIPLoader",
                "inputs": {
                    "clip_name": files["clip"],
                    "type": "minimax",
                    "device": self._minimax_clip_device(),
                },
            },
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": files["vae"]}},
            "4": {"class_type": "VAELoader", "inputs": {"vae_name": files["audio_vae"]}},
        }
        for i, filename in enumerate(ref_images or []):
            nid = str(_MINIMAX_REF_RANGES["images"][0] + i)
            workflow[nid] = {"class_type": "LoadImage", "inputs": {"image": filename}}
            ref_inputs[f"ref_images.ref_image_{i}"] = [nid, 0]
        for k, video in enumerate(ref_videos or []):
            vid_id = str(_MINIMAX_REF_RANGES["videos"][0] + k)
            workflow[vid_id] = {
                "class_type": "VHS_LoadVideo",
                "inputs": {
                    "video": video["filename"],
                    "force_rate": 24,
                    "custom_width": 0,
                    "custom_height": 0,
                    "frame_load_cap": max_ref_frames,
                    "skip_first_frames": 0,
                    "select_every_nth": 1,
                },
            }
            ref_inputs[f"ref_videos.ref_video_{k}"] = [vid_id, 0]
            audio = video.get("audio", True)
            if audio is True:
                ref_inputs[f"ref_video_audios.ref_video_audio_{k}"] = [vid_id, 2]
            elif audio:
                aud_id = str(_MINIMAX_REF_RANGES["video_audios"][0] + k)
                workflow[aud_id] = {"class_type": "LoadAudio", "inputs": {"audio": audio}}
                ref_inputs[f"ref_video_audios.ref_video_audio_{k}"] = [aud_id, 0]
        for j, filename in enumerate(ref_audios or []):
            nid = str(_MINIMAX_REF_RANGES["audios"][0] + j)
            workflow[nid] = {"class_type": "LoadAudio", "inputs": {"audio": filename}}
            ref_inputs[f"ref_audios.ref_audio_{j}"] = [nid, 0]

        workflow["6"] = {
            "class_type": "MiniMaxH3ReferenceToVideo",
            "inputs": {
                "clip": ["2", 0],
                "vae": ["3", 0],
                "audio_vae": ["4", 0],
                "prompt": prompt,
                "width": int(width),
                "height": int(height),
                "length": length,
                "ref_image_size": ref_image_size if ref_image_size in ("match", "max") else "match",
                **ref_inputs,
            },
        }
        workflow.update({
            "7": {"class_type": "BasicGuider", "inputs": {"model": ["1", 0], "conditioning": ["6", 0]}},
            "8": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
            "9": {
                "class_type": "BasicScheduler",
                "inputs": {"model": ["1", 0], "scheduler": "simple", "steps": steps, "denoise": 1.0},
            },
            "10": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
            "11": {
                "class_type": "SamplerCustomAdvanced",
                "inputs": {
                    "noise": ["10", 0],
                    "guider": ["7", 0],
                    "sampler": ["8", 0],
                    "sigmas": ["9", 0],
                    "latent_image": ["6", 1],
                },
            },
            "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0], "vae": ["3", 0]}},
            "13": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["11", 0], "vae": ["4", 0]}},
            "14": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["12", 0],
                    "audio": ["13", 0],
                    "frame_rate": float(fps),
                    "loop_count": 0,
                    "filename_prefix": "minimax_h3_r2v",
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {"hidden": False, "paused": False, "params": {}},
                },
            },
        })
        if lora_name:
            workflow["15"] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {"model": ["1", 0], "lora_name": lora_name, "strength_model": float(lora_strength)},
            }
            workflow["7"]["inputs"]["model"] = ["15", 0]
            workflow["9"]["inputs"]["model"] = ["15", 0]
        model_ref = ["15", 0] if lora_name else ["1", 0]
        model_ref, _ = self._chain_model_only_loras(workflow, model_ref, extra_loras, 40)
        workflow["7"]["inputs"]["model"] = model_ref
        workflow["9"]["inputs"]["model"] = model_ref
        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow, source_node_id="12", video_combine_node_id="14",
                base_fps=fps, multiplier=interpolation_multiplier,
            )
        self._pin_model_attention(workflow, model_key, speed_profile)
        return workflow

    def _create_minimax_workflow(
        self,
        prompt: str,
        model_key: str = "minimax-h3-int8",
        num_frames: int = 124,
        num_inference_steps: int = 20,
        width: int = 864,
        height: int = 480,
        seed: Optional[int] = None,
        fps: float = 24.0,
        interpolation_multiplier: int = 1,
        image_filename: Optional[str] = None,
        last_frame_filename: Optional[str] = None,
        lora_name: Optional[str] = None,
        lora_strength: float = 1.0,
        extra_loras: Optional[list] = None,
        text_encoder: Optional[str] = None,
        guides: Optional[list] = None,
        speed_profile: Optional[str] = UNKNOWN_PROFILE,
    ) -> dict:
        """MiniMax H3 fl2va graph — the official ComfyUI template plus its optional inputs.

        UNETLoader (+ LoraLoaderModelOnly for a turbo speed profile) + CLIPLoader
        (minimax) + video VAE + audio VAE → MiniMaxH3ImageToVideo (prompt, optional
        first and last frame → conditioning and an empty joint video+audio latent)
        → zero or more MiniMaxH3AddGuide nodes (an image or an audio clip anchored
        at a frame index; the audio anchor is a condition, not a copied track,
        but the model reproduces it almost verbatim: a 4 s narration anchored at
        frame 0 came back with a 0.91 waveform correlation and a 0.99 envelope
        correlation, measured 2026-09-01) → BasicGuider (the template runs
        no CFG, so there is no negative prompt and guidance_scale is not a knob)
        → SamplerCustomAdvanced (res_multistep / simple) → VAEDecode +
        VAEDecodeAudio → VHS_VideoCombine with the audio track muxed in.

        Node ids 1-14 are the template and stay stable for the tests; 15 is the
        LoRA, 16 the last frame, 17+ the guide pairs (loader, AddGuide).

        ``guides`` entries are ``{"kind": "audio"|"image", "filename": <name in
        ComfyUI's input/>, "frame_idx": int}``; a frame index outside the clip is
        rejected here with a plain message rather than as ComfyUI's validation
        dump. Negative indices count from the end, as the node does.

        The model's whole point is native audio, so unlike the LTX builders the
        audio latent is decoded and kept. Decode is the plain VAEDecode the
        template uses: the sampler output is a nested (video, audio) latent and
        VAEDecodeTiled has not been tried against it.
        """
        if seed is None:
            seed = int(time.time() * 1000) % (2**31)

        files = self._minimax_loader_cfg(model_key)
        if text_encoder:
            files["clip"] = text_encoder
        length = self._minimax_frame_count(num_frames)
        steps = int(num_inference_steps or 20)

        workflow = {
            "1": {
                "class_type": "UNETLoader",
                "inputs": {"unet_name": files["unet"], "weight_dtype": "default"},
            },
            "2": {
                "class_type": "CLIPLoader",
                "inputs": {
                    "clip_name": files["clip"],
                    "type": "minimax",
                    "device": self._minimax_clip_device(),
                },
            },
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": files["vae"]}},
            "4": {"class_type": "VAELoader", "inputs": {"vae_name": files["audio_vae"]}},
            "6": {
                "class_type": "MiniMaxH3ImageToVideo",
                "inputs": {
                    "clip": ["2", 0],
                    "vae": ["3", 0],
                    "prompt": prompt,
                    "width": int(width),
                    "height": int(height),
                    "length": length,
                },
            },
            "7": {
                "class_type": "BasicGuider",
                "inputs": {"model": ["1", 0], "conditioning": ["6", 0]},
            },
            "8": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
            "9": {
                "class_type": "BasicScheduler",
                "inputs": {
                    "model": ["1", 0],
                    "scheduler": "simple",
                    "steps": steps,
                    "denoise": 1.0,
                },
            },
            "10": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
            "11": {
                "class_type": "SamplerCustomAdvanced",
                "inputs": {
                    "noise": ["10", 0],
                    "guider": ["7", 0],
                    "sampler": ["8", 0],
                    "sigmas": ["9", 0],
                    "latent_image": ["6", 1],
                },
            },
            "12": {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["11", 0], "vae": ["3", 0]},
            },
            "13": {
                "class_type": "VAEDecodeAudio",
                "inputs": {"samples": ["11", 0], "vae": ["4", 0]},
            },
            "14": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["12", 0],
                    "audio": ["13", 0],
                    "frame_rate": float(fps),
                    "loop_count": 0,
                    "filename_prefix": (
                        "minimax_h3_flf2v" if (image_filename and last_frame_filename)
                        else "minimax_h3_l2v" if last_frame_filename
                        else "minimax_h3_i2v" if image_filename
                        else "minimax_h3_t2v"
                    ),
                    "format": "video/h264-mp4",
                    "pix_fmt": "yuv420p",
                    "crf": 19,
                    "save_metadata": True,
                    "pingpong": False,
                    "save_output": True,
                    "videopreview": {"hidden": False, "paused": False, "params": {}},
                },
            },
        }

        if image_filename:
            # The node stretches the first frame to the canvas itself
            # (MiniMaxH3ImageToVideo._resize "disabled"), so no pre-scale node.
            workflow["5"] = {"class_type": "LoadImage", "inputs": {"image": image_filename}}
            workflow["6"]["inputs"]["first_frame"] = ["5", 0]
        if last_frame_filename:
            workflow["16"] = {"class_type": "LoadImage", "inputs": {"image": last_frame_filename}}
            workflow["6"]["inputs"]["last_frame"] = ["16", 0]

        if lora_name:
            # Model-only LoRA: the turbo distillations touch the transformer, not
            # the encoder. Both the guider and the scheduler read the patched model.
            workflow["15"] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {"model": ["1", 0], "lora_name": lora_name, "strength_model": float(lora_strength)},
            }
            workflow["7"]["inputs"]["model"] = ["15", 0]
            workflow["9"]["inputs"]["model"] = ["15", 0]

        model_ref = ["15", 0] if lora_name else ["1", 0]
        model_ref, _ = self._chain_model_only_loras(workflow, model_ref, extra_loras, 40)
        workflow["7"]["inputs"]["model"] = model_ref
        workflow["9"]["inputs"]["model"] = model_ref

        conditioning = ["6", 0]
        next_id = 17
        for guide in guides or []:
            kind = (guide or {}).get("kind")
            filename = (guide or {}).get("filename")
            frame_idx = int((guide or {}).get("frame_idx") or 0)
            if kind not in ("audio", "image") or not filename:
                raise ValueError(f"guide needs kind audio|image and a filename: {guide!r}")
            if not -length <= frame_idx < length:
                raise ValueError(
                    f"guide frame_idx {frame_idx} is outside the clip's {length} frames"
                )
            # User LoRAs already sit at 40+; a guide pair never takes an id in use.
            while str(next_id) in workflow or str(next_id + 1) in workflow:
                next_id += 1
            loader_id, guide_id = str(next_id), str(next_id + 1)
            next_id += 2
            if kind == "audio":
                workflow[loader_id] = {"class_type": "LoadAudio", "inputs": {"audio": filename}}
                inputs = {
                    "positive": conditioning,
                    "audio_vae": ["4", 0],
                    "latent": ["6", 1],
                    "audio": [loader_id, 0],
                    "frame_idx": frame_idx,
                }
            else:
                workflow[loader_id] = {"class_type": "LoadImage", "inputs": {"image": filename}}
                inputs = {
                    "positive": conditioning,
                    "vae": ["3", 0],
                    "latent": ["6", 1],
                    "image": [loader_id, 0],
                    "frame_idx": frame_idx,
                }
            workflow[guide_id] = {"class_type": "MiniMaxH3AddGuide", "inputs": inputs}
            conditioning = [guide_id, 0]
        workflow["7"]["inputs"]["conditioning"] = conditioning

        if interpolation_multiplier > 1:
            self._add_rife_interpolation(
                workflow,
                source_node_id="12",
                video_combine_node_id="14",
                base_fps=fps,
                multiplier=interpolation_multiplier,
            )
        self._pin_model_attention(workflow, model_key, speed_profile)
        return workflow

    # VAEDecodeTiled's temporal_size input (frames per piece): min, max, step.
    _VAE_TEMPORAL_SIZE_LIMITS = (8, 4096, 4)

    # A clip up to this long decodes as one temporal piece even where the model
    # does not need it whole: at 64 a default 65-frame LTX clip was cut into a
    # piece of eight latent frames and a piece of one, with a seam between them.
    _VAE_ONE_PIECE_MAX_FRAMES = 96

    def _vae_temporal_size(self, model_key: Optional[str], num_frames: Optional[int]) -> int:
        """Frames per temporal piece: the whole clip for a model that declares
        vae_decode_whole_clip or a clip of up to _VAE_ONE_PIECE_MAX_FRAMES, else 64."""
        low, high, step = self._VAE_TEMPORAL_SIZE_LIMITS
        if not model_key or not vae_decode_whole_clip(model_key, self._model_family(model_key)):
            frames = int(num_frames or 0)
            if 64 < frames <= self._VAE_ONE_PIECE_MAX_FRAMES:
                return -(-frames // step) * step
            return 64
        if not num_frames:
            return high
        return min(high, max(low, -(-int(num_frames) // step) * step))

    def _build_vae_decode_node(self, samples_node: str, vae_node: str, width: int, height: int,
                               *, model_key: Optional[str] = None, num_frames: Optional[int] = None) -> dict:
        """Pick the right VAE decode strategy based on resolution.

        Standard VAEDecode works fine for tiny tests. Above that, tiled decoding
        saves your VRAM from a very bad day. Lowered threshold to 720 for video.
        The tiles are spatial and, unless the model's VAE needs the whole clip in
        one piece, also temporal (64 frames).
        """
        use_tiled = width >= 720 or height >= 720
        if use_tiled:
            return {
                "class_type": "VAEDecodeTiled",
                "inputs": {
                    "samples": [samples_node, 0],
                    "vae": [vae_node, 0],
                    "tile_size": 480,
                    "overlap": 64,
                    "temporal_size": self._vae_temporal_size(model_key, num_frames),
                    "temporal_overlap": 8,
                }
            }
        return {
            "class_type": "VAEDecode",
            "inputs": {
                "samples": [samples_node, 0],
                "vae": [vae_node, 0],
            }
        }


    def _add_av_audio_decode(self, workflow: dict, separate_node_id: str, audio_vae_node_id: str,
                             video_combine_node_id: str) -> str:
        """Decode the audio half of an LTX AV latent and mux it into the clip.

        LTX-2.3/2.5 sample a joint video+audio latent; the builders separated it
        and decoded only the video, discarding a soundtrack that was already
        computed. This inserts LTXVAudioVAEDecode on the separate node's audio
        output (index 1) and points VHS_VideoCombine's ``audio`` at it, the way
        the official templates feed CreateVideo. RIFE and the upscaler only
        rewire ``images``, so the audio survives them. Returns the new node id.
        """
        node_id = str(_next_node_id(workflow))
        workflow[node_id] = {
            "class_type": "LTXVAudioVAEDecode",
            "inputs": {"samples": [separate_node_id, 1], "audio_vae": [audio_vae_node_id, 0]},
        }
        workflow[video_combine_node_id]["inputs"]["audio"] = [node_id, 0]
        return node_id

    def _add_rife_interpolation(
        self,
        workflow: dict,
        source_node_id: str,
        video_combine_node_id: str,
        base_fps: int,
        multiplier: int = 2,
    ) -> dict:
        """Insert a RIFE VFI interpolation node between a frame source and VHS_VideoCombine.

        Args:
            workflow: The ComfyUI workflow dict (modified in-place).
            source_node_id: Node ID that outputs IMAGE frames (e.g. VAEDecode).
            video_combine_node_id: Node ID of VHS_VideoCombine to rewire.
            base_fps: The original frame rate before interpolation.
            multiplier: Frame multiplier (2 = double FPS, 4 = quad FPS).

        Returns:
            The modified workflow dict.
        """
        rife_node_id = str(_next_node_id(workflow))

        # Insert RIFE VFI node
        workflow[rife_node_id] = {
            "class_type": "RIFE VFI",
            "inputs": {
                "frames": [source_node_id, 0],
                "ckpt_name": "rife49.pth",
                "clear_cache_after_n_frames": 10,
                "multiplier": multiplier,
                "fast_mode": True,
                "ensemble": True,
                "scale_factor": 1.0,
                "dtype": "float32",
                "torch_compile": False,
                "batch_size": 1,
            }
        }

        # Rewire VHS_VideoCombine to take frames from RIFE instead of source
        workflow[video_combine_node_id]["inputs"]["images"] = [rife_node_id, 0]
        workflow[video_combine_node_id]["inputs"]["frame_rate"] = base_fps * multiplier

        logger.info(
            f"Added RIFE interpolation (x{multiplier}): "
            f"node {source_node_id} -> RIFE({rife_node_id}) -> VHS_VideoCombine({video_combine_node_id}), "
            f"FPS {base_fps} -> {base_fps * multiplier}"
        )

        return workflow


    def _add_upscale_node(
        self,
        workflow: dict,
        source_node_id: str,
        video_combine_node_id: str,
    ) -> dict:
        """Insert Real-ESRGAN 2x upscale between a frame source and VHS_VideoCombine.

        Args:
            workflow: The ComfyUI workflow dict (modified in-place).
            source_node_id: Node ID that outputs IMAGE frames (e.g. RIFE or VAEDecode).
            video_combine_node_id: Node ID of VHS_VideoCombine to rewire.

        Returns:
            The modified workflow dict.
        """
        first = _next_node_id(workflow)
        loader_id, upscale_id = str(first), str(first + 1)

        # Load the upscale model
        workflow[loader_id] = {
            "class_type": "UpscaleModelLoader",
            "inputs": {
                "model_name": "RealESRGAN_x2.pth",
            }
        }

        # Apply upscaling to frames
        workflow[upscale_id] = {
            "class_type": "ImageUpscaleWithModel",
            "inputs": {
                "upscale_model": [loader_id, 0],
                "image": [source_node_id, 0],
            }
        }

        # Rewire VHS_VideoCombine to take frames from upscaler
        workflow[video_combine_node_id]["inputs"]["images"] = [upscale_id, 0]

        logger.info(
            f"Added Real-ESRGAN 2x upscale: "
            f"node {source_node_id} -> Upscale({upscale_id}) -> VHS_VideoCombine({video_combine_node_id})"
        )

        return workflow


    def _stack_user_loras(self, workflow: dict, extra_loras: Optional[list], unet_node: str = "1") -> dict:
        """Insert LoraLoaderModelOnly nodes between the UNET loader and every
        node that reads it as ``model``. Ids continue after the graph's highest
        numeric id, so any builder can call this after assembling its dict."""
        if not extra_loras:
            return workflow
        # Consumers are collected before the chain is added: the first LoRA
        # node reads the UNET directly and must keep doing so.
        consumers = [
            node["inputs"] for node in workflow.values()
            if isinstance(node, dict) and isinstance(node.get("inputs"), dict)
            and node["inputs"].get("model") == [unet_node, 0]
        ]
        model_ref, _ = self._chain_model_only_loras(workflow, [unet_node, 0], extra_loras, _next_node_id(workflow))
        for inputs in consumers:
            inputs["model"] = model_ref
        return workflow

    def _launch_attention(self) -> Optional[str]:
        """The non-default attention backend ComfyUI was launched with (ck, sage,
        auto) when it also offers ModelAttentionBackend to override it per model;
        None on a default launch, where the graph is left as ComfyUI builds it."""
        from backend.services.comfyui_launch_flags import ATTENTION_BACKENDS, ATTENTION_DEFAULT, ATTENTION_ENV
        choice = (os.environ.get(ATTENTION_ENV) or ATTENTION_DEFAULT).strip().lower()
        if choice not in ATTENTION_BACKENDS or choice == ATTENTION_DEFAULT:
            return None
        try:
            return choice if self.comfy_node_available("ModelAttentionBackend") else None
        except Exception:
            return None

    def _attention_pin_wanted(self) -> bool:
        return self._launch_attention() is not None

    def _apply_declared_attention(self, workflow: dict, model_key: str, refs: list, start_id: int,
                                  speed_profile: Optional[str] = UNKNOWN_PROFILE) -> list:
        """Put a ModelAttentionBackend after each model ref when the launch uses a
        backend the entry has not verified for this speed profile
        (video_render_limits.attention_pin); returns the new refs."""
        from backend.services.video_render_limits import attention_pin
        launch = self._launch_attention()
        target = attention_pin(model_key, speed_profile, launch, self._model_family(model_key)) if launch else None
        names = {"pytorch": "pytorch attention"}
        if target not in names:
            return list(refs)
        out = []
        for i, ref in enumerate(refs):
            sid = str(int(start_id) + i)
            workflow[sid] = {"class_type": "ModelAttentionBackend", "inputs": {"model": ref, "attention": names[target]}}
            out.append([sid, 0])
        return out

    _MODEL_SOURCES = ("UNETLoader", "UnetLoaderGGUF", "LoraLoaderModelOnly")

    def _pin_model_attention(self, workflow: dict, model_key: str, speed_profile: Optional[str]) -> dict:
        """Pin attention on every model edge leaving the loader and LoRA chain,
        for builders whose model chain has no fixed ids."""
        edges = {}
        for node in workflow.values():
            inputs = node.get("inputs") or {}
            ref = inputs.get("model")
            if (isinstance(ref, list) and len(ref) == 2 and ref[0] in workflow
                    and node.get("class_type") not in (*self._MODEL_SOURCES, "ModelAttentionBackend")
                    and workflow[ref[0]].get("class_type") in self._MODEL_SOURCES):
                edges.setdefault(tuple(ref), []).append(inputs)
        if not edges:
            return workflow
        sources = [list(ref) for ref in edges]
        pinned = self._apply_declared_attention(workflow, model_key, sources, _next_node_id(workflow), speed_profile)
        for ref, new_ref in zip(edges, pinned):
            for inputs in edges[ref]:
                inputs["model"] = new_ref
        return workflow

    def _copy_model_chain(self, workflow: dict, model_ref: list) -> list:
        """A second copy of the nodes between a loader and ``model_ref`` (LoRAs,
        attention pin, sampling shift), for a sampler that runs after the model
        was unloaded once in the same prompt.

        plugins/comfyui/scripts/start.sh makes ComfyUI drop a model's LoRA
        patches when it unloads, and with --disable-smart-memory any VAE encode
        or decode between two samplers unloads it. A second sampler reading the
        same patched model would then run without the LoRAs; its own copy of
        the chain is patched when it loads."""
        node = workflow[model_ref[0]]
        if "model" not in (node.get("inputs") or {}):
            return list(model_ref)  # the loader: shared, it carries no patches
        inputs = dict(node.get("inputs") or {})
        upstream = inputs.get("model")
        if isinstance(upstream, list) and len(upstream) == 2 and upstream[0] in workflow:
            inputs["model"] = self._copy_model_chain(workflow, upstream)
        nid = str(_next_node_id(workflow))
        workflow[nid] = {"class_type": node.get("class_type"), "inputs": inputs}
        return [nid, model_ref[1]]

    def _chain_model_only_loras(self, workflow: dict, model_ref: list, loras: Optional[list], start_id: int,
                                *, expert: Optional[str] = None) -> tuple:
        """Stack LoraLoaderModelOnly nodes after model_ref. Returns (new_ref, next_id).

        ``expert`` ("high" or "low") names the Wan 14B expert this chain feeds:
        a row made for the other expert is left out, a row that names none goes
        on both."""
        current = model_ref
        nid = int(start_id)
        for spec in loras or []:
            name = (spec or {}).get("filename") or (spec or {}).get("lora_name")
            if not name:
                continue
            if expert and (spec or {}).get("expert") not in (None, expert):
                continue
            sid = str(nid)
            nid += 1
            strength = (spec or {}).get("strength")
            workflow[sid] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {
                    "model": current,
                    "lora_name": name,
                    "strength_model": float(0.7 if strength is None else strength),
                },
            }
            current = [sid, 0]
        return current, nid

    def _add_face_detailer_node(self, workflow: dict, source_node_id: str, video_combine_node_id: str) -> dict:
        """Insert FaceRestoreWithModel node for human realism before VHS_VideoCombine.
        """
        first = _next_node_id(workflow)
        restore_loader_id, restore_node_id = str(first), str(first + 1)
        
        workflow[restore_loader_id] = {
            "class_type": "FaceRestoreModelLoader",
            "inputs": {
                "model_name": "codeformer.pth"
            }
        }
        
        workflow[restore_node_id] = {
            "class_type": "FaceRestoreCFWithModel",
            "inputs": {
                "facerestore_model": [restore_loader_id, 0],
                "image": [source_node_id, 0],
                "facedetection": "retinaface_resnet50",
                "codeformer_fidelity": 0.5,
            },
        }

        # Rewire VHS_VideoCombine to take frames from FaceRestore
        workflow[video_combine_node_id]["inputs"]["images"] = [restore_node_id, 0]

        logger.info(f"Added FaceRestoreCFWithModel ({restore_node_id}) after node {source_node_id}")
        return workflow


    def _add_frame_export(self, workflow: dict, item_id) -> bool:
        """Q3: tee the FINAL frames (the exact images feeding VHS_VideoCombine — after
        any upscale / face-restore / RIFE interpolation) into a lossless PNG sequence
        ALONGSIDE the MP4. Additive: never disturbs the video path; if the frame source
        can't be found we just skip. The PNGs let the user stitch in their own editor
        without the h264/yuv420p loss the MP4 carries."""
        try:
            vhs_node_id = next(
                (nid for nid, node in workflow.items() if node.get("class_type") == "VHS_VideoCombine"),
                None,
            )
            if not vhs_node_id:
                return False
            source_ref = workflow[vhs_node_id]["inputs"].get("images", [None])[0]
            if not source_ref:
                return False
            import re as _re
            slug = _re.sub(r"[^A-Za-z0-9_-]", "_", str(item_id or "clip"))
            nid = _next_node_id(workflow)
            while str(nid) in workflow:
                nid += 1
            workflow[str(nid)] = {
                "class_type": "SaveImage",
                "inputs": {
                    "filename_prefix": f"frames/{slug}_frame",
                    "images": [source_ref, 0],
                },
            }
            logger.info("Frame export enabled: SaveImage(%s) tapped from frame source %s", nid, source_ref)
            return True
        except Exception as e:
            logger.warning("Frame export node not added (non-fatal): %s", e)
            return False

