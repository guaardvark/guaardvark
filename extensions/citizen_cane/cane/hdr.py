"""HDR footage (HLG from phones, PQ) as the standard-range picture a player shows.

The conversion is a color table ffmpeg applies with lut3d, a filter every ffmpeg has; zscale and
libplacebo are missing from common builds (Homebrew's among them).
"""
from __future__ import annotations

import functools
import tempfile
from pathlib import Path

import numpy as np

TRANSFERS = {"arib-std-b67": "hlg", "smpte2084": "pq"}

WHITE = 203.0    # nits of diffuse white in HDR (ITU-R BT.2408), which becomes standard-range white
PEAK = 1000.0    # nits of the brightest highlight kept; HLG's nominal display
KNEE = 0.5       # of white: below it light is unchanged, above it highlights are rolled off
SIZE = 33

_LUMA_2020 = np.array([0.2627, 0.6780, 0.0593])
_TO_709 = np.array([[1.6605, -0.5876, -0.0728], [-0.1246, 1.1329, -0.0083], [-0.0182, -0.1006, 1.1187]])


def _light(signal: np.ndarray, kind: str) -> np.ndarray:
    """Displayed light in nits of a coded BT.2020 picture (ITU-R BT.2100)."""
    if kind == "pq":
        m1, m2, c1, c2, c3 = 2610 / 16384, 2523 / 32, 3424 / 4096, 2413 / 128, 2392 / 128
        e = signal ** (1 / m2)
        return 10000 * (np.maximum(e - c1, 0) / (c2 - c3 * e)) ** (1 / m1)
    a, b, c = 0.17883277, 0.28466892, 0.55991073
    scene = np.where(signal <= 0.5, signal ** 2 / 3, (np.exp((signal - c) / a) + b) / 12)
    return PEAK * (scene @ _LUMA_2020)[..., None] ** 0.2 * scene


def _roll_off(x: np.ndarray) -> np.ndarray:
    """Unchanged to KNEE, then a smooth curve that takes PEAK to 1."""
    top = PEAK / WHITE
    a = -KNEE ** 2 * (top - 1) / (KNEE ** 2 - 2 * KNEE + top)
    b = (KNEE ** 2 - 2 * KNEE * top + top) / (top - 1)
    x = np.minimum(x, top)
    return np.where(x <= KNEE, x, (b * b + 2 * b * KNEE + KNEE ** 2) / (b - a) * (x + a) / (x + b))


def to_standard(signal: np.ndarray, kind: str) -> np.ndarray:
    """Coded HDR RGB (0 to 1, last axis) as coded BT.709 RGB for a BT.1886 display."""
    rgb = np.maximum((_light(signal, kind) / WHITE) @ _TO_709.T, 0)
    brightest = np.maximum(rgb.max(axis=-1, keepdims=True), 1e-9)   # one factor for the three keeps the hue
    return np.clip(rgb * _roll_off(brightest) / brightest, 0, 1) ** (1 / 2.4)


@functools.lru_cache(maxsize=None)
def _tables() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="cane-color-")


@functools.lru_cache(maxsize=None)
def table(transfer: str) -> Path:
    """The .cube file for one of TRANSFERS, written once per process."""
    kind, axis = TRANSFERS[transfer], np.linspace(0, 1, SIZE)
    b, g, r = np.meshgrid(axis, axis, axis, indexing="ij")           # red changes fastest in a .cube
    out = to_standard(np.stack([r, g, b], axis=-1), kind).reshape(-1, 3)
    path = Path(_tables().name) / f"{kind}.cube"
    path.write_text(f"LUT_3D_SIZE {SIZE}\n" + "\n".join("%.6f %.6f %.6f" % tuple(row) for row in out) + "\n")
    return path
