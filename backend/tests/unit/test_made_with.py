"""The credit line written into generated files (backend/utils/made_with.py)."""
import shutil
import struct
import subprocess
import zlib

import pytest

from backend.utils import made_with


def _png(*extra_chunks: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00")
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + b"".join(extra_chunks)
            + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def _texts(data: bytes) -> list:
    return [(kind, body) for kind, body, _, _ in made_with._png_chunks(data) if kind in (b"tEXt", b"iTXt")]


def test_png_gets_the_credit_once_and_keeps_its_pixels(tmp_path):
    path = tmp_path / "a.png"
    path.write_bytes(_png())
    before = [c for c in made_with._png_chunks(path.read_bytes()) if c[0] == b"IDAT"]

    assert made_with.stamp(path) is True
    assert made_with.stamp(path) is True

    data = path.read_bytes()
    assert _texts(data) == [
        (b"tEXt", b"Software\x00Guaardvark"),
        (b"tEXt", b"Comment\x00Made with Guaardvark - guaardvark.com"),
    ]
    assert [c[1] for c in made_with._png_chunks(data) if c[0] == b"IDAT"] == [c[1] for c in before]


def test_stamping_drops_settings_an_earlier_version_wrote(tmp_path):
    legacy = made_with._png_chunk(b"iTXt", b"guaardvark\x00\x00\x00\x00\x00{\"prompt\":\"x\"}")
    other = made_with._png_chunk(b"tEXt", b"Author\x00someone")
    path = tmp_path / "a.png"
    path.write_bytes(_png(legacy, other))

    assert made_with.stamp(path) is True

    kinds = _texts(path.read_bytes())
    assert (b"tEXt", b"Author\x00someone") in kinds
    assert not any(kind == b"iTXt" for kind, _ in kinds)


def test_other_files_are_left_alone(tmp_path):
    path = tmp_path / "a.jpg"
    path.write_bytes(b"not a picture this module writes")
    assert made_with.stamp(path) is False
    assert path.read_bytes() == b"not a picture this module writes"
    assert made_with.stamp(tmp_path / "missing.png") is False


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")
def test_video_carries_the_credit_in_its_tags(tmp_path):
    path = tmp_path / "a.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=8",
                    "-t", "1", "-pix_fmt", "yuv420p", str(path)], check=True)

    assert made_with.stamp(path) is True

    tags = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=comment,description",
                           "-of", "default=nw=1", str(path)], capture_output=True, text=True).stdout
    assert f"TAG:comment={made_with.CREDIT}" in tags
    assert f"TAG:description={made_with.CREDIT}" in tags
