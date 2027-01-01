"""The Image Edit page's pieces: several PuLID references in one graph, references
batched without squashing, the page naming only its own pictures, and facexlib's
weights checked in every folder that loads them."""
import os

import pytest

try:
    from PIL import Image
    from backend.services.comfyui_image_generator import ComfyUIImageGenerator
    from backend.services import face_reference
    from backend.services import video_model_registry as registry
except Exception:  # pragma: no cover - import guard mirrors sibling tests
    pytest.skip("Backend modules not available", allow_module_level=True)


def test_one_reference_keeps_the_single_load_node():
    wf = ComfyUIImageGenerator()._build_pulid_workflow(
        src_image_names=["a.png"], prompt="a man in a diner", width=768, height=1024, steps=20, seed=1,
    )
    assert wf["load"]["inputs"]["image"] == "a.png"
    assert "references" not in wf
    assert wf["apply"]["inputs"]["image"] == ["load", 0]


def test_several_references_go_to_the_apply_node_as_one_batch():
    wf = ComfyUIImageGenerator()._build_pulid_workflow(
        src_image_names=["a.png", "b.png", "c.png"], prompt="a man in a diner",
        width=768, height=1024, steps=20, seed=1,
    )
    assert [wf[f"load_{i}"]["inputs"]["image"] for i in range(3)] == ["a.png", "b.png", "c.png"]
    batch = wf["references"]
    assert batch["class_type"] == "BatchImagesNode"
    assert batch["inputs"] == {
        "images.image0": ["load_0", 0], "images.image1": ["load_1", 0], "images.image2": ["load_2", 0],
    }
    assert wf["apply"]["inputs"]["image"] == ["references", 0]


def test_a_graph_needs_a_reference():
    with pytest.raises(ValueError):
        ComfyUIImageGenerator()._build_pulid_workflow(prompt="x", width=768, height=1024, steps=20, seed=1)


def test_batched_references_share_one_square_size(tmp_path):
    tall = tmp_path / "tall.png"
    wide = tmp_path / "wide.png"
    Image.new("RGB", (600, 1500), "red").save(tall)
    Image.new("RGB", (900, 500), "blue").save(wide)
    out = face_reference.batch_references([str(tall), str(wide)], str(tmp_path / "out"))
    sizes = {Image.open(p).size for p in out}
    assert sizes == {(face_reference.MAX_SIDE, face_reference.MAX_SIDE)}
    # A single reference is sent as it is.
    assert face_reference.batch_references([str(tall)], str(tmp_path / "out")) == [str(tall)]


def test_the_page_names_only_its_own_two_folders(tmp_path, monkeypatch):
    from backend.api import image_edit_api as api
    monkeypatch.setattr(api, "_outputs_dir", lambda: str(tmp_path))
    (tmp_path / "edit_inputs").mkdir()
    (tmp_path / "edit_inputs" / "page_src_x.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (tmp_path / "secret.txt").write_text("no")
    assert api._resolve("/api/outputs/edit_inputs/page_src_x.png") == os.path.join(
        str(tmp_path), "edit_inputs", "page_src_x.png")
    for ref in ("/api/outputs/edit_inputs/../secret.txt", "/api/outputs/secret.txt",
                "/etc/passwd", "/api/outputs/edit_inputs/missing.png", None, 3):
        assert api._resolve(ref) is None


def test_facexlib_files_count_only_when_every_loader_has_them(tmp_path, monkeypatch):
    comfy, backend = tmp_path / "comfy", tmp_path / "backend"
    for folder in (comfy, backend):
        folder.mkdir()
    monkeypatch.setattr(registry, "facexlib_weight_dirs", lambda: [comfy, backend])
    entry = registry.VIDEO_MODEL_REGISTRY["facexlib-face"]
    assert "parsing_bisenet.pth" in entry["check_files"]
    assert registry.resolve_entry_dir(entry) == comfy
    def whole(path, name):
        # A stand-in of the published size: a shorter legacy .pth reads as cut short.
        with open(path, "wb") as f:
            f.write(b"x")
            f.truncate(entry["file_bytes"][name])

    for name in entry["check_files"]:
        whole(backend / name, name)
    assert not registry.entry_files_present(entry)
    for name in entry["check_files"]:
        whole(comfy / name, name)
    assert registry.entry_files_present(entry)
    (comfy / "parsing_bisenet.pth").write_bytes(b"front part")
    assert not registry.entry_files_present(entry)


def test_two_people_get_chained_apply_nodes_each_with_its_mask():
    wf = ComfyUIImageGenerator()._build_pulid_workflow(
        people=[{"names": ["a.png"], "weight": 1.0, "mask": "mask_a.png"},
                {"names": ["b1.png", "b2.png"], "weight": 1.0, "mask": "mask_b.png"}],
        prompt="a man and a woman in a convertible", width=1360, height=768, steps=20, seed=1,
    )
    assert wf["apply"]["inputs"]["model"] == ["unet", 0]
    assert wf["apply"]["inputs"]["attn_mask"] == ["mask", 0]
    assert wf["mask"]["inputs"] == {"image": "mask_a.png", "channel": "red"}
    assert wf["apply_2"]["inputs"]["model"] == ["apply", 0]
    assert wf["apply_2"]["inputs"]["image"] == ["p2_references", 0]
    assert wf["apply_2"]["inputs"]["attn_mask"] == ["p2_mask", 0]
    assert wf["apply"]["inputs"]["unique_id"] != wf["apply_2"]["inputs"]["unique_id"]
    assert wf["sampler"]["inputs"]["model"] == ["apply_2", 0]


@pytest.mark.parametrize("new_take", [False, True])
def test_putting_two_faces_on_a_scene_changes_nobody_else(tmp_path, monkeypatch, new_take):
    import numpy as np
    from backend.services import comfyui_image_generator as cig, face_reference
    rng = np.random.default_rng(4)
    scene, rendered = (rng.integers(0, 256, (500, 400, 3), dtype=np.uint8) for _ in range(2))
    for name, pixels in (("scene", scene), ("me", scene), ("friend", scene)):
        Image.fromarray(pixels).save(tmp_path / f"{name}.png")
    asked = []

    def render(self, workflow, output_path, **_kw):
        asked.append(workflow)
        Image.fromarray(rendered).save(output_path)
        return output_path

    gen = cig.ComfyUIImageGenerator
    monkeypatch.setattr("backend.config.OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(face_reference, "find_faces", lambda path: {"count": 1, "faces": [{"box": [0, 0, 9, 9]}]})
    monkeypatch.setattr(gen, "pulid_installed", lambda self: True)
    monkeypatch.setattr(gen, "_require_up", lambda self, message: None)
    monkeypatch.setattr(gen, "_upload_image_to_comfyui", lambda self, path: os.path.basename(path))
    monkeypatch.setattr(gen, "_run_edit_graph", render)
    monkeypatch.setattr("backend.services.image_editing_packs.commercial_block_reason", lambda *_a: None)
    mine, other, friends = [60, 120, 130, 220], [165, 110, 235, 210], [270, 120, 340, 220]
    out = gen().generate_with_identity(
        image_path=str(tmp_path / "me.png"), prompt="three friends", output_path=str(tmp_path / "out.png"),
        width=400, height=500, seed=7, face_box=mine,
        second_person={"paths": [str(tmp_path / "friend.png")], "face_box": friends},
        scene={"path": str(tmp_path / "scene.png"), "heads": [mine, friends], "others": [other], "new_take": new_take})
    with Image.open(out) as made:
        changed = (np.asarray(made.convert("RGB")) != scene).any(-1)
    assert changed[120:220, 60:130].mean() > 0.95 and changed[120:220, 270:340].mean() > 0.95
    assert not changed[110:210, 165:235].any() and not changed[450:].any()
    # Another seed would draw another layout, so a new take samples the heads alone.
    assert asked[0]["sampler"]["inputs"]["latent_image"] == (["masked", 0] if new_take else ["latent", 0])
    assert ("latent" in asked[0]) is not new_take


def test_the_scene_render_keeps_every_identity_at_weight_zero():
    wf = ComfyUIImageGenerator()._build_pulid_workflow(
        people=[{"names": ["a.png"], "weight": 0.0, "mask": None}],
        prompt="x", width=768, height=1024, steps=20, seed=1,
    )
    assert wf["apply"]["inputs"]["weight"] == 0.0
    assert "attn_mask" not in wf["apply"]["inputs"]


def test_face_mask_is_white_on_the_face_and_black_far_from_it(tmp_path):
    path = face_reference.face_mask([600, 200, 700, 330], 1360, 768, str(tmp_path))
    mask = Image.open(path)
    assert mask.size == (1360, 768) and mask.mode == "L"
    assert mask.getpixel((650, 250)) > 200
    assert mask.getpixel((100, 700)) == 0


def test_a_face_is_picked_by_its_number():
    from backend.services.identity_scenes import pick
    faces = [{"box": [1, 1, 2, 2]}, {"box": [5, 5, 6, 6]}]
    assert pick(faces, 2, "face") == [5, 5, 6, 6]
    assert "1 to 2" in pick(faces, 3, "face")
    assert "which one" in pick(faces, None, "face")
    assert pick([{"box": [1, 1, 2, 2]}], None, "face") == [1, 1, 2, 2]
    assert "No face" in pick([], 1, "face")


def test_footer_entries_nest_and_a_failed_result_closes_failed(monkeypatch):
    from backend.services import footer_jobs
    sent = []
    monkeypatch.setattr(footer_jobs, "_emit", lambda pid, pct, msg, status, ptype, extra=None:
                        sent.append((pid, status, msg)))
    monkeypatch.setattr(footer_jobs, "_thread_has_entry", lambda: False)
    with footer_jobs.footer_job("image_generation", "Image Edit: expand") as outer:
        with footer_jobs.ensure("image_generation", "Picture for chat", fallback=True) as inner:
            assert inner is outer
        outer.fail("Image Edit: expand: out of memory")
    assert len({pid for pid, _, _ in sent}) == 1
    assert sent[0][1] == "start" and sent[-1][1] == "error"



def test_likeness_bands_follow_the_measured_floors():
    from backend.services.likeness_score import band
    assert band(0.72) == "strong"
    assert band(0.55) == "strong"
    assert band(0.44) == "partial"
    assert band(0.19) == "not_taken"
    assert band(-0.04) == "not_taken"
    assert band(None) == "no_face"


def test_likeness_is_read_at_the_chosen_face_and_counts_every_face_carrying_it(monkeypatch):
    from backend.services import likeness_score
    measured = {"refs_found": [3], "faces": [
        {"box": [360, 220, 470, 364], "scores": [0.72]},
        {"box": [646, 260, 750, 394], "scores": [0.66]},
    ]}
    monkeypatch.setattr(likeness_score, "_measure", lambda image, people: measured)
    chosen = likeness_score.score_render("x.png", [{"paths": ["a.png"], "box": [646, 258, 754, 394]}])
    assert chosen["people"][0]["score"] == 0.66
    single = likeness_score.score_render("x.png", [{"paths": ["a.png"], "box": None}])
    assert single["people"][0]["score"] == 0.72
    assert single["people"][0]["faces_with_likeness"] == 2
    assert "on 2 people" in likeness_score.describe(single)
    nowhere = likeness_score.score_render("x.png", [{"paths": ["a.png"], "box": [0, 0, 50, 50]}])
    assert nowhere["people"][0]["band"] == "no_face"


def test_no_score_when_it_cannot_be_measured(monkeypatch):
    from backend.services import likeness_score
    monkeypatch.setattr(likeness_score, "_measure", lambda image, people: None)
    assert likeness_score.score_render("x.png", [{"paths": ["a.png"], "box": None}]) is None
    assert likeness_score.describe(None) == ""


def test_a_group_photo_is_cut_to_one_face_at_the_centre(tmp_path):
    photo = tmp_path / "group.png"
    Image.new("RGB", (900, 600), (40, 40, 40)).save(photo)
    out = face_reference.crop_to_face(str(photo), [20, 100, 120, 220], str(tmp_path))
    with Image.open(out) as cropped:
        assert cropped.width == cropped.height == face_reference.CROP_MIN_SIDE
        # The face sat near the left edge; the square stays centred on it, grey past the photo.
        assert cropped.getpixel((2, cropped.height // 2)) == (127, 127, 127)
        assert cropped.getpixel((cropped.width // 2, cropped.height // 2)) == (40, 40, 40)


def test_photos_without_a_readable_face_are_not_reported_as_a_faceless_result(monkeypatch):
    from backend.services import likeness_score
    measured = {"refs_found": [0], "faces": [{"box": [10, 10, 60, 60], "scores": [None]}]}
    monkeypatch.setattr(likeness_score, "_measure", lambda image, people: measured)
    report = likeness_score.score_render("x.png", [{"paths": ["a.png"], "box": None}])
    assert report["people"][0]["band"] == "no_reference_face"
    assert "no face in the photos" in likeness_score.describe(report)


def test_a_restage_runs_kontext_with_the_keep_sentence(monkeypatch):
    from backend.api import image_edit_api as api
    monkeypatch.setattr("backend.services.consent_records.has_consent", lambda path: True)
    body = {"mode": "identity", "prompt": "a man on a pier at dawn.", "settings": {"engine": "kontext", "seed": 7}}
    assert api._restage("identity", body)
    assert not api._restage("identity", {"settings": {}})
    params, refusal = api._params_for("identity", body, "/x/a.png", [])
    assert refusal is None
    assert params == {"instruction": "a man on a pier at dawn. " + api.RESTAGE_KEEP, "image": "/x/a.png",
                      "model": "flux-kontext-dev", "seed": 7}


STACK = [("style.safetensors", 0.6), ("user/second/look.safetensors", 1.2)]


def _lora_nodes(wf):
    return {k: n["inputs"] for k, n in wf.items() if n["class_type"] == "LoraLoaderModelOnly" and k.startswith("user_lora_")}


def test_loras_chain_between_the_qwen_unet_and_its_sampling_nodes():
    wf = ComfyUIImageGenerator()._build_qwen_edit_workflow(
        src_names=["a.png"], instruction="make it night", steps=20, cfg=2.5, seed=1, lora_stack=STACK,
    )
    loras = _lora_nodes(wf)
    assert loras["user_lora_0"] == {"model": ["unet", 0], "lora_name": "style.safetensors", "strength_model": 0.6}
    assert loras["user_lora_1"] == {
        "model": ["user_lora_0", 0], "lora_name": "user/second/look.safetensors", "strength_model": 1.2}
    assert wf["cfg_norm"]["inputs"]["model"] == ["user_lora_1", 0]


def test_an_edit_without_loras_keeps_its_graph():
    gen = ComfyUIImageGenerator()
    wf = gen._build_qwen_edit_workflow(src_names=["a.png"], instruction="x", steps=20, cfg=2.5, seed=1)
    assert not _lora_nodes(wf) and wf["cfg_norm"]["inputs"]["model"] == ["unet", 0]
    moss = gen._build_moss_edit_workflow(src_name="a.png", instruction="x", steps=30, cfg=4.0, seed=1)
    assert not _lora_nodes(moss) and moss["slg"]["inputs"]["model"] == ["edit_lora", 0]


def test_moss_loras_stack_after_the_edit_lora():
    wf = ComfyUIImageGenerator()._build_moss_edit_workflow(
        src_name="a.png", instruction="paint it", steps=30, cfg=4.0, seed=1, lora_stack=STACK[:1],
    )
    assert wf["user_lora_0"]["inputs"]["model"] == ["edit_lora", 0]
    assert wf["slg"]["inputs"]["model"] == ["user_lora_0", 0]


def test_flux_loras_sit_under_the_identity_and_the_kontext_sampler():
    gen = ComfyUIImageGenerator()
    pulid = gen._build_pulid_workflow(
        src_image_names=["a.png"], prompt="a man in a diner", width=768, height=1024, steps=20, seed=1,
        lora_stack=STACK,
    )
    assert pulid["user_lora_0"]["inputs"]["model"] == ["unet", 0]
    assert pulid["apply"]["inputs"]["model"] == ["user_lora_1", 0]
    assert pulid["sampler"]["inputs"]["model"] == ["apply", 0]
    kontext = gen._build_kontext_workflow(
        src_image_name="a.png", instruction="add a hat", steps=28, guidance=2.5, seed=1, lora_stack=STACK[:1],
    )
    assert kontext["sampler"]["inputs"]["model"] == ["user_lora_0", 0]


def test_a_cut_out_backdrop_is_a_hex_color_or_transparent():
    from backend.api import image_edit_api as api
    assert api._backdrop({}) is None and api._backdrop({"background": "transparent"}) is None
    assert api._backdrop({"background": "#1F6f78"}) == (31, 111, 120)
    assert api._backdrop({"background": "teal"}) is False and api._backdrop({"background": "#12345g"}) is False


def test_every_engine_names_a_lora_family_that_takes_loras():
    from backend.api import image_edit_api as api
    from backend.services.user_model_families import image_lora_families
    families = {*api.ENGINE_LORA_FAMILY.values(), api.IDENTITY_LORA_FAMILY}
    assert families <= set(image_lora_families())
    assert {model for _pack, model in api.EDIT_ENGINES} == set(api.ENGINE_LORA_FAMILY)


def test_a_painted_area_is_the_only_part_sampled_and_the_rest_is_the_photo():
    wf = ComfyUIImageGenerator()._build_qwen_edit_workflow(
        src_names=["a.png"], instruction="red cap", steps=20, cfg=2.5, seed=1,
        mask={"noise": "n.png", "blend": "b.png"},
    )
    assert wf["mask_noise"]["inputs"]["image"] == "n.png"
    assert wf["masked"]["inputs"] == {"samples": ["encode", 0], "mask": ["mask_noise", 0]}
    assert wf["sampler"]["inputs"]["latent_image"] == ["masked", 0]
    composite = wf["composite"]["inputs"]
    assert (composite["destination"], composite["source"], composite["mask"]) == (
        ["load1", 0], ["out_scale", 0], ["mask_blend", 0])
    assert wf["save"]["inputs"]["images"] == ["composite", 0]


def test_area_masks_match_the_photo_and_grow_past_the_strokes(tmp_path, monkeypatch):
    from PIL import ImageDraw
    from backend.api import image_edit_api as api
    monkeypatch.setattr(api, "_outputs_dir", lambda: str(tmp_path))
    os.makedirs(tmp_path / api.UPLOAD_DIR_NAME)
    photo = tmp_path / "photo.png"
    Image.new("RGB", (800, 400), "gray").save(photo)
    painted = Image.new("L", (400, 200), 0)
    ImageDraw.Draw(painted).rectangle((180, 80, 220, 120), fill=255)
    painted.save(tmp_path / "strokes.png")
    masks = api.edit_area_masks(str(tmp_path / "strokes.png"), str(photo))
    noise, blend = (Image.open(masks[k]).convert("L") for k in ("noise", "blend"))
    assert noise.size == blend.size == (800, 400)
    # Strokes at 360..440 x 160..240 in the photo, grown by 12 px (1.5% of 800).
    assert noise.getpixel((400, 200)) == 255 and noise.getpixel((350, 200)) == 255
    assert noise.getpixel((330, 200)) == 0 and blend.getpixel((100, 100)) == 0
    assert 0 < blend.getpixel((347, 200)) < 255


def _edit_request(tmp_path, monkeypatch, missing):
    """POST /api/image-edit/run for one edit of a real photo, with ComfyUI's
    install state as ``missing`` and a run list that records what is queued."""
    from types import SimpleNamespace
    from flask import Flask
    from backend.api import image_edit_api as api
    from backend.services import image_edit_runs
    monkeypatch.setattr(api, "_outputs_dir", lambda: str(tmp_path))
    (tmp_path / "edit_inputs").mkdir()
    Image.new("RGB", (64, 64), "white").save(tmp_path / "edit_inputs" / "page_src_a.png")
    monkeypatch.setattr(api, "_comfyui_missing", lambda: missing)
    queued = []
    monkeypatch.setattr(image_edit_runs, "create", lambda **kw: queued.append(kw) or {"id": "r1", "status": "queued"})
    app = Flask(__name__)
    app.register_blueprint(api.image_edit_bp)
    app.tool_registry = SimpleNamespace(get_tool=lambda name: object())
    return app.test_client(), queued


def test_an_edit_is_refused_before_it_is_queued_when_comfyui_is_not_installed(tmp_path, monkeypatch):
    from backend.services import comfyui_update_service as cus
    missing = {"code": cus.NOT_INSTALLED_CODE, "message": cus.NOT_INSTALLED_MESSAGE,
               "installable": True, "installing": False}
    client, queued = _edit_request(tmp_path, monkeypatch, missing)

    res = client.post("/api/image-edit/run", json={
        "mode": "edit", "image": "/api/outputs/edit_inputs/page_src_a.png", "prompt": "make the sky green",
        "settings": {"engine": "qwen-image-edit"}})

    assert res.status_code == 409, res.get_json()
    assert res.get_json()["error"]["code"] == cus.NOT_INSTALLED_CODE
    assert res.get_json()["error"]["message"] == cus.NOT_INSTALLED_MESSAGE
    assert queued == []


def test_the_same_edit_is_queued_once_comfyui_is_there(tmp_path, monkeypatch):
    client, queued = _edit_request(tmp_path, monkeypatch, None)

    res = client.post("/api/image-edit/run", json={
        "mode": "edit", "image": "/api/outputs/edit_inputs/page_src_a.png", "prompt": "make the sky green",
        "settings": {"engine": "qwen-image-edit"}})

    assert res.status_code == 202, res.get_json()
    assert len(queued) == 1 and queued[0]["tool"] == "edit_image"


def test_a_cut_out_needs_no_comfyui(tmp_path, monkeypatch):
    from backend.services import comfyui_update_service as cus
    missing = {"code": cus.NOT_INSTALLED_CODE, "message": cus.NOT_INSTALLED_MESSAGE,
               "installable": True, "installing": False}
    client, queued = _edit_request(tmp_path, monkeypatch, missing)

    res = client.post("/api/image-edit/run", json={
        "mode": "background", "image": "/api/outputs/edit_inputs/page_src_a.png", "settings": {}})

    assert res.status_code == 202, res.get_json()
    assert len(queued) == 1 and queued[0]["tool"] == "remove_background"


EXPAND_CASES = [
    # (picture, settings, pixels added left, right, top, bottom); imageEditOps.test.js has the same table.
    ((1000, 600), {"unit": "percent", "left": 25, "right": 25, "top": 25, "bottom": 25}, (248, 248, 152, 152)),
    ((1920, 1080), {"unit": "percent", "left": 10, "right": 10, "top": 10, "bottom": 10}, (192, 192, 112, 112)),
    ((2048, 1365), {"unit": "percent", "left": 50, "right": 50, "top": 50, "bottom": 50}, (1024, 1024, 680, 680)),
    ((768, 1024), {"unit": "percent", "left": 12.5, "right": 0, "top": 0, "bottom": 0}, (96, 0, 0, 0)),
    ((1024, 768), {"left": 384, "right": 384, "top": 0, "bottom": 0}, (384, 384, 0, 0)),
    ((1000, 600), {"unit": "px", "left": 100, "right": 7, "top": 0, "bottom": 0}, (96, 0, 0, 0)),
]


@pytest.mark.parametrize("size, settings, added", EXPAND_CASES)
def test_an_expand_adds_the_share_or_the_pixels_asked_for(size, settings, added):
    from backend.api import image_edit_api as api
    pad, refusal = api.expand_pad(size, settings)
    assert refusal is None
    assert tuple(pad[side] for side in ("left", "right", "top", "bottom")) == added


@pytest.mark.parametrize("size, settings, says", [
    ((2048, 1365), {"unit": "percent", "left": 60}, "at most 50% of this picture"),
    ((1000, 600), {"left": 1100}, "at most 1024 pixels"),
    ((1360, 768), {"left": 384, "right": 384}, "2128 × 768 is too wide"),
    ((512, 1024), {"top": 384, "bottom": 384}, "512 × 1792 is too tall"),
    ((1000, 600), {"unit": "percent", "left": 0.1}, "at least one side"),
    ((1000, 600), {"unit": "inches", "left": 2}, "'px' or 'percent'"),
])
def test_an_expand_the_model_cannot_fill_is_refused(size, settings, says):
    from backend.api import image_edit_api as api
    pad, refusal = api.expand_pad(size, settings)
    assert pad is None and refusal[1] == 400
    assert says in refusal[0]


def test_kontext_keeps_the_picture_size_so_its_shape_is_not_checked():
    from backend.api import image_edit_api as api
    pad, refusal = api.expand_pad((1360, 768), {"left": 384, "right": 384}, adds_canvas=False)
    assert refusal is None and pad["left"] == 384


def test_an_expand_too_wide_is_refused_before_it_is_queued(tmp_path, monkeypatch):
    from backend.api import image_edit_api as api
    client, queued = _edit_request(tmp_path, monkeypatch, None)
    monkeypatch.setattr(api, "_expand_adds_canvas", lambda: True)
    ask = {"mode": "expand", "image": "/api/outputs/edit_inputs/page_src_a.png"}

    res = client.post("/api/image-edit/run", json={**ask, "settings": {"unit": "percent", "left": 100, "right": 100}})
    assert res.status_code == 400 and "192 × 64 is too wide" in res.get_json()["error"]["message"]
    assert queued == []

    res = client.post("/api/image-edit/run", json={
        **ask, "settings": {"unit": "percent", "left": 50, "right": 50, "top": 50, "bottom": 50}})
    assert res.status_code == 202, res.get_json()
    assert queued[0]["request"]["settings"]["unit"] == "percent"


@pytest.fixture()
def crop_client(tmp_path, monkeypatch):
    """The page's routes on an empty outputs folder, with its run store there too."""
    from flask import Flask
    from backend.api import image_edit_api as api
    from backend.services import image_edit_runs as runs
    monkeypatch.setattr(api, "_outputs_dir", lambda: str(tmp_path))
    monkeypatch.setattr(runs, "_dir", lambda: str(tmp_path / "image_edit_runs"))
    monkeypatch.setattr(runs, "_loaded", False)
    runs._runs.clear()
    app = Flask(__name__)
    app.register_blueprint(api.image_edit_bp)
    yield app.test_client()
    runs._runs.clear()


def _quadrants(width, height):
    """A picture whose four quarters are red, green, blue and white."""
    picture = Image.new("RGB", (width, height), "white")
    picture.paste("red", (0, 0, width // 2, height // 2))
    picture.paste("lime", (width // 2, 0, width, height // 2))
    picture.paste("blue", (0, height // 2, width // 2, height))
    return picture


def _upload(client, picture, name="photo.png", **save):
    import io
    raw = io.BytesIO()
    picture.save(raw, "JPEG" if name.endswith("jpg") else "PNG", **save)
    raw.seek(0)
    res = client.post("/api/image-edit/uploads", data={"file": (raw, name)})
    assert res.status_code == 201, res.get_json()
    return res.get_json()["data"]


def test_a_crop_is_cut_from_the_full_size_photo(crop_client, tmp_path):
    photo = _upload(crop_client, _quadrants(4000, 3000))
    assert (photo["width"], photo["height"]) == (2048, 1536)
    assert (photo["full_width"], photo["full_height"]) == (4000, 3000)

    res = crop_client.post("/api/image-edit/crop", json={
        "image": photo["url"], "settings": {"x": 1000, "y": 0, "width": 3000, "height": 1500, "shape": "free"}})
    assert res.status_code == 201, res.get_json()
    run = res.get_json()["data"]["runs"][0]
    assert run["status"] == "done" and (run["result"]["width"], run["result"]["height"]) == (3000, 1500)
    with Image.open(tmp_path / "generated_images" / run["result"]["filename"]) as cut:
        assert cut.size == (3000, 1500)
        assert cut.getpixel((999, 0)) == (255, 0, 0) and cut.getpixel((1000, 0)) == (0, 255, 0)
    assert [r["id"] for r in crop_client.get("/api/image-edit/runs").get_json()["data"]["runs"]] == [run["id"]]

    # Opened for the next edit it is a copy the models take, and a crop of it is still full size.
    row = crop_client.post("/api/image-edit/faces", json={
        "image": run["result"]["image_url"], "check_faces": False}).get_json()["data"]
    assert (row["width"], row["height"], row["full_width"], row["full_height"]) == (2048, 1024, 3000, 1500)
    again = crop_client.post("/api/image-edit/crop", json={
        "image": row["url"], "settings": {"x": 0, "y": 0, "width": 2500, "height": 1000}})
    assert again.get_json()["data"]["runs"][0]["result"]["width"] == 2500


def test_a_sideways_phone_photo_is_cropped_as_it_is_seen(crop_client, tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x010F] = "PhoneMaker"
    photo = _upload(crop_client, _quadrants(3000, 2400), "photo.jpg", exif=exif, quality=95)
    assert (photo["full_width"], photo["full_height"]) == (2400, 3000)
    res = crop_client.post("/api/image-edit/crop", json={
        "image": photo["url"], "settings": {"x": 0, "y": 0, "width": 1200, "height": 1500}})
    name = res.get_json()["data"]["runs"][0]["result"]["filename"]
    raw = (tmp_path / "generated_images" / name).read_bytes()
    assert b"PhoneMaker" not in raw
    with Image.open(tmp_path / "generated_images" / name) as cut:
        red, green, blue = cut.convert("RGB").getpixel((600, 700))
        assert blue > 200 and red < 60 and green < 60


@pytest.mark.parametrize("area, says", [
    ({"x": 10, "y": 0, "width": 200, "height": 100}, "outside the photo"),
    ({"x": -1, "y": 0, "width": 100, "height": 100}, "outside the photo"),
    ({"x": 0, "y": 0, "width": 200, "height": 160}, "whole photo"),
    ({"x": 0, "y": 0, "width": 200, "height": 5}, "at least 16"),
    ({"x": 0, "y": 0, "width": 100}, "needs its left"),
    ({"x": 0, "y": 0, "width": "wide", "height": 5}, "not a number"),
])
def test_a_crop_that_cannot_be_cut_is_refused(crop_client, tmp_path, area, says):
    photo = _upload(crop_client, _quadrants(200, 160))
    res = crop_client.post("/api/image-edit/crop", json={"image": photo["url"], "settings": area})
    assert res.status_code == 400 and says in res.get_json()["error"]["message"]
    assert not (tmp_path / "generated_images").exists()


def test_a_crop_keeps_transparency_and_runs_again(crop_client, tmp_path):
    picture = Image.new("RGBA", (200, 160), (0, 0, 0, 0))
    picture.paste((255, 0, 0, 255), (50, 50, 100, 100))
    photo = _upload(crop_client, picture)
    res = crop_client.post("/api/image-edit/crop", json={
        "image": photo["url"], "settings": {"x": 40, "y": 40, "width": 80, "height": 80}})
    run = res.get_json()["data"]["runs"][0]
    with Image.open(tmp_path / "generated_images" / run["result"]["filename"]) as cut:
        assert cut.mode == "RGBA" and cut.getpixel((0, 0))[3] == 0 and cut.getpixel((20, 20)) == (255, 0, 0, 255)
    retried = crop_client.post(f"/api/image-edit/runs/{run['id']}/retry")
    assert retried.status_code == 202 and retried.get_json()["data"]["runs"][0]["result"]["width"] == 80


@pytest.mark.parametrize("how, size, corner", [
    ("left", (160, 200), (0, 255, 0)),      # the top right quarter comes to the top left
    ("right", (160, 200), (0, 0, 255)),
    ("mirror", (200, 160), (0, 255, 0)),
    ("flip", (200, 160), (0, 0, 255)),
])
def test_a_photo_is_turned_at_full_size_and_kept_as_a_new_picture(crop_client, tmp_path, how, size, corner):
    photo = _upload(crop_client, _quadrants(200, 160))
    res = crop_client.post("/api/image-edit/turn", json={"image": photo["url"], "settings": {"turn": how}})
    assert res.status_code == 201, res.get_json()
    run = res.get_json()["data"]["runs"][0]
    assert run["mode"] == "turn" and (run["result"]["width"], run["result"]["height"]) == size
    with Image.open(tmp_path / "generated_images" / run["result"]["filename"]) as made:
        assert made.size == size and made.convert("RGB").getpixel((2, 2)) == corner


def test_a_large_photo_stays_full_size_through_a_turn_and_a_crop(crop_client):
    from backend.api import image_edit_api as api
    photo = _upload(crop_client, _quadrants(4000, 3000))
    made = crop_client.post("/api/image-edit/turn", json={"image": photo["url"], "settings": {"turn": "left"}})
    row = crop_client.post("/api/image-edit/faces", json={
        "image": made.get_json()["data"]["runs"][0]["result"]["image_url"], "check_faces": False}).get_json()["data"]
    assert (row["width"], row["height"], row["full_width"], row["full_height"]) == (1536, 2048, 3000, 4000)
    with Image.open(api.full_size_picture(row["url"])) as full:
        assert full.size == (3000, 4000)


def test_a_turn_that_is_not_one_is_refused(crop_client):
    photo = _upload(crop_client, _quadrants(200, 160))
    res = crop_client.post("/api/image-edit/turn", json={"image": photo["url"], "settings": {"turn": "sideways"}})
    assert res.status_code == 400 and "left, right, mirror or flip" in res.get_json()["error"]["message"]


def test_crops_and_kept_originals_are_cleared_with_the_other_results():
    from backend.services.generation_history_service import OUTPUT_HISTORY
    names = {folder: pattern for _key, folder, pattern in OUTPUT_HISTORY}
    assert names["generated_images"].match("crop_20261231_120000_0a1b2c3d.png")
    assert names["generated_images"].match("turn_20261231_120000_0a1b2c3d.png")
    assert names["generated_images"].match("upscale_20261231_120000_0a1b2c3d.png")
    assert names["edit_inputs"].match("page_orig_0a1b2c3d4e5f.jpeg")


@pytest.fixture()
def upscaler(crop_client, tmp_path, monkeypatch):
    """The page's routes with an upscaling service that makes every pixel four by four, and no queue thread:
    ``upscaler.run(body)`` sends a request and, when it is taken, does the work of its job."""
    from types import SimpleNamespace
    from backend.api import upscaling_api
    from backend.services import image_edit_runs as runs, tool_jobs
    listing = {"downloaded": [{"name": "four", "scale": 4}], "available": [{"name": "later", "scale": 2, "size_mb": 9}],
               "default_model": "four", "request_default": "four",
               "face_enhance": {"name": "faces", "supported": True, "installed": False, "size_mb": 5}}
    state = SimpleNamespace(client=crop_client, listing=listing, sent=[], stop=False, stages=[])
    monkeypatch.setattr(upscaling_api, "models_listing", lambda: (listing, True))
    monkeypatch.setattr(upscaling_api, "start_policy", lambda: {"starts_on_job": True, "why_not": None})
    monkeypatch.setattr(upscaling_api, "_why_not_started", lambda: None)
    monkeypatch.setattr(upscaling_api, "_upscaling_up", lambda: True)
    monkeypatch.setattr(upscaling_api, "_gpu_turn", lambda model, **wait: __import__("contextlib").nullcontext())
    monkeypatch.setattr(tool_jobs, "stop_requested", lambda: state.stop)
    monkeypatch.setattr(tool_jobs, "note_stage", lambda stage, *a: state.stages.append(stage))

    def service(path, payload, timeout=None):
        state.sent.append(payload)
        # As the service reads a picture: three colors, the orientation tag ignored.
        picture = Image.open(payload["input_path"]).convert("RGB")
        times = int(payload.get("scale") or 4)
        picture.resize((picture.width * times, picture.height * times), Image.NEAREST).save(payload["output_path"])
        return {"status": "completed"}, 200

    monkeypatch.setattr(upscaling_api, "_proxy_post", service)
    monkeypatch.setattr(runs, "_start_worker", lambda app: None)
    runs._work.clear()
    runs._waiting.clear()

    def run(body):
        res = crop_client.post("/api/image-edit/run", json={"mode": "upscale", **body})
        if res.status_code != 202:
            return res, None
        record = res.get_json()["data"]["runs"][0]
        result = runs._work[record["id"]][1]()
        runs._runs[record["id"]].update(status="done", result=result.metadata)
        return record, result

    state.run = run
    yield state
    runs._work.clear()
    runs._waiting.clear()


def test_an_upscale_reads_the_photo_as_it_was_sent_and_comes_back_upright(upscaler, tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6
    _quadrants(600, 400).save(tmp_path / "phone.jpg", quality=95, exif=exif)
    sent = (tmp_path / "phone.jpg").read_bytes()
    with open(tmp_path / "phone.jpg", "rb") as f:
        photo = upscaler.client.post("/api/image-edit/uploads", data={"file": (f, "phone.jpg")}).get_json()["data"]
    assert (photo["full_width"], photo["full_height"]) == (400, 600)
    record, result = upscaler.run({"image": photo["url"], "name": "phone.jpg",
                                   "settings": {"model": "four", "scale": "", "sharpen": 0.3, "two_pass": False}})
    payload = upscaler.sent[0]
    with open(payload["input_path"], "rb") as f:
        assert f.read() == sent
    assert {k: payload.get(k) for k in ("model", "scale", "sharpen", "two_pass")} == {
        "model": "four", "scale": None, "sharpen": 0.3, "two_pass": None}
    assert (result.metadata["width"], result.metadata["height"]) == (1600, 2400)
    with Image.open(tmp_path / "generated_images" / result.metadata["filename"]) as made:
        # Turned right: what was bottom left is now top left.
        assert made.size == (1600, 2400) and made.getpixel((200, 200))[2] > 200 and made.getpixel((200, 200))[0] < 60
    assert record["request"]["name"] == "phone.jpg"


def test_a_plain_photo_keeps_the_file_the_upscaler_wrote(upscaler, tmp_path, monkeypatch):
    from backend.api import image_edit_api as api
    saved = []
    monkeypatch.setattr(api.os, "replace", lambda a, b: saved.append(b) or os.rename(a, b))
    photo = _upload(upscaler.client, _quadrants(300, 200))
    _record, result = upscaler.run({"image": photo["url"], "settings": {"scale": "3"}})
    assert result.metadata["width"] == 900 and not any("generated_images" in str(p) for p in saved)


def test_an_upscaled_cut_out_stays_transparent(upscaler, tmp_path):
    cut = _quadrants(60, 40).convert("RGBA")
    cut.putalpha(Image.linear_gradient("L").resize((60, 40)))
    photo = _upload(upscaler.client, cut)
    _record, result = upscaler.run({"image": photo["url"], "settings": {}})
    with Image.open(tmp_path / "generated_images" / result.metadata["filename"]) as made:
        assert made.mode == "RGBA" and made.size == (240, 160)
        assert made.getpixel((120, 2))[3] < 20 and made.getpixel((120, 157))[3] > 235


def test_a_large_upscale_is_edited_as_a_copy_and_both_go_with_it(upscaler, tmp_path):
    photo = _upload(upscaler.client, _quadrants(800, 500))
    record, result = upscaler.run({"image": photo["url"], "settings": {}})
    url = result.metadata["image_url"]
    shown = upscaler.client.post("/api/image-edit/faces", json={"image": url, "check_faces": False}).get_json()["data"]
    assert (shown["width"], shown["full_width"], shown["full_height"]) == (2048, 3200, 2000)
    small = upscaler.client.get("/api/image-edit/thumbnail", query_string={"image": url})
    assert small.status_code == 200 and small.mimetype == "image/webp"
    with Image.open(__import__("io").BytesIO(small.data)) as strip:
        assert max(strip.size) == 320
    inputs = set(os.listdir(tmp_path / "edit_inputs"))
    assert upscaler.client.delete(f"/api/image-edit/runs/{record['id']}").status_code == 200
    gone = inputs - set(os.listdir(tmp_path / "edit_inputs"))
    assert len(gone) == 2 and os.path.basename(shown["url"]) in gone
    assert not os.listdir(tmp_path / "generated_images")


def test_what_an_upscale_lacks_is_checked_at_the_press(upscaler, monkeypatch):
    from backend.utils import network_access as na
    upscaler.client.application.register_error_handler(na.NetworkAccessBlocked, na.error_response)
    photo = _upload(upscaler.client, _quadrants(300, 200))
    monkeypatch.setattr(na, "get_mode", lambda: "off")
    for settings in ({"model": "later"}, {"face_enhance": True}):
        res, _ = upscaler.run({"image": photo["url"], "settings": settings})
        assert res.status_code == 409 and res.get_json()["code"] == "network_access_off"
    assert upscaler.run({"image": photo["url"], "settings": {"model": "four"}})[1].success
    for settings, says in (({"model": "gone"}, "not on this install"), ({"scale": "5"}, "2x, 3x, 4x"),
                           ({"sharpen": 3}, "0 to 1"), ({"scale": "big"}, "not a number")):
        res, _ = upscaler.run({"image": photo["url"], "settings": settings})
        assert res.status_code == 400 and says in res.get_json()["error"]["message"]
    monkeypatch.setattr("backend.api.image_edit_api.UPSCALE_MAX_PIXELS", 300 * 200 * 16)
    res, _ = upscaler.run({"image": photo["url"], "settings": {"two_pass": True}})
    assert res.status_code == 400 and "4800 × 3200" in res.get_json()["error"]["message"]


def test_a_picture_stopped_while_the_upscaler_works_is_not_kept(upscaler, tmp_path, monkeypatch):
    from backend.api import upscaling_api
    from backend.services.gpu_resource_policy import RenderStopped
    photo = _upload(upscaler.client, _quadrants(900, 600))
    work = upscaling_api._proxy_post

    def stopped_meanwhile(*args, **kwargs):
        upscaler.stop = True
        return work(*args, **kwargs)

    monkeypatch.setattr(upscaling_api, "_proxy_post", stopped_meanwhile)
    with pytest.raises(RenderStopped):
        upscaler.run({"image": photo["url"], "settings": {}})
    assert upscaler.sent and not os.listdir(tmp_path / "generated_images")
