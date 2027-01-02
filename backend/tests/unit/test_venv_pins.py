"""scripts/lib/venv_pins.sh: when the pinned opencv version changes, every
installed opencv distribution must be named for reinstall together, because
pip only moves the ones a resolve touches and they share one cv2/ directory."""
import re
import subprocess
import sys
from pathlib import Path

import pytest
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[3]
LIB = ROOT / "scripts" / "lib" / "venv_pins.sh"
PACKAGING = Path(__import__("packaging").__file__).resolve().parent


def misaligned(tmp_path, installed, pins):
    site = tmp_path / "site"
    site.mkdir()
    (site / "packaging").symlink_to(PACKAGING, target_is_directory=True)
    for name, ver in installed.items():
        info = site / f"{name.replace('-', '_')}-{ver}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {ver}\n")
    constraints = tmp_path / "constraints.txt"
    constraints.write_text("numpy>=2.1,<2.6\n" + "".join(f"{n}=={v}  # pinned\n" for n, v in pins.items())
                           + 'opencv-python==1.0; sys_platform == "no-such-platform"\n')
    # -S keeps the test interpreter's own site-packages (which may hold a real opencv) out of the lookup.
    py = tmp_path / "python"
    py.write_text(f'#!/bin/sh\nPYTHONPATH="{site}" exec "{sys.executable}" -S "$@"\n')
    py.chmod(0o755)
    script = f'. "{LIB}"; venv_opencv_misaligned "$1" "$2"; echo "rc=$?"'
    out = subprocess.run(["bash", "-c", script, "bash", str(py), str(constraints)], capture_output=True, text=True, check=True).stdout.split()
    return out[:-1], out[-1]


PINS = {"opencv-python": "5.1.0.95", "opencv-python-headless": "5.1.0.95", "opencv-contrib-python": "5.1.0.95"}


def test_one_stale_distribution_names_every_installed_one_declared_last(tmp_path):
    specs, rc = misaligned(tmp_path, {"opencv-python": "4.11.0.86", "opencv-python-headless": "5.1.0.95"}, PINS)
    assert specs == ["opencv-python-headless==5.1.0.95", "opencv-python==5.1.0.95"]
    assert rc == "rc=0"


def test_aligned_or_absent_is_quiet(tmp_path):
    assert misaligned(tmp_path, {"opencv-python": "5.1.0.95", "opencv-python-headless": "5.1.0.95"}, PINS) == ([], "rc=1")
    other = tmp_path / "none"
    other.mkdir()
    assert misaligned(other, {}, PINS) == ([], "rc=1")


def test_start_and_heal_call_the_probe_and_parse_as_bash():
    for rel in ("start.sh", "scripts/heal_backend_venv.sh"):
        assert "venv_opencv_misaligned" in (ROOT / rel).read_text()
        subprocess.run(["bash", "-n", str(ROOT / rel)], check=True)


@pytest.mark.parametrize("system, release, opencv", [
    ("linux", "6.8.0-45-generic", "5.1.0.95"), ("linux", "5.15.167.4-microsoft-standard-WSL2", "5.1.0.95"),
    ("darwin", "22.6.0", "5.0.0.93"), ("darwin", "23.1.0", "5.0.0.93"), ("darwin", "24.0.0", "5.1.0.95"), ("darwin", "25.2.0", "5.1.0.95"),
])
def test_one_opencv_version_applies_on_every_system(system, release, opencv):
    """Markers hold no version comparison of the kernel's name: pip 25.0 raises InvalidVersion on a Linux one."""
    lines = [line for line in (ROOT / "backend" / "constraints.txt").read_text().splitlines() if line.startswith("opencv-")]
    pins = [Requirement(line) for line in lines]
    for name in ("opencv-python", "opencv-python-headless", "opencv-contrib-python"):
        held = [str(p.specifier) for p in pins if p.name == name
                and p.marker.evaluate({"sys_platform": system, "platform_release": release})]
        assert held == [f"=={opencv}"]
    assert not any(re.search(r"platform_(release|version)\s*[<>=~]", line) for line in lines)
