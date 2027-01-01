#!/usr/bin/env python3
"""Compare a render with a reference video: side-by-side contact sheet, pixel numbers, distance().

    .venv/bin/python tools/compare.py REFERENCE.mp4 RENDER.mp4 OUT_DIR [--times 0,0.5,...] [--no-measure]

- sheet.jpg: reference left, render right, at the same timestamps, each pair labelled with
  its time and mean absolute difference (0-255, RGB, at 540x960).
- whole-video SSIM and PSNR from ffmpeg at 540x960.
- distance() from Guaardvark's measure engine (tools/measure.py under the backend Python of the Guaardvark folder in GUAARDVARK_ROOT),
  unless --no-measure.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import skia

ROOT = Path(__file__).resolve().parent.parent
FFMPEG = os.environ.get("CANE_FFMPEG", "ffmpeg")
TW, TH = 540, 960


def duration(path):
    r = subprocess.run([os.environ.get("CANE_FFPROBE", "ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def frame(path, t):
    raw = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
                          "-vf", f"scale={TW}:{TH}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgba", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw[:TW * TH * 4], np.uint8).reshape(TH, TW, 4).copy()


def whole_video(a, b):
    out = {}
    for f in ("ssim", "psnr"):
        r = subprocess.run([FFMPEG, "-nostats", "-i", str(a), "-i", str(b), "-lavfi",
                            f"[0:v]scale={TW}:{TH}:flags=area[x];[1:v]scale={TW}:{TH}:flags=area[y];[x][y]{f}",
                            "-f", "null", "-"], capture_output=True, text=True)
        line = [l for l in r.stderr.splitlines() if "All:" in l or "average:" in l]
        out[f] = line[-1].split("] ", 1)[-1] if line else r.stderr[-300:]
    return out


def sheet(a, b, times, out, cols=6, label_font=ROOT / "assets/fonts/Anton-Regular.ttf"):
    tw, th, gap, lab = TW // 2, TH // 2, 8, 34
    rows = (len(times) + cols - 1) // cols
    W = cols * (2 * tw + gap) + gap
    H = rows * (th + lab) + gap
    surf = skia.Surface(W, H)
    c = surf.getCanvas()
    c.clear(skia.Color(24, 24, 24))
    font = skia.Font(skia.Typeface.MakeFromFile(str(label_font)), 22)
    paint = skia.Paint(AntiAlias=True, Color=skia.ColorWHITE)
    mip = skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kLinear)
    pairs = []
    for k, t in enumerate(times):
        fa, fb = frame(a, t), frame(b, t)
        mad = float(np.abs(fa[..., :3].astype(np.int16) - fb[..., :3].astype(np.int16)).mean())
        pairs.append({"t": t, "mad": round(mad, 2)})
        x = gap + (k % cols) * (2 * tw + gap)
        y = (k // cols) * (th + lab)
        for j, f in enumerate((fa, fb)):
            img = skia.Image.fromarray(f, colorType=skia.kRGBA_8888_ColorType).withDefaultMipmaps()
            c.drawImageRect(img, skia.Rect.MakeXYWH(x + j * tw, y + lab, tw, th), mip)
        c.drawString(f"{t:.2f}s  orig | new  MAD {mad:.1f}", x + 4, y + 26, font, paint)
    surf.makeImageSnapshot().save(str(out), skia.kJPEG, 85)
    return pairs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("reference")
    ap.add_argument("render")
    ap.add_argument("out")
    ap.add_argument("--times", help="comma list of seconds; default every 0.5 s")
    ap.add_argument("--no-measure", action="store_true")
    args = ap.parse_args()
    host = None
    if not args.no_measure:
        if not os.environ.get("GUAARDVARK_ROOT"):
            print("distance() runs under Guaardvark's backend Python: set GUAARDVARK_ROOT to the Guaardvark folder, or pass --no-measure", file=sys.stderr)
            return 1
        host = Path(os.environ["GUAARDVARK_ROOT"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    end = min(duration(args.reference), duration(args.render)) - 0.05
    times = [float(x) for x in args.times.split(",")] if args.times else \
        [round(0.5 * i, 2) for i in range(int(end / 0.5) + 1)]
    pairs = sheet(args.reference, args.render, [t for t in times if t <= end], out / "sheet.jpg")
    res = {"reference": args.reference, "render": args.render, "sheet": str(out / "sheet.jpg"),
           "durations": [duration(args.reference), duration(args.render)],
           "pairs": pairs, "mad_mean": round(sum(p["mad"] for p in pairs) / len(pairs), 2),
           "whole_video": whole_video(args.reference, args.render)}
    if host:
        r = subprocess.run([str(host / "backend/venv/bin/python"), str(ROOT / "tools/measure.py"),
                            str(Path(args.reference).resolve()), str(Path(args.render).resolve()),
                            str((out / "measure").resolve())],
                           cwd=host, capture_output=True, text=True, env={**os.environ, "ORT_DISABLE_TELEMETRY": "1"})
        if r.returncode:
            res["distance_error"] = r.stderr[-1500:]
        else:
            res["measure"] = json.loads(r.stdout.strip().splitlines()[-1])
    (out / "compare.json").write_text(json.dumps(res, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "pairs"}, indent=1))


if __name__ == "__main__":
    sys.exit(main())
