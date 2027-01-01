"""A song under a clip-by-clip take's timeline: takes made from several
pictures and a song, a song put under (or taken from) an existing take, each
clip switched to sing or not, the stretch of the song under each clip, and the
stitch that joins singing and ordinary clips and lays the song from its offset.
Local takes with real picture and audio files; nothing renders on the GPU."""
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from backend.services import long_shot

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed for the media files")


@pytest.fixture()
def takes(tmp_path, monkeypatch):
    root = tmp_path / "takes"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    # No model looks at the pictures and no face is read here (test_long_take_clips.py covers both).
    monkeypatch.setattr(long_shot, "describe_character", lambda path: None)
    monkeypatch.setattr(long_shot, "face_check_problem", lambda settings=None: "off in this test")
    from backend.services import video_model_registry
    monkeypatch.setattr(video_model_registry, "is_plan_installed", lambda model: True)
    # A finish of a take with a song would read its face; no face model is started here.
    from backend.services import lip_sync_score
    monkeypatch.setattr(lip_sync_score, "unavailable_reason", lambda: "Faces are not read in this test.")
    return root


def png(folder, name, color=(40, 90, 160)):
    path = Path(folder) / f"{name}.png"
    Image.new("RGB", (64, 64), color).save(path)
    return str(path)


def wav(folder, seconds, name="song"):
    path = Path(folder) / f"{name}.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds}",
                    str(path)], check=True)
    return str(path)


def pics(folder, count):
    return [png(folder, f"p{i}", (30 * i % 255, 90, 160)) for i in range(count)]


def states(p):
    return [long_shot.clip_state(p, i) for i in range(len(p["plan"]["segments"]))]


def made(pid, i):
    """Store a clip for row ``i`` as a render would: a file, and what it was made from."""
    p = long_shot.load(pid)
    folder = long_shot.project_dir(pid) / "segments"
    path = folder / f"seg{i}_{len(list(folder.iterdir()))}.mp4"
    path.write_bytes(b"clip")
    p["plan"]["segments"][i].update(path=str(path), made_from=long_shot.clip_inputs(p, i), status="done")
    long_shot._settle_clips(p)
    return long_shot.save(p)


def ordinary_take(folder, count):
    return long_shot.create(title="Hill", pictures=pics(folder, count))


# ── cutting a song for a number of clips ────────────────────────────────────

def test_cuts_for_more_clips_than_the_song_makes():
    natural = long_shot.song_cuts(50.0)
    assert long_shot.song_cuts(50.0, count=len(natural) - 1) == natural
    cuts = long_shot.song_cuts(50.0, [[0.0, 50.0]], count=7)
    assert len(cuts) == 8 and cuts[0] == 0.0 and cuts[-1] == 50.0
    assert all(b > a for a, b in zip(cuts, cuts[1:]))  # short stretches never cross
    assert all(abs(c / long_shot.SONG_GRID_S - round(c / long_shot.SONG_GRID_S)) < 1e-9 for c in cuts)


def test_a_short_song_refuses_too_many_clips():
    with pytest.raises(long_shot.LongShotError, match="at most 4 clips"):
        long_shot.song_cuts(4.0, count=5)


# ── a take made from several pictures and a song ───────────────────────────

def test_more_pictures_than_stretches_make_one_clip_each(takes, tmp_path):
    p = long_shot.create(title="Carol", pictures=pics(tmp_path, 4), song=wav(tmp_path, 50))
    segs, keys = p["plan"]["segments"], p["plan"]["keyframes"]
    assert len(segs) == 4 and len({k["path"] for k in keys}) == 4
    assert all(s["sing"] for s in segs)
    assert segs[0]["voice"][0] == 0.0 and segs[-1]["voice"][1] == 50.0 == p["duration_s"]
    assert [s["voice"][1] for s in segs[:-1]] == [s["voice"][0] for s in segs[1:]]
    # By default sing_travel is off: each picture starts cleanly as a cut.
    assert [bool(e["travel"]) for e in long_shot.song_timeline(p)] == [False, False, False, False]
    assert states(p) == ["not_made"] * 4
    assert [long_shot.clip_inputs(p, i)["after"] for i in range(4)] == [None] * 4
    # With sing_travel enabled, each clip travels to the next picture and the next carries on from it.
    p = long_shot.update_plan(p["id"], {"settings": {"sing_travel": True}})
    assert [bool(e["travel"]) for e in long_shot.song_timeline(p)] == [True, True, True, False]
    assert states(p) == ["not_made", "waiting_clip", "waiting_clip", "waiting_clip"]
    assert [long_shot.clip_inputs(p, i)["end"] for i in range(4)] == [k["path"] for k in keys[1:]] + [None]


def test_clips_past_the_last_picture_carry_on_from_it(takes, tmp_path):
    p = long_shot.create(title="Carol", pictures=pics(tmp_path, 2), song=wav(tmp_path, 100))
    keys = p["plan"]["keyframes"]
    assert len(keys) == 5 and len({k["path"] for k in keys[1:]}) == 1 and keys[0]["path"] != keys[1]["path"]
    # Clip 1 opens on a new picture (no carry-on when sing_travel is off); clips 2..4 reuse picture 2 and carry on.
    assert [e["carries"] for e in long_shot.song_timeline(p)] == [False, False, True, True, True]
    assert states(p) == ["not_made", "not_made", "waiting_clip", "waiting_clip", "waiting_clip"]


def test_a_picture_given_twice_is_kept_once(takes, tmp_path):
    a = png(tmp_path, "a")
    p = long_shot.create(title="Carol", pictures=[a, a], song=wav(tmp_path, 30))
    keys = p["plan"]["keyframes"]
    assert keys[0]["path"] == keys[1]["path"] and long_shot.song_timeline(p)[1]["carries"]


def test_a_short_song_with_many_pictures_is_refused(takes, tmp_path):
    with pytest.raises(long_shot.LongShotError, match="at most"):
        long_shot.create(title="Carol", pictures=pics(tmp_path, 5), song=wav(tmp_path, 3))


# ── a song put under an existing take ──────────────────────────────────────

def test_a_song_under_a_take_changes_no_clip(takes, tmp_path):
    take = ordinary_take(tmp_path, 3)
    for i in range(3):
        made(take["id"], i)
    before = long_shot.load(take["id"])
    inputs = [long_shot.clip_inputs(before, i) for i in range(3)]
    p = long_shot.set_song(take["id"], wav(tmp_path, 40), 4.0)
    assert states(p) == ["ready"] * 3
    assert [long_shot.clip_inputs(p, i) for i in range(3)] == inputs
    assert p["layout"] == before["layout"] and p["duration_s"] == before["duration_s"] == 15.0
    assert [s["sing"] for s in p["plan"]["segments"]] == [False] * 3
    assert [s["voice"] for s in p["plan"]["segments"]] == [[4.0, 9.0], [9.0, 14.0], [14.0, 19.0]]
    assert p["song"]["offset_s"] == 4.0 and p["song"]["duration_s"] == 40.0 and p["song"]["vocals"] is None


def test_offset_alone_moves_the_song(takes, tmp_path):
    take = ordinary_take(tmp_path, 2)
    long_shot.set_song(take["id"], wav(tmp_path, 40))
    p = long_shot.set_song(take["id"], offset_s=10.0)
    assert p["song"]["offset_s"] == 10.0 and p["plan"]["segments"][1]["voice"] == [15.0, 20.0]
    with pytest.raises(long_shot.LongShotError, match="offset_s"):
        long_shot.set_song(take["id"], offset_s=40.0)
    with pytest.raises(long_shot.LongShotError, match="offset_s"):
        long_shot.set_song(take["id"], offset_s=-1.0)


def test_offset_alone_needs_a_song(takes, tmp_path):
    take = ordinary_take(tmp_path, 2)
    with pytest.raises(long_shot.LongShotError, match="no song"):
        long_shot.set_song(take["id"], offset_s=2.0)


def test_song_is_refused_while_the_take_runs(takes, tmp_path):
    take = ordinary_take(tmp_path, 2)
    long_shot.mark_running(take["id"], "segments")
    with pytest.raises(long_shot.LongShotError, match="running"):
        long_shot.set_song(take["id"], wav(tmp_path, 20))


def test_a_smooth_take_takes_no_song(takes, tmp_path):
    p = long_shot.create("a walk", 20, settings={"engine": "single_pass"})
    with pytest.raises(long_shot.LongShotError, match="clip by clip"):
        long_shot.set_song(p["id"], wav(tmp_path, 20))


def test_taking_the_song_away_makes_every_clip_ordinary(takes, tmp_path):
    p = long_shot.create(title="Carol", pictures=pics(tmp_path, 2), song=wav(tmp_path, 30))
    p = long_shot.remove_song(p["id"])
    assert not long_shot.is_song(p) and p["settings"]["segment_model"] == long_shot.SEGMENT_MODEL
    assert all("sing" not in s and "voice" not in s for s in p["plan"]["segments"])
    assert p["duration_s"] == 10.0 and long_shot.clip_inputs(p, 0)["end"] == p["plan"]["keyframes"][1]["path"]
    with pytest.raises(long_shot.LongShotError, match="no song"):
        long_shot.remove_song(p["id"])


def test_undo_brings_the_song_back(takes, tmp_path):
    from backend.services import long_take_history
    take = ordinary_take(tmp_path, 2)
    long_shot.set_song(take["id"], wav(tmp_path, 20))
    long_shot.remove_song(take["id"])
    p = long_take_history.change(take["id"], "undo")
    assert long_shot.is_song(p) and [s["sing"] for s in p["plan"]["segments"]] == [False, False]


def test_a_replaced_song_sends_back_only_the_singing_clips(takes, tmp_path):
    take = ordinary_take(tmp_path, 3)
    long_shot.set_song(take["id"], wav(tmp_path, 40, "first"))
    long_shot.update_plan(take["id"], {"segments": [{"index": 1, "sing": True}]})
    for i in range(3):
        made(take["id"], i)
    p = long_shot.set_song(take["id"], wav(tmp_path, 40, "second"))
    assert [s["sing"] for s in p["plan"]["segments"]] == [False, True, False]
    assert states(p) == ["ready", "out_of_date", "ready"]


# ── lyrics on the song ──────────────────────────────────────────────────────

SUNG = "[Verse]\nWalk with me down to the river\nCount every stone we find\n"


def test_lyrics_are_kept_with_the_song(takes, tmp_path):
    take = ordinary_take(tmp_path, 2)
    long_shot.set_song(take["id"], wav(tmp_path, 40), 4.0)
    p = long_shot.set_song(take["id"], lyrics=SUNG)
    assert p["song"]["lyrics"] == SUNG.strip() and p["song"]["lyrics_from"] == "pasted"
    assert long_shot.song_view(p)["lyrics"] == SUNG.strip() and long_shot.song_view(p)["lyrics_from"] == "pasted"
    kept = p["song"]["path"]
    p = long_shot.set_song(take["id"], offset_s=2.0)
    assert p["song"]["lyrics"] == SUNG.strip() and p["song"]["path"] == kept and p["song"]["offset_s"] == 2.0
    p = long_shot.set_song(take["id"], lyrics="")
    assert p["song"]["lyrics"] is None and p["song"]["lyrics_from"] is None


def test_a_replaced_song_does_not_keep_the_old_songs_lyrics(takes, tmp_path):
    take = ordinary_take(tmp_path, 2)
    long_shot.set_song(take["id"], wav(tmp_path, 40), lyrics=SUNG)
    p = long_shot.set_song(take["id"], wav(tmp_path, 30, name="second"))
    assert p["song"]["lyrics"] is None and p["song"]["lyrics_from"] is None
    p = long_shot.set_song(take["id"], wav(tmp_path, 30, name="third"), lyrics=SUNG, lyrics_from="record")
    assert p["song"]["lyrics"] == SUNG.strip() and p["song"]["lyrics_from"] == "record"


def test_lyrics_with_nothing_to_sing_or_too_long_are_refused(takes, tmp_path):
    take = ordinary_take(tmp_path, 2)
    long_shot.set_song(take["id"], wav(tmp_path, 40))
    with pytest.raises(long_shot.LongShotError, match="no words to sing"):
        long_shot.set_song(take["id"], lyrics="[Chorus]\n[Bridge]")
    with pytest.raises(long_shot.LongShotError, match="20,000 characters"):
        long_shot.set_song(take["id"], lyrics="la " * 7000)
    assert long_shot.load(take["id"])["song"]["lyrics"] is None
    with pytest.raises(long_shot.LongShotError, match="no song yet"):
        long_shot.set_song(ordinary_take(tmp_path, 2)["id"], lyrics=SUNG)


def test_lyrics_come_out_of_a_songs_record():
    from backend.api.long_shot_api import lyrics_from_metadata
    assert lyrics_from_metadata('{"lyrics": " Count every stone we find ", "style_prompt": "folk"}') == "Count every stone we find"
    assert lyrics_from_metadata({"lyrics": "la la"}) == "la la"
    assert lyrics_from_metadata('{"caption": "x"}') is None and lyrics_from_metadata("not json") is None
    assert lyrics_from_metadata(None) is None and lyrics_from_metadata({"lyrics": "   "}) is None


# ── switching a clip to sing ────────────────────────────────────────────────

def test_a_clip_switched_to_sing_renders_its_stretch(takes, tmp_path):
    take = ordinary_take(tmp_path, 3)
    long_shot.set_song(take["id"], wav(tmp_path, 40), 2.0)
    p = long_shot.update_plan(take["id"], {"segments": [{"index": 1, "sing": True}]})
    sung = long_shot.clip_inputs(p, 1)
    # By default sing_travel is off, so the singing clip runs on its own picture with no morph bridge.
    assert sung["model"] == long_shot.SONG_MODEL and sung["after"] is None
    assert sung["end"] is None and "travel" not in sung
    assert sung["voice"] == [7.0, 12.0] and "sings the song" in sung["prompt"]
    # The clip before still lands on the singing clip's picture; the one after is ordinary (no shared frame).
    assert long_shot.clip_inputs(p, 0)["end"] == p["plan"]["keyframes"][1]["path"]
    assert long_shot.clip_inputs(p, 2)["model"] == long_shot.SEGMENT_MODEL
    assert [e["drop"] for e in long_shot.song_timeline(p)] == [0, 1, 0]


def test_switching_a_ready_clip_is_counted_by_a_dry_run(takes, tmp_path):
    take = ordinary_take(tmp_path, 2)
    long_shot.set_song(take["id"], wav(tmp_path, 40))
    for i in range(2):
        made(take["id"], i)
    before = long_shot.load(take["id"])
    answer = long_shot.update_plan(take["id"], {"segments": [{"index": 1, "sing": True}]}, dry_run=True)
    assert answer["clips_to_remake"] == [1] and answer["pictures_to_remake"] == []
    assert long_shot.load(take["id"]) == before
    p = long_shot.update_plan(take["id"], {"segments": [{"index": 1, "sing": True}]})
    assert states(p) == ["ready", "out_of_date"]
    p = long_shot.update_plan(take["id"], {"segments": [{"index": 1, "sing": False}]})
    assert states(p) == ["ready", "ready"]


def test_sing_needs_a_song(takes, tmp_path):
    take = ordinary_take(tmp_path, 2)
    with pytest.raises(long_shot.LongShotError, match="no song"):
        long_shot.update_plan(take["id"], {"segments": [{"index": 0, "sing": True}]})


def test_sing_needs_a_wide_take(takes, tmp_path):
    take = long_shot.create(title="Tall", pictures=pics(tmp_path, 2), settings={"aspect_ratio": "9:16"})
    long_shot.set_song(take["id"], wav(tmp_path, 20))
    with pytest.raises(long_shot.LongShotError, match="16:9"):
        long_shot.update_plan(take["id"], {"segments": [{"index": 0, "sing": True}]})


def test_a_singing_clip_in_a_full_size_take_renders_at_the_singer_size(takes, tmp_path):
    take = long_shot.create(title="Big", pictures=pics(tmp_path, 2), settings={"aspect_ratio": "16:9", "size": "full"})
    long_shot.set_song(take["id"], wav(tmp_path, 20))
    p = long_shot.update_plan(take["id"], {"segments": [{"index": 0, "sing": True}]})
    sung, plain = long_shot.clip_inputs(p, 0), long_shot.clip_inputs(p, 1)
    assert [sung["width"], sung["height"]] == list(long_shot.SONG_CANVAS)
    assert [plain["width"], plain["height"]] == [p["settings"]["width"], p["settings"]["height"]] == [1280, 736]


def test_switching_a_clip_off_moves_the_stretches_after_it(takes, tmp_path):
    p = long_shot.create(title="Carol", pictures=pics(tmp_path, 1), song=wav(tmp_path, 50))
    cuts = p["song"]["cuts"]
    p = long_shot.update_plan(p["id"], {"segments": [{"index": 1, "sing": False}]})
    segs = p["plan"]["segments"]
    assert segs[0]["voice"] == [cuts[0], cuts[1]]
    assert segs[1]["voice"] == [cuts[1], cuts[1] + 5.0]
    # After an ordinary clip the next one shares its picture frame, and starts one frame before.
    start2 = round(cuts[1] + 5.0, 3)
    assert segs[2]["voice"] == [start2, round(start2 + cuts[3] - cuts[2], 3)]
    assert [e["drop"] for e in long_shot.song_timeline(p)] == [0, 0, 1]
    assert [e["carries"] for e in long_shot.song_timeline(p)] == [False, False, False]
    # Switched back on, the clip has its stretch from the song again.
    p = long_shot.update_plan(p["id"], {"segments": [{"index": 1, "sing": True}]})
    assert [s["voice"] for s in p["plan"]["segments"]] == [cuts[i:i + 2] for i in range(3)]


def test_a_take_made_before_the_switch_stays_ready(takes, tmp_path):
    """A song take saved before clips could choose: no sing, span_s or offset_s."""
    p = long_shot.create(title="Carol", pictures=pics(tmp_path, 1), song=wav(tmp_path, 50))
    for seg in p["plan"]["segments"]:
        seg.pop("sing")
        seg.pop("span_s")
    p["song"].pop("offset_s")
    long_shot.save(p)
    for i in range(3):
        made(p["id"], i)
    p = long_shot.load(p["id"])
    old = {"start", "end", "prompt", "width", "height", "model", "speed", "adapters", "seed", "voice", "song", "after"}
    assert set(long_shot.clip_inputs(p, 1)) == old
    assert states(p) == ["ready"] * 3 and long_shot.song_timeline(p)[2]["carries"]


# ── the pictures of a song take ────────────────────────────────────────────

def test_a_picture_added_to_a_song_take_sings_and_moves_the_rest(takes, tmp_path):
    p = long_shot.create(title="Carol", pictures=pics(tmp_path, 1), song=wav(tmp_path, 50))
    cuts = p["song"]["cuts"]
    dry = long_shot.edit_keyframes(p["id"], insert={"at": 1, "path": png(tmp_path, "new")}, dry_run=True)
    assert dry["clips_to_remake"] == [] and dry["pictures_to_remake"] == []
    p = long_shot.edit_keyframes(p["id"], insert={"at": 1, "path": png(tmp_path, "new")})
    segs = p["plan"]["segments"]
    assert len(segs) == 4 and segs[1]["sing"] is True and "span_s" not in segs[1]
    assert segs[1]["voice"] == [cuts[1], cuts[1] + 5.0] and segs[2]["voice"][0] == cuts[1] + 5.0
    assert p["plan"]["keyframes"][2]["t"] == cuts[1] + 5.0
    # With sing_travel off by default, clip 1 opens on the new picture (no carry); clip 3 reuses picture 1's peer and carries on.
    assert [e["carries"] for e in long_shot.song_timeline(p)] == [False, False, False, True]


def test_moving_song_pictures_keeps_each_clip_its_stretch(takes, tmp_path):
    p = long_shot.create(title="Carol", pictures=pics(tmp_path, 3), song=wav(tmp_path, 50))
    spans = [s["span_s"] for s in p["plan"]["segments"]]
    p = long_shot.edit_keyframes(p["id"], order=[2, 0, 1])
    assert [s["span_s"] for s in p["plan"]["segments"]] == [spans[2], spans[0], spans[1]]
    assert p["plan"]["segments"][1]["voice"][0] == spans[2]


# ── the vocal and the cuts ─────────────────────────────────────────────────

def test_vocals_recut_a_take_made_from_the_song_for_its_clip_count(takes, tmp_path, monkeypatch):
    import contextlib
    from backend.services import gpu_resource_policy, music_video_performance
    from backend.services.vocal_separation import runner
    p = long_shot.create(title="Carol", pictures=pics(tmp_path, 4), song=wav(tmp_path, 50))
    monkeypatch.setattr(gpu_resource_policy, "gpu_session_when_free", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(runner, "separate_vocals", lambda src, out: {"vocals_path": src})
    monkeypatch.setattr(music_video_performance, "read_mono", lambda path: None)
    monkeypatch.setattr(music_video_performance, "vocal_activity", lambda audio: [[0.0, 11.0], [14.0, 50.0]])
    long_shot._ensure_song_vocals(p["id"], lambda: long_shot.load(p["id"]))
    p = long_shot.load(p["id"])
    assert len(p["song"]["cuts"]) == 5 and 11.0 < p["song"]["cuts"][1] < 14.0
    assert [s["voice"] for s in p["plan"]["segments"]] == [p["song"]["cuts"][i:i + 2] for i in range(4)]


def test_vocals_leave_a_song_under_a_take_uncut(takes, tmp_path, monkeypatch):
    import contextlib
    from backend.services import gpu_resource_policy, music_video_performance
    from backend.services.vocal_separation import runner
    take = ordinary_take(tmp_path, 2)
    long_shot.set_song(take["id"], wav(tmp_path, 30))
    p = long_shot.update_plan(take["id"], {"segments": [{"index": 0, "sing": True}, {"index": 1, "sing": True}]})
    monkeypatch.setattr(gpu_resource_policy, "gpu_session_when_free", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(runner, "separate_vocals", lambda src, out: {"vocals_path": src})
    monkeypatch.setattr(music_video_performance, "read_mono", lambda path: None)
    monkeypatch.setattr(music_video_performance, "vocal_activity", lambda audio: [[0.0, 3.0], [6.0, 30.0]])
    long_shot._ensure_song_vocals(p["id"], lambda: long_shot.load(p["id"]))
    p = long_shot.load(p["id"])
    assert p["song"]["vocals"] and [s["voice"] for s in p["plan"]["segments"]] == [[0.0, 5.0], [5.0, 10.0]]


# ── rendering ──────────────────────────────────────────────────────────────

def test_a_run_renders_singing_and_ordinary_clips_each_their_way(takes, tmp_path, monkeypatch):
    take = ordinary_take(tmp_path, 3)
    long_shot.set_song(take["id"], wav(tmp_path, 40))
    long_shot.update_plan(take["id"], {"segments": [{"index": 1, "sing": True}]})
    sung, plain, vocals = [], [], []

    def song_clip(p, seg, inputs, *, on_phase, should_stop):
        sung.append(inputs)
        out = long_shot.project_dir(p["id"]) / "segments" / f"sung_{seg['id']}.mp4"
        out.write_bytes(b"sung")
        return str(out)

    def ordinary(**kw):
        plain.append(kw)
        out = kw["out_dir"] / f"{kw['label']}.mp4"
        out.write_bytes(b"plain")
        return str(out)
    monkeypatch.setattr(long_shot, "_render_song_clip", song_clip)
    monkeypatch.setattr(long_shot, "_render_clip", ordinary)
    monkeypatch.setattr(long_shot, "_ensure_song_vocals", lambda pid, held: vocals.append(pid))
    monkeypatch.setattr(long_shot, "finish_clips", lambda pid, **kw: None)
    p = long_shot.run_clips(take["id"])
    assert states(p) == ["ready"] * 3 and vocals == [take["id"]]
    assert len(sung) == 1 and sung[0]["voice"] == [5.0, 10.0]
    assert [k["frames"] for k in plain] == [81, 81] and [len(k["pinned"]) for k in plain] == [2, 1]
    assert all(k["model"] == long_shot.SEGMENT_MODEL for k in plain)


def test_no_singing_clip_splits_no_vocal(takes, tmp_path, monkeypatch):
    take = ordinary_take(tmp_path, 1)
    long_shot.set_song(take["id"], wav(tmp_path, 20))
    monkeypatch.setattr(long_shot, "_ensure_song_vocals", lambda pid, held: pytest.fail("split a vocal"))
    monkeypatch.setattr(long_shot, "_render_clip", lambda **kw: str(kw["out_dir"] / "x.mp4"))
    monkeypatch.setattr(long_shot, "finish_clips", lambda pid, **kw: None)
    long_shot.run_clips(take["id"])


def test_a_five_second_singing_clip_includes_preroll_and_trims(takes, tmp_path, monkeypatch):
    take = ordinary_take(tmp_path, 1)
    long_shot.set_song(take["id"], wav(tmp_path, 20))
    p = long_shot.update_plan(take["id"], {"segments": [{"index": 0, "sing": True}]})
    p["song"]["vocals"] = p["song"]["path"]
    asked = {}
    monkeypatch.setattr(long_shot, "_ffmpeg", lambda args, what: None)
    monkeypatch.setattr(long_shot, "_probe", lambda path: {"frames": 90})
    from backend.services import lip_sync_score
    monkeypatch.setattr(lip_sync_score, "singing_verdict", lambda *a, **k: None)

    def render(**kw):
        asked.update(kw)
        return "rendered.mp4"
    monkeypatch.setattr(long_shot, "_render_clip", render)
    inputs = long_shot.clip_inputs(p, 0)
    long_shot._render_song_clip(p, p["plan"]["segments"][0], inputs, on_phase=None, should_stop=None)
    # 5 s (80 frames) + 0.5 s pre-roll (8 frames) + 2 spare frames = 90 frames asked.
    assert asked["frames"] == 90 and asked["model"] == long_shot.SONG_MODEL
    assert [asked["settings"]["width"], asked["settings"]["height"]] == [inputs["width"], inputs["height"]]


# ── joining and the song under the stitch ──────────────────────────────────

def clip(folder, name, frames=9, size="64x64"):
    path = Path(folder) / f"{name}.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=16",
                    "-frames:v", str(frames), "-pix_fmt", "yuv420p", str(path)], check=True)
    return str(path)


@needs_ffmpeg
def test_join_drops_frames_per_join(tmp_path):
    clips = [clip(tmp_path, f"c{i}") for i in range(4)]
    out = long_shot.join_clips(clips, str(tmp_path / "out.mp4"), drop_leading=[0, 1, 0, 1])
    assert out["frames"] == 4 * 9 - 2 == long_shot._probe(str(tmp_path / "out.mp4"))["frames"]
    assert out["seams"] == [9, 17, 26]
    with pytest.raises(long_shot.LongShotError, match="drop counts"):
        long_shot.join_clips(clips, str(tmp_path / "bad.mp4"), drop_leading=[1, 1])


@needs_ffmpeg
def test_join_in_groups_drops_frames_per_join(tmp_path, monkeypatch):
    monkeypatch.setattr(long_shot, "JOIN_CHUNK", 3)
    clips = [clip(tmp_path, f"c{i}") for i in range(7)]
    drops = [0, 1, 0, 0, 1, 1, 0]
    out = long_shot.join_clips(clips, str(tmp_path / "out.mp4"), drop_leading=drops, cache_dir=tmp_path / "parts")
    assert out["frames"] == 7 * 9 - 3 == long_shot._probe(str(tmp_path / "out.mp4"))["frames"]
    assert out["seams"] == [9, 17, 26, 35, 43, 51]


@needs_ffmpeg
def test_join_scales_every_clip_to_the_size_asked(tmp_path):
    clips = [clip(tmp_path, "small", size="32x32"), clip(tmp_path, "big")]
    long_shot.join_clips(clips, str(tmp_path / "out.mp4"), size=(64, 64))
    meta = long_shot._probe(str(tmp_path / "out.mp4"))
    assert (meta["width"], meta["height"]) == (64, 64)


def audio_seconds(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=duration",
                          "-of", "csv=p=0", path], capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


@needs_ffmpeg
def test_the_song_lies_under_the_take_from_its_offset(tmp_path):
    video = clip(tmp_path, "take", frames=48)  # 3 s
    song = wav(tmp_path, 2)
    out = long_shot._lay_song({"song": {"path": song, "offset_s": 0.5}}, video)
    # 1.5 s of song after the offset, then silence to the end of the picture.
    assert abs(audio_seconds(out) - 3.0) < 0.1 and long_shot._probe(out)["frames"] == 48


@needs_ffmpeg
def test_finish_joins_singing_and_ordinary_clips_and_lays_the_song(takes, tmp_path, monkeypatch):
    take = ordinary_take(tmp_path, 3)
    long_shot.set_song(take["id"], wav(tmp_path, 20), 1.0)
    long_shot.update_plan(take["id"], {"segments": [{"index": 1, "sing": True}, {"index": 2, "sing": True}]})
    p = long_shot.load(take["id"])
    for i in range(3):
        path = clip(long_shot.project_dir(p["id"]) / "segments", f"real{i}")
        p["plan"]["segments"][i].update(path=path, made_from=long_shot.clip_inputs(p, i), status="done")
    long_shot.save(p)
    asked = {}
    join = long_shot.join_clips

    def recording(clips, output, **kw):
        asked.update(kw)
        return join(clips, output, **kw)
    monkeypatch.setattr(long_shot, "join_clips", recording)
    p = long_shot.finish_clips(take["id"])
    # With sing_travel off by default, the singing clip does not land on the last picture, so drop_leading is [0, 1, 0].
    assert asked["drop_leading"] == [0, 1, 0] and asked["size"] == (p["settings"]["width"], p["settings"]["height"])
    assert p["final_path"].endswith("_song.mp4") and audio_seconds(p["final_path"]) > 0
    assert p["final_stale"] is False
    assert p["finish"]["mouth"]["ran"] is False
    # A new offset is a new song under the take: the stitch is out of date, and made again.
    p = long_shot.set_song(take["id"], offset_s=2.0)
    assert p["final_stale"] is True
    again = long_shot.finish_clips(take["id"])
    assert again["final_path"] != p["final_path"] and again["final_stale"] is False


@needs_ffmpeg
def test_finish_without_a_song_joins_as_before(takes, tmp_path, monkeypatch):
    take = ordinary_take(tmp_path, 2)
    p = long_shot.load(take["id"])
    for i in range(2):
        path = clip(long_shot.project_dir(p["id"]) / "segments", f"real{i}")
        p["plan"]["segments"][i].update(path=path, made_from=long_shot.clip_inputs(p, i), status="done")
    long_shot.save(p)
    asked = {}
    join = long_shot.join_clips

    def recording(clips, output, **kw):
        asked.update(kw)
        return join(clips, output, **kw)
    monkeypatch.setattr(long_shot, "join_clips", recording)
    p = long_shot.finish_clips(take["id"])
    assert asked["drop_leading"] == 1 and asked["size"] is None and "song" not in p["finish"]
    assert not p["final_path"].endswith("_song.mp4")


@pytest.fixture()
def finished(takes, tmp_path, monkeypatch):
    """Two ordinary clips with a song under them, joined once. Faces are not read in these tests."""
    from backend.services import lip_sync_score
    monkeypatch.setattr(lip_sync_score, "unavailable_reason", lambda: "Faces are not read in this test.")
    take = ordinary_take(tmp_path, 2)
    long_shot.set_song(take["id"], wav(tmp_path, 20), 1.0)
    p = long_shot.load(take["id"])
    for i in range(2):
        path = clip(long_shot.project_dir(p["id"]) / "segments", f"real{i}")
        p["plan"]["segments"][i].update(path=path, made_from=long_shot.clip_inputs(p, i), status="done")
    long_shot.save(p)
    return long_shot.finish_clips(take["id"])


@needs_ffmpeg
def test_lyrics_are_part_of_what_a_stitch_was_laid_with(finished):
    assert len(long_shot._song_mark(finished)) == 2 and finished["final_stale"] is False
    p = long_shot.set_song(finished["id"], lyrics="count every stone we find")
    assert len(long_shot._song_mark(p)) == 3 and p["final_stale"] is True
    assert long_shot.set_song(finished["id"], lyrics="")["final_stale"] is False


@needs_ffmpeg
def test_a_finish_made_before_the_mouth_pass_is_still_current(finished):
    p = long_shot.load(finished["id"])
    assert p["finish"]["mouth_pass"] == "auto"
    del p["finish"]["mouth_pass"]
    long_shot._settle_clips(p)
    assert p["final_stale"] is False and long_shot._mouth_could_apply(p) is True
    long_shot.save(p)
    again = long_shot.finish_clips(finished["id"])
    assert again["final_path"] != finished["final_path"] and again["finish"]["mouth_pass"] == "auto"


@needs_ffmpeg
def test_turning_the_mouth_pass_off_makes_the_finished_video_out_of_date(finished):
    p = long_shot.load(finished["id"])
    p["settings"]["mouth_pass"] = "off"                    # as the command line sets it; no page or API field does
    long_shot._settle_clips(p)
    long_shot.save(p)
    assert p["final_stale"] is True and long_shot._mouth_could_apply(p) is False
    again = long_shot.finish_clips(finished["id"])
    assert again["final_path"] != finished["final_path"] and again["final_stale"] is False


# ── the page's view ────────────────────────────────────────────────────────

@pytest.fixture()
def client(takes, monkeypatch):
    from flask import Flask
    from backend.api import long_shot_api
    # The library resolver accepts files inside the install only; these live in the test's folder.
    monkeypatch.setattr(long_shot_api, "_resolve_audio", lambda ref: (str(ref), None) if ref else (None, None))
    monkeypatch.setattr(long_shot_api, "_resolve_image",
                        lambda ref, mcp=False: (str(ref), None) if ref else (None, None))
    app = Flask(__name__)
    app.register_blueprint(long_shot_api.bp)
    return app.test_client()


def test_the_api_puts_a_song_under_a_take_and_switches_a_clip(client, takes, tmp_path):
    take = ordinary_take(tmp_path, 2)
    resp = client.put(f"/api/long-shot/{take['id']}/song", json={"song": wav(tmp_path, 30), "offset_s": 3})
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["song"]["offset_s"] == 3.0 and body["song"]["duration_s"] == 30.0
    assert body["song"]["cuts"] == [3.0, 8.0, 13.0] and body["song"]["url"].startswith(f"/api/long-shot/{take['id']}/file/song/")
    assert [(s["sing"], s["voice"]) for s in body["plan"]["segments"]] == [(False, [3.0, 8.0]), (False, [8.0, 13.0])]
    resp = client.patch(f"/api/long-shot/{take['id']}/plan", json={"segments": [{"index": 1, "sing": True}]})
    assert resp.status_code == 200 and resp.get_json()["plan"]["segments"][1]["sing"] is True
    resp = client.put(f"/api/long-shot/{take['id']}/song", json={"offset_s": 5})
    assert resp.status_code == 200 and resp.get_json()["song"]["offset_s"] == 5.0
    assert client.put(f"/api/long-shot/{take['id']}/song", json={"offset_s": "soon"}).status_code == 400
    resp = client.delete(f"/api/long-shot/{take['id']}/song")
    body = resp.get_json()
    assert resp.status_code == 200 and "song" not in body and "sing" not in body["plan"]["segments"][0]
    assert client.delete(f"/api/long-shot/{take['id']}/song").status_code == 400


def test_the_api_takes_lyrics_with_a_song_and_alone(client, takes, tmp_path):
    take = ordinary_take(tmp_path, 2)
    url = f"/api/long-shot/{take['id']}/song"
    # A song given by path has no library record, so it arrives without lyrics.
    resp = client.put(url, json={"song": wav(tmp_path, 30)})
    assert resp.status_code == 200 and resp.get_json()["song"]["lyrics"] is None
    resp = client.put(url, json={"lyrics": SUNG})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["song"]["lyrics"] == SUNG.strip() and resp.get_json()["song"]["lyrics_from"] == "pasted"
    assert client.put(url, json={"lyrics": ["la"]}).status_code == 400
    assert client.put(url, json={"lyrics": "[Chorus]"}).status_code == 400
    assert long_shot.load(take["id"])["song"]["lyrics"] == SUNG.strip()


def test_the_api_refuses_a_song_while_running(client, takes, tmp_path):
    take = ordinary_take(tmp_path, 2)
    long_shot.mark_running(take["id"], "segments")
    resp = client.put(f"/api/long-shot/{take['id']}/song", json={"song": wav(tmp_path, 30)})
    assert resp.status_code == 409


def test_the_api_takes_several_pictures_with_a_song(client, takes, tmp_path):
    resp = client.post("/api/long-shot", json={"pictures": pics(tmp_path, 3), "song": wav(tmp_path, 50)})
    assert resp.status_code == 201, resp.get_json()
    body = resp.get_json()
    assert len(body["plan"]["segments"]) == 3 and all(s["sing"] for s in body["plan"]["segments"])
    assert body["song"]["offset_s"] == 0.0 and "span_s" not in body["plan"]["segments"][0]


def test_a_take_made_with_a_library_song_carries_its_lyrics(client, takes, tmp_path, monkeypatch):
    """The library is replaced: document 7 is a song whose record holds lyrics, document 8 one without."""
    from types import SimpleNamespace
    from backend import models
    from backend.api import long_shot_api
    song = wav(tmp_path, 50)
    records = {7: SimpleNamespace(file_metadata={"lyrics": SUNG}), 8: SimpleNamespace(file_metadata={"caption": "x"})}
    monkeypatch.setattr(models, "db", SimpleNamespace(session=SimpleNamespace(get=lambda model, doc_id: records.get(doc_id))))
    monkeypatch.setattr(long_shot_api, "_resolve_audio", lambda ref: (song, None) if ref else (None, None))
    resp = client.post("/api/long-shot", json={"pictures": pics(tmp_path, 2), "song": 7})
    assert resp.status_code == 201, resp.get_json()
    body = resp.get_json()
    assert body["song"]["lyrics"] == SUNG.strip() and body["song"]["lyrics_from"] == "record"
    kept = long_shot.load(body["id"])["song"]
    assert kept["lyrics"] == SUNG.strip() and kept["lyrics_from"] == "record"
    for ref in (8, song):
        resp = client.post("/api/long-shot", json={"pictures": pics(tmp_path, 2), "song": ref})
        assert resp.status_code == 201, resp.get_json()
        assert resp.get_json()["song"]["lyrics"] is None and resp.get_json()["song"]["lyrics_from"] is None


def test_limits_say_how_long_a_song_stretch_is(client, takes, monkeypatch):
    monkeypatch.setattr(long_shot, "keyframe_choices", lambda: {"models": [], "cast": []})
    body = client.get("/api/long-shot").get_json()
    assert body["limits"]["song_clip_s"] == long_shot.SONG_CLIP_S


@needs_ffmpeg
@pytest.mark.parametrize("walking", [False, True])
def test_song_preview_forks_only_selected_audio_and_picture(client, takes, tmp_path, monkeypatch, walking):
    import wave
    from backend.services import lip_sync_score, video_render_limits
    from backend.services.comfyui_video_generator import ComfyUIVideoGenerator

    speed = "lightx2v-4" if walking else "standard"
    note = "She walks" if walking else "She turns"
    source = long_shot.create(pictures=pics(tmp_path, 2), song=wav(tmp_path, 24), style="Moonlit",
                              settings={"speed_profile": speed, "post_rife": True})
    source["plan"]["camera"] = "fixed"
    source["plan"]["segments"][1].update(seed=987, motion=note, by_hand=True)
    source["song"]["vocals"] = wav(tmp_path, 24, "isolated")
    long_shot.save(source)
    pid = source["id"]
    before = long_shot.load(pid)
    resp = client.post(f"/api/long-shot/{pid}/fork", json={"mode": "song_preview", "index": 1, "start_s": 14.123})
    assert resp.status_code == 201, resp.get_json()
    body = resp.get_json()
    assert body["size"] == "quick" and body["duration_s"] == 4
    assert body["clips"]["total"] == 1 and body["clips"]["ready"] == 0
    draft = long_shot.load(body["id"])
    assert draft["id"] != pid and draft["status"] == "keyframes_ready"
    assert draft["settings"]["lip_sync_max_tries"] == 1 and draft["settings"]["lip_sync_check"]
    assert not draft["settings"]["post_rife"]
    inputs = long_shot.clip_inputs(draft, 0)
    assert inputs["voice"] == [0, 4] and inputs["seed"] == 987 and not inputs["after"]
    assert all(word in inputs["prompt"] for word in ("Moonlit", "fixed", note))
    assert Path(inputs["start"]).read_bytes() == Path(source["plan"]["keyframes"][1]["path"]).read_bytes()
    for field in ("path", "vocals"):
        path = Path(draft["song"][field])
        assert path.is_relative_to(long_shot.project_dir(draft["id"]))
        with wave.open(str(path)) as excerpt, wave.open(source["song"][field]) as original:
            rate = original.getframerate()
            original.setpos(round(rate * 14.123))
            assert excerpt.getnframes() == 4 * rate
            assert excerpt.readframes(4 * rate) == original.readframes(4 * rate)
    assert long_shot.load(pid) == before

    # Exercise the normal render path through trim and mux with a synthetic video.
    calls = []

    def fake_clip(**kwargs):
        calls.append(kwargs)
        return clip(tmp_path, kwargs["label"], frames=kwargs["frames"])
    monkeypatch.setattr(long_shot, "_render_clip", fake_clip)
    monkeypatch.setattr(long_shot, "_speed_profile", lambda model, wanted: wanted if walking else None)
    monkeypatch.setattr(lip_sync_score, "singing_verdict", lambda *a, **kw: {"state": "low"})
    result = long_shot.run_clips(draft["id"])
    assert len(calls) == (2 if walking else 1)
    assert calls[-1]["model"] == inputs["model"]
    assert any(g["kind"] == "motion" for g in calls[-1]["guides"]) == walking
    frames = video_render_limits.resolve_frames(inputs["model"], calls[-1]["frames"])
    assert ComfyUIVideoGenerator._s2v_passes(inputs["model"], frames)[1] == 1
    assert long_shot._probe(result["final_path"])["frames"] == 64
    assert abs(audio_seconds(result["final_path"]) - 4) < 0.05
    assert long_shot.load(pid) == before


@needs_ffmpeg
def test_song_preview_refuses_wrong_clip_and_respects_offset(client, takes, tmp_path):
    source = ordinary_take(tmp_path, 2)
    pid = source["id"]
    long_shot.set_song(pid, wav(tmp_path, 15), 3, sing="none")
    long_shot.update_plan(pid, {"segments": [{"index": 1, "sing": True}]})
    def fork(index, start):
        return client.post(f"/api/long-shot/{pid}/fork",
                           json={"mode": "song_preview", "index": index, "start_s": start})
    for index, start in [(0, 3), (1, 7.99), (1, 9.1), (-1, 8), (True, 8), (1, "8")]:
        assert fork(index, start).status_code == 400
    assert len(list(takes.iterdir())) == 1
    response = fork(1, 9)
    assert response.status_code == 201, response.get_json()
    assert not response.get_json()["song"]["vocals_ready"]
