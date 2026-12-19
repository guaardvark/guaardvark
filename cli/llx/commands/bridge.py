"""Bridge clips: the footage between the end of one video and the start of another."""

import typer

from llx import output
from llx.client import LlxError, get_client
from llx.global_opts import get_global_json, get_global_server
from llx.theme import make_console
from llx.video_loras import ENCODER_HELP, VIDEO_GEN_LORA_HELP, lora_settings

console = make_console()
bridge_app = typer.Typer(help="Bridge two videos with about five seconds of new footage", no_args_is_help=True)


def _client(server):
    return get_client(server or get_global_server())


def _show(b: dict) -> None:
    status = b.get("status", "")
    beat = b.get("heartbeat")
    if beat:
        status = f"running ({beat.get('phase')}, {beat.get('elapsed_s')} s"
        status += f" of about {b['estimate']['seconds']} s)" if b.get("estimate") else ")"
    output.print_kv({
        "Bridge": b.get("id", ""),
        "From": (b.get("a") or {}).get("name", ""),
        "To": (b.get("b") or {}).get("name", ""),
        "Size": f"{b.get('width')}x{b.get('height')}",
        "Status": status,
    })
    if b.get("error"):
        output.print_warning(b["error"])
    if b.get("status") == "done":
        console.print(f"[bold]Joined video[/bold] {b.get('joined_path')}")
        console.print(f"[bold]Bridge alone[/bold] {b.get('bridge_path')}")
        console.print(f"The bridge starts {b.get('bridge_starts_s')} s into the joined video.")
        rows = [r for r in (b.get("report") or {}).get("rows") or [] if r.get("ratio") is not None]
        if rows:
            worst = max(rows, key=lambda r: r["ratio"])
            note = ", which may show as a jump" if worst.get("flagged") else ""
            console.print(f"Hardest change at the joins: {worst['ratio']}x the motion around it{note}.")


def _run(json_out: bool, call) -> None:
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        data = call()
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": data})
            return
        _show(data)
    except LlxError as e:
        raise output.fail(e)


@bridge_app.command("make")
def bridge_make(
    clip_a: str = typer.Argument(..., help="The video the bridge leaves from: library id, file name or path"),
    clip_b: str = typer.Argument(..., help="The video the bridge arrives at: library id, file name or path"),
    prompt: str = typer.Option(None, "--prompt", "-p", help="What happens between them; left out, the two moments are described"),
    size: str = typer.Option(None, "--size", help="quick, draft or full, where clip A's shape is offered at it"),
    a_end: float = typer.Option(None, "--a-end", help="Seconds into clip A where the bridge leaves from (default: its end)"),
    b_start: float = typer.Option(None, "--b-start", help="Seconds into clip B where the bridge arrives (default: its start)"),
    lora: list[str] = typer.Option(None, "--lora", help=VIDEO_GEN_LORA_HELP),
    text_encoder: str = typer.Option(None, "--text-encoder", help=ENCODER_HELP),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Start a bridge between two videos (GPU)."""
    body = {"clip_a": clip_a, "clip_b": clip_b, "prompt": prompt, "size": size, "a_end": a_end, "b_start": b_start,
            **lora_settings(lora, text_encoder)}
    _run(json_out, lambda: _client(server).post("/api/clip-bridge", json={k: v for k, v in body.items() if v is not None}))
    if not (json_out or get_global_json() or output.is_pipe()):
        console.print("[llx.dim]Rendering. Follow it with: guaardvark bridge status <bridge>[/llx.dim]")


@bridge_app.command("write")
def bridge_write(
    clip_a: str = typer.Argument(..., help="The video the bridge leaves from: library id, file name or path"),
    clip_b: str = typer.Argument(..., help="The video the bridge arrives at: library id, file name or path"),
    sentence: str = typer.Argument("", help="What happens between them, in plain words (may be left out)"),
    a_end: float = typer.Option(None, "--a-end", help="Seconds into clip A where the bridge leaves from"),
    b_start: float = typer.Option(None, "--b-start", help="Seconds into clip B where the bridge arrives"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Write the bridge's prompt from a plain sentence and the two end pictures (chat model, no render)."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    body = {"clip_a": clip_a, "clip_b": clip_b, "prompts": [sentence], "a_end": a_end, "b_start": b_start}
    try:
        data = _client(server).post("/api/clip-bridge/write", json={k: v for k, v in body.items() if v is not None})
    except LlxError as e:
        raise output.fail(e)
    if json_out or output.is_pipe():
        output.print_json({"status": "success", "data": data})
        return
    written = (data.get("prompts") or [""])[0]
    console.print(written)
    console.print(f'[llx.dim]Render it with: guaardvark bridge make {clip_a} {clip_b} --prompt "<the prompt>"[/llx.dim]')


@bridge_app.command("list")
def bridge_list(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """List the newest bridges."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        rows = (_client(server).get("/api/clip-bridge") or {}).get("bridges") or []
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"bridges": rows}})
            return
        output.print_table(
            [{"id": r.get("id", ""), "from": (r.get("a") or {}).get("name", "")[:36], "to": (r.get("b") or {}).get("name", "")[:36],
              "size": f"{r.get('width')}x{r.get('height')}", "status": r.get("status", "")} for r in rows],
            columns=["id", "from", "to", "size", "status"], title=f"Bridges ({len(rows)})")
    except LlxError as e:
        raise output.fail(e)


@bridge_app.command("status")
def bridge_status(
    bridge: str = typer.Argument(..., help="Bridge id, e.g. br_0123456789ab"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Show a bridge: its progress, then its videos."""
    _run(json_out, lambda: _client(server).get(f"/api/clip-bridge/{bridge}"))


@bridge_app.command("stop")
def bridge_stop(
    bridge: str = typer.Argument(..., help="Bridge id"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Stop a bridge's render."""
    _run(json_out, lambda: _client(server).post(f"/api/clip-bridge/{bridge}/stop", json={}))


@bridge_app.command("delete")
def bridge_delete(
    bridge: str = typer.Argument(..., help="Bridge id"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask first"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
):
    """Delete a bridge's folder. The copies filed under Files stay."""
    if not yes and not typer.confirm(f"Delete bridge {bridge}? Its folder is deleted from disk; the copies filed under Files stay."):
        raise typer.Exit(1)
    try:
        _client(server).delete(f"/api/clip-bridge/{bridge}")
        output.print_success(f"Bridge {bridge} deleted")
    except LlxError as e:
        raise output.fail(e)
