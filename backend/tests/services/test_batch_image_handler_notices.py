"""A batch_image task's result says when steps or guidance changed from what
was asked for, as the Images page does."""

from types import SimpleNamespace

from backend.services.task_handlers.base_handler import TaskResultStatus


def _run(monkeypatch, results, failed=0):
    from backend.services import batch_image_generator as batch
    from backend.services.task_handlers.batch_image_handler import BatchImageHandler

    status = SimpleNamespace(
        status="completed", completed_images=len(results) - failed, failed_images=failed,
        results=results, error=None,
    )
    monkeypatch.setattr(batch, "get_batch_image_generator", lambda: SimpleNamespace(
        start_batch_generation=lambda request: request.batch_id,
        get_batch_status=lambda _: status,
    ))
    return BatchImageHandler().execute(
        SimpleNamespace(id=1), {"prompts": ["a key"] * len(results), "model": "auto"}, lambda *a: None,
    )


def _image(notice=None, success=True):
    return SimpleNamespace(
        success=success, image_path="/x.png" if success else None,
        metadata={"steps_notice": notice} if notice else {},
    )


def test_each_notice_reaches_the_result_once(monkeypatch):
    note = "Auto renders with MOSS-Image (Settings > Generation > Stills model): steps 9 → 25, guidance 0.0 → 2.5."
    result = _run(monkeypatch, [_image(note), _image(note), _image()])
    assert result.status == TaskResultStatus.SUCCESS
    assert result.output_data["steps_notices"] == [note]
    assert result.message == f"Successfully generated 3 images. {note}"


def test_a_batch_without_notices_reads_as_before(monkeypatch):
    result = _run(monkeypatch, [_image(), _image()])
    assert result.output_data["steps_notices"] == []
    assert result.message == "Successfully generated 2 images"


def test_a_partial_batch_carries_its_notices(monkeypatch):
    note = "Z-Image Turbo needs at least 2 steps; raised 1 to 2."
    result = _run(monkeypatch, [_image(note), _image(success=False)], failed=1)
    assert result.status == TaskResultStatus.PARTIAL
    assert result.output_data["steps_notices"] == [note]
    assert result.message.endswith(note)
