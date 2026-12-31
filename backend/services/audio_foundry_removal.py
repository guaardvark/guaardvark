"""Remove an installed Audio Foundry model from Audio Studio → Manage models.

One plan, used twice: ``removal_plan`` lists what Remove would delete (paths and
bytes) for the confirmation dialog, and ``remove_model`` builds the same plan
again and deletes exactly that, so the dialog and the deletion cannot drift apart.

What a row owns:

* A Hugging Face cache row (Chatterbox, Kokoro, ACE-Step v1, Stable Audio Open):
  the repo's revisions in the cache, when no other installed row names that repo.
  Chatterbox TTS and Chatterbox Multilingual both name ``ResembleAI/chatterbox``,
  so while the other is installed only the row's own files go. Both deletions are
  huggingface_hub's (scan_cache_dir, then delete_revisions or delete_files): the
  cache keeps Xet downloads in one store shared by all repos, and only it knows
  when a stored file is no longer linked from anywhere.
* A row whose weights live under ``data/models`` (ACE-Step 1.5 and 1.5 XL,
  Stable Audio 3 Medium, Chatterbox Multilingual): the files its catalog names,
  never a file another installed row also reads. ACE-Step 1.5 and 1.5 XL share
  ``data/models/ace-step-1.5``; XL's files sit in their own subfolder.
* Its own Python environment (``venv-music15``, ``venv-sa3``): a separate choice,
  off by default, and offered only when no other installed row uses it.

Not removable here: Kokoro language packs (pip packages) and MiniMax Music 3,
which the video page's model manager installs into ComfyUI.

Refused while an install runs, while a job is queued or running on the model,
or while the Audio Foundry has it loaded.
"""
from __future__ import annotations

import logging
import os
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.services import audio_foundry_models as afm
from backend.utils.path_guard import PathEscapesRoot, contained

logger = logging.getLogger(__name__)

AUDIO_FOUNDRY_URL = "http://127.0.0.1:8206"
_PLUGIN_TIMEOUT_S = 5


# ---- what a row owns ----------------------------------------------------------

def _installed(entry: Dict[str, Any]) -> bool:
    return not afm._missing_parts_of(entry)


def _others(entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every other catalog row that is installed on this machine."""
    return [e for e in afm.AUDIO_FOUNDRY_MODELS
            if e["id"] != entry["id"] and not e.get("language_pack") and _installed(e)]


def _file_bytes(path: Path) -> int:
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def _hub_strategy(entry: Dict[str, Any]) -> Tuple[Any, List[Path], int]:
    """huggingface_hub's own deletion for a cache row: (strategy, paths, bytes).

    The cache keeps Xet downloads once, in a store shared by every repo
    (``hub/blobs/<xx>/<hash>``), and each repo's blob is a link into it.
    huggingface_hub's DeleteCacheStrategy deletes a store file only when no
    other repo still links to it, and counts what that frees."""
    from huggingface_hub import scan_cache_dir

    repo_id = entry["hf_repo"]
    repo_dir = afm._hf_repo_cache_dir(repo_id)
    if not repo_dir.exists():
        return None, [], 0
    info = scan_cache_dir(repo_dir.parent)
    repo = next((r for r in info.repos if r.repo_id == repo_id and r.repo_type == "model"), None)
    if repo is None:
        return None, [], 0
    if not any(e.get("hf_repo") == repo_id for e in _others(entry)):
        # Only this repo: a mirror of it in the cache carries the same commits,
        # and delete_revisions would take whichever it met first.
        strategy = replace(info, repos=frozenset([repo])).delete_revisions(
            *[rev.commit_hash for rev in repo.revisions])
        return strategy, [repo_dir], strategy.expected_freed_size

    # Another installed row names the repo: only this row's files go.
    if not hasattr(info, "delete_files"):
        raise RuntimeError(
            f"{repo_id} is shared with another installed model, and this huggingface_hub "
            "cannot delete single files from the cache. Update huggingface_hub.")
    own = set(afm.required_hub_files(entry))
    files = [f for rev in repo.revisions for f in rev.files
             if f.file_path.relative_to(rev.snapshot_path).as_posix() in own]
    if not files:
        return None, [], 0
    strategy = info.delete_files(*files)
    return strategy, sorted(f.file_path for f in files), strategy.expected_freed_size


def _local_root(entry: Dict[str, Any]) -> Path:
    cat = afm.load_voice_catalog(entry["required_files_catalog"])
    return afm.REPO_ROOT / cat["local_dir"]


def _local_targets(entry: Dict[str, Any]) -> Tuple[List[Path], int]:
    """Files under data/models Remove deletes for a local-weights row, and their bytes.

    A file another installed row also reads stays. Each file's Hugging Face
    download record (``.cache/huggingface/download/<file>.metadata``) goes with it."""
    local = afm.local_weights_dir(entry)
    cat = afm.load_voice_catalog(entry["required_files_catalog"])
    hf_dir = local / cat.get("hf_subdir", "")
    shared = set()
    for other in _others(entry):
        if other.get("local_weights"):
            other_local = afm.local_weights_dir(other)
            shared.update(os.path.abspath(other_local / f) for f in afm.required_hub_files(other))
    targets: List[Path] = []
    total = 0
    for name in afm.required_hub_files(entry):
        path = local / name
        if os.path.abspath(path) in shared or not (path.exists() or path.is_symlink()):
            continue
        targets.append(path)
        total += _file_bytes(path)
        try:
            rel = path.relative_to(hf_dir).as_posix()
        except ValueError:
            continue
        for suffix in (".metadata", ".lock"):
            record = hf_dir / ".cache" / "huggingface" / "download" / (rel + suffix)
            if record.exists():
                targets.append(record)
    return targets, total


def _environment(entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The row's own Python environment, if it has one and it is on disk."""
    if not entry.get("environment_script"):
        return None
    cat = afm.load_voice_catalog(entry["required_files_catalog"])
    name = cat.get("environment")
    if not name:
        return None
    path = afm.PLUGIN_DIR / name
    if not path.exists():
        return None
    users = []
    for other in _others(entry):
        if other.get("environment_script") and other.get("required_files_catalog"):
            if afm.load_voice_catalog(other["required_files_catalog"]).get("environment") == name:
                users.append(other["name"])
    return {"path": path, "bytes": afm._dir_bytes(path), "shared_with": users}


def _display(path: Path) -> str:
    try:
        return path.relative_to(afm.REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


# ---- busy ---------------------------------------------------------------------

def busy_reason(entry: Dict[str, Any]) -> Optional[str]:
    """Why the model cannot be removed right now, or None."""
    st = afm.download_status()
    if st.get("is_downloading"):
        return (f"An install is running ({st.get('current_id')}). "
                f"Remove {entry['name']} when it has finished.")
    if not afm.plugin_snapshot().get("running"):
        return None

    import requests

    group, model_id = entry.get("group"), entry["id"]
    try:
        jobs = requests.get(f"{AUDIO_FOUNDRY_URL}/jobs", timeout=_PLUGIN_TIMEOUT_S).json()
        status = requests.get(f"{AUDIO_FOUNDRY_URL}/status", timeout=_PLUGIN_TIMEOUT_S).json()
    except Exception as e:  # noqa: BLE001 - any failure means "could not check"
        return (f"Could not ask the Audio Foundry whether {entry['name']} is in use ({e}). "
                "Try again, or stop the Audio Foundry first.")

    for job in jobs.get("jobs") or []:
        if job.get("status") not in ("queued", "running") or job.get("intent") != group:
            continue
        named = (job.get("params") or {}).get("model")
        # A voice job's engine is picked when it runs; a request naming no model
        # runs the default. Either could be this model.
        if group == "voice" or not named or named == model_id:
            return (f"{entry['name']} has a job queued or running in the Audio Foundry. "
                    "Wait for it to finish or cancel it, then remove the model.")
    if jobs.get("inline_active"):
        return ("The Audio Foundry is generating right now. "
                f"Remove {entry['name']} when it has finished.")

    lane = (status.get("backends") or {}).get(group) or {}
    loaded = lane.get("loaded_models")
    if loaded is None:
        # A service that does not say which model it holds: any loaded model
        # in this lane could be this one.
        loaded = [model_id] if lane.get("loaded") else []
    if model_id in loaded:
        return (f"{entry['name']} is loaded in the Audio Foundry. It is unloaded after a few "
                "idle minutes, or when the Audio Foundry stops; remove it then.")
    return None


# ---- the plan and the deletion ------------------------------------------------

def _plan(model_id: str, include_environment: bool) -> Dict[str, Any]:
    entry = afm.get_entry(model_id)
    if entry is None:
        return {"id": model_id, "removable": False, "error": f"unknown model id: {model_id}",
                "status": 404, "_targets": []}
    base = {"id": model_id, "name": entry.get("name") or model_id}
    if entry.get("delegate"):
        try:
            base["name"] = afm._minimax_row()["name"]
        except Exception:  # noqa: BLE001 - the name is only for the message
            pass
        return {**base, "removable": False, "status": 409, "_targets": [],
                "error": f"{base['name']} is installed into ComfyUI; remove it in the video page's model manager."}
    if entry.get("language_pack"):
        return {**base, "removable": False, "status": 409, "_targets": [],
                "error": f"{base['name']} is a Kokoro language pack; Remove does not uninstall packages."}

    dependants = [e["name"] for e in _others(entry) if e.get("requires") == model_id]
    if dependants:
        return {**base, "removable": False, "status": 409, "_targets": [],
                "error": f"{', '.join(dependants)} uses {base['name']}. Remove that first."}

    strategy = None
    if entry.get("local_weights"):
        targets, total = _local_targets(entry)
        root = _local_root(entry)
        listed = [{"path": _display(p), "bytes": _file_bytes(p)} for p in targets]
    else:
        try:
            strategy, cache_paths, total = _hub_strategy(entry)
        except RuntimeError as e:
            return {**base, "removable": False, "status": 409, "_targets": [], "error": str(e)}
        targets, root = [], None
        # What the cache frees is counted per deletion, not per file: a file can
        # share its stored bytes with another.
        listed = [{"path": _display(p), "bytes": 0} for p in cache_paths]

    env = _environment(entry)
    env_info = None
    env_targets: List[Path] = []
    if env is not None:
        offered = not env["shared_with"]
        chosen = bool(include_environment and offered)
        env_info = {"path": _display(env["path"]), "bytes": env["bytes"], "offered": offered,
                    "shared_with": env["shared_with"], "included": chosen}
        if chosen:
            env_targets = [env["path"]]

    if not listed and not env_targets:
        return {**base, "removable": False, "status": 409, "_targets": [], "environment": env_info,
                "error": f"Nothing of {base['name']} is on this machine to remove."}

    return {
        **base,
        "removable": True,
        "status": 200,
        "paths": listed,
        "bytes": total + (env_info["bytes"] if env_targets else 0),
        "environment": env_info,
        "_strategy": strategy,
        "_targets": [(root, p) for p in targets] + [(afm.PLUGIN_DIR, p) for p in env_targets],
    }


def _public(plan: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in plan.items() if not k.startswith("_") and k != "status"}


def removal_plan(model_id: str, include_environment: bool = False) -> Tuple[Dict[str, Any], int]:
    """What Remove would delete. Returns (payload, http_status)."""
    plan = _plan(model_id, include_environment)
    status = plan["status"]
    payload = {"success": status == 200, **_public(plan)}
    if status == 200:
        entry = afm.get_entry(model_id)
        payload["busy"] = busy_reason(entry)
    return payload, status


def _delete(root: Path, path: Path) -> None:
    # Only inside the root the catalog put it in (lexically, so a symlinked
    # models folder keeps working).
    contained(root, os.path.relpath(path, root))
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _prune_empty_dirs(root: Path, paths: List[Path]) -> None:
    """Remove the folders above the deleted paths that are now empty, deepest
    first, up to and including ``root``. Other empty folders are left alone."""
    root_abs = os.path.abspath(root)
    folders = set()
    for p in paths:
        d = os.path.abspath(p.parent)
        while d == root_abs or d.startswith(root_abs + os.sep):
            folders.add(d)
            d = os.path.dirname(d)
    for d in sorted(folders, key=lambda f: f.count(os.sep), reverse=True):
        try:
            os.rmdir(d)
        except OSError:
            pass


def remove_model(model_id: str, include_environment: bool = False) -> Tuple[Dict[str, Any], int]:
    """Delete what removal_plan lists. Returns (payload, http_status)."""
    plan = _plan(model_id, include_environment)
    if plan["status"] != 200:
        return {"success": False, **_public(plan)}, plan["status"]
    entry = afm.get_entry(model_id)
    busy = busy_reason(entry)
    if busy:
        return {"success": False, "error": busy, "busy": busy, **_public(plan)}, 409

    errors = []
    if plan.get("_strategy") is not None:
        try:
            plan["_strategy"].execute()
        except OSError as e:
            logger.warning("Remove %s: the cache deletion failed: %s", model_id, e)
            errors.append(f"Hugging Face cache: {e}")
    for root, path in plan["_targets"]:
        try:
            _delete(root, path)
        except (OSError, PathEscapesRoot) as e:
            logger.warning("Remove %s: could not delete %s: %s", model_id, path, e)
            errors.append(f"{_display(path)}: {e}")
    local_roots = {root for root, _ in plan["_targets"] if root != afm.PLUGIN_DIR}
    for root in local_roots:
        if entry.get("local_weights"):
            _prune_empty_dirs(root, [p for r, p in plan["_targets"] if r == root])

    payload = {
        "success": not errors,
        **_public(plan),
        "installed": _installed(entry),
        "free_bytes": shutil.disk_usage(afm.REPO_ROOT).free,
    }
    if errors:
        payload["error"] = "Some files could not be deleted: " + "; ".join(errors[:5])
        return payload, 500
    logger.info("Removed %s (%d bytes)", model_id, plan["bytes"])
    return payload, 200
