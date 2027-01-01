"""A music video that stars the person in a photo.

The person adds one or more photos of the same person with the song. Every
keyframe is then an instruction edit of the photo with Qwen-Image-Edit, so the
face in each shot is the face in the photo, with no trained LoRA. Singing cuts animate those
keyframes the way they animate any other.

A photo is stored once, as a PNG no larger than ``MAX_EDGE``. The edit models
return a picture in the shape of the picture they are given, so each photo
gets a "plate": the photo widened to the keyframe's shape. Qwen-Image-Edit
fills the new margins; without it they are a blurred copy of the photo, which
the restage edit paints over.
"""
from __future__ import annotations

import logging
import os
import re
import uuid
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

PHOTO_DIR_NAME = "music_video_photos"
MAX_PHOTOS = 3
MAX_EDGE = 2048
# Shapes within this ratio of the keyframe's are resized without new margins.
SAME_SHAPE_TOLERANCE = 0.03
ENGINES = ("qwen", "moss")
KEEP_FACE = "Keep the same face, age, hair and features as in the photo."
SINGING_FRAMING = ("medium close-up, facing the camera, mouth open mid-song, nothing in front of the mouth, "
                   "no microphone, one person")
_NAME = re.compile(r"^[0-9a-f]{32}\.png$")

PERSON_WORDS = {
    "woman": ("woman", "She"), "girl": ("girl", "She"),
    "man": ("man", "He"), "boy": ("boy", "He"),
}
DEFAULT_PERSON = ("person", "They")


def pronoun_of(person: str | None) -> str:
    """The pronoun that goes with a ``photo_person`` word."""
    return next((pronoun for word, pronoun in PERSON_WORDS.values() if word == person), DEFAULT_PERSON[1])


def photos_dir() -> Path:
    from backend.config import UPLOAD_DIR
    path = Path(UPLOAD_DIR) / PHOTO_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_upload(stream) -> dict:
    """Store an uploaded picture; returns ``{"name", "width", "height"}``.
    Raises ValueError when the upload is not a picture."""
    from PIL import Image, ImageOps
    try:
        image = Image.open(stream)
        image = ImageOps.exif_transpose(image).convert("RGB")
    except Exception as e:  # noqa: BLE001 - any unreadable upload is the same refusal
        raise ValueError(f"That file is not a picture this app can read: {e}") from e
    if min(image.size) < 128:
        raise ValueError("That picture is too small to keep a face (under 128 pixels on a side).")
    if max(image.size) > MAX_EDGE:
        image.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)
    name = f"{uuid.uuid4().hex}.png"
    image.save(photos_dir() / name)
    return {"name": name, "width": image.width, "height": image.height}


def resolve(name) -> Optional[str]:
    """The stored photo ``name`` on disk, or None."""
    if not isinstance(name, str) or not _NAME.match(name):
        return None
    path = photos_dir() / name
    return str(path) if path.is_file() else None


def clean_names(names) -> list:
    """The stored photos among ``names``, in order, at most ``MAX_PHOTOS``."""
    out = []
    for name in names or []:
        if resolve(name) and name not in out:
            out.append(name)
    return out[:MAX_PHOTOS]


def source_photos(settings: dict | None) -> list:
    """Disk paths of the photos a video stars, in the order they were added."""
    return [p for p in (resolve(n) for n in (settings or {}).get("source_photos") or []) if p]


def photo_signature(settings: dict | None) -> Optional[list]:
    """What a clip's digest records about the photos: their names and the engine."""
    names = [n for n in (settings or {}).get("source_photos") or [] if resolve(n)]
    if not names:
        return None
    return [names, (settings or {}).get("photo_engine") or "auto"]


def installed_engine(preferred: str | None = None) -> Optional[str]:
    """'qwen' or 'moss': the edit pack keyframes are made with, or None.

    Qwen-Image-Edit is the one chosen on its own. Measured 2026-12-04 on one
    portrait, four shots (a wide walking shot, a profile, a full-body seated
    shot, a singing close-up), one seed each: Qwen-Image-Edit changed pose and
    framing and kept the face in all four; MOSS-Image Edit drew a different,
    older woman in three of the four. MOSS runs only when a video names it
    (``photo_engine: "moss"``)."""
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    gen = ComfyUIImageGenerator()
    have = {"qwen": gen.qwen_edit_installed, "moss": gen.moss_edit_installed}
    for engine in ([preferred] if preferred in ENGINES else []) + ["qwen"]:
        try:
            if have[engine]():
                return engine
        except Exception:  # noqa: BLE001 - an unreadable registry row is "not installed"
            logger.debug("edit pack check failed for %s", engine, exc_info=True)
    return None


def install_problem(settings: dict | None) -> Optional[str]:
    """Why a video with photos cannot be made on this install, or None."""
    if not (settings or {}).get("source_photos"):
        return None
    if not source_photos(settings):
        return "The photos for this video are no longer on this machine; add them again."
    if installed_engine((settings or {}).get("photo_engine")) is None:
        return ("A video from a photo needs Qwen-Image-Edit, which keeps the person's face in every shot. "
                "Install it from Manage Image Models, Image editing.")
    return None


def vram_mb(settings: dict | None) -> int:
    """VRAM a keyframe session books for the edit pack these photos use."""
    from backend.services.comfyui_image_generator import _registry_vram
    engine = installed_engine((settings or {}).get("photo_engine"))
    return int(_registry_vram("moss-image-edit" if engine == "moss" else "qwen-image-edit"))


def _plate_path(photo: str, width: int, height: int, engine: str) -> str:
    stem = Path(photo).stem
    return str(Path(photo).with_name(f"{stem}_plate_{engine}_{width}x{height}.png"))


def _fit(photo: str, width: int, height: int):
    """The photo scaled to sit inside ``width`` x ``height`` on a multiple-of-8
    grid, and the margins (left, top, right, bottom) that complete the canvas."""
    from PIL import Image
    image = Image.open(photo).convert("RGB")
    scale = min(width / image.width, height / image.height)
    w = max(8, int(image.width * scale) // 8 * 8)
    h = max(8, int(image.height * scale) // 8 * 8)
    image = image.resize((w, h), Image.LANCZOS)
    left = (width - w) // 2 // 8 * 8
    top = (height - h) // 2 // 8 * 8
    return image, (left, top, width - w - left, height - h - top)


def plate(photo: str, width: int, height: int, *, engine: str, gpu_wait: dict | None = None) -> str:
    """The photo as a ``width`` x ``height`` picture, made once per photo and size."""
    from PIL import Image, ImageFilter
    out = _plate_path(photo, width, height, engine)
    if os.path.exists(out):
        return out
    source = Image.open(photo)
    same_shape = abs((source.width / source.height) / (width / height) - 1.0) <= SAME_SHAPE_TOLERANCE
    if same_shape:
        from PIL import ImageOps
        ImageOps.fit(source.convert("RGB"), (width, height), Image.LANCZOS).save(out)
        return out
    fitted, (left, top, right, bottom) = _fit(photo, width, height)
    if engine == "qwen":
        from backend.services.comfyui_image_generator import ComfyUIImageGenerator
        inner = str(Path(out).with_suffix(".fit.png"))
        fitted.save(inner)
        try:
            ComfyUIImageGenerator().edit_image_qwen(
                image_paths=[inner],
                instruction="Extend the picture with more of the same place, light and background.",
                output_path=out,
                pad={"left": left, "top": top, "right": right, "bottom": bottom},
                seed=7, gpu_wait=gpu_wait,
            )
        finally:
            try:
                os.remove(inner)
            except OSError:
                pass
        with Image.open(out) as made:
            if made.size != (width, height):
                made.convert("RGB").resize((width, height), Image.LANCZOS).save(out)
        return out
    canvas = source.convert("RGB").resize((width, height), Image.LANCZOS).filter(ImageFilter.GaussianBlur(40))
    canvas.paste(fitted, (left, top))
    canvas.save(out)
    return out


def restage_instruction(prompt: str, *, person: str = "person", singing: bool = False,
                        mid_note: bool = False) -> str:
    """The edit instruction that puts the photo's person into a shot."""
    shot = (prompt or "").strip().rstrip(".")
    parts = [f"Show the same {person} from the photo in this shot: {shot}."]
    if singing:
        framing = SINGING_FRAMING
        if mid_note:
            framing += ", singing a long note with the mouth wide open"
        parts.append(f"Frame it as a {framing}.")
    parts.append(KEEP_FACE)
    return " ".join(parts)


def keyframe(settings: dict, cut: dict, prompt: str, output_path: str, *, seed: int,
             width: int, height: int, gpu_wait: dict | None = None) -> str:
    """Make the keyframe for ``cut`` from the video's photos; returns its path.

    A cut marked ``photo_as_is`` uses the plate itself, so the video can open
    or close on the photograph."""
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    from backend.services.music_video_performance import PERFORMANCE_KIND, render_speed
    photos = source_photos(settings)
    if not photos:
        raise RuntimeError("The photos for this video are no longer on this machine; add them again.")
    engine = installed_engine(settings.get("photo_engine"))
    if engine is None:
        raise RuntimeError(install_problem(settings) or "No image editing model is installed.")
    base = plate(photos[0], width, height, engine=engine, gpu_wait=gpu_wait)
    if (cut or {}).get("photo_as_is"):
        import shutil
        shutil.copy2(base, output_path)
        return output_path
    singing = (cut or {}).get("kind") == PERFORMANCE_KIND
    instruction = restage_instruction(
        prompt, person=settings.get("photo_person") or DEFAULT_PERSON[0],
        singing=singing, mid_note=singing and render_speed(settings) == "fast",
    )
    gen = ComfyUIImageGenerator()
    if engine == "qwen":
        gen.edit_image_qwen(image_paths=[base, *photos[:2]], instruction=instruction,
                            output_path=output_path, seed=int(seed), gpu_wait=gpu_wait)
    else:
        gen.edit_image_moss(image_path=base, instruction=instruction,
                            output_path=output_path, seed=int(seed), gpu_wait=gpu_wait)
    return output_path


def director_note(settings: dict | None) -> Optional[str]:
    """What the Director is told when the video stars a photo's person."""
    if not source_photos(settings):
        return None
    person = (settings or {}).get("photo_person") or DEFAULT_PERSON[0]
    seen = (settings or {}).get("photo_description")
    who = f"the {person} in the photo the user supplied" + (f" ({seen})" if seen else "")
    return (f"This video stars {who}. Every shot is made from that photo, so the face is already fixed: do NOT "
            f"describe the face, hair, skin, eyes, age or build. Write only pose, action, wardrobe, framing, "
            f"camera, light and setting, and call them 'the {person}'. Most shots show the {person}; a few may "
            f"show only a place or an object from the story.")


def describe(photo: str) -> dict:
    """``{"person", "pronoun", "description"}`` for the person in ``photo``,
    read by the local vision model. Falls back to a neutral answer when no
    vision model answers; the video is still made."""
    result = {"person": DEFAULT_PERSON[0], "pronoun": DEFAULT_PERSON[1], "description": ""}
    try:
        from PIL import Image
        from backend.utils.vision_analyzer import VisionAnalyzer
        answer = VisionAnalyzer().analyze(
            Image.open(photo).convert("RGB"),
            "Look at the main person in this photo. Answer on two lines.\n"
            "Line 1: one word, exactly one of: woman, man, girl, boy.\n"
            "Line 2: under 15 words on roughly how old they look and what they wear. Do not describe the face.",
            num_predict=80, temperature=0.1,
        )
        text = (getattr(answer, "description", "") or "").strip()
    except Exception:  # noqa: BLE001 - the description is a help, never a requirement
        logger.info("photo description unavailable", exc_info=True)
        return result
    lines = [ln.strip(" .*-:") for ln in text.splitlines() if ln.strip()]
    if lines:
        first = re.sub(r"(?i)^line\s*1\s*[:.]?\s*", "", lines[0]).lower()
        for word, (person, pronoun) in PERSON_WORDS.items():
            if re.search(rf"\b{word}\b", first):
                result["person"], result["pronoun"] = person, pronoun
                break
        if len(lines) > 1:
            result["description"] = re.sub(r"(?i)^line\s*2\s*[:.]?\s*", "", lines[1])[:160]
    return result
