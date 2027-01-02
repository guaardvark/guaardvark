"""cane/arrange.py: footage and a style as a checked cut in plain sentences.

The footage is small test-pattern video made here with ffmpeg, and the Long Take records are
written in the shapes found in real takes: a clip-by-clip take with a song, a single-pass take
with no `finish`, a preview, an unfinished take, one changed after it was finished, and records
with keys of the wrong type.
"""
import dataclasses
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cane import arrange as A
from cane import bin as B
from cane import config

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg not installed")
PLAN_KEYS = {"ok", "edit", "summary", "cuts", "left_out", "problems", "frame", "seconds", "source", "roots"}


def video(path: Path, frames: int, *, fps: int = 16, size: str = "160x90", sound: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r={fps}"]
    if sound:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-shortest"]
    subprocess.run(cmd + ["-frames:v", str(frames), "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def tone(path: Path, seconds: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=22050",
                    "-t", str(seconds), str(path)], check=True)
    return path


def anywhere(tmp_path: Path) -> config.Config:
    """A config for a caller on this machine: footage is read where it is."""
    return dataclasses.replace(config.load({}), media_roots=(), out_dir=tmp_path / "jobs")


def fenced(tmp_path: Path, *roots: Path) -> config.Config:
    return dataclasses.replace(config.load({}), media_roots=tuple(r.resolve() for r in roots), out_dir=tmp_path / "jobs")


def write_take(folder: Path, **record) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / A.RECORD_NAME).write_text(json.dumps({"id": folder.name, **record}), encoding="utf-8")
    return folder / A.RECORD_NAME


@pytest.fixture
def song_take(tmp_path):
    """A clip-by-clip take as Long Take leaves it: three clips joined without losing a frame,
    a silent join, a finished file with the song in it, and the song as a top-level key."""
    folder = tmp_path / "takes" / "ls_songtake0001"
    clips = [video(folder / "segments" / f"clip_{i}.mp4", n) for i, n in enumerate((20, 28, 16))]
    raw = video(folder / "long_take_1.mp4", 64)
    final = video(folder / "long_take_1_song.mp4", 64, sound=True)
    song = tone(folder / "song" / "song.wav", 8.0)
    record = write_take(folder, title="Harbor walk, verse one", status="done", final_stale=False,
                        raw_path=str(raw), final_path=str(final), layout={"fps": 16},
                        finish={"status": "done", "clips": 3, "of": 3, "paths": [str(c) for c in clips]},
                        render={"engine": "clips", "interpolated": False, "seam_frames": [20, 48]},
                        song={"path": str(song), "name": "verse.wav", "duration_s": 8.0, "offset_s": 1.5})
    return record


def build(source, tmp_path, style="walkthrough", options=None, cfg=None):
    return A.build(source, style, options, out_dir=tmp_path / "out", cfg=cfg or anywhere(tmp_path))


def reasons(plan):
    return " ".join(p["say"] for p in plan["problems"])


# --------------------------------------------------------------------------- joins from clip files

@pytest.mark.parametrize("counts, total, seams", [
    ([212, 288, 220], 720, [212, 500]),        # no clip lost a frame
    ([81, 81, 81], 241, [81, 161]),            # every later clip lost its first frame
    ([64], 64, []),
    ([112, 105, 104], 320, None),              # one of two joins lost a frame: which one is not in the counts
    ([81, 81], 200, None),
    ([81, 81], 100, None),
    ([], 10, None),
])
def test_joins_are_placed_from_clip_frame_counts_only_when_they_add_up(counts, total, seams):
    assert A.seams_from_clips(counts, total) == seams


# --------------------------------------------------------------------------- reading a record

@needs_ffmpeg
def test_a_finished_take_is_one_shot_per_clip_over_its_song(song_take, tmp_path):
    plan = build({"kind": "long_take", "id": "ls_songtake0001", "record": str(song_take)}, tmp_path)
    assert plan["ok"] and set(plan) >= PLAN_KEYS
    edit = plan["edit"]
    raw = str(song_take.parent / "long_take_1.mp4")
    assert [s["src"] for s in edit["shots"]] == [raw] * 3            # the silent join, never the _song file
    assert [(c["at_s"], c["dur_s"], c["from_s"]) for c in plan["cuts"]] == [(0.0, 1.25, 0.0), (1.25, 1.75, 1.25), (3.0, 1.0, 3.0)]
    assert plan["seconds"] == 4.0
    assert edit["audio"]["bed"] == {"path": str(song_take.parent / "song" / "song.wav"), "from": 1.5}
    assert plan["frame"] == {"w": 160, "h": 90, "fps": 16, "export": {"like": "episode-1080p30", "w": 160, "h": 90, "fps": 16}}
    assert plan["summary"][:3] == ["3 cuts over 4.0 seconds, each on a join of the take.",
                                   "The video is 160 x 90 at 16 frames a second, the footage's own size and rate.",
                                   "The song verse.wav plays under it from 0:02."]
    assert plan["source"]["title"] == "Harbor walk, verse one" and plan["source"]["files"] == [raw]
    assert set(plan["roots"]) == {str(song_take.parent), str(song_take.parent / "song")}
    assert json.loads((tmp_path / "out" / "edit.json").read_text()) == edit
    assert json.loads((tmp_path / "out" / "plan.json").read_text())["cuts"] == plan["cuts"]


@needs_ffmpeg
def test_size_and_rate_come_from_the_footage_not_the_record(song_take, tmp_path):
    d = json.loads(song_take.read_text())
    d["layout"] = {"fps": 24, "width": 1280, "height": 736}
    d["settings"] = {"width": 1280, "height": 736}
    song_take.write_text(json.dumps(d))
    plan = build({"kind": "long_take", "id": "x", "record": str(song_take)}, tmp_path)
    assert (plan["frame"]["w"], plan["frame"]["h"], plan["frame"]["fps"]) == (160, 90, 16)


@needs_ffmpeg
def test_a_single_pass_take_has_no_finish_and_counts_joins_in_its_own_frames(tmp_path):
    """Single-pass takes carry no `finish`, no song, and a join already interpolated to 32 fps
    whose seam frames count those interpolated frames."""
    folder = tmp_path / "takes" / "ls_singlepass001"
    raw = video(folder / "take_1.mp4", 65, fps=32)
    final = video(folder / "take_1_tone.mp4", 65, fps=32)
    record = write_take(folder, title="Pier push-in", status="done", final_stale=False, raw_path=str(raw),
                        final_path=str(final), layout={"fps": 16}, finish=None, song=None,
                        render={"engine": "single_pass", "interpolated": True, "seam_frames": [32]})
    plan = build({"kind": "long_take", "id": folder.name, "record": str(record)}, tmp_path)
    assert plan["ok"], plan["problems"]
    assert plan["frame"]["fps"] == 32
    assert [(c["at_s"], c["from_s"]) for c in plan["cuts"]] == [(0.0, 0.0), (1.0, 1.0)]
    assert plan["seconds"] == pytest.approx(65 / 32, abs=1e-4)
    assert "audio" not in plan["edit"]
    assert "The take has no song and no sound, so the video is silent." in plan["summary"]


@needs_ffmpeg
def test_a_take_without_a_song_uses_the_sound_of_its_finished_video(song_take, tmp_path):
    d = json.loads(song_take.read_text())
    del d["song"]
    song_take.write_text(json.dumps(d))
    plan = build({"kind": "long_take", "id": "x", "record": str(song_take)}, tmp_path)
    assert plan["edit"]["audio"]["bed"] == {"path": str(song_take.parent / "long_take_1_song.mp4")}
    assert plan["edit"]["shots"][0]["src"].endswith("long_take_1.mp4")
    assert "The take has no song, so the sound of its finished video is used." in plan["summary"]


@needs_ffmpeg
@pytest.mark.parametrize("change, sentence", [
    ({"path": "/srv/gone/verse.wav"}, "The song file of 'Harbor walk, verse one' is missing, so the sound of its finished video is used instead."),
    ({"offset_s": 500}, "starts its song at 8:20, past the song's end, so the sound of its finished video is used instead."),
    ({"path": "words"}, "cannot be read as sound, so the sound of its finished video is used instead."),
])
def test_a_song_the_cut_cannot_play_falls_back_to_the_finished_video_and_says_so(song_take, tmp_path, change, sentence):
    """The plan must not say a song plays when the render would have none: the file is gone, it
    is not sound, or the record starts it past its own end."""
    d = json.loads(song_take.read_text())
    if change.get("path") == "words":
        (song_take.parent / "song" / "words.wav").write_text("these are not samples")
        change = {"path": str(song_take.parent / "song" / "words.wav")}
    d["song"].update(change)
    song_take.write_text(json.dumps(d))
    plan = build({"kind": "long_take", "id": "x", "record": str(song_take)}, tmp_path)
    assert plan["ok"] and plan["edit"]["audio"]["bed"] == {"path": str(song_take.parent / "long_take_1_song.mp4")}
    assert sentence in reasons(plan) and [p["severity"] for p in plan["problems"]] == ["warning"]
    assert not any("plays under it" in s or "has no song" in s for s in plan["summary"])
    # With no sound in the finished video either, the plan says the video is silent.
    d["final_path"] = d["raw_path"]
    song_take.write_text(json.dumps(d))
    plan = build({"kind": "long_take", "id": "x", "record": str(song_take)}, tmp_path)
    assert plan["ok"] and "audio" not in plan["edit"]
    assert "and its finished video has no sound, so the video is silent." in reasons(plan)


@needs_ffmpeg
def test_an_absent_offset_starts_the_song_at_zero_and_an_old_record_keeps_it_under_the_plan(song_take, tmp_path):
    d = json.loads(song_take.read_text())
    song = d.pop("song")
    del song["offset_s"]
    d["plan"] = {"song": song}
    song_take.write_text(json.dumps(d))
    plan = build({"kind": "long_take", "id": "x", "record": str(song_take)}, tmp_path)
    assert plan["edit"]["audio"]["bed"] == {"path": str(song_take.parent / "song" / "song.wav")}


@needs_ffmpeg
def test_joins_come_from_the_clip_files_when_the_record_has_none(song_take, tmp_path):
    d = json.loads(song_take.read_text())
    for render in ({}, {"seam_frames": "20,48"}, {"seam_frames": [20, 48.5]}, {"seam_frames": [48, 20]},
                   {"seam_frames": [20, 640]}, None):
        d["render"] = render
        song_take.write_text(json.dumps(d))
        plan = build({"kind": "long_take", "id": "x", "record": str(song_take)}, tmp_path)
        assert plan["ok"] and [c["at_s"] for c in plan["cuts"]] == [0.0, 1.25, 3.0], render
        assert plan["edit"]["provenance"]["seams_from"] == "clips"


@needs_ffmpeg
def test_a_take_whose_joins_cannot_be_read_plays_whole_and_says_so(song_take, tmp_path):
    d = json.loads(song_take.read_text())
    d["render"] = {}
    d["finish"] = "done"                       # seen on disk: a string where the object belongs
    song_take.write_text(json.dumps(d))
    plan = build({"kind": "long_take", "id": "x", "record": str(song_take)}, tmp_path)
    assert plan["ok"] and len(plan["cuts"]) == 1 and plan["seconds"] == 4.0
    assert plan["summary"][0] == "1 cut over 4.0 seconds: the take plays whole."
    assert [p["severity"] for p in plan["problems"]] == ["warning"]
    assert "could not be read, so the take plays whole" in reasons(plan)


@needs_ffmpeg
def test_recorded_joins_are_not_used_on_a_video_doubled_after_the_join(song_take, tmp_path):
    """With the silent join gone, the finished video is the picture; when it was interpolated
    after the joins were recorded, their frame numbers no longer fit it."""
    d = json.loads(song_take.read_text())
    doubled = video(song_take.parent / "long_take_1_rife2x_song.mp4", 128, fps=32, sound=True)
    d.update(raw_path=None, final_path=str(doubled))
    d["render"] = {"engine": "clips", "interpolated": True, "seam_frames": [20, 48]}
    song_take.write_text(json.dumps(d))
    plan = build({"kind": "long_take", "id": "x", "record": str(song_take)}, tmp_path)
    assert plan["ok"] and len(plan["cuts"]) == 1 and plan["frame"]["fps"] == 32
    assert plan["edit"]["provenance"]["seams_from"] == "none"


@needs_ffmpeg
@pytest.mark.parametrize("change, sentence", [
    ({"title": "Preview · 13.7–17.7 s · Harbor walk"}, "is a short preview, not a finished take"),
    ({"status": "stopped"}, "is not finished. Finish it in Long Take"),
    ({"status": "keyframes_ready"}, "is not finished. Finish it in Long Take"),
    ({"final_stale": True}, "was changed after its video was made"),
    ({"finish": {"status": "done", "clips": 2, "of": 6}}, "only 2 of its 6 clips are in its video"),
    ({"finish": {"status": "failed"}}, "is not finished"),
    ({"raw_path": None, "final_path": None, "status": "planned"}, "has no finished video yet"),
    ({"raw_path": 7, "final_path": ["x"]}, "has no finished video yet"),
])
def test_a_take_that_is_not_finished_work_is_refused_with_a_sentence(song_take, tmp_path, change, sentence):
    d = json.loads(song_take.read_text())
    d.update(change)
    song_take.write_text(json.dumps(d))
    plan = build({"kind": "long_take", "id": "x", "record": str(song_take)}, tmp_path)
    assert not plan["ok"] and plan["edit"] is None and plan["cuts"] == []
    assert sentence in reasons(plan) and plan["summary"] == [p["say"] for p in plan["problems"]]
    assert not (tmp_path / "out" / "edit.json").exists() and (tmp_path / "out" / "plan.json").is_file()


@needs_ffmpeg
def test_a_refused_run_does_not_leave_an_earlier_cut_in_the_folder(song_take, tmp_path):
    source = {"kind": "long_take", "id": "x", "record": str(song_take)}
    assert build(source, tmp_path)["ok"] and (tmp_path / "out" / "edit.json").is_file()
    assert not build(source, tmp_path, options={"frame": "cinema-8k"})["ok"]
    assert not (tmp_path / "out" / "edit.json").exists()
    assert json.loads((tmp_path / "out" / "plan.json").read_text())["ok"] is False


@pytest.mark.parametrize("text", ["[1, 2]", "not json", '"a string"'])
def test_a_record_that_is_not_an_object_is_refused(tmp_path, text):
    folder = tmp_path / "takes" / "ls_broken000001"
    folder.mkdir(parents=True)
    (folder / A.RECORD_NAME).write_text(text)
    plan = build({"kind": "long_take", "id": folder.name, "record": str(folder / A.RECORD_NAME)}, tmp_path)
    assert not plan["ok"] and "Long Take 'ls_broken000001'" in reasons(plan)


def test_a_take_that_does_not_exist_is_refused(tmp_path):
    (tmp_path / "takes").mkdir()
    plan = build({"kind": "long_take", "id": "ls_nothere", "folder": str(tmp_path / "takes")}, tmp_path)
    assert not plan["ok"] and "There is no Long Take 'ls_nothere'" in reasons(plan)
    plan = build({"kind": "long_take", "id": "../../etc"}, tmp_path)
    assert not plan["ok"] and plan["problems"][0]["where"] == "source/id"


@needs_ffmpeg
def test_a_take_copied_from_another_machine_is_read_from_its_own_folder(song_take, tmp_path):
    text = song_take.read_text().replace(str(song_take.parent.parent), "/srv/elsewhere/long_shots")
    song_take.write_text(text)
    plan = build({"kind": "long_take", "id": "x", "record": str(song_take)}, tmp_path)
    assert plan["ok"], plan["problems"]
    assert plan["edit"]["shots"][0]["src"] == str(song_take.parent / "long_take_1.mp4")
    assert plan["edit"]["audio"]["bed"]["path"] == str(song_take.parent / "song" / "song.wav")


@needs_ffmpeg
def test_latest_is_the_newest_finished_take_and_passes_over_previews(song_take, tmp_path):
    takes = song_take.parent.parent
    older = takes / "ls_older0000001"
    raw = video(older / "take.mp4", 16)
    write_take(older, title="Earlier walk", status="done", raw_path=str(raw), final_path=str(raw))
    os.utime(raw, (1_000_000_000, 1_000_000_000))
    preview = takes / "ls_preview000001"
    clip = video(preview / "take.mp4", 16)
    write_take(preview, title="Preview · 1.0–5.0 s · Harbor walk", status="done", raw_path=str(clip), final_path=str(clip))
    write_take(takes / "ls_planned000001", title="Not started", status="planned")
    plan = build({"kind": "long_take", "id": "latest", "folder": str(takes)}, tmp_path)
    assert plan["ok"] and plan["source"]["id"] == "ls_songtake0001"
    empty = tmp_path / "none"
    empty.mkdir()
    plan = build({"kind": "long_take", "id": "latest", "folder": str(empty)}, tmp_path)
    assert not plan["ok"] and "There is no finished Long Take yet" in reasons(plan)


def test_the_takes_folder_follows_the_environment(tmp_path):
    assert A.takes_dir({}) is None
    assert A.takes_dir({"CANE_LONG_TAKES": "/a/takes", "GUAARDVARK_ROOT": "/g"}) == Path("/a/takes")
    assert A.takes_dir({"GUAARDVARK_ROOT": "/g"}) == Path("/g/data/outputs/long_shots")
    assert A.takes_dir({"GUAARDVARK_ROOT": "/g", "GUAARDVARK_OUTPUT_DIR": "/big/outputs"}) == Path("/big/outputs/long_shots")


# --------------------------------------------------------------------------- files and folders

@pytest.fixture
def clips(tmp_path):
    """Three clips of 2, 5 and 0.5 seconds at 24 fps in a folder, one more in a subfolder."""
    folder = tmp_path / "footage"
    for name, frames in (("a-wide.mp4", 48), ("b-close.mp4", 120), ("c-insert.mp4", 12), ("old/d.mp4", 48)):
        video(folder / name, frames, fps=24)
    (folder / "notes.txt").write_text("not a clip")
    return folder


@needs_ffmpeg
def test_without_a_song_the_clips_play_whole_in_the_order_given(clips, tmp_path):
    files = [str(clips / n) for n in ("b-close.mp4", "a-wide.mp4")]
    plan = build({"kind": "files", "files": files}, tmp_path)
    assert plan["ok"], plan["problems"]
    assert [(c["file"], c["at_s"], c["dur_s"], c["pinned"]) for c in plan["cuts"]] == [("b-close.mp4", 0.0, 5.0, False), ("a-wide.mp4", 5.0, 2.0, False)]
    assert plan["frame"]["fps"] == 24 and plan["source"] == {"kind": "files", "title": "2 clips", "files": files}
    assert plan["summary"][0] == "2 clips play whole, in the order given, over 7.0 seconds."
    assert "audio" not in plan["edit"] and plan["roots"] == [str(clips)]


@needs_ffmpeg
def test_without_a_song_clips_keep_their_own_sound(tmp_path):
    loud = video(tmp_path / "footage" / "a-loud.mp4", 32, sound=True)
    mute = video(tmp_path / "footage" / "b-mute.mp4", 16)
    plan = build({"kind": "files", "files": [str(loud), str(mute)]}, tmp_path)
    assert plan["ok"], plan["problems"]
    assert "No song was given, so each clip plays with its own sound. 1 clip has no sound and is silent." in plan["summary"]
    bed = Path(plan["edit"]["audio"]["bed"]["path"])
    assert bed.parent == tmp_path / "out" and str(bed.parent) in plan["roots"]
    # The sound is exactly as long as the cut: 2 s of tone, then 1 s of silence.
    assert abs(B.probe_duration(bed) - 3.0) < 0.01
    quiet = subprocess.run(["ffmpeg", "-v", "info", "-ss", "2.1", "-i", str(bed), "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True).stderr
    assert "max_volume: -91" in quiet or "max_volume: -inf" in quiet


@needs_ffmpeg
def test_without_a_song_clips_with_no_sound_make_a_silent_video(clips, tmp_path):
    plan = build({"kind": "files", "files": [str(clips / "a-wide.mp4")]}, tmp_path)
    assert "No song was given and the clips have no sound, so the video is silent." in plan["summary"]


@needs_ffmpeg
def test_a_folder_gives_its_own_videos_by_name(clips, tmp_path):
    plan = build({"kind": "folder", "folder": str(clips)}, tmp_path)
    assert [c["file"] for c in plan["cuts"]] == ["a-wide.mp4", "b-close.mp4", "c-insert.mp4"]
    assert plan["source"]["title"] == "footage" and plan["edit"]["name"] == "footage"


@needs_ffmpeg
def test_with_a_song_the_cuts_are_the_bin_placement(clips, tmp_path):
    """The arranger adds nothing to the placement: the same takes, bars and seed through
    bin.place give the same cuts."""
    song = tone(tmp_path / "song.wav", 12.0)
    heard = {"bars": [0.5, 2.5, 4.5, 6.5, 8.5, 10.5], "duration": 12.0, "tempo": 120.0}
    options = {"frame": "episode-1080p30", "bars_per_cut": 1, "seed": 3, "pins": {"b-close.mp4": 4.5}, "beats": heard}
    plan = build({"kind": "folder", "folder": str(clips), "song": str(song)}, tmp_path, options=options)
    assert plan["ok"], plan["problems"]
    placed = B.place(heard["bars"], 12.0, B.scan_takes(clips), fps=30, bars_per_cut=1, pins={"b-close.mp4": 4.5}, seed=3)
    assert [(c["file"], round(c["at_s"] * 30)) for c in plan["cuts"]] == [(c.take.name, c.start) for c in placed.cuts]
    assert [c["pinned"] for c in plan["cuts"]] == [c.pinned for c in placed.cuts] and any(c["pinned"] for c in plan["cuts"])
    assert plan["edit"]["provenance"]["cuts"] == [{"at": round(c.start / 30, 4), "frame": c.start, "take": c.take.name,
                                                   "pinned": c.pinned} for c in placed.cuts]
    assert plan["left_out"] == [{"file": "c-insert.mp4", "why": "is shorter than one bar"}]
    assert "Left out: c-insert.mp4 is shorter than one bar." in plan["summary"]
    assert plan["summary"][0].startswith(f"{len(placed.cuts)} cuts over 0:12, on the song's bar lines, every bar, at 120 beats a minute.")
    assert "1 clip starts exactly where pinned." in plan["summary"]
    assert plan["edit"]["audio"]["bed"]["path"] == str(song) and plan["frame"]["export"] == "episode-1080p30"
    assert not (tmp_path / "out" / "beats.json").exists()       # the song was not listened to again


@needs_ffmpeg
def test_a_trimmed_clip_plays_only_the_part_picked(clips, tmp_path):
    files = [str(clips / n) for n in ("a-wide.mp4", "b-close.mp4")]
    whole = build({"kind": "files", "files": files}, tmp_path)["edit"]["shots"]
    plan = build({"kind": "files", "files": files, "ranges": [[0.5, 1.5], None]}, tmp_path)
    assert plan["ok"], plan["problems"]
    first, second = plan["edit"]["shots"]
    assert (first["from"], first["dur"]) == (0.5, 1.0) and "from" not in second and second["dur"] == whole[1]["dur"]
    assert "2 clips play, in the order given" in plan["summary"][0] and "1 clip is trimmed to the part picked." in plan["summary"]

    plan = build({"kind": "files", "files": files, "ranges": [[0.5, None], [0, 999]]}, tmp_path)   # to the end; past the end
    first, second = plan["edit"]["shots"]
    assert first["from"] == 0.5 and first["dur"] == round(whole[0]["dur"] - 0.5, 6) and "from" not in second

    song = tone(tmp_path / "song.wav", 12.0)
    heard = {"bars": [0.5, 2.5, 4.5, 6.5, 8.5, 10.5], "duration": 12.0, "tempo": 120.0}
    plan = build({"kind": "files", "files": files, "song": str(song), "ranges": [None, [0.5, None]]}, tmp_path,
                 options={"bars_per_cut": 1, "beats": heard})
    assert plan["ok"], plan["problems"]
    assert {s.get("from", 0.0) for s in plan["edit"]["shots"] if s["src"].endswith("b-close.mp4")} == {0.5}

    # The clips' own sound is cut to the same parts: it is as long as the picture.
    loud = [str(video(tmp_path / "loud" / n, 48, fps=24, sound=True)) for n in ("x.mp4", "y.mp4")]
    plan = build({"kind": "files", "files": loud, "ranges": [[0.5, 1.5], None]}, tmp_path)
    assert plan["ok"], plan["problems"]
    sound = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                            plan["edit"]["audio"]["bed"]["path"]], capture_output=True, text=True, check=True)
    assert abs(float(sound.stdout) - 3.0) < 0.01 and plan["seconds"] == 3.0

    for bad in ([[0.5, 1.5]], [[2, 1], None], [["a", 1], None], "all"):
        assert "trims of the clips could not be read" in reasons(build({"kind": "files", "files": files, "ranges": bad}, tmp_path))
    assert "starts after the clip ends" in reasons(build({"kind": "files", "files": files, "ranges": [[500, None], None]}, tmp_path))


@needs_ffmpeg
def test_the_sentences_use_the_names_the_caller_gives_its_files(clips, tmp_path):
    """A library stores a file under one name and shows another; the plan uses the shown one."""
    song = tone(tmp_path / "stored-7f3a.wav", 12.0)
    files = [str(clips / n) for n in ("a-wide.mp4", "b-close.mp4", "c-insert.mp4")]
    names = {files[2]: "Harbor clip 03.mp4", str(song): "Night drive.wav"}
    heard = {"bars": [0.5, 2.5, 4.5, 6.5, 8.5, 10.5], "duration": 12.0, "tempo": 120.0}
    plan = build({"kind": "files", "files": files, "song": str(song), "names": names}, tmp_path,
                 options={"bars_per_cut": 1, "beats": heard})
    assert plan["ok"], plan["problems"]
    assert plan["left_out"] == [{"file": "Harbor clip 03.mp4", "why": "is shorter than one bar"}]
    assert "The song Night drive.wav plays under it." in plan["summary"]
    assert "stored-7f3a" not in " ".join(plan["summary"])

    plan = build({"kind": "files", "files": files, "names": ["Harbor clip 03.mp4"]}, tmp_path)
    assert not plan["ok"] and "names of the clips could not be read" in reasons(plan)


@needs_ffmpeg
def test_problems_say_what_to_change(clips, tmp_path):
    song = tone(tmp_path / "song.wav", 12.0)
    heard = {"bars": [0.5, 2.5, 4.5, 6.5, 8.5, 10.5], "duration": 12.0}
    source = {"kind": "folder", "folder": str(clips), "song": str(song)}
    plan = build(source, tmp_path, options={"frame": "episode-1080p30", "beats": heard, "pins": {"gone.mp4": 1.0}})
    assert not plan["ok"]
    assert plan["problems"][0]["say"] == "A pin names footage that is not in the cut: gone.mp4. Remove the pin or add the clip."
    plan = build(source, tmp_path, options={"frame": "episode-1080p30", "beats": heard, "pins": {"b-close.mp4": 40}})
    assert "is outside the song. Move the pin inside the song." in reasons(plan)
    plan = build({"kind": "folder", "folder": str(clips)}, tmp_path, options={"pins": {"b-close.mp4": 2}})
    assert plan["ok"] and "so they were ignored. Add a song or remove the pins." in reasons(plan)
    plan = build({"kind": "files", "files": [str(clips / "a-wide.mp4")]}, tmp_path,
                 options={"overlays": [{"preset": "no-such-lettering", "text": "Hello", "at": 0.2, "until": 1.0}]})
    assert not plan["ok"] and "This style has no lettering 'no-such-lettering'. Pick one of: ff." in reasons(plan)


@needs_ffmpeg
@pytest.mark.parametrize("frame", ["source", "episode-1080p30"])
def test_a_clip_with_no_picture_is_refused_by_name_whatever_the_frame(clips, tmp_path, frame):
    """A sound file and a still image saved under a video's name both have something ffprobe can
    open; neither can be drawn, so neither may be planned as a cut."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=22050", "-t", "3",
                    "-c:a", "aac", str(clips / "d-sound-only.mp4")], check=True)
    plan = build({"kind": "folder", "folder": str(clips)}, tmp_path, options={"frame": frame})
    assert not plan["ok"] and plan["cuts"] == []
    assert reasons(plan) == "d-sound-only.mp4 cannot be read as a video. Take it out of the footage."
    (clips / "d-sound-only.mp4").unlink()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=1", "-frames:v", "1",
                    str(clips / "still.png")], check=True)
    (clips / "still.png").rename(clips / "e-still.mp4")
    plan = build({"kind": "folder", "folder": str(clips)}, tmp_path, options={"frame": frame})
    assert not plan["ok"] and reasons(plan) == "e-still.mp4 cannot be read as a video. Take it out of the footage."
    (clips / "e-still.mp4").write_bytes(b"")
    plan = build({"kind": "folder", "folder": str(clips)}, tmp_path, options={"frame": frame})
    assert not plan["ok"] and reasons(plan) == "e-still.mp4 cannot be read as a video. Take it out of the footage."


@needs_ffmpeg
def test_a_song_with_no_beat_is_the_thing_to_change_not_the_clips(clips, tmp_path):
    song = tone(tmp_path / "drone.wav", 12.0)
    source = {"kind": "folder", "folder": str(clips), "song": str(song)}
    for bars in ([], [0.07]):
        plan = build(source, tmp_path, options={"frame": "episode-1080p30", "beats": {"bars": bars, "duration": 12.0}})
        assert not plan["ok"] and plan["problems"][0]["where"] == "source/song"
        assert reasons(plan) == ("No steady beat could be heard in drone.wav, so there are no bar lines to cut on. "
                                 "Pick a song with a beat, or leave the song out to play the clips whole.")
    # Two bars are a beat: then clips shorter than a bar are what the sentence names.
    plan = build(source, tmp_path, options={"frame": "episode-1080p30", "beats": {"bars": [0.0, 10.0], "duration": 12.0}})
    assert "None of the clips is as long as one bar of the song." in reasons(plan)


@needs_ffmpeg
def test_a_song_that_is_not_sound_is_an_answer_under_a_python_that_hears_it_itself(clips, tmp_path):
    """Under a Python with librosa the analysis runs in this process, and what it raises on a
    file that is not sound is the sound library's own exception."""
    pytest.importorskip("librosa")
    song = tmp_path / "lyrics.wav"
    song.write_text("words, not samples")
    plan = build({"kind": "folder", "folder": str(clips), "song": str(song)}, tmp_path)
    assert not plan["ok"] and plan["problems"][0]["where"] == "source/song"
    assert reasons(plan) == "The beat of lyrics.wav could not be read. Check that it is a sound file, or pick another song."


@needs_ffmpeg
def test_a_frame_is_the_footage_or_one_of_the_styles(clips, tmp_path):
    source = {"kind": "files", "files": [str(clips / "a-wide.mp4")]}
    plan = build(source, tmp_path, options={"frame": "episode-1080p30"})
    assert plan["frame"] == {"w": 1920, "h": 1080, "fps": 30, "export": "episode-1080p30"}
    assert plan["edit"]["export"] == "episode-1080p30" and plan["edit"]["layout"] == [1920, 1080]
    assert "the style's 'episode-1080p30' frame." in plan["summary"][1]
    plan = build(source, tmp_path, options={"frame": "cinema-8k"})
    assert not plan["ok"] and 'Pick "source" or one of: episode-1080p30.' in reasons(plan)


@needs_ffmpeg
def test_an_odd_sized_clip_gets_an_even_frame(tmp_path):
    clip = video(tmp_path / "footage" / "odd.mp4", 24, fps=24, size="162x90")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-vf", "crop=161:89:0:0", "-c:v", "libx264",
                    "-pix_fmt", "yuv444p", str(tmp_path / "footage" / "odd161.mp4")], check=True)
    plan = build({"kind": "files", "files": [str(tmp_path / "footage" / "odd161.mp4")]}, tmp_path)
    assert plan["ok"], plan["problems"]
    assert (plan["frame"]["w"], plan["frame"]["h"]) == (160, 88)


# --------------------------------------------------------------------------- what is refused

@needs_ffmpeg
def test_footage_outside_the_media_folders_is_refused_unless_the_caller_is_on_this_machine(clips, song_take, tmp_path):
    inside = tmp_path / "library"
    shutil.copytree(clips, inside / "footage")
    cfg = fenced(tmp_path, inside)
    plan = build({"kind": "folder", "folder": str(inside / "footage")}, tmp_path, cfg=cfg)
    assert plan["ok"], plan["problems"]
    for source in ({"kind": "folder", "folder": str(clips)},
                   {"kind": "files", "files": [str(inside / "footage" / "a-wide.mp4"), str(clips / "a-wide.mp4")]},
                   {"kind": "folder", "folder": str(inside / "footage"), "song": str(song_take.parent / "song" / "song.wav")},
                   {"kind": "long_take", "id": "x", "record": str(song_take)},
                   {"kind": "long_take", "id": "latest", "folder": str(song_take.parent.parent)}):
        plan = build(source, tmp_path, cfg=cfg)
        assert not plan["ok"] and "is outside the folders footage may be read from" in reasons(plan), source
        assert plan["edit"] is None
    assert build({"kind": "folder", "folder": str(clips)}, tmp_path)["ok"]


@needs_ffmpeg
def test_a_record_inside_the_media_folders_cannot_point_footage_outside_them(song_take, tmp_path):
    outside = video(tmp_path / "private" / "home-movie.mp4", 64)
    d = json.loads(song_take.read_text())
    d.update(raw_path=str(outside), final_path=str(outside))
    song_take.write_text(json.dumps(d))
    plan = build({"kind": "long_take", "id": "x", "record": str(song_take)}, tmp_path,
                 cfg=fenced(tmp_path, song_take.parent.parent))
    assert not plan["ok"] and "home-movie.mp4 is outside the folders footage may be read from" in reasons(plan)


@pytest.mark.parametrize("source, where", [
    (None, "source"), ("ls_1", "source"), ({}, "source"), ({"kind": "music_video"}, "source"),
    ({"kind": "library", "ids": [1]}, "source"), ({"kind": "folder"}, "source/folder"),
    ({"kind": "files", "files": []}, "source/files"), ({"kind": "files", "files": [3]}, "source/files"),
    ({"kind": "long_take"}, "source/id"), ({"kind": "long_take", "id": 5}, "source/id"),
])
def test_a_source_that_cannot_be_used_is_an_answer_not_an_exception(tmp_path, source, where):
    plan = build(source, tmp_path)
    assert set(plan) >= PLAN_KEYS and not plan["ok"]
    assert plan["problems"][0]["where"] == where and plan["problems"][0]["severity"] == "error"
    assert plan["summary"] == [plan["problems"][0]["say"]] and plan["summary"][0].endswith(".")


@pytest.mark.parametrize("options, key", [
    ([], "options"), ({"frame": 3}, "frame"), ({"bars_per_cut": 0}, "bars_per_cut"), ({"bars_per_cut": True}, "bars_per_cut"),
    ({"bars_per_cut": 2.5}, "bars_per_cut"), ({"beats_per_bar": 1}, "beats_per_bar"), ({"seed": "7"}, "seed"),
    ({"pins": [1]}, "pins"), ({"pins": {"a.mp4": -1}}, "pins"), ({"pins": {"a.mp4": "soon"}}, "pins"),
    ({"overlays": {}}, "overlays"), ({"name": "../up"}, "name"), ({"beats": {"bars": "x"}}, "beats"),
])
def test_an_option_of_the_wrong_type_is_named(tmp_path, options, key):
    plan = build({"kind": "folder", "folder": str(tmp_path)}, tmp_path, options=options)
    assert not plan["ok"] and key in plan["problems"][0]["where"] and key in plan["problems"][0]["say"]


def test_an_unknown_style_lists_the_ones_there_are(tmp_path):
    for style in ("no-such-style", None, "../walkthrough", 4):
        plan = build({"kind": "folder", "folder": str(tmp_path)}, tmp_path, style=style)
        assert not plan["ok"] and plan["problems"][0]["where"] == "style"
        assert "walkthrough" in plan["problems"][0]["say"]


def test_an_empty_folder_is_refused(tmp_path):
    (tmp_path / "empty").mkdir()
    plan = build({"kind": "folder", "folder": str(tmp_path / "empty")}, tmp_path)
    assert not plan["ok"] and "has no video files directly in it" in reasons(plan)


@needs_ffmpeg
def test_progress_is_told_each_stage(clips, song_take, tmp_path):
    seen = []

    def run(source, options=None):
        seen.clear()
        return A.build(source, "walkthrough", options, out_dir=tmp_path / "out", cfg=anywhere(tmp_path),
                       progress=lambda stage, done, total: seen.append(stage))

    assert run({"kind": "long_take", "id": "x", "record": str(song_take)})["ok"]
    assert seen == ["reading the take", "checking"]
    song = tone(tmp_path / "song.wav", 12.0)
    heard = {"bars": [0.5, 2.5, 4.5, 6.5, 8.5, 10.5], "duration": 12.0}
    assert run({"kind": "folder", "folder": str(clips), "song": str(song)}, {"frame": "episode-1080p30", "beats": heard})["ok"]
    assert seen == ["reading footage", "placing cuts", "checking"]
    assert not run({"kind": "folder", "folder": str(tmp_path / "out")})["ok"]      # refused: it stops where it failed
    assert seen == ["reading footage"]


def test_checker_messages_become_sentences():
    assert A.say("two takes share a file name") == "Two clips share a file name, so a pin could not tell them apart. Rename one of them."
    assert A.say("starts at 9.0 s, after the video ends at 4.000 s") == \
        "Something is set to start at 9.0 seconds, after the video ends at 4.000. Move it earlier or take it out."
    assert A.say("something the table does not know") == "Something the table does not know."
    # The same checker message is a frame in one place and lettering in another, and a list reads as one.
    message = "'wide' is not one of the style's presets ['episode-1080p30', 'short-1080p30']"
    assert A.say(message, "edit:export") == "This style has no frame 'wide'. Pick one of: episode-1080p30, short-1080p30."
    assert A.say(message, "edit:overlays/2/preset").startswith("This style has no lettering 'wide'.")
    # A file name keeps its own letters, and a path is named by its file.
    assert A.say("notes.txt is not a video file (.mp4, .mov)") == \
        "notes.txt is not a video file. Take it out of the footage, or save it as one of: .mp4, .mov."
    assert A.say("/media/shoot/day-2.mp4 is not a folder") == "day-2.mp4 is not a folder. Pick the folder that holds the clips."
    assert A.say("ffprobe failed on /media/shoot/b.mp4: [mov] moov atom not found\n/media/shoot/b.mp4: Invalid data") == \
        "b.mp4 cannot be read as a video. Take it out of the footage."


# --------------------------------------------------------------------------- the command line

@needs_ffmpeg
def test_the_cut_tool_prints_the_plan_a_person_reads(song_take, tmp_path):
    tool = Path(__file__).resolve().parent.parent / "tools" / "cut.py"
    r = subprocess.run([sys.executable, str(tool), "--source", "long_take:ls_songtake0001", "--takes", str(song_take.parent.parent),
                        "--style", "walkthrough", "--check", "-o", str(tmp_path / "cut")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[0] == "3 cuts over 4.0 seconds, each on a join of the take."
    assert "3 cuts, 4.0000 s in all, 160x90 at 16 fps" in r.stdout
    assert json.loads((tmp_path / "cut" / "edit.json").read_text())["shots"][1]["from"] == 1.25
    r = subprocess.run([sys.executable, str(tool), "--source", f"long_take:{song_take}", "--style", "walkthrough",
                        "-o", str(tmp_path / "cut2")], capture_output=True, text=True)
    plan = json.loads(r.stdout.strip().splitlines()[-1])
    assert r.returncode == 0 and plan["ok"] and plan["edit"] == str(tmp_path / "cut2" / "edit.json")
    r = subprocess.run([sys.executable, str(tool), "--source", "folder:" + str(tmp_path / "nowhere"), "--check",
                        "-o", str(tmp_path / "cut3")], capture_output=True, text=True)
    assert r.returncode == 1 and "nowhere" in r.stdout


def _pack_python():
    """A Python that can render: this one when it has skia, else the pack's own."""
    try:
        import skia  # noqa: F401
        return sys.executable
    except ImportError:
        exe = os.environ.get("CANE_PACK_PYTHON") or str(Path(__file__).resolve().parent.parent / ".venv" / "bin" / "python")
        return exe if Path(exe).is_file() else None


@needs_ffmpeg
def test_a_rendered_take_keeps_every_join_on_its_frame(tmp_path):
    """Joins at frames 3 and 35 of a 32 fps take are 0.09375 s and 1.09375 s: a seek rounded to
    four decimals starts those pieces one frame late. Every frame of the render must be the
    take's own frame and none may be its neighbor."""
    if _pack_python() is None:
        pytest.skip("no Python with skia: the pack's .venv is not installed (or set CANE_PACK_PYTHON)")
    folder = tmp_path / "takes" / "ls_oddjoins0001"
    folder.mkdir(parents=True)
    raw = folder / "take_1.mp4"
    # Every frame is one flat gray, 37 levels from the frame before it, so a frame cannot pass for its neighbor.
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=160x90:r=32",
                    "-vf", "geq=lum='40+mod(N*37,160)':cb=128:cr=128", "-frames:v", "65", "-pix_fmt", "yuv420p", str(raw)],
                   check=True)
    record = write_take(folder, title="Odd joins", status="done", raw_path=str(raw), final_path=str(raw),
                        render={"engine": "single_pass", "interpolated": True, "seam_frames": [3, 35]})
    plan = build({"kind": "long_take", "id": folder.name, "record": str(record)}, tmp_path)
    assert plan["ok"] and [c["from_s"] for c in plan["cuts"]] == [0.0, 0.09375, 1.09375]
    tools = Path(__file__).resolve().parent.parent / "tools"
    r = subprocess.run([_pack_python(), str(tools / "render.py"), str(tmp_path / "out" / "edit.json"),
                        "--out", str(tmp_path / "render")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout[:r.stdout.rindex("}") + 1])["out"]

    def match(shift: int):
        """PSNR of each rendered frame against the take's frame `shift` later, lowest first."""
        log = tmp_path / f"psnr{shift}.log"
        graph = f"[1:v]trim=start_frame={shift},setpts=PTS-STARTPTS[take];[0:v][take]psnr=stats_file={log}:shortest=1"
        subprocess.run(["ffmpeg", "-v", "error", "-i", out, "-i", str(raw), "-lavfi", graph, "-f", "null", "-"], check=True)
        return sorted(float(line.split("psnr_avg:")[1].split()[0]) for line in log.read_text().splitlines())

    own, slipped = match(0), match(1)
    assert (len(own), len(slipped)) == (65, 64)
    assert own[0] > 30 > slipped[-1], (own[0], slipped[-1])


# --------------------------------------------------------------------------- clips as arranged on the timeline

def test_the_largest_clip_sets_the_size_and_the_fastest_the_rate(tmp_path):
    clips = [video(tmp_path / "small.mp4", 16, size="160x90"), video(tmp_path / "again.mp4", 16, size="160x90"),
             video(tmp_path / "large.mp4", 24, fps=24, size="640x360")]
    plan = build({"kind": "files", "files": [str(c) for c in clips]}, tmp_path, style="straight-cut")
    assert (plan["frame"]["w"], plan["frame"]["h"], plan["frame"]["fps"]) == (640, 360, 24)
    assert any("largest clip" in line for line in plan["summary"])


def test_one_file_can_be_used_in_two_parts(tmp_path):
    a = str(video(tmp_path / "a.mp4", 48))
    plan = build({"kind": "files", "files": [a, a], "ranges": [[0, 1], [2, None]]}, tmp_path, style="straight-cut")
    assert [(s.get("from", 0), s["dur"]) for s in plan["edit"]["shots"]] == [(0, 1), (2.0, 1)]


def test_a_clip_of_another_shape_is_shown_whole_and_a_near_one_fills_the_frame(tmp_path):
    clips = [video(tmp_path / "wide.mp4", 16, size="640x360"), video(tmp_path / "tall.mp4", 16, size="90x160"),
             video(tmp_path / "near.mp4", 16, size="320x184")]
    plan = build({"kind": "files", "files": [str(c) for c in clips]}, tmp_path, style="straight-cut")
    assert [s.get("fit") for s in plan["edit"]["shots"]] == [None, "whole", None]


def test_a_song_can_lie_under_the_order_given(tmp_path):
    clips = [video(tmp_path / "a.mp4", 32, sound=True), video(tmp_path / "b.mp4", 16)]
    source = {"kind": "files", "files": [str(c) for c in clips], "song": str(tone(tmp_path / "song.wav", 9))}
    plan = build(source, tmp_path, style="straight-cut", options={"song_use": "under", "song_volume": 0.5})
    assert plan["ok"] and plan["seconds"] == 3.0 and [s["dur"] for s in plan["edit"]["shots"]] == [2, 1]
    assert any("song" in line and "own sound" in line for line in plan["summary"])
    bed = plan["edit"]["audio"]["bed"]["path"]
    length = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", bed],
                                  capture_output=True, text=True).stdout)
    assert abs(length - 3.0) < 0.05   # the song ends with the last clip
    assert not build(source, tmp_path, style="straight-cut", options={"song_use": "loud"})["ok"]


def test_a_song_turned_down_stays_down_unless_the_clips_set_the_level(tmp_path):
    loud, mute = video(tmp_path / "loud.mp4", 32, sound=True), video(tmp_path / "mute.mp4", 32)
    hush = tmp_path / "hush.mp4"   # records, but nothing was said
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(mute), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest",
                    "-c:v", "copy", str(hush)], check=True)
    song = str(tone(tmp_path / "song.wav", 9))

    def level(clip, song=song, **options):
        source = {"kind": "files", "files": [str(clip)], **({"song": song} if song else {})}
        plan = build(source, tmp_path, style="straight-cut", options={"song_use": "under", **options})
        assert plan["ok"], plan["problems"]
        assert not list(tmp_path.rglob("own_sound.*.wav"))
        return plan["edit"]["audio"]["bed"].get("level_db", 0.0)

    for clip in (mute, hush):
        assert level(clip) == 0
        assert level(clip, song_volume=0.2) == pytest.approx(-13.98, abs=0.05)
    assert level(loud, clip_volume=0, song_volume=0.5) == pytest.approx(-6.02, abs=0.05)
    assert level(loud, song=None, clip_volume=0.5) == pytest.approx(-6.02, abs=0.05)
    assert -1.5 < level(loud, song_volume=0.2) < 0
    assert level(loud, song=None, clip_volume=2) == 0


def test_a_video_stored_on_its_side_is_read_upright():
    from cane.timeline import shown_size
    assert shown_size({"width": 1920, "height": 1080, "side_data_list": [{"rotation": -90}]}) == (1080, 1920)
    assert shown_size({"width": 1920, "height": 1080, "side_data_list": [{"rotation": 180}]}) == (1920, 1080)
    assert shown_size({"width": 1920, "height": 1080}) == (1920, 1080)


def test_clips_of_other_rates_do_not_add_up_to_a_shorter_video(tmp_path):
    fast = video(tmp_path / "fast.mp4", 120, fps=60, size="320x180", sound=True)
    slow = video(tmp_path / "slow.mp4", 48, fps=24)
    silent = video(tmp_path / "silent.mp4", 32)
    parts = [(fast, [0.013, 1.27]), (slow, [0.51, 1.99]), (silent, [0.11, None]), (fast, [0.207, 1.811])]
    source = {"kind": "files", "files": [str(p) for p, _ in parts], "ranges": [r for _, r in parts], "song": str(tone(tmp_path / "song.wav", 9))}
    plan = build(source, tmp_path, style="straight-cut", options={"song_use": "under"})
    asked = sum((r[1] or 2.0) - r[0] for _, r in parts)
    assert plan["frame"]["fps"] == 60 and abs(plan["seconds"] - asked) <= 0.5 / 60 + 1e-6


def test_a_sound_that_starts_after_its_picture_keeps_its_place(tmp_path):
    late = tmp_path / "late.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=16:d=2", "-itsoffset", "0.5", "-f", "lavfi",
                    "-i", "sine=frequency=440:sample_rate=48000:d=1.5", "-pix_fmt", "yuv420p", str(late)], check=True)
    plan = build({"kind": "files", "files": [str(late)]}, tmp_path, style="straight-cut")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", plan["edit"]["audio"]["bed"]["path"], "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    samples = memoryview(raw).cast("h")
    first = next(i for i, v in enumerate(samples) if abs(v) > 500) / 8000
    assert abs(first - 0.5) < 0.05
