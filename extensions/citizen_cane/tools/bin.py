#!/usr/bin/env python3
"""A song and a folder of takes as an editable Shotcut project with the cuts on the song's bars.

    .venv/bin/python tools/bin.py SONG TAKES_DIR -o OUT_DIR [--style ID] [--export PRESET]
                                 [--bars-per-cut N] [--pins pins.json] [--seed S] [--render]

Writes OUT_DIR/bin.edit.json (the cut as a gx.edit/1 edit), OUT_DIR/beats.json (what was heard in
the song), OUT_DIR/plan.json (the cut in sentences, with every problem) and OUT_DIR/project.mlt.
Takes are the video files directly in TAKES_DIR. pins.json maps a take's file name to the song
time, in seconds, where it must start: {"verse1.mp4": 12.5}. The cut itself is made by the
arranger (cane/arrange.py); tools/cut.py is the same call for any source.

The beat analysis needs librosa and the project writer needs skia; whichever this Python lacks
runs under the other one (Guaardvark's backend Python for librosa, the pack's .venv for skia).
"""
import argparse
import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cane import arrange, config, service  # noqa: E402
from cane.edit import open_edit  # noqa: E402

DEFAULT_STYLE = "walkthrough"   # plain hard cuts on a 16:9 frame, no camera move


def _project(edit_path: Path, out: Path, render: bool) -> dict:
    """The edit's Shotcut project, here if skia is installed, else under the pack's own Python."""
    try:
        import skia  # noqa: F401
    except ImportError:
        exe = os.environ.get("CANE_PACK_PYTHON") or str(ROOT / ".venv" / "bin" / "python")
        if not Path(exe).is_file():
            raise RuntimeError(f"skia is not installed here and {exe} does not exist; set CANE_PACK_PYTHON")
        r = subprocess.run([exe, str(ROOT / "tools" / "project.py"), str(edit_path), "--out", str(out)]
                           + (["--render"] if render else []), capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"tools/project.py under {exe} failed: {r.stderr[-800:]}")
        line = r.stdout.strip().splitlines()[-1]
        return json.loads(line[:line.rindex("}") + 1])
    edit, style, _ = open_edit(edit_path)
    return service.project(edit, style, out, melt_render=render)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("song")
    ap.add_argument("takes", help="folder of takes; only the video files directly in it are used")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--style", default=DEFAULT_STYLE)
    ap.add_argument("--export", help="export preset; default: the style's")
    ap.add_argument("--bars-per-cut", type=int, default=2)
    ap.add_argument("--beats-per-bar", type=int, default=4)
    ap.add_argument("--pins", help="JSON object: take file name -> song time in seconds where it must start")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--beats", help="a beats.json from an earlier run, instead of listening again")
    ap.add_argument("--render", action="store_true", help="also render the project with melt to OUT/project_melt.mp4")
    args = ap.parse_args()

    out = Path(args.out)
    try:
        try:
            style = service.get_style(args.style)
        except service.NotFound:
            raise ValueError(f"there is no style '{args.style}'")
        pins = json.loads(Path(args.pins).read_text(encoding="utf-8")) if args.pins else {}
        heard = json.loads(Path(args.beats).read_text(encoding="utf-8")) if args.beats else None
    except (ValueError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    # The arranger makes the cut, the same one the page and the chat tools get. This tool keeps
    # the style's own frame unless --export names another, and reads footage wherever it is: it
    # is run by a person at this machine.
    options = {"frame": args.export or style["gx_style"]["export"]["default"], "bars_per_cut": args.bars_per_cut,
               "beats_per_bar": args.beats_per_bar, "seed": args.seed, "pins": pins, "name": "project",
               **({"beats": heard} if heard is not None else {})}
    source = {"kind": "folder", "folder": str(Path(args.takes).resolve()), "song": str(Path(args.song).resolve())}
    plan = arrange.build(source, args.style, options, out_dir=out,
                         cfg=dataclasses.replace(config.load(), media_roots=()))
    for p in plan["problems"]:
        print(p["say"], file=sys.stderr)
    if not plan["ok"]:
        return 1
    edit_path = out / "bin.edit.json"
    os.replace(out / "edit.json", edit_path)
    try:
        result = _project(edit_path, out, args.render)
    except (ValueError, RuntimeError) as e:
        print(e, file=sys.stderr)
        return 1
    cuts, prov = plan["cuts"], plan["edit"]["provenance"]
    if heard is None:
        heard = json.loads((out / "beats.json").read_text(encoding="utf-8"))
    print(json.dumps({"edit": str(edit_path), "project": result.get("project"), "render": result.get("out"),
                      "cuts": len(cuts), "pinned": sum(c["pinned"] for c in cuts),
                      "slowed": sum("speed" in c for c in cuts), "takes": len(plan["source"]["files"]),
                      "takes_used": len({c["file"] for c in cuts}), "takes_left_out": prov["takes_left_out"],
                      "cuts_off_bar": prov["cuts_off_bar"], "seconds": round(plan["seconds"], 3),
                      "tempo": prov.get("tempo"), "bars": len(heard["bars"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
