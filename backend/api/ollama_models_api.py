"""Manage Chat Models: the curated Ollama catalog, Install (pull) and Delete.

Every call goes to the local Ollama only, except Check for updates and the
lookup and search, which read Ollama's library when a person asks; see
backend/services/ollama_model_catalog.py, ollama_update_check.py and
ollama_lookup.py.
"""

import logging

from flask import Blueprint, jsonify, request

from backend.services import ollama_model_catalog as omc

logger = logging.getLogger(__name__)

ollama_models_bp = Blueprint("ollama_models_api", __name__, url_prefix="/api/ollama-models")


def _fail(message, status, code):
    return jsonify({"success": False, "error": {"message": message, "code": code}}), status


@ollama_models_bp.route("", methods=["GET"])
def list_models():
    """Catalog rows with install state and fit, other installed models, machine and Ollama state."""
    try:
        return jsonify({"success": True, "data": omc.build_listing()})
    except Exception as exc:  # noqa: BLE001
        logger.error("Listing Ollama models failed: %s", exc, exc_info=True)
        return _fail(f"Could not list models: {exc}", 500, "LIST_FAILED")


@ollama_models_bp.route("/normalize", methods=["POST"])
def normalize():
    """The Ollama name a typed name or pasted link stands for, without pulling it."""
    text = (request.get_json(silent=True) or {}).get("model", "")
    try:
        name = omc.normalize_model_ref(text if isinstance(text, str) else "")
    except omc.ModelRefError as exc:
        return _fail(str(exc), 400, "INVALID_MODEL")
    return jsonify({"success": True, "data": {"model": name}})


@ollama_models_bp.route("/pull", methods=["POST"])
def pull():
    """Start pulling a model through the local Ollama. Body: {model, update?}."""
    body = request.get_json(silent=True) or {}
    text = body.get("model", "")
    try:
        name = omc.normalize_model_ref(text if isinstance(text, str) else "")
    except omc.ModelRefError as exc:
        return _fail(str(exc), 400, "INVALID_MODEL")

    blocked = omc.commercial_block_reason(name)
    if blocked:
        from backend.services.model_license import refusal_details
        return jsonify({"success": False, "error": {
            "message": str(blocked), "code": "LICENSE_NOT_COMMERCIAL",
            "details": {"license": refusal_details(blocked)},
        }}), 409

    ollama = omc.read_ollama()
    if not ollama["online"]:
        return _fail("Ollama is not running. Start it on the Plugins page, then try again.", 503, "OLLAMA_OFFLINE")

    from backend.utils.ollama_resource_manager import installed_name_for
    installed = installed_name_for(name, ollama["tags"])
    if installed and not body.get("update"):
        return jsonify({"success": True, "data": {"model": installed, "already_installed": True}})

    size_hint = 0.0
    for entry in omc.load_catalog()["models"]:
        if entry["name"] == name:
            size_hint = round(int(entry.get("size_bytes") or 0) / omc.GIB, 2)
            break
    try:
        status = omc.start_pull(name, size_hint)
    except omc.PullBusyError as exc:
        return _fail(f"{exc} is still downloading; one model at a time.", 409, "PULL_BUSY")
    return jsonify({"success": True, "data": {"model": name, "status": status}})


@ollama_models_bp.route("/check-updates", methods=["POST"])
def check_updates():
    """Look up the picks and installed models in Ollama's library; only when a
    person presses Check for updates. Network Access off answers 409."""
    from backend.services import ollama_update_check
    from backend.utils import network_access as na
    try:
        return jsonify({"success": True, "data": ollama_update_check.check_updates()})
    except na.NetworkAccessBlocked:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.error("Checking Ollama models for updates failed: %s", exc, exc_info=True)
        return _fail(str(exc) or "The check did not finish.", 500, "CHECK_FAILED")


@ollama_models_bp.route("/lookup", methods=["POST"])
def lookup():
    """What Ollama's library has for the body's ref (a name or link): its tags, sizes,
    fit here and the tag to install. Only when a person searches; a name that
    is not one is refused before anything is sent. Network Access off answers 409."""
    from backend.services import ollama_lookup
    from backend.utils import network_access as na
    ref = (request.get_json(silent=True) or {}).get("ref", "")
    ref = ref if isinstance(ref, str) else ""
    try:
        return jsonify({"success": True, "data": ollama_lookup.lookup_model(ref)})
    except omc.ModelRefError as exc:
        return _fail(str(exc), 400, "INVALID_MODEL")
    except ollama_lookup.NotLookedUp as exc:
        return _fail(str(exc), 400, "NOT_LOOKED_UP")
    except na.NetworkAccessBlocked:
        raise
    except ollama_lookup.LookupFailed as exc:
        return _fail(str(exc), 502, "LOOKUP_FAILED")
    except Exception as exc:  # noqa: BLE001
        logger.error("Looking up %r on Ollama failed: %s", ref[:100], exc, exc_info=True)
        return _fail("The lookup did not finish.", 500, "LOOKUP_FAILED")


@ollama_models_bp.route("/search", methods=["POST"])
def search():
    """Models on ollama.com matching the body's q. Only when a person searches.
    Network Access off answers 409."""
    from backend.services import ollama_lookup
    from backend.utils import network_access as na
    query = (request.get_json(silent=True) or {}).get("q", "")
    query = query if isinstance(query, str) else ""
    try:
        return jsonify({"success": True, "data": {"results": ollama_lookup.search_models(query)}})
    except na.NetworkAccessBlocked:
        raise
    except ollama_lookup.LookupFailed as exc:
        return _fail(str(exc), 502, "SEARCH_FAILED")
    except ValueError as exc:
        return _fail(str(exc), 400, "INVALID_QUERY")
    except Exception as exc:  # noqa: BLE001
        logger.error("Searching Ollama for %r failed: %s", query[:100], exc, exc_info=True)
        return _fail("The search did not finish.", 500, "SEARCH_FAILED")


@ollama_models_bp.route("/pull-status", methods=["GET"])
def pull_status():
    return jsonify({"success": True, "data": omc.pull_status()})


@ollama_models_bp.route("/delete", methods=["POST"])
def delete():
    """Delete an installed model. Body: {model}, exactly as the list names it.
    The active chat and embedding models are refused."""
    text = (request.get_json(silent=True) or {}).get("model", "")
    name = text.strip() if isinstance(text, str) else ""
    if not name or len(name) > omc.MAX_INPUT_LEN or ".." in name \
            or any(ch.isspace() or ch == "\x00" for ch in name):
        return _fail("Give the model name exactly as the list shows it.", 400, "INVALID_MODEL")
    try:
        deleted = omc.delete_model(name)
    except omc.ModelInUseError as exc:
        what = "embedding model" if exc.role == "embedding" else "chat model"
        return _fail(f"{name} is the active {what}. Choose another one in Settings first.", 409, "MODEL_IN_USE")
    except omc.ModelNotInstalledError:
        return _fail(f"{name} is not installed.", 404, "NOT_INSTALLED")
    except omc.InUseUnknownError as exc:
        logger.warning("Refusing to delete %s: %s", name, exc)
        return _fail(f"Nothing was deleted: Guaardvark could not tell whether {name} is its active "
                     f"chat or embedding model ({exc}).", 503, "IN_USE_UNKNOWN")
    except omc.PullBusyError:
        return _fail(f"{name} is downloading; wait for it to finish.", 409, "PULL_BUSY")
    except ConnectionError:
        return _fail("Ollama is not running. Start it on the Plugins page, then try again.", 503, "OLLAMA_OFFLINE")
    except Exception as exc:  # noqa: BLE001
        logger.error("Deleting %s failed: %s", name, exc)
        return _fail(f"Could not delete {name}: {exc}", 502, "DELETE_FAILED")
    return jsonify({"success": True, "data": {"model": deleted}})
