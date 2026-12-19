"""A Media-page Regenerate asks for the LoRAs the original request sent."""

from backend.api.media_recipe_api import image_regenerate_body

META = {"original_prompt": "a cat", "seed_used": 5}


def _body(cfg):
    return image_regenerate_body(META, {"params": {"ui_config": cfg}}, same_seed=True)


def test_sends_the_recorded_adapters_not_every_pick():
    # Gouache was picked on Z-Image; the render was on Krea 2 and sent only k2.
    body = _body({"params": {"model": "krea2-turbo"}, "selectedAdapters": ["gouache", "k2"], "adapters": ["k2"]})
    assert body["adapters"] == [{"id": "k2"}]


def test_sends_none_when_the_request_sent_none():
    # A pick for another family, or a cast render: the request sent no LoRAs.
    body = _body({"params": {"model": "krea2-turbo"}, "selectedAdapters": ["gouache"], "adapters": []})
    assert "adapters" not in body


def test_older_snapshots_fall_back_to_the_picks():
    body = _body({"params": {"model": "zimage-turbo"}, "selectedAdapters": ["gouache"]})
    assert body["adapters"] == [{"id": "gouache"}]


def test_rendered_strengths_win_over_the_snapshot_ids():
    # The batch recorded the strength the stack rendered at; the snapshot has only ids.
    rd = {"params": {"ui_config": {"params": {"model": "krea2-turbo"}, "adapters": ["k2"]},
                     "adapters": [{"id": "k2", "strength": 0.85}]}}
    body = image_regenerate_body(META, rd, same_seed=True)
    assert body["adapters"] == [{"id": "k2", "strength": 0.85}]


def test_a_batch_sent_without_a_snapshot_keeps_its_loras():
    rd = {"params": {"model": "zimage-turbo", "adapters": [{"id": "g", "strength": 0.9}, {"id": "h", "scale": 0.5}]}}
    body = image_regenerate_body(META, rd, same_seed=False)
    assert body["adapters"] == [{"id": "g", "strength": 0.9}, {"id": "h", "strength": 0.5}]


def test_snapshot_entries_with_a_strength_keep_it():
    body = _body({"params": {"model": "krea2-turbo"}, "adapters": [{"id": "k2", "strength": 0.6}]})
    assert body["adapters"] == [{"id": "k2", "strength": 0.6}]


# ── refusals ─────────────────────────────────────────────────────────────────

def test_an_install_refusal_carries_the_record_and_the_page():
    from backend.api.media_recipe_api import RegenerateError, refusal_body
    from backend.services.job_types import RenderErrorKind, describe_failure

    failure = describe_failure(RenderErrorKind.MODEL_NOT_INSTALLED, "Krea 2 is not installed.", "image")
    body = refusal_body(RegenerateError("Krea 2 is not installed.", 409, failure=failure, queue="image"))
    assert body["failure"]["kind"] == "model_not_installed"
    assert body["install"] == {"queue": "image", "page": "/batch-images?models=1"}


def test_other_refusals_offer_no_install_page():
    from backend.api.media_recipe_api import RegenerateError, refusal_body
    from backend.services.job_types import RenderErrorKind, describe_failure

    oom = describe_failure(RenderErrorKind.OOM, "out of memory", "image")
    assert "install" not in refusal_body(RegenerateError("out of memory", 400, failure=oom, queue="image"))
    assert refusal_body(RegenerateError("No such file.", 404)) == {"success": False, "error": "No such file."}


def test_the_failure_is_found_wherever_the_route_put_it():
    from backend.api.media_recipe_api import _failure_of

    rec = {"kind": "model_not_installed"}
    assert _failure_of({"failure": rec}) == rec
    assert _failure_of({"error": {"details": {"failure": rec}}}) == rec
    assert _failure_of({"error": {"context": {"failure": rec}}}) == rec
    assert _failure_of({"error": "plain text"}) is None


def test_image_regenerate_passes_the_batch_refusal_through(monkeypatch):
    import pytest

    from backend.api import batch_image_generation_api as bapi
    from backend.api import media_recipe_api as mapi

    failure = {"kind": "model_not_installed", "action": "Open Manage Image Models and install it."}

    def refuse(body):
        raise bapi.BatchRequestError("Krea 2 is not installed.", 409, failure=failure)

    monkeypatch.setattr(bapi, "queue_prompts_batch", refuse)
    monkeypatch.setattr(mapi, "_image_batch_settings", lambda bid: {"params": {"model": "krea2-turbo"}})
    with pytest.raises(mapi.RegenerateError) as caught:
        mapi._regenerate_image({"batch_id": "b1", "original_prompt": "a cat"}, same_seed=False)
    assert caught.value.status == 409
    assert caught.value.failure == failure and caught.value.queue == "image"


def test_the_batch_request_takes_the_rendered_adapters():
    from backend.services.batch_image_generator import _BATCH_REQUEST_PARAMS

    # queue_prompts_batch records them as params["adapters"]; the factories forward
    # only request fields, so without the field they would never reach retry_data.
    assert "adapters" in _BATCH_REQUEST_PARAMS


def test_a_plain_image_still_sends_its_prompt():
    # #595 review: every image without a recorded cast strength lost its prompt.
    meta = {**META, "prompt": "a red bicycle against a brick wall"}
    meta.pop("subject_ids", None)
    meta.pop("lora_strength", None)
    for same_seed in (True, False):
        body = image_regenerate_body(meta, {"params": {"ui_config": {}}}, same_seed=same_seed)
        assert body.get("prompts") and body["prompts"][0]
        assert "lora_strength" not in body


def test_a_cast_image_without_a_recorded_strength_still_sends_its_prompt():
    meta = {**META, "prompt": "a portrait", "subject_ids": [2]}
    meta.pop("lora_strength", None)
    body = image_regenerate_body(meta, {"params": {"ui_config": {"subject_ids": [2]}}}, same_seed=True)
    assert body.get("prompts") and body["prompts"][0]
    assert "lora_strength" not in body
