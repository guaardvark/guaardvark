#!/usr/bin/env python3
"""Long take join lab: one short take rendered through every join setting.

A long take passes through a pinned keyframe every few seconds, and those
joins can show. The settings that work on them (JOIN_SETTINGS in
backend/services/long_shot.py) are all off by default and none has been
rendered. This script renders ONE short take through each of them, and through
a few combinations, with the same keyframes and the same seed, so the variants
can be compared by eye in a few minutes.

Run it on the machine that runs Guaardvark, from the repository root, with the
app running (./start.sh) and this branch checked out. Restart the app first if
it was running before the checkout, so the backend and ComfyUI load the code
the variants need:

    backend/venv/bin/python scripts/long_take_join_lab.py

It plans a 10 second take at the quick size on the Lightning profile, makes
its keyframes, names the GPU time the renders will take and waits for "yes"
before anything is rendered. Then, per variant, it sets the take's join
settings through the app's own API (PATCH /api/long-shot/<id>/plan), renders
(POST /api/long-shot/<id>/segments) and downloads the result. The variants
that only work on the finished video are made here on the CPU from the
baseline render, and cost no GPU time.

What it writes, under data/outputs/long_take_join_lab/<time>/ unless --out
names another folder:

    <variant>.mp4            the finished take of each variant
    <variant>_raw.mp4        what the video model rendered, before any pass
    sheet_<variant>.png      per join: two frames before, the join, two after;
                             each frame small above its middle at full size
    join_<frame>.png         one join, a row per variant
    metrics.json             every variant's settings, render time and the
                             measurements of backend/services/long_take_seams
    index.html               the table, sheets and videos on one page

Useful options:

    --list                   print the variants and stop
    --only a,b  --skip a,b   render some variants only (baseline always runs)
    --take ls_...            use a take that already has its keyframes; its
                             video is replaced by the last variant rendered
    --brief "..."            the brief the lab take is planned from
    --duration 10 --size quick --ratio 16:9 --seed 1234
    --post-on NAME           make the CPU variants from that variant's render
    --url http://...         the backend (default: GUAARDVARK_URL, else
                             http://localhost:5000)

With no app and no GPU, the CPU variants, the measurements and the sheets can
be made from any mp4:

    python scripts/long_take_join_lab.py --offline take.mp4 --seams 80,160,240

Reading the result: open index.html. A join is hidden when the outlined frame
in a sheet cannot be told from its neighbors, in sharpness or in position,
and the video shows no beat at that moment. The numbers are a guide to where
to look; they were set on synthetic clips and have not been compared with
what a viewer sees in a render.
"""

from __future__ import annotations

import argparse
import html
import importlib.util
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BRIEF = ("A slow, steady push in along a forest path toward an old stone well in the distance, "
                 "morning mist between the trunks, soft low light.")
JOIN_KEYS = ("pin_strength", "pin_strength_low", "pin_lead_frames", "pin_soften", "pin_grain", "pin_crf",
             "detail_sigma", "join_repair_frames")
OFF = {key: None for key in JOIN_KEYS}

# Rendered on the GPU, one render each: (name, what it tries, settings).
GPU_VARIANTS = [
    ("baseline", "the take as it renders today", {}),
    ("baseline_again", "the same again: how much two identical renders differ", {}),
    ("pin_soft", "keyframes between the ends pinned at 0.7", {"pin_strength": 0.7}),
    ("detail_free", "the detail pass is not shown the keyframes between the ends", {"pin_strength_low": 0.0}),
    ("detail_soft", "layout pass at 0.8, detail pass at 0.2", {"pin_strength": 0.8, "pin_strength_low": 0.2}),
    ("lead3", "three lead-in frames before each keyframe (zoom, pan, crane)", {"pin_lead_frames": 3}),
    ("prep_soften", "keyframes blurred 0.6 px before pinning", {"pin_soften": 0.6}),
    ("prep_codec", "keyframes passed through H.264 at CRF 30 before pinning", {"pin_crf": 30}),
    ("window_overlap40", "window overlap 40: window edges off the keyframes", {"window": {"overlap": 40}}),
    ("window_linear", "windows fused over their overlap only", {"window": {"fuse": "overlap-linear"}}),
    ("combo_lead_detail_free", "lead-in frames, and the detail pass not shown the keyframes",
     {"pin_lead_frames": 3, "pin_strength_low": 0.0}),
    ("combo_soft_prep", "soft detail pass with softened, compressed keyframes",
     {"pin_strength": 0.8, "pin_strength_low": 0.2, "pin_soften": 0.6, "pin_crf": 30}),
]
# Made on the CPU from a finished render: (name, what it tries, settings).
CPU_VARIANTS = [
    ("post_detail", "detail held to its course over 8 frames", {"detail_sigma": 8}),
    ("post_repair", "two frames each side of every join re-made", {"join_repair_frames": 2}),
    ("post_detail_repair", "both", {"detail_sigma": 8, "join_repair_frames": 2}),
]
NEEDS_GEOMETRY = {"lead3", "combo_lead_detail_free"}
DONE = ("done", "failed", "stopped")


class LabError(RuntimeError):
    pass


def seams_module():
    """backend/services/long_take_seams.py loaded on its own: it needs only
    OpenCV, NumPy, SciPy and ffmpeg, not the backend."""
    path = ROOT / "backend" / "services" / "long_take_seams.py"
    spec = importlib.util.spec_from_file_location("long_take_seams_lab", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class App:
    """The running backend, over HTTP."""

    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def call(self, method: str, path: str, body: Optional[Dict[str, Any]] = None, timeout: float = 120) -> Dict[str, Any]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                said = json.loads(e.read() or b"{}").get("error")
            except ValueError:
                said = None
            raise LabError(f"{method} {path}: {said or e.reason} ({e.code})") from None
        except (urllib.error.URLError, OSError) as e:
            raise LabError(f"the backend at {self.base} did not answer ({getattr(e, 'reason', e)}). "
                           "Start the app with ./start.sh, or name it with --url.") from None

    def download(self, url: str, dst: Path) -> Path:
        try:
            with urllib.request.urlopen(self.base + url, timeout=600) as resp, open(dst, "wb") as out:
                shutil.copyfileobj(resp, out)
        except (urllib.error.URLError, OSError) as e:
            raise LabError(f"could not download {url}: {e}") from None
        return dst


def chosen(only: str, skip: str) -> tuple:
    """(GPU variants, CPU variants) to run, by name; the baseline always renders."""
    gpu, cpu = [n for n, _, _ in GPU_VARIANTS], [n for n, _, _ in CPU_VARIANTS]
    want = [n.strip() for n in only.split(",") if n.strip()]
    drop = {n.strip() for n in skip.split(",") if n.strip()}
    unknown = (set(want) | drop) - set(gpu) - set(cpu)
    if unknown:
        raise LabError(f"no variant named {', '.join(sorted(unknown))}; --list prints them")

    def keep(name: str) -> bool:
        return (not want or name in want) and name not in drop

    return [n for n in gpu if n == "baseline" or keep(n)], [n for n in cpu if keep(n)]


def span(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return f"{minutes} min" if minutes < 90 else f"{minutes // 60} h {minutes % 60} min"


def wait_for(app: App, pid: str, say: Callable[[str], None], limit_s: float, poll_s: float = 10.0) -> Dict[str, Any]:
    """Poll the take until its running stage ends; stop it past limit_s."""
    started, last = time.time(), None
    while True:
        take = app.call("GET", f"/api/long-shot/{pid}")
        if take.get("status") != "running":
            return take
        phase = (take.get("heartbeat") or {}).get("phase") or "waiting for a worker"
        if phase != last:
            say(f"    {take.get('stage')}: {phase}")
            last = phase
        if time.time() - started > limit_s:
            app.call("POST", f"/api/long-shot/{pid}/stop", {})
            raise LabError(f"the {take.get('stage')} stage ran past {span(limit_s)} and was stopped")
        time.sleep(poll_s)


def per_render_seconds(listing: Dict[str, Any], duration_s: float, ratio: str, size: str) -> Optional[int]:
    """The backend's estimate for one Lightning render of the lab take."""
    for row in (listing.get("limits") or {}).get("lengths") or []:
        if abs(float(row.get("duration_s") or 0) - duration_s) < 0.01:
            est = (((row.get("estimates") or {}).get(ratio) or {}).get(size) or {}).get("lightx2v-4")
            return int(est["seconds"]) if est else None
    return None


def confirm(lines: List[str], ask: Callable[[str], str], say: Callable[[str], None]) -> bool:
    for line in lines:
        say(line)
    try:
        return ask('Type "yes" to spend that GPU time, anything else to stop: ').strip().lower() == "yes"
    except EOFError:
        return False


# ── what is made from the finished videos ────────────────────────────────

def post_variant(lts, src: Path, dst: Path, seams: List[int], settings: Dict[str, Any]) -> Path:
    """A CPU variant: the take's own post-render passes, in the take's order."""
    current = src
    if settings.get("detail_sigma"):
        current = Path(lts.stabilize_detail(str(current), str(dst.with_name(dst.stem + "_detail.mp4")),
                                            float(settings["detail_sigma"]))["path"])
    if settings.get("join_repair_frames"):
        current = Path(lts.repair_joins(str(current), str(dst.with_name(dst.stem + "_joins.mp4")), seams,
                                        int(settings["join_repair_frames"]))["path"])
    if current != dst:
        shutil.move(str(current), str(dst))
    for part in ("_detail.mp4", "_joins.mp4"):
        dst.with_name(dst.stem + part).unlink(missing_ok=True)
    return dst


def write_results(lts, out: Path, rows: List[Dict[str, Any]], seams: List[int], facts: Dict[str, Any],
                  say: Callable[[str], None]) -> Dict[str, Any]:
    """Measure every variant that has a video, draw the sheets, and write
    metrics.json and index.html. rows: [{"name", "what", "settings", "video"?, "error"?, ...}]."""
    have = [r for r in rows if r.get("video")]
    for row in have:
        say(f"  measuring {row['name']}")
        row["metrics"] = lts.measure(str(out / row["video"]), seams)
        if seams:
            row["sheet"] = Path(lts.contact_sheet(str(out / row["video"]), seams, str(out / f"sheet_{row['name']}.png"),
                                                  title=f"{row['name']}: {row['what']}")).name
    joins = []
    for seam in seams if len(have) > 1 else []:
        try:
            joins.append(Path(lts.comparison_sheet({r["name"]: str(out / r["video"]) for r in have}, seam,
                                                   str(out / f"join_{seam:04d}.png"))).name)
        except lts.SeamError as e:
            say(f"  join {seam}: {e}")
    result = {"facts": facts, "seams": seams, "variants": rows, "join_sheets": joins}
    (out / "metrics.json").write_text(json.dumps(result, indent=2))
    (out / "index.html").write_text(page(result))
    return result


def _cell(value: Any) -> str:
    return "" if value is None else html.escape(str(value))


def page(result: Dict[str, Any]) -> str:
    """index.html: the table of variants, then each join across variants, then each variant."""
    head = ("variant", "what it tries", "render s", "joins found", "flagged", "fine detail", "speed", "ghost", "")
    body = []
    for row in result["variants"]:
        summary = (row.get("metrics") or {}).get("summary") or {}
        measured = [r for r in (row.get("metrics") or {}).get("rows") or [] if "flags" in r]

        def worst(key: str, fold) -> Optional[float]:
            values = [r[key] for r in measured if r.get(key) is not None]
            return round(fold(values), 2) if values else None

        far = lambda values: max(values, key=lambda v: abs(v - 1))  # noqa: E731 — furthest from no step
        cells = [row["name"], row["what"], row.get("render_s"),
                 f"{summary.get('findable')} of {summary.get('measured')}" if measured else None,
                 summary.get("flagged") if measured else None,
                 worst("detail_fine_ratio", far), worst("speed_ratio", far), worst("ghost", max),
                 row.get("error") or row.get("note")]
        body.append("<tr>" + "".join(f"<td>{_cell(c)}</td>" for c in cells) + "</tr>")
    parts = [
        "<!doctype html><meta charset='utf-8'><title>Long take join lab</title>",
        "<style>body{font:14px sans-serif;margin:16px;background:#111;color:#ddd}table{border-collapse:collapse}"
        "td,th{border:1px solid #444;padding:4px 8px;text-align:left}img,video{max-width:100%;display:block;margin:6px 0}"
        "h2{margin-top:28px}a{color:#8cf}</style>",
        "<h1>Long take join lab</h1>",
        f"<p>{_cell(json.dumps(result['facts']))}</p>",
        "<p>Joins at frames " + _cell(", ".join(str(s) for s in result["seams"])) + ". In every sheet the outlined "
        "frame is the join; each frame is shown small above its middle at full size. The columns: joins the measure "
        "could find, joins it flagged, and the fine-detail ratio, speed ratio (1 is no step) and ghost score "
        "(0 is none) of the worst join. The numbers are a guide to where to look, not a verdict.</p>",
        "<table><tr>" + "".join(f"<th>{h}</th>" for h in head) + "</tr>" + "".join(body) + "</table>",
    ]
    for name in result["join_sheets"]:
        parts.append(f"<h2>{_cell(name)}: one join, a row per variant</h2><img src='{_cell(name)}'>")
    for row in result["variants"]:
        if not row.get("video"):
            continue
        parts.append(f"<h2>{_cell(row['name'])}</h2><p>{_cell(row['what'])} · {_cell(json.dumps(row['settings']))}</p>")
        parts.append(f"<video src='{_cell(row['video'])}' controls loop muted></video>")
        if row.get("sheet"):
            parts.append(f"<img src='{_cell(row['sheet'])}'>")
    return "\n".join(parts) + "\n"


# ── the two ways to run ──────────────────────────────────────────────────

def run_offline(args, say: Callable[[str], None]) -> int:
    lts = seams_module()
    out = Path(args.out or ROOT / "data" / "outputs" / "long_take_join_lab" / time.strftime("%Y%m%d_%H%M%S"))
    out.mkdir(parents=True, exist_ok=True)
    src = Path(args.offline)
    if not src.is_file():
        raise LabError(f"{src} is not a file")
    seams = [int(x) for x in args.seams.split(",") if x.strip()]
    if not seams:
        raise LabError("--offline needs --seams: the frames the keyframes land on")
    shutil.copyfile(src, out / "baseline.mp4")
    rows = [{"name": "baseline", "what": "the video as given", "settings": {}, "video": "baseline.mp4"}]
    for name in chosen(args.only, args.skip)[1]:
        what, settings = next((w, s) for n, w, s in CPU_VARIANTS if n == name)
        say(f"  making {name} on the CPU")
        post_variant(lts, out / "baseline.mp4", out / f"{name}.mp4", seams, settings)
        rows.append({"name": name, "what": what, "settings": settings, "video": f"{name}.mp4", "from": "baseline"})
    write_results(lts, out, rows, seams, {"source": src.name, "mode": "offline"}, say)
    say(f"Wrote {out / 'index.html'}")
    return 0


def run_lab(app: App, args, ask: Callable[[str], str] = input, say: Callable[[str], None] = print) -> int:
    gpu_names, cpu_names = chosen(args.only, args.skip)
    listing = app.call("GET", "/api/long-shot")
    if "joins" not in listing:
        raise LabError("the running backend does not offer the join settings. Check out this branch and "
                       "restart the app, then run the lab again.")
    if not listing.get("lightning_installed"):
        say("Note: the Lightning LoRAs are not installed, so every render runs at standard steps, about five "
            "times longer.")

    existing = None
    if args.take:
        existing = app.call("GET", f"/api/long-shot/{args.take}")
        if existing.get("status") == "running":
            raise LabError(f"take {args.take} is busy with its {existing.get('stage')} stage")
        waiting = [k["index"] for k in (existing.get("plan") or {}).get("keyframes") or []
                   if k.get("status") != "done"]
        if not existing.get("plan") or waiting:
            raise LabError(f"take {args.take} does not have all its keyframes yet")
        each = (existing.get("estimate") or {}).get("seconds")
    else:
        each = per_render_seconds(listing, args.duration, args.ratio, args.size)
    lines = [f"The lab renders {len(gpu_names)} variants of one take on the GPU: {', '.join(gpu_names)}."]
    if each:
        lines.append(f"The backend estimates {span(each)} for each render at this size, so about "
                     f"{span(each * len(gpu_names))} of GPU time in all.")
    else:
        lines.append("The backend has no time estimate for a take of this length and size; a 10 second take at "
                     "the quick size took 3 to 4 minutes on a 16 GB card.")
    if existing:
        lines.append(f"It uses take {args.take} and its keyframes. That take's video is replaced by the last "
                     "variant, and its join settings are set back to off at the end.")
    else:
        lines.append(f"Before that it plans a {args.duration:g} second take on the local chat model and makes its "
                     "keyframe stills on the image model, which also uses the GPU for a few minutes.")
    if cpu_names:
        lines.append(f"{len(cpu_names)} more variants are made on the CPU from a finished render, at no GPU cost.")
    if not confirm(lines, ask, say):
        say("Stopped; nothing was rendered.")
        return 1

    lts = seams_module()
    out = Path(args.out or ROOT / "data" / "outputs" / "long_take_join_lab" / time.strftime("%Y%m%d_%H%M%S"))
    out.mkdir(parents=True, exist_ok=True)
    limit = max(1800.0, 4.0 * (each or 600))

    if existing:
        pid = args.take
    else:
        say("Planning the take")
        made = app.call("POST", "/api/long-shot", {
            "brief": args.brief, "duration_s": args.duration,
            "settings": {"aspect_ratio": args.ratio, "size": args.size, "seed": args.seed,
                         "speed_profile": "lightx2v-4"}})
        pid = made["id"]
        take = wait_for(app, pid, say, 1800)
        if take.get("status") != "planned":
            raise LabError(f"the plan did not finish: {take.get('error') or take.get('status')}")
        say(f"Making the keyframes of take {pid}")
        app.call("POST", f"/api/long-shot/{pid}/keyframes", {})
        take = wait_for(app, pid, say, 3 * 3600)
        if take.get("status") != "keyframes_ready":
            raise LabError(f"the keyframes did not finish: {take.get('error') or take.get('status')}")
    take = app.call("GET", f"/api/long-shot/{pid}")
    move = (take.get("plan") or {}).get("move")
    facts = {"take": pid, "move": move, "seed": (take.get("settings") or {}).get("seed"),
             "width": (take.get("settings") or {}).get("width"), "height": (take.get("settings") or {}).get("height"),
             "duration_s": take.get("duration_s"), "backend": app.base}
    say(f"Take {pid}: {move}, {facts['width']}x{facts['height']}, seed {facts['seed']}")

    rows: List[Dict[str, Any]] = []
    seams: List[int] = []
    # Every variant starts from the take as it is, with its join settings off; its own
    # window is kept unless a variant changes it, and everything is put back afterwards.
    kept = take.get("settings") or {}
    original = {key: kept.get(key) for key in (*JOIN_KEYS, "seam_report")}
    own_window = kept.get("window") or None
    window_now = own_window
    try:
        for name in gpu_names:
            what, settings = next((w, s) for n, w, s in GPU_VARIANTS if n == name)
            row = {"name": name, "what": what, "settings": settings}
            rows.append(row)
            say(f"Rendering {name}: {what}")
            started = time.time()
            try:
                asked = {**OFF, **settings, "seam_report": "extended"}
                asked.pop("window", None)
                window = {**(own_window or {}), **settings["window"]} if "window" in settings else own_window
                if window != window_now:
                    asked["window"] = window
                app.call("PATCH", f"/api/long-shot/{pid}/plan", {"settings": asked})
                window_now = window
                app.call("POST", f"/api/long-shot/{pid}/segments", {})
                take = wait_for(app, pid, say, limit)
                if take.get("status") != "done":
                    raise LabError(take.get("error") or f"the render ended as {take.get('status')}")
                app.download(take["final_url"], out / f"{name}.mp4")
                if take.get("raw_url"):
                    app.download(take["raw_url"], out / f"{name}_raw.mp4")
            except LabError as e:
                row["error"] = str(e)
                say(f"  {name} failed: {e}")
                continue
            render = take.get("render") or {}
            row.update(video=f"{name}.mp4", render_s=round(time.time() - started), render=render,
                       app_seams=take.get("seams"))
            if name in NEEDS_GEOMETRY and ((render.get("joins") or {}).get("pins") or {}).get("lead_frames_skipped"):
                row["note"] = "lead-in frames were skipped: this take's keyframes were not built from their neighbors"
            seams = seams or list(render.get("seam_frames") or [])
    except KeyboardInterrupt:
        say("Interrupted; stopping the take's render")
        app.call("POST", f"/api/long-shot/{pid}/stop", {})
    finally:
        try:
            back = {**original, "seam_report": original["seam_report"] or "basic"}
            if window_now != own_window:
                back["window"] = own_window
            app.call("PATCH", f"/api/long-shot/{pid}/plan", {"settings": back})
        except LabError as e:
            say(f"Could not put take {pid}'s join settings back as they were: {e}")

    base = next((r for r in rows if r["name"] == (args.post_on or "baseline") and r.get("video")), None)
    for name in cpu_names if base and seams else []:
        what, settings = next((w, s) for n, w, s in CPU_VARIANTS if n == name)
        say(f"Making {name} on the CPU from {base['name']}")
        post_variant(lts, out / base["video"], out / f"{name}.mp4", seams, settings)
        rows.append({"name": name, "what": what, "settings": settings, "video": f"{name}.mp4", "from": base["name"]})
    if not seams:
        say("No variant rendered, so there is nothing to measure.")
        (out / "metrics.json").write_text(json.dumps({"facts": facts, "variants": rows}, indent=2))
        return 1
    result = write_results(lts, out, rows, seams, facts, say)
    first = next((r for r in result["variants"] if r["name"] == "baseline" and r.get("metrics")), None)
    stills = [k for k in (take.get("plan") or {}).get("keyframes") or [] if k.get("url")]
    if first and stills:
        ratios = [r["detail_fine_ratio"] for r in first["metrics"]["rows"] if r.get("detail_fine_ratio")]
        if ratios:
            still = app.download(stills[len(stills) // 2]["url"], out / "keyframe_sample.png")
            middle = sorted(ratios)[len(ratios) // 2]
            say(f"Baseline joins carry {middle:.2f}x the fine detail around them; a pin_soften of "
                f"{lts.suggest_soften(str(still), (facts['width'], facts['height']), middle)} px would take that "
                "much off a keyframe.")
    say(f"Wrote {out / 'index.html'}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Render one short long take through every join setting and compare.")
    ap.add_argument("--url", default=os.environ.get("GUAARDVARK_URL", "http://localhost:5000"))
    ap.add_argument("--take", default="", help="a take that already has its keyframes")
    ap.add_argument("--brief", default=DEFAULT_BRIEF)
    ap.add_argument("--duration", type=float, default=10.0)
    ap.add_argument("--size", default="quick")
    ap.add_argument("--ratio", default="16:9")
    ap.add_argument("--seed", type=int, default=1234)
    ap.add_argument("--only", default="", help="variants to run, comma separated")
    ap.add_argument("--skip", default="", help="variants to leave out, comma separated")
    ap.add_argument("--post-on", default="", help="the render the CPU variants are made from (default: baseline)")
    ap.add_argument("--out", default="", help="folder to write to")
    ap.add_argument("--list", action="store_true", help="print the variants and stop")
    ap.add_argument("--offline", default="", help="an mp4 to make the CPU variants and sheets from; no app, no GPU")
    ap.add_argument("--seams", default="", help="with --offline: the frames the keyframes land on")
    args = ap.parse_args(argv)
    if args.list:
        for kind, table in (("GPU", GPU_VARIANTS), ("CPU", CPU_VARIANTS)):
            for name, what, settings in table:
                print(f"{kind}  {name:24s} {json.dumps(settings):62s} {what}")
        return 0
    try:
        if args.offline:
            return run_offline(args, print)
        return run_lab(App(args.url), args)
    except LabError as e:
        print(f"long_take_join_lab: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
