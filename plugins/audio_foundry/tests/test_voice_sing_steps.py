"""The arithmetic of backends/voice_sing.py that needs no model: where the
vocal is cut for conversion, how the new vocal follows the original's
loudness, and the remix. The separator, the conversion and the WORLD melody
step need weights or the pyworld package and are measured on real songs
instead (the module docstring records the numbers).
"""
from __future__ import annotations

import numpy as np
import pytest

from backends import voice_sing

SR = 16000


def _tone(seconds: float, sr: int = SR, level: float = 0.3) -> np.ndarray:
    t = np.arange(int(seconds * sr)) / sr
    return (level * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def test_a_short_vocal_is_one_piece():
    vocal = _tone(12)
    assert voice_sing._piece_bounds(vocal, SR) == [(0, len(vocal))]


def test_pieces_cover_the_vocal_and_cut_in_the_quiet():
    vocal = _tone(45)
    # Half a second of silence inside the search window of the first cut.
    vocal[int(18.0 * SR):int(18.5 * SR)] = 0.0
    bounds = voice_sing._piece_bounds(vocal, SR)
    assert bounds[0][0] == 0 and bounds[-1][1] == len(vocal)
    assert all(a[1] == b[0] for a, b in zip(bounds, bounds[1:]))
    assert all(end - start <= voice_sing.VC_PIECE_S * SR for start, end in bounds)
    assert 18.0 * SR <= bounds[0][1] <= 18.5 * SR


def test_the_new_vocal_is_silent_where_the_original_is():
    original = _tone(4)
    original[: 2 * SR] = 0.0
    new = _tone(4, level=0.2)
    shaped = voice_sing.follow_dynamics(original, SR, new, SR)
    assert np.abs(shaped[: int(1.8 * SR)]).max() < 1e-3
    assert np.abs(shaped[int(2.5 * SR):]).max() > 0.1


def test_a_quiet_stretch_is_not_raised_past_the_cap():
    original = _tone(4)
    new = _tone(4)
    new[2 * SR:] *= 0.01
    shaped = voice_sing.follow_dynamics(original, SR, new, SR)
    late = shaped[int(2.5 * SR):int(3.5 * SR)]
    # Overall loudness is matched first, then each frame gains at most DYNAMICS_MAX_GAIN.
    overall = np.sqrt(np.mean(original ** 2)) / np.sqrt(np.mean(new ** 2))
    assert np.abs(late).max() <= 0.3 * 0.01 * max(overall, 1.0) * voice_sing.DYNAMICS_MAX_GAIN * 1.05


def test_the_remix_keeps_the_backing_length_and_the_old_vocal_loudness():
    sr = voice_sing.SEPARATOR_SR
    backing = np.zeros((2, 2 * sr), dtype=np.float32)
    original = np.stack([_tone(2, sr, 0.2)] * 2)
    new = _tone(1.5, voice_sing.VC_SR, 0.05)
    mix = voice_sing.remix(backing, original, new, voice_sing.VC_SR)
    assert mix.shape == backing.shape
    assert np.sqrt(np.mean(mix[0] ** 2)) == pytest.approx(np.sqrt(np.mean(original.mean(0) ** 2)), rel=0.05)


def test_the_remix_is_scaled_down_rather_than_clipped():
    sr = voice_sing.SEPARATOR_SR
    backing = np.stack([_tone(1, sr, 0.9)] * 2)
    original = np.stack([_tone(1, sr, 0.9)] * 2)
    mix = voice_sing.remix(backing, original, _tone(1, voice_sing.VC_SR, 0.9), voice_sing.VC_SR)
    assert np.abs(mix).max() <= 1.0
