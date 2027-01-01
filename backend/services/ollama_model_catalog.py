"""Chat models for the local Ollama: the curated catalog, install fit, pull and delete.

The catalog is tracked data (``ollama_catalog.json``) written by
``scripts/refresh_ollama_catalog.py``; nothing here fetches a model list from
the internet. The listing also reads the last Check for updates, which
``ollama_update_check`` makes and saves only when a person asks for it.
This module's only network peer is the local Ollama (``OLLAMA_BASE_URL``):
``/api/tags`` and ``/api/version`` to list, ``/api/pull`` behind an explicit
Install, ``/api/delete`` behind a confirmed Delete. A pull is disk and network
work for Ollama, not GPU work, so it books nothing with the GPU orchestrator.

Names typed or pasted by a person are normalised by :func:`normalize_model_ref`
into an Ollama model name rebuilt from validated parts; no text of the input is
passed through to Ollama unchecked.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlsplit

import requests

from backend.utils import network_access as na

logger = logging.getLogger(__name__)

CATALOG_PATH = Path(__file__).with_name("ollama_catalog.json")
GROUPS = ("chat", "vision", "coding", "embedding")

MIB = 1024 * 1024
GIB = 1024 ** 3

# Ollama's name alphabet. Namespace and model are matched case-insensitively
# and stored lower case; a tag keeps its case (Hugging Face quant tags such as
# Q4_K_M are upper case).
_PART = r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}"
# No dots in a namespace, so it can never read as a registry host.
_NS = r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}"
_TAG = r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}"
_HF_PART = r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}"
OLLAMA_NAME = re.compile(rf"^(?:(?P<ns>{_NS})/)?(?P<model>{_PART})(?::(?P<tag>{_TAG}))?$")
HF_NAME = re.compile(rf"^(?:hf\.co|huggingface\.co)/(?P<user>{_HF_PART})/(?P<repo>{_HF_PART})(?::(?P<tag>{_TAG}))?$", re.I)
# Quant in a GGUF file name: "Qwen3-8B-Q4_K_M.gguf" -> Q4_K_M.
_GGUF_QUANT = re.compile(r"[-._]((?:I?Q\d[A-Za-z0-9_]*)|BF16|F16|F32)\.gguf$", re.I)

ALLOWED_HOSTS = {
    "ollama.com": "ollama",
    "www.ollama.com": "ollama",
    "huggingface.co": "hf",
    "www.huggingface.co": "hf",
    "hf.co": "hf",
}

MAX_INPUT_LEN = 300


class ModelRefError(ValueError):
    """The text is not an Ollama model name or a link this dialog accepts."""


def _ollama_name(ns: Optional[str], model: str, tag: Optional[str]) -> str:
    if ".." in model or (ns and ".." in ns) or (tag and ".." in tag):
        raise ModelRefError("A model name cannot contain '..'.")
    base = f"{ns.lower()}/{model.lower()}" if ns and ns.lower() != "library" else model.lower()
    return f"{base}:{tag or 'latest'}"


def _hf_name(user: str, repo: str, tag: Optional[str]) -> str:
    if ".." in user or ".." in repo or (tag and ".." in tag):
        raise ModelRefError("A model name cannot contain '..'.")
    return f"hf.co/{user}/{repo}" + (f":{tag}" if tag else "")


def normalize_model_ref(text: str) -> str:
    """The Ollama model name for a typed name or a pasted link.

    Accepts ``qwen3:8b``, ``user/model:tag``, ``hf.co/user/repo[:quant]``,
    ``ollama run <name>`` / ``ollama pull <name>``, an ollama.com model page
    (``/library/<model>[:tag]``, ``/<user>/<model>[:tag]``, optionally ``/tags``)
    and a huggingface.co repository or GGUF file link. A name with no tag gets
    ``:latest`` (Hugging Face names keep no tag, so Ollama picks its default
    quant). Raises :class:`ModelRefError` for anything else.
    """
    raw = (text or "").strip()
    if not raw:
        raise ModelRefError("Enter a model name or link.")
    if len(raw) > MAX_INPUT_LEN or any(ch.isspace() and ch != " " for ch in raw) or "\x00" in raw:
        raise ModelRefError("That is not a model name or link.")
    command = re.match(r"^ollama\s+(?:run|pull)\s+(\S+)$", raw, re.I)
    if command:
        raw = command.group(1)
    if " " in raw:
        raise ModelRefError("A model name has no spaces.")

    if "://" in raw:
        return _from_url(raw)

    hf = HF_NAME.match(raw)
    if hf:
        return _hf_name(hf.group("user"), hf.group("repo"), hf.group("tag"))
    if raw.lower().startswith(("hf.co/", "huggingface.co/")):
        raise ModelRefError("A Hugging Face name is hf.co/<user>/<repo>, with an optional :<quant>.")
    # A bare host name ("ollama.com/library/x") is a link without its scheme.
    host = raw.split("/", 1)[0].lower()
    if host in ALLOWED_HOSTS and "/" in raw:
        return _from_url("https://" + raw)
    named = OLLAMA_NAME.match(raw)
    if named:
        return _ollama_name(named.group("ns"), named.group("model"), named.group("tag"))
    raise ModelRefError("That is not a model name Ollama accepts.")


def _from_url(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise ModelRefError("That link cannot be read.") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise ModelRefError("Only https links to ollama.com or huggingface.co are accepted.")
    if parts.username or parts.password or parts.port:
        raise ModelRefError("Only https links to ollama.com or huggingface.co are accepted.")
    kind = ALLOWED_HOSTS.get((parts.hostname or "").lower())
    if not kind:
        raise ModelRefError("Only links to ollama.com or huggingface.co are accepted.")
    segments = [unquote(s) for s in parts.path.split("/") if s]

    if kind == "ollama":
        if segments and segments[-1] == "tags":
            segments = segments[:-1]
        if len(segments) != 2:
            raise ModelRefError("An ollama.com link names one model: ollama.com/library/<model> or ollama.com/<user>/<model>.")
        ns, model_tag = segments
        named = OLLAMA_NAME.match(model_tag)
        if not named or named.group("ns") or not re.fullmatch(_NS, ns):
            raise ModelRefError("That ollama.com link does not name a model.")
        return _ollama_name(ns, named.group("model"), named.group("tag"))

    # huggingface.co/<user>/<repo>[/tree|blob|resolve/<rev>/<file>]
    if len(segments) < 2:
        raise ModelRefError("A Hugging Face link names a repository: huggingface.co/<user>/<repo>.")
    user, repo = segments[0], segments[1]
    if user in ("datasets", "spaces", "models", "docs", "api"):
        raise ModelRefError("That Hugging Face link is not a model repository.")
    if not re.fullmatch(_HF_PART, user) or not re.fullmatch(_HF_PART, repo):
        raise ModelRefError("That Hugging Face link does not name a repository.")
    tag = None
    if len(segments) > 2:
        if segments[2] not in ("tree", "blob", "resolve"):
            raise ModelRefError("That Hugging Face link does not name a repository.")
        quant = _GGUF_QUANT.search(segments[-1]) if segments[-1].lower().endswith(".gguf") else None
        if segments[-1].lower().endswith(".gguf") and not quant:
            raise ModelRefError("That GGUF file name does not say its quant; use hf.co/<user>/<repo>:<quant>.")
        tag = quant.group(1) if quant else None
    return _hf_name(user, repo, tag)


# --- catalog ---------------------------------------------------------------

_catalog_cache: Dict[str, Any] = {"mtime": None, "data": None}


def load_catalog() -> Dict[str, Any]:
    """The tracked catalog, reread when the file changes."""
    try:
        mtime = CATALOG_PATH.stat().st_mtime
    except OSError:
        return {"refreshed_at": None, "models": []}
    if _catalog_cache["mtime"] != mtime:
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        models = [m for m in data.get("models") or [] if m.get("group") in GROUPS and m.get("name")]
        _catalog_cache.update(mtime=mtime, data={"refreshed_at": data.get("refreshed_at"), "models": models})
    return _catalog_cache["data"]


def catalog_entry(name: str) -> Optional[Dict[str, Any]]:
    """The catalog entry ``name`` is (a name without a tag reads as ``:latest``)."""
    from backend.utils.ollama_resource_manager import _full_model_name

    full = _full_model_name(name)
    if not full:
        return None
    return next((m for m in load_catalog()["models"] if _full_model_name(m["name"]) == full), None)


def license_entry(name: str) -> Dict[str, Any]:
    """``name`` as a model-table entry for backend/services/model_license.py.

    A catalog model's license is its ``license`` name (or the name in
    ``license_terms`` when the tag ships no license text) with the curated
    ``license_terms`` (commercial, url, condition) beside it; without the
    terms nobody has read the license, and it is "unknown". So is any name
    outside the catalog: a typed name or a pasted link carries no license.
    """
    entry = catalog_entry(name)
    if not entry:
        return {"name": name, "license": None}
    terms = entry.get("license_terms") or {}
    return {
        "name": name,
        "license": {
            "name": terms.get("name") or entry.get("license"),
            "url": terms.get("url"),
            "commercial": terms.get("commercial") or "unknown",
            "condition": terms.get("condition"),
        },
    }


def license_entries():
    """``(entry, name)`` for every catalog model and every other model the
    local Ollama has installed, as the gates hand them to model_license. A
    name that is neither is not a model this install knows."""
    names = [m["name"] for m in load_catalog()["models"]]
    try:
        names += [str(t.get("name")) for t in read_ollama()["tags"] if t.get("name")]
    except Exception as e:  # noqa: BLE001 - a stopped Ollama lists nothing
        logger.debug("installed Ollama models not listed: %s", e)
    seen = set()
    for name in names:
        if name not in seen:
            seen.add(name)
            yield license_entry(name), name


def commercial_block_reason(name: str) -> Optional[str]:
    """Why Commercial-safe models refuses ``name``; None when it may be pulled and used."""
    from backend.services import model_license

    return model_license.commercial_block_reason(license_entry(name), name)


# --- local Ollama ----------------------------------------------------------

def ollama_base_url() -> str:
    from backend.utils.ollama_resource_manager import get_ollama_base_url
    return get_ollama_base_url().rstrip("/")


def read_ollama() -> Dict[str, Any]:
    """{online, version, tags} from the local Ollama; tags is [] when offline."""
    base = ollama_base_url()
    try:
        resp = requests.get(f"{base}/api/tags", timeout=5)
        resp.raise_for_status()
        tags = list(resp.json().get("models") or [])
    except Exception as exc:  # noqa: BLE001 - offline is a state, not an error
        logger.info("Ollama not reachable for the model list: %s", exc)
        return {"online": False, "version": None, "tags": []}
    version = None
    try:
        vresp = requests.get(f"{base}/api/version", timeout=3)
        if vresp.ok:
            version = vresp.json().get("version")
    except Exception:  # noqa: BLE001
        pass
    return {"online": True, "version": version, "tags": tags}


def version_tuple(value: Optional[str]) -> Optional[Tuple[int, ...]]:
    m = re.match(r"^\s*v?(\d+)\.(\d+)(?:\.(\d+))?", value or "")
    if not m:
        return None
    return tuple(int(x or 0) for x in m.groups())


def needs_newer_ollama(requires: Optional[str], have: Optional[str]) -> bool:
    need, got = version_tuple(requires), version_tuple(have)
    return bool(need and got and got < need)


# --- fit -------------------------------------------------------------------

def machine_info() -> Dict[str, Any]:
    """RAM and VRAM this machine has, for the fit chips."""
    from backend.services.system_load_gate import (
        app_memory_gb, effective_ram_hard_min_gb, running_under_wsl, total_ram_gb,
    )
    from backend.utils.ollama_resource_manager import GPU_RESERVE_MB
    total_ram = total_ram_gb()
    try:
        from backend.services.gpu_resource_coordinator import get_available_vram
        total_vram_mb = int((get_available_vram() or {}).get("total_mb") or 0)
    except Exception:  # noqa: BLE001
        total_vram_mb = 0
    return {
        "total_ram_gb": round(total_ram, 1) if total_ram is not None else None,
        "ram_floor_gb": round(effective_ram_hard_min_gb(total_ram), 1),
        "total_vram_mb": total_vram_mb,
        "gpu_reserve_mb": GPU_RESERVE_MB if total_vram_mb else 0,
        "wsl": running_under_wsl(),
        "app_memory_gb": app_memory_gb(),
    }


def memory_need_mb(size_bytes: int, params_b: Optional[float], family: str) -> int:
    """Memory a model takes loaded at the smallest window chat runs it at.

    The weights are the whole download (vision and audio towers included);
    the rest is ollama_resource_manager's per-family overhead at MIN_NUM_CTX,
    the same sizing the chat engine fits its context window with. Families it
    has not measured take its deliberately high fallback, so the figure errs
    towards a warning, never towards an out-of-memory load.
    """
    from backend.utils.ollama_resource_manager import (
        MIN_NUM_CTX, _estimate_total_overhead_mb, overhead_profile,
    )
    profile = overhead_profile(family or "", {"architecture": family or ""})
    params = int((params_b or 0) * 1e9)
    overhead = _estimate_total_overhead_mb(params, MIN_NUM_CTX, profile)
    return int(round(size_bytes / MIB + overhead))


def fit_for(need_mb: int, machine: Dict[str, Any]) -> Dict[str, Any]:
    """Where a model needing ``need_mb`` runs here.

    ``gpu``: wholly on the card. ``split``: part on the card, the rest in RAM
    (slower). ``cpu``: no card, in RAM. ``too_big``: card and RAM together
    cannot hold it with the RAM floor kept free.
    """
    from backend.services.system_load_gate import ram_fits_machine
    total_vram = int(machine.get("total_vram_mb") or 0)
    usable_vram = max(total_vram - int(machine.get("gpu_reserve_mb") or 0), 0)
    if total_vram and need_mb <= usable_vram:
        return {"fit": "gpu", "fits_vram": True, "fits_ram": True, "ram_need_gb": 0.0}
    ram_need_gb = round(max(need_mb - usable_vram, 0) / 1024, 1)
    fits_ram = ram_fits_machine(ram_need_gb, machine.get("total_ram_gb")) is not False
    if not fits_ram:
        fit = "too_big"
    else:
        fit = "split" if total_vram else "cpu"
    return {
        "fit": fit,
        "fits_vram": False if total_vram else None,
        "fits_ram": fits_ram,
        "ram_need_gb": ram_need_gb,
    }


# --- rows ------------------------------------------------------------------

class InUseUnknownError(RuntimeError):
    """Which models Guaardvark runs now could not be read."""


def _models_in_use(strict: bool = False) -> Dict[str, str]:
    """{model name: 'chat' | 'embedding'} for the models Guaardvark runs now.

    Chat counts both the saved choice and the model chat resolves to, which
    differs when the saved one is not installed or cannot chat. ``strict``
    raises :class:`InUseUnknownError` when either cannot be read, instead of
    leaving that model out.
    """
    used: Dict[str, str] = {}
    try:
        from backend import config
        for chat in (config._read_saved_model_name(), config.get_default_llm()):
            if chat:
                used[str(chat)] = "chat"
    except Exception as exc:  # noqa: BLE001
        if strict:
            raise InUseUnknownError(f"the chat model could not be read: {exc}") from exc
    try:
        from backend.config import get_active_embedding_model
        embed = get_active_embedding_model()
        if embed:
            used[str(embed)] = "embedding"
    except Exception as exc:  # noqa: BLE001
        if strict:
            raise InUseUnknownError(f"the embedding model could not be read: {exc}") from exc
    return used


def _in_use_role(name: str, used: Dict[str, str], tags: list) -> Optional[str]:
    from backend.utils.ollama_resource_manager import installed_name_for
    for model, role in used.items():
        if installed_name_for(model, tags) == name:
            return role
    return None


def _pulled_on(name: str, tags: list) -> Optional[str]:
    """The date (YYYY-MM-DD) Ollama last wrote ``name``'s manifest, from
    /api/tags ``modified_at``; the latest when it lists the name twice."""
    days = [str(tag.get("modified_at") or "")[:10] for tag in tags if tag.get("name") == name]
    days = [d for d in days if re.match(r"^\d{4}-\d{2}-\d{2}$", d)]
    return max(days) if days else None


def _pulled_at(name: str, tags: list) -> Optional[_dt.datetime]:
    """When Ollama last wrote ``name``'s manifest (/api/tags ``modified_at``)."""
    times = [_when(tag.get("modified_at")) for tag in tags if tag.get("name") == name]
    times = [t for t in times if t is not None]
    return max(times) if times else None


def _when(value: Any) -> Optional[_dt.datetime]:
    """An ISO timestamp as an aware datetime; Ollama writes nanoseconds, which
    are cut to microseconds. None when it cannot be read or has no zone."""
    text = re.sub(r"(\.\d{6})\d+", r"\1", str(value or "").strip()).replace("Z", "+00:00")
    try:
        when = _dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    return when if when.tzinfo else None


def update_available(installed: Optional[str], catalog_digest: str, refreshed_at: Optional[str],
                     tags: list, latest_digest: Optional[str] = None,
                     checked_at: Optional[str] = None) -> bool:
    """Whether a newer build than the installed one is known.

    With ``latest_digest`` (what Check for updates last read from the
    registry, at ``checked_at``) the installed build is compared with that;
    a build written after the check is the registry's build then or a later
    one, so it is not offered again. Without it, the catalog's digest is what
    the registry served when the catalog was refreshed. A build pulled on or
    after that day is the registry's build of that day or a later one, so a
    different digest does not make it older; without this, a tag republished
    after the refresh would offer Update forever, and pressing it would change
    nothing.
    """
    from backend.utils.ollama_resource_manager import _short_digest, model_digests
    if latest_digest is not None:
        latest = _short_digest(latest_digest)
        if not installed or not latest or latest in model_digests(installed, tags):
            return False
        pulled, checked = _pulled_at(installed, tags), _when(checked_at)
        return not (pulled and checked and pulled > checked)
    if not installed or not catalog_digest or catalog_digest in model_digests(installed, tags):
        return False
    pulled = _pulled_on(installed, tags)
    refreshed = str(refreshed_at or "")[:10]
    if pulled and refreshed and pulled >= refreshed:
        return False
    return True


def _saved_check(refreshed_at: Optional[str]) -> Tuple[Optional[str], Dict[str, Dict[str, Any]]]:
    """(checked_at, {name: saved row}) from the last Check for updates; empty
    when there is none or the shipped catalog is newer than it."""
    try:
        from backend.services import ollama_update_check
        saved = ollama_update_check.load_saved()
    except Exception as exc:  # noqa: BLE001 - the list works without a saved check
        logger.warning("The saved Ollama update check could not be read: %s", exc)
        saved = None
    if not saved:
        return None, {}
    checked_at = saved["checked_at"]
    if str(refreshed_at or "")[:10] > checked_at[:10]:
        return None, {}
    return checked_at, {m["name"]: m for m in saved["models"]}


def build_listing(in_use: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Catalog rows with install state and fit, the installed models outside
    the catalog, this machine's memory and the local Ollama's state."""
    from backend.services import model_license
    from backend.utils.ollama_resource_manager import installed_name_for, is_llamacpp_alias
    catalog = load_catalog()
    ollama = read_ollama()
    tags = ollama["tags"]
    machine = machine_info()
    used = _models_in_use() if in_use is None else in_use
    checked_at, checked = _saved_check(catalog["refreshed_at"])

    def has_update(name: str, installed: Optional[str], digest: str) -> bool:
        row = checked.get(name, {})
        latest = row.get("latest_digest")
        # A row carried over from an earlier check keeps that check's time.
        when = row.get("checked_at") if isinstance(row.get("checked_at"), str) else checked_at
        return update_available(installed, digest, catalog["refreshed_at"], tags,
                                latest if isinstance(latest, str) else None, when)

    on_disk = {str(tag.get("name") or ""): int(tag.get("size") or 0) for tag in tags}
    rows: List[Dict[str, Any]] = []
    catalog_installed = set()
    for entry in catalog["models"]:
        name = entry["name"]
        installed = installed_name_for(name, tags) if ollama["online"] else None
        if installed:
            catalog_installed.add(installed)
        need = memory_need_mb(int(entry.get("size_bytes") or 0), entry.get("params_b"), entry.get("family") or "")
        digest = str(entry.get("digest") or "").replace("sha256:", "")[:12]
        rows.append({
            **{k: entry.get(k) for k in (
                "name", "group", "good_at", "parameter_size", "quantization", "context_length",
                "capabilities", "inputs", "license", "requires_ollama", "family",
            )},
            "size_gb": round(int(entry.get("size_bytes") or 0) / 1e9, 1),
            # Decimal GB like size_gb, so the two figures compare directly.
            "need_gb": round(need * MIB / 1e9, 1),
            **fit_for(need, machine),
            "installed": bool(installed),
            "installed_name": installed,
            "installed_bytes": on_disk.get(installed, 0),
            "update_available": has_update(name, installed, digest),
            "needs_newer_ollama": needs_newer_ollama(entry.get("requires_ollama"), ollama["version"]),
            "in_use": _in_use_role(installed, used, tags) if installed else None,
            "catalog": True,
            **model_license.license_fields(license_entry(name), name),
        })

    others: List[Dict[str, Any]] = []
    # Ollama 0.40 lists one pulled tag under two manifests with the same name.
    seen = set(catalog_installed)
    for tag in tags:
        name = str(tag.get("name") or "")
        if not name or name in seen or is_llamacpp_alias(name):
            continue
        seen.add(name)
        details = tag.get("details") or {}
        others.append({
            "name": name,
            "group": "embedding" if "embed" in name.lower() or "bert" in str(details.get("family", "")) else "chat",
            "parameter_size": details.get("parameter_size") or "",
            "quantization": details.get("quantization_level") or "",
            "family": details.get("family") or "",
            "size_gb": round(int(tag.get("size") or 0) / 1e9, 1),
            "installed": True,
            "installed_name": name,
            "installed_bytes": on_disk[name],
            "update_available": has_update(name, name, ""),
            "in_use": _in_use_role(name, used, tags),
            "catalog": False,
            **model_license.license_fields(license_entry(name), name),
        })
    others.sort(key=lambda r: r["name"])

    return {
        "models": rows,
        "installed_other": others,
        "machine": machine,
        "ollama": {"online": ollama["online"], "version": ollama["version"]},
        # The later of the shipped catalog's date and the last check, as a date.
        "catalog_refreshed_at": max(filter(None, (str(catalog["refreshed_at"] or "")[:10],
                                                  (checked_at or "")[:10])), default=None),
    }


# --- pull ------------------------------------------------------------------

_IDLE = {
    "is_downloading": False,
    "current_model": None,
    "progress": 0,
    "status": "idle",
    "speed_mbps": 0,
    "downloaded_gb": 0.0,
    "total_gb": 0.0,
    "error": None,
    "updated_at": 0,
}

_state_lock = threading.Lock()
_state: Dict[str, Any] = dict(_IDLE)
_worker: Optional[threading.Thread] = None

# Ollama sends a progress line every few hundred ms while a layer downloads; a
# read that waits longer than this means the pull is stuck.
PULL_READ_TIMEOUT_S = 600
PULL_CONNECT_TIMEOUT_S = 10


class PullBusyError(RuntimeError):
    """A pull is already running."""


def pull_status() -> Dict[str, Any]:
    with _state_lock:
        return dict(_state)


def reset_pull_state() -> None:
    """For tests: forget the last pull."""
    global _worker
    with _state_lock:
        _state.clear()
        _state.update(_IDLE)
    _worker = None


def _set(**fields: Any) -> None:
    with _state_lock:
        _state.update(fields, updated_at=time.time())


def pull_registry(name: str) -> str:
    """The registry Ollama downloads ``name`` from: the host a name such as
    ``hf.co/org/repo`` starts with, else Ollama's own registry."""
    first, sep, _ = name.partition("/")
    if sep and ("." in first or ":" in first or first == "localhost"):
        return first
    return "registry.ollama.ai"


def start_pull(name: str, size_hint_gb: float = 0.0) -> Dict[str, Any]:
    """Start pulling an already-normalised name in the background.

    The download is the Ollama daemon's own, which the process guard cannot
    see, so Network Access is asked here (NetworkAccessBlocked)."""
    global _worker
    na.require(pull_registry(name), "model-install")
    with _state_lock:
        if _state.get("is_downloading"):
            raise PullBusyError(_state.get("current_model") or "")
        _state.clear()
        _state.update(_IDLE, is_downloading=True, current_model=name, status="starting",
                      total_gb=size_hint_gb, updated_at=time.time())
    _worker = threading.Thread(target=_run_pull, args=(name,), name="ollama-pull", daemon=True)
    _worker.start()
    return pull_status()


def _run_pull(name: str) -> None:
    layers: Dict[str, Tuple[int, int]] = {}
    window: List[Tuple[float, int]] = []
    last_status = ""
    try:
        with requests.post(
            f"{ollama_base_url()}/api/pull",
            json={"model": name, "stream": True},
            stream=True,
            timeout=(PULL_CONNECT_TIMEOUT_S, PULL_READ_TIMEOUT_S),
        ) as resp:
            if resp.status_code >= 400:
                raise RuntimeError(_ollama_error(resp) or f"Ollama answered {resp.status_code}")
            for line in resp.iter_lines():
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("error"):
                    raise RuntimeError(str(msg["error"]))
                last_status = str(msg.get("status") or last_status)
                digest = msg.get("digest")
                if digest and msg.get("total"):
                    layers[digest] = (int(msg.get("completed") or 0), int(msg["total"]))
                done = sum(c for c, _ in layers.values())
                total = sum(t for _, t in layers.values())
                now = time.time()
                window.append((now, done))
                window[:] = [(t, d) for t, d in window if now - t <= 5.0]
                span = window[-1][0] - window[0][0]
                speed = (window[-1][1] - window[0][1]) / span / MIB if span > 0.5 else 0.0
                if digest:
                    phase = "downloading"
                elif not layers:
                    phase = "starting"
                else:
                    phase = "verifying" if "verif" in last_status else "installing"
                _set(
                    status=phase,
                    progress=int(done * 100 / total) if total else 0,
                    downloaded_gb=round(done / GIB, 2),
                    total_gb=round(total / GIB, 2) if total else pull_status()["total_gb"],
                    speed_mbps=round(speed, 1),
                )
        if last_status != "success":
            raise RuntimeError("Ollama ended the pull without finishing it.")
        _forget_cached(name)
        _set(is_downloading=False, status="completed", progress=100, speed_mbps=0)
        logger.info("Pulled Ollama model %s", name)
    except Exception as exc:  # noqa: BLE001 - every failure ends the run with its reason
        logger.warning("Ollama pull of %s failed: %s", name, exc)
        _set(is_downloading=False, status="failed", error=_friendly_error(exc), speed_mbps=0)


def _ollama_error(resp: requests.Response) -> Optional[str]:
    try:
        return str(resp.json().get("error") or "") or None
    except Exception:  # noqa: BLE001
        return (resp.text or "").strip()[:300] or None


def _friendly_error(exc: Exception) -> str:
    if isinstance(exc, requests.exceptions.ConnectionError):
        return "Ollama is not running. Start it on the Plugins page, then try again."
    if isinstance(exc, requests.exceptions.Timeout):
        return "The download stalled; Install again resumes it."
    text = str(exc) or exc.__class__.__name__
    lowered = text.lower()
    # Ollama prefixes every manifest-stage failure (network, auth, version)
    # with "pull model manifest", so only these say the name was not found.
    if "newer version of ollama" in lowered or re.search(r"\b412\b", text):
        return f"This model needs a newer Ollama than this machine has: {text}"[:400]
    if "file does not exist" in lowered or "manifest unknown" in lowered:
        return f"No model by that name was found: {text}"[:400]
    return text[:300]


def _forget_cached(name: str) -> None:
    """Drop cached model lists and descriptions so pickers see the change now."""
    try:
        from backend.api import model_api
        model_api._model_list_cache["timestamp"] = 0
    except Exception:  # noqa: BLE001
        pass
    try:
        from backend.utils import ollama_resource_manager as orm
        for key in {name, name.lower(), orm._full_model_name(name)}:
            orm._model_info_cache.pop(key, None)
            orm._unreachable_at.pop(key, None)
    except Exception:  # noqa: BLE001
        pass


# --- delete ----------------------------------------------------------------

class ModelInUseError(RuntimeError):
    """The model is the active chat or embedding model."""

    def __init__(self, role: str):
        super().__init__(role)
        self.role = role


class ModelNotInstalledError(LookupError):
    pass


def delete_model(name: str, in_use: Optional[Dict[str, str]] = None) -> str:
    """Delete an installed model by the exact name /api/tags lists; returns it.

    The name is not normalised: a listed name such as
    ``huggingface.co/user/repo:Q4`` or ``registry.example.com/ns/m:tag`` is
    deleted as listed, and anything not listed is refused. Raises
    :class:`InUseUnknownError` when the models in use cannot be read.
    """
    ollama = read_ollama()
    if not ollama["online"]:
        raise ConnectionError("Ollama is not running.")
    tags = ollama["tags"]
    listed = name if any(str(tag.get("name") or "") == name for tag in tags if name) else None
    if not listed:
        raise ModelNotInstalledError(name)
    role = _in_use_role(listed, _models_in_use(strict=True) if in_use is None else in_use, tags)
    if role:
        raise ModelInUseError(role)
    with _state_lock:
        if _state.get("is_downloading") and _state.get("current_model") == listed:
            raise PullBusyError(listed)
    resp = requests.delete(f"{ollama_base_url()}/api/delete", json={"model": listed}, timeout=30)
    if resp.status_code == 404:
        raise ModelNotInstalledError(listed)
    if resp.status_code >= 400:
        raise RuntimeError(_ollama_error(resp) or f"Ollama answered {resp.status_code}")
    _forget_cached(listed)
    logger.info("Deleted Ollama model %s", listed)
    return listed
