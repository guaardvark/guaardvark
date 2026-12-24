import cv2
import numpy as np
import pytest

from backend.services import mouth_pass as mp
from backend.tests import mouth_fixtures as fx

KEY = fx.marks(240, 228, 300)


def _mouth(opening=0.0, width=1.0, shift=(0.0, 0.0), turn_deg=0.0):
    """KEY with its mouth marks widened, moved or turned about the mouth's center."""
    m = fx.marks(240, 228, 300, opening=opening)
    center = m[52:72].mean(0)
    a = np.radians(turn_deg)
    turn = np.float32([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    m[52:72] = ((m[52:72] - center) * np.float32([width, 1.0])) @ turn.T + center + np.float32(shift)
    return m


def test_shape_words_name_no_one_and_the_prompt_describes_the_picture_first():
    assert len(mp.PAINTED) == 10 and set(mp.SHAPE_WORDS) == set(mp.PAINTED) and "REST" not in mp.PAINTED
    for shape in mp.PAINTED:
        words = set(mp.shape_prompt(shape).lower().replace(",", " ").replace(".", " ").split())
        assert not {"her", "his", "she", "he", "woman", "man"} & words and "softly:" in mp.shape_prompt(shape)
    prompt = mp.shape_prompt("OO", "A hiker in a gray hood at dusk in falling snow")
    assert prompt.startswith("A hiker in a gray hood") and "unpainted lips" in prompt and prompt.endswith(mp.SHAPE_WORDS["OO"])
    assert "centered under the nose" in prompt and "centered under the nose" not in mp.shape_prompt("AH")
    assert mp.shape_prompt("AH").startswith(mp.SCENE_FALLBACK)


def test_rounded_shapes_are_painted_through_a_tighter_mask_sized_from_the_mouth():
    marks = fx.marks(480, 456, 600)                      # the 480 crop's face at 960: a mouth 216 px wide
    cx, cy = (int(v) for v in marks[52:72].mean(0))
    wide, tight = mp.paint_mask(marks, "AH"), mp.paint_mask(marks, "OO")
    assert wide.shape == tight.shape == (960, 960) and wide[cy + 20, cx] > 0.99 and tight[cy, cx] > 0.99
    assert wide[cy + 150, cx] > 0.5 and tight[cy + 150, cx] < 0.05 and wide.sum() > 2 * tight.sum()
    assert max(wide[0].max(), wide[-1].max(), wide[:, 0].max(), wide[:, -1].max()) < 0.01
    half = mp.paint_mask(fx.marks(240, 228, 300), "AH", 480)
    assert abs(half.sum() * 4 - wide.sum()) < 0.02 * wide.sum()


def test_every_painted_shape_names_one_of_the_three_masks():
    assert set(mp.SHAPE_MASKS) == set(mp.PAINTED) and set(mp.SHAPE_MASKS.values()) == set(mp.PAINT_MASKS) == {"wide", "medium", "tight"}
    assert {s for s, kind in mp.SHAPE_MASKS.items() if kind == "tight"} == {"FV", "TEETH", "OH", "OO", "SH"} == set(mp.TIGHT_SHAPES)
    assert mp.SHAPE_MASKS["EE"] == "medium" and all(mp.SHAPE_MASKS[s] == "wide" for s in ("BREATH", "MBP", "EH", "AH")) and mp.SHAPE_MASKS["FV"] == "tight"
    for (a, b), (c, d) in zip((mp.PAINT_MASKS[k]["axes"] for k in ("wide", "medium")), (mp.PAINT_MASKS[k]["axes"] for k in ("medium", "tight"))):
        assert a > c and b > d
    marks = fx.marks(480, 456, 600)
    cx, cy = (int(v) for v in marks[52:72].mean(0))
    width = float(np.ptp(marks[52:72, 0]))
    wide, medium, tight = (mp.paint_mask(marks, shape) for shape in ("AH", "EE", "TEETH"))
    assert np.array_equal(tight, mp.paint_mask(marks, "OO")) and wide.sum() > medium.sum() > tight.sum()
    # EE must come out wider than the closed mouth: its mask leaves room beside both corners, the tight one little.
    beside = int(cx + 0.62 * width)
    assert medium[cy, beside] > 0.9 > 0.5 > tight[cy, beside] and medium[cy, cx] > 0.99
    assert medium[cy + int(0.9 * width), cx] < 0.05 < wide[cy + int(0.9 * width), cx]
    # The limits a shape is judged by did not move with its mask.
    assert mp.SHAPE_GEOMETRY["TEETH"]["opening_max"] == 0.085 == mp.SHAPE_GEOMETRY["EE"]["opening_max"] and mp.SHAPE_GEOMETRY["EE"]["width_min"] == 1.03
    for shape in mp.PAINTED:
        said = "centered under the nose" in mp.shape_prompt(shape)
        assert said == (mp.SHAPE_MASKS[shape] != "wide"), shape


def test_a_missing_shape_shows_its_neighbor_and_a_closed_source_is_its_own_closure():
    assert mp.shape_table(mp.PAINTED) == {**{s: s for s in mp.PAINTED}, "REST": "REST"}
    table = mp.shape_table(["EH", "OO"], closed_source=True)
    assert (table["AH"], table["OH"], table["EE"], table["FV"], table["BREATH"], table["MBP"]) == ("EH", "OO", "EH", "REST", "REST", "REST")
    assert mp.shape_table(["MBP", "EE", "OO"]) is None


def test_the_three_failures_the_painter_made_are_caught():
    # painted down and to the side, and turned toward profile (OO, SH, OH through the wide mask)
    assert mp.shape_check("OO", _mouth(width=0.8, shift=(18, 15)), KEY)["why"] == "the mouth moved"
    assert mp.shape_check("SH", _mouth(width=0.9, turn_deg=12), KEY)["why"] == "the mouth turned"
    # in place and not rounded (OH on another seed)
    assert mp.shape_check("OH", _mouth(opening=0.05, width=1.0), KEY)["why"] == "the mouth is not rounded"
    assert mp.shape_check("OH", _mouth(opening=0.05, width=0.85), KEY)["ok"] is True
    # a black box with no upper lip (AH)
    assert mp.shape_check("AH", _mouth(opening=0.10), KEY, {"dark_frac": 0.98, "teeth_frac": 0.0})["why"] == "the mouth is a dark hole"
    assert mp.shape_check("AH", _mouth(opening=0.10, width=0.4), KEY)["why"] == "the lips are missing"
    assert mp.shape_check("AH", None, KEY)["why"] == "the face was not found"
    assert mp.shape_check("AH", _mouth(opening=0.10), KEY, {"dark_frac": 0.6, "teeth_frac": 0.1})["ok"] is True


def test_each_shape_has_its_own_geometry_and_only_the_lips_are_read():
    assert mp.shape_check("AH", _mouth(opening=0.03), KEY)["why"] == "the mouth did not open"
    assert mp.shape_check("EE", _mouth(opening=0.02, width=1.0), KEY)["why"] == "the mouth is not spread"
    assert mp.shape_check("EE", _mouth(opening=0.02, width=1.08), KEY)["ok"] is True
    assert mp.shape_check("MBP", _mouth(opening=0.08), KEY)["why"] == "the lips did not close"
    assert mp.shape_check("TEETH", _mouth(opening=0.02), KEY, {"dark_frac": 0.3, "teeth_frac": 0.0})["why"] == "no teeth show"
    assert mp.shape_check("TEETH", _mouth(opening=0.02), KEY, None)["ok"] is True      # not read is not judged
    brows_misread = _mouth(opening=0.02)
    brows_misread[33:52] += 25                            # a re-read that puts the brows elsewhere changes nothing
    assert mp.shape_check("EH", brows_misread, KEY)["ok"] is True
    assert mp.shape_check("EH", _mouth(opening=0.02), KEY, None, outside=9)["why"] == "the picture changed outside the mask"
    assert mp.tallest({"AH": 0.05, "EH": 0.07, "OH": 0.04}) == ["AH"] and mp.tallest({"AH": 0.09, "EH": 0.07}) == []


def test_a_shape_opened_further_than_a_softly_sung_line_is_refused():
    assert set(mp.PAINTED) - {"MBP"} == {s for s, limits in mp.SHAPE_GEOMETRY.items() if "opening_max" in limits}
    # what the first product set read: a yawning AH and a TEETH with oversized teeth
    assert mp.shape_check("AH", _mouth(opening=0.195), KEY)["why"] == "the mouth is open too far"
    assert mp.shape_check("TEETH", _mouth(opening=0.096), KEY, {"dark_frac": 0.2, "teeth_frac": 0.5})["why"] == "the mouth is open too far"
    # and the shapes of that set that looked right
    looked_right = {"BREATH": 0.065, "EH": 0.087, "OH": 0.068, "OO": 0.071, "SH": 0.061, "FV": 0.077}
    for shape, opening in looked_right.items():
        width = 0.8 if shape in mp.TIGHT_SHAPES else 1.0
        assert mp.shape_check(shape, _mouth(opening=opening, width=width), KEY)["ok"] is True, shape
    for shape, limits in mp.SHAPE_GEOMETRY.items():
        if "opening_max" not in limits:
            continue
        width = 0.8 if shape in mp.TIGHT_SHAPES else 1.08 if shape == "EE" else 1.0
        assert mp.shape_check(shape, _mouth(opening=limits["opening_max"], width=width), KEY)["ok"] is True, shape
        assert mp.shape_check(shape, _mouth(opening=limits["opening_max"] + 0.01, width=width), KEY)["why"] == "the mouth is open too far"
    assert mp.shape_check("AH", _mouth(opening=0.10), KEY)["ok"] is True


def _still_and_shape():
    """A flat skin-colored still with lips, and the same picture with redder lips around a dark opening."""
    marks = fx.marks(480, 456, 600)
    lab = np.zeros((960, 960, 3), np.float32)
    lab[..., 0], lab[..., 1], lab[..., 2] = 62, 10, 16
    lips = np.zeros((960, 960), np.uint8)
    cv2.fillPoly(lips, [np.round(marks[list(mp.OUTER)]).astype(np.int32)], 1)
    still_lab, shape_lab = lab.copy(), lab.copy()
    still_lab[lips > 0] = (55, 20, 12)
    shape_lab[cv2.dilate(lips, np.ones((9, 9), np.uint8)) > 0] = (55, 34, 12)
    to_bgr = lambda x: np.clip(cv2.cvtColor(x, cv2.COLOR_Lab2BGR) * 255, 0, 255).astype(np.uint8)
    still, shape = to_bgr(still_lab), to_bgr(shape_lab)
    cx, cy = (int(v) for v in marks[52:72].mean(0))
    cv2.ellipse(shape, (cx, cy), (60, 25), 0, 0, 360, (12, 12, 20), -1)
    return still, shape, marks, lips > 0, (cx, cy)


def test_the_area_a_shape_may_claim_is_where_it_differs_from_the_still():
    still, shape, marks, lips, (cx, cy) = _still_and_shape()
    area = mp.change_area(shape, still, marks)
    assert area.shape == (960, 960) and area[cy, cx] > 0.99 and area[cy - 300, cx] < 0.01 and area[100, 100] == 0
    assert mp.change_area(still, still).max() == 0
    assert mp.outside_change(shape, still, mp.paint_mask(marks, "AH")) == 0
    spoiled = shape.copy()
    spoiled[40:60, 40:60] += 30
    assert mp.outside_change(spoiled, still, mp.paint_mask(marks, "AH")) >= 30


def _painted_through(marks, axes, drop=0.0):
    """A still and a shape that differs from it over an ellipse about the mouth, as a paint through a mask does."""
    still = np.full((960, 960, 3), 150, np.uint8)
    cx, cy = (int(round(v)) for v in marks[52:72].mean(0))
    shape = still.copy()
    cv2.ellipse(shape, (cx, cy + int(drop)), axes, 0, 0, 360, (170, 170, 170), -1)
    cv2.ellipse(shape, (cx, cy), (60, 25), 0, 0, 360, (12, 12, 20), -1)
    return still, shape, (cx, cy)


def _feather(area, cy, cx):
    """The sigma of an area's edge, from where its weight crosses 0.16 and 0.84 on the row through the mouth."""
    row = area[cy, :cx]
    return (int(np.argmax(row > 0.8413)) - int(np.argmax(row > 0.1587))) / 2.0


def _worst_border(area, center):
    """The most weight an area puts on a crop's border when a frame's mouth sits as far from the
    key's as the crop plan allows, on a face a tenth larger."""
    spot, slack, worst = np.float32(mp.ELLIPSE_MASK["center"]) * 960, mp.MASK_SLACK * 960, 0.0
    for dx in (-slack, slack):
        for dy in (-slack, slack):
            to = spot + (dx, dy)
            matrix = np.float32([[1.1, 0, to[0] - 1.1 * center[0]], [0, 1.1, to[1] - 1.1 * center[1]]])
            moved = cv2.warpAffine(area, matrix, (960, 960), flags=cv2.INTER_LINEAR)
            worst = max(worst, moved[0].max(), moved[-1].max(), moved[:, 0].max(), moved[:, -1].max())
    return float(worst)


def test_the_area_is_feathered_as_wide_as_the_crop_has_room_for():
    # The geometry of one real take at 960: a mouth 202 px wide at (487, 602), above the mask's spot.
    marks = fx.marks(487, 434, 561)
    lips = np.zeros((960, 960), np.uint8)
    cv2.fillPoly(lips, [np.round(marks[list(mp.OUTER)]).astype(np.int32)], 1)
    # Through a tight mask there is room for the whole feather, and the key's own lips are replaced whole.
    still, shape, (cx, cy) = _painted_through(marks, (106, 83))
    tight = mp.change_area(shape, still, marks)
    changed = (shape != still).any(axis=2)
    assert _feather(tight, cy, cx) == pytest.approx(40, abs=4) and tight[cy, cx] > 0.99
    assert tight[lips > 0].min() > 0.9 and tight[changed].min() > 0.5 and _worst_border(tight, (cx, cy)) <= mp.EDGE_ALPHA
    # Through the wide mask the paint ends 186 px above the crop's lower border: the feather gives way, a little,
    # and what the paint changed keeps close to half weight at its rim.
    still, shape, (cx, cy) = _painted_through(marks, (160, 145), drop=27)
    wide = mp.change_area(shape, still, marks)
    assert 30 < _feather(wide, cy, cx) <= 41 and wide[cy, cx] > 0.99 and wide[lips > 0].min() > 0.9
    assert wide[(shape != still).any(axis=2)].min() > 0.4 and _worst_border(wide, (cx, cy)) <= mp.EDGE_ALPHA
    # The same paint under a fixed feather of 40 would run off the crop on such frames.
    fixed = cv2.GaussianBlur(changed_grown(shape, still), (0, 0), 40.0)
    assert _worst_border(fixed, (cx, cy)) > mp.EDGE_ALPHA
    # With no room at all the feather stops at its floor, and the frames it runs off are left by the pass.
    still, shape, (cx, cy) = _painted_through(marks, (160, 330))
    assert _feather(mp.change_area(shape, still, marks), cy, cx) == pytest.approx(14, abs=1.5)
    # At the pass's size everything is half as large.
    half = mp.change_area(cv2.resize(shape, (480, 480), interpolation=cv2.INTER_AREA), cv2.resize(still, (480, 480)), marks / 2)
    assert half.shape == (480, 480) and _feather(half, cy // 2, cx // 2) == pytest.approx(7, abs=1.5)


def changed_grown(shape, still):
    changed = (shape != still).any(axis=2).astype(np.uint8)
    return cv2.dilate(changed, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (41, 41))).astype(np.float32)


def test_the_lip_pull_reads_the_paint_and_not_the_areas_feather():
    still, shape, marks, lips, (cx, cy) = _still_and_shape()
    reach, area = mp.paint_reach(shape, still), mp.change_area(shape, still, marks)
    assert reach.shape == (960, 960) and reach[cy, cx] > 0.99 and mp.paint_reach(still, still).max() == 0
    assert (area > 0.5).sum() > 1.5 * (reach > 0.5).sum()            # the area is the wider of the two


def test_painted_lips_are_pulled_to_the_stills_own_lip_color_and_skin_is_not():
    still, shape, marks, lips, (cx, cy) = _still_and_shape()
    pulled, shift = mp.pull_lips_to_still(shape, still, marks, mp.paint_reach(shape, still))
    a_of = lambda img, at: float(cv2.cvtColor(img.astype(np.float32) / 255, cv2.COLOR_BGR2Lab)[..., 1][at].mean())
    rim = lips & (np.abs(np.arange(960)[:, None] - cy) > 30)          # lip pixels clear of the dark opening
    assert a_of(shape, rim) - a_of(still, rim) > 10 and abs(a_of(pulled, rim) - a_of(still, rim)) < 3 and shift[1] < -8
    assert np.array_equal(pulled[:200], shape[:200])
    same, none = mp.pull_lips_to_still(still, still, marks, mp.paint_reach(still, still))
    assert none is None and np.array_equal(same, still)


def test_the_key_frame_is_closed_frontal_and_has_a_face():
    track = fx.track([(400, 200)] * 10, 95, 832, 480, box_h=128.6, missing=(7,))
    track["frames"][3]["marks"] = fx.marks(400, 200, 95, opening=0.10).tolist()
    turned = fx.marks(400, 200, 95)
    turned[52:72, 0] += 12
    track["frames"][5]["marks"] = turned.tolist()
    assert mp.key_frames(track, count=7) == [0, 1, 2, 4, 6, 8, 9]
    assert mp.key_frames(track, first=4, end=8) == [4, 6, 5]


def test_the_cache_key_covers_the_crop_the_painter_the_prompt_and_the_loras():
    a = mp.shapes_key("ab" * 32, "p1", "cd" * 32)
    assert len(a) == 16 and a == mp.shapes_key("ab" * 32, "p1", "cd" * 32)
    assert len({a, mp.shapes_key("ab" * 32, "p2", "cd" * 32), mp.shapes_key("ab" * 32, "p1", "ef" * 32),
                mp.shapes_key("ef" * 32, "p1", "cd" * 32), mp.shapes_key("ab" * 32, "p1", "cd" * 32, ["lora-1"])}) == 5


def test_a_set_kept_under_other_words_or_limits_is_not_read_back(monkeypatch):
    kept = mp.shapes_key("ab" * 32, "p1", "cd" * 32)
    monkeypatch.setitem(mp.SHAPE_WORDS, "EH", mp.SHAPE_WORDS["EH"] + " The tongue rests low.")
    reworded = mp.shapes_key("ab" * 32, "p1", "cd" * 32)
    monkeypatch.setitem(mp.SHAPE_GEOMETRY, "EH", {**mp.SHAPE_GEOMETRY["EH"], "opening_max": 0.09})
    relimited = mp.shapes_key("ab" * 32, "p1", "cd" * 32)
    monkeypatch.setattr(mp, "_CHANGE_BLUR_SIGMA", 22.0)        # the feather its areas were cut with
    refeathered = mp.shapes_key("ab" * 32, "p1", "cd" * 32)
    monkeypatch.setitem(mp.SHAPE_MASKS, "FV", "medium")        # the mask a shape is painted through
    assert len({kept, reworded, relimited, refeathered, mp.shapes_key("ab" * 32, "p1", "cd" * 32)}) == 5
