"""Qwen-Image-Edit and PuLID-FLUX Comfy graphs — class types and sampler floor."""
import pytest

try:
    from backend.services.comfyui_image_generator import (
        ComfyUIImageGenerator,
        QWEN_EDIT_MIN_STEPS,
    )
except Exception:  # pragma: no cover
    pytest.skip("Backend modules not available", allow_module_level=True)


def _types(wf: dict) -> set[str]:
    return {node.get("class_type") for node in wf.values()}


def test_qwen_edit_workflow_official_nodes_and_min_steps():
    gen = ComfyUIImageGenerator()
    wf = gen._build_qwen_edit_workflow(
        src_names=["face.png"], instruction="make it night",
        steps=4, cfg=2.5, seed=1,
    )
    types = _types(wf)
    assert "UNETLoader" in types
    assert "CLIPLoader" in types
    assert wf["clip"]["inputs"]["type"] == "qwen_image"
    assert "TextEncodeQwenImageEditPlus" in types
    assert "CFGNorm" in types
    assert "ModelSamplingAuraFlow" in types
    assert "ImagePadForOutpaint" not in types
    assert wf["sampler"]["inputs"]["steps"] == QWEN_EDIT_MIN_STEPS
    assert wf["sampler"]["inputs"]["steps"] >= 20
    assert "image2" not in wf["pos"]["inputs"]


def test_qwen_edit_workflow_takes_two_more_references():
    wf = ComfyUIImageGenerator()._build_qwen_edit_workflow(
        src_names=["a.png", "b.png", "c.png"], instruction="dress them like this", steps=20, cfg=2.5, seed=1)
    assert wf["pos"]["inputs"]["image2"] == ["load2", 0]
    assert wf["pos"]["inputs"]["image3"] == ["load3", 0]


def test_qwen_outpaint_workflow_shows_the_model_a_reference_at_its_own_size():
    wf = ComfyUIImageGenerator()._build_qwen_outpaint_workflow(
        canvas="canvas.png", mask="mask.png", photo="photo.png", reference="ref.png",
        instruction="continue the forest", steps=16, cfg=2.5, seed=7, denoise=0.6)
    # No scaling node and no VAE on the text encoder: either would change the reference's size.
    assert not _types(wf) & {"FluxKontextImageScale", "ImageScaleToTotalPixels", "ImagePadForOutpaint"}
    assert "vae" not in wf["pos"]["inputs"] and wf["pos"]["inputs"]["image1"] == ["photo", 0]
    assert wf["pos_ref"]["class_type"] == wf["neg_ref"]["class_type"] == "ReferenceLatent"
    assert wf["encode_ref"]["inputs"]["pixels"] == ["reference", 0]
    # Only the masked margins are sampled, on a soft mask.
    sampler = wf["sampler"]["inputs"]
    assert sampler["latent_image"] == ["masked", 0] and wf["masked"]["inputs"]["mask"] == ["mask", 0]
    assert sampler["model"] == ["soft", 0] and wf["soft"]["class_type"] == "DifferentialDiffusion"
    assert (sampler["steps"], sampler["seed"], sampler["denoise"]) == (16, 7, 0.6)


@pytest.fixture
def outpaint(monkeypatch, tmp_path):
    """Run an outpaint with ComfyUI replaced: ``meets`` names the seeds whose margins go on from the photo."""
    import contextlib
    from PIL import Image
    photo = Image.new("RGB", (400, 300), (210, 205, 200))
    photo.paste((40, 60, 110), (150, 0, 250, 300))
    path = tmp_path / "photo.png"
    photo.save(path)
    asked = []
    gen = ComfyUIImageGenerator

    def run(meets, meets_without_words=(), **kwargs):
        def render(self, workflow, output_path, *, timeout, should_stop=None):
            sampler = workflow["sampler"]["inputs"]
            asked.append({**sampler, "text": workflow["pos"]["inputs"]["prompt"]})
            painted = sent[workflow["canvas"]["inputs"]["image"]].copy()
            plain = workflow["pos"]["inputs"]["prompt"].endswith("unchanged.")
            if sampler["seed"] not in meets and not (plain and sampler["seed"] in meets_without_words):
                y = round(painted.height * 300 / 500)
                moved = painted.crop((0, y, painted.width, painted.height))
                painted.paste((210, 205, 200), (0, y, painted.width, painted.height))
                painted.paste(moved, (round(painted.width * 0.15), y))
            painted.save(output_path)
            return output_path

        sent = {}

        def upload(self, source):
            name = f"up{len(sent)}.png"
            with Image.open(source) as picture:
                sent[name] = picture.convert("RGB")
            return name

        monkeypatch.setattr(gen, "qwen_edit_installed", lambda self: True)
        monkeypatch.setattr(gen, "_require_up", lambda self, message: None)
        monkeypatch.setattr(gen, "_edit_gpu_session", staticmethod(lambda op_id, gpu_wait, **kw: contextlib.nullcontext()))
        monkeypatch.setattr(gen, "_upload_image_to_comfyui", upload)
        monkeypatch.setattr(gen, "_render_edit_graph", render)
        made = gen()
        out = tmp_path / "out.png"
        made.edit_image_qwen(image_paths=[str(path)], output_path=str(out), pad={"bottom": 200},
                             **{"instruction": "", "seed": 5, **kwargs})
        return made, Image.open(out), asked, photo

    return run


def test_an_outpaint_drafts_until_one_meets_the_photo_then_finishes_it(outpaint):
    made, picture, asked, photo = outpaint(meets={7})
    assert [a["seed"] for a in asked] == [5, 6, 7, 7]
    assert [a["denoise"] for a in asked] == [1.0, 1.0, 1.0, 0.6]
    assert [a["steps"] for a in asked] == [12, 12, 12, 16]
    assert made.last_join < 1.5 and made.last_steps == QWEN_EDIT_MIN_STEPS
    assert picture.size == (400, 500)
    assert list(picture.crop((0, 0, 400, 280)).tobytes()) == list(photo.crop((0, 0, 400, 280)).tobytes())


def test_an_outpaint_keeps_the_best_draft_when_none_meets_the_photo(outpaint):
    made, _picture, asked, _photo = outpaint(meets=set())
    assert len(asked) == 5 and made.last_join > 2.5
    assert asked[-1]["seed"] in (5, 6, 7, 8)


def test_words_the_photo_leaves_no_room_for_are_left_out_and_reported(outpaint):
    made, _picture, asked, _photo = outpaint(meets=set(), meets_without_words={6}, instruction="brown boots")
    assert [("Brown boots." in a["text"]) for a in asked] == [True] * 4 + [False] * 3
    assert [a["seed"] for a in asked] == [5, 6, 7, 8, 5, 6, 6]
    assert made.last_words_left_out and made.last_join < 1.5


def test_an_outpaint_ignores_a_painted_area_and_adds_the_persons_words(outpaint):
    _made, _picture, asked, _photo = outpaint(meets={5}, instruction="tall grass", mask={"noise": "n.png", "blend": "b.png"})
    assert len(asked) == 2
    assert asked[0]["text"].startswith("Expand the image") and asked[0]["text"].endswith("unchanged. Tall grass.")
    assert not _made.last_words_left_out


def test_qwen_edit_workflow_samples_the_whole_image():
    gen = ComfyUIImageGenerator()
    wf = gen._build_qwen_edit_workflow(src_names=["a.png"], instruction="make it night",
                                       steps=20, cfg=2.5, seed=1)
    assert wf["sampler"]["inputs"]["latent_image"] == ["encode", 0]
    assert wf["pos"]["inputs"]["image1"] == ["scale", 0]
    # An edit keeps the source's shape while it is sampled and comes back the
    # source's own size.
    assert wf["scale"]["class_type"] == "ImageScaleToTotalPixels"
    assert wf["out_scale"]["inputs"]["crop"] == "disabled"
    assert wf["out_size"]["inputs"]["image"] == ["load1", 0]
    assert wf["out_scale"]["inputs"]["image"] == ["vae", 0]
    assert wf["save"]["inputs"]["images"] == ["out_scale", 0]


def test_pulid_workflow_has_apply_node():
    gen = ComfyUIImageGenerator()
    wf = gen._build_pulid_workflow(
        src_image_name="face.png", prompt="a 1940s detective in the rain",
        width=768, height=1024, steps=4, seed=1,
    )
    types = _types(wf)
    assert "ApplyPulidFlux" in types
    assert "PulidFluxModelLoader" in types
    assert "PulidFluxInsightFaceLoader" in types
    assert wf["apply"]["inputs"]["unique_id"] == "pulid_apply"
    assert wf["sampler"]["inputs"]["steps"] >= 20
