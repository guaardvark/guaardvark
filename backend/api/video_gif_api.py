"""Video to GIF API.

Takes a video Document by id, writes an animated GIF of a stretch of it with
ffmpeg (backend.services.video_to_gif) and registers the GIF as a new
Document beside the other video tools' output. The source is never changed.
Auto-discovered by backend.utils.blueprint_discovery.

GET  /api/video-gif/limits
    returns the option ranges and fallbacks (GIF_LIMITS) and the aspect choices.

GET  /api/video-gif/probe?document_id=N   (or ?file=<library file name>)
    optional: aspect, start, duration, fps, width (kept as given)
    returns the source facts (duration, width, height, fps, aspect), the
    settings suggested for it (video_to_gif.suggest_gif, with the measured
    bytes per pixel per frame for a live size estimate), and every aspect
    choice with its crop and size choices.

POST /api/video-gif/convert
    body: {
      "document_id": <int>,      # an existing video Document, or
      "file": "<name>",          # a library video by file name
      "start": 0,                # optional, seconds into the video
      "duration": 10,            # optional, seconds; or give "end" instead
      "end": null,               # optional, seconds; used when duration is absent
      "fps": 12,                 # optional
      "width": 480,              # optional, pixels; height follows the aspect
      "aspect": "original",      # optional: original, 1:1, 4:5, 9:16, 16:9 (center crop)
      "loop": true,              # optional, false plays once
    }
    Options left out take the suggestion for this source.
    returns: 201 with the new Document JSON plus a "gif" block (size, frames,
    width, height, ...), or 4xx/5xx with an error envelope.

The conversion runs inside the request, as the text overlay does: the limits
keep the worst case to a few seconds of CPU (see GifLimits).
"""
from __future__ import annotations

import logging
from pathlib import Path

from flask import Blueprint, request

from backend.models import Document as DBDocument, db
from backend.services.video_to_gif import (
    GifRequestError,
    VideoToGifError,
    aspect_choices,
    is_video_name,
    limits_dict,
    make_gif,
    pick_video_document,
    probe_source,
    suggest_gif,
)
from backend.utils.response_utils import error_response, success_response

logger = logging.getLogger(__name__)

video_gif_bp = Blueprint("video_gif_api", __name__, url_prefix="/api/video-gif")


def _source(args):
    """(Document, path, None) for the video ``args`` names, or (None, None, error response)."""
    document_id = args.get("document_id")
    if isinstance(document_id, str) and document_id.strip().isdigit():
        document_id = int(document_id)
    name = str(args.get("file") or "").strip()
    if document_id in (None, "") and name:
        found, why = pick_video_document(name)
        if found is None:
            status, code = (409, "AMBIGUOUS_FILE") if why.startswith("Several") else (404, "DOCUMENT_NOT_FOUND")
            return None, None, error_response(why, status, code)
        document_id = found.id
    if not isinstance(document_id, int) or isinstance(document_id, bool):
        return None, None, error_response("document_id (int) or file is required", 400, "MISSING_FIELDS")

    doc = db.session.get(DBDocument, document_id)
    if doc is None:
        return None, None, error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")
    if not is_video_name(doc.filename):
        return None, None, error_response("That file is not a video", 400, "NOT_A_VIDEO")

    # The resolver only returns files inside the uploads and output folders,
    # so a crafted Document.path cannot point ffmpeg elsewhere.
    from backend.services.document_path_resolver import resolve_document_path

    input_path = resolve_document_path(doc)
    if input_path is None:
        return None, None, error_response("Video file not on disk", 404, "FILE_NOT_FOUND")
    return doc, Path(input_path), None


@video_gif_bp.route("/limits", methods=["GET"])
def gif_limits():
    return success_response(limits_dict())


@video_gif_bp.route("/probe", methods=["GET"])
def probe():
    doc, input_path, problem = _source(request.args)
    if problem is not None:
        return problem
    try:
        facts = probe_source(input_path)
        suggestion = suggest_gif(
            facts, input_path,
            start=request.args.get("start"),
            duration=request.args.get("duration"),
            fps=request.args.get("fps"),
            width=request.args.get("width"),
            aspect=request.args.get("aspect"),
        )
    except GifRequestError as e:
        return error_response(str(e), 400, "INVALID_FIELD")
    except VideoToGifError as e:
        return error_response(str(e), 422, "UNREADABLE_VIDEO")
    return success_response({
        "document_id": doc.id,
        "filename": doc.filename,
        "source": facts.to_dict(),
        "suggestion": suggestion,
        "aspects": aspect_choices(facts.width, facts.height),
        "limits": limits_dict(),
    })


@video_gif_bp.route("/convert", methods=["POST"])
def convert():
    payload = request.get_json(silent=True) or {}
    doc, input_path, problem = _source(payload)
    if problem is not None:
        return problem

    try:
        made = make_gif(
            input_path,
            source_name=doc.filename,
            source_document_id=doc.id,
            start=payload.get("start"),
            duration=payload.get("duration"),
            end=payload.get("end"),
            fps=payload.get("fps"),
            width=payload.get("width"),
            aspect=payload.get("aspect"),
            loop=payload.get("loop", True) is not False,
        )
    except GifRequestError as e:
        return error_response(str(e), 400, "INVALID_FIELD")
    except VideoToGifError as e:
        logger.warning("video to GIF failed: %s", e)
        return error_response(str(e), 500, "GIF_FAILED")
    except Exception as e:  # noqa: BLE001 — reported to the caller, logged with trace
        logger.exception("video to GIF unexpected failure")
        return error_response(f"{type(e).__name__}: {e}", 500, "GIF_FAILED")

    return success_response(
        data={**made["document"].to_dict(), "gif": made["gif"]},
        message="GIF created",
        status_code=201,
    )
