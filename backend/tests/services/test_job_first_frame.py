"""The Jobs page asks for a video job's first frame only while its batch image is on disk."""

from types import SimpleNamespace

import pytest

from backend.services import job_handoff


@pytest.fixture
def images_root(tmp_path, monkeypatch):
    batch = tmp_path / "2026" / "ImageBatch_1"
    (batch / "images").mkdir(parents=True)
    (batch / "batch_metadata.json").write_text("{}")
    (batch / "images" / "ImageGen_001.png").write_bytes(b"png")
    monkeypatch.setattr(
        "backend.services.batch_image_generator.get_batch_image_generator",
        lambda: SimpleNamespace(base_output_dir=tmp_path),
    )
    return tmp_path


def _batch_row(first):
    return {"request": {"image_paths": [first], "prompt": "x"}, "variant": "image"}


def _tool_row(first):
    return {"request": {"tool_name": "generate_video", "parameters": {"first_image": first}}}


def test_a_frame_still_on_disk_is_shown(images_root):
    assert job_handoff.has_first_frame(_batch_row("/api/batch-image/image/ImageBatch_1/ImageGen_001.png")) is True
    assert job_handoff.has_first_frame(_tool_row("/api/batch-image/image/ImageBatch_1/ImageGen_001.png")) is True


def test_a_deleted_frame_or_batch_is_not_requested(images_root):
    assert job_handoff.has_first_frame(_batch_row("/api/batch-image/image/ImageBatch_1/ImageGen_009.png")) is False
    assert job_handoff.has_first_frame(_tool_row("/api/batch-image/image/ImageBatch_2/ImageGen_001.png")) is False


def test_a_name_outside_the_batch_images_is_not_found(images_root):
    (images_root / "2026" / "ImageBatch_1" / "batch_metadata.json").write_text("{}")
    assert job_handoff.has_first_frame(_batch_row("/api/batch-image/image/ImageBatch_1/..%2Fbatch_metadata.json")) is False


def test_other_references_are_left_to_the_page(images_root):
    assert job_handoff.has_first_frame(_batch_row("/data/outputs/videos/clip.png")) is None
    assert job_handoff.has_first_frame({"request": {"prompts": ["x"]}}) is None
    assert job_handoff.has_first_frame(None) is None
    assert job_handoff.has_first_frame("not json") is None
