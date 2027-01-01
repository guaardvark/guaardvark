"""Settings > Model libraries: every model the app can install, in one list.

``library()`` reads each studio's own list (the code behind its Manage models)
and adds what those lists do not say: the bytes on disk, who else uses the same
files, and the free space on each disk. It reads the disk and local services
only; nothing is downloaded, started or asked of the network.

A row is something a person installs. A text encoder or VAE that a row needs is
counted inside that row, not listed; one that is on disk while nothing installed
needs it gets a row of its own (kind "helper"), so no weights go unseen. A file
reachable by two names (a hard link, a Hugging Face cache link) is counted once.

``removal_plan`` lists what Remove would delete and ``remove`` builds the same
plan again and deletes that. A file another installed model reads stays.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import os
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from backend.services import model_license

logger = logging.getLogger(__name__)

CODE_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = Path(os.environ.get("GUAARDVARK_ROOT") or CODE_ROOT)
UPSCALING_MODELS_DIR = REPO_ROOT / "plugins" / "upscaling" / "models"

# Below this a folder holds configs from an interrupted install, not weights.
_PARTIAL_MIN_BYTES = 1_000_000

FileId = Tuple[int, int]


class NotRunning(RuntimeError):
    """The service that holds a studio's models is stopped, which is no fault."""


class RemovalRefused(Exception):
    def __init__(self, message: str, status: int = 409, code: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.code = code


# ---- files ---------------------------------------------------------------------

def _walk(paths: Iterable[Path]) -> Iterable[Path]:
    for path in paths:
        if path.is_dir():
            for folder, _dirs, names in os.walk(path):
                for name in names:
                    yield Path(folder) / name
        else:
            yield path


def _file_ids(paths: Iterable[Path]) -> Dict[FileId, int]:
    """``{(device, inode): bytes}`` of the files that exist, links followed."""
    found: Dict[FileId, int] = {}
    for path in _walk(paths):
        try:
            st = path.stat()
        except OSError:
            continue
        found[(st.st_dev, st.st_ino)] = st.st_size
    return found


def _registry():
    from backend.services import video_model_registry
    return video_model_registry


def _entry_paths(entry_id: str) -> List[Path]:
    reg = _registry()
    entry = reg.VIDEO_MODEL_REGISTRY.get(entry_id) or {}
    return [path for _name, path in reg._entry_file_paths(entry) if path is not None]


def _entries_paths(entry_ids: Iterable[str]) -> List[Path]:
    return [path for eid in entry_ids for path in _entry_paths(eid)]


# ---- rows, one function per studio ------------------------------------------------
# A row's private fields: _paths (every file it reads), _own (the ones that are
# its alone to install), _entries (the video registry ids among them).

def _row(kind: str, model_id: str, name: str, *, installed: bool, download_gb: Any, tracker: Optional[str],
         install_body: Optional[dict], source: dict, paths: List[Path], own: Optional[List[Path]] = None,
         entries: Iterable[str] = (), removable: bool = True, description: str = "",
         uses: Iterable[str] = (), cast_base: Optional[str] = None,
         installs_with: Optional[str] = None, control: Optional[str] = None) -> Dict[str, Any]:
    return {
        "kind": kind, "id": model_id, "name": name, "description": description,
        "installed": bool(installed),
        "download_bytes": int(float(download_gb or 0) * 1e9),
        # The shared download tracker that runs its Install, and what to send it.
        "tracker": tracker, "install_body": install_body,
        "applies_to": list(uses),
        "cast_base": cast_base,
        # The row whose Install brings this one; it has none of its own.
        "installs_with": installs_with,
        # The Settings control that installs this one, for the few no tracker follows.
        "control": control,
        "user": bool(source.get("user")),
        "gated": bool(source.get("gated")),
        # What the machine's memory says about running it; None when nobody measured it.
        "ram_gb": source.get("ram_gb") or source.get("min_system_ram_gb"),
        "fits_ram": not source["short_on_ram"] if "short_on_ram" in source else source.get("fits_ram"),
        # The memory= (GB) in .wslconfig it would start under; None outside WSL or when it fits.
        "wsl_memory_gb": source.get("wsl_memory_gb"),
        # What the Windows app's memory menu can give; None without that menu.
        "app_memory_gb": source.get("app_memory_gb"),
        # The graphics card a render of it is refused below, and whether this machine's is
        # (or it has none and the model needs one).
        "min_vram_gb": source.get("min_vram_gb"),
        "below_card_floor": bool(source.get("below_card_floor") or source.get("needs_missing_card")),
        **{key: value for key, value in source.items() if key.startswith("commercial_")},
        "license_info": source.get("license_info"),
        "missing_files": list(source.get("missing_files") or []),
        "incomplete_files": dict(source.get("incomplete_files") or {}),
        "_removable": removable, "_paths": paths, "_own": paths if own is None else own,
        "_entries": list(entries),
    }


# ComfyUI keeps diffusion models in diffusion_models/ (unet/ before) and text
# encoders in text_encoders/ (clip/ before); both names are read.
_COMFY_FOLDERS = {"unet": ("diffusion_models", "unet"), "clip": ("text_encoders", "clip")}


def _zimage_comfy_paths() -> List[Path]:
    """The ComfyUI files Z-Image renders with when GUAARDVARK_ZIMAGE_USE_COMFYUI
    sends it there (ZIMAGE_UNET, ZIMAGE_CLIP), where they are on disk. They go
    in the Z-Image row's size and Remove, not in its own files: the VAE
    (ae.safetensors) is FLUX's too and is left out, and a file another
    installed model reads stays on disk, as for every shared file. With the
    switch off Guaardvark neither installed nor reads them, so they are the
    person's own and Remove leaves them."""
    from backend.services.comfyui_image_generator import ZIMAGE_CLIP, ZIMAGE_UNET
    from backend.services.stills_pipeline import zimage_via_comfyui_enabled

    if not zimage_via_comfyui_enabled():
        return []
    root = _registry().comfyui_models_dir()
    found = []
    for kind, name in (("unet", ZIMAGE_UNET), ("clip", ZIMAGE_CLIP)):
        for folder in _COMFY_FOLDERS[kind]:
            path = root / folder / name
            if path.exists():
                found.append(path)
    return found


def _image_generator():
    from backend.services.batch_image_generator import get_batch_image_generator
    batch = get_batch_image_generator()
    if not batch.image_generator:
        raise RuntimeError("the image generator is not initialized")
    return batch


ZIMAGE_ROW = "zimage-turbo"


def _image_rows() -> List[Dict[str, Any]]:
    from backend.api.batch_image_generation_api import image_models_payload
    from backend.services.comfyui_image_generator import _comfyui_loras_dir
    from backend.services.comfyui_zimage_lora import comfy_entries
    from backend.services.user_image_models import _user_dest_dir, companion_ids

    batch = _image_generator()
    generator, registry = batch.image_generator, _registry().VIDEO_MODEL_REGISTRY
    payload = image_models_payload(batch)
    loras_dir = _comfyui_loras_dir()

    def user_files(model_id: str) -> List[Path]:
        entry = generator._user_file_entry(model_id)
        if not entry:
            return []
        base = _user_dest_dir(generator, entry)
        files = [base / spec["dst"] for spec in entry.get("files") or []]
        links = [link for path in files for link in comfy_entries(path, loras_dir)] if entry.get("kind") == "lora" else []
        # Most have a folder of their own; it goes whole.
        folder = base if base.name == model_id else next((p.parent for p in files if p.parent.name == model_id), None)
        if folder is not None:
            return [folder] + links
        if entry.get("kind") == "lora":
            # Install writes the LoRA's family beside it.
            files += [path.with_suffix(".json") for path in files]
        return files + links

    rows = []
    for m in payload["models"] + payload["unavailable_models"]:
        # The ComfyUI router row has no files of its own.
        if m["id"] == "comfyui":
            continue
        if m["id"] in registry:
            entries = _registry().install_plan(m["id"])
            own, paths = _entry_paths(m["id"]), _entries_paths(entries)
        elif generator._user_file_entry(m["id"]) is not None:
            entries = companion_ids(generator, m["id"])
            own = user_files(m["id"])
            paths = own + _entries_paths(entries)
        else:
            entries, own = [], [generator._get_model_path(m["path"])]
            paths = own
        if m["id"] == ZIMAGE_ROW:
            paths = paths + _zimage_comfy_paths()
        rows.append(_row("image", m["id"], m["name"], installed=m["is_downloaded"], download_gb=m["size_gb"],
                         tracker="image", install_body={"model_path": m["path"] or m["id"]}, source=m,
                         paths=paths, own=own, entries=entries, description=m["description"]))
    for kind, key in (("lora", "adapters"), ("helper", "encoders")):
        for m in payload[key]:
            rows.append(_row(kind, m["id"], m["name"], installed=m["is_downloaded"], download_gb=m["size_gb"],
                             tracker="image", install_body={"model_path": m["id"]}, source=m,
                             paths=user_files(m["id"]), description=m["description"], uses=m["applies_to"]))
    for m in payload["editing"]:
        rows.append(_row("editing", m["id"], m["name"], installed=m["installed"], download_gb=m["download_gb"],
                         tracker="image", install_body={"model_path": m["path"]}, source=m,
                         paths=_entries_paths(m["entries"]), own=_entry_paths(m["id"]), entries=m["entries"],
                         description=m["description"]))
    return rows


def _video_kind(entry: dict) -> str:
    kind = entry["type"]
    if kind == "lora":
        return "lora"
    if kind == "upscaler":
        return "upscaling"
    if kind == "audio":
        return "audio"
    if kind == "editing":
        return "editing"
    if kind == "flux":
        return "image"
    return "video" if entry.get("capabilities") else "helper"


def _not_offered(known: Set[str]) -> List[Dict[str, Any]]:
    """The entries no list shows because they need a newer ComfyUI, when their
    weights are on disk: they take space, and they read files others share."""
    reg = _registry()
    return [{"id": eid, "name": entry["name"], "description": entry["description"], "type": entry["type"],
             "capabilities": reg.model_capabilities(eid), "is_ready": reg.is_plan_installed(eid),
             "install_size_gb": entry["size_gb"], "applies_to": entry.get("applies_to", []),
             "user": bool(entry.get("user")), **model_license.license_fields(entry, entry["name"])}
            for eid, entry in reg.VIDEO_MODEL_REGISTRY.items()
            if eid not in known and sum(_file_ids(_entry_paths(eid)).values()) >= _PARTIAL_MIN_BYTES]


def _video_rows(listed: Set[str]) -> List[Dict[str, Any]]:
    """The registry entries no other list shows. ``listed`` holds the ids that are."""
    from backend.api.batch_video_generation_api import video_models_payload

    reg = _registry()
    rows = []
    offered = video_models_payload()["models"]
    for m in offered + _not_offered(listed | {m["id"] for m in offered}):
        if m["id"] in listed:
            continue
        entries = reg.install_plan(m["id"])
        row = _row(_video_kind(m), m["id"], m["name"], installed=m["is_ready"],
                   download_gb=m["install_size_gb"], tracker="video", install_body={"model_id": m["id"]},
                   source=m, paths=_entries_paths(entries), own=_entry_paths(m["id"]), entries=entries,
                   description=m["description"], uses=m["applies_to"])
        # Add new model picks the models a LoRA or an encoder can go on by these.
        row.update(type=m["type"], lora_stack=bool(m.get("lora_stack")), encoder_swap=bool(m.get("encoder_swap")))
        rows.append(row)
    return rows


def _without_parts(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The rows without the encoders and VAEs that come with the models needing
    them. One stays when its weights are on disk and no installed row reads them
    all, so it can be seen and removed."""
    read: Set[FileId] = set()
    for row in rows:
        if row["installed"] and row["kind"] != "helper":
            read.update(_file_ids(row["_paths"]))

    def shown(row: Dict[str, Any]) -> bool:
        if row["kind"] != "helper" or row["user"]:
            return True
        files = _file_ids(row["_paths"])
        return sum(files.values()) >= _PARTIAL_MIN_BYTES and not files.keys() <= read

    return [row for row in rows if shown(row)]


def _voice_paths(model_id: str, model_type: str) -> List[Path]:
    from backend.api import voice_api
    backend_path = Path(voice_api.get_backend_path())
    if model_type == "piper":
        model = backend_path / voice_api.PIPER_VOICES[model_id]["model"]
        return [model, Path(f"{model}.json")]
    from backend.utils import faster_whisper_utils as fw
    paths = [backend_path / voice_api.WHISPER_MODELS[model_id]["path"]]
    cache = fw.weights_cache_dir(model_id)
    return paths + ([Path(cache)] if cache else [])


def _voice_rows() -> List[Dict[str, Any]]:
    from backend.api.voice_api import voice_model_rows
    return [_row("speech" if m["model_type"] == "whisper" else "voice", m["id"], m["name"],
                 installed=m["is_downloaded"], download_gb=m["size_mb"] / 1000, tracker="voice",
                 install_body={"model_id": m["id"], "model_type": m["model_type"]}, source=m,
                 paths=_voice_paths(m["id"], m["model_type"]), description=m["description"])
            for m in voice_model_rows()]


def _audio_paths(model_id: str) -> Tuple[List[Path], List[str]]:
    """A row's files and its video registry entries (MiniMax Music 3 only)."""
    from backend.services import audio_foundry_models as afm
    entry = afm.get_entry(model_id) or {}
    if entry.get("delegate"):
        entries = _registry().install_plan(model_id)
        return _entries_paths(entries), entries
    if entry.get("language_pack"):
        return [], []
    local = afm.local_weights_dir(entry)
    if local is not None:
        return [local / name for name in afm.required_hub_files(entry)], []
    return [afm._hf_repo_cache_dir(entry["hf_repo"])], []


def _audio_rows() -> List[Dict[str, Any]]:
    from backend.services.audio_foundry_models import list_models
    rows = []
    for m in list_models()["models"]:
        paths, entries = _audio_paths(m["id"])
        rows.append(_row("voice" if m.get("group") == "voice" else "audio", m["id"], m["name"],
                         installed=m["installed"], download_gb=m.get("size_gb"), tracker="audio",
                         install_body={"id": m["id"]}, source=m, paths=paths, entries=entries,
                         removable=not m.get("language_pack"), description=m.get("description") or ""))
    return rows


def _upscaling_module(name: str):
    """A module of the upscaling service that needs the standard library only, read by path."""
    path = CODE_ROOT / "plugins" / "upscaling" / "service" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"guaardvark_upscaling_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _upscaling_catalog():
    return _upscaling_module("model_catalog")


def upscaling_models_on_disk() -> Dict[str, Any]:
    """The upscaling service's model list (its GET /models) read without the
    service, for a page that shows what an upscale will use before one starts it."""
    from backend.services.face_restoration_service import packages_missing
    from backend.utils.model_file_integrity import expect_size, file_complete

    catalog, config = _upscaling_catalog(), _upscaling_module("config")

    def there(path: Path, spec: dict) -> bool:
        if spec.get("size_bytes"):
            expect_size(path, spec["size_bytes"])
        return file_complete(path)

    keep = ("name", "scale", "size_mb", "license")
    rows = [({k: m.get(k) for k in keep}, there(UPSCALING_MODELS_DIR / f"{m['name']}.pth", m))
            for m in catalog.MODEL_REGISTRY]
    known = {m["name"] for m in catalog.MODEL_REGISTRY}
    own = [{"name": p.stem, "scale": None} for p in sorted(UPSCALING_MODELS_DIR.glob("*.pth"))
           if p.stem not in known and file_complete(p)]
    downloaded = [row for row, here in rows if here] + own
    default = config.load_config(str(CODE_ROOT / "plugins" / "upscaling")).default_model
    lacking = [f for f in catalog.FACE_ENHANCE_FILES if not there(UPSCALING_MODELS_DIR / "face_enhance" / f["file"], f)]
    supported = not packages_missing()
    return {
        "downloaded": downloaded,
        "available": [row for row, here in rows if not here],
        "default_model": default,
        "request_default": config.resolve_default_model(default, [m["name"] for m in downloaded]) if downloaded else None,
        "face_enhance": {
            "name": catalog.FACE_ENHANCE_MODEL, "supported": supported, "installed": supported and not lacking,
            "size_mb": sum(f["size_mb"] for f in lacking), "licenses": [f["license"] for f in catalog.FACE_ENHANCE_FILES],
        },
    }


def _upscaling_rows() -> List[Dict[str, Any]]:
    from backend.services.upscaling_license import FACE_ENHANCE_LABEL
    from backend.utils.model_file_integrity import expect_size, file_complete

    catalog, models_dir = _upscaling_catalog(), UPSCALING_MODELS_DIR

    def row(model_id: str, name: str, files: List[dict], folder: Path, licensed: List[dict]) -> Dict[str, Any]:
        paths = [folder / f["file"] for f in files]
        for path, spec in zip(paths, files):
            if spec.get("size_bytes"):
                expect_size(path, spec["size_bytes"])
        fields = [model_license.license_fields(entry, name) for entry in licensed]
        blocked = next((f for f in fields if f.get("commercial_blocked")), fields[0])
        return _row("upscaling", model_id, name, installed=all(file_complete(p) for p in paths),
                    download_gb=sum(f["size_mb"] for f in files) / 1000, tracker="upscale",
                    install_body={"model": model_id}, source=blocked, paths=paths)

    rows = [row(m["name"], m["name"], [{**m, "file": f"{m['name']}.pth"}], models_dir, [m])
            for m in catalog.MODEL_REGISTRY]
    face = catalog.FACE_ENHANCE_FILES
    rows.append(row(catalog.FACE_ENHANCE_MODEL, FACE_ENHANCE_LABEL, face, models_dir / "face_enhance", face))
    known = {f"{m['name']}.pth" for m in catalog.MODEL_REGISTRY}
    for path in sorted(models_dir.glob("*.pth")):
        if path.name not in known:
            rows.append(_row("upscaling", path.stem, path.stem, installed=True, download_gb=0, tracker=None,
                             install_body=None, source={"user": True}, paths=[path]))
    return rows


def _render_paths() -> Set[Path]:
    """The files some model renders with: they come with that model's Install."""
    needed: Set[str] = set()
    for eid, entry in _registry().VIDEO_MODEL_REGISTRY.items():
        if entry.get("requires"):
            needed.update((eid, *entry["requires"]))
    return set(_entries_paths(needed))


def _cast_training_rows() -> List[Dict[str, Any]]:
    """What the Cast page's Install fetches: each train base's files, and
    ai-toolkit, the program some of them train with. ``cast_base`` names the
    base that Install is asked for."""
    from backend.services import cast_train_adapter as cta
    from backend.services.local_weights import hf_repo_cache_dir
    from backend.services.media_model_registry import MEDIA_MODEL_REGISTRY, _models_dir

    rows, trainer_row = [], None
    for base_id in MEDIA_MODEL_REGISTRY:
        spec = cta.declared(base_id)
        if not spec:
            continue
        found, entries = cta.adapter_path(base_id), spec.get("comfy_models") or []
        # A file the person pointed to with the environment variable is theirs.
        theirs = bool(found and os.environ.get(spec.get("env") or "", "").strip())
        if theirs:
            paths = [Path(found)]
        elif entries:
            paths = _entries_paths(entries)
        elif spec.get("downloads"):
            paths = [_models_dir() / d["dir"] for d in spec["downloads"]]
        else:
            paths = [hf_repo_cache_dir(spec["hf_repo"])]
        own = [path for path in paths if path not in _render_paths()] if entries else paths
        fields = model_license.license_fields(spec, spec["name"])
        rows.append(_row("training", f"cast-{base_id}", spec["name"], installed=found is not None,
                         download_gb=float(spec.get("size_mb") or 0) / 1000, tracker=None, install_body=None,
                         source=fields, paths=paths, own=own, entries=entries, removable=not theirs,
                         cast_base=base_id))
        trainer = cta.trainer_status(base_id)
        if trainer and trainer_row is None:
            from plugins.lora_trainer.real_trainer import RealLoraTrainer
            fields = model_license.license_fields(cta.AI_TOOLKIT, trainer["name"])
            trainer_row = _row("training", trainer["name"], trainer["name"], installed=trainer["installed"],
                               download_gb=trainer["size_mb"] / 1000, tracker=None, install_body=None,
                               source=fields, paths=[RealLoraTrainer._AITK_DIR], cast_base=base_id,
                               installs_with=spec["name"])
    return rows + ([trainer_row] if trainer_row else [])


def _training_rows() -> List[Dict[str, Any]]:
    from backend.services import training_base_models
    from backend.services.local_weights import hf_repo_cache_dir
    return _cast_training_rows() + [
            _row("training", m["id"], m["name"], installed=m["installed"], download_gb=m["size_gb"],
                 # Its Download needs the plan the Training libraries dialog shows first.
                 tracker=None, install_body=None, source={k: v for k, v in m.items() if k != "license"},
                 paths=[hf_repo_cache_dir(m["repo"])], description=m["description"])
            for m in training_base_models.status()["models"]]


def _settings_rows() -> List[Dict[str, Any]]:
    """The models Settings installs beside the feature that reads them: the
    search reranker, the PDF layout models and the Cast identity check."""
    from backend.services import identity_encoder
    from backend.services.local_weights import hf_repo_cache_dir
    from backend.utils import docling_loader, reranker

    entry, name = next(iter(reranker.license_entries()))
    status = reranker.install_status()
    rows = [_row("documents", "reranker", name, installed=status["installed"], download_gb=status["size_gb"],
                 tracker=None, install_body=None, control="reranker",
                 description="Puts the passages that answer the question first in chat and document searches.",
                 source=model_license.license_fields(entry, name), paths=[hf_repo_cache_dir(name)])]

    if not status["offered"] and not status["installed"]:
        rows = []

    pdf_models = docling_loader.PDF_MODELS
    # With DOCLING_ARTIFACTS_PATH set, the files are the person's own.
    theirs = docling_loader._own_artifacts_path() is not None
    fields = [model_license.license_fields(entry, name) for entry, name in docling_loader.license_entries()]
    rows.append(_row("documents", "docling", "Docling: " + ", ".join(m["repo_id"].split("/")[-1] for m in pdf_models),
                     installed=docling_loader.is_installed(), download_gb=docling_loader.INSTALL_BYTES / 1e9,
                     tracker=None, install_body=None, control="docling", removable=not theirs,
                     description="Reads the layout and tables of PDF pages when documents are indexed.",
                     source=next((f for f in fields if f.get("commercial_blocked")), fields[0]),
                     paths=[] if theirs else [hf_repo_cache_dir(m["repo_id"]) for m in pdf_models]))

    encoder = identity_encoder.status()
    rows.append(_row("training", "identity-check", encoder["name"], installed=encoder["installed"],
                     download_gb=encoder["size_bytes"] / 1e9, tracker=None, install_body=None, control="identity",
                     description="Compares a Cast member's face and look in trained LoRAs and rendered clips.",
                     source=encoder, paths=[identity_encoder.encoder_dir()]))
    return rows


def _ollama_rows() -> List[Dict[str, Any]]:
    """Sizes are Ollama's own: its store belongs to another user on most installs."""
    from backend.services import ollama_model_catalog as omc
    listing = omc.build_listing()
    if not (listing.get("ollama") or {}).get("online", True):
        raise NotRunning("Ollama is not running, so its models cannot be listed")
    rows = []
    for m in listing["models"] + listing["installed_other"]:
        row = _row("embedding" if m["group"] == "embedding" else "chat", m.get("installed_name") or m["name"],
                   m["name"], installed=m["installed"], download_gb=m["size_gb"], tracker="ollama",
                   install_body={"model": m["name"]}, source=m, paths=[], description=m.get("good_at") or "")
        row["_bytes"] = m["installed_bytes"]
        row["in_use"] = m.get("in_use")
        rows.append(row)
    return rows


def _collect() -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """Every row, and why a studio's list could not be read ({studio: reason})."""
    rows: List[Dict[str, Any]] = []
    problems: Dict[str, str] = {}

    def add(studio: str, read: Callable[[], List[Dict[str, Any]]]) -> None:
        try:
            rows.extend(read())
        except NotRunning as e:
            problems[studio] = str(e)
        except Exception as e:  # noqa: BLE001 - one studio's list must not empty the others
            logger.warning("Model library: the %s list failed: %s", studio, e, exc_info=True)
            problems[studio] = str(e) or type(e).__name__

    from backend.profiles import chat_install
    if not chat_install():  # the small install has no studio to run them
        add("image", _image_rows)
        add("audio", _audio_rows)
        add("video", lambda: _video_rows({r["id"] for r in rows}))
        add("voice", _voice_rows)
        add("upscaling", _upscaling_rows)
        add("training", _training_rows)
    add("documents", _settings_rows)
    add("chat", _ollama_rows)
    return rows, problems


# ---- the list ------------------------------------------------------------------

def _disks(folders: Iterable[Path]) -> List[Dict[str, Any]]:
    disks: Dict[int, Dict[str, Any]] = {}
    for folder in folders:
        while not folder.exists() and folder != folder.parent:
            folder = folder.parent
        try:
            device = folder.stat().st_dev
            if device not in disks:
                usage = shutil.disk_usage(folder)
                mount = folder.resolve()
                while mount != mount.parent and mount.parent.stat().st_dev == device:
                    mount = mount.parent
                disks[device] = {"path": str(mount), "free_bytes": usage.free, "total_bytes": usage.total}
        except OSError as e:
            logger.warning("Model library: no disk figures for %s: %s", folder, e)
    return list(disks.values())


def library() -> Dict[str, Any]:
    rows, problems = _collect()
    rows = _without_parts(rows)
    seen: Dict[FileId, int] = {}
    readers: Dict[FileId, List[int]] = {}
    for i, row in enumerate(rows):
        row["_files"] = _file_ids(row["_paths"])
        if row["installed"]:
            seen.update(row["_files"])
            for file_id in row["_files"]:
                readers.setdefault(file_id, []).append(i)
    ollama_bytes = 0
    for i, row in enumerate(rows):
        files, extra = row.pop("_files"), row.pop("_bytes", 0)
        own = sum(_file_ids(row["_own"]).values())
        row["state"] = ("installed" if row["installed"]
                        else "partial" if own >= _PARTIAL_MIN_BYTES else "available")
        shared = {fid for fid in files if any(j != i for j in readers.get(fid, []))}
        row["size_bytes"] = extra or (sum(files.values()) if row["installed"] else own)
        row["shared_bytes"] = sum(files[fid] for fid in shared) if row["installed"] else 0
        row["shared_with"] = sorted({rows[j]["name"] for fid in shared for j in readers[fid] if j != i}) \
            if row["installed"] else []
        # A model the person added can leave the list without having been installed.
        row["removable"] = row["_removable"] and (row["state"] != "available" or row["user"])
        ollama_bytes += extra
        for key in [k for k in row if k.startswith("_")]:
            row.pop(key)
    from backend.api.batch_video_generation_api import _detected_total_vram_mb
    from backend.services.local_weights import hf_repo_cache_dir
    from backend.services.gpu_resource_coordinator import no_gpu_hardware
    from backend.services.system_load_gate import APP_RAM_GB, app_memory_gb, running_under_wsl, total_ram_gb
    total_ram = total_ram_gb()
    folders = [_registry().comfyui_models_dir(), REPO_ROOT / "data" / "models", UPSCALING_MODELS_DIR,
               hf_repo_cache_dir("x/x").parent]
    return {
        "models": rows,
        "installed_count": sum(1 for r in rows if r["installed"]),
        "installed_bytes": sum(seen.values()) + ollama_bytes,
        "disks": _disks(folders),
        "machine": {"wsl": running_under_wsl(), "ram_gb": round(total_ram, 1) if total_ram else None,
                    "vram_mb": _detected_total_vram_mb(), "no_gpu": no_gpu_hardware(), "app_ram_gb": APP_RAM_GB,
                    "app_memory_gb": app_memory_gb()},
        "problems": problems,
    }


# ---- remove --------------------------------------------------------------------

def _find(kind: str, model_id: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    rows, problems = _collect()
    # Without a studio's rows nobody knows which files its models still read.
    # Ollama keeps its files apart from everyone else's.
    unread = {studio: reason for studio, reason in problems.items() if studio != "chat"}
    if unread and kind not in ("chat", "embedding"):
        raise RemovalRefused("Nothing was deleted: Guaardvark could not read every model list, so it cannot tell "
                             "which files are still needed. "
                             + "; ".join(f"{studio}: {reason}" for studio, reason in unread.items()), 503)
    rows = _without_parts(rows)
    row = next((r for r in rows if r["kind"] == kind and r["id"] == model_id), None)
    if row is None:
        raise RemovalRefused(f"There is no {kind} model called {model_id}.", 404)
    if not row["_removable"]:
        raise RemovalRefused(f"{row['name']} is a Python package; Remove does not uninstall packages.")
    return row, [r for r in rows if r is not row]


def _delete_targets(row: Dict[str, Any], others: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What Remove deletes and what it leaves: ``paths`` to delete, ``kept_for``
    the installed models that still read some of its files, ``stays`` the ones
    its Install brought along that have a row of their own, and ``also`` the
    ones that are the same files under another name and go with it. A model the
    person added only gives up its own place: a file any other model reads stays."""
    installed = [o for o in others if o["installed"] and o["kind"] != "helper"]
    own = _file_ids(row["_own"]).keys()
    twins = [o for o in installed if own and not row["user"] and _file_ids(o["_own"]).keys() == own]
    readers = [o for o in installed if o not in twins]
    kept: Dict[FileId, List[Dict[str, Any]]] = {}
    for other in readers:
        for file_id in _file_ids(other["_paths"]):
            kept.setdefault(file_id, []).append(other)

    def kept_by(paths: Iterable[Path]) -> List[Dict[str, Any]]:
        return [o for fid in _file_ids(paths) for o in kept.get(fid, [])]

    needed_by = sorted({o["name"] for o in kept_by(row["_own"])})
    if needed_by and not row["user"]:
        raise RemovalRefused(f"{', '.join(needed_by)} uses {row['name']}. Remove that first.")
    # A model that was added but never installed brought no companions along.
    paths = list(row["_paths"] if row["installed"] or own else row["_own"])
    if row["_entries"] and (row["installed"] or own):
        # The optional companions its Install fetched go with the last model that wants them.
        plan = _registry().download_plan
        wanted = {eid for o in readers if o["_entries"] for eid in plan(o["id"])}
        paths += _entries_paths(eid for eid in plan(row["id"]) if eid not in row["_entries"] and eid not in wanted)
    targets, keepers = [], []
    for path in dict.fromkeys(paths):
        by = kept_by([path])
        if by:
            keepers += by
        elif path.exists() or path.is_symlink():
            targets.append(path)
    stays = {o["name"] for o in keepers if o["id"] in row["_entries"]}
    return {"paths": targets, "stays": sorted(stays), "kept_for": sorted({o["name"] for o in keepers} - stays),
            "also": sorted(o["name"] for o in twins)}


def _freed(targets: List[Path]) -> int:
    """Bytes deleting ``targets`` frees: a file counts when its last name goes."""
    links: Dict[FileId, int] = {}
    size: Dict[FileId, Tuple[int, int]] = {}
    for path in _walk(targets):
        try:
            st = path.lstat()
        except OSError:
            continue
        if path.is_symlink():
            continue
        fid = (st.st_dev, st.st_ino)
        links[fid] = links.get(fid, 0) + 1
        size[fid] = (st.st_nlink, st.st_size)
    return sum(nbytes for fid, (nlink, nbytes) in size.items() if links[fid] >= nlink)


def _hub_repo(path: Path) -> Optional[Path]:
    """The Hugging Face cache folder of the repo ``path`` is in, or None."""
    from backend.services.local_weights import hf_repo_cache_dir
    hub = hf_repo_cache_dir("x/x").parent
    try:
        return hub / path.relative_to(hub).parts[0]
    except (ValueError, IndexError):
        return None


def _hub_strategy(repos: Set[Path]):
    """huggingface_hub's own deletion for whole cached repos: it alone knows
    which of the files it stores once are still linked from another repo."""
    from huggingface_hub import scan_cache_dir
    if not repos:
        return None
    info = scan_cache_dir(next(iter(repos)).parent)
    # delete_revisions looks a commit up in every repo it is given, and a mirror
    # of a repo carries the same commits.
    info = replace(info, repos=frozenset(repo for repo in info.repos if Path(repo.repo_path) in repos))
    revisions = [rev.commit_hash for repo in info.repos for rev in repo.revisions]
    return info.delete_revisions(*revisions) if revisions else None


def _display(path: Path) -> str:
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def _plan(kind: str, model_id: str) -> Dict[str, Any]:
    row, others = _find(kind, model_id)
    base = {"kind": kind, "id": model_id, "name": row["name"], "paths": [], "kept_for": [], "stays": [],
            "also": [], "_row": row}
    if kind in ("chat", "embedding"):
        if not row["installed"]:
            raise RemovalRefused(f"{row['name']} is not installed.", 404)
        return {**base, "bytes": row["_bytes"]}
    if row["install_body"] and row["tracker"] == "audio" and not row["_entries"]:
        from backend.services.audio_foundry_removal import removal_plan
        payload, status = removal_plan(model_id)
        if status != 200:
            raise RemovalRefused(payload.get("error") or "This model cannot be removed.", status)
        return {**base, "paths": [p["path"] for p in payload["paths"]], "bytes": payload["bytes"],
                "_audio": True}
    found = _delete_targets(row, others)
    targets = found["paths"]
    repos = {repo for repo in map(_hub_repo, targets) if repo is not None}
    # A cached repo goes whole, so one that also holds a kept file stays.
    kept_ids = {fid for o in others if o["installed"] and o["name"] not in found["also"]
                for fid in _file_ids(o["_paths"])}
    held = {repo for repo in repos if kept_ids & set(_file_ids([repo]))}
    files = [t for t in targets if _hub_repo(t) is None]
    strategy = _hub_strategy(repos - held)
    if not files and strategy is None and not row["user"]:
        raise RemovalRefused(f"Nothing of {row['name']} is on this machine to remove.")
    return {**base, **found, "paths": [_display(p) for p in files] + sorted(_display(r) for r in repos - held),
            "bytes": _freed(files) + (strategy.expected_freed_size if strategy else 0),
            "_files": files, "_strategy": strategy}


def busy_reason(row: Dict[str, Any]) -> Optional[str]:
    """Why the model cannot be removed right now, or None."""
    name = row["name"]
    downloading = _download_running()
    if downloading:
        return f"A model is downloading ({downloading}). Remove {name} when it has finished."
    job = _render_job()
    if job:
        return f"A render is running or waiting ({job}). Remove {name} when it has finished."
    if row["kind"] == "training":
        from backend.models import TrainingJob, db
        running = db.session.query(TrainingJob).filter(
            TrainingJob.status == "running", TrainingJob.base_model == row["id"]).count()
        if running:
            return f"{running} training job(s) on {name} are running. Wait for them to finish or cancel them."
    return None


def _download_running() -> Optional[str]:
    """What any of the app's installers is fetching now, or None."""
    from backend.api import batch_image_generation_api, batch_video_generation_api, upscaling_api, voice_api
    from backend.services import audio_foundry_models, cast_train_adapter, identity_encoder, ollama_model_catalog
    from backend.services import training_base_models
    from backend.utils import docling_loader, reranker

    trackers = [batch_image_generation_api.model_download_status,
                batch_video_generation_api._video_model_download_status,
                voice_api._voice_download_status, audio_foundry_models.download_status(),
                ollama_model_catalog.pull_status()]
    # The upscaling service fetches its own; one that is stopped fetches nothing.
    answer, code = upscaling_api._proxy_get("/models/download/status", timeout=3)
    if code == 200 and isinstance(answer, dict):
        trackers.append(answer)
    for status in trackers:
        if status.get("is_downloading"):
            return status.get("current_model") or status.get("current_id") or "in progress"

    if any(job.get("state") == "running" for job in list(cast_train_adapter._installs.values())):
        return "Cast training files"
    base = training_base_models._download_snapshot()
    if base["state"] == "running":
        return base["model"]
    for name, job in (("search reranker", reranker._install), ("PDF layout models", docling_loader._install),
                      ("identity check", identity_encoder._job_snapshot())):
        if job["state"] == "running":
            return name
    return None


def _render_job() -> Optional[str]:
    """What is rendering, training or waiting to, or None."""
    from backend.api.unified_jobs_resource_api import _COLLECTORS, _NAMED_COLLECTORS, _under_way
    from backend.services import image_edit_runs, long_shot, tool_jobs
    from backend.services.job_types import JobKind
    from backend.utils.gpu_check import gpu_reserved_reason

    collectors = {**_COLLECTORS, **_NAMED_COLLECTORS}
    for kind in (JobKind.IMAGE_BATCH, JobKind.VIDEO_GEN, JobKind.MUSIC_VIDEO, JobKind.PRODUCTION,
                 JobKind.LORA_TRAIN, JobKind.UPSCALE):
        for job in collectors[kind](since=None, limit=200):
            # A draft, and a stage that waits for a person, render nothing.
            if _under_way(job):
                return job.label or kind.value
    # Work that keeps no job record: chat's pictures and edits, Cast portraits
    # and everything else that holds the card take the GPU lease.
    for waiting in (long_shot.under_way, image_edit_runs.under_way, tool_jobs.under_way, gpu_reserved_reason):
        found = waiting()
        if found:
            return found
    from backend.services.comfyui_video_generator import get_video_generator
    if get_video_generator()._comfyui_queue_idle() is False:
        return "ComfyUI"
    return None


def _public(plan: Dict[str, Any]) -> Dict[str, Any]:
    shown = {k: v for k, v in plan.items() if not k.startswith("_")}
    return {**shown, "fingerprint": hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()[:16]}


def removal_plan(kind: str, model_id: str) -> Dict[str, Any]:
    plan = _plan(kind, model_id)
    return {**_public(plan), "busy": busy_reason(plan["_row"])}


def remove(kind: str, model_id: str, fingerprint: Optional[str] = None) -> Dict[str, Any]:
    """Delete what ``removal_plan`` lists. Raises RemovalRefused, also when the
    list is no longer the one ``fingerprint`` came with."""
    plan = _plan(kind, model_id)
    row = plan["_row"]
    if fingerprint and fingerprint != _public(plan)["fingerprint"]:
        raise RemovalRefused(f"The installed models changed, and so did what removing {row['name']} deletes. "
                             "Nothing was deleted. Look at the list again.", code="PLAN_CHANGED")
    busy = busy_reason(row)
    if busy:
        raise RemovalRefused(busy)

    if kind in ("chat", "embedding"):
        _remove_ollama(model_id)
    elif plan.get("_audio"):
        from backend.services.audio_foundry_removal import remove_model
        payload, status = remove_model(model_id)
        if status != 200:
            raise RemovalRefused(payload.get("error") or "This model could not be removed.", status)
    else:
        _delete_files(row, plan)
        _forget(row)
    logger.info("Model library: removed %s %s (%d bytes)", kind, model_id, plan["bytes"])
    return _public(plan)


def _delete_files(row: Dict[str, Any], plan: Dict[str, Any]) -> None:
    failed = []
    if plan["_strategy"] is not None:
        plan["_strategy"].execute()
        # It logs what it could not delete and carries on.
        failed += [f"{_display(repo)}: still there" for repo in plan["_strategy"].repos if repo.exists()]
    for path in plan["_files"]:
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        except OSError as e:
            logger.warning("Model library: could not delete %s: %s", path, e)
            failed.append(f"{_display(path)}: {e}")
    if failed:
        raise RemovalRefused("Some files could not be deleted: " + "; ".join(failed[:5]), 500)


def _forget(row: Dict[str, Any]) -> None:
    """Drop what the app remembers of a removed model: the copy a process has
    loaded, the record of a training base model, the catalog entry of a model
    the person added. Its files are gone, or stay for the model that reads them."""
    if row["control"] == "reranker":
        from backend.utils import reranker
        reranker.unload()
    elif row["control"] == "identity":
        from backend.services import identity_encoder, video_consistency_metrics
        video_consistency_metrics.forget_image_encoder(identity_encoder.encoder_repo())
    elif row["kind"] == "training":
        from backend.services import training_base_models as tbm
        record = tbm._read_record()
        if record.pop(row["id"], None) is not None:
            tbm._write_record(record)
    if not row["user"]:
        return
    if row["tracker"] == "image":
        from backend.services.user_image_models import remove_user_model
        remove_user_model(_image_generator().image_generator, row["id"])
    elif row["tracker"] == "video":
        from backend.services.user_video_models import remove_user_model
        remove_user_model(row["id"])


def _remove_ollama(name: str) -> None:
    from backend.services import ollama_model_catalog as omc
    try:
        omc.delete_model(name)
    except omc.ModelInUseError as e:
        what = "embedding model" if e.role == "embedding" else "chat model"
        raise RemovalRefused(f"{name} is the active {what}. Choose another one in Settings first.")
    except omc.ModelNotInstalledError:
        raise RemovalRefused(f"{name} is not installed.", 404)
    except omc.InUseUnknownError as e:
        raise RemovalRefused(f"Nothing was deleted: Guaardvark could not tell whether {name} is in use ({e}).", 503)
    except omc.PullBusyError:
        raise RemovalRefused(f"{name} is downloading; wait for it to finish.")
    except ConnectionError:
        raise RemovalRefused("Ollama is not running. Start it on the Plugins page, then try again.", 503)
