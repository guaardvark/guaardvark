"""Image inputs reach the upscaler as 8-bit, 3-channel BGR, orientation as stored."""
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
