"""Settings > Model libraries: what the list counts and what Remove deletes.

The rows are made here; the files are real ones in a temporary folder, and
Remove really deletes them.
"""
import os

import pytest
from flask import Flask

from backend.services import model_library as ml

MB = 1_000_000


def _file(path, size=2 * MB):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)
    return path


def _row(model_id, paths, *, kind="video", own=None, installed=True, entries=(), **kw):
    return ml._row(kind, model_id, model_id.upper(), installed=installed, download_gb=1, tracker=kw.pop("tracker", "video"),
                   install_body={"model_id": model_id}, source=kw.pop("source", {}), paths=paths, own=own,
                   entries=entries, **kw)


@pytest.fixture
def show(monkeypatch, tmp_path):
    """show(rows, companions={id: [paths]}): the rows the studios report."""
    monkeypatch.setattr(ml, "_render_job", lambda: None)
    monkeypatch.setattr(ml, "_disks", lambda folders: [])
    monkeypatch.setattr("backend.services.local_weights.hf_repo_cache_dir",
                        lambda repo: tmp_path / "hub" / f"models--{repo.replace('/', '--')}")

    def _show(rows, companions=None):
        companions = companions or {}
        registry = ml._registry()
        monkeypatch.setattr(ml, "_collect", lambda: ([dict(r) for r in rows], {}))
        monkeypatch.setattr(registry, "download_plan", lambda model_id: [model_id, *companions])
        monkeypatch.setattr(ml, "_entry_paths", lambda entry_id: companions.get(entry_id, []))
    return _show


def _listed(library):
    return {m["id"]: m for m in library["models"]}


# ---- the list ------------------------------------------------------------------

def test_a_shared_file_counts_once_in_the_total_and_names_who_shares_it(show, tmp_path):
    a, b, vae = _file(tmp_path / "a"), _file(tmp_path / "b"), _file(tmp_path / "vae", 5 * MB)
    linked = tmp_path / "hub_name"
    os.link(vae, linked)
    show([_row("a", [a, vae], own=[a]), _row("b", [b, linked], own=[b])])

    library = ml.library()
    rows = _listed(library)

    assert library["installed_bytes"] == 9 * MB
    assert rows["a"]["size_bytes"] == 7 * MB
    assert rows["a"]["shared_bytes"] == 5 * MB
    assert rows["a"]["shared_with"] == ["B"]


def test_a_model_with_only_its_shared_parts_on_disk_is_available_not_partial(show, tmp_path):
    vae, own = _file(tmp_path / "vae"), tmp_path / "own"
    show([_row("a", [own, vae], own=[own], installed=False)])
    row = ml.library()["models"][0]
    assert (row["state"], row["size_bytes"], row["removable"]) == ("available", 0, False)

    _file(own)
    row = ml.library()["models"][0]
    assert (row["state"], row["size_bytes"], row["removable"]) == ("partial", 2 * MB, True)


def test_an_encoder_has_a_row_only_while_no_installed_model_reads_it(show, tmp_path):
    a, encoder = _file(tmp_path / "a"), _file(tmp_path / "encoder")
    helper = _row("encoder", [encoder], kind="helper")
    show([_row("a", [a, encoder], own=[a]), helper])
    assert list(_listed(ml.library())) == ["a"]

    show([_row("a", [a, encoder], own=[a], installed=False), helper])
    assert list(_listed(ml.library())) == ["a", "encoder"]


def test_one_studio_that_fails_does_not_empty_the_list(monkeypatch):
    def broken():
        raise RuntimeError("Ollama is not running")

    for name in ("_image_rows", "_audio_rows", "_voice_rows", "_upscaling_rows", "_training_rows"):
        monkeypatch.setattr(ml, name, lambda: [])
    monkeypatch.setattr(ml, "_video_rows", lambda listed: ["video row"])
    monkeypatch.setattr(ml, "_ollama_rows", broken)
    assert ml._collect() == (["video row"], {"chat": "Ollama is not running"})


def test_every_registry_model_is_in_the_list(monkeypatch):
    """A new registry entry shows up: as a row, or as a part of one."""
    app = Flask(__name__)
    with app.app_context():
        rows = ml._video_rows(set())
    listed = {r["id"] for r in rows}
    assert listed >= {i for i, e in ml._registry().VIDEO_MODEL_REGISTRY.items() if not e.get("user")} - {
        eid for r in rows for eid in r["_entries"]}


# ---- remove --------------------------------------------------------------------

def test_remove_deletes_its_own_files_and_keeps_the_shared_one(show, tmp_path):
    a, b, vae = _file(tmp_path / "a"), _file(tmp_path / "b"), _file(tmp_path / "vae")
    show([_row("a", [a, vae], own=[a]), _row("b", [b, vae], own=[b])])

    plan = ml.removal_plan("video", "a")
    assert (plan["bytes"], plan["kept_for"], plan["busy"]) == (2 * MB, ["B"], None)
    assert a.exists()

    ml.remove("video", "a")
    assert not a.exists() and b.exists() and vae.exists()


def test_the_last_model_takes_the_shared_file_with_it(show, tmp_path):
    a, b, vae = _file(tmp_path / "a"), tmp_path / "b", _file(tmp_path / "vae")
    show([_row("a", [a, vae], own=[a]), _row("b", [b, vae], own=[b], installed=False)])
    assert ml.remove("video", "a")["bytes"] == 4 * MB
    assert not a.exists() and not vae.exists()


def test_a_model_another_one_needs_is_refused_with_its_name(show, tmp_path):
    base, lora = _file(tmp_path / "base"), _file(tmp_path / "lora")
    show([_row("base", [base]), _row("edit", [lora, base], own=[lora], entries=["edit", "base"])])

    with pytest.raises(ml.RemovalRefused, match="EDIT uses BASE") as refused:
        ml.remove("video", "base")
    assert refused.value.status == 409
    assert base.exists()

    plan = ml.remove("video", "edit")
    assert (plan["stays"], plan["kept_for"]) == (["BASE"], [])
    assert base.exists() and not lora.exists()


def test_two_names_for_the_same_file_go_together(show, tmp_path):
    weights = _file(tmp_path / "weights")
    show([_row("clips", [weights]), _row("stills", [weights], kind="image")])
    assert ml.remove("video", "clips")["also"] == ["STILLS"]
    assert not weights.exists()


def test_an_optional_companion_goes_with_the_last_model_that_wants_it(show, tmp_path):
    a, b, rife = _file(tmp_path / "a"), _file(tmp_path / "b"), _file(tmp_path / "rife")
    helper = _row("rife", [rife], kind="helper")
    rows = [_row("a", [a], entries=["a"]), _row("b", [b], entries=["b"]), helper]
    show(rows, {"rife": [rife]})
    plan = ml.remove("video", "a")
    assert plan["kept_for"] == []
    assert rife.exists() and not a.exists()

    show([_row("b", [b], entries=["b"]), helper], {"rife": [rife]})
    ml.remove("video", "b")
    assert not rife.exists() and not b.exists()


def test_a_file_with_another_name_elsewhere_frees_nothing(show, tmp_path):
    a = _file(tmp_path / "a")
    os.link(a, tmp_path / "elsewhere")
    show([_row("a", [a])])
    assert ml.remove("video", "a")["bytes"] == 0
    assert (tmp_path / "elsewhere").exists()


def test_a_linked_file_loses_the_link_not_the_file_it_points_to(show, tmp_path):
    real, link = _file(tmp_path / "elsewhere" / "real"), tmp_path / "models" / "a"
    link.parent.mkdir()
    link.symlink_to(real)
    show([_row("a", [link])])
    ml.remove("video", "a")
    assert not link.is_symlink() and real.exists()


def _hub_repo(root, name, blobs):
    repo = root / "hub" / f"models--org--{name}"
    snapshot = repo / "snapshots" / "abc123"
    snapshot.mkdir(parents=True)
    (repo / "refs").mkdir()
    (repo / "refs" / "main").write_text("abc123")
    for i, filename in enumerate(blobs):
        blob = _file(repo / "blobs" / f"{i:064x}")
        (snapshot / filename).symlink_to(os.path.relpath(blob, snapshot))
    return repo


def test_a_cached_hugging_face_repo_goes_whole_and_its_mirror_stays(show, tmp_path):
    # Both have commit abc123, as a mirror of a repo does.
    repo, other = _hub_repo(tmp_path, "a", ["model.safetensors"]), _hub_repo(tmp_path, "b", ["model.safetensors"])
    show([_row("a", [repo], kind="voice"), _row("b", [other], kind="voice")])
    assert ml.remove("voice", "a")["bytes"] >= 2 * MB
    assert not repo.exists() and (other / "snapshots" / "abc123" / "model.safetensors").exists()


def test_a_cached_repo_that_could_not_be_deleted_is_reported(show, monkeypatch, tmp_path):
    repo = _hub_repo(tmp_path, "a", ["model.safetensors"])
    show([_row("a", [repo], kind="voice")])
    monkeypatch.setattr("huggingface_hub.utils._cache_manager._try_delete_path", lambda path, path_type: None)
    with pytest.raises(ml.RemovalRefused, match="could not be deleted"):
        ml.remove("voice", "a")


def test_a_cached_repo_another_model_reads_from_stays(show, tmp_path):
    repo, own = _hub_repo(tmp_path, "a", ["tokenizer.json", "model.safetensors"]), _file(tmp_path / "own")
    tokenizer, weights = (repo / "snapshots" / "abc123" / n for n in ("tokenizer.json", "model.safetensors"))
    show([_row("a", [own, weights], own=[own], kind="voice"), _row("b", [tokenizer], kind="voice")])
    plan = ml.remove("voice", "a")
    assert not own.exists()
    assert tokenizer.exists() and weights.exists()
    assert plan["bytes"] == 2 * MB


@pytest.mark.parametrize("kind", ["video", "image", "lora"])
def test_nothing_is_removed_while_a_render_runs_or_waits(show, monkeypatch, tmp_path, kind):
    a = _file(tmp_path / "a")
    show([_row("a", [a], kind=kind)])
    monkeypatch.setattr(ml, "_render_job", lambda: "Harbor at night")
    assert "Harbor at night" in ml.removal_plan(kind, "a")["busy"]
    with pytest.raises(ml.RemovalRefused, match="Harbor at night"):
        ml.remove(kind, "a")
    assert a.exists()


def test_nothing_is_removed_while_a_model_downloads(show, monkeypatch, tmp_path):
    from backend.api import batch_video_generation_api as video_api
    a = _file(tmp_path / "a")
    show([_row("a", [a])])
    monkeypatch.setitem(video_api._video_model_download_status, "is_downloading", True)
    with pytest.raises(ml.RemovalRefused, match="downloading"):
        ml.remove("video", "a")
    assert a.exists()


def test_a_file_that_cannot_be_deleted_is_reported(show, monkeypatch, tmp_path):
    a = _file(tmp_path / "locked" / "a")
    show([_row("a", [a])])
    a.parent.chmod(0o500)
    try:
        if os.access(a.parent, os.W_OK):
            pytest.skip("running as root")
        with pytest.raises(ml.RemovalRefused, match="could not be deleted") as refused:
            ml.remove("video", "a")
    finally:
        a.parent.chmod(0o700)
    assert refused.value.status == 500


def test_an_added_model_leaves_the_catalog_too(show, monkeypatch, tmp_path):
    a, forgotten = _file(tmp_path / "a"), []
    show([_row("user-a", [a], source={"user": True})])
    monkeypatch.setattr("backend.services.user_video_models.remove_user_model",
                        lambda model_id, delete_files: forgotten.append(model_id))
    ml.remove("video", "user-a")
    assert forgotten == ["user-a"] and not a.exists()


def test_a_chat_model_is_removed_by_ollama_and_the_active_one_is_refused(show, monkeypatch):
    from backend.services import ollama_model_catalog as omc
    row = _row("gemma:2b", [], kind="chat", tracker="ollama")
    row["_bytes"] = 3 * MB
    show([row])
    removed = []
    monkeypatch.setattr(omc, "delete_model", removed.append)
    assert ml.remove("chat", "gemma:2b")["bytes"] == 3 * MB
    assert removed == ["gemma:2b"]

    def in_use(name):
        raise omc.ModelInUseError("chat")
    monkeypatch.setattr(omc, "delete_model", in_use)
    with pytest.raises(ml.RemovalRefused, match="active chat model"):
        ml.remove("chat", "gemma:2b")


def test_unknown_missing_and_package_rows_are_refused(show, tmp_path):
    show([_row("gone", [tmp_path / "gone"], installed=False),
          _row("pack", [], kind="voice", removable=False)])
    for kind, model_id, status in (("video", "nope", 404), ("voice", "gone", 404), ("video", "gone", 409),
                                   ("voice", "pack", 409)):
        with pytest.raises(ml.RemovalRefused) as refused:
            ml.remove(kind, model_id)
        assert refused.value.status == status


# ---- the routes ----------------------------------------------------------------

@pytest.fixture
def client():
    from backend.api.settings_api import settings_bp
    app = Flask(__name__)
    app.register_blueprint(settings_bp)
    return app.test_client()


def test_the_routes_plan_with_get_and_delete_with_delete(client, show, tmp_path):
    a = _file(tmp_path / "a")
    show([_row("org/a", [a])])
    url = "/api/settings/model-library"
    assert client.get(url).get_json()["data"]["installed_count"] == 1
    assert client.get(f"{url}/video/org/a").get_json()["data"]["bytes"] == 2 * MB
    assert a.exists()
    assert client.delete(f"{url}/video/org/a").status_code == 200
    assert not a.exists()
    assert client.delete(f"{url}/video/nope").status_code == 404


def test_removing_a_model_is_a_protected_change():
    from backend.utils.auth_guard import MUTATION_PROTECTED_PREFIXES
    assert "/api/settings/model-library/video/a".startswith(MUTATION_PROTECTED_PREFIXES)
