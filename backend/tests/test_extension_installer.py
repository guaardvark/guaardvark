"""The extension installer: clone or reuse, setup, link, restart record.

Runs against a throwaway git repository on disk, offline; the real catalog
entry (Mr. McBeak on GitHub) is never touched.
"""
import json
import subprocess
from pathlib import Path

import pytest

from backend.services import extension_installer as installer
from backend.utils import update_state


def _git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


@pytest.fixture
def fake_repo(tmp_path):
    """A repository shaped like mr-mcbeak: a guaardvark/ extension folder and a setup.sh."""
    repo = tmp_path / "upstream"
    (repo / "guaardvark" / "frontend").mkdir(parents=True)
    (repo / "guaardvark" / "extension.json").write_text(json.dumps({"name": "Fake", "version": "0.1.0"}))
    (repo / "guaardvark" / "frontend" / "index.jsx").write_text("export default {};\n")
    (repo / "setup.sh").write_text('#!/bin/bash\necho "setting up"\necho "$FAKE_ENV" > setup-ran\n')
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "init")
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                         capture_output=True, text=True, check=True).stdout.strip()
    return repo, sha


@pytest.fixture
def env(tmp_path, fake_repo, monkeypatch):
    repo, sha = fake_repo
    root = tmp_path / "guaardvark"
    (root / "extensions").mkdir(parents=True)
    entry = installer.CatalogEntry(
        id="fake", name="Fake", description="", repo=str(repo), ref=sha,
        subdir="guaardvark", checkout_dir=tmp_path / "home" / "fake-checkout",
        setup=("bash", "setup.sh"), setup_env={"FAKE_ENV": "from-catalog"},
        libraries=(("definitely-not-a-real-lib-xyz", "libfake0"),), hosts=("github.com",),
    )
    monkeypatch.setattr(installer, "CATALOG", {"fake": entry})
    monkeypatch.setattr(installer, "_jobs", {})
    monkeypatch.setattr(installer, "_loaded_ids", lambda: set())
    rebuilds = []
    monkeypatch.setattr(update_state.frontend_serve, "request_rebuild", lambda r: rebuilds.append(r))
    return root, entry, rebuilds


def _install(root):
    return installer.start_install("fake", root, check_network=False, run_inline=True)


def test_fresh_install_clones_sets_up_links_and_asks_for_restart(env):
    root, entry, rebuilds = env
    _install(root)
    st = installer.status("fake", root, loaded=set())

    assert st["state"] == "needs_restart", st
    assert (entry.checkout_dir / "setup-ran").read_text().strip() == "from-catalog"
    head = subprocess.run(["git", "-C", str(entry.checkout_dir), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    assert head == entry.ref
    link = root / "extensions" / "fake"
    assert link.is_symlink() and link.resolve() == (entry.checkout_dir / "guaardvark").resolve()

    restart = update_state.restart_state(root, startup_version=None, boot_time=0)
    assert restart["restart_required"] is True
    assert restart["update"]["frontend_changed"] is True
    assert rebuilds == [root]


def test_setup_runs_without_inherited_offline_flags(env, monkeypatch):
    root, entry, _ = env
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    (entry_repo := Path(entry.repo)).joinpath("setup.sh").write_text(
        '#!/bin/bash\necho "${HF_HUB_OFFLINE:-unset} ${TRANSFORMERS_OFFLINE:-unset} '
        '${PIP_NO_INDEX:-unset} $FAKE_ENV" > setup-ran\n')
    _git(entry_repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "env")
    sha = subprocess.run(["git", "-C", str(entry_repo), "rev-parse", "HEAD"],
                         capture_output=True, text=True, check=True).stdout.strip()
    monkeypatch.setitem(installer.CATALOG, "fake", installer.CatalogEntry(
        **{**entry.__dict__, "ref": sha}))
    _install(root)

    ran = (entry.checkout_dir / "setup-ran").read_text().split()
    assert ran == ["unset", "unset", "unset", "from-catalog"]


def test_missing_library_is_a_warning_naming_the_package(env):
    root, _, _ = env
    _install(root)
    st = installer.status("fake", root, loaded=set())
    assert st["state"] == "needs_restart"
    assert any("libfake0" in w for w in st["warnings"])
    assert st["missing_packages"] == ["libfake0"]


def test_loaded_extension_reports_installed(env):
    root, _, _ = env
    _install(root)
    assert installer.status("fake", root, loaded={"fake"})["state"] == "installed"


def test_existing_checkout_of_same_repo_is_reused_not_moved(env, fake_repo):
    root, entry, _ = env
    repo, sha = fake_repo
    subprocess.run(["git", "clone", "-q", str(repo), str(entry.checkout_dir)], check=True)
    # A developer's working copy on a branch with a newer commit.
    _git(entry.checkout_dir, "checkout", "-q", "-b", "work")
    (entry.checkout_dir / "local.txt").write_text("mine")
    _git(entry.checkout_dir, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(entry.checkout_dir, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "local")

    _install(root)
    branch = subprocess.run(["git", "-C", str(entry.checkout_dir), "branch", "--show-current"],
                            capture_output=True, text=True).stdout.strip()
    assert branch == "work"
    assert installer.status("fake", root, loaded=set())["state"] == "needs_restart"


def test_checkout_of_another_repository_is_refused_before_changes(env, tmp_path):
    root, entry, _ = env
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q")
    subprocess.run(["git", "clone", "-q", str(other), str(entry.checkout_dir)], check=True, capture_output=True)
    with pytest.raises(installer.InstallRefused) as e:
        _install(root)
    assert e.value.code == "checkout_other_repo"
    assert not (root / "extensions" / "fake").exists()


def test_plain_folder_at_checkout_path_is_refused(env):
    root, entry, _ = env
    entry.checkout_dir.mkdir(parents=True)
    with pytest.raises(installer.InstallRefused) as e:
        _install(root)
    assert e.value.code == "checkout_taken"


def test_something_else_at_the_link_path_is_refused(env):
    root, _, _ = env
    (root / "extensions" / "fake").mkdir()
    with pytest.raises(installer.InstallRefused) as e:
        _install(root)
    assert e.value.code == "link_taken"


def test_failing_setup_reports_failed_and_does_not_link(env):
    root, entry, _ = env
    failing = installer.CatalogEntry(**{**entry.__dict__, "setup": ("bash", "-c", "echo boom; exit 3")})
    installer.CATALOG["fake"] = failing
    _install(root)
    st = installer.status("fake", root, loaded=set())
    assert st["state"] == "failed" and st["error_code"] == "setup_failed"
    assert not (root / "extensions" / "fake").exists()
    assert "boom" in (root / "logs" / installer.LOG_NAME).read_text()


def test_reinstall_over_own_link_is_fine(env):
    root, _, _ = env
    _install(root)
    _install(root)
    assert installer.status("fake", root, loaded=set())["state"] == "needs_restart"


def test_network_off_refuses_before_anything(env, monkeypatch):
    from backend.utils import network_access as na
    root, entry, _ = env
    monkeypatch.setattr(na, "get_mode", lambda: "off")
    with pytest.raises(na.NetworkAccessBlocked):
        installer.start_install("fake", root, run_inline=True)
    assert not entry.checkout_dir.exists()


def test_classifier_treats_extension_paths_as_backend_and_frontend():
    c = update_state.classify_changed_paths(["extensions/x/extension.json"])
    assert c["backend_changed"] and not c["frontend_changed"]
    c = update_state.classify_changed_paths(["extensions/x/frontend/index.jsx"])
    assert c["frontend_changed"]
    c = update_state.classify_changed_paths(["extensions/x/tests/test_a.py"])
    assert not (c["backend_changed"] or c["frontend_changed"])


def test_real_catalog_pins_a_full_commit_and_declared_hosts():
    entry = installer._catalog()["mcbeak"]
    assert len(entry.ref) == 40 and all(ch in "0123456789abcdef" for ch in entry.ref)
    assert entry.repo.startswith("https://github.com/")
    assert entry.setup_env.get("MCBEAK_GUAARDVARK_LINK") == "0"


@pytest.fixture
def client(env, monkeypatch):
    from flask import Flask
    from backend.api import extensions_api
    from backend.utils import network_access as na
    root, _, _ = env
    monkeypatch.setattr(installer, "REPO_ROOT", root)
    # Routes call with the default root; point it at the throwaway install.
    monkeypatch.setattr(installer, "start_install", lambda ext_id: _start(ext_id, root))
    app = Flask(__name__)
    app.register_blueprint(extensions_api.extensions_bp)
    app.register_error_handler(na.NetworkAccessBlocked, na.error_response)
    return app.test_client()


_real_start = installer.start_install


def _start(ext_id, root):
    return _real_start(ext_id, root, check_network=True, run_inline=True)


def test_api_catalog_and_unknown_id(client):
    r = client.get("/api/extensions/catalog")
    assert r.status_code == 200
    assert [e["id"] for e in r.get_json()["data"]["extensions"]] == ["fake"]
    assert client.get("/api/extensions/nope/status").status_code == 404
    assert client.post("/api/extensions/nope/install").status_code == 404


def test_api_install_refused_by_network_access(client, monkeypatch):
    from backend.utils import network_access as na
    monkeypatch.setattr(na, "get_mode", lambda: "off")
    r = client.post("/api/extensions/fake/install")
    assert r.status_code == 409
    body = r.get_json()
    assert body["code"] == "network_access_off" and body["needed"] == "internet"


def test_api_install_runs_when_internet_allowed(client, monkeypatch):
    from backend.utils import network_access as na
    monkeypatch.setattr(na, "get_mode", lambda: "internet")
    r = client.post("/api/extensions/fake/install")
    assert r.status_code == 202, r.get_json()
    assert client.get("/api/extensions/fake/status").get_json()["data"]["state"] == "needs_restart"


def test_api_refusal_carries_code(client, env, monkeypatch):
    from backend.utils import network_access as na
    root, _, _ = env
    (root / "extensions" / "fake").mkdir()
    monkeypatch.setattr(na, "get_mode", lambda: "internet")
    r = client.post("/api/extensions/fake/install")
    assert r.status_code == 409
    assert "link_taken" in json.dumps(r.get_json())
