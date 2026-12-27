#!/usr/bin/env python3
"""Make the pack's stings from nothing but arithmetic.

    .venv/bin/python tools/stings.py            write assets/stings/*.wav
    .venv/bin/python tools/stings.py --check    say whether the files on disk are what this makes

Every sound here is computed: sine and sawtooth tones, seeded noise, envelopes. No recording,
sample, preset or model is read, so nobody else has a claim on the files and they ship under the
pack's own license. The same run always writes the same bytes; the ledger's sha256 rows are
those bytes.

Needs numpy only.
"""
import argparse
import hashlib
import sys
import wave
from pathlib import Path
from typing import Callable, Dict, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "stings"
SR = 44100
PEAK = 10 ** (-3.0 / 20)   # every sting peaks at -3 dBFS; the style's own gain sets how loud it plays


def _t(seconds: float) -> np.ndarray:
    return np.arange(int(round(seconds * SR))) / SR


def _phase(freq: np.ndarray) -> np.ndarray:
    """The running phase of a tone whose pitch changes sample by sample."""
    return 2 * np.pi * np.cumsum(freq) / SR


def _noise(n: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).uniform(-1.0, 1.0, n)


def _band(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """Keep lo..hi Hz, with raised-cosine edges a third of an octave wide so nothing rings."""
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    gain = np.ones_like(f)
    if lo > 0:
        gain *= np.clip((np.log2(np.maximum(f, 1e-9) / lo) + 1 / 3) * 3, 0, 1)
    if hi < SR / 2:
        gain *= np.clip((np.log2(hi / np.maximum(f, 1e-9)) + 1 / 3) * 3, 0, 1)
    gain = 0.5 - 0.5 * np.cos(np.pi * gain)
    return np.fft.irfft(spec * gain, len(x))


def _env(n: int, attack: float, release: float) -> np.ndarray:
    """Up over `attack` seconds, flat, down over `release` seconds."""
    e = np.ones(n)
    a, r = int(attack * SR), int(release * SR)
    if a:
        e[:a] = 0.5 - 0.5 * np.cos(np.pi * np.arange(a) / a)
    if r:
        e[-r:] *= 0.5 + 0.5 * np.cos(np.pi * np.arange(r) / r)
    return e


def _saw(freq: np.ndarray, harmonics: int = 24) -> np.ndarray:
    """A sawtooth built from its harmonics, each left out once it would pass 16 kHz."""
    ph = _phase(freq)
    out = np.zeros_like(ph)
    for k in range(1, harmonics + 1):
        out += np.where(freq * k < 16000, np.sin(k * ph) / k, 0.0)
    return out


def _pad(x: np.ndarray, seconds: float) -> np.ndarray:
    n = int(round(seconds * SR))
    return np.pad(x, (0, max(0, n - len(x))))[:n]


def airhorn() -> Tuple[np.ndarray, np.ndarray]:
    """Three detuned horns a rough interval apart, clipped for rasp, sagging as the air runs out."""
    t = _t(2.0)
    sag = 1.0 - 0.06 * np.clip((t - 1.45) / 0.5, 0, 1) ** 2
    wobble = 1.0 + 0.004 * np.sin(2 * np.pi * 5.5 * t)
    voices = [_saw(f * sag * wobble * (1 + d)) for f, d in ((349.0, -0.004), (440.0, 0.003), (466.0, 0.006))]
    env = _env(len(t), 0.012, 0.3) * (1.0 - 0.25 * np.clip((t - 1.4) / 0.6, 0, 1))
    left = np.tanh(2.6 * (voices[0] + 0.8 * voices[1] + 0.5 * voices[2]) / 2.3) * env
    right = np.tanh(2.6 * (0.5 * voices[0] + 0.8 * voices[1] + voices[2]) / 2.3) * env
    return _band(left, 180, 10000), _band(right, 180, 10000)


def boing() -> Tuple[np.ndarray, np.ndarray]:
    """A spring: the pitch drops fast, and a wide wobble slows down as it dies away."""
    t = _t(1.0)
    base = 120.0 + 150.0 * np.exp(-t / 0.07)
    rate = 9.0 + 22.0 * np.exp(-t / 0.3)
    wob = 1.0 + 0.32 * np.exp(-t / 0.55) * np.sin(_phase(rate))
    ph = _phase(base * wob)
    x = (np.sin(ph) + 0.45 * np.sin(2 * ph) + 0.2 * np.sin(3 * ph)) * np.exp(-t / 0.3) * _env(len(t), 0.003, 0.08)
    return x, x


def ding() -> Tuple[np.ndarray, np.ndarray]:
    """A small bell: a strike tone and partials at a bell's uneven spacings, each ringing out at its own rate."""
    t = _t(1.5)
    x = np.zeros_like(t)
    for ratio, level, decay in ((1.0, 1.0, 0.55), (2.76, 0.55, 0.32), (5.4, 0.3, 0.18), (8.93, 0.16, 0.09), (0.5, 0.25, 0.7)):
        x += level * np.sin(2 * np.pi * 1568.0 * ratio * t) * np.exp(-t / decay)
    x *= _env(len(t), 0.001, 0.1)
    beat = 0.02 * np.sin(2 * np.pi * 3.0 * t)   # the slow shimmer of a bell that is not quite round
    return x * (1 + beat), x * (1 - beat)


def record() -> Tuple[np.ndarray, np.ndarray]:
    """A record pulled back under the needle: a band of hiss and a tone swept up, then down, then cut dead."""
    t = _t(0.5)
    n = len(t)
    sweep = np.where(t < 0.16, 300 + 2600 * (t / 0.16) ** 1.5, 2900 * np.exp(-(t - 0.16) / 0.09) + 90)
    grain = _band(_noise(n, 7), 0, 900)
    hiss = grain * np.sin(_phase(sweep)) * 2.2
    tone = 0.5 * np.sin(_phase(sweep * 0.5))
    gate = _env(n, 0.004, 0.006)
    gate[int(0.44 * SR):] = 0.0   # the hard stop
    x = _pad((hiss + tone) * gate * (0.6 + 0.4 * np.sin(2 * np.pi * 38 * t) ** 2), 1.0)
    return x, x


def stamp() -> Tuple[np.ndarray, np.ndarray]:
    """A rubber stamp hitting the desk: a click, a knock and a low thud under them."""
    t = _t(1.0)
    n = len(t)
    thud = np.sin(_phase(48.0 + 60.0 * np.exp(-t / 0.03))) * np.exp(-t / 0.16)
    knock = 0.6 * np.sin(2 * np.pi * 190.0 * t) * np.exp(-t / 0.035)
    click = 0.7 * _band(_noise(n, 11), 900, 6000) * np.exp(-t / 0.006)
    x = np.tanh(1.8 * (thud + knock + click)) * _env(n, 0.0005, 0.2)
    return x, x


def whoosh() -> Tuple[np.ndarray, np.ndarray]:
    """Air rushing past: a band of noise that rises and falls in pitch while it crosses from left to right."""
    t = _t(1.0)
    n = len(t)
    centre = 350.0 + 2600.0 * np.exp(-((t - 0.45) / 0.2) ** 2)
    grain = _band(_noise(n, 3), 0, 2200)
    x = grain * np.sin(_phase(centre)) + 0.35 * _band(_noise(n, 5), 150, 1200)
    x *= np.exp(-((t - 0.45) / 0.24) ** 2) * _env(n, 0.02, 0.1)
    pan = np.clip((t - 0.15) / 0.6, 0, 1)
    return x * np.cos(pan * np.pi / 2), x * np.sin(pan * np.pi / 2)


STINGS: Dict[str, Callable[[], Tuple[np.ndarray, np.ndarray]]] = {
    "airhorn": airhorn, "boing": boing, "ding": ding, "record": record, "stamp": stamp, "whoosh": whoosh,
}


def render(name: str) -> bytes:
    """The sting as the bytes of its WAV file: 44.1 kHz, stereo, 16 bit."""
    left, right = STINGS[name]()
    pair = np.stack([left, right], axis=1)
    pair = pair / np.max(np.abs(pair)) * PEAK
    pcm = np.round(pair * 32767).astype("<i2")
    import io
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="compare with the files on disk; write nothing")
    args = ap.parse_args()
    differ = []
    for name in STINGS:
        data, path = render(name), OUT / f"{name}.wav"
        digest = hashlib.sha256(data).hexdigest()
        if args.check:
            same = path.is_file() and path.read_bytes() == data
            print(f"{'same' if same else 'DIFFERS'}  {path.name}  {digest}")
            if not same:
                differ.append(name)
        else:
            OUT.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            print(f"wrote  {path.name}  {digest}")
    return 1 if differ else 0


if __name__ == "__main__":
    sys.exit(main())
