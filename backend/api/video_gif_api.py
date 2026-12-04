"""Video to GIF API.

Takes a video Document by id, writes an animated GIF of a stretch of it with
ffmpeg (backend.services.video_to_gif) and registers the GIF as a new
Document beside the other video tools' output. The source is never changed.
Auto-discovered by backend.utils.blueprint_discovery.

GET  /api/video-gif/limits
    returns the option ranges and defaults (GIF_LIMITS).

POST /api/video-gif/convert
    body: {
      "document_id": <int>,      # required, an existing video Document
      "start": 0,                # optional, seconds into the video
      "duration": 10,            # optional, seconds; or give "end" instead
      "end": null,               # optional, seconds; used when duration is absent
      "fps": 12,                 # optional
      "width": 480,              # optional, pixels; height follows the aspect
      "loop": true,              # optional, false plays once
    }
    returns: 201 with the new Document JSON plus a "gif" block (size, frames,
    width, height), or 4xx/5xx with an error envelope.

The conversion runs inside the request, as the text overlay does: the limits
keep the worst case to a few seconds of CPU (see GifLimits).
"""
from __future__ import annotations

import logging
import uuid
from pathlib import Path

from flask import Blueprint, request

from backend.models import Document as DBDocument, db
from backend.services.output_registration import register_file
from backend.services.video_to_gif import (
    GifRequestError,
    VideoToGifError,
    convert_video_to_gif,
    limits_dict,
    plan_gif,
    probe_video,
)
from backend.utils.response_utils import error_response, success_response

logger = logging.getLogger(__name__)

video_gif_bp = Blueprint("video_gif_api", __name__, url_prefix="/api/video-gif")

_VIDEO_EXTENSIONS = (".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v")


def _gif_dir() -> Path:
    """videos/gif under the configured output folder, beside the text overlays."""
    from backend import config

    return Path(config.OUTPUT_DIR) / "videos" / "gif"


def _next_output_path(source_stem: str) -> Path:
    """<source>_001.gif, _002.gif, ... in the GIF folder, first free slot."""
    out_dir = _gif_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    for n in range(1, 1000):
        candidate = out_dir / f"{source_stem}_{n:03d}.gif"
        if not candidate.exists():
            return candidate.resolve()
    return (out_dir / f"{source_stem}_{uuid.uuid4().hex[:8]}.gif").resolve()


@video_gif_bp.route("/limits", methods=["GET"])
def gif_limits():
    return success_response(limits_dict())


@video_gif_bp.route("/convert", methods=["POST"])
def convert():
    payload = request.get_json(silent=True) or {}

    document_id = payload.get("document_id")
    if not isinstance(document_id, int) or isinstance(document_id, bool):
        return error_response("document_id (int) is required", 400, "MISSING_FIELDS")

    doc = db.session.get(DBDocument, document_id)
    if doc is None:
        return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")
    if not (doc.filename or "").lower().endswith(_VIDEO_EXTENSIONS):
        return error_response("That file is not a video", 400, "NOT_A_VIDEO")

    # The resolver only returns files inside the uploads and output folders,
    # so a crafted Document.path cannot point ffmpeg elsewhere.
    from backend.services.document_path_resolver import resolve_document_path

    input_path = resolve_document_path(doc)
    if input_path is None:
        return error_response("Video file not on disk", 404, "FILE_NOT_FOUND")

    try:
        source_duration, source_width, source_height = probe_video(input_path)
        plan = plan_gif(
            source_duration,
            source_width,
            source_height,
            start_s=payload.get("start"),
            duration_s=payload.get("duration"),
            end_s=payload.get("end"),
            fps=payload.get("fps"),
            width=payload.get("width"),
            loop=payload.get("loop", True) is not False,
        )
    except GifRequestError as e:
        return error_response(str(e), 400, "INVALID_FIELD")
    except VideoToGifError as e:
        return error_response(str(e), 422, "UNREADABLE_VIDEO")

    source_stem = Path(doc.filename).stem
    output_path = _next_output_path(source_stem)
    try:
        convert_video_to_gif(input_path, output_path, plan)
    except VideoToGifError as e:
        logger.warning("video to GIF failed: %s", e)
        return error_response(str(e), 500, "GIF_FAILED")
    except Exception as e:  # noqa: BLE001 — reported to the caller, logged with trace
        logger.exception("video to GIF unexpected failure")
        return error_response(f"{type(e).__name__}: {e}", 500, "GIF_FAILED")

    gif_info = {
        "size_bytes": output_path.stat().st_size,
        "frames": plan.frames,
        "width": plan.width,
        "height": plan.height,
        "fps": plan.fps,
        "start": plan.start_s,
        "duration": plan.duration_s,
        "loop": plan.loop,
    }
    new_doc = register_file(
        physical_path=str(output_path),
        folder_name="Videos",
        subfolder_name="GIF",
        filename=output_path.name,
        file_type=".gif",
        file_metadata={
            "source_document_id": doc.id,
            "source_filename": doc.filename,
            "tool": "video_to_gif",
            **gif_info,
        },
    )
    if new_doc is None:
        return error_response(
            "GIF written but Document registration failed; check logs",
            500,
            "REGISTRATION_ERROR",
        )

    return success_response(
        data={**new_doc.to_dict(), "gif": gif_info},
        message="GIF created",
        status_code=201,
    )
