"""Sing it in my voice: what the service checks and runs around voice_sing.py.

voice_sing.py holds the steps. This module is the part the service owns:
which song files may be read, what has to be installed before a job is
accepted (the separator weights from Manage models, Chatterbox's S3Gen, the
WORLD vocoder package), how the steps' progress becomes a job's, and where the
result goes. Nothing here downloads; a missing part is refused with what to
install.

Experimental, and reached only through POST /generate/sing, which the backend
proxies only while its switch is on (backend/services/sing_in_voice.py).
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from backends import voice_sing
from backends.base import GenerationCancelled, GenerationResult
from backends.hub_weights import INSTALL_HINT, WeightsNotInstalled, require_hub_files
from backends.voice_consent import AUDIO_EXTENSIONS

logger = logging.getLogger(__name__)

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_REPO_ROOT = _PLUGIN_ROOT.parent.parent
CATALOG = _PLUGIN_ROOT / "backends" / "hdemucs_high_files.json"

# Manage-models row that installs the separator (backend/services/audio_foundry_models.py).
INSTALL_ID = "hdemucs-high"
INSTALL_NAME = "Hybrid Demucs"

# The job kind, beside the dispatcher's intents, and the orchestrator slot name.
JOB = "sing"
BACKEND_NAME = "voice_sing"

# Where the steps' stems are written while a job runs, under the output folder.
_WORK_SUBDIR = ".sing"

# Share of a job each step takes, as (from, to) of the whole, so one bar can
# cross all of them. Measured 2026-11-30 on a 16 GB RTX card over a 180 s song
# through this service: separate 2.8 s, convert 9.7 s, melody 59.4 s (on the
# CPU, reported every MELODY_PIECE_S of song).
_SPANS = {
    True: {"separate": (0.0, 0.04), "convert": (0.04, 0.17), "melody": (0.17, 1.0)},
    False: {"separate": (0.0, 0.23), "convert": (0.23, 1.0)},
}


class SongNotAllowed(ValueError):
    """The song is not an audio file this service may read; the message says why."""


class MelodyStepUnavailable(RuntimeError):
    """The WORLD vocoder package is not importable in this environment."""


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def reserve_mb() -> int:
    """Peak GPU memory of a job, from the measurement the catalog records."""
    return int(load_catalog()["vram"]["reserve_mb"])


def separator_weights() -> Path:
    cat = load_catalog()
    return _REPO_ROOT / cat["local_dir"] / "checkpoints" / cat["files"][0]


def require_separator() -> Path:
    """The separator weights file, or WeightsNotInstalled naming the Install."""
    from backends.model_file_integrity import expect_size, file_complete

    cat = load_catalog()
    path = separator_weights()
    expect_size(path, cat["file_details"][path.name]["bytes"])
    if not file_complete(path):
        raise WeightsNotInstalled(
            f"{INSTALL_NAME} is not installed on this machine (missing {path.name}), so a "
            f"song's vocal cannot be separated. {INSTALL_HINT}")
    return path


def require_converter() -> None:
    """Chatterbox's S3Gen weights in the local cache, or WeightsNotInstalled."""
    require_hub_files(voice_sing.VC_REPO, voice_sing.VC_FILES, "Singing in a saved voice (Chatterbox TTS)")


def require_melody_step() -> None:
    """Raise MelodyStepUnavailable unless ``pyworld`` imports here."""
    try:
        import pyworld  # noqa: F401
    except Exception as e:  # noqa: BLE001 - a wheel built for another numpy fails in its own way
        raise MelodyStepUnavailable(
            "Keeping the original melody needs the 'pyworld' package, which this Audio Foundry "
            f"environment does not have ({type(e).__name__}: {e}). Open Audio Studio → Manage "
            f"models and Install {INSTALL_NAME}, or turn off \"Keep the original melody\".") from e


def require_ready(keep_melody: bool) -> Path:
    """Everything a job needs that is not the song or the voice; the separator weights."""
    weights = require_separator()
    require_converter()
    if keep_melody:
        require_melody_step()
    return weights


def locate_song(ref: Any, roots: Iterable[os.PathLike | str]) -> Path:
    """The song ``ref`` names, as a real path inside one of ``roots``.

    ``ref`` is an absolute path. As voice_consent.locate_clip does for a
    reference clip, containment is decided on real paths before the file is
    looked at, so a refusal for a path outside the folders says nothing about
    what exists there.
    """
    raw = os.fspath(ref).strip() if isinstance(ref, (str, os.PathLike)) else ""
    if not raw or not os.path.isabs(raw):
        raise SongNotAllowed("Name the song by the full path of a file in the library.")
    if "\x00" in raw:
        raise SongNotAllowed("Name the song by the full path of a file in the library.")
    real = os.path.realpath(raw)
    bases = [os.path.realpath(os.fspath(root)) for root in roots]
    if not any(real.startswith(base.rstrip(os.sep) + os.sep) for base in bases):
        raise SongNotAllowed(
            "A song must be a file in the library (the uploads folder or the Audio Studio's "
            "output folder); other files are never read.")
    song = Path(real)
    if song.suffix.lower() not in AUDIO_EXTENSIONS:
        raise SongNotAllowed(f"'{song.name}' is not an audio file.")
    try:
        if not stat.S_ISREG(os.stat(song).st_mode):
            raise SongNotAllowed(f"'{song.name}' is not an audio file.")
    except FileNotFoundError:
        raise SongNotAllowed(f"Song '{song.name}' is not in the library.") from None
    return song


def _job_progress(progress_cb: Optional[Callable[..., None]], cancel_event: Optional[Any],
                  keep_melody: bool) -> Callable[[str, float], None]:
    """voice_sing's ``progress(step, fraction)`` as a job's ``(current, total, stage)``
    out of 100, and the place a cancel takes effect: between the separator's
    windows, the conversion's pieces and the melody step's pieces."""
    spans = _SPANS[bool(keep_melody)]

    def tell(step: str, fraction: float) -> None:
        # "done" comes after the files are written; run() decides a late cancel.
        if step != "done" and cancel_event is not None and cancel_event.is_set():
            raise GenerationCancelled(f"Cancelled during {step}")
        if progress_cb is None:
            return
        start, end = spans.get(step, (1.0, 1.0))
        progress_cb(int(round((start + (end - start) * fraction) * 100)), 100, step)

    return tell


def run(
    song: Path,
    clip: Path,
    output_root: Path,
    *,
    voice_id: str,
    voice_label: str,
    keep_melody: bool = True,
    progress_cb: Optional[Callable[..., None]] = None,
    cancel_event: Optional[Any] = None,
) -> GenerationResult:
    """Re-sing ``song`` in the voice of ``clip`` and write the result into
    ``output_root`` under a new id. ``clip`` has passed the consent check.

    The stems voice_sing writes beside the song are removed with the job's
    work folder; only the finished song is kept.
    """
    weights = require_ready(keep_melody)
    device = "cuda" if _cuda_available() else "cpu"
    output_root = Path(output_root)
    asset_id = uuid.uuid4().hex
    work = output_root / _WORK_SUBDIR / asset_id
    failure: Optional[BaseException] = None
    try:
        try:
            made = voice_sing.sing_in_voice(
                song, clip, work,
                separator_weights=weights, name=asset_id, device=device,
                keep_melody=keep_melody,
                progress=_job_progress(progress_cb, cancel_event, keep_melody),
            )
        except GenerationCancelled as e:
            failure = GenerationCancelled(str(e))
        except Exception as e:  # noqa: BLE001 - raised again below, without its frames
            logger.exception("Singing %s in voice %s failed", song.name, voice_id)
            failure = e.with_traceback(None)
        # The traceback of a failure holds the frames that hold the models; it
        # is dropped above so they are freed before the card is handed back.
        if failure is not None:
            raise failure
        if cancel_event is not None and cancel_event.is_set():
            raise GenerationCancelled("Cancelled before the result was filed")
        final = output_root / f"{asset_id}.wav"
        os.replace(made["paths"]["song"], final)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return GenerationResult(
        path=final,
        duration_s=float(made["duration_s"]),
        sample_rate=int(made["sample_rate"]),
        meta={
            "backend": BACKEND_NAME,
            "source_song": song.name,
            "voice_id": voice_id,
            "voice": voice_label,
            "melody_kept": bool(made["melody_kept"]),
            "melody_octaves": made["melody_octaves"],
            "timings": made["timings"],
            "device": device,
        },
    )


def _cuda_available() -> bool:
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:  # noqa: BLE001
        return False
