"""Guaardvark's API for the pack, under /api/cane.

Styles, schemas and checking an edit run here, in the backend, and need only jsonschema.
Rendering needs skia and a newer numpy than the backend has, so jobs go to the sidecar in
plugin/ (start it from the Plugins page) through the client in cane/service.py.

    GET    /health, /styles, /styles/ID, /schema/edit|style
    POST   /check
    GET    /jobs                      POST /jobs               a render, project, full or arrange job
    GET    /jobs/ID[?wait_s=N]        POST /jobs/ID/cancel     DELETE /jobs/ID
    GET    /jobs/ID/file/PATH         a file inside the job's folder; range requests are answered
    POST   /jobs/ID/open-in-shotcut   the job's Shotcut project, opened on this machine
    POST   /jobs/ID/library           the job's finished video, added to Guaardvark's library

Every route that writes, and the file route, first asks core's rule for a protected route.
Opening Shotcut, reading footage outside the media folders (`local` on an arrange job) and
naming a `notify` address are for a caller on this machine only.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from flask import Blueprint, request, send_file

from backend.utils import auth_guard
from backend.utils.response_utils import error_response, success_response

from ..cane import config, service
from ..cane.edit import SCHEMA_PATH as EDIT_SCHEMA
from ..cane.style import SCHEMA_PATH as STYLE_SCHEMA

cane_bp = Blueprint("citizen_cane", __name__, url_prefix="/api/cane")

DOWN = "The Citizen Cane service is not running. Start it from the Plugins page."
NOT_ALLOWED = "This device is not allowed to do that here. Use the Guaardvark machine itself, or send its API key."
THIS_MACHINE = "Shotcut opens on the machine Guaardvark runs on, so this works only from that machine."
NO_SHOTCUT = ("Shotcut was not found on this machine. Install Shotcut, or set CANE_SHOTCUT to the path of its "
              "program and restart Guaardvark.")
STARTED_WITHIN_S = 1.5   # a Shotcut that is gone by then with an error never showed a window
TAKE_ID = re.compile(r"ls_[0-9a-f]{12}")


class _Stop(Exception):
    """A request this blueprint refuses itself; `response` is what the caller gets."""

    def __init__(self, response: Any):
        self.response = response


def _stop(message: str, status: int, **kw: Any) -> _Stop:
    return _Stop(error_response(message, status, **kw))


def _answered(call, *args: Any, status: int = 200, **kw: Any):
    """The sidecar's reply to one client call as this API's response, errors included."""
    try:
        return success_response(call(*args, **kw), status_code=status)
    except service.ServiceDown:
        return error_response(DOWN, 503, error_code="SERVICE_DOWN")
    except service.Refused as r:
        return _refused(r)


def _refused(r: service.Refused):
    return error_response(str(r), r.status, details={k: v for k, v in r.body.items() if k != "error"} or None)


def _guard() -> None:
    if not auth_guard.caller_is_authorized():
        raise _stop(NOT_ALLOWED, 403, error_code="FORBIDDEN")


def _job(job_id: str) -> Dict[str, Any]:
    """The job's record from the sidecar, or the response that says why there is none."""
    try:
        return service.job(job_id)
    except service.ServiceDown:
        raise _stop(DOWN, 503, error_code="SERVICE_DOWN")
    except service.Refused as r:
        raise _Stop(_refused(r))


@cane_bp.errorhandler(_Stop)
def _stopped(stop: _Stop):
    return stop.response


# --------------------------------------------------------------------------- answered in the backend

@cane_bp.route("/health", methods=["GET"])
def health():
    try:
        about = service.about()
    except service.ServiceDown:
        return error_response(DOWN, 503, error_code="SERVICE_DOWN")
    except service.Refused as r:
        return _refused(r)
    if about.get("status") != "healthy":
        missing = sorted(k for k, found in (about.get("programs") or {}).items() if not found and k != "melt")
        return error_response(f"The Citizen Cane service is running but cannot render: {' and '.join(missing) or 'a program'} "
                              "was not found.", 503, details=about)
    return success_response(about)


@cane_bp.route("/styles", methods=["GET"])
def styles():
    return success_response({"styles": service.list_styles()})


@cane_bp.route("/styles/<style_id>", methods=["GET"])
def style(style_id: str):
    try:
        return success_response(service.get_style(style_id))
    except service.NotFound:
        return error_response(f"There is no style '{style_id}'.", 404)


@cane_bp.route("/schema/<which>", methods=["GET"])
def schema(which: str):
    if which not in ("edit", "style"):
        return error_response("The schemas are 'edit' and 'style'.", 404)
    return success_response(json.loads((EDIT_SCHEMA if which == "edit" else STYLE_SCHEMA).read_text(encoding="utf-8")))


@cane_bp.route("/check", methods=["POST"])
def check():
    _guard()
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("edit"), dict):
        return error_response("The body needs an 'edit' object.", 400)
    return success_response(service.check(body["edit"], style_id=body.get("style")))


# --------------------------------------------------------------------------- footage, as the page names it

def _library_file(doc_id: Any, what: str) -> str:
    """The file behind a library entry, by its id."""
    from backend.services.document_path_resolver import resolve_by_id

    try:
        found = resolve_by_id(doc_id)
    except (TypeError, ValueError):
        found = None
    if not found:
        raise _stop(f"The {what} with id {doc_id!r} is not in the library, or its file is gone. Pick it again.", 422)
    return str(found)


def _library_name(doc_id: Any) -> Optional[str]:
    """The name the library shows for an entry; its file is stored under another."""
    from backend.models import Document, db

    doc = db.session.get(Document, int(doc_id))
    return doc.filename if doc is not None else None


def _source(source: Any) -> Any:
    """Turn what the page sends into what the arranger reads: library ids become files, and a
    Long Take is given the place its record is kept. Anything else goes on as it is, and the
    sidecar says what is wrong with it."""
    if not isinstance(source, dict):
        return source
    kind = source.get("kind")
    if kind == "library":
        ids = source.get("ids")
        if not isinstance(ids, list) or not ids:
            raise _stop("A library source needs 'ids': the clips to cut, in order.", 400)
        out: Dict[str, Any] = {"kind": "files", "files": [_library_file(i, "clip") for i in ids]}
        if source.get("ranges") is not None:
            out["ranges"] = source["ranges"]   # the part of each clip to use; the arranger checks them
        named = dict(zip(out["files"], ids))
        if source.get("song_id") not in (None, ""):
            out["song"] = _library_file(source["song_id"], "song")
            named[out["song"]] = source["song_id"]
        elif source.get("song"):
            out["song"] = source["song"]
        # The plan speaks of each file by the name the library shows for it.
        out["names"] = {path: name for path, name in ((p, _library_name(i)) for p, i in named.items()) if name}
        return out
    if kind == "long_take":
        from backend.config import OUTPUT_DIR

        takes = Path(OUTPUT_DIR) / "long_shots"
        take_id = source.get("id")
        out = {k: v for k, v in source.items() if k not in ("record", "folder")}
        if take_id == "latest":
            out["folder"] = str(takes)
        elif isinstance(take_id, str) and TAKE_ID.fullmatch(take_id):
            out["record"] = str(takes / take_id / "project.json")
        return out
    return source


# --------------------------------------------------------------------------- passed on to the sidecar

@cane_bp.route("/jobs", methods=["GET"])
def jobs():
    return _answered(lambda: {"jobs": service.jobs()})


@cane_bp.route("/jobs", methods=["POST"])
def submit():
    _guard()
    body = request.get_json(silent=True)
    body = dict(body) if isinstance(body, dict) else {}
    here = auth_guard.request_is_from_this_machine()
    if not here:
        body.pop("notify", None)   # the sidecar posts there; only this machine may say where
    if body.get("kind") == "arrange":
        body["source"] = _source(body.get("source"))
        body["local"] = here       # never the caller's word: footage outside the media folders is for this machine
    else:
        body.pop("local", None)
    return _answered(service.submit, body, status=202)


@cane_bp.route("/jobs/<job_id>", methods=["GET"])
def job(job_id: str):
    try:
        wait_s = float(request.args.get("wait_s") or 0)
    except ValueError:
        return error_response("'wait_s' must be a number of seconds.", 400)
    return _answered(service.job, job_id, wait_s=wait_s)


@cane_bp.route("/jobs/<job_id>", methods=["DELETE"])
def remove(job_id: str):
    _guard()
    return _answered(service.remove, job_id)


@cane_bp.route("/jobs/<job_id>/cancel", methods=["POST"])
def cancel(job_id: str):
    _guard()
    return _answered(service.cancel, job_id)


def _inside(folder: Path, name: str) -> Optional[Path]:
    """The file `name` inside `folder`, wherever links lead, or None."""
    folder = folder.resolve()
    target = (folder / name).resolve()
    return target if folder in target.parents and target.is_file() else None


@cane_bp.route("/jobs/<job_id>/file/<path:name>", methods=["GET"])
def job_file(job_id: str, name: str):
    _guard()
    target = _inside(Path(_job(job_id)["dir"]), name)
    if target is None:
        return error_response(f"Job {job_id} has no file '{name}'.", 404)
    return send_file(target, conditional=True)   # conditional: a Range header gets a 206 with that part


@cane_bp.route("/jobs/<job_id>/open-in-shotcut", methods=["POST"])
def open_in_shotcut(job_id: str):
    _guard()
    if not auth_guard.request_is_from_this_machine():
        return error_response(THIS_MACHINE, 403, error_code="THIS_MACHINE_ONLY")
    record = _job(job_id)
    named = (record.get("result") or {}).get("project")
    folder = Path(record["dir"])
    project = _inside(folder, os.path.relpath(named, folder)) if isinstance(named, str) and named else None
    if project is None or project.suffix != ".mlt":
        return error_response(f"Job {job_id} has no Shotcut project yet. Render the cut first.", 409)
    shotcut = config.load().shotcut
    if not shotcut:
        return error_response(NO_SHOTCUT, 409, error_code="NO_SHOTCUT")
    try:
        proc = subprocess.Popen([shotcut, str(project)], start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        return error_response(f"Shotcut ({shotcut}) could not be started: {e}. Set CANE_SHOTCUT to the path of its "
                              "program and restart Guaardvark.", 409, error_code="NO_SHOTCUT")
    try:
        code = proc.wait(timeout=STARTED_WITHIN_S)
    except subprocess.TimeoutExpired:
        threading.Thread(target=proc.wait, name="cane-shotcut", daemon=True).start()   # no zombie when it closes
        code = 0
    if code:   # a launcher that hands over and leaves ends with 0; an error means no window came up
        return error_response(f"Shotcut ({shotcut}) closed as soon as it started (exit {code}), so the project was not "
                              f"opened. Start Shotcut yourself and open {project} from its File menu.", 409,
                              error_code="SHOTCUT_CLOSED")
    return success_response({"opened": str(project), "program": shotcut})


@cane_bp.route("/jobs/<job_id>/library", methods=["POST"])
def to_library(job_id: str):
    """Add the job's finished video to the library, where it is: {"id", "filename"}. `name` in the
    body is what the library calls it; asking again for the same job answers the same entry."""
    _guard()
    record = _job(job_id)
    named = (record.get("result") or {}).get("out")
    folder = Path(record["dir"])
    done = record.get("status") == "done" and isinstance(named, str) and named
    video = _inside(folder, os.path.relpath(named, folder)) if done else None
    if video is None:
        return error_response(f"Job {job_id} has no finished video. Make the video first.", 409)
    body = request.get_json(silent=True)
    name = body.get("name") if isinstance(body, dict) else None
    name = re.sub(r"[\\/\x00-\x1f]+", " ", name).strip()[:120] if isinstance(name, str) else ""
    from backend.services.output_registration import register_file

    doc = register_file(physical_path=str(video), folder_name="Videos", subfolder_name="Cuts",
                        filename=f"{name or record.get('title') or video.stem}{video.suffix}",
                        file_metadata={"source": "cut", "job": job_id, "style": record.get("style")})
    if doc is None:
        return error_response(f"The video was made ({video}) but the library did not take it.", 500)
    return success_response({"id": doc.id, "filename": doc.filename})
