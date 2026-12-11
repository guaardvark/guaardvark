"""What approving a Film Crew storyboard will render.

The storyboard gate shows this before the person starts the render: how many
clips, on which video model, at what steps and size, and how long the clips
take when the model's registry entry records a measured time. The clip
generator is built here for both the plan and the render (run_editor), so the
two cannot describe different settings.
"""
from __future__ import annotations

import os

from backend.services.production_service import film_frame_shape

# GUAARDVARK_FILM_I2V values that send the shots to the CogVideoX adapter.
_LEGACY_ENGINES = ("cogvideox", "cog", "svd")


def legacy_film_engine() -> bool:
    return os.environ.get("GUAARDVARK_FILM_I2V", "").strip().lower() in _LEGACY_ENGINES


def film_clip_generator(model: str, settings: dict | None):
    """The per-shot image-to-video adapter a production renders with."""
    if legacy_film_engine():
        from backend.services.comfyui_video_generator import SvdI2VGenerator
        return SvdI2VGenerator()
    from backend.services.comfyui_video_generator import Wan22I2VGenerator
    from backend.services.video_model_registry import model_capabilities
    shape = film_frame_shape(settings)
    return Wan22I2VGenerator(
        model=model,
        fps=int(model_capabilities(model).get("native_fps") or 24),
        canvas=shape["clip"] if shape else None,
        settings=settings,
    )


def film_video_model(settings: dict | None) -> str | None:
    """The video model a production's clips render with, or None when none can
    be named. A stopped ComfyUI does not count against a model."""
    from backend.services.video_model_registry import resolve_active_video_model
    explicit = str((settings or {}).get("video_model") or "").strip() or None
    model, err = resolve_active_video_model("i2v", explicit, surface="film-crew", comfyui_down_ok=True)
    return None if err else model


def film_clip_models(settings: dict | None) -> list:
    """Every video model a production's clips may render with: its own, and a
    scene-window model's reference build."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, model_capabilities
    model = film_video_model(settings)
    if not model:
        return []
    models = [model]
    caps = model_capabilities(model)
    if renders_scene_windows(caps):
        family = (VIDEO_MODEL_REGISTRY.get(model) or {}).get("type")
        models += [
            mid for mid, entry in VIDEO_MODEL_REGISTRY.items()
            if mid != model and entry.get("type") == family and "ref2v" in model_capabilities(mid).get("modes", [])
        ]
    return models


def store_video_choices(settings: dict, asked: dict) -> str | None:
    """Check the LoRAs and text encoder ``asked`` names against the
    production's video models and write them into ``settings``. Returns why
    they cannot be used, or None."""
    from backend.services import video_adapter_choices as choices
    keys = (choices.ADAPTERS_KEY, choices.ENCODER_KEY)
    if not any(asked.get(k) or settings.get(k) for k in keys):
        for k in keys:
            settings.pop(k, None)
        return None
    adapters, encoder = (asked.get(k, settings.get(k)) for k in keys)
    problem = choices.problem(adapters, encoder, film_clip_models(settings))
    if problem:
        return problem
    choices.store(settings, adapters, encoder)
    return None


def renders_scene_windows(caps: dict) -> bool:
    """True for a model that renders each scene as one clip with its own sound."""
    return bool(caps.get("audio_out") and (caps.get("supports_i2v") or "ref2v" in caps.get("modes", [])))


def _model_name(model_id: str) -> str:
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    return (VIDEO_MODEL_REGISTRY.get(model_id) or {}).get("name") or model_id


def _clip_estimate(model: str, steps: int, width: int, height: int, frames: list[int]) -> dict | None:
    """Time for the clips, from the model's measured music-video cut.

    That figure is the registry's only wall-clock per image-to-video clip. It
    is scaled to these steps and this size the way the music video's estimate
    is, and up for a clip longer than the measured one. A shorter clip is
    counted at the full measured time, because the measurement does not say
    how much of it is fixed cost; the total is then a ceiling and is marked
    ``upper_bound``. None when the entry records no measurement: no time is
    shown rather than a guessed one.
    """
    from backend.services.music_video_progress import estimate_seconds_per_clip
    from backend.services.video_model_registry import music_video_cut_seconds
    measured = music_video_cut_seconds(model)
    if not measured or not frames:
        return None
    per_clip, _basis = estimate_seconds_per_clip(
        history=None, measured=measured, steps=steps, width=width, height=height,
    )
    ref_frames = int(measured.get("frames") or 0)
    total = sum(per_clip * (max(1.0, f / ref_frames) if ref_frames else 1.0) for f in frames)
    return {
        "seconds": int(round(total)),
        "seconds_per_clip": int(round(per_clip)),
        "upper_bound": bool(ref_frames) and any(f < ref_frames for f in frames),
        "measured": measured,
    }


def film_render_plan(settings: dict | None, shots: list) -> dict:
    """The render an approval starts, for the production's settings and its
    shots in script order (objects with ``duration_seconds`` and ``scene_number``).

    Read-only. ``problem`` carries the reason when no video model can be named;
    fields the render decides only as it runs stay None.
    """
    from backend.services import video_render_limits as render_limits
    from backend.services.video_model_registry import (
        VIDEO_MODEL_REGISTRY, model_capabilities, resolve_active_video_model,
    )
    settings = dict(settings or {})
    plan = {
        "shots": len(shots), "clips": len(shots), "unit": "shot",
        "model": None, "model_name": None, "speed_profile": None, "steps": None,
        "width": None, "height": None, "fps": None, "max_frames": None,
        "estimate": None, "problem": None,
    }

    if legacy_film_engine():
        generator = film_clip_generator("", settings)
        plan.update(model=generator.MODEL, model_name=_model_name(generator.MODEL))
        return plan

    explicit = str(settings.get("video_model") or "").strip() or None
    # A stopped ComfyUI is not a problem here: the render starts it.
    model, err = resolve_active_video_model("i2v", explicit, surface="film-crew", comfyui_down_ok=True)
    if err or not model:
        plan["problem"] = str(err or "No video model is available.")
        return plan
    caps = model_capabilities(model)
    plan.update(model=model, model_name=_model_name(model))

    if renders_scene_windows(caps):
        # Steps and size are left out: a window with cast reference images may
        # render on the family's reference build, which declares its own.
        from backend.services.swarm.agents.editor import Editor
        windows = Editor(i2v=None, audio_foundry=None, ffmpeg=None).plan_windows(shots)
        plan.update(unit="scene", clips=len(windows))
        return plan

    from backend.services.comfyui_video_generator import VideoGenerationRequest
    generator = film_clip_generator(model, settings)
    request = VideoGenerationRequest(model=model)
    frames = [
        render_limits.resolve_frames(model, generator.clip_frames(float(s.duration_seconds or 0)))
        for s in shots
    ]
    width, height = generator.canvas or (request.width, request.height)
    width, height = render_limits.resolve_canvas(model, width, height, max(frames, default=0))
    # The adapter names no speed profile, so the clips sample at the base steps.
    steps = render_limits.resolve_steps(model, request.num_inference_steps)
    plan.update(
        speed_profile="standard" if (VIDEO_MODEL_REGISTRY.get(model) or {}).get("speed_profiles") else None,
        steps=steps, width=int(width), height=int(height), fps=generator.fps,
        max_frames=max(frames, default=None),
        estimate=_clip_estimate(model, steps, int(width), int(height), frames),
    )
    return plan
