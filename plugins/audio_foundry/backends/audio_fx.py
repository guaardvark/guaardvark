"""audio_fx facade: Stable Audio Open 1.0 and the optional Stable Audio 3 Medium.

Behaves like a single AudioBackend to the dispatcher. A request's ``model`` picks
the engine:

  omitted or "stable-audio-open" -> Stable Audio Open 1.0
  "stable-audio-3-medium"        -> Stable Audio 3 Medium (refused with an Install hint until installed)

The backend's /generate/fx route fills in Stable Audio 3 Medium for a request that
names no model once it is installed; this service keeps SAO as the default so a
direct caller gets what it always got. Only one engine is loaded at a time: the
dispatcher calls ``select_for_request`` before deciding whether to load, and
releases the orchestrator slot when that unloaded the other engine. ``name``,
``vram_mb_estimate`` and ``requires_exclusive_vram`` are the selected engine's.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backends.base import AudioBackend, GenerationResult

MODEL_SAO = "stable-audio-open"
MODEL_SA3 = "stable-audio-3-medium"
MODELS = (MODEL_SAO, MODEL_SA3)

_SA3_CATALOG = Path(__file__).resolve().parent / "stable_audio3_files.json"


class UnknownFxModel(ValueError):
    """A request named an FX model this service does not have."""


def model_of(params: dict[str, Any]) -> str:
    """The engine id a request names; MODEL_SAO when it names none."""
    model = str(params.get("model") or MODEL_SAO).strip().lower()
    if model not in MODELS:
        raise UnknownFxModel(f"Unknown FX model {model!r}; choose one of {', '.join(MODELS)}")
    return model


def max_duration_s(model: str, sao_max_s: float) -> float:
    """Longest piece ``model`` makes: SAO's from config.yaml, SA3's from its catalog."""
    if model == MODEL_SA3:
        return float(json.loads(_SA3_CATALOG.read_text(encoding="utf-8"))["limits"]["max_duration_s"])
    return float(sao_max_s)


class FxBackend(AudioBackend):
    def __init__(self, sao: AudioBackend, sa3: AudioBackend) -> None:
        self._engines: dict[str, AudioBackend] = {MODEL_SAO: sao, MODEL_SA3: sa3}
        self._active = MODEL_SAO

    @property
    def name(self) -> str:  # type: ignore[override]
        return self._engines[self._active].name

    @property
    def vram_mb_estimate(self) -> int:  # type: ignore[override]
        return self._engines[self._active].vram_mb_estimate

    @property
    def requires_exclusive_vram(self) -> bool:  # type: ignore[override]
        return bool(getattr(self._engines[self._active], "requires_exclusive_vram", False))

    @property
    def is_loaded(self) -> bool:
        return self._engines[self._active].is_loaded

    @property
    def loaded_models(self) -> list[str]:
        """The catalog ids of the engines that hold their model now."""
        return [model for model, engine in self._engines.items() if engine.is_loaded]

    def availability(self) -> tuple[bool, str | None]:
        # The dispatcher asks before a request is routed, so this is the lane's
        # answer (SAO's); Stable Audio 3 refuses at load when it cannot run here.
        return self._engines[MODEL_SAO].availability()

    def select_for_request(self, params: dict[str, Any]) -> bool:
        """Make the engine ``params`` names the active one.

        Returns True when another engine had to be unloaded for it, so the caller
        can release the GPU slot that engine held.
        """
        wanted = model_of(params)
        if wanted == self._active:
            return False
        previous = self._engines[self._active]
        unloaded = previous.is_loaded
        if unloaded:
            previous.unload()
        self._active = wanted
        return unloaded

    def load(self) -> None:
        self._engines[self._active].load()

    def unload(self) -> None:
        for engine in self._engines.values():
            engine.unload()

    def generate(self, **params: Any) -> GenerationResult:
        self.select_for_request(params)
        params.pop("model", None)
        engine = self._engines[self._active]
        if not engine.is_loaded:
            engine.load()
        return engine.generate(**params)
