"""VarkVid: a narrated motion-graphics video from a brief, made and listed from the terminal.

`make` posts to /api/varkvid/make, the job the chat and MCP tool generate_varkvid
start: the planner writes the plan, kept as a run, then it renders. In a terminal
the plan is shown first, its shots drawn as one picture, and the command asks
before rendering; --yes, a pipe or --json renders straight away. In a terminal the
command waits for the video, draws frames from it and opens it in the system's
player (--no-wait, --no-open). `render` and `revise` act on a kept run through
/api/varkvid/runs/<run_id>. Every run shows on the VarkVid page.
"""

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import typer
from rich.markup import escape

from llx import output
from llx.client import LlxError, get_client
from llx.config import GUAARDVARK_DIR, get_frontend_url
from llx.global_opts import get_global_json, get_global_server
from llx.media_preview import can_draw, open_with_system, preview_image, wants_png
from llx.theme import make_console

console = make_console()
varkvid_app = typer.Typer(help="VarkVid: narrated explainer videos from a brief", no_args_is_help=True)

SHAPES = {"wide": ["wide"], "tall": ["tall"], "both": ["wide", "tall"]}
# Where a sheet or video fetched from a server on another machine is kept, so the
# system's viewer or player can open it.
FETCHED = GUAARDVARK_DIR / "varkvid"


def _client(server):
    return get_client(server or get_global_server())


def _unwrap(data):
    return data.get("data", data) if isinstance(data, dict) else data


def _text(value: str | None, file: str | None, what: str) -> str:
    if file:
        path = Path(file).expanduser()
        if not path.is_file():
            raise LlxError(f"{what} file not found: {file}")
        return path.read_text(encoding="utf-8")
    return value or ""


def _watch(client, job_id: str, progress_key: str | None) -> dict:
    """Wait for the job, showing the render's stage; returns its last state (job_status shape)."""
    from llx.job_status import TERMINAL, read_job

    with console.status("[llx.brand]Starting…[/llx.brand]", spinner="dots") as status:
        info = read_job(client, job_id)
        while info["status"] not in TERMINAL:
            time.sleep(2)
            if progress_key:
                try:
                    stage = _unwrap(client.get(f"/api/varkvid/progress/{progress_key}")) or {}
                    if stage.get("stage"):
                        share = int(100 * float(stage.get("share") or 0))
                        status.update(f"[llx.brand]{stage['stage']}… {share}%[/llx.brand]")
                except LlxError:
                    pass
            info = read_job(client, job_id)
    return info


def _interactive(json_out: bool) -> bool:
    """A person at a terminal who can be asked before the render."""
    return not (json_out or output.is_pipe() or get_global_json()) and sys.stdin.isatty()


def _page_url(client, run_id: str) -> str:
    """The run on the VarkVid page, on the machine the server runs on."""
    from urllib.parse import urlsplit

    frontend = urlsplit(get_frontend_url())
    host = urlsplit(client.server_url).hostname or "localhost"
    if host in ("127.0.0.1", "::1"):
        host = "localhost"
    if frontend.hostname not in ("localhost", "127.0.0.1"):
        return f"{get_frontend_url()}/varkvid?run={run_id}"
    return f"{frontend.scheme}://{host}:{frontend.port or 5173}/varkvid?run={run_id}"


def _sheet(client, run_id: str, kind: str) -> tuple[bytes, str] | None:
    """A run's contact sheet from the server as (bytes, suffix); None when it has none."""
    try:
        resp = client.http.get(f"/api/varkvid/runs/{run_id}/sheet",
                               params={"kind": kind, "format": "png" if wants_png() else "jpeg"})
    except Exception:  # noqa: BLE001 - the text plan stands without the picture
        return None
    kind_of = resp.headers.get("content-type", "")
    if resp.status_code != 200 or not kind_of.startswith("image/"):
        return None
    return resp.content, ".png" if kind_of.endswith("png") else ".jpg"


def _show_sheet(client, run_id: str, kind: str, *, open_ok: bool) -> bool:
    """Put a run's shots, or frames of its video, in front of the person: drawn in the
    terminal when it can draw, else opened in the system's image viewer (unless
    ``open_ok`` is false). Returns whether it was shown."""
    fetched = _sheet(client, run_id, kind)
    if fetched is None:
        return False
    data, suffix = fetched
    if can_draw():
        return preview_image(data, console=console) != "path"
    if not open_ok:
        return False
    FETCHED.mkdir(parents=True, exist_ok=True)
    path = FETCHED / f"{run_id}-{kind}{suffix}"
    path.write_bytes(data)
    if open_with_system(path):
        console.print(f"[llx.dim]Opened the {'shots' if kind == 'plan' else 'frames'} in your image viewer: {path}[/llx.dim]")
        return True
    return False


def _open_video(client, run_id: str, videos: dict, save: Path | None) -> None:
    """Open the finished video in the system's player: the file itself when the server
    runs on this machine, else the copy --save made or one fetched for it."""
    if not videos:
        return
    shape, url = next(iter(videos.items()))
    target: Path | None = save.expanduser() if save and save.expanduser().is_file() else None
    if target is None:
        try:
            info = _unwrap(client.get(f"/api/varkvid/runs/{run_id}")) or {}
            project = ((info.get("shapes") or {}).get(shape) or {}).get("project")
            local = Path(project).with_name("video.mp4") if project else None
            if local is not None and local.is_file():
                target = local
        except LlxError:
            pass
    if target is None:
        target = FETCHED / f"{run_id}-{shape}.mp4"
        if not target.is_file():
            client.download(url, target, console=output.progress_console())
    if open_with_system(target):
        output.print_success(f"Playing it: {target}")
    else:
        console.print(f"[llx.dim]Video: {target}[/llx.dim]")


def _fail_job(info: dict, json_out: bool):
    if json_out or output.is_pipe():
        from llx.commands.jobs import job_failure_json
        output.print_json(job_failure_json({k: v for k, v in info.items() if k != "raw"}))
    else:
        output.print_error(str(info.get("error") or f"VarkVid {info['status']}"), code="JOB_FAILED")
    raise typer.Exit(output.EXIT_JOB_FAILED)


def _finish(client, started: dict, *, wait: bool, save: Path | None, json_out: bool, label: str,
            open_ok: bool = False) -> None:
    """Report a started job, or wait for it (and save the video) as asked. Waited on in a
    terminal, frames of the video are drawn and, with ``open_ok``, the video plays."""
    job_id = started.get("job_id", "")
    run_id = started.get("run_id", "")
    if not (wait or save) or not job_id:
        if json_out or output.is_pipe():
            output.print_json(started)
            return
        output.print_success(f"{label} (job {job_id}, run {run_id})")
        console.print(f"[llx.dim]Follow it: guaardvark jobs watch {job_id}    Open: {_page_url(client, run_id)}[/llx.dim]")
        return
    info = _watch(client, job_id, started.get("progress_key"))
    result = (info.get("raw") or {}).get("result") or {}
    if info["status"] != "completed":
        _fail_job(info, json_out)
    meta = result.get("metadata") or {}
    run_id = meta.get("run_id") or run_id
    human = not (json_out or output.is_pipe())
    if human:
        output.print_success("VarkVid ready")
        console.print(escape(str(result.get("output") or "")))
    if save and info.get("files"):
        client.download(info["files"][0], save.expanduser(), console=output.progress_console())
        if human:
            output.print_success(f"Saved {save}")
    if not human:
        data = {k: v for k, v in info.items() if k != "raw"}
        data["output"] = result.get("output")
        data["run_id"] = run_id
        output.print_json({"status": "success", "data": data})
        return
    videos = meta.get("videos") or {}
    if videos:
        # Frames drawn here; an image viewer is not opened when the video itself is about to play.
        if can_draw():
            _show_sheet(client, run_id, "video", open_ok=False)
        if open_ok:
            try:
                _open_video(client, run_id, videos, save)
            except LlxError as e:
                output.print_warning(f"Could not open the video: {e.message}")
    console.print(f"[llx.dim]Open it in the browser: {_page_url(client, run_id)}[/llx.dim]")


def _plan_of(client, started: dict) -> tuple[str, dict, str]:
    """Wait for a review job; returns (run id, plan, the plan as text). Exits when it failed."""
    info = _watch(client, started.get("job_id", ""), started.get("progress_key"))
    result = (info.get("raw") or {}).get("result") or {}
    if info["status"] != "completed":
        _fail_job(info, False)
    meta = result.get("metadata") or {}
    return meta.get("run_id") or started.get("run_id", ""), meta.get("plan") or {}, str(result.get("output") or "")


def _shot_text(planned: dict) -> str:
    lines = [f"[bold]{escape(str(planned.get('title') or ''))}[/bold]"]
    for number, shot in enumerate(planned.get("shots") or [], 1):
        shown = shot.get("heading") or shot.get("label") or " / ".join(
            filter(None, (shot.get("left_title"), shot.get("right_title"))))
        lines.append(escape(f"{number}. [{shot.get('template')}] {shown or ''}"))
        if shot.get("narration"):
            lines.append(f"   [llx.dim]{escape(str(shot['narration']))}[/llx.dim]")
    return "\n".join(lines)


def _edit(client, run_id: str, planned: dict) -> dict | None:
    """Open the plan in $EDITOR as JSON and keep what comes back; None when nothing was kept."""
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    shown = {"title": planned.get("title", ""), "summary": planned.get("summary", ""),
             "shots": planned.get("shots") or [], "banner": planned.get("banner") or {},
             "say_as": planned.get("say_as") or {}}
    with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="varkvid-", delete=False, encoding="utf-8") as f:
        json.dump(shown, f, indent=2, ensure_ascii=False)
        path = f.name
    try:
        subprocess.run([*shlex.split(editor), path], check=False)
        try:
            changed = json.loads(Path(path).read_text(encoding="utf-8"))
        except ValueError as e:
            output.print_error(f"The edited plan is not valid JSON ({e}); nothing was kept.", code="BAD_PLAN")
            return None
    finally:
        Path(path).unlink(missing_ok=True)
    if changed == shown:
        return None
    try:
        saved = _unwrap(client.put(f"/api/varkvid/runs/{run_id}/plan", json={"plan": changed}))
    except LlxError as e:
        output.print_error(str(e), code="BAD_PLAN")
        return None
    return saved.get("plan") or None


def _review_then_render(client, started: dict, render_body: dict, *, wait: bool, save: Path | None,
                        open_ok: bool) -> None:
    """Show the kept plan, its shots drawn, and ask before rendering it: Y renders, n keeps it, e edits it."""
    run_id, planned, _text = _plan_of(client, started)
    drawn = False
    while True:
        console.print()
        if not drawn:
            _show_sheet(client, run_id, "plan", open_ok=open_ok)
            drawn = True
        console.print(_shot_text(planned))
        problems = _unwrap(client.post("/api/varkvid/review", json={
            "plan": planned, "shapes": render_body.get("shapes") or ["wide"]})).get("problems") or []
        if problems:
            output.print_warning(f"{len(problems)} shot(s) cannot render as written: "
                                 + ", ".join(f"shot {p['shot'] + 1} ({p['code']})" if p.get("shot") is not None
                                             else str(p["code"]) for p in problems))
        try:
            answer = typer.prompt("Render it? [Y/n/e]", default="y", show_default=False).strip().lower()
        except (KeyboardInterrupt, EOFError, typer.Abort):
            answer = "n"
        if answer in ("e", "edit"):
            edited = _edit(client, run_id, planned)
            if edited:
                planned, drawn = edited, False
            continue
        if answer in ("", "y", "yes"):
            break
        console.print(f"[llx.dim]Kept as run {run_id}. Render it later: guaardvark varkvid render {run_id}    "
                      f"Change it: guaardvark varkvid revise {run_id} \"...\"    "
                      f"Edit it: {_page_url(client, run_id)}[/llx.dim]")
        return
    started = _unwrap(client.post(f"/api/varkvid/runs/{run_id}/render", json=render_body))
    _finish(client, started, wait=wait, save=save, json_out=False, label="Rendering", open_ok=open_ok)


def _show_plan_only(client, run_id: str, planned: dict, said: str, headline: str, *, json_out: bool,
                    open_ok: bool) -> None:
    if json_out or output.is_pipe():
        output.print_json({"status": "success", "data": {
            "run_id": run_id, "plan": planned, "output": said, "page_url": _page_url(client, run_id),
            "sheet_url": f"{client.server_url}/api/varkvid/runs/{run_id}/sheet?kind=plan"}})
        return
    output.print_success(headline)
    _show_sheet(client, run_id, "plan", open_ok=open_ok)
    console.print(_shot_text(planned))
    console.print(f"[llx.dim]Render it: guaardvark varkvid render {run_id}    Edit it: {_page_url(client, run_id)}[/llx.dim]")


@varkvid_app.command("make")
def varkvid_make(
    brief: str = typer.Argument(None, help="What the video is about, or its whole script"),
    file: str = typer.Option(None, "--file", "-f", help="Read the brief from a UTF-8 text file"),
    doc: str = typer.Option(None, "--doc", help="A library document (its id or exact filename): the brief "
                                                "when none is given, else the facts"),
    facts: str = typer.Option(None, "--facts", help="Notes or figures the video may use"),
    facts_file: str = typer.Option(None, "--facts-file", help="Read the facts from a UTF-8 text file"),
    seconds: str = typer.Option("auto", "--seconds", "-d", help="About how long: auto (from the brief), 30, 60, 90 or 120"),
    shape: str = typer.Option("wide", "--shape", help="wide (16:9), tall (9:16) or both"),
    look: str = typer.Option(None, "--look", help="Style: high-tech, cool, calm, badass, suave, inspiration, motivation, fun, serious (default: matches the mood)"),
    voice: str = typer.Option(None, "--voice", help="Narrator voice id (default: best available)"),
    music: str = typer.Option("auto", "--music", help="auto, none, or a track id"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Render without showing the plan first"),
    plan_only: bool = typer.Option(False, "--plan-only", help="Write the plan, keep it as a run and show it; render nothing"),
    wait: bool = typer.Option(None, "--wait/--no-wait", "-w", help="Wait for the video and show it (default in a terminal)"),
    no_open: bool = typer.Option(False, "--no-open", help="Do not open the video, or the shots, in another program"),
    save: Path = typer.Option(None, "--save", help="With --wait: download the (first) video to this file"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Make a narrated explainer video from a brief. In a terminal the plan is shown before it renders."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    wait = _interactive(json_out) if wait is None else wait
    open_ok = _interactive(json_out) and not no_open
    try:
        text = _text(brief, file, "brief").strip()
        if not text and not doc:
            raise LlxError("give the brief as text, with --file, or a library document with --doc")
        if shape not in SHAPES:
            raise LlxError(f"--shape must be one of {', '.join(SHAPES)}")
        if seconds != "auto" and not seconds.isdigit():
            raise LlxError("--seconds is auto, 30, 60, 90 or 120")
        ask = _interactive(json_out) and not yes and not plan_only
        body = {"brief": text, "facts": _text(facts, facts_file, "facts"), "shapes": SHAPES[shape],
                "review": ask or plan_only}
        if seconds != "auto":
            body["seconds"] = int(seconds)
        if doc:
            body["document"] = doc
        if look:
            body["look"] = look
        if voice:
            body["voice"] = voice
        if music and music != "auto":
            body["track"] = music
        client = _client(server)
        started = _unwrap(client.post("/api/varkvid/make", json=body))
        if not (json_out or output.is_pipe()):
            how = f"{started.get('seconds')} s" + (f", from {started['document']}" if started.get("document") else "")
            console.print(f"[llx.dim]Planning ({escape(how)}), run {started.get('run_id', '')}[/llx.dim]")
        if ask:
            _review_then_render(client, started, {}, wait=wait, save=save, open_ok=open_ok)
            return
        if plan_only:
            run_id, planned, said = _plan_of(client, started)
            _show_plan_only(client, run_id, planned, said, f"Plan kept as run {run_id}", json_out=json_out,
                            open_ok=open_ok)
            return
        _finish(client, started, wait=wait, save=save, json_out=json_out, label="VarkVid started", open_ok=open_ok)
    except LlxError as e:
        raise output.fail(e)


@varkvid_app.command("render")
def varkvid_render(
    run_id: str = typer.Argument(..., help="The run whose plan to render (guaardvark varkvid list, or the id make printed)"),
    shape: str = typer.Option(None, "--shape", help="wide, tall or both (default: as the plan was asked)"),
    voice: str = typer.Option(None, "--voice", help="Narrator voice id (default: as the plan was asked)"),
    music: str = typer.Option(None, "--music", help="auto, none, or a track id (default: as the plan was asked)"),
    wait: bool = typer.Option(None, "--wait/--no-wait", "-w", help="Wait for the video and show it (default in a terminal)"),
    no_open: bool = typer.Option(False, "--no-open", help="Do not open the video in the system's player"),
    save: Path = typer.Option(None, "--save", help="With --wait: download the (first) video to this file"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Render a kept plan. A run that already has a video renders again as a new run."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    wait = _interactive(json_out) if wait is None else wait
    open_ok = _interactive(json_out) and not no_open
    try:
        if shape and shape not in SHAPES:
            raise LlxError(f"--shape must be one of {', '.join(SHAPES)}")
        body = {}
        if shape:
            body["shapes"] = SHAPES[shape]
        if voice:
            body["voice"] = voice
        if music:
            body["track"] = music
        client = _client(server)
        started = _unwrap(client.post(f"/api/varkvid/runs/{run_id}/render", json=body))
        _finish(client, started, wait=wait, save=save, json_out=json_out, label="Rendering", open_ok=open_ok)
    except LlxError as e:
        raise output.fail(e)


@varkvid_app.command("revise")
def varkvid_revise(
    run_id: str = typer.Argument(..., help="The run whose plan to change"),
    instruction: str = typer.Argument(..., help='What to change, e.g. "make shot 2 shorter, warmer look"'),
    yes: bool = typer.Option(False, "--yes", "-y", help="Render the new plan without showing it first"),
    plan_only: bool = typer.Option(False, "--plan-only", help="Write the new plan and show it; render nothing"),
    wait: bool = typer.Option(None, "--wait/--no-wait", "-w", help="Wait for the video and show it (default in a terminal)"),
    no_open: bool = typer.Option(False, "--no-open", help="Do not open the video, or the shots, in another program"),
    save: Path = typer.Option(None, "--save", help="With --wait: download the (first) video to this file"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Change a run's plan by an instruction. The new plan is a new run; the old one stays."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    wait = _interactive(json_out) if wait is None else wait
    open_ok = _interactive(json_out) and not no_open
    try:
        ask = _interactive(json_out) and not yes and not plan_only
        client = _client(server)
        started = _unwrap(client.post(f"/api/varkvid/runs/{run_id}/revise",
                                      json={"instruction": instruction, "review": ask or plan_only}))
        if ask:
            _review_then_render(client, started, {}, wait=wait, save=save, open_ok=open_ok)
            return
        if plan_only:
            new_run, planned, said = _plan_of(client, started)
            _show_plan_only(client, new_run, planned, said, f"New plan kept as run {new_run}", json_out=json_out,
                            open_ok=open_ok)
            return
        _finish(client, started, wait=wait, save=save, json_out=json_out, label="Revising and rendering",
                open_ok=open_ok)
    except LlxError as e:
        raise output.fail(e)


@varkvid_app.command("open")
def varkvid_open(
    package: Path = typer.Argument(..., help="A video package (.zip): a script with its pictures, clips and music"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Render without asking"),
    plan_only: bool = typer.Option(False, "--plan-only", help="Check and keep the plan, render nothing"),
    wait: bool = typer.Option(None, "--wait/--no-wait", help="Wait for the video (the default in a terminal)"),
    no_open: bool = typer.Option(False, "--no-open", help="Do not open the video in another program"),
    save: Path = typer.Option(None, "--save", help="With --wait: download the (first) video to this file"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Open a video package and render it as written; no AI model rewrites it."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    wait = _interactive(json_out) if wait is None else wait
    try:
        if not package.expanduser().is_file():
            raise LlxError(f"No such file: {package}")
        client = _client(server)
        run = _unwrap(client.upload("/api/varkvid/packages", package.expanduser(), keep="1"))
        run_id, planned = run.get("id"), run.get("plan") or {}
        if not json_out:
            console.print(f"[bold]{escape(str(run.get('title') or ''))}[/bold]  {len(planned.get('shots') or [])} shots, "
                          f"about {planned.get('estimated_seconds')} s, kept as run {run_id}")
        if run.get("problems"):
            raise LlxError(f"{len(run['problems'])} thing(s) to fix before this renders; open /varkvid?run={run_id}.")
        if plan_only or (_interactive(json_out) and not yes and not typer.confirm("Render it?", default=True)):
            if json_out:
                output.print_json(run)
            return
        started = _unwrap(client.post(f"/api/varkvid/runs/{run_id}/render", json={}))
        _finish(client, started, wait=wait, save=save, json_out=json_out, label="Rendering",
                open_ok=_interactive(json_out) and not no_open)
    except LlxError as e:
        raise output.fail(e)


@varkvid_app.command("pack")
def varkvid_pack(
    run_id: str = typer.Argument(..., help="The run (guaardvark varkvid list shows them)"),
    out: Path = typer.Option(None, "--out", "-o", help="Where to save it (default: <run>.video.zip here)"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
):
    """Save a run as a video package: its script, pictures, clips and own music in one zip."""
    try:
        target = (out or Path(f"{run_id}.video.zip")).expanduser()
        _client(server).download(f"/api/varkvid/runs/{run_id}/package", target)
        console.print(f"Saved {target}")
    except LlxError as e:
        raise output.fail(e)


@varkvid_app.command("list")
def varkvid_list(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """List finished VarkVid videos, newest first."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        data = _unwrap(_client(server).get("/api/varkvid/runs"))
        rows = data.get("runs", []) if isinstance(data, dict) else []
        if json_out or output.is_pipe():
            output.print_json(rows)
            return
        table = [{
            "id": r.get("id", ""),
            "title": r.get("title", ""),
            "shapes": ", ".join(r.get("shapes") or {}),
            "video": next(iter((r.get("shapes") or {}).values()), {}).get("video", ""),
        } for r in rows]
        output.print_table(table, columns=["id", "title", "shapes", "video"], title=f"VarkVid ({len(table)})")
    except LlxError as e:
        raise output.fail(e)


@varkvid_app.command("status")
def varkvid_status(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """What VarkVid can use here: the planner model, voices, melt, looks and limits."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        data = _unwrap(_client(server).get("/api/varkvid/status"))
        if json_out or output.is_pipe():
            output.print_json(data)
            return
        voices = data.get("voices") or {}
        limits = data.get("limits") or {}
        output.print_kv({
            "Planner model": data.get("model") or "none (pick one in Settings)",
            "melt": "installed" if data.get("melt") else "not installed",
            "Voices": ", ".join(f"{k}: {len(v)}" for k, v in voices.items()) or "none",
            "Looks": ", ".join(l.get("id", "") for l in data.get("looks") or []),
            "Lengths": ", ".join(str(s) for s in data.get("lengths") or []),
            "Brief limit": limits.get("brief", ""),
            "Facts limit": limits.get("facts", ""),
            "Music tracks": len(data.get("tracks") or []),
        }, title="VarkVid")
    except LlxError as e:
        raise output.fail(e)
