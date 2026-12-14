"""Install catalogued extensions (Mr. McBeak) from the Plugins page and the CLI.

GET  /api/extensions/catalog        every catalogued extension and its state
GET  /api/extensions/<id>/status    one extension's state, with the running step
POST /api/extensions/<id>/install   start installing it (202); follow /status

States: not_installed, installing, needs_restart (linked, restart to load),
installed (loaded), failed. A refusal from Network Access answers 409 with the
usual ``network_access_off`` body (the global handler); other refusals before
anything changes answer 409 with ``code``.
"""
import logging

from flask import Blueprint

from backend.services import extension_installer as installer
from backend.utils.response_utils import error_response, success_response

logger = logging.getLogger(__name__)

extensions_bp = Blueprint("extensions", __name__, url_prefix="/api/extensions")


@extensions_bp.route("/catalog", methods=["GET"])
def get_catalog():
    return success_response({"extensions": installer.catalog()})


@extensions_bp.route("/<ext_id>/status", methods=["GET"])
def get_status(ext_id):
    try:
        return success_response(installer.status(ext_id))
    except KeyError:
        return error_response(f"No catalogued extension '{ext_id}'", 404)


@extensions_bp.route("/<ext_id>/install", methods=["POST"])
def install(ext_id):
    if ext_id not in installer.CATALOG:
        return error_response(f"No catalogued extension '{ext_id}'", 404)
    try:
        # NetworkAccessBlocked propagates to the app's handler (409, network_access_off).
        state = installer.start_install(ext_id)
    except installer.InstallRefused as e:
        return error_response(e.message, 409, error_code=e.code)
    return success_response(state, message="Install started", status_code=202)
