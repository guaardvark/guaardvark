"""Video Editor API — proxy blueprint for the video_editor plugin service.

Modeled on audio_foundry_api.py: thin forwarder to the FastAPI service on 8207.
Auto-discovered by backend.utils.blueprint_discovery.

Resolves Document IDs to absolute paths before forwarding — frontend callers
pass `document_id` for audio_path / video_paths and we substitute the on-disk
file path the plugin actually opens.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

import requests
from flask import Blueprint, jsonify, request as flask_request

from backend.services.video_editor_projects import ProjectStore

logger = logging.getLogger(__name__)

video_editor_bp = Blueprint("video_editor", __name__, url_prefix="/api/video-editor")

PLUGIN_URL = "http://127.0.0.1:8207"
QUICK_TIMEOUT = 10        # /health, /status, /config, /jobs
ANALYZE_TIMEOUT = 120     # /analyze — synchronous librosa pass; a few seconds for
                          # a typical song, generous for long/large files.
RENDER_TIMEOUT = 1200     # /beat-sync/render returns a job_id immediately,
                          # but a synchronous melt encode can take ~minutes;
                          # keep generous in case render_mp4=true is requested.

# Named-project store. Lives under STORAGE_DIR/video-editor-projects; migrates the
# legacy single-slot session (state_api's video_editor_session.json) on first use.
try:
    from backend.config import STORAGE_DIR
except ImportError:  # pragma: no cover - script-style import fallback
    from config import STORAGE_DIR  # type: ignore

_PROJECTS_DIR = os.path.join(STORAGE_DIR, "video-editor-projects")
_LEGACY_SESSION_FILE = os.path.join(STORAGE_DIR, "video_editor_session.json")
_project_store = ProjectStore(_PROJECTS_DIR)


def _stringify_detail(detail: Any) -> str:
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list):
        messages = []
        for item in detail:
            if isinstance(item, dict):
                loc = ".".join(str(part) for part in item.get("loc", []) if part != "body")
                msg = item.get("msg") or item.get("message") or str(item)
                messages.append(f"{loc}: {msg}" if loc else msg)
            else:
                messages.append(str(item))
        return "; ".join(messages)
    if isinstance(detail, dict):
        return detail.get("message") or detail.get("error") or json.dumps(detail, default=str)
    return str(detail)


def _response_body(resp: requests.Response) -> dict[str, Any]:
    try:
        body = resp.json()
    except ValueError:
        body = {"message": resp.text or resp.reason or "Plugin returned a non-JSON response"}

    if not isinstance(body, dict):
        body = {"data": body}

    if resp.status_code >= 400:
        detail = body.get("detail")
        error = body.get("error")
        message = (
            _stringify_detail(error)
            if error
            else _stringify_detail(detail)
            if detail is not None
            else body.get("message")
            or resp.reason
            or f"Video Editor service returned {resp.status_code}"
        )
        body = {
            **body,
            "error": message,
            "message": body.get("message") or message,
            "status_code": resp.status_code,
        }

    return body


def _proxy_get(path: str, timeout: int = QUICK_TIMEOUT):
    try:
        resp = requests.get(f"{PLUGIN_URL}{path}", timeout=timeout)
        return _response_body(resp), resp.status_code
    except requests.ConnectionError:
        return {"error": "Video Editor service not running"}, 503
    except requests.Timeout:
        return {"error": f"Video Editor request timed out after {timeout}s"}, 504
    except Exception as e:  # noqa: BLE001
        logger.exception("Video Editor GET %s failed", path)
        return {"error": str(e)}, 500


def _proxy_post(path: str, json_data: dict, timeout: int):
    try:
        resp = requests.post(f"{PLUGIN_URL}{path}", json=json_data, timeout=timeout)
        return _response_body(resp), resp.status_code
    except requests.ConnectionError:
        return {"error": "Video Editor service not running"}, 503
    except requests.Timeout:
        return {"error": f"Video Editor request timed out after {timeout}s"}, 504
    except Exception as e:  # noqa: BLE001
        logger.exception("Video Editor POST %s failed", path)
        return {"error": str(e)}, 500


# The page whose plugins plugin_bridge.ROUTE_PLUGIN_MAP names, and the Python
# environment scripts/start.sh builds from the internet on the first start.
PLUGIN_ROUTE = "/video-editor"
_PLUGIN_VENV_PYTHON = Path(__file__).resolve().parents[2] / "plugins" / "video_editor" / "venv" / "bin" / "python"


def _service_up() -> bool:
    try:
        return requests.get(f"{PLUGIN_URL}/health", timeout=2).status_code == 200
    except requests.RequestException:
        return False


def _start_failure(error: Any) -> str:
    """The sentence in a failed start's output: its last "Error:" line, else its first line."""
    lines = [line.strip() for line in str(error or "").splitlines() if line.strip()]
    named = [line for line in lines if line.startswith("Error:")]
    if named:
        return named[-1][len("Error:"):].strip()
    return lines[0] if lines else "it did not answer after its start"


def _start_for_press():
    """None when the editor service answers; else the response to return.

    A press that needs the service (Plan, Render, a trim, a rescan) starts it
    when it is stopped, as opening the page from the menu does. The first
    start installs the plugin's packages from the internet, so while they are
    missing and Network Access is below Internet the press gets the Network
    Access refusal, which the pages turn into a Turn on Network Access button.
    GUAARDVARK_JOB_SERVICE_START=0 keeps the service stopped. The health,
    recipe and job routes the pages poll never start it.
    """
    if _service_up():
        return None
    from backend.services.plugin_bridge import JOB_SERVICE_START_ENV, job_service_start_enabled, start_route_plugins
    if os.environ.get(JOB_SERVICE_START_ENV, "").strip() and not job_service_start_enabled():
        return jsonify({"error": f"Video Editor service not running (automatic start is off: {JOB_SERVICE_START_ENV})"}), 503
    if not _PLUGIN_VENV_PYTHON.exists():
        from backend.utils import network_access as na
        try:
            na.require_mode(na.INTERNET, "video_editor", action="install the Video Editor's packages")
        except na.NetworkAccessBlocked as refused:
            return jsonify(refused.to_dict()), 409
    try:
        result = start_route_plugins(PLUGIN_ROUTE)
    except Exception as exc:  # noqa: BLE001 - the press gets the reason, not a 500
        logger.exception("Video Editor start for a press failed")
        result = {"error": str(exc)}
    if _service_up():
        return None
    return jsonify({"error": f"The Video Editor service could not be started: {_start_failure(result.get('error'))}"}), 503


def _press_post(path: str, json_data: dict, timeout: int):
    """Forward a person's press, starting the editor service first when it is stopped."""
    refused = _start_for_press()
    if refused:
        return refused
    body, status_code = _proxy_post(path, json_data, timeout)
    return jsonify(body), status_code


def _resolve_document(doc_id: Any) -> Optional[str]:
    """Resolve a Document row by id to its absolute path. Returns None if missing."""
    if not doc_id:
        return None
    # Document.path is stored relative to its storage root; the shared
    # resolver knows the roots and checks the file is there.
    from backend.services.document_path_resolver import resolve_by_id
    found = resolve_by_id(doc_id)
    return str(found) if found else None


def _document_name(doc_id: Any) -> Optional[str]:
    """The name the library shows for a document, for messages about it."""
    try:
        from backend.models import Document, db
        doc = db.session.get(Document, int(doc_id))
        return doc.filename if doc else None
    except Exception:  # noqa: BLE001
        return None


def _expand_paths(payload: dict[str, Any]) -> dict[str, Any]:
    """In-place: replace document_id / video_document_ids with absolute file paths.

    Frontend may send either `audio_path` (string) or `audio_document_id` (int).
    Same for the video pool.
    """
    if "audio_document_id" in payload and not payload.get("audio_path"):
        resolved = _resolve_document(payload.pop("audio_document_id"))
        if resolved:
            payload["audio_path"] = resolved

    if "video_document_ids" in payload and not payload.get("video_paths"):
        ids = payload.pop("video_document_ids") or []
        paths = [_resolve_document(d) for d in ids]
        payload["video_paths"] = [p for p in paths if p]

    return payload


# ---------- read-side ---------------------------------------------------------

@video_editor_bp.route("/health", methods=["GET"])
def health():
    body, status = _proxy_get("/health")
    return jsonify(body), status


@video_editor_bp.route("/status", methods=["GET"])
def status():
    body, status_code = _proxy_get("/status")
    return jsonify(body), status_code


@video_editor_bp.route("/config", methods=["GET"])
def config():
    body, status_code = _proxy_get("/config")
    return jsonify(body), status_code


@video_editor_bp.route("/jobs", methods=["GET"])
def list_jobs():
    body, status_code = _proxy_get(f"/jobs?limit={flask_request.args.get('limit', 50)}")
    return jsonify(body), status_code


@video_editor_bp.route("/jobs/<job_id>", methods=["GET"])
def get_job(job_id: str):
    body, status_code = _proxy_get(f"/jobs/{job_id}")
    return jsonify(body), status_code


# ---------- write-side --------------------------------------------------------

@video_editor_bp.route("/analyze", methods=["POST"])
def analyze_song_route():
    """Analyze a song → tempo + beat_times + energy sections. Resolves a song document id."""
    payload = flask_request.get_json(silent=True) or {}
    if not payload.get("audio_path"):
        doc_id = payload.pop("song_document_id", None) or payload.pop("audio_document_id", None)
        resolved = _resolve_document(doc_id)
        if resolved:
            payload["audio_path"] = resolved
    return _press_post("/analyze", payload, timeout=ANALYZE_TIMEOUT)


@video_editor_bp.route("/beat-sync/render", methods=["POST"])
def beat_sync_render():
    payload = flask_request.get_json(silent=True) or {}
    refused = melt_refusal() if payload.get("render_mp4") else None
    if refused:
        return refused
    payload = _expand_paths(payload)
    return _press_post("/beat-sync/render", payload, timeout=RENDER_TIMEOUT)


@video_editor_bp.route("/auto-editor/trim", methods=["POST"])
def auto_editor_trim():
    payload = flask_request.get_json(silent=True) or {}
    if "document_id" in payload and not payload.get("input_path"):
        resolved = _resolve_document(payload.pop("document_id"))
        if resolved:
            payload["input_path"] = resolved
    return _press_post("/auto-editor/trim", payload, timeout=RENDER_TIMEOUT)


@video_editor_bp.route("/shotcut/compose", methods=["POST"])
def shotcut_compose():
    payload = flask_request.get_json(silent=True) or {}
    refused = melt_refusal() if payload.get("render_mp4") else None
    if refused:
        return refused
    return _press_post("/shotcut/compose", payload, timeout=QUICK_TIMEOUT)


@video_editor_bp.route("/shotcut/compose-arrangement", methods=["POST"])
def shotcut_compose_arrangement():
    """Multi-clip render path. Resolves the song document_id if provided."""
    payload = flask_request.get_json(silent=True) or {}
    # Asked before the arrangement is composed: without melt the plugin writes
    # the project and then fails the render.
    refused = melt_refusal() if payload.get("render_mp4") else None
    if refused:
        return refused
    if "song_document_id" in payload and not payload.get("audio_path"):
        resolved = _resolve_document(payload.pop("song_document_id"))
        if resolved:
            payload["audio_path"] = resolved
    return _press_post("/shotcut/compose-arrangement", payload, timeout=RENDER_TIMEOUT)


@video_editor_bp.route("/catalog/filters", methods=["GET"])
def list_filter_catalog():
    body, status_code = _proxy_get("/catalog/filters")
    return jsonify(body), status_code


@video_editor_bp.route("/catalog/transitions", methods=["GET"])
def list_transition_catalog():
    body, status_code = _proxy_get("/catalog/transitions")
    return jsonify(body), status_code


@video_editor_bp.route("/vision/rescan-clip", methods=["POST"])
def rescan_clip():
    """Force-bust the cache for one clip and re-run vision analysis."""
    payload = flask_request.get_json(silent=True) or {}
    if "document_id" in payload and not payload.get("source_path"):
        resolved = _resolve_document(payload.pop("document_id"))
        if resolved:
            payload["source_path"] = resolved
    return _press_post("/vision/rescan-clip", payload, timeout=RENDER_TIMEOUT)


@video_editor_bp.route("/vision/clip-hash", methods=["POST"])
def get_clip_hash():
    """Resolve a clip's content hash for building frame-thumbnail URLs."""
    payload = flask_request.get_json(silent=True) or {}
    if "document_id" in payload and not payload.get("source_path"):
        resolved = _resolve_document(payload.pop("document_id"))
        if resolved:
            payload["source_path"] = resolved
    body, status_code = _proxy_post("/vision/clip-hash", payload, timeout=QUICK_TIMEOUT)
    return jsonify(body), status_code


@video_editor_bp.route("/vision/frames/<clip_hash>/<int:frame_index>", methods=["GET"])
def get_sampled_frame(clip_hash: str, frame_index: int):
    """Stream a sampled JPEG frame from the plugin to the browser."""
    import requests
    try:
        resp = requests.get(
            f"{PLUGIN_URL}/vision/frames/{clip_hash}/{frame_index}",
            timeout=QUICK_TIMEOUT,
            stream=False,
        )
    except requests.ConnectionError:
        return jsonify({"error": "Video Editor service not running"}), 503

    if resp.status_code != 200:
        return jsonify({"error": f"plugin returned {resp.status_code}"}), resp.status_code
    from flask import Response
    return Response(resp.content, mimetype="image/jpeg")


# ---------- A1 endpoints: bin-driven Plan pipeline ---------------------------

@video_editor_bp.route("/recipes", methods=["GET"])
def list_recipes():
    body, status_code = _proxy_get("/recipes")
    return jsonify(body), status_code


@video_editor_bp.route("/plan", methods=["POST"])
def submit_plan():
    """Bin + song → arrangement. Resolves bin clip document_ids to paths first."""
    payload = flask_request.get_json(silent=True) or {}

    # Expand bin_clips' document_id → source_path
    expanded_bin: list[dict[str, Any]] = []
    unresolved_clip_ids: list[Any] = []
    for entry in payload.get("bin_clips") or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("source_path"):
            expanded_bin.append(entry)
            continue
        doc_id = entry.get("document_id")
        if doc_id:
            path = _resolve_document(doc_id)
            if path:
                expanded_bin.append({
                    "clip_id": entry.get("clip_id") or f"doc{doc_id}",
                    "source_path": path,
                    "document_id": doc_id,
                    "name": entry.get("name") or _document_name(doc_id),
                })
            else:
                unresolved_clip_ids.append(doc_id)
    payload["bin_clips"] = expanded_bin

    # Expand song
    unresolved_song_id = None
    if not payload.get("song_path") and payload.get("song_document_id"):
        path = _resolve_document(payload["song_document_id"])
        if path:
            payload["song_path"] = path
        else:
            unresolved_song_id = payload["song_document_id"]

    if unresolved_clip_ids or not expanded_bin:
        return jsonify({
            "error": "Could not resolve one or more video clips for planning.",
            "unresolved_clip_document_ids": unresolved_clip_ids,
            "resolved_clip_count": len(expanded_bin),
        }), 400
    if unresolved_song_id or not payload.get("song_path"):
        return jsonify({
            "error": "Could not resolve the master soundtrack for planning.",
            "unresolved_song_document_id": unresolved_song_id,
        }), 400

    return _press_post("/plan", payload, timeout=RENDER_TIMEOUT)


@video_editor_bp.route("/vision/scan-clips", methods=["POST"])
def vision_scan_clips():
    """A1: returns neutral defaults. A3: real vision call inside the plugin."""
    payload = flask_request.get_json(silent=True) or {}
    if "document_ids" in payload and not payload.get("clip_paths"):
        ids = payload.pop("document_ids") or []
        payload["clip_paths"] = [p for p in (_resolve_document(d) for d in ids) if p]
    return _press_post("/vision/scan-clips", payload, timeout=RENDER_TIMEOUT)


@video_editor_bp.route("/open-in-shotcut", methods=["POST"])
def open_in_shotcut():
    """Open a project in Shotcut on this machine's desktop. A refusal for want
    of Shotcut carries ``missing: "shotcut"``, which the page turns into an
    Install button (POST /install-shotcut)."""
    payload = flask_request.get_json(silent=True) or {}
    body, status_code = _proxy_post("/open-in-shotcut", payload, timeout=QUICK_TIMEOUT)
    detail = body.get("detail")
    if status_code >= 400 and isinstance(detail, dict) and detail.get("missing"):
        body["missing"] = detail["missing"]
    return jsonify(body), status_code


# ---------- The programs the editor needs: melt renders, Shotcut opens --------
# What the Install buttons may install, by tool. Package names are allowlisted
# here because they reach a shell line run as root (privileged_apt).
_EDITOR_TOOLS = {
    "melt": {
        "name": "melt",
        "packages": frozenset({"melt", "frei0r-plugins"}),  # frei0r: the glow and pixelate filters
        "button": "Install melt",
        "brew": "brew install mlt",
        "other": "Install melt or Shotcut with this system's package manager, then try again.",
    },
    "shotcut": {
        "name": "Shotcut",
        "packages": frozenset({"shotcut"}),
        "button": "Install Shotcut",
        "brew": "brew install --cask shotcut",
        "other": "Install Shotcut from shotcut.org or this system's package manager, then try again.",
    },
}


def _melt_found() -> bool:
    from backend.services import music_video_service
    return music_video_service.melt_found()


def _shotcut_found() -> bool:
    """Whether Shotcut can be opened here. The editor service looks in every
    place Shotcut installs to (PATH, snap, Flatpak, the macOS app); while it is
    stopped, PATH answers, which is where the apt package puts it."""
    import shutil
    body, status_code = _proxy_get("/status")
    if status_code == 200:
        return bool(((body.get("prereqs") or {}).get("shotcut") or {}).get("found"))
    return bool(shutil.which("shotcut"))


def melt_refusal(what: str = "The video is rendered"):
    """A 409 when melt is not on this machine, else None. ``missing: "melt"``
    is what the pages turn into an Install melt button."""
    if _melt_found():
        return None
    return jsonify({
        "error": (f"{what} with melt, which is not installed on this machine. Install it "
                  "(Linux: sudo apt-get install -y melt, or install Shotcut; macOS: brew install mlt), "
                  "then try again."),
        "missing": "melt",
    }), 409


def install_editor_tool(tool: str, installed=None):
    """Install melt or Shotcut at a person's press; answers a Flask response.

    Linux with apt only, through the privileged-apt helper the voice and agent
    display installs use: silent where sudo needs no password, otherwise a
    password prompt on the desktop. Anywhere else, and when neither route
    exists, the answer carries the command to run by hand. ``installed`` says
    whether the tool is on the machine (default: the editor's own check).
    """
    import shutil
    import sys
    from backend.utils import network_access as na
    from backend.utils.privileged_apt import manual_apt_command, run_privileged_apt

    spec = _EDITOR_TOOLS[tool]
    name, button = spec["name"], spec["button"]
    installed = installed or (_melt_found if tool == "melt" else _shotcut_found)
    if installed():
        return jsonify({"success": True, "already_installed": True})
    packages = sorted(spec["packages"])
    if not sys.platform.startswith("linux") or not shutil.which("apt-get"):
        command = spec["brew"] if sys.platform == "darwin" else None
        return jsonify({
            "success": False, "needs_manual_install": True, "manual_command": command,
            "error": (f"Guaardvark installs {name} itself only where apt is the package manager. "
                      + (f"Run this in a terminal, then try again: {command}" if command else spec["other"])),
        }), 409
    na.require_mode(na.INTERNET, "package-install")
    apt = run_privileged_apt(packages, allowed=spec["packages"], timeout=900 if tool == "shotcut" else 600,
                             log_label=f"{name} install")
    if apt["ok"] and installed():
        return jsonify({"success": True, "method": apt["method"]})
    command = manual_apt_command(packages)
    if apt["method"] == "none":
        return jsonify({
            "success": False, "needs_manual_install": True, "manual_command": command,
            "error": (f"Installing {name} needs an administrator password, and this session has no desktop "
                      f"to show the prompt on. Run this on the machine itself, then try again: {command}"),
        }), 409
    if apt["method"] == "pkexec" and apt["returncode"] == 126:
        return jsonify({"success": False, "error": (
            f"The password prompt was dismissed or the password was wrong. Press {button} again "
            "and approve the prompt on your desktop.")}), 403
    if apt["returncode"] == "timeout":
        return jsonify({"success": False, "error": (
            "Timed out waiting for the install. If a password prompt is open on your desktop, "
            f"approve it and press {button} again.")}), 504
    tail = (apt.get("stderr") or "").strip()[-300:]
    return jsonify({
        "success": False, "manual_command": command,
        "error": (f"{name} could not be installed" + (f": {tail}" if tail else "")
                  + f". To install it by hand, run: {command}"),
    }), 500


@video_editor_bp.route("/tools", methods=["GET"])
def editor_tools():
    """Whether melt and Shotcut are on this machine now, read from the machine
    and not from what the editor service found when it started."""
    return jsonify({"success": True, "melt": {"found": _melt_found()}, "shotcut": {"found": _shotcut_found()}})


@video_editor_bp.route("/install-melt", methods=["POST"])
def install_melt():
    return install_editor_tool("melt")


@video_editor_bp.route("/install-shotcut", methods=["POST"])
def install_shotcut():
    return install_editor_tool("shotcut")


# ---------- Named projects (file-per-project store) --------------------------
# Draft-buffer save model: PUT /projects/current = autosave (writes the draft);
# PUT /projects/<id> = explicit Save (promotes the draft to the project file).
# Card layout stays GLOBAL on /api/state/video-editor — not per project.

def _project_error(e: Exception, what: str):
    if isinstance(e, FileNotFoundError):
        return jsonify({"error": f"{what}: project not found"}), 404
    if isinstance(e, ValueError):  # invalid project id (path-traversal guard)
        return jsonify({"error": f"{what}: {e}"}), 400
    logger.exception("video-editor projects: %s failed", what)
    return jsonify({"error": str(e)}), 500


@video_editor_bp.route("/projects", methods=["GET"])
def list_projects():
    """Metadata-only catalog for the gallery + the current project id."""
    try:
        return jsonify(_project_store.list_projects()), 200
    except Exception as e:  # noqa: BLE001
        return _project_error(e, "list")


@video_editor_bp.route("/projects", methods=["POST"])
def create_project():
    payload = flask_request.get_json(silent=True) or {}
    name = (payload.get("name") or "Untitled").strip() or "Untitled"
    try:
        return jsonify(_project_store.create(name, editable=payload.get("editable"))), 201
    except Exception as e:  # noqa: BLE001
        return _project_error(e, "create")


@video_editor_bp.route("/projects/current", methods=["GET"])
def get_current_project():
    """The project to open on load — migrating the legacy session or creating an
    Untitled if there's nothing yet. Returns working state (draft if newer) + _meta."""
    try:
        return jsonify(_project_store.ensure_current(legacy_path=_LEGACY_SESSION_FILE)), 200
    except Exception as e:  # noqa: BLE001
        return _project_error(e, "current")


@video_editor_bp.route("/projects/current", methods=["PUT"])
def autosave_current_project():
    """Autosave → writes the draft shadow of the current project (never the project)."""
    payload = flask_request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "autosave body must be a JSON object"}), 400
    try:
        pid = _project_store.get_current_id()
        if not pid or not _project_store.exists(pid):
            # Establish current FIRST (migrating the legacy session if present), so a
            # debounced autosave racing the initial load can't bypass migration and
            # strand the old single-slot session.
            pid = _project_store.ensure_current(legacy_path=_LEGACY_SESSION_FILE)["_meta"]["id"]
        return jsonify(_project_store.save_draft(pid, payload)), 200
    except Exception as e:  # noqa: BLE001
        return _project_error(e, "autosave")


@video_editor_bp.route("/projects/<pid>/draft", methods=["PUT"])
def autosave_project_draft(pid: str):
    """Autosave → writes the draft of a SPECIFIC project id (not the server's
    'current' pointer). The client targets the id it is editing, so an in-flight
    autosave can never land in a different project after the user switches."""
    payload = flask_request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "draft body must be a JSON object"}), 400
    try:
        return jsonify(_project_store.save_draft(pid, payload)), 200
    except Exception as e:  # noqa: BLE001
        return _project_error(e, "autosave-draft")


@video_editor_bp.route("/projects/<pid>", methods=["GET"])
def open_project(pid: str):
    try:
        return jsonify(_project_store.open(pid)), 200
    except Exception as e:  # noqa: BLE001
        return _project_error(e, "open")


@video_editor_bp.route("/projects/<pid>", methods=["PUT"])
def save_project(pid: str):
    """Explicit Save → promote the draft (or an explicit body) to the project file."""
    payload = flask_request.get_json(silent=True)
    # A dict body merges on top of the newest state; no body (or empty) promotes
    # the draft. A non-dict body is rejected rather than silently mishandled.
    if payload is not None and not isinstance(payload, dict):
        return jsonify({"error": "save body must be a JSON object"}), 400
    editable = payload if payload else None
    try:
        return jsonify(_project_store.save(pid, editable=editable)), 200
    except Exception as e:  # noqa: BLE001
        return _project_error(e, "save")


@video_editor_bp.route("/projects/<pid>/save-as", methods=["POST"])
def save_project_as(pid: str):
    payload = flask_request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    if not name:
        return jsonify({"error": "name is required"}), 400
    try:
        return jsonify(_project_store.save_as(pid, name, editable=payload.get("editable"))), 201
    except Exception as e:  # noqa: BLE001
        return _project_error(e, "save-as")


@video_editor_bp.route("/projects/<pid>", methods=["PATCH"])
def rename_project(pid: str):
    payload = flask_request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    if not name:
        return jsonify({"error": "name is required"}), 400
    try:
        return jsonify(_project_store.rename(pid, name)), 200
    except Exception as e:  # noqa: BLE001
        return _project_error(e, "rename")


@video_editor_bp.route("/projects/<pid>", methods=["DELETE"])
def delete_project(pid: str):
    try:
        return jsonify(_project_store.delete(pid)), 200
    except Exception as e:  # noqa: BLE001
        return _project_error(e, "delete")


@video_editor_bp.route("/projects/<pid>/validate", methods=["POST"])
def validate_project(pid: str):
    """Reference-integrity report: each bin clip classified ok|missing|stale."""
    try:
        return jsonify(_project_store.validate_refs(pid, _resolve_document)), 200
    except Exception as e:  # noqa: BLE001
        return _project_error(e, "validate")
