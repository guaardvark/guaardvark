"""External output registration API.

Thin HTTP wrapper around backend.services.output_registration.register_file so
external services (plugin processes running in their own Python interpreters —
audio_foundry, comfyui, etc.) can write a file to disk and then ask the backend
to add a Document row pointing at it, without needing the Flask app context
themselves.

The in-process callers (batch_video_generator, comfyui_video_generator) keep
calling register_file() directly — this endpoint exists specifically for
cross-process callers.
"""
from __future__ import annotations

import logging
from pathlib import Path

from flask import Blueprint, request

from backend.services.audio_key_estimate import with_key_fields
from backend.services.output_registration import (
    output_location_problem, register_file, registrable_path,
)
from backend.utils import auth_guard
from backend.utils.response_utils import error_response, success_response

logger = logging.getLogger(__name__)

outputs_bp = Blueprint("outputs_api", __name__, url_prefix="/api/outputs")


@outputs_bp.route("/register", methods=["POST"])
def register_output():
    """Register a file that already exists on disk as a Document row.

    Body (JSON):
        physical_path (required): absolute path to the file on disk
        folder_name   (required): top-level folder ("Audio", "Images", "Videos", ...)
        filename      (optional): display name; defaults to actual file name
        subfolder_name(optional): creates/uses a subfolder under folder_name
        file_type     (optional): extension like ".wav"; auto-detected if omitted
        file_metadata (optional): arbitrary dict stored as JSON on the row
        name_as       (optional): "song" names a song without ``filename`` from
                      ``title``, its lyrics and its caption (song_names), with the
                      date added when a sibling holds that name
        title         (optional): the song's typed title, for ``name_as: "song"``

    Returns the created/existing Document row as JSON.
    """
    # The callers are sidecars on this machine. A registered row can be
    # downloaded by its id, and the path it names is the caller's choice
    # anywhere under the data folder, so another host needs the key.
    if not (
        auth_guard.request_is_from_this_machine()
        or auth_guard.request_carries_valid_key()
        or auth_guard.request_has_valid_session()
    ):
        return error_response(
            "Outputs are registered from the Guaardvark machine itself or with its API key",
            status_code=403,
            error_code="LOCAL_ONLY",
        )

    payload = request.get_json(silent=True) or {}

    physical_path = payload.get("physical_path")
    folder_name = payload.get("folder_name")
    if not physical_path or not folder_name:
        return error_response(
            "physical_path and folder_name are required",
            status_code=400,
            error_code="MISSING_FIELDS",
        )

    physical = registrable_path(physical_path)
    if physical is None or not physical.is_file():
        return error_response(
            f"File does not exist: {physical_path}",
            status_code=404,
            error_code="FILE_NOT_FOUND",
        )
    problem = output_location_problem(physical)
    if problem:
        return error_response(
            f"Not registered: {problem}",
            status_code=400,
            error_code="NOT_AN_OUTPUT",
        )

    file_metadata = payload.get("file_metadata")
    if folder_name == "Audio":
        file_metadata = with_key_fields(file_metadata, physical)

    filename = payload.get("filename")
    as_song = payload.get("name_as") == "song" and not filename
    if as_song:
        from backend.services.song_names import song_display_name
        meta = file_metadata if isinstance(file_metadata, dict) else {}
        title = (payload.get("title") or "").strip() or None
        filename = song_display_name(title, meta.get("lyrics"),
                                     meta.get("style_prompt") or meta.get("caption"), physical.suffix)
        if title:
            file_metadata = {**meta, "title": title}

    try:
        doc = register_file(
            physical_path=physical_path,
            folder_name=folder_name,
            filename=filename,
            subfolder_name=payload.get("subfolder_name"),
            file_type=payload.get("file_type"),
            file_metadata=file_metadata,
            dated_on_collision=as_song,
        )
    except Exception as e:
        logger.exception("register_file failed for %s", physical_path)
        return error_response(
            f"Registration failed: {type(e).__name__}: {e}",
            status_code=500,
            error_code="REGISTRATION_ERROR",
        )

    if doc is None:
        return error_response(
            "Registration returned no Document — see backend logs",
            status_code=500,
            error_code="REGISTRATION_ERROR",
        )

    return success_response(
        data=doc.to_dict(),
        message="Output registered",
        status_code=201,
    )
