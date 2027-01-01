# backend/services/media_recipe.py
# What a generated file was made with, read back from the records the
# generators already keep: the Document's metadata (output_registration
# register_file) and, for batch work, the batch's saved retry settings.
#
# A recipe is plain data for the Media page's details view:
#   kind      image | infographic | video | song | sound | file
#   media     image | video | audio | other (how to preview it)
#   prompt    what was asked for; rewritten_prompt when a rewrite replaced it
#   rows      [{key, value}] the settings, labelled by the page from `key`
#   regenerate {available, same_seed, reason}  one more, through its own queue
#   adjust    {path, query} the page that made it, opened pre-filled
#
# Which page owns which kind lives in ADJUST_PAGES, so a new generator is a
# row there and a reader below, not another branch in the page.

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.utils.clock import iso_local

logger = logging.getLogger(__name__)

ADJUST_PAGES = {
    "image": "/batch-images",
    "infographic": "/infographic",
    "video": "/video",
    "song": "/audio",
    "sound": "/audio",
}


def _meta_of(doc) -> Dict[str, Any]:
    raw = getattr(doc, "file_metadata", None)
    if not raw:
        return {}
    try:
        meta = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except (TypeError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _row(rows: List[Dict[str, Any]], key: str, value: Any) -> None:
    if value is None or value == "" or value == []:
        return
    rows.append({"key": key, "value": value})


def _size(width: Any, height: Any) -> Optional[str]:
    return f"{width}x{height}" if width and height else None


def _image_batch(batch_id: Optional[str]):
    """The image batch's saved status (with per-image results), or None."""
    if not batch_id:
        return None
    try:
        from backend.services.batch_image_generator import get_batch_image_generator
        return get_batch_image_generator().find_batch_status(batch_id, include_results=False)
    except Exception as e:  # noqa: BLE001 — a recipe without its batch still shows the file's own record
        logger.debug("Image batch %s not readable: %s", batch_id, e)
        return None


def _render_seconds(doc, meta: Dict[str, Any], batch_id: Optional[str]) -> Optional[float]:
    """How long the picture took to render, in seconds, or None.

    Pictures registered since the file records it carry ``generation_time``;
    for older ones it is read from the batch's own result for the same file.
    """
    value = meta.get("generation_time")
    if value is None and batch_id:
        try:
            from backend.services.batch_image_generator import get_batch_image_generator
            status = get_batch_image_generator().find_batch_status(batch_id, include_results=True)
            name = Path(doc.filename or "").name
            for r in (getattr(status, "results", None) or []):
                if getattr(r, "success", False) and r.image_path and Path(r.image_path).name == name:
                    value = r.generation_time
                    break
        except Exception as e:  # noqa: BLE001 — no render time is shown then
            logger.debug("Render time of %s not readable: %s", batch_id, e)
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return round(seconds, 1) if seconds > 0 else None


def _base(doc, kind: str, media: str) -> Dict[str, Any]:
    return {
        "kind": kind,
        "media": media,
        "document_id": doc.id,
        "title": doc.filename,
        "url": f"/api/files/document/{doc.id}/download",
        "created_at": iso_local(getattr(doc, "uploaded_at", None)),
        "batch_id": None,
        "item_id": None,
        "prompt": "",
        "rewritten_prompt": None,
        "rows": [],
        "regenerate": {"available": False, "same_seed": False, "reason": None},
        "adjust": None,
    }


def _media_of(filename: str) -> str:
    ext = (filename or "").rsplit(".", 1)[-1].lower()
    if ext in ("png", "jpg", "jpeg", "webp", "gif", "bmp"):
        return "image"
    if ext in ("mp4", "webm", "mov", "mkv"):
        return "video"
    if ext in ("wav", "mp3", "flac", "ogg", "m4a"):
        return "audio"
    return "other"


# -- documents ---------------------------------------------------------------

def recipe_for_document(document_id: int) -> Optional[Dict[str, Any]]:
    """The recipe of a Library document, or None when there is no such document."""
    from backend.models import Document, db

    doc = db.session.get(Document, document_id)
    if doc is None:
        return None
    meta = _meta_of(doc)
    source = meta.get("source")
    if source == "infographic":
        return _infographic_recipe(doc, meta)
    if source == "batch_generation" and meta.get("batch_id") and _media_of(doc.filename) == "image":
        return _image_recipe(doc, meta)
    if meta.get("batch_id") and _media_of(doc.filename) == "video":
        item_id = _clip_item_of(doc)
        clip = recipe_for_clip(meta["batch_id"], item_id) if item_id else None
        if clip is not None:
            clip["document_id"] = doc.id
            clip["url"] = f"/api/files/document/{doc.id}/download"
            return clip
    if _media_of(doc.filename) == "audio" and (meta.get("backend") or source == "music_generation"):
        return _audio_recipe(doc, meta)
    recipe = _base(doc, "file", _media_of(doc.filename))
    # No settings to run again, but the file may still say what it was asked for.
    recipe["prompt"] = str(meta.get("original_prompt") or meta.get("prompt") or "")
    recipe["regenerate"]["reason"] = "no_settings"
    return recipe


def _clip_item_of(doc) -> Optional[str]:
    """The batch item a clip document belongs to: its folder in
    <batch>/<item>/videos/<clip>."""
    parts = (doc.path or "").replace("\\", "/").split("/")
    return parts[-3] if len(parts) >= 3 and parts[-2] == "videos" else None


# -- one row of the Library listing ------------------------------------------

_clip_prompts: Dict[str, Any] = {}


def _clip_prompt(batch_id: str, item_id: Optional[str]) -> str:
    """What a video batch item was asked for, read from the batch's metadata
    and kept until that file changes."""
    from pathlib import Path
    from backend.config import UPLOAD_DIR
    from backend.services.output_registration import BATCH_METADATA_FILE, find_batch_dir

    batch_dir = find_batch_dir(Path(UPLOAD_DIR) / "Videos", batch_id)
    if batch_dir is None:
        return ""
    meta_file = batch_dir / BATCH_METADATA_FILE
    try:
        mtime = meta_file.stat().st_mtime_ns
    except OSError:
        return ""
    cached = _clip_prompts.get(batch_id)
    if cached is None or cached[0] != mtime:
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        rd = data.get("retry_data") or {}
        ids = list(rd.get("item_ids") or [])
        prompts = list(rd.get("prompts") or [])
        by_item = {i: prompts[n] for n, i in enumerate(ids) if n < len(prompts) and prompts[n]}
        fallback = rd.get("prompt") or (data.get("metadata") or {}).get("display_name") or ""
        cached = (mtime, by_item, fallback)
        _clip_prompts[batch_id] = cached
    return cached[1].get(item_id) or cached[2]


def _short(text: Any, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text[:limit] + ("…" if len(text) > limit else "")


def media_row(doc) -> Dict[str, Any]:
    """A Library document's light fields plus what a media view shows: kind,
    a title, the prompt it was made from, model, duration and size."""
    from backend.services.song_recipe import audio_title

    row = doc.to_dict_light()
    meta = _meta_of(doc)
    media = _media_of(doc.filename)
    prompt = ""
    duration = None
    if media == "image":
        prompt = meta.get("original_prompt") or meta.get("prompt") or meta.get("title") or ""
    elif media == "video":
        if meta.get("batch_id"):
            prompt = _clip_prompt(meta["batch_id"], _clip_item_of(doc))
        prompt = prompt or meta.get("prompt") or ""
        duration = meta.get("duration_s")
    elif media == "audio":
        prompt = audio_title(meta)
        duration = meta.get("actual_duration_s") or meta.get("requested_duration_s") or meta.get("duration_s")
    width = height = None
    dims = str(meta.get("dimensions") or "")
    if "x" in dims:
        w, _, h = dims.partition("x")
        if w.isdigit() and h.isdigit():
            width, height = int(w), int(h)
    row.update({
        "media": media,
        "source": meta.get("source"),
        "title": _short(prompt, 90) or doc.filename,
        "prompt": _short(prompt, 200),
        "model": meta.get("model_used") or meta.get("model") or meta.get("backend"),
        "duration_s": duration,
        "width": width,
        "height": height,
    })
    return row


def _image_recipe(doc, meta: Dict[str, Any]) -> Dict[str, Any]:
    recipe = _base(doc, "image", "image")
    batch_id = meta.get("batch_id")
    recipe["batch_id"] = batch_id
    recipe["prompt"] = meta.get("original_prompt") or ""
    recipe["rewritten_prompt"] = meta.get("rewritten_prompt")
    batch = _image_batch(batch_id)
    rd = (getattr(batch, "retry_data", None) or {}) if batch else {}
    params = rd.get("params") or {}
    cfg = params.get("ui_config") or {}

    rows = recipe["rows"]
    _row(rows, "model", meta.get("model_used") or params.get("model"))
    _row(rows, "seed", meta.get("seed_used"))
    _row(rows, "size", meta.get("dimensions"))
    _row(rows, "steps", meta.get("steps"))
    _row(rows, "guidance", meta.get("guidance"))
    _row(rows, "render_time", _render_seconds(doc, meta, batch_id))
    _row(rows, "style", meta.get("style"))
    _row(rows, "negative_prompt", cfg.get("negativePrompt") or None)
    preset = cfg.get("selectedPreset") or params.get("content_preset")
    _row(rows, "preset", None if preset in (None, "auto") else preset)
    if cfg.get("castSubjectIds"):
        _row(rows, "cast", len(cfg["castSubjectIds"]))
    _row(rows, "lora_strength", meta.get("lora_strength"))
    if cfg.get("directorEnabled") or params.get("director_mode"):
        _row(rows, "director", True)
    _row(rows, "batch", batch_id)

    if rd:
        recipe["regenerate"] = {"available": True, "same_seed": meta.get("seed_used") is not None, "reason": None}
    else:
        recipe["regenerate"]["reason"] = "no_batch_settings"
    recipe["adjust"] = {"path": ADJUST_PAGES["image"], "query": {"retry": batch_id, "doc": doc.id}} if rd else None
    return recipe


def _infographic_recipe(doc, meta: Dict[str, Any]) -> Dict[str, Any]:
    recipe = _base(doc, "infographic", "image")
    batch_id = meta.get("batch_id")
    spec = meta.get("infographic") or {}
    recipe["batch_id"] = batch_id
    recipe["prompt"] = meta.get("original_prompt") or meta.get("prompt") or ""
    batch = _image_batch(batch_id) if batch_id else None
    rd = (getattr(batch, "retry_data", None) or {}) if batch else {}
    model = (rd.get("params") or {}).get("model") or meta.get("model")
    seed = meta.get("seed_used", meta.get("seed"))

    rows = recipe["rows"]
    _row(rows, "model", _infographic_model_name(model))
    _row(rows, "seed", seed)
    _row(rows, "size", meta.get("dimensions") or _size(meta.get("width"), meta.get("height")))
    _row(rows, "steps", meta.get("steps"))
    _row(rows, "style", spec.get("style"))
    _row(rows, "aspect", spec.get("aspect"))
    _row(rows, "title", spec.get("title"))
    _row(rows, "callouts", spec.get("callouts"))
    _row(rows, "footer", spec.get("footer"))
    _row(rows, "hashtags", [f"#{h}" for h in spec.get("hashtags") or []])
    _row(rows, "batch", batch_id)

    if model and recipe["prompt"]:
        recipe["regenerate"] = {"available": True, "same_seed": seed is not None, "reason": None}
    else:
        recipe["regenerate"]["reason"] = "no_settings"
    query = {"retry": batch_id, "doc": doc.id} if batch_id and rd else {"doc": doc.id}
    recipe["adjust"] = {"path": ADJUST_PAGES["infographic"], "query": query}
    return recipe


def _infographic_model_name(model_id: Optional[str]) -> Optional[str]:
    if not model_id:
        return None
    try:
        from backend.services.infographic_generator import get_infographic_generator
        names = {row["id"]: row["name"] for row in get_infographic_generator().models()}
        return names.get(model_id, model_id)
    except Exception:  # noqa: BLE001 — the id still says which model
        return model_id


def _audio_recipe(doc, meta: Dict[str, Any]) -> Dict[str, Any]:
    """Songs, sound effects and voice clips (backend/services/song_recipe.py)."""
    from backend.services.song_recipe import audio_recipe
    return audio_recipe(_base(doc, "song", "audio"), meta)


def list_audio(limit: int = 60) -> List[Dict[str, Any]]:
    """The newest songs and sound effects in the Library, for the Media page:
    [{document_id, kind, title, model, duration_s, created_at, url}]."""
    from sqlalchemy import or_

    from backend.models import Document, Folder
    from backend.services.song_recipe import audio_kind, audio_title

    rows: List[Dict[str, Any]] = []
    # A song filed in the Audio folder from outside the uploads folder keeps
    # its real path, so the folder is matched as well as the path.
    audio_folders = Folder.query.with_entities(Folder.id).filter(
        or_(Folder.path == "Audio", Folder.path.like("Audio/%")))
    # Voice clips share the folder, so read past them to fill the list.
    query = (Document.query.filter(or_(Document.path.like("Audio/%"),
                                       Document.folder_id.in_(audio_folders)))
             .order_by(Document.uploaded_at.desc()).limit(max(1, limit) * 4))
    for doc in query:
        if _media_of(doc.filename) != "audio":
            continue
        meta = _meta_of(doc)
        kind = audio_kind(meta)
        if kind not in ("song", "sound"):
            continue
        rows.append({
            "document_id": doc.id,
            "kind": kind,
            "title": audio_title(meta) or doc.filename,
            "model": meta.get("model") or meta.get("backend"),
            "duration_s": meta.get("requested_duration_s") or meta.get("duration_s"),
            "created_at": iso_local(doc.uploaded_at),
            "url": f"/api/files/document/{doc.id}/download",
        })
        if len(rows) >= limit:
            break
    return rows


# -- video clips ---------------------------------------------------------------

def recipe_for_clip(batch_id: str, item_id: str) -> Optional[Dict[str, Any]]:
    """The recipe of one clip of a video batch, or None when it is unknown."""
    from backend.services.batch_video_generator import get_batch_video_generator

    gen = get_batch_video_generator()
    status = gen.get_batch_status(batch_id)
    if status is None:
        return None
    result = next((r for r in status.results or [] if r.item_id == item_id), None)
    if result is None:
        return None
    rd = status.retry_data or {}
    params = rd.get("params") or {}
    ids = list(rd.get("item_ids") or [])
    index = ids.index(item_id) if item_id in ids else None
    meta = result.metadata or {}

    if rd.get("mode") == "image":
        prompt = rd.get("prompt") or ""
        images = rd.get("image_paths") or []
        start_image = images[index] if index is not None and index < len(images) else None
    else:
        prompts = rd.get("prompts") or []
        prompt = prompts[index] if index is not None and index < len(prompts) else ""
        start_image = None

    frames = (meta.get("quality") or {}).get("frames") or {}
    recipe = {
        "kind": "video",
        "media": "video",
        "document_id": None,
        "title": (status.metadata or {}).get("display_name") or batch_id,
        "url": None,  # the page builds it from the clip's path, as the Videos section does
        "created_at": iso_local(status.start_time),
        "batch_id": batch_id,
        "item_id": item_id,
        "prompt": prompt,
        "rewritten_prompt": meta.get("director_prompt") or meta.get("enhanced_prompt"),
        "rows": [],
        "regenerate": {"available": False, "same_seed": False, "reason": None},
        "adjust": None,
    }
    rows = recipe["rows"]
    seed = meta.get("seed", params.get("seed"))
    _row(rows, "model", _video_model_name(params.get("model")))
    _row(rows, "seed", seed)
    _row(rows, "size", _size(frames.get("width"), frames.get("height")) or _size(params.get("width"), params.get("height")))
    _row(rows, "frames", params.get("duration_frames"))
    _row(rows, "fps", params.get("fps"))
    _row(rows, "duration_s", frames.get("duration_s"))
    steps, guidance = _video_sampling(params, meta)
    _row(rows, "steps", steps)
    _row(rows, "guidance", guidance)
    _row(rows, "speed_profile", params.get("speed_profile"))
    _row(rows, "prompt_style", params.get("prompt_style"))
    _row(rows, "negative_prompt", params.get("negative_prompt"))
    _row(rows, "lora", params.get("lora_name"))
    _row(rows, "start_image", start_image.rsplit("/", 1)[-1] if start_image else None)
    _row(rows, "batch", batch_id)

    if index is not None and rd.get("mode") in ("text", "image"):
        recipe["regenerate"] = {"available": True, "same_seed": seed is not None, "reason": None}
    else:
        recipe["regenerate"]["reason"] = "no_batch_settings"
    if rd:
        recipe["adjust"] = {"path": ADJUST_PAGES["video"], "query": {"retry": batch_id, "clip": item_id}}
    return recipe


def _video_sampling(params: Dict[str, Any], meta: Optional[Dict[str, Any]] = None) -> tuple:
    """(steps, guidance) a clip was sampled with: read from its graph when the
    clip recorded it, worked out from the batch's settings for an older clip."""
    meta = meta or {}
    ran = meta.get("sampling") or {}
    if ran.get("steps"):
        steps = ran["steps"]
        return steps[0] if len(steps) == 1 else " + ".join(map(str, steps)), ran.get("cfg")
    try:
        from backend.services.video_render_limits import asked_sampling
        steps, guidance = asked_sampling(params)
    except Exception:  # noqa: BLE001 — the saved request still says what was asked for
        logger.warning("Could not work out the sampling of %s", params.get("model"), exc_info=True)
        steps, guidance = params.get("num_inference_steps"), params.get("guidance_scale")
    # A lip-sync clip records its step count itself.
    return meta.get("steps") or steps, guidance


def _video_model_name(model_id: Optional[str]) -> Optional[str]:
    if not model_id:
        return None
    try:
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
        return (VIDEO_MODEL_REGISTRY.get(model_id) or {}).get("name") or model_id
    except Exception:  # noqa: BLE001 — the id still says which model
        return model_id
