"""VarkVid: a narrated motion-graphics video from a brief, made and listed from the terminal.

`make` posts to /api/varkvid/make, the job the chat and MCP tool generate_varkvid
start: the planner writes the plan, kept as a run, then it renders. In a terminal
the plan is shown first and the command asks before rendering; --yes, a pipe or
--json renders straight away. `render` and `revise` act on a kept run through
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
from llx.global_opts import get_global_json, get_global_server
from llx.theme import make_console

console = make_console()
varkvid_app = typer.Typer(help="VarkVid: narrated explainer videos from a brief", no_args_is_help=True)

SHAPES = {"wide": ["wide"], "tall": ["tall"], "both": ["wide", "tall"]}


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


def _fail_job(info: dict, json_out: bool):
    if json_out or output.is_pipe():
        from llx.commands.jobs import job_failure_json
        output.print_json(job_failure_json({k: v for k, v in info.items() if k != "raw"}))
    else:
        output.print_error(str(info.get("error") or f"VarkVid {info['status']}"), code="JOB_FAILED")
    raise typer.Exit(output.EXIT_JOB_FAILED)


def _finish(client, started: dict, *, wait: bool, save: Path | None, json_out: bool, label: str) -> None:
    """Report a started job, or wait for it (and save the video) as asked."""
    job_id = started.get("job_id", "")
    run_id = started.get("run_id", "")
    if not (wait or save) or not job_id:
        if json_out or output.is_pipe():
            output.print_json(started)
            return
        output.print_success(f"{label} (job {job_id}, run {run_id})")
        console.print(f"[llx.dim]Follow it: guaardvark jobs watch {job_id}    Open: /varkvid?run={run_id}[/llx.dim]")
        return
    info = _watch(client, job_id, started.get("progress_key"))
    result = (info.get("raw") or {}).get("result") or {}
    if info["status"] != "completed":
        _fail_job(info, json_out)
    if json_out or output.is_pipe():
        data = {k: v for k, v in info.items() if k != "raw"}
        data["output"] = result.get("output")
        data["run_id"] = (result.get("metadata") or {}).get("run_id") or run_id
        output.print_json({"status": "success", "data": data})
    else:
        output.print_success("VarkVid ready")
        console.print(escape(str(result.get("output") or "")))
    if save and info.get("files"):
        client.download(info["files"][0], save.expanduser(), console=output.progress_console())
        if not (json_out or output.is_pipe()):
            output.print_success(f"Saved {save}")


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
             "shots": planned.get("shots") or []}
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


def _review_then_render(client, started: dict, render_body: dict, *, wait: bool, save: Path | None) -> None:
    """Show the kept plan and ask before rendering it: Y renders, n keeps it, e edits it."""
    run_id, planned, _text = _plan_of(client, started)
    while True:
        console.print()
        console.print(_shot_text(planned))
        problems = _unwrap(client.post("/api/varkvid/review", json={
            "plan": planned, "shapes": render_body.get("shapes") or ["wide"]})).get("problems") or []
        if problems:
            output.print_warning(f"{len(problems)} shot(s) cannot render as written: "
                                 + ", ".join(f"shot {p['shot'] + 1} ({p['code']})" for p in problems))
        try:
            answer = typer.prompt("Render it? [Y/n/e]", default="y", show_default=False).strip().lower()
        except (KeyboardInterrupt, EOFError, typer.Abort):
            answer = "n"
        if answer in ("e", "edit"):
            planned = _edit(client, run_id, planned) or planned
            continue
        if answer in ("", "y", "yes"):
            break
        console.print(f"[llx.dim]Kept as run {run_id}. Render it later: guaardvark varkvid render {run_id}    "
                      f"Change it: guaardvark varkvid revise {run_id} \"...\"    Edit it: /varkvid?run={run_id}[/llx.dim]")
        return
    started = _unwrap(client.post(f"/api/varkvid/runs/{run_id}/render", json=render_body))
    _finish(client, started, wait=wait, save=save, json_out=False, label="Rendering")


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
    look: str = typer.Option(None, "--look", help="Color scheme (default: matches the mood)"),
    voice: str = typer.Option(None, "--voice", help="Narrator voice id (default: best available)"),
    music: str = typer.Option("auto", "--music", help="auto, none, or a track id"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Render without showing the plan first"),
    plan_only: bool = typer.Option(False, "--plan-only", help="Write the plan, keep it as a run and print it; render nothing"),
    wait: bool = typer.Option(False, "--wait", "-w", help="Wait for the video and print where it is"),
    save: Path = typer.Option(None, "--save", help="With --wait: download the (first) video to this file"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Make a narrated explainer video from a brief. In a terminal the plan is shown before it renders."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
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
            _review_then_render(client, started, {}, wait=wait, save=save)
            return
        if plan_only:
            run_id, planned, said = _plan_of(client, started)
            if json_out or output.is_pipe():
                output.print_json({"status": "success", "data": {"run_id": run_id, "plan": planned, "output": said}})
                return
            output.print_success(f"Plan kept as run {run_id}")
            console.print(_shot_text(planned))
            console.print(f"[llx.dim]Render it: guaardvark varkvid render {run_id}[/llx.dim]")
            return
        _finish(client, started, wait=wait, save=save, json_out=json_out, label="VarkVid started")
    except LlxError as e:
        raise output.fail(e)


@varkvid_app.command("render")
def varkvid_render(
    run_id: str = typer.Argument(..., help="The run whose plan to render (guaardvark varkvid list, or the id make printed)"),
    shape: str = typer.Option(None, "--shape", help="wide, tall or both (default: as the plan was asked)"),
    voice: str = typer.Option(None, "--voice", help="Narrator voice id (default: as the plan was asked)"),
    music: str = typer.Option(None, "--music", help="auto, none, or a track id (default: as the plan was asked)"),
    wait: bool = typer.Option(False, "--wait", "-w", help="Wait for the video and print where it is"),
    save: Path = typer.Option(None, "--save", help="With --wait: download the (first) video to this file"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Render a kept plan. A run that already has a video renders again as a new run."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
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
        _finish(client, started, wait=wait, save=save, json_out=json_out, label="Rendering")
    except LlxError as e:
        raise output.fail(e)


@varkvid_app.command("revise")
def varkvid_revise(
    run_id: str = typer.Argument(..., help="The run whose plan to change"),
    instruction: str = typer.Argument(..., help='What to change, e.g. "make shot 2 shorter, warmer look"'),
    yes: bool = typer.Option(False, "--yes", "-y", help="Render the new plan without showing it first"),
    plan_only: bool = typer.Option(False, "--plan-only", help="Write the new plan and print it; render nothing"),
    wait: bool = typer.Option(False, "--wait", "-w", help="Wait for the video and print where it is"),
    save: Path = typer.Option(None, "--save", help="With --wait: download the (first) video to this file"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Change a run's plan by an instruction. The new plan is a new run; the old one stays."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        ask = _interactive(json_out) and not yes and not plan_only
        client = _client(server)
        started = _unwrap(client.post(f"/api/varkvid/runs/{run_id}/revise",
                                      json={"instruction": instruction, "review": ask or plan_only}))
        if ask:
            _review_then_render(client, started, {}, wait=wait, save=save)
            return
        if plan_only:
            new_run, planned, said = _plan_of(client, started)
            if json_out or output.is_pipe():
                output.print_json({"status": "success", "data": {"run_id": new_run, "plan": planned, "output": said}})
                return
            output.print_success(f"New plan kept as run {new_run}")
            console.print(_shot_text(planned))
            return
        _finish(client, started, wait=wait, save=save, json_out=json_out, label="Revising and rendering")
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
