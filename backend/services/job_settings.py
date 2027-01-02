"""What one job of any kind was made with, and how to make it again.

``settings_for(kind, native_id)`` reads the record each feature already keeps
and returns::

    {"fields": [...],      backend/services/job_fields.py, with values
     "job": {...} | None,  {type, variant, request, path}: saving this through
                           /api/night-shift/jobs makes the job again
     "adjust": {...} | None,  {path, query}: the page that made it, opened with
                           these settings filled in
     "page": str | None,   the page the work shows on
     "request_raw": ...}   the request as the job saved it, every key, with
                           credentials masked and long blobs left out
                           (backend/services/job_request_view.py)

A kind whose start request is known has ``job`` and is edited on the Jobs
page; a finished image or video batch made on its own page is one, its saved
settings turned back into the request that page sends. A kind with too much
to its form for that has ``adjust``. The rest can be read here and started on
``page``. A kind that keeps nothing answers ``no_settings: "kind"``.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable, Optional

from backend.services.job_fields import kind_fields, tool_fields, with_values
from backend.services.job_request_view import mask_and_trim
from backend.services.job_types import JobKind

logger = logging.getLogger(__name__)

_FROM_JOB = object()

# Read-only fields show prose whole; only a blob this long is left out.
_FIELD_MAX_STR = 64 * 1024


def _answer(fields: list, *, job: Optional[dict] = None, adjust: Optional[dict] = None,
            page: Optional[str] = None, raw: Any = _FROM_JOB) -> dict:
    """``raw`` is the request as saved; by default the job's own request."""
    out = {"fields": fields, "job": job, "adjust": adjust, "page": page}
    source = (job or {}).get("request") if raw is _FROM_JOB else raw
    if source is not None:
        out["request_raw"] = mask_and_trim(source)
    return out


def _as_dict(value: Any) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _filled(values: dict) -> dict:
    """Without the settings the job left empty."""
    return {k: v for k, v in values.items() if v not in (None, "", [], {}, [None]) and not (
        isinstance(v, list) and all(i in (None, [], "") for i in v))}


def _read_only(values: dict, page: Optional[str], adjust: Optional[dict] = None, raw: Any = _FROM_JOB) -> dict:
    shown = mask_and_trim(_filled(values), max_str=_FIELD_MAX_STR)
    return _answer(with_values([], shown), page=page, adjust=adjust, raw=values if raw is _FROM_JOB else raw)


# --- Task rows ------------------------------------------------------------------

def _task(native_id: str) -> Optional[dict]:
    from backend.models import Task, db
    from backend.services.job_handoff import HANDOFFS

    row = db.session.get(Task, int(native_id)) if str(native_id).isdigit() else None
    if row is None:
        return None
    config = _as_dict(row.workflow_config)
    kind = HANDOFFS.get(row.type or "")
    request = config.get("request") if isinstance(config.get("request"), dict) else {}
    if row.type == "tool_call":
        arguments = request.get("parameters") if isinstance(request.get("parameters"), dict) else {}
        return _answer(with_values(tool_fields(str(request.get("tool_name") or "")), arguments),
                       job={"type": row.type, "variant": None, "request": request, "path": {}}, page=None)
    if kind is not None:
        variant = config.get("variant") or next(iter(kind.starts))
        return _answer(with_values(kind_fields(row.type, variant), request),
                       job={"type": row.type, "variant": variant, "request": request,
                            "path": config.get("path") or {}},
                       page=kind.page)
    # Outreach, website and publishing jobs: their own pages start them.
    page = ("/outreach" if (row.type or "").startswith("social_outreach_")
            else "/websites" if (row.type or "").startswith("website_") else None)
    values = {"description": row.description, "prompt_text": row.prompt_text, "model_name": row.model_name,
              "output_filename": row.output_filename, "target_website": row.target_website,
              "client_name": row.client_name, **config}
    return _read_only(values, page, raw=config or values)


# --- render batches made on their own pages ----------------------------------------

def _batch_values(saved: dict) -> dict:
    """A batch's saved settings as one flat set: its prompts, then its parameters."""
    params = dict(saved.get("params") or {})
    params.pop("ui_config", None)
    params.pop("metadata", None)
    prompts = saved.get("prompts") or ([saved["prompt"]] if saved.get("prompt") else [])
    if not prompts:
        prompts = [s.get("raw_prompt") or s.get("scene") for s in saved.get("specs") or [] if isinstance(s, dict)]
    distinct = list(dict.fromkeys(str(p) for p in prompts if p))
    out: dict = {"prompt": distinct[0]} if len(distinct) == 1 else {"prompts": distinct}
    if distinct and len(prompts) > len(distinct) and "quantity" not in params:
        out["quantity"] = len(prompts) // len(distinct)
    for spec in (saved.get("specs") or [])[:1]:
        out.update({k: v for k, v in spec.items() if k not in ("raw_prompt", "scene")})
    if saved.get("image_paths"):
        out["image_paths"] = saved["image_paths"]
    return {**out, **params}


def image_batch_request(saved: Optional[dict]) -> Optional[dict]:
    """The POST /api/batch-image/generate/prompts body a batch's saved settings
    (``retry_data``) came from, or None for a batch that kept too little.

    The Image page keeps a copy of its form (``ui_config``), so the body is
    rebuilt as that page builds it (BatchImageGeneratorPage), over the
    settings the batch recorded. A batch without one sends those settings."""
    saved = saved if isinstance(saved, dict) else {}
    prompts = saved.get("prompts")
    if saved.get("mode", "text") != "text" or not isinstance(prompts, list) or not prompts:
        return None
    params = _as_dict(saved.get("params"))
    recorded = {k: v for k, v in params.items() if v is not None}
    cfg = _as_dict(params.get("ui_config"))
    # A chat or tool call leaves a note there instead of the page's form.
    if "params" not in cfg and "batchItems" not in cfg:
        return {"prompts": list(prompts), **recorded}
    recorded.pop("ui_config", None)
    body: dict = {**recorded, **_as_dict(cfg.get("params"))}
    seed = str(cfg.get("seedText") or "").strip()
    if seed.isdigit():
        body["seed"] = int(seed)
    body["subject_ids"] = list(cfg.get("castSubjectIds") or [])
    # The LoRAs at the strength the batch rendered them, else as the form sent them.
    adapters = params.get("adapters") or [{"id": a} for a in cfg.get("adapters") or [] if a]
    body["adapters"] = list(adapters)
    if adapters:
        body["auto_cast"] = False
    if cfg.get("textEncoders"):
        body["text_encoders"] = list(cfg["textEncoders"])
    if cfg.get("control"):
        body["control"] = cfg["control"]
    body["negative_prompt"] = cfg.get("negativePrompt") or ""
    body["ui_config"] = cfg
    body["prompts"] = list(prompts)
    return body


# Render options the video routes read from the top of the body and write into
# the batch's metadata (batch_video_generation_api._render_params).
_VIDEO_TOP_LEVEL_OPTIONS = ("upscale", "teacache_threshold", "feta_weight", "high_consistency", "steps_explicit")


def video_batch_request(saved: Optional[dict]) -> Optional[tuple[str, dict]]:
    """(variant, body) of the Video page's start route that makes a batch
    with these saved settings (``retry_data``) again, or None for a batch the
    routes cannot take back this way (a reference board, no saved inputs)."""
    saved = saved if isinstance(saved, dict) else {}
    params = _as_dict(saved.get("params"))
    if not params.get("model") or params.get("item_metadata"):
        return None
    body = {k: v for k, v in params.items() if k not in ("enhance_level", "metadata")}
    body["enhance"] = params.get("enhance_level") or None
    meta = dict(_as_dict(params.get("metadata")))
    for key in _VIDEO_TOP_LEVEL_OPTIONS:
        if key in meta:
            body[key] = meta.pop(key)
    if meta.pop("lip_sync", None):
        body["lip_sync"] = True
        body["lip_sync_check"] = bool(meta.pop("lip_sync_check", False))
    # Named again from the prompt it is sent with.
    meta.pop("display_name", None)
    if meta:
        body["metadata"] = meta
    if saved.get("mode") == "text" and saved.get("prompts"):
        return "text", {"prompts": list(saved["prompts"]), **body}
    if saved.get("mode") == "image" and saved.get("image_paths"):
        prompt = saved.get("prompt") or params.get("prompt") or ""
        return "image", {"image_paths": list(saved["image_paths"]), **body, "prompt": prompt}
    return None


def _spec(name: str, type_: str, default: Any = None, required: bool = False) -> dict:
    return {"name": name, "type": type_, "required": required, "default": default, "description": ""}


# The fields a re-run batch always shows, set or not, so a setting the batch
# left empty can be given on the re-run.
_PROMPTS = _spec("prompts", "list", [], required=True)
_SHARED = [_spec("negative_prompt", "text", ""), _spec("seed", "int")]
_VIDEO_EXTRA = [_spec("guidance_scale", "float"), _spec("lora_name", "string")]
_BATCH_FIELDS = {
    "text": [_PROMPTS, *_SHARED, *_VIDEO_EXTRA],
    "image": [_spec("prompt", "text", ""), *_SHARED, *_VIDEO_EXTRA],
    "prompts": [_PROMPTS, *_SHARED],
}


def _batch(saved: Optional[dict], batch_id: str, page: str, job: Optional[dict] = None) -> dict:
    if not saved:
        return _answer([], page=page, raw=None)
    adjust = {"path": page, "query": {"retry": batch_id}}
    if job is None:
        return _read_only(_batch_values(saved), page, adjust=adjust, raw=saved)
    fields = with_values(_BATCH_FIELDS.get(job["variant"], []), _filled(job["request"]))
    return _answer(fields, job=job, adjust=adjust, page=page, raw=saved)


def _rerun_job(kind: str, variant: str, request: dict) -> dict:
    # The page's copy of its form no longer matches a request once it is edited.
    return {"type": kind, "variant": variant, "request": request, "path": {}, "stale_on_edit": ["ui_config"]}


def _show_what_ran(answer: dict, params: dict) -> None:
    """Put the steps and guidance the render uses in a batch's read-only fields."""
    from backend.services.video_render_limits import asked_sampling

    if not params.get("model"):
        return
    ran = dict(zip(("num_inference_steps", "guidance_scale"), asked_sampling(params)))
    for field in answer.get("fields") or []:
        if field.get("name") in ran:
            field["value"] = ran[field["name"]]


def _video_gen(native_id: str) -> Optional[dict]:
    from backend.services.batch_video_generator import get_batch_video_generator

    status = get_batch_video_generator().get_batch_status(str(native_id))
    if status is None:
        return None
    again = video_batch_request(status.retry_data)
    if again:
        return _batch(status.retry_data, str(native_id), "/video", _rerun_job("video_batch", *again))
    shown = _batch(status.retry_data, str(native_id), "/video")
    _show_what_ran(shown, _as_dict((status.retry_data or {}).get("params")))
    return shown


def _image_batch(native_id: str) -> Optional[dict]:
    from backend.services.batch_image_generator import get_batch_image_generator

    status = get_batch_image_generator().find_batch_status(str(native_id))
    if status is None:
        return None
    if getattr(status, "kind", None) == "infographic":
        return _batch(status.retry_data, str(native_id), "/infographic")
    body = image_batch_request(status.retry_data)
    return _batch(status.retry_data, str(native_id), "/batch-images",
                  _rerun_job("image_batch", "prompts", body) if body else None)


# --- the other kinds ----------------------------------------------------------------

def audio_jobs_dir() -> Path:
    from backend.config import UPLOAD_DIR

    return Path(UPLOAD_DIR) / "Audio" / ".jobs"


def read_audio_job(job_id: str) -> Optional[dict]:
    """The Audio Foundry's record of a job, whole: its own status reply cuts long text."""
    if not str(job_id).isalnum():
        return None
    try:
        data = json.loads((audio_jobs_dir() / f"{job_id}.json").read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# A voice clip's record -> the generate_speech arguments that make it again. A
# clip with a setting the tool has no argument for (a reference recording) is
# shown without that offer.
_SPEECH_ARGUMENTS = {
    "text": "text", "backend": "engine", "voice_id": "voice",
    **{k: k for k in ("emotion", "exaggeration", "cfg_weight", "temperature", "seed", "chatterbox_model")},
}
_SPEECH_UNSAID = {"output_format", "word_times"}


def _audio(native_id: str) -> Optional[dict]:
    record = read_audio_job(str(native_id))
    if record is None:
        return None
    params = _as_dict(record.get("params"))
    # A cover names its recording by a path the music route does not take from a
    # client, so it would come back as a new song: start those on the Audio page.
    if record.get("intent") == "music" and not params.get("cover_path"):
        return _answer(with_values(kind_fields("music"), params),
                       job={"type": "music", "variant": "music", "request": params, "path": {}}, page="/audio")
    if record.get("intent") == "voice" and not set(_filled(params)) - set(_SPEECH_ARGUMENTS) - _SPEECH_UNSAID:
        arguments = {_SPEECH_ARGUMENTS[k]: v for k, v in _filled(params).items() if k in _SPEECH_ARGUMENTS}
        return _answer(with_values(tool_fields("generate_speech"), arguments),
                       job={"type": "tool_call", "variant": None, "path": {},
                            "request": {"tool_name": "generate_speech", "parameters": arguments}}, page="/audio",
                       raw=params)
    return _read_only(params, "/audio", adjust=_audio_adjust(record))


def _audio_adjust(record: dict) -> Optional[dict]:
    document_id = _as_dict(record.get("result")).get("document_id")
    if not document_id:
        return None
    try:
        from backend.services.media_recipe import recipe_for_document

        return (recipe_for_document(int(document_id)) or {}).get("adjust")
    except Exception as e:  # noqa: BLE001 - the settings still show without the link
        logger.debug("No recipe for audio document %s: %s", document_id, e)
        return None


def _upscale(native_id: str) -> Optional[dict]:
    from backend.services.upscale_supervisor import get_supervisor

    payload = get_supervisor().request_of(str(native_id))
    if payload is None:
        return None
    kind, saved = payload
    if kind != "video":
        return _read_only(saved, "/upscaling")
    # The output path is worked out again, so a new job does not replace this one's file.
    request = {k: v for k, v in saved.items() if k != "output_path"}
    return _answer(with_values(kind_fields("upscale"), request),
                   job={"type": "upscale", "variant": "video", "request": request, "path": {}}, page="/upscaling",
                   raw=saved)


def _production(native_id: str) -> Optional[dict]:
    from backend.models import Production, db
    from backend.services.production_service import GPU_WAIT_KEY

    row = db.session.get(Production, int(native_id))
    if row is None:
        return None
    request = _filled({"name": row.name, "script_text": row.script_text, "project_id": row.project_id,
                       "settings": {k: v for k, v in _as_dict(row.settings_json).items() if k != GPU_WAIT_KEY}})
    return _answer(with_values(kind_fields("film_crew", "start"), request),
                   job={"type": "film_crew", "variant": "start", "request": request, "path": {}}, page="/film-crew")


def _music_video(native_id: str) -> Optional[dict]:
    from backend.models import MusicVideo, db

    row = db.session.get(MusicVideo, int(native_id))
    if row is None:
        return None
    values = {"name": row.name, "style_prompt": row.style_prompt, "song_path": row.song_path,
              **_as_dict(row.settings_json)}
    return _read_only(values, "/music-video", adjust={"path": "/music-video", "query": {"id": row.id}})


def _lora_train(native_id: str) -> Optional[dict]:
    from backend.models import Subject, db
    from backend.services.lora_training_settings import settings_for_subject

    row = db.session.get(Subject, int(native_id))
    if row is None:
        return None
    request = {"training_settings": _filled(settings_for_subject(row))}
    return _answer(with_values([], request),
                   job={"type": "cast_lora", "variant": "train", "request": request,
                        "path": {"subject_id": str(row.id)}}, page="/cast")


def _training(native_id: str) -> Optional[dict]:
    from backend.models import TrainingJob, db

    row = db.session.get(TrainingJob, int(native_id))
    if row is None:
        return None
    request = _filled({"name": row.name, "base_model": row.base_model, "output_model_name": row.output_model_name,
                       "dataset_id": row.dataset_id, "device_profile_id": row.device_profile_id,
                       "config": _as_dict(row.config_json)})
    startable = all(request.get(k) for k in ("name", "base_model", "dataset_id"))
    return _answer(with_values([], request), page="/training",
                   job={"type": "model_training", "variant": "new", "request": request, "path": {}}
                   if startable else None)


def _self_improvement(native_id: str) -> Optional[dict]:
    from backend.models import SelfImprovementRun, db

    row = db.session.get(SelfImprovementRun, int(native_id))
    return None if row is None else _read_only({"trigger": row.trigger}, "/self-improvement")


def _experiment(native_id: str) -> Optional[dict]:
    from backend.models import ExperimentRun, db

    row = db.session.get(ExperimentRun, str(native_id))
    if row is None:
        return None
    return _read_only({k: getattr(row, k) for k in (
        "parameter_changed", "old_value", "new_value", "hypothesis", "proposal_source", "proposer_model",
        "judge_model")}, None)


def _video_analysis(native_id: str) -> Optional[dict]:
    from backend.services.video_style import jobs

    record = jobs.load_job(str(native_id))
    return None if record is None else _read_only(
        {"video_path": record.get("video_path"), **_as_dict(record.get("settings"))}, None)


def _swarm(native_id: str) -> Optional[dict]:
    from backend.services.job_registry import load_swarm

    row = load_swarm(str(native_id))
    return None if row is None else _read_only(
        {k: row.get(k) for k in ("plan_path", "repo_path", "flight_mode", "max_agents", "auto_merge")}, "/swarm")


def _video_render(native_id: str) -> Optional[dict]:
    """A live render. A batch clip's request is its batch's; any other render
    (an editor export, a music video clip) shows what its entry was opened with."""
    from backend.services.job_registry import _event_additional, _load_video_render

    event = _load_video_render(str(native_id))
    if event is None:
        return None
    additional = _event_additional(event)
    batch_id = additional.get("batch_id")
    if batch_id and not additional.get("fallback"):
        found = _video_gen(str(batch_id))
        if found is not None:
            return found
    return _read_only({k: v for k, v in additional.items() if k != "fallback"}, None)


def _batch_csv(native_id: str) -> Optional[dict]:
    """A CSV batch is started as a scheduler row of the same number
    (generation_api.generate_batch_csv_route); its settings are that row's."""
    from backend.models import Task, db

    row = db.session.get(Task, int(native_id)) if str(native_id).isdigit() else None
    if row is None or not str(row.type or "").startswith("batch_csv"):
        return _no_settings()
    return _task(str(native_id))


def _no_settings() -> dict:
    return {**_answer([], raw=None), "no_settings": "kind"}


# Kinds that keep nothing a job was started with: a progress entry, a demo step.
_NO_SETTINGS = frozenset({JobKind.UNIFIED_PROGRESS, JobKind.DEMO})

_READERS: dict[JobKind, Callable[[str], Optional[dict]]] = {
    JobKind.TASK: _task,
    JobKind.OUTREACH: _task,
    JobKind.PUBLISH: _task,
    JobKind.WEBSITE: _task,
    JobKind.VIDEO_GEN: _video_gen,
    JobKind.IMAGE_BATCH: _image_batch,
    JobKind.AUDIO: _audio,
    JobKind.UPSCALE: _upscale,
    JobKind.PRODUCTION: _production,
    JobKind.MUSIC_VIDEO: _music_video,
    JobKind.LORA_TRAIN: _lora_train,
    JobKind.TRAINING: _training,
    JobKind.SELF_IMPROVEMENT: _self_improvement,
    JobKind.EXPERIMENT: _experiment,
    JobKind.VIDEO_ANALYSIS: _video_analysis,
    JobKind.SWARM: _swarm,
    JobKind.VIDEO_RENDER: _video_render,
    JobKind.BATCH_CSV: _batch_csv,
}


def settings_for(kind: JobKind, native_id: str) -> Optional[dict]:
    """The job's settings, or None when the job or its record is gone. A kind
    that keeps no settings answers with no fields and ``no_settings``."""
    read = _READERS.get(kind)
    return _no_settings() if read is None else read(native_id)
