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


def test_an_outpaint_ignores_a_painted_area():
    wf = ComfyUIImageGenerator()._build_qwen_edit_workflow(
        src_names=["a.png"], instruction="wider", steps=20, cfg=2.5, seed=1,
        pad={"left": 64, "right": 64}, mask={"noise": "n.png", "blend": "b.png"},
    )
    assert "composite" not in wf and "masked" not in wf
    assert wf["save"]["inputs"]["images"] == ["out_scale", 0]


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
