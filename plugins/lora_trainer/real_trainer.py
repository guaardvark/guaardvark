from __future__ import annotations
import ctypes
import json
import logging
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from backend.utils.platform import (
    IS_APPLE_SILICON,
    LORA_LOAD_TIMEOUT_S,
    LORA_TRAIN_TIMEOUT_S,
)

logger = logging.getLogger(__name__)

# The step lines run_zimage_trainer prints to stderr, e.g. "step 451/1500".
_STEP_LINE = re.compile(r"\bstep (\d+)/(\d+)\b")
# ai-toolkit's tqdm bar, e.g. "  12%|█▏        | 360/3000 [12:01<1:28:10, ...".
_AITK_STEP = re.compile(r"\|\s*(\d+)/(\d+)\s*\[")


# A step save ai-toolkit wrote, e.g. "Sage_v1_000000250.safetensors".
_AITK_STEP_SAVE = re.compile(r"_(\d{9})\.safetensors$")
_CANCELLED = "Cancelled by user"
_OUT_OF_MEMORY = (
    "The GPU ran out of memory during training. Close other programs that are using "
    "the GPU, then train again."
)


def _run_fingerprint(config: dict, images: list[str], captions: list[str]) -> str:
    """Identifies a run by everything that shapes its result: the trainer config,
    each picture (path, size, modified time) and each caption."""
    import hashlib
    pictures = []
    for img in images:
        st = Path(img).stat()
        pictures.append([str(img), st.st_size, st.st_mtime_ns])
    blob = json.dumps({"config": config, "pictures": pictures, "captions": captions},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _resumable_step(save_dir: Path, job_name: str) -> int | None:
    """The step an interrupted ai-toolkit run in ``save_dir`` can continue from.

    ai-toolkit continues from the newest save it finds, and a save cut short by
    a kill is not readable, so incomplete saves are removed first. None when
    nothing whole is left. A finished final save counts as the last step.
    """
    from backend.utils.model_file_integrity import file_complete

    best: int | None = None
    for f in sorted(save_dir.glob(f"{job_name}*.safetensors")):
        if not file_complete(f):
            logger.warning("ai-toolkit: removing incomplete save %s", f.name)
            f.unlink(missing_ok=True)
            continue
        m = _AITK_STEP_SAVE.search(f.name)
        step = int(m.group(1)) if m else None
        if step is None:
            return -1  # the final save: the run only has to be collected
        best = step if best is None else max(best, step)
    return best


def _clear_run_scratch(work: Path) -> None:
    """Remove a finished run's caches and saves; keep its config and captions."""
    import shutil
    shutil.rmtree(work / "output", ignore_errors=True)
    dataset = work / "dataset"
    if dataset.is_dir():
        for entry in dataset.iterdir():
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            elif entry.suffix.lower() != ".txt":
                entry.unlink(missing_ok=True)


def _new_group_with_pdeathsig():
    """Own process group (so cancel reaches ai-toolkit's workers), dying with the worker."""
    import os
    os.setsid()
    _set_pdeathsig()


def _set_pdeathsig():
    """preexec_fn: ask the kernel to SIGKILL this daemon when its parent (the
    celery worker that spawned it) dies. The trainer daemon is a plain Popen
    child with no lifecycle link to the worker, so a worker restart/crash/recycle
    used to ORPHAN it — and an orphaned daemon keeps ~7GB of SDXL resident,
    OOMing the next training job until someone kills it by hand. PR_SET_PDEATHSIG
    closes that gap: parent gone → daemon dies → VRAM freed automatically.

    Linux-only (prctl); a silent no-op on other platforms. Runs in the forked
    child between fork() and exec(), so it must stay tiny and lock-free — a single
    libc call is safe; touching Python-level locks here is not."""
    if sys.platform != "linux":
        return
    PR_SET_PDEATHSIG = 1
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
    except Exception:
        # Best-effort: if prctl is unavailable the daemon simply behaves as before
        # (the per-job shutdown() still reaps it on normal completion).
        pass

class RealLoraTrainer:
    """Multi-base LoRA trainer daemon driver.

    - sdxl-legacy → scripts/run_trainer.py + venv-torch (PEFT UNet)
    - zimage-turbo → scripts/run_zimage_trainer.py + backend/venv (ZImagePipeline)

    Public API matches mock_trainer.train_subject_lora so lora_trainer_tasks can swap.
    """

    _PLUGIN_ROOT = Path(__file__).resolve().parent
    _REPO_ROOT = _PLUGIN_ROOT.parent.parent
    _RUNNER_SCRIPT = _PLUGIN_ROOT / "scripts" / "run_trainer.py"
    _ZIMAGE_RUNNER = _PLUGIN_ROOT / "scripts" / "run_zimage_trainer.py"
    _VENV_PYTHON = _PLUGIN_ROOT / "venv-torch" / "bin" / "python"
    _BACKEND_PYTHON = _REPO_ROOT / "backend" / "venv" / "bin" / "python"
    # ai-toolkit, for bases whose train_backend is "ai_toolkit" (scripts/setup_ai_toolkit.sh).
    _AITK_DIR = _PLUGIN_ROOT / "ai-toolkit"
    _AITK_PYTHON = _AITK_DIR / "venv" / "bin" / "python"
    # Time budgets come from backend.utils.platform's one platform flag, so the
    # daemon caps, the Celery task limits, and the reaper cutoff cannot drift
    # apart.
    _IS_APPLE_SILICON = IS_APPLE_SILICON
    _LOAD_TIMEOUT_S = LORA_LOAD_TIMEOUT_S
    _TRAIN_TIMEOUT_S = LORA_TRAIN_TIMEOUT_S

    def __init__(self):
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._loaded = False
        self._active_backend: str | None = None  # "sdxl" | "zimage"
        # Called with (step, total) for each step line the daemon logs.
        self._on_step = None
        # When the running train call last printed a step; None before the first
        # step and after the last, when saving the LoRA prints none.
        self._last_step_at: float | None = None
        # Set by cancel(); the train call in flight reports the stop as a cancel.
        self._cancel_requested = False

    @staticmethod
    def _gpu_env() -> dict:
        """Environment for the trainer subprocesses, immune to the backend's own
        CPU-forcing env poison.

        The backend sets ``CUDA_VISIBLE_DEVICES=''`` IN-PROCESS to push RAG /
        embeddings / indexing onto the CPU (see indexing_service.py,
        llama_index_local_config.py, gpu_embedding). A celery worker that has
        touched that code carries the empty value in its os.environ for the rest
        of its life — and a child spawned with the default (inherited) env would
        see ZERO GPUs (torch.cuda.device_count() == 0), which is exactly the
        "CUDA probe failed" that blocked subject 16's amend runs even on a free
        card. We force a real device for our GPU subprocess. An explicit non-empty
        value (a real multi-GPU pin) is respected; only ''/unset is repaired.

        On Apple Silicon there is no CUDA; the trainer scripts fall back to the
        MPS backend. Enable the MPS fallback env so unsupported ops degrade to
        CPU instead of hard-failing mid-training.
        """
        import os
        env = dict(os.environ)
        if not env.get("CUDA_VISIBLE_DEVICES"):  # '' or missing → the poisoned case
            env["CUDA_VISIBLE_DEVICES"] = "0"
        # Reduce VRAM fragmentation on tight 16GB cards — the OOM error message
        # explicitly recommends this when "reserved but unallocated" is large.
        # Not on ROCm or WSL (backend/utils/alloc_conf.py): on an RX 7900 XTX the
        # Z-Image run went to loss=nan from step 51 with it and stayed a number
        # without it. A value someone set is kept, with that one option turned off.
        from backend.utils.alloc_conf import VARIABLE, for_this_torch
        env[VARIABLE] = for_this_torch(env.get(VARIABLE) or "expandable_segments:True")
        # Apple Silicon: let unsupported MPS ops fall back to CPU rather than
        # raising, so LoRA training can proceed on unified memory.
        env.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        return env

    @classmethod
    def is_available(cls) -> bool:
        """True if any real train Python (venv-torch OR backend/venv) sees an
        accelerator (CUDA or Apple MPS).

        Z-Image training uses backend/venv; SDXL uses venv-torch. Either is enough
        to pick the real backend (the per-base daemon will fail clearly if its own
        python is missing). On Apple Silicon the backend/venv reports MPS (no CUDA),
        which is sufficient for the Z-Image default path.
        """
        pythons = []
        if cls._VENV_PYTHON.exists():
            pythons.append(cls._VENV_PYTHON)
        if cls._BACKEND_PYTHON.exists() and cls._BACKEND_PYTHON not in pythons:
            pythons.append(cls._BACKEND_PYTHON)
        if not pythons:
            return False

        attempts = 3
        last = ""
        for py in pythons:
            for i in range(attempts):
                try:
                    probe = subprocess.run(
                        [
                            str(py),
                            "-c",
                            "import torch, sys; "
                            "cuda = torch.cuda.is_available() and torch.cuda.device_count() > 0; "
                            "mps = hasattr(torch.backends, 'mps') and torch.backends.mps.is_available(); "
                            "ok = cuda or mps; "
                            "print('OK' if ok else 'NO'); "
                            "print((torch.cuda.get_device_name(0) if cuda else 'mps'), file=sys.stderr)",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=20,
                        env=cls._gpu_env(),
                    )
                    if probe.returncode == 0 and "OK" in probe.stdout:
                        if i:
                            logger.info(
                                "real_trainer: accelerator probe OK (%s) attempt %d/%d",
                                py, i + 1, attempts,
                            )
                        return True
                    last = f"py={py} stdout={probe.stdout.strip()!r} stderr={probe.stderr.strip()!r}"
                except Exception as e:
                    last = f"py={py} probe crashed: {e}"
                if i < attempts - 1:
                    time.sleep(2)
        logger.warning(
            "real_trainer: accelerator probe failed for all train pythons after retries: %s",
            last,
        )
        return False

    @classmethod
    def trainer_missing_message(cls, base_model_id: str | None) -> str | None:
        """Why the trainer program for this base cannot start, or None when it is
        installed. Checked before a run claims the GPU."""
        backend = cls._resolve_backend(base_model_id)
        if backend == "ai_toolkit":
            # The setup script writes the marker last; its venv is there minutes earlier.
            if not (cls._AITK_PYTHON.exists() and (cls._AITK_DIR / "run.py").exists()
                    and (cls._AITK_DIR / ".installed_commit").exists()):
                return ("ai-toolkit, the program that trains on this base, is not installed. "
                        "Press Install on the Cast page, then train again.")
        return None

    @staticmethod
    def scratch_space_message(base_model_id: str | None, output_dir: str | Path) -> str | None:
        """Why a run on this base would run out of disk, or None when there is room
        for the saves and caches its recipe declares (``scratch_mb``)."""
        import shutil
        from backend.services.media_model_registry import get_profile, train_recipe
        need_mb = int(train_recipe(base_model_id).get("scratch_mb") or 0)
        if not need_mb:
            return None
        probe = Path(output_dir)
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        try:
            free_mb = shutil.disk_usage(probe).free // (1024 * 1024)
        except OSError:
            return None
        if free_mb >= need_mb:
            return None
        name = (get_profile(base_model_id) or {}).get("name") or "This"
        return (f"{name} training needs about {need_mb / 1024:.1f} GB of free disk space for its "
                f"saves and caches, and this disk has {free_mb / 1024:.1f} GB free. "
                "Free some space, then train again.")

    def cancel(self) -> None:
        """Stop the run in flight. Its process is killed and the train call that
        is waiting on it returns a failed result that says it was cancelled."""
        if self._proc is None:
            return
        self._cancel_requested = True
        logger.info("LoRA training cancelled; stopping the trainer process")
        self._kill_proc()

    def _backend_paths(self, backend: str) -> tuple[Path, Path, str]:
        """Return (python, runner_script, load_model_id) for a train backend."""
        if backend == "zimage":
            py = self._BACKEND_PYTHON if self._BACKEND_PYTHON.exists() else self._VENV_PYTHON
            if not py.exists():
                raise RuntimeError(
                    f"Z-Image trainer needs backend/venv (diffusers ZImagePipeline); "
                    f"missing {self._BACKEND_PYTHON}"
                )
            if not self._ZIMAGE_RUNNER.exists():
                raise RuntimeError(f"Z-Image trainer script missing: {self._ZIMAGE_RUNNER}")
            return py, self._ZIMAGE_RUNNER, self._installed_base("zimage-turbo")
        # default SDXL
        if not self._VENV_PYTHON.exists():
            raise RuntimeError(f"venv-torch not found at {self._VENV_PYTHON}")
        if not self._RUNNER_SCRIPT.exists():
            raise RuntimeError(f"Trainer script missing at {self._RUNNER_SCRIPT}")
        return self._VENV_PYTHON, self._RUNNER_SCRIPT, self._installed_base("sdxl-legacy")

    @staticmethod
    def _installed_base(registry_id: str) -> str:
        """The installed base model's folder; raises with where to install it otherwise.
        Training never downloads a base model."""
        from backend.services.media_model_registry import (
            get_profile, train_base_missing_message, train_base_path,
        )
        profile = get_profile(registry_id) or {}
        missing = train_base_missing_message(profile)
        if missing:
            raise RuntimeError(missing)
        return train_base_path(profile)

    def _ensure_proc(self, backend: str = "sdxl") -> None:
        """Start (or reuse) the daemon for the requested backend. Switches kill the old one."""
        if (
            self._proc is not None
            and self._proc.poll() is None
            and self._active_backend == backend
        ):
            return

        if self._proc is not None:
            logger.info(
                "LoRA trainer switching backend %s → %s; shutting down prior daemon",
                self._active_backend, backend,
            )
            self.shutdown()

        py, runner, _load_id = self._backend_paths(backend)
        logger.info("Spawning LoRA trainer daemon (%s): %s %s", backend, py, runner)
        self._proc = subprocess.Popen(
            [str(py), "-u", str(runner)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=str(self._PLUGIN_ROOT),
            # Force a real GPU device: the worker may carry CUDA_VISIBLE_DEVICES=''
            # from the backend's CPU-forced RAG/embeddings, which the daemon would
            # otherwise inherit and train blind (or fail). See _gpu_env().
            env=self._gpu_env(),
            # Die with the worker so a restart/crash can't orphan a 7GB daemon.
            preexec_fn=_set_pdeathsig,
        )
        self._active_backend = backend
        self._loaded = False

        def _pump_stderr():
            log_file = self._PLUGIN_ROOT.parent.parent / "logs" / "lora_trainer_daemon.log"
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with open(log_file, "a") as f:
                if self._proc and self._proc.stderr:
                    for line in self._proc.stderr:
                        line = line.rstrip()
                        if line:
                            logger.info("lora_trainer daemon: %s", line)
                            f.write(line + "\n")
                            f.flush()
                            self._report_step(line)

        threading.Thread(target=_pump_stderr, daemon=True).start()

        pong = self._send({"op": "ping"}, timeout_s=10)
        if not pong.get("ok"):
            self._kill_proc()
            raise RuntimeError(f"LoRA trainer daemon ping failed: {pong}")

    def _report_step(self, line: str) -> None:
        m = _STEP_LINE.search(line)
        if not m:
            return
        self._last_step_at = time.monotonic()
        on_step = self._on_step
        if on_step is None:
            return
        try:
            on_step(int(m.group(1)), int(m.group(2)))
        except Exception as e:  # noqa: BLE001 — reporting must not stop the log pump
            logger.debug("lora_trainer: step report failed: %s", e)

    def _send(self, msg: dict, timeout_s: float) -> dict:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError("LoRA trainer daemon not running")

        line = json.dumps(msg) + "\n"
        try:
            self._proc.stdin.write(line)
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise RuntimeError(f"LoRA trainer daemon stdin closed: {e}") from e

        training = msg.get("op") == "train"
        self._last_step_at = time.monotonic()
        answered = threading.Event()
        stopped: list[str] = []
        threading.Thread(target=self._end_when_stuck, daemon=True, args=(
            answered, timeout_s, (lambda: self._last_step_at) if training else None, stopped)).start()

        response_line = self._proc.stdout.readline()
        answered.set()

        if not response_line:
            if stopped:
                raise RuntimeError(stopped[0])
            raise RuntimeError("LoRA trainer daemon closed stdout (likely crashed or timed out)")

        try:
            return json.loads(response_line)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"LoRA trainer daemon returned non-JSON: {response_line!r} ({e})") from e

    def _end_when_stuck(self, finished: threading.Event, limit_s: float, last_progress, stopped: list[str]) -> None:
        """Kill the running trainer when it passes ``limit_s``, or when ``last_progress()``
        is older than ``_TRAIN_STALL_S``. The reason goes into ``stopped``."""
        deadline = time.monotonic() + limit_s
        tick = min(30.0, self._TRAIN_STALL_S / 4)
        while not finished.wait(max(0.0, min(tick, deadline - time.monotonic()))):
            now = time.monotonic()
            if last_progress is not None and now - last_progress() > self._TRAIN_STALL_S:
                stopped.append(f"The training made no progress for {self._TRAIN_STALL_S // 60:.0f} "
                               "minutes and was stopped. Safe to retry.")
            elif now >= deadline:
                stopped.append(f"The LoRA trainer did not finish within {limit_s / 3600:.1f} hours "
                               "and was stopped.")
            else:
                continue
            logger.error("LoRA trainer: %s", stopped[0])
            self._kill_proc()
            return

    # Slack over the recipe's measured pace, for cards slower than the one it
    # was measured on. A base with no measured pace gets the platform ceiling.
    _TRAIN_PACE_SLACK = 3
    # A run without a step for this long is stuck, whether it is still reading
    # the pictures, training or saving. Z-Image and SDXL print a step every 50,
    # 5 minutes at Z-Image's measured 6 s a step, so a card nine times slower
    # still counts as working. The footer waits longer than this before it gives
    # up on a training (unified_progress_system._IDLE_LIMIT_S).
    _TRAIN_STALL_S = 45 * 60
    _TRAIN_BUDGET_FLOOR_S = 1800

    @classmethod
    def _train_budget_s(cls, registry_base: str, steps: int, resolution: int) -> int:
        """Seconds one train call may take before the daemon is killed.

        From the run's own size, so a wedged short run frees the card long
        before the platform ceiling. Apple Silicon keeps the ceiling: no pace
        was measured there.
        """
        ceiling = cls._TRAIN_TIMEOUT_S
        if cls._IS_APPLE_SILICON:
            return ceiling
        from backend.services.media_model_registry import train_recipe
        recipe = train_recipe(registry_base)
        pace = recipe.get("seconds_per_step")
        if not pace:
            return ceiling
        area = (int(resolution) / int(recipe["resolution"])) ** 2
        budget = int(cls._TRAIN_PACE_SLACK * int(steps) * float(pace) * area)
        return min(ceiling, max(cls._TRAIN_BUDGET_FLOOR_S, budget))

    @staticmethod
    def _resolve_backend(base_model_id: str | None) -> str:
        mid = (base_model_id or "sdxl-legacy").strip().lower()
        from backend.services.media_model_registry import get_profile
        if (get_profile(mid) or {}).get("train_backend") == "ai_toolkit":
            return "ai_toolkit"
        if mid in ("zimage-turbo", "zimage", "z-image-turbo", "tongyi-mai/z-image-turbo"):
            return "zimage"
        if mid in ("flux-dev", "flux"):
            return "flux"  # not implemented in-daemon yet
        return "sdxl"

    def train_subject_lora(
        self,
        *,
        subject_id: int,
        subject_name: str,
        ref_image_paths: list[str],
        output_dir: str,
        trigger_word: str | None = None,
        resolution: int = 512,
        image_prompts: list[str] | None = None,
        rank: int = 16,
        alpha: int = 16,
        learning_rate: float = 1.0e-4,
        steps: int | None = None,
        base_model_id: str | None = None,
        lora_targets: str | None = None,
        base_storage: str | None = None,
        on_step=None,
        job_id: str | None = None,
        **_,
    ) -> dict:
        # resolution is the dominant VRAM lever; run_zimage_trainer caps it to
        # what the card and the base's storage format can hold.
        resolution = max(512, (int(resolution) // 64) * 64)
        if not ref_image_paths:
            return {"status": "failed", "error": "no reference images provided"}

        token = (trigger_word or "").strip() or subject_name
        backend = self._resolve_backend(base_model_id)
        self._cancel_requested = False
        if backend == "ai_toolkit":
            from backend.services.media_model_registry import get_profile
            return self._train_ai_toolkit(
                registry_base=get_profile(base_model_id)["id"], subject_id=subject_id,
                subject_name=subject_name, token=token, ref_image_paths=ref_image_paths,
                image_prompts=image_prompts, output_dir=output_dir, resolution=resolution,
                rank=rank, alpha=alpha, learning_rate=learning_rate, steps=steps, on_step=on_step,
                job_id=job_id,
            )
        if backend == "flux":
            return {
                "status": "failed",
                "error": (
                    "FLUX character training is registered but not implemented in-process yet. "
                    "Use base_model_id=zimage-turbo (default product) or sdxl-legacy."
                ),
            }

        registry_base = "zimage-turbo" if backend == "zimage" else "sdxl-legacy"
        train_backend_name = "peft_zimage" if backend == "zimage" else "peft_sdxl"

        with self._lock:
            try:
                self._ensure_proc(backend=backend)
            except Exception as e:
                return {"status": "failed", "error": str(e)}

            # Absolute path is mandatory: daemon cwd is plugin root.
            target_dir = Path(output_dir).resolve()
            target_dir.mkdir(parents=True, exist_ok=True)
            safe_name = "".join(c if c.isalnum() else "_" for c in subject_name) or "subject"

            v = 1
            while (target_dir / f"{safe_name}_v{v}.safetensors").exists():
                v += 1
            output_path = target_dir / f"{safe_name}_v{v}.safetensors"

            _, _, load_model_id = self._backend_paths(backend)
            if not self._loaded:
                from backend.services.cast_train_adapter import adapter_path
                load_msg = {"op": "load", "model_id": load_model_id}
                train_adapter = adapter_path(registry_base)
                if train_adapter:
                    load_msg["train_adapter"] = train_adapter
                try:
                    load_resp = self._send(load_msg, timeout_s=self._LOAD_TIMEOUT_S)
                except RuntimeError:
                    if self._cancel_requested:
                        return {"status": "failed", "error": _CANCELLED, "cancelled": True}
                    raise
                if not load_resp.get("ok"):
                    return {"status": "failed", "error": load_resp.get("error", "load failed")}
                self._loaded = True

            if steps is None:
                from backend.services.media_model_registry import default_train_steps
                steps = default_train_steps(registry_base, len(ref_image_paths))
            if steps is None:
                steps = min(1500, max(400, len(ref_image_paths) * 100))
            prompts = list(image_prompts or [])
            if not prompts:
                prompts = [f"a photo of {token}"] * len(ref_image_paths)
            while len(prompts) < len(ref_image_paths):
                prompts.append(prompts[-1] if prompts else f"a photo of {token}")

            train_params = {
                "subject_id": subject_id,
                "subject_name": subject_name,
                "ref_image_paths": [str(Path(p).resolve()) for p in ref_image_paths],
                "output_path": str(output_path),
                "rank": int(rank),
                "alpha": int(alpha),
                "steps": int(steps),
                "learning_rate": float(learning_rate),
                "resolution": resolution,
                "seed": 42,
                "instance_prompt": f"a photo of {token}",
                "image_prompts": prompts[: len(ref_image_paths)],
            }
            # The script writes this sidecar the moment the LoRA file is saved,
            # before it tidies the pipeline up: a run that dies after the save
            # still leaves a usable pair (#540). It is rewritten below with what
            # the script reports.
            from backend.services.media_model_registry import lora_sidecar_payload
            train_params["sidecar"] = lora_sidecar_payload(
                subject_id=subject_id, subject_name=subject_name, trigger_word=token,
                base_model_id=registry_base, ref_count=len(ref_image_paths), steps=steps,
                extra={"train_backend": train_backend_name, "rank": rank, "alpha": alpha,
                       "job_id": job_id},
            )
            # Left out when unset so the trainer script's own defaults apply.
            if lora_targets:
                train_params["lora_targets"] = lora_targets
            if base_storage:
                train_params["base_storage"] = base_storage
            self._on_step = on_step
            try:
                train_resp = self._send(
                    {"op": "train", "params": train_params},
                    timeout_s=self._train_budget_s(registry_base, steps, resolution),
                )
            except RuntimeError:
                if self._cancel_requested:
                    return {"status": "failed", "error": _CANCELLED, "cancelled": True}
                raise
            finally:
                self._on_step = None

            # The script unloads its pipeline when keeping it would leave the
            # machine short of RAM; the next run then loads it again.
            if train_resp.get("pipeline_loaded") is False:
                self._loaded = False

            if not train_resp.get("ok"):
                return {"status": "failed", "error": train_resp.get("error", "train failed")}

            try:
                from backend.services.media_model_registry import write_lora_sidecar
                write_lora_sidecar(
                    output_path,
                    subject_id=subject_id,
                    subject_name=subject_name,
                    trigger_word=token,
                    base_model_id=registry_base,
                    ref_count=len(ref_image_paths),
                    steps=steps,
                    mock=False,
                    extra={
                        "train_backend": train_backend_name,
                        # The trainer may cap the resolution to fit the card; record what it used.
                        "resolution": int(train_resp.get("resolution") or resolution),
                        "rank": rank,
                        "alpha": alpha,
                        "lora_targets": train_resp.get("lora_targets") or lora_targets,
                        "base_storage": train_resp.get("base_storage") or base_storage,
                        "train_adapter": train_resp.get("train_adapter"),
                        "job_id": job_id,
                    },
                )
            except Exception as e:
                logger.warning("write_lora_sidecar failed (%s); writing minimal sidecar", e)
                sidecar = output_path.with_suffix(".json")
                sidecar.write_text(json.dumps({
                    "subject_id": subject_id,
                    "subject_name": subject_name,
                    "trigger_word": token,
                    "base_model_id": registry_base,
                    "lora_format": "zimage" if backend == "zimage" else "kohya_sdxl",
                    "instance_prompt": f"a photo of {token}",
                    "ref_count": len(ref_image_paths),
                    "mock": False,
                    "steps": steps,
                    "schema_version": 2,
                }))

            if not output_path.is_file() or output_path.stat().st_size < 1024:
                return {
                    "status": "failed",
                    "error": f"trainer reported ok but LoRA file missing/tiny: {output_path}",
                }

            return {
                "status": "ok",
                "lora_path": str(output_path),
                "lora_version": v,
                "base_model_id": registry_base,
                "resolution": int(train_resp.get("resolution") or resolution),
            }

    def _train_ai_toolkit(
        self, *, registry_base: str, subject_id: int, subject_name: str, token: str,
        ref_image_paths: list[str], image_prompts: list[str] | None, output_dir: str,
        resolution: int, rank: int, alpha: int, learning_rate: float, steps: int | None,
        on_step=None, job_id: str | None = None,
    ) -> dict:
        """Train a character LoRA with ai-toolkit and write it with its sidecar.

        The base's registry entry declares the run (``ai_toolkit``): the model
        class and its settings, and how captions are written (an Ideogram 4
        caption holding the Cast caption as written, or the Cast caption as it
        is). The run reads the installed weights from disk with Hugging Face
        offline and its own sampling off. One run at a time; its process is
        ended on cancel or timeout.

        The run saves every ``save_every_steps`` of the base's recipe. A run that
        was interrupted continues from its last save when the pictures, captions
        and settings are the same; its saves and caches are removed once the
        LoRA is in place.
        """
        import shutil

        import yaml

        from backend.services.ideogram_caption import to_caption
        from backend.services.media_model_registry import default_train_steps, write_lora_sidecar

        run_py = self._AITK_DIR / "run.py"
        not_installed = self.trainer_missing_message(registry_base)
        if not_installed:
            return {"status": "failed", "error": not_installed}
        try:
            self._installed_base(registry_base)
        except RuntimeError as e:
            return {"status": "failed", "error": str(e)}
        from backend.services.media_model_registry import ai_toolkit_model, get_profile, train_recipe
        profile = get_profile(registry_base) or {}
        spec = profile.get("ai_toolkit") or {}
        model_block = ai_toolkit_model(profile)
        recipe = train_recipe(registry_base)
        # Share of the transformer's layers kept in system RAM and streamed in.
        offload = float(recipe.get("layer_offloading_percent") or 0)
        try:
            commit = (self._AITK_DIR / ".installed_commit").read_text().strip()
        except OSError:
            commit = None

        with self._lock:
            target_dir = Path(output_dir).resolve()
            target_dir.mkdir(parents=True, exist_ok=True)
            no_room = self.scratch_space_message(registry_base, target_dir)
            if no_room:
                return {"status": "failed", "error": no_room}
            safe_name = "".join(c if c.isalnum() else "_" for c in subject_name) or "subject"
            v = 1
            while (target_dir / f"{safe_name}_v{v}.safetensors").exists():
                v += 1
            output_path = target_dir / f"{safe_name}_v{v}.safetensors"
            job_name = f"{safe_name}_v{v}"
            work = target_dir / "_ai_toolkit" / job_name
            dataset = work / "dataset"
            save_dir = work / "output" / job_name

            images = [str(Path(p).resolve()) for p in ref_image_paths]
            prompts = list(image_prompts or [])
            while len(prompts) < len(images):
                prompts.append(prompts[-1] if prompts else f"a photo of {token}")
            captions = prompts[: len(images)]
            if spec.get("caption_format") == "ideogram4":
                captions = [to_caption(c) for c in captions]

            if steps is None:
                steps = default_train_steps(registry_base, len(images)) or 2000
            steps = int(steps)
            # A save every so many steps lets an interrupted run continue; two are
            # kept because a save cut short by a kill cannot be read.
            save_every = int(recipe.get("save_every_steps") or 0) or steps
            buckets = sorted({r for r in (512, 768, int(resolution)) if r <= int(resolution)})
            config = {"job": "extension", "config": {"name": job_name, "process": [{
                "type": "sd_trainer",
                "training_folder": str(work / "output"),
                "device": "cuda:0",
                "network": {"type": "lora", "linear": int(rank), "linear_alpha": int(alpha),
                            **({"network_kwargs": spec["network_kwargs"]} if spec.get("network_kwargs") else {})},
                "save": {"dtype": "float16", "save_every": save_every, "max_step_saves_to_keep": 2},
                "datasets": [{
                    "folder_path": str(dataset), "caption_ext": "txt", "caption_dropout_rate": 0.05,
                    "shuffle_tokens": False, "cache_latents_to_disk": True, "resolution": buckets,
                }],
                "train": {
                    "batch_size": 1, "steps": steps, "gradient_accumulation": 1,
                    "train_unet": True, "train_text_encoder": False, "gradient_checkpointing": True,
                    "noise_scheduler": "flowmatch", "optimizer": "adamw8bit", "lr": float(learning_rate),
                    "dtype": "bf16", "cache_text_embeddings": True, "disable_sampling": True,
                    **(spec.get("train") or {}),
                },
                "model": {
                    **model_block,
                    **({"layer_offloading": True, "layer_offloading_transformer_percent": offload,
                        "layer_offloading_text_encoder_percent": 1.0} if offload else {}),
                },
            }]}, "meta": {"name": "[name]", "version": "1.0"}}

            # An interrupted run with the same pictures, captions and settings
            # continues from its last save; anything else starts clean.
            try:
                fingerprint = _run_fingerprint({"config": config, "ai_toolkit": commit}, images, captions)
            except OSError as e:
                return {"status": "failed", "error": f"a training picture could not be read: {e}"}
            run_file = work / "run.json"
            resume_step: int | None = None
            if work.exists():
                try:
                    same = json.loads(run_file.read_text(encoding="utf-8")).get("fingerprint") == fingerprint
                except (OSError, ValueError):
                    same = False
                if same and save_dir.is_dir():
                    resume_step = _resumable_step(save_dir, job_name)
                if resume_step is None:
                    shutil.rmtree(work)
            if resume_step is None:
                dataset.mkdir(parents=True)
                for i, (src, caption) in enumerate(zip(images, captions)):
                    (dataset / f"{i:03d}{Path(src).suffix.lower()}").symlink_to(src)
                    (dataset / f"{i:03d}.txt").write_text(caption, encoding="utf-8")
                run_file.write_text(json.dumps({
                    "fingerprint": fingerprint, "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                }), encoding="utf-8")
            config_path = work / "config.yaml"
            config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
            finished_earlier = resume_step == -1
            start_step = max(0, resume_step or 0)
            produced = save_dir / f"{job_name}.safetensors"
            log_file = self._REPO_ROOT / "logs" / "lora_trainer_ai_toolkit.log"
            log_file.parent.mkdir(parents=True, exist_ok=True)

            if finished_earlier:
                logger.info("ai-toolkit LoRA training: %s finished in an earlier run; collecting it", job_name)
            else:
                failure = self._run_ai_toolkit(
                    run_py=run_py, config_path=config_path, job_name=job_name, log_file=log_file,
                    steps=steps, start_step=start_step, picture_count=len(images),
                    budget=self._train_budget_s(registry_base, steps - start_step, int(resolution)),
                    can_resume=save_every < steps, on_step=on_step,
                )
                if failure:
                    return failure
            if not produced.is_file() or produced.stat().st_size < 1024:
                return {"status": "failed", "error": f"ai-toolkit finished but wrote no LoRA at {produced}"}
            # Renders pick a LoRA up by its final name, so it appears there whole.
            part = output_path.with_name(output_path.name + ".part")
            shutil.copy2(produced, part)
            part.replace(output_path)
            try:
                write_lora_sidecar(
                    output_path, subject_id=subject_id, subject_name=subject_name, trigger_word=token,
                    base_model_id=registry_base, ref_count=len(images), steps=steps, mock=False,
                    extra={"train_backend": "ai_toolkit", "resolution": int(resolution), "resolutions": buckets,
                           "rank": int(rank), "alpha": int(alpha), "ai_toolkit_commit": commit,
                           "job_id": job_id},
                )
            except Exception as e:  # noqa: BLE001 - hours of training must not be lost to a sidecar
                logger.warning("write_lora_sidecar failed (%s); writing minimal sidecar", e)
                output_path.with_suffix(".json").write_text(json.dumps({
                    "subject_id": subject_id, "subject_name": subject_name, "trigger_word": token,
                    "base_model_id": registry_base, "lora_format": profile.get("lora_format"),
                    "ref_count": len(images), "mock": False, "steps": steps, "schema_version": 2,
                }))
            _clear_run_scratch(work)
            return {
                "status": "ok",
                "lora_path": str(output_path),
                "lora_version": v,
                "base_model_id": registry_base,
                "resolution": int(resolution),
                "resumed_from_step": start_step or None,
            }

    def _run_ai_toolkit(
        self, *, run_py: Path, config_path: Path, job_name: str, log_file: Path, steps: int,
        start_step: int, picture_count: int, budget: int, can_resume: bool, on_step=None,
    ) -> dict | None:
        """Run ai-toolkit on a written config. None on success, else the failed result."""
        env = self._gpu_env()
        # The worker's PYTHONPATH holds the Guaardvark checkout, whose own
        # extensions/ package would shadow ai-toolkit's extensions/.
        env["PYTHONPATH"] = str(self._AITK_DIR)
        env.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                    "HF_HUB_DISABLE_TELEMETRY": "1", "DISABLE_TELEMETRY": "1", "WANDB_MODE": "disabled"})
        logger.info("ai-toolkit LoRA training: %s, %d pictures, %d steps%s", job_name, picture_count, steps,
                    f", continuing from step {start_step}" if start_step else "")
        self._proc = subprocess.Popen(
            [str(self._AITK_PYTHON), "-u", str(run_py), str(config_path)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            cwd=str(self._AITK_DIR), env=env, preexec_fn=_new_group_with_pdeathsig,
        )
        self._active_backend = "ai_toolkit"
        proc = self._proc
        finished = threading.Event()
        stopped: list[str] = []
        # Any line counts: it prints while it loads and caches, before its first step.
        last_line = [time.monotonic()]
        threading.Thread(target=self._end_when_stuck, daemon=True,
                         args=(finished, budget, lambda: last_line[0], stopped)).start()
        tail: list[str] = []
        last_step = start_step
        try:
            with open(log_file, "a", encoding="utf-8") as log:
                log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {job_name}"
                          f"{f' (from step {start_step})' if start_step else ''} ===\n")
                for line in proc.stdout:
                    last_line[0] = time.monotonic()
                    line = line.rstrip()
                    if not line:
                        continue
                    m = _AITK_STEP.search(line)
                    if m and int(m.group(2)) == steps:
                        step = int(m.group(1))
                        if step != last_step:
                            last_step = step
                            if step % 10 == 0 or step == steps:
                                log.write(line + "\n")
                                log.flush()
                            if on_step is not None:
                                try:
                                    on_step(step, steps)
                                except Exception as e:  # noqa: BLE001 - reporting must not stop the run
                                    logger.debug("ai-toolkit step report failed: %s", e)
                        continue
                    log.write(line + "\n")
                    log.flush()
                    tail = (tail + [line])[-20:]
            rc = proc.wait()
        finally:
            finished.set()
            if self._proc is proc:
                self._proc = None
                self._active_backend = None

        if self._cancel_requested:
            return {"status": "failed", "error": _CANCELLED, "cancelled": True}
        again = (" Train again to continue from the last save instead of from the start."
                 if can_resume and last_step > start_step else "")
        if stopped:
            return {"status": "failed", "error": (
                f"{stopped[0].removesuffix(' Safe to retry.')} It had reached step {last_step} of {steps}.{again}")}
        if rc != 0:
            if any("out of memory" in ln.lower() for ln in tail):
                return {"status": "failed", "error": _OUT_OF_MEMORY + again}
            # The exception line says what went wrong; a traceback's tail is file paths.
            cause = next((ln.strip() for ln in reversed(tail)
                          if re.match(r"^\s*[A-Za-z_.]*(Error|Exception)\b.*:", ln)), None)
            return {"status": "failed",
                    "error": "ai-toolkit training failed: " + (cause or " | ".join(tail[-3:])) + again}
        return None

    def shutdown(self) -> None:
        if self._proc is None:
            return
        if self._active_backend == "ai_toolkit":
            self._kill_proc()
            self._active_backend = None
            logger.info("ai-toolkit training stopped")
            return
        try:
            self._send({"op": "shutdown"}, timeout_s=15)
        except Exception as e:
            logger.warning("LoRA trainer daemon graceful shutdown failed (%s); killing", e)
        try:
            self._proc.wait(timeout=10)
        except (subprocess.TimeoutExpired, AttributeError):
            self._kill_proc()
        self._proc = None
        self._loaded = False
        self._active_backend = None
        logger.info("LoRA trainer daemon stopped")

    def _kill_proc(self) -> None:
        if self._proc is None:
            return
        if self._active_backend == "ai_toolkit":
            import os
            try:
                os.killpg(self._proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        try:
            self._proc.kill()
            self._proc.wait(timeout=5)
        except Exception:
            pass
        self._proc = None
        self._loaded = False

_TRAINER = RealLoraTrainer()
