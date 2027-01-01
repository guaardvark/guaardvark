"""Offline terminal video preview."""

import json
from pathlib import Path

import typer

from llx.global_opts import get_global_json


def play(
    ctx: typer.Context,
    video: Path = typer.Argument(..., help="Local video file"),
    loop: bool = typer.Option(False, "--loop", help="Repeat until you quit"),
    ascii_mode: bool = typer.Option(False, "--ascii", help="Use monochrome text"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Report errors as JSON"),
):
    """Preview a muted video in the terminal. Space pauses, q or Esc exits."""
    from llx.terminal_video import preview

    as_json = json_out or get_global_json()
    try:
        if as_json or ctx.find_root().params.get("non_interactive"):
            raise ValueError("Playback requires an interactive terminal.")
        preview(video, loop, ascii_mode)
    except (OSError, ValueError) as exc:
        if as_json:
            typer.echo(json.dumps({"status": "error", "error": {
                "code": "PLAYBACK_ERROR", "message": str(exc),
            }}))
        else:
            typer.echo(f"Cannot play video. {exc}", err=True)
        raise typer.Exit(1) from exc
