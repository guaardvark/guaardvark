"""The keyframe-pinning ComfyUI node: where a pin lands in the mask, and how a
strength below 1 is written. ComfyUI itself is stood in for; torch is real."""
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

torch = pytest.importorskip("torch")
np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")

NODE = Path(__file__).resolve().parents[2] / "plugins/comfyui/guaardvark_nodes/guaardvark_wan_keyframes.py"
W, H, SCALE = 64, 32, 8


class FakeVAE:
    """Records what it is asked to encode; latents are zeros of the right shape."""
    latent_channels = 16

    def __init__(self):
        self.seen = None

    def spacial_compression_encode(self):
        return SCALE

    def encode(self, pixels):
        self.seen = pixels.clone()
        return torch.zeros(1, self.latent_channels, (pixels.shape[0] - 1) // 4 + 1, H // SCALE, W // SCALE)

    def encode_tiled(self, pixels, **_):
        return self.encode(pixels)


@pytest.fixture()
def node(monkeypatch, tmp_path):
    for i, level in enumerate((255, 128, 64, 32)):
        Image.fromarray(np.full((H, W, 3), level, np.uint8)).save(tmp_path / f"k{i}.png")

    def module(name, **attrs):
        mod = ModuleType(name)
        for key, value in attrs.items():
            setattr(mod, key, value)
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    utils = module("comfy.utils", common_upscale=lambda samples, width, height, method, crop: samples)
    management = module("comfy.model_management", intermediate_device=lambda: "cpu", soft_empty_cache=lambda: None)
    module("comfy", utils=utils, model_management=management)
    module("folder_paths", get_annotated_filepath=lambda name: str(tmp_path / name))
    module("node_helpers", conditioning_set_values=lambda cond, values: [[c[0], {**c[1], **values}] for c in cond])
    spec = importlib.util.spec_from_file_location("guaardvark_wan_keyframes_under_test", NODE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(node, rows, length=17, **extra):
    vae = FakeVAE()
    cond = [["text", {}]]
    positive, negative, latent = node.GuaardvarkWanKeyframesToVideo().execute(
        cond, cond, vae, W, H, length, 1, json.dumps(rows), **extra)
    mask = positive[0][1]["concat_mask"]
    assert negative[0][1]["concat_mask"] is mask
    steps = (length - 1) // 4 + 1
    assert mask.shape == (1, 4, steps, H // SCALE, W // SCALE) and latent["samples"].shape[2] == steps
    # mask[step][slot]: one value per pixel frame, four to a latent step.
    return mask[0, :, :, 0, 0].T, vae.seen


def test_hard_pins_write_the_mask_the_node_always_wrote(node):
    mask, seen = _run(node, [{"image": "k0.png", "frame": 0}, {"image": "k1.png", "frame": 8},
                             {"image": "k2.png", "frame": -1}])
    want = torch.ones(5, 4)
    want[0] = 0.0          # frame 0 fills the first step
    want[2, 3] = 0.0       # frame 8 closes step 2
    want[4, 3] = 0.0       # frame 16 closes step 4
    assert torch.equal(mask, want)
    assert torch.allclose(seen[8], torch.full((H, W, 3), 128 / 255)) and torch.allclose(seen[7], torch.full((H, W, 3), 0.5))


def test_a_strength_below_one_leaves_that_share_of_the_mask(node):
    mask, seen = _run(node, [{"image": "k0.png", "frame": 0}, {"image": "k1.png", "frame": 8, "strength": 0.6},
                             {"image": "k2.png", "frame": 16, "strength": 1.0}])
    assert mask[2, 3].item() == pytest.approx(0.4) and mask[4, 3].item() == 0.0
    assert torch.equal(mask[2, :3], torch.ones(3))
    assert torch.allclose(seen[8], torch.full((H, W, 3), 128 / 255))   # the picture is still given


def test_lead_frames_fill_the_keyframes_latent_step(node):
    rows = [{"image": "k0.png", "frame": 0}] + [
        {"image": "k3.png", "frame": 8 - d, "strength": round(0.75 ** d, 4)} for d in (3, 2, 1)
    ] + [{"image": "k1.png", "frame": 8}]
    mask, _ = _run(node, rows)
    assert mask[2].tolist() == pytest.approx([1 - 0.75 ** 3, 1 - 0.75 ** 2, 0.25, 0.0], abs=1e-4)
    assert torch.equal(mask[1], torch.ones(4))


def test_strength_zero_drops_the_row_and_soft_pins_off_pins_hard(node):
    mask, seen = _run(node, [{"image": "k0.png", "frame": 0}, {"image": "k1.png", "frame": 8, "strength": 0.0}])
    assert torch.equal(mask[2], torch.ones(4)) and torch.allclose(seen[8], torch.full((H, W, 3), 0.5))
    mask, _ = _run(node, [{"image": "k0.png", "frame": 0}, {"image": "k1.png", "frame": 8, "strength": 0.3}],
                   soft_pins=False)
    assert mask[2, 3].item() == 0.0


def test_bad_rows_are_refused(node):
    with pytest.raises(ValueError, match="outside 0 to 1"):
        _run(node, [{"image": "k0.png", "frame": 0}, {"image": "k1.png", "frame": 8, "strength": 1.2}])
    with pytest.raises(ValueError, match="same frame"):
        _run(node, [{"image": "k0.png", "frame": 16}, {"image": "k1.png", "frame": -1}])
    with pytest.raises(ValueError, match="at least one"):
        _run(node, [{"image": "k0.png", "frame": 4, "strength": 0}])
    assert node.parse_pins('[{"image": "b", "frame": -1, "strength": 0.5}, {"image": "a", "frame": 0}]', 17) == \
        [("a", 0, 1.0), ("b", 16, 0.5)]


def test_soft_pins_is_declared_optional(node):
    types = node.GuaardvarkWanKeyframesToVideo.INPUT_TYPES()
    assert "soft_pins" in types["optional"] and "soft_pins" not in types["required"]
    # The snapshot the graph contract tests read lists the same inputs.
    snapshot = json.loads((Path(__file__).resolve().parent / "fixtures/comfyui_object_info.json").read_text())
    listed = snapshot["nodes"]["GuaardvarkWanKeyframesToVideo"]["input"]
    assert set(listed["required"]) == set(types["required"]) and set(listed["optional"]) == set(types["optional"])
