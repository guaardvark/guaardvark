"""The frame an arrangement of mixed footage is rendered at: no clip loses detail to a smaller one."""

from __future__ import annotations

import shutil
import subprocess

import pytest

app = pytest.importorskip("service.app")
pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs ffmpeg")


def _clip(path, size, fps, *extra):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=s={size}:r={fps}:d=1", *extra,
                    "-pix_fmt", "yuv420p", str(path)], check=True)
    return str(path)


def test_the_largest_clip_sets_the_size_and_the_fastest_the_rate(tmp_path):
    small, large = _clip(tmp_path / "small.mp4", "320x180", 60), _clip(tmp_path / "large.mp4", "1280x720", 24)
    for order in ([small, large], [large, small, large]):
        frame = app._profile_for(order)
        assert (frame.width, frame.height, frame.frame_rate.fps) == (1280, 720, 60)


def test_a_phone_video_stored_on_its_side_is_upright_and_uneven_times_are_not_a_rate(tmp_path):
    flat = _clip(tmp_path / "flat.mp4", "320x180", 30)
    turned = tmp_path / "turned.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-display_rotation", "90", "-i", flat, "-c", "copy", str(turned)], check=True)
    assert (app._profile_of(str(turned)).width, app._profile_of(str(turned)).height) == (180, 320)
    uneven = _clip(tmp_path / "uneven.mp4", "320x180", 30, "-vf", "settb=1/90000,setpts='PTS+random(1)*400'", "-fps_mode", "vfr", "-video_track_timescale", "90000")
    assert app._profile_of(uneven).frame_rate.fps <= app.HIGHEST_RATE


def test_files_that_cannot_be_read_leave_the_frame_to_the_caller(tmp_path):
    (tmp_path / "notes.mp4").write_text("no video")
    assert app._profile_for([str(tmp_path / "notes.mp4")]) is None
