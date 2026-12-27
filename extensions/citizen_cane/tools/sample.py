#!/usr/bin/env python3
"""Generate the synthetic footage examples/sample.edit.json cuts: test patterns and a tone, no real media.

    python3 tools/sample.py [--force]

Writes examples/media/ (ignored by git). The clips come from ffmpeg's own generators, so the
sample can be rendered on any machine and shown to anyone.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

MEDIA = Path(__file__).resolve().parent.parent / "examples" / "media"
FFMPEG = os.environ.get("CANE_FFMPEG", "ffmpeg")
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-bitexact"]

FILES = {
    # A wide clip, larger than a vertical 1080p frame needs: the crop is a downscale.
    "wide.mp4": ["-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=4", *X264],
    # A small vertical clip: the crop is an upscale, so the sharpening pass runs.
    "small.mp4": ["-f", "lavfi", "-i", "testsrc2=size=540x960:rate=30:duration=4,hue=h=120", *X264],
    "card.png": ["-f", "lavfi", "-i", "smptehdbars=size=1920x1080", "-frames:v", "1", "-bitexact"],
    "bed.wav": ["-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=8,tremolo=f=4:d=0.7",
                "-ac", "2", "-c:a", "pcm_s16le", "-bitexact"],
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="write the files again even if they exist")
    args = ap.parse_args()
    MEDIA.mkdir(parents=True, exist_ok=True)
    for name, cmd in FILES.items():
        out = MEDIA / name
        if out.exists() and not args.force:
            continue
        r = subprocess.run([FFMPEG, "-v", "error", "-y", *cmd, str(out)], capture_output=True, text=True)
        if r.returncode:
            print(f"{name}: {r.stderr.strip()[-400:]}", file=sys.stderr)
            return 1
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
