"""Chatterbox Turbo (Resemble AI, MIT): fast English TTS with native reactions.

Optional model with its own Install in Audio Studio -> Manage models. Its
files sit in a plain folder at a pinned revision, named in
chatterbox_turbo_files.json, and are loaded via ``from_local`` with zero
runtime network access.

Unlike Standard Chatterbox, Turbo natively supports paralinguistic sound tags
([laugh], [chuckle], [sigh], [gasp], [cough], [sniff], [clear throat],
[groan], [shush]), does not accept exaggeration or cfg_weight, is English-only,
and requires reference clips longer than 5 seconds.
"""
from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from backends.hub_weights import INSTALL_HINT, WeightsNotInstalled
from backends.import_failure import import_failure
from backends.voice_gen_chatterbox import ChatterboxBackend

logger = logging.getLogger(__name__)

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_REPO_ROOT = _PLUGIN_ROOT.parent.parent
CATALOG = _PLUGIN_ROOT / "backends" / "chatterbox_turbo_files.json"

INSTALL_ID = "chatterbox-turbo"
INSTALL_NAME = "Chatterbox Turbo"
MODEL_TURBO = "turbo"
MIN_CLIP_SECONDS = 5.0


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def checkpoints_dir() -> Path:
    return _REPO_ROOT / load_catalog()["local_dir"] / "checkpoints"


def missing_weights() -> list[str]:
    """Catalog files absent from the checkpoints folder or cut short."""
    from backends.model_file_integrity import expect_size, file_complete

    cat = load_catalog()
    folder = checkpoints_dir()
    missing = []
    for name in cat["files"]:
        path = folder / name
        details = cat.get("file_details", {}).get(name) or {}
        if details.get("bytes"):
            expect_size(path, details["bytes"])
        if not file_complete(path):
            missing.append(name)
    return missing


def require_installed() -> Path:
    """Return the checkpoints folder, or raise WeightsNotInstalled."""
    missing = missing_weights()
    if missing:
        raise WeightsNotInstalled(
            f"{INSTALL_NAME} is not installed on this machine (missing {missing[0]}). "
            f"{INSTALL_HINT}"
        )
    return checkpoints_dir()


def wants_turbo(params: dict[str, Any]) -> bool:
    """True when the caller requested the Turbo model."""
    model = str(params.get("chatterbox_model") or "").strip().lower() or None
    return model == MODEL_TURBO


class ChatterboxTurboBackend(ChatterboxBackend):
    """Chatterbox Turbo: 24 kHz mono, English-only, native reaction tags."""

    model_label = MODEL_TURBO
    vram_mb_estimate = int(load_catalog()["vram"]["reserve_mb"])
    supports_reactions = True
    supports_delivery_knobs = False

    def load(self) -> None:
        if self._model is not None:
            return
        folder = require_installed()

        logger.info("Loading Chatterbox Turbo from %s", folder)
        import torch

        try:
            from chatterbox.tts_turbo import ChatterboxTurboTTS
        except ImportError as e:
            raise import_failure(
                "chatterbox", "chatterbox-tts", e,
                "Run: plugins/audio_foundry/scripts/setup_venv.sh",
            ) from e

        device = "cuda" if torch.cuda.is_available() else "cpu"
        if device == "cpu":
            logger.warning("CUDA not available — Chatterbox Turbo on CPU will be slow")

        self._model = ChatterboxTurboTTS.from_local(folder, device)
        self._stock_conds = getattr(self._model, "conds", None)
        logger.info("Chatterbox Turbo loaded on %s", device)

    def _generate(self, **params: Any):
        reference_clip = params.get("reference_clip_path")
        if reference_clip:
            import soundfile as sf
            try:
                info = sf.info(str(reference_clip))
                if info.duration <= MIN_CLIP_SECONDS:
                    raise ValueError(
                        f"Chatterbox Turbo requires a reference clip longer than "
                        f"{MIN_CLIP_SECONDS:g} seconds (this clip is {info.duration:.1f} s). "
                        f"Record or upload a 6–15 s clip, or switch to Standard."
                    )
            except ValueError:
                raise
            except Exception:
                # Fallback to the model's own check if sf.info cannot probe a non-WAV container.
                pass
        return super()._generate(**params)
