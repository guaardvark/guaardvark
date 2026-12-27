#!/usr/bin/env python3
"""Write an edit in a style as an editable Shotcut project, and optionally render it with melt.

    .venv/bin/python tools/project.py EDIT.json [--style ID] [--export PRESET] [--out DIR] [--render]

The lettering goes in as full-frame RGBA clips under OUT/alpha/. melt is CANE_MELT, else the first one cane/config.py finds: on PATH, then inside an installed Shotcut (snap, Flatpak, a portable build under ~/Applications, the macOS app).
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cane import service  # noqa: E402
from cane.edit import EditError, open_edit  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("edit")
    ap.add_argument("--style")
    ap.add_argument("--export")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "out"))
    ap.add_argument("--workers", type=int)
    ap.add_argument("--render", action="store_true", help="render the project with melt to OUT/<name>_melt.mp4")
    args = ap.parse_args()

    try:
        edit, style, warnings = open_edit(args.edit, args.style)
    except EditError as e:
        for p in e.problems:
            print(p, file=sys.stderr)
        return 1
    for p in warnings:
        print(p, file=sys.stderr)
    t0 = time.time()
    try:
        result = service.project(edit, style, Path(args.out), export=args.export, melt_render=args.render,
                                 workers=args.workers)
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(result), f"{time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
