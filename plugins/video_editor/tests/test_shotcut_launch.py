"""Opening a project in Shotcut: found where it installs to, refused plainly
when it is not installed, and never reported open when no window came up."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from mlt import render
from mlt.render import MeltNotFound, ShotcutDidNotOpen, ShotcutNotFound, open_in_shotcut
from service import config_loader


def _program(tmp_path: Path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return str(path)


def test_shotcut_is_found_by_its_setting_and_missing_without_any_install(tmp_path, monkeypatch):
    monkeypatch.setattr(config_loader, "shotcut_candidates", lambda: [str(tmp_path / "absent")])
    assert config_loader.resolve_shotcut() is None
    program = _program(tmp_path, "shotcut", "exit 0")
    monkeypatch.setattr(config_loader, "shotcut_candidates", lambda: [str(tmp_path / "absent"), program])
    assert config_loader.resolve_shotcut() == program


def test_the_candidates_cover_the_setting_path_snap_and_flatpak(tmp_path, monkeypatch):
    monkeypatch.setenv("VIDEO_EDITOR_SHOTCUT_PATH", "/opt/mine/shotcut")
    monkeypatch.setattr(config_loader.platform, "system", lambda: "Linux")
    monkeypatch.setattr(config_loader.shutil, "which", lambda name: None)
    found = config_loader.shotcut_candidates()
    assert found[0] == "/opt/mine/shotcut"
    assert "/snap/bin/shotcut" in found and "/var/lib/flatpak/exports/bin/org.shotcut.Shotcut" in found
    # Flatpak itself is not Shotcut: only its exported Shotcut launcher counts.
    assert not any(os.path.basename(c) == "flatpak" for c in found)


def test_without_shotcut_the_refusal_says_what_to_install(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "_resolve_shotcut", lambda: None)
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: started.append(a))
    with pytest.raises(ShotcutNotFound) as refused:
        open_in_shotcut(tmp_path / "cut.mlt")
    message = str(refused.value)
    assert message.startswith("Shotcut is not installed on this machine")
    assert "sudo apt-get install -y shotcut" in message and str(tmp_path / "cut.mlt") in message
    assert started == []


def test_a_shotcut_that_closes_at_once_is_not_reported_open(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "_resolve_shotcut", lambda: _program(tmp_path, "shotcut", "exit 3"))
    with pytest.raises(ShotcutDidNotOpen, match=r"closed as soon as it started \(exit 3\)"):
        open_in_shotcut(tmp_path / "cut.mlt")


def test_a_started_shotcut_answers_with_its_program(tmp_path, monkeypatch):
    # A launcher that hands the file to a running Shotcut and leaves ends with 0.
    program = _program(tmp_path, "shotcut", "exit 0")
    monkeypatch.setattr(render, "_resolve_shotcut", lambda: program)
    assert open_in_shotcut(tmp_path / "cut.mlt") == program
    # One that stays up past the watch is open too.
    monkeypatch.setattr(render, "SHOTCUT_STARTED_WITHIN_S", 0.2)
    program = _program(tmp_path, "shotcut-stays", "sleep 1")
    monkeypatch.setattr(render, "_resolve_shotcut", lambda: program)
    assert open_in_shotcut(tmp_path / "cut.mlt") == program


def test_missing_melt_is_said_plainly(monkeypatch):
    monkeypatch.setattr(render, "_shared_resolve_melt", None)
    monkeypatch.setattr(render.shutil, "which", lambda name: None)
    with pytest.raises(MeltNotFound) as refused:
        render._resolve_melt("melt")
    message = str(refused.value)
    assert message.startswith("melt, which renders the video, is not installed on this machine.")
    assert "sudo apt-get install -y melt" in message and "$PATH" not in message


def test_a_melt_with_fedora_s_name_is_found(tmp_path, monkeypatch):
    program = _program(tmp_path, "mlt-melt", "exit 0")
    for key in ("VIDEO_EDITOR_MELT_PATH", "MELT_PATH"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(config_loader.shutil, "which", lambda name: str(program) if name == "mlt-melt" else None)
    assert config_loader.resolve_melt_path("") == Path(program)


def test_the_render_module_gets_the_shared_resolvers_the_way_the_plugin_runs():
    # Without them a melt outside PATH (the Shotcut snap's) is found by the
    # backend's check and then not by the render.
    assert render._shared_resolve_melt is config_loader.resolve_melt_path
    assert render._resolve_shotcut is config_loader.resolve_shotcut
