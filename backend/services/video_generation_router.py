# backend/services/video_generation_router.py
# Routes video generation requests to ComfyUI (primary) or Offline Diffusers (fallback).
# Manages on-demand ComfyUI lifecycle — starts when needed, stops after idle timeout.

import logging
import os
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

from backend.config import COMFYUI_URL

try:
    from backend.config import (
        COMFYUI_DIR, COMFYUI_VENV,
        VIDEO_GENERATION_BACKEND, COMFYUI_IDLE_TIMEOUT,
        LOG_DIR, GUAARDVARK_ROOT,
    )
except ImportError:
    COMFYUI_DIR = os.environ.get("GUAARDVARK_COMFYUI_DIR", os.path.join(os.environ.get("GUAARDVARK_ROOT", "."), "plugins", "comfyui", "ComfyUI"))
    COMFYUI_VENV = os.environ.get("GUAARDVARK_COMFYUI_VENV", os.path.join(os.environ.get("GUAARDVARK_ROOT", "."), "backend", "venv"))
    VIDEO_GENERATION_BACKEND = os.environ.get("GUAARDVARK_VIDEO_BACKEND", "auto")
    COMFYUI_IDLE_TIMEOUT = int(os.environ.get("GUAARDVARK_COMFYUI_IDLE_TIMEOUT", "1800"))
    LOG_DIR = "logs"
    GUAARDVARK_ROOT = os.environ.get("GUAARDVARK_ROOT", ".")

# Re-export the shared dataclasses so batch_video_generator can import from here
from backend.services.comfyui_video_generator import VideoGenerationRequest, VideoGenerationResult


def _comfyui_external() -> bool:
    """The ComfyUI card's "I run ComfyUI myself: never start or stop it" switch."""
    try:
        from backend.plugins.plugin_manager import comfyui_is_external
        return comfyui_is_external()
    except Exception:
        return False


def _comfyui_external_down() -> str:
    from backend.plugins.plugin_manager import external_down_message
    return external_down_message("comfyui", COMFYUI_URL)


class VideoGenerationRouter:
    """Routes video generation to ComfyUI or Offline backend based on availability and config."""

    def __init__(self):
        self._comfyui_gen = None
        self._offline_gen = None
        self._backend_pref = VIDEO_GENERATION_BACKEND  # "auto", "comfyui", "offline"
        self._comfyui_process = None
        self._idle_timer = None
        self._active_generation_count = 0
        self._gen_count_lock = threading.Lock()
        self._pid_file = Path(GUAARDVARK_ROOT) / "pids" / "comfyui.pid"
        self._pid_file.parent.mkdir(parents=True, exist_ok=True)

    @property
    def service_available(self) -> bool:
        """Check if any video generation backend is available."""
        if self._check_comfyui():
            return True
        if self._backend_pref in ("offline", "auto"):
            off = self._get_offline()
            if off:
                return True
        # A local tree only counts because it can be started, which the
        # "I run ComfyUI myself" switch forbids.
        if _comfyui_external():
            return False
        return Path(COMFYUI_DIR).exists()

    def _get_comfyui(self, force_refresh=False):
        """Lazy-load ComfyUI generator."""
        if self._comfyui_gen is None or force_refresh:
            from backend.services.comfyui_video_generator import ComfyUIVideoGenerator
            self._comfyui_gen = ComfyUIVideoGenerator()
        return self._comfyui_gen

    def _get_offline(self):
        """Lazy-load Offline Diffusers generator."""
        if self._offline_gen is None:
            try:
                from backend.services.offline_video_generator import OfflineVideoGenerator
                self._offline_gen = OfflineVideoGenerator()
            except ImportError as e:
                logger.warning(f"Offline video generator unavailable: {e}")
                return None
        return self._offline_gen

    def _check_comfyui(self) -> bool:
        """Ping ComfyUI to see if it's running."""
        try:
            import requests
            resp = requests.get(COMFYUI_URL, timeout=2)
            return resp.status_code == 200
        except Exception:
            return False

    def get_active_generator(self):
        """Get the best available video generator based on config and availability."""
        if self._backend_pref == "offline":
            gen = self._get_offline()
            if gen:
                logger.info("Using Offline Diffusers backend (configured)")
                return gen
            raise RuntimeError("Offline video generator not available (missing torch/diffusers)")

        # Try ComfyUI first
        if self._check_comfyui():
            gen = self._get_comfyui(force_refresh=True)
            if gen.service_available:
                logger.info("Using ComfyUI backend (running)")
                self._cancel_idle_shutdown()
                return gen

        # ComfyUI not running — try to start it (auto or comfyui mode)
        if self._backend_pref in ("comfyui", "auto"):
            if self._start_comfyui():
                gen = self._get_comfyui(force_refresh=True)
                if gen.service_available:
                    logger.info("Using ComfyUI backend (just started)")
                    return gen

        # ComfyUI failed — fall back to offline if auto mode
        if self._backend_pref == "auto":
            gen = self._get_offline()
            if gen:
                logger.error(
                    "ComfyUI unavailable after start attempt — falling back to the in-process "
                    "Offline Diffusers backend (slower, runs inside the API process). "
                    "Check logs/comfyui.log; set GUAARDVARK_VIDEO_BACKEND=comfyui to refuse instead."
                )
                return gen

        if _comfyui_external():
            raise RuntimeError(f"No video generation backend available. {_comfyui_external_down()}")
        raise RuntimeError(
            "No video generation backend available. "
            "ComfyUI is not running and Offline generator is not installed."
        )

    def interrupt(self, prompt_id: Optional[str] = None, owner: Optional[str] = None) -> bool:
        """Stop our own prompts in whichever backend is sampling.

        Returns True if a backend acknowledged the interrupt. ComfyUI honours
        this immediately; the offline generator can only stop between items.
        ``prompt_id`` names one ComfyUI prompt, ``owner`` the job whose tagged
        prompts are stopped; with neither, the prompts this process queued.
        See ComfyUIVideoGenerator.interrupt.
        """
        if self._check_comfyui():
            try:
                comfy = self._get_comfyui()
                return comfy.interrupt(prompt_id, owner=owner)
            except Exception as e:
                logger.warning(f"Router interrupt to ComfyUI failed: {e}")
                return False
        # Offline generator: no in-flight cancel today.
        logger.info("Interrupt called but ComfyUI not running; offline backend cancels between items.")
        return False

    def generate_video(self, request: VideoGenerationRequest) -> VideoGenerationResult:
        """Route a generation request to the best available backend."""
        with self._gen_count_lock:
            self._active_generation_count += 1
            self._cancel_idle_shutdown()
        try:
            try:
                generator = self.get_active_generator()
            except RuntimeError as e:
                # No backend: ComfyUI is down and there is nothing to fall back to.
                from backend.services.job_types import RenderErrorKind
                return VideoGenerationResult(
                    success=False, error=str(e), error_kind=RenderErrorKind.COMFYUI_DOWN.value,
                    prompt_used=request.prompt,
                )
            # The batch runner holds a gpu_session around every clip; direct
            # callers (tools, adapters, tests) came through here with nothing
            # evicting the resident chat model, so a 14 GB video budget on a
            # 16 GB card thrashed into CPU offload. The session is re-entrant:
            # under the batch runner's outer session this is a no-op.
            with self._render_session(request):
                result = generator.generate_video(request)
            return result
        except RuntimeError as e:
            from backend.services.job_operation_gate import classify_render_exception
            return VideoGenerationResult(
                success=False,
                error=str(e),
                error_kind=classify_render_exception(e).value,
                prompt_used=request.prompt,
            )
        finally:
            with self._gen_count_lock:
                self._active_generation_count = max(0, self._active_generation_count - 1)
                if self._active_generation_count == 0:
                    self._schedule_idle_shutdown()

    @staticmethod
    def _render_session(request: VideoGenerationRequest):
        """gpu_session for one clip, budgeted from the registry; a no-op context
        when the policy module is unavailable so generation never depends on it."""
        try:
            from backend.services.gpu_resource_policy import gpu_session
            from backend.services.job_types import JobKind
            from backend.services.video_model_registry import admission_vram_mb
        except Exception:  # noqa: BLE001 — policy is optional at this seam
            import contextlib
            return contextlib.nullcontext()
        op_id = f"router:{request.model}:{(request.metadata or {}).get('item_id') or id(request)}"
        # The batch runner holds its session in its own thread and renders items
        # from a pool, so this session never nests inside it; on a held gate it
        # degrades to the register path (visible, no eviction) exactly as the
        # batch path behaved before, instead of refusing the clip.
        return gpu_session(
            JobKind.VIDEO_RENDER, op_id,
            on_busy="register",
            evict_ollama=True,
            free_comfyui=False,
            vram_estimate_mb=admission_vram_mb(request.model),
        )

    @property
    def is_generating(self) -> bool:
        """Return True if any video generation is currently in progress."""
        with self._gen_count_lock:
            return self._active_generation_count > 0

    # ── ComfyUI lifecycle management ──────────────────────────────────────

    def _start_comfyui(self) -> bool:
        """Start ComfyUI server, preferring the plugin start script for consistency."""
        # If already running (maybe started externally), just confirm
        if self._check_comfyui():
            logger.info("ComfyUI is already running")
            return True

        if _comfyui_external():
            logger.error(f"Not starting ComfyUI from {COMFYUI_DIR}: {_comfyui_external_down()}")
            return False

        comfyui_dir = Path(COMFYUI_DIR)
        if not comfyui_dir.exists():
            logger.error(f"ComfyUI not installed at {comfyui_dir}")
            return False

        # Prefer the plugin start script — it handles duplicate detection,
        # correct cwd, PID file writing, and log setup consistently.
        plugin_start_script = Path(GUAARDVARK_ROOT) / "plugins" / "comfyui" / "scripts" / "start.sh"
        if plugin_start_script.exists():
            return self._start_comfyui_via_plugin(plugin_start_script)

        # Fallback: direct subprocess launch (e.g. if plugin scripts are missing)
        return self._start_comfyui_direct(comfyui_dir)

    def _start_comfyui_via_plugin(self, start_script: Path) -> bool:
        """Start ComfyUI using the plugin's start.sh script.

        The script provisions dependencies before it launches ComfyUI, so it
        can legitimately run for minutes on a fresh install. It is never
        killed on timeout: a killed launcher leaves half-installed pip state
        in the shared venv. The budget only bounds how long this call waits.
        """
        logger.info(f"Starting ComfyUI via plugin script: {start_script}")
        budget_s = int(os.environ.get("GUAARDVARK_COMFYUI_START_TIMEOUT_S", "180"))
        try:
            proc = subprocess.Popen(
                ["bash", str(start_script)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                start_new_session=True,
            )
            deadline = time.time() + budget_s
            while proc.poll() is None and time.time() < deadline:
                time.sleep(1)
            if proc.poll() is None:
                logger.error(
                    f"Plugin start script still running after {budget_s}s "
                    "(dependency provisioning?); leaving it to finish, not starting a render"
                )
                return False
            stdout, stderr = proc.communicate()
            if proc.returncode != 0:
                logger.error(f"Plugin start script failed (rc={proc.returncode}): {stderr.strip()}")
                return False
            logger.info(f"Plugin start script output: {stdout.strip()}")

            # Read PID from the file the script wrote
            if self._pid_file.exists():
                try:
                    pid = int(self._pid_file.read_text().strip())
                    # Wrap in a lightweight tracker so stop_comfyui can find it
                    self._comfyui_process = None  # plugin manages the process
                    logger.info(f"ComfyUI launched via plugin (PID: {pid})")
                except ValueError:
                    pass

            # Wait up to 90 seconds for ComfyUI to become ready (models can be slow to load)
            return self._wait_for_comfyui_ready(timeout_seconds=90)

        except subprocess.TimeoutExpired:
            logger.error("Plugin start script timed out")
            return False
        except Exception as e:
            logger.error(f"Failed to start ComfyUI via plugin: {e}")
            return False

    @staticmethod
    def _ensure_manager_offline_config(comfyui_dir: Path) -> None:
        """Force ComfyUI-Manager network_mode=offline (OFFLINE-FIRST egress policy).

        Mirrors ensure_comfyui_manager_offline() in plugins/comfyui/scripts/
        install_deps.sh for the direct-launch fallback, which bypasses start.sh.
        Override for a deliberate node install/update:
        GUAARDVARK_COMFYUI_NETWORK_MODE=public|private (reverts next start).
        """
        import configparser

        mode = (os.environ.get("GUAARDVARK_COMFYUI_NETWORK_MODE") or "offline").strip().lower()
        if mode not in ("offline", "private", "public"):
            logger.warning(f"Invalid GUAARDVARK_COMFYUI_NETWORK_MODE='{mode}' — using offline")
            mode = "offline"
        if mode != "offline":
            from backend.utils import network_access as na

            if na.get_mode() != na.INTERNET:
                logger.info(f"GUAARDVARK_COMFYUI_NETWORK_MODE={mode} ignored: Network Access is not "
                            "set to Internet, so ComfyUI-Manager stays offline")
                mode = "offline"

        # Manager v3.x layout + legacy 2.x layout; the unused one is inert.
        for rel in ("user/__manager/config.ini", "user/default/ComfyUI-Manager/config.ini"):
            path = comfyui_dir / rel
            try:
                cfg = configparser.ConfigParser(interpolation=None)
                if path.exists():
                    try:
                        cfg.read(path)
                    except configparser.Error:
                        cfg = configparser.ConfigParser(interpolation=None)
                if not cfg.has_section("default"):
                    cfg.add_section("default")
                if cfg.get("default", "network_mode", fallback=None) == mode:
                    continue
                cfg.set("default", "network_mode", mode)
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "w") as fh:
                    cfg.write(fh)
                logger.info(f"ComfyUI-Manager network_mode -> {mode} ({path})")
            except OSError as e:
                logger.warning(f"Could not enforce ComfyUI-Manager network_mode at {path}: {e}")

    def _start_comfyui_direct(self, comfyui_dir: Path) -> bool:
        """Fallback: start ComfyUI directly as a subprocess."""
        self._ensure_manager_offline_config(comfyui_dir)
        venv_python = Path(COMFYUI_VENV) / "bin" / "python"
        if not venv_python.exists():
            venv_python = "python3"

        main_py = comfyui_dir / "main.py"
        if not main_py.exists():
            logger.error(f"ComfyUI main.py not found at {main_py}")
            return False

        log_path = Path(LOG_DIR) / "comfyui.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)

        logger.info(f"Starting ComfyUI directly at {comfyui_dir}...")
        try:
            log_file = open(str(log_path), "a")
            # Mirror plugins/comfyui/scripts/start.sh: loopback bind, the
            # local-only settings, Network Access's environment for nodes that
            # download on their own, and the memory flags the #13109 patch
            # depends on.
            listen = os.environ.get("GUAARDVARK_COMFYUI_LISTEN", "127.0.0.1")
            from backend.services.comfyui_launch_flags import (
                LOCAL_ONLY_CLI_ARGS,
                LOCAL_ONLY_ENV,
                model_paths_launch,
                preview_cli_args,
            )
            from backend.utils.child_network import offline_env
            args = [
                str(venv_python), str(main_py), "--listen", listen, "--port", "8188",
                *LOCAL_ONLY_CLI_ARGS,
                "--disable-smart-memory", "--cache-none", "--reserve-vram", "1.0",
            ]
            if os.environ.get("GUAARDVARK_COMFYUI_PINNED_MEMORY", "0") != "1":
                args.append("--disable-pinned-memory")
            args.extend(preview_cli_args())
            paths_args, paths_env = model_paths_launch(GUAARDVARK_ROOT)
            args.extend(paths_args)
            # The plugin start links installed RIFE weights through install_deps.sh;
            # this launch skips that script, and the node cannot fetch through the proxy.
            from backend.services.video_model_registry import link_rife_weights
            link_rife_weights()
            proc = subprocess.Popen(
                args,
                cwd=str(comfyui_dir),
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env={**os.environ, **LOCAL_ONLY_ENV, **paths_env, **offline_env()},
            )
            self._comfyui_process = proc

            # Write PID file
            self._pid_file.write_text(str(proc.pid))
            logger.info(f"ComfyUI started (PID: {proc.pid}), waiting for it to be ready...")

            # Wait up to 90 seconds for ComfyUI to respond
            for i in range(90):
                time.sleep(1)
                if self._check_comfyui():
                    logger.info(f"ComfyUI ready after {i + 1}s")
                    return True
                # Check process didn't crash
                if proc.poll() is not None:
                    logger.error(f"ComfyUI process exited with code {proc.returncode}")
                    self._pid_file.unlink(missing_ok=True)
                    return False

            logger.error("ComfyUI did not become ready within 90 seconds")
            return False

        except Exception as e:
            logger.error(f"Failed to start ComfyUI: {e}")
            return False

    def _wait_for_comfyui_ready(self, timeout_seconds: int = 90) -> bool:
        """Poll ComfyUI health endpoint until it responds or timeout expires."""
        for i in range(timeout_seconds):
            time.sleep(1)
            if self._check_comfyui():
                logger.info(f"ComfyUI ready after {i + 1}s")
                return True
            # If launched via plugin, check if PID is still alive
            if self._pid_file.exists():
                from backend.utils.proc_alive import pid_alive

                try:
                    pid = int(self._pid_file.read_text().strip())
                except ValueError:
                    pid = 0
                if not pid_alive(pid):
                    logger.error("ComfyUI process died during startup")
                    return False
        logger.error(f"ComfyUI did not become ready within {timeout_seconds} seconds")
        return False

    @staticmethod
    def _pid_runs_comfyui(pid: int) -> bool:
        """True when ``pid`` is a ComfyUI server (``python main.py``).

        The PID file outlives a ComfyUI that crashed or a reboot, and the
        number is then free for any other program to get.
        """
        try:
            import psutil
            return any(os.path.basename(part) == "main.py" for part in psutil.Process(pid).cmdline())
        except Exception:  # noqa: BLE001 - gone, or not ours to inspect
            return False

    def stop_comfyui(self) -> bool:
        """Stop ComfyUI server."""
        stopped = False

        # Try our tracked process first
        if self._comfyui_process and self._comfyui_process.poll() is None:
            try:
                os.killpg(os.getpgid(self._comfyui_process.pid), signal.SIGTERM)
                self._comfyui_process.wait(timeout=10)
                stopped = True
                logger.info("Stopped ComfyUI (tracked process)")
            except Exception as e:
                logger.warning(f"Failed to stop tracked ComfyUI process: {e}")

        # Try PID file
        if not stopped and self._pid_file.exists():
            try:
                pid = int(self._pid_file.read_text().strip())
                if self._pid_runs_comfyui(pid):
                    os.kill(pid, signal.SIGTERM)
                    stopped = True
                    logger.info(f"Stopped ComfyUI (PID file: {pid})")
                else:
                    logger.warning(
                        f"PID file names {pid}, which is not ComfyUI any more; not signalling it"
                    )
            except (ProcessLookupError, ValueError):
                pass
            except Exception as e:
                logger.warning(f"Failed to stop ComfyUI via PID file: {e}")

        self._pid_file.unlink(missing_ok=True)
        self._comfyui_process = None
        self._comfyui_gen = None  # Force re-check on next use
        return stopped

    def _schedule_idle_shutdown(self):
        """Schedule ComfyUI shutdown after idle timeout to free VRAM."""
        self._cancel_idle_shutdown()
        if COMFYUI_IDLE_TIMEOUT > 0:
            self._idle_timer = threading.Timer(
                COMFYUI_IDLE_TIMEOUT,
                self._idle_shutdown,
            )
            self._idle_timer.daemon = True
            self._idle_timer.start()
            logger.info(f"ComfyUI idle shutdown scheduled in {COMFYUI_IDLE_TIMEOUT}s")

    def _cancel_idle_shutdown(self):
        """Cancel pending idle shutdown."""
        if self._idle_timer:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _comfyui_queue_busy(self) -> bool:
        """True when ComfyUI reports running or pending prompts from any client."""
        try:
            import requests
            data = requests.get(f"{COMFYUI_URL}/queue", timeout=5).json()
            return bool(data.get("queue_running") or data.get("queue_pending"))
        except Exception:
            return False

    def _idle_shutdown(self):
        """Called by timer — stop ComfyUI if still idle and no active generations.

        Only a ComfyUI this router launched itself is eligible: the plugin
        manager owns the lifecycle otherwise, and Celery, the stills pipeline
        or a sibling install may be mid-render through the same server.
        """
        if self._comfyui_process is None:
            return
        if self.is_generating or self._comfyui_queue_busy():
            logger.info("ComfyUI idle timeout fired but work is in flight, rescheduling...")
            self._schedule_idle_shutdown()
            return
        if self._check_comfyui():
            logger.info("ComfyUI idle timeout reached, stopping to free VRAM...")
            self.stop_comfyui()

    def get_status(self) -> dict:
        """Get current status of the video generation system."""
        comfyui_running = self._check_comfyui()
        # Fix anatomy: CodeFormer's files and the facerestore_cf node, read from
        # disk so the answer does not depend on ComfyUI being up. A running
        # ComfyUI also says whether it loaded the node.
        face_restore_node_state = "missing"
        face_restore_model_ready = False
        try:
            from backend.services.video_model_registry import (
                FACE_RESTORE_ENTRY, VIDEO_MODEL_REGISTRY, custom_node_on_disk, is_plan_installed)
            face_restore_model_ready = is_plan_installed(FACE_RESTORE_ENTRY)
            node = VIDEO_MODEL_REGISTRY[FACE_RESTORE_ENTRY].get("custom_node")
            on_disk = bool(node) and custom_node_on_disk(node)
            face_restore_node_state = "on_disk" if on_disk else "missing"
            if comfyui_running:
                from backend.services.comfyui_video_generator import ComfyUIVideoGenerator
                gen = ComfyUIVideoGenerator()
                loaded = (
                    gen.comfy_node_available("FaceRestoreModelLoader")
                    and gen.comfy_node_available("FaceRestoreCFWithModel")
                )
                # On disk but not loaded: fetched since this ComfyUI started.
                face_restore_node_state = "loaded" if loaded else ("not_loaded" if on_disk else "missing")
        except Exception:
            logger.debug("face restore status not read", exc_info=True)
        face_restore_node_available = face_restore_node_state in ("loaded", "on_disk")
        return {
            "backend_preference": self._backend_pref,
            "comfyui_running": comfyui_running,
            "comfyui_url": COMFYUI_URL,
            "comfyui_dir": COMFYUI_DIR,
            "comfyui_installed": Path(COMFYUI_DIR).exists(),
            "idle_timeout": COMFYUI_IDLE_TIMEOUT,
            "active_generations": self._active_generation_count,
            "is_generating": self.is_generating,
            "face_restore_node_available": face_restore_node_available,
            # "loaded", "on_disk" (ComfyUI stopped; loads at its next start),
            # "not_loaded" (a restart loads it) or "missing" (a start fetches it).
            "face_restore_node_state": face_restore_node_state,
            "face_restore_model_ready": face_restore_model_ready,
            "face_restore_available": face_restore_node_available and face_restore_model_ready,
        }


# ── Singleton access ──────────────────────────────────────────────────────

_router_instance: Optional[VideoGenerationRouter] = None


def get_video_router() -> VideoGenerationRouter:
    global _router_instance
    if _router_instance is None:
        _router_instance = VideoGenerationRouter()
    return _router_instance


def get_video_generator() -> VideoGenerationRouter:
    """Alias for batch_video_generator compatibility — returns the router which has generate_video()."""
    return get_video_router()
