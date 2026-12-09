"""The PyTorch allocator setting (PYTORCH_CUDA_ALLOC_CONF) for the backend's processes.

expandable_segments:True keeps fragmentation down on CUDA. On ROCm it corrupts
results once a tensor is large: on an RX 7900 XTX with torch 2.14.1+rocm7.2, a
four-layer fp16 conv stack over 64 channels was clean up to 512x512 and returned
NaN and garbage from 768x768 on with it, and clean at every size without it.
The tiled upscale broke the same way (plugins/upscaling/scripts/alloc_conf.sh).

Under WSL2 it breaks CUDA itself: on Windows 11 + WSL2 (RTX 4070, driver 610.60,
torch 2.14.1+cu132) Realistic Vision failed 3 of 3 renders in the VAE decode with
"CUDA driver error: device not ready / Failed to create GPU mapping", and every
job after it hit a CUDACachingAllocator INTERNAL ASSERT until a restart; with
expandable_segments:False it rendered (issue #506; pytorch/pytorch#192330
reports expandable segments failing in cuMemSetAccess on WSL2).

start.sh, start_celery.sh and the modules that set the variable in their own
process (the image and video generators, indexing) all ask here, so they agree:
on CUDA the options they always had, on ROCm and under WSL the same options with
expandable_segments:False.

    python -m backend.utils.alloc_conf [options]

prints the setting for this machine's torch (the backend default when no
options are given). The allocator reads the variable once, at the first CUDA
call, so a module has to apply it before that.
"""
from __future__ import annotations

import importlib.util
import logging
import os
import re
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

VARIABLE = "PYTORCH_CUDA_ALLOC_CONF"
BACKEND_DEFAULT = "expandable_segments:True,max_split_size_mb:512,garbage_collection_threshold:0.8"
_ON, _OFF = "expandable_segments:True", "expandable_segments:False"


_HIP_LINE = re.compile(r"^hip\s*(?::[^=]*)?=\s*['\"]", re.MULTILINE)


def torch_is_rocm() -> bool:
    """True when the installed torch is a ROCm build.

    Reads torch/version.py (``hip = '7.2...'`` in a ROCm build, ``None`` otherwise)
    rather than importing torch, so a start script asks in milliseconds."""
    spec = importlib.util.find_spec("torch")
    if spec is None:
        return False
    for folder in spec.submodule_search_locations or []:
        try:
            return bool(_HIP_LINE.search((Path(folder) / "version.py").read_text(encoding="utf-8")))
        except OSError:
            continue
    try:
        import torch
    except Exception:  # noqa: BLE001 - a broken torch is no ROCm torch
        return False
    return bool(getattr(torch.version, "hip", None))


def on_wsl() -> bool:
    """True inside Windows Subsystem for Linux."""
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return True
    try:
        return "microsoft" in Path("/proc/sys/kernel/osrelease").read_text(encoding="utf-8").lower()
    except OSError:
        return False


def for_this_torch(options: str = BACKEND_DEFAULT, rocm: Optional[bool] = None,
                   wsl: Optional[bool] = None) -> str:
    """``options`` as given on CUDA; on ROCm and under WSL with expandable_segments turned off."""
    if rocm is None:
        rocm = torch_is_rocm()
    if wsl is None:
        wsl = on_wsl()
    if not (rocm or wsl):
        return options
    parts = [p.strip() for p in options.split(",") if p.strip()]
    return ",".join(_OFF if p.replace(" ", "") == _ON else p for p in parts)


def apply(options: str = BACKEND_DEFAULT, *, override: bool = False,
          rocm: Optional[bool] = None, wsl: Optional[bool] = None) -> str:
    """Set the variable for this process and return what it now holds.

    Unset (or ``override``): ``for_this_torch(options)``. Already set: kept,
    except that on ROCm and under WSL expandable_segments:True becomes False,
    whoever set it (a start script from before this helper, or another module)."""
    if rocm is None:
        rocm = torch_is_rocm()
    if wsl is None:
        wsl = on_wsl()
    current = os.environ.get(VARIABLE)
    wanted = for_this_torch(options if (override or current is None) else current, rocm=rocm, wsl=wsl)
    if wanted != current:
        os.environ[VARIABLE] = wanted
        if current is not None and not override:
            logger.warning("%s: expandable_segments turned off on %s (was %s)",
                           VARIABLE, "ROCm" if rocm else "WSL", current)
    return wanted


if __name__ == "__main__":
    print(for_this_torch(sys.argv[1] if len(sys.argv) > 1 else BACKEND_DEFAULT))
