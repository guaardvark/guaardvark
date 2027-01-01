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


def film_clip_generator(model: str, settings: dict | None, owner: str | None = None):
    """The per-shot image-to-video adapter a production renders with. ``owner``
    tags its ComfyUI prompts, so a cancel can find them."""
    if legacy_film_engine():
        from backend.services.comfyui_video_generator import SvdI2VGenerator
        return SvdI2VGenerator(owner=owner)
    from backend.services.comfyui_video_generator import Wan22I2VGenerator
    from backend.services.video_model_registry import model_capabilities
    shape = film_frame_shape(settings)
    return Wan22I2VGenerator(
        model=model,
        fps=int(model_capabilities(model).get("native_fps") or 24),
        canvas=shape["clip"] if shape else None,
        settings=settings,
        owner=owner,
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


# settings_json key: shot id -> that shot's own video LoRAs ([{"id", "strength"?}]).
# A shot without an entry renders with the production's.
SHOT_ADAPTERS_KEY = "shot_video_adapters"


def shot_adapter_overrides(settings: dict | None) -> dict:
    """Shot id (str) -> its own LoRA list, for a production rendered per shot
    by a generator that takes video LoRAs."""
    if legacy_film_engine():
        return {}
    found = (settings or {}).get(SHOT_ADAPTERS_KEY)
    return {str(k): v for k, v in found.items() if isinstance(v, list)} if isinstance(found, dict) else {}


def store_shot_adapters(settings: dict, asked: dict, shot_ids: set) -> str | None:
    """Merge ``asked`` ({shot id: LoRA list, or None for the production's})
    into ``settings``. Returns why an entry cannot be used, or None."""
    from backend.services import video_adapter_choices as choices
    from backend.services.film_talking_shots import TALKING_MODEL, lip_sync_on
    if not isinstance(asked, dict):
        return f"{SHOT_ADAPTERS_KEY} must map shot ids to LoRA lists"
    models = film_clip_models(settings) + ([TALKING_MODEL] if lip_sync_on(settings) else [])
    kept = dict(shot_adapter_overrides(settings))
    for raw_id, picks in asked.items():
        shot_id = str(raw_id)
        if shot_id not in shot_ids:
            return f"shot {shot_id} is not in this production"
        if picks is None:
            kept.pop(shot_id, None)
            continue
        problem = choices.problem(picks, None, models)
        if problem:
            return problem
        kept[shot_id] = choices.clean_adapters(picks)
    if kept:
        settings[SHOT_ADAPTERS_KEY] = kept
    else:
        settings.pop(SHOT_ADAPTERS_KEY, None)
    return None


# settings_json key: shot id -> that shot's own image LoRAs for its storyboard
# still ([{"id", "strength"?}]). A shot without an entry uses the production's.
SHOT_IMAGE_LORAS_KEY = "shot_image_loras"
# settings_json key: shot id -> the image LoRAs its storyboard was drawn with
# ([[id, strength], ...]), so a later change shows as a still to draw again.
SHOT_STORYBOARD_LORAS_KEY = "shot_storyboard_loras"


def shot_still_family(lora_paths: list) -> str:
    """The LoRA family a shot's storyboard still renders on: its cast LoRAs'
    base, else Z-Image, which draws an uncast shot."""
    from backend.services import image_lora_choices as choices
    return (choices.cast_family(lora_paths=lora_paths) if lora_paths else None) or "zimage"


def shot_image_loras(settings: dict | None, shot_id) -> list:
    """The image LoRA picks for one shot: its own list, else the production's."""
    from backend.services import image_lora_choices as choices
    own = ((settings or {}).get(SHOT_IMAGE_LORAS_KEY) or {}).get(str(shot_id))
    return choices.effective(settings, own if isinstance(own, list) else None)


def library_still_families() -> list:
    """Families a production's stills may render on before its shots are cast:
    Z-Image, and the base of every trained Cast Library member."""
    from backend.models import Subject
    from backend.services import image_lora_choices as choices
    families = ["zimage"]
    for subject in Subject.query.filter(Subject.lora_path.isnot(None)).all():
        family = choices.cast_family([subject])
        if family and family not in families:
            families.append(family)
    return families


def store_image_loras(settings: dict, asked: dict, shot_families: dict) -> str | None:
    """Check and store the production's image LoRAs (``image_loras``) and the
    per-shot lists (``shot_image_loras``: {shot id: list, or None for the
    production's}) that ``asked`` names. ``shot_families`` maps each shot id
    (str) to the family its still renders on; empty before the shots exist.
    Returns why a pick cannot be used, or None."""
    from backend.services import image_lora_choices as choices
    key = choices.IMAGE_LORAS_KEY
    if asked.get(key) or settings.get(key):
        families = list(dict.fromkeys(shot_families.values())) or library_still_families()
        picks = asked.get(key, settings.get(key))
        problem = choices.problem(picks, families)
        if problem:
            return problem
        choices.store(settings, picks)
    elif key in asked:
        settings.pop(key, None)
    per_shot = asked.get(SHOT_IMAGE_LORAS_KEY)
    if per_shot is None:
        return None
    if not isinstance(per_shot, dict):
        return f"{SHOT_IMAGE_LORAS_KEY} must map shot ids to LoRA lists"
    found = settings.get(SHOT_IMAGE_LORAS_KEY)
    kept = {str(k): v for k, v in found.items() if isinstance(v, list)} if isinstance(found, dict) else {}
    for raw_id, picks in per_shot.items():
        shot_id = str(raw_id)
        if shot_id not in shot_families:
            return f"shot {shot_id} is not in this production"
        if picks is None:
            kept.pop(shot_id, None)
            continue
        problem = choices.problem(picks, [shot_families[shot_id]])
        if problem:
            return problem
        kept[shot_id] = choices.clean(picks)
    if kept:
        settings[SHOT_IMAGE_LORAS_KEY] = kept
    else:
        settings.pop(SHOT_IMAGE_LORAS_KEY, None)
    return None


# settings_json key: shot id -> {"hash", "voice", "clip", "voiceover"} as of the
# last finished render, so a revised production renders only what changed.
SHOT_RENDERS_KEY = "shot_renders"


def shot_talks(shot, settings: dict | None, voices_available: bool = True) -> bool:
    """Whether a shot (an Editor ShotInput) renders as a talking shot."""
    from backend.services.film_talking_shots import lip_sync_on
    return bool(lip_sync_on(settings) and voices_available and shot.dialogue_text and shot.speaker_on_camera)


def _digest(payload: dict) -> str:
    import hashlib
    import json
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def shot_voice_hash(shot) -> str:
    """Digest of what decides a shot's voiceover: the line and who speaks it."""
    return _digest({"line": shot.dialogue_text, "voice": shot.voice_id})


def shot_render_hash(shot, settings: dict | None, model: str, talks: bool) -> str:
    """Digest of everything that decides a shot's clip (an Editor ShotInput,
    rendered on ``model`` or, when it ``talks``, on the talking model)."""
    from backend.services import video_adapter_choices as choices
    from backend.services.film_talking_shots import TALKING_MODEL
    from backend.services.music_video_service import _file_signature
    clip_model = TALKING_MODEL if talks else model
    payload = {
        "prompt": shot.image_prompt,
        "duration": round(float(shot.duration_seconds or 0), 3),
        "storyboard": _file_signature(shot.storyboard_image_path),
        "model": clip_model,
        "aspect": (settings or {}).get("aspect_ratio"),
        "choice": choices.effective(settings, clip_model, shot.video_adapters),
    }
    if talks:
        payload["talks"] = [shot.dialogue_text, shot.voice_id, shot.character_name]
    return _digest(payload)


def kept_shot_renders(settings: dict | None, shot_ids: list, shots: list, model: str,
                      voices_available: bool = True, exists=None) -> dict:
    """Shots whose last render still stands, as the Editor's ``reuse`` map:
    ``(scene, shot number) -> {"clip", "voiceover"}``. A shot is kept when its
    inputs hash as they did then and its clip is on disk; a talking shot also
    needs the voiceover its lips were rendered to."""
    exists = exists or os.path.exists
    recorded = (settings or {}).get(SHOT_RENDERS_KEY) or {}
    kept = {}
    for shot_id, shot in zip(shot_ids, shots):
        entry = recorded.get(str(shot_id))
        if not isinstance(entry, dict) or not entry.get("clip") or not exists(entry["clip"]):
            continue
        talks = shot_talks(shot, settings, voices_available)
        if entry.get("hash") != shot_render_hash(shot, settings, model, talks):
            continue
        voiceover = entry.get("voiceover")
        if not (voiceover and exists(voiceover) and entry.get("voice") == shot_voice_hash(shot)):
            voiceover = None
        if talks and not voiceover:
            continue
        kept[(shot.scene_number or 1, shot.shot_number)] = {"clip": entry["clip"], "voiceover": voiceover}
    return kept


def shot_render_records(settings: dict | None, shot_ids: list, shots: list, model: str,
                        clip_paths: list, voiceover_paths: list, voices_available: bool = True) -> dict:
    """What to store under SHOT_RENDERS_KEY after a finished per-shot render."""
    records = {}
    for i, (shot_id, shot) in enumerate(zip(shot_ids, shots)):
        if i >= len(clip_paths) or not clip_paths[i]:
            continue
        voiceover = voiceover_paths[i] if i < len(voiceover_paths) else None
        # A talking shot whose line could not be voiced rendered without lips;
        # it is recorded as the plain clip it is, so a later render tries again.
        talks = shot_talks(shot, settings, voices_available) and bool(voiceover)
        records[str(shot_id)] = {
            "hash": shot_render_hash(shot, settings, model, talks),
            "voice": shot_voice_hash(shot),
            "clip": clip_paths[i],
            "voiceover": voiceover,
        }
    return records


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
