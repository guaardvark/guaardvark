"""Music-video pipeline Celery tasks.

Clones the Production swarm pattern (production_swarm_tasks.py): a stage-guarded
context manager that no-ops on stage mismatch (idempotent crash-resume), fails
the stage cleanly on any exception, and on clean exit atomically advances +
tail-calls the next agent.

Stages: analyzing → (USER GATE) → generating → assembling → complete.

The generating stage is special: it self-re-dispatches ONE clip per invocation
(see run_clip_generator) so a 100+ clip render never blocks the worker for hours,
crash-resumes per-clip, and lets other queued work interleave between clips.
"""
import logging
import json
import math
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

import requests
from celery import Celery
from flask import current_app
from sqlalchemy.exc import InvalidRequestError

from backend.models import db, MusicVideo, Document
from backend.services.music_video_service import (
    PENDING_TEMPLATE_KEY,
    MusicVideoService,
    attach_outputs_to_project,
    clip_file_name,
    clip_input_hash,
    clip_needs_render,
    compute_bar_cut_plan,
    compute_cut_plan,
    fill_clip_to_duration,
    plan_cadence,
    held_cuts,
    map_template_cuts,
    probe_duration,
    template_is_one_to_one,
    template_prompts_in_style,
    stills_keyframe_model,
    stored_keyframe_model,
    template_plan,
    end_storyboard_run,
    start_storyboard_run,
    storyboard_file_name,
)
from backend.services.music_video_performance import keyframe_prompt as perf_keyframe_prompt
from backend.services import music_video_photos as mv_photos
from backend.services.plugin_bridge import ensure_plugin_running, PluginUnavailable

log = logging.getLogger(__name__)


def _raise_plugin_refusal(resp, doing: str) -> None:
    """Raise with the Video Editor plugin's own reason when it refused a
    request. The plugin answers an error with ``{"detail": ...}`` (melt
    missing, a clip it cannot read); requests' own message for the status
    line says none of it."""
    if resp.status_code < 400:
        return
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, list):
        # FastAPI's validation errors: one {"loc", "msg"} per field.
        detail = "; ".join(
            f"{'.'.join(str(part) for part in d.get('loc', []))}: {d.get('msg')}" if isinstance(d, dict) else str(d)
            for d in detail)
    reason = str(detail or (resp.text or "").strip()[:500] or f"HTTP {resp.status_code}")
    raise RuntimeError(f"The Video Editor plugin could not {doing}: {reason}")


def _render_kind(exc):
    """The RenderErrorKind an exception carries or is classified as (job_types)."""
    from backend.services.job_operation_gate import classify_render_exception
    return classify_render_exception(exc)


def _comfyui_unavailable(what: str):
    """ComfyUI is not answering for ``what``: a COMFYUI_DOWN failure with the
    sentence every tool gives for a stopped service. Music-video stages start
    ComfyUI only through the stage prep (GUAARDVARK_PIPELINE_STAGE_PREP)."""
    from backend.services.job_types import RenderErrorKind, RenderFailure
    from backend.services.plugin_bridge import service_down_message
    return RenderFailure(RenderErrorKind.COMFYUI_DOWN, (
        f"ComfyUI unavailable for {what}. "
        + service_down_message("comfyui", context="music-video")))

PLUGIN_URL = "http://127.0.0.1:8207"   # video_editor plugin (analyze + assemble)
# Between clips, wait out the GPU gate's post-release cooldown (job_operation_gate
# GPU_RELEASE_COOLDOWN_S ~8s) before the next clip claims the GPU — otherwise the
# tail-call hits "GPU cooling down" immediately. Also the retry delay for transient
# GPU-busy / plugin-cooldown conditions.
GPU_COOLDOWN_RETRY_S = 12
# Longest a single clip may keep deferring on GPU-busy / plugin-unavailable before the stage fails.
CLIP_DEFER_MAX_S = int(os.environ.get("GUAARDVARK_MV_CLIP_DEFER_MAX_S", str(3 * 3600)))
# i2v render size when a video's settings name none (see _settings).
DEFAULT_I2V_WIDTH, DEFAULT_I2V_HEIGHT = 832, 480
# Keyframe still size when a video's settings name none (see _settings).
DEFAULT_STILL_WIDTH, DEFAULT_STILL_HEIGHT = 1344, 768


def _settings(mv: MusicVideo) -> dict:
    """Render settings with defaults. Final timeline is landscape 1080p @24fps;
    the Wan i2v CLIPS are generated at 16fps (Wan 2.2 14B's native rate — matches
    the engine default and the VideoGen page) and conformed onto that timeline.
    Stills generated at a VRAM-friendly 16:9 and cover-scaled at fill time."""
    s = dict(mv.settings_json or {})
    s.setdefault("fps", 24)
    s.setdefault("width", 1920)
    s.setdefault("height", 1080)
    # Keyframe still at SDXL's native 16:9 bucket (1344x768 ≈ 1.03MP, matching SDXL's
    # ~1.05MP training res). The old 1024x576 (0.59MP) was well under native and made
    # SDXL render soft/blurry — a sharp, high-res identity anchor also gives the i2v a
    # far better frame to animate (it cover-scales down to i2v_width/height anyway).
    s.setdefault("still_width", DEFAULT_STILL_WIDTH)
    s.setdefault("still_height", DEFAULT_STILL_HEIGHT)
    # i2v RENDER dims — 16:9 landscape (832x480 = WAN's standard 480p, low OOM risk,
    # divisible-by-16). WITHOUT this the request defaults to 512x512 and every clip
    # renders SQUARE, then the fill cover-crops it (the "square video" bug). The
    # fill step cover-scales this to the final width/height (1920x1080), and since
    # it's already 16:9 there's no crop. Bump to 1280x720 for more detail if VRAM allows.
    s.setdefault("i2v_width", DEFAULT_I2V_WIDTH)
    s.setdefault("i2v_height", DEFAULT_I2V_HEIGHT)
    # i2v model selection. Prefer explicit "i2v_model" (e.g. "wan22-14b-i2v") for full
    # flexibility like the main VideoGeneratorPage. Falls back to the legacy i2v_engine
    # mapping for backward compat.
    # Wan 2.2 I2V is generally the highest quality motion option available for the
    # storyboard → i2v flow.
    if not s.get("i2v_model"):
        engine = (s.get("i2v_engine") or "").strip().lower()
        if engine in ("cogvideox", "cog", "svd"):
            s["i2v_model"] = "cogvideox-5b-i2v"
        else:
            from backend.services.video_model_registry import resolve_active_video_model, DEFAULT_I2V_MODEL
            picked, _err = resolve_active_video_model("i2v", surface="music-video")
            s["i2v_model"] = picked or DEFAULT_I2V_MODEL
    s.setdefault("i2v_engine", "wan")  # keep for _max_clip_s etc.
    # Keyframe model — enforce the identity-lock invariant in the BACKEND, not just
    # as a fragile frontend onChange (MusicVideoPage promotes it on the consistency
    # checkbox, but restored settings / API / CLI never fire that). A trained
    # character LoRA only binds on the FLUX-dev(+LoRA) or SDXL(+LoRA) branch of
    # comfyui_image_generator; the flux-schnell branch has no LoRA loader nodes and
    # SILENTLY drops the LoRA (comfyui_image_generator.py:165) — you get the trigger
    # word with none of the weights. So when consistency is ON and a LoRA reference
    # is reachable, never let keyframe_model stay LoRA-blind (flux-schnell / unset).
    _lora_reachable = bool(s.get("loras") or s.get("lora_paths") or s.get("subject_ids"))
    if s.get("use_lora_consistency") and _lora_reachable:
        # Route keyframe model from LoRA sidecar family (Z-Image default train base,
        # SDXL legacy, or FLUX). Never force SDXL when the cast LoRA is Z-Image —
        # character_still_pipeline handles offline vs Comfy.
        req_model = (s.get("keyframe_model") or "").lower()
        if "flux" in req_model and "dev" in req_model:
            pass
        else:
            try:
                from backend.services.media_model_registry import (
                    read_lora_sidecar,
                    resolve_inference_for_loras,
                )
                paths = _explicit_loras(s)
                if not paths and s.get("subject_ids"):
                    from backend.models import Subject
                    for sid in s["subject_ids"]:
                        sub = db.session.get(Subject, int(sid))
                        if sub and sub.lora_path:
                            paths.append(sub.lora_path)
                if paths:
                    route = resolve_inference_for_loras(paths)
                    fam = (route.get("family") or "").lower()
                    if fam == "zimage":
                        s["keyframe_model"] = route.get("offline_model_key") or "zimage-turbo"
                    elif fam == "flux":
                        s["keyframe_model"] = route.get("comfy_model_tag") or "flux-dev"
                    else:
                        s["keyframe_model"] = route.get("comfy_model_tag") or "sdxl"
                else:
                    s["keyframe_model"] = "zimage-turbo"
            except Exception:
                s.setdefault("keyframe_model", "zimage-turbo")
    else:
        s["keyframe_model"] = stored_keyframe_model(s)
    # --- Playback / cost tuning (per-video; surfaced in the create form) -------
    # fill_method: how a short generated clip is stretched to fill its cut slot.
    #   "forward"   — forward motion only, slow-to-fill (DEFAULT; fixes the moonwalk)
    #   "boomerang" — legacy forward+reverse (the moonwalk; opt-in for ambient clips)
    #   "loop"      — forward repeat
    s.setdefault("fill_method", "forward")
    # max_stretch: per-clip stretch budget. The planner caps each cut at
    # max_clip_s × max_stretch, and the forward fill slows a clip up to this factor.
    # 2.0 = natural slowdown, no clip-halving. Raise it to trade GPU clips for
    # more CPU slowdown (fewer, longer cuts) — the opt-in "render fewer, slow down".
    s.setdefault("max_stretch", 2.0)
    # i2v_steps: override WAN denoising steps (None → engine default 25). The
    # "increase steps a hair" quality lever when slowing clips down more.
    s.setdefault("i2v_steps", None)
    # interpolation_multiplier: RIFE frame interpolation at generation (1=off,
    # 2=double, 4=quad). The "more frames" lever for smooth slow-mo. Default 2
    # preserves the prior implicit behavior (VideoGenerationRequest's own default).
    # Above 1 it means "on": a cut is rendered with the multiplier that lands
    # its frames on the timeline evenly (_cut_cadence), which may differ.
    s.setdefault("interpolation_multiplier", 2)
    # style_recipe_name: controls global filter/transition palettes for the final Shotcut edit
    # (e.g. "Music Video", "Cinematic", "Grunge" from data/agent/style_recipes). Lets the
    # planner and assembler use appropriate editing tools.
    s.setdefault("style_recipe_name", "default")
    # Director: per-cut distinct prompts (the storyboard layer). ON by default; set
    # False to fall back to one global style_prompt for every clip (the old behavior).
    s.setdefault("director_enabled", True)
    # planning_mode: "narrative" (default — continuity + subjects) or "visual" / "mood_arc"
    # (abstract, energy-driven visual progression / tone poem, better for instrumental / soundtrack / thinking music).
    s.setdefault("planning_mode", "narrative")
    # Optional free-text guidance that was provided at regen time (or at create) and fed
    # to the Director as extra instructions for the mood arc / specific direction.
    s.setdefault("director_guidance", None)
    # Flux asset overrides for keyframe/storyboard still generation (flux-schnell path).
    # Passed to ComfyUIImageGenerator so per-MV choice of GGUF/clip/vae files is possible.
    for k in ("flux_unet", "flux_t5", "flux_clip", "flux_vae"):
        s.setdefault(k, None)
    # Singer on camera (music_video_performance): off unless the video asks.
    from backend.services.music_video_performance import PERFORMANCE_DEFAULTS
    for k, v in PERFORMANCE_DEFAULTS.items():
        s.setdefault(k, v)
    return s


# Per-family clip clamps the i2v step has always used for the storyboard →
# I2V flow (frames, fps); models that declare native_fps / max_frames in the
# registry override them.
_LEGACY_CLIP = {"wan": (17, 49, 16), "cogvideox": (14, 25, 7)}


def _clip_profile(s: dict) -> dict:
    """{min_frames, max_frames, fps, audio_out, model} for the chosen i2v model.

    A model that declares its capabilities in the registry (native_fps,
    max_frames, min_clip_s, max_clip_s, audio_out) is described from them; the
    Wan and CogVideoX clamps stay for entries that do not."""
    from backend.services.video_model_registry import model_capabilities, DEFAULT_I2V_MODEL
    model = s.get("i2v_model") or DEFAULT_I2V_MODEL
    caps = {}
    try:
        caps = model_capabilities(model) or {}
    except Exception:  # noqa: BLE001 — the legacy clamps still apply
        caps = {}
    if caps.get("native_fps") and caps.get("max_frames"):
        fps = int(caps["native_fps"])
        min_frames = int(round(float(caps.get("min_clip_s") or 0) * fps)) or 5
        return {
            "model": model, "fps": fps, "min_frames": min_frames,
            "max_frames": int(caps["max_frames"]), "audio_out": bool(caps.get("audio_out")),
            "frame_rule": caps.get("frame_rule"),
        }
    lo, hi, fps = _LEGACY_CLIP["wan" if "wan" in model.lower() else "cogvideox"]
    return {"model": model, "fps": fps, "min_frames": lo, "max_frames": hi, "audio_out": False, "frame_rule": None}


def _cadence_frames(model: str, prof: dict, wanted: float) -> int:
    """The frame count to ask ``model`` for so a clip spans ``wanted`` frame
    intervals: rounded up onto the model's frame grid (a count off the grid
    is cut down to it by the model), inside the profile's clamps."""
    from backend.services.video_model_registry import snap_frames
    frames = max(prof["min_frames"], math.ceil(wanted - 1e-6) + 1)
    try:
        frames = snap_frames(model, frames, up=True)
        if frames > prof["max_frames"]:
            frames = snap_frames(model, prof["max_frames"])
    except Exception:  # noqa: BLE001 - the clamps below still apply
        pass
    return max(prof["min_frames"], min(prof["max_frames"], frames))


def _max_clip_s(s: dict) -> float:
    """Longest real forward clip the chosen i2v model produces, in seconds.

    The planner uses this × max_stretch as its cut ceiling so a forward clip
    can always fill its slot without a reverse. A native-audio model (MiniMax
    H3) renders the whole cut in one pass, so its ceiling is its longest clip."""
    prof = _clip_profile(s)
    return prof["max_frames"] / prof["fps"]


# Fraction of the full Clip Stretch budget applied to the *shortest* (highest-energy) cuts.
# The planner targets cut length in [native_clip × stretch × MIN_STRETCH_FRACTION,
# native_clip × stretch] (loud → short end, calm → long end). At fraction 0.5 and stretch 4,
# loud cuts ≈ 2.04×2 = 4.1s and calm cuts ≈ 8.2s; at stretch 1 the whole band collapses to the
# native ~2s clip (no slow-mo). Tunable: raise toward 1.0 for more uniform (longer) loud cuts.
MIN_STRETCH_FRACTION = 0.5


def _cut_length_bounds(s: dict) -> tuple[float, float]:
    """(min_cut_s, max_cut_s) the planner targets, both scaled by the Clip Stretch budget so
    the setting actually controls clip length. See MIN_STRETCH_FRACTION."""
    native = _max_clip_s(s)
    stretch = float(s["max_stretch"])
    max_cut_s = native * stretch
    min_cut_s = native * max(1.0, stretch * MIN_STRETCH_FRACTION)
    return min_cut_s, max_cut_s


from backend.config import COMFYUI_URL


def _fast_profile(model: str, s: dict) -> Optional[str]:
    """The Lightning speed profile for ``model`` when the video renders fast
    and the profile's LoRAs are installed; None (the model's standard steps)
    otherwise. A missing LoRA is logged, not fatal: the cut renders slower."""
    from backend.services import music_video_performance as perf
    if perf.render_speed(s) != "fast":
        return None
    from backend.services.video_model_registry import speed_profile_for
    prof = speed_profile_for(model, perf.FAST_PROFILE)
    if prof is None:
        return None
    if not prof.get("lora_installed"):
        log.info("Music video: %s Lightning LoRA not installed; rendering at standard steps. "
                    "Install it from Manage Video Models for fast renders.", model)
        return None
    return perf.FAST_PROFILE


def _lip_sync_check_on(s: dict) -> bool:
    """Whether this video corrects and re-renders singing cuts by their lip-sync
    score ("Check lip sync"). Off unless the video's settings say so; the score
    itself is recorded either way."""
    return bool((s or {}).get("lip_sync_check"))


def _singing_postroll_s(s: dict, spare: bool = False) -> float:
    """Footage rendered after a singing cut. ``spare`` asks for enough to move
    a late mouth back into place (lip_sync_score): the lip-sync check's second
    and third renders of a cut use it, its first render is the usual one."""
    postroll = float(s.get("performance_postroll_s") or 0.3)
    if spare:
        from backend.services.lip_sync_score import CHECK_POSTROLL_S
        postroll = max(postroll, CHECK_POSTROLL_S)
    return postroll


def _score_singing_render(s: dict, req_kwargs: dict, clip_path, slot_s: float) -> Optional[dict]:
    """The lip-sync verdict for one render of a singing cut against the vocal
    slice it was given, or None when no score can be made. Never raises."""
    try:
        from backend.services import lip_sync_score
        guide = (req_kwargs.get("guides") or [{}])[0]
        fps = float(req_kwargs.get("fps") or 16)
        seek = float(guide.get("seek_s") or 0.0)
        trim = float(req_kwargs.get("_trim_s") or 0.0)
        raw_s = float(req_kwargs.get("duration_frames") or 0) / fps
        spans = []
        for word in (s.get("sung_words") or {}).get("words") or []:
            try:
                a, b = float(word[0]) - seek, float(word[1]) - seek
            except (TypeError, ValueError, IndexError):
                continue
            if b > 0 and a < raw_s:
                spans.append([a, b])
        score = lip_sync_score.measure(str(clip_path), guide.get("path"), seek, spans or None)
        # One frame is kept back so a corrected trim never asks for a frame the render lacks.
        return lip_sync_score.judge(
            score, early_margin_s=trim, late_margin_s=max(0.0, raw_s - trim - float(slot_s) - 1.0 / fps))
    except Exception as e:  # noqa: BLE001 - a check never fails a rendered cut
        log.warning("music video: lip-sync score unavailable for %s: %s", clip_path, e)
        return None


def _interrupted(e: Exception) -> bool:
    """Whether a render failure is a cancel or an interrupt, not a fault. An
    interrupt arrives as a CANCELLED render failure; older ComfyUI paths put
    the event name in the text."""
    from backend.services.job_types import RenderErrorKind
    return (isinstance(e, CutCancelled)
            or _render_kind(e) in (RenderErrorKind.CANCELLED, RenderErrorKind.INTERRUPTED)
            or "execution_interrupted" in str(e).lower())


class CutCancelled(RuntimeError):
    """The music video was cancelled while a cut was between renders."""


def _render_singing_cut(s: dict, req_kwargs: dict, render, slot_s: float, chosen_seed,
                        with_spare=None, on_try=None, cancelled=None) -> tuple:
    """Render a singing cut and score its lip sync:
    ``(request, clip path, record, trim_s)``, the trim being the pre-roll the
    conform cuts away plus the record's correction.

    ``render(kwargs)`` renders one try and returns ``(request, path)``. The
    first try is the request as it stands. With the lip-sync check off it is
    the only one and the record is only kept. With the check on, a try that
    neither follows the voice nor can be moved into place within its spare
    footage is rendered again with another seed and the longer post-roll
    ``with_spare()`` gives the request, up to lip_sync_score.MAX_TRIES, and
    the best try is the one returned. A later try that fails to render keeps
    the best so far rather than losing the cut. ``cancelled()`` is asked
    before each later try; True raises CutCancelled. The renders not kept
    are deleted."""
    from backend.services import lip_sync_score
    check = _lip_sync_check_on(s)
    tries = lip_sync_score.MAX_TRIES if check else 1
    best = None
    made = []
    retry_error = None
    for attempt in range(tries):
        kwargs = dict(req_kwargs)
        if attempt:
            if cancelled and cancelled():
                raise CutCancelled("cancelled between lip-sync tries")
            if with_spare:
                kwargs.update(with_spare())
            # The first try keeps the seed it was given, or none; each later one names its own.
            kwargs["seed"] = (int(chosen_seed) + attempt if chosen_seed is not None
                              else int.from_bytes(os.urandom(4), "big") & 0x7FFFFFFF)
        if on_try:
            on_try(attempt + 1, tries)
        try:
            req, path = render(kwargs)
        except Exception as e:  # noqa: BLE001 - judged below
            if best is None or _interrupted(e):
                raise
            retry_error = str(e)[:300]
            log.warning("music video singing cut: try %d of %d did not render, keeping the best so far: %s",
                        attempt + 1, tries, e)
            break
        made.append(path)
        record = _score_singing_render(s, kwargs, path, slot_s)
        if record is not None:
            record["checked"] = check
            if kwargs.get("seed") is not None:
                record["seed"] = kwargs["seed"]
            log.info("music video singing cut, try %d of %d: %s", attempt + 1, tries, lip_sync_score.describe(record))
        if best is None or lip_sync_score.better(record, best[2]):
            best = (req, path, record, float(kwargs.get("_trim_s") or 0.0))
        if not check or lip_sync_score.passes(record):
            break
    req, path, record, trim_s = best
    if record is None and check:
        # Asked for and not made: say so on the cut instead of looking like a pass.
        record = {"state": lip_sync_score.NOT_SCORED, "checked": True,
                  "reason": lip_sync_score.unavailable_reason() or "the lip-sync measurement did not finish"}
    if record is not None:
        record["tries"] = len(made)
        if retry_error:
            record["retry_error"] = retry_error
        if check:
            trim_s = max(0.0, trim_s + float(record.get("correction_s") or 0.0))
        else:
            record.pop("correction_s", None)
    for other in made:
        if str(other) != str(path):
            try:
                os.unlink(other)
            except OSError:
                pass
    return req, path, record, trim_s


def _cut_cadence(s: dict, native_fps: float, wanted_stretch: float, lo: float, hi: float) -> Optional[dict]:
    """plan_cadence for a cut of this video: the frame interpolation and
    slowdown that put the model's frames on the timeline evenly, or None when
    there is none in [lo, hi]. Frame interpolation the video switched off
    stays off."""
    return plan_cadence(native_fps, s.get("fps") or 24, wanted_stretch, lo=lo, hi=hi,
                        interpolate=int(s.get("interpolation_multiplier") or 2) > 1)


def _singing_request(mv: MusicVideo, s: dict, clip: dict, shot_prompt: str, spare: bool = False) -> dict:
    """The request fields that make a cut sing: the S2V model, its voice slice
    of the vocal stem, the singer prompt, and the pre-roll the conform cuts
    away (``_trim_s``, not a request field). ``spare`` renders more footage
    after the cut (_singing_postroll_s)."""
    from backend.services import music_video_performance as perf
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    model = s.get("performance_model") or perf.PERFORMANCE_MODEL
    entry = VIDEO_MODEL_REGISTRY.get(model) or {}
    fps = int(entry.get("native_fps") or 16)
    a, b, frames, trim = perf.cut_audio_window(
        float(clip["start"]), float(clip["end"]),
        preroll_s=float(s.get("performance_preroll_s") or 0.5),
        postroll_s=_singing_postroll_s(s, spare),
        fps=fps, max_frames=_singer_max_frames(s, entry),
    )
    # A continuous take reads the voice one whole pass at a time.
    from backend.services.comfyui_video_workflows import S2V_PASS_AUDIO_FRAMES
    voice_frames = frames
    if frames > int(entry.get("max_frames") or 81):
        voice_frames = -(-frames // S2V_PASS_AUDIO_FRAMES) * S2V_PASS_AUDIO_FRAMES
    heard = (s.get("sung_words") or {}).get("words")
    if heard:
        from backend.services.music_video_lyrics import words_between
        words = words_between(heard, float(clip["start"]), float(clip["end"]))
    else:
        words = perf.lyric_words_for(float(clip["start"]), float(clip["end"]), s.get("vocal_spans") or [],
                                     perf.lyric_lines(_song_lyrics(mv)))
    profile = _fast_profile(model, s)
    # A singing clip plays at its own speed, so only a multiplier whose frames
    # sit on the timeline's at that speed is clean (16 fps x3 on 24 fps).
    cadence = _cut_cadence(s, fps, 1.0, 1.0, 1.0)
    return {
        "model": model,
        "speed_profile": profile,
        "prompt": perf.performance_prompt(shot_prompt, words, pronoun=perf.singer_pronoun(s), fast=bool(profile)),
        "negative_prompt": perf.PERFORMANCE_NEGATIVE,
        "duration_frames": frames,
        "fps": fps,
        "width": int(s.get("performance_width") or 832),
        "height": int(s.get("performance_height") or 480),
        "num_inference_steps": int(s.get("performance_steps") or 20),
        "interpolation_multiplier": cadence["multiplier"] if cadence else int(s.get("interpolation_multiplier") or 2),
        "h3_intent": None,
        "guides": [{"kind": "audio", "path": s["vocal_stem"]["path"], "frame_idx": 0,
                    "seek_s": a, "duration_s": voice_frames / float(fps) + 0.1}],
        "_trim_s": trim,
    }


def _comfyui_free_vram():
    """Unload ComfyUI's resident models so the next step gets a clean GPU.

    CRITICAL between the FLUX still and the i2v: ComfyUI custom i2v nodes
    (CogVideoXWrapper, and to a lesser degree the WAN GGUF loader) move their
    models onto CUDA WITHOUT asking ComfyUI to evict anything first — so FLUX's
    ~10GB stays resident and the animator's text-encoder/transformer load OOMs
    (observed: CogVideoTextEncode torch.OutOfMemoryError). Freeing here gives the
    animator the full card and lets us run higher-quality (Q6/Q8) quants.

    Delegates to the canonical reclaim in gpu_resource_policy — one implementation
    shared across every image→video handoff. Best-effort — never fatal."""
    from backend.services.gpu_resource_policy import free_comfyui_vram
    free_comfyui_vram()


def _clip_dir(mv_id: int) -> Path:
    try:
        from backend.config import OUTPUT_DIR
    except Exception:
        OUTPUT_DIR = str(Path(__file__).resolve().parents[2] / "data" / "outputs")
    d = Path(OUTPUT_DIR) / "videos" / f"music_video_{mv_id}" / "clips"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _song_lyrics(mv: MusicVideo) -> str:
    """The song's lyrics, line breaks kept: the ones pasted on the video, else
    those stored on the song's Document (ACE-Step and MiniMax Music 3 write
    them); "" when there are none."""
    pasted = str((mv.settings_json or {}).get("lyrics") or "").strip()
    if pasted:
        return pasted
    if not mv.song_document_id:
        return ""
    try:
        doc = db.session.get(Document, mv.song_document_id)
        meta = doc.file_metadata if doc else None
        if isinstance(meta, str):
            meta = json.loads(meta)
        return str((meta or {}).get("lyrics") or "")
    except Exception:  # noqa: BLE001 — lyrics are a bonus, never a blocker
        return ""


def _song_lyrics_guidance(mv: MusicVideo) -> str | None:
    """The song's lyrics as thematic direction for the director, when the
    song was generated here and its Document carries them (ACE-Step and
    MiniMax Music 3 write the same keys). The shots must never quote them:
    the model would render the words as text."""
    lyrics = " ".join(_song_lyrics(mv).split())
    if not lyrics:
        return None
    return (
        "LYRICS of the song, as thematic source only (never quote them, never show text; "
        f"use them for subject, mood and story arc): {lyrics[:1500]}"
    )


def _resolve_song_path(mv: MusicVideo) -> str | None:
    """Absolute on-disk path for the song: cached song_path wins, else resolve the
    Document. Uploaded Documents store a path relative to UPLOAD_DIR (data/uploads),
    not cwd — try upload-relative first, then absolute, then cwd-relative."""
    if mv.song_path and os.path.exists(mv.song_path):
        return mv.song_path
    if mv.song_document_id:
        doc = db.session.get(Document, mv.song_document_id)
        if doc:
            path = getattr(doc, "file_path", None) or doc.path or doc.filename
            if path:
                from backend.config import UPLOAD_DIR
                p = Path(path)
                candidates = [p] if p.is_absolute() else [Path(UPLOAD_DIR) / p, Path.cwd() / p]
                for c in candidates:
                    if c.exists():
                        return str(c.resolve())
    return None


def _explicit_loras(s: dict) -> list[str]:
    """The video's explicit ``loras`` / ``lora_paths``, stripped. Raises ValueError
    with a sentence for the person when one lies outside Guaardvark's model and
    Cast Library folders (a row saved before the API checked them)."""
    from backend.services.music_video_service import explicit_lora_problem

    problem = explicit_lora_problem(s)
    if problem:
        raise ValueError(problem)
    explicit = s.get("loras") or s.get("lora_paths") or []
    if not isinstance(explicit, (list, tuple)):
        return []
    return [p.strip() for p in explicit if isinstance(p, str) and p.strip()]


def _keyframe_cast_context(
    mv: MusicVideo, s: dict, base_prompt: str, cut: dict | None = None
) -> tuple[list[str], list[int], str]:
    """Resolve cast for music-video keyframes.

    Returns ``(lora_paths, subject_ids, scene_prompt)``. Identity lock is applied
    once inside ``render_character_still`` (identity core — not full bible, not
    bible-clause anchors). Scene prompt is returned raw.

    Settings: ``use_lora_consistency`` + ``subject_ids`` and/or explicit
    ``loras`` / ``lora_paths``. Empty paths when consistency is off. A cut with
    its own ``subject_ids`` list casts only those subjects (an empty list casts
    none), so a studio shot need not carry the car and the city.
    """
    if not s.get("use_lora_consistency"):
        return [], [], base_prompt

    lora_paths: list[str] = []
    subject_ids: list[int] = []

    lora_paths.extend(_explicit_loras(s))

    raw_ids = s.get("subject_ids") or []
    if cut is not None and isinstance(cut.get("subject_ids"), list):
        raw_ids = cut["subject_ids"]
    if isinstance(raw_ids, (list, tuple)) and raw_ids:
        from backend.models import Subject
        from backend.services.cast_lock import subjects_to_lock

        subjects = []
        for sid in raw_ids:
            try:
                sub = db.session.get(Subject, int(sid))
            except (TypeError, ValueError):
                sub = None
            if sub is not None:
                subjects.append(sub)
                subject_ids.append(int(sid))
        try:
            from backend.services.cast_lora_selection import select_cast_loras
            subjects = select_cast_loras(subjects).subjects
        except Exception as e:
            # A refusal is raised again, with its message, by the keyframe render.
            log.info("music_video %s: cast LoRA selection: %s", mv.id, e)
        subj_paths, _lock = subjects_to_lock(subjects, include_bible=False)
        lora_paths.extend(subj_paths)

    seen: set[str] = set()
    lora_paths = [p for p in lora_paths if not (p in seen or seen.add(p))]

    if not lora_paths:
        log.info(
            "music_video %s: use_lora_consistency is ON but no trained LoRA "
            "reference was reachable from settings (no loras/lora_paths and no "
            "subject_ids → Subject.lora_path) — keyframe will render off-model.",
            mv.id,
        )
        return [], [], base_prompt

    log.info(
        "music_video %s keyframe: applying %d LoRA(s) %s subject_ids=%s",
        mv.id,
        len(lora_paths),
        [os.path.basename(p) for p in lora_paths],
        subject_ids,
    )
    return lora_paths, subject_ids, (base_prompt or "").strip()


def _keyframe_image_loras(s: dict, cut: dict | None, kf_loras: list, prompt: str) -> tuple[list, str]:
    """The image LoRAs the person picked for this keyframe (the cut's own list,
    else the video's), resolved for the family the still renders on: the
    cast's base when ``kf_loras`` holds cast LoRAs, else the keyframe model's.

    Returns ``([{"path", "strength"}], prompt)``, the prompt with the LoRAs'
    trigger words it lacked. Raises ValueError with a sentence for the person
    when a pick cannot be used; with nothing picked returns ``([], prompt)``."""
    from backend.services import image_lora_choices as choices
    own = (cut or {}).get(choices.IMAGE_LORAS_KEY)
    picks = choices.effective(s, own if isinstance(own, list) else None)
    if not picks or mv_photos.source_photos(s):
        return [], prompt
    if kf_loras:
        family = choices.cast_family(lora_paths=kf_loras)
    else:
        refusal = choices.keyframe_model_refusal(s.get("keyframe_model"))
        if refusal:
            raise ValueError(refusal)
        family = choices.model_lora_family(s.get("keyframe_model"))
    extras, err = choices.resolved(picks, family)
    if err:
        raise ValueError(err)
    return extras, choices.with_trigger_words(prompt, picks, family)


def _image_lora_still_size(mv: MusicVideo, s: dict, kf_loras: list, kf_extras: list) -> dict:
    """``{"width", "height"}`` for a keyframe that goes through the still
    pipeline only because image LoRAs were picked for an Images-page keyframe
    model: the canvas _render_stills_keyframe draws it at without them. Empty
    for every other keyframe, which keeps the size its branch passes."""
    model = stills_keyframe_model(s.get("keyframe_model"))
    if not kf_extras or kf_loras or not model:
        return {}
    from backend.services.image_render_limits import resolve_canvas
    raw = mv.settings_json or {}
    width, height, _ = resolve_canvas(
        int(raw.get("still_width") or DEFAULT_STILL_WIDTH),
        int(raw.get("still_height") or DEFAULT_STILL_HEIGHT),
        model,
    )
    return {"width": width, "height": height}


def _keyframe_loras_and_prompt(mv: MusicVideo, s: dict, base_prompt: str) -> tuple[list[str], str]:
    """Compat wrapper: paths + raw scene prompt (lock applied in render_character_still)."""
    paths, _sids, prompt = _keyframe_cast_context(mv, s, base_prompt)
    return paths, prompt


def _zimage_keyframes(s: dict) -> bool:
    """Z-Image Turbo was picked for the stills: they render through the offline
    pipeline the Images page uses (render_character_still with no cast), with its
    own step defaults, LoRA or not."""
    return (s.get("keyframe_model") or "").strip().lower() in ("zimage-turbo", "zimage", "z-image-turbo")


def _render_stills_keyframe(mv: MusicVideo, s: dict, prompt: str, *, output_path: str, seed: int) -> str:
    """Render one keyframe without a cast on a keyframe model declared
    ``"renders": "stills"`` (music_video_service.KEYFRAME_MODELS), the way the
    Images page renders that model through ComfyUI: steps and guidance from its
    registry row, the video's still size held to the model's canvas limits, and
    the model's own negative. A keyframe_steps set on the video wins. Size and
    steps are read from the video's own settings so the storyboard batch, the
    single-cut redo and the clip render agree. Runs inside the caller's
    gpu_session; returns the image path."""
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    from backend.services.image_render_limits import resolve_canvas
    from backend.services.stills_defaults import resolve_stills_defaults

    model = stills_keyframe_model(s.get("keyframe_model"))
    if not model:
        raise ValueError(f"keyframe model {s.get('keyframe_model')!r} does not render as an Images page still")
    raw = mv.settings_json or {}
    typed_steps = raw.get("keyframe_steps") or None
    width, height, _ = resolve_canvas(
        int(raw.get("still_width") or DEFAULT_STILL_WIDTH),
        int(raw.get("still_height") or DEFAULT_STILL_HEIGHT),
        model,
    )
    sampling = resolve_stills_defaults(
        model, width=width, height=height, steps=typed_steps, steps_explicit=typed_steps is not None,
    )
    return ComfyUIImageGenerator().generate_image(
        prompt=prompt,
        output_path=output_path,
        width=width,
        height=height,
        seed=seed,
        steps=sampling["steps"],
        steps_explicit=typed_steps is not None,
        cfg=sampling["guidance"],
        model=model,
    )


def _keyframe_vram_mb(s: dict, ceiling_mb: int) -> int:
    """VRAM a storyboard session books for the chosen keyframe model: its
    registry price on this card at the still canvas, at most ``ceiling_mb``
    (also what a model without a price is booked at)."""
    if mv_photos.source_photos(s):
        return mv_photos.vram_mb(s)
    from backend.services.image_render_limits import still_vram_mb
    price = still_vram_mb(
        s.get("keyframe_model"),
        default=ceiling_mb,
        width=s.get("still_width", 1024),
        height=s.get("still_height", 576),
    )
    return min(price, ceiling_mb)


def _keyframe_lora_strength(s: dict) -> float:
    """Model-aware default keyframe LoRA strength, shared by the clip path AND both
    storyboard endpoints so review thumbnails match the final render. Delegates to the shared
    cast_lock.resolve_lora_strength (one source of truth across all video features); operator
    override in settings wins.

    ``from-lora`` / ``auto`` resolve strength from the first cast LoRA's family
    (Z-Image ~0.9, SDXL ~0.25), not from the UI label alone.
    """
    from backend.services.cast_lock import resolve_lora_strength

    model = (s.get("keyframe_model") or "").strip().lower()
    if model in ("", "from-lora", "auto", "from_lora"):
        model = "zimage-turbo"
        try:
            paths = _explicit_loras(s)
            sids = s.get("subject_ids") or []
            if sids and not paths:
                from backend.models import Subject
                for sid in sids:
                    sub = db.session.get(Subject, int(sid))
                    if sub and sub.lora_path:
                        paths.append(sub.lora_path)
                        break
            if paths:
                from backend.services.media_model_registry import resolve_inference_for_loras
                route = resolve_inference_for_loras(paths[:1])
                model = (
                    route.get("offline_model_key")
                    or route.get("comfy_model_tag")
                    or route.get("family")
                    or "zimage-turbo"
                )
        except Exception:
            pass
    return resolve_lora_strength(model, s.get("keyframe_lora_strength"))


@contextmanager
def _mv_run(mv_id: int, *, expected_stage: str, next_agent: str | None):
    """Stage guard + auto-advance, mirroring production_swarm_tasks._agent_run.

    No-ops if the row isn't at expected_stage (idempotent re-dispatch). On any
    exception, fail the stage and ABSORB (Celery's default retry would otherwise
    loop). On clean exit, atomically advance and tail-call next_agent.
    """
    mv = db.session.get(MusicVideo, mv_id)
    if not mv or mv.current_stage != expected_stage:
        yield None
        return
    try:
        yield mv
    except Exception as e:  # noqa: BLE001
        log.exception("music_video stage '%s' failed for %s", expected_stage, mv_id)
        MusicVideoService(db.session).fail_stage(mv_id, stage=expected_stage, error=str(e), kind=_render_kind(e))
    else:
        advanced = MusicVideoService(db.session).advance_if_predecessor(
            mv_id, expected_predecessor=expected_stage
        )
        if advanced and next_agent:
            from backend.celery_app import celery
            celery.send_task(f"music_video.run_{next_agent}", args=[mv_id])


# --- Progress detail (read by music_video_progress.compute_progress) ---------

def _set_progress(mv_id: int, stage: str, **fields) -> None:
    """Record the step a stage is on in settings_json["progress"].

    Commits what the session holds first, then re-reads settings_json so a
    write made elsewhere (the API, another step) is merged, not overwritten.
    Display-only: never raises into the pipeline.
    """
    from datetime import datetime
    try:
        db.session.commit()
        mv = db.session.get(MusicVideo, mv_id)
        if mv is None:
            return
        db.session.refresh(mv, ["settings_json"])
        s = dict(mv.settings_json or {})
        s["progress"] = {"stage": stage, "updated_at": datetime.now().isoformat(timespec="seconds"), **fields}
        mv.settings_json = s
        db.session.commit()
    except Exception as e:  # noqa: BLE001
        log.debug("music_video %s: progress write skipped: %s", mv_id, e)
        try:
            db.session.rollback()
        except Exception:  # noqa: BLE001
            pass


class _StageProcess:
    """A unified-progress job for a whole stage (mv_<id>_analyze / _assemble), so
    the Jobs rail and the page both see the step, plus the settings_json mirror
    a different process (the API) can read. Never raises."""

    def __init__(self, mv, stage: str, suffix: str, title: str, steps):
        self.mv_id = mv.id
        self.stage = stage
        self.steps = steps
        self.process_id = f"mv_{mv.id}_{suffix}"
        self._progress = None
        try:
            from backend.utils.unified_progress_system import get_unified_progress, ProcessType
            self._progress = get_unified_progress()
            self._progress.create_process(
                ProcessType.VIDEO_RENDER, f"Music video «{mv.name}»: {title}",
                process_id=self.process_id,
                additional_data={"music_video_id": mv.id, "kind": f"music_video_{suffix}"},
            )
        except Exception as e:  # noqa: BLE001
            log.debug("music_video %s: %s progress job unavailable: %s", mv.id, suffix, e)
            self._progress = None

    def step(self, key: str, pct: float = 0.0, message: str | None = None) -> None:
        from backend.services.music_video_progress import _steps_pct, _step_label
        label = message or _step_label(self.steps, key) or key
        _set_progress(self.mv_id, self.stage, step=key, pct=pct, message=label)
        if self._progress is not None:
            try:
                self._progress.update_process(
                    self.process_id, int(_steps_pct(self.steps, key, pct)), label,
                )
            except Exception:  # noqa: BLE001
                pass

    def done(self, message: str) -> None:
        if self._progress is not None:
            try:
                self._progress.complete_process(self.process_id, message)
            except Exception:  # noqa: BLE001
                pass

    def error(self, message: str) -> None:
        if self._progress is not None:
            try:
                self._progress.error_process(self.process_id, message)
            except Exception:  # noqa: BLE001
                pass


# --- Stage: analyzing --------------------------------------------------------

def _music_pacing_enabled() -> bool:
    """Cuts are planned on the song's bar grid, paced by its loudness, with
    sections found from the music (compute_bar_cut_plan). On by default;
    GUAARDVARK_MV_MUSIC_PACING=0 (or false/no/off) falls back to the
    energy-quarter planner (compute_cut_plan), which splits the song into four
    equal-time sections."""
    return os.environ.get("GUAARDVARK_MV_MUSIC_PACING", "").strip().lower() not in ("0", "false", "no", "off")


def run_analyzer(mv_id: int):
    """Analyze the song → energy-aware cut plan → seed the per-clip cursor.

    next_agent=None: on success we advance analyzing → awaiting_approval, which is
    the USER COST GATE. Generation is dispatched only after the user approves
    (see music_video_api approve), never automatically.
    """
    with _mv_run(mv_id, expected_stage="analyzing", next_agent=None) as mv:
        if mv is None:
            return
        from backend.services.music_video_progress import ANALYZE_STEPS
        stage_job = _StageProcess(mv, "analyzing", "analyze", "analyzing the song", ANALYZE_STEPS)
        try:
            _analyze(mv_id, mv, stage_job)
        except Exception as e:
            stage_job.error(f"Analysis failed: {e}")
            raise
        stage_job.done("Plan ready for your approval")


def _singer_slot_s(s: dict) -> float:
    """Longest cut the video's singer model covers in one pass."""
    from backend.services import music_video_performance as perf
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    entry = VIDEO_MODEL_REGISTRY.get(s.get("performance_model") or perf.PERFORMANCE_MODEL) or {}
    return perf.max_slot_s(max_frames=_singer_max_frames(s, entry), fps=int(entry.get("native_fps") or 16),
                           preroll_s=float(s.get("performance_preroll_s") or 0.5))


def _singer_max_frames(s: dict, entry: dict) -> int:
    """Most frames one singing cut may ask for: one pass of the singer model,
    or the continuous take its registry row declares when the video sings
    long takes (``performance_long_takes``)."""
    single = int(entry.get("max_frames") or 81)
    spec = entry.get("long_take") or {}
    if s.get("performance_long_takes") and spec.get("extend"):
        return max(single, int(spec.get("max_frames") or single))
    return single


def _mark_singing_cuts(mv: MusicVideo, s: dict, song: str, plan: list, stage_job,
                       structure: dict | None = None) -> dict | None:
    """Separate the vocal (cached per song file), find where it is sung and
    mark that share of the cuts as singing cuts. None when the singer model is
    not installed: the video then renders every cut as before, and says so.

    A cut too long to sing whole is first split on the song's bar grid
    (``structure``'s downbeats and beats) wherever a part of it is sung, so
    slow intros with long cuts can sing too."""
    from backend.services import music_video_performance as perf
    from backend.services.gpu_resource_policy import gpu_session
    from backend.services.job_types import JobKind
    from backend.services.video_model_registry import is_plan_installed

    model = s.get("performance_model") or perf.PERFORMANCE_MODEL
    if not is_plan_installed(model):
        log.warning("music_video %s: Singer on camera is on but %s is not installed; "
                    "rendering every cut as image-to-video", mv.id, model)
        return None
    stage_job.step("stems")
    with gpu_session(JobKind.VIDEO_RENDER, f"mv_{mv.id}_stems", evict_ollama=True, free_comfyui=True,
                     vram_estimate_mb=3000, cross_process=True, slot_id=f"video_render:mv_{mv.id}_stems",
                     lease_seconds=900):
        stem = perf.ensure_vocal_stem(mv.id, song, mv.settings_json or {})
    spans = perf.vocal_activity(perf.read_mono(stem["path"]))
    longest = _singer_slot_s(s)
    from backend.services.music_video_service import MIN_BAR_CUT_S
    structure = structure or {}
    plan, parents = perf.split_sung_cuts(plan, spans, downbeat_times=structure.get("downbeat_times"),
                                         beat_times=structure.get("beat_times"), max_slot=longest,
                                         min_cut_s=MIN_BAR_CUT_S)
    marked = perf.mark_performance_cuts(plan, spans, share=s.get("performance_share"), max_slot=longest)
    marked, parents = perf.rejoin_unsung_parts(marked, parents, spans)
    if len(parents) != len(set(parents)):
        log.info("music_video %s: split long sung cuts %s for the singer", mv.id,
                 sorted({p for p in parents if parents.count(p) > 1}))
    indices = perf.performance_cut_indices(marked)
    log.info("music_video %s: vocal separated in %ss, %d sung spans, singing cuts %s",
             mv.id, stem.get("seconds"), len(spans), indices)
    note = perf.director_note(indices, perf.voiced_visual_indices(marked))
    # The words and when they are sung, so shots can follow the lyrics.
    sung = None
    try:
        from backend.services import music_video_lyrics as mv_lyrics
        stage_job.step("stems", message="Listening to the words")
        sung = mv_lyrics.transcribe(stem["path"], spans)
        # Lyrics the person pasted are the words; what was heard times them.
        sung = mv_lyrics.with_lyrics(sung, s.get("lyrics"))
        if sung and sung["words"]:
            marked = mv_lyrics.with_sung_words(marked, sung["words"])
            note = f"{note}\n{mv_lyrics.NOTE}" if note else mv_lyrics.NOTE
            log.info("music_video %s: %d sung words heard with %s", mv.id, len(sung["words"]), sung["model"])
    except Exception:  # noqa: BLE001 - the words are a help; the video is made without them
        log.warning("music_video %s: the sung words could not be transcribed", mv.id, exc_info=True)
        sung = None
    return {"plan": marked, "stem": stem, "spans": spans, "sung": sung, "note": note}


def _song_grid(song: str) -> dict:
    """The song's beats and bar starts, read by the analyzer the planner uses."""
    from backend.services.plugin_bridge import ensure_plugins_for_stage
    ensure_plugins_for_stage("music-video", "analyzing")
    resp = requests.post(
        f"{PLUGIN_URL}/analyze",
        json={"audio_path": song, "section_count": None if _music_pacing_enabled() else 4},
        timeout=120,
    )
    _raise_plugin_refusal(resp, "read the song")
    return resp.json()


def split_sung_cuts_of(mv: MusicVideo, grid: dict | None = None, share=None) -> dict:
    """Split a saved video's long sung cuts so their sung parts can sing.

    For a video made with Singer on camera whose plan has cuts too long for
    the singer. Each such cut that is partly sung becomes bar-aligned parts
    (music_video_performance.split_sung_cuts); the parts take singing under the
    video's share, the others stay visual with the cut's own prompt, and a
    part that sings gets the singer's framing in the cut's setting. Every
    other cut is kept as it is (prompt, kind, render, input hash), only
    renumbered, so approving renders just the new parts. Locked cuts are not
    split, nor are cuts a person already made to sing. ``share`` overrides the
    video's singing share for this split. Changes ``mv.cut_plan`` and
    ``mv.clips`` (not committed) and returns {"split": [old indices], "cuts":
    [new indices], "singing": [new indices that sing]}."""
    import copy
    import shutil
    from backend.services import music_video_performance as perf
    from backend.services.music_video_service import MIN_BAR_CUT_S

    s = _settings(mv)
    spans = s.get("vocal_spans") or []
    plan = copy.deepcopy(mv.cut_plan or [])
    by_index = {c.get("index"): c for c in copy.deepcopy(mv.clips or [])}
    if grid is None:
        song = _resolve_song_path(mv)
        if not song:
            raise RuntimeError("song file not found on disk")
        grid = _song_grid(song)
    longest = _singer_slot_s(s)
    # A cut a person locked or made to sing stays as they left it.
    held = {i for i, c in by_index.items() if c.get("locked") or c.get("kind") == perf.PERFORMANCE_KIND}
    new_plan, parents = perf.split_sung_cuts(
        plan, spans, downbeat_times=grid.get("downbeat_times"), beat_times=grid.get("beat_times"),
        max_slot=longest, min_cut_s=MIN_BAR_CUT_S, skip=held)
    split = {p for p in parents if parents.count(p) > 1}
    keep = {n: by_index.get(p, {}).get("kind") for n, p in enumerate(parents) if p not in split}
    marked = perf.mark_performance_cuts(new_plan, spans, share=share or s.get("performance_share"),
                                        max_slot=longest, keep=keep)
    marked, parents = perf.rejoin_unsung_parts(marked, parents, spans)
    split = sorted({p for p in parents if parents.count(p) > 1})
    if not split:
        return {"split": [], "cuts": [], "singing": []}
    clips, new_cuts = [], []
    for n, (cut, p) in enumerate(zip(marked, parents)):
        old = by_index.get(p) or {}
        if p not in split:
            clip = copy.deepcopy(old)
            clip["index"] = n
            # A storyboard is written as storyboard_<index>.png, so a cut that
            # moved would have its file overwritten by the cut now at its old
            # number. A copy with the same size and time keeps its input hash.
            sb = clip.get("storyboard_path")
            if sb and n != p and os.path.basename(sb) == f"storyboard_{p}.png" and os.path.exists(sb):
                moved = os.path.join(os.path.dirname(sb), f"storyboard_{p}_now_{n}.png")
                shutil.copy2(sb, moved)
                clip["storyboard_path"] = moved
            clips.append(clip)
            continue
        new_cuts.append(n)
        last_part = n + 1 == len(parents) or parents[n + 1] != p
        prompt = old.get("prompt") or mv.style_prompt or ""
        clip = {
            "index": n,
            "start": cut["start_s"],
            "end": cut["end_s"],
            "clip_path": None,
            "status": "pending",
            "prompt": perf.singing_prompt_from(prompt) if cut.get("kind") == perf.PERFORMANCE_KIND else prompt,
            "duration_seconds": None,
            "transition_to_next": old.get("transition_to_next") if last_part else "hard-cut",
            "filter_preset": old.get("filter_preset"),
            "vocal_coverage": cut["vocal_coverage"],
        }
        if cut.get("kind"):
            clip["kind"] = cut["kind"]
        if "subject_ids" in old:
            clip["subject_ids"] = old["subject_ids"]
        clips.append(clip)
    mv.cut_plan = marked
    mv.clips = clips
    singing = [n for n in new_cuts if marked[n].get("kind") == perf.PERFORMANCE_KIND]
    log.info("music_video %s: split sung cuts %s into %s (singing %s)", mv.id, split, new_cuts, singing)
    return {"split": split, "cuts": new_cuts, "singing": singing}


def _analyze(mv_id: int, mv: MusicVideo, stage_job: "_StageProcess"):
    """run_analyzer's body (inside the stage guard), reporting each step."""
    from backend.services.plugin_bridge import ensure_plugins_for_stage
    stage_job.step("audio")
    ensure_plugins_for_stage("music-video", "analyzing")
    song = _resolve_song_path(mv)
    if not song:
        raise RuntimeError("song file not found on disk")

    music_pacing = _music_pacing_enabled()
    stage_job.step("beats")
    resp = requests.post(
        f"{PLUGIN_URL}/analyze",
        # None reads the song (bar grid, loudness per bar, sections where the music changes)
        json={"audio_path": song, "section_count": None if music_pacing else 4},
        timeout=120,
    )
    _raise_plugin_refusal(resp, "read the song")
    structure = resp.json()

    # Cap cut length at what a forward clip can fill (clip native length ×
    # the per-video stretch budget) so no slot needs a reverse to cover it.
    stage_job.step("cuts")
    s = _settings(mv)
    # Both bounds scale with Clip Stretch so the setting lengthens clips (energy still varies
    # pacing within the band). max_cut_s also remains the forward-clip ceiling for _split_long_cuts.
    min_cut_s, max_cut_s = _cut_length_bounds(s)
    plan = compute_cut_plan(
        structure["beat_times"], structure["sections"], structure["duration_seconds"],
        max_cut_s=max_cut_s, min_cut_s=min_cut_s,
    )
    if not plan:
        raise RuntimeError("cut planner produced no cuts")

    # Bias the cut planner for slow/dreamlike treatments (user's "slow motion" intent and the treatment's "Motion is Slow").
    # This produces fewer, longer cuts so the edit feels dreamy rather than frantic, even if the raw audio energy is high.
    # The max_stretch setting (slowdown) is already used for max_cut_s, but we also dampen energy effect here.
    slow_pace = False
    treatment_text = (s.get("user_treatment") or s.get("director_treatment") or mv.style_prompt or "").lower()
    if any(kw in treatment_text for kw in ["slow", "dreamlike", "gliding", "drifting", "ethereal", "motion is slow", "slow and dreamlike"]):
        slow_pace = True

    if music_pacing and structure.get("downbeat_times"):
        plan = compute_bar_cut_plan(
            structure["downbeat_times"], structure.get("bar_energy") or [],
            structure["sections"], structure["duration_seconds"],
            beat_times=structure["beat_times"], max_cut_s=max_cut_s, slow_pace=slow_pace,
        )
    elif slow_pace:
        # Recompute plan with energy dampened so even "high energy" sections get longer cuts.
        # This respects the artistic intent from the treatment ("Motion is Slow", dreamlike) over the raw librosa energy.
        # Combined with high max_stretch (slow motion setting), this produces the desired long, stretched, atmospheric shots
        # instead of many short frantic ones.
        plan = compute_cut_plan(
            structure["beat_times"], structure["sections"], structure["duration_seconds"],
            max_cut_s=max_cut_s, min_cut_s=min_cut_s,
            slow_pace=True,
        )

    # A video made from a template keeps the template's cut timing on the
    # template's own song; on another song the cuts are this song's.
    pending_template = s.get(PENDING_TEMPLATE_KEY) if isinstance(s.get(PENDING_TEMPLATE_KEY), dict) else None
    if pending_template:
        try:
            plan = template_plan(pending_template.get("cuts"), structure["duration_seconds"],
                                 structure.get("beat_times")) or plan
        except (TypeError, ValueError):
            # Cuts that cannot be read as timing leave the song its own cuts and the Director its work.
            log.warning("music_video %s: the template's cuts could not be read; planning without them", mv_id)
            pending_template = None

    # A video from a photo: have the vision model say who is in it, once, so
    # the Director and the singer prompt name them correctly.
    photo_record = None
    if mv_photos.source_photos(s) and not s.get("photo_person"):
        stage_job.step("audio", message="Looking at the photo")
        photo_record = mv_photos.describe(mv_photos.source_photos(s)[0])
        s["photo_person"] = photo_record["person"]
        s["photo_description"] = photo_record["description"]
        s.setdefault("singer_pronoun", photo_record["pronoun"])

    # Singer on camera: separate the lead vocal and mark the cuts it sings.
    perf_record = _mark_singing_cuts(mv, s, song, plan, stage_job, structure) if s.get("performance_enabled") else None
    if perf_record:
        plan = perf_record["plan"]

    # Director: now generates an actual VISUAL STORYLINE (narrative arc mapped to
    # the song sections + energy) first, then distinct per-cut prompts that advance
    # that storyline. This prevents the "every cut is just the global style repeated"
    # problem. Still degrades gracefully to the old behavior on any LLM failure.
    shot_plans = {}
    locked_cuts: set = set()
    template_cuts = map_template_cuts(plan, pending_template.get("cuts")) if pending_template else []
    if any(template_cuts):
        # The template's prompts are the shots; no chat model writes any.
        stage_job.step("director", message="Laying the template over the song")
        # A look changed on the form replaces the template's own at the end of each prompt.
        template_style = pending_template.get("style_prompt")
        prompts = template_prompts_in_style(
            [(t or {}).get("prompt") or "" for t in template_cuts],
            template_style if isinstance(template_style, str) else None, mv.style_prompt)
        if not template_is_one_to_one(plan, pending_template.get("cuts")):
            # Laid over another song a prompt serves several cuts; each repeat keeps its shot and takes a cue of its own.
            from backend.services.music_video_director import _ensure_distinct_and_energy_aware
            prompts = _ensure_distinct_and_energy_aware(
                prompts, plan, mv.style_prompt, max_stretch=float(s.get("max_stretch", 2.0)),
                keep_text=True) or prompts
        shot_plans = {i: {k: t[k] for k in ("subject", "location", "face") if k in t}
                      for i, t in enumerate(template_cuts) if t}
        # A locked template cut locks the first cut it lands on, not every cut that shares its prompt.
        locked_cuts, taken = set(), set()
        for i, t in enumerate(template_cuts):
            if t and t.get("locked") and id(t) not in taken:
                taken.add(id(t))
                locked_cuts.add(i)
        ss = dict(mv.settings_json or {})
        from backend.services.music_video_director import clean_continuity_sheet
        sheet = clean_continuity_sheet(pending_template.get("continuity"))
        if sheet:
            ss["continuity"] = sheet
        else:
            ss.pop("continuity", None)
        mv.settings_json = ss
    elif s.get("director_enabled", True):
        stage_job.step("director")
        from backend.services.music_video_director import DIRECTOR_MODEL, _is_embedding_model
        director_model = s.get("director_model") or DIRECTOR_MODEL
        if _is_embedding_model(director_model):
            logging.getLogger(__name__).warning("overriding bad director_model=%s (embedding model cannot chat) -> %s", director_model, DIRECTOR_MODEL)
            director_model = DIRECTOR_MODEL
        # When a trained character is cast, identity (trigger + bible) is injected
        # into every keyframe by _keyframe_loras_and_prompt. Tell the Director NOT to
        # describe the hero's appearance — otherwise it free-styles hair/face per cut
        # and fights the lock (the "hair length drifts every scene" failure).
        _dir_guidance = s.get("director_guidance")
        if s.get("use_lora_consistency") and (s.get("subject_ids") or s.get("loras") or s.get("lora_paths")):
            _lock_note = ("A trained character is locked into every shot by a separate identity "
                          "system. Do NOT describe the main character's face, hair, skin, eyes, or "
                          "build — only their pose, action, wardrobe, framing, camera, lighting, and "
                          "setting. Refer to them only as 'the figure' or 'she/he' if needed.")
            _dir_guidance = f"{_dir_guidance}\n{_lock_note}" if _dir_guidance else _lock_note
        # Unified Director (SONG_CUTPLAN). `plan` (the cut plan) shadows the imported
        # function name, so alias it. creativity=None ⇒ engine-default sampling: this is a
        # BYTE-IDENTICAL migration of the fragile MV path (still temp 0.7/0.65). We can flip
        # MV to the CREATIVE profile later as a separate, tested change.
        from backend.services.director_service import plan as director_plan, DirectorBrief, DirectorMode
        _lyrics_note = _song_lyrics_guidance(mv)
        if _lyrics_note:
            _dir_guidance = f"{_dir_guidance}\n{_lyrics_note}" if _dir_guidance else _lyrics_note
        if perf_record and perf_record.get("note"):
            _dir_guidance = f"{_dir_guidance}\n{perf_record['note']}" if _dir_guidance else perf_record["note"]
        _photo_note = mv_photos.director_note(s)
        if _photo_note:
            _dir_guidance = f"{_dir_guidance}\n{_photo_note}" if _dir_guidance else _photo_note
        _res = director_plan(DirectorBrief(
            mode=DirectorMode.SONG_CUTPLAN,
            style=mv.style_prompt,
            cut_plan=plan,
            creativity=None,
            model=director_model,
            planning_mode=s.get("planning_mode", "narrative"),
            extra_guidance=_dir_guidance,
            user_treatment=s.get("user_treatment") or s.get("director_treatment"),
            max_stretch=float(s.get("max_stretch", 2.0)),
            fill_method=s.get("fill_method"),
        ))
        # Use the engine's native dict so every downstream read below is unchanged.
        result = _res.raw if _res.raw is not None else {"prompts": [], "treatment": _res.treatment}
        # P0 guard application (story-arc plan): ensure the prompts we store for
        # storyboards + i2v are distinct + energy-aware even on marginal LLM output.
        # Also the natural place to (in future) pass stretch context for duration suggestions.
        raw_prompts = result.get("prompts") or []
        guarded = raw_prompts
        try:
            from backend.services.music_video_director import _ensure_distinct_and_energy_aware
            guarded = _ensure_distinct_and_energy_aware(
                raw_prompts, plan, mv.style_prompt,
                max_stretch=float(s.get("max_stretch", 2.0)),
            )
        except Exception:  # noqa: BLE001 — guard is best-effort
            pass
        if guarded:
            result["prompts"] = guarded  # feed the guarded list downstream

        # If a rich user-provided treatment was supplied, we can also store the
        # raw treatment the Director produced/refined so the UI can show the
        # final version the agent settled on.
        if result.get("treatment"):
            s = dict(mv.settings_json or {})
            s["director_treatment"] = result.get("treatment")
            mv.settings_json = s
        prompts = result["prompts"]
        treatment = result.get("treatment")
        shot_plans = {s.get("index"): s for s in (result.get("shots") or []) if isinstance(s, dict)}
        if treatment:
            s = dict(mv.settings_json or {})
            s["director_treatment"] = treatment
            mv.settings_json = s
        # Store any director diagnostics (fallback reason, raw head, etc.) so _mv_dict
        # can surface them in the UI for the "why are my prompts not unique?" case.
        if result.get("director_diagnostics"):
            ss = dict(mv.settings_json or {})
            ss["director_diagnostics"] = result.get("director_diagnostics")
            mv.settings_json = ss
        # The subjects and places the Director fixed for the whole video.
        ss = dict(mv.settings_json or {})
        if result.get("continuity"):
            ss["continuity"] = result["continuity"]
        else:
            ss.pop("continuity", None)
        mv.settings_json = ss
    else:
        prompts = [mv.style_prompt] * len(plan)

    stage_job.step("save")
    # Enrich clips with Director's editing decisions (duration, transition, filter)
    # so the final Shotcut assembly can use real cinematic editing instead of hard-coded hard-cuts.
    mv.song_path = song  # cache the resolved path for later stages
    stored = dict(mv.settings_json or {})
    stored["song_analysis"] = {
        "tempo_bpm": round(float(structure.get("tempo_bpm") or 0.0), 1),
        "beat_count": len(structure.get("beat_times") or []),
        "bar_count": len(structure.get("downbeat_times") or []),
        "beats_per_bar": structure.get("beats_per_bar"),
        "duration_seconds": structure.get("duration_seconds"),
        "sections": structure.get("sections") or [],
        "pacing": "bars" if music_pacing and structure.get("downbeat_times") else "energy_quarters",
    }
    if photo_record:
        stored["photo_person"] = photo_record["person"]
        stored["photo_description"] = photo_record["description"]
        stored.setdefault("singer_pronoun", photo_record["pronoun"])
    if perf_record:
        stored["vocal_stem"] = perf_record["stem"]
        stored["vocal_spans"] = perf_record["spans"]
        if perf_record.get("sung"):
            stored["sung_words"] = perf_record["sung"]
    stored.pop(PENDING_TEMPLATE_KEY, None)
    mv.settings_json = stored
    mv.cut_plan = plan
    mv.clips = []
    for c in plan:
        idx = c["index"]
        sp = shot_plans.get(idx, {})
        # The flat `prompts` list is what the Director settled on per cut: the shot
        # plan's text with the global style appended, made distinct by
        # _ensure_distinct_and_energy_aware and carrying the arc context. The shot
        # plan's raw LLM prompt is only a fallback for a cut that list does not cover.
        shot_prompt = prompts[idx] if idx < len(prompts) and prompts[idx] else ""
        if not shot_prompt:
            shot_prompt = sp.get("prompt") or mv.style_prompt
            if sp.get("prompt") and mv.style_prompt:
                style_suffix = f", {mv.style_prompt}" if not mv.style_prompt.startswith(",") else mv.style_prompt
                if not shot_prompt.rstrip().endswith(style_suffix.strip()):
                    shot_prompt = f"{shot_prompt.rstrip().rstrip(',')}{style_suffix}"
        clip = {
            "index": idx,
            "start": c["start_s"],
            "end": c["end_s"],
            "clip_path": None,
            "status": "pending",
            "prompt": shot_prompt,
            "duration_seconds": sp.get("duration_seconds"),
            "transition_to_next": sp.get("transition_to_next"),
            "filter_preset": sp.get("filter_preset"),
        }
        # Who and where the cut shows, as ids of the continuity sheet.
        for key in ("subject", "location", "face"):
            if sp.get(key) or sp.get(key) is False:
                clip[key] = sp[key]
        if "vocal_coverage" in c:
            clip["vocal_coverage"] = c["vocal_coverage"]
        if c.get("kind"):
            clip["kind"] = c["kind"]
        if idx in locked_cuts:
            clip["locked"] = True
        mv.clips.append(clip)
    db.session.commit()
    log.info("music_video %s analyzed: %d cuts over %.1fs (director=%s, has_treatment=%s)",
             mv_id, len(plan), structure["duration_seconds"], s.get("director_enabled", True),
             bool(mv.settings_json.get("director_treatment") if isinstance(mv.settings_json, dict) else False))


# --- Stage: generating (self-re-dispatching, one clip per invocation) --------

def run_clip_generator(mv_id: int):
    """Generate ONE pending clip, then tail-call self. When none remain, advance
    generating → assembling and dispatch the assembler.

    Idempotent/crash-safe: a clip counts as done only if status=='done' AND its
    file exists on disk (a half-written file from a crash re-generates)."""
    mv = db.session.get(MusicVideo, mv_id)
    if not mv or mv.current_stage != "generating":
        return

    if (mv.status or "").startswith("cancelled"):
        log.info(f"Music video {mv_id} is cancelled; stopping clip generation")
        return

    clips = list(mv.clips or [])
    raw_settings = mv.settings_json or {}
    # A done clip whose prompt/seed/settings changed since it was rendered
    # (revise, restore, per-cut edit) is rendered again; the rest are kept.
    pending = [c for c in clips if clip_needs_render(c, raw_settings, mv.style_prompt)]
    # A video from photos draws its missing keyframes first, a batch at a
    # time, so the edit model loads once instead of before every clip.
    if pending and mv_photos.source_photos(raw_settings):
        from backend.celery_app import celery as _celery
        from backend.services.job_operation_gate import GpuBusyError as _GpuBusy
        try:
            if _photo_keyframe_batch(mv, pending):
                _celery.send_task("music_video.run_clip_generator", args=[mv_id], countdown=GPU_COOLDOWN_RETRY_S)
                return
        except (_GpuBusy, PluginUnavailable) as e:
            log.info("music_video %s photo keyframes deferred (transient): %s", mv_id, e)
            _celery.send_task("music_video.run_clip_generator", args=[mv_id], countdown=GPU_COOLDOWN_RETRY_S)
            return
        except Exception as e:  # noqa: BLE001
            log.exception("music_video %s photo keyframes failed", mv_id)
            MusicVideoService(db.session).fail_stage(mv_id, stage="generating", error=str(e), kind=_render_kind(e))
            return
    # Singing cuts first, then the rest, so each 14B model family loads once
    # per video rather than at every change of kind.
    target = (next((c for c in pending if _is_singing_cut(c, raw_settings)), None)
              or next(iter(pending), None))

    if target is None:
        # A cut a quality check held waits for a person: the video is not
        # assembled until each one is approved or re-rendered (the cut API).
        held = held_cuts(clips)
        if held:
            log.info("music_video %s: all cuts rendered, %d held for review (cuts %s); "
                     "not assembling until a person approves or re-renders them",
                     mv_id, len(held), [c.get("index") for c in held])
            return
        # All clips done → advance + dispatch assembler (atomic; race-safe).
        svc = MusicVideoService(db.session)
        if svc.advance_if_predecessor(mv_id, expected_predecessor="generating"):
            from backend.celery_app import celery
            celery.send_task("music_video.run_assembler", args=[mv_id])
        return

    from backend.celery_app import celery
    from backend.services.job_operation_gate import GpuBusyError
    try:
        from backend.services.plugin_bridge import ensure_plugins_for_stage
        ensure_plugins_for_stage("music-video", "generating")
        _generate_one_clip(mv, target)
    except (GpuBusyError, PluginUnavailable) as e:
        # TRANSIENT — the GPU gate is cooling down / busy, or the plugin is still
        # coming up. Re-dispatch this same clip after the cooldown clears, but
        # only for so long: a disabled plugin or a model that never fits would
        # otherwise re-dispatch every 12 s forever.
        since = float(target.get("deferred_since") or 0) or time.time()
        if time.time() - since > CLIP_DEFER_MAX_S:
            log.error("music_video %s clip %s could not start within %ss: %s",
                      mv_id, target.get("index"), CLIP_DEFER_MAX_S, e)
            MusicVideoService(db.session).fail_stage(
                mv_id, stage="generating",
                error=f"clip {target.get('index')} waited {int(CLIP_DEFER_MAX_S // 60)} min for the GPU/plugin: {e}",
            )
            return
        # Written onto the clips as they are now: the list read above may be
        # minutes old, and writing it back would undo another cut's progress.
        _update_clip(mv, target.get("index"), deferred_since=since)
        log.info("music_video %s clip %s deferred (transient): %s", mv_id, target.get("index"), e)
        celery.send_task("music_video.run_clip_generator", args=[mv_id], countdown=GPU_COOLDOWN_RETRY_S)
        return
    except Exception as e:  # noqa: BLE001
        err = str(e)
        if _interrupted(e):
            # The cancel is committed by the web process while this clip renders.
            db.session.refresh(mv)
            if (mv.status or "").startswith("cancelled"):
                log.info("music_video %s cancelled while clip %s rendered", mv_id, target.get("index"))
                return
            log.warning("music_video %s clip %s interrupted; marking clip failed and continuing",
                        mv_id, target.get("index"))
            _update_clip(mv, target.get("index"), status="failed", error=err)
            celery.send_task("music_video.run_clip_generator", args=[mv_id], countdown=GPU_COOLDOWN_RETRY_S)
            return
        log.exception("music_video %s clip %s generation failed", mv_id, target.get("index"))
        MusicVideoService(db.session).fail_stage(mv_id, stage="generating", error=str(e), kind=_render_kind(e))
        return

    # Continue with the next clip — but AFTER the GPU gate's release cooldown, so
    # the next clip doesn't immediately trip "GPU cooling down". Re-queues at the
    # back, so other work interleaves between clips rather than starving.
    celery.send_task("music_video.run_clip_generator", args=[mv_id], countdown=GPU_COOLDOWN_RETRY_S)


PHOTO_KEYFRAME_BATCH = 8


def _photo_keyframe_batch(mv: MusicVideo, pending: list) -> int:
    """Draw the keyframes of up to PHOTO_KEYFRAME_BATCH pending cuts that have
    none, from the video's photos, in one GPU session; returns how many."""
    from backend.services.gpu_resource_policy import gpu_session
    from backend.services.job_types import JobKind
    from backend.services.plugin_bridge import ensure_plugins_for_stage
    todo = [c for c in pending
            if not (c.get("storyboard_path") and os.path.exists(c["storyboard_path"]))][:PHOTO_KEYFRAME_BATCH]
    if not todo:
        return 0
    ensure_plugins_for_stage("music-video", "generating")
    s = _settings(mv)
    out_dir = _clip_dir(mv.id)
    with gpu_session(JobKind.VIDEO_RENDER, f"mv_{mv.id}_photo_keyframes", evict_ollama=True, free_comfyui=True,
                     vram_estimate_mb=mv_photos.vram_mb(s), require_fit=True, cross_process=True,
                     slot_id=f"video_render:mv_{mv.id}_photo_keyframes", lease_seconds=3600):
        for n, c in enumerate(todo):
            idx = c["index"]
            _set_progress(mv.id, "generating", clip_index=idx, substage="keyframe", clip_started_at=time.time())
            seed = int(c["seed"]) if isinstance(c.get("seed"), int) else 1000 + idx
            drawn = mv_photos.keyframe(
                s, c, c.get("prompt") or mv.style_prompt, str(out_dir / f"storyboard_{idx}.drawing.png"), seed=seed,
                width=s["still_width"], height=s["still_height"],
            )
            _update_clip(mv, idx, storyboard_path=_place_storyboard(mv, idx, drawn), storyboard_variation=None)
            log.info("music_video %s: keyframe %d/%d from the photo (cut %s)", mv.id, n + 1, len(todo), idx)
        _comfyui_free_vram()
    return len(todo)


def _is_singing_cut(clip: dict, settings: dict) -> bool:
    """A cut marked to sing, in a video with Singer on camera on."""
    return clip.get("kind") == "performance" and bool((settings or {}).get("performance_enabled"))


def _update_clip(mv: MusicVideo, idx, **fields) -> None:
    """Set fields on one cut in the clips as stored now, and commit."""
    import copy
    db.session.refresh(mv)
    clips = copy.deepcopy(mv.clips or [])
    for c in clips:
        if c.get("index") == idx:
            c.update(fields)
            break
    mv.clips = clips
    db.session.commit()


def _referenced_clip_paths(mv: MusicVideo) -> set:
    """Every clip file the video or one of its saved versions points at."""
    from backend.models import MusicVideoRevision
    paths = {c.get("clip_path") for c in (mv.clips or []) if c.get("clip_path")}
    for rev in MusicVideoRevision.query.filter_by(music_video_id=mv.id).all():
        for c in ((rev.snapshot or {}).get("clips") or []):
            if c.get("clip_path"):
                paths.add(c["clip_path"])
    return paths


# A conformed cut may run this much short of its slot before it is held. Only
# short counts: the assembler plays at most the slot, so extra footage is
# never seen, while a short cut leaves a gap under the music. Measured
# 2026-12-11 on the 402 conformed cuts of ten music videos on disk: none ran
# short by more than a frame (one video's cuts ran up to 3 frames long).
CONFORM_TOLERANCE_FRAMES = 2
# The assembled video may run this much short of the song before the stage
# fails. The seven finished videos measured the same day (60 s to 180 s) were
# all within 0.01 s of their plan's end.
FINAL_TOLERANCE_S = 0.5


def _conform_flag(final_path, slot_s, fps: float) -> Optional[dict]:
    """A flag when the conformed cut (the file the video is assembled from) is
    missing, unreadable or shorter than its slot; None when it fits."""
    if not final_path or slot_s is None:
        return None
    if not os.path.exists(final_path) or os.path.getsize(final_path) == 0:
        return {"code": "unreadable", "message": "the conformed cut was not written"}
    length = probe_duration(final_path)
    if not length:
        return {"code": "unreadable", "message": "the conformed cut could not be read"}
    if float(slot_s) - float(length) > CONFORM_TOLERANCE_FRAMES / max(1.0, float(fps or 24)):
        return {"code": "wrong_frame_count",
                "message": f"the conformed cut runs {float(length):.2f} s in a {float(slot_s):.2f} s slot"}
    return None


def _cut_quality(s: dict, video_path, req, keyframe_path, final_path=None, slot_s=None) -> tuple:
    """(quality record, review state) for a rendered cut, as a Video Gen clip gets.

    Checks the model's own output (``video_path``, before the fill re-times it),
    against the size and length ``req`` resolved to, and the conformed cut
    (``final_path``) against its slot. The keyframe colour match
    runs when the cut animates a keyframe; the vision review only when the music
    video asks for it (settings ``high_consistency``), since it is a model pass
    per cut. A flag holds the cut for review (video_consistency_metrics
    QUALITY_FLAG_OUTCOME): the video is not assembled until a person approves
    or re-renders it. A check that could not run leaves a record saying so
    (``checked`` False), not an empty one that reads as a pass. Never raises.
    """
    from backend.services.batch_video_generator import BatchVideoGenerator, clip_quality_record
    from backend.services.video_consistency_metrics import review_hold
    try:
        expected = BatchVideoGenerator._expected_output(req)
    except Exception as e:  # noqa: BLE001 — check what can be checked
        log.debug("music-video cut: expected size/length unavailable: %s", e)
        expected = None
    keyframe = str(keyframe_path) if isinstance(keyframe_path, (str, os.PathLike)) else None
    try:
        quality = clip_quality_record(
            str(video_path), expected=expected, keyframe_path=keyframe,
            cinematic=bool(keyframe), vlm_review=bool(s.get("high_consistency")),
            interpolation=getattr(req, "interpolation_multiplier", None),
        )
    except Exception as e:  # noqa: BLE001 — a check must never fail a rendered cut
        log.warning("music-video cut quality check failed for %s: %s", video_path, e)
        quality = {"checked": False, "error": str(e)[:200], "flagged": False, "flag_reasons": [], "flags": []}
    try:
        flag = _conform_flag(final_path, slot_s, s.get("fps"))
    except Exception as e:  # noqa: BLE001
        log.warning("music-video cut: conformed file check failed for %s: %s", final_path, e)
        flag = None
    if flag:
        quality["flags"] = list(quality.get("flags") or []) + [flag]
        quality["flag_reasons"] = list(quality.get("flag_reasons") or []) + [flag["code"]]
        quality["flagged"] = True
    return quality, review_hold(quality)


def _generate_one_clip(mv: MusicVideo, clip: dict):
    """(Optional pre-curated storyboard still) → WAN i2v → fill-to-duration for a single cut.

    If the clip has a "storyboard_path" from the earlier "Generate Storyboards" review
    phase (and it exists), we reuse that reviewed keyframe as the i2v init image instead
    of re-generating a fresh still. This supports the thumbnails-first + individual
    regen workflow.

    GPU work (still or i2v) is wrapped in the JobOperationGate's VIDEO_RENDER slot
    so it serializes against training/other renders on the shared card. The ffmpeg
    fill is CPU-only and runs OUTSIDE the gate (don't hold the GPU for ffmpeg).

    We build the VideoGenerationRequest directly (rather than via the
    Wan22I2VGenerator adapter) because this path threads extra knobs the adapter
    doesn't expose — i2v_width/height, num_inference_steps, interpolation_multiplier.
    Result-path resolution (generate_video returns video_path RELATIVE to
    request.output_dir) is shared with the adapters via resolve_generated_video_path;
    we set output_dir to our own clip dir so the base is known."""
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    from backend.services.comfyui_video_generator import (
        get_video_generator, VideoGenerationRequest, resolve_generated_video_path,
    )
    from backend.services.gpu_resource_policy import gpu_session
    from backend.services.job_types import JobKind

    from backend.utils.unified_progress_system import get_unified_progress, ProcessType

    s = _settings(mv)
    idx = clip["index"]
    clip_count = max(1, len(mv.clips or []))
    process_id = f"mv_{mv.id}_{idx}"
    clip_started = time.time()
    # Hash of the inputs as they are NOW (raw settings, not defaults), recorded on
    # the finished clip so a later edit can tell which clips went stale.
    # A singing cut records the words it was rendered to, so words re-timed
    # later by pasted lyrics show the cut as changed.
    sung_text = None
    if clip.get("kind") == "performance" and ((mv.settings_json or {}).get("sung_words") or {}).get("words"):
        from backend.services.music_video_service import sung_text_for
        sung_text = sung_text_for(clip, mv.settings_json)
        clip = {**clip, "sung_text": sung_text}
    render_hash = clip_input_hash(clip, mv.settings_json or {}, mv.style_prompt)
    # Per-cut seed (set from the plan editor); the historical default otherwise.
    # A seed the person set also fixes the animation; without one the i2v seed
    # stays random, so rendering a cut again gives a new take.
    chosen_seed = int(clip["seed"]) if isinstance(clip.get("seed"), int) else None
    still_seed = chosen_seed if chosen_seed is not None else 1000 + idx
    # A held cut sent back to render is asked for another take: with a set seed
    # the same request would give the same clip, so each re-render moves it on.
    video_seed = chosen_seed + int(clip.get("rerenders") or 0) if chosen_seed is not None else None

    def _substage(name: str) -> None:
        _set_progress(mv.id, "generating", clip_index=idx, substage=name, clip_started_at=clip_started)

    progress = get_unified_progress()
    progress.create_process(
        ProcessType.VIDEO_RENDER,
        f"Music video «{mv.name}» clip {idx + 1}/{clip_count}",
        process_id=process_id,
        additional_data={
            "music_video_id": mv.id,
            "clip_index": idx,
            "kind": "music_video_clip",
        },
    )
    # Per-cut Director prompt (set in run_analyzer); falls back to the global style for
    # rows seeded before the Director existed or when the Director was disabled.
    clip_prompt = clip.get("prompt") or mv.style_prompt
    out_dir = _clip_dir(mv.id)
    still_path = str(out_dir / f"still_{idx}.png")
    final_path = str(out_dir / clip_file_name(idx, render_hash))
    base_slot_s = float(clip["end"]) - float(clip["start"])
    # Planner (Director) can suggest artistic duration for this shot (longer for drama, shorter for punch).
    # This controls only the *generated motion* length for the i2v call (saves VRAM/compute on long dreamy shots).
    # The *filled output clip file* is always produced at exactly the full timeline slot length so that
    # the MLT assembly (source_out + timeline slots) matches the actual media duration on disk. This
    # contract is required for audio sync and to prevent timing drift or underruns in the .mlt.
    # A suggestion the fill cannot stretch to the slot would end on a held
    # frame, so one shorter than slot / max_stretch falls back to the default.
    suggested = clip.get("duration_seconds")
    stretch = max(1.0, float(s.get("max_stretch", 2.0)))
    max_src = base_slot_s * stretch
    if suggested and max(0.5, base_slot_s / stretch) <= float(suggested) <= max_src:
        motion_len_s = float(suggested)
    else:
        # P1: default to a mild stretch target (1.3x) so the final motion after fill
        # feels intentional rather than 1:1 or fully clamped by the i2v engine max.
        ideal = base_slot_s / 1.3
        motion_len_s = max(0.5, min(ideal, max_src, base_slot_s))
    fill_target_s = base_slot_s   # always the full cut slot for the final clip_*.mp4
    out_fps = s["fps"]   # final clip fps (the fill step re-times to this)

    # Engine / model selection. Full model id (wan22-14b-i2v etc.) is now first-class
    # so users can pick via GUI (similar to VideoGeneratorPage). The still (keyframe)
    # is generated first (SDXL path when LoRA consistency is on), then fed to the chosen I2V.
    # Wan 2.2 I2V is preferred for quality when the user has the GPU budget.
    prof = _clip_profile(s)
    i2v_model = prof["model"]
    singing = _is_singing_cut(clip, s) and bool((s.get("vocal_stem") or {}).get("path"))
    if singing:
        i2v_model = s.get("performance_model") or "wan22-s2v-14b"
    # The model's own rate: Wan 2.2 14B is a 16fps model, CogVideoX 7fps, a
    # registry model whatever it declares. Tagging frames at the wrong rate
    # played motion sped-up or slowed against the Video Generator page.
    i2v_fps = prof["fps"]
    native_audio = prof["audio_out"]
    if native_audio:
        # The model renders picture and sound for the whole cut in one pass, so
        # the motion length is the cut itself (capped at its longest clip); the
        # fill step then trims to the slot and keeps the song as the master
        # track. The song slice anchors the clip so its motion lands on the beat.
        motion_len_s = min(base_slot_s, prof["max_frames"] / i2v_fps)
    frames = max(prof["min_frames"], min(prof["max_frames"], int(round(motion_len_s * i2v_fps)) or prof["max_frames"]))
    # Move the slowdown to the nearest one the fill can play frame for frame
    # (fill_clip_to_duration), and render the frames that speed needs.
    cadence = None
    if not native_audio and not singing and s["fill_method"] == "forward":
        # Between the slowdown the longest clip needs and the one the
        # shortest clip leaves room for.
        native_frames = base_slot_s * i2v_fps
        slowest = min(stretch, max(1.0, native_frames / prof["min_frames"]))
        least = max(1.0, native_frames / max(1, prof["max_frames"] - 1))
        wanted = base_slot_s / motion_len_s
        if least > slowest:
            # The slot outruns the longest clip at full stretch and ends on a
            # held frame; take the clean speed nearest the cap.
            least, wanted = 1.0, slowest
        cadence = _cut_cadence(s, i2v_fps, wanted, least, slowest)
    if cadence:
        frames = _cadence_frames(i2v_model, prof, native_frames / cadence["stretch"])

    # If the user has already curated storyboards (via the "thumbnails first" review
    # flow), reuse the reviewed storyboard image as the init for i2v instead of
    # re-generating a fresh still. This honors individual storyboard approvals/regens.
    pregen_storyboard = clip.get("storyboard_path")
    use_pregen_storyboard = bool(pregen_storyboard and os.path.exists(pregen_storyboard))
    if use_pregen_storyboard:
        img = pregen_storyboard
    else:
        img = None  # will be set by still generation below

    # gpu_session = the unified front door: claims the JobOperationGate slot (same
    # fail-fast GpuBusyError + 8s cooldown) and, once we hold it, evicts Ollama so an
    # active chat's resident gemma (~5min keep_alive) can't fight WAN for the 16GB
    # card — the chat engine + training already do this before heavy GPU work; the
    # music-video render previously didn't (documented gap). The mid-session
    # _comfyui_free_vram() below stays explicit (the FLUX→i2v evict is mid-block).
    # vram_estimate_mb makes this keyframe+i2v render visible to the GPU orchestrator's
    # budget so it evicts competing in-process models instead of both fighting for 16GB.
    from backend.services.video_model_registry import admission_vram_mb
    mv_vram_mb = admission_vram_mb(i2v_model, default=14000)
    try:
        with gpu_session(
            JobKind.VIDEO_RENDER,
            f"mv_{mv.id}_{idx}",
            evict_ollama=True,
            free_comfyui=True,
            vram_estimate_mb=mv_vram_mb,
            require_fit=True,
            cross_process=True,
            slot_id=f"video_render:mv_{mv.id}_{idx}",
            lease_seconds=3600,
        ):
            if not use_pregen_storyboard:
                _substage("keyframe")
                progress.update_process(
                    process_id, 5,
                    f"Clip {idx + 1}/{clip_count}: generating keyframe still…",
                )
                kf_steps = s.get("keyframe_steps") or 45
                kf_loras, kf_sids, kf_prompt = _keyframe_cast_context(mv, s, clip_prompt, cut=clip)
                kf_prompt = perf_keyframe_prompt(kf_prompt, clip, s)
                kf_lora_strength = _keyframe_lora_strength(s)
                kf_extras, kf_prompt = _keyframe_image_loras(s, clip, kf_loras, kf_prompt)
                if mv_photos.source_photos(s):
                    img = mv_photos.keyframe(
                        s, clip, clip_prompt, still_path, seed=still_seed,
                        width=s["still_width"], height=s["still_height"],
                    )
                elif kf_loras or kf_extras or _zimage_keyframes(s):
                    from backend.services.character_still_pipeline import render_character_still
                    still = render_character_still(
                        kf_prompt,
                        subject_ids=kf_sids or None,
                        lora_paths=kf_loras or None,
                        include_bible=True,
                        source="musicvideo",
                        **{"width": s["still_width"], "height": s["still_height"],
                           **_image_lora_still_size(mv, s, kf_loras, kf_extras)},
                        steps=kf_steps if kf_loras else s.get("keyframe_steps"),
                        seed=still_seed,
                        output_path=still_path,
                        lora_strength=s.get("keyframe_lora_strength"),  # unset: shared out when stacked
                        keep_pipeline=False,
                        extra_loras=kf_extras or None,
                    )
                    if not still.success:
                        raise RuntimeError(still.error or "music-video keyframe still failed")
                    img = still.image_path
                else:
                    vg = get_video_generator()
                    if not getattr(vg, "service_available", True):
                        try:
                            vg.service_available = vg._check_comfyui_connection()
                        except Exception:
                            vg.service_available = False
                    if not getattr(vg, "service_available", True):
                        raise RuntimeError(_comfyui_unavailable("music-video keyframe/i2v"))
                    if stills_keyframe_model(s.get("keyframe_model")):
                        img = _render_stills_keyframe(
                            mv, s, kf_prompt, output_path=still_path, seed=still_seed,
                        )
                    else:
                        img = ComfyUIImageGenerator(
                            lora_strength=kf_lora_strength,
                            flux_unet=s.get("flux_unet"),
                            flux_t5=s.get("flux_t5"),
                            flux_clip=s.get("flux_clip"),
                            flux_vae=s.get("flux_vae"),
                        ).generate_image(
                            prompt=kf_prompt, loras=kf_loras, output_path=still_path,
                            width=s["still_width"], height=s["still_height"], seed=still_seed,
                            steps=kf_steps,
                            model=s.get("keyframe_model"),
                        )
                _comfyui_free_vram()
            else:
                _comfyui_free_vram()

            _substage("i2v")
            progress.update_process(
                process_id, 35,
                f"Clip {idx + 1}/{clip_count}: animating (I2V)…",
            )

            from backend.services.comfyui_prompt_owner import job_owner
            req_kwargs = dict(
                model=i2v_model,
                prompt=clip_prompt,
                duration_frames=frames,
                fps=i2v_fps,
                width=s["i2v_width"],
                height=s["i2v_height"],
                enhance_prompt=False,
                output_dir=out_dir,
                metadata={
                    "image_path": img,
                    "item_id": process_id,
                    "music_video_id": mv.id,
                    "clip_index": idx,
                    "comfy_owner": job_owner("music_video", mv.id),
                },
                interpolation_multiplier=cadence["multiplier"] if cadence else int(s["interpolation_multiplier"]),
            )
            if native_audio:
                # Native-audio path: the director's shot becomes the model's
                # structured prompt and the song slice for this cut is anchored
                # at frame 0 so the generated motion follows its beats. The
                # clip's own soundtrack is dropped by the fill step; the song
                # stays the master track.
                from backend.services import h3_prompt_compiler as h3
                song_path = _resolve_song_path(mv)
                intent = h3.intent_from_cut(
                    {"start_s": float(clip["start"]), "end_s": float(clip["end"])},
                    clip_prompt, song_audio_index=1, style=s.get("prompt_style") or "cinematic",
                )
                compiled, diag = h3.compile(intent)
                req_kwargs["prompt"] = compiled
                req_kwargs["h3_intent"] = h3.intent_to_dict(intent)
                req_kwargs["duration_frames"] = diag["frames"]
                req_kwargs["interpolation_multiplier"] = 1
                if song_path and os.path.exists(song_path):
                    req_kwargs["guides"] = [{
                        "kind": "audio", "path": song_path, "frame_idx": 0,
                        "seek_s": float(clip["start"]), "duration_s": base_slot_s,
                    }]
            if singing:
                req_kwargs.update(_singing_request(mv, s, clip, clip_prompt))
            else:
                if s.get("i2v_steps"):
                    req_kwargs["num_inference_steps"] = int(s["i2v_steps"])
                req_kwargs["speed_profile"] = _fast_profile(i2v_model, s)
            if video_seed is not None:
                req_kwargs["seed"] = video_seed
            # The person's LoRAs (the cut's own list when it has one) and text
            # encoder for the model this cut renders on; a speed profile's own
            # LoRAs are added by the engine besides.
            from backend.services import video_adapter_choices
            req_kwargs.update(video_adapter_choices.effective(
                s, req_kwargs["model"], clip.get(video_adapter_choices.ADAPTERS_KEY)))
            vg = get_video_generator()
            if not getattr(vg, "service_available", True):
                try:
                    vg.service_available = vg._check_comfyui_connection()
                except Exception:
                    vg.service_available = False
            if not getattr(vg, "service_available", True):
                raise RuntimeError(_comfyui_unavailable("music-video i2v clip render"))

            def _render(kwargs: dict) -> tuple:
                request = VideoGenerationRequest(**{k: v for k, v in kwargs.items() if not k.startswith("_")})
                result = vg.generate_video(request)
                if not result.success or not result.video_path:
                    from backend.services.job_types import RenderErrorKind, render_failed
                    raise RuntimeError(render_failed(
                        f"{i2v_model} i2v", result.error_kind or (RenderErrorKind.OUTPUT_MISSING if result.success else None), result.error))
                rendered = resolve_generated_video_path(result, out_dir)
                if not rendered.exists():
                    raise RuntimeError(f"WAN output not found at resolved path: {rendered}")
                return request, rendered

            lip_sync = None
            if singing:
                def _on_try(number: int, of: int) -> None:
                    if number > 1:
                        progress.update_process(
                            process_id, 35,
                            f"Clip {idx + 1}/{clip_count}: lips off the voice, rendering again (try {number} of {of})…")
                def _cancelled() -> bool:
                    db.session.refresh(mv)
                    return (mv.status or "").startswith("cancelled")
                req, wan_abs, lip_sync, singing_trim_s = _render_singing_cut(
                    s, req_kwargs, _render, base_slot_s, video_seed,
                    with_spare=lambda: _singing_request(mv, s, clip, clip_prompt, spare=True), on_try=_on_try,
                    cancelled=_cancelled)
            else:
                req, wan_abs = _render(req_kwargs)

        _substage("conform")
        progress.update_process(process_id, 85, f"Clip {idx + 1}/{clip_count}: conforming duration…")

        # Fill to the EXACT cut length (memory #721 sync fix) — CPU ffmpeg, no gate.
    # method=forward keeps motion forward (no moonwalk); max_stretch caps slowdown.
    # fill_target_s (the full slot) guarantees the written clip_*.mp4 duration matches
    # the source_out + timeline slot the assembler will declare for the .mlt.
        if singing:
            # Lips follow the voice frame by frame: never slow a singing clip,
            # and cut away the pre-roll so frame 0 is the cut's first sung frame.
            fill_clip_to_duration(
                str(wan_abs), fill_target_s, final_path,
                fps=out_fps, width=s["width"], height=s["height"],
                # The pre-roll of the render that was kept, moved by the
                # lip-sync check's correction so the mouth lands on the voice.
                method="forward", max_stretch=1.0, trim_start_s=singing_trim_s,
            )
        else:
            fill_clip_to_duration(
                str(wan_abs), fill_target_s, final_path,
                fps=out_fps, width=s["width"], height=s["height"],
                method=s["fill_method"], max_stretch=float(s["max_stretch"]),
            )

        _substage("quality")
        progress.update_process(process_id, 92, f"Clip {idx + 1}/{clip_count}: checking quality…")
        quality, review = _cut_quality(s, wan_abs, req, img, final_path=final_path, slot_s=fill_target_s)

        # Persist cursor. DEEP copy then reassign: a shallow list copy shares the
        # dict objects with the stored attribute, so mutating-then-reassigning leaves
        # old == new and SQLAlchemy's JSON column flushes NOTHING (the cursor update
        # would be silently lost — and the clip would regenerate forever). deepcopy
        # makes the new value genuinely differ from the stored one.
        import copy
        clips = copy.deepcopy(mv.clips or [])
        for c in clips:
            if c["index"] == idx:
                c["clip_path"] = final_path
                c["status"] = "done"
                c["quality"] = quality
                c["review"] = review
                c["input_hash"] = render_hash
                c["elapsed_s"] = round(time.time() - clip_started, 1)
                if singing:
                    c["source"] = f"{i2v_model} (vocal stem)"
                else:
                    c.pop("source", None)
                if sung_text is not None:
                    c["sung_text"] = sung_text
                if lip_sync is not None:
                    c["lip_sync"] = lip_sync
                else:
                    c.pop("lip_sync", None)
                c.pop("deferred_since", None)
                break
        mv.clips = clips
        db.session.commit()
        try:
            from backend.services.music_video_service import prune_unused_clip_files
            prune_unused_clip_files(out_dir, idx, _referenced_clip_paths(mv))
        except Exception as e:  # noqa: BLE001 - tidying never fails a rendered cut
            log.warning("music_video %s cut %s: could not tidy earlier renders: %s", mv.id, idx, e)
        progress.complete_process(process_id, f"Clip {idx + 1}/{clip_count} complete")
        log.info("music_video %s clip %s done (%.2fs)", mv.id, idx, fill_target_s)
    except Exception as e:
        try:
            progress.error_process(process_id, f"Clip {idx + 1} failed: {e}")
        except Exception:
            pass
        raise


# --- Stage: assembling -------------------------------------------------------

def run_assembler(mv_id: int):
    """Compose the filled clips against their exact cut timestamps with the song
    as the audio track; render the final mp4 via the MLT/melt plugin."""
    mv = db.session.get(MusicVideo, mv_id)
    if mv and (mv.status or "").startswith("cancelled"):
        log.info(f"Music video {mv_id} is cancelled; skipping assemble")
        return

    with _mv_run(mv_id, expected_stage="assembling", next_agent=None) as mv:
        if mv is None:
            return
        from backend.services.music_video_progress import ASSEMBLE_STEPS
        stage_job = _StageProcess(mv, "assembling", "assemble", "assembling the final cut", ASSEMBLE_STEPS)
        try:
            _assemble(mv_id, mv, stage_job)
        except Exception as e:
            stage_job.error(f"Assembly failed: {e}")
            raise
        stage_job.done("Music video ready")


def _check_final_video(path, song_duration) -> None:
    """Fail the stage when the assembled file is not the whole video: no
    picture, no sound, or shorter than the song. Skipped when the editor did
    not say where it rendered."""
    if not path or not os.path.exists(path):
        return
    import subprocess
    try:
        kinds = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=60, check=False).stdout.split()
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("music video: could not read the assembled file %s: %s", path, e)
        return
    for kind, name in (("video", "picture"), ("audio", "sound")):
        if kind not in kinds:
            raise RuntimeError(f"the assembled video has no {name}; assemble again")
    length = probe_duration(str(path))
    if song_duration and length and float(song_duration) - float(length) > FINAL_TOLERANCE_S:
        raise RuntimeError(
            f"the assembled video runs {float(length):.1f} s of a {float(song_duration):.1f} s song; assemble again")


def _assemble(mv_id: int, mv: MusicVideo, stage_job: "_StageProcess"):
    """run_assembler's body (inside the stage guard), reporting each step."""
    from backend.services.plugin_bridge import ensure_plugins_for_stage
    stage_job.step("collect")
    ensure_plugins_for_stage("music-video", "assembling")

    held = {c.get("index") for c in held_cuts(mv.clips)}
    wanted = [c for c in (mv.clips or []) if c.get("status") != "cancelled"]
    clips = [
        c for c in wanted
        if c.get("status") == "done" and c.get("clip_path") and os.path.exists(c["clip_path"])
        and c.get("index") not in held
    ]
    if not clips:
        raise RuntimeError("no completed clips to assemble")
    # A cut left out would be a blank stretch under the music in a video
    # reported as complete.
    absent = sorted(c.get("index") for c in wanted if c not in clips)
    if absent:
        raise RuntimeError(
            f"cuts {absent} have no rendered clip to assemble (held for review, not rendered, or the file is gone); "
            "approve or render them, then assemble again")

    s = _settings(mv)
    arrangement_clips = []
    for c in clips:
        # Use the full energy-planned cut length for timeline slot (audio sync).
        # Prefer the *actual* duration of the filled clip file on disk for source_out
        # (defensive against any pre-fix renders or rounding). This ensures the .mlt
        # chains/entries request a play length that the avformat producer can actually deliver.
        base_cut_len = float(c["end"]) - float(c["start"])
        actual_dur = probe_duration(c["clip_path"]) or base_cut_len
        source_out = min(actual_dur, base_cut_len)

        arrangement_clips.append({
            "clip_id": f"mv{mv_id}_{c['index']}",
            "source_path": c["clip_path"],
            "section_label": "",
            "timeline_start": float(c["start"]),
            "timeline_end": float(c["end"]),
            "source_in": 0.0,
            "source_out": source_out,
            "filter_preset": c.get("filter_preset") or "none",
            "transition_to_next": c.get("transition_to_next") or "hard-cut",
        })

    song_duration = mv.cut_plan[-1]["end_s"] if mv.cut_plan else None
    style_recipe = s.get("style_recipe_name", "default")
    body = {
        "arrangement": {"style_recipe_name": style_recipe, "seed": 0, "clips": arrangement_clips},
        "audio_path": mv.song_path,
        "audio_volume": 1.0,
        "song_duration_seconds": song_duration,
        "fps_num": s["fps"], "fps_den": 1,
        "width": s["width"], "height": s["height"],
        "render_mp4": True, "register": True,
    }
    stage_job.step("render", 0.0, f"Rendering the final cut ({len(arrangement_clips)} clips)")
    resp = requests.post(f"{PLUGIN_URL}/shotcut/compose-arrangement", json=body, timeout=1800)
    _raise_plugin_refusal(resp, "assemble the final cut")
    result = resp.json()

    # compose-arrangement registers BOTH the .mlt project AND the rendered .mp4
    # as Documents. Pick the .mp4 — docs[0] is often the .mlt, which made the
    # in-page <video> player point at a timeline file it can't play.
    stage_job.step("register")
    docs = [d for d in (result.get("documents") or []) if isinstance(d, dict)]
    def _is_mp4(d):
        return str(d.get("path") or d.get("file_path") or d.get("filename") or "").lower().endswith(".mp4")
    mp4_doc = next((d for d in docs if _is_mp4(d)), None)
    if mp4_doc:
        mv.output_document_id = mp4_doc.get("id")
    else:
        # The plugin renders even when its POST back to us fails (a wrong
        # backend URL, a restart in between); register the file here so the
        # page can play it, and fail the stage rather than report a
        # "complete" video nobody can open.
        rendered = result.get("rendered_mp4")
        if not rendered or not os.path.exists(rendered):
            raise RuntimeError("assembly finished without a video file")
        from backend.services.output_registration import register_file
        doc = register_file(
            physical_path=rendered,
            folder_name="Videos",
            file_metadata={"kind": "music_video", "music_video_id": mv_id},
        )
        if doc is None:
            raise RuntimeError(f"the video was rendered to {rendered} but could not be added to the library")
        log.warning("music_video %s: the editor did not register its render; registered %s here (doc %s)",
                    mv_id, rendered, doc.id)
        mv.output_document_id = doc.id

    _check_final_video(result.get("rendered_mp4"), song_duration)

    # Convenience copy: put a nicely-named .mlt next to the music_video's clips/
    # so the user can easily find and open "the shotcut file" for this project
    # without hunting in the opaque mlt-projects/ hash dir. The XML still uses
    # absolute paths to the clips, so it is self-contained for Shotcut.
    try:
        mlt_path = result.get("mlt_path")
        if mlt_path and os.path.exists(mlt_path):
            nice_mlt = _clip_dir(mv_id).parent / f"music_video_{mv_id}.mlt"
            import shutil
            shutil.copy2(mlt_path, nice_mlt)
            log.info("music_video %s: convenience .mlt also at %s", mv_id, nice_mlt)
    except Exception:  # noqa: BLE001
        pass

    # File the render (and its .mlt) under the video's project, if it has one.
    try:
        if mv.project_id:
            attach_outputs_to_project(
                mv, [d.get("id") for d in docs] + [mv.output_document_id],
            )
    except Exception as e:  # noqa: BLE001 — filing is a convenience, never a failure
        log.warning("music_video %s: could not file outputs under project %s: %s",
                    mv_id, mv.project_id, e)

    db.session.commit()
    log.info("music_video %s assembled → %s (doc %s)",
             mv_id, result.get("rendered_mp4"), mv.output_document_id)


# --- Storyboard generator (async, pre-approval review thumbnails) ------------

def _with_storyboard_run(mv_id: int, run_id: str, change=None) -> bool:
    """Whether storyboard run ``run_id`` is still this video's (it is not once it
    was cancelled, replaced or the video deleted), and with ``change(mv,
    settings)`` the write that depends on it. The row is locked for both, so a
    cancel is never written over."""
    try:
        db.session.commit()
        mv = db.session.get(MusicVideo, mv_id)
        if mv is None:
            return False
        db.session.refresh(mv, with_for_update=True)
    except InvalidRequestError:  # deleted meanwhile
        db.session.rollback()
        return False
    settings = dict(mv.settings_json or {})
    current = (settings.get("storyboard_run") or {}).get("id") == run_id
    if current and change is not None:
        change(mv, settings)
        mv.settings_json = settings
    db.session.commit()
    return current


def _storyboard_job_opened(mv_id: int, run_id: str, entry) -> bool:
    """Record the footer entry a cancel stops; False when the run is over already."""
    def change(_mv, settings):
        settings["storyboard_run"] = {**settings["storyboard_run"], "job": entry.process_id if entry else None}
    return _with_storyboard_run(mv_id, run_id, change)


def _finish_storyboard_run(mv_id: int, run_id: str, *, error: str | None = None, stopped: bool = False) -> None:
    _with_storyboard_run(mv_id, run_id, lambda _mv, s: end_storyboard_run(s, error=error, stopped=stopped))


def _storyboards_in_use(mv: MusicVideo, idx: int) -> set:
    """Storyboard files the saved versions and the other cuts of ``mv`` show."""
    from backend.models import MusicVideoRevision
    paths = {c.get("storyboard_path") for c in (mv.clips or []) if c.get("index") != idx}
    for rev in MusicVideoRevision.query.filter_by(music_video_id=mv.id).all():
        paths.update(c.get("storyboard_path") for c in ((rev.snapshot or {}).get("clips") or []))
    return paths - {None}


def _place_storyboard(mv: MusicVideo, idx: int, drawn: str) -> str:
    """Move a finished picture to the cut's own file and return its path. A file
    a saved version shows is left alone, so restoring the version brings its
    picture back."""
    path = str(Path(drawn).with_name(storyboard_file_name(idx, _storyboards_in_use(mv, idx))))
    os.replace(drawn, path)
    return path


def _save_storyboard(mv_id: int, run_id: str, idx: int, drawn: str, *, variation=None) -> bool:
    """Put a picture run ``run_id`` finished on its cut, in the clips as they are
    now: prompts edited while it was drawn are kept. False, and the picture
    dropped, when the run is over."""
    import copy

    def change(mv, _settings_now):
        clips = copy.deepcopy(mv.clips or [])
        for c in clips:
            if c.get("index") == idx:
                c["storyboard_path"] = _place_storyboard(mv, idx, drawn)
                c["storyboard_variation"] = variation
        mv.clips = clips

    if _with_storyboard_run(mv_id, run_id, change):
        return True
    try:
        os.remove(drawn)
    except OSError:
        pass
    return False


STORYBOARD_GPU_WAIT_ENV = "GUAARDVARK_STORYBOARD_GPU_WAIT_S"
# How long a storyboard run waits for the GPU before it reports busy: the same
# ten minutes an infographic waits (infographic_generator.GPU_WAIT_S).
STORYBOARD_GPU_WAIT_DEFAULT_S = 600.0


def _storyboard_gpu_wait_s() -> float:
    try:
        return max(0.0, float(os.environ.get(STORYBOARD_GPU_WAIT_ENV, STORYBOARD_GPU_WAIT_DEFAULT_S)))
    except ValueError:
        return STORYBOARD_GPU_WAIT_DEFAULT_S


def _set_storyboard_progress(mv_id: int, run_id: str, done: int, total: int, waiting: str | None = None) -> None:
    """settings_json["storyboard_progress"] for the progress meter; ``waiting``
    is why the run has not started yet (the GPU is held). Never raises."""
    def change(_mv, settings):
        settings["storyboard_progress"] = {"done": int(done), "total": int(total), "at": time.time()}
        if waiting:
            settings["storyboard_progress"]["waiting"] = str(waiting)[:300]
    try:
        _with_storyboard_run(mv_id, run_id, change)
    except Exception as e:  # noqa: BLE001
        log.debug("music_video %s: storyboard progress write skipped: %s", mv_id, e)
        try:
            db.session.rollback()
        except Exception:  # noqa: BLE001
            pass


def _draw_storyboard(mv: MusicVideo, s: dict, c: dict, still_path: str, kf_lora_strength: float) -> None:
    """Draw one cut's storyboard picture into ``still_path``, inside the batch's
    GPU session. Raises RenderStopped when a person stopped it, any other
    exception when it failed."""
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    from backend.services.gpu_resource_policy import RenderStopped

    idx = c["index"]
    prompt = c.get("prompt") or mv.style_prompt
    kf_loras, kf_sids, kf_prompt = _keyframe_cast_context(mv, s, prompt, cut=c)
    kf_prompt = perf_keyframe_prompt(kf_prompt, c, s)
    kf_extras, kf_prompt = _keyframe_image_loras(s, c, kf_loras, kf_prompt)
    if mv_photos.source_photos(s):
        mv_photos.keyframe(
            s, c, prompt, still_path, seed=2000 + idx,
            width=s.get("still_width", 1024), height=s.get("still_height", 576),
        )
    elif kf_loras or kf_extras or _zimage_keyframes(s):
        from backend.services.character_still_pipeline import render_character_still
        still = render_character_still(
            kf_prompt,
            subject_ids=kf_sids or None,
            lora_paths=kf_loras or None,
            include_bible=True,
            source="musicvideo",
            **{"width": s.get("still_width", 1024), "height": s.get("still_height", 576),
               **_image_lora_still_size(mv, s, kf_loras, kf_extras)},
            steps=(s.get("keyframe_steps") or 20) if kf_loras else s.get("keyframe_steps"),
            seed=2000 + idx,
            output_path=still_path,
            lora_strength=s.get("keyframe_lora_strength"),  # unset: shared out when stacked
            keep_pipeline=True,
            extra_loras=kf_extras or None,
        )
        if (still.metadata or {}).get("stopped"):
            raise RenderStopped(still.error or "stopped")
        if not still.success:
            raise RuntimeError(still.error or "storyboard still failed")
    elif stills_keyframe_model(s.get("keyframe_model")):
        _render_stills_keyframe(mv, s, kf_prompt, output_path=still_path, seed=2000 + idx)
    else:
        ComfyUIImageGenerator(
            lora_strength=kf_lora_strength,
            flux_unet=s.get("flux_unet"),
            flux_t5=s.get("flux_t5"),
            flux_clip=s.get("flux_clip"),
            flux_vae=s.get("flux_vae"),
        ).generate_image(
            prompt=kf_prompt,
            loras=kf_loras,
            output_path=still_path,
            width=s.get("still_width", 1024),
            height=s.get("still_height", 576),
            seed=2000 + idx,
            steps=s.get("keyframe_steps") or 20,
            model=s.get("keyframe_model"),
        )


def run_storyboard_generator(mv_id: int, force: bool = False, run_id: str | None = None):
    """Generate storyboard keyframes for all cuts (Celery worker entry point).

    ``run_id`` names the run the request recorded; one that was cancelled while
    the task waited in the queue draws nothing. Each picture is saved on its cut
    as it is finished, so what was drawn before a cancel is kept."""
    mv = db.session.get(MusicVideo, mv_id)
    if not mv:
        log.warning("run_storyboard_generator: mv %s not found", mv_id)
        return
    if run_id is None:
        # Sent by hand, or queued before runs were recorded.
        settings = dict(mv.settings_json or {})
        run_id = (settings.get("storyboard_run") or {}).get("id")
        if not run_id:
            run_id = start_storyboard_run(settings)
            mv.settings_json = settings
            db.session.commit()
    if not _with_storyboard_run(mv_id, run_id):
        log.info("music_video %s: storyboard run %s was cancelled before it started", mv_id, run_id)
        return
    if mv.current_stage != "awaiting_approval":
        _finish_storyboard_run(
            mv_id, run_id, error=f"storyboard generation only from awaiting_approval, current={mv.current_stage}")
        return

    from backend.services import footer_jobs
    from backend.services.plugin_bridge import ensure_plugins_for_stage, prepare_plugins_for_route
    from backend.services.comfyui_video_generator import get_video_generator
    from backend.services.gpu_resource_policy import (
        GpuWaitStopped, RenderStopped, free_comfyui_vram, gpu_session_when_free,
    )
    from backend.services.job_types import JobKind
    from backend.services.job_operation_gate import GpuBusyError
    import copy

    # The request is refused for this in the API; a task resumed after a
    # restart, or sent by hand, gets the same answer before ComfyUI is started.
    from backend.services import music_video_service
    keyframe_problem = music_video_service.keyframe_install_problem(mv.settings_json)
    if keyframe_problem:
        _finish_storyboard_run(mv_id, run_id, error=keyframe_problem["error"])
        return

    ensure_plugins_for_stage("music-video", "storyboard")
    try:
        prepare_plugins_for_route("/music-video/storyboard")
    except Exception:
        log.warning("Failed to prepare plugins for music-video storyboard (non-fatal)", exc_info=True)

    s = _settings(mv)
    clips = copy.deepcopy(mv.clips or [])
    out_dir = _clip_dir(mv_id)
    kf_lora_strength = _keyframe_lora_strength(s)

    try:
        vg = get_video_generator()
        if not getattr(vg, "service_available", True):
            vg.service_available = getattr(vg, "_check_comfyui_connection", lambda: False)()
    except Exception:
        pass

    todo = [
        c for c in clips
        if force or not (c.get("storyboard_path") and os.path.exists(c.get("storyboard_path")))
    ]
    tried = made = 0
    _set_storyboard_progress(mv_id, run_id, 0, len(todo))

    error_msg = None
    last_still_error = None
    stopped = False
    # The entry is opened here, not by the GPU claim, so a cancel also ends the
    # wait for the card.
    with footer_jobs.ensure("image_generation", "Storyboard pictures", fallback=True) as entry:
        try:
            if not _storyboard_job_opened(mv_id, run_id, entry):
                raise GpuWaitStopped("cancelled before the storyboards started")
            # Waits its turn (bounded) when another job or process holds the GPU,
            # with the reason on the progress record the page polls.
            with gpu_session_when_free(
                    JobKind.VIDEO_RENDER, f"mv_storyboards_{mv_id}",
                    wait_s=_storyboard_gpu_wait_s(),
                    on_wait=lambda reason: _set_storyboard_progress(mv_id, run_id, 0, len(todo), waiting=reason),
                    evict_ollama=True, free_comfyui=True,
                    vram_estimate_mb=_keyframe_vram_mb(s, 10000),
                    require_fit=True, cross_process=True):
                _set_storyboard_progress(mv_id, run_id, 0, len(todo))
                for c in todo:
                    idx = c["index"]
                    if not _with_storyboard_run(mv_id, run_id):
                        stopped = True
                        break
                    drawing = str(out_dir / f"storyboard_{idx}.drawing.png")
                    try:
                        _draw_storyboard(mv, s, c, drawing, kf_lora_strength)
                        if not _save_storyboard(mv_id, run_id, idx, drawing):
                            stopped = True
                            break
                        made += 1
                    except RenderStopped:
                        stopped = True
                        break
                    except RuntimeError as e:
                        last_still_error = str(e)
                        log.error("run_storyboard_generator ComfyUI failure for mv %s cut %s: %s", mv_id, idx, e)
                    except Exception as e:
                        last_still_error = str(e)
                        log.warning("storyboard still failed for mv %s cut %s: %s", mv_id, idx, e)
                    tried += 1
                    _set_storyboard_progress(mv_id, run_id, tried, len(todo))
                free_comfyui_vram()
                if _zimage_keyframes(s):
                    # The batch kept the offline pipeline loaded between stills; the render needs the card.
                    from backend.services.offline_image_generator import get_image_generator
                    get_image_generator().release_kept_pipeline()
        except GpuWaitStopped:
            stopped = True
        except GpuBusyError as e:
            error_msg = f"GPU busy, cannot generate storyboards right now: {e}"
        except Exception as e:
            log.exception("run_storyboard_generator failed for mv %s", mv_id)
            error_msg = str(e)
        else:
            if todo and not stopped and not made and last_still_error:
                # Every still failed: say why instead of ending with no pictures and no reason.
                error_msg = f"No storyboard picture could be made: {last_still_error}"
        if stopped:
            log.info("music_video %s: storyboards stopped, %d of %d drawn", mv_id, made, len(todo))
        if entry is not None and (stopped or error_msg):
            entry.fail(error_msg or "Storyboard pictures: stopped")

    # A cancel from the page closed the run already; a stop from the progress
    # footer is closed here, the same way.
    _finish_storyboard_run(mv_id, run_id, error=error_msg, stopped=stopped)


# --- Celery factory ----------------------------------------------------------

def create_music_video_tasks(celery_app: Celery):
    @celery_app.task(name="music_video.run_analyzer")
    def run_analyzer_task(mv_id: int):
        with current_app.app_context():
            run_analyzer(mv_id)

    @celery_app.task(name="music_video.run_clip_generator")
    def run_clip_generator_task(mv_id: int):
        with current_app.app_context():
            run_clip_generator(mv_id)

    @celery_app.task(name="music_video.run_assembler")
    def run_assembler_task(mv_id: int):
        with current_app.app_context():
            run_assembler(mv_id)

    @celery_app.task(name="music_video.run_storyboard_generator")
    def run_storyboard_generator_task(mv_id: int, force: bool = False, run_id: Optional[str] = None):
        with current_app.app_context():
            run_storyboard_generator(mv_id, force=force, run_id=run_id)

    return {
        "run_analyzer": run_analyzer_task,
        "run_clip_generator": run_clip_generator_task,
        "run_assembler": run_assembler_task,
        "run_storyboard_generator": run_storyboard_generator_task,
    }
