
import copy
import hashlib
import logging
import json
import threading
import subprocess
import time
import os
import tempfile
import shutil
import urllib.request
import urllib.parse
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
import uuid

import requests

logger = logging.getLogger(__name__)

from backend.services.user_video_models import resolve_text_encoder

from backend.config import COMFYUI_URL

try:
    from backend.config import CACHE_DIR, COMFYUI_OUTPUT_DIR, COMFYUI_DIR
    config_available = True
except ImportError:
    config_available = False
    CACHE_DIR = "/tmp/guaardvark_cache"
    COMFYUI_DIR = None

# Wan loader filenames are DERIVED from the shared registry (issue #36) so the
# generator always loads exactly what the downloader wrote — no third hand-edited
# copy to drift. Falls back to {} if the registry can't be imported; the loaders
# already tolerate a missing entry, so import never hard-fails over this.
try:
    from backend.services.video_model_registry import wan_comfyui_map as _wan_comfyui_map
    from backend.services.video_model_registry import ltx_comfyui_map as _ltx_comfyui_map
    from backend.services.video_model_registry import hunyuan_comfyui_map as _hunyuan_comfyui_map
    from backend.services.video_model_registry import minimax_comfyui_map as _minimax_comfyui_map
    from backend.services.video_model_registry import cogvideox_comfyui_map as _cogvideox_comfyui_map
except Exception:  # pragma: no cover - defensive
    def _wan_comfyui_map():
        return {}

    def _ltx_comfyui_map():
        return {}

    def _hunyuan_comfyui_map():
        return {}

    def _minimax_comfyui_map():
        return {}

    def _cogvideox_comfyui_map():
        return {}

from backend.services.comfyui_video_workflows import ComfyUIVideoWorkflowMixin
from backend.services import video_render_limits as render_limits
from backend.services.video_render_limits import family_frame_count
from backend.services.job_types import RenderErrorKind, RenderFailure, failure_kind, render_failed
from backend.utils import made_with
from backend.utils.model_file_integrity import file_complete

# How long a render waits for the orchestrator to free the registry estimate
# before it gives up instead of queuing into a starved card. Same budget the
# image batch runner uses (GUAARDVARK_IMAGE_VRAM_WAIT_S).
VRAM_WAIT_ENV = "GUAARDVARK_VIDEO_VRAM_WAIT_S"
VRAM_WAIT_DEFAULT_S = 600.0

# Consecutive missed liveness probes (~4 s each: HTTP timeout + 2 s sleep)
# before a queued prompt is declared orphaned. Large model loads legitimately
# exceed five: loading a 20 GB+ transformer on a 16 GB card stalls Comfy's
# HTTP server well past 20 s (observed 247 s renders with ~30 s silent loads
# on an RTX 5080 / 30 GB RAM box), and the 22B LTX loads were falsely failed
# at 5. Thirty tolerates about two minutes of silence.
DEAD_PROBE_LIMIT = 30


# Connect, then the longest silence allowed while ComfyUI sends a result file.
VIEW_DOWNLOAD_TIMEOUT = (5, 300)


def download_comfyui_view(view_url: str, params: dict, destination) -> None:
    """Save one file from ComfyUI's /view to ``destination``. Raises on an HTTP
    error or a stalled transfer; a partial file is never left at ``destination``."""
    destination = Path(destination)
    part = destination.with_name(destination.name + ".part")
    with requests.get(view_url, params=params, stream=True, timeout=VIEW_DOWNLOAD_TIMEOUT) as resp:
        resp.raise_for_status()
        try:
            with open(part, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=1 << 20):
                    fh.write(chunk)
            os.replace(part, destination)
        finally:
            part.unlink(missing_ok=True)


def _looks_like_blank_video(video_path) -> Optional[str]:
    """Zero-placebo guard for the ComfyUI/Wan path (issue #36 Phase 3).

    Returns a human-readable REASON string if the rendered file is obviously not a
    real video — missing, an empty/stub mux, or fully black for ~its whole
    duration — else None (looks fine). ComfyUI can emit a black clip when a loader
    silently fails (e.g. a missing model quant), and the old code reported that as
    success. This mirrors the offline path's no-placebo guard.

    FAIL-OPEN: if ffmpeg is unavailable or we can't decode/measure the file, return
    None. Never block a real render just because the *checker* couldn't run — the
    point is to catch the obvious blank, not to gate on inspection success.
    """
    import re
    import subprocess
    try:
        from pathlib import Path as _P
        p = _P(video_path)
        if not p.exists():
            return "render produced no output file"
        size = p.stat().st_size
        if size < 10 * 1024:  # a real clip is far larger; <10KB is a stub/empty mux
            return f"render output is only {size} bytes — an empty/failed clip"
        if p.suffix.lower() not in (".mp4", ".webm", ".avi", ".mov"):
            return None  # not a container we can black-scan; size check already passed

        # blackdetect with pic_th=0.98 flags ~fully-black frames only. A real clip —
        # even a dark/cinematic one — is not 98%-black pixels for ~its whole runtime,
        # so this only trips on a genuinely blank render (very low false-positive).
        try:
            proc = subprocess.run(
                ["ffmpeg", "-hide_banner", "-nostats", "-i", str(p),
                 "-vf", "blackdetect=d=0.1:pic_th=0.98", "-an", "-f", "null", "-"],
                capture_output=True, text=True, timeout=120,
            )
        except FileNotFoundError:
            # No ffmpeg binary: decode with PyAV (backend/requirements.txt) instead.
            from backend.services.video_consistency_metrics import inspect_video_frames
            frames = inspect_video_frames(p)
            sampled = len(frames.get("sampled") or [])
            if frames.get("readable") and sampled and frames.get("black_sampled") == sampled:
                return f"render is black in all {sampled} sampled frames — a blank/failed clip"
            return None
        stderr = proc.stderr or ""
        dur_m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
        if not dur_m:
            return None  # couldn't read duration -> fail open
        h, m, s = dur_m.groups()
        total = int(h) * 3600 + int(m) * 60 + float(s)
        black = sum(float(x) for x in re.findall(r"black_duration:(\d+(?:\.\d+)?)", stderr))
        if total > 0 and black >= 0.95 * total:
            return f"render is black for {black:.1f}s of {total:.1f}s — a blank/failed clip"
        return None
    except Exception as e:  # noqa: BLE001 — fail open on a broken checker
        logger.debug(f"blank-video check skipped ({e})")
        return None


def reference_count_error(limits: dict, entry_name: str, images: list, videos: list,
                          audios: list) -> Optional[str]:
    """One sentence when a reference request breaks the model's ref_limits,
    else None. Videos are ``{"path", "audio_path"?, "include_audio"?}``; a
    separate soundtrack counts as a file of its own."""
    if not images and not videos:
        return (f"{entry_name} needs at least one reference image or clip; audio "
                f"cannot be the only reference.")
    for kind, items, key in (("image", images, "images"), ("clip", videos, "videos"), ("audio", audios, "audios")):
        cap = (limits or {}).get(key)
        if cap is not None and len(items) > cap:
            return f"{entry_name} takes at most {cap} reference {kind}s; {len(items)} given."
    total = len(images) + len(videos) + len(audios) + sum(
        1 for v in videos if isinstance(v, dict) and v.get("audio_path")
    )
    files = (limits or {}).get("files")
    if files and total > files:
        return f"{entry_name} takes at most {files} reference files; {total} given."
    return None


def _h3_latent_frames(frames: int) -> int:
    """Latent frames H3 gives ``frames`` video frames: the count snaps up to
    the 17k+5 grid, and each 17 frames become 5 latent ones (the node's
    temporal_shape)."""
    n = max(5, int(frames or 0))
    n += (5 - n % 17) % 17
    return 2 if n <= 5 else ((n - 5) // 17) * 5 + 2


def _h3_grid_floor(frames: float) -> int:
    """The longest 17k+5 frame count not over ``frames``: what the reference
    node reads of a clip that long."""
    n = max(5, int(frames))
    return ((n - 5) // 17) * 17 + 5


def reference_clip_frames(budget: Optional[int], render_frames: int, width: int, height: int,
                          pictures: int, clips: int) -> Optional[int]:
    """Frames of reference video each clip may add on a card whose board has a
    measured token budget (tier_defaults ref_token_budget). Clips and pictures
    are read at the render's pixel area, so every latent frame costs
    (width/16)*(height/16) tokens; the render's latent frames and one per
    picture come first and the clips share the rest, on the 17k+5 grid. None
    when no budget is declared or no clip is on the board; 0 when nothing is
    left."""
    if not budget or not clips:
        return None
    patches = max(1, (int(width) // 16) * (int(height) // 16))
    room = (int(budget) // patches - _h3_latent_frames(render_frames) - int(pictures)) // int(clips)
    if room < 2:
        return 0
    return ((room - 2) // 5) * 17 + 5


def _media_seconds(path) -> Optional[float]:
    """Seconds of the media at ``path``, or None when ffprobe cannot tell."""
    from backend.services.connections.media import probe_duration
    return probe_duration(str(path)) if path else None


def _media_dims(path) -> Optional[tuple]:
    """(width, height) of the first video stream at ``path``, or None."""
    if not path:
        return None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        w, h = (int(v) for v in out.stdout.strip().split(",")[:2])
        return (w, h) if w > 0 and h > 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _media_has_audio(path) -> Optional[bool]:
    """True when ``path`` has an audio stream, False when it has none, None
    when ffprobe is missing or cannot read the file."""
    if not path:
        return None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return bool(out.stdout.strip())


@dataclass
class VideoGenerationRequest:
    prompt: str = ""
    negative_prompt: str = ""
    model: str = "cogvideox-5b"
    duration_frames: int = 25
    fps: int = 24  # 24fps default — Wan 5B is 24fps-native (was 7 → choppy slow-motion)
    width: int = 512
    height: int = 512
    motion_strength: float = 1.0
    num_inference_steps: int = 25
    guidance_scale: float = 7.5
    # False: the caller named no guidance and guidance_scale is a placeholder;
    # with GUAARDVARK_VIDEO_REFERENCE_DEFAULTS the model's own value replaces it.
    cfg_explicit: bool = False
    seed: Optional[int] = None
    generate_frames_only: bool = False
    frames_per_batch: int = 1
    combine_frames: bool = False
    output_dir: Optional[Path] = None
    metadata: Dict[str, str] = field(default_factory=dict)
    interpolation_multiplier: int = 2  # 1 = no interpolation, 2 = double fps, 4 = quad fps
    prompt_style: str = "cinematic"   # Enhancement style: cinematic, realistic, artistic, anime, none
    enhance_prompt: bool = True       # False: the prompt is sent as typed
    # prompt_enhancer.VIDEO_ENHANCE_LEVELS: "picks" adds the Prompt style and
    # Motion words only; "full" also the fixed quality and motion terms.
    enhance_level: str = "picks"
    fidelity_mode: bool = False       # Exact text: leaves the style words out
    wan_sampler_profile: Optional[str] = None  # Wan 5B: "adaptive" | "official" (see WAN5B_SAMPLER_PROFILES)
    # Deprecated, ignored: FreeU patches UNet skip connections and every routed
    # model is a transformer. Kept so older callers passing freeu= still construct.
    freeu: bool = False
    face_restore: bool = False
    lora_name: Optional[str] = None
    # None: the LoRA's own strength (its catalog entry's, else
    # DEFAULT_ADAPTER_STRENGTH), as an adapter picked without one gets.
    lora_strength: Optional[float] = None
    # User-catalog LoRAs: [{"id": "user-...", "strength": 0.7}]
    adapters: List[Dict] = field(default_factory=list)
    # User-catalog text encoder id that replaces the model's shipped CLIPLoader file.
    text_encoder: Optional[str] = None
    # Capability-contract inputs (backend/services/video_model_registry.py).
    # A model that does not declare the capability rejects the field with a
    # plain message instead of ignoring it.
    speed_profile: Optional[str] = None       # id from the model's speed_profiles
    style_embedding: Optional[str] = None     # id from the model's style_embeddings
    first_frame_path: Optional[str] = None    # alias of metadata["image_path"]
    last_frame_path: Optional[str] = None     # l2v / flf2v on models with those modes
    # Long takes, on models that declare ``long_take``: pictures pinned at any
    # frames ([{"path": str, "frame": int}], frame 0 required; a row may add
    # "strength" and "strength_low", 0 to 1, see _pin_wan_frames) and the context
    # windows for a take longer than one clip (True: the model's declared
    # window; a dict overrides its keys). See backend/services/long_shot.py.
    pinned_frames: List[Dict] = field(default_factory=list)
    context_window: Optional[Any] = None
    # Anchors for models with audio_in: [{"kind": "audio"|"image", "path": str,
    # "frame_idx": int, "seek_s": float, "duration_s": float}]
    guides: List[Dict] = field(default_factory=list)
    # Reference inputs for ref2v models (paths on this machine).
    ref_images: List[str] = field(default_factory=list)
    ref_videos: List[Dict] = field(default_factory=list)   # {"path": str, "audio_path": str|None}
    ref_audios: List[str] = field(default_factory=list)
    language: str = "English"                 # dialogue language for the prompt compiler
    h3_intent: Optional[Dict] = None          # structured intent, compiled by h3_prompt_compiler


@dataclass
class VideoGenerationResult:
    success: bool
    prompt_used: str = ""
    video_path: Optional[str] = None
    frame_paths: List[str] = field(default_factory=list)
    thumbnail_path: Optional[str] = None
    error: Optional[str] = None
    metadata: Dict[str, str] = field(default_factory=dict)
    # True when the clip carries a soundtrack the model generated (H3 today;
    # LTX once its audio latent is decoded). Mirrored as metadata["has_audio"].
    has_audio: bool = False
    # job_types.RenderErrorKind value of a failure, set with the error.
    error_kind: Optional[str] = None

    def __post_init__(self):
        if self.error and not self.error_kind:
            kind = failure_kind(self.error)
            self.error_kind = kind.value if kind else None

    def fail(self, kind, message: str) -> "VideoGenerationResult":
        """Mark the result failed with a kind (job_types.RenderErrorKind); a
        message that already carries a kind keeps it."""
        k = failure_kind(message) or RenderErrorKind(kind)
        self.success = False
        self.error = str(message)
        self.error_kind = k.value
        return self


class ComfyUIVideoGenerator(ComfyUIVideoWorkflowMixin):

    # Prompt ids this process has queued, newest last. Class-level because
    # generate and cancel do not always hold the same generator: the batch
    # runner uses the module singleton, the router keeps its own instance and
    # replaces it on every get_active_generator(). Bounded. Every waiter forgets
    # its id when its prompt ends.
    _queued_prompts: deque = deque(maxlen=16)
    _queued_prompts_lock = threading.Lock()

    @classmethod
    def _track_prompt(cls, prompt_id: str) -> None:
        with cls._queued_prompts_lock:
            cls._queued_prompts.append(prompt_id)

    @classmethod
    def _forget_prompt(cls, prompt_id: str) -> None:
        with cls._queued_prompts_lock:
            try:
                cls._queued_prompts.remove(prompt_id)
            except ValueError:
                pass

    @classmethod
    def _known_prompts(cls) -> List[str]:
        with cls._queued_prompts_lock:
            return list(cls._queued_prompts)

    def __init__(self):
        project_root = Path(__file__).parent.parent.parent

        self.comfy_url = COMFYUI_URL

        self.templates_dir = project_root / "data" / "templates"
        self.templates_dir.mkdir(parents=True, exist_ok=True)

        self.cache_dir = Path(CACHE_DIR) / "generated_videos"
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        # Default output dir for standalone (non-batch) video generation
        try:
            from backend.config import UPLOAD_DIR as _upload_dir
            self.default_output_dir = Path(_upload_dir) / "Videos"
        except ImportError:
            self.default_output_dir = self.cache_dir
        self.default_output_dir.mkdir(parents=True, exist_ok=True)

        self.comfy_output_dir = Path(COMFYUI_OUTPUT_DIR if config_available else os.environ.get('COMFYUI_OUTPUT_DIR', os.path.join(os.environ.get('GUAARDVARK_ROOT', '.'), 'data', 'outputs', 'video')))

        self.service_available = self._check_comfyui_connection()
        self._object_info_cache: Optional[dict] = None
        self._vram_booking: Optional[str] = None
        self._project_root = project_root

        if self.service_available:
            logger.debug(f"ComfyUI video generator connected to {self.comfy_url}")
        else:
            logger.warning(f"ComfyUI not available at {self.comfy_url}. Video generation will fail unless ComfyUI is started.")

    def _get_object_info(self) -> dict:
        """Fetch ComfyUI /object_info once and cache (node class availability probe)."""
        if self._object_info_cache is not None:
            return self._object_info_cache
        try:
            response = requests.get(f"{self.comfy_url}/object_info", timeout=5)
            response.raise_for_status()
            self._object_info_cache = response.json()
        except Exception as e:
            # Not cached: ComfyUI is often stopped while another GPU job runs, and an
            # empty cache would report every node missing until the backend restarts.
            logger.debug(f"Could not fetch ComfyUI object_info: {e}")
            return {}
        return self._object_info_cache

    def comfy_node_available(self, class_type: str) -> bool:
        if not self.service_available and not self._check_comfyui_connection():
            return False
        return class_type in self._get_object_info()

    def _check_comfyui_connection(self) -> bool:
        try:
            response = requests.get(self.comfy_url, timeout=2)
            return response.status_code == 200
        except requests.exceptions.RequestException:
            return False

    def _upload_input_file(self, path: str, kind: str = "image") -> Optional[str]:
        """Copy a local file into ComfyUI's input/ and return the name its
        loader nodes use. ComfyUI has only /upload/image, but it stores any
        file (server.py compares bytes, it does not decode), so audio guides
        travel the same road and LoadAudio finds them by name."""
        try:
            # Named by content: two renders that each upload a "start.png" must
            # not replace each other's file between the upload and the load.
            digest = hashlib.sha1()
            with open(path, 'rb') as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    digest.update(block)
            source = Path(path)
            name = f"{source.stem}-{digest.hexdigest()[:12]}{source.suffix}"
            with open(path, 'rb') as f:
                files = {'image': (name, f)}
                data = {'type': 'input', 'overwrite': 'true'}
                response = requests.post(
                    f"{self.comfy_url}/upload/image",
                    files=files,
                    data=data,
                    timeout=60,
                )
                response.raise_for_status()

            result = response.json()
            uploaded_name = result.get("name")
            logger.info(f"Uploaded {kind} to ComfyUI as: {uploaded_name}")
            return uploaded_name

        except Exception as e:
            logger.error(f"Failed to upload {kind} to ComfyUI: {e}")
            return None

    def _upload_image_to_comfyui(self, image_path: str) -> Optional[str]:
        return self._upload_input_file(image_path, "image")

    def _prepare_guide_audio(
        self, path: str, seek_s: float = 0.0, duration_s: float = 0.0, max_s: Optional[float] = None
    ) -> str:
        """Return a WAV holding just the slice a guide needs. The encoder should
        never see a three-minute song when the clip is five seconds long, so the
        slice is cut with ffmpeg into the cache before upload. Returns the
        original path when there is nothing to cut."""
        limit = float(duration_s or 0)
        if max_s:
            limit = min(limit, float(max_s)) if limit else float(max_s)
        if not seek_s and not limit:
            return path
        base = Path(getattr(self, "cache_dir", None) or Path(tempfile.gettempdir())) / "h3_guides"
        base.mkdir(parents=True, exist_ok=True)
        out = base / f"{uuid.uuid4().hex}.wav"
        cmd = ["ffmpeg", "-y", "-i", str(path), "-ss", str(float(seek_s or 0))]
        if limit:
            cmd += ["-t", str(limit)]
        cmd += ["-vn", "-acodec", "pcm_s16le", str(out)]
        proc = subprocess.run(cmd, capture_output=True, timeout=120)
        if proc.returncode != 0 or not out.exists() or out.stat().st_size == 0:
            tail = (proc.stderr or b"").decode(errors="replace").strip().splitlines()[-1:] or [""]
            raise RuntimeError(f"ffmpeg could not cut the guide audio: {tail[0]}")
        return str(out)


    def _prepare_reference_clip(self, path: str, width: int, height: int, max_s: Optional[float] = None) -> str:
        """Return the clip as the reference graph should read it: no larger than
        the render's pixel area and no longer than ``max_s``. The node reads a
        clip at its own size up to a 768x1344 canvas, and every frame of it
        rides through every sampling step beside the clip being rendered, so a
        1080p clip costs about 2.5 times the memory of a 480p one. Pictures get
        the same treatment from the node's "match" sizing. Returns the original
        path when the clip is inside both limits or cannot be read."""
        dims = _media_dims(path)
        seconds = _media_seconds(path)
        area = int(width or 0) * int(height or 0)
        size = None
        if dims and area and dims[0] * dims[1] > area:
            k = (area / (dims[0] * dims[1])) ** 0.5
            size = (max(32, int(dims[0] * k) // 32 * 32), max(32, int(dims[1] * k) // 32 * 32))
        cut = max_s if (max_s and seconds is not None and seconds > max_s + 0.01) else None
        if not size and not cut:
            return path
        base = Path(getattr(self, "cache_dir", None) or Path(tempfile.gettempdir())) / "h3_refs"
        base.mkdir(parents=True, exist_ok=True)
        out = base / f"{uuid.uuid4().hex}.mp4"
        cmd = ["ffmpeg", "-y", "-i", str(path)]
        if cut:
            cmd += ["-t", f"{cut:.3f}"]
        if size:
            cmd += ["-vf", f"scale={size[0]}:{size[1]}:flags=lanczos"]
        cmd += ["-c:v", "libx264", "-crf", "16", "-preset", "fast", "-c:a", "aac", str(out)]
        proc = subprocess.run(cmd, capture_output=True, timeout=300)
        if proc.returncode != 0 or not out.exists() or out.stat().st_size == 0:
            tail = (proc.stderr or b"").decode(errors="replace").strip().splitlines()[-1:] or [""]
            raise RuntimeError(f"ffmpeg could not prepare the reference clip: {tail[0]}")
        logger.info("Reference clip %s prepared at %s%s", Path(path).name,
                    f"{size[0]}x{size[1]}" if size else "its own size", f", first {cut:g} s" if cut else "")
        return str(out)

    # ── CogVideoX model mapping ──────────────────────────────────────────────

    # cogvideox-5b is a diffusers snapshot the registry installs under
    # models/CogVideo/CogVideoX-5b; the wrapper's DownloadAndLoadCogVideoModel
    # resolves that hub id to the same directory and only reaches for Hugging
    # Face when the directory is absent (and the launch environment now forbids
    # that: HF_HUB_OFFLINE in plugins/comfyui/scripts/start.sh).
    COGVIDEOX_MODELS = {
        "cogvideox-5b": "THUDM/CogVideoX-5b",
        # I2V is deliberately NOT a hub id: it loads the registry's single file
        # through CogVideoXModelLoader. See COGVIDEOX_I2V_FILES.
        "cogvideox-5b-i2v": None,
    }
    # Single-file CogVideoX loader map — DERIVED from the registry like Wan/LTX.
    COGVIDEOX_I2V_FILES = _cogvideox_comfyui_map()

    # ── Wan 2.2 model mapping ────────────────────────────────────────────────
    # DERIVED from the shared registry (backend/services/video_model_registry.py)
    # so these loader paths can never drift from what the downloader writes
    # (issue #36). To change a Wan filename, edit the registry's `files` — not here.
    WAN22_MODELS = _wan_comfyui_map()
    # LTX-2.3 loader map — same SSOT pattern as Wan.
    LTX_MODELS = _ltx_comfyui_map()
    # HunyuanVideo loader map — same SSOT pattern.
    HUNYUAN_MODELS = _hunyuan_comfyui_map()
    # MiniMax H3 loader map — same SSOT pattern.
    MINIMAX_MODELS = _minimax_comfyui_map()

    @classmethod
    def _ensure_wan_models(cls) -> dict:
        """Re-derive the Wan loader map from the registry.

        Import-time freeze used to stick at the first non-empty result, which
        hid user-catalog models added later in the process. The map is small.
        """
        try:
            from backend.services.video_model_registry import wan_comfyui_map
            fresh = wan_comfyui_map() or {}
            if fresh:
                cls.WAN22_MODELS = fresh
        except Exception:  # pragma: no cover - defensive
            pass
        return cls.WAN22_MODELS

    @classmethod
    def _ensure_ltx_models(cls) -> dict:
        """Re-derive the LTX loader map from the registry (includes user catalog)."""
        try:
            from backend.services.video_model_registry import ltx_comfyui_map
            fresh = ltx_comfyui_map() or {}
            if fresh:
                cls.LTX_MODELS = fresh
        except Exception:  # pragma: no cover - defensive
            pass
        return cls.LTX_MODELS

    @classmethod
    def _ensure_hunyuan_models(cls) -> dict:
        """Re-derive the HunyuanVideo loader map from the registry (includes user catalog)."""
        try:
            from backend.services.video_model_registry import hunyuan_comfyui_map
            fresh = hunyuan_comfyui_map() or {}
            if fresh:
                cls.HUNYUAN_MODELS = fresh
        except Exception:  # pragma: no cover - defensive
            pass
        return cls.HUNYUAN_MODELS

    @classmethod
    def _ensure_minimax_models(cls) -> dict:
        """Re-derive the MiniMax H3 loader map from the registry (includes user catalog)."""
        try:
            from backend.services.video_model_registry import minimax_comfyui_map
            fresh = minimax_comfyui_map() or {}
            if fresh:
                cls.MINIMAX_MODELS = fresh
        except Exception:  # pragma: no cover - defensive
            pass
        return cls.MINIMAX_MODELS

    @classmethod
    def _model_family(cls, model: str) -> str:
        cls._ensure_wan_models()  # unfreeze the map if it froze empty at import
        cls._ensure_ltx_models()
        cls._ensure_hunyuan_models()
        cls._ensure_minimax_models()
        if model in cls.MINIMAX_MODELS or str(model).startswith("minimax"):
            return "minimax"
        if cls._registry_type(model) == "pan2":
            return "pan2"
        if cls._registry_type(model) == "wan_s2v":
            return "wan_s2v"
        if model in cls.HUNYUAN_MODELS or str(model).startswith("hunyuan"):
            return "hunyuan"
        if model in cls.LTX_MODELS or str(model).startswith("ltx"):
            return "ltx"
        if model in cls.WAN22_MODELS or model in ("wan22", "wan2.2"):
            return "wan"
        if model in cls.COGVIDEOX_MODELS:
            return "cogvideox"
        return "cogvideox"  # SVD retired; unknown models default to the cogvideox family

    @staticmethod
    def _registry_type(model: str) -> Optional[str]:
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
        return (VIDEO_MODEL_REGISTRY.get(model or "") or {}).get("type")

    @staticmethod
    def _hunyuan_frame_count(num_frames: int) -> int:
        """HunyuanVideo latent length is 4n+1 frames (1 = still image)."""
        return family_frame_count("hunyuan", num_frames)

    @staticmethod
    def _minimax_frame_count(num_frames: int) -> int:
        """MiniMax H3 samples on a 17k+5 frame grid at 24 fps (5, 22, 39, …, 124 ≈ 5s),
        snapped up like the official template, so a duration is never shortened."""
        return family_frame_count("minimax", num_frames)

    @staticmethod
    def _ltx_frame_count(num_frames: int) -> int:
        """LTX latent length must be 8n+1 (65, 97, 121, 161, …)."""
        return family_frame_count("ltx", num_frames)

    _ASPECT_RATIOS = render_limits.ASPECT_RATIOS

    @classmethod
    def _supported_aspect_ratios(cls, model: str) -> list:
        return render_limits.supported_aspect_ratios(model)

    @classmethod
    def _clamp_aspect_ratio(cls, width: int, height: int, model: str) -> tuple[int, int]:
        """Reshape to the nearest aspect the model declares, keeping pixel area.
        The API still accepts any ratio and old retry_data replays what it stored."""
        return render_limits.clamp_aspect_ratio(model, width, height)

    @classmethod
    def _clamp_pixel_area(cls, width: int, height: int, model: str, num_frames: int = 0) -> tuple[int, int]:
        """Scale (width, height) down to the model's pixel budget, keeping aspect."""
        return render_limits.clamp_pixel_area(model, width, height, num_frames, cls._model_family(model))

    @classmethod
    def _align_dimensions(cls, width: int, height: int, model: str) -> tuple[int, int]:
        """Snap (width, height) to the grid the model's family renders on."""
        return render_limits.align_dimensions(model, width, height, cls._model_family(model))

    @classmethod
    def _min_vram_gb_for(cls, model: str) -> int:
        """TOTAL-VRAM floor (GB) the registry declares for `model`, else its
        family's; 0 means no floor is known (don't block)."""
        return render_limits.min_vram_gb(model, cls._model_family(model))

    @classmethod
    def _wan_clip_device(cls, total_vram_mb: Optional[int] = None) -> str:
        """Where Wan CLIP/UMT5 loads: ``cpu`` on consumer VRAM, else default.
        Same weights either way; the encode runs once, sampling keeps the card.
        Override: GUAARDVARK_WAN_CLIP_DEVICE=cpu|default."""
        return render_limits.text_encoder_device("", total_vram_mb, family="wan")

    def _text_encoder_device(self, model_key: str) -> str:
        return render_limits.text_encoder_device(model_key, family=self._model_family(model_key))

    # Wan sampling profiles, used by BOTH the 5B and the 14B MoE workflow.
    # "adaptive" is the in-house pairing (euler + resolution-scaled shift);
    # "official" mirrors ComfyUI's bundled template (uni_pc + fixed shift 8 at
    # every size). Per-job via the request field, default via
    # GUAARDVARK_WAN5B_SAMPLER. The name keeps its 5B spelling because it is the
    # public env var and the frontend key; it is not 5B-only.
    WAN5B_SAMPLER_PROFILES = {
        "adaptive": {"sampler": "euler", "shift": None},
        "official": {"sampler": "uni_pc", "shift": 8.0},
    }
    # "official" is the ComfyUI template's own config and is what actually renders
    # cleanly here — verified at both 1280x736 and 736x416. "adaptive" scales shift
    # linearly with pixel area, which floors at 3.0 by 736x416 against the 8.0 the
    # model is tuned for, and produced warping and colour bleed at every size.
    WAN5B_DEFAULT_SAMPLER_PROFILE = "official"

    @classmethod
    def _wan5b_sampler_profile(cls, requested: Optional[str] = None) -> str:
        """Resolve the Wan 5B sampling profile: request → env → the default."""
        for candidate in (requested, os.environ.get("GUAARDVARK_WAN5B_SAMPLER")):
            key = (candidate or "").strip().lower()
            if key in cls.WAN5B_SAMPLER_PROFILES:
                return key
        return cls.WAN5B_DEFAULT_SAMPLER_PROFILE

    @staticmethod
    def _wan_dynamic_shift(width: int, height: int) -> float:
        """ModelSamplingSD3 shift for Wan, scaled to resolution.

        SD3/flow-matching shift should scale with resolution/sequence-length.
        Base shift 8.0 is tuned for 1280x704; at lower resolutions (e.g. 736x416)
        8.0 is too strong, leading to blurry output and poor motion.
        """
        base_area = 1280 * 704
        return round(max(3.0, min(12.0, 8.0 * ((width * height) / base_area))), 1)

    @classmethod
    def _wan14b_t2v_shift(cls, request: VideoGenerationRequest) -> Optional[float]:
        """Shift for Wan 14B T2V when no speed profile sets one; None keeps the
        builder's resolution-scaled curve.

        The builder ignored wan_sampler_profile,
        so it stayed on the curve that I2V and the 5B left for a fixed 8.0 after
        it produced warping and colour bleed. A named profile's shift is now
        used, as on I2V; with GUAARDVARK_VIDEO_REFERENCE_DEFAULTS an unnamed one
        takes the default profile too. The sampler stays euler, as on I2V."""
        named = (request.wan_sampler_profile or "").strip().lower() in cls.WAN5B_SAMPLER_PROFILES
        if not (named or render_limits.reference_defaults_enabled()):
            return None
        key = request.wan_sampler_profile if named else cls.WAN5B_DEFAULT_SAMPLER_PROFILE
        return cls.WAN5B_SAMPLER_PROFILES[key.strip().lower()]["shift"]

    @staticmethod
    def _request_has_character(request: VideoGenerationRequest) -> bool:
        """A cast member or a LoRA is in the request: the case the identity-bleed
        negative was written for."""
        return bool(request.lora_name or request.adapters or (request.metadata or {}).get("cast"))

    @staticmethod
    def _cogvideox_negative(request: VideoGenerationRequest, user_negative: str) -> str:
        """The CogVideoX graphs were built without a negative, so even a typed
        one was dropped. A typed one is sent now; the default one only with the
        reference defaults on, since sending it changes what a fresh clone
        renders."""
        if user_negative or render_limits.reference_defaults_enabled():
            return request.negative_prompt or ""
        return ""

    def _resolve_wan_profile(self, request: VideoGenerationRequest, model_key: str) -> tuple:
        """The Wan speed profile a request names, resolved against the registry:
        (profile dict, None) with its LoRA filenames, (None, None) when none was
        asked for, or (None, message) when the model does not declare it or its
        LoRAs are not installed."""
        if not request.speed_profile or request.speed_profile == "standard":
            return None, None
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, speed_profile_for
        entry = VIDEO_MODEL_REGISTRY.get(model_key) or {}
        name = entry.get("name") or model_key
        profile = speed_profile_for(model_key, request.speed_profile)
        if profile is None:
            declared = ", ".join(entry.get("speed_profiles") or {}) or "none"
            return None, f"{name} declares no speed profile '{request.speed_profile}' (declared: {declared})."
        if (profile.get("loras") or profile.get("lora")) and not profile.get("lora_installed"):
            wanted = [VIDEO_MODEL_REGISTRY.get(pid, {}).get("name") or pid
                      for pid in ([profile["lora"]] if profile.get("lora") else profile["loras"].values())]
            return None, RenderFailure(RenderErrorKind.COMPANION_MISSING, (
                f"Speed profile '{profile.get('label') or profile['id']}' needs "
                f"{' and '.join(wanted)}. Open Manage Video Models and install them."
            ))
        return profile, None

    def _resolve_adapters(self, request: VideoGenerationRequest, model_key: str) -> tuple:
        """User-catalog LoRAs that apply to this generation model.

        Returns (list of {filename, strength}, None) or (None, message).
        """
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, is_model_installed, lora_expert
        from backend.services.user_video_models import DEFAULT_ADAPTER_STRENGTH, sync_user_catalog
        # A LoRA added in another backend process since this one started.
        sync_user_catalog()
        # Same reading as the image path: ``scale`` is an alias, ``strength`` wins.
        from backend.services.user_image_models import _adapter_strength

        out = []
        raws = list(request.adapters or [])
        # A legacy lora_name rides the adapter path when it names a catalog LoRA
        # made for this model. Anything else (an SDXL cast LoRA the film pipeline
        # threads through, a stray file name) is left out and logged after the
        # graph is built: applying a LoRA trained on another base breaks the render.
        legacy_id = self._lora_name_adapter_id(getattr(request, "lora_name", None), model_key)
        if legacy_id and not any(
            (r if isinstance(r, str) else (r or {}).get("id")) == legacy_id for r in raws
        ):
            raws.append({"id": legacy_id, "strength": getattr(request, "lora_strength", None)})
        for raw in raws:
            if isinstance(raw, str):
                aid, strength = raw, None
            elif isinstance(raw, dict):
                aid = (raw.get("id") or "").strip()
                strength = _adapter_strength(raw)
            else:
                continue
            if not aid:
                continue
            entry = VIDEO_MODEL_REGISTRY.get(aid) or {}
            if entry.get("type") != "lora":
                return None, f"'{aid}' is not a LoRA"
            # A LoRA names the models it was trained for; an empty list matches none.
            if entry.get("adapter") is False or model_key not in (entry.get("applies_to") or []):
                return None, f"{entry.get('name') or aid} does not apply to this model"
            from backend.services.video_model_registry import speed_profile_loras
            owner = speed_profile_loras(model_key).get(aid)
            if owner:
                return None, (
                    f"{entry.get('name') or aid} belongs to the '{owner}' speed profile. "
                    "Choose that profile instead of adding it as an adapter."
                )
            files = entry.get("files") or []
            filename = files[0]["dst"] if files else None
            if not filename:
                return None, f"{entry.get('name') or aid} has no file"
            if not is_model_installed(aid):
                return None, RenderFailure(RenderErrorKind.COMPANION_MISSING, (
                    f"{entry.get('name') or aid} is not installed. "
                    "Open Manage Video Models to download it."
                ))
            resolved = float(
                strength if strength is not None else entry.get("strength") or DEFAULT_ADAPTER_STRENGTH
            )
            # A LoRA made for one Wan 14B expert goes on that expert only; a
            # high/low pair in one entry sends each file to its own. Builders
            # for single-model families read every row.
            experts = [(f["dst"], lora_expert(f)) for f in files]
            tagged = [(dst, expert) for dst, expert in experts if expert]
            if tagged:
                out.extend({"filename": dst, "strength": resolved, "expert": expert} for dst, expert in tagged)
            else:
                out.append({"filename": filename, "strength": resolved})
        return out, None

    @staticmethod
    def _lora_name_adapter_id(lora_name: Optional[str], model_key: str) -> Optional[str]:
        """The catalog id of the LoRA a legacy ``lora_name`` names (by id or by
        file name), when it is an adapter for ``model_key``; None otherwise."""
        name = (lora_name or "").strip()
        if not name:
            return None
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, speed_profile_loras
        owned = speed_profile_loras(model_key)
        base = os.path.basename(name)
        for aid, entry in VIDEO_MODEL_REGISTRY.items():
            if entry.get("type") != "lora" or entry.get("adapter") is False or aid in owned:
                continue
            if model_key not in (entry.get("applies_to") or []):
                continue
            files = {os.path.basename(f.get("dst") or "") for f in entry.get("files") or []}
            if name == aid or base in files:
                return aid
        return None

    def _resolve_minimax_common(self, request: VideoGenerationRequest, model_key: str, caps: dict, entry_name: str) -> tuple:
        """Speed profile, LoRA, step count and prompt for either H3 build.
        Returns ((profile, lora_file, lora_strength, steps, prompt), None) or
        (None, message)."""
        from backend.services.video_model_registry import (
            VIDEO_MODEL_REGISTRY, speed_profile_for, style_embedding_token,
        )
        profile = None
        if request.speed_profile:
            profile = speed_profile_for(model_key, request.speed_profile)
            if profile is None:
                return None, (
                    f"Unknown speed profile '{request.speed_profile}' for {entry_name}; "
                    f"declared: {', '.join(caps.get('speed_profiles') or {}) or 'none'}."
                )
        lora_file = None
        lora_strength = 1.0
        if profile and profile.get("lora"):
            if not profile.get("lora_installed"):
                lora_name = (VIDEO_MODEL_REGISTRY.get(profile["lora"]) or {}).get("name") or profile["lora"]
                return None, RenderFailure(RenderErrorKind.COMPANION_MISSING, (
                    f"Speed profile '{profile.get('label') or profile['id']}' needs "
                    f"'{lora_name}'. Open Manage Video Models and install it."
                ))
            lora_file = profile.get("lora_file")
            lora_strength = float(profile.get("strength") or 1.0)
            min_edge = profile.get("min_short_edge")
            if min_edge and min(int(request.width), int(request.height)) < int(min_edge):
                return None, (
                    f"Speed profile '{profile.get('label') or profile['id']}' is tuned for a "
                    f"{min_edge}px short edge; requested {request.width}x{request.height}. "
                    f"Pick the 768p canvas or another profile."
                )

        steps = render_limits.resolve_steps(
            model_key, request.num_inference_steps, profile=profile,
            explicit=str((request.metadata or {}).get("steps_explicit", "")).lower() in ("1", "true"),
        )

        if not caps.get("cfg", True):
            if request.negative_prompt or (request.guidance_scale is not None and request.guidance_scale > 1.0):
                logger.info(
                    "MiniMax H3 runs without CFG (BasicGuider); negative prompt and "
                    "guidance_scale=%s are not used", request.guidance_scale,
                )

        prompt = request.prompt or ""
        if request.style_embedding:
            token = style_embedding_token(model_key, request.style_embedding)
            if not token:
                return None, (
                    f"Unknown style embedding '{request.style_embedding}' for {entry_name}; "
                    f"declared: {', '.join(e['id'] for e in caps.get('style_embeddings') or [])}."
                )
            prompt = f"{prompt} {token}".strip()

        return (profile, lora_file, lora_strength, steps, prompt), None

    def _build_minimax_ref_request(
        self, request: VideoGenerationRequest, model_key: str, seed: int, interpolation: int,
        caps: dict, entry_name: str,
    ) -> tuple:
        """The ref2va graph: reference images, clips (with or without their
        soundtrack, or a separate one) and standalone audio, counted against
        the registry's ref_limits, uploaded into input/, then wired in the
        order the prompt's <Picture N> / <Video N> / <Audio N> tags follow."""
        limits = caps.get("ref_limits") or {}
        images = list(request.ref_images or [])
        videos = list(request.ref_videos or [])
        audios = list(request.ref_audios or [])
        if request.first_frame_path or request.last_frame_path or request.guides:
            return None, (
                f"{entry_name} takes references, not first/last frames or guides; "
                f"pick MiniMax H3 (Int8) for those."
            )
        count_err = reference_count_error(limits, entry_name, images, videos, audios)
        if count_err:
            return None, count_err

        common, err = self._resolve_minimax_common(request, model_key, caps, entry_name)
        if err:
            return None, err
        profile, lora_file, lora_strength, steps, prompt = common
        extra_loras, adapter_err = self._resolve_adapters(request, model_key)
        if adapter_err:
            return None, adapter_err
        te_file, te_err = resolve_text_encoder(model_key, request.text_encoder)
        if te_err:
            return None, te_err

        def _upload(path, kind):
            if not path or not Path(path).exists():
                return None, f"Reference {kind} not found: {path}"
            name = self._upload_input_file(path, kind)
            return (name, None) if name else (None, self._upload_failure(f"reference {kind}"))

        image_names = []
        for path in images:
            name, err = _upload(path, "image")
            if err:
                return None, err
            image_names.append(name)
        video_specs = []
        shortest, longest = (list(limits.get("video_seconds") or []) + [None, None])[:2]
        # On a card with a measured board budget, clips share what the render
        # and the pictures leave (tier_defaults ref_token_budget). A board of
        # pictures alone costs one latent frame each, about what the base build
        # costs at the same length, so the budget applies only with clips.
        from backend.services.video_model_registry import tier_defaults_for
        tier = tier_defaults_for(model_key)
        budget = tier.get("ref_token_budget") if videos else None
        fps = float(request.fps or 24)
        render_s = request.duration_frames / fps
        if budget:
            patches = max(1, (int(request.width) // 16) * (int(request.height) // 16))
            room = budget // patches - _h3_latent_frames(request.duration_frames)
            if len(images) > room:
                return None, (
                    f"On a {tier.get('tier')} GB card a {render_s:.0f} s {entry_name} clip at "
                    f"{request.width}x{request.height} with a reference clip takes at most {max(0, room)} "
                    f"reference pictures; use fewer pictures, a shorter length or a smaller size."
                )
        per_clip = reference_clip_frames(budget, request.duration_frames, request.width, request.height,
                                         len(images), len(videos))
        if per_clip is not None and shortest and per_clip < _h3_grid_floor(shortest * fps):
            return None, (
                f"On a {tier.get('tier')} GB card a {render_s:.0f} s {entry_name} clip at "
                f"{request.width}x{request.height} leaves {per_clip / fps:.1f} s of reference video per "
                f"clip, under the {shortest:g} s a clip needs; choose a shorter length or a smaller size, "
                f"or use fewer clips or pictures."
            )
        read_s = min(x for x in (longest, per_clip and per_clip / fps) if x) if (longest or per_clip) else None
        for video in videos:
            video = video if isinstance(video, dict) else {"path": video}
            seconds = _media_seconds(video.get("path"))
            if seconds is not None and shortest and seconds < shortest:
                return None, (
                    f"{entry_name} needs reference clips of at least {shortest:g} s; "
                    f"{Path(video.get('path') or '').name} is {seconds:.1f} s."
                )
            if seconds is not None and read_s and seconds > read_s:
                logger.info("Reference clip %s is %.1f s; the model reads its first %.2g s",
                            video.get("path"), seconds, read_s)
            try:
                clip_path = self._prepare_reference_clip(video.get("path"), request.width, request.height, read_s)
            except Exception as e:  # noqa: BLE001 — the message is the diagnosis
                return None, str(e)
            name, err = _upload(clip_path, "clip")
            if err:
                return None, err
            audio = video.get("audio_path")
            if audio:
                audio, err = _upload(audio, "audio")
                if err:
                    return None, err
            else:
                # The loader's audio output fails on a clip with no sound, so a
                # silent clip goes in without a soundtrack whatever was asked.
                audio = bool(video.get("include_audio", True)) and _media_has_audio(video.get("path")) is not False
            video_specs.append({"filename": name, "audio": audio})
        audio_names = []
        for path in audios:
            name, err = _upload(path, "audio")
            if err:
                return None, err
            audio_names.append(name)

        try:
            workflow = self._create_minimax_ref_workflow(
                speed_profile=request.speed_profile,
                prompt=prompt,
                model_key=model_key,
                num_frames=request.duration_frames,
                num_inference_steps=steps,
                width=request.width,
                height=request.height,
                seed=seed,
                fps=float(request.fps or 24),
                interpolation_multiplier=interpolation,
                ref_images=image_names,
                ref_videos=video_specs,
                ref_audios=audio_names,
                ref_image_size=str((request.metadata or {}).get("ref_image_size") or "match"),
                lora_name=lora_file,
                lora_strength=lora_strength,
                extra_loras=extra_loras,
                text_encoder=te_file,
            )
        except ValueError as e:
            return None, str(e)
        logger.info(
            "Using MiniMax H3 reference-to-video (%s, %d steps%s; %d image(s), %d clip(s), %d audio) via ComfyUI",
            model_key, steps, f", profile {profile['id']}" if profile else "",
            len(image_names), len(video_specs), len(audio_names),
        )
        return workflow, None

    def _build_s2v_request(self, request: "VideoGenerationRequest", model_key: str, image_path: Optional[str],
                           seed: int, interpolation: int, explicit_steps: bool, family: str) -> tuple:
        """(workflow, None) for a singer render, or (None, why). A singer needs
        one still (whose face sings) and exactly one audio guide (the voice);
        the guide is cut to its window here, so its first sample is frame 0."""
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
        name = (VIDEO_MODEL_REGISTRY.get(model_key) or {}).get("name") or model_key
        for node in ("UnetLoaderGGUF", "WanSoundImageToVideo", "AudioEncoderEncode"):
            if not self.comfy_node_available(node):
                return None, RenderFailure(RenderErrorKind.NODE_MISSING, f"{name} needs the ComfyUI node {node}, which the running ComfyUI does not have. "
                              "Update ComfyUI from its plugin card (and run plugins/comfyui/scripts/install_deps.sh "
                              "for ComfyUI-GGUF), then retry.")
        if not image_path or not Path(image_path).exists():
            return None, f"{name} needs a start image: the picture of the person who sings."
        audio = [g for g in (request.guides or []) if (g or {}).get("kind") == "audio"]
        if len(audio) != 1 or not audio[0].get("path") or not Path(audio[0]["path"]).exists():
            return None, f"{name} needs exactly one voice track (an audio guide with a file on this machine)."
        # A "motion" guide is footage the render carries on from (its last frames).
        motion = [g for g in (request.guides or []) if (g or {}).get("kind") == "motion"]
        # A "take" guide is a finished take of the same still and voice, drawn again.
        take = [g for g in (request.guides or []) if (g or {}).get("kind") == "take"]
        if any((g or {}).get("kind") not in ("audio", "motion", "take") for g in request.guides or []):
            return None, f"{name} takes only a voice track and footage to carry on from as guides."
        if len(take) > 1 or (take and not Path(str(take[0].get("path") or "")).is_file()):
            return None, f"{name} draws one take again, from a video file on this machine."
        if len(motion) > 1 or (motion and not Path(str(motion[0].get("path") or "")).is_file()):
            return None, f"{name} carries on from one video file on this machine."
        if (motion or take) and not self.comfy_node_available("VHS_LoadVideo"):
            return None, RenderFailure(RenderErrorKind.NODE_MISSING, f"Working from a clip with {name} needs the "
                                       "ComfyUI node VHS_LoadVideo (ComfyUI-VideoHelperSuite), which the running "
                                       "ComfyUI does not have.")
        profile, profile_err = self._resolve_wan_profile(request, model_key)
        if profile_err:
            return None, profile_err
        extra_loras, adapter_err = self._resolve_adapters(request, model_key)
        if adapter_err:
            return None, adapter_err
        te_file, te_err = resolve_text_encoder(model_key, request.text_encoder)
        if te_err:
            return None, te_err
        try:
            voice = self._prepare_guide_audio(
                audio[0]["path"], float(audio[0].get("seek_s") or 0), float(audio[0].get("duration_s") or 0))
        except RuntimeError as e:
            return None, str(e)
        img_name = self._upload_image_to_comfyui(image_path)
        if not img_name:
            return None, self._upload_failure("image")
        audio_name = self._upload_input_file(voice, "audio")
        if not audio_name:
            return None, self._upload_failure("voice track")
        motion_name = None
        if motion:
            motion_name = self._upload_input_file(str(motion[0]["path"]), "video")
            if not motion_name:
                return None, self._upload_failure("footage to carry on from")
        redraw = None
        if take:
            take_name = self._upload_input_file(str(take[0]["path"]), "video")
            if not take_name:
                return None, self._upload_failure("take to draw again")
            redraw = {"filename": take_name, "every": int(take[0].get("every") or 1),
                      "skip": int(take[0].get("skip") or 0), "denoise": float(take[0]["denoise"])}
        pass_frames, chunks = self._s2v_passes(model_key, int(request.duration_frames or 0))
        workflow = self._create_wan22_s2v_workflow(
            prompt=request.prompt,
            negative_prompt=request.negative_prompt,
            image_filename=img_name,
            audio_filename=audio_name,
            model_key=model_key,
            num_frames=pass_frames,
            chunks=chunks,
            num_inference_steps=render_limits.resolve_steps(
                model_key, request.num_inference_steps, explicit=explicit_steps, profile=profile, family=family),
            guidance_scale=(float(profile["cfg"]) if profile and profile.get("cfg") is not None
                            else render_limits.resolve_cfg(
                                model_key, request.guidance_scale if request.cfg_explicit else None, family)),
            width=request.width,
            height=request.height,
            seed=seed,
            fps=request.fps,
            interpolation_multiplier=interpolation,
            lora_file=(profile or {}).get("lora_file"),
            lora_strength=float((profile or {}).get("strength") or 1.0),
            speed_profile=(profile or {}).get("id"),
            extra_loras=extra_loras,
            text_encoder=te_file,
            motion_filename=motion_name,
            redraw=redraw,
        )
        return workflow, None

    @staticmethod
    def _s2v_passes(model_key: str, frames: int) -> tuple:
        """(frames per pass, passes) for a singer request of ``frames``.

        A request the model covers in one pass renders as it always has. A
        longer one becomes a continuous take of as many passes as its length
        needs, held to the ``long_take`` the registry row declares; a model
        that declares none renders one pass."""
        from backend.services.comfyui_video_workflows import S2V_PASS_AUDIO_FRAMES
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
        entry = VIDEO_MODEL_REGISTRY.get(model_key) or {}
        spec = entry.get("long_take") or {}
        single = int(entry.get("max_frames") or 81)
        if frames <= single or not spec.get("extend"):
            return frames, 1
        frames = min(frames, int(spec.get("max_frames") or frames))
        return int(spec.get("pass_frames") or 77), max(2, -(-frames // S2V_PASS_AUDIO_FRAMES))

    def _build_minimax_request(
        self, request: VideoGenerationRequest, model_key: str,
        image_path: Optional[str], seed: int, interpolation: int,
    ) -> tuple:
        """Turn a request into the H3 fl2va graph, or (None, message).

        Everything the request asks for is checked against the capability
        record the registry declares, so a wrong ask fails with one sentence
        naming the fix rather than as a ComfyUI validation dump:

        - speed profile → LoRA file (must be installed) and step count; a preset
          value below the profile's floor is raised to it, a value the person
          typed (metadata steps_explicit) is kept and logged;
        - style embedding → its token appended after enhancement;
        - first and last frame, image and audio guides → uploaded into input/;
        - reference inputs → refused on this build (they need the ref2va model);
        - negative prompt and guidance → logged once as ignored (no CFG).
        """
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, model_capabilities
        caps = model_capabilities(model_key)
        modes = caps.get("modes") or []
        entry_name = (VIDEO_MODEL_REGISTRY.get(model_key) or {}).get("name") or model_key

        if "ref2v" in modes and "t2v" not in modes:
            return self._build_minimax_ref_request(request, model_key, seed, interpolation, caps, entry_name)
        if request.ref_images or request.ref_videos or request.ref_audios:
            return None, (
                f"{entry_name} takes no reference images, clips or audio; those need "
                f"the MiniMax H3 Reference build."
            )

        common, err = self._resolve_minimax_common(request, model_key, caps, entry_name)
        if err:
            return None, err
        profile, lora_file, lora_strength, steps, prompt = common
        extra_loras, adapter_err = self._resolve_adapters(request, model_key)
        if adapter_err:
            return None, adapter_err
        te_file, te_err = resolve_text_encoder(model_key, request.text_encoder)
        if te_err:
            return None, te_err
        first_name = None
        first_path = request.first_frame_path or image_path
        if first_path:
            if not Path(first_path).exists():
                return None, f"First frame not found: {first_path}"
            first_name = self._upload_image_to_comfyui(first_path)
            if not first_name:
                return None, self._upload_failure("first frame")
        last_name = None
        if request.last_frame_path:
            if "l2v" not in modes and "flf2v" not in modes:
                return None, f"{entry_name} takes no last frame."
            if not Path(request.last_frame_path).exists():
                return None, f"Last frame not found: {request.last_frame_path}"
            last_name = self._upload_image_to_comfyui(request.last_frame_path)
            if not last_name:
                return None, self._upload_failure("last frame")

        frames = self._minimax_frame_count(request.duration_frames)
        fps = float(request.fps or 24)
        guide_specs = []
        for guide in request.guides or []:
            if not caps.get("audio_in"):
                return None, f"{entry_name} takes no guides."
            kind = (guide or {}).get("kind")
            path = (guide or {}).get("path")
            if kind not in ("audio", "image") or not path:
                return None, f"A guide needs kind audio|image and a path: {guide!r}"
            if not Path(path).exists():
                return None, f"Guide file not found: {path}"
            frame_idx = int((guide or {}).get("frame_idx") or 0)
            if kind == "audio":
                try:
                    remaining = (frames - frame_idx if frame_idx >= 0 else -frame_idx) / fps
                    path = self._prepare_guide_audio(
                        path, float(guide.get("seek_s") or 0), float(guide.get("duration_s") or 0),
                        max_s=max(0.1, remaining),
                    )
                except Exception as e:  # noqa: BLE001 — the message is the diagnosis
                    return None, str(e)
            name = self._upload_input_file(path, kind)
            if not name:
                return None, self._upload_failure(f"{kind} guide")
            guide_specs.append({"kind": kind, "filename": name, "frame_idx": frame_idx})

        try:
            workflow = self._create_minimax_workflow(
                speed_profile=request.speed_profile,
                prompt=prompt,
                model_key=model_key,
                num_frames=request.duration_frames,
                num_inference_steps=steps,
                width=request.width,
                height=request.height,
                seed=seed,
                fps=fps,
                interpolation_multiplier=interpolation,
                image_filename=first_name,
                last_frame_filename=last_name,
                lora_name=lora_file,
                lora_strength=lora_strength,
                extra_loras=extra_loras,
                guides=guide_specs,
                text_encoder=te_file,
            )
        except ValueError as e:
            return None, str(e)

        mode = (
            "first+last-frame" if (first_name and last_name) else
            "last-frame" if last_name else
            "first-frame I2V" if first_name else "T2V"
        )
        logger.info(
            "Using MiniMax H3 %s (%s, %d steps%s%s%s) via ComfyUI",
            mode, model_key, steps,
            f", profile {profile['id']}" if profile else "",
            f", {len(guide_specs)} guide(s)" if guide_specs else "",
            f", style {request.style_embedding}" if request.style_embedding else "",
        )
        return workflow, None

    def _vram_preflight(self, model: str) -> Optional[str]:
        """Read-only VRAM gate run BEFORE queuing a ComfyUI job, so an
        under-spec card gets an honest message instead of a silent OOM mid-render.

        Returns an error string to surface (caller turns it into a failed
        VideoGenerationResult), or None to proceed. Fail-OPEN: if the probe
        itself errors we return None — never block a working render because the
        probe threw. Reuses the coordinator's pynvml/nvidia-smi probe (READ
        ONLY, allocates nothing).
        """
        try:
            from backend.services.gpu_resource_coordinator import get_available_vram
            info = get_available_vram()
        except Exception as e:  # noqa: BLE001 — fail open on a broken probe
            logger.warning("VRAM preflight probe errored (%s); proceeding without gate", e)
            return None

        # Probe didn't succeed. Distinguish "no NVIDIA hardware at all" (an
        # honest hard error — video gen needs a GPU) from a transient/unknown
        # probe failure (fail open — don't block a card we just can't read).
        if not info.get("success"):
            reason = info.get("reason") or info.get("error") or ""
            # On Apple Silicon MPS the NVIDIA probe fails, but ComfyUI can still
            # render via MPS. Only hard-fail if MPS is not available either.
            if reason == "no_gpu_hardware" or "no NVIDIA" in str(reason):
                try:
                    import torch
                    mps_ok = bool(hasattr(torch.backends, "mps") and torch.backends.mps.is_available())
                except Exception:
                    mps_ok = False
                if not mps_ok:
                    from backend.services.video_model_registry import NO_VIDEO_GPU_MESSAGE
                    return NO_VIDEO_GPU_MESSAGE
                # Fall through and let the MPS path run.
            else:
                logger.warning("VRAM preflight: probe unavailable (%s); proceeding", reason)
                return None

        total_mb = info.get("total_mb") or 0
        free_mb = info.get("available_mb") or info.get("free_mb") or 0
        if total_mb <= 0:
            return None  # unknown total → fail open
        total_gb = total_mb / 1024.0
        need = self._min_vram_gb_for(model)
        # Tolerance for real "16 GB" consumer cards (common 15.5-16.0 GB reported
        # total after driver/display reservation). The quantized GGUF paths and
        # music-video's 832x480 preview res target exactly this hardware class.
        # We still hard-block true under-spec cards (e.g. 12 GB or less) and any
        # probe failure is fail-open (existing behavior).
        # Use MB math for the tolerance check to avoid float edge cases.
        need_mb = need * 1024
        if need and total_mb + 512 < need_mb:  # ~0.5 GB grace
            return (
                f"{model} needs ~{need} GB VRAM; detected {total_gb:.2f} GB "
                f"({total_mb} MB total). "
                "Try a lighter model or preview resolution."
            )
        # Advisory only: free VRAM after callers should already have run
        # gpu_session reclaim. Low free means another consumer is still resident;
        # we do not hard-fail (staged TE-on-CPU is the thrash fix, not refuse).
        if free_mb and free_mb < 2048:
            logger.warning(
                "VRAM preflight: only ~%s MB free of %s MB total before queue "
                "(clip_device=%s). Ensure gpu_session reclaimed Ollama/Comfy.",
                free_mb, total_mb, self._wan_clip_device(total_mb),
            )
        return None















    def _running_reserve_vram_gb(self) -> Optional[float]:
        """The --reserve-vram the serving ComfyUI was launched with, from
        /system_stats (it reports sys.argv); None when it cannot be read."""
        try:
            from backend.services.comfyui_launch_flags import reserve_vram_from_argv
            response = requests.get(f"{self.comfy_url}/system_stats", timeout=5)
            response.raise_for_status()
            argv = ((response.json() or {}).get("system") or {}).get("argv") or []
            return reserve_vram_from_argv(argv)
        except Exception as e:  # noqa: BLE001
            logger.debug("ComfyUI /system_stats probe failed: %s", e)
            return None

    def _comfyui_queue_idle(self) -> Optional[bool]:
        """True when nothing is running or pending in ComfyUI; None if unknown."""
        try:
            response = requests.get(f"{self.comfy_url}/queue", timeout=5)
            response.raise_for_status()
            data = response.json() or {}
            return not (data.get("queue_running") or data.get("queue_pending"))
        except Exception as e:  # noqa: BLE001
            logger.debug("ComfyUI queue probe failed: %s", e)
            return None

    def _ensure_comfyui_reserve_for(self, model: str, with_clips: bool = False) -> Optional[str]:
        """Relaunch ComfyUI when its --reserve-vram is not the one this model needs.

        The reserve is declared per model in the registry
        (comfyui_reserve_vram_gb: MiniMax H3 5.0, Wan 2.2 14B 1.0; measured,
        see the entries). A ComfyUI launched for one is wrong for the other,
        so the value for the model about to run is written where the plugin's
        start.sh reads it and the plugin is restarted through the manager.
        An explicit GUAARDVARK_COMFYUI_RESERVE_VRAM wins and no restart
        happens. Another render in ComfyUI's queue is left to finish first.
        Returns an error string to surface, or None to proceed.
        """
        try:
            from backend.services.comfyui_launch_flags import (
                explicit_reserve_vram_gb, launch_env, write_reserve_request,
            )
            from backend.services.video_model_registry import comfyui_reserve_vram_gb_for_model
        except Exception as e:  # noqa: BLE001
            logger.debug("reserve helpers unavailable: %s", e)
            return None
        needed = comfyui_reserve_vram_gb_for_model(model, with_clips=with_clips)
        if needed is None:
            return None
        if explicit_reserve_vram_gb(launch_env(self._project_root)) is not None:
            logger.debug("%s set explicitly; %s keeps the running ComfyUI reserve", "GUAARDVARK_COMFYUI_RESERVE_VRAM", model)
            return None
        try:
            from backend.plugins.plugin_manager import comfyui_is_external
            external = comfyui_is_external()
        except Exception:  # noqa: BLE001
            external = False
        if external:
            # The user's own ComfyUI is never relaunched; it keeps its own flags.
            logger.info("%s runs on the ComfyUI you run yourself, with its own --reserve-vram", model)
            return None
        running = self._running_reserve_vram_gb()
        if running is None or abs(running - needed) < 1e-6:
            return None

        # Do not pull the process out from under another render.
        deadline = time.time() + VRAM_WAIT_DEFAULT_S
        while self._comfyui_queue_idle() is False:
            if time.time() >= deadline:
                logger.warning(
                    "ComfyUI still busy after %ds; %s runs with --reserve-vram %g instead of %g",
                    int(VRAM_WAIT_DEFAULT_S), model, running, needed,
                )
                return None
            time.sleep(5)

        write_reserve_request(self._project_root, needed)
        logger.info(
            "Restarting ComfyUI: %s needs --reserve-vram %g, it is running with %g",
            model, needed, running,
        )
        try:
            from backend.plugins.plugin_manager import get_plugin_manager
            outcome = get_plugin_manager().restart_plugin("comfyui", cancel_video_jobs=False)
        except Exception as e:  # noqa: BLE001
            outcome = {"success": False, "error": str(e)}
        if not outcome.get("success"):
            return (
                f"ComfyUI could not be restarted with --reserve-vram {needed:g} for {model}: "
                f"{outcome.get('error') or 'unknown error'}"
            )
        self._object_info_cache = None
        self.service_available = self._check_comfyui_connection()
        if not self.service_available:
            return f"ComfyUI did not come back after restarting with --reserve-vram {needed:g} for {model}"
        return None

    def _ensure_vram_for_model(self, model: str, op_id: str) -> Optional[str]:
        """Book the registry estimate with the orchestrator BEFORE the graph is queued.

        Mirrors offline_image_generator._ensure_vram_for_pipeline: the request
        evicts what it can (an idle diffusers pipeline left by a keyframe batch,
        Ollama) and refuses when the card is still short. A refusal is waited
        out with backoff up to VRAM_WAIT_ENV seconds, because the usual holder
        is a batch that is about to finish. ComfyUI does not wait on its own: a
        14B model submitted against a card holding 10 GB of leftover weights
        loads with ~1 GB usable and offloads the rest to CPU (2026-09-12, 43 min
        for a 5 s clip). Returns an error string to surface, or None to proceed.
        Ledger failures never block a render.
        """
        try:
            from backend.services.gpu_memory_orchestrator import get_orchestrator
            from backend.services.video_model_registry import admission_vram_mb
        except Exception as e:  # noqa: BLE001
            logger.warning("VRAM admission unavailable (%s); queuing without it", e)
            return None
        estimate_mb = admission_vram_mb(model)
        slot_id = f"video:comfyui:{op_id}"
        try:
            budget_s = max(0.0, float(os.environ.get(VRAM_WAIT_ENV, VRAM_WAIT_DEFAULT_S)))
        except ValueError:
            budget_s = VRAM_WAIT_DEFAULT_S
        deadline = time.time() + budget_s
        backoff_s = 2.0
        while True:
            try:
                orchestrator = get_orchestrator()
                # No compositor reserve here. The orchestrator's idle-card rule
                # admits an estimate only if it fits the card minus the reserve,
                # and CogVideoX declares 16000 MB against 16376 on a 16 GB card:
                # with 800 held back it could never be admitted. ComfyUI keeps
                # its own --reserve-vram for the desktop.
                orchestrator.request_model(
                    slot_id, estimate_mb, priority=90, hard_fit=True,
                )
            except RuntimeError as e:
                short = str(e)
            except Exception as e:  # noqa: BLE001
                logger.warning("VRAM admission failed for %s (%s); queuing without it", model, e)
                return None
            else:
                orchestrator.begin_use(slot_id)
                self._vram_booking = slot_id
                return None
            remaining = deadline - time.time()
            if remaining <= 0:
                return (
                    f"Could not free enough VRAM for {model} after waiting "
                    f"{int(budget_s)}s: {short}"
                )
            sleep_for = min(backoff_s, remaining)
            logger.info(
                "Waiting for VRAM before queuing %s (~%d MB): %s — retry in %.0fs (%.0fs left)",
                model, estimate_mb, short, sleep_for, remaining,
            )
            time.sleep(sleep_for)
            backoff_s = min(15.0, backoff_s * 1.5)

    def _release_vram_booking(self) -> None:
        """Drop the booking made by _ensure_vram_for_model (render finished or failed)."""
        slot_id, self._vram_booking = self._vram_booking, None
        if not slot_id:
            return
        try:
            from backend.services.gpu_memory_orchestrator import get_orchestrator_if_created
            orchestrator = get_orchestrator_if_created()
            if orchestrator is not None:
                orchestrator.end_use(slot_id)
                orchestrator.drop_booking(slot_id)
        except Exception as e:  # noqa: BLE001
            logger.debug("drop_booking(%s) failed: %s", slot_id, e)

    def interrupt(self, prompt_id: Optional[str] = None, owner: Optional[str] = None) -> bool:
        """Stop prompts this install queued, and never anyone else's.

        ``prompt_id`` names one prompt. ``owner`` names a job: every prompt
        ComfyUI holds under that owner tag (see comfyui_prompt_owner) is
        stopped, whichever process queued it. With neither, the prompts this
        process queued are stopped. Each is deleted from the pending queue and
        interrupted only if it is the one running. With nothing to target, no
        request is sent: an unscoped ``/interrupt`` would stop whatever ComfyUI
        is rendering for someone else.
        """
        from backend.services.comfyui_prompt_owner import owned_prompt_ids, stop_prompts

        if prompt_id:
            targets = [prompt_id]
        elif owner:
            targets = owned_prompt_ids(self.comfy_url, owner)
        else:
            targets = self._known_prompts()
        if not targets:
            logger.info(
                "ComfyUI interrupt skipped: no prompt of ours to stop (owner=%s); "
                "other work in ComfyUI is left running", owner or "this process")
            return False

        acked = stop_prompts(self.comfy_url, targets)
        for pid in acked:
            self._forget_prompt(pid)
        if acked:
            logger.info(f"Sent scoped interrupt to ComfyUI for {len(acked)} prompt(s)")
        return bool(acked)

    def _queue_prompt(
        self, workflow: dict, client_id: Optional[str] = None, *, live_preview: bool = True,
        owner: Optional[str] = None,
    ) -> Optional[str]:
        # Commercial-safe models: the last check, on the files the finished graph loads.
        from backend.services.video_model_registry import graph_block_reason
        blocked = graph_block_reason(workflow)
        if blocked:
            from backend.services.model_license import render_failure
            self._last_queue_error = render_failure(blocked)
            self._last_queue_error_kind = RenderErrorKind.LICENSE_NOT_COMMERCIAL
            logger.warning("Workflow not queued: %s", blocked)
            return None
        try:
            payload = {"prompt": workflow}
            # client_id scopes ComfyUI's /ws progress messages back to us so the
            # progress bridge can hear this generation. (server.py:883)
            if client_id:
                payload["client_id"] = client_id
            if not live_preview:
                # Per-prompt override; ComfyUI restores its launch default after
                # this prompt (execution.py set_preview_method).
                payload["extra_data"] = {"preview_method": "none"}
            from backend.services.comfyui_prompt_owner import tag_payload
            tag_payload(payload, owner)
            self._last_queue_error = None
            self._last_queue_error_kind = None
            response = requests.post(
                f"{self.comfy_url}/prompt",
                json=payload,
                timeout=10
            )
            response.raise_for_status()

            result = response.json()
            prompt_id = result.get("prompt_id")
            if prompt_id:
                self._track_prompt(prompt_id)
            logger.info(f"Queued workflow in ComfyUI: {prompt_id}")
            return prompt_id

        except requests.HTTPError as e:
            detail = ""
            try:
                if e.response is not None:
                    body = e.response.json()
                    if isinstance(body, dict):
                        err = body.get("error", body)
                        if isinstance(err, dict):
                            detail = err.get("message") or str(err)
                        else:
                            detail = str(err)
                        # node_errors carry the actionable part (e.g. which
                        # model file failed a loader's value check).
                        node_errors = body.get("node_errors")
                        if isinstance(node_errors, dict) and node_errors:
                            specifics = []
                            for node in node_errors.values():
                                for ne in (node or {}).get("errors", []):
                                    msg = ne.get("message", "")
                                    det = ne.get("details", "")
                                    specifics.append(
                                        f"{msg}: {det}" if det else msg
                                    )
                            if specifics:
                                detail += " — " + "; ".join(s for s in specifics[:3] if s)
            except Exception:
                if e.response is not None:
                    detail = (e.response.text or "")[:500]
            self._last_queue_error = detail or str(e)
            self._last_queue_error_kind = self._prompt_rejection_kind(e.response)
            logger.error(
                "Failed to queue workflow in ComfyUI: %s%s",
                e,
                f" — {detail}" if detail else "",
            )
            return None
        except Exception as e:
            self._last_queue_error = str(e)
            self._last_queue_error_kind = (
                RenderErrorKind.COMFYUI_DOWN
                if isinstance(e, (requests.exceptions.ConnectionError, requests.exceptions.Timeout))
                else RenderErrorKind.UNKNOWN
            )
            logger.error(f"Failed to queue workflow in ComfyUI: {e}")
            return None

    # Which ComfyUI models/ subfolder each LTX-2.5 loader input reads from.
    # audio_vae is checkpoints/ because LTXVAudioVAELoader only lists that
    # folder; the file's real home is vae/, bridged by a symlink.
    _LTX25_MODEL_SUBDIRS = {
        "unet": "diffusion_models",
        "clip": "text_encoders",
        "vae": "vae",
        "audio_vae": "checkpoints",
        "upscale_model": "latent_upscale_models",
    }

    def _ltx25_missing_files(self, model_key: str) -> List[str]:
        """Relative paths of required LTX-2.5 files absent from the local
        ComfyUI models tree. Empty when all present — or when the tree isn't
        local (remote ComfyUI), where ComfyUI's own validation is the check."""
        if not COMFYUI_DIR:
            return []
        models_root = Path(COMFYUI_DIR) / "models"
        if not models_root.is_dir():
            return []
        files = self._ltx25_loader_cfg(model_key)
        missing = []
        for key, subdir in self._LTX25_MODEL_SUBDIRS.items():
            name = files.get(key)
            if name and not file_complete(models_root / subdir / name):
                missing.append(f"{subdir}/{name}")
        return missing

    @staticmethod
    def _ltx25_missing_message(missing: List[str]) -> str:
        """The refusal for missing LTX-2.5 files. A missing checkpoints/ copy of
        the audio VAE is named with where it has to go: Install adds it as a hard
        link to the vae/ copy, and only a ComfyUI started by this backend gets
        the symlink install_deps.sh makes at plugin start."""
        from backend.services.video_model_registry import _comfyui_external
        text = (f"LTX-2.5 model files missing on this machine: {', '.join(missing)}. "
                "Click Install on the model in Manage Video Models, or transfer the "
                "files into the ComfyUI models tree, then retry.")
        audio = [m for m in missing if m.startswith("checkpoints/") and "audio" in m]
        if audio:
            name = audio[0].split("/", 1)[1]
            if _comfyui_external():
                text += (f" The audio VAE has to be in models/checkpoints/ as well as "
                         f"models/vae/: put a copy or a hard link of models/vae/{name} at "
                         f"models/checkpoints/{name} in the models folder ComfyUI reads; "
                         "Install adds the hard link.")
            else:
                text += (" The audio VAE has to be reachable from models/checkpoints/: "
                         "Install adds a hard link to the vae/ copy, and the ComfyUI plugin "
                         "start adds a symlink when the vae/ copy exists.")
        return text

    _COG_I2V_CANONICAL_SUBDIR = "checkpoints"
    _COG_I2V_LOADER_SUBDIR = "diffusion_models"

    def _cogvideox_i2v_files(self, model_key: str) -> dict:
        if not self.COGVIDEOX_I2V_FILES:
            try:
                from backend.services.video_model_registry import cogvideox_comfyui_map
                fresh = cogvideox_comfyui_map() or {}
                if fresh:
                    type(self).COGVIDEOX_I2V_FILES = fresh
            except Exception:  # pragma: no cover - defensive
                pass
        cfg = self.COGVIDEOX_I2V_FILES.get(model_key, {})
        return {
            "unet": cfg.get("unet") or "CogVideoX_1_5_5b_I2V_bf16.safetensors",
            "vae": cfg.get("vae") or "cogvideox_vae_bf16.safetensors",
        }

    def _cogvideox_i2v_missing_files(self, model_key: str) -> List[str]:
        """Relative paths of CogVideoX I2V files the wrapper's loaders cannot see.

        The transformer's canonical home is models/checkpoints (where every
        existing install put it) but CogVideoXModelLoader enumerates
        models/diffusion_models, so this reconciles the link a pre-2026-08-28
        install never got. Empty when everything is in place, or when the
        models tree isn't local (remote ComfyUI validates for itself)."""
        if not COMFYUI_DIR:
            return []
        models_root = Path(COMFYUI_DIR) / "models"
        if not models_root.is_dir():
            return []
        files = self._cogvideox_i2v_files(model_key)
        missing: List[str] = []
        loader_path = models_root / self._COG_I2V_LOADER_SUBDIR / files["unet"]
        canonical = models_root / self._COG_I2V_CANONICAL_SUBDIR / files["unet"]
        if not file_complete(loader_path):
            if file_complete(canonical) and not os.path.lexists(loader_path):
                loader_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(str(canonical), str(loader_path))
                except OSError:
                    os.symlink(str(canonical), str(loader_path))
                logger.info("Linked %s into %s for CogVideoXModelLoader", canonical.name, loader_path.parent)
            else:
                missing.append(f"{self._COG_I2V_CANONICAL_SUBDIR}/{files['unet']}")
        vae_path = models_root / "vae" / files["vae"]
        if not file_complete(vae_path):
            missing.append(f"vae/{files['vae']}")
        return missing

    def _comfyui_alive(self) -> bool:
        """Quick liveness probe — distinct from service_available cache."""
        return self._check_comfyui_connection()

    def _prompt_in_queue(self, prompt_id: str) -> Optional[bool]:
        """Return True/False if prompt is running or pending; None if queue probe failed."""
        try:
            response = requests.get(f"{self.comfy_url}/queue", timeout=5)
            response.raise_for_status()
            data = response.json()
            ids: set[str] = set()
            for key in ("queue_running", "queue_pending"):
                for entry in data.get(key) or []:
                    if isinstance(entry, (list, tuple)) and len(entry) > 1:
                        ids.add(str(entry[1]))
                    elif isinstance(entry, dict) and entry.get("prompt_id"):
                        ids.add(str(entry["prompt_id"]))
            return prompt_id in ids
        except Exception as e:
            logger.debug(f"ComfyUI queue probe failed: {e}")
            return None

    @staticmethod
    def _prompt_rejection_kind(response) -> RenderErrorKind:
        """The kind of a /prompt refusal, from ComfyUI's validation body: a node
        class it does not know, a loader file that is not on disk, or another
        input it rejected."""
        try:
            body = response.json() if response is not None else {}
        except Exception:  # noqa: BLE001 — an unreadable body is still a refusal
            body = {}
        if not isinstance(body, dict):
            return RenderErrorKind.NODE_ERROR
        error = body.get("error") if isinstance(body.get("error"), dict) else {}
        if error.get("type") == "missing_node_type":
            return RenderErrorKind.NODE_MISSING
        for node in (body.get("node_errors") or {}).values():
            for ne in (node or {}).get("errors") or []:
                input_name = str(((ne or {}).get("extra_info") or {}).get("input_name") or "")
                if ne.get("type") == "value_not_in_list" and input_name.endswith("_name"):
                    return RenderErrorKind.MODEL_NOT_INSTALLED
        return RenderErrorKind.NODE_ERROR

    @staticmethod
    def _comfyui_down_result(request: "VideoGenerationRequest") -> "VideoGenerationResult":
        """A node looked missing only because /object_info could not be read:
        ComfyUI is not answering."""
        return VideoGenerationResult(
            success=False, prompt_used=request.prompt, error_kind=RenderErrorKind.COMFYUI_DOWN.value,
            error="ComfyUI is not answering, so its nodes could not be checked.",
        )

    def _upload_failure(self, what: str) -> RenderFailure:
        """The message for a file ComfyUI did not take: unreachable, or refused it."""
        if not self._check_comfyui_connection():
            return RenderFailure(RenderErrorKind.COMFYUI_DOWN, f"Failed to upload the {what} to ComfyUI: it is not reachable")
        return RenderFailure(RenderErrorKind.INVALID_REQUEST, f"Failed to upload the {what} to ComfyUI")

    @staticmethod
    def _interrupt_origin(prompt_id: str, failure: Optional[RenderFailure]) -> Optional[RenderFailure]:
        """A render ComfyUI reports as interrupted is a cancel only when this
        install asked for it (backend.services.interrupt_requests); otherwise
        something else stopped it, and the failure says so."""
        if failure is None or failure.kind != RenderErrorKind.CANCELLED:
            return failure
        from backend.services import interrupt_requests
        if interrupt_requests.requested(prompt_id):
            return failure
        return RenderFailure(
            RenderErrorKind.INTERRUPTED,
            "ComfyUI's render was stopped from outside this job; it was not cancelled here",
        )

    @staticmethod
    def _history_failure(entry: dict) -> Optional[RenderFailure]:
        """What a finished-with-errors history entry says, with its kind: an
        interrupt is a cancel, an out-of-memory exception is OOM, anything else
        a node error naming the node."""
        messages = ((entry or {}).get("status") or {}).get("messages") or []
        for msg in messages:
            if not isinstance(msg, (list, tuple)) or len(msg) < 2 or not isinstance(msg[1], dict):
                continue
            tag, payload = msg[0], msg[1]
            if tag == "execution_interrupted":
                return RenderFailure(RenderErrorKind.CANCELLED, "ComfyUI interrupted the render")
            if tag == "execution_error":
                from backend.services.job_operation_gate import is_cuda_oom
                text = str(payload.get("exception_message") or payload.get("message") or "").strip()
                etype = str(payload.get("exception_type") or "")
                node = payload.get("node_type") or ""
                where = f"{node} (node {payload.get('node_id')})" if node else "a node"
                first = text.splitlines()[0].strip() if text else etype or "no message"
                if "OutOfMemory" in etype or is_cuda_oom(RuntimeError(text)):
                    # ComfyUI's own figures (allocated, requested, free) say whose memory ran out.
                    logger.warning("ComfyUI out of memory in %s: %s", where, " | ".join(text.split("\n")[:8])[:900])
                    return RenderFailure(RenderErrorKind.OOM, f"ComfyUI ran out of GPU memory in {where}: {first}")
                return RenderFailure(RenderErrorKind.NODE_ERROR, f"ComfyUI failed in {where}: {first}")
        return None

    @staticmethod
    def _history_execution_error(entry: dict) -> Optional[str]:
        """Extract a human error from a ComfyUI history entry, if any."""
        status = entry.get("status") or {}
        if status.get("completed") is True and status.get("status_str") != "error":
            return None
        messages = status.get("messages") or []
        for msg in messages:
            if not isinstance(msg, (list, tuple)) or len(msg) < 2:
                continue
            tag, payload = msg[0], msg[1]
            if tag in ("execution_error", "execution_interrupted"):
                if isinstance(payload, dict):
                    text = payload.get("exception_message") or payload.get("message") or str(payload)
                else:
                    text = str(payload)
                return f"ComfyUI {tag}: {text}"
        if status.get("status_str") == "error":
            return "ComfyUI reported execution error"
        return None

    def _gpu_activity_snapshot(self) -> dict:
        """Best-effort VRAM/memory-util snapshot for activity-aware waits. Never raises."""
        try:
            from backend.services.gpu_resource_coordinator import get_available_vram
            info = get_available_vram()
            if not info.get("success"):
                return {}
            return {
                "free_mb": int(info.get("available_mb") or 0),
                "used_mb": int(info.get("used_mb") or 0),
                "total_mb": int(info.get("total_mb") or 0),
                # Coordinator reports memory occupancy as utilization_percent.
                "util_pct": float(info.get("utilization_percent") or 0),
            }
        except Exception:
            return {}

    def _card_looks_busy(self, *, util_threshold: float = 50.0, free_ratio_threshold: float = 0.35) -> bool:
        """True when VRAM occupancy suggests a render/weights are still resident."""
        snap = self._gpu_activity_snapshot()
        if not snap:
            return False
        util = snap.get("util_pct") or 0.0
        free = snap.get("free_mb")
        total = snap.get("total_mb") or 0
        if util >= util_threshold:
            return True
        if total > 0 and free is not None and (free / total) < free_ratio_threshold:
            return True
        return False

    def _wait_for_completion(
        self,
        prompt_id: str,
        timeout: int = 600,
        *,
        hard_ceiling_s: Optional[int] = None,
    ) -> Optional[dict]:
        """Poll ComfyUI history until the prompt finishes.

        ``timeout`` is a *soft* budget. While the prompt is still active (in
        Comfy's queue, or the GPU looks busy), we extend in 5-minute slices up
        to ``hard_ceiling_s`` (default max(2× soft, 3h)). We only abandon when
        the soft budget has expired *and* the prompt is idle/orphan for a
        sustained window, or the hard ceiling is hit.
        """
        soft_budget = max(60, int(timeout))
        hard_ceiling = int(
            hard_ceiling_s
            if hard_ceiling_s is not None
            else max(soft_budget * 2, 10800)
        )
        start_time = time.time()
        effective_deadline = start_time + soft_budget
        last_log_time = start_time
        # Why this returns None, for generate_video to report (job_types.RenderFailure).
        self._last_wait_failure = None
        orphan_grace_s = 30
        idle_kill_s = 90
        idle_since: Optional[float] = None
        consecutive_dead = 0
        dead_probe_limit = DEAD_PROBE_LIMIT

        from backend.services import footer_jobs

        while True:
            now = time.time()
            elapsed = now - start_time

            if footer_jobs.stop_requested():
                self.interrupt(prompt_id)
                from backend.services.gpu_resource_policy import RenderStopped
                raise RenderStopped(f"while ComfyUI rendered prompt {prompt_id}")

            if elapsed >= hard_ceiling:
                snap = self._gpu_activity_snapshot()
                logger.error(
                    "Generation hit hard ceiling after %ds (soft=%ds ceiling=%ds) "
                    "prompt_id=%s util=%s free_mb=%s",
                    int(elapsed),
                    soft_budget,
                    hard_ceiling,
                    prompt_id,
                    snap.get("util_pct"),
                    snap.get("free_mb"),
                )
                self._last_wait_failure = RenderFailure(
                    RenderErrorKind.RENDER_TIMEOUT,
                    f"ComfyUI had not finished the render after {int(elapsed)}s (the limit for this request)",
                )
                return None

            if not self._comfyui_alive():
                consecutive_dead += 1
                if consecutive_dead >= dead_probe_limit:
                    logger.error(
                        "ComfyUI unreachable (%d consecutive probes) while waiting for %s — prompt orphaned",
                        consecutive_dead,
                        prompt_id,
                    )
                    self._last_wait_failure = RenderFailure(
                        RenderErrorKind.COMFYUI_DOWN, "ComfyUI stopped answering during the render",
                    )
                    return None
                logger.warning(
                    "ComfyUI liveness probe missed (%d/%d) while waiting for %s — retrying",
                    consecutive_dead,
                    dead_probe_limit,
                    prompt_id,
                )
                time.sleep(2)
                continue
            consecutive_dead = 0

            history: dict = {}
            try:
                response = requests.get(
                    f"{self.comfy_url}/history/{prompt_id}",
                    timeout=5,
                )
                response.raise_for_status()
                history = response.json() or {}

                if prompt_id in history:
                    entry = history[prompt_id]
                    exec_err = self._history_execution_error(entry)
                    if exec_err:
                        logger.error("Generation failed for %s: %s", prompt_id, exec_err)
                        self._last_wait_failure = self._interrupt_origin(
                            prompt_id, self._history_failure(entry)
                        ) or RenderFailure(RenderErrorKind.NODE_ERROR, exec_err)
                        return None
                    outputs = entry.get("outputs") or {}
                    if outputs:
                        logger.info(f"Generation complete: {prompt_id}")
                        return outputs
            except Exception as e:
                logger.warning(f"Error checking generation status: {e}")

            in_queue = self._prompt_in_queue(prompt_id)
            card_busy = self._card_looks_busy()
            # Active if Comfy still lists the prompt, or the card looks occupied
            # while Comfy is reachable (weights / encode still resident).
            active = (in_queue is True) or (card_busy and self._comfyui_alive())
            # Transient queue probe failure: don't treat as idle if card is busy.
            if in_queue is None and card_busy:
                active = True

            if active:
                idle_since = None
                if now >= effective_deadline:
                    effective_deadline = now + 300  # +5 min slice
                    snap = self._gpu_activity_snapshot()
                    logger.info(
                        "still_active extending soft budget (+5m) prompt_id=%s "
                        "elapsed=%ds util=%s free_mb=%s in_queue=%s",
                        prompt_id,
                        int(elapsed),
                        snap.get("util_pct"),
                        snap.get("free_mb"),
                        in_queue,
                    )
            else:
                # Idle / orphan path.
                orphan_candidate = (
                    elapsed > orphan_grace_s
                    and in_queue is False
                    and prompt_id not in history
                )
                past_soft = now >= (start_time + soft_budget)
                if orphan_candidate or (past_soft and in_queue is not True):
                    if idle_since is None:
                        idle_since = now
                    elif (now - idle_since) >= idle_kill_s:
                        snap = self._gpu_activity_snapshot()
                        logger.error(
                            "ComfyUI lost/idle prompt %s after %.0fs idle "
                            "(elapsed=%ds soft=%ds in_queue=%s util=%s free_mb=%s)",
                            prompt_id,
                            now - idle_since,
                            int(elapsed),
                            soft_budget,
                            in_queue,
                            snap.get("util_pct"),
                            snap.get("free_mb"),
                        )
                        self._last_wait_failure = RenderFailure(
                            RenderErrorKind.RENDER_TIMEOUT,
                            "ComfyUI dropped the render: it left the queue without a result",
                        )
                        return None

            if now - last_log_time > 60:
                snap = self._gpu_activity_snapshot()
                logger.info(
                    "Waiting for generation... (%ds elapsed, prompt_id=%s, "
                    "in_queue=%s, util=%s, free_mb=%s)",
                    int(elapsed),
                    prompt_id,
                    in_queue,
                    snap.get("util_pct"),
                    snap.get("free_mb"),
                )
                last_log_time = now

            time.sleep(2)


    def _download_result(self, outputs: dict, destination_dir: Path) -> List[str]:
        downloaded_files = []

        try:
            for node_id, node_output in outputs.items():
                if 'gifs' in node_output:
                    for item in node_output['gifs']:
                        filename = item.get('filename')
                        if filename:
                            downloaded_files.extend(
                                self._download_file(filename, destination_dir, file_type='output', subfolder=item.get('subfolder', ''))
                            )

                if 'images' in node_output:
                    for item in node_output['images']:
                        filename = item.get('filename')
                        if filename:
                            downloaded_files.extend(
                                self._download_file(filename, destination_dir, file_type='output', subfolder=item.get('subfolder', ''))
                            )

            logger.info(f"Downloaded {len(downloaded_files)} files from ComfyUI")
            return downloaded_files

        except Exception as e:
            logger.error(f"Failed to download results from ComfyUI: {e}")
            return []

    def _download_file(self, filename: str, destination_dir: Path, file_type: str = 'output', subfolder: str = '') -> List[str]:
        try:
            params = {"filename": filename, "type": file_type}
            if subfolder:
                params["subfolder"] = subfolder

            destination_path = destination_dir / filename
            destination_path.parent.mkdir(parents=True, exist_ok=True)

            logger.info(f"Downloading from ComfyUI: {self.comfy_url}/view?{urllib.parse.urlencode(params)}")
            download_comfyui_view(f"{self.comfy_url}/view", params, destination_path)

            return [str(destination_path)]

        except Exception as e:
            logger.error(f"Failed to download file {filename}: {e}")
            return []

    def _extract_thumbnail(self, video_path: Path, thumbnail_path: Path) -> bool:
        """Extract the first frame from a video as a JPEG thumbnail using ffmpeg."""
        try:
            result = subprocess.run(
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
            logger.warning(f"ffmpeg ran but thumbnail not created (rc={result.returncode})")
            return False
        except FileNotFoundError:
            logger.warning("ffmpeg not found on system, cannot extract thumbnail")
            return False
        except subprocess.TimeoutExpired:
            logger.warning("ffmpeg thumbnail extraction timed out")
            return False
        except Exception as e:
            logger.warning(f"Failed to extract thumbnail: {e}")
            return False


    @staticmethod
    def _long_take_settings(model: str, request: VideoGenerationRequest) -> tuple:
        """(settings, error) for a request with pinned frames or a context window.

        settings: {"frames", "window" (None when the take fits one clip),
        "pinned" ([{"path", "frame"}] with frames counted from the start),
        "start" (the picture at frame 0)}. The take is snapped to the model's
        frame rule and held to the long_take max_frames it declares."""
        from backend.services.video_model_registry import model_capabilities, snap_frames
        caps = model_capabilities(model)
        spec = caps.get("long_take")
        if not spec:
            return None, f"{model} does not render long takes or pinned frames."
        if request.pinned_frames and not spec.get("pin_frames"):
            return None, f"{model} takes no pictures pinned inside the clip."
        frames = snap_frames(model, int(request.duration_frames or 0))
        frames = min(frames, snap_frames(model, int(spec.get("max_frames") or frames)))
        window = None
        clip_max = int(caps.get("max_frames") or frames)
        if frames > clip_max or isinstance(request.context_window, dict):
            window = dict(spec.get("window") or {})
            if isinstance(request.context_window, dict):
                window.update(request.context_window)
        pinned = []
        for pin in request.pinned_frames or []:
            path, frame = pin.get("path"), int(pin.get("frame"))
            if frame < 0:
                frame += frames
            if not 0 <= frame < frames:
                return None, f"pinned frame {pin.get('frame')} is outside the {frames}-frame take."
            if not path or not Path(path).exists():
                return None, f"Picture for frame {frame} not found: {path}"
            row = {"path": str(path), "frame": frame}
            for key in ("strength", "strength_low"):
                if pin.get(key) is None:
                    continue
                try:
                    strength = float(pin[key])
                except (TypeError, ValueError):
                    strength = -1.0
                if not 0.0 <= strength <= 1.0:
                    return None, f"the {key} of the picture at frame {frame} must lie between 0 and 1."
                # The take opens on its first picture whatever strength is asked for.
                # A full strength is the default; the low-noise expert's is kept
                # even then, since it may differ from a lowered one.
                if frame > 0 and (strength < 1.0 or key == "strength_low"):
                    row[key] = strength
            if row.get("strength") == 0.0:
                return None, f"the picture at frame {frame} has strength 0; leave it out instead."
            if row.get("strength_low") == row.get("strength", 1.0):
                # Both experts pinned alike is the plain graph, which any keyframe node reads.
                row.pop("strength_low")
            pinned.append(row)
        if len({p["frame"] for p in pinned}) != len(pinned):
            return None, "Two pictures are pinned to the same frame."
        start = next((p["path"] for p in pinned if p["frame"] == 0), None)
        start = start or request.first_frame_path or (request.metadata or {}).get("image_path")
        if not start:
            return None, "A long take starts on a picture: pin one at frame 0."
        if not any(p["frame"] == 0 for p in pinned):
            pinned.insert(0, {"path": str(start), "frame": 0})
        return {"frames": frames, "window": window, "pinned": sorted(pinned, key=lambda p: p["frame"]),
                "start": str(start)}, None

    @staticmethod
    def _card_holders() -> str:
        """Who holds the card right now, for the log line of an out-of-memory
        render: "pid 123 python 3200 MiB, ...". Empty when it cannot be read."""
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return ""
        rows = [[part.strip() for part in line.split(",")] for line in out.splitlines() if line.strip()]
        return ", ".join(f"pid {r[0]} {os.path.basename(r[1])} {r[2]} MiB" for r in rows if len(r) >= 3)

    def generate_video(self, request: VideoGenerationRequest) -> VideoGenerationResult:
        """Render one request. A model that declares ``oom_retries`` is queued
        again when ComfyUI ends its render with out of memory (ComfyUI unloads
        what it held when that happens); the log names who was on the card each time."""
        limits = render_limits.limits_for(request.model, self._model_family(request.model))
        retries = int(limits.get("oom_retries") or 0)
        # A render rewrites its request (prompt words, size, length), so each
        # further try starts from the request as it arrived.
        as_asked = copy.deepcopy(request) if retries else None
        result = self._generate_video_once(request)
        if result.success or result.error_kind != RenderErrorKind.OOM.value:
            return result
        wait_s = float(limits.get("oom_retry_wait_s") or 0)
        for attempt in range(1, retries + 1):
            logger.warning(
                "%s ran out of GPU memory; on the card: %s. Trying again in %.0f s (%d of %d).",
                request.model, self._card_holders() or "unknown", wait_s, attempt, retries)
            time.sleep(wait_s)
            result = self._generate_video_once(copy.deepcopy(as_asked))
            if result.success or result.error_kind != RenderErrorKind.OOM.value:
                return result
        if retries:
            logger.warning("%s still out of GPU memory after %d more tries; on the card: %s.",
                           request.model, retries, self._card_holders() or "unknown")
        return result

    def _generate_video_once(self, request: VideoGenerationRequest) -> VideoGenerationResult:
        # Re-check live connection if the cached flag says unavailable.
        # ComfyUI may have been started on-demand by the router since init.
        if not self.service_available:
            self.service_available = self._check_comfyui_connection()
        if not self.service_available:
            return VideoGenerationResult(
                success=False,
                error=f"ComfyUI service not available. Please start ComfyUI at {self.comfy_url}",
                error_kind=RenderErrorKind.COMFYUI_DOWN.value,
                prompt_used=request.prompt,
            )

        # Refresh node registry — ComfyUI loads custom nodes only at startup.
        self._object_info_cache = None
        if not self.comfy_node_available("VHS_VideoCombine"):
            return VideoGenerationResult(
                success=False,
                error=(
                    "ComfyUI is missing the VHS_VideoCombine node (Video Helper Suite). "
                    "Most often the ComfyUI-VideoHelperSuite custom node is not installed at all "
                    "(fresh installs before 2026-08 never received custom nodes). "
                    "Fix: run plugins/comfyui/scripts/install_deps.sh — it installs every required "
                    "node from plugins/comfyui/custom_nodes.manifest — then restart ComfyUI. "
                    "If custom_nodes/ComfyUI-VideoHelperSuite/ IS present, its import failed "
                    "(commonly missing cv2: backend/venv/bin/pip install opencv-python); "
                    "check logs/comfyui.log for the import error, then restart ComfyUI."
                ),
                error_kind=RenderErrorKind.NODE_MISSING.value,
                prompt_used=request.prompt,
            ) if self._check_comfyui_connection() else self._comfyui_down_result(request)

        # ── Prompt enhancement ───────────────────────────────────────
        user_prompt = request.prompt
        user_negative = request.negative_prompt
        # Settings → Verbatim Prompts (or VERBATIM_PROMPTS=1) means exact user text.
        _verbatim_video = False
        _enhanced = False
        if request.enhance_prompt and request.prompt:
            try:
                from backend.services.media_director import verbatim_prompts_enabled
                _verbatim_video = bool(verbatim_prompts_enabled())
            except Exception:
                _verbatim_video = False
        if request.enhance_prompt and request.prompt and not _verbatim_video:
            withheld = render_limits.withheld_style(
                request.model, request.prompt_style, self._model_family(request.model))
            if withheld:
                return VideoGenerationResult(success=False, error=withheld, prompt_used=request.prompt,
                                             error_kind=RenderErrorKind.INVALID_REQUEST.value)
            try:
                from backend.utils.prompt_enhancer import enhance_video_prompt
                # Pass model_family for motion-aware hints (wan vs cogvideox)
                mf = self._model_family(request.model)
                request.prompt = enhance_video_prompt(
                    request.prompt,
                    style=request.prompt_style,
                    width=request.width,
                    height=request.height,
                    model_family=mf,
                    fidelity_mode=getattr(request, "fidelity_mode", False),
                    motion_strength=request.motion_strength,
                    level=request.enhance_level,
                    # Context a family compiler needs (ignored by the suffix path).
                    duration_s=(request.duration_frames or 0) / float(request.fps or 24),
                    first_frame=bool(request.first_frame_path or (request.metadata or {}).get("image_path")),
                    last_frame=bool(request.last_frame_path),
                    language=request.language,
                    h3_intent=request.h3_intent,
                )
                _enhanced = True
                logger.info(f"Prompt words added ({request.enhance_level}, style={request.prompt_style}, family={mf}): {request.prompt[:120]}...")
            except Exception as e:
                logger.warning(f"Prompt enhancement failed, using original prompt: {e}")
        elif _verbatim_video:
            logger.info("verbatim prompts ON — skipping video prompt enhancement")
        if not request.negative_prompt and not _verbatim_video:
            request.negative_prompt = render_limits.default_negative(
                request.model, request.prompt_style, enhanced=_enhanced,
                character=self._request_has_character(request), family=self._model_family(request.model),
            )

        if request.output_dir:
            batch_dir = Path(request.output_dir)
        else:
            # Standalone generation — Bates-stamped folder in Videos/
            try:
                from backend.services.output_registration import bates_name
                folder_name = bates_name("video_batch", "", self.default_output_dir)
            except Exception:
                # Bates failed — fall back to a date-stamped name rather than
                # raw uuid hex so the user-visible folder name stays readable.
                from datetime import datetime as _dt
                folder_name = f"VideoBatch_{_dt.now().strftime('%m-%d-%Y_%H-%M-%S')}"
            batch_dir = self.default_output_dir / folder_name
        batch_dir = Path(batch_dir)

        item_id = request.metadata.get("item_id") if request.metadata else None
        if not item_id:
            # Bates-stamped item ID instead of UUID soup
            try:
                from backend.services.output_registration import bates_name
                item_id = bates_name("video", "", batch_dir)
            except Exception:
                # Same fallback shape as folder_name above — readable names
                # over uuid hex when the Bates path fails for any reason.
                from datetime import datetime as _dt
                item_id = f"VideoGen_{_dt.now().strftime('%m-%d-%Y_%H-%M-%S')}"
            if request.metadata:
                request.metadata["item_id"] = item_id

        item_dir = batch_dir / item_id
        videos_dir = item_dir / "videos"
        frames_dir = item_dir / "frames"
        thumbs_dir = item_dir / "thumbnails"

        videos_dir.mkdir(parents=True, exist_ok=True)
        frames_dir.mkdir(parents=True, exist_ok=True)
        thumbs_dir.mkdir(parents=True, exist_ok=True)

        result = VideoGenerationResult(
            success=False,
            prompt_used=request.prompt,
            metadata=request.metadata or {},
        )

        try:
            image_path = request.metadata.get("image_path") if request.metadata else None
            model = request.model or "cogvideox-5b"
            seed = request.seed if request.seed is not None else int(time.time() * 1000) % (2**31)
            # The seed this clip renders with, so the Studio can reuse a take.
            result.metadata["seed"] = seed

            # Before anything starts: RIFE would otherwise reach for its weights
            # only after the whole clip had rendered.
            from backend.services.video_model_registry import interpolation_refusal, upscale_refusal
            interp_error = interpolation_refusal(request.interpolation_multiplier)
            if interp_error:
                return result.fail(RenderErrorKind.MODEL_NOT_INSTALLED, interp_error)
            upscale_error = upscale_refusal((request.metadata or {}).get("upscale"))
            if upscale_error:
                return result.fail(RenderErrorKind.MODEL_NOT_INSTALLED, upscale_error)

            # The running ComfyUI must carry this model's --reserve-vram (a
            # reference board with clips may declare its own).
            reserve_error = self._ensure_comfyui_reserve_for(model, with_clips=bool(request.ref_videos))
            if reserve_error:
                return result.fail(RenderErrorKind.COMFYUI_DOWN, reserve_error)

            # VRAM preflight: turn a known-under-spec card into an honest error
            # instead of queuing into a silent mid-render OOM. Fail-open on a
            # broken probe (see _vram_preflight); read-only, allocates nothing.
            preflight_error = self._vram_preflight(model)
            if preflight_error:
                return result.fail(RenderErrorKind.CARD_TOO_SMALL, preflight_error)

            # Then make the room: evict/wait before anything is queued.
            vram_error = self._ensure_vram_for_model(model, item_id)
            if vram_error:
                return result.fail(RenderErrorKind.VRAM_BUSY, vram_error)

            # Size and length are held to what the model declares before any
            # builder sees them (backend/services/video_render_limits.py); old
            # batch retry_data can replay any size verbatim.
            family = self._model_family(model)
            request.width, request.height = render_limits.redraw_canvas(
                model, request.guides) or render_limits.resolve_canvas(
                model, request.width, request.height, request.duration_frames, family
            )
            long_take = None
            if request.pinned_frames or request.context_window:
                long_take, long_take_error = self._long_take_settings(model, request)
                if long_take_error:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, long_take_error)
                request.duration_frames = long_take["frames"]
                image_path = long_take["start"]
                result.metadata["long_take"] = {"frames": long_take["frames"], "window": long_take["window"],
                                                "pinned": [p["frame"] for p in long_take["pinned"]]}
            else:
                request.duration_frames = render_limits.resolve_frames(model, request.duration_frames, family)
            request.fps = render_limits.resolve_fps(model, request.fps, family)
            if not request.cfg_explicit:
                unset_cfg = render_limits.cfg_when_unset(model, family)
                if unset_cfg is not None:
                    request.guidance_scale = unset_cfg
            explicit_steps = str((request.metadata or {}).get("steps_explicit", "")).lower() in ("1", "true")

            interpolation = request.interpolation_multiplier

            # ── Route by model type ──────────────────────────────────
            self._ensure_wan_models()
            self._ensure_ltx_models()
            self._ensure_hunyuan_models()
            if model in self.WAN22_MODELS or model in ("wan22", "wan2.2"):
                model_key = model if model in self.WAN22_MODELS else "wan22-14b"
                cfg = self.WAN22_MODELS[model_key]

                # Wan 14B MoE uses ComfyUI-GGUF (UnetLoaderGGUF). TI2V-5B uses UNETLoader.
                if not cfg.get("single") and not self.comfy_node_available("UnetLoaderGGUF"):
                    return VideoGenerationResult(
                        success=False,
                        error=(
                            "ComfyUI is missing UnetLoaderGGUF (ComfyUI-GGUF custom node). "
                            "Wan 14B GGUF models need gguf in the backend venv. "
                            "Fix: backend/venv/bin/pip install 'gguf>=0.13.0' sentencepiece protobuf, "
                            "then restart ComfyUI."
                        ),
                        error_kind=RenderErrorKind.NODE_MISSING.value,
                        prompt_used=request.prompt,
                    ) if self._check_comfyui_connection() else self._comfyui_down_result(request)

                is_i2v = cfg.get("type") == "i2v"

                wan_profile, wan_err = self._resolve_wan_profile(request, model_key)
                if wan_err:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, wan_err)
                wan_steps = render_limits.resolve_steps(
                    model_key, request.num_inference_steps, explicit=explicit_steps,
                    profile=wan_profile, family=family,
                )
                if not cfg.get("single") and wan_steps < 2:
                    logger.info("%s: %d step(s) raised to 2, one for each expert", model_key, wan_steps)
                    wan_steps = 2
                wan_handoff = render_limits.expert_handoff_step(wan_steps, wan_profile)
                wan_cfg = request.guidance_scale
                wan_shift = None
                wan_lora_high = wan_lora_low = None
                wan_lora_strength = 1.0
                if wan_profile:
                    if wan_profile.get("cfg") is not None:
                        wan_cfg = float(wan_profile["cfg"])
                    wan_shift = wan_profile.get("shift")
                    files = wan_profile.get("lora_files") or {}
                    wan_lora_high, wan_lora_low = files.get("unet_high"), files.get("unet_low")
                    wan_lora_strength = float(wan_profile.get("strength") or 1.0)

                extra_loras, adapter_err = self._resolve_adapters(request, model_key)
                if adapter_err:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, adapter_err)
                te_file, te_err = resolve_text_encoder(model_key, request.text_encoder)
                if te_err:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, te_err)

                image_path, mode_error = render_limits.start_image(model_key, image_path, family)
                if mode_error:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, mode_error)

                if cfg.get("single"):
                    # Wan 2.2 TI2V-5B: ONE model does both — image-to-video if a start
                    # image is given, else text-to-video. Fits 16GB, no MoE two-pass.
                    img_name = None
                    if image_path:
                        img_name = self._upload_image_to_comfyui(image_path)
                        if not img_name:
                            return result.fail(RenderErrorKind.INVALID_REQUEST, self._upload_failure("image"))
                    workflow = self._create_wan22_5b_workflow(
                        speed_profile=request.speed_profile,
                        prompt=request.prompt,
                        negative_prompt=request.negative_prompt,
                        model_key=model_key,
                        image_filename=img_name,
                        sampler_profile=request.wan_sampler_profile,
                        num_frames=request.duration_frames,
                        num_inference_steps=wan_steps,
                        guidance_scale=request.guidance_scale,
                        width=request.width,
                        height=request.height,
                        seed=seed,
                        fps=request.fps,
                        interpolation_multiplier=interpolation,
                        extra_loras=extra_loras,
                        text_encoder=te_file,
                    )
                    logger.info(f"Using Wan 2.2 TI2V-5B ({'i2v' if img_name else 't2v'}, {model_key}) via ComfyUI")
                elif is_i2v:
                    uploaded_image = self._upload_image_to_comfyui(image_path)
                    if not uploaded_image:
                        return result.fail(RenderErrorKind.INVALID_REQUEST, self._upload_failure("image"))
                    end_image = None
                    pinned = None
                    if long_take:
                        pinned = []
                        for pin in long_take["pinned"]:
                            name = self._upload_image_to_comfyui(pin["path"])
                            if not name:
                                return result.fail(RenderErrorKind.INVALID_REQUEST,
                                                   self._upload_failure(f"picture for frame {pin['frame']}"))
                            pinned.append({"image": name, "frame": pin["frame"],
                                           **{k: pin[k] for k in ("strength", "strength_low") if k in pin}})
                        if any("strength" in p or "strength_low" in p for p in pinned) and "soft_pins" not in (
                                ((self._get_object_info().get("GuaardvarkWanKeyframesToVideo") or {})
                                 .get("input") or {}).get("optional") or {}):
                            return result.fail(
                                RenderErrorKind.NODE_MISSING,
                                "This take pins pictures at less than full strength, and the keyframe node "
                                "ComfyUI has loaded is older than that. Restart ComfyUI so it loads "
                                "plugins/comfyui/guaardvark_nodes/guaardvark_wan_keyframes.py again.")
                    elif request.last_frame_path:
                        if "flf2v" not in (render_limits.limits_for(model_key, family).get("modes") or []):
                            return result.fail(RenderErrorKind.INVALID_REQUEST, f"{model_key} takes no end frame.")
                        if not Path(request.last_frame_path).exists():
                            return result.fail(RenderErrorKind.INVALID_REQUEST,
                                               f"End frame not found: {request.last_frame_path}")
                        end_image = self._upload_image_to_comfyui(request.last_frame_path)
                        if not end_image:
                            return result.fail(RenderErrorKind.INVALID_REQUEST, self._upload_failure("end frame"))
                    workflow = self._create_wan22_i2v_workflow(
                        speed_profile=request.speed_profile,
                        image_filename=uploaded_image,
                        prompt=request.prompt,
                        negative_prompt=request.negative_prompt,
                        model_key=model_key,
                        num_frames=request.duration_frames,
                        num_inference_steps=wan_steps,
                        handoff_step=wan_handoff,
                        guidance_scale=wan_cfg,
                        sampler_profile=request.wan_sampler_profile,
                        width=request.width,
                        height=request.height,
                        seed=seed,
                        fps=request.fps,
                        interpolation_multiplier=interpolation,
                        lora_high=wan_lora_high,
                        lora_low=wan_lora_low,
                        lora_strength=wan_lora_strength,
                        shift_override=wan_shift,
                        extra_loras=extra_loras,
                        text_encoder=te_file,
                        end_image_filename=end_image,
                        pinned_frames=pinned,
                        context_window=long_take["window"] if long_take else None,
                    )
                    logger.info(f"Using Wan 2.2 image-to-video ({model_key}{', first+last frame' if end_image else ''}"
                                f"{f', long take {request.duration_frames} frames, {len(pinned)} pinned' if pinned else ''}) via ComfyUI GGUF")
                else:
                    workflow = self._create_wan22_t2v_workflow(
                        speed_profile=request.speed_profile,
                        prompt=request.prompt,
                        negative_prompt=request.negative_prompt,
                        model_key=model_key,
                        num_frames=request.duration_frames,
                        num_inference_steps=wan_steps,
                        handoff_step=wan_handoff,
                        guidance_scale=wan_cfg,
                        width=request.width,
                        height=request.height,
                        seed=seed,
                        fps=request.fps,
                        interpolation_multiplier=interpolation,
                        lora_high=wan_lora_high,
                        lora_low=wan_lora_low,
                        lora_strength=wan_lora_strength,
                        shift_override=wan_shift if wan_shift is not None else self._wan14b_t2v_shift(request),
                        extra_loras=extra_loras,
                        text_encoder=te_file,
                    )
                    logger.info(f"Using Wan 2.2 text-to-video ({model_key}) via ComfyUI GGUF")

            elif model in self.HUNYUAN_MODELS or str(model).startswith("hunyuan"):
                model_key = model if model in self.HUNYUAN_MODELS else "hunyuan-t2v"
                if not self.comfy_node_available("UnetLoaderGGUF"):
                    return VideoGenerationResult(
                        success=False,
                        error=(
                            "ComfyUI is missing UnetLoaderGGUF (ComfyUI-GGUF custom node). "
                            "HunyuanVideo GGUF models need gguf in the backend venv. "
                            "Fix: backend/venv/bin/pip install 'gguf>=0.13.0' sentencepiece protobuf, "
                            "then restart ComfyUI."
                        ),
                        error_kind=RenderErrorKind.NODE_MISSING.value,
                        prompt_used=request.prompt,
                    ) if self._check_comfyui_connection() else self._comfyui_down_result(request)
                frames = request.duration_frames
                extra_loras, adapter_err = self._resolve_adapters(request, model_key)
                if adapter_err:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, adapter_err)
                te_file, te_err = resolve_text_encoder(model_key, request.text_encoder)
                if te_err:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, te_err)
                image_path, mode_error = render_limits.start_image(model_key, image_path, family)
                if mode_error:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, mode_error)
                if (self.HUNYUAN_MODELS.get(model_key) or {}).get("type") == "i2v":
                    uploaded_image = self._upload_image_to_comfyui(image_path)
                    if not uploaded_image:
                        return result.fail(RenderErrorKind.INVALID_REQUEST, self._upload_failure("image"))
                    workflow = self._create_hunyuan_i2v_workflow(
                        speed_profile=request.speed_profile,
                        image_filename=uploaded_image,
                        prompt=request.prompt,
                        model_key=model_key,
                        num_frames=frames,
                        num_inference_steps=render_limits.resolve_steps(
                        model_key, request.num_inference_steps, explicit=explicit_steps, family=family),
                        guidance_scale=request.guidance_scale,
                        width=request.width,
                        height=request.height,
                        seed=seed,
                        fps=request.fps,
                        interpolation_multiplier=interpolation,
                        extra_loras=extra_loras,
                        text_encoder=te_file,
                    )
                    logger.info(f"Using HunyuanVideo image-to-video ({model_key}) via ComfyUI GGUF")
                else:
                    workflow = self._create_hunyuan_t2v_workflow(
                        speed_profile=request.speed_profile,
                        prompt=request.prompt,
                        model_key=model_key,
                        num_frames=frames,
                        num_inference_steps=render_limits.resolve_steps(
                        model_key, request.num_inference_steps, explicit=explicit_steps, family=family),
                        guidance_scale=request.guidance_scale,
                        width=request.width,
                        height=request.height,
                        seed=seed,
                        fps=request.fps,
                        interpolation_multiplier=interpolation,
                        extra_loras=extra_loras,
                        text_encoder=te_file,
                    )
                    logger.info(f"Using HunyuanVideo text-to-video ({model_key}) via ComfyUI GGUF")

            elif model == "cogvideox-5b":
                image_path, mode_error = render_limits.start_image(model, image_path, family)
                if mode_error:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, mode_error)
                # Text-to-video via CogVideoX
                hf_model = self.COGVIDEOX_MODELS.get(model, "THUDM/CogVideoX-5b")
                workflow = self._create_cogvideox_text2video_workflow(
                    prompt=request.prompt,
                    negative_prompt=self._cogvideox_negative(request, user_negative),
                    model_name=hf_model,
                    num_frames=request.duration_frames,
                    num_inference_steps=render_limits.resolve_steps(
                        model, request.num_inference_steps, explicit=explicit_steps, family=family),
                    guidance_scale=request.guidance_scale,
                    width=request.width,
                    height=request.height,
                    seed=seed,
                    fps=request.fps,
                    interpolation_multiplier=interpolation,
                )
                # Add optional TeaCache / FETA nodes for CogVideoX
                meta = request.metadata or {}
                self._add_cogvideox_optional_nodes(
                    workflow, sampler_node_id="6",
                    teacache_threshold=meta.get("teacache_threshold"),
                    feta_weight=meta.get("feta_weight"),
                )
                logger.info(f"Using CogVideoX text-to-video ({model}) via ComfyUI")

            elif model == "cogvideox-5b-i2v":
                # Image-to-video via CogVideoX
                image_path, mode_error = render_limits.start_image(model, image_path, family)
                if mode_error:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, mode_error)
                uploaded_image = self._upload_image_to_comfyui(image_path)
                if not uploaded_image:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, self._upload_failure("image"))
                missing = self._cogvideox_i2v_missing_files(model)
                if missing:
                    return result.fail(RenderErrorKind.MODEL_NOT_INSTALLED, (
                        f"CogVideoX I2V files missing on this machine: {', '.join(missing)}. "
                        f"Open Manage Video Models and Install CogVideoX 1.5 5B I2V "
                        f"(companions auto-pull). Generation never downloads on its own."
                    ))
                files = self._cogvideox_i2v_files(model)
                from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY as _reg
                workflow = self._create_cogvideox_i2v_workflow(
                    image_filename=uploaded_image,
                    prompt=request.prompt,
                    negative_prompt=self._cogvideox_negative(request, user_negative),
                    model_file=files["unet"],
                    vae_file=files["vae"],
                    num_frames=request.duration_frames,
                    num_inference_steps=render_limits.resolve_steps(
                        model, request.num_inference_steps, explicit=explicit_steps, family=family),
                    guidance_scale=request.guidance_scale,
                    width=request.width,
                    height=request.height,
                    seed=seed,
                    fps=request.fps,
                    interpolation_multiplier=interpolation,
                    sequential_cpu_offload=bool((_reg.get(model) or {}).get("sequential_cpu_offload")),
                )
                # Add optional TeaCache / FETA nodes for CogVideoX I2V
                meta = request.metadata or {}
                self._add_cogvideox_optional_nodes(
                    workflow, sampler_node_id="6",
                    teacache_threshold=meta.get("teacache_threshold"),
                    feta_weight=meta.get("feta_weight"),
                )
                logger.info(f"Using CogVideoX image-to-video via ComfyUI")

            elif model in self.LTX_MODELS or str(model).startswith("ltx"):
                # Decode the soundtrack the model sampled only when the entry
                # says so (registry audio_out); the graph is the same otherwise.
                from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY as _reg
                ltx_audio = bool((_reg.get(model) or {}).get("audio_out"))
                if ltx_audio:
                    result.has_audio = True
                    result.metadata["has_audio"] = "1"
                model_key = model if model in self.LTX_MODELS else (
                    "ltx25-distilled-int8" if str(model).startswith("ltx25")
                    else "ltx23-distilled-fp8"
                )
                use_ltx25 = str(model_key).startswith("ltx25") or bool(
                    (self.LTX_MODELS.get(model_key) or {}).get("upscale_model")
                )
                if use_ltx25:
                    missing = self._ltx25_missing_files(model_key)
                    if missing:
                        return result.fail(RenderErrorKind.MODEL_NOT_INSTALLED,
                                           self._ltx25_missing_message(missing))
                # Distilled defaults: 8 steps, CFG=1. Don't silently inherit Cog/Wan defaults.
                ltx_steps = render_limits.resolve_steps(
                    model_key, request.num_inference_steps, explicit=explicit_steps, family=family
                )
                ltx_cfg = render_limits.resolve_cfg(model_key, request.guidance_scale, family)
                extra_loras, adapter_err = self._resolve_adapters(request, model_key)
                if adapter_err:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, adapter_err)
                te_file, te_err = resolve_text_encoder(model_key, request.text_encoder)
                if te_err:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, te_err)
                image_path, mode_error = render_limits.start_image(model_key, image_path, family)
                if mode_error:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, mode_error)
                i2v = bool(image_path)
                if i2v:
                    uploaded_image = self._upload_image_to_comfyui(image_path)
                    if not uploaded_image:
                        return result.fail(RenderErrorKind.INVALID_REQUEST, self._upload_failure("image"))
                    if use_ltx25:
                        workflow = self._create_ltx25_i2v_workflow(
                            speed_profile=request.speed_profile,
                            image_filename=uploaded_image,
                            prompt=request.prompt,
                            negative_prompt=request.negative_prompt,
                            model_key=model_key,
                            num_frames=request.duration_frames,
                            num_inference_steps=ltx_steps,
                            guidance_scale=ltx_cfg,
                            width=request.width,
                            height=request.height,
                            seed=seed,
                            fps=request.fps,
                            interpolation_multiplier=interpolation,
                            audio_out=ltx_audio,
                            extra_loras=extra_loras,
                            text_encoder=te_file,
                        )
                        logger.info("Using LTX-2.5 distilled I2V (%s) via ComfyUI", model_key)
                    else:
                        workflow = self._create_ltx23_i2v_workflow(
                            speed_profile=request.speed_profile,
                            image_filename=uploaded_image,
                            prompt=request.prompt,
                            negative_prompt=request.negative_prompt,
                            model_key=model_key,
                            num_frames=request.duration_frames,
                            num_inference_steps=ltx_steps,
                            guidance_scale=ltx_cfg,
                            width=request.width,
                            height=request.height,
                            seed=seed,
                            fps=request.fps,
                            interpolation_multiplier=interpolation,
                            audio_out=ltx_audio,
                            extra_loras=extra_loras,
                            text_encoder=te_file,
                        )
                        logger.info("Using LTX-2.3 distilled I2V (%s) via ComfyUI", model_key)
                elif use_ltx25:
                    workflow = self._create_ltx25_t2v_workflow(
                        speed_profile=request.speed_profile,
                        prompt=request.prompt,
                        negative_prompt=request.negative_prompt,
                        model_key=model_key,
                        num_frames=request.duration_frames,
                        num_inference_steps=ltx_steps,
                        guidance_scale=ltx_cfg,
                        width=request.width,
                        height=request.height,
                        seed=seed,
                        fps=request.fps,
                        interpolation_multiplier=interpolation,
                            audio_out=ltx_audio,
                            extra_loras=extra_loras,
                            text_encoder=te_file,
                    )
                    logger.info("Using LTX-2.5 distilled T2V (%s) via ComfyUI", model_key)
                else:
                    workflow = self._create_ltx23_t2v_workflow(
                        speed_profile=request.speed_profile,
                        prompt=request.prompt,
                        negative_prompt=request.negative_prompt,
                        model_key=model_key,
                        num_frames=request.duration_frames,
                        num_inference_steps=ltx_steps,
                        guidance_scale=ltx_cfg,
                        width=request.width,
                        height=request.height,
                        seed=seed,
                        fps=request.fps,
                        interpolation_multiplier=interpolation,
                            audio_out=ltx_audio,
                            extra_loras=extra_loras,
                            text_encoder=te_file,
                    )
                    logger.info("Using LTX-2.3 distilled T2V (%s) via ComfyUI", model_key)

            elif model in self.MINIMAX_MODELS or str(model).startswith("minimax"):
                model_key = model if model in self.MINIMAX_MODELS else "minimax-h3-int8"
                workflow, mm_error = self._build_minimax_request(
                    request, model_key, image_path, seed, interpolation
                )
                if mm_error:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, mm_error)
                if render_limits.limits_for(model_key, family).get("audio_out"):
                    result.has_audio = True
                    result.metadata["has_audio"] = "1"

            elif self._registry_type(model) == "wan_s2v":
                workflow, s2v_error = self._build_s2v_request(
                    request, model, image_path, seed, interpolation, explicit_steps, family)
                if s2v_error:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, s2v_error)
                logger.info("Using Wan 2.2 S2V (%s) via ComfyUI GGUF", model)

            elif self._registry_type(model) == "pan2":
                model_key = model
                clip_types = (((self._get_object_info() or {}).get("CLIPLoader") or {})
                              .get("input", {}).get("required", {}).get("type") or [[]])[0]
                if "pan2" not in clip_types:
                    from backend.services.comfyui_version import min_comfyui
                    floor = min_comfyui(model) or (0, 45)
                    return result.fail(RenderErrorKind.NODE_MISSING, (
                        f"PAN 2 needs ComfyUI {floor[0]}.{floor[1]} or newer, and the running ComfyUI "
                        "does not know the PAN 2 text encoder. Update ComfyUI from its plugin card, then retry."
                    ))
                image_path, mode_error = render_limits.start_image(model_key, image_path, family)
                if mode_error:
                    return result.fail(RenderErrorKind.INVALID_REQUEST, mode_error)
                img_name = None
                if image_path:
                    img_name = self._upload_image_to_comfyui(image_path)
                    if not img_name:
                        return result.fail(RenderErrorKind.INVALID_REQUEST, self._upload_failure("image"))
                from backend.services.pan2_prompt_compiler import caption_text, negative_text
                caption = caption_text(
                    request.prompt, duration_s=request.duration_frames / float(request.fps or 24),
                    width=request.width, height=request.height, first_frame=bool(img_name),
                    motion_strength=request.motion_strength,
                )
                request.prompt = caption
                result.prompt_used = caption
                workflow = self._create_pan2_workflow(
                    caption=caption,
                    negative_caption=negative_text(user_negative),
                    model_key=model_key,
                    image_filename=img_name,
                    num_frames=request.duration_frames,
                    num_inference_steps=render_limits.resolve_steps(
                        model_key, request.num_inference_steps, explicit=explicit_steps, family=family),
                    guidance_scale=render_limits.resolve_cfg(model_key, request.guidance_scale, family),
                    width=request.width,
                    height=request.height,
                    seed=seed,
                    fps=request.fps,
                    interpolation_multiplier=interpolation,
                    speed_profile=request.speed_profile,
                )
                logger.info("Using PAN 2 %s (%s) via ComfyUI", "i2v" if img_name else "t2v", model_key)

            else:
                # SVD retired 2026-05-29. Supported: wan22-*, cogvideox-*, ltx23-*, ltx25-*, minimax-*.
                return result.fail(RenderErrorKind.INVALID_REQUEST, (
                    f"Unsupported video model '{model}'. Use wan22-5b, wan22-14b, "
                    f"wan22-14b-i2v, cogvideox-5b, cogvideox-5b-i2v, "
                    f"ltx23-distilled-fp8, ltx25-distilled-int8, or minimax-h3-int8."
                ))

            # Apply Real-ESRGAN 2x upscale if requested
            upscale = request.metadata.get("upscale", False) if request.metadata else False
            if upscale:
                # Find VHS_VideoCombine and its current frame source
                vhs_node_id = next(
                    (nid for nid, node in workflow.items() if node.get("class_type") == "VHS_VideoCombine"),
                    None
                )
                if vhs_node_id:
                    # The node currently feeding images to VHS_VideoCombine
                    source_ref = workflow[vhs_node_id]["inputs"].get("images", [None])[0]
                    if source_ref:
                        self._add_upscale_node(workflow, source_ref, vhs_node_id)

            # Apply FaceRestore if requested (requires facerestore_cf custom node).
            # The node downloads its face detector and parser when they are
            # missing, so CodeFormer counts as ready only with its whole install
            # plan on disk.
            if request.face_restore:
                try:
                    from backend.services.video_model_registry import is_plan_installed
                    model_ready = is_plan_installed("codeformer")
                except Exception:
                    model_ready = False
                if (
                    self.comfy_node_available("FaceRestoreModelLoader")
                    and self.comfy_node_available("FaceRestoreCFWithModel")
                    and model_ready
                ):
                    vhs_node_id = next(
                        (nid for nid, node in workflow.items() if node.get("class_type") == "VHS_VideoCombine"),
                        None
                    )
                    if vhs_node_id:
                        source_ref = workflow[vhs_node_id]["inputs"].get("images", [None])[0]
                        if source_ref:
                            self._add_face_detailer_node(workflow, source_ref, vhs_node_id)
                else:
                    if not self.comfy_node_available("FaceRestoreModelLoader"):
                        logger.warning(
                            "Face restore requested but ComfyUI node FaceRestoreModelLoader is not "
                            "installed. Restart ComfyUI to load facerestore_cf. Continuing without "
                            "face restore."
                        )
                    else:
                        try:
                            from backend.services.video_model_registry import missing_plan_files
                            missing_restore = ", ".join(missing_plan_files("codeformer"))
                        except Exception:
                            missing_restore = ""
                        logger.warning(
                            "Face restore requested but CodeFormer is not fully installed%s. "
                            "Install CodeFormer from Manage Video Models. Continuing without "
                            "face restore.",
                            f" (missing {missing_restore})" if missing_restore else "",
                        )

            # A legacy lora_name that is not a catalog LoRA for this model was
            # left out by _resolve_adapters (CogVideoX has no adapter path at
            # all). Say so, rather than render as if it applied.
            if request.lora_name and not (
                self._model_family(model) != "cogvideox"
                and self._lora_name_adapter_id(request.lora_name, model)
            ):
                logger.warning(
                    "LoRA '%s' not applied: it is not an installed catalog LoRA for %s. "
                    "Add it in Manage Video Models and pick it as an adapter.",
                    request.lora_name, model,
                )

            # Frame-sequence export (Q3): when frames are requested, tee the FINAL
            # frames (post upscale/face-restore/interpolation — the exact frames the
            # MP4 receives) to a lossless PNG sequence ALONGSIDE the MP4, so they can be
            # stitched in an external editor without the h264/yuv420p loss. Additive —
            # the MP4 is still produced.
            if getattr(request, "generate_frames_only", False):
                self._add_frame_export(workflow, item_id)

            logger.info("Sending workflow to ComfyUI...")
            # ── Layer 1: live progress bridge ────────────────────────────────
            # Listen to ComfyUI's /ws so the UI sees per-step progress instead of
            # a silent /history poll. Additive + flag-gated + self-terminating —
            # if it fails, generation proceeds exactly as before.
            import uuid as _uuid

            class _NoOpProgressBridge:
                def start(self, *args, **kwargs):
                    return None

                def stop(self):
                    return None

                def finish(self, *args, **kwargs):
                    return None

            client_id = _uuid.uuid4().hex
            progress_bridge = _NoOpProgressBridge()
            try:
                from backend.services.comfyui_progress_bridge import ComfyUIProgressBridge

                progress_bridge = ComfyUIProgressBridge()
                progress_bridge.start(
                    client_id=client_id,
                    process_id=item_id,
                    comfy_url=self.comfy_url,
                    workflow=workflow,
                    extra={"batch_id": (request.metadata or {}).get("batch_id", "")},
                )
            except Exception as _be:
                logger.warning(f"Progress bridge unavailable (non-fatal): {_be}")

            # Read from the graph itself, so the clip's record gives what ran
            # rather than what the page asked for.
            from backend.services.comfyui_video_workflows import graph_sampling
            result.metadata["sampling"] = graph_sampling(workflow)

            from backend.services.video_model_registry import live_preview_for_model
            prompt_id = self._queue_prompt(
                workflow, client_id=client_id, live_preview=live_preview_for_model(model),
                owner=(request.metadata or {}).get("comfy_owner"),
            )

            if not prompt_id:
                progress_bridge.stop()
                queue_detail = getattr(self, "_last_queue_error", None)
                if getattr(self, "_last_queue_error_kind", None) == RenderErrorKind.LICENSE_NOT_COMMERCIAL:
                    return result.fail(RenderErrorKind.LICENSE_NOT_COMMERCIAL, queue_detail)
                return result.fail(getattr(self, "_last_queue_error_kind", None) or RenderErrorKind.NODE_ERROR, (
                    f"Failed to queue workflow in ComfyUI: {queue_detail}"
                    if queue_detail else "Failed to queue workflow in ComfyUI"
                ))

            # Soft budget scaled to what the GPU actually needs. Activity-aware
            # _wait_for_completion extends past this while Comfy/GPU stay busy.
            # Hard ceiling (3h) stops truly wedged jobs.
            is_wan = model in self.WAN22_MODELS or model in ("wan22", "wan2.2")
            steps = request.num_inference_steps or 30
            has_upscale = request.metadata.get("upscale", False) if request.metadata else False
            is_high_res = max(request.width or 0, request.height or 0) >= 1280
            fpb = getattr(request, "frames_per_batch", 1) or 1
            interp = getattr(request, "interpolation_multiplier", 1) or 1
            base = 1200 if is_wan else 600
            scale = (max(1, request.duration_frames or 49) / 81.0) * (max(10, steps) / 25.0)
            scale *= (1.7 if has_upscale else 1.0)
            scale *= (1.2 if fpb > 1 else 1.0)
            scale *= (1.15 if interp > 1 else 1.0)
            if is_high_res:
                gen_timeout = max(5400, int(base * scale * 2.5))  # HD / max-res floor 90m
            elif is_wan and (steps >= 40 or has_upscale):
                gen_timeout = max(3600, int(base * scale * 2.0))
            elif is_wan:
                gen_timeout = max(1800, int(base * scale * 1.2))
            else:
                gen_timeout = max(600, int(base * scale * 0.8))
            hard_ceiling = max(gen_timeout * 2, 10800)  # ≥3h for maxed Wan
            if request.context_window:
                # Overlapping windows sample most frames more than once.
                hard_ceiling = max(hard_ceiling, 86400)
            logger.info(
                f"Waiting for ComfyUI to complete generation (prompt_id: {prompt_id}, "
                f"soft_timeout: {gen_timeout}s, hard_ceiling: {hard_ceiling}s, "
                f"steps: {steps}, upscale: {has_upscale}, high_res: {is_high_res}, fpb={fpb})..."
            )
            try:
                outputs = self._wait_for_completion(
                    prompt_id, timeout=gen_timeout, hard_ceiling_s=hard_ceiling
                )
            except BaseException:
                progress_bridge.finish(False)
                raise
            finally:
                self._forget_prompt(prompt_id)
            # The /history poll decides the outcome; the bridge closes its job with it.
            progress_bridge.finish(bool(outputs))

            if not outputs:
                failure = getattr(self, "_last_wait_failure", None) or RenderFailure(
                    RenderErrorKind.RENDER_TIMEOUT, "ComfyUI generation timed out or failed")
                return result.fail(failure.kind, failure)

            logger.info("Downloading results from ComfyUI...")
            downloaded_files = self._download_result(outputs, videos_dir)

            if not downloaded_files:
                return result.fail(RenderErrorKind.OUTPUT_MISSING, "No files were generated by ComfyUI")

            # Separate the rendered video(s) from any exported PNG frame sequence:
            # Q3 frame export adds a SaveImage node alongside VHS_VideoCombine, so the
            # download set can now contain both an MP4 and a PNG sequence. The video is
            # the primary artifact (and what the blank-render guard must inspect).
            _vid_exts = (".mp4", ".webm", ".avi", ".mov", ".gif")
            video_files = [f for f in downloaded_files if Path(f).suffix.lower() in _vid_exts]
            frame_files = sorted(f for f in downloaded_files if Path(f).suffix.lower() == ".png")
            if frame_files and not video_files:
                # The graph writes a video beside the exported frames; a PNG is not the clip.
                return result.fail(RenderErrorKind.OUTPUT_MISSING,
                                   "ComfyUI wrote the frames but the video file did not come back")
            primary = video_files[0] if video_files else downloaded_files[0]

            # Zero-placebo guard (issue #36 Phase 3 / NO-MOCKS charter): never report
            # success for a blank/empty/all-black render. ComfyUI can emit a black clip
            # when a model/loader fails silently. No opt-out — we do not ship fake output.
            blank_reason = _looks_like_blank_video(Path(primary))
            if blank_reason:
                logger.error(f"Zero-placebo guard rejected ComfyUI output: {blank_reason}")
                return result.fail(RenderErrorKind.BLANK_OUTPUT, (
                    f"ComfyUI produced an invalid video: {blank_reason}. This usually "
                    "means a model/loader failed silently — verify the model is fully "
                    "installed."
                ))  # success stays False — no fake 'done'

            result.video_path = str(Path(primary).relative_to(batch_dir))
            # frame_paths exposes the lossless PNG sequence when it was exported (for
            # self-stitching); otherwise it stays the produced video file(s), preserving
            # prior behavior.
            _fp_source = frame_files if frame_files else (video_files or downloaded_files)
            result.frame_paths = [str(Path(f).relative_to(batch_dir)) for f in _fp_source]
            result.success = True
            made_with.stamp(primary)

            # Extract thumbnail from the primary video file
            video_file = Path(primary)
            if video_file.exists() and video_file.suffix.lower() in (".mp4", ".webm", ".avi", ".mov"):
                thumb_filename = video_file.stem + "_thumb.jpg"
                thumb_path = thumbs_dir / thumb_filename
                if self._extract_thumbnail(video_file, thumb_path):
                    result.thumbnail_path = str(thumb_path.relative_to(batch_dir))

            logger.info(f"Video generation successful: {result.video_path}")

            # Register into Documents/Files system if not batch-controlled
            # (batch-controlled videos get registered by the batch_video_generator)
            is_batch_controlled = (request.metadata or {}).get("batch_controlled", False)
            if not is_batch_controlled and result.success:
                try:
                    from backend.services.output_registration import (
                        ensure_folder_for_dir, ensure_subfolder, register_file,
                    )
                    batch_folder_name = batch_dir.name
                    if ensure_folder_for_dir(batch_dir) is None:
                        ensure_subfolder("Videos", batch_folder_name)
                    for vid_file in videos_dir.glob("*.mp4"):
                        register_file(
                            physical_path=str(vid_file),
                            folder_name="Videos",
                            subfolder_name=batch_folder_name,
                            file_metadata={"source": "comfyui", "prompt": request.prompt},
                        )
                except Exception as reg_err:
                    logger.warning(f"Video registration into Documents failed (non-critical): {reg_err}")

            # Post-frame (incl. post-upscale) VRAM hygiene to prevent leaks across batches/frames.
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

            return result

        except Exception as e:
            logger.error(f"Error during video generation: {e}")
            import traceback
            logger.error(traceback.format_exc())
            err_str = str(e)
            is_oom = (
                "out of memory" in err_str.lower()
                or "OutOfMemory" in err_str
                or "CUDA out of memory" in err_str
                or "torch.cuda.OutOfMemoryError" in err_str
                or "MPS backend out of memory" in err_str  # Apple Silicon (#43)
                or ("RuntimeError" in str(type(e)) and "memory" in err_str.lower())
            )
            if is_oom:
                result.fail(RenderErrorKind.OOM, "OOM during ComfyUI video generation (VRAM exhausted; reduce res/steps, disable upscale/LoRA, or free other models first)")
                try:
                    self.service_available = False
                except Exception:
                    pass
            else:
                from backend.services.job_operation_gate import classify_render_exception
                result.fail(classify_render_exception(e), err_str)
            return result
        finally:
            self._release_vram_booking()


_video_generator_instance: Optional[ComfyUIVideoGenerator] = None


def get_video_generator() -> ComfyUIVideoGenerator:
    global _video_generator_instance
    if _video_generator_instance is None:
        _video_generator_instance = ComfyUIVideoGenerator()
    return _video_generator_instance


def resolve_generated_video_path(result, output_dir) -> Path:
    """Absolute path to the file produced by ``ComfyUIVideoGenerator.generate_video``.

    generate_video returns ``result.video_path`` RELATIVE to ``request.output_dir``
    (it does ``relative_to(batch_dir)`` at the very end). Any caller that set
    ``output_dir`` MUST rejoin it here before touching the file — otherwise the bare
    relative path is read against cwd and ``shutil.copyfile`` dies with ENOENT. This
    is the single source of truth for that resolution (shared by both i2v adapters
    and the music-video clip path). Absolute paths pass through unchanged.
    """
    vp = Path(result.video_path)
    return vp if vp.is_absolute() else (Path(output_dir) / vp)


class SvdI2VGenerator:
    """Adapts the SVD image-to-video path to the Editor's I2VGenerator protocol.

    Character identity rides in via the seed image — the storyboard frame is
    already LoRA-consistent — so SVD (which animates a single image and takes no
    text prompt or LoRA) is the right tool. `prompt`/`loras` are accepted to
    satisfy the protocol but intentionally ignored: the frame carries identity.
    """

    MODEL = "cogvideox-5b-i2v"

    def __init__(self, fps: int = 7):
        self.fps = fps

    def i2v_from_image(
        self, *, image_path: str, prompt: str, loras: list[str],
        duration_seconds: float, output_path: str,
    ) -> str:
        # SVD retired — use CogVideoX-5b I2V to animate the single identity frame.
        # Clamp to a short clip (≤25 frames) to keep VRAM in budget on 16 GB.
        frames = max(14, min(25, int(round(duration_seconds * self.fps)) or 25))
        out_dir = Path(output_path).parent
        out_dir.mkdir(parents=True, exist_ok=True)
        gen = get_video_generator()
        req = VideoGenerationRequest(
            model=self.MODEL,
            duration_frames=frames,
            fps=self.fps,
            enhance_prompt=False,
            output_dir=out_dir,                      # known base → result path resolves
            metadata={"image_path": image_path},
        )
        result = gen.generate_video(req)
        if not result.success or not result.video_path:
            raise RuntimeError(render_failed("I2V", result.error_kind or (RenderErrorKind.OUTPUT_MISSING if result.success else None), result.error))
        shutil.copyfile(resolve_generated_video_path(result, out_dir), output_path)
        return output_path


class MiniMaxH3SceneGenerator:
    """MiniMax H3 adapter for the Editor's SceneGenerator protocol: a run of
    shots becomes one clip with its own soundtrack. The shot list is compiled
    into the model's prompt (numbered shots, cut times, the cast's lines as
    tagged dialogue); the storyboard still of the window's first shot is the
    first frame and the next window's still the last frame, so windows join
    on frames the keyframe stage drew. With cast reference images and the
    reference build installed, identity comes from the references instead;
    otherwise the LoRA-locked still carries it, as on the Wan path.
    """

    def __init__(self, model: str = "minimax-h3-int8", fps: int = 24, style: str = "cinematic",
                 language: str = "English", prefer_references: bool = True, settings: Optional[dict] = None):
        self.model = model
        # The production's settings: its LoRAs and text encoder are read per
        # window, for whichever build renders it (video_adapter_choices).
        self.settings = settings or {}
        self.fps = fps
        self.style = style
        self.language = language
        self.prefer_references = prefer_references

    def _reference_model(self) -> Optional[str]:
        """The installed reference build sharing this model's family, or None."""
        from backend.services.video_model_registry import (
            VIDEO_MODEL_REGISTRY, is_model_installed, model_capabilities,
        )
        for mid, entry in VIDEO_MODEL_REGISTRY.items():
            if entry.get("type") != "minimax":
                continue
            caps = model_capabilities(mid)
            if "ref2v" in caps.get("modes", []) and is_model_installed(mid):
                return mid
        return None

    def render_scene(self, *, shots, first_frame: str, last_frame: Optional[str], output_path: str,
                     duration_seconds: float, scene_mood: Optional[str] = None) -> str:
        from backend.services import h3_prompt_compiler as h3
        from backend.services import video_adapter_choices
        from backend.services.video_model_registry import tier_defaults_for

        refs: list[str] = []
        subjects: list[tuple] = []
        seen = set()
        for shot in shots:
            name = getattr(shot, "character_name", None)
            paths = [p for p in (getattr(shot, "ref_image_paths", None) or []) if p and Path(p).exists()]
            if name and paths and name not in seen:
                seen.add(name)
                start = len(refs) + 1
                refs.extend(paths[:3])
                subjects.append((name, getattr(shot, "character_description", None) or "", list(range(start, len(refs) + 1))))
        refs = refs[:9]
        ref_model = self._reference_model() if (self.prefer_references and refs) else None

        shot_rows = [
            {
                "description": getattr(shot, "image_prompt", "") or "",
                "duration_seconds": float(getattr(shot, "duration_seconds", 0) or 0),
                "character_name": getattr(shot, "character_name", None),
                "dialogue_text": getattr(shot, "dialogue_text", None),
            }
            for shot in shots
        ]
        if ref_model:
            intent = h3.intent_from_shots(shot_rows, duration_seconds, subjects=subjects, style=self.style,
                                          language=self.language)
            model = ref_model
        else:
            mode = "fl2va" if last_frame else "i2va"
            intent = h3.intent_from_shots(shot_rows, duration_seconds, mode=mode, style=self.style,
                                          language=self.language)
            model = self.model
        prompt, diag = h3.compile(intent)
        if diag.get("warnings"):
            logger.info("H3 scene prompt warnings: %s", "; ".join(diag["warnings"]))

        tier = tier_defaults_for(model)
        width, height = int(tier.get("width") or 864), int(tier.get("height") or 480)
        out_dir = Path(output_path).parent
        out_dir.mkdir(parents=True, exist_ok=True)
        req = VideoGenerationRequest(
            model=model,
            prompt=prompt,
            duration_frames=diag["frames"],
            fps=self.fps,
            width=width,
            height=height,
            num_inference_steps=0,
            enhance_prompt=False,
            output_dir=out_dir,
            speed_profile=tier.get("speed_profile") or None,
            first_frame_path=None if ref_model else first_frame,
            last_frame_path=None if ref_model else last_frame,
            ref_images=refs if ref_model else [],
            h3_intent=h3.intent_to_dict(intent),
            language=self.language,
            metadata={"source": "film_crew", "scene_mood": scene_mood or ""},
            **video_adapter_choices.effective(self.settings, model),
        )
        gen = get_video_generator()
        result = gen.generate_video(req)
        if not result.success or not result.video_path:
            raise RuntimeError(render_failed("MiniMax H3 scene", result.error_kind or (RenderErrorKind.OUTPUT_MISSING if result.success else None), result.error))
        shutil.copyfile(resolve_generated_video_path(result, out_dir), output_path)
        return output_path


class Wan22I2VGenerator:
    """Wan 2.2 image-to-video adapter for the Editor's I2VGenerator protocol.

    This is the film pipeline's preferred animator (Layer 2 of the film-orchestrator
    plan). Identity rides ENTIRELY in the LoRA-locked storyboard/keyframe image that
    seeds the animation — Wan 2.2 takes a text prompt (motion guidance) plus that
    init frame. The LoRAs passed here are the cast's image-model (SDXL) LoRAs: they
    do not fit Wan, so generate_video leaves them out (a lora_name is applied only
    when it names a catalog LoRA made for the video model). Lock the character in
    the keyframe upstream, not here. Per-step progress is surfaced automatically by the Layer-1 ws bridge
    inside generate_video. Short clips keep identity stable and VRAM in budget on 16 GB.
    """

    def __init__(self, model: str = "wan22-5b", fps: int | None = None,
                 canvas: tuple[int, int] | None = None, settings: Optional[dict] = None):
        from backend.services.video_model_registry import model_capabilities
        self.model = model
        # The production's settings, for its video LoRAs and text encoder.
        self.settings = settings or {}
        caps = model_capabilities(model)
        self.fps = int(fps if fps is not None else (caps.get("native_fps") or 24))
        # (width, height) for every clip; None keeps the request's default.
        self.canvas = canvas

    def clip_frames(self, duration_seconds: float) -> int:
        """Frames asked of the model for a shot of this length."""
        # Clamp to a short clip — long I2V drifts the face and blows 16 GB.
        # Snap to the model's declared frame rule (Wan/Hunyuan 4n+1, LTX 8n+1).
        from backend.services.video_model_registry import snap_frames
        raw = max(17, min(49, int(round(duration_seconds * self.fps)) or 25))
        frames = snap_frames(self.model, raw)
        if frames < 17:
            # Snapping down left too short a clip; take the next grid point up.
            frames = snap_frames(self.model, 17, up=True)
        return frames

    def i2v_from_image(
        self, *, image_path: str, prompt: str, loras: list[str],
        duration_seconds: float, output_path: str, adapters: Optional[list] = None,
    ) -> str:
        """``adapters`` is the shot's own video LoRA list (None: the production's)."""
        from backend.services import video_adapter_choices
        frames = self.clip_frames(duration_seconds)
        out_dir = Path(output_path).parent
        out_dir.mkdir(parents=True, exist_ok=True)
        gen = get_video_generator()
        req = VideoGenerationRequest(
            model=self.model,
            prompt=prompt or "",
            duration_frames=frames,
            fps=self.fps,
            enhance_prompt=False,
            **({"width": self.canvas[0], "height": self.canvas[1]} if self.canvas else {}),
            output_dir=out_dir,                      # known base → result path resolves
            # Identity comes from the LoRA-locked init frame. This lora_name is an
            # image-model LoRA, so generate_video leaves it out and logs that.
            lora_name=(loras[0] if loras else None),
            metadata={"image_path": image_path},
            **video_adapter_choices.effective(self.settings, self.model, adapters),
        )
        result = gen.generate_video(req)
        if not result.success or not result.video_path:
            raise RuntimeError(render_failed("Wan 2.2 I2V", result.error_kind or (RenderErrorKind.OUTPUT_MISSING if result.success else None), result.error))
        shutil.copyfile(resolve_generated_video_path(result, out_dir), output_path)
        return output_path
