"""User LoRAs on an Auto request are checked against, and render with, the model
Auto resolves to: the auto_model /batch-image/models reports and the page lists
LoRAs for, whatever its family."""

from types import SimpleNamespace

import pytest

from backend.api import batch_image_generation_api as api
from backend.api.batch_image_generation_api import _lora_check_model


class _Gen:
    def __init__(self, preferred=None, routed=None):
        self.preferred = preferred
        self.routed = routed

    def configured_default_for_auto(self):
        return self.preferred

    def _auto_select_model(self, prompt, style="realistic"):
        return self.routed


@pytest.mark.parametrize("gen, expected", [
    # A 20 GB+ card with nothing chosen in Settings: the router leads with Krea 2.
    (_Gen(routed="krea2-turbo"), "krea2-turbo"),
    (_Gen(routed="zimage-turbo"), "zimage-turbo"),
    (_Gen(preferred="krea2-raw", routed="zimage-turbo"), "krea2-raw"),
    # Every family, ComfyUI ones included: the Settings choice or the router's pick.
    (_Gen(routed="sd-xl"), "sd-xl"),
    (_Gen(preferred="flux-dev"), "flux-dev"),
    (_Gen(preferred="sd-xl", routed="zimage-turbo"), "sd-xl"),
    # Auto cannot name a model: nothing to check against.
    (_Gen(), None),
    (None, None),
])
def test_auto_is_checked_as_the_model_it_renders_with(gen, expected):
    assert _lora_check_model(gen, "auto") == expected
    assert _lora_check_model(gen, "") == expected
    assert _lora_check_model(gen, None) == expected
    assert _lora_check_model(gen, "auto") == api._auto_resolves_to(gen)


def test_a_named_model_is_checked_as_itself():
    assert _lora_check_model(_Gen(routed="krea2-turbo"), "zimage-turbo") == "zimage-turbo"
    assert _lora_check_model(_Gen(routed="zimage-turbo"), "sd-xl") == "sd-xl"


# --- queue_prompts_batch: one model for the check and the render -------------

@pytest.fixture
def queued(monkeypatch):
    """Run queue_prompts_batch with the generator, the LoRA resolver and the
    queue stubbed; returns (call, seen) where seen records what was checked
    and what reached start_batch_from_prompts."""
    from backend.services import user_image_models

    seen = {}
    state = {"gen": _Gen(routed="zimage-turbo")}

    def fake_resolve(gen, model, adapters):
        seen["checked"] = model
        return ["/loras/style.safetensors"], 0.8, None

    def fake_start(prompts, **params):
        seen["params"] = params
        return "batch_1"

    monkeypatch.setattr(user_image_models, "resolve_user_loras", fake_resolve)
    monkeypatch.setattr(api, "start_batch_from_prompts", fake_start)
    monkeypatch.setattr(api, "_refuse_uninstalled_model", lambda prompt, params: None)
    monkeypatch.setattr(
        api, "get_batch_image_generator",
        lambda: SimpleNamespace(image_generator=state["gen"]),
    )

    def call(gen, **data):
        state["gen"] = gen
        body = {"prompts": ["a lighthouse at dusk"], "auto_cast": False, **data}
        return api.queue_prompts_batch(body)

    return call, seen


@pytest.mark.parametrize("gen, key", [
    (_Gen(routed="zimage-turbo"), "zimage-turbo"),
    (_Gen(routed="krea2-turbo"), "krea2-turbo"),
    (_Gen(preferred="flux-dev"), "flux-dev"),
    (_Gen(preferred="sd-xl"), "sd-xl"),
])
def test_auto_with_loras_pins_the_batch_to_the_checked_model(queued, gen, key):
    call, seen = queued
    call(gen, model="auto", adapters=[{"id": "user-lora-style"}])
    assert seen["checked"] == key
    assert seen["params"]["lora_auto_model"] == key
    assert seen["params"]["adapter_loras"] == ["/loras/style.safetensors"]


def test_auto_without_loras_is_not_pinned(queued):
    call, seen = queued
    call(_Gen(routed="krea2-turbo"), model="auto")
    assert "lora_auto_model" not in seen["params"]
    assert "checked" not in seen


def test_a_named_model_with_loras_is_not_pinned(queued):
    call, seen = queued
    call(_Gen(routed="krea2-turbo"), model="zimage-turbo", adapters=[{"id": "user-lora-style"}])
    assert seen["checked"] == "zimage-turbo"
    assert "lora_auto_model" not in seen["params"]


def test_auto_with_loras_and_no_model_to_name_is_refused(queued):
    call, seen = queued
    with pytest.raises(api.BatchRequestError, match="Auto has no installed model"):
        call(_Gen(), model="auto", adapters=[{"id": "user-lora-style"}])
    assert "params" not in seen


def test_auto_with_loras_on_a_machine_with_no_model_gets_the_install_failure(queued):
    """The same structured refusal a plain Auto batch gets from
    _refuse_uninstalled_model, so Regenerate and API callers can offer an install."""
    from backend.services.job_types import RenderErrorKind, RenderFailure

    class _Empty(_Gen):
        def missing_model_message(self, model_key):
            assert model_key == "auto"
            return RenderFailure(RenderErrorKind.MODEL_NOT_INSTALLED, "No image model is downloaded yet.")

    call, seen = queued
    with pytest.raises(api.BatchRequestError) as err:
        call(_Empty(), model="auto", adapters=[{"id": "user-lora-style"}])
    assert err.value.status == 409
    assert err.value.failure["kind"] == RenderErrorKind.MODEL_NOT_INSTALLED.value
    assert str(err.value) == "No image model is downloaded yet."
    assert "params" not in seen


def test_each_lora_is_recorded_at_the_strength_it_asked_for(queued):
    """Each LoRA loads at its own strength, and retry data keeps it."""
    from backend.services.user_image_models import DEFAULT_LORA_STRENGTH

    gen = _Gen(routed="zimage-turbo")
    gen.user_entries = {"user-lora-ink": {"strength": 0.55}, "user-lora-plain": {}}
    call, seen = queued
    call(gen, model="zimage-turbo", adapters=[
        {"id": "user-lora-style", "strength": 0.9},
        {"id": "user-lora-ink"},
        "user-lora-plain",
        {"id": "user-lora-alias", "scale": 0.4},
        {"id": " "},
    ])
    assert seen["params"]["adapters"] == [
        {"id": "user-lora-style", "strength": 0.9},
        {"id": "user-lora-ink", "strength": 0.55},
        {"id": "user-lora-plain", "strength": DEFAULT_LORA_STRENGTH},
        {"id": "user-lora-alias", "strength": 0.4},
    ]
    assert seen["params"]["adapter_scales"] == {"/loras/style.safetensors": 0.9}


# --- LoRAs picked beside a cast character ------------------------------------

@pytest.fixture
def cast_queued(queued, monkeypatch):
    """queue_prompts_batch with a Z-Image cast member selected and one user LoRA
    of the given family installed; only the file and catalog lookups are stubbed."""
    from backend.services import image_lora_choices, media_model_registry, user_image_models

    call, seen = queued

    def cast(data, params):
        params["subject_ids"] = [1]
        params["loras"] = ["/loras/singer.safetensors"]

    def run(family, **data):
        gen = _Gen(routed="krea2-turbo")
        gen.user_entries = {"user-style": {
            "role": "lora", "name": "Style", "family": family, "applies_to": [family], "strength": 0.6,
        }}
        gen.commercial_block_reason = lambda key: None
        monkeypatch.setattr(image_lora_choices, "_generator", lambda: gen)
        return call(gen, subject_ids=[1], adapters=[{"id": "user-style", "strength": 0.5}], **data)

    monkeypatch.setattr(api, "_apply_character_casting", cast)
    monkeypatch.setattr(media_model_registry, "resolve_inference_for_loras", lambda paths: {"family": "zimage"})
    monkeypatch.setattr(user_image_models, "user_files_present", lambda gen, sentinel: True)
    monkeypatch.setattr(
        user_image_models, "resolve_user_loras",
        lambda gen, model, adapters, family=None: (["/loras/style.safetensors"], adapters[0]["strength"], None),
    )
    return run, seen


def test_a_lora_for_the_casts_base_loads_beside_the_cast(cast_queued):
    run, seen = cast_queued
    out = run("zimage")
    params = seen["params"]
    assert params["cast_extra_loras"] == [{"path": "/loras/style.safetensors", "strength": 0.5}]
    assert params["loras"] == ["/loras/singer.safetensors"]
    # Kept for a retry or a Regenerate.
    assert params["adapters"] == [{"id": "user-style", "strength": 0.5}]
    # The cast sets the model, so nothing is pinned or stacked on the plain path.
    assert "adapter_loras" not in params and "lora_auto_model" not in params
    assert not any("not stacked" in w for w in out["validation"]["warnings"])


def test_a_lora_for_another_model_is_refused_beside_the_cast(cast_queued):
    run, seen = cast_queued
    with pytest.raises(api.BatchRequestError, match="Style is a .* does not apply to .* cast renders"):
        run("qwen-image-edit")
    assert "params" not in seen


def test_a_cast_whose_base_is_not_installed_is_reported_with_the_model_to_install(monkeypatch):
    need = {"message": "FLUX.1 Dev is not installed: 4 of its files are missing.", "model": "flux-dev",
            "install": {"kind": "image", "body": {"model_path": "flux-dev"}}}
    asked = []
    monkeypatch.setattr("backend.services.character_still_pipeline.cast_base_need",
                        lambda ids, paths, model: asked.append((ids, model)) or need)
    assert api._cast_base_install(["7"], "auto") == {"model": "flux-dev", "message": need["message"]}
    assert asked == [([7], "auto")]
    # Installed, a refusal no install lifts, and a check that cannot run: nothing to install.
    monkeypatch.setattr("backend.services.character_still_pipeline.cast_base_need", lambda *a: None)
    assert api._cast_base_install(["7"], "auto") is None
    monkeypatch.setattr("backend.services.character_still_pipeline.cast_base_need",
                        lambda *a: {**need, "install": None})
    assert api._cast_base_install(["7"], "auto") is None

    def unreadable(*a):
        raise RuntimeError("no app context")
    monkeypatch.setattr("backend.services.character_still_pipeline.cast_base_need", unreadable)
    assert api._cast_base_install(["7"], "auto") is None
