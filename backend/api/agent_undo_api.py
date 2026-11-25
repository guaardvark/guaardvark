"""File changes agent tools made, and putting them back (services/file_undo).

Undo writes files on this machine, so it is held to the rule every protected
route applies (auth_guard.caller_is_authorized). Reading the list stays open.
"""

from flask import Blueprint, jsonify, request

agent_undo_bp = Blueprint("agent_undo", __name__, url_prefix="/api/agent-undo")


def _shown(action: dict) -> dict:
    from backend.utils.display_paths import display_path
    shown = dict(action)
    shown["files"] = [display_path(f) for f in action.get("files") or []]
    shown["changes"] = [
        {**c, "path": display_path(c["path"]), **({"dest": display_path(c["dest"])} if c.get("dest") else {})}
        for c in action.get("changes") or []
    ]
    return shown


@agent_undo_bp.route("", methods=["GET"])
def list_agent_undo():
    """Newest first. Query: limit, session_id, run_id (a chat turn's request id)."""
    from backend.services import file_undo
    try:
        limit = max(1, min(int(request.args.get("limit", file_undo.MAX_ACTIONS)), file_undo.MAX_ACTIONS))
    except ValueError:
        limit = file_undo.MAX_ACTIONS
    actions = file_undo.list_actions(
        limit=limit,
        run_id=request.args.get("run_id") or None,
        session_id=request.args.get("session_id") or None,
    )
    return jsonify({"success": True, "actions": [_shown(a) for a in actions], "limits": {
        "actions": file_undo.MAX_ACTIONS,
        "action_bytes": file_undo.MAX_ACTION_BYTES,
        "total_bytes": file_undo.MAX_TOTAL_BYTES,
    }})


@agent_undo_bp.route("/<action_id>", methods=["GET"])
def get_agent_undo(action_id):
    from backend.services import file_undo
    action = file_undo.get(action_id)
    if action is None:
        return jsonify({"success": False, "error": "That action is no longer kept."}), 404
    return jsonify({"success": True, "action": _shown(action)})


@agent_undo_bp.route("/<action_id>/undo", methods=["POST"])
def undo_agent_action(action_id):
    """Body: {force?: bool}. Without force, a file that changed after the
    action is left alone and named in ``conflicts`` (409)."""
    from backend.services import file_undo
    from backend.utils.auth_guard import caller_is_authorized
    from backend.utils.display_paths import display_path
    if not caller_is_authorized():
        return jsonify({"success": False, "error": "Undoing a file change needs this machine or the API key."}), 403
    force = bool((request.get_json(silent=True) or {}).get("force"))
    result = file_undo.undo(action_id, force=force)
    for key in ("conflicts", "failed"):
        for item in result.get(key) or []:
            item["path"] = display_path(item["path"])
    if result.get("restored"):
        result["restored"] = [display_path(p) for p in result["restored"]]
    if result.get("undone"):
        return jsonify({"success": True, **result})
    if result.get("conflicts"):
        return jsonify({"success": False, **result}), 409
    if result.get("missing"):
        return jsonify({"success": False, **result}), 404
    return jsonify({"success": False, **result}), 400
