"""The Image Edit page: photo uploads, face checks, likeness consent, and runs.

Every run is one of the photo tools chat and MCP use (generate_identity,
edit_image, outpaint_image, remove_background) with the page's typed settings.
Runs wait in line and render one at a time, and each is kept with what was
asked and what came out (backend/services/image_edit_runs.py), so the page can
list them, cancel them, run one again or load it back into the form. The page
chooses the mode; nothing here guesses it from wording. An upscale waits in the
same line and is made by the function behind /api/upscaling/upscale/image. A
crop, a rotate or a flip needs no model and no turn in line: it is made while
the page waits and kept with the runs.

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
# editing model the page drives works at or below about 2 megapixels. The file as
# it was sent is kept beside the copy, so a crop is cut from the full picture and
# an upscale reads what the Upscaling page would.
UPLOAD_MAX_SIDE = 2048
# The long side of a strip picture, about twice what the strip draws (files_api._THUMB_SIZES).
THUMBNAIL_SIDE = 320
WORKING_PREFIX = "page_src_"
ORIGINAL_PREFIX = "page_orig_"
# What the app takes in one request (MAX_CONTENT_LENGTH).
UPLOAD_MAX_BYTES = 100 * 1024 * 1024

# What the progress footer calls each mode's job.
MODE_TITLES = {
    "identity": "Image Edit: new scene, same face",
    "edit": "Image Edit: edit the photo",
    "expand": "Image Edit: expand",
    "background": "Image Edit: remove background",
    "upscale": "Image Edit: upscale",
}
MODE_TOOLS = {
    "identity": "generate_identity",
    "edit": "edit_image",
    "expand": "outpaint_image",
    "background": "remove_background",
}
# The modes whose tool queues a ComfyUI graph. A cut-out runs in the backend (background_removal).
COMFYUI_MODES = frozenset({"identity", "edit", "expand"})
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
EXPAND_SIDES = ("left", "right", "top", "bottom")
# Margins are added in steps the image codec takes.
EXPAND_GRID = 8
# The longest shape an expanded canvas may have. An outpaint is sampled at the
# nearest of a fixed list of shapes, 2.33 to 1 at the widest, and the canvas is
# trimmed to it: up to 7% of it at any shape inside the list and at 2.5 to 1,
# 16% at 2.77 to 1 and 61% at 6 to 1, where the photo comes back 2.6 times larger.
EXPAND_MAX_RATIO = 2.5
# The sizes an upscale is asked for, in times the picture; none is the model's own.
UPSCALE_SCALES = (2, 3, 4)
# The most pixels an upscale may have, before it is brought to the size asked
# for: OpenCV, which the upscaler and the next tool read pictures with, opens
# no more (CV_IO_MAX_IMAGE_PIXELS).
UPSCALE_MAX_PIXELS = 2 ** 30
# The longest side Face Enhancement works on: OpenCV lifts a face out of no longer picture (SHRT_MAX).
UPSCALE_FACES_MAX_SIDE = 32766
# What the upscaler decodes as it is; a photo in another format is handed over as a PNG.
_UPSCALER_READS = frozenset({"PNG", "JPEG", "MPO", "WEBP", "BMP", "TIFF"})
# What the page's rotate and flip buttons ask for.
TURNS = ("left", "right", "mirror", "flip")
# The shortest side a crop may have, in pixels.
CROP_MIN_SIDE = 16
# Modes PNG stores as they are; a crop in another mode is converted.
_PNG_MODES = frozenset({"1", "L", "LA", "I;16", "P", "RGB", "RGBA"})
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
MAX_TAKES = 4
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


def _original_of(path: str) -> str:
    """The full-size file behind a photo that was scaled down on its way in, else ``path``."""
    import glob
    folder, name = os.path.split(path)
    stem = os.path.splitext(name)[0]
    if os.path.basename(folder) != UPLOAD_DIR_NAME or not stem.startswith(WORKING_PREFIX):
        return path
    kept = os.path.join(glob.escape(folder), f"{ORIGINAL_PREFIX}{glob.escape(stem[len(WORKING_PREFIX):])}.*")
    return next(iter(sorted(glob.glob(kept))), path)


def full_size_picture(ref: Any) -> Optional[str]:
    """The full-size file behind a picture the page names, or None."""
    path = _resolve(ref)
    return _original_of(path) if path else None


def _open_picture(path: str):
    """A picture of the page's own folders, opened. PIL refuses a file of over
    179 million pixels as a possible attack; what was sent has passed that check
    on its way in, and an upscale made here may be larger."""
    from PIL import Image, PngImagePlugin
    try:
        return PngImagePlugin.PngImageFile(path)
    except SyntaxError:
        return Image.open(path)


def _orientation(image) -> int:
    """The EXIF orientation of an opened picture. A PNG that names none ahead of
    its pixels has none: getexif would decode all of it to look behind them."""
    if image.format == "PNG" and "exif" not in image.info:
        return 1
    return image.getexif().get(0x0112, 1)


def _upright_size(path: str) -> tuple:
    """Width and height of a picture as it is seen, its EXIF orientation applied."""
    with _open_picture(path) as image:
        width, height = image.size
        turned = _orientation(image) in (5, 6, 7, 8)
    return (height, width) if turned else (width, height)


def _scaled_for_models(image):
    """``image`` no longer than UPLOAD_MAX_SIDE on its longest side."""
    from PIL import Image
    longest = max(image.size)
    if longest <= UPLOAD_MAX_SIDE:
        return image
    ratio = UPLOAD_MAX_SIDE / float(longest)
    return image.resize((max(1, round(image.width * ratio)), max(1, round(image.height * ratio))), Image.LANCZOS)


def _copies_of(name: str) -> tuple:
    """Where _crop_as_photo keeps the scaled copy and the full size of the
    result ``name``: named after it, so opening it twice makes one of each."""
    import hashlib
    folder = os.path.join(_outputs_dir(), UPLOAD_DIR_NAME)
    stem = hashlib.sha256(name.encode()).hexdigest()[:12]
    return os.path.join(folder, f"{WORKING_PREFIX}{stem}.png"), os.path.join(folder, f"{ORIGINAL_PREFIX}{stem}.png")


def _crop_as_photo(path: str) -> str:
    """A crop, a turned or an upscaled photo larger than the models take, brought
    in as an upload is: a scaled copy to edit with the full-size picture kept
    beside it. Other pictures are returned as they are."""
    import shutil
    name = os.path.basename(path)
    if not name.startswith(("crop_", "turn_", "upscale_")) or os.path.basename(os.path.dirname(path)) != RESULT_DIR_NAME:
        return path
    with _open_picture(path) as image:
        if max(image.size) <= UPLOAD_MAX_SIDE:
            return path
        working, original = _copies_of(name)
        os.makedirs(os.path.dirname(working), exist_ok=True)
        if not os.path.isfile(original):
            try:
                os.link(path, original)
            except OSError:
                shutil.copyfile(path, original)
        if not os.path.isfile(working):
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
            # Written aside first: the strip may ask for it while it is made.
            part = f"{working}.{uuid.uuid4().hex[:8]}.part"
            _scaled_for_models(image).save(part, "PNG")
            os.replace(part, working)
    return working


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
    from backend.services.consent_records import has_consent
    with _open_picture(path) as image:
        width, height = image.size
    original = _original_of(path)
    full_width, full_height = (width, height) if original == path else _upright_size(original)
    row: Dict[str, Any] = {
        "url": _served_url(folder, os.path.basename(path)),
        "name": os.path.basename(path),
        "width": width,
        "height": height,
        # What a crop is cut from: the photo as it was sent.
        "full_width": full_width,
        "full_height": full_height,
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


def _expand_adds_canvas() -> bool:
    """Whether Expand makes the picture larger here: Qwen-Image-Edit does, Kontext keeps its size."""
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    return bool(ComfyUIImageGenerator().qwen_edit_installed())


def _resolve_loras(mode: str, body: Dict[str, Any]):
    """(LoRAs as ``{"path", "strength"}``, None) for the run's picks, or (None, (message, status))."""
    picks = body.get("adapters") if isinstance(body.get("adapters"), list) else []
    picks = [p for p in picks if (p.get("id") if isinstance(p, dict) else p)]
    if not picks:
        return [], None
    return resolve_picks(picks, _run_lora_family(mode, body))


def resolve_picks(picks: List[Any], family: Optional[str]):
    """(LoRAs as ``{"path", "strength"}``, None) for picks (ids, or ``{"id",
    "strength"?}``) on an edit whose graph stacks ``family``'s LoRAs, or
    (None, (message, status)). The page's runs and the edit tools' ``loras``
    argument are checked here alike."""
    if not picks:
        return [], None
    if len(picks) > MAX_LORAS:
        return None, (f"At most {MAX_LORAS} LoRAs stack on one edit.", 400)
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


def _comfyui_missing() -> Optional[Dict[str, Any]]:
    """Why no edit can render here for want of ComfyUI, or None
    (comfyui_update_service.not_installed). A pack's files can be installed
    before ComfyUI is; COMFYUI_MODES render on it."""
    try:
        from backend.services.comfyui_update_service import not_installed
        return not_installed()
    except Exception as e:  # noqa: BLE001 - the run reports what it finds
        logger.debug("ComfyUI install state not read: %s", e)
        return None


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
        missing = _comfyui_missing()
        data = {
            # ComfyUI itself may be absent while a pack's files are here; the
            # page then installs it when Apply is pressed in one of ``modes``.
            "comfyui": {"installed": missing is None, "modes": sorted(COMFYUI_MODES), **(missing or {})},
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
                    "grid": EXPAND_GRID,
                    "max_ratio": EXPAND_MAX_RATIO,
                },
                "crop": {"available": True, "reason": None, "min_side": CROP_MIN_SIDE},
                "upscale": _upscale_capabilities(),
                "turn": {"available": True, "reason": None},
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
            file_type = "".join(c for c in (opened.format or "").lower() if c.isalnum()) or "img"
            image = ImageOps.exif_transpose(opened)
            image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        return error_response(f"That file is not a picture this page can read: {e}", 400)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
    folder = os.path.join(_outputs_dir(), UPLOAD_DIR_NAME)
    os.makedirs(folder, exist_ok=True)
    stem = uuid.uuid4().hex[:12]
    path = os.path.join(folder, f"{WORKING_PREFIX}{stem}.png")
    with open(os.path.join(folder, f"{ORIGINAL_PREFIX}{stem}.{file_type}"), "wb") as kept:
        kept.write(raw)
    _scaled_for_models(image).save(path)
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
    """A picture already on the page as the page lists it, with the face check
    unless ``check_faces`` is false. A crop too large for the models comes back
    as the copy to edit."""
    body = request.get_json(silent=True) or {}
    path = _resolve(body.get("image"))
    if not path:
        return error_response("That picture is not one this page uploaded or made.", 404)
    try:
        path = _crop_as_photo(path)
    except OSError as e:
        return error_response(f"The crop could not be opened for editing: {e}", 500)
    folder = os.path.basename(os.path.dirname(path))
    check = body.get("check_faces") is not False
    return success_response(data=_picture_row(path, folder, check_faces=check), message="Picture")


@image_edit_bp.route("/thumbnail", methods=["GET"])
def thumbnail():
    """A small WebP of a picture of the page (``image``, its served URL), for
    the strip: an upscaled picture can be hundreds of megabytes."""
    from pathlib import Path
    from flask import send_file
    from backend.api.files_api import _sized_thumbnail
    path = _resolve(request.args.get("image"))
    if not path:
        return error_response("That picture is not one this page uploaded or made.", 404)
    try:
        small = _sized_thumbnail(Path(_crop_as_photo(path)), THUMBNAIL_SIDE)
    except OSError as e:
        return error_response(f"The picture could not be read: {e}", 500)
    if small is None:
        return error_response("No thumbnail for this picture.", 404)
    # A picture never changes under its name.
    return send_file(str(small), mimetype="image/webp", conditional=True, max_age=7 * 86400)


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


def expand_pad(size, settings: Dict[str, Any], *, adds_canvas: bool = True):
    """(pixels to add per side, None) for an expand of a ``size`` picture, or
    (None, (message, status)).

    ``settings`` holds the four sides, in pixels or, with ``unit`` "percent", in
    percent of the picture's width (left, right) and height (top, bottom).
    Percentages land on the nearest EXPAND_GRID step and pixels on the one
    below. expandPlan in frontend/src/utils/imageEditOps.js shows the same
    numbers before the run.
    """
    import math
    width, height = size
    unit = str(settings.get("unit") or "px")
    if unit not in ("px", "percent"):
        return None, (f"Expand by 'px' or 'percent', not '{unit}'.", 400)
    pad = {}
    for side in EXPAND_SIDES:
        amount = float(settings.get(side) or 0)
        if not math.isfinite(amount):
            raise ValueError(f"{amount} is not a finite number")
        amount = max(0.0, amount)
        along = width if side in ("left", "right") else height
        if unit == "percent":
            pad[side] = math.floor(along * amount / 100 / EXPAND_GRID + 0.5) * EXPAND_GRID
        else:
            pad[side] = math.floor(amount / EXPAND_GRID) * EXPAND_GRID
        if pad[side] > EXPAND_MAX_PX:
            most = (f"{math.floor(EXPAND_MAX_PX * 100 / along)}% of this picture" if unit == "percent"
                    else f"{EXPAND_MAX_PX} pixels")
            return None, (f"The {side} side can grow by at most {most}.", 400)
    if not any(pad.values()):
        return None, (f"Choose how far to extend at least one side, by {EXPAND_GRID} pixels or more.", 400)
    new_width, new_height = width + pad["left"] + pad["right"], height + pad["top"] + pad["bottom"]
    if adds_canvas and max(new_width / new_height, new_height / new_width) > EXPAND_MAX_RATIO:
        wide = new_width > new_height
        return None, (f"{new_width} × {new_height} is too {'wide' if wide else 'tall'} for the editing model, which "
                      f"fills shapes up to {EXPAND_MAX_RATIO:g} to 1. Extend the {'sides' if wide else 'top and bottom'} "
                      f"less, or the {'top and bottom' if wide else 'sides'} too.", 400)
    return pad, None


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
            # A seed asks for another take of the chosen heads.
            seed = _int(settings.get("seed"), low=0, high=2**32 - 1)
            if seed is not None:
                params["seed"] = seed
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
        pad, refusal = expand_pad(_upright_size(source), settings, adds_canvas=_expand_adds_canvas())
        if refusal:
            return None, refusal
        params = {"image": source, "instruction": text, **pad}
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


class _Refused(Exception):
    """A run the page asked for is turned away: ``message``, the HTTP ``status``
    and, where the page can act on it, a machine-readable ``code``."""

    def __init__(self, message: str, status: int = 400, code: Optional[str] = None):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def _checked(found):
    """The value of a (value, refusal) pair, or the refusal raised."""
    value, refusal = found
    if refusal:
        raise _Refused(*refusal)
    return value


def _enqueue(body: Dict[str, Any], takes: int = 1) -> List[Dict[str, Any]]:
    """Check one request and put it in line, once per take. Raises _Refused."""
    import random

    mode = str(body.get("mode") or "")
    if mode == "upscale":
        return [_enqueue_upscale(body)]
    tool_name = MODE_TOOLS.get(mode)
    if tool_name is None:
        raise _Refused(f"Unknown mode '{mode}'.")
    restage = _restage(mode, body)
    if restage:
        tool_name = MODE_TOOLS["edit"]
    source = _resolve(body.get("image"))
    if not source:
        raise _Refused("Add a photo first.")
    refs = []
    for ref in (body.get("references") or [])[:2]:
        path = _resolve(ref)
        if not path:
            raise _Refused("A reference photo is no longer on this machine; add it again.")
        refs.append(path)
    try:
        params = _checked(_params_for(mode, body, source, refs))
    except (TypeError, ValueError) as e:
        raise _Refused(f"A setting is not a number: {e}") from None
    try:
        loras = _checked(_resolve_loras(mode, body))
    except (TypeError, ValueError) as e:
        raise _Refused(f"A LoRA strength is not a number: {e}") from None
    if loras:
        params["_loras"] = loras
    try:
        masks = _checked(_resolve_mask(mode, body, source))
    except OSError as e:
        raise _Refused(f"The painted area could not be read: {e}") from None
    if masks:
        params["_mask"] = masks
    backdrop = _backdrop(body.get("settings") or {}) if mode == "background" else None

    registry = getattr(current_app, "tool_registry", None)
    if registry is None:
        from backend.tools import initialize_all_tools
        registry = initialize_all_tools()
    if registry is None or not registry.get_tool(tool_name):
        raise _Refused(f"The {tool_name} tool is not available on this install.", 503)
    missing = _comfyui_missing() if mode in COMFYUI_MODES else None
    if missing:
        raise _Refused(missing["message"], 409, missing["code"])

    from backend.services import image_edit_runs
    from backend.services.tool_confirmation import trusted_caller

    def work_for(run_params):
        def _run():
            # The person pressed the button on this page; that is the approval.
            with trusted_caller("rest:image_edit"):
                result = registry.execute_tool(tool_name, **run_params)
            if restage:
                _score_restage(result, [source])
            if backdrop:
                _fill_backdrop(result, backdrop)
            return result
        return _run

    title = MODE_TITLES[mode]
    if restage:
        title = "Image Edit: restage the photo (Kontext)"
    elif mode == "identity" and params.get("others"):
        title = "Image Edit: scene for the faces"
    elif mode == "identity" and params.get("scene"):
        title = "Image Edit: putting the faces on"
    # One scene at a time: its second step is chosen by hand. A cut-out has no seed to vary.
    if "seed" not in params or params.get("others") or params.get("scene"):
        takes = 1
    kept = {k: body[k] for k in ("mode", "image", "references", "person2", "prompt", "settings",
                                 "adapters", "loraNames", "mask", "scene") if body.get(k) not in (None, "", [])}
    sources = [u for u in (body.get("image"), *(body.get("references") or [])[:2], *(body.get("person2") or [])[:2]) if u]
    records = []
    for take in range(max(1, takes)):
        run_params, asked = dict(params), dict(kept)
        if take:
            # Every take after the first is the same request on a seed of its own.
            run_params["seed"] = random.randrange(2**32)
            asked["settings"] = {**(kept.get("settings") or {}), "seed": run_params["seed"]}
        try:
            records.append(image_edit_runs.create(
                mode=mode, request=asked, sources=sources, title=title, tool=tool_name, work=work_for(run_params)))
        except image_edit_runs.RunsBusy as e:
            if records:
                break
            raise _Refused(str(e), 429) from None
    logger.info("Image Edit page: %d %s run(s) queued", len(records), tool_name)
    return records


def _upscale_capabilities() -> Dict[str, Any]:
    """What the page's Upscale can use here. It is always offered: a run starts
    the service and installs what it lacks."""
    from backend.api import upscaling_api
    listing, up = upscaling_api.models_listing()
    keep = ("name", "scale", "size_mb", "commercial_blocked")
    models = [{**{k: m.get(k) for k in keep}, "installed": here}
              for key, here in (("downloaded", True), ("available", False)) for m in listing.get(key) or []]
    return {
        "available": True, "reason": None,
        "models": models,
        "model": listing.get("request_default") or listing.get("default_model"),
        "face_enhance": {k: (listing.get("face_enhance") or {}).get(k)
                         for k in ("name", "supported", "installed", "size_mb", "commercial_blocked")},
        "service": {"running": up, **upscaling_api.start_policy()},
        "scales": list(UPSCALE_SCALES),
        "max_pixels": UPSCALE_MAX_PIXELS,
        "faces_max_side": UPSCALE_FACES_MAX_SIDE,
    }


def _upscale_source(path: str, folder: str) -> str:
    """The file the upscaler reads for the photo at ``path``: the photo itself,
    or a PNG of it in ``folder`` when its format is not one the upscaler decodes."""
    from PIL import ImageOps
    with _open_picture(path) as photo:
        if photo.format in _UPSCALER_READS:
            return path
        copy = os.path.join(folder, f"upscale_in_{uuid.uuid4().hex[:12]}.png")
        upright = ImageOps.exif_transpose(photo)
        upright.convert("RGBA" if "A" in upright.getbands() or "transparency" in upright.info else "RGB").save(
            copy, compress_level=1)
        return copy


def _finish_upscale(source: str, made: str) -> tuple:
    """Give the upscaled file what the upscaler drops from a photo, and return
    its size. It reads neither the orientation tag, so a phone photo came back on
    its side, nor transparency, so a cut-out came back on a solid ground. A photo
    with neither keeps the file as the upscaler wrote it."""
    from PIL import Image
    turns = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180, 4: Image.Transpose.FLIP_TOP_BOTTOM,
             5: Image.Transpose.TRANSPOSE, 6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE,
             8: Image.Transpose.ROTATE_90}
    with _open_picture(source) as photo:
        turn = turns.get(_orientation(photo))
        alpha = None
        if "A" in photo.getbands() or "transparency" in photo.info:
            alpha = photo.convert("RGBA").getchannel("A")
            if alpha.getextrema() == (255, 255):
                alpha = None
    with _open_picture(made) as picture:
        size = picture.size
        if alpha is None and turn is None:
            return size
        picture = picture.convert("RGB")
    if alpha is not None:
        picture.putalpha(alpha.resize(size, Image.Resampling.LANCZOS))
    if turn is not None:
        picture = picture.transpose(turn)
    part = f"{made}.part"
    picture.save(part, "PNG", compress_level=1)
    os.replace(part, made)
    return picture.size


def _upscale_problem(source: str, options: Dict[str, Any], listing: Dict[str, Any]) -> Optional[str]:
    """Why this picture cannot be upscaled with ``options`` on this machine, or None."""
    import shutil
    import psutil
    width, height = _upright_size(source)
    name = options.get("model") or listing.get("request_default") or listing.get("default_model")
    rows = [*(listing.get("downloaded") or []), *(listing.get("available") or [])]
    own = next((m.get("scale") for m in rows if m.get("name") == name), None) or 4
    passes = 2 if options.get("two_pass") else 1
    times = max(own ** passes, options.get("scale") or 0)
    pixels = width * height * times ** 2
    way_out = "Turn off Two-Pass Mode, or crop the picture first." if passes == 2 else "Crop the picture first."
    if pixels > UPSCALE_MAX_PIXELS:
        return (f"The model would make {width * times:.0f} × {height * times:.0f} pixels of this picture, more than "
                f"the upscaler can hold. {way_out}")
    final = options.get("scale") or own ** passes
    if options.get("face_enhance") and max(width, height) * final > UPSCALE_FACES_MAX_SIDE:
        return (f"Face Enhancement works on pictures up to {UPSCALE_FACES_MAX_SIDE} pixels on a side, and this one becomes "
                f"{max(width, height) * final:.0f}. Turn it off, or choose a smaller size.")
    # Three bytes a pixel, held about two and a half times over while it is sharpened and saved.
    need, free = pixels * 3 * 2.5, psutil.virtual_memory().available
    if need > free:
        return (f"This needs about {need / 1e9:.0f} GB of memory and {free / 1e9:.0f} GB is free. Close something, "
                f"or: {way_out[0].lower()}{way_out[1:]}")
    room = shutil.disk_usage(_outputs_dir()).free
    if pixels * 3 > room:
        return f"The picture may take {pixels * 3 / 1e9:.0f} GB and the disk has {room / 1e9:.0f} GB left. {way_out}"
    return None


def _enqueue_upscale(body: Dict[str, Any]) -> Dict[str, Any]:
    """Put the upscale of one picture in line and return its run. Raises _Refused,
    or NetworkAccessBlocked when something has to be installed and may not be."""
    from backend.api import upscaling_api
    from backend.services import image_edit_runs
    from backend.services.upscaling_license import request_block_reason

    source = full_size_picture(body.get("image"))
    if not source:
        raise _Refused("Add a photo first.")
    settings = body.get("settings") or {}
    try:
        options = upscaling_api._image_options_from_form(
            {k: str(v) for k, v in settings.items() if v not in (None, "")})
    except (TypeError, ValueError) as e:
        raise _Refused(f"A setting is not a number: {e}") from None
    if options.get("scale") not in (None, *UPSCALE_SCALES):
        raise _Refused(f"A picture is upscaled {', '.join(f'{s}x' for s in UPSCALE_SCALES)} or to the model's own size.")
    for key in ("sharpen", "denoise_strength"):
        if not 0 <= options.get(key, 0) <= 1:
            raise _Refused(f"{key} goes from 0 to 1.")

    listing, up = upscaling_api.models_listing()
    names = {m.get("name") for key in ("downloaded", "available") for m in listing.get(key) or []}
    if options.get("model") and options["model"] not in names:
        raise _Refused(f"The upscaling model {options['model']} is not on this install any more. Choose another.")
    policy = upscaling_api.start_policy()
    if not up and not policy["starts_on_job"]:
        raise _Refused("Upscaling is switched off. Start it to upscale.", 409, "UPSCALING_OFF")
    blocked = request_block_reason(listing, options)
    if blocked:
        raise _Refused(str(blocked), 409, "LICENSE_NOT_COMMERCIAL")
    problem = _upscale_problem(source, options, listing)
    if problem:
        raise _Refused(problem)
    if upscaling_api.missing_for(options, listing):
        from backend.utils import network_access as na
        na.require_mode(na.INTERNET, "model-install")

    kept = {"mode": "upscale", "image": body["image"], "settings": settings}
    if body.get("name"):
        # What the photo's own file is called: a row of uploads reads the same without it.
        kept["name"] = str(body["name"])[:200]
    try:
        return image_edit_runs.create(
            mode="upscale", request=kept, sources=[body["image"]], title=MODE_TITLES["upscale"],
            tool="upscale_image", work=lambda: _upscale(source, options))
    except image_edit_runs.RunsBusy as e:
        raise _Refused(str(e), 429) from None


def _upscale(source: str, options: Dict[str, Any]):
    """One upscale, on its tool job's thread: a ToolResult."""
    import time
    from backend.api import upscaling_api
    from backend.services import tool_jobs
    from backend.services.agent_tools import ToolResult
    from backend.services.gpu_resource_policy import raise_if_stopped
    from backend.tools.image_tools import _tool_job_gpu_wait_s

    title = MODE_TITLES["upscale"]

    def note(stage, name=None, percent=None):
        said = {"starting": "starting the upscaler", "installing": f"installing {name}"}.get(stage, "upscaling")
        tool_jobs.note_stage(stage, f"{title}: {said}", percent)

    folder = os.path.join(_outputs_dir(), RESULT_DIR_NAME)
    os.makedirs(folder, exist_ok=True)
    filename = f"upscale_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.png"
    output = os.path.join(folder, filename)
    read = None
    try:
        upscaling_api.make_ready(options, note=note, should_stop=tool_jobs.stop_requested)
        tool_jobs.note_stage(None)
        read = _upscale_source(source, os.path.join(_outputs_dir(), UPLOAD_DIR_NAME))
        upscaling_api.upscale_picture(
            read, output, options, begun=lambda: note("upscaling"),
            wait={"wait_s": _tool_job_gpu_wait_s(), "on_wait": tool_jobs.note_gpu_wait,
                  "should_stop": tool_jobs.stop_requested})
        # The service cannot stop a picture it has started; a stop asked for meanwhile drops it here.
        raise_if_stopped(tool_jobs.stop_requested, "upscaling")
        width, height = _finish_upscale(read, output)
        _crop_as_photo(output)
    except upscaling_api.PictureNotUpscaled as e:
        _forget_picture(output)
        return ToolResult(success=False, error=e.message)
    except BaseException:
        _forget_picture(output)
        raise
    finally:
        if read and read != source:
            os.remove(read)
    return ToolResult(success=True, output=f"Upscaled to {width} × {height}.",
                      metadata={"image_url": _served_url(RESULT_DIR_NAME, filename), "filename": filename,
                                "width": width, "height": height})


def _full_photo(body: Dict[str, Any]):
    """The full-size photo a request names, upright. Raises _Refused."""
    from PIL import Image, ImageOps, UnidentifiedImageError
    source = full_size_picture(body.get("image"))
    if not source:
        raise _Refused("Add a photo first.")
    try:
        with _open_picture(source) as opened:
            photo = ImageOps.exif_transpose(opened)
            photo.load()
            return photo
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise _Refused(f"The photo could not be read: {e}") from None


def _keep_picture(made, mode: str, body: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
    """Save ``made`` as a new picture and return its finished run. Raises _Refused."""
    import time
    from backend.services import image_edit_runs
    if made.mode not in _PNG_MODES:
        made = made.convert("RGBA" if "A" in made.getbands() else "RGB")
        # The profile describes the colors before the conversion.
        made.info.pop("icc_profile", None)
    folder = os.path.join(_outputs_dir(), RESULT_DIR_NAME)
    filename = f"{mode}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.png"
    try:
        os.makedirs(folder, exist_ok=True)
        made.save(os.path.join(folder, filename), compress_level=1)
    except OSError as e:
        raise _Refused(f"The picture could not be saved: {e}", 500) from None
    return image_edit_runs.add_finished(
        mode=mode, created=time.time(), sources=[body["image"]],
        request={"mode": mode, "image": body["image"], "settings": settings},
        result={"image_url": _served_url(RESULT_DIR_NAME, filename), "filename": filename,
                "width": made.width, "height": made.height})


def _crop(body: Dict[str, Any]) -> Dict[str, Any]:
    """Cut the asked rectangle out of the full-size photo, save it as a new
    picture and return its run. Raises _Refused.

    ``settings`` holds ``x``, ``y``, ``width`` and ``height`` in the full-size
    photo's own pixels, from its top left corner.
    """
    photo = _full_photo(body)
    settings = body.get("settings") or {}
    try:
        x, y, width, height = (_int(settings.get(k)) for k in ("x", "y", "width", "height"))
    except (TypeError, ValueError) as e:
        raise _Refused(f"A crop number is not a number: {e}") from None
    if None in (x, y, width, height):
        raise _Refused("A crop needs its left and top edge, its width and its height.")
    if x < 0 or y < 0 or x + width > photo.width or y + height > photo.height:
        raise _Refused(f"That area reaches outside the photo, which is {photo.width} × {photo.height}.")
    if min(width, height) < CROP_MIN_SIDE:
        raise _Refused(f"A crop is at least {CROP_MIN_SIDE} pixels on each side.")
    if (width, height) == photo.size:
        raise _Refused("That is the whole photo. Choose a smaller area to keep.")
    kept = {k: settings[k] for k in ("shape",) if isinstance(settings.get(k), str)}
    return _keep_picture(photo.crop((x, y, x + width, y + height)), "crop", body,
                         {"x": x, "y": y, "width": width, "height": height, **kept})


def _turn(body: Dict[str, Any]) -> Dict[str, Any]:
    """Rotate the full-size photo a quarter turn or flip it, save it as a new
    picture and return its run. ``settings["turn"]`` is one of TURNS. Raises _Refused."""
    from PIL import Image
    how = (body.get("settings") or {}).get("turn")
    if how not in TURNS:
        raise _Refused(f"A picture turns {', '.join(TURNS[:-1])} or {TURNS[-1]}, not '{how}'.")
    photo = _full_photo(body)
    method = dict(zip(TURNS, (Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_270,
                              Image.Transpose.FLIP_LEFT_RIGHT, Image.Transpose.FLIP_TOP_BOTTOM)))[how]
    return _keep_picture(photo.transpose(method), "turn", body, {"turn": how})


# The modes that answer at once, with no model and no turn in line.
_AT_ONCE = {"crop": _crop, "turn": _turn}


def _make_now(mode: str):
    try:
        record = _AT_ONCE[mode](request.get_json(silent=True) or {})
    except _Refused as e:
        return error_response(e.message, e.status, e.code)
    return success_response(data={"runs": [record]}, message="Done", status_code=201)


@image_edit_bp.route("/crop", methods=["POST"])
def crop():
    """Crop a photo now and answer with the finished run."""
    return _make_now("crop")


@image_edit_bp.route("/turn", methods=["POST"])
def turn():
    """Rotate or flip a photo now and answer with the finished run."""
    return _make_now("turn")


@image_edit_bp.route("/run", methods=["POST"])
def run():
    """Put one edit in line (``takes`` of it, each on its own seed); answer with the runs."""
    body = request.get_json(silent=True) or {}
    try:
        takes = _int(body.get("takes"), 1, low=1, high=MAX_TAKES)
        records = _enqueue(body, takes)
    except _Refused as e:
        return error_response(e.message, e.status, e.code)
    except (TypeError, ValueError):
        return error_response("Takes must be a number.", 400)
    return success_response(data={"runs": records}, message="Queued", status_code=202)


@image_edit_bp.route("/runs", methods=["GET"])
def runs():
    """The page's runs, newest first: those waiting or rendering, and the earlier ones."""
    from backend.services import image_edit_runs
    try:
        limit = _int(request.args.get("limit"), 200, low=1, high=1000)
    except (TypeError, ValueError):
        limit = 200
    return success_response(data={"runs": image_edit_runs.list_runs(limit)}, message="Image Edit runs")


@image_edit_bp.route("/runs/<run_id>/cancel", methods=["POST"])
def cancel_run(run_id: str):
    """Take a waiting run out of line, or stop the one rendering."""
    from backend.services import image_edit_runs
    record = image_edit_runs.cancel(run_id)
    if record is None:
        return error_response("That edit is not in the list any more.", 404)
    return success_response(data=record, message="Cancelled" if record["status"] == "cancelled" else "Stopping")


@image_edit_bp.route("/runs/<run_id>/retry", methods=["POST"])
def retry_run(run_id: str):
    """Put an earlier run in line again, exactly as it was asked."""
    from backend.services import image_edit_runs
    record = image_edit_runs.get(run_id)
    if record is None:
        return error_response("That edit is not in the list any more.", 404)
    try:
        asked = dict(record.get("request") or {})
        at_once = _AT_ONCE.get(record.get("mode"))
        records = [at_once(asked)] if at_once else _enqueue(asked)
    except _Refused as e:
        return error_response(e.message, e.status, e.code)
    return success_response(data={"runs": records}, message="Queued", status_code=202)


def _forget_picture(path: str) -> None:
    """Delete a result and the copies made to edit it, unless a run was made from those."""
    from backend.services import image_edit_runs
    copies = _copies_of(os.path.basename(path))
    if image_edit_runs.names_picture(_served_url(UPLOAD_DIR_NAME, os.path.basename(copies[0]))):
        copies = ()
    for gone in (path, *copies):
        if os.path.isfile(gone):
            os.remove(gone)


def _remove_result(record: Dict[str, Any]) -> None:
    """Delete the picture a run made (and nothing else: its photos may be in other runs)."""
    path = _resolve((record.get("result") or {}).get("image_url"))
    if path and os.path.basename(os.path.dirname(path)) == RESULT_DIR_NAME:
        _forget_picture(path)


@image_edit_bp.route("/runs/<run_id>", methods=["DELETE"])
def delete_run(run_id: str):
    """Delete a finished run: its record and the picture it made."""
    from backend.services import image_edit_runs
    try:
        problem = image_edit_runs.delete(run_id, _remove_result)
    except OSError as e:
        return error_response(f"The picture could not be deleted: {e}", 500)
    if problem == "unknown":
        return error_response("That edit is not in the list any more.", 404)
    if problem == "active":
        return error_response("Cancel this edit before deleting it.", 409)
    return success_response(data={"id": run_id}, message="Deleted")


@image_edit_bp.route("/runs/clear", methods=["POST"])
def clear_runs():
    """Forget the failed and cancelled runs. None of them made a picture."""
    from backend.services import image_edit_runs
    return success_response(data={"cleared": image_edit_runs.clear_unfinished()}, message="Cleared")


@image_edit_bp.route("/runs/import", methods=["POST"])
def import_runs():
    """Take in the results the page used to list in the browser, so they are kept with the rest."""
    from backend.services import image_edit_runs
    body = request.get_json(silent=True) or {}
    known = {(r.get("result") or {}).get("image_url") for r in image_edit_runs.list_runs(1000)}
    added = 0
    for entry in (body.get("entries") or [])[:100]:
        if not isinstance(entry, dict) or entry.get("mode") not in MODE_TOOLS:
            continue
        url = entry.get("url")
        if url in known or not _resolve(url):
            continue
        sources = [u for u in (entry.get("sources") or []) if isinstance(u, str)][:5]
        asked = {"mode": entry["mode"], "prompt": str(entry.get("prompt") or ""),
                 "image": sources[0] if sources else None, "references": sources[1:3],
                 "settings": {k: v for k, v in (("seed", entry.get("seed")), ("engine", entry.get("engine")))
                              if v is not None}}
        try:
            created = float(entry.get("created") or 0) / 1000.0
        except (TypeError, ValueError):
            created = 0.0
        image_edit_runs.add_finished(
            mode=entry["mode"], request=asked, sources=sources,
            result={"image_url": url, "seed": entry.get("seed"), "likeness": entry.get("likeness")},
            created=created or os.path.getmtime(_resolve(url)))
        known.add(url)
        added += 1
    return success_response(data={"added": added}, message="Imported")
