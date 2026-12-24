"""The face worker's pure parts and its runner's refusals. No face model runs here: detection is a
callable handed in, so these check coordinates, streaming and choice of face, not detection itself."""
import shutil
import subprocess
import sys

import numpy as np
import pytest

from backend.services import comfyui_update_service, lip_sync_score as score, lip_sync_worker as worker

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg writes the test clip")


def test_a_job_without_a_kind_is_the_score_job():
    assert worker.job_kind({"clip": "a.mp4"}) == "score"
    assert worker.job_kind({"job": "track"}) == "track"
    assert worker.job_kind({"job": "reface"}) == "reface"
    with pytest.raises(ValueError):
        worker.job_kind({"job": "paint"})


def test_two_faces_the_track_stays_on_the_first_face():
    singer, passerby = [100, 100, 200, 220], [400, 120, 470, 200]
    assert worker.pick_face([passerby, singer], None) == 1
    nearer_passerby = [398, 118, 520, 260]  # now the wider box
    assert worker.pick_face([nearer_passerby, [102, 101, 202, 221]], singer) == 1


def test_rows_are_in_source_coordinates_and_a_frame_without_a_face_is_null():
    seen = []

    def detect(image):
        seen.append(image.shape)
        if len(seen) == 2:
            return []
        return [{"box": [250.0, 250.0, 290.0, 300.0], "kps": [[260.0, 260.0]] * 5,
                 "marks": [[270.0, 280.0]] * 106, "det": 0.9}]

    rows = list(worker.track_rows([np.zeros((48, 64, 3), np.uint8)] * 3, detect, pad=240))
    assert seen[0] == (48 + 480, 64 + 480, 3)
    assert rows[1] is None
    assert rows[0]["box"] == [10.0, 10.0, 50.0, 60.0]
    assert rows[0]["marks"][0] == [30.0, 40.0] and rows[0]["kps"][0] == [20.0, 20.0] and rows[0]["faces"] == 1


@needs_ffmpeg
def test_stream_keeps_the_clips_own_size_and_rate(tmp_path):
    clip = tmp_path / "tall.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=480x832:rate=24:duration=0.5",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    width, height, fps, frames = worker.stream(str(clip))
    frames = list(frames)
    assert (width, height) == (480, 832) and abs(fps - 24.0) < 1e-6
    assert len(frames) == 12 and frames[0].shape == (832, 480, 3)


def test_without_the_face_pack_there_is_no_track_and_a_reason(monkeypatch, tmp_path):
    monkeypatch.setattr(score, "_model_root", lambda: None)
    assert score.track_faces("take.mp4", str(tmp_path / "track.json")) is None
    assert not (tmp_path / "track.json").exists()


@needs_ffmpeg
def test_a_worker_that_cannot_import_insightface_gives_none(monkeypatch, tmp_path):
    clip = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x48:rate=16:duration=0.25",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    broken = tmp_path / "worker.py"
    broken.write_text("import a_face_library_this_install_does_not_have\n")
    monkeypatch.setattr(score, "_model_root", lambda: str(tmp_path))
    monkeypatch.setattr(score, "_WORKER", broken)
    monkeypatch.setattr(comfyui_update_service, "comfyui_python", lambda *a, **k: sys.executable)
    assert score.track_faces(str(clip), str(tmp_path / "track.json")) is None
    assert not (tmp_path / "track.json").exists()
