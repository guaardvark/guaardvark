"""User LoRAs on an Auto request are checked against the model Auto renders with."""

import pytest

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
    # Outside Z-Image and Krea 2, Auto keeps its Stills-family reading.
    (_Gen(routed="sd-xl"), "auto"),
    (_Gen(preferred="flux-dev"), "auto"),
    (_Gen(), "auto"),
    (None, "auto"),
])
def test_auto_is_checked_as_the_model_it_renders_with(gen, expected):
    assert _lora_check_model(gen, "auto") == expected
    assert _lora_check_model(gen, "") == expected
    assert _lora_check_model(gen, None) == expected


def test_a_named_model_is_checked_as_itself():
    assert _lora_check_model(_Gen(routed="krea2-turbo"), "zimage-turbo") == "zimage-turbo"
    assert _lora_check_model(_Gen(routed="zimage-turbo"), "sd-xl") == "sd-xl"
