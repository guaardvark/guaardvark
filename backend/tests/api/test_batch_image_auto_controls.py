"""What /batch-image/models says about how Auto picks its model, and when an
Auto request's steps were set for the model the batch pins Auto to."""

from types import SimpleNamespace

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


@pytest.mark.parametrize("gen, sampling, adapters, stands", [
    # Settings pins Auto to MOSS-Image and the page was set for it: the preset stands.
    (_Gen(preferred="moss-image"), "moss-image", False, True),
    # The page was set for Z-Image before Settings changed: intake resamples.
    (_Gen(preferred="moss-image"), "zimage-turbo", False, False),
    # The default stills family is never resampled, so nothing needs to stand.
    (_Gen(preferred="zimage-turbo"), "zimage-turbo", False, False),
    # No Settings choice and no LoRAs: Auto is not pinned, nothing is resampled.
    (_Gen(routed="krea2-turbo"), "krea2-turbo", False, False),
    # LoRAs pin Auto to the router's pick, which the page was set for.
    (_Gen(routed="krea2-turbo"), "krea2-turbo", True, True),
    # A request that names no sampling model (API callers, older pages).
    (_Gen(preferred="moss-image"), None, False, False),
    (_Gen(preferred="moss-image"), "auto", False, False),
])
def test_auto_steps_stand_only_for_the_model_auto_is_pinned_to(monkeypatch, gen, sampling, adapters, stands):
    monkeypatch.setattr(api, "service_available", True)
    monkeypatch.setattr(api, "get_batch_image_generator", lambda: SimpleNamespace(image_generator=gen))
    assert api._auto_sampling_stands(sampling, adapters) is stands
