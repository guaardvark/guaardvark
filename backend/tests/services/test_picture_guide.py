"""Following a picture: the guides, what a request is checked for, and the pack."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

from backend.services import image_editing_packs as packs
from backend.services import picture_guide as pg
from backend.services import video_model_registry as vmr


def _square(size=(200, 100)):
    picture = Image.new("RGB", size, "white")
    ImageDraw.Draw(picture).rectangle((60, 20, 140, 80), fill="black")
    return picture


def test_the_pack_brings_the_controlnet_and_every_guide_model():
    plan = packs.pack_plan(packs.pack_by_id(pg.PACK_ID))
    assert plan == ["zimage-control", "guide-depth", "guide-person", "guide-pose"]
    assert vmr.VIDEO_MODEL_REGISTRY["zimage-control"]["files"][0]["dst"] == pg.CONTROL_FILE
    for entry_id in plan:
        entry = vmr.VIDEO_MODEL_REGISTRY[entry_id]
        assert vmr.resolve_entry_dir(entry) == vmr.picture_guide_dir()
        for spec in entry["files"]:
            assert len(spec["sha256"]) == 64 and len(spec["revision"]) == 40
            assert entry["file_bytes"][spec["dst"]] > 0


def test_every_guide_offered_can_be_made():
    assert set(pg.kinds()) == set(pg._MAKERS)
    for spec in pg.kinds().values():
        assert spec["min"] <= spec["strength"] <= spec["max"]


def test_without_the_pack_nothing_is_made_and_the_message_says_where_to_install(monkeypatch):
    monkeypatch.setattr(pg, "installed", lambda: False)
    with pytest.raises(pg.GuideNotInstalled, match="Manage Image Models"):
        pg.make_guide(_square(), "outline")


def test_an_outline_is_drawn_and_an_empty_picture_is_refused(monkeypatch):
    monkeypatch.setattr(pg, "installed", lambda: True)
    guide = pg.make_guide(_square(), "outline")
    assert guide.size == (200, 100) and np.asarray(guide).any()
    with pytest.raises(pg.GuideError, match="outline"):
        pg.make_guide(Image.new("RGB", (64, 64), "gray"), "outline")


def test_a_guide_is_made_once_and_again_when_the_picture_changes(monkeypatch, tmp_path):
    monkeypatch.setattr(pg, "installed", lambda: True)
    picture = tmp_path / "picture.png"
    _square().save(picture)
    made = []
    real = pg.make_guide
    monkeypatch.setattr(pg, "make_guide", lambda p, k: made.append(k) or real(p, k))
    first = pg.stored_guide(str(picture), "outline")
    assert pg.stored_guide(str(picture), "outline") == first and made == ["outline"]
    _square((220, 110)).save(picture)
    assert pg.stored_guide(str(picture), "outline") != first and len(made) == 2
    assert not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize("canvas", [(1024, 1024), (832, 1216), (1216, 832), (1023, 511)])
def test_a_guide_is_fitted_whole_into_any_canvas(canvas):
    guide = Image.new("RGB", (200, 100), "white")
    dark_around = np.asarray(pg.fit_guide(guide, *canvas, "pose"))
    assert dark_around.shape == (canvas[1], canvas[0], 3)
    if canvas[0] < canvas[1] * 2:
        assert not dark_around[0].any()          # nothing to follow above the guide
    assert np.asarray(pg.fit_guide(guide, *canvas, "depth")).min() == 255   # depth runs on


def test_a_skeleton_leaves_out_joints_that_were_not_seen():
    points = np.array([[50.0 + 3 * i, 20.0 + 9 * i] for i in range(17)])
    seen = np.asarray(pg.draw_skeleton((200, 200), [(points, np.ones(17))]))
    hidden = np.asarray(pg.draw_skeleton((200, 200), [(points, np.zeros(17))]))
    assert seen.any() and not hidden.any()


class _Gen:
    available_models = {"zimage-turbo": "Tongyi-MAI/Z-Image-Turbo", "sd-xl": "stabilityai/sdxl"}

    def _model_family(self, model_id):
        return "zimage" if "Z-Image" in model_id else "sdxl"


@pytest.fixture
def api(monkeypatch):
    from types import SimpleNamespace
    from backend.api import batch_image_generation_api as api
    monkeypatch.setattr(api, "get_batch_image_generator", lambda: SimpleNamespace(image_generator=_Gen()))
    monkeypatch.setattr(api, "_guide_source", lambda ref: f"/pictures/{ref}")
    monkeypatch.setattr(pg, "stored_guide", lambda path, kind: f"{path}.{kind}")
    return api


def test_auto_renders_with_the_model_that_follows(api):
    params = {"model": "auto"}
    api._apply_picture_control({"control": {"image": "a", "kind": "depth"}}, params)
    assert params["model"] == "zimage-turbo"
    assert params["control"] == {"guide": "/pictures/a.depth", "kind": "depth",
                                 "strength": pg.kinds()["depth"]["strength"]}


@pytest.mark.parametrize("control,model,words", [
    ({"image": "a", "kind": "pose"}, "sd-xl", "Z-Image Turbo"),
    ({"image": "a", "kind": "smell"}, "zimage-turbo", "Unknown guide"),
    ({"image": "a", "kind": "pose", "strength": 5}, "zimage-turbo", "number above 0"),
    ({"image": "a", "kind": "pose", "strength": "much"}, "zimage-turbo", "number above 0"),
])
def test_what_cannot_be_followed_is_refused_before_queueing(api, control, model, words):
    params = {"model": model}
    with pytest.raises(api.BatchRequestError, match=words):
        api._apply_picture_control({"control": control}, params)
    assert "control" not in params


def test_a_picture_with_nobody_in_it_is_refused_before_queueing(api, monkeypatch):
    def nobody(path, kind):
        raise pg.GuideError("No person was found in that picture.")
    monkeypatch.setattr(pg, "stored_guide", nobody)
    with pytest.raises(api.BatchRequestError, match="No person"):
        api._apply_picture_control({"control": {"image": "a"}}, {"model": "zimage-turbo"})


def test_a_followed_picture_never_goes_to_the_comfyui_graph(monkeypatch):
    from backend.services.batch_image_generator import BatchImageGenerator, BatchPrompt
    gen = BatchImageGenerator.__new__(BatchImageGenerator)
    monkeypatch.setattr(gen, "_zimage_via_comfyui_enabled", lambda: True, raising=False)
    monkeypatch.setattr(gen, "_prompt_model_key", lambda p: "zimage-turbo", raising=False)
    plain = BatchPrompt(id="1", prompt="x", model="zimage-turbo")
    assert gen._comfy_zimage_route(plain) is True
    plain.control = {"guide": "g", "kind": "pose", "strength": 0.9}
    assert gen._comfy_zimage_route(plain) is False


def test_a_repeat_asks_to_follow_the_same_picture():
    from backend.api.media_recipe_api import image_regenerate_body
    from backend.services.batch_image_generator import sent_settings
    from backend.services.job_settings import image_batch_request
    control = {"image": "/api/outputs/edit_inputs/a.png", "kind": "pose", "strength": 0.9}
    assert sent_settings({"control": control}) == {"control": control}
    cfg = {"params": {"model": "zimage-turbo"}, "batchItems": "x", "control": control}
    assert image_regenerate_body({"original_prompt": "x"}, {"params": {"ui_config": cfg}}, True)["control"] == control
    assert image_regenerate_body({"original_prompt": "x"}, {"params": {"control": control}}, True)["control"] == control
    saved = {"prompts": ["x"], "params": {"ui_config": cfg}}
    assert image_batch_request(saved)["control"] == control


@pytest.mark.parametrize("repo,src,built_in", [
    ("alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1", "Z-Image-Turbo-Fun-Controlnet-Union-2.1.safetensors", True),
    ("diffusers/controlnet-canny-sdxl-1.0", None, False),
])
def test_a_pasted_controlnet_is_named_instead_of_left_without_a_family(repo, src, built_in):
    from backend.services.user_model_families import match_families
    (match,) = match_families(domain="image", files=[{"src": src or "model.safetensors"}], src=src, hf_repo=repo)
    assert match["wired"] is False
    assert "Follow a picture" in match["reason"] and ("built in" in match["reason"]) is built_in


def test_a_plain_zimage_link_is_still_offered():
    from backend.services.user_model_families import match_families
    matches = match_families(domain="image", files=[], src=None, hf_repo="Tongyi-MAI/Z-Image-Turbo", has_model_index=True)
    assert matches and matches[0]["wired"] and matches[0]["family"] == "zimage"


def test_a_single_zimage_file_named_with_underscores_is_recognized():
    from backend.services.user_model_families import match_families
    src = "split_files/diffusion_models/z_image_turbo_bf16.safetensors"
    matches = match_families(domain="image", files=[{"src": src}], src=src, hf_repo="Comfy-Org/z_image_turbo")
    assert matches and matches[0]["family"] == "zimage" and matches[0]["role"] == "generation"


def test_clearing_the_history_takes_the_guides_with_the_pictures():
    from backend.services.generation_history_service import OUTPUT_HISTORY
    pattern = next(p for _key, folder, p in OUTPUT_HISTORY if folder == "edit_inputs")
    for kind in pg.kinds():
        name = f"{pg.GUIDE_PREFIX}{kind}_v{pg.GUIDE_VERSION}_0123456789abcdef.png"
        assert pattern.match(name) and pattern.match(f"{name}.12.34.part")
    assert not pattern.match("guide_mine.png")
