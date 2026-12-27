"""Long takes: one continuous camera move, planned from a brief, then keyframes, then one render."""

import typer

from llx import output
from llx.client import LlxError, get_client
from llx.global_opts import get_global_json, get_global_server
from llx.theme import make_console
from llx.video_loras import ENCODER_HELP, IMAGE_LORA_HELP, LORA_HELP, lora_settings

console = make_console()
long_take_app = typer.Typer(help="Long takes: one unbroken camera move of up to a minute", no_args_is_help=True)

SPEEDS = {"lightning": "lightx2v-4", "standard": "standard"}


def _client(server):
    return get_client(server or get_global_server())


def _span(seconds) -> str:
    minutes = max(1, round(float(seconds) / 60))
    return f"{minutes} min" if minutes < 90 else f"{minutes // 60} h {minutes % 60} min"


def _estimate(take: dict) -> str:
    estimate = take.get("estimate")
    if not estimate:
        return ""
    text = f"about {_span(estimate['seconds'])} on a {estimate['card_vram_gb']} GB card"
    if estimate.get("measured"):
        return text + " (this length was rendered at this speed)"
    if estimate.get("speed_profile") != (estimate.get("basis") or {}).get("speed_profile"):
        return text + " (no take has been rendered at Standard; scaled from single clips)"
    return text + " (scaled from rendered takes)"


def _show(take: dict) -> None:
    """Print a take in the terminal: where it stands, its plan, its video."""
    layout, plan, settings = take.get("layout") or {}, take.get("plan") or {}, take.get("settings") or {}
    status = take.get("status", "")
    if status == "running":
        beat = take.get("heartbeat") or {}
        status = f"running ({take.get('stage')}: {beat.get('phase') or 'waiting for a worker'})"
    clips = take.get("clips") if take.get("method") == "clips" else None
    if clips:
        one = take.get("clip_estimate") or {}
        each = f"about {_span(one['seconds'])} for each clip on a {one['card_vram_gb']} GB card" if one else ""
        output.print_kv({
            "Take": take.get("id", ""),
            "Title": take.get("title") or take.get("brief", "")[:80],
            "Status": status,
            "Length": f"{float(take.get('duration_s') or 0):g} s, {layout.get('keyframes')} pictures, {settings.get('width')}x{settings.get('height')}",
            "Clips": f"{clips.get('ready', 0)} of {clips.get('total', 0)} ready",
            "Render": each,
        })
    else:
        output.print_kv({
            "Take": take.get("id", ""),
            "Title": take.get("title") or take.get("brief", "")[:80],
            "Status": status,
            "Length": f"{layout.get('total_s')} s, {layout.get('keyframes')} keyframes, {settings.get('width')}x{settings.get('height')}",
            "Render": _estimate(take),
        })
    if take.get("error"):
        output.print_warning(take["error"])
    if plan and clips:
        if plan.get("look"):
            console.print(f"[bold]Look[/bold] {plan['look']}")
        words = {"ready": "ready", "not_made": "not made", "out_of_date": "needs remaking", "making": "being made",
                 "failed": "failed", "waiting_picture": "waiting for its picture"}
        output.print_table(
            [{"clip": str(i + 1), "status": words.get(seg.get("state"), seg.get("state", "")),
              "picture": (plan.get("keyframes") or [{}] * (i + 1))[i].get("frame", ""), "note": seg.get("motion", "")}
             for i, seg in enumerate(plan.get("segments") or [])],
            columns=["clip", "status", "picture", "note"], title="Clips")
    elif plan:
        console.print(f"[bold]Camera[/bold] {plan.get('move', '').replace('_', ' ')}: {plan.get('camera', '')}")
        console.print(f"[bold]Motion[/bold] {plan.get('motion', '')}")
        if plan.get("look"):
            console.print(f"[bold]Look[/bold] {plan['look']}")
        for note in plan.get("notes") or []:
            output.print_warning(note)
        output.print_table(
            [{"at": f"{k.get('t', 0):g} s", "status": k.get("status", ""), "picture": k.get("frame", "")}
             for k in plan.get("keyframes") or []],
            columns=["at", "status", "picture"], title="Keyframes")
    if take.get("final_path"):
        stale = " (rendered before the plan last changed)" if take.get("final_stale") else ""
        console.print(f"[bold]Video[/bold]{stale} {take['final_path']}")
    console.print(f"[llx.dim]Open: /video-editor?take={take.get('id', '')}[/llx.dim]")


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


@long_take_app.command("list")
def long_take_list(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """List the newest long takes."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        rows = (_client(server).get("/api/long-shot") or {}).get("long_shots") or []
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"long_shots": rows}})
            return
        output.print_table(
            [{"id": r.get("id", ""), "title": (r.get("title") or r.get("brief") or "")[:60],
              "seconds": r.get("duration_s", ""), "status": r.get("status", "")} for r in rows],
            columns=["id", "title", "seconds", "status"], title=f"Long takes ({len(rows)})")
    except LlxError as e:
        raise output.fail(e)


@long_take_app.command("make")
def long_take_make(
    brief: str = typer.Argument(..., help="What the shot shows from its first frame to its last"),
    seconds: float = typer.Option(30, "--seconds", "-t", help="Length in seconds, 5 to 60 in steps of 5; a take grows past that by adding pictures on its page"),
    look: str = typer.Option(None, "--look", help="Light, palette, art style"),
    opens_on: str = typer.Option(None, "--opens-on", help="Picture the take opens on (library id, filename or path)"),
    ends_on: str = typer.Option(None, "--ends-on", help="Picture the take ends on (library id, filename or path)"),
    speed: str = typer.Option("lightning", "--speed", help="lightning or standard"),
    shape: str = typer.Option("16:9", "--shape", help="16:9, 9:16 or 1:1"),
    size: str = typer.Option(None, "--size", help="16:9: full (1280x736), draft (832x480, about 3x faster) or quick (640x352, about 6x faster); 9:16 and 1:1: draft"),
    render: bool = typer.Option(False, "--render", help="Make the keyframes and render without stopping at the plan"),
    lora: list[str] = typer.Option(None, "--lora", help=LORA_HELP),
    text_encoder: str = typer.Option(None, "--text-encoder", help=ENCODER_HELP),
    image_lora: list[str] = typer.Option(None, "--image-lora", help=IMAGE_LORA_HELP),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Plan a long take from a brief. Stops at the plan unless --render is given."""
    if speed not in SPEEDS:
        raise typer.BadParameter(f"speed must be one of {', '.join(SPEEDS)}")
    body = {"brief": brief, "duration_s": seconds, "style": look, "start_image": opens_on, "end_image": ends_on,
            "settings": {"speed_profile": SPEEDS[speed], "aspect_ratio": shape, "size": size,
                         **lora_settings(lora, text_encoder, image_lora)}, "run_through": render}
    _run(json_out, lambda: _client(server).post("/api/long-shot", json={k: v for k, v in body.items() if v is not None}))
    if not (json_out or get_global_json() or output.is_pipe()):
        console.print("[llx.dim]The plan is being written. Read it with: guaardvark long-take status <take>[/llx.dim]")


@long_take_app.command("status")
def long_take_status(
    take: str = typer.Argument(..., help="Take id, e.g. ls_0123456789ab"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Show a take: where it stands, its plan and its video."""
    _run(json_out, lambda: _client(server).get(f"/api/long-shot/{take}"))


@long_take_app.command("keyframes")
def long_take_keyframes(
    take: str = typer.Argument(..., help="Take id"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Make the keyframe pictures a take still needs (GPU)."""
    _run(json_out, lambda: _client(server).post(f"/api/long-shot/{take}/keyframes", json={}))


@long_take_app.command("size")
def long_take_size(
    take: str = typer.Argument(..., help="Take id"),
    size: str = typer.Argument(..., help="quick, draft or full"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Switch a take between the quick, draft and full video sizes; the next render uses it."""
    _run(json_out, lambda: _client(server).patch(f"/api/long-shot/{take}/plan", json={"settings": {"size": size}}))


@long_take_app.command("render")
def long_take_render(
    take: str = typer.Argument(..., help="Take id"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    clip: int = typer.Option(None, "--clip", "-c", min=1, help="Make only this clip, counted from 1; a clip already made is made again as another version"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Render a take whose keyframes are ready (GPU; status shows the estimate)."""
    if clip is None:
        _run(json_out, lambda: _client(server).post(f"/api/long-shot/{take}/segments", json={}))
    else:
        # One clip: made when it is not ready, made again as another version when it is; a number past the end is refused.
        _run(json_out, lambda: _client(server).post(f"/api/long-shot/{take}/clips", json={"one": clip - 1}))


@long_take_app.command("stop")
def long_take_stop(
    take: str = typer.Argument(..., help="Take id"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Stop the stage a take is running."""
    _run(json_out, lambda: _client(server).post(f"/api/long-shot/{take}/stop", json={}))


@long_take_app.command("delete")
def long_take_delete(
    take: str = typer.Argument(..., help="Take id"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask first"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
):
    """Delete a take and its folder: plan, keyframes and rendered video."""
    if not yes and not typer.confirm(f"Delete take {take}? Its plan, keyframes and rendered video are deleted from disk."):
        raise typer.Exit(1)
    try:
        _client(server).delete(f"/api/long-shot/{take}")
        output.print_success(f"Take {take} deleted")
    except LlxError as e:
        raise output.fail(e)
