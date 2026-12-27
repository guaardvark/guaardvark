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
    monkeypatch.setattr("backend.api.upscaling_api._proxy_get", lambda path, timeout=0: ({}, 503))
    monkeypatch.setattr("backend.services.local_weights.hf_repo_cache_dir",
                        lambda repo: tmp_path / "hub" / f"models--{repo.replace('/', '--')}")

    def _show(rows, companions=None, problems=None):
        companions = companions or {}
        registry = ml._registry()
        monkeypatch.setattr(ml, "_collect", lambda: ([dict(r) for r in rows], problems or {}))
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

    for name in ("_image_rows", "_audio_rows", "_voice_rows", "_upscaling_rows", "_training_rows",
                 "_settings_rows"):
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
                        lambda model_id: forgotten.append(model_id))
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


def test_nothing_is_removed_when_a_model_list_could_not_be_read(show, tmp_path):
    a, shared = _file(tmp_path / "a"), _file(tmp_path / "shared")
    rows = [_row("a", [a, shared], own=[a])]
    show(rows, problems={"image": "the image generator is not initialized"})
    with pytest.raises(ml.RemovalRefused, match="image generator is not initialized") as refused:
        ml.remove("video", "a")
    assert refused.value.status == 503 and a.exists() and shared.exists()

    # Ollama shares no file with the rest, and is stopped on many computers.
    show(rows, problems={"chat": "Ollama is not running"})
    ml.remove("video", "a")
    assert not a.exists()


def test_an_added_model_gives_up_its_place_but_not_a_file_another_reads(show, monkeypatch, tmp_path):
    shared, forgotten = _file(tmp_path / "t5"), []
    monkeypatch.setattr("backend.services.user_video_models.remove_user_model", forgotten.append)
    show([_row("user-t5", [shared], kind="helper", source={"user": True}), _row("flux", [shared], own=[])])
    plan = ml.remove("helper", "user-t5")
    assert (plan["paths"], plan["bytes"], plan["kept_for"]) == ([], 0, ["FLUX"])
    assert forgotten == ["user-t5"] and shared.exists()

    # The same weights under a shipped name: only the added name goes.
    show([_row("user-lora", [shared], kind="lora", source={"user": True}), _row("shipped", [shared], kind="lora")])
    assert ml.remove("lora", "user-lora")["also"] == []
    assert shared.exists()


def test_an_added_model_that_was_never_installed_can_leave_the_list(show, monkeypatch, tmp_path):
    forgotten, encoder = [], _file(tmp_path / "encoder")
    monkeypatch.setattr("backend.services.user_video_models.remove_user_model", forgotten.append)
    show([_row("user-a", [tmp_path / "a", encoder], own=[tmp_path / "a"], installed=False, source={"user": True})])
    assert ml.library()["models"][0]["removable"] is True
    assert ml.remove("video", "user-a")["paths"] == []
    assert forgotten == ["user-a"] and encoder.exists()


def test_a_training_set_shares_its_render_models_without_locking_them():
    """MOSS-Image trains on the files it renders with: each named the other as
    its reader, so neither could be removed."""
    row = next(r for r in ml._cast_training_rows() if r["cast_base"] == "moss-image")
    own, renders = set(row["_own"]), set(ml._entry_paths("moss-image")) | set(ml._entry_paths("moss-image-vae"))
    assert own <= set(row["_paths"])
    assert renders <= set(row["_paths"]) and not renders & own


def test_no_two_models_can_only_be_removed_after_each_other(monkeypatch):
    """With every model installed, each one is removable in some order."""
    with Flask(__name__).app_context():
        rows = ml._video_rows(set()) + ml._cast_training_rows()
    ids = {}
    monkeypatch.setattr(ml, "_file_ids", lambda paths: {
        (1, ids.setdefault(os.path.abspath(p), len(ids))): 2 * MB for p in paths})
    left = [{**row, "installed": True} for row in rows if row["kind"] != "helper"]
    while left:
        removable = [row for row in left if not _is_refused(row, [o for o in left if o is not row])]
        assert removable, [row["id"] for row in left]
        left = [row for row in left if row not in removable]


def _is_refused(row, others):
    try:
        ml._delete_targets(row, others)
    except ml.RemovalRefused:
        return True
    return False


def test_a_model_this_comfyui_is_too_old_for_still_shows_and_keeps_its_files(monkeypatch, tmp_path):
    from backend.api import batch_video_generation_api as video_api
    weights = _file(tmp_path / "weights")
    monkeypatch.setattr(ml, "_entry_paths", lambda eid: [weights] if eid == "pan2-int8" else [])
    monkeypatch.setattr(video_api, "video_models_payload", lambda: {"models": []})
    rows = ml._video_rows(set())
    assert [(r["id"], r["kind"], r["_own"]) for r in rows] == [("pan2-int8", "video", [weights])]


def test_the_models_settings_installs_elsewhere_are_in_the_list():
    rows = {r["control"]: r for r in ml._settings_rows()}
    assert set(rows) == {"reranker", "docling", "identity"}
    assert all(r["_paths"] and r["download_bytes"] > 0 for r in rows.values())


def test_a_lora_goes_with_the_copy_made_for_comfyui(monkeypatch, tmp_path):
    from backend.services import comfyui_zimage_lora as z
    loras = tmp_path / "loras"
    lora = _file(tmp_path / "library" / "style.safetensors", 10)
    loras.mkdir()
    monkeypatch.setattr(z, "_library_file", lambda path, loras_dir: path)
    link, copy = loras / "style.safetensors", loras / z._copy_name(lora)
    link.symlink_to(lora.resolve())
    copy.write_bytes(b"x")
    monkeypatch.setattr(z, "read_header", lambda path: {"__metadata__": {"guaardvark_source": "style.safetensors"}})
    _file(loras / "other.safetensors", 10)
    assert z.comfy_entries(lora, loras) == [link, copy]
    assert z.remove_comfy_entries(lora, loras) == [str(link), str(copy)]
    assert lora.exists() and [p.name for p in loras.iterdir()] == ["other.safetensors"]


# ---- busy ----------------------------------------------------------------------

def _downloads():
    from backend.api import batch_image_generation_api, batch_video_generation_api, voice_api
    from backend.services import audio_foundry_models, cast_train_adapter, identity_encoder, ollama_model_catalog
    from backend.services import training_base_models
    from backend.utils import docling_loader, reranker
    tracker, job = {"is_downloading": True, "current_model": "Harbor 9B"}, {"state": "running"}
    return {
        "image": (batch_image_generation_api.model_download_status, tracker),
        "video": (batch_video_generation_api._video_model_download_status, tracker),
        "voice": (voice_api._voice_download_status, tracker),
        "audio": (audio_foundry_models._download_state, {"is_downloading": True, "current_id": "Harbor 9B"}),
        "chat": (ollama_model_catalog._state, tracker),
        "cast": (cast_train_adapter._installs, {"org/repo": job}),
        "training": (training_base_models._download, {**job, "model": "Harbor 9B"}),
        "reranker": (reranker._install, job),
        "docling": (docling_loader._install, job),
        "identity": (identity_encoder._job, job),
    }


@pytest.mark.parametrize("installer", ["image", "video", "voice", "audio", "chat", "cast", "training", "reranker",
                                       "docling", "identity", "upscaling"])
@pytest.mark.parametrize("kind", ["video", "voice"])
def test_nothing_is_removed_while_any_installer_fetches(show, monkeypatch, tmp_path, installer, kind):
    a = _file(tmp_path / "a")
    show([_row("a", [a], kind=kind)])
    assert ml.removal_plan(kind, "a")["busy"] is None
    if installer == "upscaling":
        monkeypatch.setattr("backend.api.upscaling_api._proxy_get",
                            lambda path, timeout=0: ({"is_downloading": True, "current_model": "HAT-L"}, 200))
    else:
        state, change = _downloads()[installer]
        for key, value in change.items():
            monkeypatch.setitem(state, key, value)
    with pytest.raises(ml.RemovalRefused, match="is downloading"):
        ml.remove(kind, "a")
    assert a.exists()


@pytest.fixture
def quiet(monkeypatch):
    """No job of any kind, for the tests that add one."""
    from backend.api import unified_jobs_resource_api as jobs
    from backend.services import image_edit_runs, long_shot, tool_jobs
    from backend.utils import gpu_check
    for table in (jobs._COLLECTORS, jobs._NAMED_COLLECTORS):
        for kind in table:
            monkeypatch.setitem(table, kind, lambda *, since, limit: [])
    for module, name in ((image_edit_runs, "under_way"), (long_shot, "under_way"), (tool_jobs, "under_way"),
                         (gpu_check, "gpu_reserved_reason")):
        monkeypatch.setattr(module, name, lambda: None)
    monkeypatch.setattr("backend.services.comfyui_video_generator.get_video_generator",
                        lambda: type("ComfyUI", (), {"_comfyui_queue_idle": lambda self: None})())
    return jobs


def test_a_draft_or_a_stage_that_waits_for_a_person_does_not_hold_models(quiet, monkeypatch):
    from types import SimpleNamespace
    from backend.services.job_registry import adapt_production
    from backend.services.job_types import JobKind

    def film(stage):
        return adapt_production(SimpleNamespace(id=1, name="Neon Harbor", current_stage=stage, status=stage,
                                                created_at=None, updated_at=None, error_blob=None, project_id=None))
    for stage, held in (("draft", None), ("awaiting_approval", None), ("complete", None),
                        ("generating", "Neon Harbor")):
        monkeypatch.setitem(quiet._NAMED_COLLECTORS, JobKind.PRODUCTION, lambda *, since, limit, s=stage: [film(s)])
        assert ml._render_job() == held, stage


@pytest.mark.parametrize("work", ["long_shot.under_way", "image_edit_runs.under_way", "tool_jobs.under_way"])
def test_work_without_a_job_record_counts_as_a_render(quiet, monkeypatch, work):
    assert ml._render_job() is None
    monkeypatch.setattr(f"backend.services.{work}", lambda: "Tree of Faces")
    assert ml._render_job() == "Tree of Faces"


def test_the_gpu_lease_counts_as_a_render(quiet, monkeypatch):
    monkeypatch.setattr("backend.utils.gpu_check.gpu_reserved_reason", lambda: "a render holds the GPU lease")
    assert ml._render_job() == "a render holds the GPU lease"


def test_a_long_take_is_under_way_while_it_works_waits_or_joins(monkeypatch, tmp_path):
    import json
    import time
    from backend.services import long_shot as ls
    monkeypatch.setattr(ls, "root_dir", lambda: tmp_path)
    monkeypatch.setattr(ls, "project_dir", lambda pid: tmp_path / pid)
    now = time.time()
    take = tmp_path / "ls_1" / "project.json"
    take.parent.mkdir()
    for state, expected in (
            ({"status": "ready"}, None),
            ({"status": "running", "stage": "segments", "stage_started_at": now}, "Harbor"),
            ({"status": "running", "stage": "segments", "stage_started_at": now - 13 * 3600}, None),
            ({"status": "ready", "finish": {"status": "running", "started_at": now}}, "Harbor"),
            ({"status": "ready", "finish": {"status": "running", "started_at": now - 7200}}, None)):
        take.write_text(json.dumps({"id": "ls_1", "title": "Harbor", **state}))
        assert ls.under_way() == expected, state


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


def test_a_plan_that_changed_since_it_was_shown_deletes_nothing(client, show, tmp_path):
    mine, shared = _file(tmp_path / "mine"), _file(tmp_path / "shared")
    show([_row("a", [mine, shared], own=[mine])])
    url = "/api/settings/model-library/video/a"
    shown = client.get(url).get_json()["data"]["fingerprint"]
    show([_row("a", [mine, shared], own=[mine]), _row("b", [_file(tmp_path / "other"), shared])])
    answer = client.delete(f"{url}?fingerprint={shown}")
    assert answer.status_code == 409 and answer.get_json()["error"]["code"] == "PLAN_CHANGED"
    assert mine.exists() and shared.exists()
    now = client.get(url).get_json()["data"]["fingerprint"]
    assert client.delete(f"{url}?fingerprint={now}").status_code == 200
    assert not mine.exists() and shared.exists()


def test_a_small_chat_model_is_listed_at_ollamas_own_size(monkeypatch):
    from backend.services import ollama_model_catalog as omc
    monkeypatch.setattr(omc, "read_ollama", lambda: {"online": True, "version": "0.40.0", "tags": [
        {"name": "all-minilm:latest", "size": 45_960_996, "details": {"family": "bert"}}]})
    monkeypatch.setattr(omc, "_models_in_use", dict)
    installed = [r for r in ml._ollama_rows() if r["installed"]]
    assert [(r["id"], r["kind"], r["_bytes"]) for r in installed] == [("all-minilm:latest", "embedding", 45_960_996)]
