"""GpuResourcePolicy — one front door composing the existing GPU-coordination layers.

Design: docs/local-workspace-only/GPU_RESOURCE_POLICY_DESIGN.md

The repo grew FOUR decoupled GPU-coordination layers — JobOperationGate (exclusivity),
GPUMemoryOrchestrator (VRAM-MB budget), GPUResourceCoordinator (cross-process file lock),
GlobalLoadGate (RAM admission) — plus scattered ad-hoc VRAM-reclaim hacks (ComfyUI /free,
4 copies of Ollama keep_alive=0 eviction). Because the gate does no VRAM math and the
orchestrator isn't called by jobs, a gate holder eats ~14GB the orchestrator never debits
and both can believe they own the 16GB card.

This module does NOT replace those layers — it COMPOSES them so exclusivity and VRAM
reclaim/budget become ONE operation. It is strictly ADDITIVE: existing
``gate.gpu_exclusive`` callers keep working untouched; new/critical paths opt into
``gpu_session(...)``. The VRAM-budget debit is an OPT-IN param (off by default) so adopting
this in one caller never changes another's behavior.

Invariants preserved (see design doc): the gate's 8s release cooldown + fail-fast
``GpuBusyError`` (we delegate straight to ``gpu_exclusive``), the lock-ordering rule, and
the ``plugin_runner`` CUDA-fork sidecar (this module spawns no processes). Reclaim runs
only AFTER the slot is claimed — we never evict on behalf of a job that lost the slot.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

log = logging.getLogger(__name__)

from backend.config import COMFYUI_URL


def compositor_vram_reserve_mb() -> int:
    """VRAM held back for the desktop compositor on fit checks (opt-in per caller).

    2026-08-04 client box 2048² incident: gnome-shell/Xwayland hold ~600-800MB of the
    card; admitting jobs against raw totals starves the compositor and kills the
    Wayland session. OPT-IN by call site (default reserve stays 0) because the
    video path legitimately admits near-full-card estimates (LTX/Cog ~16000MB on
    16376MB) and ComfyUI already self-guards via --reserve-vram.
    """
    try:
        return max(0, int(os.environ.get("GUAARDVARK_COMPOSITOR_VRAM_RESERVE_MB", "800")))
    except ValueError:
        return 800


# --- Canonical VRAM reclaim (consolidates the scattered ad-hoc hacks) ---------

def free_comfyui_vram(*, timeout: float = 15.0) -> bool:
    """Unload ComfyUI's resident models (POST /free). Best-effort; never raises.

    Canonical home for the FLUX→i2v eviction the i2v custom nodes need — they move
    models onto CUDA without asking ComfyUI to evict first, so a ~10GB FLUX stays
    resident and the animator OOMs. Was inlined in music_video_tasks; centralized so
    every image→video handoff can reuse the one implementation. Returns True on a
    successful POST, False if ComfyUI was unreachable (non-fatal either way).
    """
    import requests
    try:
        requests.post(
            f"{COMFYUI_URL}/free",
            json={"unload_models": True, "free_memory": True},
            timeout=timeout,
        )
        log.info("comfyui VRAM freed")
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("comfyui /free failed (non-fatal): %s", e)
        return False


def evict_ollama_models(keep=None) -> bool:
    """Evict Ollama's resident models so a render gets the card. Best-effort.

    Delegates to the proven ``GPUResourceCoordinator.unload_ollama_models`` (keep_alive=0
    with num_ctx=1 to avoid a large KV-cache alloc during unload) — one canonical call
    meant to converge the 4 ad-hoc copies (bark / unified_chat_engine / coordinator /
    orchestrator). ``keep``: model names left loaded. Never raises.
    """
    try:
        from backend.services.gpu_resource_coordinator import unload_ollama_models as _unload
        if keep:
            _unload(keep=keep)
        else:
            _unload()
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("ollama eviction failed (non-fatal): %s", e)
        return False


_AUDIO_FOUNDRY_URL = "http://127.0.0.1:8206"
_UPSCALING_URL = "http://127.0.0.1:8202"


def evict_audio_foundry_backends() -> list:
    """Ask the Audio Foundry sidecar to unload every backend it holds. Never raises.

    Its voice, effects and music models are never what a render is asking for,
    and the sidecar owns their CUDA memory: the orchestrator only tracks its
    slots, and a backend restart forgets even that while the model stays on the
    card (an idle 3.9GB voice model once held an image batch at "need ~12024MB,
    only 11960MB usable"). The sidecar's /evict refuses a backend that is
    generating, so a live request is never cut off. Returns the intents it
    reported unloaded.
    """
    try:
        import requests

        try:
            from backend.api.audio_foundry_api import AUDIO_FOUNDRY_URL as base
        except Exception:  # noqa: BLE001
            base = _AUDIO_FOUNDRY_URL
        try:
            status = requests.get(f"{base}/status", timeout=(1.0, 5.0)).json()
        except requests.RequestException:
            return []  # sidecar not running
        unloaded = []
        for intent, info in (status.get("backends") or {}).items():
            if not (info or {}).get("loaded"):
                continue
            try:
                resp = requests.post(f"{base}/evict/{intent}", timeout=(1.0, 30.0))
                if resp.ok and resp.json().get("unloaded"):
                    unloaded.append(intent)
            except (requests.RequestException, ValueError) as e:
                log.warning("audio_foundry evict %s failed (non-fatal): %s", intent, e)
        if unloaded:
            # WARNING, as for the upscaler: backend.log keeps WARNING and up
            # unless BACKEND_LOG_LEVEL lowers it.
            log.warning("Reclaim: audio_foundry unloaded %s to make room on the GPU", ", ".join(unloaded))
        return unloaded
    except Exception as e:  # noqa: BLE001
        log.warning("audio_foundry eviction failed (non-fatal): %s", e)
        return []


def evict_upscaler_model(keep: Optional[str] = None) -> Optional[str]:
    """Ask the upscaling service to unload its model. Never raises.

    The service holds its model and CUDA context in its own process, where no
    other reclaim reaches: a single image left its whole peak on the card (2140
    MiB with 4x-UltraSharp at 1024x1024, measured 2026-10-12). Its /evict
    refuses while a job runs or waits, so a live upscale is never cut off.
    ``keep`` names the model an upscale about to run will use; that one stays.
    Returns the model unloaded, or None.
    """
    try:
        import requests

        from backend.utils.sidecar_guard import read_internal_token

        try:
            from backend.api.upscaling_api import UPSCALING_URL as base
        except Exception:  # noqa: BLE001
            base = _UPSCALING_URL
        token = read_internal_token("upscaling")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            status = requests.get(f"{base}/status", headers=headers, timeout=(1.0, 5.0)).json()
        except (requests.RequestException, ValueError):
            return None  # service not running
        loaded = status.get("model_loaded")
        if not loaded or (keep and loaded == keep) or status.get("busy"):
            return None
        resp = requests.post(f"{base}/evict", headers=headers, timeout=(1.0, 30.0))
        if resp.ok and resp.json().get("unloaded"):
            # WARNING, not INFO: backend.log keeps WARNING and up unless
            # BACKEND_LOG_LEVEL lowers it, and unloading another service's
            # model is the line someone looks for when an upscale reloads.
            log.warning("Reclaim: upscaler unloaded %s to make room on the GPU", loaded)
            return loaded
        return None
    except Exception as e:  # noqa: BLE001
        log.warning("upscaler eviction failed (non-fatal): %s", e)
        return None


def reclaim_in_process_vram(needed_mb: int = 0) -> int:
    """Release CUDA memory this process is holding. Returns MB freed. Never raises.

    The third resident. ``evict_ollama_models`` and ``free_comfyui_vram`` both talk
    to *other* processes over HTTP; models this backend loaded into its own CUDA
    context — a resident diffusers pipeline, the retrieval cross-encoder — answer to
    neither. Before this existed the admission path could ask two of the three
    residents to leave and then refuse the job because of the third: a 1.1GB
    cross-encoder against ~1.4GB of slack refused image batches by ~130MB, and the
    orchestrator's own reclaim (which does know how to unload it) sits behind the
    fit check that had already raised.
    """
    try:
        from backend.services.gpu_memory_orchestrator import get_orchestrator_if_created
        orch = get_orchestrator_if_created()
        if orch is not None:
            return int(orch.reclaim_auxiliary_models() or 0)
        # No orchestrator in this process. These models load themselves without
        # asking one, so they can be resident even here; release them directly
        # rather than starting a sync thread to ask about them.
        freed = 0
        for module_path in (
            "backend.utils.reranker",
            "backend.utils.docling_loader",
            "backend.utils.faster_whisper_utils",
        ):
            try:
                import importlib
                unload = getattr(importlib.import_module(module_path), "unload", None)
                if unload is None:
                    continue
                result = unload()
                if isinstance(result, dict):
                    freed += int(result.get("freed_mb") or 0)
            except ImportError:
                continue
            except Exception as e:  # noqa: BLE001
                log.warning("in-process reclaim of %s failed: %s", module_path, e)
        return freed
    except Exception as e:  # noqa: BLE001
        log.warning("in-process GPU reclaim failed (non-fatal): %s", e)
        return 0


def empty_own_cuda_cache() -> bool:
    """Hand this process's cached but unused CUDA blocks back to the driver. Never raises.

    Fit checks read free memory for the whole card, so blocks PyTorch's caching
    allocator keeps for this process count as taken even though its own next
    load would reuse them. Only a process that has already started CUDA is
    touched; this never imports torch or creates a context. True when the cache
    was emptied.
    """
    torch = sys.modules.get("torch")
    if torch is None:
        return False
    try:
        if not torch.cuda.is_initialized():
            return False
        import gc
        gc.collect()
        torch.cuda.empty_cache()
        return True
    except Exception as e:  # noqa: BLE001
        log.debug("empty_cache failed (non-fatal): %s", e)
        return False


BACKEND_AUX_RELEASE_PATH = "/api/gpu/memory/release-auxiliary"


def release_backend_auxiliary_models() -> int:
    """Ask the backend to unload its auxiliary GPU models. Returns the MB it gave back. Never raises.

    The retrieval cross-encoder, docling and faster-whisper load themselves in
    whichever process uses them, and for chat and search that is the backend.
    A worker's in-process reclaim reaches only its own copies, so without this a
    cross-encoder a chat query put on the card (~1.3 GB in fp16) stays there
    while a render in the worker is refused for want of a few hundred MB. Only
    a Celery worker asks; the backend reclaims its own memory in-process.
    """
    if os.environ.get("CELERY_WORKER_MODE", "").strip().lower() != "true":
        return 0
    try:
        from backend.utils.backend_http import request_json

        resp = request_json(
            "POST", BACKEND_AUX_RELEASE_PATH, payload={},
            connect_timeout=2.0, read_timeout=30.0, own_backend=True,
        )
        data = resp.data if isinstance(resp.data, dict) else {}
        freed = max(0, int(data.get("freed_mb") or 0))
        log.info("Reclaim: backend gave back ~%sMB of auxiliary models and cache", freed)
        return freed
    except Exception as e:  # noqa: BLE001
        log.warning("backend auxiliary-model release failed (non-fatal): %s", e)
        return 0


def release_auxiliary_models_here() -> int:
    """Unload this process's auxiliary GPU models, empty its CUDA cache, and
    return the MB it gave back. Never raises.

    What the backend does when a worker asks (``release_backend_auxiliary_models``).
    The figure is measured from this process's reserved CUDA memory before and
    after when CUDA runs here, otherwise it is what the unloads reported. A
    model in the middle of a call is left loaded by its own unload.
    """
    torch = sys.modules.get("torch")

    def _reserved_mb() -> Optional[int]:
        try:
            if torch is not None and torch.cuda.is_initialized():
                return int(torch.cuda.memory_reserved() // (1024 * 1024))
        except Exception:  # noqa: BLE001
            pass
        return None

    before = _reserved_mb()
    reported = reclaim_in_process_vram()
    empty_own_cuda_cache()
    after = _reserved_mb()
    if before is not None and after is not None:
        return max(0, before - after)
    return max(0, int(reported or 0))


_RECLAIM_POLL_S = 0.5
_RECLAIM_POLLS = 34  # with the 3 s settle: up to 20 s for a freed model to leave the card
_REEVICT_EVERY = 4   # polls between checks for an Ollama model that loaded while a job waits


def _ollama_has_loaded_model() -> bool:
    """True when Ollama reports a loaded model. False when it is empty, down or slow."""
    try:
        import requests
        from backend.config import OLLAMA_BASE_URL
        r = requests.get(f"{OLLAMA_BASE_URL}/api/ps", timeout=2)
        return bool(r.ok and r.json().get("models"))
    except Exception:  # noqa: BLE001 — a probe; the fit check decides
        return False


def gpu_holder_now() -> Optional[str]:
    """The job holding the GPU exclusively right now ("video_render:VideoBatch_x"),
    or None. Reads the in-process job gate, then the cross-process lease file,
    the two places a render or training run claims the card. Never raises."""
    try:
        from backend.services.job_operation_gate import get_gate
        held = get_gate().snapshot().get("gpu_holder")
        if held:
            return f"{held.get('kind')}:{held.get('native_id')}"
    except Exception as e:  # noqa: BLE001
        log.debug("gpu holder: gate unreadable (%s)", e)
    try:
        from backend.services.gpu_resource_coordinator import get_gpu_coordinator
        coord = get_gpu_coordinator()
        if coord.lock_held():
            info = coord.get_gpu_status().get("lock_info") or {}
            return str(info.get("owner") or "another job")
    except Exception as e:  # noqa: BLE001
        log.debug("gpu holder: lease unreadable (%s)", e)
    return None


def vram_holders_text(*, limit: int = 6) -> str:
    """Processes holding VRAM right now, largest first, as one readable line.

    A refusal that says only "another model/render may be resident" cannot be
    acted on; the desktop, a screen recorder's encoder and stray sidecars are
    as likely as a model. Never raises — diagnostics must not fail a render.
    """
    try:
        import subprocess
        out = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        rows = []
        for line in (out.stdout or "").splitlines():
            parts = [c.strip() for c in line.split(",")]
            if len(parts) != 3:
                continue
            rows.append((int(parts[2] or 0), os.path.basename(parts[1]), parts[0]))
        if not rows:
            return "no compute processes listed"
        rows.sort(reverse=True)
        return ", ".join(f"{name}[{pid}] {mb}MB" for mb, name, pid in rows[:limit])
    except Exception:  # noqa: BLE001
        return "unavailable"


def _wait_until_fits(vram_estimate_mb: int, reserve_mb: int, op_id: str,
                     evict_ollama: bool = False) -> None:
    """ComfyUI answers /free before the memory is actually back. After the
    fixed settle, poll the fit up to _RECLAIM_POLLS times instead of trusting
    the settle alone: a 12 GB FLUX unload took longer than 3 s, so a chat edit
    that followed an identity render was refused with "try again shortly"
    every time. Returns as soon as the job fits; the caller re-checks anyway.

    With ``evict_ollama``, a model Ollama loads during the wait is evicted
    again, and only then: a Celery worker's first task builds the app, and its
    start-up asks Ollama for an embedding model inside this very window."""
    time.sleep(_RECLAIM_SETTLE_S)
    for poll in range(_RECLAIM_POLLS):
        try:
            if fit_verdict(vram_estimate_mb, reserve_mb=reserve_mb).ok:
                return
        except Exception:  # noqa: BLE001 — the real check follows
            return
        if evict_ollama and poll % _REEVICT_EVERY == _REEVICT_EVERY - 1 and _ollama_has_loaded_model():
            evict_ollama_models()
        time.sleep(_RECLAIM_POLL_S)
    waited = _RECLAIM_SETTLE_S + _RECLAIM_POLLS * _RECLAIM_POLL_S
    fit = None
    try:
        fit = fit_verdict(vram_estimate_mb, reserve_mb=reserve_mb)
    except Exception:  # noqa: BLE001 — diagnostics only
        pass
    log.warning(
        "gpu_session(%s): freed VRAM did not settle within %.0fs — need %sMB, "
        "free %sMB. Holding the card: %s",
        op_id, waited,
        getattr(fit, "need_mb", vram_estimate_mb), getattr(fit, "free_mb", "?"),
        vram_holders_text(),
    )


def reclaim_gpu(
    *,
    evict_ollama: bool = False,
    free_comfyui: bool = False,
    in_process: bool = False,
    needed_mb: int = 0,
    upscale_model: Optional[str] = None,
) -> None:
    """Run the requested VRAM reclaims before a render uses the card. Best-effort.

    ``upscale_model`` is the model an upscale about to run will use; the
    upscaling service keeps it loaded."""
    if evict_ollama:
        evict_ollama_models()
    if free_comfyui:
        free_comfyui_vram()
    if in_process:
        evict_audio_foundry_backends()
        evict_upscaler_model(keep=upscale_model)
        reclaim_in_process_vram(needed_mb)
        release_backend_auxiliary_models()


# --- Image pipeline kept loaded between batches ------------------------------

def kept_image_pipeline_marker() -> Path:
    """Where the backend records an image pipeline it is keeping loaded after a
    batch (Settings → Generation), so GPU jobs in other processes can ask for the
    memory back. It exists only while a pipeline is being kept."""
    return Path(__file__).resolve().parents[2] / "pids" / "image_pipeline_kept.json"


def _pid_alive(pid: int) -> bool:
    from backend.utils.proc_alive import pid_alive

    return pid_alive(pid)


def release_kept_image_pipeline(image_model: Optional[str] = None) -> bool:
    """Unload an image pipeline kept loaded between batches, unless this job renders with it.

    Every gpu_session calls this once it holds the GPU. With nothing kept (the
    default) it is a single file check. In the process holding the pipeline it
    unloads it directly, leaving it for a job that names the same model; from any
    other process it asks the backend, since only the backend can free that
    memory. Never raises. True when a pipeline was unloaded.
    """
    marker = kept_image_pipeline_marker()
    try:
        info = json.loads(marker.read_text())
        pid = int(info.get("pid") or 0)
    except FileNotFoundError:
        return False
    except Exception as e:  # noqa: BLE001
        log.debug("unreadable kept-image marker %s: %s", marker, e)
        return False
    try:
        if pid == os.getpid():
            mod = sys.modules.get("backend.services.offline_image_generator")
            gen = getattr(mod, "_generator_instance", None) if mod else None
            if gen is None:
                marker.unlink(missing_ok=True)
                return False
            return bool(gen.release_kept_pipeline(keep_model=image_model))
        if not _pid_alive(pid):
            marker.unlink(missing_ok=True)
            return False
        from backend.utils.backend_http import request_json
        resp = request_json(
            "POST", "/api/gpu/memory/release-kept-image",
            payload={}, connect_timeout=2.0, read_timeout=60.0,
        )
        return bool((resp.data or {}).get("released"))
    except Exception as e:  # noqa: BLE001
        log.warning("could not release the image model kept loaded between batches: %s", e)
        return False


# --- Orchestrator budget hooks (opt-in) --------------------------------------

def _orchestrator_request(
    slot_id: str, vram_estimate_mb: int, *, hard_fit: bool = False, vram_reserve_mb: int = 0
) -> None:
    """Book ``vram_estimate_mb`` for ``slot_id`` in the orchestrator ledger.

    The session has already decided fit, so the booking is not a second fit
    check (``hard_fit`` defaults to False). An orchestrator refusal surfaces as
    ``GpuBusyError``; any other failure is non-fatal.
    """
    try:
        from backend.services.gpu_memory_orchestrator import get_orchestrator
        get_orchestrator().request_model(
            slot_id, vram_estimate_mb, priority=95, exclusive=False, hard_fit=hard_fit,
            vram_reserve_mb=vram_reserve_mb,
        )
    except RuntimeError as e:
        from backend.services.job_operation_gate import GpuBusyError
        log.warning("orchestrator refused %s: %s", slot_id, e)
        raise GpuBusyError(str(e)) from e
    except Exception as e:  # noqa: BLE001
        log.warning("orchestrator request_model(%s) failed (non-fatal): %s", slot_id, e)


def _orchestrator_release(slot_id: str) -> None:
    """Release the booking. Session slots (image batches, and any slot naming
    video) are dropped outright: they account for VRAM the caller held, so once
    its gpu_session exits the booking is stale and would otherwise sit in the
    registry as tracked VRAM. Model slots such as sd:pipeline and ollama:* keep
    the normal release, which only starts their eviction timer."""
    try:
        from backend.services.gpu_memory_orchestrator import get_orchestrator
        orch = get_orchestrator()
        orch.release_model(slot_id)
        if slot_id.startswith("image_batch:") or "video" in slot_id.lower():
            orch.drop_booking(slot_id)
    except Exception as e:  # noqa: BLE001
        log.warning("orchestrator release_model(%s) failed (non-fatal): %s", slot_id, e)


@dataclass(frozen=True)
class Fit:
    """Outcome of one VRAM fit check (see ``fit_verdict``).

    ``capacity`` marks a refusal no eviction can fix: the estimate, or the
    estimate plus headroom, exceeds the card. ``headroom`` is True when free
    VRAM minus the reserve already covers the estimate plus margin, so there is
    nothing to reclaim; it is False when the probe is unavailable. ``reason``
    holds the refusal text with a ``{slot}`` placeholder.
    """

    ok: bool
    capacity: bool
    free_mb: int
    total_mb: int
    need_mb: int
    headroom: bool = False
    reason: str = ""
    # Free VRAM minus the reserve: what the job could actually use.
    usable_mb: int = 0


def _lighter_model_hint(total_mb: int) -> str:
    """" (e.g. <the default video model>, booked at ~N MB on this card)", from
    its registry entry; empty when the registry cannot be read."""
    try:
        from backend.services.video_model_registry import (
            VIDEO_MODEL_REGISTRY,
            admission_vram_mb,
        )
        model_id = "wan22-5b"
        name = VIDEO_MODEL_REGISTRY[model_id]["name"]
        booked = admission_vram_mb(model_id, total_vram_mb=total_mb or None)
    except Exception:  # noqa: BLE001 — the hint is optional text
        return ""
    return f" (e.g. {name}, booked at ~{booked}MB on this card)"


def fit_verdict(estimate_mb: int, *, reserve_mb: int = 0, margin_mb: Optional[int] = None) -> Fit:
    """Decide whether ``estimate_mb`` fits the card right now — the one fit check.

    Probes physical free VRAM through the coordinator, which already counts
    ComfyUI and sidecar allocations the in-process registry cannot see. A
    failed or absent probe admits (advisory; never blocks). ``reserve_mb`` is
    treated as not free. ``margin_mb`` defaults to the orchestrator's
    admission_margin_mb for this card, so a session that fits here is not
    refused by a booking inside it. A mostly idle card (at least 85% free) admits an
    estimate that fits the card minus the reserve even when the margin alone
    spills past the total — near-full-card video models depend on this.
    """
    from backend.services.gpu_memory_orchestrator import admission_margin_mb

    estimate_mb = int(estimate_mb)
    reserve_mb = max(0, int(reserve_mb))
    try:
        from backend.services.gpu_resource_coordinator import get_gpu_coordinator
        info = get_gpu_coordinator().get_available_vram()
    except Exception as e:  # noqa: BLE001
        log.warning("VRAM fit-check probe failed (%s); admitting (advisory)", e)
        info = None
    if not info or not info.get("success"):
        need = estimate_mb + (int(margin_mb) if margin_mb is not None else admission_margin_mb(0))
        return Fit(ok=True, capacity=False, free_mb=0, total_mb=0, need_mb=need)
    free = int(info.get("available_mb") or 0)
    total = int(info.get("total_mb") or 0)
    margin_mb = int(margin_mb) if margin_mb is not None else admission_margin_mb(total)
    need = estimate_mb + margin_mb
    free_eff = max(0, free - reserve_mb)
    # mostly_free is judged on raw free: it detects an idle card, which the
    # reserve cannot change.
    mostly_free = total > 0 and free >= int(total * 0.85)
    if free_eff >= need:
        return Fit(
            ok=True, capacity=False, free_mb=free, total_mb=total, need_mb=need,
            headroom=True,
        )
    # The reserve never becomes free, so an estimate that only fits the card
    # without it is refused at any level of free memory: 12000 MB on a 12288 MB
    # card with 800 MB reserved is final, not a wait.
    if total > 0 and estimate_mb > total - reserve_mb:
        held_back = f", {reserve_mb}MB of it kept for the desktop" if reserve_mb else ""
        capacity_reason = (
            f"Not enough free VRAM for {{slot}}: estimate exceeds GPU capacity "
            f"(~{need}MB needed = est {estimate_mb} + {margin_mb} headroom, "
            f"card total ~{total}MB{held_back}, free ~{free}MB). Pick a lighter model"
            f"{_lighter_model_hint(total)} or lower the estimate."
        )
        return Fit(
            ok=False, capacity=True, free_mb=free, total_mb=total, need_mb=need,
            reason=capacity_reason,
        )
    if mostly_free and estimate_mb <= total - reserve_mb:
        log.info(
            "VRAM fit-check: admitting est %s (fits card total %s minus %s "
            "reserve; need %s with margin; free %s mostly idle)",
            estimate_mb, total, reserve_mb, need, free,
        )
        return Fit(ok=True, capacity=False, free_mb=free, total_mb=total, need_mb=need)
    # NOT capacity. Reaching here means the estimate itself fits the card minus
    # the reserve, the card is not mostly idle, and only estimate+margin overflows — which is a
    # statement about who is resident right now, not about the card. Once they
    # leave, `mostly_free` above admits the identical job. Marking it capacity
    # made it terminal, and callers discard their whole retry deadline on a
    # capacity refusal: a 16000MB video model on a 16376MB card hit this on every
    # attempt and was told to "pick a lighter model" while merely waiting would
    # have worked. `_reclaim_needed` already draws the line in the right place
    # (only estimate-alone overflow is final); this is the other call site
    # agreeing with it.
    _reserve_note = f" − {reserve_mb} compositor reserve" if reserve_mb else ""
    resident_reason = (
        f"Not enough free VRAM for {{slot}}: need ~{need}MB (est {estimate_mb} + "
        f"{margin_mb} headroom), only {free_eff}MB usable ({free}MB free"
        f"{_reserve_note}) after eviction — another model/render may be "
        f"resident. Try again shortly."
    )
    return Fit(
        ok=False, capacity=False, free_mb=free, total_mb=total, need_mb=need,
        reason=resident_reason, usable_mb=free_eff,
    )


def _raise_unless_fits(fit: Fit, slot: str) -> None:
    """Raise the typed refusal for ``fit``: ``GpuCapacityError`` when no eviction
    can help, ``GpuBusyError`` when another resident may leave."""
    if fit.ok:
        return
    from backend.services.job_operation_gate import GpuBusyError, GpuCapacityError
    text = fit.reason.format(slot=slot)
    exc = (GpuCapacityError if fit.capacity else GpuBusyError)(text)
    # Callers that word their own refusal read the figures from here.
    exc.fit = fit
    raise exc


def _ensure_fits_or_busy(
    estimate_mb: int, slot: str, *, margin_mb: Optional[int] = None, reserve_mb: int = 0
) -> None:
    """Raise unless ``estimate_mb`` fits the card (``fit_verdict`` + ``_raise_unless_fits``)."""
    _raise_unless_fits(fit_verdict(estimate_mb, reserve_mb=reserve_mb, margin_mb=margin_mb), slot)


def _admission_margin(total_mb: int) -> int:
    from backend.services.gpu_memory_orchestrator import admission_margin_mb
    return admission_margin_mb(total_mb)


def vram_probe_snapshot(*, margin_mb: Optional[int] = None, reserve_mb: int = 0) -> dict:
    """Best-effort free/need snapshot for UI gpu_wait messaging. Never raises."""
    out = {"free_mb": None, "total_mb": None, "util_pct": None, "success": False}
    try:
        from backend.services.gpu_resource_coordinator import get_gpu_coordinator
        info = get_gpu_coordinator().get_available_vram()
        if not info.get("success"):
            return out
        free = int(info.get("available_mb") or 0)
        total = int(info.get("total_mb") or 0)
        reserve_mb = max(0, int(reserve_mb))
        out.update({
            "success": True,
            "free_mb": free,
            "free_eff_mb": max(0, free - reserve_mb),
            "total_mb": total,
            "util_pct": float(info.get("utilization_percent") or 0),
            "margin_mb": int(margin_mb) if margin_mb is not None else _admission_margin(total),
            "reserve_mb": reserve_mb,
        })
    except Exception as e:  # noqa: BLE001
        log.debug("vram_probe_snapshot failed: %s", e)
    return out


# ComfyUI's /free is asynchronous; the fit probe waits this long after a reclaim
# so the driver reports the freed VRAM.
_RECLAIM_SETTLE_S = 3.0


import threading as _threading

# Per-thread reentrancy flag: set while THIS thread holds a gpu_session slot, so a nested
# gpu_session on the same thread becomes a pass-through instead of dead-locking on the
# (process-wide) in-PID gate or double-acquiring the cross-process lease.
_session_tls = _threading.local()


def session_booking() -> Optional[tuple]:
    """(slot_id, MB) the gpu_session held by this thread booked in the
    orchestrator, or None. A booking made inside it for the same job is
    covered by it (GPUMemoryOrchestrator.request_model)."""
    return getattr(_session_tls, "booking", None)


@contextlib.contextmanager
def adopt_gpu_session() -> Iterator[None]:
    """Mark THIS thread as covered by a gpu_session held by ANOTHER thread.

    The reentrancy flag above is thread-local, so when a holder fans work out to
    worker threads (e.g. BatchImageGenerator's batch-level session + ThreadPool
    workers), any nested gpu_session in the worker would try to claim the gate
    the batch already holds and fail with GpuBusyError. Wrap the worker's unit of
    work in this to make nested sessions pass through, exactly as they would on
    the holder's own thread. Only use when the owning session provably outlives
    the wrapped work (the batch body runs inside the owning ``with`` block).
    """
    prev = getattr(_session_tls, "held", False)
    _session_tls.held = True
    try:
        yield
    finally:
        _session_tls.held = prev


def _acquire_cross_process_lease(slot: str, *, lease_seconds: Optional[int] = None) -> bool:
    """Acquire the cross-process GPU file lock AFTER the in-PID gate (lock ordering) and
    BEFORE eviction. Raise GpuBusyError if ANOTHER process holds it (the in-PID gate has
    already serialized same-process work). Returns True if acquired; False if the
    coordinator is unavailable (degrade to in-process-only rather than block)."""
    try:
        from backend.services.gpu_resource_coordinator import get_gpu_coordinator
        coord = get_gpu_coordinator()
    except Exception as e:  # noqa: BLE001
        log.warning("cross-process GPU lease unavailable (%s); proceeding in-process only", e)
        return False
    res = coord.acquire_generic(slot, lease_seconds=lease_seconds)
    if res.get("success"):
        return True
    from backend.services.job_operation_gate import GpuBusyError
    raise GpuBusyError(f"GPU is held by another process ({res.get('error', 'busy')}).")


def _default_lease_seconds(kind) -> int:
    """Lease length by job kind; the heartbeat renews it, so this only bounds a
    holder that dies without releasing."""
    name = str(getattr(kind, "value", kind)).lower()
    if "train" in name:
        return 4 * 3600
    if "video" in name:
        return 3600
    return 900


def _start_lease_heartbeat(slot: str, lease_seconds: int) -> "_threading.Event":
    """Renew the cross-process lease every lease/3 until the returned event is set."""
    import threading
    stop = threading.Event()
    interval = max(60.0, lease_seconds / 3.0)

    def _beat():
        try:
            from backend.services.gpu_resource_coordinator import get_gpu_coordinator
            coord = get_gpu_coordinator()
        except Exception:  # noqa: BLE001
            return
        while not stop.wait(interval):
            try:
                if not coord.renew_generic(slot, lease_seconds=lease_seconds):
                    log.warning("gpu lease heartbeat for %s: lock no longer ours; stopping", slot)
                    return
            except Exception as e:  # noqa: BLE001
                log.warning("gpu lease heartbeat for %s failed: %s", slot, e)

    threading.Thread(target=_beat, name=f"gpu-lease-heartbeat:{slot}", daemon=True).start()
    return stop


def _reclaim_needed(estimate_mb: int, *, reserve_mb: int = 0, margin_mb: Optional[int] = None) -> bool:
    """Decide whether evicting residents can help before doing it.

    Returns False when the estimate already fits with headroom (nothing to
    reclaim) and raises ``GpuCapacityError`` when the estimate alone exceeds
    the card minus the reserve — in both cases the resident chat model survives. An unavailable
    probe returns True.

    Note what this does NOT cover: a job admitted by ``fit_verdict``'s mostly-idle
    escape hatch still reclaims, because there `free_eff < need` and freeing the
    remaining residents is what keeps it from OOMing. `headroom` is deliberately
    not set on that path. For any model whose estimate+margin exceeds the card
    (the 14000/16000MB video models) `headroom` is arithmetically unreachable, so
    those callers always reclaim — that is intended, not an oversight.
    """
    fit = fit_verdict(estimate_mb, reserve_mb=reserve_mb, margin_mb=margin_mb)
    # Only the estimate-alone overflow is final before eviction; a margin
    # overflow may still clear once residents leave and the card is mostly idle.
    if fit.capacity:
        _raise_unless_fits(fit, "preflight")
    return not fit.headroom


def _release_cross_process_lease(slot: str) -> None:
    try:
        from backend.services.gpu_resource_coordinator import get_gpu_coordinator
        get_gpu_coordinator().release_generic(slot)
    except Exception as e:  # noqa: BLE001
        log.warning("cross-process GPU lease release failed (%s)", e)


def _load_admit_or_busy(slot: str, *, ram_gb: float = 2.0):
    """RAM/swap/loadavg admission via the (built-but-previously-unwired) GlobalLoadGate.
    The in-PID GPU slot is already held — lock order (gate FIRST, then this), per the
    gate's own docstring. Single FAIL-FAST check (timeout=0): refuse heavy work with a
    clean GpuBusyError when the box has no system-RAM/swap headroom, rather than pile on
    and drive it into swap-death. VRAM is the gate + _ensure_fits's job, so vram_gb=0 here
    — this guards system load only. Fail-OPEN (return None, proceed) if the gate/probe is
    unavailable. Returns the reserved JobWeight (release it on exit) or None."""
    try:
        from backend.services.system_load_gate import get_load_gate, JobWeight, LoadGateTimeout
    except Exception:  # gate module / psutil unavailable -> fail open
        return None
    weight = JobWeight(ram_gb=float(ram_gb), vram_gb=0.0, cpu_cores=1.0)
    try:
        get_load_gate().admit(weight, timeout=0.0)
        return weight
    except LoadGateTimeout as e:
        from backend.services.job_operation_gate import (
            _RAM_SHORT_PREFIX, SystemLoadBusyError, SystemRamCapacityError,
        )
        detail = str(e).removeprefix("GlobalLoadGate blocked: ")
        if detail.startswith(_RAM_SHORT_PREFIX):
            # Short of RAM with the chat models unloaded, on a machine where
            # Guaardvark itself takes what is missing: every retry ends here too.
            from backend.services.system_load_gate import ram_refusal_beside_app
            lasting = ram_refusal_beside_app(ram_gb)
            if lasting:
                raise SystemRamCapacityError(lasting)
        raise SystemLoadBusyError(detail)
    except Exception as e:  # noqa: BLE001 - probe unavailable -> fail open, never block gen
        log.warning("GlobalLoadGate admit unavailable (%s); proceeding", e)
        return None


def _raise_if_ram_can_never_fit(ram_gb: float) -> None:
    """Raise SystemRamCapacityError when ``ram_gb`` plus the RAM floor exceeds
    all the RAM this system has. Fail-open when RAM cannot be read."""
    try:
        from backend.services.system_load_gate import ram_capacity_refusal
        reason = ram_capacity_refusal(ram_gb)
    except Exception as e:  # noqa: BLE001 - probe unavailable -> never block gen
        log.warning("RAM capacity check unavailable (%s); proceeding", e)
        return
    if reason:
        from backend.services.job_operation_gate import SystemRamCapacityError
        raise SystemRamCapacityError(reason)


def _load_release(weight) -> None:
    if weight is None:
        return
    try:
        from backend.services.system_load_gate import get_load_gate
        get_load_gate().release(weight)
    except Exception as e:  # noqa: BLE001
        log.warning("GlobalLoadGate release failed (%s)", e)


def _noting_wait(admission, on_wait):
    """``on_wait`` that also records the reason on the job's place in line, so
    the Activity page says what an admitted job still waits for. With no
    admission (job order off) it is ``on_wait`` itself."""
    if admission is None:
        return on_wait

    def _on_wait(reason):
        admission.note(reason)
        if on_wait is not None:
            on_wait(reason)

    return _on_wait


# --- The front door -----------------------------------------------------------

# The footer type for each job type (job_priority_data.JOB_TYPES); anything not
# named here shows as plain processing.
_FOOTER_TYPES = {
    "chat_picture": "image_generation", "picture": "image_generation",
    "image_batch": "image_generation", "infographic": "image_generation",
    "character_pictures": "image_generation", "storyboard": "image_generation",
    "video_batch": "video_render", "video_render": "video_render",
    "film_crew": "video_render", "music_video": "video_render",
    "long_take": "video_render",
    "upscale": "upscale", "lora_train": "training", "training": "training",
}


def _footer_for_session(kind, op_id: str, slot_id: Optional[str]):
    """Every GPU claim shows in the progress footer.

    Work that already opened its own entry on this thread keeps it
    (footer_jobs.ensure); anything else gets a fallback entry named for its job
    type, which the footer shows while nothing else is showing, so no GPU job
    runs with an empty footer.
    """
    try:
        from backend.services import footer_jobs
        from backend.services.job_priority_data import JOB_TYPES, job_type_for_session
        job_type = job_type_for_session(kind, op_id, slot_id)
        label = (JOB_TYPES.get(job_type) or {}).get("label") or "GPU job"
        return footer_jobs.ensure(_FOOTER_TYPES.get(job_type, "processing"), label, fallback=True)
    except Exception:  # noqa: BLE001 - the footer never blocks a GPU claim
        log.debug("no footer entry for gpu_session(%s)", op_id, exc_info=True)
        return contextlib.nullcontext()


@contextlib.contextmanager
def gpu_session(
    kind,
    op_id: str,
    *,
    on_busy: str = "raise",
    wait_timeout: float = 120.0,
    evict_ollama: bool = False,
    free_comfyui: bool = False,
    vram_estimate_mb: Optional[int] = None,
    ram_estimate_gb: Optional[float] = None,
    require_fit: bool = False,
    cross_process: bool = False,
    slot_id: Optional[str] = None,
    lease_seconds: Optional[int] = None,
    vram_reserve_mb: int = 0,
    cancel_event=None,
    image_model: Optional[str] = None,
    upscale_model: Optional[str] = None,
    on_wait=None,
) -> Iterator[bool]:
    """Claim the GPU for a unit of work — exclusivity + VRAM reclaim/budget in one place.

    Wraps ``JobOperationGate.gpu_exclusive(kind, op_id, on_busy)`` — preserving its
    fail-fast ``GpuBusyError`` — and additionally, once the slot is actually held:
      * acquires the cross-process lease (opt-in), then
      * runs ``reclaim_gpu(evict_ollama, free_comfyui)`` (evict only after we win), then
      * refuses with a typed ``GpuBusyError``/``GpuCapacityError`` when ``require_fit``
        and the estimate still does not fit, then
      * admits against system load and books the GPUMemoryOrchestrator budget when
        ``vram_estimate_mb`` is given, releasing everything on exit.

    ``cancel_event`` ends an ``on_busy='wait'`` gate wait with ``GpuBusyError``
    once it is set, so a cancelled job does not hold up the queue behind it.
    ``on_wait(reason)`` reports that wait as it starts (see ``gpu_exclusive``).

    An image pipeline kept loaded after a batch is unloaded first, unless
    ``image_model`` names the model it holds (the job will render with it).
    ``upscale_model`` does the same for the upscaling service's model when the
    reclaim reaches it.

    A refusal raised after the claim releases the gate without its post-release
    cooldown: nothing touched the card. Teardown runs in reverse order and before
    the gate release, so ComfyUI's /free and the lease release precede it.

    With the job order setting on, the claim is admitted by the job arbiter
    first (job_arbiter.gpu_admission): only the head of the line tries the gate,
    and a job that would unload Ollama waits while a swarm agent holds a model.
    With it off the arbiter is not consulted.

    With all defaults this is a pure pass-through to the gate (no eviction, no budget),
    so adopting it in one caller never changes another's behavior. Yields the gate's
    acquired bool (False only in the degraded ``on_busy='register'`` path).
    """
    # Reentrancy: a same-thread nested gpu_session is a pass-through — the outer call owns
    # the gate, the cross-process lease, the eviction and the cooldown. Prevents self-
    # deadlock if enforcement ever lives inside a generator a wrapped caller also wraps.
    if getattr(_session_tls, "held", False):
        log.debug("gpu_session(%s) reentrant pass-through", op_id)
        yield True
        return

    from backend.services import job_arbiter
    from backend.services.job_operation_gate import GpuBusyError, get_gate

    # A RAM need no wait can meet is refused before the claim, so it neither
    # evicts residents nor sits in line, and callers that retry a busy refusal
    # fail at once (SystemRamCapacityError is a GpuCapacityError).
    if ram_estimate_gb is not None:
        _raise_if_ram_can_never_fit(ram_estimate_gb)

    gate = get_gate()
    _slot = slot_id or f"{getattr(kind, 'value', kind)}:{op_id}"
    # The caller's place in line; None while job order is off.
    admission_scope = contextlib.ExitStack()
    admission = admission_scope.enter_context(
        job_arbiter.gpu_admission(
            kind, op_id, evicts_ollama=evict_ollama, slot_id=slot_id, polls=(on_busy == "wait"),
        )
    )
    acquired = False
    lease_held = False
    heartbeat_stop = None
    load_weight = None
    booked = False

    def _teardown() -> None:
        # Reverse of the acquisition order, with two deviations that exist because
        # a BaseException — Ctrl-C, SystemExit, a Celery revoke, gevent's
        # GreenletExit — can arrive between any two statements here, and every
        # inner guard below only catches Exception.
        #
        #   1. The heartbeat is stopped FIRST. It renews the cross-process lease
        #      every lease/3 seconds, so a heartbeat that outlives its teardown
        #      does not merely delay the release, it holds the lease for the life
        #      of the process: acquire_generic's stale-PID and expired-lease
        #      sweeps both decline while the PID is alive and the lease keeps
        #      moving. Nothing recovers it.
        #   2. The lease release is in a finally. It was last, behind an
        #      orchestrator release and a ComfyUI /free with a 15s timeout — a
        #      wide window in which an interrupt would strand the on-disk lock for
        #      its full term (3600s video, 14400s training), refusing every other
        #      process with "GPU is held by another process".
        nonlocal load_weight, heartbeat_stop, lease_held, booked
        _session_tls.booking = None
        if heartbeat_stop is not None:
            heartbeat_stop.set()
            heartbeat_stop = None
        try:
            _load_release(load_weight)
            load_weight = None
            if booked:
                _orchestrator_release(_slot)
                if "video" in _slot.lower():
                    try:
                        free_comfyui_vram()
                    except Exception:  # noqa: BLE001
                        pass
                booked = False
        finally:
            if lease_held:
                _release_cross_process_lease(_slot)
                lease_held = False

    with admission_scope, gate.gpu_exclusive(
        kind, op_id, on_busy=on_busy, wait_timeout=wait_timeout,
        cancel_event=cancel_event, on_wait=_noting_wait(admission, on_wait),
        admit=job_arbiter.admit_callable(admission),
    ) as acq:
        acquired = acq
        if acquired:
            _session_tls.held = True
            try:
                # Cross-process lease: after the in-PID gate (lock ordering) and
                # before any eviction — only evict once both locks are ours.
                if cross_process:
                    lease_len = int(lease_seconds or _default_lease_seconds(kind))
                    lease_held = _acquire_cross_process_lease(
                        _slot, lease_seconds=lease_len
                    )
                    if lease_held:
                        heartbeat_stop = _start_lease_heartbeat(_slot, lease_len)
                release_kept_image_pipeline(image_model)
                if evict_ollama and require_fit:
                    # A Keep ready load that started before this claim is not on
                    # the card yet; measure after it lands so the eviction sees it.
                    try:
                        from backend.services.chat_keep_ready import wait_for_load
                        wait_for_load()
                    except Exception:  # noqa: BLE001 — never block a claim on this
                        pass
                # Evict residents only when the estimate does not already fit and
                # the card could hold it at all; otherwise the refusal would have
                # cost the user their chat model for nothing.
                # In-process reclaim is NOT gated on the evict_ollama/free_comfyui
                # flags: those name other processes, and a caller that asked for
                # neither still cannot afford to be refused over memory this very
                # process is sitting on. It runs only behind _reclaim_needed, so a
                # job that already fits never costs anyone their resident model.
                if require_fit and vram_estimate_mb:
                    if _reclaim_needed(vram_estimate_mb, reserve_mb=vram_reserve_mb):
                        reclaim_gpu(
                            evict_ollama=evict_ollama,
                            free_comfyui=free_comfyui,
                            in_process=True,
                            needed_mb=vram_estimate_mb,
                            upscale_model=upscale_model,
                        )
                        # Every resident answers its eviction before the memory
                        # is actually back: ComfyUI acks /free early, and Ollama's
                        # keep_alive=0 returns before the runner drops its CUDA
                        # context. Waiting only for ComfyUI left the Ollama-only
                        # callers measuring mid-unload and refusing a job that fits.
                        _wait_until_fits(vram_estimate_mb, vram_reserve_mb, op_id,
                                         evict_ollama=evict_ollama)
                    else:
                        log.info("gpu_session(%s): %d MB already fits; skipping eviction", op_id, vram_estimate_mb)
                elif evict_ollama or free_comfyui:
                    reclaim_gpu(evict_ollama=evict_ollama, free_comfyui=free_comfyui)
                if require_fit and vram_estimate_mb:
                    _raise_unless_fits(
                        fit_verdict(vram_estimate_mb, reserve_mb=vram_reserve_mb), _slot
                    )
                # RAM/swap/loadavg admission for heavy/budgeted jobs only, so
                # estimate-less callers stay a pure gate pass-through.
                admit_ram_gb = ram_estimate_gb if ram_estimate_gb is not None else (
                    2.0 if vram_estimate_mb else None
                )
                if admit_ram_gb is not None:
                    load_weight = _load_admit_or_busy(_slot, ram_gb=admit_ram_gb)
                if vram_estimate_mb:
                    _orchestrator_request(
                        _slot, vram_estimate_mb, vram_reserve_mb=vram_reserve_mb
                    )
                    booked = True
                    _session_tls.booking = (_slot, int(vram_estimate_mb))
            except GpuBusyError:
                _session_tls.held = False
                _teardown()
                gate.release_gpu_exclusive(kind, op_id, cooldown=False)
                raise
            except BaseException:
                _session_tls.held = False
                _teardown()
                raise
        if admission is not None:
            admission.started()
        try:
            with _footer_for_session(kind, op_id, slot_id):
                yield acquired
            # Clean exit: LOADING -> LOADED so the orchestrator's tracked VRAM
            # and eviction scoring stay accurate.
            if acquired and vram_estimate_mb:
                try:
                    from backend.services.gpu_memory_orchestrator import get_orchestrator
                    get_orchestrator().mark_model_loaded(_slot)
                except Exception:  # noqa: BLE001
                    pass
        finally:
            if acquired:
                _session_tls.held = False
                _teardown()
            if admission is not None:
                admission.finished()


class GpuWaitStopped(Exception):
    """The person stopped the request while it waited for the GPU."""


class RenderStopped(Exception):
    """The person stopped the request while it rendered.

    Raised by a renderer that was handed a ``should_stop`` callable once that
    callable answers True. Not a RuntimeError, so the offline generator's OOM
    recovery ladder never treats a stop as a failure to retry.
    """


_stop_tls = _threading.local()


@contextlib.contextmanager
def stop_scope(should_stop, *, every_s: float = 0.0) -> Iterator[None]:
    """Everything this thread renders inside the block ends once ``should_stop()``
    is True, in either engine: the offline pipelines at their next denoise step,
    ComfyUI by dropping the one prompt this thread queued.

    For a job whose Stop would otherwise have to be handed down through every
    renderer it may reach. ``should_stop`` takes no arguments; one that reads a
    database or a file is asked at most every ``every_s`` seconds. A True answer
    holds for the rest of the block. Work on another thread needs a scope there.
    """
    asked_at = None
    answer = False

    def check() -> bool:
        nonlocal asked_at, answer
        now = time.monotonic()
        if not answer and (asked_at is None or now - asked_at >= every_s):
            asked_at = now
            answer = bool(should_stop())
        return answer

    outer = getattr(_stop_tls, "checks", ())
    _stop_tls.checks = (*outer, check)
    try:
        yield
    finally:
        _stop_tls.checks = outer


def stop_possible() -> bool:
    """Whether this thread's work is under a ``stop_scope`` or in a tool job,
    the stops a renderer cannot see from its own arguments."""
    from backend.services import tool_jobs
    return bool(getattr(_stop_tls, "checks", ())) or tool_jobs.in_job()


def stop_asked(should_stop=None) -> bool:
    """Whether the caller's own check says stop, or this thread's work was
    stopped from outside: its ``stop_scope``, its tool job, or its line in the
    progress footer."""
    if should_stop is not None and should_stop():
        return True
    if any(check() for check in getattr(_stop_tls, "checks", ())):
        return True
    from backend.services import footer_jobs, tool_jobs
    return tool_jobs.stop_requested() or footer_jobs.stop_requested()


def raise_if_stopped(should_stop, where: str) -> None:
    """Raise ``RenderStopped`` when ``stop_asked``."""
    if stop_asked(should_stop):
        raise RenderStopped(f"stopped {where}")


@contextlib.contextmanager
def gpu_session_when_free(
    kind,
    op_id: str,
    *,
    wait_s: float,
    on_wait=None,
    should_stop=None,
    **session_kwargs,
) -> Iterator[bool]:
    """``gpu_session`` that waits its turn instead of refusing.

    A refusal while claiming (``GpuBusyError``: another job holds the card, or a
    resident may still leave) is retried with backoff for up to ``wait_s``
    seconds, then re-raised. ``GpuCapacityError`` (the job cannot fit this card
    at all) is raised at once, and so is anything the body raises: only the
    claim is retried. The gate's own ``on_busy="wait"`` covers this process
    only, so the retry sits outside the whole claim, cross-process lease and
    fit check included, as the batch image loop does.

    ``on_wait(reason)`` is called before each retry. ``should_stop()`` is
    polled while waiting; True ends the wait with ``GpuWaitStopped``. Once the
    claim is held it goes on stopping the work inside (``stop_scope``).

    With job order on, the whole wait is one place in the job arbiter's line,
    and the ticket is kept fresh through backoff sleeps so the job does not
    lose its turn. A refusal that is cheap to ask again (another job is ahead,
    ``GpuQueuedError``, or the card is held or cooling down) is retried every
    job_priority_data.POLL_S without growing the backoff, so the head of the
    line does not sleep through the release it is waiting for. A refusal over
    free VRAM keeps the backoff: each try of that kind may evict residents.
    """
    from backend.services import job_arbiter
    from backend.services.job_operation_gate import (
        GpuBusyError, GpuCapacityError, GpuQueuedError, get_gate, gpu_holder_label,
    )
    from backend.services.job_priority_data import POLL_S

    # Nested inside a session this thread already holds, the inner gpu_session
    # is a pass-through, so this wait never queues and takes no place in line.
    if getattr(_session_tls, "held", False):
        admission_cm = contextlib.nullcontext(None)
    else:
        # The whole wait is one place in line; giving up leaves it.
        admission_cm = job_arbiter.gpu_admission(
            kind, op_id, evicts_ollama=bool(session_kwargs.get("evict_ollama")),
            slot_id=session_kwargs.get("slot_id"), keep_on_refusal=False,
        )
    # From the first refusal until the claim the job is on the gate's waiting
    # list, so nothing loads into the gap between the holder's release and this
    # job's next try (backoff sleeps reach 15 s with job order off).
    waiting = contextlib.ExitStack()
    on_list = False
    with admission_cm as admission, waiting:
        deadline = time.monotonic() + max(0.0, float(wait_s))
        backoff = 2.0
        while True:
            if stop_asked(should_stop):
                raise GpuWaitStopped("stopped while waiting for the GPU")
            stack = contextlib.ExitStack()
            try:
                held = stack.enter_context(
                    gpu_session(kind, op_id, on_busy="raise", **session_kwargs)
                )
            except GpuCapacityError:
                raise
            except GpuBusyError as e:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                if not on_list:
                    waiting.enter_context(get_gate().waiting_for_gpu(kind, op_id))
                    on_list = True
                if on_wait:
                    try:
                        on_wait(str(e))
                    except Exception:  # noqa: BLE001 — a status line must not end the wait
                        pass
                if admission is not None and not isinstance(e, GpuQueuedError):
                    admission.note(str(e))
                queued = isinstance(e, GpuQueuedError) or (
                    admission is not None
                    and (gpu_holder_label(e) is not None or "cooling down" in str(e))
                )
                end = time.monotonic() + min(POLL_S if queued else backoff, remaining)
                touched = time.monotonic()
                while time.monotonic() < end:
                    if stop_asked(should_stop):
                        raise GpuWaitStopped("stopped while waiting for the GPU") from e
                    time.sleep(max(0.0, min(0.5, end - time.monotonic())))
                    if admission is not None and time.monotonic() - touched >= POLL_S:
                        touched = time.monotonic()
                        try:
                            admission.touch()
                        except Exception:  # noqa: BLE001 — a missed touch only risks the turn
                            pass
                if not queued:
                    backoff = min(15.0, backoff * 1.5)
                continue
            waiting.close()
            with stack, stop_scope(should_stop or (lambda: False), every_s=0.5):
                yield held
            return
