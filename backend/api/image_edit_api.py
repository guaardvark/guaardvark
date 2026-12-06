"""The Image Edit page: photo uploads, face checks, likeness consent, and runs.

Every run is one of the photo tools chat and MCP use (generate_identity,
edit_image, outpaint_image, remove_background) with the page's typed settings,
started as a tool job (backend/services/tool_jobs.py) and polled over
GET /api/tools/jobs/<id>. The page chooses the mode; nothing here guesses it
from wording.

Pictures are named, not pathed: a photo uploaded here lives in
outputs/edit_inputs and a result in outputs/generated_images, and the page
refers to either by its served URL. Nothing outside those two folders can be
named.
"""

from __future__ import annotations

import logging
import os
import uuid
from typing import Any, Dict, List, Optional

from flask import Blueprint, current_app, request
from werkzeug.utils import secure_filename

from backend.utils.response_utils import error_response, success_response

logger = logging.getLogger(__name__)

image_edit_bp = Blueprint("image_edit", __name__, url_prefix="/api/image-edit")

UPLOAD_DIR_NAME = "edit_inputs"
RESULT_DIR_NAME = "generated_images"
_SERVED_PREFIXES = {
    f"/api/outputs/{UPLOAD_DIR_NAME}/": UPLOAD_DIR_NAME,
    f"/api/outputs/{RESULT_DIR_NAME}/": RESULT_DIR_NAME,
}
# A photo larger than this on its longest side is scaled down on upload; every
# model the page drives works at or below about 2 megapixels.
UPLOAD_MAX_SIDE = 2048
UPLOAD_MAX_BYTES = 40 * 1024 * 1024

# What the progress footer calls each mode's job.
MODE_TITLES = {
    "identity": "Image Edit: new scene, same face",
    "edit": "Image Edit: edit the photo",
    "expand": "Image Edit: expand",
    "background": "Image Edit: remove background",
}
MODE_TOOLS = {
    "identity": "generate_identity",
    "edit": "edit_image",
    "expand": "outpaint_image",
    "background": "remove_background",
}
EDIT_ENGINES = (
    ("qwen-image-edit", "qwen-image-edit"),
    ("flux-kontext-dev", "flux-kontext-dev"),
    ("moss-image-edit", "moss-image-edit"),
)
# PuLID-FLUX canvases. Measured 2026-10-31 on a 16 GB card (fp8, 20 steps, the
# pack's weight and start, one render each, seed 1984): 1360x768 (Video Gen's
# 16:9) 44 s, 14.8 GB peak, likeness 0.70; 1920x1088 60 s, 15.1 GB, 0.72;
# 1088x1920 62 s, 15.1 GB. 768x1024 is the 2026-09-19 default.
# 1088x1920 against 768x1024, 2026-11-01, likeness_score (0.55 and up strong):
# four made-up faces, a car and a street prompt, seeds 11/22/33 (and 1984 for
# one face), 22 renders per size. 1088x1920 median 0.75, 20 of 22 strong;
# 768x1024 median 0.65, 17 of 22. The 1088x1920 lows were small faces and
# glasses FLUX added at seed 1984 (0.44); the 768x1024 lows were the driver
# seen from behind or turned away.
IDENTITY_SIZES = {
    "portrait": (768, 1024),
    "square": (1024, 1024),
    "landscape": (1024, 768),
    "video": (1360, 768),
    "fullhd": (1920, 1088),
    "vertical": (1088, 1920),
}
EXPAND_MAX_PX = 1024
# The family of user LoRA (user_model_families) each engine's graph stacks.
# PuLID renders on FLUX.1 dev and Kontext is a FLUX.1 dev model, so both take
# FLUX.1 LoRAs; MOSS-Image Edit is MOSS-Image with its edit LoRA.
ENGINE_LORA_FAMILY = {
    "qwen-image-edit": "qwen-image-edit",
    "flux-kontext-dev": "flux",
    "moss-image-edit": "moss-image",
}
IDENTITY_LORA_FAMILY = "flux"
# Editing models whose graph can keep an edit to a painted area.
MASK_ENGINES = ("qwen-image-edit",)
MASK_PREFIX = "page_mask_"
# A painted area is read as painted where the stroke is at least this opaque.
MASK_THRESHOLD = 32
MAX_LORAS = 4
LORA_STRENGTH_RANGE = (0.0, 2.0)
# "New scene, same face" can restage the photo with FLUX.1 Kontext instead of
# drawing a new picture with PuLID. Measured 2026-10-31 on three made-up faces,
# three seeds each, scored with likeness_score: put in a new place (full body on
# a desert road) or beside another person, Kontext held the face in 18 of 18
# (medians 0.74 and 0.85; PuLID 0.56 and 0.73); turned into a character (a 1940s
# detective portrait) it held it in 1 of 9 (median 0.44; PuLID 9 of 9, 0.77).
# Every Kontext instruction in that test ended with this sentence.
RESTAGE_ENGINE = "flux-kontext-dev"
RESTAGE_KEEP = "Keep the same face, age and features."


def _outputs_dir() -> str:
    from backend.config import OUTPUT_DIR
    return OUTPUT_DIR


def _served_url(folder: str, name: str) -> str:
    return f"/api/outputs/{folder}/{name}"


def _resolve(ref: Any) -> Optional[str]:
    """The disk path of a picture the page named by its served URL, or None."""
    if not isinstance(ref, str):
        return None
    ref = ref.split("?", 1)[0].strip()
    for prefix, folder in _SERVED_PREFIXES.items():
        if ref.startswith(prefix):
            name = ref[len(prefix):]
            safe = secure_filename(name)
            if not safe or safe != name:
                return None
            path = os.path.join(_outputs_dir(), folder, safe)
            return path if os.path.isfile(path) else None
    return None


def _face_report(path: str) -> Dict[str, Any]:
    from backend.services.face_reference import FaceCheckUnavailable, find_faces
    try:
        found = find_faces(path)
        return {"faces": found, "face_check_error": None}
    except FaceCheckUnavailable as e:
        return {"faces": None, "face_check_error": str(e)}
    except Exception as e:  # noqa: BLE001 - an unreadable photo is reported, not raised
        logger.warning("face check failed for %s: %s", path, e)
        return {"faces": None, "face_check_error": f"The face check could not read this photo: {e}"}


def _picture_row(path: str, folder: str, *, check_faces: bool) -> Dict[str, Any]:
    from PIL import Image
    from backend.services.consent_records import has_consent
    with Image.open(path) as image:
        width, height = image.size
    row: Dict[str, Any] = {
        "url": _served_url(folder, os.path.basename(path)),
        "name": os.path.basename(path),
        "width": width,
        "height": height,
        "consented": has_consent(path),
    }
    if check_faces:
        row.update(_face_report(path))
    return row


def _user_models():
    """The generator that holds the person's own models and LoRAs, or None."""
    try:
        from backend.services.batch_image_generator import get_batch_image_generator
        return get_batch_image_generator().image_generator
    except Exception:  # noqa: BLE001 - the page works without LoRAs
        logger.warning("image edit: the user model catalog could not be read", exc_info=True)
        return None


def _lora_rows() -> List[Dict[str, Any]]:
    """The LoRAs added in Manage Image Models, as the page lists them."""
    gen = _user_models()
    if gen is None:
        return []
    from backend.services.user_image_models import catalog_rows
    keep = ("id", "name", "family", "applies_to", "strength", "trigger_words",
            "is_downloaded", "commercial_blocked")
    return [{k: row.get(k) for k in keep} for row in catalog_rows(gen)]


def _lora_family_labels() -> Dict[str, str]:
    """The display name of each LoRA family an engine here stacks."""
    from backend.services.user_image_models import GENERATION_FAMILIES
    families = {*ENGINE_LORA_FAMILY.values(), IDENTITY_LORA_FAMILY}
    return {f: (GENERATION_FAMILIES.get(f) or {}).get("label", f) for f in sorted(families)}


def _run_lora_family(mode: str, body: Dict[str, Any]) -> Optional[str]:
    """The LoRA family the graph of this run stacks, or None when it takes none."""
    if _restage(mode, body):
        return ENGINE_LORA_FAMILY[RESTAGE_ENGINE]
    if mode == "identity":
        return IDENTITY_LORA_FAMILY
    if mode == "edit":
        return ENGINE_LORA_FAMILY.get(_edit_engine(body))
    if mode == "expand":
        return _expand_lora_family()
    return None


def _expand_lora_family() -> Optional[str]:
    """Expand renders on Qwen-Image-Edit when installed, else on Kontext."""
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    gen = ComfyUIImageGenerator()
    if gen.qwen_edit_installed():
        return ENGINE_LORA_FAMILY["qwen-image-edit"]
    if gen._kontext_installed():
        return ENGINE_LORA_FAMILY["flux-kontext-dev"]
    return None


def _resolve_loras(mode: str, body: Dict[str, Any]):
    """(LoRAs as ``{"path", "strength"}``, None) for the run's picks, or (None, (message, status))."""
    picks = body.get("adapters") if isinstance(body.get("adapters"), list) else []
    picks = [p for p in picks if (p.get("id") if isinstance(p, dict) else p)]
    if not picks:
        return [], None
    if len(picks) > MAX_LORAS:
        return None, (f"At most {MAX_LORAS} LoRAs stack on one edit.", 400)
    family = _run_lora_family(mode, body)
    if not family:
        return None, ("This edit does not take LoRAs. Switch them off and run it again.", 400)
    gen = _user_models()
    if gen is None:
        return None, ("Your LoRAs could not be read on this install.", 503)
    from backend.services.user_image_models import lora_strength, resolve_user_loras
    paths, _scale, problem = resolve_user_loras(gen, "", picks, family=family)
    if problem:
        return None, (problem, 400)
    entries = getattr(gen, "user_entries", {}) or {}
    low, high = LORA_STRENGTH_RANGE
    loras = []
    for pick, path in zip(picks, paths):
        lora_id = (pick.get("id") if isinstance(pick, dict) else pick).strip()
        strength = float(lora_strength(entries.get(lora_id), pick))
        loras.append({"path": path, "strength": min(high, max(low, strength))})
    return loras, None


def _edit_engine(body: Dict[str, Any]) -> str:
    """The editing model an edit run uses: the one named, or the one Automatic picks."""
    engine = str((body.get("settings") or {}).get("engine") or "auto")
    if engine != "auto":
        return engine
    from backend.tools.image_tools import EditImageTool
    backend = EditImageTool._pick_edit_backend("auto")
    return {"qwen": "qwen-image-edit", "kontext": "flux-kontext-dev", "moss": "moss-image-edit"}.get(backend, "")


def edit_area_masks(mask_path: str, source: str) -> Dict[str, str]:
    """The two masks a painted-area edit reads, at the photo's size.

    ``noise`` is the painted area grown a little, so the model has room to
    join its work to the picture; ``blend`` is that area with a soft edge, used
    to lay the result over the photo. Grow and feather scale with the picture
    (1.5% of its longer side, at least 8 px).
    """
    from PIL import Image, ImageFilter
    with Image.open(source) as photo:
        size = photo.size
    with Image.open(mask_path) as painted:
        area = painted.convert("L").resize(size, Image.BILINEAR).point(lambda v: 255 if v >= 128 else 0)
    grow = max(8, round(max(size) * 0.015))
    noise = area.filter(ImageFilter.MaxFilter(2 * grow + 1))
    blend = noise.filter(ImageFilter.GaussianBlur(radius=grow / 2))
    folder = os.path.join(_outputs_dir(), UPLOAD_DIR_NAME)
    stem = uuid.uuid4().hex[:12]
    paths = {}
    for key, picture in (("noise", noise), ("blend", blend)):
        paths[key] = os.path.join(folder, f"edit_mask_{key}_{stem}.png")
        picture.convert("RGB").save(paths[key])
    return paths


def _resolve_mask(mode: str, body: Dict[str, Any], source: str):
    """(mask files, None) for the run's painted area, (None, None) without one, or (None, (message, status))."""
    ref = body.get("mask")
    if not ref:
        return None, None
    if mode != "edit":
        return None, ("A painted area is used by Edit the photo only.", 400)
    path = _resolve(ref)
    if not path or not os.path.basename(path).startswith(MASK_PREFIX):
        return None, ("The painted area is no longer on this machine; paint it again.", 400)
    if _edit_engine(body) not in MASK_ENGINES:
        return None, ("Changing only a painted area runs on Qwen-Image-Edit. Pick it as the editing "
                      "model, or clear the painted area to edit the whole picture.", 400)
    return edit_area_masks(path, source), None


def _pack_state(pack_id: str) -> Dict[str, Any]:
    from backend.services.image_editing_packs import pack_by_id, pack_installed
    pack = pack_by_id(pack_id)
    if pack is None:
        return {"id": pack_id, "installed": False, "name": pack_id, "enabled": False}
    return {"id": pack_id, "installed": pack_installed(pack), "name": pack["name"],
            "short": pack.get("short"), "enabled": True}


@image_edit_bp.route("/capabilities", methods=["GET"])
def capabilities():
    """What each mode can do on this machine, and the pack that unlocks it."""
    try:
        from backend.services.comfyui_image_generator import PULID_IDENTITY_DEFAULTS, PULID_MIN_STEPS
        from backend.services.face_reference import MAX_REFERENCES, detector_path
        from backend.services.image_editing_packs import auto_pick, missing_message

        pulid = _pack_state("pulid-flux")
        engines = [dict(_pack_state(pack_id), model=model) for pack_id, model in EDIT_ENGINES]
        engines = [dict(e, auto=auto_pick(e["id"]), lora_family=ENGINE_LORA_FAMILY.get(e["id"]),
                        mask=e["id"] in MASK_ENGINES)
                   for e in engines if e.get("enabled")]
        restage = next((e for e in engines if e["model"] == RESTAGE_ENGINE), {"installed": False})
        qwen = next((e for e in engines if e["id"] == "qwen-image-edit"), {"installed": False})
        any_engine = any(e["installed"] for e in engines)
        # What Automatic runs: the first installed engine that may be chosen
        # without being named, in the order chat uses.
        auto_engine = next((e["model"] for e in engines if e["installed"] and e["auto"]), None)
        bg_packs = [_pack_state("bgremove-birefnet"), _pack_state("bgremove-u2net")]
        expand_ready = qwen["installed"] or any(
            e["installed"] for e in engines if e["id"] == "flux-kontext-dev")

        expand_family = (ENGINE_LORA_FAMILY["qwen-image-edit"] if qwen["installed"]
                         else ENGINE_LORA_FAMILY["flux-kontext-dev"] if expand_ready else None)
        data = {
            "loras": _lora_rows(),
            "lora_families": _lora_family_labels(),
            "max_loras": MAX_LORAS,
            "lora_strength": {"min": LORA_STRENGTH_RANGE[0], "max": LORA_STRENGTH_RANGE[1]},
            "modes": {
                "identity": {
                    "available": pulid["installed"] or restage["installed"],
                    "reason": None if pulid["installed"] or restage["installed"]
                    else missing_message("generate_identity"),
                    "engines": {"pulid": pulid["installed"], "kontext": restage["installed"]},
                    "lora_family": IDENTITY_LORA_FAMILY,
                    "install": "pulid-flux",
                    "max_references": MAX_REFERENCES,
                    "face_check": detector_path() is not None,
                    "defaults": {
                        "weight": PULID_IDENTITY_DEFAULTS["weight"],
                        "start_at": PULID_IDENTITY_DEFAULTS["start_at"],
                        "steps": PULID_MIN_STEPS,
                        "min_steps": PULID_MIN_STEPS,
                        "size": "portrait",
                    },
                    "sizes": {k: {"width": w, "height": h} for k, (w, h) in IDENTITY_SIZES.items()},
                },
                "edit": {
                    "available": any_engine,
                    "reason": None if any_engine else missing_message("edit_image"),
                    "install": "qwen-image-edit",
                    "engines": engines,
                    "auto_engine": auto_engine,
                    "auto_reason": None if auto_engine else missing_message(
                        "edit_image", [e["id"] for e in engines if e["installed"]]),
                    "max_references": 3 if qwen["installed"] else 1,
                },
                "expand": {
                    "available": expand_ready,
                    "reason": None if expand_ready else missing_message("outpaint_image"),
                    "install": "qwen-image-edit",
                    "adds_canvas": bool(qwen["installed"]),
                    "lora_family": expand_family,
                    "max_px": EXPAND_MAX_PX,
                },
                "background": {
                    "available": any(p["installed"] for p in bg_packs),
                    "reason": None if any(p["installed"] for p in bg_packs) else missing_message("remove_background"),
                    "install": "bgremove-birefnet",
                },
            },
        }
        return success_response(data=data, message="Image Edit capabilities")
    except Exception as e:  # noqa: BLE001
        logger.error("image edit capabilities failed: %s", e, exc_info=True)
        return error_response(f"Could not read what this machine can edit: {e}", 500)


@image_edit_bp.route("/uploads", methods=["POST"])
def upload():
    """Store one photo for the page (EXIF orientation applied, saved as PNG)."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    file = request.files.get("file")
    if file is None or not file.filename:
        return error_response("Send the photo as the 'file' field.", 400)
    raw = file.read(UPLOAD_MAX_BYTES + 1)
    if len(raw) > UPLOAD_MAX_BYTES:
        return error_response(f"The photo is over {UPLOAD_MAX_BYTES // (1024 * 1024)} MB.", 413)
    import io
    try:
        with Image.open(io.BytesIO(raw)) as opened:
            image = ImageOps.exif_transpose(opened)
            image.load()
    except (UnidentifiedImageError, OSError) as e:
        return error_response(f"That file is not a picture this page can read: {e}", 400)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
    longest = max(image.size)
    if longest > UPLOAD_MAX_SIDE:
        ratio = UPLOAD_MAX_SIDE / float(longest)
        image = image.resize((max(1, round(image.width * ratio)), max(1, round(image.height * ratio))),
                             Image.LANCZOS)
    folder = os.path.join(_outputs_dir(), UPLOAD_DIR_NAME)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"page_src_{uuid.uuid4().hex[:12]}.png")
    image.save(path)
    check = str(request.form.get("check_faces", "")).lower() in ("1", "true", "yes")
    return success_response(data=_picture_row(path, UPLOAD_DIR_NAME, check_faces=check),
                            message="Photo stored", status_code=201)


@image_edit_bp.route("/masks", methods=["POST"])
def mask():
    """Store the area painted over a photo: the strokes' picture, white where the edit goes.

    The strokes arrive on a transparent canvas of any size; their opacity is
    the mask, stretched to the photo's size.
    """
    from PIL import Image, UnidentifiedImageError
    import io

    photo = _resolve(request.form.get("image"))
    if not photo:
        return error_response("That picture is not one this page uploaded or made.", 404)
    file = request.files.get("file")
    if file is None:
        return error_response("Send the painted area as the 'file' field.", 400)
    raw = file.read(UPLOAD_MAX_BYTES + 1)
    if len(raw) > UPLOAD_MAX_BYTES:
        return error_response("The painted area is too large a file.", 413)
    try:
        with Image.open(io.BytesIO(raw)) as opened:
            strokes = opened.convert("RGBA").getchannel("A") if "A" in opened.getbands() else opened.convert("L")
            strokes.load()
        with Image.open(photo) as picture:
            size = picture.size
    except (UnidentifiedImageError, OSError) as e:
        return error_response(f"The painted area could not be read: {e}", 400)
    area = strokes.resize(size, Image.BILINEAR).point(lambda v: 255 if v >= MASK_THRESHOLD else 0)
    covered = area.histogram()[255] / float(size[0] * size[1])
    if covered <= 0:
        return error_response("Nothing is painted yet. Brush over the part to change.", 400)
    folder = os.path.join(_outputs_dir(), UPLOAD_DIR_NAME)
    os.makedirs(folder, exist_ok=True)
    name = f"{MASK_PREFIX}{uuid.uuid4().hex[:12]}.png"
    area.save(os.path.join(folder, name))
    return success_response(data={"url": _served_url(UPLOAD_DIR_NAME, name), "coverage": round(covered, 4)},
                            message="Painted area stored", status_code=201)


@image_edit_bp.route("/faces", methods=["POST"])
def faces():
    """Run the face check on a picture already on the page."""
    body = request.get_json(silent=True) or {}
    path = _resolve(body.get("image"))
    if not path:
        return error_response("That picture is not one this page uploaded or made.", 404)
    folder = os.path.basename(os.path.dirname(path))
    return success_response(data=_picture_row(path, folder, check_faces=True), message="Face check")


@image_edit_bp.route("/consent", methods=["POST"])
def consent():
    """Record that the person may use the likeness in this photo.

    The page asks the same question the chat card does, once per photo; the
    record sits next to the photo and under its content hash, so chat will not
    ask again for the same picture.
    """
    body = request.get_json(silent=True) or {}
    if body.get("confirmed") is not True:
        return error_response("Consent is recorded only when the person confirms it.", 400)
    path = _resolve(body.get("image"))
    if not path:
        return error_response("That picture is not one this page uploaded or made.", 404)
    from backend.services.consent_records import record_consent
    try:
        record = record_consent(path, "ui_upload", note="Image Edit page")
    except (OSError, ValueError) as e:
        return error_response(f"The consent record could not be stored: {e}", 500)
    return success_response(data={"url": _served_url(os.path.basename(os.path.dirname(path)),
                                                     os.path.basename(path)),
                                  "consented": True, "recorded_at": record.get("recorded_at")},
                            message="Consent recorded")


def _int(value, default=None, *, low=None, high=None):
    if value in (None, ""):
        return default
    try:
        number = int(float(value))
    except OverflowError:
        raise ValueError(f"{value!r} is not a finite number")
    if low is not None:
        number = max(low, number)
    if high is not None:
        number = min(high, number)
    return number


def _params_for(mode: str, body: Dict[str, Any], source: str, refs: List[str]):
    """(tool parameters, None) or (None, (message, status)) for one run."""
    settings = body.get("settings") or {}
    text = str(body.get("prompt") or "").strip()
    if mode == "identity":
        from backend.services.consent_records import has_consent
        if _restage(mode, body):
            if not text:
                return None, ("Describe the new scene.", 400)
            if not has_consent(source):
                return None, (f"Confirm you may use the likeness in {os.path.basename(source)} first.", 409)
            params = {"instruction": f"{text.rstrip(' .')}. {RESTAGE_KEEP}", "image": source,
                      "model": RESTAGE_ENGINE}
            seed = _int(settings.get("seed"), low=0, high=2**32 - 1)
            if seed is not None:
                params["seed"] = seed
            return params, None
        if body.get("scene"):
            # Second step: put the faces on the scene the first step rendered.
            scene = _resolve(body.get("scene"))
            if not scene:
                return None, ("That scene is no longer on this machine; render it again.", 400)
            params = {"scene": scene, "consented": True, "face": _int(settings.get("face"))}
            if settings.get("person2_face") not in (None, ""):
                params["person2_face"] = _int(settings.get("person2_face"))
            if settings.get("weight") not in (None, ""):
                params["weight"] = float(settings["weight"])
            return params, None
        if not text:
            return None, ("Describe the new scene.", 400)
        second = []
        for ref in (body.get("person2") or [])[:2]:
            path = _resolve(ref)
            if not path:
                return None, ("A photo of the second person is no longer on this machine; add it again.", 400)
            second.append(path)
        for path in (source, *refs, *second):
            if not has_consent(path):
                return None, (f"Confirm you may use the likeness in {os.path.basename(path)} first.", 409)
        width, height = IDENTITY_SIZES.get(str(settings.get("size") or "portrait"), IDENTITY_SIZES["portrait"])
        params = {"prompt": text, "image": source, "consented": True,
                  "width": width, "height": height}
        for i, ref in enumerate(refs[:2], start=2):
            params[f"reference_image_{i}"] = ref
        if settings.get("others") or second:
            params["others"] = True
            for key, path in zip(("person2_image", "person2_image_2"), second):
                params[key] = path
        steps = _int(settings.get("steps"))
        if steps:
            params["steps"] = steps
        seed = _int(settings.get("seed"), low=0, high=2**32 - 1)
        if seed is not None:
            params["seed"] = seed
        if settings.get("weight") not in (None, ""):
            params["weight"] = float(settings["weight"])
        return params, None
    if mode == "edit":
        if not text:
            return None, ("Say what to change.", 400)
        params = {"instruction": text, "image": source, "model": str(settings.get("engine") or "auto")}
        for i, ref in enumerate(refs[:2], start=2):
            params[f"reference_image_{i}"] = ref
        steps = _int(settings.get("steps"))
        if steps:
            params["steps"] = steps
        seed = _int(settings.get("seed"), low=0, high=2**32 - 1)
        if seed is not None:
            params["seed"] = seed
        return params, None
    if mode == "expand":
        pad = {side: _int(settings.get(side), 0, low=0, high=EXPAND_MAX_PX) for side in ("left", "right", "top", "bottom")}
        if not any(pad.values()):
            return None, ("Choose how far to extend at least one side.", 400)
        params = {"image": source, "instruction": text, **{k: v - v % 8 for k, v in pad.items()}}
        steps = _int(settings.get("steps"))
        if steps:
            params["steps"] = steps
        seed = _int(settings.get("seed"), low=0, high=2**32 - 1)
        if seed is not None:
            params["seed"] = seed
        return params, None
    if mode == "background":
        if _backdrop(settings) is False:
            return None, ("The background color must look like #1a2b3c.", 400)
        return {"image": source}, None
    return None, (f"Unknown mode '{mode}'.", 400)


def _backdrop(settings: Dict[str, Any]):
    """The color to put behind a cut-out: (r, g, b), None for transparent, False when unreadable."""
    raw = str(settings.get("background") or "").strip().lower()
    if raw in ("", "transparent"):
        return None
    if len(raw) == 7 and raw.startswith("#"):
        try:
            return tuple(int(raw[i:i + 2], 16) for i in (1, 3, 5))
        except ValueError:
            return False
    return False


def _fill_backdrop(result, color) -> None:
    """Put ``color`` behind the cut-out a remove_background run saved."""
    meta = getattr(result, "metadata", None) or {}
    if not getattr(result, "success", False) or not meta.get("filename"):
        return
    from PIL import Image
    path = os.path.join(_outputs_dir(), RESULT_DIR_NAME, meta["filename"])
    with Image.open(path) as cut:
        cut = cut.convert("RGBA")
        filled = Image.new("RGBA", cut.size, (*color, 255))
        filled.alpha_composite(cut)
    filled.convert("RGB").save(path)
    result.metadata = {**meta, "background": "#%02x%02x%02x" % color}


def _restage(mode: str, body: Dict[str, Any]) -> bool:
    """An identity run that restages the photo with Kontext rather than PuLID."""
    return mode == "identity" and str((body.get("settings") or {}).get("engine") or "") == "kontext"


def _score_restage(result, photos: List[str]) -> None:
    """Give a Kontext restage the likeness score generate_identity gives its renders."""
    meta = dict(getattr(result, "metadata", None) or {})
    if not getattr(result, "success", False) or not meta.get("filename"):
        return
    from backend.services import footer_jobs, likeness_score
    entry = footer_jobs.current()
    if entry is not None:
        entry.update("Checking the likeness")
    try:
        likeness = likeness_score.score_render(
            os.path.join(_outputs_dir(), RESULT_DIR_NAME, meta["filename"]),
            [{"paths": photos, "box": None}])
    except Exception:  # noqa: BLE001 - the picture is made; a missing score never fails it
        logger.warning("likeness score failed for %s", meta["filename"], exc_info=True)
        likeness = None
    meta.update(likeness=likeness, stage="single", engine="kontext")
    result.metadata = meta
    line = likeness_score.describe(likeness)
    if line:
        result.output = f"{result.output or ''}\n{line}"


@image_edit_bp.route("/run", methods=["POST"])
def run():
    """Start one edit as a tool job; answer with the job to poll."""
    body = request.get_json(silent=True) or {}
    mode = str(body.get("mode") or "")
    tool_name = MODE_TOOLS.get(mode)
    if tool_name is None:
        return error_response(f"Unknown mode '{mode}'.", 400)
    restage = _restage(mode, body)
    if restage:
        tool_name = MODE_TOOLS["edit"]
    source = _resolve(body.get("image"))
    if not source:
        return error_response("Add a photo first.", 400)
    refs = []
    for ref in (body.get("references") or [])[:2]:
        path = _resolve(ref)
        if not path:
            return error_response("A reference photo is no longer on this machine; add it again.", 400)
        refs.append(path)
    try:
        params, refusal = _params_for(mode, body, source, refs)
    except (TypeError, ValueError) as e:
        return error_response(f"A setting is not a number: {e}", 400)
    if refusal:
        message, status = refusal
        return error_response(message, status)
    try:
        loras, refusal = _resolve_loras(mode, body)
    except (TypeError, ValueError) as e:
        return error_response(f"A LoRA strength is not a number: {e}", 400)
    if refusal:
        message, status = refusal
        return error_response(message, status)
    if loras:
        params["_loras"] = loras
    try:
        masks, refusal = _resolve_mask(mode, body, source)
    except OSError as e:
        return error_response(f"The painted area could not be read: {e}", 400)
    if refusal:
        message, status = refusal
        return error_response(message, status)
    if masks:
        params["_mask"] = masks
    backdrop = _backdrop(body.get("settings") or {}) if mode == "background" else None

    registry = getattr(current_app, "tool_registry", None)
    if registry is None:
        from backend.tools import initialize_all_tools
        registry = initialize_all_tools()
    if registry is None or not registry.get_tool(tool_name):
        return error_response(f"The {tool_name} tool is not available on this install.", 503)

    from backend.services import tool_jobs
    from backend.services.tool_confirmation import trusted_caller

    def _run():
        # The person pressed the button on this page; that is the approval.
        with trusted_caller("rest:image_edit"):
            result = registry.execute_tool(tool_name, **params)
        if restage:
            _score_restage(result, [source])
        if backdrop:
            _fill_backdrop(result, backdrop)
        return result

    try:
        title = MODE_TITLES[mode]
        if restage:
            title = "Image Edit: restage the photo (Kontext)"
        elif mode == "identity" and params.get("others"):
            title = "Image Edit: scene for the faces"
        elif mode == "identity" and params.get("scene"):
            title = "Image Edit: putting the faces on"
        snapshot = tool_jobs.submit(tool_name, _run, for_mcp=False, title=title)
    except tool_jobs.ToolJobsBusy as e:
        return error_response(str(e), 429)
    logger.info("Image Edit page: %s started as %s", tool_name, snapshot["job_id"])
    return success_response(data={**snapshot, "mode": mode}, message="Started", status_code=202)
