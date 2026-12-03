"""
Plugin Manager
Manages plugin lifecycle and operations.
"""

import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
import requests
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple

from .plugin_base import PluginStatus, PluginMetadata
from .plugin_registry import PluginRegistry, get_plugin_registry
from .plugin_state_store import PluginStateStore

logger = logging.getLogger(__name__)


# ─── Traffic Light: Plugin Operation Gate ──────────────────────────────────
#
# Prevents the failure mode where rapid back-to-back plugin start/stop calls
# accumulate state corruption (multiprocessing semaphore leaks, GPU contention,
# etc.) and eventually crash the backend. Each plugin gets:
#
#   1. A per-plugin in-progress flag — second click on the same plugin while
#      its first operation is still running gets rejected.
#   2. A per-plugin cooldown after the operation completes — gives the plugin
#      a few seconds to actually settle (process exit, port release, GPU
#      memory free) before another operation can be initiated.
#   3. A global short cooldown — prevents user from machine-gunning multiple
#      plugins in <1s, which is what triggered the resource_tracker death
#      pattern observed on 2026-04-11.
#   4. A GPU exclusivity mutex — only one of {ollama, comfyui} can be
#      mid-operation at a time, regardless of cooldowns.
#
# The frontend reads cooldown_remaining from the plugin list endpoint and
# disables the toggle switch with a countdown tooltip during the cooldown.

PLUGIN_COOLDOWN_S = 3.0           # per-plugin cooldown after release
PLUGIN_COOLDOWN_GPU_S = 8.0       # longer for GPU plugins (more state to settle)
GLOBAL_COOLDOWN_S = 2.0           # global cooldown across all plugin ops
GLOBAL_COOLDOWN_AFTER_GPU_S = 8.0  # global cooldown after a GPU op (CUDA needs to settle)
# Served to the Plugins page as each plugin's `gpu_exclusive` flag, so the
# page and the gate agree on which plugins contend for the GPU.
GPU_EXCLUSIVE_PLUGIN_IDS = {'ollama', 'comfyui'}

# The "I run it myself: never start or stop it" switches on the Ollama and
# ComfyUI cards. The settings API writes them to .env; start.sh and stop.sh
# read them from there.
OLLAMA_EXTERNAL_ENV = "GUAARDVARK_OLLAMA_EXTERNAL"
OLLAMA_EXTERNAL_SWITCH = "I run Ollama myself: never start or stop it"
COMFYUI_EXTERNAL_ENV = "GUAARDVARK_COMFYUI_EXTERNAL"
COMFYUI_EXTERNAL_SWITCH = "I run ComfyUI myself: never start or stop it"

# plugin id -> (name on the card, switch label)
_EXTERNAL_SWITCHES = {
    'ollama': ('Ollama', OLLAMA_EXTERNAL_SWITCH),
    'comfyui': ('ComfyUI', COMFYUI_EXTERNAL_SWITCH),
}


def _external_switch_on(env_name: str) -> bool:
    """Read one of the switches.

    .env is what the card's switch writes and what the next start.sh reads,
    so it wins while the backend runs; the exported variable only counts when
    there is no .env to read (a hand-run backend).
    """
    try:
        from backend.profiles import env_file, read_env_value
        if env_file().is_file():
            value = read_env_value(env_name)
        else:
            value = os.environ.get(env_name)
    except Exception:
        value = os.environ.get(env_name)
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def ollama_is_external() -> bool:
    """True when the user runs Ollama themselves."""
    return _external_switch_on(OLLAMA_EXTERNAL_ENV)


def comfyui_is_external() -> bool:
    """True when the user runs ComfyUI themselves (another container, Comfy
    Desktop). Guaardvark then only talks to it at its address."""
    return _external_switch_on(COMFYUI_EXTERNAL_ENV)


def plugin_is_external(plugin_id: Optional[str]) -> bool:
    """True when ``plugin_id``'s card says the user runs that service."""
    if plugin_id == 'ollama':
        return ollama_is_external()
    if plugin_id == 'comfyui':
        return comfyui_is_external()
    return False


def external_refusal(plugin_id: str, verb: str) -> Dict[str, Any]:
    """The manager's result for an action the plugin's switch forbids."""
    name, switch = _EXTERNAL_SWITCHES[plugin_id]
    return {
        'success': False,
        'error': (
            f'Not {verb}: the {name} card has "{switch}" on, so '
            f'Guaardvark leaves it alone. Turn that switch off to manage {name} here.'
        ),
        'external': True,
    }


def external_down_message(plugin_id: str, url: Optional[str]) -> str:
    """Why a service the user runs cannot be used: nothing answers at ``url``
    and Guaardvark may not start it."""
    name, switch = _EXTERNAL_SWITCHES[plugin_id]
    return (
        f'Nothing answers at {url} and the {name} card has "{switch}" on. '
        f'Start your {name}, or turn that switch off to let Guaardvark start it.'
    )


# A service does not always answer at ``localhost:<port>``. When the backend
# runs in a container, a host-run Ollama or ComfyUI is reachable only through an
# address the user exported (``OLLAMA_BASE_URL=http://host.containers.internal:11434``,
# ``GUAARDVARK_COMFYUI_URL=...``). Every consumer already reads those, but the
# manager probed localhost, so the Plugins page said "stopped" and each plugin
# depending on the service refused to start (#377).
SERVICE_URL_ENV = {
    'ollama': 'OLLAMA_BASE_URL',
    'comfyui': 'GUAARDVARK_COMFYUI_URL',
}


def service_url_override(plugin_id: Optional[str]) -> Optional[str]:
    """The address the user pointed this service at, if they set one.

    Only an exported variable counts. ``backend.config`` defaults
    ``OLLAMA_BASE_URL`` to ``127.0.0.1:11434``, which is the address the
    manifest already carries, so reading a default would restate the manifest
    and would silently outrank a ``plugin.local.json`` overlay.
    """
    env_name = SERVICE_URL_ENV.get(str(plugin_id or '').strip().lower())
    if not env_name:
        return None
    value = (os.environ.get(env_name) or '').strip()
    return value.rstrip('/') or None


class PluginOperationGate:
    """Traffic light for plugin start/stop operations.

    Thread-safe. Each plugin operation must call try_acquire() first; if it
    returns acquired=True, the caller proceeds with the operation and MUST
    call release() in a finally block. If acquired=False, the caller returns
    a 409-style response with the cooldown_remaining seconds so the frontend
    can disable the toggle and show a countdown.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._in_progress: Dict[str, bool] = {}
        self._last_finished_at: Dict[str, float] = {}
        self._global_last_finished_at: float = 0.0
        self._last_op_was_gpu: bool = False  # if True, longer global cooldown applies
        self._gpu_holder: Optional[str] = None  # plugin_id currently doing GPU op

    def _cooldown_for(self, plugin_id: str) -> float:
        return PLUGIN_COOLDOWN_GPU_S if plugin_id in GPU_EXCLUSIVE_PLUGIN_IDS else PLUGIN_COOLDOWN_S

    def _global_cooldown_active(self) -> float:
        """Return remaining global cooldown seconds (0 if expired). Picks the longer
        cooldown if the last op was a GPU op."""
        cooldown_s = GLOBAL_COOLDOWN_AFTER_GPU_S if self._last_op_was_gpu else GLOBAL_COOLDOWN_S
        elapsed = time.monotonic() - self._global_last_finished_at
        return max(0.0, cooldown_s - elapsed)

    def try_acquire(self, plugin_id: str) -> Tuple[bool, float, str]:
        """Attempt to start a plugin operation.

        Returns (acquired, cooldown_remaining, reason).
        - acquired=True: caller may proceed; cooldown_remaining=0
        - acquired=False: caller must reject; cooldown_remaining is the wait time
        """
        is_gpu = plugin_id in GPU_EXCLUSIVE_PLUGIN_IDS
        cooldown_s = self._cooldown_for(plugin_id)

        with self._lock:
            # 1. Already in progress?
            if self._in_progress.get(plugin_id, False):
                return False, cooldown_s, f"Plugin '{plugin_id}' operation already in progress"

            # 2. Per-plugin cooldown?
            last = self._last_finished_at.get(plugin_id, 0.0)
            elapsed = time.monotonic() - last
            if elapsed < cooldown_s:
                return False, cooldown_s - elapsed, f"Plugin '{plugin_id}' cooling down — let it settle"

            # 3. Global cooldown? (Longer if the last op was GPU — CUDA needs to settle.)
            global_remaining = self._global_cooldown_active()
            if global_remaining > 0:
                msg = (
                    "GPU is settling — wait a moment"
                    if self._last_op_was_gpu
                    else "Plugin system cooling down"
                )
                return False, global_remaining, msg

            # 4. GPU exclusivity? Only one GPU plugin operation in flight at a time.
            if is_gpu and self._gpu_holder is not None and self._gpu_holder != plugin_id:
                return False, cooldown_s, f"GPU is busy with '{self._gpu_holder}'"

            # All checks passed — acquire
            self._in_progress[plugin_id] = True
            if is_gpu:
                self._gpu_holder = plugin_id

        return True, 0.0, ""

    def release(self, plugin_id: str) -> None:
        """Mark the plugin operation as finished and start the cooldown clock."""
        is_gpu = plugin_id in GPU_EXCLUSIVE_PLUGIN_IDS
        now = time.monotonic()
        with self._lock:
            self._in_progress[plugin_id] = False
            self._last_finished_at[plugin_id] = now
            self._global_last_finished_at = now
            self._last_op_was_gpu = is_gpu
            if self._gpu_holder == plugin_id:
                self._gpu_holder = None

    def in_progress(self, plugin_id: str) -> bool:
        """True while a start or stop of this plugin holds the gate."""
        with self._lock:
            return bool(self._in_progress.get(plugin_id, False))

    def cooldown_remaining(self, plugin_id: str) -> float:
        """Get the seconds of cooldown remaining for a plugin (0 if available).

        If the plugin is currently in progress, returns the per-plugin cooldown
        as a sentinel (the operation hasn't even started cooling down yet).
        """
        cooldown_s = self._cooldown_for(plugin_id)
        with self._lock:
            if self._in_progress.get(plugin_id, False):
                return cooldown_s

            now = time.monotonic()
            last = self._last_finished_at.get(plugin_id, 0.0)
            per_plugin = max(0.0, cooldown_s - (now - last))
            global_remaining = self._global_cooldown_active()

            return max(per_plugin, global_remaining)


def _combine_script_output(stderr: str | None, stdout: str | None, *, cap: int = 2000) -> str:
    """Merge stderr + stdout for operator-visible plugin start failures.

    Many plugin start scripts print fatal errors to stdout only; using stderr
    alone produced blank \"Start script failed:\" messages in the UI.
    """
    parts = []
    for chunk in (stderr or "", stdout or ""):
        text = (chunk or "").strip()
        if text and text not in parts:
            parts.append(text)
    combined = "\n".join(parts).strip()
    if len(combined) > cap:
        combined = combined[: cap - 3] + "..."
    return combined


def _script_output_tail(stdout: str | None, stderr: str | None, *,
                        max_lines: int = 15, cap: int = 2000) -> str:
    """The last lines a start script printed, for a failure that has no exit code.

    A start that times out or never answers its health check would otherwise
    say only "timeout", while the cause (a pip error, a slow download) is at
    the end of the script's output. Paths are shown in display form.
    """
    from backend.utils.display_paths import display_text

    parts = []
    for chunk in (stdout, stderr):
        lines = [ln for ln in (chunk or "").splitlines() if ln.strip()]
        if lines:
            parts.append("\n".join(lines[-max_lines:]))
    tail = display_text("\n".join(parts))
    if len(tail) > cap:
        tail = "..." + tail[-(cap - 3):]
    return tail


def _run_plugin_script(argv: list, cwd: str, timeout: int) -> dict:
    """Run a plugin script via the sidecar runner if available, else fall back
    to direct subprocess.run.

    Returns a normalized dict: {ok: bool, rc: int, stdout: str, stderr: str, error: str?}

    The sidecar path is preferred because the main backend has CUDA loaded,
    and fork() with CUDA loaded corrupts the parent's CUDA state. The sidecar
    runs in a process tree with no CUDA, so its forks are safe.
    """
    try:
        from backend.services.plugin_runner import PluginRunnerClient
        client = PluginRunnerClient.get()
        if client.is_alive():
            return client.run(argv=argv, cwd=cwd, timeout=timeout)
    except Exception as e:
        logger.warning(f"Plugin sidecar unavailable, falling back to direct subprocess: {e}")

    # Fallback: direct subprocess.run (risks CUDA corruption — only used if sidecar is dead)
    try:
        from backend.services.plugin_runner import service_env, timeout_output
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
            env=service_env(),
        )
        return {
            "ok": True,
            "rc": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
    except subprocess.TimeoutExpired as e:
        return {
            "ok": False,
            "rc": -1,
            "stdout": timeout_output(e.stdout),
            "stderr": timeout_output(e.stderr),
            "error": f"timeout after {e.timeout}s",
        }
    except Exception as e:
        return {"ok": False, "rc": -1, "stdout": "", "stderr": "", "error": str(e)}

# Where state lives — derived from the registry's plugins_dir at construction
# time. plugin_state.json is per-machine runtime state; see PluginStateStore.


def _run_dep_reconciler_for_plugin(
    plugin_id: str, *, timeout: int = 180
) -> Tuple[bool, Optional[str]]:
    """Synchronously run the dep_reconciler for the plugin_bundle scope.

    Catches the failure mode where a user toggles a plugin in the UI without
    restarting the backend — start.sh's reconciler invocation never runs in
    that path, so deps would otherwise be missing when the daemon comes up.

    Returns (success, error_message). On success, error_message is None.
    On failure, returns the reconciler's stderr or an explanatory string.

    Honors GUAARDVARK_SKIP_DEP_RECONCILER=1 to bypass entirely (test fixtures
    that exercise enable_plugin without wanting the subprocess overhead).
    """
    if os.environ.get("GUAARDVARK_SKIP_DEP_RECONCILER") == "1":
        return True, None

    repo_root = Path(__file__).resolve().parents[2]  # backend/plugins/x.py → repo
    entry = repo_root / "scripts" / "dep_reconciler.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(entry), "--only=plugin_bundle"],
            capture_output=True, text=True, timeout=timeout, cwd=str(repo_root),
        )
    except subprocess.TimeoutExpired:
        return False, f"dep_reconciler timed out after {timeout}s installing {plugin_id}"
    except (FileNotFoundError, OSError) as e:
        return False, f"dep_reconciler invocation failed: {e}"
    if proc.returncode == 0:
        return True, None
    return False, (proc.stderr or proc.stdout or "unknown reconciler failure").strip()


class PluginManager:
    """
    Manages plugin lifecycle operations.
    
    Handles starting, stopping, and monitoring plugins.
    Works with the PluginRegistry for plugin discovery.
    """
    
    def __init__(
        self,
        registry: Optional[PluginRegistry] = None,
        state_store: Optional[PluginStateStore] = None,
    ):
        """
        Initialize plugin manager.

        Args:
            registry: Plugin registry instance. Uses global if not provided.
            state_store: Where to read/write per-machine runtime state.
                Defaults to a store at <plugins_dir>.parent/data/plugin_state.json,
                so tests that pass a temp plugins_dir get isolated state for free.
        """
        self.registry = registry or get_plugin_registry()
        if state_store is None:
            state_store = PluginStateStore(
                self.registry.plugins_dir.parent / "data" / "plugin_state.json"
            )
        self.state_store = state_store
        self._plugin_status: Dict[str, PluginStatus] = {}
        self._plugin_pids: Dict[str, int] = {}
        self._gate = PluginOperationGate()  # Traffic light for rapid clicks
        # plugin_id -> why the process on its port is not ours (see _instance_check).
        self._instance_problems: Dict[str, str] = {}
        # plugin_id -> what its start script warned about (see _note_start_warnings).
        self._start_warnings: Dict[str, str] = {}

        # Initialize status for all plugins
        self._init_plugin_status()
    
    def _seed_enabled_from_prefs(self) -> None:
        """Seed the in-memory `metadata.config.enabled` from the user_enabled
        overlay before anything else looks at it. After this point, that
        field reflects the EFFECTIVE state (user pref ∨ manifest default)
        for the rest of this process's lifetime. enable_plugin/disable_plugin
        keep it in sync on subsequent toggles. plugin.json on disk stays
        untouched — it's the canonical default for fresh installs."""
        prefs = self.state_store.get_user_enabled()
        if prefs:
            for plugin_id, metadata in self.registry.get_all_plugins().items():
                if plugin_id in prefs:
                    metadata.config.enabled = bool(prefs[plugin_id])

    def _probe_plugin_status(self, *, kill_orphans: bool) -> None:
        """Record what is running now for every registered plugin.

        ``kill_orphans`` is the boot-time cleanup: a disabled plugin whose
        service still answers is killed, unless it is core, another enabled
        plugin depends on it, or it sits on the backend's own port. A user-
        triggered refresh passes False and only reads: a process on a disabled
        plugin's port may be the user's own (an Ollama they run themselves, a
        ComfyUI from another checkout) and the Refresh button never promised
        to stop anything.
        """
        for plugin_id, metadata in self.registry.get_all_plugins().items():
            if metadata.config.enabled:
                if self._check_service_running(metadata):
                    self._plugin_status[plugin_id] = PluginStatus.RUNNING
                else:
                    self._plugin_status[plugin_id] = PluginStatus.STOPPED
            else:
                # Plugin is disabled — kill orphans, but never touch core services
                # or services that other enabled plugins depend on
                if kill_orphans and metadata.type == 'service' and self._check_service_running(metadata):
                    if metadata.core:
                        logger.info(f"Core plugin '{plugin_id}' is disabled but running on port {metadata.port} — leaving it alone")
                    elif plugin_is_external(plugin_id):
                        logger.info(f"Disabled plugin '{plugin_id}' is one the user runs themselves (port {metadata.port}) — leaving it alone")
                    elif self._has_enabled_dependents(plugin_id):
                        dependents = self._get_enabled_dependents(plugin_id)
                        logger.info(f"Disabled plugin '{plugin_id}' running on port {metadata.port} — keeping it (needed by {dependents})")
                    elif metadata.port == self._backend_port():
                        logger.error(
                            f"Disabled plugin '{plugin_id}' declares port {metadata.port}, which is the "
                            f"main backend's port. Refusing to kill — fix the plugin.json port collision. "
                            f"(_kill_by_port has a self-PID guard as a second line of defense.)"
                        )
                    else:
                        logger.warning(f"Disabled plugin '{plugin_id}' has orphan process on port {metadata.port} — killing it")
                        self._kill_by_port(metadata.port)
                self._plugin_status[plugin_id] = PluginStatus.DISABLED

    def reload(self) -> List[str]:
        """Rescan the plugins directory and re-read every plugin's state.

        The Plugins page's Refresh button. No orphan is killed and nothing is
        started or restored, which is what a boot does (see
        _init_plugin_status). The persisted running set only grows here, as
        in _refresh_status: a plugin that crashed and is refreshed on stays
        listed, so the next start brings it back. Returns the discovered
        plugin ids.
        """
        discovered = self.registry.refresh()
        self._seed_enabled_from_prefs()
        self._probe_plugin_status(kill_orphans=False)
        for plugin_id in list(self._plugin_status):
            if not self.registry.is_registered(plugin_id):
                self._plugin_status.pop(plugin_id, None)
                self._instance_problems.pop(plugin_id, None)
        self._persist_running_additions()
        self._broadcast_plugins_status("refresh")
        return discovered

    def _init_plugin_status(self):
        """Initialize plugin status and restore previously running plugins."""
        self._seed_enabled_from_prefs()

        # First pass: detect what's already running and kill orphans. Only the
        # backend does the killing: a Celery worker builds its manager later,
        # and a service the backend started for a job without saving it as
        # enabled (ComfyUI for a render, the upscaler) looks like an orphan
        # to it.
        in_worker = os.environ.get("CELERY_WORKER_MODE", "false").lower() == "true"
        self._probe_plugin_status(kill_orphans=not in_worker)

        # Second pass: start plugins that were running last time.
        # Always dedup the persisted list (defensive; prior races or old bugs could
        # leave duplicates, causing the breaker-tripped warning to spam on every boot).
        running_list = self.state_store.get_running()
        if len(running_list) != len(set(running_list)):
            logger.warning("plugin_state 'running' list contained duplicates — auto-repaired on boot")
        for plugin_id in running_list:
            # The circuit breaker's real job: don't auto-restore a plugin that
            # failed to start repeatedly — that's the retry storm the failure
            # counter is meant to damp. The operator re-enabling it (which resets
            # the breaker) is the intentional path back. Use INFO (not WARNING) so
            # a tripped breaker doesn't flood logs on every restart.
            if self.state_store.is_breaker_tripped(plugin_id):
                # A core pillar must never stay locked out. If a tripped breaker
                # survived from before core-exemption existed, reset it here and
                # fall through to the normal restore path.
                metadata = self.registry.get_plugin(plugin_id)
                if metadata is not None and metadata.core:
                    logger.info(
                        f"Core plugin '{plugin_id}' had a tripped circuit breaker — "
                        "resetting it (core services are exempt) and restoring normally"
                    )
                    self.state_store.reset_plugin_health_counters(plugin_id)
                else:
                    logger.info(
                        f"Skipping auto-restore — breaker tripped for '{plugin_id}' "
                        "(repeated start failures); enable it manually (via Plugins UI) "
                        "to reset the breaker and retry"
                    )
                    continue
            if self._plugin_status.get(plugin_id) == PluginStatus.STOPPED:
                logger.info(f"Restoring plugin: {plugin_id} (was running before shutdown)")
                try:
                    result = self._restore_plugin_with_retry(plugin_id)
                    if result.get('success'):
                        logger.info(f"Restored plugin: {plugin_id}")
                    else:
                        logger.warning(f"Failed to restore {plugin_id}: {result.get('error', 'unknown')}")
                except Exception as e:
                    logger.warning(f"Error restoring {plugin_id}: {e}")
            elif self._plugin_status.get(plugin_id) == PluginStatus.DISABLED:
                logger.info(f"Skipping restore of '{plugin_id}' — plugin was disabled since last run")

        # Clean up: sync state file to match reality (removes stale entries
        # from plugins that were disabled or stopped between reboots)
        self._save_running()
        self._broadcast_plugins_status("boot")

    def _save_running(self) -> None:
        """Persist the current running set via the state store."""
        running = [pid for pid, status in self._plugin_status.items()
                   if status == PluginStatus.RUNNING]
        self.state_store.set_running(running)

    # ─── User-toggle persistence (overlay on plugin.json defaults) ─────────────
    #
    # The toggle in /plugins UI updates `user_enabled[plugin_id]` via the state
    # store, NOT the `enabled` field in plugin.json. plugin.json stays the
    # canonical default for fresh installs / new clones. is_effectively_enabled
    # joins the two with the rule: explicit user pref wins, fall back to
    # manifest default.

    def is_effectively_enabled(self, plugin_id: str) -> bool:
        """User pref wins, falling back to the manifest's default_enabled."""
        prefs = self.state_store.get_user_enabled()
        if plugin_id in prefs:
            return bool(prefs[plugin_id])
        metadata = self.registry.get_plugin(plugin_id)
        return bool(metadata.config.enabled) if metadata else False
    
    @staticmethod
    def _backend_port() -> Optional[int]:
        """Return the main Flask backend's port (see backend_http.backend_port).
        Used to short-circuit orphan-kill logic when a plugin manifest's port
        collides with the backend's own port — see the gpu_embedding case."""
        from backend.utils.backend_http import backend_port
        try:
            return int(backend_port())
        except (TypeError, ValueError):
            return 5000

    @staticmethod
    def _service_url(metadata: PluginMetadata) -> Optional[str]:
        # An exported address is an explicit choice and wins, the same order
        # backend/utils/comfyui_url.py documents for its consumers.
        override = service_url_override(getattr(metadata, 'id', None))
        if override:
            return override
        service_url = metadata.config.service_url
        if not service_url and metadata.port:
            service_url = f"http://localhost:{metadata.port}"
        return service_url or None

    def _check_service_running(self, metadata: PluginMetadata) -> bool:
        """True when OUR service answers its health endpoint.

        A 200 alone is not enough for a plugin that declares an
        ``instance_check``: another install's copy of the same service can hold
        the port (2026-09-12: a foreign ComfyUI with an empty models tree
        answered "/" and every Wan batch failed validation with
        ``unet_name not in []``). Such a plugin is reported as not running and
        the reason is kept for the status listing and for start_plugin.
        """
        if metadata.type != 'service':
            return False

        health_endpoint = metadata.endpoints.get('health', '/health')
        service_url = self._service_url(metadata)
        if not service_url:
            return False

        try:
            url = f"{service_url.rstrip('/')}{health_endpoint}"
            response = requests.get(url, timeout=2)
            if response.status_code != 200:
                return False
        except requests.RequestException:
            # Only a genuine network/HTTP failure means "not running". A bare
            # `except Exception` here used to swallow RecursionError (raised deep
            # in requests when the boot stack is near the recursion limit) and
            # report a healthy, HTTP-200 service as DOWN — producing a false
            # "health check failed (timeout)" and, when the error escaped
            # start_plugin, the 500-on-relaunch. Let non-network errors propagate.
            return False

        # The user's own server loads its own models folder, so comparing its
        # model lists with this checkout's tree would call it a stranger.
        if getattr(metadata, 'instance_check', None) and plugin_is_external(getattr(metadata, 'id', None)):
            self._note_instance_problem(getattr(metadata, 'id', None), None)
            return True

        ours, problem = self._instance_check(metadata, service_url)
        self._note_instance_problem(getattr(metadata, 'id', None), problem)
        return ours

    def _note_instance_problem(self, plugin_id: str, problem: Optional[str]) -> None:
        if problem:
            problems = self.__dict__.setdefault('_instance_problems', {})
            if problems.get(plugin_id) != problem:
                logger.warning(f"Plugin '{plugin_id}': {problem}")
            problems[plugin_id] = problem
        else:
            self.__dict__.setdefault('_instance_problems', {}).pop(plugin_id, None)

    _WARNING_LINE = re.compile(r"^\s*warning:\s*(.+?)\s*$", re.IGNORECASE)
    # A warning that still holds once the start completed says what will not
    # work. Anything else the script went on to verify or retry: "returned
    # non-zero (continuing to verify)", "backend not reachable (bot will start
    # anyway)", the health wait the manager repeats itself.
    _LASTING_WARNING = re.compile(
        r"will (fail|return error|be unavailable)|unavailable|until .*installed",
        re.IGNORECASE,
    )

    def _note_start_warnings(self, plugin_id: str, stdout: str) -> None:
        """Keep what a start script warned about, for the card.

        A start script reports a missing optional tool as a ``Warning:`` line
        and exits 0 (video_editor: melt, auto-editor), so the plugin runs and
        the page said Running with nothing more. Only lasting warnings are
        kept (see _LASTING_WARNING), and a path in one is shown in display
        form, never absolute.
        """
        from backend.utils.display_paths import display_text

        warnings: List[str] = []
        for line in (stdout or "").splitlines():
            match = self._WARNING_LINE.match(line)
            if not match or "health" in line.lower():
                continue
            text = match.group(1)
            if not self._LASTING_WARNING.search(text):
                continue
            warnings.append(display_text(text))
        store = self.__dict__.setdefault('_start_warnings', {})
        if warnings:
            store[plugin_id] = " ".join(warnings)
            logger.warning(f"Plugin '{plugin_id}' started with warnings: {store[plugin_id]}")
        else:
            store.pop(plugin_id, None)

    def _clear_start_warnings(self, plugin_id: str) -> None:
        self.__dict__.setdefault('_start_warnings', {}).pop(plugin_id, None)

    def _status_message(self, plugin_id: str) -> Optional[str]:
        """What the card shows under the description: a stranger on the port
        first (the plugin is then not running at all), else its start warnings."""
        problem = self.__dict__.setdefault('_instance_problems', {}).get(plugin_id)
        if problem:
            return problem
        return self.__dict__.setdefault('_start_warnings', {}).get(plugin_id)

    @staticmethod
    def _local_model_files(plugin_dir: Optional[Path], subdirs: List[str], extensions: List[str]) -> set:
        """Model files under the plugin's own tree, named the way the service
        lists them (path relative to the folder, posix separators)."""
        found: set = set()
        if not plugin_dir:
            return found
        exts = tuple(e.lower() for e in extensions)
        for sub in subdirs:
            base = Path(plugin_dir) / sub
            if not base.is_dir():
                continue
            for root, _dirs, files in os.walk(base):
                for name in files:
                    if exts and not name.lower().endswith(exts):
                        continue
                    rel = Path(root, name).relative_to(base).as_posix()
                    found.add(rel)
        return found

    @staticmethod
    def _strings_in(obj: Any) -> set:
        out: set = set()
        stack = [obj]
        while stack:
            cur = stack.pop()
            if isinstance(cur, str):
                out.add(cur)
            elif isinstance(cur, dict):
                stack.extend(cur.values())
            elif isinstance(cur, (list, tuple)):
                stack.extend(cur)
        return out

    def _instance_check(self, metadata: PluginMetadata, service_url: str) -> Tuple[bool, Optional[str]]:
        """Run the manifest's ``instance_check`` against an answering service.

        Shape (plugin.json)::

            "instance_check": {
              "paths": ["/object_info/UNETLoader", ...],       # GET, JSON replies
              "lists_file_from": ["ComfyUI/models/unet", ...], # relative to the plugin dir
              "extensions": [".safetensors", ...]              # files that count
            }

        Passes when any string anywhere in any reply names a file that exists
        under one of the listed directories: a stranger cannot know this
        checkout's model files. With nothing local to compare against (fresh
        install) the check is vacuous and passes. Returns (ours, problem).
        """
        spec = getattr(metadata, 'instance_check', None) or {}
        if not spec:
            return True, None
        paths = [p for p in (spec.get('paths') or []) if isinstance(p, str)]
        subdirs = [d for d in (spec.get('lists_file_from') or []) if isinstance(d, str)]
        extensions = [e for e in (spec.get('extensions') or []) if isinstance(e, str)]
        local = self._local_model_files(self.registry.get_plugin_dir(metadata.id), subdirs, extensions)
        if not local or not paths:
            return True, None

        listed: set = set()
        for path in paths:
            try:
                response = requests.get(f"{service_url.rstrip('/')}{path}", timeout=3)
                if response.status_code == 200:
                    listed |= self._strings_in(response.json())
            except (requests.RequestException, ValueError):
                continue
        if listed & local:
            return True, None
        where = ", ".join(subdirs)
        return False, (
            f"a {metadata.name} that is not this checkout's holds port {metadata.port}: "
            f"it lists none of the model files under {where}. Stop that process "
            f"(it was started from another install), then start the plugin."
        )
    
    def _install_root(self) -> str:
        return os.path.realpath(str(self.registry.plugins_dir.parent))

    def _runs_outside_install(self, pid: int) -> bool:
        """True when ``pid``'s working directory is known and outside this install.

        Plugins are started with their plugin folder as the working directory,
        so a process whose cwd lies elsewhere was not started by this install:
        a second checkout sharing the ports, or a service run by hand. When the
        cwd cannot be read (no /proc, or a non-dumpable process) the answer is
        False and the caller keeps its old behaviour.
        """
        try:
            cwd = os.path.realpath(os.readlink(f"/proc/{pid}/cwd"))
        except OSError:
            return False
        return not any(cwd == root or cwd.startswith(root + os.sep) for root in self._owned_roots())

    def _owned_roots(self) -> List[str]:
        """This install, plus each linked extension's own folder.

        An extension under ``extensions/<id>`` is usually a link to a project
        checked out elsewhere, and its sidecar runs from that project's folder.
        The folder holding the plugin's ``extension.json`` counts as ours; a
        second Guaardvark checkout elsewhere still does not.
        """
        roots = [self._install_root()]
        for pid_ in list(self.registry.get_all_plugins()):
            pdir = self.registry.get_plugin_dir(pid_)
            if not pdir:
                continue
            real = Path(os.path.realpath(str(pdir)))
            roots.append(str(real))
            if (real.parent / "extension.json").is_file():
                roots.append(str(real.parent))
        return roots

    def _kill_by_port(self, port: int):
        """Kill any process listening on the given port (orphan cleanup).

        Never under pytest: a manager built by a test over a temporary registry
        still resolves ports that the real install uses, and a "foreign
        instance" verdict from a stubbed HTTP layer must not reach a real
        process (2026-09-19: a test run took down the checkout's ComfyUI).

        SAFETY: never kill our own PID, our parent's PID, or anything in our
        own process group. This protects against pre-existing manifest bugs
        where a disabled plugin claims the same port as the main Flask
        backend (e.g. gpu_embedding's port=5002 collision with FLASK_PORT).
        Without this guard, init-time orphan cleanup would SIGTERM the
        backend that just spawned us — exactly the pattern that took the
        system down on 2026-04-28.
        """
        if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("GUAARDVARK_MODE") == "test":
            logger.warning(f"Not killing the process on port {port}: running under a test")
            return
        if not port:
            return

        # Build a set of PIDs we must NEVER kill, no matter what.
        protected: set[int] = {os.getpid()}
        try:
            protected.add(os.getppid())
        except Exception:
            pass
        try:
            protected.add(os.getpgrp())  # our process group leader
        except Exception:
            pass
        try:
            # Anything sharing our process group is also protected — covers
            # Celery workers / sidecar runners that the backend spawns.
            for line in subprocess.check_output(
                ['ps', '-eo', 'pid,pgid', '--no-headers'], text=True, timeout=3
            ).splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1].isdigit() and int(parts[1]) == os.getpgrp():
                    protected.add(int(parts[0]))
        except Exception:
            pass

        try:
            # Listeners only: a bare ":port" also lists every process holding a
            # connection to it, such as a Celery worker with a kept-alive socket.
            result = subprocess.run(
                ['lsof', '-t', f'-iTCP:{port}', '-sTCP:LISTEN'],
                capture_output=True, text=True, timeout=5
            )
            pids = [p for p in result.stdout.strip().split('\n') if p.strip().isdigit()]
            if not pids:
                # A plugin running from a setcap'd binary (cap_net_raw for
                # packet capture) is non-dumpable: its /proc/<pid>/fd is
                # unreadable, so lsof/ss cannot map the port to it. The
                # command line is still visible — match the port there.
                try:
                    alt = subprocess.run(
                        ['pgrep', '-f', f'--port {port}( |$)'],
                        capture_output=True, text=True, timeout=5
                    )
                    pids = [p for p in alt.stdout.split() if p.isdigit()]
                    if pids:
                        logger.info(f"Port {port}: lsof saw nothing, matched by command line: {pids}")
                except (subprocess.SubprocessError, OSError):
                    pids = []
            for pid_str in pids:
                pid_str = pid_str.strip()
                if not (pid_str and pid_str.isdigit()):
                    continue
                pid = int(pid_str)
                if pid in protected:
                    logger.error(
                        f"Refusing to kill PID {pid} on port {port} — it is the backend "
                        f"process (or a child of it). Plugin manifest likely declares a "
                        f"port that collides with FLASK_PORT. Fix the plugin.json port."
                    )
                    continue
                if self._runs_outside_install(pid):
                    logger.warning(
                        f"Not killing PID {pid} on port {port}: it runs from outside this "
                        f"install ({self._install_root()}). Another copy of Guaardvark, or a "
                        f"service started by hand, is using the port."
                    )
                    continue
                try:
                    os.kill(pid, signal.SIGTERM)
                    logger.info(f"Killed orphan process on port {port} (PID {pid})")
                except ProcessLookupError:
                    pass
                except PermissionError:
                    logger.warning(f"No permission to kill PID {pid} on port {port}")
        except Exception as e:
            logger.debug(f"Port kill failed for port {port}: {e}")

    def _run_plugin_admission_checks(self, plugin_id: str) -> Tuple[bool, str]:
        """Pre-enable validation: manifest shape and plugin directory."""
        meta = self.registry.get_plugin(plugin_id)
        if not meta:
            return False, "Plugin not registered"
        if not meta.name or not str(meta.name).strip():
            return False, "Plugin manifest missing display name"
        if meta.id != plugin_id:
            return False, f"Plugin id mismatch (manifest id={meta.id!r})"
        if meta.port is not None and int(meta.port) <= 0:
            return False, "Invalid manifest port"
        pdir = self.registry.get_plugin_dir(plugin_id)
        if not pdir or not pdir.is_dir():
            return False, "Plugin directory missing"
        return True, ""

    def _has_enabled_dependents(self, plugin_id: str) -> bool:
        """Check if any enabled plugin depends on this one."""
        for pid, meta in self.registry.get_all_plugins().items():
            if plugin_id in meta.dependencies and meta.config.enabled:
                return True
        return False

    def _get_enabled_dependents(self, plugin_id: str) -> list:
        """Get list of enabled plugin IDs that depend on this one."""
        return [
            pid for pid, meta in self.registry.get_all_plugins().items()
            if plugin_id in meta.dependencies and meta.config.enabled
        ]

    def get_status(self, plugin_id: str) -> PluginStatus:
        """Get current status of a plugin"""
        if plugin_id not in self._plugin_status:
            return PluginStatus.UNKNOWN
        return self._plugin_status[plugin_id]
    
    def get_all_status(self) -> Dict[str, str]:
        """Get status of all plugins"""
        # Refresh status before returning
        self._refresh_status()
        return {pid: status.value for pid, status in self._plugin_status.items()}
    
    HEALTH_PROBE_INTERVAL_S = 0.5

    @classmethod
    def _health_wait_probes(cls, metadata: PluginMetadata) -> int:
        """Probes to spend waiting for a started service: its manifest timeout
        (seconds) at HEALTH_PROBE_INTERVAL_S, never fewer than 20 (10 s)."""
        try:
            timeout_s = float(getattr(getattr(metadata, 'config', None), 'timeout', 30) or 30)
        except (TypeError, ValueError):
            timeout_s = 30.0
        return max(20, int(timeout_s / cls.HEALTH_PROBE_INTERVAL_S))

    def _refresh_status(self):
        """Refresh status of all plugins.

        A service seen answering after its start timed out (or started by
        hand) joins the persisted running set, so the next boot restores it.
        Nothing is removed here: stop.sh takes ComfyUI down while the backend
        is still answering, and a refresh in that window must not forget that
        the plugin was running.
        """
        came_up = False
        for plugin_id, metadata in self.registry.get_all_plugins().items():
            before = self._plugin_status.get(plugin_id)
            if not metadata.config.enabled:
                self._plugin_status[plugin_id] = PluginStatus.DISABLED
            elif metadata.type == 'service':
                if self._check_service_running(metadata):
                    self._plugin_status[plugin_id] = PluginStatus.RUNNING
                    came_up = came_up or before != PluginStatus.RUNNING
                elif before == PluginStatus.ERROR and self.__dict__.get('_instance_problems', {}).get(plugin_id):
                    # A start refused because a stranger holds the port set
                    # ERROR with the reason; a refresh keeps it while the
                    # stranger is still there instead of flapping to STOPPED.
                    pass
                elif before == PluginStatus.STARTING and _start_in_flight(self, plugin_id):
                    # The start sets RUNNING or ERROR itself when it ends.
                    pass
                else:
                    self._plugin_status[plugin_id] = PluginStatus.STOPPED
            else:
                # Non-service tools (lora_trainer etc.) have no health endpoint —
                # "enabled" means available/ready (work runs via the task queue), so
                # don't leave them UNKNOWN or flap them to STOPPED like a dead server.
                self._plugin_status[plugin_id] = PluginStatus.RUNNING
        if came_up:
            self._persist_running_additions()

    def _persist_running_additions(self) -> None:
        """Add every answering service to the persisted running set; never
        remove one. A service that crashed stays listed so the next boot
        restores it (see _refresh_status); only a stop or a disable takes a
        plugin off the list, through _save_running."""
        try:
            running = set(self.state_store.get_running())
            now_running = {pid for pid, st in self._plugin_status.items()
                           if st == PluginStatus.RUNNING
                           and getattr(self.registry.get_plugin(pid), 'type', None) == 'service'}
            if not now_running <= running:
                self.state_store.set_running(list(running | now_running))
        except Exception as e:  # noqa: BLE001 — persistence must never break a listing
            logger.debug(f"could not persist running set after refresh: {e}")
    
    def _fail_plugin_start(self, plugin_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        # Core pillars (e.g. ollama — the inference backbone) are exempt from the
        # failure-counter → circuit-breaker mechanism. The breaker exists to damp a
        # retry storm from a disposable plugin that won't start; tripping it on a
        # service the whole workstation depends on is self-defeating. We still
        # return the failure to the caller and log it loudly — we just never let
        # it accrue toward the breaker threshold.
        metadata = self.registry.get_plugin(plugin_id)
        if metadata is not None and metadata.core:
            logger.warning(
                f"Core plugin '{plugin_id}' failed to start — NOT counted toward the "
                f"circuit breaker (core services are exempt). It will be retried on the "
                f"next restore. Check the plugin's own log for the real cause."
            )
            return payload
        try:
            self.state_store.record_start_failure(plugin_id)
        except Exception:
            pass
        return payload

    def _broadcast_plugins_status(self, reason: str = "") -> None:
        """Push plugin list to Socket.IO subscribers (replaces HTTP polling)."""
        try:
            from backend.services.plugin_status_emitter import emit_plugins_snapshot
            emit_plugins_snapshot(reason, manager=self)
        except Exception:
            pass

    def _restore_plugin_with_retry(self, plugin_id: str, max_attempts: int = 3) -> Dict[str, Any]:
        """Boot restore with cooldown-aware retries (global gate between plugins)."""
        result: Dict[str, Any] = {"success": False, "error": "not attempted"}
        for attempt in range(max_attempts):
            result = self.start_plugin(plugin_id)
            if result.get("success"):
                return result
            cooldown = float(result.get("cooldown_remaining") or 0)
            if result.get("gated") and cooldown > 0 and attempt < max_attempts - 1:
                wait_s = cooldown + 0.5
                logger.info(
                    f"Restore {plugin_id} gated ({result.get('error')}), "
                    f"retry {attempt + 1}/{max_attempts} in {wait_s:.1f}s"
                )
                time.sleep(wait_s)
                continue
            break
        return result

    @staticmethod
    def _network_refusal(metadata):
        """The NetworkAccessBlocked a service declaring ``network_access`` in its
        manifest meets at the current mode, or None."""
        declared = getattr(metadata, 'network_access', None) or {}
        needed = declared.get('needed')
        if needed not in ('local', 'internet'):
            return None
        from backend.utils import network_access as na
        try:
            na.require_mode(needed, declared.get('purpose', ''))
        except na.NetworkAccessBlocked as exc:
            return exc
        return None

    def start_plugin(self, plugin_id: str) -> Dict[str, Any]:
        """
        Start a plugin.

        Args:
            plugin_id: Plugin ID to start

        Returns:
            Result dictionary with status and message. If the operation gate
            rejects the request (cooldown or in-progress), the dict includes
            'cooldown_remaining' so the frontend can show a countdown.
        """
        metadata = self.registry.get_plugin(plugin_id)
        if not metadata:
            return {'success': False, 'error': f'Plugin not found: {plugin_id}'}

        # Re-sync in-memory enable flag from disk/user prefs. Celery and the API
        # process do not share memory — UI enable must not leave workers stuck
        # with metadata.config.enabled=False while disk says True.
        try:
            if self.is_effectively_enabled(plugin_id):
                metadata.config.enabled = True
            elif not metadata.config.enabled:
                return {'success': False, 'error': 'Plugin is disabled. Enable it first.'}
        except Exception:
            if not metadata.config.enabled:
                return {'success': False, 'error': 'Plugin is disabled. Enable it first.'}

        if self._plugin_status.get(plugin_id) == PluginStatus.RUNNING:
            # The status is this process's memory and outlives a service that
            # died, so for a service plugin the flag is only worth trusting if
            # the service still answers. Without the probe, Start reported
            # success with nothing listening on the port.
            if metadata.type != 'service' or self._check_service_running(metadata):
                self._broadcast_plugins_status(f"start:{plugin_id}:already_running")
                return {'success': True, 'message': 'Plugin already running'}
            logger.warning(
                f"Plugin '{plugin_id}' was marked running but its health endpoint "
                f"is not answering — starting it"
            )
            self._plugin_status[plugin_id] = PluginStatus.STOPPED

        # Non-service plugins (e.g. lora_trainer — a TOOL the celery worker invokes
        # on demand) have NO long-running server to launch or health-check. "Starting"
        # one just means it's enabled and ready; the real work runs in the task queue.
        # Treat start as a graceful success instead of demanding a scripts/start.sh +
        # port-8203 health endpoint that will never exist (that was the "No start
        # script found" 400). stop_plugin already no-ops cleanly for these
        # (_check_service_running returns False for non-service), and the GPU/cooldown
        # gate below is for real service spin-ups, so we return before acquiring it.
        if metadata.type != 'service':
            self._plugin_status[plugin_id] = PluginStatus.RUNNING
            self._save_running()
            self._broadcast_plugins_status(f"start:{plugin_id}:ready")
            logger.info(f"Plugin '{plugin_id}' (type={metadata.type}) marked ready — no service to start")
            return {'success': True, 'message': 'Enabled — runs on demand via the task queue (no server to start).'}

        # A service the user runs themselves is never started by Guaardvark.
        # start.sh only checks that it answers; the card does the same instead
        # of running the plugin's start script (systemctl or ollama serve for
        # Ollama, this checkout's ComfyUI tree for ComfyUI).
        if plugin_is_external(plugin_id):
            if self._check_service_running(metadata):
                self._plugin_status[plugin_id] = PluginStatus.RUNNING
                self._save_running()
                self._broadcast_plugins_status(f"start:{plugin_id}:external")
                return {
                    'success': True,
                    'message': (
                        f'Using the {_EXTERNAL_SWITCHES[plugin_id][0]} you run yourself '
                        f'(Guaardvark never starts or stops it)'
                    ),
                    'external': True,
                }
            self._plugin_status[plugin_id] = PluginStatus.STOPPED
            self._broadcast_plugins_status(f"start:{plugin_id}:external")
            return {
                'success': False,
                'error': external_down_message(plugin_id, self._service_url(metadata)),
                'external': True,
            }

        refused = self._network_refusal(metadata)
        if refused is not None:
            logger.info(f"Plugin '{plugin_id}' not started: {refused.message}")
            return {'success': False, 'error': refused.message, 'network_access': refused.to_dict()}

        # ── Traffic light: rate-limit rapid clicks and enforce GPU exclusivity ──
        acquired, cooldown, reason = self._gate.try_acquire(plugin_id)
        if not acquired:
            logger.info(f"Plugin start rejected by gate: {plugin_id} — {reason} ({cooldown:.1f}s)")
            self._broadcast_plugins_status(f"gate:{plugin_id}")
            return {
                'success': False,
                'error': reason,
                'cooldown_remaining': cooldown,
                'gated': True,
            }

        try:
            # Check dependencies are running
            for dep_id in getattr(metadata, 'dependencies', []):
                if not self.registry.is_registered(dep_id):
                    return {
                        'success': False,
                        'error': f"Required dependency '{dep_id}' is not installed"
                    }
                dep_status = self.get_status(dep_id)
                if dep_status != PluginStatus.RUNNING:
                    return {
                        'success': False,
                        'error': f"Required dependency '{dep_id}' is not running (status: {dep_status.value})"
                    }

            plugin_dir = self.registry.get_plugin_dir(plugin_id)
            if not plugin_dir:
                return {'success': False, 'error': 'Plugin directory not found'}

            # A foreign copy of the service on our port answers the health
            # probe; the start script would only report "already running".
            # Refuse with the reason instead of pretending to start it.
            if getattr(metadata, 'instance_check', None) and not self._check_service_running(metadata):
                problem = self._instance_problems.get(plugin_id)
                if problem:
                    self._plugin_status[plugin_id] = PluginStatus.ERROR
                    return self._fail_plugin_start(
                        plugin_id, {'success': False, 'error': f'Not started: {problem}'}
                    )

            # Set status to starting; pages showing the plugin follow the push.
            self._plugin_status[plugin_id] = PluginStatus.STARTING
            self._clear_start_warnings(plugin_id)
            self._broadcast_plugins_status(f"start:{plugin_id}:starting")

            # Try to find and run start script
            start_script = plugin_dir / 'scripts' / 'start.sh'
            if not start_script.exists():
                self._plugin_status[plugin_id] = PluginStatus.ERROR
                return self._fail_plugin_start(plugin_id, {'success': False, 'error': 'No start script found'})

            try:
                cfg = getattr(metadata, 'config', None)
                # A start script that installs dependencies on first run declares
                # how long that may take as config.start_timeout (seconds).
                start_timeout = (getattr(cfg, 'extra', None) or {}).get('start_timeout')
                plugin_timeout = int(start_timeout) if start_timeout else getattr(cfg, 'timeout', 30) + 30
                result = _run_plugin_script(
                    argv=['bash', str(start_script)],
                    cwd=str(plugin_dir),
                    timeout=plugin_timeout,
                )

                if not result.get('ok'):
                    self._plugin_status[plugin_id] = PluginStatus.ERROR
                    err = result.get('error', 'unknown error')
                    tail = _script_output_tail(result.get('stdout'), result.get('stderr'))
                    if tail:
                        err = f"{err}. Last output:\n{tail}"
                    logger.error(f"Failed to start plugin {plugin_id}: {err}")
                    return self._fail_plugin_start(
                        plugin_id, {'success': False, 'error': f'Start script failed: {err}'}
                    )

                if result.get('rc', -1) != 0:
                    self._plugin_status[plugin_id] = PluginStatus.ERROR
                    # start.sh often prints fatal errors to stdout only (e.g.
                    # "ComfyUI not found"). Surface both streams so the UI/log
                    # is never a blank "Start script failed:".
                    detail = _combine_script_output(
                        result.get('stderr', ''),
                        result.get('stdout', ''),
                        cap=2000,
                    ) or f"exit code {result.get('rc', -1)}"
                    logger.error(f"Failed to start plugin {plugin_id}: {detail}")
                    return self._fail_plugin_start(
                        plugin_id, {'success': False, 'error': f'Start script failed: {detail}'}
                    )

                self._note_start_warnings(plugin_id, result.get('stdout', ''))

                # Wait for the service to answer, for as long as its manifest
                # says a start takes (config.timeout, ComfyUI 60 s). A fixed
                # 10 s here marked ComfyUI ERROR while it was still importing
                # torch and its custom nodes; the boot restore then dropped it
                # from the running set and the next start.sh never brought it
                # back, so the first video generation after a deploy failed
                # with "Start the ComfyUI plugin".
                max_retries = self._health_wait_probes(metadata)
                problem = None
                for i in range(max_retries):
                    if self._check_service_running(metadata):
                        self._plugin_status[plugin_id] = PluginStatus.RUNNING
                        self._save_running()
                        logger.info(f"Plugin started: {plugin_id}")
                        try:
                            self.state_store.reset_plugin_health_counters(plugin_id)
                        except Exception:
                            pass
                        return {
                            'success': True,
                            'message': 'Plugin started successfully',
                            'output': result.get('stdout', '')
                        }
                    problem = self._instance_problems.get(plugin_id)
                    if problem:
                        break  # answering, but not ours: waiting will not change that
                    time.sleep(0.5)

                # Check if process is still running
                # (Simple check: if we can't connect after retries, assume failure)
                self._plugin_status[plugin_id] = PluginStatus.ERROR
                if problem:
                    error = f'Not started: {problem}'
                else:
                    error = 'Plugin started but health check failed (timeout)'
                    tail = _script_output_tail(result.get('stdout'), result.get('stderr'))
                    if tail:
                        error = f"{error}. Start script output:\n{tail}"
                    logger.error(f"Failed to start plugin {plugin_id}: {error}")
                return self._fail_plugin_start(plugin_id, {'success': False, 'error': error})

            except Exception as e:
                self._plugin_status[plugin_id] = PluginStatus.ERROR
                logger.error(f"Error starting plugin {plugin_id}: {e}")
                return self._fail_plugin_start(plugin_id, {'success': False, 'error': str(e)})
        finally:
            # Always release the gate, even on error — start the cooldown clock.
            self._gate.release(plugin_id)
            self._broadcast_plugins_status(f"start:{plugin_id}")
    
    def stop_plugin(self, plugin_id: str, *, cancel_video_jobs: bool = True) -> Dict[str, Any]:
        """
        Stop a plugin.

        Args:
            plugin_id: Plugin ID to stop
            cancel_video_jobs: For ComfyUI, cancel in-flight video batches
                first (the user stopping the sidecar). A render that restarts
                ComfyUI to relaunch it with its own flags passes False: the
                batch it belongs to must survive.

        Returns:
            Result dictionary with status and message. If the operation gate
            rejects the request, the dict includes 'cooldown_remaining'.
        """
        metadata = self.registry.get_plugin(plugin_id)
        if not metadata:
            return {'success': False, 'error': f'Plugin not found: {plugin_id}'}

        current_status = self._plugin_status.get(plugin_id)
        if current_status == PluginStatus.STOPPED:
            self._broadcast_plugins_status(f"stop:{plugin_id}:already_stopped")
            return {'success': True, 'message': 'Plugin already stopped'}

        if current_status == PluginStatus.DISABLED:
            self._broadcast_plugins_status(f"stop:{plugin_id}:disabled")
            return {'success': True, 'message': 'Plugin is disabled'}

        # A service the user runs themselves is never stopped by Guaardvark:
        # the top-level stop.sh honours the switch, and so does the card. The
        # plugin's stop script and the kill by port below would otherwise reach
        # a server the switch promised to leave alone.
        if plugin_is_external(plugin_id):
            self._broadcast_plugins_status(f"stop:{plugin_id}:external")
            return external_refusal(plugin_id, 'stopped')

        # ── Traffic light: rate-limit rapid clicks and enforce GPU exclusivity ──
        acquired, cooldown, reason = self._gate.try_acquire(plugin_id)
        if not acquired:
            logger.info(f"Plugin stop rejected by gate: {plugin_id} — {reason} ({cooldown:.1f}s)")
            self._broadcast_plugins_status(f"gate:{plugin_id}")
            return {
                'success': False,
                'error': reason,
                'cooldown_remaining': cooldown,
                'gated': True,
            }

        try:
            plugin_dir = self.registry.get_plugin_dir(plugin_id)
            if not plugin_dir:
                return {'success': False, 'error': 'Plugin directory not found'}

            # Video generation rides ComfyUI — cancel in-flight batches before
            # killing the sidecar so the worker doesn't keep spinning.
            if plugin_id == "comfyui" and cancel_video_jobs:
                try:
                    from backend.services.batch_video_generator import get_batch_video_generator
                    cancelled = get_batch_video_generator().cancel_all_active(
                        reason="Cancelled because ComfyUI plugin was stopped"
                    )
                    if cancelled:
                        logger.info(
                            "Stopped ComfyUI plugin: cancelled %d video batch(es): %s",
                            len(cancelled), cancelled,
                        )
                except Exception as e:
                    logger.warning(f"Failed to cancel video batches before stopping ComfyUI: {e}")

            # Set status to stopping
            self._plugin_status[plugin_id] = PluginStatus.STOPPING

            # Try to find and run stop script
            stop_script = plugin_dir / 'scripts' / 'stop.sh'
            if stop_script.exists():
                try:
                    result = _run_plugin_script(
                        argv=['bash', str(stop_script)],
                        cwd=str(plugin_dir),
                        timeout=30,
                    )

                    # Even if stop script has issues, check if service is actually stopped
                    time.sleep(1)

                    if not self._check_service_running(metadata):
                        self._plugin_status[plugin_id] = PluginStatus.STOPPED
                        self._clear_start_warnings(plugin_id)
                        self._save_running()
                        logger.info(f"Plugin stopped: {plugin_id}")
                        return {
                            'success': True,
                            'message': 'Plugin stopped successfully',
                            'output': result.get('stdout', '')
                        }

                    if not result.get('ok'):
                        logger.warning(f"Stop script failed for {plugin_id}: {result.get('error', 'unknown')}, trying port kill")
                except Exception as e:
                    logger.warning(f"Stop script failed for {plugin_id}: {e}, trying port kill")

            # Fallback: kill by port if stop script failed or doesn't exist
            if self._check_service_running(metadata) and metadata.port:
                logger.info(f"Killing {plugin_id} by port {metadata.port}")
                self._kill_by_port(metadata.port)
                # SIGTERM is graceful: a service draining connections or
                # joining threads needs a few seconds. Poll instead of
                # declaring failure after one, which left plugins marked
                # running that exited moments later.
                deadline = time.time() + 10
                while time.time() < deadline and self._check_service_running(metadata):
                    time.sleep(0.5)

            if not self._check_service_running(metadata):
                self._plugin_status[plugin_id] = PluginStatus.STOPPED
                self._clear_start_warnings(plugin_id)
                self._save_running()
                logger.info(f"Plugin stopped: {plugin_id}")
                return {'success': True, 'message': 'Plugin stopped successfully'}

            self._plugin_status[plugin_id] = PluginStatus.RUNNING
            return {'success': False, 'error': 'Failed to stop plugin — process still running'}
        finally:
            # Always release the gate, even on error — start the cooldown clock.
            self._gate.release(plugin_id)
            self._broadcast_plugins_status(f"stop:{plugin_id}")
    
    def restart_plugin(self, plugin_id: str, *, cancel_video_jobs: bool = True) -> Dict[str, Any]:
        """Restart a plugin by stopping and starting it"""
        stop_result = self.stop_plugin(plugin_id, cancel_video_jobs=cancel_video_jobs)
        if not stop_result.get('success') and 'already stopped' not in stop_result.get('message', ''):
            return stop_result

        # The stop leaves the plugin in its per-plugin cooldown (and the system in
        # the global one); starting inside that window is refused, which would end
        # a restart with the plugin down and its toggle still on. Wait it out.
        deadline = time.time() + 30
        while time.time() < deadline:
            remaining = max(self._gate.cooldown_remaining(plugin_id), self._gate._global_cooldown_active())
            if remaining <= 0:
                break
            time.sleep(min(remaining, 1.0) + 0.05)
        return self.start_plugin(plugin_id)
    
    def enable_plugin(self, plugin_id: str) -> Dict[str, Any]:
        """Enable a plugin via the user_enabled overlay (does NOT mutate plugin.json)."""
        if not self.registry.is_registered(plugin_id):
            return {'success': False, 'error': f'Plugin not found: {plugin_id}'}

        # An explicit user enable is the operator's "try this again" signal, so it
        # resets any tripped circuit breaker and the start-failure counter rather
        # than refusing. The breaker exists to damp *automatic* retry storms (see
        # the boot-restore skip in _init_plugin_status); it was only ever enforced
        # here on the user-facing toggle, so clearing it on an intentional enable
        # loses no auto-path protection and ends the dead-end where the sole escape
        # was hand-editing plugin_state.json.
        if self.state_store.is_breaker_tripped(plugin_id):
            logger.info(f"Resetting tripped circuit breaker for '{plugin_id}' on explicit user enable")
            self.state_store.set_breaker_tripped(plugin_id, False)
            self.state_store.reset_plugin_health_counters(plugin_id)

        ok_adm, adm_msg = self._run_plugin_admission_checks(plugin_id)
        if not ok_adm:
            return {'success': False, 'error': f'Admission check failed: {adm_msg}'}

        try:
            self.state_store.set_user_enabled(plugin_id, True)
        except Exception as e:
            logger.error(f"Failed to persist user_enabled for {plugin_id}: {e}")
            return {'success': False, 'error': 'Failed to enable plugin'}

        # Ensure deps get installed before the plugin can come up. Without
        # this, a user toggling in the UI without restarting the backend
        # skips the start.sh-driven reconciler invocation entirely and the
        # daemon falls over on missing imports. We dispatch this to Celery
        # rather than running it inline: a pip install (potentially minutes for
        # a torch plugin) must never block the Flask request or mutate the live
        # venv mid-response. Any failure surfaces when the plugin is started.
        if os.environ.get("GUAARDVARK_SKIP_DEP_RECONCILER") != "1":
            try:
                from backend.tasks.plugin_tasks import reconcile_plugin_deps
                reconcile_plugin_deps.delay(plugin_id)
            except Exception as e:
                # Broker down / Celery unavailable — don't fail the enable.
                # start.sh reconciles deps on the next boot regardless.
                logger.warning(
                    f"Could not dispatch dep reconciler for {plugin_id} "
                    f"(deps will reconcile on next start.sh): {e}"
                )

        # Keep the in-memory metadata in sync so any code reading
        # metadata.config.enabled (until those paths are migrated to
        # is_effectively_enabled) sees the new value within this process.
        metadata = self.registry.get_plugin(plugin_id)
        if metadata is not None:
            metadata.config.enabled = True

        self._plugin_status[plugin_id] = PluginStatus.STOPPED
        logger.info(f"Plugin enabled (user pref): {plugin_id}")
        self._broadcast_plugins_status(f"enable:{plugin_id}")
        return {'success': True, 'message': 'Plugin enabled'}

    def disable_plugin(self, plugin_id: str) -> Dict[str, Any]:
        """Disable a plugin via the user_enabled overlay (stops it first if running)."""
        if not self.registry.is_registered(plugin_id):
            return {'success': False, 'error': f'Plugin not found: {plugin_id}'}

        # Off stops the service (and, for Ollama, unloads its models). With the
        # card's "I run it myself" switch on, neither is Guaardvark's to do, and
        # a card reading Disabled over a server still serving would be a lie,
        # so the toggle is refused with the reason instead.
        if plugin_is_external(plugin_id):
            self._broadcast_plugins_status(f"disable:{plugin_id}:external")
            return external_refusal(plugin_id, 'turned off')

        # ComfyUI disable must also kill in-flight VideoGen batches even when the
        # sidecar is already stopped — the backend worker can still be spinning.
        if plugin_id == "comfyui":
            try:
                from backend.services.batch_video_generator import get_batch_video_generator
                get_batch_video_generator().cancel_all_active(
                    reason="Cancelled because ComfyUI plugin was disabled"
                )
            except Exception as e:
                logger.warning(f"Failed to cancel video batches while disabling ComfyUI: {e}")

        # Ollama is a core systemd service. Per operator decision (2026-06-24),
        # disabling it FULLY stops the daemon below (stop.sh -> `sudo systemctl
        # stop ollama`), which frees BOTH port 11434 and all VRAM. We unload
        # loaded models *first*, while the daemon is still up, so VRAM is
        # released promptly even if the systemctl stop is slow; if the daemon is
        # already down this is a harmless no-op. (Earlier this block claimed the
        # daemon "stays running" — that was never true once stop_plugin ran, and
        # the unload below it was dead code against an already-killed daemon.)
        if plugin_id == "ollama":
            self._unload_all_ollama_models()

        # Stop if running — same behavior as before; intuitive UX.
        if self._plugin_status.get(plugin_id) == PluginStatus.RUNNING:
            self.stop_plugin(plugin_id)

        try:
            self.state_store.set_user_enabled(plugin_id, False)
        except Exception as e:
            logger.error(f"Failed to persist user_enabled for {plugin_id}: {e}")
            return {'success': False, 'error': 'Failed to disable plugin'}

        metadata = self.registry.get_plugin(plugin_id)
        if metadata is not None:
            metadata.config.enabled = False

        self._plugin_status[plugin_id] = PluginStatus.DISABLED
        self._clear_start_warnings(plugin_id)
        logger.info(f"Plugin disabled (user pref): {plugin_id}")
        self._broadcast_plugins_status(f"disable:{plugin_id}")
        return {'success': True, 'message': 'Plugin disabled'}

    def _unload_all_ollama_models(self) -> None:
        """Unload every model currently loaded in Ollama memory.

        Used when the user disables the Ollama plugin from /plugins. Best-
        effort: any model that fails to unload is logged and skipped. Imports
        live inside the method so `plugin_manager` doesn't pull `model_api`
        at module import time (avoids circular-import risk during boot).
        """
        try:
            from backend.api.model_api import get_loaded_models, unload_model_from_ollama
        except Exception as e:
            logger.warning(f"Could not import Ollama unload helpers: {e}")
            return

        loaded = get_loaded_models() or []
        if not loaded:
            logger.info("Ollama disable: no models currently loaded; nothing to unload")
            return

        for m in loaded:
            name = m.get("name") or m.get("model")
            if not name:
                continue
            try:
                unloaded = unload_model_from_ollama(name)
                if unloaded:
                    logger.info(f"Ollama disable: unloaded {name}")
                else:
                    logger.warning(f"Ollama disable: unload of {name} reported failure")
            except Exception as e:
                logger.warning(f"Ollama disable: error unloading {name}: {e}")
    
    def _record_health(self, plugin_id: str, *, answering: bool) -> None:
        """Keep the recorded status in step with what a health probe just saw.

        A service that crashed (ComfyUI mid-render) stays RUNNING in
        get_status() until something refreshes it; a probe that finds it gone
        records it STOPPED, and one that finds it answering again records it
        RUNNING. An ERROR kept for a stranger on the port is left alone, and the
        persisted running set is not touched (see _refresh_status).
        """
        before = self._plugin_status.get(plugin_id)
        if answering and before == PluginStatus.STOPPED:
            after = PluginStatus.RUNNING
        elif not answering and before == PluginStatus.RUNNING:
            after = PluginStatus.STOPPED
        else:
            return
        self._plugin_status[plugin_id] = after
        logger.info(f"Health check: '{plugin_id}' {before.value} -> {after.value}")
        self._broadcast_plugins_status(f"health:{plugin_id}:{after.value}")

    def health_check(self, plugin_id: str) -> Dict[str, Any]:
        """
        Get health status of a plugin.
        
        Args:
            plugin_id: Plugin ID
            
        Returns:
            Health status dictionary
        """
        metadata = self.registry.get_plugin(plugin_id)
        if not metadata:
            return {'status': 'unknown', 'error': 'Plugin not found'}
        
        if not metadata.config.enabled:
            return {'status': 'disabled', 'enabled': False}
        
        if metadata.type == 'service':
            health_endpoint = metadata.endpoints.get('health', '/health')
            service_url = self._service_url(metadata)

            if not service_url:
                return {'status': 'error', 'error': 'No service URL configured'}
            
            try:
                url = f"{service_url.rstrip('/')}{health_endpoint}"
                response = requests.get(url, timeout=5)
                
                if response.status_code == 200:
                    self._record_health(plugin_id, answering=True)
                    # Relayed to browsers (/api/plugins/<id>/health and the
                    # plugin's info), so a credential in a plugin's reply
                    # never travels on.
                    from backend.utils.secret_redaction import redact_fields
                    # Answering 200 is the health signal. Some services reply
                    # with a page rather than JSON (ComfyUI's "/").
                    try:
                        body = response.json()
                    except ValueError:
                        body = None
                    data = redact_fields(body) if isinstance(body, dict) else {'status': 'healthy'}
                    data['plugin_id'] = plugin_id
                    return data
                else:
                    return {
                        'status': 'unhealthy',
                        'http_status': response.status_code,
                        'plugin_id': plugin_id
                    }
            except requests.exceptions.ConnectionError:
                self._record_health(plugin_id, answering=False)
                payload = {'status': 'stopped', 'error': 'Service not running'}
                # For the swarm plugin, the sidecar can't tell us *why* it's down
                # when it isn't running. Run its static dependency check out of
                # process so the UI can surface "git missing" / "no agent CLI"
                # instead of a blank offline state. Never let this raise.
                if plugin_id == 'swarm':
                    try:
                        repo_root = Path(__file__).resolve().parents[2]
                        result = subprocess.run(
                            [sys.executable, '-m', 'plugins.swarm.service.deps_check'],
                            capture_output=True, text=True, timeout=10,
                            cwd=str(repo_root),
                        )
                        if result.returncode == 0 and result.stdout.strip():
                            deps = json.loads(result.stdout)
                            payload['dependencies'] = deps.get('dependencies', [])
                            payload['missing'] = deps.get('missing', [])
                    except Exception as dep_err:
                        logger.debug(f"Swarm dependency check failed: {dep_err}")
                return payload
            except Exception as e:
                return {'status': 'error', 'error': str(e)}
        
        return {'status': 'unknown', 'type': metadata.type}
    
    def get_plugin_info(self, plugin_id: str) -> Dict[str, Any]:
        """Get comprehensive plugin information"""
        metadata = self.registry.get_plugin(plugin_id)
        if not metadata:
            return {'error': f'Plugin not found: {plugin_id}'}
        
        status = self._plugin_status.get(plugin_id, PluginStatus.UNKNOWN)

        info = metadata.to_dict()
        info['status'] = status.value
        info['running'] = status == PluginStatus.RUNNING
        # Display form (plugins/<id>), the same as the listing: this reaches
        # the browser, the CLI and MCP clients.
        info['plugin_dir'] = self.registry.display_plugin_dir(plugin_id) or None
        status_message = self._status_message(plugin_id)
        if status_message:
            info['status_message'] = status_message
        
        # Add health info if running
        if status == PluginStatus.RUNNING:
            health = self.health_check(plugin_id)
            info['health'] = health
        
        return info
    
    def list_plugins(self) -> List[Dict[str, Any]]:
        """List all plugins with their current status and gate cooldown."""
        self._refresh_status()

        result = []
        for plugin_info in self.registry.list_plugins():
            plugin_id = plugin_info['id']
            status = self._plugin_status.get(plugin_id, PluginStatus.UNKNOWN)
            plugin_info['status'] = status.value
            plugin_info['running'] = status == PluginStatus.RUNNING
            status_message = self._status_message(plugin_id)
            if status_message:
                plugin_info['status_message'] = status_message
            # Round to 1 decimal so the frontend doesn't get noisy fractional updates
            plugin_info['cooldown_remaining'] = round(self._gate.cooldown_remaining(plugin_id), 1)
            plugin_info['gpu_exclusive'] = plugin_id in GPU_EXCLUSIVE_PLUGIN_IDS
            result.append(plugin_info)

        return result


def _start_in_flight(manager, plugin_id: str) -> bool:
    """True while a start of ``plugin_id`` still holds the manager's gate."""
    in_progress = getattr(getattr(manager, '_gate', None), 'in_progress', None)
    return bool(in_progress and in_progress(plugin_id))


# Global manager instance
_manager: Optional[PluginManager] = None


def get_plugin_manager() -> PluginManager:
    """Get the global plugin manager instance.

    Re-entrancy-safe construction. PluginManager.__init__ runs _init_plugin_status,
    which broadcasts a status snapshot (_broadcast_plugins_status -> emit_plugins_snapshot
    -> build_plugins_snapshot -> get_plugin_manager). If we only assigned `_manager`
    AFTER `PluginManager()` returned, that re-entrant call would see `_manager is None`
    and construct ANOTHER manager — recursively, each level redoing a full boot-restore
    until it blew the recursion limit ("maximum recursion depth exceeded" during boot /
    plugin start). Fix: allocate, publish the instance to the global, THEN run __init__ —
    so any re-entrant call during construction returns this same (in-progress) instance.
    The attributes the broadcast path reads (registry, state_store, _plugin_status, _gate)
    are all set at the very top of __init__ before _init_plugin_status runs.
    """
    global _manager
    if _manager is None:
        mgr = PluginManager.__new__(PluginManager)
        _manager = mgr  # publish BEFORE heavy init so re-entrancy is a no-op
        try:
            mgr.__init__()
        except BaseException:
            # A failed construction must not leave a broken singleton behind.
            _manager = None
            raise
    return _manager
