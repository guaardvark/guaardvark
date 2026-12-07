"""Run any registered ComfyUI audio model: one request in, one audio file out.

The model-independent half of an audio render on the shared ComfyUI. The
registry entry (video_model_registry.py, type "audio") supplies the files,
step floor, longest piece and VRAM booking; its ``audio_graph`` names the
builder in comfyui_audio_workflows.py. Queueing, waiting and fetching the
file reuse the video generator's ComfyUI plumbing, and the GPU is claimed
through gpu_session like every other ComfyUI render.
"""
from __future__ import annotations

import logging
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from backend.services.job_types import RenderErrorKind, RenderFailure

logger = logging.getLogger(__name__)

# Longest a piece waits for the card; Audio Foundry's wait_for_gpu_s is the same hour.
GPU_WAIT_S = 3600.0


def clamp_request(model_id: str, *, seconds: float, steps: Optional[int]) -> Dict[str, Any]:
    """``seconds`` and ``steps`` held to what the registry entry declares. A
    step count below the floor is raised to it; a length past the model's
    longest piece is refused, since a shorter sound is not what was asked for."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, model_capabilities
    caps = model_capabilities(model_id)
    name = (VIDEO_MODEL_REGISTRY.get(model_id) or {}).get("name") or model_id
    seconds = float(seconds)
    longest = caps.get("max_clip_s")
    if seconds <= 0:
        raise ValueError("seconds must be above 0")
    if longest and seconds > float(longest):
        raise ValueError(f"{name} makes up to {float(longest):g} s; {seconds:g} s was asked for.")
    floor = int(caps.get("min_steps") or 1)
    return {"seconds": seconds, "steps": max(int(steps or caps.get("default_steps") or floor), floor)}


def run(model_id: str, *, prompt: str, seconds: float, seed: Optional[int] = None, steps: Optional[int] = None,
        lyrics: str = "", output_dir: Optional[Path] = None, video_generator=None) -> Dict[str, Any]:
    """Render one piece with ``model_id`` and return ``{"success", "path", ...}``
    or ``{"success": False, "error": ...}`` (a RenderFailure where the kind is known)."""
    from backend.services.comfyui_audio_workflows import build_audio_workflow
    from backend.services.video_model_registry import (
        VIDEO_MODEL_REGISTRY, music_comfyui_map, preflight_video_model, vram_mb_for_model,
    )
    ready, err = preflight_video_model(model_id)
    if not ready:
        return {"success": False, "error": err}
    entry = VIDEO_MODEL_REGISTRY[model_id]
    try:
        held = clamp_request(model_id, seconds=seconds, steps=steps)
    except ValueError as e:
        return {"success": False, "error": RenderFailure(RenderErrorKind.INVALID_REQUEST, str(e))}
    if seed is None:
        seed = int(time.time() * 1000) % (2**31)
    job_id = uuid.uuid4().hex[:8]
    slug = model_id.replace("-", "_")
    workflow = build_audio_workflow(entry.get("audio_graph"), music_comfyui_map().get(model_id) or {}, {
        "model_id": model_id, "prompt": prompt or "", "lyrics": lyrics or "", "seed": int(seed),
        "filename_prefix": f"audio/{slug}_{job_id}", **held,
    })
    if video_generator is None:
        from backend.services.comfyui_video_generator import get_video_generator
        video_generator = get_video_generator()
    vg = video_generator
    out_dir = Path(output_dir) if output_dir else Path(getattr(vg, "cache_dir", ".")) / "music"
    out_dir.mkdir(parents=True, exist_ok=True)

    from backend.services.gpu_resource_policy import gpu_session
    from backend.services.job_types import JobKind
    # The slot name starts with "video" so the policy frees ComfyUI on release.
    # Cues are rendered one after another, so a claim waits out the previous
    # one's release cooldown, and a render holding the card, instead of failing.
    with gpu_session(JobKind.VIDEO_RENDER, f"video:audio:{job_id}", on_busy="wait", wait_timeout=GPU_WAIT_S,
                     evict_ollama=True, free_comfyui=True, cross_process=True,
                     vram_estimate_mb=vram_mb_for_model(model_id), require_fit=True):
        prompt_id = vg._queue_prompt(workflow)
        if not prompt_id:
            queue_error = getattr(vg, "_last_queue_error", None)
            if getattr(queue_error, "kind", None) == RenderErrorKind.LICENSE_NOT_COMMERCIAL:
                return {"success": False, "error": queue_error}
            return {"success": False, "error": RenderFailure(
                RenderErrorKind.NODE_ERROR, queue_error or "ComfyUI refused the audio request")}
        # A language-model planning stage (Music 3) scales with the piece's
        # length, not with steps, so the budget does too.
        timeout = int(max(600, held["seconds"] * 12))
        try:
            outputs = vg._wait_for_completion(prompt_id, timeout=timeout, hard_ceiling_s=max(timeout * 2, 3600))
        finally:
            vg._forget_prompt(prompt_id)
    if not outputs:
        return {"success": False, "error": RenderFailure(
            RenderErrorKind.RENDER_TIMEOUT, "ComfyUI audio generation timed out or failed")}
    paths = []
    for node_output in outputs.values():
        for item in node_output.get("audio", []):
            if item.get("filename"):
                paths.extend(vg._download_file(item["filename"], out_dir, file_type=item.get("type", "output"),
                                               subfolder=item.get("subfolder", "")))
    if not paths:
        return {"success": False, "error": RenderFailure(
            RenderErrorKind.OUTPUT_MISSING, "No audio was produced by ComfyUI")}
    lic = entry.get("license") if isinstance(entry.get("license"), dict) else {}
    return {
        "success": True, "path": paths[0], "seconds": held["seconds"], "steps": held["steps"], "seed": int(seed),
        "model": model_id, "attribution": lic.get("attribution"),
    }
