"""Batch admission prices Z-Image on ComfyUI by ComfyUI's RAM, not the offline pipeline's.

With GUAARDVARK_ZIMAGE_USE_COMFYUI=1 a Z-Image still renders in ComfyUI, so the
offline Diffusers pipeline (ram_gb 21.0) is never loaded. Asking for that RAM left
a 28 GB machine waiting 600 s for memory the render did not use (#543).
"""
import pytest

from backend.services.batch_image_generator import BatchImageGenerator, BatchImageRequest, BatchPrompt
from backend.services.image_render_limits import limits_for
from backend.services.offline_image_generator import OfflineImageGenerator


@pytest.fixture(autouse=True)
def _unknown_card(monkeypatch):
    monkeypatch.setattr(OfflineImageGenerator, "_cuda_total_vram_gb", lambda self: 0.0)


def _estimates(model="zimage-turbo"):
    gen = OfflineImageGenerator()
    gen._pipeline = None
    gen._current_model = None
    batch_gen = BatchImageGenerator()
    batch_gen.image_generator = gen
    request = BatchImageRequest(
        batch_id="b1",
        prompts=[BatchPrompt(id="p1", prompt="a cat", model=model)],
        output_dir="/tmp/test_batch",
    )
    return batch_gen._batch_resource_estimates(request)


def test_zimage_row_has_a_comfyui_ram_price_below_the_offline_one():
    lim = limits_for("zimage-turbo")
    assert 0 < lim["comfyui_ram_gb"] < lim["ram_gb"]


def test_flag_on_prices_zimage_by_comfyui_ram(monkeypatch):
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    vram_mb, ram_gb = _estimates()
    assert ram_gb == limits_for("zimage-turbo")["comfyui_ram_gb"]
    assert vram_mb == 11000


def test_flag_off_keeps_the_offline_price(monkeypatch):
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", raising=False)
    _, ram_gb = _estimates()
    assert ram_gb == OfflineImageGenerator._FAMILY_RAM_GB["zimage"]


def test_flag_on_leaves_other_offline_models_alone(monkeypatch):
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", raising=False)
    off = _estimates("sd-xl")
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")
    assert _estimates("sd-xl") == off
