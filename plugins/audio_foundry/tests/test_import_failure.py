"""A voice backend whose package is installed but does not import says why.

Observed on a ROCm machine: kokoro was installed, but a torchvision built for
another torch made transformers fail to import AlbertModel, and the page said
"kokoro package not installed. Run: pip install kokoro". A package that is not
on the path keeps that message; one that is there now reports the real error.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backends import voice_gen_chatterbox as vgc  # noqa: E402
from backends import voice_gen_kokoro as vgk  # noqa: E402
from backends.import_failure import MAX_DETAIL, import_failure  # noqa: E402

REAL_ERROR = "cannot import name 'AlbertModel' from 'transformers'"


def _broken_package(tmp_path, monkeypatch, name, files):
    """``name`` on the path, importable as a package, failing inside ``files``."""
    pkg = tmp_path / "site" / name
    pkg.mkdir(parents=True)
    for rel, body in files.items():
        (pkg / rel).write_text(body)
    monkeypatch.syspath_prepend(str(tmp_path / "site"))
    for mod in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
        monkeypatch.delitem(sys.modules, mod)


def _absent(monkeypatch, name):
    # None in sys.modules: import raises ImportError and find_spec finds nothing.
    monkeypatch.setitem(sys.modules, name, None)


def test_a_missing_package_keeps_the_not_installed_message():
    err = import_failure("no_such_package_for_this_test", "kokoro", ImportError("No module named x"),
                         "Run: pip install kokoro")
    assert str(err) == "kokoro package not installed. Run: pip install kokoro"


def test_an_installed_package_that_fails_to_import_shows_the_error():
    err = import_failure("json", "kokoro", ImportError(REAL_ERROR), "Run: pip install kokoro")
    assert "installed in the Audio Foundry environment but failed to import" in str(err)
    assert f"ImportError: {REAL_ERROR}" in str(err)
    assert "pip install" not in str(err)


def test_a_long_error_is_cut():
    err = import_failure("json", "kokoro", ImportError("x" * 5000), "hint")
    assert str(err).endswith("...")
    assert len(str(err)) < MAX_DETAIL + 200


def test_kokoro_installed_but_broken(tmp_path, monkeypatch):
    _broken_package(tmp_path, monkeypatch, "kokoro", {"__init__.py": f"raise ImportError({REAL_ERROR!r})\n"})
    with pytest.raises(RuntimeError) as e:
        vgk.KokoroBackend(output_root=tmp_path)._get_or_load_pipeline("a")
    assert REAL_ERROR in str(e.value)
    assert "not installed" not in str(e.value)


def test_kokoro_missing(tmp_path, monkeypatch):
    _absent(monkeypatch, "kokoro")
    with pytest.raises(RuntimeError) as e:
        vgk.KokoroBackend(output_root=tmp_path)._get_or_load_pipeline("a")
    assert str(e.value) == "kokoro package not installed. Run: pip install kokoro"


def test_chatterbox_installed_but_broken(tmp_path, monkeypatch):
    pytest.importorskip("torch")
    _broken_package(tmp_path, monkeypatch, "chatterbox",
                    {"__init__.py": "", "tts.py": f"raise ImportError({REAL_ERROR!r})\n"})
    with pytest.raises(RuntimeError) as e:
        vgc.ChatterboxBackend(output_root=tmp_path).load()
    assert REAL_ERROR in str(e.value)
    assert "not installed" not in str(e.value)
