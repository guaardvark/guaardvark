"""Keep ready, for Settings → Models → Chat: the active chat model stays loaded
with no idle timeout, steps aside for image, video, music and training work, and is
loaded again once that work has released the card.

The switch is ``GUAARDVARK_CHAT_KEEP_READY`` in ``.env`` and in this process's
environment, like network access, so it is per machine and applies at once.

How the pieces fit:
- Chat requests ask Ollama to keep the model with ``keep_alive: -1``
  (``config.get_chat_keep_alive``), and the GPU orchestrator's idle eviction
  skips its slot. Exclusive work still evicts it.
- ``keep_ready_pass`` runs in the orchestrator's background loop (every 30 s,
  backend process only). When the model is not loaded and no GPU work is
  running, it loads it; when another caller left it with a finite keep_alive,
  it pins it again. It also loads the speech-to-text model voice chat uses.
- A load waits for free graphics memory instead of pushing a render out: Ollama
  would otherwise split the model onto the CPU or the render would run out of
  memory.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import requests

from backend import profiles as P

logger = logging.getLogger(__name__)

KEEP_READY_ENV = "GUAARDVARK_CHAT_KEEP_READY"

# Free graphics memory asked for beyond the model's file size before loading.
# Measured 2026-10-09 on a GTX 1080: qwen3.5:4b (3170 MB file) took 3754 MB of
# the card at a 4k context, about 600 MB over the file; 1024 leaves room for
# the longer contexts chat requests ask for.
LOAD_HEADROOM_MB = 1024
# Longest a load is waited for; a marker older than this is a load that died.
LOAD_TIMEOUT_S = 300
# A model Ollama will drop within this long counts as not pinned.
PIN_HORIZON = timedelta(days=1)
# Speech-to-text model voice chat starts with (voice_api's default).
WHISPER_MODEL = "tiny.en"

_lock = threading.Lock()
# The orchestrator's loop and the Settings route both run passes.
_pass_lock = threading.Lock()
_load_thread: Optional[threading.Thread] = None
_opening_thread: Optional[threading.Thread] = None
_status = {"state": "off", "detail": None, "model": None, "since": time.time()}


class KeepReadyRefused(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def keep_ready_on() -> bool:
    return os.environ.get(KEEP_READY_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def set_keep_ready(enabled: bool, root: Optional[Path] = None) -> bool:
    """Persist the switch to .env and apply it in this process."""
    if not P.env_file_writable(root):
        raise KeepReadyRefused("Guaardvark cannot write its .env file, so Keep ready cannot be changed from here.")
    P.set_env_value(KEEP_READY_ENV, "1" if enabled else None, root)
    if enabled:
        os.environ[KEEP_READY_ENV] = "1"
    else:
        os.environ.pop(KEEP_READY_ENV, None)
        _set_status("off")
    return enabled


def status() -> dict:
    """What Keep ready is doing now, for Settings. "ready" is checked against
    Ollama on every read, since the last pass may be up to 30 s old."""
    with _lock:
        out = dict(_status)
    out["enabled"] = keep_ready_on()
    if not out["enabled"]:
        out.update(state="off", detail=None)
    elif out["state"] == "ready" and out.get("model"):
        try:
            if _loaded_entry(out["model"]) is None:
                out.update(state="waiting", detail=f"{out['model']} is not loaded; it loads at the next check")
        except Exception:
            out.update(state="waiting", detail="Ollama is not running")
    return out


def _set_status(state: str, detail: Optional[str] = None, model: Optional[str] = None) -> None:
    with _lock:
        changed = _status["state"] != state or _status["detail"] != detail
        _status.update(state=state, detail=detail, model=model or _status["model"])
        if changed:
            _status["since"] = time.time()
    if changed and state != "off":
        logger.info("Keep ready: %s%s", state, f" ({detail})" if detail else "")


def active_chat_model() -> Optional[str]:
    from backend.config import _read_saved_model_name
    return _read_saved_model_name()


def same_model(a: Optional[str], b: Optional[str]) -> bool:
    """Ollama names a model without a tag as name:latest."""
    if not a or not b:
        return False
    def full(n):
        return n if ":" in n else f"{n}:latest"
    return full(a.strip().lower()) == full(b.strip().lower())


def _ollama_url() -> str:
    from backend.config import OLLAMA_BASE_URL
    return OLLAMA_BASE_URL.rstrip("/")


def _gpu_busy_reason() -> Optional[str]:
    """Why the card is not free for the chat model now, or None."""
    try:
        from backend.services.gpu_memory_orchestrator import get_orchestrator_if_created
        orch = get_orchestrator_if_created()
        holder = orch.exclusive_holder() if orch is not None else None
        if holder:
            # Music (ACE-Step) asks for the whole card. Loading the chat model
            # into the gap between its eviction and its load, or beside it,
            # leaves the next song or arrangement out of memory.
            return f"{holder} needs the whole card"
        cleared = orch.chat_cleared_for() if orch is not None else None
        if cleared:
            # The chat model was unloaded to make room for this one; loading it
            # back while that model loads or works takes the room away again.
            return f"{cleared} was given the chat model's memory"
    except Exception:
        pass
    try:
        from backend.services.gpu_resource_coordinator import get_gpu_coordinator
        lock = get_gpu_coordinator().get_gpu_status()
        if not lock.get("available", True):
            owner = (lock.get("lock_info") or {}).get("owner") or "another job"
            return f"the GPU is reserved for {owner}"
    except Exception:
        pass
    try:
        from backend.services.job_operation_gate import get_gate
        gate = get_gate().snapshot()
        if gate.get("gpu_busy"):
            return "GPU work is running"
        if gate.get("gpu_waiting"):
            # The card is between two jobs; a model loaded now takes the memory
            # the next one has already measured as free.
            return "a job is waiting for the GPU"
        if gate.get("gpu_cooldown_remaining_s"):
            return "GPU work just finished"
    except Exception:
        pass
    try:
        from backend.config import COMFYUI_URL
        queue = requests.get(f"{COMFYUI_URL}/queue", timeout=1).json()
        if queue.get("queue_running") or queue.get("queue_pending"):
            return "ComfyUI is rendering"
    except Exception:
        pass
    return None


def _free_vram_mb() -> Optional[int]:
    try:
        from backend.services.gpu_resource_coordinator import get_available_vram
        info = get_available_vram()
        if info.get("total_mb"):
            return int(info.get("available_mb") or 0)
    except Exception:
        pass
    return None


def _model_size_mb(model: str) -> Optional[int]:
    try:
        tags = requests.get(f"{_ollama_url()}/api/tags", timeout=5).json().get("models", [])
    except Exception:
        return None
    for entry in tags:
        if same_model(entry.get("name"), model):
            return int(entry.get("size") or 0) // (1024 * 1024) or None
    return None


def _loaded_entry(model: str, timeout: float = 5) -> Optional[dict]:
    """The model's /api/ps entry, None when it is not loaded. Raises when
    Ollama does not answer.

    Ollama 0.40 lists a model first loaded by a ``llamacpp:<digest>`` alias as
    ``sha256-<digest>:latest``, so an entry also matches by build when the name
    resolves to exactly one. Matching by name alone reloaded such a model on
    every pass."""
    running = requests.get(f"{_ollama_url()}/api/ps", timeout=timeout).json().get("models", [])
    for entry in running:
        if same_model(entry.get("name"), model):
            return entry
    if running:
        from backend.utils.ollama_resource_manager import _short_digest, model_digests
        digests = model_digests(model)
        if len(digests) == 1:
            for entry in running:
                if _short_digest(entry.get("digest")) in digests:
                    return entry
    return None


def _chat_num_ctx(model: str) -> Optional[int]:
    """The num_ctx chat sends for ``model``, so the load here is the one chat reuses.

    Ollama reloads a loaded model when a request asks for another num_ctx
    (gemma4:e2b, 2026-11-03: about 2 s each way, 0.02 s when it matches), and a
    load without one runs at the Modelfile's default. The window comes from the
    instance chat calls: AgentBrain's, else the app's, else the resource
    manager's sizing for the model.
    """
    from backend.services.brain_state import BrainState
    from backend.utils.ollama_resource_manager import chat_num_ctx, resolve_num_ctx

    state = BrainState.existing()
    candidates = []
    if state is not None:
        candidates.append(getattr(state, "llm", None))
        app = getattr(state, "_app", None)
        if app is not None:
            candidates.append(app.config.get("LLAMA_INDEX_LLM"))
    for llm in candidates:
        name = getattr(llm, "model", None)
        if not name or not (same_model(name, model) or _same_build(name, model)):
            continue
        return chat_num_ctx(llm)
    try:
        return resolve_num_ctx(model)
    except Exception:
        return None


def _same_build(a: str, b: str) -> bool:
    from backend.utils.ollama_resource_manager import model_digests
    da, db = model_digests(a), model_digests(b)
    return len(da) == 1 and da == db


def _pinned(entry: dict) -> bool:
    expires = entry.get("expires_at") or ""
    try:
        when = datetime.fromisoformat(expires.replace("Z", "+00:00"))
    except ValueError:
        return False
    return when - datetime.now(timezone.utc) > PIN_HORIZON


def _marker_path() -> Path:
    """Next to the GPU lock, which every process of this install reads."""
    from backend.services.gpu_resource_coordinator import get_gpu_coordinator
    return get_gpu_coordinator().LOCK_FILE.with_name("chat_model_loading.json")


def _load_unless_claimed(model: str) -> None:
    """Load ``model`` with the load announced to the other processes.

    The marker is written before the card is asked for again, and a claim is
    taken before the marker is read (wait_for_load), so one side always sees
    the other: a render worker cannot measure the card while a load it does
    not know about is landing on it."""
    marker = _marker_path()
    try:
        marker.write_text(json.dumps({"pid": os.getpid(), "model": model}))
    except OSError as e:
        logger.warning("Keep ready: the load could not be announced: %s", e)
    try:
        busy = _gpu_busy_reason()
        if busy:
            _set_status("stepped aside", busy, model)
            return
        _load(model)
    finally:
        try:
            marker.unlink(missing_ok=True)
        except OSError as e:  # Windows refuses while another process reads it
            logger.warning("Keep ready: the announced load was not cleared: %s", e)


def _loading_elsewhere() -> bool:
    """Whether another live process of this install is loading the chat model."""
    from backend.utils.proc_alive import pid_alive
    marker = _marker_path()
    try:
        age = time.time() - marker.stat().st_mtime
        pid = int(json.loads(marker.read_text())["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return pid != os.getpid() and age < LOAD_TIMEOUT_S and pid_alive(pid)


def _load(model: str) -> None:
    started = time.monotonic()
    body = {"model": model, "prompt": "", "keep_alive": -1}
    num_ctx = _chat_num_ctx(model)
    if num_ctx:
        body["options"] = {"num_ctx": num_ctx}
    from backend.utils.ollama_resource_manager import load_in_flight
    try:
        # An empty prompt loads the model and returns; keep_alive -1 keeps it.
        with load_in_flight(model, num_ctx):
            response = requests.post(f"{_ollama_url()}/api/generate", json=body, timeout=LOAD_TIMEOUT_S)
        response.raise_for_status()
        _set_status("ready", model=model)
        logger.info("Keep ready: %s loaded at num_ctx %s in %.1f s", model, num_ctx, time.monotonic() - started)
    except Exception as e:
        _set_status("waiting", f"loading {model} failed: {e}", model)


def wait_for_load(timeout_s: float = 60.0) -> None:
    """Return once a load already under way has finished (or after ``timeout_s``).

    A job that has just claimed the GPU calls this before measuring free memory:
    a chat model halfway onto the card is not yet counted, so the job would fit
    on paper, skip the eviction, and run out of memory when the load lands.
    The load runs in the backend and renders run in a worker, so one announced
    by another process counts too.
    """
    until = time.monotonic() + timeout_s
    thread = _load_thread
    if thread is not None and thread.is_alive():
        thread.join(timeout_s)
    while _loading_elsewhere() and time.monotonic() < until:
        time.sleep(0.25)


def _warm_speech() -> None:
    try:
        from backend.utils import faster_whisper_utils as W
        if W.FASTER_WHISPER_AVAILABLE and not W.is_loaded() and W.is_model_installed(WHISPER_MODEL):
            W.get_faster_whisper_model(WHISPER_MODEL)
    except Exception as e:
        logger.debug("Keep ready: speech model not loaded: %s", e)


def keep_ready_pass() -> None:
    """One check: load or pin the active chat model when the card allows."""
    if not keep_ready_on() or not _pass_lock.acquire(blocking=False):
        return
    try:
        _pass()
    finally:
        _pass_lock.release()
    _read_opening()


def _read_opening() -> None:
    """Have the loaded model read what every new chat starts with (steady_prompt.opening_pass), off this
    thread: without a graphics card the read takes a minute."""
    global _opening_thread
    from backend.services import steady_prompt
    if not steady_prompt.fixed_tools_on() or (_opening_thread is not None and _opening_thread.is_alive()):
        return
    if status()["state"] != "ready":
        return
    _opening_thread = threading.Thread(target=steady_prompt.opening_pass, name="chat-opening", daemon=True)
    _opening_thread.start()


def _pass() -> None:
    global _load_thread
    if _load_thread is not None and _load_thread.is_alive():
        return
    model = active_chat_model()
    if not model:
        _set_status("waiting", "no chat model is set")
        return
    try:
        entry = _loaded_entry(model)
    except Exception:
        _set_status("waiting", "Ollama is not running", model)
        return
    if entry is not None:
        if not _pinned(entry):
            # Another caller asked for a finite keep_alive; ask again for none.
            _load_thread = threading.Thread(target=_load, args=(model,), name="keep-ready-pin", daemon=True)
            _load_thread.start()
            return
        _set_status("ready", model=model)
        _warm_speech()
        return
    busy = _gpu_busy_reason()
    if busy:
        _set_status("stepped aside", busy, model)
        return
    size = _model_size_mb(model)
    free = _free_vram_mb()
    if size and free is not None and free < size + LOAD_HEADROOM_MB:
        _set_status(
            "waiting",
            f"{free} MB of graphics memory free, {model} needs about {size + LOAD_HEADROOM_MB} MB",
            model,
        )
        return
    _set_status("loading", model=model)
    _load_thread = threading.Thread(target=_load_unless_claimed, args=(model,), name="keep-ready-load", daemon=True)
    _load_thread.start()
