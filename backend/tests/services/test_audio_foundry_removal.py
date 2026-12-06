"""Remove in Audio Studio → Manage models (#477).

On a temporary tree: a Hugging Face cache, data/models and the plugin's
environments. Which rows count as installed is set per test, so a shared repo
or a shared environment can be set up without real weights.
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services import audio_foundry_models as afm
from backend.services import audio_foundry_removal as rm


def _entry(model_id):
    return afm.get_entry(model_id)


def _write(path: Path, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


REV1, REV2 = "1" * 40, "2" * 40


def _cache_file(repo_dir: Path, revision: str, name: str, blob: str, size: int) -> Path:
    """A snapshot link to a blob, the way the Hugging Face cache stores a file."""
    blob_path = repo_dir / "blobs" / blob
    if not blob_path.exists():
        _write(blob_path, size)
    link = repo_dir / "snapshots" / revision / name
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(os.path.relpath(blob_path, link.parent))
    _write(repo_dir / "refs" / "main").write_text(revision)
    return link


@pytest.fixture
def tree(tmp_path, monkeypatch):
    repo_root = tmp_path / "repo"
    plugin = repo_root / "plugins" / "audio_foundry"
    plugin.mkdir(parents=True)
    hub = tmp_path / "hf" / "hub"
    hub.mkdir(parents=True)
    installed = set()
    monkeypatch.setattr(afm, "REPO_ROOT", repo_root)
    monkeypatch.setattr(afm, "PLUGIN_DIR", plugin)
    monkeypatch.setattr(afm, "_hf_repo_cache_dir",
                        lambda repo: hub / f"models--{repo.replace('/', '--')}")
    monkeypatch.setattr(afm, "_missing_parts_of",
                        lambda e: [] if e["id"] in installed else ["something"])
    monkeypatch.setattr(afm, "plugin_snapshot", lambda: {"running": False})
    afm.reset_download_state()
    return SimpleNamespace(root=repo_root, plugin=plugin, hub=hub, installed=installed)


def _local(tree, model_id: str) -> Path:
    return afm.local_weights_dir(_entry(model_id))


def _fill_local(tree, model_id: str, size: int = 10) -> list:
    local = _local(tree, model_id)
    return [_write(local / name, size) for name in afm.required_hub_files(_entry(model_id))]


# ---- Hugging Face cache rows ------------------------------------------------------

def test_a_cache_row_alone_on_its_repo_takes_the_whole_repo_folder(tree):
    repo_dir = tree.hub / "models--hexgrad--Kokoro-82M"
    _cache_file(repo_dir, REV1, "config.json", "a", 100)
    _cache_file(repo_dir, REV2, "kokoro-v1_0.pth", "b", 300)
    tree.installed.add("kokoro")

    plan, status = rm.removal_plan("kokoro")
    assert status == 200 and plan["removable"]
    assert plan["paths"] == [{"path": str(repo_dir), "bytes": 0}] and plan["bytes"] == 400

    payload, status = rm.remove_model("kokoro")
    assert status == 200 and payload["bytes"] == 400
    assert not repo_dir.exists()


def test_a_shared_repo_loses_only_the_row_s_own_files_while_the_other_row_is_installed(tree):
    # Chatterbox TTS and Chatterbox Multilingual both name ResembleAI/chatterbox.
    repo_dir = tree.hub / "models--ResembleAI--chatterbox"
    own = afm.required_hub_files(_entry("chatterbox"))
    links = [_cache_file(repo_dir, REV1, name, f"blob{i}", 10 + i) for i, name in enumerate(own)]
    other = _cache_file(repo_dir, REV1, "t3_mtl23ls_v2.safetensors", "mtl", 1000)
    # The same bytes under another name: the blob stays while that link does.
    shared_link = _cache_file(repo_dir, REV1, "copy_of_ve.safetensors", "blob0", 10)
    tree.installed.update({"chatterbox", "chatterbox-multilingual"})

    plan, _ = rm.removal_plan("chatterbox")
    blobs_gone = [repo_dir / "blobs" / f"blob{i}" for i in range(1, len(own))]
    assert plan["bytes"] == sum(10 + i for i in range(1, len(own)))
    assert sorted(p["path"] for p in plan["paths"]) == sorted(str(link) for link in links)
    rm.remove_model("chatterbox")

    assert not any(link.is_symlink() for link in links)
    assert not any(b.exists() for b in blobs_gone)
    assert (repo_dir / "blobs" / "blob0").exists() and shared_link.exists()
    assert other.exists() and (repo_dir / "blobs" / "mtl").exists()


def test_a_shared_repo_goes_whole_once_the_other_row_is_not_installed(tree):
    repo_dir = tree.hub / "models--ResembleAI--chatterbox"
    for i, name in enumerate(afm.required_hub_files(_entry("chatterbox"))):
        _cache_file(repo_dir, REV1, name, f"blob{i}", 10)
    tree.installed.add("chatterbox")

    rm.remove_model("chatterbox")
    assert not repo_dir.exists()


def test_a_stored_file_another_repo_links_to_stays(tree):
    # huggingface_hub keeps each Xet download once, in a store all repos link into.
    shared = pytest.importorskip("huggingface_hub.utils._shared_blobs")
    if not hasattr(shared, "publish_blob_to_shared_store"):
        pytest.skip("this huggingface_hub has no shared blob store")
    assert shared._ensure_shared_blobs_dir(tree.hub)
    xet_hash = "a" * 64
    kokoro = tree.hub / "models--hexgrad--Kokoro-82M"
    sao = tree.hub / "models--stabilityai--stable-audio-open-1.0"
    _cache_file(kokoro, REV1, "kokoro-v1_0.pth", "k", 500)
    assert shared.publish_blob_to_shared_store(blob_path=str(kokoro / "blobs" / "k"), xet_hash=xet_hash,
                                               cache_dir=tree.hub, expected_size=500)
    store = shared.shared_blob_path(tree.hub, xet_hash)
    sao_blob = sao / "blobs" / "s"
    sao_blob.parent.mkdir(parents=True)
    assert shared.try_link_from_shared_store(blob_path=str(sao_blob), xet_hash=xet_hash,
                                             cache_dir=tree.hub, expected_size=500)
    # Its own revision: delete_revisions finds revisions by hash across all repos.
    link = sao / "snapshots" / REV2 / "model.bin"
    link.parent.mkdir(parents=True)
    link.symlink_to(os.path.relpath(sao_blob, link.parent))
    _write(sao / "refs" / "main").write_text(REV2)
    tree.installed.update({"kokoro", "stable-audio-open"})

    # Kokoro's bytes are still linked from Stable Audio Open's folder: nothing is freed.
    assert rm.removal_plan("kokoro")[0]["bytes"] == 0
    rm.remove_model("kokoro")
    assert not kokoro.exists() and store.exists() and link.read_bytes() == b"x" * 500

    # The last link goes: the stored file goes with it.
    assert rm.removal_plan("stable-audio-open")[0]["bytes"] == 500
    rm.remove_model("stable-audio-open")
    assert not sao.exists() and not store.exists()


# ---- data/models rows and their environments ------------------------------------

def _environment(tree, name: str) -> Path:
    venv = tree.plugin / name
    _write(venv / "bin" / "python", 50)
    _write(venv / "lib" / "torch.so", 950)
    return venv


def test_a_model_another_installed_row_requires_is_refused(tree):
    _fill_local(tree, "ace-step-1.5")
    _fill_local(tree, "ace-step-1.5-xl")
    tree.installed.update({"ace-step-1.5", "ace-step-1.5-xl"})

    plan, status = rm.removal_plan("ace-step-1.5")
    assert status == 409 and not plan["removable"]
    assert plan["error"] == "ACE-Step 1.5 XL uses ACE-Step 1.5. Remove that first."
    _, status = rm.remove_model("ace-step-1.5")
    assert status == 409
    assert all(p.exists() for p in [_local(tree, "ace-step-1.5") / f
                                    for f in afm.required_hub_files(_entry("ace-step-1.5"))])


def test_a_shared_environment_is_not_offered_and_stays(tree):
    base = _fill_local(tree, "ace-step-1.5")
    xl = _fill_local(tree, "ace-step-1.5-xl", size=7)
    venv = _environment(tree, "venv-music15")
    tree.installed.update({"ace-step-1.5", "ace-step-1.5-xl"})

    plan, status = rm.removal_plan("ace-step-1.5-xl", include_environment=True)
    assert status == 200
    assert plan["environment"] == {"path": "plugins/audio_foundry/venv-music15", "bytes": 1000,
                                   "offered": False, "shared_with": ["ACE-Step 1.5"], "included": False}
    assert plan["bytes"] == 7 * len(xl)

    payload, status = rm.remove_model("ace-step-1.5-xl", include_environment=True)
    assert status == 200
    assert not any(p.exists() for p in xl)
    assert all(p.exists() for p in base) and venv.exists()
    # XL's own subfolder is gone, the folder 1.5 reads is not.
    assert not (_local(tree, "ace-step-1.5") / "acestep-v15-xl-turbo").exists()


def test_the_environment_goes_only_when_asked_and_no_other_row_uses_it(tree):
    files = _fill_local(tree, "stable-audio-3-medium")
    venv = _environment(tree, "venv-sa3")
    record = _write(_local(tree, "stable-audio-3-medium") / ".cache" / "huggingface" / "download"
                    / "model.safetensors.metadata")
    tree.installed.add("stable-audio-3-medium")

    plan, _ = rm.removal_plan("stable-audio-3-medium")
    assert plan["environment"]["offered"] and not plan["environment"]["included"]
    assert plan["bytes"] == 10 * len(files)

    plan, _ = rm.removal_plan("stable-audio-3-medium", include_environment=True)
    assert plan["environment"]["included"] and plan["bytes"] == 10 * len(files) + 1000

    payload, status = rm.remove_model("stable-audio-3-medium", include_environment=True)
    assert status == 200 and payload["paths"] == plan["paths"] and payload["bytes"] == plan["bytes"]
    assert not venv.exists() and not record.exists()
    # Nothing left: the model's folder under data/models is gone too.
    assert not (tree.root / "data" / "models" / "stable-audio-3-medium").exists()
    # The row needs everything again, so Install fetches it all.
    assert afm.missing_hub_files(_entry("stable-audio-3-medium")) == afm.required_hub_files(
        _entry("stable-audio-3-medium"))


def test_without_the_environment_choice_the_environment_stays(tree):
    _fill_local(tree, "stable-audio-3-medium")
    venv = _environment(tree, "venv-sa3")
    tree.installed.add("stable-audio-3-medium")
    rm.remove_model("stable-audio-3-medium")
    assert venv.exists()


def test_the_dialog_lists_what_the_deletion_deletes(tree):
    _fill_local(tree, "chatterbox-multilingual", size=3)
    tree.installed.add("chatterbox-multilingual")
    plan, _ = rm.removal_plan("chatterbox-multilingual")
    listed = {p["path"] for p in plan["paths"]}
    before = {p.relative_to(tree.root).as_posix() for p in tree.root.rglob("*") if p.is_file()}
    rm.remove_model("chatterbox-multilingual")
    after = {p.relative_to(tree.root).as_posix() for p in tree.root.rglob("*") if p.is_file()}
    assert before - after == listed


# ---- refusals ------------------------------------------------------------------

@pytest.mark.parametrize("model_id,words", [
    (afm.MINIMAX_MUSIC3_ID, "video page's model manager"),
    ("kokoro-japanese", "language pack"),
])
def test_rows_remove_does_not_cover_are_refused(tree, model_id, words):
    if afm.get_entry(model_id) is None:
        pytest.skip(f"no {model_id} row in this catalog")
    plan, status = rm.removal_plan(model_id)
    assert status == 409 and words in plan["error"]


def test_nothing_on_disk_is_refused(tree):
    plan, status = rm.removal_plan("stable-audio-open")
    assert status == 409 and plan["error"] == "Nothing of Stable Audio Open 1.0 is on this machine to remove."


def test_an_unknown_model_is_404(tree):
    assert rm.removal_plan("nope")[1] == 404 and rm.remove_model("nope")[1] == 404


# ---- busy ----------------------------------------------------------------------

class _Plugin:
    def __init__(self, jobs=None, lanes=None, inline=0, fail=False):
        self.jobs, self.lanes, self.inline, self.fail = jobs or [], lanes or {}, inline, fail

    def get(self, url, timeout):
        if self.fail:
            raise ConnectionError("connection refused")
        body = ({"jobs": self.jobs, "inline_active": self.inline} if url.endswith("/jobs")
                else {"backends": self.lanes})
        return SimpleNamespace(json=lambda: body)


@pytest.fixture
def sa3_on_disk(tree, monkeypatch):
    files = _fill_local(tree, "stable-audio-3-medium")
    tree.installed.add("stable-audio-3-medium")
    monkeypatch.setattr(afm, "plugin_snapshot", lambda: {"running": True})

    def plugin(**kw):
        import requests
        monkeypatch.setattr(requests, "get", _Plugin(**kw).get)
    return SimpleNamespace(files=files, plugin=plugin)


@pytest.mark.parametrize("kw,words", [
    ({"jobs": [{"status": "running", "intent": "fx", "params": {"model": "stable-audio-3-medium"}}]},
     "has a job queued or running"),
    ({"jobs": [{"status": "queued", "intent": "fx", "params": {}}]}, "has a job queued or running"),
    ({"inline": 1}, "generating right now"),
    ({"lanes": {"fx": {"loaded": True, "loaded_models": ["stable-audio-3-medium"]}}}, "is loaded"),
    ({"lanes": {"fx": {"loaded": True}}}, "is loaded"),
    ({"fail": True}, "Could not ask the Audio Foundry"),
], ids=["job-on-it", "job-on-the-default", "inline", "loaded", "loaded-older-service", "unreachable"])
def test_a_busy_model_is_refused_on_the_server(sa3_on_disk, kw, words):
    sa3_on_disk.plugin(**kw)
    plan, status = rm.removal_plan("stable-audio-3-medium")
    assert status == 200 and words in plan["busy"]
    payload, status = rm.remove_model("stable-audio-3-medium")
    assert status == 409 and words in payload["error"]
    assert all(p.exists() for p in sa3_on_disk.files)


def test_another_model_s_job_or_load_does_not_block(sa3_on_disk):
    sa3_on_disk.plugin(
        jobs=[{"status": "running", "intent": "fx", "params": {"model": "stable-audio-open"}},
              {"status": "done", "intent": "fx", "params": {"model": "stable-audio-3-medium"}}],
        lanes={"fx": {"loaded": True, "loaded_models": ["stable-audio-open"]}})
    assert rm.removal_plan("stable-audio-3-medium")[0]["busy"] is None
    assert rm.remove_model("stable-audio-3-medium")[1] == 200


def test_a_running_install_blocks_remove(sa3_on_disk, monkeypatch):
    monkeypatch.setattr(afm, "download_status",
                        lambda: {"is_downloading": True, "current_id": "ace-step"})
    payload, status = rm.remove_model("stable-audio-3-medium")
    assert status == 409 and "An install is running (ace-step)" in payload["error"]


# ---- the routes ----------------------------------------------------------------

def test_the_routes_plan_and_delete(tree):
    from flask import Flask
    from backend.api.audio_foundry_api import audio_foundry_bp

    _fill_local(tree, "stable-audio-3-medium")
    venv = _environment(tree, "venv-sa3")
    tree.installed.add("stable-audio-3-medium")
    app = Flask(__name__)
    app.register_blueprint(audio_foundry_bp)
    client = app.test_client()

    plan = client.get("/api/audio-foundry/models/stable-audio-3-medium/removal?environment=1").get_json()
    assert plan["success"] and plan["environment"]["included"] and plan["busy"] is None
    resp = client.delete("/api/audio-foundry/models/stable-audio-3-medium?environment=1")
    assert resp.status_code == 200 and resp.get_json()["bytes"] == plan["bytes"]
    assert not venv.exists()
