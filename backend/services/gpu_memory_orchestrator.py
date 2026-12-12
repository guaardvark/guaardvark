"""
GPU Memory Orchestrator — Unified model lifecycle management.

Tracks all GPU-resident models (Ollama LLMs, embeddings, SD pipelines, Whisper)
in a single registry. Evicts intelligently based on weighted scoring (priority,
recency, frequency, size). Responds to frontend navigation intent to predictively
preload models before the user needs them.

Sits above the existing gpu_resource_coordinator (video exclusive locks) and
ollama_resource_manager (adaptive context windows) — delegates to both.
"""

import gc
import importlib
import logging
import os
import threading
import time
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Dict, List, Optional, Any

from backend.utils.clock import utcnow

import requests

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Enums & Data Structures
# ---------------------------------------------------------------------------

class ModelType(Enum):
    OLLAMA_LLM = "ollama_llm"
    OLLAMA_EMBEDDING = "ollama_embedding"
    SD_PIPELINE = "sd_pipeline"
    VIDEO_PIPELINE = "video_pipeline"
    WHISPER = "whisper"
    RERANKER = "reranker"
    # A session booking, not a model the orchestrator can load or unload.
    IMAGE_BATCH = "image_batch"
    # A model a sidecar plugin (audio_foundry) loads and unloads itself; the plugin
    # reports load, release and evict, and the admission reclaim asks it to unload.
    EXTERNAL_PLUGIN = "external_plugin"


class SlotState(Enum):
    LOADED = "loaded"
    LOADING = "loading"
    UNLOADING = "unloading"
    UNLOADED = "unloaded"


@dataclass
class ModelSlot:
    """Tracks a single GPU-resident model."""
    slot_id: str                        # e.g. "ollama:llama3", "sd:sd-1.5"
    model_type: ModelType
    vram_mb: int                        # Estimated VRAM consumption
    loaded_at: float = 0.0              # time.time() when loaded
    last_used: float = 0.0              # time.time() of last inference
    use_count: int = 0                  # Total inferences since load
    priority: int = 50                  # 0-100, higher = harder to evict
    state: SlotState = SlotState.LOADED
    preloaded_for: Optional[str] = None # Route hint that triggered preload
    in_use: int = 0                     # Active inference pins; >0 blocks idle/forced yank
    idle_timeout_s: Optional[int] = None  # Overrides the orchestrator's idle timeout for this slot
    exclusive: bool = False             # Asked for the whole card (ACE-Step); the chat model keeps away
    cleared_chat: bool = False          # Admitted by unloading Ollama; the chat model keeps away while it is loaded
    covered_by: Optional[str] = None    # Booked inside this slot's gpu_session; its MB are counted there

    def to_dict(self) -> dict:
        return {
            "slot_id": self.slot_id,
            "model_type": self.model_type.value,
            "vram_mb": self.vram_mb,
            "loaded_at": self.loaded_at,
            "last_used": self.last_used,
            "last_used_ago_s": round(time.time() - self.last_used, 1) if self.last_used else None,
            "use_count": self.use_count,
            "priority": self.priority,
            "state": self.state.value,
            "preloaded_for": self.preloaded_for,
            "in_use": self.in_use,
            "idle_timeout_s": self.idle_timeout_s,
            "exclusive": self.exclusive,
            "cleared_chat": self.cleared_chat,
            "covered_by": self.covered_by,
        }


@dataclass
class ModelNeed:
    """Describes a model requirement for a route."""
    slot_prefix: str    # e.g. "ollama:llm", "sd:pipeline"
    priority: int
    required: bool = True
    exclusive: bool = False   # If True, ALL other models must be evicted


# ---------------------------------------------------------------------------
# Route → Model Intent Map
# ---------------------------------------------------------------------------

ROUTE_MODEL_MAP: Dict[str, List[ModelNeed]] = {
    "/chat":            [ModelNeed("ollama:llm", priority=90)],
    "/voice-chat":      [ModelNeed("ollama:llm", priority=90),
                         ModelNeed("whisper:stt", priority=80)],
    "/images":          [ModelNeed("sd:pipeline", priority=85)],
    "/batch-images":    [ModelNeed("sd:pipeline", priority=85)],
    "/video":           [ModelNeed("video:pipeline", priority=95, exclusive=True)],
    "/video-editor":    [ModelNeed("video:pipeline", priority=80)],
    "/video-text-overlay": [ModelNeed("video:pipeline", priority=70)],
    "/music-video":     [ModelNeed("video:pipeline", priority=95, exclusive=True)],
    "/film-crew":       [ModelNeed("video:pipeline", priority=90, exclusive=True)],
    "/documents":       [ModelNeed("ollama:embedding", priority=60, required=False)],
    "/settings":        [],
    "/":                [],  # Dashboard — no models needed, good time to idle-evict
}

# ---------------------------------------------------------------------------
# Stage → Model Intent Map (P3: full phase support for pipelines)
# Mirrors STAGE_PLUGIN_REQUIREMENTS in plugin_bridge for coordinated
# plugin + model auto-orchestration in MV / Film Crew agent swarms.
# ---------------------------------------------------------------------------

STAGE_MODEL_REQUIREMENTS: Dict[str, Dict[str, List[ModelNeed]]] = {
    "music-video": {
        "analyzing": [
            ModelNeed("ollama:llm", priority=90),
            ModelNeed("ollama:embedding", priority=60, required=False),
        ],
        "storyboard": [
            ModelNeed("sd:pipeline", priority=85),
        ],
        "generating": [
            ModelNeed("video:pipeline", priority=95, exclusive=True),
        ],
        "assembling": [],
    },
    "film-crew": {
        "screenwriting": [ModelNeed("ollama:llm", priority=90)],
        "cinematography": [ModelNeed("ollama:llm", priority=90)],
        "storyboard_gen": [ModelNeed("sd:pipeline", priority=85)],
        "rendering": [ModelNeed("video:pipeline", priority=90, exclusive=True)],
    },
}

# ---------------------------------------------------------------------------
# Quality Tiers
# ---------------------------------------------------------------------------

QUALITY_TIERS = {
    "speed": {
        "sd_steps": 10,
        "sd_max_resolution": 512,
        "llm_num_ctx": 4096,
        "ollama_keep_alive": "60s",
        "keep_alive_seconds": 60,
    },
    "balanced": {
        "sd_steps": 20,
        "sd_max_resolution": 768,
        "llm_num_ctx": 8192,
        "ollama_keep_alive": "300s",
        "keep_alive_seconds": 300,
    },
    "quality": {
        "sd_steps": 35,
        "sd_max_resolution": 1024,
        "llm_num_ctx": 16384,
        "ollama_keep_alive": "600s",
        "keep_alive_seconds": 600,
    },
}

DEFAULT_TIER = "balanced"

OLLAMA_UNKNOWN_VRAM_MB = 4000
"""Assumed for a loaded Ollama model whose /api/ps entry reports no size."""


def ollama_vram_mb(entry: dict) -> int:
    """MB of GPU memory a loaded Ollama model holds, from its /api/ps entry.

    ``size_vram`` is the part on the GPU; ``size`` is the whole model, CPU
    part included, so a model partly or wholly offloaded to the CPU was
    counted as if it all sat in VRAM. ``size`` is used only when Ollama does
    not report ``size_vram``; a model wholly on the CPU counts 0.
    """
    size_vram = entry.get("size_vram")
    if size_vram is not None:
        try:
            return max(0, int(size_vram)) // (1024 * 1024)
        except (TypeError, ValueError):
            pass
    try:
        size = int(entry.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    return size // (1024 * 1024) if size > 0 else OLLAMA_UNKNOWN_VRAM_MB


def ollama_on_gpu(entry: dict) -> bool:
    """True when an /api/ps entry has all of the model on the GPU.

    A ratio, not a size: some Ollama builds report ``size`` and ``size_vram``
    far below what the model holds (gemma4:12b on the llamacpp runner listed
    1.3 GB while the card's use rose by ~9.5 GB), but both fields agree on how
    much of it is on the card. Anything less than all of it is left to
    ``ollama_resource_manager.reload_onto_gpu_if_room``.
    """
    try:
        size = int(entry.get("size") or 0)
        on_gpu = int(entry.get("size_vram") or 0)
    except (TypeError, ValueError):
        return False
    return size > 0 and on_gpu >= size


def _ollama_full_name(model_name: str) -> str:
    """``name`` -> ``name:latest``, lower-cased, as Ollama lists it."""
    name = (model_name or "").strip().lower()
    return name if not name or ":" in name else f"{name}:latest"


# ---------------------------------------------------------------------------
# The Orchestrator
# ---------------------------------------------------------------------------

def admission_margin_mb(total_mb: Optional[int]) -> int:
    """Headroom every GPU admission keeps beyond a job's estimate, in MB.

    max(1 GB, 10% of the card), the percentage set by
    GUAARDVARK_GPU_SAFETY_MARGIN_PCT. The one rule for gpu_session's fit check
    (gpu_resource_policy.fit_verdict) and for request_model, so a job admitted
    by its session is never refused by a booking inside it. An unknown card
    gets 1 GB.

    Why this and not a flat 1 GB: estimates are peaks measured on one card,
    and a peak's run-to-run spread, the allocator's fragmentation and the
    activations of a larger canvas grow with the model, which grows with the
    card. 8 GB and smaller cards keep exactly 1 GB (10% is below it); 12 GB
    keeps ~1.2 GB, 16 GB ~1.6 GB, 24 GB ~2.4 GB. Models close to the whole card
    still get in through the mostly-idle rule (85% free) both checks share.
    """
    try:
        pct = float(os.environ.get("GUAARDVARK_GPU_SAFETY_MARGIN_PCT", "10")) / 100.0
    except ValueError:
        pct = 0.10
    total = int(total_mb or 0)
    return max(1024, int(total * pct)) if total > 0 else 1024


def _this_threads_booking() -> Optional[tuple]:
    """(slot_id, MB) booked by the gpu_session this thread holds, or None."""
    try:
        from backend.services.gpu_resource_policy import session_booking
        return session_booking()
    except Exception:  # noqa: BLE001 — no session information means no cover
        return None


class GpuShortError(RuntimeError):
    """request_model refused: free VRAM cannot fit the estimate after eviction.
    No slot was registered."""


class GPUMemoryOrchestrator:
    """
    Singleton orchestrator for all GPU model lifecycle management.

    - Maintains a registry of every GPU-resident model
    - Evicts based on weighted scoring (recency, priority, frequency, size)
    - Responds to frontend route intents for predictive preloading
    - Delegates to gpu_resource_coordinator for exclusive video locks
    - Delegates to ollama_resource_manager for model metadata
    """
    # Slots younger than this survive a hardware sync even when the probe cannot see them.
    SYNC_GRACE_SECONDS = 90

    _instance = None
    _creation_lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._creation_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self._lock = threading.RLock()

        # Model registry: slot_id → ModelSlot
        self._registry: Dict[str, ModelSlot] = {}
        # Last `expires_at` seen per Ollama slot. A change between syncs means the
        # model was used; see _sync_from_hardware.
        self._ollama_expiry: Dict[str, str] = {}

        # Quality tier
        self._quality_tier = self._load_quality_tier()

        # Config
        self._eviction_grace_s = int(os.environ.get("GUAARDVARK_GPU_EVICTION_GRACE", "30"))
        self._idle_timeout_s = int(os.environ.get("GUAARDVARK_GPU_IDLE_TIMEOUT", "300"))
        self._sync_interval_s = 30
        # While a job holds the card and a page shows the GPU card, its figures are
        # pushed this often; a render can load and finish inside one sync interval.
        self._live_interval_s = 2

        # Background thread
        self._stop_event = threading.Event()
        self._bg_thread = threading.Thread(
            target=self._background_loop,
            name="gpu-orchestrator-bg",
            daemon=True,
        )
        self._bg_thread.start()

        # Initial sync from hardware
        self._sync_from_hardware()

        logger.info(
            f"GPU Memory Orchestrator initialized (tier={self._quality_tier}, "
            f"idle_timeout={self._idle_timeout_s}s, grace={self._eviction_grace_s}s)"
        )

    # ------------------------------------------------------------------
    # Public API: Model Lifecycle
    # ------------------------------------------------------------------

    def request_model(
        self,
        slot_id: str,
        vram_estimate_mb: int,
        priority: int = 50,
        model_type: Optional[ModelType] = None,
        exclusive: bool = False,
        hard_fit: Optional[bool] = None,
        vram_reserve_mb: int = 0,
    ) -> ModelSlot:
        """
        Request GPU resources for a model. Evicts other models if needed.

        Args:
            slot_id: Unique model identifier (e.g. "sd:pipeline", "ollama:llama3")
            vram_estimate_mb: Estimated VRAM the model will consume
            priority: 0-100, higher = harder to evict later
            model_type: Auto-inferred from slot_id prefix if not given
            exclusive: If True, evict ALL other models first
            hard_fit: If True (default via GUAARDVARK_GPU_HARD_FIT=1), refuse when
                physical free VRAM is still short after eviction — no "admit anyway".
            vram_reserve_mb: MB treated as not-free (desktop compositor share;
                2026-08-04 client box incident). Opt-in per caller, default 0 so
                existing callers — incl. near-full-card video — are unchanged.

        Returns:
            The ModelSlot for the requested model.

        Raises:
            GpuShortError: When hard_fit and free VRAM cannot fit the estimate.
        """
        if model_type is None:
            model_type = self._infer_model_type(slot_id)
        if hard_fit is None:
            hard_fit = os.environ.get("GUAARDVARK_GPU_HARD_FIT", "1").lower() in (
                "1", "true", "yes", "on",
            )

        reclaimed = False
        # A booking made inside a gpu_session that already booked at least this
        # much for the same job (a music-video cut's keyframe inside the cut's
        # session) is covered by it: the session ran the same fit check, so this
        # one neither refuses nor counts the memory a second time. The job's own
        # booking is never what a reclaim here unloads.
        # Only the render pipelines are the job's own work; a chat or plugin model
        # booked from the same thread is something else and is admitted as usual.
        parent = _this_threads_booking()
        own_booking = parent[0] if parent and parent[0] != slot_id else None
        covered_by = (
            own_booking
            if own_booking
            and model_type in (ModelType.SD_PIPELINE, ModelType.VIDEO_PIPELINE)
            and int(vram_estimate_mb) <= int(parent[1])
            else None
        )
        if covered_by:
            hard_fit = False
        keep_slots = [slot_id] + ([own_booking] if own_booking else [])
        with self._lock:
            # Already loaded?
            existing = self._registry.get(slot_id)
            if existing and existing.state == SlotState.LOADED:
                existing.last_used = time.time()
                existing.use_count += 1
                existing.priority = max(existing.priority, priority)
                if exclusive:
                    # A warm request that needs the whole card claims it again:
                    # something may have loaded beside it since its first load.
                    existing.exclusive = True
                    self._evict_all(exclude=keep_slots)
                logger.debug(f"Model {slot_id} already loaded, use_count={existing.use_count}")
                return existing

            # An Ollama model's own weights count as used in the free-memory
            # measure below, so booking a model that is already on the card
            # reads as a shortfall, and the reclaim then unloads that same model.
            # A slot registered by an earlier booking stays LOADING until the
            # background sync sees it, so Ollama is asked directly.
            ollama_name = None
            if slot_id.startswith("ollama:") and model_type in (
                ModelType.OLLAMA_LLM, ModelType.OLLAMA_EMBEDDING,
            ):
                ollama_name = slot_id.split(":", 1)[1]
            if ollama_name and not exclusive:
                entry = self._ollama_ps_entry(ollama_name)
                if entry is not None and ollama_on_gpu(entry):
                    return self._adopt_resident_ollama(slot_id, model_type, entry, priority)

            # Exclusive mode: evict everything
            if exclusive:
                self._evict_all(exclude=keep_slots)
            else:
                # Evict enough to fit this model — with a safety margin. Admitting when
                # free == estimate plans to 100% of VRAM; reserved != allocated and
                # fragmentation then OOMs the actual load. admission_margin_mb is the
                # headroom, the same rule gpu_session's fit check applies.
                vram = self._get_vram_info()
                if vram.get("success"):
                    # Compositor reserve (opt-in): reserved MB are not free.
                    reserve_mb = max(0, int(vram_reserve_mb or 0))
                    available = vram["available_mb"] - reserve_mb
                    total_mb = vram.get("total_mb") or 0
                    safety_margin_mb = admission_margin_mb(total_mb)
                    if available - safety_margin_mb < vram_estimate_mb:
                        needed = vram_estimate_mb - (available - safety_margin_mb)
                        self._evict_until_free(needed, exclude=keep_slots)
                        # The registry's count is not the card: a plugin slot leaves
                        # the registry while the plugin still holds its memory, and an
                        # Ollama model loaded over HTTP was never in it. Measure again,
                        # and when the card is still short, unload the in-process image
                        # weights and Ollama's models.
                        after = self._get_vram_info()
                        still = needed
                        if after.get("success"):
                            still = vram_estimate_mb - (after["available_mb"] - reserve_mb - safety_margin_mb)
                        if still > 0:
                            # Never unload the Ollama model this booking is for.
                            keep = {"keep": [ollama_name]} if ollama_name else {}
                            self._physical_reclaim_untracked(still, keep_slots=keep_slots, **keep)
                            reclaimed = True

                    # Post-evict re-probe: require safety margin before registering.
                    vram2 = self._get_vram_info()
                    if vram2.get("success"):
                        avail2 = vram2["available_mb"] - reserve_mb
                        short = avail2 - safety_margin_mb < vram_estimate_mb
                        logger.info(
                            "request_model %s: free=%sMB estimate=%sMB margin=%sMB "
                            "hard_fit=%s short=%s registry=%s%s",
                            slot_id, avail2, vram_estimate_mb, safety_margin_mb,
                            hard_fit, short, list(self._registry.keys()),
                            f" covered_by={covered_by}" if covered_by else "",
                        )
                        if short:
                            # Margin must not invent a refuse for near-full-card models
                            # on a mostly-idle GPU (same rule as gpu_resource_policy
                            # _ensure_fits_or_busy). ComfyUI's base ~2GB resident often
                            # leaves free just under estimate+10% on a 16GB card even
                            # though LTX/Cog already render successfully.
                            mostly_free = (
                                total_mb > 0
                                and (avail2 + reserve_mb) >= int(total_mb * 0.85)
                                and vram_estimate_mb <= total_mb - reserve_mb
                            )
                            msg = (
                                f"GPU short for {slot_id}: only {avail2}MB free "
                                f"(need ~{vram_estimate_mb}MB + {safety_margin_mb}MB margin). "
                                f"Unload other models or wait for jobs to finish."
                            )
                            if covered_by:
                                logger.warning(
                                    "%s — admitting inside %s, which booked the card for this job",
                                    msg, covered_by,
                                )
                            elif hard_fit and mostly_free:
                                logger.info(
                                    "%s — admitting (est %s fits card total %s; "
                                    "free %s mostly idle — margin alone short)",
                                    msg, vram_estimate_mb, total_mb, avail2,
                                )
                            elif hard_fit:
                                logger.error("%s — refusing admit", msg)
                                raise GpuShortError(msg)
                            else:
                                logger.warning("%s — admitting anyway (hard_fit=0)", msg)

            # Register the slot
            now = time.time()
            slot = ModelSlot(
                slot_id=slot_id,
                model_type=model_type,
                vram_mb=0 if covered_by else vram_estimate_mb,
                loaded_at=now,
                last_used=now,
                use_count=1,
                priority=priority,
                state=SlotState.LOADING,
                exclusive=bool(exclusive),
                cleared_chat=reclaimed,
                covered_by=covered_by,
            )
            self._registry[slot_id] = slot
            if covered_by:
                logger.info(
                    f"Model {slot_id} registered (type={model_type.value}, ~{vram_estimate_mb}MB "
                    f"within {covered_by}'s booking, priority={priority})"
                )
            else:
                logger.info(f"Model {slot_id} registered (type={model_type.value}, ~{vram_estimate_mb}MB, priority={priority})")

            return slot

    def _ollama_ps_entry(self, model_name: str) -> Optional[dict]:
        """Ollama's /api/ps entry for ``model_name`` now, or None (not loaded,
        or Ollama unreachable)."""
        wanted = _ollama_full_name(model_name)
        try:
            from backend.utils.ollama_resource_manager import get_ollama_base_url
            resp = requests.get(f"{get_ollama_base_url()}/api/ps", timeout=3)
            if resp.status_code != 200:
                return None
            for entry in resp.json().get("models") or []:
                names = {_ollama_full_name(str(entry.get(k) or "")) for k in ("name", "model")}
                if wanted in names:
                    return entry
        except Exception as e:  # noqa: BLE001 - unknown residency books as before
            logger.debug("Ollama residency probe for %s failed: %s", model_name, e)
        return None

    def _adopt_resident_ollama(self, slot_id: str, model_type: ModelType,
                               entry: dict, priority: int) -> ModelSlot:
        """Track an Ollama model found wholly on the GPU as LOADED, without
        evicting anything. Caller holds ``self._lock``."""
        now = time.time()
        slot = self._registry.get(slot_id)
        if slot is None:
            slot = ModelSlot(slot_id=slot_id, model_type=model_type, vram_mb=0,
                             loaded_at=now, priority=priority)
            self._registry[slot_id] = slot
        slot.state = SlotState.LOADED
        slot.vram_mb = ollama_vram_mb(entry)
        slot.last_used = now
        slot.use_count += 1
        slot.priority = max(slot.priority, priority)
        logger.debug(f"Model {slot_id} already on the GPU in Ollama; nothing evicted")
        return slot

    def exclusive_holder(self) -> Optional[str]:
        """The slot that asked for the whole card and is loading or loaded, if any.
        Ollama slots never hold such a claim."""
        with self._lock:
            for slot in self._registry.values():
                if (slot.exclusive and slot.state in (SlotState.LOADED, SlotState.LOADING)
                        and not slot.slot_id.startswith("ollama:")):
                    return slot.slot_id
        return None

    def chat_cleared_for(self) -> Optional[str]:
        """A loading or loaded slot that was admitted by unloading Ollama, if any.

        Reloading the chat model beside it would take back the room it was given:
        a keep-ready load in the seconds after the reclaim put an 8 GB chat model
        beside Stable Audio's load and its decode ran out of memory (2026-10-28)."""
        with self._lock:
            for slot in self._registry.values():
                if (slot.cleared_chat and slot.state in (SlotState.LOADED, SlotState.LOADING)
                        and not slot.slot_id.startswith("ollama:")):
                    return slot.slot_id
        return None

    def mark_model_loaded(self, slot_id: str):
        """Mark a model as fully loaded (call after the actual load completes)."""
        with self._lock:
            slot = self._registry.get(slot_id)
            if slot:
                slot.state = SlotState.LOADED
                slot.loaded_at = time.time()
                logger.debug(f"Model {slot_id} marked LOADED")

    def touch(self, slot_id: str) -> None:
        """Refresh last_used / use_count so idle eviction does not fire mid-batch."""
        with self._lock:
            slot = self._registry.get(slot_id)
            if slot:
                slot.last_used = time.time()
                slot.use_count += 1

    def begin_use(self, slot_id: str) -> bool:
        """Pin a slot during active inference — blocks idle and mid-call unload.

        False when the slot is not registered, so nothing was pinned.
        """
        with self._lock:
            slot = self._registry.get(slot_id)
            if not slot:
                return False
            slot.in_use = max(0, int(slot.in_use or 0)) + 1
            slot.last_used = time.time()
            slot.use_count += 1
            logger.debug(f"Model {slot_id} begin_use (in_use={slot.in_use})")
            return True

    def end_use(self, slot_id: str) -> None:
        """Drop one inference pin; refreshes last_used when the pin count hits zero."""
        with self._lock:
            slot = self._registry.get(slot_id)
            if not slot:
                return
            slot.in_use = max(0, int(slot.in_use or 0) - 1)
            slot.last_used = time.time()
            logger.debug(f"Model {slot_id} end_use (in_use={slot.in_use})")

    def pins(self, slot_id: str) -> int:
        """How many begin_use pins ``slot_id`` holds now (0 when not registered)."""
        with self._lock:
            slot = self._registry.get(slot_id)
            return max(0, int(getattr(slot, "in_use", 0) or 0)) if slot else 0

    def set_idle_timeout(self, slot_id: str, seconds: Optional[int]) -> bool:
        """Give one slot its own idle timeout (None returns it to the default).

        For a model someone chose to keep loaded for a while, such as the image
        pipeline between batches. False when the slot is not registered.
        """
        with self._lock:
            slot = self._registry.get(slot_id)
            if not slot:
                return False
            slot.idle_timeout_s = int(seconds) if seconds else None
            return True

    def release_model(self, slot_id: str):
        """
        Mark a model as no longer in active use. Does NOT unload —
        just updates last_used so the eviction timer starts.
        """
        with self._lock:
            slot = self._registry.get(slot_id)
            if slot:
                slot.last_used = time.time()
                logger.debug(f"Model {slot_id} released (still in VRAM, eviction timer started)")

    def set_measured_vram(self, slot_id: str, vram_mb: int) -> bool:
        """Replace a slot's admission estimate with what its model was measured using.

        The estimate books the worst case before a load; a pipeline running with
        CPU offload then holds a fraction of it, and the status card should show
        that. False when the slot is not registered or the figure is not positive.
        """
        vram_mb = int(vram_mb or 0)
        if vram_mb <= 0:
            return False
        with self._lock:
            slot = self._registry.get(slot_id)
            if not slot:
                return False
            slot.vram_mb = vram_mb
            return True

    def drop_booking(self, slot_id: str) -> bool:
        """Forget a slot without touching any model.

        Session slots (video_render:*, image_batch:*) account for VRAM a caller
        holds; once the caller's gpu_session exits the booking is stale, but the
        weights behind it belong to whichever generator owns them. A model's own
        slot is dropped the same way once its owner has unloaded it.
        """
        with self._lock:
            slot = self._registry.pop(slot_id, None)
            if slot is None:
                return False
            slot.state = SlotState.UNLOADED
            return True

    def force_evict(self, slot_id: str) -> bool:
        """Force-evict a specific model from GPU."""
        with self._lock:
            slot = self._registry.get(slot_id)
            if not slot or slot.state == SlotState.UNLOADED:
                return False
            # LOADING: may still have partially loaded weights (esp. sd/video).
            # Attempt physical unload for SD/video before dropping the registry entry.
            if slot.state == SlotState.LOADING:
                if slot.model_type in (ModelType.SD_PIPELINE, ModelType.VIDEO_PIPELINE):
                    try:
                        self._unload_model(slot)
                    except Exception:
                        pass
                if slot.slot_id in self._registry:
                    slot.state = SlotState.UNLOADED
                    self._registry.pop(slot_id, None)
                logger.info(f"Cleaned up LOADING slot {slot_id}")
                return True
            return self._unload_model(slot)

    # ------------------------------------------------------------------
    # Public API: Route Intent
    # ------------------------------------------------------------------

    def on_route_intent(self, route: str) -> Dict[str, Any]:
        """Compatibility shim / alias for older call sites (music-video storyboard paths etc.)."""
        return self.prepare_for_route(route)

    def prepare_for_route(self, route: str) -> Dict[str, Any]:
        """
        Prepare GPU resources for a frontend route. Evicts unneeded
        models and starts preloading needed ones.

        Args:
            route: The frontend route path (e.g. "/images", "/chat")

        Returns:
            Summary of actions taken.
        """
        # Normalize route: strip project IDs from parameterized routes
        normalized = self._normalize_route(route)
        needs = ROUTE_MODEL_MAP.get(normalized, [])

        actions = []
        with self._lock:
            # Check if any need is exclusive
            exclusive_need = next((n for n in needs if n.exclusive), None)
            if exclusive_need:
                # Evict everything except what this route needs
                needed_prefixes = {n.slot_prefix for n in needs}
                for sid, slot in list(self._registry.items()):
                    if slot.state in (SlotState.LOADED, SlotState.LOADING):
                        if not any(sid.startswith(p.replace(":pipeline", ":").replace(":llm", ":").replace(":stt", ":").replace(":embedding", ":")) or sid.startswith(p) for p in needed_prefixes):
                            if self._unload_model(slot):
                                actions.append({"action": "evict", "slot_id": sid, "reason": f"exclusive route {normalized}"})

            # For each needed model, ensure it's loaded or queued
            for need in needs:
                matching = self._find_matching_slot(need.slot_prefix)
                if matching and matching.state == SlotState.LOADED:
                    matching.priority = max(matching.priority, need.priority)
                    actions.append({"action": "already_loaded", "slot_id": matching.slot_id})
                elif need.required:
                    actions.append({
                        "action": "preload_needed",
                        "slot_prefix": need.slot_prefix,
                        "priority": need.priority,
                    })

        logger.info(f"Route intent: {route} → {len(actions)} model actions")

        result = {"route": route, "normalized": normalized, "actions": actions}
        try:
            from backend.services.plugin_bridge import prepare_plugins_for_route
            result["plugins"] = prepare_plugins_for_route(route)
        except Exception as e:
            logger.warning(f"Plugin auto-orchestration for {route} failed (non-fatal): {e}")
            result["plugins"] = {"error": str(e)}
        return result

    def prepare_for_stage(self, context: str, stage: str) -> Dict[str, Any]:
        """P3: Prepare GPU models for a specific pipeline stage (phase-aware).
        Uses STAGE_MODEL_REQUIREMENTS for coordinated loading with plugins.
        Called from pipeline hooks and bridge stage ensures for MV/FilmCrew.
        """
        needs = STAGE_MODEL_REQUIREMENTS.get(context, {}).get(stage, [])
        if not needs:
            return {"context": context, "stage": stage, "skipped": True, "reason": "no model needs for stage"}

        actions = []
        with self._lock:
            needed_prefixes = {n.slot_prefix for n in needs}
            # Evict non-needed if any exclusive
            exclusive_need = next((n for n in needs if n.exclusive), None)
            if exclusive_need:
                for sid, slot in list(self._registry.items()):
                    if slot.state in (SlotState.LOADED, SlotState.LOADING):
                        if not any(sid.startswith(p.replace(":pipeline", ":").replace(":llm", ":").replace(":stt", ":").replace(":embedding", ":")) or sid.startswith(p) for p in needed_prefixes):
                            if self._unload_model(slot):
                                actions.append({"action": "evict", "slot_id": sid, "reason": f"exclusive stage {context}/{stage}"})

            for need in needs:
                matching = self._find_matching_slot(need.slot_prefix)
                if matching and matching.state == SlotState.LOADED:
                    matching.priority = max(matching.priority, need.priority)
                    actions.append({"action": "already_loaded", "slot_id": matching.slot_id})
                elif need.required:
                    actions.append({
                        "action": "preload_needed",
                        "slot_prefix": need.slot_prefix,
                        "priority": need.priority,
                    })

        logger.info(f"Stage intent: {context}/{stage} → {len(actions)} model actions")
        return {"context": context, "stage": stage, "actions": actions}

    # ------------------------------------------------------------------
    # Public API: Quality Tiers
    # ------------------------------------------------------------------

    def get_quality_tier(self) -> str:
        return self._quality_tier

    def get_tier_config(self) -> dict:
        return QUALITY_TIERS.get(self._quality_tier, QUALITY_TIERS[DEFAULT_TIER])

    def set_quality_tier(self, tier: str) -> Dict[str, Any]:
        """Change the quality tier. Adjusts Ollama keep_alive for loaded models."""
        if tier not in QUALITY_TIERS:
            return {"success": False, "error": f"Unknown tier: {tier}. Valid: {list(QUALITY_TIERS.keys())}"}

        old_tier = self._quality_tier
        self._quality_tier = tier
        self._save_quality_tier(tier)

        changes = [f"tier changed from {old_tier} to {tier}"]

        # Update idle timeout based on tier keep_alive
        tier_config = QUALITY_TIERS[tier]
        self._idle_timeout_s = tier_config["keep_alive_seconds"]
        changes.append(f"idle_timeout set to {self._idle_timeout_s}s")

        logger.info(f"Quality tier changed: {old_tier} → {tier}")
        return {"success": True, "tier": tier, "changes": changes, "config": tier_config}

    # ------------------------------------------------------------------
    # Public API: Status
    # ------------------------------------------------------------------

    def get_registry_snapshot(self) -> Dict[str, Any]:
        """Full state snapshot for the GPU status API/widget."""
        vram = self._get_vram_info()

        with self._lock:
            models = []
            for slot in self._registry.values():
                d = slot.to_dict()
                d["eviction_score"] = round(self._compute_eviction_score(slot), 3)
                models.append(d)

            # Sort by eviction score descending (most likely to be evicted first)
            models.sort(key=lambda m: m["eviction_score"], reverse=True)

            # Compute tracked vs actual VRAM
            tracked_vram = sum(
                s.vram_mb for s in self._registry.values()
                if s.state in (SlotState.LOADED, SlotState.LOADING)
            )

        # A failed query (no GPU, driver down) must not read as an empty card:
        # the numbers are null, and the pages say "unknown" instead of
        # "0.0 GB free".
        queried = bool(vram.get("success"))
        snapshot = {
            "vram": {
                "total_mb": vram.get("total_mb", 0) if queried else None,
                "used_mb": vram.get("used_mb", 0) if queried else None,
                "free_mb": vram.get("available_mb", 0) if queried else None,
                "gpu_name": vram.get("gpu_name", "Unknown") if queried else None,
                "utilization_percent": vram.get("utilization_percent", 0) if queried else None,
                "queried": queried,
            },
            "models": models,
            "tracked_vram_mb": tracked_vram,
            "untracked_vram_mb": max(0, vram.get("used_mb", 0) - tracked_vram),
            "quality_tier": self._quality_tier,
            "tier_config": QUALITY_TIERS.get(self._quality_tier, {}),
            "idle_timeout_s": self._idle_timeout_s,
            "eviction_grace_s": self._eviction_grace_s,
            "timestamp": utcnow().isoformat(),
        }
        return snapshot

    def on_exclusive_lock_released(self):
        """Called by gpu_resource_coordinator when video gen finishes.
        Re-syncs the registry so the status widget updates immediately."""
        logger.info("Exclusive lock released — syncing registry from hardware")
        self._sync_from_hardware()

    # ------------------------------------------------------------------
    # Internal: Eviction Engine
    # ------------------------------------------------------------------

    def _compute_eviction_score(self, slot: ModelSlot) -> float:
        """
        Weighted eviction score. Higher = more likely to be evicted.

        Components:
            40% — time since last use (normalized to 0-1 over 30 min)
            30% — inverse priority (lower priority → higher score)
            20% — inverse use frequency (less used → higher score)
            10% — VRAM size (bigger → slightly more likely to evict)
        """
        now = time.time()

        # Grace period: recently loaded models are immune
        if (now - slot.loaded_at) < self._eviction_grace_s:
            return -1.0  # Negative = immune

        # Time component: normalize to 30 min
        idle_s = now - slot.last_used if slot.last_used else now - slot.loaded_at
        time_score = min(idle_s / 1800.0, 1.0)

        # Priority component: invert
        priority_score = 1.0 - (slot.priority / 100.0)

        # Frequency component: normalize over max 100 uses
        freq_score = 1.0 - min(slot.use_count / 100.0, 1.0)

        # Size component: normalize over 16GB
        size_score = min(slot.vram_mb / 16384.0, 1.0)

        return (
            0.4 * time_score +
            0.3 * priority_score +
            0.2 * freq_score +
            0.1 * size_score
        )

    def _evict_until_free(self, needed_mb: int, exclude: List[str] = None) -> int:
        """Evict models until at least needed_mb is free. Returns MB freed (estimate)."""
        exclude = exclude or []
        freed = 0

        # Build eviction candidates sorted by score (highest first)
        candidates = [
            s for s in self._registry.values()
            if s.slot_id not in exclude
            and s.state == SlotState.LOADED
            and int(getattr(s, "in_use", 0) or 0) == 0
            and self._compute_eviction_score(s) >= 0  # Not in grace period
        ]
        candidates.sort(key=self._compute_eviction_score, reverse=True)

        for slot in candidates:
            if freed >= needed_mb:
                break
            logger.info(f"Evicting {slot.slot_id} ({slot.vram_mb}MB, score={self._compute_eviction_score(slot):.3f}) to free {needed_mb}MB")
            if self._unload_model(slot):
                freed += slot.vram_mb

        if freed < needed_mb:
            logger.warning(f"Could only free {freed}MB of {needed_mb}MB requested")
        return freed

    # Auxiliary in-process models: loaded on demand by non-render subsystems
    # (retrieval, ingest, voice), never what a render job is asking for, and each
    # one a module-global with no lifecycle of its own. Unloading them is always
    # safe for the caller that wants the card. Deliberately NOT the diffusers
    # pipeline: that IS what image callers want, and dropping it here would make
    # every still reload ~11GB and defeat keep_pipeline.
    _AUXILIARY_UNLOADS = (
        ("reranker", "backend.utils.reranker"),
        ("docling", "backend.utils.docling_loader"),
        ("faster-whisper", "backend.utils.faster_whisper_utils"),
    )

    def reclaim_auxiliary_models(self) -> int:
        """Unload in-process models no render job could want. Returns MB freed.

        Ollama and ComfyUI are separate processes reached over HTTP; models this
        process loaded itself answer to neither, and the orchestrator's own
        reclaim sits behind a fit check that has already refused the job by the
        time it would run. So the admission path in gpu_resource_policy calls
        this before it decides (F-RAG-10, second half).

        Takes the lock itself — callers outside this module must not reach for
        the private helpers with nothing held.
        """
        with self._lock:
            return self._reclaim_auxiliary_locked()

    def _reclaim_auxiliary_locked(self) -> int:
        """Auxiliary unloads only. Caller must hold ``self._lock``."""
        freed = 0
        for label, module_path in self._AUXILIARY_UNLOADS:
            try:
                mod = importlib.import_module(module_path)
                unload = getattr(mod, "unload", None)
                if unload is None:
                    continue
                result = unload()
                # reranker reports {unloaded, freed_mb, reason}; the others report a bool.
                if isinstance(result, dict):
                    if not result.get("unloaded"):
                        logger.info("Reclaim: %s kept (%s)", label, result.get("reason"))
                        continue
                    if result.get("reason") == "not loaded":
                        continue   # nothing of it in this process
                    mb = int(result.get("freed_mb") or 0)
                elif result:
                    # No self-measurement available; count nothing rather than
                    # inventing a number the fit re-probe would contradict.
                    mb = 0
                else:
                    continue
                freed += mb
                logger.info("Reclaim: %s released (~%sMB)", label, mb or "unmeasured")
            except ImportError:
                continue
            except Exception as e:  # noqa: BLE001
                logger.warning("Reclaim: %s unload failed: %s", label, e)
        if freed:
            self._registry.pop("rerank:cross_encoder", None)
        return freed

    def _reclaim_in_process_locked(self, needed_mb: int, keep_slots: Optional[List[str]] = None) -> int:
        """In-process unloads INCLUDING the render pipeline. Caller must hold the lock.

        Only for `_physical_reclaim_untracked`, where the orchestrator has already
        failed to free enough by every gentler means. The admission path uses
        `reclaim_auxiliary_models` instead, which leaves the pipeline alone.
        """
        freed = 0
        keep_slots = set(keep_slots or ())
        # Drop all LOADED/LOADING SD/video slots after physical unload, except the
        # booking being made and the one the asking job holds: unloading that
        # dropped the job's own budget from the ledger mid-job.
        for slot in list(self._registry.values()):
            if slot.slot_id in keep_slots:
                continue
            if slot.model_type in (ModelType.SD_PIPELINE, ModelType.VIDEO_PIPELINE):
                mb = slot.vram_mb or 0
                if self._unload_model(slot):
                    freed += mb
        # Always try full image generator unload (even if no registry slot)
        try:
            if self._unload_sd_pipeline():
                freed = max(freed, needed_mb // 2)  # best-effort accounting
        except Exception as e:
            logger.warning("physical reclaim SD unload: %s", e)
        # Auxiliary residents load themselves outside the registry, so a reclaim
        # cannot wait for the next sync to notice them.
        freed += self._reclaim_auxiliary_locked()
        return freed

    def _physical_reclaim_untracked(self, needed_mb: int, keep: Optional[List[str]] = None,
                                    keep_slots: Optional[List[str]] = None) -> int:
        """When registry eviction frees nothing, unload in-process image weights + Ollama.

        In a worker it also asks the backend to unload its auxiliary models
        (gpu_resource_policy.release_backend_auxiliary_models).

        ``keep``: Ollama models left loaded (the one being booked for).
        ``keep_slots``: registry slots left alone (the booking being made and
        the asking job's own session booking).
        Must be called while holding ``self._lock`` (request_model path).
        """
        logger.warning(
            "Physical reclaim: registry free insufficient (need %sMB); "
            "forcing in-process SD unload + Ollama eviction%s",
            needed_mb, f" (keeping {', '.join(keep)})" if keep else "",
        )
        freed = self._reclaim_in_process_locked(needed_mb, keep_slots=keep_slots)
        # The card's free memory counts this process's own allocator cache and
        # the backend's auxiliary models, and neither is reached above: an unload
        # empties the cache only when it had something to unload, and a worker's
        # reranker is not the one chat loaded in the backend.
        try:
            from backend.services.gpu_resource_policy import (
                empty_own_cuda_cache,
                release_backend_auxiliary_models,
            )
            empty_own_cuda_cache()
            freed += release_backend_auxiliary_models()
        except Exception as e:  # noqa: BLE001
            logger.warning("physical reclaim of other residents: %s", e)
        try:
            from backend.services.gpu_resource_policy import evict_ollama_models
            # Unlock briefly? Ollama is HTTP — ok under lock for short timeout
            if keep:
                evict_ollama_models(keep=keep)
            else:
                evict_ollama_models()
        except Exception as e:
            logger.warning("physical reclaim ollama: %s", e)
        return freed

    def _evict_all(self, exclude: List[str] = None):
        """Evict all loaded models except excluded ones."""
        exclude = exclude or []
        for slot in list(self._registry.values()):
            if slot.slot_id not in exclude and slot.state == SlotState.LOADED:
                self._unload_model(slot)

    # ------------------------------------------------------------------
    # Internal: Model Unloading
    # ------------------------------------------------------------------

    def _unload_model(self, slot: ModelSlot) -> bool:
        """Dispatch unload to the correct backend.

        Local models (Ollama / SD / video / whisper) get an in-process unload.
        Slots whose model_type isn't one we drive in-process — e.g. an
        external HTTP-driven plugin like audio_foundry that owns its own GPU
        lifecycle — are treated as registry-only: the orchestrator just stops
        tracking the slot. The plugin handles the real GPU release on its end.

        Slots with in_use > 0 are refused — yanking mid-inference nulls live
        pipeline components (Z-Image scheduler.step AttributeError).
        """
        if int(getattr(slot, "in_use", 0) or 0) > 0:
            logger.warning(
                f"Refusing unload of {slot.slot_id}: in_use={slot.in_use} "
                f"(active inference pin)"
            )
            return False

        original_state = slot.state
        slot.state = SlotState.UNLOADING
        success = False
        registry_only = False

        try:
            if slot.model_type in (ModelType.OLLAMA_LLM, ModelType.OLLAMA_EMBEDDING):
                success = self._unload_ollama_model(slot.slot_id)
            elif slot.model_type == ModelType.SD_PIPELINE:
                success = self._unload_sd_pipeline()
            elif slot.model_type == ModelType.VIDEO_PIPELINE:
                success = self._unload_video_pipeline()
            elif slot.model_type == ModelType.WHISPER:
                success = self._unload_whisper()
            elif slot.model_type == ModelType.RERANKER:
                success = self._unload_reranker()
            elif slot.model_type == ModelType.IMAGE_BATCH:
                success = self._unload_image_batch(slot)
            else:
                # External / plugin-driven slot — registry-only cleanup.
                registry_only = True
                success = True
        except Exception as e:
            logger.error(f"Error unloading {slot.slot_id}: {e}")

        if success:
            slot.state = SlotState.UNLOADED
            self._registry.pop(slot.slot_id, None)
            if registry_only:
                logger.info(f"Removed external slot {slot.slot_id} from registry (no in-process unload)")
            else:
                logger.info(f"Unloaded {slot.slot_id} (~{slot.vram_mb}MB freed)")
        else:
            # Revert to whatever state we found it in, not blindly to LOADED.
            slot.state = original_state
            if slot.model_type == ModelType.IMAGE_BATCH:
                # Expected while the batch runs; the booking is freed by its owner.
                logger.debug(f"Keeping {slot.slot_id}: its image batch is still running")
            else:
                logger.warning(f"Failed to unload {slot.slot_id}; reverted to {original_state.value}")

        return success

    def _unload_image_batch(self, slot: ModelSlot) -> bool:
        """Free what an ``image_batch:<id>`` booking still accounts for.

        The booking is the batch image generator's session slot: the weights
        behind it are the diffusers pipeline (``sd:pipeline``), which the
        generator keeps resident between images. A running batch keeps its
        booking (nothing can be freed under it). A finished batch's booking is
        stale: the generator releases the idle pipeline and the slot is dropped
        from the registry, so a video render queued right after a keyframe
        batch gets the card instead of loading against 10 GB of leftover
        weights (2026-09-12: Wan 14B came up with ~1 GB usable, 9.6 GB
        offloaded to CPU).
        """
        batch_id = slot.slot_id.split(":", 1)[1] if ":" in slot.slot_id else ""
        try:
            from backend.services import batch_image_generator as _big
            generator = _big._batch_generator_instance
        except Exception as e:  # noqa: BLE001
            logger.debug("image batch generator unavailable for %s: %s", slot.slot_id, e)
            generator = None
        if generator is None:
            # Bookings live in this process's registry; with no generator here
            # nothing is running behind this one.
            return True
        try:
            return bool(generator.release_batch_vram(batch_id))
        except Exception as e:  # noqa: BLE001
            logger.warning("release_batch_vram(%s) failed: %s", batch_id, e)
            return False

    def _unload_ollama_model(self, slot_id: str) -> bool:
        """Unload an Ollama model by setting keep_alive=0."""
        try:
            from backend.utils.ollama_resource_manager import get_ollama_base_url
            base_url = get_ollama_base_url()

            # Extract model name from slot_id (e.g. "ollama:llama3" → "llama3")
            model_name = slot_id.split(":", 1)[1] if ":" in slot_id else slot_id

            resp = requests.post(
                f"{base_url}/api/generate",
                json={"model": model_name, "prompt": "", "keep_alive": 0, "options": {"num_ctx": 1}},
                timeout=15,
            )
            return resp.status_code == 200
        except Exception as e:
            logger.error(f"Failed to unload Ollama model {slot_id}: {e}")
            return False

    def _unload_sd_pipeline(self) -> bool:
        """Unload the offline image pipeline via full teardown (accelerate hooks too).

        Returns False when generation holds the lock (refuse mid-denoise yank).
        """
        try:
            from backend.services.offline_image_generator import get_image_generator
            gen = get_image_generator()
            if hasattr(gen, "_unload_pipeline"):
                # wait=False: never null scheduler under a live __call__
                return bool(gen._unload_pipeline(wait=False))
            # Fallback shallow path if API missing
            if getattr(gen, "_pipeline", None) is not None:
                import torch
                gen._pipeline.to("cpu")
                del gen._pipeline
                gen._pipeline = None
                gen._current_model = None
                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                    torch.cuda.synchronize()
            return True
        except Exception as e:
            logger.error(f"Failed to unload SD pipeline: {e}")
            return False

    def _unload_video_pipeline(self) -> bool:
        """Unload video generation pipeline. Delegates to force_clear_gpu_memory."""
        try:
            from backend.services.offline_video_generator import force_clear_gpu_memory
            force_clear_gpu_memory()
            return True
        except Exception as e:
            logger.error(f"Failed to unload video pipeline: {e}")
            return False

    def _unload_whisper(self) -> bool:
        """Release faster-whisper if it is resident in this process.

        This used to `return True` on the grounds that "whisper.cpp is a
        subprocess, not in-process GPU memory". That is still true of the
        transcription CLI in voice_api, but backend/utils/faster_whisper_utils
        loads a CTranslate2 model in-process with device="auto" — which resolves
        to CUDA — from the voice:stream_end SocketIO handler. So the one function
        whose job was to free this was reporting a successful free of memory it
        had never touched.
        """
        try:
            from backend.utils import faster_whisper_utils as _fw
            _fw.unload()
            return True
        except ImportError:
            return True   # not installed: nothing resident, nothing to free
        except Exception as e:  # noqa: BLE001
            logger.error(f"Failed to unload faster-whisper: {e}")
            return False

    def _unload_reranker(self) -> bool:
        """Release the retrieval cross-encoder. Refused while a rerank is in flight."""
        try:
            from backend.utils.reranker import unload as _rerank_unload
            info = _rerank_unload()
            if not info.get("unloaded"):
                logger.info("Reranker unload refused: %s", info.get("reason"))
            return bool(info.get("unloaded"))
        except Exception as e:
            logger.error(f"Failed to unload reranker: {e}")
            return False

    # ------------------------------------------------------------------
    # Internal: Hardware Sync
    # ------------------------------------------------------------------

    def _sync_from_hardware(self):
        """Rebuild registry from actual GPU state (Ollama + in-process models)."""
        with self._lock:
            discovered = {}
            now = time.time()

            # 1. Sync Ollama models
            try:
                from backend.utils.ollama_resource_manager import get_ollama_base_url
                base_url = get_ollama_base_url()
                resp = requests.get(f"{base_url}/api/ps", timeout=3)
                if resp.status_code == 200:
                    for m in resp.json().get("models", []):
                        name = m.get("name", "")
                        vram_mb = ollama_vram_mb(m)

                        # Determine if it's an embedding or LLM
                        is_embed = any(kw in name.lower() for kw in ("embed", "retrieval", "minilm"))
                        model_type = ModelType.OLLAMA_EMBEDDING if is_embed else ModelType.OLLAMA_LLM
                        prefix = "ollama:" + name

                        # Ollama pushes `expires_at` forward on every request, because
                        # clients re-send keep_alive per call. That makes it the one
                        # reliable signal that a model reached over plain HTTP is being
                        # used -- this orchestrator never sees those calls, so without it
                        # `last_used` stayed frozen at the moment of discovery and a model
                        # in continuous use looked idle. During a long ingest that meant
                        # evicting the embedding model out from under the run roughly
                        # every idle-timeout, then paying to reload gigabytes on the next
                        # chunk. Watching the expiry fixes it for every direct-HTTP
                        # consumer at once, and still lets a genuinely idle model be
                        # reclaimed -- which a pin held across a batch would not.
                        expires_at = m.get("expires_at")

                        # Preserve existing slot data if we already track it
                        existing = self._registry.get(prefix)
                        if existing:
                            existing.vram_mb = vram_mb
                            existing.state = SlotState.LOADED
                            if expires_at and self._ollama_expiry.get(prefix) != expires_at:
                                existing.last_used = now
                            discovered[prefix] = existing
                        else:
                            discovered[prefix] = ModelSlot(
                                slot_id=prefix,
                                model_type=model_type,
                                vram_mb=vram_mb,
                                loaded_at=now,
                                last_used=now,
                                priority=70 if model_type == ModelType.OLLAMA_LLM else 50,
                                state=SlotState.LOADED,
                            )
                        if expires_at:
                            self._ollama_expiry[prefix] = expires_at
            except Exception as e:
                logger.debug(f"Ollama sync failed (non-critical): {e}")

            # 2. Sync SD pipeline
            try:
                from backend.services.offline_image_generator import _generator_instance
                if _generator_instance is not None and hasattr(_generator_instance, '_pipeline') and _generator_instance._pipeline is not None:
                    # The generator pins its slot as "sd:pipeline"; keep that id
                    # when it exists so begin_use()/end_use() keep working.
                    prefix = "sd:pipeline" if "sd:pipeline" in self._registry else f"sd:{_generator_instance._current_model or 'pipeline'}"
                    existing = self._registry.get(prefix)
                    if existing:
                        existing.state = SlotState.LOADED
                        discovered[prefix] = existing
                    else:
                        discovered[prefix] = ModelSlot(
                            slot_id=prefix,
                            model_type=ModelType.SD_PIPELINE,
                            vram_mb=3500,
                            loaded_at=now,
                            last_used=now,
                            priority=60,
                            state=SlotState.LOADED,
                        )
            except Exception as e:
                logger.debug(f"SD pipeline sync failed (non-critical): {e}")

            # 3. Sync the retrieval cross-encoder. It loads itself on the first RAG
            # query without asking anyone, so the probe is the only thing that can
            # discover it; before this existed it held ~2.4GB untracked and every
            # image batch behind it was refused (F-RAG-10). Low priority and cheap
            # to reload (~1.1s), so idle eviction is free to take it.
            try:
                from backend.utils import reranker as _reranker
                rr = _reranker.status()
                if rr.get("loaded") and rr.get("device") == "cuda":
                    prefix = "rerank:cross_encoder"
                    existing = self._registry.get(prefix)
                    if existing:
                        existing.vram_mb = rr.get("vram_mb") or existing.vram_mb
                        existing.state = SlotState.LOADED
                        existing.in_use = int(rr.get("in_use") or 0)
                        discovered[prefix] = existing
                    else:
                        discovered[prefix] = ModelSlot(
                            slot_id=prefix,
                            model_type=ModelType.RERANKER,
                            vram_mb=rr.get("vram_mb") or 1350,
                            loaded_at=now,
                            last_used=now,
                            priority=30,
                            state=SlotState.LOADED,
                            in_use=int(rr.get("in_use") or 0),
                        )
            except Exception as e:
                logger.debug(f"Reranker sync failed (non-critical): {e}")

            # Merge, never replace: hardware can only tell us about Ollama and the
            # resident SD pipeline. Session bookings (video_render:*, image_batch:*),
            # pinned slots and slots still loading are invisible to the probe and
            # are released by their owners (drop_booking / end_use / force_evict)
            # or by idle eviction — dropping them here made hard_fit blind to every
            # concurrent caller within 30 s of admission.
            for slot_id, slot in self._registry.items():
                if slot_id in discovered:
                    continue
                keep = (
                    int(getattr(slot, "in_use", 0) or 0) > 0
                    or slot.state == SlotState.LOADING
                    or slot.model_type not in (ModelType.OLLAMA_LLM, ModelType.OLLAMA_EMBEDDING,
                                               ModelType.SD_PIPELINE, ModelType.RERANKER)
                    or (now - float(slot.loaded_at or 0)) < self.SYNC_GRACE_SECONDS
                )
                if keep:
                    discovered[slot_id] = slot
            self._registry = discovered

        logger.debug(f"Hardware sync complete: {len(self._registry)} models tracked")

    # ------------------------------------------------------------------
    # Internal: Background Thread
    # ------------------------------------------------------------------

    def _background_loop(self):
        """Periodic sync + idle eviction, and Keep ready in the server process."""
        # Celery workers build their own orchestrator; one process loading the
        # chat model is enough.
        keeps_ready = os.environ.get("CELERY_WORKER_MODE", "false").lower() != "true"
        while not self._stop_event.is_set():
            try:
                self._sync_from_hardware()
                self._evict_idle_models()
                if keeps_ready:
                    from backend.services.chat_keep_ready import keep_ready_pass
                    keep_ready_pass()
                self._emit_status_if_subscribers()
            except Exception as e:
                logger.error(f"Background loop error: {e}")

            self._wait_until_next_sync(keeps_ready)

    def _wait_until_next_sync(self, in_server: bool):
        """Sleep until the next sync, pushing live GPU figures while work runs.

        Only the server process holds the Socket.IO clients, so a Celery
        worker's orchestrator just sleeps.
        """
        deadline = time.monotonic() + self._sync_interval_s
        while not self._stop_event.is_set():
            left = deadline - time.monotonic()
            if left <= 0:
                return
            if not in_server:
                self._stop_event.wait(left)
                return
            # Checked every step, so work that starts mid-interval is seen at once.
            if self._stop_event.wait(min(left, self._live_interval_s)):
                return
            if self._work_in_flight() and self._gpu_card_watched():
                self._emit_status_if_subscribers()

    def _work_in_flight(self) -> bool:
        """A render or batch holds a session booking, or a model is pinned mid-inference."""
        with self._lock:
            return any(
                s.model_type == ModelType.IMAGE_BATCH
                or "video_render" in s.slot_id.lower()
                or int(getattr(s, "in_use", 0) or 0) > 0
                for s in self._registry.values()
            )

    @staticmethod
    def _gpu_card_watched() -> bool:
        try:
            from backend.socketio_instance import socketio
            return any(True for _ in socketio.server.manager.get_participants("/", "gpu_status"))
        except Exception:
            return False

    @staticmethod
    def _cpu_ram_pressure() -> bool:
        """True when system RAM is under pressure (CPU-only hosts). Best-effort via psutil."""
        try:
            import psutil
            import os as _os
            return psutil.virtual_memory().percent >= float(
                _os.environ.get("GUAARDVARK_RAG_MAX_RAM_PCT", "92")
            )
        except Exception:
            return False

    def _evict_idle_models(self):
        """Evict models idle longer than the timeout.

        On CPU-only hosts, embedding models are NOT idle-evicted — reloading a CPU-resident
        model from disk every cycle is pure waste (there is no VRAM to reclaim). They are only
        evicted under real system-RAM pressure. On GPU hosts, behavior is unchanged.
        """
        now = time.time()
        try:
            from backend.services.gpu_resource_coordinator import has_gpu
            gpu_present = has_gpu()
        except Exception:
            gpu_present = True  # detection failure → preserve prior (GPU) behavior
        from backend.services import chat_keep_ready
        kept = chat_keep_ready.active_chat_model() if chat_keep_ready.keep_ready_on() else None
        with self._lock:
            for slot in list(self._registry.values()):
                if slot.state != SlotState.LOADED:
                    continue
                # Keep ready: the chat model leaves only for work that needs the card.
                if kept and slot.slot_id.startswith("ollama:") and chat_keep_ready.same_model(slot.slot_id[7:], kept):
                    continue
                # Active inference pin — never idle-evict mid-denoise / mid-batch.
                if int(getattr(slot, "in_use", 0) or 0) > 0:
                    continue
                # Session bookings are owner-released; retrying every cycle only logs.
                if slot.model_type == ModelType.IMAGE_BATCH:
                    continue
                # CPU-only embedding-churn guard.
                if (not gpu_present
                        and slot.model_type == ModelType.OLLAMA_EMBEDDING
                        and not self._cpu_ram_pressure()):
                    continue
                idle_s = now - slot.last_used
                timeout_s = slot.idle_timeout_s or self._idle_timeout_s
                if idle_s > timeout_s:
                    # Don't evict high-priority models that are recently used frequently
                    if slot.priority >= 90 and slot.use_count > 10:
                        continue
                    logger.info(f"Idle eviction: {slot.slot_id} (idle {idle_s:.0f}s > timeout {timeout_s}s)")
                    self._unload_model(slot)

    def _emit_status_if_subscribers(self):
        """Emit gpu:status to Socket.IO room if anyone is subscribed."""
        try:
            from backend.socketio_instance import socketio
            # Only emit if there are clients in the gpu_status room
            snapshot = self.get_registry_snapshot()
            socketio.emit("gpu:status", snapshot, room="gpu_status")
        except Exception:
            pass  # Socket.IO not available or no subscribers — silent

    # ------------------------------------------------------------------
    # Internal: Helpers
    # ------------------------------------------------------------------

    def _get_vram_info(self) -> dict:
        """Get current VRAM status via the existing coordinator."""
        try:
            from backend.services.gpu_resource_coordinator import get_gpu_coordinator
            return get_gpu_coordinator().get_available_vram()
        except Exception as e:
            logger.debug(f"VRAM query failed: {e}")
            return {"success": False, "available_mb": 0, "total_mb": 0, "used_mb": 0}

    def _infer_model_type(self, slot_id: str) -> ModelType:
        """Infer ModelType from slot_id prefix convention.
        Accepts both the in-process "video:" convention and the job-gate
        "video_render:" / "VIDEO_RENDER:" slots used by gpu_session callers
        (music-video, production, editor renders, etc.). These are all heavy
        GPU video work that should be tracked as VIDEO_PIPELINE for eviction
        and accounting.
        """
        lower = slot_id.lower()
        if lower.startswith("sd:"):
            return ModelType.SD_PIPELINE
        elif lower.startswith("video:") or "video_render" in lower:
            return ModelType.VIDEO_PIPELINE
        elif lower.startswith("whisper:"):
            return ModelType.WHISPER
        elif lower.startswith("rerank:"):
            return ModelType.RERANKER
        elif lower.startswith("image_batch"):
            return ModelType.IMAGE_BATCH
        elif lower.startswith("audio_foundry:"):
            return ModelType.EXTERNAL_PLUGIN
        elif lower.startswith("ollama:"):
            name = slot_id.split(":", 1)[1] if ":" in slot_id else ""
            if any(kw in name.lower() for kw in ("embed", "retrieval", "minilm")):
                return ModelType.OLLAMA_EMBEDDING
            return ModelType.OLLAMA_LLM
        return ModelType.OLLAMA_LLM  # Default

    def _normalize_route(self, route: str) -> str:
        """Strip parameterized segments from routes for intent matching."""
        # /chat/abc123 → /chat, /projects/xyz → /projects
        parts = route.strip("/").split("/")
        if len(parts) >= 2:
            # Check if second part looks like an ID (contains digits or is very long)
            second = parts[1]
            if any(c.isdigit() for c in second) or len(second) > 20:
                return f"/{parts[0]}"
        return f"/{parts[0]}" if parts and parts[0] else "/"

    def _find_matching_slot(self, prefix: str) -> Optional[ModelSlot]:
        """Find a loaded slot that matches a prefix pattern."""
        for slot in self._registry.values():
            if slot.slot_id.startswith(prefix.split(":")[0] + ":"):
                if slot.state == SlotState.LOADED:
                    return slot
        return None

    def _load_quality_tier(self) -> str:
        """Load quality tier from DB setting or env var."""
        try:
            from backend.utils.settings_utils import get_setting
            tier = get_setting("gpu_quality_tier", default=None)
            if tier and tier in QUALITY_TIERS:
                return tier
        except Exception:
            pass
        return os.environ.get("GUAARDVARK_GPU_QUALITY_TIER", DEFAULT_TIER)

    def _save_quality_tier(self, tier: str):
        """Persist quality tier to DB."""
        try:
            from backend.utils.settings_utils import save_setting
            save_setting("gpu_quality_tier", tier)
        except Exception as e:
            logger.debug(f"Could not persist quality tier: {e}")

    def shutdown(self):
        """Stop the background thread."""
        self._stop_event.set()
        if self._bg_thread.is_alive():
            self._bg_thread.join(timeout=5)
        logger.info("GPU Memory Orchestrator shut down")


# ---------------------------------------------------------------------------
# Module-level singleton accessor
# ---------------------------------------------------------------------------

_orchestrator_instance: Optional[GPUMemoryOrchestrator] = None


def get_orchestrator() -> GPUMemoryOrchestrator:
    """Get the global GPU Memory Orchestrator instance."""
    global _orchestrator_instance
    if _orchestrator_instance is None:
        _orchestrator_instance = GPUMemoryOrchestrator()
    return _orchestrator_instance


def get_orchestrator_if_created() -> Optional[GPUMemoryOrchestrator]:
    """The instance if one exists, else None — never constructs one.

    Constructing the orchestrator starts a background sync thread. A caller that
    only wants to *free* memory has no business starting one: if none exists,
    nothing is tracked and there is nothing here to release.
    """
    return _orchestrator_instance
