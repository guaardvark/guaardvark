"""FastAPI entrypoint for Audio Foundry.

Single worker, sync endpoints (uvicorn runs them in its default thread pool —
same pattern as vision_pipeline). Skeleton phase: the three /generate/* routes
return 501 because no backends are registered yet. /health and /status work.
"""
from __future__ import annotations

import importlib.util
import logging
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ConfigDict

# Names only — this module keeps torch inside its methods, so importing it
# here does not pull the ML stack into service startup.
from backends.base import GenerationCancelled
from backends.voice_gen_chatterbox import EMOTION_PRESETS
from backends.voice_markup import ALL_EMOTION_NAMES, PauseSegment, parse_script, strip_markup
from backends import voice_gen_chatterbox_mtl as chatterbox_mtl
from backends import voice_gen_chatterbox_turbo as chatterbox_turbo
from backends.kokoro_voices import UnknownVoice, check_voice_id
from backends import saved_voices
from backends import sing_in_voice
from backends import voice_consent
from backends.voice_consent import ConsentRequired, require_consent
from service.bootstrap import bootstrap
from service.config_loader import load_config, resolve_backend_url
from service.dispatcher import BackendUnavailable, Dispatcher, Intent, NotWired
from service.jobs import JobManager
from service.orchestrator_client import OrchestratorClient
from service.registration import cover_display_name, register_output, spoken_display_name, sung_display_name

logger = logging.getLogger(__name__)

_EMOTION_PATTERN = "^(?i)(" + "|".join(sorted(ALL_EMOTION_NAMES)) + ")$"

# ---------- request models ---------------------------------------------------
# Kept lenient at skeleton phase. Each backend tightens its own fields when wired.

class FxRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    # Omitted or "stable-audio-open": Stable Audio Open 1.0. "stable-audio-3-medium":
    # the optional Stable Audio 3 Medium (backends/audio_fx.py), refused until installed.
    model: Optional[str] = Field(None, pattern=r"^(stable-audio-open|stable-audio-3-medium)$")
    prompt: str = Field(..., min_length=1)
    # The ceiling here is the longest any FX model makes; each model's own limit
    # is checked in generate_fx (backends/audio_fx.max_duration_s).
    duration_s: float = Field(10.0, gt=0, le=330.0)
    output_format: str = Field("wav", pattern="^(wav|mp3)$")
    seed: Optional[int] = None
    async_mode: bool = Field(False, alias="async")


class VoiceRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    text: str = Field(..., min_length=1)
    backend: str = Field("auto", pattern="^(auto|chatterbox|kokoro)$")
    reference_clip_path: Optional[str] = None
    voice_id: Optional[str] = None
    # Chatterbox only: a named preset over the sampling controls below.
    # Validated here rather than in the backend because the dispatcher's 'auto'
    # mode falls back to Kokoro on any Chatterbox error — a typo would
    # otherwise return a completely different voice instead of an error.
    emotion: Optional[str] = Field(None, pattern=_EMOTION_PATTERN)
    # Chatterbox only; each overrides the preset when set.
    exaggeration: Optional[float] = Field(None, ge=0.0, le=2.0)
    cfg_weight: Optional[float] = Field(None, ge=0.0, le=1.0)
    temperature: Optional[float] = Field(None, gt=0.0, le=2.0)
    # Reproduces a take exactly. The backend has always honoured this; it was
    # missing here, so callers could not reach it.
    seed: Optional[int] = None
    # Chatterbox only: the language to speak, a code from
    # backends/chatterbox_mtl_files.json. Anything but English needs the
    # optional Chatterbox Multilingual install.
    language: Optional[str] = Field(None, max_length=8)
    # Chatterbox only: 'multilingual' speaks English with the multilingual model;
    # 'turbo' uses the optional fast model with native reaction tags.
    chatterbox_model: Optional[str] = Field(None, pattern="^(english|multilingual|turbo)$")
    output_format: str = Field("wav", pattern="^(wav|mp3)$")
    async_mode: bool = Field(False, alias="async")
    # With async: queue a job however short the text, so the caller always
    # gets a job id to poll (MCP's generate_speech, which must answer before
    # its client's call timeout even on a cold model load).
    queue: bool = False
    # False leaves the clip out of the media library, for a caller that keeps
    # the file itself and speaks a whole script a sentence at a time.
    register: bool = True
    # Kokoro: return when each word starts and ends, in meta.words.
    word_times: bool = False


class MusicRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    # Omitted or "ace-step": ACE-Step v1. "ace-step-1.5": the optional ACE-Step 1.5
    # (backends/music_gen.py), refused until it is installed.
    model: Optional[str] = Field(None, pattern=r"^(ace-step|ace-step-1\.5)$")
    lyrics: Optional[str] = None
    style_prompt: str = Field(..., min_length=1)
    # Accepted for API compatibility but never applied: neither ACE-Step v1 nor 1.5
    # has negative conditioning. The result reports negative_prompt_applied: false.
    negative_prompt: Optional[str] = None
    duration_s: float = Field(60.0, gt=0, le=240.0)
    instrumental_only: bool = False
    output_format: str = Field("wav", pattern="^(wav|mp3)$")
    seed: Optional[int] = None
    async_mode: bool = Field(False, alias="async")
    # ACE-Step 1.5. A bpm, key, meter or language the person stated or edited.
    # Empty means the planner may choose. arrangement_accepted means the
    # caption is already the one to render, and must not be planned again.
    bpm: Optional[int] = Field(None, ge=30, le=300)
    keyscale: Optional[str] = Field(None, max_length=32)
    timesignature: Optional[str] = Field(None, max_length=8)
    vocal_language: Optional[str] = Field(None, max_length=16)
    arrangement_accepted: bool = False
    # ACE-Step 1.5: render this text as sent, with no planner at any stage.
    # audio_sketch lets the planner lay out audio codes under that same text.
    direct: bool = False
    audio_sketch: bool = False
    # ACE-Step 1.5: a new take of this recording, at its length, in style_prompt.
    # Full path of an audio file in the uploads folder or this service's output folder.
    cover_path: Optional[str] = Field(None, min_length=1)
    # How closely the cover follows the recording, 0 (loosely) to 1 (closely).
    cover_strength: Optional[float] = Field(None, ge=0.0, le=1.0)
    # The recording's name in the library, for naming the cover; its file name otherwise.
    cover_title: Optional[str] = Field(None, max_length=200)
    # The song's title as typed in the Music tab, for its name in the library.
    title: Optional[str] = Field(None, max_length=200)


class SingRequest(BaseModel):
    """A song's vocal re-sung in a saved voice (backends/sing_in_voice.py). Always a job."""
    # Full path of an audio file in the uploads folder or this service's output folder.
    song_path: str = Field(..., min_length=1)
    # A saved voice, ``clone:<clip>``; built-in voices cannot sing.
    voice_id: str = Field(..., min_length=1)
    # Put the song's own notes back after the voice is changed (the WORLD vocoder step).
    keep_melody: bool = True
    # The song's name in the library, for naming the result; its file name otherwise.
    title: Optional[str] = Field(None, max_length=200)
    # False leaves the result out of the media library.
    register: bool = True


# ---------- app setup --------------------------------------------------------

_GUARD_MODULE = "guaardvark_sidecar_guard"


def _load_guard():
    """backend/utils/sidecar_guard.py, loaded by path: this service runs in
    its own venv, outside the backend package."""
    loaded = sys.modules.get(_GUARD_MODULE)
    if loaded is not None:
        return loaded
    path = Path(__file__).resolve().parents[3] / "backend" / "utils" / "sidecar_guard.py"
    spec = importlib.util.spec_from_file_location(_GUARD_MODULE, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules[_GUARD_MODULE] = module
    return module


# The backend and the Studio poll /health and the status endpoints every few
# seconds, which buried everything else in this service's log. Successful reads
# are not logged; writes (the requests that did something) and every error are.
class _QuietReadsFilter(logging.Filter):
    def filter(self, record):
        args = record.args
        if isinstance(args, tuple) and len(args) >= 5:
            try:
                return not (args[1] in ("GET", "HEAD") and int(args[4]) < 400)
            except (TypeError, ValueError):
                return True
        return True


logging.getLogger("uvicorn.access").addFilter(_QuietReadsFilter())

# No CORS middleware: browsers never call this service. The Studio goes
# through the backend's /api/audio-foundry proxy, and every other caller is a
# process on this machine (scripts/start.sh binds 127.0.0.1). A page whose
# name was re-pointed at 127.0.0.1 is still a browser on this machine, so the
# Host check refuses any request addressed to a name that is not this one's.
app = FastAPI(
    title="Audio Foundry",
    version="0.1.0",
    description="Audio generation plugin for Guaardvark (voiceover, SFX, music).",
)
app.add_middleware(_load_guard().HostCheckASGIMiddleware)

# Generations answered inline never get a job id, so GET /jobs alone cannot
# tell the backend that a voice-over or a song is being made. This counts the
# POST /generate/* and /plan/* requests still open (a streamed reply stays
# open until its last chunk); a queued request returns 202 at once and is
# covered by its job.
_inline = {"active": 0}


class _InlineGenerationCounter:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        counted = (
            scope.get("type") == "http"
            and scope.get("method") == "POST"
            and str(scope.get("path", "")).startswith(("/generate/", "/plan/"))
        )
        if not counted:
            await self.app(scope, receive, send)
            return
        _inline["active"] += 1
        try:
            await self.app(scope, receive, send)
        finally:
            _inline["active"] -= 1


app.add_middleware(_InlineGenerationCounter)

_config = load_config()

# GPU orchestrator client — talks to the main Guaardvark backend over HTTP
# so the dispatcher can request VRAM and trigger eviction of other models
# (Ollama, ComfyUI, ...) before loading an audio backend.
_gpu_cfg = _config.get("runtime", {}).get("gpu", {})
_reg_cfg = _config.get("runtime", {}).get("registration", {})
_orch_client = OrchestratorClient(
    backend_url=_reg_cfg.get("backend_url"),
    enabled=_gpu_cfg.get("orchestrator_enabled", True),
)

_dispatcher = Dispatcher(orchestrator=_orch_client)
_dispatcher.gpu_wait_s = float(_gpu_cfg.get("wait_for_gpu_s", _dispatcher.gpu_wait_s) or 0)
threading.Thread(target=_dispatcher.forget_slots_from_before, name="audio-forget-slots", daemon=True).start()
_dispatcher.start_idle_unloader(int(_gpu_cfg.get("idle_unload_s", 0) or 0))
bootstrap(_dispatcher, _config)


# ---- async job plumbing -----------------------------------------------------
from pathlib import Path as _Path

_PROJECT_ROOT = _Path(__file__).resolve().parent.parent.parent.parent
_out_dir = _PROJECT_ROOT / _config.get("runtime", {}).get("output", {}).get("dir", "data/outputs/audio")
_async_cfg = _config.get("runtime", {}).get("async", {}) or {}
# Back-compat: honor the old celery.async_threshold_s if async.threshold_s is absent.
_ASYNC_THRESHOLD_S = float(
    _async_cfg.get("threshold_s",
                   _config.get("runtime", {}).get("celery", {}).get("async_threshold_s", 5))
)
_CHARS_PER_SEC_EST = float(_async_cfg.get("chars_per_sec_est", 30))
_MUSIC_RT_FACTOR = float(_async_cfg.get("music_realtime_factor", 1.5))
_FX_RT_FACTOR = float(_async_cfg.get("fx_realtime_factor", 1.2))
_ASYNC_ENABLED = bool(_async_cfg.get("enabled", True))


def _finalize(result, intent: Intent | None = None, params: dict | None = None, register: bool = True,
              display_name: str | None = None) -> dict:
    """Register the output and build the response dict. Shared by the inline
    path and the async worker so the shape is identical.

    Spoken clips are filed in their own subfolder under a name taken from their
    text, so chat replies and narration don't bury the music and effects.
    ``display_name`` is the name Files shows when the caller has one."""
    reg_cfg = _config.get("runtime", {}).get("registration", {})
    doc = None
    registration_error = None
    if reg_cfg.get("enabled", True) and register:
        backend_url = resolve_backend_url(reg_cfg.get("backend_url"))
        subfolder, filename = None, display_name
        if intent == Intent.VOICE:
            subfolder = _config.get("runtime", {}).get("output", {}).get("voice_subdir", "Voice")
            filename = spoken_display_name((params or {}).get("text"), Path(result.path).suffix)
        elif (params or {}).get("cover_path") and not filename:
            # The recording's name in the library, or its file name.
            title = params.get("cover_title") or Path(params["cover_path"]).stem
            filename = cover_display_name(title, Path(result.path).suffix)
        doc = register_output(
            result,
            backend_url=backend_url,
            folder=reg_cfg.get("folder", "Audio"),
            subfolder=subfolder,
            filename=filename,
            # A song without a name here is named by the backend, like every engine's.
            name_as_song=intent == Intent.MUSIC,
            song_title=(params or {}).get("title"),
        )
        if doc is None:
            registration_error = (
                f"Audio generated and saved to {result.path}, but registering it "
                f"with the Guaardvark backend at {backend_url} failed — it won't "
                f"appear in the media library until the backend is reachable "
                f"(check FLASK_PORT in .env matches the running backend)."
            )
    response = {
        "path": str(result.path),
        "duration_s": result.duration_s,
        "sample_rate": result.sample_rate,
        "meta": result.meta,
        "document_id": doc.get("id") if doc else None,
    }
    if registration_error:
        response["registration_error"] = registration_error
    return response


def _job_runner(intent_value: str, params: dict, progress_cb, cancel_event) -> dict:
    if intent_value == sing_in_voice.JOB:
        return _run_sing(params, progress_cb, cancel_event)
    result = _dispatcher.generate(
        Intent(intent_value), progress_cb=progress_cb, cancel_event=cancel_event, **params,
    )
    _keep_unless_cancelled(result, cancel_event)
    return _finalize(result, Intent(intent_value), params)


def _keep_unless_cancelled(result, cancel_event) -> None:
    """The last moment a cancel counts: past it the file is in the library. One
    that came while an engine finished its file removes the file."""
    if not cancel_event.close():
        Path(result.path).unlink(missing_ok=True)
        raise GenerationCancelled("cancelled before the result was filed")


def _song_roots() -> list[Path]:
    """The folders a song to re-sing may be read from: the uploads folder (the
    library) and this service's output folder."""
    return [voice_consent.uploads_dir(), _out_dir]


def _run_sing(params: dict, progress_cb, cancel_event) -> dict:
    """The job behind POST /generate/sing. The song and the voice are checked
    again here, and the voice once more when the card is free: consent may be
    withdrawn while the job is queued or waits for the GPU."""
    song = sing_in_voice.locate_song(params["song_path"], _song_roots())
    voice_label = saved_voices.display_name(saved_voices.resolve(params["voice_id"]))

    def work():
        return sing_in_voice.run(
            song, saved_voices.resolve(params["voice_id"]), _out_dir,
            voice_id=params["voice_id"], voice_label=voice_label,
            keep_melody=bool(params.get("keep_melody", True)),
            progress_cb=progress_cb, cancel_event=cancel_event,
        )

    result = _dispatcher.run_transient(
        sing_in_voice.JOB, sing_in_voice.reserve_mb(), work,
        progress_cb=progress_cb, cancel_event=cancel_event,
    )
    _keep_unless_cancelled(result, cancel_event)
    name = sung_display_name(params.get("title") or song.stem, voice_label, Path(result.path).suffix)
    return _finalize(result, register=bool(params.get("register", True)), display_name=name)


_jobs = JobManager(
    runner=_job_runner,
    jobs_dir=_out_dir / ".jobs",
    retention=int(_async_cfg.get("job_retention", 50)),
)


def _estimate_seconds(intent: Intent, params: dict) -> float:
    if intent == Intent.VOICE:
        raw_text = params.get("text", "")
        spoken = strip_markup(raw_text)
        parsed = parse_script(raw_text, keep_reactions=True)
        pause_s = sum(it.duration_s for it in parsed.items if isinstance(it, PauseSegment))
        return (len(spoken) / max(_CHARS_PER_SEC_EST, 1.0)) + pause_s
    if intent == Intent.MUSIC:
        return float(params.get("duration_s", 60.0)) * _MUSIC_RT_FACTOR
    if intent == Intent.FX:
        return float(params.get("duration_s", 10.0)) * _FX_RT_FACTOR
    return 0.0


def _dispatch(intent: Intent, req) -> Any:
    """Inline if short / async not requested; otherwise queue a job and 202.
    ``queue`` (voice) queues whatever the estimate."""
    # Fail fast before accepting a job: a backend that can't run on this
    # machine (e.g. SAO without CUDA) must 503 here, not crash the job later.
    try:
        _dispatcher.check_available(intent)
    except NotWired as e:
        raise HTTPException(status_code=501, detail=str(e))
    except BackendUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    params = req.model_dump(exclude_none=True)
    want_async = bool(params.pop("async_mode", False))
    always_queue = bool(params.pop("queue", False))
    register = bool(params.pop("register", True))
    est = _estimate_seconds(intent, params)
    if _ASYNC_ENABLED and want_async and (always_queue or est >= _ASYNC_THRESHOLD_S):
        job_id = _jobs.submit(intent.value, params)
        return JSONResponse(status_code=202, content={
            "mode": "async",
            "job_id": job_id,
            "status": "queued",
            "estimate_s": round(est, 1),
            "poll_url": f"/jobs/{job_id}",
        })
    return _run(intent, params, register=register)


# ---------- endpoints --------------------------------------------------------

@app.get("/health")
def health() -> dict[str, str]:
    """Liveness only. Does not load any backend. start.sh polls this."""
    return {"status": "ok", "service": "audio_foundry"}


@app.get("/status")
def status() -> dict[str, Any]:
    """Full service snapshot — what's registered, what's loaded, what's idle."""
    return {
        "service": "audio_foundry",
        "version": _config["manifest"].get("version", "0.0.0"),
        "port": _config["manifest"].get("port"),
        "backends": _dispatcher.status(),
    }


@app.get("/config")
def get_config() -> dict[str, Any]:
    """Return the merged manifest+runtime config, with secrets stripped (none yet)."""
    return _config


@app.post("/config/reload")
def reload_config() -> dict[str, Any]:
    """Hot-reload config from disk. Some changes (ports, models) still require restart."""
    global _config
    _config = load_config()
    return {"status": "reloaded", "config": _config}


@app.post("/evict/{intent}")
def evict_backend(intent: str) -> dict[str, Any]:
    """Force-unload a backend to free VRAM. Called by main backend or orchestrator."""
    try:
        it = Intent(intent)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid intent: {intent}")

    unloaded = _dispatcher.unload(it)
    return {"intent": intent, "unloaded": unloaded}


@app.get("/voices")
def list_voices() -> dict[str, Any]:
    """Return the available voice catalog grouped by backend.

    Kokoro voices come from backends/kokoro_voices.json; each carries
    ``installed``, true when its voice pack is in the local Hugging Face cache,
    and ``language_installed``, false when its language's phonemizer is not in
    this environment (the group then names the Manage-models row to Install).
    A voice missing either is refused at generation with an Install hint
    rather than downloaded. Chatterbox voices come from reference clips at
    request-time, so the Chatterbox section just describes the contract.
    ``saved`` lists the cloned voices that can be sent as ``voice_id``
    (``clone:<clip>``): the reference clips with a consent record.

    Frontend uses this to render the voice picker dropdown so we don't have
    to redeploy the UI when the catalog changes.
    """
    from backends import kokoro_voices
    from backends.hub_weights import cached_hub_file

    catalog = kokoro_voices.load_catalog()
    repo = kokoro_voices.hf_repo()
    groups = kokoro_voices.voice_groups(
        lambda voice_id: cached_hub_file(repo, kokoro_voices.voice_file(voice_id)) is not None
    )
    missing = chatterbox_mtl.missing_weights()
    turbo_missing = chatterbox_turbo.missing_weights()
    return {
        "saved": saved_voices.list_voices(),
        "kokoro": {"default": catalog["default"], "groups": groups},
        "chatterbox": {
            "type": "reference_clip",
            "description": (
                "Zero-shot voice cloning from a 5-10s reference clip imported in Audio Studio "
                "with consent recorded. Pass its path as `reference_clip_path` in the "
                "/generate/voice request; a clip without a consent record is refused (403). "
                "`language` picks the language; any but 'en' needs Chatterbox Multilingual, "
                "and a language whose row has `available` false needs its `pack` installed too."
            ),
            "multilingual": {
                "installed": not missing,
                "missing": missing,
                "install": {"id": chatterbox_mtl.INSTALL_ID, "name": chatterbox_mtl.INSTALL_NAME},
                "languages": chatterbox_mtl.language_rows(),
            },
            "turbo": {
                "installed": not turbo_missing,
                "missing": turbo_missing,
                "install": {"id": chatterbox_turbo.INSTALL_ID, "name": chatterbox_turbo.INSTALL_NAME},
            },
        },
    }


@app.post("/generate/fx")
def generate_fx(req: FxRequest) -> Any:
    from backends.audio_fx import max_duration_s, model_of

    model = model_of({"model": req.model})
    sao_max = _config.get("runtime", {}).get("backends", {}).get("audio_fx", {}).get("max_duration_s", 47.0)
    limit = max_duration_s(model, sao_max)
    if req.duration_s > limit:
        raise HTTPException(
            status_code=422,
            detail=f"{model} makes up to {limit:g} s; {req.duration_s:g} s was asked for.",
        )
    return _dispatch(Intent.FX, req)


def _checked_voice_request(req: VoiceRequest) -> VoiceRequest:
    """Refuse, before any job is queued or model loaded, a request that could
    only be answered with a different voice than it names (routing rules in
    backends/voice_gen.py):

    * a reference clip without a consent record (403); ChatterboxBackend
      checks again when it clones. The clip travels on as the real path that
      was checked, and decides the voice, so voice_id is then not used.
      A saved voice (voice_id ``clone:<clip>``) is such a clip, named by id;
    * a voice_id with backend 'chatterbox', which has no built-in voices, or
      one that is not a catalog Kokoro voice (400);
    * a language Chatterbox does not speak, or one sent with a Kokoro voice
      (400), and one that needs Chatterbox Multilingual, or its language pack,
      before it is installed (409).

    A request that names a language and no voice is spoken in the saved voice
    that is that language's default (_with_language_default), when it has one.
    """
    req = _with_language_default(req)
    if not req.reference_clip_path and saved_voices.is_saved_voice_id(req.voice_id):
        req = _with_saved_voice(req)
    _check_chatterbox_language(req)
    if req.reference_clip_path:
        try:
            clip = require_consent(req.reference_clip_path)
        except ConsentRequired as e:
            raise HTTPException(status_code=403, detail=str(e))
        return req.model_copy(update={"reference_clip_path": str(clip)})
    if req.voice_id:
        if req.backend == "chatterbox":
            raise HTTPException(status_code=400, detail=(
                f"Chatterbox has no built-in voices, so voice_id '{req.voice_id}' cannot be "
                "used with backend 'chatterbox'. Use backend 'kokoro' or 'auto' for a "
                "built-in voice, or a reference clip to clone one."))
        try:
            voice_id = check_voice_id(req.voice_id)
        except UnknownVoice as e:
            raise HTTPException(status_code=400, detail=str(e))
        _require_voice_language(voice_id)
    return req


def _with_language_default(req: VoiceRequest) -> VoiceRequest:
    """The request with its language's default voice (backends/saved_voices.py)
    named, when it names a language and no voice or clip. A named voice or
    clip always wins, and Kokoro is left alone: it has no saved voices.
    Without a default the request is unchanged, so it is spoken by the stock
    voice as before."""
    if req.reference_clip_path or req.voice_id or req.backend == "kokoro" or not req.language:
        return req
    try:
        language = chatterbox_mtl.normalize_language(req.language)
    except chatterbox_mtl.UnsupportedLanguage:
        return req  # _check_chatterbox_language refuses it with the reason
    voice_id = saved_voices.default_voice_for(language)
    return req.model_copy(update={"voice_id": voice_id}) if voice_id else req


def _with_saved_voice(req: VoiceRequest) -> VoiceRequest:
    """The request with its saved voice (backends/saved_voices.py) turned into
    the clip it names. Chatterbox speaks it whatever backend was asked for:
    callers that only know built-in voices send 'kokoro' with every voice id,
    and Kokoro cannot speak a cloned voice."""
    try:
        clip = saved_voices.resolve(req.voice_id)
    except ConsentRequired as e:
        raise HTTPException(status_code=403, detail=str(e))
    backend = "chatterbox" if req.backend == "kokoro" else req.backend
    return req.model_copy(update={
        "reference_clip_path": str(clip), "voice_id": None, "backend": backend})


def _check_chatterbox_language(req: VoiceRequest) -> None:
    """The Chatterbox language and model checks of _checked_voice_request."""
    if not req.language and not req.chatterbox_model:
        return
    try:
        multilingual = chatterbox_mtl.wants_multilingual(req.model_dump())
    except chatterbox_mtl.UnsupportedLanguage as e:
        raise HTTPException(status_code=400, detail=str(e))
    turbo = chatterbox_turbo.wants_turbo(req.model_dump())
    kokoro = req.backend == "kokoro" or (req.voice_id and not req.reference_clip_path)
    if kokoro:
        if multilingual or turbo:
            raise HTTPException(status_code=400, detail=(
                "language and chatterbox_model choose Chatterbox; a Kokoro voice "
                "speaks the language it was made for. Pick a Kokoro voice in that language, "
                "or use Chatterbox without a voice_id."))
        return
    if multilingual:
        from backends.hub_weights import WeightsNotInstalled
        try:
            chatterbox_mtl.require_installed()
            chatterbox_mtl.require_language(chatterbox_mtl.normalize_language(req.language))
        except WeightsNotInstalled as e:
            raise HTTPException(status_code=409, detail=str(e))
    elif turbo:
        from backends.hub_weights import WeightsNotInstalled
        try:
            chatterbox_turbo.require_installed()
        except WeightsNotInstalled as e:
            raise HTTPException(status_code=409, detail=str(e))


def _require_voice_language(voice_id: str) -> None:
    """409 before a job is accepted when the voice's language is not installed
    (Japanese and Mandarin are their own Install in Manage models)."""
    from backends import kokoro_voices
    from backends.hub_weights import WeightsNotInstalled
    from backends.voice_gen_kokoro import KokoroBackend

    try:
        KokoroBackend._require_language(kokoro_voices.voice_language(voice_id))
    except WeightsNotInstalled as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.post("/generate/voice")
def generate_voice(req: VoiceRequest) -> Any:
    return _dispatch(Intent.VOICE, _checked_voice_request(req))


@app.post("/generate/voice/stream")
def generate_voice_stream(req: VoiceRequest) -> Any:
    """Streaming voice for first-chunk low latency (voice specialist audit rec).

    Yields WAV chunks as Kokoro synthesizes sentence-by-sentence. First chunk
    playable immediately (header included per chunk).
    """
    from starlette.responses import StreamingResponse
    params = _checked_voice_request(req).model_dump(exclude_none=True)
    params.pop("register", None)
    params.pop("word_times", None)
    # The status is sent with the first byte, so every error that can happen
    # before audio exists maps to the same codes as /generate/voice.
    with _http_errors(Intent.VOICE):
        # Force inline load for stream path (chat texts are short)
        with _dispatcher._intent_locks[Intent.VOICE]:
            def _prepare():
                with _dispatcher._state_lock:
                    backend = _dispatcher._backends.get(Intent.VOICE)
                    if backend is None:
                        raise NotWired("No voice backend registered")
                    select = getattr(backend, "select_for_request", None)
                    if select is not None:
                        select(params)
                    if not backend.is_loaded:
                        _dispatcher._load_with_orchestrator(Intent.VOICE, backend)
                    return backend

            _dispatcher.load_when_free(Intent.VOICE, _prepare)
        _dispatcher._last_used[Intent.VOICE] = __import__("time").monotonic()
        backend = _dispatcher._backends[Intent.VOICE]
        if hasattr(backend, "stream"):
            raw_gen = backend.stream(**params)
        else:
            # fallback: full file as one chunk
            res = backend.generate(**params)
            def _one():
                with open(res.path, "rb") as f:
                    yield f.read()
            raw_gen = _one()
    def byte_stream():
        for item in raw_gen:
            if isinstance(item, (tuple, list)):
                yield item[0]
            else:
                yield item
    return StreamingResponse(byte_stream(), media_type="audio/wav")


@app.post("/plan/music")
def plan_music(req: MusicRequest) -> Any:
    """ACE-Step 1.5 only: expand a description into a caption and metadata. No audio."""
    params = req.model_dump(exclude_none=True)
    drop = ("async_mode", "output_format", "negative_prompt", "seed", "arrangement_accepted", "direct", "audio_sketch")
    for key in drop:
        params.pop(key, None)
    # A length the request did not name is the planner's to choose; the model's
    # 60 s default only applies to a render (issue #459).
    if "duration_s" not in req.model_fields_set:
        params.pop("duration_s", None)
    if params.get("model") not in (None, "ace-step-1.5"):
        raise HTTPException(status_code=400, detail="Arrange is for ACE-Step 1.5")
    params["model"] = "ace-step-1.5"
    try:
        arrangement = _dispatcher.plan(Intent.MUSIC, **params)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except NotWired as e:
        raise HTTPException(status_code=501, detail=str(e)) from e
    except BackendUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except Exception as e:
        logger.exception("Music arrangement failed")
        detail = str(e).split("Traceback (most recent call last)")[0]
        raise HTTPException(status_code=500, detail=" ".join(detail.split())[:1000]) from e
    return {"arrangement": arrangement}


@app.post("/generate/music")
def generate_music(req: MusicRequest) -> Any:
    if req.cover_path is not None:
        req = _checked_cover_request(req)
    return _dispatch(Intent.MUSIC, req)


# The longest song MusicRequest takes (duration_s). The longest cover measured:
# 207.5 s, peak 19.84 GiB on a 24 GB card (2026-12-09).
_COVER_LONGEST_S = 240.0


def _checked_cover_request(req: MusicRequest) -> MusicRequest:
    """A cover names ACE-Step 1.5 and a readable recording in the library no longer
    than a song may be. Its length becomes the request's, so the job estimate and
    the result match the recording. Refused with 400 before a job is queued."""
    if req.model != "ace-step-1.5":
        raise HTTPException(status_code=400, detail="Only ACE-Step 1.5 can cover a recording.")
    try:
        recording = sing_in_voice.locate_song(req.cover_path, _song_roots())
    except sing_in_voice.SongNotAllowed as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        import soundfile
        info = soundfile.info(str(recording))
        length = info.frames / info.samplerate
    except Exception:
        raise HTTPException(status_code=400, detail=f"'{recording.name}' could not be read as audio.")
    if length > _COVER_LONGEST_S:
        raise HTTPException(
            status_code=400,
            detail=f"'{recording.name}' is {length:.0f} s long; a cover can be at most {_COVER_LONGEST_S:.0f} s.")
    return req.model_copy(update={"cover_path": str(recording), "duration_s": length})


@app.post("/generate/sing")
def generate_sing(req: SingRequest) -> Any:
    """Re-sing a song's vocal in a saved voice, as a job to poll at /jobs/<id>.

    Refused before a job is queued: a song outside the library folders (400),
    a voice that is not a saved one (400), a saved voice whose clip has no
    consent record (403), and a part that is not installed (409): the
    separator weights, Chatterbox's S3Gen, or the package the melody step
    imports. Nothing is downloaded to make a job runnable.
    """
    from backends.hub_weights import WeightsNotInstalled

    try:
        song = sing_in_voice.locate_song(req.song_path, _song_roots())
    except sing_in_voice.SongNotAllowed as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        saved_voices.resolve(req.voice_id)
    except saved_voices.UnknownSavedVoice as e:
        raise HTTPException(status_code=400, detail=f"{e} Only a saved voice can sing.")
    except ConsentRequired as e:
        raise HTTPException(status_code=403, detail=str(e))
    try:
        sing_in_voice.require_ready(req.keep_melody)
    except (WeightsNotInstalled, sing_in_voice.MelodyStepUnavailable) as e:
        raise HTTPException(status_code=409, detail=str(e))
    params = req.model_dump(exclude_none=True)
    params["song_path"] = str(song)
    job_id = _jobs.submit(sing_in_voice.JOB, params)
    return JSONResponse(status_code=202, content={
        "mode": "async",
        "job_id": job_id,
        "status": "queued",
        "poll_url": f"/jobs/{job_id}",
    })


@app.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job id")
    return job


@app.get("/jobs")
def list_jobs() -> dict[str, Any]:
    return {"jobs": _jobs.list(), "inline_active": _inline["active"]}


@app.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict[str, Any]:
    if not _jobs.cancel(job_id):
        raise HTTPException(status_code=404, detail="Unknown or already-finished job")
    return {"job_id": job_id, "status": "cancelling"}


@app.delete("/jobs")
def clear_jobs() -> dict[str, Any]:
    """Forget finished jobs (records on disk included). Active jobs untouched."""
    return _jobs.clear_finished()


# ---------- helpers ----------------------------------------------------------

def _run(intent: Intent, params: dict[str, Any], register: bool = True) -> dict[str, Any]:
    """Synchronous generate (short inputs / async not requested).

    Translates NotWired to 501, an unknown Kokoro voice id to 400, a clip
    without consent to 403, real errors to 500. Registration of the output as
    a Document happens in _finalize (shared with the async worker) and is
    non-fatal — a failure there doesn't kill the response; the file is on disk.
    """
    # progress_cb/cancel_event are popped if a caller ever sent them by mistake.
    params.pop("progress_cb", None)
    params.pop("cancel_event", None)
    with _http_errors(intent):
        result = _dispatcher.generate(intent, **params)
    return _finalize(result, intent, params, register=register)


@contextmanager
def _http_errors(intent: Intent):
    """A generation error as the HTTP status the caller acts on."""
    try:
        yield
    except HTTPException:
        raise
    except NotWired as e:
        # Valid intent, no backend registered yet (skeleton for voice/music).
        raise HTTPException(status_code=501, detail=str(e))
    except BackendUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except (UnknownVoice, chatterbox_mtl.UnsupportedLanguage) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ConsentRequired as e:
        raise HTTPException(status_code=403, detail=str(e))
    except Exception as e:
        logger.exception("Generation failed for intent=%s", intent.value)
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}")
