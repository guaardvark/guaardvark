"""Unload a module-level model once it has gone unused for a while, in any process.

The retrieval cross-encoder and faster-whisper load themselves in whichever
process uses them and keep their weights in a module global. The GPU
orchestrator's idle eviction only runs in a process that has built the
orchestrator, which the backend does lazily (Keep ready, the dashboard's GPU
card, the Plugins page, some chat paths). In a backend driven only through the
API, a model that loaded once stayed on the card for the life of the process.
This timer is the model's own idle release; it does not depend on anyone else.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

DEFAULT_IDLE_S = 300
# A release refused because the model is in use is tried again this much later.
RETRY_S = 30.0


def idle_timeout_s() -> int:
    """Seconds unused before a model leaves: GUAARDVARK_GPU_IDLE_TIMEOUT, the
    orchestrator's idle timeout, default 300."""
    try:
        return max(30, int(os.environ.get("GUAARDVARK_GPU_IDLE_TIMEOUT", str(DEFAULT_IDLE_S))))
    except ValueError:
        return DEFAULT_IDLE_S


class IdleRelease:
    """Calls ``release()`` once ``touch()`` has not been called for the idle timeout.

    ``arm()`` after a load starts the watch (one timer thread at a time, none
    while nothing is armed); ``touch()`` on every use. ``release()`` returns
    False when the model is busy and should be tried again later; anything else
    ends the watch until the next ``arm()``.
    """

    def __init__(self, name: str, release: Callable[[], Optional[bool]], *,
                 timeout_s: Optional[float] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.name = name
        self._release = release
        self._timeout_s = timeout_s
        self._clock = clock
        self._last = clock()
        self._lock = threading.Lock()
        self._timer: Optional[threading.Timer] = None

    def timeout(self) -> float:
        return float(self._timeout_s if self._timeout_s is not None else idle_timeout_s())

    def touch(self) -> None:
        self._last = self._clock()

    def arm(self) -> None:
        with self._lock:
            self._last = self._clock()
            if self._timer is not None and self._timer.is_alive():
                return
            self._schedule_locked(self.timeout())

    def armed(self) -> bool:
        with self._lock:
            return self._timer is not None and self._timer.is_alive()

    def _schedule_locked(self, delay: float) -> None:
        timer = threading.Timer(max(1.0, delay), self.check)
        timer.daemon = True
        timer.name = f"idle-release:{self.name}"
        self._timer = timer
        timer.start()

    def check(self) -> None:
        """One look: release when idle long enough, else look again later."""
        seen = self._last
        idle = self._clock() - seen
        timeout = self.timeout()
        if idle < timeout:
            with self._lock:
                self._schedule_locked(timeout - idle + 1.0)
            return
        try:
            done = self._release()
        except Exception as e:  # noqa: BLE001 - a failed release must not kill the timer thread
            logger.warning("Idle release of %s failed: %s", self.name, e)
            done = None
        with self._lock:
            if done is False:
                self._schedule_locked(RETRY_S)
            elif self._last != seen:
                # Loaded or used again while the release ran: keep watching.
                self._schedule_locked(self.timeout())
            else:
                self._timer = None
                if done:
                    logger.info("Idle release: %s unloaded after %.0f s unused", self.name, idle)
