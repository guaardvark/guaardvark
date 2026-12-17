"""What one job of any kind was made with, and how to make it again.

``settings_for(kind, native_id)`` reads the record each feature already keeps
and returns::

    {"fields": [...],      backend/services/job_fields.py, with values
     "job": {...} | None,  {type, variant, request, path}: saving this through
                           /api/night-shift/jobs makes the job again
     "adjust": {...} | None,  {path, query}: the page that made it, opened with
                           these settings filled in
     "page": str | None}   the page the work shows on

A kind whose start request is known has ``job`` and is edited on the Jobs
page. A kind with too much to its form for that (a render batch made on its
own page) has ``adjust``. The rest can be read here and started on ``page``.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable, Optional

from backend.services.job_fields import kind_fields, tool_fields, with_values
from backend.services.job_types import JobKind

logger = logging.getLogger(__name__)


def _answer(fields: list, *, job: Optional[dict] = None, adjust: Optional[dict] = None,
            page: Optional[str] = None) -> dict:
    return {"fields": fields, "job": job, "adjust": adjust, "page": page}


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


def _read_only(values: dict, page: Optional[str], adjust: Optional[dict] = None) -> dict:
    return _answer(with_values([], _filled(values)), page=page, adjust=adjust)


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
    return _read_only(values, page)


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


def _batch(saved: Optional[dict], batch_id: str, page: str) -> dict:
    if not saved:
        return _answer([], page=page)
    return _read_only(_batch_values(saved), page, adjust={"path": page, "query": {"retry": batch_id}})


def _video_gen(native_id: str) -> Optional[dict]:
    from backend.services.batch_video_generator import get_batch_video_generator

    status = get_batch_video_generator().get_batch_status(str(native_id))
    return None if status is None else _batch(status.retry_data, str(native_id), "/video")


def _image_batch(native_id: str) -> Optional[dict]:
    from backend.services.batch_image_generator import get_batch_image_generator

    status = get_batch_image_generator().find_batch_status(str(native_id))
    if status is None:
        return None
    page = "/infographic" if getattr(status, "kind", None) == "infographic" else "/batch-images"
    return _batch(status.retry_data, str(native_id), page)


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
                            "request": {"tool_name": "generate_speech", "parameters": arguments}}, page="/audio")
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
    kind, request = payload
    if kind != "video":
        return _read_only(request, "/upscaling")
    # The output path is worked out again, so a new job does not replace this one's file.
    request = {k: v for k, v in request.items() if k != "output_path"}
    return _answer(with_values(kind_fields("upscale"), request),
                   job={"type": "upscale", "variant": "video", "request": request, "path": {}}, page="/upscaling")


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
}


def settings_for(kind: JobKind, native_id: str) -> Optional[dict]:
    """The job's settings, or None when the job or its record is gone. A kind
    that keeps no settings answers with no fields."""
    read = _READERS.get(kind)
    return _answer([]) if read is None else read(native_id)
