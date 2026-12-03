"""The in-memory store behind browser-camera video chat."""

import pytest

from backend.services.live_camera_store import (
    FRAME_TTL_S,
    MAX_FRAME_BYTES,
    MAX_FRAMES_PER_SESSION,
    MAX_TURN_AGE_S,
    FrameRefused,
    LiveCameraStore,
)

JPEG = b"\xff\xd8\xff\xe0" + b"x" * 64


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_a_fresh_frame_is_found_by_its_id():
    store = LiveCameraStore(clock=_Clock())
    stored = store.put("cam", JPEG, 5.0)

    frame = store.take_for_turn(stored["frame_id"])

    assert frame["captured_at_ms"] == 5.0
    assert frame["age_s"] == 0
    assert frame["b64"].startswith("/9j/")


def test_a_frame_older_than_the_turn_window_is_not_attached():
    clock = _Clock()
    store = LiveCameraStore(clock=clock)
    stored = store.put("cam", JPEG)

    clock.now += MAX_TURN_AGE_S + 0.1

    assert store.take_for_turn(stored["frame_id"]) is None


def test_frames_expire_and_empty_sessions_go():
    clock = _Clock()
    store = LiveCameraStore(clock=clock)
    store.put("cam", JPEG)

    clock.now += FRAME_TTL_S + 0.1

    assert store.status()["frames"] == 0
    assert store.status()["sessions"] == 0


def test_only_the_last_few_frames_are_kept():
    store = LiveCameraStore(clock=_Clock())
    ids = [store.put("cam", JPEG)["frame_id"] for _ in range(MAX_FRAMES_PER_SESSION + 2)]

    assert store.take_for_turn(ids[0]) is None
    assert store.take_for_turn(ids[-1]) is not None
    assert store.status()["frames"] == MAX_FRAMES_PER_SESSION


def test_clear_forgets_a_session():
    store = LiveCameraStore(clock=_Clock())
    stored = store.put("cam", JPEG)

    assert store.clear("cam") == 1
    assert store.take_for_turn(stored["frame_id"]) is None


@pytest.mark.parametrize("raw", [b"", b"not a picture at all", b"\xff\xd8\xff" + b"x" * MAX_FRAME_BYTES])
def test_bad_frames_are_refused(raw):
    with pytest.raises(FrameRefused):
        LiveCameraStore(clock=_Clock()).put("cam", raw)


def test_a_session_id_is_required():
    with pytest.raises(FrameRefused):
        LiveCameraStore(clock=_Clock()).put("", JPEG)
