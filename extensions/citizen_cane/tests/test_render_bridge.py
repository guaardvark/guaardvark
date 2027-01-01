"""Runs the tests marked `render` under a Python that has skia when this one does not.

Guaardvark's backend Python has pytest and no skia; the pack's .venv has skia and no pytest. So
the render tests run in a second process: the pack's Python, with this Python's pytest appended
to the end of its path (nothing is installed, and the pack's own numpy and skia stay first).
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import FFMPEG, FFPROBE, HAVE_RENDER_DEPS, RENDER_PYTHON, ROOT

RUN = "import sys; sys.path.append(sys.argv.pop(1)); import pytest; sys.exit(pytest.main(sys.argv[1:]))"


def test_render_tests_pass_under_the_packs_python(pytestconfig):
    if HAVE_RENDER_DEPS:
        pytest.skip("this Python has the render dependencies; the render tests ran here")
    if not RENDER_PYTHON:
        pytest.skip("no Python with skia, uharfbuzz and numpy: set CANE_TEST_PYTHON or create .venv")
    if not (FFMPEG and FFPROBE):
        pytest.skip("ffmpeg and ffprobe are not installed")
    theirs = subprocess.run([RENDER_PYTHON, "-c", "import sys; print(*sys.version_info[:2])"], capture_output=True,
                            text=True, timeout=60).stdout.split()
    if theirs != [str(v) for v in sys.version_info[:2]]:
        pytest.skip(f"the render Python is {'.'.join(theirs)}, this one {sys.version_info[0]}.{sys.version_info[1]}: "
                    "it cannot borrow this pytest")
    site = str(Path(pytest.__file__).resolve().parent.parent)
    env = {**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([RENDER_PYTHON, "-c", RUN, site, "-q", "-m", "render", "-p", "no:cacheprovider",
                        str(ROOT / "tests")], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=900)
    tail = (r.stdout.strip().splitlines() or [""])[-1]
    pytestconfig.cane_bridge_summary = f"render tests under {RENDER_PYTHON}: {tail}"
    assert r.returncode == 0, f"{r.stdout[-8000:]}\n{r.stderr[-2000:]}"
    passed = re.search(r"(\d+) passed", tail)
    assert passed and int(passed[1]) > 0, tail
