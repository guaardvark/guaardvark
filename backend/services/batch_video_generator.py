"""
Batch Video Generator Service.

Provides batch orchestration for video generation tasks using the
OfflineVideoGenerator. Supports text-to-video and image-to-video
workflows, with frame-by-frame generation for memory-constrained
environments.
"""

import json
import logging
import os
import queue
import subprocess
import threading
import time
import uuid
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from backend.services.video_generation_router import (
    VideoGenerationRequest,
    VideoGenerationResult,
    get_video_generator,
)
from backend.services.gpu_resource_coordinator import get_gpu_coordinator
from backend.utils.path_guard import PathEscapesRoot, contained
from backend.utils.clock import iso_local
from backend.services.job_types import RenderErrorKind
from backend.services.comfyui_prompt_owner import job_owner
from backend.utils.prompt_enhancer import video_enhance_level

try:
    from backend.config import UPLOAD_DIR
except ImportError:
    UPLOAD_DIR = "/tmp/guaardvark_uploads"

logger = logging.getLogger(__name__)

# The still model a Keyframe → I2V clip is drawn with when the request names none.
DEFAULT_KEYFRAME_MODEL = "flux-schnell"


_I2V_CAPTION_PROMPT = (
    "Describe this image for a video generator in 1-2 sentences: the subject's "
    "identity or species, costume/clothing with colors and materials, pose, "
    "setting, and lighting. Describe exactly what is shown — do not invent "
    "details that are not visible."
)
# Motion-only fallback when the VLM returns nothing. Does not invent a subject.
_I2V_MOTION_ONLY = (
    "Animate this image with subtle natural motion. Keep the subject, "
    "outfit, and scene exactly as shown."
)


def _caption_image_for_i2v(image_path: str) -> str:
    """VLM caption of an I2V source image, or "" when the VLM is unavailable.

    Uses the shared offline VisionAnalyzer (same model as character_captioner /
    film_curator). Never raises — I2V proceeds without a caption rather than
    failing the item."""
    try:
        from PIL import Image
        from backend.utils.vision_analyzer import VisionAnalyzer
        img = Image.open(str(image_path)).convert("RGB")
        res = VisionAnalyzer().analyze(img, _I2V_CAPTION_PROMPT, think=False)
        if getattr(res, "success", False) and (getattr(res, "description", "") or "").strip():
            return res.description.strip()
        logger.info("I2V auto-caption: VLM gave no description for %s", image_path)
    except Exception as e:
        logger.info("I2V auto-caption failed for %s: %s", image_path, e)
    return ""


def _i2v_prompt_from_caption(caption: str) -> tuple[str, bool]:
    """(prompt, caption_empty). An empty VLM result is not filled with invented detail."""
    text = (caption or "").strip()
    if text:
        return (
            f"{text} Subtle natural motion; keep the subject, outfit, and scene exactly as shown.",
            False,
        )
    return _I2V_MOTION_ONLY, True


def _derive_display_name(text: str, max_len: int = 40) -> str:
    """Trim a prompt down to something the Media Library card can show."""
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"

# Dedicated video generation log file
_video_log_handler = None
def _get_video_logger():
    global _video_log_handler
    if _video_log_handler is None:
        try:
            from backend.config import LOG_DIR
            log_path = Path(LOG_DIR) / "video_generation.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            # Avoid duplicate lines when BatchVideoGenerator is constructed more
            # than once (or when both this module and comfy already share a handler).
            target = str(log_path.resolve())

            def _has_video_file_handler(lg: logging.Logger) -> bool:
                for h in lg.handlers:
                    if isinstance(h, logging.FileHandler):
                        try:
                            if str(Path(getattr(h, "baseFilename", "")).resolve()) == target:
                                return True
                        except Exception:
                            continue
                return False

            _video_log_handler = logging.FileHandler(str(log_path))
            _video_log_handler.setFormatter(logging.Formatter(
                "%(asctime)s %(levelname)s [%(name)s] %(message)s"
            ))
            if not _has_video_file_handler(logger):
                logger.addHandler(_video_log_handler)
            logger.setLevel(logging.INFO)

            try:
                comfy_log = logging.getLogger("backend.services.comfyui_video_generator")
                if not _has_video_file_handler(comfy_log):
                    comfy_log.addHandler(_video_log_handler)
                comfy_log.setLevel(logging.INFO)
            except Exception:
                pass
        except Exception:
            pass
    return logger


# Item metadata keys a retry, restore or re-render has to carry over: the
# reference inputs a reference-to-video item renders from.
ITEM_METADATA_KEYS = ("ref_images", "ref_videos", "ref_audios")

# Render options the generate routes store on the batch's metadata that the
# clip graph reads from each clip's request metadata. An item's own value wins.
# One batch_metadata.json write at a time across threads of this process.
_METADATA_WRITE_LOCK = threading.Lock()

BATCH_RENDER_OPTIONS = ("upscale", "teacache_threshold", "feta_weight", "steps_explicit")

# Batch metadata flag: each clip is a start image speaking its voice guide,
# rendered by the talking model (film_talking_shots). Also the key of the
# lip-sync record on each result's metadata.
LIP_SYNC_OPTION = "lip_sync"
# The clip is drawn again at the talking model's ``redraw`` size once it is
# rendered; with a finished clip under LIP_SYNC_TAKE, only that is done.
LIP_SYNC_CINEMA = "lip_sync_cinema"
LIP_SYNC_TAKE = "lip_sync_take"
# Render the seed given and no other; the value holds the model frames that seed
# was rendered at ({"frames": n or None}).
LIP_SYNC_ONE_TAKE = "lip_sync_one_take"


def _finished_results(raw_results, item_ids, batch_dir) -> List["BatchVideoResult"]:
    """Successful results from a batch's saved metadata whose clip file still
    exists, for the items it lists. Clip paths are relative to the batch dir."""
    wanted = set(item_ids or [])
    out = []
    for res in raw_results or []:
        if not isinstance(res, dict) or not res.get("success") or res.get("item_id") not in wanted:
            continue
        path = res.get("video_path")
        if not path:
            continue
        clip = Path(path)
        if not (clip if clip.is_absolute() else Path(batch_dir) / clip).is_file():
            continue
        try:
            out.append(BatchVideoResult(**res))
        except TypeError:
            continue
    return out


def _reused_item_ids(ids, count: int) -> List[str]:
    """The item ids a resumed batch had, when they line up with its items;
    fresh ids otherwise (a new batch, a retry, a re-render)."""
    ids = [str(i) for i in (ids or []) if i]
    if len(ids) == count and len(set(ids)) == count:
        return ids
    return [str(uuid.uuid4()) for _ in range(count)]


def _optional_strength(raw) -> Optional[float]:
    """A LoRA strength from request or saved params; None when none was named,
    so the LoRA's own default applies instead of a stand-in 1.0."""
    if raw in (None, ""):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _recorded_adapters(adapters) -> List[Dict]:
    """The user-catalog LoRAs as they render, for retry data: each with the strength
    it is applied at (the request's, else its catalog entry's, else
    DEFAULT_ADAPTER_STRENGTH, as ComfyUIVideoGenerator._resolve_adapters reads them),
    so a retry or a Media-page Regenerate keeps that strength if the catalog changes.
    An id the catalog does not have is kept as sent; the render refuses it."""
    from backend.services.user_image_models import _adapter_strength
    from backend.services.user_video_models import DEFAULT_ADAPTER_STRENGTH
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY

    out: List[Dict] = []
    for raw in adapters or []:
        aid = ((raw.get("id") if isinstance(raw, dict) else raw) or "").strip()
        if not aid:
            continue
        entry = VIDEO_MODEL_REGISTRY.get(aid)
        strength = _adapter_strength(raw)
        if strength is None and entry is not None:
            strength = entry.get("strength") or DEFAULT_ADAPTER_STRENGTH
        try:
            out.append({"id": aid, "strength": float(strength)} if strength is not None else {"id": aid})
        except (TypeError, ValueError):
            out.append(dict(raw) if isinstance(raw, dict) else {"id": aid})
    return out


@dataclass
class BatchVideoItem:
    id: str
    prompt: Optional[str] = None
    image_path: Optional[str] = None
    # End frame for models that declare l2v / flf2v (MiniMax H3).
    last_frame_path: Optional[str] = None
    # Anchors for models that declare audio_in: [{"kind", "path", "frame_idx", ...}].
    guides: List[Dict] = field(default_factory=list)
    metadata: Dict = field(default_factory=dict)


@dataclass
class BatchVideoRequest:
    batch_id: str
    items: List[BatchVideoItem]
    output_dir: str
    model: str = "wan22-5b"  # 16GB-native single model (A14B offloads → ~38 min/clip)
    duration_frames: int = 49  # 2s @ 24fps (Wan 5B is 24fps-native; was 25 @ 7fps = choppy); 49 is also CogVideoX's max
    fps: int = 24
    width: int = 512
    height: int = 512
    motion_strength: float = 1.0
    num_inference_steps: int = 25
    guidance_scale: float = 7.5
    # False when the request named no guidance (see VideoGenerationRequest).
    cfg_explicit: bool = False
    seed: Optional[int] = None
    generate_frames_only: bool = False
    frames_per_batch: int = 1
    combine_frames: bool = False
    interpolation_multiplier: int = 2
    prompt_style: str = "cinematic"
    enhance_prompt: bool = True
    enhance_level: str = "picks"  # prompt_enhancer.VIDEO_ENHANCE_LEVELS
    fidelity_mode: bool = False  # Exact text: the Prompt style's words are left out
    wan_sampler_profile: Optional[str] = None  # Wan 5B: "adaptive" | "official"
    negative_prompt: str = ""
    face_restore: bool = False
    lora_name: Optional[str] = None
    # None when the request named no strength (see VideoGenerationRequest).
    lora_strength: Optional[float] = None
    adapters: List[Dict] = field(default_factory=list)
    text_encoder: Optional[str] = None
    # Capability-contract knobs (video_model_registry): a declared speed profile
    # (turbo LoRA + step count) and a declared style embedding id.
    speed_profile: Optional[str] = None
    style_embedding: Optional[str] = None
    # Cast members (trained character LoRAs) to lock into each clip. Resolved once
    # per batch via cast_lock.subjects_to_lock; the LoRA is baked into the cinematic
    # keyframe (the video model can't apply it). Selecting cast implies cinematic.
    subject_ids: List[int] = field(default_factory=list)
    # Quality pipeline (v2.6.2 — ported from the music-video generator). All opt-in;
    # defaults preserve the existing fast single-pass text-to-video behavior.
    director_mode: bool = False           # rewrite each prompt via the Video Director (cinematic)
    cinematic_keyframe: bool = False      # FLUX still -> Wan2.2 I2V per clip (forces serial render)
    director_guidance: Optional[str] = None  # optional free-text steer for the director
    storyboard_concept: Optional[str] = None  # expand ONE concept into len(items) connected shots
    metadata: Dict = field(default_factory=dict)


@dataclass
class BatchVideoResult:
    item_id: str
    success: bool
    video_path: Optional[str] = None
    frame_paths: List[str] = field(default_factory=list)
    thumbnail_path: Optional[str] = None
    error: Optional[str] = None
    metadata: Dict = field(default_factory=dict)
    error_kind: Optional[str] = None  # job_types.RenderErrorKind value
    # A finished clip that failed a quality check waits here for a person
    # (video_consistency_metrics.QUALITY_FLAG_OUTCOME): {"state": "needs_review",
    # "codes", "reasons"}, then "approved" or "rerendered" (with the new batch).
    # None when no check held it.
    review: Optional[Dict] = None


@dataclass
class BatchVideoStatus:
    batch_id: str
    status: str  # "pending", "queued", "running", "completed", "error", "cancelled"
    total_videos: int
    completed_videos: int = 0
    failed_videos: int = 0
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    results: List[BatchVideoResult] = field(default_factory=list)
    error: Optional[str] = None
    output_dir: Optional[str] = None
    metadata: Dict = field(default_factory=dict)
    retry_data: Optional[Dict] = None  # persisted original prompts/image_paths + params for one-click retry on failed batches
    # Pipeline progress (Phase 1): stage-level signal for UI when WS is flaky.
    # Stages: queued | gpu_wait | storyboard | director | keyframe | generate | post | register | done
    stage: str = "queued"
    current_item: Optional[str] = None
    progress_pct: Optional[int] = None
    # Why the batch as a whole stopped (job_types.RenderErrorKind value); a
    # failed clip carries its own on its result.
    error_kind: Optional[str] = None


class VideoRenameError(ValueError):
    """A clip rename the caller has to change; ``status`` is the HTTP code for it."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# A rename may not switch a clip between these: the container stays what was rendered.
_VIDEO_SUFFIXES = (".mp4", ".webm", ".avi", ".mov", ".mkv", ".gif")


def _result_get(result, key):
    """Field of a batch result held as a BatchVideoResult or as its JSON dict."""
    return result.get(key) if isinstance(result, dict) else getattr(result, key, None)


def _result_set(result, key, value) -> None:
    if isinstance(result, dict):
        result[key] = value
    else:
        setattr(result, key, value)


AUTO_RETRY_ENV = "GUAARDVARK_VIDEO_AUTO_RETRY"


def auto_retry_enabled() -> bool:
    """Retry a clip whose failure kind is retryable (off by default)."""
    return (os.environ.get(AUTO_RETRY_ENV) or "").strip().lower() in ("1", "true", "yes", "on")


def clip_quality_record(
    video_path: str,
    *,
    expected: Optional[Dict] = None,
    keyframe_path: Optional[str] = None,
    cinematic: bool = False,
    vlm_review: bool = False,
    interpolation: Optional[int] = None,
) -> Optional[Dict]:
    """The quality record of a finished clip, shared by Video Gen batches and
    music-video cuts. Never raises; None only when the checks cannot be imported.

    The frame checker's flags (``flags``: code and a plain message) mark a clip
    that finished but is not usable; ``expected`` holds the width, height and
    frame count the request resolved to. ``cinematic`` with a ``keyframe_path``
    compares the keyframe with the middle frame: by the image encoder
    (``keyframe_match``) once it is installed, by colour (``colour_match``)
    until then or when the encoder could not score the clip. ``vlm_review``
    adds the vision review. ``tremble`` (measure_tremble) is recorded as an
    observation and never flags; ``interpolation`` is the clip's frame
    interpolation multiplier, guessed from the frame rate when not given.
    """
    try:
        from backend.services.video_consistency_metrics import (
            compute_basic_video_stats,
            inspect_video_frames,
            colour_match,
            keyframe_match,
            QUALITY_THRESHOLDS,
            review_video_quality,
            not_reviewed,
            measure_tremble,
        )
    except Exception as e:
        logger.debug("quality metrics import failed: %s", e)
        return None

    quality: Dict = {"flagged": False, "flag_reasons": [], "flags": []}
    try:
        quality["stats"] = compute_basic_video_stats(video_path)
    except Exception as e:
        logger.debug("basic video stats failed: %s", e)

    try:
        check = inspect_video_frames(video_path, **(expected or {}))
        quality["frames"] = {k: check.get(k) for k in (
            "readable", "width", "height", "frames", "fps", "duration_s", "sampled", "metrics",
            "observations")}
        quality["flags"] = check.get("flags") or []
        if quality["flags"]:
            quality["flagged"] = True
            quality["flag_reasons"].extend(f["code"] for f in quality["flags"])
    except Exception as e:  # noqa: BLE001 — the checker must never fail a render
        logger.warning("frame quality check skipped for %s: %s", video_path, e)

    # Observed only: recorded for calibration, never a flag.
    try:
        quality["tremble"] = measure_tremble(video_path, native_stride=interpolation)
    except Exception as e:  # noqa: BLE001 — the measure must never fail a render
        logger.warning("tremble measure skipped for %s: %s", video_path, e)

    if cinematic and keyframe_path and Path(keyframe_path).exists():
        frame_count = (quality.get("frames") or {}).get("frames")
        try:
            seen = keyframe_match(keyframe_path, video_path, frame_count=frame_count)
        except Exception as e:  # noqa: BLE001 — the check must never fail a render
            logger.warning("keyframe match skipped for %s: %s", video_path, e)
            seen = None
        if seen is not None:
            quality["keyframe_match"] = seen
        score = (seen or {}).get("score")
        if isinstance(score, (int, float)):
            if score < QUALITY_THRESHOLDS["keyframe_match_floor"]["value"]:
                quality["flagged"] = True
                quality["flag_reasons"].append(f"low_keyframe_match:{score:.2f}")
                quality["flags"].append({
                    "code": "low_keyframe_match",
                    "message": (f"the middle of the clip no longer shows what the keyframe "
                                f"showed: keyframe match {score:.2f} at frame "
                                f"{seen['frame_index']} of {seen['frames']}"),
                })
        else:
            # No encoder, or it could not score this clip: the keyframe's
            # palette against the middle frame, which is a colour match and not
            # a check of what is in the shot.
            match = colour_match(keyframe_path, video_path, frame_count=frame_count)
            quality["colour_match"] = match
            score = match.get("score")
            if isinstance(score, (int, float)) and score < QUALITY_THRESHOLDS["colour_match_floor"]["value"]:
                quality["flagged"] = True
                quality["flag_reasons"].append(f"low_colour_match:{score:.2f}")
                quality["flags"].append({
                    "code": "low_colour_match",
                    "message": (f"colours drift from the keyframe: colour match {score:.2f} "
                                f"at frame {match['frame_index']} of {match['frames']}"),
                })

    # The VLM review, where the caller enables it. A review that did not
    # produce a score is recorded as "not reviewed" with its reason, never
    # left out: a missing review must not read as a clean pass.
    if vlm_review:
        try:
            review = review_video_quality(video_path, annotate=False)
        except Exception as e:  # noqa: BLE001 — the review must never fail a render
            logger.warning("VLM video review failed for %s: %s", video_path, e)
            review = not_reviewed("review_error", detail=str(e))
        quality["vlm_review"] = review
        if review.get("status") == "reviewed":
            qscore = (review.get("review") or {}).get("quality_score")
            if isinstance(qscore, (int, float)) and qscore < QUALITY_THRESHOLDS["vlm_score_floor"]["value"]:
                quality["flagged"] = True
                quality["flag_reasons"].append(f"low_vlm_score:{qscore}")
                quality["flags"].append({
                    "code": "low_vlm_score",
                    "message": f"the vision review scored it {qscore}/10",
                })
    return quality


class BatchVideoGenerator:
    """Service for generating multiple videos in batch with basic progress tracking."""

    def __init__(self):
        # Videos land directly in data/uploads/Videos/ so DocumentsPage sees them
        self.base_output_dir = Path(UPLOAD_DIR) / "Videos"
        self.base_output_dir.mkdir(parents=True, exist_ok=True)

        self.active_batches: Dict[str, BatchVideoStatus] = {}
        self.batch_lock = threading.Lock()

        # Queue plumbing — one batch runs at a time, the rest stack up.
        self.batch_queue: "queue.Queue[tuple]" = queue.Queue()
        self.cancel_events: Dict[str, threading.Event] = {}
        # Running batches asked to pause: they stop after the clip in progress.
        self._pause_requested: set = set()
        self.queue_order: List[str] = []  # batch_ids in submission order, oldest first
        self._running_batch_id: Optional[str] = None

        self.video_generator = get_video_generator()
        self.service_available = getattr(self.video_generator, 'service_available', True)
        # Edge graceful: on no-GPU, batch video (which uses offline or Comfy) will inherit unavailable with reason from underlying generator.
        _get_video_logger()  # Initialize dedicated log file

        # Single daemon worker drains the queue. GPU coordinator stays as
        # defense-in-depth inside _run_batch.
        self._worker_thread = threading.Thread(
            target=self._queue_worker, daemon=True, name="batch-video-worker"
        )
        self._worker_thread.start()

        # A clip's render steps move the batch's own job (job:event video_gen).
        try:
            from backend.utils.unified_progress_system import get_unified_progress
            get_unified_progress().add_listener(self._on_progress_event)
        except Exception as e:  # noqa: BLE001 - the batch renders without it
            logger.debug(f"BatchVideoGenerator: no progress listener: {e}")

        # Only the API process resumes on-disk batches. Celery, the MCP stdio
        # server and ad-hoc scripts construct this class too; if they restored,
        # every restart would render the same batch from two PIDs into one dir.
        if self._restore_allowed():
            self._restore_pending_batches()
        else:
            logger.info("BatchVideoGenerator: restore-on-start skipped in this process")

        logger.debug(f"BatchVideoGenerator initialized - Service available: {self.service_available}")

    @staticmethod
    def _restore_allowed() -> bool:
        if os.environ.get("GUAARDVARK_VIDEO_RESTORE_ON_START", "1") != "1":
            return False
        if os.environ.get("CELERY_WORKER_MODE", "").lower() == "true":
            return False
        if os.environ.get("GUAARDVARK_MCP_PROCESS") == "1":
            return False
        return True

    def _restore_pending_batches(self) -> None:
        """Re-enqueue batches left queued/running on disk after a process restart."""
        from backend.services.output_registration import iter_batch_dirs
        restored = 0
        try:
            for batch_dir in iter_batch_dirs(self.base_output_dir):
                metadata_file = batch_dir / "batch_metadata.json"
                try:
                    with open(metadata_file, "r") as f:
                        data = json.load(f)
                except Exception:
                    continue

                status = data.get("status")
                batch_id = data.get("batch_id") or batch_dir.name
                if status == "paused":
                    # Stays paused across a restart, listed so it can be resumed.
                    loaded = self.get_batch_status(batch_id)
                    if loaded is not None:
                        with self.batch_lock:
                            self.active_batches.setdefault(batch_id, loaded)
                            if batch_id not in self.queue_order:
                                self.queue_order.append(batch_id)
                    continue
                if status not in self._ACTIVE_STATUSES:
                    continue

                with self.batch_lock:
                    if batch_id in self.active_batches:
                        continue

                self._stop_leftover_prompts(batch_id)
                if not data.get("retry_data"):
                    logger.warning("Cannot restore batch %s: no retry_data", batch_id)
                    if status in ("running", "processing"):
                        data["status"] = "error"
                        data["error"] = "Interrupted by server restart (no retry_data to resume)"
                        data["end_time"] = datetime.now().isoformat()
                        try:
                            with open(metadata_file, "w") as f:
                                json.dump(data, f, indent=2)
                        except Exception:
                            pass
                    continue
                try:
                    if self._enqueue_from_disk(batch_id, batch_dir, data):
                        restored += 1
                except Exception as e:
                    logger.warning("Failed to restore batch %s: %s", batch_id, e)
        except Exception as e:
            logger.warning("Failed to scan for pending batches: %s", e)

        if restored:
            logger.info("Restored %d pending video batch(es) from disk", restored)

    def _stop_leftover_prompts(self, batch_id: str) -> None:
        """Stop the prompts the previous process left in ComfyUI for this batch.

        A backend restart leaves the clip it was rendering in ComfyUI with
        nobody waiting for it: the restored batch would wait for the GPU its
        own leftover prompt holds, show "queued" while ComfyUI renders, and
        render the clip again once the unread one finishes. Only prompts tagged
        with this batch's owner are stopped. Never raises.
        """
        try:
            stopped = self.video_generator.interrupt(owner=job_owner("video_batch", batch_id))
        except Exception as e:  # noqa: BLE001
            logger.warning("Could not look for leftover ComfyUI prompts of %s: %s", batch_id, e)
            return
        if stopped:
            logger.warning(
                "Batch %s: stopped the ComfyUI prompt(s) the previous process left for it; "
                "the clip is rendered again from the start", batch_id)

    def _enqueue_from_disk(self, batch_id: str, batch_dir: Path, data: Dict) -> bool:
        """Queue a batch again from its saved request, at the back of the line.
        The clips it already finished keep their results and are not rendered
        again. Used after a restart and when a paused batch is resumed."""
        rd = data.get("retry_data") or {}
        params = dict(rd.get("params") or {})
        params["batch_id"] = batch_id
        item_ids = list(rd.get("item_ids") or [])
        if item_ids:
            params["item_ids"] = item_ids
            params["carried_results"] = _finished_results(data.get("results"), item_ids, batch_dir)
        mode = rd.get("mode")
        if mode == "text":
            prompts = rd.get("prompts") or []
            if not prompts:
                return False
            self.start_batch_from_prompts(prompts=prompts, **params)
        elif mode == "image":
            image_paths = rd.get("image_paths") or []
            if not image_paths:
                return False
            prompt = rd.get("prompt", "") or ""
            if prompt:
                params["prompt"] = prompt
            self.start_batch_from_images(image_paths=image_paths, **params)
        else:
            logger.warning("Cannot restore batch %s: unknown mode %s", batch_id, mode)
            return False
        return True

    def _queue_worker(self) -> None:
        """Pulls one batch off the queue at a time. Bouncer at the GPU door."""
        while True:
            try:
                batch_request, status = self.batch_queue.get()
            except Exception as e:
                logger.error(f"Queue worker get() failed: {e}")
                continue

            try:
                if self._skip_if_paused(batch_request.batch_id, status):
                    continue
                if self._skip_if_cancelled(batch_request.batch_id, status):
                    continue

                self._running_batch_id = batch_request.batch_id
                self._run_batch(batch_request, status)
            except Exception as e:
                logger.error(f"Queue worker crashed on batch {batch_request.batch_id}: {e}")
                from backend.services.job_operation_gate import classify_render_exception
                status.status = "error"
                status.error = str(e)
                status.error_kind = classify_render_exception(e).value
                status.end_time = datetime.now()
                self._save_metadata(status)
            finally:
                self._running_batch_id = None
                self._close_open_renders(status)
                with self.batch_lock:
                    if batch_request.batch_id in self.queue_order:
                        # Keep completed batches in queue_order for /queue snapshot
                        # so the UI can show recent history. _cleanup_stale_batches
                        # already trims old data.
                        pass

    def _skip_if_paused(self, batch_id: str, status: "BatchVideoStatus") -> bool:
        """True for a queue entry that must not render: its batch was paused
        while it waited, or was paused and resumed, which put a fresh entry
        further back and left this one behind."""
        with self.batch_lock:
            current = self.active_batches.get(batch_id)
        if current is not status:
            logger.info(f"Skipped superseded queue entry for batch {batch_id}")
            return True
        if status.status == "paused":
            logger.info(f"Skipped paused batch {batch_id}")
            return True
        return False

    def _pause_wanted(self, batch_id: str) -> bool:
        with self.batch_lock:
            return batch_id in self._pause_requested

    def _mark_paused(self, status: "BatchVideoStatus") -> None:
        """The batch has stopped and holds no GPU; its finished clips stay."""
        with self.batch_lock:
            self._pause_requested.discard(status.batch_id)
        status.status = "paused"
        status.metadata = dict(status.metadata or {})
        status.metadata.pop("pause_requested", None)
        status.metadata.pop("gpu_wait_reason", None)
        status.metadata.pop("idle_services", None)
        status.current_item = None
        self._save_metadata(status)
        logger.info(f"Batch {status.batch_id} paused "
                    f"({status.completed_videos} of {status.total_videos} clips done)")

    def _skip_if_cancelled(self, batch_id: str, status: "BatchVideoStatus") -> bool:
        """The worker's check as it dequeues a batch: True when the batch was
        cancelled while it waited, in which case it is marked and not rendered.

        The cancel event is the only thing that tells the worker to skip, so
        it must outlive everything else (Clear Completed included) until the
        worker has dequeued the batch; it is consumed here.
        """
        with self.batch_lock:
            cancel_event = self.cancel_events.get(batch_id)
        if not (cancel_event and cancel_event.is_set()):
            return False
        status.status = "cancelled"
        status.error_kind = RenderErrorKind.CANCELLED.value
        status.end_time = datetime.now()
        if not status.error:
            status.error = "Cancelled before start"
        self._save_metadata(status)
        with self.batch_lock:
            self.cancel_events.pop(batch_id, None)
        logger.info(f"Skipped cancelled batch {batch_id}")
        return True

    @staticmethod
    def _extract_thumbnail(video_path: Path, thumbnail_path: Path) -> bool:
        """Extract the first frame from a video as a JPEG thumbnail using ffmpeg."""
        try:
            thumbnail_path.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    "ffmpeg", "-i", str(video_path),
                    "-vf", "select=eq(n\\,0)",
                    "-frames:v", "1",
                    "-q:v", "2",
                    "-y", str(thumbnail_path),
                ],
                capture_output=True,
                timeout=30,
            )
            if thumbnail_path.exists() and thumbnail_path.stat().st_size > 0:
                logger.info(f"Extracted thumbnail: {thumbnail_path}")
                return True
            return False
        except Exception as e:
            logger.warning(f"Failed to extract thumbnail: {e}")
            return False

    def _get_batch_dir(self, batch_id: str) -> Path:
        """The batch's folder: Videos/<batch_id>, or wherever it was moved
        under Videos/. A new batch gets Videos/<batch_id>."""
        direct = contained(self.base_output_dir, batch_id)
        if (direct / "batch_metadata.json").is_file():
            return direct
        from backend.services.output_registration import find_batch_dir
        return find_batch_dir(self.base_output_dir, direct.name) or direct

    def _attach_quality_metrics(
        self,
        batch_result: BatchVideoResult,
        *,
        video_path: str,
        expected: Optional[Dict] = None,
        keyframe_path: Optional[str] = None,
        cinematic: bool = False,
        high_consistency: bool = False,
        interpolation: Optional[int] = None,
    ) -> None:
        """Quality record for a completed clip (never raises / never fails the item).

        ``video_path`` is the clip's absolute path. See clip_quality_record for
        what is checked; a flag holds the clip for review (review_hold). The VLM
        review runs for cinematic and high-consistency runs."""
        quality = clip_quality_record(
            video_path, expected=expected, keyframe_path=keyframe_path,
            cinematic=cinematic, vlm_review=bool(high_consistency or cinematic),
            interpolation=interpolation,
        )
        if quality is None:
            return
        from backend.services.video_consistency_metrics import annotate_asset, review_hold

        batch_result.metadata = dict(batch_result.metadata or {})
        batch_result.metadata["quality"] = quality
        batch_result.review = review_hold(quality)
        try:
            annotate_asset(video_path, {"quality": quality})
        except Exception:
            pass

    @staticmethod
    def _held_video_files(status: BatchVideoStatus, batch_dir: Path) -> set:
        """Absolute paths of the clips whose review state is still "needs review"."""
        from backend.services.video_consistency_metrics import NEEDS_REVIEW
        from backend.services.comfyui_video_generator import resolve_generated_video_path
        return {
            resolve_generated_video_path(r, batch_dir).resolve()
            for r in status.results
            if r.video_path and (r.review or {}).get("state") == NEEDS_REVIEW
        }

    @staticmethod
    def _clip_prompts(status: BatchVideoStatus) -> Dict[str, str]:
        """The prompt each finished clip was rendered from, by file name, from the batch's retry data
        (prompts paired with item ids), so its Documents row can be found by what it shows."""
        data = status.retry_data or {}
        ids = data.get("item_ids") or []
        prompts = data.get("prompts") or []
        by_item = {i: p for i, p in zip(ids, prompts) if p}
        if data.get("prompt"):
            by_item.update({i: data["prompt"] for i in ids if i not in by_item})
        out: Dict[str, str] = {}
        for r in status.results or []:
            if r.success and r.video_path and by_item.get(r.item_id):
                out[Path(r.video_path).name] = by_item[r.item_id]
        return out

    def _register_videos(self, status: BatchVideoStatus, videos: List[Path], model: Optional[str]) -> None:
        """Register clips into the Documents/Files system. Never raises."""
        if not videos:
            return
        batch_id = status.batch_id
        try:
            from flask import current_app
            from backend.services.output_registration import ensure_folder_for_dir, register_file
            try:
                app = current_app._get_current_object()
            except RuntimeError:
                # Worker thread has no request context — grab the singleton
                # instead of rebuilding the entire Flask app from scratch.
                from backend.app import get_or_create_app
                app = get_or_create_app()
            with app.app_context():
                try:
                    ensure_folder_for_dir(self._get_batch_dir(batch_id))
                    # What the clip is and who made it travels with the
                    # Document: the editor keeps a soundtrack it knows is
                    # there, and publishing can carry the attribution the
                    # model's license asks for.
                    file_meta = {"source": "batch_generation", "batch_id": batch_id, "model": model}
                    try:
                        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
                        lic = (VIDEO_MODEL_REGISTRY.get(model) or {}).get("license") or {}
                        if lic.get("attribution"):
                            file_meta["attribution"] = lic["attribution"]
                    except Exception:
                        pass
                    audio_clips = {
                        Path(r.video_path).name for r in status.results
                        if r.success and r.video_path and (r.metadata or {}).get("has_audio") == "1"
                    }
                    prompts = self._clip_prompts(status)
                    meta = status.metadata or {}
                    scope = {k: meta[k] for k in ("chat_session_id", "project_id") if meta.get(k) not in (None, "")}
                    for vid_file in videos:
                        clip_meta = {**file_meta, "has_audio": vid_file.name in audio_clips}
                        if prompts.get(vid_file.name):
                            clip_meta["prompt"] = prompts[vid_file.name]
                        register_file(
                            physical_path=str(vid_file),
                            folder_name="Videos",
                            subfolder_name=batch_id,
                            file_metadata=clip_meta,
                            scope=scope or None,
                        )
                    logger.info(f"Registered batch {batch_id} videos into Documents system")
                finally:
                    from backend.models import db as _db
                    _db.session.remove()
        except Exception as reg_err:
            logger.error(f"Failed to register batch videos: {reg_err}")

    def _find_result(self, batch_id: str, item_id: str):
        """(status, result) for a finished clip, or (status, None) / (None, None)."""
        status = self.get_batch_status(batch_id)
        if status is None:
            return None, None
        for r in status.results:
            if r.item_id == item_id:
                return status, r
        return status, None

    def approve_item(self, batch_id: str, item_id: str) -> Optional[BatchVideoResult]:
        """A person has looked at a held clip and keeps it.

        The review state becomes "approved" (the reasons stay on record) and the
        clip gets the registration it was held back from. None when the batch or
        clip is unknown; a clip that was never held is returned unchanged.
        """
        from backend.services.video_consistency_metrics import NEEDS_REVIEW
        status, result = self._find_result(batch_id, item_id)
        if result is None:
            return None
        if (result.review or {}).get("state") != NEEDS_REVIEW:
            return result
        result.review = {**result.review, "state": "approved",
                         "approved_at": datetime.now().isoformat()}
        self._save_metadata(status)
        batch_dir = Path(status.output_dir or self._get_batch_dir(batch_id))
        if result.video_path:
            from backend.services.comfyui_video_generator import resolve_generated_video_path
            clip = resolve_generated_video_path(result, batch_dir)
            if clip.is_file():
                model = ((status.retry_data or {}).get("params") or {}).get("model")
                self._register_videos(status, [clip], model)
        return result

    def rerender_item(self, batch_id: str, item_id: str, *, seed: Optional[int] = None,
                      mark_review: bool = True, better: Optional[str] = None) -> Optional[BatchVideoStatus]:
        """Render one clip again as a new batch, with the batch's saved settings.

        A held clip's re-render (the default) takes a fresh seed and marks the
        original "rerendered". The Media page's Regenerate passes
        ``mark_review=False``, and ``seed`` when the same take is wanted.
        ``better`` is one of the clip's ``better_renders``: a lip-sync clip made
        again on its own seed, in full or at the larger size.

        Raises ValueError when the batch kept no settings to render from, or
        when the clip has no such better render.
        Returns None when the batch or clip is unknown.
        """
        status, result = self._find_result(batch_id, item_id)
        if result is None:
            return None
        rd = status.retry_data or {}
        ids = list(rd.get("item_ids") or [])
        if item_id not in ids:
            raise ValueError("this batch did not keep the settings to re-render one clip")
        index = ids.index(item_id)
        params = dict(rd.get("params") or {})
        if better:
            params.update(self._better_render_params(status, result, better))
            mark_review = False
        else:
            params["seed"] = seed  # None: a new seed, since the same one renders the same clip
            # These belong to the seed the clip was made with.
            params["metadata"] = {k: v for k, v in (params.get("metadata") or {}).items()
                                  if k not in (LIP_SYNC_TAKE, LIP_SYNC_ONE_TAKE)}
        params["metadata"] = {**dict(params.get("metadata") or {}),
                              "rerender_of": {"batch_id": batch_id, "item_id": item_id}}
        for key in ("guides", "last_frame_paths"):
            per_item = list(params.get(key) or [])
            params[key] = per_item[index:index + 1]
        if rd.get("mode") == "image":
            image_paths = rd.get("image_paths") or []
            if index >= len(image_paths):
                raise ValueError("this batch did not keep the image for that clip")
            prompt = rd.get("prompt") or ""
            if prompt:
                params["prompt"] = prompt
            new_status = self.start_batch_from_images(image_paths=[image_paths[index]], **params)
        else:
            prompts = rd.get("prompts") or []
            if index >= len(prompts):
                raise ValueError("this batch did not keep the prompt for that clip")
            new_status = self.start_batch_from_prompts(prompts=[prompts[index]], **params)
        if mark_review:
            result.review = {**(result.review or {}), "state": "rerendered",
                             "rerender_batch_id": new_status.batch_id,
                             "rerendered_at": datetime.now().isoformat()}
            self._save_metadata(status)
        return new_status

    @staticmethod
    def better_renders(params: Dict, result: "BatchVideoResult") -> List[str]:
        """What a finished lip-sync clip can still be made into, on the same
        picture, voice and seed: "full" (a quick clip at the talking model's
        ``full_render`` settings) and "cinema" (that take drawn again at its
        ``redraw`` size). Empty for every other clip."""
        from backend.services.film_talking_shots import TalkingShotGenerator
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY

        made, asked = result.metadata or {}, params.get("metadata") or {}
        entry = VIDEO_MODEL_REGISTRY.get(params.get("model")) or {}
        if not (result.success and result.video_path and asked.get(LIP_SYNC_OPTION)) or made.get("seed") is None:
            return []
        if (made.get("cinema") or {}).get("width"):
            return []
        steps = made.get("steps") or TalkingShotGenerator(
            speed_profile=params.get("speed_profile"),
            steps=params.get("num_inference_steps") if asked.get("steps_explicit") else None).render_steps()
        out = []
        if entry.get("full_render") and steps < int(entry.get("min_steps") or 0):
            out.append("full")
        if entry.get("redraw"):
            out.append("cinema")
        return out

    def _better_render_params(self, status: "BatchVideoStatus", result: "BatchVideoResult", better: str) -> Dict:
        """The changes to a clip's saved settings that make it into ``better``,
        with the page's own fields, so Adjust & Retry shows what ran. A clip
        that is already a full render is drawn larger as it is; a quick one
        renders in full first."""
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY

        params = (status.retry_data or {}).get("params") or {}
        can = self.better_renders(params, result)
        if better not in can:
            raise ValueError("this clip has no such better render")
        seed = int(result.metadata["seed"])
        metadata = {k: v for k, v in (params.get("metadata") or {}).items()
                    if k not in (LIP_SYNC_TAKE, LIP_SYNC_CINEMA)}
        metadata[LIP_SYNC_ONE_TAKE] = {"frames": result.metadata.get("take_frames")}
        changes: Dict = {"seed": seed}
        panel = params.get("ui_config")
        panel = dict(panel) if isinstance(panel, dict) else None
        if panel is not None:
            panel["advancedParams"] = {**(panel.get("advancedParams") or {}), "seed": str(seed)}
        if "full" in can:
            spec = VIDEO_MODEL_REGISTRY[params["model"]]["full_render"]
            changes.update(speed_profile=spec["speed_profile"], num_inference_steps=int(spec["steps"]))
            metadata["steps_explicit"] = True
            if panel is not None:
                panel.update(lipSyncProfile=spec["speed_profile"], lipSyncSteps=str(spec["steps"]))
        if better == "cinema":
            metadata[LIP_SYNC_CINEMA] = True
            if "full" not in can:
                metadata[LIP_SYNC_TAKE] = str(Path(status.output_dir) / result.video_path)
            if panel is not None:
                panel["lipSyncProfile"] = "cinema"
        changes["metadata"] = metadata
        if panel is not None:
            changes["ui_config"] = panel
        return changes

    @staticmethod
    def _expected_output(gen_request: VideoGenerationRequest) -> Dict:
        """Size and length the MP4 should have, from the request as generate_video
        resolved it: upscale doubles the frame, RIFE multiplies the length, and a
        model may move the length by one step of its frame grid."""
        from backend.services.video_consistency_metrics import expected_output_frames, frame_grid_step
        from backend.services.video_model_registry import model_capabilities

        scale = 2 if (gen_request.metadata or {}).get("upscale") else 1
        interp = max(1, int(gen_request.interpolation_multiplier or 1))
        step = frame_grid_step((model_capabilities(gen_request.model) or {}).get("frame_rule"))
        return {
            "expected_width": int(gen_request.width) * scale,
            "expected_height": int(gen_request.height) * scale,
            "expected_frames": expected_output_frames(gen_request.duration_frames, interp),
            "frame_tolerance": step * interp,
        }

    @staticmethod
    def _compute_progress_pct(batch_status: BatchVideoStatus) -> int:
        total = max(1, int(batch_status.total_videos or 1))
        done = int(batch_status.completed_videos or 0) + int(batch_status.failed_videos or 0)
        pct = int(round(100.0 * done / total))
        # Stage hints while an item is in flight (before completed_videos bumps).
        stage = (batch_status.stage or "").lower()
        if stage == "gpu_wait":
            return min(pct, 2)
        if stage in ("storyboard", "director"):
            return max(pct, 5)
        if stage == "keyframe":
            return max(pct, min(95, pct + 5))
        if stage == "generate":
            return max(pct, min(99, pct + 1))
        if stage == "post":
            # The clip in hand has rendered; only its checks remain.
            return max(pct, min(99, int(round(100.0 * (done + 1) / total)) - 1))
        if stage == "register":
            return max(pct, 98)
        if stage == "done" or batch_status.status in ("completed", "error", "cancelled"):
            return 100 if batch_status.status == "completed" else min(100, max(pct, 1))
        return min(100, max(0, pct))

    def _set_stage(
        self,
        batch_status: BatchVideoStatus,
        stage: str,
        *,
        current_item: Optional[str] = None,
        save: bool = True,
    ) -> None:
        batch_status.stage = stage
        if current_item is not None:
            batch_status.current_item = current_item
        batch_status.progress_pct = self._compute_progress_pct(batch_status)
        if save:
            self._save_metadata(batch_status)

    def _save_metadata(self, batch_status: BatchVideoStatus) -> None:
        try:
            batch_dir = Path(batch_status.output_dir or self._get_batch_dir(batch_status.batch_id))
            batch_dir.mkdir(parents=True, exist_ok=True)
            metadata_file = batch_dir / "batch_metadata.json"
            batch_status.progress_pct = self._compute_progress_pct(batch_status)
            serializable = asdict(batch_status)
            # Convert datetime to isoformat
            if batch_status.start_time:
                serializable["start_time"] = batch_status.start_time.isoformat()
            if batch_status.end_time:
                serializable["end_time"] = batch_status.end_time.isoformat()
            # Written to a temp file and swapped in, so the page polling this
            # file never reads it half-written. The render thread and a request
            # (pause, cancel, rename) can save the same batch at once: each
            # writes its own temp file, one at a time.
            tmp_file = metadata_file.with_suffix(f".json.{threading.get_ident()}.tmp")
            with _METADATA_WRITE_LOCK:
                with open(tmp_file, "w") as f:
                    json.dump(serializable, f, indent=2)
                os.replace(tmp_file, metadata_file)

            try:
                from backend.socketio_instance import socketio
                # The event name matches frontend expectations and uses the batch_id as the room
                socketio.emit("video_batch:update", serializable, room=batch_status.batch_id)
            except Exception as e:
                logger.debug(f"Failed to emit WebSocket update for batch {batch_status.batch_id}: {e}")

            self._emit_canonical_job_event(batch_status)

        except Exception as e:  # pragma: no cover - best effort
            logger.warning(f"Failed to save batch metadata: {e}")

    def _apply_director(self, batch_request: BatchVideoRequest) -> None:
        """Rewrite each text item's prompt via the Video Director (cinematic enrichment).

        Mutates ``batch_request.items[*].prompt`` in place and disables the lighter
        downstream enhancer (the director already produced a full shot prompt, so the
        generic boilerplate would just dilute it). Never raises — on any failure the
        original prompts stand and generation proceeds unchanged."""
        try:
            from backend.services.director_service import plan, DirectorBrief, DirectorMode
            text_items = [it for it in batch_request.items if (it.prompt or "").strip()]
            if not text_items:
                return
            style = (batch_request.metadata or {}).get("look_and_feel") or batch_request.prompt_style
            result = plan(DirectorBrief(
                mode=DirectorMode.PROMPT_LIST,
                prompts=[it.prompt for it in text_items],
                style=style,
                extra_guidance=getattr(batch_request, "director_guidance", None),
            ))
            # Map shots back to the per-item string list (count-preserving on success; empty
            # on a hard director failure → originals stand via the zip below).
            directed = [s.prompt for s in result.shots]
            changed = 0
            for it, new_prompt in zip(text_items, directed):
                if new_prompt and new_prompt.strip() and new_prompt.strip() != (it.prompt or "").strip():
                    it.prompt = new_prompt.strip()
                    changed += 1
            # Director output is already a complete cinematic prompt; don't double-enhance.
            # Only when it actually produced one: media_director hands the ORIGINALS back on
            # failure (and plan() hands back nothing), and switching the light enhancer off
            # on top of that shipped raw prompts with no enhancement at all.
            if changed:
                batch_request.enhance_prompt = False
                logger.info(
                    f"Video Director enhanced {changed}/{len(text_items)} prompt(s) for batch "
                    f"{batch_request.batch_id}"
                )
            else:
                logger.warning(
                    f"Director returned no rewrites for batch {batch_request.batch_id} "
                    f"({(result.diagnostics or {}).get('reason', 'originals returned')}); "
                    f"prompts and the light enhancer stand as they were."
                )
        except Exception as e:  # noqa: BLE001 — director must never fail a render
            logger.warning(f"Director pass skipped for batch {batch_request.batch_id} (non-fatal): {e}")

    def _apply_storyboard(self, batch_request: BatchVideoRequest) -> bool:
        """Expand a single concept into one connected shot per item.

        Mutates each item's prompt in place with the Storyboard agent's output and turns
        off the lighter downstream enhancer (the shots are already full cinematic prompts).
        Never raises — on failure the placeholder prompts (the raw concept) stand.
        Returns True when the shots replaced the placeholders."""
        try:
            from backend.services.director_service import plan, DirectorBrief, DirectorMode
            concept = (batch_request.storyboard_concept or "").strip()
            n = len(batch_request.items)
            if not concept or n == 0:
                return False
            style = (batch_request.metadata or {}).get("look_and_feel") or batch_request.prompt_style
            result = plan(DirectorBrief(
                mode=DirectorMode.CONCEPT_EXPANSION,
                concept=concept, num_shots=n, style=style,
                extra_guidance=getattr(batch_request, "director_guidance", None),
            ))
            shots = [s.prompt for s in result.shots]
            changed = 0
            for it, shot in zip(batch_request.items, shots):
                if shot and shot.strip():
                    if shot.strip() != (it.prompt or "").strip():
                        changed += 1
                    it.prompt = shot.strip()
            # Same rule as the director pass: the fallback is "the concept, n times",
            # which is not a storyboard and must not switch the enhancer off.
            if changed:
                batch_request.enhance_prompt = False
                logger.info(
                    f"Storyboard expanded one concept into {len(shots)} shot(s) for batch "
                    f"{batch_request.batch_id}"
                )
            else:
                logger.warning(
                    f"Storyboard returned no shots beyond the concept for batch "
                    f"{batch_request.batch_id}; placeholder prompts and the light enhancer stand."
                )
            return bool(changed)
        except Exception as e:  # noqa: BLE001 — storyboard must never fail a render
            logger.warning(f"Storyboard expansion skipped for batch {batch_request.batch_id} (non-fatal): {e}")
            return False

    def _record_storyboard_shots(self, status: "BatchVideoStatus", batch_request: BatchVideoRequest) -> None:
        """Write the planned shots into retry_data so a retry, a re-render or a
        restart renders these shots, not a fresh plan (or the raw concept N times)."""
        rd = status.retry_data or {}
        ids = list(rd.get("item_ids") or [])
        prompts = list(rd.get("prompts") or [])
        if rd.get("mode") != "text" or len(ids) != len(prompts):
            return
        shot_by_id = {it.id: it.prompt for it in batch_request.items}
        rd["prompts"] = [shot_by_id.get(iid, p) for iid, p in zip(ids, prompts)]
        params = rd.setdefault("params", {})
        params["storyboard_concept"] = None
        params["enhance_prompt"] = False
        self._save_metadata(status)

    def _render_with_retries(self, gen_request, cancel_event, item_id: str):
        """Render one clip. With GUAARDVARK_VIDEO_AUTO_RETRY on, a failure whose
        kind job_types.RENDER_ERROR_POLICY marks retryable is rendered again
        after the policy's waits; off (the default), it renders once.

        Each attempt gets a fresh copy of the request: generate_video rewrites
        the prompt, negative and size in place, and a second pass over the
        rewritten request would enhance the prompt twice."""
        import copy

        from backend.services.job_types import retry_waits

        original = copy.deepcopy(gen_request)
        result = self.video_generator.generate_video(gen_request)
        if not auto_retry_enabled():
            return result
        attempts = 1
        for wait_s in retry_waits(result.error_kind):
            if result.success:
                break
            logger.info("Clip %s failed (%s); retrying in %.0fs (attempt %d)",
                        item_id, result.error_kind, wait_s, attempts + 1)
            if cancel_event is not None and cancel_event.wait(wait_s):
                break
            if cancel_event is None:
                time.sleep(wait_s)
            gen_request.__dict__.update(copy.deepcopy(original).__dict__)
            result = self.video_generator.generate_video(gen_request)
            attempts += 1
            if not retry_waits(result.error_kind):
                break  # succeeded, or failed in a way a retry cannot fix
        result.metadata = dict(result.metadata or {})
        result.metadata["render_attempts"] = attempts
        return result

    def _render_lip_sync_item(self, item, batch_request, meta: Dict, batch_dir: Path,
                              cancel_event) -> BatchVideoResult:
        """One clip whose lips follow the item's voice guide, rendered as Film
        Crew renders a talking shot (film_talking_shots): the voice is laid on
        the clip and its lip-sync record goes on the result. Raises when the
        clip cannot be rendered."""
        from backend.services import film_talking_shots as talking
        from backend.services import lip_sync_score
        from backend.services import video_adapter_choices

        voice = next((g.get("path") for g in (item.guides or [])
                      if isinstance(g, dict) and g.get("kind") == "audio" and g.get("path")), None)
        if not item.image_path or not voice:
            raise RuntimeError("Lip sync needs a start image and a voice clip.")
        batch_meta = batch_request.metadata or {}
        generator = talking.TalkingShotGenerator(
            {talking.LIP_SYNC_CHECK_KEY: bool(batch_meta.get(talking.LIP_SYNC_CHECK_KEY)),
             video_adapter_choices.ENCODER_KEY: batch_request.text_encoder},
            metadata={k: meta[k] for k in ("item_id", "batch_id", "comfy_owner", "batch_controlled") if k in meta},
            speed_profile=batch_request.speed_profile,
            steps=batch_request.num_inference_steps if batch_meta.get("steps_explicit") else None,
        )
        item_dir = Path(batch_dir) / item.id
        out = item_dir / "videos" / f"lip_sync_{item.id[:8]}.mp4"
        work = item_dir / "lip_sync_work"
        seed = batch_request.seed
        if seed is None:
            seed = int.from_bytes(os.urandom(4), "big") & 0x7FFFFFFF
        shared = dict(image_path=item.image_path, prompt=item.prompt or "", voice_path=voice, output_path=str(out),
                      adapters=list(batch_request.adapters or []), seed=seed, work_dir=str(work),
                      cancelled=(cancel_event.is_set if cancel_event is not None else None))
        take = batch_meta.get(LIP_SYNC_TAKE)
        cinema = bool(batch_meta.get(LIP_SYNC_CINEMA))
        try:
            if take:
                if not Path(take).is_file():
                    raise RuntimeError("The clip to draw larger was deleted. Render the line again in Cinema quality.")
                generator.redraw_clip(take, **shared)
            else:
                one_take = batch_meta.get(LIP_SYNC_ONE_TAKE)
                generator.talking_clip(duration_seconds=0.0, with_voice=True, redraw=cinema,
                                       one_take=one_take is not None,
                                       take_frames=(one_take or {}).get("frames"), **shared)
        finally:
            # The renders the clip was cut from, and the ones a check passed over.
            shutil.rmtree(work, ignore_errors=True)
        record = generator.lip_sync_records.get(str(out))
        thumb = item_dir / "thumbnails" / f"{out.stem}_thumb.jpg"
        result_meta = {k: v for k, v in meta.items() if k in ("source", "image_path", "item_id", "batch_id",
                                                              "caption", "caption_empty")}
        result_meta["seed"] = (record or {}).get("seed", seed)
        result_meta["steps"] = generator.render_steps()
        result_meta["take_frames"] = generator.rendered_frames.get(str(out))
        if cinema:
            size = generator.entry.get("redraw") or {}
            problem = generator.redraw_problems.get(str(out))
            result_meta["cinema"] = ({"problem": problem} if problem
                                     else {"width": size.get("width"), "height": size.get("height")})
        result_meta[LIP_SYNC_OPTION] = record or {
            "state": lip_sync_score.NOT_SCORED, "checked": bool(batch_meta.get(talking.LIP_SYNC_CHECK_KEY)),
            "reason": "the lip-sync score could not be made for this clip"}
        rel = str(out.relative_to(batch_dir))
        return BatchVideoResult(
            item_id=item.id, success=True, video_path=rel, frame_paths=[rel],
            thumbnail_path=str(thumb.relative_to(batch_dir)) if self._extract_thumbnail(out, thumb) else None,
            metadata=result_meta,
        )

    @staticmethod
    def _to_i2v_model(model: Optional[str]) -> str:
        """The model that animates the cinematic keyframe.

        A model that takes a first frame itself (LTX, MiniMax H3, Wan 5B TI2V,
        any *-i2v) keeps the job; a pure T2V model hands it to its same-family
        I2V sibling. Only an unknown model falls back to DEFAULT_I2V_MODEL. The
        old rule swapped anything without "i2v" in its id for Wan 14B, so a
        person who picked LTX or MiniMax got a Wan render."""
        from backend.services.video_model_registry import i2v_model_for
        return i2v_model_for(model or "")

    def _generate_keyframe_still(self, *, prompt: str, width: int, height: int,
                                 out_path: str, seed: int,
                                 keyframe_model: Optional[str] = None,
                                 loras: Optional[list] = None,
                                 subject_ids: Optional[list] = None,
                                 lora_strength: float = 0.25,
                                 keep_warm: bool = False,
                                 training_resolution: Optional[int] = None,
                                 require_cast: bool = False,
                                 image_loras: Optional[list] = None) -> Optional[str]:
        """Cinematic mode: render a keyframe still, then free VRAM for I2V.

        ``image_loras`` (``[{"id", "strength"?}]``) are the person's own image
        LoRAs for the still (image_lora_choices); they load beside the cast's.

        Character LoRAs bake identity into THIS still (Wan/Cog cannot apply them).
        Prefer subject_ids so identity core + train base match Cast generate.

        Returns the still's path. A still that cannot be drawn raises
        RuntimeError with the reason; the clip is never rendered as plain
        text-to-video in its place. A still stopped with its batch raises
        RenderStopped.
        """
        from backend.services.gpu_resource_policy import RenderStopped
        try:
            from backend.services.gpu_resource_policy import free_comfyui_vram
            import os
            _long = int(os.environ.get("GUAARDVARK_KEYFRAME_LONG", "1024"))
            if training_resolution:
                try:
                    _min_from_train = max(512, int(int(training_resolution) * 4 / 3))
                    _long = max(_long, _min_from_train)
                except Exception:
                    pass
            _long = max(512, (_long // 16) * 16)
            _ar = (float(width) / float(height)) if height else 1.0
            if width >= height:
                w, h = _long, int(round(_long / _ar))
            else:
                w, h = int(round(_long * _ar)), _long
            w = max(256, (w // 16) * 16)
            h = max(256, (h // 16) * 16)
            sids = [int(x) for x in (subject_ids or []) if str(x).strip()]
            lora_list = list(loras or [])
            has_cast = bool(sids or lora_list)
            extras = []
            if image_loras:
                from backend.services import image_lora_choices
                families, refusal = image_lora_choices.request_families(
                    keyframe_model or DEFAULT_KEYFRAME_MODEL, sids, lora_list, default_family=None)
                if refusal:
                    raise RuntimeError(refusal)
                family = families[0] if families else None
                extras, lora_err = image_lora_choices.resolved(image_loras, family)
                if lora_err:
                    raise RuntimeError(lora_err)
                prompt = image_lora_choices.with_trigger_words(prompt, image_loras, family)
            if has_cast or extras:
                from backend.services.character_still_pipeline import render_character_still
                # Raw scene prompt — pipeline applies identity core when subjects resolve.
                still_res = render_character_still(
                    prompt,
                    subject_ids=sids or None,
                    lora_paths=lora_list or None,
                    include_bible=True,  # vision bible pins costume for keyframes
                    source="video",
                    width=w,
                    height=h,
                    seed=int(seed),
                    output_path=out_path,
                    # The cast's strength, when there is a cast; a still with
                    # only the person's LoRAs loads each at its own.
                    lora_strength=lora_strength if has_cast else None,
                    keep_pipeline=keep_warm,
                    extra_loras=extras or None,
                )
                if (still_res.metadata or {}).get("stopped"):
                    raise RenderStopped("while its keyframe still rendered")
                if not still_res.success:
                    logger.error(
                        "Cast keyframe still failed: %s (lock=%r family=%s)",
                        still_res.error,
                        (still_res.metadata or {}).get("lock_prefix"),
                        (still_res.metadata or {}).get("family"),
                    )
                    raise RuntimeError(still_res.error or "The Cast keyframe still was not drawn.")
                else:
                    still = still_res.image_path
                    logger.info(
                        "Cast keyframe still ok: family=%s strength=%s lock=%r",
                        (still_res.metadata or {}).get("family"),
                        (still_res.metadata or {}).get("lora_strength"),
                        ((still_res.metadata or {}).get("lock_prefix") or "")[:100],
                    )
            else:
                from backend.services.comfyui_image_generator import ComfyUIImageGenerator
                model = keyframe_model or DEFAULT_KEYFRAME_MODEL
                if str(model).lower() in ("from-lora", "from_lora", "auto"):
                    model = DEFAULT_KEYFRAME_MODEL
                blocked = keyframe_refusal({"cinematic_keyframe": True, "metadata": {"keyframe_model": model}})
                if blocked:
                    raise RuntimeError(blocked["error"])
                steps = 8 if "flux" in model.lower() else 30
                still = ComfyUIImageGenerator(lora_strength=lora_strength).generate_image(
                    prompt=prompt,
                    loras=None,
                    output_path=out_path,
                    width=w,
                    height=h,
                    seed=int(seed),
                    steps=steps,
                    model=model,
                )
            if not keep_warm:
                try:
                    free_comfyui_vram()
                except Exception:
                    pass
            if not still or not Path(still).exists():
                raise RuntimeError(
                    "The keyframe still was not drawn (the image render returned no picture), so this "
                    "clip was not rendered. Turn Keyframe → I2V off to render it from the prompt alone.")
            return still
        except (RuntimeError, RenderStopped):
            raise
        except Exception as e:  # noqa: BLE001
            if require_cast:
                raise
            logger.warning("Keyframe still failed: %s", e)
            raise RuntimeError(
                f"The keyframe still could not be drawn ({e}), so this clip was not rendered. "
                "Turn Keyframe → I2V off to render it from the prompt alone.") from e

    def _run_batch(self, batch_request: BatchVideoRequest, status: BatchVideoStatus) -> None:
        # Serial background queue: retry a busy/resident refusal with backoff
        # until the deadline; a capacity refusal is terminal. Eviction belongs to
        # gpu_session once it has won the slot — this loop never reclaims.
        from backend.services.gpu_resource_policy import gpu_session, vram_probe_snapshot
        from backend.services.job_operation_gate import (
            GpuBusyError,
            GpuCapacityError,
            get_gate,
            gpu_wait_message,
            ram_wait_idle_services,
        )
        from backend.services.job_types import JobKind
        from backend.services.video_model_registry import admission_vram_mb

        slot_id = f"video_render:batch_{batch_request.batch_id}"
        vram_mb = admission_vram_mb(batch_request.model)
        parallel_comfyui = os.environ.get(
            "GUAARDVARK_BATCH_COMFYUI_PARALLEL", ""
        ).lower() in ("1", "true", "yes")
        cancel_event = self.cancel_events.get(batch_request.batch_id)

        try:
            admit_deadline_s = float(
                os.environ.get("GUAARDVARK_VIDEO_VRAM_WAIT_S", "5400")  # 90 min
            )
        except ValueError:
            admit_deadline_s = 5400.0
        admit_deadline_s = max(60.0, admit_deadline_s)

        backoff_s = 2.0
        deadline = time.time() + admit_deadline_s
        need_mb = int(vram_mb) + 1024
        last_refusal: Optional[BaseException] = None

        while True:
            if cancel_event and cancel_event.is_set():
                status.status = "cancelled"
                status.error = "Cancelled while waiting for GPU/VRAM"
                status.error_kind = RenderErrorKind.CANCELLED.value
                status.end_time = datetime.now()
                self._set_stage(status, "done", save=False)
                self._save_metadata(status)
                return
            if status.status == "paused":
                self._mark_paused(status)
                return

            snap = vram_probe_snapshot()
            wait_msg = gpu_wait_message(last_refusal, snap.get("free_mb"), need_mb)
            status.status = (status.status if status.status in ("running", "queued", "pending", "paused")
                             else "queued")
            if status.status == "pending":
                status.status = "queued"
            status.metadata = dict(status.metadata or {})
            status.metadata["gpu_wait_reason"] = wait_msg
            # The footer offers a Stop for each (idle_services.py).
            status.metadata["idle_services"] = ram_wait_idle_services(last_refusal)
            status.metadata["vram_free_mb"] = snap.get("free_mb")
            status.metadata["vram_need_mb"] = need_mb
            self._set_stage(status, "gpu_wait", current_item=None)

            try:
                with gpu_session(
                    JobKind.VIDEO_RENDER,
                    batch_request.batch_id,
                    on_busy="wait",
                    wait_timeout=120.0,
                    evict_ollama=True,
                    free_comfyui=True,
                    cross_process=True,
                    vram_estimate_mb=vram_mb,
                    require_fit=True,
                    slot_id=slot_id,
                    lease_seconds=3600,
                    cancel_event=cancel_event,
                ):
                    # Clear wait metadata once admitted.
                    status.metadata.pop("gpu_wait_reason", None)
                    status.metadata.pop("idle_services", None)
                    if status.status == "paused":
                        self._mark_paused(status)
                        return
                    self._run_batch_inner(
                        batch_request,
                        status,
                        parallel_comfyui=parallel_comfyui,
                    )
                return
            except GpuCapacityError as e:
                status.status = "error"
                status.error = f"Could not acquire GPU: {e}"
                status.error_kind = RenderErrorKind.CARD_TOO_SMALL.value
                status.end_time = datetime.now()
                self._set_stage(status, "done", save=False)
                self._save_metadata(status)
                logger.error(
                    "Batch %s capacity refuse (no retry): %s",
                    batch_request.batch_id,
                    e,
                )
                return
            except GpuBusyError as e:
                last_refusal = e
                remaining = deadline - time.time()
                if remaining <= 0:
                    status.status = "error"
                    status.error = (
                        f"Could not acquire enough free VRAM after waiting "
                        f"{int(admit_deadline_s)}s: {e}"
                    )
                    status.error_kind = RenderErrorKind.VRAM_BUSY.value
                    status.end_time = datetime.now()
                    self._set_stage(status, "done", save=False)
                    self._save_metadata(status)
                    logger.error(
                        "Batch %s VRAM wait deadline exceeded: %s",
                        batch_request.batch_id,
                        e,
                    )
                    return

                logger.warning(
                    "Batch %s VRAM resident/busy (%s) — retrying "
                    "in %.0fs (%.0fs left)",
                    batch_request.batch_id,
                    e,
                    min(backoff_s, remaining),
                    remaining,
                )

                sleep_for = min(backoff_s, max(0.5, deadline - time.time()))
                # Wake early on cancel. Still in line while asleep: see
                # JobOperationGate.waiting_for_gpu.
                end_sleep = time.time() + sleep_for
                with get_gate().waiting_for_gpu(JobKind.VIDEO_RENDER, batch_request.batch_id):
                    while time.time() < end_sleep:
                        if (cancel_event and cancel_event.is_set()) or status.status == "paused":
                            break
                        time.sleep(min(1.0, end_sleep - time.time()))
                backoff_s = min(15.0, backoff_s * 1.5)


    def _run_batch_inner(
        self,
        batch_request: BatchVideoRequest,
        status: BatchVideoStatus,
        *,
        parallel_comfyui: bool = False,
    ) -> None:
        from backend.services.gpu_resource_policy import RenderStopped, stop_scope
        cancel_event = self.cancel_events.get(batch_request.batch_id)

        def batch_stopped() -> bool:
            return bool(cancel_event and cancel_event.is_set())

        try:
            status.start_time = datetime.now()
            status.status = "running"
            self._set_stage(status, "generate", current_item=None)

            batch_dir = Path(batch_request.output_dir)
            batch_dir.mkdir(parents=True, exist_ok=True)

            # Resolve cast members (trained character LoRAs) ONCE for the batch.
            # The video model can't apply a face LoRA, so identity is baked into the
            # cinematic keyframe (family-aware via character_still_pipeline: Z-Image
            # offline / SDXL / FLUX Comfy). Selecting cast implies cinematic-keyframe.
            # Reuses cast_lock (the single source of truth, same as music-video).
            cast_lora_paths: list[str] = []
            cast_lock_prefix = ""
            cast_lora_strength = 1.0 if batch_request.lora_strength is None else batch_request.lora_strength
            cast_training_res: int = 768  # representative from subjects; used for keyframe sizing
            # Q1: an explicitly-picked approved reference still (metadata.keyframe_sample_id)
            # is animated directly as the I2V start frame — that exact 1024-class character
            # image is what makes the clip match the high-quality "Generate Character" stills.
            # Resolved once here (needs app context), consumed per-item below.
            cast_keyframe_image: Optional[str] = None
            if getattr(batch_request, "subject_ids", None):
                try:
                    from flask import current_app
                    try:
                        _app = current_app._get_current_object()
                    except RuntimeError:
                        from backend.app import get_or_create_app
                        _app = get_or_create_app()
                    with _app.app_context():
                        from backend.models import db as _db, Subject
                        from backend.services.cast_lock import subjects_to_lock, resolve_lora_strength
                        subs = [_db.session.get(Subject, int(sid)) for sid in batch_request.subject_ids]
                        subs = [s for s in subs if s]
                        try:
                            from backend.services.cast_lora_selection import select_cast_loras
                            subs = select_cast_loras(subs).subjects
                        except Exception as _sel_err:
                            # A refusal is raised again, with its message, by the keyframe render.
                            logger.info("Cast LoRA selection for video batch: %s", _sel_err)
                        cast_lora_paths, cast_lock_prefix = subjects_to_lock(
                            subs, include_bible=True)
                        # Compute representative training res from cast subjects so
                        # _generate_keyframe_still can produce appropriately scaled seeds.
                        from backend.services.lora_training_settings import settings_for_subject
                        cast_training_res = max(
                            (settings_for_subject(s)["resolution"] for s in subs if s),
                            default=768
                        )
                        # Family-aware strength from first LoRA sidecar (Z-Image ~0.9, SDXL ~0.25).
                        # Batches saved or scheduled before an unnamed strength was
                        # recorded as None carry 1.0 for it, so 1.0 still reads as
                        # "use the family default" here.
                        _override = (None if batch_request.lora_strength in (None, 1.0)
                                     else batch_request.lora_strength)
                        _strength_model = "zimage-turbo"
                        if cast_lora_paths:
                            try:
                                from backend.services.media_model_registry import resolve_inference_for_loras
                                _route = resolve_inference_for_loras(cast_lora_paths)
                                _strength_model = (
                                    _route.get("offline_model_key")
                                    or _route.get("comfy_model_tag")
                                    or _route.get("family")
                                    or "zimage-turbo"
                                )
                            except Exception:
                                pass
                        cast_lora_strength = resolve_lora_strength(_strength_model, _override)
                        # Q1: resolve an explicitly-chosen APPROVED still → I2V start frame.
                        # Defends that the sample is approved, on disk, and belongs to one of
                        # the selected subjects before trusting it.
                        kf_sid = (batch_request.metadata or {}).get("keyframe_sample_id")
                        if kf_sid:
                            from backend.models import SubjectSample as _SubjectSample
                            _samp = _db.session.get(_SubjectSample, int(kf_sid))
                            _sel_ids = [int(x) for x in batch_request.subject_ids]
                            if (_samp and _samp.approved and _samp.image_path
                                    and _samp.subject_id in _sel_ids
                                    and Path(_samp.image_path).exists()):
                                cast_keyframe_image = _samp.image_path
                                logger.info(
                                    "Batch %s: animating approved sample %s as the I2V start "
                                    "frame (%s)", batch_request.batch_id, kf_sid, _samp.image_path)
                        _db.session.remove()
                    if cast_lora_paths:
                        logger.info(
                            "Batch %s: locking %d cast LoRA(s) into cinematic keyframes "
                            "(prefix=%r, strength=%.2f)",
                            batch_request.batch_id, len(cast_lora_paths),
                            cast_lock_prefix, cast_lora_strength)
                except Exception as e:
                    logger.warning(
                        "Batch %s: cast resolution failed (%s); proceeding without "
                        "character LoRAs", batch_request.batch_id, e)

            # Storyboard / Director pass: rewrite prompts into cinematic shot prompts before
            # generation. Runs here (background worker, not the HTTP handler) and never
            # raises. Storyboard expands ONE concept into N connected shots; it already
            # produces directed prompts, so it's mutually exclusive with the per-prompt
            # director (running both would just re-direct already-directed shots).
            # Verbatim Prompts: keep the operator's exact text (no director, no style enhance).
            try:
                from backend.services.media_director import verbatim_prompts_enabled
                if verbatim_prompts_enabled():
                    batch_request.director_mode = False
                    batch_request.enhance_prompt = False
                    logger.info(
                        "Batch %s: verbatim prompts ON — video director/enhance off",
                        batch_request.batch_id,
                    )
            except Exception:
                pass
            if getattr(batch_request, "storyboard_concept", None):
                # Storyboard is intentional expansion of a concept into N shots — still
                # allowed under verbatim for the concept→shots step; per-shot enhance is off.
                self._set_stage(status, "storyboard")
                if self._apply_storyboard(batch_request):
                    self._record_storyboard_shots(status, batch_request)
            elif getattr(batch_request, "director_mode", False):
                self._set_stage(status, "director")
                self._apply_director(batch_request)

            # Parallel processing of items within the batch (major P0 perf win).
            # The batch-level GPU locks are still held for the whole batch (safety),
            # but we overlap python work, status updates, and allow the Comfy queue
            # to see multiple jobs. Per-item cancel is checked.
            items = list(batch_request.items)
            # Warm-model reuse (cinematic): keyframe stills rendered in the pre-pass below
            # are cached here so the per-item animate phase reuses them — turning
            # load-FLUX→evict→load-Wan PER ITEM (2N model loads) into one FLUX load + one Wan
            # load for the whole batch. Empty in non-cinematic batches.
            precomputed_keyframes: dict = {}
            if items:
                def _process_item(item):
                    """Inner worker: returns (batch_result, completed_delta, failed_delta, oom_flag)"""
                    if cancel_event and cancel_event.is_set():
                        return (BatchVideoResult(item_id=item.id, success=False, error="cancelled before start",
                                             error_kind=RenderErrorKind.CANCELLED.value), 0, 0, False)
                    if self._pause_wanted(batch_request.batch_id):
                        return (None, 0, 0, False)  # left for resume_batch

                    try:
                        meta = dict(item.metadata or {})
                        batch_meta = batch_request.metadata or {}
                        for key in BATCH_RENDER_OPTIONS:
                            if key not in meta and batch_meta.get(key) is not None:
                                meta[key] = batch_meta[key]
                        meta.setdefault("item_id", item.id)
                        # The ComfyUI progress bridge tags the clip's video_render events with it.
                        meta.setdefault("batch_id", batch_request.batch_id)
                        meta["comfy_owner"] = job_owner("video_batch", batch_request.batch_id)
                        meta["batch_controlled"] = True
                        if cast_lora_paths or cast_keyframe_image or getattr(batch_request, "subject_ids", None):
                            meta["cast"] = True
                        if item.image_path:
                            meta.setdefault("image_path", item.image_path)

                        # Cinematic mode: for a TEXT item, synthesize a keyframe still and
                        # animate it with Wan 2.2 I2V (the music-video quality path). An item
                        # that already brought its own image just uses that image as-is.
                        # Selecting cast (cast_lora_paths) implies cinematic — it's the only
                        # way to lock a character LoRA into a video (baked into the keyframe).
                        item_model = batch_request.model
                        want_cinematic = (getattr(batch_request, "cinematic_keyframe", False)
                                          or bool(cast_lora_paths)
                                          or bool(cast_keyframe_image))
                        if (want_cinematic and not item.image_path and (item.prompt or "").strip()):
                            self._set_stage(status, "keyframe", current_item=item.id)
                            if cast_keyframe_image:
                                # Q1: the user picked an APPROVED reference still — animate
                                # THAT exact high-quality image (no re-render, no model/res
                                # mismatch). Identity + fidelity carry into the clip directly.
                                meta["image_path"] = cast_keyframe_image
                                meta["cinematic_keyframe"] = True
                                item_model = self._to_i2v_model(batch_request.model)
                            elif item.id in precomputed_keyframes:
                                # Warm-model reuse: this keyframe was rendered in the pre-pass
                                # (the still model stayed warm across the whole batch); just
                                # animate it — no per-item FLUX load/evict here.
                                meta["image_path"] = precomputed_keyframes[item.id]
                                meta["cinematic_keyframe"] = True
                                item_model = self._to_i2v_model(batch_request.model)
                            else:
                                # Raw scene prompt + subject_ids — pipeline owns identity lock.
                                still_path = str(Path(batch_dir) / f"keyframe_{item.id}.png")
                                _cast_ids = list(getattr(batch_request, "subject_ids", None) or [])
                                try:
                                    with stop_scope(batch_stopped):
                                        kf = self._generate_keyframe_still(
                                            prompt=item.prompt,
                                            width=batch_request.width,
                                            height=batch_request.height,
                                            out_path=still_path,
                                            seed=(batch_request.seed if batch_request.seed is not None else 1000),
                                            keyframe_model=(batch_request.metadata or {}).get("keyframe_model"),
                                            image_loras=(batch_request.metadata or {}).get("image_loras") or None,
                                            loras=(cast_lora_paths or None),
                                            subject_ids=_cast_ids or None,
                                            lora_strength=cast_lora_strength,
                                            training_resolution=cast_training_res,
                                            require_cast=bool(_cast_ids or cast_lora_paths),
                                        )
                                except (RuntimeError, RenderStopped) as e:
                                    from backend.services.job_operation_gate import classify_render_exception
                                    br = BatchVideoResult(
                                        item_id=item.id,
                                        success=False,
                                        error=str(e),
                                        error_kind=classify_render_exception(e).value,
                                    )
                                    return (br, 0, 1, False)
                                if not kf:
                                    br = BatchVideoResult(
                                        item_id=item.id,
                                        success=False,
                                        error="The keyframe still is missing, so this clip was not rendered.",
                                        error_kind=RenderErrorKind.OUTPUT_MISSING.value,
                                    )
                                    return (br, 0, 1, False)
                                meta["image_path"] = kf
                                meta["cinematic_keyframe"] = True
                                item_model = self._to_i2v_model(batch_request.model)

                        # I2V with no user prompt: caption the source image so the
                        # text conditioning describes what's actually in the frame.
                        # A contentless prompt lets the model reinvent the subject
                        # during the full-res stage of two-stage pipelines.
                        if item.image_path and not (item.prompt or "").strip():
                            self._set_stage(status, "caption", current_item=item.id)
                            caption = _caption_image_for_i2v(item.image_path)
                            item.prompt, caption_empty = _i2v_prompt_from_caption(caption)
                            meta["caption_empty"] = caption_empty
                            if caption_empty:
                                meta["caption"] = None
                                logger.info("I2V auto-caption empty for %s — motion-only prompt", item.id)
                            else:
                                meta["caption"] = caption
                                logger.info("I2V auto-caption for %s: %s", item.id, item.prompt[:120])

                        self._set_stage(status, "generate", current_item=item.id)
                        if batch_meta.get(LIP_SYNC_OPTION):
                            br = self._render_lip_sync_item(item, batch_request, meta, batch_dir, cancel_event)
                            self._set_stage(status, "post", current_item=item.id, save=False)
                            self._attach_quality_metrics(br, video_path=str(batch_dir / br.video_path))
                            return (br, 1, 0, False)
                        gen_request = VideoGenerationRequest(
                            prompt=item.prompt or "",
                            negative_prompt=batch_request.negative_prompt,
                            model=item_model,
                            duration_frames=batch_request.duration_frames,
                            fps=batch_request.fps,
                            width=batch_request.width,
                            height=batch_request.height,
                            motion_strength=batch_request.motion_strength,
                            num_inference_steps=batch_request.num_inference_steps,
                            guidance_scale=batch_request.guidance_scale,
                            cfg_explicit=batch_request.cfg_explicit,
                            seed=batch_request.seed,
                            generate_frames_only=batch_request.generate_frames_only,
                            frames_per_batch=batch_request.frames_per_batch,
                            combine_frames=batch_request.combine_frames,
                            output_dir=batch_dir,
                            metadata=meta,
                            interpolation_multiplier=batch_request.interpolation_multiplier,
                            prompt_style=batch_request.prompt_style,
                            enhance_prompt=batch_request.enhance_prompt,
                            enhance_level=batch_request.enhance_level,
                            fidelity_mode=batch_request.fidelity_mode,
                            wan_sampler_profile=batch_request.wan_sampler_profile,
                            face_restore=batch_request.face_restore,
                            lora_name=batch_request.lora_name,
                            lora_strength=batch_request.lora_strength,
                            adapters=list(batch_request.adapters or []),
                            text_encoder=batch_request.text_encoder,
                            speed_profile=batch_request.speed_profile,
                            style_embedding=batch_request.style_embedding,
                            last_frame_path=item.last_frame_path,
                            guides=list(item.guides or []),
                            ref_images=list((item.metadata or {}).get("ref_images") or meta.get("ref_images") or []),
                            ref_videos=list((item.metadata or {}).get("ref_videos") or meta.get("ref_videos") or []),
                            ref_audios=list((item.metadata or {}).get("ref_audios") or meta.get("ref_audios") or []),
                        )

                        result: VideoGenerationResult = self._render_with_retries(
                            gen_request, cancel_event, item.id)
                        br = BatchVideoResult(
                            item_id=item.id,
                            success=result.success,
                            video_path=result.video_path,
                            frame_paths=result.frame_paths,
                            thumbnail_path=result.thumbnail_path,
                            error=result.error,
                            error_kind=result.error_kind or (None if result.success else RenderErrorKind.UNKNOWN.value),
                            metadata={
                                **dict(result.metadata or {}),
                                **({k: meta[k] for k in ("caption_empty", "caption") if k in meta}),
                            },
                        )
                        if result.success and result.video_path:
                            self._set_stage(status, "post", current_item=item.id, save=False)
                            from backend.services.comfyui_video_generator import resolve_generated_video_path
                            self._attach_quality_metrics(
                                br,
                                video_path=str(resolve_generated_video_path(result, batch_dir)),
                                expected=self._expected_output(gen_request),
                                interpolation=gen_request.interpolation_multiplier,
                                keyframe_path=meta.get("image_path"),
                                cinematic=bool(meta.get("cinematic_keyframe")),
                                high_consistency=bool(
                                    (batch_request.metadata or {}).get("high_consistency")
                                    or getattr(batch_request, "director_mode", False)
                                ),
                            )
                        return (br, 1 if result.success else 0, 0 if result.success else 1, False)
                    except Exception as e:  # pragma: no cover
                        err_str = str(e)
                        logger.error(f"Error generating video for item {item.id}: {e}")
                        is_oom = (
                            isinstance(e, RuntimeError) and ("out of memory" in err_str.lower() or "cuda" in err_str.lower() and "memory" in err_str.lower())
                            or "torch.cuda.OutOfMemoryError" in str(type(e)) or "OutOfMemory" in err_str
                            or "CUDA out of memory" in err_str
                        )
                        oom_note = " (OOM - VRAM exhausted; try smaller res/fewer steps or evict other models)" if is_oom else ""
                        if is_oom and hasattr(self, "video_generator") and hasattr(self.video_generator, "service_available"):
                            try:
                                self.video_generator.service_available = False
                            except Exception:
                                pass
                        from backend.services.job_operation_gate import classify_render_exception
                        br = BatchVideoResult(
                            item_id=item.id,
                            success=False,
                            error=err_str + oom_note,
                            error_kind=classify_render_exception(e).value,
                        )
                        return (br, 0, 1, is_oom)

                # ── Warm-model reuse pre-pass (cinematic only) ────────────────────
                # Render ALL keyframe stills first with the still model held RESIDENT
                # (keep_warm), evict it ONCE, then let the per-item animate phase below
                # reuse them with the Wan animator staying warm — turning 2N model loads
                # (FLUX→evict→Wan, per item) into 2 (one FLUX, one Wan) for an N-clip batch.
                # A keyframe that fails here is drawn again by the lazy path in
                # _process_item, which fails that clip with the reason.
                _warm_cinematic = bool(getattr(batch_request, "cinematic_keyframe", False) or cast_lora_paths)
                if _warm_cinematic and not cast_keyframe_image:
                    self._set_stage(status, "keyframe")
                    from backend.services.gpu_resource_policy import free_comfyui_vram as _free_comfy
                    for _it in items:
                        if cancel_event and cancel_event.is_set():
                            break
                        if getattr(_it, "image_path", None) or not (_it.prompt or "").strip():
                            continue  # brought its own image / no prompt → no keyframe needed
                        _cast_ids = list(getattr(batch_request, "subject_ids", None) or [])
                        try:
                            with stop_scope(batch_stopped):
                                _kf = self._generate_keyframe_still(
                                    prompt=_it.prompt,
                                    width=batch_request.width, height=batch_request.height,
                                    out_path=str(Path(batch_dir) / f"keyframe_{_it.id}.png"),
                                    seed=(batch_request.seed if batch_request.seed is not None else 1000),
                                    keyframe_model=(batch_request.metadata or {}).get("keyframe_model"),
                                    image_loras=(batch_request.metadata or {}).get("image_loras") or None,
                                    loras=(cast_lora_paths or None),
                                    subject_ids=_cast_ids or None,
                                    lora_strength=cast_lora_strength,
                                    keep_warm=True,  # hold the still model across ALL keyframes
                                    training_resolution=cast_training_res,
                                    require_cast=bool(_cast_ids or cast_lora_paths),
                                )
                        except RenderStopped as e:
                            logger.info("Batch %s: keyframe %s", batch_request.batch_id, e)
                            break
                        except RuntimeError as e:
                            logger.error("Warm keyframe failed for %s: %s", _it.id, e)
                            _kf = None
                        if _kf:
                            precomputed_keyframes[_it.id] = _kf
                    if precomputed_keyframes:
                        logger.info(
                            "Warm-reuse: pre-rendered %d keyframe(s) with the still model held; "
                            "evicting once before the I2V animator loads",
                            len(precomputed_keyframes))
                        try:
                            _free_comfy()
                        except Exception:
                            pass

                # ComfyUI serializes GPU work — parallel POST /prompt only queues blocking
                # polls and amplifies VRAM pressure. Serial by default; opt-in parallel via
                # GUAARDVARK_BATCH_COMFYUI_PARALLEL=1 (non-cinematic only).
                if (
                    getattr(batch_request, "cinematic_keyframe", False)
                    or not parallel_comfyui
                ):
                    max_workers = 1
                else:
                    max_workers = max(1, min(4, len(items)))
                from backend.services.gpu_resource_policy import adopt_gpu_session

                def _process_item_adopted(it):
                    # The batch holds gpu_session on this thread's parent; pool
                    # workers must adopt so the router session is a pass-through
                    # instead of a degraded second exclusive claim.
                    with adopt_gpu_session():
                        return _process_item(it)

                with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="video-item") as ex:
                    future_map = {ex.submit(_process_item_adopted, it): it for it in items}
                    for fut in as_completed(future_map):
                        if cancel_event and cancel_event.is_set():
                            status.status = "cancelled"
                            break
                        try:
                            br, dc, df, oom = fut.result()
                            if br is None:
                                continue
                            status.results.append(br)
                            status.completed_videos += dc
                            status.failed_videos += df
                            if oom:
                                status.error = (status.error or "") + "OOM in batch item; "
                        except Exception as e:
                            it = future_map[fut]
                            logger.error(f"Item worker {it.id} failed: {e}")
                            status.failed_videos += 1
                            from backend.services.job_operation_gate import classify_render_exception
                            status.results.append(BatchVideoResult(
                                item_id=it.id, success=False, error=str(e),
                                error_kind=classify_render_exception(e).value))
                        finally:
                            self._save_metadata(status)

            if (status.status != "cancelled" and self._pause_wanted(batch_request.batch_id)
                    and len(status.results) < status.total_videos):
                self._mark_paused(status)
                return
            with self.batch_lock:
                self._pause_requested.discard(batch_request.batch_id)
            if status.status != "cancelled":
                status.status = "completed" if status.failed_videos == 0 else "error"
            status.end_time = datetime.now()
            self._set_stage(status, "register" if status.completed_videos > 0 else "done")

            # Register videos into Documents/Files system. A clip held for review
            # waits: approve_item registers it once a person has looked.
            if status.completed_videos > 0:
                batch_dir = Path(batch_request.output_dir)
                held = self._held_video_files(status, batch_dir)
                videos = [v for v in sorted(batch_dir.rglob("*.mp4")) if v.resolve() not in held]
                if held:
                    logger.info("Batch %s: %d clip(s) held for review, not registered yet",
                                batch_request.batch_id, len(held))
                self._register_videos(status, videos, batch_request.model)

            self._set_stage(status, "done")

        finally:
            logger.info(f"Batch {batch_request.batch_id} finished render phase")

    def start_batch_from_prompts(
        self,
        prompts: List[str],
        **params,
    ) -> BatchVideoStatus:
        from backend.services.output_registration import bates_name
        batch_id = params.pop("batch_id", None) or bates_name("video_batch", "", self.base_output_dir)
        # Index-paired with prompts: guides and an end frame per item (l2v).
        # item_metadata goes on every item: the reference inputs the render
        # worker reads from there.
        guides_per_item = list(params.pop("guides", None) or [])
        last_frame_paths = list(params.pop("last_frame_paths", None) or [])
        item_metadata = dict(params.pop("item_metadata", None) or {})
        item_ids = _reused_item_ids(params.pop("item_ids", None), len(prompts))
        items = [
            BatchVideoItem(
                id=item_ids[i], prompt=p, metadata={**item_metadata, "source": "prompt"},
                last_frame_path=(last_frame_paths[i] if i < len(last_frame_paths) else None) or None,
                guides=list(guides_per_item[i] or []) if i < len(guides_per_item) else [],
            )
            for i, p in enumerate(prompts)
        ]
        metadata = dict(params.get("metadata") or {})
        if not metadata.get("display_name") and prompts:
            metadata["display_name"] = _derive_display_name(prompts[0])
        params["metadata"] = metadata
        return self._start_batch(batch_id=batch_id, items=items, **params)

    def start_batch_from_images(
        self,
        image_paths: List[str],
        **params,
    ) -> BatchVideoStatus:
        from backend.services.output_registration import bates_name
        batch_id = params.pop("batch_id", None) or bates_name("video_batch", "", self.base_output_dir)
        user_prompt = params.pop("prompt", "")
        # Index-paired with image_paths: an end frame per item (flf2v) and the
        # guides per item. Shorter lists leave the remaining items without.
        last_frame_paths = list(params.pop("last_frame_paths", None) or [])
        guides_per_item = list(params.pop("guides", None) or [])
        item_ids = _reused_item_ids(params.pop("item_ids", None), len(image_paths))
        items = [
            BatchVideoItem(
                id=item_ids[i],
                # Left empty on purpose: the render worker auto-captions the
                # image so the prompt describes the actual content (a filename
                # placeholder here used to drive identity drift in LTX I2V).
                prompt=user_prompt or "",
                image_path=path,
                last_frame_path=(last_frame_paths[i] if i < len(last_frame_paths) else None) or None,
                guides=list(guides_per_item[i] or []) if i < len(guides_per_item) else [],
                metadata={"source": "image", "image_path": path},
            )
            for i, path in enumerate(image_paths)
        ]
        metadata = dict(params.get("metadata") or {})
        if not metadata.get("display_name"):
            seed_text = user_prompt or (Path(image_paths[0]).name if image_paths else "")
            if seed_text:
                metadata["display_name"] = _derive_display_name(seed_text)
        params["metadata"] = metadata
        return self._start_batch(batch_id=batch_id, items=items, **params)

    def _start_batch(self, batch_id: str, items: List[BatchVideoItem], **params) -> BatchVideoStatus:
        batch_dir = self._get_batch_dir(batch_id)
        batch_dir.mkdir(parents=True, exist_ok=True)
        # Clips a resumed batch already finished (_restore_pending_batches):
        # they keep their results and are not rendered again. retry_data still
        # lists every item, so retry and re-render see the whole batch.
        carried_results = list(params.pop("carried_results", None) or [])
        carried_ids = {r.item_id for r in carried_results}
        pending_items = [i for i in items if i.id not in carried_ids]

        seed_param = params.get("seed")
        seed_value = None
        if seed_param not in (None, ""):
            try:
                seed_value = int(seed_param)
            except Exception:
                seed_value = None

        from backend.services.video_model_registry import clip_defaults_for
        model_id = params.get("model") or "wan22-5b"
        native = clip_defaults_for(model_id)

        def _param_int(key, fallback):
            raw = params.get(key)
            if raw in (None, ""):
                return fallback
            try:
                return int(raw)
            except (TypeError, ValueError):
                return fallback

        guidance = params.get("guidance_scale")
        cfg_explicit = guidance not in (None, "")

        batch_request = BatchVideoRequest(
            batch_id=batch_id,
            items=pending_items,
            output_dir=str(batch_dir),
            model=model_id,
            duration_frames=_param_int("duration_frames", native["duration_frames"]),
            fps=_param_int("fps", native["fps"]),
            width=_param_int("width", native["width"]),
            height=_param_int("height", native["height"]),
            motion_strength=float(params.get("motion_strength", 1.0)),
            num_inference_steps=_param_int("num_inference_steps", native["num_inference_steps"]),
            guidance_scale=float(guidance) if cfg_explicit else 7.5,
            cfg_explicit=cfg_explicit,
            seed=seed_value,
            generate_frames_only=bool(params.get("generate_frames_only", False)),
            frames_per_batch=int(params.get("frames_per_batch", 1)),
            combine_frames=bool(params.get("combine_frames", False)),
            interpolation_multiplier=int(params.get("interpolation_multiplier", 2)),
            prompt_style=params.get("prompt_style", "cinematic"),
            enhance_prompt=bool(params.get("enhance_prompt", True)),
            enhance_level=video_enhance_level(params.get("enhance_level")),
            fidelity_mode=bool(params.get("fidelity_mode", False)),
            wan_sampler_profile=params.get("wan_sampler_profile") or None,
            negative_prompt=params.get("negative_prompt", "") or "",
            face_restore=bool(params.get("face_restore", False)),
            lora_name=params.get("lora_name"),
            lora_strength=_optional_strength(params.get("lora_strength")),
            adapters=list(params.get("adapters") or []) if isinstance(params.get("adapters"), list) else [],
            text_encoder=params.get("text_encoder") or None,
            speed_profile=params.get("speed_profile") or None,
            style_embedding=params.get("style_embedding") or None,
            subject_ids=[int(s) for s in (params.get("subject_ids") or []) if str(s).strip()],
            director_mode=bool(params.get("director_mode", False)),
            cinematic_keyframe=bool(params.get("cinematic_keyframe", False)),
            director_guidance=params.get("director_guidance") or None,
            storyboard_concept=params.get("storyboard_concept") or None,
            metadata=params.get("metadata", {}),
        )

        status = BatchVideoStatus(
            batch_id=batch_id,
            status="queued",
            total_videos=len(items),
            completed_videos=len(carried_results),
            results=carried_results,
            output_dir=str(batch_dir),
            metadata=params.get("metadata", {}),
            stage="queued",
            progress_pct=0,
        )

        # Persist enough info to allow one-click retry for failed batches without
        # user re-entering all prompts, images, model, steps, fidelity, lora, tiers etc.
        try:
            is_image_mode = any(getattr(i, "image_path", None) for i in items)
            prompts_list = [i.prompt for i in items]
            image_paths_list = [i.image_path for i in items if getattr(i, "image_path", None)]
            retry_params = {
                "model": batch_request.model,
                "duration_frames": batch_request.duration_frames,
                "fps": batch_request.fps,
                "width": batch_request.width,
                "height": batch_request.height,
                "motion_strength": batch_request.motion_strength,
                "num_inference_steps": batch_request.num_inference_steps,
                # A retry of a batch that named no guidance names none either.
                "guidance_scale": batch_request.guidance_scale if batch_request.cfg_explicit else None,
                "seed": batch_request.seed,
                "generate_frames_only": batch_request.generate_frames_only,
                "frames_per_batch": batch_request.frames_per_batch,
                "combine_frames": batch_request.combine_frames,
                "interpolation_multiplier": batch_request.interpolation_multiplier,
                "prompt_style": batch_request.prompt_style,
                "enhance_prompt": batch_request.enhance_prompt,
                "enhance_level": batch_request.enhance_level,
                "fidelity_mode": batch_request.fidelity_mode,
                "wan_sampler_profile": batch_request.wan_sampler_profile,
                # A profile carries its own step count; saving the steps without it
                # restores a 4-step Lightning batch as a 4-step Standard one.
                "speed_profile": batch_request.speed_profile,
                "style_embedding": batch_request.style_embedding,
                "negative_prompt": batch_request.negative_prompt,
                "face_restore": batch_request.face_restore,
                "lora_name": batch_request.lora_name,
                "lora_strength": batch_request.lora_strength,
                "adapters": _recorded_adapters(batch_request.adapters),
                "text_encoder": batch_request.text_encoder,
                "subject_ids": list(batch_request.subject_ids or []),
                "cinematic_keyframe": bool(batch_request.cinematic_keyframe),
                "director_mode": bool(batch_request.director_mode),
                # The storyboard rewrite runs in the worker, after this snapshot:
                # the prompts saved here are the concept placeholders, so a retry
                # without the concept would render the raw concept N times.
                "storyboard_concept": batch_request.storyboard_concept,
                "director_guidance": batch_request.director_guidance,
                "metadata": dict(batch_request.metadata or {}),
                # Exact control-panel snapshot for "Adjust & Retry" (restore the UI verbatim).
                "ui_config": params.get("ui_config"),
                # Per-item inputs, index-paired with prompts / image_paths; the
                # start_batch_* methods pop them back off on retry and restore.
                "guides": [list(i.guides or []) for i in items],
                "last_frame_paths": [i.last_frame_path for i in items],
            }
            shared_item_meta = {k: v for k, v in (items[0].metadata or {}).items()
                                if k in ITEM_METADATA_KEYS} if items else {}
            if shared_item_meta:
                retry_params["item_metadata"] = shared_item_meta
            # item_ids is index-paired with prompts / image_paths, so one clip
            # can be rendered again on its own (rerender_item).
            if is_image_mode:
                status.retry_data = {
                    "mode": "image",
                    "image_paths": image_paths_list,
                    "item_ids": [i.id for i in items if getattr(i, "image_path", None)],
                    "prompt": prompts_list[0] if prompts_list else "",
                    "params": retry_params,
                }
            else:
                status.retry_data = {
                    "mode": "text",
                    "prompts": prompts_list,
                    "item_ids": [i.id for i in items],
                    "params": retry_params,
                }
        except Exception:
            # best effort; old batches without it are still loadable
            pass

        with self.batch_lock:
            self.active_batches[batch_id] = status
            self.cancel_events[batch_id] = threading.Event()
            self.queue_order.append(batch_id)

        # Persist queued state immediately so a restart leaves a discoverable trail
        # (Phase 2 will use this for opt-in resume).
        self._save_metadata(status)

        # Stack it on the queue. The single worker thread drains one batch at a time.
        self.batch_queue.put((batch_request, status))
        logger.info(
            f"Enqueued batch {batch_id} ({len(pending_items)} of {len(items)} items to render) — "
            f"queue depth ~{self.batch_queue.qsize()}"
        )

        return status

    def get_batch_status(self, batch_id: str) -> Optional[BatchVideoStatus]:
        with self.batch_lock:
            status = self.active_batches.get(batch_id)
        if status:
            return status

        # Try to load from disk
        batch_dir = self._get_batch_dir(batch_id)
        metadata_file = batch_dir / "batch_metadata.json"
        if metadata_file.exists():
            try:
                with open(metadata_file, "r") as f:
                    data = json.load(f)
                results = [
                    BatchVideoResult(**res)
                    for res in data.get("results", [])
                ]
                # Retroactively extract thumbnails for results that have videos but no thumbnail
                metadata_changed = False
                for res in results:
                    if res.video_path and not res.thumbnail_path:
                        video_file = batch_dir / res.video_path
                        if video_file.exists() and video_file.suffix.lower() in (".mp4", ".webm", ".avi", ".mov"):
                            thumb_filename = video_file.stem + "_thumb.jpg"
                            # Place thumbnail in a thumbnails subdir next to the video
                            thumbs_dir = video_file.parent.parent / "thumbnails"
                            thumb_path = thumbs_dir / thumb_filename
                            if self._extract_thumbnail(video_file, thumb_path):
                                res.thumbnail_path = str(thumb_path.relative_to(batch_dir))
                                metadata_changed = True
                if metadata_changed:
                    # Persist the updated thumbnail paths back to metadata
                    try:
                        for i, res in enumerate(results):
                            if res.thumbnail_path and i < len(data.get("results", [])):
                                data["results"][i]["thumbnail_path"] = res.thumbnail_path
                        with open(metadata_file, "w") as f:
                            json.dump(data, f, indent=2)
                    except Exception:
                        pass  # Best effort

                start_time = datetime.fromisoformat(data["start_time"]) if data.get("start_time") else None
                end_time = datetime.fromisoformat(data["end_time"]) if data.get("end_time") else None
                return BatchVideoStatus(
                    batch_id=data["batch_id"],
                    status=data.get("status", "completed"),
                    total_videos=data.get("total_videos", len(results)),
                    completed_videos=data.get("completed_videos", 0),
                    failed_videos=data.get("failed_videos", 0),
                    start_time=start_time,
                    end_time=end_time,
                    results=results,
                    error=data.get("error"),
                    # Where the metadata was found, not the folder it was
                    # made in: a moved batch saves to where it is now.
                    output_dir=str(batch_dir),
                    metadata=data.get("metadata", {}),
                    retry_data=data.get("retry_data"),
                    stage=data.get("stage") or "done",
                    current_item=data.get("current_item"),
                    progress_pct=data.get("progress_pct"),
                    error_kind=data.get("error_kind"),
                )
            except Exception as e:  # pragma: no cover
                logger.error(f"Failed to load batch status for {batch_id}: {e}")
                return None
        return None

    def pause_batch(self, batch_id: str) -> bool:
        """Hold a queued or running batch without losing it.

        A queued batch gives up its place in line at once. A running one
        finishes the clip in progress, then stops before the next and frees
        the GPU; its status reads ``running`` with ``metadata.pause_requested``
        until then. ``resume_batch`` puts it at the back of the line, where it
        renders only the clips it has not finished.
        """
        with self.batch_lock:
            status = self.active_batches.get(batch_id)
        if status is None or status.status not in ("queued", "pending", "running", "processing"):
            return False
        if status.status in ("running", "processing"):
            with self.batch_lock:
                self._pause_requested.add(batch_id)
            status.metadata = dict(status.metadata or {})
            status.metadata["pause_requested"] = True
            self._save_metadata(status)
            logger.info(f"Pause batch {batch_id}: running, stops after the clip in progress")
            return True
        self._mark_paused(status)
        return True

    def resume_batch(self, batch_id: str) -> bool:
        """Let a paused batch run again: back of the line, unfinished clips only."""
        with self.batch_lock:
            status = self.active_batches.get(batch_id)
            if status is not None and batch_id in self._pause_requested:
                # Still on the clip it was finishing: the pause is called off.
                self._pause_requested.discard(batch_id)
                status.metadata = dict(status.metadata or {})
                status.metadata.pop("pause_requested", None)
                return True
        batch_dir = self._get_batch_dir(batch_id)
        try:
            with open(batch_dir / "batch_metadata.json", "r") as f:
                data = json.load(f)
        except Exception:
            return False
        if data.get("status") != "paused" or not data.get("retry_data"):
            return False
        with self.batch_lock:
            self.active_batches.pop(batch_id, None)
            self.cancel_events.pop(batch_id, None)
            if batch_id in self.queue_order:
                self.queue_order.remove(batch_id)
        try:
            return self._enqueue_from_disk(batch_id, batch_dir, data)
        except Exception as e:
            logger.error(f"Failed to resume batch {batch_id}: {e}")
            return False

    def cancel_batch(self, batch_id: str) -> bool:
        """Cancel a queued or running batch.

        Two-layer interrupt: flip the cancel event (so the worker bails out
        between items) and, if the batch is mid-render, stop the prompts this
        batch queued in ComfyUI so the current sampler aborts immediately.
        """
        cancellable = ("queued", "running", "pending", "processing", "paused")

        # In-memory path — covers anything queued or running
        with self.batch_lock:
            status = self.active_batches.get(batch_id)
            event = self.cancel_events.get(batch_id)
            self._pause_requested.discard(batch_id)

        if status and status.status in cancellable:
            if event:
                event.set()

            was_running = (status.status == "running") or (self._running_batch_id == batch_id)
            status.status = "cancelled"
            status.error_kind = RenderErrorKind.CANCELLED.value
            status.end_time = datetime.now()
            if not status.error:
                status.error = "Cancelled by user"
            self._save_metadata(status)

            if was_running:
                # Force ComfyUI to abort the current sampler. Without this,
                # cancel only fires between items — useless for a 20-min Wan run.
                try:
                    interrupted = self.video_generator.interrupt(
                        owner=job_owner("video_batch", batch_id))
                    logger.info(
                        f"Cancel batch {batch_id}: running, interrupt sent "
                        f"(ack={interrupted})"
                    )
                except Exception as e:
                    logger.warning(f"Cancel batch {batch_id}: interrupt call failed: {e}")
            else:
                logger.info(f"Cancel batch {batch_id}: queued, will skip when worker reaches it")
            return True

        # Fall back to on-disk metadata for batches no longer tracked in memory
        batch_dir = self._get_batch_dir(batch_id)
        metadata_file = batch_dir / "batch_metadata.json"
        if metadata_file.exists():
            try:
                with open(metadata_file, "r") as f:
                    data = json.load(f)
                if data.get("status") in cancellable:
                    data["status"] = "cancelled"
                    data["end_time"] = datetime.now().isoformat()
                    if not data.get("error"):
                        data["error"] = "Cancelled by user"
                    with open(metadata_file, "w") as f:
                        json.dump(data, f, indent=2)
                    logger.info(f"Cancelled on-disk batch {batch_id}")
                    return True
            except Exception as e:
                logger.error(f"Failed to cancel batch {batch_id}: {e}")
                return False
        return False

    @staticmethod
    def _emit_canonical_job_event(batch_status: BatchVideoStatus) -> None:
        """Push video_gen updates to the unified jobs:* socket channel."""
        try:
            from backend.services.job_registry import adapt_video_gen_live
            from backend.socketio_instance import socketio
            job_dict = adapt_video_gen_live(batch_status).to_dict()
            socketio.emit("job:event", job_dict, to="jobs:all", namespace="/")
            socketio.emit("job:event", job_dict, to="jobs:video_gen", namespace="/")
        except Exception as e:
            logger.debug(f"Failed to emit canonical job event for {batch_status.batch_id}: {e}")

    _ACTIVE_STATUSES = frozenset({"queued", "pending", "running", "processing"})

    def _on_progress_event(self, event) -> None:
        """Unified progress listener: a step of the clip a running batch is on
        re-sends that batch's job:event, so its progress moves with the render."""
        try:
            if getattr(getattr(event, "process_type", None), "value", None) != "video_render":
                return
            batch_id = (getattr(event, "additional_data", None) or {}).get("batch_id")
            if not batch_id:
                return
            with self.batch_lock:
                status = self.active_batches.get(str(batch_id))
            if status is None or status.status != "running" or status.current_item != event.process_id:
                return
            self._emit_canonical_job_event(status)
        except Exception as e:  # noqa: BLE001 - a listener must not fail the emit
            logger.debug(f"video_gen progress relay skipped: {e}")

    def render_outcome(self, batch_id: str, item_id: str) -> Optional[str]:
        """How this batch's render of clip ``item_id`` ended: "completed",
        "failed" or "cancelled"; None while the batch may still be rendering
        it, or when this process does not hold the batch."""
        with self.batch_lock:
            status = self.active_batches.get(batch_id)
        if status is None:
            return None
        active = status.status in self._ACTIVE_STATUSES
        if active and status.current_item == item_id:
            return None
        result = next((r for r in reversed(status.results or []) if r.item_id == item_id), None)
        if result is not None:
            return "completed" if result.success else "failed"
        if active:
            return None
        return {"completed": "completed", "cancelled": "cancelled", "paused": "cancelled"}.get(
            status.status, "failed")

    def _close_open_renders(self, status: Optional[BatchVideoStatus]) -> None:
        """Close the clip render entries of a batch the worker has left.

        The ComfyUI step relay closes its entry when the render returns; one
        it could not close (an exception in the wait, a relay event that came
        late) would otherwise read as running until the progress map's
        three-hour timeout.
        """
        if status is None:
            return
        try:
            from backend.utils.unified_progress_system import ProcessStatus, get_unified_progress
            progress = get_unified_progress()
            open_statuses = (ProcessStatus.START, ProcessStatus.PROCESSING)
            for process_id, event in progress.get_active_processes().items():
                additional = getattr(event, "additional_data", None) or {}
                if (getattr(getattr(event, "process_type", None), "value", None) != "video_render"
                        or str(additional.get("batch_id") or "") != status.batch_id
                        or getattr(event, "status", None) not in open_statuses):
                    continue
                outcome = self.render_outcome(status.batch_id, process_id) or "cancelled"
                if outcome == "completed":
                    progress.complete_process(process_id, "Render finished")
                elif outcome == "failed":
                    progress.error_process(process_id, "Render failed")
                else:
                    progress.cancel_process(process_id, "Render stopped")
        except Exception as e:  # noqa: BLE001 - the batch has finished either way
            logger.debug(f"Closing render entries for {status.batch_id} failed: {e}")

    def list_active_batches(self) -> List[BatchVideoStatus]:
        """In-memory and on-disk batches that are still queued or running."""
        seen: set[str] = set()
        active: List[BatchVideoStatus] = []

        with self.batch_lock:
            running_id = self._running_batch_id
            for batch_id, status in self.active_batches.items():
                if status.status in self._ACTIVE_STATUSES:
                    active.append(status)
                    seen.add(batch_id)

        from backend.services.output_registration import iter_batch_dirs
        try:
            for batch_dir in iter_batch_dirs(self.base_output_dir):
                batch_id = batch_dir.name
                if batch_id in seen:
                    continue
                metadata_file = batch_dir / "batch_metadata.json"
                try:
                    with open(metadata_file, "r") as f:
                        data = json.load(f)
                except Exception:
                    continue
                if data.get("status") not in self._ACTIVE_STATUSES:
                    continue
                loaded = self.get_batch_status(batch_id)
                if loaded:
                    active.append(loaded)
                    seen.add(batch_id)
        except Exception as e:
            logger.warning(f"Failed to scan for active batches: {e}")

        return active

    def list_batches_for_jobs(self, *, limit: int = 100) -> List[Dict]:
        """Snapshot for /api/jobs — active batches first, then recent history."""
        snapshot: List[Dict] = []
        seen: set[str] = set()

        with self.batch_lock:
            running_id = self._running_batch_id
            order = list(self.queue_order)

        position = 0
        for batch_id in order:
            with self.batch_lock:
                status = self.active_batches.get(batch_id)
            if not status:
                continue
            position += 1
            entry = self._batch_status_to_job_row(status, position=position, is_running=batch_id == running_id)
            snapshot.append(entry)
            seen.add(batch_id)

        for status in self.list_active_batches():
            if status.batch_id in seen:
                continue
            entry = self._batch_status_to_job_row(
                status,
                position=None,
                is_running=(status.batch_id == self._running_batch_id),
            )
            snapshot.append(entry)
            seen.add(status.batch_id)

        for row in self.list_batches():
            batch_id = row.get("batch_id")
            if not batch_id or batch_id in seen:
                continue
            row = dict(row)
            row.setdefault("metadata", {})
            if row.get("display_name"):
                row["metadata"]["display_name"] = row["display_name"]
            snapshot.append(row)
            seen.add(batch_id)
            if len(snapshot) >= limit:
                break

        return snapshot[:limit]

    @staticmethod
    def _batch_status_to_job_row(
        status: BatchVideoStatus,
        *,
        position: int | None,
        is_running: bool,
    ) -> Dict:
        metadata = dict(status.metadata or {})
        if position is not None:
            metadata["queue_position"] = position
        metadata["is_running"] = is_running
        return {
            "batch_id": status.batch_id,
            "status": status.status,
            "total_videos": status.total_videos,
            "completed_videos": status.completed_videos,
            "failed_videos": status.failed_videos,
            "start_time": status.start_time.isoformat() if status.start_time else None,
            "end_time": status.end_time.isoformat() if status.end_time else None,
            "error": status.error,
            "metadata": metadata,
            "display_name": metadata.get("display_name"),
            "is_running": is_running,
            "stage": getattr(status, "stage", None),
            "progress_pct": getattr(status, "progress_pct", None),
            "current_item": getattr(status, "current_item", None),
        }

    def cancel_all_active(self, reason: str = "Cancelled by system shutdown") -> List[str]:
        """Cancel every queued/running batch and release GPU resources."""
        cancelled: List[str] = []
        for status in self.list_active_batches():
            batch_id = status.batch_id
            if self.cancel_batch(batch_id):
                cancelled.append(batch_id)
                if not status.error:
                    status.error = reason
                    self._save_metadata(status)

        if cancelled:
            try:
                self.video_generator.interrupt()
            except Exception as e:
                logger.warning(f"cancel_all_active: ComfyUI interrupt failed: {e}")

        try:
            gpu_coordinator = get_gpu_coordinator()
            for batch_id in cancelled:
                gpu_coordinator.release_generic(f"video_render:batch_{batch_id}")
            gpu_coordinator.release_video_generation_lock(restart_ollama=False)
        except Exception as e:
            logger.warning(f"cancel_all_active: GPU lock release failed: {e}")

        try:
            from backend.services.job_operation_gate import get_gate
            from backend.services.job_types import JobKind
            gate = get_gate()
            snap = gate.snapshot()
            holder = snap.get("gpu_holder") or {}
            # Only a claim one of these batches made: a Studio image batch or a
            # router render also claims VIDEO_RENDER and is still running.
            if (holder.get("kind") == JobKind.VIDEO_RENDER.value
                    and str(holder.get("native_id", "")) in {str(b) for b in cancelled}):
                gate.release_gpu_exclusive(JobKind.VIDEO_RENDER, str(holder.get("native_id", "")))
        except Exception as e:
            logger.warning(f"cancel_all_active: gate release failed: {e}")

        if cancelled:
            logger.info(f"cancel_all_active: cancelled {len(cancelled)} batch(es): {cancelled}")
        return cancelled

    def list_queue(self) -> List[Dict]:
        """Snapshot of the current queue for the UI panel.

        Returns batches in submission order with a position number.
        Includes queued, running, and recently completed/cancelled batches
        from the in-memory active set.
        """
        snapshot = []
        with self.batch_lock:
            order = list(self.queue_order)
            running_id = self._running_batch_id

        position = 0
        for batch_id in order:
            with self.batch_lock:
                status = self.active_batches.get(batch_id)
            if not status:
                continue
            position += 1
            snapshot.append({
                "position": position,
                "batch_id": batch_id,
                "status": status.status,
                "stage": getattr(status, "stage", None),
                "current_item": getattr(status, "current_item", None),
                "progress_pct": getattr(status, "progress_pct", None),
                "total_videos": status.total_videos,
                "completed_videos": status.completed_videos,
                "failed_videos": status.failed_videos,
                "is_running": batch_id == running_id,
                "start_time": iso_local(status.start_time),
                "end_time": iso_local(status.end_time),
                "display_name": (status.metadata or {}).get("display_name"),
                "error": status.error,
                # A running batch asked to pause, still on the clip it is finishing.
                "pause_requested": bool((status.metadata or {}).get("pause_requested")),
            })
        return snapshot

    _FINISHED_STATUSES = frozenset({"completed", "error", "cancelled"})

    def clear_finished_queue(self) -> List[str]:
        """Drop finished batches (completed, error, cancelled) from the queue
        snapshot that ``list_queue`` serves, for every browser at once.

        Only the in-memory bookkeeping goes: the batch folder, its clips and
        its metadata stay, and the batch keeps showing in ``list_batches``.
        A batch that is queued or running is never touched. Returns the ids
        removed, in queue order.

        Cancel events are kept: a batch cancelled while it waited is still in
        the worker's input queue, and its set event is what makes the worker
        skip it instead of rendering it (``_skip_if_cancelled`` consumes it).
        """
        removed: List[str] = []
        with self.batch_lock:
            for batch_id in list(self.queue_order):
                status = self.active_batches.get(batch_id)
                if status is None:
                    # Deleted meanwhile; nothing to show for it either way.
                    self.queue_order.remove(batch_id)
                    continue
                if status.status not in self._FINISHED_STATUSES or batch_id == self._running_batch_id:
                    continue
                self.queue_order.remove(batch_id)
                self.active_batches.pop(batch_id, None)
                removed.append(batch_id)
        if removed:
            logger.info("Cleared %d finished batch(es) from the queue view: %s", len(removed), removed)
        return removed

    def _cleanup_stale_batches(self) -> None:
        """Mark batches stuck in running/pending/processing as cancelled.

        Called during list_batches to auto-recover from crashes/restarts.
        Only affects batches that are NOT actively tracked in memory.
        """
        from backend.services.output_registration import iter_batch_dirs
        try:
            for batch_dir in iter_batch_dirs(self.base_output_dir):
                metadata_file = batch_dir / "batch_metadata.json"
                batch_id = batch_dir.name

                # Skip batches that are actively tracked in memory
                with self.batch_lock:
                    if batch_id in self.active_batches:
                        continue

                try:
                    with open(metadata_file, "r") as f:
                        data = json.load(f)
                    if data.get("status") in ("running", "pending", "processing"):
                        data["status"] = "cancelled"
                        data["end_time"] = datetime.now().isoformat()
                        data["error"] = "Interrupted by system restart"
                        with open(metadata_file, "w") as f:
                            json.dump(data, f, indent=2)
                        logger.info(f"Auto-cancelled stale batch {batch_id}")
                except Exception as e:
                    logger.warning(f"Failed to cleanup stale batch {batch_id}: {e}")
        except Exception as e:
            logger.warning(f"Failed to scan for stale batches: {e}")

    def list_batches(self) -> List[Dict]:
        # Auto-cleanup stale batches from previous runs
        self._cleanup_stale_batches()

        from backend.services.output_registration import iter_batch_dirs
        batches = []
        try:
            for batch_dir in iter_batch_dirs(self.base_output_dir):
                metadata_file = batch_dir / "batch_metadata.json"
                batch_id = batch_dir.name
                entry = {"batch_id": batch_id, "status": "unknown"}
                if metadata_file.exists():
                    try:
                        with open(metadata_file, "r") as f:
                            data = json.load(f)
                        entry.update(
                            {
                                "status": data.get("status", "unknown"),
                                "total_videos": data.get("total_videos", 0),
                                "completed_videos": data.get("completed_videos", 0),
                                "failed_videos": data.get("failed_videos", 0),
                                "start_time": data.get("start_time"),
                                "end_time": data.get("end_time"),
                                "display_name": data.get("metadata", {}).get("display_name"),
                                # Retry re-runs the failed clips; there is nothing to
                                # retry while the batch is still working through them.
                                "can_retry": bool(data.get("retry_data"))
                                and data.get("status") not in ("pending", "queued", "running"),
                            }
                        )
                    except Exception as e:
                        logger.warning(f"Failed to read metadata for {batch_id}: {e}")
                batches.append(entry)
        except Exception as e:  # pragma: no cover
            logger.error(f"Failed to list video batches: {e}")
        # Newest first so the Video Library shows recent work at the top (and any
        # caller capping the list keeps the most recent batches). start_time is an
        # ISO-8601 string when present; missing/unknown sort to the bottom.
        batches.sort(key=lambda b: b.get("start_time") or b.get("end_time") or "", reverse=True)
        return batches

    def delete_batch(self, batch_id: str) -> bool:
        batch_dir = self._get_batch_dir(batch_id)
        if not batch_dir.exists():
            return False
        try:
            shutil.rmtree(batch_dir)
            with self.batch_lock:
                self.active_batches.pop(batch_id, None)
        except Exception as e:  # pragma: no cover
            logger.error(f"Failed to delete batch {batch_id}: {e}")
            return False

        # The directory is gone, so the rows that pointed into it have to go
        # too — otherwise the Documents tree keeps an empty folder and the
        # Jobs page keeps history for a batch that no longer exists. A database
        # failure does not undo the files that are already deleted.
        try:
            from backend.services.generation_history_service import delete_batch_history_rows
            delete_batch_history_rows(
                video_batch_ids=[batch_id], batch_dirs=[batch_dir],
                triggered_by="batch_video_delete",
            )
        except Exception as e:
            logger.error(
                "Batch %s files deleted but its database rows remain: %s", batch_id, e
            )
        return True

    def rename_batch(self, batch_id: str, new_name: str) -> bool:
        batch_dir = self._get_batch_dir(batch_id)
        if not batch_dir.exists():
            return False

        def _edit(_results, metadata):
            metadata["display_name"] = new_name
            return True

        try:
            self._edit_batch_record(batch_id, _edit)
            return True
        except Exception as e:  # pragma: no cover
            logger.error(f"Failed to rename batch {batch_id}: {e}")
            return False

    def _edit_batch_record(self, batch_id: str, edit) -> bool:
        """Apply ``edit(results, metadata) -> changed`` to a batch's record.

        The in-memory record is what /status serves and what every later
        _save_metadata writes back, so a batch held in memory is edited there
        (under batch_lock) and then saved; a batch known only from disk has its
        batch_metadata.json edited. ``results`` holds BatchVideoResult objects
        in the first case and dicts in the second. Returns ``changed``.
        """
        with self.batch_lock:
            status = self.active_batches.get(batch_id)
            if status is not None:
                if status.metadata is None:
                    status.metadata = {}
                changed = bool(edit(status.results, status.metadata))
        if status is not None:
            if changed:
                self._save_metadata(status)
            return changed
        metadata_file = self._get_batch_dir(batch_id) / "batch_metadata.json"
        if not metadata_file.exists():
            return False
        with open(metadata_file, "r") as f:
            data = json.load(f)
        if not isinstance(data.get("metadata"), dict):
            data["metadata"] = {}
        changed = bool(edit(data.setdefault("results", []), data["metadata"]))
        if changed:
            with open(metadata_file, "w") as f:
                json.dump(data, f, indent=2)
        return changed

    @staticmethod
    def _points_at(path_value, batch_dir: Path, target: Path) -> bool:
        """Whether a result path (relative to the batch dir, or absolute) is ``target``."""
        if not path_value:
            return False
        p = Path(path_value)
        if not p.is_absolute():
            p = batch_dir / p
        return os.path.abspath(p) == os.path.abspath(target)

    def delete_video(self, batch_id: str, video_rel: str) -> bool:
        """Delete one clip and clear it from the batch record. False when absent.

        Raises PathEscapesRoot for a path outside the batch directory.
        """
        batch_dir = self._get_batch_dir(batch_id)
        target = contained(batch_dir, video_rel)
        if not target.is_file():
            return False
        target.unlink()

        def _edit(results, _metadata):
            changed = False
            for r in results:
                if self._points_at(_result_get(r, "video_path"), batch_dir, target):
                    _result_set(r, "video_path", None)
                    changed = True
            return changed

        try:
            self._edit_batch_record(batch_id, _edit)
        except Exception as e:
            logger.warning(f"Deleted {target.name} but could not update batch {batch_id}: {e}")
        return True

    @staticmethod
    def _clip_rename_target(current: str, requested: str) -> str:
        """The file name a clip rename writes; the clip keeps its extension.

        Raises VideoRenameError for an empty name, a path, a different video
        extension, or a name with no usable characters.
        """
        from werkzeug.utils import secure_filename

        name = (requested or "").strip()
        if not name:
            raise VideoRenameError("Enter a new name.")
        if "/" in name or "\\" in name:
            raise VideoRenameError("Enter a file name only, without folders.")
        ext = Path(current).suffix
        given = Path(name).suffix
        if ext and given.lower() != ext.lower():
            if given.lower() in _VIDEO_SUFFIXES:
                raise VideoRenameError(f"The video stays {ext}; keep that extension.")
            name += ext
        safe = secure_filename(name)
        if not safe or (ext and (safe.lower() == ext.lower() or not safe.lower().endswith(ext.lower()))):
            raise VideoRenameError("That name has no usable characters; use letters or digits.")
        return safe

    def rename_video(self, batch_id: str, video_rel: str, new_name: str) -> Dict:
        """Rename one clip and everything that points at it.

        ``video_rel`` is the clip's path relative to the batch directory, as
        its result carries it; ``new_name`` is a bare file name, and the clip's
        extension is added when it is left off. The thumbnail and the
        .metrics.json sidecar follow the clip, and the batch record (in memory
        and on disk) and the clip's Documents row are repointed. Returns
        {"video_path", "thumbnail_path", "old_video_path"}, the result's paths
        after and before. Raises VideoRenameError (with an HTTP status) for a
        rename the caller has to change, PathEscapesRoot for a path outside
        the batch.
        """
        batch_dir = self._get_batch_dir(batch_id)
        src = contained(batch_dir, video_rel)
        if not src.is_file():
            raise VideoRenameError("Video not found.", 404)
        dst = src.with_name(self._clip_rename_target(src.name, new_name))
        old_rel = os.path.relpath(src, batch_dir)
        out = {
            "video_path": os.path.relpath(dst, batch_dir),
            "thumbnail_path": None,
            "old_video_path": old_rel,
        }
        if dst == src:
            out["video_path"] = old_rel
            return out
        if dst.exists():
            raise VideoRenameError(f"A file named {dst.name} already exists in this batch.", 409)

        moved = []  # (from, to) renames to undo if the record cannot be saved
        src.rename(dst)
        moved.append((src, dst))

        def _edit(results, _metadata):
            changed = False
            for r in results:
                old_value = _result_get(r, "video_path")
                if not self._points_at(old_value, batch_dir, src):
                    continue
                new_value = str(dst) if Path(old_value).is_absolute() else str(Path(old_value).with_name(dst.name))
                _result_set(r, "video_path", new_value)
                frames = _result_get(r, "frame_paths") or []
                if any(self._points_at(fp, batch_dir, src) for fp in frames):
                    _result_set(r, "frame_paths", [
                        new_value if self._points_at(fp, batch_dir, src) else fp for fp in frames
                    ])
                thumb_value = _result_get(r, "thumbnail_path")
                if thumb_value:
                    new_thumb_value = self._move_clip_thumbnail(thumb_value, batch_dir, src, dst, moved)
                    _result_set(r, "thumbnail_path", new_thumb_value)
                    thumb_value = new_thumb_value
                if not changed:
                    out["video_path"], out["thumbnail_path"] = new_value, thumb_value
                changed = True
            return changed

        try:
            self._edit_batch_record(batch_id, _edit)
        except Exception:
            for a, b in reversed(moved):
                try:
                    b.rename(a)
                except OSError as undo_err:
                    logger.error(f"Could not undo rename {b} -> {a}: {undo_err}")
            raise

        sidecar = src.with_name(src.name + ".metrics.json")
        new_sidecar = dst.with_name(dst.name + ".metrics.json")
        if sidecar.exists() and not new_sidecar.exists():
            try:
                sidecar.rename(new_sidecar)
            except OSError as e:
                logger.warning(f"Could not move metrics sidecar for {dst.name}: {e}")
        self._repoint_document(src, dst)
        return out

    @staticmethod
    def _move_clip_thumbnail(thumb_value: str, batch_dir: Path, src: Path, dst: Path, moved: list) -> str:
        """Rename a clip's ``<stem>_thumb.jpg`` to match the new clip name.

        Returns the result's new thumbnail path, or ``thumb_value`` unchanged
        when the thumbnail has another name, is missing, or the target exists.
        """
        thumb = Path(thumb_value)
        thumb_abs = thumb if thumb.is_absolute() else batch_dir / thumb
        if thumb.name != f"{src.stem}_thumb.jpg" or not thumb_abs.is_file():
            return thumb_value
        new_abs = thumb_abs.with_name(f"{dst.stem}_thumb.jpg")
        if new_abs.exists():
            return thumb_value
        thumb_abs.rename(new_abs)
        moved.append((thumb_abs, new_abs))
        return str(new_abs) if thumb.is_absolute() else str(thumb.with_name(new_abs.name))

    @staticmethod
    def _repoint_document(old_path: Path, new_path: Path) -> None:
        """Point the clip's Documents row at its new file name. Never raises.

        The row's path is the file's location relative to UPLOAD_DIR, the way
        output_registration.register_file wrote it.
        """
        try:
            base = os.path.abspath(UPLOAD_DIR)
            old_db_path = os.path.relpath(os.path.abspath(old_path), base)
            new_db_path = os.path.relpath(os.path.abspath(new_path), base)
            if old_db_path.startswith(".."):
                return
            from flask import has_app_context
            from backend.models import Document, db
            from backend.utils.filename_resolver import resolve_filename

            def _apply():
                try:
                    doc = Document.query.filter_by(path=old_db_path).first()
                    if doc is None:
                        return
                    doc.path = new_db_path
                    doc.filename = resolve_filename(
                        doc.folder_id, new_path.name, db.session, Document, exclude_id=doc.id,
                    )
                    db.session.commit()
                except Exception:
                    db.session.rollback()
                    raise

            if has_app_context():
                _apply()
            else:
                from backend.app import get_or_create_app
                with get_or_create_app().app_context():
                    try:
                        _apply()
                    finally:
                        db.session.remove()
        except Exception as e:
            logger.error(f"Clip renamed to {new_path.name} but its Documents row was not updated: {e}")

    def get_preview_thumbnail(self, batch_id: str) -> Optional[Path]:
        batch_dir = self._get_batch_dir(batch_id)
        if batch_dir.exists():
            thumbs = sorted(batch_dir.glob("**/thumbnails/*.jpg"))
            if thumbs:
                return thumbs[0]
        return None

    def combine_frames(self, batch_id: str, item_id: Optional[str] = None, fps: int = 7) -> Optional[str]:
        batch_dir = self._get_batch_dir(batch_id)
        if not batch_dir.exists():
            return None

        # Determine target item directory
        item_dir: Optional[Path] = None
        if item_id:
            try:
                candidate = contained(batch_dir, item_id)
            except PathEscapesRoot:
                return None
            if candidate.exists():
                item_dir = candidate
        else:
            # Best-effort fallback: use the first item frames directory
            candidates = sorted(batch_dir.glob("*/frames"))
            if candidates:
                item_dir = candidates[0].parent

        if not item_dir:
            return None

        frames_dir = item_dir / "frames"
        videos_dir = item_dir / "videos"
        if not frames_dir.exists():
            return None
        videos_dir.mkdir(parents=True, exist_ok=True)

        # Each item_dir holds a single rendered video — give it a clean,
        # timestamped name to ensure unique filenames across runs.
        from datetime import datetime
        video_timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        video_path = videos_dir / f"video_{video_timestamp}.mp4"
        if video_path.exists():
            # Same item_dir got re-rendered (rare). Add a sequential suffix
            # using the same Files-app convention the resolver uses.
            from backend.utils.filename_resolver import _split_existing_suffix
            stem, n = _split_existing_suffix(f"video_{video_timestamp}")
            while video_path.exists():
                n += 1
                video_path = videos_dir / f"{stem} ({n}).mp4"
        combined = self.video_generator._combine_frames_to_video(frames_dir, video_path, fps)
        if not combined:
            return None

        rel_path = str(Path(combined).relative_to(batch_dir))

        # Update in-memory status if present
        with self.batch_lock:
            status = self.active_batches.get(batch_id)
            if status:
                for res in status.results:
                    if res.item_id == item_dir.name:
                        res.video_path = rel_path
                        res.success = res.success or bool(res.frame_paths)
                self._save_metadata(status)
                return rel_path

        # Update persisted metadata if batch not active
        metadata_file = batch_dir / "batch_metadata.json"
        if metadata_file.exists():
            try:
                with open(metadata_file, "r") as f:
                    data = json.load(f)
                for res in data.get("results", []):
                    if res.get("item_id") == item_dir.name:
                        res["video_path"] = rel_path
                with open(metadata_file, "w") as f:
                    json.dump(data, f, indent=2)
            except Exception as e:
                logger.warning(f"Failed to update metadata after combining frames: {e}")

        return rel_path


_batch_video_generator_instance: Optional[BatchVideoGenerator] = None


def keyframe_refusal(params: dict) -> Optional[dict]:
    """Why a text batch that draws a keyframe still for each clip (Keyframe →
    I2V, or a Cast) cannot run on this machine, or None.

    ``{"error", "model", "install"}``: the refusal, the model that is missing,
    and how a page installs it (``{"kind", "body"}`` as
    frontend/src/stores/useModelDownloadsStore.js names the downloaders; None
    when installing would not help). Checked on the request and again before
    the still is drawn. ``params`` are a batch's saved settings; without a
    ``model`` the animator is not checked.

    Not checked: a Cast with an approved still picked as the start frame (no
    still is drawn), and a still with the person's own image LoRAs and no
    Cast, which renders on the base those LoRA files name.
    """
    from backend.services.job_types import RenderFailure, failure_kind
    meta = params.get("metadata") or {}
    subject_ids = [int(s) for s in (params.get("subject_ids") or []) if str(s).strip()]
    if not (params.get("cinematic_keyframe") or subject_ids):
        return None

    model = params.get("model") or ""
    if model:
        from backend.services.video_model_registry import (
            VIDEO_MODEL_REGISTRY, i2v_model_for, preflight_video_model)
        animator = i2v_model_for(model)
        if animator and animator != model:
            ready, why = preflight_video_model(animator)
            if not ready and failure_kind(why) == RenderErrorKind.MODEL_NOT_INSTALLED:
                name = (VIDEO_MODEL_REGISTRY.get(animator) or {}).get("name") or animator
                return {
                    "error": RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
                        f"Keyframe → I2V animates each still with {name}, which is not installed. "
                        "Install it in Manage Video Models, or turn Keyframe → I2V off.")),
                    "model": animator,
                    "install": {"kind": "video", "body": {"model_id": animator}},
                }

    if subject_ids:
        if meta.get("keyframe_sample_id"):
            return None
        from backend.services.character_still_pipeline import cast_base_need
        need = cast_base_need(subject_ids)
        if not need:
            return None
        return {
            "error": RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
                f"The Cast's keyframe still cannot be drawn: {need['message']}")),
            "model": need["model"], "install": need["install"],
        }
    if meta.get("image_loras"):
        return None

    key = str(meta.get("keyframe_model") or DEFAULT_KEYFRAME_MODEL).strip().lower()
    if key in ("from-lora", "from_lora", "auto"):
        key = DEFAULT_KEYFRAME_MODEL
    from backend.services.music_video_service import keyframe_model_rows
    row = next((r for r in keyframe_model_rows() if r["id"] == key), None)
    if row is None or row["installed"] is not False:
        return None
    where = "Manage Video Models" if row["install"]["kind"] == "video" else "Manage Image Models"
    return {
        "error": RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
            f"The keyframe model {row['name']} is not installed, so the Keyframe → I2V still cannot be drawn. "
            f"Install it in {where}, pick an installed keyframe model, or turn Keyframe → I2V off.")),
        "model": row["id"], "install": row["install"],
    }


def get_batch_video_generator() -> BatchVideoGenerator:
    global _batch_video_generator_instance
    if _batch_video_generator_instance is None:
        _batch_video_generator_instance = BatchVideoGenerator()
    return _batch_video_generator_instance


def existing_batch_video_generator() -> Optional[BatchVideoGenerator]:
    """The generator if this process has made one; never starts its worker."""
    return _batch_video_generator_instance

