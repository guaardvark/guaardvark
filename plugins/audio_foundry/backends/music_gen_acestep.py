"""ACE-Step music generation backend (StepFun, Apache 2.0).

Full-song generation with vocals + instrumental from a style prompt + lyrics.
~3.5B params, ~10 GB VRAM at fp16 — the heaviest backend in the plugin.

ACE-Step pins transformers==4.50.0 and accelerate==1.6.0, which conflicts
with the voice backends (transformers 5.x) in the main audio_foundry venv.
The two cannot coexist in one Python environment, so ACE-Step lives in a
sibling venv (`plugins/audio_foundry/venv-music/`) and we drive it via a
long-lived subprocess.

This file IS the in-process AudioBackend implementation that the dispatcher
sees. Internally it spawns scripts/run_acestep.py with the music venv's
python and talks to it over JSON-line stdin/stdout. From the outside, the
contract (load/generate/unload/is_loaded) is identical to every other backend.
"""
from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from backends.base import (
    AudioBackend, GenerationCancelled, GenerationResult, chosen_seed, load_cancel_event, raise_if_cancelled,
)
from backends.hub_weights import require_hub_files

logger = logging.getLogger(__name__)

# Plugin root: plugins/audio_foundry/  (this file is plugins/audio_foundry/backends/)
_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_RUNNER_SCRIPT = _PLUGIN_ROOT / "scripts" / "run_acestep.py"
_MUSIC_VENV_PYTHON = _PLUGIN_ROOT / "venv-music" / "bin" / "python"
# Every file ACE-Step reads; the daemon and the Install probe use the same list.
_REQUIRED_FILES = _PLUGIN_ROOT / "backends" / "acestep_files.json"

# Default load timeout — first run pulls ~10 GB of weights from HF, which
# can take several minutes on first cold start. After warm cache, ~30s.
_LOAD_TIMEOUT_S = 900
# Per-generate timeout — covers a 4-minute song at production step count.
_GENERATE_TIMEOUT_S = 600
# How often a waiting command looks for a cancel or an overrun.
_WATCH_POLL_S = 0.25


class ACEStepBackend(AudioBackend):
    """ACE-Step v1 3.5B — full songs with vocals. Driven via subprocess."""

    name = "ace_step_v1_3.5b"
    vram_mb_estimate = 10000
    # 10 GB on a 16 GB card leaves no room for an 8 GB Ollama model to stay
    # resident — Ollama plus ACE-Step's working set OOMs even when individual
    # estimates fit. Mark exclusive so the orchestrator nukes everything else
    # (including Ollama via keep_alive=0) before we load.
    requires_exclusive_vram = True

    MODEL_ID = "ACE-Step/ACE-Step-v1-3.5B"
    # Names the daemon in log lines and errors; subclasses driving another runner set their own.
    daemon_label = "ACE-Step"

    def __init__(
        self,
        output_root: Path,
        sample_rate: int = 44100,
        max_duration_s: float = 240.0,
        steps: int = 60,
        # 7.5, the value config.yaml ships. ACE-Step's own default is 15, but 15
        # measured no better on 2026-10-03 (30 s clips, 60 steps, three seeds): style
        # match to the prompt (CLAP) was the same, country/folk similarity slightly
        # higher, and on plain-English prompts it sang more stray words. The country/folk
        # drift is fixed by sending "[instrumental]" for instrumentals (run_acestep.py).
        guidance_scale: float = 7.5,
    ) -> None:
        self._output_root = Path(output_root)
        self._sample_rate = int(sample_rate)
        self._max_duration_s = float(max_duration_s)
        self._steps = int(steps)
        self._guidance_scale = float(guidance_scale)
        self._proc: subprocess.Popen | None = None
        self._stderr_thread: threading.Thread | None = None
        # Set while generate() runs for a job that can be cancelled.
        self._cancel_event: Any = None

    @property
    def is_loaded(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def load(self) -> None:
        if self.is_loaded:
            return

        # A partial Install refuses here, before a daemon or a 10 GB load starts.
        required = json.loads(_REQUIRED_FILES.read_text(encoding="utf-8"))
        require_hub_files(required["hf_repo"], required["files"], "ACE-Step music")

        if not _MUSIC_VENV_PYTHON.exists():
            raise RuntimeError(
                f"ACE-Step venv not found at {_MUSIC_VENV_PYTHON}. "
                "Run plugins/audio_foundry/scripts/start.sh once to bootstrap it."
            )
        if not _RUNNER_SCRIPT.exists():
            raise RuntimeError(f"ACE-Step runner script missing at {_RUNNER_SCRIPT}")

        self._start_daemon(_MUSIC_VENV_PYTHON, _RUNNER_SCRIPT)

        # Send the load — this is the slow one (model download + GPU load).
        load_response = self._send(
            {"op": "load", "model_id": self.MODEL_ID},
            timeout_s=_LOAD_TIMEOUT_S,
        )
        if not load_response.get("ok"):
            err = load_response.get("error", "<no error>")
            self._kill_proc()
            raise RuntimeError(f"ACE-Step load failed: {err}")

        logger.info("ACE-Step daemon ready (model=%s)", self.MODEL_ID)

    def unload(self) -> None:
        if not self.is_loaded:
            self._proc = None
            return

        try:
            # Best-effort graceful shutdown — give the daemon a chance to
            # release VRAM cleanly before we pull the rug.
            self._send({"op": "shutdown"}, timeout_s=15)
        except Exception as e:
            logger.warning("%s graceful shutdown failed (%s); killing", self.daemon_label, e)

        try:
            self._proc.wait(timeout=10)  # type: ignore[union-attr]
        except (subprocess.TimeoutExpired, AttributeError):
            self._kill_proc()

        self._proc = None
        logger.info("%s daemon stopped", self.daemon_label)

    def generate(self, **params: Any) -> GenerationResult:
        """Render one piece. A cancel ends the daemon, which answers nothing
        until the piece is finished; the next job starts it again."""
        self._cancel_event = params.get("cancel_event")
        try:
            return self._render(**params)
        finally:
            self._cancel_event = None

    def _render(self, **params: Any) -> GenerationResult:
        if not self.is_loaded:
            raise RuntimeError("ACE-Step not loaded; dispatcher should call load() first")

        style_prompt: str = params["style_prompt"]
        negative_prompt: str | None = params.get("negative_prompt")
        lyrics: str | None = params.get("lyrics")
        instrumental_only = bool(params.get("instrumental_only", False))
        duration_s = min(float(params.get("duration_s", 60.0)), self._max_duration_s)
        requested_seed = params.get("seed")
        seed = chosen_seed(requested_seed)
        requested_format = params.get("output_format", "wav")

        self._output_root.mkdir(parents=True, exist_ok=True)
        asset_id = uuid.uuid4().hex
        wav_path = self._output_root / f"{asset_id}.wav"

        gen_payload = {
            "op": "generate",
            "params": {
                "style_prompt": style_prompt,
                "negative_prompt": negative_prompt or "",
                "lyrics": lyrics or "",
                "instrumental_only": instrumental_only,
                "duration_s": duration_s,
                "steps": self._steps,
                "guidance_scale": self._guidance_scale,
                "sample_rate": self._sample_rate,
                "seed": seed,
                "out_path": str(wav_path),
            },
        }

        t0 = time.monotonic()
        result = self._send(gen_payload, timeout_s=_GENERATE_TIMEOUT_S)
        gen_seconds = time.monotonic() - t0

        if not result.get("ok"):
            err = result.get("error", "<no error>")
            tb = result.get("traceback")
            if tb:
                # Log the daemon's full traceback at ERROR so it's visible in
                # logs/audio_foundry.log even if uvicorn's stderr capture
                # ate the daemon's own _eprint output.
                logger.error("ACE-Step daemon traceback:\n%s", tb)
            raise RuntimeError(f"ACE-Step generate failed: {err}")

        actual_duration = float(result["duration_s"])
        # The file's own rate (ACE-Step v1 writes 48 kHz), not the configured one.
        actual_sample_rate = int(result.get("sample_rate") or self._sample_rate)

        final_path = self.post_process(wav_path, output_format=requested_format)
        actual_format = final_path.suffix.lstrip(".").lower()

        logger.info(
            "ACE-Step wrote %s — %.2fs audio in %.1fs wall",
            final_path, actual_duration, gen_seconds,
        )

        return GenerationResult(
            path=final_path.resolve(),
            duration_s=actual_duration,
            sample_rate=actual_sample_rate,
            meta={
                "backend": self.name,
                "model": self.MODEL_ID,
                "style_prompt": style_prompt,
                "negative_prompt": negative_prompt or "",
                "negative_prompt_applied": False,
                "lyrics": lyrics or "",
                "instrumental_only": instrumental_only,
                "requested_duration_s": duration_s,
                "steps": self._steps,
                "guidance_scale": self._guidance_scale,
                "seed": seed,
                "requested_seed": requested_seed,
                "requested_output_format": requested_format,
                "actual_output_format": actual_format,
                "generation_seconds": round(gen_seconds, 2),
            },
        )

    # ----- subprocess plumbing -----

    def _start_daemon(self, python: Path, script: Path, env: dict[str, str] | None = None) -> None:
        """Spawn ``python -u script`` as the JSON-line daemon and check it answers a ping.

        ``env`` replaces the inherited environment when given.
        """
        logger.info("Spawning %s daemon: %s %s", self.daemon_label, python, script)
        # encoding pinned: the service often runs without a locale (LANG
        # unset), where text-mode pipes default to ascii — ACE-Step's tqdm
        # progress bars emit UTF-8 box characters, which killed the stderr
        # pump thread with UnicodeDecodeError and hung the request.
        self._proc = subprocess.Popen(
            [str(python), "-u", str(script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            cwd=str(_PLUGIN_ROOT),
            env=env,
        )

        # Forward daemon stderr to our logger on a background thread so its
        # progress output (download bars, model-load messages) shows up in
        # logs/audio_foundry.log alongside everything else.
        self._stderr_thread = threading.Thread(
            target=self._pump_stderr, daemon=True
        )
        self._stderr_thread.start()

        # Quick sanity ping before sending the heavy load command.
        pong = self._send({"op": "ping"})
        if not pong.get("ok"):
            self._kill_proc()
            raise RuntimeError(f"{self.daemon_label} daemon ping failed: {pong}")

    def _send(self, command: dict[str, Any], timeout_s: float = 30) -> dict[str, Any]:
        """Send one JSON command, read one JSON response. Synchronous.

        Raises GenerationCancelled, with the daemon ended and the command's
        output file removed, when the running job is cancelled meanwhile."""
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError(f"{self.daemon_label} daemon not running")

        cancel_event = None if command.get("op") == "shutdown" else self._cancel_event or load_cancel_event()
        raise_if_cancelled(cancel_event, f"before {command.get('op')}")
        line = json.dumps(command) + "\n"
        try:
            self._proc.stdin.write(line)
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise RuntimeError(f"{self.daemon_label} daemon stdin closed: {e}") from e

        # Read one line back, with a timeout to avoid hangs if the daemon
        # silently dies. readline() doesn't accept a timeout on its own, so
        # we use a watchdog thread that kills the process on overrun or on a
        # cancel — the readline then returns "" and we surface a clean error.
        answered = threading.Event()
        cancelled = threading.Event()
        deadline = time.monotonic() + timeout_s

        def _watchdog() -> None:
            while not answered.wait(_WATCH_POLL_S):
                if cancel_event is not None and cancel_event.is_set():
                    logger.info("%s job cancelled; ending the daemon", self.daemon_label)
                    cancelled.set()
                elif time.monotonic() < deadline:
                    continue
                else:
                    logger.error("%s daemon timed out after %ss; killing", self.daemon_label, timeout_s)
                self._kill_proc()
                return

        wd = threading.Thread(target=_watchdog, daemon=True)
        wd.start()

        response_line = self._proc.stdout.readline()
        answered.set()
        # A kill in progress has to be reaped before is_loaded can be trusted.
        wd.join()

        if cancelled.is_set():
            out_path = (command.get("params") or {}).get("out_path")
            if out_path:
                Path(out_path).unlink(missing_ok=True)
            raise GenerationCancelled(f"cancelled during {command.get('op')}")
        if not response_line:
            raise RuntimeError(f"{self.daemon_label} daemon closed stdout (likely crashed or timed out)")

        try:
            return json.loads(response_line)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"{self.daemon_label} daemon returned non-JSON: {response_line!r} ({e})") from e

    def _pump_stderr(self) -> None:
        """Drain the daemon's stderr to our logger on a background thread."""
        if self._proc is None or self._proc.stderr is None:
            return
        for line in self._proc.stderr:
            line = line.rstrip()
            if line:
                logger.info("%s: %s", self.daemon_label, line)

    def _kill_proc(self) -> None:
        if self._proc is None:
            return
        try:
            self._proc.kill()
            self._proc.wait(timeout=5)
        except Exception:
            pass
