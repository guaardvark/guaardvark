"""
Batch Video Generation API

Endpoints mirror the batch image generation API but for video workflows,
including frame-by-frame generation to reduce memory usage.
"""

import json
import logging
import os
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import quote

from flask import Blueprint, request, send_file

from backend.utils import network_access as na
from backend.utils.clock import iso_any, iso_local
from backend.utils.response_utils import success_response, error_response
from backend.utils.path_guard import PathEscapesRoot, contained
from backend.utils.prompt_enhancer import video_enhance_level
from backend.services.batch_video_generator import (
    BatchVideoGenerator, VideoRenameError, _derive_display_name, get_batch_video_generator,
)
from backend.services.job_types import RenderErrorKind, batch_failure, describe_failure, failure_kind
from backend.services.video_consistency_metrics import NEEDS_REVIEW
# Single source of truth for video-model file layout (download dst == install
# check == ComfyUI loader paths). See backend/services/video_model_registry.py.
from backend.services.video_model_registry import (
    VIDEO_MODEL_REGISTRY,
    DEFAULT_T2V_MODEL,
    DEFAULT_I2V_MODEL,
    prepare_video_model,
    classify_hf_download_error,
    model_capabilities,
    tier_defaults_for,
    resolve_active_video_model,
    clip_defaults_for,
    LORA_STACK_TYPES,
    TEXT_ENCODER_SWAP_TYPES,
    commercial_block_reason,
    license_fields,
    license_notice,
)
from backend.services.user_video_models import (
    preview_hf_url,
    add_user_model,
    remove_user_model,
    is_user_model_id,
    parse_hf_url,
    DEFAULT_ADAPTER_STRENGTH,
)
from backend.services.user_model_families import DuplicateUserModel, hf_inspect_url

# GPU Resource Coordinator for pre-flight availability check
try:
    from backend.services.gpu_resource_coordinator import get_gpu_coordinator
    gpu_coordinator_available = True
except ImportError:
    gpu_coordinator_available = False
    get_gpu_coordinator = None

logger = logging.getLogger(__name__)


def _license_details(refusal):
    """error.details for a Commercial-safe models refusal: the license the
    person can acknowledge to go ahead, when there is one."""
    from backend.services.model_license import refusal_details
    ack = refusal_details(refusal)
    return {"license": ack} if ack else None


def _gpu_queue_hint():
    """Non-blocking snapshot for enqueue responses — never rejects the job."""
    if not gpu_coordinator_available or not get_gpu_coordinator:
        return {"gpu_busy": False, "owner": None}
    try:
        status = get_gpu_coordinator().get_gpu_status()
        available = bool(status.get("available", True))
        return {
            "gpu_busy": not available,
            "owner": status.get("owner"),
            "message": (
                None if available
                else f"GPU currently in use by {status.get('owner', 'unknown')}; "
                     "your batch is queued and will start when the GPU is free."
            ),
        }
    except Exception as e:
        logger.warning(f"GPU queue hint failed: {e}")
        return {"gpu_busy": False, "owner": None}


batch_video_bp = Blueprint("batch_video", __name__, url_prefix="/api/batch-video")


import re as _re


@batch_video_bp.url_value_preprocessor
def _reject_unsafe_batch_id(endpoint, values):
    """Path-traversal guard for every route taking <batch_id>.

    Batch ids are flat tokens (e.g. ``VideoBatch_05-30-2026_003``). The routes
    build ``batch_dir = base_output_dir / batch_id`` from this URL segment, so a
    value like ``../../x`` would escape the output dir (the per-file ``video_name``
    check uses the *unresolved* batch_dir and does not catch this). Rejecting any
    non-token batch_id here closes the hole once for all routes.
    """
    if values and isinstance(values.get("batch_id"), str):
        if not _re.fullmatch(r"[A-Za-z0-9_\-]+", values["batch_id"]):
            from flask import abort
            abort(404)


def _parse_list(value) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            # Fallback: split by newlines/commas
            parts = [v.strip() for v in value.replace("\r", "").split("\n") if v.strip()]
            if not parts:
                parts = [v.strip() for v in value.split(",") if v.strip()]
            return parts
    return []


def _parse_int(value):
    if value is None or value == "":
        return None
    try:
        return int(value)
    except Exception:
        return None


class _BadField(ValueError):
    """A request field that is not the number it has to be (answered as a 400)."""


def _parse_float(value, field: str = "value"):
    """A number, or None for a field left out (the model's own value applies)."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise _BadField(f"{field} must be a number, got {value!r}.")


def _float_field(data, key: str, default: float) -> float:
    value = _parse_float(data.get(key), key)
    return default if value is None else value


def _int_field(data, key: str, default: int) -> int:
    raw = data.get(key)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise _BadField(f"{key} must be a whole number, got {raw!r}.")


def _wants_upscale(data) -> bool:
    """Whether a render request asks for the 2x upscale (a form sends "true")."""
    return str(data.get("upscale", "false")).lower() == "true"


def _wants_face_restore(data) -> bool:
    """Whether a render request asks for face restore (a form sends "true")."""
    return str(data.get("face_restore", "false")).lower() == "true"


def _optional_positive_float(data, key: str):
    """A tuning value where 0 or blank means off (TeaCache threshold, FETA weight)."""
    value = _parse_float(data.get(key), key)
    return value if value else None


def _failure_response(message, default_kind=RenderErrorKind.INVALID_REQUEST, status_code: int = 400):
    """A refused request, with its failure record (job_types.describe_failure)
    under error.details so every caller reads the same kind."""
    kind = failure_kind(message, default_kind)
    # ComfyUI is not installed (video_model_registry.comfyui_not_installed_failure):
    # the code lets the page offer the install and send the request again.
    # It is the machine that is not ready, not the request that is wrong: 409, as every other route answers it.
    missing = getattr(message, "comfyui", None) or {}
    return error_response(str(message), 409 if missing.get("code") else status_code, missing.get("code"),
                          details={"failure": describe_failure(kind, message)})


def _enhance_prompt_on(data) -> bool:
    """False when the request asks for the prompt as typed: enhance="none" or
    enhance_prompt false. Otherwise words are added at the level
    ``enhance`` names (prompt_enhancer.video_enhance_level; default picks)."""
    if str(data.get("enhance") or "").strip().lower() == "none":
        return False
    return str(data.get("enhance_prompt", "true")).lower() != "false"


def _withheld_style_error(params: dict):
    """400 when the request asks for a prompt style its model does not offer."""
    if not params.get("enhance_prompt"):
        return None
    from backend.services.video_render_limits import withheld_style
    why = withheld_style(params["model"], params.get("prompt_style"))
    return _failure_response(why) if why else None


def _resolve_request_model(data, role: str):
    """Explicit body model, else the active-video-model resolver."""
    explicit = (data.get("model") or "").strip() or None
    # Both routes run prepare_video_model next, which starts a stopped ComfyUI.
    model_id, err = resolve_active_video_model(role, explicit, comfyui_down_ok=True)
    if err:
        return None, err
    return model_id, None


def _canvas_for_ratio(ratio: str, model_id: str, default_w: int, default_h: int) -> tuple:
    """(width, height) for an ``aspect_ratio`` like "9:16": the model's own canvas
    in that shape. A ratio the model does not declare is refused with the same
    words as the generate_video tool. A model with a declared canvas takes its
    size for the ratio; any other keeps the default frame's pixel area,
    aligned to its grid, so 9:16 on a 1312x736 default renders 736x1312."""
    import math
    from backend.services.video_model_registry import declared_canvas

    try:
        w_part, h_part = (float(x) for x in str(ratio).split(":"))
        if w_part <= 0 or h_part <= 0:
            raise ValueError
    except (TypeError, ValueError):
        raise _BadField(f"aspect_ratio must look like 16:9, got {ratio!r}.")
    caps = model_capabilities(model_id) or {}
    ratios = caps.get("aspect_ratios") or []
    if ratios and ratio not in ratios:
        name = (VIDEO_MODEL_REGISTRY.get(model_id) or {}).get("name") or model_id
        raise _BadField(f"{name} renders {', '.join(ratios)}; {ratio} is not one of them.")
    from backend.services.video_render_limits import ASPECT_TOLERANCE
    r = w_part / h_part
    if abs((default_w / default_h) / r - 1.0) <= ASPECT_TOLERANCE:
        return default_w, default_h
    if declared_canvas(model_id, default_w, default_h) == (default_w, default_h):
        fixed = declared_canvas(model_id, int(w_part * 100), int(h_part * 100))
        if fixed:
            return fixed
    align = int(caps.get("dimension_alignment") or 16) or 16
    width = math.sqrt(default_w * default_h * r)
    height = width / r
    return (max(align, int(round(width / align)) * align),
            max(align, int(round(height / align)) * align))


def _clip_params(data, model_id: str) -> dict:
    """Fill omitted fps/frames/steps/canvas from the model's native defaults.

    ``aspect_ratio`` sets the canvas when neither width nor height is given;
    an explicit width or height wins."""
    defaults = clip_defaults_for(model_id)
    ratio = str(data.get("aspect_ratio") or "").strip()
    if ratio and data.get("width") in (None, "") and data.get("height") in (None, ""):
        defaults = dict(defaults)
        defaults["width"], defaults["height"] = _canvas_for_ratio(
            ratio, model_id, int(defaults["width"]), int(defaults["height"]),
        )
    def _num(key, fallback):
        raw = data.get(key)
        if raw in (None, ""):
            return fallback
        try:
            return int(raw)
        except (TypeError, ValueError):
            return fallback
    return {
        "duration_frames": _num("duration_frames", defaults["duration_frames"]),
        "fps": _num("fps", defaults["fps"]),
        "width": _num("width", defaults["width"]),
        "height": _num("height", defaults["height"]),
        "num_inference_steps": _num("num_inference_steps", defaults["num_inference_steps"]),
    }


def _subject_ids(data) -> List[int]:
    """Cast member ids, as whole numbers (the batch stores them as ints)."""
    ids = []
    for raw in _parse_list(data.get("subject_ids")):
        if not str(raw).strip():
            continue
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            raise _BadField(f"subject_ids must be whole numbers, got {raw!r}.")
    return ids


def _keyframe_image_loras(data) -> list:
    """The image LoRAs a request picked for its keyframe still (metadata
    ``image_loras``), checked against the family that still renders on."""
    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    picks = meta.get("image_loras")
    if not picks:
        return []
    from backend.services import image_lora_choices as choices
    try:
        rows = choices.clean(picks)
    except ValueError as e:
        raise _BadField(str(e)) from None
    families, refusal = choices.request_families(
        meta.get("keyframe_model") or "flux-schnell", _subject_ids(data), default_family=None)
    problem = refusal or choices.problem(rows, families)
    if problem:
        raise _BadField(problem)
    return rows


def _render_params(data, model_id: str) -> dict:
    """The render settings every generate route reads the same way."""
    clip = _clip_params(data, model_id)
    image_loras = _keyframe_image_loras(data)
    return {
        "model": model_id,
        "duration_frames": clip["duration_frames"],
        "fps": clip["fps"],
        "width": clip["width"],
        "height": clip["height"],
        "motion_strength": _float_field(data, "motion_strength", 1.0),
        "num_inference_steps": clip["num_inference_steps"],
        "guidance_scale": _parse_float(data.get("guidance_scale"), "guidance_scale"),
        "seed": _parse_int(data.get("seed")),
        "generate_frames_only": str(data.get("generate_frames_only", "false")).lower() == "true",
        "frames_per_batch": _int_field(data, "frames_per_batch", 1),
        "combine_frames": str(data.get("combine_frames", "false")).lower() == "true",
        "interpolation_multiplier": _int_field(data, "interpolation_multiplier", 2),
        "prompt_style": data.get("prompt_style", "cinematic"),
        "enhance_prompt": _enhance_prompt_on(data),
        "enhance_level": video_enhance_level(data.get("enhance")),
        "fidelity_mode": str(data.get("fidelity_mode", data.get("preserve_text_fidelity", "false"))).lower() == "true",
        "wan_sampler_profile": (data.get("wan_sampler_profile") or None),
        "negative_prompt": data.get("negative_prompt", "") or "",
        # "freeu" is accepted and ignored: FreeU patches UNet skip connections
        # and every routed video model is a transformer, so it never applied.
        "face_restore": _wants_face_restore(data),
        "lora_name": data.get("lora_name"),
        # None when not sent: a catalog LoRA then renders at its own strength.
        "lora_strength": _parse_float(data.get("lora_strength"), "lora_strength"),
        "adapters": data.get("adapters") if isinstance(data.get("adapters"), list) else [],
        "text_encoder": (data.get("text_encoder") or "").strip() or None,
        # Capability-contract knobs; the generator validates them against
        # what the model declares.
        "speed_profile": data.get("speed_profile") or None,
        "style_embedding": data.get("style_embedding") or None,
        # Quality pipeline (v2.6.2) — opt-in cinematic director + keyframe->I2V.
        "director_mode": str(data.get("director_mode", "false")).lower() == "true",
        "cinematic_keyframe": str(data.get("cinematic_keyframe", "false")).lower() == "true",
        "ui_config": data.get("ui_config"),
        "director_guidance": data.get("director_guidance") or None,
        "metadata": {
            **{k: v for k, v in (data.get("metadata") or {}).items() if k != "image_loras"},
            **({"image_loras": image_loras} if image_loras else {}),
            "upscale": _wants_upscale(data),
            "teacache_threshold": _optional_positive_float(data, "teacache_threshold"),
            "feta_weight": _optional_positive_float(data, "feta_weight"),
            "high_consistency": str(data.get("high_consistency", "false")).lower() == "true",
            # A step count the person typed keeps priority over a model's
            # step floor; preset-driven values are raised to the floor.
            "steps_explicit": str(data.get("steps_explicit", "false")).lower() == "true",
        },
    }


def _keyframe_blocked(params: dict):
    """The refusal for a text batch whose keyframe still cannot be drawn here
    (batch_video_generator.keyframe_refusal), else None. error.details carries
    ``install`` and ``missing_model`` beside the failure record, so the page
    can install the model and send the request again."""
    from backend.services.batch_video_generator import keyframe_refusal
    refused = keyframe_refusal(params)
    if not refused:
        return None
    message = refused["error"]
    details = {"failure": describe_failure(failure_kind(message, RenderErrorKind.MODEL_NOT_INSTALLED), message)}
    if refused.get("install"):
        details["install"] = refused["install"]
        details["missing_model"] = refused["model"]
    return error_response(str(message), 400, details=details)


def _saved_batch_preflight(params: dict, mode: str | None = None):
    """The checks a new request gets, for a batch rebuilt from its saved
    settings (retry, re-render, resume): the model is still installed and
    ComfyUI can load it, a text batch's keyframe still can be drawn, and the
    prompt style is still offered. ``mode`` is the saved batch's ("text" or
    "image"). None when it can run, else the refusal response."""
    model_id = params.get("model")
    if not model_id:
        return _failure_response("This batch did not save which model it used.")
    ready, preflight_err = prepare_video_model(
        model_id, interpolation=params.get("interpolation_multiplier", 2),
        upscale=bool((params.get("metadata") or {}).get("upscale")),
        face_restore=bool(params.get("face_restore")))
    if not ready:
        return _failure_response(preflight_err)
    if mode == "text":
        blocked = _keyframe_blocked(params)
        if blocked:
            return blocked
    return _withheld_style_error(params)


def _media_path(ref, label: str):
    """A Studio input (library document id or link, served URL, or a path
    inside the install, uploads or outputs) as (path, None) or (None, why)."""
    from backend.utils.media_inputs import document_file, resolve_media_ref
    found = resolve_media_ref(ref, mcp=False, label=label, document_path=document_file,
                              within_install=True)
    return (found.path, None) if found.path else (None, found.error or f"{label} not found: {ref}")


def _caller_is_this_machine() -> bool:
    """The request comes from the Guaardvark machine itself (the CLI, the
    video skill), through the local proxy or not."""
    from backend.utils.auth_guard import request_is_from_this_machine
    return request_is_from_this_machine()


_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")


def _start_frames(refs):
    """Start images as files, or (None, why).

    Every reference goes through ``_media_path`` first: a library document
    id or link, as the Video page's uploads and the Files picker give, or a
    path inside the install, uploads or outputs. A path to a file anywhere
    else is honoured only for a caller on this machine, the documented form
    the CLI and the video skill send; the route needs no sign-in and the
    backend listens on every interface, so a caller elsewhere on the network
    gets no read of this machine's files. A file named like a credential is
    refused for everyone, and a frame has to be an image.
    """
    import os
    from backend.utils.path_safety import is_sensitive
    frames = []
    for i, ref in enumerate(refs, start=1):
        label = f"Start image {i}"
        text = str(ref or "").strip()
        if not text:
            return None, f"{label} is empty."
        path, err = _media_path(text, label)
        if err:
            if not _caller_is_this_machine() or not os.path.isfile(text):
                return None, err
            if is_sensitive(text) or is_sensitive(os.path.realpath(text)):
                return None, err
            path = text
        if not str(path).lower().endswith(_IMAGE_EXTENSIONS):
            return None, f"{label} is not an image: {os.path.basename(str(path))}."
        frames.append(path)
    return frames, None


def _guides(data):
    """Per-item guides with each file resolved like a start image, or
    (None, why): a library document or link, a served URL, or a path inside
    the install, uploads or outputs; a path anywhere else only from a caller
    on this machine, and never a file named like a credential."""
    import os
    from backend.utils.path_safety import is_sensitive
    raw = data.get("guides") if isinstance(data.get("guides"), list) else []
    resolved = []
    for per_item in raw:
        if not isinstance(per_item, list):
            resolved.append(per_item)
            continue
        item_guides = []
        for guide in per_item:
            text = str(guide.get("path") or "").strip() if isinstance(guide, dict) else ""
            if text:
                path, err = _media_path(text, "Guide file")
                if err:
                    if not _caller_is_this_machine() or not os.path.isfile(text):
                        return None, err
                    if is_sensitive(text) or is_sensitive(os.path.realpath(text)):
                        return None, err
                    path = text
                guide = {**guide, "path": str(path)}
            item_guides.append(guide)
        resolved.append(item_guides)
    return resolved, None


def _last_frames(data, model_id: str):
    """Index-paired end frames, resolved, or (None, why) on a model without
    a last-frame mode or a frame that cannot be read."""
    raw = _parse_list(data.get("last_frame_paths"))
    if not any(str(r or "").strip() for r in raw):
        return [], None
    modes = model_capabilities(model_id).get("modes") or []
    if "l2v" not in modes and "flf2v" not in modes:
        name = (VIDEO_MODEL_REGISTRY.get(model_id) or {}).get("name") or model_id
        return None, f"{name} takes no end frame."
    frames = []
    for i, ref in enumerate(raw, start=1):
        if not str(ref or "").strip():
            frames.append(None)
            continue
        path, err = _media_path(ref, f"End frame {i}")
        if err:
            return None, err
        frames.append(path)
    return frames, None


def _lip_sync_asked(data) -> bool:
    return str(data.get("lip_sync", "false")).lower() == "true"


def _lip_sync_model(image_paths, guides):
    """(the talking model, None) for a lip-sync request whose every start
    image has a voice the model can cover, else (None, why)."""
    from backend.services import film_talking_shots as talking
    from backend.services.music_video_service import probe_duration

    problem = talking.lip_sync_problem({})
    if problem:
        return None, problem
    longest = talking.TalkingShotGenerator().max_voice_s()
    for i in range(len(image_paths)):
        per_item = guides[i] if i < len(guides) and isinstance(guides[i], list) else []
        voice = next((g.get("path") for g in per_item
                      if isinstance(g, dict) and g.get("kind") == "audio" and g.get("path")), None)
        if not voice:
            return None, "Lip sync needs a voice clip: pick, speak or upload one."
        if not str(voice).lower().endswith(_REF_EXTENSIONS["audio"]):
            return None, f"The voice clip is not an audio file: {Path(voice).name}."
        try:
            seconds = float(probe_duration(voice) or 0)
        except Exception:  # noqa: BLE001 - an unreadable file is refused below
            seconds = 0.0
        if seconds <= 0:
            return None, f"The voice clip could not be read: {Path(voice).name}."
        if seconds > longest:
            return None, (f"Lip sync covers up to {longest:.0f} s of voice in one clip; "
                          f"{Path(voice).name} runs {seconds:.0f} s.")
    return talking.TALKING_MODEL, None


def _lip_sync_fields(data) -> dict:
    """The request fields a lip-sync clip reads. Its size and length are the
    talking model's own, so the page's clip settings are left out. A speed
    profile is one of the talking model's; steps count only when typed."""
    kept = {k: data[k] for k in ("prompt", "seed", "adapters", "text_encoder", "ui_config", "speed_profile") if k in data}
    if str(data.get("steps_explicit", "false")).lower() == "true" and _int_field(data, "num_inference_steps", 0) > 0:
        kept.update(num_inference_steps=data["num_inference_steps"], steps_explicit=True)
    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    kept["metadata"] = {
        **({"display_name": meta["display_name"]} if meta.get("display_name") else {}),
        "lip_sync": True,
        "lip_sync_check": str(data.get("lip_sync_check", "false")).lower() == "true",
        "lip_sync_cinema": str(data.get("lip_sync_cinema", "false")).lower() == "true",
    }
    return kept


@batch_video_bp.route("/generate/text", methods=["POST"])
def generate_text_to_video_batch():
    """
    Start a text-to-video batch generation.
    Body can be JSON or form-data.

    Returns immediately with status='queued'. The worker thread drains the queue
    one batch at a time, so concurrent submissions stack rather than collide.
    """
    try:
        data = request.get_json(silent=True) or request.form.to_dict()
        prompts = _parse_list(data.get("prompts"))
        # Storyboard mode: expand ONE concept into N shot clips. Create N placeholder
        # items here (the raw concept); the orchestrator rewrites them into connected
        # shots via the Storyboard agent in the background worker. Capped to keep a typo
        # from queuing hundreds of renders.
        storyboard_concept = (data.get("storyboard_concept") or "").strip()
        storyboard_shots = _int_field(data, "storyboard_shots", 0)
        if storyboard_concept and storyboard_shots > 0:
            prompts = [storyboard_concept] * max(1, min(storyboard_shots, 50))
        if not prompts:
            return error_response("No prompts provided", 400)

        model_id, resolve_err = _resolve_request_model(data, "t2v")
        if resolve_err:
            return _failure_response(resolve_err)
        ready, preflight_err = prepare_video_model(
            model_id, interpolation=_int_field(data, "interpolation_multiplier", 2),
            upscale=_wants_upscale(data), face_restore=_wants_face_restore(data))
        if not ready:
            return _failure_response(preflight_err)
        # Per-prompt guides (audio or image anchors) on models that declare
        # audio_in: a list per prompt of {"kind", "path", "frame_idx", ...}.
        guides, guide_err = _guides(data)
        if guide_err:
            return _failure_response(guide_err)
        # Per-prompt end frames on models that declare l2v: video that ends
        # on a picture, with no start image.
        last_frame_paths, frame_err = _last_frames(data, model_id)
        if frame_err:
            return _failure_response(frame_err)

        params = {
            **_render_params(data, model_id),
            # Trained cast members to lock into each clip. The video model can't apply
            # a LoRA, so each selected character's SDXL LoRA is baked into a cinematic
            # keyframe (which then seeds I2V) — selecting cast implies cinematic mode.
            "subject_ids": _subject_ids(data),
            "storyboard_concept": storyboard_concept or None,
        }
        blocked = _keyframe_blocked(params)
        if blocked:
            return blocked

        generator = get_batch_video_generator()
        if not generator.service_available:
            return error_response("Video generation service not available", 503)

        gpu_hint = _gpu_queue_hint()
        style_err = _withheld_style_error(params)
        if style_err:
            return style_err
        status = generator.start_batch_from_prompts(
            prompts=prompts, guides=guides, last_frame_paths=last_frame_paths, **params
        )
        return success_response({
            "batch_id": status.batch_id,
            "status": status.status,
            "stage": getattr(status, "stage", "queued"),
            "gpu": gpu_hint,
        })
    except _BadField as e:
        return _failure_response(str(e))
    except Exception as e:
        logger.error(f"Failed to start text-to-video batch: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/generate/image", methods=["POST"])
def generate_image_to_video_batch():
    """
    Start an image-to-video batch generation. Expects image paths or IDs provided by client.

    Same queueing behavior as the text endpoint — returns immediately with
    status='queued' and stacks behind any in-flight batch.
    """
    try:
        data = request.get_json(silent=True) or request.form.to_dict()
        image_refs = _parse_list(data.get("image_paths") or data.get("image_ids"))
        if not image_refs:
            return error_response("No image_paths provided", 400)
        image_paths, start_err = _start_frames(image_refs)
        if start_err:
            return _failure_response(start_err)
        # Index-paired with image_paths on models that declare l2v/flf2v and
        # audio_in. guides is a list per item of {"kind", "path", "frame_idx", ...}.
        guides, guide_err = _guides(data)
        if guide_err:
            return _failure_response(guide_err)

        last_frame_paths = []
        if _lip_sync_asked(data):
            model_id, voice_err = _lip_sync_model(image_paths, guides)
            if voice_err:
                return _failure_response(voice_err)
            data = _lip_sync_fields(data)
        else:
            model_id, resolve_err = _resolve_request_model(data, "i2v")
            if resolve_err:
                return _failure_response(resolve_err)
            last_frame_paths, frame_err = _last_frames(data, model_id)
            if frame_err:
                return _failure_response(frame_err)
        ready, preflight_err = prepare_video_model(
            model_id, interpolation=_int_field(data, "interpolation_multiplier", 2),
            upscale=_wants_upscale(data), face_restore=_wants_face_restore(data))
        if not ready:
            return _failure_response(preflight_err)

        params = {"prompt": data.get("prompt", ""), **_render_params(data, model_id)}

        generator = get_batch_video_generator()
        if not generator.service_available:
            return error_response("Video generation service not available", 503)

        style_err = _withheld_style_error(params)
        if style_err:
            return style_err
        gpu_hint = _gpu_queue_hint()
        status = generator.start_batch_from_images(
            image_paths=image_paths, last_frame_paths=last_frame_paths, guides=guides, **params
        )
        return success_response({
            "batch_id": status.batch_id,
            "status": status.status,
            "stage": getattr(status, "stage", "queued"),
            "gpu": gpu_hint,
        })
    except _BadField as e:
        return _failure_response(str(e))
    except Exception as e:
        logger.error(f"Failed to start image-to-video batch: {e}")
        return error_response(str(e), 500)


# Extensions each reference slot takes; what ComfyUI's LoadImage, the video
# loader and LoadAudio read.
_REF_EXTENSIONS = {
    "image": (".png", ".jpg", ".jpeg", ".webp", ".bmp"),
    "video": (".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"),
    "audio": (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus"),
}
_REF_LABELS = {"image": "Picture", "video": "Clip", "audio": "Audio"}


def _default_clip_audio(role) -> str:
    """A clip's sound when the request names none: an edit or a continuation
    keeps the clip's soundtrack; a clip used for who is in it or for its motion
    goes in silent, since its own dialogue is a second voice beside any voice
    reference (heard as overlapping voices in the 2026-10-09 renders)."""
    return "own" if role in ("edit", "continue") else "none"


def _reference_file(ref, kind: str, index: int):
    """One reference board entry's file as (path, None) or (None, why)."""
    label = f"Reference {_REF_LABELS[kind].lower()} {index}"
    path, err = _media_path(ref, label)
    if err:
        return None, err
    if not path.lower().endswith(_REF_EXTENSIONS[kind]):
        return None, f"{label} is not a{'n' if kind in ('image', 'audio') else ''} {kind} file: {Path(path).name}."
    return path, None


def _voice_reference_refusal(path) -> Optional[str]:
    """Why ``path`` may not be a voice reference, or None when it may.

    A clip in Audio Studio's voice references folder shapes the dialogue into
    that person's voice, so it needs the consent record Chatterbox cloning
    needs (plugins/audio_foundry/backends/voice_consent.py). Audio from
    anywhere else is not checked here.
    """
    from backend import config
    from backend.services.audio_foundry_models import voice_consent
    from backend.utils.path_safety import is_within
    consent = voice_consent()
    folder = consent.references_dir(config.UPLOAD_DIR)
    if not is_within(str(path), [str(folder)]):
        return None
    try:
        consent.require_consent(os.path.realpath(str(path)), folder)
    except consent.ConsentRequired as e:
        return str(e)
    return None


def _resolve_references(board, model_id: str):
    """The reference board as (render inputs, intent spec) or (None, why).

    ``board`` is ``{"images": [{ref, role, name, note}], "videos": [{ref,
    role, name, audio: "own"|"none"|{"ref"}}], "audios": [{ref, role,
    speaker, description}]}`` in tag order. The render inputs are the
    request's ref_images / ref_videos / ref_audios; the intent spec is what
    h3_prompt_compiler.intent_from_references reads, with each clip's
    ``soundtrack`` set from what is actually wired.
    """
    from backend.services.comfyui_video_generator import _media_has_audio, reference_count_error

    board = board if isinstance(board, dict) else {}
    images, videos, audios = ([e for e in (board.get(k) or []) if isinstance(e, dict)]
                              for k in ("images", "videos", "audios"))
    inputs = {"ref_images": [], "ref_videos": [], "ref_audios": []}
    spec = {"images": [], "videos": [], "audios": []}
    for i, entry in enumerate(images, start=1):
        path, err = _reference_file(entry.get("ref"), "image", i)
        if err:
            return None, err
        inputs["ref_images"].append(path)
        spec["images"].append({k: entry.get(k) for k in ("role", "name", "note")})
    for k, entry in enumerate(videos, start=1):
        path, err = _reference_file(entry.get("ref"), "video", k)
        if err:
            return None, err
        audio = entry.get("audio") or _default_clip_audio(entry.get("role"))
        if isinstance(audio, dict):
            track, err = _reference_file(audio.get("ref"), "audio", k)
            if err:
                return None, f"{err} (the separate soundtrack of clip {k})"
            video = {"path": path, "audio_path": track}
            soundtrack = True
        else:
            wants = audio != "none"
            video = {"path": path, "include_audio": wants}
            soundtrack = wants and _media_has_audio(path) is not False
        inputs["ref_videos"].append(video)
        spec["videos"].append({"role": entry.get("role"), "name": entry.get("name"), "soundtrack": soundtrack})
    for j, entry in enumerate(audios, start=1):
        path, err = _reference_file(entry.get("ref"), "audio", j)
        if not err and entry.get("role") == "voice":
            err = _voice_reference_refusal(path)
        if err:
            return None, err
        inputs["ref_audios"].append(path)
        spec["audios"].append({k: entry.get(k) for k in ("role", "speaker", "description")})

    caps = model_capabilities(model_id)
    name = (VIDEO_MODEL_REGISTRY.get(model_id) or {}).get("name") or model_id
    count_err = reference_count_error(caps.get("ref_limits") or {}, name, inputs["ref_images"],
                                      inputs["ref_videos"], inputs["ref_audios"])
    if count_err:
        return None, count_err
    return (inputs, spec), None


def _reference_prompt(prompt: str, spec: dict, params: dict, language: str) -> str:
    """The prompt the reference build gets for this board.

    Compiled here, as Film Crew compiles its scenes, not by the render's
    enhancer: the roles and names are the person's own choices and must take
    effect with Verbatim Prompts on too, which drops only the style opening.
    Deterministic; no model is called.
    """
    from backend.services import h3_prompt_compiler as h3
    from backend.services.media_director import verbatim_prompts_enabled
    plain = params.get("fidelity_mode") or verbatim_prompts_enabled()
    intent = h3.intent_from_references(
        prompt, params["duration_frames"] / float(params["fps"] or 24), spec,
        style=None if plain else params.get("prompt_style"),
        language=language, motion_strength=params.get("motion_strength"),
    )
    return h3.compile(intent)[0]


@batch_video_bp.route("/generate/references", methods=["POST"])
def generate_reference_video_batch():
    """Start a reference-to-video clip: one prompt and the reference board
    (pictures, clips, audio) on a model that declares ref2v.

    With prompt enhancement on, the board's roles and names compile into the
    model's reference sections (subject definitions, retention) before the
    batch is queued; with it off, the prompt is sent as typed, its
    <Picture N> / <Video N> / <Audio N> tags numbered in board order.
    """
    try:
        data = request.get_json(silent=True) or {}
        prompt = (data.get("prompt") or "").strip()
        if not prompt:
            return error_response("No prompt provided", 400)
        model_id, resolve_err = _resolve_request_model(data, "ref2v")
        if resolve_err:
            return _failure_response(resolve_err)
        # Inputs resolve before the model preflight, which may start ComfyUI.
        resolved, ref_err = _resolve_references(data.get("references"), model_id)
        if ref_err:
            return _failure_response(ref_err)
        inputs, spec = resolved
        ready, preflight_err = prepare_video_model(
            model_id, interpolation=_int_field(data, "interpolation_multiplier", 2),
            upscale=_wants_upscale(data), face_restore=_wants_face_restore(data))
        if not ready:
            return _failure_response(preflight_err)

        # Identity comes from the references: no keyframe still, no rewrite
        # of the prompt that names them.
        params = {**_render_params(data, model_id), "director_mode": False, "cinematic_keyframe": False}
        language = (data.get("language") or "").strip() or "English"
        sent = prompt
        if params["enhance_prompt"]:
            sent = _reference_prompt(prompt, spec, params, language)
            params["enhance_prompt"] = False  # compiled; the render must not enhance it again
        params["metadata"] = {"display_name": _derive_display_name(prompt), **params["metadata"]}

        generator = get_batch_video_generator()
        if not generator.service_available:
            return error_response("Video generation service not available", 503)
        style_err = _withheld_style_error(params)
        if style_err:
            return style_err
        gpu_hint = _gpu_queue_hint()
        status = generator.start_batch_from_prompts(prompts=[sent], item_metadata=inputs, **params)
        return success_response({
            "batch_id": status.batch_id,
            "status": status.status,
            "stage": getattr(status, "stage", "queued"),
            "gpu": gpu_hint,
        })
    except _BadField as e:
        return _failure_response(str(e))
    except Exception as e:
        logger.error(f"Failed to start reference-to-video batch: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/references/probe", methods=["POST"])
def probe_reference():
    """Length and sound of one reference file, so the board can number its
    <Audio N> tags the way the graph wires them and flag a clip that is
    too short before anything is queued."""
    try:
        from backend.services.comfyui_video_generator import _media_has_audio, _media_seconds

        data = request.get_json(silent=True) or {}
        kind = data.get("kind") if data.get("kind") in _REF_EXTENSIONS else "video"
        path, err = _reference_file(data.get("ref"), kind, 1)
        if err:
            return _failure_response(err)
        return success_response({
            "name": Path(path).name,
            "kind": kind,
            "duration_s": _media_seconds(path) if kind != "image" else None,
            "has_audio": _media_has_audio(path) if kind != "image" else False,
        })
    except Exception as e:
        logger.error(f"Failed to probe reference: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/rewrite-prompt", methods=["POST"])
def rewrite_prompt():
    """The prompt wand: the Video Director's rewrite of the prompts in the box,
    returned for the box, never sent to the model (services/prompt_wand.py).

    Body: {"prompts": [str], "style"?: str, "director_guidance"?: str,
    "direction"?: str, "instruction"?: str, "motion"?: bool}. style is the prompt
    style and look the rewrite should honor; direction is one of
    prompt_wand.DIRECTIONS and instruction a typed change ("add rain");
    motion rewrites an image-to-video motion prompt instead of a scene.
    Returns {"prompts": [str], "changed": int, "status": str|null}, plus
    "variations": [str] for direction "variations".
    """
    from backend.services.prompt_wand import WandRefused, rewrite_prompts
    data = request.get_json(silent=True) or {}
    prompts = data.get("prompts")
    if not isinstance(prompts, list):
        return error_response("prompts must be a list of strings", 400)
    try:
        return success_response(rewrite_prompts(
            prompts,
            medium="motion" if data.get("motion") is True else "video",
            style=str(data.get("style") or ""),
            extra_guidance=(data.get("director_guidance") or None),
            direction=(data.get("direction") or None),
            instruction=(data.get("instruction") or None),
        ))
    except WandRefused as e:
        return error_response(str(e), 400)
    except Exception as e:
        logger.error(f"Prompt wand failed: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/enhance-preview", methods=["POST"])
def enhance_prompt_preview():
    """
    Lightweight preview of what the prompt enhancer will produce.

    Frontend calls this (or can call client-side in future) to show the user
    the final enhanced prompt + the default negative that will be used.

    Accepts the same fields used at generation time:
      prompt (or prompts[0] for batch), style, width, height, fidelity_mode, model, etc.
    Returns the strings that would actually be sent to the model.
    """
    try:
        data = request.get_json(silent=True) or request.form.to_dict() or {}
        # Support both single prompt and the batch "prompts" list (take first for preview)
        prompt = data.get("prompt") or ""
        if not prompt:
            prompts = _parse_list(data.get("prompts"))
            prompt = prompts[0] if prompts else ""
        if not prompt:
            return error_response("No prompt provided for preview", 400)

        style = data.get("prompt_style", "cinematic")
        width = _parse_int(data.get("width")) or 0
        height = _parse_int(data.get("height")) or 0

        # fidelity_mode: UI "Exact text mode" / preserve fidelity toggle
        fidelity = str(data.get("fidelity_mode", data.get("preserve_text_fidelity", "false"))).lower() == "true"

        # Family comes from the registry entry, not a substring. Hunyuan used
        # to miss the "cog"/"wan"/"ltx" tests and get the generic path; a
        # default of cogvideox would have been a silent mis-label.
        model = data.get("model", "")
        model_family = None
        if model:
            from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
            model_family = (VIDEO_MODEL_REGISTRY.get(model) or {}).get("type")

        from backend.services import video_render_limits as render_limits
        from backend.services.media_director import verbatim_prompts_enabled
        from backend.utils.prompt_enhancer import enhance_video_prompt, has_text_intent

        # Settings → Verbatim Prompts: the render skips the enhancer and sends
        # the typed text (comfyui_video_generator); the reference compiler keeps
        # the board's roles and drops only the style opening (_reference_prompt).
        verbatim = bool(verbatim_prompts_enabled())
        # With enhance="none" (or enhance_prompt false) the render sends the
        # typed prompt on every path (comfyui_video_generator gates on
        # request.enhance_prompt; the references route only compiles the board
        # when it is on). Parsed as _render_params parses it.
        enhance = _enhance_prompt_on(data)
        level = video_enhance_level(data.get("enhance"))

        reference_prompt = None
        if enhance and isinstance(data.get("references"), dict) and model:
            # No files are read here: the board's own soundtrack flags stand in
            # for what the render wires.
            board = data["references"]
            spec = {
                "images": [e for e in board.get("images") or [] if isinstance(e, dict)],
                "videos": [{**e, "soundtrack": bool(e.get("soundtrack"))}
                           for e in board.get("videos") or [] if isinstance(e, dict)],
                "audios": [e for e in board.get("audios") or [] if isinstance(e, dict)],
            }
            clip = _clip_params(data, model)
            reference_prompt = _reference_prompt(prompt, spec, {
                "duration_frames": clip["duration_frames"], "fps": clip["fps"],
                "prompt_style": style, "fidelity_mode": fidelity,
                "motion_strength": _parse_float(data.get("motion_strength"), "motion_strength"),
            }, (data.get("language") or "").strip() or "English")

        if reference_prompt:
            enhanced = reference_prompt
        elif verbatim or not enhance:
            enhanced = prompt
        else:
            enhanced = enhance_video_prompt(
                prompt,
                style=style,
                width=width,
                height=height,
                fidelity_mode=fidelity,
                model_family=model_family,
                motion_strength=data.get("motion_strength"),
                level=level,
            )

        # Default negative that the backend would inject if user left it blank
        character = bool(_parse_list(data.get("subject_ids")) or data.get("lora_name") or data.get("adapters"))
        default_neg = render_limits.default_negative(
            model, style, enhanced=True, character=character, family=model_family)
        unset_cfg = render_limits.cfg_when_unset(model, model_family) if model else None

        return success_response({
            "original_prompt": prompt,
            "enhanced_prompt": enhanced,
            "default_negative_prompt": default_neg,
            # Guidance a request that names none renders with.
            "cfg_when_unset": unset_cfg if unset_cfg is not None else render_limits.LEGACY_CFG,
            "reference_defaults": render_limits.reference_defaults_enabled(),
            "fidelity_mode": fidelity,
            "verbatim": verbatim,
            "enhance_prompt": enhance,
            "enhance_level": level,
            "has_text_intent": has_text_intent(prompt),
            "model_family": model_family,
            "style": style,
        })
    except _BadField as e:
        return _failure_response(str(e))
    except Exception as e:
        logger.error(f"Failed to generate prompt preview: {e}")
        return error_response(str(e), 500)


def _review_out(review):
    """A clip's review record with its stored local wall times given an offset."""
    if not isinstance(review, dict):
        return review
    out = dict(review)
    for key in ("approved_at", "rerendered_at"):
        if out.get(key):
            out[key] = iso_any(out[key])
    return out


@batch_video_bp.route("/status/<batch_id>", methods=["GET"])
def get_batch_status(batch_id: str):
    try:
        generator = get_batch_video_generator()
        status = generator.get_batch_status(batch_id)
        if not status:
            return error_response("Batch not found", 404)
        # serialize results
        results = [
            {
                "item_id": r.item_id,
                "success": r.success,
                "video_path": r.video_path,
                "frame_paths": r.frame_paths,
                "thumbnail_path": r.thumbnail_path,
                "error": r.error,
                "error_kind": r.error_kind,
                "failure": None if r.success else describe_failure(r.error_kind, r.error),
                "metadata": r.metadata,
                "review": _review_out(getattr(r, "review", None)),
                "better_renders": BatchVideoGenerator.better_renders((status.retry_data or {}).get("params") or {}, r),
            }
            for r in status.results
        ]
        return success_response(
            {
                "batch_id": status.batch_id,
                "status": status.status,
                "stage": getattr(status, "stage", None),
                "current_item": getattr(status, "current_item", None),
                "progress_pct": getattr(status, "progress_pct", None),
                "total_videos": status.total_videos,
                "completed_videos": status.completed_videos,
                "failed_videos": status.failed_videos,
                # Finished but not usable as rendered: the post-render quality flags.
                "flagged_videos": sum(
                    1 for r in status.results
                    if r.success and ((r.metadata or {}).get("quality") or {}).get("flagged")
                ),
                # Held until a person approves or re-renders them.
                "needs_review_videos": sum(
                    1 for r in status.results
                    if (getattr(r, "review", None) or {}).get("state") == NEEDS_REVIEW
                ),
                "start_time": iso_local(status.start_time),
                "end_time": iso_local(status.end_time),
                "results": results,
                "metadata": status.metadata,
                "output_dir": status.output_dir,
                "retry_data": getattr(status, "retry_data", None),
                "error": getattr(status, "error", None),
                # Why it stopped, the same record for the batch and each clip. A
                # batch still rendering has not stopped: one failed clip is that
                # clip's failure, reported on its own result.
                "failure": None if status.status in ("pending", "queued", "running") else batch_failure(status),
            }
        )
    except Exception as e:
        logger.error(f"Failed to get batch status: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/queue", methods=["GET"])
def get_queue():
    """
    Snapshot of the in-process batch queue for the UI panel.
    Returns batches in submission order with position numbers.
    """
    try:
        generator = get_batch_video_generator()
        return success_response({"queue": generator.list_queue()})
    except Exception as e:
        logger.error(f"Failed to get batch queue: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/queue/clear-finished", methods=["POST"])
def clear_finished_queue():
    """Remove completed, failed and cancelled batches from the queue
    snapshot for every browser. Output files and history are kept."""
    try:
        generator = get_batch_video_generator()
        removed = generator.clear_finished_queue()
        return success_response({"removed": removed, "queue": generator.list_queue()})
    except Exception as e:
        logger.error(f"Failed to clear finished batches from the queue: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/list", methods=["GET"])
def list_batches():
    try:
        generator = get_batch_video_generator()
        batches = generator.list_batches()
        # The metadata files hold local wall time; clients get it with an offset.
        batches = [{**b, "start_time": iso_any(b.get("start_time")), "end_time": iso_any(b.get("end_time"))}
                   for b in batches]
        return success_response({"batches": batches})
    except Exception as e:
        logger.error(f"Failed to list video batches: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/video/<batch_id>/<path:video_name>", methods=["GET"])
def get_video(batch_id: str, video_name: str):
    try:
        generator = get_batch_video_generator()
        try:
            batch_dir = generator._get_batch_dir(batch_id)
            video_path = contained(batch_dir, video_name)
        except PathEscapesRoot:
            return error_response("Invalid video path", 400)

        if not video_path.exists():
            return error_response("Video not found", 404)

        ext = video_path.suffix.lower()
        mime_map = {
            ".mp4": "video/mp4",
            ".webm": "video/webm",
            ".avi": "video/x-msvideo",
            ".mov": "video/quicktime",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".gif": "image/gif",
        }
        mime_type = mime_map.get(ext, "application/octet-stream")
        return send_file(str(video_path), mimetype=mime_type, as_attachment=False)
    except Exception as e:
        logger.error(f"Failed to serve video {video_name}: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/video/<batch_id>/<path:video_name>", methods=["DELETE"])
def delete_video(batch_id: str, video_name: str):
    try:
        generator = get_batch_video_generator()
        try:
            deleted = generator.delete_video(batch_id, video_name)
        except PathEscapesRoot:
            return error_response("Invalid video path", 400)
        if not deleted:
            return error_response("Video not found", 404)
        return success_response({"batch_id": batch_id, "deleted": video_name})
    except Exception as e:
        logger.error(f"Failed to delete video: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/video/<batch_id>/<path:video_name>/rename", methods=["PUT"])
def rename_video(batch_id: str, video_name: str):
    """Rename one clip. Body {"new_name": "<file name>"}; the extension is kept.

    Answers with the clip's new paths (relative to the batch) and the URL that
    serves it, so a page can repoint its player without reloading the batch.
    """
    try:
        data = request.get_json(silent=True) or {}
        new_name = str(data.get("new_name") or "")
        generator = get_batch_video_generator()
        try:
            renamed = generator.rename_video(batch_id, video_name, new_name)
        except PathEscapesRoot:
            return error_response("Invalid video path", 400)
        except VideoRenameError as e:
            return error_response(str(e), e.status)

        video_path = renamed["video_path"]
        return success_response({
            "batch_id": batch_id,
            "old_name": video_name,
            "new_name": Path(video_path).name,
            "old_video_path": renamed["old_video_path"],
            "video_path": video_path,
            "thumbnail_path": renamed["thumbnail_path"],
            "url": f"{batch_video_bp.url_prefix}/video/{quote(batch_id)}/{quote(Path(video_path).as_posix())}",
        })
    except Exception as e:
        logger.error(f"Failed to rename video: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/preview/<batch_id>", methods=["GET"])
def get_preview(batch_id: str):
    try:
        generator = get_batch_video_generator()
        thumb = generator.get_preview_thumbnail(batch_id)
        if not thumb or not thumb.exists():
            return error_response("Preview not found", 404)
        return send_file(str(thumb), mimetype="image/jpeg")
    except Exception as e:
        logger.error(f"Failed to get preview: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/batch/<batch_id>/cancel", methods=["POST"])
def cancel_batch(batch_id: str):
    """Cancel a running or stale batch."""
    try:
        generator = get_batch_video_generator()
        if generator.cancel_batch(batch_id):
            return success_response({"batch_id": batch_id, "message": "Batch cancelled"})
        return error_response("Batch not found or not in a cancellable state", 404)
    except Exception as e:
        logger.error(f"Failed to cancel batch: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/batch/<batch_id>/pause", methods=["POST"])
def pause_batch(batch_id: str):
    """Hold a queued or running batch. A running one finishes the clip in
    progress first; the reply says which."""
    try:
        generator = get_batch_video_generator()
        if not generator.pause_batch(batch_id):
            return error_response("Batch not found, or not queued or running", 404)
        status = generator.get_batch_status(batch_id)
        paused = bool(status and status.status == "paused")
        return success_response({
            "batch_id": batch_id, "status": "paused" if paused else "pausing",
            "message": "Batch paused" if paused else "The batch pauses after the clip in progress",
        })
    except Exception as e:
        logger.error(f"Failed to pause batch: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/batch/<batch_id>/resume", methods=["POST"])
def resume_batch(batch_id: str):
    """Put a paused batch back in line; it renders the clips it has not finished."""
    try:
        generator = get_batch_video_generator()
        rd = getattr(generator.get_batch_status(batch_id), "retry_data", None) or {}
        saved = dict(rd.get("params") or {})
        refused = _saved_batch_preflight(saved, rd.get("mode")) if saved else None
        if refused:
            return refused
        if generator.resume_batch(batch_id):
            return success_response({"batch_id": batch_id, "message": "Batch resumed"})
        return error_response("Batch not found or not paused", 404)
    except Exception as e:
        logger.error(f"Failed to resume batch: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/retry/<batch_id>", methods=["POST"])
def retry_batch(batch_id: str):
    """
    Retry a failed (or cancelled) batch using the exact original parameters
    that were persisted at submission time. This lets the UI offer a one-click
    "Retry" without the user having to re-type prompts, re-select images,
    re-choose model, steps, fidelity_mode, LoRA, quality tier, etc.

    Returns the new batch_id (a fresh VideoBatch_... entry is created and queued).
    The original failed batch is left as-is in history.
    """
    try:
        generator = get_batch_video_generator()
        orig = generator.get_batch_status(batch_id)
        if not orig:
            return error_response("Batch not found", 404)
        rd = getattr(orig, "retry_data", None)
        if not rd:
            return error_response("This batch has no retry data (too old, or created before retry support)", 400)

        params = dict(rd.get("params") or {})
        refused = _saved_batch_preflight(params, rd.get("mode"))
        if refused:
            return refused
        mode = rd.get("mode")
        if mode == "text":
            prompts = rd.get("prompts") or []
            if not prompts:
                return error_response("Retry data is missing prompts", 400)
            # start_batch_from_prompts will rebuild items + enqueue
            new_status = generator.start_batch_from_prompts(prompts=prompts, **params)
        elif mode == "image":
            image_paths = rd.get("image_paths") or []
            if not image_paths:
                return error_response("Retry data is missing image_paths", 400)
            prompt = rd.get("prompt", "") or params.pop("prompt", "")
            if prompt:
                params["prompt"] = prompt
            new_status = generator.start_batch_from_images(image_paths=image_paths, **params)
        else:
            return error_response(f"Unknown retry mode: {mode}", 400)

        return success_response({
            "batch_id": new_status.batch_id,
            "status": new_status.status,
            "retried_from": batch_id,
        })
    except Exception as e:
        logger.error(f"Failed to retry batch {batch_id}: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/review/<batch_id>/<item_id>/approve", methods=["POST"])
def approve_held_clip(batch_id: str, item_id: str):
    """Keep a clip a quality check held for review; it is registered into Documents."""
    try:
        result = get_batch_video_generator().approve_item(batch_id, item_id)
        if result is None:
            return error_response("Clip not found", 404)
        return success_response({"batch_id": batch_id, "item_id": item_id, "review": result.review})
    except Exception as e:
        logger.error(f"Failed to approve clip {batch_id}/{item_id}: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/review/<batch_id>/<item_id>/rerender", methods=["POST"])
def rerender_held_clip(batch_id: str, item_id: str):
    """Render one clip again as a new batch with the same settings and a fresh seed.

    Body ``{"better": "full" | "cinema"}``: a lip-sync clip on its own seed, as
    one of its ``better_renders`` in the batch's status."""
    try:
        better = (request.get_json(silent=True) or {}).get("better") or None
        generator = get_batch_video_generator()
        orig = generator.get_batch_status(batch_id)
        if not orig:
            return error_response("Clip not found", 404)
        rd = getattr(orig, "retry_data", None) or {}
        saved = dict(rd.get("params") or {})
        # A batch that kept no settings gets rerender_item's own 400 below.
        refused = _saved_batch_preflight(saved, rd.get("mode")) if saved else None
        if refused:
            return refused
        new_status = generator.rerender_item(batch_id, item_id, better=better)
        if new_status is None:
            return error_response("Clip not found", 404)
        return success_response({
            "batch_id": new_status.batch_id,
            "status": new_status.status,
            "rerender_of": {"batch_id": batch_id, "item_id": item_id},
        })
    except ValueError as e:
        return error_response(str(e), 400)
    except Exception as e:
        logger.error(f"Failed to re-render clip {batch_id}/{item_id}: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/cancel-all", methods=["POST"])
def cancel_all_batches():
    """Cancel every queued/running video generation batch.

    Used by stop.sh and plugin shutdown so disabling ComfyUI or tearing down
    the stack actually kills in-flight VideoGen work instead of leaving the
    worker thread spinning against a dead backend.
    """
    try:
        generator = get_batch_video_generator()
        cancelled = generator.cancel_all_active(reason="Cancelled by shutdown")
        return success_response({
            "cancelled": cancelled,
            "count": len(cancelled),
            "message": f"Cancelled {len(cancelled)} batch(es)",
        })
    except Exception as e:
        logger.error(f"Failed to cancel all batches: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/delete/<batch_id>", methods=["DELETE"])
def delete_batch(batch_id: str):
    try:
        generator = get_batch_video_generator()
        if generator.delete_batch(batch_id):
            return success_response({"batch_id": batch_id, "message": "Batch deleted"})
        return error_response("Batch not found", 404)
    except Exception as e:
        logger.error(f"Failed to delete batch: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/rename/<batch_id>", methods=["PUT"])
def rename_batch(batch_id: str):
    try:
        data = request.get_json(silent=True) or {}
        new_name = data.get("name", "").strip()
        if not new_name:
            return error_response("Name cannot be empty", 400)
        generator = get_batch_video_generator()
        if generator.rename_batch(batch_id, new_name):
            return success_response({"batch_id": batch_id, "display_name": new_name})
        return error_response("Batch not found", 404)
    except Exception as e:
        logger.error(f"Failed to rename batch: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/download/<batch_id>", methods=["GET"])
def download_batch(batch_id: str):
    try:
        generator = get_batch_video_generator()
        try:
            batch_dir = generator._get_batch_dir(batch_id)
        except PathEscapesRoot:
            return error_response("Batch not found", 404)
        if not batch_dir.exists():
            return error_response("Batch not found", 404)

        tmp_fd, tmp_path = tempfile.mkstemp(suffix=".zip")
        os.close(tmp_fd)
        try:
            with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zipf:
                for file_path in batch_dir.rglob("*"):
                    if file_path.is_file():
                        arcname = file_path.relative_to(batch_dir)
                        zipf.write(file_path, arcname)
            # The open handle keeps the data readable after the name is gone,
            # so every download leaves nothing behind in the temp directory
            # (tmpfs on many systems), whether or not the client reads it all.
            archive = open(tmp_path, "rb")
        finally:
            os.unlink(tmp_path)
        return send_file(archive, as_attachment=True, download_name=f"{batch_id}.zip",
                         mimetype="application/zip")
    except Exception as e:
        logger.error(f"Failed to download batch: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/combine-frames/<batch_id>", methods=["POST"])
def combine_frames(batch_id: str):
    try:
        data = request.get_json(silent=True) or {}
        try:
            fps = _int_field(data, "fps", 24)
        except _BadField as e:
            return _failure_response(str(e))
        item_id = data.get("item_id")
        generator = get_batch_video_generator()
        combined = generator.combine_frames(batch_id, item_id=item_id, fps=fps)
        if not combined:
            return error_response("Failed to combine frames (missing frames?)", 400)
        return success_response({"batch_id": batch_id, "item_id": item_id, "video_path": combined})
    except Exception as e:
        logger.error(f"Failed to combine frames: {e}")
        return error_response(str(e), 500)


# ── Video Model Management ──────────────────────────────────────────────

# Model registry: maps model IDs to HuggingFace repos, local paths, and metadata
def _get_comfyui_models_dir():
    try:
        from backend.config import COMFYUI_DIR
    except ImportError:
        COMFYUI_DIR = os.path.join(os.environ.get("GUAARDVARK_ROOT", "."), "plugins", "comfyui", "ComfyUI")
    return Path(COMFYUI_DIR) / "models"


# VIDEO_MODEL_REGISTRY is imported from backend.services.video_model_registry
# (the single source of truth). Don't redefine it here — that's exactly the
# three-copies-that-drift problem issue #36 fixed.

# ─── Download status tracking (hardened for issue #36) ───────────────────────
# The UI polls this dict to render the model-download modal, so it MUST always
# resolve to a terminal state (completed/failed) the UI can act on. A daemon
# download thread that dies, or a backend restart mid-download, used to leave it
# pinned at "downloading" forever — a spinner that never resolves and a 409 lock
# that never clears. Hardening:
#   - persisted to disk so a restart reconciles a stale "downloading" -> "failed"
#   - epoch-stamped so an orphaned thread can't clobber a newer download
#   - stall-detected by the monitor so a frozen HF pull fails instead of hanging
#   - a wedged lock is auto-taken-over once it goes stale (no restart needed)
_video_model_download_lock = threading.Lock()
_DOWNLOAD_STALL_SECONDS = 180  # no new bytes for this long => the pull is wedged
_DOWNLOAD_EPOCH = 0


def _download_status_path() -> Path:
    return Path(os.environ.get("GUAARDVARK_ROOT", ".")) / "data" / "video_model_download_status.json"


def _idle_status() -> dict:
    return {
        "is_downloading": False,
        "current_model": None,
        "progress": 0,
        "status": "idle",
        "error": None,
        "speed_mbps": 0,
        "downloaded_gb": 0,
        "total_gb": 0,
        "updated_at": time.time(),
        "epoch": _DOWNLOAD_EPOCH,
    }


def _persist_download_status() -> None:
    """Best-effort write of the current status to disk. Caller holds the lock."""
    try:
        p = _download_status_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        with open(tmp, "w") as f:
            json.dump(_video_model_download_status, f)
        tmp.replace(p)
    except Exception:
        pass


def _reconcile_download_status_on_load() -> None:
    """Heal a status the previous process left mid-flight (issue #36).

    A daemon download thread cannot survive a backend restart, so any persisted
    'downloading'/'starting' state is necessarily dead. Turn it into an honest
    terminal 'failed' so the UI shows an error + retry instead of a spinner that
    never resolves and a 409 lock that never releases.
    """
    global _video_model_download_status, _DOWNLOAD_EPOCH
    try:
        p = _download_status_path()
        persisted = json.loads(p.read_text()) if p.exists() else None
    except Exception:
        persisted = None
    if not persisted:
        _video_model_download_status = _idle_status()
        return
    _DOWNLOAD_EPOCH = int(persisted.get("epoch", 0))
    if persisted.get("is_downloading") or persisted.get("status") in ("starting", "downloading"):
        persisted.update({
            "is_downloading": False,
            "status": "failed",
            "error": "Download was interrupted by a backend restart. Click Install to retry.",
            "progress": 0,
            "updated_at": time.time(),
        })
        _video_model_download_status = persisted
        _persist_download_status()
    else:
        _video_model_download_status = persisted


_video_model_download_status = _idle_status()
_reconcile_download_status_on_load()


def _check_model_downloaded(model_id: str) -> bool:
    """Check if a video model's files exist and are whole (wherever the
    entry's `dest` says they live; see video_model_registry.resolve_entry_dir)."""
    from backend.services.video_model_registry import entry_files_present
    return entry_files_present(VIDEO_MODEL_REGISTRY.get(model_id))


def _missing_check_files(model_id: str) -> List[str]:
    """The check_files (model + companions) absent or cut short on disk: the
    precise reason a model is not ready (video_model_registry.missing_plan_files)."""
    from backend.services.video_model_registry import missing_plan_files
    return missing_plan_files(model_id)


def _incomplete_check_files(model_id: str) -> Dict[str, str]:
    """Of the missing files, those on disk but truncated or unreadable, with the
    reason (video_model_registry.incomplete_plan_files)."""
    from backend.services.video_model_registry import incomplete_plan_files
    return incomplete_plan_files(model_id)


def _resolve_download_plan(model_id: str) -> List[str]:
    """Expand a model id into what its Install fetches: [model + required
    companions + optional ones], order-preserving (video_model_registry.download_plan)."""
    from backend.services.video_model_registry import download_plan
    return download_plan(model_id)


def _resolve_ready_plan(model_id: str) -> List[str]:
    """[model + required companions]: what must be on disk for it to render
    (video_model_registry.install_plan)."""
    from backend.services.video_model_registry import install_plan
    return install_plan(model_id)


def _detected_total_vram_mb() -> int:
    """Total VRAM of the primary card, 0 when there is none or the probe
    fails. Read once per listing so the tier lookup does not probe per model."""
    try:
        from backend.services.gpu_resource_coordinator import get_available_vram
        return int((get_available_vram() or {}).get("total_mb") or 0)
    except Exception:
        return 0


def _detected_total_ram_gb() -> float:
    """Total system RAM in GB, 0 when it cannot be read."""
    try:
        import psutil
        return round(psutil.virtual_memory().total / 1024 ** 3, 1)
    except Exception:
        return 0.0


def video_models_payload() -> dict:
    """GET /models' data: every registry entry offered here, with its install state."""
    models = []
    total_vram_mb = _detected_total_vram_mb()
    total_ram_gb = _detected_total_ram_gb()
    from backend.services.gpu_resource_coordinator import no_gpu_hardware
    no_gpu = not total_vram_mb and no_gpu_hardware()
    from backend.services.video_model_registry import lower_ram_variant_suggested, short_on_ram
    active_t2v, _ = resolve_active_video_model("t2v", comfyui_down_ok=True)
    active_i2v, _ = resolve_active_video_model("i2v", comfyui_down_ok=True)
    from backend.services.comfyui_version import comfyui_version, offered
    from backend.services.video_render_limits import card_below_vram_floor, card_vram_floor_gb
    comfy_ver = comfyui_version()
    for model_id, info in VIDEO_MODEL_REGISTRY.items():
        # A model whose graph needs a newer ComfyUI than this install runs
        # is neither offered nor installable until ComfyUI is updated.
        if not offered(model_id, comfy_ver):
            continue
        plan = _resolve_download_plan(model_id)
        ready_plan = _resolve_ready_plan(model_id)
        requires = info.get("requires", [])
        caps = model_capabilities(model_id)
        models.append({
            "id": model_id,
            "name": info["name"],
            "description": info["description"],
            "type": info["type"],
            "size_gb": info["size_gb"],
            # vram_mb is what a render is booked for (typical use);
            # min_vram_gb is the card size the preflight refuses below.
            "vram_mb": info["vram_mb"],
            "min_vram_gb": card_vram_floor_gb(model_id),
            "below_card_floor": card_below_vram_floor(model_id, total_vram_mb, no_gpu),
            # UI/SSOT dimension helpers (mirror videoGeneratorPresets MODEL_OPTIONS).
            "dimension_alignment": info.get("dimension_alignment"),
            "max_pixel_area": info.get("max_pixel_area"),
            # is_downloaded = this model's own files present.
            # is_ready = model + every required companion present (truly usable).
            "is_downloaded": _check_model_downloaded(model_id),
            "is_ready": all(_check_model_downloaded(e) for e in ready_plan),
            # The exact files still missing (model + companions) — empty when
            # ready. Makes a partial/wrong-quant install diagnosable (issue #36).
            "missing_files": _missing_check_files(model_id),
            # Of those, the files that are on disk but cut short or
            # unreadable, with the reason; Install fetches them again.
            "incomplete_files": _incomplete_check_files(model_id),
            "requires": requires,
            # Total bytes an Install click will fetch (model + missing deps).
            "install_size_gb": round(
                sum(VIDEO_MODEL_REGISTRY[e]["size_gb"]
                    for e in plan if not _check_model_downloaded(e)),
                2,
            ),
            # Capability contract (registry SSOT): empty for companions.
            # tier_defaults is already resolved for this card's VRAM class
            # so the page seeds its controls without knowing the tiers.
            "capabilities": caps,
            "tier_defaults": tier_defaults_for(model_id, total_vram_mb) if caps else {},
            "license": license_notice(info),
            **license_fields(model_id),
            # LoRA companions name the generation entries they apply to;
            # adapter False marks one no picker may offer.
            "applies_to": info.get("applies_to", []),
            "adapter": info.get("adapter"),
            # The strength a LoRA renders at when a request names none.
            "strength": (float(info.get("strength") or DEFAULT_ADAPTER_STRENGTH)
                         if info.get("type") == "lora" else None),
            "active": model_id in {active_t2v, active_i2v} and bool(model_id),
            "user": bool(info.get("user")) or is_user_model_id(model_id),
            "like": info.get("like"),
            # User text encoders name the shipped companion they stand in for;
            # generation rows say whether their graph accepts one.
            "replaces": info.get("replaces"),
            "encoder_swap": info.get("type") in TEXT_ENCODER_SWAP_TYPES,
            "lora_stack": info.get("type") in LORA_STACK_TYPES,
            # A lower-RAM variant sits beside its entry; it is suggested when
            # this machine has less RAM than that entry needs (#534).
            "min_system_ram_gb": info.get("min_system_ram_gb"),
            "lower_ram_variant_of": info.get("lower_ram_variant_of"),
            "suggested_for_ram": lower_ram_variant_suggested(model_id, total_ram_gb),
            # The modal shows the "needs about N GB" chip from this flag
            # rather than comparing again, so the two cannot drift.
            "short_on_ram": short_on_ram(info.get("min_system_ram_gb"), total_ram_gb),
            "measured": info.get("measured"),
        })
    return {
        "models": models, "active_t2v": active_t2v, "active_i2v": active_i2v,
        # This machine's card, 0 when unread; the page names it in the
        # warning on a model the card is under.
        "total_vram_mb": total_vram_mb,
        # True only when the machine has no graphics card at all; 0 MB above also
        # stands for a card that could not be read.
        "no_gpu": no_gpu,
        "total_ram_gb": total_ram_gb,
    }


@batch_video_bp.route("/models", methods=["GET"])
def list_video_models():
    """List all video models and their installation status."""
    try:
        return success_response(video_models_payload())
    except Exception as e:
        logger.error(f"Error listing video models: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/prompt-presets", methods=["GET"])
def list_prompt_presets():
    """Prompt presets for a model family, read from plugins/comfyui/scripts/prompt_bundles.

    Each preset carries its structured intent and the prompt the compiler
    renders from it, plus format hints (duration, ratio, mode). The community
    gallery is returned as attributed links, never as copied prompt text
    (see the bundle's NOTICE.md).
    """
    try:
        from backend.services import h3_prompt_compiler as h3
        model_id = (request.args.get("model") or "").strip()
        family = (VIDEO_MODEL_REGISTRY.get(model_id) or {}).get("type") or request.args.get("family") or ""
        if family != "minimax":
            return success_response({"family": family, "presets": [], "gallery": None})
        bundle = json.loads((h3.BUNDLE_DIR / "presets.json").read_text(encoding="utf-8"))
        presets = []
        for preset in bundle.get("presets", []):
            intent = h3.intent_from_dict({**preset["intent"], "duration_s": preset.get("duration_s", 5),
                                          "mode": preset.get("mode", "t2va")})
            prompt, diag = h3.compile(intent)
            presets.append({
                "slug": preset["slug"], "title": preset["title"], "category": preset.get("category"),
                "duration_s": preset.get("duration_s"), "ratio": preset.get("ratio"),
                "mode": preset.get("mode", "t2va"), "style": preset.get("style"),
                "prompt": prompt, "intent": preset["intent"], "frames": diag["frames"],
            })
        gallery = None
        gallery_path = h3.BUNDLE_DIR / "gallery_index.json"
        if gallery_path.exists():
            gallery = json.loads(gallery_path.read_text(encoding="utf-8"))
        return success_response({"family": family, "presets": presets, "gallery": gallery})
    except Exception as e:
        logger.error(f"Error listing prompt presets: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/models/download", methods=["POST"])
def download_video_model():
    """Start downloading a video model from HuggingFace."""
    data = request.get_json(silent=True)
    if not data or "model_id" not in data:
        return error_response("No model_id provided", 400)
    return start_video_model_download(data["model_id"])


def start_video_model_download(model_id):
    """Start the registry download plan for model_id (+ required companions).

    Split from the route so the image-models download endpoint can delegate
    Comfy-only catalog entries (sentinel "comfy:" ids, e.g. flux-dev) here —
    their assets live under ComfyUI/models/, not the diffusers snapshot dir,
    and this downloader knows the gated repo + companion files. Returns a
    Flask response.
    """
    global _video_model_download_status, _DOWNLOAD_EPOCH
    try:
        if model_id not in VIDEO_MODEL_REGISTRY:
            return error_response(f"Unknown model: {model_id}", 400)
        from backend.services.comfyui_version import refusal as comfyui_too_old
        too_old = comfyui_too_old(model_id, VIDEO_MODEL_REGISTRY[model_id].get("name"))
        if too_old:
            return error_response(too_old, 409)

        # Build the install plan: the model itself plus any required companion
        # models (a WAN unet needs its VAE + text encoder, etc.). Dedupe while
        # preserving order. Only entries that aren't already on disk get pulled.
        plan = _resolve_download_plan(model_id)
        # Commercial-safe models: the model and every companion Install would fetch.
        blocked = commercial_block_reason(model_id)
        if blocked:
            return error_response(str(blocked), 409, "LICENSE_NOT_COMMERCIAL", details=_license_details(blocked))
        pending = [eid for eid in plan if not _check_model_downloaded(eid)]
        if not pending:
            return success_response({"message": f"{model_id} is already installed", "already_installed": True})
        from backend.services.video_model_registry import require_entry_network
        for eid in pending:
            require_entry_network(VIDEO_MODEL_REGISTRY[eid])

        with _video_model_download_lock:
            now = time.time()
            st = _video_model_download_status
            # Self-heal a wedged lock: a prior download that claims to be running
            # but hasn't progressed within the stall window has a dead/stuck thread
            # behind it — take it over instead of returning 409 forever (issue #36).
            is_stale = (now - st.get("updated_at", 0)) > _DOWNLOAD_STALL_SECONDS
            if st.get("is_downloading") and not is_stale:
                return error_response(
                    f"Already downloading: {st.get('current_model')}", 409
                )
            _DOWNLOAD_EPOCH += 1
            my_epoch = _DOWNLOAD_EPOCH
            plan_total_gb = round(sum(VIDEO_MODEL_REGISTRY[e]["size_gb"] for e in pending), 2)
            _video_model_download_status = {
                "is_downloading": True,
                "current_model": model_id,
                "progress": 0,
                "status": "starting",
                "error": None,
                "speed_mbps": 0,
                "downloaded_gb": 0,
                "total_gb": plan_total_gb,
                "updated_at": now,
                "epoch": my_epoch,
            }
            _persist_download_status()

        def _download_task(plan_ids, my_epoch):
            global _video_model_download_status
            import shutil
            _start_time = time.time()
            stalled = threading.Event()

            def _is_current() -> bool:
                return _video_model_download_status.get("epoch") == my_epoch

            def _update_status(**kw) -> bool:
                # Only the owning epoch may write — a stale orphaned thread must
                # never clobber a newer download's status (issue #36).
                with _video_model_download_lock:
                    if not _is_current():
                        return False
                    _video_model_download_status.update(kw)
                    _video_model_download_status["updated_at"] = time.time()
                    _persist_download_status()
                    return True

            def _dir_bytes(d: Path) -> int:
                total = 0
                if d.exists():
                    for f in d.rglob("*"):
                        try:
                            if f.is_file():
                                total += f.stat().st_size
                        except OSError:
                            pass
                return total

            class _Superseded(Exception):
                """A newer download took over (stale-lock takeover, or the stall
                monitor failed this one): stop before starting another file, so
                two pulls never write the same directory."""

            def _still_owner():
                if stalled.is_set() or not _is_current():
                    raise _Superseded()

            def _pull_one(einfo, local_dir):
                """Pull a single registry entry's files into local_dir."""
                download_entry_files(einfo, local_dir, check=_still_owner)

            last_repo = None
            try:
                from backend.services.video_model_registry import download_entry_files

                # Resolve each entry's target dir up front and snapshot a baseline
                # so progress reflects ONLY the bytes this run adds (dirs like
                # unet/ may already hold other models). Unique dirs only, so a
                # shared dir isn't double-counted.
                entries = []
                from backend.services.video_model_registry import resolve_entry_dir
                for eid in plan_ids:
                    einfo = VIDEO_MODEL_REGISTRY[eid]
                    ldir = resolve_entry_dir(einfo)
                    ldir.mkdir(parents=True, exist_ok=True)
                    entries.append((eid, einfo, ldir))
                uniq_dirs = list({str(ldir): ldir for (_, _, ldir) in entries}.values())
                total_bytes = int(sum(e[1]["size_gb"] for e in entries) * 1024**3)
                baselines = {str(d): _dir_bytes(d) for d in uniq_dirs}

                _update_status(status="downloading")

                # Progress = (current bytes across target dirs) − baseline. This
                # tracks the real .incomplete staging that hf_hub_download writes
                # under local_dir; the old monitor watched ~/.cache/huggingface/hub
                # (the wrong place when local_dir is set) and sat frozen at 0%.
                stop_monitor = threading.Event()

                def _monitor_progress():
                    last_bytes = -1
                    last_change = time.time()
                    while not stop_monitor.is_set():
                        try:
                            downloaded = sum(
                                max(0, _dir_bytes(d) - baselines[str(d)]) for d in uniq_dirs
                            )
                            now = time.time()
                            if downloaded != last_bytes:
                                last_bytes = downloaded
                                last_change = now
                            elif (now - last_change) > _DOWNLOAD_STALL_SECONDS:
                                # No new bytes for the whole stall window: the HF
                                # pull is wedged (dead socket, throttled to zero).
                                # Fail honestly so the UI can retry instead of
                                # spinning forever at a frozen % (issue #36).
                                stalled.set()
                                _update_status(
                                    status="failed",
                                    is_downloading=False,
                                    progress=0,
                                    error=(f"Download stalled — no progress for "
                                           f"{_DOWNLOAD_STALL_SECONDS}s. Check your "
                                           f"network and click Install to retry."),
                                )
                                stop_monitor.set()
                                break
                            elapsed = now - _start_time
                            speed = (downloaded / (1024 * 1024)) / max(elapsed, 0.1)
                            pct = min(int((downloaded / max(total_bytes, 1)) * 100), 99)
                            _update_status(
                                progress=pct,
                                speed_mbps=round(speed, 1),
                                downloaded_gb=round(downloaded / 1024**3, 2),
                            )
                        except Exception:
                            pass
                        stop_monitor.wait(1.0)

                monitor_thread = threading.Thread(target=_monitor_progress, daemon=True)
                monitor_thread.start()

                try:
                    for eid, einfo, ldir in entries:
                        if stalled.is_set() or not _is_current():
                            break
                        last_repo = einfo.get("hf_repo")
                        _update_status(current_model=eid)
                        _pull_one(einfo, ldir)
                        # Verify each entry's files actually landed — no placebo
                        # "completed" when the check paths are still empty.
                        if not _check_model_downloaded(eid):
                            raise RuntimeError(
                                f"Download of {eid} finished but expected files are "
                                f"missing under {ldir}"
                            )
                finally:
                    stop_monitor.set()
                    monitor_thread.join(timeout=2)

                if stalled.is_set() or not _is_current():
                    return  # the monitor or a newer download owns the status

                _update_status(
                    progress=100,
                    downloaded_gb=_video_model_download_status.get("total_gb", 0),
                    status="completed",
                    is_downloading=False,
                )
                logger.info(f"Video model(s) downloaded: {', '.join(plan_ids)}")

            except _Superseded:
                logger.info("Video model download (epoch %s) stopped: superseded", my_epoch)
            except Exception as e:
                logger.error(f"Video model download failed: {e}", exc_info=True)
                if not stalled.is_set():
                    _update_status(
                        status="failed",
                        error=classify_hf_download_error(e, repo_id=last_repo),
                        progress=0,
                        is_downloading=False,
                    )
            finally:
                # Belt-and-suspenders: release the lock for THIS epoch even if an
                # early return skipped the terminal write.
                with _video_model_download_lock:
                    if (_video_model_download_status.get("epoch") == my_epoch
                            and _video_model_download_status.get("is_downloading")):
                        _video_model_download_status["is_downloading"] = False
                        _video_model_download_status["updated_at"] = time.time()
                        _persist_download_status()

        thread = threading.Thread(target=_download_task, args=(pending, my_epoch))
        thread.daemon = True
        thread.start()

        return success_response({
            "message": f"Started downloading {', '.join(pending)}",
            "status": "downloading",
        })
    except na.NetworkAccessBlocked as e:
        # Returned, not raised: the user-model and image routes read this as a response.
        return na.error_response(e)
    except Exception as e:
        logger.error(f"Error starting video model download: {e}")
        return error_response(str(e), 500)


@batch_video_bp.route("/models/from-hf", methods=["POST"])
def preview_hf_video_model():
    """Parse a Hugging Face paste and list weight files. Does not download."""
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return error_response("Paste a Hugging Face URL or org/repo.", 400)
    na.require(na.hugging_face_url(), "model-lookup")
    repo_id = None
    try:
        repo_id = parse_hf_url(url)["hf_repo"]
        preview = preview_hf_url(url)
        from backend.services.model_license import card_license_fields
        preview.update(card_license_fields(preview.get("license"), preview["hf_repo"]))
        return success_response(preview)
    except ValueError as e:
        return error_response(str(e), 400)
    except Exception as e:
        logger.error("HF preview failed: %s", e)
        return error_response(classify_hf_download_error(e, repo_id=repo_id), 400)


@batch_video_bp.route("/models/user", methods=["POST"])
def add_user_video_model():
    """Register a user model (same shape as the shipped catalog) and optionally Install."""
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    hf_repo = (data.get("hf_repo") or "").strip()
    revision = (data.get("revision") or "main").strip() or "main"
    files = data.get("files") if isinstance(data.get("files"), list) else []
    inspected = None
    if not url and hf_repo:
        src = None
        if len(files) == 1 and isinstance(files[0], dict):
            src = files[0].get("src")
        url = hf_inspect_url(hf_repo, revision, src)
    if url:
        na.require(na.hugging_face_url(), "model-lookup")
        try:
            inspected = preview_hf_url(url)
        except ValueError as e:
            return error_response(str(e), 400)
        except Exception as e:
            logger.error("HF re-inspect failed: %s", e)
            return error_response(classify_hf_download_error(e, repo_id=hf_repo or None), 400)
        hf_repo = inspected["hf_repo"]
        revision = inspected.get("revision") or revision
        if inspected.get("unwired"):
            return error_response(inspected["unwired"].get("reason") or "That architecture is not wired yet.", 400)
        if inspected.get("src") and not files:
            files = [{"src": inspected["src"]}]
    else:
        return error_response("Paste a Hugging Face URL or org/repo.", 400)
    if not files:
        return error_response(
            "Pick at least one weight file. Pasting a repo root does not snapshot the whole repo.",
            400,
        )
    # Commercial-safe models: a non-commercial repo is not added. One whose
    # license can be acknowledged is, so its row can offer that; its Install
    # is refused until then.
    from backend.services.model_license import card_license_fields
    card = card_license_fields((inspected or {}).get("license"), hf_repo)
    if card["commercial_blocked"] and not card["commercial_ack"]:
        return error_response(card["commercial_block_reason"], 409, "LICENSE_NOT_COMMERCIAL")
    try:
        mid, entry, problems = add_user_model(
            license=(inspected or {}).get("license"),
            role=(data.get("role") or "").strip(),
            like_id=(data.get("like") or "").strip(),
            hf_repo=hf_repo,
            files=files,
            name=(data.get("name") or "").strip() or None,
            model_id=(data.get("id") or "").strip() or None,
            description=(data.get("description") or "").strip() or None,
            revision=revision,
            known_files=inspected["files"] if inspected else None,
        )
    except DuplicateUserModel as e:
        return error_response(str(e), 409, data={"id": e.model_id})
    except ValueError as e:
        return error_response(str(e), 400)
    except Exception as e:
        logger.error("add user video model failed: %s", e)
        return error_response(str(e), 500)
    install = str(data.get("install", "true")).lower() != "false"
    download_payload = None
    if install:
        dl = start_video_model_download(mid)
        resp_obj, status = dl if isinstance(dl, tuple) else (dl, getattr(dl, "status_code", 200))
        body = resp_obj.get_json(silent=True) or {}
        if status >= 400 or not body.get("success"):
            err = (body.get("error") or {})
            download_payload = {
                "error": err.get("message") if isinstance(err, dict) else (err or body.get("message")),
                "status": status,
            }
        else:
            download_payload = body.get("data")
    return success_response({
        "id": mid,
        "entry": {
            "id": mid,
            "name": entry.get("name"),
            "type": entry.get("type"),
            "like": entry.get("like"),
            "applies_to": entry.get("applies_to") or [],
            "files": entry.get("files"),
            "hf_repo": entry.get("hf_repo"),
            "size_gb": entry.get("size_gb"),
        },
        "verify": problems,
        "download": download_payload,
    })


@batch_video_bp.route("/models/user/<model_id>", methods=["DELETE"])
def delete_user_video_model(model_id):
    """Remove a user-added catalog entry. Shipped ids are refused."""
    delete_files = str(request.args.get("delete_files") or (request.get_json(silent=True) or {}).get("delete_files") or "").lower() in (
        "1", "true", "yes",
    )
    try:
        result = remove_user_model(model_id, delete_files=delete_files)
    except ValueError as e:
        return error_response(str(e), 403)
    except KeyError as e:
        return error_response(str(e), 404)
    except Exception as e:
        logger.error("remove user video model failed: %s", e)
        return error_response(str(e), 500)
    return success_response(result)


def get_video_model_download_state() -> dict:
    """The download under way, or the last one's outcome (a copy)."""
    with _video_model_download_lock:
        return dict(_video_model_download_status)


@batch_video_bp.route("/models/download-status", methods=["GET"])
def get_video_model_download_status():
    """Get current video model download progress."""
    try:
        return success_response(get_video_model_download_state())
    except Exception as e:
        logger.error(f"Error getting download status: {e}")
        return error_response(str(e), 500)

