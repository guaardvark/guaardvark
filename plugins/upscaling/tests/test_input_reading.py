"""Image inputs reach the upscaler as 8-bit, 3-channel BGR, orientation as stored, and come back as they are seen."""
from contextlib import contextmanager

import numpy as np
import pytest
from fastapi.testclient import TestClient

import torch
if not torch.cuda.is_available():
    torch.cuda.is_available = lambda: False

import cv2
from PIL import Image

import service.app as app_module
from service.auth import auth_token

AUTH_HEADER = {"Authorization": f"Bearer {auth_token()}"}


class _StandInManager:
    """Stands in for the model manager: no weights, scale 2."""
    scale = 2
    current_precision = "fp32"

    def get_model(self):
        return object()

    def unload(self):
        pass


@pytest.fixture
def seen(monkeypatch, tmp_path):
    """Stand in for the model so the test sees exactly what the endpoint read.
    Sources and results sit under tmp_path, made the output folder so
    service/write_scope.py lets the endpoint read and write there."""
    monkeypatch.setenv("GUAARDVARK_OUTPUT_DIR", str(tmp_path))
    got = []

    def fake_upscale(img, *args, **kwargs):
        got.append(img)
        return img

    monkeypatch.setattr(app_module, "_require_installed", lambda name: name or "stand-in")
    monkeypatch.setattr(app_module, "_sync_model", lambda name: name or "stand-in")
    monkeypatch.setattr(app_module, "upscale_image", fake_upscale)
    return got


@contextmanager
def _service(monkeypatch):
    """The running service. Its start builds the real model manager, so the
    stand-in goes in once it has started."""
    with TestClient(app_module.app, base_url="http://127.0.0.1:8202") as client:
        monkeypatch.setattr(app_module, "_model_manager", _StandInManager())
        yield client


def _inputs(tmp_path):
    cv2.imwrite(str(tmp_path / "gray8.png"), np.full((8, 8), 200, np.uint8))
    cv2.imwrite(str(tmp_path / "rgb16.png"), np.full((8, 8, 3), 513, np.uint16))
    exif = Image.Exif()
    exif[0x0112] = 6  # "rotate 90 CW to display", as phone portraits carry
    Image.new("RGB", (40, 20), (10, 20, 30)).save(tmp_path / "exif6.jpg", exif=exif)
    return {"gray8.png": (8, 8, 3), "rgb16.png": (8, 8, 3), "exif6.jpg": (20, 40, 3)}


def test_upscale_image_reads_8bit_colour_as_stored(tmp_path, seen, monkeypatch):
    expected = _inputs(tmp_path)
    with _service(monkeypatch) as client:
        for name, shape in expected.items():
            resp = client.post(
                "/upscale/image",
                json={"input_path": str(tmp_path / name), "output_path": str(tmp_path / f"out-{name}.png")},
                headers=AUTH_HEADER,
            )
            assert resp.status_code == 200, (name, resp.text)
            assert seen[-1].shape == shape and seen[-1].dtype == np.uint8, name
    # 513 in 16 bits is 2 in 8 bits; a uint8 cast would have wrapped it to 1.
    assert seen[1].flat[0] == 2


def test_upload_decodes_8bit_colour_as_stored(tmp_path, seen, monkeypatch):
    expected = _inputs(tmp_path)
    with _service(monkeypatch) as client:
        for name, shape in expected.items():
            resp = client.post(
                "/upscale/image/upload",
                files={"file": (name, (tmp_path / name).read_bytes())},
                headers=AUTH_HEADER,
            )
            assert resp.status_code == 200, (name, resp.text)
            assert seen[-1].shape == shape and seen[-1].dtype == np.uint8, name


def _phone_photo(orientation):
    """A picture whose stored pixels are turned the way ``orientation`` says, and how it is seen."""
    seen = Image.new("RGB", (40, 24), "white")
    seen.paste("red", (0, 0, 20, 12))
    seen.paste("blue", (20, 12, 40, 24))
    undo = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180, 4: Image.Transpose.FLIP_TOP_BOTTOM,
            5: Image.Transpose.TRANSPOSE, 6: Image.Transpose.ROTATE_90, 7: Image.Transpose.TRANSVERSE,
            8: Image.Transpose.ROTATE_270}
    exif = Image.Exif()
    exif[0x0112] = orientation
    stored = seen.transpose(undo[orientation]) if orientation in undo else seen
    return stored, exif, np.asarray(seen)


@pytest.mark.parametrize("orientation", range(1, 9))
def test_a_phone_photo_comes_back_upright(tmp_path, seen, monkeypatch, orientation):
    stored, exif, expected = _phone_photo(orientation)
    stored.save(tmp_path / "phone.png", exif=exif)
    with _service(monkeypatch) as client:
        one = client.post("/upscale/image", headers=AUTH_HEADER,
                          json={"input_path": str(tmp_path / "phone.png"), "output_path": str(tmp_path / "one.png")})
        sent = client.post("/upscale/image/upload", headers=AUTH_HEADER,
                           files={"file": ("phone.png", (tmp_path / "phone.png").read_bytes())})
    assert one.status_code == sent.status_code == 200
    (tmp_path / "sent.png").write_bytes(sent.content)
    for name in ("one.png", "sent.png"):
        assert np.array_equal(np.asarray(Image.open(tmp_path / name).convert("RGB")), expected), name


def test_a_pile_comes_back_upright_and_as_transparent_as_it_was(tmp_path, seen, monkeypatch):
    """The job several pictures at once run as."""
    import threading
    stored, exif, expected = _phone_photo(6)
    stored.save(tmp_path / "phone.png", exif=exif)
    cut = Image.new("RGBA", (30, 20), (10, 200, 30, 255))
    cut.paste((0, 0, 0, 0), (0, 0, 15, 20))
    cut.save(tmp_path / "cut.png")
    Image.new("RGBA", (8, 8), (1, 2, 3, 255)).save(tmp_path / "solid.png")
    with _service(monkeypatch):
        monkeypatch.setattr(app_module, "_claim_job_model", lambda name: (object(), 2))
        names = ("phone", "cut", "solid")
        job = app_module._job_manager.create_job(input_path="x", output_path=str(tmp_path), model="m", scale=0)
        app_module._run_image_batch_job(job["job_id"], [str(tmp_path / f"{n}.png") for n in names], str(tmp_path), "m",
                                        None, 0.0, 0.0, False, False, "up", threading.Event())
        phone, cut_out, solid = (Image.open(tmp_path / f"{n}_up.png") for n in names)
        assert np.array_equal(np.asarray(phone), expected)
        assert cut_out.mode == "RGBA" and cut_out.getpixel((3, 10))[3] == 0 and cut_out.getpixel((25, 10)) == (10, 200, 30, 255)
        # Nothing to see through: three colors, as before.
        assert solid.mode == "RGB"
