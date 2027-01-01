"""Backend contract.

Every audio backend (SAO, Chatterbox, Kokoro, ACE-Step) implements this
interface. The dispatcher owns lifecycle — it calls load() before the first
generate() and unload() when evicting for VRAM. Backends don't self-manage.

Keep this file tiny. Implementation detail belongs in the concrete backend files.
"""
from __future__ import annotations

import contextlib
import random
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator


def chosen_seed(seed: Any) -> int:
    """The seed a render uses: the one asked for, or a new random one picked
    here so it can be recorded and the take repeated."""
    if seed is None or seed == "":
        return random.SystemRandom().randrange(2**31)
    return int(seed)


class GenerationCancelled(Exception):
    """Raised by a backend when a job's cancel Event is set mid-generation.

    Distinct from a real error so the job manager records 'cancelled', not
    'error', and so the voice_gen 'auto' path does NOT fall back to Kokoro on a
    user cancel.
    """


def raise_if_cancelled(cancel_event: Any, when: str) -> None:
    """Raise GenerationCancelled when the job's cancel event is set. ``when``
    says how far the job got; an inline request has no event."""
    if cancel_event is not None and cancel_event.is_set():
        raise GenerationCancelled(f"cancelled {when}")


_loading = threading.local()


@contextlib.contextmanager
def cancels_load(cancel_event: Any) -> Iterator[None]:
    """Let a cancel end a model load this thread runs inside the block, in the
    backends whose model is a process of its own (``load_cancel_event``)."""
    _loading.cancel_event = cancel_event
    try:
        yield
    finally:
        _loading.cancel_event = None


def load_cancel_event() -> Any:
    """The cancel event of the job this thread is loading a model for, or None."""
    return getattr(_loading, "cancel_event", None)


@contextlib.contextmanager
def stop_between_layers(model: Any, cancel_event: Any, when: str) -> Iterator[None]:
    """Let a cancel end a torch model's forward pass at its next layer.

    One Kokoro piece is about half a minute of speech, close to a minute of
    work on a busy processor. Only the calling thread is stopped, since a
    streamed reply may be using the same model."""
    if model is None or cancel_event is None:
        yield
        return
    caller = threading.get_ident()

    def check(*_: Any) -> None:
        if threading.get_ident() == caller:
            raise_if_cancelled(cancel_event, when)

    hooks = [layer.register_forward_pre_hook(check) for layer in model.modules()]
    try:
        yield
    finally:
        for hook in hooks:
            hook.remove()


@dataclass
class GenerationResult:
    """What every backend returns.

    Path is absolute and points to a file the service just wrote.
    duration_s is wall-clock audio length (not generation time).
    meta is a free-form dict the backend can fill with model-specific params
    (seed, steps, actual guidance scale used, etc.) — gets stored alongside
    the Document row for reproducibility.
    """
    path: Path
    duration_s: float
    sample_rate: int
    meta: dict[str, Any]


class AudioBackend(ABC):
    """Abstract backend. Dispatcher owns lifecycle; backends own the model."""

    # Human-readable identifier used in logs / status endpoints.
    name: str = "base"

    # Max VRAM this backend holds once loaded. Dispatcher uses this to talk
    # to gpu_memory_orchestrator *before* calling load().
    vram_mb_estimate: int = 0

    # Actual observed peak VRAM usage from the last load/run.
    last_vram_mb: int = 0

    # If True, this backend can't share the GPU with anything heavy — the
    # dispatcher will ask the orchestrator to evict ALL other models (incl.
    # Ollama via keep_alive=0) before loading. ACE-Step at 10 GB on a 16 GB
    # card is the canonical case; voice/FX backends at ~3 GB can coexist.
    requires_exclusive_vram: bool = False

    def availability(self) -> tuple[bool, str | None]:
        """Whether this backend can run on the current machine.

        Returns (True, None) when runnable, or (False, reason) when a hardware
        or environment requirement is missing. The dispatcher checks this
        before accepting a job so requests fail fast with a clear message
        instead of erroring mid-load.
        """
        return True, None

    @abstractmethod
    def load(self) -> None:
        """Pull weights into VRAM. Idempotent — calling twice is a no-op."""

    @abstractmethod
    def unload(self) -> None:
        """Release VRAM. Idempotent — calling on an already-unloaded backend is a no-op."""

    @abstractmethod
    def generate(self, **params: Any) -> GenerationResult:
        """Produce audio. Caller guarantees load() has been called first."""

    @property
    @abstractmethod
    def is_loaded(self) -> bool:
        """True iff weights are currently in VRAM."""

    def post_process(
        self,
        input_path: Path,
        output_format: str = "wav",
        peak_dbfs: float | None = -1.0,
    ) -> Path:
        """Peak-normalize and (optionally) convert format.

        The previous version of this method tried to hit a target *average*
        loudness of 0 dBFS, which is the digital ceiling — speech with normal
        dynamics ended up amplified ~25–30 dB past clipping and sounded like
        Commodore-era buzz. We now peak-normalize: amplify so the loudest
        sample lands at `peak_dbfs` (default -1 dBFS, i.e. ~0.89 of full scale).
        That gives ~1 dB of headroom for downstream processing and zero
        clipping risk.

        Pass `peak_dbfs=None` to skip normalization entirely and emit the
        backend's native levels.

        Returns a Path to the final file. May overwrite input_path or create
        a new one. Requires pydub + ffmpeg for MP3 conversion only.
        """
        try:
            from pydub import AudioSegment
        except ImportError:
            import logging
            logging.getLogger(__name__).warning("pydub not installed; skipping post-processing")
            return input_path

        try:
            seg = AudioSegment.from_file(str(input_path))

            # Peak-normalize. seg.max_dBFS is the loudest sample; if we want
            # that to land at peak_dbfs, we apply (peak_dbfs - max_dBFS) gain.
            # Skip if the file is silent (max_dBFS is -inf) or peak_dbfs is None.
            if peak_dbfs is not None and seg.max_dBFS != float("-inf"):
                gain_db = peak_dbfs - seg.max_dBFS
                seg = seg.apply_gain(gain_db)

            if output_format == "mp3":
                out_path = input_path.with_suffix(".mp3")
                seg.export(str(out_path), format="mp3", bitrate="192k")
                if out_path != input_path and input_path.exists():
                    input_path.unlink()
                return out_path

            seg.export(str(input_path), format="wav")
            return input_path

        except Exception as e:
            import logging
            logging.getLogger(__name__).error("Post-processing failed: %s", e)
            return input_path
