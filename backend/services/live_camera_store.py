"""Frames from the user's browser camera, held in memory for the next chat turn.

The browser owns the camera; this store owns what the chat model may see. A
frame posted here gets an unguessable id, which the chat request names
(``options.camera_frame_id``). The server resolves the id itself, so a client
can never put arbitrary bytes in front of the model as "the camera".

Frames live only in this process's memory, for seconds. Nothing here writes
to disk, and nothing logs frame bytes: log lines carry counts and sizes.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
import uuid
from collections import deque
from typing import Optional

logger = logging.getLogger(__name__)

# Frames kept per camera session; a turn only ever needs the latest one or two.
MAX_FRAMES_PER_SESSION = 3
# A frame older than this is gone, whether or not anyone asked for it.
FRAME_TTL_S = 30.0
# A turn may only use a frame captured this recently. Longer than the slowest
# speech-to-text round trip, short enough that a stopped camera is not "seen".
MAX_TURN_AGE_S = 15.0
# A 768 px JPEG is well under 200 KB; this only stops abuse.
MAX_FRAME_BYTES = 1_500_000
# Camera sessions alive at once (tabs, windows). The oldest is dropped past it.
MAX_SESSIONS = 16

_JPEG_MAGIC = b"\xff\xd8\xff"
_PNG_MAGIC = b"\x89PNG"
_WEBP_RIFF = b"RIFF"


class FrameRefused(ValueError):
    """A posted frame that is not stored; the message is safe to show."""


def _image_kind(raw: bytes) -> Optional[str]:
    if raw.startswith(_JPEG_MAGIC):
        return "jpeg"
    if raw.startswith(_PNG_MAGIC):
        return "png"
    if raw.startswith(_WEBP_RIFF) and raw[8:12] == b"WEBP":
        return "webp"
    return None


class LiveCameraStore:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions: dict[str, deque] = {}

    def put(self, camera_session: str, raw: bytes, captured_at_ms: Optional[float] = None) -> dict:
        """Keep one frame; returns ``{frame_id, received_at}``."""
        camera_session = (camera_session or "").strip()
        if not camera_session or len(camera_session) > 128:
            raise FrameRefused("A camera session id is required.")
        if not raw:
            raise FrameRefused("The frame is empty.")
        if len(raw) > MAX_FRAME_BYTES:
            raise FrameRefused(f"The frame is larger than {MAX_FRAME_BYTES // 1000} KB.")
        if _image_kind(raw) is None:
            raise FrameRefused("The frame is not a JPEG, PNG or WebP picture.")
        now = self._clock()
        entry = {
            "frame_id": uuid.uuid4().hex,
            "b64": base64.b64encode(raw).decode("ascii"),
            "bytes": len(raw),
            "captured_at_ms": captured_at_ms,
            "received_at": now,
        }
        with self._lock:
            self._sweep_locked(now)
            frames = self._sessions.get(camera_session)
            if frames is None:
                if len(self._sessions) >= MAX_SESSIONS:
                    oldest = min(self._sessions, key=lambda k: self._sessions[k][-1]["received_at"])
                    self._sessions.pop(oldest, None)
                frames = self._sessions[camera_session] = deque(maxlen=MAX_FRAMES_PER_SESSION)
            frames.append(entry)
        return {"frame_id": entry["frame_id"], "bytes": entry["bytes"]}

    def take_for_turn(self, frame_id: str, max_age_s: float = MAX_TURN_AGE_S) -> Optional[dict]:
        """The frame named by ``frame_id`` when it is still fresh, else None.

        Returns ``{b64, age_s, captured_at_ms}``. The frame stays in the store
        (a retry of the same turn may need it); the TTL removes it.
        """
        frame_id = (frame_id or "").strip()
        if not frame_id:
            return None
        now = self._clock()
        with self._lock:
            self._sweep_locked(now)
            for frames in self._sessions.values():
                for entry in frames:
                    if entry["frame_id"] == frame_id:
                        age = now - entry["received_at"]
                        if age > max_age_s:
                            return None
                        return {
                            "b64": entry["b64"],
                            "age_s": round(age, 2),
                            "captured_at_ms": entry["captured_at_ms"],
                        }
        return None

    def clear(self, camera_session: str) -> int:
        """Forget every frame of one camera session; returns how many went."""
        with self._lock:
            frames = self._sessions.pop((camera_session or "").strip(), None)
        return len(frames) if frames else 0

    def status(self) -> dict:
        now = self._clock()
        with self._lock:
            self._sweep_locked(now)
            return {
                "sessions": len(self._sessions),
                "frames": sum(len(f) for f in self._sessions.values()),
                "ttl_s": FRAME_TTL_S,
                "max_turn_age_s": MAX_TURN_AGE_S,
            }

    def _sweep_locked(self, now: float) -> None:
        for key in list(self._sessions):
            frames = self._sessions[key]
            while frames and now - frames[0]["received_at"] > FRAME_TTL_S:
                frames.popleft()
            if not frames:
                del self._sessions[key]


_store = LiveCameraStore()


def get_live_camera_store() -> LiveCameraStore:
    return _store
