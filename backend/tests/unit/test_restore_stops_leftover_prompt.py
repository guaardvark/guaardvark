"""A batch restored after a restart stops the prompts its last process left in ComfyUI."""
from __future__ import annotations

import json
import threading

from backend.services.batch_video_generator import BatchVideoGenerator
from backend.services.comfyui_prompt_owner import job_owner


class _Generator:
    def __init__(self, fail=False):
        self.owners = []
        self.fail = fail

    def interrupt(self, prompt_id=None, owner=None):
        if self.fail:
            raise OSError("ComfyUI unreachable")
        self.owners.append(owner)
        return True


def _batches(tmp_path, *batches):
    for batch_id, status, retry_data in batches:
        folder = tmp_path / batch_id
        folder.mkdir()
        (folder / "batch_metadata.json").write_text(json.dumps(
            {"batch_id": batch_id, "status": status, "retry_data": retry_data}))


def _restorer(tmp_path, generator):
    gen = BatchVideoGenerator.__new__(BatchVideoGenerator)
    gen.base_output_dir = tmp_path
    gen.batch_lock = threading.RLock()
    gen.active_batches = {}
    gen.queue_order = []
    gen.video_generator = generator
    gen.enqueued = []
    gen._enqueue_from_disk = lambda batch_id, batch_dir, data: gen.enqueued.append(batch_id) or True
    return gen


def test_each_unfinished_batch_stops_only_its_own_prompts_before_it_is_queued(tmp_path):
    _batches(tmp_path,
             ("VideoBatch_A", "running", {"item_ids": ["i1"]}),
             ("VideoBatch_B", "running", None),
             ("VideoBatch_C", "completed", {"item_ids": ["i1"]}))
    comfy = _Generator()
    gen = _restorer(tmp_path, comfy)
    gen._restore_pending_batches()

    # The batch with nothing to resume from is marked failed; its prompt has no reader either.
    assert comfy.owners == [job_owner("video_batch", "VideoBatch_A"), job_owner("video_batch", "VideoBatch_B")]
    assert gen.enqueued == ["VideoBatch_A"]


def test_an_unreachable_comfyui_does_not_stop_the_restore(tmp_path):
    _batches(tmp_path, ("VideoBatch_A", "queued", {"item_ids": ["i1"]}))
    gen = _restorer(tmp_path, _Generator(fail=True))
    gen._restore_pending_batches()
    assert gen.enqueued == ["VideoBatch_A"]
