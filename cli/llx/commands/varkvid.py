"""VarkVid: a narrated motion-graphics video from a brief, made and listed from the terminal.

`make` posts to /api/varkvid/make, the job the chat and MCP tool generate_varkvid
start: the planner writes the plan, then it renders. The run then shows on the
VarkVid page, where its plan opens for changes.
"""

import time
from pathlib import Path

import typer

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

    with console.status("[llx.brand]Writing the plan…[/llx.brand]", spinner="dots") as status:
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


@varkvid_app.command("make")
def varkvid_make(
    brief: str = typer.Argument(None, help="What the video is about, or its whole script"),
    file: str = typer.Option(None, "--file", "-f", help="Read the brief from a UTF-8 text file"),
    facts: str = typer.Option(None, "--facts", help="Notes or figures the video may use"),
    facts_file: str = typer.Option(None, "--facts-file", help="Read the facts from a UTF-8 text file"),
    seconds: int = typer.Option(60, "--seconds", "-d", help="About how long: 30, 60, 90 or 120"),
    shape: str = typer.Option("wide", "--shape", help="wide (16:9), tall (9:16) or both"),
    look: str = typer.Option(None, "--look", help="Color scheme (default: matches the mood)"),
    voice: str = typer.Option(None, "--voice", help="Narrator voice id (default: best available)"),
    music: str = typer.Option("auto", "--music", help="auto, none, or a track id"),
    plan_only: bool = typer.Option(False, "--plan-only", help="Write the plan and print it; render nothing"),
    wait: bool = typer.Option(False, "--wait", "-w", help="Wait for the video and print where it is"),
    save: Path = typer.Option(None, "--save", help="With --wait: download the (first) video to this file"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Make a narrated explainer video from a brief: the plan is written, then rendered."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        text = _text(brief, file, "brief").strip()
        if not text:
            raise LlxError("give the brief as text or with --file")
        if shape not in SHAPES:
            raise LlxError(f"--shape must be one of {', '.join(SHAPES)}")
        body = {"brief": text, "facts": _text(facts, facts_file, "facts"), "seconds": seconds,
                "shapes": SHAPES[shape], "render": not plan_only}
        if look:
            body["look"] = look
        if voice:
            body["voice"] = voice
        if music and music != "auto":
            body["track"] = music
        client = _client(server)
        started = _unwrap(client.post("/api/varkvid/make", json=body))
        job_id = started.get("job_id", "")
        if not (wait or save) or not job_id:
            if json_out or output.is_pipe():
                output.print_json(started)
                return
            output.print_success(f"VarkVid started (job {job_id})")
            console.print(f"[llx.dim]Follow it: guaardvark jobs watch {job_id}    Open: /varkvid[/llx.dim]")
            return

        info = _watch(client, job_id, started.get("progress_key"))
        result = (info.get("raw") or {}).get("result") or {}
        if json_out or output.is_pipe():
            data = {k: v for k, v in info.items() if k != "raw"}
            data["output"] = result.get("output")
            if info["status"] != "completed":
                from llx.commands.jobs import job_failure_json
                output.print_json(job_failure_json(data))
                raise typer.Exit(output.EXIT_JOB_FAILED)
            output.print_json({"status": "success", "data": data})
        elif info["status"] != "completed":
            output.print_error(str(info.get("error") or f"VarkVid {info['status']}"), code="JOB_FAILED")
            raise typer.Exit(output.EXIT_JOB_FAILED)
        else:
            output.print_success("Plan written" if plan_only else "VarkVid ready")
            console.print(str(result.get("output") or ""))
        if save and info.get("files"):
            client.download(info["files"][0], save.expanduser(), console=output.progress_console())
            if not (json_out or output.is_pipe()):
                output.print_success(f"Saved {save}")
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
