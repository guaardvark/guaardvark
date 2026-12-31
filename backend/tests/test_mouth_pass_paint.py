"""The paint stage over synthetic footage. The shapes are the key crop with a dark mouth drawn in and
its marks laid by hand; there is no painter and no face model here, and frames are checked before the encode."""
import json
import shutil

import cv2
import numpy as np
import pytest

from backend.services import long_take_seams as lts, mouth_pass as mp
from backend.tests import mouth_fixtures as fx

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg writes the test clips")
# The vowel fades in from the first frame; the closure and what follows it are the footage.
CODES = ["REST"] * 2 + ["AH"] * 6 + ["MBP"] * 2 + ["REST"] * 2


@pytest.fixture()
def footage(tmp_path):
    video = fx.write(fx.walk(12, 832, 480), tmp_path / "take.mp4")
    track = fx.track([(416, 240)] * 12, 95, 832, 480, box_h=128.6)
    plan = mp.crop_plan(track, anchor="mouth")
    source = list(lts._frames(video))
    key = mp.cut_crop(source[0], plan["boxes"][0], mp.PAINT_PX)
    key_marks = mp.to_crop(track["frames"][0]["marks"], plan["boxes"][0])
    mx, my = (int(round(2 * v)) for v in key_marks[52:72].mean(0))
    folder = tmp_path / "shapes_test"
    folder.mkdir()
    cv2.imwrite(str(folder / "key.png"), key)
    record = {"schema": "mouth_shapes/1", "key": "test", "painter": "test", "passed": 2, "paint_px": mp.PAINT_PX,
              "key_marks": key_marks.tolist(), "shapes": {"MBP": {"ok": True, "from": "footage"}},
              "table": mp.shape_table(["AH", "EH"], closed_source=True)}
    for name, tall, ok in (("AH", 60, True), ("EH", 32, True), ("OO", 20, False)):
        shape = key.copy()
        cv2.ellipse(shape, (mx, my), (72, tall), 0, 0, 360, (14, 14, 22), -1)
        cv2.imwrite(str(folder / f"{name}.png"), shape)
        cv2.imwrite(str(folder / f"{name}_area.png"), (mp.change_area(shape, key) * 255).astype(np.uint8))
        record["shapes"][name] = {"file": f"{name}.png", "area": f"{name}_area.png", "ok": ok, "from": "paint"}
    (folder / "shapes.json").write_text(json.dumps(record))
    cues = {"frames": CODES, "open": [1.0] * 12, "narrow": [False] * 12, "fps": 16.0, "t0": 0.0}
    return {"video": video, "track": track, "plan": plan, "source": source, "cues": cues, "shapes": mp.load_shapes(str(folder))}


def _run(f, **kw):
    return list(mp.painted_frames(f["video"], f["track"], f["cues"], f["shapes"], f["plan"], **kw))


def test_only_shapes_that_passed_are_loaded_at_the_size_the_pass_works_at(footage):
    shapes = footage["shapes"]
    assert set(shapes["images"]) == {"AH", "EH"} == set(shapes["areas"]) and shapes["table"]["OO"] == "REST"
    assert shapes["key"].shape == (480, 480, 3) and shapes["images"]["AH"].shape == (480, 480, 3)
    assert set(shapes["skins"]) == {"AH", "EH"} and shapes["skins"]["AH"].shape == (480, 480)
    assert shapes["areas"]["AH"].dtype == np.float32 and 0.99 < shapes["areas"]["AH"].max() <= 1.0


def test_nothing_outside_the_box_changes_and_rest_and_closure_frames_are_the_footage(footage):
    out = _run(footage)
    assert len(out) == 12 and max(row[3] for row in out) == 0
    for i in (8, 9, 10, 11):                               # the closures, which the footage is, and at rest
        assert np.array_equal(out[i][0], footage["source"][i]) and out[i][1] is None and out[i][2] is None
    for i in range(8):                                     # frame 0 fades in, a tenth of a shape
        x, y, side, _ = footage["plan"]["boxes"][i]
        changed = np.any(out[i][0] != footage["source"][i], axis=2)
        assert changed.any() and not changed[:y].any() and not changed[y + side:].any()
        assert not changed[:, :x].any() and not changed[:, x + side:].any()
        assert out[i][1].shape == (480, 480, 3) and out[i][2].shape == (480, 480)
    assert out[0][2].max() < 0.3 < out[4][2].max()


def test_only_the_chosen_clips_are_painted(footage):
    out = _run(footage, spans=[(0, 4)])
    assert all(np.array_equal(out[i][0], footage["source"][i]) for i in range(4, 12))
    assert not np.array_equal(out[3][0], footage["source"][3])


def test_frames_without_a_face_or_at_the_edge_are_left_as_shot(footage, monkeypatch):
    footage["track"]["frames"][4] = None
    out = _run(footage)
    assert out[4][4] == "noface" and np.array_equal(out[4][0], footage["source"][4])
    monkeypatch.setattr(mp, "EDGE_ALPHA", -1.0)            # every painted frame now counts as at the edge
    edge = _run(footage)
    assert edge[3][4] == "edge" and np.array_equal(edge[3][0], footage["source"][3])


def test_the_take_is_written_once_at_its_own_rate_with_its_patches_and_its_mask(footage, tmp_path):
    got = mp.paint_take(footage["video"], str(tmp_path / "painted.mp4"), footage["track"], footage["cues"], footage["shapes"],
                        patch_out=str(tmp_path / "patch.mp4"), alpha_out=str(tmp_path / "alpha.mp4"))
    assert got["frames"] == 12 and got["outside_change_max"] == 0 and got["painted"] == 8 and got["left"] == {"noface": [], "edge": []}
    assert got["plan"]["anchor"] == "mouth" and lts._fps(got["video"]) == 16.0
    assert len(list(lts._frames(got["video"]))) == 12 and lts._frame_size(got["patch"]) == (480, 480)
    alphas = list(lts._frames(got["alpha"]))
    assert len(alphas) == 12 and alphas[10].max() == 0 and alphas[4].max() > 250
    assert got["painted_frames"] == [i for i, weight in enumerate(alphas) if weight.max() > 0] and len(got["painted_frames"]) == 8
    with pytest.raises(ValueError, match="no face"):
        mp.paint_take(footage["video"], str(tmp_path / "x.mp4"), fx.track([(416, 240)] * 12, 95, 832, 480, missing=range(12)),
                      footage["cues"], footage["shapes"])
