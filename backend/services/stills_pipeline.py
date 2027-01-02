"""Unified stills generation façade (chat / CLI / batch).

Callers collect intent only — they must not invent different defaults for size,
steps, CFG, enhance, or model. All stills go through ``run_stills_pipeline``.

Internal ladder:
  1. sanitize_image_prompt
  2. resolve model (shared active image model when auto)
  3. resolve W/H/steps/CFG via stills_defaults
  4. resolve enhance mode (verbatim → none)
  5. director rewrite if enhance=director
  6. resolve negatives
  7. OfflineImageGenerator.generate_image (or Comfy for FLUX when requested)
  8. return StillResult with prompt_used / sampling
"""
from __future__ import annotations

import logging
import random
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from backend.services.gpu_resource_policy import RenderStopped

logger = logging.getLogger(__name__)

Source = Literal["chat", "cli", "batch", "discord", "video", "smoke", "agent", "infographic"]


def zimage_via_comfyui_enabled() -> bool:
    """True when Z-Image stills render through ComfyUI instead of the offline
    Diffusers pipeline (``GUAARDVARK_ZIMAGE_USE_COMFYUI`` truthy).

    Single source of truth: ``character_still_pipeline``,
    ``character_generation_tasks``, ``batch_image_generator`` and
    ``comfyui_image_generator`` all delegate here, so renaming the flag updates
    every routing site at once.

    Off by default. The offline Z-Image pipeline runs on CUDA and on Apple
    Silicon (MPS, in bf16; ``OfflineImageGenerator`` refuses only the CPU). The
    flag is for machines where a ComfyUI install should do the Z-Image work
    instead: it already has the Z-Image weights, so nothing is downloaded twice,
    or the offline pipeline cannot run there. With it on, Cast and user-catalog
    LoRAs render on the ComfyUI Z-Image graph too (``comfyui_zimage_lora``).
    """
    _v = os.environ.get("GUAARDVARK_ZIMAGE_USE_COMFYUI", "").strip().lower()
    return _v in ("1", "true", "yes", "on")


def configured_auto_model() -> str | None:
    """The catalog key an Auto still renders with when a Stills model was chosen
    in Settings > Generation and it can run here; None leaves Auto to the offline
    router's per-card pick (OfflineImageGenerator.configured_default_for_auto
    logs why)."""
    try:
        from backend.services.offline_image_generator import get_image_generator
        return get_image_generator().configured_default_for_auto()
    except Exception as e:  # noqa: BLE001
        logger.debug("Stills default not consulted for Auto: %s", e)
        return None


def auto_render_model(prompt: str = "") -> str | None:
    """The catalog key an Auto still of ``prompt`` renders with on this machine:
    the Settings choice when it can run, else the offline router's pick. None
    when nothing is installed or the generator cannot say."""
    preferred = configured_auto_model()
    if preferred:
        return preferred
    try:
        from backend.services.offline_image_generator import get_image_generator
        return get_image_generator()._auto_select_model(prompt or "") or None
    except Exception as e:  # noqa: BLE001
        logger.debug("Auto's model not known before the render: %s", e)
        return None


@dataclass
class StillResult:
    success: bool
    image_path: Optional[str] = None
    image_url: Optional[str] = None
    seed_used: Optional[int] = None
    model_used: str = ""
    prompt_used: str = ""
    negative_used: str = ""
    width: int = 0
    height: int = 0
    steps: int = 0
    guidance: float = 0.0
    enhance_mode: str = "none"
    generation_time: float = 0.0
    error: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "image_path": self.image_path,
            "image_url": self.image_url,
            "seed_used": self.seed_used,
            "model_used": self.model_used,
            "prompt_used": self.prompt_used,
            "negative_used": self.negative_used,
            "width": self.width,
            "height": self.height,
            "steps": self.steps,
            "guidance": self.guidance,
            "enhance_mode": self.enhance_mode,
            "generation_time": self.generation_time,
            "error": self.error,
            "metadata": self.metadata,
        }


def _stopped_still(prompt: str, enhance_mode: str, **sampling) -> StillResult:
    """The result for a still the caller stopped before it finished."""
    return StillResult(
        success=False,
        error="Stopped before the image finished; nothing was saved.",
        prompt_used=prompt,
        enhance_mode=enhance_mode,
        metadata={"stopped": True},
        **sampling,
    )


def finish_still(still, *, restore_faces: bool = False, face_restoration_weight: float = 0.5,
                 remove_background: bool = False):
    """Face restoration and background removal for a still rendered outside the
    offline generator (ComfyUI, Cast), which applies them itself. ``still`` is
    any result with success, image_path and error; a step that was asked for
    and did not run makes it a failure that keeps the picture's path."""
    if not (restore_faces or remove_background) or not still.success or not still.image_path:
        return still
    from backend.services.offline_image_generator import PostProcessFailed, post_process_file
    try:
        face_meta = post_process_file(
            still.image_path, restore_faces=restore_faces,
            face_restoration_weight=face_restoration_weight, remove_background=remove_background)
    except PostProcessFailed as e:
        still.success = False
        still.error = f"{e} The picture without it is at {still.image_path}."
        return still
    if face_meta is not None:
        still.metadata = {**(still.metadata or {}), "face_restoration": face_meta}
    return still


def run_stills_pipeline(
    prompts: list[str],
    *,
    model: str = "auto",
    width: int | None = None,
    height: int | None = None,
    steps: int | None = None,
    steps_explicit: bool = False,
    guidance: float | None = None,
    style: str = "realistic",
    negative_prompt: str = "",
    seed: int | None = None,
    source: Source = "chat",
    enhance: str | None = None,
    director: bool = False,
    auto_enhance: bool | None = None,
    verbatim: bool | None = None,
    loras: list[str] | None = None,
    lora_scale: float = 1.0,
    lora_scales: dict[str, float] | None = None,
    keep_pipeline: bool = False,
    output: Literal["chat_copy", "batch_dir", "path", "none"] = "path",
    output_dir: Path | str | None = None,
    content_preset: str | None = None,
    enhance_anatomy: bool = True,
    enhance_faces: bool = True,
    enhance_hands: bool = True,
    restore_faces: bool = False,
    face_restoration_weight: float = 0.5,
    remove_background: bool = False,
    extra_guidance: str | None = None,
    hold_gpu: bool = True,
    replace_legacy_sd_markers: bool = True,
    allow_model_download: bool = False,
    should_stop: Callable[[], bool] | None = None,
    control: dict | None = None,
) -> list[StillResult]:
    """Generate one or more stills with shared policy. Never raises for per-prompt failures.

    ``should_stop`` is asked before each still and while it renders; once it
    answers True the render in flight ends, the stills not yet started are
    skipped, and each of those results has ``metadata["stopped"]`` set.

    ``control`` is a guide every still follows (ImageGenerationRequest.control);
    a model that cannot follow one is refused.
    """
    from backend.services.image_prompt_sanitize import sanitize_image_prompt
    from backend.services.stills_defaults import fit_auto_canvas, resolve_stills_defaults
    from backend.services.stills_policy import (
        apply_enhance_to_prompts,
        auto_enhance_flag,
        resolve_enhance_mode,
        resolve_stills_negative,
    )

    if verbatim is None:
        try:
            from backend.services.media_director import verbatim_prompts_enabled
            verbatim = bool(verbatim_prompts_enabled())
        except Exception:
            verbatim = False

    cleaned: list[str] = []
    for p in prompts or []:
        s = sanitize_image_prompt(p)
        if s:
            cleaned.append(s)
    if not cleaned:
        return [StillResult(success=False, error="No valid prompts after sanitize")]

    # Before any model loads: a finish that cannot run here is refused with
    # what to install, on every route.
    from backend.services.offline_image_generator import post_process_refusal
    refused = post_process_refusal(restore_faces, remove_background)
    if refused:
        return [StillResult(success=False, error=refused, prompt_used=p,
                            metadata={"error_kind": "model_not_installed"}) for p in cleaned]

    # Auto is resolved here, so the settings, the RAM price and the engine below are
    # those of the model that renders. The router picks per prompt; prompts it sends
    # to different models are rendered as separate calls.
    if (model or "").strip().lower() in ("", "auto"):
        picks = [auto_render_model(p) for p in cleaned]
        if len(set(picks)) > 1:
            made: list[StillResult] = []
            for text, pick in zip(cleaned, picks):
                w, h = fit_auto_canvas(pick, width, height) if pick else (width, height)
                made += run_stills_pipeline(
                    [text], model=pick or "auto", width=w, height=h, steps=steps,
                    steps_explicit=steps_explicit, guidance=guidance, style=style,
                    negative_prompt=negative_prompt, seed=seed, source=source, enhance=enhance,
                    director=director, auto_enhance=auto_enhance, verbatim=verbatim, loras=loras,
                    lora_scale=lora_scale, lora_scales=lora_scales, keep_pipeline=keep_pipeline,
                    output=output, output_dir=output_dir, content_preset=content_preset,
                    enhance_anatomy=enhance_anatomy, enhance_faces=enhance_faces,
                    enhance_hands=enhance_hands, restore_faces=restore_faces,
                    face_restoration_weight=face_restoration_weight,
                    remove_background=remove_background, extra_guidance=extra_guidance,
                    hold_gpu=hold_gpu, replace_legacy_sd_markers=replace_legacy_sd_markers,
                    allow_model_download=allow_model_download, should_stop=should_stop,
                    control=control,
                )
            return made
        if picks[0]:
            logger.info("stills_pipeline: Auto renders with %r (%s)", picks[0], source)
            model = picks[0]
            width, height = fit_auto_canvas(model, width, height)

    # "comfyui" / "comfy" is a generic selector: the actual engine (Z-Image,
    # FLUX-dev, FLUX-schnell) is chosen from the live ComfyUI. Resolve it once
    # here so family defaults (steps / canvas / prompt style) come from the
    # engine's real family instead of a static "comfyui" row, which cannot carry
    # the right step count for all three (9 steps is fine for Z-Image Turbo but
    # badly under-resolves FLUX-dev, whose family default is 28). Explicit caller
    # values still win inside resolve_stills_defaults.
    comfy_choice: tuple[str, str] | None = None
    family_model = model
    if (model or "").strip().lower() in ("comfyui", "comfy"):
        comfy_choice = _comfyui_backend_choice()
        if comfy_choice is not None:
            family_model = _COMFYUI_ENGINE_FAMILY.get(comfy_choice[0], "comfyui")

    enhance_mode = resolve_enhance_mode(
        enhance=enhance,
        director=director,
        auto_enhance=auto_enhance,
        verbatim=verbatim,
        model=family_model,
    )

    # Director rewrite (batch-level director already applied: pass enhance=none).
    # Each entry is (prompt, enhance_mode, auto_enhance) for one still.
    if enhance_mode == "director":
        directed = apply_enhance_to_prompts(
            cleaned, enhance_mode="director", style=style, extra_guidance=extra_guidance,
            model=family_model,
        )
        # A rewritten prompt is already a full visual prompt, so no words are
        # added to it. One the director handed back unchanged gets the person's
        # picks, unless the caller turned them off.
        fallback_auto = auto_enhance is not False
        fallback_mode = "picks" if fallback_auto else "none"
        plan: list[tuple[str, str, bool]] = []
        for original, new in zip(cleaned, directed):
            new = (new or "").strip()
            if new and new != original.strip():
                plan.append((new, "director", False))
            else:
                plan.append((original, fallback_mode, fallback_auto))
        if not any(mode == "director" for _, mode, _ in plan):
            logger.warning(
                "stills_pipeline: the director rewrote none of %d prompt(s); "
                "they render with enhance=%s", len(plan), fallback_mode,
            )
    else:
        plan = [(p, enhance_mode, auto_enhance_flag(enhance_mode)) for p in cleaned]

    defaults = resolve_stills_defaults(
        family_model,
        width=width,
        height=height,
        steps=steps,
        steps_explicit=steps_explicit,
        guidance=guidance,
        replace_legacy_sd_markers=replace_legacy_sd_markers,
    )
    w = int(defaults["width"])
    h = int(defaults["height"])
    st = int(defaults["steps"])
    g = float(defaults["guidance"])
    model_id = (model or "auto").strip() or "auto"

    # A director request still attaches the base quality negatives (not empty).
    neg = resolve_stills_negative(
        negative_prompt, enhance_mode="offline" if enhance_mode == "director" else enhance_mode,
        style=style, model=model_id,
    )

    results: list[StillResult] = []
    for prompt_text, prompt_mode, prompt_auto_enhance in plan:
        if should_stop is not None and should_stop():
            results.append(_stopped_still(prompt_text, prompt_mode, width=w, height=h, steps=st, guidance=g))
            continue
        results.append(
            _generate_one(
                prompt=prompt_text,
                negative=neg,
                model=model_id,
                comfy_choice=comfy_choice,
                width=w,
                height=h,
                steps=st,
                steps_explicit=steps_explicit,
                guidance=g,
                style=style,
                seed=seed,
                source=source,
                enhance_mode=prompt_mode,
                auto_enhance=prompt_auto_enhance,
                loras=loras,
                lora_scale=lora_scale,
                lora_scales=lora_scales,
                keep_pipeline=keep_pipeline,
                output=output,
                output_dir=output_dir,
                content_preset=content_preset,
                enhance_anatomy=enhance_anatomy,
                enhance_faces=enhance_faces,
                enhance_hands=enhance_hands,
                restore_faces=restore_faces,
                face_restoration_weight=face_restoration_weight,
                remove_background=remove_background,
                hold_gpu=hold_gpu,
                allow_model_download=allow_model_download,
                should_stop=should_stop,
                control=control,
            )
        )
    for result in results:
        result.metadata.update(
            steps=result.steps,
            steps_requested=defaults["steps_requested"],
            steps_notice=defaults["steps_notice"],
        )
    return results


def _generate_one(
    *,
    prompt: str,
    negative: str,
    model: str,
    comfy_choice: tuple[str, str] | None = None,
    width: int,
    height: int,
    steps: int,
    steps_explicit: bool,
    guidance: float,
    style: str,
    seed: int | None,
    source: Source,
    enhance_mode: str,
    auto_enhance: bool,
    loras: list[str] | None,
    lora_scale: float,
    lora_scales: dict[str, float] | None = None,
    keep_pipeline: bool,
    output: str,
    output_dir: Path | str | None,
    content_preset: str | None,
    enhance_anatomy: bool,
    enhance_faces: bool,
    enhance_hands: bool,
    restore_faces: bool,
    face_restoration_weight: float,
    remove_background: bool,
    hold_gpu: bool,
    allow_model_download: bool = False,
    should_stop: Callable[[], bool] | None = None,
    control: dict | None = None,
) -> StillResult:
    from backend.services.offline_image_generator import (
        ImageGenerationRequest,
        get_image_generator,
    )

    # ComfyUI stills families (FLUX, Qwen-Image 2.1) are a separate engine; the
    # offline path is the default. "comfyui" / "comfy" is a generic ComfyUI
    # backend selector: auto-pick an installed engine (Z-Image when
    # GUAARDVARK_ZIMAGE_USE_COMFYUI=1, else FLUX).
    from backend.services.user_model_families import comfy_t2i_family
    mid = (model or "").lower()
    finish = dict(restore_faces=restore_faces, face_restoration_weight=face_restoration_weight,
                  remove_background=remove_background)
    if control and (comfy_t2i_family(model) or mid in ("comfyui", "comfy")):
        return StillResult(
            success=False, prompt_used=prompt, enhance_mode=enhance_mode,
            error="Following a picture works with Z-Image Turbo. Pick it as the model, or take the picture out.",
        )
    if comfy_t2i_family(model):
        return finish_still(_generate_comfy_flux(
            prompt=prompt, negative=negative, model=model,
            width=width, height=height, steps=steps, guidance=guidance,
            steps_explicit=steps_explicit,
            seed=seed, enhance_mode=enhance_mode, output=output, output_dir=output_dir,
            hold_gpu=hold_gpu, should_stop=should_stop,
        ), **finish)
    if mid in ("comfyui", "comfy"):
        # run_stills_pipeline resolves the engine once and hands it down so the
        # dispatched engine cannot disagree with the family defaults it used.
        # Fall back to a live probe for any caller that skipped that façade.
        choice = comfy_choice if comfy_choice is not None else _comfyui_backend_choice()
        if choice is None:
            return StillResult(
                success=False,
                error=(
                    "ComfyUI is not reachable or has no installed image engine. "
                    "Start the ComfyUI plugin and install Z-Image or FLUX assets first "
                    "(Z-Image also needs GUAARDVARK_ZIMAGE_USE_COMFYUI=1)."
                ),
                prompt_used=prompt,
                enhance_mode=enhance_mode,
            )
        engine, comfy_model = choice
        if engine == "zimage":
            return finish_still(_generate_comfy_zimage(
                prompt=prompt, negative=negative, model=f"comfyui ({engine})",
                width=width, height=height, steps=steps, guidance=guidance,
                seed=seed, enhance_mode=enhance_mode, output=output, output_dir=output_dir,
                should_stop=should_stop,
            ), **finish)
        return finish_still(_generate_comfy_flux(
            prompt=prompt, negative=negative, model=f"comfyui ({engine})",
            width=width, height=height, steps=steps, steps_explicit=steps_explicit,
            guidance=guidance,
            seed=seed, enhance_mode=enhance_mode, output=output, output_dir=output_dir,
            comfy_model=comfy_model, should_stop=should_stop,
        ), **finish)

    try:
        generator = get_image_generator()
    except Exception as e:
        return StillResult(success=False, error=f"Image generator unavailable: {e}", prompt_used=prompt)

    if not getattr(generator, "service_available", True):
        return StillResult(
            success=False,
            error="Image generation service not available (diffusion deps / GPU).",
            prompt_used=prompt,
            enhance_mode=enhance_mode,
        )

    # Offline route: a model that is not installed is refused before the GPU
    # session below, which would otherwise evict the chat model to make room.
    if not allow_model_download:
        missing = generator.missing_model_message(model)
        if missing:
            return StillResult(success=False, error=missing, prompt_used=prompt,
                               enhance_mode=enhance_mode)

    request = ImageGenerationRequest(
        prompt=prompt,
        negative_prompt=negative,
        width=width,
        height=height,
        num_inference_steps=steps,
        steps_explicit=steps_explicit,
        guidance_scale=guidance,
        style=style,
        seed=seed,
        model=model,
        content_preset=content_preset,
        auto_enhance=auto_enhance,
        enhance_mode="offline" if enhance_mode == "offline" else "picks",
        enhance_anatomy=enhance_anatomy,
        enhance_faces=enhance_faces,
        enhance_hands=enhance_hands,
        restore_faces=restore_faces,
        face_restoration_weight=face_restoration_weight,
        remove_background=remove_background,
        keep_pipeline_loaded=keep_pipeline,
        loras=loras,
        lora_scale=lora_scale,
        lora_scales=lora_scales,
        allow_model_download=allow_model_download,
        should_stop=should_stop,
        control=control,
    )

    try:
        if hold_gpu:
            from backend.services.gpu_resource_policy import (
                GpuWaitStopped, gpu_session, gpu_session_when_free,
            )
            from backend.services.job_operation_gate import GpuBusyError, GpuCapacityError, SystemRamCapacityError
            from backend.services.job_types import JobKind

            # Resolution-aware estimates + compositor reserve (2026-08-04 client box
            # 2048² incident): admission must price the requested canvas, and
            # diffusers-image sessions hold back the desktop's VRAM share.
            from backend.services.gpu_resource_policy import compositor_vram_reserve_mb
            ram_est = (
                generator._ram_estimate_gb(model, width, height)
                if hasattr(generator, "_ram_estimate_gb") else 10.0
            )
            if control:
                ram_est += generator._control_ram_gb(control)
            vram_est = (
                generator._vram_estimate_mb(model, width, height)
                if hasattr(generator, "_vram_estimate_mb") else 11000
            )
            op_id = f"stills_{source}_{uuid.uuid4().hex[:8]}"
            session_kwargs = dict(
                evict_ollama=True,
                vram_estimate_mb=vram_est,
                ram_estimate_gb=ram_est,
                require_fit=True,
                cross_process=True,
                vram_reserve_mb=compositor_vram_reserve_mb(),
            )
            # A chat turn or a tool job queues behind a render that holds the
            # card, with a status line, as the edit tools do; any other caller
            # gets the immediate refusal.
            from backend.tools.image_tools import _chat_gpu_wait
            gpu_wait = _chat_gpu_wait()
            if gpu_wait and gpu_wait.get("wait_s"):
                claim = gpu_session_when_free(
                    JobKind.VIDEO_RENDER, op_id, wait_s=gpu_wait["wait_s"],
                    on_wait=gpu_wait["on_wait"], should_stop=gpu_wait["should_stop"],
                    **session_kwargs,
                )
            else:
                claim = gpu_session(JobKind.VIDEO_RENDER, op_id, on_busy="raise", **session_kwargs)
            try:
                with claim:
                    gen_result = generator.generate_image(request)
            except GpuWaitStopped:
                return _stopped_still(
                    prompt, enhance_mode, width=width, height=height, steps=steps, guidance=guidance,
                )
            except GpuBusyError as busy:
                logger.warning("stills admission refused (%s): %s", source, busy)
                # A need this machine can never meet is not a busy GPU.
                if isinstance(busy, SystemRamCapacityError):
                    refusal = str(busy)
                elif isinstance(busy, GpuCapacityError):
                    refusal = (
                        "This image model needs more graphics memory than this card can give it. "
                        "Pick a lighter image model."
                    )
                else:
                    refusal = "GPU is busy with another render right now — try again in a moment."
                return StillResult(
                    success=False,
                    error=refusal,
                    prompt_used=prompt,
                    enhance_mode=enhance_mode,
                    width=width,
                    height=height,
                    steps=steps,
                    guidance=guidance,
                )
        else:
            # Batch path often holds gpu_session at batch level + adopt_gpu_session
            gen_result = generator.generate_image(request)
    except Exception as e:
        logger.error("stills_pipeline generate failed: %s", e, exc_info=True)
        return StillResult(
            success=False,
            error=str(e),
            prompt_used=prompt,
            enhance_mode=enhance_mode,
        )
    finally:
        if not keep_pipeline:
            try:
                if hasattr(generator, "_unload_pipeline"):
                    generator._unload_pipeline()
                import gc
                gc.collect()
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

    prompt_used = getattr(gen_result, "prompt_used", None) or prompt
    neg_used = getattr(gen_result, "negative_prompt_used", None) or negative
    actual_steps = (getattr(gen_result, "metadata", None) or {}).get("steps", request.num_inference_steps)
    base = StillResult(
        success=bool(gen_result.success),
        image_path=gen_result.image_path,
        seed_used=gen_result.seed_used,
        model_used=gen_result.model_used or model,
        prompt_used=prompt_used,
        negative_used=neg_used,
        width=width,
        height=height,
        steps=actual_steps,
        guidance=guidance,
        enhance_mode=enhance_mode,
        generation_time=float(getattr(gen_result, "generation_time", 0) or 0),
        error=gen_result.error if not gen_result.success else None,
        metadata={"source": source},
    )
    if (getattr(gen_result, "metadata", None) or {}).get("stopped"):
        base.metadata["stopped"] = True

    if not gen_result.success or not gen_result.image_path:
        return base

    # Optional copy into chat outputs registry path
    if output == "chat_copy":
        try:
            from backend.config import OUTPUT_DIR
            out = Path(OUTPUT_DIR) / "generated_images"
            out.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            name = f"gen_{ts}_{uuid.uuid4().hex[:8]}.png"
            dest = out / name
            shutil.copy2(gen_result.image_path, dest)
            try:
                if os.path.exists(gen_result.image_path):
                    os.unlink(gen_result.image_path)
            except Exception:
                pass
            base.image_path = str(dest)
            base.image_url = f"/api/outputs/generated_images/{name}"
        except Exception as e:
            logger.warning("stills_pipeline chat_copy failed: %s", e)
    elif output == "batch_dir" and output_dir:
        # Caller (batch) owns final naming; leave path as generator wrote it
        pass

    return base


def _generate_comfy_flux(
    *,
    prompt: str,
    negative: str,
    model: str,
    width: int,
    height: int,
    steps: int,
    steps_explicit: bool = False,
    guidance: float,
    seed: int | None,
    enhance_mode: str,
    output: str,
    output_dir: Path | str | None,
    comfy_model: str | None = None,
    hold_gpu: bool = False,
    should_stop: Callable[[], bool] | None = None,
) -> StillResult:
    # The caller's model tag chooses the graph (upstream #218): "flux" + "dev" is
    # the FLUX-dev graph, plain "flux" the schnell GGUF branch, "qwen-image-21"
    # the Qwen-Image 2.1 graph, "moss-image" the MOSS-Image graph. The generic ``comfyui`` selector passes the
    # engine it resolved via ``comfy_model`` so dispatch matches the family
    # defaults it was resolved from. A user-added model resolves to its family's
    # graph with its own UNET file.
    model_tag = comfy_model or model
    unet_kwargs: dict = {}
    target = _user_comfy_target(model) if comfy_model is None else None
    if target and target.get("unet"):
        model_tag = target["tag"]
        if target["family"] == "qwen-image-21":
            unet_kwargs["qwen21_unet"] = target["unet"]
        elif target["family"] == "moss-image":
            unet_kwargs["moss_unet"] = target["unet"]
        elif target["family"] == "flux3-klein":
            unet_kwargs["flux3_unet"] = target["unet"]
        elif target["family"] == "ideogram4":
            unet_kwargs["ideogram4_unet"] = target["unet"]
        elif model_tag == "flux-schnell":
            unet_kwargs["flux_unet"] = target["unet"]
        else:
            unet_kwargs["flux_dev_unet"] = target["unet"]
    try:
        from backend.services.comfyui_image_generator import ComfyUIImageGenerator
        from backend.services.image_render_limits import resolve_canvas, strict_limits_enabled
        if strict_limits_enabled():
            # FLUX's ~2 MP design range applies here too; the offline path and
            # the Studio batch already clamp, this path sent the size as asked.
            width, height, _ = resolve_canvas(width, height, model)
        gen = ComfyUIImageGenerator(**unet_kwargs)
        out_path = None
        if output_dir:
            out_path = str(Path(output_dir) / f"flux_{uuid.uuid4().hex[:8]}.png")
        if seed is None:
            # A fixed fallback seed returned the same picture for every repeat of a prompt.
            seed = random.randint(1, 2 ** 31 - 1)
        path = gen.generate_image(
            prompt=prompt,
            output_path=out_path or str(Path("/tmp") / f"flux_{uuid.uuid4().hex[:8]}.png"),
            width=width,
            height=height,
            negative_prompt=negative or None,
            seed=seed,
            model=model_tag,
            steps=steps,
            steps_explicit=steps_explicit,
            cfg=guidance,
            admit_vram_mb=_comfy_admission_mb(model_tag) if hold_gpu else None,
            should_stop=should_stop,
        )
        url = None
        if output == "chat_copy" and path:
            try:
                from backend.config import OUTPUT_DIR
                out = Path(OUTPUT_DIR) / "generated_images"
                out.mkdir(parents=True, exist_ok=True)
                name = f"gen_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.png"
                dest = out / name
                shutil.copy2(path, dest)
                path = str(dest)
                url = f"/api/outputs/generated_images/{name}"
            except Exception:
                pass
        return StillResult(
            success=True,
            image_path=path,
            image_url=url,
            seed_used=seed,
            model_used=model,
            prompt_used=prompt,
            negative_used=negative,
            width=width,
            height=height,
            steps=getattr(gen, "last_steps", steps),
            guidance=guidance,
            enhance_mode=enhance_mode,
        )
    except RenderStopped:
        return _stopped_still(prompt, enhance_mode, width=width, height=height, steps=steps, guidance=guidance)
    except Exception as e:
        return StillResult(
            success=False,
            error=str(e),
            prompt_used=prompt,
            enhance_mode=enhance_mode,
            width=width,
            height=height,
            steps=steps,
            guidance=guidance,
        )


# Map a ComfyUI engine tag (from _comfyui_backend_choice) to its stills family
# so the generic "comfyui" selector can inherit that family's defaults.
_COMFYUI_ENGINE_FAMILY = {
    "zimage": "zimage",
    "flux-dev": "flux",
    "flux-schnell": "flux",
}


def _user_comfy_target(model: str | None) -> dict | None:
    """A user-added ComfyUI model's {family, tag, unet}; None for shipped ids,
    offline models and when the generator cannot be read."""
    from backend.services.user_image_models import is_user_model_id
    if not is_user_model_id(model or ""):
        return None
    try:
        from backend.services.offline_image_generator import get_image_generator
        from backend.services.user_image_models import comfy_t2i_target
        return comfy_t2i_target(get_image_generator(), model)
    except Exception as e:  # noqa: BLE001 — the graph then loads its registry file
        logger.debug("user comfy target for %r not resolved: %s", model, e)
        return None


def _comfy_admission_mb(model_tag: str | None) -> int | None:
    """The VRAM a chat render on ``model_tag`` is admitted at, the family's
    still price; None for the FLUX graphs, which chat has always queued
    without a claim."""
    from backend.services.user_model_families import comfy_t2i_family
    family = comfy_t2i_family(model_tag)
    if family not in ("qwen-image-21", "moss-image", "flux3-klein", "ideogram4", "minimax-h3-t2i"):
        return None
    from backend.services.image_render_limits import still_vram_mb
    return still_vram_mb(family, default=11000)


def _comfyui_backend_choice() -> tuple[str, str] | None:
    """Pick a usable ComfyUI image engine for /imagemodel comfyui.

    Returns (engine_label, comfy_model_tag) or None if ComfyUI is unreachable
    or has no supported image engine installed.
    """
    try:
        from backend.services.comfyui_image_generator import ComfyUIImageGenerator

        gen = ComfyUIImageGenerator()
        if not gen._available():
            return None

        # Z-Image-via-ComfyUI is the opt-in route, so the generic selector must
        # not silently turn it on: without GUAARDVARK_ZIMAGE_USE_COMFYUI the
        # Z-Image engine is skipped and the selector falls back to FLUX when the
        # live server has it.
        zimage_ok = zimage_via_comfyui_enabled()
        # Authoritative check against the live server's /object_info — this finds
        # engines on an external Comfy Desktop install as well as the bundled one.
        for engine in gen.comfyui_installed_engines():
            if engine == "zimage":
                if not zimage_ok:
                    continue
                return ("zimage", "zimage")
            if engine == "flux-dev":
                # The router passes over an engine Commercial-safe models refuses.
                from backend.services.video_model_registry import commercial_block_reason
                if commercial_block_reason("flux-dev"):
                    continue
                return ("flux-dev", "flux-dev")
            if engine == "flux-schnell":
                return ("flux-schnell", "flux")
        return None
    except Exception:
        return None


def _generate_comfy_zimage(
    *,
    prompt: str,
    negative: str,
    model: str,
    width: int,
    height: int,
    steps: int,
    guidance: float,
    seed: int | None,
    enhance_mode: str,
    output: str,
    output_dir: Path | str | None,
    should_stop: Callable[[], bool] | None = None,
) -> StillResult:
    try:
        from backend.services.comfyui_image_generator import ComfyUIImageGenerator

        gen = ComfyUIImageGenerator(model="zimage")
        out_path = None
        if output_dir:
            out_path = str(Path(output_dir) / f"zimage_{uuid.uuid4().hex[:8]}.png")
        tmp_dir = tempfile.gettempdir()

        # ComfyUI KSampler needs cfg >= 1.0; offline Z-Image uses CFG-free distilled.
        _cfg_default = float(os.environ.get("GUAARDVARK_ZIMAGE_CFG", "1.0"))
        cfg = float(guidance) if guidance is not None and float(guidance) >= 1.0 else _cfg_default

        if seed is None:
            # A fixed fallback seed returned the same picture for every repeat of a prompt.
            seed = random.randint(1, 2 ** 31 - 1)
        path = gen.generate_image(
            prompt=prompt,
            output_path=out_path or str(Path(tmp_dir) / f"zimage_{uuid.uuid4().hex[:8]}.png"),
            width=width,
            height=height,
            negative_prompt=negative or "",
            seed=seed,
            model="zimage",
            steps=steps,
            cfg=cfg,
            should_stop=should_stop,
        )
        url = None
        if output == "chat_copy" and path:
            try:
                from backend.config import OUTPUT_DIR
                out = Path(OUTPUT_DIR) / "generated_images"
                out.mkdir(parents=True, exist_ok=True)
                name = f"gen_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.png"
                dest = out / name
                shutil.copy2(path, dest)
                path = str(dest)
                url = f"/api/outputs/generated_images/{name}"
            except Exception:
                pass
        return StillResult(
            success=True,
            image_path=path,
            image_url=url,
            seed_used=seed,
            model_used=model,
            prompt_used=prompt,
            negative_used=negative,
            width=width,
            height=height,
            steps=steps,
            guidance=guidance,
            enhance_mode=enhance_mode,
        )
    except RenderStopped:
        return _stopped_still(prompt, enhance_mode, width=width, height=height, steps=steps, guidance=guidance)
    except Exception as e:
        return StillResult(
            success=False,
            error=str(e),
            prompt_used=prompt,
            enhance_mode=enhance_mode,
            width=width,
            height=height,
            steps=steps,
            guidance=guidance,
        )
