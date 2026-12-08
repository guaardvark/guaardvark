"""What a Cast train base needs downloaded before it trains: where it is, and Install.

A distilled base (Z-Image Turbo) needs a de-distillation adapter fused in while
a LoRA trains on it (``train_adapter`` on its media_model_registry entry). A
base trained by ai-toolkit (Ideogram 4) needs its full training weights
(``train_downloads``), which are not the files it renders from. Training uses
them whenever they are on this machine and never fetches them; the download
happens only from Install on the Cast page.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Dict, Optional

from backend.services import model_license
from backend.utils import network_access as na

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_installs: Dict[str, Dict[str, Any]] = {}


def declared(base_model_id: str | None) -> Optional[dict[str, Any]]:
    """What the base needs downloaded to train, or None when it needs nothing.

    The ``train_adapter`` entry as declared, or for ``train_downloads`` one spec
    of kind "weights" covering every repo in it."""
    from backend.services.media_model_registry import get_profile
    profile = get_profile(base_model_id) or {}
    comfy_models = profile.get("train_comfy_models")
    if comfy_models:
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, is_model_installed
        entries = [VIDEO_MODEL_REGISTRY[mid] for mid in comfy_models if mid in VIDEO_MODEL_REGISTRY]
        # The size left to fetch; the whole set once everything is installed.
        missing = [VIDEO_MODEL_REGISTRY[mid] for mid in comfy_models
                   if mid in VIDEO_MODEL_REGISTRY and not is_model_installed(mid)]
        repos = list(dict.fromkeys(e["hf_repo"] for e in entries))
        return {
            "kind": "weights",
            "name": f"{profile.get('name')} training files",
            "hf_repo": repos[0],
            "sources": repos,
            "comfy_models": list(comfy_models),
            "size_mb": int(sum(float(e.get("size_gb") or 0) for e in (missing or entries)) * 1000),
            "license": profile.get("license"),
        }
    downloads = profile.get("train_downloads")
    if downloads:
        return {
            "kind": "weights",
            "name": f"{profile.get('name')} training weights",
            "hf_repo": downloads[0]["hf_repo"],
            "sources": [d["hf_repo"] for d in downloads],
            "downloads": [dict(d) for d in downloads],
            "size_mb": int(sum(float(d.get("size_gb") or 0) for d in downloads) * 1000),
            "license": profile.get("license"),
        }
    return profile.get("train_adapter") or None


def adapter_path(base_model_id: str | None) -> Optional[str]:
    """The adapter file (or, for training weights, the base folder) on this
    machine, or None. Never touches the network.

    A path set in the entry's environment variable wins over the installed copy.
    """
    spec = declared(base_model_id)
    if not spec:
        return None
    if spec.get("kind") == "weights":
        from backend.services.media_model_registry import (
            get_profile, train_base_missing_message, train_base_path,
        )
        profile = get_profile(base_model_id) or {}
        return None if train_base_missing_message(profile) else train_base_path(profile)
    from backend.utils.model_file_integrity import file_complete
    explicit = os.environ.get(spec.get("env") or "", "").strip()
    if explicit:
        return explicit if file_complete(explicit) else None
    from backend.services.local_weights import cached_path
    cached = cached_path(spec["hf_repo"], spec["filename"])
    return cached if cached and file_complete(cached) else None


def status(base_model_id: str | None) -> dict[str, Any]:
    """For the Cast page: whether the base needs an adapter, has it, or is fetching it."""
    spec = declared(base_model_id)
    if not spec:
        return {"needed": False, "installed": False, "base_model_id": base_model_id}
    with _lock:
        job = dict(_installs.get(spec["hf_repo"]) or {"state": "idle"})
    return {
        "needed": True,
        "kind": spec.get("kind") or "adapter",
        "installed": adapter_path(base_model_id) is not None,
        "base_model_id": base_model_id,
        "name": spec.get("name"),
        "source": ", ".join(spec.get("sources") or [spec["hf_repo"]]),
        "size_mb": spec.get("size_mb"),
        "license": spec.get("license"),
        "install": job,
        **model_license.license_fields(spec, spec.get("name")),
    }


def start_install(base_model_id: str | None) -> dict[str, Any]:
    """Download the adapter in the background. The only path that fetches it."""
    spec = declared(base_model_id)
    if not spec or adapter_path(base_model_id):
        return status(base_model_id)
    blocked = model_license.commercial_block_reason(spec, spec.get("name"))
    if blocked:
        return {**status(base_model_id), "error": blocked}
    na.require(na.hugging_face_url(), "model-install")
    repo = spec["hf_repo"]
    with _lock:
        running = (_installs.get(repo) or {}).get("state") == "running"
        if not running:
            _installs[repo] = {"state": "running", "progress": 0, "error": None,
                               "started_at": time.time()}
    if not running:
        threading.Thread(target=_run_install, args=(dict(spec),), daemon=True,
                         name="cast-train-adapter-install").start()
    return status(base_model_id)


def _run_weights_install(spec: dict[str, Any]) -> None:
    """Fetch each repo of a base's ``train_downloads`` into the image models directory."""
    from huggingface_hub import snapshot_download
    from backend.services.media_model_registry import _models_dir

    repo = spec["hf_repo"]
    root = _models_dir()
    folders = [root / d["dir"] for d in spec["downloads"]]
    total = int(spec.get("size_mb") or 0) * 1000 ** 2
    stop = threading.Event()

    def _bytes() -> int:
        n = 0
        for folder in folders:
            for dirpath, _dirs, files in os.walk(folder):
                for f in files:
                    try:
                        n += os.path.getsize(os.path.join(dirpath, f))
                    except OSError:
                        pass
        return n

    def _watch() -> None:
        while not stop.wait(2.0):
            with _lock:
                job = _installs.get(repo)
                if not job or job.get("state") != "running":
                    return
                if total:
                    job["progress"] = min(99, int(100 * _bytes() / total))

    threading.Thread(target=_watch, daemon=True, name="cast-train-weights-progress").start()
    try:
        for d, folder in zip(spec["downloads"], folders):
            logger.info("Cast training weights: installing %s into %s", d["hf_repo"], folder)
            # A gated repo reads the token saved by `hf auth login`; the others need none.
            snapshot_download(repo_id=d["hf_repo"], local_dir=str(folder),
                              ignore_patterns=d.get("ignore") or None,
                              token=None if d.get("gated") else False)
        with _lock:
            _installs[repo] = {"state": "done", "progress": 100, "error": None, "finished_at": time.time()}
        logger.info("Cast training weights: %s installed", spec.get("name"))
    except Exception as e:  # noqa: BLE001 — shown on the Cast page
        logger.error("Cast training weights install failed: %s", e)
        with _lock:
            _installs[repo] = {"state": "failed", "progress": None,
                               "error": f"{e.__class__.__name__}: {str(e)[:200]}",
                               "finished_at": time.time()}
    finally:
        stop.set()


def _run_comfy_models_install(spec: dict[str, Any]) -> None:
    """Fetch the ComfyUI registry models a base trains from that are not installed,
    each to where its registry entry puts it."""
    from backend.services.video_model_registry import (
        VIDEO_MODEL_REGISTRY, download_entry_files, is_model_installed, resolve_entry_dir,
    )

    repo = spec["hf_repo"]
    todo = [mid for mid in spec["comfy_models"] if not is_model_installed(mid)]
    total_gb = sum(float(VIDEO_MODEL_REGISTRY[mid].get("size_gb") or 0) for mid in todo) or 1.0
    done_gb = 0.0
    try:
        for mid in todo:
            entry = VIDEO_MODEL_REGISTRY[mid]
            logger.info("Cast training files: installing %s", entry.get("name") or mid)
            folder = resolve_entry_dir(entry)
            folder.mkdir(parents=True, exist_ok=True)
            download_entry_files(entry, folder)
            if not is_model_installed(mid):
                raise RuntimeError(f"the download finished without {entry.get('name') or mid}")
            done_gb += float(entry.get("size_gb") or 0)
            with _lock:
                job = _installs.get(repo)
                if job and job.get("state") == "running":
                    job["progress"] = min(99, int(100 * done_gb / total_gb))
        with _lock:
            _installs[repo] = {"state": "done", "progress": 100, "error": None, "finished_at": time.time()}
        logger.info("Cast training files: %s installed", spec.get("name"))
    except Exception as e:  # noqa: BLE001 — shown on the Cast page
        logger.error("Cast training files install failed: %s", e)
        with _lock:
            _installs[repo] = {"state": "failed", "progress": None,
                               "error": f"{e.__class__.__name__}: {str(e)[:200]}",
                               "finished_at": time.time()}


def _run_install(spec: dict[str, Any]) -> None:
    if spec.get("comfy_models"):
        _run_comfy_models_install(spec)
        return
    if spec.get("kind") == "weights":
        _run_weights_install(spec)
        return
    from huggingface_hub import hf_hub_download
    from backend.services.local_weights import cached_path, hf_repo_cache_dir

    repo, filename = spec["hf_repo"], spec["filename"]
    cache = hf_repo_cache_dir(repo)
    total = int(spec.get("size_mb") or 0) * 1000 ** 2
    stop = threading.Event()

    def _bytes() -> int:
        n = 0
        for root, _dirs, files in os.walk(cache):
            for f in files:
                path = os.path.join(root, f)
                try:
                    if not os.path.islink(path):
                        n += os.path.getsize(path)
                except OSError:
                    pass
        return n

    baseline = _bytes()

    def _watch() -> None:
        while not stop.wait(1.0):
            with _lock:
                job = _installs.get(repo)
                if not job or job.get("state") != "running":
                    return
                if total:
                    job["progress"] = min(99, int(100 * max(0, _bytes() - baseline) / total))

    threading.Thread(target=_watch, daemon=True, name="cast-train-adapter-progress").start()
    try:
        logger.info("Cast training adapter: installing %s/%s", repo, filename)
        hf_hub_download(repo_id=repo, filename=filename, token=False)
        if not cached_path(repo, filename):
            raise RuntimeError("the download finished without the adapter file")
        with _lock:
            _installs[repo] = {"state": "done", "progress": 100, "error": None,
                               "finished_at": time.time()}
        logger.info("Cast training adapter: %s installed", filename)
    except Exception as e:  # noqa: BLE001 — shown on the Cast page
        logger.error("Cast training adapter install failed: %s", e)
        with _lock:
            _installs[repo] = {"state": "failed", "progress": None,
                               "error": f"{e.__class__.__name__}: {str(e)[:200]}",
                               "finished_at": time.time()}
    finally:
        stop.set()
