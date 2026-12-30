"""What a Cast train base needs downloaded before it trains: where it is, and Install.

A distilled base (Z-Image Turbo) needs a de-distillation adapter fused in while
a LoRA trains on it (``train_adapter`` on its media_model_registry entry). A
base trained by ai-toolkit (Ideogram 4) needs its full training weights
(``train_downloads``), which are not the files it renders from. Training uses
them whenever they are on this machine and never fetches them; the download
happens only from Install on the Cast page.

Such a base also needs the trainer program itself, ai-toolkit, which the same
Install sets up after the weights (plugins/lora_trainer/scripts/setup_ai_toolkit.sh:
the source at a pinned commit from GitHub and its Python packages).
"""
from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from pathlib import Path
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


# What Install fetches for a base trained by ai-toolkit, besides its weights.
# Size: the source, torch with its CUDA libraries and the requirements, as the
# setup script's header gives it.
AI_TOOLKIT = {
    "name": "ai-toolkit",
    "source": "github.com/ostris/ai-toolkit, pypi.org and download.pytorch.org",
    "hosts": ["https://codeload.github.com", "https://pypi.org",
              "https://files.pythonhosted.org", "https://download.pytorch.org"],
    "size_mb": 10000,
    "license": model_license.MIT,
}
# Progress shown while the setup script runs, by the line it last printed.
_SETUP_MILESTONES = (
    ("Fetching ai-toolkit", 3), ("Creating venv", 8), ("Installing torch", 12),
    ("Installing ai-toolkit's requirements", 60), ("Checking the install", 95),
)
_SETUP_TIMEOUT_S = 90 * 60


def card_too_small_message(base_model_id: str | None, base_storage: str | None = None) -> Optional[str]:
    """Why this card can never hold a training on the base, or None. The run's own
    memory check (gpu_resource_policy.fit_verdict) refuses the same cards, but only
    after the files are downloaded and the job has queued. An unread card passes."""
    from backend.services.gpu_resource_policy import compositor_vram_reserve_mb, fit_verdict
    from backend.services.media_model_registry import get_profile, train_vram_mb
    profile = get_profile(base_model_id)
    if not profile:
        return None
    need = train_vram_mb(profile, base_storage)
    reserve = compositor_vram_reserve_mb()
    fit = fit_verdict(need, reserve_mb=reserve)
    if not fit.capacity:
        return None
    kept = f", {reserve / 1024:.1f} GB of it kept for the desktop" if reserve else ""
    return (f"Training a character on {profile.get('name')} needs about {need / 1024:.1f} GB of graphics "
            f"memory, and this card has {fit.total_mb / 1024:.1f} GB{kept}.")


def _trainer_unsupported(base_model_id: str | None) -> Optional[str]:
    """Why this computer cannot run ai-toolkit, or None. Its setup is for Linux
    with an NVIDIA card (plugins/lora_trainer/scripts/setup_ai_toolkit.sh)."""
    from backend.services.media_model_registry import get_profile
    from backend.utils.gpu_visibility import nvidia_gpu_present
    from backend.utils.platform import os_name
    if os_name() == "Linux" and nvidia_gpu_present():
        return card_too_small_message(base_model_id)
    name = (get_profile(base_model_id) or {}).get("name") or "this base"
    return f"Training on {name} needs Linux and an NVIDIA graphics card, and this computer does not have both."


def trainer_status(base_model_id: str | None) -> Optional[dict[str, Any]]:
    """The trainer program a base needs and whether it is installed; None for a
    base the built-in trainers handle."""
    try:
        from plugins.lora_trainer.real_trainer import RealLoraTrainer
    except Exception:  # noqa: BLE001 - the plugin folder is absent on a trimmed install
        return None
    if RealLoraTrainer._resolve_backend(base_model_id) != "ai_toolkit":
        return None
    installed = RealLoraTrainer.trainer_missing_message(base_model_id) is None
    return {
        "name": AI_TOOLKIT["name"],
        "installed": installed,
        # The program is shared by its bases, so the card is checked per base even
        # once it is installed.
        "unsupported": (card_too_small_message(base_model_id) if installed
                        else _trainer_unsupported(base_model_id)),
        "source": AI_TOOLKIT["source"],
        "size_mb": AI_TOOLKIT["size_mb"],
        "license": AI_TOOLKIT["license"]["name"],
    }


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
    trainer = trainer_status(base_model_id)
    files_installed = adapter_path(base_model_id) is not None
    return {
        "needed": True,
        "kind": spec.get("kind") or "adapter",
        # Ready to train: the files and, where the base needs one, its trainer.
        "installed": files_installed and (trainer is None or trainer["installed"]),
        "files_installed": files_installed,
        "trainer": trainer,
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
    if not spec:
        return status(base_model_id)
    need_files = adapter_path(base_model_id) is None
    trainer = trainer_status(base_model_id)
    need_trainer = bool(trainer) and not trainer["installed"]
    if not need_files and not need_trainer:
        return status(base_model_id)
    blocked = model_license.commercial_block_reason(spec, spec.get("name"))
    # Before the base's files, which are of no use without the trainer.
    blocked = blocked or (trainer or {}).get("unsupported")
    if blocked:
        return {**status(base_model_id), "error": blocked}
    if need_files:
        na.require(na.hugging_face_url(), "model-install")
    if need_trainer:
        for host in AI_TOOLKIT["hosts"]:
            na.require(host, "model-install")
    repo = spec["hf_repo"]
    with _lock:
        running = (_installs.get(repo) or {}).get("state") == "running"
        if not running:
            _installs[repo] = {"state": "running", "progress": 0, "error": None,
                               "started_at": time.time()}
    if not running:
        threading.Thread(target=_install_all, args=(dict(spec), need_files, need_trainer),
                         daemon=True, name="cast-train-adapter-install").start()
    return status(base_model_id)


def _install_all(spec: dict[str, Any], need_files: bool, need_trainer: bool) -> None:
    """The base's files, then its trainer program; the second only if the first landed."""
    repo = spec["hf_repo"]
    if need_files:
        _run_install(spec)
        with _lock:
            if (_installs.get(repo) or {}).get("state") != "done":
                return
    if need_trainer:
        with _lock:
            _installs[repo] = {"state": "running", "progress": 0, "error": None,
                               "started_at": time.time(), "step": "trainer"}
        _run_trainer_install(repo)


def _run_trainer_install(repo: str, plugin_dir: Optional[str | Path] = None) -> None:
    """Run the ai-toolkit setup script and report it under ``repo``'s install job.

    ``plugin_dir`` installs under another folder than the lora_trainer plugin's.
    """
    from backend.config import LOG_DIR
    from plugins.lora_trainer.real_trainer import RealLoraTrainer

    script = RealLoraTrainer._PLUGIN_ROOT / "scripts" / "setup_ai_toolkit.sh"
    # The script builds its own venv; the backend's must not leak into it.
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV") and not k.startswith("PIP_")}
    # The backend hides the GPU from its own process to keep indexing on the
    # CPU; the script's last step loads the trainer, which needs to see the card.
    if not env.get("CUDA_VISIBLE_DEVICES"):
        env.pop("CUDA_VISIBLE_DEVICES", None)
    if plugin_dir:
        env["LORA_TRAINER_DIR"] = str(plugin_dir)
    log_path = Path(LOG_DIR) / "ai_toolkit_setup.log"
    last = ""
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        logger.info("Cast trainer install: running %s", script)
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
            proc = subprocess.Popen(["bash", str(script)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, env=env, start_new_session=True)
            # The script's own session, so pip and curl end with it.
            timer = threading.Timer(_SETUP_TIMEOUT_S, lambda: os.killpg(proc.pid, 9))
            timer.daemon = True
            timer.start()
            try:
                for line in proc.stdout:
                    line = line.rstrip()
                    if not line:
                        continue
                    log.write(line + "\n")
                    log.flush()
                    last = line
                    for marker, percent in _SETUP_MILESTONES:
                        if line.startswith(marker):
                            with _lock:
                                job = _installs.get(repo)
                                if job and job.get("state") == "running":
                                    job["progress"] = percent
                rc = proc.wait()
            finally:
                timer.cancel()
        if rc != 0:
            raise RuntimeError(f"{last[:200] or 'the setup script failed'} (details in {log_path.name})")
        with _lock:
            _installs[repo] = {"state": "done", "progress": 100, "error": None, "finished_at": time.time()}
        logger.info("Cast trainer install: ai-toolkit installed")
    except Exception as e:  # noqa: BLE001 — shown on the Cast page
        logger.error("Cast trainer install failed: %s", e)
        with _lock:
            _installs[repo] = {"state": "failed", "progress": None,
                               "error": f"{e.__class__.__name__}: {str(e)[:260]}",
                               "finished_at": time.time()}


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


def _folder_bytes(folders) -> int:
    """Bytes under ``folders``, partial ``.incomplete`` downloads included."""
    n = 0
    for folder in folders:
        for dirpath, _dirs, files in os.walk(folder):
            for f in files:
                path = os.path.join(dirpath, f)
                try:
                    if not os.path.islink(path):
                        n += os.path.getsize(path)
                except OSError:
                    pass
    return n


def _watch_download(repo: str, folders, total_bytes: int, stop: threading.Event,
                    interval: float = 1.5) -> None:
    """Report the bytes landing in ``folders`` on the running install job.

    Counts growth from the first read, so files already on disk are not progress.
    Progress never goes backwards and stays under 100 until the install ends.
    """
    baseline = _folder_bytes(folders)
    last_t, last_bytes = time.time(), 0
    speed = 0.0
    while not stop.wait(interval):
        got = max(0, _folder_bytes(folders) - baseline)
        now = time.time()
        if now > last_t:
            rate = (got - last_bytes) / (now - last_t) / 1e6
            # Smoothed, so one slow read does not swing the number.
            speed = rate if speed == 0.0 else 0.6 * speed + 0.4 * rate
        last_t, last_bytes = now, got
        with _lock:
            job = _installs.get(repo)
            if not job or job.get("state") != "running":
                return
            percent = min(99, int(100 * got / total_bytes)) if total_bytes else 0
            job["progress"] = max(job.get("progress") or 0, percent)
            job["downloaded_gb"] = round(got / 1e9, 2)
            job["total_gb"] = round(total_bytes / 1e9, 2)
            job["speed_mbps"] = round(max(0.0, speed), 1)


def _run_comfy_models_install(spec: dict[str, Any]) -> None:
    """Fetch the ComfyUI registry models a base trains from that are not installed,
    each to where its registry entry puts it."""
    from backend.services.video_model_registry import (
        VIDEO_MODEL_REGISTRY, download_entry_files, is_model_installed, resolve_entry_dir,
    )

    repo = spec["hf_repo"]
    todo = [mid for mid in spec["comfy_models"] if not is_model_installed(mid)]
    total_gb = sum(float(VIDEO_MODEL_REGISTRY[mid].get("size_gb") or 0) for mid in todo) or 1.0
    folders = list(dict.fromkeys(resolve_entry_dir(VIDEO_MODEL_REGISTRY[mid]) for mid in todo))
    stop = threading.Event()
    # hf_hub_download stages `.incomplete` files under the target folder, so the
    # folders watched here see the bytes while a single large file is fetched.
    threading.Thread(target=_watch_download, args=(repo, folders, int(total_gb * 1e9), stop),
                     daemon=True, name="cast-train-files-progress").start()
    try:
        for mid in todo:
            entry = VIDEO_MODEL_REGISTRY[mid]
            logger.info("Cast training files: installing %s", entry.get("name") or mid)
            folder = resolve_entry_dir(entry)
            folder.mkdir(parents=True, exist_ok=True)
            download_entry_files(entry, folder)
            if not is_model_installed(mid):
                raise RuntimeError(f"the download finished without {entry.get('name') or mid}")
        with _lock:
            _installs[repo] = {"state": "done", "progress": 100, "error": None, "finished_at": time.time()}
        logger.info("Cast training files: %s installed", spec.get("name"))
    except Exception as e:  # noqa: BLE001 — shown on the Cast page
        logger.error("Cast training files install failed: %s", e)
        with _lock:
            _installs[repo] = {"state": "failed", "progress": None,
                               "error": f"{e.__class__.__name__}: {str(e)[:200]}",
                               "finished_at": time.time()}
    finally:
        stop.set()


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
