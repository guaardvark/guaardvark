#!/usr/bin/env python3
"""
What a person does themselves on the Agent Screen while a chat lesson is open.

Input forwarded from the Agent Screen (clicks, keys, the wheel) drives the
display whether or not anything records it. Inside a Begin/End Lesson bracket
each of those actions is also kept as a pearl beside the thumbs, so the lesson
learns "the person scrolled the report themselves" instead of only what the
agent said it did.

Bursts are folded: a run of wheel notches is one scroll, consecutive typing is
one "Type", a repeated key is one "Press ... n times", and a press and release
at the same spot is a click. A click or scroll target is described by the
vision model from a close-up of the frame taken before the action, the same
way a recorded demonstration describes its targets.
"""

import logging
import queue
import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional

from backend.utils.clock import iso_local

logger = logging.getLogger(__name__)

PEARL_TOOL_NAME = "hand_action"
PEARL_KIND_PREFIX = "hand:"

# A pause this long ends a burst of typing, wheel notches or repeated keys.
# Wheel notches arrive 80 ms apart and typed characters in 150 ms batches
# (screenInput.js, useKeyboardForwarding.js), so a second is a real pause.
BURST_IDLE_SECONDS = 1.0
# The worker stops after this long with nothing open or queued.
WORKER_IDLE_EXIT_SECONDS = 30
# A release this close to its press is a click; further is a drag.
CLICK_SLOP_PIXELS = 8
WORKER_POLL_SECONDS = 0.25

# Both ask for a phrase that reads after "Click" or "Scroll down over".
_TARGET_PROMPT = (
    "This is a close-up of part of a screen. A red ring marks one UI element. "
    "Name that element as a short noun phrase: its type (button, link, field, etc.), "
    "its label text, and where it sits, for example 'the Send button below the comment box'. "
    "Reply with the phrase only, no full sentence. Do not mention the ring."
)
# A wheel turns a pane, not the thing under the pointer, so a scroll is
# described from the whole screen.
_SCROLL_AREA_PROMPT = (
    "A red dot inside a red ring marks a point on this screen, {where}. Which part of the "
    "page is that point in? Name the whole area, not the single item under the dot, as a "
    "short noun phrase such as 'the left sidebar menu', 'the main list of results' or "
    "'the comments section'. Reply with the phrase only. Do not mention the dot or the ring."
)

# xdotool key names a person would not recognise.
_KEY_NAMES = {
    "Next": "Page Down", "Prior": "Page Up", "Return": "Enter", "BackSpace": "Backspace",
    "space": "Space", "Left": "Left arrow", "Right": "Right arrow", "Up": "Up arrow", "Down": "Down arrow",
}


def is_hand_pearl(pearl) -> bool:
    return (getattr(pearl, "kind", "") or "").startswith(PEARL_KIND_PREFIX)


class _Recorder:
    def __init__(self):
        self._lock = threading.Lock()
        self._queue: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self._burst: Optional[Dict[str, Any]] = None
        self._press: Optional[Dict[str, Any]] = None
        self._worker: Optional[threading.Thread] = None
        self._busy = 0
        self._seq = 0

    # ---- intake (request thread) ----

    def wants_frame(self, action: str) -> bool:
        """Whether a frame taken before this action will be used."""
        if action in ("click", "down"):
            return True
        if action == "scroll":
            with self._lock:
                return not (self._burst and self._burst["type"] == "scroll")
        return False

    def observe(self, app, lesson: Dict[str, Any], action: str, x=None, y=None,
                button: str = "left", text: str = "", keys: str = "",
                amount: Optional[int] = None, frame=None) -> None:
        now = time.time()
        base = {"app": app, "lesson_id": lesson["id"], "session_id": lesson.get("session_id"), "at": now}
        with self._lock:
            # A burst is closed by the worker once the pause is long enough.
            self._ensure_worker()
            if action == "down":
                self._close_burst()
                self._press = {**base, "x": x, "y": y, "button": button, "frame": frame}
                return
            if action == "up":
                press, self._press = self._press, None
                if not press or press["button"] != button:
                    return
                moved = (x is not None and y is not None
                         and max(abs(x - press["x"]), abs(y - press["y"])) > CLICK_SLOP_PIXELS)
                event = {**press, "type": "drag" if moved else "click"}
                if moved:
                    event["to"] = (x, y)
                self._put(event)
                return
            if action == "click":
                self._close_burst()
                self._put({**base, "type": "click", "x": x, "y": y, "button": button, "frame": frame})
                return
            if action == "type":
                burst = self._continue_burst("type", now)
                if burst is None:
                    burst = self._burst = {**base, "type": "type", "text": ""}
                burst["text"] += text or ""
                burst["last"] = now
                return
            if action == "hotkey":
                burst = self._continue_burst("hotkey", now, keys=keys)
                if burst is None:
                    burst = self._burst = {**base, "type": "hotkey", "keys": keys, "count": 0}
                burst["count"] += 1
                burst["last"] = now
                return
            if action == "scroll" and amount:
                down = amount < 0
                burst = self._continue_burst("scroll", now, down=down)
                if burst is None:
                    burst = self._burst = {**base, "type": "scroll", "down": down, "amount": 0,
                                           "x": x, "y": y, "frame": frame}
                burst["amount"] += amount
                burst["last"] = now

    def _continue_burst(self, kind: str, now: float, **same) -> Optional[Dict[str, Any]]:
        """The open burst when this action extends it; otherwise close it."""
        burst = self._burst
        if (burst and burst["type"] == kind and now - burst["last"] <= BURST_IDLE_SECONDS
                and all(burst.get(k) == v for k, v in same.items())):
            return burst
        self._close_burst()
        return None

    def _close_burst(self) -> None:
        if self._burst:
            self._put(self._burst)
            self._burst = None

    def _put(self, event: Dict[str, Any]) -> None:
        self._busy += 1
        self._queue.put(event)
        self._ensure_worker()

    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._run, daemon=True, name="lesson-hand-actions")
            self._worker.start()

    # ---- worker ----

    def _run(self) -> None:
        idle_since = time.time()
        while True:
            try:
                event = self._queue.get(timeout=WORKER_POLL_SECONDS)
            except queue.Empty:
                with self._lock:
                    if self._burst and time.time() - self._burst["last"] > BURST_IDLE_SECONDS:
                        self._close_burst()
                    if self._burst or self._press or self._busy:
                        idle_since = time.time()
                    elif time.time() - idle_since > WORKER_IDLE_EXIT_SECONDS:
                        self._worker = None
                        return
                continue
            idle_since = time.time()
            try:
                self._save(event)
            except Exception as e:
                logger.warning(f"[LESSON-HAND] action not saved (non-fatal): {e}", exc_info=True)
            finally:
                with self._lock:
                    self._busy -= 1

    def flush(self, timeout: float = 30.0) -> bool:
        """Close the open burst and wait for queued actions to be saved."""
        with self._lock:
            self._close_burst()
            self._press = None
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                if self._busy <= 0:
                    return True
            time.sleep(0.1)
        return False

    def _describe_target(self, event: Dict[str, Any]) -> str:
        frame = event.get("frame")
        if frame is None or event.get("x") is None:
            return ""
        try:
            from backend.services.demo_recorder import DemoRecorder
            from backend.services.demonstration_lessons import clean_target_description
            from backend.utils.vision_analyzer import VisionAnalyzer
            from PIL import ImageDraw
            x, y = int(event["x"]), int(event["y"])
            if event["type"] == "scroll":
                marked = frame.convert("RGB")
                draw = ImageDraw.Draw(marked)
                draw.ellipse([x - 44, y - 44, x + 44, y + 44], outline=(255, 0, 0), width=6)
                draw.ellipse([x - 12, y - 12, x + 12, y + 12], fill=(255, 0, 0))
                prompt = _SCROLL_AREA_PROMPT.format(where=_where_on_screen(x, y, marked.size))
                result = VisionAnalyzer().analyze(marked, prompt=prompt, num_predict=40)
            else:
                closeup = DemoRecorder._target_closeup(frame, x, y)
                result = VisionAnalyzer().analyze(closeup, prompt=_TARGET_PROMPT, num_predict=60)
            if result.success and result.description:
                return _as_phrase(clean_target_description(result.description))
        except Exception as e:
            logger.warning(f"[LESSON-HAND] target not described: {e}")
        return ""

    def _save(self, event: Dict[str, Any]) -> None:
        text = describe_action(event, self._describe_target(event)
                               if event["type"] in ("click", "scroll", "drag") else "")
        if not text:
            return
        with self._lock:
            self._seq += 1
            seq = self._seq
        with event["app"].app_context():
            from backend.models import db, ToolFeedback
            try:
                pearl = ToolFeedback(
                    session_id=event.get("session_id"),
                    lesson_id=event["lesson_id"],
                    tool_name=PEARL_TOOL_NAME,
                    task=text,
                    positive=True,
                    verdict="up",
                    kind=f"{PEARL_KIND_PREFIX}{int(event['at'] * 1000)}:{seq}",
                    created_at=datetime.fromtimestamp(event["at"]),
                )
                db.session.add(pearl)
                db.session.commit()
                payload = {
                    "lesson_id": event["lesson_id"],
                    "session_id": event.get("session_id"),
                    "pearl_id": pearl.id,
                    "task": f"You: {text}",
                    "by": "hand",
                    "created_at": iso_local(pearl.created_at),
                }
            except Exception:
                db.session.rollback()
                raise
        try:
            from backend.socketio_events import emit_lesson_event
            emit_lesson_event("pearl_added", payload)
        except Exception as e:
            logger.warning(f"[LESSON-HAND] emit pearl_added failed (non-fatal): {e}")


def _where_on_screen(x: int, y: int, size) -> str:
    """Roughly where a point is, in words, so the model need not find the marker first."""
    w, h = size
    across = "at the left edge" if x < w * 0.25 else "at the right edge" if x > w * 0.75 else "in the middle"
    down = "near the top" if y < h * 0.25 else "near the bottom" if y > h * 0.75 else "halfway down"
    return f"{across} of the screen, {down}"


def _as_phrase(text: str) -> str:
    """A model's description as a phrase that reads after a verb."""
    text = " ".join((text or "").split()).strip(" .'\"")
    first, _, rest = text.partition(" ")
    if first in ("A", "An", "The"):
        text = f"{first.lower()} {rest}"
    return text[:160]


def describe_action(event: Dict[str, Any], target: str = "") -> str:
    """One hand action as a plain instruction, without coordinates."""
    kind = event.get("type")
    if kind == "click":
        verb = {"right": "Right-click", "middle": "Middle-click"}.get(event.get("button"), "Click")
        return f"{verb} {target}" if target else f"{verb} a spot on the screen"
    if kind == "drag":
        to = event.get("to") or (event.get("x"), event.get("y"))
        dx, dy = to[0] - event["x"], to[1] - event["y"]
        if abs(dx) >= abs(dy):
            way = "right" if dx > 0 else "left"
        else:
            way = "down" if dy > 0 else "up"
        return f"Drag {target} {way}" if target else f"Drag {way} across the screen"
    if kind == "type":
        text = (event.get("text") or "").strip("\n")
        return f'Type "{text[:160]}"' if text.strip() else ""
    if kind == "hotkey":
        keys = "+".join(_KEY_NAMES.get(k, k) for k in (event.get("keys") or "").split("+") if k)
        if not keys:
            return ""
        count = int(event.get("count") or 1)
        return f"Press {keys}" + (f" {count} times" if count > 1 else "")
    if kind == "scroll":
        way = "down" if event.get("down") else "up"
        return f"Scroll {way} over {target}" if target else f"Scroll {way}"
    return ""


_recorder = _Recorder()


def wants_frame(action: str) -> bool:
    return _recorder.wants_frame(action)


def observe(app, lesson: Dict[str, Any], action: str, **fields) -> None:
    """Note one forwarded input for the open lesson. Returns at once."""
    try:
        _recorder.observe(app, lesson, action, **fields)
    except Exception as e:
        logger.warning(f"[LESSON-HAND] observe failed (non-fatal): {e}")


def flush(timeout: float = 30.0) -> bool:
    return _recorder.flush(timeout)
