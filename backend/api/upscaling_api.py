"""
Upscaling API — proxy endpoints for the Upscaling plugin service.

Proxies requests to the upscaling service on port 8202. The bearer token its
protected routes check is read from data/.upscaling_internal_secret
(backend/utils/sidecar_guard.py), never from a reply.
"""

import contextlib
import io
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

import requests
from flask import Blueprint, request as flask_request, send_file
from werkzeug.security import safe_join
from werkzeug.utils import secure_filename

from backend.services import upscale_supervisor
from backend.services.gpu_resource_policy import raise_if_stopped
from backend.utils.response_utils import success_response, error_response
from backend.utils.secret_redaction import redact_fields
from backend.utils.sidecar_guard import read_internal_token

logger = logging.getLogger(__name__)


def _license_details(refusal):
    """error.details for a Commercial-safe models refusal: the license the
    person can acknowledge to go ahead, when there is one."""
    from backend.services.model_license import refusal_details
    ack = refusal_details(refusal)
    return {"license": ack} if ack else None

upscaling_bp = Blueprint("upscaling", __name__, url_prefix="/api/upscaling")

UPSCALING_URL = "http://localhost:8202"
UPSCALING_TIMEOUT = 10  # seconds for quick endpoints
# The plugin answers a model download once it has started it in the background
# (progress at /models/download-status), so this is only a slow-start margin.
UPSCALING_DOWNLOAD_READ_TIMEOUT = 30  # seconds

def _auth_headers() -> dict:
    """Authorization header for the upscaling service. Read on every call,
    so a token the plugin created after this process started is used."""
    token = read_internal_token("upscaling")
    if token:
        return {"Authorization": f"Bearer {token}"}
    return {}


def _upscaling_up() -> bool:
    try:
        return requests.get(f"{UPSCALING_URL}/health", timeout=3).status_code == 200
    except requests.RequestException:
        return False


def _why_not_started() -> Optional[str]:
    """None when the service is up and may be given a job; else why not.

    Starts the upscaling plugin first when it is down, unless
    GUAARDVARK_JOB_SERVICE_START=0; then a down service is refused here,
    before a single image takes (and maybe frees memory for) a GPU turn it
    cannot use. Installing a model starts it the same way, since the service
    does the download. Health, model-list and job-list routes never start it.
    """
    from backend.services.plugin_bridge import job_service_start_enabled, start_for_job
    if not job_service_start_enabled("upscale"):
        if _upscaling_up():
            return None
        return "Upscaling service not running (automatic start is off)"
    ok, why = start_for_job("upscale", "generating", is_up=_upscaling_up)
    return None if ok else f"Upscaling service not running ({why})"


def _start_upscaling_for_job():
    """None when a job may be submitted; else the 503 response to return (_why_not_started)."""
    why = _why_not_started()
    return error_response(why, 503) if why else None


def _gpu_turn(model: Optional[str], **wait):
    """The GPU turn a synchronous upscale holds; none when the escape hatch is off.
    ``wait``: single_gpu_turn's, for work that waits its turn with nobody holding a request open."""
    if upscale_supervisor.enabled():
        return upscale_supervisor.get_supervisor().single_gpu_turn(model, **wait)
    return contextlib.nullcontext()


def _proxy_get(path: str, timeout: int = UPSCALING_TIMEOUT):
    """Proxy a GET request to the upscaling service with auth (every route
    but /health needs it)."""
    try:
        resp = requests.get(f"{UPSCALING_URL}{path}", headers=_auth_headers(), timeout=timeout)
        return resp.json(), resp.status_code
    except requests.ConnectionError:
        return {"error": "Upscaling service not running"}, 503
    except Exception as e:
        return {"error": str(e)}, 500


def _license_refusal(payload: dict) -> Optional[str]:
    """Why Commercial-safe models refuses an upscale request, or None. May name
    a usable installed model in ``payload`` when the request named none."""
    from backend.services import model_license
    if not model_license.commercial_safe_enabled():
        return None
    return upscale_supervisor.get_supervisor().license_refusal(payload)


def _proxy_post(path: str, json_data: dict, timeout: int = UPSCALING_TIMEOUT):
    """Proxy a POST request to the upscaling service with auth."""
    if path.startswith("/upscale/"):
        # Every upscale this API sends directly passes here; queued ones are
        # checked when the supervisor takes them.
        blocked = _license_refusal(json_data)
        if blocked:
            return {"error": blocked}, 409
    try:
        resp = requests.post(
            f"{UPSCALING_URL}{path}",
            json=json_data,
            headers=_auth_headers(),
            timeout=timeout,
        )
        try:
            return resp.json(), resp.status_code
        except ValueError:
            # A crash in the service is answered as plain text.
            return {"error": f"The upscaling service failed ({resp.text.strip()[:200] or resp.reason}). Its log says why."}, resp.status_code
    except requests.ConnectionError:
        return {"error": "Upscaling service not running"}, 503
    except Exception as e:
        return {"error": str(e)}, 500


def _proxy_post_download(path: str, json_data: dict):
    """POST to upscaling plugin with auth for a model download; a reply that
    is not JSON is passed on as its text."""
    try:
        resp = requests.post(
            f"{UPSCALING_URL}{path}",
            json=json_data,
            headers=_auth_headers(),
            timeout=(10, UPSCALING_DOWNLOAD_READ_TIMEOUT),
        )
        try:
            data = resp.json()
        except Exception:
            data = {"error": resp.text or resp.reason}
        return data, resp.status_code
    except requests.ConnectionError:
        return {"error": "Upscaling service not running"}, 503
    except requests.Timeout:
        return {"error": "Model download timed out"}, 504
    except Exception as e:
        return {"error": str(e)}, 500


def start_policy() -> dict:
    """Whether a submitted job starts the service while it is down, and if not
    why. Same checks as start_for_job, minus health."""
    from backend.services.plugin_bridge import (
        _plugin_manager, auto_orchestrator_enabled, job_service_start_enabled,
    )
    why_not = None
    if not job_service_start_enabled("upscale"):
        why_not = "job_start_off"
    elif not auto_orchestrator_enabled():
        why_not = "orchestrator_off"
    else:
        try:
            if _plugin_manager().state_store.get_user_enabled().get("upscaling") is False:
                why_not = "switched_off"
        except Exception:  # noqa: BLE001 - unknown preference: report the switches only
            pass
    return {"starts_on_job": why_not is None, "why_not": why_not}


@upscaling_bp.route("/autostart", methods=["GET"])
def autostart_policy():
    """start_policy, so the page only says a job starts the service when it will."""
    return success_response(data=start_policy(), message="Upscaling start policy")


@upscaling_bp.route("/health", methods=["GET"])
def health():
    """Get upscaling service health status."""
    data, status = _proxy_get("/health")
    if status == 200:
        return success_response(data=redact_fields(data), message="Upscaling service healthy")
    return error_response(data.get("error", "Service unavailable"), status)


@upscaling_bp.route("/models", methods=["GET"])
def list_models():
    """List available upscaling models."""
    data, status = _proxy_get("/models")
    if status == 200:
        from backend.services.upscaling_license import with_license_fields
        return success_response(data=with_license_fields(data), message="Models retrieved")
    return error_response(data.get("error", "Failed to list models"), status)


# Reported to the app's shared download tracker when the service is down:
# nothing can be downloading then, and the tracker reads this on every page load,
# so a stopped plugin is not an error here (and is never started by it).
_IDLE_DOWNLOAD = {
    "is_downloading": False,
    "status": "idle",
    "current_model": None,
    "progress": 0,
    "downloaded_mb": 0,
    "total_mb": 0,
    "error": None,
}


@upscaling_bp.route("/models/download", methods=["POST"])
def download_model():
    """Start installing a registered upscaling model (or the Face Enhancement
    files) in the plugin. Answers once it has started; follow it at
    GET /models/download-status. 409 while another install runs."""
    body = flask_request.get_json() or {}
    model = body.get("model")
    if not model or not isinstance(model, str):
        return error_response("model is required", 400)

    # The plugin's sidecar fetches from GitHub releases or the Hub, outside
    # this process's guard, so Network Access is asked before handing it on.
    from backend.utils import network_access as na
    na.require_mode(na.INTERNET, "model-install")
    down = _start_upscaling_for_job()
    if down is not None:
        return down

    from backend.services import model_license, upscaling_license
    if model_license.commercial_safe_enabled():
        listing, listing_status = _proxy_get("/models")
        if listing_status != 200 or not isinstance(listing, dict):
            return error_response(_proxy_error(listing, "Failed to list models"), listing_status)
        blocked = upscaling_license.install_block_reason(listing, model)
        if blocked:
            return error_response(str(blocked), 409, "LICENSE_NOT_COMMERCIAL", details=_license_details(blocked))

    data, status = _proxy_post_download("/models/download", {"model": model})
    if status in (200, 202) and isinstance(data, dict):
        if data.get("already_installed"):
            return success_response(data=data, message="Model already installed")
        return success_response(data=data, message="Model download started", status_code=202)
    return error_response(_proxy_error(data, "Download failed"), status if status not in (200, 202) else 500)


@upscaling_bp.route("/face-enhance/packages/status", methods=["GET"])
def face_enhance_packages_status():
    """Whether the Python packages Face Enhancement runs on (gfpgan,
    realesrgan, basicsr) are in the environment the plugin shares with the
    backend, and the state of their install."""
    from backend.services import face_restoration_service
    return success_response(data=face_restoration_service.packages_status(), message="Package status")


@upscaling_bp.route("/face-enhance/packages/install", methods=["POST"])
def face_enhance_packages_install():
    """Start installing those packages (backend/requirements-cv.txt). Answers
    once it has started; follow it at GET /face-enhance/packages/status."""
    from backend.services import face_restoration_service
    data = face_restoration_service.start_packages_install()
    if data.get("already_installed"):
        return success_response(data=data, message="Packages already installed")
    return success_response(data=data, message="Package install started", status_code=202)


@upscaling_bp.route("/models/download-status", methods=["GET"])
def download_status():
    """Progress of the plugin's model install (the idle status when the
    service is not running)."""
    data, status = _proxy_get("/models/download/status")
    if status == 200 and isinstance(data, dict):
        return success_response(data=data, message="Download status")
    if status == 503:
        return success_response(data={**_IDLE_DOWNLOAD, "service_running": False}, message="Download status")
    return error_response(_proxy_error(data, "Failed to read download status"), status)


@upscaling_bp.route("/models/download/cancel", methods=["POST"])
def cancel_download():
    """Stop the plugin's running model install; nothing it fetched is kept."""
    data, status = _proxy_post("/models/download/cancel", {})
    if status == 200 and isinstance(data, dict):
        return success_response(data=data, message="Download cancel requested")
    return error_response(_proxy_error(data, "Failed to cancel download"), status)


@upscaling_bp.route("/upscale/video", methods=["POST"])
def upscale_video():
    """Submit a video upscale job."""
    body = flask_request.get_json() or {}

    input_path = body.get("input_path")
    if not input_path:
        return error_response("input_path is required", 400)
    # The plugin reads this file and its result can be downloaded, so it has to
    # be one of the install's own stored files.
    input_path = _stored_path(input_path) if isinstance(input_path, str) else None
    if input_path is None:
        return error_response("input_path must be inside the uploads or outputs folder", 400)
    try:
        target_width = _parse_target_width(body.get("target_width"))
    except ValueError as exc:
        return error_response(str(exc), 400)

    suffix = body.get("suffix") or _target_suffix(target_width)
    try:
        output_path = _video_output_path(input_path, body.get("output_path"), suffix)
    except ValueError as exc:
        return error_response(str(exc), 400)

    payload = {
        "input_path": input_path,
        "output_path": output_path,
        "model": body.get("model"),
        "scale": body.get("scale"),
        "target_width": target_width,
        "suffix": suffix,
        "two_pass": body.get("two_pass", False),
        # The options /upload takes from its form, so a request it saved for
        # later (save_for_later) runs with the same settings.
        "sharpen": body.get("sharpen"),
        "denoise_strength": body.get("denoise_strength"),
        "face_enhance": body.get("face_enhance"),
        "double_fps": body.get("double_fps"),
    }
    # Remove None values (but keep two_pass even if False)
    payload = {k: v for k, v in payload.items() if v is not None}

    if upscale_supervisor.enabled():
        job, refusal, status = upscale_supervisor.get_supervisor().submit(
            "video", "/upscale/video", payload, os.path.basename(input_path)
        )
        if refusal:
            return error_response(refusal, status)
        return success_response(data=job, message="Upscale job queued")

    down = _start_upscaling_for_job()
    if down:
        return down
    data, status = _proxy_post("/upscale/video", payload, timeout=30)
    if status in (200, 202):
        return success_response(data=data, message="Upscale job submitted")
    return error_response(_proxy_error(data, "Failed to submit job"), status)


@upscaling_bp.route("/jobs", methods=["GET"])
def list_jobs():
    """List all upscale jobs."""
    data, status = _proxy_get("/jobs")
    if upscale_supervisor.enabled():
        service_jobs = data if status == 200 and isinstance(data, list) else []
        merged = upscale_supervisor.get_supervisor().merge_job_list(service_jobs)
        if status == 200 or merged:
            return success_response(data=merged, message="Jobs retrieved")
    if status == 200:
        return success_response(data=data, message="Jobs retrieved")
    return error_response(data.get("error", "Failed to list jobs"), status)


@upscaling_bp.route("/jobs/<job_id>", methods=["GET"])
def get_job(job_id):
    """Get upscale job status."""
    job = upscale_supervisor.get_supervisor().get_job(job_id)
    if job is not None:
        return success_response(data=job, message="Job status retrieved")
    data, status = _proxy_get(f"/jobs/{job_id}")
    if status == 200:
        return success_response(data=data, message="Job status retrieved")
    return error_response(data.get("error", "Job not found"), status)


@upscaling_bp.route("/jobs/<job_id>", methods=["DELETE"])
def cancel_job(job_id):
    """Cancel an upscale job."""
    queued = upscale_supervisor.get_supervisor().cancel(job_id)
    if queued is not None:
        return success_response(data=queued, message="Job cancelled")
    try:
        resp = requests.delete(
            f"{UPSCALING_URL}/jobs/{job_id}",
            headers=_auth_headers(),
            timeout=UPSCALING_TIMEOUT,
        )
        data = resp.json()
        if resp.status_code == 200:
            return success_response(data=data, message="Job cancelled")
        return error_response(data.get("error", "Failed to cancel"), resp.status_code)
    except requests.ConnectionError:
        return error_response("Upscaling service not running", 503)
    except Exception as e:
        return error_response(str(e), 500)


@upscaling_bp.route("/jobs", methods=["DELETE"])
def clear_finished_jobs():
    """Clear finished/failed/cancelled jobs from history. Active jobs untouched."""
    upscale_supervisor.get_supervisor().clear_finished()
    try:
        resp = requests.delete(
            f"{UPSCALING_URL}/jobs",
            headers=_auth_headers(),
            timeout=UPSCALING_TIMEOUT,
        )
        data = resp.json()
        if resp.status_code == 200:
            return success_response(data=data, message="Cleared finished jobs")
        return error_response(data.get("error", "Failed to clear"), resp.status_code)
    except requests.ConnectionError:
        return error_response("Upscaling service not running", 503)
    except Exception as e:
        return error_response(str(e), 500)


@upscaling_bp.route("/preview", methods=["POST"])
def preview_upscale():
    """Preview upscale by upscaling a single image (e.g. video frame)."""
    if "file" not in flask_request.files:
        return error_response("No file uploaded", 400)

    file = flask_request.files["file"]
    files = {"file": (file.filename, file.stream, file.mimetype)}
    
    data = {
        "model": flask_request.form.get("model"),
        "scale": flask_request.form.get("scale"),
        "sharpen": flask_request.form.get("sharpen"),
        "denoise_strength": flask_request.form.get("denoise_strength"),
        "two_pass": flask_request.form.get("two_pass"),
        "face_enhance": flask_request.form.get("face_enhance"),
    }
    
    down = _start_upscaling_for_job()
    if down:
        return down
    blocked = _license_refusal(data)
    if blocked:
        return error_response(str(blocked), 409, "LICENSE_NOT_COMMERCIAL", details=_license_details(blocked))
    try:
        with _gpu_turn(data.get("model")):
            resp = requests.post(
                f"{UPSCALING_URL}/upscale/image/upload",
                files=files,
                data={k: v for k, v in data.items() if v},
                headers=_auth_headers(),
                timeout=60,
            )
        if resp.status_code == 200:
            return send_file(
                io.BytesIO(resp.content),
                mimetype=resp.headers.get("content-type", "image/png"),
                as_attachment=False,
                download_name=f"preview_{file.filename}"
            )
        try:
            err_json = resp.json()
            return error_response(_proxy_error(err_json, "Failed to upscale preview"), resp.status_code)
        except Exception:
            return error_response(f"Upscaling failed: {resp.text}", resp.status_code)
    except upscale_supervisor.UpscaleGpuBusy as e:
        return error_response(str(e), 409)
    except requests.ConnectionError:
        return error_response("Upscaling service not running", 503)
    except Exception as e:
        return error_response(str(e), 500)


# --- Upload & Serve ---

def _get_upload_dir() -> Path:
    """Get the upload staging directory for upscaling."""
    from backend import config

    upload_dir = Path(config.OUTPUT_DIR) / "upscaling"
    upload_dir.mkdir(parents=True, exist_ok=True)
    return upload_dir


def _proxy_error(data, fallback: str) -> str:
    """Pull a message out of a plugin error body (FastAPI uses ``detail``)."""
    if isinstance(data, dict):
        message = data.get("error") or data.get("detail")
        if isinstance(message, list):
            return "; ".join(
                str(item.get("msg", item)) if isinstance(item, dict) else str(item)
                for item in message
            )
        if message:
            return str(message)
    return fallback


def _contained_file(base_dir: Path, name: str) -> Optional[Path]:
    """Resolve ``name`` as a direct child of ``base_dir``.

    Returns None when the name is empty, carries a path separator, or resolves
    (through ``..`` or a symlink) anywhere other than directly inside ``base_dir``.
    """
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        return None
    base = base_dir.resolve()
    joined = safe_join(str(base), name)
    if joined is None:
        return None
    candidate = Path(joined).resolve()
    return candidate if candidate.parent == base else None


ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv"}
ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

# A single still is seconds of GPU work; the request is held open for the result.
UPSCALING_IMAGE_TIMEOUT = 300  # seconds
# One that waited its turn in a queue has no request held open for it, and a
# camera photo on HAT-L takes far longer (10.4 s a megapixel-sized frame).
UPSCALING_QUEUED_IMAGE_TIMEOUT = 3600  # seconds

IMAGE_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}


def _image_input_dir() -> Path:
    """Staging directory for uploaded images awaiting upscale."""
    path = _get_upload_dir() / "input" / "images"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _image_output_dir() -> Path:
    """Directory the plugin writes upscaled stills into."""
    path = _get_upload_dir() / "output" / "images"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _stage_image(file) -> Path:
    """Save one uploaded image into the staging directory.

    The stored name is derived from ``secure_filename`` plus a short random
    token, so nothing the caller sends reaches the filesystem as a path and two
    uploads of the same name never collide. Raises ValueError on a rejected file.
    """
    if not file.filename:
        raise ValueError("No filename")
    safe_name = secure_filename(file.filename)
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError(f"Unsupported image type: {ext or file.filename}")
    stem = os.path.splitext(safe_name)[0] or "image"
    staged = _image_input_dir() / f"{stem}_{_name_token()}{ext}"
    file.save(str(staged))
    return staged


# The plugin's bounds for target_width (plugins/upscaling/service/app.py).
TARGET_WIDTH_MIN, TARGET_WIDTH_MAX = 16, 16384


def _parse_target_width(value) -> Optional[int]:
    """``target_width`` from a form or JSON body: None when absent, else the
    output's long edge in pixels. Raises ValueError on anything else."""
    if value is None or value == "":
        return None
    try:
        number = float(str(value).strip())
    except ValueError:
        number = float("nan")
    if not number.is_integer():
        raise ValueError(f"target_width must be a whole number of pixels, got {value!r}")
    width = int(number)
    if not TARGET_WIDTH_MIN <= width <= TARGET_WIDTH_MAX:
        raise ValueError(f"target_width must be between {TARGET_WIDTH_MIN} and {TARGET_WIDTH_MAX}")
    return width


def _image_options_from_form(form) -> dict:
    """Collect the shared upscale knobs out of a multipart form.

    Raises ValueError on a malformed ``target_width``.
    """
    options = {}
    model = form.get("model")
    if model:
        options["model"] = model
    scale = form.get("scale")
    if scale:
        options["scale"] = float(scale)
    target_width = _parse_target_width(form.get("target_width"))
    if target_width:
        options["target_width"] = target_width
    sharpen = form.get("sharpen")
    if sharpen is not None:
        options["sharpen"] = float(sharpen)
    denoise = form.get("denoise_strength")
    if denoise is not None:
        options["denoise_strength"] = float(denoise)
    for flag in ("two_pass", "face_enhance"):
        value = form.get(flag)
        if value and value.lower() in ("true", "1", "yes"):
            options[flag] = True
    return options


class PictureNotUpscaled(Exception):
    """Why a picture was not upscaled: ``message``, and the HTTP ``status`` a route answers with."""

    def __init__(self, message: str, status: int = 500):
        super().__init__(message)
        self.message, self.status = message, status


def upscale_picture(source, output, options: dict, *, wait: Optional[dict] = None,
                    begun: Optional[Callable[[], None]] = None) -> None:
    """Upscale the picture file ``source`` into ``output``, a PNG. The one way a
    single picture is upscaled: the Upscaling page, Files, the phone app and the
    Image Edit page's queue all come here.

    ``options`` are _image_options_from_form's. The caller has started the
    service. Raises PictureNotUpscaled. With ``wait`` (single_gpu_turn's
    arguments) the picture waits its turn on the GPU for that long, and behind a
    job the service runs on its own (its watch folder) too; without it a busy
    GPU is a 409 after a minute. ``begun`` is called once the turn has come.
    """
    payload = {"input_path": str(source), "output_path": str(output), **options}
    try:
        with _gpu_turn(payload.get("model"), **(wait or {})):
            while True:
                # A long wait can outlast the service.
                why = _why_not_started() if wait else None
                if why:
                    raise PictureNotUpscaled(why, 503)
                if begun:
                    begun()
                data, status = _proxy_post("/upscale/image", payload,
                                           timeout=UPSCALING_QUEUED_IMAGE_TIMEOUT if wait else UPSCALING_IMAGE_TIMEOUT)
                if status != 409 or not wait or not _service_has_job():
                    break
                wait["on_wait"]("a job of the upscaling service is under way")
                raise_if_stopped(wait["should_stop"], "waiting for the upscaling service")
                time.sleep(3)
    except upscale_supervisor.UpscaleGpuBusy as e:
        raise PictureNotUpscaled(str(e), 409) from e
    if status != 200:
        raise PictureNotUpscaled(_proxy_error(data, "Failed to upscale image"), status)


def _service_has_job() -> bool:
    data, status = _proxy_get("/status")
    return status == 200 and isinstance(data, dict) and bool(data.get("running_job"))


def models_listing() -> tuple[dict, bool]:
    """(the upscaling models with their license fields, whether the service is
    up). The service's own list, or while it is stopped what its catalog and
    its models folder say, in the same shape."""
    from backend.services.model_library import upscaling_models_on_disk
    from backend.services.upscaling_license import with_license_fields
    data, status = _proxy_get("/models", timeout=3)
    up = status == 200 and isinstance(data, dict)
    return with_license_fields(data if up else upscaling_models_on_disk()), up


def missing_for(options: dict, listing: dict) -> list[dict]:
    """What an upscale with ``options`` needs and this install lacks, as
    ``{"name", "size_mb"}``: the model, Face Enhancement's Python packages
    ("packages", no size) and its weights."""
    missing = []
    name = options.get("model") or listing.get("request_default") or listing.get("default_model")
    row = next((m for m in listing.get("available") or [] if m.get("name") == name), None)
    if row:
        missing.append({"name": name, "size_mb": row.get("size_mb")})
    face = listing.get("face_enhance") or {}
    if options.get("face_enhance") and not face.get("installed"):
        if face.get("supported") is False:
            missing.append({"name": "packages", "size_mb": None})
        if face.get("size_mb"):
            missing.append({"name": face.get("name"), "size_mb": face["size_mb"]})
    return missing


def make_ready(options: dict, *, note: Callable, should_stop: Callable[[], bool]) -> None:
    """Start the service and install what an upscale with ``options`` lacks.

    Only for a request a person made with the missing parts named to them
    beforehand (missing_for). ``note(stage, name, percent)`` hears each step:
    "starting", then "installing" with what and how far. Raises
    PictureNotUpscaled, or RenderStopped once ``should_stop()``.
    """
    from backend.services import face_restoration_service
    if not _upscaling_up():
        note("starting", None, None)
    why = _why_not_started()
    if why:
        raise PictureNotUpscaled(why, 503)
    raise_if_stopped(should_stop, "starting the upscaling service")
    listing, _up = models_listing()
    missing = missing_for(options, listing)
    if any(m["name"] == "packages" for m in missing):
        note("installing", "gfpgan", None)
        state = face_restoration_service.start_packages_install()
        while state.get("is_installing"):
            # pip is not cut short; the packages are kept for the next time.
            raise_if_stopped(should_stop, "installing the face packages")
            time.sleep(1)
            state = face_restoration_service.packages_status()
        listing, _up = models_listing()
        if (listing.get("face_enhance") or {}).get("supported") is False:
            raise PictureNotUpscaled("Face Enhancement cannot run: its packages did not install or do not load. "
                                     f"{state.get('error') or ''}".strip() + " Turn it off to upscale without it.", 409)
        missing = missing_for(options, listing)
    for part in missing:
        _install_and_wait(part["name"], listing, note, should_stop)


def _install_and_wait(name: str, listing: dict, note: Callable, should_stop: Callable[[], bool]) -> None:
    """Have the service install ``name`` and follow it to the end. Raises PictureNotUpscaled."""
    from backend.services import upscaling_license
    from backend.utils import network_access as na
    na.require_mode(na.INTERNET, "model-install")
    blocked = upscaling_license.install_block_reason(listing, name)
    if blocked:
        raise PictureNotUpscaled(str(blocked), 409)
    note("installing", name, 0)
    while True:
        data, status = _proxy_post_download("/models/download", {"model": name})
        if status in (200, 202):
            break
        if status != 409 or not (_proxy_get("/models/download/status")[0] or {}).get("is_downloading"):
            raise PictureNotUpscaled(f"{name} could not be installed: {_proxy_error(data, 'the download did not start')}", status)
        # Another install runs; the service takes one at a time.
        raise_if_stopped(should_stop, f"waiting to install {name}")
        time.sleep(1)
    while not data.get("already_installed"):
        state, status = _proxy_get("/models/download/status")
        if status != 200:
            raise PictureNotUpscaled(f"{name} could not be installed: {_proxy_error(state, 'the service stopped')}", status)
        if not state.get("is_downloading"):
            if state.get("status") == "completed":
                return
            raise PictureNotUpscaled(f"{name} could not be installed: {state.get('error') or 'the download was cancelled'}")
        note("installing", name, state.get("progress"))
        if should_stop():
            _proxy_post("/models/download/cancel", {})
            raise_if_stopped(should_stop, f"installing {name}")
        time.sleep(1)


@upscaling_bp.route("/upscale/image", methods=["POST"])
def upscale_image():
    """Upload one image and upscale it synchronously.

    A still finishes in seconds, so this returns the finished file rather than
    a job id; batches go through ``/upscale/images`` and the job queue instead.
    """
    if "file" not in flask_request.files:
        return error_response("No file uploaded", 400)

    try:
        options = _image_options_from_form(flask_request.form)
        staged = _stage_image(flask_request.files["file"])
    except ValueError as exc:
        return error_response(str(exc), 400)

    output_path = _image_output_dir() / f"{staged.stem}_upscaled.png"
    down = _start_upscaling_for_job()
    if down:
        return down
    try:
        upscale_picture(staged, output_path, options)
    except PictureNotUpscaled as e:
        return error_response(e.message, e.status)
    return success_response(
        data={
            "output_file": output_path.name,
            "url": f"/api/upscaling/output/image/{output_path.name}",
        },
        message="Image upscaled",
    )


@upscaling_bp.route("/upscale/images", methods=["POST"])
def upscale_images():
    """Upload N images and queue them as one job on the plugin's GPU worker."""
    files = flask_request.files.getlist("files")
    if not files:
        return error_response("No files uploaded", 400)
    try:
        options = _image_options_from_form(flask_request.form)
    except ValueError as exc:
        return error_response(str(exc), 400)

    staged = []
    rejected = []
    for file in files:
        try:
            staged.append(_stage_image(file))
        except ValueError as exc:
            rejected.append(str(exc))

    if not staged:
        return error_response(rejected[0] if rejected else "No usable images", 400)

    payload = {
        "inputs": [str(p) for p in staged],
        "output_dir": str(_image_output_dir()),
        "suffix": "upscaled",
        **options,
    }

    if upscale_supervisor.enabled():
        label = staged[0].name if len(staged) == 1 else f"{len(staged)} images"
        job, refusal, status = upscale_supervisor.get_supervisor().submit(
            "image_batch", "/upscale/images", payload, label
        )
        if refusal:
            return error_response(refusal, status)
        return success_response(
            data={**job, "queued": len(staged), "rejected": rejected},
            message=f"Queued {len(staged)} image(s) for upscaling",
        )

    down = _start_upscaling_for_job()
    if down:
        return down
    data, status = _proxy_post("/upscale/images", payload, timeout=30)
    if status in (200, 202):
        return success_response(
            data={
                **(data if isinstance(data, dict) else {}),
                "queued": len(staged),
                "rejected": rejected,
            },
            message=f"Queued {len(staged)} image(s) for upscaling",
        )
    return error_response(_proxy_error(data, "Failed to submit image batch"), status)


# Formats the upscaler reads: OpenCV for stills, ffmpeg for video.
DOCUMENT_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"})
DOCUMENT_VIDEO_EXTENSIONS = frozenset({".mp4", ".webm", ".mov", ".mkv", ".avi"})


def _free_sibling_name(document, physical_path: Path, ext: str) -> tuple[Path, str]:
    """``<stem>_upscaled<ext>`` beside the source, ``(2)`` and up when the name is taken."""
    from backend.models import Document as DBDocument, db
    from backend.utils.filename_resolver import resolve_storage_filename

    rel_dir = str(Path(document.path).parent)
    rel_dir = "" if rel_dir == "." else rel_dir
    name = resolve_storage_filename(document.folder_id, physical_path.parent, rel_dir,
                                    f"{physical_path.stem}_upscaled{ext}", db.session, DBDocument)
    return physical_path.parent / name, (f"{rel_dir}/{name}" if rel_dir else name)


def _file_beside(source_id: int, out_path: Path, doc_path: str) -> dict:
    """Add the upscaled file to the source document's folder."""
    from datetime import datetime as _datetime

    from backend.models import Document as DBDocument, db

    source = db.session.get(DBDocument, source_id)
    row = DBDocument(
        filename=out_path.name,
        path=doc_path,
        folder_id=source.folder_id if source else None,
        type=out_path.suffix.lower(),
        size=out_path.stat().st_size,
        index_status="NOT_INDEXED",
        uploaded_at=_datetime.now(),
    )
    db.session.add(row)
    db.session.commit()
    return {"document_id": row.id, "filename": row.filename, "path": row.path}


@upscaling_bp.route("/upscale/document", methods=["POST"])
def upscale_document():
    """Upscale an image or video from the Files page; the result is filed beside it.

    JSON: ``document_id`` plus the usual knobs (model, scale, sharpen,
    denoise_strength, two_pass, face_enhance). An image returns the new
    document; a video is queued and its document appears when the job completes.
    """
    from flask import current_app
    from backend.models import Document as DBDocument, db

    body = flask_request.get_json(silent=True) or {}
    try:
        doc_id = int(body.get("document_id"))
    except (TypeError, ValueError):
        return error_response("document_id is required", 400)
    document = db.session.get(DBDocument, doc_id)
    if document is None:
        return error_response("Document not found", 404)
    from backend.services.document_path_resolver import resolve_document_path
    source = resolve_document_path(document)
    if source is None:
        return error_response("File not found on disk", 404)

    ext = source.suffix.lower()
    is_video = ext in DOCUMENT_VIDEO_EXTENSIONS
    if not is_video and ext not in DOCUMENT_IMAGE_EXTENSIONS:
        return error_response(f"{ext or 'This file'} cannot be upscaled; images and videos only", 400)

    try:
        options = _image_options_from_form({k: (str(v) if v is not None else None)
                                            for k, v in body.items() if k != "document_id"})
    except ValueError as exc:
        return error_response(str(exc), 400)
    out_path, doc_path = _free_sibling_name(document, source, ".mp4" if is_video else ".png")

    if is_video:
        if not upscale_supervisor.enabled():
            return error_response("Upscaling a video from Files needs the upscale queue "
                                  "(GUAARDVARK_UPSCALE_GPU_SESSION is off)", 409)
        app = current_app._get_current_object()

        def file_it(job, _id=doc_id, _out=out_path, _dp=doc_path):
            with app.app_context():
                _file_beside(_id, _out, _dp)

        payload = {"input_path": str(source), "output_path": str(out_path), "suffix": "upscaled", **options}
        job, refusal, status = upscale_supervisor.get_supervisor().submit(
            "video", "/upscale/video", payload, source.name, on_complete=file_it)
        if refusal:
            return error_response(refusal, status)
        return success_response(data={**job, "output_file": out_path.name}, message="Upscale job queued")

    down = _start_upscaling_for_job()
    if down:
        return down
    try:
        upscale_picture(source, out_path, options)
    except PictureNotUpscaled as e:
        return error_response(e.message, e.status)
    if not out_path.is_file():
        return error_response("Failed to upscale image", 500)
    return success_response(data=_file_beside(doc_id, out_path, doc_path), message="Image upscaled")


@upscaling_bp.route("/output/image/<path:filename>", methods=["GET"])
def serve_image_output(filename):
    """Serve an upscaled still out of the plugin's image output directory."""
    output_dir = _image_output_dir()
    file_path = _contained_file(output_dir, filename)
    if file_path is None:
        return error_response("Invalid path", 400)
    if not file_path.exists():
        return error_response("File not found", 404)

    mimetype = IMAGE_MIME_TYPES.get(file_path.suffix.lower(), "application/octet-stream")
    return send_file(str(file_path), mimetype=mimetype)



def _name_token() -> str:
    """The short random part that keeps two files of the same name apart."""
    return uuid.uuid4().hex[:8]


def _free_output_path(path: str) -> str:
    """``path``, or the same name with a short token before the extension when
    a file is already there, so an earlier result is never replaced."""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    return f"{root}_{_name_token()}{ext}"


def _stored_path(path) -> Optional[str]:
    """The real location of ``path`` (``..`` and symlinks followed) when it is
    inside the uploads or output folders and not in a private one: where a
    source may be read from and a result written. None otherwise."""
    from backend.services.document_path_resolver import private_output_folder, serve_roots
    from backend.utils.path_guard import PathEscapesRoot, contained_path

    try:
        real = os.path.realpath(path)
    except (OSError, ValueError, TypeError):
        return None
    if private_output_folder(real) is not None:
        return None
    for root in serve_roots():
        try:
            inside = contained_path(root, real)
        except PathEscapesRoot:
            continue
        if inside != str(root):
            return inside
    return None


def _video_output_path(input_path: str, wanted, suffix: str) -> str:
    """Where a video upscale writes, as a name no earlier result has.

    A path the caller names must be inside the uploads or output folders
    (ValueError otherwise). With none named the result goes beside the input.
    """
    if not isinstance(suffix, str) or any(c in suffix for c in "/\\\x00"):
        raise ValueError("suffix must not contain a path separator")
    if wanted:
        path = _stored_path(wanted) if isinstance(wanted, str) else None
        if path is None:
            raise ValueError("output_path must be inside the uploads or outputs folder")
        return _free_output_path(path)
    name = f"{os.path.splitext(os.path.basename(input_path))[0]}_{suffix}.mp4"
    path = _stored_path(os.path.join(os.path.dirname(input_path), name))
    if path is None:
        raise ValueError("input_path must be inside the uploads or outputs folder")
    return _free_output_path(path)


def _target_suffix(target_width: Optional[int]) -> str:
    """Output name suffix for a video upscale: the preset it reaches, if any."""
    if target_width and target_width >= 7680:
        return "8k"
    if target_width and target_width >= 3840:
        return "4k"
    return "upscaled"


@upscaling_bp.route("/upload", methods=["POST"])
def upload_and_upscale():
    """Upload a video file and submit it for upscaling."""
    if "file" not in flask_request.files:
        return error_response("No file uploaded", 400)

    file = flask_request.files["file"]
    if not file.filename:
        return error_response("No filename", 400)

    filename = secure_filename(file.filename)
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_VIDEO_EXTENSIONS:
        return error_response(f"Unsupported file type: {ext}", 400)

    try:
        target_width = _parse_target_width(flask_request.form.get("target_width"))
    except ValueError as exc:
        return error_response(str(exc), 400)

    upload_dir = _get_upload_dir()
    suffix = _target_suffix(target_width)
    # A second upload of a name keeps the first upload and its result: when
    # either is on disk, this one is stored under the name plus a short token,
    # as staged images are.
    base_name = os.path.splitext(filename)[0] or "video"
    if (upload_dir / "input" / f"{base_name}{ext}").exists() or (
        upload_dir / "output" / f"{base_name}_{suffix}{ext}"
    ).exists():
        base_name = f"{base_name}_{_name_token()}"
    input_path = upload_dir / "input" / f"{base_name}{ext}"
    input_path.parent.mkdir(parents=True, exist_ok=True)

    # Save uploaded file
    file.save(str(input_path))
    logger.info(f"Uploaded video saved: {input_path}")

    # Build output path
    model = flask_request.form.get("model")
    scale = flask_request.form.get("scale")
    output_path = upload_dir / "output" / f"{base_name}_{suffix}{ext}"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Submit to upscaling service
    payload = {
        "input_path": str(input_path),
        "output_path": str(output_path),
        "suffix": suffix,
    }
    if model:
        payload["model"] = model
    if scale:
        payload["scale"] = float(scale)
    if target_width:
        payload["target_width"] = target_width
        
    sharpen = flask_request.form.get("sharpen")
    if sharpen is not None:
        payload["sharpen"] = float(sharpen)
        
    denoise = flask_request.form.get("denoise_strength")
    if denoise is not None:
        payload["denoise_strength"] = float(denoise)
        
    two_pass = flask_request.form.get("two_pass")
    if two_pass and two_pass.lower() in ("true", "1", "yes"):
        payload["two_pass"] = True
        
    face_enhance = flask_request.form.get("face_enhance")
    if face_enhance and face_enhance.lower() in ("true", "1", "yes"):
        payload["face_enhance"] = True
        
    double_fps = flask_request.form.get("double_fps")
    if double_fps and double_fps.lower() in ("true", "1", "yes"):
        payload["double_fps"] = True

    # The file is kept and nothing starts: the caller gets the request to send
    # to /upscale/video later (a scheduled upscale).
    if (flask_request.form.get("save_for_later") or "").lower() in ("true", "1", "yes"):
        return success_response(
            data={"request": payload, "filename": filename},
            message="Upload received; nothing started",
        )

    if upscale_supervisor.enabled():
        job, refusal, status = upscale_supervisor.get_supervisor().submit(
            "video", "/upscale/video", payload, filename
        )
        if refusal:
            return error_response(refusal, status)
        return success_response(
            data={**job, "output_path": str(output_path)},
            message="Upload received, upscale job queued",
        )

    down = _start_upscaling_for_job()
    if down:
        return down
    data, status = _proxy_post("/upscale/video", payload, timeout=30)
    if status in (200, 202):
        return success_response(
            data={**(data if isinstance(data, dict) else {}), "output_path": str(output_path)},
            message="Upload received, upscale job submitted",
        )
    return error_response(_proxy_error(data, "Failed to submit upscale job"), status)


@upscaling_bp.route("/output/<path:filename>", methods=["GET"])
def serve_output(filename):
    """Serve an upscaled output video."""
    output_dir = _get_upload_dir() / "output"
    file_path = _contained_file(output_dir, filename)
    if file_path is None:
        return error_response("Invalid path", 400)
    if not file_path.exists():
        return error_response("File not found", 404)

    ext = file_path.suffix.lower()
    mime_map = {
        ".mp4": "video/mp4",
        ".mkv": "video/x-matroska",
        ".avi": "video/x-msvideo",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
    }
    return send_file(str(file_path), mimetype=mime_map.get(ext, "application/octet-stream"))
