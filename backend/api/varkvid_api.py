"""VarkVid: plan a narrated motion-graphics video, approve it, render it.

Plans and renders start tool jobs, read back over GET /api/tools/jobs/<id>; the render's stage is on /progress/<key>.
"""

from __future__ import annotations

import logging
from typing import Dict, List

from flask import Blueprint, Response, request, send_file

from backend.services import tool_jobs
from backend.utils.response_utils import error_response, success_response

logger = logging.getLogger(__name__)

varkvid_bp = Blueprint("varkvid", __name__, url_prefix="/api/varkvid")

# "kokoro" is the Audio Foundry engine: Kokoro's voices, and a saved voice
# (clone:<clip>), which the plugin speaks with Chatterbox.
ENGINES = ("auto", "kokoro", "piper")


def _service():
    from backend.services.varkvid import service
    return service


def _shapes(body: Dict) -> List[str]:
    from backend.services.varkvid.render import SHAPES
    wanted = body.get("shapes") or ["wide"]
    shapes = [s for s in dict.fromkeys(wanted) if s in SHAPES]
    return shapes or ["wide"]


@varkvid_bp.route("/status", methods=["GET"])
def status_route():
    return success_response(_service().status())


def _seconds(body: Dict) -> int:
    from backend.services.varkvid.plan import LENGTHS
    seconds = body.get("seconds")
    return seconds if seconds in LENGTHS else 60


@varkvid_bp.route("/plan", methods=["POST"])
def plan_route():
    body = request.get_json(silent=True) or {}
    brief = str(body.get("brief") or "").strip()
    facts = str(body.get("facts") or "")
    notes = str(body.get("notes") or "")
    seconds = _seconds(body)
    # The plan on the card, sent with a note so the planner changes it rather than starting over.
    previous = body.get("previous")
    if not isinstance(previous, dict) or not isinstance(previous.get("shots"), list):
        previous = None
    service = _service()
    refused = service.check_request(brief, facts=facts, notes=notes, seconds=seconds, previous=previous)
    if refused:
        return error_response(refused[1], 400, refused[0])
    try:
        job = service.start_plan(
            brief, seconds=seconds, shapes=_shapes(body), look=body.get("look") or None,
            facts=facts, notes=notes, previous=previous)
    except tool_jobs.ToolJobsBusy as e:
        return error_response(str(e), 429, "BUSY")
    return success_response(job, message="Planning", status_code=202)


@varkvid_bp.route("/make", methods=["POST"])
def make_route():
    """A brief to a finished video in one job, for callers without the plan card (the CLI).

    ``render: false`` stops after the plan. The job's result carries the plan in
    ``metadata.plan`` and, once rendered, the video URLs in ``metadata.videos``.
    """
    from backend.services.varkvid.plan import LENGTHS
    body = request.get_json(silent=True) or {}
    brief = str(body.get("brief") or "").strip()
    facts = str(body.get("facts") or "")
    if body.get("seconds") is not None and body.get("seconds") not in LENGTHS:
        return error_response(f"seconds is one of {', '.join(map(str, LENGTHS))}.", 400, "BAD_LENGTH")
    seconds = _seconds(body)
    service = _service()
    refused = service.check_request(brief, facts=facts, seconds=seconds)
    if refused:
        return error_response(refused[1], 400, refused[0])
    voice_id = body.get("voice") if isinstance(body.get("voice"), str) and body.get("voice") else None
    try:
        job = service.start_video(brief, seconds=seconds, shapes=_shapes(body), look=body.get("look") or None,
                                  facts=facts, voice_id=voice_id, track=body.get("track") or None,
                                  render_video=body.get("render") is not False, tool="varkvid_make")
    except tool_jobs.ToolJobsBusy as e:
        return error_response(str(e), 429, "BUSY")
    return success_response(job, message="Making", status_code=202)


@varkvid_bp.route("/review", methods=["POST"])
def review_route():
    body = request.get_json(silent=True) or {}
    planned = body.get("plan")
    if not isinstance(planned, dict):
        return error_response("A plan is required.", 400, "NO_PLAN")
    return success_response({"problems": _service().review(planned, _shapes(body))})


@varkvid_bp.route("/preview", methods=["POST"])
def preview_route():
    from backend.services.varkvid import render
    from backend.services.varkvid.templates import BUILDERS, Overflow
    body = request.get_json(silent=True) or {}
    shot = body.get("shot")
    if not isinstance(shot, dict) or shot.get("template") not in BUILDERS:
        return error_response("A shot is required.", 400, "NO_SHOT")
    shape = body.get("shape") if body.get("shape") in render.SHAPES else "wide"
    try:
        image = render.preview(shot, body.get("look"), shape, int(body.get("index") or 0), int(body.get("count") or 1))
    except Overflow as e:
        return error_response(str(e), 422, "TOO_LONG")
    except (KeyError, TypeError, ValueError) as e:
        return error_response(str(e), 422, "NO_PREVIEW")
    return Response(image, mimetype="image/jpeg")


@varkvid_bp.route("/render", methods=["POST"])
def render_route():
    body = request.get_json(silent=True) or {}
    planned = body.get("plan")
    if not isinstance(planned, dict) or not planned.get("shots"):
        return error_response("A plan is required.", 400, "NO_PLAN")
    service = _service()
    shapes = _shapes(body)
    problems = service.review(planned, shapes)
    if problems:
        return error_response("Fix the marked shots first.", 400, "PLAN_HAS_PROBLEMS", details={"problems": problems})
    engine = body.get("engine") if body.get("engine") in ENGINES else "auto"
    voice_id = body.get("voice") if isinstance(body.get("voice"), str) and body.get("voice") else None
    gone = service.missing_saved_voices(planned, voice_id)
    if gone:
        return error_response(
            "A saved voice this video uses is no longer available (its clip was deleted or its consent "
            "withdrawn): " + ", ".join(gone) + ". Choose another voice, then render again.",
            400, "SAVED_VOICE_GONE", details={"voices": gone})
    try:
        job = service.start_render(planned, shapes=shapes, voice_id=voice_id, engine=engine,
                                   track=body.get("track") or None)
    except tool_jobs.ToolJobsBusy as e:
        return error_response(str(e), 429, "BUSY")
    return success_response(job, message="Rendering", status_code=202)


@varkvid_bp.route("/progress/<key>", methods=["GET"])
def progress_route(key: str):
    return success_response(_service().progress(key) or {"stage": "", "share": 0})


@varkvid_bp.route("/progress/<key>/stop", methods=["POST"])
def stop_route(key: str):
    _service().request_stop(key)
    return success_response({"stopping": True})


@varkvid_bp.route("/runs", methods=["GET"])
def runs_route():
    return success_response({"runs": _service().list_runs()})


@varkvid_bp.route("/files/<run_id>/<shape>/<name>", methods=["GET"])
def file_route(run_id: str, shape: str, name: str):
    path = _service().served_file(run_id, shape, name)
    if path is None:
        return error_response("No such file.", 404, "NOT_FOUND")
    return send_file(path, conditional=True, as_attachment=request.args.get("download") == "1")


@varkvid_bp.route("/runs/<run_id>/poster/<shape>", methods=["GET"])
def poster_route(run_id: str, shape: str):
    path = _service().poster(run_id, shape)
    if path is None:
        return error_response("No poster for that video.", 404, "NOT_FOUND")
    return send_file(path, conditional=True)


@varkvid_bp.route("/tracks", methods=["POST"])
def tracks_route():
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return error_response("Choose an audio file.", 400, "NO_FILE")
    try:
        return success_response(_service().add_track(upload.filename, upload.save), status_code=201)
    except ValueError as e:
        return error_response(str(e), 400, "BAD_FILE")


@varkvid_bp.route("/media", methods=["POST"])
def media_route():
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return error_response("Choose a picture or clip.", 400, "NO_FILE")
    try:
        return success_response(_service().add_media(upload.filename, upload.save), status_code=201)
    except ValueError as e:
        return error_response(str(e), 400, "BAD_FILE")


@varkvid_bp.route("/media/<media_id>", methods=["GET"])
def media_file_route(media_id: str):
    path = _service().media_path(media_id)
    if path is None:
        return error_response("No such file.", 404, "NOT_FOUND")
    return send_file(path, conditional=True)


@varkvid_bp.route("/runs/<run_id>/open/<shape>", methods=["POST"])
def open_route(run_id: str, shape: str):
    try:
        opened = _service().open_in_shotcut(run_id, shape)
    except FileNotFoundError as e:
        return error_response(str(e), 404, "NO_SHOTCUT")
    if not opened:
        return error_response("That video has no project file.", 404, "NOT_FOUND")
    return success_response({"opened": True})
