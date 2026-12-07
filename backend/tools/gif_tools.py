"""Chat / MCP tool that turns a video, or part of one, into an animated GIF.

It runs the same conversion as POST /api/video-gif/convert
(video_to_gif.make_gif): settings the caller leaves out come from
suggest_gif for that source, and the GIF is filed under Videos / GIF.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Optional

from backend.services.agent_tools import BaseTool, ToolParameter, ToolResult
from backend.services.video_to_gif import ASPECTS, GIF_LIMITS
from backend.utils.backend_http import is_mcp_caller, is_mcp_transport, run_tool_in_backend

logger = logging.getLogger(__name__)

_GIF_RE = re.compile(r"\bgifs?\b", re.IGNORECASE)
# What marks a GIF request as being about an existing video rather than a new
# animation: a video file, a library id, or a pointer at a video already there.
_VIDEO_SOURCE_RE = re.compile(
    r"\.(?:mp4|webm|mov|mkv|avi|m4v)\b"
    r"|\b(?:document|doc|video|clip)\s*(?:id\s*)?#?\d+\b"
    r"|\bvideo[\s-]+to[\s-]+gif\b"
    r"|\b(?:this|that|the|my|our|your|last|previous|above|same|uploaded|rendered)\s+"
    r"(?:[\w-]+\s+){0,2}?(?:video|clip|footage|recording|render|movie|mp4)s?\b",
    re.IGNORECASE,
)


def is_video_to_gif_request(message: str) -> bool:
    """True when a message asks for a GIF made from a video that already exists
    ("make a GIF of the last 5 seconds of this clip", "intro.mp4 to gif")."""
    text = message or ""
    return bool(_GIF_RE.search(text) and _VIDEO_SOURCE_RE.search(text))


def _download_url(doc_id: int) -> str:
    return f"/api/files/document/{doc_id}/download"


# Frames in the still an MCP client is shown of a finished GIF, and the strip's width.
STRIP_FRAMES = 4
STRIP_WIDTH = 1200


def frame_strip(path: Path) -> Optional[bytes]:
    """Frames from across a GIF, side by side in order, as one JPEG; None when it cannot be read.

    An MCP tool result carries one still image, and a still of the first frame alone
    does not show what the GIF does.
    """
    import io

    from PIL import Image, ImageSequence

    try:
        with Image.open(path) as gif:
            frames = [f.convert("RGB") for f in ImageSequence.Iterator(gif)]
    except (OSError, ValueError):
        return None
    if not frames:
        return None
    count = min(STRIP_FRAMES, len(frames))
    # The middle of each stretch, not the very first and last frames, which are often a fade.
    picked = [frames[int((i + 0.5) * len(frames) / count)] for i in range(count)]
    gap = 8
    tile_w = (STRIP_WIDTH - gap * (count - 1)) // count
    tile_h = max(1, round(tile_w * picked[0].height / picked[0].width))
    strip = Image.new("RGB", (tile_w * count + gap * (count - 1), tile_h), (17, 19, 24))
    for i, frame in enumerate(picked):
        strip.paste(frame.resize((tile_w, tile_h), Image.LANCZOS), (i * (tile_w + gap), 0))
    buffer = io.BytesIO()
    strip.save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


class MakeGifTool(BaseTool):
    """Convert a video in the library (or a stretch of it) into an animated GIF."""

    name = "make_gif"
    title = "Video to GIF"
    read_only = False
    destructive = False
    description = (
        "Turn a video that already exists, or part of it, into an animated GIF with ffmpeg (CPU, a few "
        "seconds). Use when the user asks for a GIF of a video or clip in their library, a file they "
        "name, or a video a tool just made. Settings left out are chosen for that video: the whole clip "
        f"when it is at most {GIF_LIMITS.max_duration_s:g} s, its own frame rate when that is low, its own "
        "size when small, kept near 10 MB. The GIF is saved in Files under Videos / GIF and the source is "
        "left alone. To animate a still or make a new looping animation from a prompt, use "
        "generate_animation instead."
    )
    chat_summary = (
        "Make an animated GIF from an existing video (library id, file name or path); start, length, "
        "fps, width and aspect are optional and suited to the video when left out."
    )
    parameters = {
        "video": ToolParameter(
            name="video", type="string", required=True,
            description=(
                "The video: a library document id, a library file name (e.g. clip.mp4), an "
                "/api/files/document/<id>/download link, an /api/outputs/<path> URL, a "
                "guaardvark://outputs/<path> resource URI, or a file path. Over MCP a path must be in "
                "Guaardvark's uploads folder or an outputs folder MCP resources serve."
            ),
        ),
        "start": ToolParameter(
            name="start", type="float", required=False, minimum=0,
            description="Seconds into the video where the GIF starts. Default 0.",
        ),
        "duration": ToolParameter(
            name="duration", type="float", required=False, minimum=0.1, maximum=GIF_LIMITS.max_duration_s,
            description=(f"Length in seconds, at most {GIF_LIMITS.max_duration_s:g}. Default: the whole clip "
                         "when it fits, else a slice suited to it."),
        ),
        "fps": ToolParameter(
            name="fps", type="int", required=False, minimum=GIF_LIMITS.min_fps, maximum=GIF_LIMITS.max_fps,
            description="Frames per second. Default: the source rate when low, else an even fraction of it.",
        ),
        "width": ToolParameter(
            name="width", type="int", required=False, minimum=GIF_LIMITS.min_width,
            maximum=GIF_LIMITS.max_width,
            description="Width in pixels; height follows the shape. Never wider than the source. Default: suited "
                        "to the source.",
        ),
        "aspect": ToolParameter(
            name="aspect", type="string", required=False, enum=list(ASPECTS),
            description="Center crop before scaling: original (default), 1:1, 4:5, 9:16 or 16:9.",
        ),
        "loop": ToolParameter(
            name="loop", type="bool", required=False, default=True,
            description="true (default) repeats forever; false plays once.",
        ),
    }

    def execute(self, video: str, start=None, duration=None, fps=None, width=None,
                aspect: Optional[str] = None, loop=True, **kwargs) -> ToolResult:
        if is_mcp_transport(self):
            # The library, its files and the database session belong to the backend process.
            arguments = {"video": video, "start": start, "duration": duration, "fps": fps,
                         "width": width, "aspect": aspect, "loop": loop}
            return run_tool_in_backend(self.name, {k: v for k, v in arguments.items() if v is not None})
        try:
            return self._make(video, start, duration, fps, width, aspect, loop)
        except Exception as e:  # noqa: BLE001
            logger.exception("make_gif failed")
            return ToolResult(success=False, error=str(e))

    def _resolve(self, video) -> tuple[Optional[Path], Optional[str], Optional[int], Optional[str]]:
        """(path, display name, library id, error) for the ``video`` argument."""
        from backend.models import Document, db
        from backend.services.video_to_gif import is_video_name, pick_video_document
        from backend.utils.media_inputs import (
            accepted_forms, check_media_file, document_file, document_id_from_ref, resolve_media_ref,
        )

        ref = str(video or "").strip()
        if not ref:
            return None, None, None, "video is required: a library document id, file name or path."
        mcp = is_mcp_caller(self)

        def library(doc) -> tuple[Optional[Path], Optional[str], Optional[int], Optional[str]]:
            if not is_video_name(doc.filename):
                return None, None, None, f"Document {doc.id} ({doc.filename}) is not a video."
            path = document_file(doc.id)
            if not path:
                return None, None, None, f"The file for {doc.filename} (document {doc.id}) is missing."
            # The same rules a document link gets from resolve_media_ref.
            checked = check_media_file(path, mcp=mcp, label="video", shown=f"document {doc.id}")
            if not checked.path:
                return None, None, None, checked.error
            return Path(checked.path), doc.filename, doc.id, None

        doc_id = document_id_from_ref(ref)
        if doc_id is not None:
            doc = db.session.get(Document, doc_id)
            if doc is None:
                return None, None, None, f"No library document {doc_id}."
            return library(doc)

        found = resolve_media_ref(
            ref, mcp=mcp, label="video", document_path=document_file, within_install=True,
            accepted=accepted_forms(mcp=mcp, documents=True, within_install=True),
        )
        if found.path:
            path = Path(found.path)
            if not is_video_name(path.name):
                return None, None, None, f"Not a video file: {path.name}"
            return path, path.name, None, None
        if found.refused:
            return None, None, None, found.error
        doc, why = pick_video_document(ref)
        if doc is None:
            return None, None, None, why if why.startswith("Several") else f"{found.error} {why}"
        return library(doc)

    def _make(self, video, start, duration, fps, width, aspect, loop) -> ToolResult:
        from backend.services.video_to_gif import GifRequestError, VideoToGifError, make_gif

        path, name, doc_id, error = self._resolve(video)
        if error:
            return ToolResult(success=False, error=error)
        try:
            made = make_gif(path, source_name=name, source_document_id=doc_id, start=start,
                            duration=duration, fps=fps, width=width, aspect=aspect,
                            loop=str(loop).strip().lower() not in ("0", "false", "no"))
        except (GifRequestError, VideoToGifError) as e:
            return ToolResult(success=False, error=str(e))

        doc, gif = made["document"], made["gif"]
        url = _download_url(doc.id)
        size_mb = gif["size_bytes"] / 1e6
        lines = [
            f"GIF made from {name}: {doc.filename} (document {doc.id}), {size_mb:.1f} MB, "
            f"{gif['width']}x{gif['height']}, {gif['frames']} frames at {gif['fps']} fps, "
            f"{gif['duration']:g} s from {gif['start']:g} s"
            + (f", cropped {gif['aspect']}" if gif["aspect"] != "original" else "") + ".",
        ]
        if made["suggestion"] and made["suggestion"].get("notes"):
            lines.append("Chosen for this video: " + "; ".join(made["suggestion"]["notes"]) + ".")
        lines += [f"Download: {url}", "Saved in Files under Videos / GIF. Open Video to GIF: /video-to-gif"]
        still = {}
        if is_mcp_caller(self):
            import base64
            strip = frame_strip(made["path"])
            if strip:
                still = {"image_base64": base64.b64encode(strip).decode("ascii"), "format": "jpeg"}
                lines.append("Attached: frames from across the GIF, in order. Show it to the user.")
        return ToolResult(
            success=True,
            output="\n".join(lines),
            metadata={
                **still,
                "document_id": doc.id,
                "filename": doc.filename,
                "image_url": url,
                "gif_url": url,
                "prompt": f"GIF from {name}",
                "gif": gif,
                "source": {**made["source"], "document_id": doc_id, "filename": name},
                "studio_url": "/video-to-gif",
            },
        )
