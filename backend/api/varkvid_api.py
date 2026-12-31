"""VarkVid: plan a narrated motion-graphics video, approve it, render it.

Plans and renders start tool jobs, read back over GET /api/tools/jobs/<id>; the render's stage is on /progress/<key>.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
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
    """A brief to a video in one job, for callers without the plan card (the CLI, the night shift).

    ``document`` (a library document id or exact filename) is the brief when none is
    given, else it joins the facts. ``seconds`` left out or "auto" follows the brief.
    ``review: true`` (or the older ``render: false``) stops once the plan is kept as a
    run; POST /runs/<run_id>/render renders it. The job's result carries the plan in
    ``metadata.plan``, the run in ``metadata.run_id`` and, once rendered, the video URLs
    in ``metadata.videos``.
    """
    body = request.get_json(silent=True) or {}
    service = _service()
    asked, refused = service.prepare(str(body.get("brief") or ""), facts=str(body.get("facts") or ""),
                                     document=body.get("document"), seconds=body.get("seconds"))
    if refused:
        return error_response(refused[1], 400, refused[0])
    voice_id = body.get("voice") if isinstance(body.get("voice"), str) and body.get("voice") else None
    track = body.get("track") or None
    review = body.get("review") is True or body.get("render") is False
    try:
        job = service.start_video(asked["brief"], seconds=asked["seconds"], shapes=_shapes(body),
                                  look=body.get("look") or None, facts=asked["facts"], voice_id=voice_id,
                                  track=track, review=review, document=asked["document"],
                                  seconds_auto=asked["seconds_auto"], tool="varkvid_make")
    except ValueError as e:
        return error_response(str(e), 400, "CANNOT_RENDER")
    except tool_jobs.ToolJobsBusy as e:
        return error_response(str(e), 429, "BUSY")
    return success_response({**job, "seconds": asked["seconds"], "document": asked["document"]},
                            message="Making", status_code=202)


@varkvid_bp.route("/runs/<run_id>", methods=["GET"])
def run_route(run_id: str):
    """One run, a plan kept for review (no ``shapes`` yet) included."""
    info = _service().run_info(run_id)
    if info is None:
        return error_response("No such run.", 404, "NOT_FOUND")
    return success_response(info)


@varkvid_bp.route("/runs/<run_id>/plan", methods=["PUT"])
def run_plan_route(run_id: str):
    """Keep an edit of a plan that has not been rendered (its title, summary, shots, banner and say_as)."""
    body = request.get_json(silent=True) or {}
    try:
        return success_response(_service().save_plan(run_id, body.get("plan")))
    except LookupError as e:
        return error_response(str(e), 404, "NOT_FOUND")
    except ValueError as e:
        return error_response(str(e), 400, "BAD_PLAN")


@varkvid_bp.route("/runs/<run_id>/render", methods=["POST"])
def run_render_route(run_id: str):
    """Render a run's kept plan. ``voice``, ``track`` and ``shapes`` replace what it was asked with."""
    body = request.get_json(silent=True) or {}
    voice_id = body.get("voice") if isinstance(body.get("voice"), str) else None
    track = body.get("track") if isinstance(body.get("track"), str) else None
    try:
        job = _service().start_run_render(run_id, voice_id=voice_id, track=track,
                                          shapes=_shapes(body) if body.get("shapes") else None,
                                          tool="varkvid_render")
    except LookupError as e:
        return error_response(str(e), 404, "NOT_FOUND")
    except ValueError as e:
        return error_response(str(e), 400, "CANNOT_RENDER")
    except tool_jobs.ToolJobsBusy as e:
        return error_response(str(e), 429, "BUSY")
    return success_response(job, message="Rendering", status_code=202)


@varkvid_bp.route("/runs/<run_id>/revise", methods=["POST"])
def run_revise_route(run_id: str):
    """Change a run's plan by an instruction, kept as a new run; ``review: true`` stops before rendering."""
    body = request.get_json(silent=True) or {}
    review = body.get("review") is True
    service = _service()
    try:
        job = service.start_revision(run_id, str(body.get("instruction") or ""), review=review,
                                     tool="varkvid_revise")
    except LookupError as e:
        return error_response(str(e), 404, "NOT_FOUND")
    except ValueError as e:
        return error_response(str(e), 400, "CANNOT_REVISE")
    except tool_jobs.ToolJobsBusy as e:
        return error_response(str(e), 429, "BUSY")
    return success_response(job, message="Revising", status_code=202)


@varkvid_bp.route("/jobs/<job_id>/stop", methods=["POST"])
def job_stop_route(job_id: str):
    """Stop a VarkVid job by its job id (the night shift's cancel), as /progress/<key>/stop does."""
    if not _service().stop_job(job_id):
        return error_response("No such VarkVid job running here.", 404, "NOT_FOUND")
    return success_response({"stopping": True})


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
    from backend.services.varkvid.style import BannerProblem
    from backend.services.varkvid.templates import BUILDERS, Overflow
    body = request.get_json(silent=True) or {}
    shot = body.get("shot")
    if not isinstance(shot, dict) or shot.get("template") not in BUILDERS:
        return error_response("A shot is required.", 400, "NO_SHOT")
    shape = body.get("shape") if body.get("shape") in render.SHAPES else "wide"
    try:
        image = _service().preview(shot, body.get("look"), shape, int(body.get("index") or 0), int(body.get("count") or 1),
                                   body.get("banner"))
    except BannerProblem as e:
        return error_response(str(e), 422, "BANNER_PROBLEM")
    except Overflow as e:
        return error_response(str(e), 422, "TOO_LONG")
    except (KeyError, TypeError, ValueError) as e:
        return error_response(str(e), 422, "NO_PREVIEW")
    return Response(image, mimetype="image/jpeg")


@varkvid_bp.route("/hear", methods=["POST"])
def hear_route():
    """Read a line as the render would, for the page's listen buttons; answers with a WAV.

    ``narration`` with the plan's ``cast`` reads one shot. Without it the line is the first
    one ``speaker`` (null is the narrator) has in ``narrations``, else ``sample``.
    """
    from backend.services.varkvid.voice import VoiceUnavailable
    body = request.get_json(silent=True) or {}
    service = _service()
    voice_id = body.get("voice") if isinstance(body.get("voice"), str) and body.get("voice") else None
    cast = {str(k): v if isinstance(v, str) else "" for k, v in body["cast"].items()} if isinstance(body.get("cast"), dict) else {}
    text = str(body.get("narration") or "").strip()
    if not text:
        narrations = [str(n or "") for n in body.get("narrations") or []] if isinstance(body.get("narrations"), list) else []
        names = [str(n) for n in body.get("names") or [] if n] if isinstance(body.get("names"), list) else []
        speaker = str(body["speaker"]) if body.get("speaker") else None
        text = service.sample_line(narrations, names, speaker) or str(body.get("sample") or "").strip()
        cast = {}
    if not text:
        return error_response("There is nothing to read.", 400, "NO_TEXT")
    if len(text) > service.HEAR_MAX_CHARS:
        return error_response("That is too long to read as a sample.", 400, "TOO_LONG")
    gone = service.missing_saved_voices({"cast": cast}, voice_id)
    if gone:
        return error_response("A saved voice is no longer available: " + ", ".join(gone) + ". Choose another voice.",
                              400, "SAVED_VOICE_GONE", details={"voices": gone})
    try:
        sound = service.hear(text, voice_id=voice_id, cast=cast, say_as=body.get("say_as"))
    except VoiceUnavailable as e:
        return error_response(str(e), 503, "NO_VOICE")
    except ValueError as e:
        return error_response(str(e), 400, "NO_TEXT")
    return Response(sound, mimetype="audio/wav")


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
        message = ("The banner cannot be drawn. Change it or take it off." if problems[0]["shot"] is None
                   else "Fix the marked shots first.")
        return error_response(message, 400, "PLAN_HAS_PROBLEMS", details={"problems": problems})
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
    return success_response(_service().progress(key) or {"stage": "", "code": None, "share": 0})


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


@varkvid_bp.route("/styles/<look>/sample", methods=["GET"])
def style_sample_route(look: str):
    """A small still of a title shot in one style, for the page's style menu."""
    image = _service().style_sample(look)
    if image is None:
        return error_response("No style by that name.", 404, "NOT_FOUND")
    response = Response(image, mimetype="image/jpeg")
    response.headers["Cache-Control"] = "private, max-age=3600"
    return response


@varkvid_bp.route("/runs/<run_id>/poster/<shape>", methods=["GET"])
def poster_route(run_id: str, shape: str):
    path = _service().poster(run_id, shape)
    if path is None:
        return error_response("No poster for that video.", 404, "NOT_FOUND")
    return send_file(path, conditional=True)


@varkvid_bp.route("/runs/<run_id>/sheet", methods=["GET"])
def sheet_route(run_id: str):
    """Every shot of a run on one numbered picture: the plan's shots, or frames of the finished video.

    ``kind`` plan or video (default: the video once ``shape`` is rendered), ``shape``
    wide or tall, ``format`` jpeg (default) or png (for terminals that draw only PNG).
    ``encoding=base64`` answers JSON ``{image_base64, format, kind, shape, bytes}``,
    for callers that read JSON only (the MCP server).
    """
    import base64
    import io

    from PIL import Image

    try:
        found = _service().sheet(run_id, request.args.get("shape"), request.args.get("kind"))
    except Exception as e:  # noqa: BLE001 - a sheet that cannot be drawn is reported, not a 500 page
        logger.warning("VarkVid sheet for %s failed: %s", run_id, e)
        return error_response(f"The sheet could not be drawn: {e}", 500, "NO_SHEET")
    if found is None:
        return error_response("No such run, or that shape has no video yet.", 404, "NOT_FOUND")
    path, kind, shape = found
    fmt = "png" if request.args.get("format") == "png" else "jpeg"
    if fmt == "png":
        buffer = io.BytesIO()
        Image.open(path).save(buffer, "PNG")
        data = buffer.getvalue()
    else:
        data = path.read_bytes()
    if request.args.get("encoding") == "base64":
        return success_response({"image_base64": base64.b64encode(data).decode("ascii"), "format": fmt,
                                 "kind": kind, "shape": shape, "bytes": len(data)})
    # The URL stays the same when the plan is edited, so the browser asks again each time.
    response = (send_file(path, mimetype="image/jpeg", conditional=True) if fmt == "jpeg"
                else Response(data, mimetype="image/png"))
    response.headers["Cache-Control"] = "no-cache"
    return response


@varkvid_bp.route("/tracks", methods=["POST"])
def tracks_route():
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return error_response("Choose an audio file.", 400, "NO_FILE")
    try:
        return success_response(_service().add_track(upload.filename, upload.save), status_code=201)
    except ValueError as e:
        return error_response(str(e), 400, "BAD_FILE")


@varkvid_bp.route("/packages", methods=["POST"])
def package_open_route():
    """Open a video package (multipart ``file``): its plan, or its brief when it only holds a prompt.

    ``keep=1`` keeps the plan as a run, for callers without the plan card; POST /runs/<id>/render renders it.
    """
    from backend.services.varkvid.package import PackageRefused
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return error_response("Choose a video package (.zip).", 400, "NO_FILE")
    service = _service()
    try:
        opened = (service.keep_package if request.form.get("keep") == "1" else service.open_package)(upload.stream)
    except PackageRefused as e:
        return error_response(str(e), 400, "BAD_PACKAGE")
    return success_response(opened, status_code=201)


def _send_package(write):
    """The package ``write`` makes, as a download; the file is gone once it is sent."""
    from backend.services.varkvid import package
    service = _service()
    with package.scratch(service.data_root() / "tmp") as folder:
        target = Path(folder) / "package.zip"
        name = write(target)
        # Unlinked with the folder while open; the bytes stay readable until the answer is sent.
        opened = open(target, "rb")
    return send_file(opened, mimetype="application/zip", as_attachment=True, download_name=name)


@varkvid_bp.route("/package", methods=["POST"])
def package_plan_route():
    """The plan on the card as a video package."""
    body = request.get_json(silent=True) or {}
    planned = body.get("plan")
    if not isinstance(planned, dict):
        return error_response("A plan is required.", 400, "NO_PLAN")
    try:
        return _send_package(lambda target: _service().write_package(
            planned, target, shapes=_shapes(body), voice_id=body.get("voice") or None, track=body.get("track") or None))
    except ValueError as e:
        return error_response(str(e), 400, "CANNOT_SAVE")


@varkvid_bp.route("/runs/<run_id>/package", methods=["GET"])
def package_run_route(run_id: str):
    """A run's plan, pictures, clips and own music as a video package."""
    try:
        return _send_package(lambda target: _service().write_run_package(run_id, target))
    except LookupError as e:
        return error_response(str(e), 404, "NOT_FOUND")
    except ValueError as e:
        return error_response(str(e), 400, "CANNOT_SAVE")


@varkvid_bp.route("/packages/schema", methods=["GET"])
def package_schema_route():
    from backend.services.varkvid import package
    return Response(json.dumps(package.schema(), indent=2), mimetype="application/schema+json")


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
