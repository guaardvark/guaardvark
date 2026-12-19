"""Check for updates: the chat models against Ollama's library, on request only.

Runs when a person presses Check for updates in Manage Chat Models, never on a
timer or at startup. Each catalog pick and each model the local Ollama has
from registry.ollama.ai is looked up by its manifest, the request a pull
starts with, after Network Access allows it ("model-lookup"). The digest is
the one scripts/refresh_ollama_catalog.py writes and a local ``/api/tags``
reports: sha256 of the manifest as the registry sends it.

The answer is saved to ``<STORAGE_DIR>/ollama_update_check.json`` (the user's
data, not the tracked catalog); ollama_model_catalog.build_listing reads it.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import logging
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from backend.services import ollama_model_catalog as omc
from backend.utils import network_access as na

logger = logging.getLogger(__name__)

SAVE_NAME = "ollama_update_check.json"
PURPOSE = "model-lookup"
REGISTRY_HOST = "registry.ollama.ai"
MANIFEST_ACCEPT = "application/vnd.docker.distribution.manifest.v2+json"
USER_AGENT = "guaardvark-update-check"
MAX_PARALLEL = 6
TIMEOUT_S = 10


def saved_path() -> Path:
    from backend import config
    return Path(config.STORAGE_DIR) / SAVE_NAME


def manifest_url(name: str) -> Optional[str]:
    """The registry.ollama.ai manifest URL for ``name``, or None when the
    name is not one Ollama pulls from its own registry (hf.co/..., another
    host) or is not a valid Ollama name."""
    if omc.pull_registry(name) != REGISTRY_HOST:
        return None
    named = omc.OLLAMA_NAME.match((name or "").strip())
    if not named:
        return None
    ns = (named.group("ns") or "library").lower()
    return f"https://{REGISTRY_HOST}/v2/{ns}/{named.group('model').lower()}/manifests/{named.group('tag') or 'latest'}"


def _tag_of(name: str) -> str:
    named = omc.OLLAMA_NAME.match((name or "").strip())
    return (named.group("tag") if named else None) or "latest"


def _with_prefix(digest: Optional[str]) -> Optional[str]:
    value = str(digest or "").strip().lower()
    if not value:
        return None
    return value if value.startswith("sha256:") else f"sha256:{value}"


def fetch_manifest(url: str) -> Dict[str, Any]:
    """{digest, size_bytes} of one manifest. Raises on any failure."""
    resp = requests.get(url, headers={"Accept": MANIFEST_ACCEPT, "User-Agent": USER_AGENT},
                        timeout=(TIMEOUT_S, TIMEOUT_S))
    if resp.status_code == 404:
        raise LookupError("The Ollama library has no model by this name.")
    if resp.status_code >= 400:
        raise RuntimeError(f"The Ollama library answered {resp.status_code}.")
    raw = resp.content
    manifest = json.loads(raw)
    layers = manifest.get("layers") or []
    config_ref = manifest.get("config") or {}
    return {
        "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "size_bytes": sum(int(layer.get("size") or 0) for layer in layers) + int(config_ref.get("size") or 0),
    }


def _reason(exc: BaseException) -> str:
    blocked = na.blocked_from(exc)
    if blocked is not None:
        return blocked.message
    if isinstance(exc, requests.exceptions.Timeout):
        return f"No answer within {TIMEOUT_S} seconds."
    if isinstance(exc, requests.exceptions.ConnectionError):
        return f"Could not connect to {REGISTRY_HOST}."
    if isinstance(exc, ValueError) and not isinstance(exc, LookupError):
        return "The Ollama library sent an answer that could not be read."
    return (str(exc) or exc.__class__.__name__)[:200]


def _targets(catalog: Dict[str, Any], tags: list, online: bool) -> tuple:
    """([{name, tag, catalog_digest, installed}], [names not on registry.ollama.ai])."""
    from backend.utils.ollama_resource_manager import installed_name_for, is_llamacpp_alias
    targets: List[Dict[str, Any]] = []
    skipped: List[str] = []
    covered = set()
    for entry in catalog.get("models") or []:
        name = entry["name"]
        installed = installed_name_for(name, tags) if online else None
        if installed:
            covered.add(installed)
        targets.append({"name": name, "catalog_digest": _with_prefix(entry.get("digest")), "installed": installed})
    for tag in tags:
        name = str(tag.get("name") or "")
        if not name or name in covered or is_llamacpp_alias(name):
            continue
        covered.add(name)
        if manifest_url(name) is None:
            skipped.append(name)
            continue
        targets.append({"name": name, "catalog_digest": None, "installed": name})
    return targets, skipped


def _check_one(target: Dict[str, Any], tags: list) -> Dict[str, Any]:
    from backend.utils.ollama_resource_manager import _short_digest, model_digests
    url = manifest_url(target["name"])
    if url is None:
        raise LookupError("This name cannot be looked up in the Ollama library.")
    na.require(url, PURPOSE)
    latest = fetch_manifest(url)
    installed = target["installed"]
    have = model_digests(installed, tags) if installed else frozenset()
    short = _short_digest(latest["digest"])
    installed_digest = None
    if installed:
        listed = [str(t.get("digest") or "") for t in tags if t.get("name") == installed and t.get("digest")]
        match = [d for d in listed if _short_digest(d) == short]
        installed_digest = _with_prefix((match or sorted(listed) or [None])[0])
    return {
        "name": target["name"],
        "tag": _tag_of(target["name"]),
        "catalog_digest": target["catalog_digest"],
        "latest_digest": latest["digest"],
        "installed_digest": installed_digest,
        "update_available": bool(installed and short and short not in have),
        "size_bytes": latest["size_bytes"],
    }


def check_updates() -> Dict[str, Any]:
    """Look up every pick and every installed registry.ollama.ai model.

    Raises NetworkAccessBlocked before anything is sent when Network Access
    does not reach the registry. A model whose lookup fails goes in
    ``errors`` and the rest are still checked. The result is saved when at
    least one model answered, with the earlier rows of the failed ones
    (each keeps its own ``checked_at``); when none did, nothing is saved.
    """
    na.require(REGISTRY_HOST, PURPOSE)
    catalog = omc.load_catalog()
    ollama = omc.read_ollama()
    tags = ollama["tags"]
    targets, skipped = _targets(catalog, tags, ollama["online"])

    def run(target):
        try:
            return target, _check_one(target, tags), None
        except Exception as exc:  # noqa: BLE001 - one model's failure is reported, not raised
            logger.info("Update check for %s failed: %s", target["name"], exc)
            return target, None, _reason(exc)

    models: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL, thread_name_prefix="ollama-update-check") as pool:
        for target, row, reason in pool.map(run, targets):
            if row is not None:
                models.append(row)
            else:
                errors.append({"name": target["name"], "error": reason})

    result = {
        "checked_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "models": models,
        "errors": errors,
        "skipped": skipped,
        # Local Ollama was off: only the picks were compared, no installed model was.
        "installed_unreadable": not ollama["online"],
    }
    # Nothing answered: keep the last good check and its date.
    if not models:
        return result
    _carry_forward(result)
    _save(result)
    return result


def _carry_forward(result: Dict[str, Any]) -> None:
    """Keep the last good row of each model that failed this time, with the
    time it was checked, so an update found earlier is still offered."""
    failed = {e["name"] for e in result["errors"]}
    previous = load_saved()
    if not failed or not previous:
        return
    for row in previous["models"]:
        if row["name"] in failed:
            result["models"].append({**row, "checked_at": row.get("checked_at") or previous["checked_at"]})


def _save(result: Dict[str, Any]) -> None:
    path = saved_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".ollama_update_check.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_saved() -> Optional[Dict[str, Any]]:
    """The last saved check, or None when there is none or it cannot be read."""
    try:
        data = json.loads(saved_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception as exc:  # noqa: BLE001 - a damaged file is the same as no check
        logger.warning("Ignoring the saved Ollama update check: %s", exc)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("checked_at"), str) \
            or not isinstance(data.get("models"), list):
        logger.warning("Ignoring the saved Ollama update check: unexpected shape")
        return None
    data["models"] = [m for m in data["models"] if isinstance(m, dict) and isinstance(m.get("name"), str)]
    return data
