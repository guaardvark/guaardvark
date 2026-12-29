"""
Audio Foundry API — proxy endpoints for the audio_foundry plugin service.

Modeled on upscaling_api.py: thin Flask blueprint that forwards JSON requests
to the FastAPI service running on port 8206 and returns its responses verbatim.

No auth token: audio_foundry listens on loopback and is unauthenticated.
(The vision_pipeline sidecar is not: it requires a bearer token, see
backend/utils/sidecar_guard.py.) If that ever changes here, mirror
upscaling_api.py's _get_auth_token + _auth_headers pattern.

Generation endpoints get a long timeout (10 min) because ACE-Step can take
1-4 minutes to render a song and Chatterbox can take ~30s for long text.
The frontend (AudioFoundryPage.jsx) expects a synchronous response with the
output file path, so we wait. Future async/Celery routing is in config.yaml's
`async_threshold_s` but isn't wired through this proxy yet.
"""
from __future__ import annotations

import logging
import os
import re
import uuid
from pathlib import Path

import requests
from flask import Blueprint, request as flask_request, current_app, jsonify, send_file
from werkzeug.utils import secure_filename
from backend.utils.path_guard import PathEscapesRoot, contained, contained_path

logger = logging.getLogger(__name__)


def _license_refusal_body(blocked) -> dict:
    """The body of a Commercial-safe models refusal; ``license`` is what the
    person can acknowledge to go ahead, None for a non-commercial license."""
    from backend.services.model_license import refusal_details
    return {"success": False, "error": str(blocked), "error_kind": "license_not_commercial",
            "license": refusal_details(blocked)}

# Where uploaded reference clips live. Lives under data/uploads/ so it gets
# the standard backup/portability treatment, but in its own subdirectory so
# voice references don't get mixed into the user's general document tree.
_ALLOWED_AUDIO_EXTS = {".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".opus"}
_MAX_REF_BYTES = 25 * 1024 * 1024  # 25 MB — plenty for a 10s clip even uncompressed

# Where a consent record written here came from (stored in the record).
_CONSENT_SOURCE = "audio_studio"


def _consent():
    """Voice-cloning consent rules, shared with the plugin (backends/voice_consent.py)."""
    from backend.services.audio_foundry_models import voice_consent
    return voice_consent()


def _saved():
    """Saved-voice rules, shared with the plugin (backends/saved_voices.py)."""
    from backend.services.audio_foundry_models import saved_voices
    return saved_voices()


def _voice_ref_dir() -> Path:
    """Resolve the absolute voice_references directory; create it if missing."""
    upload_root = Path(current_app.config.get("UPLOAD_FOLDER", "data/uploads"))
    if not upload_root.is_absolute():
        upload_root = Path.cwd() / upload_root
    target = _consent().references_dir(upload_root)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _truthy(value) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


# The import names a clip after its file: a secure_filename stem, plus the
# Files-app " (n)" it adds when that name is taken (filename_resolver).
_COLLISION_SUFFIX = re.compile(r" \([1-9][0-9]{0,3}\)$")


def _without_audio_ext(name: str) -> str:
    """``name`` without a trailing audio extension. An import is named after
    its file (``me.wav``); a recorded voice after what the person typed, where
    a dot or a slash is part of the name (``Dr. Ruby``)."""
    name = str(name or "").strip()
    suffix = Path(name).suffix
    return name[: -len(suffix)] if suffix.lower() in _ALLOWED_AUDIO_EXTS else name


def _valid_clip_ref(ref: str) -> bool:
    """Whether ``ref`` has the shape of a clip reference: a clip id (the file
    name without its extension) or the file name itself. Either way the stem
    is a secure_filename, optionally followed by the import's " (n)", so it
    can hold no path separator or parent reference."""
    if not ref or ref != ref.strip():
        return False
    stem = ref
    suffix = Path(ref).suffix
    if suffix.lower() in _ALLOWED_AUDIO_EXTS:
        stem = ref[: -len(suffix)]
    base = _COLLISION_SUFFIX.sub("", stem)
    return bool(base) and secure_filename(base) == base


def _clip_file(ref: str):
    """The audio file ``ref`` names inside voice_references, or None.

    ``ref`` is a file name (``me.wav``) or a clip id (``me``). An exact file
    name wins, so a client can tell ``me.wav`` from ``me.mp3``; an id matches
    a whole stem only, never a longer name that starts with it (``me.v2.wav``).
    Files are compared by name, so ``ref`` never becomes part of a path.
    """
    d = _voice_ref_dir()
    by_id = None
    for f in sorted(d.iterdir()):
        if f.suffix.lower() not in _ALLOWED_AUDIO_EXTS or not f.is_file() or not _is_safe_ref_path(f):
            continue
        if f.name == ref:
            return f
        if by_id is None and f.stem == ref:
            by_id = f
    return by_id


def _confirmed_json(action: str):
    """None when the request is JSON carrying ``{"confirmed": true}``, else the
    400 to answer. Clip mutations take only that, sent after the person
    confirmed in the Studio; a browser form cannot send JSON."""
    if not flask_request.is_json:
        return {"error": f'{action} only when the request is JSON: {{"confirmed": true}}.'}, 400
    body = flask_request.get_json(silent=True)
    if not isinstance(body, dict) or body.get("confirmed") is not True:
        return {"error": f"{action} only when the person confirms it (confirmed: true)."}, 400
    return None


def _safe_ref_path(p) -> Path:
    """``p`` as a Path inside the voice_references directory, or raise PathEscapesRoot."""
    return contained(_voice_ref_dir(), p)


def _is_safe_ref_path(p: Path) -> bool:
    """Reject anything that would escape the voice_references directory."""
    try:
        _safe_ref_path(p)
        return True
    except PathEscapesRoot:
        return False

audio_foundry_bp = Blueprint("audio_foundry", __name__, url_prefix="/api/audio-foundry")

AUDIO_FOUNDRY_URL = "http://127.0.0.1:8206"
QUICK_TIMEOUT = 10        # /health, /status, /config — return fast or fail fast
GENERATION_TIMEOUT = 600  # /generate/* — songs up to 4 minutes plus model load


def _not_running(why: str = ""):
    """The service itself is down. ``plugin_running: false`` tells callers
    this apart from a 503 the running service sends (a model that cannot run
    on this machine), which comes back verbatim with FastAPI's ``detail``."""
    from backend.services.plugin_bridge import service_down_message
    message = "Audio Foundry service not running" + (f" ({why})" if why else "")
    return jsonify({
        "error": message,
        # What to do about it, the same sentence every tool gives for a down service.
        "message": service_down_message("audio_foundry", context="audio", why=why),
        "error_kind": "service_down",
        "plugin_running": False,
    }), 503


def _proxy_get(path: str, timeout: int = QUICK_TIMEOUT):
    try:
        resp = requests.get(f"{AUDIO_FOUNDRY_URL}{path}", timeout=timeout)
        return jsonify(resp.json()), resp.status_code
    except requests.ConnectionError:
        return _not_running()
    except Exception as e:
        logger.exception("Audio Foundry GET %s failed", path)
        return jsonify({"error": str(e)}), 500


def _proxy_post(path: str, json_data: dict, timeout: int):
    try:
        resp = requests.post(f"{AUDIO_FOUNDRY_URL}{path}", json=json_data, timeout=timeout)
        try:
            body = resp.json()
        except ValueError:
            explanation = " ".join(resp.text.split())[:500] or "empty response"
            return jsonify({"detail": f"Audio Foundry HTTP {resp.status_code}: {explanation}"}), (
                resp.status_code if resp.status_code >= 400 else 502
            )
        if resp.status_code == 202 and isinstance(body, dict) and body.get("job_id"):
            # poll_url is the service's own path; status_url is the same job on this backend.
            body.setdefault("status_url", f"/api/audio-foundry/jobs/{body['job_id']}")
        return jsonify(body), resp.status_code
    except requests.ConnectionError:
        return _not_running()
    except requests.Timeout:
        return jsonify({"error": f"Audio Foundry request timed out after {timeout}s"}), 504
    except Exception as e:
        logger.exception("Audio Foundry POST %s failed", path)
        return jsonify({"error": str(e)}), 500


def _audio_foundry_up() -> bool:
    try:
        return requests.get(f"{AUDIO_FOUNDRY_URL}/health", timeout=2).status_code == 200
    except requests.RequestException:
        return False


def _proxy_generate(path: str, json_data: dict):
    """POST a generation, starting Audio Foundry first when it is down.

    The start happens only with GUAARDVARK_JOB_SERVICE_START on; the status and
    health routes the Studio polls never start it.
    """
    from backend.services.plugin_bridge import job_service_start_enabled, start_for_job
    if job_service_start_enabled():
        ok, why = start_for_job("audio", "generating", is_up=_audio_foundry_up)
        if not ok:
            return _not_running(why)
    return _proxy_post(path, json_data, GENERATION_TIMEOUT)


def _proxy_delete(path: str, timeout: int = QUICK_TIMEOUT):
    try:
        resp = requests.delete(f"{AUDIO_FOUNDRY_URL}{path}", timeout=timeout)
        return jsonify(resp.json()), resp.status_code
    except requests.ConnectionError:
        return _not_running()
    except Exception as e:
        logger.exception("Audio Foundry DELETE %s failed", path)
        return jsonify({"error": str(e)}), 500


@audio_foundry_bp.route("/health", methods=["GET"])
def health():
    body, status = _proxy_get("/health")
    return body, status


@audio_foundry_bp.route("/status", methods=["GET"])
def status():
    body, status_code = _proxy_get("/status")
    return body, status_code


@audio_foundry_bp.route("/config", methods=["GET"])
def config():
    body, status_code = _proxy_get("/config")
    return body, status_code


@audio_foundry_bp.route("/voices", methods=["GET"])
def voices():
    """The voice catalog, from the plugin while it runs.

    When it cannot be reached the Kokoro part is read here, from the same
    catalog file and the same local Hugging Face cache check the plugin uses,
    with ``plugin_running: false``: the Audio Studio and the Cast page's voice
    pickers list the voices, and which are installed, with the plugin stopped.
    ``saved`` lists the saved cloned voices either way.
    """
    try:
        resp = requests.get(f"{AUDIO_FOUNDRY_URL}/voices", timeout=QUICK_TIMEOUT)
        return jsonify(resp.json()), resp.status_code
    except (requests.ConnectionError, requests.Timeout):
        pass
    except Exception as e:
        logger.exception("Audio Foundry GET /voices failed")
        return jsonify({"error": str(e)}), 500
    try:
        from backend.services.audio_foundry_models import kokoro_catalog, kokoro_voice_groups
        kokoro = {"default": kokoro_catalog()["default"], "groups": kokoro_voice_groups()}
    except Exception as e:  # noqa: BLE001 - the catalog ships in the checkout
        logger.warning("Kokoro voice catalog unreadable: %s", e)
        return _not_running("voice catalog unreadable")
    body = {"kokoro": kokoro, "plugin_running": False, "saved": _saved().list_voices(_voice_ref_dir())}
    try:
        from backend.services.audio_foundry_models import (
            chatterbox_multilingual_voices,
            chatterbox_turbo_info,
        )
        body["chatterbox"] = {
            "type": "reference_clip",
            "multilingual": chatterbox_multilingual_voices(),
            "turbo": chatterbox_turbo_info(),
        }
    except Exception as e:  # noqa: BLE001 - the Kokoro list stands on its own
        logger.warning("Chatterbox language list unreadable: %s", e)
    return jsonify(body), 200


# ---------- Model catalog / install (plugin-offline safe) -------------------
#
# Weights live in the shared Hugging Face cache. Listing and download run in
# this process so a stopped sidecar does not hide the Install button.


@audio_foundry_bp.route("/system-voice", methods=["GET"])
def get_system_voice():
    """The voice spoken with when a caller names none (backend/services/system_voice.py)."""
    from backend.services import system_voice
    return jsonify(system_voice.describe()), 200


@audio_foundry_bp.route("/system-voice", methods=["POST"])
def set_system_voice():
    """Choose the system voice. Body: ``{"voice": "<id>"}``; an empty id clears it."""
    from backend.services import system_voice
    body = flask_request.get_json(silent=True) or {}
    try:
        system_voice.set_system_voice(str(body.get("voice") or ""))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(system_voice.describe()), 200


@audio_foundry_bp.route("/models", methods=["GET"])
def list_models():
    from backend.services.audio_foundry_models import list_models as _list
    payload = _list()
    return jsonify({"success": True, **payload}), 200


@audio_foundry_bp.route("/models/download", methods=["POST"])
def download_model():
    from backend.services.audio_foundry_models import start_download
    body = flask_request.get_json(silent=True) or {}
    model_id = str(body.get("id") or body.get("model_id") or "").strip()
    if not model_id:
        return jsonify({"success": False, "error": "id is required"}), 400
    payload, status = start_download(model_id)
    return jsonify(payload), status


@audio_foundry_bp.route("/models/<model_id>/removal", methods=["GET"])
def model_removal_plan(model_id):
    """What Remove would delete for this model (paths and bytes), and whether it is busy.
    ``?environment=1`` includes the model's own Python environment when it may go."""
    from backend.services.audio_foundry_removal import removal_plan
    payload, status = removal_plan(model_id, _truthy(flask_request.args.get("environment")))
    return jsonify(payload), status


@audio_foundry_bp.route("/models/<model_id>", methods=["DELETE"])
def remove_model(model_id):
    """Delete what GET /models/<id>/removal lists, with the same ``?environment=1``."""
    from backend.services.audio_foundry_removal import remove_model as _remove
    payload, status = _remove(model_id, _truthy(flask_request.args.get("environment")))
    return jsonify(payload), status


@audio_foundry_bp.route("/models/download-status", methods=["GET"])
def download_status():
    from backend.services.audio_foundry_models import download_status as _status
    return jsonify(_status()), 200


@audio_foundry_bp.route("/generate/voice", methods=["POST"])
def generate_voice():
    data = flask_request.get_json(silent=True) or {}
    ref = data.get("reference_clip_path")
    voice_id = data.get("voice_id")
    if not ref and _saved().is_saved_voice_id(voice_id):
        # A saved voice is a consented clip named by id. Checked here so the
        # refusal reaches the caller as needs_consent; the plugin resolves
        # the id itself.
        consent = _consent()
        try:
            _saved().resolve(voice_id, _voice_ref_dir())
        except consent.ConsentRequired as e:
            return jsonify({"error": str(e), "needs_consent": True}), 403
    if ref:
        # A clone needs a clip in voice_references with an explicit consent
        # record. The plugin checks again where it clones.
        consent = _consent()
        try:
            clip = consent.require_consent(ref, _voice_ref_dir())
        except consent.ConsentRequired as e:
            return jsonify({"error": str(e), "needs_consent": True}), 403
        # Forward the real path that was checked. A relative value would
        # otherwise be read against the sidecar's working directory.
        data = {**data, "reference_clip_path": str(clip)}
    from backend.services.audio_foundry_models import generation_block_reason
    # ``backend`` names the engine ("kokoro", "chatterbox"); without it the sidecar chooses.
    engine = str(data.get("backend") or "").strip().lower()
    blocked = generation_block_reason("voice", engine if engine in ("kokoro", "chatterbox") else None)
    if blocked:
        return jsonify(_license_refusal_body(blocked)), 409
    body, status_code = _proxy_generate("/generate/voice", data)
    return body, status_code


@audio_foundry_bp.route("/plan-music", methods=["POST"])
def plan_music():
    """ACE-Step 1.5: turn a description into a caption, lyrics and metadata.

    No audio. The planner is the 1.7B model already loaded with ACE-Step 1.5,
    so this does not call Ollama. ACE-Step v1 still uses /rewrite-music-prompt.
    """
    payload = flask_request.get_json(silent=True) or {}
    text = (payload.get("style_prompt") or payload.get("text") or "").strip()
    if not text:
        return jsonify({"error": "style_prompt is required"}), 400
    from backend.services import audio_foundry_models as afm
    missing = afm.missing_parts("ace-step-1.5")
    if missing:
        entry = afm.get_entry("ace-step-1.5")
        note = afm.environment_card_note(entry) or afm.card_refusal(entry)
        return jsonify({"success": False, "needs_install": "ace-step-1.5", "error": note or (
            f"ACE-Step 1.5 is not installed (missing {missing[0]}). Open Audio Studio → "
            "Manage models and Install it; arranging never downloads on its own.")}), 400
    body, status_code = _proxy_post(
        "/plan/music",
        {**payload, "style_prompt": text, "model": "ace-step-1.5"},
        GENERATION_TIMEOUT,
    )
    return body, status_code


@audio_foundry_bp.route("/polish-song", methods=["POST"])
def polish_song_route():
    """ACE-Step 1.5: tempo, key, meter, language and length for a song, with the
    words left as typed, and ``caption``: the sound a style means when it names
    something or asks for something, "" when the style already describes a sound
    (backend/services/song_polisher.py). No audio."""
    from backend.services.song_polisher import polish_song
    data = flask_request.get_json(silent=True) or {}
    style = (data.get("style") or "").strip()
    if not style:
        return jsonify({"success": False, "error": "style is required"}), 400
    given = {k: data.get(k) for k in ("bpm", "keyscale", "timesignature", "vocal_language", "duration_s")}
    result = polish_song(style, data.get("lyrics") or "", bool(data.get("instrumental")), given)
    return jsonify({"success": True, **result}), 200


@audio_foundry_bp.route("/write-song", methods=["POST"])
def write_song_route():
    """A title, style caption and lyrics from a plain-language description, written by
    the local chat model (backend/services/song_writer.py). No audio.

    Body: {"description": str, "style", "lyrics", "mode": "write"|"rewrite",
           "structure": [str], "instrumental": bool, "language": str, "seed": int}
    Returns 200 {"title", "style", "lyrics", "language", "seed", "model", "notes",
    "fallback", "seconds"}, plus "reason" when the chat model did not answer
    (fallback true); 400 when the description is empty.
    """
    from backend.services.song_writer import write_song
    data = flask_request.get_json(silent=True) or {}
    description = str(data.get("description") or "").strip()
    if not description:
        return jsonify({"error": "description is required"}), 400
    result = write_song(
        description,
        style=str(data.get("style") or ""),
        lyrics=str(data.get("lyrics") or ""),
        mode=str(data.get("mode") or "write"),
        structure=data.get("structure"),
        instrumental=bool(data.get("instrumental")),
        language=data.get("language") or None,
        seed=data.get("seed"),
    )
    return jsonify(result), 200


@audio_foundry_bp.route("/text-usage", methods=["POST"])
def text_usage():
    """Tokens a song's caption and lyrics take of what ACE-Step 1.5 reads. No GPU."""
    from backend.services.audio_foundry_models import ace15_text_usage
    data = flask_request.get_json(silent=True) or {}
    usage = ace15_text_usage(
        data.get("caption") or "", data.get("lyrics") or "", bpm=data.get("bpm"),
        keyscale=data.get("keyscale") or "", timesignature=data.get("timesignature") or "",
        duration_s=data.get("duration_s") or 60, vocal_language=data.get("vocal_language") or "",
    )
    if usage is None:
        return jsonify({"success": False, "error": "ACE-Step 1.5 is not installed"}), 404
    return jsonify({"success": True, **usage}), 200


@audio_foundry_bp.route("/generate/music", methods=["POST"])
def generate_music():
    """Music generation. ``model`` picks the backend: the sidecar's ACE-Step v1
    ("ace-step"), the sidecar's optional ACE-Step 1.5 ("ace-step-1.5"), or
    MiniMax Music 3 through ComfyUI, which returns a job id to poll at
    /generate/music/status/<id> like the sidecar's own jobs. Without one it is
    the first installed model in MUSIC_DEFAULT_ORDER. Any other value is
    refused rather than answered by a different model.

    ``cover_document_id`` names a recording in the library for ACE-Step 1.5 to
    cover, at the recording's length, in ``style_prompt``; ``cover_strength``
    (0..1) is how closely it follows the recording."""
    return start_music(flask_request.get_json(silent=True) or {})


def _with_cover_source(payload: dict):
    """``(payload, None)`` with the library recording ``cover_document_id`` names
    as ``cover_path``, or ``(None, refusal)``. A path the client sends itself is
    never passed on; the plugin checks this one again where it reads it."""
    doc_id = payload.get("cover_document_id")
    payload = {k: v for k, v in payload.items() if k not in ("cover_path", "cover_document_id")}
    if doc_id is None:
        return payload, None
    if str(payload.get("model") or "") != "ace-step-1.5":
        return None, (jsonify({"success": False, "error": "Only ACE-Step 1.5 can cover a recording."}), 400)
    found = _library_song(doc_id)
    if found is None:
        return None, (jsonify({"success": False, "error": "That recording is not in the library any more."}), 404)
    return {**payload, "cover_path": str(found[0]), "cover_title": Path(found[1]).stem[:200]}, None


def start_music(payload: dict):
    """(response, status) for a music request; shared by the route and the
    Media page's Regenerate (media_recipe_api), so both take the same checks."""
    payload, refusal = _with_cover_source(payload)
    if refusal is not None:
        return refusal
    model = str(payload.get("model") or "").strip()
    if not model:
        from backend.services.audio_foundry_models import MUSIC_CATALOG_DEFAULT, installed_default_music_model
        default = installed_default_music_model()
        # The catalog default is what the sidecar runs when no model is named.
        if default != MUSIC_CATALOG_DEFAULT:
            model = default
            payload = {**payload, "model": model}
    from backend.services.audio_foundry_models import generation_block_reason
    blocked = generation_block_reason("music", model)
    if blocked:
        return jsonify(_license_refusal_body(blocked)), 409
    # Verbatim Prompts covers a song no one arranged on purpose, such as a chat request.
    if model == "ace-step-1.5" and not payload.get("arrangement_accepted") and "direct" not in payload:
        from backend.services.media_director import verbatim_prompts_enabled
        if verbatim_prompts_enabled():
            payload = {**payload, "direct": True}
    if model and model != "ace-step" and not model.startswith("minimax-music3"):
        from backend.services import audio_foundry_models as afm
        if model != "ace-step-1.5":
            return jsonify({"success": False, "error": (
                f"Unknown music model {model!r}: use 'ace-step' (default), 'ace-step-1.5' "
                "or a MiniMax Music 3 id")}), 400
        missing = afm.missing_parts(model)
        if missing:
            # On a card its torch has no kernels for, the reason is the card, not a missing file.
            entry = afm.get_entry(model)
            note = afm.environment_card_note(entry) or afm.card_refusal(entry)
            return jsonify({"success": False, "needs_install": model, "error": note or (
                f"ACE-Step 1.5 is not installed (missing {missing[0]}). Open Audio Studio → "
                "Manage models and Install it; generation never downloads on its own.")}), 400
    if model.startswith("minimax-music3"):
        from backend.services import comfyui_music_generator as m3
        from backend.services.plugin_bridge import job_service_start_enabled
        from backend.services.video_model_registry import prepare_video_model, preflight_video_model
        from backend.services.video_model_registry import comfyui_down_failure
        check = prepare_video_model if job_service_start_enabled() else preflight_video_model
        ready, err = check(model)
        if not ready:
            err = comfyui_down_failure(err, "audio")
            kind = getattr(getattr(err, "kind", None), "value", None)
            # ComfyUI is not installed: the code lets a caller offer the install.
            missing = getattr(err, "comfyui", None) or {}
            return jsonify({"success": False, "error": err,
                            **({"error_kind": kind} if kind else {}),
                            **({"error_code": missing["code"], "installable": bool(missing.get("installable"))}
                               if missing.get("code") else {})}), 409 if missing.get("code") else 400
        try:
            seconds = float(payload.get("duration_s") or payload.get("seconds") or 60)
        except (TypeError, ValueError):
            seconds = 60.0
        job_id = m3.start_job(
            app=current_app._get_current_object(),
            caption=payload.get("style_prompt") or payload.get("caption") or "",
            lyrics="" if payload.get("instrumental_only") else (payload.get("lyrics") or ""),
            seconds=seconds, seed=payload.get("seed"), steps=payload.get("steps"), model_id=model,
            title=payload.get("title"),
        )
        return jsonify({"success": True, "job_id": job_id, "model": model, "status": "queued",
                        "attribution": "MiniMax-Music3",
                        "status_url": f"/api/audio-foundry/jobs/{job_id}"}), 202
    body, status_code = _proxy_generate("/generate/music", payload)
    return body, status_code


@audio_foundry_bp.route("/generate/music/status/<job_id>", methods=["GET"])
def music_job_status(job_id):
    from flask import jsonify
    from backend.services import comfyui_music_generator as m3
    job = m3.job_status(job_id)
    if job is None:
        return jsonify({"success": False, "error": "unknown job"}), 404
    return jsonify({"success": True, **job}), 200


@audio_foundry_bp.route("/rewrite-music-prompt", methods=["POST"])
def rewrite_music_prompt():
    """Translate natural-language music intent to ACE-Step-friendly tag prompts
    for the prompt wand, which writes them into the style box.

    While a render holds the GPU the render-time model answers, on the CPU
    unless it is already on the card (music_prompt_rewriter).

    Body: {"text": str, "instrumental": bool, "direction"?: str, "instruction"?: str};
    direction is one of prompt_wand.directions_for("music") and instruction a
    typed change ("add a saxophone").
    Returns:
        200 {"style_prompt": str, "negative_prompt": "", "tags_used": [str], "status": str|null}
            (negative_prompt stays empty: ACE-Step v1 has no negative conditioning),
            plus "variations": [str] for direction "variations"
        200 {"fallback": true, "reason": str, "style_prompt": text} if rewrite failed
        400 if text is empty or the direction is not offered
    """
    data = flask_request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    instrumental = bool(data.get("instrumental", True))

    if not text:
        return {"error": "text is required"}, 400

    direction = data.get("direction") or None
    instruction = data.get("instruction") or None
    if direction or instruction:
        from backend.services.prompt_wand import WandRefused, rewrite_prompts
        try:
            res = rewrite_prompts([text], medium="music", direction=direction,
                                  instruction=instruction, instrumental=instrumental)
        except WandRefused as e:
            return {"error": str(e)}, 400
        except Exception as e:
            logger.exception("rewrite-music-prompt unexpected failure")
            res = {"prompts": [text], "changed": 0, "status": None, "error": str(e)}
        body = {
            "fallback": not res.get("changed"),
            "style_prompt": res["prompts"][0],
            "negative_prompt": "",
            "tags_used": [],
            "status": res.get("status"),
        }
        if "variations" in res:
            body["variations"] = res["variations"]
        if not res.get("changed"):
            body["reason"] = res.get("error") or "rewriter unavailable or refused; using raw prompt"
        return body, 200

    # Local import — keeps cold-start light and lets the rest of the file load
    # even if backend.utils.music_prompt_rewriter has an issue at import time.
    from backend.utils.music_prompt_rewriter import rewrite_music_prompt as _rewrite

    try:
        result = _rewrite(text, instrumental=instrumental)
    except Exception as e:
        logger.exception("rewrite-music-prompt unexpected failure")
        return {
            "fallback": True,
            "reason": f"rewriter exception: {e}",
            "style_prompt": text,
            "negative_prompt": "",
            "tags_used": [],
        }, 200

    if result is None:
        # Rewriter declined (Ollama down, bad JSON, empty output) — return
        # a fallback shape so the frontend can still proceed with the raw
        # prompt without special-casing the error path.
        return {
            "fallback": True,
            "reason": "rewriter unavailable or refused; using raw prompt",
            "style_prompt": text,
            "negative_prompt": "",
            "tags_used": [],
        }, 200

    return {
        "fallback": False,
        "style_prompt": result["style_prompt"],
        "negative_prompt": result["negative_prompt"],
        "tags_used": result["tags_used"],
        "status": result.get("status"),
    }, 200


@audio_foundry_bp.route("/generate/fx", methods=["POST"])
def generate_fx():
    return start_fx(flask_request.get_json(silent=True) or {})


def start_fx(payload: dict):
    """(response, status) for a sound effect or instrumental request (see start_music).

    ``model`` picks Stable Audio Open ("stable-audio-open") or the optional
    Stable Audio 3 Medium ("stable-audio-3-medium"). Without one it is the first
    installed model in FX_DEFAULT_ORDER. A named model that is not installed is
    refused rather than answered by the other one."""
    from backend.services import audio_foundry_models as afm

    model = str(payload.get("model") or "").strip()
    blocked = afm.generation_block_reason(
        "fx", model or afm.installed_default_fx_model())
    if blocked:
        return jsonify(_license_refusal_body(blocked)), 409
    if not model:
        default = afm.installed_default_fx_model()
        # The catalog default is what the sidecar runs when no model is named.
        if default != afm.FX_CATALOG_DEFAULT:
            payload = {**payload, "model": default}
    elif model not in afm.FX_DEFAULT_ORDER:
        return jsonify({"success": False, "error": (
            f"Unknown sound model {model!r}: use 'stable-audio-open' or 'stable-audio-3-medium'")}), 400
    elif model != afm.FX_CATALOG_DEFAULT:
        missing = afm.missing_parts(model)
        if missing:
            note = afm.environment_card_note(afm.get_entry(model))
            return jsonify({"success": False, "needs_install": model, "error": note or (
                f"Stable Audio 3 Medium is not installed (missing {missing[0]}). Open Audio Studio → "
                "Manage models and Install it; generation never downloads on its own.")}), 400
    body, status_code = _proxy_generate("/generate/fx", payload)
    return body, status_code


# ---------- Sing it in my voice (experimental) ------------------------------
#
# A song's vocal re-sung in a saved voice (plugins/audio_foundry/backends/
# voice_sing.py). Off until switched on in Settings → Voice
# (backend/services/sing_in_voice.py); while it is off the start route refuses.
# A started job is polled and cancelled through /jobs/<id> like any other.


def _sing_state() -> dict:
    from backend.services import audio_foundry_models as afm
    from backend.services import sing_in_voice
    entry = afm.get_entry(sing_in_voice.SEPARATOR_MODEL_ID)
    return {
        "enabled": sing_in_voice.enabled(),
        # The Manage-models row the feature needs before its first job.
        "install": {"id": entry["id"], "name": entry["name"]},
        "installed": not afm.missing_parts(entry["id"]),
    }


@audio_foundry_bp.route("/sing/setting", methods=["GET"])
def get_sing_setting():
    return jsonify(_sing_state()), 200


@audio_foundry_bp.route("/sing/setting", methods=["POST"])
def set_sing_setting():
    """Switch the feature. Body: ``{"enabled": true|false}``."""
    from backend.services import sing_in_voice
    body = flask_request.get_json(silent=True) or {}
    if not isinstance(body.get("enabled"), bool):
        return jsonify({"error": "enabled must be true or false"}), 400
    sing_in_voice.set_enabled(body["enabled"])
    return jsonify(_sing_state()), 200


def _library_song(doc_id):
    """``(path, name)`` of a library document's file, or None when the document
    or its file is gone."""
    from backend.models import Document, db
    from backend.services.document_path_resolver import resolve_document_path
    try:
        document = db.session.get(Document, int(doc_id))
    except (TypeError, ValueError):
        return None
    path = resolve_document_path(document) if document is not None else None
    return (path, document.filename or path.name) if path is not None else None


def _song_to_sing(data: dict):
    """``(path, title)`` of the song a /sing request names, or ``(None, refusal)``.

    ``document_id`` names a file in the library; ``song_path`` a file inside
    the uploads folder. The plugin checks the path again where it is read."""
    if data.get("document_id") is not None:
        found = _library_song(data["document_id"])
        if found is None:
            return None, (jsonify({"error": "That song is not in the library any more."}), 404)
        return found[0], Path(found[1]).stem
    raw = str(data.get("song_path") or "").strip()
    if not raw:
        return None, (jsonify({"error": "document_id or song_path is required"}), 400)
    upload_root = Path(current_app.config.get("UPLOAD_FOLDER", "data/uploads"))
    if not upload_root.is_absolute():
        upload_root = Path.cwd() / upload_root
    try:
        path = contained(upload_root, raw)
    except PathEscapesRoot:
        return None, (jsonify({"error": "A song must be a file in the library; other files are never read."}), 400)
    return path, None


@audio_foundry_bp.route("/sing", methods=["POST"])
def sing_in_saved_voice():
    """Start re-singing a song in a saved voice; answers 202 with a job id.

    Body: ``document_id`` (or ``song_path``), ``voice_id`` (``clone:<clip>``)
    and ``keep_melody`` (default true). Refused while the feature is switched
    off (403, ``feature_disabled``), for a voice without a consent record
    (403, ``needs_consent``) and before the separator is installed (400,
    ``needs_install``)."""
    from backend.services import audio_foundry_models as afm
    from backend.services import sing_in_voice
    if not sing_in_voice.enabled():
        return jsonify({"error": (
            "\"Sing it in my voice\" is experimental and switched off. "
            "Turn it on in Settings → Voice."), "feature_disabled": True}), 403
    data = flask_request.get_json(silent=True) or {}
    voice_id = data.get("voice_id")
    if not _saved().is_saved_voice_id(voice_id):
        return jsonify({"error": "voice_id must be one of your saved voices (clone:<clip>)."}), 400
    # Checked here so the refusal reaches the caller as needs_consent; the
    # plugin resolves the id itself, and again when the job starts.
    consent = _consent()
    try:
        _saved().resolve(voice_id, _voice_ref_dir())
    except consent.ConsentRequired as e:
        return jsonify({"error": str(e), "needs_consent": True}), 403
    song, title = _song_to_sing(data)
    if song is None:
        return title
    missing = afm.missing_parts(sing_in_voice.SEPARATOR_MODEL_ID)
    if missing:
        name = afm.get_entry(sing_in_voice.SEPARATOR_MODEL_ID)["name"]
        return jsonify({"success": False, "needs_install": sing_in_voice.SEPARATOR_MODEL_ID, "error": (
            f"{name} is not installed (missing {missing[0]}). Open Audio Studio → "
            "Manage models and Install it; nothing is downloaded on its own.")}), 400
    payload = {"song_path": str(song), "voice_id": voice_id,
               "keep_melody": data.get("keep_melody", True) is not False}
    if title:
        payload["title"] = title[:200]
    body, status_code = _proxy_generate("/generate/sing", payload)
    return body, status_code


# ---------- Async job lifecycle ---------------------------------------------
#
# Large transcripts return 202 + job_id from /generate/* (when the client sends
# async:true). These routes proxy the plugin's job status/list/cancel so the
# frontend can poll. Status/cancel are quick — QUICK_TIMEOUT, not the 600s
# generation timeout, so a slow status call fails fast instead of hanging.


@audio_foundry_bp.route("/jobs/<job_id>", methods=["GET"])
def job_status(job_id):
    """Job status. A MiniMax Music 3 job (run here through ComfyUI) answers in
    the sidecar's shape so the page polls both the same way."""
    from backend.services import comfyui_music_generator as m3
    job = m3.job_status(job_id)
    if job is not None:
        from flask import jsonify
        status = {"failed": "error"}.get(job["status"], job["status"])
        result = None
        if status == "done":
            result = {
                "path": job.get("path"), "document_id": job.get("document_id"),
                "duration_s": job.get("seconds"), "model": job.get("model"),
                "attribution": job.get("attribution"), "seed": job.get("seed"),
            }
        return jsonify({"id": job_id, "status": status, "error": job.get("error"),
                        "error_kind": job.get("error_kind"),
                        "progress": {"current": 0, "total": 0}, "result": result}), 200
    body, status_code = _proxy_get(f"/jobs/{job_id}")
    return body, status_code


@audio_foundry_bp.route("/jobs", methods=["GET"])
def jobs_list():
    body, status_code = _proxy_get("/jobs")
    return body, status_code


@audio_foundry_bp.route("/jobs/<job_id>/cancel", methods=["POST"])
def job_cancel(job_id):
    body, status_code = _proxy_post(f"/jobs/{job_id}/cancel", {}, QUICK_TIMEOUT)
    return body, status_code


@audio_foundry_bp.route("/jobs", methods=["DELETE"])
def jobs_clear():
    """Clear finished jobs from the sidecar's history. Active jobs untouched."""
    body, status_code = _proxy_delete("/jobs")
    return body, status_code


# ---------- Voice reference clips (Chatterbox cloning) ----------------------
#
# Chatterbox does zero-shot voice cloning from a 5-10s reference audio clip.
# These endpoints let the frontend upload a reference clip, list existing
# ones, preview them, and delete. The audio_foundry FastAPI service expects
# `reference_clip_path` to be an absolute filesystem path it can read, so we
# return the resolved absolute path on upload.
#
# A clip is cloned only with a consent record (<clip>.consent), written when
# the person confirms the consent statement: at upload (consent_confirmed) or
# later through POST /voice-clips/<id>/consent. DELETE on that path withdraws
# it and keeps the clip; DELETE /voice-clips/<id> removes clip and record. The
# rules live in the plugin's backends/voice_consent.py and are enforced here
# and in the plugin.
#
# <id> in these routes is the clip's id (its file name without the extension)
# or its file name; see _clip_file.


@audio_foundry_bp.route("/voice-clips", methods=["GET"])
def list_voice_clips():
    """List uploaded reference clips. Frontend uses this to populate a picker
    so users can re-use clips across sessions without re-uploading."""
    try:
        d = _voice_ref_dir()
        consent = _consent()
        saved = _saved()
        clips = []
        for f in sorted(d.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if f.is_file() and f.suffix.lower() in _ALLOWED_AUDIO_EXTS:
                meta = saved.read_meta(f)
                clips.append({
                    "id": f.stem,
                    "filename": f.name,
                    # What pickers show, and the id a consented clip is
                    # spoken with as a saved voice.
                    "display_name": saved.display_name(f),
                    "voice_id": saved.voice_id_for(f),
                    "source": meta.get("source"),
                    # Languages this voice speaks when a request names one and no voice.
                    "default_for": saved.default_languages(meta),
                    "path": str(f.resolve()),
                    "size_bytes": f.stat().st_size,
                    "modified_ts": f.stat().st_mtime,
                    # Only a clip with a consent record can be cloned.
                    "consented": consent.has_consent(f),
                })
        return {"clips": clips, "consent_statement": consent.STATEMENT}, 200
    except Exception as e:
        logger.exception("voice clip list failed")
        return jsonify({"error": str(e)}), 500


@audio_foundry_bp.route("/voice-clips/upload", methods=["POST"])
def upload_voice_clip():
    """Receive a multipart audio upload, save under data/uploads/voice_references/,
    and return the resolved absolute path that callers can pass as
    `reference_clip_path` to /generate/voice.

    The clip can be cloned only when the form also carries
    ``consent_confirmed=true``: the person confirmed the consent statement
    (``GET /voice-clips`` returns it as ``consent_statement``), and a consent
    record is written for it. Without that the clip is stored but cannot be
    cloned, which suits other uses such as the Video page's audio guide.

    ``name`` is the name the voice is listed under, and ``source``
    (``recorded`` or ``imported``) says how the clip was made; both are kept
    beside the clip (backends/saved_voices.py).
    """
    if "file" not in flask_request.files:
        return {"error": "No file part in request (expected multipart field 'file')"}, 400

    f = flask_request.files["file"]
    if not f or not f.filename:
        return {"error": "Empty filename"}, 400

    # Use the user's preferred display name when present; otherwise fall back
    # to the secured raw filename. The on-disk name is derived from this so
    # the user sees a recognizable filename in the picker — no more `<hex>.wav`
    # mystery files in voice_references/. Files-app suffix on collision.
    display_name = flask_request.form.get("name") or f.filename
    raw_ext = Path(secure_filename(f.filename) or "").suffix.lower()
    if raw_ext not in _ALLOWED_AUDIO_EXTS:
        return {
            "error": f"Unsupported audio format {raw_ext!r}. Allowed: {sorted(_ALLOWED_AUDIO_EXTS)}",
        }, 400

    # Sanitize the display name for filesystem use — keep readable, drop
    # path separators and weird control chars. secure_filename strips the
    # extension if the user supplied one in display_name (e.g. "my voice.wav"),
    # so we re-attach raw_ext to be sure.
    safe_stem = secure_filename(_without_audio_ext(display_name)) or "voice_clip"
    desired = f"{safe_stem}{raw_ext}"

    from backend.utils.filename_resolver import resolve_filesystem_filename
    chosen_name = resolve_filesystem_filename(_voice_ref_dir(), desired)
    target = _voice_ref_dir() / chosen_name
    # The DB-style "id" returned to the frontend used to be a uuid hex;
    # keep that shape so existing callers don't break — derive it from the
    # chosen filename's stem now (e.g. "narration" → id="narration").
    asset_id = Path(chosen_name).stem

    # A record left under this name by a clip removed outside the Studio must
    # not cover the new recording, even when the bytes are the same.
    try:
        _consent().remove_record(target)
        _saved().remove_meta(target)
    except OSError as e:
        logger.warning("stale consent record for %s not removed: %s", target.name, e)
        return jsonify({"error": f"An old consent record for '{target.name}' could not be removed: {e}"}), 500

    # Stream-write with a size cap so a malicious / runaway upload can't fill disk.
    written = 0
    try:
        with open(target, "wb") as out:
            while True:
                chunk = f.stream.read(64 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > _MAX_REF_BYTES:
                    out.close()
                    target.unlink(missing_ok=True)
                    return {"error": f"File exceeds {_MAX_REF_BYTES // (1024*1024)} MB cap"}, 413
                out.write(chunk)
    except Exception as e:
        target.unlink(missing_ok=True)
        logger.exception("voice clip upload failed")
        return jsonify({"error": str(e)}), 500

    consented = False
    if _truthy(flask_request.form.get("consent_confirmed")):
        try:
            _consent().write_record(target, source=_CONSENT_SOURCE)
            consented = True
        except OSError as e:
            logger.warning("voice clip consent record not written for %s: %s", target.name, e)

    saved = _saved()
    given_name = flask_request.form.get("name")
    source = flask_request.form.get("source")
    if given_name or source in saved.SOURCES:
        try:
            saved.write_meta(target, name=_without_audio_ext(given_name) if given_name else None, source=source)
        except OSError as e:
            logger.warning("voice name record not written for %s: %s", target.name, e)

    return {
        "id": asset_id,
        "filename": target.name,
        "display_name": saved.display_name(target),
        "voice_id": saved.voice_id_for(target),
        "path": str(target.resolve()),
        "size_bytes": written,
        "consented": consented,
    }, 201


@audio_foundry_bp.route("/voice-clips/<clip_id>", methods=["PATCH"])
def rename_voice_clip(clip_id):
    """Change the name a clip is listed under. Body: ``{"name": "..."}``.

    The file keeps its name, so the voice's id, and everything that stored
    it, still points at the same clip."""
    if not _valid_clip_ref(clip_id):
        return {"error": "Invalid clip id"}, 400
    body = flask_request.get_json(silent=True) or {}
    saved = _saved()
    name = saved.clean_name(body.get("name"))
    if not name:
        return {"error": "A voice needs a name."}, 400
    clip = _clip_file(clip_id)
    if clip is None:
        return {"error": "Clip not found"}, 404
    try:
        saved.write_meta(clip, name=name)
    except OSError as e:
        logger.exception("voice rename failed")
        return jsonify({"error": f"The name could not be saved: {e}"}), 500
    return {"id": clip.stem, "filename": clip.name, "display_name": name,
            "voice_id": saved.voice_id_for(clip)}, 200


@audio_foundry_bp.route("/voice-clips/<clip_id>/language-default", methods=["POST"])
def set_voice_clip_language_default(clip_id):
    """Make a saved voice the default for a language, or stop it being that.
    Body: ``{"language": "de", "default": true}``. A request that names the
    language and no voice is then spoken in it (backends/saved_voices.py);
    a language has one default, so this takes it from the voice that had it.
    Returns ``{"defaults": {language: voice id}}``."""
    if not _valid_clip_ref(clip_id):
        return {"error": "Invalid clip id"}, 400
    body = flask_request.get_json(silent=True) or {}
    language = str(body.get("language") or "").strip().lower()
    try:
        from backend.services.audio_foundry_models import chatterbox_multilingual_voices
        known = {row["code"] for row in chatterbox_multilingual_voices()["languages"]}
    except Exception as e:  # noqa: BLE001 - the catalog ships in the checkout
        logger.warning("Chatterbox language list unreadable: %s", e)
        return jsonify({"error": "The Chatterbox language list could not be read."}), 500
    if language not in known:
        # Not echoed: the value is the caller's (CodeQL py/reflective-xss).
        return {"error": "Chatterbox does not speak that language. Use one of its language codes, such as 'de'."}, 400
    clip = _clip_file(clip_id)
    if clip is None:
        return {"error": "Clip not found"}, 404
    saved = _saved()
    consent = _consent()
    try:
        defaults = saved.set_language_default(
            saved.voice_id_for(clip), language, bool(body.get("default", True)), clip.parent)
    except consent.ConsentRequired:
        return {"error": "Only a saved voice (a clip with consent) can be a language's default."}, 409
    except OSError as e:
        logger.exception("voice language default failed")
        return jsonify({"error": f"The default could not be saved: {e}"}), 500
    return {"defaults": defaults}, 200


@audio_foundry_bp.route("/voice-clips/<clip_id>/consent", methods=["POST"])
def confirm_voice_clip_consent(clip_id):
    """Record consent for a clip already imported, e.g. one imported before
    consent was asked for. Body: ``{"confirmed": true}``, sent after the
    person confirmed ``consent_statement``."""
    if not _valid_clip_ref(clip_id):
        return {"error": "Invalid clip id"}, 400
    body = flask_request.get_json(silent=True) or {}
    if body.get("confirmed") is not True:
        return {"error": "Consent is recorded only when the person confirms it (confirmed: true)."}, 400
    clip = _clip_file(clip_id)
    if clip is None:
        return {"error": "Clip not found"}, 404
    try:
        record = _consent().write_record(clip, source=_CONSENT_SOURCE)
    except OSError as e:
        logger.exception("voice clip consent record failed")
        return jsonify({"error": f"Consent could not be recorded: {e}"}), 500
    return {"id": clip.stem, "filename": clip.name, "consented": True,
            "recorded_at": record["recorded_at"], "statement": record["statement"]}, 200


@audio_foundry_bp.route("/voice-clips/<clip_id>/consent", methods=["DELETE"])
def withdraw_voice_clip_consent(clip_id):
    """Withdraw consent for a clip. Its consent record is removed; the clip
    stays and is not cloned again until consent is recorded again (POST on
    this path). JSON body ``{"confirmed": true}``.

    auth_guard leaves this as open as recording consent (the POST above and
    the upload), so withdrawing is never harder than giving it. A clone that
    has already started has read the clip and finishes; one that starts later
    is refused (ChatterboxBackend checks when it takes the model).
    """
    if not _valid_clip_ref(clip_id):
        return {"error": "Invalid clip id"}, 400
    refusal = _confirmed_json("Consent is withdrawn")
    if refusal:
        return refusal
    clip = _clip_file(clip_id)
    if clip is None:
        return {"error": "Clip not found"}, 404
    try:
        had_consent = _consent().remove_record(clip)
    except OSError as e:
        logger.exception("voice clip consent withdrawal failed")
        return jsonify({"error": f"Consent could not be withdrawn: {e}"}), 500
    return {"id": clip.stem, "filename": clip.name, "consented": False,
            "withdrawn": had_consent}, 200


@audio_foundry_bp.route("/voice-clips/<clip_id>/download", methods=["GET"])
def download_voice_clip(clip_id):
    """Stream a reference clip back to the browser so the UI can preview it
    in an <audio> tag before generation."""
    if not _valid_clip_ref(clip_id):
        return {"error": "Invalid clip id"}, 400
    # Audio files only: the clip's consent record shares its name.
    f = _clip_file(clip_id)
    if f is None:
        return {"error": "Clip not found"}, 404
    # Explicit mimetype so <audio> elements don't get application/octet-stream
    # (which produces "No decoders for requested formats" in browser).
    ext = f.suffix.lower()
    if ext == ".mp3":
        mime = "audio/mpeg"
    elif ext == ".wav":
        mime = "audio/wav"
    elif ext == ".flac":
        mime = "audio/flac"
    elif ext == ".ogg":
        mime = "audio/ogg"
    else:
        mime = None  # let send_file / werkzeug guess
    return send_file(f, as_attachment=False, download_name=f.name, mimetype=mime)


@audio_foundry_bp.route("/voice-clips/<clip_id>", methods=["DELETE"])
def delete_voice_clip(clip_id):
    """Delete one imported clip and its consent record. JSON body
    ``{"confirmed": true}``.

    The consent record goes first, so a failure part-way leaves a clip that
    cannot be cloned rather than a record without its clip. Other clips, such
    as ``me.v2.wav`` beside ``me.wav``, are never touched. auth_guard protects
    this route like the Cast Library's deletes (this machine, or the API key).
    A clone that has already started has read the clip and finishes.
    """
    if not _valid_clip_ref(clip_id):
        return {"error": "Invalid clip id"}, 400
    refusal = _confirmed_json("The clip is deleted")
    if refusal:
        return refusal
    clip = _clip_file(clip_id)
    if clip is None:
        return {"error": "Clip not found"}, 404
    try:
        _consent().remove_record(clip)
    except OSError as e:
        logger.exception("voice clip consent record not removed")
        return jsonify({"error": f"The clip was not deleted: its consent record could not be removed ({e})."}), 500
    try:
        clip.unlink()
        _saved().remove_meta(clip)
    except OSError as e:
        logger.exception("voice clip not deleted")
        return jsonify({"error": f"Consent for '{clip.name}' was withdrawn, but the clip could not be deleted: {e}",
                        "consented": False}), 500
    return {"deleted": clip.name, "id": clip.stem}, 200
