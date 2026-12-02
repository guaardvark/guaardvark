"""What an import-time GPU probe sets CUDA_VISIBLE_DEVICES to, without importing torch.

indexing_service.py and llama_index_local_config.py pin the Flask process to card 0 when
nvidia-smi answers and hide every card otherwise. ROCm reads CUDA_VISIBLE_DEVICES too, so
on an AMD machine the empty value hid the card from the Flask process and from every
process it starts: the check at the end of an Audio Foundry environment build (ACE-Step
1.5, Stable Audio 3 Medium) then found no GPU. An AMD GPU in the ROCm driver's topology
(/sys/class/kfd) now leaves the variable unset.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Optional

KFD_NODES = "/sys/class/kfd/kfd/topology/nodes"


def amd_gpu_present(nodes: Optional[str] = None) -> bool:
    """True when the ROCm driver lists a GPU (a topology node with a gfx target; the
    CPU's node has gfx_target_version 0). GUAARDVARK_KFD_NODES points elsewhere for tests."""
    root = Path(nodes or os.environ.get("GUAARDVARK_KFD_NODES") or KFD_NODES)
    for props in root.glob("*/properties"):
        try:
            m = re.search(r"^gfx_target_version\s+(\d+)\s*$", props.read_text(), re.M)
        except OSError:
            continue
        if m and int(m.group(1)):
            return True
    return False


def nvidia_gpu_present(timeout: float = 3) -> bool:
    try:
        return subprocess.run(["nvidia-smi"], capture_output=True, timeout=timeout).returncode == 0
    except Exception:  # noqa: BLE001 - no driver, or it hung: no NVIDIA card to use
        return False


def import_time_cuda_visible_devices() -> Optional[str]:
    """'0' with a working nvidia-smi, None (leave the variable unset) with an AMD GPU,
    '' (no card) with neither."""
    if nvidia_gpu_present():
        return "0"
    if amd_gpu_present():
        return None
    return ""
