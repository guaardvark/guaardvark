"""A bridge records whether it evens out tone, and is off unless asked."""

import shutil
import subprocess

import pytest

from backend.services import clip_bridge

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed to write the clips")


@pytest.fixture()
def clips(tmp_path, monkeypatch):
    monkeypatch.setattr(clip_bridge, "root_dir", lambda: tmp_path / "bridges")
    (tmp_path / "bridges").mkdir()
    made = []
    for name in ("a", "b"):
        path = tmp_path / f"{name}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x176:rate=16",
                        "-frames:v", "48", "-pix_fmt", "yuv420p", str(path)], check=True)
        made.append(str(path))
    return made


def test_a_bridge_evens_tone_only_when_asked(clips):
    plain = clip_bridge.create(*clips, size="quick")
    assert plain["tone_sigma"] == 0.0
    even = clip_bridge.create(*clips, size="quick", even_tone=True)
    assert even["tone_sigma"] == clip_bridge.EVEN_TONE_SIGMA > 0
    assert clip_bridge.load(even["id"])["tone_sigma"] == clip_bridge.EVEN_TONE_SIGMA
