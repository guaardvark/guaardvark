#!/usr/bin/env python3
"""Queue several takes of every scene on Guaardvark's night shift.

    python3 tools/takes.py TAKES.json                 # check the file and print the plan; queues nothing
    python3 tools/takes.py TAKES.json --submit        # queue every take, write the manifest
    python3 tools/takes.py TAKES.json --submit --at 2026-11-21T02:00:00Z

The file format is in cane/takes.py. Each take is one job, named "<name> · <scene> · take k/n · seed s", so
the Jobs page shows them in order and drag-and-drop works per take. --submit also checks the model against the
machine's video models. The manifest (task ids, seeds, the exact requests) goes to out/takes/ unless -o says
otherwise. The API key is read from GUAARDVARK_API_KEY, or from --env-file (a Guaardvark .env).
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cane.takes import Guaardvark, TakesError, manifest, plan  # noqa: E402


def api_key(env_file: str = None) -> str:
    if os.environ.get("GUAARDVARK_API_KEY"):
        return os.environ["GUAARDVARK_API_KEY"]
    if env_file and Path(env_file).is_file():
        for line in Path(env_file).read_text().splitlines():
            if line.startswith("GUAARDVARK_API_KEY="):
                return line.split("=", 1)[1].strip().strip("'\"")
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--submit", action="store_true", help="queue the takes (default: print the plan only)")
    ap.add_argument("--at", help="run at this UTC time instead of the night shift (ISO 8601)")
    ap.add_argument("--base", default="http://127.0.0.1:5000", help="Guaardvark's address")
    ap.add_argument("--env-file", help="read GUAARDVARK_API_KEY from this .env when it is not in the environment")
    ap.add_argument("-o", "--out", help="manifest path (default out/takes/<name>-<time>.json)")
    args = ap.parse_args()

    spec = json.loads(Path(args.file).read_text(encoding="utf-8"))
    gx = Guaardvark(args.base, api_key(args.env_file))
    try:
        takes = plan(spec, models=gx.video_models() if args.submit else None)
    except TakesError as e:
        print(f"{args.file}: cannot queue:\n" + "\n".join(f"  - {p}" for p in str(e).splitlines()), file=sys.stderr)
        return 2

    scenes = len({t.scene for t in takes})
    print(f"{len(takes)} takes of {scenes} scene(s) on {spec['model']}, "
          f"{'at ' + args.at if args.at else 'on the night shift'}")
    for t in takes:
        print(f"  {t.name}  [{t.variant}]")
    if not args.submit:
        print("Nothing queued; add --submit to queue these.")
        return 0

    queued = []
    for t in takes:
        try:
            queued.append(gx.queue(t, "at" if args.at else "night_shift", args.at))
        except RuntimeError as e:
            print(f"stopped at {t.name}: {e}", file=sys.stderr)
            break
    out = Path(args.out) if args.out else ROOT / "out" / "takes" / f"{spec['name']}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest(spec, takes[:len(queued)], queued), indent=2) + "\n", encoding="utf-8")
    print(f"queued {len(queued)} of {len(takes)}; manifest {out}")
    return 0 if len(queued) == len(takes) else 1


if __name__ == "__main__":
    sys.exit(main())
