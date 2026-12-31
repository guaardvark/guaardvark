"""Finished pictures of an image batch, as image content for an MCP client.

A client that shows MCP image content shows the picture itself instead of a
link (issue #690). The longer side is at most 1024 px, never upscaled, as JPEG
at quality 90: about 250 KB for a 1024x1024 picture, and about 700 prompt
tokens for a vision chat model. At most the first four of a batch are attached;
the rest stay links. ``server.show_pictures`` (on by default) switches it off.
"""
from __future__ import annotations

import base64
import io
import logging
import os
from typing import Iterable, List

logger = logging.getLogger(__name__)

MAX_SIDE = 1024
JPEG_QUALITY = 90
MAX_PICTURES = 4


def show_pictures() -> bool:
    """The server setting, read where the tool runs (the MCP server process)."""
    try:
        from backend.mcp.config import load_config
        return load_config().show_pictures
    except Exception as e:  # noqa: BLE001 - a broken setting must not fail the render
        logger.warning("Could not read server.show_pictures (%s); attaching pictures", e)
        return True


def encode_picture(path) -> str | None:
    """One picture as base64 JPEG, longer side at most MAX_SIDE; None if unreadable."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            im = im.convert("RGB")
            im.thumbnail((MAX_SIDE, MAX_SIDE))  # shrinks only, keeps the aspect ratio
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=JPEG_QUALITY)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not attach picture %s: %s", path, e)
        return None


def batch_pictures(batch_id: str, names: Iterable[str]) -> List[str]:
    """The first MAX_PICTURES of ``names`` (file names in the batch's images
    folder) as base64 JPEGs. The folder is found the way the image route finds
    it; a name that is not a direct child of it is skipped."""
    names = [os.path.basename(str(n)) for n in names if n][:MAX_PICTURES]
    if not names:
        return []
    try:
        from backend.api.batch_image_generation_api import _contained_file, _resolve_batch_output_dir
        from backend.services.batch_image_generator import get_batch_image_generator
        output_dir = _resolve_batch_output_dir(get_batch_image_generator(), batch_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not find the folder of batch %s: %s", batch_id, e)
        return []
    if not output_dir:
        return []
    pictures = []
    for name in names:
        path = _contained_file(output_dir / "images", name)
        if path is None or not path.exists():
            continue
        data = encode_picture(path)
        if data:
            pictures.append(data)
    return pictures
