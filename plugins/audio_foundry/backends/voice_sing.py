"""Re-sing a song's vocal in another voice.

Four steps, each a function here so they can be measured apart:

1. ``separate``        Hybrid Demucs (torchaudio's hdemucs_high) splits the song
                       into a vocal stem and everything else.
2. ``convert``         Chatterbox's voice conversion (chatterbox/vc.py, the S3Gen
                       weights the Chatterbox voice already uses) re-voices the
                       vocal stem from a reference clip.
3. ``restore_melody``  The conversion keeps the words and timing but not the
                       notes, so the original vocal's pitch is put back with the
                       WORLD vocoder.
4. ``remix``           The new vocal goes back over the backing at the old
                       vocal's loudness.

Measured 2026-11-30 on two 40 s excerpts (a grunge and a metal track, female
leads, to a female spoken reference): step 2 alone came out 300 to 620 cents
flat and drifting, 3-5% of voiced frames within 50 cents of the original;
after step 3, 91% and 80%. Speaker similarity to the reference (Chatterbox's
voice encoder) rose from 0.64/0.72 for the original singer to 0.72/0.79.

Nothing here downloads: the separator weights are a local file the caller
names, and the S3Gen weights are read from the Hugging Face cache or refused
(backends/hub_weights.py). Heavy imports stay inside the functions.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

SEPARATOR_SR = 44100
SEPARATOR_SOURCES = ["drums", "bass", "other", "vocals"]
# The separator sees the song in windows that overlap and cross-fade, so its
# memory use does not grow with the song.
SEPARATOR_WINDOW_S = 30.0
SEPARATOR_OVERLAP_S = 1.0

VC_REPO = "ResembleAI/chatterbox"
VC_FILES = ["s3gen.safetensors"]
VC_SR = 24000
VC_INPUT_SR = 16000
# S3Gen is trained on utterances, not songs: the vocal goes through in pieces
# of at most this length, cut at the quietest moment near each boundary.
VC_PIECE_S = 20.0
VC_CUT_SEARCH_S = 4.0
# The reference clip is read as Chatterbox reads one for speech: its first 10 s.
VC_REFERENCE_S = 10.0

F0_FLOOR_HZ = 65.0
F0_CEIL_HZ = 1000.0
WORLD_FRAME_MS = 5.0

Progress = Optional[Callable[[str, float], None]]


def _tell(progress: Progress, step: str, fraction: float) -> None:
    if progress is not None:
        progress(step, max(0.0, min(1.0, fraction)))


def load_separator(weights_path: str | Path, device: str):
    """Hybrid Demucs with the weights in ``weights_path`` (torchaudio's
    HDEMUCS_HIGH_MUSDB_PLUS file, ``hdemucs_high_trained.pt``)."""
    import torch
    import torchaudio

    model = torchaudio.models.hdemucs_high(sources=list(SEPARATOR_SOURCES))
    model.load_state_dict(torch.load(str(weights_path), map_location="cpu", weights_only=True))
    return model.to(device).eval()


def separate(song_path: str | Path, separator, device: str, progress: Progress = None):
    """``(vocals, backing)`` as float32 arrays of shape (2, samples) at SEPARATOR_SR."""
    import librosa
    import numpy as np
    import torch

    mix, _ = librosa.load(str(song_path), sr=SEPARATOR_SR, mono=False)
    if mix.ndim == 1:
        mix = np.stack([mix, mix])
    mix = mix[:2]
    total = mix.shape[1]
    # Demucs is trained on audio normalised by the mono mix's mean and spread.
    mono = mix.mean(0)
    mean, spread = float(mono.mean()), float(mono.std()) or 1.0

    window = int(SEPARATOR_WINDOW_S * SEPARATOR_SR)
    overlap = int(SEPARATOR_OVERLAP_S * SEPARATOR_SR)
    hop = window - overlap
    vocals = np.zeros_like(mix)
    weight = np.zeros(total, dtype=np.float32)
    vocal_index = SEPARATOR_SOURCES.index("vocals")
    for start in range(0, max(total - overlap, 1), hop):
        piece = mix[:, start:start + window]
        length = piece.shape[1]
        x = torch.from_numpy((piece - mean) / spread).to(device)
        with torch.inference_mode():
            stem = separator(x[None])[0, vocal_index]
        stem = stem.float().cpu().numpy() * spread + mean
        fade = np.ones(length, dtype=np.float32)
        ramp = min(overlap, length)
        if start > 0:
            fade[:ramp] = np.linspace(0.0, 1.0, ramp, dtype=np.float32)
        if start + length < total:
            fade[-ramp:] = np.minimum(fade[-ramp:], np.linspace(1.0, 0.0, ramp, dtype=np.float32))
        vocals[:, start:start + length] += stem * fade
        weight[start:start + length] += fade
        _tell(progress, "separate", (start + length) / total)
    vocals /= np.maximum(weight, 1e-6)
    return vocals.astype(np.float32), (mix - vocals).astype(np.float32)


def load_converter(device: str):
    """Chatterbox's voice-conversion model from the local Hugging Face cache."""
    from chatterbox.vc import ChatterboxVC

    from backends.hub_weights import require_hub_files

    files = require_hub_files(VC_REPO, VC_FILES, "Singing in a saved voice")
    return ChatterboxVC.from_local(Path(files["s3gen.safetensors"]).parent, device)


def _piece_bounds(vocal, sr: int) -> list[tuple[int, int]]:
    """Cut points for ``convert``: pieces of at most VC_PIECE_S, each ending at
    the quietest 50 ms of its last VC_CUT_SEARCH_S so no held note is split."""
    import numpy as np

    piece, search, frame = int(VC_PIECE_S * sr), int(VC_CUT_SEARCH_S * sr), int(0.05 * sr)
    bounds, start, total = [], 0, len(vocal)
    while total - start > piece:
        lo = start + piece - search
        energy = [float(np.mean(vocal[i:i + frame] ** 2)) for i in range(lo, start + piece - frame, frame)]
        cut = lo + int(np.argmin(energy)) * frame + frame // 2
        bounds.append((start, cut))
        start = cut
    bounds.append((start, total))
    return bounds


def convert(vocal, sr: int, reference_clip_path: str | Path, converter, progress: Progress = None):
    """The mono ``vocal`` re-voiced from the reference clip: float32 at VC_SR,
    the same duration as the input."""
    import librosa
    import numpy as np
    import torch

    reference, _ = librosa.load(str(reference_clip_path), sr=VC_SR, duration=VC_REFERENCE_S)
    ref_dict = converter.s3gen.embed_ref(reference, VC_SR, device=converter.device)
    vocal_16k = librosa.resample(vocal, orig_sr=sr, target_sr=VC_INPUT_SR)
    out = []
    bounds = _piece_bounds(vocal_16k, VC_INPUT_SR)
    for start, end in bounds:
        piece = vocal_16k[start:end]
        want = int(round(len(piece) / VC_INPUT_SR * VC_SR))
        if len(piece) < VC_INPUT_SR // 2:
            # Under half a second gives the tokenizer nothing to work with.
            out.append(np.zeros(want, dtype=np.float32))
            continue
        with torch.inference_mode():
            audio = torch.from_numpy(piece).float().to(converter.device)[None]
            tokens, _ = converter.s3gen.tokenizer(audio)
            wav, _ = converter.s3gen.inference(speech_tokens=tokens, ref_dict=ref_dict)
        wav = wav.squeeze(0).detach().float().cpu().numpy()
        out.append(np.pad(wav, (0, max(0, want - len(wav))))[:want])
        _tell(progress, "convert", end / len(vocal_16k))
    return np.concatenate(out).astype(np.float32)


def restore_melody(original_vocal, original_sr: int, converted):
    """``converted`` (at VC_SR) with the original vocal's pitch: ``(audio, octaves)``.

    The converted vocal keeps its spectral envelope, which is what makes it
    the new voice, and takes the original's pitch moved by whole octaves to
    sit nearest the register the conversion chose (a low voice sings a high
    melody an octave down rather than out of its range).
    """
    import librosa
    import numpy as np
    import pyworld

    source = librosa.resample(original_vocal, orig_sr=original_sr, target_sr=VC_SR)
    n = min(len(source), len(converted))
    source = source[:n].astype(np.float64)
    target = converted[:n].astype(np.float64)

    f0_source, times = pyworld.harvest(source, VC_SR, f0_floor=F0_FLOOR_HZ, f0_ceil=F0_CEIL_HZ,
                                       frame_period=WORLD_FRAME_MS)
    f0_target, times = pyworld.harvest(target, VC_SR, f0_floor=F0_FLOOR_HZ, f0_ceil=F0_CEIL_HZ,
                                       frame_period=WORLD_FRAME_MS)
    envelope = pyworld.cheaptrick(target, f0_target, times, VC_SR)
    aperiodicity = pyworld.d4c(target, f0_target, times, VC_SR)

    voiced = f0_target > 0
    both = voiced & (f0_source > 0)
    if not both.any():
        return converted[:n].astype(np.float32), 0
    octaves = int(round(float(np.median(np.log2(f0_target[both] / f0_source[both])))))
    ratio = np.ones_like(f0_target)
    ratio[both] = f0_source[both] * 2.0 ** octaves / f0_target[both]
    # Where only the converted vocal is voiced there is no note to copy: carry
    # the correction from the nearest frame that has one.
    alone = voiced & ~both
    known = np.flatnonzero(both)
    ratio[alone] = np.interp(np.flatnonzero(alone), known, ratio[known])
    f0_new = np.where(voiced, f0_target * ratio, 0.0)
    audio = pyworld.synthesize(f0_new, envelope, aperiodicity, VC_SR, WORLD_FRAME_MS)
    return audio[:n].astype(np.float32), octaves


def remix(backing, original_vocal, new_vocal, new_vocal_sr: int):
    """``backing`` (2, samples at SEPARATOR_SR) with ``new_vocal`` on top at
    the original vocal's loudness; scaled down only if the sum would clip."""
    import librosa
    import numpy as np

    vocal = librosa.resample(new_vocal, orig_sr=new_vocal_sr, target_sr=SEPARATOR_SR)
    total = backing.shape[1]
    vocal = np.pad(vocal, (0, max(0, total - len(vocal))))[:total]
    old_power = float(np.mean(original_vocal.mean(0) ** 2))
    new_power = float(np.mean(vocal ** 2))
    if new_power > 0:
        vocal = vocal * np.sqrt(old_power / new_power)
    mix = backing + vocal[None]
    peak = float(np.abs(mix).max())
    return (mix / peak if peak > 1.0 else mix).astype(np.float32)


def sing_in_voice(
    song_path: str | Path,
    reference_clip_path: str | Path,
    out_dir: str | Path,
    *,
    separator_weights: str | Path,
    name: str = "sung",
    device: str = "cuda",
    keep_melody: bool = True,
    progress: Progress = None,
) -> dict[str, Any]:
    """Write ``<name>.wav`` (the song with its vocal in the reference voice)
    and its stems into ``out_dir``; return their paths and what was measured.

    The caller has already checked consent for ``reference_clip_path``.
    """
    import numpy as np
    import soundfile as sf
    import torch

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}

    started = time.time()
    separator = load_separator(separator_weights, device)
    vocals, backing = separate(song_path, separator, device, progress)
    del separator
    if device.startswith("cuda"):
        torch.cuda.empty_cache()
    timings["separate_s"] = round(time.time() - started, 2)

    started = time.time()
    converter = load_converter(device)
    converted = convert(vocals.mean(0), SEPARATOR_SR, reference_clip_path, converter, progress)
    timings["convert_s"] = round(time.time() - started, 2)

    octaves = None
    new_vocal = converted
    if keep_melody:
        started = time.time()
        _tell(progress, "melody", 0.0)
        new_vocal, octaves = restore_melody(vocals.mean(0), SEPARATOR_SR, converted)
        timings["melody_s"] = round(time.time() - started, 2)
    # Chatterbox marks its output with Resemble AI's Perth watermark; the
    # melody step resynthesises the audio, so the mark goes on afterwards.
    new_vocal = np.asarray(converter.watermarker.apply_watermark(new_vocal, sample_rate=VC_SR), dtype=np.float32)
    del converter
    if device.startswith("cuda"):
        torch.cuda.empty_cache()

    song = remix(backing, vocals, new_vocal, VC_SR)
    paths = {
        "song": out / f"{name}.wav",
        "vocal": out / f"{name}_vocal.wav",
        "original_vocal": out / f"{name}_original_vocal.wav",
        "backing": out / f"{name}_backing.wav",
    }
    sf.write(paths["song"], song.T, SEPARATOR_SR)
    sf.write(paths["vocal"], new_vocal, VC_SR)
    sf.write(paths["original_vocal"], vocals.T, SEPARATOR_SR)
    sf.write(paths["backing"], backing.T, SEPARATOR_SR)
    _tell(progress, "done", 1.0)
    return {
        "paths": {key: str(path) for key, path in paths.items()},
        "sample_rate": SEPARATOR_SR,
        "duration_s": round(song.shape[1] / SEPARATOR_SR, 2),
        "melody_kept": keep_melody,
        "melody_octaves": octaves,
        "timings": timings,
    }
