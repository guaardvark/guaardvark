"""The agent's browser build: whether it is installed, and the Install that fetches it.

Settings > Chat > Agent browser reads the status and posts the install. Nothing
else downloads the browser; a tool that needs it answers with where to install it.
"""
from flask import Blueprint, jsonify

agent_browser_bp = Blueprint("agent_browser", __name__, url_prefix="/api/agent-browser")


@agent_browser_bp.route("", methods=["GET"])
def agent_browser_status():
    """Installed or not, the Playwright version it belongs to, and any install in progress."""
    from backend.services import browser_runtime
    return jsonify(browser_runtime.install_status()), 200


@agent_browser_bp.route("/install", methods=["POST"])
def agent_browser_install():
    """Download the browser build this Playwright launches (the Install button)."""
    from backend.services import browser_runtime
    return jsonify(browser_runtime.start_install()), 202
