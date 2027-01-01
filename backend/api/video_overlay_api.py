"""Video text overlay API.

Thin Flask blueprint wrapping `backend.services.video_text_overlay.add_text_to_video`.
Takes a video Document by id, runs ffmpeg drawtext, registers the new file
as a separate Document so the user keeps the original. Auto-discovered by
backend.utils.blueprint_discovery.

POST /api/video-overlay/text
    body: {
      "document_id": <int>,                    # required, existing video Document
      "text": "<str>",                         # required
      "font_size": 48,                         # optional
      "font_color": "white" | "#rrggbb",       # optional
      "position": "bottom-center" | ...,       # optional, see _POSITION_EXPRESSIONS
      "border": true,                          # optional, outline for legibility
      "border_width": 2,                       # optional
      "border_color": "black",                 # optional
      "box_background": false,                 # optional, translucent backdrop
      "box_color": "black@0.5",                # optional
      "box_border_width": 10,                  # optional
    }
    returns: 201 with the new Document JSON, or 4xx/5xx with an error envelope.
"""
from __future__ import annotations

import logging
import uuid
from pathlib import Path

from flask import Blueprint, request, send_file

from backend.config import OUTPUT_DIR
from backend.models import Document as DBDocument, db
from backend.services.output_registration import register_file
from backend.services.video_text_overlay import MAX_TEXTS, VideoOverlayError, add_text_to_video, burn_texts, media_facts, resolve_font_path
from backend.utils.response_utils import error_response, success_response
from backend.celery_app import celery
from backend.celery_dispatch import TaskNotStarted, mark_progress_not_started

logger = logging.getLogger(__name__)

video_overlay_bp = Blueprint("video_overlay_api", __name__, url_prefix="/api/video-overlay")

def _overlay_dir() -> Path:
    """Where rendered overlays land: videos/text-overlay under the configured
    output folder, beside the editor renders, in its own subfolder so the
    files do not mingle with raw model outputs. Never the process's working
    directory, which is wherever the backend happened to be started."""
    from backend import config

    return Path(config.OUTPUT_DIR) / "videos" / "text-overlay"

# Conservative cap on user-supplied text length — drawtext can technically
# render huge strings but the UX collapses well before that and a 10k-char
# value is almost certainly an injection attempt or a paste accident.
_MAX_TEXT_LEN = 500

# Same shape as the service's _POSITION_EXPRESSIONS; kept here for input
# validation so a typo gets a 400 instead of a silent fallback. Keep these
# two lists in sync.
_VALID_POSITIONS = {
    "top-left", "top-center", "top-right",
    "middle-left", "center", "middle-right",
    "bottom-left", "bottom-center", "bottom-right",
}


def _parse_int(value, default, field):
    """Try to parse; on ValueError return a 400-shaped tuple, otherwise the int."""
    if value is None:
        return default, None
    try:
        return int(value), None
    except (TypeError, ValueError):
        return None, error_response(f"{field} must be an integer", 400, "INVALID_FIELD")

def _parse_float(value, default, field):
    """Try to parse; on ValueError return a 400-shaped tuple, otherwise the float."""
    if value is None:
        return default, None
    try:
        return float(value), None
    except (TypeError, ValueError):
        return None, error_response(f"{field} must be a number", 400, "INVALID_FIELD")

def _resolve_video_path(doc: DBDocument) -> Path | None:
    """Resolve a video Document to its on-disk bytes.

    Delegates to backend.services.document_path_resolver which handles the
    divergent paths that legacy generators produced (paths under UPLOAD_DIR,
    paths under plugins/comfyui/ComfyUI/output/, paths that disagree with
    Document.filename, etc.). Phase 1 of the Video Editor plan
    (plans/2026-04-29-video-editor.md §4) established this resolver as the
    bridge for rows predating the filename-structure invariant.
    """
    from backend.services.document_path_resolver import resolve_document_path
    return resolve_document_path(doc)


# Thumbnail URL builders — kept here so the frontend doesn't have to know
# which endpoint serves which media kind. If we ever swap the thumbnail
# routing (caching CDN, signed URLs, etc.) this is the only place to change.
def _video_thumb_url(doc: DBDocument) -> str:
    # ?document_id= form routes through resolve_document_path on the backend,
    # so comfyui-output videos thumbnail correctly even though they live
    # outside data/uploads/.
    return f"/api/files/thumbnail?document_id={doc.id}"


def _image_thumb_url(doc: DBDocument) -> str:
    # Images are small enough that the original IS the thumbnail; the
    # frontend can size it down with CSS. No need for a separate cache.
    return f"/api/files/document/{doc.id}/download"


def _decorate_with_thumbnail(doc: DBDocument, kind: str) -> dict:
    row = doc.to_dict()
    if kind == "video":
        row["thumbnail_url"] = _video_thumb_url(doc)
    elif kind == "image":
        row["thumbnail_url"] = _image_thumb_url(doc)
    else:
        # Audio: no visual thumb. Frontend renders the kind-specific icon.
        row["thumbnail_url"] = None
    return row


_LIBRARY_KINDS = {
    "video": (".mp4", ".webm", ".mov", ".mkv", ".avi"),
    "audio": (".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".opus"),
    "image": (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tiff"),
}


def _library_page(kind: str, key: str, default_limit: int):
    """One page of the library's files of a kind, newest first.

    ``limit`` (at most 500) and ``offset`` page through all of them; ``q`` keeps
    the files whose name contains it. ``total`` counts every match, so the page
    knows whether there is more to fetch.
    """
    limit, err = _parse_int(request.args.get("limit"), default_limit, "limit")
    if err:
        return err
    offset, err = _parse_int(request.args.get("offset"), 0, "offset")
    if err:
        return err
    limit, offset = max(1, min(limit, 500)), max(0, offset)
    query = DBDocument.query.filter(
        db.or_(*[DBDocument.filename.ilike(f"%{ext}") for ext in _LIBRARY_KINDS[kind]])
    )
    words = (request.args.get("q") or "").strip()
    if words:
        escaped = words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.filter(DBDocument.filename.ilike(f"%{escaped}%", escape="\\"))
    total = query.count()
    rows = (
        query.options(db.joinedload(DBDocument.folder))
        .order_by(DBDocument.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return success_response({
        key: [_decorate_with_thumbnail(d, kind) for d in rows],
        "total": total,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    })


@video_overlay_bp.route("/videos", methods=["GET"])
def list_videos():
    """The library's videos, a page at a time (see _library_page)."""
    return _library_page("video", "videos", 100)


@video_overlay_bp.route("/facts", methods=["GET"])
def video_facts():
    """What the timeline needs to know of library files ``ids`` (1,2,3): {"files": {id: {seconds, width,
    height, fps, audio}}}, sizes as shown (a phone video upright). A file that cannot be read has ``error``."""
    ids = [int(x) for x in (request.args.get("ids") or "").split(",") if x.strip().isdigit()][:200]
    found = {}
    for doc_id in dict.fromkeys(ids):
        doc = db.session.get(DBDocument, doc_id)
        path = _resolve_video_path(doc) if doc is not None else None
        if path is None:
            found[doc_id] = {"error": "missing"}
            continue
        try:
            found[doc_id] = media_facts(path)
        except VideoOverlayError as e:
            found[doc_id] = {"error": str(e)}
    return success_response({"files": found})


@video_overlay_bp.route("/audio-library", methods=["GET"])
def list_audio_library():
    """The library's songs and sounds, a page at a time."""
    return _library_page("audio", "audio", 200)


@video_overlay_bp.route("/image-library", methods=["GET"])
def list_image_library():
    """The library's pictures, a page at a time."""
    return _library_page("image", "images", 200)


@video_overlay_bp.route("/render-timeline", methods=["POST"])
def render_timeline_endpoint():
    """Render a Video Editor timeline to a final mp4.

    Body shape (TimelineState — see frontend/src/pages/VideoEditorPage.jsx):
      {
        video_document_id: int,
        video_trim_start: float | null,
        video_trim_end: float | null,
        text_elements: [{text, fontSize, fontColor, x, y, rotation,
                          startSeconds, endSeconds}, ...],
        audio_document_id: int | null,
        audio_volume: float,
      }

    Returns the new Document on success. JobOperationGate integration and
    Celery routing for long renders are wired in Phase 8.
    """
    payload = request.get_json(silent=True) or {}
    
    audio_volume, err = _parse_float(payload.get("audio_volume"), 1.0, "audio_volume")
    if err:
        return err

    video_doc_id = payload.get("video_document_id")
    if not isinstance(video_doc_id, int):
        return error_response("video_document_id (int) is required", 400, "MISSING_FIELDS")

    video_doc = db.session.get(DBDocument, video_doc_id)
    if video_doc is None:
        return error_response("Video document not found", 404, "DOCUMENT_NOT_FOUND")
    video_path = _resolve_video_path(video_doc)
    if video_path is None:
        return error_response(f"Video file not on disk: {video_doc.path}", 404, "FILE_NOT_FOUND")

    # Audio is optional; resolve if present.
    audio_path = None
    audio_doc_id = payload.get("audio_document_id")
    if isinstance(audio_doc_id, int):
        audio_doc = db.session.get(DBDocument, audio_doc_id)
        if audio_doc is None:
            return error_response("Audio document not found", 404, "AUDIO_NOT_FOUND")
        audio_path = _resolve_video_path(audio_doc)  # same resolver works for any media kind
        if audio_path is None:
            return error_response(f"Audio file not on disk: {audio_doc.path}", 404, "AUDIO_NOT_ON_DISK")

    text_elements = payload.get("text_elements") or []
    if not isinstance(text_elements, list):
        return error_response("text_elements must be an array", 400, "INVALID_TEXT_ELEMENTS")

    # Render backend selector. "ffmpeg" (default) uses the single-pass ffmpeg
    # filter_complex path; "mlt" delegates to the video_editor plugin (Shotcut/MLT).
    # The plugin produces both a .mlt project (openable in Shotcut for refinement)
    # and the final .mp4.
    backend_choice = (payload.get("backend") or "ffmpeg").lower()
    if backend_choice not in ("ffmpeg", "mlt"):
        return error_response(
            f"backend must be 'ffmpeg' or 'mlt', got {backend_choice!r}",
            400,
            "INVALID_BACKEND",
        )

    # Source-named output via the resolver (Phase 3 of filename plan): pick
    # a unique UUID suffix to avoid collisions under concurrent renders.
    editor_renders_dir = Path(OUTPUT_DIR) / "videos" / "editor-renders"
    editor_renders_dir.mkdir(parents=True, exist_ok=True)
    source_stem = Path(video_doc.filename).stem
    output_path = (editor_renders_dir / f"{source_stem}_{uuid.uuid4().hex[:8]}.mp4").resolve()

    from backend.utils.unified_progress_system import get_unified_progress, ProcessType
    progress_system = get_unified_progress()
    job_id = progress_system.create_process(
        ProcessType.VIDEO_RENDER,
        f"Render ({backend_choice}): {source_stem}",
    )

    task_name = (
        "video_render_tasks.mlt_render_timeline_task"
        if backend_choice == "mlt"
        else "video_render_tasks.render_timeline_task"
    )
    try:
        celery.send_task(
            task_name,
            args=(payload, str(output_path), job_id),
        )
    except TaskNotStarted as e:
        mark_progress_not_started(job_id, e)
        return error_response(str(e), 503, e.code)

    return success_response(
        data={"job_id": job_id, "status": "pending"},
        message="Render dispatched",
        status_code=202,
    )

@video_overlay_bp.route("/render-status/<job_id>", methods=["GET"])
def render_status(job_id):
    """Polled by the frontend after dispatch; mirrors progress_system state."""
    from backend.utils.unified_progress_system import get_unified_progress
    progress_system = get_unified_progress()
    proc = progress_system.get_process(job_id)
    if proc is None:
        return error_response("Job not found", 404, "JOB_NOT_FOUND")
    return success_response({
        "job_id": job_id,
        "status": proc.status.value if hasattr(proc.status, "value") else proc.status,
        "progress": proc.progress,
        "message": proc.message,
        "document_id": (proc.additional_data or {}).get("document_id"),
    })


@video_overlay_bp.route("/font", methods=["GET"])
def overlay_font():
    """The font the texts are drawn with, so the page can show them as they will come out."""
    try:
        return send_file(resolve_font_path(), max_age=3600)
    except VideoOverlayError as e:
        return error_response(str(e), 404, "NO_FONT")


def _overlay_placed_texts(payload: dict):
    """``text_elements`` drawn onto the video ``document_id``; answers the new library file."""
    document_id, elements = payload.get("document_id"), payload.get("text_elements")
    if not isinstance(document_id, int):
        return error_response("document_id (int) is required", 400, "MISSING_FIELDS")
    if not isinstance(elements, list) or not all(isinstance(el, dict) for el in elements):
        return error_response("text_elements must be a list of texts", 400, "INVALID_TEXT_ELEMENTS")
    elements = [el for el in elements if str(el.get("text") or "").strip()]
    if not elements:
        return error_response("text is required and cannot be empty", 400, "MISSING_FIELDS")
    if len(elements) > MAX_TEXTS or any(len(str(el["text"])) > _MAX_TEXT_LEN for el in elements):
        return error_response(f"At most {MAX_TEXTS} texts of {_MAX_TEXT_LEN} characters each", 400, "TEXT_TOO_LONG")
    doc = db.session.get(DBDocument, document_id)
    if not doc:
        return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")
    input_path = _resolve_video_path(doc)
    if input_path is None:
        return error_response(f"Document file not on disk: {doc.path}", 404, "FILE_NOT_FOUND")
    stem = Path(doc.filename).stem
    output_path = (_overlay_dir() / f"{stem}_{uuid.uuid4().hex[:8]}.mp4").resolve()
    try:
        burn_texts(input_path, output_path, elements)
    except VideoOverlayError as e:
        logger.warning("placed texts failed: %s", e)
        return error_response(str(e), 500, "OVERLAY_FAILED")
    name = Path(str(payload.get("name") or "")).name.strip() or f"{stem}-text"
    new_doc = register_file(
        physical_path=str(output_path), folder_name="Videos", subfolder_name="Text Overlay",
        filename=name if name.lower().endswith(".mp4") else f"{name}.mp4", file_type=".mp4",
        file_metadata={"source_document_id": doc.id, "source_filename": doc.filename, "text_element_count": len(elements)},
    )
    if new_doc is None:
        return error_response("The text was drawn, but the video could not be added to the library.", 500, "REGISTRATION_ERROR")
    return success_response(data=new_doc.to_dict(), message="Text overlay rendered", status_code=201)


@video_overlay_bp.route("/text", methods=["POST"])
def overlay_text():
    """Draw text onto a copy of an existing video and register the result.

    One text at a named position ({document_id, text, position, font_size,
    ...}), or ``text_elements``: the texts of a Video Editor cut, each where it
    was placed (video_text_overlay.burn_texts), with ``name`` for the result.
    """
    payload = request.get_json(silent=True) or {}
    if "text_elements" in payload:
        return _overlay_placed_texts(payload)

    document_id = payload.get("document_id")
    text = (payload.get("text") or "").strip()

    if not isinstance(document_id, int):
        return error_response(
            "document_id (int) is required",
            status_code=400,
            error_code="MISSING_FIELDS",
        )
    if not text:
        return error_response("text is required and cannot be empty", 400, "MISSING_FIELDS")
    if len(text) > _MAX_TEXT_LEN:
        return error_response(
            f"text exceeds {_MAX_TEXT_LEN} characters",
            400,
            "TEXT_TOO_LONG",
        )

    position = payload.get("position", "bottom-center")
    if position not in _VALID_POSITIONS:
        return error_response(
            f"position must be one of {sorted(_VALID_POSITIONS)}",
            400,
            "INVALID_POSITION",
        )

    doc = db.session.get(DBDocument, document_id)
    if not doc:
        return error_response("Document not found", 404, "DOCUMENT_NOT_FOUND")

    input_path = _resolve_video_path(doc)
    if input_path is None:
        return error_response(
            f"Document file not on disk: {doc.path}",
            404,
            "FILE_NOT_FOUND",
        )

    # Reuse the input's extension; the encoder we picked produces .mp4 anyway,
    # but if a user has, say, a .mov stored we still want the convention to be
    # right. The actual container ffmpeg writes is determined by libx264 +
    # the path — sticking with .mp4 keeps things broadly compatible.
    # Source-named with sequential suffix per the filename plan. Pattern:
    # "<source_basename>_001.mp4", "_002.mp4" on subsequent renders of the
    # same source. Bumps until it finds a free slot in the overlay folder.
    overlay_dir = _overlay_dir()
    overlay_dir.mkdir(parents=True, exist_ok=True)
    source_stem = Path(doc.filename).stem
    n = 1
    while True:
        candidate = overlay_dir / f"{source_stem}_{n:03d}.mp4"
        if not candidate.exists():
            output_path = candidate.resolve()
            break
        n += 1
        if n > 999:
            # Absurdity guard — shouldn't happen in practice
            output_path = (overlay_dir / f"{source_stem}_{uuid.uuid4().hex[:8]}.mp4").resolve()
            break

    try:
        add_text_to_video(
            input_path=input_path,
            output_path=output_path,
            text=text,
            font_size=int(payload.get("font_size", 48)),
            font_color=payload.get("font_color", "white"),
            position=position,
            border=bool(payload.get("border", True)),
            border_width=int(payload.get("border_width", 2)),
            border_color=payload.get("border_color", "black"),
            box_background=bool(payload.get("box_background", False)),
            box_color=payload.get("box_color", "black@0.5"),
            box_border_width=int(payload.get("box_border_width", 10)),
        )
    except VideoOverlayError as e:
        logger.warning("video text overlay failed: %s", e)
        return error_response(str(e), 500, "OVERLAY_FAILED")
    except Exception as e:
        logger.exception("video text overlay unexpected failure")
        return error_response(f"{type(e).__name__}: {e}", 500, "OVERLAY_FAILED")

    # Register the new file as a separate Document. file_metadata records the
    # source so the UI can show "made from <original>" and the user can find
    # the original later if needed.
    new_doc = register_file(
        physical_path=str(output_path),
        folder_name="Videos",
        subfolder_name="Text Overlay",
        filename=f"{Path(doc.filename).stem}-text.mp4",
        file_type=".mp4",
        file_metadata={
            "source_document_id": doc.id,
            "source_filename": doc.filename,
            "overlay_text": text,
            "position": position,
            "font_size": int(payload.get("font_size", 48)),
            "font_color": payload.get("font_color", "white"),
        },
    )

    if new_doc is None:
        return error_response(
            "Overlay rendered but Document registration failed; check logs",
            500,
            "REGISTRATION_ERROR",
        )

    return success_response(
        data=new_doc.to_dict(),
        message="Text overlay rendered",
        status_code=201,
    )
