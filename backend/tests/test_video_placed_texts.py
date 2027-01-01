"""Texts a person placed on the Video Editor's preview, drawn into the video: a real ffmpeg pass over a
small flat video, read back frame by frame."""
import shutil
import subprocess

import numpy as np
import pytest

from backend.services import video_text_overlay as vto

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs ffmpeg")


def _flat(path, size="640x360"):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c=0x204060:s={size}:r=10:d=3",
                    "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def _frame(path, t, w=640, h=360):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(h, w, 3)


def _box(frame):
    """left, top, right, bottom of the near-white letters."""
    ys, xs = np.where(frame.min(axis=2) > 200)
    return (xs.min(), ys.min(), xs.max(), ys.max()) if len(xs) else None


def test_a_text_is_drawn_where_it_was_put(tmp_path):
    out = tmp_path / "out.mp4"
    vto.burn_texts(_flat(tmp_path / "in.mp4"), out, [{"text": "HELLO", "x": 960, "y": 540, "fontSize": 108}])
    left, top, right, bottom = _box(_frame(out, 1))
    # Half across and half down a 640x360 frame, in letters a tenth of its height.
    assert 320 <= left <= 328 and 180 <= top <= 192 and bottom - top <= 30 and right > left + 60


def test_a_text_shows_only_between_its_times(tmp_path):
    out = tmp_path / "out.mp4"
    vto.burn_texts(_flat(tmp_path / "in.mp4"), out, [{"text": "NOW", "x": 100, "y": 100, "fontSize": 200, "startSeconds": 1, "endSeconds": 2}])
    assert [_box(_frame(out, t)) is not None for t in (0.5, 1.5, 2.5)] == [False, True, False]


def test_a_turned_text_stays_about_its_middle(tmp_path):
    flat, turned = tmp_path / "flat.mp4", tmp_path / "turned.mp4"
    text = {"text": "LONG WORDS", "x": 600, "y": 400, "fontSize": 90}
    source = _flat(tmp_path / "in.mp4")
    vto.burn_texts(source, flat, [text])
    vto.burn_texts(source, turned, [{**text, "rotation": 90}])
    a, b = _box(_frame(flat, 1)), _box(_frame(turned, 1))
    assert a[2] - a[0] > a[3] - a[1] and b[3] - b[1] > b[2] - b[0]
    assert abs((a[0] + a[2]) - (b[0] + b[2])) <= 12 and abs((a[1] + a[3]) - (b[1] + b[3])) <= 12


def test_quotes_percent_signs_and_lines_are_drawn_as_typed(tmp_path):
    out = tmp_path / "out.mp4"
    vto.burn_texts(_flat(tmp_path / "in.mp4"), out, [{"text": "it's 100%: \\ ok\nsecond", "x": 90, "y": 90, "fontSize": 90}])
    left, top, right, bottom = _box(_frame(out, 1))
    assert bottom - top > 40  # two lines


def test_nothing_to_draw_is_refused(tmp_path):
    with pytest.raises(vto.VideoOverlayError, match="Empty text"):
        vto.burn_texts(_flat(tmp_path / "in.mp4"), tmp_path / "out.mp4", [{"text": "  "}])


def test_a_files_facts_are_its_length_size_as_shown_rate_and_sound(tmp_path):
    flat = _flat(tmp_path / "flat.mp4")
    assert vto.media_facts(flat) == {"seconds": 3.0, "width": 640, "height": 360, "fps": 10.0, "audio": False}
    turned = tmp_path / "turned.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-display_rotation", "90", "-i", str(flat), "-c", "copy", str(turned)], check=True)
    assert (vto.media_facts(turned)["width"], vto.media_facts(turned)["height"]) == (360, 640)
    tone = tmp_path / "tone.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", str(tone)], check=True)
    assert vto.media_facts(tone) == {"seconds": 2.0, "width": None, "height": None, "fps": None, "audio": True}
    (tmp_path / "notes.mp4").write_text("no video")
    with pytest.raises(vto.VideoOverlayError):
        vto.media_facts(tmp_path / "notes.mp4")
