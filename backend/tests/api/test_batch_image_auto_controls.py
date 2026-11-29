"""What /batch-image/models says about how Auto picks its model, and how intake
squares an Auto batch's steps with the model it renders with."""

import pytest

from backend.api import batch_image_generation_api as api


class _Gen:
    def __init__(self, preferred=None, routed=None, by_prompt=None):
        self.preferred = preferred
        self.routed = routed
        self.by_prompt = by_prompt or {}
        self.selections = 0

    def configured_default_for_auto(self):
        return self.preferred

    def _auto_select_model(self, prompt, style="realistic"):
        self.selections += 1
        return self.by_prompt.get(prompt, self.routed)


@pytest.fixture(autouse=True)
def _fresh_router_cache():
    api._AUTO_ROUTER_PICKS.clear()
    yield
    api._AUTO_ROUTER_PICKS.clear()


def test_a_settings_choice_renders_every_auto_prompt():
    gen = _Gen(preferred="moss-image", routed="zimage-turbo")
    assert api._auto_routing(gen, "moss-image", ("moss-image",)) == ("settings", ["moss-image"])
    assert gen.selections == 0


def test_the_router_lists_one_model_when_every_intent_lands_on_it():
    gen = _Gen(routed="zimage-turbo")
    assert api._auto_routing(gen, "zimage-turbo", ("zimage-turbo",)) == ("router", ["zimage-turbo"])
    assert gen.selections == len(api._AUTO_ROUTER_PROBES)


def test_the_router_lists_every_model_prompts_can_land_on_plain_pick_first():
    face = api._AUTO_ROUTER_PROBES[1]
    gen = _Gen(routed="sd-xl", by_prompt={face: "realistic-vision"})
    source, models = api._auto_routing(gen, "sd-xl", ("realistic-vision", "sd-xl"))
    assert source == "router"
    assert models == ["sd-xl", "realistic-vision"]


def test_router_picks_are_kept_until_the_installed_models_change():
    gen = _Gen(routed="zimage-turbo")
    api._auto_routing(gen, "zimage-turbo", ("zimage-turbo",))
    asked = gen.selections
    api._auto_routing(gen, "zimage-turbo", ("zimage-turbo",))
    assert gen.selections == asked
    api._auto_routing(gen, "zimage-turbo", ("sd-xl", "zimage-turbo"))
    assert gen.selections == 2 * asked


def test_auto_with_no_model_says_nothing():
    assert api._auto_routing(_Gen(), None, ()) == (None, [])
    assert api._auto_routing(None, "zimage-turbo", ()) == (None, [])


def _fit(gen, sampling, steps, guidance, **extra):
    params = {"model": "auto", "steps": steps, "guidance": guidance, "steps_explicit": False,
              "steps_requested": steps, "steps_notice": None, **extra}
    api._fit_auto_sampling(sampling, params, gen)
    return params


@pytest.mark.parametrize("gen, sampling, steps, extra, stands", [
    # Settings pins Auto to MOSS-Image and the page was set for it: its High stands.
    (_Gen(preferred="moss-image"), "moss-image", 50, {}, True),
    # ... but not under the model's working envelope, where intake's default applies.
    (_Gen(preferred="moss-image"), "moss-image", 9, {}, False),
    # Only the exact model counts: an SD XL page under SDXL Turbo is resampled
    # and then clamped to Turbo's distilled envelope.
    (_Gen(preferred="sdxl-turbo"), "sd-xl", 25, {}, False),
    # Under the measured floor the floor applies, as for a pick.
    (_Gen(preferred="minimax-h3-t2i"), "minimax-h3-t2i", 25, {}, False),
    # LoRAs pin Auto to an SD 1.5 fine-tune: under its range is resampled, inside stands.
    (_Gen(routed="realistic-vision"), "realistic-vision", 20,
     {"adapter_loras": ["a.safetensors"], "lora_auto_model": "realistic-vision"}, False),
    (_Gen(routed="realistic-vision"), "realistic-vision", 30,
     {"adapter_loras": ["a.safetensors"], "lora_auto_model": "realistic-vision"}, True),
    # The default stills family is never resampled, so nothing needs to stand.
    (_Gen(preferred="zimage-turbo"), "zimage-turbo", 9, {}, False),
    # No Settings choice and no LoRAs: Auto is not pinned, nothing is resampled.
    (_Gen(routed="krea2-turbo"), "krea2-turbo", 8, {}, False),
])
def test_auto_steps_stand_only_for_the_model_auto_is_pinned_to(gen, sampling, steps, extra, stands):
    params = _fit(gen, sampling, steps, 2.5, **extra)
    assert params["steps_explicit"] is stands
    assert params["steps"] == steps
    assert params["steps_notice"] is None


@pytest.mark.parametrize("gen", [_Gen(routed="zimage-turbo"), _Gen(preferred="zimage-turbo")])
def test_a_page_set_for_another_model_takes_the_rendering_models_sampling(gen):
    # Set for MOSS-Image, while Auto now renders with Z-Image (Settings changed
    # with the page open, or a scheduled batch ran after it did).
    params = _fit(gen, "moss-image", 25, 2.5)
    assert params["steps"] == 9
    assert params["guidance"] == 0.0
    assert params["steps_requested"] == 25
    assert params["steps_explicit"] is False
    assert "25 → 9" in params["steps_notice"]


def test_intake_resamples_a_stale_page_for_a_pinned_model_itself():
    params = _fit(_Gen(preferred="moss-image"), "zimage-turbo", 9, 0.0)
    assert (params["steps"], params["steps_explicit"], params["steps_notice"]) == (9, False, None)


@pytest.mark.parametrize("sampling, extra", [
    (None, {}),
    ("auto", {}),
    ("moss-image", {"steps_explicit": True}),
    ("moss-image", {"subject_ids": [1]}),
    ("moss-image", {"model": "moss-image"}),
])
def test_requests_that_name_no_page_model_or_typed_steps_are_left_alone(sampling, extra):
    params = _fit(_Gen(routed="zimage-turbo"), sampling, 25, 2.5, **extra)
    assert (params["steps"], params["guidance"], params["steps_notice"]) == (25, 2.5, None)


def test_the_notice_names_models_as_the_models_list_does():
    gen = _Gen(routed="zimage-turbo")
    gen.model_meta = {
        "zimage-turbo": {"label": "Z-Image Turbo (Best daily)"},
        "moss-image": {"label": "MOSS-Image (ComfyUI)"},
    }
    params = _fit(gen, "moss-image", 25, 2.5)
    assert params["steps_notice"].startswith(
        "Auto renders with Z-Image Turbo (Best daily); the page was set for MOSS-Image (ComfyUI):"
    )
