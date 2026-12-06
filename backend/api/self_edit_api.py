"""Changes Guaardvark made to its own code: list them and revert them.

Reverting writes code into the checkout, so it is held to the rule every
protected route applies (auth_guard.caller_is_authorized). Reading the list
stays open.
"""

from flask import Blueprint, jsonify, request

from backend.utils.clock import iso_any

self_edit_bp = Blueprint("self_edits", __name__, url_prefix="/api/self-edits")

# The records keep the machine's wall time; sent out with its offset.
_TIMES = ("created_at", "reverted_at", "live_at")


def _shown(record):
    if not isinstance(record, dict):
        return record
    return {**record, **{k: iso_any(record[k]) for k in _TIMES if record.get(k)}}


@self_edit_bp.route("", methods=["GET"])
def list_self_edits():
    from backend.services.self_edit import list_edits
    limit = max(1, min(int(request.args.get("limit", 50)), 500))
    return jsonify({"success": True, "edits": [_shown(r) for r in list_edits(limit=limit)]})


@self_edit_bp.route("/<edit_id>", methods=["GET"])
def get_self_edit(edit_id):
    from backend.services.self_edit import load
    record = load(edit_id)
    if record is None:
        return jsonify({"success": False, "error": "No such change."}), 404
    return jsonify({"success": True, "edit": _shown(record)})


@self_edit_bp.route("/<edit_or_group>/revert", methods=["POST"])
def revert_self_edit(edit_or_group):
    """Body: {force?: bool}. Puts back the files of one change, or of every
    change in a group (a plan step or a chat turn), newest first."""
    from backend.services.self_edit import revert
    from backend.utils.auth_guard import caller_is_authorized
    if not caller_is_authorized():
        return jsonify({"success": False, "error": "Reverting a change to Guaardvark's code needs this machine or the API key."}), 403
    force = bool((request.get_json(silent=True) or {}).get("force"))
    result = revert(edit_or_group, force=force)
    if result.get("conflicts"):
        return jsonify({"success": False, **result}), 409
    if not result.get("reverted"):
        return jsonify({"success": False, **result}), 404
    return jsonify({"success": True, **result})
