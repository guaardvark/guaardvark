"""Split a song into its lead vocal and the band.

Network: Mel-Band RoFormer with the published vocal-model weights (registry
row ``melband-roformer-vocals``). The song is read and written through ffmpeg
at 44.1 kHz stereo, run in 8 s windows with 50% overlap and a linear
cross-fade, and the band is the mix minus the vocal, so the two always sum to
the input.

    python -m backend.services.vocal_separation.runner <song> <out_dir> [--device cuda]

prints one JSON line: {"vocals_path", "band_path", "seconds", "peak_vram_mib"}.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

SEPARATOR_MODEL_ID = "melband-roformer-vocals"
SAMPLE_RATE = 44100
# The configuration the published vocal weights were trained with.
MODEL_CONFIG = dict(dim=384, depth=6, stereo=True, num_stems=1, time_transformer_depth=1, freq_transformer_depth=1,
                    num_bands=60, dim_head=64, heads=8, sample_rate=SAMPLE_RATE, stft_n_fft=2048,
                    stft_hop_length=441, stft_win_length=2048, mask_estimator_depth=2)
CHUNK = 352_800  # 8 s
SEPARATE_TIMEOUT_S = 900


def separator_weights() -> Optional[Path]:
    """Path of the installed weights, or None when the row is not installed."""
    from backend.services.video_model_registry import (
        VIDEO_MODEL_REGISTRY, is_model_installed, resolve_entry_dir,
    )
    entry = VIDEO_MODEL_REGISTRY.get(SEPARATOR_MODEL_ID) or {}
    if not is_model_installed(SEPARATOR_MODEL_ID):
        return None
    return resolve_entry_dir(entry) / entry["files"][0]["dst"]


def separate_vocals(song_path: str, out_dir: str, *, device: str = "cuda",
                    timeout_s: int = SEPARATE_TIMEOUT_S) -> dict:
    """Write vocals.wav and band.wav into ``out_dir``; returns the runner's JSON
    plus ``separator``. Raises RuntimeError with the child's last line on failure."""
    weights = separator_weights()
    if weights is None:
        raise RuntimeError("The vocal separator is not installed. Install it from Manage Video Models "
                           "(it comes with Wan 2.2 S2V).")
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parents[3]
    proc = subprocess.run(
        [sys.executable, "-m", "backend.services.vocal_separation.runner", str(song_path), str(out_dir),
         "--device", device, "--weights", str(weights)],
        cwd=str(root), capture_output=True, text=True, timeout=timeout_s,
    )
    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.startswith("{")]
    if proc.returncode != 0 or not lines:
        tail = ((proc.stderr or "").strip().splitlines() or ["no output"])[-1]
        raise RuntimeError(f"Vocal separation failed: {tail}")
    result = json.loads(lines[-1])
    result["separator"] = SEPARATOR_MODEL_ID
    return result


def _read(path: str):
    import numpy as np
    import torch
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "2", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return torch.from_numpy(np.frombuffer(raw, np.float32).copy()).view(-1, 2).t().contiguous()


def _write(path: Path, audio) -> None:
    pcm = audio.t().contiguous().numpy().astype("float32").tobytes()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", "2", "-i", "-",
                    "-c:a", "pcm_s16le", str(path)], input=pcm, check=True)


def _separate(model, mix, device: str):
    """Overlap-add over 8 s windows; edges are reflect-padded so the first and
    last windows see real context."""
    import torch
    import torch.nn.functional as F

    length = mix.shape[1]
    step, fade = CHUNK // 2, CHUNK // 10
    border = CHUNK - step
    padded = length > 2 * border
    x = F.pad(mix, (border, border), mode="reflect") if padded else mix
    window = torch.ones(CHUNK)
    window[-fade:] *= torch.linspace(1, 0, fade)
    window[:fade] *= torch.linspace(0, 1, fade)
    window = window.to(device)
    x = x.to(device)
    out = torch.zeros_like(x)
    weight = torch.zeros_like(x)
    total = x.shape[1]
    with torch.inference_mode():
        for i in range(0, total, step):
            part = x[:, i:i + CHUNK]
            n = part.shape[-1]
            if n < CHUNK:
                part = F.pad(part, (0, CHUNK - n), mode="reflect" if n > CHUNK // 2 + 1 else "constant")
            y = model(part.unsqueeze(0))[0]
            w = window.clone()
            if i == 0:
                w[:fade] = 1
            elif i + CHUNK >= total:
                w[-fade:] = 1
            out[..., i:i + n] += y[..., :n] * w[:n]
            weight[..., i:i + n] += w[:n]
    vocals = out / weight.clamp(min=1e-8)
    if padded:
        vocals = vocals[..., border:-border]
    return vocals.cpu()


def main(argv=None) -> int:
    import argparse

    import torch
    from safetensors.torch import load_file

    from backend.services.vocal_separation.mel_band_roformer import MelBandRoformer

    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("out_dir")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--weights", default=None)
    args = ap.parse_args(argv)
    weights = args.weights or str(separator_weights() or "")
    if not weights or not os.path.exists(weights):
        print("vocal separator weights are not installed", file=sys.stderr)
        return 2
    device = args.device if (args.device != "cuda" or torch.cuda.is_available()) else "cpu"
    t0 = time.time()
    model = MelBandRoformer(**MODEL_CONFIG).eval()
    model.load_state_dict({k: v.float() for k, v in load_file(weights).items()}, strict=True)
    model.to(device)
    mix = _read(args.song)
    if device.startswith("cuda"):
        torch.cuda.reset_peak_memory_stats()
    vocals = _separate(model, mix, device)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    vocals_path, band_path = out / "vocals.wav", out / "band.wav"
    _write(vocals_path, vocals)
    _write(band_path, mix - vocals)
    peak = int(torch.cuda.max_memory_allocated() / 2**20) if device.startswith("cuda") else 0
    print(json.dumps({"vocals_path": str(vocals_path), "band_path": str(band_path),
                      "seconds": round(time.time() - t0, 2), "song_seconds": round(mix.shape[1] / SAMPLE_RATE, 2),
                      "device": device, "peak_vram_mib": peak}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
