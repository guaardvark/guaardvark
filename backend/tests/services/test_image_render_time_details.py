"""Library > Details shows a picture's render time (#691).

The batch result has ``generation_time``; a file registered from now on keeps
it, and an older file's Details read it from its batch's result for the same
file."""

from types import SimpleNamespace

from backend.services import media_recipe
from backend.services.batch_image_generator import BatchImageResult, _registered_image_meta

DOC = SimpleNamespace(id=5, filename="flux3_0001.png", uploaded_at=None)


def _rows(meta):
    return {r["key"]: r["value"] for r in media_recipe._image_recipe(DOC, meta)["rows"]}


def test_the_file_record_keeps_the_render_time():
    result = BatchImageResult(prompt_id="p1", success=True, image_path="/x/images/flux3_0001.png",
                              generation_time=51.2893, metadata={"model_used": "flux3-klein", "seed_used": 7})
    meta = _registered_image_meta(result)
    assert meta == {"model_used": "flux3-klein", "seed_used": 7, "generation_time": 51.29}
    # The result's own metadata is left as it was.
    assert "generation_time" not in result.metadata


def test_a_result_without_a_time_records_none():
    result = BatchImageResult(prompt_id="p1", success=True, generation_time=0.0, metadata=None)
    assert _registered_image_meta(result) == {}


def test_details_show_the_recorded_render_time(monkeypatch):
    monkeypatch.setattr(media_recipe, "_image_batch", lambda bid: None)
    rows = _rows({"original_prompt": "a tram", "model_used": "flux3-klein", "guidance": 1.0,
                  "generation_time": 51.29})
    assert rows["render_time"] == 51.3
    keys = list(rows)
    assert keys.index("render_time") == keys.index("guidance") + 1


def test_an_older_file_reads_it_from_its_batch(monkeypatch):
    monkeypatch.setattr(media_recipe, "_image_batch", lambda bid: None)
    status = SimpleNamespace(results=[
        SimpleNamespace(success=True, image_path="/b/images/other.png", generation_time=9.0),
        SimpleNamespace(success=True, image_path="/b/images/flux3_0001.png", generation_time=48.04),
    ])
    asked = []

    class _Gen:
        def find_batch_status(self, batch_id, include_results=False):
            asked.append((batch_id, include_results))
            return status

    import backend.services.batch_image_generator as big
    monkeypatch.setattr(big, "get_batch_image_generator", lambda: _Gen())
    rows = _rows({"original_prompt": "a tram", "batch_id": "ImageBatch_1"})
    assert rows["render_time"] == 48.0
    assert asked == [("ImageBatch_1", True)]


def test_no_time_no_row(monkeypatch):
    monkeypatch.setattr(media_recipe, "_image_batch", lambda bid: None)
    assert "render_time" not in _rows({"original_prompt": "a tram"})
    assert "render_time" not in _rows({"original_prompt": "a tram", "generation_time": 0})

    import backend.services.batch_image_generator as big

    class _Gone:
        def find_batch_status(self, batch_id, include_results=False):
            raise FileNotFoundError(batch_id)

    monkeypatch.setattr(big, "get_batch_image_generator", lambda: _Gone())
    assert "render_time" not in _rows({"original_prompt": "a tram", "batch_id": "ImageBatch_gone"})
