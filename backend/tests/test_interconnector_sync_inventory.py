"""The Interconnector's repository inventory: what git lists, minus what must stay.

Each test builds a small real git checkout in tmp_path; nothing is patched.
"""
import shutil
import subprocess

import pytest

from backend.services import interconnector_sync_inventory as inventory
from backend.services.interconnector_file_sync_service import InterconnectorFileSyncService

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _write(root, rel, text="x\n"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture()
def checkout(tmp_path, monkeypatch):
    root = tmp_path / "install"
    root.mkdir()
    monkeypatch.setenv("GUAARDVARK_ROOT", str(root))
    tracked = [
        "backend/app.py",                 # on the allowlist
        "cli/llx/banner_art.py",          # on the allowlist (cli/)
        "newpkg/__init__.py",             # tracked, outside the allowlist
        "docker/entrypoint.sh",           # tracked, outside the allowlist
        "data/agent/recipes.json",        # tracked, stopped by the data/ exclude
        ".env.example",                   # tracked, stopped by the .env exclude
        "deploy/server.pem",              # tracked, refused by the never-sync list
        "docs/local-workspace-only/n.md", # tracked by mistake, refused
    ]
    for rel in tracked:
        _write(root, rel)
    _write(root, ".gitignore", "ignored/\n")
    _write(root, "ignored/scratch.py")
    _write(root, "loose_note.txt")        # untracked, not ignored
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "--", ".gitignore", *tracked], check=True)
    return root


@pytest.fixture()
def svc():
    return InterconnectorFileSyncService()


def test_git_checkout_lists_tracked_and_untracked(checkout):
    listing = inventory.repository_files(checkout)
    assert listing["source"] == inventory.SOURCE_GIT
    assert "newpkg/__init__.py" in listing["tracked"]
    assert listing["untracked"] == ["loose_note.txt"]
    assert "ignored/scratch.py" not in listing["tracked"] + listing["untracked"]


def test_additions_are_tracked_files_outside_the_allowlist(checkout, svc):
    extra, source = inventory.inventory_additions(svc, checkout, svc.default_sync_paths)
    assert source == inventory.SOURCE_GIT
    assert sorted(extra) == ["docker/entrypoint.sh", "newpkg/__init__.py"]
    for kept_back in (
        "data/agent/recipes.json", ".env.example", "deploy/server.pem",
        "docs/local-workspace-only/n.md", "loose_note.txt", "backend/app.py",
    ):
        assert kept_back not in extra


def test_report_names_missed_withheld_and_excluded(checkout, svc):
    report = inventory.build_report(svc, checkout, full=True)
    assert "newpkg/__init__.py" in report["missed_today"]["files"]
    assert "cli/llx/banner_art.py" not in report["missed_today"]["files"]
    assert "data/agent/recipes.json" in report["tracked_but_excluded"]["files"]
    withheld = {w["path"] for w in report["withheld_by_never_sync"]}
    assert withheld == {"deploy/server.pem", "docs/local-workspace-only/n.md"}
    assert report["untracked_outside_allowlist"]["files"] == ["loose_note.txt"]
    counts = report["counts"]
    assert counts["with_inventory_switch_on"] == counts["allowlist_sync_today"] + counts["missed_today"]


def test_scan_adds_inventory_only_when_asked(checkout, svc):
    off = {f["path"] for f in svc.scan_files(include_content=False, use_inventory=False)}
    on = {f["path"] for f in svc.scan_files(include_content=False, use_inventory=True)}
    assert "newpkg/__init__.py" not in off
    assert off < on
    assert {"newpkg/__init__.py", "docker/entrypoint.sh"} <= on - off
    assert not {"deploy/server.pem", "data/agent/recipes.json", "loose_note.txt"} & on


def test_switch_is_off_without_a_setting(checkout, svc):
    # No app context here, as in any script: the switch reads as off and the
    # default scan is the allowlist scan.
    assert svc.inventory_switch_on() is False
    default = {f["path"] for f in svc.scan_files(include_content=False)}
    assert "newpkg/__init__.py" not in default


def test_named_paths_are_not_widened(checkout, svc):
    files = svc.scan_files(["backend/app.py"], include_content=False, use_inventory=True)
    assert [f["path"] for f in files] == ["backend/app.py"]


def test_manifest_stands_in_when_there_is_no_git(tmp_path, monkeypatch, svc):
    root = tmp_path / "unpacked"
    root.mkdir()
    monkeypatch.setenv("GUAARDVARK_ROOT", str(root))
    _write(root, "newpkg/__init__.py")
    _write(root, "not_listed.py")
    _write(root, inventory.MANIFEST_NAME, "# release files\nnewpkg/__init__.py\ngone.py\n")
    listing = inventory.repository_files(root)
    assert listing["source"] == inventory.SOURCE_MANIFEST
    assert listing["tracked"] == ["newpkg/__init__.py"]
    extra, _ = inventory.inventory_additions(svc, root, svc.default_sync_paths)
    assert extra == ["newpkg/__init__.py"]


def test_manifest_lines_that_leave_the_install_are_dropped(tmp_path):
    root = tmp_path / "unpacked"
    root.mkdir()
    _write(tmp_path, "outside.py")
    _write(root, "kept.py")
    _write(root, inventory.MANIFEST_NAME, "\n".join([
        "kept.py", str(tmp_path / "outside.py"), "../outside.py", "sub/../../outside.py",
        "C:/Windows/win.ini", "..\\outside.py"]) + "\n")
    assert inventory.read_manifest(root) == ["kept.py"]
    assert inventory.repository_files(root)["tracked"] == ["kept.py"]


def test_no_git_and_no_manifest_adds_nothing(tmp_path, monkeypatch, svc):
    root = tmp_path / "bare"
    root.mkdir()
    monkeypatch.setenv("GUAARDVARK_ROOT", str(root))
    _write(root, "newpkg/__init__.py")
    extra, source = inventory.inventory_additions(svc, root, svc.default_sync_paths)
    assert (extra, source) == ([], inventory.SOURCE_NONE)


@pytest.mark.parametrize("path", [
    "docs/local-workspace-only/notes.md",
    ".claude/settings.local.json",
    "deploy/id_ed25519",
    "certs/server.key",
    "scripts/.portable-local-patterns",
    "tools/credentials.json",
])
def test_never_sync_refuses(path):
    assert inventory.never_sync_reason(path) is not None


@pytest.mark.parametrize("path", [
    "backend/utils/key_utils.py",
    "frontend/src/components/KeyboardShortcuts.jsx",
    "docs/claude-setup.md",
    "scripts/secrets_scan.py",
])
def test_never_sync_leaves_source_alone(path):
    assert inventory.never_sync_reason(path) is None
