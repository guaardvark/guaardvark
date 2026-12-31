"""What the mouth painter asks the stills painter for. _paint is a stand-in that records its call (it is
an image model on the GPU); nothing here shows that a mouth is painted (the proof does)."""
import pytest
from PIL import Image

from backend.services import comfyui_image_generator as cig, long_shot, mouth_pass


@pytest.fixture()
def painted(monkeypatch):
    calls = []

    def paint(canvas, mask, prompt, out, seed, size, work, loras=None):
        calls.append({"canvas": canvas.size, "mask": mask.size, "prompt": prompt, "seed": seed, "size": size, "loras": loras})
        canvas.save(out)
        return out

    monkeypatch.setattr(long_shot, "_paint", paint)
    return calls


def test_a_shape_is_painted_through_the_mask_with_the_picture_described_first(painted, tmp_path):
    key, mask = tmp_path / "key.png", tmp_path / "mask.png"
    Image.new("RGB", (960, 960), (120, 90, 80)).save(key)
    Image.new("L", (960, 960), 255).save(mask)
    out = long_shot.paint_mouth_shape(str(key), str(mask), "OO", str(tmp_path / "OO.png"), 7,
                                      scene="A hiker in a gray hood at dusk", settings=long_shot.default_settings())
    call = painted[0]
    assert out.endswith("OO.png") and call["seed"] == 7 and call["size"] == (960, 960) == call["canvas"] == call["mask"]
    assert call["prompt"].startswith("A hiker in a gray hood at dusk") and "small circle" in call["prompt"] and not call["loras"]


def test_a_shape_is_painted_with_the_neutral_face_description_unless_one_is_given(painted, tmp_path):
    key, mask = tmp_path / "key.png", tmp_path / "mask.png"
    Image.new("RGB", (960, 960), (120, 90, 80)).save(key)
    Image.new("L", (960, 960), 255).save(mask)
    long_shot.paint_mouth_shape(str(key), str(mask), "AH", str(tmp_path / "AH.png"), 7, settings=long_shot.default_settings())
    assert painted[0]["prompt"].startswith(mouth_pass.SCENE_FALLBACK)


def test_a_painter_that_is_not_installed_says_what_to_install(monkeypatch):
    monkeypatch.setattr(cig.ComfyUIImageGenerator, "_registry_installed", lambda self, model: False)
    assert long_shot.mouth_painter_problem() == ("The mouth pass paints its shapes with MOSS-Image, which is not installed. "
                                                 "Install it under Models.")
    monkeypatch.setattr(cig.ComfyUIImageGenerator, "_registry_installed", lambda self, model: True)
    assert long_shot.mouth_painter_problem() is None
