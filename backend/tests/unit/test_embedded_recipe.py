"""Settings carried inside generated files (backend/utils/embedded_recipe.py)."""

import json
import shutil
import struct
import subprocess
import zlib

import pytest

from backend.utils import embedded_recipe as er

needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg not installed")


def _png(path):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    row = b"\x00" + bytes([200, 40, 40]) * 2
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * 2))
        + chunk(b"IEND", b""))
    return path


def _recipe(**extra):
    return er.build("image", mode="t2i", prompt="a harbour at dusk — ünïcode", model="zimage-turbo",
                    seed=42, steps=9, guidance=0.0, width=1024, height=1024, **extra)


def test_build_keeps_known_fields_and_marks_the_app():
    recipe = _recipe(loras=[{"name": "user-a", "strength": 0.8}], not_a_field="x", sampler=None)
    assert recipe["made_with"] == "Guaardvark" and recipe["kind"] == "image"
    assert recipe["loras"] == [{"name": "user-a", "strength": 0.8}]
    assert "not_a_field" not in recipe and "sampler" not in recipe


def test_png_round_trip_leaves_pixels_and_replaces_an_older_recipe(tmp_path):
    path = _png(tmp_path / "a.png")
    pixels = path.read_bytes()[: path.read_bytes().index(b"IEND") - 4]
    assert er.read(path) is None
    assert er.write_png(path, _recipe())
    assert er.write_png(path, _recipe(negative_prompt="blurry"))
    data = path.read_bytes()
    assert data.startswith(pixels)
    assert data.count(b"iTXt" + er.PNG_KEYWORD.encode()) == 1
    assert er.read(path)["negative_prompt"] == "blurry"


def test_embed_never_raises_and_skips_other_files(tmp_path):
    other = tmp_path / "notes.txt"
    other.write_text("x")
    assert er.embed(other, _recipe()) is False
    assert er.embed(tmp_path / "missing.png", _recipe()) is False
    assert er.embed(_png(tmp_path / "b.png"), None) is False


@pytest.mark.parametrize("raw", [
    "{not json",
    "[" * 50000,
    [1, 2],
    {"made_with": "Someone else", "kind": "image", "prompt": "x"},
    {"made_with": "Guaardvark", "prompt": "x"},
    {"made_with": "Guaardvark", "kind": "audio", "prompt": "x"},
    {"made_with": "Guaardvark", "kind": "image"},
    json.dumps({"made_with": "Guaardvark", "kind": "image", "prompt": "a" * (er.MAX_RECIPE_BYTES + 1)}),
    b"\xff\xfe",
])
def test_what_is_not_a_recipe_is_not_offered(raw):
    assert er.sanitize(raw) is None


def test_untrusted_values_are_dropped_or_reduced_to_names():
    recipe = er.sanitize({
        "made_with": "Guaardvark", "kind": "video", "mode": "shell",
        "prompt": "ok\x00\x07", "seed": "12", "steps": 10**9, "guidance": float("nan"),
        "width": True, "fps": 24.0, "steps_typed": "yes",
        "start_image": "..\\..\\secret\\frame.png", "end_image": "/etc/",
        "loras": [{"name": "../../a/b.safetensors", "strength": "big"}, {"name": ".."}, 7,
                  *({"name": f"l{i}"} for i in range(40))],
        "ui_config": {"a": 1}, "__class__": "x",
    })
    assert recipe["prompt"] == "ok"
    assert recipe["start_image"] == "frame.png"
    assert recipe["fps"] == 24
    assert recipe["loras"][0] == {"name": "b.safetensors"}
    assert len(recipe["loras"]) <= er.MAX_LORAS
    for dropped in ("mode", "seed", "steps", "guidance", "width", "end_image", "steps_typed",
                    "ui_config", "__class__"):
        assert dropped not in recipe


def test_a_compressed_or_foreign_text_chunk_is_not_read(tmp_path):
    path = _png(tmp_path / "c.png")
    data = path.read_bytes()
    body = er.PNG_KEYWORD.encode() + b"\x00\x01\x00\x00\x00" + zlib.compress(b'{"made_with":"Guaardvark"}')
    chunk = struct.pack(">I", len(body)) + b"iTXt" + body + struct.pack(">I", zlib.crc32(b"iTXt" + body) & 0xFFFFFFFF)
    path.write_bytes(data[:-12] + chunk + data[-12:])
    assert er.read(path) is None


@needs_ffmpeg
def test_video_round_trip_survives_a_remux(tmp_path):
    src = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=1",
                    "-f", "lavfi", "-i", "sine=d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(src)], check=True)
    recipe = er.build("video", mode="i2v", prompt="a drive along the harbour", model="wan22-14b",
                      seed=7, frames=97, fps=24, start_image="/somewhere/start.png")
    assert er.read(src) is None
    assert er.embed(src, recipe)
    assert er.read(src) == recipe
    assert er.read(src)["start_image"] == "start.png"
    remuxed = tmp_path / "remux.mov"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-c", "copy", str(remuxed)], check=True)
    assert er.read(remuxed) == recipe
    assert not list(tmp_path.glob(".recipe-*"))
