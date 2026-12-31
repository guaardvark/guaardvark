import cv2
import numpy as np

from backend.services import long_take_seams as lts


def _cells(n, cell=(96, 72)):
    for i in range(n):
        a = np.full((cell[1], cell[0], 3), 80 + i % 40, np.uint8)
        yield a, a.copy()


def _rows(n, flagged=()):
    return [{"frame": i, "opening": 0.1066 if i == 24 else 0.0, "flags": ["seam"] if i in flagged else [],
             "seam_step": 5.2 if i in flagged else 1.0} for i in range(n)]


def test_layout_b_is_1580_wide_and_241_frames_are_three_sheets(tmp_path):
    paths = lts.mouth_strips(_cells(241), _rows(241), str(tmp_path / "strip"), fps=16.0)
    assert [p.rsplit("/", 1)[1] for p in paths] == ["strip_01.png", "strip_02.png", "strip_03.png"]
    first, last = cv2.imread(paths[0]), cv2.imread(paths[2])
    band = first.shape[0] // 5
    assert first.shape[1] == 1580 and first.shape[0] == 5 * band and last.shape[0] == 6 * band
    assert len(lts.mouth_strips(_cells(257), _rows(257), str(tmp_path / "more"), fps=16.0)) == 4


def test_a_flagged_frame_is_framed_in_red(tmp_path):
    path = lts.mouth_strips(_cells(32), _rows(32, flagged={3}), str(tmp_path / "f"), fps=16.0)[0]
    sheet = cv2.imread(path)
    x3, x4 = lts.STRIP_LEFT + 3 * 96, lts.STRIP_LEFT + 4 * 96
    assert tuple(sheet[1, x3 + 10]) == (0, 0, 255)
    assert tuple(sheet[1, x4 + 10]) != (0, 0, 255)


def test_a_sheet_without_voice_words_or_cues_is_still_written(tmp_path):
    paths = lts.mouth_strips(_cells(16), _rows(16), str(tmp_path / "bare"), fps=24.0)
    assert len(paths) == 1 and cv2.imread(paths[0]) is not None


def test_voice_and_cues_are_drawn_in_their_tracks(tmp_path):
    voice = (np.sin(np.arange(16000) * 0.2) * 12000).astype(np.int16)
    cues = {"t0": 0.0, "cues": [[0.0, 0.5, "MBP", "m", "me", 1.0]], "frames": ["MBP"] * 8 + ["REST"] * 8}
    with_tracks = cv2.imread(lts.mouth_strips(_cells(16), _rows(16), str(tmp_path / "v"), fps=16.0, voice=voice, cues=cues)[0])
    bare = cv2.imread(lts.mouth_strips(_cells(16), _rows(16), str(tmp_path / "b"), fps=16.0)[0])
    wave_top = 2 * 72
    assert (with_tracks[wave_top:wave_top + lts.STRIP_WAVE_H] != bare[wave_top:wave_top + lts.STRIP_WAVE_H]).any()
    words_top = wave_top + lts.STRIP_WAVE_H
    assert (with_tracks[words_top:words_top + lts.STRIP_WORDS_H + lts.STRIP_CUE_H] != bare[words_top:words_top + lts.STRIP_WORDS_H + lts.STRIP_CUE_H]).any()


def test_labels_carry_time_at_the_takes_own_rate():
    assert lts.frame_label(24, 24.0, {"opening": 0.1066, "flags": []}) == "24 1.00s o11"
    assert lts.frame_label(53, 16.0, {"opening": 0.0031, "flags": ["seam"], "seam_step": 5.23}) == "53 3.31s o0 seam5.2"
    assert lts.frame_label(7, 16.0, {"flags": []}) == "7 0.44s"


def test_the_mouth_box_is_fixed_for_the_take_and_bridges_gaps():
    from backend.tests import mouth_fixtures as fx
    marks = [fx.marks(240 + i, 200, 285) for i in range(10)]
    marks[4] = None
    box = lts.mouth_box(marks)
    assert abs(box["width"] - 1.7 * 285 * 0.36) < 2 and abs(box["height"] - box["width"] * 0.75) < 1e-6
    assert len(box["centers"]) == 10 and box["centers"][4][0] > box["centers"][3][0]
    assert lts.mouth_box([None, None]) is None and lts.mouth_box([None], (240, 318, 200))["centers"] == [[240, 318]]
