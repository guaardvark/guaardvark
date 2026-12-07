
import logging
import os
import uuid
import gc
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

from backend.services.local_weights import from_pretrained_local, is_cached  # noqa: E402

# expandable_segments only off ROCm, where it corrupts results (backend/utils/alloc_conf.py).
from backend.utils.alloc_conf import apply as _apply_alloc_conf  # noqa: E402

logger.info("PYTORCH_CUDA_ALLOC_CONF=%s", _apply_alloc_conf(
    "expandable_segments:True,max_split_size_mb:512,garbage_collection_threshold:0.8"))

try:
    import imageio
    imageio_available = True
except Exception as e:
    logger.warning(f"imageio not available: {e}")
    imageio_available = False

try:
    from PIL import Image
    pillow_available = True
except Exception as e:
    logger.warning(f"Pillow not available: {e}")
    pillow_available = False

try:
    import torch
    torch_available = True
except Exception as e:
    logger.warning(f"PyTorch not available: {e}")
    torch_available = False

try:
    from diffusers import StableVideoDiffusionPipeline, DiffusionPipeline
    diffusers_available = True
    svd_available = True
except Exception as e:
    logger.warning(f"Diffusers/SVD not available for video generation: {e}")
    DiffusionPipeline = None
    StableVideoDiffusionPipeline = None
    diffusers_available = False
    svd_available = False

try:
    from diffusers import CogVideoXPipeline, CogVideoXImageToVideoPipeline
    cogvideox_available = True
except Exception as e:
    logger.warning(f"CogVideoX not available: {e}")
    CogVideoXPipeline = None
    CogVideoXImageToVideoPipeline = None
    cogvideox_available = False

# --- MPS (Apple Silicon) support for offline video (ported/adapted for L/M users) ---
# Must stay above the `gpu_available` computation below: that runs at import and
# calls this, and on a non-CUDA machine the `or` does not short-circuit away.
def _mps_available() -> bool:
    """Apple Silicon Metal (MPS) backend present?
    Mirrors the pattern from feat/mac-mps-video preview (kept minimal & testable).
    """
    try:
        return bool(torch_available and torch.backends.mps.is_available())
    except Exception:
        return False


# Edge audit (P3 + lead): graceful degradation on CPU-only / non-NVIDIA.
# Heavy video gens (CogVideoX 8-16GB+, SVD) require an accelerator (CUDA or MPS).
# Advertise unavailable with a clear reason instead of runtime OOM or silent fail.
# MPS support added for macOS / Apple Silicon users (L/M focus).
try:
    from backend.services.gpu_resource_coordinator import get_gpu_coordinator
    _gpu_coord = get_gpu_coordinator()
    _nvidia_gpu = bool(_gpu_coord.has_gpu()) if hasattr(_gpu_coord, "has_gpu") else (torch_available and torch.cuda.is_available())
except Exception:
    _nvidia_gpu = bool(torch_available and torch.cuda.is_available())
gpu_available = bool(_nvidia_gpu) or _mps_available()

cogvideox_available = cogvideox_available and gpu_available
svd_available = svd_available and gpu_available
diffusers_available = diffusers_available and gpu_available
video_generator_available = cogvideox_available or svd_available or diffusers_available


def _select_accelerator():
    """Pick (device, dtype) for offline video gen. CUDA > MPS > CPU.

    On MPS: bfloat16 (Cog recommended, Metal supported) + MPS fallback env.
    CUDA paths and dtypes left byte-identical to original.
    """
    if not torch_available:
        return "cpu", None
    if torch.cuda.is_available():
        return "cuda", torch.float16
    if _mps_available():
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        return "mps", torch.bfloat16
    return "cpu", torch.float32


def _accel_cleanup() -> None:
    """Flush the active accelerator's cache (CUDA or MPS). No-op on CPU, never
    raises. Used at model-unload points so a Mac frees unified memory on a model
    swap (the realistic OOM moment). Per-frame diagnostic flushes elsewhere stay
    CUDA-only on purpose — they're harmless no-ops on MPS."""
    try:
        if torch_available and torch.cuda.is_available():
            torch.cuda.empty_cache()
        elif _mps_available():
            torch.mps.empty_cache()
    except Exception:
        pass


# Adaptive low-spec profile (issue #43 Tier 1 scaffold). The STRUCTURE is here;
# the exact thresholds are TENTATIVE and need tuning on real Apple hardware
# (Tier 2 — a Mac tester picks the numbers that actually fit each memory class).
# Not yet wired into request clamping — it currently advises, it doesn't enforce.
def recommended_video_caps(device: str, mem_gb: float | None) -> dict:
    """Suggested upper bounds for a memory class. CUDA/none → no extra caps
    (existing 16GB presets handle NVIDIA). MPS → conservative caps scaled by
    unified memory. Returns {} when no caps apply."""
    if device != "mps":
        return {}
    m = mem_gb or 0
    # TENTATIVE — confirm/adjust on hardware (#43 Tier 2).
    if m and m < 24:        # 8–16 GB Macs: keep it small or it swaps to death
        return {"max_dim": 384, "max_frames": 25, "max_steps": 30, "tier": "mps-low"}
    if m and m < 48:        # 24–32 GB
        return {"max_dim": 512, "max_frames": 49, "max_steps": 40, "tier": "mps-mid"}
    return {"max_dim": 720, "max_frames": 81, "max_steps": 50, "tier": "mps-high"}  # 48GB+


try:
    from backend.config import CACHE_DIR
    config_available = True
except ImportError:
    config_available = False
    CACHE_DIR = "/tmp/guaardvark_cache"

try:
    from backend.services.gpu_resource_coordinator import get_gpu_coordinator
    gpu_coordinator_available = True
except ImportError:
    gpu_coordinator_available = False
    get_gpu_coordinator = None

try:
    from backend.services.offline_image_generator import (
        get_image_generator,
        ImageGenerationRequest,
    )
    image_generator_available = True
except ImportError as e:
    logger.warning(f"Image generator not available for text-to-video: {e}")
    image_generator_available = False
    get_image_generator = None
    ImageGenerationRequest = None


def force_clear_gpu_memory() -> dict:
    result = {"success": False, "before": {}, "after": {}, "freed_gb": 0}

    if not torch_available or not torch.cuda.is_available():
        # MPS (Apple Silicon) uses unified memory and a different API than CUDA —
        # do a best-effort cache flush and report honestly instead of bailing with
        # "CUDA not available" (Mac/MPS support). CUDA path below is unchanged.
        if _mps_available():
            try:
                torch.mps.empty_cache()
                result["success"] = True
                if hasattr(torch.mps, "current_allocated_memory"):
                    result["after"] = {
                        "allocated_gb": round(torch.mps.current_allocated_memory() / (1024**3), 3)
                    }
                else:
                    result["note"] = "MPS cache flushed (no per-process allocation API on this torch)"
            except Exception as e:
                result["error"] = f"MPS cleanup error: {e}"
            return result
        result["error"] = "CUDA not available"
        return result

    try:
        before_allocated = torch.cuda.memory_allocated() / (1024**3)
        before_reserved = torch.cuda.memory_reserved() / (1024**3)
        result["before"] = {"allocated_gb": before_allocated, "reserved_gb": before_reserved}

        logger.info(f"GPU memory before cleanup: {before_allocated:.2f} GB allocated, {before_reserved:.2f} GB reserved")

        if image_generator_available and get_image_generator is not None:
            try:
                img_gen = get_image_generator()
                if hasattr(img_gen, '_pipeline') and img_gen._pipeline is not None:
                    logger.info("Force unloading image generator pipeline...")
                    # The generator's own teardown detaches offload hooks under
                    # its generation lock; wait=False refuses mid-render.
                    if hasattr(img_gen, '_unload_pipeline'):
                        img_gen._unload_pipeline(wait=False)
                    else:
                        del img_gen._pipeline
                        img_gen._pipeline = None
            except Exception as e:
                logger.warning(f"Error unloading image generator: {e}")

        for _ in range(5):
            gc.collect()

        torch.cuda.empty_cache()
        torch.cuda.synchronize()

        torch.cuda.reset_peak_memory_stats()
        if hasattr(torch.cuda, 'reset_accumulated_memory_stats'):
            torch.cuda.reset_accumulated_memory_stats()

        if hasattr(torch.cuda, 'ipc_collect'):
            torch.cuda.ipc_collect()

        torch.cuda.empty_cache()
        torch.cuda.synchronize()

        gc.collect()
        torch.cuda.empty_cache()

        after_allocated = torch.cuda.memory_allocated() / (1024**3)
        after_reserved = torch.cuda.memory_reserved() / (1024**3)
        result["after"] = {"allocated_gb": after_allocated, "reserved_gb": after_reserved}
        result["freed_gb"] = before_reserved - after_reserved
        result["success"] = True

        logger.info(f"GPU memory after cleanup: {after_allocated:.2f} GB allocated, {after_reserved:.2f} GB reserved")
        logger.info(f"Freed approximately {result['freed_gb']:.2f} GB of GPU memory")

        return result

    except Exception as e:
        logger.error(f"Error during GPU memory cleanup: {e}")
        result["error"] = str(e)
        return result


@dataclass
class VideoGenerationRequest:
    prompt: str = ""
    negative_prompt: str = ""
    model: str = "cogvideox-5b"
    duration_frames: int = 25
    fps: int = 7
    width: int = 512
    height: int = 512
    motion_strength: float = 1.0
    num_inference_steps: int = 25
    guidance_scale: float = 7.5
    seed: Optional[int] = None
    generate_frames_only: bool = False
    frames_per_batch: int = 1
    combine_frames: bool = False
    output_dir: Optional[Path] = None
    metadata: Dict[str, str] = field(default_factory=dict)


@dataclass
class VideoGenerationResult:
    success: bool
    prompt_used: str = ""
    video_path: Optional[str] = None
    frame_paths: List[str] = field(default_factory=list)
    thumbnail_path: Optional[str] = None
    error: Optional[str] = None
    metadata: Dict[str, str] = field(default_factory=dict)


class OfflineVideoGenerator:

    # SVD (Stable Video Diffusion, 2023) retired 2026-05-29 — legacy 2-3.5s clips,
    # superseded by CogVideoX / Wan 2.2. Left empty so it's unselectable everywhere;
    # the SVD pipeline helpers below are now dead code kept only to avoid churn.
    SVD_MODELS = {}

    COGVIDEOX_MODELS = {
        "cogvideox-5b": {
            "repo": "THUDM/CogVideoX-5b",
            "type": "text2video",
            "max_frames": 49,
            "fps": 8,
            "resolution": (720, 480),
            "vram_required": 16,
        },
        "cogvideox-5b-i2v": {
            "repo": "THUDM/CogVideoX-5b-I2V",
            "type": "image2video",
            "max_frames": 49,
            "fps": 8,
            "resolution": (720, 480),
            "vram_required": 16,
        },
    }

    def __init__(self):
        project_root = Path(__file__).parent.parent.parent
        self.models_dir = project_root / "data" / "models" / "video_diffusion"
        self.cache_dir = Path(CACHE_DIR) / "generated_videos"
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self._svd_pipeline = None
        self._cogvideox_pipeline = None
        self._current_model = None
        self._current_model_type = None  # "svd" or "cogvideox"

        self.device, self.dtype = _select_accelerator()
        self.gpu_vram_gb = 0
        if self.device == "cuda":
            try:
                self.gpu_vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
            except Exception:
                self.gpu_vram_gb = 8
            logger.info(f"Video generator using CUDA with float16 (VRAM: {self.gpu_vram_gb:.1f}GB)")
        elif self.device == "mps":
            logger.info("Video generator using Apple MPS with bfloat16 (L/M support; unified memory)")
        else:
            # On an Intel Mac there's no MPS (Apple-Silicon only) — say so clearly
            # instead of a generic "CPU" line, since the user may expect Metal.
            import platform as _plat
            if _plat.system() == "Darwin":
                logger.info("Video generator using CPU with float32 — MPS needs Apple Silicon "
                            "(this looks like an Intel Mac); video generation will be slow.")
            else:
                logger.info("Video generator using CPU with float32")

        self.service_available = diffusers_available or pillow_available or imageio_available
        self.svd_available = svd_available and torch_available and image_generator_available
        self.cogvideox_available = cogvideox_available and torch_available
        self.ai_available = self.svd_available or self.cogvideox_available

        if not self.service_available:
            logger.error("Video generation service unavailable - missing required dependencies")
        else:
            models_str = []
            if self.svd_available:
                models_str.append("SVD")
            if self.cogvideox_available:
                models_str.append("CogVideoX")
            if models_str:
                logger.info(f"Video generation service available with AI support: {', '.join(models_str)}")
            else:
                logger.warning(
                    "Offline video generator loaded but NO AI model is available "
                    "(diffusers/CogVideoX/SVD not installed). Real video generation "
                    "will fail until a model is installed or ComfyUI is set up; "
                    "blank-placeholder fallback is disabled by default."
                )

    def _make_output_dirs(self, batch_dir: Path, item_id: str) -> Tuple[Path, Path, Path]:
        item_dir = batch_dir / item_id
        videos_dir = item_dir / "videos"
        frames_dir = item_dir / "frames"
        thumbs_dir = item_dir / "thumbnails"
        videos_dir.mkdir(parents=True, exist_ok=True)
        frames_dir.mkdir(parents=True, exist_ok=True)
        thumbs_dir.mkdir(parents=True, exist_ok=True)
        return videos_dir, frames_dir, thumbs_dir

    # The in-process diffusers cache (data/models/video_diffusion) is filled only
    # by backend/tools/video/download_cogvideox_models.py, run on purpose. Before
    # 2026-08-28 a cache miss here meant from_pretrained fetched ~20GB from
    # Hugging Face the moment ComfyUI happened to be down and the router fell
    # back to this backend.
    _INSTALL_HINT = (
        "Run backend/tools/video/download_cogvideox_models.py to populate the "
        "in-process cache, or start the ComfyUI plugin and use its models."
    )

    def is_model_cached(self, model_key: str) -> bool:
        """True when the diffusers snapshot for model_key is already in the
        in-process cache. Never touches the network."""
        cfg = self.COGVIDEOX_MODELS.get(model_key) or {}
        repo = cfg.get("repo") or self.SVD_MODELS.get(model_key)
        if not repo:
            return False
        return is_cached(repo, "model_index.json", cache_dir=self.models_dir)

    def _load_svd_pipeline(self, model_key: str = "svd"):
        if not svd_available:
            raise RuntimeError("SVD not available - diffusers not installed properly")

        model_id = self.SVD_MODELS.get(model_key, self.SVD_MODELS["svd"])

        if self._svd_pipeline is not None and self._current_model == model_id:
            return self._svd_pipeline

        if self._svd_pipeline is not None:
            del self._svd_pipeline
            self._svd_pipeline = None
            gc.collect()
            _accel_cleanup()

        gc.collect()
        if torch_available and torch.cuda.is_available():
            torch.cuda.empty_cache()
            logger.info(f"GPU memory before loading SVD: {torch.cuda.memory_allocated() / 1024**3:.2f} GB")

        logger.info(f"Loading SVD model: {model_id}")

        try:
            self._svd_pipeline = from_pretrained_local(
                StableVideoDiffusionPipeline, model_id,
                purpose="SVD video", install_hint=self._INSTALL_HINT,
                torch_dtype=self.dtype,
                variant="fp16" if self.dtype == torch.float16 else None,
                cache_dir=str(self.models_dir),
            )

            if self.device == "cuda":
                try:
                    self._svd_pipeline.enable_sequential_cpu_offload()
                    logger.info("Enabled sequential CPU offload for memory efficiency")
                except Exception as e:
                    logger.warning(f"Sequential CPU offload failed, trying model offload: {e}")
                    try:
                        self._svd_pipeline.enable_model_cpu_offload()
                        logger.info("Enabled model CPU offload")
                    except Exception as e2:
                        logger.warning(f"Model CPU offload also failed, using direct GPU: {e2}")
                        self._svd_pipeline.to(self.device)

                if hasattr(self._svd_pipeline, "enable_vae_slicing"):
                    self._svd_pipeline.enable_vae_slicing()
                    logger.info("Enabled VAE slicing")
            else:
                self._svd_pipeline.to(self.device)

            self._current_model = model_id
            logger.info(f"SVD model loaded successfully")
            return self._svd_pipeline

        except Exception as e:
            logger.error(f"Failed to load SVD model: {e}")
            raise RuntimeError(f"Failed to load SVD model: {e}")

    def _unload_image_generator(self):
        if image_generator_available:
            try:
                img_gen = get_image_generator()
                if hasattr(img_gen, '_pipeline') and img_gen._pipeline is not None:
                    logger.info("Unloading image generator pipeline to free GPU memory")
                    if hasattr(img_gen, '_unload_pipeline'):
                        img_gen._unload_pipeline(wait=False)
                    else:
                        del img_gen._pipeline
                        img_gen._pipeline = None
                    if hasattr(img_gen, '_loaded_model'):
                        img_gen._loaded_model = None
                    gc.collect()
                    if torch_available and torch.cuda.is_available():
                        torch.cuda.empty_cache()
                        torch.cuda.synchronize()
                    logger.info("Image generator unloaded successfully")
            except Exception as e:
                logger.warning(f"Failed to unload image generator: {e}")

    def _generate_initial_image(
        self,
        prompt: str,
        width: int,
        height: int,
        seed: Optional[int] = None,
        num_inference_steps: int = 25,
        guidance_scale: float = 7.5,
    ) -> Optional[Image.Image]:
        if not image_generator_available:
            logger.error("Image generator not available for text-to-video")
            return None

        try:
            img_generator = get_image_generator()
            img_request = ImageGenerationRequest(
                prompt=prompt,
                width=width,
                height=height,
                num_inference_steps=num_inference_steps,
                guidance_scale=guidance_scale,
                seed=seed,
                style="realistic",
            )
            result = img_generator.generate_image(img_request)

            if result.success and result.image_path:
                image = Image.open(result.image_path).convert("RGB")
                self._unload_image_generator()
                return image
            elif result.error:
                logger.error(f"Failed to generate initial image: {result.error}")
            return None

        except Exception as e:
            logger.error(f"Error generating initial image: {e}")
            return None

    def _unload_svd_pipeline(self):
        if self._svd_pipeline is not None:
            try:
                del self._svd_pipeline
                self._svd_pipeline = None
                if self._current_model_type == "svd":
                    self._current_model = None
                    self._current_model_type = None
                gc.collect()
                if torch_available and torch.cuda.is_available():
                    torch.cuda.empty_cache()
                logger.info("SVD pipeline unloaded to free GPU memory")
            except Exception as e:
                logger.warning(f"Failed to unload SVD pipeline: {e}")

    def _load_cogvideox_pipeline(self, model_key: str = "cogvideox-5b"):
        if not cogvideox_available:
            raise RuntimeError("CogVideoX not available - diffusers version may be too old")

        model_config = self.COGVIDEOX_MODELS.get(model_key)
        if not model_config:
            raise ValueError(f"Unknown CogVideoX model: {model_key}")

        model_id = model_config["repo"]
        model_type = model_config["type"]

        if self._cogvideox_pipeline is not None and self._current_model == model_id:
            return self._cogvideox_pipeline

        self._unload_all_pipelines()

        gc.collect()
        if torch_available and torch.cuda.is_available():
            torch.cuda.empty_cache()
            logger.info(f"GPU memory before loading CogVideoX: {torch.cuda.memory_allocated() / 1024**3:.2f} GB")

        logger.info(f"Loading CogVideoX model: {model_id} (type: {model_type})")

        try:
            if model_type == "image2video":
                PipelineClass = CogVideoXImageToVideoPipeline
            else:
                PipelineClass = CogVideoXPipeline

            use_dtype = self.dtype
            if torch_available and torch.cuda.is_available():
                if torch.cuda.is_bf16_supported():
                    use_dtype = torch.bfloat16
                    logger.info("Using bfloat16 for better memory efficiency")

            self._cogvideox_pipeline = from_pretrained_local(
                PipelineClass, model_id,
                purpose="CogVideoX (in-process)", install_hint=self._INSTALL_HINT,
                torch_dtype=use_dtype,
                cache_dir=str(self.models_dir),
            )

            if self.device == "cuda":
                try:
                    self._cogvideox_pipeline.enable_model_cpu_offload()
                    logger.info("Enabled model CPU offload for CogVideoX")
                except Exception as e:
                    logger.warning(f"Model CPU offload failed: {e}")
                    try:
                        self._cogvideox_pipeline.enable_sequential_cpu_offload()
                        logger.info("Enabled sequential CPU offload for CogVideoX")
                    except Exception as e2:
                        logger.warning(f"Sequential CPU offload also failed, using direct GPU: {e2}")
                        self._cogvideox_pipeline.to(self.device)

                if hasattr(self._cogvideox_pipeline, "vae"):
                    if hasattr(self._cogvideox_pipeline.vae, "enable_slicing"):
                        self._cogvideox_pipeline.vae.enable_slicing()
                    if hasattr(self._cogvideox_pipeline.vae, "enable_tiling"):
                        self._cogvideox_pipeline.vae.enable_tiling()
                    logger.info("Enabled VAE slicing and tiling for CogVideoX")
                if hasattr(self._cogvideox_pipeline, "enable_vae_slicing"):
                    self._cogvideox_pipeline.enable_vae_slicing()
                if hasattr(self._cogvideox_pipeline, "enable_vae_tiling"):
                    self._cogvideox_pipeline.enable_vae_tiling()
                
                if hasattr(self._cogvideox_pipeline, "enable_attention_slicing"):
                    try:
                        self._cogvideox_pipeline.enable_attention_slicing(slice_size="max")
                        logger.info("Enabled attention slicing for CogVideoX")
                    except Exception as e:
                        logger.warning(f"Attention slicing not available: {e}")
                
                try:
                    if hasattr(self._cogvideox_pipeline, "enable_xformers_memory_efficient_attention"):
                        self._cogvideox_pipeline.enable_xformers_memory_efficient_attention()
                        logger.info("Enabled xformers memory efficient attention for CogVideoX")
                except Exception as e:
                    logger.debug(f"xformers not available: {e}")
            else:
                self._cogvideox_pipeline.to(self.device)

            self._current_model = model_id
            self._current_model_type = "cogvideox"
            logger.info(f"CogVideoX model loaded successfully")
            return self._cogvideox_pipeline

        except Exception as e:
            logger.error(f"Failed to load CogVideoX model: {e}")
            raise RuntimeError(f"Failed to load CogVideoX model: {e}")

    def _unload_cogvideox_pipeline(self):
        if self._cogvideox_pipeline is not None:
            try:
                del self._cogvideox_pipeline
                self._cogvideox_pipeline = None
                if self._current_model_type == "cogvideox":
                    self._current_model = None
                    self._current_model_type = None
                gc.collect()
                _accel_cleanup()
                logger.info("CogVideoX pipeline unloaded to free GPU memory")
            except Exception as e:
                logger.warning(f"Failed to unload CogVideoX pipeline: {e}")

    def _unload_all_pipelines(self):
        self._unload_svd_pipeline()
        self._unload_cogvideox_pipeline()
        self._unload_image_generator()

    def _generate_cogvideox_frames(
        self,
        prompt: str,
        frames_dir: Path,
        num_frames: int = 49,
        num_inference_steps: int = 50,
        guidance_scale: float = 6.0,
        seed: Optional[int] = None,
        model_key: str = "cogvideox-5b",
        image: Optional[Image.Image] = None,
    ) -> List[str]:
        if not cogvideox_available:
            raise RuntimeError("CogVideoX not available")

        model_config = self.COGVIDEOX_MODELS.get(model_key)
        if not model_config:
            raise ValueError(f"Unknown CogVideoX model: {model_key}")

        frame_paths: List[str] = []

        try:
            logger.info("Aggressively freeing GPU memory before CogVideoX generation...")
            # Notify GPU orchestrator — evict ALL other models for exclusive video gen
            try:
                from backend.services.gpu_memory_orchestrator import get_orchestrator
                get_orchestrator().request_model(
                    "video:pipeline", vram_estimate_mb=14000, priority=95, exclusive=True
                )
            except Exception as _orch_err:
                logger.debug(f"GPU orchestrator unavailable (non-critical): {_orch_err}")
            self._unload_all_pipelines()

            cleanup_result = force_clear_gpu_memory()
            if cleanup_result.get("success"):
                logger.info(f"GPU cleanup freed {cleanup_result.get('freed_gb', 0):.2f} GB")
            else:
                logger.warning(f"GPU cleanup may have failed: {cleanup_result.get('error', 'unknown')}")

            max_frames = model_config["max_frames"]
            actual_num_frames = min(num_frames, max_frames)
            vram_required = model_config.get("vram_required", 16)

            if torch_available and torch.cuda.is_available():
                total_mem = torch.cuda.get_device_properties(0).total_memory
                allocated = torch.cuda.memory_allocated()
                try:
                    reserved = torch.cuda.memory_reserved(0)
                except (AttributeError, TypeError):
                    reserved = allocated
                free_mem = total_mem - reserved

                logger.info(f"GPU memory after aggressive cleanup: {allocated / 1024**3:.2f} GB allocated, {reserved / 1024**3:.2f} GB reserved, {free_mem / 1024**3:.2f} GB free")

                if free_mem / 1024**3 < vram_required * 0.8:
                    logger.warning(f"Low GPU memory after cleanup: {free_mem / 1024**3:.2f} GB free, {vram_required} GB required")
                    logger.warning("Something may be holding GPU memory. Consider restarting the backend.")
                    if actual_num_frames > 24:
                        logger.info(f"Reducing frames from {actual_num_frames} to 24 due to low memory")
                        actual_num_frames = 24

            pipeline = self._load_cogvideox_pipeline(model_key)
            
            if torch_available and torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.synchronize()

            generator = None
            if seed is not None and torch_available:
                generator = torch.Generator(device="cpu").manual_seed(seed)

            if not torch_available or not torch.cuda.is_available():
                max_frames = model_config["max_frames"]
                actual_num_frames = min(num_frames, max_frames)

            target_width, target_height = model_config["resolution"]

            logger.info(f"Generating {actual_num_frames} frames with CogVideoX at {target_width}x{target_height}...")

            if torch_available and torch.cuda.is_available():
                allocated = torch.cuda.memory_allocated()
                try:
                    reserved = torch.cuda.memory_reserved(0)
                except (AttributeError, TypeError):
                    reserved = allocated
                logger.info(f"GPU memory before inference: {allocated / 1024**3:.2f} GB allocated, {reserved / 1024**3:.2f} GB reserved")

            def _run_pipeline(n_frames):
                inference_mode = torch.inference_mode if torch_available else nullcontext
                with inference_mode() if torch_available else nullcontext():
                    with torch.no_grad() if torch_available else nullcontext():
                        if model_config["type"] == "image2video" and image is not None:
                            image_resized = image.resize((target_width, target_height), Image.Resampling.LANCZOS)
                            vf = pipeline(
                                prompt=prompt,
                                image=image_resized,
                                num_frames=n_frames,
                                num_inference_steps=num_inference_steps,
                                guidance_scale=guidance_scale,
                                generator=generator,
                            ).frames[0]
                        else:
                            vf = pipeline(
                                prompt=prompt,
                                num_frames=n_frames,
                                num_inference_steps=num_inference_steps,
                                guidance_scale=guidance_scale,
                                generator=generator,
                            ).frames[0]
                        if torch_available and torch.cuda.is_available():
                            torch.cuda.empty_cache()
                            torch.cuda.synchronize()
                        return vf

            # OOM-adaptive generation: on out-of-memory, halve the frame count and
            # retry (down to a floor of 9) instead of failing. This replaces the old
            # "downgrade to cogvideox-2b" fallback now that 2b is removed.
            video_frames = None
            while True:
                try:
                    video_frames = _run_pipeline(actual_num_frames)
                    break
                except torch.cuda.OutOfMemoryError:
                    if torch_available and torch.cuda.is_available():
                        torch.cuda.empty_cache()
                        torch.cuda.synchronize()
                    if actual_num_frames <= 9:
                        raise
                    reduced = max(9, actual_num_frames // 2)
                    logger.warning(
                        f"CogVideoX OOM at {actual_num_frames} frames — retrying with {reduced} frames"
                    )
                    actual_num_frames = reduced

            for idx, frame in enumerate(video_frames):
                frame_name = f"frame_{idx + 1:04d}.png"
                frame_path = frames_dir / frame_name
                if not isinstance(frame, Image.Image):
                    frame = Image.fromarray(frame)
                frame.save(frame_path)
                frame_paths.append(str(frame_path))
                
                if torch_available and torch.cuda.is_available() and (idx + 1) % 10 == 0:
                    torch.cuda.empty_cache()

            logger.info(f"Generated {len(frame_paths)} frames with CogVideoX successfully")

            del video_frames
            gc.collect()
            
            if torch_available and torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.synchronize()
                gc.collect()
                torch.cuda.empty_cache()

            self._unload_cogvideox_pipeline()

            return frame_paths

        except torch.cuda.OutOfMemoryError as e:
            logger.error(f"GPU out of memory during CogVideoX generation: {e}")
            self._unload_cogvideox_pipeline()
            if torch_available and torch.cuda.is_available():
                torch.cuda.empty_cache()
            raise RuntimeError(f"GPU out of memory - try reducing frames or resolution: {e}")
        except RuntimeError as e:
            error_str = str(e)
            if "expandable_segment" in error_str or "INTERNAL ASSERT FAILED" in error_str:
                logger.error(f"CogVideoX CUDA allocator error (expandable_segment): {e}")
                logger.info("This error is often caused by memory fragmentation. Try:")
                logger.info("1. Restarting the application to clear GPU memory")
                logger.info("2. Reducing the number of frames")
                logger.info("3. Reducing the resolution")
                self._unload_cogvideox_pipeline()
                if torch_available and torch.cuda.is_available():
                    torch.cuda.empty_cache()
                    torch.cuda.synchronize()
                raise RuntimeError(
                    "CUDA memory allocation error. This is often due to memory fragmentation. "
                    "Try restarting the application or using a smaller model/fewer frames."
                ) from e
            else:
                logger.error(f"CogVideoX frame generation failed: {e}")
                self._unload_cogvideox_pipeline()
                raise
        except Exception as e:
            logger.error(f"CogVideoX frame generation failed: {e}")
            self._unload_cogvideox_pipeline()
            if torch_available and torch.cuda.is_available():
                torch.cuda.empty_cache()
            raise

    def _is_cogvideox_model(self, model_key: str) -> bool:
        return model_key in self.COGVIDEOX_MODELS

    def _is_svd_model(self, model_key: str) -> bool:
        return model_key in self.SVD_MODELS

    def _clamp_resolution(self, width: int, height: int) -> Tuple[int, int]:
        try:
            width = int(width)
            height = int(height)
        except Exception:
            return 512, 512

        max_side = 768
        min_side = 128
        width = max(min_side, min(width, max_side))
        height = max(min_side, min(height, max_side))

        scale = min(max_side / width, max_side / height, 1.0)
        width = int(round(width * scale))
        height = int(round(height * scale))

        width = max(min_side, (width // 8) * 8)
        height = max(min_side, (height // 8) * 8)

        return width, height

    def _generate_svd_frames(
        self,
        image: Image.Image,
        frames_dir: Path,
        num_frames: int = 14,
        fps: int = 7,
        target_size: Tuple[int, int] = (512, 512),
        motion_bucket_id: int = 127,
        noise_aug_strength: float = 0.02,
        num_inference_steps: int = 25,
        guidance_scale: float = 7.5,
        seed: Optional[int] = None,
        model_key: str = "svd",
    ) -> List[str]:
        if not svd_available:
            raise RuntimeError("SVD not available")

        frame_paths: List[str] = []

        try:
            pipeline = self._load_svd_pipeline(model_key)

            target_width, target_height = target_size
            image_resized = image.resize((target_width, target_height), Image.Resampling.LANCZOS)

            generator = None
            if seed is not None and torch_available:
                generator = torch.Generator(device="cpu").manual_seed(seed)

            svd_max_frames = 25 if model_key == "svd-xt" else 14
            actual_num_frames = max(1, min(num_frames, svd_max_frames))

            logger.info(f"Generating {actual_num_frames} frames with SVD at {target_width}x{target_height}...")

            if torch_available and torch.cuda.is_available():
                logger.info(f"GPU memory before inference: {torch.cuda.memory_allocated() / 1024**3:.2f} GB")

            frames = pipeline(
                image_resized,
                num_frames=actual_num_frames,
                num_inference_steps=num_inference_steps,
                motion_bucket_id=motion_bucket_id,
                noise_aug_strength=noise_aug_strength,
                generator=generator,
                decode_chunk_size=2,
            ).frames[0]

            for idx, frame in enumerate(frames):
                frame_name = f"frame_{idx + 1:04d}.png"
                frame_path = frames_dir / frame_name
                if not isinstance(frame, Image.Image):
                    frame = Image.fromarray(frame)
                frame.save(frame_path)
                frame_paths.append(str(frame_path))

            logger.info(f"Generated {len(frame_paths)} frames successfully")

            self._unload_svd_pipeline()

            return frame_paths

        except torch.cuda.OutOfMemoryError as e:
            logger.error(f"GPU out of memory during SVD generation: {e}")
            self._unload_svd_pipeline()
            raise RuntimeError(f"GPU out of memory - try reducing resolution or frames: {e}")
        except Exception as e:
            logger.error(f"SVD frame generation failed: {e}")
            self._unload_svd_pipeline()
            raise

    def _combine_frames_to_video(
        self,
        frames_dir: Path,
        output_video_path: Path,
        fps: int,
    ) -> Optional[str]:
        if not imageio_available:
            logger.error("imageio is required to combine frames into video")
            return None

        frame_files = sorted(frames_dir.glob("frame_*.png"))
        if not frame_files:
            logger.error("No frames found to combine")
            return None

        try:
            frames = [imageio.imread(frame) for frame in frame_files]
            imageio.mimwrite(str(output_video_path), frames, fps=fps, macro_block_size=1)
            return str(output_video_path)
        except Exception as e:
            logger.error(f"Failed to combine frames into video: {e}")
            return None

    def generate_video(self, request: VideoGenerationRequest) -> VideoGenerationResult:
        """Generate video using offline diffusers (CogVideoX / SVD).

        Per edge-portability + vram/media team audit: on CPU-only / non-NVIDIA
        hosts the heavy CUDA-only models (CogVideoX 8-16GB+, SVD) are unavailable,
        so return a clear, honest error (graceful degradation) instead of a runtime
        OOM or a silent blank clip. See the module-level gpu_available /
        video_generator_available flags.
        """
        # Edge-graceful guard: no usable CUDA GPU backend on this host.
        if not video_generator_available:
            return VideoGenerationResult(
                success=False,
                prompt_used=request.prompt,
                error=(
                    "Offline video generation requires an accelerator (NVIDIA CUDA or Apple Silicon MPS; typically 8-16GB+). "
                    "CogVideoX-5B or SVD). On CPU-only, ARM, or non-NVIDIA systems this feature is "
                    "unavailable — use the ComfyUI plugin, reduce expectations, or disable. "
                    "Detected: torch_available=%s, gpu_available=%s" % (torch_available, gpu_available)
                ),
            )
        # Dependency guard: muxing / frame libs missing (same honest-failure contract).
        if not self.service_available:
            return VideoGenerationResult(
                success=False,
                prompt_used=request.prompt,
                error="Video generation service not available - missing dependencies",
            )
        # Commercial-safe models: this engine's models are video-registry entries.
        from backend.services import model_license
        from backend.services.video_model_registry import commercial_block_reason
        blocked = commercial_block_reason(request.model or "")
        if blocked:
            return VideoGenerationResult(
                success=False,
                prompt_used=request.prompt,
                error=model_license.render_failure(blocked),
            )

        # Date-stamped names beat raw uuid hex for anything the user might
        # see in DocumentsPage / CodeEditorPage. The Bates path picks a
        # sequence number when called with the right context; this fallback
        # uses HH-MM-SS to disambiguate same-second batches on the cache_dir.
        from datetime import datetime as _dt
        if request.output_dir:
            batch_dir = Path(request.output_dir)
        else:
            batch_dir = self.cache_dir / f"VideoBatch_{_dt.now().strftime('%m-%d-%Y_%H-%M-%S')}"
        item_id = request.metadata.get("item_id") if request.metadata else None
        if not item_id:
            item_id = f"VideoGen_{_dt.now().strftime('%m-%d-%Y_%H-%M-%S')}"
            request.metadata["item_id"] = item_id
        videos_dir, frames_dir, thumbs_dir = self._make_output_dirs(batch_dir, item_id)

        result = VideoGenerationResult(
            success=False,
            prompt_used=request.prompt,
            metadata=request.metadata,
        )

        seed_value = request.seed
        if seed_value not in (None, ""):
            try:
                seed_value = int(seed_value)
            except Exception:
                seed_value = None

        def _rel(path: Path) -> str:
            try:
                return str(path.relative_to(batch_dir))
            except Exception:
                return str(path)

        try:
            frame_paths = []

            is_cogvideox = self._is_cogvideox_model(request.model)
            is_svd = self._is_svd_model(request.model)

            logger.info(f"Video generation request - model: {request.model}, is_cogvideox: {is_cogvideox}, is_svd: {is_svd}")
            logger.info(f"AI availability - ai_available: {self.ai_available}, cogvideox_available: {self.cogvideox_available}, svd_available: {self.svd_available}")

            image_path = request.metadata.get("image_path") if request.metadata else None
            has_input_image = image_path and Path(image_path).exists()

            if self.ai_available:
                logger.info(f"Generating video with {'CogVideoX' if is_cogvideox else 'SVD'} for prompt: {request.prompt[:100]}...")

                if is_cogvideox and self.cogvideox_available:
                    try:
                        # Prompt enhancement parity with the ComfyUI path: enrich the
                        # prompt with the chosen style. has_text_intent inside
                        # enhance_video_prompt auto-skips it for on-screen-text prompts
                        # so rendered letters aren't garbled.
                        if getattr(request, "enhance_prompt", True):
                            from backend.utils.prompt_enhancer import enhance_video_prompt
                            style = getattr(request, "prompt_style", "cinematic")
                            # model_family for better motion hints (reuse same helper as comfy path)
                            mf = self._model_family(request.model) if hasattr(self, "_model_family") else "default"
                            request.prompt = enhance_video_prompt(
                                request.prompt, style=style,
                                width=request.width, height=request.height,
                                model_family=mf,
                                fidelity_mode=getattr(request, "fidelity_mode", False),
                                motion_strength=getattr(request, "motion_strength", None),
                                level=getattr(request, "enhance_level", "picks"),
                            )

                        initial_image = None
                        model_config = self.COGVIDEOX_MODELS.get(request.model, {})

                        if model_config.get("type") == "image2video":
                            if has_input_image:
                                logger.info(f"Using provided image: {image_path}")
                                initial_image = Image.open(image_path).convert("RGB")
                            else:
                                logger.warning("CogVideoX I2V model requires an input image; using cogvideox-5b for text-to-video")
                                request.model = "cogvideox-5b"
                                model_config = self.COGVIDEOX_MODELS.get(request.model, {})

                        frame_paths = self._generate_cogvideox_frames(
                            prompt=request.prompt,
                            frames_dir=frames_dir,
                            num_frames=request.duration_frames,
                            num_inference_steps=request.num_inference_steps,
                            guidance_scale=request.guidance_scale,
                            seed=seed_value,
                            model_key=request.model,
                            image=initial_image,
                        )
                        logger.info(f"CogVideoX generation successful: {len(frame_paths)} frames")
                    except Exception as e:
                        import traceback
                        logger.error(f"CogVideoX generation failed: {e}")
                        logger.error(f"Full traceback: {traceback.format_exc()}")
                        result.error = f"CogVideoX generation failed: {e}"
                        frame_paths = []

                elif is_svd and self.svd_available:
                    initial_image = None

                    if has_input_image:
                        logger.info(f"Using provided image: {image_path}")
                        initial_image = Image.open(image_path).convert("RGB")
                    else:
                        logger.info("Generating initial image from prompt...")
                        initial_image = self._generate_initial_image(
                            prompt=request.prompt,
                            width=request.width,
                            height=request.height,
                            seed=seed_value,
                            num_inference_steps=request.num_inference_steps,
                            guidance_scale=request.guidance_scale,
                        )

                    if initial_image is not None:
                        try:
                            motion_bucket_id = int(request.motion_strength * 127)
                            motion_bucket_id = max(1, min(255, motion_bucket_id))

                            target_width, target_height = self._clamp_resolution(request.width, request.height)

                            frame_paths = self._generate_svd_frames(
                                image=initial_image,
                                frames_dir=frames_dir,
                                num_frames=request.duration_frames,
                                fps=request.fps,
                                target_size=(target_width, target_height),
                                motion_bucket_id=motion_bucket_id,
                                num_inference_steps=request.num_inference_steps,
                                guidance_scale=request.guidance_scale,
                                seed=seed_value,
                                model_key=request.model,
                            )
                            logger.info(f"SVD generation successful: {len(frame_paths)} frames")
                        except Exception as e:
                            logger.warning(f"SVD generation failed: {e}")
                            frame_paths = []
                    else:
                        logger.warning("Failed to get initial image for SVD")
                else:
                    logger.warning(f"Model {request.model} not available")

            if not frame_paths:
                # Zero-placebo guard (NO-MOCKS charter): never emit a solid-color or
                # text-stamped stand-in clip and then report success. When no real AI
                # backend produced frames (model missing, diffusers absent, ComfyUI
                # down), fail loudly with an actionable message — we do not ship a fake
                # video, not even behind an opt-in flag.
                result.success = False
                if not result.error:
                    result.error = (
                        "No video model produced any frames. The offline AI video "
                        "backend is unavailable (diffusers/CogVideoX not installed) "
                        "and ComfyUI is not running. Install a video model via "
                        "Video Generator → Manage Models and make sure ComfyUI is "
                        "set up. Refusing to emit a blank placeholder clip."
                    )
                logger.error(f"Video generation produced no frames: {result.error}")
                return result

            result.frame_paths = [_rel(Path(p)) for p in frame_paths]

            if frame_paths and pillow_available:
                try:
                    thumb_img = Image.open(frame_paths[0])
                    thumb_path = thumbs_dir / "thumb.jpg"
                    thumb_img.save(thumb_path, format="JPEG")
                    result.thumbnail_path = _rel(thumb_path)
                except Exception as e:
                    logger.warning(f"Failed to create thumbnail: {e}")

            if request.generate_frames_only and not request.combine_frames:
                result.success = True
                return result

            # Same readable-name convention as the batch dir above. The
            # parent item_dir is already date+time stamped so a plain
            # "video.mp4" inside it is unambiguous; resolver suffixes if
            # something rendered into the same item_dir twice.
            video_path = videos_dir / "video.mp4"
            if video_path.exists():
                from backend.utils.filename_resolver import _split_existing_suffix
                stem, n = _split_existing_suffix("video")
                while video_path.exists():
                    n += 1
                    video_path = videos_dir / f"{stem} ({n}).mp4"
            video_name = video_path.name
            combined = self._combine_frames_to_video(
                frames_dir=frames_dir,
                output_video_path=video_path,
                fps=max(1, request.fps),
            )
            if combined:
                result.video_path = _rel(Path(combined))
                result.success = True
            else:
                result.success = bool(frame_paths)
                if not result.success:
                    result.error = "Failed to combine frames into video"
                else:
                    result.error = "Frames generated but video muxing is unavailable"
        except Exception as e:
            logger.error(f"Error during video generation: {e}")
            result.error = str(e)
            result.success = False

        return result


_video_generator_instance: Optional[OfflineVideoGenerator] = None


def get_video_generator() -> OfflineVideoGenerator:
    global _video_generator_instance
    if _video_generator_instance is None:
        _video_generator_instance = OfflineVideoGenerator()
    return _video_generator_instance

