"""Make an animated GIF from a video in the library, from the terminal.

Posts to /api/video-gif/convert, the conversion the Video to GIF page and the
chat/MCP tool make_gif run. Options left out are chosen for that video by the
backend (GET /api/video-gif/probe shows them; --suggest prints them). In a
terminal the finished GIF is drawn when the terminal can draw it and opened in
the system's image viewer (--no-open leaves it closed).
"""

from pathlib import Path

import typer

import sys

from llx import output
from llx.client import LlxError, get_client
from llx.config import GUAARDVARK_DIR
from llx.global_opts import get_global_json, get_global_server
from llx.media_preview import can_draw, open_with_system, preview_image
from llx.theme import make_console

console = make_console()

ASPECTS = ("original", "1:1", "4:5", "9:16", "16:9")
# A margin over the backend's 180 s limit on one ffmpeg run.
CONVERT_TIMEOUT_S = 240
# Where a GIF is fetched to when --save names no file, so the viewer can open it.
FETCHED = GUAARDVARK_DIR / "gif"


def _unwrap(data):
    return data.get("data", data) if isinstance(data, dict) else data


def _source_fields(video: str) -> dict:
    ref = (video or "").strip()
    if not ref:
        raise LlxError("give the video as a library document id or file name")
    return {"document_id": int(ref)} if ref.isdigit() else {"file": ref}


def _mb(size) -> str:
    return f"{(size or 0) / 1e6:.1f} MB"


def _show(client, download: str, save: Path | None, filename: str, *, open_ok: bool) -> None:
    """Put the GIF in front of the person: drawn here when the terminal can, and opened in
    the system's viewer, which plays it."""
    local = save.expanduser() if save else FETCHED / Path(filename).name
    if not local.is_file():
        try:
            client.download(download, local)
        except LlxError as e:
            output.print_warning(f"Could not fetch the GIF to show it: {e.message}")
            return
    if can_draw():
        preview_image(local, console=console)
    if open_ok and open_with_system(local):
        console.print(f"[llx.dim]Opened in your image viewer: {local}[/llx.dim]")


def gif(
    video: str = typer.Argument(..., help="Library document id or file name of the video"),
    start: float = typer.Option(None, "--start", help="Seconds into the video where the GIF starts"),
    length: float = typer.Option(None, "--length", "-l", help="Length in seconds (default: suited to the video)"),
    fps: int = typer.Option(None, "--fps", help="Frames per second (default: suited to the video)"),
    width: int = typer.Option(None, "--width", help="Width in pixels; height follows the shape"),
    aspect: str = typer.Option(None, "--aspect", help="Center crop: original, 1:1, 4:5, 9:16 or 16:9"),
    once: bool = typer.Option(False, "--once", help="Play once instead of looping"),
    suggest: bool = typer.Option(False, "--suggest", help="Print the video's facts and the suggested settings; make nothing"),
    save: Path = typer.Option(None, "--save", help="Download the GIF to this file"),
    no_open: bool = typer.Option(False, "--no-open", help="Do not open the GIF in the image viewer"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Make an animated GIF from a video in the library."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        if aspect and aspect not in ASPECTS:
            raise LlxError(f"--aspect must be one of {', '.join(ASPECTS)}")
        client = get_client(server or get_global_server())
        source = _source_fields(video)
        options = {"start": start, "duration": length, "fps": fps, "width": width, "aspect": aspect}
        given = {k: v for k, v in options.items() if v is not None}

        if suggest:
            data = _unwrap(client.get("/api/video-gif/probe", **source, **given))
            if json_out or output.is_pipe():
                output.print_json(data)
                return
            src, sug = data.get("source") or {}, data.get("suggestion") or {}
            output.print_kv({
                "Video": f"{data.get('filename')} (document {data.get('document_id')})",
                "Source": f"{src.get('width')}x{src.get('height')} ({src.get('aspect')}), "
                          f"{src.get('fps')} fps, {src.get('duration')} s",
                "Suggested": f"{sug.get('width')}x{sug.get('height')}, {sug.get('fps')} fps, "
                             f"{sug.get('duration')} s from {sug.get('start')} s, {sug.get('aspect')}",
                "Estimated size": f"about {_mb(sug.get('estimated_bytes'))}",
                "Why": "; ".join(sug.get("notes") or []),
            }, title="GIF suggestion")
            return

        body = {**source, **given, "loop": not once}
        with console.status("[llx.brand]Making the GIF…[/llx.brand]", spinner="dots"):
            doc = _unwrap(client.post("/api/video-gif/convert", json=body, timeout=CONVERT_TIMEOUT_S))
        info = doc.get("gif") or {}
        download = f"/api/files/document/{doc.get('id')}/download"
        if save:
            client.download(download, save.expanduser(), console=output.progress_console())
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {**doc, "download_url": download,
                                                             "saved_to": str(save) if save else None}})
            return
        output.print_success(f"GIF ready: {doc.get('filename')} (document {doc.get('id')})")
        console.print(
            f"{_mb(info.get('size_bytes'))} · {info.get('width')}x{info.get('height')} · "
            f"{info.get('frames')} frames at {info.get('fps')} fps · {info.get('duration')} s from "
            f"{info.get('start')} s" + (f" · {info.get('aspect')}" if info.get("aspect") not in (None, "original") else "")
        )
        if save:
            output.print_success(f"Saved {save}")
        else:
            console.print(f"[llx.dim]Download: {download}    Files: Videos / GIF[/llx.dim]")
        if sys.stdin.isatty():
            _show(client, download, save, str(doc.get("filename") or f"{doc.get('id')}.gif"), open_ok=not no_open)
    except LlxError as e:
        raise output.fail(e)
