"""Cast base sheet: the face from the reference photos (PuLID) instead of the
description alone (#533).

Without a trained LoRA the sheet is drawn from prompts. With reference photos
and a FLUX sheet model, each shot can instead keep the face of one of the photos
through PuLID ("New scene, same face"), so the sheet shows the person on the
photos from the planned angles. That is the default when PuLID is installed; a
switch by Generate sends ``face_from_photos: false`` to draw from the
description as before.

The photo is the most typical one: each photo's face scored against the mean of
the other photos (``likeness_score.score_photos_against_others``), highest
wins. When the scorer is not available (no InsightFace), it is the photo with
the most pixels, so PuLID gets the most face to work with rather than whichever
photo happens to be first. With one photo it is that one. The choice is
cached per set of photo files.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

PACK_ID = "pulid-flux"
# One PuLID shot on an RX 7900 XTX (24 GB, ComfyUI external, FP8 T5), measured
# 2026-12-01. Used for the time line until this machine has rendered one.
FALLBACK_SECONDS_PER_SHOT = 180
# The sheet plan's size when nothing is planned yet (generate_character_sheet).
DEFAULT_SHOTS = 32
_KEEP_TIMES = 8
_CHOICE_FILE = "face_photo.json"
_TIMES_FILE = "face_shot_seconds.json"


def _samples_root() -> Path:
    try:
        from backend.config import STORAGE_DIR
        return Path(STORAGE_DIR) / "outputs" / "character_samples"
    except Exception:  # noqa: BLE001 — config may be unavailable outside the app
        return Path(__file__).resolve().parents[2] / "data" / "outputs" / "character_samples"


def reference_photos(subject) -> List[str]:
    """The subject's reference photos that are on disk, in their order."""
    return [p for p in (getattr(subject, "ref_image_paths", None) or [])
            if isinstance(p, str) and p and os.path.isfile(p)]


def pulid_installed() -> bool:
    """The whole PuLID pack, as ``ComfyUIImageGenerator.pulid_installed`` checks it."""
    try:
        from backend.services.image_editing_packs import pack_by_id, pack_installed
        pack = pack_by_id(PACK_ID)
        return bool(pack is not None and pack_installed(pack))
    except Exception:  # noqa: BLE001
        logger.debug("PuLID pack check unavailable", exc_info=True)
        return False


def _route_can_use_it(route: Dict[str, Any], use_lora: bool) -> bool:
    # Base sheet only: a trained LoRA carries the face itself.
    return (not use_lora and route.get("engine") == "comfy"
            and (route.get("family") or "") == "flux")


def face_state(subject, route: Dict[str, Any], use_lora: bool = False) -> Dict[str, Any]:
    """What the Generate area says about the face: ``available`` (PuLID will
    keep the photos' face unless switched off), ``pulid_missing`` (it could,
    once the pack is installed), and the time line's numbers."""
    state = {"available": False, "pulid_missing": False, "install": PACK_ID}
    if not _route_can_use_it(route, use_lora) or not reference_photos(subject):
        return state
    if not pulid_installed():
        state["pulid_missing"] = True
        return state
    seconds, measured = seconds_per_shot()
    state.update({"available": True, "seconds_per_shot": seconds, "measured_here": measured,
                  "default_shots": DEFAULT_SHOTS})
    return state


def face_photo_for(subject, route: Dict[str, Any], use_lora: bool,
                   face_from_photos: bool = True) -> Optional[str]:
    """The photo whose face this Generate keeps, or None to draw from the description."""
    if not face_from_photos or not _route_can_use_it(route, use_lora):
        return None
    photos = reference_photos(subject)
    if not photos or not pulid_installed():
        return None
    return pick_face_photo(photos, _samples_root() / str(subject.id))


def _photo_set_key(photos: List[str]) -> str:
    parts = []
    for p in sorted(os.path.abspath(x) for x in photos):
        st = os.stat(p)
        parts.append(f"{p}:{st.st_size}:{st.st_mtime_ns}")
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()


def _pixels(path: str) -> int:
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.width * im.height
    except Exception:  # noqa: BLE001 - an unreadable photo simply counts as smallest
        return 0


def _largest_photo(photos: List[str]) -> str:
    """The photo with the most pixels; the earlier one on a tie."""
    return max(photos, key=_pixels)


def pick_face_photo(photos: List[str], cache_dir: Optional[Path] = None) -> str:
    """The most typical of ``photos`` (see the module docstring); the largest
    one when they cannot be scored."""
    if len(photos) < 2:
        return photos[0]
    key = _photo_set_key(photos)
    cache = Path(cache_dir) / _CHOICE_FILE if cache_dir else None
    if cache is not None:
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if saved.get("key") == key and saved.get("photo") in photos:
                return saved["photo"]
        except (OSError, ValueError, AttributeError):
            pass
    from backend.services.likeness_score import score_photos_against_others
    scores = score_photos_against_others(photos)
    scored = [(s, p) for s, p in zip(scores or [], photos) if s is not None]
    if not scored:
        largest = _largest_photo(photos)
        logger.info("Cast face from photos: photos could not be scored; using the largest, %s",
                    os.path.basename(largest))
        return largest
    best_score, best = max(scored, key=lambda sp: sp[0])
    logger.info("Cast face from photos: %s (score %.3f against the others)",
                os.path.basename(best), best_score)
    if cache is not None:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"key": key, "photo": best, "scores": scores}),
                             encoding="utf-8")
        except OSError as e:
            logger.warning("Cast face from photos: could not keep the choice: %s", e)
    return best


def seconds_per_shot() -> tuple[float, bool]:
    """(seconds one face-from-photos shot takes, measured on this machine?)."""
    try:
        times = json.loads((_samples_root() / _TIMES_FILE).read_text(encoding="utf-8"))
        times = [float(t) for t in times if float(t) > 0]
        if times:
            return round(sum(times) / len(times), 1), True
    except (OSError, ValueError, TypeError):
        pass
    return float(FALLBACK_SECONDS_PER_SHOT), False


def record_shot_seconds(seconds: float) -> None:
    """Keep the time one face shot took, for the next time line."""
    path = _samples_root() / _TIMES_FILE
    try:
        times = json.loads(path.read_text(encoding="utf-8"))
        times = [float(t) for t in times][-(_KEEP_TIMES - 1):]
    except (OSError, ValueError, TypeError):
        times = []
    times.append(round(float(seconds), 1))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(times), encoding="utf-8")
    except OSError as e:
        logger.warning("Cast face from photos: could not keep the shot time: %s", e)
