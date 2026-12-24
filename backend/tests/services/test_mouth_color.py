import numpy as np
import pytest

from backend.services import video_consistency_metrics as vcm

# Pairs 1 to 4 and 17 of the published CIEDE2000 test data (Sharma, Wu, Dalal 2005). Check the
# expected values against the published table, not against this code.
SHARMA = [
    ([50.0, 2.6772, -79.7751], [50.0, 0.0, -82.7485], 2.0425),
    ([50.0, 3.1571, -77.2803], [50.0, 0.0, -82.7485], 2.8615),
    ([50.0, 2.8361, -74.0200], [50.0, 0.0, -82.7485], 3.4412),
    ([50.0, -1.3802, -84.2814], [50.0, 0.0, -82.7485], 1.0000),
    ([50.0, 2.5, 0.0], [50.0, 0.0, -2.5], 4.3065),
]


@pytest.mark.parametrize("a, b, want", SHARMA)
def test_ciede2000_matches_the_published_pairs(a, b, want):
    assert abs(float(vcm.ciede2000(a, b)) - want) < 1e-4
    assert abs(float(vcm.ciede2000(b, a)) - want) < 1e-4


def _face(lip_a=21.0):
    lab = np.zeros((120, 120, 3), np.float32)
    lab[...] = (65.0, 12.0, 15.0)                      # skin
    lips = np.zeros((120, 120), bool); lips[50:70, 30:90] = True
    core = np.zeros((120, 120), bool); core[56:64, 30:90] = True   # 40 % of the loose zone is lip
    lab[core] = (50.0, lip_a, 15.0)
    ring = np.zeros((120, 120), bool); ring[90:110, 30:90] = True
    return lab, lips, ring


def test_lip_color_is_the_lip_not_the_loose_outline():
    lab, lips, _ = _face()
    assert np.allclose(vcm.lip_color(lab, lips), (50.0, 21.0, 15.0), atol=0.01)
    assert vcm.lip_color(lab, np.zeros((120, 120), bool)) is None


def test_redder_lips_read_as_chroma_gain_and_darker_skin_as_dL():
    src, lips, ring = _face(21.0)
    res, _, _ = _face(27.0)
    res[ring] -= (3.2, 0.0, 0.0)
    lip = vcm.lip_shift(res, src, lips, lips, ring)
    assert abs(lip["chroma_source"] - 9.0) < 0.01 and abs(lip["chroma_gain"] - 6.0) < 0.01 and abs(lip["da"] - 6.0) < 0.01
    skin = vcm.skin_shift(res, src, ring)
    assert abs(skin["dL"] + 3.2) < 0.01 and 2.0 < skin["dE"] < 4.0
    same = vcm.skin_shift(src, src, ring)
    assert same["dE"] < 1e-6


def test_inner_mouth_counts_teeth_and_dark():
    lab, _, ring = _face()
    inner = np.zeros((120, 120), bool); inner[40:60, 40:60] = True      # 400 px
    lab[40:60, 40:50] = (72.0, 2.0, 6.0)                                # teeth: bright, little color
    lab[40:60, 50:60] = (20.0, 8.0, 6.0)                                # the dark of the mouth
    got = vcm.inner_mouth(lab, inner, vcm.zone_mean(lab, ring))
    assert abs(got["teeth_frac"] - 0.5) < 0.01 and abs(got["dark_frac"] - 0.5) < 0.01
    assert abs(got["teeth_L_minus_skin"] - 7.0) < 0.01 and got["inner_L_std"] > 20
    small = np.zeros((120, 120), bool); small[0:5, 0:5] = True
    assert vcm.inner_mouth(lab, small, vcm.zone_mean(lab, ring)) is None
