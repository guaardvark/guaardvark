"""Settings → Updates and ``guaardvark update``: check for a newer signed
release and install it (backend/services/update_service.py).

    GET  /api/update/status    what is installed, and the last check or update
    GET  /api/update/running   work a restart would end right now
    GET  /api/update/whats-new the installed version's CHANGELOG.md section
    POST /api/update/check     ask GitHub for the newest release and verify it
    POST /api/update/apply     install the release the last check verified

The POST routes read nothing from the request: no URL, ref or version can be
supplied. Writes are closed to other hosts (backend/utils/auth_guard.py).
"""

import logging

from flask import Blueprint, jsonify

from backend.services.update_service import UpdateRefused, get_update_service

logger = logging.getLogger(__name__)

update_bp = Blueprint("update", __name__, url_prefix="/api/update")


def _refused(refused: UpdateRefused):
    service = get_update_service()
    return jsonify({
        "success": False,
        "error": refused.message,
        "refusal": refused.as_dict(),
        "data": service.status(),
    }), 409


@update_bp.route("/status", methods=["GET"])
def update_status():
    return jsonify({"success": True, "data": get_update_service().status()})


@update_bp.route("/running", methods=["GET"])
def update_running():
    from backend.services.update_service import running_work

    return jsonify({"success": True, "data": {"running": running_work()}})


@update_bp.route("/whats-new", methods=["GET"])
def update_whats_new():
    """What changed in the version installed here, read from the CHANGELOG.md
    on disk. ``data`` is None when the file has no section for it."""
    return jsonify({"success": True, "data": get_update_service().whats_new()})


@update_bp.route("/check", methods=["POST"])
def update_check():
    try:
        return jsonify({"success": True, "data": get_update_service().start_check()})
    except UpdateRefused as refused:
        return _refused(refused)


@update_bp.route("/apply", methods=["POST"])
def update_apply():
    try:
        return jsonify({"success": True, "data": get_update_service().start_apply()}), 202
    except UpdateRefused as refused:
        logger.info("update refused (%s): %s", refused.code, refused.message)
        return _refused(refused)
