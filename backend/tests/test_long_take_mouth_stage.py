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
from backend.services import music_video_lyrics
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
    # Smoothing after the join is another stage; it is off here so a finish is only joined and painted.
    take = long_shot.create(title="Walk", pictures=pictures, settings={"post_rife": False})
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

    def paint(key_png, mask_png, shape, out, seed, *, scene="", settings):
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
    lit = [i for i, weight in enumerate(lts._frames(str(folder / "mouth" / "alpha.mp4"))) if weight.max() > 0]
    assert mouth["painted"] == len(lit) > 0 and mouth["left"] == {"noface": 0, "edge": 0} and mouth["waits_on"] is None
    assert sum(c["painted"] for c in mouth["clips"]) == mouth["painted"] and all(c["painted"] for c in mouth["clips"])
    assert report["engine"]["painted"] == mouth["painted"] and report["engine"]["left"] == mouth["left"]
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
    assert p["finish"]["mouth"]["waits_on"] == "failure"


def test_off_and_a_finish_beside_a_render_skip_the_stage(sung):
    assert long_shot.finish_clips(sung["id"], gpu=False)["finish"]["mouth"]["reason"].startswith("Clips are still being made")
    p = long_shot.load(sung["id"])
    p["settings"]["mouth_pass"] = "off"
    long_shot.save(p)
    assert long_shot.finish_clips(sung["id"])["finish"]["mouth"]["reason"] == "The mouth pass is turned off for this take."
    assert sung["seen"]["phases"].count("mouth_faces") == 0


def test_a_stitch_made_beside_a_render_is_not_kept_in_place_of_the_mouth_pass(sung):
    waiting = long_shot.finish_clips(sung["id"], gpu=False)
    assert sung["seen"]["phases"].count("mouth_faces") == 0 and waiting["finish"]["mouth"]["waits_on"] == "render"
    assert long_shot.finish_clips(sung["id"], gpu=False)["raw_path"] == waiting["raw_path"]      # still beside the render
    after = long_shot.finish_clips(sung["id"])
    assert sung["seen"]["phases"].count("mouth_faces") == 1 and after["finish"]["mouth"]["ran"] is True
    assert after["raw_path"] != waiting["raw_path"]


def _faces_gone_under_the_shapes(sung, monkeypatch, clips=(0, 1)):
    """Open shapes on two frames of every twelve, straight after a lip closure, and no face on
    those frames or the two after them (where the shape fades out) in the clips named; the
    frames those are."""
    codes = ((["REST"] * 6 + ["MBP"] * 2 + ["AH"] * 2 + ["REST"] * 2) * 4)[:33]
    spans = [(0, 17), (17, 33)]
    gone = sorted({j for i, code in enumerate(codes) if code == "AH" for j in range(i, i + 3)
                   if 0 <= j < 33 and any(spans[c][0] <= j < spans[c][1] for c in clips)})

    def song_cues(pid, *, refresh=False, split=False, frames=None, fps=None):
        return {"schema": "mouth_cues/1", "fps": fps, "t0": 2.0, "t1": 2.0 + frames / fps, "frames_total": frames,
                "frames": codes[:frames], "open": [1.0] * frames, "narrow": [False] * frames, "cues": [],
                "words": {"source": "lyrics", "timing": "aligner", "phonemes": "letters", "low_score_words": []}}

    def track_faces(video, out_path, *, pad=0):
        if pad:
            got = fx.strip_track([fx.crop_face()] + [fx.crop_face(*GOOD.get(s, (0.0, 1.0))) for s in sung["seen"]["round"]])
            sung["seen"]["round"].clear()
        else:
            got = fx.track([(208, 110)] * long_shot._probe(video)["frames"], 60, 416, 240, box_h=81, missing=gone)
        Path(out_path).write_text(json.dumps(got))
        return got

    def reface(source, result, track_path, out_path, **kw):
        rows = json.loads(Path(track_path).read_text())["frames"]
        return {"schema": "face_reface/1", "frames": [None if r is None else {"marks": r["marks"], "id_cos": 0.99} for r in rows]}

    monkeypatch.setattr(long_shot, "song_cues", song_cues)
    monkeypatch.setattr(lip_sync_score, "track_faces", track_faces)
    monkeypatch.setattr(lip_sync_score, "reface", reface)
    return gone


def test_a_pass_that_painted_no_frame_did_not_run_and_keeps_the_earlier_video(sung, monkeypatch):
    gone = _faces_gone_under_the_shapes(sung, monkeypatch)
    _loosen(monkeypatch)                    # no line of the report could turn it down: only the count can
    p = long_shot.finish_clips(sung["id"], asked=True)
    mouth = p["finish"]["mouth"]
    assert mouth["ran"] is False and mouth["kept"] is False and mouth["painted"] == 0 and mouth["report"] is None
    left = mouth["left"]["noface"]          # the frames a shape was due on, all of them among the frames with no face
    assert 0 < left <= len(gone) and mouth["left"]["edge"] == 0 and "painted no frame" in mouth["reason"] and f"{left} showed no face" in mouth["reason"]
    assert [(c["choice"], c["painted"]) for c in mouth["clips"]] == [("sing", 0), ("sing", 0)]
    assert "_mouth" not in Path(p["final_path"]).name and p["finish"]["status"] == "done"
    # Settled by the take's own frames: asking again keeps the stitch and reads no face.
    again = long_shot.finish_clips(sung["id"], asked=True)
    assert again["raw_path"] == p["raw_path"] and mouth["waits_on"] is None and sung["seen"]["phases"].count("mouth_faces") == 1


def test_a_chosen_clip_whose_frames_were_all_left_says_so_on_its_row(sung, monkeypatch):
    gone = _faces_gone_under_the_shapes(sung, monkeypatch, clips=(1,))
    _loosen(monkeypatch)
    mouth = long_shot.finish_clips(sung["id"], asked=True)["finish"]["mouth"]
    first, second = mouth["clips"]
    assert mouth["ran"] and first["choice"] == second["choice"] == "sing"
    assert first["painted"] > 0 and first["left"] == {"noface": 0, "edge": 0}
    assert second["painted"] == 0 and 0 < second["left"]["noface"] <= len(gone)
    assert mouth["painted"] == first["painted"] and mouth["left"] == second["left"]


def test_a_face_too_small_to_paint_spends_no_vocal_split(sung, monkeypatch):
    def small(video, out_path, *, pad=0):
        got = fx.track([(208, 110)] * long_shot._probe(video)["frames"], 30, 416, 240, box_h=40)
        Path(out_path).write_text(json.dumps(got))
        return got

    monkeypatch.setattr(lip_sync_score, "track_faces", small)
    mouth = long_shot.finish_clips(sung["id"])["finish"]["mouth"]
    assert mouth["reason"] == "No clip of this take shows a face the mouth pass can paint." and sung["seen"]["split"] == 0
    assert [(c["choice"], c["by"]) for c in mouth["clips"]] == [("leave", "facts")] * 2 and mouth["waits_on"] is None


def test_a_face_reader_installed_later_is_used_by_the_next_finish(sung, monkeypatch):
    sentence = "The lip-sync check reads faces with the face pack, which is not installed. Install it from Manage Video Models."
    monkeypatch.setattr(lip_sync_score, "unavailable_reason", lambda: sentence)
    first = long_shot.finish_clips(sung["id"])
    assert first["finish"]["mouth"]["waits_on"] == "faces"
    # Still missing: the stitch is kept and nothing is made again.
    still = long_shot.finish_clips(sung["id"])
    assert still["raw_path"] == first["raw_path"] and still["finish"]["mouth"]["reason"] == sentence
    assert sung["seen"]["phases"].count("mouth_faces") == 1
    monkeypatch.setattr(lip_sync_score, "unavailable_reason", lambda: None)
    after = long_shot.finish_clips(sung["id"])
    assert after["finish"]["mouth"]["ran"] is True and after["finish"]["mouth"]["waits_on"] is None
    assert after["raw_path"] != first["raw_path"] and sung["seen"]["phases"].count("mouth_faces") == 2


def test_a_painter_that_failed_is_tried_again_by_the_next_finish(sung, monkeypatch):
    real = long_shot.paint_mouth_shape

    def broken(*a, **k):
        raise RuntimeError("ComfyUI not reachable")

    monkeypatch.setattr(long_shot, "paint_mouth_shape", broken)
    first = long_shot.finish_clips(sung["id"])["finish"]["mouth"]
    assert first["ran"] is False and first["waits_on"] == "failure"
    monkeypatch.setattr(long_shot, "paint_mouth_shape", real)
    after = long_shot.finish_clips(sung["id"])["finish"]["mouth"]
    assert after["ran"] is True and after["reason"] != first["reason"] and sung["seen"]["painted"] == 9


def test_a_stitch_an_older_pass_made_is_made_again(sung, monkeypatch):
    first = long_shot.finish_clips(sung["id"])
    assert first["finish"]["mouth"]["ran"] is True and first["finish"]["mouth"]["made_by"] == mp.PASS_VERSION
    assert long_shot.finish_clips(sung["id"])["raw_path"] == first["raw_path"]
    monkeypatch.setattr(mp, "PASS_VERSION", mp.PASS_VERSION + 1)
    after = long_shot.finish_clips(sung["id"])
    assert after["raw_path"] != first["raw_path"] and after["finish"]["mouth"]["made_by"] == mp.PASS_VERSION


def test_without_the_painter_nothing_is_split_and_the_install_is_named_until_it_arrives(sung, monkeypatch):
    sentence = "The mouth pass paints its shapes with MOSS-Image, which is not installed. Install it under Models."
    monkeypatch.setattr(long_shot, "mouth_painter_problem", lambda: sentence)
    first = long_shot.finish_clips(sung["id"])
    mouth = first["finish"]["mouth"]
    assert mouth["ran"] is False and mouth["reason"] == sentence and mouth["waits_on"] == "painter"
    assert sung["seen"]["split"] == 0 and "mouth_words" not in sung["seen"]["phases"] and first["finish"]["status"] == "done"
    assert long_shot.finish_clips(sung["id"])["raw_path"] == first["raw_path"]
    monkeypatch.setattr(long_shot, "mouth_painter_problem", lambda: None)
    assert long_shot.finish_clips(sung["id"])["finish"]["mouth"]["ran"] is True and sung["seen"]["split"] == 1


def test_words_timed_loosely_are_read_afresh_once_the_aligner_is_installed(sung, monkeypatch):
    timed = long_shot.song_cues
    asked = []

    def song_cues(pid, *, refresh=False, **kw):
        asked.append(refresh)
        cues = timed(pid, refresh=refresh, **kw)       # the kept track says loose until it is made afresh
        return cues if refresh else {**cues, "words": {**cues["words"], "timing": "loose"}}

    monkeypatch.setattr(long_shot, "song_cues", song_cues)
    monkeypatch.setattr(music_video_lyrics, "aligner_unavailable_reason", lambda: "The aligner is not installed.")
    first = long_shot.finish_clips(sung["id"])
    mouth = first["finish"]["mouth"]
    assert mouth["ran"] is False and mouth["waits_on"] == "aligner" and "wav2vec2-large-english" in mouth["clips"][0]["reason"]
    assert long_shot.finish_clips(sung["id"])["raw_path"] == first["raw_path"] and asked == [False]
    monkeypatch.setattr(music_video_lyrics, "aligner_unavailable_reason", lambda: None)
    after = long_shot.finish_clips(sung["id"])["finish"]["mouth"]
    assert asked == [False, True] and after["ran"] is True and after["waits_on"] is None


def test_words_that_cannot_be_placed_wait_on_a_speech_model_only_when_none_is_installed(sung, monkeypatch):
    missing = "No speech model is installed, so the words cannot be placed on the song."
    monkeypatch.setattr(long_shot, "song_cues", lambda pid, **kw: {"cues": None, "reason": missing})
    monkeypatch.setattr(music_video_lyrics, "installed_model", lambda: None)
    first = long_shot.finish_clips(sung["id"])
    assert first["finish"]["mouth"]["reason"] == missing and first["finish"]["mouth"]["waits_on"] == "speech"
    assert long_shot.finish_clips(sung["id"])["raw_path"] == first["raw_path"]
    monkeypatch.setattr(music_video_lyrics, "installed_model", lambda: "small")
    monkeypatch.setattr(long_shot, "song_cues", lambda pid, **kw: {"cues": None, "reason": "Nothing is sung under this take."})
    silent = long_shot.finish_clips(sung["id"])
    assert silent["raw_path"] != first["raw_path"] and silent["finish"]["mouth"]["waits_on"] is None
    assert long_shot.finish_clips(sung["id"])["raw_path"] == silent["raw_path"]

    def refuses(pid, **kw):
        raise long_shot.LongShotError("The vocal could not be split.")

    monkeypatch.setattr(long_shot, "song_cues", refuses)
    stage = long_shot._mouth_stage(sung["id"], long_shot.load(sung["id"]), silent["raw_path"], silent["render"]["seam_frames"],
                                   long_shot.song_timeline(long_shot.load(sung["id"]))[:2])
    assert stage[0] == silent["raw_path"] and stage[1]["reason"] == "The vocal could not be split." and stage[1]["waits_on"] == "failure"


def test_a_finish_that_may_paint_goes_to_the_render_worker_and_one_beside_a_render_does_not(sung, monkeypatch):
    from backend import celery_app
    sent = []
    monkeypatch.setattr(celery_app.celery, "send_task", lambda name, **kw: sent.append((name, kw)))
    long_shot.start_finish(sung["id"])
    assert sent[0] == ("long_shot.finish", {"args": [sung["id"]], "kwargs": {"gpu": True, "asked": True},
                                            "queue": celery_app.RENDER_WORKER.queue})
    p = long_shot.load(sung["id"])
    p["settings"]["mouth_pass"] = "off"
    long_shot.save(p)
    long_shot.start_finish(sung["id"])
    assert "queue" not in sent[1][1] and sent[1][1]["kwargs"] == {"gpu": True, "asked": True}
    p = long_shot.load(sung["id"])
    p["settings"]["mouth_pass"] = "auto"
    p["status"] = "running"
    long_shot.save(p)
    long_shot.start_finish(sung["id"])
    assert "queue" not in sent[2][1] and sent[2][1]["kwargs"] == {"gpu": False, "asked": True}


def test_a_running_finish_beats_and_the_view_shows_its_phase_and_the_mouth_record(sung, monkeypatch):
    import time
    seen = []
    real = long_shot._mouth_stage

    def watched(pid, p, video, seams, line, **kw):
        with long_shot._locked(pid):
            now = long_shot.load(pid)
            now["finish"] = {**(now.get("finish") or {}), "status": "running"}
            long_shot.save(now)
        long_shot._set_phase(pid, "mouth_faces")
        time.sleep(0.3)
        seen.append(long_shot.finish_view(long_shot.load(pid)))
        return real(pid, p, video, seams, line, **kw)

    monkeypatch.setattr(long_shot, "HEARTBEAT_S", 0.05)
    monkeypatch.setattr(long_shot, "_mouth_stage", watched)
    _loosen(monkeypatch)
    done = long_shot.finish_view(long_shot.finish_clips(sung["id"], asked=True))
    assert seen[0]["phase"] == "mouth_faces" and seen[0]["beat_age_s"] < 5
    assert done["mouth"]["kept"] is True and "phase" not in done and "paths" not in done and "song" not in done


def test_a_beat_left_by_an_earlier_finish_is_not_shown_for_one_still_waiting_for_a_worker(sung, monkeypatch):
    _loosen(monkeypatch)
    long_shot.finish_clips(sung["id"], asked=True)
    monkeypatch.setattr("backend.celery_app.celery.send_task", lambda name, **kw: None)
    waiting = long_shot.finish_view(long_shot.start_finish(sung["id"]))
    assert waiting["status"] == "running" and "phase" not in waiting and "beat_age_s" not in waiting


def test_a_finish_inside_a_clip_run_leaves_the_runs_phase_alone(sung, monkeypatch):
    _loosen(monkeypatch)
    long_shot._set_phase(sung["id"], "stitching")
    try:
        long_shot.finish_clips(sung["id"])
        assert sung["id"] in long_shot._phases
    finally:
        long_shot._phases.pop(sung["id"], None)
    long_shot.finish_clips(sung["id"])
    assert sung["id"] not in long_shot._phases


def test_the_chat_tool_says_what_the_mouth_pass_did(sung, monkeypatch):
    _loosen(monkeypatch, seam_step_mean=0.0)
    long_shot.finish_clips(sung["id"], asked=True)
    from backend.tools import long_take_tools
    text = long_take_tools.describe(long_take_tools.LongTakeStepTool(), long_shot.load(sung["id"]))
    assert "Mouth pass: not kept:" in text and "Clip 1: sing" in text and "mouth_report.json" in text


def test_the_paint_command_runs_the_stage_on_a_finished_take_and_leaves_the_take_alone(sung, monkeypatch, capsys):
    p = long_shot.load(sung["id"])
    p["settings"]["mouth_pass"] = "off"
    long_shot.save(p)
    before = long_shot.finish_clips(sung["id"])
    saved = (long_shot.project_dir(sung["id"]) / "project.json").read_text()
    _loosen(monkeypatch)
    code = lts.main(["mouth", "--take", sung["id"], "--paint", "--setting", "on", "--seed", "7"])
    printed = json.loads(capsys.readouterr().out)
    assert code == 0 and printed["mouth"]["kept"] is True and set(printed["mouth"]["shapes"]["seeds"].values()) == {7}
    assert [c["by"] for c in printed["mouth"]["clips"]] == ["person", "person"]
    assert Path(printed["video"]).is_file() and Path(printed["video"]) != Path(before["final_path"])
    assert Path(printed["report"]).name == "mouth_report.json" and Path(printed["shapes_sheet"]).is_file()
    assert printed["clip"]["kept"] is True and all(Path(sheet).is_file() for sheet in printed["sheets"])
    assert (long_shot.project_dir(sung["id"]) / "project.json").read_text() == saved
    assert sung["id"] not in long_shot._phases


def test_the_paint_command_needs_a_take(capsys):
    assert lts.main(["mouth", "--paint", "--result", "a.mp4", "--source", "a.mp4", "--out", "x"]) == 2
    assert "--take" in capsys.readouterr().err


def test_the_paint_command_says_why_a_take_cannot_be_painted_from_here(sung, capsys):
    assert lts.main(["mouth", "--take", sung["id"], "--paint"]) == 2
    assert "no finished video" in capsys.readouterr().err
    p = long_shot.load(sung["id"])
    p["settings"].update(mouth_pass="off", post_rife=False)
    p["song"] = None
    long_shot.save(p)
    long_shot.finish_clips(sung["id"])
    assert lts.main(["mouth", "--take", sung["id"], "--paint"]) == 2
    assert "no song" in capsys.readouterr().err and sung["seen"]["painted"] == 0


def test_the_paint_command_starts_from_the_joined_video_of_a_take_already_painted(sung, monkeypatch, capsys):
    _loosen(monkeypatch)
    done = long_shot.finish_clips(sung["id"], asked=True)
    assert done["finish"]["mouth"]["kept"] is True
    saved = (long_shot.project_dir(sung["id"]) / "project.json").read_text()
    assert lts.main(["mouth", "--take", sung["id"], "--paint"]) == 0
    printed = json.loads(capsys.readouterr().out)
    # Painted from the join again, not on top of the paint; every shape came from the ones kept.
    assert printed["mouth"]["kept"] is True and sung["seen"]["painted"] == 9
    assert Path(printed["video"]).name == Path(done["final_path"]).name.replace("_song.mp4", ".mp4")
    assert (long_shot.project_dir(sung["id"]) / "project.json").read_text() == saved
