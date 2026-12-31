"""An image batch the previous backend process left unfinished becomes an error (#695).

A batch on disk still marked queued, pending or running kept that status for
good after a restart: Cancel answered 404 and Settings > Manage models refused
every Remove while it "waited". Once at start the API process now marks such a
batch as an error with Retry; finished pictures stay, and Celery workers and the
MCP server, which build the generator too, leave the batches alone.
"""
import json
import threading

import pytest

from backend.services import batch_image_generator as big
from backend.services.batch_image_generator import BatchImageGenerator


def _generator(root):
    gen = BatchImageGenerator.__new__(BatchImageGenerator)
    gen.base_output_dir = root
    gen.active_batches = {}
    gen.batch_lock = threading.Lock()
    return gen


def _batch(root, batch_id, status, results=None):
    folder = root / batch_id
    (folder / "images").mkdir(parents=True)
    record = {"batch_id": batch_id, "status": status, "total_images": 2, "completed_images": len(results or []),
              "start_time": "2026-12-29T11:12:16", "results": results or [],
              "retry_data": {"prompts": ["a street market", "a harbour"]}}
    (folder / "batch_metadata.json").write_text(json.dumps(record))
    return folder / "batch_metadata.json"


def _read(path):
    return json.loads(path.read_text())


@pytest.mark.parametrize("status", ["queued", "pending", "running"])
def test_an_unfinished_batch_becomes_an_error_with_its_retry_data(tmp_path, status):
    meta = _batch(tmp_path, "ImageBatch_12-29-2026_111216_017", status)

    assert _generator(tmp_path)._mark_interrupted_batches() == 1

    record = _read(meta)
    assert record["status"] == "error"
    assert record["error"] == BatchImageGenerator.INTERRUPTED_MESSAGE
    assert record["end_time"]
    assert record["retry_data"] == {"prompts": ["a street market", "a harbour"]}


def test_pictures_it_finished_stay_in_its_results(tmp_path):
    done = [{"prompt_id": "1", "success": True, "image_path": "images/a.png"}]
    meta = _batch(tmp_path, "ImageBatch_12-29-2026_111216_018", "running", results=done)

    _generator(tmp_path)._mark_interrupted_batches()

    assert _read(meta)["results"] == done
    assert _read(meta)["completed_images"] == 1


def test_finished_batches_are_left_as_they_are(tmp_path):
    metas = [_batch(tmp_path, f"ImageBatch_12-29-2026_1112{i}_0{i}", s)
             for i, s in enumerate(["completed", "error", "cancelled"])]
    before = [m.read_text() for m in metas]

    assert _generator(tmp_path)._mark_interrupted_batches() == 0
    assert [m.read_text() for m in metas] == before


def test_a_batch_this_process_runs_is_not_touched(tmp_path):
    meta = _batch(tmp_path, "ImageBatch_12-29-2026_111216_019", "running")
    gen = _generator(tmp_path)
    gen.active_batches["ImageBatch_12-29-2026_111216_019"] = object()

    assert gen._mark_interrupted_batches() == 0
    assert _read(meta)["status"] == "running"


def test_the_listing_then_shows_the_error(tmp_path):
    _batch(tmp_path, "ImageBatch_12-29-2026_111216_020", "queued")
    gen = _generator(tmp_path)
    gen._mark_interrupted_batches()

    status = gen._status_from_metadata(tmp_path / "ImageBatch_12-29-2026_111216_020")
    assert status.status == "error"
    assert status.error == BatchImageGenerator.INTERRUPTED_MESSAGE
    assert status.retry_data


@pytest.mark.parametrize("env, owns", [
    ({}, True),
    ({"CELERY_WORKER_MODE": "true"}, False),
    ({"GUAARDVARK_MCP_PROCESS": "1"}, False),
])
def test_only_the_api_process_settles_batches(monkeypatch, env, owns):
    monkeypatch.delenv("CELERY_WORKER_MODE", raising=False)
    monkeypatch.delenv("GUAARDVARK_MCP_PROCESS", raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert BatchImageGenerator._owns_batches() is owns


def test_a_worker_building_the_generator_does_not_mark_a_running_batch(monkeypatch, tmp_path):
    meta = _batch(tmp_path, "ImageBatch_12-29-2026_111216_021", "running")
    monkeypatch.setenv("CELERY_WORKER_MODE", "true")
    monkeypatch.setattr(big, "UPLOAD_DIR", str(tmp_path.parent / "uploads"))
    images = tmp_path.parent / "uploads" / "Images"
    images.mkdir(parents=True)
    (images / meta.parent.name).symlink_to(meta.parent, target_is_directory=True)

    BatchImageGenerator()

    assert _read(meta)["status"] == "running"
