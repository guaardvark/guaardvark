"""Vertical and square exports (backend/utils/social_export.py)."""

import shutil
import subprocess

import pytest

from backend.utils import social_export as se

needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg not installed")

LANDSCAPE = {"width": 1280, "height": 720, "duration": 4.0, "fps": 24.0, "has_audio": True}


def _graph(cmd):
    return cmd[cmd.index("-filter_complex") + 1]


def test_blur_is_the_default_and_never_uses_zoompan():
    cmd = se.build_command("in.mp4", "out.mp4", info=LANDSCAPE)
    graph = _graph(cmd)
    assert se.DEFAULT_REFRAME == "blur" and "gblur" in graph and "overlay" in graph
    assert "zoompan" not in graph
    assert "1080:1920" in graph and "fps=30" in graph
    assert cmd[cmd.index("-c:v") + 1] == "libx264" and cmd[cmd.index("-c:a") + 1] == "aac"
    assert cmd[cmd.index("-t") + 1] == "4.000"


def test_crop_and_a_same_shape_source_do_not_blur():
    assert "gblur" not in _graph(se.build_command("in.mp4", "out.mp4", info=LANDSCAPE, reframe="crop"))
    portrait = {**LANDSCAPE, "width": 720, "height": 1280}
    assert "gblur" not in _graph(se.build_command("in.mp4", "out.mp4", info=portrait))


def test_source_tags_are_not_carried_unless_named():
    cmd = se.build_command("in.mp4", "out.mp4", info=LANDSCAPE, tags={"description": "Made with Guaardvark"})
    assert cmd[cmd.index("-map_metadata") + 1] == "-1"
    assert "description=Made with Guaardvark" in cmd


def test_end_card_holds_its_still_for_its_own_length(tmp_path):
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"x")
    cmd = se.build_command("in.mp4", "out.mp4", info=LANDSCAPE, end_card=True, logo_path=str(logo))
    at = cmd.index(str(logo))
    assert cmd[at - 7:at - 1] == ["-framerate", "30", "-loop", "1", "-t", str(se.END_CARD_SECONDS)]
    assert cmd[-2] == f"{LANDSCAPE['duration'] + se.END_CARD_SECONDS:.3f}"
    graph = _graph(cmd)
    assert "concat=n=2:v=1:a=1" in graph and "afade=t=out" in graph
    silent = se.build_command("in.mp4", "out.mp4", info={**LANDSCAPE, "has_audio": False},
                              end_card=True, logo_path=str(logo))
    assert "concat=n=2:v=1:a=0" in _graph(silent) and "-c:a" not in silent


@pytest.mark.parametrize("kwargs", [{"preset": "wide"}, {"reframe": "zoom"}, {"end_card": True}])
def test_unknown_choices_are_refused(kwargs):
    with pytest.raises(se.SocialExportError):
        se.build_command("in.mp4", "out.mp4", info=LANDSCAPE, **kwargs)


def test_caption_ends_with_the_line_and_stays_short():
    assert se.caption("Tree of Faces") == "Tree of Faces, made locally with Guaardvark"
    assert se.caption("A bridge at dawn. Shot on 35mm.") == "A bridge at dawn. Made locally with Guaardvark"
    assert se.caption("") == "Made locally with Guaardvark"
    long = se.caption("word " * 200)
    assert long.endswith("… Made locally with Guaardvark")
    assert len(long) < 170


@needs_ffmpeg
def test_export_renders_vertical_with_an_end_card(tmp_path):
    src = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=2",
                    "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(src)], check=True)
    logo = tmp_path / "logo.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=white:s=64x64",
                    "-frames:v", "1", str(logo)], check=True)
    out = tmp_path / "out.mp4"
    result = se.export(src, out, end_card=True, logo_path=str(logo), timeout=120)
    assert (result["width"], result["height"], result["fps"]) == (1080, 1920, 30.0)
    assert result["has_audio"] is True
    assert abs(result["duration"] - (2 + se.END_CARD_SECONDS)) < 0.2
