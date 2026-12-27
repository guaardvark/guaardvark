"""tools/bin.py: takes laid on a song's bar lines. Placement runs on made-up bar lists; the beat
module listens to a generated click track; the edit is checked against tiny generated clips."""
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest

from cane import bin as B
from cane import beats
from cane.edit import prepare_edit
from cane.style import STYLES_DIR, load_style
from cane.timeline import Timeline

ROOT = Path(__file__).resolve().parent.parent
FPS = 30
BARS = [2.0 * i for i in range(30)]      # 120 BPM in 4/4: a bar line every 60 frames
TOTAL = 60.0


def takes(*durs, prefix="t"):
    return [B.Take(f"{prefix}{i:02d}.mp4", f"/bin/{prefix}{i:02d}.mp4", d) for i, d in enumerate(durs)]


def bar_frames(bars=BARS, total=TOTAL):
    return {int(round(b * FPS)) for b in bars} | {0, int(round(total * FPS))}


def test_cuts_sit_on_bar_lines_two_bars_apart():
    p = B.place(BARS, TOTAL, takes(*[5.0] * 20), fps=FPS)
    assert [c.start for c in p.cuts] == list(range(0, 1800, 120))
    assert all(c.frames == 120 and c.speed == 1.0 for c in p.cuts)
    assert p.off_bar == [] and p.too_short == []


@pytest.mark.parametrize("n", [1, 3, 4])
def test_bars_per_cut_sets_the_spacing(n):
    p = B.place(BARS, TOTAL, takes(*[9.0] * 40), fps=FPS, bars_per_cut=n)
    assert {c.frames for c in p.cuts[:-1]} == {60 * n}
    assert {c.start for c in p.cuts} <= bar_frames()


def test_cuts_cover_the_song_without_gap_or_overlap():
    pins = {"t03.mp4": 13.37, "t07.mp4": 40.0}
    p = B.place(BARS, 59.5, takes(1.2, 2.1, 3.9, 4.0, 4.4, 2.0, 6.5, 4.0, 9.0), fps=FPS, pins=pins, seed=3)
    assert p.cuts[0].start == 0
    for a, b in zip(p.cuts, p.cuts[1:]):
        assert a.end == b.start
    assert p.cuts[-1].end == p.total_frames == round(59.5 * FPS)
    assert all(c.frames > 0 for c in p.cuts)


def test_every_take_is_used_before_any_is_reused():
    bin_ = takes(*[4.5] * 7)
    p = B.place(BARS, TOTAL, bin_, fps=FPS, seed=5)
    names = [c.take.name for c in p.cuts]
    assert len(names) == 15
    assert sorted(names[:7]) == sorted(names[7:14]) == sorted(t.name for t in bin_)
    assert all(a != b for a, b in zip(names, names[1:]))


def test_takes_a_person_ordered_are_used_in_that_order():
    bin_ = takes(4.5, 4.5, 4.5)[::-1]   # t02, t01, t00
    order = lambda items, seed: [c.take.name for c in B.place(BARS, TOTAL, items, fps=FPS, seed=seed, ordered=True).cuts]  # noqa: E731
    assert order(bin_, 1)[:6] == ["t02.mp4", "t01.mp4", "t00.mp4", "t02.mp4", "t01.mp4", "t00.mp4"]
    assert order(bin_, 1) == order(bin_, 2)
    assert order(bin_[::-1], 1)[:3] == ["t00.mp4", "t01.mp4", "t02.mp4"]


def test_the_seed_decides_the_order():
    bin_ = takes(*[4.5] * 12)
    order = lambda seed: [c.take.name for c in B.place(BARS, TOTAL, bin_, fps=FPS, seed=seed).cuts]  # noqa: E731
    assert order(1) == order(1)
    assert order(1) != order(2)
    assert order(1) == [c.take.name for c in B.place(BARS, TOTAL, bin_[::-1], fps=FPS, seed=1).cuts]


def test_a_short_take_ends_on_a_bar_line_and_the_next_take_starts_there():
    # 3 s cannot reach the two-bar line at 4 s: it ends on the bar line at 2 s.
    p = B.place(BARS, TOTAL, takes(3.0, 9.0, 9.0, 9.0, 9.0, 9.0, 9.0, 9.0), fps=FPS, bars_per_cut=2, seed=0)
    short = next(c for c in p.cuts if c.take.name == "t00.mp4")
    assert short.frames == 60 and short.speed == 1.0
    after = p.cuts[p.cuts.index(short) + 1]
    assert after.start == short.end and after.end in bar_frames()
    assert after.frames == 180              # the bar the short take left, and its own two
    assert {c.start for c in p.cuts} <= bar_frames()
    for c in p.cuts:                        # nothing frozen or looped: no cut outlasts its take
        assert c.frames * c.speed <= c.take.dur * FPS + 1e-6


def test_a_take_a_few_frames_short_is_slowed_to_reach_the_bar_line():
    p = B.place(BARS, 8.0, takes(3.9, 3.9), fps=FPS)
    assert [c.frames for c in p.cuts] == [120, 120]
    for c in p.cuts:
        assert 1 - B.MAX_SLOW <= c.speed < 1.0
        assert c.frames * c.speed <= 3.9 * FPS
    assert [c.speed for c in B.place(BARS, 8.0, takes(3.9, 3.9), fps=FPS, max_slow=0).cuts] == [1.0] * 4


def test_takes_shorter_than_a_bar_are_left_out_and_named():
    p = B.place(BARS, TOTAL, takes(1.0, 5.0, 5.0), fps=FPS)
    assert p.too_short == ["t00.mp4"]
    assert "t00.mp4" not in {c.take.name for c in p.cuts}


def test_pinned_takes_start_exactly_on_their_time():
    pins = {"t01.mp4": 13.37, "t04.mp4": 30.0}
    p = B.place(BARS, TOTAL, takes(*[5.0] * 9), fps=FPS, pins=pins, seed=2)
    at = {c.take.name: c for c in p.cuts if c.pinned}
    assert at["t01.mp4"].start == round(13.37 * FPS) and at["t04.mp4"].start == 900
    assert all(c.speed == 1.0 for c in at.values())
    # A pinned take is never laid anywhere else.
    assert [c.take.name for c in p.cuts].count("t01.mp4") == 1
    assert not any(c.take.name in pins for c in p.cuts if not c.pinned)
    # It runs to a bar line, and the free takes around it stay on bar lines on their far side.
    assert at["t01.mp4"].end in bar_frames() and at["t04.mp4"].end in bar_frames()
    before = p.cuts[p.cuts.index(at["t01.mp4"]) - 1]
    assert before.end == at["t01.mp4"].start and before.start in bar_frames()


def test_a_pinned_take_gives_way_to_the_next_pin():
    p = B.place(BARS, TOTAL, takes(6.0, 6.0, 6.0), fps=FPS, pins={"t00.mp4": 10.0, "t01.mp4": 13.0})
    first = next(c for c in p.cuts if c.take.name == "t00.mp4")
    assert (first.start, first.end) == (300, 390)


def test_pin_errors_name_the_take():
    with pytest.raises(ValueError, match="nope.mp4"):
        B.place(BARS, TOTAL, takes(5.0), fps=FPS, pins={"nope.mp4": 1.0})
    with pytest.raises(ValueError, match="outside the song"):
        B.place(BARS, TOTAL, takes(5.0, 5.0), fps=FPS, pins={"t00.mp4": 61.0})
    with pytest.raises(ValueError, match="same frame"):
        B.place(BARS, TOTAL, takes(5.0, 5.0, 5.0), fps=FPS, pins={"t00.mp4": 4.0, "t01.mp4": 4.0})


def test_bar_lines_carry_on_through_an_outro_the_tracker_left_empty():
    p = B.place(BARS[:20], TOTAL, takes(*[5.0] * 20), fps=FPS)     # bars heard only up to 38 s
    assert [c.start for c in p.cuts] == list(range(0, 1800, 120))


def test_uneven_bars_do_not_drift():
    bars = [0.31 + 1.9837 * i for i in range(40)]
    total = 80.0
    p = B.place(bars, total, takes(*[4.2] * 30), fps=FPS)
    lines = bar_frames(bars, total)
    assert {c.start for c in p.cuts} <= lines
    assert sum(c.frames for c in p.cuts) == p.total_frames == 2400


@pytest.fixture
def walkthrough():
    return load_style(STYLES_DIR / "walkthrough.json")


def test_the_edit_keeps_the_placement_frame_for_frame(walkthrough):
    pins = {"t02.mp4": 13.37}
    p = B.place(BARS, 59.97, takes(3.9, 4.4, 6.0, 2.0, 4.0, 8.0), fps=FPS, pins=pins, seed=4)
    edit = B.build_edit(p, "/music/song.wav", walkthrough, provenance={"seed": 4})
    tl = Timeline(walkthrough, edit)
    assert [s.start for s in tl.shots] == [c.start for c in p.cuts]
    assert tl.total_frames == p.total_frames == round(59.97 * FPS)
    assert edit["audio"]["bed"]["path"] == "/music/song.wav" and edit["layout"] == [1920, 1080]
    assert [s.spec.get("speed", 1.0) for s in tl.shots] == [c.speed for c in p.cuts]
    assert [c["frame"] for c in edit["provenance"]["cuts"]] == [c.start for c in p.cuts]


def test_build_edit_refuses_an_export_at_another_frame_rate():
    car_wash = load_style(STYLES_DIR / "car-wash-infomercial.json")
    p = B.place(BARS, TOTAL, takes(*[5.0] * 4), fps=FPS)
    with pytest.raises(ValueError, match="60"):
        B.build_edit(p, "song.wav", car_wash, export="short-4k60")
    assert B.export_fps(car_wash, "short-1080p30") == ("short-1080p30", 30)


def test_an_edit_can_keep_a_frame_of_its_own(walkthrough):
    """Footage cut at its own size and rate: the export is an object, encoded like a preset."""
    own = {"like": "episode-1080p30", "w": 832, "h": 480, "fps": 16}
    assert B.export_fps(walkthrough, own) == ("episode-1080p30", 16)
    p = B.place(BARS, TOTAL, takes(*[5.0] * 4), fps=16)
    edit = B.build_edit(p, "song.wav", walkthrough, export=own)
    assert edit["export"] == own and edit["export"] is not own and edit["layout"] == [832, 480]
    tl = Timeline(walkthrough, edit)
    assert (tl.W, tl.H, tl.fps, tl.total_frames) == (832, 480, 16, 960)
    with pytest.raises(ValueError, match="16 fps"):
        B.build_edit(p, "song.wav", walkthrough, export={**own, "fps": 24})
    with pytest.raises(ValueError, match="not one of"):
        B.export_fps(walkthrough, {**own, "like": "cinema-8k"})


# --------------------------------------------------------------------------- generated media

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg not installed")


def click_track(path: Path, *, bpm: float = 120.0, seconds: float = 16.0, sr: int = 22050, first: float = 0.5) -> list:
    """A click on every beat, lower and louder on the first of each four, over a held chord that
    changes with the bar. Returns the downbeat times."""
    n = int(seconds * sr)
    samples = [0.0] * n
    beat, k, downs = 60.0 / bpm, 0, []
    roots = (220.0, 174.61, 261.63, 196.0)
    while first + k * beat < seconds - 0.1:
        t0 = first + k * beat
        down = k % 4 == 0
        if down:
            downs.append(t0)
            root = roots[(k // 4) % len(roots)]
            for i in range(int(4 * beat * sr)):
                j = int(t0 * sr) + i
                if j < n:
                    samples[j] += 0.12 * (math.sin(2 * math.pi * root * i / sr) + math.sin(3 * math.pi * root * i / sr))
        freq, amp = (110.0, 0.9) if down else (1760.0, 0.35)
        for i in range(int(0.06 * sr)):
            j = int(t0 * sr) + i
            if j < n:
                samples[j] += amp * math.sin(2 * math.pi * freq * i / sr) * math.exp(-i / (0.012 * sr))
        k += 1
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1.0, min(1.0, s)) * 32000)) for s in samples))
    return downs


def test_beats_finds_the_tempo_and_bar_lines_of_a_click_track(tmp_path):
    pytest.importorskip("librosa")
    downs = click_track(tmp_path / "click.wav")
    heard = beats.analyse(tmp_path / "click.wav")
    assert heard["duration"] == pytest.approx(16.0, abs=0.01)
    assert heard["tempo"] == pytest.approx(120.0, abs=2.0)
    assert len(heard["bars"]) >= 6
    for bar in heard["bars"]:
        assert min(abs(bar - d) for d in downs) < 0.07
    steps = [b - a for a, b in zip(heard["bars"], heard["bars"][1:])]
    assert all(abs(s - 2.0) < 0.07 for s in steps)


def test_downbeat_phase_follows_bass_and_harmony():
    low = [0.1, 0.2, 2.0, 0.1] * 6
    change = [0.0, 0.1, 1.0, 0.0] * 6
    assert beats.downbeat_phase(low, change, 4) == 2
    assert beats.downbeat_phase([1.0, 1.0], [0.0, 0.0], 4) == 0


@pytest.fixture
def tiny_bin(tmp_path):
    """Four takes of different lengths in a folder, one more in a subfolder, and a song."""
    folder = tmp_path / "takes"
    (folder / "superseded").mkdir(parents=True)
    spec = {"a.mp4": 2.5, "b.mp4": 4.5, "c.mp4": 4.5, "d.mp4": 6.0, "superseded/old.mp4": 4.5}
    for name, dur in spec.items():
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=160x90:r=24:d={dur}",
                        "-pix_fmt", "yuv420p", str(folder / name)], check=True)
    (folder / "notes.txt").write_text("not a take")
    click_track(tmp_path / "song.wav", seconds=12.0)
    return tmp_path


@needs_ffmpeg
def test_scan_reads_only_the_videos_directly_in_the_folder(tiny_bin):
    found = B.scan_takes(tiny_bin / "takes")
    assert [t.name for t in found] == ["a.mp4", "b.mp4", "c.mp4", "d.mp4"]
    assert [round(t.dur, 1) for t in found] == [2.5, 4.5, 4.5, 6.0]


@needs_ffmpeg
def test_scan_takes_listed_files_in_the_order_listed(tiny_bin):
    folder = tiny_bin / "takes"
    found = B.scan_takes([folder / "d.mp4", str(folder / "superseded" / "old.mp4"), folder / "a.mp4"])
    assert [t.name for t in found] == ["d.mp4", "old.mp4", "a.mp4"]
    assert [round(t.dur, 1) for t in found] == [6.0, 4.5, 2.5]
    assert found[1].path == str((folder / "superseded" / "old.mp4").resolve())
    with pytest.raises(ValueError, match="gone.mp4 does not exist"):
        B.scan_takes([folder / "a.mp4", folder / "gone.mp4"])
    with pytest.raises(ValueError, match="notes.txt is not a video file"):
        B.scan_takes([folder / "notes.txt"])
    assert B.scan_takes([]) == []


@needs_ffmpeg
def test_a_file_with_no_length_is_a_failed_probe_not_a_missing_key(tiny_bin):
    """ffprobe opens a still image saved under a video's name and reports no duration for it."""
    still = tiny_bin / "takes" / "poster.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=1", "-frames:v", "1",
                    "-f", "image2", "-c:v", "png", str(still)], check=True)
    with pytest.raises(RuntimeError, match="ffprobe failed on .*poster.mp4: it reports no length"):
        B.probe_duration(still)
    with pytest.raises(RuntimeError, match="poster.mp4"):
        B.scan_takes(tiny_bin / "takes")


@needs_ffmpeg
def test_the_edit_passes_the_packs_own_check_with_real_files(tiny_bin, walkthrough):
    found = B.scan_takes(tiny_bin / "takes")
    p = B.place([0.5, 2.5, 4.5, 6.5, 8.5, 10.5], 12.0, found, fps=FPS, pins={"d.mp4": 4.5})
    edit = B.build_edit(p, tiny_bin / "song.wav", walkthrough)
    prepared, style, warnings = prepare_edit(edit, base=tiny_bin)
    assert warnings == [] and style["gx_style"]["id"] == "walkthrough"
    assert Timeline(style, prepared).total_frames == 360


def _pack_python():
    try:
        import skia  # noqa: F401
        return sys.executable
    except ImportError:
        exe = os.environ.get("CANE_PACK_PYTHON") or str(ROOT / ".venv" / "bin" / "python")
        return exe if Path(exe).is_file() else None


@needs_ffmpeg
def test_the_tool_writes_the_edit_and_the_shotcut_project(tiny_bin):
    """The whole tool; the project writer needs the pack's own Python (skia)."""
    pytest.importorskip("librosa")
    if _pack_python() is None:
        pytest.skip("no Python with skia: the pack's .venv is not installed (or set CANE_PACK_PYTHON)")
    (tiny_bin / "pins.json").write_text(json.dumps({"d.mp4": 4.5}))
    out = tiny_bin / "out"
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "bin.py"), str(tiny_bin / "song.wav"),
                        str(tiny_bin / "takes"), "-o", str(out), "--pins", str(tiny_bin / "pins.json"), "--seed", "1"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    report = json.loads(r.stdout.strip().splitlines()[-1])
    edit = json.loads((out / "bin.edit.json").read_text())
    assert report["pinned"] == 1 and report["seconds"] == pytest.approx(12.0, abs=1 / FPS)
    pinned = [c for c in edit["provenance"]["cuts"] if c["pinned"]]
    assert [(c["take"], c["frame"]) for c in pinned] == [("d.mp4", 135)]
    mlt = (out / "project.mlt").read_text()
    assert mlt.count("<entry ") == len(edit["shots"]) + 2     # shots, the black background, the song
    # The cut comes from the arranger, which leaves its plan beside the edit.
    plan = json.loads((out / "plan.json").read_text())
    assert plan["ok"] and len(plan["cuts"]) == report["cuts"] == len(edit["shots"])
    assert edit["provenance"]["from"] == "cane.arrange" and not (out / "edit.json").exists()
    assert str(tiny_bin / "song.wav") in mlt and "old.mp4" not in mlt
