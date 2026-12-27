#!/usr/bin/env python3
"""Render an edit in a style.

    .venv/bin/python tools/render.py EDIT.json [--style ID] [--export PRESET] [--out DIR]
                                    [--alpha-clips [N,...]] [--shots N]
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cane.edit import EditError, open_edit  # noqa: E402
from cane import service  # noqa: E402
from cane.render import render_alpha_clips  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("edit")
    ap.add_argument("--style", help="style id; default: the edit's own")
    ap.add_argument("--export", help="export preset; default: the style's")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "out"))
    ap.add_argument("--workers", type=int)
    ap.add_argument("--shots", type=int, help="render only the first N shots (a quick look)")
    ap.add_argument("--alpha-clips", nargs="?", const="all",
                    help="also write each overlay as an alpha clip; optional comma list of overlay indexes")
    ap.add_argument("--no-video", action="store_true")
    args = ap.parse_args()

    try:
        edit, style, warnings = open_edit(args.edit, args.style)
    except EditError as e:
        for p in e.problems:
            print(p, file=sys.stderr)
        return 1
    for p in warnings:
        print(p, file=sys.stderr)
    if args.shots:
        edit["shots"] = edit["shots"][:args.shots]
    out = Path(args.out)
    t0 = time.time()
    if not args.no_video:
        r = service.render(edit, style, out, export=args.export, workers=args.workers)
        print(json.dumps({k: r[k] for k in ("out", "seconds", "export", "audio")}), f"{time.time() - t0:.0f}s")
    if args.alpha_clips:
        only = None if args.alpha_clips == "all" else [int(x) for x in args.alpha_clips.split(",")]
        rows = render_alpha_clips(style, edit, out / "alpha", export=args.export, workers=args.workers, only=only)
        for r in rows:
            print(r["path"], r["in_f"], r["frames"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
