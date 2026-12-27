#!/usr/bin/env python3
"""Render the sample edit's frames and compare them with the recorded hashes.

    .venv/bin/python tools/golden.py            compare; exit 1 on any changed frame
    .venv/bin/python tools/golden.py --update   record the current frames as the reference

The reference (examples/sample.golden.json) holds one hash per frame and the versions that
drew them. A different skia or ffmpeg can change pixels on its own, so a mismatch reports
the versions as well as the frames.
"""
import argparse
import json
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cane import render as R  # noqa: E402
from cane.edit import open_edit  # noqa: E402

EDIT = ROOT / "examples" / "sample.edit.json"
GOLDEN = ROOT / "examples" / "sample.golden.json"


def versions() -> dict:
    ff = subprocess.run([R.FFMPEG, "-version"], capture_output=True, text=True).stdout.splitlines()[0].split()[2]
    return {"skia-python": version("skia-python"), "uharfbuzz": version("uharfbuzz"), "numpy": version("numpy"),
            "ffmpeg": ff}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true")
    args = ap.parse_args()
    if subprocess.run([sys.executable, str(ROOT / "tools" / "sample.py")]).returncode:
        return 1
    edit, style, _ = open_edit(EDIT)
    plan = R.Plan(style, edit)
    hashes = R.frame_hashes(plan)
    now = {"edit": EDIT.name, "export": plan.export_name, "versions": versions(), "frames": hashes}
    if args.update:
        GOLDEN.write_text(json.dumps(now, indent=1) + "\n")
        print(f"recorded {len(hashes)} frames")
        return 0
    ref = json.loads(GOLDEN.read_text())
    changed = [i for i, (a, b) in enumerate(zip(ref["frames"], hashes)) if a != b]
    if len(ref["frames"]) != len(hashes):
        print(f"frame count {len(hashes)}, reference has {len(ref['frames'])}")
    if changed:
        fps = plan.fps
        print(f"{len(changed)} of {len(hashes)} frames differ; first at frame {changed[0]} ({changed[0] / fps:.3f} s), "
              f"last at frame {changed[-1]} ({changed[-1] / fps:.3f} s)")
    if ref["versions"] != now["versions"]:
        print(f"versions differ: reference {ref['versions']}, here {now['versions']}")
    if changed or len(ref["frames"]) != len(hashes):
        return 1
    print(f"{len(hashes)} frames match")
    return 0


if __name__ == "__main__":
    sys.exit(main())
