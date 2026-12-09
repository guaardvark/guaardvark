"""One place decides PYTORCH_CUDA_ALLOC_CONF for the backend (backend/utils/alloc_conf.py).

On ROCm, expandable_segments:True corrupts large tensors (measured on an RX 7900 XTX
with torch 2.14.1+rocm7.2); on CUDA the backend keeps the options it always had.
"""
from __future__ import annotations

import logging
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.utils import alloc_conf as ac

ROOT = Path(__file__).resolve().parents[3]
ON_WSL = ac.on_wsl()  # the machine's own answer, before the fixture below hides it


@pytest.fixture(autouse=True)
def _not_wsl(monkeypatch):
    """The cases below are about CUDA and ROCm; WSL has its own test."""
    monkeypatch.setattr(ac, "on_wsl", lambda: False)


def test_wsl_gets_the_same_options_with_expandable_segments_off(monkeypatch):
    # Issue #506: under WSL2 expandable segments broke CUDA mappings in the VAE decode.
    monkeypatch.delenv(ac.VARIABLE, raising=False)
    assert ac.for_this_torch(ac.BACKEND_DEFAULT, rocm=False, wsl=True) == (
        "expandable_segments:False,max_split_size_mb:512,garbage_collection_threshold:0.8")
    assert ac.apply("expandable_segments:True", rocm=False, wsl=True) == "expandable_segments:False"


@pytest.mark.parametrize("options,rocm,want", [
    (ac.BACKEND_DEFAULT, False, ac.BACKEND_DEFAULT),
    (ac.BACKEND_DEFAULT, True, "expandable_segments:False,max_split_size_mb:512,garbage_collection_threshold:0.8"),
    ("max_split_size_mb:512,expandable_segments:True,roundup_power2_divisions:16", True,
     "max_split_size_mb:512,expandable_segments:False,roundup_power2_divisions:16"),
    ("max_split_size_mb:256", True, "max_split_size_mb:256"),
])
def test_rocm_gets_the_same_options_with_expandable_segments_off(options, rocm, want):
    assert ac.for_this_torch(options, rocm=rocm) == want


def test_apply_sets_an_unset_variable(monkeypatch):
    monkeypatch.delenv(ac.VARIABLE, raising=False)
    assert ac.apply("expandable_segments:True", rocm=True) == "expandable_segments:False"
    assert ac.apply("expandable_segments:True", rocm=False) == "expandable_segments:False"  # already set: kept


def test_apply_keeps_what_was_set_on_cuda(monkeypatch):
    monkeypatch.setenv(ac.VARIABLE, "expandable_segments:True,max_split_size_mb:128")
    assert ac.apply(rocm=False) == "expandable_segments:True,max_split_size_mb:128"


def test_apply_turns_an_inherited_expandable_segments_off_on_rocm(monkeypatch, caplog):
    monkeypatch.setenv(ac.VARIABLE, "expandable_segments:True,max_split_size_mb:128")
    with caplog.at_level(logging.WARNING, logger=ac.__name__):
        assert ac.apply(rocm=True) == "expandable_segments:False,max_split_size_mb:128"
    assert "turned off on ROCm" in caplog.text
    import os
    assert os.environ[ac.VARIABLE] == "expandable_segments:False,max_split_size_mb:128"


def test_override_replaces_what_was_set(monkeypatch):
    monkeypatch.setenv(ac.VARIABLE, "max_split_size_mb:128")
    assert ac.apply("expandable_segments:True,roundup_power2_divisions:16", override=True, rocm=False) == (
        "expandable_segments:True,roundup_power2_divisions:16")


@pytest.mark.parametrize("hip_line,rocm", [
    ("hip: Optional[str] = '7.2.53211'", True),
    ("hip = '6.3.42134-a9a80e791'", True),
    ("hip: Optional[str] = None", False),
])
def test_rocm_is_read_from_torch_version_py(tmp_path, monkeypatch, hip_line, rocm):
    (tmp_path / "version.py").write_text(f"cuda: Optional[str] = None\n{hip_line}\n")
    monkeypatch.setattr(ac.importlib.util, "find_spec",
                        lambda name: SimpleNamespace(submodule_search_locations=[str(tmp_path)]))
    assert ac.torch_is_rocm() is rocm


def test_no_torch_is_not_rocm(monkeypatch):
    monkeypatch.setattr(ac.importlib.util, "find_spec", lambda name: None)
    assert ac.torch_is_rocm() is False


def test_the_cli_prints_the_setting_for_this_torch(tmp_path):
    # As the start scripts run it: as a file, isolated, from any directory.
    out = subprocess.run([sys.executable, "-I", str(ROOT / "backend" / "utils" / "alloc_conf.py")],
                         cwd=tmp_path, capture_output=True, text=True, check=True).stdout.strip()
    assert out == ac.for_this_torch(ac.BACKEND_DEFAULT, wsl=ON_WSL)


def test_the_cli_imports_nothing_from_the_backend(tmp_path):
    # The start scripts pay for every import; the helper needs only the standard library.
    probe = (f"import runpy, sys; sys.argv = ['alloc_conf.py']; "
             f"runpy.run_path({str(ROOT / 'backend' / 'utils' / 'alloc_conf.py')!r}, run_name='__main__'); "
             f"print('BACKEND' if any(m == 'backend' or m.startswith('backend.') for m in sys.modules) else 'CLEAN')")
    out = subprocess.run([sys.executable, "-I", "-c", probe], cwd=tmp_path,
                         capture_output=True, text=True, check=True).stdout.split()
    assert out[-1] == "CLEAN"


@pytest.mark.parametrize("script", ["start.sh", "start_celery.sh"])
def test_both_start_scripts_ask_the_helper_and_fall_back_to_the_backend_default(script):
    text = (ROOT / script).read_text(encoding="utf-8")
    exports = re.findall(r'export PYTORCH_CUDA_ALLOC_CONF="(.*?)"\n', text, re.S)
    assert len(exports) == 1
    assert '-I "$SCRIPT_DIR/backend/utils/alloc_conf.py"' in exports[0]
    assert "-m backend" not in exports[0]
    assert f'echo "{ac.BACKEND_DEFAULT}"' in exports[0]


def test_no_backend_module_sets_the_variable_itself():
    # Every in-process setting goes through apply(), so ROCm is handled once.
    direct = re.compile(r"""os\.environ\[\s*['"]PYTORCH_CUDA_ALLOC_CONF['"]\s*\]\s*=""")
    offenders = [str(p.relative_to(ROOT)) for p in (ROOT / "backend" / "services").glob("*.py")
                 if direct.search(p.read_text(encoding="utf-8"))]
    assert offenders == []
