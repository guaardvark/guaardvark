"""An Auto still that resolves to Z-Image renders where the estimate priced it (#688).

With GUAARDVARK_ZIMAGE_USE_COMFYUI=1 the admission already priced an Auto prompt
as Z-Image on ComfyUI, but the route asked only the prompt's own model, so an
Auto picture rendered with the offline Diffusers pipeline in the Flask process.
The estimate, the missing-model check and the render now ask the same question
and get the same answer.
"""
import pytest

from backend.services.batch_image_generator import BatchImageGenerator, BatchPrompt


class _Gen:
    def __init__(self, pick):
        self.pick = pick
        self.asked = 0

    def _auto_select_model(self, prompt, style="realistic"):
        self.asked += 1
        return self.pick

    def missing_model_message(self, model):
        return f"offline check asked for {model}"


def _batch(pick="zimage-turbo"):
    b = BatchImageGenerator.__new__(BatchImageGenerator)
    b.image_generator = _Gen(pick)
    return b


def _prompt(model="auto", **kw):
    return BatchPrompt(id="p1", prompt="a street market at dusk", model=model, **kw)


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", "1")


def test_auto_that_picks_zimage_takes_the_comfyui_route(flag_on):
    assert _batch()._comfy_zimage_route(_prompt()) is True


def test_auto_that_picks_another_model_stays_offline(flag_on):
    assert _batch("sd-xl")._comfy_zimage_route(_prompt()) is False


def test_switch_off_changes_nothing(monkeypatch):
    monkeypatch.delenv("GUAARDVARK_ZIMAGE_USE_COMFYUI", raising=False)
    b = _batch()
    assert b._comfy_zimage_route(_prompt()) is False
    assert b._comfy_zimage_route(_prompt("zimage-turbo")) is False


def test_a_named_zimage_prompt_routes_as_before(flag_on):
    b = _batch("sd-xl")
    assert b._comfy_zimage_route(_prompt("zimage-turbo")) is True
    assert b.image_generator.asked == 0


def test_the_missing_model_check_agrees_with_the_route(flag_on):
    b = _batch()
    assert b._prompt_offline_model(_prompt()) is None
    assert b._missing_offline_model(_prompt()) is None


def test_the_three_places_ask_auto_once(flag_on):
    b = _batch()
    p = _prompt()
    b._comfy_zimage_route(p)
    b._prompt_offline_model(p)
    b._missing_offline_model(p)
    assert b.image_generator.asked == 1


def test_an_auto_infographic_keeps_its_own_route(flag_on):
    assert _batch()._comfy_zimage_route(_prompt(metadata={"render": "infographic"})) is False


def test_cast_and_lora_prompts_keep_their_own_routing(flag_on, monkeypatch):
    b = _batch()
    monkeypatch.setattr(b, "_missing_cast_base", lambda prompt: "cast route")
    assert b._missing_offline_model(_prompt(subject_ids=[2])) == "cast route"
    assert b._missing_offline_model(_prompt(loras=["/x/a.safetensors"])) == "cast route"
