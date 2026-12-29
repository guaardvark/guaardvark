"""A Long Take stage runs only for the task that holds the take's claim.

A worker that dies holds its message unacknowledged, and Redis hands it out
again later; by then the take may have been stopped, failed or started over.
Local projects only; no model or worker is needed.
"""
from unittest.mock import MagicMock, patch

import pytest

from backend.services import long_shot as shot


@pytest.fixture()
def take(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path)
    # Sending and revoking go nowhere.
    with patch("backend.celery_app.celery", MagicMock()):
        yield shot.create("a room", 10, settings={"seed": 42, "engine": "single_pass"})


def _start(take_id, stage="plan", task="long_shot.plan"):
    return shot.start_stage(take_id, stage, task, take_id)


def test_the_task_that_claimed_the_take_holds_it(take):
    task_id = _start(take["id"])
    assert shot.claimed_by(take["id"], task_id)
    assert not shot.claimed_by(take["id"], "an-older-task")


def test_a_stopped_take_is_held_by_no_task(take):
    task_id = _start(take["id"])
    shot.stop(take["id"])
    assert not shot.claimed_by(take["id"], task_id)


def test_a_restarted_stage_is_held_only_by_its_new_task(take):
    first = _start(take["id"])
    shot.stop(take["id"])
    second = _start(take["id"])
    assert not shot.claimed_by(take["id"], first)
    assert shot.claimed_by(take["id"], second)


def test_a_task_run_without_an_id_is_not_checked(take):
    assert shot.claimed_by(take["id"], None)


def test_an_unknown_take_is_held_by_no_task(take):
    assert not shot.claimed_by("ls_000000000000", "any")


# ---- a render is refused before the take is claimed when its model cannot run ----
@pytest.mark.real_render_check
def test_a_render_is_refused_with_the_reason_and_the_take_stays_free(take, monkeypatch):
    from backend.services import video_model_registry as vmr
    asked = []

    def not_ready(model_id, **kw):
        asked.append(model_id)
        return False, "Wan 2.2 is not installed. Open Manage Video Models to download it before queuing a batch."

    monkeypatch.setattr(vmr, "prepare_video_model", not_ready)
    with pytest.raises(shot.LongShotError, match="is not installed"):
        _start(take["id"], "segments", "long_shot.segments")
    assert asked == [shot.SEGMENT_MODEL]
    assert shot.load(take["id"]).get("status") != "running"


@pytest.mark.real_render_check
def test_a_ready_model_lets_the_render_start_and_other_stages_are_not_checked(take, monkeypatch):
    from backend.services import video_model_registry as vmr
    asked = []
    monkeypatch.setattr(vmr, "prepare_video_model", lambda model_id, **kw: (asked.append(model_id) or True, ""))
    _start(take["id"])
    assert asked == []
    assert shot.render_refusal(take["id"]) is None
    assert asked == [shot.SEGMENT_MODEL]


# ── the pictures stage is refused, with what to install, before the take is claimed ──

def _pictures(take_id, sources):
    with shot._locked(take_id):
        p = shot.current(take_id)
        p["plan"] = {"keyframes": [{"index": i, "source": s, "status": "pending"} for i, s in enumerate(sources)],
                     "segments": []}
        shot.save(p)


def test_a_pictures_stage_names_the_picture_model_to_install_and_claims_nothing(take, monkeypatch):
    _pictures(take["id"], ["render", "render"])
    need = {"message": "MOSS-Image is not installed.", "model": "moss-image",
            "install": {"kind": "image", "body": {"model_path": "moss-image"}}}
    asked = []
    monkeypatch.setattr(shot, "picture_model_need", lambda model: asked.append(model) or need)
    with pytest.raises(shot.LongShotNeedsModel) as refused:
        shot.start_stage(take["id"], "keyframes", "long_shot.keyframes", take["id"], None)
    assert (refused.value.model, refused.value.install) == ("moss-image", need["install"])
    assert asked == [shot.load(take["id"])["settings"]["keyframe_model"]]
    assert shot.load(take["id"]).get("status") != "running"


def test_pictures_that_are_files_or_done_ask_for_no_model(take, monkeypatch):
    _pictures(take["id"], ["file", "carry"])
    monkeypatch.setattr(shot, "picture_model_need", lambda model: pytest.fail("no picture is drawn"))
    monkeypatch.setattr(shot, "_editor_installed", lambda editor: pytest.fail("no picture is edited"))
    assert shot.picture_need(take["id"], "long_shot.keyframes", take["id"], None) is None
    _pictures(take["id"], ["render", "file"])
    assert shot.picture_need(take["id"], "long_shot.keyframes", take["id"], [1]) is None


def test_each_kind_of_picture_asks_for_what_makes_it(take, monkeypatch):
    asked = []
    monkeypatch.setattr(shot, "picture_model_need", lambda model: asked.append(model))
    monkeypatch.setattr(shot, "_editor_installed", lambda editor: asked.append(editor) or False)
    _pictures(take["id"], ["file", "nest", "edit"])
    need = shot.picture_need(take["id"], "long_shot.keyframes", take["id"], None)
    assert asked == [shot.NEST_MODEL, shot.load(take["id"])["settings"]["picture_editor"]]
    assert need["model"] == asked[1] and need["install"] is None and "is not installed" in need["message"]
    asked.clear()
    assert shot.picture_need(take["id"], "long_shot.between", take["id"], 0, "after") is None
    assert asked == [shot.NEST_MODEL]


def test_a_new_take_draws_with_an_installed_model_when_the_stock_one_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path)
    rows = [{"id": "zimage-turbo", "label": "Z-Image Turbo"}, {"id": "krea2-turbo", "label": "Krea 2 Turbo"}]
    monkeypatch.setattr(shot, "installed_picture_models", lambda: rows)
    monkeypatch.setattr(shot, "check_keyframe_choice", lambda model, ids: None)
    with patch("backend.celery_app.celery", MagicMock()):
        assert shot.create("a room", 10, settings={"seed": 1})["settings"]["keyframe_model"] == "zimage-turbo"
        named = shot.create("a room", 10, settings={"seed": 1, "keyframe_model": shot.KEYFRAME_MODEL})
    assert named["settings"]["keyframe_model"] == shot.KEYFRAME_MODEL
    assert shot.default_keyframe_model({"models": rows + [{"id": shot.KEYFRAME_MODEL, "label": "MOSS"}]}) == shot.KEYFRAME_MODEL
    assert shot.default_keyframe_model({"models": []}) == shot.KEYFRAME_MODEL
    assert shot.keyframe_model_wanted({"models": [{"id": shot.KEYFRAME_MODEL, "label": "MOSS"}]}) is None


# ── a stage that renders on ComfyUI is refused, and claims nothing, when ComfyUI is not installed ──

def _no_comfyui(monkeypatch):
    from backend.services import comfyui_update_service as cus
    missing = {"code": cus.NOT_INSTALLED_CODE, "message": cus.NOT_INSTALLED_MESSAGE,
               "installable": True, "installing": False}
    monkeypatch.setattr(cus, "not_installed", lambda **kw: missing)
    return missing


def test_pictures_that_render_on_comfyui_are_refused_without_it(take, monkeypatch):
    missing = _no_comfyui(monkeypatch)
    monkeypatch.setattr(shot, "picture_model_need", lambda model: None)
    monkeypatch.setattr(shot, "_editor_installed", lambda editor: True)
    _pictures(take["id"], ["file", "nest"])
    with pytest.raises(shot.LongShotNeedsComfyUI) as refused:
        shot.start_stage(take["id"], "keyframes", "long_shot.keyframes", take["id"], None)
    assert refused.value.missing == missing and str(refused.value) == missing["message"]
    assert shot.load(take["id"]).get("status") != "running"
    for task, args in (("long_shot.between", (0, "after")), ("long_shot.restyle", (0,))):
        with pytest.raises(shot.LongShotNeedsComfyUI):
            shot.start_stage(take["id"], "keyframes", task, take["id"], *args)


def test_pictures_that_are_files_start_without_comfyui(take, monkeypatch):
    _no_comfyui(monkeypatch)
    _pictures(take["id"], ["file", "carry"])
    assert shot.pictures_need_comfyui(take["id"], "long_shot.keyframes", take["id"], None) is None
    _pictures(take["id"], ["nest", "file"])
    assert shot.pictures_need_comfyui(take["id"], "long_shot.keyframes", take["id"], [1]) is None


@pytest.mark.real_render_check
def test_clips_are_refused_with_the_install_offer_when_comfyui_is_not_installed(take, monkeypatch):
    from backend.services import video_model_registry as vmr
    missing = _no_comfyui(monkeypatch)
    monkeypatch.setattr(vmr, "prepare_video_model",
                        lambda model_id, **kw: (False, vmr.comfyui_not_installed_failure(missing)))
    with pytest.raises(shot.LongShotNeedsComfyUI) as refused:
        _start(take["id"], "segments", "long_shot.segments")
    assert refused.value.missing["code"] == missing["code"]
    assert shot.load(take["id"]).get("status") != "running"


@pytest.mark.real_render_check
def test_a_bridge_is_refused_with_the_install_offer_before_it_is_recorded(monkeypatch):
    """A bridge renders on the long take's video model: with no ComfyUI the
    request is refused before a bridge row is made, with the code the page
    answers with the install."""
    from flask import Flask
    from backend.api import clip_bridge_api
    from backend.services import clip_bridge, video_model_registry as vmr
    missing = _no_comfyui(monkeypatch)
    monkeypatch.setattr(vmr, "prepare_video_model",
                        lambda model_id, **kw: (False, vmr.comfyui_not_installed_failure(missing)))
    monkeypatch.setattr(clip_bridge_api, "resolve_video",
                        lambda ref, mcp=False: (f"/clips/{ref}.mp4", {"name": f"{ref}.mp4", "document_id": None}, None))
    monkeypatch.setattr(clip_bridge, "create", lambda *a, **kw: pytest.fail("no bridge may be recorded"))
    app = Flask(__name__)
    app.register_blueprint(clip_bridge_api.bp)
    resp = app.test_client().post("/api/clip-bridge", json={"clip_a": "a", "clip_b": "b"})
    assert resp.status_code == 409
    assert resp.get_json() == {"error": missing["message"], "error_code": missing["code"],
                               "error_kind": "comfyui_down", "installable": True, "missing": "comfyui"}


@pytest.mark.real_render_check
def test_a_bridge_refused_for_another_reason_keeps_its_sentence(monkeypatch):
    from backend.services import clip_bridge, video_model_registry as vmr
    monkeypatch.setattr(vmr, "prepare_video_model", lambda model_id, **kw: (False, "Wan 2.2 14B I2V is not installed."))
    with pytest.raises(clip_bridge.BridgeError) as refused:
        clip_bridge.refuse_unready()
    assert not isinstance(refused.value, clip_bridge.BridgeNeedsComfyUI)
    assert str(refused.value) == "Wan 2.2 14B I2V is not installed."
