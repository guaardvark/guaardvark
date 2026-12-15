"""The tremble measure: motion that reverses from one native frame to the next.

The clips are real H.264 files written with PyAV from a textured pattern that
pans, jitters or holds still, so the measure reads them the way it reads a render.
"""
import json

import pytest

pytest.importorskip("av")
cv2 = pytest.importorskip("cv2")

import numpy as np  # noqa: E402

from backend.services import video_consistency_metrics as vcm  # noqa: E402
from backend.tests.fixtures.video_quality_clips import write_clip  # noqa: E402

WIDTH, HEIGHT, FRAMES = 320, 192, 33


def _texture() -> np.ndarray:
    """Smooth, high-contrast blobs on a canvas wider than the frame, so a crop can travel."""
    rng = np.random.default_rng(7)
    noise = rng.integers(0, 256, (HEIGHT + 80, WIDTH + 240, 3)).astype(np.float32)
    soft = cv2.GaussianBlur(noise, (0, 0), 4)
    return np.clip((soft - soft.mean()) * 6 + 128, 0, 255).astype(np.uint8)


TEXTURE = _texture()


def _view(x: int, y: int = 0) -> np.ndarray:
    return np.ascontiguousarray(TEXTURE[40 + y:40 + y + HEIGHT, 40 + x:40 + x + WIDTH])


def _with_subject(offset: int) -> np.ndarray:
    """A still background with one patch placed ``offset`` px from its home."""
    frame = _view(0).copy()
    x = 120 + offset
    frame[60:140, x:x + 96] = TEXTURE[:80, :96]
    return frame


def _interpolated(frames):
    """2x frame interpolation as a blend: native frames stay on the even indexes."""
    out = []
    for a, b in zip(frames, frames[1:]):
        out += [a, ((a.astype(np.uint16) + b) // 2).astype(np.uint8)]
    return out + [frames[-1]]


PAN = [_view(2 * i) for i in range(FRAMES)]
JITTER = [_view(3 * (i % 2)) for i in range(FRAMES)]


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    root = tmp_path_factory.mktemp("tremble")
    return {
        "pan": write_clip(root / "pan.mp4", PAN),
        "jitter": write_clip(root / "jitter.mp4", JITTER),
        "pan_jitter": write_clip(root / "pan_jitter.mp4", [_view(2 * i + 3 * (i % 2)) for i in range(FRAMES)]),
        "static": write_clip(root / "static.mp4", [_view(0)] * FRAMES),
        "subject_tremble": write_clip(
            root / "subject_tremble.mp4", [_with_subject(3 * (i % 2)) for i in range(FRAMES)]),
        "subject_slide": write_clip(root / "subject_slide.mp4", [_with_subject(2 * i) for i in range(FRAMES)]),
        "jitter_2x": write_clip(root / "jitter_2x.mp4", _interpolated(JITTER), fps=32),
        "pan_2x": write_clip(root / "pan_2x.mp4", _interpolated(PAN), fps=32),
        "short": write_clip(root / "short.mp4", PAN[:3]),
    }


def test_a_smooth_pan_does_not_reverse(made):
    out = vcm.measure_tremble(made["pan"])
    assert out["measured"] and out["frames"] == FRAMES and not out["static"]
    assert out["native_stride"] == 1 and out["stride_source"] == "fps_guess"
    assert out["reversal_local"] < 0.05 and out["reversal_global"] < 0.05
    assert 1.6 < out["d2_d1"] < 2.2
    assert 1.5 < out["motion_px"] < 2.5  # the pan moves 2 px a frame


def test_a_jittering_frame_reverses(made):
    out = vcm.measure_tremble(made["jitter"])
    assert out["measured"] and not out["static"]
    assert out["reversal_local"] > 0.9 and out["reversal_global"] > 0.9
    assert out["d2_d1"] < 0.3


def test_jitter_on_top_of_a_pan_still_reverses(made):
    out = vcm.measure_tremble(made["pan_jitter"])
    assert out["reversal_local"] > 0.9 and out["reversal_global"] > 0.9
    assert out["d2_d1"] < vcm.measure_tremble(made["pan"])["d2_d1"]


def test_a_static_clip_is_measured_with_no_alarming_figure(made):
    out = vcm.measure_tremble(made["static"])
    assert out["measured"] and out["static"]
    assert out["motion"] < vcm.TREMBLE_SETTINGS["static_diff"]["value"]
    assert out["active_share"] == 0
    assert out["d2_d1"] is None and out["reversal_local"] is None and out["reversal_global"] is None


def test_a_trembling_subject_shows_locally_and_not_globally(made):
    out = vcm.measure_tremble(made["subject_tremble"])
    assert not out["static"] and 0 < out["active_share"] < 0.6
    assert out["reversal_local"] > 0.9 and out["d2_d1"] < 0.3
    # The frame's median block does not move, so there is no whole-frame figure.
    assert out["reversal_global"] is None


def test_a_sliding_subject_does_not_reverse(made):
    out = vcm.measure_tremble(made["subject_slide"])
    assert not out["static"]
    assert out["reversal_local"] < 0.05 and out["d2_d1"] > 1.5


def test_interpolated_frames_hide_the_jitter_and_the_native_stride_finds_it(made):
    native = vcm.measure_tremble(made["jitter_2x"], native_stride=2)
    assert native["native_stride"] == 2 and native["stride_source"] == "given"
    assert native["frames"] == FRAMES
    assert native["reversal_local"] > 0.9 and native["d2_d1"] < 0.3
    every_frame = vcm.measure_tremble(made["jitter_2x"], native_stride=1)
    assert every_frame["reversal_local"] < native["reversal_local"] - 0.3
    assert every_frame["d2_d1"] > 0.7


def test_a_32_fps_clip_is_read_as_2x_interpolated_when_no_stride_is_given(made):
    out = vcm.measure_tremble(made["pan_2x"])
    assert out["native_stride"] == 2 and out["stride_source"] == "fps_guess"
    assert out["frames"] == FRAMES
    assert out["reversal_local"] < 0.05 and 1.6 < out["d2_d1"] < 2.2


def test_a_long_clip_is_capped_to_its_middle(made):
    out = vcm.measure_tremble(made["pan"], max_frames=9)
    assert out["measured"] and out["frames"] == 9


def test_what_cannot_be_measured_says_why_and_never_raises(made, tmp_path):
    missing = vcm.measure_tremble(tmp_path / "none.mp4")
    assert missing["measured"] is False and "no file" in missing["reason"]
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    assert vcm.measure_tremble(broken)["measured"] is False
    short = vcm.measure_tremble(made["short"])
    assert short["measured"] is False and "3 native frames" in short["reason"]


def test_the_result_is_json_serializable(made):
    for name in ("pan", "jitter", "static"):
        assert json.loads(json.dumps(vcm.measure_tremble(made[name])))["measured"] is True


def test_the_clip_record_carries_tremble_and_it_never_flags(made):
    from backend.services.batch_video_generator import clip_quality_record

    quality = clip_quality_record(str(made["jitter_2x"]), interpolation=2)
    assert quality["tremble"]["measured"] and quality["tremble"]["native_stride"] == 2
    assert quality["tremble"]["reversal_local"] > 0.9
    assert quality["flagged"] is False and quality["flags"] == []
    assert vcm.review_hold(quality) is None


def test_the_clip_record_guesses_the_stride_when_no_multiplier_is_given(made):
    from backend.services.batch_video_generator import clip_quality_record

    tremble = clip_quality_record(str(made["pan_2x"]))["tremble"]
    assert tremble["native_stride"] == 2 and tremble["stride_source"] == "fps_guess"
