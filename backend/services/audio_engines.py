"""Audio engines by role: which model does which audio job, and how it is run.

A caller asks for a role ("a spot effect, 2 s, 'cartoon spring boing'"), never
for a model. Each engine below says which roles it fills, what it takes and
which runner drives it; the model's files, limits, license and Install live
where they already do (the model registry for ComfyUI engines, the Audio
Foundry catalog for sidecar engines). Swapping or adding a model changes this
table and nothing that calls it.

Runners:
  comfyui  a registry entry of type "audio" and its graph
           (comfyui_audio_runner.py, comfyui_audio_workflows.py)
  sidecar  an Audio Foundry backend, reached through the routes Audio Studio uses

Adding a ComfyUI-supported model: its registry entry (with ``audio_graph``), a
graph builder if none fits, and a row here.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# The jobs of a soundtrack. A role with no engine yet is listed empty.
ROLES: Dict[str, Dict[str, str]] = {
    "spot_fx": {"label": "Spot effect", "description": "One sound from a text description."},
    "foley_bed": {"label": "Foley bed", "description": "Sound that follows a video clip's picture."},
    "score": {"label": "Score", "description": "Music from a description, with or without lyrics."},
    "voice": {"label": "Voice", "description": "Spoken lines."},
    "watcher": {"label": "Watcher", "description": "Reads a video and lists what happens, with times."},
    "checker": {"label": "Checker", "description": "Scores a take against its description."},
}

# inputs: what a request may carry besides seconds and seed.
#   catalog_id  (sidecar) the Audio Foundry catalog row
#   route       (sidecar) "fx" or "music"
AUDIO_ENGINES: Dict[str, Dict[str, Any]] = {
    "stable-audio-3-medium-comfyui": {
        "roles": ("spot_fx", "score"),
        "runner": "comfyui",
        "inputs": ("prompt",),
    },
    "minimax-music3-int8": {
        "roles": ("score",),
        "runner": "comfyui",
        "inputs": ("prompt", "lyrics"),
    },
    "stable-audio-3-medium": {
        "roles": ("spot_fx", "score"),
        "runner": "sidecar", "catalog_id": "stable-audio-3-medium", "route": "fx",
        "inputs": ("prompt",),
    },
    "stable-audio-open": {
        "roles": ("spot_fx",),
        "runner": "sidecar", "catalog_id": "stable-audio-open", "route": "fx",
        "inputs": ("prompt",),
    },
    "ace-step-1.5": {
        "roles": ("score",),
        "runner": "sidecar", "catalog_id": "ace-step-1.5", "route": "music",
        "inputs": ("prompt", "lyrics"),
    },
}

# The engine a role uses when none is named and no setting picks one: the first
# installed. A starting order (newest effect model first; the music order Audio
# Studio already uses), not yet a measured ranking.
ROLE_ORDER: Dict[str, tuple] = {
    "spot_fx": ("stable-audio-3-medium-comfyui", "stable-audio-3-medium", "stable-audio-open"),
    "score": ("ace-step-1.5", "minimax-music3-int8", "stable-audio-3-medium-comfyui"),
}

SETTING_PREFIX = "audio_engine_"


class EngineError(ValueError):
    """A request no engine can take as asked; ``status`` is the HTTP answer."""

    def __init__(self, message: str, status: int = 400, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        self.extra = extra


def _registry_entry(engine_id: str) -> Dict[str, Any]:
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    return VIDEO_MODEL_REGISTRY.get(engine_id) or {}


def _catalog_entry(engine: Dict[str, Any]) -> Dict[str, Any]:
    from backend.services import audio_foundry_models as afm
    return afm.get_entry(engine["catalog_id"]) or {}


def installed(engine_id: str) -> bool:
    engine = AUDIO_ENGINES.get(engine_id)
    if not engine:
        return False
    try:
        if engine["runner"] == "comfyui":
            from backend.services.video_model_registry import is_plan_installed
            return bool(is_plan_installed(engine_id))
        from backend.services import audio_foundry_models as afm
        return not afm.missing_parts(engine["catalog_id"])
    except Exception as e:  # noqa: BLE001 — an unreadable catalog reads as not installed
        logger.warning("audio engine %s: install check failed: %s", engine_id, e)
        return False


def max_seconds(engine_id: str) -> Optional[float]:
    engine = AUDIO_ENGINES[engine_id]
    if engine["runner"] == "comfyui":
        value = _registry_entry(engine_id).get("max_clip_s")
    else:
        value = _catalog_entry(engine).get("max_duration_s")
        if value is None and engine["catalog_id"] == "stable-audio-3-medium":
            from backend.services import audio_foundry_models as afm
            value = (afm._plugin_catalog(afm.SA3_CATALOG).get("limits") or {}).get("max_duration_s")
    return float(value) if value else None


def describe(engine_id: str) -> Dict[str, Any]:
    engine = AUDIO_ENGINES[engine_id]
    from backend.services import model_license
    if engine["runner"] == "comfyui":
        entry, install = _registry_entry(engine_id), "video"
        lic = model_license.entry_license(entry) or {}
    else:
        from backend.services import audio_foundry_models as afm
        entry, install = _catalog_entry(engine), "audio"
        lic = model_license.entry_license(afm.license_entry(entry)) or {}
    return {
        "id": engine_id,
        "name": entry.get("name") or engine_id,
        "roles": list(engine["roles"]),
        "runner": engine["runner"],
        "inputs": list(engine["inputs"]),
        "installed": installed(engine_id),
        "max_seconds": max_seconds(engine_id),
        "min_steps": entry.get("min_steps"),
        "license": lic.get("name"),
        "commercial": lic.get("commercial"),
        # Whose Install button fetches it: Manage Video Models or Audio Studio → Manage models.
        "install": install,
    }


def engines_for(role: str) -> List[str]:
    """Engine ids filling ``role``, the role's preferred order first."""
    order = list(ROLE_ORDER.get(role, ()))
    rest = [e for e, spec in AUDIO_ENGINES.items() if role in spec["roles"] and e not in order]
    return [e for e in order if role in AUDIO_ENGINES.get(e, {}).get("roles", ())] + rest


def chosen_engine(role: str) -> Optional[str]:
    """The engine a request for ``role`` gets when it names none: the saved
    choice while it is installed, else the first installed in the role's order."""
    from backend.utils.settings_utils import get_setting
    candidates = engines_for(role)
    try:
        saved = (get_setting(SETTING_PREFIX + role, default="") or "").strip()
    except Exception:  # noqa: BLE001 — no settings store (a script, a test)
        saved = ""
    if saved in candidates and installed(saved):
        return saved
    return next((e for e in candidates if installed(e)), None)


def set_chosen_engine(role: str, engine_id: str) -> Optional[str]:
    """Save ``engine_id`` as the role's engine ("" clears it) and return the engine in effect."""
    if role not in ROLES:
        raise EngineError(f"Unknown role {role!r}")
    if engine_id and engine_id not in engines_for(role):
        raise EngineError(f"{engine_id!r} does not fill the {ROLES[role]['label']} role")
    from backend.utils.settings_utils import save_setting
    save_setting(SETTING_PREFIX + role, engine_id or "")
    return chosen_engine(role)


def overview() -> Dict[str, Any]:
    engines = {e: describe(e) for e in AUDIO_ENGINES}
    return {
        "roles": [
            {"id": role, **meta, "engines": engines_for(role), "engine": chosen_engine(role)}
            for role, meta in ROLES.items()
        ],
        "engines": list(engines.values()),
    }


def resolve(role: str, engine_id: Optional[str], seconds: float) -> str:
    """The engine for one request, or an EngineError saying what is missing."""
    if role not in ROLES:
        raise EngineError(f"Unknown role {role!r}: use one of {', '.join(ROLES)}")
    candidates = engines_for(role)
    if not candidates:
        raise EngineError(f"No engine fills the {ROLES[role]['label']} role yet", 501)
    if engine_id:
        if engine_id not in candidates:
            raise EngineError(f"{engine_id!r} does not fill the {ROLES[role]['label']} role")
        if not installed(engine_id):
            raise EngineError(f"{describe(engine_id)['name']} is not installed. Install it first; "
                              "generation never downloads on its own.", 400, needs_install=engine_id)
    else:
        engine_id = chosen_engine(role)
        if not engine_id:
            first = describe(candidates[0])
            raise EngineError(f"No {ROLES[role]['label'].lower()} model is installed. Install "
                              f"{first['name']} first.", 400, needs_install=first["id"])
    longest = max_seconds(engine_id)
    if seconds <= 0:
        raise EngineError("seconds must be above 0")
    if longest and seconds > longest:
        raise EngineError(f"{describe(engine_id)['name']} makes up to {longest:g} s; {seconds:g} s was asked for.")
    return engine_id


# ─── runners ────────────────────────────────────────────────────────────────

def _run_comfyui(engine_id: str, req: Dict[str, Any], app) -> Dict[str, Any]:
    from backend.services import comfyui_audio_runner
    from backend.services import comfyui_music_generator as m3
    result = comfyui_audio_runner.run(
        engine_id, prompt=req["prompt"], lyrics=req.get("lyrics") or "", seconds=req["seconds"],
        seed=req.get("seed"), steps=req.get("steps"),
    )
    if result.get("success"):
        result["path"] = m3._move_to_audio_folder(result["path"])
        if app is not None:
            result["document_id"] = _register(app, result, req)
    return result


def _register(app, result: Dict[str, Any], req: Dict[str, Any]) -> Optional[int]:
    try:
        with app.app_context():
            from backend.services.audio_key_estimate import with_key_fields
            from backend.services.output_registration import register_file
            lyrics = req.get("lyrics") or ""
            doc = register_file(
                physical_path=result["path"],
                folder_name="Audio",
                file_metadata=with_key_fields({
                    "source": "music_generation" if req["role"] == "score" else "sound_effect",
                    "role": req["role"], "model": result.get("model"), "attribution": result.get("attribution"),
                    "prompt": req["prompt"], "style_prompt": req["prompt"], "lyrics": lyrics,
                    "instrumental_only": not lyrics.strip(), "duration_s": result.get("seconds"),
                    "seed": result.get("seed"), "steps": result.get("steps"),
                }, result["path"]),
            )
            return getattr(doc, "id", None)
    except Exception as e:  # noqa: BLE001 — the file exists even if the row does not
        logger.warning("audio engine result was not registered: %s", e)
        return None


_SIDECAR_POLL_S = 2.0


def _run_sidecar(engine_id: str, req: Dict[str, Any], app) -> Dict[str, Any]:
    """Start the piece through Audio Studio's own start functions (licence,
    install and service-start checks included) and wait for the sidecar's job."""
    if app is None:
        return {"success": False, "error": "Audio Foundry engines need the running app"}
    import requests
    from backend.api import audio_foundry_api as api
    engine = AUDIO_ENGINES[engine_id]
    if engine["route"] == "fx":
        payload = {"model": engine["catalog_id"], "prompt": req["prompt"], "duration_s": req["seconds"],
                   "seed": req.get("seed"), "async": True}
        start = api.start_fx
    else:
        lyrics = req.get("lyrics") or ""
        payload = {"model": engine["catalog_id"], "style_prompt": req["prompt"], "lyrics": lyrics,
                   "instrumental_only": not lyrics.strip(), "duration_s": req["seconds"],
                   "seed": req.get("seed"), "async": True}
        start = api.start_music
    with app.app_context():
        body, status = start(payload)
        data = body.get_json(silent=True) or {}
    if status >= 400:
        return {"success": False, "error": data.get("error") or data.get("detail") or f"Audio Foundry answered {status}"}
    sidecar_job = data.get("job_id")
    if not sidecar_job:
        # Short pieces come back in the same answer.
        return _sidecar_result(engine_id, data, req)
    deadline = time.time() + max(900.0, float(req["seconds"]) * 20)
    while time.time() < deadline:
        time.sleep(_SIDECAR_POLL_S)
        try:
            job = requests.get(f"{api.AUDIO_FOUNDRY_URL}/jobs/{sidecar_job}", timeout=api.QUICK_TIMEOUT).json()
        except Exception as e:  # noqa: BLE001 — the sidecar restarting mid-job
            return {"success": False, "error": f"Audio Foundry stopped answering: {e}"}
        if job.get("status") == "done":
            return _sidecar_result(engine_id, job.get("result") or {}, req)
        if job.get("status") in ("error", "failed", "cancelled"):
            return {"success": False, "error": job.get("error") or f"Audio Foundry job {job.get('status')}"}
    return {"success": False, "error": "Audio Foundry job did not finish in time"}


def _sidecar_result(engine_id: str, data: Dict[str, Any], req: Dict[str, Any]) -> Dict[str, Any]:
    path = data.get("path") or data.get("output_path")
    if not path:
        return {"success": False, "error": "Audio Foundry finished without a file"}
    return {"success": True, "path": path, "document_id": data.get("document_id"),
            "seconds": data.get("duration_s") or req["seconds"], "seed": data.get("seed", req.get("seed")),
            "model": engine_id, "attribution": data.get("attribution")}


_RUNNERS = {"comfyui": _run_comfyui, "sidecar": _run_sidecar}


# ─── jobs ───────────────────────────────────────────────────────────────────

_JOBS: Dict[str, Dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
_JOBS_KEPT = 200


def generate(role: str, *, prompt: str, seconds: float, engine: Optional[str] = None, seed: Optional[int] = None,
             steps: Optional[int] = None, lyrics: str = "", app=None) -> Dict[str, Any]:
    """Render one piece now and return the runner's result (``success``, ``path``, ...)."""
    if not (prompt or "").strip():
        raise EngineError("prompt is required")
    engine_id = resolve(role, engine, float(seconds))
    spec = AUDIO_ENGINES[engine_id]
    if lyrics and "lyrics" not in spec["inputs"]:
        raise EngineError(f"{describe(engine_id)['name']} does not take lyrics")
    req = {"role": role, "prompt": prompt.strip(), "seconds": float(seconds), "seed": seed, "steps": steps,
           "lyrics": lyrics or ""}
    result = _RUNNERS[spec["runner"]](engine_id, req, app)
    result.setdefault("model", engine_id)
    result["role"] = role
    return result


def start_job(role: str, *, app=None, **params: Any) -> str:
    """Validate now (an EngineError reaches the caller), render in the background."""
    engine_id = resolve(role, params.get("engine"), float(params.get("seconds") or 0))
    params["engine"] = engine_id
    job_id = uuid.uuid4().hex
    with _JOBS_LOCK:
        _JOBS[job_id] = {"id": job_id, "status": "queued", "role": role, "engine": engine_id,
                         "params": dict(params), "created": time.time()}
        for old in sorted(_JOBS, key=lambda j: _JOBS[j]["created"])[:-_JOBS_KEPT]:
            if _JOBS[old]["status"] in ("done", "failed"):
                del _JOBS[old]

    def _run() -> None:
        with _JOBS_LOCK:
            _JOBS[job_id]["status"] = "running"
        try:
            result = generate(role, app=app, **params)
            update: Dict[str, Any] = dict(result)
            update["status"] = "done" if result.get("success") else "failed"
            if not result.get("success"):
                from backend.services.job_types import failure_kind
                kind = failure_kind(result.get("error"))
                update["error"] = str(result.get("error"))
                if kind is not None:
                    update["error_kind"] = kind.value
        except Exception as e:  # noqa: BLE001 — the job carries the failure
            logger.exception("audio engine job failed")
            update = {"status": "failed", "error": str(e)}
        with _JOBS_LOCK:
            _JOBS[job_id].update(update)

    threading.Thread(target=_run, name=f"audio-engine-{job_id[:8]}", daemon=True).start()
    return job_id


def job_status(job_id: str) -> Optional[Dict[str, Any]]:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        return dict(job) if job else None
