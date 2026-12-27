"""One job, in its own process:  python -m cane.job_run JOB_DIR

Reads JOB_DIR/request.json, works in JOB_DIR, and writes result.json: {"ok": true,
"result": ...} or {"ok": false, "error": ..., "problems": [...]}. progress.json is rewritten
as the work moves on. Run as a program it lowers its own priority, so a render never starves
the machine it shares.
"""
from __future__ import annotations

import dataclasses
import os
import sys
import time
import traceback
from pathlib import Path

from . import config, service
from .edit import EditError, prepare_edit
from .jobs import read_json, write_json

NICE = 10


def main(folder: Path) -> int:
    req = read_json(folder / "request.json")
    cfg = config.load()
    last = [0.0]

    def progress(stage: str, done: int, total: int) -> None:
        now = time.time()
        if now - last[0] >= 0.5 or done == total:
            last[0] = now
            write_json(folder / "progress.json", {"stage": stage, "done": done, "total": total, "at": now})

    try:
        if not isinstance(req, dict):
            raise ValueError(f"{folder / 'request.json'} is missing or cannot be read, so there is nothing to run")
        opts = req.get("options") or {}
        if req["kind"] == "arrange":
            # A caller on this machine may point at footage anywhere on it; the API decides who that is.
            acfg = dataclasses.replace(cfg, media_roots=()) if req.get("local") else cfg
            result = service.arrange(req["source"], req["style"], opts, out_dir=folder, cfg=acfg, progress=progress)
        else:
            roots = [Path(r).resolve() for r in req.get("roots") or []]

            def allowed(path: Path) -> bool:
                p = Path(path).resolve()
                return cfg.allows(p) or any(p == r or r in p.parents for r in roots)

            edit, style, _ = prepare_edit(req["edit"], base=cfg.base, style_id=req["style"], allowed=allowed)
            if req["kind"] == "render":
                result = service.render(edit, style, folder, alpha_clips=bool(opts.get("alpha_clips")),
                                        workers=opts.get("workers"), progress=progress)
            elif req["kind"] == "full":
                result = service.full(edit, style, folder, workers=opts.get("workers"), cfg=cfg, progress=progress)
            else:
                result = service.project(edit, style, folder, melt_render=bool(opts.get("melt_render")),
                                         workers=opts.get("workers"), cfg=cfg, progress=progress)
    except EditError as e:
        write_json(folder / "result.json", {"ok": False, "error": str(e), "problems": [
            {"where": p.where, "message": p.message, "severity": p.severity} for p in e.problems]})
        return 1
    except service.Unavailable as e:
        write_json(folder / "result.json", {"ok": False, "error": str(e)})
        return 1
    except Exception as e:  # the record must say why, whatever went wrong
        traceback.print_exc()
        write_json(folder / "result.json", {"ok": False, "error": f"{type(e).__name__}: {e}"})
        return 1
    write_json(folder / "result.json", {"ok": True, "result": result})
    return 0


if __name__ == "__main__":
    try:
        os.nice(NICE)
    except (AttributeError, OSError):
        pass  # no priorities on this system, or not allowed to change them
    sys.exit(main(Path(sys.argv[1])))
