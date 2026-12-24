"""What the mouth painter asks the stills painter for. _paint is a stand-in that records its call (it is
an image model on the GPU); nothing here shows that a mouth is painted (the proof does)."""
import pytest
from PIL import Image

from backend.services import comfyui_image_generator as cig, long_shot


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


def test_the_picture_is_described_from_the_takes_own_words_or_not_at_all(tmp_path, monkeypatch):
    root = tmp_path / "takes"
    root.mkdir()
    monkeypatch.setattr(long_shot, "root_dir", lambda: root)
    picture = tmp_path / "p.png"
    Image.new("RGB", (64, 64), (40, 90, 160)).save(picture)
    p = long_shot.create(title="Walk", pictures=[str(picture)] * 2)
    assert long_shot.mouth_scene(p, 0) == ""
    key = p["plan"]["keyframes"][1]
    key["seen"] = {"path": key["path"], "text": "A hiker in a gray hood at dusk in falling snow"}
    p["plan"]["look"] = "soft cold light, film grain"
    assert long_shot.mouth_scene(p, 1) == "A hiker in a gray hood at dusk in falling snow, soft cold light, film grain"
    assert long_shot.mouth_scene(p, 0) == "soft cold light, film grain"


def test_a_painter_that_is_not_installed_says_what_to_install(monkeypatch):
    monkeypatch.setattr(cig.ComfyUIImageGenerator, "_registry_installed", lambda self, model: False)
    assert long_shot.mouth_painter_problem() == ("The mouth pass paints its shapes with MOSS-Image, which is not installed. "
                                                 "Install it under Models.")
    monkeypatch.setattr(cig.ComfyUIImageGenerator, "_registry_installed", lambda self, model: True)
    assert long_shot.mouth_painter_problem() is None
