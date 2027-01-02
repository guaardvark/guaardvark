
import contextlib
import logging
import os
import warnings
import re
import uuid
import time
from typing import Optional, Dict, Any, List, Tuple, Callable
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime
import tempfile
import threading

from backend.services import model_license
from backend.utils import network_access as na

# Prevent PyTorch VRAM heap fragmentation; off on ROCm, where it corrupts results
# (backend/utils/alloc_conf.py).
from backend.utils.alloc_conf import apply as _apply_alloc_conf  # noqa: E402

_apply_alloc_conf("expandable_segments:True")

logger = logging.getLogger(__name__)


def _detach_exception(exc: BaseException) -> None:
    """Drop an exception's traceback/context so it stops pinning dead frames.

    2026-08-04 client box 2048² incident: `except ... as e` keeps e.__traceback__,
    whose frames hold the failed diffusers forward's locals — the pipeline,
    latents, and decode activations. With that alive, _unload_pipeline() frees
    ~nothing, and the OOM ladder stacked 2-3 host-resident pipelines (50-100GB)
    until the desktop died. Call this BEFORE any unload/reload in an OOM handler.
    On CPython, sys.exc_info() derives the traceback from the value, so nulling
    it inside the live except block genuinely releases the frames.
    """
    try:
        exc.__traceback__ = None
        exc.__context__ = None
        exc.__cause__ = None
    except Exception:
        pass


class RamWatchdogAbort(RuntimeError):
    """Raised mid-denoise when system RAM falls below the survival floor.

    Deliberately handled BEFORE the CUDA-OOM ladder: reloading pipelines while
    the box is out of RAM deepens the exact hole we're escaping (2026-08-04).
    """


try:
    import torch
    from diffusers import (
        StableDiffusionPipeline,
        StableDiffusionXLPipeline,
        StableDiffusionImg2ImgPipeline,
        StableDiffusionXLImg2ImgPipeline,
        DPMSolverMultistepScheduler
    )
    from PIL import Image
    import safetensors
    diffusion_available = True
    logger.info("Diffusion dependencies loaded successfully")
except ImportError as e:
    diffusion_available = False
    logger.warning(f"Diffusion dependencies not available: {e}")


# CUDA errors after which the driver has torn the context down. Every later CUDA
# call in this process fails with the same text; torch cannot rebuild the context,
# only a process restart can. Out-of-memory is deliberately absent: it is
# recoverable and belongs to the OOM ladder in generate_image().
# Observed 2026-09-03 on a 16 GB Blackwell box: one Xid 8 (channel watchdog,
# "the launch timed out and was terminated") and the backend then failed every
# image request for nine hours, each reported as a model download problem.
_FATAL_CUDA_MARKERS = (
    "launch timed out",            # cudaErrorLaunchTimeout — watchdog / Xid 8
    "unspecified launch failure",  # cudaErrorLaunchFailure
    "illegal memory access",       # cudaErrorIllegalAddress
    "illegal instruction",         # cudaErrorIllegalInstruction
    "misaligned address",          # cudaErrorMisalignedAddress
    "invalid program counter",     # cudaErrorInvalidPc
    "hardware stack error",        # cudaErrorHardwareStackError
    "device-side assert",          # cudaErrorAssert
    "uncorrectable ecc error",     # cudaErrorECCUncorrectable
)


def _note_unload_during_batch(model_id) -> None:
    """Log who unloads the image model while a batch is running. Between two of
    its images the pipeline is idle and can be taken; this names the caller so a
    mid-batch reload is traceable. Never blocks: the batch registry is read only
    when its lock is free."""
    import sys
    import traceback

    mod = sys.modules.get("backend.services.batch_image_generator")
    batches = getattr(mod, "_batch_generator_instance", None) if mod else None
    lock = getattr(batches, "batch_lock", None)
    if lock is None or not lock.acquire(blocking=False):
        return
    try:
        running = [bid for bid, st in batches.active_batches.items() if st.status == "running"]
    finally:
        lock.release()
    if not running:
        return
    callers = " <- ".join(
        f"{frame.name} ({os.path.basename(frame.filename)}:{frame.lineno})"
        for frame in reversed(traceback.extract_stack()[-8:-2])
    )
    logger.warning("Unloading %s while batch %s is running; called from %s",
                   model_id, ", ".join(running), callers)


def forget_pipeline_slot() -> None:
    """Drop the orchestrator's ``sd:pipeline`` slot once the pipeline is unloaded.

    ``release_model`` would only restart the slot's idle timer, and the GPU card
    would keep listing the pipeline as loaded at its booked size until a sync.
    """
    try:
        from backend.services.gpu_memory_orchestrator import get_orchestrator_if_created
        orch = get_orchestrator_if_created()
        if orch is not None:
            orch.drop_booking("sd:pipeline")
    except Exception:  # noqa: BLE001 — bookkeeping must not fail an unload
        pass


def record_pipeline_vram(peak_mb: int) -> None:
    """Show the pipeline's measured VRAM on its slot instead of the admission estimate."""
    try:
        from backend.services.gpu_memory_orchestrator import get_orchestrator_if_created
        orch = get_orchestrator_if_created()
        if orch is not None:
            orch.set_measured_vram("sd:pipeline", peak_mb)
    except Exception:  # noqa: BLE001
        pass


def unload_after_stills() -> None:
    """Unload this process's image pipeline after a run of stills that kept it
    loaded from one picture to the next (``keep_pipeline``). With offload it holds
    the whole model in main memory, which ``release_kept_pipeline`` leaves alone:
    that is for a pipeline an image batch parked with ``keep_pipeline_for``."""
    # The generator this process already made, if any; never make one to unload it.
    generator = _generator_instance
    try:
        if generator is not None and getattr(generator, "_pipeline", None) is not None:
            generator._unload_pipeline(forget_slot=True)
    except Exception as e:  # noqa: BLE001 - freeing memory must not fail the job
        logger.warning("image pipeline not unloaded after the stills: %s", e)


def is_fatal_cuda_error(exc: BaseException) -> bool:
    """True when ``exc`` is a CUDA error that leaves the process's context dead."""
    msg = (str(exc) or "").lower()
    if "out of memory" in msg:
        return False
    return any(marker in msg for marker in _FATAL_CUDA_MARKERS)

try:
    from diffusers import FlowMatchEulerDiscreteScheduler
except Exception:
    FlowMatchEulerDiscreteScheduler = None

# Z-Image (Tongyi-MAI) ships in diffusers >= 0.38. Import separately so an older
# diffusers that lacks ZImagePipeline doesn't disable the whole diffusion stack.
try:
    from diffusers import ZImagePipeline, ZImageImg2ImgPipeline
    zimage_available = True
except Exception:  # ImportError on older diffusers
    ZImagePipeline = None
    ZImageImg2ImgPipeline = None
    zimage_available = False

# Krea 2 Turbo (krea.ai): 12B DiT, CFG-distilled 8-step inference. Ships in
# diffusers >= 0.39. Import separately so missing support doesn't break SD/SDXL.
try:
    from diffusers import Krea2Pipeline
    krea2_available = True
except Exception:
    Krea2Pipeline = None
    krea2_available = False

# Sana Sprint (NVIDIA): 0.6B/1.6B DiT with a Gemma-2 encoder, 1-4 step sampling.
# Ships in diffusers >= 0.33.
try:
    from diffusers import SanaSprintPipeline
except Exception:
    SanaSprintPipeline = None

try:
    from backend.config import CACHE_DIR
    config_available = True
except ImportError:
    config_available = False
    CACHE_DIR = "/tmp/guaardvark_cache"

try:
    from backend.services.face_restoration_service import get_face_restoration_service
    face_restoration_available = True
except ImportError as e:
    face_restoration_available = False
    logger.warning(f"Face restoration service not available: {e}")

class PostProcessFailed(RuntimeError):
    """Face restoration or background removal was asked for and did not run."""


def post_process_refusal(restore_faces: bool, remove_background: bool) -> Optional[str]:
    """Why the post-processing an image request asks for cannot run on this
    machine, with what to install, or None. Asked before a request is accepted
    and again before the render."""
    if restore_faces:
        if not face_restoration_available:
            from backend.services.face_restoration_service import PACKAGES_MISSING_MESSAGE
            return PACKAGES_MISSING_MESSAGE
        problem = get_face_restoration_service().problem()
        if problem:
            return problem
    if remove_background:
        from backend.services import background_removal
        if background_removal.installed_model() is None:
            return background_removal._missing_message()
    return None


def apply_post_process(image, *, restore_faces: bool = False, face_restoration_weight: float = 0.5,
                       remove_background: bool = False):
    """``(image, face_restoration_metadata)`` after the post-processing asked
    for. Raises PostProcessFailed when a step that was asked for does not run."""
    face_meta = None
    if restore_faces:
        try:
            ok, restored, face_meta = get_face_restoration_service().restore_face_from_pil(
                image=image, weight=face_restoration_weight)
        except Exception as e:  # noqa: BLE001 - reported as the reason
            raise PostProcessFailed(f"Face restoration failed: {e}") from e
        if not ok or restored is None:
            raise PostProcessFailed(
                f"Face restoration failed: {(face_meta or {}).get('error') or 'no restored image came back'}")
        image = restored
        logger.info("Face restoration applied: %s faces enhanced", face_meta.get("faces_detected", 0))
    if remove_background:
        try:
            from backend.services.background_removal import remove_background as cut_out
            image = cut_out(image)
        except Exception as e:  # noqa: BLE001 - reported as the reason
            raise PostProcessFailed(f"Background removal failed: {e}") from e
        logger.info("Transparent background applied")
    return image, face_meta


def post_process_file(image_path: str, **wanted) -> Optional[dict]:
    """apply_post_process on a saved picture, written back in place (PNG keeps
    the alpha channel). Returns the face restoration metadata."""
    if not (wanted.get("restore_faces") or wanted.get("remove_background")):
        return None
    with Image.open(image_path) as opened:
        image = opened.convert("RGB")
    image, face_meta = apply_post_process(image, **wanted)
    image.save(image_path, "PNG")
    return face_meta


@dataclass
class ImageGenerationRequest:
    prompt: str
    negative_prompt: str = ""
    # Canvas / sampling: prefer resolve_stills_defaults() at call sites. Defaults
    # here are modern (1024 + Z-Image HF recipe 9/0) so chat/agent paths that
    # omit knobs do not inherit SD-era 512/20/7.5.
    width: int = 1024
    height: int = 1024
    steps_explicit: bool = False
    num_inference_steps: int = 9
    guidance_scale: float = 0.0
    style: str = "realistic"
    seed: Optional[int] = None
    model: str = "auto"
    content_preset: Optional[str] = None
    auto_enhance: bool = True
    # With auto_enhance on: "picks" adds only the chosen Style's words (the
    # default); "offline" also adds the content type's quality words, anatomy
    # phrasing and coherence guards (stills_policy.resolve_enhance_mode).
    # Both build the same negative prompt.
    enhance_mode: str = "picks"
    enhance_anatomy: bool = True
    enhance_faces: bool = True
    enhance_hands: bool = True
    # Opt-in only — face restore is slow and was defaulting True for chat.
    restore_faces: bool = False
    face_restoration_weight: float = 0.5
    remove_background: bool = False  # post-process with rembg -> transparent RGBA PNG
    # Batch runs set this so we don't reload/unload a 6B pipeline every image —
    # that peak (especially Z-Image CPU offload) was OOM-killing the Flask process.
    keep_pipeline_loaded: bool = False
    # LoRAs for the offline engine (Z-Image, Krea 2). Paths to .safetensors + strength.
    loras: Optional[List[str]] = None
    lora_scale: float = 1.0
    # A strength of its own for some of ``loras``, by path; the rest load at lora_scale.
    lora_scales: Optional[Dict[str, float]] = None
    # Lets generation download a model that is not installed. No caller in the
    # product sets it: the Studio, chat, agents, MCP and edits all refuse a
    # missing model with where to install it, and Install fetches it.
    allow_model_download: bool = False
    # Asked before the model loads, after it loads and on every denoise step;
    # True ends the render without decoding or saving, and the result carries
    # metadata {"stopped": True}. Chat passes its turn's Stop check here.
    should_stop: Optional[Callable[[], bool]] = None
    # A guide the picture follows (picture_guide): {"guide": path, "kind", "strength"}.
    # Z-Image only.
    control: Optional[Dict[str, Any]] = None

@dataclass
class ImageGenerationResult:
    success: bool
    image_path: Optional[str] = None
    image_data: Optional[bytes] = None
    prompt_used: str = ""
    negative_prompt_used: str = ""
    model_used: str = ""
    generation_time: float = 0.0
    image_size: Tuple[int, int] = (512, 512)
    seed_used: Optional[int] = None
    error: Optional[str] = None
    metadata: Dict[str, Any] = None


def normalize_zimage_lora_state_dict(state_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Rewrite Z-Image LoRA keys to the form Diffusers ``load_lora_weights`` accepts.

    Two layouts need help:

    - Our early peft_zimage trainer saved keys like
      ``transformer.base_model.model.layers.*.attention.to_q.lora_A.weight``.
      ZImagePipeline expects ``transformer.layers.*.attention.to_q.lora_A.weight``
      (no PEFT ``base_model.model`` wrapper). Without this remap, PEFT raises
      "Target modules {...} not found in the base model".
    - Bare Diffusers names (``layers.0.attention.to_q.lora_A.weight``) get the
      ``transformer.`` prefix the loader filters on.
    - LoRAs trained against ComfyUI's Z-Image module tree name the attention
      projections ``attention.qkv`` (fused) and ``attention.out``. See
      ``_split_fused_zimage_attention``.
    """
    out: Dict[str, Any] = {}
    for key, value in state_dict.items():
        nk = key
        if nk.startswith("transformer.base_model.model."):
            nk = "transformer." + nk[len("transformer.base_model.model.") :]
        elif nk.startswith("base_model.model."):
            nk = "transformer." + nk[len("base_model.model.") :]
        elif ".base_model.model." in nk:
            nk = nk.replace(".base_model.model.", ".", 1)
        elif nk.split(".", 1)[0] in _ZIMAGE_TRANSFORMER_ROOTS:
            # Bare Diffusers names (some PEFT and ai-toolkit saves): Diffusers keeps
            # only "transformer."-prefixed keys and would place none of these.
            nk = "transformer." + nk
        out[nk] = value
    return _split_fused_zimage_attention(out)


# Top-level modules of ZImageTransformer2DModel.
_ZIMAGE_TRANSFORMER_ROOTS = frozenset({
    "layers", "context_refiner", "noise_refiner", "t_embedder", "cap_embedder",
    "all_x_embedder", "all_final_layer",
})


# ComfyUI's Z-Image attention block ("<block>.attention.qkv" / ".out", or the kohya
# spelling "<block>_attention_qkv"). Diffusers 0.40 drops the qkv delta and then fails
# on the orphaned out alpha ("`state_dict` should be empty at this point").
_ZIMAGE_FUSED_ATTN_KEY = re.compile(
    r"^(?P<block>.*?(?:layers|context_refiner|noise_refiner)[._]\d+[._]attention)"
    r"(?P<sep>[._])(?P<proj>qkv|out)"
    r"\.(?P<suffix>lora_A\.weight|lora_B\.weight|lora_down\.weight|lora_up\.weight|alpha)$"
)
_ZIMAGE_SPLIT_ATTN_KEY = re.compile(
    r"^(?P<block>.*?(?:layers|context_refiner|noise_refiner)[._]\d+[._]attention)[._]to[._]"
)


def _split_fused_zimage_attention(state_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Rename ComfyUI-layout Z-Image attention LoRA keys to the Diffusers module names.

    ``out`` becomes ``to_out.0``. The fused ``qkv`` projection stacks q, k and v
    rows (``dim`` each, Z-Image has as many kv heads as heads), so its update
    ``B @ A`` splits exactly into ``B_q @ A``, ``B_k @ A`` and ``B_v @ A``: the down
    matrix and alpha are shared, the up matrix is cut into thirds. Blocks that also
    carry split ``to_*`` keys are left alone; Diffusers treats the fused copy there
    as redundant.
    """
    split_blocks = {
        m.group("block") for m in map(_ZIMAGE_SPLIT_ATTN_KEY.match, state_dict) if m
    }
    out: Dict[str, Any] = {}
    for key, value in state_dict.items():
        m = _ZIMAGE_FUSED_ATTN_KEY.match(key)
        if not m or m.group("block") in split_blocks:
            out[key] = value
            continue
        block, sep, proj, suffix = m.group("block", "sep", "proj", "suffix")
        if proj == "out":
            out[f"{block}{sep}to_out{sep}0.{suffix}"] = value
            continue
        if suffix in ("lora_B.weight", "lora_up.weight"):
            if value.shape[0] % 3:
                out[key] = value
                continue
            parts = [chunk.contiguous() for chunk in value.chunk(3, dim=0)]
        else:
            parts = [value, value, value]
        for name, part in zip("qkv", parts):
            out[f"{block}{sep}to_{name}.{suffix}"] = part
    return out


def _image_limits_for(model: str) -> dict:
    from backend.services.image_render_limits import limits_for
    return limits_for(model)


def _offline_family_values(field: str) -> dict:
    """``{family: value}`` for the Diffusers families that declare ``field``."""
    from backend.services.image_render_limits import family_values
    return {fam: value for fam, value in family_values(field).items()
            if _image_limits_for(fam).get("engine") == "offline"}


def _has_word(text: str, terms) -> bool:
    """True when any term appears in ``text`` as a whole word or phrase.

    Prompt keyword checks use this instead of substring tests, which matched
    "man" in manga/manager/germany, "face" in surface and "painter" in painterly.
    Plural forms are not implied: list each one a check should accept.
    """
    return any(re.search(r"\b" + re.escape(t) + r"\b", text) for t in terms)


@contextlib.contextmanager
def _cudnn_benchmark_off():
    """Run a pipeline call with cuDNN benchmark mode off.

    cuDNN's autotune cache is per thread and every image batch runs on a new
    one, so benchmark mode re-tuned the convolutions on every render instead of
    once. Measured 2026-10-08 on an 8 GB GTX 1080 through the batch path:
    Sana Sprint 0.6B 37 s -> 9 s with 1.9 GB less peak memory.
    """
    prev = torch.backends.cudnn.benchmark
    torch.backends.cudnn.benchmark = False
    try:
        yield
    finally:
        torch.backends.cudnn.benchmark = prev


# Models of several billion parameters: on the processor they take tens of GB of
# RAM and lock the desktop, so generate_image refuses them without CUDA or MPS.
_CARD_ONLY_FAMILIES = ("zimage", "krea2")


class OfflineImageGenerator:

    def __init__(self):
        project_root = Path(__file__).parent.parent.parent
        self.models_dir = project_root / "data" / "models" / "stable_diffusion"
        self.cache_dir = Path(CACHE_DIR) / "generated_images"

        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        # No default/fallback model, by design (2026-08-07). SD 1.5 used to sit here
        # as a hidden fallback: when a requested model failed to load — gated repo,
        # missing download, OOM — generation silently continued on SD 1.5 and returned
        # an image. Because the canvas was never re-clamped, a 2021-era 512px model was
        # asked for 1024²/2048² and produced garbage that looked like the requested
        # model misbehaving (observed with Krea 2). A model that cannot be loaded is now
        # an error, and unusable models are filtered out of the menu before the user can
        # pick one — see get_available_models().
        # Curated quality lineup (2026-05-29 cull). Outdated SD1.5/2.1-era models
        # (sd-2.1, sd-turbo, dreamlike, deliberate, openjourney, analog) were removed.
        self.available_models = {
            # Z-Image-Turbo (Tongyi-MAI): 6B, Apache-2.0, ungated. Best prompt
            # adherence per VRAM on a 16 GB card — the preferred all-rounder.
            "zimage-turbo": "Tongyi-MAI/Z-Image-Turbo",
            # FLUX.1-dev — max-quality stills via ComfyUI (not offline Diffusers).
            # Value is a sentinel; batch routes to Comfy when model=flux-dev.
            "flux-dev": "comfy:flux-dev",
            # Qwen-Image 2.1 — text-to-image via ComfyUI 0.37+; same sentinel shape.
            "qwen-image-21": "comfy:qwen-image-21",
            # MOSS-Image — text-to-image via ComfyUI 0.42+; same sentinel shape.
            "moss-image": "comfy:moss-image",
            # FLUX 3 Image Klein — text-to-image via ComfyUI 0.41+; gated download.
            "flux3-klein": "comfy:flux3-klein",
            # Ideogram 4 — text-to-image via ComfyUI 0.46+; Comfy-Org's ungated split files.
            "ideogram4": "comfy:ideogram4",
            # MiniMax H3 stills — one frame from the H3 video model via ComfyUI 0.46+.
            "minimax-h3-t2i": "comfy:minimax-h3-t2i",
            # ComfyUI generic backend — chat/batch route to the reachable ComfyUI
            # and pick whichever image engine is installed (Z-Image / FLUX).
            "comfyui": "comfy:comfyui",
            "krea2-turbo": "krea/Krea-2-Turbo",
            "krea2-raw": "krea/Krea-2-Raw",
            "sd-xl": "stabilityai/stable-diffusion-xl-base-1.0",
            "sdxl-turbo": "stabilityai/sdxl-turbo",
            "realistic-vision": "SG161222/Realistic_Vision_V5.1_noVAE",
            "epic-realism": "emilianJR/epiCRealism",
            "sana-sprint": "Efficient-Large-Model/Sana_Sprint_1.6B_1024px_diffusers",
            "sana-sprint-0.6b": "Efficient-Large-Model/Sana_Sprint_0.6B_1024px_diffusers",
        }
        # Models resolvable internally but NOT shown in menus / list_available_models.
        # Empty since the sd-1.5 hidden fallback was removed; the mechanism stays because
        # get_available_models() and model_recommender still honour it.
        self.hidden_models: set[str] = set()
        # Offline Diffusers cannot load these — batch/API must route to ComfyUI.
        self.comfy_only_models = {"flux-dev", "qwen-image-21", "moss-image", "flux3-klein",
                                  "ideogram4", "minimax-h3-t2i", "comfyui"}
        # User-added entries (backend/services/user_image_models.py): family by id
        # or repo, file-kind entries keyed by their "user:<id>" sentinel, and the
        # catalog rows themselves. Filled by load_user_catalog() below.
        self.family_overrides: Dict[str, str] = {}
        self.user_files: Dict[str, Dict[str, Any]] = {}
        self.user_entries: Dict[str, Dict[str, Any]] = {}
        # UI metadata for the visible models (label/description/recommended/order).
        # Drives the centralized dropdown via get_available_models().
        # ``license`` is the model's license record (backend/services/model_license.py),
        # read from its repo 2026-12-02; Commercial-safe models offers only the "yes"
        # ones. The ComfyUI rows carry none here: their weights are video-registry
        # entries of the same id and that record decides. Realistic Vision and Epic
        # Realism declare theirs in card metadata only, with no license file.
        self.model_meta = {
            "zimage-turbo": {"license": model_license.APACHE_2, "label": "Z-Image Turbo (Best daily)", "description": "Strong prompt adherence + text, fast (~9 steps / CFG 0). Default daily driver.", "recommended": True, "order": 0,
                             # Largest size rendered cleanly on a card this size; Image Gen warns about memory only above it.
                             "high_res": {"max_pixels": 2688 * 1472, "min_vram_gb": 16,
                                          "measured": "2688x1472, four pictures per batch, 16 GB NVIDIA card, 2026-11-03"}},
            "flux-dev": {"label": "FLUX.1 Dev (Max quality)", "description": "Highest ceiling stills via ComfyUI (~28 steps, FluxGuidance). Slower; needs Comfy + flux1-dev weights.", "recommended": False, "order": 1, "engine": "comfy"},
            "qwen-image-21": {"label": "Qwen-Image 2.1 (ComfyUI)", "description": "Prose prompts, native 2K, transparent renders; 25 steps, cfg 1 (official template). Needs ComfyUI 0.37+. Qwen Research License: non-commercial research and evaluation only.", "recommended": False, "order": 1, "engine": "comfy"},
            "moss-image": {"label": "MOSS-Image (ComfyUI)", "description": "Exact lettering in English and Chinese, posters and layouts from long prose prompts; 25 steps, cfg 2.5 (official template). Needs ComfyUI 0.42+. Apache 2.0.", "recommended": False, "order": 1, "engine": "comfy"},
            "flux3-klein": {"label": "FLUX 3 Image Klein (ComfyUI)", "description": "BFL's FLUX 3 open-weights model with its prompt upsampler; 15 steps, cfg 1 (official template). Needs ComfyUI 0.41+ and a Hugging Face login. FLUX Kommunity License: commercial use only under US$5M annual revenue.", "recommended": False, "order": 1, "engine": "comfy"},
            "ideogram4": {"label": "Ideogram 4 (ComfyUI)", "description": "Ideogram's open-weights 9.3B model: lettering, layouts and likeness, and it takes LoRAs; 20 steps, cfg 7 with its unconditional model (official template). Needs ComfyUI 0.46+. Ideogram Non-Commercial Model Agreement.", "recommended": False, "order": 1, "engine": "comfy"},
            "minimax-h3-t2i": {"label": "MiniMax H3 Stills (ComfyUI)", "description": "Still pictures from the MiniMax H3 video model, with the files the H3 video model installs; 30 steps, no CFG (official template). Needs ComfyUI 0.46+. MiniMax H3 Community License: the USA, EU, UK and South Korea are Excluded Territories; commercial products must display 'MiniMax H3'.", "recommended": False, "order": 1, "engine": "comfy"},
            "comfyui": {"label": "ComfyUI (auto backend)", "description": "Routes image generation to the running ComfyUI plugin and picks the installed engine (Z-Image or FLUX).", "recommended": False, "order": 1, "engine": "comfy"},
            "krea2-turbo": {"license": model_license.KREA2_COMMUNITY, "label": "Krea 2 Turbo", "description": "12B aesthetic-first model, native 2K, 8 steps CFG-free. Fast inference.", "recommended": False, "order": 2},
            "krea2-raw": {"license": model_license.KREA2_COMMUNITY, "label": "Krea 2 Raw", "description": "Base 12B checkpoint — less post-trained than Turbo (~52 steps, CFG 3.5). Use for mature/creative prompts or LoRA base.", "recommended": False, "order": 3},
            "sd-xl": {"license": model_license.OPENRAIL_PP_M, "label": "SDXL Base", "description": "High-res 1024, reliable, huge LoRA ecosystem.", "recommended": False, "order": 4},
            "sdxl-turbo": {"license": model_license.STABILITY_COMMUNITY, "label": "SDXL Turbo (Fast)", "description": "Fast 1024 previews, few steps.", "recommended": False, "order": 5},
            "realistic-vision": {"license": model_license.CREATIVEML_OPENRAIL_M, "label": "Realistic Vision", "description": "Top photoreal faces & portraits.", "recommended": False, "order": 6},
            "epic-realism": {"license": model_license.CREATIVEML_OPENRAIL_M, "label": "Epic Realism", "description": "Cinematic photorealism.", "recommended": False, "order": 7},
            "sana-sprint": {"license": model_license.APACHE_2, "label": "Sana Sprint 1.6B (Fast)", "description": "1024 stills in 2 steps; sharper than the 0.6B.", "recommended": False, "order": 8},
            "sana-sprint-0.6b": {"license": model_license.APACHE_2, "label": "Sana Sprint 0.6B (Fastest)", "description": "The quickest 1024 stills; runs on 8 GB cards.", "recommended": False, "order": 9},
        }

        self.anatomy_negative = "deformed body, distorted anatomy, extra limbs, missing limbs, extra arms, missing arms, extra legs, missing legs, fused limbs, disconnected limbs, floating limbs, asymmetrical body, disproportionate limbs, twisted torso, broken spine, impossible pose, malformed body, mutated anatomy, gross proportions, extra heads, conjoined, siamese, bad anatomy, cropped body, out of frame body, duplicate person, clone"

        self.face_negative = "asymmetrical face, lopsided face, distorted facial features, bad teeth, cross-eyed, lazy eye, eyes looking different directions, uneven eyes, floating eyes, deformed face, malformed face, poorly drawn eyes, poorly drawn nose, poorly drawn mouth, missing eyes, extra eyes, blurry face, low quality face, ugly face"

        self.hands_negative = "bad hands, deformed hands, malformed hands, extra fingers, missing fingers, fused fingers, webbed fingers, too many fingers, wrong number of fingers, six fingers, four fingers, three fingers, mutant hands, claw hands, backwards hands, wrong hand orientation, floating hands, disconnected hands, hands with no wrist, poorly drawn hands"

        self.body_negative = "wrong proportions, head too big, head too small, torso too long, arms too long, arms too short, legs too long, legs too short, unnatural stance, impossible posture, broken joints, dislocated joints, reverse joints"

        self.logic_negative = "floating objects, disconnected elements, impossible physics, wrong perspective, incorrect scale, illogical scene, inconsistent lighting, impossible poses, wrong object placement"

        self.base_negative = "low quality, blurry, distorted, watermark, signature, text, low resolution, pixelated, artifacts, noise, oversaturated, jpeg artifacts"

        self.style_configs = {
            "realistic": {
                "positive_suffix": "photorealistic, high quality, detailed, sharp focus, professional photography, natural lighting, realistic textures, correct proportions",
                "negative_prompt": f"cartoon, anime, illustration, painting, drawing, art, sketch, 3d render, cgi, {self.anatomy_negative}, {self.base_negative}"
            },
            "artistic": {
                "positive_suffix": "artistic, beautiful, creative, masterpiece, fine art, professional artwork, balanced composition, artistic lighting",
                "negative_prompt": f"amateur, {self.anatomy_negative}, {self.base_negative}"
            },
            "cartoon": {
                "positive_suffix": "cartoon style, animated, colorful, clean lines, cel shading, vector illustration, flat design, geometric forms",
                "negative_prompt": f"realistic, photographic, {self.base_negative}"
            },
            "sketch": {
                "positive_suffix": "pencil sketch, hand-drawn, artistic lines, monochrome, detailed linework, professional illustration",
                "negative_prompt": f"colored, photographic, {self.base_negative}"
            },
            "infographic": {
                "positive_suffix": "flat vector illustration, infographic style, clean geometric forms, minimal shadows, professional design, clear composition, no people",
                "negative_prompt": f"photorealism, realistic faces, realistic people, {self.base_negative}"
            },
            "technical": {
                "positive_suffix": "technical illustration, clean lines, precise details, professional diagram, clear composition, minimal style",
                "negative_prompt": f"artistic, {self.base_negative}"
            }
        }

        # Prompt shaping only — deliberately NO steps/guidance/dimensions (2026-08-07).
        # These presets used to carry recommended_steps / recommended_guidance /
        # recommended_dimensions tuned for SD 1.5 (35 steps, CFG 8.0, 512x768). They are
        # keyed on *content type*, so they knew nothing about the selected model: typing
        # a full-body prompt pushed the UI to 35 steps even for Krea 2 Turbo, an 8-step
        # CFG-free model. The backend clamped it back at render time
        # (_soft_clamp_family_sampling), so the numbers on screen were never what ran —
        # a placebo slider. Sampling belongs to the model, and lives in
        # settings_validator's per-model config.
        self.content_presets = {
            "person_portrait": {
                "positive_suffix": "professional portrait photography, natural skin texture, realistic lighting, sharp focus on face, proper facial proportions, symmetrical features",
                "negative_prompt": f"{self.anatomy_negative}, {self.face_negative}, {self.base_negative}"
            },
            "person_full_body": {
                "positive_suffix": "full body shot, proper human proportions, natural pose, correct anatomy, realistic stance, balanced composition, anatomically correct",
                "negative_prompt": f"{self.anatomy_negative}, {self.hands_negative}, {self.body_negative}, {self.logic_negative}, floating limbs, disconnected body parts, {self.base_negative}"
            },
            "person_athletic": {
                "positive_suffix": "athletic activity, natural movement, dynamic pose, proper body mechanics, focused action, correct body proportions",
                "negative_prompt": f"{self.anatomy_negative}, {self.hands_negative}, {self.body_negative}, {self.logic_negative}, stiff pose, unnatural stance, {self.base_negative}"
            },
            "person_working": {
                "positive_suffix": "realistic work scene, natural work pose, logical workspace, proper body posture",
                "negative_prompt": f"{self.anatomy_negative}, {self.hands_negative}, {self.body_negative}, {self.logic_negative}, floating tools, disconnected actions, impossible poses, {self.base_negative}"
            },
            "product_photo": {
                "positive_suffix": "product photography, clean background, studio lighting, commercial quality, sharp focus, professional presentation",
                "negative_prompt": f"blurry, distorted, {self.base_negative}"
            },
            "landscape": {
                "positive_suffix": "landscape photography, scenic, natural lighting, high dynamic range, beautiful composition, vivid colors",
                "negative_prompt": f"blurry, oversaturated, artificial, {self.base_negative}"
            },
            "infographic_preset": {
                "positive_suffix": "flat vector design, clean geometric shapes, minimal design, professional infographic, clear icons, simple composition",
                "negative_prompt": f"photorealistic, 3d, shadows, gradients, complex textures, realistic people, {self.base_negative}"
            },
            "general": {
                "positive_suffix": "high quality, detailed, professional, sharp focus",
                "negative_prompt": f"{self.base_negative}"
            }
        }

        self._pipeline = None
        self._img2img_pipeline = None
        self._img2img_family = None
        self._current_model = None
        # Set by _mark_gpu_fault() after a context-killing CUDA error; read by
        # every entry point so the process fails fast and says why.
        self._gpu_fault: Optional[Dict[str, Any]] = None
        # Offload mode of the resident pipeline: None | "sequential" | "model" | "full"
        self._pipeline_offload_mode = None
        # When set, the pipeline is idle and kept loaded after a batch until this
        # time (Settings → Generation → Between batches); see keep_pipeline_for().
        self._kept_until: Optional[float] = None
        self._kept_lock = threading.Lock()
        # One-shot force sequential reload after a mid-inference OOM.
        self._force_sequential_offload = False
        # Active character LoRA adapter names loaded on the current pipeline.
        self._loaded_lora_adapters: List[str] = []

        self._device = "cpu"
        if torch.cuda.is_available():
            self._probe_cuda()
        elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            # Apple Silicon: Metal shares system memory with the CPU, so there is no
            # separate VRAM pool. Probe with a tiny op so a broken MPS build degrades
            # to CPU instead of failing mid-generation. Z-Image/Krea 2 are DiTs whose
            # weights (~20GB bf16) fit unified memory but NOT a CPU fp32 run — see the
            # family guard in _generate().
            try:
                dummy = torch.zeros(1, device="mps")
                _ = dummy + dummy
                torch.mps.synchronize()
                self._device = "mps"
            except Exception as e:
                logger.warning(f"MPS is available but not usable, falling back to CPU: {e}")
        
        self._generation_lock = threading.RLock()
        # One-shot / once-per-process: avoid WARNING spam when xformers is absent.
        self._xformers_warned = False

        self._compile_failed = False
        self._compile_unet_orig = None
        self._compile_vae_orig = None

        self.service_available = diffusion_available

        try:
            from backend.services.user_image_models import load_user_catalog
            n_user = load_user_catalog(self)
            if n_user:
                logger.info("Registered %d user image model(s) from the user catalog", n_user)
        except Exception as e:  # noqa: BLE001 — a broken catalog must not stop image generation
            logger.error("user image catalog failed to load: %s", e)

        logger.info(f"OfflineImageGenerator initialized - Device: {self._device}, Models dir: {self.models_dir}")

    def _probe_cuda(self) -> bool:
        """Run a tiny CUDA op and use the GPU if it works. A full card makes the probe fail at startup
        (no room for a CUDA context while a chat model is resident), so a generation that finds the
        generator on CPU probes again once the GPU admission has made room."""
        try:
            dummy = torch.zeros(1, device="cuda")
            _ = dummy + dummy
            torch.cuda.synchronize()
            self._device = "cuda"
            return True
        except Exception as e:
            logger.warning(f"CUDA is available but not usable, using CPU for now: {e}")
            return False

    def _get_model_path(self, model_id: str) -> Path:
        uf = self.user_files.get(model_id)
        if uf:
            return self.models_dir / uf["dir"]
        model_name = model_id.replace("/", "--")
        return self.models_dir / model_name

    def _user_file_entry(self, model_id: str) -> Optional[Dict[str, Any]]:
        """The user file entry for a key or its sentinel, or None."""
        uf = self.user_files.get(model_id)
        if uf is None:
            uf = self.user_files.get(self.available_models.get(model_id, ""))
        return uf

    def _is_model_downloaded(self, model_id: str) -> bool:
        if self._user_file_entry(model_id) is not None:
            from backend.services.user_image_models import user_model_ready, user_sentinel
            sentinel = model_id if model_id in self.user_files else self.available_models.get(model_id, user_sentinel(model_id))
            return user_model_ready(self, sentinel)
        # Sentinel ids — the generic ComfyUI backend has no HF snapshot; its
        # assets are the running ComfyUI's.
        mid = (model_id or "").lower()
        if mid in ("comfyui", "comfy:comfyui"):
            return self._comfyui_assets_present()
        # Comfy-only catalog keys: the video-registry install plan is the source of
        # truth (flux-dev, qwen-image-21, …), not a diffusers snapshot. Ready means
        # the model and every companion its entry requires are on disk.
        catalog_key = mid.split(":", 1)[1] if mid.startswith("comfy:") else None
        if catalog_key or mid in getattr(self, "comfy_only_models", set()) or mid == "flux-dev" or mid.endswith("flux-dev") or "flux1-dev" in mid:
            try:
                from backend.services.video_model_registry import is_plan_installed
                key = catalog_key or (
                    "flux-dev" if (mid == "flux-dev" or mid.endswith("flux-dev") or "flux1-dev" in mid)
                    else (model_id if model_id in getattr(self, "comfy_only_models", set()) else None)
                )
                if key:
                    return bool(is_plan_installed(key))
            except Exception:
                pass
            if mid == "flux-dev" or "flux1-dev" in mid or (catalog_key == "flux-dev"):
                return self._flux_dev_assets_present()
            return False
        model_path = self._get_model_path(model_id)
        # A non-empty directory is NOT enough. An aborted gated download leaves a
        # README and an empty images/ folder behind — observed with Krea 2 (1 MB of
        # ~28 GB). That counted as "downloaded", so the menu advertised the model and
        # every run then died inside the loader. Diffusers needs model_index.json.
        if not (model_path / "model_index.json").is_file():
            return False
        # model_index.json is small and lands early, so its presence alone still reads
        # as "ready" while multi-GB shards are still in flight. huggingface_hub tracks
        # those with .incomplete markers under .cache/huggingface/download.
        download_cache = model_path / ".cache" / "huggingface" / "download"
        if download_cache.is_dir():
            if next(download_cache.rglob("*.incomplete"), None) is not None:
                return False
        # ...but a *failed* download cleans those markers up on its way out, taking the
        # only in-flight signal with it. Observed 2026-08-07: Krea 2 Turbo aborted at
        # 14 GB and left a tidy-looking tree with model_index.json, configs, tokenizer
        # and VAE — and zero transformer shards. So confirm the declared weights exist.
        return self._snapshot_weights_present(model_path)

    # Components in a diffusers pipeline that legitimately carry no weight files.
    _WEIGHTLESS_COMPONENTS = frozenset({
        "scheduler", "tokenizer", "tokenizer_2", "tokenizer_3",
        "feature_extractor", "image_processor", "processor",
    })

    def _snapshot_weights_present(self, model_path: Path) -> bool:
        """True when every weight-bearing component named in model_index.json is there.

        Shards are the common casualty of an interrupted download — they are the big
        files, so they finish last. A sharded component also ships an index naming
        every piece, which makes "is this complete?" exactly checkable.
        """
        from backend.utils.model_file_integrity import file_incomplete, file_problem
        try:
            import json
            with open(model_path / "model_index.json") as f:
                index = json.load(f)
        except Exception as e:
            logger.debug(f"Could not read model_index.json under {model_path}: {e}")
            return False

        for component, spec in index.items():
            if component.startswith("_") or component in self._WEIGHTLESS_COMPONENTS:
                continue
            # Component entries look like ["diffusers", "AutoencoderKL"]; anything
            # else carries no weights to check. save_pretrained writes an absent
            # optional piece (safety_checker, image_encoder) as [null, null].
            if not isinstance(spec, (list, tuple)) or len(spec) != 2 or None in spec:
                continue
            comp_dir = model_path / component
            if not comp_dir.is_dir():
                logger.debug(f"{model_path.name}: component '{component}' missing")
                return False

            shard_index = next(comp_dir.glob("*.index.json"), None)
            if shard_index is not None:
                try:
                    with open(shard_index) as f:
                        weight_map = json.load(f).get("weight_map", {})
                except Exception:
                    return False
                for shard in set(weight_map.values()):
                    problem = file_problem(comp_dir / shard)
                    if problem:
                        logger.debug(
                            f"{model_path.name}: '{component}' shard {shard}: {problem}"
                        )
                        return False
                continue

            weights = [*comp_dir.glob("*.safetensors"), *comp_dir.glob("*.bin")]
            if not weights:
                logger.debug(f"{model_path.name}: '{component}' has no weight file")
                return False
            for weight in weights:
                problem = file_incomplete(weight)
                if problem:
                    logger.debug(f"{model_path.name}: '{component}' {weight.name}: {problem}")
                    return False

        return True

    @staticmethod
    def _flux_dev_assets_present() -> bool:
        """True when Comfy can run the FLUX-dev stills graph (unet + clip + vae)."""
        try:
            from backend.config import COMFYUI_DIR
            root = Path(COMFYUI_DIR) / "models"
        except Exception:
            root = Path("plugins/comfyui/ComfyUI/models")
        unet = root / "unet" / os.environ.get("GUAARDVARK_FLUX_DEV_UNET", "flux1-dev.safetensors")
        vae = root / "vae" / os.environ.get("GUAARDVARK_FLUX_VAE", "ae.safetensors")
        clip = root / "clip" / os.environ.get("GUAARDVARK_FLUX_CLIP", "clip_l.safetensors")
        # T5 may live as clip/t5xxl_*.safetensors or clip/t5/...
        t5_name = os.environ.get("GUAARDVARK_FLUX_DEV_T5", "t5xxl_fp16.safetensors")
        t5_candidates = [
            root / "clip" / t5_name,
            root / "clip" / "t5" / t5_name,
            root / "text_encoders" / t5_name,
        ]
        from backend.utils.model_file_integrity import file_complete
        t5_ok = any(file_complete(p) for p in t5_candidates)
        return all(file_complete(p) for p in (unet, vae, clip)) and t5_ok

    @staticmethod
    def _comfyui_assets_present() -> bool:
        """True when ComfyUI has at least one usable image engine installed.

        Queries the live server's /object_info (authoritative about model locations
        — works for an external Comfy Desktop install, not just the bundled dir).
        That query is cached for a few seconds inside the generator, so per-model
        callers (``get_available_models`` with ``probe_remote=False``) do not issue
        a network probe per row; an unreachable server reads as absent.
        """
        try:
            from backend.services.comfyui_image_generator import ComfyUIImageGenerator
            from backend.services.stills_pipeline import zimage_via_comfyui_enabled
            gen = ComfyUIImageGenerator()
            engines = gen.comfyui_installed_engines()
            if not zimage_via_comfyui_enabled():
                # The generic selector cannot use Z-Image without the opt-in flag,
                # so in that case only FLUX engines count as available.
                engines = [e for e in engines if e != "zimage"]
            return bool(engines)
        except Exception:
            return False

    @staticmethod
    def _comfyui_router_availability() -> str:
        """Why the "ComfyUI (auto backend)" row is not ready: ``comfyui_down``
        when ComfyUI does not answer, ``no_engine`` when it runs without an
        image engine this row can route to. Reads the /object_info answer
        _comfyui_assets_present just cached, so no further request is made."""
        try:
            from backend.services.comfyui_image_generator import ComfyUIImageGenerator
            info = ComfyUIImageGenerator()._object_info()
        except Exception:  # noqa: BLE001
            info = None
        return "comfyui_down" if info is None else "no_engine"

    def is_comfy_only_model(self, model_key: str) -> bool:
        key = (model_key or "").strip().lower()
        if key in getattr(self, "comfy_only_models", set()) or key.startswith("flux"):
            return True
        entry = (getattr(self, "user_entries", None) or {}).get(model_key) or {}
        if (entry.get("engine") == "comfy" and entry.get("role") == "generation"):
            return True
        return key.startswith("user-flux")

    def missing_files_for(self, model_key: str) -> List[str]:
        """``"<entry>:<file>"`` for what a ComfyUI model still lacks on disk: the
        model's own file and the companions its registry entry (or, for a user
        model, its family's shipped ``like``) requires. Empty for offline models,
        whose readiness is the snapshot check."""
        if not self.is_comfy_only_model(model_key):
            return []
        try:
            if self._user_file_entry(model_key) is not None:
                from backend.services.user_image_models import user_missing_files
                return user_missing_files(self, model_key)
            mid = str(self.available_models.get(model_key) or model_key)
            catalog_key = mid.split(":", 1)[1] if mid.startswith("comfy:") else model_key
            from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, missing_plan_files
            if catalog_key in VIDEO_MODEL_REGISTRY:
                return missing_plan_files(catalog_key)
        except Exception as e:  # noqa: BLE001 — a listing must not fail on one row
            logger.debug("missing_files_for(%s) failed: %s", model_key, e)
        return []

    def incomplete_files_for(self, model_key: str) -> Dict[str, str]:
        """``{"<entry>:<file>": reason}`` for the missing_files_for entries that
        are on disk but cut short or unreadable."""
        if not self.is_comfy_only_model(model_key):
            return {}
        try:
            if self._user_file_entry(model_key) is not None:
                from backend.services.user_image_models import user_incomplete_files
                return user_incomplete_files(self, model_key)
            mid = str(self.available_models.get(model_key) or model_key)
            catalog_key = mid.split(":", 1)[1] if mid.startswith("comfy:") else model_key
            from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, incomplete_plan_files
            if catalog_key in VIDEO_MODEL_REGISTRY:
                return incomplete_plan_files(catalog_key)
        except Exception as e:  # noqa: BLE001 — a listing must not fail on one row
            logger.debug("incomplete_files_for(%s) failed: %s", model_key, e)
        return {}

    # How long a repo-access verdict stays good. The menu asks per model, so without
    # a cache every dropdown open would fan out HTTP requests.
    _REPO_ACCESS_TTL_SECONDS = 300

    @staticmethod
    def _hf_token() -> Optional[str]:
        return (
            os.environ.get("HF_TOKEN")
            or os.environ.get("HUGGING_FACE_HUB_TOKEN")
            or None
        )

    def _probe_repo_access(self, repo_id: str) -> str:
        """Can this HF repo's weights be fetched, as far as an anonymous probe can tell?

        Returns one of: ``ok`` | ``gated`` | ``needs_token`` | ``unreachable``.

        Metadata access is not a sufficient test — a gated repo answers 200 on
        /api/models but 403 on the files themselves, which is exactly how Krea 2
        looked "fine" right up until the download failed. So probe a real file.

        The probe never sends HF_TOKEN: asking whether a model exists is not a
        reason to hand over the account's credential. A gated repo therefore
        reads ``gated`` when a token is configured (the download will use it, and
        only then does Hugging Face say whether its terms were accepted) and
        ``needs_token`` when none is.
        """
        cache = getattr(self, "_repo_access_cache", None)
        if cache is None:
            cache = self._repo_access_cache = {}
        now = time.monotonic()
        hit = cache.get(repo_id)
        if hit and now - hit[1] < self._REPO_ACCESS_TTL_SECONDS:
            return hit[0]

        verdict = "unreachable"
        # A user file entry has no model_index.json; probe the file it names.
        uf = self.user_files.get(repo_id)
        if uf and uf.get("files"):
            probe_url = (
                f"https://huggingface.co/{uf['hf_repo']}/resolve/{uf.get('revision') or 'main'}/"
                f"{uf['files'][0]['src']}"
            )
        else:
            probe_url = f"https://huggingface.co/{repo_id}/resolve/main/model_index.json"
        # Not cached: the answer changes as soon as Network Access does.
        if na.check(probe_url, "model-lookup") is not None:
            return "network_off"
        try:
            import requests
            resp = requests.head(probe_url, timeout=6, allow_redirects=True)
            if resp.status_code == 200:
                verdict = "ok"
            elif resp.status_code in (401, 403):
                verdict = "gated" if self._hf_token() else "needs_token"
            elif resp.status_code == 404:
                verdict = "unreachable"
        except Exception as e:
            logger.debug(f"Repo access probe failed for {repo_id}: {e}")

        cache[repo_id] = (verdict, now)
        return verdict

    def _mark_gpu_fault(self, exc: BaseException, where: str) -> str:
        """Record a context-killing CUDA error; return the user-facing message.

        Only the first fault is recorded — everything after it is the same dead
        context reporting itself. No CUDA calls are made here: freeing tensors on
        a dead context raises again, and the process is being restarted anyway.
        """
        if self._gpu_fault is None:
            first_line = (str(exc) or type(exc).__name__).strip().splitlines()[0]
            self._gpu_fault = {
                "error": first_line,
                "where": where,
                "at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
            logger.critical(
                "GPU FAULT during %s: %s — the CUDA context in this process is dead. "
                "Every GPU job will fail until the backend is restarted. Driver report: "
                "journalctl -k -b | grep -i xid",
                where, first_line,
            )
        return self.gpu_fault_message()

    def gpu_fault_message(self) -> Optional[str]:
        """The message every GPU entry point returns once a fault is recorded."""
        fault = self._gpu_fault
        if not fault:
            return None
        return (
            f"GPU fault at {fault['at']} during {fault['where']}: {fault['error']}. "
            "The GPU driver reset this backend's CUDA context and it cannot be "
            "recovered in-process. Restart the backend, then retry — the model and "
            "its download are fine. Driver details: journalctl -k -b | grep -i xid"
        )

    def get_status(self) -> Dict[str, Any]:
        """Lightweight operational status of the image generator.

        Returns device, current loaded model, pipeline state, and any
        recorded GPU fault.
        """
        return {
            "device": self._device,
            "current_model": self._current_model,
            "pipeline_loaded": self._pipeline is not None,
            "gpu_fault": self._gpu_fault,
        }

    def _load_failure_reason(self, model_key: str, model_id: str) -> str:
        """Explain a load failure in terms the user can act on."""
        fault = self.gpu_fault_message()
        if fault:
            return fault
        refusal = self.license_refusal(model_key or self._catalog_key_for(model_id) or "")
        if refusal:
            return refusal
        if self.is_comfy_only_model(model_key or ""):
            return (
                f"'{model_key}' runs through ComfyUI and its weights are not installed. "
                "Install the FLUX dev unet/clip/vae assets, then retry."
            )
        if getattr(self, "_install_needed", None) == model_id:
            from backend.services.user_image_models import single_file_config_missing
            if single_file_config_missing(self, model_id):
                return (
                    f"'{model_key}' is missing the base pipeline config its checkpoint "
                    "loads with (a few MB of configs and tokenizer files). Click Install "
                    "on it in Manage models on the Images page or Settings > Model "
                    "libraries > Image; the checkpoint already on disk is kept. "
                    "Generating never downloads a model on its own."
                )
            return (
                f"'{model_key}' is not installed ({model_id}). Install it from Manage models "
                "on the Images page or Settings > Model libraries > Image, or pick an "
                "installed model. Generating never downloads a model on its own."
            )
        if not self._is_model_downloaded(model_id):
            access = self._probe_repo_access(model_id)
            if access == "network_off":
                blocked = na.check(na.hugging_face_url(), "model-install")
                return (
                    f"'{model_key}' is not downloaded ({model_id}). "
                    + (blocked.message if blocked else "")
                ).strip()
            if access == "gated":
                return (
                    f"'{model_key}' is not downloaded: {model_id} is a gated repository. "
                    "Its download uses your HF_TOKEN; if it failed, the account that token "
                    f"belongs to has probably not accepted the terms. Visit "
                    f"https://huggingface.co/{model_id}, click 'Agree and access "
                    "repository', then retry."
                )
            if access == "needs_licence":
                return (
                    f"'{model_key}' is not downloaded: {model_id} is a gated repository "
                    f"and your Hugging Face account has not accepted its terms. Visit "
                    f"https://huggingface.co/{model_id}, click 'Agree and access "
                    "repository', then retry."
                )
            if access == "needs_token":
                return (
                    f"'{model_key}' is not downloaded: {model_id} requires authentication. "
                    "Set HF_TOKEN in .env and restart the backend."
                )
            if access == "unreachable":
                return (
                    f"'{model_key}' is not downloaded and {model_id} could not be reached. "
                    "Check network access to huggingface.co."
                )
            return f"'{model_key}' is not downloaded yet ({model_id})."
        return (
            f"'{model_key}' is downloaded but its pipeline failed to load. See the backend "
            "log for the loader error — usually VRAM pressure or an incomplete download."
        )

    def license_entry(self, model_key: str) -> Dict[str, Any]:
        """``model_key`` as a model-table entry for model_license: its name and license record.

        A user-added model carries the license tag of its Hugging Face card,
        or none; both read as the helper reads them (an unknown tag or no tag
        is "unknown").
        """
        meta = self.model_meta.get(model_key) or {}
        user = (getattr(self, "user_entries", None) or {}).get(model_key)
        licence = user.get("license") if user is not None else meta.get("license")
        entry = {"name": meta.get("label") or model_key, "license": licence}
        if user is not None and user.get("hf_repo"):
            # What an "I've checked this license" acknowledgement is filed under,
            # the same before the repo is added and after.
            entry["hf_repo"] = user["hf_repo"]
        return entry

    def license_entries(self):
        """``(entry, name)`` for every catalog model this engine holds the license
        of (user-added models, LoRAs and encoders included), as the gates hand
        them to model_license. ComfyUI models are video-registry entries and
        are listed there."""
        users = getattr(self, "user_entries", None) or {}
        try:
            from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY as in_video_registry
        except Exception:  # noqa: BLE001 - then every key is this table's own
            in_video_registry = {}
        for model_key in list(self.available_models):
            if model_key == "comfyui":
                continue
            if model_key not in users and model_key in in_video_registry:
                continue
            entry = self.license_entry(model_key)
            yield entry, entry["name"]

    def commercial_block_reason(self, model_key: str) -> Optional[str]:
        """Why Commercial-safe models refuses ``model_key``, or None.

        None whenever the setting is off, for "auto" and for the ComfyUI
        router row, which name no model of their own. A ComfyUI model is the
        video-registry entry of the same id, companions included.
        """
        if not model_license.commercial_safe_enabled():
            return None
        if not model_key or model_key in ("auto", "comfyui") or model_key not in self.available_models:
            return None
        if model_key not in (getattr(self, "user_entries", None) or {}):
            try:
                from backend.services import video_model_registry as vmr
                if model_key in vmr.VIDEO_MODEL_REGISTRY:
                    return vmr.commercial_block_reason(model_key)
            except Exception as e:
                logger.debug("video registry license lookup failed for %s: %s", model_key, e)
        entry = self.license_entry(model_key)
        return model_license.commercial_block_reason(entry, entry["name"])

    def license_refusal(self, model_key: str):
        """commercial_block_reason as the failure a generation path returns, or None."""
        blocked = self.commercial_block_reason(model_key)
        if not blocked:
            return None
        return model_license.render_failure(blocked)

    def _catalog_key_for(self, model_id: str) -> Optional[str]:
        """The catalog key whose weights are ``model_id`` (a repo id or a sentinel)."""
        if model_id in self.available_models:
            return model_id
        return next((k for k, v in self.available_models.items() if v == model_id), None)

    def license_fields(self, model_key: str) -> Dict[str, Any]:
        """model_license.license_fields for a model row."""
        entry = self.license_entry(model_key)
        if model_key not in (getattr(self, "user_entries", None) or {}):
            try:
                from backend.services import video_model_registry as vmr
                if model_key in vmr.VIDEO_MODEL_REGISTRY:
                    return vmr.license_fields(model_key)
            except Exception as e:
                logger.debug("video registry license lookup failed for %s: %s", model_key, e)
        return model_license.license_fields(entry, entry["name"])

    def missing_model_message(self, model_key: str) -> Optional[str]:
        """Why ``model_key`` cannot render on this machine, else None: its license
        while Commercial-safe models is on, or the install hint when an offline
        model's weights are not here.

        For every generation path, none of which downloads; checked before any
        GPU admission, which would evict the chat model for a request about to
        be refused.
        """
        if not model_key or model_key == "auto":
            return None if self._auto_has_model() else self._no_model_failure()
        refusal = self.license_refusal(model_key)
        if refusal:
            return refusal
        if self.is_comfy_only_model(model_key):
            return None
        model_id = self.available_models.get(model_key)
        if not model_id or self._is_model_downloaded(model_id):
            return None
        self._install_needed = model_id
        return self._load_failure_reason(model_key, model_id)

    def _auto_has_model(self) -> bool:
        """Whether Auto has anything to render with: an offline model on disk, or
        a Stills default from Settings that can run here (ComfyUI ones included)."""
        for key, model_id in self.available_models.items():
            if key in self.comfy_only_models:
                continue
            if self._is_model_downloaded(model_id):
                return True
        return bool(self.configured_default_for_auto())

    def _no_model_failure(self):
        """The typed failure for an Auto request on a machine with no image model."""
        from backend.services.job_types import RenderErrorKind, RenderFailure
        if self._device not in ("cuda", "mps"):
            # The recommended models refuse to run on the processor (see the
            # family guard in _generate), so suggesting one here would waste
            # the download.
            message = (
                "No image model is downloaded, and image generation has no GPU "
                "to use on this machine (no working NVIDIA or Apple silicon "
                "device). The recommended models, Z-Image Turbo and Krea 2, "
                "do not run on the processor. See docs/HARDWARE.md."
            )
        else:
            message = (
                "No image model is downloaded yet. Open Settings → Image Models "
                "and download one (Z-Image Turbo is the recommended default)."
            )
        return RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, message)

    def _resolve_model_ref(self, model_ref: str) -> str:
        """Catalog key (e.g. krea2-turbo) → HF repo id; pass through HF ids and auto."""
        if not model_ref or model_ref in ("auto", ""):
            return model_ref
        return self.available_models.get(model_ref, model_ref)

    def _krea2_variant(self, model_ref: str) -> str:
        """turbo = CFG-distilled 8-step; raw = base checkpoint ~52 steps / CFG 3.5."""
        key = (model_ref or "").lower()
        mid = self._resolve_model_ref(model_ref).lower()
        from backend.services.stills_defaults import is_krea2_raw
        if is_krea2_raw(key) or "krea-2-raw" in mid.replace("_", "-"):
            return "raw"
        return "turbo"

    def _skip_negative_prompt(self, family: str, model_ref: str, guidance_scale: float) -> bool:
        """Turbo/Z-Image-low-CFG skip negatives; Krea Raw uses full CFG negatives."""
        if family == "krea2":
            return self._krea2_variant(model_ref) == "turbo"
        if family == "zimage":
            return guidance_scale <= 1.0
        return False

    def _limits_row(self, model_id: str) -> dict:
        """The IMAGE_MODEL_LIMITS row for a catalog key or the HF id it maps to."""
        from backend.services.media_model_registry import IMAGE_MODEL_LIMITS
        key = model_id or ""
        if key not in IMAGE_MODEL_LIMITS:
            key = next((k for k, v in self.available_models.items() if v == model_id), key)
        return IMAGE_MODEL_LIMITS.get(key) or {}

    def _model_family(self, model_id: str) -> str:
        """Map a catalog key or HF model id to a pipeline family.

        Drives pipeline class, scheduler, VRAM strategy, and generation params.
        """
        override = self.family_overrides.get(model_id or "") or self.family_overrides.get(
            self._resolve_model_ref(model_id or "")
        )
        if override:
            return override
        key = (model_id or "").lower()
        mid = self._resolve_model_ref(model_id).lower()
        if key.startswith("krea2") or (
            "krea" in mid
            and (
                "krea-2" in mid.replace("_", "-")
                or "krea2" in mid.replace("-", "").replace("/", "")
            )
        ):
            return "krea2"
        if "z-image" in mid or "zimage" in mid or key.startswith("zimage"):
            return "zimage"
        if "qwen-image-21" in mid or key.startswith("qwen-image-21"):
            return "qwen-image-21"
        if "moss-image" in mid or key.startswith("moss-image"):
            return "moss-image"
        if "ideogram4" in mid or key.startswith("ideogram4"):
            return "ideogram4"
        if "minimax-h3-t2i" in mid or key.startswith("minimax-h3-t2i"):
            return "minimax-h3-t2i"
        if "flux3" in mid or key.startswith("flux3"):
            return "flux3-klein"
        if "flux" in mid or key.startswith("flux"):
            return "flux"
        if "sana" in mid or key.startswith("sana"):
            return "sana"
        if "xl" in mid or "sdxl" in mid:
            return "sdxl"
        return "sd"

    def supports_img2img(self, model_key: str) -> bool:
        """True when catalog key ``model_key`` can run generate_image_from_image
        (a family ``_build_img2img_pipeline`` builds)."""
        model_id = self.available_models.get(model_key or "")
        if not model_id or model_key in self.comfy_only_models:
            return False
        family = self._model_family(model_id)
        if family == "zimage":
            return ZImageImg2ImgPipeline is not None
        return family in ("sdxl", "sd")

    # The Z-Image ControlNet, loaded by the first render that follows a picture.
    _control_net = None

    def _control_pipeline(self):
        """The loaded Z-Image pipeline with the ControlNet beside it. The ControlNet
        stays loaded until the pipeline is unloaded; the transformer, encoder and
        VAE are the pipeline's own and come back as they were."""
        from diffusers import ZImageControlNetPipeline
        from backend.services.picture_guide import load_control_net
        base = self._pipeline
        offloaded = self._pipeline_offload_mode != "full"
        net = self._control_net
        if net is None:
            net = load_control_net(base.transformer.dtype)
            if self._device == "cuda":
                # Streamed a layer at a time in every mode. Hooked before it borrows
                # the transformer's embedders, which carry hooks of their own.
                net.enable_group_offload(
                    onload_device=torch.device(self._device), offload_type="leaf_level",
                    use_stream=True, low_cpu_mem_usage=True,
                )
            else:
                net.to(self._device)
            if self._pipeline_offload_mode == "model":
                # It runs before the transformer and borrows its embedders, which
                # model offload puts on the card only for the transformer's own turn.
                transformer = base.transformer

                def _bring_transformer(_module, _args):
                    hook = getattr(transformer, "_hf_hook", None)
                    if hook is not None:
                        hook.pre_forward(transformer)

                net.register_forward_pre_hook(_bring_transformer)
            self._control_net = net
        pipe = ZImageControlNetPipeline(
            scheduler=base.scheduler, vae=base.vae, text_encoder=base.text_encoder,
            tokenizer=base.tokenizer, transformer=base.transformer, controlnet=net,
        )
        if offloaded and self._device == "cuda":
            # Borrowed bare parameters are not modules, so no hook of the ControlNet
            # moves them: it gets copies of its own on the card.
            # Sequential offload leaves them without data between forwards, so its
            # hook is asked for them first.
            hook = (getattr(base.transformer, "_hf_hook", None)
                    if self._pipeline_offload_mode == "sequential" else None)
            if hook is not None:
                hook.pre_forward(base.transformer)
            try:
                for name in ("x_pad_token", "cap_pad_token"):
                    own = getattr(base.transformer, name).detach().to(self._device, copy=True)
                    setattr(net, name, torch.nn.Parameter(own, requires_grad=False))
            finally:
                if hook is not None:
                    hook.post_forward(base.transformer, None)
        return pipe

    def _drop_control_net(self) -> None:
        """Let the ControlNet go, without touching the transformer parts it borrowed."""
        net, self._control_net = self._control_net, None
        if net is None:
            return
        for name in ("t_embedder", "all_x_embedder", "cap_embedder", "rope_embedder",
                     "noise_refiner", "context_refiner"):
            setattr(net, name, None)

    def _control_refusal(self, request: "ImageGenerationRequest", family: str) -> Optional[str]:
        """Why this render cannot follow its guide, or None."""
        if not request.control:
            return None
        if family != "zimage":
            return "Following a picture works with Z-Image Turbo. Pick it as the model, or take the picture out."
        from backend.services import picture_guide
        try:
            picture_guide.require_installed()
        except picture_guide.GuideError as e:
            return str(e)
        if not os.path.isfile(str(request.control.get("guide") or "")):
            return "The guide made from your picture is no longer on disk. Add the picture again."
        return None

    def _build_img2img_pipeline(self, family: str):
        """Share weights from the loaded txt2img pipeline for img2img edits."""
        if family == 'krea2':
            raise RuntimeError(
                "Krea 2 does not support img2img editing yet — use kontext or sd-xl"
            )
        if family == 'zimage':
            if ZImageImg2ImgPipeline is None:
                raise RuntimeError(
                    "Z-Image img2img is unavailable (upgrade diffusers >= 0.38)"
                )
            return ZImageImg2ImgPipeline(
                transformer=self._pipeline.transformer,
                vae=self._pipeline.vae,
                text_encoder=self._pipeline.text_encoder,
                tokenizer=self._pipeline.tokenizer,
                scheduler=self._pipeline.scheduler,
            )
        if family == 'sdxl':
            return StableDiffusionXLImg2ImgPipeline(
                vae=self._pipeline.vae,
                text_encoder=self._pipeline.text_encoder,
                text_encoder_2=self._pipeline.text_encoder_2,
                tokenizer=self._pipeline.tokenizer,
                tokenizer_2=self._pipeline.tokenizer_2,
                unet=self._pipeline.unet,
                scheduler=self._pipeline.scheduler,
            )
        if family == 'sd':
            return StableDiffusionImg2ImgPipeline(
                vae=self._pipeline.vae,
                text_encoder=self._pipeline.text_encoder,
                tokenizer=self._pipeline.tokenizer,
                unet=self._pipeline.unet,
                scheduler=self._pipeline.scheduler,
                safety_checker=None,
                feature_extractor=None,
                requires_safety_checker=False,
            )
        raise RuntimeError(f"Model family '{family}' does not support img2img editing")

    # Measured pipeline footprints per family (bf16 weights + denoise activations),
    # not aspirations. The 2026-06-10 OOM postmortem: a flat 3500MB estimate let the
    # admission check pass while Z-Image actually allocated 9.9GB — straight into a
    # wall of resident Ollama models (gemma 4.95GB + qwen3-embedding 4.32GB).
    # zimage: WITH enable_model_cpu_offload. krea2 model-offload peak ~14GB on 16GB
    # (2026-07-11); sequential offload is used on consumer cards and peaks lower.
    # Per-family prices are declared in media_model_registry.IMAGE_FAMILY_SPECS
    # (vram_mb, vram_mb_sequential, ram_gb, *_slope_*), with the measurements
    # behind them; VRAM is priced by image_render_limits.family_still_vram_mb.
    _FAMILY_VRAM_MB = _offline_family_values("vram_mb")
    _KREA2_SEQUENTIAL_VRAM_MB = _offline_family_values("vram_mb_sequential")["krea2"]  # layer-by-layer offload on ≤18GB cards
    # CPU-RAM footprint with enable_model_cpu_offload (weights + PyTorch arena).
    # Observed: ~47 GB RSS on 60 GB box during Z-Image batch; gate before load.
    _FAMILY_RAM_GB = _offline_family_values("ram_gb")
    # zimage 24.0 -> 21.0 (2026-08-05): 24.0 predated the ladder/unload leak fixes
    # (the "~47 GB RSS" note above is from that era). The CALIBRATED comment below
    # measured peak RSS flat at 20.9-21.0 GB across 1024/1448/2048 AFTER those fixes.
    # Measured again on a 32GB/RTX5080 box 2026-08-05: 16.3 GB peak for a single
    # 1024 image, 19.9 GB across a 15-image batch - so 21.0 remains conservative.
    # Resolution scaling (2026-08-04 client box 2048² incident): the flat constants
    # above were measured at ~1024², but admission approved 2048² (4× the pixels)
    # under the same numbers. Slope = additional cost per megapixel ABOVE the 1MP
    # calibration point, so 1024² requests still produce exactly the measured
    # constants. CALIBRATED 2026-08-04 on a 16GB 4070 Ti SUPER, zimage sequential
    # offload WITH the vae-level tiling fix active (bounded-scope 3-point run):
    #   1024²=28s, 1448² peak 12467MB, 2048² peak 9534MB CUDA alloc;
    #   peak RSS flat 20.9-21.0GB at ALL THREE sizes (weights dominate — the old
    #   50-100GB RAM blowups were the ladder/unload leaks, not the canvas).
    # Tiled peaks are noisy but bounded WELL under 16GB, so slopes are modest:
    # they price bigger canvases without refusing tiled 2K on 16GB cards.
    # Override via GUAARDVARK_VRAM_SLOPE_MB_PER_MP / GUAARDVARK_RAM_SLOPE_GB_PER_MP.
    _FAMILY_VRAM_SLOPE_MB_PER_MP = _offline_family_values("vram_slope_mb_per_mp")
    _FAMILY_RAM_SLOPE_GB_PER_MP = _offline_family_values("ram_slope_gb_per_mp")

    @staticmethod
    def _extra_megapixels(width: Optional[int], height: Optional[int]) -> float:
        """Megapixels beyond the 1MP calibration point; 0 when dims unknown."""
        if not width or not height:
            return 0.0
        return max(0.0, (int(width) * int(height)) / 1_048_576.0 - 1.0)

    # Tried in this order. On NVIDIA cuDNN has to stay first: at 2048² Krea 2
    # needed 51 GB on the math kernel and 794 MB on cuDNN.
    _ATTENTION_BACKENDS = ("_native_cudnn", "_native_efficient", "_native_flash")

    @staticmethod
    def _attention_backend_runs(backend: str, device: Any, dtype: Any) -> Optional[str]:
        """None when one small masked attention call runs under ``backend``, else why not.

        ``set_attention_backend`` only records the name: on ROCm (torch
        2.14.1+rocm7.2, 7900 XTX) "_native_cudnn" is accepted and every render
        then fails with "No available kernel" (issue #687). A call with a bool
        mask, as the DiT processors pass one, shows whether the kernel exists.
        """
        try:
            from diffusers.models.attention_dispatch import AttentionBackendName, dispatch_attention_fn

            q = torch.randn(1, 16, 2, 64, device=device, dtype=dtype)  # batch, seq, heads, dim
            mask = torch.ones(1, 1, 16, 16, device=device, dtype=torch.bool)
            mask[..., -1] = False
            with warnings.catch_warnings():
                # torch warns once per refused kernel; the answer is the result.
                warnings.simplefilter("ignore", UserWarning)
                out = dispatch_attention_fn(q, q, q, attn_mask=mask, backend=AttentionBackendName(backend))
            if not bool(torch.isfinite(out).all()):
                return "the result was not finite"
            return None
        except Exception as e:  # noqa: BLE001
            return f"{type(e).__name__}: {e}"

    def _set_attention_backend(self, transformer: Any, family: str) -> Optional[str]:
        """Name the first attention backend that can be set and runs; record it.

        Grouped-query DiTs (2026-08-24 incident): Krea 2 is 48 query heads /
        12 KV heads, and its processor forwards the pipeline's text padding mask
        into SDPA. On torch 2.5.1 flash refuses a mask and the mem-efficient
        kernel refuses the GQA head mismatch, so the dispatch silently lands on
        MATH, which materializes the whole [1, heads, S, S] score matrix. At
        1024² (S=4609) that is ~3.8GB and survives; at 2048² (S=16897) it is
        **51.05GB** and the batch dies on denoise step 0. Measured on that box,
        same shapes: math 51.05GB (OOM) vs cuDNN 794MB vs no-mask flash 499MB.
        cuDNN takes both the mask and the GQA shape, so it is named first. Z-Image
        is 30/30 heads (no GQA); setting the backend is harmless there.
        """
        self._attention_backend_active = None
        if transformer is None or not hasattr(transformer, "set_attention_backend"):
            return None
        device = getattr(self, "_device", None) or "cpu"
        dtype = getattr(transformer, "dtype", None)
        # A backend that can be set but does not run is a fallback worth seeing
        # in the log (the default level is WARNING); the first choice running
        # is routine and stays at INFO.
        fell_through = False
        for backend in self._ATTENTION_BACKENDS:
            try:
                transformer.set_attention_backend(backend)
            except Exception as e:  # noqa: BLE001
                logger.debug("Attention backend %s unavailable: %s", backend, e)
                continue
            why = self._attention_backend_runs(backend, device, dtype)
            if why:
                logger.warning("Attention backend %s can be set but does not run here (%s); trying the next",
                               backend, why)
                fell_through = True
                continue
            self._attention_backend_active = backend
            logger.log(logging.WARNING if fell_through else logging.INFO,
                       "Attention backend set to %s for %s", backend, family)
            return backend
        if hasattr(transformer, "reset_attention_backend"):
            try:
                transformer.reset_attention_backend()
            except Exception as e:  # noqa: BLE001
                logger.debug("Attention backend reset failed: %s", e)
        logger.warning(
            "No explicit attention backend could be set for %s; large "
            "canvases may fall back to the quadratic math kernel", family,
        )
        return None

    def _uses_grouped_query_attention(self) -> bool:
        """True when the loaded transformer has fewer KV heads than query heads.

        That mismatch is what disqualifies the fused SDPA kernels: flash and the
        mem-efficient kernel both refuse dense GQA, so a masked call falls through
        to math. Krea 2 is 48/12; Z-Image is 30/30 and unaffected. Read from the
        config rather than keyed on a model name so a future GQA model is covered
        without anyone remembering to add it.
        """
        cfg = getattr(getattr(self._pipeline, "transformer", None), "config", None)
        if cfg is None:
            return False
        q = getattr(cfg, "num_attention_heads", None) or getattr(cfg, "n_heads", None)
        kv = getattr(cfg, "num_key_value_heads", None) or getattr(cfg, "n_kv_heads", None)
        try:
            return bool(q and kv and int(kv) < int(q))
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _sequential_at_or_below_gb(family: str) -> float:
        """Card size up to which ``family`` loads with sequential CPU offload (its
        registry row); 0 for a family that never does."""
        return float(_image_limits_for(family).get("sequential_at_or_below_vram_gb") or 0)

    @staticmethod
    def _group_offload_at_or_below_gb(family: str) -> float:
        """Card size up to which ``family`` loads with group offload (its registry
        row); 0 for a family that never does."""
        return float(_image_limits_for(family).get("group_offload_at_or_below_vram_gb") or 0)

    # Room left above the render RAM stop after pinning, for the rest of the system.
    _GROUP_PIN_HEADROOM_GB = 2.0

    @staticmethod
    def _group_offload_pins(family: str) -> bool:
        """Whether group offload may keep its pinned host copy: growing this process
        to the row's ``group_offload_pin_rss_gb`` must still leave the render RAM
        stop free, or the watchdog would abort the first step."""
        peak_gb = float(_image_limits_for(family).get("group_offload_pin_rss_gb") or 0)
        if peak_gb <= 0:
            return False
        try:
            import psutil
            from backend.services.system_load_gate import render_ram_stop_gb
            gib = 1024 ** 3
            free_gb = psutil.virtual_memory().available / gib
            growth_gb = max(0.0, peak_gb - psutil.Process().memory_info().rss / gib)
            left_gb = free_gb - growth_gb
            need_gb = render_ram_stop_gb() + OfflineImageGenerator._GROUP_PIN_HEADROOM_GB
        except Exception:  # noqa: BLE001
            return False
        logger.info(
            f"{family}: group offload pin check: {free_gb:.1f}GB free, {growth_gb:.1f}GB to grow, "
            f"{left_gb:.1f}GB left vs {need_gb:.1f}GB needed"
        )
        return left_gb >= need_gb

    def _will_use_sequential_for_krea2(self) -> bool:
        """True when krea2 loads with sequential CPU offload (see its registry row)."""
        if self._force_sequential_offload:
            return True
        total = self._cuda_total_vram_gb()
        return total > 0 and total <= self._sequential_at_or_below_gb("krea2")

    def _vram_estimate_mb(
        self, model_id: str, width: Optional[int] = None, height: Optional[int] = None
    ) -> int:
        """VRAM a render on ``model_id`` is admitted at on this card, priced by
        image_render_limits.family_still_vram_mb. Auto prices the family it would
        pick: Krea 2 on roomy cards, else Z-Image."""
        from backend.services.image_render_limits import family_still_vram_mb
        if model_id in (None, "", "auto"):
            family, row = ("krea2" if self._prefer_krea2_for_auto() else "zimage"), {}
        else:
            family, row = self._model_family(model_id), self._limits_row(model_id)
        return family_still_vram_mb(
            family,
            row,
            width=width,
            height=height,
            probe=lambda: self._cuda_total_vram_gb() * 1024,
            sequential=True if getattr(self, "_force_sequential_offload", False) else None,
        )

    def _control_ram_gb(self, control: Optional[Dict[str, Any]]) -> float:
        """RAM a render that follows a picture needs on top of its model's: the
        ControlNet's weights, unless they are loaded already."""
        if not control or self._control_net is not None:
            return 0.0
        from backend.services.picture_guide import control_spec
        return float(control_spec()["ram_gb"])

    def _ram_estimate_gb(
        self, model_id: str, width: Optional[int] = None, height: Optional[int] = None
    ) -> float:
        if model_id in (None, "", "auto"):
            family, base = "zimage", self._FAMILY_RAM_GB["zimage"]
        else:
            family = self._model_family(model_id)
            if _image_limits_for(family).get("engine") == "comfy":
                base = float(_image_limits_for(family)["ram_gb"])
            elif self._limits_row(model_id).get("ram_gb"):
                base = float(self._limits_row(model_id)["ram_gb"])
            else:
                base = self._FAMILY_RAM_GB.get(family, 6.0)
        extra_mp = self._extra_megapixels(width, height)
        if extra_mp > 0:
            try:
                slope = float(os.environ["GUAARDVARK_RAM_SLOPE_GB_PER_MP"])
            except (KeyError, ValueError):
                slope = self._FAMILY_RAM_SLOPE_GB_PER_MP.get(family, 1.0)
            base += extra_mp * slope
        return base

    def model_ram_need_gb(self, model_key: str) -> Optional[float]:
        """System RAM a render on catalog key ``model_key`` is admitted at, at its
        default canvas: the registry figure admission uses. None for the ComfyUI
        router row (its engine is not known until it routes) and unknown keys."""
        model_id = self.available_models.get(model_key or "")
        if not model_id or model_key == "comfyui":
            return None
        return self._ram_estimate_gb(model_id)

    def model_fits_ram(self, model_key: str, total_gb: Optional[float] = None) -> bool:
        """False only when ``model_key``'s RAM need cannot be admitted here beside
        Guaardvark itself (system_load_gate.ram_fits_beside_app); unknown counts
        as fitting. Z-Image sent to ComfyUI is admitted at a smaller figure than
        the one listed here, so there it is asked against all the RAM only."""
        from backend.services.stills_pipeline import zimage_via_comfyui_enabled
        from backend.services.system_load_gate import (
            available_ram_gb, ram_fits_beside_app, ram_fits_machine,
        )
        try:
            need = self.model_ram_need_gb(model_key)
        except Exception as e:  # noqa: BLE001 — no figure: never refuse on a guess
            logger.debug("RAM need for %s unavailable: %s", model_key, e)
            need = None
        if zimage_via_comfyui_enabled() \
                and self._model_family(self.available_models.get(model_key) or model_key) == "zimage":
            return ram_fits_machine(need, total_gb) is not False
        return ram_fits_beside_app(need, total_gb, available_ram_gb()) is not False

    def model_needs_missing_card(self, model_key: str) -> bool:
        """True for a model this pipeline refuses to run on the processor, on a
        machine that has no graphics card at all. A card that could not be read
        counts as there."""
        from backend.services.gpu_resource_coordinator import no_gpu_hardware
        if not no_gpu_hardware():
            return False
        return self._model_family(self.available_models.get(model_key) or model_key) in _CARD_ONLY_FAMILIES

    def model_vram_need_mb(self, model_key: str) -> Optional[int]:
        """VRAM a render on ``model_key`` is booked at on this card at its default
        canvas (the registry price admission uses); None for the ComfyUI router
        row and unknown keys."""
        model_id = self.available_models.get(model_key or "")
        if not model_id or model_key == "comfyui":
            return None
        return int(self._vram_estimate_mb(model_id))

    def _ensure_vram_for_pipeline(
        self, model_id: str, width: Optional[int] = None, height: Optional[int] = None
    ) -> None:
        """Make room on the card BEFORE the pipeline load.

        Evicts Ollama, books ``sd:pipeline`` with hard_fit (refuse if still short).
        Raises RuntimeError when the orchestrator refuses admit — callers should
        surface that as a busy/retry, not CUDA OOM thrash. Pass the request dims
        so the booking prices >1MP canvases (2026-08-04).
        """
        if self._pipeline is not None and self._current_model == model_id:
            # Already resident and booked, but the card can have filled since it
            # loaded: a batch's Media Director rewrite, or a chat turn during the
            # batch, puts the chat model back on it. No re-booking; evict Ollama
            # when what the pipeline still needs no longer fits.
            self._evict_ollama_if_card_filled(model_id, width, height)
            return
        fault = self.gpu_fault_message()
        if fault:
            raise RuntimeError(fault)
        estimate_mb = self._vram_estimate_mb(model_id, width, height)
        # Probe/evict is best-effort: a failing CUDA query must not kill the
        # request (2026-08-04: pinned by test_admission_failure_never_raises —
        # only the orchestrator's hard_fit refusal below may raise). The one
        # exception is a context-killing CUDA error: the request is doomed and
        # so is every request after it, so say that instead of admitting.
        try:
            if self._device == "cuda" and torch.cuda.is_available():
                if self._pipeline is None:
                    import gc
                    gc.collect()
                    torch.cuda.empty_cache()
                free_b, total_b = torch.cuda.mem_get_info()
                free_mb, total_mb = free_b // (1024 * 1024), total_b // (1024 * 1024)
                from backend.services.gpu_memory_orchestrator import admission_margin_mb
                margin_mb = admission_margin_mb(total_mb)
                if free_mb - margin_mb < estimate_mb:
                    from backend.services.gpu_resource_policy import evict_ollama_models
                    logger.info(
                        f"VRAM admission: {free_mb}MB free won't fit {estimate_mb}MB "
                        f"(+{margin_mb}MB margin) for {model_id} — evicting Ollama models"
                    )
                    evict_ollama_models()
        except Exception as probe_err:
            if is_fatal_cuda_error(probe_err):
                raise RuntimeError(self._mark_gpu_fault(probe_err, "VRAM probe")) from probe_err
            logger.warning(
                f"VRAM probe/evict failed (continuing to orchestrator admit): {probe_err}"
            )
        from backend.services.gpu_memory_orchestrator import get_orchestrator
        # hard_fit=True: no "admit anyway" when free stays ~hundreds of MB
        get_orchestrator().request_model(
            "sd:pipeline",
            vram_estimate_mb=estimate_mb,
            priority=85,
            hard_fit=True,
        )

    def _evict_ollama_if_card_filled(
        self, model_id: str, width: Optional[int] = None, height: Optional[int] = None
    ) -> None:
        """For a resident pipeline: evict Ollama when the pipeline's estimate,
        less what this process already holds, no longer fits in the free VRAM
        with the admission margin. Best-effort; never raises."""
        try:
            if self._device != "cuda" or not torch.cuda.is_available():
                return
            estimate_mb = self._vram_estimate_mb(model_id, width, height)
            held_mb = torch.cuda.memory_allocated() // (1024 * 1024)
            free_b, total_b = torch.cuda.mem_get_info()
            free_mb, total_mb = free_b // (1024 * 1024), total_b // (1024 * 1024)
            from backend.services.gpu_memory_orchestrator import admission_margin_mb
            margin_mb = admission_margin_mb(total_mb)
            need_mb = max(0, estimate_mb - held_mb)
            if free_mb - margin_mb < need_mb:
                from backend.services.gpu_resource_policy import evict_ollama_models
                logger.info(
                    f"VRAM check (resident {model_id}): {free_mb}MB free won't fit the "
                    f"{need_mb}MB it still needs (+{margin_mb}MB margin) — evicting Ollama models"
                )
                evict_ollama_models()
        except Exception as probe_err:  # noqa: BLE001
            logger.warning(f"VRAM check for resident pipeline failed (continuing): {probe_err}")

    def _ram_watchdog_callback(self):
        """Per-step denoise callback: abort before RAM exhaustion kills the box.

        2026-08-04: admission is a point-in-time check and its reservation
        expires while a job runs for minutes — nothing guarded the denoise
        itself. On breach we RAISE (never pipeline._interrupt: interrupt skips
        remaining steps but still runs the VAE decode — potentially the very
        allocation being fled). Floor: system_load_gate.render_ram_stop_gb
        (GUAARDVARK_MIN_FREE_RAM_GB, else 15% of total RAM capped at 8 GB, a
        share with a cap like the admission floor). Returns None when psutil
        is unavailable.
        """
        try:
            import psutil
        except Exception:
            return None
        from backend.services.system_load_gate import render_ram_stop_gb
        floor_gb = render_ram_stop_gb()

        def _cb(pipe, step, timestep, callback_kwargs):
            avail_gb = psutil.virtual_memory().available / (1024 ** 3)
            if avail_gb < floor_gb:
                logger.error(
                    f"RAM watchdog: {avail_gb:.1f}GB available < {floor_gb:.1f}GB "
                    f"floor at denoise step {step} — aborting this item before "
                    "the OOM killer / swap thrash takes the desktop"
                )
                raise RamWatchdogAbort(
                    f"System RAM fell to {avail_gb:.1f}GB free (floor "
                    f"{floor_gb:.1f}GB) during generation at step {step}. Aborted "
                    "to protect the machine — close other applications or reduce "
                    "resolution."
                )
            return callback_kwargs

        return _cb

    def _denoise_callback(self, should_stop: Optional[Callable[[], bool]] = None,
                          total_steps: Optional[int] = None):
        """Per-step denoise callback: the RAM watchdog, a stop of this work
        (the caller's check or the thread's own), and the step count on the progress footer entry this
        render shows on. None when there is none of these.

        A stop raises RenderStopped for the same reason the watchdog raises:
        pipeline._interrupt would still run the VAE decode and hand back an image.
        """
        from backend.services import footer_jobs
        watchdog = self._ram_watchdog_callback()
        entry = footer_jobs.current() if total_steps else None
        from backend.services.gpu_resource_policy import raise_if_stopped, stop_possible
        if should_stop is None and entry is None and not stop_possible():
            return watchdog

        def _cb(pipe, step, timestep, callback_kwargs):
            raise_if_stopped(should_stop, f"at denoise step {step}")
            if entry is not None:
                done = min(int(step) + 1, int(total_steps))
                entry.update(f"{entry.title}: step {done} of {total_steps}",
                             progress=5 + done * 90 // int(total_steps))
            if watchdog is not None:
                return watchdog(pipe, step, timestep, callback_kwargs)
            return callback_kwargs

        return _cb

    # "no text", "without any letters", "no visible typography or signage":
    # a prompt ruling text OUT. The shared keyword detector matches the noun
    # regardless, so these are removed before it looks (2026-09-12: a 16:9 key
    # art prompt ending "no text, no letters, no typography, no signage" was
    # routed to text mode and rendered 1024x1024 instead of 960x544).
    _NEGATED_TEXT_RE = re.compile(
        r"\b(?:no|without|free\s+of|not\s+any|zero|avoid(?:ing)?)\s+"
        r"(?:(?:any|visible|readable|legible|on-?screen|on-?image|written)\s+)*"
        r"(?:text|texts|letters?|lettering|typography|signage|signs?|words?|captions?|"
        r"subtitles?|watermarks?|logos?|labels?|writing|titles?|banners?|slogans?|headlines?)"
        r"(?:\s+(?:or|and|,)\s*(?:text|letters?|lettering|typography|signage|signs?|words?|"
        r"captions?|subtitles?|watermarks?|logos?|labels?|writing|titles?|banners?|slogans?|headlines?))*"
        r"(?:\s+(?:visible|shown|present|anywhere|at\s+all|in\s+(?:the\s+)?(?:frame|image|scene)))?",
        re.IGNORECASE,
    )

    @classmethod
    def _without_negated_text(cls, prompt: str) -> str:
        return cls._NEGATED_TEXT_RE.sub(" ", prompt or "")

    def _has_text_intent(self, prompt: str) -> bool:
        """True if the prompt asks for on-image text — bypass enhancement to keep
        spelling intact (HULK -> HUK otherwise). Shared detector lives in
        prompt_enhancer.has_text_intent so image + video stay in sync; phrases
        that rule text out are removed first.
        """
        from backend.utils.prompt_enhancer import has_text_intent
        return has_text_intent(self._without_negated_text(prompt))

    # SD-era placeholder canvas. Every modern family defaults to 1024 (see
    # stills_defaults), so a request at or below this on both axes is the old
    # default, not a choice.
    _LEGACY_CANVAS = 512

    @classmethod
    def _text_canvas(cls, width: int, height: int, family: str) -> Tuple[int, int]:
        """Canvas for a prompt that asks for on-image text.

        Crisp type needs room: at 512 it renders as mush, so the legacy 512
        placeholder is enlarged to 1024 on families that can. Any other size
        was chosen by the caller and is kept: an explicit value wins (the
        2026-09-12 batch above asked 960x544 and got a 1024x1024 file while
        its metadata still said 960x544).
        """
        if (
            family in ("sdxl", "zimage", "krea2", "sana")
            and width <= cls._LEGACY_CANVAS
            and height <= cls._LEGACY_CANVAS
        ):
            return 1024, 1024
        return width, height

    def _cuda_total_vram_gb(self) -> float:
        """Total device VRAM in GB, or 0 if CUDA is unavailable."""
        try:
            if self._device == "cuda" and torch.cuda.is_available():
                return torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
        except Exception:
            pass
        return 0.0

    def _seed_generator(self, seed: int) -> "torch.Generator":
        """Seeded RNG on the pipeline device, falling back to CPU when CUDA cannot
        be initialised (no device, driver mismatch). A CPU generator is accepted by
        every diffusers pipeline, so such a process still reaches admission and
        OOM handling instead of failing at RNG construction. On a working CUDA box
        the generator stays on the GPU, so seeds reproduce as before.
        """
        device = self._device
        if device == "cuda" and not torch.cuda.is_available():
            device = "cpu"
        try:
            return torch.Generator(device=device).manual_seed(seed)
        except RuntimeError:
            return torch.Generator().manual_seed(seed)

    @staticmethod
    def _is_cuda_oom(exc: BaseException) -> bool:
        if isinstance(exc, torch.cuda.OutOfMemoryError):
            return True
        msg = (str(exc) or "").lower()
        return "out of memory" in msg and ("cuda" in msg or "cublas" in msg or "cudnn" in msg)

    def _sdxl_offloads(self) -> bool:
        """True when this card is too small to hold SDXL whole (see the sdxl family row)."""
        below = _image_limits_for("sdxl").get("offload_below_vram_gb")
        total = self._cuda_total_vram_gb()
        return bool(below) and 0 < total < float(below)

    def _prefer_krea2_for_auto(self) -> bool:
        """Krea2 is aesthetic-first but ~14GB peak; only auto-lead on roomy GPUs."""
        return self._cuda_total_vram_gb() >= 20.0

    def configured_default_for_auto(self) -> Optional[str]:
        """The Stills model chosen in Settings > Generation, as a catalog key, when
        an Auto pick can honour it: None when nothing was chosen, or when the chosen
        model is not installed or will not fit this card (each logged, so a fallback
        to the per-card routing says why).

        Every surface that renders a picture with the model left on Auto asks this
        first (stills façade, batch intake, the offline router), so the Settings
        choice is the default everywhere, as Settings says it is.
        """
        try:
            from backend.services.media_model_registry import (
                configured_stills_default,
                stills_default_catalog_key,
            )
            chosen = configured_stills_default()
        except Exception as e:  # noqa: BLE001
            logger.debug("Stills default unreadable, Auto picks by card size: %s", e)
            return None
        if not chosen:
            return None
        key = stills_default_catalog_key(chosen)
        model_id = self.available_models.get(key)
        if not model_id:
            logger.warning(
                "Auto: the Stills default %r is not in the image catalog; picking by card size",
                chosen,
            )
            return None
        if not self._is_model_downloaded(model_id):
            logger.warning(
                "Auto: the Stills default %r is not installed; picking by card size", key
            )
            return None
        total_gb = self._cuda_total_vram_gb()
        if total_gb > 0 and not self.is_comfy_only_model(key):
            need_mb = self._vram_estimate_mb(model_id)
            if need_mb > total_gb * 1024:
                logger.warning(
                    "Auto: the Stills default %r needs ~%d MB VRAM, this card has %.0f GB; "
                    "picking by card size",
                    key, need_mb, total_gb,
                )
                return None
        return key

    def _auto_select_model(self, prompt: str, style: str = "realistic") -> str:
        """Pick the best DOWNLOADED model for this prompt (chat auto-router).

        A Stills model chosen in Settings comes first (configured_default_for_auto);
        with none chosen, intent-ordered preferences, best first, always falling
        through to a model that actually exists on disk. Z-Image-Turbo leads on
        ≤16–18GB cards — strongest prompt adherence per VRAM. Krea2 leads only on
        ≥20GB GPUs.
        """
        preferred = self.configured_default_for_auto()
        if preferred:
            if self.is_comfy_only_model(preferred):
                # The offline router cannot render a ComfyUI model; the façade and
                # batch intake route that default to ComfyUI before reaching here.
                logger.info(
                    "Auto: the Stills default %r renders through ComfyUI; the offline "
                    "router picks by card size", preferred,
                )
            else:
                logger.info("Auto: using the Stills default %r from Settings", preferred)
                return preferred
        detection = self.detect_content_type(prompt)
        p = prompt.lower()
        lead = "krea2-turbo" if self._prefer_krea2_for_auto() else "zimage-turbo"
        second = "zimage-turbo" if lead == "krea2-turbo" else "krea2-turbo"

        if detection.get("has_face") and detection.get("has_person"):
            prefs = [lead, second, "realistic-vision", "epic-realism", "sd-xl"]
        elif detection.get("has_person"):
            prefs = [lead, second, "sd-xl", "realistic-vision", "epic-realism"]
        elif any(w in p for w in ("anime", "manga", "cartoon", "illustration", "comic")):
            prefs = [lead, second, "sd-xl"]
        elif detection.get("recommended_preset") in ("landscape", "product_photo"):
            prefs = [lead, second, "sd-xl", "epic-realism"]
        else:  # general / complex
            prefs = [lead, second, "sd-xl", "realistic-vision"]

        # Installed models Commercial-safe models refuses: never picked while a
        # usable one is installed. With none usable the first of these is
        # returned, so the refusal names the license instead of "no model".
        blocked_installed = []

        def _usable(key):
            if self.commercial_block_reason(key):
                blocked_installed.append(key)
                return False
            return True

        def _installed():
            for key in prefs:
                model_id = self.available_models.get(key)
                if model_id and self._is_model_downloaded(model_id) and _usable(key):
                    yield key
            # Nothing preferred is downloaded — fall back to any downloaded model.
            for key, model_id in self.available_models.items():
                if key in prefs or key in self.comfy_only_models:
                    continue  # comfy-only: sentinel id, nothing on disk to load
                if self._is_model_downloaded(model_id) and _usable(key):
                    yield key

        # An installed model whose RAM need this machine can never hold, or that
        # needs a graphics card it does not have, would be refused; the next
        # installed one that can run renders instead.
        # With none that fits, the first stays, so the refusal says why.
        from backend.services.system_load_gate import total_ram_gb
        total_ram = total_ram_gb()
        first_installed = None
        for key in _installed():
            first_installed = first_installed or key
            if self.model_needs_missing_card(key):
                logger.info("Auto: skipping %r, it needs a graphics card and there is none", key)
                continue
            if self.model_fits_ram(key, total_ram):
                logger.info(f"Auto-router selected '{key}' for prompt: {prompt[:60]}...")
                return key
            logger.info("Auto: skipping %r, its RAM need does not fit this machine", key)
        if first_installed:
            return first_installed
        if blocked_installed:
            return blocked_installed[0]
        # Genuinely nothing on disk. Returning a model that isn't there would only
        # push the failure downstream, so let the caller report it honestly.
        return None

    def _oom_fallback_catalog_key(self, failed_key: str) -> Optional[str]:
        """Next model to try after a CUDA OOM on failed_key (catalog key or HF id)."""
        failed_family = self._model_family(failed_key)
        # Prefer lighter DiT, then SDXL, then classic SD — only if present on disk.
        candidates = []
        if failed_family == "krea2":
            candidates = ["krea2-turbo", "zimage-turbo", "sd-xl", "realistic-vision"]
        elif failed_family == "zimage":
            candidates = ["sd-xl", "realistic-vision"]
        elif failed_family == "sana":
            candidates = ["sana-sprint-0.6b", "sd-xl", "realistic-vision"]
        else:
            candidates = ["sd-xl", "realistic-vision"]
        failed_resolved = self._resolve_model_ref(failed_key)
        for key in candidates:
            mid = self.available_models.get(key)
            if not mid or mid == failed_resolved or key == failed_key:
                continue
            if self._is_model_downloaded(mid) and not self.commercial_block_reason(key):
                return key
        return None

    def _soft_clamp_family_sampling(self, request: ImageGenerationRequest, family: str) -> None:
        """Clamp steps/guidance into a safe family envelope without clobbering user presets.

        Used on the primary generate path so Batch UI High / slider values actually run.
        Hard defaults live in ``_apply_family_sampling`` (fallback / family switch only).
        The envelope (steps_range, cfg_range, default, measured floor) is the
        model's registry row: a typed step count stands, an unset or runaway one
        takes the default, and guidance outside the range takes the default.
        """
        if family == "zimage":
            key = "zimage-turbo"
        elif family == "krea2":
            key = "krea2-raw" if self._krea2_variant(request.model or "") == "raw" else "krea2-turbo"
        elif self._limits_row(request.model).get("distilled"):
            key = request.model
        else:
            return
        from backend.services.image_render_limits import envelope_cfg, envelope_steps
        request.num_inference_steps = envelope_steps(
            key, request.num_inference_steps, explicit=bool(request.steps_explicit),
        )
        request.guidance_scale = envelope_cfg(key, request.guidance_scale)

    def _apply_family_sampling(self, request: ImageGenerationRequest, family: str) -> None:
        """Force family-appropriate steps/guidance after model switch or fallback."""
        if family == "krea2":
            if self._krea2_variant(request.model or "") == "raw":
                request.num_inference_steps = 52
                request.guidance_scale = 3.5
            else:
                request.num_inference_steps = 8
                request.guidance_scale = 0.0
        elif family == "zimage":
            # Official HF recipe (9 steps → 8 DiT forwards, CFG distilled → 0.0)
            request.num_inference_steps = 9
            request.guidance_scale = 0.0
        elif family == "sana":
            # Embedded guidance, not CFG; values from the sana family row.
            lim = _image_limits_for("sana")
            request.num_inference_steps = int(lim["default_steps"])
            request.guidance_scale = float(lim["cfg_when_unset"])
        elif family == "sdxl":
            if request.guidance_scale > 9.0:
                request.guidance_scale = 7.5
            elif request.guidance_scale < 4.0:
                request.guidance_scale = 6.0
            if request.num_inference_steps < 20:
                request.num_inference_steps = 25
        else:
            if request.guidance_scale < 4.0:
                request.guidance_scale = 7.5
            if request.num_inference_steps < 15:
                request.num_inference_steps = 20

    # Model repos ship a sample-image gallery, a license PDF and a README alongside
    # the weights — 39 of Krea 2 Turbo's 55 files. Diffusers never reads any of it, and
    # on a flaky link those JPEGs were what actually broke the download (2026-08-07).
    _SNAPSHOT_IGNORE_PATTERNS = [
        "images/*", "*.pdf", "*.md",
        "*.jpg", "*.jpeg", "*.png", "*.gif", "*.webp",
    ]

    def _redundant_root_checkpoints(self, model_id: str) -> List[str]:
        """Root-level single-file checkpoints that duplicate the sharded layout.

        Some repos ship both: the diffusers component folders AND one consolidated
        checkpoint for single-file loaders. Krea 2 Turbo carries `turbo.safetensors`
        at 26.28 GB — on top of the 26 GB of `transformer/` shards it duplicates.
        `from_pretrained(folder)` reads model_index.json and the component
        subdirectories and never touches the root file, so downloading it doubles the
        transfer for nothing. It is also why the Settings progress bar sat at
        "37.9 / 28.0 GB — 99%" (observed 2026-08-07): the denominator counted only the
        weights the pipeline needs, while the transfer kept going.

        Returns [] for single-file repos, where that checkpoint IS the model.
        """
        try:
            from huggingface_hub import HfApi
            files = HfApi().list_repo_files(model_id, token=self._hf_token())
        except Exception as e:
            logger.debug(f"Could not list files for {model_id}: {e}")
            return []
        if "model_index.json" not in files:
            return []
        return [
            f for f in files
            if "/" not in f and f.endswith((".safetensors", ".ckpt", ".pt", ".bin"))
        ]

    def snapshot_download_bytes(self, model_id: str) -> int:
        """Bytes ``_snapshot_with_retry`` fetches for a repo, from the Hub's file listing.

        Applies the same filters as the download (ignore patterns, redundant root
        checkpoints). Returns 0 when the listing cannot be read.
        """
        try:
            from huggingface_hub import HfApi
            from huggingface_hub.utils import filter_repo_objects
            # The install thread waits on this before its stall monitor starts.
            info = HfApi().model_info(model_id, files_metadata=True, timeout=15, token=self._hf_token())
            sizes = {s.rfilename: int(s.size or 0) for s in (info.siblings or [])}
        except Exception as e:
            logger.debug(f"Could not read file sizes for {model_id}: {e}")
            return 0
        ignore = list(self._SNAPSHOT_IGNORE_PATTERNS)
        if "model_index.json" in sizes:
            ignore.extend(
                f for f in sizes
                if "/" not in f and f.endswith((".safetensors", ".ckpt", ".pt", ".bin"))
            )
        return sum(sizes[f] for f in filter_repo_objects(sizes, ignore_patterns=ignore))

    def _snapshot_with_retry(self, model_id: str, model_path: Path) -> tuple[bool, str | None]:
        """snapshot_download with weight-only filtering and resume-on-failure.

        Hugging Face drops connections mid-transfer often enough that a multi-GB
        pull rarely completes first try ("peer closed connection", "Server
        disconnected"). huggingface_hub retries individual files, but when it gives
        up the whole call raises and the model is left half-fetched. Already-complete
        files are skipped on re-entry, so simply going round again is cheap and
        usually finishes the job.
        """
        from huggingface_hub import snapshot_download

        attempts = int(os.environ.get("GUAARDVARK_HF_DOWNLOAD_ATTEMPTS", "4"))
        # Fewer parallel connections are steadier on a saturated or throttled link.
        workers = int(os.environ.get("GUAARDVARK_HF_DOWNLOAD_WORKERS", "4"))

        ignore = list(self._SNAPSHOT_IGNORE_PATTERNS)
        redundant = self._redundant_root_checkpoints(model_id)
        if redundant:
            logger.info(
                f"Skipping redundant single-file checkpoint(s) for {model_id}: "
                f"{', '.join(redundant)} — the sharded component folders are what "
                "diffusers loads"
            )
            ignore.extend(redundant)

        last_error: Optional[Exception] = None
        for attempt in range(1, attempts + 1):
            try:
                snapshot_download(
                    repo_id=model_id,
                    local_dir=str(model_path),
                    ignore_patterns=ignore,
                    max_workers=workers,
                )
                if attempt > 1:
                    logger.info(f"{model_id} download completed on attempt {attempt}")
                return True, None
            except Exception as e:
                last_error = e
                if attempt >= attempts:
                    break
                backoff = min(30, 2 ** attempt)
                logger.warning(
                    f"{model_id} download attempt {attempt}/{attempts} failed ({e}); "
                    f"resuming in {backoff}s — completed files are kept"
                )
                time.sleep(backoff)

        msg = (
            f"Download of {model_id} failed after {attempts} attempts: {last_error}. "
            "Partial files were kept, so retrying will resume where it stopped."
        )
        logger.error(msg)
        return False, msg

    def _download_model(self, model_id: str, stop=None, fetched=None) -> tuple[bool, str | None]:
        """Install a model. ``stop`` (an Event) asks a wedged download to end;
        ``fetched`` is set once every byte is here and only loading and saving
        are left."""
        if not self.service_available:
            msg = "Diffusion service not available for model download"
            logger.error(msg)
            return False, msg

        blocked = self.commercial_block_reason(self._catalog_key_for(model_id) or "")
        if blocked:
            logger.warning("Not downloading %s: %s", model_id, blocked)
            return False, blocked

        refused = na.check(na.hugging_face_url(), "model-install")
        if refused is not None:
            logger.warning("Not downloading %s: %s", model_id, refused)
            return False, refused.message

        try:
            if stop is not None and stop.is_set():
                return False, "Download stalled"
            if self._user_file_entry(model_id) is not None:
                from backend.services.user_image_models import download_user_files
                sentinel = model_id if model_id in self.user_files else self.available_models.get(model_id)
                return download_user_files(self, sentinel, stop=stop)

            model_path = self._get_model_path(model_id)

            # LOUD first-run banner: this download is multi-GB and used to be
            # invisible outside a raw HF progress bar in backend_startup.log —
            # on the 24.04 client box install it crawled at ~33s/file (unauthenticated
            # + saturated link) and looked exactly like a frozen boot.
            hf_token_set = bool(
                os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
            )
            logger.warning(
                "FIRST-RUN MODEL DOWNLOAD: %s -> %s. This is a one-time multi-GB "
                "download; the backend is NOT frozen — progress is logged here and "
                "image generation stays unavailable until it finishes.%s",
                model_id,
                model_path,
                (
                    ""
                    if hf_token_set
                    else " Downloads are UNAUTHENTICATED and Hugging Face may "
                    "rate-limit them — set HF_TOKEN in .env for faster downloads."
                ),
            )

            family = self._model_family(model_id)

            # Large DiT pipelines (Krea2, Z-Image): snapshot only — do not instantiate
            # during download. from_pretrained() loads weights into RAM and fails on
            # Krea2 with transformers<5.2 (tokenizer vocab + Qwen3-VL rope_parameters).
            if family in ('krea2', 'zimage', 'sana'):
                if family == 'sana' and SanaSprintPipeline is None:
                    msg = "Sana Sprint requested but SanaSprintPipeline unavailable (upgrade diffusers >= 0.33)"
                    logger.error(msg)
                    return False, msg
                if family == 'krea2' and Krea2Pipeline is None:
                    msg = "Krea 2 requested but Krea2Pipeline unavailable (upgrade diffusers >= 0.39)"
                    logger.error(msg)
                    return False, msg
                if family == 'zimage' and ZImagePipeline is None:
                    msg = "Z-Image requested but ZImagePipeline unavailable (upgrade diffusers >= 0.38)"
                    logger.error(msg)
                    return False, msg
                from huggingface_hub import snapshot_download
                logger.info(f"Snapshot-downloading {model_id} (family={family})")
                # local_dir_use_symlinks was removed: deprecated and ignored by
                # current huggingface_hub (it warned on every download).
                ok, msg = self._snapshot_with_retry(model_id, model_path)
                if not ok:
                    return False, msg
                if not self._is_model_downloaded(model_id):
                    msg = f"Snapshot download finished but {model_path} has no model_index.json"
                    logger.error(msg)
                    return False, msg
                logger.info(f"Model {model_id} downloaded successfully (snapshot)")
                return True, None

            elif family == 'sdxl':
                pipeline_class = StableDiffusionXLPipeline
            else:
                pipeline_class = StableDiffusionPipeline

            # Use bf16 on Ada Lovelace+, fp16 otherwise
            if self._device == "cuda":
                gpu_dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
            elif self._device == "mps":
                gpu_dtype = torch.bfloat16
            else:
                gpu_dtype = torch.float32

            load_kwargs = {
                "torch_dtype": gpu_dtype,
            }

            # safety_checker kwargs only exist on the classic SD pipeline.
            if family == 'sd':
                load_kwargs["safety_checker"] = None
                load_kwargs["requires_safety_checker"] = False

            # Repos that publish half-precision weights do so as the "fp16" variant.
            # Without asking for it diffusers fetches the fp32 files, twice the size
            # (13.9 GB against 6.9 GB for SDXL Turbo), only to cast them down here.
            if gpu_dtype != torch.float32:
                load_kwargs["variant"] = "fp16"

            from huggingface_hub import constants as hf_constants
            hub_cache_dir = Path(hf_constants.HF_HUB_CACHE) / ("models--" + model_id.replace("/", "--"))
            hub_cache_existed = hub_cache_dir.exists()

            logger.info(f"Downloading with {pipeline_class.__name__} (family: {family})")

            def fetch_and_load():
                pipeline_class.download(model_id, **load_kwargs)
                if fetched is not None:
                    fetched.set()
                return pipeline_class.from_pretrained(model_id, **load_kwargs)

            try:
                pipeline = fetch_and_load()
            except ValueError as e:
                # diffusers raises this before fetching any weights when the repo
                # has no fp16 files (Realistic Vision 5.1, epiCRealism).
                if "variant" not in load_kwargs or "variant" not in str(e):
                    raise
                logger.info(f"{model_id} has no fp16 variant; downloading its default weights")
                load_kwargs.pop("variant")
                pipeline = fetch_and_load()

            pipeline.save_pretrained(model_path)

            del pipeline
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

            # Generation loads from model_path, so the hub cache this download filled
            # is a second full copy of the weights. A cache that was there before
            # the install is left alone.
            if not hub_cache_existed and hub_cache_dir.is_dir():
                import shutil
                shutil.rmtree(hub_cache_dir, ignore_errors=True)
                logger.info(f"Removed the hub cache copy of {model_id} ({hub_cache_dir})")

            logger.info(f"Model {model_id} downloaded successfully")
            return True, None

        except Exception as e:
            if "cuda error" in str(e).lower():
                # from_pretrained() fetches every file before it builds the
                # pipeline, and only the build touches the card. Calling this a
                # download failure sends people to their network connection.
                first_line = str(e).strip().splitlines()[0]
                logger.exception(f"{model_id} downloaded, but the GPU failed while it was loaded for saving: {first_line}")
                if is_fatal_cuda_error(e):
                    return False, self._mark_gpu_fault(e, "model install")
                return False, (
                    f"The model's files downloaded, but the graphics card reported an error while they "
                    f"were being loaded ({first_line}). The files are kept, so installing again does not "
                    f"download them twice. If it happens again, restart Guaardvark first."
                )
            logger.exception(f"Failed to download model {model_id}: {e}")
            return False, str(e)

    # 2026-08-04 client box 2048² incident: ZImagePipeline/Krea2Pipeline don't inherit
    # StableDiffusionMixin, so the old pipeline-level hasattr checks for
    # enable_vae_slicing/enable_vae_tiling silently no-opped for EXACTLY the two
    # families allowed to reach 2K — the 2048² latent decoded whole-tensor, OOM'd
    # the card, and the recovery ladder exhausted system RAM until the desktop
    # died. The capability lives one level down on the autoencoder itself
    # (AutoencoderMixin); offline_video_generator.py has always used the
    # vae-level fallback. These helpers try pipeline level first, then vae level.

    def _enable_vae_slicing_any(self) -> None:
        """Enable VAE slicing at whichever level this pipeline exposes it."""
        pipeline = self._pipeline
        self._vae_slicing_enabled = False
        try:
            if hasattr(pipeline, "enable_vae_slicing"):
                pipeline.enable_vae_slicing()
                self._vae_slicing_enabled = True
                logger.info("Enabled VAE slicing (pipeline level)")
            elif hasattr(getattr(pipeline, "vae", None), "enable_slicing"):
                pipeline.vae.enable_slicing()
                self._vae_slicing_enabled = True
                logger.info("Enabled VAE slicing (vae level)")
            else:
                logger.warning("VAE slicing unavailable at either level for this pipeline")
        except Exception as e:
            logger.error(f"Failed to enable VAE slicing: {e}")

    def _set_vae_tiling(self, enabled: bool) -> bool:
        """Enable/disable VAE tiling at whichever level exists. True if applied."""
        pipeline = self._pipeline
        vae = getattr(pipeline, "vae", None)
        try:
            if hasattr(pipeline, "enable_vae_tiling"):
                if enabled:
                    pipeline.enable_vae_tiling()
                elif hasattr(pipeline, "disable_vae_tiling"):
                    pipeline.disable_vae_tiling()
                return True
            if hasattr(vae, "enable_tiling"):
                if enabled:
                    vae.enable_tiling()
                elif hasattr(vae, "disable_tiling"):
                    vae.disable_tiling()
                return True
        except Exception as e:
            logger.error(f"Failed to {'enable' if enabled else 'disable'} VAE tiling: {e}")
            return False
        return False

    def _load_pipeline(self, model_id: str, *, force_sequential: bool = False,
                       allow_download: bool = False) -> bool:
        self._install_needed = None
        if not self.service_available:
            return False
        if self._gpu_fault is not None:
            logger.error(
                "Refusing to load %s: %s", model_id, self.gpu_fault_message()
            )
            return False

        # The last stop for Commercial-safe models: every render loads here.
        blocked = self.commercial_block_reason(self._catalog_key_for(model_id) or "")
        if blocked:
            logger.error("Refusing to load %s: %s", model_id, blocked)
            return False

        # Whatever happens next, the pipeline is no longer waiting idle.
        self._clear_kept()
        try:
            want_sequential = bool(force_sequential or self._force_sequential_offload)
            if (
                self._pipeline
                and self._current_model == model_id
                and (not want_sequential or self._pipeline_offload_mode == "sequential")
            ):
                return True

            if self._pipeline:
                self._unload_pipeline()

            if not self._is_model_downloaded(model_id):
                if not allow_download:
                    self._install_needed = model_id
                    logger.warning("Model %s is not installed; not downloading it from a generate call", model_id)
                    return False
                logger.info(f"Model {model_id} not found locally, downloading...")
                ok, dl_err = self._download_model(model_id)
                if not ok:
                    if dl_err:
                        logger.error(f"Download failed for {model_id}: {dl_err}")
                    return False

            model_path = self._get_model_path(model_id)

            family = self._model_family(model_id)
            if family == 'krea2':
                if Krea2Pipeline is None:
                    logger.error("Krea 2 requested but Krea2Pipeline unavailable (upgrade diffusers >= 0.39)")
                    return False
                pipeline_class = Krea2Pipeline
            elif family == 'zimage':
                pipeline_class = ZImagePipeline
            elif family == 'sana':
                if SanaSprintPipeline is None:
                    logger.error("Sana Sprint requested but SanaSprintPipeline unavailable (upgrade diffusers >= 0.33)")
                    return False
                pipeline_class = SanaSprintPipeline
            elif family == 'sdxl':
                pipeline_class = StableDiffusionXLPipeline
            else:
                pipeline_class = StableDiffusionPipeline
            logger.info(f"Loading model with {pipeline_class.__name__} (family: {family})")

            # Use bf16 on Ada Lovelace+ (SM 8.x), fall back to fp16, then fp32
            if self._device == "cuda":
                if torch.cuda.is_bf16_supported():
                    gpu_dtype = torch.bfloat16
                    logger.info("Using bfloat16 (native Ada Lovelace support)")
                else:
                    gpu_dtype = torch.float16
                    logger.info("Using float16")
            elif self._device == "mps":
                # Metal supports bfloat16 on Apple Silicon; fp32 would double the
                # unified-memory footprint of a ~20GB DiT.
                gpu_dtype = torch.bfloat16
                logger.info("Using bfloat16 (Apple MPS)")
            else:
                gpu_dtype = torch.float32

            load_kwargs = {
                "torch_dtype": gpu_dtype,
            }

            # Sana on a card without native bf16 (Pascal, Turing): the transformer
            # and VAE run in fp32 and only the Gemma encoder in bf16. In fp16 the
            # 1.6B transformer renders black frames (GTX 1080, 2026-10-08). The
            # encoder loads straight to bf16: an fp32 copy first is 10 GB of RAM.
            if (
                family == 'sana'
                and self._device == "cuda"
                and not torch.cuda.is_bf16_supported(including_emulation=False)
            ):
                load_kwargs["torch_dtype"] = {"text_encoder": torch.bfloat16, "default": torch.float32}
                logger.info("sana: float32 transformer/VAE, bfloat16 text encoder (no native bf16)")

            if family == 'sd':
                load_kwargs["safety_checker"] = None
                load_kwargs["requires_safety_checker"] = False

            user_file = self._user_file_entry(model_id)
            if user_file and user_file.get("kind") == "single_file":
                # A merged checkpoint (SD / SDXL): diffusers rebuilds the pipeline
                # from the one file and the base config Install put beside it.
                # Given a folder as config, from_single_file reads configs and
                # tokenizers from it; without one it asks the hub.
                from backend.services.user_image_models import (
                    single_file_config_dir, single_file_config_present,
                )
                checkpoint = model_path / user_file["files"][0]["dst"]
                if not single_file_config_present(self, model_id):
                    self._install_needed = model_id
                    logger.warning(
                        "Base config for %s is not installed; not downloading it from a generate call",
                        model_id,
                    )
                    return False
                config_dir = single_file_config_dir(self, model_id)
                logger.info(f"Loading single-file checkpoint {checkpoint.name} (family: {family})")
                self._pipeline = pipeline_class.from_single_file(
                    str(checkpoint),
                    config=str(config_dir),
                    local_files_only=True,
                    **load_kwargs,
                )
            else:
                self._pipeline = pipeline_class.from_pretrained(
                    model_path,
                    **load_kwargs
                )

            # Flow-matching DiTs ship their own scheduler — don't force DPM (SD/SDXL only).
            # Distilled models (row "distilled") keep theirs too.
            if family not in ('zimage', 'krea2', 'sana') and not self._limits_row(model_id).get("distilled"):
                sched_cfg = self._pipeline.scheduler.config
                # A DEIS config (Realistic Vision 5.1) carries algorithm_type "deis",
                # which DPMSolver rejects with its default final_sigmas_type.
                dpm_kwargs = {}
                if sched_cfg.get("algorithm_type") not in (
                    None, "dpmsolver", "dpmsolver++", "sde-dpmsolver", "sde-dpmsolver++"
                ):
                    dpm_kwargs = {"algorithm_type": "dpmsolver++", "solver_type": "midpoint"}
                self._pipeline.scheduler = DPMSolverMultistepScheduler.from_config(
                    sched_cfg, **dpm_kwargs
                )

            # Z-Image / Krea 2 are flow-matching DiTs too large to sit fully resident
            # on a 16 GB card. Both use sequential (layer-by-layer) offload by default
            # on consumer VRAM (≤18GB) so first-pass inference does not OOM and thrash
            # into a doomed sd-xl fallback. Force sequential still wins when set.
            offload_mode = "full"
            if family in ('zimage', 'krea2') and self._device == "cuda":
                total_gb = self._cuda_total_vram_gb()
                use_sequential = (
                    want_sequential
                    or (total_gb > 0 and total_gb <= self._sequential_at_or_below_gb(family))
                )
                use_group = (
                    not use_sequential
                    and total_gb > 0
                    and total_gb <= self._group_offload_at_or_below_gb(family)
                )
                if use_group:
                    pinned = self._group_offload_pins(family)
                    try:
                        self._pipeline.enable_group_offload(
                            onload_device=torch.device(self._device),
                            offload_type="leaf_level",
                            use_stream=True,
                            low_cpu_mem_usage=not pinned,
                        )
                        offload_mode = "group"
                        logger.info(
                            f"{family}: enabled group offload "
                            f"({'pinned' if pinned else 'low-RAM'}, VRAM={total_gb:.1f}GB)"
                        )
                    except Exception as e:
                        logger.warning(
                            f"{family} group offload unavailable ({e}); "
                            f"falling back to sequential offload"
                        )
                        use_sequential = True
                if use_sequential:
                    try:
                        self._pipeline.enable_sequential_cpu_offload()
                        offload_mode = "sequential"
                        logger.info(
                            f"{family}: enabled sequential CPU offload "
                            f"(VRAM={total_gb:.1f}GB, 16GB-safe path)"
                        )
                    except Exception as e:
                        logger.warning(
                            f"{family} sequential CPU offload unavailable ({e}); "
                            f"trying model offload"
                        )
                        use_sequential = False
                if offload_mode not in ("sequential", "group"):
                    try:
                        self._pipeline.enable_model_cpu_offload()
                        offload_mode = "model"
                        logger.info(f"{family}: enabled model CPU offload (16 GB VRAM safety)")
                    except Exception as e:
                        logger.warning(f"{family} CPU offload unavailable ({e}); loading fully on GPU")
                        self._pipeline = self._pipeline.to(self._device)
                        offload_mode = "full"
            elif family == 'sana' and self._device == "cuda":
                # One component on the card at a time: the Gemma encoder (5.2 GB)
                # and the transformer never sit there together.
                try:
                    self._pipeline.enable_model_cpu_offload()
                    offload_mode = "model"
                    logger.info("sana: enabled model CPU offload")
                except Exception as e:
                    logger.warning(f"sana CPU offload unavailable ({e}); loading fully on GPU")
                    self._pipeline = self._pipeline.to(self._device)
                    offload_mode = "full"
            elif family == 'sdxl' and self._device == "cuda" and self._sdxl_offloads():
                try:
                    self._pipeline.enable_model_cpu_offload()
                    offload_mode = "model"
                    logger.info(
                        f"sdxl: enabled model CPU offload "
                        f"(VRAM={self._cuda_total_vram_gb():.1f}GB is too small to hold it whole)"
                    )
                except Exception as e:
                    logger.warning(f"sdxl CPU offload unavailable ({e}); loading fully on GPU")
                    self._pipeline = self._pipeline.to(self._device)
                    offload_mode = "full"
            else:
                self._pipeline = self._pipeline.to(self._device)
                offload_mode = "full"

            self._pipeline_offload_mode = offload_mode
            # Clear one-shot force after a successful sequential (or attempted) load.
            self._force_sequential_offload = False

            # channels_last speeds full-GPU UNet paths, but calling .to(channels_last)
            # on accelerate-offloaded DiT transformers can materialize weights on GPU
            # and defeat offload — skip for sequential/model offload modes.
            if self._device == "cuda" and offload_mode == "full":
                if hasattr(self._pipeline, 'unet'):
                    self._pipeline.unet = self._pipeline.unet.to(memory_format=torch.channels_last)
                    logger.info("Enabled channels_last (NHWC) memory format for UNet")
                elif hasattr(self._pipeline, 'transformer'):
                    self._pipeline.transformer = self._pipeline.transformer.to(
                        memory_format=torch.channels_last
                    )
                    logger.info("Enabled channels_last (NHWC) memory format for transformer")

            # Attention backend for grouped-query DiTs (2026-08-24 incident).
            #
            # Krea 2 is 48 query heads / 12 KV heads, and its processor forwards the
            # pipeline's text padding mask into SDPA. On torch 2.5.1 flash refuses a
            # mask and the mem-efficient kernel refuses the GQA head mismatch, so the
            # dispatch silently lands on MATH — which materializes the whole
            # [1, heads, S, S] score matrix. At 1024² (S=4609) that is ~3.8GB and
            # survives; at 2048² (S=16897) it is **51.05GB** and the batch dies on
            # denoise step 0, on a card with 10.8GB free. Measured on this box, same
            # shapes: math 51.05GB (OOM) vs cuDNN 794MB vs no-mask flash 499MB.
            #
            # cuDNN attention takes both the mask and the GQA shape, so name it
            # explicitly rather than leaving the choice to a fallback chain that
            # picks the one kernel that cannot do this. Z-Image is 30/30 heads (no
            # GQA) and never hit this; setting the backend is harmless there.
            self._set_attention_backend(getattr(self._pipeline, "transformer", None), family)

            if hasattr(self._pipeline, "enable_attention_slicing"):
                # No-op for DiT transformers (it drives UNet set_attention_slice), but
                # still correct for the SD/SDXL pipelines that share this path.
                self._pipeline.enable_attention_slicing()

            if hasattr(self._pipeline, "enable_xformers_memory_efficient_attention"):
                try:
                    self._pipeline.enable_xformers_memory_efficient_attention()
                    logger.info("Enabled xformers memory efficient attention")
                except Exception as e:
                    if not self._xformers_warned:
                        self._xformers_warned = True
                        logger.info(
                            "xformers memory-efficient attention unavailable "
                            "(using default attention): %s",
                            e,
                        )
                    else:
                        logger.debug("xformers still unavailable: %s", e)

            self._enable_vae_slicing_any()

            # VAE tiling only at high resolutions (>1024px) — avoids quality loss at
            # normal sizes. Availability computed across BOTH levels (see the
            # 2026-08-04 incident note at _enable_vae_slicing_any).
            _vae = getattr(self._pipeline, "vae", None)
            self._vae_tiling_via = (
                "pipeline" if hasattr(self._pipeline, "enable_vae_tiling")
                else "vae" if hasattr(_vae, "enable_tiling")
                else None
            )
            self._vae_tiling_available = self._vae_tiling_via is not None
            if self._vae_tiling_available:
                logger.info(
                    f"VAE tiling available via {self._vae_tiling_via} level "
                    "(will activate for resolutions > 1024px)"
                )
            else:
                logger.error(
                    "VAE tiling NOT available at either level for this pipeline — "
                    ">1MP DiT requests will be refused instead of risking an "
                    "untiled decode"
                )

            # torch.compile(mode='reduce-overhead') uses CUDA graphs which allocate
            # persistent IPC semaphores. When the pipeline is later moved to CPU and
            # torch.cuda.empty_cache() is called, those semaphores leak — leaving the
            # process in a state where Python's interpreter shutdown fires
            # `resource_tracker: leaked semaphore` warnings and the process eventually
            # aborts. This is a known PyTorch issue. Observed killing the backend on
            # 2026-04-11 (PIDs 3047360, 3065470, 3074584).
            #
            # DISABLED BY DEFAULT. Set GUAARDVARK_ENABLE_TORCH_COMPILE=1 to re-enable
            # if/when PyTorch fixes the underlying CUDA graph cleanup bug.
            if (
                os.environ.get("GUAARDVARK_ENABLE_TORCH_COMPILE") == "1"
                and hasattr(torch, 'compile')
                and self._device == "cuda"
                and not self._compile_failed
                and offload_mode == "full"  # compile + offload hooks do not mix well
            ):
                try:
                    if hasattr(self._pipeline, 'unet'):
                        self._compile_unet_orig = self._pipeline.unet
                        self._pipeline.unet = torch.compile(self._pipeline.unet, mode="reduce-overhead")
                        logger.info("Enabled torch.compile(mode='reduce-overhead') for UNet")

                    if hasattr(self._pipeline, 'vae'):
                        self._compile_vae_orig = self._pipeline.vae
                        self._pipeline.vae = torch.compile(self._pipeline.vae, mode="reduce-overhead")
                        logger.info("Enabled torch.compile(mode='reduce-overhead') for VAE")
                except Exception as e:
                    logger.warning(f"Failed to enable torch.compile: {e}")
                    self._compile_unet_orig = None
                    self._compile_vae_orig = None

            self._current_model = model_id
            logger.info(
                f"Pipeline loaded successfully with model {model_id} "
                f"(offload={offload_mode})"
            )
            try:
                from backend.services.gpu_memory_orchestrator import get_orchestrator
                get_orchestrator().mark_model_loaded("sd:pipeline")
            except Exception:
                pass
            return True

        except Exception as e:
            logger.error(f"Failed to load pipeline with model {model_id}: {e}")
            if is_fatal_cuda_error(e):
                self._mark_gpu_fault(e, "pipeline load")
            self._pipeline = None
            self._current_model = None
            self._pipeline_offload_mode = None
            return False

    def _detect_subject_count(self, prompt: str) -> Dict[str, Any]:
        prompt_lower = prompt.lower()

        # Word-boundary matching throughout. The old substring test matched the
        # plural "men" inside "element"/"embellishment", flagging single-person
        # costume prompts as multi-person scenes — which then steered enhancement
        # toward group phrasing and produced multi-character images.
        single_indicators = ['a', 'an', 'one', 'single', 'solo', 'alone', 'lone']
        multiple_indicators = ['two', 'three', 'four', 'multiple', 'several', 'many',
                               'group of', 'couple', 'pair of', 'crowd', 'trio', 'duo']

        has_single = _has_word(prompt_lower, single_indicators)
        has_multiple = _has_word(prompt_lower, multiple_indicators)

        person_plurals = ['men', 'women', 'people', 'workers', 'builders', 'chefs', 'doctors',
                         'teachers', 'children', 'boys', 'girls', 'employees', 'professionals']
        has_plural_subject = _has_word(prompt_lower, person_plurals)

        person_singulars = ['man', 'woman', 'person', 'child', 'boy', 'girl']
        has_and_conjunction = False
        if ' and ' in prompt_lower:
            distinct_singulars = [s for s in person_singulars if _has_word(prompt_lower, [s])]
            if len(distinct_singulars) > 1:
                has_and_conjunction = True

        if has_multiple or has_plural_subject or has_and_conjunction:
            subject_count = "multiple"
        elif has_single:
            subject_count = "single"
        else:
            subject_count = "single"

        return {
            "subject_count": subject_count,
            "is_single_subject": subject_count == "single",
            "is_multiple_subjects": subject_count == "multiple"
        }

    def detect_content_type(self, prompt: str) -> Dict[str, Any]:
        prompt_lower = prompt.lower()

        detection = {
            "has_person": False,
            "has_face": False,
            "has_hands": False,
            "has_action": False,
            "has_interaction": False,
            "has_spatial": False,
            "detected_actions": [],
            "recommended_preset": "general",
            "warnings": [],
            "subject_count_info": {}
        }

        detection["subject_count_info"] = self._detect_subject_count(prompt)

        # Whole words only (see _has_word); every accepted plural is listed.
        person_words = ['man', 'men', 'woman', 'women', 'person', 'persons', 'people',
                        'worker', 'workers', 'builder', 'builders', 'chef', 'chefs',
                        'doctor', 'doctors', 'teacher', 'teachers', 'child', 'children',
                        'boy', 'boys', 'girl', 'girls', 'human', 'humans',
                        'employee', 'employees', 'staff', 'professional', 'professionals',
                        'craftsman', 'craftsmen', 'mechanic', 'mechanics', 'plumber', 'plumbers',
                        'electrician', 'electricians', 'carpenter', 'carpenters',
                        'painter', 'painters',
                        # Compounds the old substring test caught through "man"/"woman".
                        'businessman', 'businessmen', 'businesswoman', 'businesswomen',
                        'fireman', 'firemen', 'policeman', 'policemen',
                        'policewoman', 'policewomen', 'fisherman', 'fishermen',
                        'gentleman', 'gentlemen', 'salesman', 'salesmen',
                        'workman', 'workmen', 'handyman', 'handymen',
                        'repairman', 'repairmen', 'sportsman', 'sportsmen']
        if _has_word(prompt_lower, person_words):
            detection["has_person"] = True

        face_words = ['portrait', 'portraits', 'face', 'faces', 'headshot', 'headshots',
                      'selfie', 'selfies', 'close-up', 'close-ups', 'closeup', 'closeups',
                      'head shot', 'head shots']
        if _has_word(prompt_lower, face_words):
            detection["has_face"] = True

        hand_words = ['hand', 'hands', 'holding', 'grabbing', 'gripping', 'carrying', 'lifting',
                      'pointing', 'touching', 'typing', 'writing', 'drawing', 'using']
        if _has_word(prompt_lower, hand_words):
            detection["has_hands"] = True

        # Whole words only, so 'reading' is not found in 'spreading' nor 'using' in 'focusing'.
        action_map = {
            'building': ['building', 'constructing', 'assembling', 'installing', 'fixing', 'repairing'],
            'working': ['working', 'operating', 'using', 'handling'],
            'cooking': ['cooking', 'baking', 'preparing food', 'chef', 'chefs', 'kitchen', 'kitchens'],
            'driving': ['driving', 'steering', 'riding', 'in car', 'behind wheel'],
            'typing': ['typing', 'at computer', 'at keyboard', 'coding', 'programming'],
            'reading': ['reading', 'studying', 'with book', 'looking at'],
            'sports': ['playing', 'running', 'jumping', 'swimming', 'exercising', 'training', 'jogging',
                       'treadmill', 'treadmills', 'workout', 'workouts'],
            'gardening': ['gardening', 'planting', 'watering', 'pruning', 'mowing']
        }

        for action_type, keywords in action_map.items():
            if _has_word(prompt_lower, keywords):
                detection["has_action"] = True
                detection["detected_actions"].append(action_type)

        interaction_words = ['with', 'using', 'holding', 'beside', 'operating', 'gripping', 'manipulating']
        if detection["has_person"] and _has_word(prompt_lower, interaction_words):
            detection["has_interaction"] = True

        spatial_words = ['next to', 'behind', 'in front of', 'beside', 'between', 'under', 'over',
                        'sitting on', 'standing by', 'leaning against', 'near']
        if _has_word(prompt_lower, spatial_words):
            detection["has_spatial"] = True

        if detection["has_face"] and detection["has_person"]:
            detection["recommended_preset"] = "person_portrait"
        elif detection["has_person"] and 'sports' in detection["detected_actions"]:
            detection["recommended_preset"] = "person_athletic"
        elif detection["has_person"] and detection["has_action"]:
            detection["recommended_preset"] = "person_working"
        elif detection["has_person"]:
            detection["recommended_preset"] = "person_full_body"
        elif _has_word(prompt_lower, ['landscape', 'landscapes', 'scenery', 'nature',
                                      'mountain', 'mountains', 'beach', 'beaches',
                                      'forest', 'forests', 'sunset', 'sunsets',
                                      'sunrise', 'sunrises']):
            detection["recommended_preset"] = "landscape"
        elif _has_word(prompt_lower, ['product', 'products', 'item', 'items', 'object', 'objects',
                                      'merchandise', 'bottle', 'bottles', 'package', 'packages']):
            detection["recommended_preset"] = "product_photo"
        elif _has_word(prompt_lower, ['infographic', 'infographics', 'diagram', 'diagrams',
                                      'chart', 'charts', 'icon', 'icons', 'vector', 'vectors',
                                      'flat']):
            detection["recommended_preset"] = "infographic_preset"

        if detection["has_person"] and detection["has_hands"] and detection["has_action"]:
            detection["warnings"].append("Complex scene with person + hands + action may require multiple attempts")
        if len(detection["detected_actions"]) > 1:
            detection["warnings"].append("Multiple actions detected - simpler prompts often yield better results")

        return detection

    def enhance_prompt_for_quality(self, prompt: str, style: str = "realistic",
                                   content_preset: Optional[str] = None,
                                   auto_enhance: bool = True,
                                   enhance_anatomy: bool = True,
                                   enhance_faces: bool = True,
                                   enhance_hands: bool = True,
                                   family: str = "",
                                   style_only: bool = False) -> Tuple[str, str, Dict[str, Any]]:
        """The prompt and negative a render sends.

        ``style_only`` keeps the positive prompt to the person's words plus the
        chosen style's words (tag families) or style sentence (natural
        families); the negative is built the same either way.
        """
        logger.debug(
            "Image prompt enhancement started "
            f"(prompt_len={len(prompt)}, auto_enhance={auto_enhance})"
        )
        detection = self.detect_content_type(prompt)

        preset_name = content_preset or detection["recommended_preset"]
        preset = self.content_presets.get(preset_name, self.content_presets["general"])
        style_config = self.style_configs.get(style, self.style_configs["realistic"])

        if self._prompt_style(family) == "natural":
            # LLM-encoder families read tag suffixes as scene content (see
            # stills_defaults._FAMILY_DEFAULTS). The person's sentence goes
            # through as written, plus one prose clause for a non-photo style.
            # Negatives are still assembled for callers whose model uses CFG.
            enhanced_prompt = self._natural_style_prompt(prompt, style)
            negative_prompt = ", ".join(
                p for p in (self.base_negative, style_config.get("negative_prompt", ""))
                if p
            )
            detection["preset_used"] = preset_name
            detection["style_used"] = style
            detection["enhancements_applied"] = []
            detection["prompt_style"] = "natural"
            logger.debug(
                "Image prompt enhancement skipped for %s (natural-language encoder); "
                "prompt sent as written", family,
            )
            return enhanced_prompt, negative_prompt, detection

        # (priority, text) — priority decides what survives when a long-context
        # encoder budget forces a re-fit: 0 = subject/coherence guards,
        # 1 = anatomy/scene logic, 2 = preset, 3 = style boilerplate.
        enhancements = []
        negative_parts = []

        enhancements.append((3, style_config.get("positive_suffix", "")))
        enhancements.append((2, preset.get("positive_suffix", "")))

        negative_parts.append(self.base_negative)
        negative_parts.append(style_config.get("negative_prompt", ""))
        negative_parts.append(preset.get("negative_prompt", ""))

        if auto_enhance:
            is_single_subject = detection.get("subject_count_info", {}).get("is_single_subject", True)

            if detection["has_person"] and is_single_subject:
                # Explicit count anchor: long descriptive prompts without one read
                # as lookbook/catalog copy and render several figures (Krea Raw).
                enhancements.append((0, "solo, only one person"))

            if detection["has_person"] and enhance_anatomy:
                enhancements.append((1, "correct human proportions, realistic anatomy, proper body structure"))
                negative_parts.append(self.anatomy_negative)

            if detection["has_face"] and enhance_faces:
                enhancements.append((1, "detailed facial features, symmetrical face, natural expression"))
                negative_parts.append(self.face_negative)

            if detection["has_hands"] and enhance_hands:
                enhancements.append((1, "correctly drawn hands, proper finger count, natural hand position"))
                negative_parts.append(self.hands_negative)

            action_enhancements = {
                'building': ['construction scene', 'realistic work pose', 'focused activity'],
                'working': ['realistic work environment', 'logical positioning', 'professional setting'],
                'cooking': ['kitchen scene', 'realistic cooking pose', 'culinary activity'],
                'driving': ['hands on steering wheel', 'seated in vehicle', 'vehicle interior'],
                'typing': ['fingers on keyboard', 'seated at desk', 'office setting'],
                'reading': ['natural reading pose', 'focused attention'],
                'sports': ['athletic pose', 'dynamic movement', 'active motion'],
                'gardening': ['outdoor setting', 'natural environment', 'gardening activity']
            }

            for action in detection["detected_actions"]:
                if action in action_enhancements:
                    enhancements.extend((1, e) for e in action_enhancements[action])
                    negative_parts.append(f"floating objects, illogical {action}")

            if detection["has_spatial"]:
                enhancements.append((1, "correct spatial relationships, logical positioning, proper depth, consistent perspective"))
                negative_parts.append("wrong perspective, floating objects, incorrect scale, impossible physics")

            if detection["has_interaction"] and not is_single_subject:
                enhancements.append((1, "realistic interaction, natural positioning"))
                negative_parts.append("awkward poses, impossible poses")

            enhancements.append((0, "coherent scene, logical composition, consistent lighting, unified style"))
            negative_parts.append("inconsistent elements, mixed styles, impossible scene, conflicting perspectives")

        unique_enhancements = []
        seen = set()
        for _prio, e in enhancements:
            e_clean = e.strip()
            if e_clean and e_clean.lower() not in seen:
                seen.add(e_clean.lower())
                unique_enhancements.append(e_clean)

        if style_only:
            style_words = (style_config.get("positive_suffix", "") or "").strip()
            enhancements = [(3, style_words)] if style_words else []
            unique_enhancements = [style_words] if style_words else []

        enhanced_prompt = (
            f"{prompt}, {', '.join(unique_enhancements)}" if unique_enhancements else prompt
        )

        # Long-context encoders (Krea2/Z-Image) encode a fixed number of tokens
        # and the tokenizer truncates SILENTLY — on long user prompts the tail
        # that fell off was exactly the coherence/subject guards appended above.
        # Re-fit so the user's prompt always survives intact and suffixes are
        # kept in priority order only while they still fit.
        fam = (family or "").lower()
        if self._prompt_token_limit(fam):
            enhanced_prompt = self._fit_enhancements_to_token_budget(
                prompt, enhancements, enhanced_prompt, fam
            )
        logger.debug(
            f"Image prompt enhancement complete (enhanced_prompt_len={len(enhanced_prompt)})"
        )

        unique_negatives = []
        seen_neg = set()
        for n in negative_parts:
            for part in n.split(', '):
                part_clean = part.strip()
                if part_clean and part_clean.lower() not in seen_neg:
                    seen_neg.add(part_clean.lower())
                    unique_negatives.append(part_clean)

        negative_prompt = ", ".join(unique_negatives)

        detection["preset_used"] = preset_name
        detection["style_used"] = style
        detection["enhancements_applied"] = unique_enhancements

        return enhanced_prompt, negative_prompt, detection

    # One prose clause per style for natural-language encoders. "realistic" adds
    # nothing: Z-Image renders a bare scene as a photograph already (2026-09-07
    # A/B), and "photorealistic, professional photography" pushed it toward a
    # posed catalogue look.
    _NATURAL_STYLE_CLAUSES = {
        "artistic": "painted as a piece of fine art",
        "cartoon": "drawn as a colourful cartoon illustration with clean lines and flat cel shading",
        "sketch": "drawn as a monochrome pencil sketch with visible hand-drawn linework",
        "infographic": "designed as a flat vector infographic with simple geometric shapes and no people",
        "technical": "drawn as a clean technical illustration with precise lines",
    }

    @staticmethod
    def _prompt_style(family: str) -> str:
        try:
            from backend.services.stills_defaults import prompt_style_for_family
            return prompt_style_for_family(family)
        except Exception:
            return "tags"

    def _natural_style_prompt(self, prompt: str, style: str) -> str:
        """User prompt plus at most one prose style clause (natural families)."""
        text = (prompt or "").strip()
        clause = self._NATURAL_STYLE_CLAUSES.get((style or "").lower())
        if not clause or not text:
            return text
        sep = "" if text.endswith((".", "!", "?")) else "."
        return f"{text}{sep} The image is {clause}."

    def _enhance_prompt(self, prompt: str, style: str) -> Tuple[str, str]:
        """Light style packaging only. Prefer generate_image's auto_enhance path for
        full quality stuffing; this helper must NOT re-run auto_enhance=True when the
        caller already chose auto_enhance=False (that was a silent re-enhance bug)."""
        style_config = self.style_configs.get(style, self.style_configs.get("realistic", {}))
        return prompt, style_config.get("negative_prompt", "") or ""

    @staticmethod
    def _prompt_token_limit(family: Optional[str]) -> Optional[int]:
        """Tokens the family's offline pipeline encodes (``max_prompt_tokens`` on
        its registry row); its tokenizer drops anything past it without a
        warning. None for families with no declared cap."""
        from backend.services.prompt_token_budget import max_prompt_tokens
        return max_prompt_tokens(family) if family else None

    def _count_prompt_tokens(self, text: str, family: str = "") -> int:
        """Token count via the loaded pipeline's tokenizer when available;
        conservative prose estimate otherwise."""
        from backend.services.prompt_token_budget import count_prompt_tokens, estimate_prompt_tokens
        tokenizer = getattr(getattr(self, "_pipeline", None), "tokenizer", None)
        if tokenizer is not None:
            try:
                return count_prompt_tokens(family, text, tokenizer)
            except Exception:
                pass
        return estimate_prompt_tokens(text)

    def _fit_enhancements_to_token_budget(
        self,
        prompt: str,
        prioritized_enhancements: List[Tuple[int, str]],
        fused_prompt: str,
        family: str,
    ) -> str:
        """Keep prompt + suffixes within the long-context encoder budget.

        The user's prompt is never trimmed. Suffix phrases are re-added
        greedily in priority order (subject/coherence guards first, style
        boilerplate last) while the total still fits.
        """
        budget = self._prompt_token_limit(family)
        if self._count_prompt_tokens(fused_prompt, family) <= budget:
            return fused_prompt

        if self._count_prompt_tokens(prompt, family) >= budget:
            logger.warning(
                "User prompt alone is at/over the %d-token encoder limit "
                "(%d words) — enhancement suffixes skipped and the prompt tail "
                "will be truncated by the tokenizer. Shorten the prompt to "
                "keep its ending.",
                budget, len(prompt.split()),
            )
            return prompt

        kept: List[str] = []
        seen = set()
        for _prio, entry in sorted(prioritized_enhancements, key=lambda t: t[0]):
            for phrase in entry.split(', '):
                p_clean = phrase.strip()
                if not p_clean or p_clean.lower() in seen:
                    continue
                candidate = f"{prompt}, {', '.join(kept + [p_clean])}"
                if self._count_prompt_tokens(candidate, family) > budget:
                    continue
                seen.add(p_clean.lower())
                kept.append(p_clean)
        logger.info(
            "Enhanced prompt exceeded the %d-token encoder budget — kept %d "
            "suffix phrases (priority order), user prompt intact.",
            budget, len(kept),
        )
        return f"{prompt}, {', '.join(kept)}" if kept else prompt

    def _augment_krea2_raw_negatives(
        self, combined_negative: str, detection: Dict[str, Any]
    ) -> str:
        """Krea 2 Raw (base checkpoint, full CFG so negatives DO apply) reads
        catalog-style prompts as lookbook spreads: split panels, caption text,
        or several figures wearing outfit variants. Anti-collage negatives steer
        it back to one photograph; people-count negatives only when the prompt
        is a single-person scene so group prompts stay groups."""
        anti_collage = (
            "collage, split screen, diptych, triptych, grid layout, "
            "multiple panels, magazine layout, caption text"
        )
        combined_negative = (
            f"{combined_negative}, {anti_collage}" if combined_negative else anti_collage
        )
        subject_info = (detection or {}).get("subject_count_info", {})
        if (detection or {}).get("has_person") and subject_info.get("is_single_subject"):
            combined_negative = (
                f"{combined_negative}, multiple people, clones, "
                "duplicate character, twins"
            )
        return combined_negative

    def _optimize_prompt_for_tokens(
        self, prompt: str, max_tokens: int = 75, family: str = ""
    ) -> str:
        """Soft word-budget trim for short CLIP-era encoders only.

        Classic SD 1.x CLIP is ~77 tokens. Word≈token is a rough proxy used as a
        last-resort soft limit — NOT a hard model contract. Z-Image / Krea2 use
        long T5/LLM text encoders (hundreds of tokens); clipping them to 75 words
        silently deleted the tail of detailed user prompts while Verbatim was ON
        (and even when OFF, after style stuffing pushed useful content past 75).

        Never invents content; only shortens when a family still benefits from it.
        """
        if not prompt:
            return prompt
        fam = (family or "").lower()
        # Long-context text encoders: pass through; the tokenizer handles real limits.
        if fam in ("zimage", "krea2", "sana"):
            return prompt
        # SDXL dual-CLIP still ~77 tokens/encoder, but detailed prompts routinely
        # exceed 75 *words*. Soft-cap higher so tails survive; encoder truncates
        # the true hard limit.
        if fam == "sdxl":
            max_tokens = max(max_tokens, 150)

        words = prompt.split()
        if len(words) <= max_tokens:
            return prompt

        if any(keyword in prompt.lower() for keyword in ['elements:', 'style keywords:', 'negative prompt:']):
            main_desc = prompt.split('\n')[0].strip()
            return main_desc

        # Prefer keeping the user's words; do NOT append quality boilerplate that
        # would displace even more of their content after the cut.
        logger.info(
            "Soft-trimming prompt from %d words to %d (family=%s) — tail may be dropped",
            len(words), max_tokens, fam or "classic",
        )
        return " ".join(words[:max_tokens])

    def get_prompt_templates(self) -> Dict[str, Dict[str, Any]]:
        return {
            "infographic": {
                "template": """{subject}, {style}, {color_palette}, {background}, {elements}, {mood}

Elements: {element_list}

Style Keywords: {style_keywords}

Negative Prompt: {negative_prompt}""",
                "example": {
                    "subject": "flat vector illustration, infographic style",
                    "style": "clean geometric forms, minimal shadows",
                    "color_palette": "muted palette of blues and grays with accent red",
                    "background": "legal courtroom background with courthouse columns",
                    "elements": "scales of justice, legal documents, gavel, judge's bench silhouette, professional briefcase",
                    "mood": "serious tone",
                    "element_list": "gavel, legal documents with seal, scale of justice, professional desk, law books",
                    "style_keywords": "legal services, professional, corporate law, business consultation, justice, legal practice",
                    "negative_prompt": "no photorealism, no people faces, no over-saturation, no glitter or cartoon color, no watermarks"
                }
            },
            "realistic": {
                "template": "{subject}, {quality}, {lighting}, {composition}, {mood}",
                "example": {
                    "subject": "A majestic mountain landscape at sunset",
                    "quality": "photorealistic, high quality, detailed, sharp focus",
                    "lighting": "golden hour lighting, dramatic clouds",
                    "composition": "balanced composition, professional photography",
                    "mood": "peaceful mood, serene atmosphere"
                }
            },
            "technical": {
                "template": "{subject}, {style}, {details}, {composition}",
                "example": {
                    "subject": "technical diagram of a system",
                    "style": "clean lines, precise details, professional diagram",
                    "details": "clear labels, minimal style, technical illustration",
                    "composition": "clear composition, balanced layout"
                }
            }
        }

    def get_quality_presets(self) -> Dict[str, Dict[str, Any]]:
        return {
            "fast": {
                "num_inference_steps": 15,
                "guidance_scale": 7.0,
                "description": "Quick generation, good for testing"
            },
            "standard": {
                "num_inference_steps": 20,
                "guidance_scale": 7.5,
                "description": "Balanced quality and speed"
            },
            "high": {
                "num_inference_steps": 30,
                "guidance_scale": 8.0,
                "description": "High quality, slower generation"
            },
            "professional": {
                "num_inference_steps": 25,
                "guidance_scale": 7.5,
                "description": "Professional quality for final output"
            }
        }

    def _notify_vision_pipeline(self, action: str):
        """Best-effort notification to vision pipeline. Fire and forget."""
        try:
            import requests as req
            from backend.utils.vision_context_utils import vision_pipeline_headers
            req.post("http://localhost:8201/gpu/contention",
                     json={"source": "image_gen", "action": action},
                     headers=vision_pipeline_headers(), timeout=1)
        except Exception:
            pass

    def generate_image(self, request: ImageGenerationRequest) -> ImageGenerationResult:
        start_time = time.time()

        result = ImageGenerationResult(
            success=False,
            prompt_used=request.prompt,
            negative_prompt_used=request.negative_prompt,
            image_size=(request.width, request.height)
        )

        if not self.service_available:
            result.error = "Image generation service not available - missing dependencies"
            return result
        fault = self.gpu_fault_message()
        if fault:
            result.error = fault
            return result
        # Before the GPU session: a render whose asked-for finish cannot run
        # would be thrown away.
        refused = post_process_refusal(request.restore_faces, getattr(request, "remove_background", False))
        if refused:
            result.error = refused
            return result

        with self._generation_lock:
            self._notify_vision_pipeline("start")
            # Central gpu_session for *all* direct calls (chat tool, batch, API, edits via img2img).
            # Provides GPU lease + evict + GlobalLoadGate RAM/swap admission using our real estimates.
            # Reentrant-safe; chat tool may outer-wrap.
            from backend.services.gpu_resource_policy import RenderStopped, gpu_session, raise_if_stopped
            from backend.services.job_operation_gate import GpuBusyError
            from backend.services.job_types import JobKind
            import uuid as _uuid_local
            # Resolve routing before admission so VRAM/RAM estimates match the loaded model.
            if request.model in (None, "", "auto"):
                request.model = self._auto_select_model(request.prompt, request.style)
                if not request.model:
                    result.error = self._no_model_failure()
                    return result
            if (
                self._has_text_intent(request.prompt)
                and "sd-xl" in self.available_models
                and self._is_model_downloaded(self.available_models["sd-xl"])
                and request.model in (None, "", "auto", "sdxl-turbo")
            ):
                if request.model != "sd-xl":
                    logger.info(f"Text intent: routing {request.model} -> sd-xl for crisper type")
                request.model = "sd-xl"

            # FLUX.1-dev is Comfy-only — fail loud so batch routes correctly instead
            # of attempting an HF download of a sentinel "comfy:flux-dev" id.
            if self.is_comfy_only_model(request.model or ""):
                result.error = (
                    f"Model '{request.model}' runs via ComfyUI, not the offline Diffusers "
                    "pipeline. Use the batch FLUX path (or ComfyUIImageGenerator)."
                )
                return result

            model_id = self.available_models.get(request.model)
            if not model_id:
                result.error = (
                    f"Unknown image model '{request.model}'. Available: "
                    + ", ".join(sorted(self.available_models))
                )
                return result
            logger.info(f"Using model: {request.model} -> {model_id}")
            refusal = self.license_refusal(request.model)
            if refusal:
                result.error = refusal
                logger.warning(f"Model {request.model} ({model_id}) refused: {refusal}")
                return result
            if not request.allow_model_download:
                missing = self.missing_model_message(request.model)
                if missing:
                    result.error = missing
                    logger.warning(f"Model {request.model} ({model_id}) refused: {missing}")
                    return result

            # Family-aware max side + area clamp BEFORE the estimates (2026-08-04):
            # admission must see the final W×H now that estimates scale with
            # resolution. (Z-Image/Krea → 2K; Flux not offline.)
            from backend.services.image_resolution_limits import clamp_image_dimensions
            _clamp_family = self._model_family(model_id)
            ow, oh = request.width, request.height
            request.width, request.height, dim_warns = clamp_image_dimensions(
                request.width, request.height, _clamp_family
            )
            for msg in dim_warns:
                logger.warning(msg)
            if (request.width, request.height) != (ow, oh):
                logger.info(
                    "Resolution clamped %sx%s → %sx%s (family=%s)",
                    ow, oh, request.width, request.height, _clamp_family,
                )
            result.image_size = (request.width, request.height)

            refusal = self._control_refusal(request, _clamp_family)
            if refusal:
                result.error = refusal
                return result

            ram_est = self._ram_estimate_gb(request.model, request.width, request.height) \
                + self._control_ram_gb(request.control)
            vram_est = self._vram_estimate_mb(request.model, request.width, request.height)

            _gpu_stack = None
            try:
                _sd_pinned = False
                # 2026-08-04: this session used to be `with ...: pass` — the lease,
                # VRAM fit-check and RAM reservation were acquired and RELEASED
                # before the pipeline load and denoise, so the entire 2048² forward
                # ran with zero coordination held. Hold it for the real work; closed
                # as the LAST step of the finally below. Reentrancy-safe: batch and
                # stills outer sessions make this a pass-through (TLS flag in
                # gpu_resource_policy), so nested paths keep exactly one session.
                from backend.services.gpu_resource_policy import compositor_vram_reserve_mb
                _gpu_stack = contextlib.ExitStack()
                _gpu_stack.enter_context(gpu_session(
                    JobKind.VIDEO_RENDER, f"gen_{_uuid_local.uuid4().hex[:8]}",
                    on_busy="raise", evict_ollama=True, free_comfyui=True,
                    vram_estimate_mb=vram_est, ram_estimate_gb=ram_est,
                    require_fit=True, cross_process=True,
                    vram_reserve_mb=compositor_vram_reserve_mb(),
                    image_model=model_id,
                ))

                family = self._model_family(model_id)

                # Field calibration: reset the CUDA peak counter so the post-run
                # estimate-vs-measured log reflects THIS generation (2026-08-04).
                try:
                    if torch.cuda.is_available():
                        torch.cuda.reset_peak_memory_stats()
                except Exception:
                    pass

                if self._device == "cpu" and torch.cuda.is_available() and self._probe_cuda():
                    self._unload_pipeline(wait=True)  # a pipeline loaded while on CPU stays on CPU

                # 2026-08-04: refuse to run multi-billion-param DiT families on CPU.
                # __init__ silently falls back to CPU when the CUDA kernel probe fails
                # (e.g. a torch wheel without this GPU's sm arch — Blackwell sm_120 on
                # an older build). fp32 CPU inference of a 6B DiT consumes tens of GB
                # of RAM and locks the desktop — identical symptoms to the GPU crash,
                # with only one WARNING line as evidence. Fail loud instead.
                if family in _CARD_ONLY_FAMILIES and self._device not in ("cuda", "mps"):
                    result.error = (
                        f"No CUDA or Apple MPS accelerator available (device="
                        f"{self._device}) — refusing to run {family} on CPU (fp32 CPU "
                        "inference = tens of GB of RAM + desktop lockup). On Apple "
                        "Silicon this means torch.backends.mps.is_available() was "
                        "False; otherwise check that torch.cuda.get_arch_list() "
                        "includes this GPU's architecture (e.g. sm_120 for RTX 5060 Ti)."
                    )
                    result.generation_time = time.time() - start_time
                    return result

                # Family-appropriate sampling. Batch UI often validates against the
                # *requested* model (e.g. zimage-turbo → steps=9, guidance=0.0). If
                # we later land on SDXL (auto-router, load fallback, text reroute),
                # those turbo params produce soft/painterly "artwork" instead of photos.
                # Turbo/DiT: soft-clamp only so quality presets/sliders are not placebo.
                # SDXL: hard correct (black-image / turbo-leftover hazards).
                if family in ('krea2', 'zimage') or self._limits_row(request.model).get("distilled"):
                    self._soft_clamp_family_sampling(request, family)
                elif family == 'sdxl':
                    if request.guidance_scale > 9.0:
                        logger.warning(
                            f"Guidance scale {request.guidance_scale} is too high for SDXL "
                            f"(causes black images). Auto-correcting to 7.5"
                        )
                    elif request.guidance_scale < 4.0:
                        logger.warning(
                            f"Guidance scale {request.guidance_scale} is too low for SDXL. "
                            f"Auto-correcting to 6.0"
                        )
                    elif request.num_inference_steps < 20:
                        logger.warning(
                            f"Steps {request.num_inference_steps} too low for SDXL "
                            f"(turbo leftovers). Auto-correcting to 25"
                        )
                    self._apply_family_sampling(request, family)
                elif request.guidance_scale > 20.0:
                    logger.warning(f"Guidance scale {request.guidance_scale} is extremely high. Capping at 15.0")
                    request.guidance_scale = 15.0

                # (Resolution clamp moved ABOVE the estimates — 2026-08-04.)

                # A stop while the GPU was being claimed ends here, before any
                # eviction or load.
                raise_if_stopped(request.should_stop, "before the model loaded")

                # Make room BEFORE loading — family-aware estimate + Ollama eviction
                # when the card is too full. Runs after ALL model rerouting so the
                # estimate matches the model we actually load.
                self._ensure_vram_for_pipeline(model_id, request.width, request.height)

                if not self._load_pipeline(model_id, allow_download=request.allow_model_download):
                    # No substitution. This used to silently swap in SD 1.5 and carry
                    # on, which returned a plausible-looking image from a completely
                    # different (and much older) model — the user then blamed the model
                    # they picked. Report why it failed instead.
                    result.error = self._load_failure_reason(request.model, model_id)
                    logger.error(
                        f"Model {request.model} ({model_id}) failed to load: {result.error}"
                    )
                    return result

                # A load takes seconds to tens of seconds; a stop during it ends here.
                raise_if_stopped(request.should_stop, "after the model loaded")

                # Pin sd:pipeline for the duration of this forward so idle eviction
                # cannot null scheduler mid-denoise (300s default timeout).
                try:
                    from backend.services.gpu_memory_orchestrator import get_orchestrator
                    get_orchestrator().begin_use("sd:pipeline")
                    _sd_pinned = True
                except Exception:
                    _sd_pinned = False

                # Best-effort VRAM hygiene after successful load for this job.
                # Helps the chat LLM reload faster on the next turn.
                try:
                    if torch.cuda.is_available():
                        torch.cuda.synchronize()
                        torch.cuda.empty_cache()
                except Exception:
                    pass

                # Verbatim Prompts (Settings → Generation): user's EXACT text to the
                # model. Previously this only gated media_director.enhance_prompts —
                # offline_image_generator still stuffed style/anatomy suffixes AND
                # hard-clipped to 75 words, so the toggle was effectively placebo.
                try:
                    from backend.services.media_director import verbatim_prompts_enabled
                    verbatim = bool(verbatim_prompts_enabled())
                except Exception:
                    verbatim = False

                text_mode = self._has_text_intent(request.prompt)
                if verbatim:
                    enhanced_prompt = request.prompt
                    style_negative = ""
                    detection = {}
                    logger.info(
                        "verbatim prompts ON — using user prompt as-is "
                        "(no style stuffing, no word-budget clip; len=%d chars)",
                        len(enhanced_prompt or ""),
                    )
                elif text_mode:
                    # Legible type needs a larger canvas than the SD-era 512
                    # placeholder; a size the caller chose is kept (_text_canvas).
                    text_w, text_h = self._text_canvas(request.width, request.height, family)
                    if (text_w, text_h) != (request.width, request.height):
                        logger.info(
                            f"Text intent: enlarging canvas {request.width}x{request.height} -> {text_w}x{text_h} for legible type"
                        )
                        request.width = text_w
                        request.height = text_h
                        result.image_size = (request.width, request.height)
                    style_config = self.style_configs.get(
                        request.style, self.style_configs.get("realistic", {})
                    )
                    style_negative = style_config.get("negative_prompt", "") or ""
                    enhanced_prompt = request.prompt
                    if not request.auto_enhance:
                        pass
                    elif self._prompt_style(family) == "natural":
                        enhanced_prompt = self._natural_style_prompt(request.prompt, request.style)
                    elif request.style == "realistic":
                        light_real = "photorealistic, professional photography, natural lighting, sharp focus"
                        if light_real.lower() not in enhanced_prompt.lower():
                            enhanced_prompt = f"{enhanced_prompt}, {light_real}"
                    detection = self.detect_content_type(request.prompt)
                    logger.info(
                        "Text-rendering intent detected — preserving spelling; "
                        f"still applying style={request.style!r} negatives"
                    )
                elif request.auto_enhance:
                    enhanced_prompt, style_negative, detection = self.enhance_prompt_for_quality(
                        prompt=request.prompt,
                        style=request.style,
                        content_preset=request.content_preset,
                        auto_enhance=True,
                        enhance_anatomy=request.enhance_anatomy,
                        enhance_faces=request.enhance_faces,
                        enhance_hands=request.enhance_hands,
                        family=family,
                        style_only=request.enhance_mode != "offline",
                    )
                    logger.info(
                        "Prompt words (%s): content type %s, %d phrase(s) added",
                        request.enhance_mode, detection.get('recommended_preset'),
                        len(detection.get('enhancements_applied', [])),
                    )
                else:
                    # auto_enhance=False: keep the user's positive prompt intact.
                    # Only attach style negatives (no positive suffix stuffing).
                    enhanced_prompt, style_negative = self._enhance_prompt(
                        request.prompt, request.style
                    )
                    detection = {}

                # Don't token-trim in text mode or verbatim — user tails must survive.
                # Family-aware: zimage/krea2 never word-clip; sdxl soft 150; classic 75.
                if not text_mode and not verbatim:
                    enhanced_prompt = self._optimize_prompt_for_tokens(
                        enhanced_prompt, family=family
                    )

                combined_negative = request.negative_prompt
                if style_negative:
                    combined_negative = f"{combined_negative}, {style_negative}" if combined_negative else style_negative

                # Verbatim mode is exempt: negatives stay exactly as the user set them.
                if (
                    not verbatim
                    and family == "krea2"
                    and self._krea2_variant(request.model or "") == "raw"
                ):
                    combined_negative = self._augment_krea2_raw_negatives(
                        combined_negative, detection
                    )

                generator = None
                if request.seed is not None:
                    generator = self._seed_generator(request.seed)
                    result.seed_used = request.seed
                else:
                    seed = torch.randint(0, 2**32, (1,)).item()
                    generator = self._seed_generator(seed)
                    result.seed_used = seed

                logger.debug(
                    f"Final image prompt lengths: positive={len(enhanced_prompt)}, "
                    f"negative={len(combined_negative)}"
                )
                logger.info(f"Generating image: {enhanced_prompt[:100]}...")

                # LoRAs (Z-Image, Krea 2): load before forward, unload after so the
                # next request cannot leak identity adapters across subjects.
                lora_paths = list(getattr(request, "loras", None) or [])
                lora_scale = float(getattr(request, "lora_scale", 1.0) or 1.0)
                lora_scales = dict(getattr(request, "lora_scales", None) or {})
                if lora_paths:
                    self._apply_loras(family, lora_paths, lora_scale, lora_scales)

                # Dynamic VAE tiling: only at high res to preserve quality at normal
                # sizes. _set_vae_tiling handles pipeline- and vae-level APIs (the old
                # pipeline-only call silently no-opped for ZImage/Krea2 — 2026-08-04
                # client box 2048² desktop crash).
                _wants_tiling = request.width > 1024 or request.height > 1024
                _tiling_applied = self._set_vae_tiling(_wants_tiling)
                if _wants_tiling and _tiling_applied:
                    logger.info(
                        f"VAE tiling enabled ({request.width}x{request.height} > 1024px) "
                        f"via {getattr(self, '_vae_tiling_via', 'unknown')} level"
                    )
                # Hard gate: succeed tiled or fail cleanly. A >1MP DiT decode without
                # tiling is exactly the allocation that killed the client box's desktop; if a
                # future diffusers bump changes the API again, refuse rather than risk it.
                if (
                    not _tiling_applied
                    and family in ('zimage', 'krea2')
                    and request.width * request.height > 1024 * 1024
                ):
                    result.error = (
                        f"{request.width}x{request.height} with {family} requires VAE "
                        "tiling, which is unavailable on this pipeline build. Refusing "
                        "the untiled decode (it exhausts GPU+system memory). Retry at "
                        "≤1024×1024 or update diffusers."
                    )
                    result.generation_time = time.time() - start_time
                    return result

                # Same shape of gate for the DENOISE side. The tiling gate above only
                # covers the VAE decode; the 2026-08-24 OOM was on denoise step 0.
                # A grouped-query DiT whose attention lands on the math kernel
                # materializes [1, heads, S, S]: at 2048² that is 51GB, which no
                # amount of VRAM reclaim can serve. Refuse honestly instead of
                # burning a full model load per prompt to reach the same OOM.
                if (
                    request.width * request.height > 1024 * 1024
                    and self._uses_grouped_query_attention()
                    and not getattr(self, "_attention_backend_active", None)
                ):
                    result.error = (
                        f"{request.width}x{request.height} with {family} needs a "
                        "mask-capable memory-efficient attention backend "
                        "(cuDNN/efficient/flash); none could be set on this build, so "
                        "attention would fall back to the quadratic math kernel "
                        "(~51GB at 2048²). Refusing rather than OOMing. Retry at "
                        "≤1024×1024 or update torch/diffusers."
                    )
                    result.generation_time = time.time() - start_time
                    return result

                # Mid-denoise RAM floor (2026-08-04): admission can't guard a
                # minutes-long forward; the watchdog aborts per-step on breach.
                # The same callback ends the forward when the caller stops.
                _watchdog = self._denoise_callback(request.should_stop, request.num_inference_steps)
                _watchdog_kwargs = (
                    {"callback_on_step_end": _watchdog} if _watchdog else {}
                )

                def _call_pipeline(pos_prompt: str, neg_prompt: Optional[str]):
                    """Single forward; raises on OOM / compile failure for recovery."""
                    with _cudnn_benchmark_off():
                        return _forward(pos_prompt, neg_prompt)

                def _forward(pos_prompt: str, neg_prompt: Optional[str]):
                    if family == 'sana':
                        # No negative prompt; dtypes were set at load, so no autocast.
                        # The pipeline's intermediate timestep is valid at 2 steps only.
                        sana_kwargs = (
                            {} if request.num_inference_steps == 2
                            else {"intermediate_timesteps": None}
                        )
                        return self._pipeline(
                            prompt=pos_prompt,
                            width=request.width,
                            height=request.height,
                            num_inference_steps=request.num_inference_steps,
                            guidance_scale=request.guidance_scale,
                            generator=generator,
                            **sana_kwargs,
                            **_watchdog_kwargs,
                        )
                    if family in ('zimage', 'krea2'):
                        self._ensure_flow_scheduler(family)
                        pipe, control_kwargs = self._pipeline, {}
                        if request.control:
                            from backend.services.picture_guide import fit_guide
                            pipe = self._control_pipeline()
                            with Image.open(request.control["guide"]) as guide:
                                control_kwargs = {
                                    "control_image": fit_guide(
                                        guide, request.width, request.height, request.control["kind"]),
                                    "controlnet_conditioning_scale": float(request.control["strength"]),
                                }
                        try:
                            return pipe(
                                prompt=pos_prompt,
                                negative_prompt=neg_prompt,
                                width=request.width,
                                height=request.height,
                                num_inference_steps=request.num_inference_steps,
                                guidance_scale=request.guidance_scale,
                                generator=generator,
                                max_sequence_length=self._prompt_token_limit(family),
                                **control_kwargs,
                                **_watchdog_kwargs,
                            )
                        finally:
                            # Model offload belongs to the loaded pipeline, so only it
                            # can take the transformer and VAE off the card again.
                            if pipe is not self._pipeline and self._pipeline_offload_mode == "model":
                                self._pipeline.maybe_free_model_hooks()
                    if self._device == "cuda":
                        # Match autocast dtype to the LOADED model dtype. The model is
                        # loaded in bf16 on Ada+ (see _load_pipeline), but autocast's
                        # CUDA default is fp16 — which overflows SDXL's VAE to NaN and
                        # yields a pure-black image. bf16 has fp32-range exponents, so
                        # this keeps SDXL/SD output correct.
                        _ac_dtype = (
                            torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
                        )
                        with torch.autocast("cuda", dtype=_ac_dtype):
                            return self._pipeline(
                                prompt=pos_prompt,
                                negative_prompt=neg_prompt,
                                width=request.width,
                                height=request.height,
                                num_inference_steps=request.num_inference_steps,
                                guidance_scale=request.guidance_scale,
                                generator=generator,
                                **_watchdog_kwargs,
                            )
                    return self._pipeline(
                        prompt=pos_prompt,
                        negative_prompt=neg_prompt,
                        width=request.width,
                        height=request.height,
                        num_inference_steps=request.num_inference_steps,
                        guidance_scale=request.guidance_scale,
                        generator=generator,
                        **_watchdog_kwargs,
                    )

                if family in ('zimage', 'krea2'):
                    neg = (
                        None
                        if self._skip_negative_prompt(
                            family, request.model or "", request.guidance_scale
                        )
                        else combined_negative
                    )
                else:
                    neg = combined_negative

                try:
                    output = _call_pipeline(enhanced_prompt, neg)
                except RamWatchdogAbort as ram_err:
                    # System-RAM floor breached mid-denoise: fail THIS item
                    # cleanly and never enter the OOM ladder — reloading
                    # pipelines while the box is out of RAM deepens the exact
                    # hole we're escaping (2026-08-04).
                    _detach_exception(ram_err)
                    import gc as _gc_ram
                    _gc_ram.collect()
                    self._unload_pipeline()
                    result.error = str(ram_err)
                    result.generation_time = time.time() - start_time
                    return result
                except (AssertionError, RuntimeError, torch.cuda.OutOfMemoryError) as infer_err:
                    if is_fatal_cuda_error(infer_err):
                        # Dead context: no retry, no offload ladder, no unload —
                        # every one of those is another CUDA call that fails.
                        result.error = self._mark_gpu_fault(infer_err, "inference")
                        result.generation_time = time.time() - start_time
                        return result
                    # torch.compile recovery (SD/SDXL full-GPU path)
                    is_compile_failure = (
                        (isinstance(infer_err, AssertionError) and not str(infer_err))
                        or any(kw in str(infer_err).lower() for kw in
                               ('triton', 'dynamo', 'inductor', 'cuda graph', 'torch.compile'))
                    )
                    has_compiled_modules = (
                        self._compile_unet_orig is not None or self._compile_vae_orig is not None
                    )
                    if (
                        is_compile_failure
                        and has_compiled_modules
                        and not self._compile_failed
                        and not self._is_cuda_oom(infer_err)
                    ):
                        logger.warning(
                            f"torch.compile first-pass failure "
                            f"({type(infer_err).__name__}: {infer_err or 'no message'}) "
                            f"— stripping compiled wrappers and retrying in eager mode"
                        )
                        if self._compile_unet_orig is not None:
                            self._pipeline.unet = self._compile_unet_orig
                        if self._compile_vae_orig is not None:
                            self._pipeline.vae = self._compile_vae_orig
                        self._compile_failed = True
                        output = _call_pipeline(enhanced_prompt, neg)
                    elif self._is_cuda_oom(infer_err):
                        # 2026-07-11: krea2 model-offload still peaked ~14.3GB on 16GB.
                        # Recover in-process: sequential offload same model, then
                        # lighter catalog fallback. Avoid recursive generate_image
                        # (generation lock is non-reentrant).
                        failed_label = request.model
                        prior_offload = self._pipeline_offload_mode
                        logger.error(
                            f"CUDA OOM during inference with {failed_label} "
                            f"(offload={prior_offload}): {infer_err}"
                        )
                        # Detach the traceback BEFORE unloading — otherwise the
                        # failed forward's frames pin the pipeline and the unload
                        # below frees ~nothing (see _detach_exception docstring).
                        oom_summary = f"{type(infer_err).__name__}: {infer_err}"
                        _detach_exception(infer_err)
                        import gc as _gc
                        _gc.collect()
                        try:
                            if torch.cuda.is_available():
                                torch.cuda.empty_cache()
                        except Exception:
                            pass
                        self._unload_pipeline()
                        # Set when evicting Ollama is what freed the card: the
                        # chat model, not this render, was short of room.
                        evicted_chat = False
                        try:
                            if torch.cuda.is_available():
                                free_b, _ = torch.cuda.mem_get_info()
                                free_mb = free_b // (1024 * 1024)
                                if free_mb < 4000:
                                    # The usual other tenant is the chat model,
                                    # loaded mid-job by a prompt rewrite or a
                                    # chat turn; it reloads on its next request.
                                    from backend.services.gpu_resource_policy import evict_ollama_models
                                    if evict_ollama_models():
                                        free_mb = torch.cuda.mem_get_info()[0] // (1024 * 1024)
                                        evicted_chat = free_mb >= 4000
                                        logger.warning(
                                            "After OOM unload and Ollama eviction %sMB free", free_mb
                                        )
                                if free_mb < 4000:
                                    logger.error(
                                        "After OOM unload only %sMB free — refusing "
                                        "sequential/fallback thrash (wait for GPU or free other jobs)",
                                        free_mb,
                                    )
                                    raise RuntimeError(
                                        f"GPU still only {free_mb}MB free after OOM unload. "
                                        f"Wait for other jobs or free VRAM, then retry."
                                    ) from infer_err
                        except RuntimeError:
                            raise
                        except Exception:
                            pass

                        output = None
                        # Attempt 0: the card was full of the chat model. Reload the
                        # same model the same way and retry once, keeping the seed.
                        if evicted_chat:
                            try:
                                self._ensure_vram_for_pipeline(model_id, request.width, request.height)
                                if self._load_pipeline(model_id, force_sequential=(prior_offload == "sequential"),
                                                       allow_download=request.allow_model_download):
                                    if lora_paths:
                                        # The reload dropped them; without this the
                                        # retry renders the bare model as a success.
                                        self._apply_loras(family, lora_paths, lora_scale, lora_scales)
                                    if request.seed is not None:
                                        generator = self._seed_generator(request.seed)
                                    else:
                                        seed = result.seed_used or torch.randint(0, 2**32, (1,)).item()
                                        generator = self._seed_generator(seed)
                                        result.seed_used = seed
                                    output = _call_pipeline(enhanced_prompt, neg)
                                    logger.info(
                                        f"{failed_label} retry succeeded after evicting Ollama"
                                    )
                            except Exception as retry_err:
                                if is_fatal_cuda_error(retry_err):
                                    raise
                                if not (self._is_cuda_oom(retry_err) or isinstance(retry_err, RuntimeError)):
                                    raise
                                logger.warning(
                                    f"Retry after evicting Ollama failed for {failed_label}: {retry_err}"
                                )
                                _detach_exception(retry_err)
                                _gc.collect()
                                self._unload_pipeline()
                                try:
                                    if torch.cuda.is_available():
                                        torch.cuda.empty_cache()
                                except Exception:
                                    pass
                                output = None

                        # Large-canvas OOM: reload ladder DISABLED by design
                        # (2026-08-04). With tiling active, a >1MP OOM means genuinely
                        # insufficient memory — a sequential reload retries the same
                        # doomed forward with a second ~24GB host-resident pipeline,
                        # and the old ladder stacked three of them until the desktop
                        # died. Fail the item loudly instead.
                        if output is None and request.width * request.height > 1024 * 1024:
                            result.error = (
                                f"CUDA out of memory at {request.width}x{request.height} "
                                f"with {failed_label} ({oom_summary}). Large-canvas OOM "
                                "retry is disabled by design — retry at ≤1024×1024 or "
                                "pick a lighter model."
                            )
                            result.generation_time = time.time() - start_time
                            return result

                        # Attempt 1: same model with sequential offload if not already.
                        if output is None and family in ('krea2', 'zimage') and prior_offload != "sequential":
                            logger.warning(
                                f"{family} OOM → retrying with sequential CPU offload"
                            )
                            self._force_sequential_offload = True
                            try:
                                self._ensure_vram_for_pipeline(model_id, request.width, request.height)
                            except RuntimeError as admit_err:
                                raise RuntimeError(
                                    f"GPU busy after OOM — cannot reload: {admit_err}"
                                ) from infer_err
                            if self._load_pipeline(model_id, force_sequential=True,
                                                   allow_download=request.allow_model_download):
                                try:
                                    if lora_paths:
                                        self._apply_loras(family, lora_paths, lora_scale, lora_scales)
                                    # Rebuild generator after OOM (device state may be dirty)
                                    if request.seed is not None:
                                        generator = self._seed_generator(
                                            request.seed
                                        )
                                    else:
                                        seed = result.seed_used or torch.randint(0, 2**32, (1,)).item()
                                        generator = self._seed_generator(seed)
                                        result.seed_used = seed
                                    output = _call_pipeline(enhanced_prompt, neg)
                                    logger.info(
                                        f"{family} sequential offload retry succeeded after OOM"
                                    )
                                except Exception as seq_err:
                                    if self._is_cuda_oom(seq_err):
                                        logger.warning(
                                            f"Sequential offload still OOM for {failed_label}: {seq_err}"
                                        )
                                        # Same traceback-pinning hazard as the outer
                                        # handler — detach before unloading.
                                        _detach_exception(seq_err)
                                        _gc.collect()
                                        self._unload_pipeline()
                                        try:
                                            if torch.cuda.is_available():
                                                torch.cuda.empty_cache()
                                        except Exception:
                                            pass
                                    else:
                                        raise

                        # Attempt 2: lighter model fallback. A LoRA fits one family,
                        # so a LoRA render fails here rather than return an image
                        # from another model without it.
                        if output is None:
                            fb_key = self._oom_fallback_catalog_key(failed_label)
                            if not fb_key:
                                raise infer_err
                            if lora_paths:
                                raise RuntimeError(
                                    f"CUDA out of memory with {failed_label} and its LoRA "
                                    f"({oom_summary}). Not falling back to '{fb_key}', which "
                                    "cannot use the LoRA. Free GPU memory or render smaller, "
                                    "then retry."
                                ) from infer_err
                            if request.control:
                                raise RuntimeError(
                                    f"CUDA out of memory with {failed_label} following a picture "
                                    f"({oom_summary}). Not falling back to '{fb_key}', which cannot "
                                    "follow one. Free GPU memory or render smaller, then retry."
                                ) from infer_err
                            logger.warning(
                                f"{failed_label} OOM → falling back to '{fb_key}'"
                            )
                            _gc.collect()
                            request.model = fb_key
                            model_id = self.available_models.get(fb_key)
                            if not model_id:
                                raise infer_err
                            family = self._model_family(model_id)
                            self._apply_family_sampling(request, family)
                            if family in ('zimage', 'krea2'):
                                neg = (
                                    None
                                    if self._skip_negative_prompt(
                                        family, request.model or "", request.guidance_scale
                                    )
                                    else combined_negative
                                )
                            else:
                                neg = combined_negative
                            from backend.services.image_resolution_limits import clamp_image_dimensions
                            request.width, request.height, _ = clamp_image_dimensions(
                                request.width, request.height, family
                            )
                            result.image_size = (request.width, request.height)
                            try:
                                self._ensure_vram_for_pipeline(model_id, request.width, request.height)
                            except RuntimeError as admit_err:
                                raise RuntimeError(
                                    f"GPU busy — cannot load OOM fallback '{fb_key}': {admit_err}"
                                ) from infer_err
                            if not self._load_pipeline(model_id):
                                raise RuntimeError(
                                    f"OOM fallback model '{fb_key}' failed to load"
                                ) from infer_err
                            if request.seed is not None:
                                generator = self._seed_generator(
                                    request.seed
                                )
                            else:
                                seed = result.seed_used or torch.randint(0, 2**32, (1,)).item()
                                generator = self._seed_generator(seed)
                                result.seed_used = seed
                            output = _call_pipeline(enhanced_prompt, neg)
                            logger.info(f"OOM fallback to '{fb_key}' succeeded")
                    else:
                        raise


                image = output.images[0]
                if image is None:
                    result.error = "Pipeline returned no image"
                    result.generation_time = time.time() - start_time
                    return result

                image_id = str(uuid.uuid4())
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                filename = f"generated_{timestamp}_{image_id}.png"
                image_path = self.cache_dir / filename

                image.save(image_path, "PNG")

                # Faces are restored only when the prompt has a person in it.
                wants_faces = bool(request.restore_faces and detection
                                   and (detection.get("has_person") or detection.get("has_face")))
                wants_cut_out = bool(getattr(request, "remove_background", False))
                face_restoration_metadata = None
                if wants_faces or wants_cut_out:
                    try:
                        image, face_restoration_metadata = apply_post_process(
                            image, restore_faces=wants_faces,
                            face_restoration_weight=request.face_restoration_weight,
                            remove_background=wants_cut_out)
                    except PostProcessFailed:
                        # The picture as rendered stays on disk for the caller.
                        result.image_path = str(image_path)
                        raise
                    image.save(image_path, "PNG")

                result.success = True
                result.image_path = str(image_path)
                result.prompt_used = enhanced_prompt

                # Extra hygiene: release what we can so the chat LLM can reload promptly.
                try:
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                        torch.cuda.synchronize()
                except Exception:
                    pass
                result.negative_prompt_used = combined_negative
                result.model_used = self._current_model
                result.generation_time = time.time() - start_time
                result.metadata = {
                    "steps": request.num_inference_steps,
                    "guidance_scale": request.guidance_scale,
                    "style": request.style,
                    "device": self._device,
                    "auto_enhance": request.auto_enhance,
                    "content_preset": detection.get("preset_used") if detection else None,
                    "content_detection": {
                        "has_person": detection.get("has_person"),
                        "has_face": detection.get("has_face"),
                        "has_hands": detection.get("has_hands"),
                        "has_action": detection.get("has_action"),
                        "detected_actions": detection.get("detected_actions", [])
                    } if detection else None,
                    "face_restoration": face_restoration_metadata
                }

                logger.info(f"Image generated successfully in {result.generation_time:.2f}s: {image_path}")
                # Estimate-vs-measured (2026-08-04): accumulates field data for
                # slope calibration across the install base.
                try:
                    if torch.cuda.is_available():
                        _peak_mb = torch.cuda.max_memory_allocated() // (1024 * 1024)
                        logger.info(
                            f"VRAM estimate vs measured: est {vram_est}MB, peak "
                            f"{_peak_mb}MB ({request.width}x{request.height}, "
                            f"offload={self._pipeline_offload_mode})"
                        )
                        record_pipeline_vram(_peak_mb)
                except Exception:
                    pass

            except RenderStopped as stopped:
                # The finally below unloads the pipeline and releases the GPU
                # session; detach first so the forward's frames do not pin it.
                logger.info("Image generation %s", stopped)
                _detach_exception(stopped)
                result.error = "Stopped before the image finished; nothing was saved."
                result.metadata = {"stopped": True}
                result.generation_time = time.time() - start_time
            except PostProcessFailed as e:
                logger.error("Image rendered, then %s", e)
                result.error = f"{e} The picture without it is at {result.image_path}."
                result.generation_time = time.time() - start_time
            except GpuBusyError as e:
                # Refused before a model loaded; the kind goes with the reason, so
                # the batch and the chat name the step that helps.
                from backend.services.job_operation_gate import classify_render_exception
                from backend.services.job_types import RenderFailure
                logger.warning("Image generation refused: %s", e)
                result.error = RenderFailure(classify_render_exception(e), str(e))
                result.generation_time = time.time() - start_time
            except Exception as e:
                logger.error(f"Image generation failed: {type(e).__name__}: {e}", exc_info=True)
                if is_fatal_cuda_error(e):
                    result.error = self._mark_gpu_fault(e, "generation")
                else:
                    error_msg = str(e) or f"{type(e).__name__} (no message)"
                    result.error = f"Generation failed: {error_msg}"
                result.generation_time = time.time() - start_time
            finally:
                # Always drop character LoRAs so keep_pipeline_loaded cannot leak identity.
                try:
                    self._unload_loras()
                except Exception:
                    pass
                if _sd_pinned:
                    try:
                        from backend.services.gpu_memory_orchestrator import get_orchestrator
                        get_orchestrator().end_use("sd:pipeline")
                    except Exception:
                        pass
                self._notify_vision_pipeline("stop")
                if not getattr(request, "keep_pipeline_loaded", False):
                    # Immediately free VRAM — don't wait for the 300s idle timer.
                    # The LLM needs the GPU back for the next chat turn.
                    # Still under _generation_lock, so no new booking can be hit.
                    if self._unload_pipeline():
                        forget_pipeline_slot()
                # Release the gpu_session LAST — after LoRA/pipeline teardown — so
                # the lease and gate cover the whole unit of work (2026-08-04).
                # Guarded own try/except: a close failure must not mask the result.
                if _gpu_stack is not None:
                    try:
                        _gpu_stack.close()
                    except Exception as close_err:
                        logger.warning(f"gpu_session close failed (non-fatal): {close_err}")

        return result

    def _apply_loras(self, family: str, lora_paths: List[str], scale: float = 1.0,
                     scales: Optional[Dict[str, float]] = None) -> None:
        """Load LoRA weights onto the resident Z-Image or Krea 2 pipeline, each
        at ``scales[path]`` when it has an entry there, else at ``scale``.

        Anticipated fails:
          - LoRA for another family → raise (caller must route by sidecar)
          - missing file → skip with warning
          - pipeline without load_lora_weights → raise
          - a file the loader accepts but places nowhere → raise
        """
        self._unload_loras()
        if not lora_paths or self._pipeline is None:
            return
        if family not in ("zimage", "krea2"):
            # SDXL/Flux LoRAs stay on the Comfy path.
            raise RuntimeError(
                f"Offline LoRA apply is only implemented for Z-Image and Krea 2 "
                f"(got family={family}). SDXL/FLUX LoRAs must use ComfyUI."
            )
        label = "Krea 2" if family == "krea2" else "Z-Image"
        if not hasattr(self._pipeline, "load_lora_weights"):
            raise RuntimeError("Loaded pipeline cannot load_lora_weights (upgrade diffusers)")

        adapters: List[str] = []
        weights = []
        try:
            self._load_lora_stack(family, label, lora_paths, scale, adapters, weights, scales)
        except BaseException:
            # A later file failing must not leave the earlier ones (or part of
            # the failing one) on the resident pipeline, untracked.
            self._discard_failed_loras(adapters)
            raise

        if not adapters:
            raise RuntimeError("No valid LoRA files to load")
        try:
            if hasattr(self._pipeline, "set_adapters"):
                self._pipeline.set_adapters(adapters, adapter_weights=weights)
        except Exception as e:
            logger.warning("set_adapters failed (%s); adapters loaded with default scale", e)
        self._loaded_lora_adapters = adapters
        logger.info("Applied %d %s LoRA(s) scale=%.2f", len(adapters), label, scale)

    def _load_lora_stack(self, family, label, lora_paths, scale, adapters, weights, scales=None) -> None:
        """Load each file as adapter ``cast_<i>``, appending its name to ``adapters``
        as soon as the pipeline may hold any of it (the caller deletes those on failure)."""
        from backend.services.lora_library_paths import lora_path_problem

        for i, path in enumerate(lora_paths):
            outside = lora_path_problem(path)
            if outside:
                raise RuntimeError(outside)
            p = Path(path)
            if not p.is_file():
                # Skipping it would render without the character or style that
                # was asked for and report success.
                from backend.services.job_types import RenderErrorKind, RenderFailure
                raise RuntimeError(RenderFailure(
                    RenderErrorKind.INVALID_REQUEST,
                    f"LoRA {p.name} is missing: {path} is not on disk. Install it again in "
                    "Manage Image Models, retrain it in the Cast Library, or take it off this render.",
                ))
            from backend.utils.model_file_integrity import file_incomplete
            cut = file_incomplete(p)
            if cut:
                raise RuntimeError(f"Can't use LoRA {p.name}: the file is incomplete ({cut}).")
            # Reject obvious SDXL kohya keys if sidecar says so
            try:
                from backend.services.media_model_registry import read_lora_sidecar
                meta = read_lora_sidecar(str(p))
                if meta and meta.get("family") and meta.get("family") != family:
                    raise RuntimeError(
                        f"LoRA {p.name} is family={meta.get('family')} but pipeline is {label}"
                    )
            except RuntimeError:
                raise
            except Exception:
                pass
            name = f"cast_{i}"
            from backend.services.zimage_lora_check import lora_file_problem, plain_load_error

            problem = lora_file_problem(p, family)
            if problem:
                raise RuntimeError(f"Can't use LoRA {p.name}. {problem}")
            try:
                # Prefer an in-memory remapped dict so PEFT-prefixed saves
                # (transformer.base_model.model.*) from early peft_zimage trains
                # and ComfyUI-layout attention keys still load. Diffusers accepts a
                # state-dict dict here.
                from safetensors.torch import load_file as _load_st

                raw = _load_st(str(p), device="cpu")
                if family == "krea2":
                    from backend.services.krea2_lora import normalize_krea2_lora_state_dict

                    remapped = normalize_krea2_lora_state_dict(raw)
                else:
                    remapped = normalize_zimage_lora_state_dict(raw)
                n_rewritten = sum(1 for k in remapped if k not in raw)
                if n_rewritten:
                    logger.info(
                        "%s LoRA %s: rewrote %d of %d keys to Diffusers names",
                        label,
                        p.name,
                        n_rewritten,
                        len(remapped),
                    )
                adapters.append(name)
                self._pipeline.load_lora_weights(remapped, adapter_name=name)
            except Exception as e:
                raise RuntimeError(
                    f"Failed to load {label} LoRA {p.name}: {plain_load_error(e, family)}"
                ) from e
            if name not in (
                getattr(getattr(self._pipeline, "transformer", None), "peft_config", None) or {}
            ):
                # Diffusers keeps only keys prefixed "transformer." and, when none are
                # left, logs a warning and returns without registering the adapter;
                # the render would be the base model presented as the LoRA's.
                raise RuntimeError(
                    f"Failed to load {label} LoRA {p.name}: none of its weights landed "
                    "on the model, so it would change nothing. It may be made for a "
                    "different model, or saved in a layout this engine can't read; "
                    f"look for another copy of it made for {label}."
                )
            weights.append(float((scales or {}).get(path, scale)))

    def _discard_failed_loras(self, names: List[str]) -> None:
        """Undo a partly loaded LoRA stack: delete exactly ``names`` and put back the
        CPU-offload hooks a failed diffusers load can leave removed.

        ``names`` includes the adapter that failed: diffusers removes it itself when
        injection or the state-dict copy fails, but deleting a name that is not
        there is a no-op, and it covers whatever a failure elsewhere leaves.

        ``load_lora_adapter`` strips the pipeline's accelerate offload hooks before
        injecting and re-adds them only on success, so an injection or
        state-dict failure (a shape mismatch, say) returns with the components
        left without them, and the next render would run on the CPU.
        """
        if self._pipeline is None:
            self._loaded_lora_adapters = []
            return
        if names:
            self._loaded_lora_adapters = list(names)
            self._unload_loras()
        mode = getattr(self, "_pipeline_offload_mode", None)
        if mode == "group":
            # diffusers takes group offload off a component for the LoRA load and puts
            # it back; a component left without it would render on the CPU, so drop
            # the pipeline and let the next request load it again.
            try:
                import torch.nn as nn
                from diffusers.hooks.group_offloading import _is_group_offload_enabled

                modules = [c for c in (getattr(self._pipeline, "components", None) or {}).values()
                           if isinstance(c, nn.Module)]
                if all(_is_group_offload_enabled(c) for c in modules):
                    return
                logger.warning("Group offload missing after a failed LoRA load; unloading the pipeline")
            except Exception as e:  # noqa: BLE001
                logger.warning("Could not check group offload after a failed LoRA load (%s); "
                               "unloading the pipeline", e)
            try:
                self._unload_pipeline_unlocked()
            except Exception as unload_err:  # noqa: BLE001
                logger.warning("Pipeline unload after failed LoRA load failed: %s", unload_err)
            return
        if mode not in ("model", "sequential"):
            return
        try:
            import torch.nn as nn

            modules = [c for c in (getattr(self._pipeline, "components", None) or {}).values()
                       if isinstance(c, nn.Module)]
            if not modules or any(hasattr(c, "_hf_hook") for c in modules):
                return
            # The same calls diffusers makes to put the hooks back after a load.
            if mode == "sequential":
                self._pipeline.enable_sequential_cpu_offload()
            else:
                self._pipeline.enable_model_cpu_offload()
            logger.info("Restored %s CPU offload after a failed LoRA load", mode)
        except Exception as e:  # noqa: BLE001
            # Without the hooks the resident pipeline would render on the CPU;
            # drop it so the next request loads it again.
            logger.warning("Could not restore %s CPU offload after a failed LoRA load (%s); "
                           "unloading the pipeline", mode, e)
            try:
                self._unload_pipeline_unlocked()
            except Exception as unload_err:  # noqa: BLE001
                logger.warning("Pipeline unload after failed LoRA load failed: %s", unload_err)

    def _unload_loras(self) -> None:
        """Remove character LoRA adapters from the resident pipeline."""
        if self._pipeline is None:
            self._loaded_lora_adapters = []
            return
        try:
            if self._loaded_lora_adapters and hasattr(self._pipeline, "delete_adapters"):
                try:
                    self._pipeline.delete_adapters(self._loaded_lora_adapters)
                except Exception:
                    for n in self._loaded_lora_adapters:
                        try:
                            self._pipeline.delete_adapters([n])
                        except Exception:
                            pass
            elif hasattr(self._pipeline, "unload_lora_weights"):
                self._pipeline.unload_lora_weights()
        except Exception as e:
            logger.debug("unload_loras best-effort: %s", e)
        self._loaded_lora_adapters = []

    def _ensure_flow_scheduler(self, family: str) -> None:
        """Reattach FlowMatch scheduler if idle eviction nulled it mid-batch.

        Z-Image / Krea2 require FlowMatchEulerDiscreteScheduler. Idle unload used
        to set pipeline.scheduler = None while __call__ was still running.
        """
        if family not in ("zimage", "krea2") or self._pipeline is None:
            return
        if getattr(self._pipeline, "scheduler", None) is not None:
            return
        if FlowMatchEulerDiscreteScheduler is None:
            raise RuntimeError(
                f"{family} pipeline scheduler is None and FlowMatchEulerDiscreteScheduler "
                "is unavailable — reload the model"
            )
        if not self._current_model:
            raise RuntimeError(
                f"{family} pipeline scheduler is None and no model is loaded — "
                "reload the model"
            )
        model_path = self._get_model_path(self._current_model)
        try:
            sched = FlowMatchEulerDiscreteScheduler.from_pretrained(
                str(model_path), subfolder="scheduler"
            )
        except Exception as e:
            logger.warning(
                "Could not reload scheduler from %s/scheduler (%s); using defaults",
                model_path,
                e,
            )
            sched = FlowMatchEulerDiscreteScheduler()
        self._pipeline.scheduler = sched
        logger.error(
            "%s pipeline.scheduler was None — reattached %s (likely idle-eviction race)",
            family,
            type(sched).__name__,
        )

    def _unload_pipeline(self, wait: bool = True, forget_slot: bool = False) -> bool:
        """Fully unload the pipeline and return RAM/VRAM to the pool.

        Aggressive host RAM release for heavy offloaded models (Z-Image etc).
        Called after every chat gen (keep=False) and at batch end.

        Args:
            wait: If True, block on ``_generation_lock`` until free (internal
                callers already holding the RLock re-enter safely). If False
                (orchestrator idle eviction), refuse immediately when a
                generation is in progress so we never null ``scheduler`` under
                a live ``__call__``.
            forget_slot: Also drop the orchestrator's ``sd:pipeline`` slot, for
                callers that are done with the pipeline. Unloads in the middle of
                a load or an OOM retry leave it, because the slot is that job's
                booking. Done under the lock so a new job's booking is never hit.

        Returns:
            True if unloaded (or already empty), False if refused because busy.
        """
        acquired = self._generation_lock.acquire(blocking=wait)
        if not acquired:
            logger.warning(
                "Refusing SD pipeline unload: generation lock held "
                "(would null scheduler mid-denoise)"
            )
            return False
        try:
            if self._pipeline is not None:
                _note_unload_during_batch(self._current_model)
            unloaded = self._unload_pipeline_unlocked()
            if unloaded and forget_slot:
                forget_pipeline_slot()
            return unloaded
        finally:
            self._generation_lock.release()

    def keep_pipeline_for(self, seconds: int) -> bool:
        """Leave the loaded pipeline in memory, idle, for up to ``seconds``.

        Called at the end of a batch instead of unloading, so the next batch on
        the same model starts without a reload. The orchestrator unloads it when
        the time is up or when it needs the room, and any other GPU job unloads
        it first (gpu_resource_policy.release_kept_image_pipeline). False when
        nothing is loaded.
        """
        seconds = int(seconds or 0)
        with self._generation_lock:
            if self._pipeline is None or seconds <= 0:
                return False
            model_id = self._current_model
            until = time.time() + seconds
            with self._kept_lock:
                self._kept_until = until
        try:
            from backend.services.gpu_memory_orchestrator import get_orchestrator
            orch = get_orchestrator()
            orch.set_idle_timeout("sd:pipeline", seconds)
            orch.release_model("sd:pipeline")
        except Exception as e:  # noqa: BLE001
            logger.debug("orchestrator keep for sd:pipeline failed: %s", e)
        try:
            import json
            from backend.services.gpu_resource_policy import kept_image_pipeline_marker
            marker = kept_image_pipeline_marker()
            marker.parent.mkdir(parents=True, exist_ok=True)
            tmp = marker.with_suffix(".tmp")
            tmp.write_text(json.dumps({"pid": os.getpid(), "model": model_id, "until": until}))
            tmp.replace(marker)
        except Exception as e:  # noqa: BLE001
            logger.warning("could not write the kept-image marker: %s", e)
        logger.info(
            "Keeping %s loaded for %ss after the batch (offload=%s)",
            model_id, seconds, self._pipeline_offload_mode,
        )
        return True

    def kept_model(self) -> Optional[str]:
        """The model held idle after a batch, or None."""
        with self._kept_lock:
            kept = self._kept_until is not None
        return self._current_model if kept and self._pipeline is not None else None

    def release_kept_pipeline(self, keep_model: Optional[str] = None) -> bool:
        """Unload a pipeline held idle after a batch, unless it holds ``keep_model``.

        True when it was unloaded. Refuses (False) while a generation holds the
        pipeline, which only happens if it is in use and so no longer idle.
        """
        held = self.kept_model()
        if held is None or (keep_model and keep_model == held):
            return False
        logger.info("Unloading %s kept after a batch: another GPU job needs the memory", held)
        return bool(self._unload_pipeline(wait=False, forget_slot=True))

    def _clear_kept(self) -> None:
        with self._kept_lock:
            if self._kept_until is None:
                return
            self._kept_until = None
        try:
            from backend.services.gpu_memory_orchestrator import get_orchestrator_if_created
            orch = get_orchestrator_if_created()
            if orch is not None:
                orch.set_idle_timeout("sd:pipeline", None)
        except Exception:  # noqa: BLE001
            pass
        try:
            from backend.services.gpu_resource_policy import kept_image_pipeline_marker
            kept_image_pipeline_marker().unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass

    def _unload_pipeline_unlocked(self) -> bool:
        """Teardown body; caller must hold ``_generation_lock``."""
        self._clear_kept()
        if self._pipeline is None:
            return True

        try:
            self._unload_loras()
        except Exception:
            pass

        try:
            import psutil
            proc = psutil.Process()
            rss_before = proc.memory_info().rss / (1024**3)
        except Exception:
            rss_before = 0.0

        pipeline = self._pipeline
        self._pipeline = None
        self._img2img_pipeline = None
        self._img2img_family = None
        self._drop_control_net()
        self._current_model = None
        self._pipeline_offload_mode = None
        self._compile_unet_orig = None
        self._compile_vae_orig = None
        self._loaded_lora_adapters = []

        # Accelerate CPU-offload hooks retain large CPU weight copies (the hook's
        # weights_map holds the ENTIRE offloaded state dict) until removed.
        # ORDER MATTERS: remove_all_hooks() iterates pipeline.components and only
        # acts on live nn.Modules — running it AFTER the nulling loop below made it
        # a guaranteed no-op, so multi-GB weight maps survived every "unload"
        # (2026-08-04 client box 2048² incident; same defect class as the ComfyUI
        # unpatch_model leak). Hooks must be detached while components are alive.
        # maybe_free_model_hooks deliberately NOT called: after remove_all_hooks it
        # is a no-op, and on any path where hooks remain it RE-APPLIES
        # enable_model_cpu_offload (diffusers pipeline_utils maybe_free_model_hooks).
        try:
            if hasattr(pipeline, "remove_all_hooks"):
                pipeline.remove_all_hooks()
        except Exception as e:
            logger.warning(f"Pipeline hook teardown failed (continuing unload): {e}")

        # Explicitly break references to submodules (weights stay in CPU tensors until all refs gone)
        for attr in ("unet", "vae", "text_encoder", "text_encoder_2", "tokenizer", "tokenizer_2",
                     "scheduler", "transformer", "safety_checker", "feature_extractor"):
            try:
                if hasattr(pipeline, attr):
                    obj = getattr(pipeline, attr)
                    setattr(pipeline, attr, None)
                    del obj
            except Exception:
                pass

        try:
            pipeline.to("cpu")
        except Exception as e:
            logger.debug(f"pipeline.to(cpu) skipped during unload: {e}")

        try:
            del pipeline
        except Exception:
            pass

        import gc
        gc.collect()
        gc.collect()  # second pass often helps release more
        if torch.cuda.is_available():
            try:
                torch.cuda.empty_cache()
                torch.cuda.synchronize()
                if hasattr(torch.cuda, "ipc_collect"):
                    torch.cuda.ipc_collect()
            except Exception:
                pass
            # Group offload's pinned host copies stay in PyTorch's pinned-memory cache
            # after the tensors are freed (measured 2026-12-01: RSS 33.2 GB after the
            # pipeline was deleted, 5.1 GB after this call).
            try:
                if hasattr(torch._C, "_host_emptyCache"):
                    torch._C._host_emptyCache()
            except Exception:
                pass

        # More aggressive: return memory to OS (glibc)
        try:
            import ctypes
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass

        try:
            import psutil
            proc = psutil.Process()
            rss_after = proc.memory_info().rss / (1024**3)
            if rss_before > 0:
                logger.info(f"SD pipeline unloaded; RSS {rss_before:.1f}GB -> {rss_after:.1f}GB (delta {rss_before-rss_after:+.1f}GB); hooks/gc/CUDA cleared + malloc_trim")
            else:
                logger.info("SD pipeline unloaded; hooks cleared, gc run, CUDA cache cleared")
        except Exception:
            logger.info("SD pipeline unloaded; hooks cleared, gc run, CUDA cache cleared")
        return True

    def generate_image_from_image(
        self, prompt: str, init_image, strength: float = 0.20,
        negative_prompt: str = "", width: int = 512, height: int = 512,
        num_inference_steps: int = 20, guidance_scale: float = 7.5,
        seed: int = None, model: str = "auto",
        keep_pipeline_loaded: bool = False,
        loras: Optional[List[str]] = None, lora_scale: float = 1.0,
    ) -> ImageGenerationResult:
        """Generate an image using img2img — takes an existing PIL Image and
        produces a variation guided by the prompt and strength parameter.

        Args:
            prompt: Text prompt for the output image.
            init_image: PIL.Image input frame.
            strength: How much to change (0.0=identical, 1.0=ignore input).
            loras: Z-Image LoRA files, loaded at ``lora_scale`` each.
            Other args mirror generate_image().

        Returns:
            ImageGenerationResult with the new image path.
        """
        result = ImageGenerationResult(success=False)
        start_time = time.time()

        if not self.service_available:
            result.error = "Image generation service not available"
            return result
        fault = self.gpu_fault_message()
        if fault:
            result.error = fault
            return result

        from backend.services.gpu_resource_policy import RenderStopped, raise_if_stopped
        with self._generation_lock:
            self._notify_vision_pipeline("start")
            pipeline_pinned = False
            try:
                if model in (None, "", "auto"):
                    model = self._auto_select_model(prompt, "realistic")

                if model not in self.available_models:
                    # Same catalog rule as txt2img: never resolve an arbitrary
                    # string into a Hugging Face repo download.
                    result.error = f"Unknown image model: {model}"
                    return result
                refusal = self.license_refusal(model)
                if refusal:
                    result.error = refusal
                    return result
                model_id = self.available_models[model]
                family = self._model_family(model_id)

                if family == 'krea2':
                    result.error = (
                        f"Model {model} does not support img2img editing yet — "
                        "use kontext or sd-xl for edits"
                    )
                    return result

                if loras and family != 'zimage':
                    result.error = f"Model {model} loads no LoRAs in an img2img edit; Z-Image does."
                    return result

                if family == 'zimage':
                    num_inference_steps = 8
                    guidance_scale = 1.0
                elif family == 'sdxl':
                    if guidance_scale > 9.0:
                        guidance_scale = 7.5
                    elif guidance_scale < 4.0:
                        guidance_scale = 6.0

                from backend.services.image_resolution_limits import clamp_image_dimensions
                width, height, _ = clamp_image_dimensions(int(width), int(height), family)

                # Edits never download: a missing model is refused before admission.
                if not self._is_model_downloaded(model_id):
                    self._install_needed = model_id
                    result.error = self._load_failure_reason(model, model_id)
                    return result

                raise_if_stopped(None, "before the model loaded")

                # Priced admission, as for txt2img: book sd:pipeline against the
                # real card before loading, so a too-large edit is refused as
                # busy instead of thrashing CUDA.
                try:
                    self._ensure_vram_for_pipeline(model_id, width, height)
                except RuntimeError as admit_err:
                    result.error = f"GPU busy: {admit_err}"
                    return result

                # Ensure the base txt2img pipeline is loaded (installed models only)
                if not self._load_pipeline(model_id):
                    result.error = self._load_failure_reason(model, model_id)
                    return result
                try:
                    from backend.services.gpu_memory_orchestrator import get_orchestrator
                    get_orchestrator().begin_use("sd:pipeline")
                    pipeline_pinned = True
                except Exception:
                    pipeline_pinned = False

                if (
                    self._img2img_pipeline is None
                    or self._current_model != model_id
                    or self._img2img_family != family
                ):
                    logger.info(
                        "Building img2img pipeline for %s (family=%s)",
                        model_id, family,
                    )
                    self._img2img_pipeline = self._build_img2img_pipeline(family)
                    self._img2img_family = family
                    logger.info("img2img pipeline ready (%s)", family)
                if family == 'zimage':
                    # The edit shares the loaded pipeline's transformer, so a LoRA
                    # put on it (or left by the render before) is the edit's too.
                    self._apply_loras(family, list(loras or []), lora_scale)

                # Resize init_image to target dimensions
                if init_image.size != (width, height):
                    init_image = init_image.resize((width, height), Image.LANCZOS)

                # Convert to RGB if needed
                if init_image.mode != "RGB":
                    init_image = init_image.convert("RGB")

                generator = None
                if seed is not None:
                    generator = self._seed_generator(seed)
                    result.seed_used = seed
                else:
                    seed = torch.randint(0, 2**32, (1,)).item()
                    generator = self._seed_generator(seed)
                    result.seed_used = seed

                combined_negative = negative_prompt or "blurry, low quality, distorted"

                logger.info(
                    "img2img (%s): strength=%s, steps=%s, prompt=%r",
                    family, strength, num_inference_steps, prompt[:80],
                )

                call_kwargs = dict(
                    prompt=prompt,
                    image=init_image,
                    strength=strength,
                    width=width,
                    height=height,
                    num_inference_steps=num_inference_steps,
                    guidance_scale=guidance_scale,
                    generator=generator,
                )
                raise_if_stopped(None, "before the first denoise step")
                _watchdog = self._denoise_callback(None, num_inference_steps)
                if _watchdog:
                    call_kwargs["callback_on_step_end"] = _watchdog

                with _cudnn_benchmark_off():
                    if family == 'zimage':
                        # Z-Image is bf16 flow-matching — no autocast; CFG distilled out.
                        call_kwargs["negative_prompt"] = None
                        call_kwargs["max_sequence_length"] = self._prompt_token_limit(family)
                        output = self._img2img_pipeline(**call_kwargs)
                    elif self._device == "cuda":
                        _ac_dtype = (
                            torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
                        )
                        with torch.autocast("cuda", dtype=_ac_dtype):
                            output = self._img2img_pipeline(
                                **call_kwargs,
                                negative_prompt=combined_negative,
                            )
                    else:
                        output = self._img2img_pipeline(
                            **call_kwargs,
                            negative_prompt=combined_negative,
                        )

                image = output.images[0]
                if image is None:
                    result.error = "img2img pipeline returned no image"
                    result.generation_time = time.time() - start_time
                    return result

                image_id = str(uuid.uuid4())
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                filename = f"img2img_{timestamp}_{image_id}.png"
                image_path = self.cache_dir / filename
                image.save(image_path, "PNG")

                result.success = True
                result.image_path = str(image_path)
                result.prompt_used = prompt
                result.negative_prompt_used = combined_negative
                result.model_used = self._current_model
                result.generation_time = time.time() - start_time

                logger.info(f"img2img generated in {result.generation_time:.2f}s: {image_path}")

            except RenderStopped as stopped:
                logger.info("img2img %s", stopped)
                _detach_exception(stopped)
                result.error = "Stopped before the image finished; nothing was saved."
                result.metadata = {"stopped": True}
                result.generation_time = time.time() - start_time
            except Exception as e:
                logger.error(f"img2img failed: {type(e).__name__}: {e}", exc_info=True)
                error_msg = str(e) or f"{type(e).__name__} (no message)"
                result.error = f"img2img failed: {error_msg}"
                result.generation_time = time.time() - start_time
            finally:
                self._notify_vision_pipeline("stop")
                if pipeline_pinned:
                    try:
                        from backend.services.gpu_memory_orchestrator import get_orchestrator
                        get_orchestrator().end_use("sd:pipeline")
                    except Exception:
                        pass
                if not keep_pipeline_loaded:
                    if self._unload_pipeline():
                        forget_pipeline_slot()

        return result

    def get_available_models(self, *, probe_remote: bool = False) -> Dict[str, Any]:
        """Visible image models for menus/API, with a usability verdict per model.

        Carries UI metadata (label/description/recommended/order) so the frontend
        dropdowns are driven entirely from this single source, plus ``availability``:

          ``ready``          weights on disk, selectable now
          ``downloadable``   not on disk but fetchable — Install fetches it; selecting it does not
          ``needs_token``    gated repo and no HF_TOKEN configured
          ``unreachable``    not on disk and the repo could not be reached
          ``comfyui_down``   the ComfyUI router row: ComfyUI is not answering
          ``no_engine``      the ComfyUI router row: ComfyUI runs, with no image engine
          ``license``        Commercial-safe models is on and the license is not commercial

        A row's ``gated`` is true when a probe found the repo gated while a token is
        configured: still downloadable, with the terms checked at download time.

        Anything other than ready/downloadable is unusable, and the caller is expected
        to keep it out of the picker rather than let a run fail later — a silent
        substitution is what made Krea 2 look like it was producing garbage.

        Hugging Face is asked only when ``probe_remote`` is true, which a person
        asks for (Check access in Manage models). By default this reads the disk
        only, and a model that is not on disk reads ``downloadable``: opening a
        page must not contact anyone.
        """
        models = {}

        # Network probes only matter for models that are not already on disk. Run
        # them together so a cold menu costs one round trip, not one per model.
        to_probe = [
            mid for key, mid in self.available_models.items()
            if key not in self.hidden_models
            and not self.is_comfy_only_model(key)
            and not self._is_model_downloaded(mid)
        ]
        if probe_remote and to_probe:
            try:
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=min(8, len(to_probe))) as pool:
                    list(pool.map(self._probe_repo_access, to_probe))
            except Exception as e:
                logger.debug(f"Model availability probe failed: {e}")

        from backend.services.comfyui_version import comfyui_version, offered
        comfy_ver = comfyui_version()
        for model_key, model_id in self.available_models.items():
            if model_key in self.hidden_models:
                continue
            meta = self.model_meta.get(model_key, {})
            # A ComfyUI graph whose registry entry (the key, else its family)
            # needs a newer ComfyUI than this install runs is not offered.
            if not (offered(model_key, comfy_ver)
                    and offered(meta.get("family") or self._model_family(model_key), comfy_ver)):
                continue
            downloaded = self._is_model_downloaded(model_id)
            gated = False
            if downloaded:
                availability = "ready"
            elif self.is_comfy_only_model(model_key):
                user_entry = (getattr(self, "user_entries", None) or {}).get(model_key) or {}
                if user_entry.get("engine") == "comfy" and user_entry.get("role") == "generation":
                    availability = "downloadable"
                elif model_key == "comfyui":
                    # The router row has nothing of its own to download: it is
                    # ready when ComfyUI runs an image engine (_comfyui_assets_present).
                    availability = self._comfyui_router_availability()
                else:
                    try:
                        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
                        availability = (
                            "downloadable" if model_key in VIDEO_MODEL_REGISTRY else "unreachable"
                        )
                    except Exception:
                        availability = "unreachable"
            elif not probe_remote:
                availability = "downloadable"
            else:
                access = self._probe_repo_access(model_id)
                # network_off: not asked, so read as unprobed.
                availability = "downloadable" if access in ("ok", "gated", "network_off") else access
                gated = access == "gated"
            licence = self.license_fields(model_key) if model_key != "comfyui" else {}
            if licence.get("commercial_blocked"):
                # Listed, never selectable: the row says which license and why.
                availability = "license"
            models[model_key] = {
                **licence,
                "id": model_id,
                "name": model_key,
                "label": meta.get("label", model_key),
                "description": meta.get("description", ""),
                "recommended": meta.get("recommended", False),
                "order": meta.get("order", 99),
                "downloaded": downloaded,
                "availability": availability,
                "selectable": availability in ("ready", "downloadable"),
                "gated": gated,
                "current": model_id == self._current_model,
                # ComfyUI rows say which files are still missing (model + companions),
                # the way the editing packs do; offline rows have no file list.
                "missing_files": [] if downloaded else self.missing_files_for(model_key),
                # Of those, the files that are on disk but cut short or unreadable.
                "incomplete_files": {} if downloaded else self.incomplete_files_for(model_key),
                "size_estimate": (
                    "28-36GB" if "krea" in model_id.lower()
                    else "23GB+Comfy" if "flux" in model_key or "flux" in model_id.lower()
                    else "17GB+Comfy" if "qwen-image-21" in model_key
                    else "13GB+Comfy" if "moss-image" in model_key
                    else "18GB+Comfy" if "flux3" in model_key
                    else "30GB+Comfy" if "ideogram4" in model_key
                    else "42GB+Comfy" if "minimax-h3-t2i" in model_key
                    else "31GB" if "z-image" in model_id.lower() or "zimage" in model_key
                    else "Comfy backend" if model_key == "comfyui"
                    else "12-15GB" if "xl" in model_id.lower()
                    else "4-7GB"
                ),
                "engine": meta.get("engine") or (
                    "comfy" if model_key in getattr(self, "comfy_only_models", set()) else "offline"
                ),
                # User catalog rows carry their own family, kind and size.
                "user": bool(meta.get("user")),
                "family": meta.get("family") or self._model_family(model_key),
                "kind": meta.get("kind"),
                "size_gb": meta.get("size_gb"),
            }

        return models

    def get_service_status(self) -> Dict[str, Any]:
        optimizations = {}
        
        if self._pipeline:
            optimizations = {
                "attention_slicing": hasattr(self._pipeline, "enable_attention_slicing"),
                "xformers_available": hasattr(self._pipeline, "enable_xformers_memory_efficient_attention"),
                # Computed truth, not pipeline-level hasattr — that lie hid the
                # ZImage/Krea2 tiling no-op behind the 2026-08-04 2048² crash.
                "vae_slicing": bool(getattr(self, "_vae_slicing_enabled", False)),
                "vae_tiling": bool(getattr(self, "_vae_tiling_available", False)),
                "vae_tiling_via": getattr(self, "_vae_tiling_via", None),
                "torch_compile_available": hasattr(torch, 'compile'),
                "cpu_offloading_disabled": True
            }
        
        return {
            "service_available": self.service_available,
            "device": self._device,
            "cuda_available": torch.cuda.is_available() if diffusion_available else False,
            "current_model": self._current_model,
            "gpu_fault": self._gpu_fault,
            "models_dir": str(self.models_dir),
            "cache_dir": str(self.cache_dir),
            "available_models": self.get_available_models(),
            "available_styles": list(self.style_configs.keys()),
            "optimizations": optimizations,
            "pytorch_version": torch.__version__ if diffusion_available else "N/A",
            "prompt_templates": self.get_prompt_templates(),
            "quality_presets": self.get_quality_presets()
        }

    def clear_cache(self) -> Dict[str, Any]:
        try:
            import shutil
            if self.cache_dir.exists():
                shutil.rmtree(self.cache_dir)
                self.cache_dir.mkdir(parents=True, exist_ok=True)

            return {"success": True, "message": "Cache cleared successfully"}

        except Exception as e:
            return {"success": False, "error": str(e)}


_generator_instance = None

def license_entries():
    """OfflineImageGenerator.license_entries for the process's generator."""
    return get_image_generator().license_entries()


def get_image_generator() -> OfflineImageGenerator:
    global _generator_instance
    if _generator_instance is None:
        _generator_instance = OfflineImageGenerator()
    else:
        # Another backend process may have added or removed a model or LoRA.
        try:
            from backend.services.user_image_models import sync_user_catalog
            sync_user_catalog(_generator_instance)
        except Exception as e:  # noqa: BLE001 - a stale list beats no generator
            logger.debug("user image catalog not re-read: %s", e)
    return _generator_instance


def generate_image(prompt: str, style: str = "realistic", width: int = 512, height: int = 512,
                  steps: int = 20, guidance: float = 7.5, seed: Optional[int] = None) -> ImageGenerationResult:
    request = ImageGenerationRequest(
        prompt=prompt,
        width=width,
        height=height,
        num_inference_steps=steps,
        guidance_scale=guidance,
        style=style,
        seed=seed
    )

    generator = get_image_generator()
    return generator.generate_image(request)


def get_generator_status() -> Dict[str, Any]:
    generator = get_image_generator()
    return generator.get_service_status()
