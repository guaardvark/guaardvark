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


def test_inventory_is_off_without_a_setting(checkout, svc):
    # No app context here, as in any script: the default applies, and it is off.
    assert svc.inventory_switch_on() is False


def test_inventory_on_carries_tracked_files_outside_the_paths(checkout, svc, monkeypatch):
    monkeypatch.setattr("backend.services.interconnector_file_sync_service.INVENTORY_DEFAULT_ON", True)
    assert svc.inventory_switch_on() is True
    default = {f["path"] for f in svc.scan_files(include_content=False)}
    assert {"newpkg/__init__.py", "docker/entrypoint.sh", "cli/llx/banner_art.py"} <= default
    assert not {"deploy/server.pem", "data/agent/recipes.json", "loose_note.txt"} & default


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


def _reasons(check):
    return {item["path"]: item["reason"] for item in check["tracked_not_sent"]["files"]}


def test_preflight_names_every_tracked_file_left_behind(checkout, svc):
    check = inventory.preflight(svc, checkout, inventory_on=True, full=True)
    reasons = _reasons(check)
    assert set(reasons) == {
        "data/agent/recipes.json", ".env.example", "deploy/server.pem",
        "docs/local-workspace-only/n.md", ".gitignore",
    }
    assert reasons["data/agent/recipes.json"] == "exclude rule data/"
    assert reasons[".env.example"] == "exclude rule .env"
    assert reasons["deploy/server.pem"] == "never-sync list: name matches *.pem"
    assert reasons["docs/local-workspace-only/n.md"] == "never-sync list: under local-workspace-only/"
    # Sent plus left behind is everything the repository tracks.
    tracked = set(inventory.repository_files(checkout)["tracked"])
    sent = {f["path"] for f in svc.scan_files(include_content=False, use_inventory=True)}
    assert tracked - sent == set(reasons)
    assert check["will_send"]["count"] == len(sent)


def test_preflight_with_inventory_off_notes_it_quietly(checkout, svc):
    check = inventory.preflight(svc, checkout, inventory_on=False, full=True)
    reasons = _reasons(check)
    assert reasons["newpkg/__init__.py"] == inventory.REASON_OUTSIDE_PATHS
    assert reasons["docker/entrypoint.sh"] == inventory.REASON_OUTSIDE_PATHS
    # Nothing the other machine loads at start is among them: a note, not a warning.
    assert check["ok"] is True
    codes = {w["code"]: w for w in check["warnings"]}
    assert codes["inventory_off"]["level"] == "info"
    assert "startup_files_left_out" not in codes


def test_preflight_warns_about_a_backend_package_outside_the_paths(checkout, svc):
    _write(checkout, "backend/newpkg/__init__.py")
    _write(checkout, "backend/newpkg/core.py")
    subprocess.run(["git", "-C", str(checkout), "add", "--", "backend/newpkg"], check=True)
    check = inventory.preflight(svc, checkout, inventory_on=False, full=True)
    assert check["ok"] is False
    codes = {w["code"]: w for w in check["warnings"]}
    assert codes["startup_files_left_out"]["level"] == "warning"
    assert codes["startup_files_left_out"]["names"] == ["backend/newpkg/"]
    assert "backend/newpkg/" in codes["startup_files_left_out"]["message"]
    # With the inventory on the package is sent, so nothing is missing.
    check = inventory.preflight(svc, checkout, inventory_on=True, full=True)
    assert "startup_files_left_out" not in {w["code"] for w in check["warnings"]}


def test_preflight_warns_about_a_vite_config_import_outside_the_paths(checkout, svc):
    _write(checkout, "frontend/vite.config.js", 'import gate from "./someGate.js";\n')
    _write(checkout, "frontend/someGate.js")
    subprocess.run(
        ["git", "-C", str(checkout), "add", "--", "frontend/vite.config.js", "frontend/someGate.js"],
        check=True,
    )
    check = inventory.preflight(svc, checkout, inventory_on=False, full=True)
    codes = {w["code"]: w for w in check["warnings"]}
    assert codes["startup_files_left_out"]["names"] == ["frontend/someGate.js"]


def test_preflight_warns_about_files_that_are_not_committed(checkout, svc):
    _write(checkout, "cli/llx/new_command.py")       # inside the sync paths
    _write(checkout, "brandnew/__init__.py")         # a new top-level package
    _write(checkout, "ignored/more_scratch.py")      # git ignores it
    check = inventory.preflight(svc, checkout, inventory_on=True, full=True)
    assert check["ok"] is True
    assert check["uncommitted_not_sent"]["files"] == ["brandnew/__init__.py", "loose_note.txt"]
    assert check["uncommitted_sent_from_disk"]["files"] == ["cli/llx/new_command.py"]
    codes = {w["code"]: w for w in check["warnings"]}
    assert codes["uncommitted_not_sent"]["level"] == "info"
    assert codes["uncommitted_not_sent"]["count"] == 2
    assert codes["uncommitted_sent_from_disk"]["count"] == 1
    # An uncommitted backend package outside the paths is the one that breaks a box.
    _write(checkout, "backend/brandnew/__init__.py")
    check = inventory.preflight(svc, checkout, inventory_on=True, full=True)
    assert check["ok"] is False
    codes = {w["code"]: w for w in check["warnings"]}
    assert codes["startup_files_left_out"]["names"] == ["backend/brandnew/"]
    assert codes["uncommitted_not_sent"]["count"] == 2
    # The scan agrees: the file inside the paths travels, the new package does not.
    sent = {f["path"] for f in svc.scan_files(include_content=False, use_inventory=True)}
    assert "cli/llx/new_command.py" in sent
    assert "brandnew/__init__.py" not in sent

    subprocess.run(["git", "-C", str(checkout), "add", "--", "brandnew/__init__.py"], check=True)
    sent = {f["path"] for f in svc.scan_files(include_content=False, use_inventory=True)}
    assert "brandnew/__init__.py" in sent


def test_preflight_is_ok_on_a_clean_checkout(checkout, svc):
    (checkout / "loose_note.txt").unlink()
    check = inventory.preflight(svc, checkout, inventory_on=True)
    assert check["ok"] is True
    assert {w["level"] for w in check["warnings"]} == {"info"}


def test_preflight_reports_changed_deleted_oversized_and_linked(checkout, svc, monkeypatch):
    _write(checkout, "backend/app.py", "changed\n")
    (checkout / "newpkg" / "__init__.py").unlink()
    _write(checkout, "docker/big.bin", "x" * 64)
    _write(checkout, "docs/demo.mp4", "x" * 64)
    (checkout / "linked").symlink_to(checkout / "newpkg", target_is_directory=True)
    subprocess.run(
        ["git", "-C", str(checkout), "add", "--", "docker/big.bin", "docs/demo.mp4", "linked"],
        check=True,
    )
    monkeypatch.setattr(
        "backend.services.interconnector_file_sync_service.MAX_FILE_SIZE_BYTES", 32
    )
    check = inventory.preflight(svc, checkout, inventory_on=True, full=True)
    reasons = _reasons(check)
    assert reasons["newpkg/__init__.py"] == inventory.REASON_MISSING
    assert reasons["linked"] == inventory.REASON_LINK
    assert reasons["docker/big.bin"].startswith("larger than")
    assert check["modified_not_committed"]["files"] == ["backend/app.py"]
    codes = {w["code"]: w["level"] for w in check["warnings"]}
    assert codes["too_large"] == "info"
    assert codes["missing_on_disk"] == "info"
    assert codes["too_large_media"] == "info"
    assert codes["links"] == "info"
    assert codes["modified_not_committed"] == "info"


def test_preflight_without_a_repository_checks_backend_on_disk(tmp_path, monkeypatch, svc):
    root = tmp_path / "bare"
    root.mkdir()
    monkeypatch.setenv("GUAARDVARK_ROOT", str(root))
    _write(root, "backend/app.py")
    check = inventory.preflight(svc, root, inventory_on=True)
    assert check["source"] == inventory.SOURCE_NONE
    codes = {w["code"]: w for w in check["warnings"]}
    assert codes["no_repository"]["level"] == "info"
    assert check["ok"] is True
    assert check["will_send"]["count"] == 1
    _write(root, "backend/newpkg/__init__.py")
    check = inventory.preflight(svc, root, inventory_on=True)
    codes = {w["code"]: w for w in check["warnings"]}
    assert codes["startup_files_left_out"]["names"] == ["backend/newpkg/"]


@pytest.mark.parametrize("path, sent, reason", [
    ("cli/llx/banner_art.py", True, "inside the sync path cli/"),
    ("newpkg/__init__.py", True, "tracked by the repository (git)"),
    ("data/agent/recipes.json", False, "exclude rule data/"),
    ("deploy/server.pem", False, "never-sync list: name matches *.pem"),
    ("loose_note.txt", False, "not committed, and outside the sync paths"),
    ("nowhere.py", False, "not a file in this install"),
    ("../outside.py", False, "not a file in this install"),
])
def test_explain_path(checkout, svc, path, sent, reason):
    answer = inventory.explain_path(svc, checkout, path, inventory_on=True)
    assert (answer["sent"], answer["reason"]) == (sent, reason)


def test_explain_path_flags_an_uncommitted_file_inside_the_paths(checkout, svc):
    _write(checkout, "scripts/lib/new_helper.sh")
    answer = inventory.explain_path(svc, checkout, "scripts/lib/new_helper.sh", inventory_on=True)
    assert answer["sent"] is True and answer["tracked"] is False
    assert answer["reason"].endswith("sent from disk though not committed")


@pytest.mark.parametrize("path, reason", [
    ("plugins/x/venv-torch/lib/a.py", "under the virtualenv folder venv-torch/"),
    ("frontend/node_modules/a/index.js", "exclude rule node_modules"),
    ("backend/app.log", "exclude rule *.log"),
    ("frontend/dist/app.js", "exclude rule dist/"),
    ("frontend/src/utils/buildPlanRequest.js", None),
    ("scripts/setup_venv.sh", None),
])
def test_exclusion_reason_names_the_rule(svc, path, reason):
    assert svc.exclusion_reason(path) == reason
    assert svc.should_exclude_file(path) is (reason is not None)


def test_a_synced_tree_holds_the_whole_sync_set(checkout, svc, tmp_path, monkeypatch):
    """Send from the checkout, apply into an empty folder with the client's own apply."""
    monkeypatch.setattr("backend.services.interconnector_file_sync_service.INVENTORY_DEFAULT_ON", True)
    target = tmp_path / "other-box"
    target.mkdir()
    paths = [f["path"] for f in svc.scan_files(include_content=False)]
    files = svc.fetch_files_by_paths(paths)
    monkeypatch.setenv("GUAARDVARK_ROOT", str(target))
    monkeypatch.setattr(
        "backend.services.interconnector_file_sync_service._SENTINEL_DIR", tmp_path / "sentinel"
    )
    monkeypatch.setattr(
        "backend.services.interconnector_file_sync_service._SENTINEL_FILE",
        tmp_path / "sentinel" / ".sync_in_progress",
    )
    ok, result = svc.apply_files_atomic(files, conflict_strategy="remote_wins")
    assert ok, result["summary"]
    arrived = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
    for expected in ("cli/llx/banner_art.py", "newpkg/__init__.py", "docker/entrypoint.sh", "backend/app.py"):
        assert expected in arrived
    for kept_back in ("deploy/server.pem", "data/agent/recipes.json", "loose_note.txt", ".env.example"):
        assert kept_back not in arrived


def test_a_new_script_arrives_executable(checkout, svc, tmp_path, monkeypatch):
    _write(checkout, "scripts/run_me.sh", "#!/bin/sh\n")
    (checkout / "scripts" / "run_me.sh").chmod(0o755)
    _write(checkout, "scripts/plain.sh", "#!/bin/sh\n")
    (checkout / "scripts" / "plain.sh").chmod(0o644)
    manifest = {f["path"]: f for f in svc.scan_files(include_content=False)}
    assert manifest["scripts/run_me.sh"]["executable"] is True
    assert "executable" not in manifest["scripts/plain.sh"]

    files = svc.fetch_files_by_paths(["scripts/run_me.sh", "scripts/plain.sh"])
    target = tmp_path / "other-box"
    (target / "scripts").mkdir(parents=True)
    # Already there without the bit, as an earlier sync left it.
    (target / "scripts" / "run_me.sh").write_text("old\n")
    (target / "scripts" / "run_me.sh").chmod(0o644)
    monkeypatch.setenv("GUAARDVARK_ROOT", str(target))
    for file_data in files:
        svc.apply_file(file_data, conflict_strategy="remote_wins", create_backup=False)
    assert (target / "scripts" / "run_me.sh").stat().st_mode & 0o777 == 0o755
    assert (target / "scripts" / "plain.sh").stat().st_mode & 0o111 == 0
