"""User-added video models — same registry shape as the shipped catalog.

Hugging Face URLs parse to {hf_repo, src}; Install reuses the existing
hf_hub_download plan. Entries persist in data/user_video_models.json (gitignored)
and register into VIDEO_MODEL_REGISTRY at load so ComfyUI loaders and the
Video Gen selector see them. Shipped ids are never written here.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path

from backend.services.user_model_families import (
    DuplicateUserModel,
    find_duplicate,
    inspect_hf_repo,
    match_families,
    parse_hf_url,
    sanitize_repo_src,
)

logger = logging.getLogger(__name__)

USER_MODEL_PREFIX = "user-"
# The strength an added video LoRA renders at when a request names none. Not yet
# measured against 1.0 on a Wan 2.2 LoRA; record that comparison here when it is run.
DEFAULT_ADAPTER_STRENGTH = 0.7
WEIGHT_SUFFIXES = (".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".bin")
_CATALOG_LOCK = threading.Lock()
# Tests point this at a temp file. None → data/user_video_models.json.
_CATALOG_PATH_OVERRIDE = None
ROLES = ("lora", "generation", "encoder")

# Per-model tuning a clone renders wrongly without (a 5B clone took the 14B's
# guidance, a 14B clone ran without the VRAM reserve its template measured).
# Copied at the add, and filled in from the template when a catalog written
# before they were copied is loaded.
_LIKE_TUNING_KEYS = (
    "cfg_when_unset",
    "output_alignment",
    "comfyui_reserve_vram_gb",
    "short_side",
    "frame_snap",
    "frame_caps_by_area",
    "attention",
    "speed_profiles",
)

# Capability keys copied when the add is "a generation model like X".
_LIKE_GENERATION_KEYS = (
    "type",
    "local_subdir",
    "requires",
    "dimension_alignment",
    "max_pixel_area",
    "aspect_ratios",
    "min_steps",
    "default_steps",
    "native_fps",
    "max_frames",
    "modes",
    "cfg",
    "audio_out",
    "audio_in",
    "frame_rule",
    "min_vram_gb",
    "vram_mb",
    "min_comfyui",
    *_LIKE_TUNING_KEYS,
)


def user_catalog_path() -> Path:
    if _CATALOG_PATH_OVERRIDE is not None:
        return Path(_CATALOG_PATH_OVERRIDE)
    root = os.environ.get("GUAARDVARK_ROOT", ".")
    return Path(root) / "data" / "user_video_models.json"


def is_user_model_id(model_id: str) -> bool:
    return str(model_id or "").startswith(USER_MODEL_PREFIX)


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:48] or "model")


def unique_user_id(stem: str, taken: set | None = None) -> str:
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    taken = set(taken or ()) | set(VIDEO_MODEL_REGISTRY)
    base = USER_MODEL_PREFIX + _slug(stem)
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def suggest_role_and_like(files: list, src: str | None = None, hf_repo: str = "") -> tuple[str | None, str | None]:
    """Guess LoRA vs encoder vs generation and a shipped family template from filenames."""
    matches = match_families(
        domain="video", files=files, src=src, hf_repo=hf_repo or "", has_model_index=False,
    )
    wired = [m for m in matches if m.get("wired")]
    if not wired:
        return None, None
    top = wired[0]
    return top.get("role"), top.get("like")


# A repo listing more weight files than this is not read file by file.
HEADER_PREVIEW_MAX_FILES = 6


def _headers_say_lora(hf_repo: str, revision: str, files: list, src: str | None) -> bool:
    """True when the pasted file, or every weight file listed, is an adapter
    by its header on the Hub. An unread header counts as not one."""
    from backend.services import text_encoder_check as te_check
    names = [src] if src else [f.get("src") or "" for f in files]
    names = [n for n in names if n.lower().endswith(".safetensors")]
    if not names or len(names) > HEADER_PREVIEW_MAX_FILES or (not src and len(names) != len(files)):
        return False
    for name in names:
        tensors = te_check.hf_tensors(hf_repo, name, revision)
        if not tensors or te_check.classify(tensors) != "lora":
            return False
    return True


def preview_hf_url(url: str, *, read_headers: bool = True) -> dict:
    """Parse a paste and list the repo's weight files. Does not download.

    With ``read_headers``, a paste whose names read as a model is checked
    against its file header: a LoRA named for its style alone ("city.safetensors")
    is suggested as a LoRA, not as a model to render with."""
    inspected = inspect_hf_repo(url)

    def _matches(role: str | None = None) -> list:
        return match_families(
            domain="video",
            files=inspected["files"],
            src=inspected.get("src"),
            hf_repo=inspected["hf_repo"],
            has_model_index=inspected.get("has_model_index") or False,
            pipeline_tag=inspected.get("pipeline_tag"),
            index_class=inspected.get("index_class"),
            role=role,
        )

    matches = _matches()
    top_wired = next((m for m in matches if m.get("wired")), None)
    if (read_headers and top_wired and top_wired.get("role") == "generation"
            and not any(not m.get("wired") for m in matches) and not inspected.get("has_model_index")
            and not top_wired.get("shipped")
            and _headers_say_lora(inspected["hf_repo"], inspected.get("revision") or "main",
                                  inspected["files"], inspected.get("src"))):
        as_lora = _matches("lora")
        if any(m.get("wired") and m.get("role") == "lora" for m in as_lora):
            matches = as_lora
    wired = [m for m in matches if m.get("wired")]
    unwired = [m for m in matches if not m.get("wired")]
    top = (unwired or wired or [None])[0]
    warnings = list(inspected.get("warnings") or [])
    if top and top.get("shipped"):
        warnings.append(
            f"This file is the shipped model '{top['label']}'. "
            "Install it from the model list instead of adding a copy."
        )
    return {
        "hf_repo": inspected["hf_repo"],
        "revision": inspected.get("revision") or "main",
        "src": inspected.get("src"),
        "files": inspected["files"],
        "gated": inspected.get("gated") or False,
        "truncated": inspected.get("truncated") or False,
        "license": inspected.get("license"),
        "token_present": inspected.get("token_present") or False,
        "pipeline_tag": inspected.get("pipeline_tag"),
        "index_class": inspected.get("index_class"),
        "warnings": warnings,
        "matches": matches,
        "suggested_role": (top or {}).get("role") if top and top.get("wired") else None,
        "suggested_like": (top or {}).get("like") if top and top.get("wired") else None,
        "unwired": unwired[0] if unwired else None,
    }


def _read_catalog() -> dict:
    path = user_catalog_path()
    if not path.exists():
        return {"models": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        logger.error("user video catalog unreadable (%s): %s", path, e)
        return {"models": {}}
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, dict):
        return {"models": {}}
    return {"models": models}


def _write_catalog(catalog: dict) -> None:
    path = user_catalog_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(catalog, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def _dst_for_generation_file(src: str, expert: str | None, like_entry: dict) -> str:
    name = Path(src).name
    like_type = like_entry.get("type")
    dsts = [f.get("dst") or "" for f in like_entry.get("files") or []]
    moe = any("HighNoise" in d for d in dsts) and any("LowNoise" in d for d in dsts)
    if moe or (like_type == "wan" and expert in ("high", "low")):
        tag = expert or (
            "high" if any(t in src.lower() for t in ("highnoise", "high_noise", "high_lighting", "_high_"))
            else "low" if any(t in src.lower() for t in ("lownoise", "low_noise", "low_lighting", "_low_"))
            else None
        )
        if tag == "high":
            return f"HighNoise/{name}"
        if tag == "low":
            return f"LowNoise/{name}"
    return name


def build_user_entry(
    *,
    role: str,
    like_id: str,
    hf_repo: str,
    files: list,
    name: str | None = None,
    model_id: str | None = None,
    description: str | None = None,
    revision: str = "main",
    known_files: list | None = None,
) -> tuple[str, dict]:
    """Build a registry entry cloned from a shipped template. Does not register.

    Roles: ``lora`` stacks on a generation model, ``generation`` is another UNET
    cloned from a shipped family, ``encoder`` swaps in for the text encoder a
    generation model ships with (its CLIPLoader file). An encoder entry keeps the
    companion's ``type: encoder`` and ``local_subdir`` so Install writes it next
    to the shipped one, and names what it stands in for in ``replaces``.
    """
    from backend.services.video_model_registry import (
        VIDEO_MODEL_REGISTRY,
        GENERATION_TYPES,
        LORA_STACK_TYPES,
        TEXT_ENCODER_SWAP_TYPES,
        shipped_encoder_for,
    )

    like = VIDEO_MODEL_REGISTRY.get(like_id)
    if not like:
        raise ValueError(f"Unknown template '{like_id}'. Pick a shipped model this file is like.")
    if role not in ROLES:
        raise ValueError(
            "Role must be 'lora' (adapter on a model), 'generation' (another UNET like a shipped one) "
            "or 'encoder' (a text encoder that replaces the one a model ships with)."
        )
    if not hf_repo or "/" not in hf_repo:
        raise ValueError("hf_repo must be org/repo.")
    if not files:
        raise ValueError("Pick at least one weight file. A whole-repo snapshot is refused.")

    specs = []
    total = 0
    known = None
    if known_files is not None:
        known = {f.get("src") if isinstance(f, dict) else f for f in known_files}
    for item in files:
        src = (item.get("src") if isinstance(item, dict) else None) or ""
        src = sanitize_repo_src(src)
        if known is not None and src not in known:
            raise ValueError(f"'{src}' is not a weight file in that repo.")
        expert = (item.get("expert") if isinstance(item, dict) else None) or None
        size = int((item.get("size") if isinstance(item, dict) else 0) or 0)
        total += size
        if role in ("lora", "encoder"):
            dst = Path(src).name
        else:
            dst = _dst_for_generation_file(src, expert, like)
        specs.append({"src": src, "dst": dst})

    stem = name or Path(specs[0]["src"]).stem
    mid = model_id or unique_user_id(stem)
    if not is_user_model_id(mid):
        raise ValueError(f"User model ids must start with '{USER_MODEL_PREFIX}'.")
    if mid in VIDEO_MODEL_REGISTRY and not is_user_model_id(mid):
        raise ValueError(f"'{mid}' is a shipped model and cannot be replaced.")

    size_gb = round(total / (1024 ** 3), 3) if total else 0.0
    if role == "lora":
        if like.get("type") not in LORA_STACK_TYPES:
            raise ValueError(
                f"{like.get('name') or like_id} does not stack LoRAs; "
                f"that works for {', '.join(LORA_STACK_TYPES)} models."
            )
        entry = {
            "name": name or stem,
            "description": description or f"User LoRA for {like.get('name') or like_id}.",
            "hf_repo": hf_repo,
            "revision": revision or "main",
            "local_subdir": "loras",
            "files": specs,
            "size_gb": size_gb,
            "vram_mb": 0,
            "type": "lora",
            "applies_to": [like_id],
            "strength": DEFAULT_ADAPTER_STRENGTH,
            "user": True,
        }
        return mid, entry

    if role == "encoder":
        if like.get("type") not in TEXT_ENCODER_SWAP_TYPES:
            raise ValueError(
                f"{like.get('name') or like_id} does not take a replacement text encoder yet; "
                f"that works for {', '.join(TEXT_ENCODER_SWAP_TYPES)} models."
            )
        shipped = shipped_encoder_for(like_id)
        shipped_entry = VIDEO_MODEL_REGISTRY.get(shipped) or {}
        if not shipped or not shipped_entry:
            raise ValueError(f"{like.get('name') or like_id} has no text-encoder companion to replace.")
        if len(specs) != 1:
            raise ValueError("A text encoder is one file. Pick the single .safetensors the CLIPLoader should read.")
        # Every generation model in the family that loads the same shipped encoder
        # can use the replacement, not only the one picked as the template.
        applies = sorted(
            mid_ for mid_, e in VIDEO_MODEL_REGISTRY.items()
            if e.get("type") == like.get("type") and shipped_encoder_for(mid_) == shipped
        ) or [like_id]
        entry = {
            "name": name or stem,
            "description": description or f"User text encoder for {like.get('name') or like_id}; replaces {shipped_entry.get('name') or shipped}.",
            "hf_repo": hf_repo,
            "revision": revision or "main",
            "local_subdir": shipped_entry.get("local_subdir") or "text_encoders",
            "files": specs,
            "size_gb": size_gb,
            "vram_mb": 0,
            "type": "encoder",
            "applies_to": applies,
            "replaces": shipped,
            "user": True,
        }
        return mid, entry

    if like.get("type") not in GENERATION_TYPES:
        raise ValueError(f"'{like_id}' is not a generation family a new UNET can clone.")
    moe_like = any("HighNoise" in (f.get("dst") or "") for f in like.get("files") or [])
    if moe_like:
        highs = [s for s in specs if "HighNoise" in s["dst"]]
        lows = [s for s in specs if "LowNoise" in s["dst"]]
        if len(highs) != 1 or len(lows) != 1:
            raise ValueError(
                f"{like.get('name')} is a two-expert model — pick one HighNoise file and one LowNoise file."
            )
    entry = {k: like[k] for k in _LIKE_GENERATION_KEYS if k in like}
    if like.get("hf_repo") == hf_repo and like.get("license"):
        entry["license"] = like["license"]
    entry.update({
        "name": name or stem,
        "description": description or f"User model like {like.get('name') or like_id}.",
        "hf_repo": hf_repo,
        "revision": revision or "main",
        "files": specs,
        "size_gb": size_gb or float(like.get("size_gb") or 0),
        "user": True,
        "like": like_id,
    })
    return mid, entry


def resolve_text_encoder(model_key: str, encoder_id: str | None) -> tuple[str | None, str | None]:
    """Filename the graph's CLIPLoader should read for a user-chosen encoder.

    Returns (None, None) when no swap was asked for, (filename, None) when the
    entry applies to this model and is installed, else (None, message).
    """
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, is_model_installed

    eid = (encoder_id or "").strip()
    if not eid:
        return None, None
    entry = VIDEO_MODEL_REGISTRY.get(eid) or {}
    label = entry.get("name") or eid
    if entry.get("type") != "encoder" or not entry.get("user"):
        return None, f"'{eid}' is not a text encoder you added."
    if model_key not in (entry.get("applies_to") or []):
        return None, f"{label} does not replace the text encoder of this model."
    files = entry.get("files") or []
    filename = files[0].get("dst") if files else None
    if not filename:
        return None, f"{label} has no file."
    if not is_model_installed(eid):
        from backend.services.job_types import RenderErrorKind, RenderFailure
        return None, RenderFailure(
            RenderErrorKind.COMPANION_MISSING,
            f"{label} is not installed. Open Manage Video Models to download it.",
        )
    return filename, None


def add_user_model(**kwargs) -> tuple[str, dict, list]:
    """Validate, persist, and register. Returns (id, entry, verify problems)."""
    from backend.services.video_model_registry import register_video_model, VIDEO_MODEL_REGISTRY

    licence = kwargs.pop("license", None)
    files = kwargs.get("files") or []
    hf_repo = kwargs.get("hf_repo") or ""
    revision = kwargs.get("revision") or "main"
    with _CATALOG_LOCK:
        catalog = _read_catalog()
        dup = find_duplicate(catalog, hf_repo=hf_repo, revision=revision, files=files)
        if dup:
            raise DuplicateUserModel(dup)
        mid, entry = build_user_entry(**kwargs)
        # The model card's license tag (inspect_hf_repo), None when the card
        # has none; a clone of a shipped repo keeps that entry's record.
        entry.setdefault("license", licence)
        if mid in VIDEO_MODEL_REGISTRY and not is_user_model_id(mid):
            raise ValueError(f"'{mid}' is a shipped model and cannot be replaced.")
        problems = register_video_model(mid, entry, replace=is_user_model_id(mid) and mid in VIDEO_MODEL_REGISTRY)
        catalog["models"][mid] = entry
        _write_catalog(catalog)
        _mark_catalog_seen()
        _forget_license_index()
    return mid, entry, problems


def remove_user_model(model_id: str, *, delete_files: bool = False) -> dict:
    """Drop a user catalog entry. Shipped ids raise. Returns what was removed."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, comfyui_models_dir

    if not is_user_model_id(model_id):
        raise ValueError("Only user-added models can be removed. The shipped catalog stays.")
    with _CATALOG_LOCK:
        catalog = _read_catalog()
        entry = catalog["models"].pop(model_id, None) or dict(VIDEO_MODEL_REGISTRY.get(model_id) or {})
        if not entry and model_id not in VIDEO_MODEL_REGISTRY:
            raise KeyError(f"Unknown user model '{model_id}'")
        VIDEO_MODEL_REGISTRY.pop(model_id, None)
        _write_catalog(catalog)
        _mark_catalog_seen()
        _forget_license_index()
    removed_files = []
    skipped_shared = []
    if delete_files and entry:
        still_needed = set()
        for other in VIDEO_MODEL_REGISTRY.values():
            sub = other.get("local_subdir") or ""
            for spec in other.get("files") or []:
                still_needed.add((sub, spec.get("dst")))
        base = comfyui_models_dir() / (entry.get("local_subdir") or "")
        sub = entry.get("local_subdir") or ""
        for spec in entry.get("files") or []:
            dst = spec.get("dst")
            if (sub, dst) in still_needed:
                skipped_shared.append(dst)
                continue
            path = base / dst
            if path.exists() and path.is_file():
                path.unlink()
                removed_files.append(str(path))
    return {
        "id": model_id,
        "name": entry.get("name"),
        "deleted_files": removed_files,
        "kept_shared_files": skipped_shared,
    }


# The catalog file as this process last read or wrote it (False before the first read).
_catalog_seen = False


def _catalog_stamp():
    """What changes when the catalog file is rewritten, or None without one."""
    try:
        st = user_catalog_path().stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def sync_user_catalog() -> bool:
    """Bring this process's registry in line with the catalog file when it was
    rewritten since the last read. True when it was read again.

    The catalog is one file and every backend process (the web server, each
    Celery worker) holds its own registry, so a model or LoRA added or removed
    in one is otherwise unknown to the others until they restart. Costs one stat."""
    if _catalog_seen == _catalog_stamp():
        return False
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
    with _CATALOG_LOCK:
        kept = set((_read_catalog().get("models") or {}))
        for mid in [m for m, e in VIDEO_MODEL_REGISTRY.items() if is_user_model_id(m) and e.get("user") and m not in kept]:
            VIDEO_MODEL_REGISTRY.pop(mid, None)
        load_user_catalog()
    _forget_license_index()
    return True


def _mark_catalog_seen() -> None:
    """This process just wrote the catalog: its registry already matches it."""
    global _catalog_seen
    _catalog_seen = _catalog_stamp()


def load_user_catalog() -> list:
    """Register every persisted user entry. Safe at import; corrupt file is skipped."""
    from backend.services.video_model_registry import register_video_model, VIDEO_MODEL_REGISTRY

    global _catalog_seen
    _catalog_seen = _catalog_stamp()
    catalog = _read_catalog()
    problems = []
    for mid, entry in (catalog.get("models") or {}).items():
        if not is_user_model_id(mid) or not isinstance(entry, dict):
            logger.error("skipping user video catalog id %r — not a user-* entry", mid)
            continue
        if mid in VIDEO_MODEL_REGISTRY and not VIDEO_MODEL_REGISTRY[mid].get("user"):
            logger.error("user catalog id %s collides with a shipped model — skipped", mid)
            continue
        entry = dict(entry)
        like = VIDEO_MODEL_REGISTRY.get(entry.get("like") or "") or {}
        for key in _LIKE_TUNING_KEYS:
            if key in like and key not in entry:
                entry[key] = like[key]
        try:
            problems.extend(register_video_model(mid, entry, replace=True))
        except Exception as e:
            logger.error("user video model %s failed to register: %s", mid, e)
    return problems


def _forget_license_index() -> None:
    """The catalog changed: the licenses that can be acknowledged are re-read."""
    from backend.services import model_license
    model_license.forget_license_index()
