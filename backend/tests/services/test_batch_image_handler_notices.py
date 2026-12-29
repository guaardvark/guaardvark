"""A batch_image task's result says when steps or guidance changed from what
was asked for, as the Images page does."""

from types import SimpleNamespace

from backend.services.task_handlers.base_handler import TaskResultStatus


def _run(monkeypatch, results, failed=0, refusal=None, offline_model="repo/z", started=None):
    from backend.services import batch_image_generator as batch
    from backend.services.task_handlers.batch_image_handler import BatchImageHandler

    status = SimpleNamespace(
        status="completed", completed_images=len(results) - failed, failed_images=failed,
        results=results, error=None,
    )
    generator = SimpleNamespace(
        start_batch_generation=lambda request: (started.append(request) if started is not None else None) or request.batch_id,
        get_batch_status=lambda _: status,
        # The preflight the routes run: every model installed and rendered in the backend unless a test says otherwise.
        image_generator=object(),
        refusal_before_start=lambda prompts: refusal,
        _prompt_offline_model=lambda prompt: offline_model,
    )
    monkeypatch.setattr(batch, "get_batch_image_generator", lambda: generator)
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


def test_a_task_whose_model_is_not_installed_ends_before_a_batch_is_made(monkeypatch):
    """The scheduler's picture batch gets the routes' preflight: nothing is queued for a model that is not here."""
    from backend.services.job_types import RenderErrorKind, RenderFailure
    started = []
    message = "No image model is downloaded yet. Open Settings → Image Models and download one."
    result = _run(monkeypatch, [_image()], started=started,
                  refusal=RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, message))
    assert result.status == TaskResultStatus.FAILED and started == []
    assert result.error_message == message
    assert result.output_data["failure"]["kind"] == "model_not_installed"


def test_a_task_that_renders_on_comfyui_ends_before_a_batch_is_made_when_comfyui_is_not_installed(monkeypatch):
    from backend.services import comfyui_update_service as cus
    monkeypatch.setattr(cus, "not_installed", lambda **kw: {
        "code": cus.NOT_INSTALLED_CODE, "message": cus.NOT_INSTALLED_MESSAGE,
        "installable": True, "installing": False})
    started = []
    result = _run(monkeypatch, [_image()], started=started, offline_model=None)
    assert result.status == TaskResultStatus.FAILED and started == []
    assert result.error_message == cus.NOT_INSTALLED_MESSAGE
    assert result.output_data["error_code"] == cus.NOT_INSTALLED_CODE

