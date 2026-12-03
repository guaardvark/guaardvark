"""Library folders: the folders Guaardvark may read where they are.

Adding one is the person's consent to read it and everything under it; chat's
find_files, search_files and read_file then work inside it without asking.
"""
import logging

from flask import Blueprint, request

from backend.services import library_service
from backend.utils.response_utils import error_response, success_response

library_bp = Blueprint("library_api", __name__, url_prefix="/api/library")
logger = logging.getLogger(__name__)


@library_bp.route("/folders", methods=["GET"])
def list_folders():
    try:
        library_service.refresh_stale()
        return success_response({"folders": library_service.list_folders()})
    except Exception as e:
        logger.error("Could not list library folders: %s", e)
        return error_response("Could not list library folders", status_code=500)


@library_bp.route("/folders", methods=["POST"])
def add_folder():
    data = request.get_json(silent=True) or {}
    try:
        folder = library_service.add_folder(data.get("path") or "", data.get("label") or "")
        return success_response({"folder": folder})
    except ValueError as e:
        return error_response(str(e), status_code=400)
    except Exception as e:
        logger.error("Could not add library folder: %s", e)
        return error_response("Could not add the folder", status_code=500)


@library_bp.route("/folders/<int:folder_id>", methods=["PATCH"])
def update_folder(folder_id):
    data = request.get_json(silent=True) or {}
    try:
        library_service.update_folder(folder_id, label=data.get("label"), description=data.get("description"))
        return success_response({"folders": library_service.list_folders()})
    except Exception as e:
        logger.error("Could not update library folder %s: %s", folder_id, e)
        return error_response("Could not update the folder", status_code=500)


@library_bp.route("/folders/<int:folder_id>", methods=["DELETE"])
def remove_folder(folder_id):
    try:
        if not library_service.remove_folder(folder_id):
            return error_response("No such library folder", status_code=404)
        return success_response({"removed": folder_id})
    except Exception as e:
        logger.error("Could not remove library folder %s: %s", folder_id, e)
        return error_response("Could not remove the folder", status_code=500)


@library_bp.route("/folders/<int:folder_id>/rescan", methods=["POST"])
def rescan_folder(folder_id):
    started = library_service.start_scan(folder_id)
    return success_response({"started": started})
