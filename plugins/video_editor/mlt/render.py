"""Render a .mlt project to MP4 via the melt CLI.

Snap-confinement note: do NOT call /snap/shotcut/current/bin/melt directly —
that's the unwrapped binary that fails to load libmlt because LD_LIBRARY_PATH
isn't set. Use the top-level /snap/shotcut/current/melt wrapper script.

Cross-platform: resolution now prefers env, PATH, then Mac (Homebrew/Applications)
and Linux (snap/apt/flatpak) candidates. See service/config_loader.resolve_melt_path.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .proc import run_logged

logger = logging.getLogger(__name__)

# The shared resolvers (env, PATH, then the usual Linux and macOS installs).
# The plugin runs with its own folder on the path, where `service` is a
# top-level package; inside the repository's package tree it is a sibling.
try:
    from ..service.config_loader import resolve_melt_path as _shared_resolve_melt
    from ..service.config_loader import resolve_shotcut as _resolve_shotcut
except Exception:
    try:
        from service.config_loader import resolve_melt_path as _shared_resolve_melt
        from service.config_loader import resolve_shotcut as _resolve_shotcut
    except Exception:
        _shared_resolve_melt = None  # _resolve_melt falls back to PATH
        _resolve_shotcut = None

# How long a started Shotcut is watched for an early exit. A launcher that
# hands over to a running Shotcut and leaves ends with 0 inside this time.
SHOTCUT_STARTED_WITHIN_S = 2.0


class MeltNotFound(RuntimeError):
    """Raised when the configured melt binary isn't on disk or executable."""


class ShotcutNotFound(RuntimeError):
    """Shotcut is not installed on this machine."""


class ShotcutDidNotOpen(RuntimeError):
    """Shotcut was found but could not be started, or closed at once."""


def shotcut_program() -> Optional[str]:
    """The program that opens Shotcut here (config_loader.resolve_shotcut), or None."""
    if _resolve_shotcut is not None:
        return _resolve_shotcut()
    return shutil.which("shotcut")


def open_in_shotcut(mlt_path: str | Path) -> str:
    """Open a .mlt project in Shotcut on this machine's desktop; returns the
    program used. Raises ShotcutNotFound when Shotcut is not installed, and
    ShotcutDidNotOpen when it could not be started or closed at once with an
    error, so a caller never reports a window that did not come up."""
    program = shotcut_program()
    if not program:
        raise ShotcutNotFound(
            "Shotcut is not installed on this machine, so the project cannot be opened in it. "
            "Install Shotcut (Linux: sudo apt-get install -y shotcut, or the snap or Flatpak from "
            "shotcut.org; macOS: brew install --cask shotcut), then press Open in Shotcut again. "
            f"The project file is {mlt_path}."
        )
    try:
        proc = subprocess.Popen(
            [program, str(mlt_path)], start_new_session=True, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        raise ShotcutDidNotOpen(
            f"Shotcut ({program}) could not be started: {e}. Start Shotcut yourself and open "
            f"{mlt_path} from its File menu.") from e
    try:
        code = proc.wait(timeout=SHOTCUT_STARTED_WITHIN_S)
    except subprocess.TimeoutExpired:
        # Still running: the window is up. Reap it when it closes.
        threading.Thread(target=proc.wait, name="shotcut-wait", daemon=True).start()
        code = 0
    if code:
        raise ShotcutDidNotOpen(
            f"Shotcut ({program}) closed as soon as it started (exit {code}), so the project was not "
            f"opened. Start Shotcut yourself and open {mlt_path} from its File menu.")
    return program


@dataclass
class RenderResult:
    output_path: Path
    duration_seconds: float
    returncode: int
    stderr_tail: str


def render_mlt(
    mlt_path: str | Path,
    output_path: str | Path,
    *,
    melt_path: str,
    vcodec: str = "libx264",
    acodec: str = "aac",
    extra_args: Optional[list[str]] = None,
    timeout_s: float = 600.0,
) -> RenderResult:
    """Invoke `melt project.mlt -consumer avformat:out.mp4 vcodec=... acodec=...`."""
    mlt = Path(mlt_path).resolve()
    out = Path(output_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    if not mlt.exists():
        raise FileNotFoundError(f"input .mlt not found: {mlt}")

    melt_bin = _resolve_melt(melt_path)

    cmd = [
        str(melt_bin),
        str(mlt),
        "-consumer",
        f"avformat:{out}",
        f"vcodec={vcodec}",
        f"acodec={acodec}",
    ]
    if extra_args:
        cmd.extend(extra_args)

    logger.info("render: %s", " ".join(cmd))
    proc = run_logged(cmd, timeout_s=timeout_s)

    if proc.returncode != 0 or not out.exists():
        tail = proc.output[-1500:]
        raise RuntimeError(f"melt render failed (rc={proc.returncode}): {tail}")

    duration = _probe_duration(out)
    return RenderResult(
        output_path=out,
        duration_seconds=duration,
        returncode=proc.returncode,
        stderr_tail=proc.output[-500:],
    )


def _resolve_melt(configured: str) -> Path:
    """Find an executable melt — cross-platform with shared resolver.

    Delegates to the improved resolve_melt_path when available (env + platform candidates).
    Falls back to legacy PATH + snap handling for compatibility.
    """
    # Prefer the shared cross-platform resolver (Linux/macOS candidates + env)
    if _shared_resolve_melt is not None:
        try:
            found = _shared_resolve_melt(configured)
            if found:
                return found
        except Exception:
            pass  # fall through to legacy

    p = Path(configured)
    if p.is_file():
        # Resolve snap "current" symlink so we don't break mid-render on a snap refresh.
        return p.resolve()

    found = shutil.which(configured) or shutil.which("melt") or shutil.which("mlt-melt")
    if found:
        return Path(found).resolve()

    raise MeltNotFound(
        "melt, which renders the video, is not installed on this machine. Install it "
        "(Linux: sudo apt-get install -y melt, or install Shotcut; macOS: brew install mlt), "
        "then try again. A melt installed somewhere else is named with VIDEO_EDITOR_MELT_PATH "
        "or melt.path in the plugin's config.yaml."
    )


def _probe_duration(mp4: Path) -> float:
    """Best-effort duration probe via ffprobe; returns 0.0 if unavailable."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0.0
    try:
        out = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(mp4),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        return float(out.stdout.strip() or "0")
    except (subprocess.SubprocessError, ValueError):
        return 0.0
