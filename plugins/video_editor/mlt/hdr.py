"""HDR footage (HLG from phones, PQ) in a melt project, brought to standard range.

melt reads HDR as if it were not and shows it dark and flat. The color table is the one Citizen
Cane's cutter uses, so a clip looks the same whichever of the two makes the video.
"""
from __future__ import annotations

import functools
import importlib.util
import logging
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

TRANSFERS = ("arib-std-b67", "smpte2084")   # HLG, PQ
_CANE_HDR = Path(__file__).resolve().parents[3] / "extensions" / "citizen_cane" / "cane" / "hdr.py"


@functools.lru_cache(maxsize=None)
def _cane():
    spec = importlib.util.spec_from_file_location("cane_hdr", _CANE_HDR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def transfer_of(source: str | Path) -> str:
    """The transfer curve a video's own tags name, or "" when it has none or cannot be read."""
    try:
        done = subprocess.run(
            [shutil.which("ffprobe") or "ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=color_transfer", "-of", "csv=p=0", str(source)],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.split("\n")[0].strip().strip(",")


def add_standard_range(chain, source: str | Path, folder: Path) -> None:
    """Add the color table to an HDR clip's chain; call it before any other filter goes on.

    The table is kept in `folder`, beside the project, because Shotcut reads it there too.
    """
    from lxml import etree

    transfer = transfer_of(source)
    if transfer not in TRANSFERS:
        return
    if not _CANE_HDR.is_file():   # a container image without the extensions folder
        logger.warning("%s is HDR and stays unconverted: Citizen Cane is not installed here", source)
        return
    table = Path(folder) / f"{transfer}.cube"
    if not table.exists():
        part = table.with_suffix(".part")
        shutil.copyfile(_cane().table(transfer), part)
        part.replace(table)
    filt = etree.SubElement(chain, "filter")
    for name, value in (("mlt_service", "avfilter.lut3d"), ("av.file", str(table)), ("av.interp", "tetrahedral")):
        etree.SubElement(filt, "property", attrib={"name": name}).text = value
