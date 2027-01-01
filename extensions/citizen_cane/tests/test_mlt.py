"""cane.mlt: the Shotcut project, written for real, parsed back as XML, and loaded and rendered by
melt (the system one and the one bundled with Shotcut, whichever are installed)."""
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

pytestmark = pytest.mark.render
skia = pytest.importorskip("skia")
np = pytest.importorskip("numpy")

from cane import config, mlt, service  # noqa: E402
from cane import render as R  # noqa: E402
from cane.style import ASSETS_DIR  # noqa: E402

from conftest import decode, ffprobe, level_db  # noqa: E402

TITLE = {"preset": "title", "text": "HI", "at": 0.2, "until": 0.8}
MELTS = sorted({m for m in (shutil.which("melt"), shutil.which(config.load({}).melt)) if m})


@pytest.fixture
def project(tiny_style, tmp_path):
    """Write an edit's project (with its real lettering clips) and hand back the parsed XML."""
    def make(edit, export=None, style=None, **kw):
        style = style or tiny_style
        plan = R.Plan(style, edit, export=export)
        rows = R.render_alpha_clips(style, edit, tmp_path / "alpha", workers=2, plan=plan)
        path = tmp_path / f"{edit['name']}.mlt"
        info = mlt.write_project(style, edit, path, rows, plan=plan, **kw)
        return Project(ET.parse(path).getroot(), info, rows, plan, path)
    return make


class Project:
    def __init__(self, root, info, rows, plan, path):
        self.root, self.info, self.rows, self.plan, self.path = root, info, rows, plan, path

    def node(self, tag, id_):
        return next(e for e in self.root.iter(tag) if e.get("id") == id_)

    def tracks(self):
        return [(t.get("producer"), t.get("hide")) for t in self.root.find("tractor/multitrack")]

    def placed(self, playlist):
        """(producer, first timeline frame, in, out) for every clip on a track."""
        out, at = [], 0
        for child in self.node("playlist", playlist):
            if child.tag == "blank":
                at += int(child.get("length"))
            elif child.tag == "entry":
                i, o = int(child.get("in")), int(child.get("out"))
                out.append((child.get("producer"), at, i, o))
                at += o - i + 1
        return out

    def length(self, playlist):
        return sum(int(c.get("length")) if c.tag == "blank" else int(c.get("out")) - int(c.get("in")) + 1
                   for c in self.node("playlist", playlist) if c.tag in ("blank", "entry"))


def props(el):
    return {p.get("name"): p.text for p in el.findall("property")}


def filters(producer, service_name):
    return [f for f in producer.findall("filter") if props(f)["mlt_service"] == service_name]


def rect_keys(text):
    """[(frame, eased, (x, y, w, h))] from an affine rect property."""
    keys = []
    for part in text.split(";"):
        frame, _, value = part.partition("=")
        x, y, w, h, opacity = (float(v) for v in value.split())
        assert opacity == 1
        keys.append((int(frame.rstrip("$")), frame.endswith("$"), (x, y, w, h)))
    return keys


def shown(rect, W, H, sw):
    """The source box an output rect puts on screen: the inverse of placing the source at that rect."""
    x, y, w, h = rect
    f = w / sw
    return (-x / f, -y / f, (W - x) / f, (H - y) / f)


# --------------------------------------------------------------------------- packing

def test_clips_pack_onto_as_few_tracks_as_hold_them():
    clips = [{"in_f": 0, "frames": 10, "n": "a"}, {"in_f": 5, "frames": 10, "n": "b"},
             {"in_f": 10, "frames": 5, "n": "c"}, {"in_f": 15, "frames": 5, "n": "d"},
             {"in_f": 12, "frames": 20, "n": "e"}]
    assert [[c["n"] for c in t] for t in mlt._pack(clips)] == [["a", "c", "d"], ["b"], ["e"]]
    assert mlt._pack([]) == []


def test_a_track_is_its_clips_with_the_gaps_between_them():
    assert mlt._timeline([("b", 30, 0, 5), ("a", 10, 2, 8)]) == [(None, 0, 10), ("a", 2, 8), (None, 0, 12), ("b", 0, 5)]
    assert mlt._timeline([("a", 0, 0, 5), ("b", 5, 0, 5)]) == [("a", 0, 5), ("b", 0, 5)]


# --------------------------------------------------------------------------- the document

def test_the_project_carries_the_exports_profile_and_length(project, tiny_edit):
    p = project(tiny_edit(("ramp.mov", 1.5), ("red.mov", 1.0)))
    assert p.path.read_text().startswith('<?xml version="1.0" encoding="utf-8"?>\n<mlt ')
    assert (p.root.get("title"), p.root.get("LC_NUMERIC"), p.root.get("producer")) == ("t", "C", "main_bin")
    profile = p.root.find("profile").attrib
    assert (profile["width"], profile["height"], profile["frame_rate_num"], profile["frame_rate_den"]) == ("180", "320", "30", "1")
    assert (profile["progressive"], profile["sample_aspect_num"], profile["sample_aspect_den"]) == ("1", "1", "1")
    tractor = p.root.find("tractor")
    assert (tractor.get("in"), tractor.get("out")) == ("0", "74")
    assert props(tractor)["shotcut"] == "1"
    black = p.node("producer", "black")
    assert (black.get("out"), props(black)["length"], props(black)["mlt_service"]) == ("74", "75", "color")
    assert p.info == {"path": str(p.path), "frames": 75, "video_tracks": 1, "audio_tracks": 0,
                      "shots": [{"shot": 0, "keys": "eased pair", "max_dev_px": 0.0},
                                {"shot": 1, "keys": "eased pair", "max_dev_px": 0.0}]}


def test_the_export_can_be_chosen_when_writing(project, tiny_edit):
    p = project(tiny_edit(("ramp.mov", 1.0)), export="tiny60")
    assert p.root.find("profile").get("frame_rate_num") == "60"
    assert p.root.find("tractor").get("out") == "59" and p.placed("v1") == [("shot00", 0, 0, 59)]


def test_tracks_run_background_shots_lettering_flash_then_audio(project, tiny_edit, media):
    edit = tiny_edit(("ramp.mov", 2.0), overlays=[TITLE, {**TITLE, "text": "YO", "at": 0.5, "until": 1.0}],
                     flashes=[1.0], audio={"bed": {"path": str(media / "tone.wav")},
                                           "stings": [{"cue": "pop", "at": 0.5}, {"cue": "slam", "at": 0.6}]})
    p = project(edit)
    assert p.tracks() == [("background", None), ("v1", None), ("v2", None), ("v3", None), ("flash", None),
                          ("a1", "video"), ("a2", "video"), ("a3", "video")]
    assert (p.info["video_tracks"], p.info["audio_tracks"]) == (4, 3)
    names = {pl.get("id"): props(pl) for pl in p.root.findall("playlist") if pl.get("id") != "main_bin"}
    assert [names[t]["shotcut:name"] for t, _ in p.tracks()] == [
        "background", "V1", "V2 lettering", "V3 lettering", "flash", "A1 music", "A2 stings", "A3 stings"]
    assert all("shotcut:video" in names[t] for t in ("background", "v1", "v2", "v3", "flash"))
    assert all("shotcut:audio" in names[t] for t in ("a1", "a2", "a3"))
    # Every track is mixed into the background; only picture tracks are blended.
    by_service = {}
    for tr in p.root.findall("tractor/transition"):
        pr = props(tr)
        assert pr["a_track"] == "0"
        by_service.setdefault(pr["mlt_service"], []).append(int(pr["b_track"]))
    assert by_service == {"mix": [1, 2, 3, 4, 5, 6, 7], "frei0r.cairoblend": [1, 2, 3, 4]}
    for playlist in ("background", "v1", "a1"):
        assert p.length(playlist) == 60
    assert all(p.length(t) <= 60 for t, _ in p.tracks())


# --------------------------------------------------------------------------- V1: shots

def test_each_shot_is_an_entry_with_its_in_and_out_point(project, tiny_edit, media):
    edit = tiny_edit({"src": str(media / "ramp.mov"), "dur": 1.0, "from": 0.5},
                     {"src": str(media / "ramp.mov"), "dur": 1.0, "from": 0.5, "speed": 2.0},
                     {"kind": "still", "src": str(media / "card.png"), "dur": 0.5},
                     ("red.mov", 0.2))
    p = project(edit)
    assert p.placed("v1") == [("shot00", 0, 15, 44), ("shot01", 30, 8, 37), ("shot02", 60, 0, 14), ("shot03", 75, 0, 5)]
    plain, fast, still = (p.node("producer", f"shot0{i}") for i in range(3))
    # melt adds a producer's own in to the entry's, so the producers carry none.
    assert all(s.get("in") is None and s.get("out") is None for s in (plain, fast, still))
    assert props(plain)["mlt_service"] == "avformat" and props(plain)["resource"] == str(media / "ramp.mov")
    assert props(plain)["audio_index"] == "-1" and props(plain)["shotcut:caption"] == "ramp.mov"
    assert props(still)["resource"] == str(media / "card.png")
    f = props(fast)
    assert (f["mlt_service"], f["warp_speed"], f["warp_resource"]) == ("timewarp", "2.0", str(media / "ramp.mov"))
    assert f["resource"] == f"2.0:{media / 'ramp.mov'}" and f["warp_pitch"] == "0"


def test_the_framing_filter_spans_the_shots_source_range(project, tiny_edit, media):
    p = project(tiny_edit({"src": str(media / "ramp.mov"), "dur": 1.0, "from": 0.5}))
    affine = filters(p.node("producer", "shot00"), "affine")[0]
    assert (affine.get("in"), affine.get("out")) == ("15", "44")
    pr = props(affine)
    assert pr["shotcut:filter"] == "affineSizePosition"
    assert (pr["transition.fill"], pr["transition.distort"]) == ("1", "0")


def test_a_shot_that_fills_the_frame_unmoved_has_the_frame_as_its_rect(project, tiny_edit):
    p = project(tiny_edit(("ramp.mov", 1.0)), export="tiny-wide")   # 16:9 into 16:9
    keys = rect_keys(props(filters(p.node("producer", "shot00"), "affine")[0])["transition.rect"])
    assert keys == [(0, True, (0, 0, 320, 180)), (29, False, (0, 0, 320, 180))]


def test_a_centred_punch_in_is_two_eased_keys(project, tiny_edit, media):
    def keys(ease):
        cam = {"from": [0.5, 0.5, 1.0], "to": [0.5, 0.5, 2.0], **({"ease": ease} if ease else {})}
        p = project(tiny_edit({"src": str(media / "ramp.mov"), "dur": 1.0, "cam": cam}), export="tiny-wide")
        return rect_keys(props(filters(p.node("producer", "shot00"), "affine")[0])["transition.rect"]), p.info["shots"][0]
    smooth, note = keys(None)
    assert smooth == [(0, True, (0, 0, 320, 180)), (29, False, (-160, -90, 640, 360))]   # "$=": smooth
    assert note["keys"] == "eased pair" and note["max_dev_px"] <= mlt.PAIR_TOLERANCE_PX
    linear, _ = keys("linear")
    assert linear == [(0, False, (0, 0, 320, 180)), (29, False, (-160, -90, 640, 360))]


@pytest.mark.parametrize("cam, why", [
    ({"from": [0.0, 0.5, 2.0], "to": [1.0, 0.5, 2.0]}, "a pan held against the source's edges"),
    ({"from": [0.5, 0.5, 1.0], "to": [0.5, 0.5, 2.0], "ease": "cubic-out"}, "an ease Shotcut has no key for"),
])
def test_moves_two_keys_cannot_follow_get_a_key_on_every_frame(project, tiny_edit, media, cam, why):
    p = project(tiny_edit({"src": str(media / "ramp.mov"), "dur": 1.0, "cam": cam}), export="tiny-wide")
    keys = rect_keys(props(filters(p.node("producer", "shot00"), "affine")[0])["transition.rect"])
    assert [k[0] for k in keys] == list(range(30)) and not any(k[1] for k in keys), why
    assert p.info["shots"][0]["keys"] == "per-frame"
    shot = p.plan.timeline.shots[0]
    for frame, _, rect in keys:   # each key shows exactly the crop the direct render draws
        assert shown(rect, 320, 180, 64) == pytest.approx(p.plan.timeline.box(shot, frame, 64, 36), abs=0.01)


def test_a_shake_is_keyed_frame_by_frame_and_moves_the_picture(project, tiny_edit, media):
    cam = {"from": [0.5, 0.5, 2.0]}
    edit = tiny_edit({"src": str(media / "ramp.mov"), "dur": 1.0, "cam": cam}, shakes=[0.5])
    p = project(edit, export="tiny-wide")
    keys = rect_keys(props(filters(p.node("producer", "shot00"), "affine")[0])["transition.rect"])
    assert len(keys) == 30
    still = (-160, -90, 640, 360)
    moved = [k[0] for k in keys if k[2] != pytest.approx(still)]
    assert moved and set(moved) <= {15, 16, 17} and 15 in moved         # 0.1 s from the hit at 0.5 s
    assert all(k[2][2:] == pytest.approx((640, 360)) for k in keys)       # it moves, it does not zoom
    calm = project(tiny_edit({"src": str(media / "ramp.mov"), "dur": 1.0, "cam": cam}), export="tiny-wide")
    assert calm.info["shots"][0]["keys"] == "eased pair"


def test_only_upscaled_shots_get_the_unsharp_mask(project, tiny_edit):
    p = project(tiny_edit(("tall.mov", 0.5), ("red.mov", 0.5)), export="tiny-wide")
    # tall.mov is 90 px wide in a 320 px frame; red.mov is the frame's own size.
    up, native = p.node("producer", "shot00"), p.node("producer", "shot01")
    assert len(filters(native, "avfilter.unsharp")) == 0
    unsharp = filters(up, "avfilter.unsharp")[0]
    assert (unsharp.get("in"), unsharp.get("out")) == ("0", "14")
    pr = props(unsharp)
    assert float(pr["av.luma_amount"]) == R.SHARPEN["amount"] == float(pr["av.chroma_amount"])
    assert int(pr["av.luma_msize_x"]) % 2 == 1 and pr["av.luma_msize_x"] == pr["av.luma_msize_y"]


def test_panel_layouts_are_refused_for_now(tiny_style, tiny_edit, media, tmp_path):
    shot = {"kind": "single", "dur": 0.2, "panels": [{"src": str(media / "tall.mov")}]}
    with pytest.raises(NotImplementedError, match="panel layouts"):
        mlt.write_project(tiny_style, tiny_edit(shot), tmp_path / "t.mlt", [], export="tiny-wide")


# --------------------------------------------------------------------------- lettering and flashes

def test_lettering_clips_sit_at_their_frames_and_never_overlap_on_a_track(project, tiny_edit, media):
    edit = tiny_edit(("red.mov", 0.5), {"src": str(media / "ramp.mov"), "dur": 1.5, "speed": 2.0, "ff": [[0.0, 3.0]]},
                     overlays=[{**TITLE, "at": 0.2, "until": 0.5}, {**TITLE, "text": "YO", "at": 0.4, "until": 0.9},
                               {"preset": "stamp", "text": "OK", "at": 1.0, "until": 1.4}])
    p = project(edit)
    by_id = {Path(r["path"]).stem: r for r in p.rows}
    assert len(by_id) == 4
    placed = {}
    for track, _ in p.tracks():
        if track in ("v2", "v3", "v4"):
            clips = p.placed(track)
            for (_, at, i, o), (_, later, _, _) in zip(clips, clips[1:]):
                assert at + (o - i + 1) <= later
            for name, at, i, o in clips:
                placed[name] = (track, at, i, o)
    assert {n: (at, i, o) for n, (_, at, i, o) in placed.items()} == {
        n: (r["in_f"], 0, r["frames"] - 1) for n, r in by_id.items()}
    assert placed["t_ov00_title"][0] != placed["t_ov01_title"][0]          # they overlap in time
    assert placed["t_ov00_title"][0] != placed["t_shot01_ff"][0] or placed["t_ov01_title"][0] != placed["t_shot01_ff"][0]
    assert [t for t, _ in p.tracks()] == ["background", "v1", "v2", "v3", "v4"][:2 + len({v[0] for v in placed.values()})]
    for name, row in by_id.items():
        pr = props(p.node("producer", name))
        assert (pr["resource"], pr["mlt_service"]) == (row["path"], "avformat")
        assert pr["shotcut:caption"] == f"{row['preset']} ({row['kind']})"


@pytest.mark.parametrize("export, hit, each", [("tiny", 1.0, 1), ("tiny", 1.5, 1), ("tiny", 0.7, 1), ("tiny60", 1.0, 2)])
def test_a_flash_is_three_white_clips_stepping_down(project, tiny_edit, export, hit, each):
    p = project(tiny_edit(("ramp.mov", 2.0), flashes=[hit]), export=export)
    first = round(hit * p.plan.fps)
    assert p.placed("flash") == [("flash0_0", first, 0, each - 1), ("flash0_1", first + each, 0, each - 1),
                                 ("flash0_2", first + 2 * each, 0, each - 1)]
    assert [props(p.node("producer", f"flash0_{i}"))["resource"] for i in range(3)] == [
        "#d9ffffff", "#80ffffff", "#33ffffff"]                           # white at 0.85, 0.5 and 0.2
    assert props(p.node("producer", "flash0_0"))["mlt_service"] == "color"
    assert p.tracks()[-1] == ("flash", None)


def test_no_flashes_no_flash_track(project, tiny_edit):
    assert [t for t, _ in project(tiny_edit(("ramp.mov", 1.0))).tracks()] == ["background", "v1"]


def test_a_flash_at_or_after_the_end_never_lengthens_the_project(project, tiny_edit):
    p = project(tiny_edit(("ramp.mov", 1.0), flashes=[29 / 30, 2.0]))
    assert p.placed("flash") == [("flash0_0", 29, 0, 0)]
    assert p.length("flash") == 30


# --------------------------------------------------------------------------- audio

def test_the_bed_runs_under_the_whole_video_at_the_styles_music_gain(project, tiny_edit, media, tiny_style):
    p = project(tiny_edit(("ramp.mov", 2.0), audio={"bed": {"path": str(media / "tone.wav")}}), master_gain_db=1.5)
    bed = p.node("producer", "bed")
    assert props(bed)["resource"] == str(media / "tone.wav") and props(bed)["video_index"] == "-1"
    assert p.placed("a1") == [("bed", 0, 0, 59)]
    music = tiny_style["gx_style"]["audio"]["music_gain_db"]
    assert props(filters(bed, "volume")[0])["level"] == f"0={music + 1.5:.2f}"


def test_the_beds_fade_is_keyed_from_its_own_in_point(project, tiny_edit, media):
    """Keys count from the filter's in; the bed starts 2 s into its file, so the filter must too."""
    bed = {"path": str(media / "tone.wav"), "from": 2.0, "fade_out_at": 1.0, "fade_out": 0.5}
    p = project(tiny_edit(("ramp.mov", 2.0), audio={"bed": bed}))
    assert p.placed("a1") == [("bed", 0, 60, 119)]
    volume = filters(p.node("producer", "bed"), "volume")[0]
    assert (volume.get("in"), volume.get("out")) == ("60", "119")
    assert props(volume)["level"] == "0=-3.00;30=-3.00;45=-60"


def test_the_fade_length_defaults_to_the_styles(project, tiny_edit, media):
    p = project(tiny_edit(("ramp.mov", 2.0), audio={"bed": {"path": str(media / "tone.wav"), "fade_out_at": 1.0}}))
    assert props(filters(p.node("producer", "bed"), "volume")[0])["level"].endswith(";30=-3.00;45=-60")   # 500 ms


def test_stings_sit_at_their_cues_with_their_gain(project, tiny_edit, tiny_style):
    stings = [{"cue": "pop", "at": 0.5}, {"cue": "slam", "at": 0.6, "gain_db": -9}, {"cue": "open", "at": 1.7}]
    p = project(tiny_edit(("ramp.mov", 2.0), audio={"stings": stings}), master_gain_db=2.0)
    files = tiny_style["gx_style"]["audio"]["stings"]["set"]
    pop, slam, horn = (p.node("producer", n) for n in ("sting00_pop", "sting01_slam", "sting02_open"))
    assert props(pop)["resource"] == str(ASSETS_DIR / "stings" / files["pop"])
    assert props(pop)["video_index"] == "-1"
    assert [props(filters(s, "volume")[0])["level"] for s in (pop, slam, horn)] == ["-2.00", "-7.00", "-2.00"]
    assert [t for t, _ in p.tracks()] == ["background", "v1", "a2", "a3"]      # A1 is kept for the bed
    placed = {name: (track, at, i, o) for track in ("a2", "a3") for name, at, i, o in p.placed(track)}
    assert {n: v[1] for n, v in placed.items()} == {"sting00_pop": 15, "sting01_slam": 18, "sting02_open": 51}
    assert placed["sting00_pop"][0] != placed["sting01_slam"][0]               # they overlap
    assert placed["sting02_open"][0] == placed["sting01_slam"][0]              # and this one fits after the slam
    pop_frames = max(1, int(R.probe_duration(ASSETS_DIR / "stings" / files["pop"]) * 30))
    assert placed["sting00_pop"][2:] == (0, min(pop_frames, 45) - 1)
    assert placed["sting02_open"][2:] == (0, 8)                                # cut where the video ends


def test_a_sting_at_or_after_the_end_is_left_out(project, tiny_edit, media):
    """It would never be heard, and melt renders as long as its longest track."""
    edit = tiny_edit(("ramp.mov", 1.0), audio={"bed": {"path": str(media / "tone.wav")},
                                               "stings": [{"cue": "pop", "at": 0.5}, {"cue": "open", "at": 1.0},
                                                          {"cue": "slam", "at": 1.5}]})
    p = project(edit)
    assert [e.get("id") for e in p.root.findall("producer") if e.get("id").startswith("sting")] == ["sting00_pop"]
    assert [t for t, _ in p.tracks()] == ["background", "v1", "a1", "a2"]
    for entry in p.root.iter("entry"):
        assert 0 <= int(entry.get("in")) <= int(entry.get("out"))
    assert all(p.length(t) <= 30 for t, _ in p.tracks())


def test_the_master_carries_the_styles_peak_limiter(project, tiny_edit, tiny_style):
    p = project(tiny_edit(("ramp.mov", 0.5)))
    limiter = [f for f in p.root.findall("tractor/filter") if props(f)["mlt_service"] == "avfilter.alimiter"]
    peak = tiny_style["gx_style"]["audio"]["peak_db"]
    assert len(limiter) == 1 and float(props(limiter[0])["av.limit"]) == pytest.approx(10 ** (peak / 20), abs=1e-4)
    del tiny_style["gx_style"]["audio"]["peak_db"]
    assert project(tiny_edit(("ramp.mov", 0.5))).root.findall("tractor/filter") == []


# --------------------------------------------------------------------------- melt

def needs(melt):
    if not melt:
        pytest.skip("melt is not installed")


@pytest.fixture(params=MELTS or [None], ids=lambda m: "none" if m is None else Path(m).parent.name or m)
def melt(request):
    needs(request.param)
    return request.param


def rendered(edit, style, out, melt):
    """The project melt renders and the direct render of the same edit, as frames."""
    cfg = config.load({"CANE_MELT": melt, "CANE_OUT": str(out)})
    result = service.project(edit, style, out / "project", melt_render=True, workers=2, cfg=cfg)
    direct = service.render(edit, style, out / "direct", workers=2)
    size = result["size"]
    return result, direct, decode(result["out"], *size).astype(int), decode(direct["out"], *size).astype(int)


def test_melt_loads_the_project_at_its_full_length(project, tiny_edit, media, melt):
    edit = tiny_edit(("ramp.mov", 1.0), ("tall.mov", 0.5), overlays=[TITLE], flashes=[1.0],
                     audio={"bed": {"path": str(media / "tone.wav")}, "stings": [{"cue": "pop", "at": 0.5}]})
    p = project(edit)
    r = subprocess.run([melt, str(p.path), "-consumer", "xml"], capture_output=True, text=True, timeout=120,
                       env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert r.returncode == 0, r.stderr[-800:]
    loaded = ET.fromstring(r.stdout)
    profile = loaded.find("profile").attrib
    assert (profile["width"], profile["height"], profile["frame_rate_num"]) == ("180", "320", "30")
    tractor = next(e for e in loaded.iter("producer") if props(e).get("resource") == str(p.path))
    assert (tractor.get("in"), tractor.get("out"), props(tractor)["length"]) == ("0", "44", "45")


def test_melt_shows_the_same_source_frames_as_the_direct_render(tiny_style, tiny_edit, media, tmp_path, melt):
    """In-points, a speed change and a held still: the grey level of ramp.mov names the source frame."""
    edit = tiny_edit({"src": str(media / "ramp.mov"), "dur": 0.5, "from": 1.0},
                     {"kind": "still", "src": str(media / "card.png"), "dur": 0.5},
                     {"src": str(media / "ramp.mov"), "dur": 0.5, "from": 2.0, "speed": 2.0},
                     overlays=[{"preset": "title", "text": "HI", "at": 0.1, "until": 0.4, "y": 300}], flashes=[1.0],
                     export="tiny-wide", layout=[1920, 1080])
    result, direct, m, d = rendered(edit, tiny_style, tmp_path, melt)
    assert result["melt"] == melt and result["frames"] == len(m) == len(d) == 45
    corner_m, corner_d = m[:, 170, 10], d[:, 170, 10]          # clear of the lettering
    assert np.abs(corner_m - corner_d)[[*range(0, 15), *range(30, 45)]].max() <= 6   # footage and flash agree
    assert [int(v) // 2 for v in corner_d[:15, 0]] == pytest.approx(list(range(30, 45)), abs=2)
    # The still holds for its whole shot. melt reads a PNG's colours a little differently (20, 254, 7 for pure green),
    # and some ffmpeg builds decode the direct render's green as 254.
    assert (np.abs(corner_m[15:30] - (0, 255, 0)) <= 30).all() and (np.abs(corner_d[15:30] - (0, 255, 0)) <= 2).all()
    assert [int(v) // 2 for v in corner_m[34:45, 0]] == pytest.approx(list(range(68, 90, 2)), abs=3)
    # The flash: both brighten the same three frames, then return.
    for frames in (m, d):
        assert frames[30].mean() > frames[31].mean() > frames[32].mean() > frames[33].mean() + 10
    # The lettering is where the direct render draws it.
    def ink(frames):
        ys, xs = np.nonzero(np.abs(frames[6] - frames[14]).sum(axis=-1) > 200)   # the title is up at 6, gone at 14
        return len(xs), xs.mean(), ys.mean()
    (n_m, x_m, y_m), (n_d, x_d, y_d) = ink(m), ink(d)
    assert n_d > 200 and n_m == pytest.approx(n_d, rel=0.25)
    assert (x_m, y_m) == pytest.approx((x_d, y_d), abs=3)


def test_melt_plays_the_bed_from_its_in_point_and_fades_it_where_the_direct_render_does(tiny_style, tiny_edit, media,
                                                                                    tmp_path, melt):
    bed = {"path": str(media / "tone.wav"), "from": 2.0, "fade_out_at": 1.5, "fade_out": 0.5}
    edit = tiny_edit(("ramp.mov", 3.0), audio={"bed": bed}, export="tiny-wide", layout=[1920, 1080])
    result, direct, m, d = rendered(edit, tiny_style, tmp_path, melt)
    assert len(m) == len(d) == 90
    for start in (0.1, 0.6, 1.1):
        assert level_db(result["out"], start, start + 0.3) == pytest.approx(level_db(direct["out"], start, start + 0.3), abs=3)
    assert level_db(result["out"], 2.2, 2.9) < -60 and level_db(direct["out"], 2.2, 2.9) < -60


def test_melt_renders_exactly_the_videos_length_with_events_past_its_end(tiny_style, tiny_edit, media, tmp_path, melt):
    edit = tiny_edit(("ramp.mov", 1.0), flashes=[29 / 30, 1.2], overlays=[{**TITLE, "at": 0.8, "until": 3.0}],
                     audio={"bed": {"path": str(media / "tone.wav")},
                            "stings": [{"cue": "open", "at": 0.9}, {"cue": "pop", "at": 1.0}, {"cue": "slam", "at": 2.0}]},
                     export="tiny-wide", layout=[1920, 1080])
    result, direct, m, d = rendered(edit, tiny_style, tmp_path, melt)
    assert len(m) == len(d) == 30
    video = ffprobe(result["out"], "stream=nb_read_frames,duration", "v:0")["streams"][0]
    assert video["nb_read_frames"] == "30" and float(video["duration"]) == pytest.approx(1.0, abs=0.02)
    audio = ffprobe(result["out"], "stream=duration", "a:0")["streams"][0]
    assert float(audio["duration"]) == pytest.approx(1.0, abs=0.06)
