"""Clip bridge: the joined video's frame rate and where its three parts meet."""
import pytest

from backend.services import clip_bridge
from backend.services.clip_bridge import BridgeError, cadence, layout

OWN = {"rate": "16", "fps": 16, "multiplier": 1, "keep_every": 1, "exact": True}


# --- cadence: clip A's rate, and the interpolation that reaches it -------------

@pytest.mark.parametrize("clip_fps, rate, multiplier, keep_every", [
    (16, "16", 1, 1),
    (32, "32", 2, 1),
    (48, "48", 3, 1),
    (24, "24", 3, 2),      # 16 fps x3 is 48: every second frame is a 24 fps frame
    (8, "8", 1, 2),
    (12, "12", 3, 4),
])
def test_rates_the_bridge_reaches_exactly(clip_fps, rate, multiplier, keep_every):
    assert cadence(clip_fps) == {"rate": rate, "fps": int(rate), "multiplier": multiplier,
                                 "keep_every": keep_every, "exact": True}


@pytest.mark.parametrize("clip_fps, rate, multiplier, keep_every", [
    (30, "30", 2, 1),      # 32 fps frames played at 30: 6.7% slow, none dropped
    (25, "25", 3, 2),      # 24 fps frames played at 25: 4% fast
    (60, "60", 4, 1),
    (50, "50", 3, 1),
])
def test_rates_the_bridge_reaches_with_a_small_speed_change(clip_fps, rate, multiplier, keep_every):
    plan = cadence(clip_fps)
    assert (plan["rate"], plan["multiplier"], plan["keep_every"], plan["exact"]) == (rate, multiplier, keep_every, False)


def test_film_rates_keep_their_1001_form():
    assert cadence(23.976) == {"rate": "24000/1001", "fps": 24, "multiplier": 3, "keep_every": 2, "exact": True}
    assert cadence(29.97)["rate"] == "30000/1001"


def test_a_fast_clip_is_halved_to_a_rate_the_join_is_written_at():
    assert cadence(120)["rate"] == "60"
    assert cadence(96) == {"rate": "48", "fps": 48, "multiplier": 3, "keep_every": 1, "exact": True}


def test_an_unknown_rate_joins_at_the_models_own():
    assert cadence(0) == OWN
    assert cadence(None) == OWN


def test_without_interpolation_only_rates_the_model_already_fits_are_kept():
    assert cadence(8, interpolate=False)["rate"] == "8"
    assert cadence(24, interpolate=False) == OWN
    assert cadence(32, interpolate=False) == OWN


# --- layout: where clip A, the bridge and clip B meet --------------------------

def test_layout_at_the_models_rate_is_the_pinned_frame_counts():
    at = layout(OWN, a_frames=48, a_joined=48, bridge_frames=81, frames=81, lead=9, tail=8)
    assert at == {"phase": 0, "head": 39, "lead": 9, "tail_at": 73, "bridge": 81}


def test_layout_at_twice_the_models_rate():
    # 81 frames interpolated x2 are 161; clip A's 48 frames at 16 fps are 96 at 32.
    at = layout(cadence(32), a_frames=48, a_joined=96, bridge_frames=161, frames=81, lead=9, tail=8)
    assert at == {"phase": 0, "head": 78, "lead": 17, "tail_at": 146, "bridge": 161}


def test_layout_at_24_fps_keeps_the_bridge_frames_on_clip_a_s_grid():
    # The bridge starts 39 model frames into clip A: 117 frames at 48 fps, an
    # odd one, so the kept frames are the odd ones and clip A gives 59 frames
    # before them. Clip B starts at frame 219 of the bridge, also kept.
    at = layout(cadence(24), a_frames=48, a_joined=72, bridge_frames=241, frames=81, lead=9, tail=8)
    assert at == {"phase": 1, "head": 59, "lead": 12, "tail_at": 109, "bridge": 120}
    assert (3 * (48 - 9) + at["phase"]) % 2 == 0                       # first kept frame is a 24 fps frame of clip A
    assert at["phase"] + 2 * at["tail_at"] == 3 * (81 - 8)             # clip B's first frame is a kept bridge frame


def test_layout_at_30_fps_plays_the_bridge_frames_one_each():
    at = layout(cadence(30), a_frames=48, a_joined=90, bridge_frames=161, frames=81, lead=9, tail=8)
    assert at == {"phase": 0, "head": 73, "lead": 17, "tail_at": 146, "bridge": 161}


def test_layout_never_fades_over_more_of_clip_a_than_it_has():
    at = layout(cadence(30), a_frames=48, a_joined=85, bridge_frames=161, frames=81, lead=9, tail=8)
    assert at["head"] + at["lead"] == 85


def test_layout_refuses_a_render_shorter_than_asked():
    with pytest.raises(BridgeError):
        layout(cadence(32), a_frames=48, a_joined=96, bridge_frames=81, frames=81, lead=9, tail=8)


# --- join: the filter graph follows the layout --------------------------------

def test_join_trims_each_part_where_the_layout_says(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(clip_bridge, "_ffmpeg", seen.append)
    b = {"lead_frames": 9, "tail_frames": 8, "frames": 81, "fps": 16}
    at = {"phase": 1, "head": 59, "lead": 12, "tail_at": 109, "bridge": 120}
    marks = clip_bridge.join(b, tmp_path / "a.mp4", tmp_path / "b.mp4", tmp_path / "m.mp4", tmp_path / "j.mp4", 48, at, "24")
    graph = seen[0][seen[0].index("-filter_complex") + 1]
    assert "[a0]trim=end_frame=59," in graph
    assert "[a1]trim=start_frame=59:end_frame=71," in graph
    assert "[m1]trim=start_frame=12:end_frame=109," in graph
    assert "[b0]trim=end_frame=11," in graph
    assert graph.endswith("concat=n=5:v=1:a=0,fps=24[v]")
    assert marks == [71, 168, 179]


def test_join_without_a_layout_is_at_the_models_rate(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(clip_bridge, "_ffmpeg", seen.append)
    b = {"lead_frames": 9, "tail_frames": 8, "frames": 81, "fps": 16}
    marks = clip_bridge.join(b, tmp_path / "a.mp4", tmp_path / "b.mp4", tmp_path / "m.mp4", tmp_path / "j.mp4", 48)
    graph = seen[0][seen[0].index("-filter_complex") + 1]
    assert "[a0]trim=end_frame=39," in graph and "[m1]trim=start_frame=9:end_frame=73," in graph
    assert graph.endswith("fps=16[v]")
    assert marks == [48, 112, 120]
