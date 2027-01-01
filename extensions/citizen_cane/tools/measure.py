#!/usr/bin/env python3
"""Measure two videos with Guaardvark's style measure engine and print distance() between them.

Runs under Guaardvark's backend Python (it imports backend.services.video_style):

    cd "$GUAARDVARK_ROOT" && backend/venv/bin/python <pack>/tools/measure.py A.mp4 B.mp4 OUT_DIR

Prints one JSON object: the distance per preset and the headline measurements of each side.
"""
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")
sys.path.insert(0, os.getcwd())

from backend.services.video_style import analyze_video, distance  # noqa: E402


def headline(p):
    c, lk, b = p.get("cutting") or {}, p.get("look") or {}, p.get("beat_sync") or {}
    return {k: v for k, v in {
        "shots": c.get("shot_count"), "median_shot_s": c.get("msl_s"), "mean_shot_s": c.get("asl_s"),
        "cuts_on_beat": b.get("frac_cuts_on_beat"), "motion_mix": p.get("motion_mix"),
        "tone_p50": (lk.get("tone_curve_p") or {}).get("p50"), "saturation": lk.get("saturation_mean"),
        "cct_k": lk.get("cct_k_median"),
    }.items() if v is not None}


def main(a, b, out):
    out = Path(out)
    pa = analyze_video(a, out / "a", name="a")["profile"]
    pb = analyze_video(b, out / "b", name="b")["profile"]
    res = {"a": str(a), "b": str(b),
           "distance": {p: distance(pa, pb, preset=p) for p in ("all", "pacing-only", "look-only")},
           "a_profile": headline(pa), "b_profile": headline(pb)}
    (out / "distance.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res))


if __name__ == "__main__":
    main(*sys.argv[1:4])
