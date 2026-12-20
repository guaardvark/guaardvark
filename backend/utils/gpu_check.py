"""GPU/generation-activity checks for autoresearch politeness.

An overnight research run must never fight the user's image/video generation
for the GPU. The signals:

- The cross-process GPU lease (pids/gpu_lock.json), which every heavy GPU job
  holds while it runs: renders, image and music generation, upscales, LoRA and
  model training (gpu_resource_policy.gpu_session(cross_process=True)).
- An active ComfyUI job (its queue endpoint reports running items), which
  covers work started in ComfyUI itself.
- VRAM pressure via nvidia-smi (same probe pattern as the swarm plugin's
  resource monitor), checked between experiments only.

Each probe fails soft to "not busy": a broken probe must not permanently stall
research.
"""
import logging
import subprocess
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

VRAM_BUSY_THRESHOLD_PCT = 60.0
# How often a waiting model call looks again. A render holds the card for
# minutes, so a few seconds of lag after it ends costs nothing.
GPU_TURN_POLL_S = 5.0
# Chat asks before every model call, so a ComfyUI that accepts the connection
# and then hangs must not hold a turn for long, and the answer is reused for a
# few seconds. ComfyUI answers /queue from its server thread while it renders.
COMFYUI_PROBE_TIMEOUT_S = 1.0
COMFYUI_PROBE_TTL_S = 3.0
_comfyui_probe = {"at": None, "busy": False}
_comfyui_probe_lock = threading.Lock()


def vram_used_pct() -> float:
    """Percent of VRAM in use across GPUs (max), or 0.0 if unprobeable."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
        if out.returncode != 0:
            return 0.0
        worst = 0.0
        for line in out.stdout.strip().splitlines():
            used_s, total_s = line.split(",")
            used, total = float(used_s), float(total_s)
            if total > 0:
                worst = max(worst, used / total * 100.0)
        return worst
    except Exception as e:
        logger.debug(f"VRAM probe failed: {e}")
        return 0.0


def comfyui_generating() -> bool:
    """Is ComfyUI actively rendering something right now? Asked of ComfyUI at
    most once per COMFYUI_PROBE_TTL_S."""
    now = time.monotonic()
    with _comfyui_probe_lock:
        at = _comfyui_probe["at"]
        if at is not None and now - at < COMFYUI_PROBE_TTL_S:
            return _comfyui_probe["busy"]
    busy = False
    try:
        import requests
        from backend.config import COMFYUI_URL
        resp = requests.get(f"{COMFYUI_URL}/queue", timeout=COMFYUI_PROBE_TIMEOUT_S)
        if resp.status_code == 200:
            busy = bool(resp.json().get("queue_running"))
    except Exception:
        busy = False
    with _comfyui_probe_lock:
        _comfyui_probe.update(at=time.monotonic(), busy=busy)
    return busy


def gpu_reserved_reason() -> Optional[str]:
    """Why a background model call must wait right now, or None.

    Only the explicit signals that a render or training job is running. VRAM in
    use is not one: the research run's own models in Ollama would count against it.
    """
    try:
        from backend.services.gpu_resource_coordinator import get_gpu_coordinator

        if get_gpu_coordinator().lock_held():
            return "a render or training job holds the GPU lease"
    except Exception as e:
        logger.debug(f"GPU lease probe failed: {e}")
    if comfyui_generating():
        return "ComfyUI is rendering"
    return None


# Main-worker Celery tasks that can load an Ollama model onto the GPU (chat,
# vision or embedding), and what each does while a render or training job holds
# the card. Before long renders had their own worker they could not start
# during one, since the render held the main worker; this keeps them off the
# card without holding that worker. A scheduled tick skips its turn and runs on
# its next one; a task a person started is queued again shortly under the same
# task id and retry count, so its status, Stop and own retries keep working. Film Crew's
# writing stages put themselves off the same way (production_swarm_tasks).
TASKS_THAT_SKIP_A_TURN = frozenset({
    "social_outreach.tick_reddit_outreach",
    "social_outreach.tick_self_share",
    "social_outreach.tick_process_approved_drafts",
    "social_outreach.tick_draft_candidates",
    "social_outreach.tick_recon_reddit",
    "social_outreach.tick_recon_youtube",
    "social_outreach.tick_recon_youtube_replies",
    "self_improvement.scheduled_check",
    "self_improvement.optimize_servo_async",
})
TASKS_THAT_WAIT_THEIR_TURN = frozenset({
    "backend.tasks.unified_task_executor.execute_unified_task",
    "backend.celery_tasks_isolated.index_document_task",
    "backend.tasks.proven_csv_generation.generate_proven_csv_task",
    "backend.tasks.repo_analysis_tasks.analyze_repository_task",
    "raptor.build_tree",
    "long_shot.plan",
    "character.process_refs",
    "production.run_curator",
    "social_outreach.self_share",
    "social_outreach.engage_with_subreddit",
    "social_outreach.post_watched_draft",
    "social_outreach.read_back_infographic",
    "self_improvement.run_check_async",
    "self_improvement.run_directed_async",
    "self_improvement.distill_task_learning",
})
# Seconds before a task that waits its turn is asked again.
TASK_GPU_TURN_RETRY_S = 60


def task_gpu_turn(task_name: str) -> Optional[tuple]:
    """``("skip" | "wait", reason)`` when the task named ``task_name`` must not
    start now because a job holds the GPU, else None."""
    if task_name in TASKS_THAT_SKIP_A_TURN:
        mode = "skip"
    elif task_name in TASKS_THAT_WAIT_THEIR_TURN:
        mode = "wait"
    else:
        return None
    reason = gpu_reserved_reason()
    return (mode, reason) if reason else None


def wait_for_gpu_turn(
    should_stop: Optional[Callable[[], bool]] = None,
    on_wait: Optional[Callable[[str], None]] = None,
    poll_s: float = GPU_TURN_POLL_S,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Optional[float]:
    """Block until no render or training job holds the GPU.

    Returns the seconds spent waiting (0.0 when the GPU was free), or None when
    ``should_stop()`` turned true, which is checked first on every look so a
    stopped caller never makes another model call. ``on_wait(reason)`` is called
    when a wait starts and whenever its reason changes.
    """
    started = clock()
    reported = None
    while True:
        if should_stop is not None and should_stop():
            return None
        reason = gpu_reserved_reason()
        if reason is None:
            return clock() - started
        if on_wait is not None and reason != reported:
            reported = reason
            try:
                on_wait(reason)
            except Exception:  # noqa: BLE001 - a status line must not end the wait
                logger.debug("wait_for_gpu_turn on_wait failed", exc_info=True)
        sleep(poll_s)


def gpu_busy(threshold_pct: float = VRAM_BUSY_THRESHOLD_PCT) -> bool:
    """Should a research run yield the GPU right now?"""
    if gpu_reserved_reason() is not None:
        return True
    return vram_used_pct() > threshold_pct
