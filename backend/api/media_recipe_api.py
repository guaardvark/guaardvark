# backend/api/media_recipe_api.py
# The Media page's details view: what a generated file was made with, and
# making it again.
#
#   GET  /api/media/recipe/<document_id>
#       The recipe of a Library document (backend/services/media_recipe.py).
#
#   GET  /api/media/clip-recipe/<batch_id>/<item_id>
#       The recipe of one clip of a video batch (the Videos section lists
#       batches, not documents).
#
#   GET  /api/media/audio?limit=60
#       The newest songs and sound effects, for the Media page's Audio section.
#
#   POST /api/media/regenerate
#       body: {document_id} or {batch_id, item_id} for a clip, plus
#             same_seed (default false: a new seed, so a new take)
#       Queues one more of that item through its own queue, with the
#       settings it was made with, and returns {queue, batch_id | job_id}.
#       A refusal carries the failure record (job_types.describe_failure)
#       when the queue gave one, and {install: {queue, page}} when the fix is
#       an install on that page.
#
#   POST /api/media/embedded-recipe        multipart: file
#       The settings a dropped picture or clip carries inside it
#       (backend/utils/embedded_recipe.py): {recipe} or {recipe: null}. A
#       large clip may be sent as its first megabytes; the tags sit there.
#
#   GET  /api/media/embedded-recipe/document/<document_id>
#       The same, read from a Library file.
#
#   GET  /api/media/share/info?document_id= | ?batch_id=&video=
#       What the export dialog shows for one finished video: its size and
#       length, the presets, and a caption to copy.
#
#   POST /api/media/share/export
#       body: {document_id} or {batch_id, video}, preset, reframe, end_card
#       Renders the vertical or square copy (backend/utils/social_export.py)
#       into Videos/Social Exports and returns {document_id, url, filename}.
#       Nothing is posted anywhere.

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)

media_recipe_bp = Blueprint("media_recipe_api", __name__, url_prefix="/api/media")


class RegenerateError(ValueError):
    """Why an item cannot be made again; ``status`` is the HTTP code,
    ``failure`` the queue's failure record and ``queue`` the queue that
    refused, when known."""

    def __init__(self, message: str, status: int = 400, failure: Optional[dict] = None,
                 queue: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.failure = failure
        self.queue = queue


# The page each queue's models are installed from. ``?models=1`` opens the
# page's Manage models dialog (Image Gen and Video Gen).
QUEUE_PAGES = {"image": "/batch-images?models=1", "infographic": "/infographic",
               "video": "/video?models=1", "song": "/audio"}
# Failure kinds an install on that page fixes.
_INSTALL_KINDS = {"model_not_installed", "companion_missing"}


def _failure_of(body: Dict[str, Any]) -> Optional[dict]:
    """The failure record in a refused response, wherever its route put it."""
    if isinstance(body.get("failure"), dict):
        return body["failure"]
    error = body.get("error") if isinstance(body.get("error"), dict) else {}
    for where in ("details", "context"):
        found = (error.get(where) or {}).get("failure") if isinstance(error.get(where), dict) else None
        if isinstance(found, dict):
            return found
    return None


def refusal_body(e: RegenerateError) -> Dict[str, Any]:
    """The JSON a refused Regenerate answers with."""
    body: Dict[str, Any] = {"success": False, "error": str(e)}
    if e.failure:
        body["failure"] = e.failure
        if e.failure.get("kind") in _INSTALL_KINDS and e.queue in QUEUE_PAGES:
            body["install"] = {"queue": e.queue, "page": QUEUE_PAGES[e.queue]}
    return body


@media_recipe_bp.route("/recipe/<int:document_id>", methods=["GET"])
def document_recipe(document_id: int):
    from backend.services.media_recipe import recipe_for_document

    recipe = recipe_for_document(document_id)
    if recipe is None:
        return jsonify({"success": False, "error": "No such file."}), 404
    return jsonify({"success": True, "recipe": recipe})


@media_recipe_bp.route("/clip-recipe/<batch_id>/<item_id>", methods=["GET"])
def clip_recipe(batch_id: str, item_id: str):
    from backend.services.media_recipe import recipe_for_clip

    recipe = recipe_for_clip(batch_id, item_id)
    if recipe is None:
        return jsonify({"success": False, "error": "No such clip."}), 404
    return jsonify({"success": True, "recipe": recipe})


@media_recipe_bp.route("/audio", methods=["GET"])
def audio_library():
    from backend.services.media_recipe import list_audio

    try:
        limit = max(1, min(200, int(request.args.get("limit", 60))))
    except (TypeError, ValueError):
        limit = 60
    return jsonify({"success": True, "items": list_audio(limit)})


@media_recipe_bp.route("/regenerate", methods=["POST"])
def regenerate():
    body = request.get_json(silent=True) or {}
    same_seed = bool(body.get("same_seed"))
    try:
        if body.get("document_id") is not None:
            queued = _regenerate_document(int(body["document_id"]), same_seed)
        elif body.get("batch_id") and body.get("item_id"):
            queued = _regenerate_clip(str(body["batch_id"]), str(body["item_id"]), same_seed)
        else:
            raise RegenerateError("Name a document_id, or a batch_id and item_id.")
    except RegenerateError as e:
        return jsonify(refusal_body(e)), e.status
    except (TypeError, ValueError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except Exception as e:
        logger.exception("Regenerate failed")
        return jsonify({"success": False, "error": str(e)}), 500
    return jsonify({"success": True, **queued}), 201


# -- per kind ----------------------------------------------------------------

def _regenerate_document(document_id: int, same_seed: bool) -> Dict[str, Any]:
    from backend.models import Document, db
    from backend.services.media_recipe import _meta_of, recipe_for_document

    recipe = recipe_for_document(document_id)
    if recipe is None:
        raise RegenerateError("No such file.", 404)
    if not recipe["regenerate"]["available"]:
        raise RegenerateError("This file did not keep the settings it was made with.")
    meta = _meta_of(db.session.get(Document, document_id))
    if recipe["kind"] == "image":
        return _regenerate_image(meta, same_seed)
    if recipe["kind"] == "infographic":
        return _regenerate_infographic(meta, same_seed)
    if recipe["kind"] in ("song", "sound"):
        return _regenerate_audio(meta, same_seed)
    if recipe["kind"] == "video" and recipe.get("batch_id") and recipe.get("item_id"):
        return _regenerate_clip(recipe["batch_id"], recipe["item_id"], same_seed)
    raise RegenerateError("This kind of file cannot be made again here.")


def _regenerate_audio(meta: Dict[str, Any], same_seed: bool) -> Dict[str, Any]:
    """Through Audio Studio's own request handling (audio_foundry_api), so
    the model checks and the plugin start are the page's."""
    from backend.api.audio_foundry_api import start_fx, start_music
    from backend.services.song_recipe import audio_regenerate_request

    route, payload = audio_regenerate_request(meta, same_seed)
    response, status = (start_fx if route == "fx" else start_music)(payload)
    body = response.get_json(silent=True) or {}
    if status >= 400 or body.get("success") is False:
        error = body.get("error") or body.get("detail") or body.get("message") or f"HTTP {status}"
        if isinstance(error, dict):
            error = error.get("message") or f"HTTP {status}"
        raise RegenerateError(str(error), status if status >= 400 else 400,
                              failure=_failure_of(body), queue="song")
    return {"queue": "song", "job_id": body.get("job_id"), "page": "/audio",
            "document_id": (body.get("result") or {}).get("document_id") or body.get("document_id")}


def _image_batch_settings(batch_id: Optional[str]) -> Dict[str, Any]:
    from backend.services.batch_image_generator import get_batch_image_generator

    batch = get_batch_image_generator().find_batch_status(batch_id) if batch_id else None
    rd = getattr(batch, "retry_data", None) if batch else None
    if not rd:
        raise RegenerateError("The batch this came from did not keep its settings.")
    return rd


def image_regenerate_body(meta: Dict[str, Any], rd: Dict[str, Any], same_seed: bool) -> Dict[str, Any]:
    """The Image Gen request that makes this one image again: the page's own
    form as it was sent (its ui_config snapshot) with this image's prompt, or
    the batch's core settings for a batch from before snapshots."""
    params = rd.get("params") or {}
    cfg = params.get("ui_config") or {}
    typed = meta.get("original_prompt") or ""
    rewritten = meta.get("rewritten_prompt")
    body: Dict[str, Any] = {}
    if cfg:
        body.update(cfg.get("params") or {})
        body["negative_prompt"] = cfg.get("negativePrompt") or ""
        body["subject_ids"] = cfg.get("castSubjectIds") or []
        preset = cfg.get("selectedPreset")
        body["content_preset"] = None if preset in (None, "auto") else preset
        for key, flag in (("auto_enhance", "autoEnhance"), ("enhance_anatomy", "enhanceAnatomy"),
                          ("enhance_faces", "enhanceFaces"), ("enhance_hands", "enhanceHands")):
            if isinstance(cfg.get(flag), bool):
                body[key] = cfg[flag]
        # The page's old "rewrite with the chat model" switch is not replayed:
        # a regenerate sends the prompt the image was drawn from.
        body["director_mode"] = False
        # "adapters" holds the LoRAs the request sent; "selectedAdapters" also
        # keeps picks for other model families, so it stands in only for
        # snapshots from before "adapters" was recorded.
        sent = cfg.get("adapters") if isinstance(cfg.get("adapters"), list) else cfg.get("selectedAdapters")
        adapters = _adapter_requests(sent)
        if adapters:
            body["adapters"] = adapters
        if isinstance(cfg.get("textEncoders"), list) and cfg["textEncoders"]:
            body["text_encoders"] = [str(e) for e in cfg["textEncoders"] if e]
    else:
        for key in ("model", "style", "width", "height", "steps", "guidance", "content_preset",
                    "auto_enhance", "restore_faces", "remove_background"):
            if params.get(key) is not None:
                body[key] = params[key]
    # The LoRAs as the batch rendered them, with the strength each was applied
    # at. Without them a LoRA would render at its catalog strength of today,
    # and a batch sent without a form snapshot would lose its LoRAs.
    rendered = _adapter_requests(params.get("adapters"))
    if rendered:
        body["adapters"] = rendered
    if rewritten:
        # The text the model drew from; a second rewrite would ask for another picture.
        body["director_mode"] = False
        body["auto_enhance"] = False
    body["prompts"] = [rewritten or typed]
    seed = meta.get("seed_used") if same_seed else None
    body.pop("seed", None)
    if seed is not None:
        body["seed"] = seed
    if cfg:
        # The filed prompt carries Look & Feel, which the form keeps in its own field.
        look = (cfg.get("lookAndFeel") or "").strip()
        form_prompt = typed[: -(len(look) + 2)] if look and typed.endswith(f", {look}") else typed
        body["ui_config"] = {**cfg, "inputMode": "single", "batchItems": form_prompt or rewritten or "",
                             "quantity": 1, "seedText": str(seed) if seed is not None else ""}
    return body


def _adapter_requests(entries) -> list:
    """Adapter requests from ids or {id, strength|scale} entries; a strength
    is kept when the entry has one."""
    from backend.services.user_image_models import _adapter_strength

    out = []
    for entry in entries if isinstance(entries, list) else []:
        aid = entry.get("id") if isinstance(entry, dict) else entry
        if not aid:
            continue
        strength = _adapter_strength(entry)
        out.append({"id": aid, "strength": strength} if strength is not None else {"id": aid})
    return out


def _regenerate_image(meta: Dict[str, Any], same_seed: bool) -> Dict[str, Any]:
    from backend.api.batch_image_generation_api import BatchRequestError, queue_prompts_batch

    rd = _image_batch_settings(meta.get("batch_id"))
    try:
        data = queue_prompts_batch(image_regenerate_body(meta, rd, same_seed))
    except BatchRequestError as e:
        raise RegenerateError(str(e), e.status, failure=e.failure, queue="image")
    return {"queue": "image", "batch_id": data["batch_id"], "page": "/batch-images"}


def _regenerate_infographic(meta: Dict[str, Any], same_seed: bool) -> Dict[str, Any]:
    from backend.services.infographic_generator import (
        ASPECT_DIMS,
        InfographicSpec,
        get_infographic_generator,
    )

    batch_id = meta.get("batch_id")
    rd: Dict[str, Any] = {}
    if batch_id:
        rd = _image_batch_settings(batch_id)
    spec_fields = dict(meta.get("infographic") or {})
    if not spec_fields:
        # A single render from before specs were filed: its prompt as written.
        width, height = meta.get("width"), meta.get("height")
        ratio = (width / height) if width and height else 16 / 9
        aspect = min(ASPECT_DIMS, key=lambda a: abs(ASPECT_DIMS[a][0] / ASPECT_DIMS[a][1] - ratio))
        spec_fields = {"raw_prompt": meta.get("prompt") or "", "aspect": aspect}
    spec = InfographicSpec(**{k: v for k, v in spec_fields.items() if k in InfographicSpec.__dataclass_fields__})
    params = rd.get("params") or {}
    model = params.get("model") or meta.get("model")
    seed = meta.get("seed_used", meta.get("seed")) if same_seed else None
    cfg = params.get("ui_config")
    ui_config = ({**cfg, "quantity": 1, "seedText": str(seed) if seed is not None else ""}
                 if isinstance(cfg, dict) else None)
    queued = get_infographic_generator().queue_batch(
        [spec], model=model, quantity=1, seed=seed, ui_config=ui_config,
    )
    return {"queue": "infographic", "batch_id": queued["batch_id"], "page": "/infographic"}


def _regenerate_clip(batch_id: str, item_id: str, same_seed: bool) -> Dict[str, Any]:
    from backend.api.batch_video_generation_api import _saved_batch_preflight
    from backend.services.batch_video_generator import get_batch_video_generator
    from backend.services.media_recipe import recipe_for_clip

    recipe = recipe_for_clip(batch_id, item_id)
    if recipe is None:
        raise RegenerateError("No such clip.", 404)
    if not recipe["regenerate"]["available"]:
        raise RegenerateError("This clip's batch did not keep the settings to make it again.")
    gen = get_batch_video_generator()
    status = gen.get_batch_status(batch_id)
    saved = dict((status.retry_data or {}).get("params") or {})
    refused = _saved_batch_preflight(saved) if saved else None
    if refused:
        response, code = refused if isinstance(refused, tuple) else (refused, 400)
        payload = response.get_json(silent=True) or {}
        raise RegenerateError(payload.get("message") or "The video model is not ready.", code,
                              failure=_failure_of(payload), queue="video")
    seed = None
    if same_seed:
        seed = next((row["value"] for row in recipe["rows"] if row["key"] == "seed"), None)
    new_status = gen.rerender_item(batch_id, item_id, seed=seed, mark_review=False)
    if new_status is None:
        raise RegenerateError("No such clip.", 404)
    return {"queue": "video", "batch_id": new_status.batch_id, "page": "/video"}


# -- settings carried inside a file ---------------------------------------------

# A dropped file is read for its tags only; this much of it is kept.
_EMBEDDED_READ_LIMIT = 64 * 1024 * 1024


@media_recipe_bp.route("/embedded-recipe", methods=["POST"])
def embedded_recipe_of_upload():
    import os
    import tempfile
    from pathlib import Path

    from backend.utils import embedded_recipe

    upload = request.files.get("file")
    if upload is None:
        return jsonify({"success": False, "error": "Send the file as `file`."}), 400
    # The name only picks the reader; the bytes go to a file this route names.
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in embedded_recipe.IMAGE_SUFFIXES + embedded_recipe.VIDEO_SUFFIXES:
        return jsonify({"success": True, "recipe": None})
    fd, tmp = tempfile.mkstemp(prefix="recipe-read-", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(upload.stream.read(_EMBEDDED_READ_LIMIT))
        recipe = embedded_recipe.read(tmp)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return jsonify({"success": True, "recipe": recipe})


@media_recipe_bp.route("/embedded-recipe/document/<int:document_id>", methods=["GET"])
def embedded_recipe_of_document(document_id: int):
    from backend.utils import embedded_recipe

    path = _document_file(document_id)
    if path is None:
        return jsonify({"success": False, "error": "No such file."}), 404
    return jsonify({"success": True, "recipe": embedded_recipe.read(path)})


# -- vertical and square exports -------------------------------------------------

SHARE_FOLDER = ("Videos", "Social Exports")
_SHARE_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm", ".mkv")


def _document_file(document_id: int):
    from backend.models import Document, db
    from backend.services.document_path_resolver import resolve_document_path

    doc = db.session.get(Document, document_id)
    return resolve_document_path(doc) if doc is not None else None


def _share_source(args: Dict[str, Any]):
    """(path, title) of the video an export request names. Raises ValueError
    with the reason."""
    from pathlib import Path

    if args.get("document_id") not in (None, ""):
        from backend.models import Document, db
        from backend.services.media_recipe import media_row

        doc = db.session.get(Document, int(args["document_id"]))
        path = _document_file(doc.id) if doc is not None else None
        if path is None:
            raise ValueError("That video is not in the library any more.")
        try:
            title = media_row(doc).get("prompt") or ""
        except Exception:  # noqa: BLE001 — the caption falls back to the file name
            title = ""
        title = title or Path(doc.filename or path.name).stem
    elif args.get("batch_id") and args.get("video"):
        from backend.services.batch_video_generator import get_batch_video_generator
        from backend.utils.path_guard import PathEscapesRoot, contained

        try:
            batch_dir = get_batch_video_generator()._get_batch_dir(str(args["batch_id"]))
            path = contained(batch_dir, str(args["video"]))
        except PathEscapesRoot:
            raise ValueError("That is not a clip of this batch.") from None
        if not path.is_file():
            raise ValueError("That clip is not on disk any more.")
        title = path.stem
    else:
        raise ValueError("Name a document_id, or a batch_id and video.")
    if path.suffix.lower() not in _SHARE_SUFFIXES:
        raise ValueError("Only a video can be exported this way.")
    return path, title


def _share_caption(path, title: str) -> str:
    from backend.utils import embedded_recipe, social_export

    recipe = embedded_recipe.read(path) or {}
    return social_export.caption(recipe.get("prompt") or title)


def _end_card_assets():
    """(logo, font) for the end card; the font is None when the machine has
    none the overlay can use, and the card then shows the logo alone."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    logo = next((p for p in (root / "frontend" / "public" / "icon-512.png",
                             root / "frontend" / "dist" / "icon-512.png") if p.is_file()), None)
    font = None
    try:
        from backend.services.video_text_overlay import resolve_font_path
        font = resolve_font_path()
    except Exception as e:  # noqa: BLE001
        logger.info("End card without text: %s", e)
    return (str(logo) if logo else None), font


@media_recipe_bp.route("/share/info", methods=["GET"])
def share_info():
    from backend.utils import social_export

    try:
        path, title = _share_source(request.args)
        info = social_export.probe(path)
    except (ValueError, social_export.SocialExportError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    logo, _ = _end_card_assets()
    return jsonify({
        "success": True,
        "source": info,
        "presets": [{"id": key, **spec} for key, spec in social_export.PRESETS.items()],
        "reframes": list(social_export.REFRAMES),
        "defaults": {"preset": social_export.DEFAULT_PRESET, "reframe": social_export.DEFAULT_REFRAME,
                     "end_card": False},
        "short_form_max_seconds": social_export.SHORT_FORM_MAX_SECONDS,
        "end_card": {"available": bool(logo), "seconds": social_export.END_CARD_SECONDS},
        "caption": _share_caption(path, title),
    })


@media_recipe_bp.route("/share/export", methods=["POST"])
def share_export():
    import re
    from datetime import datetime

    from backend.services.output_registration import get_output_dir, register_file
    from backend.utils import embedded_recipe, social_export
    from backend.utils.settings_utils import get_embed_recipe_enabled

    body = request.get_json(silent=True) or {}
    preset = str(body.get("preset") or social_export.DEFAULT_PRESET)
    reframe = str(body.get("reframe") or social_export.DEFAULT_REFRAME)
    end_card = body.get("end_card") is True
    try:
        source, title = _share_source(body)
    except (TypeError, ValueError) as e:
        return jsonify({"success": False, "error": str(e)}), 400

    logo, font = _end_card_assets() if end_card else (None, None)
    # The copy keeps the settings its source carries, when files carry them.
    tags: Dict[str, str] = {}
    if get_embed_recipe_enabled():
        tags["description"] = embedded_recipe.MADE_WITH_TEXT
        recipe = embedded_recipe.read(source)
        if recipe:
            tags["comment"] = embedded_recipe._encode(recipe) or ""

    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", source.stem).strip("._")[:60] or "video"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = get_output_dir(*SHARE_FOLDER)
    output = out_dir / f"{stem}_{preset}_{stamp}.mp4"
    try:
        result = social_export.export(source, output, preset=preset, reframe=reframe,
                                      end_card=end_card, logo_path=logo, font_path=font,
                                      tags={k: v for k, v in tags.items() if v})
    except social_export.SocialExportError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    doc = register_file(
        physical_path=str(output), folder_name=SHARE_FOLDER[0], subfolder_name=SHARE_FOLDER[1],
        filename=output.name, file_type=".mp4",
        file_metadata={"source": "social_export", "preset": preset, "reframe": reframe,
                       "end_card": end_card, "prompt": title,
                       "dimensions": f"{result['width']}x{result['height']}",
                       "duration_s": round(result["duration"], 2)},
    )
    if doc is None:
        return jsonify({"success": False,
                        "error": "The export was made but could not be added to the library."}), 500
    return jsonify({
        "success": True,
        "document_id": doc.id,
        "filename": output.name,
        "url": f"/api/files/document/{doc.id}/download",
        "result": result,
        "end_card_text": bool(end_card and font),
        "caption": _share_caption(source, title),
    }), 201
