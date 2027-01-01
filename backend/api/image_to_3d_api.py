"""Image-to-3D page: one picture in, a textured 3D model (.glb) out.

The page uploads or picks a picture (the Image Edit page's upload contract),
starts a run as a tool job (the generate_3d_model tool, as chat and MCP call
it) and lists past results from their sidecar files.
"""

from __future__ import annotations

import logging

from flask import Blueprint, current_app, request

from backend.utils.response_utils import error_response, success_response

logger = logging.getLogger(__name__)

image_to_3d_bp = Blueprint("image_to_3d", __name__, url_prefix="/api/image-to-3d")

TOOL_NAME = "generate_3d_model"
PACK_ID = "trellis2-int8"
MOVES_TOOL = "add_3d_moves"
MOVES_PACK_ID = "figure-skeleton"


def _pack_rows():
    from backend.services.image_editing_packs import pack_rows
    return {row["id"]: row for row in pack_rows()}


_PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")


def _library_picture(document_id):
    """The disk path of a Media Library picture, resolved on the server, or None."""
    from backend.models import Document, db
    from backend.services.document_path_resolver import resolve_document_path
    try:
        doc = db.session.get(Document, int(document_id))
    except (TypeError, ValueError):
        return None
    path = resolve_document_path(doc) if doc is not None else None
    if path is None or path.suffix.lower() not in _PICTURE_SUFFIXES or not path.is_file():
        return None
    return str(path)


@image_to_3d_bp.route("/capabilities", methods=["GET"])
def capabilities():
    """Whether a model can be made now, and what to install or start if not.
    Reads local state only; nothing here contacts the network."""
    from backend.services import image_to_3d_data as d
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    from backend.services.image_editing_packs import missing_message
    try:
        rows = _pack_rows()
    except Exception as e:  # noqa: BLE001 - the page still renders its install card
        logger.warning("image-to-3D pack rows failed: %s", e)
        rows = {}
    row, moves_row = rows.get(PACK_ID), rows.get(MOVES_PACK_ID)
    installed = bool(row and row.get("installed"))
    comfyui_up = ComfyUIImageGenerator()._available()
    comfyui_missing = None
    if not installed:
        reason = missing_message(TOOL_NAME)
    elif not comfyui_up:
        from backend.api.image_edit_api import _comfyui_missing
        # Not installed is not the same step as stopped: name the Install, not a start.
        comfyui_missing = _comfyui_missing()
        reason = ((comfyui_missing or {}).get("message")
                  or "ComfyUI is not running. Start it from Plugins, then try again.")
    else:
        reason = None
    if row and row.get("commercial_blocked"):
        reason = row.get("commercial_block_reason") or reason
    return success_response(data={
        "available": installed and comfyui_up and not (row or {}).get("commercial_blocked"),
        "installed": installed,
        "comfyui_up": comfyui_up,
        # ComfyUI is not installed: the page keeps Make pressable and answers the press with the install.
        "comfyui_missing": ({"code": comfyui_missing["code"], "installable": bool(comfyui_missing.get("installable"))}
                            if comfyui_missing else None),
        "reason": reason,
        "install": row,
        "notices": (row or {}).get("notices") or [],
        "measured": {"seconds": list(d.MEASURED["seconds"]),
                     "vram_mib": list(d.MEASURED["comfyui_peak_mib"]), "card": d.MEASURED["card"]},
        "frame": d.GLB_FRAME,
        # Moves for a finished figure: their own small model, installed on its own.
        "moves": {"installed": bool(moves_row and moves_row.get("installed")), "install": moves_row},
    })


@image_to_3d_bp.route("/uploads", methods=["POST"])
def upload():
    """Store one picture for the page; the Image Edit page's contract."""
    from backend.api import image_edit_api
    return image_edit_api.upload()


@image_to_3d_bp.route("/run", methods=["POST"])
def run():
    """Start one model as a tool job. Body: ``{image: <served url>}`` or
    ``{cast: {subject_id, sample_id}}``, and an optional ``seed``."""
    body = request.get_json(silent=True) or {}
    params = {}
    seed = body.get("seed")
    if seed not in (None, ""):
        try:
            params["seed"] = int(seed)
        except (TypeError, ValueError):
            return error_response("The seed must be a whole number.", 400)
    cast = body.get("cast")
    if isinstance(cast, dict) and (cast.get("subject_id") or cast.get("sample_id")):
        from backend.services.image_to_3d import CastSampleRefused, resolve_cast_sample
        try:
            subject_id, sample_id = int(cast.get("subject_id")), int(cast.get("sample_id"))
            resolve_cast_sample(subject_id, sample_id)
        except CastSampleRefused as e:
            return error_response(str(e), 400)
        except (TypeError, ValueError):
            return error_response("Name the Cast member and sample by their ids.", 400)
        params.update(cast_subject_id=subject_id, cast_sample_id=sample_id)
    elif body.get("document_id") not in (None, ""):
        source = _library_picture(body.get("document_id"))
        if not source:
            return error_response("That Media Library picture is no longer on this machine.", 400)
        params["image"] = source
    else:
        from backend.api.image_edit_api import _resolve
        source = _resolve(body.get("image"))
        if not source:
            return error_response("Add a picture first.", 400)
        params["image"] = source

    registry = getattr(current_app, "tool_registry", None)
    if registry is None:
        from backend.tools import initialize_all_tools
        registry = initialize_all_tools()
    if registry is None or not registry.get_tool(TOOL_NAME):
        return error_response(f"The {TOOL_NAME} tool is not available on this install.", 503)
    # The model is made on ComfyUI, and the pack's files can be here before ComfyUI is.
    from backend.api.image_edit_api import _comfyui_missing
    missing = _comfyui_missing()
    if missing:
        return error_response(missing["message"], 409, missing["code"])

    from backend.services import tool_jobs
    from backend.services.tool_confirmation import trusted_caller

    def _run():
        # The person pressed the button on this page; that is the approval.
        with trusted_caller("rest:image_to_3d"):
            return registry.execute_tool(TOOL_NAME, **params)

    try:
        snapshot = tool_jobs.submit(TOOL_NAME, _run, for_mcp=False, title="3D model")
    except tool_jobs.ToolJobsBusy as e:
        return error_response(str(e), 429)
    logger.info("Image-to-3D page: started %s", snapshot["job_id"])
    return success_response(data=snapshot, message="Started", status_code=202)


@image_to_3d_bp.route("/models", methods=["GET"])
def models():
    """Past results, newest first; ``?subject_id=`` for one Cast member's."""
    from backend.services.image_to_3d import list_results
    subject_id = request.args.get("subject_id")
    try:
        subject = int(subject_id) if subject_id not in (None, "") else None
    except ValueError:
        return error_response("subject_id must be a number.", 400)
    return success_response(data={"models": list_results(subject)})


@image_to_3d_bp.route("/models/<stem>", methods=["GET"])
def model(stem):
    from backend.services.image_to_3d import get_result
    record = get_result(stem)
    if record is None:
        return error_response("No such 3D model.", 404)
    return success_response(data=record)


@image_to_3d_bp.route("/models/<stem>/moves", methods=["POST"])
def add_moves(stem):
    """Give one figure a skeleton and the shipped moves, as a tool job. Body
    (optional): ``install`` true to have the job download the skeleton model
    first when it is missing (the job's ``stage`` is then "installing").
    Without it a missing model is 409 MODEL_NOT_INSTALLED, with ``install``
    the pack it needs."""
    from backend.services.image_editing_packs import missing_message, require_pack_network
    from backend.services.image_to_3d import get_result
    if get_result(stem) is None:
        return error_response("No such 3D model.", 404)
    row = _pack_rows().get(MOVES_PACK_ID) or {}
    if row.get("commercial_blocked"):
        return error_response(row.get("commercial_block_reason"), 409, "LICENSE_NOT_COMMERCIAL")
    missing = None if row.get("installed") else MOVES_PACK_ID
    if missing:
        if (request.get_json(silent=True) or {}).get("install") is not True:
            return error_response(missing_message(MOVES_TOOL), 409, "MODEL_NOT_INSTALLED", details={"install": row})
        # Refused here, not minutes into the job: a download Network Access does not allow.
        require_pack_network(missing)

    from backend.services import tool_jobs
    from backend.tools.image_tools import run_add_moves
    try:
        snapshot = tool_jobs.submit(MOVES_TOOL, lambda: run_add_moves(stem, install=missing), for_mcp=False)
    except tool_jobs.ToolJobsBusy as e:
        return error_response(str(e), 429)
    logger.info("Image-to-3D page: started %s for %s", snapshot["job_id"], stem)
    return success_response(data=snapshot, message="Started", status_code=202)


@image_to_3d_bp.route("/models/<stem>", methods=["DELETE"])
def delete_model(stem):
    """Remove one result the person made (its GLBs, previews and sidecar)."""
    from backend.services.image_to_3d import delete_result, valid_stem
    if not valid_stem(stem):
        return error_response("No such 3D model.", 404)
    removed = delete_result(stem)
    if not removed:
        return error_response("No such 3D model.", 404)
    return success_response(data={"removed": removed}, message="Deleted")
