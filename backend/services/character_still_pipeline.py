"""Single chokepoint for cast-identity stills (LoRA + trigger + family routing).

Every product surface that needs a character face in a still — Cast generate,
Batch Image, FilmCrew / MusicVideo / VideoGen keyframes, chat — should call
``render_character_still`` (or ``render_character_stills``) instead of inventing
its own Comfy/offline + strength + trigger logic.

**Contract:** pass a raw *scene* prompt plus ``subject_ids`` (or ``subjects``).
This module owns identity lock (``compose_identity_core``), LoRA load, and
family routing (Z-Image offline vs Comfy SDXL/FLUX). Callers must not pre-apply
``subjects_to_lock`` / ``apply_lock`` unless they also skip subjects here.

I2V (Wan/Cog) does NOT apply character LoRAs; identity is baked into the still
this module produces, then animated.
"""
from __future__ import annotations

import logging
import random
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Literal, Optional, Sequence

from backend.services.gpu_resource_policy import RenderStopped
from backend.services.stills_pipeline import StillResult

log = logging.getLogger(__name__)

CharacterSource = Literal[
    "cast", "batch", "video", "filmcrew", "musicvideo", "chat", "smoke",
]


def _zimage_via_comfyui_enabled() -> bool:
    """Z-Image stills route through ComfyUI (``GUAARDVARK_ZIMAGE_USE_COMFYUI``).

    Thin alias for ``stills_pipeline.zimage_via_comfyui_enabled`` — the single
    source of truth shared with ``character_generation_tasks`` and
    ``batch_image_generator``, so the flag is parsed in exactly one place.
    """
    from backend.services.stills_pipeline import zimage_via_comfyui_enabled

    return zimage_via_comfyui_enabled()


def _offline_key_for(profile: dict) -> Optional[str]:
    """Offline model key for a train-base profile; Z-Image is the only offline base.

    A ComfyUI base (FLUX, SDXL) has none. Giving it Z-Image's key made FLUX
    characters take Z-Image's strength setting and its 9 steps / guidance 0.
    """
    key = profile.get("offline_model_key")
    if key:
        return key
    return "zimage-turbo" if (profile.get("family") or "zimage") == "zimage" else None


def _subjects_from_ids(subject_ids: Sequence[int] | None) -> list:
    """Load Subjects by id. Safe from daemon threads / Celery (opens app_context)."""
    if not subject_ids:
        return []
    from backend.models import db, Subject

    def _load() -> list:
        out = []
        for sid in subject_ids:
            try:
                s = db.session.get(Subject, int(sid))
            except Exception as e:
                log.warning("subject_ids resolve failed for %s: %s", sid, e)
                s = None
            if s is not None:
                out.append(s)
        return out

    try:
        from flask import has_app_context
        if has_app_context():
            return _load()
    except Exception:
        pass
    try:
        from backend.app import get_or_create_app
        app = get_or_create_app()
        with app.app_context():
            try:
                return _load()
            finally:
                db.session.remove()
    except Exception as e:
        log.warning("_subjects_from_ids app_context failed: %s", e)
        return []


def _loras_and_lock(
    *,
    subjects: Iterable | None,
    subject_ids: Sequence[int] | None,
    lora_paths: Sequence[str] | None,
    include_bible: bool,
    full_body: bool = False,
) -> tuple[list[str], str]:
    from backend.services.cast_lock import apply_lock, subjects_to_lock

    paths: list[str] = []
    lock = ""
    subjs = list(subjects or [])
    if subject_ids and not subjs:
        subjs = _subjects_from_ids(subject_ids)
    if subjs:
        paths, lock = subjects_to_lock(subjs, include_bible=include_bible, full_body=full_body)
    if lora_paths:
        for p in lora_paths:
            p = (p or "").strip()
            if p and p not in paths:
                paths.append(p)
    return paths, lock



def _lock_for_model(subjs: list, base: str, family: str, engine: str, route: dict, full_body: bool) -> str:
    """The identity lock with as much of the members' bibles as the model that
    renders reads (``max_bible_chars``, or ``max_bible_chars_shared`` for several
    members, and ``max_prompt_tokens`` of its family).
    ComfyUI's tokenizers read the whole prompt, so only the offline pipelines
    have a token limit."""
    from backend.services.cast_lock import bible_max_chars, lock_that_fits
    from backend.services.prompt_token_budget import max_prompt_tokens, prompt_counter
    limit = max_prompt_tokens(family) if engine == "offline" else None
    count = len
    if limit:
        from backend.services.offline_image_generator import get_image_generator
        count = prompt_counter(get_image_generator(), family, route.get("offline_model_key"))
    members = sum(1 for s in subjs if getattr(s, "lora_path", None))
    return lock_that_fits(subjs, base, max_chars=bible_max_chars(family, members), token_limit=limit,
                          count=count, full_body=full_body)


def _cast_route(paths: list, subjs: list) -> tuple[dict, Optional[str]]:
    """Family and engine a cast render takes: from the LoRA files, or from the
    first member's train base when no file tells its own. The error is set only
    when the files' family cannot be read and there is no member to fall back on."""
    from backend.services.media_model_registry import (
        get_profile,
        lora_file_base,
        resolve_inference_for_loras,
        subject_base_model_id,
    )
    route: dict[str, Any] = {
        "family": "zimage",
        "inference_engine": "offline",
        "offline_model_key": "zimage-turbo",
        "comfy_model_tag": None,
        "base_model_id": "zimage-turbo",
    }
    path_route: dict[str, Any] | None = None
    if paths:
        try:
            path_route = resolve_inference_for_loras(list(paths))
            route = path_route
        except Exception as e:
            if not subjs:
                return route, str(e)
    # Train LoRA on says what the next training uses, which may not be what the
    # current file was trained on, so a file that tells its base is followed.
    if path_route and any(lora_file_base(p) for p in paths):
        return route, None
    # The member's train base wins over a guess (an unreadable file counts as SDXL).
    if subjs:
        try:
            raw = getattr(subjs[0], "training_settings_json", None) or {}
            explicit = None
            if isinstance(raw, dict):
                explicit = raw.get("base_model_id") or raw.get("base_model")
            if explicit:
                profile = get_profile(str(explicit)) or {}
                if profile:
                    route = {
                        "family": profile.get("family") or "zimage",
                        "inference_engine": profile.get("inference_engine") or "offline",
                        "offline_model_key": _offline_key_for(profile),
                        "comfy_model_tag": profile.get("comfy_model_tag"),
                        "base_model_id": profile.get("id") or explicit,
                    }
            elif not path_route:
                base_id = subject_base_model_id(subjs[0])
                profile = get_profile(base_id) or {}
                route = {
                    "family": profile.get("family") or "zimage",
                    "inference_engine": profile.get("inference_engine") or "offline",
                    "offline_model_key": _offline_key_for(profile),
                    "comfy_model_tag": profile.get("comfy_model_tag"),
                    "base_model_id": profile.get("id") or base_id,
                }
        except Exception:
            pass

    return route, None


def still_base_need(*, offline_key: Optional[str] = None, comfy_tag: Optional[str] = None) -> Optional[dict]:
    """Why the base model a cast still renders on cannot render here, or None.

    ``{"message", "model", "install"}``: the sentence a request is refused
    with, the catalog key of the model, and how a page installs it
    (``{"kind", "body"}`` as frontend/src/stores/useModelDownloadsStore.js
    names the downloaders; None when installing would not help, as for a
    license Commercial-safe models refuses). Give the offline pipeline's key or
    the ComfyUI graph's tag, whichever the route renders on. Z-Image through
    ComfyUI is not checked: its files are the operator's own.
    """
    from backend.services.offline_image_generator import get_image_generator
    gen = get_image_generator()
    if offline_key:
        message = gen.missing_model_message(offline_key)
        if not message:
            return None
        licence = getattr(gen, "license_refusal", lambda _key: None)(offline_key)
        install = None if licence else {"kind": "image", "body": {"model_path": offline_key}}
        return {"message": str(message), "model": offline_key, "install": install}
    tag = (comfy_tag or "").strip().lower()
    if not tag or tag == "zimage":
        return None
    if tag in ("sdxl", "sdxl-lora"):
        from backend.services.comfyui_image_generator import sdxl_lora_graph_problem
        why = sdxl_lora_graph_problem(tag)
        if not why:
            return None
        return {"message": str(why), "model": "sd-xl", "install": {"kind": "image", "body": {"model_path": "sd-xl"}}}
    licence = getattr(gen, "license_refusal", lambda _key: None)(tag)
    if licence:
        return {"message": str(licence), "model": tag, "install": None}
    missing = gen.missing_files_for(tag)
    if not missing:
        return None
    in_catalog = tag in (getattr(gen, "available_models", None) or {})
    label = ((getattr(gen, "model_meta", None) or {}).get(tag) or {}).get("label")
    if not label:
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
        label = (VIDEO_MODEL_REGISTRY.get(tag) or {}).get("name") or tag
    files = ", ".join(name.split(":", 1)[-1] for name in missing[:4]) + (" and more" if len(missing) > 4 else "")
    from backend.services.job_types import RenderErrorKind, RenderFailure
    message = RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
        f"{label} is not installed: {len(missing)} of its files are missing ({files}). "
        f"Install it in {'Manage Image Models' if in_catalog else 'Manage Video Models'}, then try again. "
        "Generating never downloads a model on its own."
    ))
    # A model outside the Images catalog (FLUX.1 Schnell) installs through the video downloader.
    install = ({"kind": "image", "body": {"model_path": tag}} if in_catalog
               else {"kind": "video", "body": {"model_id": tag}})
    return {"message": message, "model": tag, "install": install}


def cast_base_need(subject_ids: Sequence[int] | None, lora_paths: Sequence[str] | None = None,
                   image_model: Optional[str] = None) -> Optional[dict]:
    """still_base_need for the base a render of these Cast members or LoRA
    files takes, resolved as render_character_still resolves it. None when
    nothing resolves or the members hold no LoRA for ``image_model``: those
    refusals are the render's own. Needs an app context for ``subject_ids``."""
    subjs = _subjects_from_ids(subject_ids)
    paths = [p.strip() for p in (lora_paths or []) if (p or "").strip()]
    if subjs:
        try:
            from backend.services.cast_lora_selection import select_cast_loras, selected_lora_paths
            selection = select_cast_loras(subjs, image_model, pin_paths=list(paths))
            if not selection.legacy:
                subjs = selection.subjects
                paths = list(selected_lora_paths(selection)) or paths
        except Exception as e:  # noqa: BLE001 - a refusal is the render's to report
            log.debug("cast base need: selection skipped (%s)", e)
            return None
        if not paths:
            paths = [s.lora_path for s in subjs if getattr(s, "lora_path", None)]
    if not paths:
        return None
    route, err = _cast_route(paths, subjs)
    if err:
        return None
    family = (route.get("family") or "zimage").lower()
    if family == "zimage" and _zimage_via_comfyui_enabled():
        return None
    if family == "zimage" or (route.get("inference_engine") or "offline") == "offline":
        return still_base_need(offline_key=route.get("offline_model_key") or "zimage-turbo")
    return still_base_need(comfy_tag=route.get("comfy_model_tag") or ("flux-dev" if family == "flux" else "sdxl"))


def _strength_model(route: dict) -> str:
    """The model name the strength is looked up by for ``route``."""
    return (
        route.get("offline_model_key")
        or route.get("comfy_model_tag")
        or (route.get("family") or "").lower()
        or "zimage-turbo"
    )


def cast_strength_start(subject_ids: Sequence[int], image_model: Optional[str] = None) -> Optional[dict]:
    """The Cast LoRA strength a render of these members starts at, as
    render_character_still would use it with no strength given: the Settings
    value for the LoRA's family, shared out when several LoRAs stack.

    Returns {"strength", "family"} or None when no member has a LoRA."""
    from backend.services.cast_lock import resolve_lora_strength, stacked_lora_strength
    subjs = _subjects_from_ids(subject_ids)
    if not subjs:
        return None
    paths: list[str] = []
    try:
        from backend.services.cast_lora_selection import select_cast_loras, selected_lora_paths
        selection = select_cast_loras(subjs, image_model)
        if not selection.legacy:
            subjs = selection.subjects
            paths = list(selected_lora_paths(selection))
    except Exception as e:  # noqa: BLE001 - a refusal is the render's to report
        log.debug("cast strength start: selection skipped (%s)", e)
    if not paths:
        paths = [s.lora_path for s in subjs if getattr(s, "lora_path", None)]
    if not paths:
        return None
    route, _ = _cast_route(paths, subjs)
    model = _strength_model(route)
    strength = stacked_lora_strength(model, resolve_lora_strength(model, None), len(paths))
    return {"strength": round(float(strength), 2), "family": (route.get("family") or "").lower()}

# A cast render cannot follow a picture unless its LoRAs are for Z-Image.
CONTROL_CAST_REFUSAL = (
    "Following a picture works with Z-Image Turbo, and this character was trained for another model. "
    "Take the picture or the character out."
)


def cast_follows_picture(
    subject_ids: Sequence[int] | None, lora_paths: Sequence[str] | None, image_model: str | None = None,
) -> bool:
    """Whether a render of these members is a Z-Image one, which can follow a guide."""
    start = cast_strength_start(list(subject_ids or []), image_model)
    if start:
        return start["family"] == "zimage"
    route, err = _cast_route([p for p in lora_paths or [] if p], [])
    return not err and (route.get("family") or "").lower() == "zimage"


def render_character_still(
    prompt: str,
    *,
    subjects: Iterable | None = None,
    subject_ids: Sequence[int] | None = None,
    lora_paths: Sequence[str] | None = None,
    include_bible: bool = True,
    apply_subject_loras: bool = True,
    source: CharacterSource = "cast",
    width: int | None = None,
    height: int | None = None,
    steps: int | None = None,
    steps_explicit: bool = False,
    guidance: float | None = None,
    seed: int | None = None,
    negative_prompt: str = "",
    output_path: str | Path | None = None,
    lora_strength: float | None = None,
    style: str = "realistic",
    enhance: str = "none",
    keep_pipeline: bool = True,
    hold_gpu: bool = False,
    image_model: str | None = None,
    should_stop: Callable[[], bool] | None = None,
    extra_loras: Sequence[dict] | None = None,
    control: dict | None = None,
) -> StillResult:
    """Render one identity-locked still. Never raises — returns StillResult.

    ``extra_loras`` (``{"path", "strength"}`` each) are LoRAs the person picked
    besides the cast (image_lora_choices): they load after the cast's, each at
    its own strength, and never count as cast. With no cast they alone decide
    the model the still renders on, by their sidecars.

    ``apply_subject_loras=False`` still routes by subject/LoRA family but loads
    no adapters (Cast base sheet / explorative regen).

    ``image_model`` is the model the person picked (None or "auto" for none).
    Members holding LoRAs for several bases render with the one for that model,
    and the render is refused when a member has none; see
    ``cast_lora_selection``.

    ``should_stop`` ends the render once it answers True; the result then has
    ``metadata["stopped"]`` set.

    ``control`` is a guide the picture follows (ImageGenerationRequest.control),
    for members whose LoRAs are for Z-Image.
    """
    from backend.services.cast_lock import (
        apply_lock,
        full_body_lora_strength,
        resolve_lora_strength,
        stacked_lora_strength,
    )
    from backend.services.image_prompt_sanitize import sanitize_image_prompt
    from backend.services.media_model_registry import (
        get_profile,
        resolve_inference_for_loras,
        subject_base_model_id,
    )
    from backend.services.stills_defaults import resolve_stills_defaults

    base = sanitize_image_prompt(prompt or "") or (prompt or "").strip()
    subjs = list(subjects or [])
    if subject_ids and not subjs:
        subjs = _subjects_from_ids(subject_ids)

    if subjs:
        from backend.services.cast_lora_selection import CastLoraRefusal, select_cast_loras
        try:
            selection = select_cast_loras(subjs, image_model, pin_paths=list(lora_paths or []))
        except CastLoraRefusal as e:
            return StillResult(
                success=False,
                error=str(e),
                prompt_used=base,
                metadata={"source": source, "subject_ids": list(subject_ids or [])},
            )
        except Exception as e:
            log.warning("Cast LoRA selection failed (%s); using default LoRAs", e)
            selection = None
        if selection is not None and not selection.legacy:
            subjs = selection.subjects
            # Paths passed for these same members are a fallback for a failed
            # member lookup; the selection has already chosen theirs.
            lora_paths = [
                p for p in (lora_paths or [])
                if (p or "").strip() not in selection.member_paths
            ]

    from backend.services.character_generator_service import asks_full_body
    full_body = asks_full_body(base)
    paths: list[str] = []
    lock = ""
    if apply_subject_loras:
        paths, lock = _loras_and_lock(
            subjects=subjs,
            subject_ids=None,
            lora_paths=lora_paths,
            include_bible=include_bible,
            full_body=full_body,
        )
    elif lora_paths:
        # Explicit paths only when caller forces adapters without subject lock.
        paths = [p.strip() for p in lora_paths if (p or "").strip()]

    # Cast was requested but nothing resolved — never silently render generic T2I.
    cast_requested = bool(subject_ids) or bool(lora_paths) or bool(subjects)
    if apply_subject_loras and cast_requested and not paths:
        return StillResult(
            success=False,
            error=(
                "Cast identity failed: no LoRA paths resolved from subject_ids/paths "
                "(check train status, app context, and lora_path on the subject)."
            ),
            prompt_used=base,
            metadata={
                "source": source,
                "subject_ids": list(subject_ids or []),
                "loras": list(lora_paths or []),
            },
        )

    final_prompt = apply_lock(base, lock, full_body=full_body) if lock else base
    if not final_prompt:
        return StillResult(success=False, error="Empty prompt after sanitize", metadata={"source": source})

    # The cast's strength is worked out from the cast alone; the picked LoRAs
    # join the stack afterwards with their own.
    cast_count = len(paths)
    extra_scales: dict[str, float] = {}
    for row in extra_loras or []:
        extra_path = str((row or {}).get("path") or "").strip()
        if not extra_path or extra_path in paths:
            continue
        paths.append(extra_path)
        if row.get("strength") is not None:
            extra_scales[extra_path] = float(row["strength"])

    route, route_error = _cast_route(paths, subjs)
    if route_error:
        return StillResult(
            success=False,
            error=f"LoRA family resolve failed: {route_error}",
            prompt_used=final_prompt,
            metadata={"source": source, "loras": paths},
        )
    family = (route.get("family") or "zimage").lower()
    engine = (route.get("inference_engine") or "offline").lower()
    if family == "zimage":
        # Z-Image defaults to the offline Diffusers pipeline, but that path is
        # CUDA-only. On Apple Silicon (MPS) route through ComfyUI when the
        # operator opts in via GUAARDVARK_ZIMAGE_USE_COMFYUI=1.
        # Only the offline pipeline follows a guide.
        engine = "comfy" if _zimage_via_comfyui_enabled() and not control else "offline"
    elif control:
        return StillResult(
            success=False,
            error=CONTROL_CAST_REFUSAL,
            prompt_used=final_prompt,
            metadata={"source": source, "loras": paths},
        )

    if lock and include_bible and apply_subject_loras:
        lock = _lock_for_model(subjs, base, family, engine, route, full_body)
        final_prompt = apply_lock(base, lock, full_body=full_body)

    strength_model = _strength_model(route)
    strength = resolve_lora_strength(strength_model, lora_strength)
    if lora_strength is None:
        # A strength the caller set is used as given; the default is shared out
        # when several LoRAs stack.
        strength = stacked_lora_strength(strength_model, strength, cast_count)
        if full_body:
            strength = full_body_lora_strength(strength_model, strength)

    from backend.services.image_render_limits import resolve_canvas, strict_limits_enabled
    strict = strict_limits_enabled()
    defaults_model = route.get("offline_model_key") or route.get("comfy_model_tag") or "auto"
    if engine == "comfy" and route.get("comfy_model_tag"):
        # A ComfyUI base samples from its own row (FLUX-dev 28 steps / 3.5).
        defaults_model = route["comfy_model_tag"]
    defaults = resolve_stills_defaults(
        defaults_model,
        width=width,
        height=height,
        steps=steps,
        steps_explicit=steps_explicit,
        guidance=guidance,
    )
    w = int(width if width else defaults["width"])
    h = int(height if height else defaults["height"])
    st = int(defaults["steps"])
    g = float(guidance if guidance is not None else defaults["guidance"])

    dest = Path(output_path) if output_path else Path(tempfile.gettempdir()) / (
        f"char_still_{source}_{int(time.time() * 1000)}.png"
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    meta = {
        "source": source,
        "steps": st,
        "steps_requested": defaults["steps_requested"],
        "steps_notice": defaults["steps_notice"],
        "family": family,
        "engine": engine,
        "base_model_id": route.get("base_model_id"),
        "loras": paths,
        "lora_strength": strength,
        **({"lora_strengths": dict(extra_scales)} if extra_scales else {}),
        "lock_prefix": lock,
        "include_bible": include_bible,
    }

    try:
        if engine == "offline":
            from backend.services.offline_image_generator import (
                ImageGenerationRequest,
                get_image_generator,
            )
            gen = get_image_generator()
            result = gen.generate_image(ImageGenerationRequest(
                prompt=final_prompt,
                negative_prompt=negative_prompt or "",
                width=w,
                height=h,
                num_inference_steps=st,
                steps_explicit=steps_explicit,
                guidance_scale=g,
                style=style,
                seed=seed,
                model=route.get("offline_model_key") or "zimage-turbo",
                auto_enhance=enhance not in (None, "none", False),
                enhance_mode="offline" if enhance == "offline" else "picks",
                restore_faces=False,
                enhance_anatomy=False,
                enhance_faces=False,
                enhance_hands=False,
                loras=list(paths) if paths else None,
                lora_scale=strength,
                lora_scales=extra_scales or None,
                keep_pipeline_loaded=keep_pipeline,
                should_stop=should_stop,
                control=control,
            ))
            st = (getattr(result, "metadata", None) or {}).get("steps", st)
            meta["steps"] = st
            if (getattr(result, "metadata", None) or {}).get("stopped"):
                meta["stopped"] = True
            if not result.success or not result.image_path:
                return StillResult(
                    success=False,
                    error=result.error or "offline character still failed",
                    prompt_used=final_prompt,
                    model_used=route.get("offline_model_key") or "zimage-turbo",
                    width=w,
                    height=h,
                    steps=st,
                    guidance=g,
                    generation_time=time.time() - t0,
                    metadata=meta,
                )
            src = Path(result.image_path)
            if src.resolve() != dest.resolve():
                shutil.copy2(str(src), str(dest))
            return StillResult(
                success=True,
                image_path=str(dest),
                seed_used=result.seed_used if hasattr(result, "seed_used") else seed,
                model_used=f"{route.get('base_model_id') or 'zimage-turbo'}+lora",
                prompt_used=final_prompt,
                negative_used=negative_prompt or "",
                width=w,
                height=h,
                steps=st,
                guidance=g,
                enhance_mode=enhance or "none",
                generation_time=time.time() - t0,
                metadata=meta,
            )

        # Comfy SDXL / FLUX / Z-Image (Z-Image only when opted in via
        # GUAARDVARK_ZIMAGE_USE_COMFYUI=1 — the offline path is CUDA-only).
        from backend.services.comfyui_image_generator import ComfyUIImageGenerator
        if family == "zimage":
            model_tag = "zimage"
        else:
            model_tag = route.get("comfy_model_tag") or ("flux-dev" if family == "flux" else "sdxl")
        # The resolved guidance, not the graph's own default of 7.0 (FLUX-dev's
        # FluxGuidance value is 3.5). Canvas limits stay behind strict mode.
        extra = {"cfg": g}
        if strict:
            w, h, _ = resolve_canvas(w, h, model_tag)
        gen = ComfyUIImageGenerator(lora_strength=strength, lora_strengths=extra_scales or None)
        if seed is None:
            # A fixed fallback seed returned the same picture for every repeat of a prompt.
            seed = random.randint(1, 2 ** 31 - 1)
        path = gen.generate_image(
            prompt=final_prompt,
            loras=list(paths) if paths else None,
            output_path=str(dest),
            width=w,
            height=h,
            seed=seed,
            steps=st if st > 0 else (8 if family == "zimage" else (20 if family == "flux" else 30)),
            steps_explicit=steps_explicit,
            model=model_tag,
            negative_prompt=negative_prompt or None,
            should_stop=should_stop,
            **extra,
        )
        st = getattr(gen, "last_steps", st)
        meta["steps"] = st
        if not path or not Path(path).is_file():
            return StillResult(
                success=False,
                error="Comfy character still missing after generation",
                prompt_used=final_prompt,
                model_used=model_tag,
                width=w,
                height=h,
                steps=st,
                guidance=g,
                generation_time=time.time() - t0,
                metadata=meta,
            )
        return StillResult(
            success=True,
            image_path=str(path),
            seed_used=seed,
            model_used=f"{route.get('base_model_id') or model_tag}+lora",
            prompt_used=final_prompt,
            negative_used=negative_prompt or "",
            width=w,
            height=h,
            steps=st,
            guidance=g,
            enhance_mode=enhance or "none",
            generation_time=time.time() - t0,
            metadata=meta,
        )
    except RenderStopped:
        meta["stopped"] = True
        return StillResult(
            success=False,
            error="Stopped before the image finished; nothing was saved.",
            prompt_used=final_prompt,
            generation_time=time.time() - t0,
            metadata=meta,
        )
    except Exception as e:
        log.exception("render_character_still failed (source=%s): %s", source, e)
        return StillResult(
            success=False,
            error=str(e),
            prompt_used=final_prompt,
            generation_time=time.time() - t0,
            metadata=meta,
        )


def render_character_stills(
    prompts: list[str],
    **kwargs,
) -> list[StillResult]:
    """Convenience: one ``render_character_still`` per prompt (shared LoRA args)."""
    return [render_character_still(p, **kwargs) for p in (prompts or [])]
