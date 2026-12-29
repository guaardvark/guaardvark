"""Batch admission asks for the RAM ComfyUI takes for a FLUX 3 Klein still (#682).

The family row asked for a flat 16.0 GB plus the floor. Measured on ComfyUI the
still took +6.6 GB, so a 28 GB machine with 17.2 GB free waited for memory the
render did not use.
"""
import pytest

from backend.services.batch_image_generator import BatchImageGenerator, BatchImageRequest, BatchPrompt
from backend.services.image_render_limits import limits_for
from backend.services.offline_image_generator import OfflineImageGenerator


@pytest.fixture(autouse=True)
def _unknown_card(monkeypatch):
    monkeypatch.setattr(OfflineImageGenerator, "_cuda_total_vram_gb", lambda self: 0.0)


def test_the_row_carries_the_measured_ram_with_room():
    ram = limits_for("flux3-klein")["ram_gb"]
    assert 6.6 < ram < 16.0


def test_comfy_price_reads_the_row():
    assert BatchImageGenerator._comfy_t2i_price("flux3-klein")[1] == limits_for("flux3-klein")["ram_gb"]


def test_a_flux3_batch_fits_where_17_gb_are_free():
    gen = OfflineImageGenerator()
    gen._pipeline = None
    gen._current_model = None
    batch_gen = BatchImageGenerator()
    batch_gen.image_generator = gen
    request = BatchImageRequest(
        batch_id="b1",
        prompts=[BatchPrompt(id="p1", prompt="a red bicycle by a brick wall", model="flux3-klein")],
        output_dir="/tmp/test_batch",
    )
    _vram_mb, ram_gb = batch_gen._batch_resource_estimates(request)
    # The 28 GB machine of #682: 17.2 GB available, a 2.8 GB floor.
    assert ram_gb + 2.8 <= 17.2
