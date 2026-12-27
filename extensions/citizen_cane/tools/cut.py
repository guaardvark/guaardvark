#!/usr/bin/env python3
"""Footage and a style as a checked cut: the arranger, for any source.

    python tools/cut.py --source long_take:ID|latest|PATH [--takes DIR] --style ID -o OUT_DIR
    python tools/cut.py --source folder:DIR [--song SONG] --style ID -o OUT_DIR
    python tools/cut.py --source files:A.mp4,B.mp4 [--song SONG] --style ID -o OUT_DIR
                        [--frame source|PRESET] [--bars-per-cut N] [--beats-per-bar N] [--seed S]
                        [--pins pins.json] [--name NAME] [--check]

Writes OUT_DIR/edit.json (the cut as a gx.edit/1 edit, ready for tools/render.py and tools/project.py) and OUT_DIR/plan.json, and prints the plan as one JSON line. With --check it prints the plan as a person reads it instead: the sentences, the cut list and every problem. The exit code is 1 when the cut cannot be made.

A Long Take is named by its id (looked up in --takes, else CANE_LONG_TAKES, else long_shots/ under Guaardvark's output folder), by "latest", or by the path of its folder or project.json. This is a command for a person at this machine, so footage is read wherever it is.
"""
import argparse
import dataclasses
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cane import arrange, config  # noqa: E402

DEFAULT_STYLE = "walkthrough"   # plain hard cuts, no camera move


def parse_source(text: str, song=None, takes=None) -> dict:
    kind, _, rest = text.partition(":")
    if not rest:
        raise ValueError("--source is long_take:ID, folder:DIR or files:A,B,...")
    if kind == "long_take":
        if "/" in rest or Path(rest).exists():
            return {"kind": "long_take", "id": Path(rest).resolve().parent.name if rest.endswith(".json") else Path(rest).resolve().name,
                    "record": str(Path(rest).resolve())}
        return {"kind": "long_take", "id": rest, **({"folder": str(Path(takes).resolve())} if takes else {})}
    if kind == "folder":
        source = {"kind": "folder", "folder": str(Path(rest).resolve())}
    elif kind == "files":
        source = {"kind": "files", "files": [str(Path(f).resolve()) for f in rest.split(",") if f]}
    else:
        raise ValueError(f"there is no source kind '{kind}': use long_take, folder or files")
    if song:
        source["song"] = str(Path(song).resolve())
    return source


def show(plan: dict) -> None:
    """The plan as a person reads it."""
    for sentence in plan["summary"]:
        print(sentence)
    if plan["cuts"]:
        print()
        print(f"{'cut':>4} {'at':>9} {'length':>9} {'from':>9}  file")
        for c in plan["cuts"]:
            pin = "  (pinned)" if c["pinned"] else ""
            print(f"{c['n']:>4} {c['at_s']:>8.3f}s {c['dur_s']:>8.3f}s {c['from_s']:>8.3f}s  {c['file']}{pin}")
        f = plan["frame"]
        print(f"\n{len(plan['cuts'])} cuts, {plan['seconds']:.4f} s in all, {f['w']}x{f['h']} at {f['fps']} fps")


def main() -> int:
    ap = argparse.ArgumentParser(description="Footage and a style as a checked cut.")
    ap.add_argument("--source", required=True, help="long_take:ID|latest|PATH, folder:DIR or files:A,B,...")
    ap.add_argument("--song", help="the song the clips are cut to (folder and files); without it they play whole")
    ap.add_argument("--takes", help="the folder Long Take keeps its takes in")
    ap.add_argument("--style", default=DEFAULT_STYLE)
    ap.add_argument("-o", "--out", default=str(ROOT / "out" / "cut"))
    ap.add_argument("--frame", default="source", help="\"source\" (the footage's own size and rate) or one of the style's presets")
    ap.add_argument("--bars-per-cut", type=int, default=2)
    ap.add_argument("--beats-per-bar", type=int, default=4)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--pins", help="JSON object: clip file name -> song time in seconds where it must start")
    ap.add_argument("--name", help="names the output files")
    ap.add_argument("--check", action="store_true", help="print the sentences, the cut list and the problems")
    args = ap.parse_args()

    try:
        source = parse_source(args.source, args.song, args.takes)
        pins = json.loads(Path(args.pins).read_text(encoding="utf-8")) if args.pins else {}
    except (ValueError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    options = {"frame": args.frame, "bars_per_cut": args.bars_per_cut, "beats_per_bar": args.beats_per_bar,
               "seed": args.seed, "pins": pins, **({"name": args.name} if args.name else {})}
    cfg = dataclasses.replace(config.load(), media_roots=())
    plan = arrange.build(source, args.style, options, out_dir=Path(args.out), cfg=cfg)
    if args.check:
        show(plan)
    else:
        print(json.dumps({k: v for k, v in plan.items() if k != "edit"}
                         | {"edit": str(Path(args.out) / "edit.json") if plan["ok"] else None}))
    return 0 if plan["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
