"""cane.render: the plan, single frames drawn with skia, the frame pipeline, the audio mix, the
mux and the alpha clips, all on small frames (180x320 and 320x180) cut from synthetic footage."""
import copy
import json
import subprocess

import pytest

pytestmark = pytest.mark.render
skia = pytest.importorskip("skia")
np = pytest.importorskip("numpy")

from cane import hdr  # noqa: E402
from cane import render as R  # noqa: E402
from cane.moves import lettering  # noqa: E402

from conftest import decode, ffprobe, level_db, loudness  # noqa: E402

W, H = 180, 320
RED, GREEN, BLUE, WHITE = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)
TITLE = {"preset": "title", "text": "HI", "at": 0.2, "until": 0.8}


def worker(width=W, height=H, scale=W / 1080, specs=None, transparent=False):
    R._init_worker(width, height, scale, specs or {}, transparent)


def draw(task, width=W, height=H):
    return np.frombuffer(R.render_frame(task), np.uint8).reshape(height, width, 4)


def solid(rgb, width=W, height=H):
    a = np.empty((height, width, 4), np.uint8)
    a[...] = (*rgb, 255)
    return a


def element(move="block", text="HI", scale=1.0, **params):
    """(key, specs) for one graphic, as Plan hands them to the workers."""
    key = json.dumps([move, text, params, scale], sort_keys=True)
    return key, {key: (move, text, params)}


def ink_box(rgba):
    ys, xs = np.nonzero(rgba[..., 3] > 0)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


# --------------------------------------------------------------------------- probing and decoding

def test_probe_reads_size_and_duration(media):
    assert R.probe_size(media / "red.mov") == (320, 180)
    assert R.probe_size(media / "card.png") == (64, 36)
    assert R.probe_duration(media / "tone.wav") == pytest.approx(6.0, abs=0.01)


def test_a_program_that_fails_raises_with_its_name_and_its_message(media):
    with pytest.raises(RuntimeError, match="ffprobe failed"):
        R.probe_size(media / "junk.mp4")


def test_decode_starts_at_the_in_point_and_gives_one_frame_per_output_frame(media):
    frames, w, h = R.decode_shot({"src": str(media / "ramp.mov"), "from": 0.5}, 10, 30)
    frames = list(frames)
    assert (w, h) == (64, 36) and frames[0].shape == (36, 64, 4)
    assert [int(f[0, 0, 0]) // 2 for f in frames] == list(range(15, 25))
    assert all((f[..., 3] == 255).all() for f in frames)


def test_decode_at_double_speed_takes_every_other_source_frame(media):
    frames, _, _ = R.decode_shot({"src": str(media / "ramp.mov"), "from": 0.5, "speed": 2.0}, 10, 30)
    frames = list(frames)
    assert [int(f[0, 0, 0]) // 2 for f in frames] == list(range(15, 35, 2))


def test_decode_at_half_speed_shows_each_source_frame_twice(media):
    frames, _, _ = R.decode_shot({"src": str(media / "ramp.mov"), "speed": 0.5}, 8, 30)
    frames = list(frames)
    assert [int(f[0, 0, 0]) // 2 for f in frames] == [0, 0, 1, 1, 2, 2, 3, 3]


def test_decode_resamples_to_the_output_rate(media):
    frames, _, _ = R.decode_shot({"src": str(media / "ramp.mov")}, 8, 60)
    frames = list(frames)
    assert [int(f[0, 0, 0]) // 2 for f in frames] == [0, 0, 1, 1, 2, 2, 3, 3]


def test_decode_returns_what_the_source_has_when_it_runs_short(media):
    frames, _, _ = R.decode_shot({"src": str(media / "ramp.mov"), "from": 3.5}, 30, 30)
    frames = list(frames)
    assert [int(f[0, 0, 0]) // 2 for f in frames] == list(range(105, 120))


def test_decode_past_the_end_of_the_source_is_an_error(media):
    with pytest.raises(RuntimeError, match="no frames"):
        next(R.decode_shot({"src": str(media / "ramp.mov"), "from": 10.0}, 5, 30)[0])


def test_a_still_decodes_to_one_frame(media):
    frames, w, h = R.decode_shot({"kind": "still", "src": str(media / "card.png"), "dur": 2.0}, 60, 30)
    frames = list(frames)
    assert len(frames) == 1 and (w, h) == (64, 36)
    assert tuple(frames[0][18, 32]) == (*GREEN, 255)


def test_a_long_shot_is_read_as_it_is_drawn(tiny_style, tiny_edit, media, monkeypatch):
    """Frames wait in the source, not in memory: drawing one asks for one."""
    asked = []
    real = R._read_frames

    def counted(*args):
        for frame in real(*args):
            asked.append(1)
            yield frame

    monkeypatch.setattr(R, "_read_frames", counted)
    tasks = R.Plan(tiny_style, tiny_edit({"src": str(media / "ramp.mov"), "dur": 3.0})).frames()
    for drawn in range(1, 6):
        next(tasks)
        assert len(asked) == drawn
    tasks.close()


# --------------------------------------------------------------------------- the plan

def test_plan_takes_size_rate_and_scales_from_the_export(tiny_style, tiny_edit):
    plan = R.Plan(tiny_style, tiny_edit(("red.mov", 1.0)))
    assert (plan.W, plan.H, plan.fps, plan.export_name) == (180, 320, 30, "tiny")
    assert plan.k == pytest.approx(1 / 6) and plan.S == pytest.approx(1 / 6)
    assert plan.enc["crf"] == 12
    wide = R.Plan(tiny_style, tiny_edit(("red.mov", 1.0)), export="tiny-wide")
    assert (wide.W, wide.H) == (320, 180)
    assert wide.S == pytest.approx(1 / 6) and wide.k == pytest.approx(320 / 1080)   # S follows the short side


def test_overlay_positions_are_layout_pixels_and_default_to_the_middle(tiny_style, tiny_edit):
    plan = R.Plan(tiny_style, tiny_edit(("red.mov", 1.0), overlays=[
        {**TITLE, "x": 300, "y": 1200}, TITLE, {**TITLE, "x": None, "y": 600}]))
    assert [(o["x"], o["y"]) for o in plan.overlays] == [
        pytest.approx((50, 200)), pytest.approx((90, 160)), pytest.approx((90, 100))]


def test_the_same_words_in_the_same_preset_are_one_element(tiny_style, tiny_edit):
    plan = R.Plan(tiny_style, tiny_edit(("red.mov", 1.0), overlays=[
        TITLE, {**TITLE, "at": 0.5, "rotate": 10, "scale": 2.0, "x": 5}, {**TITLE, "text": "YO"},
        {**TITLE, "params": {"fill": "#00FF00"}}]))
    keys = [o["key"] for o in plan.overlays]
    assert keys[0] == keys[1] and len(set(keys)) == 3
    assert len(plan.elements) == 3 + 1   # and the style's fast-forward badge
    move, text, build = plan.elements[keys[3]]
    assert (move, text, build["fill"], build["size"]) == ("block", "HI", "#00FF00", 175)
    assert "rotate" not in build and "text" not in build


def test_an_overlay_is_drawn_from_at_until_just_before_until(tiny_style, tiny_edit):
    plan = R.Plan(tiny_style, tiny_edit(("red.mov", 1.0), overlays=[TITLE]))
    assert plan.overlay_draws(0.19) == [] and plan.overlay_draws(0.8) == []
    assert len(plan.overlay_draws(0.2)) == 1 and len(plan.overlay_draws(0.79)) == 1


def test_an_overlay_enters_with_its_presets_move_and_settles(tiny_style, tiny_edit):
    plan = R.Plan(tiny_style, tiny_edit(("red.mov", 2.0), overlays=[
        {**TITLE, "until": 2.0},                                             # pop, rotate -5
        {"preset": "price", "text": "$9\n$0", "at": 0.2, "until": 2.0},      # pop, scale 0.8, rotate -3
        {"preset": "badge", "text": "NEW", "at": 0.2, "until": 2.0},         # pop, spins 8 degrees a second
        {**TITLE, "until": 2.0, "enter": "none", "scale": 2.0, "rotate": 30}]))
    key, x, y, s, rot = plan.overlay_draws(0.2)[0]
    assert (s, rot) == (pytest.approx(1.32), pytest.approx(-5))             # lands at the pop's peak
    title, price, badge, plain = plan.overlay_draws(1.2)
    assert (title[3], title[4]) == (pytest.approx(1.0), pytest.approx(-5))
    assert (price[3], price[4]) == (pytest.approx(0.8), pytest.approx(-3))
    assert (badge[3], badge[4]) == (pytest.approx(1.0), pytest.approx(8.0))
    assert (plain[3], plain[4]) == (pytest.approx(2.0), pytest.approx(30))
    assert plan.overlay_draws(0.2)[3][3] == pytest.approx(2.0)              # no enter move: full size at once
    assert plan.overlay_draws(1.2, only=2) == [badge]


def test_an_enter_move_that_is_not_built_is_refused(tiny_style, tiny_edit):
    with pytest.raises(ValueError, match="'spin' is not implemented"):
        R.Plan(tiny_style, tiny_edit(("red.mov", 1.0), overlays=[{**TITLE, "enter": "spin"}]))


def test_flash_levels_step_down_one_frame_each_from_every_hit(tiny_style, tiny_edit):
    for hit in (1.0, 1.5, 0.7, 3.0):
        plan = R.Plan(tiny_style, tiny_edit(("ramp.mov", 4.0), flashes=[hit]))
        first = round(hit * 30)
        assert [plan.flash(f / 30) for f in range(first - 1, first + 4)] == [0.0, 0.85, 0.5, 0.2, 0.0], hit
    plan = R.Plan(tiny_style, tiny_edit(("ramp.mov", 4.0), flashes=[1.0], export="tiny60"))
    assert [plan.flash(f / 60) for f in range(59, 67)] == [0.0, 0.85, 0.85, 0.5, 0.5, 0.2, 0.2, 0.0]


def test_two_flashes_close_together_show_the_brighter(tiny_style, tiny_edit):
    plan = R.Plan(tiny_style, tiny_edit(("ramp.mov", 4.0), flashes=[1.0, 1.0 + 2 / 30]))
    assert [plan.flash(f / 30) for f in range(30, 36)] == [0.85, 0.5, 0.85, 0.5, 0.2, 0.0]


def test_flash_levels_fall_back_to_the_catalogs(tiny_style, tiny_edit):
    del tiny_style["gx_style"]["transitions"]["flash_levels"]
    plan = R.Plan(tiny_style, tiny_edit(("red.mov", 1.0)), catalog={**R.load_catalog(),
                                                                   "white-flash": {"params": {"levels": [0.4]}}})
    assert plan.flash_levels == [0.4]


def test_one_task_per_output_frame_in_order(tiny_style, tiny_edit, media):
    edit = tiny_edit(("ramp.mov", 0.5), {"src": str(media / "ramp.mov"), "dur": 0.5, "from": 2.0, "dim": 0.3},
                     overlays=[TITLE], flashes=[0.5])
    plan = R.Plan(tiny_style, edit)
    tasks = list(plan.frames())
    assert len(tasks) == plan.timeline.total_frames == 30
    assert [int(t[0][1][0, 0, 0]) // 2 for t in tasks] == list(range(15)) + list(range(60, 75))
    assert all(t[0][0] == "crop" for t in tasks)
    assert [len(t[1]) for t in tasks] == [0] * 6 + [1] * 18 + [0] * 6     # the title, 0.2 to 0.8 s
    assert [t[2] for t in tasks[14:19]] == [0.0, 0.85, 0.5, 0.2, 0.0]
    assert [t[3] for t in tasks] == [0.0] * 15 + [0.3] * 15
    assert plan.total == pytest.approx(1.0)
    assert plan.log == [{"src": "ramp.mov", "out_start": 0.0, "out_end": 0.5, "from": 0.0, "speed": 1.0},
                        {"src": "ramp.mov", "out_start": 0.5, "out_end": 1.0, "from": 2.0, "speed": 1.0}]


def test_a_source_that_runs_short_holds_its_last_frame(tiny_style, tiny_edit, media):
    plan = R.Plan(tiny_style, tiny_edit({"src": str(media / "ramp.mov"), "dur": 1.0, "from": 3.5}))
    shown = [int(t[0][1][0, 0, 0]) // 2 for t in plan.frames()]
    assert shown == list(range(105, 120)) + [119] * 15


def test_only_an_upscaled_shot_is_sharpened(tiny_style, tiny_edit):
    upscaled = next(R.Plan(tiny_style, tiny_edit(("tall.mov", 0.1))).frames())
    native = next(R.Plan(tiny_style, tiny_edit(("red.mov", 0.1)), export="tiny-wide").frames())
    assert upscaled[0][3] is True and native[0][3] is False
    assert native[0][2] == pytest.approx((0, 0, 320, 180))


def test_the_fast_forward_badge_rides_the_sped_up_span_at_the_top_right(tiny_style, tiny_edit, media):
    shot = {"src": str(media / "ramp.mov"), "dur": 1.0, "speed": 2.0, "ff": [[0.5, 1.0]], "badge_y": 240}
    plan = R.Plan(tiny_style, tiny_edit(shot, ("ramp.mov", 0.2)))
    tasks = list(plan.frames())
    with_badge = [i for i, t in enumerate(tasks) if t[1]]
    assert with_badge == list(range(8, 16))            # source seconds 0.5 to 1.0 at double speed
    key, x, y, s, rot = tasks[8][1][0]
    width = plan.element_size(key)[0]
    assert key == plan.ff_key and (s, rot) == (1.0, 0.0)
    assert x == pytest.approx(180 - width / 2 - 36 / 6) and y == pytest.approx(240 / 6)
    assert plan.ff_draw({"src": "x"}) is None


def test_a_style_without_the_badge_preset_draws_none(tiny_style, tiny_edit, media):
    del tiny_style["gx_style"]["graphics"]["presets"]["ff"]
    plan = R.Plan(tiny_style, tiny_edit({"src": str(media / "ramp.mov"), "dur": 0.2, "ff": [[0.0, 1.0]]}))
    assert plan.ff_key is None and all(t[1] == [] for t in plan.frames())


# --------------------------------------------------------------------------- one frame

def test_a_full_frame_crop_at_the_same_size_is_the_source():
    worker()
    src = np.random.default_rng(1).integers(0, 256, (H, W, 4), dtype=np.uint8)
    src[..., 3] = 255
    out = draw((("crop", src, (0, 0, W, H), False), [], 0.0, 0.0))
    assert np.abs(out.astype(int) - src).max() <= 1


def test_the_crop_box_chooses_what_fills_the_frame():
    worker()
    src = solid(RED, 360, 320)
    src[:, 180:] = (*BLUE, 255)
    left = draw((("crop", src, (0, 0, 180, 320), False), [], 0.0, 0.0))
    right = draw((("crop", src, (180, 0, 360, 320), False), [], 0.0, 0.0))
    zoomed = draw((("crop", src, (135, 80, 225, 240), False), [], 0.0, 0.0))   # the seam, twice as large
    assert (left[..., :3] == RED).all() and (right[..., :3] == BLUE).all()
    assert (zoomed[:, :85, :3] == RED).all() and (zoomed[:, 95:, :3] == BLUE).all()


def test_flash_mixes_white_over_the_frame_and_dim_darkens_it():
    worker()
    red = ("crop", solid(RED), (0, 0, W, H), False)
    assert tuple(draw((red, [], 0.5, 0.0))[10, 10]) == pytest.approx((255, 128, 128, 255), abs=1)
    assert tuple(draw((red, [], 0.0, 0.2))[10, 10]) == pytest.approx((204, 0, 0, 255), abs=1)
    assert tuple(draw((red, [], 0.0, 0.0))[10, 10]) == (255, 0, 0, 255)


def test_dim_goes_over_the_lettering_too():
    key, specs = element(fill="#FFFFFF", stroke="#FFFFFF", outer_w=0, shadow=[0, 0], size=300, text="I")
    worker(400, 400, 1.0, specs)
    task = (("crop", solid(RED, 400, 400), (0, 0, 400, 400), False), [(key, 200, 200, 1.0, 0.0)], 0.0, 0.5)
    out = draw(task, 400, 400)
    assert tuple(out[200, 200]) == pytest.approx((128, 128, 128, 255), abs=1)
    assert tuple(out[5, 5]) == pytest.approx((128, 0, 0, 255), abs=1)


def test_an_empty_layer_is_transparent_and_does_not_keep_the_frame_before():
    key, specs = element()
    worker(400, 400, 1.0, specs, transparent=True)
    first = draw((None, [(key, 200, 200, 1.0, 0.0)], 0.0, 0.0), 400, 400)
    second = draw((None, [], 0.0, 0.0), 400, 400)
    assert first[..., 3].any() and not second.any()
    worker(400, 400, 1.0, specs)
    draw((("crop", solid(RED, 400, 400), (0, 0, 400, 400), False), [(key, 200, 200, 1.0, 0.0)], 0.0, 0.0), 400, 400)
    plain = draw((("crop", solid(BLUE, 400, 400), (0, 0, 400, 400), False), [], 0.0, 0.0), 400, 400)
    assert (plain[..., :3] == BLUE).all()


def test_alpha_frames_come_back_unpremultiplied():
    """A half-transparent edge pixel of white lettering stays white, not grey."""
    key, specs = element(fill="#FFFFFF", stroke="#FFFFFF", outer_w=0, shadow=[0, 0])
    worker(400, 400, 1.0, specs, transparent=True)
    out = draw((None, [(key, 200.3, 200.3, 1.0, 7.0)], 0.0, 0.0), 400, 400)
    edge = out[(out[..., 3] > 60) & (out[..., 3] < 200)]
    assert len(edge) > 20 and edge[:, :3].min() >= 250
    worker(400, 400, 1.0, specs, transparent=False)
    out = draw((None, [(key, 200.3, 200.3, 1.0, 7.0)], 0.0, 0.0), 400, 400)
    edge = out[(out[..., 3] > 60) & (out[..., 3] < 200)]
    assert edge[:, :3].max() < 210   # premultiplied, as the encoder path keeps it


def test_an_overlay_is_centred_on_its_position_and_scaled_about_it():
    key, specs = element(shadow=[0, 0])
    worker(600, 600, 1.0, specs, transparent=True)
    el = lettering.build("block", "HI", {"shadow": (0, 0)}, 1.0)
    x0, y0, x1, y1 = ink_box(draw((None, [(key, 250, 320, 1.0, 0.0)], 0.0, 0.0), 600, 600))
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((250, 320), abs=1.5)
    assert (x1 - x0, y1 - y0) == pytest.approx((el.width - 4, el.height - 4), abs=2)   # the image less its padding
    bx0, by0, bx1, by1 = ink_box(draw((None, [(key, 250, 320, 2.0, 0.0)], 0.0, 0.0), 600, 600))
    assert ((bx0 + bx1) / 2, (by0 + by1) / 2) == pytest.approx((250, 320), abs=2)
    assert (bx1 - bx0, by1 - by0) == pytest.approx((2 * (x1 - x0), 2 * (y1 - y0)), abs=4)
    hx0, hy0, hx1, hy1 = ink_box(draw((None, [(key, 250, 320, 0.5, 0.0)], 0.0, 0.0), 600, 600))
    assert (hx1 - hx0, hy1 - hy0) == pytest.approx(((x1 - x0) / 2, (y1 - y0) / 2), abs=3)


def test_positive_rotation_turns_an_overlay_counter_clockwise():
    """The hard shadow falls down and to the right; a quarter turn counter-clockwise puts it up and to the right."""
    key, specs = element(text="HHHH", fill="#00FF00", stroke="#00FF00", outer_w=0, shadow=[30, 30])
    worker(900, 900, 1.0, specs, transparent=True)

    def shadow_offset(rot):
        out = draw((None, [(key, 450, 450, 1.0, rot)], 0.0, 0.0), 900, 900)
        ys, xs = np.nonzero((out[..., 3] == 255) & (out[..., :3] == 0).all(axis=-1))
        gy, gx = np.nonzero((out[..., 3] == 255) & (out[..., :3] == GREEN).all(axis=-1))
        return xs.mean() - gx.mean(), ys.mean() - gy.mean()

    dx, dy = shadow_offset(0.0)
    assert dx > 5 and dy > 5
    dx, dy = shadow_offset(90.0)
    assert dx > 5 and dy < -5
    x0, y0, x1, y1 = ink_box(draw((None, [(key, 450, 450, 1.0, 90.0)], 0.0, 0.0), 900, 900))
    assert (y1 - y0) > 1.5 * (x1 - x0)   # wide lettering now stands tall


def test_a_badges_own_tilt_is_added_to_the_overlays_rotation():
    key, specs = element("badge", "NEW", tilt=-12)
    flat_key, flat = element("badge", "NEW", tilt=0)
    worker(600, 600, 1.0, {**specs, **flat}, transparent=True)
    tilted = draw((None, [(key, 300, 300, 1.0, 12.0)], 0.0, 0.0), 600, 600)       # 12 undoes the tilt
    level = draw((None, [(flat_key, 300, 300, 1.0, 0.0)], 0.0, 0.0), 600, 600)
    assert np.abs(tilted.astype(int) - level).mean() < 0.5
    assert np.abs(draw((None, [(key, 300, 300, 1.0, 0.0)], 0.0, 0.0), 600, 600).astype(int) - level).mean() > 2


def test_sharpening_lifts_edges_and_leaves_flat_areas_alone():
    worker(200, 200, 2.0)
    src = solid((100, 100, 100), 100, 100)
    src[:, 50:] = (150, 150, 150, 255)
    soft = draw((("crop", src, (0, 0, 100, 100), False), [], 0.0, 0.0), 200, 200).astype(int)
    sharp = draw((("crop", src, (0, 0, 100, 100), True), [], 0.0, 0.0), 200, 200).astype(int)
    assert (sharp[:, :60] == soft[:, :60]).all() and (sharp[:, 140:] == soft[:, 140:]).all()
    assert sharp[100, 90:100, 0].min() < soft[100, 90:100, 0].min()      # darker on the dark side of the edge
    assert sharp[100, 100:110, 0].max() > soft[100, 100:110, 0].max()    # brighter on the bright side
    assert (sharp[..., 3] == 255).all()


# --------------------------------------------------------------------------- panel layouts

def test_cover_box_fills_the_panel_and_keeps_inside_the_source():
    box = R.cover_box(90, 160, 106, 180)
    assert box.width() / box.height() == pytest.approx(106 / 180)
    assert box.width() == pytest.approx(90) and box.height() < 160   # the full width, cropped top and bottom
    assert box.left() == pytest.approx((90 - box.width()) / 2) and box.centerY() == pytest.approx(80)
    assert R.cover_box(90, 160, 106, 180, cy=0.0).top() == 0.0
    assert R.cover_box(90, 160, 106, 180, cy=1.0).bottom() == pytest.approx(160)
    zoomed = R.cover_box(90, 160, 106, 180, zoom=2.0)
    assert zoomed.width() == pytest.approx(box.width() / 2) and zoomed.centerY() == pytest.approx(80)


def test_a_triptych_is_three_clips_side_by_side_with_black_gaps(tiny_style, tiny_edit, media):
    shot = {"kind": "triptych", "dur": 0.2, "panels": [{"src": str(media / n)} for n in
                                                       ("tall-red.mov", "tall-green.mov", "tall.mov")]}
    plan = R.Plan(tiny_style, tiny_edit(shot), export="tiny-wide")
    tasks = list(plan.frames())
    assert len(tasks) == 6 and tasks[0][0][0] == "triptych"
    assert plan.log == [{"src": "triptych", "out_start": 0.0, "out_end": 0.2}]
    worker(320, 180, 1 / 6)
    out = draw(tasks[-1], 320, 180)
    assert [tuple(out[90, x, :3]) for x in (53, 160, 266)] == [RED, GREEN, BLUE]
    assert tuple(out[90, 106, :3]) == (0, 0, 0) and tuple(out[90, 213, :3]) == (0, 0, 0)   # 1 px gaps
    assert tuple(out[90, 105, :3]) == RED and tuple(out[90, 107, :3]) == GREEN


def test_a_single_panel_sits_in_the_middle_over_a_darkened_copy_of_itself(tiny_style, tiny_edit, media):
    shot = {"kind": "single", "dur": 0.1, "panels": [{"src": str(media / "tall-red.mov")}]}
    plan = R.Plan(tiny_style, tiny_edit(shot), export="tiny-wide")
    worker(320, 180, 1 / 6)
    out = draw(next(plan.frames()), 320, 180)
    assert tuple(out[90, 160, :3]) == RED
    panel = int(180 * 90 / 160)                       # the clip at full height
    assert tuple(out[90, 160 - panel // 2 + 1, :3]) == RED and tuple(out[90, 160 + panel // 2 - 2, :3]) == RED
    side = out[90, 20, :3]
    assert 120 < side[0] < 160 and side[1] < 5 and side[2] < 5   # red at 55 %


# --------------------------------------------------------------------------- the pipeline

def test_frames_are_the_same_at_any_worker_count_and_on_every_run(tiny_style, tiny_edit):
    edit = tiny_edit(("ramp.mov", 1.5), ("tall.mov", 1.0), overlays=[{**TITLE, "until": 2.4}], flashes=[1.5],
                     shakes=[1.5])
    one = R.frame_hashes(R.Plan(tiny_style, edit), workers=1)
    three = R.frame_hashes(R.Plan(tiny_style, edit), workers=3)
    assert len(one) == 75                              # more than two batches of 32
    assert one == three == R.frame_hashes(R.Plan(tiny_style, edit), workers=3)
    assert len(set(one[:45])) == 45                    # every ramp frame differs from the others


def test_the_video_has_every_frame_in_order(tiny_style, tiny_edit, tmp_path):
    plan = R.Plan(tiny_style, tiny_edit(("ramp.mov", 2.5)))
    seen = []
    total = R.render_video(plan, tmp_path / "v.mp4", workers=3, progress=seen.append)
    assert total == pytest.approx(2.5)
    assert seen == sorted(seen) and seen[-1] == 75 and len(seen) == 3
    v = ffprobe(tmp_path / "v.mp4", "stream=codec_name,width,height,pix_fmt,r_frame_rate,nb_read_frames", "v:0")["streams"][0]
    assert v == {"codec_name": "h264", "width": 180, "height": 320, "pix_fmt": "yuv420p", "r_frame_rate": "30/1",
                 "nb_read_frames": "75"}
    grey = decode(tmp_path / "v.mp4", 180, 320)[:, 160, 90].astype(int)
    assert np.abs(grey - (2 * np.arange(75))[:, None]).max() <= 4


def test_render_writes_the_video_with_its_mix_and_a_log(tiny_style, tiny_edit, media, tmp_path):
    edit = tiny_edit(("red.mov", 1.0), ("tall.mov", 1.5), overlays=[{**TITLE, "until": 0.9}], flashes=[1.0],
                     audio={"bed": {"path": str(media / "tone.wav")}, "stings": [{"cue": "pop", "at": 1.0}]})
    seen = []
    log = R.render(tiny_style, edit, tmp_path, workers=2, progress=seen.append)
    out = tmp_path / "t.mp4"
    assert log["out"] == str(out) and seen[-1] == 75
    assert (log["total"], log["frames"], log["export"], log["size"], log["fps"]) == (2.5, 75, "tiny", [180, 320], 30)
    assert json.loads((tmp_path / "work" / "t_log.json").read_text()) == log

    streams = {s["codec_type"]: s for s in ffprobe(out, "stream=codec_type,codec_name,sample_rate,channels,duration")["streams"]}
    assert streams["video"]["codec_name"] == "h264"
    assert (streams["audio"]["codec_name"], streams["audio"]["sample_rate"], streams["audio"]["channels"]) == ("aac", "48000", 2)
    assert float(streams["video"]["duration"]) == pytest.approx(2.5, abs=0.02)
    assert float(streams["audio"]["duration"]) == pytest.approx(2.5, abs=0.05)

    frames = decode(out, 180, 320).astype(int)
    assert len(frames) == 75
    r, g, b = frames[5, 300, 20]
    assert r > 230 and g < 30 and b < 30                              # the first shot, clear of the title
    r, g, b = frames[60, 160, 90]
    assert b > 230 and r < 30 and g < 30                              # the second shot
    assert frames[30].mean() > frames[29].mean() + 60 and frames[30].mean() > frames[33].mean() + 60   # the flash
    title = np.abs(frames[15] - frames[3]).sum(axis=-1) > 150
    ys, xs = np.nonzero(title)
    assert len(xs) > 300 and xs.mean() == pytest.approx(90, abs=6) and ys.mean() == pytest.approx(160, abs=8)


def test_the_mix_is_brought_to_the_styles_loudness_under_its_peak(tiny_style, tiny_edit, media, tmp_path):
    audio = tiny_style["gx_style"]["audio"]
    edit = tiny_edit(("red.mov", 3.0), audio={"bed": {"path": str(media / "tone.wav")}})
    plan = R.Plan(tiny_style, edit)
    result = R.render_audio(plan, 3.0, tmp_path / "mix.wav", tmp_path)
    lufs, peak = loudness(tmp_path / "mix.wav")
    assert lufs == pytest.approx(audio["lufs"], abs=1.0)
    assert peak <= audio["peak_db"] + 0.3
    assert result["gain_db"] == pytest.approx(audio["lufs"] - result["input_lufs"], abs=0.01)
    assert R.probe_duration(tmp_path / "mix.wav") == pytest.approx(3.0, abs=0.01)
    # The bed went in at the style's music gain: a full-scale-ish tone measured before the make-up gain.
    raw_lufs, _ = loudness(tmp_path / "t_mix_raw.wav")
    assert raw_lufs == pytest.approx(result["input_lufs"], abs=0.2)


def test_a_bed_turned_down_is_kept_that_far_under_the_styles_loudness(tiny_style, tiny_edit, media, tmp_path):
    edit = tiny_edit(("red.mov", 3.0), audio={"bed": {"path": str(media / "tone.wav"), "level_db": -14.0}})
    R.render_audio(R.Plan(tiny_style, edit), 3.0, tmp_path / "mix.wav", tmp_path)
    assert loudness(tmp_path / "mix.wav")[0] == pytest.approx(tiny_style["gx_style"]["audio"]["lufs"] - 14, abs=1.0)


def test_a_sting_sounds_at_its_cue_and_the_bed_fades_out_where_asked(tiny_style, tiny_edit, media, tmp_path):
    plan = R.Plan(tiny_style, tiny_edit(("red.mov", 3.0), audio={"stings": [{"cue": "pop", "at": 1.5}]}))
    R.render_audio(plan, 3.0, tmp_path / "sting.wav", tmp_path)
    assert level_db(tmp_path / "sting.wav", 0.0, 1.45) < -80
    assert level_db(tmp_path / "sting.wav", 1.5, 1.8) > -40

    plan = R.Plan(tiny_style, tiny_edit(("red.mov", 3.0), audio={"bed": {"path": str(media / "tone.wav"),
                                                                        "fade_out_at": 1.0, "fade_out": 0.5}}))
    R.render_audio(plan, 3.0, tmp_path / "fade.wav", tmp_path)
    before, during, after = (level_db(tmp_path / "fade.wav", a, b) for a, b in ((0.2, 0.9), (1.1, 1.4), (1.6, 2.9)))
    assert before > during + 3 and after < -80


def test_a_stings_own_gain_overrides_the_styles(tiny_style, tiny_edit, tmp_path):
    def raw_level(**sting):
        plan = R.Plan(tiny_style, tiny_edit(("red.mov", 2.0), audio={"stings": [{"cue": "pop", "at": 0.5, **sting}]}))
        R.render_audio(plan, 2.0, tmp_path / "out.wav", tmp_path)
        return level_db(tmp_path / "t_mix_raw.wav", 0.5, 1.0)
    assert raw_level(gain_db=-24) == pytest.approx(raw_level() - 20, abs=0.5)   # the style's stings sit at -4 dB


def test_an_edit_with_no_audio_renders_with_a_silent_track(tiny_style, tiny_edit, tmp_path):
    log = R.render(tiny_style, tiny_edit(("red.mov", 0.5)), tmp_path, workers=2)
    assert log["audio"] == {"input_lufs": None, "gain_db": 0.0}
    streams = [s["codec_type"] for s in ffprobe(log["out"], "stream=codec_type")["streams"]]
    assert sorted(streams) == ["audio", "video"]
    assert level_db(log["out"], 0.0, 0.5) < -90
    assert R.probe_duration(tmp_path / "work" / "t_mix.wav") == pytest.approx(0.5, abs=0.01)


def test_audio_too_short_to_measure_keeps_its_level(tiny_style, tiny_edit, media, tmp_path):
    """Under 0.4 s there is no loudness reading; the make-up gain must not become infinite."""
    edit = tiny_edit(("red.mov", 0.2), audio={"bed": {"path": str(media / "tone.wav")}})
    log = R.render(tiny_style, edit, tmp_path, workers=2)
    assert log["audio"] == {"input_lufs": None, "gain_db": 0.0}
    json.dumps(log, allow_nan=False)
    raw, mixed = (level_db(tmp_path / "work" / n, 0.05, 0.15) for n in ("t_mix_raw.wav", "t_mix.wav"))
    assert mixed == pytest.approx(raw, abs=0.5)


# --------------------------------------------------------------------------- alpha clips

def test_each_overlay_becomes_a_full_frame_clip_on_transparency(tiny_style, tiny_edit, tmp_path):
    edit = tiny_edit(("red.mov", 1.0), overlays=[
        {"preset": "title", "text": "HI", "at": 0.21, "until": 0.59, "enter": "none"},
        {"preset": "badge", "text": "NEW", "at": 0.8, "until": 5.0, "x": 300, "y": 600},   # runs past the end
        {"preset": "stamp", "text": "LATE", "at": 1.0, "until": 2.0}])                      # starts at the end
    rows = R.render_alpha_clips(tiny_style, edit, tmp_path / "alpha", workers=2)
    assert rows == [
        {"kind": "overlay", "overlay": 0, "preset": "title", "path": str(tmp_path / "alpha" / "t_ov00_title.mov"),
         "in_f": 6, "frames": 12},
        {"kind": "overlay", "overlay": 1, "preset": "badge", "path": str(tmp_path / "alpha" / "t_ov01_badge.mov"),
         "in_f": 24, "frames": 6}]
    assert json.loads((tmp_path / "alpha" / "t_alpha.json").read_text()) == {"fps": 30, "size": [180, 320], "clips": rows}

    v = ffprobe(rows[0]["path"], "stream=codec_name,pix_fmt,width,height,r_frame_rate,nb_read_frames", "v:0")["streams"][0]
    assert v == {"codec_name": "png", "pix_fmt": "rgba", "width": 180, "height": 320, "r_frame_rate": "30/1",
                 "nb_read_frames": "12"}
    clip = decode(rows[0]["path"], 180, 320, "rgba")
    assert clip.shape[0] == 12
    # The clip covers whole frames: frame 6 is at 0.2 s, before the overlay's 0.21, so it opens empty.
    assert [bool(f[..., 3].any()) for f in clip] == [False] + [True] * 11
    assert clip[1, 0, 0, 3] == 0 and clip[1, 319, 179, 3] == 0
    assert (clip[1, ..., 3] == 255).sum() > 200
    x0, y0, x1, y1 = ink_box(clip[1])
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((90, 160), abs=4)
    badge = decode(rows[1]["path"], 180, 320, "rgba")
    bx0, by0, bx1, by1 = ink_box(badge[-1])
    assert ((bx0 + bx1) / 2, (by0 + by1) / 2) == pytest.approx((50, 100), abs=5)


def test_a_fast_forward_shot_gets_a_clip_of_its_badge(tiny_style, tiny_edit, media, tmp_path):
    edit = tiny_edit(("red.mov", 0.5), {"src": str(media / "ramp.mov"), "dur": 1.0, "speed": 2.0, "ff": [[0.5, 1.0]]},
                     overlays=[{**TITLE, "until": 0.4}])
    rows = R.render_alpha_clips(tiny_style, edit, tmp_path / "alpha", workers=2)
    ff = rows[1]
    assert [r["kind"] for r in rows] == ["overlay", "ff"]
    assert ff == {"kind": "ff", "shot": 1, "preset": "ff", "path": str(tmp_path / "alpha" / "t_shot01_ff.mov"),
                  "in_f": 15, "frames": 30}
    shown = [bool(f[..., 3].any()) for f in decode(ff["path"], 180, 320, "rgba")]
    assert shown == [False] * 8 + [True] * 8 + [False] * 14
    assert [r["kind"] for r in R.render_alpha_clips(tiny_style, edit, tmp_path / "no-ff", workers=2, ff=False)] == ["overlay"]


def test_only_chosen_overlays_can_be_rendered(tiny_style, tiny_edit, tmp_path):
    edit = tiny_edit(("red.mov", 1.0), overlays=[TITLE, {**TITLE, "text": "YO"}, {**TITLE, "text": "OK"}])
    rows = R.render_alpha_clips(tiny_style, edit, tmp_path / "alpha", workers=2, only=[2, 0])
    assert [r["overlay"] for r in rows] == [0, 2]
    assert sorted(p.name for p in (tmp_path / "alpha").glob("*.mov")) == ["t_ov00_title.mov", "t_ov02_title.mov"]


# --------------------------------------------------------------------------- HDR footage

def _coded(rgb, kind):
    """A standard-range color as an HDR camera codes it, its white at 203 nits (ITU-R BT.2408)."""
    nits = np.linalg.inv(hdr._TO_709) @ ((np.array(rgb) / 255) ** 2.4) * 203
    if kind == "pq":
        y = (nits / 10000) ** (2610 / 16384)
        return ((3424 / 4096 + 2413 / 128 * y) / (1 + 2392 / 128 * y)) ** (2523 / 32)
    luma = (nits @ [0.2627, 0.6780, 0.0593] / 1000) ** (1 / 1.2)
    scene = nits / 1000 / luma ** 0.2
    return np.where(scene <= 1 / 12, np.sqrt(3 * scene), 0.17883277 * np.log(np.maximum(12 * scene - 0.28466892, 1e-9)) + 0.55991073)


@pytest.mark.parametrize("transfer, kind", sorted(hdr.TRANSFERS.items()))
def test_hdr_footage_is_decoded_in_the_colors_a_player_shows(tmp_path, transfer, kind):
    for rgb, near in (((200, 60, 40), 12), ((128, 128, 128), 4), ((40, 90, 160), 6)):
        picture = np.broadcast_to(np.round(_coded(rgb, kind) * 65535).astype("<u2"), (96, 160, 3)).tobytes() * 4
        clip = tmp_path / f"{kind}.mov"
        subprocess.run([R.FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", "160x96", "-r", "30", "-i", "-",
                        "-vf", "scale=out_color_matrix=bt2020:out_range=tv,format=yuv422p10le,"
                        f"setparams=colorspace=bt2020nc:color_primaries=bt2020:color_trc={transfer}:range=tv",
                        "-c:v", "prores_ks", "-profile:v", "3", str(clip)], input=picture, check=True)
        frames, w, h = R.decode_shot({"src": str(clip), "dur": 0.1}, 3, 30)
        shown = list(frames)[1][h // 2, w // 2, :3].astype(int)
        assert np.abs(shown - rgb).max() <= near, (rgb, shown)


def test_hdr_highlights_roll_off_without_changing_order():
    ramp = np.repeat(np.linspace(0, 1, 200)[:, None], 3, axis=1)
    out = hdr.to_standard(ramp, "hlg")[:, 0]
    assert out[0] == 0 and out[-1] == pytest.approx(1, abs=0.005) and (np.diff(out) >= -1e-9).all()
    assert 0.82 < hdr.to_standard(np.full((1, 3), 0.75), "hlg")[0, 0] < 0.95   # diffuse white keeps room above it
