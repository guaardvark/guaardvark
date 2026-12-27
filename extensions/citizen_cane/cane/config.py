"""Where the pack finds its programs and puts its output, read once from the environment.

    CANE_FFMPEG, CANE_FFPROBE              programs (default: the ones on PATH)
    CANE_MELT                              melt; without it the first found of melt_candidates()
    CANE_SHOTCUT                           Shotcut; without it the first found of shotcut_candidates(), else empty
    CANE_OUT                               output directory
    CANE_MEDIA_ROOTS                       directories footage may be read from, separated by ':'
    CANE_HOST, CANE_PORT                   where the sidecar listens

Inside Guaardvark (GUAARDVARK_ROOT set) output goes under its data/outputs/videos and footage must sit under Guaardvark's folder, the pack's examples or the output directory. On its own the pack writes jobs to out/jobs/ and reads footage from anywhere.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Mapping, Optional, Set, Tuple

from .style import ROOT

# One version source: the manifest Guaardvark reads.
VERSION = json.loads((ROOT / "extension.json").read_text(encoding="utf-8"))["version"]
DEFAULT_PORT = 8208


@dataclass(frozen=True)
class Config:
    ffmpeg: str
    ffprobe: str
    melt: str
    shotcut: str                    # empty when no Shotcut was found
    out_dir: Path
    base: Path                      # relative paths in an edit sent over the API start here
    media_roots: Tuple[Path, ...]   # empty: footage may be anywhere
    host: str
    port: int

    def allows(self, path: Path) -> bool:
        if not self.media_roots:
            return True
        p = Path(path).resolve()
        return any(p == r or r in p.parents for r in self.media_roots)


# Fixed install locations are looked up under this folder; the tests point it at a scratch tree.
SYSTEM_ROOT = Path("/")

_FLATPAK_APP = "app/org.shotcut.Shotcut/current/active/files/bin"


def _home(env: Mapping[str, str]) -> Path:
    return Path(env["HOME"]) if env.get("HOME") else Path.home()


def _flatpak_roots(env: Mapping[str, str]) -> Tuple[Path, Path]:
    return SYSTEM_ROOT / "var/lib/flatpak", _home(env) / ".local/share/flatpak"


def melt_candidates(env: Mapping[str, str]) -> List[str]:
    """Where melt is looked for after CANE_MELT, in order.

    The snap's wrapper at /snap/shotcut/current/melt sets the library paths; bin/melt beside it does not start without them. Flatpak's melt is built to run inside its sandbox, so it is listed only when it starts outside it.
    """
    home = _home(env)
    found = [shutil.which("melt", path=env.get("PATH")) or "",
             str(SYSTEM_ROOT / "snap/shotcut/current/melt"),
             str(SYSTEM_ROOT / "snap/bin/shotcut.melt")]
    found += [str(m) for m in (root / _FLATPAK_APP / "melt" for root in _flatpak_roots(env)) if _starts(str(m))]
    found += _bundles(home, "melt")
    found += [str(base / "Applications/Shotcut.app/Contents/MacOS/melt") for base in (SYSTEM_ROOT, home)]
    return [p for p in found if p]


def shotcut_candidates(env: Mapping[str, str]) -> List[str]:
    """Where Shotcut is looked for after CANE_SHOTCUT, in the same order as melt."""
    home = _home(env)
    found = [shutil.which("shotcut", path=env.get("PATH")) or "",
             str(SYSTEM_ROOT / "snap/bin/shotcut"),
             str(SYSTEM_ROOT / "snap/shotcut/current/shotcut")]
    # Flatpak exports a launcher that starts the app in its sandbox.
    found += [str(root / "exports/bin/org.shotcut.Shotcut") for root in _flatpak_roots(env)]
    found += _bundles(home, "shotcut")
    found += [str(base / "Applications/Shotcut.app/Contents/MacOS/Shotcut") for base in (SYSTEM_ROOT, home)]
    return [p for p in found if p]


def _bundles(home: Path, program: str) -> List[str]:
    """Shotcut's portable builds unpacked as ~/Applications/shotcut-<version>/, newest version first."""
    def version(path: Path) -> Tuple[int, ...]:
        return tuple(int(n) for n in re.findall(r"\d+", path.parts[-3]))
    return [str(p) for p in sorted(home.glob(f"Applications/shotcut-*/Shotcut.app/{program}"), key=version, reverse=True)]


def _first(candidates: List[str], default: str) -> str:
    return next((p for p in candidates if os.path.isfile(p) and os.access(p, os.X_OK)), default)


_started: Set[str] = set()


def _starts(program: str) -> bool:
    """True when the program runs here. Only a success is remembered, so one installed later is still found."""
    if program in _started:
        return True
    if not (os.path.isfile(program) and os.access(program, os.X_OK)):
        return False
    try:
        ok = subprocess.run([program, "-version"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    if ok:
        _started.add(program)
    return ok


def load(env: Optional[Mapping[str, str]] = None) -> Config:
    env = os.environ if env is None else env
    host_root = Path(env["GUAARDVARK_ROOT"]).resolve() if env.get("GUAARDVARK_ROOT") else None
    if env.get("CANE_OUT"):
        out = Path(env["CANE_OUT"])
    elif host_root:
        out = host_root / "data" / "outputs" / "videos" / "citizen-cane"
    else:
        out = ROOT / "out" / "jobs"
    out = out.resolve()
    if env.get("CANE_MEDIA_ROOTS"):
        roots = tuple(Path(p).resolve() for p in env["CANE_MEDIA_ROOTS"].split(os.pathsep) if p)
    elif host_root:
        roots = (host_root, (ROOT / "examples").resolve(), out)
    else:
        roots = ()
    return Config(ffmpeg=env.get("CANE_FFMPEG", "ffmpeg"), ffprobe=env.get("CANE_FFPROBE", "ffprobe"),
                  melt=env.get("CANE_MELT") or _first(melt_candidates(env), "melt"),
                  shotcut=env.get("CANE_SHOTCUT") or _first(shotcut_candidates(env), ""),
                  out_dir=out, base=host_root or ROOT, media_roots=roots,
                  host=env.get("CANE_HOST", "127.0.0.1"), port=int(env.get("CANE_PORT", DEFAULT_PORT)))
