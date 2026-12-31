"""The patch meters on planted faults: each fault moves its own meter and leaves the others alone."""
import cv2
import numpy as np
import pytest

from backend.services import long_take_seams as lts
from backend.services import video_consistency_metrics as vcm

FILM = 160


def _skin(seed=2):
    rng = np.random.default_rng(seed)
    lab = np.empty((FILM, FILM, 3), np.float32)
    lab[...] = (62.0, 14.0, 16.0)
    lab[..., 0] += cv2.GaussianBlur(rng.normal(0, 3.0, (FILM, FILM)).astype(np.float32), (0, 0), 1.0)
    return lab


def _mask(sigma):
    m = np.zeros((FILM, FILM), np.float32)
    cv2.ellipse(m, (80, 106), (33, 23), 0, 0, 360, 1.0, -1)
    return cv2.GaussianBlur(m, (0, 0), sigma) if sigma else m


def _pasted(src, mask, dL=4.0, da=6.0):
    tinted = src + np.float32([dL, da, 0.0])
    return tinted * mask[..., None] + src * (1 - mask[..., None])


def test_no_change_reads_no_seam():
    src = _skin()
    assert lts.seam_step(src, src, lts.edge_geometry(_mask(7.3)))["value"] < 0.05


def test_a_tint_shows_more_the_harder_the_edge():
    src, geometry = _skin(), lts.edge_geometry(_mask(0))
    wide, narrow, hard = (lts.seam_step(_pasted(src, _mask(s)), src, geometry)["value"] for s in (7.3, 2.0, 0))
    assert wide < 1.0 < narrow < 2.0 < 3.0 < hard < 4.5


def test_the_worst_sector_is_where_the_step_is():
    src, mask = _skin(), _mask(0)
    upper_only = mask.copy(); upper_only[106:, :] = 0
    got = lts.seam_step(_pasted(src, upper_only), src, lts.edge_geometry(mask))
    assert "upper" in lts.SECTOR_NAMES[got["sector"]] and abs(got["px_from_edge"]) <= lts.SEAM_EDGE_PX


def test_edge_mismatch_is_the_unblended_difference_in_the_feather_band():
    src, mask = _skin(), _mask(7.3)
    assert lts.edge_mismatch(src, src, mask) < 1e-6
    assert 4.0 < lts.edge_mismatch(src + np.float32([4.0, 6.0, 0.0]), src, mask) < 9.0
    assert lts.edge_mismatch(src, src, np.ones((FILM, FILM), np.float32)) is None


def test_a_mask_with_no_edge_is_refused():
    with pytest.raises(lts.SeamError):
        lts.edge_geometry(np.ones((FILM, FILM), np.float32))


def _clip(n=24, seed=4):
    """L* of a textured patch that drifts 0.5 px a frame with a little brightness wobble."""
    rng = np.random.default_rng(seed)
    base = cv2.GaussianBlur(rng.normal(0, 6.0, (FILM, FILM * 2)).astype(np.float32), (0, 0), 1.0) + 60.0
    out = []
    for i in range(n):
        shifted = cv2.warpAffine(base, np.float32([[1, 0, -0.5 * i], [0, 1, 0]]), (FILM, FILM), flags=cv2.INTER_LINEAR)
        out.append(shifted + float(rng.normal(0, 0.2)))
    return out


def _readings(result, source, zone):
    hr, hs = [lts.high_pass(f) for f in result], [lts.high_pass(f) for f in source]
    n = len(source)
    boil_r = [lts.boil(hr[i - 1], hr[i], hr[i + 1], zone) for i in range(1, n - 1)]
    boil_s = [lts.boil(hs[i - 1], hs[i], hs[i + 1], zone) for i in range(1, n - 1)]
    detail = float(np.mean([lts.detail_ratio(r, s, zone) for r, s in zip(result, source)]))
    return (detail, lts.ratio_of_means(boil_r, boil_s),
            lts.ratio_of_means(lts.pump([float(f[zone].mean()) for f in result]),
                               lts.pump([float(f[zone].mean()) for f in source])))


ZONE = np.zeros((FILM, FILM), bool)
ZONE[110:150, 40:120] = True


def test_an_untouched_patch_reads_one_on_every_meter():
    src = _clip()
    detail, boil, pump = _readings(src, src, ZONE)
    assert abs(detail - 1) < 1e-6 and abs(boil - 1) < 1e-6 and abs(pump - 1) < 1e-6


def test_a_blurred_patch_is_soft_and_nothing_else():
    src = _clip()
    detail, boil, pump = _readings([cv2.GaussianBlur(f, (0, 0), 1.0) for f in src], src, ZONE)
    assert detail < 0.8 and pump < 1.4


def test_grain_that_changes_every_frame_boils_and_does_not_pump():
    src, rng = _clip(), np.random.default_rng(9)
    detail, boil, pump = _readings([f + rng.normal(0, 2.0, f.shape).astype(np.float32) for f in src], src, ZONE)
    assert boil > 1.5 and detail > 1.25 and pump < 1.4


def test_a_gain_that_changes_every_frame_pumps_and_does_not_boil():
    src, rng = _clip(), np.random.default_rng(9)
    detail, boil, pump = _readings([f * (1 + rng.uniform(-0.04, 0.04)) for f in src], src, ZONE)
    assert pump > 1.4 and 0.75 < boil < 1.5 and 0.8 < detail < 1.25


def test_flow_residual_ignores_steady_motion_and_sees_a_repaint():
    src = _clip()
    steady = lts.flow_residual(src[4], src[5], ZONE)
    repainted = lts.flow_residual(src[4], src[5] + np.random.default_rng(1).normal(0, 4.0, src[5].shape).astype(np.float32), ZONE)
    assert repainted > 2 * steady


def test_small_helpers():
    assert lts.pump([1.0, 3.0, 1.0, None, 2.0]) == [None, 2.0, None, None, None]
    assert lts.ratio_of_means([None, 2.0, 4.0], [1.0, None, 2.0]) == 2.0 and lts.ratio_of_means([], [1.0]) is None
    assert lts.rolling([1.0, 9.0, 2.0, None, 3.0], 3) == [5.0, 2.0, 5.5, None, 3.0]
    assert lts.detail(np.zeros((8, 8), np.float32), np.zeros((8, 8), bool)) is None
