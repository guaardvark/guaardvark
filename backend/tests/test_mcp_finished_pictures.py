"""Issue #690: a finished picture goes back to an MCP client as image content.

The longer side is at most 1024 px, never upscaled, as JPEG; at most the first
four of a batch are attached and the rest stay links; generate_image with
wait_for_result and get_generation_status once the batch is complete; the batch
folder is found through ``_resolve_batch_output_dir``. The server setting
``show_pictures`` starts on and switches it off.
"""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.tests._mcp_sdk import use_mcp_sdk

use_mcp_sdk()  # mcp below must be the SDK; see backend/tests/_mcp_sdk.py

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

from backend.mcp import pictures  # noqa: E402
from backend.tools import image_tools  # noqa: E402
from backend.tools.image_tools import GenerationStatusTool, ImageGeneratorTool  # noqa: E402


def _png(path: Path, size=(64, 64)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (200, 30, 30)).save(path, format="PNG")
    return path


def _size_of(b64: str):
    with Image.open(io.BytesIO(base64.b64decode(b64))) as im:
        return im.format, im.size


# --------------------------------------------------------------------------
# The adapter turns a list in the metadata into one image block each
# --------------------------------------------------------------------------
def test_image_blocks_take_a_list_of_pictures():
    from backend.mcp.tools_adapter import _image_blocks
    result = SimpleNamespace(metadata={"image_base64": ["AAAA", "BBBB", "", None], "format": "jpg"})
    blocks = _image_blocks(result)
    assert [b.data for b in blocks] == ["AAAA", "BBBB"]
    assert {b.mime_type for b in blocks} == {"image/jpeg"}


def test_image_blocks_still_take_one_picture():
    from backend.mcp.tools_adapter import _image_blocks
    blocks = _image_blocks(SimpleNamespace(metadata={"image_base64": "AAAA", "format": "png"}))
    assert [(b.data, b.mime_type) for b in blocks] == [("AAAA", "image/png")]


# --------------------------------------------------------------------------
# Encoding: 1024 px at most, never upscaled, JPEG
# --------------------------------------------------------------------------
def test_a_large_picture_is_scaled_to_a_longer_side_of_1024(tmp_path):
    data = pictures.encode_picture(_png(tmp_path / "big.png", (2048, 1024)))
    assert _size_of(data) == ("JPEG", (1024, 512))


def test_a_small_picture_is_not_upscaled(tmp_path):
    data = pictures.encode_picture(_png(tmp_path / "small.png", (300, 200)))
    assert _size_of(data) == ("JPEG", (300, 200))


def test_an_unreadable_file_gives_nothing_instead_of_raising(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not a picture")
    assert pictures.encode_picture(bad) is None


# --------------------------------------------------------------------------
# The batch folder, through _resolve_batch_output_dir
# --------------------------------------------------------------------------
@pytest.fixture
def batch_dir(tmp_path, monkeypatch):
    import backend.api.batch_image_generation_api as api
    import backend.services.batch_image_generator as gen
    seen = {}

    def _resolve(generator, batch_id):
        seen["batch_id"] = batch_id
        return tmp_path / batch_id

    monkeypatch.setattr(api, "_resolve_batch_output_dir", _resolve)
    monkeypatch.setattr(gen, "get_batch_image_generator", lambda: object())
    return tmp_path, seen


def test_only_the_first_four_of_a_batch_are_attached(batch_dir):
    root, seen = batch_dir
    names = [f"img_{i}.png" for i in range(6)]
    for n in names:
        _png(root / "B1" / "images" / n)
    got = pictures.batch_pictures("B1", names)
    assert len(got) == pictures.MAX_PICTURES == 4
    assert seen["batch_id"] == "B1"


def test_a_name_outside_the_images_folder_is_not_read(batch_dir):
    root, _ = batch_dir
    _png(root / "B1" / "secret.png")
    _png(root / "B1" / "images" / "ok.png")
    assert len(pictures.batch_pictures("B1", ["../secret.png", "ok.png"])) == 1


def test_an_unknown_batch_attaches_nothing(monkeypatch):
    import backend.api.batch_image_generation_api as api
    import backend.services.batch_image_generator as gen
    monkeypatch.setattr(api, "_resolve_batch_output_dir", lambda g, b: None)
    monkeypatch.setattr(gen, "get_batch_image_generator", lambda: object())
    assert pictures.batch_pictures("nope", ["a.png"]) == []


# --------------------------------------------------------------------------
# The server setting: on unless switched off
# --------------------------------------------------------------------------
@pytest.fixture
def no_config_file(monkeypatch):
    monkeypatch.setenv("GUAARDVARK_MCP_CONFIG", "none")
    monkeypatch.delenv("GUAARDVARK_MCP_SHOW_PICTURES", raising=False)


def test_pictures_are_on_by_default(no_config_file):
    from backend.mcp.config import load_config
    assert load_config().show_pictures is True
    assert pictures.show_pictures() is True


def test_the_environment_switches_pictures_off(no_config_file, monkeypatch):
    from backend.mcp.config import load_config
    monkeypatch.setenv("GUAARDVARK_MCP_SHOW_PICTURES", "false")
    assert load_config().show_pictures is False


def test_mcp_json_switches_pictures_off(tmp_path, monkeypatch):
    from backend.mcp.config import load_config
    cfg = tmp_path / "mcp.json"
    cfg.write_text(json.dumps({"server": {"show_pictures": False}}))
    monkeypatch.setenv("GUAARDVARK_MCP_CONFIG", str(cfg))
    monkeypatch.delenv("GUAARDVARK_MCP_SHOW_PICTURES", raising=False)
    assert load_config().show_pictures is False


# --------------------------------------------------------------------------
# get_generation_status and generate_image's wait
# --------------------------------------------------------------------------
def _completed(n=6, status="completed"):
    return {
        "kind": "image", "batch_id": "B1", "status": status, "completed": n, "failed": 0, "total": n,
        "error": None, "errors": [], "failures": [], "failure": None, "studio_url": "/images",
        "files": [{"url": f"/api/batch-image/image/B1/img_{i}.png", "model": "flux3-klein", "steps": 4}
                  for i in range(n)],
    }


def _status_tool(monkeypatch, info, *, mcp=True, on=True):
    tool = GenerationStatusTool()
    tool.set_context({"transport": "mcp"} if mcp else {})
    monkeypatch.setattr(image_tools, "is_mcp_transport", lambda t: mcp)
    monkeypatch.setattr(GenerationStatusTool, "_read", lambda self, b: (info, None))
    asked = []

    def _pictures(batch_id, names):
        asked.append(list(names))
        return [f"PIC{i}" for i in range(min(4, len(names)))]

    monkeypatch.setattr(pictures, "batch_pictures", _pictures)
    monkeypatch.setattr(pictures, "show_pictures", lambda: on)
    return tool, asked


def test_status_of_a_finished_batch_attaches_the_first_four(monkeypatch):
    tool, asked = _status_tool(monkeypatch, _completed(6))
    result = tool.execute(batch_id="B1")
    assert result.metadata["image_base64"] == ["PIC0", "PIC1", "PIC2", "PIC3"]
    assert result.metadata["format"] == "jpeg"
    assert asked == [[f"img_{i}.png" for i in range(6)]]
    assert "Attached: 4 pictures (the other 2 are only links)" in result.output
    assert result.output.count("File: ") == 6, "every picture keeps its link"


def test_one_picture_left_over_is_named_in_the_singular(monkeypatch):
    tool, _ = _status_tool(monkeypatch, _completed(5))
    assert "Attached: 4 pictures (the other one is only a link)" in tool.execute(batch_id="B1").output


def test_status_of_one_finished_picture_says_so(monkeypatch):
    tool, _ = _status_tool(monkeypatch, _completed(1))
    result = tool.execute(batch_id="B1")
    assert result.metadata["image_base64"] == ["PIC0"]
    assert "Attached: the picture. Show it to the user with its link." in result.output


@pytest.mark.parametrize("info, mcp, on", [
    (_completed(2, status="running"), True, True),   # not complete yet
    (_completed(2), False, True),                     # chat or the Studio, not MCP
    (_completed(2), True, False),                     # server set to links only
])
def test_no_pictures_unless_complete_over_mcp_and_switched_on(monkeypatch, info, mcp, on):
    tool, asked = _status_tool(monkeypatch, info, mcp=mcp, on=on)
    result = tool.execute(batch_id="B1")
    assert "image_base64" not in (result.metadata or {})
    assert "Attached:" not in result.output
    assert asked == []


def test_generate_image_waiting_returns_the_picture(monkeypatch):
    from backend.services.agent_tools import ToolResult

    def _status(self, batch_id, **kw):
        meta = {**_completed(1), "image_base64": ["PIC0"], "format": "jpeg"}
        return ToolResult(success=True, output="done", metadata=meta)

    monkeypatch.setattr(GenerationStatusTool, "execute", _status)
    monkeypatch.setattr(ImageGeneratorTool, "POLL_INTERVAL_S", 0)
    result = ImageGeneratorTool()._wait_http("B1", "a red lighthouse", {"steps": 4})
    assert result.success
    assert result.metadata["image_base64"] == ["PIC0"]
    assert result.metadata["format"] == "jpeg"
    assert "Attached: the picture." in result.output
    assert "Image URL: /api/batch-image/image/B1/img_0.png" in result.output
