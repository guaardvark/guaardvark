"""Stable Audio 3 Medium: instrumentals, ambience and sound effects up to 330 s.

An optional model beside Stable Audio Open 1.0. Until it is installed every FX
request goes to SAO; once installed the backend's catalog makes it the default
(backend/services/audio_foundry_models.py). A request picks it with
``model: "stable-audio-3-medium"`` (backends/audio_fx.py routes).

stable-audio-3 pins torch 2.7.1 and needs a flash-attention wheel built for that
torch; the plugin venv runs a newer torch, so it runs in its own venv
(plugins/audio_foundry/venv-sa3/, built only by Install in Audio Studio → Manage
models) as a JSON-line subprocess, scripts/run_sa3.py. The subprocess plumbing is
ACEStepBackend's.

Steps, guidance, the longest piece and the VRAM reserve are declared in
backends/stable_audio3_files.json with what each was measured against.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any

from backends.base import GenerationResult, chosen_seed
from backends.hub_weights import INSTALL_HINT, WeightsNotInstalled
from backends.music_gen_acestep import ACEStepBackend

logger = logging.getLogger(__name__)

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_REPO_ROOT = _PLUGIN_ROOT.parent.parent
_RUNNER_SCRIPT = _PLUGIN_ROOT / "scripts" / "run_sa3.py"
# Which torch build serves which card; setup_sa3.sh chose with the same file.
_TORCH_BUILD_SCRIPT = _PLUGIN_ROOT / "scripts" / "sa3_torch_build.py"
# Weights location, pinned revisions, limits and the environment name; the Install
# flow (backend/services/audio_foundry_models.py) reads the same file.
CATALOG = _PLUGIN_ROOT / "backends" / "stable_audio3_files.json"

_LOAD_TIMEOUT_S = 300
_GENERATE_TIMEOUT_S = 600


def load_catalog() -> dict[str, Any]:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def environment_python(cat: dict[str, Any]) -> Path:
    return _PLUGIN_ROOT / cat["environment"] / "bin" / "python"


def _read_marker(cat: dict[str, Any]) -> str | None:
    try:
        return (_PLUGIN_ROOT / cat["environment"] / cat["environment_marker"]).read_text(encoding="utf-8")
    except OSError:
        return None


def environment_ready(cat: dict[str, Any]) -> bool:
    """The venv exists and was built from the pinned source commit."""
    text = _read_marker(cat)
    if not text or not text.strip():
        return False
    # The first line is the commit; the torch build it chose follows.
    built_from = text.strip().splitlines()[0].strip()
    return environment_python(cat).exists() and built_from == cat["source"]["commit"]


def _torch_build() -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location("sa3_torch_build", _TORCH_BUILD_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def environment_card_note(cat: dict[str, Any]) -> str | None:
    """Why the built environment's torch cannot run on the cards here, or None. The
    backend's model list says the same (backend/services/audio_foundry_models.py)."""
    text = _read_marker(cat)
    if text is None:
        return None
    tb = _torch_build()
    caps = tb.gpu_caps()
    fit = tb.card_fit(cat, tb.read_marker(text), caps)
    if fit == "other_card":
        return "Stable Audio 3 Medium was installed for a different graphics card; reinstall it from Manage models."
    if fit == "unsupported":
        shown = ", ".join(f"{a}.{b}" for a, b in caps)
        return f"Stable Audio 3 Medium has no build for the graphics card in this machine (compute capability {shown})."
    return None


def missing_weights(cat: dict[str, Any]) -> list[str]:
    """Files of the catalog that are absent from the checkpoints folder or cut short."""
    from backends.model_file_integrity import file_complete

    checkpoints = _REPO_ROOT / cat["local_dir"] / "checkpoints"
    return [f for f in cat["files"] if not file_complete(checkpoints / f)]


class StableAudio3Backend(ACEStepBackend):
    """Stable Audio 3 Medium via subprocess."""

    name = "stable_audio_3_medium"
    daemon_label = "Stable Audio 3"
    MODEL_ID = "stabilityai/stable-audio-3-medium"
    vram_mb_estimate = int(load_catalog()["vram"]["reserve_mb"])
    # About 9 GB on a 16 GB card does not fit beside a resident chat model, and the
    # chat keep-ready pass loads one again within ~30 s unless a slot holds the card.
    requires_exclusive_vram = True

    def __init__(self, output_root: Path) -> None:
        cat = load_catalog()
        super().__init__(output_root=output_root, max_duration_s=float(cat["limits"]["max_duration_s"]))
        self._single_take_max_s = float(cat["limits"]["single_take_max_s"])
        self._steps = int(cat["generation"]["steps"])
        self._cfg_scale = float(cat["generation"]["cfg_scale"])
        self._license = cat["license"]["name"]
        self._revision = cat["hf_revision"]
        self._availability: tuple[bool, str | None] | None = None

    def availability(self) -> tuple[bool, str | None]:
        # The sidecar's own torch answers whether there is a CUDA device; the
        # model itself runs in venv-sa3.
        if self._availability is None:
            try:
                import torch
            except Exception as e:
                self._availability = (False, f"PyTorch unavailable: {e}")
            else:
                self._availability = (True, None) if torch.cuda.is_available() else (
                    False, "Stable Audio 3 Medium requires an NVIDIA GPU with CUDA — none was detected.")
        return self._availability

    def load(self) -> None:
        if self.is_loaded:
            return

        available, reason = self.availability()
        if not available:
            raise RuntimeError(reason)
        cat = load_catalog()
        if not environment_ready(cat):
            raise WeightsNotInstalled(
                f"Stable Audio 3 Medium's Python environment ({cat['environment']}) is not built. {INSTALL_HINT}"
            )
        card_note = environment_card_note(cat)
        if card_note:
            raise WeightsNotInstalled(card_note)
        missing = missing_weights(cat)
        if missing:
            raise WeightsNotInstalled(
                f"Stable Audio 3 Medium weights are not on this machine (missing {missing[0]}). {INSTALL_HINT}"
            )

        # The plugin root on PYTHONPATH would put its own packages ahead of stable-audio-3's.
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
        self._start_daemon(environment_python(cat), _RUNNER_SCRIPT, env=env)

        response = self._send({"op": "load"}, timeout_s=_LOAD_TIMEOUT_S)
        if not response.get("ok"):
            err = response.get("error", "<no error>")
            self._kill_proc()
            raise RuntimeError(f"Stable Audio 3 load failed: {err}")
        logger.info("Stable Audio 3 daemon ready (model=%s)", self.MODEL_ID)

    def generate(self, **params: Any) -> GenerationResult:
        if not self.is_loaded:
            raise RuntimeError("Stable Audio 3 not loaded; dispatcher should call load() first")

        prompt: str = params["prompt"]
        duration_s = min(float(params.get("duration_s", 10.0)), self._max_duration_s)
        requested_seed = params.get("seed")
        seed = chosen_seed(requested_seed)
        requested_format = params.get("output_format", "wav")

        self._output_root.mkdir(parents=True, exist_ok=True)
        wav_path = self._output_root / f"{uuid.uuid4().hex}.wav"

        t0 = time.monotonic()
        result = self._send(
            {
                "op": "generate",
                "params": {
                    "prompt": prompt,
                    "duration_s": duration_s,
                    "seed": seed,
                    "steps": self._steps,
                    "cfg_scale": self._cfg_scale,
                    "single_take_max_s": self._single_take_max_s,
                    "out_path": str(wav_path),
                },
            },
            timeout_s=_GENERATE_TIMEOUT_S,
        )
        gen_seconds = time.monotonic() - t0

        if not result.get("ok"):
            if result.get("traceback"):
                logger.error("Stable Audio 3 daemon traceback:\n%s", result["traceback"])
            wav_path.unlink(missing_ok=True)
            raise RuntimeError(f"Stable Audio 3 generate failed: {result.get('error', '<no error>')}")

        try:
            final_path = self.post_process(wav_path, output_format=requested_format)
        except Exception:
            wav_path.unlink(missing_ok=True)
            raise
        if final_path != wav_path:
            wav_path.unlink(missing_ok=True)
        logger.info(
            "Stable Audio 3 wrote %s — %.2fs audio in %.1fs wall",
            final_path, float(result["duration_s"]), gen_seconds,
        )

        return GenerationResult(
            path=final_path.resolve(),
            duration_s=float(result["duration_s"]),
            sample_rate=int(result["sample_rate"]),
            meta={
                "backend": self.name,
                "model": self.MODEL_ID,
                "model_revision": self._revision,
                "license": self._license,
                "prompt": prompt,
                "steps": self._steps,
                "cfg_scale": self._cfg_scale,
                "requested_duration_s": duration_s,
                # One entry per pass; a second one continued the first past its end.
                "takes": result.get("takes") or [],
                "seed": int(result.get("seed", seed)),
                "requested_seed": requested_seed,
                "requested_output_format": requested_format,
                "actual_output_format": final_path.suffix.lstrip(".").lower(),
                "generation_seconds": round(gen_seconds, 2),
            },
        )
