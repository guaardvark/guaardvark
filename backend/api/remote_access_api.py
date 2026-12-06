"""Guaardvark's side of Remote Access, under /api/remote-access.

It answers one question for the Remote Access page in the web UI: is this browser
on the machine itself, and is the service running. Pairing, the phone list and
the Tailscale steps live on the service's own page, which listens on 127.0.0.1
only; this route hands out its address to a browser on this machine and to no
other. Phones never get here: the proxy refuses /api/remote-access, and marks
every request it forwards.
"""
from __future__ import annotations

import os

import requests
from flask import Blueprint, request

from backend.utils import auth_guard
from backend.utils.response_utils import success_response

remote_access_bp = Blueprint("remote_access", __name__, url_prefix="/api/remote-access")

# Set by the phone proxy on everything it forwards (plugins/remote_access/gvremote/proxy.py).
PHONE_HEADER = "X-Guaardvark-Phone"
ADMIN_PORT = int(os.environ.get("GUAARDVARK_REMOTE_ADMIN_PORT") or 8212)
PAGE_URL = f"http://127.0.0.1:{ADMIN_PORT}/"


def at_this_machine() -> bool:
    """True for a browser on this machine; false for another device and for a paired phone."""
    return PHONE_HEADER not in request.headers and auth_guard.request_is_from_this_machine()


def _service_running() -> bool:
    try:
        return requests.get(f"{PAGE_URL}health", timeout=2).ok
    except requests.RequestException:
        return False


@remote_access_bp.route("/status", methods=["GET"])
def status():
    here = at_this_machine()
    data = {"at_machine": here, "machine": auth_guard.machine_name()}
    if here:
        data["running"] = _service_running()
        data["page_url"] = PAGE_URL
    return success_response(data)
