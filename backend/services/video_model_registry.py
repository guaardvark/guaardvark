"""
Video model registry — SINGLE SOURCE OF TRUTH for video-model file layout.

Issue #36 root cause #2: the model filenames lived in THREE independently
hand-edited maps that had to agree byte-for-byte:
  1. the download destination (`files[].dst`),
  2. the install/"is it ready?" check (`check_files`), and
  3. the ComfyUI generation loader (`WAN22_MODELS` in comfyui_video_generator.py).

When any one drifted (e.g. a HuggingFace repo reshuffle), the download wrote a
file the generator never loaded → a silent blank render or a model that shows
"not installed" forever. This module collapses all three into one map:

  - `VIDEO_MODEL_REGISTRY` is the only place filenames are written.
  - `check_files` for entries that use `files` is DERIVED from `files[].dst`
    (you edit `files`, never check_files) — see `_normalize_registry()`.
  - The ComfyUI loader map is DERIVED via `wan_comfyui_map()` — the generator
    no longer keeps its own copy.

Both the batch-video API (download/install) and comfyui_video_generator
(generation) import from here, so the two can no longer disagree.
"""

import re
import logging
import os
import shutil
from pathlib import Path
from typing import Optional

from backend.services import model_license
from backend.services.job_types import RenderErrorKind, RenderFailure
from backend.utils import network_access as na
from backend.utils.model_file_integrity import expect_size, file_complete, file_incomplete

logger = logging.getLogger(__name__)


def comfyui_models_dir() -> Path:
    """Root of ComfyUI's models/ tree (where downloads land)."""
    try:
        from backend.config import COMFYUI_DIR
    except ImportError:
        COMFYUI_DIR = os.path.join(
            os.environ.get("GUAARDVARK_ROOT", "."), "plugins", "comfyui", "ComfyUI"
        )
    return Path(COMFYUI_DIR) / "models"


def background_removal_dir() -> Path:
    """Home of the background-removal ONNX weights (dest "bgremove")."""
    root = os.environ.get("GUAARDVARK_ROOT") or str(Path(__file__).resolve().parents[2])
    return Path(root) / "data" / "models" / "background_removal"


def face_restoration_dir() -> Path:
    """Home of the image face restoration weights (dest "face_restoration"),
    read by backend/services/face_restoration_service.py."""
    root = os.environ.get("GUAARDVARK_ROOT") or str(Path(__file__).resolve().parents[2])
    return Path(root) / "data" / "models" / "face_restoration"


def figure_moves_dir() -> Path:
    """Home of the skeleton network's weights (dest "figure_moves"), read by
    backend/services/figure_moves/runner.py."""
    root = os.environ.get("GUAARDVARK_ROOT") or str(Path(__file__).resolve().parents[2])
    return Path(root) / "data" / "models" / "figure_moves"


def picture_guide_dir() -> Path:
    """Home of the ControlNet and guide models (dest "picture_guide"), read by
    backend/services/picture_guide.py."""
    root = os.environ.get("GUAARDVARK_ROOT") or str(Path(__file__).resolve().parents[2])
    return Path(root) / "data" / "models" / "picture_guide"


def _comfyui_external() -> bool:
    """Whether ComfyUI runs outside this backend (GUAARDVARK_COMFYUI_EXTERNAL)."""
    try:
        from backend.plugins.plugin_manager import comfyui_is_external
        return bool(comfyui_is_external())
    except Exception:  # noqa: BLE001 - treat as a managed ComfyUI
        logger.debug("ComfyUI external switch not read", exc_info=True)
        return False


def facexlib_weight_dirs() -> list:
    """Every facexlib weights folder a loader on this machine reads, the shared one first.

    facexlib loads from its own package folder and downloads into it when a file
    is missing there. ComfyUI's nodes (PuLID-FLUX) import the facexlib of the
    Python ComfyUI runs from, which is not the backend's once ComfyUI has its
    own environment (GUAARDVARK_COMFYUI_OWN_VENV); the backend's own copy
    serves face restoration and the identity face check.

    The patched PuLID-FLUX node loads its detector and parser from
    models/facedetection (model_rootpath), so that folder is always listed,
    first. With an external ComfyUI the backend cannot see ComfyUI's package
    folder, and the backend's face check and face restoration read the files
    by path, so models/facedetection on the shared volume is the only folder
    listed: the pack does not count as incomplete when a recreated backend
    container comes back without a package-folder copy.
    """
    shared = comfyui_models_dir() / "facedetection"
    if _comfyui_external():
        return [shared]
    dirs: list = [shared]
    try:
        from backend.services.comfyui_update_service import DEFAULT_PYTHON, comfyui_python
        python = comfyui_python()
        if python != DEFAULT_PYTHON:
            env = python.parent.parent
            for site in sorted(env.glob("lib/python3*/site-packages/facexlib")):
                dirs.append(site / "weights")
    except Exception:  # noqa: BLE001 - the backend's own folder is still listed
        logger.debug("ComfyUI's facexlib folder not resolved", exc_info=True)
    try:
        import facexlib
        dirs.append(Path(facexlib.__file__).resolve().parent / "weights")
    except Exception:  # noqa: BLE001 - no facexlib in the backend
        pass
    unique: list = []
    for folder in dirs:
        if folder not in unique:
            unique.append(folder)
    return unique


def link_rife_weights() -> None:
    """Link models/rife/rife49.pth into the Frame-Interpolation node's ckpts/rife,
    the only folder the node reads; it downloads the file when it is missing there.

    Mirrors _link_rife_weights in plugins/comfyui/scripts/install_deps.sh, which
    also moves a real file the node fetched itself across first.
    """
    node = comfyui_models_dir().parent / "custom_nodes" / "ComfyUI-Frame-Interpolation"
    home = comfyui_models_dir() / "rife" / "rife49.pth"
    ckpt = node / "ckpts" / "rife" / "rife49.pth"
    if not node.is_dir() or not file_complete(home) or file_complete(ckpt):
        return
    try:
        ckpt.parent.mkdir(parents=True, exist_ok=True)
        if ckpt.is_symlink() or ckpt.exists():
            ckpt.unlink()
        ckpt.symlink_to(home)
    except OSError as e:
        logger.warning("Could not link %s into %s: %s", home, ckpt.parent, e)


def rife_weight_dir() -> Path:
    """Where the RIFE weights are read from: the Frame-Interpolation node's
    ckpts/rife once the node is on disk, else models/rife, which ComfyUI's start
    links into the node. A copy waiting in models/rife is linked in here, so a
    render on a ComfyUI that is already running finds it."""
    node = comfyui_models_dir().parent / "custom_nodes" / "ComfyUI-Frame-Interpolation"
    if not node.is_dir():
        return comfyui_models_dir() / "rife"
    link_rife_weights()
    return node / "ckpts" / "rife"


def resolve_entry_dir(entry: dict) -> Path:
    """Directory an entry's files land in and are checked from.

    Default: ComfyUI/models/<local_subdir>. `dest` names another loader's home
    when the code that reads the file is not ComfyUI: "facexlib" (facexlib
    downloads into its own package folder unless the file is already there;
    the first of facexlib_weight_dirs), "rife" (see rife_weight_dir), "bgremove"
    (the backend's background-removal service), "face_restoration" (the
    backend's image face restoration), "figure_moves" (the backend's skeletons for
    3D figures), "picture_guide" (the backend's Follow a picture), "hf_cache" (the Hugging Face cache, for nodes
    that call hf_hub_download; the directory is only used for progress, the
    ready check goes through the cache probe).
    """
    dest = entry.get("dest")
    if dest == "facexlib":
        return facexlib_weight_dirs()[0]
    if dest == "rife":
        return rife_weight_dir()
    if dest == "bgremove":
        return background_removal_dir()
    if dest == "face_restoration":
        return face_restoration_dir()
    if dest == "figure_moves":
        return figure_moves_dir()
    if dest == "picture_guide":
        return picture_guide_dir()
    if dest == "hf_cache":
        from backend.services.local_weights import hf_repo_cache_dir
        return hf_repo_cache_dir(entry["hf_repo"])
    return comfyui_models_dir() / entry.get("local_subdir", "")


def _entry_check_dirs(entry: dict) -> list:
    """Every folder an entry's files must be in to count as installed."""
    if entry.get("dest") == "facexlib":
        return facexlib_weight_dirs()
    return [resolve_entry_dir(entry)]


def _as_path(value) -> Optional[Path]:
    return Path(value) if value else None


def _entry_file_paths(entry: dict) -> list:
    """``(name, path)`` for every file an entry needs; path is None for a
    Hugging Face cache file that is not cached."""
    if entry.get("dest") == "hf_cache":
        from backend.services.local_weights import cached_path
        # cached_path gives a str; every other entry gives a Path, and the
        # callers (model_library's file walk among them) read it as one.
        cached = [
            (f["src"], _as_path(cached_path(entry["hf_repo"], f["src"])))
            for f in entry.get("files", [])
        ]
        for name, path in cached:
            if path is not None and name in (entry.get("file_bytes") or {}):
                expect_size(path, entry["file_bytes"][name])
        return cached
    # file_bytes: the published size of a file whose format carries no length
    # of its own (a legacy pickle .pth), so a cut-short copy can be told apart.
    sizes = entry.get("file_bytes") or {}
    paths = [
        (check_file, base / check_file)
        for base in _entry_check_dirs(entry)
        for check_file in entry.get("check_files", [])
    ]
    for check_file, path in paths:
        if check_file in sizes:
            expect_size(path, sizes[check_file])
    return paths + also_link_paths(entry)


def also_link_paths(entry: dict) -> list:
    """``("<folder>/<file>", path)`` for every second place an entry's file must
    also be (a file spec's ``also_link``: LTXVAudioVAELoader reads checkpoints/,
    the audio VAE lives in vae/). Counted like the file itself, so an entry whose
    copy there is missing is not ready, and Install adds it (download_entry_files
    links a file that is already present without fetching it again)."""
    out = []
    for spec in (entry or {}).get("files", []):
        extra = spec.get("also_link")
        if extra and entry.get("dest") != "hf_cache":
            name = Path(spec["dst"]).name
            out.append((f"{extra}/{name}", comfyui_models_dir() / extra / name))
    return out


def _place_also_link(src: Path, folder: str, *, copy: bool) -> bool:
    """Put ``src`` into models/<folder>/ as a hard link, unless a whole copy is
    there already. ``copy`` falls back to copying when the two folders cannot
    share a link; without it a link that cannot be made is left missing.
    True when the second copy is in place afterwards."""
    link_dst = comfyui_models_dir() / folder / src.name
    _discard_incomplete(link_dst)
    if link_dst.is_symlink() and not link_dst.exists():
        # A symlink to a path this machine no longer has (or one only another
        # container sees) is replaced by a real link.
        link_dst.unlink()
    if link_dst.exists():
        return True
    link_dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(str(src), str(link_dst))
    except OSError as e:
        if not copy:
            logger.warning("Could not link %s into %s: %s", src.name, link_dst.parent, e)
            return False
        shutil.copy2(str(src), str(link_dst))
    logger.info("Placed %s in %s (also_link)", src.name, link_dst.parent)
    return True


def link_present_also_links(model_id: str) -> None:
    """Hard-link every also_link copy the plan of ``model_id`` is missing when
    its file is already whole on disk (an install from before also_link, or a
    file placed by hand). Local and quick: nothing is fetched or copied."""
    for eid in install_plan(model_id):
        entry = VIDEO_MODEL_REGISTRY.get(eid) or {}
        if entry.get("dest") == "hf_cache":
            continue
        for spec in entry.get("files", []):
            if not spec.get("also_link"):
                continue
            src = resolve_entry_dir(entry) / spec["dst"]
            if file_complete(src):
                try:
                    _place_also_link(src, spec["also_link"], copy=False)
                except OSError as e:  # noqa: PERF203 - the check below reports it
                    logger.warning("also_link for %s not placed: %s", eid, e)


def entry_files_present(entry: dict) -> bool:
    """True when every file the entry declares is on this machine and whole
    (backend.utils.model_file_integrity), and so is every Python package it
    needs in the backend (missing_backend_packages)."""
    if not entry:
        return False
    paths = _entry_file_paths(entry)
    return (bool(paths) and all(path is not None and file_complete(path) for _, path in paths)
            and not missing_backend_packages(entry))


def missing_backend_packages(entry: dict) -> list:
    """The entry's ``backend_packages`` the backend cannot import.

    Only with an external ComfyUI: a local one lends the backend its own Python
    for the face check (face_reference._detect_in_comfyui), an external one is
    out of reach, so the backend needs the packages itself. [] otherwise.
    """
    specs = (entry or {}).get("backend_packages") or []
    if not specs or not _comfyui_external():
        return []
    return [spec for spec in specs if not _importable(spec["module"])]


def _importable(module: str) -> bool:
    """Whether the backend's Python can import ``module`` (without importing it)."""
    import importlib
    import importlib.util
    import sys
    if sys.modules.get(module) is not None:
        return True
    importlib.invalidate_caches()
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def install_backend_packages(entry: dict) -> None:
    """pip-install the entry's missing ``backend_packages`` into the backend's own
    environment: pinned, hash-checked and with --no-deps, so the resolver moves
    nothing else (torch, opencv and numpy are settled by start.sh)."""
    missing = missing_backend_packages(entry)
    if not missing:
        return
    import subprocess
    import sys
    import tempfile

    na.require_mode(na.INTERNET, "model-install")
    names = ", ".join(spec["module"] for spec in missing)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", prefix="backend-packages-", delete=False) as fh:
        fh.write("".join(spec["requirement"] + "\n" for spec in missing))
        requirements = fh.name
    try:
        done = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--no-deps", "--require-hashes",
             "--disable-pip-version-check", "--no-input", "-r", requirements],
            capture_output=True, text=True, timeout=600, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"pip could not run to install {names} into the backend: {e}") from e
    finally:
        try:
            os.unlink(requirements)
        except OSError:
            pass
    if done.returncode != 0:
        tail = (done.stderr or done.stdout or "").strip()[-400:]
        raise RuntimeError(f"pip could not install {names} into the backend: {tail}")
    left = missing_backend_packages(entry)
    if left:
        raise RuntimeError(f"pip finished but {left[0]['module']} is still not importable in the backend")


def is_model_installed(model_id: str) -> bool:
    """True when every check_file for model_id exists and is non-empty."""
    return entry_files_present(VIDEO_MODEL_REGISTRY.get(model_id))


def _plan(model_ids) -> list:
    plan: list = []

    def _add(mid: str):
        if mid in plan or mid not in VIDEO_MODEL_REGISTRY:
            return
        plan.append(mid)
        for dep in VIDEO_MODEL_REGISTRY[mid].get("requires", []):
            _add(dep)

    for mid in model_ids:
        _add(mid)
    return plan


def install_plan(model_id: str) -> list:
    """model_id plus every entry its `requires` chain names, order-preserving:
    what the model needs to render, and what "installed" and "ready" check.

    A UNET is dead weight without its encoder and VAE; one Install of the plan
    yields a render-ready set. Ids outside the registry are skipped.
    """
    return _plan([model_id])


def optional_companions(model_id: str) -> list:
    """Entries whose `optional_companion_of` names model_id's type: fetched by
    its Install, not needed for it to count as installed."""
    kind = (VIDEO_MODEL_REGISTRY.get(model_id) or {}).get("type")
    if not kind:
        return []
    return [eid for eid, entry in VIDEO_MODEL_REGISTRY.items()
            if eid != model_id and kind in (entry.get("optional_companion_of") or ())]


def download_plan(model_id: str) -> list:
    """What an Install of model_id fetches: install_plan plus its optional companions."""
    return _plan([model_id, *optional_companions(model_id)])


RIFE_ENTRY = "rife49"


def interpolation_refusal(multiplier) -> Optional[str]:
    """Why a render asking for ``multiplier``x frame interpolation cannot run
    here, or None. The RIFE node would otherwise try to fetch its weights at
    the end of the render."""
    try:
        wanted = int(multiplier or 1) > 1
    except (TypeError, ValueError):
        wanted = False
    if not wanted or is_model_installed(RIFE_ENTRY):
        return None
    size_mb = round((VIDEO_MODEL_REGISTRY[RIFE_ENTRY]["file_bytes"]["rife49.pth"]) / 1e6)
    # Not COMPANION_MISSING: that kind's next step is to Install the model again,
    # and a model counts as installed without RIFE.
    return RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
        f"Smoother motion needs the RIFE weights ({size_mb} MB): Install "
        f"'{VIDEO_MODEL_REGISTRY[RIFE_ENTRY]['name']}' in Manage Video Models, or render "
        "without frame interpolation."
    ))


UPSCALER_ENTRY = "realesrgan-x2"


def upscale_refusal(wanted) -> Optional[str]:
    """Why a render asking for the 2x upscale cannot run here, or None.
    ComfyUI refuses the whole clip when the upscaler's file is not on disk."""
    if not wanted or is_model_installed(UPSCALER_ENTRY):
        return None
    entry = VIDEO_MODEL_REGISTRY[UPSCALER_ENTRY]
    size_mb = round(sum(entry["file_bytes"].values()) / 1e6)
    return RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
        f"The 2x upscale needs '{entry['name']}' ({size_mb} MB): Install it in "
        "Manage Video Models, or render without the upscale."
    ))


FACE_RESTORE_ENTRY = "codeformer"


def custom_node_on_disk(name: str) -> bool:
    """Whether the ComfyUI custom node folder ``name`` is on disk with its
    entry module. ComfyUI's start fetches the nodes in custom_nodes.manifest."""
    return (comfyui_models_dir().parent / "custom_nodes" / name / "__init__.py").is_file()


def face_restore_refusal(wanted) -> Optional[str]:
    """Why a render asking for face restore (Fix anatomy) cannot run here, or
    None: CodeFormer's files, then the custom node that loads them."""
    if not wanted:
        return None
    entry = VIDEO_MODEL_REGISTRY[FACE_RESTORE_ENTRY]
    if not is_plan_installed(FACE_RESTORE_ENTRY):
        size_mb = round(sum(
            sum((VIDEO_MODEL_REGISTRY[eid].get("file_bytes") or {}).values())
            for eid in install_plan(FACE_RESTORE_ENTRY)) / 1e6)
        return RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
            f"Fix anatomy (face restore) needs '{entry['name']}' ({size_mb} MB): Install it in "
            "Manage Video Models, or render without face restore."
        ))
    node = entry.get("custom_node")
    if node and not custom_node_on_disk(node):
        return RenderFailure(RenderErrorKind.NODE_MISSING, (
            f"Fix anatomy (face restore) needs the ComfyUI custom node '{node}', which is not "
            "installed. Turn Network Access on and restart the ComfyUI plugin: its start "
            "fetches the node. Or render without face restore."
        ))
    return None


def license_notice(entry: dict) -> Optional[dict]:
    """The entry's license when it asks for something a person must see
    (a credit in the product, a form); None for the rest.

    The pickers print this beside the model. The full record, for every
    entry, is in ``model_license.license_fields``.
    """
    lic = (entry or {}).get("license")
    return lic if isinstance(lic, dict) and lic.get("attribution") else None


def license_entries():
    """``(entry, name)`` for every registry entry, user-added ones included, as the Commercial-safe models gates
    hand them to model_license. model_license builds its index of licenses
    that can be acknowledged from this."""
    for model_id, entry in list(VIDEO_MODEL_REGISTRY.items()):
        yield entry, entry.get("name") or model_id


def commercial_block_reason(model_id: str) -> Optional[str]:
    """Why Commercial-safe models refuses ``model_id``, or None.

    Walks the install plan: a model is as usable as the least usable file it
    loads, so a blocked encoder or VAE blocks the model that requires it.
    None whenever the setting is off, and for an id outside the registry.
    """
    if not model_license.commercial_safe_enabled():
        return None
    name = (VIDEO_MODEL_REGISTRY.get(model_id) or {}).get("name") or model_id

    def _label(eid: str) -> str:
        own = VIDEO_MODEL_REGISTRY[eid].get("name") or eid
        return own if eid == model_id else f"{name} needs {own}, which"

    return model_license.first_block_reason(
        (VIDEO_MODEL_REGISTRY[eid], _label(eid)) for eid in download_plan(model_id)
    )


def license_fields(model_id: str) -> dict:
    """model_license.license_fields for a registry row: the entry's own record,
    blocked when anything in its install plan is."""
    entry = VIDEO_MODEL_REGISTRY.get(model_id) or {}
    fields = model_license.license_fields(entry, entry.get("name") or model_id)
    reason = commercial_block_reason(model_id)
    fields.update(model_license.block_fields(reason))
    return fields


# Graph inputs that name a weights file, across the loader nodes the
# workflows use (UNETLoader, CLIPLoader, VAELoader, LoraLoader, upscale and
# face-restore loaders, GGUF loaders).
_GRAPH_FILE_SUFFIXES = (".safetensors", ".gguf", ".pth", ".pt", ".ckpt", ".bin", ".onnx")


def _entries_by_file() -> dict:
    """{file name: [entry id, ...]} over every entry's check_files."""
    index: dict = {}
    for mid, entry in VIDEO_MODEL_REGISTRY.items():
        for name in entry.get("check_files") or []:
            index.setdefault(Path(str(name)).name, []).append(mid)
    return index


def graph_block_reason(workflow: dict) -> Optional[str]:
    """Why Commercial-safe models refuses a ComfyUI graph, or None.

    The last check before a graph is queued, whatever built it: every weights
    file a node names is matched to the registry entries that install it, and
    a file that only blocked entries install refuses the graph. A file no
    entry names (a checkpoint dropped into ComfyUI by hand) has no license
    record here and is let through.
    """
    if not model_license.commercial_safe_enabled() or not isinstance(workflow, dict):
        return None
    index = None
    for node in workflow.values():
        inputs = node.get("inputs") if isinstance(node, dict) else None
        if not isinstance(inputs, dict):
            continue
        for value in inputs.values():
            if not isinstance(value, str) or not value.lower().endswith(_GRAPH_FILE_SUFFIXES):
                continue
            if index is None:
                index = _entries_by_file()
            owners = index.get(Path(value.replace("\\", "/")).name)
            if not owners:
                continue
            reasons = [
                model_license.commercial_block_reason(
                    VIDEO_MODEL_REGISTRY[mid], VIDEO_MODEL_REGISTRY[mid].get("name") or mid)
                for mid in owners
            ]
            if all(reasons):
                return reasons[0]
    return None


def missing_plan_files(model_id: str) -> list:
    """``"<entry>:<file>"`` for every file of the plan Install still has to
    fetch: absent on disk, or there but not whole (see incomplete_plan_files),
    and every Python package it still has to add to the backend
    (missing_backend_packages)."""
    missing: list = []
    for eid in install_plan(model_id):
        entry = VIDEO_MODEL_REGISTRY.get(eid, {})
        for name, path in _entry_file_paths(entry):
            label = f"{eid}:{name}"
            if (path is None or not file_complete(path)) and label not in missing:
                missing.append(label)
        for spec in missing_backend_packages(entry):
            label = f"{eid}:{spec['module']} (Python package in the backend)"
            if label not in missing:
                missing.append(label)
    return missing


def incomplete_plan_files(model_id: str) -> dict:
    """``{"<entry>:<file>": reason}`` for the plan's files that are on disk but
    cut short or unreadable. A subset of missing_plan_files."""
    incomplete: dict = {}
    for eid in install_plan(model_id):
        for name, path in _entry_file_paths(VIDEO_MODEL_REGISTRY.get(eid, {})):
            reason = file_incomplete(path) if path is not None else None
            if reason:
                incomplete.setdefault(f"{eid}:{name}", reason)
    return incomplete


def _complete_copy_elsewhere(entry: dict, name: str, local_dir: Path) -> Optional[Path]:
    """A whole copy of ``name`` in one of the entry's other check folders, or None."""
    sizes = entry.get("file_bytes") or {}
    for folder in _entry_check_dirs(entry):
        if folder == local_dir:
            continue
        candidate = folder / name
        if name in sizes:
            expect_size(candidate, sizes[name])
        if file_complete(candidate):
            return candidate
    return None


def _discard_incomplete(path: Path) -> None:
    """Remove a file that is on disk but not whole, so a download replaces it
    instead of taking it for the finished file."""
    reason = file_incomplete(path)
    if not reason:
        return
    logger.warning("Replacing %s (%s)", path, reason)
    try:
        path.unlink()
    except OSError as e:
        logger.warning("Could not remove %s: %s", path, e)


def is_plan_installed(model_id: str) -> bool:
    """True when the model and every companion it requires are on disk."""
    return model_id in VIDEO_MODEL_REGISTRY and all(
        is_model_installed(eid) for eid in install_plan(model_id)
    )


def require_entry_network(entry: dict) -> None:
    """Raise NetworkAccessBlocked unless Network Access reaches every host
    ``entry``'s Install fetches from (the Hub, or its direct URLs)."""
    if "direct_urls" in entry:
        for spec in entry["direct_urls"]:
            na.require(spec["url"], "model-install")
    else:
        na.require(na.hugging_face_url(), "model-install")


def _require_sha256(path: Path, expected: str) -> None:
    """Remove ``path`` and raise when its sha256 is not ``expected``."""
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            digest.update(block)
    got = digest.hexdigest()
    if got != expected.lower():
        try:
            path.unlink()
        except OSError:
            pass
        raise RuntimeError(
            f"{path.name.removesuffix('.part')} does not match its published checksum "
            f"(sha256 {got[:12]}..., expected {expected[:12]}...); the copy was removed. "
            "Try the Install again."
        )


def download_entry_files(entry: dict, local_dir: Path, *, check=None) -> None:
    """Fetch one registry entry's files into ``local_dir`` at their ``dst`` names.

    ``check`` is called before each file and may raise to stop the pull (a stall
    monitor or a newer download taking over). Whole files already present are
    kept; a truncated one is fetched again.
    """
    # The install routes refuse before a download starts; this stops any other
    # caller that reaches the network with a blocked entry.
    blocked = model_license.commercial_block_reason(entry)
    if blocked:
        raise model_license.CommercialLicenseBlocked(blocked)
    require_entry_network(entry)

    from huggingface_hub import hf_hub_download, snapshot_download

    def _check():
        if check is not None:
            check()

    _check()
    _entry_file_paths(entry)  # records the entry's published file sizes
    if entry.get("dest") == "hf_cache":
        # The loader that reads this file calls hf_hub_download itself, so the
        # file has to sit in the Hugging Face cache under its own repo.
        for spec in entry.get("files", []):
            _check()
            hf_hub_download(repo_id=entry["hf_repo"], filename=spec["src"])
    elif "direct_urls" in entry:
        import urllib.request
        for spec in entry["direct_urls"]:
            _check()
            dst = local_dir / spec["dst"]
            if not file_complete(dst):
                dst.parent.mkdir(parents=True, exist_ok=True)
                # A whole copy in another folder this entry is checked in (an
                # install from before models/facedetection came first keeps
                # facexlib's files in its package folders) is reused, not fetched.
                elsewhere = _complete_copy_elsewhere(entry, spec["dst"], local_dir)
                if elsewhere is not None:
                    _discard_incomplete(dst)
                    try:
                        os.link(str(elsewhere), str(dst))
                    except OSError:
                        shutil.copy2(str(elsewhere), str(dst))
                else:
                    # An interrupted fetch must not leave its front part under the
                    # final name: these formats carry no length to check it against.
                    part = dst.with_name(dst.name + ".part")
                    urllib.request.urlretrieve(spec["url"], str(part))
                    if spec.get("sha256"):
                        _require_sha256(part, spec["sha256"])
                    os.replace(str(part), str(dst))
            # One download serves every facexlib on the machine.
            for other in _entry_check_dirs(entry):
                copy = other / spec["dst"]
                if other == local_dir or file_complete(copy):
                    continue
                copy.parent.mkdir(parents=True, exist_ok=True)
                _discard_incomplete(copy)
                try:
                    os.link(str(dst), str(copy))
                except OSError:
                    shutil.copy2(str(dst), str(copy))
    elif "files" in entry:
        for spec in entry["files"]:
            _check()
            dst = local_dir / spec["dst"]
            if not file_complete(dst):
                dst.parent.mkdir(parents=True, exist_ok=True)
                _discard_incomplete(dst)
                _discard_incomplete(local_dir / spec["src"])
                # A file spec may pin the repo revision and the file's sha256
                # (the build a preset was measured against); without them the
                # main branch is fetched as before.
                pin = {"revision": spec["revision"]} if spec.get("revision") else {}
                got = Path(hf_hub_download(
                    repo_id=entry["hf_repo"],
                    filename=spec["src"],
                    local_dir=str(local_dir),
                    **pin,
                ))
                if spec.get("sha256"):
                    _require_sha256(got, spec["sha256"])
                if got.resolve() != dst.resolve():
                    shutil.move(str(got), str(dst))
            # Some ComfyUI loaders enumerate a different directory than where
            # the file canonically lives (LTXVAudioVAELoader reads checkpoints/,
            # audio VAEs live in vae/); also_link hardlinks the file there.
            extra = spec.get("also_link")
            if extra and dst.exists():
                _place_also_link(dst, extra, copy=True)
    elif "hf_filename" in entry:
        _discard_incomplete(local_dir / entry["hf_filename"])
        _discard_incomplete(local_dir / entry["check_files"][0])
        hf_hub_download(
            repo_id=entry["hf_repo"],
            filename=entry["hf_filename"],
            local_dir=str(local_dir),
        )
        if entry["check_files"][0] != entry["hf_filename"]:
            src = local_dir / entry["hf_filename"]
            dst = local_dir / entry["check_files"][0]
            if src.exists() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(src), str(dst))
    else:
        for check_file in entry.get("check_files", []):
            _discard_incomplete(local_dir / check_file)
        snapshot_download(repo_id=entry["hf_repo"], local_dir=str(local_dir))
    _check()
    install_backend_packages(entry)


# ── MiniMax H3 shared capability data ────────────────────────────────────
# Every H3 generation entry carries the same contract; the variants differ
# only in precision, size and the VRAM tier they are meant for. Declared once
# here and spliced into each entry so a limit is never re-typed per variant.
#
# Frame grid: the model samples 17k+5 frames at 24 fps (124 = ~5 s). The
# trained range is 124-362 frames (~5-15 s); the node accepts less, and the
# shipped "short" preset (73 frames, ~3 s) rendered for an external tester,
# so the floor stays at 3 s until a measured run says otherwise.
H3_FRAME_RULE = "17k+5"
H3_NATIVE_FPS = 24
H3_ASPECT_RATIOS = ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"]
H3_LICENSE = {
    "name": "MiniMax H3 Community License",
    "url": "https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE",
    "form_url": "https://platform.minimax.io/h3-license",
    "attribution": "MiniMax H3",
    # Read 2026-12-02 (agreement dated 2026-08-02).
    "commercial": "conditional",
    "condition": (
        "it grants no license in the EU, the UK, South Korea or the USA without MiniMax's "
        "application form; elsewhere commercial products must show 'MiniMax H3' and need "
        "written authorization above US$20M yearly revenue"
    ),
    # Static text only. The product never checks entitlement online; the
    # person installing reads this and decides, as with every gated model.
    "note": (
        "The license names the EU, UK, South Korea and USA as Excluded "
        "Territories; MiniMax offers an application form for those. Commercial "
        "products must display 'MiniMax H3' in their UI; revenue above 20M USD "
        "needs written authorization; outputs may not be used to train other "
        "models."
    ),
}
# Ten style embeddings shipped beside the weights (models/embeddings). A
# preset appends the token to the prompt after enhancement so the enhancer
# cannot rewrite it. Ids are the filename stems minus the "minimaxh3_" prefix.
H3_STYLE_EMBEDDING_IDS = [
    "art_is_explosion", "blooming_flowers", "bullet_time", "dark_magic",
    "fire_breath", "four_seasons", "kiss_camera", "spiral_ascent",
    "storm_magic", "truman_show",
]
H3_STYLE_EMBEDDINGS = [
    {
        "id": sid,
        "label": sid.replace("_", " ").capitalize(),
        "token": f"embedding:minimaxh3_{sid}",
        "file": f"minimaxh3_{sid}.safetensors",
    }
    for sid in H3_STYLE_EMBEDDING_IDS
]
# Speed profiles: the official template samples 20 steps without CFG. The
# turbo LoRAs are Comfy-Org's distilled variants; their step counts come from
# docs.comfy.org ("slightly lower audio and motion quality"), not from a
# measurement here. min_steps is the no-bad-knob floor a preset may not go
# below; an explicit value a person typed still wins and is logged.
# The 4-step fl2v LoRA was published against the 768 px canvas and shipped here
# behind a 768 short-edge gate. That gate had no measurement behind it and made
# the profile fail at the model's 864x480 default and on every duration tier
# past 7.3 s, so it is gone. Record the 864x480-vs-1344x768 comparison here
# when it is run; a profile keeps ``min_short_edge`` only with a result beside it.
H3_FL2VA_SPEED_PROFILES = {
    "standard": {"label": "Standard (20 steps)", "steps": 20, "min_steps": 20},
    "turbo-8": {
        "label": "Turbo (8 steps)",
        "lora": "minimax-h3-fl2v-turbo-8step",
        "strength": 1.0,
        "steps": 8,
        "min_steps": 8,
    },
    "turbo-4-768p": {
        "label": "Turbo (4 steps)",
        "lora": "minimax-h3-fl2v-turbo-4step-768p",
        "strength": 1.0,
        "steps": 4,
        "min_steps": 4,
    },
}
H3_REF2VA_SPEED_PROFILES = {
    "standard": {"label": "Standard (20 steps)", "steps": 20, "min_steps": 20},
    "turbo-4": {
        "label": "Turbo (4 steps, experimental)",
        "lora": "minimax-h3-ref2v-turbo-4step",
        "strength": 1.0,
        "steps": 4,
        "min_steps": 4,
        "experimental": True,
    },
}
# Frame caps the Video Generator applies by frame size: at or above each
# `min_pixel_area` a clip is held to `max_frames` so an HD or 1080p request
# stays inside a 16 GB card. This is the default for every generation entry;
# an entry declares `frame_caps_by_area` to replace it, with the render it was
# measured against, and `[]` when its full clip fits at every size it offers.
DEFAULT_FRAME_CAPS_BY_AREA = [
    {"min_pixel_area": 900_000, "max_frames": 49},
    {"min_pixel_area": 2_000_000, "max_frames": 33},
]

# Wan 2.2 14B speed profile: the bundled ComfyUI templates run the 14B experts
# at 4 steps, CFG 1, euler/simple, shift 5.0, with lightx2v's distilled LoRA
# pair (one per expert) at strength 1.0. Our experts are GGUF Q5_K_M; ComfyUI-GGUF
# calls LoRA loading "experimental but it should work with the built-in loader
# nodes", so the profile is marked experimental until a render here confirms
# it, and the standard profile stays the default.
#
# "lightx2v-4" loads lightx2v's first pairs (I2V Seko V1, 2025-08; T2V V1.1).
# The dated profiles load the pairs lightx2v published after them
# (lightx2v/Wan2.2-Distill-Loras: I2V 2025-10-22, T2V 2025-12-17), trained for
# the same 4 steps, CFG 1 and shift 5. They are declared so the two can be
# rendered side by side on one seed; "unlisted" keeps them out of the
# capabilities the pages read (a request can still name one) until that
# comparison is recorded here.
WAN14B_SPEED_PROFILES = {
    "t2v": {
        "standard": {"label": "Standard (25 steps)", "steps": 25, "min_steps": 20},
        "lightx2v-4": {
            "label": "Lightning (4 steps, lightx2v LoRA)",
            "loras": {"unet_high": "wan22-t2v-lightx2v-high", "unet_low": "wan22-t2v-lightx2v-low"},
            "strength": 1.0, "steps": 4, "min_steps": 4, "cfg": 1.0, "shift": 5.0,
            "experimental": True,
        },
        "lightx2v-4-1217": {
            "label": "Lightning 1217 (4 steps, lightx2v LoRA)",
            "unlisted": True,
            "loras": {"unet_high": "wan22-t2v-lightx2v-1217-high", "unet_low": "wan22-t2v-lightx2v-1217-low"},
            "strength": 1.0, "steps": 4, "min_steps": 4, "cfg": 1.0, "shift": 5.0,
            "experimental": True,
        },
    },
    "i2v": {
        "standard": {"label": "Standard (25 steps)", "steps": 25, "min_steps": 20},
        "lightx2v-4": {
            "label": "Lightning (4 steps, lightx2v LoRA)",
            "loras": {"unet_high": "wan22-i2v-lightx2v-high", "unet_low": "wan22-i2v-lightx2v-low"},
            "strength": 1.0, "steps": 4, "min_steps": 4, "cfg": 1.0, "shift": 5.0,
            "experimental": True,
        },
        "lightx2v-4-1022": {
            "label": "Lightning 1022 (4 steps, lightx2v LoRA)",
            "unlisted": True,
            "loras": {"unet_high": "wan22-i2v-lightx2v-1022-high", "unet_low": "wan22-i2v-lightx2v-1022-low"},
            "strength": 1.0, "steps": 4, "min_steps": 4, "cfg": 1.0, "shift": 5.0,
            "experimental": True,
        },
    },
}

# Duration tiers, each measured 2026-09-01 on a 16 GB RTX 40-series card at
# 864x480 on the turbo-8 profile with a 3 GB reserve: 243 frames (10.1 s)
# rendered in 237 s at 24.5 s/step, 15.4 GB peak; 362 frames (15.1 s) in
# 372 s at 38 s/step with the transformer fully offloaded, 13.4 GB peak;
# both clips stayed coherent to the last frame. The 480p pixel area is the
# cap for the longer tiers on this card class. The native 1344x768 canvas at
# 124 frames ran out of memory with a 3 GB reserve and rendered with a 5 GB
# one (GUAARDVARK_COMFYUI_RESERVE_VRAM=5.0): 171 s on the turbo-4-768p
# profile at 31.6 s/step, transformer fully offloaded, 11.3 GB peak, clean
# frames. The UI offers a duration only when its tier exists here.
H3_DURATION_TIERS = [
    {"frames": 175, "seconds": 7.3, "max_pixel_area": 768 * 1344},
    {"frames": 243, "seconds": 10.1, "max_pixel_area": 864 * 480},
    {"frames": 362, "seconds": 15.1, "max_pixel_area": 864 * 480},
]
# Keys shared by every H3 generation entry. `tier_defaults` (per VRAM class)
# and `speed_profiles` are per variant.
_H3_COMMON = {
    "type": "minimax",
    # --reserve-vram ComfyUI is launched with for this family. Measured
    # 2026-09-12 on a 16 GB card: 1344x768 x 124 frames ran out of memory at
    # 3.0 and rendered at 5.0 (see H3_DURATION_TIERS). Wan 2.2 14B needs the
    # opposite (1.0, on its entries): with 5.0 it loaded ~1 GB usable and
    # offloaded 9.6 GB, 43 min per 5 s clip. One launch flag cannot serve
    # both, so the generator restarts ComfyUI when the running reserve
    # differs from the model's. GUAARDVARK_COMFYUI_RESERVE_VRAM, set
    # explicitly, overrides every entry.
    "comfyui_reserve_vram_gb": 5.0,
    "dimension_alignment": 32,
    # Template note: native canvas is a 768px short edge, capped at 768x1344.
    "max_pixel_area": 768 * 1344,
    "aspect_ratios": H3_ASPECT_RATIOS,
    "audio_out": True,
    "audio_in": True,
    "cfg": False,
    "native_fps": H3_NATIVE_FPS,
    "frame_rule": H3_FRAME_RULE,
    "max_frames": 362,
    "min_clip_s": 3.0,
    "max_clip_s": 15.0,
    "duration_tiers": H3_DURATION_TIERS,
    "min_steps": 20,
    "default_steps": 20,
    "style_embeddings": H3_STYLE_EMBEDDINGS,
    "license": H3_LICENSE,
}
_H3_FL2VA_MODES = ["t2v", "i2v", "l2v", "flf2v"]
_H3_REF_LIMITS = {"images": 9, "videos": 3, "audios": 3, "files": 12, "video_seconds": [2, 15]}


# ── PAN 2 shared capability data ─────────────────────────────────────────
# IFM (MBZUAI) PAN 2, a 29B text/image-to-video world model on the Wan 2.2 VAE,
# prompted with a structured JSON caption (backend/services/pan2_prompt_compiler.py).
# Graph: the reference workflows in Comfy-Org/PAN2 and BennyDaBall/PAN2-NVFP4-ComfyUI
# (core nodes only; CLIPLoader type "pan2" needs ComfyUI 0.45 or newer).
# Measured 2026-11-19 on a 16 GB RTX 40-series card (Ada), ComfyUI 0.46.0 launched
# with --reserve-vram 1, 1248x704, 121 frames, 50 steps, cfg 2.5, euler/simple:
# INT8 1100 s per clip at 15.6 GB card peak; NVFP4 (emulated on Ada) 1265-1275 s
# at 15.7 GB. Clean, coherent frames on all four clips. Nothing shorter than 50
# steps, larger than 1248x704 or longer than 121 frames has been rendered here,
# so those are the declared limits until a measured run says otherwise.
PAN2_LICENSE = {
    "name": "Apache License 2.0",
    "spdx": "Apache-2.0",
    "url": "https://huggingface.co/IFM/PAN2",
    "attribution": "PAN 2 (IFM, MBZUAI)",
    "commercial": "yes",
}
_PAN2_COMMON = {
    "type": "pan2",
    # CLIPLoader type "pan2" first ships in ComfyUI 0.45 (comfyui_version).
    "min_comfyui": "0.45",
    "modes": ["t2v", "i2v"],
    "requires": ["pan2-qwen35-encoder", "wan22-vae"],
    "vram_mb": 11000,
    "min_vram_gb": 16,
    # Same flag the Wan 2.2 14B entries carry; the measurement above ran at 1.0.
    "comfyui_reserve_vram_gb": 1.0,
    "dimension_alignment": 32,
    "max_pixel_area": 1248 * 704,
    # The measured canvas: the short side is fixed and the long side follows
    # the aspect, so a caller that sends no size gets 1248x704, not a 16:9 fit
    # of the pixel budget (1248x672).
    "short_side": 704,
    "max_long_side": 1248,
    "aspect_ratios": ["16:9", "9:16"],
    "audio_out": False,
    "native_fps": 24,
    "frame_rule": "4n+1",
    "max_frames": 121,
    "frames_when_unset": 121,
    "min_clip_s": 1.0,
    "max_clip_s": 5.04,
    "min_steps": 50,
    "default_steps": 50,
    "cfg_when_unset": 2.5,
    "license": PAN2_LICENSE,
}

# ── License records ──────────────────────────────────────────────────────
# Every entry below carries a ``license`` record (backend/services/model_license.py):
# whether the weights it downloads may be used commercially, read from the
# license text on the date given. A repackaged file (Comfy-Org, city96,
# QuantStack, Kijai) is under the original model's license; where the repo
# it is fetched from is tagged with a stricter one, the stricter one is
# recorded unless the entry says why not. Commercial-safe models (Settings)
# installs and renders only the entries whose record says "yes".
_APACHE = model_license.APACHE_2
_MIT = model_license.MIT
# Read 2026-12-02 (zai-org/CogVideoX-5b LICENSE). The 2B model is Apache 2.0;
# the 5B models, and the VAE as their repos ship it, are not.
COGVIDEOX_LICENSE = {
    "name": "The CogVideoX License",
    "url": "https://huggingface.co/zai-org/CogVideoX-5b/blob/main/LICENSE",
    "commercial": "conditional",
    "condition": (
        "commercial use needs the registered basic commercial license from Zhipu AI and "
        "is capped at 1 million visits a month"
    ),
}
# Read 2026-12-02 (Lightricks/LTX-2 LICENSE-2, dated 2026-01-05).
LTX2_LICENSE = {
    "name": "LTX-2 Community License",
    "url": "https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2",
    "commercial": "conditional",
    "condition": (
        "free only for organisations under US$10,000,000 annual revenue; at or above that "
        "a paid license from Lightricks is required"
    ),
}
# Read 2026-12-02 (Lightricks/LTX-2 LICENSE-2_x, amended 2026-11-11).
LTX2X_LICENSE = {
    "name": "LTX-2.x Community License",
    "url": "https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x",
    "commercial": "conditional",
    "condition": (
        "organisations with US$10,000,000 or more annual revenue need a paid license from "
        "Lightricks; below that the model's watermark and provenance features must stay on"
    ),
}
# Read 2026-12-02 (tencent/HunyuanVideo LICENSE).
HUNYUAN_LICENSE = {
    "name": "Tencent Hunyuan Community License",
    "url": "https://huggingface.co/tencent/HunyuanVideo/blob/main/LICENSE",
    "commercial": "conditional",
    "condition": (
        "it does not apply in the EU, the UK or South Korea; elsewhere commercial use is "
        "allowed below 100 million monthly active users"
    ),
}
# Read 2026-12-02 (Qwen/Qwen-Image-2.1 LICENSE, dated 2026-09-20).
QWEN_RESEARCH_LICENSE = {
    "name": "Qwen Research License",
    "url": "https://huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE",
    "commercial": "no",
    "condition": "Research and evaluation only; commercial use needs a license from Tongyi Lab.",
}
# Read 2026-12-02 (black-forest-labs/flux-3-image-klein-comfy LICENSE.md). The
# model card puts the text encoder and the prompt upsampler under Apache 2.0.
FLUX_KOMMUNITY_LICENSE = {
    "name": "FLUX Kommunity License v1.0",
    "url": "https://huggingface.co/black-forest-labs/flux-3-image-klein-comfy/blob/main/LICENSE.md",
    "commercial": "conditional",
    "condition": (
        "non-commercial, except that an organisation under US$5,000,000 annual revenue may "
        "run it to make pictures it uses commercially, with content filtering and AI disclosure"
    ),
}
# The license named on the model card (license_name
# ideogram-non-commercial-model-agreement); its text was not read in full here.
IDEOGRAM_NC_LICENSE = {
    "name": "Ideogram Non-Commercial Model Agreement",
    "url": "https://huggingface.co/ideogram-ai/ideogram-4-fp8/blob/main/LICENSE.md",
    "commercial": "no",
    "condition": "Non-commercial use only; Ideogram sells commercial licenses for the weights.",
}
# Read 2026-12-02. No territory clause, unlike H3.
MUSIC3_LICENSE = {
    "name": "MiniMax Music 3 Community License",
    "url": "https://huggingface.co/MiniMaxAI/MiniMax-Music3/blob/main/LICENSE",
    "attribution": "MiniMax-Music3",
    "note": "Commercial products must display 'MiniMax-Music3'; revenue above 20M USD "
            "needs written authorization. No territory restriction.",
    "commercial": "conditional",
    "condition": (
        "commercial products must show 'MiniMax-Music3' and need written authorization "
        "above US$20M yearly revenue"
    ),
}

# Entry types that generate video (text-, image- or reference-to-video).
GENERATION_TYPES = ("wan", "cogvideox", "ltx", "hunyuan", "minimax", "pan2")

VIDEO_MODEL_REGISTRY = {
    "cogvideox-5b": {
        "license": COGVIDEOX_LICENSE,
        "name": "CogVideoX 5B",
        "description": "Text-to-video, 6s clips. Best quality, needs ~16GB VRAM.",
        "hf_repo": "THUDM/CogVideoX-5b",
        "local_subdir": "CogVideo/CogVideoX-5b",
        # Snapshot download → explicit check paths (subpaths inside the snapshot).
        "check_files": ["transformer/diffusion_pytorch_model-00001-of-00002.safetensors", "vae/diffusion_pytorch_model.safetensors"],
        # The whole diffusers snapshot (transformer, VAE, T5 text encoder,
        # tokenizer): 21.5 GB on disk after the Install, measured 2026-11-02.
        "size_gb": 21.5,
        "vram_mb": 16000,
        # CogVideoXWrapper (fdb8abd, latest upstream) defines its latent format
        # without latent_rgb_factors_reshape, which ComfyUI's Latent2RGB previewer
        # reads: with --preview-method auto the sampler raises AttributeError on
        # its first step (measured 2026-09-25, ComfyUI 0.33.0).
        "live_preview": False,
        "type": "cogvideox",
        "dimension_alignment": 16,
        "native_fps": 8,
        "max_frames": 49,
        "min_steps": 50,
        "default_steps": 50,
        # Measured 2026-09-25 on a 16376 MB card (bf16, sdpa, no CPU offload,
        # 49 frames, ComfyUI --reserve-vram 1.0): 672x384 renders clean;
        # 720x480, the canvas the model was trained at, runs out of memory in
        # the transformer on the first sampler step. The 16 tier also covers
        # larger cards; 720x480 on 24 GB is unmeasured.
        "tier_defaults": {
            "16": {"width": 672, "height": 384},
        },
    },
    "cogvideox-5b-i2v": {
        "license": COGVIDEOX_LICENSE,
        "name": "CogVideoX 1.5 5B I2V (BF16)",
        "description": "Image-to-video, 5 s clips at 1360x768, 16 fps. Full precision. Needs ~16GB VRAM. "
                       "Pulls the CogVideoX VAE + T5 encoder.",
        "hf_repo": "Kijai/CogVideoX-comfy",
        # The wrapper's single-file loader (CogVideoXModelLoader) enumerates
        # models/diffusion_models, but this file has lived in checkpoints/ since
        # the first install, so it stays canonical there and is hard-linked into
        # diffusion_models/ (also_link at download; the generator reconciles
        # existing installs). Before 2026-08-28 the workflow ignored this file
        # entirely and asked DownloadAndLoadCogVideoModel for a hub id, which
        # fetched a second 11GB diffusers snapshot from Hugging Face during
        # generation — a download the person never clicked.
        "local_subdir": "checkpoints",
        "files": [
            {
                "src": "CogVideoX_1_5_5b_I2V_bf16.safetensors",
                "dst": "CogVideoX_1_5_5b_I2V_bf16.safetensors",
                "also_link": "diffusion_models",
            },
        ],
        # ComfyUI's CogVideoX workflow loads the T5 encoder via CLIPLoader; the
        # single-file loader needs the VAE as its own file (the diffusers
        # snapshot used to carry it).
        "requires": ["t5-encoder", "cogvideox-vae"],
        "size_gb": 10.4,
        "vram_mb": 16000,
        # CogVideoXWrapper (fdb8abd, latest upstream) defines its latent format
        # without latent_rgb_factors_reshape, which ComfyUI's Latent2RGB previewer
        # reads: with --preview-method auto the sampler raises AttributeError on
        # its first step (measured 2026-09-25, ComfyUI 0.33.0).
        "live_preview": False,
        "type": "cogvideox",
        "dimension_alignment": 16,
        # This is CogVideoX 1.5, not the 1.0 the text-to-video entry above runs.
        # Its card (THUDM/CogVideoX1.5-5B-I2V) sets min(W, H) = 768 and
        # 768 <= max(W, H) <= 1360, 16 fps, 5 or 10 s clips, 50 steps, cfg 6.
        # At 1.0's 720x480 and 8 fps a test clip's face broke into speckle and
        # melted within four seconds (2026-10-17).
        "short_side": 768,
        "max_long_side": 1360,
        # 21:9 is left out: at a 768 short side its long side would exceed 1360.
        "aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4", "3:2"],
        "max_pixel_area": 1360 * 768,
        # BF16 weights take ~10.5 GB and guidance doubles the batch, so on a 16 GB
        # card every size the card allows ran out of memory at the first step
        # without offload (1360x768, 1024x768 and 768x768 at 81 frames; 1360x768 at
        # 49; FP8 weights at 1360x768), measured 2026-10-17 on 16376 MB. With the
        # wrapper's sequential CPU offload 1360x768x81 fits at a 14.3 GB peak,
        # 50.4 s/step. Cards above 16 GB are unmeasured and offload too.
        "sequential_cpu_offload": True,
        "native_fps": 16,
        # The card's lengths are 81 and 161 frames; only 81 (5 s) is offered until
        # 161 has been measured on a 16 GB card.
        "frame_rule": "80n+1",
        "frame_snap": "down",
        "min_frames": 81,
        "frames_when_unset": 81,
        "max_frames": 81,
        # The full 81-frame clip fits at 1360x768, the largest frame it offers
        # (14.3 GB peak with the offload above, measured 2026-10-17).
        "frame_caps_by_area": [],
        "min_steps": 50,
        "default_steps": 50,
    },
    "cogvideox-vae": {
        "license": COGVIDEOX_LICENSE,
        "name": "CogVideoX VAE (BF16)",
        "description": "Required by CogVideoX I2V — CogVideoXVAELoader reads it from vae/.",
        "hf_repo": "Kijai/CogVideoX-comfy",
        "local_subdir": "vae",
        "files": [
            {"src": "cogvideox_vae_bf16.safetensors", "dst": "cogvideox_vae_bf16.safetensors"},
        ],
        "size_gb": 0.43,
        "vram_mb": 0,
        "type": "vae",
    },
    # Wan GGUFs live in HighNoise/ and LowNoise/ subfolders in the repo, but
    # ComfyUI's UnetLoaderGGUF loads them flat from models/unet/. The `files`
    # spec below maps each repo path (`src`) to the exact on-disk name ComfyUI
    # expects (`dst`), so we pull ONLY the two Q5_K_M experts — not all 13
    # quants — and they land where both the loader and the install-check look.
    # check_files is DERIVED from files[].dst (do not add it by hand).
    "wan22-14b": {
        "license": _APACHE,
        "name": "Wan 2.2 14B MoE (GGUF Q5_K)",
        "description": "State-of-the-art video gen. Two-expert MoE architecture, best quality on 16GB GPU. Requires both HighNoise + LowNoise experts.",
        "hf_repo": "QuantStack/Wan2.2-T2V-A14B-GGUF",
        "local_subdir": "unet",
        "files": [
            {"src": "HighNoise/Wan2.2-T2V-A14B-HighNoise-Q5_K_M.gguf", "dst": "Wan2.2-T2V-A14B-HighNoise-Q5_K_M.gguf"},
            {"src": "LowNoise/Wan2.2-T2V-A14B-LowNoise-Q5_K_M.gguf", "dst": "Wan2.2-T2V-A14B-LowNoise-Q5_K_M.gguf"},
        ],
        # A WAN unet is useless without its VAE + text encoder — installing this
        # model pulls them too, so one click yields a render-ready setup.
        "requires": ["wan-vae", "wan-umt5"],
        "size_gb": 21.0,
        "vram_mb": 11000,
        "type": "wan",
        # Measured 2026-09-12 on a 16 GB card: launched with --reserve-vram 5.0
        # (the MiniMax H3 value) the GGUF experts loaded with ~1 GB usable and
        # 9.6 GB offloaded to CPU, 43 min per 5 s clip; at 1.0 they fit.
        "comfyui_reserve_vram_gb": 1.0,
        "dimension_alignment": 32,
        "max_pixel_area": 1_000_000,
        # Landscape, its transpose, and square. The earlier claim that off-native
        # frames "come back warped" does not survive the evidence: the output
        # directory holds seven 1:1 Wan I2V renders (512x512 and 736x736,
        # 2026-08-14), one of them the project's own demo clip.
        #
        # What actually warped was the sampler shift. It was scaled by pixel area,
        # so every non-native size sampled at 3.0-4.8 against the 8.0 these models
        # are trained at, and the result was the colour bleed reported as "rainbow
        # morphs". Forbidding the ratio treated the symptom; the shift is fixed at
        # its source instead. The area clamp below still applies.
        "aspect_ratios": ["16:9", "9:16", "1:1"],
        # The step floor the UI has enforced (Wan smears below 20; CLAUDE.md
        # records the observation) now lives here so API and tool callers get it.
        "min_steps": 20,
        "default_steps": 25,
        "native_fps": 16,
        "max_frames": 81,
        # Inferred, not measured: the same experts as wan22-14b-i2v without the
        # start-frame conditioning, so the full clip that fits there fits here.
        "frame_caps_by_area": [],
        "speed_profiles": WAN14B_SPEED_PROFILES["t2v"],
        # Inferred, not measured: the same A14B expert architecture and attention
        # path as wan22-14b-i2v, where ck attention was measured producing NaN tiles.
        "attention": "pytorch",
    },
    "wan22-14b-i2v": {
        "license": _APACHE,
        "name": "Wan 2.2 14B I2V MoE (GGUF Q5_K)",
        "description": "Top-tier image-to-video. Same MoE architecture as Wan 2.2 T2V — start frame conditions an 81-frame clip. Beats CogVideoX I2V on motion + cinematic feel.",
        "hf_repo": "QuantStack/Wan2.2-I2V-A14B-GGUF",
        "local_subdir": "unet",
        # I2V experts are loaded from a nested unet/Wan2.2-I2V/<HighNoise|LowNoise>/
        # path, so dst keeps that nesting (the ComfyUI loader map derives from it).
        "files": [
            {"src": "HighNoise/Wan2.2-I2V-A14B-HighNoise-Q5_K_M.gguf", "dst": "Wan2.2-I2V/HighNoise/Wan2.2-I2V-A14B-HighNoise-Q5_K_M.gguf"},
            {"src": "LowNoise/Wan2.2-I2V-A14B-LowNoise-Q5_K_M.gguf", "dst": "Wan2.2-I2V/LowNoise/Wan2.2-I2V-A14B-LowNoise-Q5_K_M.gguf"},
        ],
        "requires": ["wan-vae", "wan-umt5"],
        "size_gb": 21.0,
        "vram_mb": 11000,
        "type": "wan",
        # Measured 2026-09-12 on a 16 GB card: launched with --reserve-vram 5.0
        # (the MiniMax H3 value) the GGUF experts loaded with ~1 GB usable and
        # 9.6 GB offloaded to CPU, 43 min per 5 s clip; at 1.0 they fit.
        "comfyui_reserve_vram_gb": 1.0,
        "dimension_alignment": 32,
        "max_pixel_area": 1_000_000,
        # Landscape, its transpose, and square. The earlier claim that off-native
        # frames "come back warped" does not survive the evidence: the output
        # directory holds seven 1:1 Wan I2V renders (512x512 and 736x736,
        # 2026-08-14), one of them the project's own demo clip.
        #
        # What actually warped was the sampler shift. It was scaled by pixel area,
        # so every non-native size sampled at 3.0-4.8 against the 8.0 these models
        # are trained at, and the result was the colour bleed reported as "rainbow
        # morphs". Forbidding the ratio treated the symptom; the shift is fixed at
        # its source instead. The area clamp below still applies.
        "aspect_ratios": ["16:9", "9:16", "1:1"],
        "min_steps": 20,
        "default_steps": 25,
        "native_fps": 16,
        "max_frames": 81,
        # The full 81 frames fit at this entry's largest canvas: 1344x736,
        # 81 frames, 25 steps rendered on a 16 GB RTX 40-series card
        # (2026-11-22) and passed the quality check, so no size shortens a clip.
        "frame_caps_by_area": [],
        "speed_profiles": WAN14B_SPEED_PROFILES["i2v"],
        # Wall-clock per music-video cut after the storyboards (i2v, RIFE, conform,
        # quality check), used for the approval estimate until the box has
        # finished cuts of its own. Median 844 s between finished cuts over a
        # 27-cut video (2026-10-14, 16 GB RTX 40-series card, 832x480, 81 frames,
        # 25 standard steps, RIFE 2x, storyboards rendered beforehand, the 12 s
        # GPU cooldown included). One cut on 2026-11-09 took 763 s.
        "music_video_cut_s": {"seconds": 844, "steps": 25, "width": 832, "height": 480, "frames": 81,
                              "card_vram_gb": 16},
        # flf2v: the same experts conditioned on a start and an end frame through
        # ComfyUI's WanFirstLastFrameToVideo, so a clip can be made to arrive at a
        # given picture.
        "modes": ["i2v", "flf2v"],
        # Long takes (backend/services/long_shot.py): pictures pinned at any
        # frames (plugins/comfyui/guaardvark_nodes/guaardvark_wan_keyframes.py),
        # and a take longer than max_frames sampled as overlapping context
        # windows. The window was chosen against a 10 s take at 832x480 on
        # Lightning (2026-12-04): beside chaining clips between keyframes (the
        # push slowed from 0.6 to 0.2 %/frame after every keyframe) and handing
        # the last 9 frames to the next clip (a frozen frame, then jitter and a
        # colour shift), one pass kept the motion continuous; the shifting
        # (uniform) schedule tripled the brightness snap of the static one.
        # max_frames 961 has not been rendered; 481 has (below).
        "long_take": {
            "pin_frames": True,
            "max_frames": 961,
            # Longest gap between pinned keyframes for an even camera move.
            # With a pin every 80 frames a 30 s nested push-in surged and then
            # stalled between pins (per-second zoom rate 0.41-1.18 %/frame, 32
            # one-frame jumps); a pin every 40 frames (same keyframes, halfway
            # views added) gave 0.38-0.62 %/frame and no jumps, at the same
            # render time (4105 s against 4074 s). Measured 2026-12-06,
            # 1280x736, 481 frames, Lightning.
            "max_pin_gap": 40,
            # Shortest clip a person can set in a take made clip by clip (a
            # clip pins its own picture and the next one). 41 frames is the
            # pin spacing of the render above, the shortest distance between
            # two pinned pictures that has been rendered and looked at.
            "clip_frames_min": 41,
            "window": {"length": 81, "overlap": 44, "schedule": "standard_static",
                       "fuse": "pyramid", "freenoise": True},
            "measured": {
                "date": "2026-12-04", "card_vram_gb": 16, "width": 1280, "height": 736,
                "frames": 481, "pinned": 7, "speed_profile": "lightx2v-4", "seconds": 4074,
                "note": "experts fully offloaded at this size; card at 11.3 GB while sampling; "
                        "seams after tone correction 0.78-1.31x the motion around them",
            },
            # More timings for estimates: short takes at a small canvas keep
            # more of the experts on the card and run faster per frame than the
            # take above (342-367 s over four takes, 2026-12-04 to 12-09).
            "measured_more": [
                {"date": "2026-12-09", "card_vram_gb": 16, "width": 832, "height": 480,
                 "frames": 161, "pinned": 5, "speed_profile": "lightx2v-4", "seconds": 367},
                {"date": "2026-12-09", "card_vram_gb": 16, "width": 1280, "height": 736,
                 "frames": 161, "pinned": 5, "speed_profile": "lightx2v-4", "seconds": 1172},
                {"date": "2026-12-09", "card_vram_gb": 16, "width": 640, "height": 352,
                 "frames": 161, "pinned": 5, "speed_profile": "lightx2v-4", "seconds": 196},
                {"date": "2026-12-09", "card_vram_gb": 16, "width": 640, "height": 640,
                 "frames": 481, "pinned": 13, "speed_profile": "lightx2v-4", "seconds": 1226},
                {"date": "2026-12-09", "card_vram_gb": 16, "width": 480, "height": 832,
                 "frames": 481, "pinned": 13, "speed_profile": "lightx2v-4", "seconds": 1188},
                # One clip of a clip-by-clip take, first and last frame pinned:
                # eleven clips ran 246 to 282 s each, model load included.
                {"date": "2026-12-20", "card_vram_gb": 16, "width": 832, "height": 480,
                 "frames": 81, "pinned": 2, "speed_profile": "lightx2v-4", "seconds": 263},
            ],
            # The sizes a long take is offered at, by aspect ratio. "draft" and
            # "quick" are for a fast look at a plan: one 10 s crane take, the
            # same keyframes at each size (2026-12-09, Lightning), rendered in
            # 1172 s at full, 356 s at draft and 196 s at quick, with the same
            # move and no flagged jump at any of them. A ratio or size is added
            # here once a take at it has been rendered and looked at.
            #
            # 9:16 and 1:1 are offered at the one size each was rendered at:
            # a 30 s push-in, 481 frames, Lightning (2026-12-09), 9:16 at
            # 480x832 and 1:1 at 640x640, each one continuous push with no
            # jump above 1.6x the motion around it.
            "canvases": {
                "16:9": {"full": [1280, 736], "draft": [832, 480], "quick": [640, 352]},
                "9:16": {"draft": [480, 832]},
                "1:1": {"draft": [640, 640]},
            },
            # The size each shape's keyframe stills are made at.
            "stills": {"16:9": [1280, 736], "9:16": [736, 1280], "1:1": [960, 960]},
            # How much longer the Standard profile takes than Lightning, for a
            # time estimate only. No long take has been rendered at Standard;
            # this is the ratio of one 81-frame clip at each speed (793 s
            # against 155 s, 832x480, 2026-11-23, see below).
            "standard_slowdown": 5.1,
            # A bridge is one clip between two videos: the last lead_frames of
            # the first are pinned at its start and the first tail_frames of the
            # second at its end. After the first frame this model packs four
            # frames into each latent step, so the tail run starts on a step
            # boundary: 8 frames from frame 73 arrived at 1.68x the motion
            # around it, 9 frames from frame 72 at 4.48x (640x352, Lightning,
            # 2026-12-09).
            #
            # "canvases" lists the sizes a bridge has been rendered and looked
            # at (2026-12-09, Lightning): one pan into a crane shot of the same
            # harbor at each 16:9 size, and a five-second gap in one push-in at
            # 9:16 and 1:1. Each was one continuous move; the hardest change
            # where the bridge leaves or arrives was 1.3-2.4x the motion around
            # it. Two shots with little in common (a close-up into a wide view)
            # got a near cut at the start of the bridge, 3.2x, at 1280x736.
            # "measured" is the render time of each size.
            "bridge": {
                "frames": 81, "fps": 16, "lead_frames": 9, "tail_frames": 8,
                "canvases": {
                    "16:9": {"full": [1280, 736], "draft": [832, 480], "quick": [640, 352]},
                    "9:16": {"draft": [480, 832]},
                    "1:1": {"draft": [640, 640]},
                },
                "measured": [
                    {"date": "2026-12-09", "card_vram_gb": 16, "width": 640, "height": 352,
                     "speed_profile": "lightx2v-4", "seconds": 124},
                    {"date": "2026-12-09", "card_vram_gb": 16, "width": 832, "height": 480,
                     "speed_profile": "lightx2v-4", "seconds": 149},
                    {"date": "2026-12-09", "card_vram_gb": 16, "width": 1280, "height": 736,
                     "speed_profile": "lightx2v-4", "seconds": 418},
                    {"date": "2026-12-09", "card_vram_gb": 16, "width": 480, "height": 832,
                     "speed_profile": "lightx2v-4", "seconds": 139},
                    {"date": "2026-12-09", "card_vram_gb": 16, "width": 640, "height": 640,
                     "speed_profile": "lightx2v-4", "seconds": 134},
                ],
            },
        },
        # An 8 GB card runs these experts with the weights kept in system memory.
        # Measured 2026-11-23 on ComfyUI 0.46.0 with a second process holding the
        # rest of a 16 GB RTX 40-series card (8188 MB left for everything, about
        # 5.9 GB of it free when the render began): 832x480, 81 frames, start
        # image; Standard 25 steps in 793 s, Lightning 4 steps in 155 s, card peak
        # 5.9-6.0 GB, clean frames in both. Not measured: a real 8 GB card, less
        # than 59 GB of system memory, sizes above 832x480, 6 GB cards.
        "min_vram_gb": 8,
        "vram_mb_paged": 4800,
        # ComfyUI's ck (Comfy Kitchen INT8) attention put NaN patch tokens into these
        # experts' latents, decoded as black rectangles: 6 of 9 Lightning renders at
        # 960x544, seed 1984, 16 GB card (2026-09-12). The same graphs with PyTorch
        # attention had NaN 0 and clean frames. On the maintainer's box the 4-step
        # Lightning profile under ck damaged 15 of 24 clips, while 25-step Standard
        # renders under ck were clean. The graph pins PyTorch whenever the ComfyUI
        # launch (GUAARDVARK_COMFYUI_ATTENTION) asks for a backend not verified for
        # the profile being rendered.
        "attention": "pytorch",
        "attention_verified": {"pytorch": ["*"], "ck": ["standard"]},
    },
    "wan22-5b": {
        "license": _APACHE,
        "name": "Wan 2.2 TI2V-5B (fp16)",
        "description": "Single 5B text+image-to-video model. Native 1280x704 @ 24fps. Renders on cards from 6 GB up; holds whole on 12 GB and larger.",
        "hf_repo": "Comfy-Org/Wan_2.2_ComfyUI_Repackaged",
        "local_subdir": "diffusion_models",
        "files": [
            {"src": "split_files/diffusion_models/wan2.2_ti2v_5B_fp16.safetensors", "dst": "wan2.2_ti2v_5B_fp16.safetensors"},
        ],
        # TI2V-5B uses the NEW Wan 2.2 VAE (16x16x4), not the 2.1 VAE the A14B uses.
        "requires": ["wan22-vae", "wan-umt5"],
        "size_gb": 9.5,
        "vram_mb": 11000,
        "type": "wan",
        "dimension_alignment": 32,
        "max_pixel_area": 1_000_000,
        # Landscape, its transpose, and square. The earlier claim that off-native
        # frames "come back warped" does not survive the evidence: the output
        # directory holds seven 1:1 Wan I2V renders (512x512 and 736x736,
        # 2026-08-14), one of them the project's own demo clip.
        #
        # What actually warped was the sampler shift. It was scaled by pixel area,
        # so every non-native size sampled at 3.0-4.8 against the 8.0 these models
        # are trained at, and the result was the colour bleed reported as "rainbow
        # morphs". Forbidding the ratio treated the symptom; the shift is fixed at
        # its source instead. The area clamp below still applies.
        "aspect_ratios": ["16:9", "9:16", "1:1"],
        "min_steps": 20,
        "default_steps": 20,
        "native_fps": 24,
        "max_frames": 121,
        # Wall-clock per music-video cut (see wan22-14b-i2v). Median 86 s between
        # finished cuts over a 27-cut video (2026-10-13, 16 GB RTX 40-series card,
        # 832x480, 25 steps, RIFE 2x, storyboards rendered beforehand); cuts ran
        # 34-121 frames, 73 s at 36 frames and 181 s at 121, so a plan of long
        # cuts takes longer than this.
        "music_video_cut_s": {"seconds": 86, "steps": 25, "width": 832, "height": 480, "frames": 47,
                              "card_vram_gb": 16},
        # Holds whole on a 12 GB card. Below that ComfyUI's dynamic loader keeps
        # part of the 9.5 GB of weights in system memory. Measured 2026-11-23 on
        # ComfyUI 0.46.0 with a second process holding the rest of a 16 GB RTX
        # 40-series card, so 8188 MB and then 6144 MB were left for everything
        # (desktop, backend, ComfyUI): 1280x704, 121 frames, 20 steps, text and
        # image to video, rendered clean in 326-330 s at 12.5-12.8 s/step at both
        # sizes; card peak 6.7-7.1 GB of the 8 and 5.7 GB of the 6. The 6 GB run
        # started with 3970 MB free, which is what the paged booking plus the
        # 1 GB fit margin asks for. Not measured: a real 6 or 8 GB card, less
        # than 59 GB of system memory, 4 GB cards.
        "min_vram_gb": 6,
        "vram_mb_paged": 2900,
        # video_wan2_2_5B_ti2v: KSampler cfg 5 (the 14B templates use 3.5).
        "cfg_when_unset": 5.0,
    },
    "wan-vae": {
        "license": _APACHE,
        "name": "Wan 2.1/2.2 VAE",
        "description": "Required by all Wan video models. Shared between versions.",
        "hf_repo": "QuantStack/Wan2.2-T2V-A14B-GGUF",
        "local_subdir": "vae",
        # Repo name is Wan2.1_VAE.safetensors; ComfyUI's VAELoader expects the
        # lowercase wan_2.1_vae.safetensors — download maps one to the other.
        "files": [
            {"src": "VAE/Wan2.1_VAE.safetensors", "dst": "wan_2.1_vae.safetensors"},
        ],
        "size_gb": 0.25,
        "vram_mb": 0,
        "type": "vae",
    },
    "wan22-vae": {
        "license": _APACHE,
        "name": "Wan 2.2 VAE",
        "description": "Required by Wan 2.2 TI2V-5B — 16x16x4 compression, NOT interchangeable with the 2.1 VAE.",
        "hf_repo": "Comfy-Org/Wan_2.2_ComfyUI_Repackaged",
        "local_subdir": "vae",
        "files": [
            {"src": "split_files/vae/wan2.2_vae.safetensors", "dst": "wan2.2_vae.safetensors"},
        ],
        "size_gb": 1.4,
        "vram_mb": 0,
        "type": "vae",
    },
    "wan-umt5": {
        "license": _APACHE,
        "name": "UMT5-XXL Text Encoder (FP8)",
        "description": "Required by Wan 2.1/2.2 models for text encoding.",
        "hf_repo": "Osrivers/umt5_xxl_fp8_e4m3fn_scaled.safetensors",
        "local_subdir": "text_encoders",
        "files": [
            {"src": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "dst": "umt5_xxl_fp8_e4m3fn_scaled.safetensors"},
        ],
        "size_gb": 6.3,
        "vram_mb": 0,
        "type": "encoder",
    },
    # Wan 2.2 S2V: a singing (or speaking) performer from one still and a voice
    # track. Its own family ("wan_s2v", not "wan") so no text- or
    # image-to-video picker offers it; the Music Video Director calls it for
    # the cuts it marks as singing. License: Apache-2.0 per the Wan-AI/Wan2.2-
    # S2V-14B model card (re-read 2026-12-03), no territory or disclosure clause;
    # the GGUF repack inherits it.
    "wan22-s2v-14b": {
        "license": _APACHE,
        "license_source": "huggingface.co/Wan-AI/Wan2.2-S2V-14B model card, read 2026-12-03",
        "name": "Wan 2.2 S2V 14B singer (GGUF Q5_K_M)",
        "description": "Sings or speaks a voice track from one still: lips, jaw and head move with "
                       "the words. Used by Music Video's Singer on camera.",
        "hf_repo": "QuantStack/Wan2.2-S2V-14B-GGUF",
        "local_subdir": "unet",
        "files": [
            {"src": "Wan2.2-S2V-14B-Q5_K_M.gguf", "dst": "Wan2.2-S2V-14B-Q5_K_M.gguf"},
        ],
        "requires": ["wav2vec2-large-english", "melband-roformer-vocals", "wan-vae", "wan-umt5"],
        "size_gb": 14.0,
        # Booked like the Wan 2.2 I2V GGUF experts: ComfyUI's loader pages the
        # 15 GB of weights through whatever the card has free, so the peak follows
        # the free memory rather than a fixed need. One render peaked at
        # 12,370 MiB on the card with ~860 MiB held by other processes
        # (2026-12-03, 16 GB RTX 40-series, 832x480, 77 frames, 20 steps, PyTorch
        # attention, ComfyUI 0.46.0, --reserve-vram 1.0); booking that 11.5 GB plus
        # the fit margin turned a music-video cut away with 12.9 GB free.
        "vram_mb": 11000,
        # A 14B GGUF like the Wan 2.2 I2V experts, which crawl under the 5 GB
        # reserve MiniMax H3 asks for (see wan22-14b-i2v); ask for 1 GB.
        "comfyui_reserve_vram_gb": 1.0,
        "type": "wan_s2v",
        "modes": ["s2v"],
        "audio_in": True,
        "dimension_alignment": 16,
        # 832x480 is the only size rendered here (21 music-video cuts,
        # 2026-11-18/19, 16 GB card). Larger canvases are unmeasured, so the
        # area is held to it until they are.
        "max_pixel_area": 832 * 480,
        "aspect_ratios": ["16:9"],
        "min_steps": 20,
        "default_steps": 20,
        "native_fps": 16,
        # One pass; 85 frames rendered once (705 s) but 81 is the tested ceiling.
        "max_frames": 81,
        # A continuous sung take: further passes extend the first one, each
        # conditioned on the frames before it (WanSoundImageToVideoExtend, as
        # ComfyUI's video_wan2_2_14B_s2v template chains them).
        # Measured 2026-12-04, 16 GB card, Lightning, 832x480, RIFE 2x: a two-pass
        # take (158 frames, 9.8 s) in 219 s against 135 s for one pass, card peak
        # 12.8 GB, tiled decode, no visible join at the pass boundary, and lip
        # sync r +0.46 against +0.30 and +0.44 for single passes of the same
        # singer. Takes of three to five passes are not yet measured.
        "long_take": {"extend": True, "pass_frames": 77, "max_frames": 400,
                      "measured": {"passes": 2, "seconds": 219, "card_peak_mb": 12765}},
        # One cut through this graph: 904 s for the render with RIFE 2x, 77
        # frames, 20 steps, 832x480, PyTorch attention (44 s per step), 16 GB
        # RTX 40-series, ComfyUI 0.46.0 (2026-12-03). The same graph under ck
        # attention took 625-656 s over 21 renders of music video 16
        # (2026-11-18/19), with no black tiles reported, but ck was never
        # checked for NaN on this model, so the PyTorch pin and figure stand.
        "music_video_cut_s": {"seconds": 904, "steps": 20, "width": 832, "height": 480, "frames": 77,
                              "card_vram_gb": 16},
        "attention": "pytorch",
        "attention_verified": {"pytorch": ["*"]},
        # What "Render in full" gives a quick clip. Measured 2026-12-25 on spoken
        # lines of 3 to 4 s (832x480, 49 and 61 frames, 16 GB RTX 50-series), one
        # still, voice and seed at 4 and at 25 steps: the mouth keeps the same
        # timing offset; on the one clip whose head was tracked it turns the same
        # way (r 0.89) with about half the movement at 4 steps; and 25 steps take 20 to 28 minutes on
        # lines of 2 to 3 s, against 2 to 3.
        "full_render": {"speed_profile": "standard", "steps": 25},
        # A finished 832x480 take drawn again at 1280x720: its frames go back in
        # as the start of a short render on the same still and voice. Measured
        # 2026-12-25 on two spoken takes (16 GB RTX 50-series, CFG 6): 61 frames
        # in 22.5 min and 49 in 16.7, the mouth following the take at r 0.95 and
        # 0.97, detail (Laplacian variance) 30 -> 40 and 27 -> 35 against the
        # take stretched to the same size. At denoise 0.45 there was no more
        # detail and the lips and eyes left the take. The skin turns pinker, so
        # the take's broad color is put back afterwards. A longer take is drawn
        # in runs of max_frames that share ``overlap`` frames.
        "redraw": {"width": 1280, "height": 720, "denoise": 0.3, "steps": 6, "max_frames": 61, "overlap": 9},
        # Lightning: ComfyUI's own video_wan2_2_14B_s2v template runs this model
        # with the T2V high-noise lightx2v LoRA at 4 steps, CFG 1 (its note:
        # "many keys didn't match", output still usable). Measured 2026-12-04 on
        # one music-video cut (832x480, 77 frames, RIFE 2x, PyTorch attention,
        # 16 GB card) over three seeds: 104-116 s against 882-948 s at 20 steps,
        # the same face and grain, lip motion within the spread seeds give the
        # standard profile. Its widest mouth openings fall short of the standard
        # unless the start still is already mid-note.
        "speed_profiles": {
            "standard": {"label": "Standard (20 steps)", "steps": 20, "min_steps": 20},
            "lightx2v-4": {
                "label": "Lightning (4 steps, lightx2v LoRA)",
                "lora": "wan22-t2v-lightx2v-high",
                "strength": 1.0, "steps": 4, "min_steps": 4, "cfg": 1.0,
                "experimental": True,
                # At 4 steps the singer's body holds the pose of its still whatever
                # the prompt says. Measured 2026-12-22 (832x480, 49 frames, a full
                # figure in mid-step, seed 1234): two prompts that ask for a walk
                # both stand in place; the standard profile walks; and this
                # profile walks when it carries on (ref_motion) from a clip of the
                # same still walking, made on an image-to-video model. A caller
                # that wants the body or the camera to travel renders that start first.
                "motion_lead_in": True,
            },
        },
    },
    "wan22-s2v-14b-q4": {
        "license": _APACHE,
        "license_source": "huggingface.co/Wan-AI/Wan2.2-S2V-14B model card, read 2026-12-03",
        "name": "Wan 2.2 S2V 14B singer, smaller build (GGUF Q4_K_S)",
        "description": "The singer at Q4_K_S: 13.0 GB against 15.0 GB, so less of it waits in system "
                       "memory on a 16 GB card. Same graph and settings as the Q5_K_M build.",
        # Not yet measured against the Q5_K_M build: speed and lip sync are to be
        # compared on the same Long Take singer clip before it is offered as a default.
        "hf_repo": "QuantStack/Wan2.2-S2V-14B-GGUF",
        "local_subdir": "unet",
        "files": [
            {"src": "Wan2.2-S2V-14B-Q4_K_S.gguf", "dst": "Wan2.2-S2V-14B-Q4_K_S.gguf"},
        ],
        "requires": ["wav2vec2-large-english", "melband-roformer-vocals", "wan-vae", "wan-umt5"],
        "size_gb": 13.0,
        # Booking, size limit, attention and Lightning as on wan22-s2v-14b (the Q5_K_M build), where they were measured.
        "vram_mb": 11000,
        "comfyui_reserve_vram_gb": 1.0,
        "type": "wan_s2v",
        "modes": ["s2v"],
        "audio_in": True,
        "dimension_alignment": 16,
        "max_pixel_area": 832 * 480,
        "aspect_ratios": ["16:9"],
        "min_steps": 20,
        "default_steps": 20,
        "native_fps": 16,
        "max_frames": 81,
        # Chained passes as on the Q5_K_M build; their timing on this build is not measured yet.
        "long_take": {"extend": True, "pass_frames": 77, "max_frames": 400},
        "attention": "pytorch",
        "attention_verified": {"pytorch": ["*"]},
        "speed_profiles": {
            "standard": {"label": "Standard (20 steps)", "steps": 20, "min_steps": 20},
            "lightx2v-4": {
                "label": "Lightning (4 steps, lightx2v LoRA)",
                "lora": "wan22-t2v-lightx2v-high",
                "strength": 1.0, "steps": 4, "min_steps": 4, "cfg": 1.0,
                # As on the Q5_K_M build (see its note).
                "motion_lead_in": True,
                "experimental": True,
            },
        },
    },
    "wav2vec2-large-english": {
        "license": _APACHE,
        "license_source": "huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-english model card, read 2026-12-03",
        "name": "wav2vec2 large English audio encoder (fp16)",
        "description": "Required by Wan 2.2 S2V: turns the voice track into the features the mouth follows.",
        "hf_repo": "Comfy-Org/Wan_2.2_ComfyUI_Repackaged",
        "local_subdir": "audio_encoders",
        "files": [
            {"src": "split_files/audio_encoders/wav2vec2_large_english_fp16.safetensors",
             "dst": "wav2vec2_large_english_fp16.safetensors"},
        ],
        "size_gb": 0.63,
        "vram_mb": 0,
        "type": "audio_encoder",
    },
    # The singer's mouth follows the lead vocal alone, so the song is split
    # first. Weights: Kim's Mel-Band RoFormer vocal model, MIT per the
    # KimberleyJSN/melbandroformer model card (read 2026-12-03); the network code
    # is backend/services/vocal_separation (MIT, adapted from lucidrains/BS-RoFormer).
    "melband-roformer-vocals": {
        "license": _MIT,
        "license_source": "huggingface.co/KimberleyJSN/melbandroformer model card, read 2026-12-03",
        "name": "Mel-Band RoFormer vocal separator (fp16)",
        "description": "Splits a song into its lead vocal and the band, so a singer's lips follow the voice "
                       "and not the drums.",
        "hf_repo": "Kijai/MelBandRoFormer_comfy",
        "local_subdir": "diffusion_models",
        "files": [
            {"src": "MelBandRoformer_fp16.safetensors", "dst": "MelBandRoformer_fp16.safetensors"},
        ],
        "size_gb": 0.46,
        "vram_mb": 0,
        "type": "audio_separator",
    },
    "t5-encoder": {
        "license": _APACHE,
        "name": "T5-XXL Text Encoder (FP8)",
        "description": "Required by CogVideoX models for text encoding.",
        "hf_repo": "comfyanonymous/flux_text_encoders",
        "local_subdir": "clip",
        # CogVideoX workflow's CLIPLoader loads clip/t5/google_t5-v1_1-xxl_
        # encoderonly-fp8_e4m3fn.safetensors — the flux t5xxl fp8 IS that
        # encoder, just under a different name, so we rename on download.
        "files": [
            {"src": "t5xxl_fp8_e4m3fn.safetensors", "dst": "t5/google_t5-v1_1-xxl_encoderonly-fp8_e4m3fn.safetensors"},
        ],
        "size_gb": 4.6,
        "vram_mb": 0,
        "type": "encoder",
    },
    "codeformer": {
        "license": model_license.S_LAB_1,
        "name": "CodeFormer (Face Restore)",
        "description": "Post-processing weights for Fix Anatomy — restores faces and reduces anatomy "
                       "defects after video generation. Requires the facerestore_cf ComfyUI node "
                       "(installed automatically when ComfyUI starts).",
        "local_subdir": "facerestore_models",
        "direct_urls": [
            {
                "url": "https://github.com/sczhou/CodeFormer/releases/download/v0.1.0/codeformer.pth",
                "dst": "codeformer.pth",
            }
        ],
        "requires": ["facerestore-facedetection"],
        # The custom node folder whose classes load this file (face_restore_refusal).
        "custom_node": "facerestore_cf",
        # Published sizes in bytes (Content-Length of each file's URL, read 2026-11-23).
        "file_bytes": {"codeformer.pth": 376637898},
        "size_gb": 0.35,
        "vram_mb": 0,
        "type": "facerestore",
    },
    # facerestore_cf finds faces with these before CodeFormer restores them, and
    # downloads them on first use when they are missing from models/facedetection.
    # Same files from the same release URLs the node itself would fetch (the
    # face detection model the video workflow names, retinaface_resnet50).
    "facerestore-facedetection": {
        # The parser file is fetched from the CodeFormer release (S-Lab, non-commercial).
        # facexlib publishes a file of the same name and size under MIT; the two were
        # not hash-compared, so the release it comes from decides.
        "license": model_license.S_LAB_1,
        "name": "Face detector and parser (CodeFormer)",
        "description": "RetinaFace ResNet50 detector and ParseNet parser the CodeFormer face "
                       "restore node finds faces with. Lands in models/facedetection.",
        "local_subdir": "facedetection",
        "direct_urls": [
            {
                "url": "https://github.com/xinntao/facexlib/releases/download/v0.1.0/detection_Resnet50_Final.pth",
                "dst": "detection_Resnet50_Final.pth",
            },
            {
                "url": "https://github.com/sczhou/CodeFormer/releases/download/v0.1.0/parsing_parsenet.pth",
                "dst": "parsing_parsenet.pth",
            },
        ],
        # Published sizes in bytes (Content-Length of each file's URL, read 2026-11-23).
        "file_bytes": {"detection_Resnet50_Final.pth": 109497761, "parsing_parsenet.pth": 85331193},
        "size_gb": 0.19,
        "vram_mb": 0,
        "type": "encoder",
    },
    # The Frame-Interpolation node fetches this from GitHub the first time a render
    # interpolates when it is missing, so every video model's Install brings it.
    # It is optional: a model counts as installed without it, and only a render
    # that asks for frame interpolation is refused (interpolation_refusal).
    "rife49": {
        # Practical-RIFE weights (hzwer, MIT); the node that loads them is MIT too.
        "license": _MIT,
        "name": "RIFE 4.9 frame interpolation",
        "description": "Doubles a clip's frame rate after generation (smoother motion). Comes "
                       "with every video model's Install; renders without frame interpolation "
                       "do not need it.",
        "dest": "rife",
        # Fetched with the Install of every model of these types, not needed to render.
        "optional_companion_of": GENERATION_TYPES,
        "local_subdir": "rife",
        "direct_urls": [
            {
                "url": "https://github.com/Fannovel16/ComfyUI-Frame-Interpolation/releases/download/models/rife49.pth",
                "dst": "rife49.pth",
                # Same bytes as the copy the node itself fetches.
                "sha256": "e55fd00f3cc184e3c65961f4bb827a9da022e78eed36b055242c0ac30000d533",
            }
        ],
        "check_files": ["rife49.pth"],
        "file_bytes": {"rife49.pth": 21345274},
        "size_gb": 0.02,
        "vram_mb": 0,
        "type": "encoder",
    },
    "realesrgan-x2": {
        "license": model_license.BSD_3,
        "name": "Real-ESRGAN 2x Upscaler",
        "description": "Upscales video frames 2x after generation. Comes with every video "
                       "model's Install; renders without the upscale do not need it.",
        # Fetched with the Install of every model of these types, not needed to render:
        # only a render that asks for the upscale is refused without it (upscale_refusal).
        "optional_companion_of": GENERATION_TYPES,
        "hf_repo": "ai-forever/Real-ESRGAN",
        "hf_filename": "RealESRGAN_x2.pth",
        "local_subdir": "upscale_models",
        "check_files": ["RealESRGAN_x2.pth"],
        # Published sizes in bytes (Content-Length of each file's URL, read 2026-11-23).
        "file_bytes": {"RealESRGAN_x2.pth": 67061725},
        "size_gb": 0.07,
        "vram_mb": 0,
        "type": "upscaler",
    },
    # ── FLUX keyframe / storyboard IMAGE models ─────────────────────────────────
    # These are ComfyUI models (GGUF unet + encoders + VAE) that MUST live in
    # ComfyUI/models/{unet,clip,vae}, so they ride this registry's downloader (same
    # as Wan) rather than the diffusers Image-Models modal (which targets data/models/).
    # The filenames here are the SINGLE SOURCE OF TRUTH and must match the defaults
    # in comfyui_image_generator.py (FLUX_UNET / FLUX_T5 / FLUX_CLIP / FLUX_VAE and
    # the FLUX_DEV_* set) or the keyframe workflow throws "Value not in list".
    "flux-schnell": {
        "license": _APACHE,
        "name": "FLUX.1-schnell (keyframe / storyboard image model)",
        "description": "Default keyframe + storyboard image model (fast, ~8 steps, Apache-2.0). "
                       "Needed for cinematic keyframes and the video keyframe→I2V path. Pulls its "
                       "CLIP-L + T5 + VAE companions automatically.",
        "hf_repo": "city96/FLUX.1-schnell-gguf",
        "local_subdir": "unet",
        "files": [
            {"src": "flux1-schnell-Q8_0.gguf", "dst": "flux1-schnell-Q8_0.gguf"},
        ],
        "requires": ["flux-clip-l", "flux-t5-fp8", "flux-vae-ae"],
        "size_gb": 12.6,
        "vram_mb": 12000,
        "type": "flux",
    },
    "flux-dev": {
        "license": model_license.FLUX_DEV_NON_COMMERCIAL,
        "name": "FLUX.1-dev (high-fidelity keyframe — GATED)",
        "description": "Higher-fidelity keyframe model for the strongest character identity lock. "
                       "GATED: the install needs a Hugging Face token that has accepted the FLUX.1-dev "
                       "license, or the download 401s. Shares the CLIP-L + VAE companions; adds the FP16 T5.",
        "hf_repo": "black-forest-labs/FLUX.1-dev",
        "local_subdir": "unet",
        "files": [
            {"src": "flux1-dev.safetensors", "dst": "flux1-dev.safetensors"},
        ],
        "requires": ["flux-clip-l", "flux-t5-fp16", "flux-vae-ae"],
        "size_gb": 23.8,
        "vram_mb": 12000,
        "type": "flux",
    },
    "flux-clip-l": {
        "license": _MIT,
        "name": "FLUX CLIP-L Text Encoder",
        "description": "Required by every FLUX image model (schnell + dev). Loaded by DualCLIPLoader.",
        "hf_repo": "comfyanonymous/flux_text_encoders",
        "local_subdir": "clip",
        "files": [
            {"src": "clip_l.safetensors", "dst": "clip_l.safetensors"},
        ],
        "size_gb": 0.25,
        "vram_mb": 0,
        "type": "encoder",
    },
    "flux-t5-fp8": {
        "license": _APACHE,
        "name": "FLUX T5-XXL Text Encoder (FP8)",
        "description": "Required by FLUX.1-schnell. FP8 keeps it light for the 16GB card. "
                       "Installs to clip/t5/ to match the schnell workflow's loader path.",
        "hf_repo": "comfyanonymous/flux_text_encoders",
        "local_subdir": "clip",
        "files": [
            {"src": "t5xxl_fp8_e4m3fn.safetensors", "dst": "t5/t5xxl_fp8_e4m3fn.safetensors"},
        ],
        "size_gb": 4.9,
        "vram_mb": 0,
        "type": "encoder",
    },
    "flux-t5-fp16": {
        "license": _APACHE,
        "name": "FLUX T5-XXL Text Encoder (FP16)",
        "description": "Required by FLUX.1-dev (the dev branch loads the FP16 T5 directly from clip/).",
        "hf_repo": "comfyanonymous/flux_text_encoders",
        "local_subdir": "clip",
        "files": [
            {"src": "t5xxl_fp16.safetensors", "dst": "t5xxl_fp16.safetensors"},
        ],
        "size_gb": 9.8,
        "vram_mb": 0,
        "type": "encoder",
    },
    "flux-vae-ae": {
        "license": _APACHE,
        "name": "FLUX VAE (ae)",
        "description": "Shared autoencoder for all FLUX image models (schnell + dev). From the "
                       "ungated FLUX.1-schnell repo.",
        "hf_repo": "black-forest-labs/FLUX.1-schnell",
        "local_subdir": "vae",
        "files": [
            {"src": "ae.safetensors", "dst": "ae.safetensors"},
        ],
        "size_gb": 0.33,
        "vram_mb": 0,
        "type": "vae",
    },
    # ── FLUX.1 Kontext [dev] — instruction IMAGE EDITING (not video) ─────────────
    # Shares the ComfyUI models/ tree, so it rides this SSOT downloader alongside the
    # video entries. Drives "put a cowboy hat on this character"-style edits from chat.
    # NON-COMMERCIAL license. Companions (t5xxl_fp8, clip_l, ae.safetensors) are
    # already on disk from the FLUX stack and reused verbatim — NOT re-downloaded.
    "flux-kontext-dev": {
        "license": model_license.FLUX_DEV_NON_COMMERCIAL,
        "name": "FLUX.1 Kontext [dev] (GGUF Q6_K)",
        "description": "Natural-language image editing — edits an uploaded image from a text "
                       "instruction. Non-commercial license. ~10GB; fits 16GB with the fp8 T5 "
                       "encoder smart-offloaded.",
        "hf_repo": "QuantStack/FLUX.1-Kontext-dev-GGUF",
        "hf_filename": "flux1-kontext-dev-Q6_K.gguf",
        "local_subdir": "unet",
        "check_files": ["flux1-kontext-dev-Q6_K.gguf"],
        "size_gb": 9.85,
        "vram_mb": 14000,
        # The default follows the observation in the edit code that 20 steps
        # under-renders on this build. No min_steps is declared: a floor belongs
        # here only with a measured before/after comparison recorded beside it.
        "default_steps": 28,
        "type": "flux-edit",
    },
    # ── Qwen-Image-Edit 2509 FP8 — Chat editor + identity-in-a-new-scene ────────
    # Official Comfy-Org split files (Apache-2.0). FP8 is the 16 GB path; the 2511
    # bf16 blueprint wants ~40 GB and is not shipped. Sampler floor is Comfy's
    # own "Original" table (20 steps / CFG 2.5), not the 4-step Lightning LoRA.
    "qwen-image-vae": {
        "license": _APACHE,
        "name": "Qwen-Image VAE",
        "description": "Shared VAE for Qwen-Image and Qwen-Image-Edit.",
        "hf_repo": "Comfy-Org/Qwen-Image_ComfyUI",
        "local_subdir": "vae",
        "files": [
            {"src": "split_files/vae/qwen_image_vae.safetensors", "dst": "qwen_image_vae.safetensors"},
        ],
        "size_gb": 0.25,
        "vram_mb": 0,
        "type": "vae",
    },
    "qwen-image-clip": {
        # The repo this is fetched from is tagged with the Tencent Hunyuan license. The
        # file is Qwen2.5-VL 7B (Apache 2.0) and is byte-identical (sha256 cb5636d8...c5c0b4,
        # compared 2026-12-02) to the copy the Apache-2.0 Comfy-Org/Qwen-Image repo serves.
        "license": _APACHE,
        "name": "Qwen2.5-VL 7B text encoder (FP8)",
        "description": "CLIPLoader type=qwen_image for Qwen-Image-Edit. Same file Comfy's "
                       "official edit blueprint loads.",
        "hf_repo": "Comfy-Org/HunyuanVideo_1.5_repackaged",
        "local_subdir": "text_encoders",
        "files": [
            {
                "src": "split_files/text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors",
                "dst": "qwen_2.5_vl_7b_fp8_scaled.safetensors",
            },
        ],
        "size_gb": 8.9,
        "vram_mb": 0,
        "type": "encoder",
    },
    "qwen-image-edit": {
        "license": _APACHE,
        "name": "Qwen-Image-Edit 2509 (FP8)",
        "description": "Instruction image editing with up to three reference images — "
                       "identity-preserving new scenes, relight, text-on-image. Apache-2.0. "
                       "FP8 pack for a 16 GB card. Chat uses this for edit_image when installed.",
        "hf_repo": "Comfy-Org/Qwen-Image-Edit_ComfyUI",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "split_files/diffusion_models/qwen_image_edit_2509_fp8_e4m3fn.safetensors",
                "dst": "qwen_image_edit_2509_fp8_e4m3fn.safetensors",
            },
        ],
        "requires": ["qwen-image-clip", "qwen-image-vae"],
        "size_gb": 19.4,
        # Measured 2026-09-15 on a 16 GB card: ComfyUI loads 11.2 GB of the
        # FP8 transformer and offloads 8.2 GB; peak 14.7 GB used on the card
        # with 2.2 GB of other processes' contexts resident, 4.4 s/step, a
        # 20-step 768x1024 edit in 108 s. 14000 + the admission headroom asked
        # for more than the card has and refused every edit.
        "vram_mb": 12000,
        "min_steps": 20,
        # The picture is sampled at about this many megapixels, sides on this
        # grid (the model's 8x VAE times its 2x patch), with its shape kept;
        # the result is then resized to the size that was asked for. 1.0 is
        # the area the model's own reference encoder works at.
        "work_megapixels": 1.0,
        "work_grid": 16,
        # Outpainting, measured 2026-12-31 on four photos (a person cut at the
        # knees, a table, the inside of a PC, a truck outdoors). The join is
        # outpaint_join.mismatch: 0.8 to 1.7 on the pictures whose lines and
        # limbs met the photo, 3 to 13 on the ones that stepped. One 20-step
        # render at a megapixel stepped on the person; a half-megapixel draft
        # of 12 steps settles the same layout in a quarter of the time, so a
        # miss is thrown away early. Finished at 1.6 megapixels the grass came
        # out dotted and the road shifted; at 1.0 it did not. A finish at 0.6
        # keeps the draft's layout and gives it detail.
        "outpaint": {"draft_megapixels": 0.5, "drafts": 4, "good_join": 1.5, "finish_denoise": 0.6},
        "type": "qwen-edit",
    },
    # ── Qwen-Image 2.1 — text-to-image through ComfyUI ───────────────────────
    # Official Comfy-Org split files. The graph needs the TextEncodeQwenImage21
    # and QwenImage21Cache nodes (ComfyUI 0.37+); `comfy_nodes` is checked
    # against the running server's /object_info before a render is queued.
    # License: Qwen Research License, non-commercial research and evaluation
    # only (huggingface.co/Qwen/Qwen-Image-2.1/blob/main/LICENSE).
    "qwen-image-21-vae": {
        "license": QWEN_RESEARCH_LICENSE,
        "name": "Qwen-Image 2.1 VAE (bf16)",
        "description": "VAE for Qwen-Image 2.1 (Wan 2.2 layout, 16x, RGBA). Not the Qwen-Image 1.0 "
                       "or Qwen-Image-Edit VAE. Qwen Research License (non-commercial).",
        "hf_repo": "Comfy-Org/Qwen-Image-2.1",
        "local_subdir": "vae",
        "files": [
            {"src": "vae/qwen_image_2.1_vae_bf16.safetensors", "dst": "qwen_image_2.1_vae_bf16.safetensors"},
        ],
        "size_gb": 0.68,
        "vram_mb": 0,
        "type": "vae",
    },
    "qwen-image-21-clip": {
        "license": QWEN_RESEARCH_LICENSE,
        "name": "Qwen3-VL 8B text encoder (int8 convrot)",
        "description": "CLIPLoader type=qwen_image for Qwen-Image 2.1; the file the official "
                       "Comfy template loads. Qwen Research License (non-commercial).",
        "hf_repo": "Comfy-Org/Qwen-Image-2.1",
        "local_subdir": "text_encoders",
        "files": [
            {
                "src": "text_encoders/qwen3vl_8b_int8_convrot.safetensors",
                "dst": "qwen3vl_8b_int8_convrot.safetensors",
            },
        ],
        "size_gb": 9.35,
        "vram_mb": 0,
        "type": "encoder",
    },
    "qwen-image-21": {
        "license": QWEN_RESEARCH_LICENSE,
        "name": "Qwen-Image 2.1 (int8 convrot)",
        "description": "Text-to-image with a Qwen3-VL prose encoder, native 2K output, optional "
                       "transparent (RGBA) renders. Qwen Research License: non-commercial "
                       "research and evaluation only. Needs ComfyUI 0.37 or newer.",
        # The first ComfyUI release carrying the graph's nodes.
        "min_comfyui": "0.37",
        "hf_repo": "Comfy-Org/Qwen-Image-2.1",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "diffusion_models/qwen_image_2.1_int8_convrot.safetensors",
                "dst": "qwen_image_2.1_int8_convrot.safetensors",
            },
        ],
        "requires": ["qwen-image-21-clip", "qwen-image-21-vae"],
        "size_gb": 7.26,
        # Sampling defaults are the official Comfy-Org template's
        # (image_qwen_image_2_1_t2i: 25 steps, cfg 1.0, euler/simple, 1024x1024).
        # No step count below 25 has been compared, so there is no min_steps.
        "default_steps": 25,
        "default_cfg": 1.0,
        # Measured 2026-10-11 on a 16 GB card, ComfyUI 0.39 at the stock flags
        # (--reserve-vram 1.0, PyTorch attention): the Qwen3-VL encoder loads whole
        # (8.9 GB), then the transformer (6.8 GB), one at a time. Peak 11.3 GB used
        # on the card with 1.8 GB of other processes' contexts; 1024x1024 25 steps
        # in 22 s, 2048x2048 in 108 s. With --reserve-vram 8 ComfyUI streams the
        # transformer instead and peaks at 8.0 GB at the same 1024x1024 speed.
        "vram_mb": 9500,
        "comfy_nodes": ["TextEncodeQwenImage21", "QwenImage21Cache"],
        "type": "qwen-image",
    },
    # ── MOSS-Image — text-to-image through ComfyUI ───────────────────────────
    # OpenMOSS's 5B single-stream DiT, from the Comfy-Org split files. ComfyUI
    # 0.42.0 added the model (CLIPLoader type moss_image, EmptyFlux2LatentImage);
    # `comfy_nodes` is checked against the running server before a render is
    # queued. License: Apache 2.0 (huggingface.co/OpenMOSS-Team/MOSS-Image-SFT).
    "moss-image-vae": {
        "license": _APACHE,
        "name": "FLUX.2 small VAE (MOSS-Image)",
        "description": "The FLUX.2 small decoder MOSS-Image samples in. Apache 2.0.",
        "hf_repo": "Comfy-Org/MOSS-Image",
        "local_subdir": "vae",
        "files": [
            {"src": "vae/flux2-vae_small.safetensors", "dst": "flux2-vae_small.safetensors"},
        ],
        "size_gb": 0.25,
        "vram_mb": 0,
        "type": "vae",
    },
    "moss-image-clip": {
        "license": _APACHE,
        "name": "Qwen3.5 9B text encoder (w4a8 GPTQ, MOSS-Image)",
        "description": "CLIPLoader type=moss_image for MOSS-Image; the file the official "
                       "Comfy templates load. Apache 2.0.",
        "hf_repo": "Comfy-Org/MOSS-Image",
        "local_subdir": "text_encoders",
        "files": [
            {
                "src": "text_encoders/qwen3.5_9b_w4a8_gptq.safetensors",
                "dst": "qwen3.5_9b_w4a8_gptq.safetensors",
            },
        ],
        "size_gb": 7.34,
        "vram_mb": 0,
        "type": "encoder",
    },
    # What Cast character training on MOSS-Image reads besides the render files
    # (media_model_registry "moss-image", through ai-toolkit): the int8 Qwen3.5
    # encoder, because the trainer does not read the w4a8 file the render graph
    # loads, and the tokenizer, which the trainer looks up in the Hugging Face
    # cache under the model's own repo.
    "moss-image-clip-int8": {
        "license": _APACHE,
        "name": "Qwen3.5 9B text encoder (int8 convrot, MOSS-Image training)",
        "description": "The text encoder character training on MOSS-Image reads. Apache 2.0.",
        "hf_repo": "Comfy-Org/MOSS-Image",
        "local_subdir": "text_encoders",
        "files": [
            {
                "src": "text_encoders/qwen3.5_9b_int8_convrot.safetensors",
                "dst": "qwen3.5_9b_int8_convrot.safetensors",
            },
        ],
        "size_gb": 9.75,
        "vram_mb": 0,
        "type": "encoder",
    },
    "moss-image-tokenizer": {
        "license": _APACHE,
        "name": "MOSS-Image tokenizer (training)",
        "description": "The tokenizer character training on MOSS-Image reads. Lands in the "
                       "Hugging Face cache, where the trainer looks for it. Apache 2.0.",
        "hf_repo": "OpenMOSS-Team/MOSS-Image-SFT",
        "dest": "hf_cache",
        "local_subdir": "tokenizer",
        "files": [
            {"src": "tokenizer/tokenizer.json", "dst": "tokenizer.json"},
            {"src": "tokenizer/tokenizer_config.json", "dst": "tokenizer_config.json"},
            {"src": "tokenizer/chat_template.jinja", "dst": "chat_template.jinja"},
        ],
        "size_gb": 0.02,
        "vram_mb": 0,
        "type": "encoder",
    },
    "moss-image-encoder-config": {
        "license": _APACHE,
        "name": "Qwen3.5 9B configuration (MOSS-Image training)",
        "description": "The text encoder's configuration file, which the trainer reads from the "
                       "Hugging Face cache next to the single-file encoder. Apache 2.0.",
        "hf_repo": "Qwen/Qwen3.5-9B",
        "dest": "hf_cache",
        "local_subdir": "",
        "files": [{"src": "config.json", "dst": "config.json"}],
        "size_gb": 0.0,
        "vram_mb": 0,
        "type": "encoder",
    },
    "moss-image": {
        "license": _APACHE,
        "name": "MOSS-Image SFT (int8 convrot)",
        "description": "Text-to-image tuned for exact lettering in English and Chinese, posters "
                       "and layouts; reads long prose prompts. Apache 2.0. Needs ComfyUI 0.42 or newer.",
        # The first ComfyUI release carrying the graph's nodes.
        "min_comfyui": "0.42",
        "hf_repo": "Comfy-Org/MOSS-Image",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "diffusion_models/moss_image_sft_int8_convrot.safetensors",
                "dst": "moss_image_sft_int8_convrot.safetensors",
            },
        ],
        "requires": ["moss-image-clip", "moss-image-vae"],
        "size_gb": 5.41,
        # Sampling defaults are the official Comfy-Org template's
        # (image_moss_image_t2i: 25 steps, cfg 2.5, er_sde/simple, 1024x1024).
        "default_steps": 25,
        "default_cfg": 2.5,
        # Measured 2026-10-30 on a 16 GB card, ComfyUI 0.43.0, torch 2.6,
        # --reserve-vram 1, comfy-kitchen attention: the Qwen3.5 encoder (7.0 GB)
        # and then the transformer (5.2 GB) load whole, one at a time. Peak 9.6 GB
        # used on the card with 1.5 GB of other processes' contexts; 1024x1024 25
        # steps in 70 s, 1920x1088 in 136 s. With an 8 GB chat model resident the
        # loader offloads part of the transformer and the same render takes 72 s.
        "vram_mb": 8200,
        # The graph itself uses core nodes; MOSSImageLayoutPrompt ships in the
        # same ComfyUI release as the moss_image loader type, so its presence
        # is what tells a server that can load the model.
        "comfy_nodes": ["MOSSImageLayoutPrompt", "EmptyFlux2LatentImage"],
        "type": "moss-image",
    },
    # ── FLUX 3 Image Klein — text-to-image through ComfyUI ───────────────────
    # BFL's 5.6B open-weights FLUX 3 model, the step-distilled checkpoint, from
    # the gated Comfy split (accept the license on Hugging Face and log in with
    # `hf auth login` first). ComfyUI 0.41.0 added the model (CLIPLoader type
    # flux3). The model card says to run it with a prompt upsampler; the graph
    # runs BFL's Qwen3.5 upsampler through TextGenerate. License: FLUX Kommunity
    # License v1.0, commercial use only under US$5M annual revenue.
    "flux3-klein-vae": {
        "license": FLUX_KOMMUNITY_LICENSE,
        "name": "FLUX.2 VAE (FLUX 3 Klein)",
        "description": "The FLUX.2 autoencoder FLUX 3 Image Klein samples in.",
        "hf_repo": "black-forest-labs/flux-3-image-klein-comfy",
        "local_subdir": "vae",
        "files": [{"src": "vae/flux2-vae.safetensors", "dst": "flux2-vae.safetensors"}],
        "size_gb": 0.34,
        "vram_mb": 0,
        "type": "vae",
    },
    "flux3-klein-clip": {
        "license": _APACHE,
        "name": "Qwen3-VL 4B text encoder (int8 convrot, FLUX 3 Klein)",
        "description": "CLIPLoader type=flux3 for FLUX 3 Image Klein; the file the official templates load.",
        "hf_repo": "black-forest-labs/flux-3-image-klein-comfy",
        "local_subdir": "text_encoders",
        "files": [{"src": "text_encoders/qwen3vl_4b_int8_convrot.safetensors",
                   "dst": "qwen3vl_4b_int8_convrot.safetensors"}],
        "size_gb": 4.86,
        "vram_mb": 0,
        "type": "encoder",
    },
    "flux3-klein-upsampler": {
        "license": _APACHE,
        "name": "FLUX 3 prompt upsampler (Qwen3.5 9B w4a8)",
        "description": "Expands a short request into the full caption FLUX 3 Image Klein expects. Apache 2.0.",
        "hf_repo": "black-forest-labs/flux-3-image-klein-comfy",
        "local_subdir": "text_encoders",
        "files": [{"src": "text_encoders/qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors",
                   "dst": "qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors"}],
        "size_gb": 6.72,
        "vram_mb": 0,
        "type": "encoder",
    },
    "flux3-klein": {
        "license": FLUX_KOMMUNITY_LICENSE,
        "name": "FLUX 3 Image Klein (distilled, int8 convrot)",
        "description": "BFL's FLUX 3 open-weights model, step-distilled: text, layouts and native 4K. "
                       "FLUX Kommunity License: commercial use only under US$5M annual revenue. "
                       "Needs ComfyUI 0.41 or newer and a Hugging Face login.",
        # The first ComfyUI release carrying the graph's nodes.
        "min_comfyui": "0.41",
        "hf_repo": "black-forest-labs/flux-3-image-klein-comfy",
        "local_subdir": "diffusion_models",
        "files": [{"src": "diffusion_models/flux3-image-klein-int8-convrot.safetensors",
                   "dst": "flux3-image-klein-int8-convrot.safetensors"}],
        "requires": ["flux3-klein-clip", "flux3-klein-upsampler", "flux3-klein-vae"],
        "size_gb": 5.83,
        "default_steps": 15,
        "default_cfg": 1.0,
        "vram_mb": 9500,
        "comfy_nodes": ["Flux3LayoutPrompt", "TextGenerate", "EmptyFlux2LatentImage"],
        "type": "flux3",
    },
    # ── Ideogram 4 — text-to-image through ComfyUI ───────────────────────────
    # Ideogram's 9.3B single-stream DiT, from the Comfy-Org split files (the
    # official repos are gated; this one is not). ComfyUI 0.46 carries the
    # model (CLIPLoader type ideogram4, Ideogram4Scheduler). Two transformers:
    # the conditional one, and an unconditional one that runs the negative pass
    # of DualModelGuider. Prompts are plain prose or Ideogram's JSON caption.
    "ideogram4-vae": {
        "license": IDEOGRAM_NC_LICENSE,
        "name": "FLUX.2 VAE (Ideogram 4)",
        "description": "The FLUX.2 autoencoder Ideogram 4 samples in.",
        "hf_repo": "Comfy-Org/Ideogram-4",
        "local_subdir": "vae",
        "files": [{"src": "vae/flux2-vae.safetensors", "dst": "flux2-vae.safetensors"}],
        "size_gb": 0.34,
        "vram_mb": 0,
        "type": "vae",
    },
    "ideogram4-clip": {
        "license": IDEOGRAM_NC_LICENSE,
        "name": "Qwen3-VL 8B text encoder (fp8 scaled, Ideogram 4)",
        "description": "CLIPLoader type=ideogram4 for Ideogram 4; the file the official templates load.",
        "hf_repo": "Comfy-Org/Ideogram-4",
        "local_subdir": "text_encoders",
        "files": [{"src": "text_encoders/qwen3vl_8b_fp8_scaled.safetensors",
                   "dst": "qwen3vl_8b_fp8_scaled.safetensors"}],
        "size_gb": 10.59,
        "vram_mb": 0,
        "type": "encoder",
    },
    "ideogram4-uncond": {
        "license": IDEOGRAM_NC_LICENSE,
        "name": "Ideogram 4 unconditional transformer (int8 convrot)",
        "description": "Runs the negative pass of Ideogram 4's guidance; installed with the model.",
        "hf_repo": "Comfy-Org/Ideogram-4",
        "local_subdir": "diffusion_models",
        "files": [{"src": "diffusion_models/ideogram4_unconditional_int8_convrot.safetensors",
                   "dst": "ideogram4_unconditional_int8_convrot.safetensors"}],
        "size_gb": 9.58,
        "vram_mb": 0,
        "type": "encoder",
    },
    "ideogram4": {
        "license": IDEOGRAM_NC_LICENSE,
        "name": "Ideogram 4 (int8 convrot)",
        "description": "Ideogram's open-weights model: lettering, layouts and likeness; takes LoRAs. "
                       "Non-commercial license. Needs ComfyUI 0.46 or newer.",
        # The release this box's graph was checked against; Ideogram4Scheduler is
        # what tells a server that can load the model.
        "min_comfyui": "0.46",
        "hf_repo": "Comfy-Org/Ideogram-4",
        "local_subdir": "diffusion_models",
        "files": [{"src": "diffusion_models/ideogram4_int8_convrot.safetensors",
                   "dst": "ideogram4_int8_convrot.safetensors"}],
        "requires": ["ideogram4-clip", "ideogram4-uncond", "ideogram4-vae"],
        "size_gb": 9.58,
        # Sampling defaults are the official Comfy-Org template's "Default"
        # preset (image_ideogram4_t2i_int8: 20 steps, mu 0, std 1.75, euler,
        # DualModelGuider cfg 7 with CFGOverride 3 over the last 30%).
        "default_steps": 20,
        "default_cfg": 7.0,
        # Measured 2026-12-07 on a 16 GB card, ComfyUI 0.46, 1024x1024, 20 steps:
        # the card peaked at 13.4-13.5 GB with 2.9 GB held by other processes, the
        # encoder and the two transformers loaded in turn; 28-36 s a render.
        "vram_mb": 10600,
        "comfy_nodes": ["Ideogram4Scheduler", "DualModelGuider", "CFGOverride", "EmptyFlux2LatentImage"],
        "type": "ideogram4",
    },
    # The official MOSS-Image edit LoRA on the SFT transformer: instruction edits
    # of one photo through TextEncodeMOSSImageEdit (ComfyUI 0.43.0 added edit
    # LoRAs). Sampling is the official template's (image_moss_image_edit: 30
    # steps, cfg 4, euler/normal, skip-layer guidance on block 22, ~1 MP).
    # Compared 2026-10-30 through chat at 28 steps: a garment swap on a street
    # portrait kept face, pose and background; replacing a poster headline merged
    # the old and new words and dropped the footer, where Qwen-Image-Edit spelled
    # it exactly and kept the layout. 'auto' prefers Qwen-Image-Edit.
    "moss-image-edit": {
        "license": _APACHE,
        "name": "MOSS-Image Edit LoRA (rank 64)",
        "description": "Instruction edits of one photo on MOSS-Image: change a garment, an object "
                       "or a colour and keep the rest. Apache 2.0. Needs ComfyUI 0.43 or newer.",
        "hf_repo": "Comfy-Org/MOSS-Image",
        "local_subdir": "loras",
        "files": [
            {"src": "loras/moss_image_edit_lora_rank_64_bf16.safetensors",
             "dst": "moss_image_edit_lora_rank_64_bf16.safetensors"},
        ],
        "requires": ["moss-image", "moss-image-clip", "moss-image-vae"],
        "size_gb": 0.30,
        "default_steps": 30,
        "default_cfg": 4.0,
        "vram_mb": 8200,
        "comfy_nodes": ["TextEncodeMOSSImageEdit", "SkipLayerGuidanceDiTSimple"],
        "type": "moss-edit",
    },
    # ── PuLID-FLUX — one face photo → new prompt on flux-dev (no LoRA train) ──
    "pulid-antelopev2": {
        "license": model_license.INSIGHTFACE_MODELS,
        "name": "InsightFace AntelopeV2 (PuLID)",
        "description": "Face analysis pack PuLID-FLUX needs. Small ONNX files.",
        "hf_repo": "DIAMONIK7777/antelopev2",
        "local_subdir": "insightface/models/antelopev2",
        "files": [
            {"src": "1k3d68.onnx", "dst": "1k3d68.onnx"},
            {"src": "2d106det.onnx", "dst": "2d106det.onnx"},
            {"src": "genderage.onnx", "dst": "genderage.onnx"},
            {"src": "glintr100.onnx", "dst": "glintr100.onnx"},
            {"src": "scrfd_10g_bnkps.onnx", "dst": "scrfd_10g_bnkps.onnx"},
        ],
        "size_gb": 0.35,
        "vram_mb": 0,
        "type": "encoder",
    },
    "pulid-flux": {
        "license": _APACHE,
        "name": "PuLID-FLUX v0.9.1",
        "description": "Zero-shot face identity on FLUX.1-dev: attach a likeness, describe a "
                       "new scene. Needs flux-dev installed. Chat tool generate_identity. "
                       "Consent-gated — only a face the user has the right to use.",
        "hf_repo": "guozinan/PuLID",
        "local_subdir": "pulid",
        "files": [
            {"src": "pulid_flux_v0.9.1.safetensors", "dst": "pulid_flux_v0.9.1.safetensors"},
        ],
        "requires": ["pulid-antelopev2", "eva02-clip", "facexlib-face", "flux-dev"],
        "size_gb": 1.1,
        # Measured 2026-09-19 (matrix of fp8/bf16 x weight 0.8/1.0/1.3 x start 0.0/0.2,
        # synthetic late-sixties bearded reference, seed 1984, 20 steps 768x1024):
        # every cell kept the face once the node fix landed; weight 1.3 at start 0
        # let the identity override the prompt (the fedora vanished), weight 0.8
        # trimmed the beard, and 1.0 with start 0.2 kept the likeness and the scene.
        # bf16 vs fp8 made no visible difference, so the loader default (fp8) stays.
        "identity_defaults": {"weight": 1.0, "start_at": 0.2, "end_at": 1.0},
        # Measured 2026-09-15 on a 16 GB card: FLUX.1-dev FP8 + PuLID + EVA02
        # + InsightFace peaked at 14.6 GB used with 2.2 GB of other processes'
        # contexts resident; a 20-step 768x1024 render in 28 s.
        "vram_mb": 12000,
        "min_steps": 20,
        "type": "pulid",
    },
    # ── PuLID companions the custom node would otherwise fetch on its own ──
    # ComfyUI-PuLID-Flux loads EVA02-CLIP through hf_hub_download and facexlib's
    # detector and parser from GitHub on first use. Installed here instead, into
    # the exact places those loaders read: the Hugging Face cache (ComfyUI runs
    # with HF_HUB_OFFLINE=1, so a cache hit is the only way the node finds it)
    # and facexlib's own weights folder. `dest` names that home; see
    # resolve_entry_dir().
    "eva02-clip": {
        "license": _MIT,
        "name": "EVA02-CLIP-L/14 336 (PuLID)",
        "description": "Vision encoder PuLID-FLUX reads the face with. Lands in the "
                       "Hugging Face cache, where the PuLID node looks for it.",
        "hf_repo": "QuanSun/EVA-CLIP",
        "dest": "hf_cache",
        "local_subdir": "clip",
        "files": [
            {"src": "EVA02_CLIP_L_336_psz14_s6B.pt", "dst": "EVA02_CLIP_L_336_psz14_s6B.pt"},
        ],
        # Published sizes in bytes (Content-Length of each file's URL, read 2026-11-23).
        "file_bytes": {"EVA02_CLIP_L_336_psz14_s6B.pt": 856461210},
        "size_gb": 0.86,
        "vram_mb": 0,
        "type": "encoder",
    },
    "facexlib-face": {
        "license": _MIT,
        "name": "facexlib face detector and parser (PuLID, face restoration)",
        "description": "RetinaFace ResNet50 detector and the ParseNet and BiSeNet parsers "
                       "PuLID crops the face with, also used by image face restoration "
                       "(GFPGAN). Lands in facexlib's weights folder.",
        "dest": "facexlib",
        "local_subdir": "facedetection",
        "direct_urls": [
            {
                "url": "https://github.com/xinntao/facexlib/releases/download/v0.1.0/detection_Resnet50_Final.pth",
                "dst": "detection_Resnet50_Final.pth",
            },
            {
                "url": "https://github.com/xinntao/facexlib/releases/download/v0.2.2/parsing_parsenet.pth",
                "dst": "parsing_parsenet.pth",
            },
            # ApplyPulidFlux parses the face with init_parsing_model('bisenet').
            {
                "url": "https://github.com/xinntao/facexlib/releases/download/v0.2.0/parsing_bisenet.pth",
                "dst": "parsing_bisenet.pth",
            },
        ],
        # Published sizes in bytes (Content-Length of each file's URL, read 2026-11-23).
        "file_bytes": {"detection_Resnet50_Final.pth": 109497761, "parsing_parsenet.pth": 85331193, "parsing_bisenet.pth": 53289463},
        # The PuLID face check (face_reference.find_faces) imports facexlib, and
        # facexlib imports filterpy. An external ComfyUI cannot lend the backend
        # its Python for the check, so with one Install adds both to the backend
        # (issue #345): --no-deps, pinned, sha256 from PyPI (read 2026-12-08).
        "backend_packages": [
            {"module": "facexlib", "requirement": "facexlib==0.3.0"
             " --hash=sha256:245d58861537b820c616e8b3ef618ccfad2a24724a2d74be2b0542643c01a878"
             " --hash=sha256:7ae784a520eb52e05583e8bf9f68f77f45083239ac754d646d635017b49e7763"},
            {"module": "filterpy", "requirement": "filterpy==1.4.5"
             " --hash=sha256:4f2a4d39e4ea601b9ab42b2db08b5918a9538c168cff1c6895ae26646f3d73b1"},
        ],
        "size_gb": 0.25,
        "vram_mb": 0,
        "type": "encoder",
    },
    # Image face restoration (the restore_faces option of image generation,
    # backend/services/face_restoration_service.py) runs GFPGAN with Real-ESRGAN
    # x2plus as the background upscaler and reads both from
    # data/models/face_restoration; it never fetches them itself. GFPGAN's license
    # is the least permissive of the two (Real-ESRGAN is BSD-3), so it is the one
    # recorded.
    "gfpgan-face-restore": {
        "license": model_license.GFPGAN,
        "name": "GFPGAN v1.4 (image face restoration)",
        "description": "Restores faces in generated images when an image request asks for "
                       "face restoration. GFPGAN v1.4 and the Real-ESRGAN 2x upscaler it "
                       "pastes the faces back onto. Lands in data/models/face_restoration.",
        "dest": "face_restoration",
        "local_subdir": "face_restoration",
        "direct_urls": [
            {
                "url": "https://github.com/TencentARC/GFPGAN/releases/download/v1.3.0/GFPGANv1.4.pth",
                "dst": "GFPGANv1.4.pth",
            },
            {
                "url": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.1/RealESRGAN_x2plus.pth",
                "dst": "RealESRGAN_x2plus.pth",
            },
        ],
        "requires": ["facexlib-face"],
        # Published sizes in bytes (the release assets' size, read 2026-12-06). The
        # releases publish no checksum for either file.
        "file_bytes": {"GFPGANv1.4.pth": 348632874, "RealESRGAN_x2plus.pth": 67061725},
        "size_gb": 0.42,
        "vram_mb": 0,
        "type": "editing",
    },
    # ── Background removal (chat remove_background, Batch Image transparent
    # background). ONNX weights published by the rembg project; inference is
    # backend/services/background_removal.py on the onnxruntime already shipped.
    # Sizes are the release assets' Content-Length, read 2026-09-15.
    "bgremove-birefnet": {
        "license": _MIT,
        "name": "Background removal, BiRefNet general",
        "description": "Cuts the subject out of a photo with a clean alpha edge (hair, "
                       "thin parts). 1024 px matting; a few seconds on CPU. MIT.",
        "dest": "bgremove",
        "local_subdir": "background_removal",
        "direct_urls": [
            {
                "url": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/BiRefNet-general-epoch_244.onnx",
                "dst": "BiRefNet-general-epoch_244.onnx",
            },
        ],
        "size_gb": 0.97,
        "vram_mb": 0,
        "type": "editing",
    },
    "bgremove-u2net": {
        "license": _APACHE,
        "name": "Background removal, u2net",
        "description": "The small cut-out model: 320 px matting, under a second on CPU, "
                       "softer edges than BiRefNet. Apache-2.0.",
        "dest": "bgremove",
        "local_subdir": "background_removal",
        "direct_urls": [
            {
                "url": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx",
                "dst": "u2net.onnx",
            },
        ],
        "size_gb": 0.18,
        "vram_mb": 0,
        "type": "editing",
    },
    # ── Follow a picture (Image page) ────────────────────────────────────────
    # The Z-Image Turbo ControlNet and the CPU models that make its guides, read by
    # backend/services/picture_guide.py. Pinned to the files that were measured
    # (media_model_registry, zimage "control").
    "zimage-control": {
        "license": _APACHE,
        "license_source": "huggingface.co/alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1 model card, read 2027-01-01",
        "name": "Follow a picture (Z-Image ControlNet)",
        "description": "Z-Image Turbo pictures that follow the pose, depth or outline of a picture "
                       "you choose. Apache-2.0.",
        "hf_repo": "alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1",
        "dest": "picture_guide",
        "local_subdir": "picture_guide",
        "files": [
            {
                "src": "Z-Image-Turbo-Fun-Controlnet-Union-2.1-2602-8steps.safetensors",
                "dst": "Z-Image-Turbo-Fun-Controlnet-Union-2.1-2602-8steps.safetensors",
                "revision": "5155fc56d17821007d6f62ac192c09e0f0e72016",
                "sha256": "d1251cc7bc3486bc61d25c3be498ef394c31c85ddf4ee9137d2e933411f4a689",
            },
        ],
        "file_bytes": {"Z-Image-Turbo-Fun-Controlnet-Union-2.1-2602-8steps.safetensors": 6712485600},
        "requires": ["guide-depth", "guide-person", "guide-pose"],
        "size_gb": 6.25,
        "vram_mb": 0,
        "type": "editing",
    },
    "guide-depth": {
        "license": _APACHE,
        "license_source": "huggingface.co/depth-anything/Depth-Anything-V2-Small-hf model card, read 2027-01-01",
        "name": "Depth Anything V2 Small",
        "description": "Reads how far away each part of a picture is, for Follow a picture. Apache-2.0.",
        "hf_repo": "depth-anything/Depth-Anything-V2-Small-hf",
        "dest": "picture_guide",
        "local_subdir": "picture_guide",
        "files": [
            {
                "src": "model.safetensors",
                "dst": "depth/model.safetensors",
                "revision": "5426e4f0f36572d16453bbda7a8389317b1bef99",
                "sha256": "3152477ce0d8d6978d76b995120de97cb5b928701fd0f817769f59e249a16b70",
            },
            {
                "src": "config.json",
                "dst": "depth/config.json",
                "revision": "5426e4f0f36572d16453bbda7a8389317b1bef99",
                "sha256": "c56698d3643dde1f83ea2212759e6b31a22b8f827246a36dd007ee8a22b3ff75",
            },
            {
                "src": "preprocessor_config.json",
                "dst": "depth/preprocessor_config.json",
                "revision": "5426e4f0f36572d16453bbda7a8389317b1bef99",
                "sha256": "d41175c0d889477ca8fc67191e540faef14baf6275157b3fdecf78469e6bbf84",
            },
        ],
        "file_bytes": {
            "depth/model.safetensors": 99173660,
            "depth/config.json": 950,
            "depth/preprocessor_config.json": 775,
        },
        "size_gb": 0.1,
        "vram_mb": 0,
        "type": "editing",
    },
    "guide-person": {
        "license": _APACHE,
        "license_source": "huggingface.co/PekingU/rtdetr_r18vd_coco_o365 model card, read 2027-01-01",
        "name": "RT-DETR people finder",
        "description": "Finds the people in a picture, for Follow a picture. Apache-2.0.",
        "hf_repo": "PekingU/rtdetr_r18vd_coco_o365",
        "dest": "picture_guide",
        "local_subdir": "picture_guide",
        "files": [
            {
                "src": "model.safetensors",
                "dst": "person/model.safetensors",
                "revision": "386c43855d01bcd966e548f3296fbd2cd2a2a40b",
                "sha256": "eadade7a507b87cabe5d6a75b935dbd9fc59b1b843f36f7e3b24eafc856c0774",
            },
            {
                "src": "config.json",
                "dst": "person/config.json",
                "revision": "386c43855d01bcd966e548f3296fbd2cd2a2a40b",
                "sha256": "8493be71f51a1c0a741f8f71ec151039227579379de7bcba047c0470d9320c3c",
            },
            {
                "src": "preprocessor_config.json",
                "dst": "person/preprocessor_config.json",
                "revision": "386c43855d01bcd966e548f3296fbd2cd2a2a40b",
                "sha256": "ffb4b9461a1dad746be8f0f9c8330ed7743a1ba5fba4f75c232cd281b3d4c64a",
            },
        ],
        "file_bytes": {
            "person/model.safetensors": 80904152,
            "person/config.json": 5267,
            "person/preprocessor_config.json": 841,
        },
        "size_gb": 0.08,
        "vram_mb": 0,
        "type": "editing",
    },
    "guide-pose": {
        "license": _APACHE,
        "license_source": "huggingface.co/usyd-community/vitpose-base-simple model card, read 2027-01-01",
        "name": "ViTPose body pose",
        "description": "Reads each person's pose, for Follow a picture. Apache-2.0.",
        "hf_repo": "usyd-community/vitpose-base-simple",
        "dest": "picture_guide",
        "local_subdir": "picture_guide",
        "files": [
            {
                "src": "model.safetensors",
                "dst": "pose/model.safetensors",
                "revision": "a93ac0c67e0b7e2c55287d21d4c460c8f3c54d45",
                "sha256": "85375373893ddd3641f3912821073e53f5435f9e966e1dca59d004454bfe4fdf",
            },
            {
                "src": "config.json",
                "dst": "pose/config.json",
                "revision": "a93ac0c67e0b7e2c55287d21d4c460c8f3c54d45",
                "sha256": "72fc2f0fc29eef43e87aa0ddd4c1269c5226ae157a99d0057019dd40129fed7c",
            },
            {
                "src": "preprocessor_config.json",
                "dst": "pose/preprocessor_config.json",
                "revision": "a93ac0c67e0b7e2c55287d21d4c460c8f3c54d45",
                "sha256": "9b11cadc98c30b968a70cc1658ce1fbd74b721b0f21402a2ff8bc1dc9d1474a0",
            },
        ],
        "file_bytes": {
            "pose/model.safetensors": 343673076,
            "pose/config.json": 1798,
            "pose/preprocessor_config.json": 363,
        },
        "size_gb": 0.32,
        "vram_mb": 0,
        "type": "editing",
    },
    # ── TRELLIS.2 image-to-3D (ComfyUI built-in nodes) ───────────────────────
    # One picture in, a textured GLB out. Files are pinned to the Comfy-Org
    # revisions the measured run used, with their sha256, so an Install fetches
    # exactly what was measured. Graph and preset: backend/services/image_to_3d_data.py.
    "trellis2-int8": {
        "license": _MIT,
        "name": "TRELLIS.2 image-to-3D (int8)",
        "description": "Turns one picture into a textured 3D model (.glb) on this GPU: cut-out, "
                       "shape, texture, bake. Best with one subject on a plain background; "
                       "faces are approximate. MIT; its DINOv3 image encoder is under the DINOv3 "
                       "License (Built with DINOv3).",
        "hf_repo": "Comfy-Org/TRELLIS.2",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "diffusion_models/trellis_2_int8_convrot.safetensors",
                "dst": "trellis_2_int8_convrot.safetensors",
                "revision": "430a9d09b2416687018c8fe8edced2ad4858a439",
                "sha256": "d01952ad137213f6a868f86b6b877026276f84af5eec23069217475a0bad3a31",
            },
        ],
        "requires": ["trellis2-dinov3", "trellis2-shape-vae", "trellis2-texture-vae", "comfy-birefnet"],
        "size_gb": 5.25,
        # Measured 2026-10-17 on a 16 GB card, ComfyUI 0.39, int8_convrot, the
        # preset in image_to_3d_data.py: peak 9,346-9,448 MiB in ComfyUI
        # (10.8-11.0 GB on the card with ~1.7 GB of other contexts), 121-139 s a model.
        "vram_mb": 9500,
        # The node files it uses (nodes_trellis2, nodes_save_3d, mesh post-process)
        # first shipped in 0.39 and are unchanged in 0.43 and 0.46.
        "min_comfyui": "0.39",
        "type": "image-to-3d",
    },
    # The skeleton network behind Add moves on a 3D model. One checkpoint holds the
    # network and its skin decoder; backend/services/figure_moves loads it with
    # weights_only, so nothing in the file is executed.
    "figure-skeleton": {
        "license": _MIT,
        "license_source": "huggingface.co/VAST-AI/SkinTokens model card, read 2026-12-28",
        "name": "SkinTokens skeletons for 3D figures",
        "description": "Finds the skeleton in a 3D model of a standing person or robot, so it can walk, "
                       "run, dance and take cover. MIT.",
        "hf_repo": "VAST-AI/SkinTokens",
        "dest": "figure_moves",
        "local_subdir": "figure_moves",
        "files": [
            {
                "src": "experiments/articulation_xl_quantization_256_token_4/grpo_1400.ckpt",
                "dst": "skintokens_grpo_1400.ckpt",
                "revision": "79736cad0fd84de384d5eede659b4ebd24effe33",
                "sha256": "f4e4706a11cfb520cdde65156a0358545e4fbf8f36237aca01ea5e79d5cb5692",
            },
        ],
        "file_bytes": {"skintokens_grpo_1400.ckpt": 1131603979},
        "size_gb": 1.05,
        # Measured 2026-12-28 on a 16 GB card: 2,209 MiB at its peak, plus the
        # CUDA context of its own process.
        "vram_mb": 2800,
        "type": "image-to-3d",
    },
    "trellis2-dinov3": {
        "license": model_license.DINOV3_LICENSE,
        "name": "DINOv3 ViT-L image encoder (TRELLIS.2)",
        "description": "The image encoder TRELLIS.2 conditions on. Built with DINOv3; DINOv3 License.",
        "hf_repo": "Comfy-Org/TRELLIS.2",
        "local_subdir": "clip_vision",
        "files": [
            {
                "src": "clip_vision/dino_v3_vit_l.safetensors",
                "dst": "dino_v3_vit_l.safetensors",
                "revision": "430a9d09b2416687018c8fe8edced2ad4858a439",
                "sha256": "5cb785e458de7c460579082418af81f5c62380c181599344bdc60898c63468ee",
            },
        ],
        "size_gb": 1.21,
        "vram_mb": 0,
        "type": "clip_vision",
    },
    "trellis2-shape-vae": {
        "license": _MIT,
        "name": "TRELLIS.2 shape VAE (bf16)",
        "description": "Decodes TRELLIS.2 shape latents. MIT.",
        "hf_repo": "Comfy-Org/TRELLIS.2",
        "local_subdir": "vae",
        "files": [
            {
                "src": "vae/trellis_2_shape_vae_bf16.safetensors",
                "dst": "trellis_2_shape_vae_bf16.safetensors",
                "revision": "430a9d09b2416687018c8fe8edced2ad4858a439",
                "sha256": "de0cb4949a76c59ee5c091a995a69bcc8c51d5aeda939f0c641a50d2a72341f4",
            },
        ],
        "size_gb": 1.1,
        "vram_mb": 0,
        "type": "vae",
    },
    "trellis2-texture-vae": {
        "license": _MIT,
        "name": "TRELLIS.2 texture VAE (bf16)",
        "description": "Decodes TRELLIS.2 texture latents. MIT.",
        "hf_repo": "Comfy-Org/TRELLIS.2",
        "local_subdir": "vae",
        "files": [
            {
                "src": "vae/trellis_2_texture_vae_bf16.safetensors",
                "dst": "trellis_2_texture_vae_bf16.safetensors",
                "revision": "430a9d09b2416687018c8fe8edced2ad4858a439",
                "sha256": "714e5ebf094a610e12a8e3b5175c18a62f37f6ea4218acb6073644456b73ab0e",
            },
        ],
        "size_gb": 0.95,
        "vram_mb": 0,
        "type": "vae",
    },
    # ComfyUI's own BiRefNet loader (LoadBackgroundRemovalModel); a different
    # file from the ONNX one bgremove-birefnet installs for the backend.
    "comfy-birefnet": {
        "license": _MIT,
        "name": "BiRefNet cut-out for ComfyUI",
        "description": "Cuts the subject out before TRELLIS.2 builds the model. MIT.",
        "hf_repo": "Comfy-Org/BiRefNet",
        "local_subdir": "background_removal",
        "files": [
            {
                "src": "background_removal/birefnet.safetensors",
                "dst": "birefnet.safetensors",
                "revision": "25511f8787e51912e1480706b4e47b8f467fbf72",
                "sha256": "9ab37426bf4de0567af6b5d21b16151357149139362e6e8992021b8ce356a154",
            },
        ],
        "size_gb": 0.44,
        "vram_mb": 0,
        "type": "editing",
    },
    # ── LTX-2.3 (Lightricks) — 16GB Ada: distilled FP8 + Gemma FP4 ──────────────
    # Requires ComfyUI ≥ 0.16.1 (native LTX-2.3). Transformer-only FP8 lives in
    # diffusion_models/ (Kijai layout). Install click pulls Gemma + text projection
    # + video VAE so one Ready state is actually runnable.
    "ltx23-distilled-fp8": {
        "license": LTX2_LICENSE,
        "name": "LTX-2.3 Distilled FP8 (16GB)",
        "description": "Lightricks LTX-2.3 distilled 22B — FP8 for RTX 40xx 16GB. "
                       "8 steps, CFG=1. Up to ~10s (161 frames @ 16fps). T2V + I2V. "
                       "Pulls Gemma FP4 + text projection + video VAE.",
        "hf_repo": "Kijai/LTX2.3_comfy",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "diffusion_models/ltx-2.3-22b-distilled-1.1_transformer_only_fp8_scaled.safetensors",
                "dst": "ltx-2.3-22b-distilled-1.1_transformer_only_fp8_scaled.safetensors",
            },
        ],
        "requires": ["ltx-gemma-fp4", "ltx-text-projection", "ltx-vae", "ltx-audio-vae"],
        "size_gb": 25.2,
        # 14000 (not 16000): distilled FP8 + Gemma-on-CPU runs on 16GB cards; the
        # gpu_session fit check adds +1024MB margin, and 16000+1024 > ~16376 total
        # falsely blocked VideoGen batches that already rendered via the direct path.
        "vram_mb": 14000,
        # The model samples an audio latent alongside the video. Decoding it is
        # wired (audio_out=True mixes it into the clip) but stays off until one
        # render has been listened to: distilled LTX audio quality is unmeasured.
        "audio_out": False,
        "type": "ltx",
        "dimension_alignment": 32,
        "native_fps": 16,
        "max_frames": 161,
        "default_steps": 8,
        "min_steps": 8,
    },
    "ltx-gemma-fp4": {
        "license": LTX2_LICENSE,
        "name": "Gemma 3 12B IT (FP4) — LTX text encoder",
        "description": "Required by LTX-2.3 on 16/24GB. FP4 leaves headroom for the "
                       "transformer; BF16 Gemma will OOM beside it.",
        "hf_repo": "Comfy-Org/ltx-2",
        "local_subdir": "text_encoders",
        "files": [
            {
                "src": "split_files/text_encoders/gemma_3_12B_it_fp4_mixed.safetensors",
                "dst": "gemma_3_12B_it_fp4_mixed.safetensors",
            },
        ],
        "size_gb": 9.5,
        "vram_mb": 0,
        "type": "encoder",
    },
    "ltx-text-projection": {
        "license": LTX2_LICENSE,
        "name": "LTX-2.3 Text Projection",
        "description": "Maps Gemma embeddings into LTX-2.3 transformer space. Required "
                       "companion for DualCLIPLoader / LTX text encode.",
        "hf_repo": "Kijai/LTX2.3_comfy",
        "local_subdir": "text_encoders",
        "files": [
            {
                "src": "text_encoders/ltx-2.3_text_projection_bf16.safetensors",
                "dst": "ltx-2.3_text_projection_bf16.safetensors",
            },
        ],
        "size_gb": 2.3,
        "vram_mb": 0,
        "type": "encoder",
    },
    "ltx-vae": {
        "license": LTX2_LICENSE,
        "name": "LTX-2.3 Video VAE",
        "description": "Video VAE for LTX-2.3 decode. Required for transformer-only "
                       "checkpoints (VAE is not baked into the FP8 file).",
        "hf_repo": "Kijai/LTX2.3_comfy",
        "local_subdir": "vae",
        "files": [
            {
                "src": "vae/LTX23_video_vae_bf16.safetensors",
                "dst": "LTX23_video_vae_bf16.safetensors",
            },
        ],
        "size_gb": 1.45,
        "vram_mb": 0,
        "type": "vae",
    },
    "ltx-audio-vae": {
        "license": LTX2_LICENSE,
        "name": "LTX-2.3 Audio VAE",
        "description": "Required companion — LTX-2.3 is an AV model; empty audio latents "
                       "must be concatenated before sampling. also_link places it in "
                       "checkpoints/ where LTXVAudioVAELoader enumerates.",
        "hf_repo": "Kijai/LTX2.3_comfy",
        "local_subdir": "vae",
        "files": [
            {
                "src": "vae/LTX23_audio_vae_bf16.safetensors",
                "dst": "LTX23_audio_vae_bf16.safetensors",
                "also_link": "checkpoints",
            },
        ],
        "size_gb": 0.36,
        "vram_mb": 0,
        "type": "vae",
    },
    "ltx-distilled-lora": {
        "license": LTX2_LICENSE,
        "name": "LTX-2.3 Distilled LoRA v1.1",
        "description": "Optional — some native templates pair the LoRA with a dev "
                       "checkpoint. Not required for the distilled FP8 transformer path.",
        "hf_repo": "Kijai/LTX2.3_comfy",
        "local_subdir": "loras",
        "files": [
            {
                "src": "loras/ltx-2.3-22b-distilled-1.1_lora-dynamic_fro09_avg_rank_111_bf16.safetensors",
                "dst": "ltx-2.3-22b-distilled-1.1_lora-dynamic_fro09_avg_rank_111_bf16.safetensors",
            },
        ],
        "size_gb": 2.74,
        "vram_mb": 0,
        "type": "lora",
        # Pairs with an LTX-2.3 dev checkpoint, which is not registered; the distilled
        # FP8 model does not need it, so no adapter picker offers it.
        "applies_to": [],
        "adapter": False,
    },
    # ── LTX-2.5 (Lightricks) — 16GB Ada: distilled Comfy int8 + Gemma 4 int8 ──
    # Official ComfyUI T2V/I2V templates (0.32+). Gated repo: accept the license
    # on Hugging Face with the HF_TOKEN account before Install will succeed.
    # Gemma 4 ships with projections baked in — no DualCLIP / text_projection.
    "ltx25-distilled-int8": {
        "license": LTX2X_LICENSE,
        "name": "LTX-2.5 Distilled Int8 (16GB)",
        "description": "Lightricks LTX-2.5 distilled 22B — Comfy int8+convrot for "
                       "RTX 40xx 16GB. 8 steps, CFG=1. Up to ~10s. T2V + I2V. "
                       "Gated: accept Lightricks/LTX-2.5 on Hugging Face first. "
                       "Requires ComfyUI ≥ 0.32.0. Pulls Gemma 4 + DiffVAE + "
                       "audio VAE + spatial upscaler.",
        "hf_repo": "Lightricks/LTX-2.5",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "diffusion_models/ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors",
                "dst": "ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors",
            },
        ],
        "requires": [
            "ltx25-gemma4-int8",
            "ltx25-vae",
            "ltx25-audio-vae",
            "ltx25-spatial-upscaler",
        ],
        "size_gb": 20.03,
        "vram_mb": 14000,
        # System RAM below which the GGUF entry (ltx25-distilled-gguf) is
        # suggested instead. Inferred, not measured on a machine of this size:
        # with 28 GB RAM and ComfyUI limited to 22 GB the first int8 run was
        # killed by the memory cgroup at 22.9 GB (2026-12-03).
        "min_system_ram_gb": 32,
        # The model samples an audio latent alongside the video. Decoding it is
        # wired (audio_out=True mixes it into the clip) but stays off until one
        # render has been listened to: distilled LTX audio quality is unmeasured.
        "audio_out": False,
        "type": "ltx",
        "dimension_alignment": 32,
        # Two stages: half size on the 32 px grid, then the x2 latent upscaler,
        # so the file is always a multiple of 64 (832x480 came out 832x448,
        # 2026-09-25). Requests snap to the size the model produces.
        "output_alignment": 64,
        "native_fps": 16,
        "max_frames": 161,
        "default_steps": 8,
        "min_steps": 8,
    },
    # ── LTX-2.5 GGUF Q4_K_M — the same model for machines with less system RAM ──
    # The int8 pair is about 37 GB of files; on an RX 7900 XTX with 28 GB RAM
    # (ComfyUI limited to 22 GB) its first run was killed by the memory cgroup
    # at 22.9 GB (2026-12-03). The GGUF pair is about 23.5 GB and loads through
    # ComfyUI-GGUF (UnetLoaderGGUF + CLIPLoaderGGUF type ltxv); the Gemma 4
    # encoder needs the custom_nodes.patches/ComfyUI-GGUF.patch. VAEs and the
    # upscaler are the int8 entry's companions, so nothing is stored twice.
    "ltx25-distilled-gguf": {
        "license": LTX2X_LICENSE,
        "name": "LTX-2.5 Distilled GGUF Q4_K_M (less RAM)",
        "description": "The same LTX-2.5 distilled 22B as the int8 entry, quantized "
                       "to GGUF Q4_K_M for machines with less system RAM. T2V with "
                       "audio. The Gemma 4 encoder is gated: accept "
                       "elix3r/gemma4-12b-with-proj-ltx-2.5-GGUF and Lightricks/LTX-2.5 "
                       "on Hugging Face and log in first. Needs ComfyUI-GGUF with "
                       "Guaardvark's patch.",
        "hf_repo": "realrebelai/LTX-2.5_GGUFs",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "LTX-2.5-Distilled-Q4_K_M.gguf",
                "dst": "LTX-2.5-Distilled-Q4_K_M.gguf",
                "revision": "112436f97aaf99ce13ecb7b7eca7e2f6c128d3ec",
                "sha256": "41504b7ad8cc97bdaeef1513e1e42d333879dfed48eabcfdc3cbd680134012ba",
            },
        ],
        "requires": [
            "ltx25-gemma4-gguf",
            "ltx25-vae",
            "ltx25-audio-vae",
            "ltx25-spatial-upscaler",
        ],
        "loader": "gguf",
        # Listed beside the int8 entry and suggested in its place when the
        # machine has less system RAM than the int8 entry needs.
        "lower_ram_variant_of": "ltx25-distilled-int8",
        # Text-to-video only for now: image-to-video with these loaders is untested.
        "modes": ["t2v"],
        "size_gb": 15.09,
        "vram_mb": 14000,
        "audio_out": True,
        # Through Guaardvark's two-stage graph, text-to-video with audio, ComfyUI
        # 0.48.0 with the ComfyUI-GGUF patch: 161 frames at 16 fps (10 s),
        # interpolated x2 to 32 fps, 48 kHz audio. Seconds are the batch from
        # start to end, loading included. Picture and sound right; slight smearing
        # in one movement.
        "measured": {
            "date": "2026-12-11", "card": "RX 7900 XTX", "card_vram_gb": 24,
            "system_ram_gb": 28, "width": 768, "height": 512, "frames": 161,
            "seconds": 125, "ram_available_low_mb": 16800,
            "note": "two-stage graph through Guaardvark, first run including loading",
        },
        # ComfyUI directly: elix3r's one-stage smoke graph, euler_ancestral, cfg 1,
        # with audio; barking and a spoken line clearly audible.
        "measured_more": [
            {"date": "2026-12-09", "card": "RX 7900 XTX", "card_vram_gb": 24,
             "system_ram_gb": 28, "width": 768, "height": 512, "frames": 121,
             "seconds": 104, "ram_available_low_mb": 17600,
             "note": "one-stage graph in ComfyUI 0.46 directly"},
        ],
        "type": "ltx",
        "dimension_alignment": 32,
        "output_alignment": 64,
        "native_fps": 16,
        "max_frames": 161,
        "default_steps": 8,
        "min_steps": 8,
    },
    "ltx25-gemma4-gguf": {
        "license": LTX2X_LICENSE,
        "name": "Gemma 4 12B + proj (GGUF Q4_K_M) — LTX-2.5 text encoder",
        "description": "Text encoder for LTX-2.5 GGUF, projections baked in. Gated: "
                       "accept elix3r/gemma4-12b-with-proj-ltx-2.5-GGUF on Hugging Face "
                       "and log in first. Loads with CLIPLoaderGGUF only after "
                       "Guaardvark's ComfyUI-GGUF patch (architecture gemma4).",
        "hf_repo": "elix3r/gemma4-12b-with-proj-ltx-2.5-GGUF",
        "local_subdir": "text_encoders",
        "files": [
            {
                "src": "gemma4-12b-with-proj-ltx-2.5-Q4_K_M.gguf",
                "dst": "gemma4-12b-with-proj-ltx-2.5-Q4_K_M.gguf",
                "revision": "2a18e836d286eb0570ec9f013c3591eb8c614d57",
                "sha256": "add54057106a531383711accfaf17e341e234cbe953fdafbc6cd6b309fb5e356",
            },
        ],
        "size_gb": 8.41,
        "vram_mb": 0,
        "type": "encoder",
    },
    "ltx25-gemma4-int8": {
        "license": LTX2X_LICENSE,
        "name": "Gemma 4 12B + proj (Int8) — LTX-2.5 text encoder",
        "description": "Required by LTX-2.5. Projections are baked in (CLIPLoader, "
                       "not DualCLIP). Int8 so it can sit on CPU beside the "
                       "transformer on 16GB.",
        "hf_repo": "Lightricks/LTX-2.5",
        "local_subdir": "text_encoders",
        "files": [
            {
                "src": "text_encoders/gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors",
                "dst": "gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors",
            },
        ],
        "size_gb": 14.32,
        "vram_mb": 0,
        "type": "encoder",
    },
    "ltx25-vae": {
        "license": LTX2X_LICENSE,
        "name": "LTX-2.5 Video VAE (DiffVAE)",
        "description": "Diffusion video decoder for LTX-2.5. Official ComfyUI "
                       "templates use this, not the conv VAE.",
        "hf_repo": "Lightricks/LTX-2.5",
        "local_subdir": "vae",
        "files": [
            {
                "src": "vae/ltx-2.5-video-vae-bf16.safetensors",
                "dst": "ltx-2.5-video-vae-bf16.safetensors",
            },
        ],
        "size_gb": 1.37,
        "vram_mb": 0,
        "type": "vae",
    },
    "ltx25-audio-vae": {
        "license": LTX2X_LICENSE,
        "name": "LTX-2.5 Audio VAE",
        "description": "Required companion — LTX-2.5 is an AV model; empty audio "
                       "latents must be concatenated before sampling. also_link "
                       "places it in checkpoints/ where LTXVAudioVAELoader "
                       "enumerates (2026-08-14: fresh installs failed ComfyUI "
                       "validation because only vae/ received the file).",
        "hf_repo": "Lightricks/LTX-2.5",
        "local_subdir": "vae",
        "files": [
            {
                "src": "vae/ltx-2.5-audio-vae-bf16.safetensors",
                "dst": "ltx-2.5-audio-vae-bf16.safetensors",
                "also_link": "checkpoints",
            },
        ],
        "size_gb": 0.34,
        "vram_mb": 0,
        "type": "vae",
    },
    "ltx25-spatial-upscaler": {
        "license": LTX2X_LICENSE,
        "name": "LTX-2.5 Spatial Upscaler x2",
        "description": "Latent x2 spatial upsampler for the official two-stage "
                       "distilled pipeline. Stage 1 runs at half res so 16GB "
                       "output stays 768×512.",
        "hf_repo": "Lightricks/LTX-2.5",
        "local_subdir": "latent_upscale_models",
        "files": [
            {
                "src": "latent_upscale_models/ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors",
                "dst": "ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors",
            },
        ],
        "size_gb": 0.93,
        "vram_mb": 0,
        "type": "upscaler",
    },
    # ── HunyuanVideo (Tencent) — 13B, GGUF Q5_K_M sized for 16GB cards ──────
    # Base weights ship without a content filter. Native ComfyUI nodes plus the
    # ComfyUI-GGUF loader; the LLaVA-3 8B text encoder sits on CPU on ≤20GB
    # cards (same residency policy as Wan's UMT5).
    "hunyuan-t2v": {
        "license": HUNYUAN_LICENSE,
        "name": "HunyuanVideo 13B T2V (GGUF Q5_K_M)",
        "description": "Tencent HunyuanVideo 720p text-to-video. Cinematic motion, "
                       "strong prompt adherence, no content filter. ~9.5GB UNet; "
                       "LLaVA-3 text encoder loads on CPU on 16GB GPUs. 24fps, "
                       "frame counts 4n+1 (73 ≈ 3s).",
        "hf_repo": "city96/HunyuanVideo-gguf",
        "local_subdir": "unet",
        "files": [
            {"src": "hunyuan-video-t2v-720p-Q5_K_M.gguf", "dst": "hunyuan-video-t2v-720p-Q5_K_M.gguf"},
        ],
        "requires": ["hunyuan-llava-te", "hunyuan-clip-l", "hunyuan-vae"],
        "size_gb": 9.45,
        "vram_mb": 11000,
        "type": "hunyuan",
        "dimension_alignment": 16,
        "max_pixel_area": 1_000_000,
        "native_fps": 24,
        "max_frames": 129,
        "default_steps": 20,
        "min_steps": 20,
    },
    "hunyuan-i2v": {
        "license": HUNYUAN_LICENSE,
        "name": "HunyuanVideo 13B I2V (GGUF Q5_K_M)",
        "description": "Tencent HunyuanVideo-I2V (v2 'replace' weights) — image-to-video "
                       "that follows the start frame closely. Same text encoder + VAE "
                       "as the T2V model plus the LLaVA vision tower. 24fps, 4n+1 frames.",
        "hf_repo": "city96/HunyuanVideo-I2V-gguf",
        "local_subdir": "unet",
        "files": [
            {"src": "hunyuan-video-i2v-720p-Q5_K_M.gguf", "dst": "hunyuan-video-i2v-720p-Q5_K_M.gguf"},
        ],
        "requires": ["hunyuan-llava-te", "hunyuan-clip-l", "hunyuan-vae", "hunyuan-clip-vision"],
        "size_gb": 9.45,
        "vram_mb": 11000,
        "type": "hunyuan",
        "dimension_alignment": 16,
        "max_pixel_area": 1_000_000,
        "native_fps": 24,
        "max_frames": 129,
        "default_steps": 20,
        "min_steps": 20,
    },
    "hunyuan-llava-te": {
        "license": HUNYUAN_LICENSE,
        "name": "LLaVA-Llama-3 8B Text Encoder (FP8) — HunyuanVideo",
        "description": "Required by HunyuanVideo T2V/I2V. Loaded through DualCLIPLoader "
                       "together with clip_l; placed on CPU on 16GB cards.",
        "hf_repo": "Comfy-Org/HunyuanVideo_repackaged",
        "local_subdir": "text_encoders",
        "files": [
            {"src": "split_files/text_encoders/llava_llama3_fp8_scaled.safetensors",
             "dst": "llava_llama3_fp8_scaled.safetensors"},
        ],
        "size_gb": 9.09,
        "vram_mb": 0,
        "type": "encoder",
    },
    "hunyuan-clip-l": {
        "license": HUNYUAN_LICENSE,
        "name": "CLIP-L Text Encoder — HunyuanVideo",
        "description": "Required by HunyuanVideo (second half of the DualCLIPLoader pair).",
        "hf_repo": "Comfy-Org/HunyuanVideo_repackaged",
        "local_subdir": "text_encoders",
        "files": [
            {"src": "split_files/text_encoders/clip_l.safetensors", "dst": "clip_l.safetensors"},
        ],
        "size_gb": 0.25,
        "vram_mb": 0,
        "type": "encoder",
    },
    "hunyuan-vae": {
        "license": HUNYUAN_LICENSE,
        "name": "HunyuanVideo VAE (BF16)",
        "description": "Required by HunyuanVideo T2V/I2V. Decoded tiled (256px / 64 frames).",
        "hf_repo": "Comfy-Org/HunyuanVideo_repackaged",
        "local_subdir": "vae",
        "files": [
            {"src": "split_files/vae/hunyuan_video_vae_bf16.safetensors", "dst": "hunyuan_video_vae_bf16.safetensors"},
        ],
        "size_gb": 0.49,
        "vram_mb": 0,
        "type": "vae",
    },
    "hunyuan-clip-vision": {
        "license": HUNYUAN_LICENSE,
        "name": "LLaVA-Llama-3 Vision Tower — HunyuanVideo I2V",
        "description": "Required by HunyuanVideo I2V only: encodes the start frame for "
                       "TextEncodeHunyuanVideo_ImageToVideo.",
        "hf_repo": "Comfy-Org/HunyuanVideo_repackaged",
        "local_subdir": "clip_vision",
        "files": [
            {"src": "split_files/clip_vision/llava_llama3_vision.safetensors", "dst": "llava_llama3_vision.safetensors"},
        ],
        "size_gb": 0.65,
        "vram_mb": 0,
        "type": "clip_vision",
    },
    "wan22-t2v-lightx2v-high": {
        "license": _APACHE,
        "name": "Wan 2.2 14B T2V Lightning LoRA (high noise)",
        "description": "Optional lightx2v 4-step distillation for the Wan 2.2 14B T2V "
                       "high-noise expert; paired with its low-noise sibling "
                       "by the Lightning speed profile.",
        "hf_repo": "Comfy-Org/Wan_2.2_ComfyUI_Repackaged",
        "local_subdir": "loras",
        "files": [
            {"src": "split_files/loras/wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors", "dst": "wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors"},
        ],
        "size_gb": 1.14,
        "vram_mb": 0,
        "type": "lora",
        "applies_to": ["wan22-14b", "wan22-s2v-14b", "wan22-s2v-14b-q4"],
    },
    "wan22-t2v-lightx2v-low": {
        "license": _APACHE,
        "name": "Wan 2.2 14B T2V Lightning LoRA (low noise)",
        "description": "Optional lightx2v 4-step distillation for the Wan 2.2 14B T2V "
                       "low-noise expert; paired with its high-noise sibling "
                       "by the Lightning speed profile.",
        "hf_repo": "Comfy-Org/Wan_2.2_ComfyUI_Repackaged",
        "local_subdir": "loras",
        "files": [
            {"src": "split_files/loras/wan2.2_t2v_lightx2v_4steps_lora_v1.1_low_noise.safetensors", "dst": "wan2.2_t2v_lightx2v_4steps_lora_v1.1_low_noise.safetensors"},
        ],
        "size_gb": 1.14,
        "vram_mb": 0,
        "type": "lora",
        "applies_to": ["wan22-14b"],
    },
    "wan22-i2v-lightx2v-high": {
        "license": _APACHE,
        "name": "Wan 2.2 14B I2V Lightning LoRA (high noise)",
        "description": "Optional lightx2v 4-step distillation for the Wan 2.2 14B I2V "
                       "high-noise expert; paired with its low-noise sibling "
                       "by the Lightning speed profile.",
        "hf_repo": "Comfy-Org/Wan_2.2_ComfyUI_Repackaged",
        "local_subdir": "loras",
        "files": [
            {"src": "split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors", "dst": "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors"},
        ],
        "size_gb": 1.14,
        "vram_mb": 0,
        "type": "lora",
        "applies_to": ["wan22-14b-i2v"],
    },
    "wan22-i2v-lightx2v-low": {
        "license": _APACHE,
        "name": "Wan 2.2 14B I2V Lightning LoRA (low noise)",
        "description": "Optional lightx2v 4-step distillation for the Wan 2.2 14B I2V "
                       "low-noise expert; paired with its high-noise sibling "
                       "by the Lightning speed profile.",
        "hf_repo": "Comfy-Org/Wan_2.2_ComfyUI_Repackaged",
        "local_subdir": "loras",
        "files": [
            {"src": "split_files/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors", "dst": "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors"},
        ],
        "size_gb": 1.14,
        "vram_mb": 0,
        "type": "lora",
        "applies_to": ["wan22-14b-i2v"],
    },
    **{
        f"wan22-{kind}-lightx2v-{dated}-{expert}": {
            "license": _APACHE,
            "name": f"Wan 2.2 14B {kind.upper()} Lightning {dated} LoRA ({expert} noise)",
            "description": f"Optional lightx2v 4-step distillation ({dated} release) for the Wan 2.2 14B "
                           f"{kind.upper()} {expert}-noise expert; loaded by the Lightning {dated} speed profile.",
            "hf_repo": "lightx2v/Wan2.2-Distill-Loras",
            "local_subdir": "loras",
            "files": [{"src": name, "dst": name}],
            "size_gb": size_gb,
            "vram_mb": 0,
            "type": "lora",
            "applies_to": [base],
        }
        for kind, dated, base, sizes in (
            ("i2v", "1022", "wan22-14b-i2v", {"high": 0.59, "low": 0.69}),
            ("t2v", "1217", "wan22-14b", {"high": 0.57, "low": 0.57}),
        )
        for expert, size_gb in sizes.items()
        for name in [f"wan2.2_{kind}_A14b_{expert}_noise_lora_rank64_lightx2v_4step_{dated}.safetensors"]
    },
    # ── MiniMax Music 3 ───────────────────────────────────────────────────────
    # Open-weight song model (lyrics and vocals, up to ~5 minutes) with native
    # ComfyUI nodes since 0.33. Lives in this registry because everything under
    # ComfyUI/models is installed, gated and budgeted here; the product contract
    # stays /api/audio-foundry/generate/music with a model field. The MiniMax
    # Music 3 Community License asks commercial products to display
    # "MiniMax-Music3" and has no territory clause. VRAM is the vendor's
    # "8 GB with layer streaming, 20-24 GB comfortable", unmeasured here.
    "minimax-music3-int8": {
        "name": "MiniMax Music 3 (Int8)",
        "description": "Full songs with vocals from a caption and tagged lyrics, up to ~5 "
                       "minutes, 44.1 kHz stereo. Int8 DiT plus the pruned int8 text encoder; "
                       "tiled decode for long songs. Requires ComfyUI ≥ 0.33.",
        "hf_repo": "Comfy-Org/MiniMax-Music-3",
        "local_subdir": "diffusion_models",
        "files": [
            {"src": "diffusion_models/minimax_music3_dit_int8_convrot.safetensors",
             "dst": "minimax_music3_dit_int8_convrot.safetensors"},
        ],
        "requires": ["minimax-music3-text-encoder", "minimax-music3-dav"],
        "size_gb": 2.33,
        "vram_mb": 10000,
        "min_vram_gb": 12,
        "type": "audio",
        "min_steps": 30,
        "default_steps": 30,
        "max_clip_s": 300.0,
        "license": MUSIC3_LICENSE,
    },
    "minimax-music3-text-encoder": {
        "license": MUSIC3_LICENSE,
        "name": "MiniMax Music 3 text encoder (pruned Int8)",
        "description": "Required by MiniMax Music 3 (CLIPLoader, type 'minimax'): the 8B "
                       "language model that turns caption and lyrics into the song plan.",
        "hf_repo": "Comfy-Org/MiniMax-Music-3",
        "local_subdir": "text_encoders",
        "files": [
            {"src": "text_encoders/minimax_music3_text_encoder_pruned_int8_convrot.safetensors",
             "dst": "minimax_music3_text_encoder_pruned_int8_convrot.safetensors"},
        ],
        "size_gb": 8.56,
        "vram_mb": 0,
        "type": "encoder",
    },
    "minimax-music3-dav": {
        "license": MUSIC3_LICENSE,
        "name": "MiniMax Music 3 audio VAE",
        "description": "Required by MiniMax Music 3; plain VAELoader from vae/.",
        "hf_repo": "Comfy-Org/MiniMax-Music-3",
        "local_subdir": "vae",
        "files": [
            {"src": "vae/minimax_music3_dav.safetensors", "dst": "minimax_music3_dav.safetensors"},
        ],
        "size_gb": 0.20,
        "vram_mb": 0,
        "type": "vae",
    },
    # ── Stable Audio 3 through ComfyUI ────────────────────────────────────────
    # Comfy-Org's single-file repackage (checkpoint with the audio VAE inside,
    # plus the T5Gemma text encoder), run by ComfyUI's own nodes: no separate
    # Python environment and no gated repo. The checkpoint is the same bytes as
    # model.safetensors in stabilityai/stable-audio-3-medium (sha256 below).
    # Roles and graph: backend/services/audio_engines.py.
    "stable-audio-3-medium-comfyui": {
        "name": "Stable Audio 3 Medium (ComfyUI)",
        "description": "Sound effects, ambience and instrumentals from a text description, "
                       "44.1 kHz stereo. Runs in ComfyUI; 10.4 GB with its text encoder.",
        "hf_repo": "Comfy-Org/stable-audio-3",
        "local_subdir": "checkpoints",
        "files": [
            {"src": "checkpoints/stable_audio_3_medium.safetensors",
             "dst": "stable_audio_3_medium.safetensors",
             "revision": "75aad8836271cb5a5123fb58304fae5d3bb4b0f9",
             "sha256": "48d9c65e290e7bcd5194e0633bfc2424a59ee9683f5c2d58762d997b7d8ce0b5"},
        ],
        "requires": ["stable-audio-3-t5gemma"],
        "size_gb": 9.22,
        # 2026-12-07, 16 GB card, nvidia-smi sampled every 0.2 s over one render:
        # +9.3 GB above the idle card at 120 s, +8.2 GB at 240 s (the larger is booked).
        "vram_mb": 9400,
        "min_vram_gb": 12,
        "type": "audio",
        "audio_graph": "stable_audio_3",
        # ComfyUI's template values (8 steps, cfg 1, lcm/simple): the checkpoint is
        # post-trained for 8 steps and ignores cfg (stable_audio3_files.json, 2026-10-04).
        "min_steps": 8,
        "default_steps": 8,
        "cfg": False,
        # 240 s is the longest single take measured on the vendor runtime
        # (stable_audio3_files.json) and rendered here in 16 s (2026-12-07);
        # longer needs a continuation this graph lacks.
        "max_clip_s": 240.0,
        "min_comfyui": "0.46",
        "license": model_license.STABILITY_COMMUNITY,
    },
    "stable-audio-3-t5gemma": {
        "name": "Stable Audio 3 text encoder (T5Gemma)",
        "description": "Required by Stable Audio 3 (CLIPLoader, type 'stable_audio').",
        "hf_repo": "Comfy-Org/stable-audio-3",
        "local_subdir": "text_encoders",
        "files": [
            {"src": "text_encoders/t5gemma_b_b_ul2.safetensors", "dst": "t5gemma_b_b_ul2.safetensors",
             "revision": "75aad8836271cb5a5123fb58304fae5d3bb4b0f9",
             "sha256": "1e1eba25be8872edb0d3c6335c6658fd6388e7b14b60da6e454e404cfcd8150e"},
        ],
        "size_gb": 1.19,
        "vram_mb": 0,
        "type": "encoder",
        "license": model_license.STABILITY_COMMUNITY,
    },
    # ── MiniMax H3 ────────────────────────────────────────────────────────────
    # "Which MiniMax": the local-weights H3 release (Comfy-Org/MiniMax-H3), not
    # the Hailuo cloud API nodes that share the template name. Native ComfyUI
    # support (MiniMaxH3ImageToVideo etc.) landed in v0.30.0 (PR #15224); the
    # bundled ComfyUI is v0.33.0. Two checkpoints: fl2va covers T2V and
    # first/last-frame I2V; ref2va is reference-to-video (up to 9 images,
    # 3 clips, 3 audio files). Each is offered as a precision ladder: pruned
    # int8 for 16 GB cards, unpruned int8 for 24 GB, bf16 for 48 GB+. Only the
    # 16 GB rung has been exercised; the others are declared from the repo's
    # file list and the vendor's size classes, marked unmeasured below.
    "minimax-h3-int8": {
        "name": "MiniMax H3 (Int8, 16GB)",
        "description": "MiniMax H3 omni-modal video — generates picture and native "
                       "stereo audio in one pass. Pruned int8+convrot transformer for "
                       "RTX 40xx 16GB. T2V + first/last-frame I2V, 24fps, ~5-15s. "
                       "Requires ComfyUI ≥ 0.30.0. Pulls Qwen3-VL 32B encoder + "
                       "video VAE + audio VAE + style embeddings (~42GB total).",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors",
                "dst": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
            },
        ],
        "requires": [
            "minimax-h3-qwen3vl-nvfp4",
            "minimax-h3-vae",
            "minimax-h3-audio-vae",
            "minimax-h3-style-embeddings",
        ],
        "size_gb": 20.97,
        # Measured 2026-09-01 on a 16 GB RTX 40-series card (Ada) with 64 GB-class
        # RAM: 864x480, 124 frames, 20 steps, --reserve-vram 3.0, PyTorch
        # attention. Card peak 14.5 GB with ~2.7 GB held by the desktop and idle
        # CUDA contexts, so the render's own working set was ~11.8 GB; ComfyUI
        # partial-loads the transformer (6 GB resident, 14 GB offloaded) and the
        # encoder to whatever is free, so the budget is the working set, not the
        # weights. 14000 (copied from LTX-2.5) plus the session's 1 GB headroom
        # asked for more than any 16 GB desktop card can free and refused every
        # render. Wall time 390 s (~17 s/step); ComfyUI resident RAM peaked at 27 GB.
        "vram_mb": 11000,
        "min_vram_gb": 16,
        **_H3_COMMON,
        "modes": _H3_FL2VA_MODES,
        "speed_profiles": H3_FL2VA_SPEED_PROFILES,
        # Same card, seed and canvas, 20 steps: Comfy Kitchen int8 (ck) attention
        # rendered frames indistinguishable from PyTorch's (339 s against 390 s).
        # The turbo profiles and the other H3 builds were not compared under ck.
        "attention_verified": {"pytorch": ["*"], "ck": ["standard"]},
        # Per-VRAM-class starting points the Video Generator seeds its controls
        # from. 16 GB starts at the template's 480p canvas on the 8-step turbo
        # profile: measured 2026-09-01 on the same card as vram_mb, 864x480,
        # 124 frames, the turbo-8 clip finished in 186 s against 390 s at 20
        # steps with the subject, motion and background intact and fur detail
        # slightly softer; standard stays one click away. Larger cards start on
        # the native canvas at standard steps (unmeasured).
        "tier_defaults": {
            "16": {"width": 864, "height": 480, "speed_profile": "turbo-8", "frames": 124},
            "24": {"width": 1344, "height": 768, "speed_profile": "standard", "frames": 124},
        },
    },
    "minimax-h3-ref2va-int8": {
        "name": "MiniMax H3 Reference (Int8, 16GB)",
        "description": "MiniMax H3 reference-to-video: up to 9 reference images, "
                       "3 reference clips and 3 audio files lock identity, motion, "
                       "camera and voice, or edit and continue a clip. Pruned "
                       "int8+convrot for RTX 40xx 16GB, 24fps, ~5-15s with native "
                       "audio. Shares the Qwen3-VL encoder, VAEs and embeddings "
                       "with MiniMax H3.",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors",
                "dst": "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
            },
        ],
        "requires": [
            "minimax-h3-qwen3vl-nvfp4",
            "minimax-h3-vae",
            "minimax-h3-audio-vae",
            "minimax-h3-style-embeddings",
        ],
        "size_gb": 19.53,
        # Same architecture and size class as the fl2va build; carries its
        # measured budget.
        "vram_mb": 11000,
        "min_vram_gb": 16,
        **_H3_COMMON,
        "modes": ["ref2v"],
        # Reference video rides through every sampling step beside the clip
        # being rendered, and ComfyUI sizes its partial load from the render
        # alone, so a board with clips needs more of the card free than the
        # family's reserve leaves; boards of pictures keep the family's 5.0.
        # Measured 2026-10-09 on a 16 GB RTX 40-series
        # card, 864x480, Standard 20 steps, one picture and one voice track,
        # clips read at the render's size, Comfy Kitchen int8 ops on its eager
        # backend (PyTorch cu124):
        #   reserve 5: pictures only, 5 s: 13.1 GB peak, 510 s. 5 s + 2 s clip:
        #     15.2 GB, 640 s. 3 s + 3 s clip: out of memory (ComfyUI kept
        #     6.5 GB of weights for the shorter render). 5 s + 5 s clip: OOM.
        #   reserve 8: 3 s + 3 s clip: 13.0 GB, 610 s (27.5 s/step).
        #     5 s + 3 s clip: 12.9 GB, 760 s (33.8 s/step). 5 s + 5 s clip: OOM
        #     (15.9 GB).
        "comfyui_reserve_vram_gb_with_clips": 8.0,
        "ref_limits": _H3_REF_LIMITS,
        "speed_profiles": H3_REF2VA_SPEED_PROFILES,
        # ref_token_budget: the largest board measured to render on the class,
        # in tokens: latent frames of the render, of every clip and one per
        # picture, times (width/16)*(height/16). 16 GB: 5 s + 3 s clip + one
        # picture at 864x480 = (37 + 22 + 1) * 1620. Other sizes scale by token
        # count (unmeasured). The 24 GB class declares none: unmeasured.
        "tier_defaults": {
            "16": {"width": 864, "height": 480, "speed_profile": "standard", "frames": 124,
                   "ref_token_budget": 60 * 1620},
            "24": {"width": 1344, "height": 768, "speed_profile": "standard", "frames": 124},
        },
    },
    "minimax-h3-int8-full": {
        "name": "MiniMax H3 (Int8 unpruned, 24GB+)",
        "description": "MiniMax H3 with the full modulation weights (Comfy-Org's "
                       "pruned builds drop ~40% of them). Int8+convrot transformer "
                       "plus the int8 Qwen3-VL encoder; meant for 24GB-class cards. "
                       "Unmeasured: declared from the repo's size classes.",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "diffusion_models/minimax_h3_fl2va_int8_convrot.safetensors",
                "dst": "minimax_h3_fl2va_int8_convrot.safetensors",
            },
        ],
        "requires": [
            "minimax-h3-qwen3vl-int8",
            "minimax-h3-vae",
            "minimax-h3-audio-vae",
            "minimax-h3-style-embeddings",
        ],
        "size_gb": 31.70,
        # Unmeasured. Sized so gpu_session refuses the 16 GB tier outright
        # instead of offload-thrashing; a 24 GB run replaces this number.
        "vram_mb": 22000,
        "min_vram_gb": 24,
        **_H3_COMMON,
        "modes": _H3_FL2VA_MODES,
        "speed_profiles": H3_FL2VA_SPEED_PROFILES,
        "tier_defaults": {
            "24": {"width": 1344, "height": 768, "speed_profile": "standard", "frames": 124},
        },
    },
    "minimax-h3-bf16": {
        "name": "MiniMax H3 (BF16, 48GB+)",
        "description": "MiniMax H3 at full bf16 precision with the bf16 Qwen3-VL "
                       "encoder (~110GB of weights). For workstation cards with "
                       "48GB or more. Unmeasured: declared from the repo's size "
                       "classes.",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "diffusion_models/minimax_h3_fl2va_bf16.safetensors",
                "dst": "minimax_h3_fl2va_bf16.safetensors",
            },
        ],
        "requires": [
            "minimax-h3-qwen3vl-bf16",
            "minimax-h3-vae",
            "minimax-h3-audio-vae",
            "minimax-h3-style-embeddings",
        ],
        "size_gb": 61.74,
        # Unmeasured; the floor keeps it off every consumer tier.
        "vram_mb": 44000,
        "min_vram_gb": 48,
        **_H3_COMMON,
        "modes": _H3_FL2VA_MODES,
        "speed_profiles": H3_FL2VA_SPEED_PROFILES,
        "tier_defaults": {
            "48": {"width": 1344, "height": 768, "speed_profile": "standard", "frames": 124},
        },
    },
    "minimax-h3-qwen3vl-nvfp4": {
        "license": H3_LICENSE,
        "name": "Qwen3-VL 32B (NVFP4 AWQ) — MiniMax H3 text encoder",
        "description": "Required by MiniMax H3 (CLIPLoader, type 'minimax'). NVFP4 is "
                       "the template default and the smallest cut (15.7GB); on "
                       "pre-Blackwell cards ComfyUI runs it as emulated ops via "
                       "comfy_kitchen's dequantize_nvfp4 rather than native fp4 matmul.",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "text_encoders",
        "files": [
            {
                "src": "text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
                "dst": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
            },
        ],
        "size_gb": 15.69,
        "vram_mb": 0,
        "type": "encoder",
    },
    "minimax-h3-qwen3vl-int8": {
        "license": H3_LICENSE,
        "name": "Qwen3-VL 32B (Int8) — MiniMax H3 text encoder",
        "description": "Encoder for the unpruned int8 H3 build on 24GB-class cards; "
                       "no fp4 emulation.",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "text_encoders",
        "files": [
            {
                "src": "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
                "dst": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
            },
        ],
        "size_gb": 25.28,
        "vram_mb": 0,
        "type": "encoder",
    },
    "minimax-h3-qwen3vl-bf16": {
        "license": H3_LICENSE,
        "name": "Qwen3-VL 32B (BF16) — MiniMax H3 text encoder",
        "description": "Full-precision encoder for the bf16 H3 build.",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "text_encoders",
        "files": [
            {
                "src": "text_encoders/qwen3vl_32b_minimax_h3_bf16.safetensors",
                "dst": "qwen3vl_32b_minimax_h3_bf16.safetensors",
            },
        ],
        "size_gb": 47.98,
        "vram_mb": 0,
        "type": "encoder",
    },
    "minimax-h3-vae": {
        "license": H3_LICENSE,
        "name": "MiniMax H3 Video VAE (FP16)",
        "description": "Required by MiniMax H3. Loaded through the plain VAELoader from vae/.",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "vae",
        "files": [
            {
                "src": "vae/minimax_h3_video_vae_fp16.safetensors",
                "dst": "minimax_h3_video_vae_fp16.safetensors",
            },
        ],
        "size_gb": 5.21,
        "vram_mb": 0,
        "type": "vae",
    },
    "minimax-h3-audio-vae": {
        "license": H3_LICENSE,
        "name": "MiniMax H3 Audio VAE (FP32)",
        "description": "Required by MiniMax H3 — the model samples a joint video+audio "
                       "latent, so the audio decoder is not optional. Plain VAELoader "
                       "from vae/ (unlike LTX, no checkpoints/ link needed).",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "vae",
        "files": [
            {
                "src": "vae/minimax_h3_audio_vae_fp32.safetensors",
                "dst": "minimax_h3_audio_vae_fp32.safetensors",
            },
        ],
        "size_gb": 0.61,
        "vram_mb": 0,
        "type": "vae",
    },
    "minimax-h3-style-embeddings": {
        "license": H3_LICENSE,
        "name": "MiniMax H3 style embeddings",
        "description": "Ten prompt embeddings shipped with H3 (bullet time, dark magic, "
                       "four seasons, ...). Tiny; pulled with every H3 build so the "
                       "style preset can never point at a missing file.",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "embeddings",
        "files": [
            {"src": f"embeddings/{e['file']}", "dst": e["file"]} for e in H3_STYLE_EMBEDDINGS
        ],
        "size_gb": 0.011,
        "vram_mb": 0,
        "type": "embedding",
    },
    # Turbo LoRAs are optional (not in `requires`): 2 GB each, chosen through a
    # speed profile. Preflight names the missing file when a profile asks for
    # one that is not installed.
    "minimax-h3-fl2v-turbo-8step": {
        "license": H3_LICENSE,
        "name": "MiniMax H3 Turbo LoRA (8-step)",
        "description": "Optional distilled LoRA for the fl2va builds: 8 sampling steps "
                       "instead of 20 at slightly lower audio and motion quality "
                       "(docs.comfy.org). Selected via the Turbo speed profile.",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "loras",
        "files": [
            {
                "src": "loras/minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
                "dst": "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
            },
        ],
        "size_gb": 1.96,
        "vram_mb": 0,
        "type": "lora",
        "applies_to": ["minimax-h3-int8", "minimax-h3-int8-full", "minimax-h3-bf16"],
    },
    "minimax-h3-fl2v-turbo-4step-768p": {
        "license": H3_LICENSE,
        "name": "MiniMax H3 Turbo LoRA (4-step, 768p)",
        "description": "Optional distilled LoRA for the fl2va builds tuned at the 768 px "
                       "canvas: 4 sampling steps. Selected via the Turbo 768p speed "
                       "profile, which requires a 768 px short edge.",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "loras",
        "files": [
            {
                "src": "loras/minimax_h3_fl2v_turbo_4step_v1.0_768p_comfyui_bf16.safetensors",
                "dst": "minimax_h3_fl2v_turbo_4step_v1.0_768p_comfyui_bf16.safetensors",
            },
        ],
        "size_gb": 1.96,
        "vram_mb": 0,
        "type": "lora",
        "applies_to": ["minimax-h3-int8", "minimax-h3-int8-full", "minimax-h3-bf16"],
    },
    "minimax-h3-ref2v-turbo-4step": {
        "license": H3_LICENSE,
        "name": "MiniMax H3 Reference Turbo LoRA (4-step, v0.1)",
        "description": "Optional distilled LoRA for the ref2va build: 4 sampling steps. "
                       "Vendor-labelled v0.1; the profile is marked experimental.",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "loras",
        "files": [
            {
                "src": "loras/minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors",
                "dst": "minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors",
            },
        ],
        "size_gb": 1.96,
        "vram_mb": 0,
        "type": "lora",
        "applies_to": ["minimax-h3-ref2va-int8"],
    },
    "pan2-qwen35-encoder": {
        "license": _APACHE,
        "name": "PAN 2 Text Encoder (Qwen3.5 9B, int8)",
        "description": "Required by PAN 2. Reads the structured caption PAN 2 is prompted with.",
        "hf_repo": "Comfy-Org/PAN2",
        "local_subdir": "text_encoders",
        "files": [
            {"src": "text_encoders/qwen3.5_9b_int8_convrot.safetensors", "dst": "qwen3.5_9b_int8_convrot.safetensors"},
        ],
        "size_gb": 9.75,
        "vram_mb": 0,
        "type": "encoder",
    },
    "pan2-int8": {
        "name": "PAN 2 (Int8, 16GB)",
        "description": "IFM's 29B world model for text-to-video and image-to-video: "
                       "realistic motion that follows the prompt beat by beat. "
                       "1248x704 at 24 fps, about 5 s per clip. Int8 build for "
                       "RTX 30/40 cards. Needs ComfyUI 0.45 or newer. Pulls the "
                       "Qwen3.5 9B encoder and the Wan 2.2 VAE (~38 GB total).",
        "hf_repo": "Comfy-Org/PAN2",
        "local_subdir": "diffusion_models",
        "files": [
            {"src": "diffusion_models/pan2_int8_convrot.safetensors", "dst": "pan2_int8_convrot.safetensors"},
        ],
        "size_gb": 26.68,
        **_PAN2_COMMON,
    },
    "pan2-nvfp4": {
        "name": "PAN 2 (NVFP4, RTX 50)",
        "description": "PAN 2 in 4-bit weights and activations, 16.3 GB, for RTX 50 "
                       "cards, which run FP4 natively. Same output size and steps as "
                       "the Int8 build. Needs ComfyUI 0.45 or newer. Pulls the Qwen3.5 9B "
                       "encoder and the Wan 2.2 VAE (~28 GB total).",
        "hf_repo": "BennyDaBall/PAN2-NVFP4-ComfyUI",
        "local_subdir": "diffusion_models",
        "files": [
            {"src": "diffusion_models/PAN2-NVFP4-ComfyUI.safetensors", "dst": "PAN2-NVFP4-ComfyUI.safetensors"},
        ],
        "size_gb": 16.33,
        **_PAN2_COMMON,
    },
    # ── MiniMax H3 stills — text-to-image through ComfyUI ────────────────────
    # The official Comfy-Org template (image_minimax_h3_t2i) samples a single
    # frame from the same pruned int8 fl2va transformer the video entry loads,
    # with the Qwen3-VL encoder and the video VAE (no audio VAE). These entries
    # name those files rather than new ones, so they are ready whenever the H3
    # video model is, and an Install fetches nothing a video install has not.
    # BasicGuider with no CFG, res_multistep / simple, sides in multiples of 32.
    # Measured 2026-11-20 on a 16 GB RTX 40-series card, ComfyUI 0.46.0, torch
    # 2.15, Comfy Kitchen int8 attention, --reserve-vram 1:
    #   1024x1024, 30 steps: 33-37 s; 1344x768, 30 steps: 30 s. Card peak
    #   15.7-15.9 GB with ~2.1 GB held by other processes before the render
    #   (the 21 GB transformer streams). A lettered poster and a shop sign were
    #   spelled right and a photo of a man's hands at dawn looked natural.
    # No turbo option: on 2026-11-20 the template's 8-step turbo LoRA rendered
    # the same storefront prompt (turbo8_sign) with garbled lettering nobody
    # asked for on the window decals and a chalkboard, where 30 steps was
    # clean. A turbo option can come back once a measured run shows it clean.
    # Only those two canvases were rendered, so the family row in
    # media_model_registry caps the area at 1024x1024 until another is measured.
    # vram_mb is the H3 video entry's budget for the same transformer.
    "minimax-h3-t2i": {
        "name": "MiniMax H3 Stills (Int8, 16GB)",
        "description": "Still pictures from the MiniMax H3 video model: one frame from the "
                       "official ComfyUI text-to-image graph, 30 steps, no CFG. Uses the files "
                       "the H3 video model installs (transformer, Qwen3-VL encoder, video VAE). "
                       "Needs ComfyUI 0.46 or newer.",
        # The only release the stills graph has rendered on. Single-image
        # decoding needs ComfyUI PR #16881 (merged 2026-10-10); which earlier
        # release first carries it was not established, so older ones are not
        # offered rather than left to fail at decode.
        "min_comfyui": "0.46",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "local_subdir": "diffusion_models",
        "files": [
            {
                "src": "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors",
                "dst": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
            },
        ],
        "requires": ["minimax-h3-qwen3vl-nvfp4", "minimax-h3-vae"],
        "size_gb": 20.97,
        "default_steps": 30,
        "vram_mb": 11000,
        "min_vram_gb": 16,
        "comfy_nodes": ["LTXVSeparateAVLatent"],
        # Rendered clean under Comfy Kitchen int8 attention.
        "attention_verified": {"pytorch": ["*"], "ck": ["standard"]},
        "license": H3_LICENSE,
        "type": "minimax-image",
    },
}


def _normalize_registry() -> None:
    """Derive `check_files` from `files[].dst` for every entry that uses `files`.

    This is what makes `files` the single source of truth: the install/ready
    check and the ComfyUI loader both read paths that are guaranteed identical to
    the download destination, so they cannot drift (issue #36).
    """
    for mid, entry in VIDEO_MODEL_REGISTRY.items():
        files = entry.get("files")
        if files:
            entry["check_files"] = [f["dst"] for f in files]
        elif entry.get("direct_urls"):
            entry["check_files"] = [f["dst"] for f in entry["direct_urls"]]
        elif "check_files" not in entry and "hf_filename" in entry:
            entry["check_files"] = [entry["hf_filename"]]


_VRAM_FIT_MARGIN_MB = 1024
# A card that reports up to this much under a declared min_vram_gb still counts
# for it ("8 GB" cards report 8188 MB, "16 GB" ones 15.5-16.0 GB).
_MIN_VRAM_GRACE_MB = 512


def vram_mb_for_model(model_id: str, *, default: int = 11000) -> int:
    """VRAM debit estimate for gpu_session / orchestrator (registry SSOT)."""
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "") or {}
    vram = int(entry.get("vram_mb") or 0)
    return vram if vram > 0 else default


def admission_vram_mb(model_id: str, *, default: int = 11000, total_vram_mb=None) -> int:
    """VRAM a render of ``model_id`` is booked for on this card.

    ``vram_mb`` is what the model takes when the card can hold it. An entry that
    also declares ``vram_mb_paged`` renders on a smaller card, where ComfyUI
    keeps the weights that do not fit in system memory and moves them through
    the card as it samples; there the render is booked for the paged figure, so
    admission does not turn away a model the card runs. A card that holds
    ``vram_mb`` plus the fit margin is booked exactly as before. Probes the card
    when ``total_vram_mb`` is not given; an unread card gets ``vram_mb``.
    """
    full = vram_mb_for_model(model_id, default=default)
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "") or {}
    paged = int(entry.get("vram_mb_paged") or 0)
    if paged <= 0 or paged >= full:
        return full
    if total_vram_mb is None:
        total_vram_mb = _probe_total_vram_mb()
    if total_vram_mb and full + _VRAM_FIT_MARGIN_MB > float(total_vram_mb):
        return paged
    return full


def music_video_cut_seconds(model_id: str) -> Optional[dict]:
    """The measured wall-clock of one music-video cut on ``model_id`` with the
    settings and card it was measured at ({seconds, steps, width, height,
    frames, card_vram_gb}), or None when the entry records no measurement."""
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "") or {}
    figure = entry.get("music_video_cut_s")
    return dict(figure) if isinstance(figure, dict) and figure.get("seconds") else None


def live_preview_for_model(model_id: str) -> bool:
    """False when the model's ComfyUI nodes cannot render sampler previews."""
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "") or {}
    return entry.get("live_preview", True) is not False


def comfyui_reserve_vram_gb_for_model(model_id: str, with_clips: bool = False) -> Optional[float]:
    """The --reserve-vram a model's entry declares, or None when it has no opinion.
    ``with_clips`` asks for the reserve a reference board with clips needs,
    where the entry declares one apart."""
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "") or {}
    value = entry.get("comfyui_reserve_vram_gb")
    if with_clips and entry.get("comfyui_reserve_vram_gb_with_clips") is not None:
        value = entry["comfyui_reserve_vram_gb_with_clips"]
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


# 16GB-consumer defaults — Wan 2.2 5B TI2V fits without CPU offload.
DEFAULT_T2V_MODEL = "wan22-5b"
DEFAULT_I2V_MODEL = "wan22-5b"


def _comfyui_reachable() -> bool:
    try:
        from backend.services.comfyui_video_generator import get_video_generator
        vg = get_video_generator()
        if getattr(vg, "service_available", False):
            return True
        if hasattr(vg, "_check_comfyui_connection"):
            return bool(vg._check_comfyui_connection())
    except Exception:
        pass
    return False


# Seconds to wait for ComfyUI to answer after an automatic start. The plugin
# script returns once the process is up; the HTTP server follows within a few
# seconds on a warm box (about 5 s observed 2026-09-24).
COMFYUI_AUTOSTART_WAIT_S = 90


# How the ComfyUI requirements in preflight_video_model end ("Start the ComfyUI
# plugin, then retry.", "Start ComfyUI, then retry.").
_START_COMFYUI_TAIL = re.compile(r"\s*Start (?:the )?ComfyUI(?: plugin)?, then retry\.\s*$")


def comfyui_down_failure(err, context: Optional[str] = "video", why: str = ""):
    """A COMFYUI_DOWN preflight error with the sentence every tool gives for a
    stopped service (plugin_bridge.service_down_message for ``context``) in
    place of its own "Start the ComfyUI plugin, then retry.". Any other error,
    one that already has the sentence, or one for a ComfyUI that is not
    installed (comfyui_not_installed_failure, which names the Install and
    carries the code) is returned unchanged. A stopped-ComfyUI error on a
    machine that has no ComfyUI comes back as that not-installed failure."""
    from backend.services.job_types import failure_kind
    if failure_kind(err) != RenderErrorKind.COMFYUI_DOWN or "/api/plugins/comfyui/start" in str(err):
        return err
    if getattr(err, "comfyui", None):
        return err
    # No ComfyUI to start: the failure that carries the code, so the caller can offer the install.
    try:
        from backend.services.comfyui_update_service import not_installed
        missing = not_installed(probe_server=False)
    except Exception:  # noqa: BLE001 - the stopped-service sentence still holds
        missing = None
    if missing:
        return comfyui_not_installed_failure(missing)
    from backend.services.plugin_bridge import service_down_message
    requirement = _START_COMFYUI_TAIL.sub("", str(err)).rstrip()
    return RenderFailure(RenderErrorKind.COMFYUI_DOWN, (
        f"{requirement} {service_down_message('comfyui', context=context, why=why)}").strip())


def comfyui_not_installed_failure(missing: dict):
    """The COMFYUI_DOWN failure for a render refused because ComfyUI is not on
    this machine (``missing`` from comfyui_update_service.not_installed). It
    carries the ``code`` and whether an Install would be taken, so a page can
    offer the install and send the request again."""
    failure = RenderFailure(RenderErrorKind.COMFYUI_DOWN, missing["message"])
    failure.comfyui = dict(missing)
    return failure


def comfyui_missing_for(model_id: Optional[str]) -> Optional[dict]:
    """comfyui_update_service.not_installed's answer when ``model_id`` is ready
    but for ComfyUI and ComfyUI is not on this machine, else None. For a route
    that only saves or plans work whose render comes later (a Film Crew
    production, a scheduled batch): nothing is started, and a model that is
    not installed or renders in the backend is not this function's to refuse.
    A check that cannot run refuses nothing."""
    try:
        ready, err = preflight_video_model(model_id or "")
        if ready or getattr(err, "kind", None) != RenderErrorKind.COMFYUI_DOWN:
            return None
        from backend.services.comfyui_update_service import not_installed
        return not_installed()
    except Exception as e:  # noqa: BLE001 - the stage that renders reports what it finds
        logger.debug("ComfyUI install state not read for %s: %s", model_id, e)
        return None


def prepare_video_model(model_id: str, interpolation: int = 1, upscale: bool = False,
                        face_restore: bool = False) -> tuple[bool, str]:
    """preflight_video_model, starting ComfyUI first when that is all that is missing.

    ``interpolation`` is the render's frame-interpolation multiplier; above 1 it
    is refused here when the RIFE weights are not installed.
    ``upscale`` is whether the render asks for the 2x upscale, refused the same
    way when the upscaler is not installed. ``face_restore`` is whether it asks
    for Fix anatomy, refused without CodeFormer or its custom node.

    Used by every place that queues a render (Video Gen batches, the
    generate_video tool). The start goes through plugin_bridge's stage path
    (no persisted preference, an explicit user-disable still wins, GPU
    conflicts resolved there); GUAARDVARK_PLUGIN_AUTO_ORCHESTRATOR=0 turns it
    off and the error names the model's requirement and how to start ComfyUI
    (comfyui_down_failure). A ComfyUI the user runs themselves (the card's
    GUAARDVARK_COMFYUI_EXTERNAL switch) is never started here either.
    """
    # A model added in another backend process since this one started.
    try:
        from backend.services.user_video_models import sync_user_catalog
        sync_user_catalog()
    except Exception as e:  # noqa: BLE001 - the preflight below still names what is missing
        logger.debug("user video catalog not re-read: %s", e)
    # Before "not installed": installing a model would not let it render here.
    if _no_gpu_hardware():
        return False, RenderFailure(RenderErrorKind.CARD_TOO_SMALL, NO_VIDEO_GPU_MESSAGE)
    ready, err = preflight_video_model(model_id)
    if not ready and "ComfyUI" not in (err or ""):
        return ready, err
    # No ComfyUI to start: say so first. The extras checked next (smoothing,
    # upscale, face restore) all run in ComfyUI, so installing one of them
    # before it would not let the render start.
    missing = None
    if not ready:
        try:
            from backend.services.comfyui_update_service import not_installed
            missing = not_installed()
        except Exception:  # noqa: BLE001 - the start below reports what it finds
            missing = None
    if missing:
        return False, comfyui_not_installed_failure(missing)
    # After the model's own check, before ComfyUI is started for nothing.
    refused = (interpolation_refusal(interpolation) or upscale_refusal(upscale)
               or face_restore_refusal(face_restore))
    if refused:
        return False, refused
    if ready:
        return ready, err
    try:
        from backend.services import plugin_bridge
        from backend.plugins.plugin_manager import comfyui_is_external
    except Exception:
        return ready, err
    if not plugin_bridge.auto_orchestrator_enabled() or comfyui_is_external():
        return ready, comfyui_down_failure(err, "video")

    logger.info("Video model %s needs ComfyUI; starting it", model_id)
    try:
        plugin_bridge.ensure_plugins_for_stage("video", "generating")
    except plugin_bridge.PluginUnavailable as exc:
        return False, RenderFailure(RenderErrorKind.COMFYUI_DOWN, f"{err} (Automatic start failed: {exc})")
    except Exception as exc:  # noqa: BLE001 - report, never raise into a request
        logger.warning("ComfyUI auto-start for %s failed: %s", model_id, exc)
        return False, RenderFailure(RenderErrorKind.COMFYUI_DOWN, f"{err} (Automatic start failed: {exc})")

    import time as _time
    deadline = _time.time() + COMFYUI_AUTOSTART_WAIT_S
    while not _comfyui_reachable() and _time.time() < deadline:
        _time.sleep(1.0)
    ready, err2 = preflight_video_model(model_id)
    if ready:
        logger.info("ComfyUI started for %s", model_id)
        return True, ""
    return False, err2 or err


def preflight_video_model(model_id: str) -> tuple[bool, str]:
    """Return (ready, error_message). Blocks silent fallback to the wrong backend."""
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "")
    if not entry:
        return False, RenderFailure(RenderErrorKind.INVALID_REQUEST, f"Unknown video model '{model_id}'")

    name = entry.get("name") or model_id
    mtype = entry.get("type")
    # A second copy a loader needs (also_link) is made here when its file is
    # already on disk, so an older install renders without a new Install.
    link_present_also_links(model_id)

    blocked = commercial_block_reason(model_id)
    if blocked:
        return False, model_license.render_failure(blocked)

    from backend.services.comfyui_version import refusal as _comfyui_too_old
    too_old = _comfyui_too_old(model_id, name)
    if too_old:
        return False, RenderFailure(RenderErrorKind.INVALID_REQUEST, too_old)

    if mtype == "wan":
        if not is_model_installed(model_id):
            return False, RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
                f"{name} is not installed. Open Manage Video Models to download it "
                f"before queuing a batch."
            ))
        if not _comfyui_reachable():
            return False, RenderFailure(RenderErrorKind.COMFYUI_DOWN, (
                f"{name} requires ComfyUI. Start the ComfyUI plugin, then retry."
            ))
        return True, ""

    if mtype == "cogvideox":
        if model_id == "cogvideox-5b":
            offline_ok = False
            try:
                from backend.services.offline_video_generator import OfflineVideoGenerator
                off = OfflineVideoGenerator()
                # Importable diffusers + a GPU used to count as "ready"; with an
                # empty in-process cache that let a batch start and download 20GB.
                offline_ok = bool(getattr(off, "cogvideox_available", False)) and off.is_model_cached(model_id)
            except Exception:
                offline_ok = False
            if offline_ok or is_model_installed(model_id):
                return True, ""
            return False, RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
                "CogVideoX 5B is not ready: install the model via Manage Video Models "
                "or ensure the offline diffusers backend (torch + GPU) is available."
            ))

        if not is_model_installed(model_id):
            return False, RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
                f"{name} is not installed. Open Manage Video Models to download it."
            ))
        for dep in entry.get("requires", []):
            if not is_model_installed(dep):
                dep_name = (VIDEO_MODEL_REGISTRY.get(dep) or {}).get("name") or dep
                return False, RenderFailure(RenderErrorKind.COMPANION_MISSING, (
                    f"{name} is missing companion '{dep_name}'. "
                    f"Open Manage Video Models and Install again (companions auto-pull)."
                ))
        if not _comfyui_reachable():
            return False, RenderFailure(RenderErrorKind.COMFYUI_DOWN, (
                f"{name} requires ComfyUI for image-to-video. Start ComfyUI, then retry."
            ))
        return True, ""

    if mtype == "hunyuan":
        if not is_model_installed(model_id):
            return False, RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
                f"{name} is not installed. Open Manage Video Models to download it "
                f"(and its LLaVA / CLIP-L / VAE companions) before queuing a batch."
            ))
        for dep in entry.get("requires", []):
            if not is_model_installed(dep):
                dep_name = (VIDEO_MODEL_REGISTRY.get(dep) or {}).get("name") or dep
                return False, RenderFailure(RenderErrorKind.COMPANION_MISSING, (
                    f"{name} is missing companion '{dep_name}'. "
                    f"Open Manage Video Models and Install again (companions auto-pull)."
                ))
        if not _comfyui_reachable():
            return False, RenderFailure(RenderErrorKind.COMFYUI_DOWN, (
                f"{name} requires ComfyUI with the ComfyUI-GGUF custom node. "
                f"Start the ComfyUI plugin, then retry."
            ))
        return True, ""

    if mtype == "ltx":
        if not is_model_installed(model_id):
            return False, RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
                f"{name} is not installed. Open Manage Video Models to download it "
                f"(and its Gemma / VAE companions) before queuing a batch."
            ))
        for dep in entry.get("requires", []):
            if not is_model_installed(dep):
                dep_name = (VIDEO_MODEL_REGISTRY.get(dep) or {}).get("name") or dep
                return False, RenderFailure(RenderErrorKind.COMPANION_MISSING, (
                    f"{name} is missing companion '{dep_name}'. "
                    f"Open Manage Video Models and Install again (companions auto-pull)."
                ))
        if not _comfyui_reachable():
            if str(model_id).startswith("ltx25"):
                return False, RenderFailure(RenderErrorKind.COMFYUI_DOWN, (
                    f"{name} requires ComfyUI ≥ 0.32.0 with LTX-2.5 support. "
                    f"Start the ComfyUI plugin, then retry."
                ))
            return False, RenderFailure(RenderErrorKind.COMFYUI_DOWN, (
                f"{name} requires ComfyUI ≥ 0.16.1 with LTX-2.3 support. "
                f"Start the ComfyUI plugin, then retry."
            ))
        return True, ""

    if mtype == "audio":
        if not is_model_installed(model_id):
            return False, RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
                f"{name} is not installed. Open Manage Video Models to download it "
                f"(and its encoder / VAE companions) first."
            ))
        for dep in entry.get("requires", []):
            if not is_model_installed(dep):
                dep_name = (VIDEO_MODEL_REGISTRY.get(dep) or {}).get("name") or dep
                return False, RenderFailure(RenderErrorKind.COMPANION_MISSING, (
                    f"{name} is missing companion '{dep_name}'. "
                    f"Open Manage Video Models and Install again (companions auto-pull)."
                ))
        if not _comfyui_reachable():
            return False, RenderFailure(RenderErrorKind.COMFYUI_DOWN, f"{name} requires ComfyUI ≥ 0.33.0. Start the ComfyUI plugin, then retry.")
        return True, ""

    if mtype == "minimax":
        if not is_model_installed(model_id):
            return False, RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
                f"{name} is not installed. Open Manage Video Models to download it "
                f"(and its Qwen3-VL / VAE companions) before queuing a batch."
            ))
        for dep in entry.get("requires", []):
            if not is_model_installed(dep):
                dep_name = (VIDEO_MODEL_REGISTRY.get(dep) or {}).get("name") or dep
                return False, RenderFailure(RenderErrorKind.COMPANION_MISSING, (
                    f"{name} is missing companion '{dep_name}'. "
                    f"Open Manage Video Models and Install again (companions auto-pull)."
                ))
        if not _comfyui_reachable():
            return False, RenderFailure(RenderErrorKind.COMFYUI_DOWN, (
                f"{name} requires ComfyUI ≥ 0.30.0 with MiniMax H3 support. "
                f"Start the ComfyUI plugin, then retry."
            ))
        return True, ""

    if mtype == "pan2":
        if not is_model_installed(model_id):
            return False, RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
                f"{name} is not installed. Open Manage Video Models to download it "
                f"(and its Qwen3.5 encoder / Wan 2.2 VAE companions) before queuing a batch."
            ))
        for dep in entry.get("requires", []):
            if not is_model_installed(dep):
                dep_name = (VIDEO_MODEL_REGISTRY.get(dep) or {}).get("name") or dep
                return False, RenderFailure(RenderErrorKind.COMPANION_MISSING, (
                    f"{name} is missing companion '{dep_name}'. "
                    f"Open Manage Video Models and Install again (companions auto-pull)."
                ))
        if not _comfyui_reachable():
            return False, RenderFailure(RenderErrorKind.COMFYUI_DOWN, (
                f"{name} requires ComfyUI 0.46.0 or newer. Start the ComfyUI plugin, then retry."
            ))
        return True, ""

    if mtype in PERFORMER_TYPES:
        if not is_model_installed(model_id):
            return False, RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, (
                f"{name} is not installed. Open Manage Video Models and Install it "
                f"(its audio encoder, Wan VAE and text encoder come with it)."
            ))
        for dep in entry.get("requires", []):
            if not is_model_installed(dep):
                dep_name = (VIDEO_MODEL_REGISTRY.get(dep) or {}).get("name") or dep
                return False, RenderFailure(RenderErrorKind.COMPANION_MISSING, (
                    f"{name} is missing companion '{dep_name}'. "
                    f"Open Manage Video Models and Install again (companions auto-pull)."
                ))
        if not _comfyui_reachable():
            return False, RenderFailure(RenderErrorKind.COMFYUI_DOWN, (
                f"{name} needs the ComfyUI plugin. Start the ComfyUI plugin, then retry."
            ))
        return True, ""

    return True, ""


def supports_first_frame_i2v(model_id: str) -> bool:
    """True when the model animates a supplied first frame itself.

    Derived from what each family already declares — the Wan/Hunyuan loader
    maps carry a t2v/i2v/ti2v type, LTX and MiniMax H3 take a first frame in
    their own graphs, CogVideoX names its I2V build — so the cinematic
    keyframe path never swaps a model for a different family behind the
    person's back. Before 2026-08-29 every non-Cog model without "i2v" in its
    id was animated by Wan 2.2 14B I2V: LTX, Wan 5B and MiniMax renders came
    back as Wan renders."""
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "")
    if not entry:
        return False
    modes = entry.get("modes")
    if modes:
        # Declared capability wins: the H3 reference build has no first-frame
        # input, so it must never be picked to animate a keyframe.
        return "i2v" in modes or "flf2v" in modes
    mtype = entry.get("type")
    if mtype in ("ltx", "minimax"):
        return True
    if mtype == "wan":
        return (wan_comfyui_map().get(model_id) or {}).get("type") in ("i2v", "ti2v")
    if mtype == "hunyuan":
        return (hunyuan_comfyui_map().get(model_id) or {}).get("type") == "i2v"
    if mtype == "cogvideox":
        return "i2v" in model_id
    return False


def i2v_model_for(model_id: str, default: str | None = None) -> str:
    """The model that animates a keyframe for `model_id`: the model itself
    when it takes a first frame, else its same-family I2V sibling
    (wan22-14b → wan22-14b-i2v, hunyuan-t2v → hunyuan-i2v, cogvideox-5b →
    cogvideox-5b-i2v), else `default`."""
    mid = model_id or ""
    if supports_first_frame_i2v(mid):
        return mid
    entry = VIDEO_MODEL_REGISTRY.get(mid) or {}
    for candidate in (f"{mid}-i2v", mid.replace("-t2v", "-i2v")):
        if candidate != mid and candidate in VIDEO_MODEL_REGISTRY \
                and VIDEO_MODEL_REGISTRY[candidate].get("type") == entry.get("type") \
                and supports_first_frame_i2v(candidate):
            return candidate
    # No name-pattern sibling (the H3 reference build): the same-family
    # first-frame model that shares the most companions, so the keyframe is
    # still animated by the family the person picked.
    if entry:
        shared = set(entry.get("requires", []))
        siblings = [
            (len(shared & set(e.get("requires", []))), cid)
            for cid, e in VIDEO_MODEL_REGISTRY.items()
            if cid != mid and e.get("type") == entry.get("type") and supports_first_frame_i2v(cid)
        ]
        if siblings:
            return max(siblings)[1]
    return default if default is not None else DEFAULT_I2V_MODEL


# ── Family specs and extension hooks ─────────────────────────────────────────
# What a family of ComfyUI graphs has in common: alignment, the pixel budget a
# 16 GB card sustains, the VRAM floor, the latent frame rule, the LoRA slot its
# loader offers, whether it decodes audio and how it takes guidance. The
# generator's per-family tables read these; an extension registering a family
# adds a row here instead of editing those tables.
# The negative prompts the model makers' own ComfyUI workflow templates ship
# (package comfyui-workflow-templates-json 0.1.57, the one ComfyUI v0.34.0 pins
# through comfyui-workflow-templates 0.11.48).
# Wan: video_wan2_2_14B_i2v and video_wan2_2_5B_ti2v, verbatim. video_wan2_2_14B_t2v
# adds two content terms (nudity, NSFW) that are left out here: the defaults
# target defects, not content.
WAN_REFERENCE_NEGATIVE = (
    "色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，"
    "低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，"
    "毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走"
)
# LTX: video_ltx2_3_t2v and video_ltx2_5_t2v, verbatim. Not the LTX default: it
# names "cartoon" and "childish", against five of the eight prompt styles.
# scripts/video_prompt_ab.py renders it as a variant.
LTX_REFERENCE_NEGATIVE = "pc game, console game, video game, cartoon, childish, ugly"

FAMILY_SPECS = {
    # vae_decode_whole_clip: both Wan VAEs (2.1 for the 14B, 2.2 for the 5B) decode
    # causally, carrying a cache from each latent frame to the next, so a temporal
    # tile restarts that cache mid-clip. Measured 2026-11-09 on a 14B I2V clip
    # (832x480, 81 frames, RIFE 2x) decoded in 64-frame pieces: mean luma (YAVG)
    # held 73.5-74 to frame 108, fell to 69.1 where the second piece begins
    # (frames 112-120, native 56-60) and stayed at 71.4-72.9 after it. ComfyUI's
    # Wan 2.2 templates decode with plain VAEDecode, which keeps a Wan clip whole
    # in time even when it falls back to tiles.
    "wan": {"dimension_alignment": 16, "max_pixel_area": 1_050_000, "min_vram_gb": 16, "frame_rule": "4n+1",
            "lora_slot": "model_only", "audio_out": False, "guidance": 3.5,
            "frame_snap": "down", "negative_prompt": True,
            "cfg_when_unset": 3.5, "negative_when_unset": WAN_REFERENCE_NEGATIVE,
            "text_encoder_cpu_max_vram_mb": 20 * 1024, "attention": "pytorch",
            "vae_decode_whole_clip": True},
    "cogvideox": {"dimension_alignment": 16, "max_pixel_area": None, "min_vram_gb": 16, "frame_rule": "8n+1",
                  "lora_slot": None, "audio_out": False, "guidance": 6.0,
                  "frame_snap": None, "negative_prompt": True, "cfg_when_unset": 6.0},
    "ltx": {"dimension_alignment": 32, "max_pixel_area": 1_050_000, "min_vram_gb": 16, "frame_rule": "8n+1",
            "lora_slot": "model_only", "audio_out": False, "guidance": 1.0,
            "frame_snap": "down", "min_frames": 9, "frames_when_unset": 65, "negative_prompt": True,
            "cfg_when_unset": 1.0, "cfg_range": [0.0, 1.5],
            "text_encoder_cpu_max_vram_mb": 20 * 1024, "attention": "pytorch"},
    "hunyuan": {"dimension_alignment": 16, "max_pixel_area": 1_050_000, "min_vram_gb": 16, "frame_rule": "4n+1",
                "lora_slot": "model_only", "audio_out": False, "guidance": 6.0,
                "frame_snap": "nearest", "min_frames": 1, "frames_when_unset": 73, "negative_prompt": False,
                "cfg_when_unset": 6.0,
                "text_encoder_cpu_max_vram_mb": 20 * 1024, "attention": "pytorch"},
    "minimax": {"dimension_alignment": 32, "max_pixel_area": 768 * 1344, "min_vram_gb": 16, "frame_rule": "17k+5",
                "lora_slot": "model_only", "audio_out": True, "guidance": None,
                "frame_snap": "up", "min_frames": 5, "frames_when_unset": 124, "negative_prompt": False,
                "enforce_min_steps": True, "attention": "pytorch"},
    # Wan 2.2 S2V, as the work-script graph that rendered music video 16 ran it:
    # cfg 6, text encoder on the default device, plain VAEDecode.
    # oom_retries: on 2026-12-11 the first three renders after a ComfyUI start
    # each ended in 7-15 s with out of memory (6.8-7.7 GiB allocated by torch,
    # about 30 MiB free on a 15.56 GiB card that nvidia-smi showed under 4.3 GB
    # used beforehand), and the fourth request, seconds later, ran. Three
    # retries cover that run of failures. The cause is not known: a fresh
    # ComfyUI on an empty card rendered the same request three times running,
    # and it also rendered with another process taking 2.5-3 GB before the
    # load, while the text encoder was staged, and during sampling. A good
    # render holds 11.8 GB in ComfyUI (text encoder staged, 8.2 GB of the UNet
    # loaded, the rest offloaded).
    "wan_s2v": {"dimension_alignment": 16, "max_pixel_area": 832 * 480, "min_vram_gb": 16, "frame_rule": "4n+1",
                "lora_slot": None, "audio_out": False, "guidance": 6.0,
                "frame_snap": "up", "min_frames": 5, "frames_when_unset": 77, "negative_prompt": True,
                "enforce_min_steps": True, "cfg_when_unset": 6.0, "attention": "pytorch",
                "vae_decode_whole_clip": True, "oom_retries": 3, "oom_retry_wait_s": 10},
    "pan2": {"dimension_alignment": 32, "max_pixel_area": 1248 * 704, "min_vram_gb": 16, "frame_rule": "4n+1",
             "lora_slot": None, "audio_out": False, "guidance": 2.5,
             "frame_snap": "down", "min_frames": 25, "frames_when_unset": 121, "negative_prompt": True,
             "enforce_min_steps": True, "cfg_when_unset": 2.5, "attention": "pytorch",
             "vae_decode_whole_clip": True},
}
# How the render holds a request to these (backend/services/video_render_limits.py):
#   frame_snap          how a length is moved onto frame_rule: "down", "up" (MiniMax's
#                       template rounds up), "nearest", or None (sent as asked)
#   min_frames / frames_when_unset  the floor, and the length used when none is given
#   enforce_min_steps   raise a preset step count to min_steps (a typed count stands)
#   cfg_when_unset / cfg_range      guidance used when none is given; outside the
#                       range the value is kept and logged. The values are the
#                       reference templates' (same package as above): Wan 14B
#                       video_wan2_2_14B_t2v/_i2v 3.5 on the 20-step path, LTX
#                       video_ltx2_3_t2v CFGGuider 1, Hunyuan hunyuan_video_text_to_video
#                       FluxGuidance 6. CogVideoX has no template; 6.0 is the
#                       CogVideoSampler default in the /object_info snapshot
#                       (backend/tests/fixtures/comfyui_object_info.json).
#                       A request that gives no guidance gets this only with
#                       GUAARDVARK_VIDEO_REFERENCE_DEFAULTS on; with it off it keeps
#                       the 7.5 every layer filled in before.
#   negative_when_unset the negative prompt used when none is given, under
#                       GUAARDVARK_VIDEO_REFERENCE_DEFAULTS; None keeps the style's
#   prompt_styles_withheld  {style: why} prompt styles this model is not offered
#                       with (backend/utils/prompt_enhancer.STYLE_SUFFIXES); the
#                       evidence is an A/B run (scripts/video_prompt_ab.py)
#   output_alignment    the grid the finished file lands on when the graph resizes
#                       (a two-stage upscale); requests always snap to it
#   negative_prompt     whether the graph has a negative branch
#   text_encoder_cpu_max_vram_mb    at or below this total VRAM the text encoder
#                       loads on CPU so the UNet keeps the card (Wan UMT5 is ~6.4 GB
#                       resident; on 16-20 GB cards it pushed the GGUF UNet into CPU
#                       offload at ~150 s per step)
#   attention           the backend the graph pins (ModelAttentionBackend) when the
#                       ComfyUI launch asks for one the entry has not verified;
#                       None where the graph cannot take the pin (the CogVideoX
#                       wrapper picks its own attention_mode)
#   attention_verified  on an entry only: {backend: [speed profile ids]} measured
#                       clean. PyTorch, ComfyUI's default and the backend every
#                       render was measured with, is verified everywhere.
#   vae_decode_whole_clip  decode the clip in one temporal piece, tiling only in
#                       space; for a VAE that decodes causally, where a temporal
#                       tile seam shows as a brightness step (Wan, measured above)
#   oom_retries         times a render that ComfyUI ends with out of memory is
#                       queued again, oom_retry_wait_s apart, before it fails;
#                       for a model whose load leaves so little spare that a
#                       passing allocation by another process ends it
# An entry may declare any of these to override its family.
RENDER_LIMIT_KEYS = (
    "frame_snap", "min_frames", "frames_when_unset", "enforce_min_steps", "cfg_when_unset",
    "cfg_range", "negative_prompt", "text_encoder_cpu_max_vram_mb", "attention",
    "negative_when_unset", "prompt_styles_withheld", "output_alignment",
    "vae_decode_whole_clip", "oom_retries", "oom_retry_wait_s",
)


def family_spec(family: str) -> dict:
    return dict(FAMILY_SPECS.get(family or "") or {})


def register_family_spec(family: str, spec: dict, *, replace: bool = False) -> None:
    """Declare a family an extension brings its own builder for."""
    if not family or not isinstance(spec, dict):
        raise ValueError("register_family_spec needs a family name and a spec dict")
    if family in FAMILY_SPECS and not replace:
        raise ValueError(f"family '{family}' is already declared; pass replace=True to override")
    FAMILY_SPECS[family] = dict(spec)


def register_video_model(model_id: str, entry: dict, *, replace: bool = False) -> list:
    """Add a registry entry at runtime (an extension's media_models.py).

    The entry takes the same shape as the ones above; check_files is derived
    the way _normalize_registry does it, and the registry is re-verified so a
    broken entry is logged at once. Returns the verification problems."""
    if not model_id or not isinstance(entry, dict):
        raise ValueError("register_video_model needs an id and an entry dict")
    if model_id in VIDEO_MODEL_REGISTRY and not replace:
        raise ValueError(f"video model '{model_id}' is already registered; pass replace=True to override")
    VIDEO_MODEL_REGISTRY[model_id] = dict(entry)
    _normalize_registry()
    problems = [p for p in verify_registry() if p.startswith(f"{model_id}:")]
    if problems:
        logger.error("register_video_model(%s): %s", model_id, "; ".join(problems))
    return problems


# ── Capability contract ──────────────────────────────────────────────────────
# Flat keys on a generation entry describe what the model can do, so the
# Video Generator, MCP tools and batch generators read data instead of
# testing `type == "minimax"`. Entries that predate the contract get family
# defaults from model_capabilities(); nothing here is a second registry.
CAPABILITY_MODES = ("t2v", "i2v", "l2v", "flf2v", "ref2v", "s2v")
# Voice-driven performers: rendered only by the callers that hand them a voice
# track (Music Video's singing cuts), never offered as t2v/i2v.
PERFORMER_TYPES = ("wan_s2v",)
# Families whose ComfyUI graph stacks user LoRAs (LoraLoaderModelOnly after the
# UNET) and takes a user-chosen text encoder in place of the shipped companion.
# A family not listed refuses that role at add time rather than accepting a
# file the graph would never load. CogVideoX runs through the wrapper nodes and
# has neither hook.
LORA_STACK_TYPES = ("wan", "minimax", "ltx", "hunyuan")
TEXT_ENCODER_SWAP_TYPES = ("wan", "minimax", "ltx", "hunyuan")


def shipped_encoder_for(model_id: str) -> str | None:
    """Id of the text-encoder companion a generation model requires, or None.

    The first encoder in ``requires`` is the one the graph's main text slot
    loads and the one a user encoder replaces; secondary parts (LTX 2.3's text
    projection, Hunyuan's clip_l) stay as shipped."""
    entry = VIDEO_MODEL_REGISTRY.get(model_id) or {}
    for dep in entry.get("requires") or []:
        if (VIDEO_MODEL_REGISTRY.get(dep) or {}).get("type") == "encoder":
            return dep
    return None


def _derived_modes(model_id: str, entry: dict) -> list:
    mtype = entry.get("type")
    if mtype == "wan":
        kind = (wan_comfyui_map().get(model_id) or {}).get("type")
        return {"t2v": ["t2v"], "i2v": ["i2v"], "ti2v": ["t2v", "i2v"]}.get(kind, ["t2v"])
    if mtype == "hunyuan":
        return ["i2v"] if (hunyuan_comfyui_map().get(model_id) or {}).get("type") == "i2v" else ["t2v"]
    if mtype == "cogvideox":
        return ["i2v"] if "i2v" in model_id else ["t2v"]
    if mtype in ("ltx", "minimax"):
        return ["t2v", "i2v"]
    return []


def model_capabilities(model_id: str) -> dict:
    """The capability record for a generation entry (empty dict for companions
    and unknown ids). Declared keys win; the rest are family defaults."""
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "") or {}
    # Audio and singer entries describe their limits here too, but are not
    # GENERATION_TYPES, so no text- or image-to-video picker offers them.
    if entry.get("type") not in GENERATION_TYPES and entry.get("type") not in PERFORMER_TYPES + ("audio",):
        return {}
    caps = {
        "modes": entry.get("modes") or _derived_modes(model_id, entry),
        "audio_out": bool(entry.get("audio_out", False)),
        "audio_in": bool(entry.get("audio_in", False)),
        "cfg": bool(entry.get("cfg", True)),
        "aspect_ratios": list(entry.get("aspect_ratios") or []),
        "dimension_alignment": entry.get("dimension_alignment"),
        "short_side": entry.get("short_side"),
        "max_long_side": entry.get("max_long_side"),
        "max_pixel_area": entry.get("max_pixel_area"),
        "native_fps": entry.get("native_fps"),
        "frame_rule": entry.get("frame_rule"),
        "max_frames": entry.get("max_frames"),
        "frame_caps_by_area": [
            dict(c) for c in (
                entry["frame_caps_by_area"] if "frame_caps_by_area" in entry
                else DEFAULT_FRAME_CAPS_BY_AREA
            )
        ],
        "min_clip_s": entry.get("min_clip_s"),
        "max_clip_s": entry.get("max_clip_s"),
        "duration_tiers": list(entry.get("duration_tiers") or []),
        "min_steps": entry.get("min_steps"),
        "default_steps": entry.get("default_steps"),
        "speed_profiles": {pid: spec for pid, spec in (entry.get("speed_profiles") or {}).items()
                           if not spec.get("unlisted")},
        "full_render": entry.get("full_render"),
        "redraw": entry.get("redraw"),
        "style_embeddings": list(entry.get("style_embeddings") or []),
        "ref_limits": entry.get("ref_limits"),
        "tier_defaults": dict(entry.get("tier_defaults") or {}),
        "min_vram_gb": entry.get("min_vram_gb"),
        "long_take": dict(entry["long_take"]) if entry.get("long_take") else None,
        "license": license_notice(entry),
    }
    caps["supports_t2v"] = "t2v" in caps["modes"]
    caps["supports_i2v"] = "i2v" in caps["modes"] or "flf2v" in caps["modes"]
    spec = family_spec(entry.get("type"))
    if caps["dimension_alignment"] is None:
        caps["dimension_alignment"] = spec.get("dimension_alignment")
    if caps["max_pixel_area"] is None:
        caps["max_pixel_area"] = spec.get("max_pixel_area")
    if not caps["frame_rule"]:
        caps["frame_rule"] = spec.get("frame_rule")
    if caps["min_vram_gb"] is None:
        caps["min_vram_gb"] = spec.get("min_vram_gb")
    for key in RENDER_LIMIT_KEYS:
        caps[key] = entry[key] if key in entry else spec.get(key)
    # Verified backends are measurements of this entry; a model cloned "like" it
    # inherits the pin target through its type, not the measurement.
    caps["attention_verified"] = dict(entry.get("attention_verified") or {"pytorch": ["*"]})
    caps["prompt_styles_withheld"] = dict(caps.get("prompt_styles_withheld") or {})
    from backend.utils.prompt_enhancer import PROMPT_STYLE_IDS
    caps["prompt_styles"] = [s for s in PROMPT_STYLE_IDS if s not in caps["prompt_styles_withheld"]]
    return caps


_SURFACE_SETTING = {
    "music-video": "active_video_model_music_video",
    "film-crew": "active_video_model_film_crew",
}


def _role_ok(model_id: str, role: str) -> bool:
    caps = model_capabilities(model_id)
    if not caps:
        return False
    if role == "t2v":
        return bool(caps.get("supports_t2v"))
    if role == "i2v":
        return bool(caps.get("supports_i2v"))
    if role == "scene":
        modes = caps.get("modes") or []
        return bool(caps.get("audio_out") and (caps.get("supports_i2v") or "ref2v" in modes))
    if role == "ref2v":
        return "ref2v" in (caps.get("modes") or [])
    return False


def _fits_card(model_id: str, total_vram_mb) -> bool:
    """True when the model plus a margin fits a card of ``total_vram_mb``.

    An unread card (0 or None) fits nothing: an automatic pick has to know the
    card can hold the model, and a guess on an unknown card is how a 24 GB
    model lands on an 8 GB one.
    """
    if not total_vram_mb:
        return False
    # The generator refuses a card under the declared floor (with the same
    # half-GB grace), so an automatic pick must not land on one.
    floor_gb = (model_capabilities(model_id) or {}).get("min_vram_gb") or 0
    if floor_gb and float(total_vram_mb) + _MIN_VRAM_GRACE_MB < float(floor_gb) * 1024:
        return False
    booked = admission_vram_mb(model_id, total_vram_mb=total_vram_mb)
    return booked + _VRAM_FIT_MARGIN_MB <= float(total_vram_mb)


def _video_setting(key: str) -> str:
    try:
        from backend.utils.settings_utils import get_setting
        return (get_setting(key, default="") or "").strip()
    except Exception:
        return ""


NO_VIDEO_GPU_MESSAGE = "GPU required for video generation: no supported GPU (NVIDIA, AMD or Apple) detected on this host."


def _probe_total_vram_mb():
    """The card's memory in MB; a GPU on the machine's own memory (GB10), which
    the probe reads as 0, gives its unified pool. 0 when neither is known."""
    try:
        from backend.services.gpu_resource_coordinator import get_available_vram
        total = (get_available_vram() or {}).get("total_mb") or 0
    except Exception:
        total = 0
    if total:
        return total
    try:
        from backend.services.hardware_policy import unified_pool_mb
        return unified_pool_mb()
    except Exception:
        return 0


def _no_gpu_hardware() -> bool:
    """True when the probe found no NVIDIA card and no Apple GPU at all.

    Separates a machine that cannot render video from a card that could not be
    read this time; only the second is helped by picking a model by hand.
    """
    from backend.services.gpu_resource_coordinator import no_gpu_hardware
    return no_gpu_hardware()


def _accept_or_refuse(model_id: str, role: str, comfyui_down_ok: bool = False) -> tuple:
    # Before "not installed": installing a model would not let it render here.
    if _no_gpu_hardware():
        return None, RenderFailure(RenderErrorKind.CARD_TOO_SMALL, NO_VIDEO_GPU_MESSAGE)
    ready, err = preflight_video_model(model_id)
    # A caller that runs prepare_video_model next starts a stopped ComfyUI
    # itself; refusing here would stop it before that start. Callers without
    # that step keep the refusal, or they fail later, mid-job.
    comfyui_down = getattr(err, "kind", None) == RenderErrorKind.COMFYUI_DOWN
    if not ready and not (comfyui_down_ok and comfyui_down):
        return None, err
    if not _role_ok(model_id, role):
        name = (VIDEO_MODEL_REGISTRY.get(model_id) or {}).get("name") or model_id
        return None, f"{name} cannot serve {role} generation."
    return model_id, None


def _hardware_candidates(role: str, total_vram_mb) -> list:
    """Installed models that serve ``role`` and fit the card, best first.

    The compile-time default leads when it qualifies; then the largest model
    the card can hold, so a 16 GB card with two installed families gets the
    higher-fidelity one rather than whichever the registry happens to list
    first. Registry order only breaks ties.
    """
    preferred = DEFAULT_I2V_MODEL if role == "i2v" else DEFAULT_T2V_MODEL
    if role in ("scene", "ref2v"):
        preferred = None
    from backend.services.comfyui_version import comfyui_version, offered
    comfy_ver = comfyui_version()
    candidates = []
    for mid, entry in VIDEO_MODEL_REGISTRY.items():
        if entry.get("type") not in GENERATION_TYPES:
            continue
        if not _role_ok(mid, role):
            continue
        if not offered(mid, comfy_ver):
            continue
        if not is_model_installed(mid):
            continue
        if not _fits_card(mid, total_vram_mb):
            continue
        # An automatic pick never lands on a model Commercial-safe models refuses.
        if commercial_block_reason(mid):
            continue
        candidates.append(mid)
    order = list(VIDEO_MODEL_REGISTRY)
    candidates.sort(key=lambda m: (m != preferred, -vram_mb_for_model(m), order.index(m)))
    return candidates


_ROLE_TEXT = {
    "t2v": "video from text alone",
    "i2v": "video from a start image",
    "scene": "a clip with its own soundtrack",
    "ref2v": "video from reference images, clips and audio",
}


def _same_family_for_role(model_id: str, role: str) -> str | None:
    """A model of ``model_id``'s family that serves ``role``, or None.

    The model itself when it can; for i2v and scene its first-frame sibling
    (i2v_model_for); for t2v and ref2v a model of the same type serving the
    role, an installed one first, then the one sharing the most companions.
    """
    if _role_ok(model_id, role):
        return model_id
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "") or {}
    if not entry:
        return None
    if role in ("i2v", "scene"):
        sibling = i2v_model_for(model_id, default="")
        return sibling if sibling and _role_ok(sibling, role) else None
    shared = set(entry.get("requires", []))
    siblings = [
        (bool(is_model_installed(cid)), len(shared & set(e.get("requires", []))), cid)
        for cid, e in VIDEO_MODEL_REGISTRY.items()
        if cid != model_id and e.get("type") == entry.get("type") and _role_ok(cid, role)
    ]
    return max(siblings)[2] if siblings else None


def resolve_active_video_model(
    role: str,
    explicit: str | None = None,
    *,
    surface: str | None = None,
    comfyui_down_ok: bool = False,
) -> tuple:
    """Pick the video model for this job.

    Priority: explicit request → per-pipeline override → global active
    setting, served from its own family → first installed model that fits
    the card and passes preflight, when the card's memory can be read. A
    typed id that cannot run is refused in one sentence; families are never
    swapped: a global setting whose family cannot serve the role is refused,
    not replaced. Returns ``(model_id, None)`` or ``(None, message)``.

    ``comfyui_down_ok`` accepts a model whose only problem is a stopped
    ComfyUI: for callers that run prepare_video_model next, and for
    displays of the chosen model.
    """
    if role not in ("t2v", "i2v", "scene", "ref2v"):
        return None, f"Unknown video role '{role}'."
    explicit = (explicit or "").strip() or None
    if explicit:
        return _accept_or_refuse(explicit, role, comfyui_down_ok)

    if surface:
        key = _SURFACE_SETTING.get(surface)
        if key:
            override = _video_setting(key)
            if override:
                return _accept_or_refuse(override, role, comfyui_down_ok)

    if role == "i2v":
        i2v_override = _video_setting("active_video_model_i2v")
        if i2v_override:
            return _accept_or_refuse(i2v_override, "i2v", comfyui_down_ok)
    global_id = _video_setting("active_video_model")
    if global_id:
        # The person chose a family. Serve the role from it or say why not;
        # the hardware pick below is for a machine where nobody chose.
        candidate = _same_family_for_role(global_id, role)
        if candidate:
            return _accept_or_refuse(candidate, role, comfyui_down_ok)
        name = (VIDEO_MODEL_REGISTRY.get(global_id) or {}).get("name") or global_id
        return None, (
            f"The active video model, {name}, cannot make {_ROLE_TEXT[role]}, and no model "
            "of its family that can is in the registry. Pick a model for this job, or "
            "change the active video model in Settings."
        )

    total_vram_mb = _probe_total_vram_mb()
    if not total_vram_mb:
        if _no_gpu_hardware():
            return None, NO_VIDEO_GPU_MESSAGE
        return None, (
            "The GPU's memory could not be read, so no video model was picked "
            "automatically. Pick a model for this job, or set the active video model "
            "in Settings."
        )
    candidates = _hardware_candidates(role, total_vram_mb)
    if not candidates:
        return None, "No installed video model is ready for this card."
    # The automatic pick passes the same preflight as a typed one; the first
    # candidate that is ready wins, and when none is, the best one's reason.
    first_refusal = None
    for mid in candidates:
        picked, err = _accept_or_refuse(mid, role, comfyui_down_ok)
        if picked:
            return picked, None
        first_refusal = first_refusal or err
    return None, first_refusal


_FRAME_RULE_RE = re.compile(r"^(\d+)[a-z]\+(\d+)$")


def snap_frames(model_id: str, frames: int, *, up: bool = False) -> int:
    """``frames`` moved onto the model's declared frame grid.

    Rules are written as ``4n+1``, ``8n+1``, ``17k+5``: a step and an offset.
    Snaps down by default (a request is never lengthened without asking); pass
    ``up=True`` to snap up, as the MiniMax template does. A model with no rule
    returns ``frames`` unchanged.
    """
    rule = (model_capabilities(model_id) or {}).get("frame_rule") or ""
    m = _FRAME_RULE_RE.match(str(rule).replace(" ", ""))
    if not m:
        return int(frames)
    step, offset = int(m.group(1)), int(m.group(2))
    n = max(int(frames), offset)
    k, rem = divmod(n - offset, step)
    if up and rem:
        k += 1
    return offset + k * step


def declared_canvas(model_id: str, width: int, height: int) -> Optional[tuple]:
    """(width, height) on the canvas an entry fixes with ``short_side`` and
    ``max_long_side``: the short side at its declared length, the long side
    following the request's aspect up to the cap, orientation kept. None for
    an entry that declares no short side."""
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "") or {}
    short = int(entry.get("short_side") or 0)
    if not short or width <= 0 or height <= 0:
        return None
    align = int(entry.get("dimension_alignment") or 16) or 16
    cap = int(entry.get("max_long_side") or 0)
    long_side = short * max(width, height) / min(width, height)
    if cap:
        long_side = min(long_side, cap)
    long_side = max(short, int(round(long_side / align)) * align)
    if cap and long_side > cap:
        long_side = (cap // align) * align
    return (long_side, short) if width >= height else (short, long_side)


def clip_defaults_for(model_id: str, total_vram_mb=None) -> dict:
    """Native fps/frames/steps/canvas for a model when the caller omitted them."""
    caps = model_capabilities(model_id)
    tiers = tier_defaults_for(model_id, total_vram_mb)
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "") or {}
    fps = int(caps.get("native_fps") or 24)
    max_frames = int(caps.get("max_frames") or 121)
    frames = int(tiers.get("frames") or entry.get("frames_when_unset") or min(49, max_frames))
    frames = max(1, min(frames, max_frames))
    steps = int(tiers.get("steps") or caps.get("default_steps") or 20)
    floor = int(caps.get("min_steps") or 0)
    if floor:
        steps = max(steps, floor)
    width = tiers.get("width")
    height = tiers.get("height")
    if (not width or not height) and declared_canvas(model_id, 16, 9):
        width, height = declared_canvas(model_id, 16, 9)
    if not width or not height:
        area = int(caps.get("max_pixel_area") or 512 * 512)
        align = int(caps.get("dimension_alignment") or 16) or 16
        # 16:9 inside the pixel budget, snapped to alignment.
        h = int((area * 9 / 16) ** 0.5)
        w = int(h * 16 / 9)
        width = max(align, (w // align) * align)
        height = max(align, (h // align) * align)
    return {
        "fps": fps,
        "duration_frames": frames,
        "num_inference_steps": steps,
        "width": int(width),
        "height": int(height),
    }


_LORA_EXPERT_NAMES = (
    ("high", re.compile(r"high[\s_.-]?noise|(?:^|[\s_.-])(?:high|hn)(?:[\s_.-]|$)", re.I)),
    ("low", re.compile(r"low[\s_.-]?noise|(?:^|[\s_.-])(?:low|ln)(?:[\s_.-]|$)", re.I)),
)


def lora_expert(file_spec: dict) -> str | None:
    """The Wan 14B expert a LoRA file was made for: "high", "low", or None for
    one that goes on both. Read from the file's ``expert`` when the entry names
    one, else from the file name (``..._high_noise.safetensors``, ``-HN-``), as
    LoRAs for the two experts are published."""
    declared = (file_spec.get("expert") or "").strip().lower()
    if declared in ("high", "low"):
        return declared
    name = Path(str(file_spec.get("dst") or file_spec.get("src") or "")).stem
    found = [expert for expert, pattern in _LORA_EXPERT_NAMES if pattern.search(name)]
    return found[0] if len(found) == 1 else None


def _is_i2v(model_id: str, entry: dict) -> bool:
    """A user model's id is its file name; the shipped model it was added "like" says what it is."""
    return "i2v" in model_id or "i2v" in str(entry.get("like") or "")


def speed_profile_loras(model_id: str) -> dict:
    """LoRA id -> label of the speed profile that owns it, for one model. A
    profile LoRA is trained for its profile's steps, cfg and shift, and a Wan
    pair is split per expert, so it is never offered or accepted as a free
    adapter: stacked on both experts at the base settings it renders badly."""
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "") or {}
    owned = {}
    for pid, spec in (entry.get("speed_profiles") or {}).items():
        label = spec.get("label") or pid
        if spec.get("lora"):
            owned[spec["lora"]] = label
        for lora_id in (spec.get("loras") or {}).values():
            owned[lora_id] = label
    return owned


def speed_profile_for(model_id: str, profile: str | None) -> dict | None:
    """Resolve a declared speed profile to its settings plus the LoRA filename
    the builder loads (``lora_file``), or None when the model does not declare
    that profile. A profile without a LoRA resolves with ``lora_file`` None."""
    if not profile:
        return None
    entry = VIDEO_MODEL_REGISTRY.get(model_id or "") or {}
    spec = (entry.get("speed_profiles") or {}).get(profile)
    if not spec:
        return None
    resolved = dict(spec)
    resolved["id"] = profile
    resolved["lora_file"] = None
    lora_id = spec.get("lora")
    if lora_id:
        lora_entry = VIDEO_MODEL_REGISTRY.get(lora_id) or {}
        files = lora_entry.get("files") or []
        resolved["lora_file"] = files[0]["dst"] if files else None
        resolved["lora_installed"] = is_model_installed(lora_id)
    pair = spec.get("loras") or {}
    if pair:
        # One LoRA per model role (Wan 14B: unet_high / unet_low).
        resolved["lora_files"] = {}
        installed = True
        for role, pid in pair.items():
            entry = VIDEO_MODEL_REGISTRY.get(pid) or {}
            files = entry.get("files") or []
            resolved["lora_files"][role] = files[0]["dst"] if files else None
            installed = installed and is_model_installed(pid)
        resolved["lora_installed"] = installed
    return resolved


def style_embedding_token(model_id: str, style_id: str | None) -> str | None:
    """The prompt token for a declared style embedding id, or None."""
    if not style_id:
        return None
    for emb in (VIDEO_MODEL_REGISTRY.get(model_id or "") or {}).get("style_embeddings") or []:
        if emb.get("id") == style_id:
            return emb.get("token")
    return None


def vram_tier_for(total_vram_mb: int | float | None, tiers) -> str | None:
    """The largest declared tier key (a VRAM class in GB, as a string) that the
    card meets. Cards that report a few hundred MB under a round number still
    count for it, matching hardware_policy's grace for 15.9 GB "16 GB" cards."""
    if not total_vram_mb or not tiers:
        return None
    total_gb = float(total_vram_mb) / 1024.0 + 0.5
    best = None
    for key in tiers:
        try:
            need = float(key)
        except (TypeError, ValueError):
            continue
        if need <= total_gb and (best is None or need > float(best)):
            best = key
    return best


def tier_defaults_for(model_id: str, total_vram_mb: int | float | None = None) -> dict:
    """The starting settings for this card, chosen from the entry's
    ``tier_defaults``. Probes VRAM when not supplied; returns {} when the
    entry declares no tiers or the card is below every declared class."""
    tiers = (VIDEO_MODEL_REGISTRY.get(model_id or "") or {}).get("tier_defaults") or {}
    if not tiers:
        return {}
    if total_vram_mb is None:
        total_vram_mb = _probe_total_vram_mb()
    key = vram_tier_for(total_vram_mb, tiers)
    if key is None:
        return {}
    return {"tier": key, **tiers[key]}


def wan_comfyui_map() -> dict:
    """Build the ComfyUI Wan loader map from the registry (never raises).

    Returns {model_id: {type, unet_high, unet_low, clip, vae}} derived from the
    same `files[].dst` the downloader writes — so the loader always points at the
    bytes that were actually fetched. Replaces the hand-maintained WAN22_MODELS
    copy in comfyui_video_generator.py.
    """
    out = {}
    try:
        for mid, entry in VIDEO_MODEL_REGISTRY.items():
            if entry.get("type") != "wan":
                continue
            dsts = [f["dst"] for f in entry.get("files", [])]
            high = next((d for d in dsts if "HighNoise" in d), None)
            low = next((d for d in dsts if "LowNoise" in d), None)
            vae = clip = None
            for dep in entry.get("requires", []):
                dep_entry = VIDEO_MODEL_REGISTRY.get(dep, {})
                dep_files = dep_entry.get("files", [])
                dep_dst = dep_files[0]["dst"] if dep_files else (dep_entry.get("check_files") or [None])[0]
                if dep_entry.get("type") == "vae":
                    vae = dep_dst
                elif dep_entry.get("type") == "encoder":
                    clip = dep_dst
            single = high is None and low is None  # single-model TI2V (Wan 2.2 5B)
            out[mid] = {
                "type": "ti2v" if single else ("i2v" if _is_i2v(mid, entry) else "t2v"),
                "single": single,
                "unet": dsts[0] if (single and dsts) else None,
                "unet_high": high,
                "unet_low": low,
                "clip": clip,
                "vae": vae,
            }
    except Exception as e:  # never break generation import over a registry quirk
        logger.error("wan_comfyui_map() build failed: %s", e, exc_info=True)
    return out


def is_ltx25_model(model_id: str) -> bool:
    """True for LTX-2.5 generation ids (Gemma 4 + two-stage, no text_projection)."""
    mid = str(model_id or "")
    if mid.startswith("ltx25"):
        return True
    entry = VIDEO_MODEL_REGISTRY.get(mid) or {}
    return any(str(d).startswith("ltx25") for d in entry.get("requires", []))


def classify_hf_download_error(exc: BaseException, *, repo_id: str | None = None) -> str:
    """Turn a Hugging Face 401/403 into the same copy the image catalog uses.

    Non-gated failures are returned as ``str(exc)`` unchanged.
    """
    msg = str(exc).lower()
    if "429" in msg or "rate limit" in msg or "too many requests" in msg:
        return (
            "Hugging Face rate-limited this lookup. Wait a moment, or set HF_TOKEN in .env."
        )
    if "404" in msg or "entrynotfound" in msg or "repository not found" in msg:
        where = f" '{repo_id}'" if repo_id else ""
        return f"No Hugging Face repo{where} was found."
    gated = any(
        token in msg
        for token in (
            "401",
            "403",
            "gated",
            "restricted",
            "cannot access",
            "access to model",
            "401 client error",
            "403 client error",
        )
    )
    if not gated:
        return str(exc)
    has_token = bool(
        os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    )
    url = f"https://huggingface.co/{repo_id}" if repo_id else "the model page"
    if not has_token:
        return (
            f"Gated on Hugging Face — open {url}, sign in and click 'Agree and access repository', "
            "then set HF_TOKEN in .env to that account's access token and restart the backend."
        )
    return (
        f"Gated on Hugging Face — open {url} and click "
        "'Agree and access repository' with the account your HF_TOKEN belongs to."
    )


# A "32 GB" machine reports about 31.1-31.4 GiB in psutil (firmware and the
# iGPU take their share), so a RAM need is only called short with this much
# slack. Without it int8 would be marked short on exactly the machines it is for.
RAM_NEED_SLACK_GB = 2.0


def short_on_ram(need_gb, total_ram_gb: float) -> bool:
    """True when this machine's RAM is clearly below ``need_gb``.

    Unknown RAM (0) or no need is never short."""
    return bool(need_gb and total_ram_gb and total_ram_gb + RAM_NEED_SLACK_GB < need_gb)


def lower_ram_variant_suggested(model_id: str, total_ram_gb: float) -> bool:
    """True when ``model_id`` is the lower-RAM variant of an entry this machine
    has too little system RAM for (``short_on_ram`` against that entry's
    ``min_system_ram_gb``).

    Unknown RAM (0) suggests nothing: the entries stay side by side unmarked.
    """
    entry = VIDEO_MODEL_REGISTRY.get(model_id) or {}
    base = VIDEO_MODEL_REGISTRY.get(entry.get("lower_ram_variant_of") or "") or {}
    return short_on_ram(base.get("min_system_ram_gb"), total_ram_gb)


def ltx_comfyui_map() -> dict:
    """Build the ComfyUI LTX loader map from the registry (never raises).

    2.3 entries: {unet, clip, text_projection, vae, audio_vae}
    2.5 entries: {unet, clip, vae, audio_vae, upscale_model} — projections
    are baked into the Gemma 4 file, so there is no DualCLIP companion.
    Paths come from the same ``files[].dst`` the downloader writes.
    """
    out = {}
    try:
        for mid, entry in VIDEO_MODEL_REGISTRY.items():
            if entry.get("type") != "ltx":
                continue
            dsts = [f["dst"] for f in entry.get("files", [])]
            unet = dsts[0] if dsts else None
            vae = audio_vae = clip = text_projection = upscale_model = None
            for dep in entry.get("requires", []):
                dep_entry = VIDEO_MODEL_REGISTRY.get(dep, {})
                dep_files = dep_entry.get("files", [])
                dep_dst = dep_files[0]["dst"] if dep_files else (dep_entry.get("check_files") or [None])[0]
                if not dep_dst:
                    continue
                if dep in ("ltx-audio-vae", "ltx25-audio-vae"):
                    audio_vae = dep_dst
                elif dep in ("ltx-text-projection",):
                    text_projection = dep_dst
                elif dep_entry.get("type") == "vae":
                    vae = dep_dst
                elif dep_entry.get("type") == "encoder":
                    clip = dep_dst
                elif dep_entry.get("type") == "upscaler" or dep.endswith("spatial-upscaler"):
                    upscale_model = dep_dst
            mapped = {
                "type": "ti2v",
                "unet": unet,
                "clip": clip,
                "vae": vae,
                "audio_vae": audio_vae,
            }
            if entry.get("loader") == "gguf":
                mapped["loader"] = "gguf"
            if is_ltx25_model(mid):
                mapped["upscale_model"] = upscale_model
            else:
                mapped["text_projection"] = text_projection
            out[mid] = mapped
    except Exception as e:
        logger.error("ltx_comfyui_map() build failed: %s", e, exc_info=True)
    return out


def minimax_comfyui_map() -> dict:
    """Build the ComfyUI MiniMax H3 loader map from the registry (never raises).

    Returns {model_id: {unet, clip, vae, audio_vae}} derived from `files[].dst`,
    so the (future) workflow builder loads exactly the bytes the downloader
    wrote. The two VAEs are told apart by filename because both are type "vae".
    """
    out = {}
    try:
        for mid, entry in VIDEO_MODEL_REGISTRY.items():
            if entry.get("type") != "minimax":
                continue
            dsts = [f["dst"] for f in entry.get("files", [])]
            mapped = {"unet": dsts[0] if dsts else None, "clip": None, "vae": None, "audio_vae": None}
            for dep in entry.get("requires", []):
                dep_entry = VIDEO_MODEL_REGISTRY.get(dep, {})
                dep_files = dep_entry.get("files", [])
                dep_dst = dep_files[0]["dst"] if dep_files else (dep_entry.get("check_files") or [None])[0]
                dep_type = dep_entry.get("type")
                if dep_type == "encoder":
                    mapped["clip"] = dep_dst
                elif dep_type == "vae":
                    mapped["audio_vae" if "audio" in (dep_dst or "") else "vae"] = dep_dst
            out[mid] = mapped
    except Exception as e:
        logger.error("minimax_comfyui_map() build failed: %s", e, exc_info=True)
    return out


def pan2_comfyui_map() -> dict:
    """ComfyUI loader map for PAN 2 entries: {model_id: {unet, clip, vae}} (never raises)."""
    out = {}
    try:
        for mid, entry in VIDEO_MODEL_REGISTRY.items():
            if entry.get("type") != "pan2":
                continue
            dsts = [f["dst"] for f in entry.get("files", [])]
            mapped = {"unet": dsts[0] if dsts else None, "clip": None, "vae": None}
            for dep in entry.get("requires", []):
                dep_entry = VIDEO_MODEL_REGISTRY.get(dep, {})
                dep_files = dep_entry.get("files", [])
                dep_dst = dep_files[0]["dst"] if dep_files else (dep_entry.get("check_files") or [None])[0]
                if dep_entry.get("type") == "encoder":
                    mapped["clip"] = dep_dst
                elif dep_entry.get("type") == "vae":
                    mapped["vae"] = dep_dst
            out[mid] = mapped
    except Exception as e:
        logger.error("pan2_comfyui_map() build failed: %s", e, exc_info=True)
    return out


def s2v_comfyui_map() -> dict:
    """ComfyUI loader map for singer entries: {model_id: {unet, audio_encoder, clip, vae}} (never raises)."""
    out = {}
    try:
        for mid, entry in VIDEO_MODEL_REGISTRY.items():
            if entry.get("type") not in PERFORMER_TYPES:
                continue
            dsts = [f["dst"] for f in entry.get("files", [])]
            mapped = {"unet": dsts[0] if dsts else None, "audio_encoder": None, "clip": None, "vae": None}
            for dep in entry.get("requires", []):
                dep_entry = VIDEO_MODEL_REGISTRY.get(dep, {})
                dep_files = dep_entry.get("files", [])
                dep_dst = dep_files[0]["dst"] if dep_files else (dep_entry.get("check_files") or [None])[0]
                key = {"encoder": "clip", "vae": "vae", "audio_encoder": "audio_encoder"}.get(dep_entry.get("type"))
                if key:
                    mapped[key] = dep_dst
            out[mid] = mapped
    except Exception as e:
        logger.error("s2v_comfyui_map() build failed: %s", e, exc_info=True)
    return out


def music_comfyui_map() -> dict:
    """ComfyUI loader map for audio entries: {model_id: {unet, clip, vae}}."""
    out = {}
    try:
        for mid, entry in VIDEO_MODEL_REGISTRY.items():
            if entry.get("type") != "audio":
                continue
            dsts = [f["dst"] for f in entry.get("files", [])]
            mapped = {"unet": dsts[0] if dsts else None, "clip": None, "vae": None}
            for dep in entry.get("requires", []):
                dep_entry = VIDEO_MODEL_REGISTRY.get(dep, {})
                dep_files = dep_entry.get("files", [])
                dep_dst = dep_files[0]["dst"] if dep_files else None
                if dep_entry.get("type") == "encoder":
                    mapped["clip"] = dep_dst
                elif dep_entry.get("type") == "vae":
                    mapped["vae"] = dep_dst
            out[mid] = mapped
    except Exception as e:
        logger.error("music_comfyui_map() build failed: %s", e, exc_info=True)
    return out


def cogvideox_comfyui_map() -> dict:
    """Build the ComfyUI CogVideoX single-file loader map from the registry
    (never raises). Returns {model_id: {unet, vae}} for the wrapper's
    CogVideoXModelLoader (models/diffusion_models) + CogVideoXVAELoader
    (models/vae). Only entries that use `files` are mapped — cogvideox-5b is a
    diffusers snapshot loaded by directory and is not part of this map."""
    out = {}
    try:
        for mid, entry in VIDEO_MODEL_REGISTRY.items():
            if entry.get("type") != "cogvideox" or not entry.get("files"):
                continue
            unet = entry["files"][0]["dst"]
            vae = None
            for dep in entry.get("requires", []):
                dep_entry = VIDEO_MODEL_REGISTRY.get(dep, {})
                if dep_entry.get("type") == "vae" and dep_entry.get("files"):
                    vae = dep_entry["files"][0]["dst"]
            out[mid] = {"unet": unet, "vae": vae}
    except Exception as e:
        logger.error("cogvideox_comfyui_map() build failed: %s", e, exc_info=True)
    return out


def hunyuan_comfyui_map() -> dict:
    """Build the ComfyUI HunyuanVideo loader map from the registry (never raises).

    Returns {model_id: {type, unet, clip_l, clip_llava, vae, clip_vision}} with
    every filename taken from the same ``files[].dst`` the downloader writes.
    ``clip_vision`` is only populated for image-to-video entries.
    """
    out = {}
    try:
        for mid, entry in VIDEO_MODEL_REGISTRY.items():
            if entry.get("type") != "hunyuan":
                continue
            dsts = [f["dst"] for f in entry.get("files", [])]
            mapped = {
                "type": "i2v" if _is_i2v(mid, entry) else "t2v",
                "unet": dsts[0] if dsts else None,
                "clip_l": None,
                "clip_llava": None,
                "vae": None,
                "clip_vision": None,
            }
            for dep in entry.get("requires", []):
                dep_entry = VIDEO_MODEL_REGISTRY.get(dep, {})
                dep_files = dep_entry.get("files", [])
                dep_dst = dep_files[0]["dst"] if dep_files else (dep_entry.get("check_files") or [None])[0]
                if not dep_dst:
                    continue
                dep_type = dep_entry.get("type")
                if dep_type == "vae":
                    mapped["vae"] = dep_dst
                elif dep_type == "clip_vision":
                    mapped["clip_vision"] = dep_dst
                elif dep_type == "encoder":
                    if "clip_l" in dep_dst:
                        mapped["clip_l"] = dep_dst
                    else:
                        mapped["clip_llava"] = dep_dst
            out[mid] = mapped
    except Exception as e:
        logger.error("hunyuan_comfyui_map() build failed: %s", e, exc_info=True)
    return out


def _verify_capabilities(mid: str, entry: dict) -> list:
    """Contract checks for an entry that declares capabilities: every mode is
    in the vocabulary, every speed profile's LoRA exists and is a LoRA whose
    floor does not exceed its step count, every style token has a file in an
    embedding companion, and a license with a notice names its attribution."""
    problems = []
    for mode in entry.get("modes") or []:
        if mode not in CAPABILITY_MODES:
            problems.append(f"{mid}: unknown mode '{mode}'")
    for pid, spec in (entry.get("speed_profiles") or {}).items():
        steps, floor = spec.get("steps"), spec.get("min_steps")
        if not steps or not floor or floor > steps:
            problems.append(f"{mid}: speed profile '{pid}' needs min_steps <= steps")
        lora_ids = [spec["lora"]] if spec.get("lora") else list((spec.get("loras") or {}).values())
        for lora in lora_ids:
            lora_entry = VIDEO_MODEL_REGISTRY.get(lora)
            if not lora_entry or lora_entry.get("type") != "lora" or not lora_entry.get("files"):
                problems.append(f"{mid}: speed profile '{pid}' names unknown LoRA '{lora}'")
            elif mid not in (lora_entry.get("applies_to") or []):
                problems.append(f"{mid}: LoRA '{lora}' does not list it in applies_to")
    embedding_files = set()
    for dep in entry.get("requires", []):
        dep_entry = VIDEO_MODEL_REGISTRY.get(dep) or {}
        if dep_entry.get("type") == "embedding":
            embedding_files.update(f["dst"] for f in dep_entry.get("files", []))
    for emb in entry.get("style_embeddings") or []:
        if emb.get("file") not in embedding_files:
            problems.append(f"{mid}: style embedding '{emb.get('id')}' has no file in an embedding companion")
    if entry.get("min_steps") and entry.get("default_steps") \
            and entry["default_steps"] < entry["min_steps"]:
        problems.append(f"{mid}: default_steps below min_steps")
    lic = entry.get("license")
    if isinstance(lic, dict) and lic.get("note") and not lic.get("attribution"):
        problems.append(f"{mid}: a license with a note must name its attribution")
    for tier, defaults in (entry.get("tier_defaults") or {}).items():
        prof = defaults.get("speed_profile")
        if prof and prof not in (entry.get("speed_profiles") or {}):
            problems.append(f"{mid}: tier '{tier}' default names unknown speed profile '{prof}'")
    return problems


def _verify_lora_scope(mid: str, entry: dict) -> list:
    """A LoRA names the generation models it applies to, or declares
    `adapter: False` so no picker offers it. An empty `applies_to` means
    "applies to nothing", never "applies to everything"."""
    applies = entry.get("applies_to") or []
    if entry.get("adapter") is False:
        return [f"{mid}: adapter False but applies_to lists models"] if applies else []
    if not applies:
        return [f"{mid}: LoRA must list the models it applies to, or set adapter False"]
    problems = []
    for target in applies:
        target_entry = VIDEO_MODEL_REGISTRY.get(target)
        if not target_entry:
            problems.append(f"{mid}: applies_to names unknown model '{target}'")
        elif target_entry.get("type") not in GENERATION_TYPES + PERFORMER_TYPES:
            problems.append(f"{mid}: applies_to names '{target}', which is not a generation model")
    return problems


def verify_registry() -> list:
    """Sanity-check the registry is internally complete. Returns a list of
    human-readable problems (empty = healthy). Never raises."""
    problems = []
    try:
        from backend.services.comfyui_version import parse_version
        for mid, entry in VIDEO_MODEL_REGISTRY.items():
            if "min_comfyui" in entry and parse_version(entry["min_comfyui"]) is None:
                problems.append(f"{mid}: min_comfyui '{entry['min_comfyui']}' is not a 'major.minor' version")
            if not entry.get("check_files"):
                problems.append(f"{mid}: no check_files (and no files/hf_filename to derive from)")
            lic = entry.get("license")
            if not isinstance(lic, dict) or not lic.get("name") \
                    or lic.get("commercial") not in model_license.COMMERCIAL_VALUES:
                # A user-added entry carries its model card's tag, or nothing.
                if not entry.get("user"):
                    problems.append(f"{mid}: no license record with a name and a commercial value")
            for dep in entry.get("requires", []):
                if dep not in VIDEO_MODEL_REGISTRY:
                    problems.append(f"{mid}: requires unknown model '{dep}'")
            if entry.get("type") == "lora":
                problems.extend(_verify_lora_scope(mid, entry))
            if entry.get("type") == "wan":
                problems.extend(_verify_capabilities(mid, entry))
                m = wan_comfyui_map().get(mid, {})
                # Single-model TI2V (5B) has one `unet`; MoE (A14B) has high/low experts.
                required = ("unet", "clip", "vae") if m.get("single") else ("unet_high", "unet_low", "clip", "vae")
                for k in required:
                    if not m.get(k):
                        problems.append(f"{mid}: ComfyUI map missing '{k}' (companion/file not resolvable)")
            if entry.get("type") == "ltx":
                m = ltx_comfyui_map().get(mid, {})
                required = (
                    ("unet", "clip", "vae", "audio_vae", "upscale_model")
                    if is_ltx25_model(mid)
                    else ("unet", "clip", "text_projection", "vae", "audio_vae")
                )
                for k in required:
                    if not m.get(k):
                        problems.append(f"{mid}: LTX ComfyUI map missing '{k}'")
            if entry.get("type") == "minimax":
                m = minimax_comfyui_map().get(mid, {})
                for k in ("unet", "clip", "vae", "audio_vae"):
                    if not m.get(k):
                        problems.append(f"{mid}: MiniMax ComfyUI map missing '{k}'")
                problems.extend(_verify_capabilities(mid, entry))
            if entry.get("type") == "pan2":
                m = pan2_comfyui_map().get(mid, {})
                for k in ("unet", "clip", "vae"):
                    if not m.get(k):
                        problems.append(f"{mid}: PAN 2 ComfyUI map missing '{k}'")
                problems.extend(_verify_capabilities(mid, entry))
            if entry.get("type") in PERFORMER_TYPES:
                m = s2v_comfyui_map().get(mid, {})
                for k in ("unet", "audio_encoder", "clip", "vae"):
                    if not m.get(k):
                        problems.append(f"{mid}: singer ComfyUI map missing '{k}'")
                problems.extend(_verify_capabilities(mid, entry))
            if entry.get("type") == "audio":
                m = music_comfyui_map().get(mid, {})
                from backend.services.comfyui_audio_workflows import graph_loaders
                for k in graph_loaders(entry.get("audio_graph")):
                    if not m.get(k):
                        problems.append(f"{mid}: music ComfyUI map missing '{k}'")
                problems.extend(_verify_capabilities(mid, entry))
            if entry.get("type") == "cogvideox" and entry.get("files"):
                m = cogvideox_comfyui_map().get(mid, {})
                for k in ("unet", "vae"):
                    if not m.get(k):
                        problems.append(f"{mid}: CogVideoX ComfyUI map missing '{k}'")
            if entry.get("type") == "hunyuan":
                m = hunyuan_comfyui_map().get(mid, {})
                required = ("unet", "clip_l", "clip_llava", "vae")
                if m.get("type") == "i2v":
                    required += ("clip_vision",)
                for k in required:
                    if not m.get(k):
                        problems.append(f"{mid}: Hunyuan ComfyUI map missing '{k}'")
    except Exception as e:
        problems.append(f"verify_registry crashed: {e}")
    return problems


_normalize_registry()

try:
    from backend.services.user_video_models import load_user_catalog
    load_user_catalog()
except Exception as e:
    logger.error("user video catalog failed to load: %s", e)

# Loud-but-non-fatal startup check: drift/typos surface in logs instead of as a
# mysterious blank render later.
_problems = verify_registry()
if _problems:
    logger.error("Video model registry has %d consistency problem(s): %s",
                 len(_problems), "; ".join(_problems))
