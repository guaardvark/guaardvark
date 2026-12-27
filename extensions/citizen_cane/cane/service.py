"""What the pack does, as plain functions: list styles, check an edit, render it, write its
Shotcut project, arrange footage into an edit. The command-line tools, the job runner and
Guaardvark's API all call these.

Listing and checking need no render dependencies. render(), project() and full() import skia
when called, so they run only under the pack's own Python; arrange() imports the arranger when
called.

The second half is the client for the pack's sidecar (cane.server), which runs those under
the pack's Python as jobs: submit(), job(), jobs(), cancel(), remove(), about() and
ensure_running(). It uses the standard library only, so any Python can call it. The address
is CANE_SERVICE_URL, else http://127.0.0.1:$CANE_PORT.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import config as _config
from .edit import EditError, prepare_edit
from .jobs import MAX_WAIT_S
from .style import ROOT, Problem, load_style, style_files

Progress = Optional[Callable[[str, int, int], None]]   # (stage, done, total)


class NotFound(KeyError):
    pass


class Unavailable(RuntimeError):
    """A part of the pack this call needs is not in this copy of it."""


def _problem(p: Problem) -> Dict[str, str]:
    return {"where": p.where, "message": p.message, "severity": p.severity}


def _summary(style: Dict[str, Any]) -> Dict[str, Any]:
    gx = style["gx_style"]
    exports = gx["export"]["presets"]
    return {
        "id": gx["id"], "name": style["name"], "description": style["description"], "summary": gx.get("summary"),
        "family": gx.get("family"), "status": gx.get("status"), "version": gx.get("version"),
        "default_export": gx["export"]["default"],
        "exports": {k: {"w": v["w"], "h": v["h"], "fps": v["fps"]} for k, v in exports.items()},
        "presets": sorted((gx.get("graphics") or {}).get("presets") or {}),
        "cues": sorted(((gx.get("audio") or {}).get("stings") or {}).get("set") or {}),
    }


def list_styles() -> List[Dict[str, Any]]:
    return [_summary(load_style(p)) for p in style_files()]


def get_style(style_id: str) -> Dict[str, Any]:
    for p in style_files():
        if p.stem == style_id:
            return load_style(p)
    raise NotFound(style_id)


def check(edit: Dict[str, Any], *, style_id: Optional[str] = None, base: Optional[Path] = None,
          media: bool = True, cfg: Optional[_config.Config] = None) -> Dict[str, Any]:
    """Every problem with an edit, without rendering anything."""
    cfg = cfg or _config.load()
    try:
        _, _, warnings = prepare_edit(edit, base=base or cfg.base, style_id=style_id, media=media, allowed=cfg.allows)
    except EditError as e:
        return {"ok": False, "problems": [_problem(p) for p in e.problems]}
    return {"ok": True, "problems": [_problem(p) for p in warnings]}


def _frame_name(plan: Any, edit: Dict[str, Any], export: Any) -> Any:
    """What a result calls its frame: the preset's name, or for an edit with a frame of its own
    the same {"like", "w", "h", "fps"} object the edit carries, so no result names a preset whose
    size it does not have."""
    if isinstance(export or edit.get("export"), dict):
        return {"like": plan.export_name, "w": plan.W, "h": plan.H, "fps": plan.fps}
    return plan.export_name


def render(edit: Dict[str, Any], style: Dict[str, Any], out_dir: Path, *, export: Optional[str] = None,
           alpha_clips: bool = False, workers: Optional[int] = None, progress: Progress = None) -> Dict[str, Any]:
    """A prepared edit as an MP4 in out_dir; with alpha_clips, each overlay as its own clip too."""
    from . import render as R

    out_dir = Path(out_dir)
    plan = R.Plan(style, edit, export=export)
    total = plan.timeline.total_frames
    if progress:
        progress("frames", 0, total)   # the count is known before the first frames come back
    # ffmpeg writes the MP4 as it goes. It is made in a folder of its own and moved into place,
    # so the name callers look for only ever holds a whole file.
    log = R.render(style, edit, out_dir / "work" / "whole", export=export, workers=workers,
                   progress=(lambda n: progress("frames", n, total)) if progress else None)
    out = out_dir / f"{edit['name']}.mp4"
    os.replace(log["out"], out)
    log["out"] = str(out)
    result = {"kind": "render", "name": edit["name"], "style": style["gx_style"]["id"], "out": log["out"],
              "seconds": log["total"], "frames": log["frames"], "export": _frame_name(plan, edit, export),
              "size": log["size"],
              "fps": log["fps"], "audio": log["audio"]}
    if alpha_clips:
        if progress:
            progress("alpha clips", 0, 0)
        result["alpha_clips"] = R.render_alpha_clips(style, edit, Path(out_dir) / "alpha", workers=workers, plan=plan)
    return result


def project(edit: Dict[str, Any], style: Dict[str, Any], out_dir: Path, *, export: Optional[str] = None,
            melt_render: bool = False, workers: Optional[int] = None, cfg: Optional[_config.Config] = None,
            progress: Progress = None) -> Dict[str, Any]:
    """A prepared edit as an editable Shotcut project in out_dir (lettering as alpha clips beside
    it); with melt_render, also the MP4 that melt makes of it."""
    from . import render as R
    from .mlt import write_project

    cfg = cfg or _config.load()
    out_dir = Path(out_dir)
    work = out_dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    name = edit["name"]
    plan = R.Plan(style, edit, export=export)
    if progress:
        progress("alpha clips", 0, 0)
    rows = R.render_alpha_clips(style, edit, out_dir / "alpha", workers=workers, plan=plan)
    if progress:
        progress("audio", 0, 0)
    loud = R.render_audio(plan, plan.timeline.total_s, work / f"{name}_mix.wav", work)
    mlt_path = out_dir / f"{name}.mlt"
    part = work / f"{name}.mlt"   # written here, then moved, so the project is never seen half written
    info = write_project(style, edit, part, rows, master_gain_db=loud["gain_db"], plan=plan)
    os.replace(part, mlt_path)
    info["path"] = str(mlt_path)
    (work / f"{name}_mlt.json").write_text(json.dumps(info, indent=1))
    result = {"kind": "project", "name": name, "style": style["gx_style"]["id"], "project": str(mlt_path),
              "frames": info["frames"], "export": _frame_name(plan, edit, export), "size": [plan.W, plan.H],
              "fps": plan.fps,
              "video_tracks": info["video_tracks"], "audio_tracks": info["audio_tracks"], "alpha_clips": len(rows),
              "master_gain_db": loud["gain_db"]}
    if melt_render:
        if progress:
            progress("melt", 0, 0)
        e = plan.enc
        mp4 = out_dir / f"{name}_melt.mp4"
        part_mp4 = work / mp4.name
        r = subprocess.run([cfg.melt, "-quiet", str(mlt_path), "-consumer", f"avformat:{part_mp4}",
                            f"vcodec={e.get('codec', 'libx264')}", f"crf={e.get('crf', 16)}",
                            f"preset={e.get('preset', 'slow')}", f"pix_fmt={e.get('pix_fmt', 'yuv420p')}",
                            "acodec=aac", "ab=192k", "ar=48000", "channels=2", "real_time=-1"],
                           capture_output=True, text=True)
        if r.returncode or not part_mp4.is_file():
            raise RuntimeError(f"melt ({cfg.melt}) failed with exit {r.returncode}: {r.stderr[-800:]}")
        os.replace(part_mp4, mp4)
        result.update(out=str(mp4), melt=cfg.melt)
    return result


def full(edit: Dict[str, Any], style: Dict[str, Any], out_dir: Path, *, export: Optional[str] = None,
         workers: Optional[int] = None, cfg: Optional[_config.Config] = None,
         progress: Progress = None) -> Dict[str, Any]:
    """A prepared edit as an MP4 and as the Shotcut project of the same cut, in one folder."""
    made = render(edit, style, out_dir, export=export, workers=workers, progress=progress)
    proj = project(edit, style, out_dir, export=export, workers=workers, cfg=cfg, progress=progress)
    return {**made, "kind": "full", "project": proj["project"], "video_tracks": proj["video_tracks"],
            "audio_tracks": proj["audio_tracks"], "alpha_clips": proj["alpha_clips"],
            "master_gain_db": proj["master_gain_db"]}


def arrange(source: Dict[str, Any], style_id: str, options: Optional[Dict[str, Any]] = None, *, out_dir: Path,
            cfg: Optional[_config.Config] = None, progress: Progress = None) -> Dict[str, Any]:
    """Footage and a style as a checked cut: the arranger's plan, with the edit it wrote into
    out_dir. The plan is returned whether or not it is ok; its problems say what to change."""
    try:
        from . import arrange as A
    except ModuleNotFoundError as e:
        if e.name != f"{__package__}.arrange":
            raise
        raise Unavailable("the arranger (cane/arrange.py) is not in this copy of the pack, so footage "
                          "can't be arranged into a cut here") from None
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    plan = A.build(source, style_id, options or {}, out_dir=out_dir, cfg=cfg or _config.load(), progress=progress)
    plan.setdefault("kind", "arrange")
    return plan


# --------------------------------------------------------------------------- the sidecar's client

class ServiceDown(RuntimeError):
    """Nothing answers at the sidecar's address."""


class Refused(RuntimeError):
    """The sidecar answered with an error: `status` is its HTTP status, `body` its JSON reply
    ({"error": sentence, ...})."""

    def __init__(self, status: int, body: Dict[str, Any]):
        super().__init__(str(body.get("error") or f"HTTP {status}"))
        self.status, self.body = status, body


def service_url(env: Optional[Dict[str, str]] = None) -> str:
    env = os.environ if env is None else env
    return (env.get("CANE_SERVICE_URL") or f"http://127.0.0.1:{env.get('CANE_PORT') or _config.DEFAULT_PORT}").rstrip("/")


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # a proxy is never the way to loopback


def _call(method: str, path: str, body: Optional[Dict[str, Any]] = None, *, timeout: float = 15) -> Any:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(service_url() + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except (TimeoutError, socket.timeout):
        raise Refused(504, {"error": f"The Citizen Cane service did not answer within {timeout:g} seconds."}) from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, (TimeoutError, socket.timeout)):
            raise Refused(504, {"error": f"The Citizen Cane service did not answer within {timeout:g} seconds."}) from None
        raise ServiceDown(f"nothing answers at {service_url()}: {e.reason}") from None
    except OSError as e:   # the connection dropped while the reply was being read
        raise ServiceDown(f"the connection to {service_url()} was lost: {e}") from None
    try:
        reply = json.loads(raw)
    except ValueError:
        raise Refused(502, {"error": f"The Citizen Cane service sent a reply that is not JSON (HTTP {status})"}) from None
    if status >= 400:
        raise Refused(status, reply if isinstance(reply, dict) else {"error": f"HTTP {status}", "reply": reply})
    return reply


def _job_path(job_id: str) -> str:
    return "/jobs/" + urllib.parse.quote(str(job_id), safe="")


def about() -> Dict[str, Any]:
    """The sidecar's /health: version, the programs it found, its jobs folder, what is queued."""
    try:
        return _call("GET", "/health", timeout=5)
    except Refused as r:
        if r.status == 503 and r.body.get("service"):
            return r.body   # running, with a program missing: the body says which
        raise


def submit(body: Dict[str, Any]) -> Dict[str, Any]:
    """Queue a job ({"kind": "render" | "project" | "full" | "arrange", ...}); the job record."""
    return _call("POST", "/jobs", body)


def job(job_id: str, wait_s: float = 0) -> Dict[str, Any]:
    """One job. With wait_s the answer is held until its status or stage changes, at most that long."""
    wait_s = min(max(0.0, float(wait_s or 0)), MAX_WAIT_S)
    return _call("GET", _job_path(job_id) + (f"?wait_s={wait_s:g}" if wait_s else ""), timeout=15 + wait_s)


def jobs() -> List[Dict[str, Any]]:
    return _call("GET", "/jobs")["jobs"]


def cancel(job_id: str) -> Dict[str, Any]:
    return _call("POST", _job_path(job_id) + "/cancel", {})


def remove(job_id: str) -> Dict[str, Any]:
    """Delete a finished job's folder and those of the jobs made from it."""
    return _call("DELETE", _job_path(job_id))


def ensure_running() -> Dict[str, Any]:
    """about(), starting the sidecar first when nothing answers and the address is this machine's."""
    try:
        return about()
    except ServiceDown:
        pass
    url = urllib.parse.urlsplit(service_url())
    script = ROOT / "plugin" / "scripts" / "start.sh"
    if url.hostname not in ("127.0.0.1", "localhost", "::1") or not script.is_file():
        raise ServiceDown(f"nothing answers at {service_url()}, and it can't be started from here")
    env = {**os.environ, "CANE_PORT": str(url.port or 80)}
    try:
        r = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ServiceDown(f"the Citizen Cane service could not be started: {e}") from None
    if r.returncode:
        raise ServiceDown(f"the Citizen Cane service did not start: {(r.stderr or r.stdout).strip()[-600:]}")
    return about()
