"""The Python libraries of the parts a small install leaves out.

Guaardvark Chat installs without PyTorch, sentence-transformers and Docling. The Install button of a part that
needs them (Settings > Knowledge) gets the libraries here first and the part's model after, so an installed part
always runs. On a full install nothing is missing and nothing here is run.
"""

import importlib
import importlib.util
import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple

logger = logging.getLogger(__name__)

_BACKEND = Path(__file__).resolve().parents[1]
_TIMEOUT_S = 3600


class Addon(NamedTuple):
    modules: tuple       # what the part imports
    requirements: tuple  # the names of its lines in requirements-base.txt
    size_gb: float       # about what they download, PyTorch for the processor included
    loads: str           # an import that needs all of it to work, system libraries too


ADDONS: Dict[str, Addon] = {
    "reranker": Addon(("torch", "sentence_transformers"), ("transformers", "sentence-transformers"), 0.4,
                      "from sentence_transformers import CrossEncoder"),
    "docling": Addon(("torch", "docling", "rapidocr", "onnxruntime"),
                     ("transformers", "docling", "rapidocr", "onnxruntime"), 0.6,
                     "import cv2, rapidocr, onnxruntime; from docling.document_converter import DocumentConverter"),
}
# What PyTorch for an NVIDIA card downloads on top (torch 2.14 for CUDA 13 is 3.05 GB, for the processor 0.26).
_CUDA_GB = 2.8


def missing(addon: str) -> List[str]:
    """The part's modules this Python cannot find."""
    importlib.invalidate_caches()
    out = []
    for module in ADDONS[addon].modules:
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            out.append(module)
    return out


def size_gb(addon: str) -> float:
    """What the part's libraries still have to download, 0 when they are here."""
    lacking = missing(addon)
    if not lacking:
        return 0.0
    return ADDONS[addon].size_gb + (_CUDA_GB if "torch" in lacking and shutil.which("nvidia-smi") else 0.0)


def require_network(addon: str) -> None:
    """Raise NetworkAccessBlocked while the libraries this part lacks cannot be downloaded."""
    if missing(addon):
        from backend.utils import network_access
        network_access.require_mode("internet", "model-install")


def _specs(names) -> List[str]:
    """The version ranges of these packages, as requirements-base.txt has them."""
    found = {}
    for line in (_BACKEND / "requirements-base.txt").read_text(encoding="utf-8").splitlines():
        spec = line.split("#")[0].strip()
        if spec:
            found[re.split(r"[<>=!~\[; ]", spec, maxsplit=1)[0].lower()] = spec
    return [found[name] for name in names]


def _run(command: List[str], what: str) -> None:
    env = dict(os.environ, PIP_CONSTRAINT=str(_BACKEND / "constraints.txt"), PIP_NO_INPUT="1")
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=_TIMEOUT_S, check=False, env=env,
                              cwd=str(_BACKEND.parent))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"could not install {what}: {e}") from e
    if done.returncode != 0:
        said = [line.strip() for line in (done.stderr or done.stdout or "").splitlines() if line.strip()]
        logger.error("installing %s failed: %s", what, "\n".join(said[-20:]))
        raise RuntimeError(f"could not install {what}: {said[-1][:200] if said else 'no reason given'}")


def install(addon: str) -> None:
    """Get the part's missing libraries. Call only from a person's press, after the network check. Raises
    RuntimeError with the reason when they cannot be had."""
    lacking = missing(addon)
    if not lacking:
        return
    if "torch" in lacking:
        # The build that fits this machine's hardware, as start.sh picks it.
        _run(["bash", str(_BACKEND.parent / "scripts" / "install_pytorch.sh"), "--venv", sys.prefix], "PyTorch")
    if set(missing(addon)) - {"torch"}:
        _run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
              *_specs(ADDONS[addon].requirements)], "its libraries")
    left = missing(addon)
    if left:
        raise RuntimeError(f"the libraries were installed but {', '.join(left)} cannot be found")
    # In a Python of its own: a system library that is not there shows only when the part is loaded.
    _run([sys.executable, "-c", ADDONS[addon].loads], "a library this computer needs for it")
