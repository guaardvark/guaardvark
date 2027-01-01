#!/usr/bin/env python3
"""
Check that Settings > Training libraries can install into a fresh backend.

backend/services/training_libraries.py pins Unsloth, TRL and Datasets, and
those cap packages that backend/requirements.txt leaves open (transformers,
huggingface_hub). A new release of one of them can therefore put a new install
outside what the pinned set takes without a line changing here. Run this with
the Python of a virtualenv freshly installed from backend/requirements.txt: it
asks pip to resolve the app's own install commands there, holding what the app
holds, and installs nothing.

PyTorch is judged by the versions scripts/install_pytorch.sh installs, not by
the one in this virtualenv, which came from PyPI.

Usage:
    backend/venv/bin/python scripts/check_training_libraries.py   # exit 1 when it cannot install
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.services import training_libraries as tl  # noqa: E402

TORCH_FAMILY = ("torch", "torchvision", "torchaudio", "torchcodec", "nvidia-", "triton")


def torch_pins() -> list:
    """The torch versions install_pytorch.sh installs, one per channel."""
    text = (ROOT / "scripts" / "install_pytorch.sh").read_text(encoding="utf-8")
    return sorted(set(re.findall(r'echo "torch==([\w.]+) ', text)))


def problems() -> list:
    found = []
    pins = torch_pins()
    if not pins:
        found.append("scripts/install_pytorch.sh: no torch pin found to check against")
    for pin in pins:
        for problem in tl.will_not_fit({"torch": pin}):
            found.append(f"scripts/install_pytorch.sh installs {problem}")

    versions = {name: version for name, version in tl.installed_versions().items()
                if not name.startswith(TORCH_FAMILY)}
    found.extend(tl.will_not_fit(versions))
    with tempfile.TemporaryDirectory() as folder:
        hold = Path(folder) / "hold.txt"
        hold.write_text("\n".join(tl._hold_lines(versions)) + "\n", encoding="utf-8")
        for command in tl.install_commands(str(hold)):
            done = subprocess.run([sys.executable, "-m", "pip", command[0], "--dry-run", *command[1:]],
                                  capture_output=True, text=True)
            if done.returncode:
                lines = [line for line in (done.stdout + done.stderr).splitlines() if line.strip()]
                start = next((i for i, line in enumerate(lines) if line.startswith("ERROR")), max(0, len(lines) - 20))
                found.append("pip cannot install the pinned set:\n  " + "\n  ".join(lines[start:start + 20]))
    return found


def main() -> int:
    found = problems()
    for problem in found:
        print(f"✗ {problem}")
    if found:
        print("Move the pins in backend/services/training_libraries.py to a set that takes these versions.")
        return 1
    pinned = ", ".join(f"{lib["name"]} {lib['version']}" for lib in tl.LIBRARIES)
    print(f"✓ The training libraries ({pinned}) install beside what backend/requirements.txt installs today.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
