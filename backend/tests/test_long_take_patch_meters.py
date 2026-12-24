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
