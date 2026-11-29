"""Model installs that run in the background.

POST /models/download starts one here and answers at once; GET
/models/download/status reports it (the backend relays that to the app's
shared download tracker). One install runs at a time: a second request, for
the same model or another, is refused while one is in flight.

Status fields, kept in the shape the other model downloaders report:
  is_downloading  True from the start until the install ends
  status          idle | starting | downloading | completed | failed | cancelled
  current_model   the registry name being installed
  current_file    the file being fetched (Face Enhancement fetches several)
  progress        0-100 over every file of the install
  downloaded_bytes / total_bytes, downloaded_mb / total_mb (MiB, like size_mb)
  speed_mbps      MiB per second since the install started
  error           why it failed, else None
  updated_at      epoch seconds of the last change
"""
import logging
import threading
import time
import urllib.error
from typing import Any, Dict, List, Optional

from service.model_manager import (
    MIB,
    DownloadCancelled,
    DownloadIntegrityError,
    ModelManager,
    install_file,
)

logger = logging.getLogger("upscaling.downloads")


class DownloadBusy(Exception):
    """Another install is running; ``model`` names it."""

    def __init__(self, model: Optional[str]):
        super().__init__(f"Already downloading: {model}")
        self.model = model


def _idle() -> Dict[str, Any]:
    return {
        "is_downloading": False,
        "status": "idle",
        "current_model": None,
        "current_file": None,
        "progress": 0,
        "downloaded_bytes": 0,
        "total_bytes": 0,
        "downloaded_mb": 0,
        "total_mb": 0,
        "speed_mbps": 0,
        "error": None,
        "updated_at": time.time(),
    }


def _reason(exc: BaseException) -> str:
    """A sentence for the status, without a traceback."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"the server answered HTTP {exc.code} for {exc.url}"
    if isinstance(exc, urllib.error.URLError):
        return f"could not reach the download server ({exc.reason})"
    if isinstance(exc, TimeoutError):
        return "the download server stopped sending data"
    return str(exc) or type(exc).__name__


class ModelDownloads:
    """The one background install of this service and its status."""

    def __init__(self, model_manager: ModelManager):
        self._mm = model_manager
        self._lock = threading.Lock()
        self._status = _idle()
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def start(self, name: str) -> Dict[str, Any]:
        """Start installing ``name``. Returns {"already_installed": True} when
        nothing is missing, else {"status": "started", ...}.

        Raises ValueError for a name the registry does not hold and
        DownloadBusy while another install runs.
        """
        with self._lock:
            if self._status["is_downloading"]:
                raise DownloadBusy(self._status["current_model"])
            plan = self._mm.download_plan(name)
            if not plan:
                return {"already_installed": True, "model": name}
            total = sum(int(item["expected_bytes"]) for item in plan)
            self._cancel = threading.Event()
            self._status = {
                **_idle(),
                "is_downloading": True,
                "status": "starting",
                "current_model": name,
                "current_file": plan[0]["file"],
                "total_bytes": total,
                "total_mb": round(total / MIB, 1),
            }
            self._thread = threading.Thread(
                target=self._run,
                args=(name, plan, self._cancel),
                daemon=True,
                name="upscale-model-download",
            )
            self._thread.start()
            return {"status": "started", "model": name, "total_bytes": total}

    def cancel(self) -> bool:
        """Ask the running install to stop; False when none is running."""
        with self._lock:
            if not self._status["is_downloading"]:
                return False
            self._cancel.set()
            return True

    def wait(self, timeout: Optional[float] = None) -> bool:
        """Wait for the running install to end; True when none is running."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True

    def _update(self, **fields) -> None:
        with self._lock:
            self._status.update(fields, updated_at=time.time())

    def _run(self, name: str, plan: List[Dict[str, Any]], cancelled: threading.Event) -> None:
        # Each file's size: the registry's figure until its server sends a
        # Content-Length, then that.
        sizes = [int(item["expected_bytes"]) for item in plan]
        received = [0] * len(plan)
        finished = 0
        began = time.monotonic()

        for index, item in enumerate(plan):
            def on_progress(done: int, length: Optional[int], index=index) -> None:
                if length:
                    sizes[index] = length
                received[index] = done
                total = sum(sizes)
                now = finished + done
                self._update(
                    status="downloading",
                    current_file=plan[index]["file"],
                    downloaded_bytes=now,
                    total_bytes=total,
                    downloaded_mb=round(now / MIB, 1),
                    total_mb=round(total / MIB, 1),
                    speed_mbps=round(now / MIB / max(time.monotonic() - began, 1e-3), 1),
                    # 100 only once every file is checked and in place.
                    progress=min(99, int(now * 100 / total)) if total else 0,
                )

            try:
                install_file(item, on_progress, cancelled)
            except DownloadCancelled:
                logger.info(f"Download of {name} cancelled")
                self._update(is_downloading=False, status="cancelled")
                return
            except DownloadIntegrityError as exc:
                logger.warning(f"Download of {name} failed its check: {exc}")
                self._update(is_downloading=False, status="failed", error=str(exc))
                return
            except Exception as exc:
                logger.warning(f"Download of {name} failed: {exc}")
                self._update(is_downloading=False, status="failed", error=_reason(exc))
                return
            sizes[index] = received[index]
            finished += received[index]

        total = sum(sizes)
        logger.info(f"Installed {name}")
        self._update(
            is_downloading=False,
            status="completed",
            progress=100,
            downloaded_bytes=total,
            total_bytes=total,
            downloaded_mb=round(total / MIB, 1),
            total_mb=round(total / MIB, 1),
        )
