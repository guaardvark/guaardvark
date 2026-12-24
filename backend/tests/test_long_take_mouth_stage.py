"""The mouth stage inside Finish, on synthetic clips. Replaced: the face reader (a face model), the
vocal split and word timing behind song_cues (GPU and speech models) and the painter (an image model).
Real: the join, the facts and the rule, the shape set's checks and cache, the composite, the paste,
the encode, the report and the verdict."""
import contextlib
import json
import shutil
import subprocess
from pathlib import Path

import cv2
import pytest
from PIL import Image

from backend.services import gpu_resource_policy, lip_sync_score, long_shot, long_take_seams as lts, mouth_pass as mp
from backend.tests import mouth_fixtures as fx

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg writes the test clips")
GOOD = {"EH": (0.06, 1.0), "AH": (0.10, 1.0), "OH": (0.06, 0.85), "OO": (0.02, 0.8), "SH": (0.02, 0.9), "EE": (0.03, 1.08)}
LOOSE = {"seam_step_mean": 1e9, "seam_step_p95": 1e9, "id_closed_min": 0.0, "id_frame_min": 0.0, "detail_ratio": [0.0, 1e9],
         "boil_ratio": [0.0, 1e9], "pump_ratio_max": 1e9, "lip_chroma_gain_max": 1e9}


@pytest.fixture()
def sung(tmp_path, monkeypatch):
    root = tmp_path / "takes"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    from backend.services import video_model_registry
    monkeypatch.setattr(video_model_registry, "is_plan_installed", lambda model: True)
    pictures = []
    for i in range(3):
        Image.new("RGB", (64, 64), (30 * i, 90, 160)).save(tmp_path / f"p{i}.png")
        pictures.append(str(tmp_path / f"p{i}.png"))
    song = tmp_path / "song.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=20", str(song)], check=True)
    take = long_shot.create(title="Walk", pictures=pictures)
    long_shot.set_song(take["id"], str(song), 2.0, lyrics="count every stone we find")
    p = long_shot.load(take["id"])
    folder = long_shot.project_dir(p["id"]) / "segments"
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(2):
        path = fx.write(fx.walk(17, 416, 240, seed=5 + i), folder / f"c{i}.mp4")
        p["plan"]["segments"][i].update(path=path, made_from=long_shot.clip_inputs(p, i), status="done")
    long_shot.save(p)
    seen = {"split": 0, "painted": 0, "round": [], "phases": []}

    def track_faces(video, out_path, *, pad=0):
        if pad:        # the strip: the key crop, then the shapes painted since the last reading
            got = fx.strip_track([fx.crop_face()] + [fx.crop_face(*GOOD.get(s, (0.0, 1.0))) for s in seen["round"]])
            seen["round"].clear()
        else:
            got = fx.track([(208, 110)] * long_shot._probe(video)["frames"], 60, 416, 240, box_h=81)
        Path(out_path).write_text(json.dumps(got))
        return got

    def reface(source, result, track_path, out_path, **kw):
        rows = json.loads(Path(track_path).read_text())["frames"]
        return {"schema": "face_reface/1", "frames": [{"marks": r["marks"], "id_cos": 0.99} for r in rows]}

    def song_cues(pid, *, refresh=False, split=False, frames=None, fps=None):
        seen["split"] += int(split)
        codes = (["REST"] * 2 + ["MBP"] * 2 + ["AH"] * 5 + ["REST"] * 2) * 4
        return {"schema": "mouth_cues/1", "fps": fps, "t0": 2.0, "t1": 2.0 + frames / fps, "frames_total": frames,
                "frames": codes[:frames], "open": [1.0] * frames, "narrow": [False] * frames, "cues": [],
                "words": {"source": "lyrics", "timing": "aligner", "phonemes": "letters", "low_score_words": []}}

    def paint(key_png, mask_png, shape, out, seed, *, scene, settings):
        seen["painted"] += 1
        seen["round"].append(shape)
        picture = cv2.imread(key_png)
        if GOOD.get(shape, (0.0,))[0] >= 0.05:      # a dark open mouth on the mask's spot, at the painting size,
            tall = int(500 * GOOD[shape][0])        # with a row of teeth: all dark, it is the hole the check refuses
            cv2.ellipse(picture, (480, 636), (80, tall), 0, 0, 360, (15, 15, 25), -1)
            cv2.ellipse(picture, (480, 636 - tall // 2), (60, tall // 3), 0, 0, 360, (215, 220, 225), -1)
        cv2.imwrite(out, picture)
        return out

    monkeypatch.setattr(lip_sync_score, "track_faces", track_faces)
    monkeypatch.setattr(lip_sync_score, "reface", reface)
    monkeypatch.setattr(lip_sync_score, "unavailable_reason", lambda: None)
    monkeypatch.setattr(long_shot, "song_cues", song_cues)
    monkeypatch.setattr(long_shot, "paint_mouth_shape", paint)
    monkeypatch.setattr(long_shot, "mouth_painter_problem", lambda: None)
    monkeypatch.setattr(gpu_resource_policy, "gpu_session_when_free", lambda *a, **k: contextlib.nullcontext(True))
    real_phase = long_shot._set_phase
    monkeypatch.setattr(long_shot, "_set_phase", lambda pid, phase: seen["phases"].append(phase) or real_phase(pid, phase))
    return {"id": take["id"], "seen": seen}


def _loosen(monkeypatch, **lines):
    for key, value in {**LOOSE, **lines}.items():
        monkeypatch.setitem(lts.MOUTH_THRESHOLDS, key, value)


def test_a_pass_that_holds_its_lines_becomes_the_take_with_its_report_beside_it(sung, monkeypatch):
    _loosen(monkeypatch)
    p = long_shot.finish_clips(sung["id"], asked=True)
    mouth, folder = p["finish"]["mouth"], long_shot.project_dir(sung["id"])
    assert p["finish"]["status"] == "done" and mouth["ran"] and mouth["kept"] and mouth["outside_change_max"] == 0
    assert [(c["clip"], c["choice"], c["by"]) for c in mouth["clips"]] == [(1, "sing", "rule"), (2, "sing", "rule")]
    assert mouth["shapes"]["passed"] == 9 == mouth["shapes"]["of"] and mouth["shapes"]["left_out"] == {} and (folder / mouth["report"]).is_file() and (folder / mouth["sheets"][0]).is_file()
    report = json.loads((folder / mouth["report"]).read_text())
    assert report["pass"] == "paint" and report["clip"]["kept"] is True and report["clip"]["rounds"] == 1
    assert report["clip"]["shape_checks"]["closure_hit"] == 1.0 and report["engine"]["paint"] == long_shot.MOUTH_PAINTER
    assert "_mouth" in Path(p["final_path"]).name and long_shot._probe(p["final_path"])["frames"] == 33
    assert sung["seen"]["phases"].index("mouth_faces") < sung["seen"]["phases"].index("mouth_check")
    again = long_shot.finish_clips(sung["id"], asked=True)
    assert again["final_path"] == p["final_path"] and again["finish"]["mouth"]["kept"] and sung["seen"]["painted"] == 9


def test_a_pass_that_fails_a_hard_line_keeps_the_earlier_video(sung, monkeypatch):
    _loosen(monkeypatch, seam_step_mean=0.0)
    p = long_shot.finish_clips(sung["id"], asked=True)
    mouth = p["finish"]["mouth"]
    assert mouth["ran"] is True and mouth["kept"] is False and "seam" in mouth["verdict"] and "seam" in mouth["reason"]
    assert "_mouth" not in Path(p["final_path"]).name and p["finish"]["status"] == "done"
    report = json.loads((long_shot.project_dir(sung["id"]) / mouth["report"]).read_text())
    assert report["clip"]["kept"] is False


def test_without_a_face_reader_the_take_finishes_as_before_and_says_why(sung, monkeypatch):
    sentence = "The lip-sync check reads faces with the face pack, which is not installed. Install it from Manage Video Models."
    monkeypatch.setattr(lip_sync_score, "unavailable_reason", lambda: sentence)
    p = long_shot.finish_clips(sung["id"])
    assert p["finish"]["mouth"] == {**p["finish"]["mouth"], "ran": False, "kept": False, "reason": sentence}
    assert p["finish"]["status"] == "done" and sung["seen"]["split"] == 0 and sung["seen"]["painted"] == 0
    assert long_shot._probe(p["final_path"])["frames"] == 33


def test_a_take_with_no_face_spends_no_vocal_split(sung, monkeypatch):
    def nobody(video, out_path, *, pad=0):
        got = fx.track([(208, 110)] * 33, 60, 416, 240, box_h=81, missing=range(33))
        Path(out_path).write_text(json.dumps(got))
        return got

    monkeypatch.setattr(lip_sync_score, "track_faces", nobody)
    mouth = long_shot.finish_clips(sung["id"])["finish"]["mouth"]
    assert mouth["ran"] is False and "No face" in mouth["reason"] and sung["seen"]["split"] == 0


def test_a_painter_that_fails_never_costs_the_join(sung, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("ComfyUI not reachable")

    monkeypatch.setattr(long_shot, "paint_mouth_shape", broken)
    p = long_shot.finish_clips(sung["id"])
    assert p["finish"]["status"] == "done" and Path(p["final_path"]).is_file()
    assert p["finish"]["mouth"]["kept"] is False and "ComfyUI not reachable" in p["finish"]["mouth"]["reason"]


def test_off_and_a_finish_beside_a_render_skip_the_stage(sung):
    assert long_shot.finish_clips(sung["id"], gpu=False)["finish"]["mouth"]["reason"].startswith("Clips are still being made")
    p = long_shot.load(sung["id"])
    p["settings"]["mouth_pass"] = "off"
    long_shot.save(p)
    assert long_shot.finish_clips(sung["id"])["finish"]["mouth"]["reason"] == "The mouth pass is turned off for this take."
    assert sung["seen"]["phases"].count("mouth_faces") == 0


def test_a_stitch_made_beside_a_render_is_not_kept_in_place_of_the_mouth_pass(sung):
    waiting = long_shot.finish_clips(sung["id"], gpu=False)
    assert sung["seen"]["phases"].count("mouth_faces") == 0
    after = long_shot.finish_clips(sung["id"])
    assert sung["seen"]["phases"].count("mouth_faces") == 1 and after["finish"]["mouth"]["ran"] is True
    assert after["raw_path"] != waiting["raw_path"]
