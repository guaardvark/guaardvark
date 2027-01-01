"""cane.config: where programs, output and readable footage come from (the CANE_* environment)."""
import dataclasses
import json
import os

import pytest

from cane import config
from cane.style import ROOT


def test_alone_the_pack_writes_to_its_own_out_folder_and_reads_footage_anywhere(tmp_path):
    cfg = config.load({})
    assert cfg.out_dir == (ROOT / "out" / "jobs").resolve()
    assert cfg.base == ROOT
    assert cfg.media_roots == ()
    assert cfg.allows(tmp_path / "anything.mp4") and cfg.allows("/etc/hostname")
    assert (cfg.ffmpeg, cfg.ffprobe) == ("ffmpeg", "ffprobe")


def test_the_sidecar_listens_on_loopback_port_8208_unless_told_otherwise():
    cfg = config.load({})
    assert (cfg.host, cfg.port) == ("127.0.0.1", 8208)
    cfg = config.load({"CANE_HOST": "127.0.0.2", "CANE_PORT": "9123"})
    assert (cfg.host, cfg.port) == ("127.0.0.2", 9123)


def test_a_port_that_is_not_a_number_is_refused():
    with pytest.raises(ValueError):
        config.load({"CANE_PORT": "eighty"})


def test_inside_guaardvark_output_and_footage_stay_under_its_folders(tmp_path):
    host = tmp_path / "gv"
    host.mkdir()
    cfg = config.load({"GUAARDVARK_ROOT": str(host)})
    out = host / "data" / "outputs" / "videos" / "citizen-cane"
    assert cfg.out_dir == out
    assert cfg.base == host
    assert cfg.media_roots == (host, (ROOT / "examples").resolve(), out)
    assert cfg.allows(host / "data" / "uploads" / "clip.mp4")
    assert cfg.allows(ROOT / "examples" / "media" / "wide.mp4")
    assert cfg.allows(out / "20260101-000000-abcd" / "t.mp4")
    assert not cfg.allows("/etc/hostname")
    assert not cfg.allows(tmp_path / "elsewhere" / "clip.mp4")


def test_cane_out_overrides_the_output_folder_and_is_made_absolute(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = config.load({"CANE_OUT": "renders", "GUAARDVARK_ROOT": str(tmp_path)})
    assert cfg.out_dir == tmp_path / "renders"
    assert cfg.out_dir in cfg.media_roots  # a job may read what an earlier job wrote


def test_media_roots_list_replaces_the_defaults(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    cfg = config.load({"CANE_MEDIA_ROOTS": f"{a}{os.pathsep}{os.pathsep}{b}", "GUAARDVARK_ROOT": str(tmp_path / "gv")})
    assert cfg.media_roots == (a, b)
    assert cfg.allows(a) and cfg.allows(a / "deep" / "er" / "x.mp4") and cfg.allows(b / "x.wav")
    assert not cfg.allows(tmp_path / "gv" / "x.mp4")


def test_a_folder_that_only_shares_a_prefix_is_not_inside_a_root(tmp_path):
    cfg = config.load({"CANE_MEDIA_ROOTS": str(tmp_path / "media")})
    assert not cfg.allows(tmp_path / "media-private" / "x.mp4")
    assert not cfg.allows(tmp_path / "media" / ".." / "secret.mp4")


def test_a_link_that_leaves_the_root_is_refused(tmp_path):
    root, outside = tmp_path / "media", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "x.mp4").write_bytes(b"")
    (root / "link").symlink_to(outside)
    cfg = config.load({"CANE_MEDIA_ROOTS": str(root)})
    assert not cfg.allows(root / "link" / "x.mp4")


def test_programs_come_from_the_environment():
    cfg = config.load({"CANE_FFMPEG": "/opt/ff/ffmpeg", "CANE_FFPROBE": "/opt/ff/ffprobe", "CANE_MELT": "/opt/melt"})
    assert (cfg.ffmpeg, cfg.ffprobe, cfg.melt) == ("/opt/ff/ffmpeg", "/opt/ff/ffprobe", "/opt/melt")


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A scratch tree standing in for / and the home folder, with a PATH that holds no melt and no Shotcut."""
    monkeypatch.setattr(config, "SYSTEM_ROOT", tmp_path / "root")
    monkeypatch.setattr(config, "_started", set())
    (tmp_path / "bin").mkdir()
    return {"HOME": str(tmp_path / "home"), "PATH": str(tmp_path / "bin")}


def program(path, text="#!/bin/sh\nexit 0\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return str(path)


def test_with_no_melt_anywhere_the_name_is_kept_so_the_failure_names_it_and_shotcut_is_empty(machine):
    cfg = config.load(machine)
    assert (cfg.melt, cfg.shotcut) == ("melt", "")


def test_melt_is_looked_for_on_the_path_then_snap_then_flatpak_then_the_portable_build_then_the_mac_app(machine, tmp_path):
    root, home = tmp_path / "root", tmp_path / "home"
    mac = program(root / "Applications/Shotcut.app/Contents/MacOS/melt")
    assert config.load(machine).melt == mac
    program(home / "Applications/shotcut-26.9.27/Shotcut.app/melt")
    newest = program(home / "Applications/shotcut-26.11.15/Shotcut.app/melt")  # 26.11 is newer than 26.9
    assert config.load(machine).melt == newest
    flatpak = program(root / "var/lib/flatpak/app/org.shotcut.Shotcut/current/active/files/bin/melt")
    assert config.load(machine).melt == flatpak
    launcher = program(root / "snap/bin/shotcut.melt")
    assert config.load(machine).melt == launcher
    wrapper = program(root / "snap/shotcut/current/melt")
    program(root / "snap/shotcut/current/bin/melt")  # never used: it needs the wrapper's library paths
    assert config.load(machine).melt == wrapper
    on_path = program(tmp_path / "bin" / "melt")
    assert config.load(machine).melt == on_path
    assert config.load({**machine, "CANE_MELT": "/opt/melt"}).melt == "/opt/melt"


def test_a_flatpak_melt_that_does_not_start_outside_its_sandbox_is_passed_over(machine, tmp_path):
    program(tmp_path / "root/var/lib/flatpak/app/org.shotcut.Shotcut/current/active/files/bin/melt", "#!/bin/sh\nexit 127\n")
    assert config.load(machine).melt == "melt"


def test_a_file_that_cannot_be_run_is_not_a_program(machine, tmp_path):
    (tmp_path / "root/snap/shotcut/current").mkdir(parents=True)
    (tmp_path / "root/snap/shotcut/current/melt").write_text("")
    assert config.load(machine).melt == "melt"


def test_shotcut_is_found_the_same_way_with_cane_shotcut_first(machine, tmp_path):
    root, home = tmp_path / "root", tmp_path / "home"
    mac = program(home / "Applications/Shotcut.app/Contents/MacOS/Shotcut")
    assert config.load(machine).shotcut == mac
    portable = program(home / "Applications/shotcut-26.11.15/Shotcut.app/shotcut")
    assert config.load(machine).shotcut == portable
    flatpak = program(home / ".local/share/flatpak/exports/bin/org.shotcut.Shotcut")
    assert config.load(machine).shotcut == flatpak
    snap = program(root / "snap/bin/shotcut")
    assert config.load(machine).shotcut == snap
    on_path = program(tmp_path / "bin" / "shotcut")
    assert config.load(machine).shotcut == on_path
    assert config.load({**machine, "CANE_SHOTCUT": "/opt/shotcut"}).shotcut == "/opt/shotcut"


def test_the_version_is_the_one_in_the_manifest_guaardvark_reads():
    manifest = json.loads((ROOT / "extension.json").read_text())
    assert config.VERSION == manifest["version"]
    assert config.VERSION == json.loads((ROOT / "plugin" / "plugin.json").read_text())["version"]


def test_load_reads_the_process_environment_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("GUAARDVARK_ROOT", raising=False)
    monkeypatch.setenv("CANE_PORT", "9456")
    monkeypatch.setenv("CANE_OUT", str(tmp_path / "o"))
    cfg = config.load()
    assert (cfg.port, cfg.out_dir) == (9456, tmp_path / "o")


def test_a_config_cannot_be_changed_after_loading():
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.load({}).port = 1
