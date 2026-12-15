"""Singer on camera: vocal activity, singing-cut marking, the voice window,
and the guarantees that a video without it renders and hashes as before."""
import numpy as np
import pytest

from backend.services import music_video_performance as perf
from backend.services import music_video_service as mvs

SR = 16000


def _voice(spans, total_s, level=0.1):
    x = np.zeros(int(total_s * SR), dtype=np.float32)
    t = np.arange(len(x)) / SR
    for s, e in spans:
        m = (t >= s) & (t < e)
        x[m] = level * np.sin(2 * np.pi * 220 * t[m])
    return x


def test_vocal_activity_finds_the_sung_spans():
    spans = perf.vocal_activity(_voice([(1.0, 3.0), (5.0, 6.5)], 8.0), SR)
    assert len(spans) == 2
    assert spans[0][0] == pytest.approx(1.0, abs=0.05) and spans[0][1] == pytest.approx(3.0, abs=0.05)
    assert spans[1][0] == pytest.approx(5.0, abs=0.05) and spans[1][1] == pytest.approx(6.5, abs=0.05)


def test_vocal_activity_bridges_short_gaps_and_drops_blips():
    spans = perf.vocal_activity(_voice([(1.0, 2.0), (2.1, 3.0), (6.0, 6.2)], 8.0), SR)
    assert len(spans) == 1
    assert spans[0][1] == pytest.approx(3.0, abs=0.05)


def test_silence_has_no_spans():
    assert perf.vocal_activity(np.zeros(SR * 4, dtype=np.float32), SR) == []


def _plan(n, length=2.0):
    return [{"index": i, "start_s": i * length, "end_s": (i + 1) * length, "energy": 0.5} for i in range(n)]


def test_no_cut_without_a_voice_sings():
    plan = perf.mark_performance_cuts(_plan(10), [], share=0.7)
    assert all("kind" not in c for c in plan)
    assert all(c["vocal_coverage"] == 0.0 for c in plan)


def test_share_and_coverage_decide_the_singing_cuts():
    plan = _plan(20)
    spans = [(0.0, 20.0)]  # the first ten cuts are sung
    marked = perf.mark_performance_cuts(plan, spans, share="some")
    sung = perf.performance_cut_indices(marked)
    assert len(sung) == 7  # 35% of 20
    assert all(i < 10 for i in sung)
    assert marked == perf.mark_performance_cuts(plan, spans, share="some")  # deterministic


def test_cut_too_long_for_one_pass_does_not_sing():
    plan = [{"index": 0, "start_s": 0.0, "end_s": 6.0}]
    marked = perf.mark_performance_cuts(plan, [(0.0, 6.0)], share=1.0)
    assert "kind" not in marked[0]


# A 122 BPM bar grid (1.967 s bars) like the song the split was built for.
BAR = 60.0 / 122.0 * 4
BARS = [0.9 + i * BAR for i in range(20)]
BEATS = [0.9 + i * BAR / 4 for i in range(80)]


def test_long_sung_cut_splits_on_bars_within_the_singer_slot():
    plan = [{"index": 0, "start_s": 0.0, "end_s": BARS[3], "energy": 0.4, "section_label": "intro"},
            {"index": 1, "start_s": BARS[3], "end_s": BARS[4], "energy": 0.9, "section_label": "drop"}]
    out, parents = perf.split_sung_cuts(plan, [(0.0, BARS[4])], downbeat_times=BARS, beat_times=BEATS,
                                        max_slot=4.4, min_cut_s=1.5)
    assert parents == [0, 0, 1]
    assert [c["index"] for c in out] == [0, 1, 2]
    assert out[0]["start_s"] == 0.0 and out[1]["end_s"] == BARS[3]
    assert out[0]["end_s"] in BARS                          # cut on a bar start
    assert all(1.5 <= c["end_s"] - c["start_s"] <= 4.4 for c in out[:2])
    assert out[0]["section_label"] == "intro" and out[0]["energy"] == 0.4
    assert out[2] == {**plan[1], "index": 2}


def test_unsung_or_short_cuts_are_not_split():
    plan = [{"index": 0, "start_s": 0.0, "end_s": 8.0}, {"index": 1, "start_s": 8.0, "end_s": 10.0}]
    out, parents = perf.split_sung_cuts(plan, [(8.0, 10.0)], downbeat_times=BARS, max_slot=4.4, min_cut_s=1.5)
    assert out is plan and parents == [0, 1]


def test_split_falls_back_to_beats_then_even_parts():
    plan = [{"index": 0, "start_s": 0.0, "end_s": 8.0}]
    on_beats, _ = perf.split_sung_cuts(plan, [(0.0, 8.0)], downbeat_times=[], beat_times=BEATS,
                                       max_slot=4.4, min_cut_s=1.5)
    assert on_beats[0]["end_s"] in BEATS
    even, _ = perf.split_sung_cuts(plan, [(0.0, 8.0)], max_slot=4.4, min_cut_s=1.5)
    assert [round(c["end_s"] - c["start_s"], 3) for c in even] == [4.0, 4.0]


def test_skipped_cuts_stay_whole():
    plan = [{"index": 0, "start_s": 0.0, "end_s": 8.0}]
    out, parents = perf.split_sung_cuts(plan, [(0.0, 8.0)], max_slot=4.4, min_cut_s=1.5, skip={0})
    assert out is plan and parents == [0]


def test_parts_that_do_not_sing_are_joined_back():
    plan = [{"index": 0, "start_s": 0.0, "end_s": 12.0}, {"index": 1, "start_s": 12.0, "end_s": 24.0}]
    spans = [(0.0, 4.0), (12.0, 24.0)]
    out, parents = perf.split_sung_cuts(plan, spans, max_slot=4.4, min_cut_s=1.5)
    assert parents == [0, 0, 0, 1, 1, 1]
    marked = [dict(c) for c in out]
    marked[0]["kind"] = perf.PERFORMANCE_KIND                # the sung opening of cut 0 sings
    joined, jp = perf.rejoin_unsung_parts(marked, parents, spans)
    # cut 0: its singing part, then its other two parts as one visual cut; cut 1 back whole
    assert jp == [0, 0, 1]
    assert [(c["start_s"], c["end_s"]) for c in joined] == [(0.0, 4.0), (4.0, 12.0), (12.0, 24.0)]
    assert [c["index"] for c in joined] == [0, 1, 2]
    assert joined[1]["vocal_coverage"] == 0.0 and joined[2]["vocal_coverage"] == 1.0


def test_held_cuts_keep_their_kind_and_count_towards_the_share():
    plan = _plan(10)
    spans = [(0.0, 20.0)]
    keep = {0: perf.PERFORMANCE_KIND, 1: None, 2: perf.PERFORMANCE_KIND}
    marked = perf.mark_performance_cuts(plan, spans, share=0.5, keep=keep)
    sung = perf.performance_cut_indices(marked)
    assert 0 in sung and 2 in sung and 1 not in sung
    assert len(sung) == 5                                    # 50% of 10, two of them held
    assert perf.mark_performance_cuts(plan, spans, share=0.5) == \
        perf.mark_performance_cuts(plan, spans, share=0.5, keep={})


def test_singing_prompt_keeps_the_setting_and_drops_the_framing():
    p = perf.singing_prompt_from("wide shot, red roadster cruising through the desert, dusk light")
    assert p.startswith(perf.SINGER_SHOT)
    assert p.endswith("setting: red roadster cruising through the desert, dusk light")
    assert "wide shot" not in p
    p = perf.singing_prompt_from("low angle side view of red roadster, wheels spinning")
    assert p.endswith("setting: red roadster, wheels spinning")
    assert perf.singing_prompt_from("lowrider on a street").endswith("setting: lowrider on a street")


def test_director_note_names_voiced_cuts_that_do_not_sing():
    plan = [{"index": 0, "vocal_coverage": 0.9, "kind": perf.PERFORMANCE_KIND},
            {"index": 1, "vocal_coverage": 0.5}, {"index": 2, "vocal_coverage": 0.1}]
    assert perf.voiced_visual_indices(plan) == [1]
    note = perf.director_note([0], perf.voiced_visual_indices(plan))
    assert note.startswith("Cuts 0 are SINGING shots") and "Cuts 1 play while the vocal is sung" in note
    assert perf.director_note([0]) == perf.director_note([0], [])
    assert perf.director_note([], [1]) is None


def test_voice_window_matches_the_proven_cut():
    # Music video 16, cut 3: rendered from 8.407 s for 77 frames, 0.5 s cut away.
    a, b, frames, trim = perf.cut_audio_window(8.907, 12.896)
    assert (a, b, frames, trim) == (8.407, 13.196, 77, 0.5)


def test_voice_window_is_capped_at_one_pass():
    _, _, frames, _ = perf.cut_audio_window(10.0, 20.0)
    assert frames == 81


def test_lyric_lines_drop_tags():
    assert perf.lyric_lines("[Verse]\nHello there\n\n(guitar)\nGoodbye") == ["Hello there", "Goodbye"]


def test_lyric_words_follow_the_sung_time():
    spans = [(0.0, 10.0), (20.0, 30.0)]
    lines = ["one", "two", "three", "four"]
    assert perf.lyric_words_for(0.0, 4.0, spans, lines) == "one"
    assert perf.lyric_words_for(25.0, 30.0, spans, lines) == "four"
    assert perf.lyric_words_for(12.0, 18.0, spans, lines) == ""


# --- stock behavior unchanged ---------------------------------------------

def test_clip_hash_unchanged_for_clips_without_a_kind():
    # Digests computed with the code before singing cuts existed.
    clip = {"index": 3, "start": 8.907, "end": 12.896, "prompt": "Sage at the wheel", "seed": 7,
            "duration_seconds": None, "subject_ids": [82]}
    settings = {"i2v_model": "wan22-14b-i2v", "fps": 24, "width": 1920, "height": 1080,
                "interpolation_multiplier": 2}
    assert mvs.clip_input_hash(clip, settings, "style") == "9ae7dda6e098ce6f"
    assert mvs.clip_input_hash({"index": 0, "start": 0.0, "end": 2.0, "prompt": "x"}, {}, None) == "7329f2277de6a65c"
    # Turning the singer on does not touch a visual cut.
    assert mvs.clip_input_hash(clip, {**settings, "performance_enabled": True}, "style") == "9ae7dda6e098ce6f"


def test_singing_cut_hash_follows_the_stem_and_the_switch():
    clip = {"index": 1, "start": 1.0, "end": 3.0, "prompt": "p", "kind": "performance"}
    on = {"performance_enabled": True, "vocal_stem": {"song_signature": [1, 2]}}
    base = mvs.clip_input_hash(clip, on)
    assert base != mvs.clip_input_hash({**clip, "kind": "visual"}, on)
    assert base != mvs.clip_input_hash(clip, {**on, "performance_enabled": False})
    assert base != mvs.clip_input_hash(clip, {**on, "vocal_stem": {"song_signature": [1, 3]}})


def _fill_cmd(monkeypatch, src_fps=None, **kw):
    seen = {}

    class _Done:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(mvs, "probe_duration", lambda p: 4.0)
    monkeypatch.setattr(mvs, "probe_frame_rate", lambda p: src_fps)
    monkeypatch.setattr(mvs.subprocess, "run", lambda cmd, **k: seen.setdefault("cmd", cmd) and _Done())
    mvs.fill_clip_to_duration("in.mp4", 3.0, "out.mp4", fps=24, width=1920, height=1080, **kw)
    return seen["cmd"]


def test_fill_command_unchanged_without_a_trim(monkeypatch):
    assert _fill_cmd(monkeypatch) == [
        "ffmpeg", "-y", "-loglevel", "error", "-i", "in.mp4",
        "-filter_complex",
        "[0:v]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,"
        "setpts=1.0000*PTS,format=yuv420p[v]",
        "-map", "[v]", "-t", "3.0000", "-r", "24", "-an",
        "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", "-preset", "fast", "out.mp4",
    ]


def test_singing_fill_trims_the_preroll_and_never_slows(monkeypatch):
    cmd = _fill_cmd(monkeypatch, max_stretch=1.0, trim_start_s=0.5)
    assert cmd[4:8] == ["-ss", "0.5000", "-i", "in.mp4"]
    assert "setpts=1.0000*PTS" in cmd[cmd.index("-filter_complex") + 1]


def test_singing_fill_keeps_every_second_frame_of_a_48_fps_render(monkeypatch):
    # 16 fps interpolated 3x: every second frame is a 24 fps frame at its own time.
    cmd = _fill_cmd(monkeypatch, src_fps=48, max_stretch=1.0, trim_start_s=0.5)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert graph.startswith("[0:v]select='not(mod(n\\,2))',scale=")
    assert "settb=1/24,setpts=N*1,fps=24" in graph
    assert "*PTS" not in graph


def test_singing_fill_of_a_32_fps_render_is_timed_as_before(monkeypatch):
    # No whole number of 32 fps frames makes a 24 fps frame at the clip's own speed.
    cmd = _fill_cmd(monkeypatch, src_fps=32, max_stretch=1.0, trim_start_s=0.5)
    graph = cmd[cmd.index("-filter_complex") + 1]
    assert "setpts=1.0000*PTS" in graph and "select" not in graph
