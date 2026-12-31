"""voice_gen facade — owns Chatterbox + Kokoro, picks the right one per request.

Behaves like a single AudioBackend to the dispatcher above it. Internally
routes per-call based on the requested backend and degrades to Kokoro if
Chatterbox runs out of VRAM (16 GB cards on a busy day).

Routing rules (``route``), the same for every caller (Audio Studio, the
backend's voice API, the Film Crew Editor, MCP's generate_speech):

  backend="chatterbox" -> Chatterbox only; raises if Chatterbox fails
  backend="kokoro"     -> Kokoro only; raises if Kokoro fails
  backend="auto"       -> decided by what the request names:
      a reference clip  -> Chatterbox cloning that clip; no fallback, since
                           Kokoro cannot speak in that voice
      a voice_id        -> Kokoro speaking that built-in voice; no fallback,
                           since Chatterbox has no built-in voices
      a language        -> Chatterbox in that language (below); no fallback,
                           since Kokoro's default voice would read it as English
      neither           -> Chatterbox's stock voice, falling back to Kokoro's
                           default voice on any error; the result's
                           meta["fallback"] records it with the reason

Chatterbox is two models. A ``language`` other than English, or
``chatterbox_model="multilingual"``, routes to Chatterbox Multilingual
(MULTILINGUAL), an optional Install that is refused until installed; anything
else is the English model, exactly as before the language existed.

A request that names nothing therefore sounds exactly as it always did; a
named voice or clip is either honoured or refused, never swapped for another
voice.

vram_mb_estimate is the *max* of the inner backends, not the sum — both are
never expected to be loaded simultaneously in steady state. If both happen to
be loaded briefly during a fallback, the orchestrator's eviction logic will
catch up next request.

A cold load brings up the engine the request routes to: a request for a
built-in voice loads Kokoro alone, so narration on a machine with no GPU
never loads Chatterbox first, and asks for BUILT_IN_VOICE_MB. A saved voice
asked for later unloads Kokoro and makes its own request (select_for_request).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from backends.base import AudioBackend, GenerationResult, GenerationCancelled
from backends.voice_gen_chatterbox import ChatterboxBackend
from backends.voice_gen_chatterbox_mtl import ChatterboxMultilingualBackend, wants_multilingual
from backends.voice_gen_chatterbox_turbo import ChatterboxTurboBackend, wants_turbo
from backends.voice_gen_kokoro import KokoroBackend

logger = logging.getLogger(__name__)

AUTO = "auto"
MULTILINGUAL = "chatterbox_multilingual"
TURBO = "chatterbox_turbo"
# What a cold start for a built-in voice asks the orchestrator for: Kokoro, with
# room for its audio work. Chatterbox asks for its own, larger amount.
BUILT_IN_VOICE_MB = 2000


def route(params: dict[str, Any]) -> str:
    """The engine this request asks for: 'chatterbox', MULTILINGUAL, TURBO, 'kokoro',
    or AUTO (Chatterbox's stock voice with the Kokoro fallback).

    Raises UnsupportedLanguage for a language Chatterbox does not speak."""
    requested = str(params.get("backend") or AUTO).lower()
    if requested == "kokoro":
        return requested
    if wants_multilingual(params):
        chatterbox = MULTILINGUAL
    elif wants_turbo(params):
        chatterbox = TURBO
    else:
        chatterbox = "chatterbox"
    if requested == "chatterbox":
        return chatterbox
    if params.get("reference_clip_path"):
        return chatterbox
    if params.get("voice_id"):
        return "kokoro"
    if chatterbox in (MULTILINGUAL, TURBO):
        return chatterbox
    return AUTO


class VoiceGenBackend(AudioBackend):
    name = "voice_gen"

    def __init__(
        self,
        output_root: Path,
        chatterbox_kwargs: dict[str, Any] | None = None,
        kokoro_kwargs: dict[str, Any] | None = None,
    ) -> None:
        self._chatterbox = ChatterboxBackend(output_root, **(chatterbox_kwargs or {}))
        self._chatterbox_mtl = ChatterboxMultilingualBackend(output_root, **(chatterbox_kwargs or {}))
        self._chatterbox_turbo = ChatterboxTurboBackend(output_root, **(chatterbox_kwargs or {}))
        self._kokoro = KokoroBackend(output_root, **(kokoro_kwargs or {}))
        # route() of the request the dispatcher is about to load for.
        self._requested = AUTO

    # AudioBackend interface ------------------------------------------------

    @property
    def vram_mb_estimate(self) -> int:  # type: ignore[override]
        # Multilingual and Turbo count only while wanted or resident, so a
        # machine that never uses them asks the orchestrator for what it did before.
        estimates = [self._kokoro.vram_mb_estimate]
        if self._requested == "kokoro" and not self._chatterbox.is_loaded:
            estimates.append(BUILT_IN_VOICE_MB)
        else:
            estimates.append(self._chatterbox.vram_mb_estimate)
        if self._requested == MULTILINGUAL or self._chatterbox_mtl.is_loaded:
            estimates.append(self._chatterbox_mtl.vram_mb_estimate)
        if self._requested == TURBO or self._chatterbox_turbo.is_loaded:
            estimates.append(self._chatterbox_turbo.vram_mb_estimate)
        return max(estimates)

    @property
    def is_loaded(self) -> bool:
        return (
            self._chatterbox.is_loaded
            or self._chatterbox_mtl.is_loaded
            or self._chatterbox_turbo.is_loaded
            or self._kokoro.is_loaded
        )

    @property
    def loaded_models(self) -> list[str]:
        """The catalog ids (backend/services/audio_foundry_models.py) of the
        engines that hold their model now."""
        engines = (
            ("chatterbox", self._chatterbox),
            ("chatterbox-multilingual", self._chatterbox_mtl),
            ("chatterbox-turbo", self._chatterbox_turbo),
            ("kokoro", self._kokoro),
        )
        return [model for model, engine in engines if engine.is_loaded]

    def select_for_request(self, params: dict[str, Any]) -> bool:
        """Note the engine this request speaks with, for load().

        Moving to or from Chatterbox Multilingual or Turbo unloads other
        resident Chatterbox models so VRAM stays bounded. A cold Chatterbox asked
        for by name (a saved voice) unloads Kokoro: beside a resident Kokoro the
        lane counts as loaded, so Chatterbox would load without asking for room
        and run out of memory on a card the chat model fills. Returns True when
        any resident model was unloaded; otherwise False."""
        self._requested = route(params)
        if self._requested == MULTILINGUAL:
            others = [self._chatterbox, self._chatterbox_turbo, self._kokoro]
        elif self._requested == TURBO:
            others = [self._chatterbox, self._chatterbox_mtl, self._kokoro]
        elif (self._chatterbox_mtl.is_loaded or self._chatterbox_turbo.is_loaded) and self._requested != "kokoro":
            others = [self._chatterbox_mtl, self._chatterbox_turbo]
            if self._requested == "chatterbox":
                others.append(self._kokoro)
        elif self._requested == "chatterbox" and not self._chatterbox.is_loaded:
            others = [self._kokoro]
        else:
            return False
        unloaded = False
        for other in others:
            if other.is_loaded:
                other.unload()
                unloaded = True
        return unloaded

    def load(self) -> None:
        """Load the engine the request routes to: Kokoro for a built-in voice,
        otherwise Chatterbox (English, Multilingual, or Turbo), falling back to
        Kokoro on OOM/import-failure for default requests.
        """
        if self._requested == "kokoro":
            self._kokoro.load()
            return
        if self._requested == MULTILINGUAL:
            # No Kokoro fallback: it cannot speak the language asked for.
            self._chatterbox_mtl.load()
            return
        if self._requested == TURBO:
            # No Kokoro fallback: caller explicitly asked for Turbo reactions.
            self._chatterbox_turbo.load()
            return
        try:
            self._chatterbox.load()
        except Exception as e:
            logger.warning(
                "Chatterbox load failed (%s) — falling back to Kokoro for cold-start", e,
            )
            self._kokoro.load()

    def unload(self) -> None:
        # Idempotent on each — base contract guarantees no-op if already unloaded.
        self._chatterbox.unload()
        self._chatterbox_mtl.unload()
        self._chatterbox_turbo.unload()
        self._kokoro.unload()

    def generate(self, **params: Any) -> GenerationResult:
        engine = route(params)
        if engine == "chatterbox":
            return self._gen_with(self._chatterbox, params)
        if engine == MULTILINGUAL:
            return self._gen_with(self._chatterbox_mtl, params)
        if engine == TURBO:
            return self._gen_with(self._chatterbox_turbo, params)
        if engine == "kokoro":
            return self._gen_with(self._kokoro, params)

        # Nothing named: prefer Chatterbox, fall back to Kokoro on any runtime
        # error — but NOT on a user cancel. The result says it fell back and
        # why, so a caller can show that this line is in another voice.
        try:
            return self._gen_with(self._chatterbox, params)
        except GenerationCancelled:
            raise
        except Exception as e:
            logger.warning(
                "Chatterbox generate failed (%s) — retrying with Kokoro fallback", e,
            )
            result = self._gen_with(self._kokoro, params)
            result.meta = {
                **(result.meta or {}),
                "fallback": {"from": "chatterbox", "to": "kokoro", "reason": str(e)[:300]},
            }
            return result

    # ----------------------------------------------------------------------

    def _gen_with(self, backend: AudioBackend, params: dict[str, Any]) -> GenerationResult:
        """Lazy-load the chosen inner backend if it's cold, then generate."""
        if not backend.is_loaded:
            backend.load()
        return backend.generate(**params)
