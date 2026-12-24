import numpy as np

from backend.services import mouth_pass as mp
from backend.tests import mouth_fixtures as fx


def test_the_proof_walks_face_gets_a_160_px_box():
    t = fx.track([(400 + i, 200 + 0.5 * i) for i in range(40)], 95, 832, 480, box_h=128.6)
    plan = mp.crop_plan(t)
    assert plan["side"] == 160 and plan["pass_px"] == 480 and plan["frames"] == 40 and plan["face_frames"] == 40
    assert all(b[2] == b[3] == 160 for b in plan["boxes"])
    assert all(0 <= b[0] <= 832 - 160 and 0 <= b[1] <= 480 - 160 for b in plan["boxes"])


def test_gaps_in_the_track_are_bridged_not_dropped():
    centers = [(300 + 2 * i, 240) for i in range(30)]
    whole = mp.crop_plan(fx.track(centers, 95, 832, 480, box_h=128.6))
    holed = mp.crop_plan(fx.track(centers, 95, 832, 480, box_h=128.6, missing=range(10, 16)))
    assert holed["frames"] == 30 and holed["face_frames"] == 24
    assert max(abs(a[0] - b[0]) for a, b in zip(whole["boxes"], holed["boxes"])) <= 1
    assert mp.crop_plan(fx.track(centers, 95, 832, 480, missing=range(30))) is None


def test_a_vertical_take_gets_a_box_inside_its_frame():
    t = fx.track([(60, 800)] * 12, 300, 480, 832, fps=24.0, box_h=400)
    plan = mp.crop_plan(t)
    assert plan["side"] == 480  # 1.25 x 400 = 500 does not fit a 480 px wide frame
    assert all(b[0] == 0 and b[1] == 832 - 480 for b in plan["boxes"])


def test_points_move_into_crop_pixels():
    assert np.allclose(mp.to_crop(np.float32([[420, 260]]), [400, 200, 160, 160]), [[60, 180]])


def test_mask_and_zones_keep_lips_out_of_the_skin_ring():
    mask = mp.paste_mask()
    assert mask.shape == (480, 480) and 0.99 < mask[318, 240] <= 1.0 and mask[40, 240] < 0.01
    closed = fx.marks(240, 200, 285, opening=0.0)
    wide = fx.marks(240, 200, 285, opening=0.12)
    z = mp.zones(mask, closed, wide)
    assert z["ring"].sum() > 500 and not (z["ring"] & z["mouth"]).any()
    assert z["rest"].sum() > 500 and not (z["rest"] & (mask > 0.02)).any()
    assert z["inner"].sum() >= 150 and mp.zones(mask, closed)["inner"].sum() == 0
    chin = mp.zones(mask)
    assert set(chin) == {"ring"} and chin["ring"][375, 240] and not chin["ring"][300, 240]
    assert abs(mp.opening(wide) - 0.12) < 1e-3 and mp.opening(closed) < 1e-6
