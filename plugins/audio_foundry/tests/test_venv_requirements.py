"""The main venv's requirement files, and the check that reads them.

chatterbox-tts pins torch and transformers to releases with known
vulnerabilities, so it is installed without its dependencies and the floors
live in requirements.txt. These tests fail if that arrangement is undone.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from packaging.requirements import Requirement

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
VENV_SYNC = PLUGIN_ROOT / "scripts" / "venv_sync.sh"


def _requirements(name: str) -> dict[str, Requirement]:
    reqs = {}
    for raw in (PLUGIN_ROOT / name).read_text(encoding="utf-8").splitlines():
        line = raw.split(" #", 1)[0].split(" --", 1)[0].strip()
        if line and not line.startswith("#"):
            req = Requirement(line)
            reqs[req.name.lower()] = req
    return reqs


def test_chatterbox_is_installed_without_its_dependencies():
    assert "chatterbox-tts" not in _requirements("requirements.txt")
    assert "chatterbox-tts" in _requirements("requirements-nodeps.txt")


@pytest.mark.parametrize("package, vulnerable, fixed", [
    ("torch", ["2.6.0", "2.9.1"], "2.10.0"),              # CVE-2026-24747
    ("transformers", ["5.2.0", "5.9.0"], "5.10.0"),       # CVE-2026-4372, -5241, -9856
])
def test_security_floors(package, vulnerable, fixed):
    spec = _requirements("requirements.txt")[package].specifier
    for version in vulnerable:
        assert not spec.contains(version), f"{package} {version} must not satisfy '{spec}'"
    assert spec.contains(fixed)


def test_chatterbox_is_pinned_to_a_commit_archive_and_its_hash():
    req = _requirements("requirements-nodeps.txt")["chatterbox-tts"]
    assert re.fullmatch(
        r"https://github\.com/resemble-ai/chatterbox/archive/[0-9a-f]{40}\.tar\.gz", req.url)
    line = next(raw for raw in (PLUGIN_ROOT / "requirements-nodeps.txt").read_text().splitlines()
                if raw.startswith("chatterbox-tts"))
    assert re.search(r" --hash=sha256:[0-9a-f]{64}$", line)
    # pip checks that hash only in hash-checking mode.
    assert "--no-deps --require-hashes" in VENV_SYNC.read_text()


def _requirements_ok(tmp_path: Path, *lines: str, site: Path | None = None) -> subprocess.CompletedProcess:
    """Run af_requirements_ok against a stand-in venv that is this interpreter
    (``site``, when given, is put on its path)."""
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True, exist_ok=True)
    # A wrapper, not a symlink: a symlinked interpreter resolves to the base
    # Python and would not see this environment's packages.
    python = venv_bin / "python"
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    python.chmod(0o755)
    reqs = tmp_path / "reqs.txt"
    reqs.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return subprocess.run(
        ["bash", "-c", '. "$1"; af_requirements_ok "$2" "$3"', "_",
         str(VENV_SYNC), str(tmp_path / "venv"), str(reqs)],
        capture_output=True, text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
             **({"PYTHONPATH": str(site)} if site else {})},
    )


def test_requirements_check_passes_when_satisfied(tmp_path):
    result = _requirements_ok(tmp_path, "# comment", "pytest>=1.0   # trailing comment", "packaging")
    assert result.returncode == 0, result.stderr


def test_requirements_check_names_an_old_package(tmp_path):
    result = _requirements_ok(tmp_path, "pytest>=99999")
    assert result.returncode == 1
    assert "REQUIREMENTS_FAIL: pytest" in result.stderr


def test_requirements_check_names_a_missing_package(tmp_path):
    result = _requirements_ok(tmp_path, "no-such-package-for-this-test")
    assert result.returncode == 1
    assert "is not installed" in result.stderr


def test_requirements_check_skips_markers_for_other_pythons(tmp_path):
    result = _requirements_ok(tmp_path, 'no-such-package-for-this-test; python_version < "3.0"')
    assert result.returncode == 0, result.stderr


def test_requirements_check_reads_past_a_hash_option(tmp_path):
    result = _requirements_ok(tmp_path, "pytest>=1.0 --hash=sha256:" + "0" * 64)
    assert result.returncode == 0, result.stderr


URL = "https://example.invalid/fakepkg-0123456789abcdef.tar.gz"


def _installed_fake(tmp_path: Path, url: str | None) -> Path:
    """A site dir holding fakepkg 1.0, installed from ``url`` (None: from an index)."""
    site = tmp_path / "site"
    info = site / "fakepkg-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: fakepkg\nVersion: 1.0\n")
    if url:
        (info / "direct_url.json").write_text(json.dumps({"url": url, "archive_info": {}}))
    return site


def test_requirements_check_passes_a_package_built_from_its_pinned_url(tmp_path):
    result = _requirements_ok(tmp_path, f"fakepkg @ {URL} --hash=sha256:{'0' * 64}",
                              site=_installed_fake(tmp_path, URL))
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("installed_from", [None, "https://example.invalid/fakepkg-other.tar.gz"])
def test_requirements_check_names_a_release_where_a_url_is_pinned(tmp_path, installed_from):
    """The same name and version from PyPI, or another source, is not the pinned build."""
    result = _requirements_ok(tmp_path, f"fakepkg @ {URL}", site=_installed_fake(tmp_path, installed_from))
    assert result.returncode == 1
    assert "REQUIREMENTS_FAIL: fakepkg was installed from" in result.stderr


@pytest.mark.parametrize("installed_from, forced", [(None, True), (URL, False)])
def test_sync_reinstalls_a_package_that_is_not_the_pinned_build(tmp_path, installed_from, forced):
    """pip keeps an installed release whose name and version match a URL pin, so the
    sync forces the reinstall then, and only then. pip itself is a stand-in here."""
    site = _installed_fake(tmp_path, installed_from)
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    calls = tmp_path / "pip-calls"
    python = venv_bin / "python"
    python.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "-m" ] && [ "$2" = "pip" ]; then echo "$*" >> "{calls}"; exit 0; fi\n'
        f'exec "{sys.executable}" "$@"\n', encoding="utf-8")
    python.chmod(0o755)
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "requirements.txt").write_text("")
    (plugin / "requirements-nodeps.txt").write_text(f"fakepkg @ {URL} --hash=sha256:{'0' * 64}\n")
    result = subprocess.run(
        ["bash", "-c", '. "$1"; af_sync_main_venv "$2" "$3" "$4"', "_",
         str(VENV_SYNC), str(tmp_path / "venv"), str(plugin), str(tmp_path / "no-repo")],
        capture_output=True, text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(site)},
    )
    assert result.returncode == 0, result.stderr
    nodeps = [c for c in calls.read_text().splitlines() if "requirements-nodeps.txt" in c]
    assert len(nodeps) == 1 and "--no-deps --require-hashes" in nodeps[0]
    assert ("--force-reinstall" in nodeps[0]) is forced
