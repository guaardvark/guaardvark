"""Estimate the musical key of an audio file (numpy/scipy only, no model).

A chromagram (energy per pitch class) is correlated with the 24 rotated
Krumhansl-Schmuckler major/minor profiles; the best-correlated key wins.

The chroma is built from the tonal part of the spectrum only: a running
median (the broadband floor that noise, drums and rain put down) is
subtracted first. Without that, flat noise leaks a fixed pitch-class pattern
(more FFT bins per semitone higher up) that correlates with G# minor. The
share of band energy above that floor is the clip's tonality; below
MIN_TONALITY there is nothing pitched to name a key from.

Confidence is the correlation margin between the best and the second-best of
the 24 keys (Pearson r, so 0..2 in theory; real music lands at 0..~0.4). The
runner-up is usually the relative or a neighbouring key, so the margin says how
clearly the pitch content picks one key over its nearest rival. Below
MIN_CONFIDENCE no key is reported: a missing key is better than a wrong one
that someone mixes against.

Sub-bass material (fundamentals under ~60 Hz) is a known failure of the plain
chroma: the fundamental is too low to resolve into a pitch class and what is
left in the 55-2000 Hz band is mostly noise and reverb. When the 20-60 Hz band
carries most of the energy, the chroma is taken from the 60-400 Hz band
instead, where that material's overtones (2nd-6th harmonics) sit and still
name its pitch classes.

The analysis is bounded: at most the first ANALYSIS_SECONDS of the file,
mixed to mono and resampled to ANALYSIS_SR before any FFT.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from math import gcd
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

NOTES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
# Krumhansl & Kessler (1982) probe-tone profiles, index 0 = tonic.
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

ANALYSIS_SECONDS = 60.0
ANALYSIS_SR = 8000           # Nyquist 4 kHz, above the 2 kHz top of the chroma band
FRAME = 8192                 # ~1 s at ANALYSIS_SR: 0.98 Hz bins, semitones 3+ bins apart from 55 Hz up
HOP = FRAME // 2

MAIN_BAND_HZ = (55.0, 2000.0)
OVERTONE_BAND_HZ = (60.0, 400.0)
SUB_BAND_HZ = (20.0, 60.0)
# Share of 20-2000 Hz power below 60 Hz at which the overtone band is used.
SUB_DOMINANT_SHARE = 0.5

# Running-median width for the noise floor: 31 bins is ~30 Hz, narrower than
# a semitone above ~500 Hz and wide enough to step over a single partial.
FLOOR_BINS = 31
# Below this RMS (about -70 dBFS) the clip is treated as silence.
SILENCE_RMS = 3e-4
# Tonality measured 2026-11-28 on the band each clip is keyed from: white and
# pink noise and two Stable Audio rain beds 0.032-0.056; four ACE-Step songs
# with full drum kits 0.130-0.158 (a fifth, a washed-out synthwave take, 0.017
# and gets no key); Stable Audio pad/keys/lead layers 0.32-0.66; sine chords
# 0.23 (under equal-power white noise) to 0.99. Below this a key would be
# the noise's.
MIN_TONALITY = 0.09
# Margin measured 2026-11-28: single-note material, where a key is undefined
# (eight Stable Audio "sub bass pulse on D" takes and a lone sine), scored
# 0.000-0.022; I-IV-V-I sine progressions in C, A minor and F# 0.19-0.27; a
# D minor sub-bass line 0.07; Stable Audio pad/keys/lead takes prompted in D
# minor 0.050-0.239 where they came out on D (four other pad takes 0.009-0.034,
# no key); an ACE-Step song planned in E minor, E minor at 0.323.
MIN_CONFIDENCE = 0.05


@dataclass(frozen=True)
class KeyEstimate:
    key: str | None          # e.g. "F# major"; None when not confident
    confidence: float        # best-vs-second correlation margin; 0 for silence or atonal
    method: str              # "chroma", "overtone", "atonal" or "silence"


def _profiles() -> tuple[list[str], np.ndarray]:
    names, rows = [], []
    for tonic in range(12):
        for mode, prof in (("major", MAJOR_PROFILE), ("minor", MINOR_PROFILE)):
            names.append(f"{NOTES[tonic]} {mode}")
            rows.append(np.roll(prof, tonic))
    return names, np.array(rows)


_KEY_NAMES, _KEY_PROFILES = _profiles()


def _band_chroma(spectrum: np.ndarray, freqs: np.ndarray, band: tuple[float, float]) -> np.ndarray:
    valid = (freqs >= band[0]) & (freqs < band[1])
    pc = ((np.round(12 * np.log2(freqs[valid] / 440.0)) + 9) % 12).astype(int)
    return np.bincount(pc, weights=spectrum[valid], minlength=12)


def _rank_keys(chroma: np.ndarray) -> tuple[str | None, float]:
    """(best key, best-minus-second correlation) for a 12-bin chroma."""
    if not np.isfinite(chroma).all() or chroma.std() == 0:
        return None, 0.0
    c = (chroma - chroma.mean()) / chroma.std()
    p = _KEY_PROFILES - _KEY_PROFILES.mean(axis=1, keepdims=True)
    p /= p.std(axis=1, keepdims=True)
    r = p @ c / 12.0
    order = np.argsort(r)[::-1]
    return _KEY_NAMES[order[0]], float(r[order[0]] - r[order[1]])


def _to_analysis_rate(y: np.ndarray, sr: int) -> np.ndarray:
    if sr == ANALYSIS_SR:
        return y
    from scipy.signal import resample_poly
    g = gcd(int(sr), ANALYSIS_SR)
    return resample_poly(y, ANALYSIS_SR // g, int(sr) // g).astype(np.float32, copy=False)


def estimate_key_from_samples(y: np.ndarray, sr: int) -> KeyEstimate:
    """Key of a mono or (frames, channels) float signal at sample rate ``sr``."""
    from scipy.ndimage import median_filter

    y = np.asarray(y, dtype=np.float32)
    if y.ndim == 2:
        y = y.mean(axis=1)
    y = y[: int(ANALYSIS_SECONDS * sr)]
    if y.size == 0 or float(np.sqrt(np.mean(y.astype(np.float64) ** 2))) < SILENCE_RMS:
        return KeyEstimate(None, 0.0, "silence")
    y = _to_analysis_rate(y, sr)
    if y.size < FRAME:
        y = np.pad(y, (0, FRAME - y.size))
    frames = np.lib.stride_tricks.sliding_window_view(y, FRAME)[::HOP]
    mag = np.abs(np.fft.rfft(frames * np.hanning(FRAME).astype(np.float32), axis=1))
    spectrum = mag.sum(axis=0)
    tonal = np.clip(spectrum - median_filter(spectrum, size=FLOOR_BINS, mode="nearest"), 0, None)
    freqs = np.fft.rfftfreq(FRAME, 1.0 / ANALYSIS_SR)
    freqs[0] = 1e-9  # keeps log2 finite; DC is outside every band anyway

    power = (mag ** 2).sum(axis=0)
    audible = (freqs >= SUB_BAND_HZ[0]) & (freqs < MAIN_BAND_HZ[1])
    sub = (freqs >= SUB_BAND_HZ[0]) & (freqs < SUB_BAND_HZ[1])
    total = power[audible].sum()
    sub_share = float(power[sub].sum() / total) if total > 0 else 0.0

    if sub_share >= SUB_DOMINANT_SHARE:
        method, band = "overtone", OVERTONE_BAND_HZ
    else:
        method, band = "chroma", MAIN_BAND_HZ
    in_band = (freqs >= band[0]) & (freqs < band[1])
    band_total = spectrum[in_band].sum()
    if band_total <= 0 or tonal[in_band].sum() / band_total < MIN_TONALITY:
        return KeyEstimate(None, 0.0, "atonal")
    key, margin = _rank_keys(_band_chroma(tonal, freqs, band))
    margin = round(margin, 3)
    if margin < MIN_CONFIDENCE:
        key = None
    return KeyEstimate(key, margin, method)


def estimate_key(path: str | Path) -> KeyEstimate:
    """Key of an audio file soundfile can read (WAV, FLAC, OGG, MP3)."""
    import soundfile as sf
    with sf.SoundFile(str(path)) as f:
        sr = f.samplerate
        y = f.read(int(ANALYSIS_SECONDS * sr), dtype="float32", always_2d=True)
    return estimate_key_from_samples(y, sr)


def key_fields(path: str | Path) -> dict:
    """{"key_estimate", "key_confidence"} for result metadata; {} on any failure.

    Never raises: a file this cannot read or analyse simply gets no key fields,
    and whatever produced it carries on.
    """
    try:
        est = estimate_key(path)
    except Exception as e:  # unreadable format, missing codec, numpy edge case
        logger.info("Key estimate skipped for %s: %s: %s", path, type(e).__name__, e)
        return {}
    return {"key_estimate": est.key, "key_confidence": est.confidence}


# Keys a music or sound-effect render records for what it was asked for.
# Speech results record their "text" instead and are never keyed.
_PROMPT_KEYS = ("style_prompt", "lyrics", "prompt", "caption")


def is_music_or_fx(meta) -> bool:
    """Whether result metadata describes a music or sound-effect render."""
    return (isinstance(meta, dict) and "text" not in meta
            and any(k in meta for k in _PROMPT_KEYS))


def with_key_fields(meta, path: str | Path):
    """``meta`` plus key_estimate/key_confidence when it describes a music or
    FX render that has none yet; otherwise ``meta`` unchanged. Never raises."""
    try:
        if not is_music_or_fx(meta) or "key_estimate" in meta:
            return meta
        return {**meta, **key_fields(path)}
    except Exception as e:
        logger.info("Key estimate skipped for %s: %s", path, e)
        return meta
