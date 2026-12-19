"""The LoRAs and text encoder a person picked for a video's clips.

Music Video, Film Crew and Long Take keep the choice in their settings JSON
(``video_adapters``, ``video_text_encoder``) and may render with more than one
video model (a music video's singer cuts use their own). Which picks reach a
given model is read from the registry, the way the Video page filters them: a
LoRA or encoder names its models in ``applies_to``, ``adapter: False`` is never
offered, and a LoRA a speed profile owns belongs to that profile.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

ADAPTERS_KEY = "video_adapters"
ENCODER_KEY = "video_text_encoder"
MAX_ADAPTERS = 8


def _registry() -> dict:
    """The video model registry, holding the person's LoRAs and text encoders
    as their catalog file has them now: another backend process may have
    added or removed one since this one started."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    try:
        from backend.services.user_video_models import sync_user_catalog
        sync_user_catalog()
    except Exception:  # noqa: BLE001 - a stale registry still answers
        pass
    return VIDEO_MODEL_REGISTRY


def clean_adapters(value: Any) -> list:
    """``[{"id", "strength"?}]`` from what a request sent (ids or dicts).

    Raises ValueError with a sentence for the person when the shape is wrong.
    A repeated id keeps its first entry."""
    if value in (None, "", [], ()):
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{ADAPTERS_KEY} must be a list of LoRAs")
    out, seen = [], set()
    for raw in value:
        if isinstance(raw, str):
            aid, strength = raw.strip(), None
        elif isinstance(raw, dict):
            aid = str(raw.get("id") or "").strip()
            strength = raw.get("strength")
        else:
            raise ValueError(f"{ADAPTERS_KEY} must be a list of LoRAs")
        if not aid:
            raise ValueError(f"every entry of {ADAPTERS_KEY} needs an id")
        if aid in seen:
            continue
        seen.add(aid)
        row = {"id": aid}
        if strength is not None:
            if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not (0 < float(strength) <= 2):
                raise ValueError(f"the strength of {aid} must be a number above 0 and at most 2")
            row["strength"] = float(strength)
        out.append(row)
    if len(out) > MAX_ADAPTERS:
        raise ValueError(f"at most {MAX_ADAPTERS} LoRAs can be stacked on a clip")
    return out


def _registry_id(ref: str, kind: str) -> str:
    """The registry id a person's ``ref`` names: an id as written, else the
    one entry of ``kind`` ("lora" or "encoder") with that name, case ignored.
    Anything else is returned as written, for ``problem`` to refuse by name."""
    VIDEO_MODEL_REGISTRY = _registry()
    if ref in VIDEO_MODEL_REGISTRY:
        return ref
    named = [mid for mid, entry in VIDEO_MODEL_REGISTRY.items()
             if entry.get("type") == kind and str(entry.get("name") or "").strip().lower() == ref.lower()]
    return named[0] if len(named) == 1 else ref


def adapters_from_refs(refs: Any) -> list:
    """``[{"id", "strength"?}]`` from what a chat, CLI or MCP request wrote: a
    list, or one comma-separated string, of LoRA ids or names, each optionally
    followed by ``:strength`` ("user-film-grain:0.5"). Raises ValueError with a
    sentence for the person when an entry cannot be read."""
    if refs in (None, "", [], ()):
        return []
    if isinstance(refs, str):
        refs = [part for part in refs.split(",")]
    if not isinstance(refs, (list, tuple)):
        raise ValueError("loras must be a list of LoRA ids or names")
    rows = []
    for raw in refs:
        if isinstance(raw, dict):
            rows.append({**raw, "id": _registry_id(str(raw.get("id") or "").strip(), "lora")})
            continue
        text = str(raw or "").strip()
        if not text:
            continue
        strength = None
        head, sep, tail = text.rpartition(":")
        if sep:
            try:
                strength = float(tail)
                text = head.strip()
            except ValueError:
                strength = None
        row = {"id": _registry_id(text, "lora")}
        if strength is not None:
            row["strength"] = strength
        rows.append(row)
    return clean_adapters(rows)


def encoder_from_ref(ref: Any) -> str:
    """The text encoder id a request's ``ref`` (an id or a name) names, or ""."""
    text = str(ref or "").strip()
    return _registry_id(text, "encoder") if text else ""


def _applies(entry: dict, model: str) -> bool:
    return entry.get("adapter") is not False and model in (entry.get("applies_to") or [])


def adapters_for(model: str, picks: Iterable) -> list:
    """The picks that are LoRAs for ``model``, in the order they were picked."""
    from backend.services.video_model_registry import speed_profile_loras
    VIDEO_MODEL_REGISTRY = _registry()
    owned = speed_profile_loras(model)
    out = []
    for row in picks or []:
        aid = row if isinstance(row, str) else (row or {}).get("id")
        entry = VIDEO_MODEL_REGISTRY.get(aid or "") or {}
        if entry.get("type") == "lora" and _applies(entry, model) and aid not in owned:
            out.append({"id": aid} if isinstance(row, str) else dict(row))
    return out


def text_encoder_for(model: str, encoder_id: Optional[str]) -> Optional[str]:
    """``encoder_id`` when it is a text encoder the person added for ``model``."""
    VIDEO_MODEL_REGISTRY = _registry()
    eid = (encoder_id or "").strip()
    entry = VIDEO_MODEL_REGISTRY.get(eid) or {}
    if eid and entry.get("type") == "encoder" and entry.get("user") and model in (entry.get("applies_to") or []):
        return eid
    return None


def problem(adapters: Any, encoder_id: Any, models: Iterable[str]) -> Optional[str]:
    """Why a choice cannot be saved for a video that renders with ``models``,
    in a sentence for the person, or None. Each pick must be installed and made
    for at least one of the models."""
    from backend.services.video_model_registry import is_model_installed
    VIDEO_MODEL_REGISTRY = _registry()
    models = [m for m in models if m]
    names = ", ".join((VIDEO_MODEL_REGISTRY.get(m) or {}).get("name") or m for m in models) or "this video's model"
    try:
        picks = clean_adapters(adapters)
    except ValueError as e:
        return str(e)
    for row in picks:
        entry = VIDEO_MODEL_REGISTRY.get(row["id"]) or {}
        label = entry.get("name") or row["id"]
        if entry.get("type") != "lora":
            return f"'{row['id']}' is not a video LoRA"
        if not any(adapters_for(m, [row]) for m in models):
            return f"{label} is not a LoRA for {names}"
        if not is_model_installed(row["id"]):
            return f"{label} is not installed. Open Manage Video Models to download it."
    if encoder_id not in (None, ""):
        if not isinstance(encoder_id, str):
            return f"{ENCODER_KEY} must be a text encoder id"
        entry = VIDEO_MODEL_REGISTRY.get(encoder_id.strip()) or {}
        label = entry.get("name") or encoder_id
        if not any(text_encoder_for(m, encoder_id) for m in models):
            return f"{label} is not a text encoder you added for {names}"
        if not is_model_installed(encoder_id.strip()):
            return f"{label} is not installed. Open Manage Video Models to download it."
    return None


def store(settings: dict, adapters: Any, encoder_id: Any) -> dict:
    """Write a checked choice into ``settings``; an empty one removes its key,
    so a video with nothing picked keeps the settings it would have had."""
    picks = clean_adapters(adapters)
    if picks:
        settings[ADAPTERS_KEY] = picks
    else:
        settings.pop(ADAPTERS_KEY, None)
    eid = (encoder_id or "").strip() if isinstance(encoder_id, str) else ""
    if eid:
        settings[ENCODER_KEY] = eid
    else:
        settings.pop(ENCODER_KEY, None)
    return settings


def effective(settings: Optional[dict], model: str, override: Any = None) -> dict:
    """``{"adapters": [...], "text_encoder": id}`` for one clip on ``model``,
    holding only what is set. ``override`` is a cut's or shot's own LoRA list
    (None: the video's); the text encoder is always the video's."""
    s = settings or {}
    picks = s.get(ADAPTERS_KEY) if override is None else override
    out = {}
    adapters = adapters_for(model, picks if isinstance(picks, (list, tuple)) else [])
    if adapters:
        out["adapters"] = adapters
    encoder = text_encoder_for(model, s.get(ENCODER_KEY))
    if encoder:
        out["text_encoder"] = encoder
    return out
