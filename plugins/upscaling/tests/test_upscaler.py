import numpy as np
import pytest
import torch
from service.upscaler import fit_long_edge, upscale_image, _pre_process, _post_process


def test_pre_process_shape():
    """Pre-process converts HWC numpy to NCHW float tensor."""
    img = np.random.randint(0, 255, (64, 64, 3), dtype=np.uint8)
    tensor = _pre_process(img, device="cpu", precision="fp32")
    assert tensor.shape == (1, 3, 64, 64)
    assert tensor.dtype.is_floating_point


def test_post_process_shape():
    """Post-process converts NCHW tensor back to HWC uint8 numpy."""
    import torch
    tensor = torch.rand(1, 3, 128, 128)
    img = _post_process(tensor)
    assert img.shape == (128, 128, 3)
    assert img.dtype == np.uint8


def test_post_process_clamps():
    """Post-process clamps values to 0-255."""
    import torch
    tensor = torch.tensor([[[[1.5, -0.5], [0.5, 0.0]]]])  # 1,1,2,2
    img = _post_process(tensor)
    assert img.max() <= 255
    assert img.min() >= 0


class _NearestX4:
    """A stand-in 4x model: nearest-neighbour, no weights, CPU."""

    def __call__(self, tensor):
        import torch.nn.functional as F
        return F.interpolate(tensor, scale_factor=4, mode="nearest")


@pytest.mark.parametrize("size, long_edge, expected", [
    ((1920, 1080), 3840, (3840, 2160)),
    ((1080, 1920), 3840, (2160, 3840)),
    ((1920, 1080), 7680, (7680, 4320)),
    ((512, 512), 3840, (3840, 3840)),
    ((1366, 768), 3840, (3840, 2159)),
])
def test_fit_long_edge_keeps_the_aspect(size, long_edge, expected):
    assert fit_long_edge(*size, long_edge) == expected


def _upscale(img, **kwargs):
    return upscale_image(img, _NearestX4(), 4, device="cpu", precision="fp32", sharpen=0.0, **kwargs)


def test_target_size_is_the_output_size():
    img = np.random.randint(0, 255, (27, 48, 3), dtype=np.uint8)
    out = _upscale(img, target_size=(3840, 2160))
    assert out.shape == (2160, 3840, 3)


def test_target_size_wins_over_outscale():
    img = np.random.randint(0, 255, (27, 48, 3), dtype=np.uint8)
    out = _upscale(img, outscale=2.0, target_size=(320, 180))
    assert out.shape == (180, 320, 3)


def test_without_a_target_the_scale_decides():
    img = np.random.randint(0, 255, (27, 48, 3), dtype=np.uint8)
    assert _upscale(img).shape == (108, 192, 3)
    assert _upscale(img, outscale=2.0).shape == (54, 96, 3)


class _Uneven(_NearestX4):
    """Values between and outside the 256 steps, so rounding and clamping both count."""

    def __call__(self, tensor):
        return super().__call__(tensor) * 1.0371 - 0.0113


@pytest.mark.parametrize("two_pass", [False, True])
@pytest.mark.parametrize("outscale", [None, 3.0])
def test_a_large_result_has_the_pixels_a_small_one_has(monkeypatch, two_pass, outscale):
    """Put together in main memory a tile at a time, or whole on the GPU: the same picture."""
    from service import upscaler
    img = np.random.default_rng(7).integers(0, 255, (37, 53, 3), dtype=np.uint8)
    ask = {"device": "cpu", "precision": "bf16", "tile_size": 16, "sharpen": 0.3, "two_pass": two_pass, "outscale": outscale}
    whole = upscale_image(img, _Uneven(), 4, **ask)
    for most in (0, 37 * 53 * 16):
        monkeypatch.setattr(upscaler, "GPU_OUTPUT_PIXELS", most)
        assert np.array_equal(upscale_image(img, _Uneven(), 4, **ask), whole)


def test_a_large_result_that_is_no_picture_is_refused(monkeypatch):
    from service import upscaler
    monkeypatch.setattr(upscaler, "GPU_OUTPUT_PIXELS", 0)
    grey = np.full((40, 40, 3), 120, dtype=np.uint8)
    for factor in (float("nan"), 0.0):
        with pytest.raises(upscaler.UnusableOutputError):
            upscale_image(grey, _Scaled(factor), 4, tile_size=16, device="cpu", precision="fp32")


class _Scaled(torch.nn.Module):
    """A 4x "model" whose output is its nearest-neighbour upscale times ``factor``."""

    def __init__(self, factor):
        super().__init__()
        self.factor = factor

    def forward(self, x):
        return torch.nn.functional.interpolate(x, scale_factor=4) * self.factor


def test_nan_or_black_model_output_is_refused():
    from service.upscaler import UnusableOutputError

    grey = np.full((8, 8, 3), 120, dtype=np.uint8)
    for factor in (float("nan"), 0.0):
        with pytest.raises(UnusableOutputError):
            upscale_image(grey, _Scaled(factor), 4, device="cpu", precision="fp32")


def test_dark_and_black_inputs_still_upscale():
    for value in (0, 12):
        frame = np.full((8, 8, 3), value, dtype=np.uint8)
        out = upscale_image(frame, _Scaled(1.0), 4, device="cpu", precision="fp32", sharpen=0)
        assert out.shape == (32, 32, 3)
        assert int(out.max()) == value


def test_gfpgan_installed_while_the_service_runs_is_found_without_a_restart(monkeypatch):
    """An absent gfpgan is looked for again once it is on disk; a gfpgan that
    is there and broken is tried once."""
    import sys
    import types
    from service import upscaler

    monkeypatch.setattr(upscaler, "_gfpgan_import_error", None)
    monkeypatch.setattr(upscaler, "_gfpgan_was_absent", False)
    monkeypatch.setattr(upscaler, "_gfpgan_on_disk", lambda: False)
    monkeypatch.setitem(sys.modules, "gfpgan", None)  # import raises ModuleNotFoundError
    assert upscaler.face_enhance_supported() is False

    installed = types.ModuleType("gfpgan")
    installed.GFPGANer = object
    monkeypatch.setitem(sys.modules, "gfpgan", installed)
    assert upscaler.face_enhance_supported() is False  # not on disk yet: not tried again
    monkeypatch.setattr(upscaler, "_gfpgan_on_disk", lambda: True)
    assert upscaler.face_enhance_supported() is True
    assert upscaler.face_enhance_unavailable_message() is None or "gfpgan" not in upscaler.face_enhance_unavailable_message()


def test_gfpgan_import_gets_the_torchvision_name_basicsr_expects(monkeypatch):
    # basicsr imports torchvision.transforms.functional_tensor, which current
    # torchvision no longer has; without the alias gfpgan never loads here.
    import sys
    import types

    from service import upscaler

    monkeypatch.setattr(upscaler, "_gfpgan_import_error", None)
    monkeypatch.setattr(upscaler, "_gfpgan_was_absent", False)
    monkeypatch.delitem(sys.modules, "torchvision.transforms.functional_tensor", raising=False)
    installed = types.ModuleType("gfpgan")
    installed.GFPGANer = object
    monkeypatch.setitem(sys.modules, "gfpgan", installed)

    assert upscaler._gfpganer_class() is object
    assert "torchvision.transforms.functional_tensor" in sys.modules


def test_a_face_in_a_large_picture_is_laid_back_where_it_was(monkeypatch):
    """The pixels facexlib's own way gives, found in a smaller copy and laid back in the face's surroundings."""
    from service import upscaler

    class Helper:
        """facexlib's FaceRestoreHelper, as far as a picture passes through it."""
        seen = None

        def get_face_landmarks_5(self, resize=None, **_kw):
            Helper.seen = resize

        def paste_faces_to_input_image(self, save_path=None, upsample_img=None):
            import cv2
            out = self.input_img.astype(np.float64)
            for face, place in zip(self.restored_faces, self.inverse_affine_matrices):
                size = (self.input_img.shape[1], self.input_img.shape[0])
                mask = cv2.warpAffine(np.ones(face.shape[:2]), place, size)[:, :, None]
                out = mask * cv2.warpAffine(face, place, size) + (1 - mask) * out
            return out.astype(np.uint8)

    rng = np.random.default_rng(3)
    helper = upscaler._helper_for_large_pictures(Helper)()
    picture = rng.integers(0, 255, (300, 400, 3), dtype=np.uint8)
    faces = [rng.integers(0, 255, (64, 64, 3), dtype=np.uint8) for _ in range(2)]
    # One turned a little in the middle, one half out of the picture.
    places = [np.array([[0.9, -0.2, 150.0], [0.2, 0.9, 90.0]]), np.array([[1.0, 0.0, -30.0], [0.0, 1.0, 270.0]])]
    results = []
    monkeypatch.setattr(upscaler, "FACE_SEARCH_PIXELS", 30000)
    for most in (10**9, 30000):
        monkeypatch.setattr(upscaler, "GPU_OUTPUT_PIXELS", most)
        helper.input_img, helper.restored_faces, helper.inverse_affine_matrices = picture.copy(), faces, [p.copy() for p in places]
        helper.get_face_landmarks_5(eye_dist_threshold=5)
        results.append((Helper.seen, helper.paste_faces_to_input_image().astype(int)))
    (whole_size, whole), (small_size, near) = results
    assert whole_size is None and small_size == 150
    # OpenCV places a pixel to 1/32, which on noise is up to 8 of 255.
    assert np.abs(whole - near).max() <= 8 and (whole != picture).any()
