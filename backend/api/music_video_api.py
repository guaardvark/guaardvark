"""Music-video pipeline REST API. Drive the MusicVideo state machine.

Front door for: create (→ analyze), inspect (stage + cut/clip counts + the GPU
cost estimate shown before approval), and the approval gate that releases the
expensive per-clip generation.
"""
import logging
import os
import time
from pathlib import Path

from flask import Blueprint, request, jsonify, send_file

from backend.models import db, MusicVideo, MusicVideoRevision, Project, Document
from backend.utils.clock import iso_any, iso_db
from backend.services.music_video_service import (
    EXPLICIT_LORA_KEYS,
    MAX_REVISIONS_PER_VIDEO,
    PENDING_TEMPLATE_KEY,
    MusicVideoService,
    changed_clips,
    clean_settings,
    clip_needs_render,
    default_keyframe_model,
    end_storyboard_run,
    explicit_lora_problem,
    TEMPLATE_SAME_SONG_S,
    probe_duration,
    settings_for_new_song,
    held_cuts,
    keyframe_model_rows,
    restored_clips,
    snapshot_of,
    start_storyboard_run,
    stills_keyframe_model,
    stored_keyframe_model,
    storyboards_rendering,
    template_of,
    template_settings,
    template_settings_problem,
)
from backend.services import music_video_photos as mv_photos
from backend.services.music_video_performance import SINGER_PRONOUNS
from backend.services.pipeline_service import dispatch_report
from backend.services.gpu_resource_policy import gpu_session_when_free, free_comfyui_vram

# Longest a single storyboard redraw (an open HTTP request) waits for the GPU.
_REDRAW_GPU_WAIT_S = 60.0
from backend.services.job_types import JobKind
from backend.services.job_operation_gate import GpuBusyError
from backend.services.plugin_bridge import ensure_plugin_running
from backend.services.comfyui_video_generator import get_video_generator
from backend.services.music_video_director import _is_embedding_model

bp = Blueprint("music_video_api", __name__, url_prefix="/api/music-video")
log = logging.getLogger(__name__)

# Longest cut prompt accepted from an edit. The structured prompts the Director
# writes for native-audio models run to a few thousand characters.
MAX_PROMPT_CHARS = 8000

# Finished-cut timings are read from every video at most this often; the list
# view builds an estimate per video and the page polls progress.
CUT_HISTORY_TTL_S = 60.0
_cut_history_cache: dict = {"at": 0.0, "rows": None}


def _shown_i2v_model(s: dict) -> str:
    """The i2v model a video's settings name, as the page shows it."""
    from backend.services.video_model_registry import DEFAULT_I2V_MODEL
    return s.get("i2v_model") or (
        "cogvideox-5b-i2v" if s.get("i2v_engine") == "cogvideox" else DEFAULT_I2V_MODEL
    )


_fast_steps_cache: dict = {}


def _fast_steps(model: str, s: dict) -> int | None:
    """The steps a cut on ``model`` renders at when the video renders fast and
    the model's Lightning LoRAs are installed (music_video_tasks._fast_profile);
    None when it renders at its standard steps. Asked once a minute per model:
    the estimate reads it for every finished cut on the box."""
    import time as _time
    from backend.services import music_video_performance as perf
    if perf.render_speed(s) != "fast":
        return None
    at, steps = _fast_steps_cache.get(model, (0.0, None))
    if _time.time() - at > 60:
        steps = None
        try:
            from backend.services.video_model_registry import speed_profile_for
            prof = speed_profile_for(model, perf.FAST_PROFILE)
            if prof and prof.get("lora_installed") and prof.get("steps"):
                steps = int(prof["steps"])
        except Exception as e:  # noqa: BLE001 - an estimate never breaks the video's record
            log.debug("music video estimate: fast profile of %s unavailable: %s", model, e)
        _fast_steps_cache[model] = (_time.time(), steps)
    return steps


def _render_key(s: dict) -> tuple:
    """What one cut's wall-clock depends on: model, steps (None: the default;
    the Lightning steps on a fast video) and i2v size."""
    from backend.tasks.music_video_tasks import DEFAULT_I2V_WIDTH, DEFAULT_I2V_HEIGHT
    fast = _fast_steps(_shown_i2v_model(s), s)
    if fast:
        try:
            return (_shown_i2v_model(s), fast, int(s.get("i2v_width") or DEFAULT_I2V_WIDTH),
                    int(s.get("i2v_height") or DEFAULT_I2V_HEIGHT))
        except (TypeError, ValueError):
            return (_shown_i2v_model(s), fast, DEFAULT_I2V_WIDTH, DEFAULT_I2V_HEIGHT)
    try:
        steps = int(s["i2v_steps"]) if s.get("i2v_steps") else None
        width = int(s.get("i2v_width") or DEFAULT_I2V_WIDTH)
        height = int(s.get("i2v_height") or DEFAULT_I2V_HEIGHT)
    except (TypeError, ValueError):
        steps, width, height = None, DEFAULT_I2V_WIDTH, DEFAULT_I2V_HEIGHT
    return (_shown_i2v_model(s), steps, width, height)


def _sings(clip: dict, s: dict) -> bool:
    return clip.get("kind") == "performance" and bool(s.get("performance_enabled"))


def _singing_render_key(s: dict) -> tuple:
    """What one singing cut's wall-clock depends on (music_video_performance)."""
    from backend.services.music_video_performance import PERFORMANCE_DEFAULTS as d
    model = s.get("performance_model") or d["performance_model"]
    try:
        return (model,
                _fast_steps(model, s) or int(s.get("performance_steps") or d["performance_steps"]),
                int(s.get("performance_width") or d["performance_width"]),
                int(s.get("performance_height") or d["performance_height"]))
    except (TypeError, ValueError):
        return (d["performance_model"], d["performance_steps"], d["performance_width"], d["performance_height"])


def _seconds_per_singing_clip(s: dict) -> tuple[float, str]:
    from backend.services.music_video_progress import FALLBACK_SECONDS_PER_CLIP, estimate_seconds_per_clip
    try:
        from backend.services.video_model_registry import music_video_cut_seconds
        key = _singing_render_key(s)
        model, steps, width, height = key
        return estimate_seconds_per_clip(history=_cut_history().get(key), measured=music_video_cut_seconds(model),
                                         steps=steps, width=width, height=height)
    except Exception as e:  # noqa: BLE001 - an estimate never breaks the video's record
        log.warning("music video singing estimate unavailable: %s", e)
        return FALLBACK_SECONDS_PER_CLIP, "fallback"


def _singer_install_problem(settings: dict) -> str | None:
    """Why Singer on camera cannot be switched on here, or None."""
    if not settings.get("performance_enabled"):
        return None
    from backend.services.music_video_performance import PERFORMANCE_MODEL
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, is_plan_installed
    model = settings.get("performance_model") or PERFORMANCE_MODEL
    if model not in VIDEO_MODEL_REGISTRY or VIDEO_MODEL_REGISTRY[model].get("type") != "wan_s2v":
        return f"{model} is not a singer model"
    if not is_plan_installed(model):
        name = VIDEO_MODEL_REGISTRY[model].get("name") or model
        return (f"Singer on camera needs {name}. Install it from Manage Video Models "
                "(Install on the Music Video page does the same), then try again.")
    return None


def _clip_models(settings: dict) -> list:
    """The video models a music video's cuts render with."""
    from backend.services.music_video_performance import PERFORMANCE_MODEL
    models = [_shown_i2v_model(settings)]
    if settings.get("performance_enabled"):
        models.append(settings.get("performance_model") or PERFORMANCE_MODEL)
    return models


def _store_video_choices(settings: dict, asked: dict) -> str | None:
    """Check the LoRAs and text encoder ``asked`` names against the video's
    models and write them into ``settings``. Returns why they cannot be used,
    or None."""
    from backend.services import video_adapter_choices as choices
    adapters = asked.get(choices.ADAPTERS_KEY, settings.get(choices.ADAPTERS_KEY))
    encoder = asked.get(choices.ENCODER_KEY, settings.get(choices.ENCODER_KEY))
    problem = choices.problem(adapters, encoder, _clip_models(settings))
    if problem:
        return problem
    choices.store(settings, adapters, encoder)
    return None


def _still_families(settings: dict, cut: dict | None = None) -> tuple[list, str | None]:
    """(LoRA families the video's keyframes render on, None), or ([], why its
    keyframes take no image LoRAs). The cast's base when the video has a cast,
    else its keyframe model's family."""
    from backend.services import image_lora_choices as choices
    if settings.get("source_photos"):
        return [], ("This video draws its keyframes from the photos it stars, "
                    "so image LoRAs are not used on it.")
    ids = settings.get("subject_ids") or []
    if cut is not None and isinstance(cut.get("subject_ids"), list):
        ids = cut["subject_ids"]
    explicit = [p for key in ("loras", "lora_paths") for p in (settings.get(key) or []) if isinstance(p, str)]
    if settings.get("use_lora_consistency") and (ids or explicit):
        from backend.models import Subject
        subjects = [sub for sub in (db.session.get(Subject, int(i)) for i in ids) if sub is not None]
        from backend.services.cast_lora_selection import CastLoraRefusal
        try:
            family = choices.cast_still_family(subjects, explicit)
        except CastLoraRefusal as e:
            return [], str(e)
        if family:
            return [family], None
    from backend.services.music_video_service import default_keyframe_model
    model = settings.get("keyframe_model") or default_keyframe_model()
    refusal = choices.keyframe_model_refusal(model)
    if refusal:
        return [], refusal
    family = choices.model_lora_family(model)
    return ([family] if family else []), None


def _image_lora_problem(settings: dict, picks, cut: dict | None = None) -> str | None:
    """Why ``picks`` cannot be the image LoRAs of this video's keyframes, or None."""
    from backend.services import image_lora_choices as choices
    try:
        rows = choices.clean(picks)
    except ValueError as e:
        return str(e)
    if not rows:
        return None
    families, refusal = _still_families(settings, cut)
    return refusal or choices.problem(rows, families)


def _store_lip_sync_settings(settings: dict, asked: dict) -> str | None:
    """Store the pasted lyrics (``lyrics``) and the "Check lip sync" switch
    (``lip_sync_check``) ``asked`` names. Returns why one cannot be used, or None."""
    if "lyrics" in asked:
        lyrics = asked.get("lyrics")
        if lyrics in (None, ""):
            settings.pop("lyrics", None)
        elif not isinstance(lyrics, str):
            return "lyrics must be text"
        else:
            from backend.services.music_video_lyrics import MAX_LYRICS_CHARS
            if len(lyrics) > MAX_LYRICS_CHARS:
                return f"lyrics can be at most {MAX_LYRICS_CHARS} characters"
            if lyrics.strip():
                settings["lyrics"] = lyrics.strip()
            else:
                settings.pop("lyrics", None)
    if "lip_sync_check" in asked:
        if asked.get("lip_sync_check"):
            from backend.services import lip_sync_score
            reason = lip_sync_score.unavailable_reason()
            if reason:
                return reason
            settings["lip_sync_check"] = True
        else:
            settings.pop("lip_sync_check", None)
    return None


def _cut_history() -> dict:
    """{render key: [elapsed_s of every cut finished on this box]}."""
    now = time.monotonic()
    cached = _cut_history_cache["rows"]
    if cached is not None and now - _cut_history_cache["at"] < CUT_HISTORY_TTL_S:
        return cached
    rows: dict = {}
    try:
        with db.session.no_autoflush:
            found = db.session.query(MusicVideo.settings_json, MusicVideo.clips).all()
        for settings, clips in found:
            for c in clips or []:
                if not (isinstance(c, dict) and c.get("status") == "done"
                        and isinstance(c.get("elapsed_s"), (int, float)) and c["elapsed_s"] > 0):
                    continue
                key = _singing_render_key(settings or {}) if _sings(c, settings or {}) else _render_key(settings or {})
                rows.setdefault(key, []).append(float(c["elapsed_s"]))
    except Exception as e:  # noqa: BLE001 - the estimate falls back to the model's figure
        log.warning("music video cut history unavailable: %s", e)
        return {}
    _cut_history_cache.update(at=now, rows=rows)
    return rows


def _seconds_per_clip(s: dict) -> tuple[float, str]:
    """(seconds one cut takes, basis) for a video's settings: this box's
    finished cuts at the same model and settings, else the model's measured
    figure, else a generic fallback (music_video_progress)."""
    from backend.services.music_video_progress import (
        FALLBACK_SECONDS_PER_CLIP, estimate_seconds_per_clip,
    )
    try:
        from backend.services.video_model_registry import music_video_cut_seconds
        key = _render_key(s)
        model, steps, width, height = key
        return estimate_seconds_per_clip(
            history=_cut_history().get(key),
            measured=music_video_cut_seconds(model),
            steps=steps, width=width, height=height,
        )
    except Exception as e:  # noqa: BLE001 - an estimate never breaks the video's record
        log.warning("music video estimate unavailable: %s", e)
        return FALLBACK_SECONDS_PER_CLIP, "fallback"


def _assembly_blocked(then: str) -> tuple | None:
    """A 409 when the final cut could not be assembled here, else None: the
    plugin that assembles it could not be started for it, or melt, which the
    plugin renders with, is not installed.

    Assembly runs last, after every clip has rendered; a plugin the person
    turned off is never started for a job, so without this the render runs
    for hours and only then fails. Their setting is left as it is.
    """
    from backend.services.plugin_bridge import job_plugin_blocker, plugins_for_stage
    for pid in plugins_for_stage("music-video", "assembling"):
        blocker = job_plugin_blocker(pid)
        if blocker:
            reason, remedy = blocker
            return jsonify({
                "error": f"{reason}, and it assembles the finished music video. {remedy}, then {then}.",
                "plugin_id": pid,
            }), 409
    from backend.services import music_video_service
    no_melt = music_video_service.melt_problem()
    if no_melt:
        return jsonify({"error": f"{no_melt}, then {then}.", "missing": "melt"}), 409
    return None


def _comfyui_blocked() -> tuple | None:
    """A 409 when ComfyUI is not installed, else None. Every clip of a music
    video renders on it, and the storyboard stage starts it, so the request is
    refused before analysis or a plan is spent on a video that cannot render.
    ``error_code`` lets the page offer the install and send the request again."""
    try:
        from backend.services.comfyui_update_service import not_installed, refusal_body
        missing = not_installed()
    except Exception as e:  # noqa: BLE001 - the stage that renders reports what it finds
        log.debug("ComfyUI install state not read: %s", e)
        return None
    return (jsonify(refusal_body(missing)), 409) if missing else None


def _keyframes_blocked(settings: dict, status: int = 409) -> tuple | None:
    """A refusal when the video's keyframe model is not installed here, else
    None. The body carries ``install`` (the model downloader and the body it
    takes) so the page can install the model and send the request again."""
    from backend.services import music_video_service
    problem = music_video_service.keyframe_install_problem(settings)
    return (jsonify(problem), status) if problem else None


def _resolve_song(song_document_id) -> str | None:
    """Absolute on-disk path for a song Document id, or None if unresolvable.

    Uploaded Documents store a path RELATIVE TO UPLOAD_DIR (data/uploads), not
    cwd — same as backend/utils/uploaded_file_resolver. Try the upload-relative
    location first, then absolute, then cwd-relative as a fallback.
    """
    if not song_document_id:
        return None
    doc = db.session.get(Document, song_document_id)
    if not doc:
        return None
    path = getattr(doc, "file_path", None) or doc.path or doc.filename
    if not path:
        return None
    from backend.config import UPLOAD_DIR
    p = Path(path)
    candidates = []
    if p.is_absolute():
        candidates.append(p)
    else:
        candidates.append(Path(UPLOAD_DIR) / p)
        candidates.append(Path.cwd() / p)
    for c in candidates:
        if c.exists():
            return str(c.resolve())
    return None


def _song_name(mv: MusicVideo) -> str | None:
    """The song as the person knows it: its file name in Documents."""
    doc = db.session.get(Document, mv.song_document_id) if mv.song_document_id else None
    return (doc.filename if doc else None) or (os.path.basename(mv.song_path) if mv.song_path else None)


def _live_clip_job(mv: MusicVideo) -> dict | None:
    """The unified-progress record of the clip being rendered right now (sampler
    step/steps from the ComfyUI bridge), or None. Works across processes: the
    worker's job is read from its metadata record when not in this process."""
    detail = (mv.settings_json or {}).get("progress") or {}
    if mv.current_stage != "generating" or detail.get("stage") != "generating":
        return None
    idx = detail.get("clip_index")
    if idx is None:
        return None
    try:
        from backend.utils.unified_progress_system import get_unified_progress
        return get_unified_progress().get_job_status(f"mv_{mv.id}_{int(idx)}")
    except Exception:  # noqa: BLE001 — live detail is optional
        return None


def _progress_for(mv: MusicVideo) -> dict:
    from backend.services.music_video_progress import compute_progress
    try:
        return compute_progress(
            current_stage=mv.current_stage,
            status=mv.status,
            clips=mv.clips,
            settings=mv.settings_json,
            live=_live_clip_job(mv),
            seconds_per_clip=_seconds_per_clip(mv.settings_json or {})[0],
        )
    except Exception as e:  # noqa: BLE001 — never break the detail view over the meter
        log.warning("music_video %s: progress unavailable: %s", mv.id, e)
        return {"overall_pct": None, "stages": [], "error": str(e)}


def _clip_out(clip):
    """A clip as sent to clients: its review time (stored as local wall time) with an offset."""
    review = clip.get("review") if isinstance(clip, dict) else None
    if not isinstance(review, dict) or not review.get("approved_at"):
        return clip
    return {**clip, "review": {**review, "approved_at": iso_any(review["approved_at"])}}


def _mv_dict(mv: MusicVideo) -> dict:
    cut_count = len(mv.cut_plan or [])
    clips = mv.clips or []
    clips_done = sum(1 for c in clips if c.get("status") == "done")
    out = {
        "id": mv.id,
        "name": mv.name,
        "status": mv.status,
        "current_stage": mv.current_stage,
        "project_id": mv.project_id,
        "project_name": mv.project.name if mv.project_id and mv.project else None,
        "song_document_id": mv.song_document_id,
        "song_name": _song_name(mv),
        "style_prompt": mv.style_prompt,
        "cut_count": cut_count,
        "clip_count": len(clips),
        "clips_done": clips_done,
        # Rendered cuts a quality check held; the video waits for a person.
        "clips_needing_review": len(held_cuts(clips)),
        "output_document_id": mv.output_document_id,
        "error_blob": mv.error_blob,
        "created_at": iso_db(mv.created_at),
        # Full plan data for the UI (cut list + per-cut prompts from the Director).
        # Only present after the analyzer has run. Safe to send for both list and detail;
        # the sidebar list ignores these fields.
        "cut_plan": mv.cut_plan or [],
        "clips": [_clip_out(c) for c in clips],
    }
    # Cuts approval would render: not rendered yet, file gone, or inputs changed
    # since (revise / restore keep the rest). Equals cut_count on a fresh plan.
    raw_settings = mv.settings_json or {}
    to_render = sum(
        1 for c in clips if clip_needs_render(c, raw_settings, mv.style_prompt)
    ) if clips else cut_count
    singing_to_render = sum(
        1 for c in clips if _sings(c, raw_settings) and clip_needs_render(c, raw_settings, mv.style_prompt)
    )
    out["cuts_to_render"] = to_render
    # Surface the cost estimate once the plan exists (i.e. at the approval gate).
    if cut_count:
        per_clip, basis = _seconds_per_clip(raw_settings)
        est = int(round((to_render - singing_to_render) * per_clip))
        if singing_to_render:
            per_singing, _ = _seconds_per_singing_clip(raw_settings)
            est += int(round(singing_to_render * per_singing))
        out["estimate"] = {
            "clips_to_generate": to_render,
            "seconds_per_clip": round(per_clip, 1),
            # "history" (this box's finished cuts), "model" (the registry's
            # measured figure) or "fallback".
            "basis": basis,
            "estimated_seconds": est,
            "estimated_human": f"~{est // 3600}h {(est % 3600) // 60}m" if est >= 3600 else f"~{est // 60}m",
        }
    # Also surface pipeline / model settings so the UI (Plan viewer) can show exactly what will be / was used.
    s = mv.settings_json or {}
    out["director_enabled"] = s.get("director_enabled", True)
    if s.get("planning_mode"):
        out["planning_mode"] = s.get("planning_mode")
    # Dedicated (usually small/fast) model used for the Director when generating per-cut prompts + treatment.
    # Defaults to a lightweight gemma suitable for structured JSON + visual storytelling (not necessarily the user's main chat/brain model).
    dm = s.get("director_model") or "gemma4:e4b"
    if _is_embedding_model(dm):  # avoid showing bad persisted values in UI
        dm = "gemma4:e4b"
    out["director_model"] = dm
    out["use_lora_consistency"] = s.get("use_lora_consistency", False)
    out["subject_ids"] = s.get("subject_ids") or []
    out["keyframe_model"] = stored_keyframe_model(s)
    out["i2v_model"] = _shown_i2v_model(s)
    for key in ("video_adapters", "video_text_encoder", "image_loras", "lyrics", "lip_sync_check"):
        if s.get(key):
            out[key] = s[key]
    if (s.get("sung_words") or {}).get("lyrics_match") is not None:
        out["lyrics_match"] = s["sung_words"]["lyrics_match"]
    if s.get("performance_enabled"):
        out["performance_enabled"] = True
        out["performance_model"] = _clip_models(s)[-1]
        out["performance_share"] = s.get("performance_share") or "some"
        out["vocal_stem"] = bool((s.get("vocal_stem") or {}).get("path"))
        out["singing_cuts"] = sum(1 for c in clips if c.get("kind") == "performance")
        if singing_to_render and "estimate" in out:
            out["estimate"]["singing_clips_to_generate"] = singing_to_render
            out["estimate"]["seconds_per_singing_clip"] = round(_seconds_per_singing_clip(raw_settings)[0], 1)
    try:
        from backend.services.video_model_registry import model_capabilities
        out["i2v_native_audio"] = bool((model_capabilities(out["i2v_model"]) or {}).get("audio_out"))
    except Exception:  # noqa: BLE001 — informational only
        out["i2v_native_audio"] = False
    # The rich visual treatment / short story the Director (acting as screenwriter) invented.
    # This is the creative foundation — per-cut prompts should advance this treatment.
    # This is the main defense against "every scene uses the identical repeated global prompt".
    treatment = s.get("director_treatment") or s.get("director_storyline")
    if treatment:
        out["director_treatment"] = treatment
    # The story the person wrote, shown as written next to the Director's version.
    if s.get("user_treatment"):
        out["user_treatment"] = s.get("user_treatment")
    # P0 diagnostics (story-arc plan): surface why we may have fallen back to global/identical
    # prompts (LLM unavailable, parse failure, recovery used, low distinctness after guard, etc.).
    # The UI (PlanViewer) can show a warning badge so the operator knows the arc is not fully active.
    if isinstance(s, dict) and s.get("director_diagnostics"):
        out["director_diagnostics"] = s.get("director_diagnostics")
    # The subjects and places the Director fixed for the whole video, and how
    # many of its batches the continuity review corrected.
    if isinstance(s, dict) and isinstance(s.get("continuity"), dict):
        out["continuity"] = s["continuity"]
    if s.get("source_photos"):
        out["source_photos"] = [n for n in s.get("source_photos") if mv_photos.resolve(n)]
        out["photo_person"] = s.get("photo_person")
        out["photo_description"] = s.get("photo_description")
    out["singer_pronoun"] = s.get("singer_pronoun")
    if s.get("song_analysis"):
        out["song_analysis"] = s.get("song_analysis")
    out["notes"] = s.get("notes") or ""
    out["tags"] = s.get("tags") or []
    out["updated_at"] = iso_db(mv.updated_at)
    out["progress"] = _progress_for(mv)
    drawing = storyboards_rendering(s)
    out["storyboard_generating"] = drawing and bool(s.get("storyboard_generating"))
    # The one cut whose picture is being redrawn, or None.
    run = s.get("storyboard_run") if drawing else None
    out["storyboard_redrawing"] = (run or {}).get("cut")
    if s.get("storyboard_error"):
        out["storyboard_error"] = s.get("storyboard_error")
    return out



@bp.post("/photos")
def upload_photo():
    """Store one photo of the person a video will star; answers with the name
    to send as ``settings.source_photos`` when the video is created."""
    upload = request.files.get("file")
    if upload is None:
        return jsonify({"error": "Send the picture as a form file named 'file'."}), 400
    try:
        saved = mv_photos.save_upload(upload.stream)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({**saved, "url": f"/api/music-video/photos/{saved['name']}",
                    "engine": mv_photos.installed_engine()}), 201


@bp.get("/photos/<name>")
def get_photo(name):
    path = mv_photos.resolve(name)
    if not path:
        return jsonify({"error": "photo not found"}), 404
    return send_file(path, mimetype="image/png")


@bp.get("/keyframe-models")
def keyframe_models():
    """The keyframe models, whether each is installed here, and the one a new
    project opens on: the first installed one, in the order they are listed."""
    rows = keyframe_model_rows()
    try:
        from backend.services import lip_sync_score
        lip_sync_block = lip_sync_score.unavailable_reason()
    except Exception as e:  # noqa: BLE001 - the keyframe list is what the page came for
        lip_sync_block = str(e)
    return jsonify({"success": True, "models": rows, "default": default_keyframe_model(rows),
                    # Why "Check lip sync" cannot be switched on here, or null.
                    "lip_sync_check_unavailable": lip_sync_block})

@bp.post("/install-melt")
def install_melt():
    """Install melt, which assembles the finished video, at a person's press.
    The install itself is the Video Editor's (video_editor_api.install_editor_tool),
    which serves the same press on its own page at /api/video-editor/install-melt."""
    from backend.api.video_editor_api import install_editor_tool
    from backend.services import music_video_service
    return install_editor_tool("melt", installed=lambda: music_video_service.melt_problem() is None)


def _template_for_this_machine(template: dict) -> tuple[dict, list[str]]:
    """A checked template with the models this machine lacks replaced by ones
    it has, and a sentence for each replacement or missing install. Only the
    settings a template may carry come back."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, resolve_active_video_model
    settings = template_settings(template.get("settings"))
    notices: list[str] = []

    def video_name(model_id: str) -> str:
        return (VIDEO_MODEL_REGISTRY.get(model_id) or {}).get("name") or model_id

    named = str(settings.get("i2v_model") or "").strip()
    if named:
        _, problem = resolve_active_video_model("i2v", named, surface="music-video", comfyui_down_ok=True)
        if problem:
            for key in ("i2v_model", "i2v_engine", "i2v_steps", "i2v_width", "i2v_height"):
                settings.pop(key, None)
            other, _ = resolve_active_video_model("i2v", None, surface="music-video", comfyui_down_ok=True)
            if other and named not in VIDEO_MODEL_REGISTRY:
                settings["i2v_model"] = other
                notices.append(f"The template's video model, {named}, is not one this Guaardvark has. "
                               f"{video_name(other)} will be used instead.")
            elif other:
                settings["i2v_model"] = other
                notices.append(f"The template's video model, {video_name(named)}, is not ready on this machine. "
                               f"{video_name(other)} will be used instead; install {video_name(named)} in "
                               "Manage Video Models and load the template again to use it.")
            else:
                notices.append(f"The template's video model, {video_name(named)}, is not ready on this machine and "
                               "no other video model is installed. Install one in Manage Video Models before "
                               "creating the video.")

    named = str(settings.get("keyframe_model") or "").strip().lower()
    if named:
        rows = keyframe_model_rows()
        row = next((r for r in rows if r["id"] == named), None)
        if row is None or row["installed"] is False:
            label = row["name"] if row else named
            ready = next((r for r in rows if r["installed"]), None)
            if ready:
                settings["keyframe_model"] = ready["id"]
                for key in ("keyframe_steps", "still_width", "still_height"):
                    settings.pop(key, None)
                notices.append(f"The template's keyframe model, {label}, is not installed here. {ready['name']} "
                               "will draw the keyframes instead.")
            elif row is None:
                settings.pop("keyframe_model", None)
                notices.append(f"The template's keyframe model, {label}, is not one this Guaardvark has. "
                               "The default keyframe model will be used.")
            else:
                notices.append(f"The template's keyframe model, {label}, is not installed here. Create will "
                               "offer to install it before anything is made.")

    if settings.get("performance_enabled"):
        problem = _singer_install_problem(settings)
        if problem:
            for key in [k for k in settings if k.startswith("performance_")] + ["lip_sync_check"]:
                settings.pop(key, None)
            notices.append(f"The template has a singer on camera, which cannot be made here yet: {problem} "
                           "Until then the video is made without singing cuts.")
    if settings.get("lip_sync_check"):
        from backend.services import lip_sync_score
        reason = lip_sync_score.unavailable_reason()
        if reason:
            settings.pop("lip_sync_check", None)
            notices.append(f"The template checks lip sync, which is not available here: {reason}")
    return {**template, "settings": settings}, notices


def _checked_template(raw) -> tuple[dict | None, list[str], tuple | None]:
    """(template fit for this machine, notices, None), or (None, [], a 400
    saying what is wrong with the file)."""
    from backend.services import video_project_registry as registry
    template, problem = registry.check_template(raw, expect=MusicVideo.KIND)
    problem = problem or template_settings_problem(template["settings"])
    if problem:
        return None, [], (jsonify({"error": problem}), 400)
    template, notices = _template_for_this_machine(template)
    return template, notices, None


@bp.post("/template/check")
def check_template():
    """Read a template file before anything is created from it.

    Body: the template. Answers ``{"template", "notices", "cuts"}``: the
    template with models this machine lacks replaced, and a sentence for each
    replacement; 400 with ``error`` when the file cannot be used."""
    template, notices, refusal = _checked_template(request.get_json(silent=True))
    if refusal:
        return refusal
    return jsonify({"template": template, "notices": notices, "cuts": len(template["cuts"])})


@bp.get("/<int:mv_id>/template")
def music_video_template(mv_id):
    """The video as a template file: its look, settings and cut prompts,
    without the song, the cast or anything that names this machine."""
    from backend.services import video_project_registry as registry
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    try:
        template = registry.build_template(MusicVideo.KIND, template_of(mv))
    except ValueError as e:
        return jsonify({"error": str(e)}), 409
    response = jsonify(template)
    response.headers["Content-Disposition"] = f'attachment; filename="{registry.template_file_name(mv.name)}"'
    return response


@bp.post("")
def create():
    body = request.get_json(silent=True) or {}
    # template: a loaded template file. Its name, look and settings stand in
    # for whatever the request leaves out, and its cut prompts are laid over
    # the song's cuts once the song has been read.
    template, template_notices = None, []
    if body.get("template") is not None:
        template, template_notices, refusal = _checked_template(body["template"])
        if refusal:
            return refusal
    name = (body.get("name") or (template or {}).get("name") or "").strip()
    song_document_id = body.get("song_document_id")
    style_prompt = (body.get("style_prompt") or (template or {}).get("style_prompt") or "").strip()
    project_id = body.get("project_id")
    settings = body.get("settings") or {}
    if not isinstance(settings, dict):
        return jsonify({"error": "settings must be an object"}), 400
    if template:
        settings = {**template["settings"], **settings}
        if template["cuts"]:
            settings[PENDING_TEMPLATE_KEY] = {"cuts": template["cuts"], "continuity": template.get("continuity"),
                                              "style_prompt": template["style_prompt"]}
    # User-provided treatment / short story takes precedence as the creative source
    if body.get("user_treatment"):
        if not isinstance(body["user_treatment"], str):
            return jsonify({"error": "user_treatment must be text"}), 400
        settings["user_treatment"] = body.get("user_treatment").strip()
        settings["director_treatment"] = body.get("user_treatment").strip()  # seed the visible treatment

    if not name or not style_prompt or not song_document_id:
        return jsonify({"error": "name, song_document_id and style_prompt are required"}), 400
    lora_problem = explicit_lora_problem(settings)
    if lora_problem:
        return jsonify({"error": lora_problem}), 400
    singer_problem = _singer_install_problem(settings)
    if singer_problem:
        return jsonify({"error": singer_problem}), 400
    if "source_photos" in settings:
        if not isinstance(settings["source_photos"], list):
            return jsonify({"error": "source_photos must be a list of uploaded photo names"}), 400
        settings["source_photos"] = mv_photos.clean_names(settings["source_photos"])
        if not settings["source_photos"]:
            return jsonify({"error": "The photos are no longer on this machine; add them again."}), 400
        photo_problem = mv_photos.install_problem(settings)
        if photo_problem:
            return jsonify({"error": photo_problem}), 400
        if settings.get("performance_enabled"):
            # The photo is of the singer: they sing most of the song, in takes as
            # long as the phrases, unless the request says otherwise.
            settings.setdefault("performance_share", "most")
            settings.setdefault("performance_long_takes", True)
    if settings.get("singer_pronoun") not in (None, *SINGER_PRONOUNS):
        return jsonify({"error": f"singer_pronoun must be one of {', '.join(SINGER_PRONOUNS)}"}), 400
    if not settings.get("keyframe_model"):
        settings["keyframe_model"] = default_keyframe_model()
    blocked = (_comfyui_blocked() or _keyframes_blocked(settings, 400)
               or _assembly_blocked("create the video again"))
    if blocked:
        return blocked

    from backend.services.video_model_registry import resolve_active_video_model
    explicit_i2v = (settings.get("i2v_model") or "").strip() or None
    # Analysis needs no GPU; the storyboard and render stages start ComfyUI themselves.
    picked, resolve_err = resolve_active_video_model(
        "i2v", explicit_i2v, surface="music-video", comfyui_down_ok=True,
    )
    if resolve_err:
        return jsonify({"error": resolve_err}), 400
    settings["i2v_model"] = picked
    choice_problem = (_store_video_choices(settings, settings)
                      or _image_lora_problem(settings, settings.get("image_loras"))
                      or _store_lip_sync_settings(settings, dict(settings)))
    if choice_problem:
        return jsonify({"error": choice_problem}), 400
    from backend.services import image_lora_choices
    image_lora_choices.store(settings, settings.get("image_loras"))

    if project_id in ("", None):
        project_id = None
    if project_id is not None:
        try:
            project_id = int(project_id)
        except (TypeError, ValueError):
            return jsonify({"error": "project_id must be an integer"}), 400
        if db.session.get(Project, project_id) is None:
            return jsonify({"error": f"project_id {project_id} not found"}), 400

    song_path = _resolve_song(song_document_id)
    if not song_path:
        return jsonify({"error": f"song_document_id {song_document_id} not found on disk"}), 400

    svc = MusicVideoService(db.session)
    mv = svc.create(
        name=name, song_document_id=song_document_id, song_path=song_path,
        style_prompt=style_prompt, project_id=project_id, settings=settings,
        check_keyframe_model=False,  # refused above, with what the page needs to install it
    )

    # Kick the pipeline: draft → analyzing, then dispatch the analyzer. A dispatch
    # failure is reported, not fatal: the row exists and boot resume_all picks it up.
    dispatch = {}
    if svc.advance_if_predecessor(mv.id, expected_predecessor="draft"):
        dispatch = dispatch_report(svc.try_dispatch(mv.id, "analyzer"))
        db.session.refresh(mv)

    notices = {"template_notices": template_notices} if template else {}
    return jsonify({**_mv_dict(mv), **dispatch, **notices}), 201


@bp.get("")
def list_music_videos():
    q = MusicVideo.query
    pid = request.args.get("project_id")
    if pid is not None:
        if pid in ("", "none", "null"):
            q = q.filter(MusicVideo.project_id.is_(None))
        else:
            try:
                q = q.filter(MusicVideo.project_id == int(pid))
            except ValueError:
                return jsonify({"error": "project_id must be an integer or 'none'"}), 400
    rows = q.order_by(MusicVideo.created_at.desc()).all()
    return jsonify({"music_videos": [_mv_dict(mv) for mv in rows]})


@bp.get("/<int:mv_id>")
def get_music_video(mv_id):
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    return jsonify(_mv_dict(mv))


@bp.delete("/<int:mv_id>")
def delete_music_video(mv_id):
    """Clear one music video from the log.

    Removes the MusicVideo row only — the rendered output Document (if any) and
    any uploaded song are left intact; this just clears the generation entry the
    operator sees in the list.
    """
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    db.session.delete(mv)
    db.session.commit()
    return jsonify({"deleted": mv_id})


@bp.delete("")
def clear_music_videos():
    """Bulk-clear music videos from the log.

    Default: only terminal entries (``complete`` or ``failed*``) — the safe
    "clear finished" sweep. Pass ``?all=true`` to clear every entry regardless
    of stage (still leaves output Documents on disk).
    """
    clear_all = (request.args.get("all") or "").lower() in ("1", "true", "yes")
    rows = MusicVideo.query.all()

    def _is_terminal(mv: MusicVideo) -> bool:
        status = (mv.status or "")
        return (
            mv.current_stage == "complete"
            or status.startswith("failed")
            or status.startswith("cancelled")
            or mv.current_stage == "cancelled"
        )

    targets = rows if clear_all else [mv for mv in rows if _is_terminal(mv)]
    deleted = [mv.id for mv in targets]
    for mv in targets:
        db.session.delete(mv)
    db.session.commit()
    return jsonify({"deleted": deleted, "count": len(deleted)})


@bp.post("/<int:mv_id>/approve")
def approve(mv_id):
    """Cost gate: release per-clip generation only on explicit operator approval."""
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    if mv.current_stage != "awaiting_approval":
        return jsonify({
            "error": f"music_video is at stage '{mv.current_stage}', not awaiting_approval"
        }), 409
    if not (mv.cut_plan and len(mv.cut_plan) > 0):
        return jsonify({
            "error": "Song analysis is not complete yet — use Continue & Analyze first."
        }), 409
    blocked = _comfyui_blocked() or _assembly_blocked("approve again")
    if blocked:
        return blocked
    needs_keyframe = any(
        c.get("status") != "cancelled"
        and not (c.get("storyboard_path") and os.path.exists(c["storyboard_path"]))
        for c in (mv.clips or []))
    blocked = _keyframes_blocked(mv.settings_json) if needs_keyframe else None
    if blocked:
        return blocked

    # LoRA/Comfy preflight+clamp resumed (P1-5/P3-12 media items from team audit; was WIP
    # after phase-map/flux wiring). Now consistent with clip path + generator helper.
    try:
        vg = get_video_generator()
        if not getattr(vg, "service_available", True):
            vg.service_available = vg._check_comfyui_connection() if hasattr(vg, "_check_comfyui_connection") else False
        if not getattr(vg, "service_available", True):
            return jsonify({"error": "ComfyUI not reachable; cannot release music-video generation. Start ComfyUI."}), 503
    except Exception as _pf:
        log.warning(f"Music-video preflight soft-failed (proceeding): {_pf}")

    svc = MusicVideoService(db.session)
    dispatch = {}
    snapshot = MusicVideoRevision(music_video_id=mv.id, reason="approve", label="Approved plan",
                                  snapshot=snapshot_of(mv))
    if svc.advance_if_predecessor(mv_id, expected_predecessor="awaiting_approval"):
        # Saved only by the request that moved the video on, so a double click
        # keeps one version.
        _store_revision(mv, snapshot)
        _queue_changed_cuts(mv)
        dispatch = dispatch_report(svc.try_dispatch(mv_id, "clip_generator"))
        db.session.refresh(mv)

    return jsonify({**_mv_dict(mv), **dispatch})


# --- Cuts a quality check held -----------------------------------------------
# A flagged cut waits for a person (video_consistency_metrics.QUALITY_FLAG_OUTCOME):
# keep it, or render it again. Nothing re-renders on its own.

def _off_voice(cut: dict) -> bool:
    """A rendered singing cut whose mouth the lip-sync score found off the voice."""
    from backend.services.lip_sync_score import OFF_VOICE
    return cut.get("status") == "done" and (cut.get("lip_sync") or {}).get("state") in OFF_VOICE


def _held_cut(mv_id: int, idx: int, off_voice_too: bool = False):
    """(music video, a copy of its clips, the held cut, None), or Nones and an
    error response when there is no such held cut. ``off_voice_too`` also
    accepts a rendered cut whose lip sync is off the voice."""
    import copy
    from backend.services.video_consistency_metrics import NEEDS_REVIEW
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return None, None, None, (jsonify({"error": "not_found"}), 404)
    clips = copy.deepcopy(mv.clips or [])
    cut = next((c for c in clips if c.get("index") == idx), None)
    if cut is None:
        return None, None, None, (jsonify({"error": f"cut {idx} not found"}), 404)
    held = cut.get("status") == "done" and (cut.get("review") or {}).get("state") == NEEDS_REVIEW
    if not (held or (off_voice_too and _off_voice(cut))):
        return None, None, None, (jsonify({"error": f"cut {idx} is not held for review"}), 409)
    return mv, clips, cut, None


def _generator_idle(mv: MusicVideo) -> bool:
    """No cut is waiting to render, so no clip-generator chain is running: the
    generator stops when nothing is pending (held cuts wait for a person). A
    chain that died with work pending is picked up by the boot-time resume."""
    s = mv.settings_json or {}
    return not any(clip_needs_render(c, s, mv.style_prompt) for c in (mv.clips or []))


def _continue_generation(mv: MusicVideo, was_idle: bool) -> dict:
    """Let the clip generator pick up again: it renders what is pending and
    assembles once no cut is pending or held. Only when it had stopped
    (``was_idle``, read before the change): a running chain reaches the change
    itself, and a second chain would render beside it."""
    if mv.current_stage != "generating" or not was_idle:
        return {}
    return dispatch_report(MusicVideoService(db.session).try_dispatch(mv.id, "clip_generator"))


def _queue_changed_cuts(mv: MusicVideo) -> None:
    """Send done cuts whose inputs changed back to pending, so what the meter and
    the list show as rendered is what the video will use."""
    import copy
    s = mv.settings_json or {}
    clips = copy.deepcopy(mv.clips or [])
    changed = False
    for c in clips:
        if c.get("status") == "done" and clip_needs_render(c, s, mv.style_prompt):
            c.update({"status": "pending", "quality": None, "review": None})
            changed = True
    if changed:
        mv.clips = clips
        db.session.commit()


@bp.post("/<int:mv_id>/cut/<int:idx>/approve")
def approve_held_cut(mv_id, idx):
    """Keep a held cut as rendered; the video is assembled once none is held."""
    from datetime import datetime
    mv, clips, cut, err = _held_cut(mv_id, idx)
    if err:
        return err
    was_idle = _generator_idle(mv)
    cut["review"] = {**cut["review"], "state": "approved", "approved_at": datetime.now().isoformat()}
    mv.clips = clips
    db.session.commit()
    dispatch = _continue_generation(mv, was_idle)
    db.session.refresh(mv)
    return jsonify({**_mv_dict(mv), **dispatch})


@bp.post("/<int:mv_id>/cut/<int:idx>/rerender")
def rerender_held_cut(mv_id, idx):
    """Render a held cut again, or a singing cut whose lip sync is off the
    voice; the new render is checked like the first and takes another seed.

    While the video renders, the cut joins the queue. On a finished video the
    one cut is rendered and the video assembled again; the earlier render
    stays in the library and in the version saved here."""
    mv, clips, cut, err = _held_cut(mv_id, idx, off_voice_too=True)
    if err:
        return err
    finished = mv.current_stage == "complete" and not _is_busy(mv)
    if mv.current_stage != "generating" and not finished:
        return jsonify({"error": f"music_video is at stage '{mv.current_stage}', not generating or complete"}), 409
    if (mv.status or "").startswith("failed"):
        return jsonify({"error": "this video's render failed; use Edit & Re-render Changes to pick it up again"}), 409
    blocked = _comfyui_blocked()
    if blocked:
        return blocked
    if finished:
        blocked = _assembly_blocked("render the cut again")
        if blocked:
            return blocked
        _save_revision(mv, reason="rerender", label=f"Before re-rendering cut {idx}")
    was_idle = finished or _generator_idle(mv)
    cut.update({
        "status": "pending", "clip_path": None, "quality": None, "review": None,
        "rerenders": int(cut.get("rerenders") or 0) + 1,
    })
    cut.pop("lip_sync", None)
    mv.clips = clips
    if finished:
        mv.current_stage = "generating"
        mv.status = "generating"
        mv.error_blob = None
    db.session.commit()
    if finished:
        MusicVideoService(db.session).stamp_stage(mv_id, "generating")
    dispatch = _continue_generation(mv, was_idle)
    db.session.refresh(mv)
    return jsonify({**_mv_dict(mv), **dispatch})


@bp.post("/<int:mv_id>/reassemble")
def reassemble(mv_id):
    """Assemble the final video again from the clips already rendered.

    For a video whose assembly failed, or that finished without a playable
    output; no clip is rendered again."""
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    if not (mv.current_stage == "complete" or (mv.status or "") == "failed_assembling"):
        return jsonify({"error": f"music_video is at stage '{mv.current_stage}', not complete or failed in assembly"}), 409
    clips = [c for c in (mv.clips or []) if c.get("status") != "cancelled"]
    missing = [c.get("index") for c in clips
               if not (c.get("status") == "done" and c.get("clip_path") and os.path.exists(c["clip_path"]))]
    if missing or not clips:
        return jsonify({"error": f"cuts {missing} have no rendered clip on disk; re-plan to render them"}), 409
    if held_cuts(clips):
        return jsonify({"error": "a cut is held for review"}), 409
    blocked = _assembly_blocked("assemble again")
    if blocked:
        return blocked
    _save_revision(mv, reason="reassemble", label="Before re-assembly")
    mv.current_stage = "assembling"
    mv.status = "assembling"
    mv.output_document_id = None
    mv.error_blob = None
    db.session.commit()
    MusicVideoService(db.session).stamp_stage(mv_id, "assembling")
    warning = MusicVideoService(db.session).try_dispatch(mv_id, "assembler")
    db.session.refresh(mv)
    return jsonify({**_mv_dict(mv), **dispatch_report(warning)})


# --- Pre-approval plan inspection & editing -------------------------------

@bp.post("/<int:mv_id>/plan")
def update_plan(mv_id):
    """Accept operator edits to the per-cut prompts (and optionally global style).

    Body: { "prompts": { "<index>": "new visual prompt text", ... }, "style_prompt"?: "...",
            "video_adapters"?: [{"id", "strength"?}], "video_text_encoder"?: "<id>",
            "image_loras"?: [{"id", "strength"?}], "lyrics"?: "<pasted lyrics>",
            "lip_sync_check"?: bool }
    Only allowed while the video is parked at awaiting_approval (before any GPU work).
    The edited prompts will be used when generation starts.
    """
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    if mv.current_stage != "awaiting_approval":
        return jsonify({
            "error": f"plan edits only allowed at 'awaiting_approval', currently '{mv.current_stage}'"
        }), 409

    body = request.get_json(silent=True) or {}
    svc = MusicVideoService(db.session)

    # Optional global style tweak
    new_style = body.get("style_prompt")
    if isinstance(new_style, str) and new_style.strip():
        mv.style_prompt = new_style.strip()

    # Per-clip prompt patches: support both {prompts: {0: ".." }} and {clips: [{index, prompt}, ...]}
    prompt_updates: dict[int, str] = {}
    if isinstance(body.get("prompts"), dict):
        for k, v in body["prompts"].items():
            if len(str(v or "")) > MAX_PROMPT_CHARS:
                return jsonify({"error": f"cut {k}: a prompt can be at most {MAX_PROMPT_CHARS} characters"}), 400
            try:
                prompt_updates[int(k)] = str(v or "")
            except (ValueError, TypeError):
                pass
    if isinstance(body.get("clips"), list):
        for item in body["clips"]:
            if isinstance(item, dict):
                try:
                    idx = int(item.get("index"))
                    prompt_updates[idx] = str(item.get("prompt") or "")
                except (ValueError, TypeError):
                    pass

    updated = svc.update_clip_prompts(mv_id, prompt_updates)

    # The LoRAs and text encoder for the clips; cuts whose model they reach
    # go stale by their input hash and render again on approval.
    if "video_adapters" in body or "video_text_encoder" in body:
        s = dict(mv.settings_json or {})
        choice_problem = _store_video_choices(s, body)
        if choice_problem:
            return jsonify({"error": choice_problem}), 400
        mv.settings_json = s

    # Pasted lyrics re-time the sung words already heard on the stem; the
    # switch decides whether the next singing renders are corrected by their score.
    if "lyrics" in body or "lip_sync_check" in body:
        s = dict(mv.settings_json or {})
        setting_problem = _store_lip_sync_settings(s, body)
        if setting_problem:
            return jsonify({"error": setting_problem}), 400
        if "lyrics" in body and s.get("sung_words"):
            from backend.services import music_video_lyrics
            s["sung_words"] = music_video_lyrics.with_lyrics(s["sung_words"], s.get("lyrics"))
        mv.settings_json = s

    # The image LoRAs of the keyframes. Cuts that follow the video's list lose
    # their storyboard, which is drawn again with the new list.
    if "image_loras" in body:
        from backend.services import image_lora_choices
        s = dict(mv.settings_json or {})
        choice_problem = _image_lora_problem(s, body.get("image_loras"))
        if choice_problem:
            return jsonify({"error": choice_problem}), 400
        before = s.get(image_lora_choices.IMAGE_LORAS_KEY) or []
        image_lora_choices.store(s, body.get("image_loras"))
        if before != (s.get(image_lora_choices.IMAGE_LORAS_KEY) or []):
            import copy
            clips = copy.deepcopy(mv.clips or [])
            for c in clips:
                if not isinstance(c.get("image_loras"), list) and c.get("storyboard_path"):
                    c["storyboard_path"] = None
                    c.pop("storyboard_variation", None)
            mv.clips = clips
        mv.settings_json = s

    # Support editing the treatment / story directly (user pasted or refined the creative treatment)
    if "treatment" in body and isinstance(body["treatment"], str):
        s = dict(mv.settings_json or {})
        s["user_treatment"] = body["treatment"].strip()
        # Also update the active director_treatment so the plan shows the user version
        s["director_treatment"] = body["treatment"].strip()
        mv.settings_json = s

    if updated is None:
        # Shouldn't happen because we checked stage above, but be defensive.
        updated = mv
    # The style and treatment edits above are only on the row so far; a refresh
    # without this commit reloads the old values and drops them.
    db.session.commit()
    db.session.refresh(updated)
    return jsonify(_mv_dict(updated))


def _restart_analysis(mv_id: int) -> tuple[MusicVideo | None, str | None]:
    """Move a music video back to analyzing and dispatch the analyzer agent.
    Returns the row and, when the analyzer was not queued, why."""
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return None, None
    mv.current_stage = "analyzing"
    mv.status = "analyzing"
    mv.error_blob = None
    if not (mv.cut_plan and len(mv.cut_plan) > 0):
        mv.cut_plan = None
        mv.clips = []
    db.session.commit()
    MusicVideoService(db.session).stamp_stage(mv_id, "analyzing")
    warning = MusicVideoService(db.session).try_dispatch(mv_id, "analyzer")
    db.session.refresh(mv)
    return mv, warning


@bp.post("/<int:mv_id>/analyze")
def start_analysis(mv_id):
    """(Re)start song analysis on an existing music video job.

    Use when a job was created but analysis never finished (e.g. plugin was
    disabled), failed during analyzing, or is stuck at awaiting_approval with
    no cut plan. Preserves name, song, style, and settings_json.
    """
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404

    stage = mv.current_stage or ""
    status = mv.status or ""
    has_plan = bool(mv.cut_plan and len(mv.cut_plan) > 0)

    if stage in ("generating", "assembling"):
        return jsonify({"error": f"Cannot analyze while at stage '{stage}'"}), 409

    if stage == "analyzing" and status == "analyzing" and not has_plan:
        warning = MusicVideoService(db.session).try_dispatch(mv_id, "analyzer")
        db.session.refresh(mv)
        return jsonify({**_mv_dict(mv), **dispatch_report(warning)})

    needs_analysis = (
        not has_plan
        or stage == "draft"
        or status.startswith("failed")
        or status == "cancelled"
        or stage == "cancelled"
    )
    if not needs_analysis:
        return jsonify({
            "error": "Analysis already complete — approve the plan or use re-plan to re-render."
        }), 409

    mv, warning = _restart_analysis(mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    return jsonify({**_mv_dict(mv), **dispatch_report(warning)})


@bp.post("/<int:mv_id>/replan")
def replan(mv_id):
    """Reset a terminal music video (complete or failed) back to awaiting_approval
    with its existing plan, treatment, and settings intact. This lets the user
    re-edit the treatment/prompts or just re-render (e.g. different seeds or model choices)
    without losing the creative work.
    """
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404

    has_plan = bool(mv.cut_plan and len(mv.cut_plan) > 0)
    if not has_plan:
        mv, warning = _restart_analysis(mv_id)
        if mv is None:
            return jsonify({"error": "not_found"}), 404
        return jsonify({**_mv_dict(mv), **dispatch_report(warning)})

    if not (mv.current_stage in ("complete",) or (mv.status or "").startswith("failed") or (mv.status or "") == "cancelled" or mv.current_stage == "cancelled"):
        return jsonify({
            "error": f"replan only allowed on complete, failed, or cancelled videos, current stage is '{mv.current_stage}'"
        }), 409

    # Reset generation state but keep the plan + treatment + settings
    mv.current_stage = "awaiting_approval"
    mv.status = "awaiting_approval"
    mv.output_document_id = None
    mv.error_blob = None

    # deepcopy: clips is a plain db.JSON column (not MutableList); mutating the
    # same list object in place is not seen as dirty and won't persist on commit.
    import copy
    clips = copy.deepcopy(mv.clips or [])
    for c in clips:
        c["clip_path"] = None
        c["status"] = "pending"
        # The checks described the render that is gone.
        for stale in ("quality", "review", "lip_sync"):
            c.pop(stale, None)
        # Keep storyboard_path if present (for the storyboard-first review flow)
    mv.clips = clips

    db.session.commit()
    MusicVideoService(db.session).stamp_stage(mv_id, "awaiting_approval")
    db.session.refresh(mv)
    return jsonify(_mv_dict(mv))


@bp.post("/<int:mv_id>/cancel")
def cancel_music_video(mv_id):
    """Stop what the video is doing (MusicVideoService.cancel). ``cancelled`` in
    the answer says what: "storyboards" (the pictures being drawn; the finished
    ones and the plan stay) or "video". Body ``{"only": "storyboards"}`` stops
    pictures and never the video; 409 when none are being drawn."""
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    only = (request.get_json(silent=True) or {}).get("only")
    if only not in (None, "storyboards"):
        return jsonify({"error": f"cannot cancel only '{only}'"}), 400
    what = MusicVideoService(db.session).cancel(mv_id, only=only)
    if what is None and only:
        return jsonify({"error": "no storyboard pictures are being drawn"}), 409
    if what is None:
        return jsonify({"error": f"Cannot cancel at stage '{mv.current_stage}'"}), 409
    db.session.refresh(mv)
    return jsonify({**_mv_dict(mv), "cancelled": what})


@bp.get("/<int:mv_id>/storyboard/<int:idx>")
def get_mv_storyboard(mv_id, idx):
    """Serve a generated storyboard still for a cut (used in the plan review UI for the storyboard-first flow)."""
    mv = db.session.get(MusicVideo, mv_id)
    if not mv or not mv.clips:
        return jsonify({"error": "not found"}), 404
    from backend.services.document_path_resolver import servable_file
    for c in (mv.clips or []):
        if int(c.get("index", -1)) == int(idx):
            sp = servable_file(c["storyboard_path"]) if c.get("storyboard_path") else None
            if sp is not None:
                return send_file(sp, mimetype="image/png")
    return jsonify({"error": "storyboard not found for this cut"}), 404


@bp.get("/<int:mv_id>/clip/<int:idx>")
def get_mv_clip(mv_id, idx):
    """Serve a cut's rendered clip, so a cut held for review can be watched before it is
    approved or rendered again."""
    mv = db.session.get(MusicVideo, mv_id)
    if not mv or not mv.clips:
        return jsonify({"error": "not found"}), 404
    from backend.services.document_path_resolver import servable_file
    for c in (mv.clips or []):
        if int(c.get("index", -1)) == int(idx):
            cp = servable_file(c["clip_path"]) if c.get("clip_path") else None
            if cp is not None:
                return send_file(cp, mimetype="video/mp4", conditional=True)
    return jsonify({"error": "no rendered clip for this cut"}), 404


@bp.post("/<int:mv_id>/generate-storyboards")
def generate_storyboards(mv_id):
    """Dispatch async storyboard keyframe generation for all cuts (thumbnails-first review)."""
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    if mv.current_stage != "awaiting_approval":
        return jsonify({"error": f"storyboard generation only from awaiting_approval (plan approved), current={mv.current_stage}"}), 409

    body = request.get_json(silent=True) or {}
    force = (
        request.args.get("force", "").lower() in ("1", "true", "yes")
        or bool(body.get("force"))
    )

    settings = dict(mv.settings_json or {})
    blocked = _comfyui_blocked() or _keyframes_blocked(settings)
    if blocked:
        return blocked
    if storyboards_rendering(settings):
        return jsonify({"error": "storyboard generation already in progress"}), 409

    run_id = start_storyboard_run(settings)
    mv.settings_json = settings
    db.session.commit()

    from backend.celery_app import celery
    from backend.celery_dispatch import TaskNotStarted
    try:
        task = celery.send_task("music_video.run_storyboard_generator", args=[mv_id, force, run_id])
    except TaskNotStarted as e:
        # Nothing will close the run, which would lock the button for the TTL.
        settings = dict(mv.settings_json or {})
        end_storyboard_run(settings, error=str(e))
        mv.settings_json = settings
        db.session.commit()
        raise
    return jsonify({
        "task_id": task.id,
        "mv_id": mv_id,
        "status": "dispatched",
        **_mv_dict(mv),
    }), 202


@bp.post("/<int:mv_id>/regen-storyboard/<int:idx>")
def regen_mv_storyboard(mv_id, idx):
    """Re-generate a single storyboard still (for the review step before full video render).
    Optional body: { "prompt": "override prompt for this cut" }
    """
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None or mv.current_stage != "awaiting_approval":
        return jsonify({"error": "only allowed during plan/storyboard review"}), 409
    if storyboards_rendering(mv.settings_json):
        return jsonify({"error": "storyboard pictures of this video are already being drawn"}), 409
    blocked = _comfyui_blocked() or _keyframes_blocked(mv.settings_json)
    if blocked:
        return blocked

    from backend.services.plugin_bridge import ensure_plugins_for_stage
    ensure_plugins_for_stage("music-video", "storyboard")

    # Signal the GPU/memory orchestrator (see comment in generate_storyboards).
    try:
        from backend.services.plugin_bridge import prepare_plugins_for_route
        prepare_plugins_for_route("/music-video/storyboard")
    except Exception:
        log.warning("Failed to prepare plugins for music-video storyboard regen (non-fatal)", exc_info=True)  # noqa: BLE001

    body = request.get_json(silent=True) or {}
    prompt_override = body.get("prompt")

    s = _settings_for_mv(mv)
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    from backend.tasks.music_video_tasks import (
        _clip_dir, _keyframe_cast_context, _keyframe_lora_strength, _keyframe_vram_mb,
        _finish_storyboard_run, _render_stills_keyframe, _save_storyboard, _storyboard_gpu_wait_s,
        _storyboard_job_opened, _zimage_keyframes,
    )
    from backend.services import footer_jobs
    from backend.services.gpu_resource_policy import GpuWaitStopped, RenderStopped
    import copy

    clips = copy.deepcopy(mv.clips or [])
    target = None
    for c in clips:
        if int(c.get("index", -1)) == int(idx):
            target = c
            break
    if not target:
        return jsonify({"error": "cut not found"}), 404

    prompt = prompt_override or target.get("prompt") or mv.style_prompt
    try:
        out_dir = _clip_dir(mv.id)
    except Exception:
        from pathlib import Path
        out_dir = Path("data/outputs/videos") / f"music_video_{mv_id}" / "clips"  # fallback; non-fatal per bare-excepts audit (infra/security)
        out_dir.mkdir(parents=True, exist_ok=True)

    # Support optional "variation" for different outputs with the same prompt.
    # If provided, we add it to the base seed so the user (or UI) can request
    # variations without editing the prompt text itself.
    variation = body.get("variation", 0) or 0
    try:
        variation = int(variation)
    except (TypeError, ValueError):
        variation = 0

    # Cast: raw scene prompt + subject_ids; identity core applied in render_character_still.
    kf_lora_strength = _keyframe_lora_strength(s)
    try:
        kf_loras, kf_sids, kf_prompt = _keyframe_cast_context(mv, s, prompt, cut=target)
        from backend.tasks.music_video_tasks import _image_lora_still_size, _keyframe_image_loras
        kf_extras, kf_prompt = _keyframe_image_loras(s, target, kf_loras, kf_prompt)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    still_path = str(out_dir / f"storyboard_{idx}.drawing.png")
    settings = dict(mv.settings_json or {})
    run_id = start_storyboard_run(settings, cut=int(idx))
    mv.settings_json = settings
    db.session.commit()

    def draw():
        # A redraw answers an open request, so it waits for the GPU only briefly
        # before the busy answer below.
        with gpu_session_when_free(
                JobKind.VIDEO_RENDER, f"mv_storyboard_{mv_id}_{idx}",
                wait_s=min(_REDRAW_GPU_WAIT_S, _storyboard_gpu_wait_s()),
                evict_ollama=True, free_comfyui=True,
                vram_estimate_mb=_keyframe_vram_mb(s, 11000),
                require_fit=True, cross_process=True):
            if mv_photos.source_photos(s):
                mv_photos.keyframe(
                    s, target, prompt, still_path, seed=3000 + int(idx) + variation,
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
                    seed=3000 + int(idx) + variation,
                    output_path=still_path,
                    lora_strength=s.get("keyframe_lora_strength"),  # unset: shared out when stacked
                    keep_pipeline=False,
                    extra_loras=kf_extras or None,
                )
                if (still.metadata or {}).get("stopped"):
                    raise RenderStopped(still.error or "stopped")
                if not still.success:
                    raise RuntimeError(still.error or "storyboard regen failed")
            elif stills_keyframe_model(s.get("keyframe_model")):
                _render_stills_keyframe(
                    mv, s, kf_prompt, output_path=still_path, seed=3000 + int(idx) + variation,
                )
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
                    seed=3000 + int(idx) + variation,
                    steps=s.get("keyframe_steps") or 20,
                    model=s.get("keyframe_model"),
                )
            # Free ComfyUI VRAM after the still so any follow-up video work
            # (or other users) gets a clean card.
            free_comfyui_vram()

    stopped, refusal = False, None
    # The entry is what a cancel stops; opened here so it also ends the wait for the card.
    with footer_jobs.ensure("image_generation", "Storyboard pictures", fallback=True) as entry:
        try:
            if not _storyboard_job_opened(mv_id, run_id, entry):
                raise GpuWaitStopped("cancelled before the picture was started")
            draw()
            # Only this cut's picture is written, onto the clips as they are now.
            stopped = not _save_storyboard(mv_id, run_id, int(idx), still_path, variation=variation)
        except (GpuWaitStopped, RenderStopped):
            stopped = True
        except GpuBusyError as e:
            refusal = {"error": f"GPU busy, cannot regenerate storyboard right now: {e}"}, 503
        except RuntimeError as e:
            # ComfyUI accepted the job but produced no usable image (workflow error,
            # missing model, node failure). The message carries the prompt_id, which
            # the ComfyUI page lists under its prompt history.
            log.error("regen-storyboard ComfyUI failure for mv %s cut %s: %s", mv_id, idx, e)
            refusal = {
                "error": "ComfyUI failed to produce a storyboard image for this cut",
                "details": str(e),
                "cut": idx,
                "suggestion": "Open the ComfyUI interface, look up the prompt_id in the queue/history, and check the node that errored. Common causes: workflow expects different models, custom nodes not loaded, or VRAM pressure after plugin toggle."
            }, 422
        except Exception as e:
            log.exception("Unexpected error in regen-storyboard for mv %s cut %s", mv_id, idx)
            refusal = {"error": f"Storyboard regen failed: {e}"}, 500
        if entry is not None and (stopped or refusal):
            entry.fail(refusal[0]["error"] if refusal else "Storyboard pictures: stopped")
    _finish_storyboard_run(mv_id, run_id, stopped=stopped)
    if refusal:
        return jsonify(refusal[0]), refusal[1]
    db.session.refresh(mv)
    return jsonify({**_mv_dict(mv), "stopped": stopped})


def _settings_for_mv(mv):
    """Lightweight settings read for storyboard gen (mirrors the one in tasks)."""
    s = dict(mv.settings_json or {})
    s.setdefault("still_width", 1024)
    s.setdefault("still_height", 576)
    s.setdefault("keyframe_steps", 20)
    s["keyframe_model"] = stored_keyframe_model(s)
    # Flux asset overrides (for storyboard/keyframe flux workflows). None = use
    # GUAARDVARK_FLUX_* env defaults (which match the documented infographic assets).
    for k in ("flux_unet", "flux_t5", "flux_clip", "flux_vae"):
        s.setdefault(k, None)
    return s


@bp.post("/<int:mv_id>/regenerate-plan")
def regenerate_plan(mv_id):
    """Re-run the Director (music_video_director) over the existing cut plan.

    Optional body:
      { "feedback": "free text guidance, e.g. 'abstract mood arc, more light and texture, slow and dreamy intro'",
        "planning_mode": "narrative" | "visual" | "mood_arc" }

    The chosen mode/guidance are persisted in settings_json and the new prompts replace
    the previous ones in the clips list. Only usable before generation.
    """
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    if mv.current_stage != "awaiting_approval":
        return jsonify({
            "error": f"regenerate-plan only allowed at 'awaiting_approval', currently '{mv.current_stage}'"
        }), 409

    body = request.get_json(silent=True) or {}
    feedback = body.get("feedback")
    if isinstance(feedback, str):
        feedback = feedback.strip() or None
    mode = body.get("planning_mode")
    if not isinstance(mode, str):
        mode = None
    director_model = body.get("director_model")
    if not isinstance(director_model, str) or not director_model.strip():
        director_model = None

    svc = MusicVideoService(db.session)
    updated = svc.regenerate_director_prompts(mv_id, feedback=feedback, planning_mode=mode, director_model=director_model)
    if updated is None:
        updated = mv
    db.session.refresh(updated)
    return jsonify(_mv_dict(updated))


# --- Progress -----------------------------------------------------------------

@bp.get("/<int:mv_id>/progress")
def get_progress(mv_id):
    """The progress meter alone (stages, clip in flight, ETA): a cheap poll."""
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    return jsonify({"id": mv.id, "current_stage": mv.current_stage, "status": mv.status,
                    "progress": _progress_for(mv)})


# --- Saving and editing a music video as a project ------------------------------

_BUSY_STAGES = ("analyzing", "generating", "assembling")


def _is_busy(mv: MusicVideo) -> bool:
    status = mv.status or ""
    return (mv.current_stage in _BUSY_STAGES
            and not status.startswith("failed") and not status.startswith("cancelled"))


def _save_revision(mv: MusicVideo, *, reason: str, label: str | None = None) -> MusicVideoRevision | None:
    """Snapshot the video's creative state. Keeps the newest MAX_REVISIONS_PER_VIDEO.
    Best-effort for automatic snapshots: a failure is logged, never blocks the action."""
    return _store_revision(mv, MusicVideoRevision(
        music_video_id=mv.id, reason=reason, label=(label or "")[:255] or None,
        snapshot=snapshot_of(mv),
    ))


def _store_revision(mv: MusicVideo, rev: MusicVideoRevision) -> MusicVideoRevision | None:
    reason = rev.reason
    try:
        rev.label = (rev.label or "")[:255] or None
        db.session.add(rev)
        db.session.flush()
        stale = (
            MusicVideoRevision.query.filter_by(music_video_id=mv.id)
            .order_by(MusicVideoRevision.created_at.desc(), MusicVideoRevision.id.desc())
            .offset(MAX_REVISIONS_PER_VIDEO).all()
        )
        for old in stale:
            db.session.delete(old)
        db.session.commit()
        return rev
    except Exception as e:  # noqa: BLE001
        log.warning("music_video %s: could not save a %s version: %s", mv.id, reason, e)
        db.session.rollback()
        return None


def _parse_project_id(raw):
    """(project_id or None, error response or None)."""
    if raw in (None, "", "none", "null"):
        return None, None
    try:
        pid = int(raw)
    except (TypeError, ValueError):
        return None, (jsonify({"error": "project_id must be an integer or null"}), 400)
    if db.session.get(Project, pid) is None:
        return None, (jsonify({"error": f"project_id {pid} not found"}), 400)
    return pid, None


def _refile_outputs(mv: MusicVideo) -> None:
    """Move the video's rendered outputs to its (new) project, or out of any."""
    from backend.services.music_video_service import attach_outputs_to_project
    ids = list((mv.settings_json or {}).get("project_document_ids") or [])
    if mv.output_document_id:
        ids.append(mv.output_document_id)
    if not ids:
        return
    if mv.project_id:
        attach_outputs_to_project(mv, ids)
    else:
        for doc in Document.query.filter(Document.id.in_(ids)).all():
            doc.project_id = None


@bp.patch("/<int:mv_id>")
def patch_music_video(mv_id):
    """Rename, file under a project (or none), and keep notes/tags. Any stage.

    Body (all optional): {name, project_id (int|null), notes, tags: [str]}
    Moving to a project also files the rendered video under it.
    """
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    body = request.get_json(silent=True) or {}

    if "name" in body:
        if not isinstance(body.get("name"), str):
            return jsonify({"error": "name must be text"}), 400
        name = body["name"].strip()
        if not name:
            return jsonify({"error": "name cannot be empty"}), 400
        mv.name = name[:255]

    moved = False
    if "project_id" in body:
        pid, err = _parse_project_id(body.get("project_id"))
        if err:
            return err
        moved = pid != mv.project_id
        mv.project_id = pid

    if "notes" in body or "tags" in body:
        db.session.refresh(mv, ["settings_json"])
        s = dict(mv.settings_json or {})
        if "notes" in body:
            s["notes"] = str(body.get("notes") or "")[:20000]
        if "tags" in body:
            tags = body.get("tags") or []
            if not isinstance(tags, list):
                return jsonify({"error": "tags must be a list of strings"}), 400
            s["tags"] = sorted({str(t).strip()[:64] for t in tags if str(t).strip()})[:50]
        mv.settings_json = s

    if moved:
        db.session.flush()
        try:
            _refile_outputs(mv)
        except Exception as e:  # noqa: BLE001
            log.warning("music_video %s: re-filing outputs failed: %s", mv_id, e)
            db.session.rollback()
            return jsonify({"error": f"could not move the rendered video to that project: {e}"}), 500
    db.session.commit()
    db.session.refresh(mv)
    return jsonify(_mv_dict(mv))


def _copy_media_into(mv_id: int, clips: list) -> list:
    """Give a copied video its own storyboard and clip files, so a later render
    or delete of the original never changes the copy. Real copies that keep the
    timestamp, not hard links: a render that rewrites a file in place would
    change both."""
    import shutil
    from backend.tasks.music_video_tasks import _clip_dir
    out_dir = None
    for c in clips:
        for key in ("storyboard_path", "clip_path"):
            src_path = c.get(key)
            if not (src_path and os.path.exists(src_path)):
                continue
            try:
                out_dir = out_dir or _clip_dir(mv_id)
                dst = out_dir / os.path.basename(src_path)
                if not dst.exists():
                    shutil.copy2(src_path, dst)
                c[key] = str(dst)
            except OSError as e:
                log.warning("music_video %s: could not copy %s: %s", mv_id, src_path, e)
                c[key] = None
                if key == "clip_path":
                    c.update({"status": "pending", "quality": None, "review": None})
    return clips


@bp.post("/<int:mv_id>/duplicate")
def duplicate_music_video(mv_id):
    """Copy a music video's song, style, story, settings and cut plan into a new
    one parked at the approval gate (or re-analyzed when there is no plan).

    Body (optional): {name, project_id, keep_storyboards: bool=true, keep_clips: bool=false}
    keep_clips reuses the rendered clip files: only cuts you change re-render.
    """
    import copy
    src = db.session.get(MusicVideo, mv_id)
    if src is None:
        return jsonify({"error": "not_found"}), 404
    body = request.get_json(silent=True) or {}
    pid = src.project_id
    if "project_id" in body:
        pid, err = _parse_project_id(body.get("project_id"))
        if err:
            return err
    keep_sb = body.get("keep_storyboards", True) is not False
    keep_clips = bool(body.get("keep_clips", False))
    if "name" in body and body["name"] is not None and not isinstance(body["name"], str):
        return jsonify({"error": "name must be text"}), 400

    settings = clean_settings(src.settings_json)
    settings.pop("project_document_ids", None)
    settings.pop("director_diagnostics", None)
    clips = copy.deepcopy(src.clips or [])
    for c in clips:
        if not keep_sb:
            c["storyboard_path"] = None
            c.pop("storyboard_variation", None)
        if not keep_clips:
            c.update({"status": "pending", "clip_path": None, "quality": None, "review": None})
            c.pop("input_hash", None)
            c.pop("elapsed_s", None)
        c.pop("deferred_since", None)
        c.pop("error", None)
    if keep_clips:
        clips = restored_clips(clips)

    lora_problem = explicit_lora_problem(settings)
    if lora_problem:
        return jsonify({"error": lora_problem}), 400

    name = (body.get("name") or "").strip() or f"{src.name} (copy)"
    svc = MusicVideoService(db.session)
    # A copy renders nothing; its keyframe model is checked when it is approved.
    new = svc.create(
        name=name[:255], song_document_id=src.song_document_id, song_path=src.song_path,
        style_prompt=src.style_prompt, project_id=pid, settings=settings, check_keyframe_model=False,
    )
    has_plan = bool(src.cut_plan)
    dispatch = {}
    if has_plan:
        new.cut_plan = copy.deepcopy(src.cut_plan)
        new.clips = _copy_media_into(new.id, clips)
        new.current_stage = "awaiting_approval"
        new.status = "awaiting_approval"
        db.session.commit()
        svc.stamp_stage(new.id, "awaiting_approval")
    elif svc.advance_if_predecessor(new.id, expected_predecessor="draft"):
        dispatch = dispatch_report(svc.try_dispatch(new.id, "analyzer"))
    db.session.refresh(new)
    _save_revision(new, reason="manual", label=f"Copied from «{src.name}» (#{src.id})")
    db.session.refresh(new)
    return jsonify({**_mv_dict(new), **dispatch, "duplicated_from": src.id}), 201


@bp.get("/<int:mv_id>/image-lora-families")
def image_lora_families(mv_id):
    """The image-LoRA families this video's keyframes render on:
    ``{"families": [{"id", "label"}], "reason": why none, or null}``."""
    from backend.services import image_lora_choices
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    families, reason = _still_families(mv.settings_json or {})
    return jsonify({
        "families": [{"id": f, "label": image_lora_choices.family_label(f)} for f in families],
        "reason": reason,
    })


@bp.post("/<int:mv_id>/revise")
def revise_music_video(mv_id):
    """Reopen a finished, failed or cancelled video for editing at the approval gate.

    Unlike /replan (which renders every cut again), finished clips are KEPT:
    after you edit, approving re-renders only the cuts whose prompt, seed or
    render settings changed (clips[i].input_hash), then re-assembles.
    """
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    if not mv.cut_plan:
        return jsonify({"error": "no cut plan yet; analyze the song first"}), 409
    if _is_busy(mv) or mv.current_stage == "awaiting_approval":
        return jsonify({"error": f"music_video is at stage '{mv.current_stage}'; revise a finished, failed or cancelled video"}), 409
    _save_revision(mv, reason="revise", label="Before revision")
    mv.clips = restored_clips(mv.clips)
    mv.current_stage = "awaiting_approval"
    mv.status = "awaiting_approval"
    mv.error_blob = None
    # The old render stays in the library (and in the version just saved).
    db.session.commit()
    MusicVideoService(db.session).stamp_stage(mv_id, "awaiting_approval")
    db.session.refresh(mv)
    return jsonify(_mv_dict(mv))


def _cast_change(settings: dict, raw) -> str | None:
    """Put the cast ``raw`` (Cast Library ids) into ``settings``; why it cannot
    be used, or None. No cast goes back to a keyframe model of its own."""
    from backend.models import Subject
    from backend.services.lora_library_paths import lora_path_problem
    if not isinstance(raw, list) or any(isinstance(x, bool) or not isinstance(x, int) for x in raw):
        return "subject_ids must be a list of Cast Library ids"
    ids, cast = list(dict.fromkeys(raw)), []
    for sid in ids:
        subject = db.session.get(Subject, sid)
        if subject is None:
            return f"No character with id {sid} in the Cast Library."
        if not subject.lora_path:
            return f"{subject.name} has no trained LoRA yet; train it in the Cast Library first."
        problem = lora_path_problem(subject.lora_path)
        if problem:
            return problem
        cast.append(subject)
    if cast:
        from backend.services.cast_lora_selection import CastLoraRefusal
        from backend.services.image_lora_choices import cast_still_family
        try:
            cast_still_family(cast, [p for k in EXPLICIT_LORA_KEYS for p in (settings.get(k) or [])])
        except CastLoraRefusal as e:
            return str(e)  # LoRAs of these characters cannot be drawn with together
    settings["subject_ids"] = ids
    settings["use_lora_consistency"] = bool(ids) or any(settings.get(k) for k in EXPLICIT_LORA_KEYS)
    if ids:
        settings["keyframe_model"] = "from-lora"
    elif settings.get("keyframe_model") == "from-lora":
        settings["keyframe_model"] = default_keyframe_model()
    return None


def _photo_change(settings: dict, raw) -> str | None:
    """Put the photos ``raw`` (names from POST /photos) into ``settings``; why
    they cannot be used, or None. Who is in them is read again."""
    if not isinstance(raw, list):
        return "source_photos must be a list of uploaded photo names"
    names = mv_photos.clean_names(raw)
    if raw and not names:
        return "The photos are no longer on this machine; add them again."
    if names == (settings.get("source_photos") or []):
        return None
    person = settings.pop("photo_person", None)
    settings.pop("photo_description", None)
    if person and settings.get("singer_pronoun") == mv_photos.pronoun_of(person):
        settings.pop("singer_pronoun")  # read from the photo that is gone
    if not names:
        settings.pop("source_photos", None)
        return None
    settings["source_photos"] = names
    return mv_photos.install_problem(settings)


_DETAIL_LABELS = {"song": "the song", "cast": "the cast", "photos": "the photos", "singer": "who sings",
                  "image_loras": "the image LoRAs", "video_loras": "the video LoRAs"}


@bp.post("/<int:mv_id>/details")
def change_details(mv_id):
    """Change what a video is built from after it was made.

    Body, all optional: {song_document_id, keep_shots: bool, lyrics,
    subject_ids: [int], source_photos: [name], singer_pronoun, image_loras,
    video_adapters, video_text_encoder, preview: bool}.

    ``preview`` answers what the change makes out of date and saves nothing:
    ``{"changes": [...], "effects": {...}, "song": {...} | null,
    "rewrite_shots": bool}``. The same answer comes back under ``changed`` with
    the video when it is applied.

    A new song is read from the start: beats, cuts, the vocal and its words.
    ``keep_shots`` (the default when both songs are the same length) lays the
    present shots over it, and a cut that lands where it was keeps its picture
    and clip. Any other change keeps the cuts: the pictures and clips it
    reaches are redone, every other one is kept. The state before is saved as
    a version, and a finished video is reopened at the approval gate. 409
    while the video renders, is analyzed or has storyboards drawn.
    """
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404

    def working():
        if _is_busy(mv):
            return jsonify({"error": f"this video is at '{mv.current_stage}'; cancel it or let it finish first"}), 409
        if storyboards_rendering(mv.settings_json):
            return jsonify({"error": "storyboards are being drawn; stop them or let them finish first"}), 409
        return None

    refusal = working()
    if refusal:
        return refusal
    body = request.get_json(silent=True) or {}
    before = dict(mv.settings_json or {})
    after = dict(before)

    if "subject_ids" in body:
        problem = _cast_change(after, body["subject_ids"])
        if problem:
            return jsonify({"error": problem}), 400
    if "source_photos" in body:
        problem = _photo_change(after, body["source_photos"])
        if problem:
            return jsonify({"error": problem}), 400
    if "singer_pronoun" in body:
        pronoun = body["singer_pronoun"] or None
        if pronoun not in (None, *SINGER_PRONOUNS):
            return jsonify({"error": f"singer_pronoun must be one of {', '.join(SINGER_PRONOUNS)}"}), 400
        if pronoun:
            after["singer_pronoun"] = pronoun
        elif after.get("photo_person"):
            after["singer_pronoun"] = mv_photos.pronoun_of(after["photo_person"])
        else:
            after.pop("singer_pronoun", None)
    if "video_adapters" in body or "video_text_encoder" in body:
        problem = _store_video_choices(after, body)
        if problem:
            return jsonify({"error": problem}), 400
    from backend.services import image_lora_choices
    if "image_loras" in body:
        try:
            image_lora_choices.store(after, body.get("image_loras"))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    loras_dropped = []
    if (any(k in body for k in ("subject_ids", "source_photos", "image_loras"))
            and not mv_photos.source_photos(after)):
        # LoRAs of the video must fit the family the new keyframes render on; a
        # cut's own that no longer do are taken off it.
        problem = _image_lora_problem(after, after.get("image_loras"))
        if problem:
            return jsonify({"error": problem}), 400
        loras_dropped = [c.get("index") for c in (mv.clips or [])
                         if c.get("image_loras") and _image_lora_problem(after, c["image_loras"], c)]

    def differs(*keys):
        return any((before.get(k) or None) != (after.get(k) or None) for k in keys)

    changes = [name for name, keys in (
        ("cast", ("subject_ids", "use_lora_consistency")), ("photos", ("source_photos",)),
        ("singer", ("singer_pronoun",)), ("image_loras", ("image_loras",)),
        ("video_loras", ("video_adapters", "video_text_encoder")),
    ) if differs(*keys)]
    if "photos" in changes and "singer" in changes and "singer_pronoun" not in body:
        changes.remove("singer")

    song, new_song = None, None
    if body.get("song_document_id") not in (None, mv.song_document_id):
        new_song = _resolve_song(body["song_document_id"])
        if not new_song:
            return jsonify({"error": f"song_document_id {body['song_document_id']} not found on disk"}), 400
        try:
            length = probe_duration(new_song)
        except Exception as e:  # noqa: BLE001
            return jsonify({"error": f"That file could not be read as a song: {e}"}), 400
        old_length = float((before.get("song_analysis") or {}).get("duration_seconds")
                           or (mv.cut_plan[-1].get("end_s") if mv.cut_plan else 0) or 0)
        same_length = bool(mv.cut_plan) and abs(length - old_length) <= TEMPLATE_SAME_SONG_S
        song = {"seconds": round(length, 1), "old_seconds": round(old_length, 1), "same_length": same_length,
                "keep_shots": bool(body["keep_shots"]) if "keep_shots" in body else same_length}
        changes.insert(0, "song")

    updated, effects = changed_clips(mv.clips, before, after, mv.style_prompt, without_own_loras=loras_dropped)
    effects["cut_loras_dropped"] = loras_dropped
    # The shots describe a person the video no longer shows, or leave out one it now does.
    cast_now, cast_then = (bool(s.get("use_lora_consistency")) and not s.get("source_photos") for s in (after, before))
    report = {
        "changes": changes, "effects": effects, "song": song,
        "rewrite_shots": bool(mv.cut_plan) and not song and before.get("director_enabled", True)
        and ("photos" in changes or cast_now != cast_then),
    }
    if body.get("preview") or not changes:
        return jsonify({**report, "id": mv.id, "preview": True})

    if after.get("source_photos") and not after.get("photo_person") and not song:
        photo = mv_photos.describe(mv_photos.source_photos(after)[0])
        after["photo_person"], after["photo_description"] = photo["person"], photo["description"]
        after.setdefault("singer_pronoun", photo["pronoun"])
    # Reading a photo takes a while, and a render may have been started meanwhile.
    db.session.refresh(mv, with_for_update=True)
    refusal = working()
    if refusal is None and (mv.settings_json or {}) != before:
        refusal = jsonify({"error": "this video was changed meanwhile; look at it again and repeat the change"}), 409
    if refusal:
        db.session.rollback()
        return refusal
    # Prompts saved since the clips were read are kept.
    updated, _ = changed_clips(mv.clips, before, after, mv.style_prompt, without_own_loras=loras_dropped)

    # The version of the present state and the change are one commit: without the version nothing changes.
    version = MusicVideoRevision(music_video_id=mv.id, reason="edit", snapshot=snapshot_of(mv),
                                 label="Before changing " + ", ".join(_DETAIL_LABELS[c] for c in changes))
    mv.settings_json = after
    reopened = False
    if song:
        mv.clips = updated
        settings = settings_for_new_song(mv, keep_shots=song["keep_shots"])
        if "lyrics" not in body and not song["keep_shots"]:
            settings.pop("lyrics", None)
        problem = _store_lip_sync_settings(settings, {k: body[k] for k in ("lyrics",) if k in body})
        if problem:
            db.session.rollback()
            return jsonify({"error": problem}), 400
        for rev in MusicVideoRevision.query.filter_by(music_video_id=mv.id).all():
            # Saved before versions named their song, so made with the one that goes now.
            if "song_path" not in (rev.snapshot or {}):
                rev.snapshot = {**(rev.snapshot or {}), "song_document_id": mv.song_document_id,
                                "song_path": mv.song_path}
        mv.settings_json = settings
        mv.song_document_id, mv.song_path = int(body["song_document_id"]), new_song
        mv.cut_plan, mv.clips = None, []
    elif mv.cut_plan:
        reopened = mv.current_stage != "awaiting_approval"
        mv.clips = restored_clips(updated) if reopened else updated
        if reopened:
            mv.current_stage = "awaiting_approval"
            mv.status = "awaiting_approval"
            mv.error_blob = None
    if _store_revision(mv, version) is None:
        return jsonify({"error": "the present state could not be saved as a version, so nothing was changed"}), 500

    if song:
        mv, warning = _restart_analysis(mv_id)
        return jsonify({**_mv_dict(mv), **dispatch_report(warning), "changed": report})
    if reopened:
        MusicVideoService(db.session).stamp_stage(mv_id, "awaiting_approval")
    db.session.refresh(mv)
    return jsonify({**_mv_dict(mv), "changed": report})


@bp.post("/<int:mv_id>/split-sung-cuts")
def split_sung_cuts(mv_id):
    """Split cuts too long to sing whole, in a video with Singer on camera.

    At the approval gate (revise a finished video first). Each long cut that is
    partly sung becomes bar-aligned parts the singer can cover; the parts take
    singing under the video's share and the rest stay visual. Every other cut
    keeps its clip, so approving renders only the new parts. A version is
    saved first. Body (optional): {"share": "few"|"some"|"most"}, stored as the
    video's singing share and used for this split."""
    from backend.services.music_video_performance import PERFORMANCE_SHARES
    from backend.tasks.music_video_tasks import split_sung_cuts_of
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    if mv.current_stage != "awaiting_approval" or (mv.status or "").startswith(("failed", "cancelled")):
        return jsonify({"error": f"music_video is at stage '{mv.current_stage}'; split sung cuts at the approval "
                                 f"gate (use revise first)"}), 409
    s = mv.settings_json or {}
    if not s.get("performance_enabled") or not (s.get("vocal_stem") or {}).get("path") or not s.get("vocal_spans"):
        return jsonify({"error": "this video was made without Singer on camera, so no cut can sing"}), 409
    if storyboards_rendering(mv.settings_json):
        return jsonify({"error": "storyboards are rendering; split the cuts when they are done"}), 409
    share = (request.get_json(silent=True) or {}).get("share")
    if share is not None and share not in PERFORMANCE_SHARES:
        return jsonify({"error": f"share must be one of {', '.join(PERFORMANCE_SHARES)}"}), 400
    _save_revision(mv, reason="manual", label="Before splitting sung cuts")
    try:
        result = split_sung_cuts_of(mv, share=share)
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        return jsonify({"error": f"could not read the song's bars: {e}"}), 502
    if share is not None:
        s = dict(mv.settings_json or {})
        s["performance_share"] = share
        mv.settings_json = s
    db.session.commit()
    db.session.refresh(mv)
    return jsonify({**_mv_dict(mv), "split_sung_cuts": result})


@bp.post("/<int:mv_id>/cut/<int:idx>")
def edit_cut(mv_id, idx):
    """Edit one cut: {prompt?, seed? (int|null), locked? (bool), subject_ids? (list|null),
    video_adapters? (list|null), kind? ("performance"|"visual")}.

    ``kind`` makes a cut a singing cut or a plain one, in a video with Singer
    on camera; a change clears the storyboard so the framing is drawn again.

    ``subject_ids`` names the Cast subjects this cut's keyframe carries (null goes
    back to the video's own list).

    ``video_adapters`` gives this cut its own video LoRAs ([{id, strength?}]; an
    empty list renders it with none; null goes back to the video's own).

    ``image_loras`` gives this cut's keyframe its own image LoRAs the same way;
    a change clears the cut's storyboard so it is drawn again.

    At the approval gate: changes the plan (a changed prompt clears that cut's
    storyboard). While generating, a changed prompt/seed sends just this cut
    back to render. Locked cuts keep their prompt when the Director re-plans.
    """
    import copy
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    if mv.current_stage not in ("awaiting_approval", "generating") or (mv.status or "").startswith(("failed", "cancelled")):
        return jsonify({"error": f"cuts can be edited at the approval gate or while generating; this video is at '{mv.current_stage}' (use revise first)"}), 409
    body = request.get_json(silent=True) or {}
    clips = copy.deepcopy(mv.clips or [])
    cut = next((c for c in clips if c.get("index") == idx), None)
    if cut is None:
        return jsonify({"error": f"cut {idx} not found"}), 404

    changed_render = False
    if "prompt" in body:
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return jsonify({"error": "prompt cannot be empty"}), 400
        if len(prompt) > MAX_PROMPT_CHARS:
            return jsonify({"error": f"a prompt can be at most {MAX_PROMPT_CHARS} characters"}), 400
        if prompt != (cut.get("prompt") or "").strip():
            cut["prompt"] = prompt
            cut["storyboard_path"] = None
            cut.pop("storyboard_variation", None)
            changed_render = True
    if "seed" in body:
        seed = body.get("seed")
        if seed in (None, ""):
            new_seed = None
        else:
            try:
                new_seed = int(seed)
            except (TypeError, ValueError):
                return jsonify({"error": "seed must be an integer or null"}), 400
            if not (0 <= new_seed < 2**31):
                return jsonify({"error": "seed must be between 0 and 2147483647"}), 400
        if new_seed != cut.get("seed"):
            if new_seed is None:
                cut.pop("seed", None)
            else:
                cut["seed"] = new_seed
            changed_render = True
    if "locked" in body:
        cut["locked"] = bool(body.get("locked"))
    if "subject_ids" in body:
        raw = body.get("subject_ids")
        if raw is None:
            new_ids = None
        elif isinstance(raw, list) and all(
            isinstance(x, int) and not isinstance(x, bool) for x in raw
        ):
            new_ids = list(dict.fromkeys(raw))
            from backend.models import Subject
            unknown = [x for x in new_ids if db.session.get(Subject, x) is None]
            if unknown:
                return jsonify({"error": f"no Cast subject with id {unknown[0]}"}), 400
        else:
            return jsonify({"error": "subject_ids must be a list of Cast subject ids or null"}), 400
        if new_ids != cut.get("subject_ids"):
            if new_ids is None:
                cut.pop("subject_ids", None)
            else:
                cut["subject_ids"] = new_ids
            cut["storyboard_path"] = None
            cut.pop("storyboard_variation", None)
            changed_render = True

    if "video_adapters" in body:
        from backend.services import video_adapter_choices as choices
        raw = body.get("video_adapters")
        if raw is None:
            new_adapters = None
        else:
            problem = choices.problem(raw, None, _clip_models(mv.settings_json or {}))
            if problem:
                return jsonify({"error": problem}), 400
            new_adapters = choices.clean_adapters(raw)
        if new_adapters != cut.get("video_adapters"):
            if new_adapters is None:
                cut.pop("video_adapters", None)
            else:
                cut["video_adapters"] = new_adapters
            changed_render = True

    if "image_loras" in body:
        from backend.services import image_lora_choices
        raw = body.get("image_loras")
        if raw is None:
            new_image_loras = None
        else:
            problem = _image_lora_problem(mv.settings_json or {}, raw, cut)
            if problem:
                return jsonify({"error": problem}), 400
            new_image_loras = image_lora_choices.clean(raw)
        if new_image_loras != cut.get("image_loras"):
            if new_image_loras is None:
                cut.pop("image_loras", None)
            else:
                cut["image_loras"] = new_image_loras
            cut["storyboard_path"] = None
            cut.pop("storyboard_variation", None)
            changed_render = True

    if "kind" in body:
        kind = body.get("kind")
        if kind not in ("performance", "visual"):
            return jsonify({"error": 'kind must be "performance" or "visual"'}), 400
        if kind == "performance":
            s = mv.settings_json or {}
            if not s.get("performance_enabled") or not (s.get("vocal_stem") or {}).get("path"):
                return jsonify({"error": "this video was made without Singer on camera, so no cut can sing; "
                                         "make a new one with it switched on"}), 409
        if (cut.get("kind") or "visual") != kind:
            if kind == "performance":
                cut["kind"] = "performance"
            else:
                cut.pop("kind", None)
            cut["storyboard_path"] = None
            cut.pop("storyboard_variation", None)
            changed_render = True

    was_idle = _generator_idle(mv)
    if changed_render and cut.get("status") in ("done", "failed"):
        # Re-render this cut. Hash covers it for hashed clips; legacy ones need the reset.
        cut.update({"status": "pending", "clip_path": None, "quality": None, "review": None})
    mv.clips = clips
    db.session.commit()
    dispatch = _continue_generation(mv, was_idle) if changed_render else {}
    db.session.refresh(mv)
    return jsonify({**_mv_dict(mv), **dispatch})


# --- Versions -------------------------------------------------------------------

@bp.get("/<int:mv_id>/revisions")
def list_revisions(mv_id):
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    rows = (MusicVideoRevision.query.filter_by(music_video_id=mv_id)
            .order_by(MusicVideoRevision.created_at.desc(), MusicVideoRevision.id.desc()).all())
    return jsonify({"revisions": [r.to_dict() for r in rows]})


@bp.post("/<int:mv_id>/revisions")
def create_revision(mv_id):
    """Save the current state as a named version: {label?}."""
    mv = db.session.get(MusicVideo, mv_id)
    if mv is None:
        return jsonify({"error": "not_found"}), 404
    raw_label = (request.get_json(silent=True) or {}).get("label")
    if raw_label is not None and not isinstance(raw_label, str):
        return jsonify({"error": "label must be text"}), 400
    label = (raw_label or "").strip()[:255] or "Saved version"
    rev = _save_revision(mv, reason="manual", label=label)
    if rev is None:
        return jsonify({"error": "could not save the version"}), 500
    return jsonify(rev.to_dict()), 201


@bp.get("/<int:mv_id>/revisions/<int:rev_id>")
def get_revision(mv_id, rev_id):
    rev = db.session.get(MusicVideoRevision, rev_id)
    if rev is None or rev.music_video_id != mv_id:
        return jsonify({"error": "not_found"}), 404
    return jsonify(rev.to_dict(include_snapshot=True))


@bp.post("/<int:mv_id>/revisions/<int:rev_id>/restore")
def restore_revision(mv_id, rev_id):
    """Bring a saved version back. The current state is saved first, so a restore
    can itself be undone. Lands at the approval gate; clips whose file still
    exists and whose inputs match are kept, the rest render on approval."""
    mv = db.session.get(MusicVideo, mv_id)
    rev = db.session.get(MusicVideoRevision, rev_id)
    if mv is None or rev is None or rev.music_video_id != mv_id:
        return jsonify({"error": "not_found"}), 404
    if _is_busy(mv):
        return jsonify({"error": f"cannot restore while '{mv.current_stage}' is running; cancel it first"}), 409
    if storyboards_rendering(mv.settings_json):
        return jsonify({"error": "storyboards are being generated; restore once they finish"}), 409
    snap = rev.snapshot or {}
    if not snap.get("cut_plan"):
        return jsonify({"error": "this version has no cut plan to restore"}), 409
    lora_problem = explicit_lora_problem(snap.get("settings"))
    if lora_problem:
        return jsonify({"error": lora_problem}), 400
    # A version made with another song brings that song back too.
    song_doc, song_path = snap.get("song_document_id"), snap.get("song_path")
    other_song = "song_path" in snap and (song_doc, song_path) != (mv.song_document_id, mv.song_path)
    if other_song:
        if song_doc and db.session.get(Document, song_doc) is None:
            song_doc = None
        if not (song_path and os.path.exists(song_path)):
            song_path = _resolve_song(song_doc)
        if not song_path:
            return jsonify({"error": "the song this version was made with is no longer on this machine"}), 409

    _save_revision(mv, reason="restore", label=f"Before restoring version #{rev.id}")
    import copy
    db.session.refresh(mv, ["settings_json"])
    current = dict(mv.settings_json or {})
    restored = dict(snap.get("settings") or {})
    # Keep where the video is filed and its run-time bookkeeping.
    for k in ("project_document_ids", "stage_timings"):
        if k in current:
            restored[k] = current[k]
    if other_song:
        mv.song_document_id, mv.song_path = song_doc, song_path
    if snap.get("name"):
        mv.name = snap["name"]
    if snap.get("style_prompt"):
        mv.style_prompt = snap["style_prompt"]
    mv.cut_plan = copy.deepcopy(snap["cut_plan"])
    mv.clips = restored_clips(snap.get("clips"))
    mv.settings_json = restored
    mv.current_stage = "awaiting_approval"
    mv.status = "awaiting_approval"
    mv.error_blob = None
    db.session.commit()
    MusicVideoService(db.session).stamp_stage(mv_id, "awaiting_approval")
    db.session.refresh(mv)
    return jsonify({**_mv_dict(mv), "restored_revision": rev.id})
