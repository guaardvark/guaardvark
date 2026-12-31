import cv2
import numpy as np
import pytest

from backend.services import long_take_seams as lts
from backend.services import mouth_pass as mp
from backend.tests import mouth_fixtures as fx

TABLE = mp.shape_table([s for s in mp.PAINTED if s != "MBP"], closed_source=True)


def _set(crop):
    """A shape set whose still is the crop itself: AH and EH are the crop with a dark mouth drawn in."""
    marks = fx.crop_face()
    images, areas = {}, {}
    for name, tall in (("AH", 30), ("EH", 16)):
        shape = crop.copy()
        cv2.ellipse(shape, (240, 318), (36, tall), 0, 0, 360, (14, 14, 22), -1)
        images[name], areas[name] = shape, mp.change_area(shape, crop)
    return {"key": crop, "key_marks": marks, "images": images, "areas": areas}


def _mixed_runs(weights, above=0.3):
    """The lengths of the runs of frames that show two shapes at more than ``above`` each."""
    runs, run = [], 0
    for row in weights:
        run = run + 1 if sum(1 for w in row.values() if w > above) >= 2 else 0
        runs.append(run)
    return runs


def test_a_held_vowel_gives_way_whole_to_the_next_smaller_shape_as_the_voice_drops():
    w = mp.shape_weights(["AH"] * 5, [1.0, 1.0, 0.8, 0.6, 0.6], [False] * 5, TABLE)
    assert w[0] == {"AH": pytest.approx(1.0)}
    # Only the cross-fade mixes them: four frames from one shape to the other.
    for row, ah in zip(w[1:], (0.9, 0.7, 0.3, 0.1)):
        assert row == {"AH": pytest.approx(ah), "EH": pytest.approx(1 - ah)}


def test_a_held_vowel_whose_opening_wobbles_around_the_middle_shows_one_shape():
    # A vowel held 53 frames at about half its range: a 40/60 mix on every frame before.
    for opens in ([0.76, 0.84] * 27, [0.84, 0.76] * 27, [0.8 + 0.035 * np.sin(i / 3.0) for i in range(53)],
                  list(0.8 + np.random.default_rng(3).uniform(-0.05, 0.05, 53))):
        w = mp.shape_weights(["REST"] * 2 + ["AH"] * 53 + ["REST"] * 2, [1.0] * 2 + list(opens[:53]) + [1.0] * 2, [False] * 57, TABLE)
        inner = w[6:51]                                    # past the way in from the footage and the way back out
        assert len({tuple(row) for row in inner}) == 1 and set(inner[0]) <= {"AH", "EH"}
        assert all(len(row) == 1 and list(row.values())[0] == pytest.approx(1.0) for row in inner)
        assert max(_mixed_runs(w)) <= 4


def test_a_shape_changes_only_when_the_level_crosses_the_far_threshold():
    level = lambda full: 0.6 + 0.4 * full
    # Down to 0.45 of the range and back: under the middle, not under the lower threshold.
    shallow = [level(1.0)] * 10 + [level(0.45)] * 10 + [level(1.0)] * 10
    assert all(row == {"AH": pytest.approx(1.0)} for row in mp.shape_weights(["AH"] * 30, shallow, [False] * 30, TABLE))
    # Down to 0.2, then up to 0.55 (not over the upper threshold), then to 0.9.
    deep = [level(1.0)] * 10 + [level(0.2)] * 10 + [level(0.55)] * 10 + [level(0.9)] * 10
    w = mp.shape_weights(["AH"] * 40, deep, [False] * 40, TABLE)
    assert w[5] == {"AH": pytest.approx(1.0)} and w[15] == {"EH": pytest.approx(1.0)} == w[25] and w[35] == {"AH": pytest.approx(1.0)}
    assert max(_mixed_runs(w)) <= 4
    # Loudness that jumps about on every frame still never holds two shapes together.
    noisy = list(np.random.default_rng(11).uniform(0.6, 1.0, 200))
    assert max(_mixed_runs(mp.shape_weights(["AH"] * 200, noisy, [False] * 200, TABLE))) <= 4
    # A vowel does not borrow its level from the cue beside it.
    w = mp.shape_weights(["EH"] * 8 + ["AH"] * 8, [0.6] * 8 + [1.0] * 8, [False] * 16, TABLE)
    assert w[3] == {"BREATH": pytest.approx(1.0)} and w[13] == {"AH": pytest.approx(1.0)}


def test_a_wide_jump_passes_through_the_next_smaller_shape():
    codes = ["REST"] * 6 + ["AH"] * 12 + ["REST"] * 6
    w = mp.shape_weights(codes, [1.0] * 24, [False] * 24, TABLE)
    whole = [i for i, row in enumerate(w) if row == {"AH": pytest.approx(1.0)}]
    assert whole and w[0] == {} == w[23]
    # On the way open and on the way shut the mouth is mostly EH for a frame before or after it is AH.
    assert max(row.get("EH", 0.0) for row in w[:whole[0]]) > 0.5 and max(row.get("EH", 0.0) for row in w[whole[-1] + 1:]) > 0.5
    opening = [sum(mp.OPENING_STEP[name] * weight for name, weight in row.items()) for row in w]
    assert all(b - a <= 1.0 + 1e-9 for a, b in zip(opening, opening[1:whole[0] + 1]))     # no frame opens by more than a step
    # A medium vowel passes through the parted lips, and one step is taken directly.
    w = mp.shape_weights(["REST"] * 6 + ["EH"] * 12, [1.0] * 18, [False] * 18, TABLE)
    assert max(row.get("BREATH", 0.0) for row in w) > 0.5 and w[-1] == {"EH": pytest.approx(1.0)}
    w = mp.shape_weights(["EH"] * 6 + ["AH"] * 6, [1.0] * 12, [False] * 12, TABLE)
    assert all(set(row) <= {"EH", "AH"} for row in w)
    # A vowel too short to spare a frame keeps every frame it has, and without the smaller shape painted the jump stays.
    w = mp.shape_weights(["REST"] * 4 + ["AH"] * 2 + ["REST"] * 4, [1.0] * 10, [False] * 10, TABLE)
    assert all(set(row) <= {"AH"} for row in w) and w[4]["AH"] == pytest.approx(0.6)
    bare = mp.shape_table(["AH"], closed_source=True)
    assert all(set(row) <= {"AH"} for row in mp.shape_weights(codes, [1.0] * 24, [False] * 24, bare))


def test_a_change_of_shape_takes_a_quarter_second_at_any_frame_rate():
    assert np.allclose(mp.fade_kernel(16), mp.FADE_KERNEL) and np.allclose(mp.fade_kernel(), mp.FADE_KERNEL)
    for fps, taps in ((8, 3), (16, 5), (24, 7), (25, 7), (30, 9), (32, 9), (50, 13)):
        kernel = mp.fade_kernel(fps)
        assert len(kernel) == taps and kernel.sum() == pytest.approx(1.0) and np.allclose(kernel, kernel[::-1])
    for fps in (16, 24, 32):
        n = 4 * fps
        w = mp.shape_weights(["EH"] * n + ["AH"] * n, [1.0] * (2 * n), [False] * (2 * n), TABLE, fps)
        mixed = sum(1 for row in w if len(row) == 2)
        assert mixed / fps == pytest.approx(0.25, abs=1.5 / fps)
    assert mp.fade_kernel(0).sum() == pytest.approx(1.0)


def test_a_tongue_consonant_shows_the_smaller_shape_and_shapes_fade_into_the_footage():
    codes = ["REST"] * 4 + ["EH"] * 12 + ["REST"] * 4
    narrow = [False] * 8 + [True] * 4 + [False] * 8
    w = mp.shape_weights(codes, [1.0] * 20, narrow, TABLE)
    assert w[0] == {} == w[1] == w[18] == w[19]
    assert 0 < sum(w[2].values()) < sum(w[3].values()) < sum(w[4].values()) < 1         # in from the footage
    assert w[9] == {"BREATH": pytest.approx(0.9), "EH": pytest.approx(0.1)} == w[10]    # the narrowed frames
    assert w[7]["EH"] > 0.5 and w[12]["EH"] > 0.5
    # Without a painted smaller shape the cue keeps its own.
    bare = mp.shape_table(["AH", "EH"], closed_source=True)
    assert mp.shape_weights(codes, [1.0] * 20, narrow, bare)[9] == {"EH": pytest.approx(1.0)}
    assert mp.shape_weights(["EH"] * 5, [0.6] * 5, [False] * 5, bare)[2] == {"EH": pytest.approx(1.0)}


def test_a_closure_is_never_blended_with_its_neighbors():
    codes = ["AH", "AH", "AH", "MBP", "MBP", "AH", "AH", "AH", "FV", "FV", "EH", "EH", "EH"]
    w = mp.shape_weights(codes, [1.0] * 13, [False] * 13, TABLE)
    assert w[3] == {} and w[4] == {}                       # the footage's closed mouth is the closure
    assert w[8] == {"FV": pytest.approx(1.0)} == w[9]
    # A painted closure is cut, not dissolved: beside it the next shape fades in from the footage alone.
    assert all("FV" not in w[i] for i in (6, 7, 10, 11)) and 0.5 < sum(w[10].values()) < 1 and set(w[10]) <= {"EH", "BREATH"}
    # The vowel beside the footage's closure leaves through its smaller shape and is not whole on the last frame.
    assert sum(w[2].values()) < 0.75 and "EH" in w[2] and sum(w[5].values()) < 0.75
    without_fv = mp.shape_table(["AH", "EH"], closed_source=True)
    assert mp.shape_weights(codes, [1.0] * 13, [False] * 13, without_fv)[8] == {}      # FV fell back to the footage
    # A painted closure keeps its own frames too, whatever jump stands beside it.
    painted = mp.shape_table([s for s in mp.PAINTED], closed_source=False)
    w = mp.shape_weights(["REST"] * 3 + ["FV"] * 2 + ["AH"] * 4 + ["MBP"] * 2 + ["AH"] * 4, [1.0] * 15, [False] * 15, painted)
    assert w[3] == {"FV": pytest.approx(1.0)} == w[4] and w[9] == {"MBP": pytest.approx(1.0)} == w[10]
    assert not any(name in mp.CLOSURES for i in (0, 1, 2, 5, 6, 7, 8, 11, 12, 13, 14) for name in w[i])
    w = mp.shape_weights(["FV"] * 3 + ["SH"] * 4, [1.0] * 7, [False] * 7, painted)
    assert w[2] == {"FV": pytest.approx(1.0)} and set(w[3]) == {"SH"} and w[3]["SH"] == pytest.approx(0.7)


def test_the_still_is_fitted_by_mouth_and_nose_whatever_the_brows_do():
    frame = fx.crop_face()
    frame[:, 0] += 12
    frame[:, 1] += 7
    raised = frame.copy()
    raised[33:52, 1] -= 20                                 # brows lifted: not part of the fit
    for marks in (frame, raised):
        M = mp.fit_still(fx.crop_face(), marks)
        assert np.allclose(M, [[1, 0, 12], [0, 1, 7]], atol=0.05)
    assert set(mp.FIT_MARKS) == set(range(52, 87))


def test_the_frames_own_light_is_carried_onto_the_painted_shape():
    still = fx.walk(1, 480, 480)[0]
    shapes = _set(still)
    darker = cv2.convertScaleAbs(still, alpha=0.8, beta=0)                 # the same face in dimmer light
    lab = lambda img: cv2.cvtColor(img.astype(np.float32) / 255, cv2.COLOR_BGR2Lab)
    light = mp.frame_light(darker, still, 9.0)
    assert light.shape == (480, 480, 3) and float(light[..., 0].mean()) < -5
    assert np.abs(lab(still) + light - lab(darker))[..., 0].mean() < 2.0
    painted, alpha, shown = mp.composite_frame(darker, fx.crop_face(), {"AH": 1.0}, shapes)
    drawn = (shapes["images"]["AH"] != still).any(axis=2)
    rim = (alpha > 0.5) & (alpha < 0.95) & ~drawn                           # skin the shape's area reaches around the mouth
    assert rim.sum() > 200 and np.abs(shown[rim].astype(int) - darker[rim]).mean() < 6
    assert np.abs(shapes["images"]["AH"][rim].astype(int) - darker[rim]).mean() > 12
    assert painted[318, 240].mean() < 60                                    # and the mouth is still dark


def test_a_frame_changes_only_inside_its_shapes_own_area():
    crop = fx.walk(1, 480, 480)[0]
    shapes = _set(crop)
    painted, alpha, shown = mp.composite_frame(crop, fx.crop_face(), {}, shapes)
    assert painted is None and alpha is None and shown is crop
    painted, alpha, shown = mp.composite_frame(crop, fx.crop_face(), {"AH": 1.0}, shapes)
    assert shown.dtype == np.uint8 and alpha.shape == (480, 480) and alpha[318, 240] > 0.99 and alpha[60, 60] == 0
    assert np.array_equal(shown[alpha == 0], crop[alpha == 0]) and shown[318, 240].mean() < 60
    part = mp.composite_frame(crop, fx.crop_face(), {"AH": 0.5}, shapes)
    assert part[1][318, 240] == pytest.approx(0.5, abs=0.02) and crop[318, 240].mean() > part[2][318, 240].mean() > shown[318, 240].mean()
    two = mp.composite_frame(crop, fx.crop_face(), {"AH": 0.5, "EH": 0.5}, shapes)[1]
    assert two[318, 240] > 0.99 and two[340, 240] < alpha[340, 240] + 1e-6
    assert mp.composite_frame(crop, None, {"AH": 1.0}, shapes)[0] is None
    assert mp.composite_frame(crop, fx.crop_face(), {"OO": 1.0}, shapes)[0] is None      # a shape the set does not hold


def _grainy(seed=4, strength=6.0):
    """A smooth still, the shape set painted from it, and a frame of the same picture with grain."""
    still = cv2.GaussianBlur(fx.walk(1, 480, 480)[0], (0, 0), 4)
    noise = np.random.default_rng(seed).normal(0, strength, (480, 480, 1))
    shapes = _set(still)
    # The area of a real shape is the whole of its paint mask, skin included, not only the mouth.
    wide = cv2.ellipse(np.zeros((480, 480), np.float32), (240, 330), (95, 80), 0, 0, 360, 1.0, -1)
    shapes["areas"] = {name: cv2.GaussianBlur(wide, (0, 0), 12) for name in shapes["images"]}
    return still, shapes, np.clip(still.astype(np.float32) + noise, 0, 255).astype(np.uint8)


def _detail_ratio(shown, crop, alpha, shapes, film=None):
    """The report's detail meter on the skin the paste covers, clear of the drawn mouth."""
    drawn = cv2.dilate((shapes["images"]["AH"] != shapes["key"]).any(axis=2).astype(np.uint8), np.ones((13, 13), np.uint8))
    zone = (alpha > 0.6) & ~drawn.astype(bool)
    if film:
        shown, crop = (cv2.resize(img, (film, film), interpolation=cv2.INTER_AREA) for img in (shown, crop))
        zone = cv2.resize(zone.astype(np.float32), (film, film), interpolation=cv2.INTER_AREA) > 0.5
    L = lambda img: cv2.cvtColor(img.astype(np.float32) / 255, cv2.COLOR_BGR2Lab)[..., 0]
    assert zone.sum() > 60 * (9 if film is None else 1)
    return lts.detail_ratio(L(shown), L(crop), zone)


def test_a_smooth_painted_shape_takes_the_grain_of_the_footage():
    still, shapes, crop = _grainy()
    for film in (None, 160):
        painted, alpha, shown = mp.composite_frame(crop, fx.crop_face(), {"AH": 1.0}, shapes, film_px=film, frame=7)
        # Without grain the smooth paint reads far under the footage; with it, the same.
        bare = np.clip(np.where(alpha[..., None] > 0, shapes["images"]["AH"] * alpha[..., None] + crop * (1 - alpha[..., None]), crop), 0, 255)
        assert _detail_ratio(bare.astype(np.uint8), crop, alpha, shapes, film) < 0.5
        assert 0.9 <= _detail_ratio(shown, crop, alpha, shapes, film) <= 1.15
        assert np.array_equal(shown[alpha == 0], crop[alpha == 0]) and shown[318, 240].mean() < 80     # the mouth is still dark
        # The same frame again is the same picture; another frame has other grain of the same strength.
        again = mp.composite_frame(crop, fx.crop_face(), {"AH": 1.0}, shapes, film_px=film, frame=7)[2]
        other = mp.composite_frame(crop, fx.crop_face(), {"AH": 1.0}, shapes, film_px=film, frame=8)[2]
        assert np.array_equal(shown, again) and not np.array_equal(shown, other)
        assert 0.9 <= _detail_ratio(other, crop, alpha, shapes, film) <= 1.15


def test_grain_is_only_ever_added_and_only_where_the_footage_has_more():
    still, shapes, crop = _grainy()
    # Footage as smooth as the still: nothing is added, whatever the frame's number.
    one = mp.composite_frame(still, fx.crop_face(), {"AH": 1.0}, shapes, frame=1)
    two = mp.composite_frame(still, fx.crop_face(), {"AH": 1.0}, shapes, frame=2)
    assert np.array_equal(one[0], two[0]) and np.array_equal(one[2], two[2])
    # A painted shape grainier than the footage is left as it is.
    rough = {**shapes, "key": crop, "images": {"AH": cv2.ellipse(crop.copy(), (240, 318), (36, 30), 0, 0, 360, (14, 14, 22), -1)}}
    rough["areas"] = {"AH": mp.change_area(rough["images"]["AH"], crop)}
    one = mp.composite_frame(still, fx.crop_face(), {"AH": 1.0}, rough, frame=1)
    two = mp.composite_frame(still, fx.crop_face(), {"AH": 1.0}, rough, frame=2)
    assert np.array_equal(one[0], two[0])
    painted = np.full((480, 480, 3), 120.0, np.float32)
    assert mp.add_grain(painted, still, np.zeros((480, 480), np.float32)) is painted               # no paste, no skin to read


def test_paint_stays_on_the_frames_own_face():
    marks = fx.crop_face()
    face, gave_way = mp.face_limit(marks, 480)
    assert face.shape == (480, 480) and face.dtype == np.float32 and not gave_way
    assert face[318, 240] > 0.99 and face[318, 240 + 60] > 0.99            # the mouth and the cheek beside it
    assert face[318, 240 + 140] < 0.05 and face[318, 240 - 140] < 0.05     # past the outline at the mouth's height
    assert face[228 + 180 + 20, 240] > 0.5                                 # under the chin, where an opened jaw goes
    # A head turned so that one side of the outline runs close by the mouth: the paint ends there.
    turned = marks.copy()
    right = turned[:33, 0] > 240
    turned[:33, 0] = np.where(right, 240 + (turned[:33, 0] - 240) * 0.55, turned[:33, 0])
    narrow, gave_way = mp.face_limit(turned, 480)
    assert not gave_way and narrow[318, 240 + 100] < 0.05 < 0.9 < face[318, 240 + 100] and narrow[318, 240] > 0.99
    crop = fx.walk(1, 480, 480)[0]
    shapes = _set(crop)
    shapes["areas"] = {name: np.ones((480, 480), np.float32) for name in shapes["images"]}      # an area that claims everything
    alpha = mp.composite_frame(crop, turned, {"AH": 1.0}, shapes)[1]
    assert alpha[318, 240] > 0.99 and alpha[318, 240 + 100] < 0.05 and alpha[60, 240] == 0
    # An outline that crosses the lips is a face in profile or a bad reading: the lips keep full weight, and it is said.
    crossing = marks.copy()
    crossing[:33, 0] = np.where(right, 240 + (crossing[:33, 0] - 240) * 0.2, crossing[:33, 0])
    kept, gave_way = mp.face_limit(crossing, 480)
    lips = np.zeros((480, 480), np.uint8)
    cv2.fillPoly(lips, [np.round(crossing[list(mp.OUTER)]).astype(np.int32)], 1)
    assert gave_way and kept[lips > 0].min() > 0.95


def _lab(img):
    return cv2.cvtColor(np.asarray(img).astype(np.float32) / 255, cv2.COLOR_BGR2Lab)


def test_a_shapes_skin_is_brought_to_the_stills_tone_and_its_mouth_is_not():
    still = cv2.GaussianBlur(fx.walk(1, 480, 480)[0], (0, 0), 3)
    marks = fx.crop_face()
    drifted = _lab(still)
    inside = cv2.GaussianBlur(cv2.ellipse(np.zeros((480, 480), np.float32), (240, 330), (95, 80), 0, 0, 360, 1.0, -1), (0, 0), 9)
    drifted[..., 0] += 3 * inside                                          # the painter's skin: lighter and pinker
    drifted[..., 1] += 3 * inside
    shape = np.clip(cv2.cvtColor(drifted, cv2.COLOR_Lab2BGR) * 255 + 0.5, 0, 255).astype(np.uint8)
    cv2.ellipse(shape, (240, 318), (36, 30), 0, 0, 360, (14, 14, 22), -1)
    fixed, skin = mp.skin_to_still(shape, still, marks)
    cheek = np.zeros((480, 480), bool)
    cheek[365:395, 215:265] = True                                         # skin inside the paint, clear of the lips
    off = lambda img: float(np.linalg.norm((_lab(img) - _lab(still))[cheek].mean(0)))
    assert off(shape) > 3.5 and off(fixed) < 0.7 and skin[cheek].min() > 0.9
    lips = np.zeros((480, 480), np.uint8)
    cv2.fillPoly(lips, [np.round(marks[list(mp.OUTER)]).astype(np.int32)], 1)
    assert skin[lips > 0].max() < 0.05 and np.array_equal(fixed[318, 240], shape[318, 240]) and fixed[318, 240].mean() < 40
    same, _ = mp.skin_to_still(still, still, marks)
    assert np.abs(same.astype(int) - still).max() <= 1


def test_skin_under_the_paste_takes_the_frames_own_shading():
    still = cv2.GaussianBlur(fx.walk(1, 480, 480)[0], (0, 0), 3)
    shapes = _set(still)
    wide = cv2.ellipse(np.zeros((480, 480), np.float32), (240, 330), (95, 80), 0, 0, 360, 1.0, -1)
    shapes["areas"] = {name: cv2.GaussianBlur(wide, (0, 0), 12) for name in shapes["images"]}
    # The frame has a crease on the chin the still does not: a dark line 8 px wide.
    crop = still.copy()
    crop[372:380, 205:275] = (crop[372:380, 205:275] * 0.8).astype(np.uint8)
    crease = np.zeros((480, 480), bool)
    crease[374:378, 215:265] = True
    without = mp.composite_frame(crop, fx.crop_face(), {"AH": 1.0}, shapes)[2]
    shapes["skins"] = {name: mp.skin_to_still(image, still, fx.crop_face())[1] for name, image in shapes["images"].items()}
    shown = mp.composite_frame(crop, fx.crop_face(), {"AH": 1.0}, shapes)[2]
    miss = lambda img: float(np.abs(_lab(img)[..., 0] - _lab(crop)[..., 0])[crease].mean())
    assert miss(shown) < 0.5 * miss(without) and shown[318, 240].mean() < 60          # and the mouth is still the paint's
