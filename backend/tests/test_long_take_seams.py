"""Join measurement and the CPU join fixes, on synthetic clips.

Each clip is a steady pan over one textured picture with a defect put in at
two known frames on purpose (or none: the control), so every measure is
checked against the defect it is meant to catch and against a clip that has
none. No GPU, no services: frames are drawn with OpenCV and written with
ffmpeg.
"""
import json
import math
import shutil

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")
pytest.importorskip("scipy")

from backend.services import long_shot, long_take_seams as lts  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed to write the clips")

W, H, FRAMES = 416, 240, 97
JOINS = [32, 64]
SPEED = 4.0


def _world():
    rng = np.random.default_rng(3)
    coarse = rng.integers(0, 255, (H * 3 // 8, W * 4 // 8, 3), dtype=np.uint8)
    img = cv2.resize(coarse, (W * 4, H * 3), interpolation=cv2.INTER_CUBIC)
    fine = rng.integers(0, 255, (H * 3, W * 4, 3), dtype=np.uint8)
    img = cv2.addWeighted(img, 0.75, cv2.GaussianBlur(fine, (0, 0), 1.2), 0.25, 0)
    for _ in range(40):
        center = (int(rng.integers(0, W * 4)), int(rng.integers(0, H * 3)))
        cv2.circle(img, center, int(rng.integers(8, 40)), tuple(int(c) for c in rng.integers(0, 255, 3)), -1)
    return img


WORLD = _world()


def _view(x, y=float(H), soft=0.9):
    """The camera's frame with its corner at (x, y); rendered frames are a little soft."""
    frame = cv2.warpAffine(WORLD, np.float32([[1, 0, -x], [0, 1, -y]]), (W, H), flags=cv2.INTER_LINEAR)
    return cv2.GaussianBlur(frame, (0, 0), soft) if soft else frame


def _near(i):
    return min(abs(i - j) for j in JOINS)


def _clip(kind):
    frames, x, y = [], 100.0, float(H)
    for i in range(FRAMES):
        vx, vy = SPEED, 0.0
        if kind == "hitch" and _near(i) <= 3:
            vx = SPEED * (0.25 + 0.25 * _near(i))          # slows into the join and away again
        if kind == "turn" and JOINS[0] < i <= JOINS[1]:
            vx, vy = SPEED * 0.7, SPEED * 0.7              # same speed, 45 degrees off
        x, y = x + vx, y + vy
        frame = _view(x, y)
        if kind == "crisp" and i in JOINS:
            frame = _view(x, y, soft=0)                     # a still among rendered frames
        if kind == "double" and _near(i) <= 1:
            frame = cv2.addWeighted(_view(x - 7, y), 0.5, _view(x + 7, y), 0.5, 0)
        if kind == "dissolve" and _near(i) <= 2:
            j = min(JOINS, key=lambda s: abs(i - s))
            mix = (i - (j - 3)) / 6.0                       # fades from one view to another, no motion
            frame = cv2.addWeighted(_view(x - SPEED * (i - (j - 3)), y), 1 - mix,
                                    _view(x + SPEED * ((j + 3) - i), y), mix, 0)
        frames.append(frame)
    return frames


def _write(frames, path):
    out = lts._Writer(str(path), W, H, 16)
    for frame in frames:
        out.write(frame)
    out.close("the test clip")
    return str(path)


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    folder = tmp_path_factory.mktemp("joins")
    return {kind: _write(_clip(kind), folder / f"{kind}.mp4")
            for kind in ("clean", "crisp", "hitch", "turn", "double", "dissolve")}


@pytest.fixture(scope="module")
def reports(clips):
    return {kind: lts.measure(path, JOINS) for kind, path in clips.items()}


# ── the measure ──────────────────────────────────────────────────────────

def test_clean_control_has_nothing_to_find(reports):
    report = reports["clean"]
    assert report["summary"] == {**report["summary"], "joins": 2, "measured": 2, "flagged": 0, "findable": 0}
    for row in report["rows"]:
        assert row["flags"] == [] and not row["findable"]
        assert abs(row["detail_fine_ratio"] - 1) < 0.05 and abs(row["speed_ratio"] - 1) < 0.05
        assert row["direction_change_deg"] < 3 and row["ghost"] < 0.05
        assert max(row["stands_out"].values()) < lts.FINDABLE_DEVIATIONS


def test_crisp_keyframe_is_a_step_in_fine_detail(reports):
    for row in reports["crisp"]["rows"]:
        assert row["detail_fine_ratio"] > lts.DETAIL_FLAG_RATIO
        assert "detail" in row["flags"] and row["findable"]
        assert "speed" not in row["flags"] and "ghost" not in row["flags"] and "direction" not in row["flags"]
        assert row["stands_out"]["detail_fine"] > lts.FINDABLE_DEVIATIONS


def test_hitch_is_a_step_in_speed_only(reports):
    for row in reports["hitch"]["rows"]:
        assert row["speed_ratio"] < 1 / lts.SPEED_FLAG_RATIO
        assert "speed" in row["flags"] and row["findable"]
        assert "detail" not in row["flags"] and "ghost" not in row["flags"]
        # It picks the speed up again, so before and after match.
        assert abs(row["speed_change"] - 1) < 0.1


def test_turn_is_a_change_of_direction_at_the_same_speed(reports):
    for row in reports["turn"]["rows"]:
        assert 35 < row["direction_change_deg"] < 55
        assert row["flags"] == ["direction"] and row["findable"]
        assert abs(row["speed_change"] - 1) < 0.1


@pytest.mark.parametrize("kind", ["double", "dissolve"])
def test_double_exposure_scores_as_ghosting(reports, kind):
    for row in reports[kind]["rows"]:
        assert row["ghost"] > lts.GHOST_FLAG and "ghost" in row["flags"] and row["findable"]
        assert row["detail_mid_ratio"] < 0.85 and row["residual_ratio"] > lts.RESIDUAL_FLAG_RATIO


def test_ghost_score_ignores_the_other_defects(reports):
    for kind in ("crisp", "hitch", "turn"):
        assert all(row["ghost"] < 0.1 for row in reports[kind]["rows"]), kind


def test_a_video_with_no_known_joins_still_names_its_odd_frames(clips):
    report = lts.measure(clips["crisp"])
    assert report["rows"] == [] and report["summary"] == {"joins": 0, "measured": 0}
    assert {row["frame"] for row in report["outliers"]["detail_fine"][:2]} == set(JOINS)


def test_a_join_at_the_edge_of_the_video_is_reported_not_measured(clips):
    rows = lts.measure(clips["clean"], [1, FRAMES - 1])["rows"]
    assert all(row["reason"] == "outside the video" for row in rows)


def test_command_line_writes_report_and_sheet(clips, tmp_path):
    out, sheet = tmp_path / "report.json", tmp_path / "sheet.png"
    assert lts.main([clips["crisp"], "--every", "32", "--json", str(out), "--sheet", str(sheet)]) == 0
    report = json.loads(out.read_text())
    assert [row["frame"] for row in report["rows"]] == JOINS
    assert cv2.imread(str(sheet)) is not None


# ── pace and cadence ─────────────────────────────────────────────────────

def _zoomed(scale):
    m = cv2.getRotationMatrix2D((W * 2.0, H * 1.5), 0, scale)
    m[0, 2] -= W * 2.0 - W / 2
    m[1, 2] -= H * 1.5 - H / 2
    return cv2.GaussianBlur(cv2.warpAffine(WORLD, m, (W, H), flags=cv2.INTER_LINEAR), (0, 0), 0.9)


def _zoom_clip(rates, per=40):
    frames, scale = [], 1.6
    for rate in rates:
        for _ in range(per):
            frames.append(_zoomed(scale))
            scale *= 1 - rate
    return frames


def _pan_clip(steps):
    frames, x = [], 100.0
    for step in steps:
        frames.append(_view(x))
        x += step
    return frames


def test_pace_reads_the_zoom_rate_of_each_clip(tmp_path):
    path = _write(_zoom_clip([0.006, 0.006, 0.0012]), tmp_path / "walk.mp4")
    pace = lts.measure(path, [40, 80])["pace"]
    rates = [c["zoom_pct_per_frame"] for c in pace["clips"]]
    assert [c["transitions"] for c in pace["clips"]] == [[0, 38], [39, 78], [79, 118]]
    assert abs(rates[0] + 0.6) < 0.1 and abs(rates[1] + 0.6) < 0.1 and abs(rates[2] + 0.12) < 0.08
    assert pace["eighths_of"] == "zoom" and all(c["eighths_of"] == "zoom" and len(c["eighths"]) == 8 for c in pace["clips"])
    assert pace["joins"][0]["flags"] == [] and pace["joins"][1]["flags"] == ["pace"]
    assert 0.05 < pace["joins"][1]["pace_ratio"] < 0.4


def test_a_clip_that_eases_in_is_uneven(tmp_path):
    path = _write(_pan_clip(list(np.linspace(0.3, 4.0, 48))), tmp_path / "ease.mp4")
    clip = lts.measure(path)["pace"]["clips"][0]
    assert clip["eighths_of"] == "speed" and "uneven" in clip["flags"]


def test_alternating_full_and_part_steps_are_a_cadence(tmp_path):
    judder = lts.measure(_write(_pan_clip([4.0, 2.0] * 24), tmp_path / "judder.mp4"))["pace"]["clips"][0]
    assert judder["cadence_autocorr"] < -0.5 and "cadence" in judder["flags"]
    assert judder["part_steps"] >= 16 and 1.5 < judder["full_to_part"] < 2.5
    steady = lts.measure(_write(_pan_clip([3.0] * 48), tmp_path / "steady.mp4"))["pace"]["clips"][0]
    assert "cadence" not in steady["flags"] and "uneven" not in steady["flags"] and steady["ripple"] < 0.1


def test_a_subject_box_is_left_out_of_the_background(tmp_path):
    path = _write(_zoom_clip([0.006], per=24), tmp_path / "boxed.mp4")
    box = [W / 2 - 20, H / 2 - 30, W / 2 + 20, H / 2 + 30]
    with_box = lts.measure(path, boxes=[box] * 24)["pace"]["clips"][0]["zoom_pct_per_frame"]
    assert abs(with_box + 0.6) < 0.1


SIDE_BOX = [35, 20, 75, 70]


def _side_subject_clip(per=24):
    """A background that zooms out behind a subject that holds still over the
    left of the frame, where the side strips would read it as background."""
    subject = cv2.GaussianBlur(WORLD[100:100 + H, 300:410], (0, 0), 0.9)
    frames = []
    for frame in _zoom_clip([0.006], per=per):
        frame = frame.copy()
        frame[:, :110] = subject
        frames.append(frame)
    return frames


def test_a_still_subject_in_a_side_strip_slows_the_reading_unless_boxed(tmp_path):
    path = _write(_side_subject_clip(), tmp_path / "side.mp4")
    strips = lts.measure(path)["pace"]["clips"][0]["zoom_pct_per_frame"]
    boxed = lts.measure(path, boxes=[SIDE_BOX] * 24)["pace"]["clips"][0]["zoom_pct_per_frame"]
    assert abs(boxed + 0.6) < 0.1
    assert abs(strips + 0.6) > 0.2


def test_the_background_is_the_side_strips_or_all_but_the_subject_band():
    strips = lts._background((184, 320), None)
    side = round(lts.PACE_SIDE_SHARE * 320)
    assert strips[:, :side].all() and strips[:, -side:].all() and not strips[:, side:-side].any()
    band = lts._background((184, 320), (145, 69, 175, 115))
    assert band[:46].all() and band[46:, :115].all() and band[46:, 206:].all()
    assert not band[46:, 115:206].any()
    crowded = lts._background((184, 320), (60, 40, 260, 180))
    assert (crowded == strips).all()


def test_each_transition_uses_the_box_of_the_frame_it_arrives_at(tmp_path):
    path = _write(_side_subject_clip(), tmp_path / "moving_box.mp4")
    zoom = lts.scan(path, boxes=[SIDE_BOX, None] * 12)["zoom"]
    boxed, strips = np.mean(zoom[1::2]) * 100, np.mean(zoom[0::2]) * 100
    assert abs(boxed + 0.6) < 0.1 and abs(strips + 0.6) > 0.2


def test_pace_leaves_the_join_rows_as_they_were(reports):
    report = reports["hitch"]
    assert "pace" in report and len(report["pace"]["clips"]) == 3
    assert all("pace" not in row["flags"] for row in report["rows"])


def test_a_still_clip_and_a_join_outside_the_video_are_not_judged(tmp_path):
    path = _write([_view(100.0)] * 24, tmp_path / "still.mp4")
    pace = lts.measure(path, [12, 400])["pace"]
    assert [c["flags"] for c in pace["clips"]] == [[], []]
    assert [(j["join"], j["pace_ratio"], j["flags"]) for j in pace["joins"]] == [(12, None, []), (400, None, [])]
    json.dumps(pace)


def test_a_join_from_a_still_clip_into_a_moving_one_is_a_pace_jump(tmp_path):
    still, moving = [_view(100.0)] * 24, _pan_clip([3.0] * 24)
    into = lts.measure(_write(still + moving, tmp_path / "into.mp4"), [24])["pace"]
    assert into["clips"][0]["flags"] == [] and into["joins"][0]["flags"] == ["pace"]
    assert into["joins"][0]["pace_ratio"] is None or into["joins"][0]["pace_ratio"] > lts.PACE_RATIO_RANGE[1]
    out_of = lts.measure(_write(moving + still, tmp_path / "out_of.mp4"), [24])["pace"]
    assert out_of["joins"][0]["flags"] == ["pace"] and out_of["joins"][0]["pace_ratio"] < lts.PACE_RATIO_RANGE[0]
    json.dumps(into)


def test_the_pace_ratio_is_judged_unless_both_clips_are_still():
    def joins(zoom, speed, seams):
        return [(j["pace_ratio"], j["flags"]) for j in lts.pace({"zoom": zoom, "bg_speed": speed}, seams)["joins"]]
    flat = [1.0] * 80
    assert joins([0.0003] * 40 + [0.006] * 40, flat, [41]) == [(20.0, ["pace"])]
    assert joins([0.006] * 40 + [0.0003] * 40, flat, [41]) == [(0.05, ["pace"])]
    none = [0.0] * 120
    assert joins(none, [0.01] * 40 + [3.0] * 40 + [0.01] * 40, [41, 81]) == [(300.0, ["pace"]), (0.003, ["pace"])]
    assert joins(none[:80], [0.0] * 40 + [3.0] * 40, [41]) == [(None, ["pace"])]
    assert joins(none[:80], [0.01] * 40 + [0.04] * 40, [41]) == [(None, [])]
    assert joins(none[:80], [0.045] * 40 + [0.052] * 40, [41]) == [(1.156, [])]
    levels = lts.pace({"zoom": none, "bg_speed": [1.0] * 120}, [])["levels"]
    assert levels["speed_min"] == lts.PACE_SPEED_MIN and levels["zoom_min_pct"] == lts.PACE_ZOOM_MIN_PCT


def test_command_line_takes_boxes_from_a_face_track(tmp_path):
    path = _write(_side_subject_clip(), tmp_path / "tracked.mp4")
    track, out, bare = tmp_path / "face_track.json", tmp_path / "report.json", tmp_path / "bare.json"
    track.write_text(json.dumps({"frames": [None] + [{"box": SIDE_BOX}] * 23}))
    assert lts.main([path, "--track", str(track), "--json", str(out)]) == 0
    assert lts.main([path, "--json", str(bare)]) == 0
    assert abs(json.loads(out.read_text())["pace"]["clips"][0]["zoom_pct_per_frame"] + 0.6) < 0.1
    assert abs(json.loads(bare.read_text())["pace"]["clips"][0]["zoom_pct_per_frame"] + 0.6) > 0.2


# ── measure_seams keeps what it gave ─────────────────────────────────────

def test_measure_seams_is_unchanged_unless_extended(clips):
    plain = long_shot.measure_seams(clips["crisp"], JOINS)
    more = long_shot.measure_seams(clips["crisp"], JOINS, extended=True)
    assert set(plain[0]) == {"seam", "frame", "ratio", "change", "median_change_around", "motion_jump_px",
                             "motion_jump_rel", "brightness_step", "median_brightness_step_around", "flagged"}
    for before, after in zip(plain, more):
        assert {k: after[k] for k in before} == before
        assert after["detail_fine_ratio"] > lts.DETAIL_FLAG_RATIO and "detail" in after["flags"]


def test_continuity_report_gains_only_the_extended_key(clips):
    plain = long_shot.continuity_report(clips["hitch"], JOINS)
    more = long_shot.continuity_report(clips["hitch"], JOINS, extended=True)
    assert "extended" not in plain
    assert {k: v for k, v in more.items() if k != "extended"} == plain
    assert more["extended"]["summary"]["findable"] == 2


# ── contact sheets ───────────────────────────────────────────────────────

def test_contact_sheet_has_a_row_per_join(clips, tmp_path):
    sheet = cv2.imread(lts.contact_sheet(clips["crisp"], JOINS, str(tmp_path / "a.png"), span=2, cell_width=160))
    cell_h = 2 * round(160 * H / W)
    assert sheet.shape[:2] == (2 * cell_h, 5 * 160)
    titled = cv2.imread(lts.contact_sheet(clips["crisp"], JOINS, str(tmp_path / "b.png"), span=1, cell_width=160,
                                          title="crisp"))
    assert titled.shape[:2] == (2 * cell_h + 28, 3 * 160)


def test_comparison_sheet_stacks_the_videos(clips, tmp_path):
    path = lts.comparison_sheet({"clean": clips["clean"], "crisp": clips["crisp"]}, JOINS[0], str(tmp_path / "c.png"),
                                cell_width=160)
    assert cv2.imread(path).shape[:2] == (2 * (24 + 2 * round(160 * H / W)), 5 * 160)
    with pytest.raises(lts.SeamError):
        lts.contact_sheet(clips["clean"], [], str(tmp_path / "none.png"))


# ── pins in the model's layout ───────────────────────────────────────────

def test_default_window_puts_every_pin_on_a_window_edge():
    layout = lts.pin_layout(161, [0, 40, 80, 120, 160])
    assert layout["windows"] == [[0, 20], [10, 30], [20, 40]]
    assert [p["step"] for p in layout["pins"]] == [0, 10, 20, 30, 40]
    assert all(p["slot"] == 3 for p in layout["pins"])          # each closes its latent step
    assert [p["edge_of"] for p in layout["pins"]] == [[0], [1], [0, 2], [1], [2]]
    middle = layout["pins"][1]["windows"]
    assert middle[0]["place"] == 10 and middle[1]["place"] == 0
    assert math.isclose(sum(w["share"] for w in middle), 1.0, abs_tol=0.002)
    assert middle[0]["share"] > 0.9                              # the window it opens barely counts there


def test_a_shorter_overlap_moves_window_edges_off_the_pins():
    layout = lts.pin_layout(161, [0, 40, 80, 120, 160], overlap=40)
    assert layout["windows"] == [[0, 20], [11, 31], [20, 40]]
    assert [p["edge_of"] for p in layout["pins"]] == [[0], [], [0, 2], [], [2]]


def test_a_pin_off_the_step_boundary_is_named():
    pins = lts.pin_layout(81, [0, 38, 80])["pins"]
    assert pins[1]["step"] == 10 and pins[1]["slot"] == 1
    assert lts.pin_layout(81, [0, 80])["windows"] == [[0, 20]]


# ── keyframes prepared for pinning ───────────────────────────────────────

@pytest.fixture()
def still(tmp_path):
    path = tmp_path / "still.png"
    cv2.imwrite(str(path), cv2.resize(_view(300.0, soft=0), (W * 2 + 2, H * 2 + 2), interpolation=cv2.INTER_CUBIC))
    return str(path)


def _fine(path):
    return lts._bands(cv2.cvtColor(cv2.imread(path), cv2.COLOR_BGR2GRAY))[0]


def test_prepare_pin_fits_the_canvas_and_softens(still, tmp_path):
    plain = lts.prepare_pin(still, str(tmp_path / "plain.png"), (W, H))
    soft = lts.prepare_pin(still, str(tmp_path / "soft.png"), (W, H), soften=0.8)
    assert cv2.imread(plain).shape == (H, W, 3) and cv2.imread(soft).shape == (H, W, 3)
    assert _fine(soft) < 0.9 * _fine(plain)


def test_prepare_pin_grain_is_repeatable_and_any_size_is_kept(still, tmp_path):
    a = lts.prepare_pin(still, str(tmp_path / "a.png"), (W, H), grain=4, seed=5)
    b = lts.prepare_pin(still, str(tmp_path / "b.png"), (W, H), grain=4, seed=5)
    assert np.array_equal(cv2.imread(a), cv2.imread(b))
    assert _fine(a) > 1.2 * _fine(lts.prepare_pin(still, str(tmp_path / "p.png"), (W, H)))
    odd = lts.prepare_pin(still, str(tmp_path / "odd.png"), (W - 1, H - 1), grain=2)
    assert cv2.imread(odd).shape == (H - 1, W - 1, 3)


def test_suggest_soften_answers_the_measured_step(still):
    assert lts.suggest_soften(still, (W, H), 0.9) == 0.0
    mild, strong = lts.suggest_soften(still, (W, H), 1.15), lts.suggest_soften(still, (W, H), 1.6)
    assert 0 < mild < strong <= 3.0


# ── the fixes after the render ───────────────────────────────────────────

def _log(ratio):
    return abs(math.log(ratio))


def test_stabilize_detail_takes_the_step_out_and_leaves_a_clean_clip(clips, reports, tmp_path):
    done = lts.stabilize_detail(clips["crisp"], str(tmp_path / "crisp.mp4"), 6)
    assert done["frames"] == FRAMES and done["gain_min"] < 0.8
    before, after = reports["crisp"]["rows"], lts.measure(done["path"], JOINS)["rows"]
    for b, a in zip(before, after):
        assert _log(a["detail_fine_ratio"]) < 0.4 * _log(b["detail_fine_ratio"])
        assert "speed" not in a["flags"] and "ghost" not in a["flags"]
    same = lts.stabilize_detail(clips["clean"], str(tmp_path / "clean.mp4"), 6)
    assert 0.95 < same["gain_min"] <= same["gain_max"] < 1.05
    assert lts.measure(same["path"], JOINS)["summary"]["findable"] == 0
